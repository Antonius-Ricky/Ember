"use strict";

const token = document.querySelector('meta[name="csrf-token"]').content;
const $ = (selector) => document.querySelector(selector);
const tooltip = $("#tooltip");
let state = null;
let range = "7";
let settingsFilled = false;
let stopped = false;

// Every value from the server reaches the page as a text node, never as HTML.
function el(tag, attributes, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, value);
  node.append(...children.filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

function svg(tag, attributes, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes || {})) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

// ---------- formatting ----------
const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
const whole = new Intl.NumberFormat("en");
const percent = (value) => `${Math.round(value)}%`;
const when = (epoch) => new Date(epoch * 1000).toLocaleString("en-GB",
  { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const shortDate = (date) => date.toLocaleDateString("en-GB", { day: "numeric", month: "short" });
const used = (bucket) => bucket.input + bucket.output + bucket.cache_write;

function duration(seconds) {
  const minutes = Math.max(0, Math.round(seconds / 60));
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ${minutes % 60} min`;
  return `${Math.floor(hours / 24)} d ${hours % 24} h`;
}

function meter(value, level, marker, markerText) {
  const fill = el("i");
  fill.style.width = `${Math.min(100, value)}%`;
  const bar = el("div", { class: `meter ${level}`, role: "meter", "aria-valuemin": "0",
    "aria-valuemax": "100", "aria-valuenow": String(Math.round(value)) }, fill);
  if (marker !== undefined) {
    const tick = el("b", { title: markerText || `An even pace would be at ${percent(marker)}` });
    tick.style.left = `${marker}%`;
    bar.append(tick);
  }
  return bar;
}

// ---------- home ----------
function levelOf(value, thresholds) {
  if (value >= thresholds[1]) return "critical";
  return value >= thresholds[0] ? "warning" : "";
}

// The four cards across the top share one layout, so their rows line up.
function statCard(node, title, card) {
  const parts = [el("h2", {}, title)];
  if (card.message) {
    parts.push(el("p", { class: "muted" }, card.message));
  } else {
    parts.push(el("div", { class: "hero" }, card.value, el("small", {}, card.unit)), card.meter,
      el("dl", { class: "facts" }, ...card.rows.map(([label, value, kind]) =>
        el("div", {}, el("dt", {}, label), el("dd", { class: kind || "" }, value)))));
  }
  if (card.footer) parts.push(el("p", { class: `foot ${card.footerKind || "muted"}` }, card.footer));
  node.replaceChildren(...parts);
}

const clock = (epoch) => new Date(epoch * 1000).toLocaleString("en-GB",
  { weekday: "short", hour: "2-digit", minute: "2-digit" });

// "What is left when this window resets", as a short row value.
function leftAt(result) {
  if (!result) return ["Not enough data"];
  return result.limit_at ? [`Limit ${clock(result.limit_at)}`, "text-critical"] : [`${percent(result.left)} left`];
}

function windowCard(node, title, data, thresholds) {
  if (!data) {
    statCard(node, title, { message: "No reading yet. Press Refresh usage, or enter it by hand below." });
    return;
  }
  const seconds = state.now - data.fetched_at;
  const age = `${data.source === "manual" ? "Entered by hand" : "Read"} ${seconds < 60 ? "just now" : `${duration(seconds)} ago`}`;
  const footer = data.stale ? `⚠ ${age}. Press Refresh usage.` : age;
  const footerKind = data.stale ? "text-warning" : "muted";
  if (data.state === "reset") {
    statCard(node, title, { message: "This window has reset. Waiting for a new reading.", footer, footerKind });
    return;
  }
  const shown = data.shown ?? data.pct;
  const level = thresholds ? levelOf(shown, thresholds) : "";
  const gap = Math.round(data.behind);
  const pace = gap > 5 ? `${gap} pts behind` : gap < -5 ? `${-gap} pts ahead` : "On track";
  let last = ["Pace", pace];
  if (data.daily_budget === undefined) {
    const outlook = data.state === "at_limit" ? ["Limit reached", "text-critical"]
      : data.state === "too_early" ? ["Too early to tell"] : leftAt(data.average);
    last = ["At reset", ...outlook];
  }
  statCard(node, title, {
    value: percent(shown),
    unit: level === "critical" ? "used · ⛔ almost full" : level ? "used · ⚠ getting close" : "used",
    meter: meter(shown, level, data.expected_pct),
    rows: [["Resets in", duration(data.resets_at - state.now)], ["Resets at", clock(data.resets_at)], last],
    footer, footerKind,
  });
}

function outlookCard() {
  const node = $("#outlook"), data = state.weekly;
  if (!data || data.state === "reset" || !data.average) {
    statCard(node, "Weekly forecast", { message: data && data.state === "at_limit"
      ? "The weekly limit is used up." : "Not enough of this week yet to forecast." });
    return;
  }
  const average = data.average;
  statCard(node, "Weekly forecast", {
    value: percent(100 - average.left),
    unit: "by reset",
    meter: meter(100 - average.left, average.limit_at ? "critical" : ""),
    rows: [
      average.limit_at ? ["Limit hit", clock(average.limit_at), "text-critical"] : ["Would go unused", percent(average.left)],
      ["At recent rate", ...leftAt(data.recent)],
      ["Daily budget", percent(data.daily_budget)],
    ],
    footer: "Based on your average rate this week",
  });
}

function todayCard() {
  const series = daySeries(state.usage["7"].days, "7");
  const today = series[series.length - 1].bucket;
  const earlier = series.slice(0, -1).map((item) => used(item.bucket)).filter(Boolean);
  const average = earlier.reduce((sum, value) => sum + value, 0) / (earlier.length || 1);
  const change = average ? (used(today) - average) / average * 100 : null;
  const top = Math.max(1, ...series.map((item) => used(item.bucket)));
  statCard($("#today"), "Today", {
    value: compact.format(used(today)),
    unit: "tokens",
    meter: meter(used(today) / top * 100, "", average ? average / top * 100 : undefined,
      `Your average active day: ${compact.format(average)}`),
    rows: [
      ["Against average", change === null ? "No earlier days" : `${change >= 0 ? "▲" : "▼"} ${percent(Math.abs(change))}`],
      ["Replies", whole.format(today.responses || 0)],
      ["Cache reads", compact.format(today.cache_read)],
    ],
    footer: "Line marks your average day",
  });
}

function renderTips() {
  const tips = state.tips.map((tip) => el("div", { class: "row" }, el("div", { class: "grow" },
    el("strong", {}, tip.level === "warning" ? "⚠ " : "", tip.title),
    el("div", { class: "muted" }, tip.detail))));
  $("#tips").replaceChildren(...(tips.length ? tips : [el("p", {}, "Nothing to flag. Nice work.")]));
}

function barList(node, items, label) {
  const top = items.slice(0, 5);
  const max = Math.max(1, ...top.map(used));
  const total = items.reduce((sum, item) => sum + used(item), 0);
  const rows = top.map((item) => {
    const bar = el("div", { class: "bar" });
    bar.style.width = `${used(item) / max * 100}%`;
    return el("div", { class: "bar-row", title: item.key },
      el("div", { class: "session-head" }, el("span", {}, label(item)),
        el("span", { class: "muted" }, `${compact.format(used(item))} · ${percent(used(item) / total * 100)}`)),
      bar);
  });
  $(node).replaceChildren(...(rows.length ? rows : [el("p", { class: "muted" }, "No usage yet.")]));
}

// Weekly usage against an even pace: what was recorded, and where it is heading.
function burnChart() {
  const node = $("#burn"), burn = state.burn, weekly = state.weekly;
  if (!burn || !burn.points.length) {
    node.replaceChildren(el("p", { class: "muted" }, "No reading for this week yet. Press Refresh usage."));
    return;
  }
  const width = Math.max(320, node.clientWidth), height = 250;
  const left = 40, right = 14, top = 10, bottom = 24;
  const wide = width - left - right, tall = height - top - bottom;
  const x = (time) => left + (time - burn.start) / (burn.end - burn.start) * wide;
  const y = (pct) => top + (1 - Math.min(100, pct) / 100) * tall;
  const line = (points) => points.map(([t, p], i) => `${i ? "L" : "M"}${x(t)},${y(p)}`).join("");
  const chart = svg("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img",
    "aria-label": `Weekly usage is ${percent(weekly.shown ?? weekly.pct)}` });

  for (const value of [0, 25, 50, 75, 100]) {
    chart.append(svg("line", { class: "grid-line", x1: left, x2: width - right, y1: y(value), y2: y(value) }),
      svg("text", { x: left - 8, y: y(value) + 4, "text-anchor": "end" }, `${value}%`));
  }
  const day = new Date(burn.start * 1000);
  day.setHours(24, 0, 0, 0);
  for (; day.getTime() / 1000 < burn.end; day.setDate(day.getDate() + 1)) {
    const at = x(day.getTime() / 1000);
    chart.append(svg("line", { class: "grid-line", x1: at, x2: at, y1: top + tall, y2: top + tall + 4 }));
    const middle = x(day.getTime() / 1000 + 43200);
    if (middle < width - right - 12) {
      chart.append(svg("text", { x: middle, y: height - 5, "text-anchor": "middle" },
        day.toLocaleDateString("en-GB", { weekday: "short" })));
    }
  }

  const first = burn.points[0], last = burn.points[burn.points.length - 1];
  chart.append(svg("path", { class: "pace", d: line([[burn.start, 0], [burn.end, 100]]) }));
  chart.append(svg("path", { class: "gap", d: line([[burn.start, 0], first]) }));
  chart.append(svg("path", { class: "actual", d: line(burn.points) }));
  if (weekly.average) {
    const end = weekly.average.limit_at
      ? [weekly.average.limit_at, 100] : [burn.end, 100 - weekly.average.left];
    chart.append(svg("path", { class: "forecast", d: line([last, end]) }));
    chart.append(svg("text", { class: "label", x: Math.min(x(end[0]), width - right) - 4,
      y: y(end[1]) + 18, "text-anchor": "end" }, percent(end[1])));
  }
  chart.append(svg("circle", { class: "dot", cx: x(last[0]), cy: y(last[1]), r: 4.5 }));
  chart.append(svg("text", { class: "label", x: x(last[0]) - 8, y: y(last[1]) - 8, "text-anchor": "end" },
    percent(weekly.shown ?? weekly.pct)));

  const cursor = svg("line", { class: "cursor", y1: top, y2: top + tall, x1: -10, x2: -10 });
  const hit = svg("rect", { class: "plot", x: left, y: top, width: wide, height: tall });
  hit.addEventListener("pointermove", (event) => {
    const box = chart.getBoundingClientRect();
    const at = (event.clientX - box.left) * (width / box.width);
    const near = burn.points.reduce((best, p) => (Math.abs(x(p[0]) - at) < Math.abs(x(best[0]) - at) ? p : best));
    cursor.setAttribute("x1", x(near[0]));
    cursor.setAttribute("x2", x(near[0]));
    const even = (near[0] - burn.start) / (burn.end - burn.start) * 100;
    showTip(`${when(near[0])}\n${percent(near[1])} used\nEven pace: ${percent(even)}`, event.clientX, event.clientY);
  });
  hit.addEventListener("pointerleave", () => {
    tooltip.hidden = true;
    cursor.setAttribute("x1", -10);
    cursor.setAttribute("x2", -10);
  });
  chart.append(cursor, hit);

  const key = (kind, text) => el("span", {}, el("i", { class: kind }), text);
  node.replaceChildren(chart, el("div", { class: "legend keys" }, key("actual", "Recorded"),
    key("forecast", "Projected"), key("pace", "Even pace"), key("gap", "Before Ember recorded")));
}

function renderHome() {
  renderNext($("#home-next"), false);
  renderTips();
  windowCard($("#weekly"), "This week", state.weekly);
  windowCard($("#five-hour"), "5-hour window", state.five_hour, state.settings.limit_thresholds);
  outlookCard();
  todayCard();
  burnChart();
  columnChart($("#home-days"), daySeries(state.usage["7"].days, "7"), used, 170);
  barList("#home-projects", state.usage["7"].projects, (item) => item.name);
  barList("#home-models", state.usage["7"].models, (item) => item.key.replace(/^claude-/, ""));
  const sessions = state.sessions.slice(0, 6).map((session) => {
    const level = levelOf(session.pct, state.settings.context_thresholds);
    const advice = level === "critical" ? "⛔ Start a new session now" : level ? "⚠ Start a new session soon" : "";
    return el("div", { class: "session" },
      el("div", { class: "session-head" },
        el("span", {}, el("strong", {}, session.project), ` — ${session.title}`),
        advice && el("span", { class: `badge ${level}` }, advice)),
      meter(session.pct, level),
      el("span", { class: "muted" },
        `${percent(session.pct)} full · ${compact.format(session.tokens)} of ${compact.format(session.window)} tokens · ` +
        `${session.model} · ${duration(state.now - session.last_ts)} ago`));
  });
  $("#sessions").replaceChildren(...(sessions.length ? sessions
    : [el("p", { class: "muted" }, "No sessions in the last 24 hours.")]));
}

$("#refresh-usage").addEventListener("click", async (event) => {
  const node = event.target, status = $("#refresh-status");
  node.disabled = true;
  const reply = await post("/api/refresh-usage", {}, status, "Checking…");
  if (reply) status.textContent = reply.message;
  node.disabled = false;
});

// ---------- usage ----------
function showTip(text, x, y) {
  tooltip.textContent = text;
  tooltip.hidden = false;
  tooltip.style.left = `${Math.min(x + 12, window.innerWidth - tooltip.offsetWidth - 8)}px`;
  tooltip.style.top = `${Math.max(8, y - tooltip.offsetHeight - 12)}px`;
}

function daySeries(days, span = range) {
  const found = new Map(days.map((day) => [day.key, day]));
  const today = new Date(state.now * 1000);
  today.setHours(12, 0, 0, 0);
  let count = Number(span);
  if (span === "all") {
    count = days.length ? Math.round((today - new Date(`${days[0].key}T12:00:00`)) / 864e5) + 1 : 0;
  }
  const series = [];
  for (let back = count - 1; back >= 0; back -= 1) {
    const date = new Date(today);
    date.setDate(date.getDate() - back);
    const key = [date.getFullYear(), String(date.getMonth() + 1).padStart(2, "0"),
      String(date.getDate()).padStart(2, "0")].join("-");
    series.push({ date, bucket: found.get(key) || { input: 0, output: 0, cache_write: 0, cache_read: 0 } });
  }
  return series;
}

function niceCeiling(value) {
  const power = 10 ** Math.floor(Math.log10(value || 1));
  return [1, 2, 4, 5, 10].map((step) => step * power).find((top) => top >= value);
}

function columnChart(node, series, value, height) {
  if (!series.length) {
    node.replaceChildren(el("p", { class: "muted" }, "No usage in this range."));
    return;
  }
  const width = Math.max(320, node.clientWidth);
  const left = 46, bottom = 22, top = 8;
  const plot = height - bottom - top;
  const max = niceCeiling(Math.max(...series.map((item) => value(item.bucket))));
  const slot = (width - left) / series.length;
  const bar = Math.max(1, Math.min(28, slot - 2));
  const chart = svg("svg", { viewBox: `0 0 ${width} ${height}`, height });
  for (const share of [0, 0.5, 1]) {
    const y = top + plot * (1 - share);
    chart.append(svg("line", { class: "grid-line", x1: left, x2: width, y1: y, y2: y }),
      svg("text", { x: left - 8, y: y + 4, "text-anchor": "end" }, compact.format(max * share)));
  }
  const every = Math.ceil(series.length / Math.max(1, Math.floor((width - left) / 64)));
  series.forEach((item, index) => {
    const x = left + slot * index;
    const tall = value(item.bucket) / max * plot;
    if (tall > 0) {
      const x0 = x + (slot - bar) / 2, y0 = top + plot - tall, r = Math.min(4, bar / 2, tall);
      chart.append(svg("path", { class: "column", d:
        `M${x0},${top + plot}V${y0 + r}Q${x0},${y0} ${x0 + r},${y0}H${x0 + bar - r}` +
        `Q${x0 + bar},${y0} ${x0 + bar},${y0 + r}V${top + plot}Z` }));
    }
    if ((series.length - 1 - index) % every === 0) {
      chart.append(svg("text", { x: x + slot / 2, y: height - 6, "text-anchor": "middle" }, shortDate(item.date)));
    }
    const label = `${shortDate(item.date)}\n${whole.format(value(item.bucket))} tokens`;
    const hit = svg("rect", { class: "hit", x, y: top, width: slot, height: plot, tabindex: 0, "aria-label": label });
    hit.addEventListener("pointermove", (event) => showTip(label, event.clientX, event.clientY));
    hit.addEventListener("focus", () => {
      const box = hit.getBoundingClientRect();
      showTip(label, box.x, box.y);
    });
    for (const type of ["pointerleave", "blur"]) hit.addEventListener(type, () => { tooltip.hidden = true; });
    chart.append(hit);
  });
  node.replaceChildren(chart);
}

function table(headings, rows, empty) {
  if (!rows.length) return el("p", { class: "muted" }, empty);
  return el("table", {},
    el("thead", {}, el("tr", {}, ...headings.map(([text, kind]) => el("th", { class: kind || "" }, text)))),
    el("tbody", {}, ...rows));
}

function ranking(title, items, label) {
  const max = Math.max(1, ...items.map(used));
  const rows = items.map((item) => {
    const bar = el("div", { class: "bar" });
    bar.style.width = `${used(item) / max * 100}%`;
    return el("tr", {},
      el("td", { title: item.key }, label(item)),
      el("td", { class: "bar-cell" }, bar),
      el("td", { class: "num" }, compact.format(used(item))),
      el("td", { class: "num" }, compact.format(item.cache_read)),
      el("td", { class: "num" }, whole.format(item.responses)));
  });
  return table([[title], [""], ["Tokens", "num"], ["Cache read", "num"], ["Responses", "num"]],
    rows, "No usage in this range.");
}

function renderCache(total) {
  const sent = total.input + total.cache_write + total.cache_read;
  if (!sent) {
    $("#cache").replaceChildren(el("p", { class: "muted" }, "No usage in this range."));
    return;
  }
  const parts = [["read", "Cache read", total.cache_read], ["write", "Cache write", total.cache_write]];
  const bar = el("div", { class: "stack", role: "img",
    "aria-label": parts.map(([, name, value]) => `${name} ${percent(value / sent * 100)}`).join(", ") });
  for (const [kind, , value] of parts) {
    if (!value) continue;
    const piece = el("i", { class: kind });
    piece.style.flexGrow = String(value);
    bar.append(piece);
  }
  const legend = el("div", { class: "legend" }, ...parts.map(([kind, name, value]) => el("span", {},
    el("i", { class: kind }), `${name}: ${compact.format(value)} (${percent(value / sent * 100)})`)));
  const hit = total.cache_read / sent * 100;
  $("#cache").replaceChildren(bar, legend, el("p", {},
    `${hit.toFixed(1)}% of the context sent came from the cache. ` +
    `Only ${whole.format(total.input)} tokens were sent without caching.`));
}

function renderExpensive(items) {
  const rows = items.map((s) => el("tr", {},
    el("td", {}, s.title, el("div", { class: "muted" }, `${s.project} · ${s.model}`)),
    el("td", { class: "num" }, compact.format(s.tokens)),
    el("td", { class: "num" }, compact.format(s.cache_read)),
    el("td", { class: "num" }, whole.format(s.responses)),
    el("td", { class: "num" }, compact.format(s.avg_context)),
    el("td", { class: "num" }, compact.format(s.peak))));
  $("#expensive").replaceChildren(table([["Session"], ["Tokens", "num"], ["Cache read", "num"],
    ["Replies", "num"], ["Avg context", "num"], ["Peak", "num"]], rows, "No sessions in this range."));
}

function renderUsage() {
  const data = state.usage[range];
  for (const button of document.querySelectorAll("[data-range]")) {
    button.setAttribute("aria-pressed", String(button.dataset.range === range));
  }
  const tiles = [["Output", data.total.output], ["Input", data.total.input],
    ["Cache write", data.total.cache_write], ["Cache read", data.total.cache_read]];
  $("#totals").replaceChildren(...tiles.map(([name, value]) => el("div", { class: "card tile", title: whole.format(value) },
    el("span", { class: "muted" }, name), el("strong", {}, compact.format(value)))));
  renderCache(data.total);
  renderExpensive(state.expensive[range]);
  const series = daySeries(data.days);
  columnChart($("#day-chart"), series, used, 200);
  columnChart($("#cache-chart"), series, (bucket) => bucket.cache_read, 130);
  $("#day-table").replaceChildren(table([["Day"], ["Tokens", "num"], ["Cache read", "num"]],
    series.map((item) => el("tr", {}, el("td", {}, shortDate(item.date)),
      el("td", { class: "num" }, whole.format(used(item.bucket))),
      el("td", { class: "num" }, whole.format(item.bucket.cache_read)))), "No usage in this range."));
  $("#projects").replaceChildren(ranking("Project", data.projects, (item) => item.name));
  $("#models").replaceChildren(ranking("Model", data.models, (item) => item.key));

  const inLogs = new Map(data.skills.map((skill) => [skill.key, skill]));
  const names = new Set([...state.skills.map((skill) => skill.name), ...inLogs.keys()]);
  const rows = [...names].map((name) => {
    const counter = state.skills.find((skill) => skill.name === name);
    const log = inLogs.get(name);
    return el("tr", {},
      el("td", {}, name),
      el("td", { class: "num" }, counter ? whole.format(counter.count) : "—"),
      el("td", {}, counter && counter.last_used ? when(counter.last_used) : "—"),
      el("td", { class: "num" }, log ? whole.format(log.responses) : "0"));
  });
  $("#skills").replaceChildren(table(
    [["Skill"], ["Times used", "num"], ["Last used"], ["Responses in range", "num"]], rows, "No skill use recorded."));
  const skipped = state.scan.skipped ? ` ${state.scan.skipped} unreadable lines skipped.` : "";
  $("#scan").textContent = `Counted from ${state.scan.files} log files; repeated lines are counted once.${skipped}`;
}

// ---------- history and setup ----------
function renderHistory() {
  const rows = state.history.map((week) => el("tr", {},
    el("td", {}, `${shortDate(new Date(week.start * 1000))} – ${shortDate(new Date(week.end * 1000))}`,
      week.current ? " (this week)" : ""),
    el("td", { class: "num", title: week.read_at ? `Read ${when(week.read_at)}` : "Not recorded" },
      week.pct === null ? "—" : percent(week.pct)),
    el("td", { class: "num" }, week.pct === null || week.current ? "—" : percent(Math.max(0, 100 - week.pct))),
    el("td", { class: "num" }, compact.format(used(week.tokens))),
    el("td", { class: "num" }, compact.format(week.tokens.cache_read)),
    el("td", { class: "num" }, whole.format(week.tokens.responses))));
  $("#weeks").replaceChildren(table(
    [["Week"], ["Used", "num"], ["Unused", "num"], ["Tokens", "num"], ["Cache read", "num"], ["Responses", "num"]],
    rows, "No weeks to show yet."));
  renderRecent();
  const select = $("#report-week");
  const key = state.history.map((week) => week.end).join();
  if (select.dataset.key !== key) {
    select.dataset.key = key;
    select.replaceChildren(...state.history.map((week, index) => el("option", { value: String(index) },
      `${shortDate(new Date(week.start * 1000))} – ${shortDate(new Date(week.end * 1000))}${week.current ? " (this week)" : ""}`)));
  }
}

$("#report").addEventListener("submit", (event) => {
  event.preventDefault();
  showText("/api/report", { week: Number(event.target.elements.week.value) }, event.target, $("#report-out"), "Building…");
});
$("#report-copy").addEventListener("click", (event) => copyText($("#report-out pre").textContent, event.target));

// ---------- history: sessions, recap, handoff ----------
async function copyText(text, node) {
  const label = node.textContent;
  try {
    await navigator.clipboard.writeText(text);
    node.textContent = "Copied";
  } catch {
    node.textContent = "Copy failed";
  }
  setTimeout(() => { node.textContent = label; }, 2000);
}

function renderRecent() {
  const rows = (state.recent || []).map((session) => el("tr", {},
    el("td", {}, session.title),
    el("td", {}, session.project),
    el("td", { class: "nowrap" }, when(session.last_ts)),
    el("td", { class: "num" }, compact.format(session.tokens)),
    el("td", { class: "num" }, button("Copy title", (node) => copyText(session.title, node)),
      state.can_resume && button("Copy resume", (node) => copyText(`claude --resume ${session.session}`, node)))));
  $("#recent").replaceChildren(table(
    [["Session"], ["Project"], ["Last activity"], ["Tokens", "num"], [""]], rows, "No sessions yet."));

  const select = $("#handoff-folder");
  if (!select.options.length) {
    select.replaceChildren(...state.todo_folders.map((f) => el("option", { value: f.id, title: f.path }, f.name)));
  }
}

async function showText(path, body, form, output, busy) {
  const reply = await post(path, body, form.querySelector('[role="status"]'), busy);
  if (!reply) return;
  output.querySelector("pre").textContent = reply.text;
  output.hidden = false;
}

$("#handoff").addEventListener("submit", (event) => {
  event.preventDefault();
  showText("/api/handoff", { folder: event.target.elements.folder.value }, event.target, $("#handoff-out"), "Building…");
});
$("#recap").addEventListener("submit", (event) => {
  event.preventDefault();
  showText("/api/recap", {}, event.target, $("#recap-out"), "Building…");
});
for (const name of ["handoff", "recap"]) {
  $(`#${name}-copy`).addEventListener("click", (event) => copyText($(`#${name}-out pre`).textContent, event.target));
}
$("#ai-copy").addEventListener("click", (event) => copyText(state.handoff_prompt, event.target));

// ---------- library and setup ----------
let library = null;
let libraryAt = 0;
let tagFilter = "";

async function loadLibrary() {
  libraryAt = Date.now();
  try {
    const response = await fetch("/api/library");
    if (!response.ok) throw new Error();
    library = await response.json();
    drawLibrary();
  } catch {
    $("#banner").textContent = "Couldn't read your setup. Restart Ember if you just updated it.";
    $("#banner").hidden = false;
  }
}

function renderLibrary() {
  if (!library || Date.now() - libraryAt > 25000) loadLibrary();
}

const lastUsed = (item) => (item.last_used ? when(item.last_used) : "—");

function inventoryTable(node, headings, items, cells, empty) {
  const rows = items.map((item) => el("tr", {}, ...cells(item)));
  $(node).replaceChildren(table(headings, rows, empty));
}

function toolTable(node, items, empty) {
  inventoryTable(node, [["Name"], ["From"], ["Used", "num"], ["Last used"]], items, (item) => [
    el("td", {}, el("strong", {}, item.name),
      item.description && el("div", { class: "muted clamp", title: item.description }, item.description)),
    el("td", {}, item.source),
    el("td", { class: "num" }, item.uses ? whole.format(item.uses) : el("span", { class: "muted" }, "unused")),
    el("td", { class: "nowrap" }, lastUsed(item)),
  ], empty);
}

function drawLibrary() {
  toolTable("#lib-skills", library.skills, "No skills installed or used.");
  toolTable("#lib-commands", library.commands, "No slash commands installed or used.");
  toolTable("#lib-agents", library.agents, "No subagents installed or used.");
  inventoryTable("#lib-mcp", [["Name"], ["Type"], ["Host or program"], ["From"], ["Calls", "num"]], library.mcp,
    (s) => [el("td", {}, s.name), el("td", {}, s.type), el("td", {}, s.target || "—"), el("td", {}, s.source),
      el("td", { class: "num" }, whole.format(s.uses))], "No MCP servers configured.");
  inventoryTable("#lib-hooks", [["Event"], ["Matcher"], ["Runs"], ["From"]], library.hooks,
    (h) => [el("td", {}, h.event), el("td", {}, h.matcher || "all"),
      el("td", {}, h.program || h.type), el("td", {}, h.source)], "No hooks configured.");
  inventoryTable("#lib-plugins", [["Plugin"], ["Scope"], ["State"], ["Used", "num"], ["Last used"]], library.plugins,
    (p) => [el("td", {}, p.name), el("td", {}, p.source), el("td", {}, p.enabled ? "On" : "Off"),
      el("td", { class: "num" }, whole.format(p.uses)), el("td", {}, lastUsed(p))], "No plugins installed.");
  inventoryTable("#lib-memory", [["File"], ["Project"], ["Lines", "num"], [""]], library.memory, (file) => [
    el("td", { title: file.path }, file.name),
    el("td", {}, file.source),
    el("td", { class: "num" }, file.long ? el("span", { class: "badge warning" }, `⚠ ${file.lines}`) : whole.format(file.lines)),
    el("td", { class: "num" }, button("View", () => viewMemory(file))),
  ], "No CLAUDE.md files found.");
  drawPrompts();
}

async function viewMemory(file) {
  const reply = await post("/api/memory", { id: file.id }, $("#banner"), "Reading…");
  $("#banner").hidden = Boolean(reply);
  if (!reply) return;
  $("#memory-name").textContent = `${file.source} / ${file.name}`;
  $("#memory-text").textContent = reply.text;
  $("#memory-view").hidden = false;
}

function drawPrompts() {
  const tags = [...new Set(library.prompts.flatMap((p) => p.tags))].sort();
  if (!tags.includes(tagFilter)) tagFilter = "";
  $("#prompt-tags").replaceChildren(...tags.map((tag) => {
    const node = button(tag, () => { tagFilter = tagFilter === tag ? "" : tag; drawPrompts(); });
    node.setAttribute("aria-pressed", String(tag === tagFilter));
    return node;
  }));
  const wanted = $("#prompt-search").value.trim().toLowerCase();
  const found = library.prompts.filter((p) => (!tagFilter || p.tags.includes(tagFilter))
    && `${p.title} ${p.body} ${p.tags.join(" ")}`.toLowerCase().includes(wanted));
  $("#prompt-list").replaceChildren(...(found.length ? found.map((p) => el("div", { class: "row" },
    el("div", { class: "grow" }, el("strong", {}, p.title),
      el("div", { class: "muted clamp", title: p.body }, p.body),
      el("div", { class: "tags" }, ...p.tags.map((tag) => el("span", { class: "badge" }, tag)))),
    el("div", { class: "actions" },
      button("Copy", (node) => copyText(p.body, node)),
      button("Edit", () => editPrompt(p)),
      button("Delete", async () => {
        if (!confirm(`Delete "${p.title}"?`)) return;
        if (await post("/api/prompts/delete", { id: p.id }, $("#prompt-status"))) await loadLibrary();
      }))))
    : [el("p", { class: "muted" }, library.prompts.length ? "Nothing matches." : "No saved prompts yet.")]));
}

function editPrompt(prompt) {
  const form = $("#prompt");
  form.elements.id.value = prompt.id;
  form.elements.title.value = prompt.title;
  form.elements.tags.value = prompt.tags.join(", ");
  form.elements.body.value = prompt.body;
  $("#prompt-box summary").textContent = "Edit prompt";
  $("#prompt-box").open = true;
  form.elements.title.focus();
}

function resetPromptForm() {
  const form = $("#prompt");
  form.reset();
  form.elements.id.value = "";
  form.querySelector('[role="status"]').textContent = "";
  $("#prompt-box summary").textContent = "Add a prompt";
  $("#prompt-box").open = false;
}

$("#prompt").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target, body = Object.fromEntries(new FormData(form));
  body.tags = body.tags.split(",").map((tag) => tag.trim()).filter(Boolean);
  if (!body.id) delete body.id;
  if (await post("/api/prompts/save", body, form.querySelector('[role="status"]'))) {
    resetPromptForm();
    await loadLibrary();
  }
});
$("#prompt-cancel").addEventListener("click", resetPromptForm);
$("#prompt-search").addEventListener("input", () => { if (library) drawPrompts(); });

function fillSettings() {
  const form = $("#settings"), settings = state.settings;
  form.elements.notifications.checked = settings.notifications;
  for (const name of ["reminder_hours", "reminder_unused"]) form.elements[name].value = settings[name];
  [0, 1].forEach((i) => {
    form.elements[`context_${i}`].value = settings.context_thresholds[i];
    form.elements[`limit_${i}`].value = settings.limit_thresholds[i];
  });
  for (const [model, size] of Object.entries(settings.context_windows)) {
    if (form.elements[model]) form.elements[model].value = size;
  }
}

// ---------- planner ----------
let boardKey = "";
let todoResults = null;

const SIZE_NAMES = { S: "Small", M: "Medium", L: "Large" };

function button(label, action, kind) {
  const node = el("button", { type: "button", class: kind || "ghost" }, label);
  node.addEventListener("click", () => action(node));
  return node;
}

async function copyPrompt(task, node) {
  try {
    await navigator.clipboard.writeText(task.copy_text);
    node.textContent = "Copied";
  } catch {
    node.textContent = "Copy failed";
  }
  setTimeout(() => { node.textContent = "Copy prompt"; }, 2000);
}

async function change(path, body) {
  const reply = await post(path, body, $("#board-status"));
  if (reply) $("#board-status").textContent = "";
  return reply;
}

const move = (task, status) => change("/api/tasks/update", { id: task.id, status });

function editTask(task) {
  const form = $("#task");
  for (const name of ["id", "title", "project", "due", "size", "priority", "model_hint", "prompt"]) {
    form.elements[name].value = task[name];
  }
  $("#task-box summary").textContent = "Edit task";
  $("#task-box").open = true;
  location.hash = "#planner";
  form.elements.title.focus();
}

function resetTaskForm() {
  const form = $("#task");
  form.reset();
  form.elements.id.value = "";
  form.querySelector('[role="status"]').textContent = "";
  $("#task-box summary").textContent = "Add a task";
  $("#task-box").open = false;
}

function costText(task) {
  if (task.status === "done") {
    return task.cost === null ? "Cost not measured" : `Cost ${task.cost.toFixed(1)}% of the week`;
  }
  const estimate = state.estimates[task.size].weekly;
  return `About ${Number(estimate.value.toFixed(1))}% of the week (${estimate.measured ? `from ${estimate.samples} tasks` : "guess"})`;
}

function taskCard(task) {
  const due = task.due_state === "overdue" ? "critical" : task.due_state === "soon" ? "warning" : "";
  const actions = [button("Copy prompt", (node) => copyPrompt(task, node))];
  if (task.status === "todo") actions.push(button("Start", () => move(task, "doing")));
  if (task.status === "doing") {
    actions.push(button("Done", () => move(task, "done")), button("Back", () => move(task, "todo")));
  }
  if (task.status === "done") actions.push(button("Reopen", () => move(task, "todo")));
  actions.push(button("Edit", () => editTask(task)), button("Delete", () => {
    if (confirm(`Delete "${task.title}"?`)) change("/api/tasks/delete", { id: task.id });
  }));
  return el("article", { class: "task" },
    el("strong", {}, task.title),
    el("div", { class: "tags" },
      task.project && el("span", { class: "badge" }, task.project),
      el("span", { class: "badge" }, SIZE_NAMES[task.size]),
      el("span", { class: "badge" }, `${task.priority} priority`),
      task.model_hint && el("span", { class: "badge" }, task.model_hint),
      task.due && el("span", { class: `badge ${due}` },
        due === "critical" ? `⛔ Overdue ${task.due}` : due ? `⚠ Due ${task.due}` : `Due ${task.due}`)),
    el("p", { class: "muted" }, costText(task)),
    el("div", { class: "actions" }, ...actions));
}

function renderNext(node, full) {
  const suggestion = state.suggestion;
  const byId = (id) => state.tasks.find((task) => task.id === id);
  const parts = [];
  const pick = byId(suggestion.pick);
  if (pick) {
    parts.push(el("p", { class: "pick" }, pick.title, pick.project ? ` — ${pick.project}` : ""));
    parts.push(el("p", { class: "muted" }, suggestion.reason));
    parts.push(el("div", { class: "actions" },
      button("Copy prompt", (target) => copyPrompt(pick, target), "primary"),
      button("Start", () => move(pick, "doing")),
      !full && el("a", { href: "#planner" }, "Open Planner")));
    const others = suggestion.others.map(byId).filter(Boolean).map((task) => task.title);
    if (full && others.length) parts.push(el("p", { class: "muted" }, `After that: ${others.join(", ")}.`));
  } else {
    parts.push(el("p", {}, suggestion.reason));
    if (suggestion.wait_until) parts.push(el("p", { class: "muted" }, `Resets ${when(suggestion.wait_until)}.`));
    if (!full) parts.push(el("a", { href: "#planner" }, "Open Planner"));
  }
  if (suggestion.doing) parts.push(el("p", { class: "muted" }, `In progress: ${suggestion.doing}.`));
  node.replaceChildren(...parts);
}

function renderPlanner() {
  renderNext($("#next"), true);

  // Redraw the board only when it changes, so a refresh doesn't steal focus.
  const key = JSON.stringify([state.tasks, state.estimates]);
  if (key !== boardKey) {
    boardKey = key;
    const rank = { high: 0, medium: 1, low: 2 };
    for (const status of ["todo", "doing", "done"]) {
      let tasks = state.tasks.filter((task) => task.status === status);
      if (status === "done") tasks = tasks.sort((a, b) => b.done_at - a.done_at).slice(0, 10);
      else tasks.sort((a, b) => rank[a.priority] - rank[b.priority] || (a.due || "9999").localeCompare(b.due || "9999"));
      $(`#col-${status}`).replaceChildren(...(tasks.length ? tasks.map(taskCard)
        : [el("p", { class: "muted" }, "Nothing here.")]));
    }
  }

  const names = new Set([...state.usage.all.projects.map((p) => p.name),
    ...state.tasks.map((t) => t.project).filter(Boolean)]);
  $("#project-names").replaceChildren(...[...names].map((name) => el("option", { value: name })));

  if (state.suggestion.mode === "behind" && !$("#spare").dataset.shown) {
    $("#spare").open = true;
    $("#spare").dataset.shown = "yes";
  }
  if (!$("#templates").children.length) {
    $("#templates").replaceChildren(...state.templates.map((template) => el("div", { class: "row" },
      el("span", {}, template.title, " ", el("span", { class: "badge" }, SIZE_NAMES[template.size])),
      button("Add to board", () => change("/api/tasks/add", {
        title: template.title, size: template.size, priority: "low", prompt: template.prompt,
        project: $("#template-project").value,
      })))));
  }

  // Built once, so a refresh never undoes your ticks.
  if (!$("#folders").children.length) {
    $("#folders").replaceChildren(...state.todo_folders.map((folder) => {
      const box = el("input", { type: "checkbox", value: folder.id });
      box.checked = folder.ticked;
      return el("label", { class: "check", title: folder.path }, box, folder.name);
    }));
  }
  renderTodos();
}

function renderTodos() {
  if (!todoResults) return;
  const added = new Set(state.tasks.map((task) => task.todo_ref).filter(Boolean));
  const rows = todoResults.found.map((item) => el("div", { class: "row" },
    el("span", {}, el("strong", {}, item.kind), ` ${item.text}`,
      el("br"), el("span", { class: "muted" }, `${item.project} · ${item.file}:${item.line}`)),
    added.has(item.id) ? el("span", { class: "muted" }, "On the board")
      : button("Add task", () => change("/api/tasks/add", {
        title: item.text, project: item.project, size: "S", todo_ref: item.id,
        prompt: `Resolve the ${item.kind} in ${item.file} near line ${item.line}: ${item.text}`,
      }))));
  if (todoResults.truncated) rows.push(el("p", { class: "muted" }, "Only the first results are shown."));
  $("#found").replaceChildren(...(rows.length ? rows
    : [el("p", { class: "muted" }, "No TODO or FIXME comments found.")]));
}

$("#task").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target;
  const body = Object.fromEntries(new FormData(form));
  const path = body.id ? "/api/tasks/update" : "/api/tasks/add";
  if (!body.id) delete body.id;
  if (await post(path, body, form.querySelector('[role="status"]'))) resetTaskForm();
});
$("#task-cancel").addEventListener("click", resetTaskForm);

$("#todos").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target, status = form.querySelector('[role="status"]');
  const folders = [...form.querySelectorAll("input:checked")].map((box) => box.value);
  const reply = await post("/api/todos/scan", { folders }, status, "Scanning…");
  if (reply) {
    status.textContent = `${reply.found.length} found.`;
    todoResults = reply;
    renderTodos();
  }
});

$("#quit").addEventListener("click", async () => {
  if (!confirm("Stop Ember? Alerts stop until you open it again.")) return;
  try {
    const response = await fetch("/api/quit", { method: "POST", body: "{}",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": token } });
    if (!response.ok) throw new Error((await response.json()).error);
  } catch (problem) {
    $("#quit-status").textContent = problem.message || "Couldn't stop Ember.";
    return;
  }
  stopped = true;
  document.querySelector("main").replaceChildren(el("h1", {}, "Ember has stopped"),
    el("p", {}, "You can close this window. Open Ember again from its shortcut."));
});

// ---------- loading and writing ----------
const pages = { home: renderHome, usage: renderUsage, planner: renderPlanner,
  library: renderLibrary, setup: renderLibrary, history: renderHistory };

function currentPage() {
  const name = location.hash.slice(1);
  return document.querySelector(`[data-page="${CSS.escape(name)}"]`) ? name : "home";
}

function render() {
  const page = currentPage();
  tooltip.hidden = true;
  for (const section of document.querySelectorAll("[data-page]")) section.hidden = section.dataset.page !== page;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === `#${page}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  if (!state) return;
  $("#banner").hidden = !state.error;
  $("#banner").textContent = state.error || "";
  if (!settingsFilled) { fillSettings(); settingsFilled = true; }
  if (pages[page]) pages[page]();
}

async function load() {
  if (stopped) return;
  try {
    const response = await fetch("/api/state");
    if (!response.ok) throw new Error();
    state = await response.json();
    render();
  } catch {
    $("#banner").textContent = "Can't reach Ember. Is it still running?";
    $("#banner").hidden = false;
  }
}

async function post(path, body, status, busy = "Saving…") {
  status.textContent = busy;
  try {
    const response = await fetch(path, { method: "POST", body: JSON.stringify(body),
      headers: { "Content-Type": "application/json", "X-CSRF-Token": token } });
    const reply = await response.json();
    status.textContent = response.ok ? (busy === "Saving…" ? "Saved." : "") : reply.error;
    if (response.ok) {
      if (path === "/api/settings") settingsFilled = false;
      await load();
    }
    return response.ok ? reply : null;
  } catch {
    status.textContent = "Can't reach Ember. Is it still running?";
    return null;
  }
}

$("#manual").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.target, body = {};
  for (const input of form.querySelectorAll("input")) {
    if (!input.value) continue;
    body[input.name] = input.type === "number" ? Number(input.value) : new Date(input.value).getTime() / 1000;
  }
  if (await post("/api/manual-reading", body, form.querySelector('[role="status"]'))) form.reset();
});

$("#settings").addEventListener("submit", (event) => {
  event.preventDefault();
  const form = event.target;
  const number = (name) => Number(form.elements[name].value);
  post("/api/settings", {
    notifications: form.elements.notifications.checked,
    context_thresholds: [number("context_0"), number("context_1")],
    limit_thresholds: [number("limit_0"), number("limit_1")],
    reminder_hours: number("reminder_hours"),
    reminder_unused: number("reminder_unused"),
    context_windows: Object.fromEntries(["claude-opus", "claude-sonnet", "claude-haiku"].map((m) => [m, number(m)])),
  }, form.querySelector('[role="status"]'));
});

for (const button of document.querySelectorAll("[data-range]")) {
  button.addEventListener("click", () => { range = button.dataset.range; render(); });
}

function applyTheme(theme) {
  if (theme) document.documentElement.dataset.theme = theme;
}
$("#theme").addEventListener("click", () => {
  const dark = document.documentElement.dataset.theme
    ? document.documentElement.dataset.theme === "dark"
    : matchMedia("(prefers-color-scheme: dark)").matches;
  const next = dark ? "light" : "dark";
  localStorage.setItem("theme", next);
  applyTheme(next);
});

applyTheme(localStorage.getItem("theme"));
window.addEventListener("hashchange", render);
window.addEventListener("resize", render);
render();
load();
setInterval(load, 30000);
