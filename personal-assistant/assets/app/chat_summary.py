"""Local daily conversation summaries and a shared identity for activity counts."""

import hashlib
import json
import re
from collections import defaultdict


def sentences(text):
    text = re.sub(r"```.*?(?:```|$)", "", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\((?:<[^>]+>|[^)]*)\)", r"\1", text)
    for line in text.splitlines():
        line = re.sub(r"^[\s#>*•-]+|[`*]", "", line).strip()
        if not line or line.startswith(("<", "|", "![", "http", "PLEASE IMPLEMENT")):
            continue
        for s in re.split(r"(?<=[。！？!?])|(?<=\.)\s+", line):
            s = " ".join(s.split())
            if len(s) >= 3:
                yield s


def brief(text, limit=78):
    if len(text) > limit:
        part = text[:limit]
        end = max(part.rfind(c) for c in "，；。")
        text = part[:end] if end > limit // 2 else part.rstrip() + "…"
    return text.rstrip("。；，; ")


def summarize(messages):
    """Select the day's stated objective and substantive outcomes, preserving their wording."""
    requests, results, intentions = [], [], []
    for m in messages:
        if m["body"].lstrip().startswith("<"):
            continue
        parts = list(sentences(m["body"]))
        if not parts:
            continue
        if m["role"] == "user":
            if parts[0] not in requests:
                requests.append(parts[0])
            continue
        if re.match(r"^(我会|我先|我将|我打算|接下来我|让我先)", parts[0]):
            intentions.append(parts[0])
            continue
        useful = [
            p
            for p in parts
            if re.search(
                r"已|完成|通过|确认|失败|待|仍|尚|无法|锁屏|卡住|需要|决定|建议|支持|可用", p
            )
        ]
        for p in (useful or parts[:1])[:3]:
            if p not in results:
                results.append(p)
    chosen = []
    if results:
        # Preserve an earlier outcome and the most recent status.
        chosen = [results[0], results[-1]] if len(results) > 1 else results
    elif intentions:
        chosen = [intentions[-1]]
    topic = brief(requests[0], 50) if requests else ""
    if topic and (not chosen or len(topic) > 5):
        chosen = ["讨论" + topic.rstrip("？?")] + chosen
    return (
        "。".join(dict.fromkeys(brief(p) for p in chosen)) + "。"
        if chosen
        else "当天尚无可提取的文字要点。"
    )


def refresh(db):
    # An insert or edit invalidates only its day. Rebuild all groups for that day
    # because identical copies may diverge when one conversation continues.
    days = db.execute("""SELECT DISTINCT day FROM events e WHERE kind='AI 会话'
                       AND NOT EXISTS(SELECT 1 FROM chat_digest d WHERE d.event=e.id)""").fetchall()
    for (day,) in days:
        groups = defaultdict(list)
        for row in db.execute(
            "SELECT id,key,project FROM events WHERE day=? AND kind='AI 会话' ORDER BY id", (day,)
        ):
            groups[row["key"].rsplit(":", 2)[0]].append(row)
        fingerprints = {}
        for group in groups.values():
            ids = [r["id"] for r in group]
            params = ",".join("?" for _ in ids)
            messages = list(
                db.execute(
                    f"""SELECT rowid AS seq,msg,stamp,role,body FROM chat_messages
                      WHERE event IN ({params}) ORDER BY stamp,seq""",
                    ids,
                )
            )
            unique = {}
            for m in messages:
                unique.setdefault((m["stamp"], m["role"], m["body"]), m)
            messages = list(unique.values())
            signature = [(m["role"], " ".join(m["body"].split())) for m in messages]
            digest = hashlib.sha256(json.dumps(signature, ensure_ascii=False).encode()).digest()
            # Title equality alone is insufficient to identify a replay.
            match = (frozenset(r["project"] for r in group), digest)
            canonical = fingerprints.setdefault(match, ids[0]) if messages else ids[0]
            note = db.execute(
                f"SELECT summary,through FROM chat_notes WHERE event IN ({params}) ORDER BY through DESC LIMIT 1",
                ids,
            ).fetchone()
            if note:
                updates = [m for m in messages if m["seq"] > note["through"]]
                summary = note["summary"]
                if updates:
                    summary += " " + summarize(updates)
            else:
                summary = summarize(messages)
            db.executemany(
                "INSERT OR REPLACE INTO chat_digest VALUES(?,?,?)",
                [(eid, canonical, summary) for eid in ids],
            )


def set_note(db, event, text):
    text = text.strip()
    row = db.execute(
        "SELECT day,key FROM events WHERE id=? AND kind='AI 会话'", (event,)
    ).fetchone()
    if not row or not 1 <= len(text) <= 450:
        raise ValueError("请指定有效会话和 1–450 字的摘要")
    prefix = row["key"].rsplit(":", 2)[0] + ":"
    through = db.execute(
        """SELECT max(m.rowid) FROM chat_messages m JOIN events e ON e.id=m.event
                         WHERE e.day=? AND substr(e.key,1,?)=?""",
        (row["day"], len(prefix), prefix),
    ).fetchone()[0]
    db.execute("INSERT OR REPLACE INTO chat_notes VALUES(?,?,?)", (event, through or 0, text))
    db.execute("DELETE FROM chat_digest WHERE event=?", (event,))
    refresh(db)
