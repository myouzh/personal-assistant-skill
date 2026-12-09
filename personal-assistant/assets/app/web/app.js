"use strict";
const $ = (s) => document.querySelector(s);
const content = $("#content"),
  dialog = $("dialog"),
  editor = $("#editor");
const productName = $(".brand-name").textContent;
const tabs = {
  today: "今日工作台",
  calendar: "工作日历",
  goals: "我的目标",
  projects: "项目总览",
  skills: "技能清单",
  scans: "扫描状态",
};
const icons = {
  today: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  calendar: "M3 6h18v15H3z M7 3v6 M17 3v6 M3 11h18",
  goals: "M5 21V3 M5 4h14l-3 4 3 4H5",
  projects: "M3 7V4h7l2 3h9v13H3z",
  skills: "M3 4h6l3 2 3-2h6v15h-6l-3 2-3-2H3z M12 6v15",
  scans: "M4 4h5 M4 4v5 M20 4h-5 M20 4v5 M4 20h5 M4 20v-5 M20 20h-5 M20 20v-5 M3 12h18",
};
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const ico = (s) =>
  `<svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linejoin="round" stroke-linecap="round"><path d="${icons[s]}"/></svg>`;
const iconButton = (label, action, id = "", cls = "", attrs = "") =>
  `<button class="${cls}" data-act="${action}" data-id="${esc(id)}" ${attrs}>${esc(label)}</button>`;
const getDate = (s) => new Date(s + "T12:00:00Z");
const iso = (d) => d.toISOString().slice(0, 10);
const offset = (s, n) => {
  let d = getDate(s);
  d.setUTCDate(d.getUTCDate() + n);
  return iso(d);
};
const cn = (s, options) =>
  getDate(s).toLocaleDateString("zh-CN", { timeZone: "UTC", ...options });
const md = (s) => cn(s, { month: "long", day: "numeric" });
const empty = (s, action = "") =>
  `<p class="empty">${esc(s)}${action}</p>`;
const level = (n) => (n >= 10 ? 4 : n >= 6 ? 3 : n >= 3 ? 2 : n >= 1 ? 1 : 0);
const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const priorities = { 1: "高", 2: "中", 3: "低" },
  states = { active: "进行中", paused: "已暂停", done: "已完成" },
  pstates = { tracked: "已纳管", pending: "待归类", ignored: "已忽略" };
let tab = "today",
  date = "",
  year = 0,
  reviewMonth = "",
  data,
  reading = 0,
  formContext = null,
  projectFilter = "tracked",
  messageTimer,
  focusHeading = false,
  focusActivity = false,
  focusEvent = null,
  pendingRender = false,
  lastInput = 0;
const linked = (list, id, field) =>
  list?.find((x) => x.id === id)?.[field] || "";
const gname = (id) => linked(data.goals, id, "title"),
  pname = (id) => linked(data.projects, id, "path");
const tags = (g, p) =>
  [gname(g), pname(p)]
    .filter(Boolean)
    .map((t) => `<span>${esc(t)}</span>`)
    .join("");
function notice(s) {
  $("#notice").textContent = s;
  clearTimeout(messageTimer);
  messageTimer = setTimeout(() => ($("#notice").textContent = ""), 6000);
}
async function api(path, body) {
  const r = await fetch(
    path,
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
  );
  const payload = await r.json();
  if (!r.ok) throw Error(payload.error || "请求失败");
  return payload;
}
function route() {
  const q = new URLSearchParams(location.hash.slice(1));
  tab = Object.hasOwn(tabs, q.get("tab")) ? q.get("tab") : "today";
  date =
    tab === "calendar" && /^\d{4}-\d{2}-\d{2}$/.test(q.get("day"))
      ? q.get("day")
      : "";
  year = date ? Number(date.slice(0, 4)) : 0;
  focusActivity = Boolean(date && q.get("focus") === "activity");
  focusEvent = tab === "calendar" && /^\d+$/.test(q.get("event") || "") ? q.get("event") : null;
  load();
}
function nav(t, d) {
  location.hash = new URLSearchParams({
    tab: t,
    ...(d ? { day: d } : {}),
  }).toString();
}
function updateSyncTime() {
  const el = $("#syncTime");
  if (!el || !data) return;
  el.textContent = data.scanned
    ? "扫描于 " + data.scanned.slice(11, 16)
    : "尚未扫描";
}
function setSyncState(state) {
  const s = $(".sync");
  if (s) s.dataset.state = state;
}
const withoutScanned = (o) => {
  const c = { ...o };
  delete c.scanned;
  return c;
};
async function load(quiet = false) {
  const ticket = ++reading;
  try {
    const query = new URLSearchParams();
    if (date) query.set("day", date);
    if (year) query.set("year", year);
    if (tab === "calendar") {
      query.set("reviews", "1");
      if (reviewMonth) query.set("review_month", reviewMonth);
    }
    if (tab === "scans") query.set("scans", "1");
    const next = await api("/api/state?" + query);
    if (ticket !== reading) return;
    setSyncState("ok");
    if (
      quiet &&
      data &&
      JSON.stringify(withoutScanned(next)) ===
        JSON.stringify(withoutScanned(data))
    ) {
      // 仅扫描时间变化：静默更新，不触发整页 render，避免打断焦点
      data.scanned = next.scanned;
      updateSyncTime();
      const note = $(".day-note");
      if (note) {
        const text = workdayNote(next.today);
        if (note.textContent !== text) note.textContent = text;
      }
      return;
    }
    data = next;
    render();
  } catch (e) {
    if (!quiet) {
      setSyncState("error");
      const el = $("#syncTime");
      if (el) el.textContent = "同步失败";
      notice(e.message);
    }
  }
}
const shanghaiHour = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Shanghai", hour: "2-digit", hourCycle: "h23",
});
const dayNotes = [
  ["灵感可以先存草稿，睡醒再给它起标题。", "给明早的自己留一行线索，然后安心睡。"],
  ["早。今天最想推进的那件事，第一步是什么？", "趁消息还没醒，把最想做的事先写下来。"],
  ["不积跬步，无以至千里。——荀子《劝学》", "趁思路清楚，把最难解释的那个问题写成一句话。"],
  ["午饭值得一个独立窗口。", "午安，给眼睛放个假，去看看窗外最远的地方。"],
  ["锲而不舍，金石可镂。——荀子《劝学》", "卡住的时候，把问题缩小到能试一次的程度。", "下午的脑子开了太多标签页？挑一个，慢慢看。"],
  ["收工前写下一件今天才弄明白的事。", "散个步吧，说不定那个变量名就在楼下。"],
  ["今天可以在这里画个句号，冒号留给明天。", "把下一步写下来，今晚就不用靠脑子值班了。"],
];

function workdayNote(day, now = new Date()) {
  const d = getDate(day);
  const hour = Number(shanghaiHour.format(now));
  const slot = [5, 9, 12, 14, 18, 22].filter(boundary => hour >= boundary).length;
  const month = d.getUTCMonth() + 1, weekday = d.getUTCDay();
  const lastDay = offset(day, 1).slice(-2) === "01";
  if (lastDay && hour >= 18) {
    if (month === 12) return "今年最后一晚，给这一年留一句你想记住的话。";
    return `${month} 月的最后一晚，挑一件值得带进下个月的事。`;
  }
  if (day.endsWith("-01-01") && hour >= 5 && hour < 12)
    return "新年好。新一年的第一步，小到今天就能迈出去也很好。";
  if (d.getUTCDate() === 1 && hour >= 5 && hour < 12)
    return `${month} 月刚翻开，给最期待的一件事留个位置。`;
  if (weekday === 1 && hour >= 5 && hour < 9)
    return "周一早。先给这周挑一件值得在周五回头看的事。";
  if (weekday === 5 && hour >= 18 && hour < 22)
    return "给周一的自己留张便签，这周就能轻装收尾了。";
  if ((weekday === 0 || weekday === 6) && hour >= 9 && hour < 12)
    return weekday === 6 ? "周六的上午，可以把一点时间分给好奇心。" : "周日早，今天的计划里也可以有一段空白。";
  if (weekday === 0 && hour >= 18 && hour < 22)
    return "给下周留一个小小的开头，周日晚上还是你的。";
  const options = dayNotes[slot];
  return options[(Math.floor(d.getTime() / 86400000) + slot) % options.length];
}

function heading(title, sub, buttons = "", note = "") {
  const titleLine = note
    ? `<div class="today-title"><h1 tabindex="-1">${esc(title)}</h1><span class="day-note">${esc(note)}</span></div>`
    : `<h1 tabindex="-1">${esc(title)}</h1>`;
  return `<header class="pagehead"><div>${titleLine}<p>${esc(sub)}</p></div><div class="actions">${buttons}</div></header>`;
}
const checkGlyph = (outcome) =>
  outcome === "done"
    ? '<span aria-hidden="true">✓</span><span class="sr-only">已完成</span>'
    : outcome === "moved" || outcome === "deferred"
      ? '<span aria-hidden="true">↗</span>'
      : '<span class="sr-only">待完成</span>';
function taskStatus(task) {
  if (task.outcome === "deferred") return `<span>自动顺延至 ${esc(task.target)}</span>`;
  if (task.outcome === "moved") return `<span>改期至 ${esc(task.target)}</span>`;
  if (task.outcome === "done") return `<span>完成于 ${esc(task.target)}</span>`;
  if (!task.overdue_days) return "<span>待完成</span>";
  const severity = task.overdue_days >= 4 ? "high" : task.overdue_days >= 2 ? "medium" : "low";
  return `<b class="overdue-badge" data-severity="${severity}">已顺延 ${task.overdue_days} 天</b>`;
}
function taskList() {
  if (!data.tasks.length)
    return empty(
      "当天还没有任务，可添加计划或从目标中选入下一步。",
      iconButton("＋ 添加任务", "task", "", "primary"),
    );
  return `<ul class="rows">${data.tasks.map((t) => `<li><span class="check ${t.outcome}">${checkGlyph(t.outcome)}</span><div class="grow"><strong>${esc(t.title)}</strong><div class="meta">${tags(t.goal, t.project)}${taskStatus(t)}</div></div>${t.outcome === "open" ? `<div class="actions">${iconButton("完成", "done", t.id)}${iconButton("改期", "move", t.id)}</div>` : ""}</li>`).join("")}</ul>`;
}
function activityLink(day, id, label) {
  return `<a href="#tab=calendar&amp;day=${esc(day)}&amp;event=${esc(id)}" data-review-date>${esc(label)}</a>`;
}
function eventList() {
  if (!data.events.length)
    return empty(
      "当天还没有记录，可补记调研、沟通或其他成果。",
      iconButton("记录成果", "record"),
    );
  return `<ul class="rows">${data.events.map((e) => {
    const client = e.kind === "AI 会话" ? (e.client || (e.sources?.[0] || "").split(" · ")[0]) : "";
    const meta = `<div class="meta"><b>${esc(e.kind)}</b>${client ? `<span class="chat-client">${esc(client)}</span>` : ""}${tags(e.goal, e.project)}</div>`;
    const start = `<li id="activity-${e.id}" tabindex="-1"><div class="grow">${meta}`;
    if (e.kind === "AI 会话") {
      const tasks = e.linked_tasks.map((t) =>
        `<a href="#tab=calendar&amp;day=${esc(t.scheduled)}">${esc(t.title)}</a>`).join(" · ");
      const results = e.linked_results.map((r) => activityLink(r.day, r.id, r.title)).join(" · ");
      const title = (e.title || "").trim();
      const summary = (e.summary || "").trim();
      const heading = title ? `<strong class="chat-title">${esc(title)}</strong>` : "";
      const body = summary && summary !== title ? `<p class="chat-summary">${esc(summary)}</p>` : "";
      return start + `${heading}${body}
        ${tasks ? `<p class="meta">关联任务 ${tasks}</p>` : ""}
        ${results ? `<p class="meta">已记录成果 ${results}</p>` : ""}
        <div class="actions chat-actions">${iconButton("关联任务", "chat-link", e.id)}${iconButton("记为成果", "chat-record", e.id)}</div></div></li>`;
    }
    const source = e.conversation ? activityLink(e.conversation.day, e.conversation.id, "查看关联会话") : "";
    return start + `<strong>${esc(e.title)}</strong><details><summary>查看来源（${e.sources.length}）</summary>${source}${e.sources.map((item) => `<code>${esc(item)}</code>`).join("")}</details></div></li>`;
  }).join("")}</ul>`;
}
function weekStrip() {
  const start = offset(data.day, -((getDate(data.day).getUTCDay() + 6) % 7));
  return `<div class="weekstrip">${Array.from({ length: 7 }, (_, i) => {
    const d = offset(start, i),
      n = data.week_events.filter((e) => e.day === d).length;
    return `<button data-act="day" data-id="${d}" class="${d === data.today ? "current" : ""}" title="${d} · ${n} 条活动" aria-label="${d}，${n} 条活动" ${d === data.today ? 'aria-current="date"' : ""}><small>${cn(d, { weekday: "short" })}</small><strong>${Number(d.slice(-2))}</strong><i class="l${level(n)}" aria-hidden="true"></i></button>`;
  }).join("")}</div>`;
}
function heatmap() {
  const y = data.year,
    start = `${y}-01-01`,
    last = `${y}-12-31`;
  const by = new Map(data.calendar.map((e) => [e.day, e]));
  const lead = (getDate(start).getUTCDay() + 6) % 7,
    first = offset(start, -lead),
    weeks = Math.ceil(
      ((getDate(last) - getDate(start)) / 86400000 + 1 + lead) / 7,
    );
  let months = "",
    cells = "";
  for (let w = 0; w < weeks; w++) {
    const d = offset(first, 7 * w),
      end = offset(d, 6),
      month = w === 0 ? 1 : Number(end.slice(5, 7));
    months += `<span>${w === 0 || (end <= last && (d.slice(0, 7) !== end.slice(0, 7) || d.endsWith("-01"))) ? month + "月" : ""}</span>`;
    for (let j = 0; j < 7; j++) {
      const k = offset(d, j),
        e = by.get(k),
        n = e?.n || 0,
        full = cn(k, { year: "numeric", month: "long", day: "numeric" }),
        label = `查看 ${full}，${n} 条活动，${e?.projects || 0} 个项目`;
      cells +=
        k < start || k > last
          ? '<i aria-hidden="true"></i>'
          : `<button class="cell l${level(n)} ${k === data.day ? "chosen" : ""} ${k === data.today ? "istoday" : ""}" data-act="day" data-id="${k}" title="${label}" tabindex="${k === data.day ? 0 : -1}" aria-label="${label}" aria-pressed="${k === data.day}" ${k === data.today ? 'aria-current="date"' : ""}></button>`;
    }
  }
  return `<section class="panel heat"><div class="panelhead"><div><h2>年度活动</h2><p>${y} 年共 ${data.calendar.reduce((n, r) => n + r.n, 0)} 条记录，覆盖 ${data.calendar.length} 天</p></div><div class="yearpick"><input class="heat-date" type="date" aria-label="跳转日期" value="${data.day}">${iconButton("‹", "year", y - 1)}<strong>${y}</strong>${iconButton("›", "year", y + 1)}</div></div>
 <span id="heatHelp" hidden>使用方向键在日期间移动，回车查看当天日历，可横向滚动。</span>
 <div class="heat-scroll" tabindex="0" role="region" aria-label="年度活动热力图，可横向滚动" aria-describedby="heatHelp"><div class="heatbody" style="--weeks:${weeks}"><div class="months">${months}</div><div class="axis"><span>一</span><span>三</span><span>五</span><span>日</span></div><div class="cells" role="group" aria-label="年度活动">${cells}</div></div></div>
 <div class="legend">每日活动 ${["0", "1–2", "3–5", "6–9", "10+"].map((v, i) => `<span><i class="l${i}" aria-hidden="true"></i>${v}</span>`).join("")}</div></section>`;
}
function suggestions() {
  const items = data.suggestions.map(g => {
    const timing = g.scheduled ? "原定 " + md(g.scheduled) : g.source;
    return `<li><div class="grow"><strong>${esc(g.suggested_title)}</strong><div class="meta"><b>${priorities[g.priority]}优先级</b> · ${esc(g.title)} · ${esc(timing)}${g.due ? " · 目标期限 " + esc(g.due) : ""}</div></div>${iconButton(g.task_id ? "改到今天" : "排入今天","suggest",g.id)}</li>`;
  }).join("");
  const hint = data.goals.some(g=>g.status==="active")
    ? "今天暂无可补充的目标任务。已安排的任务可在上方查看。"
    : "添加一个进行中的目标，就能看到今日推荐。";
  return `<div class="goal-recommendations"><div class="panelhead"><h3>目标推荐</h3>${iconButton("管理目标","tab","goals","link")}</div>${items ? `<ul class="rows">${items}</ul>` : empty(hint)}</div>`;
}
function reviewChart(title, rows) {
  const maximum = Math.max(1, ...rows.map((row) => row.value));
  return `<figure class="review-chart">
    <figcaption>${esc(title)}</figcaption>
    <ul>${rows.map(({ label, value }) => `<li><span class="chart-label">${esc(label)}</span><div class="chart-series">
      <span class="chart-track" aria-hidden="true">${value > 0 ? `<i style="width:${100 * value / maximum}%"></i>` : ""}</span>
      <span class="chart-value">${value ?? "无记录"}</span>
    </div></li>`).join("")}</ul>
  </figure>`;
}
function weeklyCalendar({ month, weeks, activity_max }) {
  return `<figure class="review-chart weekly-activity">
    <figcaption class="activity-month-head">
      <div>活动日历<small>能量条按整周总量显示</small></div>
      <div class="actions activity-month-controls">
        ${iconButton("‹", "activity-month", "-1", "", 'aria-label="上个月"' + (month === "0001-01" ? " disabled" : ""))}
        <strong class="activity-month-label" aria-live="polite">${cn(month + "-01", {year: "numeric", month: "long"})}</strong>
        ${iconButton("›", "activity-month", "1", "", 'aria-label="下个月"' + (month === "9999-12" ? " disabled" : ""))}
        ${iconButton("回到今天", "activity-today")}
      </div>
    </figcaption>
    <div class="weekly-activity-scroll" tabindex="0" role="region" aria-label="月度活动日历">
      <table class="weekly-activity-table" aria-label="按周和星期统计活动">
        <thead><tr><th scope="col">周起始</th>${["一", "二", "三", "四", "五", "六", "日"].map((d) => `<th scope="col">周${d}</th>`).join("")}<th scope="col">周合计</th></tr></thead>
        <tbody>${weeks.map((week) => {
          const current = week.days.includes(data.today);
          const share = week.total / activity_max;
          return `<tr${current ? ' class="selected-week"' : ""}>
          <th scope="row"><time datetime="${esc(week.start)}">${md(week.start)}</time>${current ? '<span class="sr-only">（本周）</span>' : ""}</th>
          ${Array.from({ length: 7 }, (_, i) => {
            const day = week.days[i];
            if (!day) return "<td></td>";
            const count = week.counts[i];
            const energy = i === 0 && share > 0
              ? `<span class="week-energy" style="--activity-share:${share};--activity-ink:${20 + 80 * share}%" aria-hidden="true"></span>` : "";
            const cellClass = day.slice(0, 7) !== month ? "activity-outside" : "";
            return `<td class="${cellClass}">${energy}<div class="activity-day">
              <time datetime="${esc(day)}"${day === data.today ? ' aria-current="date"' : ""}>${Number(day.slice(8))}日</time>
              <span class="activity-count" aria-label="${count === null ? "日期未到" : count + " 条活动"}">${count ?? "—"}</span>
            </div></td>`;
          }).join("")}
          <td class="activity-week-total"><strong>${week.total}</strong></td>
        </tr>`;
        }).join("")}</tbody>
      </table>
    </div>
  </figure>`;
}
const activityLayout = new ResizeObserver(([{ target: table }]) => {
  for (const bar of table.querySelectorAll(".week-energy")) {
    const monday = bar.parentElement;
    const start = monday.querySelector("time").getBoundingClientRect().left;
    const end = monday.parentElement.cells[7].querySelector(".activity-count")?.getBoundingClientRect().right
      ?? monday.parentElement.cells[7].getBoundingClientRect().right;
    bar.style.setProperty("--energy-start", `${start - monday.getBoundingClientRect().left}px`);
    bar.style.setProperty("--energy-span", `${Math.max(0, end - start)}px`);
  }
});
const reviewMetrics = [
  ["total", "活动"], ["completed", "完成任务"], ["projects", "涉及项目"], ["moved", "手动改期"], ["deferred", "自动顺延"],
];
const deltaText = (n) => n === 0 ? "持平" : `${n > 0 ? "+" : "−"}${Math.abs(n)}`;
function weeklyAnalysis(comparison, month) {
  if (!comparison) return month ? weeklyCalendar(month) : "";
  const { latest, previous, partial } = comparison;
  const comparisons = reviewMetrics.map(([key, label]) => `<div><dt>${label}</dt><dd>${latest[key]}</dd>
    <small>${previous ? `上周${partial ? "同期" : ""} ${previous[key]} · ${deltaText(latest[key] - previous[key])}` : "暂无上周数据"}</small></div>`).join("");
  return `<section class="review-analysis"><h3>周度对比</h3>
    <dl class="review-metrics">${comparisons}</dl>
    ${month ? weeklyCalendar(month) : ""}
  </section>`;
}
function reviewDateLink(day) {
  return `<a href="#tab=calendar&amp;day=${esc(day)}&amp;focus=activity" data-review-date aria-label="在年度活动中查看 ${esc(day)}">${md(day)}</a>`;
}
function annualAnalysis(analysis, report) {
  if (!analysis) return "";
  const { comparisons, projects, positives, gaps, featured, evidence_projects, gap_projects } = analysis;
  const latest = comparisons[0];
  const partial = report.through !== report.end;
  const available = (row) => Boolean(row.total || row.completed || row.moved || row.deferred);
  const metrics = [
    ...reviewMetrics, ["days", "活跃天数"], ["成果", "成果"], ["提交", "提交"],
    ["AI 会话", "AI 会话"], ["工作记录", "工作记录"], ["文件", "文件活动"],
  ];
  const value = (row, key) => row[key] ?? row.counts[key] ?? 0;
  const previous = comparisons[1];
  const comparisonNote = previous && available(previous)
    ? `较上一年${partial ? "同期" : ""}，活动量 ${deltaText(latest.total - previous.total)}，完成任务 ${deltaText(latest.completed - previous.completed)}，涉及项目 ${deltaText(latest.projects - previous.projects)}。`
    : "上一年同口径暂无记录，暂无法判断同比变化。";
  const highlight = positives.length
    ? `交付证据最充分的是「${positives[0].name}」。`
    : "目前的记录更能反映过程，交付结果还缺少可核对的证据。";
  const followUp = gap_projects && gaps[0]
    ? `下一步优先核对「${gaps[0].name}」的实际交付和验收记录，它是成果待补项目中活动记录最多的。`
    : "下一步可从已确认的成果中选一项，核对它对年度目标的贡献。";
  const projectNote = (p, text) => `<li><strong>${esc(p.name)}</strong><p>${text}</p>
    ${p.example ? `<p class="review-criterion">${reviewDateLink(p.example.day)} ${esc(p.example.title)}</p>` : ""}</li>`;
  const groups = [
    ["做得好的项目", positives, (p) => `有 ${p.results} 条明确成果和 ${p.completed} 项任务完成记录，交付进展有据可查。`],
    ["需要改进的项目", gaps, (p) => `有 ${p.total} 条活动，覆盖 ${p.days} 天。验收证据偏少，适合先补记一项实际交付或用户反馈。`],
    ["有特点的项目", featured, (p) => `在持续活跃的项目中，以${esc(p.emphasis)}记录为主。覆盖 ${p.days} 个活跃日，留下 ${p.commits} 条提交、${p.notes} 条工作记录和 ${p.chats} 条 AI 会话。`],
  ];
  return `<section class="review-analysis">
    <h3>年度评价</h3>
    <p>${latest.total} 条活动分布在 ${latest.days} 天，涉及 ${latest.projects} 个项目。其中 ${evidence_projects} 个项目留有成果或任务完成记录，${gap_projects} 个项目的验收证据仍需补齐。${esc(comparisonNote)}</p>
    ${projects.length ? `<p>${esc(highlight + followUp)}</p>` : ""}
    <h3>历年对比</h3>
    <p class="review-criterion">${partial ? `各年统一统计至 ${md(report.through)}。` : "各年使用全年数据。"} 记录覆盖范围会影响比较。</p>
    <div class="review-charts">
      ${reviewChart("各年活动量", comparisons.map((row) => ({ label: row.start.slice(0, 4), value: available(row) ? row.total : null })))}
      ${reviewChart("各年涉及项目数", comparisons.map((row) => ({ label: row.start.slice(0, 4), value: available(row) ? row.projects : null })))}
    </div>
    <div class="review-table-scroll" tabindex="0" role="region" aria-label="历年数据明细">
      <table class="review-table"><caption>历年数据明细</caption>
      <thead><tr><th scope="col">年份</th>${metrics.map(([, label]) => `<th scope="col">${label}</th>`).join("")}</tr></thead>
      <tbody>${comparisons.map((row) => `<tr><th scope="row">${row.start.slice(0, 4)}</th>${available(row)
        ? metrics.map(([key]) => `<td>${value(row, key)}</td>`).join("")
        : `<td colspan="${metrics.length}">暂无记录</td>`}</tr>`).join("")}</tbody></table>
    </div>
    ${groups.map(([label, items, description]) => `<section class="review-projects"><h3>${label}</h3>${items.length
      ? `<ul>${items.map((p) => projectNote(p, description(p))).join("")}</ul>`
      : empty("这个时段暂无足够记录。")}</section>`).join("")}
    ${projects.length ? `<details id="annualProjectData"><summary>全部 ${projects.length} 个项目的数据</summary>
      <div class="review-table-scroll" tabindex="0" role="region" aria-label="年度项目数据">
      <table class="review-table"><thead><tr>${["项目", "活动", "活跃天数", "成果", "完成任务", "提交", "工作记录", "AI 会话", "文件活动"].map((label) => `<th scope="col">${label}</th>`).join("")}</tr></thead>
      <tbody>${projects.map((p) => `<tr><th scope="row">${esc(p.name)}</th>${[p.total, p.days, p.results, p.completed, p.commits, p.notes, p.chats, p.files].map((n) => `<td>${n}</td>`).join("")}</tr>`).join("")}</tbody></table>
      </div></details>` : ""}
  </section>`;
}
function reviewReport(report, analysis = "", collecting = false) {
  if (!report) return empty("所选时段尚未开始。") + analysis;
  const status = {live: "进行中", closing: "已生成，仍会纳入当天活动", archived: "已归档", past: "根据历史活动回看"};
  const counts = Object.entries(report.counts).map(([kind, count]) => `${kind} ${count}`).join(" · ");
  const overview = `<p class="review-period">${esc(report.start)} 至 ${esc(report.end)} · ${status[report.status]}</p>
    <p>${report.total} 条活动，${report.completed} 项任务完成，${report.moved} 次手动改期，${report.deferred ?? 0} 次自动顺延。${report.status === "live" ? " 统计至 " + esc(report.through) + "。" : ""}</p>
    ${counts ? `<p class="review-criterion">${esc(counts)}</p>` : ""}`;
  if (collecting) return overview + `<p class="review-criterion">预计 ${esc(report.end)} 20:00（上海时间）生成。</p>`;
  const goalNotes = report.goals.map((g) => `<article class="review-goal">
    <h3>${esc(g.title)}</h3><p class="review-criterion">完成标准 · ${esc(g.criterion)}</p>
    <dl class="review-notes">
      <dt>做得好的地方</dt><dd>${esc(g.good)}</dd>
      <dt>需要改进</dt><dd>${g.gaps.map(esc).join(" ")}</dd>
      <dt>下一步</dt><dd>${esc(g.step)}</dd>
    </dl>
    ${g.evidence.length ? `<ul class="review-evidence">${g.evidence.map((e) => `<li>${reviewDateLink(e.day)} ${esc(e.text)}</li>`).join("")}</ul>` : ""}
  </article>`).join("");
  return `${overview}
    ${analysis}
    ${goalNotes || empty("本期暂无可以对照目标的进展记录。")}
    ${report.unlinked ? `<p class="review-unlinked">还有 ${report.unlinked} 条活动未关联目标。若其中有支持目标的成果，可以补记关联，方便后续核对。</p>` : ""}`;
}
function calendarReviews() {
  if (!data.reviews) return "";
  const {week, weeks, year, years, weekly_comparison, annual_comparison, activity_month} = data.reviews;
  const collecting = !year || year.status === "live";
  const annualBody = collecting
    ? reviewReport(year, "", true)
    : reviewReport(year, annualAnalysis(annual_comparison, year));
  const currentWeek = data.day >= offset(data.today, -((getDate(data.today).getUTCDay() + 6) % 7)) &&
    data.day <= offset(data.today, (7 - getDate(data.today).getUTCDay()) % 7);
  const yearStart = `${data.year}-01-01`;
  const weekOptions = [[data.today, "回到本周"], ...weeks.map((w) => [
    w.start < yearStart ? yearStart : w.start, `${w.start} 至 ${w.end}`,
  ])];
  return `<section class="panel review">
    <div class="panelhead review-heading">
      <h2 id="reviewHeading" tabindex="-1">目标复盘</h2>
      <div class="actions">
        ${select("查看年份", "review_year", years.map((y) => [y, y]), data.year)}
        ${select("历史周次", "review_week", [["", "选择一周"], ...weekOptions], "")}
      </div>
    </div>
    <details id="weekReview" open><summary>${currentWeek ? "本周回顾" : "周回顾"}</summary>${reviewReport(week, weeklyAnalysis(weekly_comparison, activity_month))}</details>
    <details id="yearReview" data-year="${data.year}"><summary>${data.year} 年终总结${collecting ? ' <small class="review-criterion">正在收集中...</small>' : ""}</summary>${annualBody}</details>
  </section>`;
}
function todayPage() {
  const summary = `${cn(data.today, { year: "numeric", month: "long", day: "numeric", weekday: "long" })}`;
  return (
    heading(
      "今日工作台",
      summary,
      iconButton("＋ 添加任务", "task", "", "primary"),
      workdayNote(data.today),
    ) +
    `<section class="focus"><div class="focushead"><div><h2>本周安排</h2><p>今天 ${data.tasks.filter((t) => t.outcome === "open").length} 项待办，${data.events.length} 条活动</p></div>${iconButton("查看日历", "tab", "calendar", "subtle")}</div>${weekStrip()}</section>
 <section class="panel"><div class="panelhead"><h2>今日任务</h2></div>${taskList()}${suggestions()}</section>` +
    heatmap() +
    `<section class="panel"><div class="panelhead"><h2>今日活动</h2>${iconButton("记录成果", "record")}</div>${eventList()}</section>`
  );
}
function calendarPage() {
  const gids = new Set(
    [
      ...data.tasks.map((t) => t.goal),
      ...data.events.map((e) => e.goal),
    ].filter(Boolean),
  );
  const due = data.goals.filter((g) => g.due === data.day);
  due.forEach((g) => gids.add(g.id));
  return (
    heading(
      "工作日历",
      "按天查看项目活动、计划和目标",
      `<input aria-label="查看日期" id="dateJump" type="date" value="${data.day}">${iconButton("回到今天", "day", data.today)}${data.reviews ? iconButton("查看目标复盘", "review") : ""}`,
    ) +
    heatmap() +
    `<div class="detailhead"><div><h2>${md(data.day)} <small>${cn(data.day, { weekday: "long" })}</small></h2><p>当天目标：${esc([...gids].map(gname).join("、") || "暂无关联目标")}</p></div><div class="actions">${iconButton("记录成果", "record")}${iconButton("＋ 安排任务", "task", "", "primary")}</div></div>
 <div class="twocol"><section class="panel"><h2>当天任务</h2>${taskList()}</section><section class="panel"><h2>活动明细</h2>${eventList()}</section></div>` +
    calendarReviews()
  );
}
function goalMilestones(g) {
  const items = (g.milestones || []).map((t) => `<li>
    <a class="milestone-date" href="#tab=calendar&amp;day=${esc(t.scheduled)}"><time datetime="${esc(t.scheduled)}">${esc(t.scheduled)}</time></a>
    <div class="grow"><strong>${esc(t.title)}</strong><div class="meta">${taskStatus(t)}</div></div>
    ${t.outcome === "open" ? `<div class="actions">${iconButton("改期", "move", t.id)}${iconButton("完成", "done", t.id)}</div>` : ""}
  </li>`).join("");
  return `<section class="goal-milestones" aria-label="${esc(g.title)}的里程碑">
    <div class="panelhead"><h3>里程碑</h3>${iconButton("＋ 添加里程碑", "milestone", g.id)}</div>
    ${items ? `<ol class="rows">${items}</ol>` : empty("还没有里程碑。")}
  </section>`;
}
function goalsPage() {
  return (
    heading(
      "我的目标",
      "查看每个目标的里程碑和最终期限",
      iconButton("＋ 新建目标", "goal", "", "primary"),
    ) +
    (data.goals.length
      ? `<div class="goalgrid">${data.goals.map((g) => `<article class="panel goal"><div class="panelhead"><div><div class="meta"><b data-status="${g.status}">${states[g.status]}</b>${priorities[g.priority]}优先级 ${g.due ? " · 最终期限 " + esc(g.due) : ""}</div><h2>${esc(g.title)}</h2></div>${iconButton("编辑目标", "goal", g.id)}</div><dl><dt>完成标准</dt><dd>${esc(g.criterion)}</dd><dt>下一步</dt><dd>${esc(g.next_step || "待定")}</dd><dt>关联项目</dt><dd>${esc(g.projects.map(pname).join("、") || "独立目标")}</dd></dl>${goalMilestones(g)}</article>`).join("")}</div>`
      : `<section class="panel blank"><h2>设定第一个目标</h2><p>写下想达成的成果和完成标准，再选一个今天能开始的行动。</p>${iconButton("新建目标", "goal", "", "primary")}</section>`)
  );
}
function projectFolderDetails(project) {
  let size = "无法读取";
  if (project.size_bytes != null) {
    const units = ["B", "KB", "MB", "GB", "TB", "PB"];
    let amount = project.size_bytes;
    let unit = 0;
    while (amount >= 1000 && unit < units.length - 1) {
      amount /= 1000;
      unit++;
    }
    size = amount.toLocaleString("zh-CN", { maximumFractionDigits: unit ? 1 : 0 }) + " " + units[unit];
  }
  const updated = project.modified_at
    ? `<time datetime="${esc(project.modified_at)}" title="上海时间">${esc(project.modified_at.slice(0, 19).replace("T", " "))}</time>`
    : "无法读取";
  return `<div class="meta">文件夹大小 ${size}</div><div class="meta">最近更新 ${updated}</div>`;
}
function projectsPage() {
  const selected = data.projects.filter((p) => p.state === projectFilter);
  return (
    heading(
      "项目总览",
      "查看文件夹大小、最近更新时间和项目进展",
      iconButton("扫描目录", "scan"),
    ) +
    `<div class="filters">${Object.entries(pstates)
      .map(([k, v]) =>
        iconButton(
          v + " " + data.projects.filter((p) => p.state === k).length,
          "filter",
          k,
          projectFilter === k ? "sel" : "",
          `aria-pressed="${projectFilter === k}"`,
        ),
      )
      .join("")}</div>
 <div class="projectlist">${selected.length ? selected.map((p) => `<article class="project"><div><h2>${esc(p.path)}</h2><div class="meta">${esc(p.stage || "阶段待确认")} · 最近活动 ${p.last_day ? iconButton(p.last_day, "day", p.last_day, "link") : "未记录"}</div>${projectFolderDetails(p)}</div><div><small>最近成果</small><p>${esc(p.result || "待确认")}</p></div><div><small>下一步</small><p>${esc(p.next_step || "待定")}</p>${p.blocker ? `<strong class="warn">阻塞 · ${esc(p.blocker)}</strong>` : ""}</div>${iconButton("更新", "project", p.id)}</article>`).join("") : empty("此分类中还没有项目。")}</div>`
  );
}
function skillsPage() {
  const inventory = data.skill_inventory;
  const skills = inventory?.skills || [];
  const different = skills.filter(s => s.copies.some(c => c.status === "说明不同")).length;
  const title = heading("技能清单", inventory?.message || `${skills.length} 个技能 · ${different} 个存在同名说明差异`, iconButton("刷新清单", "scan"));
  if (!skills.length) return title + empty(inventory?.message || "来源清单中暂时没有技能。");
  const entries = skills.map(skill => {
    const labels = [...new Set(skill.copies.map(c => c.directory))].join("、");
    const attention = skill.copies.filter(c => c.status !== "说明一致");
    const paths = skill.copies.map(c => `<li><span>${esc(c.directory)} · ${esc(c.status)}</span><code>${esc(c.path)}</code></li>`).join("");
    return `<article class="skill-entry"><h2>${esc(skill.name)}</h2><p>共用入口 <code>${esc(skill.entry || "待恢复")}</code></p><details><summary>${esc(labels)}${attention.length ? ' · <strong class="warn">需核对</strong>' : ""}</summary><ul>${paths}</ul></details></article>`;
  }).join("");
  return title + `<section class="panel skills-list"><p>来源 · ${esc(inventory.source)}</p>${entries}</section>`;
}

function scansPage() {
  const { sources, settings } = data.import_status;
  const scope = settings.days ? `最近 ${settings.days} 天（含今天）` : "全部历史";
  return heading("扫描状态", `导入范围 ${scope}`, iconButton("立即扫描", "scan", "", "primary")) +
    `<section class="panel scan-status"><div class="panelhead"><h2>导入来源</h2>
    <div class="actions">${iconButton("导入设置", "scan-config")}${iconButton("清除已导入的会话", "scan-clear")}</div>
    </div>
    <p class="meta">累计导入按来源计数。Git 统计提交，其余来源统计每个会话每天的记录。</p>
    <ul class="rows">${sources.map(source => `<li><div class="grow">
      <div class="scan-source"><strong>${esc(source.source)}</strong><span>${source.enabled ? "已开启" : "已暂停"}</span><b>${source.count} 条</b></div>
      <p class="meta">上次成功扫描 ${esc(source.last_success?.slice(0, 19).replace("T", " ") || "尚无")}</p>
      <p>${esc(source.reason)}</p>
    </div></li>`).join("")}</ul>
    <p class="meta">豆包工作使用手动准备的 JSONL，放入个人助理目录的 <code>imports/doubao/</code>。</p>
    </section>`;
}

function render() {
  // 轮询重绘前记录焦点与滚动位置，避免打断用户操作
  const active = document.activeElement;
  const restore =
    active && content.contains(active) && active.dataset && active.dataset.act
      ? { act: active.dataset.act, id: active.dataset.id }
      : null;
  const scrollLeft = $(".heat-scroll")?.scrollLeft ?? 0;
  const scrollY = window.scrollY;
  const previousReviewYear = $("#yearReview")?.dataset.year;
  const reviewOpen = Object.fromEntries([...content.querySelectorAll(".review details[id]")].map((d) => [d.id, d.open]));

  $("nav").innerHTML = Object.entries(tabs)
    .map(
      ([k, v]) =>
        `<a href="#tab=${k}" data-act="tab" data-id="${k}" aria-current="${tab === k ? "page" : "false"}" class="${tab === k ? "active" : ""}">${ico(k)}<span>${v}</span></a>`,
    )
    .join("");
  updateSyncTime();
  content.innerHTML =
    (data.scan_errors.length
      ? `<details class="warning"><summary>部分目录扫描失败</summary>${data.scan_errors.map((e) => `<p>${esc(e)}</p>`).join("")}</details>`
      : "") +
    {
      today: todayPage,
      calendar: calendarPage,
      goals: goalsPage,
      projects: projectsPage,
      skills: skillsPage,
      scans: scansPage,
    }[tab]();
  document.title = tabs[tab] + " · " + productName;
  for (const [id, open] of Object.entries(reviewOpen)) {
    const detail = document.getElementById(id);
    if (detail && (id !== "yearReview" || previousReviewYear === detail.dataset.year)) detail.open = open;
  }
  activityLayout.disconnect();
  const activityTable = $(".weekly-activity-table");
  if (activityTable) activityLayout.observe(activityTable);

  // 还原滚动位置
  const nextScroller = $(".heat-scroll");
  if (nextScroller) nextScroller.scrollLeft = scrollLeft;
  if (focusEvent) {
    const event = document.getElementById("activity-" + focusEvent);
    focusEvent = null;
    if (event) {
      focusHeading = false;
      event.focus();
      event.scrollIntoView({ block: "center", behavior: reduced ? "instant" : "smooth" });
      return;
    }
  }
  if (focusActivity) {
    focusActivity = false;
    const cell = $(".heat .cell.chosen");
    if (cell) {
      focusHeading = false;
      cell.focus({ preventScroll: true });
      cell.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
      return;
    }
  }
  if (!focusHeading && window.scrollY !== scrollY) window.scrollTo(0, scrollY);

  // 主动导航 / 提交成功后聚焦标题，其余情况还原原控件焦点
  if (focusHeading) {
    focusHeading = false;
    const h = content.querySelector('h1[tabindex="-1"]');
    if (h) h.focus({ preventScroll: true });
  } else if (restore) {
    const sel = `[data-act="${restore.act}"]${restore.id !== undefined ? `[data-id="${restore.id}"]` : ""}`;
    const el = content.querySelector(sel);
    if (el) el.focus({ preventScroll: true });
  }
}
function field(label, name, val = "", type = "text", req = false) {
  return `<label>${esc(label)}<input name="${name}" type="${type}" value="${esc(val)}" ${req ? "required" : ""} ${type === "text" ? 'maxlength="4000"' : ""}></label>`;
}
function select(label, name, options, val, multiple = false) {
  return `<label>${esc(label)}<select name="${name}" ${multiple ? 'multiple size="4"' : ""}>${options.map(([k, v]) => `<option value="${esc(k)}" ${(Array.isArray(val) ? val.map(String).includes(String(k)) : String(k) === String(val ?? "")) ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></label>`;
}
function openForm(action, id, tasks = []) {
  let title = "",
    fields = "",
    op = "",
    item;
  const projectOptions = data.projects
    .filter((p) => p.state === "tracked")
    .map((p) => [p.id, p.path]);
  const related = () =>
    select(
      "关联目标",
      "goal",
      [
        ["", "独立事项"],
        ...data.goals
          .filter((g) => g.status === "active")
          .map((g) => [g.id, g.title]),
      ],
      "",
    ) + select("关联项目", "project", [["", "无"], ...projectOptions], "");
  if (action === "scan-config" || action === "scan-clear") {
    const clearing = action === "scan-clear";
    title = clearing ? "清除已导入的会话" : "导入设置";
    op = action;
    const sources = data.import_status.sources.filter(source => !clearing || source.source !== "Git");
    fields = `<p>${clearing ? "清除会删除助理保存的会话和摘要，并暂停所选来源。原始日志和已确认成果会保留。" : "保存后立即扫描。回看范围适用于后续导入，已导入记录可继续查看。"}</p>` +
      `<fieldset class="scan-source-options"><legend>选择来源</legend>${sources.map(source =>
        `<label><input type="checkbox" name="source" value="${esc(source.source)}" ${!clearing && source.enabled ? "checked" : ""}> ${esc(source.source)}</label>`).join("")}</fieldset>` +
      (clearing
        ? '<label class="scan-confirm"><input name="confirmed" type="checkbox" required> 我确认清除所选来源的已导入会话</label>'
        : field("回看天数（0 表示全部）", "days", data.import_status.settings.days, "number", true));
  } else if (action === "chat-link" || action === "chat-record") {
    const chat = data.events.find((event) => event.id === id);
    const linking = action === "chat-link";
    title = linking ? "关联任务" : "从会话记录成果";
    op = action;
    const options = tasks.map((task) => [
      task.id,
      [task.title, task.goal, task.scheduled, task.status === "done" ? "已完成" : ""].filter(Boolean).join(" · "),
    ]);
    const selected = !linking && chat.linked_tasks.length === 1 ? chat.linked_tasks[0].id : "";
    fields = `<p>${esc(chat.summary || chat.title)}</p><input type="hidden" name="conversation" value="${id}">` +
      select("任务", "task", [["", linking ? "请选择任务" : "独立成果"], ...options], selected);
    if (!linking) {
      fields += field("实际成果", "title", "", "text", true) +
        field("成果日期", "day", chat.day, "date", true) +
        select("目标（独立成果可选）", "goal", [["", "无"], ...data.goals.map(g => [g.id, g.title])], "");
    }
  } else if (action === "goal") {
    item = data.goals.find((g) => g.id === id) || {};
    title = id ? "编辑目标" : "新建目标";
    op = id ? "goal-edit" : "goal-add";
    fields =
      field("目标", "title", item.title, "text", true) +
      field("完成标准", "criterion", item.criterion, "text", true) +
      field("下一步", "next_step", item.next_step) +
      select(
        "优先级",
        "priority",
        Object.entries(priorities),
        item.priority ?? 2,
      ) +
      field("最终期限", "due", item.due, "date") +
      select(
        "目标状态",
        "status",
        Object.entries(states),
        item.status || "active",
      ) +
      select(
        "关联项目（可多选）",
        "projects",
        data.projects
          .filter((p) => p.state === "tracked" || item.projects?.includes(p.id))
          .map((p) => [p.id, p.path]),
        item.projects || [],
        true,
      ) +
      `<section class="milestone-editor"><div class="panelhead"><h3>新增里程碑</h3><button type="button" data-add-milestone>＋ 添加一行</button></div><div data-milestone-fields></div></section>`;
  } else if (action === "milestone") {
    title = "添加里程碑";
    op = "task-add";
    fields =
      `<p>${esc(gname(id))}</p><input type="hidden" name="goal" value="${id}">` +
      field("任务", "title", "", "text", true) +
      field("日期", "day", data.day, "date", true);
  } else if (action === "project") {
    item = data.projects.find((p) => p.id === id);
    title = item.path;
    op = "project-edit";
    fields =
      select("纳管状态", "state", Object.entries(pstates), item.state) +
      field("当前阶段", "stage", item.stage) +
      field("最近确认的成果", "result", item.result) +
      field("阻塞", "blocker", item.blocker) +
      field("下一步", "next_step", item.next_step);
  } else if (action === "task" || action === "record") {
    title = action === "task" ? "安排任务" : "记录成果";
    op = action === "task" ? "task-add" : "record";
    fields =
      field(
        action === "task" ? "任务" : "完成了什么",
        "title",
        "",
        "text",
        true,
      ) +
      field("日期", "day", data.day, "date", true) +
      related();
    if (action === "record")
      fields +=
        field("来源", "source", "手动记录") +
        field("关联提交（可选 SHA）", "commit");
  } else {
    item = data.tasks.find((t) => t.id === id) ||
      data.goals.flatMap((g) => g.milestones || []).find((t) => t.id === id);
    title = action === "move" ? "调整任务日期" : "完成任务";
    op = action === "move" ? "task-move" : "task-done";
    fields =
      `<p>${esc(item.title)}</p>` +
      (action === "move"
        ? field("新日期", "day", item.scheduled, "date", true)
        : field("实际成果", "result", item.title, "text", true) +
          field("完成日期", "day", data.today, "date", true));
  }
  formContext = {
    op,
    requestId: crypto.randomUUID(),
    id: item?.id,
    version: item?.version,
  };
  $("#dialogTitle").textContent = title;
  $("#fields").innerHTML = fields;
  if (action === "chat-link") editor.elements.task.required = true;
  if (action === "scan-config") {
    editor.elements.days.min = 0;
    editor.elements.days.max = 3650;
    editor.elements.days.step = 1;
  }
  $("#formError").textContent = "";
  dialog.showModal();
}
editor.addEventListener("click", (e) => {
  if (e.target.closest("[data-add-milestone]")) {
    const list = editor.querySelector("[data-milestone-fields]");
    list.insertAdjacentHTML("beforeend", `<div class="milestone-fields">
      ${field("任务", "milestone_title", "", "text", true)}
      ${field("日期", "milestone_day", "", "date", true)}
      <button type="button" data-remove-milestone aria-label="移除这一行">移除</button>
    </div>`);
    list.lastElementChild.querySelector("input").focus();
  }
  if (e.target.closest("[data-remove-milestone]")) {
    e.target.closest(".milestone-fields").remove();
    editor.querySelector("[data-add-milestone]").focus();
  }
});
editor.onsubmit = async (e) => {
  e.preventDefault();
  const f = new FormData(editor),
    v = Object.fromEntries(f),
    ctx = formContext;
  if (editor.elements.projects) v.projects = f.getAll("projects").map(Number);
  if (editor.querySelector("[data-milestone-fields]")) {
    const dates = f.getAll("milestone_day");
    v.milestones = f.getAll("milestone_title").map((title, i) => ({ title, day: dates[i] }));
    delete v.milestone_title;
    delete v.milestone_day;
  }
  for (const k of ["project", "goal", "priority", "conversation", "task"])
    if (k in v) v[k] = v[k] ? Number(v[k]) : null;
  v.request_id = ctx.requestId;
  if (ctx.id) {
    v.id = ctx.id;
    v.version = ctx.version;
  }
  const b = editor.querySelector('[type="submit"]');
  const originalLabel = b.textContent;
  b.disabled = true;
  b.setAttribute("aria-busy", "true");
  b.textContent = "保存中…";
  try {
    let message = "已保存";
    if (ctx.op === "scan-config") {
      const result = await api("/api/scan/settings", { sources: f.getAll("source"), days: Number(v.days) });
      if (result.scan_errors.length) message = "设置已保存，部分扫描遇到问题";
    } else if (ctx.op === "scan-clear") {
      const result = await api("/api/scan/clear", { sources: f.getAll("source"), confirmed: f.has("confirmed") });
      message = `已清除 ${result.removed} 条会话记录，所选来源已暂停`;
    } else {
      await api("/api/apply", { op: ctx.op, data: v });
    }
    dialog.close();
    focusHeading = true;
    await load();
    notice(message);
  } catch (e) {
    if (/版本|更新|过期|version|stale/i.test(e.message)) {
      // 版本冲突：旧表单已失效，关闭后提示重新打开
      dialog.close();
      $("#formError").textContent = "";
      notice("数据已更新，请重新打开后重试");
    } else {
      $("#formError").textContent = e.message;
    }
    await load();
  } finally {
    b.disabled = false;
    b.removeAttribute("aria-busy");
    b.textContent = originalLabel;
  }
};
async function act(a, id) {
  if (a === "tab") return nav(id);
  if (a === "day") return nav("calendar", id);
  if (a === "activity-month" || a === "activity-today") {
    if (a === "activity-today") {
      reviewMonth = "";
    } else {
      const month = getDate((reviewMonth || data.reviews.activity_month.month) + "-01");
      month.setUTCMonth(month.getUTCMonth() + Number(id));
      reviewMonth = iso(month).slice(0, 7);
    }
    return load();
  }
  if (a === "review") {
    const heading = $("#reviewHeading");
    heading.focus({ preventScroll: true });
    heading.scrollIntoView({ block: "start", behavior: reduced ? "instant" : "smooth" });
    return;
  }
  if (a === "year") {
    const y = Number(id);
    if (y < 1000 || y > 9998) return;
    const old = data.day.slice(5),
      v = `${y}-${old}`;
    return nav("calendar", iso(getDate(v)).startsWith(v) ? v : `${y}-02-28`);
  }
  if (a === "filter") {
    projectFilter = id;
    return render();
  }
  if (a === "scan") {
    const r = await api("/api/scan", {});
    await load();
    return notice(r.scan_errors.length ? "部分目录扫描失败" : "项目已扫描");
  }
  if (a === "suggest") {
    const g = data.suggestions.find(g => g.id === Number(id));
    const goal = data.goals.find(item => item.id === g.id);
    await api("/api/apply", {
      op: "task-add",
      data: {
        suggestion_version: g.version,
        title: g.suggested_title,
        task_id: g.task_id,
        task_version: g.task_version,
        day: data.today,
        goal: g.id,
        project: goal.projects.length === 1 ? goal.projects[0] : null,
      },
    });
    await load();
    return notice("已排入今天");
  }
  if (a === "chat-link" || a === "chat-record") {
    const tasks = await api("/api/conversation-tasks");
    if (a === "chat-link" && !tasks.length) return notice("先添加一项任务，再关联会话");
    return openForm(a, Number(id), tasks);
  }
  openForm(a, Number(id) || null);
}
document.addEventListener("click", async (e) => {
  if (e.target.closest("[data-close]")) return dialog.close();
  const reviewDate = e.target.closest("[data-review-date]");
  if (reviewDate && reviewDate.hash === location.hash && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
    e.preventDefault();
    return route();
  }
  const b = e.target.closest("[data-act],#sync");
  if (!b) return;
  const isScan = (b.dataset.act || "scan") === "scan";
  const isIconSync = b.id === "sync";
  const originalLabel = b.textContent;
  b.disabled = true;
  b.setAttribute("aria-busy", "true");
  if (isScan && !isIconSync) b.textContent = "扫描中…";
  try {
    await act(b.dataset.act || "scan", b.dataset.id);
  } catch (err) {
    notice(err.message);
  } finally {
    b.disabled = false;
    b.removeAttribute("aria-busy");
    if (isScan && !isIconSync) b.textContent = originalLabel;
  }
});
document.addEventListener("change", (e) => {
  if (e.target.matches("#dateJump,.heat-date") && e.target.value)
    nav("calendar", e.target.value);
  if (e.target.matches('[name="review_week"]') && e.target.value)
    nav("calendar", e.target.value);
  if (e.target.matches('[name="review_year"]') && e.target.value)
    nav("calendar", `${e.target.value}-12-31`);
});
document.addEventListener("keydown", (event) => {
  const cell = event.target.closest(".cell");
  if (!cell) return;
  const delta = {
    ArrowLeft: -7,
    ArrowRight: 7,
    ArrowUp: -1,
    ArrowDown: 1,
    PageUp: -28,
    PageDown: 28,
  }[event.key];
  let id = null;
  if (delta) id = offset(cell.dataset.id, delta);
  else if (event.key === "Home") id = `${data.year}-01-01`;
  else if (event.key === "End") id = `${data.year}-12-31`;
  if (!id) return;
  event.preventDefault();
  const target = document.querySelector('.cell[data-id="' + id + '"]');
  if (target) {
    cell.tabIndex = -1;
    target.tabIndex = 0;
    target.focus({ preventScroll: reduced });
    if (reduced) {
      // 关闭平滑滚动时，手动保证目标格子在可视区域内
      const scroller = $(".heat-scroll");
      if (scroller) {
        const r = target.getBoundingClientRect(),
          s = scroller.getBoundingClientRect();
        if (r.left < s.left) scroller.scrollLeft -= s.left - r.left + 8;
        else if (r.right > s.right) scroller.scrollLeft += r.right - s.right + 8;
      }
    }
  }
});
window.addEventListener("hashchange", () => {
  // skip link 使用 #content，不应被当作 tab 路由
  if (location.hash === "#content") {
    const h = content.querySelector('h1[tabindex="-1"]');
    (h || content).focus({ preventScroll: true });
    return;
  }
  focusHeading = true;
  route();
});
window.addEventListener("focus", () => {
  if (!dialog.open) load(true);
});
// 轮询防干扰：记录最近输入时间
document.addEventListener("input", () => { lastInput = Date.now(); }, true);
document.addEventListener("keydown", () => { lastInput = Date.now(); }, true);
document.addEventListener("focusout", () => {
  if (pendingRender && !document.hidden && !dialog.open) {
    pendingRender = false;
    load(true);
  }
});
setInterval(() => {
  if (document.hidden || dialog.open) return;
  const active = document.activeElement;
  if (
    (active && content.contains(active)) ||
    (active && $("nav")?.contains(active)) ||
    Date.now() - lastInput < 3000
  ) {
    pendingRender = true;
    return;
  }
  pendingRender = false;
  load(true);
}, 4000);
route();
