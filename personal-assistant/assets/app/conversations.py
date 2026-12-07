"""Import visible, workspace-scoped conversations from local AI clients."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from chat_summary import refresh
from core import ZONE, add_event, connect, rows

KIND = "AI 会话"
VISIBLE = ("userMessage", "agentMessage", "plan")


def project_for(cwd, root, projects, worktrees, root_project=None):
    if not cwd or not Path(cwd).is_absolute():
        return False
    path = Path(cwd).resolve()
    if path.is_relative_to(worktrees):
        # Verify the actual linked checkout; matching a project name would be ambiguous.
        for parent in (path, *path.parents):
            if not parent.is_relative_to(worktrees):
                break
            link = parent / ".git"
            if link.is_file():
                line = link.read_text(encoding="utf-8", errors="replace").strip()
                if line.startswith("gitdir: "):
                    path = (parent / line[8:]).resolve()
                break
    if not path.is_relative_to(root):
        return False
    parts = path.relative_to(root).parts
    if parts and parts[0] == "个人助理":
        return None
    if root_project is not None:
        return projects.get(os.path.normcase(root_project), False)
    if not parts:
        return None
    return projects.get(os.path.normcase(parts[0]), False)


def plain(content):
    if isinstance(content, str):
        return content.strip()
    return "\n".join(
        part["text"].strip()
        for part in (content or [])
        if isinstance(part, dict)
        and str(part.get("type")).lower() in ("text", "input_text", "output_text")
        and isinstance(part.get("text"), str)
    ).strip()


def timestamp(value):
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000, ZONE)
    try:
        stamp = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
        return stamp.replace(tzinfo=stamp.tzinfo or timezone.utc).astimezone(ZONE)
    except (ValueError, TypeError):
        return None


def save(db, client, sid, pid, mid, stamp, role, body, title):
    if not body or not stamp or not sid or role not in ("user", "assistant"):
        return
    when = stamp.date().isoformat()
    key = f"chat:{client}:{sid}:{pid}:{when}"
    short = " ".join((title or body).split())[:110]
    event = add_event(db, key, when, pid, None, short, KIND, f"{client} · {sid}")
    changed = db.execute(
        """INSERT INTO chat_messages(event,msg,stamp,role,body) VALUES(?,?,?,?,?)
                  ON CONFLICT(event,msg) DO UPDATE SET body=excluded.body,role=excluded.role,stamp=excluded.stamp
                  WHERE body<>excluded.body OR stamp<>excluded.stamp OR role<>excluded.role""",
        (event, mid, stamp.isoformat(timespec="milliseconds"), role, body),
    )

    if changed.rowcount:
        db.execute("DELETE FROM chat_digest WHERE event=?", (event,))


def source_db(path):
    # Without an existing WAL pair, immutable reads avoid creating sidecars in the client directory.
    wal = Path(str(path) + "-wal").exists()
    shm = Path(str(path) + "-shm").exists()
    if wal and not shm:
        raise sqlite3.OperationalError("客户端索引正在切换，稍后重试")
    return sqlite3.connect(
        path.as_uri() + "?mode=ro" + ("" if wal else "&immutable=1"), uri=True, timeout=1
    )


def desktop(db, home, locate, indexed):
    state, history = home / "state_5.sqlite", home / "thread_history_1.sqlite"
    if not state.is_file() or not history.is_file():
        return
    with closing(source_db(state)) as index, closing(source_db(history)) as messages:
        for sid, cwd, title, source in index.execute("SELECT id,cwd,title,source FROM threads"):
            pid = locate(cwd)
            if pid is False or "subagent" in str(source).lower():
                continue
            last = messages.execute(
                """SELECT max(updated_at_ordinal) FROM thread_items WHERE thread_id=?
                                     AND item_type IN ('userMessage','agentMessage','plan')""",
                (sid,),
            ).fetchone()[0]
            if last is None:
                continue
            indexed.add(sid)
            key = f"desktop:{sid}:{pid}"
            row = db.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
            cursor = int(row[0]) if row and int(row[0]) <= last else -1
            if not row:
                # Desktop user item IDs may differ from rollout message IDs.
                prefix = f"chat:Codex:{sid}:{pid}:"
                db.execute(
                    "DELETE FROM chat_messages WHERE event IN (SELECT id FROM events WHERE substr(key,1,?)=?)",
                    (len(prefix), prefix),
                )
            if last == cursor:
                continue
            for mid, ms, raw in messages.execute(
                """SELECT item_id,created_at_ms,item_json FROM thread_items
                    WHERE thread_id=? AND item_type IN ('userMessage','agentMessage','plan') AND updated_at_ordinal>?
                    ORDER BY rollout_ordinal""",
                (sid, cursor),
            ):
                item = json.loads(raw)
                role = "user" if item["type"] == "userMessage" else "assistant"
                save(
                    db,
                    "Codex",
                    sid,
                    pid,
                    mid,
                    timestamp(ms),
                    role,
                    plain(item.get("text") or item.get("content")),
                    title,
                )
            if not row:
                db.execute(
                    "DELETE FROM events WHERE substr(key,1,?)=? AND NOT EXISTS(SELECT 1 FROM chat_messages WHERE event=events.id)",
                    (len(prefix), prefix),
                )
            db.execute("INSERT OR REPLACE INTO config VALUES(?,?)", (key, str(last)))


def visible_input(body):
    return not body.lstrip().startswith(
        (
            "# AGENTS.md instructions",
            "<environment_context>",
            "<permissions instructions>",
            "<local-command-",
            "<command-name>",
            "<system-reminder>",
            "<subagent_notification>",
        )
    )


def transcript(db, path, client, locate, indexed, scope):
    stat = path.stat()
    key = f"chatfile:{client}:{path}"
    row = db.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    identity = f"{scope}:{stat.st_ino}"
    offset = 0
    cwd = sid = title = ""
    if row:
        prev = json.loads(row[0])
        if prev["identity"] == identity and prev["offset"] <= stat.st_size:
            offset, cwd, sid, title = (prev[k] for k in ("offset", "cwd", "sid", "title"))
            if offset == stat.st_size and prev["mtime"] == stat.st_mtime_ns:
                return
            if offset == stat.st_size:
                offset = 0
    relevant = bool(row)
    with path.open("rb") as f:
        f.seek(offset)
        while True:
            start = f.tell()
            line = f.readline()
            if not line.endswith(b"\n"):
                offset = start
                break
            try:
                r = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if not isinstance(r, dict):
                continue
            x = r.get("payload") or {}
            if client == "Codex":
                if r.get("type") == "session_meta":
                    cwd, sid = x.get("cwd", ""), x.get("id", "")
                    if (
                        sid in indexed
                        or db.execute(
                            "SELECT 1 FROM config WHERE key=?", (f"desktop:{sid}:{locate(cwd)}",)
                        ).fetchone()
                        or "subagent" in str(x.get("source", "")).lower()
                    ):
                        return
                    if locate(cwd) is False:
                        return
                if r.get("type") == "turn_context":
                    cwd = x.get("cwd", cwd)
                if r.get("type") != "response_item" or x.get("type") != "message":
                    continue
                role = x.get("role")
                if role not in ("user", "assistant"):
                    continue
                content = x.get("content") or []
                body = "\n".join(
                    text
                    for part in content
                    if (text := plain([part])) and (role != "user" or visible_input(text))
                )
                mid = x.get("id")
            else:
                role = r.get("type")
                if role not in ("user", "assistant") or r.get("isMeta") or r.get("isSidechain"):
                    continue
                cwd, sid = r.get("cwd", ""), r.get("sessionId", "")
                body = plain((r.get("message") or {}).get("content"))
                mid = r.get("uuid")
                if role == "user" and not visible_input(body):
                    continue
            pid = locate(cwd)
            if pid is False or not sid or not body:
                continue
            relevant = True
            if not title and role == "user":
                title = " ".join(body.split())[:110]
            stamp = timestamp(r.get("timestamp"))
            mid = mid or hashlib.sha256(f"{role}:{r.get('timestamp')}:{body}".encode()).hexdigest()
            save(db, client, sid, pid, mid, stamp, role, body, title)
    if not relevant:
        return
    db.execute(
        "INSERT OR REPLACE INTO config VALUES(?,?)",
        (
            key,
            json.dumps(
                dict(
                    identity=identity,
                    offset=offset,
                    cwd=cwd,
                    sid=sid,
                    title=title,
                    mtime=stat.st_mtime_ns,
                )
            ),
        ),
    )


def collect(db, root):
    db.execute("""CREATE TABLE IF NOT EXISTS chat_messages(event INTEGER REFERENCES events ON DELETE CASCADE,
            msg TEXT,stamp TEXT NOT NULL,role TEXT NOT NULL,body TEXT NOT NULL,PRIMARY KEY(event,msg))""")
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser()
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").expanduser()
    projects = {
        os.path.normcase(p): i
        for i, p in db.execute("SELECT id,path FROM projects WHERE state='tracked'")
    }
    row = db.execute("SELECT value FROM config WHERE key='root_project'").fetchone()
    root_project = row[0] if row else None
    scope_parts = (root, sorted(projects.items())) if row is None else (root, sorted(projects.items()), root_project)
    scope = hashlib.sha256(str(scope_parts).encode()).hexdigest()
    cache = {}

    def locate(cwd):
        if cwd not in cache:
            cache[cwd] = project_for(cwd, root, projects, codex / "worktrees", root_project)
        return cache[cwd]

    indexed = set()
    errors = []
    try:
        desktop(db, codex, locate, indexed)
    except (sqlite3.Error, OSError, ValueError) as err:
        errors.append("Codex 会话索引：" + str(err))
    for folder, pattern, client in (
        (codex / "sessions", "**/*.jsonl", "Codex"),
        (codex / "archived_sessions", "**/*.jsonl", "Codex"),
        (claude / "projects", "*/*.jsonl", "Claude Code"),
    ):
        for path in folder.glob(pattern):
            if path.is_symlink():
                continue
            try:
                transcript(db, path, client, locate, indexed, scope)
            except (OSError, ValueError) as err:
                errors.append(f"{client} 会话 {path.name}：{err}")
    refresh(db)
    return errors


def conversation(home, event):
    with closing(connect(home)) as db:
        item = db.execute(
            "SELECT title,day FROM events WHERE id=? AND kind=?", (event, KIND)
        ).fetchone()
        if not item:
            raise ValueError("会话不存在")
        return dict(
            item,
            messages=rows(
                db,
                "SELECT stamp,role,body FROM chat_messages WHERE event=? ORDER BY stamp,rowid",
                (event,),
            ),
        )
