"""Portable black-box acceptance checks. Uses a private fixture, never real projects."""

import hashlib
import json
import os
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen

SOURCE = Path(__file__).resolve().parents[1]
TODAY = datetime.now(timezone(timedelta(hours=8))).date()
DAY = TODAY.isoformat()


def checksum(folder):
    def signature(p):
        return (
            (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
            if p.is_file()
            else "dir"
        )

    return {p.relative_to(folder).as_posix(): signature(p) for p in folder.rglob("*")}


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        scratch = (
            Path(tempfile.gettempdir()) / "com.codex" if os.name == "nt" else Path("/tmp/com.codex")
        )
        scratch.mkdir(exist_ok=True, parents=True)
        temp = tempfile.TemporaryDirectory(dir=scratch, prefix="assistant-验收 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "中文 Projects"
        self.project = self.root / "一个 项目"
        self.repo = self.project / "内层"
        self.repo.mkdir(parents=True)
        self.home = self.root / "个人助理"
        self.git("init", "--quiet")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@localhost")
        for i in range(2):
            (self.repo / "app.py").write_text(str(i), encoding="utf-8")
            self.git("add", "app.py")
            self.git("-c", "commit.gpgsign=false", "commit", "--quiet", "-m", f"成果 {i}")
        self.sha = self.git("rev-parse", "HEAD").strip()
        docs = self.project / "daily-report"
        docs.mkdir()
        (docs / (DAY + ".md")).write_text("# 日报\ncommit: " + self.sha[:8], encoding="utf-8")
        (self.root / "备份").mkdir()
        self.baseline = checksum(self.project)
        self.server = None
        self.addCleanup(self.stop)
        if os.name != "nt":
            modes = [(p, p.stat().st_mode) for p in [self.project, *self.project.rglob("*")]]
            for p, mode in modes:
                p.chmod(stat.S_IMODE(mode) & ~0o222)
            self.addCleanup(lambda: [p.chmod(stat.S_IMODE(mode)) for p, mode in modes])
        self.init()

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], encoding="utf-8")

    def init(self):
        r = self.run_cli(SOURCE, "init", "--root", str(self.root))
        self.assertEqual(r["scan_errors"], [])

    def run_cli(self, app, *args, data=None):
        result = subprocess.run(
            [sys.executable, str(app / "assistantctl.py"), *args],
            input=json.dumps(data, ensure_ascii=False) if data else None,
            encoding="utf-8",
            capture_output=True,
            check=True,
        )
        return result.stdout if "status" in args else json.loads(result.stdout)

    def cli(self, *args, data=None):
        return self.run_cli(self.home, *args, data=data)

    def change(self, op, **data):
        return self.cli("apply", op, data=data)["id"]

    def start(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.server = subprocess.Popen(
            [sys.executable, str(self.home / "assistantctl.py"), "serve", "--port", str(port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(100):
            try:
                with urlopen(self.url + "/api/health", timeout=1) as r:
                    self.assertEqual(json.load(r)["home"], str(self.home.resolve()))
                return
            except OSError:
                if self.server.poll() is not None:
                    self.fail("本地服务启动失败")
                time.sleep(0.05)
        self.fail("服务就绪超时")

    def stop(self):
        if self.server:
            self.server.terminate()
            self.server.wait(timeout=10)
            self.server = None

    def state(self, when=DAY):
        with urlopen(self.url + "/api/state?day=" + when) as r:
            return json.load(r)

    def test_goal_milestones_share_calendar_tasks(self):
        first, second, later = [
            (TODAY + timedelta(days=n)).isoformat() for n in (8, 16, 30)
        ]
        goal = self.change("goal-add", title="学习备考", criterion="通过考试", due=later,
                           milestones=[{"title": "模拟", "day": second}])
        existing = self.change("task-add", title="完成课程", day=first, goal=goal)
        self.start()

        def milestones():
            return next(g for g in self.state()["goals"] if g["id"] == goal)["milestones"]

        course, mock = milestones()
        self.assertEqual((course["id"], course["scheduled"]), (existing, first))
        self.assertEqual((mock["title"], mock["scheduled"]), ("模拟", second))
        self.assertEqual(self.state(first)["tasks"][0]["id"], existing)
        self.assertEqual(self.state(second)["tasks"][0]["id"], mock["id"])

        self.change("task-move", id=mock["id"], version=mock["version"], day=later)
        moved = milestones()[1]
        self.assertEqual((moved["id"], moved["scheduled"]), (mock["id"], later))
        self.assertEqual(self.state(second)["tasks"][0]["outcome"], "moved")
        self.change("task-done", id=moved["id"], version=moved["version"], day=later)
        self.assertEqual(milestones()[1]["outcome"], "done")

        current = next(g for g in self.state()["goals"] if g["id"] == goal)
        with self.assertRaises(subprocess.CalledProcessError):
            self.change("goal-edit", id=goal, version=current["version"], title="未保存",
                        milestones=[{"title": "有效任务", "day": later},
                                    {"title": "无效任务", "day": "2027-02-30"}])
        saved = next(g for g in self.state()["goals"] if g["id"] == goal)
        self.assertEqual(saved["title"], "学习备考")
        self.assertEqual(len(saved["milestones"]), 2)

    def test_unfinished_tasks_roll_forward_with_history(self):
        missed = (TODAY - timedelta(days=4)).isoformat()
        next_day = (TODAY - timedelta(days=3)).isoformat()
        future = (TODAY + timedelta(days=1)).isoformat()
        goal = self.change("goal-add", title="学习备考", criterion="通过考试")
        carried = self.change("task-add", title="补完第一章", day=missed, goal=goal)
        finished = self.change("task-add", title="已完成的准备", day=missed)
        self.change("task-done", id=finished, version=1, day=missed)
        scheduled = self.change("task-add", title="明日计划", day=future)
        self.start()

        current, = self.state()["tasks"]
        self.assertEqual((current["id"], current["outcome"], current["overdue_days"]),
                         (carried, "open", 4))
        self.assertEqual(self.state()["tasks"], [current])
        original = next(t for t in self.state(missed)["tasks"] if t["id"] == carried)
        self.assertEqual((original["outcome"], original["target"]), ("deferred", next_day))
        self.assertEqual(self.state(next_day)["tasks"][0]["outcome"], "deferred")
        self.assertEqual(self.state(future)["tasks"][0]["id"], scheduled)
        milestone, = next(g for g in self.state()["goals"] if g["id"] == goal)["milestones"]
        self.assertEqual((milestone["scheduled"], milestone["overdue_days"]), (DAY, 4))

        self.change("task-done", id=carried, version=current["version"], day=DAY)
        self.assertEqual(self.state()["tasks"][0]["outcome"], "done")
        self.assertEqual([t["id"] for t in self.state(future)["tasks"]], [scheduled])

    def test_old_archive_recovers_cross_week_deferral(self):
        result = subprocess.run(
            [sys.executable, "-B", "-c", """
from datetime import date, datetime
from pathlib import Path
from core import ZONE, mutate, rollover_tasks, write_home
from reviews import calendar_reviews, refresh_reviews

with write_home(Path.cwd()) as db:
    sunday, monday = date(2025, 12, 28), date(2025, 12, 29)
    goal = mutate(db, 'goal-add', dict(title='发布试点', criterion='完成验收'))
    task = mutate(db, 'task-add', dict(title='核对结果', goal=goal, day=sunday.isoformat()))
    now = datetime(2025, 12, 29, 8, tzinfo=ZONE)
    refresh_reviews(db, now)
    db.execute("UPDATE reviews SET report=json_remove(report,'$.deferred')")
    rollover_tasks(db, monday.isoformat())
    refresh_reviews(db, now)
    report = calendar_reviews(db, sunday, monday)
    week = report['week']
    assert week['status'] == 'archived'
    assert week['deferred'] == report['weekly_comparison']['latest']['deferred'] == 1
    assert week['moved'] == week['completed'] == 0
    assert any('未完成' in gap and '核对结果' in gap for gap in week['goals'][0]['gaps'])
    mutate(db, 'task-done', dict(id=task, version=2, day=monday.isoformat()))
    assert calendar_reviews(db, sunday, monday)['week'] == week
"""], cwd=self.home, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_upgrade_preserves_database_and_backs_up_program(self):
        goal = self.change("goal-add", title="保留目标", criterion="保留验收")
        task = self.change("task-add", title="保留任务", goal=goal, day=DAY)
        old = self.home / "web/index.html"
        old.write_text("旧版页面", encoding="utf-8")
        database = self.home / "assistant.sqlite3"
        before = database.read_bytes()
        result = self.run_cli(SOURCE, "upgrade", "--root", str(self.root))
        self.assertEqual(result["updated"], ["web/index.html"])
        backup = Path(result["backup"])
        self.assertEqual((backup / "web/index.html").read_text(encoding="utf-8"), "旧版页面")
        self.assertEqual(database.read_bytes(), before)
        with sqlite3.connect(backup / database.name) as db:
            self.assertEqual(db.execute("SELECT id FROM tasks").fetchone()[0], task)
        self.assertEqual(old.read_bytes(), (SOURCE / "web/index.html").read_bytes())
        self.assertIsNone(self.run_cli(SOURCE, "upgrade", "--root", str(self.root))["backup"])

    def test_conversation_links_task_and_records_traceable_result(self):
        goal = self.change("goal-add", title="发布试点", criterion="通过验收")
        task = self.change("task-add", title="完成试点", goal=goal, day=DAY)
        with sqlite3.connect(self.home / "assistant.sqlite3") as db:
            chat = db.execute(
                "INSERT INTO events(key,day,kind,title) VALUES(?,?,'AI 会话','演示会话')",
                ("chat:demo:1:None:" + DAY, DAY),
            ).lastrowid
        for _ in range(2):
            self.change("chat-link", conversation=chat, task=task)
        data = dict(conversation=chat, task=task, title="已核对试点反馈", request_id="fixture-chat")
        outcome = self.change("chat-record", **data)
        self.assertEqual(self.change("chat-record", **data), outcome)
        self.start()
        state = self.state()
        event = next(e for e in state["events"] if e["id"] == chat)
        self.assertEqual([t["id"] for t in event["linked_tasks"]], [task])
        self.assertEqual([r["id"] for r in event["linked_results"]], [outcome])
        record = next(e for e in state["events"] if e["id"] == outcome)
        self.assertEqual((record["goal"], record["conversation"]["id"]), (goal, chat))
        self.assertEqual(state["tasks"][0]["status"], "open")

    def test_weekly_and_annual_review_close_and_keep_history(self):
        result = subprocess.run(
            [sys.executable, "-c", """
from datetime import date, datetime
from pathlib import Path
from core import ZONE, add_event, mutate, write_home
from reviews import calendar_reviews, refresh_reviews

home = Path.cwd()
sunday = date(2025, 12, 28)
year_end = date(2025, 12, 31)

with write_home(home) as db:
    goal = mutate(db, 'goal-add', {'title': '发布试点', 'criterion': '获得一次验证'})
    task = mutate(db, 'task-add', {'title': '提交试点结果', 'day': '2025-12-26', 'goal': goal})
    add_event(db, 'fixture:file', '2025-12-27', None, goal, '普通文件变化', '文件', '测试')
    add_event(db, 'fixture:chat', '2025-12-28', None, None, '商议试点', 'AI 会话', '测试')
    refresh_reviews(db, datetime(2025, 12, 28, 19, 59, tzinfo=ZONE))
    live = calendar_reviews(db, sunday, sunday)['week']
    assert live['status'] == 'live' and live['unlinked'] == 1
    assert '缺少' in ' '.join(live['goals'][0]['gaps'])
    assert live['goals'][0]['good'].startswith('保留了')

    refresh_reviews(db, datetime(2025, 12, 28, 20, tzinfo=ZONE))
    assert calendar_reviews(db, sunday, sunday)['week']['status'] == 'closing'
    mutate(db, 'task-done', {'id': task, 'version': 1, 'day': '2025-12-28', 'result': '试点验收完成'})
    refresh_reviews(db, datetime(2025, 12, 29, 8, tzinfo=ZONE))
    weekly = calendar_reviews(db, sunday, year_end)['week']
    assert weekly['status'] == 'archived' and weekly['completed'] == 1
    assert weekly['goals'][0]['evidence'][0]['text'] == '试点验收完成'

    project = db.execute('SELECT id FROM projects ORDER BY id LIMIT 1').fetchone()[0]
    add_event(db, 'fixture:year', '2025-12-31', project, goal, '年度结果已确认', '成果', '测试')
    refresh_reviews(db, datetime(2025, 12, 31, 20, tzinfo=ZONE))
    assert calendar_reviews(db, year_end, year_end)['year']['status'] == 'closing'
    refresh_reviews(db, datetime(2026, 1, 2, 8, tzinfo=ZONE))
    reports = calendar_reviews(db, year_end, date(2026, 1, 2))
    assert reports['year']['status'] == 'archived'
    assert reports['year']['total'] == 4 and reports['year']['completed'] == 1
    assert {'start': '2025-12-22', 'end': '2025-12-28'} in reports['weeks']
    assert reports['annual_comparison']['positives'][0]['example']['title'] == '年度结果已确认'
    full_week = calendar_reviews(db, year_end, date(2026, 1, 5))['weekly_comparison']
    assert full_week['previous']['total'] == 3 and not full_week['partial']
    in_progress = calendar_reviews(db, year_end, year_end)['weekly_comparison']
    assert in_progress['partial'] and in_progress['previous']['end'] == '2025-12-24'
    assert in_progress['previous']['total'] == 0 and in_progress['latest']['total'] == 1
    january = calendar_reviews(db, date(2026, 1, 2), date(2026, 1, 2))['annual_comparison']
    assert january['comparisons'][1]['end'] == '2025-01-02' and january['comparisons'][1]['total'] == 0
    january_month = calendar_reviews(db, sunday, date(2026, 1, 2))['activity_month']
    december_month = calendar_reviews(db, sunday, date(2026, 1, 2), '2025-12')['activity_month']
    assert january_month['month'] == '2026-01' and december_month['month'] == '2025-12'
    assert january_month['weeks'][0] == december_month['weeks'][-1]
    assert january_month['weeks'][0]['counts'] == [0, 0, 1, 0, 0, None, None]
    assert december_month['activity_max'] == january_month['activity_max'] == 3
"""],
            cwd=self.home, capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.start()
        with urlopen(self.url + "/api/state?day=2025-12-28&reviews=1&review_month=2025-12") as response:
            saved = json.load(response)["reviews"]
        self.assertEqual(saved["week"]["status"], "archived")
        self.assertEqual(saved["year"]["status"], "archived")
        self.assertEqual(saved["activity_month"]["month"], "2025-12")

    def test_today_recommendations(self):
        future = (TODAY + timedelta(days=3)).isoformat()
        low = self.change("goal-add", title="低优先级", criterion="核对结果", priority=3, due=DAY)
        high = self.change("goal-add", title="高优先级", criterion="通过验收", priority=1)
        task = self.change("task-add", title="运行验收", goal=high, day=future)
        picks = self.cli("show")["suggestions"]
        self.assertEqual([p["id"] for p in picks], [high, low])
        def accept(p):
            return self.change("task-add", day=DAY, goal=p["id"], title=p["suggested_title"],
                               suggestion_version=p["version"],task_id=p["task_id"],task_version=p["task_version"])
        self.assertEqual(accept(picks[0]), task)
        with self.assertRaises(subprocess.CalledProcessError):
            accept(picks[0])
        self.assertEqual(self.cli("show","--day",future)["tasks"][0]["outcome"],"moved")
        self.assertIn("核对结果",picks[1]["suggested_title"])
        accept(picks[1])
        self.assertEqual(self.cli("show")["suggestions"],[])
        self.assertEqual(len(self.cli("show")["tasks"]),2)

    def test_install_handoff_calendar_and_restart(self):
        state = self.cli("show")
        self.assertEqual(len(state["projects"]), 1)
        pid = state["projects"][0]["id"]
        self.assertEqual(len(state["events"]), 2)
        self.assertTrue(any(len(e["sources"]) == 2 for e in state["events"]))
        g = self.change(
            "goal-add", title="复访用户", criterion="得到一次反馈", next_step="约访", projects=[pid]
        )
        self.assertEqual(self.cli("show")["suggestions"][0]["id"], g)
        future = (TODAY + timedelta(days=7)).isoformat()
        t = self.change("task-add", title="约访", goal=g, project=pid, day=DAY)
        self.change("task-move", id=t, version=1, day=future)
        self.change("record", title="调研完成", project=pid, goal=g, source="测试交接")
        self.change(
            "record", title="提交已验收", project=pid, goal=g, source="交接", commit=self.sha[:10]
        )
        self.init()
        self.start()
        d = self.state()
        self.assertEqual(d["tasks"][0]["outcome"], "moved")
        self.assertEqual(d["tasks"][0]["target"], future)
        self.assertEqual(len(d["events"]), 3)
        self.assertEqual(next(e for e in d["calendar"] if e["day"] == DAY)["n"], 3)
        self.assertIn("复访用户", self.cli("status"))
        f = self.state(future)
        self.assertEqual(f["tasks"][0]["goal"], g)
        self.assertEqual(f["events"], [])
        req = Request(
            self.url + "/api/apply",
            data=json.dumps(
                {
                    "op": "task-done",
                    "data": {"id": t, "version": 2, "day": future, "result": "访谈已完成"},
                }
            ).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(req) as response:
            self.assertEqual(json.load(response)["id"], t)
        self.stop()
        self.start()
        self.assertEqual(self.state(future)["tasks"][0]["outcome"], "done")
        self.assertEqual(self.state(future)["events"][0]["goal"], g)
        self.assertIn("访谈已完成", (self.home / "当前状态.md").read_text(encoding="utf-8"))
        self.assertEqual(checksum(self.project), self.baseline)
        self.assertEqual({p.name for p in self.root.iterdir()}, {"个人助理", "一个 项目", "备份"})

    def test_launcher_and_retry(self):
        if os.name == "nt":
            args = ["cmd.exe", "/d", "/c", "assistantctl.cmd", "show"]
        else:
            args = [str(self.home / "assistantctl"), "show"]
        result = subprocess.run(args, cwd=self.home, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout)["day"], DAY)
        args = dict(title="一次成果", day=DAY, request_id="test-retry")
        first = self.change("record", **args)
        self.assertEqual(self.change("record", **args), first)
        self.assertEqual(len(self.cli("show")["events"]), 3)

    def test_new_project_and_file_activity(self):
        project = self.root / "新项目"
        project.mkdir()
        self.cli("scan")
        p = next(p for p in self.cli("show")["projects"] if p["path"] == "新项目")
        self.assertEqual(p["state"], "pending")
        self.change("project-edit", id=p["id"], version=p["version"], state="tracked")
        # Establish baseline before generating changes.
        self.cli("scan")
        for name in ("a.md", "b.py"):
            (project / name).write_text("fixture", encoding="utf-8")
        self.cli("scan")
        self.cli("scan")
        e = [e for e in self.cli("show")["events"] if e["project"] == p["id"]]
        self.assertEqual(len(e), 1)
        self.assertEqual(set(e[0]["sources"]), {"a.md", "b.py"})
        for args in (
            ["init", "-q"],
            ["config", "user.name", "Fixture"],
            ["config", "user.email", "fixture@localhost"],
            ["add", "."],
            ["-c", "commit.gpgsign=false", "commit", "-qm", "完成修改"],
        ):
            subprocess.run(["git", "-C", str(project), *args], check=True)
        self.cli("scan")
        e = [e for e in self.cli("show")["events"] if e["project"] == p["id"]]
        self.assertEqual([v["kind"] for v in e], ["提交"])
        with self.assertRaises(subprocess.CalledProcessError):
            self.change("project-edit", id=p["id"], version=p["version"], stage="过期修改")


if __name__ == "__main__":
    unittest.main()
