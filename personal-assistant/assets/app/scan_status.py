"""Configuration and diagnostics for the workspace importers."""

import json
from datetime import date, timedelta

from chat_summary import refresh
from reviews import make_report

SOURCES = ("Git", "Codex", "Claude Code", "Antigravity", "WorkBuddy", "豆包工作")
DEFAULT_SOURCES = SOURCES[:3]


def config(db, key, default):
    row = db.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def store(db, key, value):
    db.execute(
        "INSERT INTO config VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value, ensure_ascii=False)),
    )


def settings(db):
    return config(db, "import_settings", {"sources": list(DEFAULT_SOURCES), "days": 0})


def configure(db, data):
    sources, days = data.get("sources"), data.get("days")
    if not isinstance(sources, list) or any(source not in SOURCES for source in sources):
        raise ValueError("请选择有效的导入来源")
    if type(days) is not int or not 0 <= days <= 3650:
        raise ValueError("回看天数须为 0 到 3650 之间的整数")
    if days != settings(db)["days"]:
        db.execute("DELETE FROM repos")
        db.execute("DELETE FROM config WHERE key GLOB 'desktop:*' OR key GLOB 'chatfile:*'")
        store(db, "import_status", {s: {"last_success": v.get("last_success")}
             for s, v in config(db, "import_status", {}).items()})
    store(db, "import_settings", {"sources": [s for s in SOURCES if s in sources], "days": days})


def cutoff(when, days):
    return (date.fromisoformat(when) - timedelta(days=days - 1)).isoformat() if days else ""


def counts(db, source, since=""):
    if source == "Git":
        condition, args = "kind='提交'", ()
    else:
        condition, args = "kind='AI 会话' AND key GLOB ?", (f"chat:{source}:*",)
    return db.execute(
        f"SELECT count(*) FROM events WHERE day>=? AND {condition}", (since, *args)
    ).fetchone()[0]


def view(db):
    options = settings(db)
    statuses = config(db, "import_status", {})
    result = []
    for source in SOURCES:
        item = statuses.get(source, {})
        enabled = source in options["sources"]
        result.append(dict(source=source, enabled=enabled, count=counts(db, source),
                           last_success=item.get("last_success"),
                           reason=item.get("reason", "等待首次扫描。") if enabled else "已关闭导入。"))
    return dict(settings=options, sources=result)


def update(db, options, diagnostics, now):
    statuses = config(db, "import_status", {})
    since = cutoff(now.date().isoformat(), options["days"])
    for source in options["sources"]:
        detail = diagnostics[source]
        previous = statuses.get(source, {})
        status = dict(last_success=previous.get("last_success"), older=detail["older"] or previous.get("older", False))
        in_range = counts(db, source, since)
        if detail["errors"]:
            reason = "读取遇到问题：" + detail["errors"][0]
        elif not detail["inputs"]:
            reason = {"Git": "纳管目录中未找到 Git 仓库。", "豆包工作": "等待放入手动导出的 JSONL 文件。"}.get(source, "未找到本机可读取的会话文件或索引。")
        else:
            status["last_success"] = now.isoformat(timespec="seconds")
            if in_range:
                reason = f"当前范围内已有 {in_range} 条记录。"
            elif status["older"] or counts(db, source):
                reason = "提交时间超出回看范围。" if source == "Git" else "会话时间超出回看范围。"
            else:
                reason = {
                    "Git": "仓库中没有可导入的提交。",
                    "Antigravity": "找到本机索引，但没有同时包含纳管项目路径和可读对话的会话。",
                }.get(source, "未找到属于纳管项目的可见对话。请核对会话的工作目录和项目状态。")
        status["reason"] = reason
        statuses[source] = status
    store(db, "import_status", statuses)


def clear_conversations(db, sources, current):
    if not sources or not isinstance(sources, list) or any(s not in SOURCES[1:] for s in sources):
        raise ValueError("请选择要清除的会话来源")
    db.execute("PRAGMA secure_delete=ON")
    affected = set()
    removed = 0
    for source in set(sources):
        prefix = f"chat:{source}:*"
        affected.update(row[0] for row in db.execute(
            "SELECT DISTINCT day FROM events WHERE kind='AI 会话' AND key GLOB ?", (prefix,)
        ))
        db.execute("""UPDATE sources SET source='会话来源已清除'
            WHERE source LIKE 'AI 会话 · %' AND event IN
                (SELECT result FROM chat_results WHERE chat GLOB ?)""", (prefix,))
        db.execute("DELETE FROM chat_tasks WHERE chat GLOB ?", (prefix,))
        db.execute("DELETE FROM chat_results WHERE chat GLOB ?", (prefix,))
        removed += db.execute("DELETE FROM events WHERE kind='AI 会话' AND key GLOB ?", (prefix,)).rowcount
        db.execute("DELETE FROM config WHERE key GLOB ?", (f"chatfile:{source}:*",))
        if source == "Codex":
            db.execute("DELETE FROM config WHERE key GLOB 'desktop:*'")
    refresh(db)
    # Saved reviews can contain excerpts from imported conversations.
    if affected:
        for row in db.execute("SELECT * FROM reviews").fetchall():
            if any(row["start"] <= day <= row["end"] for day in affected):
                previous = json.loads(row["report"])
                report = make_report(db, date.fromisoformat(row["start"]), date.fromisoformat(row["end"]),
                                     current, set(previous.get("active_ids", [])))
                db.execute("UPDATE reviews SET report=? WHERE kind=? AND start=?",
                           (json.dumps(report, ensure_ascii=False), row["kind"], row["start"]))
    options = settings(db)
    options["sources"] = [s for s in options["sources"] if s not in sources]
    store(db, "import_settings", options)
    return removed
