"""Evidence-based weekly and annual reviews for the local calendar."""

import json
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date, time, timedelta

REVIEW_TIME = time(20, 0)
SCHEMA = """CREATE TABLE IF NOT EXISTS reviews(
    kind TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
    finalized INTEGER NOT NULL, report TEXT NOT NULL, PRIMARY KEY(kind,start)
)"""


def bounds(value, kind):
    if kind == "year":
        return value.replace(month=1, day=1), value.replace(month=12, day=31)
    start = value - timedelta(days=value.weekday())
    return start, start + timedelta(days=min(6, (date.max - start).days))


def make_report(db, start, end, through, active_ids):
    limit = min(end, through).isoformat()
    span = (start.isoformat(), limit)
    events = list(db.execute(
        """SELECT id,day,goal,project,kind,title,summary FROM daily_activity
           WHERE day BETWEEN ? AND ? ORDER BY day DESC,id DESC""", span,
    ))
    schedule = list(db.execute(
        """SELECT s.task,s.day,s.outcome,s.target,t.title,t.goal FROM schedule s
           JOIN tasks t ON t.id=s.task
           WHERE s.day BETWEEN ? AND ? OR (s.outcome='done' AND s.target BETWEEN ? AND ?)
           ORDER BY s.day,s.task""", (*span, *span),
    ))
    goals = list(db.execute("SELECT * FROM goals ORDER BY priority,id"))
    links = defaultdict(set)
    for gid, pid in db.execute("SELECT goal,project FROM links"):
        links[pid].add(gid)
    blockers = defaultdict(list)
    for pid, path, note in db.execute("SELECT id,path,blocker FROM projects WHERE blocker<>''"):
        for gid in links[pid] & active_ids:
            blockers[gid].append(f"「{path}」仍有阻塞：{note}")

    direct, related, activity, changes, deferred, pending, finished = (
        defaultdict(list) for _ in range(7)
    )
    for event in events:
        gid = event["goal"]
        if gid is not None:
            activity[gid].append(event)
            if event["kind"] == "成果":
                direct[gid].append(event)
        else:
            for gid in links[event["project"]]:
                related[gid].append(event)
    completed_by_cutoff = {task["task"] for task in schedule
                           if task["outcome"] == "done" and task["target"] <= limit}
    for task in schedule:
        gid = task["goal"]
        in_period = span[0] <= task["day"] <= limit
        if task["outcome"] == "done" and span[0] <= task["target"] <= limit:
            finished[gid].append(task)
        if in_period and task["outcome"] == "moved":
            changes[gid].append(task)
        if in_period and task["outcome"] == "deferred":
            deferred[gid].append(task)
        if in_period and task["task"] not in completed_by_cutoff and (
                          task["outcome"] == "open" or
                          task["outcome"] in ("done", "deferred") and task["target"] > limit):
            pending[gid].append(task)

    if active_ids:
        carry = defaultdict(list)
        for task in db.execute(
            """SELECT s.day,t.goal,t.title FROM schedule s JOIN tasks t ON t.id=s.task
               WHERE s.day<? AND t.goal IS NOT NULL
               AND (s.outcome='open' OR (s.outcome='done' AND s.target>?)) ORDER BY s.day,s.task""",
            (span[0], limit),
        ):
            if task["goal"] in active_ids:
                carry[task["goal"]].append(task)
        for gid, tasks in carry.items():
            pending[gid] = tasks + pending[gid]

    relevant = set(active_ids) | direct.keys() | activity.keys() | changes.keys() | deferred.keys() | pending.keys() | finished.keys()
    by_goal = []
    for goal in goals:
        gid = goal["id"]
        if gid not in relevant:
            continue
        proof = direct[gid]
        supporting = activity[gid] or related[gid]
        if proof:
            good = f"记录了 {len(proof)} 项明确成果。"
        elif finished[gid]:
            good = f"按完成日期核对到 {len(finished[gid])} 项已完成任务。"
        elif supporting:
            good = f"保留了 {len(supporting)} 条{'目标关联' if activity[gid] else '关联项目'}活动，可用于核对推进过程。"
        else:
            good = "本期暂无可引用的目标进展。"

        gaps = list(blockers[gid])
        if pending[gid]:
            task = pending[gid][0]
            label = "未完成" if task["day"] < limit or through > end else "待完成"
            gaps.append(f"截至 {limit} 有 {len(pending[gid])} 项计划{label}，最早为「{task['title']}」。")
        if changes[gid]:
            gaps.append(f"出现 {len(changes[gid])} 次改期，核对是否需要缩小交付范围或调整排期。")
        if deferred[gid]:
            gaps.append(f"有 {len(deferred[gid])} 次未完成任务自动顺延。")
        if not proof and not finished[gid]:
            gaps.append("本期缺少可核对的成果或完成记录。")
        if not gaps:
            gaps.append("可继续对照完成标准，核对实际结果和仍待验证的部分。")
        if pending[gid]:
            step = f"确认「{pending[gid][0]['title']}」的实际结果或重新定期。"
        elif not proof and not finished[gid]:
            step = "选一项对应完成标准的交付，完成后记录结果并关联目标。"
        else:
            step = "用已记录的成果对照完成标准，确定下一项可验收任务。"
        if gid in active_ids and not pending[gid] and goal["next_step"]:
            step = goal["next_step"]
        samples = proof or [e for e in supporting if e["kind"] != "文件"] or supporting
        by_goal.append(dict(
            title=goal["title"], criterion=goal["criterion"], good=good, gaps=gaps, step=step,
            evidence=[dict(day=e["day"], text=e["summary"] or e["title"]) for e in samples[:3]],
        ))

    unlinked = [e for e in events if e["goal"] is None and not links[e["project"]]]
    return dict(
        start=start.isoformat(), end=end.isoformat(), through=limit, goals=by_goal,
        counts=dict(Counter(e["kind"] for e in events)), total=len(events), unlinked=len(unlinked),
        completed=sum(map(len, finished.values())), moved=sum(map(len, changes.values())),
        deferred=sum(map(len, deferred.values())), active_ids=sorted(active_ids),
    )


def refresh_reviews(db, now):
    """Backfill missing periods, then save the current review at the local closing time."""
    current = now.date()
    recorded_days = [
        date.fromisoformat(row[0]) for row in db.execute(
            """SELECT day FROM daily_activity WHERE day<=?
               UNION SELECT day FROM schedule WHERE day<=?
               UNION SELECT target FROM schedule WHERE outcome='done' AND target<=?""",
            (current.isoformat(),) * 3,
        )
    ]
    active = {r[0] for r in db.execute("SELECT id FROM goals WHERE status='active'")}
    for kind in ("week", "year"):
        periods = {bounds(d, kind) for d in recorded_days}
        current_period = bounds(current, kind)
        periods.add(current_period)
        saved = {row["start"]: row for row in db.execute(
            "SELECT start,finalized,report FROM reviews WHERE kind=?", (kind,),
        )}
        for row in saved.values():
            if not row["finalized"]:
                periods.add(bounds(date.fromisoformat(row["start"]), kind))
        if recorded_days and current_period[0] > min(recorded_days):
            periods.add(bounds(current_period[0] - timedelta(days=1), kind))
        for start, end in sorted(periods):
            # Repair archives created before automatic deferrals were counted.
            previous = saved.get(start.isoformat())
            if end > current:
                continue
            if previous and previous["finalized"]:
                if "deferred" in json.loads(previous["report"]) or not db.execute(
                    "SELECT 1 FROM schedule WHERE outcome='deferred' AND day BETWEEN ? AND ? LIMIT 1",
                    (start.isoformat(), end.isoformat()),
                ).fetchone():
                    continue
            if end == current and now.time() < REVIEW_TIME:
                continue
            scope = active if end == current else set()
            if previous and end < current:
                scope = set(json.loads(previous["report"])["active_ids"])
            report = json.dumps(make_report(db, start, end, current, scope), ensure_ascii=False)
            db.execute(
                """INSERT INTO reviews VALUES(?,?,?,?,?)
                   ON CONFLICT(kind,start) DO UPDATE SET finalized=excluded.finalized,report=excluded.report
                   WHERE reviews.report<>excluded.report OR reviews.finalized<>excluded.finalized""",
                (kind, start.isoformat(), end.isoformat(), int(end < current), report),
            )


def period_metrics(db, start, end):
    span = (start.isoformat(), end.isoformat())
    daily = dict(db.execute(
        "SELECT day,count(*) FROM daily_activity WHERE day BETWEEN ? AND ? GROUP BY day", span,
    ))
    counts = dict(db.execute(
        "SELECT kind,count(*) FROM daily_activity WHERE day BETWEEN ? AND ? GROUP BY kind", span,
    ))
    projects = db.execute(
        "SELECT count(DISTINCT project) FROM daily_activity WHERE day BETWEEN ? AND ?", span,
    ).fetchone()[0]
    completed, moved, deferred = db.execute(
        """SELECT count(*) FILTER (WHERE outcome='done' AND target BETWEEN ? AND ?),
                  count(*) FILTER (WHERE outcome='moved' AND day BETWEEN ? AND ?),
                  count(*) FILTER (WHERE outcome='deferred' AND day BETWEEN ? AND ?)
           FROM schedule WHERE outcome IN ('done','moved','deferred')""", (*span, *span, *span),
    ).fetchone()
    return dict(start=span[0], end=span[1], daily=daily, counts=counts, total=sum(daily.values()),
                days=len(daily), projects=projects, completed=completed, moved=moved, deferred=deferred)


def project_review(db, start, end):
    span = (start.isoformat(), end.isoformat())
    projects = [dict(row) for row in db.execute(
        """SELECT p.id,p.path AS name,count(*) AS total,count(DISTINCT e.day) AS days,
                  count(*) FILTER (WHERE e.kind='成果') AS results,
                  count(*) FILTER (WHERE e.kind='提交') AS commits,
                  count(*) FILTER (WHERE e.kind='AI 会话') AS chats,
                  count(*) FILTER (WHERE e.kind='工作记录') AS notes,
                  count(*) FILTER (WHERE e.kind='文件') AS files
           FROM daily_activity e JOIN projects p ON p.id=e.project
           WHERE e.day BETWEEN ? AND ? GROUP BY p.id
           ORDER BY total DESC,p.path,p.id""", span,
    )]
    completions = dict(db.execute(
        """SELECT t.project,count(*) FROM schedule s JOIN tasks t ON t.id=s.task
           WHERE t.project IS NOT NULL AND s.outcome='done' AND s.target BETWEEN ? AND ?
           GROUP BY t.project""", span,
    ))
    examples = {}
    for row in db.execute(
            """SELECT project,day,title,kind FROM daily_activity WHERE day BETWEEN ? AND ?
               AND project IS NOT NULL AND kind IN ('成果','工作记录','提交')
               ORDER BY CASE kind WHEN '成果' THEN 0 WHEN '工作记录' THEN 1 ELSE 2 END,day DESC,id DESC""",
            span,
    ):
        examples.setdefault(row["project"], dict(row))
    for project in projects:
        pid = project["id"]
        project["completed"] = completions.get(pid, 0)
        project["example"] = examples.get(pid)
        project["emphasis"] = max(
            ("工程提交", project["commits"]), ("工作记录", project["notes"]),
            ("AI 会话", project["chats"]), key=lambda item: item[1],
        )[0]
    positives = sorted(
        (p for p in projects if p["results"] or p["completed"]),
        key=lambda p: (-p["results"], -p["completed"], -p["days"], p["name"]),
    )
    gaps = [p for p in projects if not p["results"] and not p["completed"]]
    featured = sorted(
        (p for p in projects if p["commits"] or p["notes"] or p["chats"]),
        key=lambda p: (-p["days"], -p["commits"], -p["notes"], -p["chats"], p["name"]),
    )
    return dict(projects=projects, positives=positives[:3], gaps=gaps[:3], featured=featured[:3],
                evidence_projects=len(positives), gap_projects=len(gaps))


def review_comparisons(db, out):
    week, year = out["week"], out["year"]
    if week:
        start = date.fromisoformat(week["start"])
        cutoff = date.fromisoformat(week["through"])
        elapsed = (cutoff - start).days
        previous = None
        if (start - date.min).days >= 7:
            prior = start - timedelta(days=7)
            previous = period_metrics(db, prior, prior + timedelta(days=elapsed))
        out["weekly_comparison"] = dict(
            latest=period_metrics(db, start, cutoff), previous=previous, partial=elapsed < 6,
        )
    if year:
        start = date.fromisoformat(year["start"])
        cutoff = date.fromisoformat(year["through"])
        years = {start.year, max(1, start.year - 1)}
        years.update(int(row[0][:4]) for row in db.execute(
            "SELECT start FROM reviews WHERE kind='year' AND start<=?", (year["start"],),
        ))
        comparisons = []
        for value in sorted(years, reverse=True):
            try:
                comparable = cutoff.replace(year=value)
            except ValueError:
                comparable = cutoff.replace(year=value, day=28)
            comparisons.append(period_metrics(db, date(value, 1, 1), comparable))
        annual = project_review(db, start, cutoff)
        annual["comparisons"] = comparisons
        out["annual_comparison"] = annual


def activity_month(db, month, current):
    first = date.fromisoformat(month + "-01") if month else current.replace(day=1)
    last = first.replace(day=monthrange(first.year, first.month)[1])
    grid_start = bounds(first, "week")[0]
    grid_end = bounds(last, "week")[1]
    daily = dict(db.execute(
        "SELECT day,count(*) FROM daily_activity WHERE day BETWEEN ? AND ? GROUP BY day",
        (grid_start.isoformat(), min(grid_end, current).isoformat()),
    ))
    activity_max = db.execute(
        """SELECT max(n) FROM (
            SELECT count(*) AS n FROM daily_activity WHERE day<=?
            GROUP BY date(day,'-' || ((CAST(strftime('%w',day) AS INTEGER) + 6) % 7) || ' days')
        )""", (current.isoformat(),),
    ).fetchone()[0]
    weeks = []
    for offset in range(0, (grid_end - grid_start).days + 1, 7):
        start, end = bounds(grid_start + timedelta(days=offset), "week")
        days = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
        counts = [daily.get(d, 0) if d <= current.isoformat() else None for d in days]
        weeks.append(dict(start=days[0], days=days, counts=counts,
                          total=sum(count or 0 for count in counts)))
    return dict(month=first.isoformat()[:7], weeks=weeks, activity_max=activity_max or 1)


def calendar_reviews(db, selected, current, month=None):
    active = {r[0] for r in db.execute("SELECT id FROM goals WHERE status='active'")}
    out = {}
    for kind in ("week", "year"):
        start, end = bounds(selected, kind)
        row = db.execute(
            "SELECT finalized,report FROM reviews WHERE kind=? AND start=?", (kind, start.isoformat()),
        ).fetchone()
        if row:
            out[kind] = dict(json.loads(row["report"]), status="archived" if row["finalized"] else "closing")
        elif start <= current:
            report = make_report(db, start, end, current, active if start <= current <= end else set())
            out[kind] = dict(report, status="live" if current <= end else "past")
        else:
            out[kind] = None
    out["weeks"] = [
        dict(r) for r in db.execute(
            """SELECT start,end FROM reviews WHERE kind='week' AND start<=? AND end>=?
               ORDER BY start DESC""",
            (selected.replace(month=12, day=31).isoformat(), selected.replace(month=1, day=1).isoformat()),
        )
    ]
    out["years"] = sorted({selected.year, current.year} | {
        int(r[0][:4]) for r in db.execute("SELECT start FROM reviews WHERE kind='year'")
    }, reverse=True)
    review_comparisons(db, out)
    out["activity_month"] = activity_month(db, month, current)
    return out
