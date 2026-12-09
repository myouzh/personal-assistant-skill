import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chat_summary import refresh, set_note
from conversations import collect, conversation, save, timestamp
from core import SCHEMA, ZONE, connect, mutate, view
from reviews import refresh_reviews
from scan import scan as scan_workspace
import scan_status


class ConversationTest(unittest.TestCase):
    def setUp(self):
        scratch = (
            Path(tempfile.gettempdir()) / "com.codex" if os.name == "nt" else Path("/tmp/com.codex")
        )
        scratch.mkdir(exist_ok=True, parents=True)
        temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.root = base / "项目"
        self.home = self.root / "个人助理"
        self.home.mkdir(parents=True)
        self.cx = base / "codex"
        self.cl = base / "claude"
        self.cx.mkdir()
        env = patch.dict(
            os.environ, {"CODEX_HOME": str(self.cx), "CLAUDE_CONFIG_DIR": str(self.cl)}
        )
        env.start()
        self.addCleanup(env.stop)
        self.db = connect(self.home)
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        self.db.execute("insert into projects(path,state) values('游戏','tracked')")
        self.db.execute("insert into projects(path,state) values('私有','ignored')")

    def scan(self):
        self.assertEqual(collect(self.db, self.root), [])
        self.db.commit()
        return self.db.execute("select count(*) from chat_messages").fetchone()[0]

    def test_status_filters_and_clears_provider_conversations(self):
        base = self.root.parent
        workbuddy, gemini = base / "workbuddy", base / "gemini"
        env = patch.dict(os.environ, {"WORKBUDDY_HOME": str(workbuddy), "GEMINI_HOME": str(gemini)})
        env.start()
        self.addCleanup(env.stop)
        project = self.root / "游戏"
        project.mkdir()
        current = datetime.now(ZONE)
        day = current.date().isoformat()

        def log(path, messages):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(json.dumps(m, ensure_ascii=False) + "\n" for m in messages),
                            encoding="utf-8")

        def message(sid, time, text, cwd=project):
            return dict(type="message", role="user", sessionId=sid, timestamp=time,
                        cwd=str(cwd), content=text)

        work_log = workbuddy / "projects" / "scope" / "new.jsonl"
        log(work_log, [message("wb-live", current.isoformat(), "工作记录"),
                       message("wb-old", "2020-01-01T08:00:00+08:00", "过去记录")])
        log(work_log.with_name("outside.jsonl"),
            [message("wb-outside", current.isoformat(), "其他工作区", base)])
        doubao = self.home / "imports" / "doubao" / "demo.jsonl"
        log(doubao, [message("db-live", current.isoformat(), "豆包示例")])
        antigravity = gemini / "antigravity"
        transcript = antigravity / "brain" / "ag-live" / ".system_generated" / "logs" / "transcript.jsonl"
        log(transcript, [dict(type="USER_INPUT", step_index=1, created_at=current.isoformat(), content="地图进展")])
        with closing(sqlite3.connect(antigravity / "conversation_summaries.db")) as meta:
            with meta:
                meta.execute("""CREATE TABLE conversation_summaries(
                    conversation_id, workspace_uris, parent_conversation_id)""")
                meta.execute("INSERT INTO conversation_summaries VALUES (?,?,NULL)",
                             ("ag-live", json.dumps([project.as_uri()])))
        log(self.cx / "sessions" / "old.jsonl", [
            dict(type="session_meta", payload=dict(id="cx-old", cwd=str(project))),
            dict(type="response_item", payload=dict(type="message", role="user",
                 content=[dict(type="input_text", text="过去的 Codex")]), timestamp="2020-01-01T08:00:00+08:00"),
        ])
        self.assertEqual(scan_status.settings(self.db)["sources"], ["Git", "Codex", "Claude Code"])
        scan_status.configure(self.db, dict(sources=list(scan_status.SOURCES), days=1))
        self.assertEqual(scan_workspace(self.db, self.root), [])
        self.assertEqual(scan_workspace(self.db, self.root), [])
        status = {s["source"]: s for s in scan_status.view(self.db)["sources"]}
        self.assertIn("超出回看", status["Codex"]["reason"])
        self.assertIn("未找到", status["Claude Code"]["reason"])
        self.assertIn("未找到 Git", status["Git"]["reason"])
        for source in ("Antigravity", "WorkBuddy", "豆包工作"):
            self.assertEqual(status[source]["count"], 1)
            self.assertTrue(status[source]["last_success"])
        chat = self.db.execute("SELECT id FROM events WHERE key GLOB 'chat:WorkBuddy:*'").fetchone()[0]
        result = mutate(self.db, "chat-record", dict(conversation=chat, title="已确认成果"))
        from datetime import timedelta
        refresh_reviews(self.db, current + timedelta(days=7))
        self.assertEqual(scan_status.clear_conversations(self.db, ["WorkBuddy"], date.fromisoformat(day)), 1)
        self.assertTrue(work_log.is_file())
        self.assertEqual(scan_workspace(self.db, self.root), [])
        self.assertEqual(scan_status.counts(self.db, "WorkBuddy"), 0)
        self.assertEqual(self.db.execute("SELECT title FROM events WHERE id=?", (result,)).fetchone()[0], "已确认成果")
        self.assertEqual(self.db.execute("SELECT source FROM sources WHERE event=?", (result,)).fetchone()[0],
                         "会话来源已清除")
        self.assertNotIn("工作记录", "".join(r[0] for r in self.db.execute("SELECT report FROM reviews")))
        scan_status.configure(self.db, dict(sources=["WorkBuddy"], days=0))
        self.assertEqual(scan_workspace(self.db, self.root), [])
        self.assertEqual(scan_status.counts(self.db, "WorkBuddy"), 2)
        self.assertEqual(scan_status.counts(self.db, "Antigravity"), 1)

    def test_logs_midnight_scope_partial_and_repeat(self):
        log = self.cx / "sessions" / "test.jsonl"
        log.parent.mkdir()

        def line(t, x, ts="2026-11-30T15:59:00Z"):
            return json.dumps(dict(type=t, payload=x, timestamp=ts)) + "\n"

        meta = line("session_meta", dict(id="one", cwd=str(self.root)))

        def message(role, body, ts):
            return line(
                "response_item",
                dict(type="message", role=role, content=[dict(type="text", text=body)]),
                ts,
            )

        public = message("user", "今天的计划", "2026-11-30T15:59:00Z")
        later = message("assistant", "继续讨论", "2026-11-30T16:01:00Z")
        log.write_bytes(
            (
                meta + public + message("developer", "hidden", "2026-11-30T15:59:01Z") + later[:-1]
            ).encode()
        )

        def claude(session, cwd, msg, role="user"):
            return (
                json.dumps(
                    dict(
                        sessionId=session,
                        cwd=str(cwd),
                        uuid=session + role,
                        type=role,
                        timestamp="2026-11-30T10:00:00Z",
                        message=dict(content=msg),
                    )
                )
                + "\n"
            )

        for name, cwd in (
            ("ok", self.root / "游戏"),
            ("other", self.root.parent),
            ("ignored", self.root / "私有"),
        ):
            d = self.cl / "projects" / name
            d.mkdir(parents=True)
            (d / "file.jsonl").write_text(
                claude(name, cwd, "问题")
                + claude(
                    name,
                    cwd,
                    [
                        dict(type="tool_result", content="hidden"),
                        dict(type="text", text="公开回复"),
                    ],
                    "assistant",
                ),
                encoding="utf-8",
            )
        self.assertEqual(self.scan(), 3)
        with log.open("ab") as f:
            f.write(b"\n")
        self.assertEqual(self.scan(), 4)
        self.assertEqual(self.scan(), 4)
        self.assertEqual(self.db.execute("select count(*) from events").fetchone()[0], 3)
        self.assertEqual(
            self.db.execute("select count(*) from events where day='2026-12-01'").fetchone()[0], 1
        )
        self.assertEqual(
            self.db.execute(
                "select count(*) from chat_messages where body like '%hidden%'"
            ).fetchone()[0],
            0,
        )

    def test_summary_groups_and_refresh(self):
        self.scan()
        when = timestamp("2026-11-30T10:00:00Z")

        def message(sid, pid, mid, body, role="assistant"):
            save(self.db, "Codex", sid, pid, mid, when, role, body, "同标题")

        def report():
            refresh(self.db)
            return view(self.db, "2026-11-30", 2026)

        for sid in ("one", "copy"):
            message(sid, 1, "u", "讨论上架安排", "user")
            message(sid, 1, "a", "审核仍在进行。")
        first = report()
        self.assertEqual(len(first["events"]), 1)
        self.assertIn("审核仍在进行", first["events"][0]["summary"])
        self.assertEqual(first["calendar"][0]["n"], 1)
        self.assertEqual(len(first["week_events"]), 1)
        set_note(self.db, first["events"][0]["id"], "已提交上架申请，等待审核。")
        self.assertEqual(report()["events"][0]["summary"], "已提交上架申请，等待审核。")
        message("one", None, "b", "审核已通过。")
        self.assertEqual(len(report()["events"]), 2)
        continued = next(e for e in report()["events"] if e["id"] == first["events"][0]["id"])
        self.assertIn("审核已通过", continued["summary"])
        self.assertEqual(report()["calendar"][0]["n"], 2)

    def test_desktop_without_rollout(self):
        with sqlite3.connect(self.cx / "state_5.sqlite") as index:
            index.execute("create table threads(id,cwd,title,source)")
            index.execute(
                "insert into threads values(?,?,?,?)", ("id", str(self.root), "讨论计划", "vscode")
            )
        with sqlite3.connect(self.cx / "thread_history_1.sqlite") as history:
            history.execute(
                "create table thread_items(thread_id,item_id,created_at_ms,item_json,item_type,updated_at_ordinal,rollout_ordinal)"
            )
            for i, (kind, body) in enumerate(
                (("userMessage", "问题"), ("agentMessage", "答复"), ("reasoning", "hidden"))
            ):
                item = {"type": kind, "text": body}
                history.execute(
                    "insert into thread_items values(?,?,?,?,?,?,?)",
                    ("id", str(i), 1796025180376, json.dumps(item), kind, i, i),
                )
        self.assertEqual(self.scan(), 2)
        self.assertEqual(self.scan(), 2)
        event = self.db.execute("select id from events").fetchone()[0]
        self.assertEqual(
            [m["body"] for m in conversation(self.home, event)["messages"]], ["问题", "答复"]
        )
        with sqlite3.connect(self.cx / "thread_history_1.sqlite") as history:
            history.execute(
                "update thread_items set item_json=?,updated_at_ordinal=3 where item_id='1'",
                (json.dumps({"type": "agentMessage", "text": "完整答复"}),),
            )
        self.assertEqual(self.scan(), 2)
        self.assertEqual(conversation(self.home, event)["messages"][-1]["body"], "完整答复")

    def test_antigravity_title_and_client(self):
        antigravity = self.home.parent / ".gemini" / "antigravity"
        transcript = antigravity / "brain" / "ag-title" / ".system_generated" / "logs" / "transcript.jsonl"
        transcript.parent.mkdir(parents=True)
        now = datetime.now(ZONE).isoformat(timespec="seconds")
        transcript.write_text(
            json.dumps(dict(type="USER_INPUT", step_index=1, created_at=now,
                            content="<USER_REQUEST>\n整理项目进展\n</USER_REQUEST>\n<ADDITIONAL_METADATA>x</ADDITIONAL_METADATA>")) + "\n",
            encoding="utf-8",
        )
        with closing(sqlite3.connect(antigravity / "conversation_summaries.db")) as meta:
            with meta:
                meta.execute("CREATE TABLE conversation_summaries(conversation_id, workspace_uris, parent_conversation_id, title)")
                meta.execute("INSERT INTO conversation_summaries VALUES (?,?,NULL,?)",
                             ("ag-title", json.dumps([self.root.as_uri()]), "项目进展梳理"))
        os.environ["GEMINI_HOME"] = str(self.home.parent / ".gemini")
        try:
            scan_status.configure(self.db, dict(sources=["Antigravity"], days=0))
            self.assertEqual(scan_workspace(self.db, self.root), [])
        finally:
            os.environ.pop("GEMINI_HOME", None)
        today_str = now[:10]
        events = view(self.db, today_str, int(today_str[:4]))["events"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["client"], "Antigravity")
        self.assertEqual(events[0]["title"], "项目进展梳理")
        self.assertEqual(events[0]["summary"], "讨论整理项目进展。")


if __name__ == "__main__":
    unittest.main()
