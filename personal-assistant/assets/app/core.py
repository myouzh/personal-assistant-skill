from skill_inventory import inventory_snapshot

import os
import sqlite3
import tempfile
from contextlib import contextmanager
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from reviews import SCHEMA as REVIEW_SCHEMA, calendar_reviews

ZONE = timezone(timedelta(hours=8))
STATES = {"active": "进行中", "done": "已完成", "paused": "已暂停"}
PROJECT_STATES = {"tracked": "已纳管", "pending": "待归类", "ignored": "已忽略"}


def today():
    return datetime.now(ZONE).date().isoformat()


def day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("日期格式应为 YYYY-MM-DD")
    return value


def string(data, key, required=False):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > 4000:
        raise ValueError("文本过长或格式错误")
    value = value.strip()
    if required and not value:
        raise ValueError("请填写 " + key)
    return value


def rows(db, sql, args=()):
    return [dict(r) for r in db.execute(sql, args)]


def selected(db, table, key):
    row = db.execute(f"SELECT * FROM {table} WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("记录不存在")
    return dict(row)


class Conflict(ValueError):
    pass


def existing(db, table, data):
    item = selected(db, table, data.get("id"))
    if item["version"] != data.get("version"):
        raise Conflict("记录已更新，请刷新后重新操作")
    return item


SCHEMA = """
CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS receipts(key TEXT PRIMARY KEY,payload TEXT NOT NULL,result INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY,path TEXT UNIQUE NOT NULL,
 state TEXT NOT NULL,stage TEXT DEFAULT '',result TEXT DEFAULT '',blocker TEXT DEFAULT '',
 next_step TEXT DEFAULT '',version INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS project_folders(project INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
 size_bytes INTEGER NOT NULL, modified_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS goals(id INTEGER PRIMARY KEY,title TEXT NOT NULL,criterion TEXT NOT NULL,
 priority INTEGER NOT NULL,due TEXT,next_step TEXT NOT NULL,status TEXT DEFAULT 'active',version INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS links(goal INTEGER REFERENCES goals,project INTEGER REFERENCES projects,PRIMARY KEY(goal,project));
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY,title TEXT NOT NULL,goal INTEGER REFERENCES goals,
 project INTEGER REFERENCES projects,scheduled TEXT NOT NULL,status TEXT DEFAULT 'open',version INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS schedule(task INTEGER REFERENCES tasks,day TEXT NOT NULL,outcome TEXT NOT NULL,
 target TEXT,PRIMARY KEY(task,day));
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,key TEXT UNIQUE NOT NULL,day TEXT NOT NULL,
 project INTEGER REFERENCES projects,goal INTEGER REFERENCES goals,title TEXT NOT NULL,kind TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chat_digest(event INTEGER PRIMARY KEY REFERENCES events ON DELETE CASCADE,
 canonical INTEGER NOT NULL,summary TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chat_notes(event INTEGER PRIMARY KEY REFERENCES events ON DELETE CASCADE,
 through INTEGER NOT NULL,summary TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS chat_tasks(chat TEXT NOT NULL,task INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
 PRIMARY KEY(chat,task));
CREATE TABLE IF NOT EXISTS chat_results(result INTEGER PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,
 chat TEXT NOT NULL,task INTEGER REFERENCES tasks(id) ON DELETE SET NULL);
CREATE TRIGGER IF NOT EXISTS forget_chat_representative AFTER DELETE ON events WHEN OLD.kind='AI 会话'
 BEGIN DELETE FROM chat_digest WHERE canonical=OLD.id; END;
CREATE VIEW IF NOT EXISTS daily_activity AS SELECT e.*,d.summary FROM events e LEFT JOIN chat_digest d ON e.id=d.event
 WHERE d.event IS NULL OR d.event=d.canonical;
CREATE INDEX IF NOT EXISTS events_day ON events(day);
CREATE TABLE IF NOT EXISTS sources(event INTEGER REFERENCES events ON DELETE CASCADE,source TEXT NOT NULL,
 PRIMARY KEY(event,source));
CREATE TABLE IF NOT EXISTS files(project INTEGER,path TEXT,stamp TEXT,PRIMARY KEY(project,path));
CREATE TABLE IF NOT EXISTS file_changes(project INTEGER,day TEXT,path TEXT,PRIMARY KEY(project,day,path));
CREATE TABLE IF NOT EXISTS repos(project INTEGER,path TEXT,head TEXT,PRIMARY KEY(project,path));
CREATE TABLE IF NOT EXISTS commits(project INTEGER,repo TEXT,sha TEXT,event INTEGER REFERENCES events,
 PRIMARY KEY(project,repo,sha));
CREATE TABLE IF NOT EXISTS reports(project INTEGER,path TEXT,stamp TEXT,PRIMARY KEY(project,path));
""" + REVIEW_SCHEMA + ";"


def connect(home):
    db = sqlite3.connect(home / "assistant.sqlite3", timeout=60)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    # Upgrade existing installations before their first read or automatic scan.
    if db.execute(
        """SELECT 1 FROM sqlite_master WHERE name='events' AND
           (SELECT count(*) FROM sqlite_master WHERE name IN ('daily_activity','reviews','project_folders','chat_tasks','chat_results')) < 5"""
    ).fetchone():
        db.executescript(SCHEMA)
    return db


def project_list(db):
    return rows(
        db,
        """SELECT p.*, f.size_bytes, f.modified_at,
                  (SELECT max(day) FROM events e WHERE e.project=p.id) last_day
           FROM projects p LEFT JOIN project_folders f ON f.project=p.id
           ORDER BY last_day DESC,p.path COLLATE NOCASE""",
    )


def goal_list(db):
    goals = rows(db, "SELECT * FROM goals ORDER BY status,priority,due IS NULL,due,id")
    for g in goals:
        g["projects"] = [
            r[0] for r in db.execute("SELECT project FROM links WHERE goal=?", (g["id"],))
        ]
    return goals


TASK_SCHEDULE = """SELECT t.*,s.outcome,s.target,
    (SELECT count(*) FROM schedule prior
     WHERE prior.task=t.id AND prior.outcome='deferred' AND prior.day<s.day) AS overdue_days
    FROM schedule s JOIN tasks t ON s.task=t.id"""


def tasks_on(db, when):
    return rows(
        db, TASK_SCHEDULE + " WHERE s.day=? ORDER BY t.id", (when,),
    )


def evidence(db, start, end):
    result = rows(
        db,
        "SELECT * FROM daily_activity WHERE day BETWEEN ? AND ? ORDER BY day DESC,id DESC",
        (start, end),
    )
    for e in result:
        e["sources"] = [
            s[0]
            for s in db.execute(
                "SELECT source FROM sources WHERE event=? ORDER BY source", (e["id"],)
            )
        ]
        if e["kind"] == "AI 会话":
            parts = (e.get("key") or "").split(":")
            e["client"] = parts[1] if len(parts) > 2 and parts[0] == "chat" else ""
            e["linked_tasks"] = rows(db, """SELECT DISTINCT t.id,t.title,t.scheduled,t.status
                FROM chat_tasks l JOIN tasks t ON t.id=l.task
                JOIN events c ON c.key=l.chat LEFT JOIN chat_digest d ON d.event=c.id
                WHERE COALESCE(d.canonical,c.id)=? ORDER BY t.scheduled,t.id""", (e["id"],))
            e["linked_results"] = rows(db, """SELECT r.id,r.title,r.day FROM chat_results l
                JOIN events r ON r.id=l.result JOIN events c ON c.key=l.chat
                LEFT JOIN chat_digest d ON d.event=c.id
                WHERE COALESCE(d.canonical,c.id)=? ORDER BY r.day,r.id""", (e["id"],))
        elif e["kind"] == "成果":
            link = db.execute("""SELECT c.day,COALESCE(d.canonical,c.id) id
                FROM chat_results l JOIN events c ON c.key=l.chat
                LEFT JOIN chat_digest d ON d.event=c.id WHERE l.result=?""", (e["id"],)).fetchone()
            if link:
                e["conversation"] = dict(link)
    return result


def recommendations(db, when):
    candidates = rows(
        db,
        """SELECT g.* FROM goals g WHERE status='active'
        AND NOT EXISTS(SELECT 1 FROM tasks t JOIN schedule s ON s.task=t.id
                       WHERE t.goal=g.id AND s.day=? AND s.outcome IN ('open','done'))
        AND (NOT EXISTS(SELECT 1 FROM links WHERE goal=g.id) OR EXISTS(
             SELECT 1 FROM links l JOIN projects p ON p.id=l.project
             WHERE l.goal=g.id AND p.state='tracked' AND p.blocker=''))
        ORDER BY priority,due IS NULL,due,id""",
        (when,),
    )
    result = []
    for goal in candidates:
        step = goal["next_step"].strip()
        task = db.execute(
            """SELECT t.* FROM tasks t WHERE goal=? AND status='open'
            AND (?='' OR title=?) ORDER BY scheduled,id LIMIT 1""",
            (goal["id"], step, step),
        ).fetchone()
        if task:
            # Respect a deliberate move away from this date and project-specific blockers.
            if db.execute(
                "SELECT 1 FROM schedule WHERE task=? AND day=? AND outcome='moved'",
                (task["id"], when),
            ).fetchone():
                continue
            if (
                task["project"]
                and db.execute(
                    "SELECT 1 FROM projects WHERE id=? AND (state<>'tracked' OR blocker<>'')",
                    (task["project"],),
                ).fetchone()
            ):
                continue
            title, source = task["title"], "已排任务"
        elif step:
            title, source = step, "目标下一步"
        else:
            title = "核对验收进度：" + goal["criterion"][:150]
            source = "根据完成标准建议"
            if db.execute(
                "SELECT 1 FROM tasks WHERE goal=? AND title=? AND status='done'",
                (goal["id"], title),
            ).fetchone():
                continue
        result.append(
            dict(
                goal,
                suggested_title=title,
                source=source,
                task_id=task["id"] if task else None,
                task_version=task["version"] if task else None,
                scheduled=task["scheduled"] if task else None,
            )
        )
        if len(result) == 3:
            break
    return result


def add_event(db, key, when, project, goal, title, kind, source):
    db.execute(
        """INSERT INTO events(key,day,project,goal,title,kind) VALUES(?,?,?,?,?,?)
                  ON CONFLICT(key) DO NOTHING""",
        (key, when, project, goal, title, kind),
    )
    eid = db.execute("SELECT id FROM events WHERE key=?", (key,)).fetchone()[0]
    db.execute("INSERT OR IGNORE INTO sources VALUES(?,?)", (eid, source))
    return eid


def reference(db, project, sha):
    import re

    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", sha):
        raise ValueError("提交引用应为至少七位十六进制 SHA")
    hits = db.execute(
        "SELECT DISTINCT event FROM commits WHERE project=? AND sha LIKE ?",
        (project, sha.lower() + "%"),
    ).fetchall()
    if len(hits) != 1:
        raise ValueError("请先扫描项目并提供可唯一识别的提交")
    return hits[0][0]


def related(db, data):
    goal, project = data.get("goal") or None, data.get("project") or None
    if goal:
        selected(db, "goals", goal)
    if project:
        selected(db, "projects", project)
    return goal, project


def move_task(db, task_id, origin, target, outcome):
    db.execute(
        "UPDATE schedule SET outcome=?,target=? WHERE task=? AND day=?",
        (outcome, target, task_id, origin),
    )
    db.execute("INSERT OR REPLACE INTO schedule VALUES(?,?,'open',NULL)", (task_id, target))
    db.execute("UPDATE tasks SET scheduled=?,version=version+1 WHERE id=?", (target, task_id))


def rollover_tasks(db, when):
    """Advance unfinished tasks one day at a time, preserving missed dates."""
    overdue = db.execute(
        "SELECT id,scheduled FROM tasks WHERE status='open' AND scheduled<?", (when,),
    ).fetchall()
    for task_id, origin in overdue:
        while origin < when:
            target = (date.fromisoformat(origin) + timedelta(days=1)).isoformat()
            move_task(db, task_id, origin, target, "deferred")
            origin = target


def mutate(db, op, data):
    if op in ("goal-add", "goal-edit"):
        old = existing(db, "goals", data) if op == "goal-edit" else {}
        value = {**old, **data}
        title, criterion = string(value, "title", True), string(value, "criterion", True)
        priority, status = int(value.get("priority", 2)), value.get("status", "active")
        if priority not in (1, 2, 3) or status not in STATES:
            raise ValueError("无效的优先级或状态")
        args = (
            title,
            criterion,
            priority,
            day(value["due"]) if value.get("due") else None,
            string(value, "next_step"),
            status,
        )
        if old:
            gid = old["id"]
            db.execute(
                "UPDATE goals SET title=?,criterion=?,priority=?,due=?,next_step=?,status=?,version=version+1 WHERE id=?",
                (*args, gid),
            )
        else:
            gid = db.execute(
                "INSERT INTO goals(title,criterion,priority,due,next_step,status) VALUES(?,?,?,?,?,?)",
                args,
            ).lastrowid
        if "projects" in data:
            db.execute("DELETE FROM links WHERE goal=?", (gid,))
            for pid in set(data["projects"]):
                selected(db, "projects", pid)
                db.execute("INSERT INTO links VALUES(?,?)", (gid, pid))
        milestones = data.get("milestones", [])
        if not isinstance(milestones, list) or any(not isinstance(m, dict) for m in milestones):
            raise ValueError("里程碑应包含日期和任务")
        for milestone in milestones:
            mutate(db, "task-add", {
                "goal": gid,
                "title": milestone.get("title"),
                "day": day(milestone.get("day")),
            })
        return gid
    if op == "project-edit":
        p = existing(db, "projects", data)
        value = {**p, **data}
        if value["state"] not in PROJECT_STATES:
            raise ValueError("无效的项目状态")
        result = string(value, "result")
        if result and result != p["result"]:
            add_event(
                db,
                f"project:{p['id']}:{p['version']}",
                today(),
                p["id"],
                None,
                result,
                "成果",
                "项目交接",
            )
        db.execute(
            """UPDATE projects SET state=?,stage=?,result=?,blocker=?,next_step=?,version=version+1 WHERE id=?""",
            (
                value["state"],
                *(string(value, k) for k in ("stage", "result", "blocker", "next_step")),
                p["id"],
            ),
        )
        return p["id"]
    if op == "task-add":
        goal, project = related(db, data)
        when = day(data.get("day", today()))
        if "suggestion_version" in data:
            candidate = next((r for r in recommendations(db, when) if r["id"] == goal), None)
            if (
                not candidate
                or candidate["version"] != data["suggestion_version"]
                or candidate["suggested_title"] != data.get("title")
                or candidate["task_id"] != data.get("task_id")
                or candidate["task_version"] != data.get("task_version")
            ):
                raise Conflict("建议或排期已更新，请刷新工作台")
            if candidate["task_id"] is not None:
                return mutate(
                    db,
                    "task-move",
                    {"id": candidate["task_id"], "version": candidate["task_version"], "day": when},
                )
        tid = db.execute(
            "INSERT INTO tasks(title,goal,project,scheduled) VALUES(?,?,?,?)",
            (string(data, "title", True), goal, project, when),
        ).lastrowid
        db.execute("INSERT INTO schedule VALUES(?,?,'open',NULL)", (tid, when))
        return tid
    if op in ("task-move", "task-done"):
        t = existing(db, "tasks", data)
        if t["status"] != "open":
            raise Conflict("任务已完成")
        tid, origin = t["id"], t["scheduled"]
        if op == "task-move":
            target = day(data.get("day"))
            if target == origin:
                return tid
            move_task(db, tid, origin, target, "moved")
        else:
            when = day(data.get("day", today()))
            title = string(data, "result") or t["title"]
            db.execute("UPDATE tasks SET status='done',version=version+1 WHERE id=?", (tid,))
            db.execute(
                "UPDATE schedule SET outcome='done',target=? WHERE task=? AND day=?",
                (when, tid, origin),
            )
            add_event(
                db, f"task:{tid}", when, t["project"], t["goal"], title, "成果", f"任务 #{tid}"
            )
            db.execute(
                "UPDATE goals SET next_step='',version=version+1 WHERE id=? AND next_step=?",
                (t["goal"], t["title"]),
            )
            if t["project"]:
                db.execute(
                    "UPDATE projects SET result=?,version=version+1 WHERE id=?",
                    (title, t["project"]),
                )
        return tid
    if op in ("chat-link", "chat-record"):
        chat = selected(db, "events", data.get("conversation"))
        if chat["kind"] != "AI 会话":
            raise ValueError("请选择一条 AI 会话")
        task_id = data.get("task")
        task = selected(db, "tasks", task_id) if task_id is not None or op == "chat-link" else None
        if task:
            db.execute("INSERT OR IGNORE INTO chat_tasks VALUES(?,?)", (chat["key"], task["id"]))
        if op == "chat-link":
            return task["id"]
        result = mutate(db, "record", {
            "title": data.get("title"),
            "day": data.get("day", chat["day"]),
            "goal": task["goal"] if task else data.get("goal"),
            "project": (task["project"] if task else None) or chat["project"],
            "source": f"AI 会话 · {chat['title']}",
        })
        db.execute("INSERT INTO chat_results VALUES(?,?,?)", (result, chat["key"], task_id))
        return result
    if op == "record":
        import uuid

        goal, project = related(db, data)
        title = string(data, "title", True)
        when = day(data.get("day", today()))
        source = string(data, "source") or "手动记录"
        sha = string(data, "commit")
        if sha:
            eid = reference(db, project, sha)
            db.execute("INSERT OR IGNORE INTO sources VALUES(?,?)", (eid, source + " · " + title))
            if goal:
                db.execute("UPDATE events SET goal=COALESCE(goal,?) WHERE id=?", (goal, eid))
        else:
            eid = add_event(
                db, "record:" + uuid.uuid4().hex, when, project, goal, title, "成果", source
            )
        if project:
            db.execute(
                "UPDATE projects SET result=?,version=version+1 WHERE id=?", (title, project)
            )
        return eid
    raise ValueError("未知操作")


def snapshot(db, current=None):
    current = current or today()
    out = [f"# AI私人助理 · {current}", "", "## 当前目标"]
    goals = goal_list(db)
    for g in goals:
        if g["status"] == "active":
            out.append(
                f"- #{g['id']} {g['title']}｜标准：{g['criterion']}｜优先级 {g['priority']}｜期限 {g['due'] or '未设'}｜下一步：{g['next_step'] or '待定'}"
            )
    if len(out) == 3:
        out.append("- 尚未设定目标。")
    out.extend(["", "## 今日计划"])
    tasks = tasks_on(db, current)
    for t in tasks:
        out.append(
            f"- #{t['id']} {t['title']}｜"
            + {"done": "已完成", "moved": "改期至 " + str(t["target"]),
               "deferred": "自动顺延至 " + str(t["target"]),
               "open": f"累计顺延 {t['overdue_days']} 天" if t["overdue_days"] else "待完成"}[
                t["outcome"]
            ]
        )
    if not tasks:
        out.append("- 今日尚未排入任务。")
    out.extend(["", "## 今日成果与活动"])
    events = evidence(db, current, current)
    out.extend(f"- {e['summary'] or e['title']}（{e['kind']}）" for e in events)
    if not events:
        out.append("- 暂无活动记录。")
    out.extend(["", "## 项目交接"])
    for p in project_list(db):
        if p["state"] != "ignored":
            out.append(
                f"- #{p['id']} {p['path']}｜{PROJECT_STATES[p['state']]}｜阶段：{p['stage'] or '待确认'}｜最近成果：{p['result'] or '待确认'}｜阻塞：{p['blocker'] or '未记录'}｜下一步：{p['next_step'] or '待定'}｜最近活动：{p['last_day'] or '未记录'}"
            )
    inventory = inventory_snapshot(db)
    out.extend(["", "## 共享技能", "", "来源：" + inventory["source"]])
    if inventory["message"]:
        out.append(inventory["message"])
    else:
        out.append(
            f"共 {len(inventory['skills'])} 个。各 agent 优先读取以下入口；安装位置与同名说明差异可用 assistantctl skills 查询。"
        )
        for skill in inventory["skills"]:
            out.append(f"- {skill['name']} · {skill['entry'] or '入口不可读'}")
    return "\n".join(out) + "\n"


def publish(home, text):
    target = home / "当前状态.md"
    if target.exists() and target.read_text(encoding="utf-8") == text:
        return
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=home, delete=False) as f:
        name = f.name
        try:
            f.write(text)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise
    try:
        os.replace(name, target)
    finally:
        Path(name).unlink(missing_ok=True)


@contextmanager
def write_home(home):
    db = connect(home)
    try:
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
        # Re-read under a write reservation so overlapping processes cannot publish an older snapshot.
        db.execute("BEGIN IMMEDIATE")
        publish(home, snapshot(db))
        db.commit()
    finally:
        db.close()


def view(db, when, year, include_reviews=False, review_month=None):
    when = day(when)
    year = int(year)
    if not 1 <= year <= 9999:
        raise ValueError("无效的年份")
    start = date.fromisoformat(when)
    monday = start - timedelta(days=start.weekday())
    sunday = monday + timedelta(days=6)
    week = rows(
        db,
        """SELECT s.*,t.title,t.goal FROM schedule s JOIN tasks t ON t.id=s.task
                      WHERE s.day BETWEEN ? AND ? ORDER BY s.day,t.id""",
        (monday.isoformat(), sunday.isoformat()),
    )
    goals = goal_list(db)
    milestones = {g["id"]: [] for g in goals}
    for t in rows(
        db,
        TASK_SCHEDULE + " WHERE t.goal IS NOT NULL AND s.day=t.scheduled ORDER BY t.scheduled,t.id",
    ):
        milestones[t["goal"]].append(t)
    for g in goals:
        g["milestones"] = milestones[g["id"]]
    state = dict(
        today=today(),
        day=when,
        year=year,
        projects=project_list(db),
        goals=goals,
        tasks=tasks_on(db, when),
        events=evidence(db, when, when),
        suggestions=recommendations(db, when),
        calendar=rows(
            db,
            """SELECT day,count(*) n,count(DISTINCT project) projects FROM daily_activity
                                WHERE day BETWEEN ? AND ? GROUP BY day""",
            (f"{year:04}-01-01", f"{year:04}-12-31"),
        ),
        skill_inventory=inventory_snapshot(db),
        week=week,
        week_events=evidence(db, monday.isoformat(), sunday.isoformat()),
        scanned=(db.execute("SELECT value FROM config WHERE key='scanned'").fetchone() or [""])[0],
    )
    if include_reviews:
        state["reviews"] = calendar_reviews(db, start, date.fromisoformat(state["today"]), review_month)
    return state
