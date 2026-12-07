#!/usr/bin/env python3
import sys

sys.dont_write_bytecode = True

import argparse
import hashlib
import json
import os
import plistlib
import shutil
import sqlite3
import tempfile
import subprocess
from contextlib import closing
from pathlib import Path

from chat_summary import set_note
from conversations import conversation
from core import connect, day, mutate, rollover_tasks, SCHEMA, snapshot, today, view, write_home
from scan import linked_path, scan
import scan_status
from datetime import date
from skill_inventory import sync_inventory

HERE = Path(__file__).resolve().parent
PORT = 8765
VERSION = "1.2.0"
PACKAGE = (
    "assistantctl.py",
    "assistantctl",
    "assistantctl.cmd",
    "core.py",
    "reviews.py",
    "scan.py",
    "scan_status.py",
    "skill_inventory.py",
    "conversations.py",
    "chat_summary.py",
    "server.py",
    "AGENTS.md",
    "打开个人助理.command",
    "打开个人助理.cmd",
    "web/index.html",
    "web/app.js",
    "web/style.css",
    "tests/test_workbench.py",
    "tests/test_conversations.py",
    "tests/test_skill_inventory.py",
)


def initialize(root):
    root = root.expanduser().resolve(strict=True)
    home = root / "个人助理"
    if home.is_symlink() or (home.exists() and linked_path(home)):
        raise ValueError("助理目录必须是实际目录")
    home.mkdir(exist_ok=True)
    if home != HERE:
        for name in PACKAGE:
            target = home / name
            if target.resolve() != target:
                raise ValueError("安装位置包含链接：" + str(target))
            target.parent.mkdir(exist_ok=True)
            if not target.exists():
                shutil.copy2(HERE / name, target)
    repository = (root / ".git").exists()
    if repository:
        try:
            with (home / ".gitignore").open("x", encoding="utf-8") as ignore:
                ignore.write("*\n")
        except FileExistsError:
            pass
    with closing(connect(home)) as db:
        db.executescript(SCHEMA)
    with write_home(home) as db:
        first = not db.execute("SELECT 1 FROM config WHERE key='root'").fetchone()
        db.execute("INSERT OR IGNORE INTO config VALUES('root','..')")
        if first and repository:
            db.execute("INSERT INTO config VALUES('root_project',?)", (root.name,))
        errors = scan(db, root, first)
    return {"home": str(home), "scan_errors": errors}


def upgrade(root):
    home = root.expanduser().resolve(strict=True) / "个人助理"
    database = home / "assistant.sqlite3"
    if not database.is_file() or linked_path(home) or linked_path(database):
        raise ValueError("请指定已有私人助理的项目根目录")
    if home == HERE:
        raise ValueError("请从新下载的 Skill 运行 upgrade，目标选已有安装的项目根目录")

    with closing(sqlite3.connect(database, timeout=60)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        changed = []
        for name in PACKAGE:
            target = home / name
            if target.resolve() != target or (target.exists() and not target.is_file()):
                raise ValueError("升级位置不是普通文件：" + str(target))
            if not target.exists() or (HERE / name).read_bytes() != target.read_bytes():
                changed.append(name)
        if not changed:
            return {"home": str(home), "version": VERSION, "updated": [], "backup": None}
        backups = home / "backups"
        if backups.is_symlink() or (backups.exists() and linked_path(backups)):
            raise ValueError("备份位置包含链接：" + str(backups))
        backups.mkdir(exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix="upgrade-", dir=backups))
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(backup / database.name)) as destination:
                source.backup(destination)
        with tempfile.TemporaryDirectory(prefix=".upgrade-", dir=backup) as stage:
            staged = Path(stage)
            for name in changed:
                target, incoming, old = home / name, staged / name, backup / name
                incoming.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(HERE / name, incoming)
                if target.exists():
                    old.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, old)
            replaced = []
            try:
                for name in changed:
                    target = home / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    os.replace(staged / name, target)
                    replaced.append(name)
            except OSError as exc:
                for name in reversed(replaced):
                    old = backup / name
                    if old.exists():
                        shutil.copy2(old, home / name)
                    else:
                        (home / name).unlink()
                raise OSError(f"升级失败，备份位于 {backup}：{exc}") from exc
    return {"home": str(home), "version": VERSION, "updated": changed, "backup": str(backup)}


def root_path(db, home):
    return (home / db.execute("SELECT value FROM config WHERE key='root'").fetchone()[0]).resolve(
        strict=True
    )


def rescan(home):
    with write_home(home) as db:
        return scan(db, root_path(db, home))


def import_settings(home, data):
    with write_home(home) as db:
        scan_status.configure(db, data)
    return {"scan_errors": rescan(home)}


def clear_imported(home, data):
    if data.get("confirmed") is not True:
        raise ValueError("请确认清除所选来源已导入的会话")
    with write_home(home) as db:
        return {"removed": scan_status.clear_conversations(db, data.get("sources"), date.fromisoformat(today()))}


def read_state(home, when, year, include_reviews=False, review_month=None, include_scans=False):
    with closing(connect(home)) as db:
        current = today()
        if db.execute("SELECT 1 FROM tasks WHERE status='open' AND scheduled<? LIMIT 1", (current,)).fetchone():
            with write_home(home) as writable:
                rollover_tasks(writable, current)
        db.execute("BEGIN")
        result = view(db, when, year, include_reviews, review_month)
        if include_scans:
            result["import_status"] = scan_status.view(db)
        result["scan_errors"] = json.loads(
            (db.execute("SELECT value FROM config WHERE key='scan_errors'").fetchone() or ["[]"])[0]
        )
        return result


def apply(home, op, data):
    if not isinstance(data, dict):
        raise ValueError("操作参数应为 JSON 对象")
    with write_home(home) as db:
        request_id = data.get("request_id")
        if not request_id:
            return {"id": mutate(db, op, data)}
        if not isinstance(request_id, str) or len(request_id) > 128:
            raise ValueError("无效的请求编号")
        payload = json.dumps([op, data], sort_keys=True, ensure_ascii=False)
        previous = db.execute(
            "SELECT payload,result FROM receipts WHERE key=?", (request_id,)
        ).fetchone()
        if previous:
            if previous["payload"] != payload:
                raise ValueError("该请求编号已用于其他修改")
            return {"id": previous["result"]}
        result = mutate(db, op, data)
        db.execute("INSERT INTO receipts VALUES(?,?,?)", (request_id, payload, result))
        return {"id": result}


def autostart(enable):
    label = "local.personal-assistant." + hashlib.sha256(str(HERE).encode()).hexdigest()[:12]
    command = [sys.executable, str(HERE / "assistantctl.py"), "serve"]
    if sys.platform == "darwin":
        folder = Path.home() / "Library" / "LaunchAgents"
        file = folder / (label + ".plist")
        domain = "gui/" + str(os.getuid())
        if enable:
            folder.mkdir(exist_ok=True)
            settings = dict(
                Label=label,
                ProgramArguments=command,
                RunAtLoad=True,
                WorkingDirectory=str(HERE),
                StandardErrorPath=str(HERE / "service.log"),
            )
            file.write_bytes(plistlib.dumps(settings))
            if subprocess.run(
                ["launchctl", "print", domain + "/" + label], capture_output=True
            ).returncode:
                subprocess.run(["launchctl", "bootstrap", domain, str(file)], check=True)
        elif file.exists():
            subprocess.run(["launchctl", "bootout", domain + "/" + label], capture_output=True)
            file.unlink()
    elif os.name == "nt":
        if enable:
            subprocess.run(
                [
                    "schtasks",
                    "/Create",
                    "/SC",
                    "ONLOGON",
                    "/TN",
                    label,
                    "/TR",
                    subprocess.list2cmdline(command),
                    "/F",
                ],
                check=True,
            )
        else:
            subprocess.run(["schtasks", "/Delete", "/TN", label, "/F"], check=True)
    else:
        raise ValueError("登录自启支持 macOS 和 Windows")
    return {"autostart": enable}


def main():
    parser = argparse.ArgumentParser(description="AI私人助理 · 本地工作台")
    parser.add_argument("--version", action="version", version=VERSION)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").add_argument("--root", type=Path, default=HERE.parent)
    sub.add_parser("upgrade").add_argument("--root", type=Path, required=True)
    sub.add_parser("scan")
    sub.add_parser("status")
    sub.add_parser("skills", help="同步并查看本机共享技能入口和安装位置")
    c = sub.add_parser("conversation")
    c.add_argument("event", type=int)
    c.add_argument("--summary")
    s = sub.add_parser("show")
    s.add_argument("--day", default=today())
    s.add_argument("--year", type=int)
    a = sub.add_parser("apply")
    a.add_argument(
        "op",
        choices=[
            "goal-add",
            "goal-edit",
            "project-edit",
            "task-add",
            "task-move",
            "task-done",
            "record",
            "chat-link",
            "chat-record",
        ],
    )
    a.add_argument("json", nargs="?", help="JSON 对象；省略时从标准输入读取 UTF-8 JSON")
    s = sub.add_parser("serve")
    s.add_argument("--open", action="store_true")
    s.add_argument("--port", type=int, default=PORT)
    sub.add_parser("autostart").add_argument("setting", choices=["on", "off"])
    args = parser.parse_args()
    if args.cmd == "init":
        return initialize(args.root)
    if args.cmd == "upgrade":
        return upgrade(args.root)
    if not (HERE / "assistant.sqlite3").is_file():
        if args.cmd == "serve":
            initialize(HERE.parent)
        else:
            raise ValueError("请先执行 assistantctl init")
    if args.cmd == "conversation":
        if args.summary is not None:
            with write_home(HERE) as db:
                set_note(db, args.event, args.summary)
            return {"id": args.event}
        return conversation(HERE, args.event)
    if args.cmd == "skills":
        with write_home(HERE) as db:
            return sync_inventory(db,root_path(db,HERE))
    if args.cmd == "status":
        with write_home(HERE) as db:
            rollover_tasks(db, today())
            content = snapshot(db)
        print(content, end="")
        return
    if args.cmd == "show":
        return read_state(HERE, args.day, args.year or int(day(args.day)[:4]))
    if args.cmd == "scan":
        return {"scan_errors": rescan(HERE)}
    if args.cmd == "apply":
        data = json.loads(
            args.json if args.json is not None else sys.stdin.buffer.read().decode("utf-8-sig")
        )
        return apply(HERE, args.op, data)
    if args.cmd == "autostart":
        return autostart(args.setting == "on")
    if args.cmd == "serve":
        from server import serve

        serve(HERE, args.port, args.open)


if __name__ == "__main__":
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        result = main()
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
