"""Import visible, workspace-scoped conversations from local AI clients."""

import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from chat_summary import refresh
from core import ZONE, add_event, connect, rows

KIND = "AI 会话"
VISIBLE = ("userMessage", "agentMessage", "plan")


def unwrap_user_request(text):
    match = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", text, re.S)
    return match.group(1).strip() if match else text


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
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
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
    if short:
        db.execute("UPDATE events SET title=? WHERE id=? AND title<>?", (short, event, short))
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


def desktop(db, home, locate, indexed, emit, since):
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
                    "DELETE FROM chat_messages WHERE event IN (SELECT id FROM events WHERE substr(key,1,?)=? AND day>=?)",
                    (len(prefix), prefix, since),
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
                emit(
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
                    "DELETE FROM events WHERE substr(key,1,?)=? AND day>=? AND NOT EXISTS(SELECT 1 FROM chat_messages WHERE event=events.id)",
                    (len(prefix), prefix, since),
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


def transcript(db, path, client, locate, indexed, scope, emit, workspace="", session="", session_title=""):
    stat = path.stat()
    key = f"chatfile:{client}:{path}"
    row = db.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    identity = f"{scope}:{stat.st_ino}"
    offset = 0
    cwd, sid, title = workspace, session, session_title
    if row:
        prev = json.loads(row[0])
        if prev["identity"] == identity and prev["offset"] <= stat.st_size:
            offset, cwd, sid, title = (prev[k] for k in ("offset", "cwd", "sid", "title"))
            if session_title:
                title = session_title
            if offset == stat.st_size and prev["mtime"] == stat.st_mtime_ns:
                if session_title and prev.get("title") != session_title:
                    db.execute(
                        "UPDATE events SET title=? WHERE kind=? AND key GLOB ?",
                        (session_title, KIND, f"chat:{client}:{sid}:*"),
                    )
                    prev["title"] = session_title
                    db.execute("INSERT OR REPLACE INTO config VALUES(?,?)", (key, json.dumps(prev)))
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
            elif client == "Antigravity":
                role = {"USER_INPUT": "user", "PLANNER_RESPONSE": "assistant"}.get(r.get("type"))
                if role is None:
                    continue
                body = plain(r.get("content"))
                if role == "user":
                    body = unwrap_user_request(body)
                mid = str(r["step_index"]) if "step_index" in r else None
            elif client in ("WorkBuddy", "豆包工作"):
                if r.get("type", "message") != "message" or r.get("role") not in ("user", "assistant"):
                    continue
                role = r["role"]
                cwd, sid = r.get("cwd", ""), r.get("sessionId", "")
                body = plain(r.get("content"))
                mid = r.get("id")
                if role == "user" and not visible_input(body):
                    continue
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
            stamp = timestamp(r.get("timestamp", r.get("created_at")))
            mid = mid or hashlib.sha256(f"{role}:{r.get('timestamp')}:{body}".encode()).hexdigest()
            emit(db, client, sid, pid, mid, stamp, role, body, title)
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


def antigravity_logs(home, locate):
    index = home / "conversation_summaries.db"
    if not index.is_file():
        return
    with closing(source_db(index)) as db:
        cols = {r[1] for r in db.execute("PRAGMA table_info(conversation_summaries)")}
        sql = (
            "SELECT conversation_id,workspace_uris,coalesce(title,'') FROM conversation_summaries WHERE coalesce(parent_conversation_id,'')=''"
            if "title" in cols
            else "SELECT conversation_id,workspace_uris,'' FROM conversation_summaries WHERE coalesce(parent_conversation_id,'')=''"
        )
        for sid, workspaces, title in db.execute(sql):
            if not isinstance(sid, str) or Path(sid).name != sid or sid in ("", ".", ".."):
                continue
            try:
                entries = json.loads(workspaces or "[]")
            except ValueError:
                entries = workspaces.splitlines()
            if isinstance(entries, str):
                entries = [entries]
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, str):
                    continue
                uri = urlsplit(entry)
                if uri.scheme == "file" and uri.netloc in ("", "localhost"):
                    cwd = url2pathname(uri.path)
                else:
                    cwd = entry
                if locate(cwd) is False:
                    continue
                folder = home / "brain" / sid / ".system_generated" / "logs"
                path = folder / "transcript.jsonl"
                if not path.is_file():
                    path = folder / "transcript_full.jsonl"
                if path.is_file() and not path.is_symlink():
                    yield path, cwd, sid, " ".join((title or "").split())[:110]
                break


def collect(db, root, diagnostics=None, since=""):
    if diagnostics is None:
        diagnostics = {s: dict(inputs=0, older=False, errors=[]) for s in ("Codex", "Claude Code")}

    def emit(db, client, sid, pid, mid, stamp, role, body, title):
        if stamp and body and stamp.date().isoformat() < since:
            diagnostics[client]["older"] = True
            return
        save(db, client, sid, pid, mid, stamp, role, body, title)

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
    if "Codex" in diagnostics and all((codex / f).is_file() for f in ("state_5.sqlite", "thread_history_1.sqlite")):
        diagnostics["Codex"]["inputs"] += 1
        try:
            desktop(db, codex, locate, indexed, emit, since)
        except (sqlite3.Error, OSError, ValueError) as err:
            diagnostics["Codex"]["errors"].append("Codex 会话索引：" + str(err))
    workbuddy = Path(os.environ.get("WORKBUDDY_HOME") or Path.home() / ".workbuddy").expanduser()
    for folder, pattern, client in (
        (codex / "sessions", "**/*.jsonl", "Codex"),
        (codex / "archived_sessions", "**/*.jsonl", "Codex"),
        (claude / "projects", "*/*.jsonl", "Claude Code"),
        (workbuddy / "projects", "*/*.jsonl", "WorkBuddy"),
        (root / "个人助理" / "imports" / "doubao", "*.jsonl", "豆包工作"),
    ):
        if client not in diagnostics:
            continue
        info = diagnostics[client]
        for path in folder.glob(pattern):
            if path.is_symlink():
                continue
            info["inputs"] += 1
            try:
                transcript(db, path, client, locate, indexed, scope, emit)
            except (OSError, ValueError) as err:
                info["errors"].append(f"{client} 会话 {path.name}：{err}")
    if "Antigravity" in diagnostics:
        info = diagnostics["Antigravity"]
        gemini = Path(os.environ.get("GEMINI_HOME") or Path.home() / ".gemini").expanduser()
        for name in ("antigravity", "antigravity-ide", "antigravity-cli"):
            home = gemini / name
            if not (home / "conversation_summaries.db").is_file():
                continue
            info["inputs"] += 1
            try:
                for path, cwd, sid, session_title in antigravity_logs(home, locate):
                    transcript(db, path, "Antigravity", locate, indexed, scope + cwd, emit, cwd, sid, session_title)
            except (OSError, ValueError, sqlite3.Error) as err:
                info["errors"].append(f"Antigravity {name}：{err}")
    errors = [err for info in diagnostics.values() for err in info["errors"]]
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
