/*! Maple Tracker — © 2026 Tony WENG. All rights reserved. Unauthorized copying or reuse is prohibited (see LICENSE). */
/* Maple Tracker — static dashboard (GitHub Pages).
 * Reads data/dashboard.json (characters) and data/insights.json (GMS demographics).
 */
(() => {
  "use strict";

  // ------------------------------------------------------------------ state
  const params = new URLSearchParams(location.search);
  // "insights" is the former name of the Demographics tab: old links keep working. Unknown names open Characters.
  const asked = params.get("view") === "insights" ? "demographics" : params.get("view");
  const firstView = [...document.querySelectorAll("[data-view]")].some((b) => b.dataset.view === asked) ? asked : "characters";
  const state = {
    view: firstView,
    active: params.get("c") || null,
    pinned: (() => { try { return localStorage.getItem("mt-pinned") === "1"; } catch (_) { return false; } })(),
    // Compare / Demographics: keep the period or level selector on screen while scrolling
    toolbarPinned: (() => { try { return localStorage.getItem("mt-toolbar-pinned") === "1"; } catch (_) { return false; } })(),
    range: (() => {
      const v = params.has("range") ? Number(params.get("range")) : (() => { try { return Number(localStorage.getItem("mt-range") ?? 7); } catch (_) { return 7; } })();
      return [7, 14, 30, 90, 180, 365, 0].includes(v) ? v : 7;
    })(),
    remount: null,          // re-draws the time-series charts of the current view when the range changes
    threshold: [260, 270, 280, 285, 290, 295, 300].includes(Number(params.get("lv"))) ? Number(params.get("lv")) : 260,
    recapWeek: /^\d{4}-\d{2}-\d{2}$/.test(params.get("w") || "") ? params.get("w") : null,
    recapMonth: /^\d{4}-(0[1-9]|1[0-2])$/.test(params.get("m") || "") ? params.get("m") : null,
    page: { [firstView]: params.get("page") },       // page open inside each tab that has several (?page=…)
    data: null,
    insights: null,
    charts: [],
  };

  // ------------------------------------------------------------------ formatting
  const L = "en-GB";
  const nf = new Intl.NumberFormat(L);
  const nf1 = new Intl.NumberFormat(L, { maximumFractionDigits: 1 });
  const nf2 = new Intl.NumberFormat(L, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const dfLong = new Intl.DateTimeFormat(L, { day: "numeric", month: "long", year: "numeric" });
  const dfShort = new Intl.DateTimeFormat(L, { day: "numeric", month: "short" });
  const dfMonth = new Intl.DateTimeFormat(L, { month: "short", timeZone: "UTC" });

  /** 4.81e12 -> "4.81 T" — MapleStory players read EXP in B / T / Q. */
  function big(n) {
    if (n === null || n === undefined || Number.isNaN(n)) return "—";
    const a = Math.abs(n);
    if (a >= 1e15) return nf2.format(n / 1e15) + " Q";
    if (a >= 1e12) return nf2.format(n / 1e12) + " T";
    if (a >= 1e9) return nf2.format(n / 1e9) + " B";
    if (a >= 1e6) return nf1.format(n / 1e6) + " M";
    return nf.format(Math.round(n));
  }
  /** Axis ticks for big values: unit from the largest tick, decimals from the step (no duplicate labels). */
  function bigAxis(value, _i, ticks) {
    const vals = ticks.map((t) => t.value), top = Math.max(...vals.map(Math.abs));
    const unit = top >= 1e15 ? [1e15, " Q"] : top >= 1e12 ? [1e12, " T"] : top >= 1e9 ? [1e9, " B"] : top >= 1e6 ? [1e6, " M"] : [1, ""];
    const step = vals.length > 1 ? Math.abs(vals[1] - vals[0]) / unit[0] : 1;
    const dec = Math.min(3, Math.max(0, Math.ceil(-Math.log10(step) + 0.001)));
    return new Intl.NumberFormat(L, { minimumFractionDigits: dec, maximumFractionDigits: dec }).format(value / unit[0]) + unit[1];
  }
  const int = (n) => (n === null || n === undefined ? "—" : nf.format(Math.round(n)));
  const pct = (n, d = 1) => {
    if (n === null || n === undefined || !Number.isFinite(n)) return "—";
    if (n > 0 && n < Math.pow(10, -d)) return "< " + Math.pow(10, -d) + "%";
    return new Intl.NumberFormat(L, { maximumFractionDigits: d }).format(n) + "%";
  };
  const plural = (n, word) => `${int(n)} ${word}${n === 1 ? "" : "s"}`;
  const date = (s) => (s ? dfLong.format(new Date(s + "T00:00:00Z")) : "—");
  const dshort = (s) => (s ? dfShort.format(new Date(s + "T00:00:00Z")) : "—");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const ordinal = (n) => { const s = ["th", "st", "nd", "rd"], v = n % 100; return n + (s[(v - 20) % 10] || s[v] || s[0]); };

  function rankDelta(gap) {          // Nexon's gap = new rank - old rank: negative = climbed
    if (gap === null || gap === undefined || gap === 0) return `steady`;
    const up = gap < 0;
    return `<span class="${up ? "up" : "down"}">${up ? "▲" : "▼"} ${int(Math.abs(gap))}</span>`;
  }

  // ------------------------------------------------------------------ chart date range (global)
  const RANGES = [[7, "7D"], [14, "14D"], [30, "30D"], [90, "3M"], [180, "6M"], [365, "1Y"], [0, "All"]];
  const addDays = (s, n) => new Date(Date.parse(s + "T00:00:00Z") + n * 864e5).toISOString().slice(0, 10);
  const spanDays = (a, b) => (a && b ? Math.round((Date.parse(b) - Date.parse(a)) / 864e5) + 1 : 0);
  /** Window of the last `days` days ending on the latest snapshot, never before the first one. */
  function windowOf(first, last, days = state.range) {
    if (!first || !last) return null;
    const from = days ? addDays(last, -(days - 1)) : first;
    return { from: from < first ? first : from, to: last, days };
  }
  const within = (w, d) => !w || (d >= w.from && d <= w.to);
  function rangeLabel(w) {
    return w ? `${dshort(w.from)} – ${dshort(w.to)}` : "";
  }
  /** Segmented control. Options longer than the history show the same thing as "All": dimmed, still clickable. */
  function rangeControl(span) {
    let covered = false;
    return `<div class="seg range" role="group" aria-label="Chart date range">${RANGES.map(([d, l]) => {
      const same = d && span && d >= span && covered;
      if (d && span && d >= span) covered = true;
      const title = d ? `Last ${d} days${same ? ` (only ${plural(span, "day")} of history: same as All)` : ""}` : "Whole history";
      return `<button type="button" data-range="${d}" class="${state.range === d ? "on" : ""}${same ? " same" : ""}"
        aria-pressed="${state.range === d}" title="${title}">${l}</button>`;
    }).join("")}</div>`;
  }
  function setRange(days) {
    if (days === state.range) return;
    state.range = days;
    try { localStorage.setItem("mt-range", String(days)); } catch (_) { /* per-viewer convenience only */ }
    document.querySelectorAll("[data-range]").forEach((b) => {
      const on = Number(b.dataset.range) === days;
      b.classList.toggle("on", on); b.setAttribute("aria-pressed", on);
    });
    if (state.remount) state.remount();
  }
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-range]");
    if (b) setRange(Number(b.dataset.range));
  });
  /** Level axis (level + EXP% / 100): never narrower than 4% of a level, so a slow day does not look like a
   *  cliff. Small ranges get a fixed 0.01 (1% EXP) grid, e.g. 285.71 · 285.72 · … · 285.75; wider ranges keep
   *  Chart.js's automatic ticks. */
  const LEVEL_MIN_SPAN = 0.04;
  function levelAxis(o, ys) {
    const v = ys.filter(Number.isFinite);
    if (!v.length) return o;
    const dMin = Math.min(...v), dMax = Math.max(...v);
    if (dMax - dMin >= LEVEL_MIN_SPAN) return o;
    const r2 = (x) => Math.round(x * 100) / 100;
    let lo = Math.floor(((dMin + dMax) / 2 - LEVEL_MIN_SPAN / 2) * 100 + 1e-9) / 100, hi = r2(lo + LEVEL_MIN_SPAN);
    if (hi < dMax) { hi = Math.ceil(dMax * 100 - 1e-9) / 100; lo = r2(hi - LEVEL_MIN_SPAN); }
    if (lo > dMin) { lo = Math.floor(dMin * 100 + 1e-9) / 100; }
    Object.assign(o.scales.y, { min: lo, max: hi });
    Object.assign(o.scales.y.ticks, { stepSize: 0.01, maxTicksLimit: 8 });
    return o;
  }

  /** Pin a time axis to the window, so every chart of the view shows the same dates. */
  function clampX(o, w) {
    if (w && w.from < w.to) Object.assign(o.scales.x, { min: w.from, max: w.to });
    return o;
  }

  // ------------------------------------------------------------------ count-up animation
  const FMT = { big, int, lvl: (v) => "Lv " + Math.round(v), pct2: (v) => nf2.format(v) + "%", pct0: (v) => Math.round(v) + "%",
    ord: (v) => ordinal(Math.round(v)) };
  const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;
  function countUp(root) {
    root.querySelectorAll("[data-count]").forEach((el) => {
      const to = Number(el.dataset.count), f = FMT[el.dataset.fmt || "int"];
      if (!Number.isFinite(to) || reduced) { el.textContent = f(to); return; }
      const t0 = performance.now(), dur = 900;
      const step = (t) => {
        const k = Math.min(1, (t - t0) / dur), e = 1 - Math.pow(1 - k, 3);
        el.textContent = f(to * e);
        if (k < 1) requestAnimationFrame(step); else el.textContent = f(to);
      };
      requestAnimationFrame(step);
    });
  }
  const counter = (value, fmt = "int") =>
    value === null || value === undefined ? "—" : `<span data-count="${value}" data-fmt="${fmt}">${FMT[fmt](value)}</span>`;

  // ------------------------------------------------------------------ theme & colours
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const SERIES = ["--series-1", "--series-2", "--series-3", "--series-4"];
  const colorOf = (i) => css(SERIES[i % SERIES.length]);
  function rgba(hex, a) {
    const h = hex.replace("#", ""), n = parseInt(h.length === 3 ? h.replace(/./g, "$&$&") : h, 16);
    return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
  }
  function applyTheme(t) {
    document.documentElement.dataset.theme = t;
    try { localStorage.setItem("mt-theme", t); } catch (_) { /* storage blocked */ }
  }
  try { const saved = localStorage.getItem("mt-theme"); if (saved) document.documentElement.dataset.theme = saved; } catch (_) {}
  document.getElementById("theme").addEventListener("click", () => {
    const cur = document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
    applyTheme(cur === "dark" ? "light" : "dark");
    render();
  });

  // ------------------------------------------------------------------ data
  async function getJson(file) {
    const r = await fetch(file, { cache: "no-store" });
    if (!r.ok) throw new Error(`${file}: HTTP ${r.status}`);
    return r.json();
  }
  async function load() {
    const file = "data/dashboard.json";
    const [d, ins] = await Promise.allSettled([getJson(file), getJson("data/insights.json")]);
    state.data = d.status === "fulfilled" ? d.value : { characters: [], error: `Could not read ${file}.` };
    state.insights = ins.status === "fulfilled" ? ins.value : null;
    state.data.characters.forEach((c, i) => (c._i = i));   // colour index: follows the character, not its place
    applyOrder();
    const names = state.data.characters.map((c) => c.name);
    if (!names.includes(state.active)) state.active = names[0] || null;
    const gen = state.data.generated_at ? new Date(state.data.generated_at) : null;
    const region = (state.data.characters[0]?.region || "eu").toUpperCase();
    document.getElementById("updated").textContent = gen
      ? `GMS ${region} · updated ${dfShort.format(gen)}, ${gen.toLocaleTimeString(L, { hour: "2-digit", minute: "2-digit" })}`
      : "No data yet";
    const worst = healthChecks()?.reduce((w, k) => (RANK[k.status] > RANK[w] ? k.status : w), "ok");
    const dot = document.getElementById("health-dot");
    dot.className = "dot " + (worst || "");
    dot.closest("button").title = "Data health: " + ({ ok: "all good", wait: "all good", warn: "something to look at", bad: "a problem" }[worst] || "unknown");
    render();
  }
  function setUrl() {
    const u = new URL(location.href);
    u.searchParams.set("view", state.view);
    state.active ? u.searchParams.set("c", state.active) : u.searchParams.delete("c");
    const pg = PAGES[state.view], cur = pg && pageOf(state.view);
    cur && cur !== pg[0].id ? u.searchParams.set("page", cur) : u.searchParams.delete("page");
    const recap = state.view === "recap" ? pageOf("recap") : null;
    recap === "week" && state.recapWeek ? u.searchParams.set("w", state.recapWeek) : u.searchParams.delete("w");
    recap === "month" && state.recapMonth ? u.searchParams.set("m", state.recapMonth) : u.searchParams.delete("m");
    history.replaceState(null, "", u);
  }
  document.querySelectorAll("[data-view]").forEach((b) => b.addEventListener("click", () => {
    state.view = b.dataset.view; setUrl(); render(); scrollTo({ top: 0, behavior: reduced ? "auto" : "smooth" });
  }));

  // ------------------------------------------------------------------ pages inside a tab
  const PAGES = {
    characters: [
      { id: "overview", label: "Overview" }, { id: "activity", label: "Activity" }, { id: "rankings", label: "Rankings" },
      { id: "rivals", label: "Rivals" }, { id: "goals", label: "Goals" }, { id: "culvert", label: "Culvert" },
    ],
    recap: [{ id: "week", label: "Week" }, { id: "month", label: "Month" }],
    demographics: [
      { id: "overview", label: "Overview" }, { id: "classes", label: "Classes" }, { id: "trends", label: "Trends" },
      { id: "departures", label: "Departures" },
    ],
    analysis: [{ id: "overview", label: "Projects" }, { id: "forecast", label: "Forecast accuracy" },
      { id: "profiles", label: "Player profiles" }],
  };
  /** Page open in a tab (the first one when the URL names none, or an unknown one). */
  const pageOf = (view) => (PAGES[view].find((p) => p.id === state.page[view]) || PAGES[view][0]).id;
  /** The pages menu. Real links: they can be opened in a new tab or copied. */
  function subnav(view, name) {
    const cur = pageOf(view);
    return `<nav class="subnav" aria-label="${name}">${PAGES[view].map((p) => {
      const u = new URL(location.href); u.searchParams.set("view", view); u.searchParams.set("page", p.id);
      return `<a href="${esc(u.search)}" data-page="${p.id}" class="${p.id === cur ? "on" : ""}" ${p.id === cur ? `aria-current="page"` : ""}>${p.label}</a>`;
    }).join("")}</nav>`;
  }
  /** Marks the open page in the menu, and brings it into view when the menu scrolls sideways (phones). */
  function markPage(nav, id) {
    nav.querySelectorAll("[data-page]").forEach((a) => {
      const on = a.dataset.page === id;
      a.classList.toggle("on", on);
      on ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current");
      if (on) nav.scrollLeft = a.offsetLeft - (nav.clientWidth - a.offsetWidth) / 2;
    });
  }
  /** After a page change: if the menu had scrolled away (or is pinned and stuck), the new page starts at its top. */
  function toPageTop(nav) {
    const block = nav.closest(".page-head") || nav, first = block.nextElementSibling;
    const bar = document.querySelector(".mini-roster.show"), pinned = block.classList.contains("pinned");
    const above = document.querySelector(".topbar").offsetHeight + (bar || (pinned && state.view === "characters") ? miniRoster().offsetHeight : 0) + 12;
    // Pinned: the block stays on screen, so aim at the content under it; otherwise at the block itself
    const y = pinned && first ? first.getBoundingClientRect().top - block.offsetHeight : block.getBoundingClientRect().top;
    if (y < above) scrollTo({ top: Math.max(0, scrollY + y - above) });
  }
  document.addEventListener("click", (e) => {
    const a = e.target.closest(".subnav [data-page]");
    if (!a || e.ctrlKey || e.metaKey || e.shiftKey) return;          // new tab / window: a normal link
    e.preventDefault();
    if (a.dataset.page === pageOf(state.view)) return;
    state.page[state.view] = a.dataset.page; setUrl();
    if (state.view === "characters") {                               // the selector and the menu stay as they are
      state.keepSelectors = true;
      try { render(); } finally { state.keepSelectors = false; }
    } else state.showPage?.();                                       // the tab draws its own page
    const nav = document.querySelector(".subnav");
    markPage(nav, a.dataset.page);
    toPageTop(nav);
  });

  // ------------------------------------------------------------------ Chart.js setup
  if (window.Chart) {
    Chart.defaults.font.family = "Manrope, system-ui, sans-serif";
    Chart.defaults.font.size = 12;
    // Vertical marker (benchmark: "you are here")
    Chart.register({
      id: "marker",
      afterDatasetsDraw(chart, _a, opts) {
        if (!opts || opts.x === undefined || opts.x === null) return;
        const { ctx, chartArea: a } = chart, xs = chart.scales.x;
        const px = xs.getPixelForValue(opts.x);
        ctx.save();
        ctx.strokeStyle = css("--maple-2"); ctx.lineWidth = 2; ctx.setLineDash([5, 4]);
        ctx.beginPath(); ctx.moveTo(px, a.top); ctx.lineTo(px, a.bottom); ctx.stroke();
        ctx.setLineDash([]); ctx.fillStyle = css("--text-primary"); ctx.font = "800 11px Manrope, sans-serif";
        ctx.textAlign = px > (a.left + a.right) / 2 ? "right" : "left";
        ctx.fillText(opts.label || "you", px + (ctx.textAlign === "right" ? -6 : 6), a.top + 12);
        ctx.restore();
      },
    });
  }

  function baseOptions({ yReverse = false, yFmt = (v) => v, tip = null, time = true } = {}) {
    const text = css("--text-secondary"), grid = css("--grid");
    return {
      responsive: true, maintainAspectRatio: false,
      animation: reduced ? false : { duration: 900, easing: "easeOutQuart" },
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: css("--surface-solid"), titleColor: css("--text-primary"), bodyColor: css("--text-primary"),
          borderColor: css("--border-strong"), borderWidth: 1, padding: 12, boxPadding: 5, usePointStyle: true, cornerRadius: 12,
          titleFont: { weight: "800" },
          callbacks: {
            title: (items) => (items[0] && time ? date(items[0].raw.x) : items[0]?.label ?? ""),
            label: tip || ((ctx) => ` ${ctx.dataset.label}: ${yFmt(ctx.parsed.y)}`),
          },
        },
      },
      scales: {
        x: time ? {
          type: "time", time: { unit: "day", displayFormats: { day: "d MMM", week: "d MMM", month: "MMM yy" } },
          grid: { display: false }, border: { color: grid }, ticks: { color: text, maxRotation: 0, autoSkipPadding: 18 },
        } : { grid: { display: false }, border: { color: grid }, ticks: { color: text } },
        y: {
          reverse: yReverse, grid: { color: grid }, border: { display: false },
          ticks: { color: text, callback: yFmt === big ? bigAxis : yFmt, maxTicksLimit: 6, ...(yFmt === int ? { precision: 0 } : {}) },
        },
      },
    };
  }

  /** Draw a chart. `timed` charts follow the date range: they are re-drawn by state.remount(). */
  function mount(id, config, { timed = false, empty = "No data yet — it fills in as daily snapshots come in." } = {}) {
    const el = document.getElementById(id);
    if (!el || !window.Chart) return;
    const old = state.charts.findIndex((ch) => ch.canvas === el);
    if (old >= 0) state.charts.splice(old, 1)[0].destroy();
    el.parentElement.querySelector(".empty")?.remove();
    const pts = config.data.datasets.reduce((n, ds) => n + ds.data.filter((p) => (p && typeof p === "object" ? p.y : p) != null).length, 0);
    el.hidden = !pts;
    if (!pts) {
      el.insertAdjacentHTML("afterend", `<p class="empty">${empty}</p>`);
      return;
    }
    if (timed && state.remounting) config.options.animation = reduced ? false : { duration: 350 };   // range switch: no full intro
    state.charts.push(new Chart(el, config));
  }

  const gradientFill = (color) => (ctx) => {
    const { chart } = ctx, a = chart.chartArea;
    if (!a) return "transparent";
    const g = chart.ctx.createLinearGradient(0, a.top, 0, a.bottom);
    g.addColorStop(0, rgba(color, .38)); g.addColorStop(1, rgba(color, 0));
    return g;
  };
  const line = (label, color, points, extra = {}) => ({
    type: "line", order: 0, label, data: points, borderColor: color, backgroundColor: color, borderWidth: 2.5,
    pointRadius: points.length < 40 ? 3.5 : 0, pointHoverRadius: 6, pointBackgroundColor: color,
    pointBorderColor: css("--surface-solid"), pointBorderWidth: 2, cubicInterpolationMode: "monotone", spanGaps: true, ...extra,
  });
  const barStyle = (color) => ({ backgroundColor: color, borderRadius: { topLeft: 5, topRight: 5 }, borderSkipped: "start" });

  function rolling(arr, n) {
    return arr.map((_, i) => {
      const w = arr.slice(Math.max(0, i - n + 1), i + 1).filter((v) => v !== null && v !== undefined);
      return w.length ? w.reduce((a, b) => a + b, 0) / w.length : null;
    });
  }

  const sprite = (c, cls = "sprite", lazy = true) => c.img_url
    ? `<img class="${cls}" src="${esc(c.img_url)}" alt="${esc(c.name)}" loading="${lazy ? "lazy" : "eager"}" referrerpolicy="no-referrer" data-sprite>`
    : `<span class="sprite-ph">${esc(c.name[0])}</span>`;

  // A sprite that fails to load becomes its initial (one listener: inline handlers are blocked by the CSP)
  document.addEventListener("error", (e) => {
    const img = e.target;
    if (img instanceof HTMLImageElement && img.hasAttribute("data-sprite"))
      img.replaceWith(Object.assign(document.createElement("span"), { className: "sprite-ph", textContent: img.alt.charAt(0) }));
  }, true);

  // ------------------------------------------------------------------ render
  function render() {
    // The view is rebuilt from scratch: keep the horizontal scroll of the selectors (mobile)
    // (remembered across views too, so coming back from Compare lands where you left it)
    const keep = state.scrollKeep || (state.scrollKeep = {});
    [".roster", ".mini-roster-inner"].forEach((q) => { const el = document.querySelector(q); if (el) keep[q] = el.scrollLeft; });
    renderView();
    Object.entries(keep).forEach(([q, x]) => { const el = document.querySelector(q); if (el && x) el.scrollLeft = x; });
  }

  function renderView() {
    state.charts.forEach((c) => c.destroy());
    state.charts = [];
    state.remount = null;
    state.showPage = null;
    document.querySelectorAll("[data-view]").forEach((b) => b.classList.toggle("on", b.dataset.view === state.view));
    const tabs = document.querySelector(".nav"), tab = tabs.querySelector(".on");      // narrow phones: the open tab stays visible
    if (tab) tabs.scrollLeft = tab.offsetLeft - tabs.offsetLeft - (tabs.clientWidth - tab.offsetWidth) / 2;
    const view = document.getElementById("view");
    const d = state.data;
    if (!d) return;
    if (state.view !== "characters" && rosterObserver) { rosterObserver.disconnect(); miniRoster().classList.remove("show"); }
    if (state.view === "demographics") renderInsights(view);
    else if (state.view === "analysis" && d.characters.length) renderAnalysis(view);
    else if (d.error || !d.characters.length) {
      view.innerHTML = `<div class="notice">${esc(d.error || "No character in the database yet.")}
        Run the <b>Daily snapshot</b> workflow, then reload.</div>`;
    } else if (state.view === "compare") renderCompare(view);
    else if (state.view === "recap") renderRecap(view);
    else if (state.view === "health") renderHealth(view);
    else renderCharacter(view, d.characters.find((c) => c.name === state.active));
    countUp(view);
    requestAnimationFrame(() => view.querySelectorAll(".xp > i[data-w]").forEach((el) => (el.style.width = el.dataset.w + "%")));
    view.querySelectorAll(".gauge .fill[data-off]").forEach((el) => requestAnimationFrame(() => (el.style.strokeDashoffset = el.dataset.off)));
  }

  // ------------------------------------------------------------------ analysis tab: one page per project
  function renderAnalysis(view) {
    state.showPage = render;
    view.innerHTML = `<div class="page-head view-toolbar ${state.toolbarPinned ? "pinned" : ""}">
      ${subnav("analysis", "Analysis projects")}<div class="chart-toolbar" data-an-tools hidden></div></div><div data-an-body></div>`;
    watchStuck();
    const body = view.querySelector("[data-an-body]");
    ANALYSES[pageOf("analysis")](body, view.querySelector("[data-an-tools]"));
  }

  const ANALYSES = {
    overview(body) {
      const chars = state.data.characters, reg = state.insights?.regions?.[chars[0].region || "eu"], href = (q) => `?view=${q}`;
      const b = chars.map((c) => ({ c, b: c.benchmark })).filter((x) => x.b?.status === "ok").sort((x, y) => y.b.percentile - x.b.percentile)[0];
      const r = chars.flatMap((c) => (c.rivals?.above || []).filter((x) => x.date).map((x) => ({ c, x }))).sort((p, q) => (p.x.date < q.x.date ? -1 : 1))[0];
      const s260 = reg ? reg.jobs.reduce((a, j) => a + (j.ge_260 || 0), 0) : 0, top = reg && [...reg.jobs].sort((x, y) => y.ge_260 - x.ge_260)[0];
      const wk = reg?.churn?.weeks?.at(-1);
      const list = [
        ...PROJECTS.map((p) => ({ ...p, head: p.head() })),
        { t: "Class benchmark", q: "Am I progressing faster than players of my class at the same rank?", how: "EXP per day against the ~100 class neighbours, over the last 7 days", url: "characters&page=rivals",
          head: b ? `<b>${esc(b.c.name)}</b> is faster than <b>${Math.round(b.b.percentile)}%</b> of its class neighbours` : "" },
        { t: "Rivals", q: "Who will I overtake next, and when?", how: "EXP gap and closing speed with the nearest players of the same class and world", url: "characters&page=rivals",
          head: r ? `Next: <b>${esc(r.c.name)}</b> passes ${esc(r.x.name)} around <b>${dshort(r.x.date)}</b>` : "" },
        { t: "Class demographics", q: "Which classes are played at endgame, and how does it change?", how: "Weekly count of every class leaderboard, from Lv 260 to 300", url: "demographics",
          head: top ? `<b>${esc(top.key)}</b> leads with <b>${pct(top.ge_260 / s260 * 100, 1)}</b> of the Lv 260+ characters` : "" },
        { t: "Leaderboard departures", q: "How many characters leave the rankings each week?", how: "Weekly list of every Lv 290+ character compared with the week before, renames set apart", url: "demographics&page=departures",
          head: wk ? `<b>${pct(wk.left / wk.base * 100, 2)}</b> of the Lv 290+ characters left in ${plural(wk.days, "day")}` : "First figures after the second weekly list" },
      ];
      body.innerHTML = `<section class="card reveal"><div class="eyebrow">Analysis</div><h2>Questions asked to the data</h2>
          <p class="hint">Each project starts from one question, uses the data collected here every day, and states its limits.</p></section>
        <div class="grid projects section">${list.map((p, i) => `<a class="card reveal project" style="--i:${i + 1}" href="${href(p.url)}">
          <div class="eyebrow">${p.t}</div><h2>${p.q}</h2><p class="hint">${p.how}</p>
          ${p.head ? `<p class="project-head">${p.head}</p>` : ""}<span class="project-go">Open ›</span></a>`).join("")}</div>`;
    },

    forecast(body, tools) {
      const F = state.insights?.analysis?.forecast, HZ = [1, 3, 7, 14, 30];
      if (!F?.horizons.length) {
        body.innerHTML = `<div class="notice">This project needs at least ${F?.min_past ? F.min_past + 1 : 8} days of class captures: it starts by itself.</div>`; return;
      }
      const at = (h) => F.horizons.find((x) => x.h === h), names = state.data.characters.map((c) => c.name).filter((n) => F.mine[n]);
      state.fcH = at(state.fcH) ? state.fcH : (at(7) || F.horizons.at(-1)).h;
      state.fcC = names.includes(state.fcC) ? state.fcC : names.includes(state.active) ? state.active : names[0];
      tools.hidden = false;
      const e = (v) => (v === null || v === undefined ? "—" : pct(v * 100, 0));
      const RHY = [["daily", "Daily players"], ["regular", "Regular players"], ["occasional", "Occasional players"]];
      const draw = () => {
        const h = state.fcH, H = at(h), cur = F.current, few = H.origins < 7, next = plural(h, "day");
        const rh = Object.fromEntries(H.rhythms.map((r) => [r.id, r]));
        const mine = names.map((n) => ({ n, r: F.mine[n][h] })).filter((x) => x.r), ids = Object.keys(F.methods).sort((a, b) => H.error[a] - H.error[b]);
        const mid = mine.map((x) => x.r.error[cur]).sort((a, b) => a - b), mineTyp = mid.length ? (mid[(mid.length - 1) >> 1] + mid[mid.length >> 1]) / 2 : null;
        tools.innerHTML = `<div><span class="eyebrow">Forecast over</span><span class="range-note">${next} · ${int(H.players)} players · ${plural(H.origins, "past day")} replayed</span></div>
          <div class="toolbar-right"><div class="seg range" role="group" aria-label="Forecast horizon">${HZ.map((x) =>
            `<button data-fch="${x}" class="${x === h ? "on" : ""}" ${at(x) ? "" : `disabled title="Needs ${F.min_past + x + 1} days of captures"`}>${x}D</button>`).join("")}</div>${toolbarPin("page menu and the horizon")}</div>`;
        const best = H.best, verdict = H.error[best] >= .95
          ? `No method does better than always answering “zero” (100%): so short a period cannot be forecast.`
          : few ? "It is too early to rank the methods." : best === cur
          ? `No simpler or smarter rule clearly beats the average of 30 days, the one behind the dashboard's ETAs.`
          : `“${F.methods[best]}” does better here (${e(H.error[best])} against ${e(H.error[cur])}).`;
        body.innerHTML = `
          <section class="card reveal"><div class="eyebrow">Forecast accuracy</div><h2>How far can a level ETA be trusted?</h2>
            <p class="hint">Past days are replayed: at each one, every method forecasts the EXP of the next ${next} from what was known then, and is compared with what really happened.</p>
            <p class="finding">Over ${next}, a typical forecast misses the EXP really earned by <b>${e(H.error[cur])}</b>${rh.daily ? `, but only by <b>${e(rh.daily.error)}</b> for people who play every day` : ""}. ${verdict}</p>
            ${few ? `<p class="hint"><b>Early result:</b> only ${plural(H.origins, "past day")} could be replayed at this horizon so far. It firms up every day.</p>` : ""}
            <div class="tiles">
              ${tile("Typical error", e(H.error[cur]), `average of 30 days, over ${next}`)}
              ${tile("Your characters", e(mineTyp), "same method, middle value", "linear-gradient(90deg,#4ade80,#22d3ee)")}
              ${tile("Close forecasts", e(H.close[cur]), "within 25% of the real EXP", "linear-gradient(90deg,#8b6cff,#22d3ee)")}
              ${tile("ETA range kept", H.range === null ? "—" : e(H.range), H.range === null ? (h < 7 ? "checked from 7 days on" : "needs 18 days of captures") : "real EXP inside the range shown", "linear-gradient(90deg,#fbbf24,#f87171)")}
            </div></section>
          <div class="grid g-2 section">
            <section class="card reveal" style="--i:1"><h2>Which method is the least wrong?</h2><p class="hint">Typical error over ${next} (0% = perfect, lower is better)</p>
              <ul class="bars">${ids.map((m) => `<li class="${m === cur ? "on" : ""}"><span>${F.methods[m]}${m === cur ? ` <small>used by the dashboard</small>` : ""}</span>
                <div><i style="width:${Math.min(100, H.error[m] / Math.max(...Object.values(H.error)) * 100)}%"></i></div><b class="num">${e(H.error[m])}</b></li>`).join("")}</ul>
              <div class="tbl-wrap"><table><thead><tr><th>Method</th><th title="Share of the forecasts within 25% of the real EXP">Close</th><th title="Total forecast against total earned: + means too optimistic">Bias</th></tr></thead>
                <tbody>${ids.map((m) => `<tr><td>${F.methods[m]}</td><td class="num">${e(H.close[m])}</td><td class="num">${H.bias[m] >= 0 ? "+" : "−"}${pct(Math.abs(H.bias[m]) * 100, 0)}</td></tr>`).join("")}</tbody></table></div></section>
            <section class="card reveal" style="--i:2"><h2>Who is predictable?</h2><p class="hint">Typical error of the dashboard's method, by playing rhythm and forecast length</p>
              <div class="legend">${RHY.map(([, l], i) => `<span class="line" style="--c:${RHY_COLOR[3 - i]()}">${l}</span>`).join("")}</div>
              <div class="chart" style="height:400px"><canvas id="fc-rhythm"></canvas></div></section>
          </div>
          <section class="card section reveal" style="--i:3"><div class="card-head"><div><h2>On your characters</h2>
              <p class="hint">EXP of the last ${next}, each day: really earned, and forecast ${next} before</p></div>
              <div class="seg fc-seg" role="group" aria-label="Character">${mine.map((x) => `<button data-fcc="${esc(x.n)}" class="${x.n === state.fcC ? "on" : ""}">${esc(x.n)}</button>`).join("")}</div></div>
            ${mine.length ? `<div class="legend"><span style="--c:${css("--maple-1")}">Really earned</span><span class="line" style="--c:${css("--text-secondary")}">Forecast (average of 30 days)</span></div>
            <div class="chart" style="height:280px"><canvas id="fc-mine"></canvas></div>
            <div class="tbl-wrap"><table><thead><tr><th>Error over ${next}</th>${ids.map((m) => `<th>${F.methods[m]}</th>`).join("")}</tr></thead>
              <tbody>${mine.map((x) => { const lo = Math.min(...ids.map((m) => x.r.error[m])); return `<tr><td>${esc(x.n)}</td>${ids.map((m) =>
                `<td class="num">${x.r.error[m] === lo ? `<b>${e(x.r.error[m])}</b>` : e(x.r.error[m])}</td>`).join("")}</tr>`; }).join("")}</tbody></table></div>`
              : `<p class="empty">Not enough snapshots yet over ${next}.</p>`}</section>
          <section class="card section reveal" style="--i:4"><h2>How to read it</h2><ul class="notes">
            <li><b>Error</b>: for one player, the sum of the misses divided by the EXP really earned. The figure shown is the median player. 100% is what you would get by always answering “zero”.</li>
            <li><b>Players</b>: the ~100 class neighbours of each of your characters who earned EXP during the replayed days. They are close to you in the rankings, not a sample of the whole game.</li>
            <li><b>No peeking</b>: a forecast only uses the days before it, at least ${F.min_past}. Until 30 days are collected, “average of 30 days” means “since the start”.</li>
            <li><b>Overlap</b>: two days replayed in a row share most of their ${next}, so they are not independent proofs.</li></ul></section>`;
        const o1 = baseOptions({ time: false, yFmt: (v) => pct(v, 0) }); o1.scales.y.beginAtZero = true;
        o1.plugins.tooltip.callbacks.title = (it) => `Forecast over ${it[0].label}`;
        mount("fc-rhythm", { type: "line", data: { labels: F.horizons.map((x) => plural(x.h, "day")), datasets: RHY.map(([id, l], i) =>
          line(l, RHY_COLOR[3 - i](), F.horizons.map((x) => { const r = x.rhythms.find((y) => y.id === id); return r ? r.error * 100 : null; }), { cubicInterpolationMode: "default" })) }, options: o1 });
        const M = F.mine[state.fcC]?.[h];
        if (M) mount("fc-mine", { data: { datasets: [
          line("Forecast", css("--text-secondary"), M.days.map((d, i) => ({ x: d, y: M.forecast[cur][i] })), { borderDash: [5, 4] }),
          { type: "bar", order: 1, label: "Really earned", data: M.days.map((d, i) => ({ x: d, y: M.real[i] })), ...barStyle(css("--maple-1")), maxBarThickness: 34 }] },
          options: (() => { const o = baseOptions({ yFmt: big }); o.scales.x.offset = true; o.scales.y.beginAtZero = true; return o; })() });
        watchStuck();
      };
      draw();
      const pick = (ev) => {
        const b = ev.target.closest("[data-fch], [data-fcc]");
        if (!b || b.disabled) return;
        if (b.dataset.fch) state.fcH = Number(b.dataset.fch); else state.fcC = b.dataset.fcc;
        draw();
        body.querySelectorAll(".reveal").forEach((x) => x.classList.remove("reveal"));          // no entrance again
      };
      tools.addEventListener("click", pick); body.addEventListener("click", pick);
    },

    profiles(body) {
      const P = state.insights?.analysis?.profiles;
      if (!P) { body.innerHTML = `<div class="notice">This project needs at least 8 days of class captures: it starts by itself.</div>`; return; }
      const G = P.groups, n = P.players, sh = (v, d = 0) => pct(v * 100, d), active = n - G[0].players, col = (i) => RHY_COLOR[i]();
      const max = Math.max(...G.map((g) => g.players)), steady = G[2].players + G[3].players;
      const rule = ["no EXP at all", "under 30% of the days", "30% to 79% of the days", "80% of the days or more"];
      const stack = (rows) => `<div class="stacks">${rows.map((r) => { const t = r.counts.reduce((a, b) => a + b, 0);
        return `<b>${esc(r.name)}${r.level ? ` <small>Lv ${r.level[0]}–${r.level[1]}</small>` : ""}</b><div class="stack">${r.counts.map((v, i) => v ? `<i style="flex:${v};--c:var(--rhy-${i})" class="r${i}" title="${G[i].label}: ${plural(v, "player")} (${sh(v / t)})">${v / t >= .08 ? sh(v / t) : ""}</i>` : "").join("")}</div>
          <span class="num">${int(t)}</span>`; }).join("")}</div>`;
      const legend = `<div class="legend">${G.map((g, i) => `<span style="--c:${col(i)}">${g.label}</span>`).join("")}</div>`;
      const wk = P.weekday, hi = wk.length ? wk.reduce((a, b) => (b.active > a.active ? b : a)) : null, lo = wk.length ? wk.reduce((a, b) => (b.active < a.active ? b : a)) : null;
      const reps = wk.length ? Math.min(...wk.map((w) => w.days)) : 0;
      body.innerHTML = `
        <section class="card reveal"><div class="eyebrow">Player profiles</div><h2>Who plays how often?</h2>
          <p class="hint">${int(n)} class neighbours of your characters, sorted by their share of days with EXP gained, ${dshort(P.from)} – ${dshort(P.to)} (${plural(P.days, "day")})</p>
          <p class="finding"><b>${sh(G[0].players / n)}</b> of these players earned nothing over the period. The <b>${sh(steady / n)}</b> who play at least 3 days in 10 earn <b>${sh(G[2].exp_share + G[3].exp_share)}</b> of all the EXP.</p>
          <div class="tiles">
            ${tile("Players", int(n), "tracked most of the period")}
            ${tile("Active", sh(active / n), `${int(active)} earned EXP at least once`, "linear-gradient(90deg,#4ade80,#22d3ee)")}
            ${tile("Daily players", sh(G[3].players / n), `${int(G[3].players)} active 8 days in 10 or more`, "linear-gradient(90deg,#8b6cff,#22d3ee)")}
            ${tile("Top 10%", sh(P.top10), "of the EXP earned by 1 player in 10", "linear-gradient(90deg,#fbbf24,#f87171)")}
          </div></section>
        <section class="card section reveal" style="--i:1"><h2>Players per rhythm</h2><p class="hint">A rhythm is the share of days with EXP gained</p>
          <ul class="bars rhythms">${G.map((g, i) => `<li><span><b>${g.label}</b><small>${rule[i]}</small></span>
            <div><i style="width:${g.players / max * 100}%;background:var(--rhy-${i})"></i></div><b class="num">${int(g.players)} <small>${sh(g.players / n)}</small></b></li>`).join("")}</ul>
          <div class="tbl-wrap"><table><thead><tr><th>Rhythm</th><th>Players</th><th>EXP / day</th><th title="Share of a level earned per day, at the player's own level">Level / day</th><th title="Share of the EXP made on the single best day">Best day</th><th>Share of all EXP</th></tr></thead>
            <tbody>${G.map((g) => `<tr><td>${g.label}</td><td class="num">${int(g.players)}</td><td class="num">${g.per_day ? big(g.per_day) : "—"}</td>
              <td class="num">${g.levels_day ? (g.levels_day < 1e-4 ? "< 0.01%" : pct(g.levels_day * 100, 2)) : "—"}</td><td class="num">${g.top === null ? "—" : sh(g.top)}</td><td class="num">${sh(g.exp_share)}</td></tr>`).join("")}</tbody></table></div>
          <p class="hint">EXP / day, level / day and best day: median player of the rhythm.</p></section>
        <div class="grid g-2 section">
          <section class="card reveal" style="--i:2"><h2>Active days</h2><p class="hint">Number of players for each number of active days, over ${plural(P.days, "day")}</p>${legend}
            <div class="chart" style="height:270px"><canvas id="pf-hist"></canvas></div></section>
          <section class="card reveal" style="--i:3"><h2>Day of the week</h2>
            <p class="hint">Share of the active players who earned EXP that day. ${reps < 4 ? `<b>Early result:</b> each day was seen ${reps === 1 ? "once" : `${reps} times`} only.` : ""}</p>
            ${hi ? `<p class="hint">Busiest: <b>${DOW[hi.day === 6 ? 0 : hi.day + 1]}</b> (${sh(hi.active)}), quietest: <b>${DOW[lo.day === 6 ? 0 : lo.day + 1]}</b> (${sh(lo.active)})</p>` : ""}
            <div class="chart" style="height:250px"><canvas id="pf-week"></canvas></div></section>
        </div>
        <div class="grid g-2 section">
          <section class="card reveal" style="--i:4"><h2>By class</h2><p class="hint">Level range of the players captured, and their rhythms</p>${legend}${stack(P.by_job)}</section>
          <section class="card reveal" style="--i:5"><h2>By world</h2><p class="hint">Same players, by world</p>${legend}${stack(P.by_world)}</section>
        </div>
        <section class="card section reveal" style="--i:6"><h2>Your characters</h2><p class="hint">Same period, same rules</p>
          <div class="tbl-wrap"><table><thead><tr><th>Character</th><th>Rhythm</th><th>Active days</th><th>EXP / day</th><th>Best day</th><th>More active than</th><th>Same rhythm in the class</th></tr></thead>
            <tbody>${P.you.map((y) => `<tr><td>${esc(y.name)}</td><td><span class="rhy" style="--c:var(--rhy-${y.rhythm})">${G[y.rhythm].label}</span></td><td class="num">${sh(y.share)}</td><td class="num">${big(y.per_day)}</td>
              <td class="num">${y.top === null ? "—" : sh(y.top)}</td><td class="num">${y.more_active_than === null ? "—" : `${sh(y.more_active_than)} of ${esc(y.job)}s`}</td><td class="num">${int(y.same_rhythm)} of ${int(y.peers)}</td></tr>`).join("")}</tbody></table></div></section>
        <section class="card section reveal" style="--i:7"><h2>How to read it</h2><ul class="notes">
          <li><b>Who is counted</b>: the ~100 players ranked around each of your characters, in their class. It describes your neighbourhood in the rankings, not all of GMS: each class is seen at a different level range.</li>
          <li><b>Active day</b>: EXP went up between two daily captures. Time spent in the game without earning EXP does not count, and part of a day's EXP can show on the next capture.</li>
          <li><b>Fixed limits</b> (0, 30% and 80% of the days) rather than automatic clusters: the groups mean the same thing every day and can be compared over time.</li>
          <li><b>Period</b>: up to ${28} days, sliding. No player other than your characters is named.</li></ul></section>`;
      const zone = (i) => { const s = i / P.days; return s === 0 ? 0 : s < .3 ? 1 : s < .8 ? 2 : 3; };
      const o1 = baseOptions({ time: false, yFmt: int });
      o1.plugins.tooltip.callbacks.title = (it) => plural(Number(it[0].label), "active day");
      mount("pf-hist", { type: "bar", data: { labels: P.histogram.map((_, i) => i), datasets: [{ label: "Players", data: P.histogram, ...barStyle(P.histogram.map((_, i) => col(zone(i)))), maxBarThickness: 34 }] }, options: o1 });
      const o2 = baseOptions({ time: false, yFmt: (v) => pct(v, 0) }); o2.scales.y.beginAtZero = true; o2.scales.y.max = 100;
      mount("pf-week", { type: "bar", data: { labels: wk.map((w) => DOW[w.day === 6 ? 0 : w.day + 1]), datasets: [{ label: "Active players", data: wk.map((w) => w.active * 100), ...barStyle(css("--maple-1")), maxBarThickness: 40 }] }, options: o2 });
    },
  };
  /** Rhythms, from inactive to daily: an ordered scale, so shades of one hue (grey for no activity). */
  const RHY_COLOR = ["--rhy-0", "--rhy-1", "--rhy-2", "--rhy-3"].map((v) => () => css(v));
  /** Projects with a page of their own in this tab. `head`: their main result, in one line. */
  const PROJECTS = [
    { t: "Forecast accuracy", q: "How far can a level ETA be trusted?", how: "Past days replayed with six forecasting methods, on ~400 players and your characters", url: "analysis&page=forecast",
      head: () => { const F = state.insights?.analysis?.forecast, H = F?.horizons.find((x) => x.h === 7) || F?.horizons.at(-1), d = H?.rhythms.find((r) => r.id === "daily");
        return H ? `Over ${plural(H.h, "day")}: typical miss of <b>${pct(H.error[F.current] * 100, 0)}</b>${d ? `, <b>${pct(d.error * 100, 0)}</b> for daily players` : ""}` : "Starts after 8 days of captures"; } },
    { t: "Player profiles", q: "Who plays how often?", how: "~400 players sorted into rhythms by their share of active days, by class and world", url: "analysis&page=profiles",
      head: () => { const P = state.insights?.analysis?.profiles; return P ? P.groups.map((g) => `<b>${int(g.players)}</b> ${g.label.toLowerCase()}`).join(" · ") : "Starts after 8 days of captures"; } },
  ];

  // ------------------------------------------------------------------ data health
  const RANK = { ok: 0, wait: 0, info: 0, warn: 1, bad: 2 };
  /** The server's checks, plus the one only the visitor's clock can tell: is the last snapshot recent? */
  function healthChecks() {
    const H = state.data?.health;
    if (!H) return null;
    // Yesterday's snapshot is normal until the evening run; two days without any is not
    const late = spanDays(H.last, new Date().toISOString().slice(0, 10)) - 1;
    return [{ status: late <= 1 ? "ok" : late === 2 ? "warn" : "bad", title: "Up to date",
      text: `last snapshot: ${date(H.last)}${late > 1 ? ` (${plural(late, "day")} ago)` : ""}` }, ...H.checks];
  }
  const hhmm = (h) => `${String(Math.floor(h) % 24).padStart(2, "0")}:${String(Math.round(h % 1 * 60) % 60).padStart(2, "0")}`;

  function renderHealth(view) {
    const H = state.data.health, checks = healthChecks();
    if (!H) { view.innerHTML = `<div class="notice">The health report appears with the next daily snapshot.</div>`; return; }
    const ICON = { ok: "✓", wait: "…", info: "i", warn: "!", bad: "✕" }, WORD = { ok: "OK", wait: "In progress", info: "Note", warn: "To check", bad: "Problem" };
    const worst = checks.reduce((w, k) => (RANK[k.status] > RANK[w] ? k.status : w), "ok");
    const shown = 60, days = [...new Set(H.coverage.flatMap((c) => c.days.map((x) => x.d)))].sort().slice(-shown);
    // Time of the run that stored the day's values; after midnight UTC it still belongs to the day before
    const seen = H.refresh.map((r) => ({ x: r.d, y: (new Date(r.at) - new Date(r.d + "T00:00:00Z")) / 36e5 }));
    const hours = seen.slice(-14).map((p) => p.y).sort((a, b) => a - b), med = hours[Math.floor(hours.length / 2)];
    const names = state.data.characters.map((c) => c.name), order = (c) => names.indexOf(c.name);
    view.innerHTML = `
      <section class="card section reveal">
        <div class="card-head"><div><div class="eyebrow">Data health</div>
          <h2>${{ ok: "Everything is recorded as expected", warn: "Working, with something to look at", bad: "Something needs fixing" }[worst]}</h2>
          <p class="hint">Checked at each snapshot, from the content of the database</p></div>
          <span class="hs ${worst}">${WORD[worst]}</span></div>
        <ul class="checks">${checks.map((k) => `<li class="${k.status}"><span class="hs-i" aria-hidden="true">${ICON[k.status]}</span>
          <div><b>${esc(k.title)}</b> <small class="sr">${WORD[k.status]}</small><p>${esc(k.text)}</p></div></li>`).join("")}</ul>
      </section>
      <section class="card section reveal" style="--i:1">
        <h2>Snapshot coverage</h2><p class="hint">One square per day, ${days.length === shown ? `last ${shown} days` : `since ${dshort(days[0])}`}</p>
        <div class="cov">${H.coverage.sort((a, b) => order(a) - order(b)).map((c) => { const by = new Map(c.days.map((x) => [x.d, x]));
          const n = c.days.filter((x) => x.s !== "missing").length;
          return `<b>${esc(c.name)}</b><span class="num">${nf1.format(n / c.days.length * 100)}%</span><div class="cov-days">${days.map((d) => { const x = by.get(d);
            return `<i class="${x ? x.s : "none"}" title="${date(d)}: ${!x ? "not tracked yet" : x.s === "ok" ? "complete" : x.s === "missing" ? "no snapshot" : "missing " + esc(x.lost.join(", "))}"></i>`; }).join("")}</div>`; }).join("")}</div>
        <div class="act-legend cov-legend"><i class="ok"></i> complete <i class="partial"></i> a value is missing <i class="missing"></i> no snapshot</div>
      </section>
      <div class="grid g-21 section">
        <section class="card reveal" style="--i:2"><h2>When Nexon's new data arrives</h2>
          <p class="hint">Time (UTC) of the run that stored the day's values${seen.length > 2 ? ` · usually around ${hhmm(med)}` : ""}. The tracker checks every 3 hours.</p>
          <div class="chart" style="height:260px"><canvas id="h-refresh"></canvas></div></section>
        <section class="card reveal" style="--i:3"><h2>Database</h2><p class="hint">SQLite file: ${nf1.format(H.size / 1048576)} MB</p>
          <div class="tbl-wrap"><table><thead><tr><th>Content</th><th>Rows</th><th>Latest</th></tr></thead>
            <tbody>${H.tables.map((t) => `<tr><td>${esc(t.label)}</td><td class="num">${int(t.rows)}</td><td class="num">${t.last ? dshort(t.last) : "—"}</td></tr>`).join("")}</tbody></table></div></section>
      </div>
      <section class="card section reveal" style="--i:4"><h2>Weekly collections</h2>
        <p class="hint">Counted on Thursdays, in several passes when Nexon slows the tracker down</p>
        <div class="tbl-wrap"><table><thead><tr><th>Week of</th><th>Region</th><th>Classes</th><th>Worlds</th><th>Lv 290+ lists</th><th>Names listed</th></tr></thead>
          <tbody>${H.weeks.map((w) => `<tr><td>${date(w.week)}</td><td>${esc(w.region.toUpperCase())}</td>
            <td class="num ${w.classes < w.classes_expected ? "down" : ""}">${w.classes} / ${w.classes_expected}</td><td class="num">${w.worlds}</td>
            <td class="num">${w.lists || "—"}</td><td class="num">${w.lists ? int(w.names) : "—"}</td></tr>`).join("")}</tbody></table></div></section>`;
    const color = css("--maple-1");
    mount("h-refresh", { type: "line", data: { datasets: [line("Stored at", color, seen, { showLine: false, pointRadius: 5 })] },
      options: (() => { const o = baseOptions({ yFmt: hhmm, tip: (ctx) => ` Stored at ${hhmm(ctx.parsed.y)} UTC${ctx.parsed.y >= 24 ? " (next day)" : ""}` });
        o.scales.y.min = 12; o.scales.y.max = 27; o.scales.y.ticks.stepSize = 3; o.scales.y.ticks.maxTicksLimit = 8; return o; })() });
  }

  // ------------------------------------------------------------------ character order (per browser)
  const orderKey = () => "mt-order:real";           // key kept from the demo era: saved orders survive
  function applyOrder() {
    let saved = [];
    try { saved = JSON.parse(localStorage.getItem(orderKey()) || "[]"); } catch (_) { saved = []; }
    const pos = (n) => (saved.includes(n) ? saved.indexOf(n) : Infinity);
    state.data.characters.sort((a, b) => pos(a.name) - pos(b.name) || a._i - b._i);
  }
  function saveOrder(names) {
    try {
      if (names) localStorage.setItem(orderKey(), JSON.stringify(names));
      else localStorage.removeItem(orderKey());
    } catch (_) { /* per-viewer convenience only */ }
  }
  /** Move a character to position `to` (0-based) and redraw: every view follows the selector's order. */
  function moveCharacter(name, to) {
    const arr = state.data.characters, from = arr.findIndex((c) => c.name === name);
    if (from < 0 || to < 0 || to >= arr.length || to === from) return;
    arr.splice(to, 0, arr.splice(from, 1)[0]);
    saveOrder(arr.map((c) => c.name));
    render();
    document.querySelector(`.char-card[data-c="${CSS.escape(name)}"] [data-move="${to > from ? 1 : -1}"]`)?.focus();
  }
  function toggleReorder() {
    state.reordering = !state.reordering;
    render();
    document.querySelector("[data-reorder]")?.focus();
  }
  const arrow = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${d}" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" fill="none"/></svg>`;

  function roster(chars) {
    const R = state.reordering;
    return `<div class="roster-head"><span class="eyebrow">Characters${R ? `<span class="reorder-hint"> · drag or use the arrows</span>` : ""}</span>
      <div class="roster-tools">
        ${R ? `<button class="pin-btn" data-reorder-reset title="Back to the original order">Reset</button>` : ""}
        <button class="pin-btn ${R ? "on" : ""}" data-reorder aria-pressed="${!!R}" title="Change the order of the characters">
          ${arrow("M7 4v16M3 8l4-4 4 4M17 20V4M13 16l4 4 4-4")}<span>${R ? "Done" : "Reorder"}</span></button>
        ${R ? "" : pinButton()}</div></div>
      <section class="roster ${R ? "reordering" : ""}" aria-label="Characters">${chars.map((c, i) => {
      const L = c.latest, p = L.exp_pct ?? 100;
      const inner = `
        ${c.label ? `<span class="tag">${esc(c.label)}</span>` : ""}
        <span class="lv-badge">Lv ${L.level}</span>
        <div class="stage">${sprite(c)}</div>
        <div class="char-info"><b>${esc(c.name)}</b><small>${esc(c.job || "?")} · ${esc(c.world_name || "")}</small>
          <div class="mini-bar"><i style="width:${Math.min(100, p)}%"></i></div></div>`;
      if (R) {
        return `<div class="char-card" style="--c:${colorOf(c._i)}" data-c="${esc(c.name)}" draggable="true">${inner}
          <div class="mv-bar">
            <button class="mv" data-move="-1" ${i === 0 ? "disabled" : ""} aria-label="Move ${esc(c.name)} left">${arrow("M15 5l-7 7 7 7")}</button>
            <span>${i + 1}</span>
            <button class="mv" data-move="1" ${i === chars.length - 1 ? "disabled" : ""} aria-label="Move ${esc(c.name)} right">${arrow("M9 5l7 7-7 7")}</button>
          </div></div>`;
      }
      return `<button class="char-card reveal ${c.name === state.active ? "on" : ""}" style="--c:${colorOf(c._i)};--i:${i}" data-c="${esc(c.name)}"
                aria-pressed="${c.name === state.active}">${inner}
      </button>`;
    }).join("")}
      ${R ? "" : `<a class="char-card add-card reveal" style="--i:${chars.length}" href="${ADD_URL()}" target="_blank" rel="noopener"
         title="Opens the “Add a character” workflow on GitHub: click Run workflow and enter the name">
        <div class="stage"><span class="add-plus"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" fill="none"/></svg></span></div>
        <div class="char-info"><b>Add a character</b><small>Opens the GitHub form</small></div>
      </a>`}</section>`;
  }
  // ------------------------------------------------------------------ Culvert entry (pre-filled GitHub form)
  /** Thursday starting the current GMS week (UTC), as YYYY-MM-DD. */
  function gmsWeek(d = new Date()) {
    const day = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()));
    day.setUTCDate(day.getUTCDate() - ((day.getUTCDay() - 4 + 7) % 7));
    return day.toISOString().slice(0, 10);
  }
  /** Score as typed: "160000", "160,000", "160 000", "160k", "1.2M" (same rules as the workflow). */
  function parseScore(text) {
    let t = String(text || "").trim().toLowerCase().replace(/[,\s\u202f_]/g, "");
    let mult = 1;
    if (/[km]$/.test(t)) { mult = t.endsWith("k") ? 1e3 : 1e6; t = t.slice(0, -1); }
    const raw = Number(t) * mult, v = Math.round(raw);
    return t !== "" && Number.isFinite(raw) && Math.abs(raw - v) < 1e-6 && v >= 0 && v <= 1e7 ? v : null;
  }
  function culvertForm(c) {
    const week = gmsWeek(), cur = (c.weekly || []).find((x) => x.week_start === week && x.culvert !== null);
    return `<form class="cv-form" data-cv-form novalidate>
      <label for="cv-in">This week <small>· from Thu ${dshort(week)}</small></label>
      <div class="cv-row">
        <input id="cv-in" class="gi" inputmode="numeric" autocomplete="off" placeholder="${cur ? int(cur.culvert) : "e.g. 160,000"}"
          aria-describedby="cv-msg">
        <button class="btn primary" type="submit">${cur ? "Update" : "Record"} on GitHub ↗</button>
      </div>
      <p class="cv-msg" id="cv-msg" data-cv-msg>${cur ? `Recorded this week: <b>${int(cur.culvert)}</b>. A new score replaces it.`
        : "Opens a pre-filled GitHub form: click <b>Create</b>, the score shows up here about a minute later."}</p>
    </form>`;
  }
  function bindCulvertForm(c) {
    const form = document.querySelector("[data-cv-form]");
    if (!form) return;
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const input = form.querySelector("input"), msg = form.querySelector("[data-cv-msg]");
      const score = parseScore(input.value);
      if (score === null) {
        input.setAttribute("aria-invalid", "true");
        msg.textContent = "Type a score such as 160000, 160,000 or 160k.";
        input.focus();
        return;
      }
      input.removeAttribute("aria-invalid");
      const week = gmsWeek(), u = new URL(ADD_URL().replace(/\/actions\/workflows\/.*$/, "/issues/new"));
      Object.entries({ template: "culvert.yml", title: `[Culvert] ${c.name} · ${score} · week of ${week}`,
        character: c.name, culvert: String(score), week }).forEach(([k, v]) => u.searchParams.set(k, v));
      window.open(u.toString(), "_blank", "noopener");
      msg.innerHTML = `GitHub form opened for <b>${int(score)}</b>: click <b>Create</b> there to record it.`;
    });
  }

  /** "Add a character" GitHub Actions form of this repository (derived from the Pages address). */
  const IGNORE_URL = () => document.getElementById("repo-link").href.replace(/\/$/, "") + "/edit/main/config/culvertignore.txt";
  function ADD_URL() {
    return document.getElementById("repo-link").href.replace(/\/$/, "") + "/actions/workflows/add-character.yml";
  }

  /** Switch character without rebuilding the selectors. Only the part below them is redrawn: an element
   *  that is recreated, or even detached and re-attached, loses its horizontal scroll on mobile. */
  function selectCharacter(name) {
    if (name === state.active) return;
    state.active = name; setUrl();
    state.keepSelectors = true;
    try { render(); } finally { state.keepSelectors = false; }
    document.querySelectorAll(".char-card[data-c], .mini-chip[data-c]").forEach((b) => {
      const on = b.dataset.c === state.active;
      b.classList.toggle("on", on);
      if (b.classList.contains("char-card")) b.setAttribute("aria-pressed", on);
    });
  }

  function bindRoster(view) {
    view.querySelectorAll("[data-pin]").forEach((b) => b.addEventListener("click", togglePin));
    view.querySelector("[data-reorder]")?.addEventListener("click", toggleReorder);
    view.querySelector("[data-reorder-reset]")?.addEventListener("click", () => {
      saveOrder(null);
      state.data.characters.sort((a, b) => a._i - b._i);
      render();
    });
    if (!state.reordering) {
      view.querySelectorAll(".char-card[data-c]").forEach((t) => t.addEventListener("click", () => selectCharacter(t.dataset.c)));
      return;
    }
    const idx = (name) => state.data.characters.findIndex((c) => c.name === name);
    view.querySelectorAll(".roster [data-move]").forEach((b) => b.addEventListener("click", () => {
      const name = b.closest("[data-c]").dataset.c;
      moveCharacter(name, idx(name) + Number(b.dataset.move));
    }));
    // Drag and drop (mouse): drop on the left half of a card = before it, right half = after it
    let dragged = null;
    view.querySelectorAll(".roster .char-card[data-c]").forEach((card) => {
      card.addEventListener("dragstart", (e) => {
        dragged = card.dataset.c;
        card.classList.add("dragging");
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", dragged);
      });
      card.addEventListener("dragend", () => {
        card.classList.remove("dragging");
        view.querySelectorAll(".drop-before, .drop-after").forEach((el) => el.classList.remove("drop-before", "drop-after"));
      });
      card.addEventListener("dragover", (e) => {
        if (!dragged || dragged === card.dataset.c) return;
        e.preventDefault();
        const r = card.getBoundingClientRect(), after = e.clientX > r.left + r.width / 2;
        card.classList.toggle("drop-after", after);
        card.classList.toggle("drop-before", !after);
      });
      card.addEventListener("dragleave", () => card.classList.remove("drop-before", "drop-after"));
      card.addEventListener("drop", (e) => {
        e.preventDefault();
        if (!dragged || dragged === card.dataset.c) return;
        const r = card.getBoundingClientRect(), after = e.clientX > r.left + r.width / 2;
        const from = idx(dragged);
        let to = idx(card.dataset.c) + (after ? 1 : 0);
        if (from < to) to -= 1;
        moveCharacter(dragged, to);
      });
    });
  }

  function tile(k, v, d, accent) {
    return `<div class="tile" ${accent ? `style="--accent:${accent}"` : ""}><div class="k">${esc(k)}</div><div class="v num">${v}</div><div class="d">${d || "&nbsp;"}</div></div>`;
  }
  function deltaPct(a, b) {
    if (!b) return "";
    const p = (a - b) / b * 100;
    return `<span class="${p >= 0 ? "up" : "down"}">${p >= 0 ? "+" : ""}${nf1.format(p)}%</span>`;
  }

  // ------------------------------------------------------------------ character view
  function renderCharacter(view, c) {
    const chars = state.data.characters, Lt = c.latest, h = c.history, color = colorOf(c._i);
    const pace = c.pace || {}, next = c.eta.next_level;
    const lastWeek = [...(c.weekly || [])].reverse().find((w) => w.culvert !== null);
    const prevWeek = lastWeek ? [...c.weekly].reverse().find((w) => w.week_start < lastWeek.week_start && w.culvert !== null) : null;
    const p = Lt.exp_pct ?? 100, region = esc((c.region || "").toUpperCase());
    const span = spanDays(h[0]?.d, h.at(-1)?.d);

    const keep = state.keepSelectors && view.querySelector(".subnav");
    const chartBar = `
      <div class="chart-toolbar section reveal" style="--i:3">
        <div><span class="eyebrow">Charts</span><span class="range-note" data-range-note></span></div>
        ${rangeControl(span)}
      </div>`;
    const pages = {};
    pages.overview = () => `
      <div class="grid g-hero">
        <section class="card hero reveal" style="--c:${color};--i:1">
          <div class="hero-stage">${sprite(c)}</div>
          <div class="hero-body">
            <div class="eyebrow">${esc(c.label || "Character")}</div>
            <h2>${esc(c.name)}</h2>
            <div class="chips"><span class="chip">${esc(c.job || "?")}</span><span class="chip">${esc(c.world_name || "?")}</span><span class="chip">GMS ${esc((c.region || "").toUpperCase())}</span></div>
            <div class="lvl"><span class="big num">${counter(Lt.level, "lvl")}</span>
              <span class="pct num">${Lt.exp_pct === null ? "MAX" : counter(p, "pct2")}</span></div>
            <div class="xp" role="progressbar" aria-valuenow="${p}" aria-valuemin="0" aria-valuemax="100"><i data-w="${Math.min(100, p)}"></i></div>
            <div class="xp-caption">${Lt.level >= 300 ? "<span>Max level reached</span>"
              : `<span>${big(Lt.exp)} EXP in level</span><span>${big(next.exp_left)} to Lv ${next.target}${next.date ? ` · ETA ${dwhen(next.date)}` : ""}${etaRange(next)}</span>`}</div>
          </div>
        </section>

        <section class="card reveal" style="--i:2">
          <div class="tiles-group"><span class="eyebrow">Progress</span></div>
          <div class="tiles">
            ${tile("EXP / day", counter(pace.reference, "big"), esc(pace.basis || "no history yet"))}
            ${tile("EXP this week", counter(Lt.exp_week, "big"), Lt.rank_week ? `#${int(Lt.rank_week)} weekly ranking` : "Nexon ranking")}
            ${c.culvert_ignored ? tile("Latest day", counter(h.at(-1).gained, "big"), h.length > 1 ? "EXP on " + dshort(h.at(-1).d) : "")
              : tile("Culvert", lastWeek ? counter(lastWeek.culvert) : "—", lastWeek ? `week of ${dshort(lastWeek.week_start)}` + (prevWeek ? ` · ${deltaPct(lastWeek.culvert, prevWeek.culvert)}` : "") : "enter it weekly")}
            ${tile("Legion", Lt.legion_level ? counter(Lt.legion_level) : "—", (Lt.raid_power ? "raid power " + big(Lt.raid_power) : "")
              + (Lt.legion_from ? ` · <span title="Legion is account-wide; Nexon only ranks one character per account">via ${esc(Lt.legion_from)}</span>` : ""))}
          </div>
          <div class="tiles-group"><span class="eyebrow" style="color:var(--cyan)">Rankings</span></div>
          <div class="tiles">
            ${tile("Overall rank", Lt.rank_overall ? "#" + counter(Lt.rank_overall) : "—", rankDelta(Lt.rank_overall_change) + " · GMS " + region, "linear-gradient(90deg,#22d3ee,#4ade80)")}
            ${tile("World rank", Lt.rank_world ? "#" + counter(Lt.rank_world) : "—", rankDelta(Lt.rank_world_change) + " · " + esc(c.world_name || ""), "linear-gradient(90deg,#22d3ee,#4ade80)")}
            ${tile(`Class · GMS ${region}`, Lt.rank_job ? "#" + counter(Lt.rank_job) : "—", rankDelta(Lt.rank_job_change) + " · " + esc(c.job || ""), "linear-gradient(90deg,#22d3ee,#4ade80)")}
            ${tile(`Class · ${c.world_scope || "world"}`, Lt.rank_job_world ? "#" + counter(Lt.rank_job_world) : "—",
                Lt.rank_job_world ? rankDelta(Lt.rank_job_world_change) + " · " + esc(c.job || "") : "from the next snapshot", "linear-gradient(90deg,#22d3ee,#4ade80)")}
          </div>
        </section>
      </div>

      ${h.length < 2 ? `<div class="notice">Only one snapshot so far (${date(Lt.snapshot_date)}). Charts fill in automatically every day;
        until then the pace is estimated from Nexon's weekly ranking.</div>` : ""}

      ${chartBar}
      <div class="grid g-2">
        <section class="card reveal" style="--i:3">
          <h2>Level progression</h2>
          <p class="hint">Level + EXP % (294.55 = Lv 294 at 55%)</p>
          <div class="chart"><canvas id="ch-level"></canvas></div>
        </section>
        <section class="card reveal" style="--i:4">
          <h2>EXP gained per day</h2>
          <div class="legend"><span style="--c:${color}">EXP / day</span><span class="line" style="--c:${css("--maple-2")}">7-day average</span></div>
          <div class="chart"><canvas id="ch-gain"></canvas></div>
        </section>
      </div>`;
    pages.activity = () => `
      ${activityCard(c) || `<div class="notice">The EXP calendar starts with the second daily snapshot.</div>`}
      <div class="grid section">
        <section class="card reveal" style="--i:3">
          <h2>Level-ups</h2>
          <p class="hint">First day each level appears in the snapshots</p>
          ${c.level_ups.length ? `<ul class="timeline">${[...c.level_ups].reverse().map((u, i, arr) => {
            const prev = arr[i + 1];
            const days = prev ? Math.round((new Date(u.date) - new Date(prev.date)) / 864e5) : null;
            return `<li><span><span class="lv">Lv ${u.level}</span>${days !== null ? `<span class="gap">${plural(days, "day")}</span>` : ""}</span><span>${date(u.date)}</span></li>`;
          }).join("")}</ul>` : `<p class="empty">The first level-up will show up here.</p>`}
        </section>
        <section class="card reveal" style="--i:4">
          <div class="row-actions"><div><h2>History</h2><p class="hint" style="margin:0">${plural(h.length, "snapshot")} since ${date(c.first_seen)}</p></div>
            <button class="btn" id="csv">Download CSV</button></div>
          <div class="tbl-wrap tbl-scroll"><table>
            <thead><tr><th>Date</th><th>Level</th><th>EXP %</th><th>EXP gained</th><th>Overall</th><th>World</th><th>Class</th><th>Class · ${esc(c.world_scope || "world")}</th><th>Legion</th><th>Raid power</th></tr></thead>
            <tbody>${[...h].reverse().map((r) => `<tr><td>${date(r.d)}</td><td class="num">${r.lvl}</td><td class="num">${r.pct === null ? "—" : nf2.format(r.pct)}</td>
              <td class="num">${big(r.gained)}</td><td class="num">${int(r.r_overall)}</td><td class="num">${int(r.r_world)}</td>
              <td class="num">${int(r.r_job)}</td><td class="num">${int(r.r_job_world)}</td><td class="num">${int(r.legion)}</td><td class="num">${big(r.raid)}</td></tr>`).join("")}</tbody>
          </table></div>
        </section>
      </div>`;
    pages.rivals = () => `
      ${benchmarkCard(c)}
      ${rivalsCard(c) || `<div class="notice">Rivals appear with the next daily snapshot.</div>`}`;
    pages.rankings = () => `
      ${chartBar}
      <section class="card reveal" style="--i:4">
        <h2>Rankings</h2>
        <p class="hint">Higher is better (separate scales: each leaderboard has its own population) · with the 2 characters ranked just above and below you</p>
        <div class="grid g-2 rankings">
          ${RANKINGS(c).map((r) => rankingBlock(c, r)).join("")}
        </div>
      </section>`;
    pages.goals = () => `
      ${forecastCard(c)}
      ${goalsCard(c)}`;
    pages.culvert = () => `
      <section class="card section reveal" style="--i:1">
        <h2>Culvert score</h2>
        <p class="hint">Weekly (weeks start on Thursday, the GMS reset), entered by hand</p>
        ${c.culvert_ignored ? `<p class="empty">${esc(c.name)} is left out of the Culvert views.
            <a href="${IGNORE_URL()}" target="_blank" rel="noopener">Edit the ignore list</a> to bring it back (its scores are kept).</p>`
          : `${culvertForm(c)}
        <div class="chart" style="height:320px"><canvas id="ch-culvert"></canvas></div>`}
      </section>`;
    const body = pages[pageOf("characters")]();
    if (keep) {      // new character or page: the selector and the menu stay, everything below is replaced
      [...view.children].forEach((el) => { if (!el.matches(".roster-head, .roster, .page-head")) el.remove(); });
      view.insertAdjacentHTML("beforeend", body);
    } else {
      view.innerHTML = roster(chars) + `<div class="page-head">${subnav("characters", "Character pages")}</div>` + body;
      bindRoster(view);
      markPage(view.querySelector(".subnav"), pageOf("characters"));
    }
    miniRoster().classList.toggle("no-range", !view.querySelector("[data-range]"));   // pages without daily charts
    document.getElementById("csv")?.addEventListener("click", () => downloadCsv(c));
    state.remount = () => { state.remounting = true; mountCharacterCharts(c, color); state.remounting = false; };
    mountCharacterCharts(c, color);
    mountBenchmark(c, color);
    mountForecast(c, color);
    mountActivity(c, color);
    mountRivals(c);
    mountGoals(c);
    bindCulvertForm(c);
    watchRoster(view);
  }

  /** Time-series charts of a character, limited to the selected date range. */
  function mountCharacterCharts(c, color) {
    const all = c.history, w = windowOf(all[0]?.d, all.at(-1)?.d), h = all.filter((r) => within(w, r.d));
    const note = w ? `${rangeLabel(w)} · ${plural(h.length, "snapshot")}` : "";
    document.querySelectorAll("[data-range-note]").forEach((el) => (el.textContent = note));
    const emptyRange = "No snapshot in this date range.";
    const pts = (key) => h.map((r) => ({ x: r.d, y: r[key] })).filter((q) => q.y !== null && q.y !== undefined);

    mount("ch-level", { type: "line", data: { datasets: [line("Level", color, pts("lvl_dec"), { fill: "start", backgroundColor: gradientFill(color) })] },
      options: levelAxis(clampX(baseOptions({ yFmt: (v) => nf2.format(v), tip: (ctx) => {
        const r = h.find((x) => x.d === ctx.raw.x);
        return ` Lv ${r.lvl} · ${r.pct === null ? "MAX" : nf2.format(r.pct) + "%"}`;
      } }), w), h.map((r) => r.lvl_dec)) }, { timed: true, empty: emptyRange });

    // 7-day average computed on the whole history, so it is right from the first day of the window
    const roll = rolling(all.map((r) => r.per_day), 7), avg = new Map(all.map((r, i) => [r.d, roll[i]]));
    mount("ch-gain", { type: "bar", data: { datasets: [
      { type: "bar", order: 1, label: "EXP / day", data: h.map((r) => ({ x: r.d, y: r.per_day })), ...barStyle(rgba(color, .85)),
        maxBarThickness: 18, categoryPercentage: .85, barPercentage: .9 },
      line("7-day average", css("--maple-2"), h.map((r) => ({ x: r.d, y: avg.get(r.d) })), { pointRadius: 0 }),
    ] }, options: (() => { const o = clampX(baseOptions({ yFmt: big }), w); o.scales.x.offset = true; return o; })() },
    { timed: true, empty: emptyRange });

    RANKINGS(c).forEach(({ key: k, id }) =>
      mount(id, { type: "line", data: { datasets: [line("Rank", color, pts(k), { fill: "end", backgroundColor: gradientFill(color) })] },
        options: (() => {
          const o = clampX(baseOptions({ yReverse: true, yFmt: (v) => "#" + int(v) }), w);
          Object.assign(o.scales.y.ticks, { maxTicksLimit: 4, precision: 0 });
          return o;
        })() }, { timed: true, empty: emptyRange }));

    // One bar a week: every week entered (a year at most), whatever the range of the daily charts
    const wk = (c.weekly || []).filter((x) => x.culvert !== null).slice(-52);
    mount("ch-culvert", { type: "bar", data: { datasets: [{
      label: "Culvert", data: wk.map((x) => ({ x: x.week_start, y: x.culvert })),
      ...barStyle(color), maxBarThickness: 28 }] },
      options: (() => {
        const o = baseOptions({ yFmt: int, tip: (ctx) => ` Culvert: ${int(ctx.parsed.y)}` });
        Object.assign(o.scales.x.time, { unit: "week", isoWeekday: 4 }); /* weeks start on Thursday (GMS reset) */ o.scales.x.offset = true;
        o.plugins.tooltip.callbacks.title = (it) => "Week of " + date(it[0].raw.x);
        return o;
      })() }, { empty: "No Culvert score yet — enter it weekly." });
  }

  // ------------------------------------------------------------------ rivals (class leaderboard)
  const RIVAL_COLORS = ["#8b6cff", "#22d3ee", "#f59e0b", "#f472b6", "#4ade80"];
  const signedBig = (v) => (v > 0 ? "+" : v < 0 ? "−" : "") + big(Math.abs(v));
  function rivalVerdict(r, side) {
    if (r.closing === null || r.closing === undefined) return `<span class="rv muted">new in the window</span>`;
    const soon = r.days !== null && r.days < 1 ? "any day now" : r.date ? `≈ ${dwhen(r.date)} <small>(${plural(Math.round(r.days), "day")})</small>` : "in over 10 years";
    if (r.closing > 0) return side === "above"
      ? `<span class="rv good" title="You gain ${big(r.closing)} EXP/day on them">you pass them ${soon}</span>`
      : `<span class="rv bad" title="They gain ${big(r.closing)} EXP/day on you">they pass you ${soon}</span>`;
    if (Math.abs(r.closing) < 1e9) return `<span class="rv muted">same pace</span>`;
    return side === "above"
      ? `<span class="rv bad" title="They gain ${big(-r.closing)} EXP/day on you">pulling away · ${big(-r.closing)}/day</span>`
      : `<span class="rv good" title="You gain ${big(-r.closing)} EXP/day on them">falling behind · ${big(-r.closing)}/day</span>`;
  }
  function rivalsCard(c) {
    const R = c.rivals;
    if (!R || !(R.above.length || R.below.length)) return "";
    let k = 0;
    const rows = (list, side) => list.map((r) => `<li style="--c:${RIVAL_COLORS[k++ % RIVAL_COLORS.length]}">
        <span class="rv-rank num">#${int(r.rank)}</span>
        <span class="rv-who"><b>${esc(r.name)}</b><small>Lv ${r.level}${r.pct === null ? "" : ` · ${nf1.format(r.pct)}%`} · ${r.per_day === null ? "—" : big(r.per_day)}/day</small></span>
        <span class="rv-gap num">${signedBig(r.gap)}</span>
        ${rivalVerdict(r, side)}</li>`).join("");
    return `<section class="card section reveal rivals" style="--i:6">
      <div class="card-head"><div><div class="eyebrow">Rivals</div><h2>Next targets in the ${R.world ? esc(R.world) + " " : ""}${esc(c.job)} ranking</h2>
        <p class="hint">${R.world ? `${esc(R.world)} players only` : `Class ranking GMS ${esc((c.region || "").toUpperCase())}`}${R.your_rank ? ` · you are #${int(R.your_rank)}` : ""} ·
          paces over ${R.days} day${R.days > 1 ? "s" : ""} (${dshort(R.start)} – ${dshort(R.date)}) · you: ${R.your_pace === null ? "—" : big(R.your_pace) + " EXP/day"}</p></div></div>
      <div class="grid g-2 rivals-grid">
        <div>
          ${R.above.length ? `<div class="rv-head"><span>To catch</span><span>EXP ahead</span></div><ol class="rv-list">${rows([...R.above], "above")}</ol>` : ""}
          ${R.below.length ? `<div class="rv-head"><span>Catching up on you</span><span>EXP behind</span></div><ol class="rv-list">${rows(R.below, "below")}</ol>` : ""}
        </div>
        <div><div class="rv-head"><span>EXP gap over the last 2 weeks</span><span title="Above the line: ahead of you">0 = you</span></div>
          <div class="chart" style="height:260px"><canvas id="ch-rivals"></canvas></div></div>
      </div>
    </section>`;
  }
  function mountRivals(c) {
    const R = c.rivals;
    if (!R || !document.getElementById("ch-rivals")) return;
    const all = [...R.above, ...R.below];
    const ds = all.map((r, i) => line(r.name, RIVAL_COLORS[i % RIVAL_COLORS.length], r.trail.map((t) => ({ x: t.d, y: t.gap })),
      { borderWidth: 2, pointRadius: r.trail.length < 20 ? 2.5 : 0 }));
    const xs = all.flatMap((r) => r.trail.map((t) => t.d)).sort();
    if (xs.length) ds.push(line("You", css("--text-muted"), [{ x: xs[0], y: 0 }, { x: xs.at(-1), y: 0 }], { borderWidth: 1.5, borderDash: [5, 4], pointRadius: 0 }));
    const o = baseOptions({ yFmt: signedBig, tip: (ctx) => ctx.dataset.label === "You" ? null
      : ` ${ctx.dataset.label}: ${signedBig(ctx.parsed.y)} ${ctx.parsed.y >= 0 ? "ahead" : "behind"}` });
    o.scales.y.ticks.callback = (v) => signedBig(v);
    o.plugins.tooltip.filter = (it) => it.dataset.label !== "You";
    mount("ch-rivals", { type: "line", data: { datasets: ds }, options: o });
  }

  // ------------------------------------------------------------------ activity calendar (GitHub-style)
  const WEEKS_MAX = 53, WEEKS_MIN = 26;      // up to a year, at least half of one; latest week on the right
  const DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  /** EXP per calendar day. A gap of several days between snapshots is shared out evenly (flagged `est`). */
  function dailyGains(c) {
    const out = new Map(), h = c.history;
    for (let i = 1; i < h.length; i++) {
      const gap = spanDays(h[i - 1].d, h[i].d) - 1, g = h[i].gained;
      if (gap < 1 || g === null || g === undefined) continue;
      for (let k = 0; k < gap; k++) out.set(addDays(h[i].d, -k), { exp: g / gap, est: gap > 1 });
    }
    return out;
  }
  /** Longest run of consecutive active days (with its last day), and the run still going on the last tracked day. */
  function streaks(days, gains) {
    let best = 0, bestEnd = null, run = 0;
    days.forEach((d) => {
      run = (gains.get(d)?.exp || 0) > 0 ? run + 1 : 0;
      if (run > best) { best = run; bestEnd = d; }
    });
    return { best, bestEnd, current: run };
  }

  function activityCard(c) {
    if (c.history.length < 2) return "";
    return `<section class="card section reveal activity" style="--i:5">
      <div class="card-head"><div><div class="eyebrow">Activity</div><h2>EXP calendar</h2>
        <p class="hint">EXP gained between two daily snapshots · one column per GMS week (Thursday to Wednesday) · colours scale on your own days</p></div></div>
      <div class="tiles act-tiles" data-act-tiles></div>
      <div class="act-wrap"><div class="act" data-act></div></div>
      <div class="act-foot"><span class="act-legend">Less <i class="l0"></i><i class="l1"></i><i class="l2"></i><i class="l3"></i><i class="l4"></i> More</span>
        <span class="act-legend"><i class="l3 lvup"></i> level-up · <i class="none"></i> not tracked</span></div>
      <div class="act-tip" role="tooltip" hidden></div>
    </section>`;
  }

  function mountActivity(c, color) {
    const card = document.querySelector(".activity");
    if (!card) return;
    const gains = dailyGains(c), first = addDays(c.history[0].d, 1), last = c.history.at(-1).d;
    const tracked = [];
    for (let d = first; d <= last; d = addDays(d, 1)) tracked.push(d);
    const pos = tracked.map((d) => gains.get(d)?.exp || 0).filter((v) => v > 0).sort((a, b) => a - b);
    const q = (p) => pos[Math.min(pos.length - 1, Math.floor(p * pos.length))];
    const cuts = pos.length ? [q(.25), q(.5), q(.75)] : [];
    const level = (v) => (v <= 0 ? 0 : 1 + cuts.filter((x) => v > x).length);
    const ups = new Map(c.level_ups.map((u) => [u.date, u.level]));

    // Columns: GMS weeks (Thursday start), the latest one on the right
    const lastWeek = gmsWeek(new Date(last + "T12:00:00Z"));
    const grid = card.querySelector("[data-act]"), wrap = card.querySelector(".act-wrap"), cs = getComputedStyle(grid);
    // As many weeks as fit (phones: no sideways scrolling), up to a year, at least half of one on wide screens
    const fit = Math.max(8, Math.floor((wrap.clientWidth - 36) / (parseFloat(cs.getPropertyValue("--cell")) + parseFloat(cs.columnGap))));
    const WEEKS_SHOWN = Math.min(fit, Math.max(WEEKS_MIN, Math.min(WEEKS_MAX, Math.ceil(spanDays(gmsWeek(new Date(first + "T12:00:00Z")), lastWeek) / 7) + 4)));
    const firstWeek = addDays(lastWeek, -7 * (WEEKS_SHOWN - 1));
    // A month is named on its first column, unless the next month starts right after (the names would overlap)
    const monthAt = (w) => addDays(firstWeek, 7 * w).slice(0, 7);
    let cols = "", months = "", prevMonth = "";
    for (let w = 0; w < WEEKS_SHOWN; w++) {
      const ws = addDays(firstWeek, 7 * w), m = ws.slice(0, 7);
      months += `<span style="grid-column:${w + 2}">${m !== prevMonth && w < WEEKS_SHOWN - 1 && monthAt(w + 1) === m ? dfMonth.format(new Date(ws + "T00:00:00Z")) : ""}</span>`;
      prevMonth = m;
      for (let k = 0; k < 7; k++) {
        const d = addDays(ws, k), g = gains.get(d), on = d >= first && d <= last;
        const lv = on ? level(g?.exp || 0) : -1, up = ups.get(d);
        cols += `<i class="${lv < 0 ? "none" : "l" + lv}${up ? " lvup" : ""}" style="grid-column:${w + 2};grid-row:${k + 2}" data-d="${d}"${on ? ` tabindex="-1"` : ""}></i>`;
      }
    }
    const rows = [0, 2, 4, 6].map((k) => `<b style="grid-row:${k + 2}">${DOW[(4 + k) % 7]}</b>`).join("");
    card.style.setProperty("--c", color);
    grid.style.gridTemplateColumns = `auto repeat(${WEEKS_SHOWN}, var(--cell))`;
    grid.innerHTML = `<div class="act-months" style="grid-column:1 / -1;grid-template-columns:inherit">${months}</div>${rows}${cols}`;
    wrap.scrollLeft = wrap.scrollWidth;          // in case it still overflows: show the latest weeks

    const active = tracked.filter((d) => (gains.get(d)?.exp || 0) > 0).length, st = streaks(tracked, gains);
    const best = tracked.reduce((b, d) => ((gains.get(d)?.exp || 0) > (gains.get(b)?.exp || 0) ? d : b), tracked[0]);
    card.querySelector("[data-act-tiles]").innerHTML = [
      tile("Active days", `${int(active)}<small> / ${int(tracked.length)}</small>`, pct(tracked.length ? active / tracked.length * 100 : 0, 0) + " of tracked days"),
      tile("Current streak", plural(st.current, "day"), st.current ? "active every day until " + dshort(last) : "no EXP on the last day", "linear-gradient(90deg,#4ade80,#22d3ee)"),
      tile("Longest streak", plural(st.best, "day"), st.best ? rangeText(addDays(st.bestEnd, 1 - st.best), st.bestEnd) : "no active day yet", "linear-gradient(90deg,#4ade80,#22d3ee)"),
      tile("Best day", best && gains.get(best)?.exp ? big(gains.get(best).exp) : "—", best ? `${DOW[new Date(best + "T00:00:00Z").getUTCDay()]} ${dshort(best)}` : "", "linear-gradient(90deg,#8b6cff,#22d3ee)"),
    ].join("");

    const tip = card.querySelector(".act-tip");
    const show = (cell) => {
      const d = cell.dataset.d, g = gains.get(d), on = d >= first && d <= last;
      const up = ups.get(d);
      tip.innerHTML = `<b>${DOW[new Date(d + "T00:00:00Z").getUTCDay()]} ${date(d)}</b><br>${!on ? "Not tracked"
        : g?.exp ? `${big(g.exp)} EXP${g.est ? " <span class=\"muted\">(average over a missed day)</span>" : ""}` : "No EXP"}${up ? `<br>Reached Lv ${up}` : ""}`;
      tip.hidden = false;
      const r = cell.getBoundingClientRect(), cr = card.getBoundingClientRect();
      tip.style.left = Math.max(8, Math.min(cr.width - tip.offsetWidth - 8, r.left - cr.left + r.width / 2 - tip.offsetWidth / 2)) + "px";
      tip.style.top = (r.top - cr.top - tip.offsetHeight - 8) + "px";
    };
    grid.addEventListener("mouseover", (e) => { const cell = e.target.closest("i[data-d]"); if (cell) show(cell); });
    grid.addEventListener("mouseleave", () => (tip.hidden = true));
    grid.addEventListener("click", (e) => { const cell = e.target.closest("i[data-d]"); if (cell) show(cell); });   // touch
  }

  // ------------------------------------------------------------------ level forecast (projection with a range)
  /** Lifetime EXP -> decimal level (294.55 = Lv 294 at 55 %), from the EXP table shipped in the JSON. */
  function levelAt(total) {
    const cum = state.data.exp_to_reach;
    let lo = 1, hi = 300;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; if (cum[m] <= total) lo = m; else hi = m - 1; }
    if (lo >= 300) return 300;
    return lo + (total - cum[lo]) / (cum[lo + 1] - cum[lo]);
  }
  /** Date (ISO) the character reaches `need` more EXP at `rate` EXP/day; null = never or beyond 30 years. */
  function reachDate(c, need, rate) {
    if (!(rate > 0)) return null;
    const d = need / rate;
    return d < 365 * 30 ? addDays(c.latest.snapshot_date, Math.round(d)) : null;
  }
  /** "9 Jan", or "9 Jan 2028" when the date is not in the current year. */
  const dwhen = (s) => (s ? dshort(s) + (s.slice(0, 4) !== String(new Date().getUTCFullYear()) ? " " + s.slice(0, 4) : "") : "—");
  /** "6–9 Jan", "30 Dec – 4 Jan", "6 Jan – later" (no date at the slowest pace). */
  function rangeText(a, b) {
    if (!a && !b) return "—";
    if (a && b && a === b) return dwhen(a);
    if (a && b && a.slice(0, 7) === b.slice(0, 7)) return `${Number(a.slice(8))}–${dwhen(b)}`;
    return `${a ? dwhen(a) : "?"} – ${b ? dwhen(b) : "later"}`;
  }
  /** " (16 Dec – 22 Dec)" after an ETA, when the fastest and slowest paces give different dates. */
  function etaRange(m) {
    if (!m || m.reached || !m.date || !(m.date_fast || m.date_slow) || (m.date_fast === m.date && m.date_slow === m.date)) return "";
    return ` <span class="eta-range" title="At your fastest / slowest 7-day pace">(${rangeText(m.date_fast, m.date_slow)})</span>`;
  }

  function forecastCard(c) {
    const ms = (c.eta.milestones || []).filter((m) => !m.reached);
    if (!ms.length || !state.data.exp_to_reach) return "";
    const pick = (state.forecast || {})[c.name];
    const T = ms.some((m) => m.target === pick) ? pick : ms[0].target;
    return `<section class="card section reveal forecast" style="--i:9">
      <div class="card-head"><div><div class="eyebrow">Projection</div><h2>Level forecast</h2>
        <p class="hint">${c.pace.fast ? `Band: ${esc(c.pace.range_basis)}. Expected: ${esc(c.pace.basis)}.`
          : "The band appears once there are a few days of history."}</p></div>
        <div class="seg fc-seg" role="group" aria-label="Target level">${ms.map((m) =>
          `<button data-fc="${m.target}" class="${m.target === T ? "on" : ""}" aria-pressed="${m.target === T}">Lv ${m.target}</button>`).join("")}</div></div>
      <div class="tiles fc-tiles" data-fc-tiles></div>
      <div class="chart" style="height:300px"><canvas id="ch-forecast"></canvas></div>
    </section>`;
  }

  function mountForecast(c, color) {
    const card = document.querySelector(".forecast");
    if (!card) return;
    const Lt = c.latest, cum = state.data.exp_to_reach, h = c.history;
    const now = (cum[Lt.level] ?? 0) + (Lt.exp || 0), t0 = Lt.snapshot_date;
    const { reference: mid, fast, slow } = c.pace;

    function draw(T) {
      const need = Math.max(0, cum[T] - now);
      const dates = { fast: reachDate(c, need, fast), mid: reachDate(c, need, mid), slow: reachDate(c, need, slow) };
      card.querySelector("[data-fc-tiles]").innerHTML = [
        tile("Earliest", dwhen(dates.fast), fast ? `fastest pace · ${big(fast)}/day` : "not enough history", "linear-gradient(90deg,#4ade80,#22d3ee)"),
        tile("Expected", dwhen(dates.mid), mid ? `${big(mid)}/day` : "no pace yet"),
        tile("Latest", dates.slow ? dwhen(dates.slow) : (slow === 0 ? "never" : "—"),
          slow ? `slowest pace · ${big(slow)}/day` : slow === 0 ? "slowest week: no EXP" : "not enough history", "linear-gradient(90deg,#fbbf24,#f87171)"),
        tile("EXP left", big(need), `to Lv ${T}`, "linear-gradient(90deg,#8b6cff,#22d3ee)"),
      ].join("");
      // x axis: the last 30 days of history, then up to the latest arrival (capped at 3x the expected one)
      const midDays = mid > 0 ? need / mid : 90;
      const endDays = Math.min(Math.max(...[fast, mid, slow].filter((r) => r > 0).map((r) => need / r), 7), midDays * 3, 365 * 30);
      const xEnd = addDays(t0, Math.ceil(endDays)), xStart = h.length ? [addDays(t0, -30), h[0].d].sort()[1] : t0;
      const path = (rate) => {
        if (!(rate > 0)) return [{ x: t0, y: levelAt(now) }, { x: xEnd, y: levelAt(now) }];
        const days = Math.ceil(Math.min(need / rate, endDays)), n = Math.min(60, days);
        const ks = [...new Set(Array.from({ length: n + 1 }, (_, i) => Math.round(days * i / n)))];
        const pts = ks.map((k) => ({ x: addDays(t0, k), y: Math.min(T, levelAt(now + rate * k)) }));
        if (pts.at(-1).x < xEnd) pts.push({ x: xEnd, y: pts.at(-1).y });   // reached: stays at the target
        return pts;
      };
      const past = h.filter((r) => r.d >= xStart).map((r) => ({ x: r.d, y: r.lvl_dec }));
      const band = rgba(color, .16), muted = css("--text-muted");
      const datasets = [
        line("History", color, past, { pointRadius: past.length < 40 ? 2.5 : 0 }),
        line("Fastest pace", rgba(color, .55), path(fast), { borderWidth: 1.5, pointRadius: 0, borderDash: [2, 3], cubicInterpolationMode: "default" }),
        line("Slowest pace", rgba(color, .55), path(slow), { borderWidth: 1.5, pointRadius: 0, borderDash: [2, 3], fill: "-1", backgroundColor: band, cubicInterpolationMode: "default" }),
        line("Expected", color, path(mid), { borderWidth: 2.5, pointRadius: 0, borderDash: [7, 5], cubicInterpolationMode: "default" }),
        line(`Lv ${T}`, muted, [{ x: xStart, y: T }, { x: xEnd, y: T }], { borderWidth: 1, pointRadius: 0, borderDash: [3, 4] }),
      ];
      if (!(fast > 0)) datasets.splice(1, 2);
      const o = baseOptions({ yFmt: (v) => nf2.format(v), tip: (ctx) => ctx.dataset.label.startsWith("Lv ") ? null
        : ` ${ctx.dataset.label}: Lv ${Math.floor(ctx.parsed.y)} · ${nf2.format((ctx.parsed.y % 1) * 100)}%` });
      o.interaction = { mode: "nearest", intersect: false, axis: "x" };
      o.plugins.tooltip.filter = (it) => !it.dataset.label.startsWith("Lv ");
      Object.assign(o.scales.x, { min: xStart, max: xEnd });
      if (endDays > 120) o.scales.x.time.unit = "month";
      const lo = Math.min(...past.map((p) => p.y), levelAt(now));
      Object.assign(o.scales.y, { min: Math.floor(lo * 10) / 10, max: T + Math.max(0.05, (T - lo) * 0.04) });
      mount("ch-forecast", { type: "line", data: { datasets }, options: o });
    }
    card.querySelector(".fc-seg").addEventListener("click", (e) => {
      const b = e.target.closest("[data-fc]");
      if (!b) return;
      (state.forecast ||= {})[c.name] = Number(b.dataset.fc);
      card.querySelectorAll("[data-fc]").forEach((x) => { const on = x === b; x.classList.toggle("on", on); x.setAttribute("aria-pressed", on); });
      draw(Number(b.dataset.fc));
    });
    draw(Number(card.querySelector("[data-fc].on").dataset.fc));
  }

  // ------------------------------------------------------------------ editable goals
  /** "4.5T", "4,5 t", "800B", "1.2e12", "4 500 000 000 000" -> number (EXP). */
  function parseExp(text) {
    let s = String(text).trim().toLowerCase().replace(/[\s_']/g, "");
    if (/^\d{1,3}(,\d{3})+$/.test(s)) s = s.replace(/,/g, "");
    s = s.replace(",", ".");
    const m = s.match(/^(\d+(?:\.\d+)?(?:e\d+)?)([kmbtq]?)$/);
    if (!m) return null;
    const v = parseFloat(m[1]) * ({ "": 1, k: 1e3, m: 1e6, b: 1e9, t: 1e12, q: 1e15 })[m[2]];
    return Number.isFinite(v) && v > 0 ? v : null;
  }
  const goalsKey = (c) => `mt-goals:real:${c.name}`;  // key kept from the demo era: saved goals survive
  function loadGoals(c) {
    try {
      const saved = JSON.parse(localStorage.getItem(goalsKey(c)));
      if (Array.isArray(saved) && saved.length) return saved;
    } catch (_) { /* storage blocked or corrupt */ }
    return c.eta.milestones.filter((m) => !m.reached).map((m) => ({ lv: m.target, daily: null }));
  }
  function saveGoals(c, rows) {
    try { localStorage.setItem(goalsKey(c), JSON.stringify(rows)); } catch (_) { /* per-viewer convenience only */ }
  }

  function goalsCard(c) {
    return `<section class="card section reveal" style="--i:9">
      <div class="card-head"><div><h2>Goals & projections</h2>
        <p class="hint">Every cell is editable: change the goal, the daily EXP, the time or the date — the others follow.
          Daily EXP defaults to your pace (${esc(c.pace.basis || "—")}) and accepts <code>4.5T</code>, <code>800B</code>…</p></div>
        <div class="goal-actions"><button class="btn" id="goal-add">+ Add projection</button><button class="btn" id="goal-reset">Reset</button></div></div>
      <div class="tbl-wrap"><table class="goals">
        <thead><tr><th>Goal</th><th>EXP left</th><th>Daily EXP</th><th>Time (days)</th><th>Estimated date</th>
          <th title="${esc(c.pace.range_basis || "")}">Range</th><th></th></tr></thead>
        <tbody id="goals-body"></tbody>
      </table></div>
    </section>`;
  }

  function mountGoals(c) {
    const body = document.getElementById("goals-body");
    if (!body) return;
    const Lt = c.latest, cum = state.data.exp_to_reach, pace = c.pace.reference;
    if (!cum) {      // data exported by an older version: editing needs the EXP table, shipped from the next snapshot
      body.innerHTML = `<tr><td colspan="7" class="empty">Editable projections appear after the next daily snapshot.</td></tr>`;
      return;
    }
    const base = new Date(Lt.snapshot_date + "T00:00:00Z");
    const current = (cum[Lt.level] ?? 0) + (Lt.exp || 0);
    const left = (lv) => Math.max(0, (cum[lv] ?? 0) - current);
    const iso = (d) => d.toISOString().slice(0, 10);
    let rows = loadGoals(c);

    function draw() {
      body.innerHTML = rows.map((g, i) => {
        const need = left(g.lv), rate = g.daily ?? pace, reached = g.lv <= Lt.level || need === 0;
        const d = !reached && rate > 0 ? need / rate : null;
        const when = d !== null && d < 365 * 200 ? iso(new Date(base.getTime() + Math.round(d) * 864e5)) : "";
        const ratio = g.daily && pace ? g.daily / pace : null;
        return `<tr data-i="${i}">
          <td><span class="lv-prefix">Lv</span><input class="gi gi-lv num" type="number" min="${Lt.level + 1}" max="300" value="${g.lv}" aria-label="Goal level"></td>
          <td class="num">${reached ? "reached" : big(need)}</td>
          <td><input class="gi gi-daily num" type="text" inputmode="decimal" value="${rate ? big(rate).replace(/\s/g, "") : ""}" placeholder="e.g. 4.5T" aria-label="Daily EXP" ${reached ? "disabled" : ""}>
            ${g.daily === null ? `<span class="pill-auto" title="Your current pace">auto</span>`
              : `<button class="pill-auto custom" data-auto title="Back to your pace">×${nf1.format(ratio)} ↺</button>`}</td>
          <td><input class="gi gi-days num" type="number" min="1" step="1" value="${d === null ? "" : Math.max(1, Math.round(d))}" aria-label="Days" ${reached ? "disabled" : ""}></td>
          <td><input class="gi gi-date" type="date" min="${iso(new Date(base.getTime() + 864e5))}" value="${when}" aria-label="Estimated date" ${reached ? "disabled" : ""}></td>
          <td class="goal-range">${reached ? "" : g.daily !== null ? `<span class="muted" title="Custom daily EXP: no range">—</span>`
            : rangeText(reachDate(c, need, c.pace.fast), reachDate(c, need, c.pace.slow))}</td>
          <td><button class="icon-x" data-del title="Remove" aria-label="Remove projection">×</button></td>
        </tr>`;
      }).join("") || `<tr><td colspan="7" class="empty">No projection — add one.</td></tr>`;
    }
    function commit() { saveGoals(c, rows); draw(); }

    body.addEventListener("change", (e) => {
      const tr = e.target.closest("tr[data-i]");
      if (!tr) return;
      const g = rows[+tr.dataset.i], need = left(g.lv);
      if (e.target.classList.contains("gi-lv")) {
        g.lv = Math.min(300, Math.max(Lt.level + 1, Math.round(+e.target.value) || g.lv));
      } else if (e.target.classList.contains("gi-daily")) {
        const v = parseExp(e.target.value);
        if (v) g.daily = Math.abs(v - (pace || 0)) / (pace || 1) < 1e-9 ? null : v;
      } else if (e.target.classList.contains("gi-days")) {
        const dd = +e.target.value;
        if (dd > 0 && need > 0) g.daily = need / dd;
      } else if (e.target.classList.contains("gi-date") && e.target.value) {
        const dd = (new Date(e.target.value + "T00:00:00Z") - base) / 864e5;
        if (dd > 0 && need > 0) g.daily = need / dd;
      }
      commit();
    });
    body.addEventListener("click", (e) => {
      const tr = e.target.closest("tr[data-i]");
      if (!tr) return;
      if (e.target.closest("[data-del]")) rows.splice(+tr.dataset.i, 1);
      else if (e.target.closest("[data-auto]")) rows[+tr.dataset.i].daily = null;
      else return;
      commit();
    });
    document.getElementById("goal-add").addEventListener("click", () => {
      const last = rows.length ? rows[rows.length - 1].lv : Lt.level;
      rows.push({ lv: Math.min(300, last + 1), daily: null });
      commit();
    });
    document.getElementById("goal-reset").addEventListener("click", () => {
      try { localStorage.removeItem(goalsKey(c)); } catch (_) {}
      rows = loadGoals(c);
      draw();
    });
    draw();
  }

  // ------------------------------------------------------------------ pinned selector (mini bar)
  let rosterObserver = null;
  const pinIcon = `<svg viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M10.6 1.2l4.2 4.2-1.4 1.4-.7-.7-2.5 2.5.3 3.2-1.4 1.4-2.6-2.6-3.3 3.3-1-1 3.3-3.3L2.9 7l1.4-1.4 3.2.3L10 3.4l-.7-.7z"/></svg>`;
  /** Pin for a view's selector bar (Compare: period, Demographics: level threshold): the bar sticks under the header. */
  function toolbarPin(what) {
    return `<button class="pin-btn" data-toolbar-pin aria-pressed="${state.toolbarPinned}" title="Keep the ${what} selector on screen while scrolling">
      ${pinIcon}<span>${state.toolbarPinned ? "Pinned" : "Pin"}</span></button>`;
  }
  document.addEventListener("click", (e) => {
    if (!e.target.closest("[data-toolbar-pin]")) return;
    state.toolbarPinned = !state.toolbarPinned;
    try { localStorage.setItem("mt-toolbar-pinned", state.toolbarPinned ? "1" : "0"); } catch (_) {}
    document.querySelectorAll("[data-toolbar-pin]").forEach((b) => {
      b.setAttribute("aria-pressed", state.toolbarPinned);
      b.querySelector("span").textContent = state.toolbarPinned ? "Pinned" : "Pin";
    });
    document.querySelectorAll(".view-toolbar").forEach((t) => t.classList.toggle("pinned", state.toolbarPinned));
    watchStuck();
  });

  function pinButton() {
    return `<button class="pin-btn" data-pin aria-pressed="${state.pinned}" title="Keep the characters and the page menu on screen while scrolling">
      ${pinIcon}<span>${state.pinned ? "Pinned" : "Pin"}</span></button>`;
  }
  function miniRoster() {
    let el = document.getElementById("mini-roster");
    if (!el) {
      el = Object.assign(document.createElement("div"), { id: "mini-roster", className: "mini-roster" });
      el.setAttribute("aria-label", "Characters (pinned)");
      document.body.appendChild(el);
      el.addEventListener("click", (e) => {
        const chip = e.target.closest("[data-c]");
        if (chip) selectCharacter(chip.dataset.c);
        if (e.target.closest("[data-pin]")) togglePin();
      });
    }
    return el;
  }
  function togglePin() {
    state.pinned = !state.pinned;
    try { localStorage.setItem("mt-pinned", state.pinned ? "1" : "0"); } catch (_) {}
    document.querySelectorAll("[data-pin]").forEach((b) => {
      b.setAttribute("aria-pressed", state.pinned);
      b.querySelector("span").textContent = state.pinned ? "Pinned" : "Pin";
    });
    if (!state.pinned) miniRoster().classList.remove("show");
    else watchRoster(document.getElementById("view"));
    pinMenu();
  }
  /** Characters: the page menu is pinned along with the characters, right under their bar. */
  function pinMenu() {
    document.documentElement.style.setProperty("--mini-h", miniRoster().offsetHeight + "px");
    document.querySelector("#view > .page-head")?.classList.toggle("pinned", state.pinned && state.view === "characters");
    watchStuck();
  }
  /** A pinned bar gets its background only once it is stuck (same look as an unpinned one until then). */
  let stuckObserver = null;
  function watchStuck() {
    stuckObserver?.disconnect();
    document.querySelectorAll("#view .stuck").forEach((el) => el.classList.remove("stuck"));
    const bar = document.querySelector("#view > .page-head.pinned");
    if (!bar) return;
    const top = Math.round(parseFloat(getComputedStyle(bar).top)) || 0;
    stuckObserver = new IntersectionObserver(([e]) => bar.classList.toggle("stuck", e.intersectionRatio < 1 && e.boundingClientRect.top <= top + 1),
      { threshold: [1], rootMargin: `-${top + 1}px 0px 0px 0px` });
    stuckObserver.observe(bar);
  }
  function watchRoster(view) {
    const bar = miniRoster(), target = view.querySelector(".roster");
    // Character switch from a selector: the selector and the pinned bar stay as they are (and scrolled)
    if (state.keepSelectors && rosterObserver && bar.querySelector(".mini-roster-inner")) return;
    if (rosterObserver) rosterObserver.disconnect();
    bar.classList.remove("show");
    if (!target || state.view !== "characters") return;
    bar.innerHTML = `<div class="mini-roster-inner">${state.data.characters.map((c) => `
      <button class="mini-chip ${c.name === state.active ? "on" : ""}" style="--c:${colorOf(c._i)}" data-c="${esc(c.name)}">
        <span class="face">${sprite(c, "sprite", false)}</span>${esc(c.name)} <small>Lv ${c.latest.level}</small></button>`).join("")}
      <a class="mini-chip add-chip" href="${ADD_URL()}" target="_blank" rel="noopener" aria-label="Add a character" title="Add a character">
        <span class="face"><span class="add-plus"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14M5 12h14" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" fill="none"/></svg></span></span></a>
      ${(() => { const h = state.data.characters.find((c) => c.name === state.active)?.history || [];
                 return rangeControl(spanDays(h[0]?.d, h.at(-1)?.d)); })()}
      ${pinButton()}</div>`;
    // The bar takes over as soon as the selector reaches it, which is also when the page menu sticks under it
    const topH = document.querySelector(".topbar").offsetHeight + bar.offsetHeight;
    rosterObserver = new IntersectionObserver(([e]) => {
      bar.classList.toggle("show", state.pinned && !e.isIntersecting && e.boundingClientRect.top < topH);
    }, { rootMargin: `-${topH}px 0px 0px 0px` });
    rosterObserver.observe(target);
    pinMenu();
  }

  // ------------------------------------------------------------------ rankings with neighbours
  const RANKINGS = (c) => {
    const reg = "GMS " + (c.region || "").toUpperCase();
    return [
      { board: "overall", key: "r_overall", id: "ch-r1", title: "Overall", scope: reg, rank: "rank_overall", change: "rank_overall_change" },
      { board: "world", key: "r_world", id: "ch-r2", title: "World", scope: c.world_name || "", rank: "rank_world", change: "rank_world_change" },
      { board: "job", key: "r_job", id: "ch-r3", title: c.job || "Class", scope: reg, rank: "rank_job", change: "rank_job_change" },
      { board: "job_world", key: "r_job_world", id: "ch-r4", title: c.job || "Class", scope: c.world_scope || "world", rank: "rank_job_world", change: "rank_job_world_change" },
    ];
  };

  function rankingBlock(c, r) {
    const Lt = c.latest, value = Lt[r.rank], rows = (c.neighbours || {})[r.board] || [];
    const stale = rows.length && rows[0].date !== Lt.snapshot_date ? ` <span class="muted">(${dshort(rows[0].date)})</span>` : "";
    const list = rows.length ? `<ol class="nb-list">${rows.map((n) => `
        <li class="${n.me ? "me" : ""}"><span class="nb-rank num">#${int(n.rank)}</span>
          <span class="nb-name">${esc(n.name)}</span>
          <span class="nb-lvl num">Lv ${n.level}${n.pct === null ? "" : ` · ${nf1.format(n.pct)}%`}</span>
          <span class="nb-gap num">${n.me ? "you" : n.gap === null ? "" : n.gap >= 0
            ? `<span class="down">+${big(n.gap)}</span>` : `<span class="up">−${big(-n.gap)}</span>`}</span></li>`).join("")}</ol>`
      : `<p class="empty" style="padding:14px 0">Neighbours appear with the next daily snapshot.</p>`;
    return `<div class="ranking">
      <div class="mini-title"><span><b class="rk-title">${esc(r.title)}</b> · ${esc(r.scope)}</span>
        <span class="rk-value"><b class="num">${value ? "#" + int(value) : "—"}</b> <small>${value ? rankDelta(Lt[r.change]) : ""}</small></span></div>
      <div class="chart sm"><canvas id="${r.id}"></canvas></div>
      <div class="nb-head"><span>Around you${stale}</span><span>EXP gap</span></div>
      ${list}
    </div>`;
  }

  // ------------------------------------------------------------------ project 1: class benchmark
  function benchmarkCard(c) {
    const b = c.benchmark;
    const head = `<div class="eyebrow">Class benchmark</div><h2>You vs the ~100 ${esc(c.job)}s ranked around you</h2>`;
    if (!b || b.status !== "ok") {
      return `<section class="card section reveal" style="--i:5">${head}
        <p class="hint" style="margin-top:8px">Collecting class peers${b && b.since ? ` since ${date(b.since)}` : ""}: the first comparison appears after two daily captures.</p></section>`;
    }
    const circ = 2 * Math.PI * 80, off = circ * (1 - b.percentile / 100);
    // Your place among you + the peers, by EXP per day (1 = fastest)
    const place = 1 + (b.values || []).filter((v) => v > b.yours).length, field = (b.values || []).length + 1;
    return `<section class="card section reveal" style="--i:5">
      <div class="card-head"><div>${head}<p class="hint">EXP gained per day from ${date(b.start)} to ${date(b.end)} (${b.days} day${b.days > 1 ? "s" : ""}), ${b.n} peers</p></div></div>
      <div class="bench">
        <div class="gauge">
          <svg viewBox="0 0 190 190"><circle class="track" cx="95" cy="95" r="80" fill="none" stroke-width="16"/>
            <circle class="fill" cx="95" cy="95" r="80" fill="none" stroke-width="16" stroke-dasharray="${circ}" stroke-dashoffset="${circ}" data-off="${off}"/></svg>
          <div class="center"><div class="g-text">
            <small class="g-lead">Rank by EXP / day</small>
            <b class="num">#${counter(place)}</b>
            <small class="g-of" title="${int(field)} ${esc(c.job)}s ranked around you">of ${int(field)} ${c.job.length <= 12 ? esc(c.job) + "s" : "players"}</small>
            <small class="g-place">faster than ${pct(b.percentile, 0)}</small></div></div>
        </div>
        <div>
          <div class="bench-tiles">
            ${tile("You", big(b.yours), "EXP / day")}
            ${tile("Peers median", big(b.median), "EXP / day", "linear-gradient(90deg,#8b6cff,#22d3ee)")}
            ${tile("Top 10% from", big(b.p90), "EXP / day", "linear-gradient(90deg,#8b6cff,#22d3ee)")}
            ${tile("Active peers", pct(b.active_share, 0), "gained EXP", "linear-gradient(90deg,#22d3ee,#4ade80)")}
          </div>
          <div class="chart" style="height:190px"><canvas id="ch-bench"></canvas></div>
        </div>
      </div>
    </section>`;
  }

  function mountBenchmark(c, color) {
    const b = c.benchmark;
    if (!b || b.status !== "ok") return;
    const vals = b.values, top = Math.max(b.yours, vals[Math.floor(vals.length * .95)] || 0) * 1.05 || 1;
    const bins = 14, w = top / bins;
    const counts = Array(bins).fill(0);
    vals.forEach((v) => { counts[Math.min(bins - 1, Math.max(0, Math.floor(v / w)))]++; });
    const mine = Math.min(bins - 1, Math.max(0, Math.floor(b.yours / w)));
    const labels = counts.map((_, i) => `${big(i * w)} – ${big((i + 1) * w)}`);
    mount("ch-bench", { type: "bar", data: { labels, datasets: [{
      label: "Peers", data: counts,
      backgroundColor: counts.map((_, i) => (i === mine ? color : rgba(css("--violet") || "#8b6cff", .45))),
      borderRadius: 5, borderSkipped: "start", categoryPercentage: .92, barPercentage: .95 }] },
      options: (() => {
        const o = baseOptions({ time: false, yFmt: int, tip: (ctx) => ` ${plural(ctx.parsed.y, "peer")}${ctx.dataIndex === mine ? " — you are here" : ""}` });
        o.scales.x.ticks.callback = (v, i) => (i % 3 === 0 ? big(i * w) : "");
        o.scales.x.ticks.autoSkip = false;
        o.plugins.tooltip.callbacks.title = (it) => it[0].label + " EXP/day";
        o.plugins.marker = { x: mine, label: "you" };
        return o;
      })() });
  }

  function downloadCsv(c) {
    const cols = ["d", "lvl", "pct", "lvl_dec", "total", "gained", "per_day", "r_overall", "r_world", "r_job", "r_job_world", "legion", "raid", "ach", "fame", "exp_week"];
    const head = ["date", "level", "exp_pct", "decimal_level", "total_exp", "exp_gained", "exp_per_day", "overall_rank", "world_rank", "class_rank", "class_rank_in_world", "legion", "raid_power", "achievement", "fame", "exp_week"];
    const rows = [`# ${state.data.copyright || "© 2026 Tony WENG — Maple Tracker"}`, head.join(","),
      ...c.history.map((r) => cols.map((k) => r[k] ?? "").join(","))];
    const a = Object.assign(document.createElement("a"), {
      href: URL.createObjectURL(new Blob([rows.join("\n")], { type: "text/csv" })), download: `${c.name}_history.csv`,
    });
    a.click();
    URL.revokeObjectURL(a.href);
  }

  // ------------------------------------------------------------------ weekly recap (GMS weeks, Thursday to Wednesday)
  /** One character's week: EXP from the last snapshot before Thursday to the last one up to Wednesday
   *  (or up to `until`, to compare a week in progress with the same days of the previous one). */
  function weekOf(c, ws, until = addDays(ws, 6)) {
    const we = until, h = c.history;
    const before = [...h].reverse().find((r) => r.d < ws), inside = h.filter((r) => r.d >= ws && r.d <= we);
    if (!inside.length) return null;
    const start = before || inside[0], end = inside.at(-1);
    const gains = dailyGains(c), days = Array.from({ length: 7 }, (_, k) => addDays(ws, k));
    const perDay = days.map((d) => (d > end.d || d <= start.d ? null : gains.get(d)?.exp ?? 0));
    const bestI = perDay.reduce((b, v, i) => ((v || 0) > (perDay[b] || 0) ? i : b), 0);
    const culvert = (c.weekly || []).find((w) => w.week_start === ws)?.culvert ?? null;
    const earlier = (c.weekly || []).filter((w) => w.week_start < ws && w.culvert !== null).map((w) => w.culvert);
    const culvertBest = earlier.length >= 3 ? Math.max(...earlier) : -1;     // a "record" needs some history
    return {
      exp: end.total - start.total, partial: !before, from: start, to: end, perDay, days,
      active: perDay.filter((v) => v > 0).length, tracked: perDay.filter((v) => v !== null).length,
      best: perDay[bestI] ? { d: days[bestI], exp: perDay[bestI] } : null,
      rank: end.r_job, rankFrom: start.r_job, ups: c.level_ups.filter((u) => u.date >= ws && u.date <= we),
      culvert, culvertPb: culvert !== null && culvertBest >= 0 && culvert > culvertBest,
    };
  }
  const chgBadge = (now, before) => {
    if (now === null || before === null || before === undefined || !before) return "";
    const d = (now - before) / Math.abs(before) * 100, cls = d > 0.5 ? "up" : d < -0.5 ? "down" : "flat";
    return `<span class="chg ${cls}">${cls === "flat" ? "= " : cls === "up" ? "▲ " : "▼ "}${nf1.format(Math.abs(d))}%</span>`;
  };

  /** Page menu + ‹ period › selector of the Recap tab. `periods`: latest first. */
  function recapHead(title, note, unit, label, periods, idx) {
    return `<div class="page-head view-toolbar ${state.toolbarPinned ? "pinned" : ""}">
      ${subnav("recap", "Recap pages")}
      <div class="chart-toolbar">
        <div><span class="eyebrow">${title}</span><span class="range-note">${note} · ‹ › for past ${unit}s</span></div>
        <div class="toolbar-right">
          <div class="seg week-nav" role="group" aria-label="${unit}">
            <button data-wk="${periods[idx + 1] || ""}" ${periods[idx + 1] ? "" : "disabled"} aria-label="Previous ${unit}">‹</button>
            <span class="wk-label">${label}</span>
            <button data-wk="${periods[idx - 1] || ""}" ${idx > 0 ? "" : "disabled"} aria-label="Next ${unit}">›</button>
          </div>
          ${toolbarPin("page menu and the " + unit)}</div></div></div>`;
  }

  // ------------------------------------------------------------------ monthly recap
  const monthEnd = (m) => { const [y, k] = m.split("-").map(Number); return new Date(Date.UTC(y, k, 0)).toISOString().slice(0, 10); };
  const monthBefore = (m) => addDays(m + "-01", -1).slice(0, 7);
  const monthName = (m) => new Date(m + "-01T00:00:00Z").toLocaleDateString(L, { month: "long", year: "numeric", timeZone: "UTC" });

  /** One character over a calendar month (up to day `until`): EXP from snapshot to snapshot, activity, Culvert weeks. */
  function monthOf(c, m, until = monthEnd(m)) {
    const from = m + "-01", h = c.history;
    const before = [...h].reverse().find((r) => r.d < from), inside = h.filter((r) => r.d >= from && r.d <= until);
    if (!inside.length) return null;
    const start = before || inside[0], end = inside.at(-1), gains = dailyGains(c);
    const days = Array.from({ length: spanDays(from, monthEnd(m)) }, (_, k) => addDays(from, k));
    const perDay = days.map((d) => (d > end.d || d <= start.d ? null : gains.get(d)?.exp ?? 0));
    const known = days.filter((_, i) => perDay[i] !== null);
    const top = known.reduce((b, d) => ((gains.get(d)?.exp || 0) > (b ? b.exp : 0) ? { d, exp: gains.get(d).exp } : b), null);
    // A Culvert week belongs to the month of its Thursday
    const scores = (c.weekly || []).filter((w) => w.culvert !== null && w.week_start.startsWith(m) && w.week_start <= until);
    const past = (c.weekly || []).filter((w) => w.culvert !== null && w.week_start < from).at(-1);
    return {
      exp: end.total - start.total, partial: !before, from: start, to: end, days, perDay,
      active: perDay.filter((v) => v > 0).length, tracked: known.length, top, streak: streaks(known, gains),
      ups: c.level_ups.filter((u) => u.date >= from && u.date <= until), rank: end.r_job, rankFrom: start.r_job,
      scores, culvert: scores.length ? Math.max(...scores.map((w) => w.culvert)) : null,
      culvertFrom: past?.culvert ?? (scores.length > 1 ? scores[0].culvert : null), culvertTo: scores.at(-1)?.culvert ?? null,
    };
  }

  function renderMonth(view, chars, first, last) {
    const months = [];
    for (let m = last.slice(0, 7); m >= first.slice(0, 7); m = monthBefore(m)) months.push(m);
    const m = months.includes(state.recapMonth) ? state.recapMonth : months[0], idx = months.indexOf(m), prev = monthBefore(m);
    const live = m >= new Date().toISOString().slice(0, 7);
    // Same number of days of the month before, and only when they were all tracked
    const before = (c, x) => {
      const n = Number(x.to.d.slice(8)), whole = x.to.d === monthEnd(m), until = whole ? monthEnd(prev) : `${prev}-${String(n).padStart(2, "0")}`;
      if (until > monthEnd(prev)) return null;
      const q = monthOf(c, prev, until);
      return q && !q.partial && q.tracked === spanDays(prev + "-01", until) ? q : null;
    };
    const rows = chars.map((c) => { const x = monthOf(c, m); return { c, x, p: x && before(c, x) }; }).filter((r) => r.x);
    const upTo = rows.length ? rows.map((r) => r.x.to.d).sort().at(-1) : last, dayNo = Number(upTo.slice(8)), len = spanDays(m + "-01", monthEnd(m));
    const versus = dayNo < len ? `vs 1–${dayNo} ${monthName(prev).split(" ")[0]}` : `vs ${monthName(prev).split(" ")[0]}`;
    const sum = (f) => rows.reduce((a, r) => a + f(r), 0);
    const total = sum((r) => r.x.exp), prevTotal = rows.length && rows.every((r) => r.p) ? sum((r) => r.p.exp) : null;
    const ups = rows.flatMap((r) => r.x.ups.map((u) => ({ c: r.c, ...u })));
    const raiders = rows.filter((r) => !r.c.culvert_ignored), weeksIn = new Set(raiders.flatMap((r) => r.x.scores.map((w) => w.week_start)));
    const culvert = raiders.reduce((a, r) => a + r.x.scores.reduce((s, w) => s + w.culvert, 0), 0);
    const active = sum((r) => r.x.active), tracked = sum((r) => r.x.tracked);

    const hl = [];
    ups.forEach((u) => hl.push(["⬆", `<b>${esc(u.c.name)}</b> reached <b>Lv ${u.level}</b> on ${dshort(u.date)}`]));
    const mvp = [...rows].sort((a, b) => b.x.exp - a.x.exp)[0];
    if (mvp && mvp.x.exp > 0 && rows.length > 1) hl.push(["★", `<b>${esc(mvp.c.name)}</b> earned the most EXP: ${big(mvp.x.exp)} (${pct(mvp.x.exp / total * 100, 0)} of the account)`]);
    const top = rows.filter((r) => r.x.top).sort((a, b) => b.x.top.exp - a.x.top.exp)[0];
    if (top) hl.push(["◆", `Best day: <b>${esc(top.c.name)}</b>, ${big(top.x.top.exp)} EXP on ${dshort(top.x.top.d)}`]);
    const run = rows.filter((r) => r.x.streak.best > 2).sort((a, b) => b.x.streak.best - a.x.streak.best)[0];
    if (run) hl.push(["●", `Longest streak: <b>${esc(run.c.name)}</b>, ${plural(run.x.streak.best, "day")} in a row`]);
    const climb = rows.filter((r) => r.x.rank && r.x.rankFrom).map((r) => ({ ...r, d: r.x.rankFrom - r.x.rank })).sort((a, b) => b.d - a.d)[0];
    if (climb && climb.d > 0) hl.push(["▲", `<b>${esc(climb.c.name)}</b> climbed ${plural(climb.d, "place")} in the ${esc(climb.c.job)} ranking (#${int(climb.x.rank)})`]);
    const grew = raiders.filter((r) => r.x.culvertFrom && r.x.culvertTo).map((r) => ({ ...r, g: (r.x.culvertTo / r.x.culvertFrom - 1) * 100 })).sort((a, b) => b.g - a.g)[0];
    if (grew && grew.g >= 1) hl.push(["⚑", `Best Culvert growth: <b>${esc(grew.c.name)}</b>, +${nf1.format(grew.g)}% (${int(grew.x.culvertTo)})`]);
    if (!hl.length) hl.push(["·", "A quiet month: nothing stood out."]);

    view.innerHTML = `
      ${recapHead("Monthly recap", "Calendar month", "month", monthName(m), months, idx)}
      <section class="card section reveal recap-hero">
        <div class="card-head"><div><div class="eyebrow">${monthName(m)}</div>
          <h2>${live ? "This month so far" : "Your month in MapleStory"}</h2>
          <p class="hint">${live ? `Day ${dayNo} of ${len}, snapshots up to ${dshort(upTo)}.` : `1 – ${dayNo} ${monthName(m)}, from snapshot to snapshot.`}
            ${rows.some((r) => r.x.partial) ? ` Tracking started on ${dshort(first)}: the days before are not counted.` : ""}</p></div>
          <span class="status-chip ${live ? "live" : ""}">${live ? "In progress" : "Final"}</span></div>
        <div class="tiles">
          ${tile("EXP gained", big(total), prevTotal !== null ? `${chgBadge(total, prevTotal)} ${versus}` : "all characters")}
          ${tile("Levels gained", int(sum((r) => r.x.to.lvl - r.x.from.lvl)), ups.length ? plural(ups.length, "level-up") : "no level-up", "linear-gradient(90deg,#8b6cff,#22d3ee)")}
          ${tile("Culvert", culvert ? int(culvert) : "—", culvert ? `total of ${plural(weeksIn.size, "week")}` : "no score entered", "linear-gradient(90deg,#fbbf24,#f87171)")}
          ${tile("Active days", tracked ? `${pct(active / tracked * 100, 0)}` : "—", `${int(active)} of ${int(tracked)} character-days`, "linear-gradient(90deg,#4ade80,#22d3ee)")}
        </div>
      </section>
      <div class="grid g-21 section">
        <section class="card reveal" style="--i:1"><h2>EXP per day</h2><p class="hint">Stacked by character</p>
          <div class="chart" style="height:290px"><canvas id="recap-month"></canvas></div></section>
        <section class="card reveal" style="--i:2"><h2>Highlights</h2>
          <ul class="highlights">${hl.map(([i, t]) => `<li><span class="hl-i">${i}</span><span>${t}</span></li>`).join("")}</ul></section>
      </div>
      <div class="grid recap-chars section">${rows.map(({ c, x, p }, i) => {
        const max = Math.max(...x.perDay.map((v) => v || 0));
        return `<section class="card reveal recap-char" style="--c:${colorOf(c._i)};--i:${i + 3}">
          <div class="rc-head">${sprite(c)}<div><b>${esc(c.name)}</b><small>${esc(c.job || "")} · ${esc(c.world_name || "")}</small></div></div>
          <div class="rc-exp"><span class="num">${big(x.exp)}</span> EXP ${p ? `<span title="${versus}">${chgBadge(x.exp, p.exp)}</span>` : ""}</div>
          <div class="rc-lvl">Lv ${x.from.lvl} <small>${x.from.pct === null ? "" : nf1.format(x.from.pct) + "%"}</small> → <b>Lv ${x.to.lvl}</b> <small>${x.to.pct === null ? "" : nf1.format(x.to.pct) + "%"}</small></div>
          <div class="rc-month" aria-label="${x.active} active days of ${x.tracked}">${x.perDay.map((v, k) => `<i class="${v === null ? "none" : v > 0 ? "on" : ""}" ${v > 0 ? `style="--a:${Math.round(30 + 70 * Math.sqrt(v / max))}%"` : ""}
            title="${dshort(x.days[k])}: ${v !== null ? big(v) + " EXP" : x.days[k] > last ? "to come" : "not tracked"}"></i>`).join("")}</div>
          <dl class="rc-stats">
            <div><dt>EXP / day</dt><dd>${x.tracked ? big(x.exp / x.tracked) : "—"}</dd></div>
            <div><dt>Active days</dt><dd>${x.active} / ${x.tracked}</dd></div>
            <div><dt>Longest streak</dt><dd>${plural(x.streak.best, "day")}</dd></div>
            <div><dt>Best day</dt><dd>${x.top ? `${big(x.top.exp)} <small class="muted">${dshort(x.top.d)}</small>` : "—"}</dd></div>
            <div><dt>Class rank</dt><dd>${x.rank ? "#" + int(x.rank) : "—"} ${x.rank && x.rankFrom && x.rank !== x.rankFrom ? `<span class="chg ${x.rank < x.rankFrom ? "up" : "down"}">${x.rank < x.rankFrom ? "▲" : "▼"} ${int(Math.abs(x.rankFrom - x.rank))}</span>` : ""}</dd></div>
            ${c.culvert_ignored ? "" : `<div><dt>Culvert best</dt><dd>${x.culvert === null ? `<span class="muted">not entered</span>` : `${int(x.culvert)} ${x.culvertFrom ? chgBadge(x.culvertTo, x.culvertFrom) : ""}`}</dd></div>`}
          </dl>
        </section>`; }).join("")}</div>`;
    view.querySelectorAll("[data-wk]").forEach((b) => b.addEventListener("click", () => {
      if (!b.dataset.wk) return;
      state.recapMonth = b.dataset.wk === months[0] ? null : b.dataset.wk; setUrl(); render();
    }));
    watchStuck();
    const days = rows[0]?.x.days || [];
    mount("recap-month", { type: "bar", data: { labels: days.map((d) => Number(d.slice(8))), datasets: rows.map(({ c, x }) => ({
      label: c.name, data: x.perDay, ...barStyle(colorOf(c._i)), borderRadius: 3, borderSkipped: false, stack: "exp", maxBarThickness: 24 })) },
      options: (() => {
        const o = baseOptions({ time: false, yFmt: big });
        o.scales.x.stacked = o.scales.y.stacked = true;
        o.plugins.legend = { display: rows.length > 1, position: "bottom", labels: { color: css("--text-secondary"), usePointStyle: true, boxWidth: 8 } };
        o.plugins.tooltip.callbacks.title = (it) => date(days[it[0].dataIndex]);
        o.plugins.tooltip.callbacks.footer = (it) => `Total: ${big(it.reduce((a, y) => a + (y.parsed.y || 0), 0))}`;
        return o;
      })() }, { empty: "No snapshot in this month." });
  }

  function renderRecap(view) {
    const chars = state.data.characters;
    const last = chars.map((c) => c.history.at(-1)?.d).filter(Boolean).sort().at(-1);
    const first = chars.map((c) => c.history[0]?.d).filter(Boolean).sort()[0];
    if (!last) { view.innerHTML = `<div class="notice">No snapshot yet.</div>`; return; }
    state.showPage = render;
    if (pageOf("recap") === "month") { renderMonth(view, chars, first, last); return; }
    const current = gmsWeek(new Date(last + "T12:00:00Z")), oldest = gmsWeek(new Date(first + "T12:00:00Z"));
    const weeks = [];
    for (let w = current; w >= oldest; w = addDays(w, -7)) weeks.push(w);
    // Default: the week in progress (on Thursdays, last week's until the first snapshot of the new one)
    const ws = weeks.includes(state.recapWeek) ? state.recapWeek : weeks[0];
    // The week is final once Thursday has come (a late Wednesday run still counts for Wednesday)
    const we = addDays(ws, 6), inProgress = ws >= gmsWeek();
    // Compared with the previous week over the same days (Thu-Mon against Thu-Mon while the week is in
    // progress), and only if those days were all tracked
    const before = (c, w) => {
      if (!w) return null;
      const n = spanDays(ws, w.to.d), q = weekOf(c, addDays(ws, -7), addDays(w.to.d, -7));
      return q && !q.partial && q.tracked === n ? q : null;
    };
    const rows = chars.map((c) => { const w = weekOf(c, ws); return { c, w, p: before(c, w) }; }).filter((r) => r.w);
    const daysIn = rows.length ? Math.max(...rows.map((r) => spanDays(ws, r.w.to.d))) : 0;
    const versus = daysIn < 7 ? `vs the same ${plural(daysIn, "day")} last week` : "vs previous week";
    const sum = (k, arr = rows) => arr.reduce((a, r) => a + (r.w?.[k] || 0), 0);
    const prevRows = rows.filter((r) => r.p);
    const totalExp = sum("exp"), prevExp = prevRows.length === rows.length && rows.length ? prevRows.reduce((a, r) => a + r.p.exp, 0) : null;
    const lvlGain = rows.reduce((a, r) => a + (r.w.to.lvl - r.w.from.lvl), 0);
    const raiders = rows.filter((r) => !r.c.culvert_ignored);           // see config/culvertignore.txt
    const culverts = raiders.filter((r) => r.w.culvert !== null);
    const mvp = [...rows].sort((a, b) => b.w.exp - a.w.exp)[0];
    const bestDay = rows.flatMap((r) => r.w.best ? [{ c: r.c, ...r.w.best }] : []).sort((a, b) => b.exp - a.exp)[0];
    const climb = rows.filter((r) => r.w.rank && r.w.rankFrom).map((r) => ({ c: r.c, d: r.w.rankFrom - r.w.rank })).sort((a, b) => b.d - a.d)[0];
    const dayName = (d) => DOW[new Date(d + "T00:00:00Z").getUTCDay()];

    const hl = [];
    rows.forEach(({ c, w }) => w.ups.forEach((u) => hl.push(["⬆", `<b>${esc(c.name)}</b> reached <b>Lv ${u.level}</b> on ${dayName(u.date)} ${dshort(u.date)}`])));
    if (mvp && mvp.w.exp > 0 && rows.length > 1) hl.push(["★", `<b>${esc(mvp.c.name)}</b> earned the most EXP: ${big(mvp.w.exp)} (${pct(totalExp ? mvp.w.exp / totalExp * 100 : 0, 0)} of the account)`]);
    if (bestDay) hl.push(["◆", `Best day: <b>${esc(bestDay.c.name)}</b>, ${big(bestDay.exp)} EXP on ${dayName(bestDay.d)} ${dshort(bestDay.d)}`]);
    if (climb && climb.d > 0) hl.push(["▲", `<b>${esc(climb.c.name)}</b> climbed ${plural(climb.d, "place")} in the ${esc(climb.c.job)} ranking (#${int(climb.c && rows.find((r) => r.c === climb.c).w.rank)})`]);
    rows.filter((r) => r.w.culvertPb).forEach(({ c, w }) => hl.push(["⚑", `<b>${esc(c.name)}</b> set a Culvert record: ${int(w.culvert)}`]));
    rows.filter((r) => r.w.tracked === 7 && r.w.active === 7).forEach(({ c }) => hl.push(["●", `<b>${esc(c.name)}</b> played every day of the week`]));
    const ins = state.insights?.regions?.[(chars[0]?.region || "eu")];
    if (ins && ins.date === addDays(ws, 7) && ins.prev_date === ws) {
      const s290 = (k) => ins.jobs.reduce((a, j) => a + ((k ? j.prev?.ge_290 : j.ge_290) || 0), 0), d = s290(false) - s290(true);
      hl.push(["◎", `GMS ${esc((chars[0].region || "").toUpperCase())}: ${d >= 0 ? "+" : "−"}${int(Math.abs(d))} characters at Lv 290+ this week (net)`]);
    }
    if (!hl.length) hl.push(["·", "A quiet week: nothing stood out."]);

    const idx = weeks.indexOf(ws);
    view.innerHTML = `
      ${recapHead("Weekly recap", "GMS week, Thursday to Wednesday", "week", `${dshort(ws)} – ${dshort(we)}`, weeks, idx)}
      <section class="card section reveal recap-hero">
        <div class="card-head"><div><div class="eyebrow">Week of ${date(ws)}</div>
          <h2>${inProgress ? "This week so far" : "Your week in MapleStory"}</h2>
          <p class="hint">${inProgress ? `Day ${daysIn} of 7, snapshots up to ${dshort(last)}. Final on Thursday ${dshort(addDays(ws, 7))}.` : `${dshort(ws)} – ${dshort(we)}, from snapshot to snapshot.`}
            ${rows.length && !rows.some((r) => r.p) && weeks.includes(addDays(ws, -7)) ? " No comparison: the same days of the previous week were not fully tracked." : ""}
            ${rows.some((r) => r.w.partial) ? " Tracking started during this week for some characters." : ""}</p></div>
          <span class="status-chip ${inProgress ? "live" : ""}">${inProgress ? "In progress" : "Final"}</span></div>
        <div class="tiles">
          ${tile("EXP gained", big(totalExp), prevExp !== null ? `${chgBadge(totalExp, prevExp)} ${versus}` : "all characters")}
          ${tile("Levels gained", int(lvlGain), rows.flatMap((r) => r.w.ups).length ? plural(rows.flatMap((r) => r.w.ups).length, "level-up") : "no level-up", "linear-gradient(90deg,#8b6cff,#22d3ee)")}
          ${tile("Culvert", culverts.length ? int(culverts.reduce((a, r) => a + r.w.culvert, 0)) : "—",
            `${culverts.length} of ${raiders.length} entered`, "linear-gradient(90deg,#fbbf24,#f87171)")}
          ${tile("Active days", `${int(sum("active"))}<small> / ${int(sum("tracked"))}</small>`, "character-days with EXP", "linear-gradient(90deg,#4ade80,#22d3ee)")}
        </div>
      </section>
      <div class="grid g-21 section">
        <section class="card reveal" style="--i:1"><h2>EXP per day</h2><p class="hint">Stacked by character · Thursday to Wednesday</p>
          <div class="chart" style="height:280px"><canvas id="recap-days"></canvas></div></section>
        <section class="card reveal" style="--i:2"><h2>Highlights</h2>
          <ul class="highlights">${hl.map(([i, t]) => `<li><span class="hl-i">${i}</span><span>${t}</span></li>`).join("")}</ul></section>
      </div>
      <div class="grid recap-chars section">${rows.map(({ c, w, p }, i) => `
        <section class="card reveal recap-char" style="--c:${colorOf(c._i)};--i:${i + 3}">
          <div class="rc-head">${sprite(c)}<div><b>${esc(c.name)}</b><small>${esc(c.job || "")} · ${esc(c.world_name || "")}</small></div></div>
          <div class="rc-exp"><span class="num">${big(w.exp)}</span> EXP ${p ? `<span title="${versus}">${chgBadge(w.exp, p.exp)}</span>` : ""}</div>
          <div class="rc-lvl">Lv ${w.from.lvl} <small>${w.from.pct === null ? "" : nf1.format(w.from.pct) + "%"}</small> → <b>Lv ${w.to.lvl}</b> <small>${w.to.pct === null ? "" : nf1.format(w.to.pct) + "%"}</small></div>
          <div class="rc-days" aria-label="Active days">${w.perDay.map((v, k) => `<i class="${v === null ? "none" : v > 0 ? "on" : ""}" title="${dayName(w.days[k])} ${dshort(w.days[k])}: ${v !== null ? big(v) + " EXP" : w.days[k] > last ? "to come" : "not tracked"}"></i>`).join("")}
            <small>${w.active}/${w.tracked} days</small></div>
          <dl class="rc-stats">
            <div><dt>Class rank</dt><dd>${w.rank ? "#" + int(w.rank) : "—"} ${w.rank && w.rankFrom && w.rank !== w.rankFrom ? `<span class="chg ${w.rank < w.rankFrom ? "up" : "down"}">${w.rank < w.rankFrom ? "▲" : "▼"} ${int(Math.abs(w.rankFrom - w.rank))}</span>` : ""}</dd></div>
            ${c.culvert_ignored ? "" : `<div><dt>Culvert</dt><dd>${w.culvert === null ? `<span class="muted">not entered</span>` : int(w.culvert) + " " + (p && p.culvert !== null ? chgBadge(w.culvert, p.culvert) : "")}</dd></div>`}
            <div><dt>Best day</dt><dd>${w.best ? `${big(w.best.exp)} <small class="muted">${dayName(w.best.d)}</small>` : "—"}</dd></div>
          </dl>
        </section>`).join("")}</div>`;
    view.querySelectorAll("[data-wk]").forEach((b) => b.addEventListener("click", () => {
      if (!b.dataset.wk) return;
      // Back on the latest week: no date kept, so the link always opens the week in progress
      state.recapWeek = b.dataset.wk === weeks[0] ? null : b.dataset.wk; setUrl(); render();
    }));
    watchStuck();
    const labels = Array.from({ length: 7 }, (_, k) => addDays(ws, k));
    mount("recap-days", { type: "bar", data: { labels: labels.map((d) => `${dayName(d)} ${Number(d.slice(8))}`), datasets: rows.map(({ c, w }) => ({
      label: c.name, data: w.perDay, ...barStyle(colorOf(c._i)), borderRadius: 4, borderSkipped: false, stack: "exp", maxBarThickness: 44 })) },
      options: (() => {
        const o = baseOptions({ time: false, yFmt: big });
        o.scales.x.stacked = o.scales.y.stacked = true;
        o.plugins.legend = { display: rows.length > 1, position: "bottom", labels: { color: css("--text-secondary"), usePointStyle: true, boxWidth: 8 } };
        o.plugins.tooltip.callbacks.title = (it) => date(labels[it[0].dataIndex]);
        o.plugins.tooltip.callbacks.footer = (it) => `Total: ${big(it.reduce((a, x) => a + (x.parsed.y || 0), 0))}`;
        return o;
      })() }, { empty: "No snapshot in this week." });
  }

  // ------------------------------------------------------------------ compare view
  function renderCompare(view) {
    const chars = state.data.characters;
    const first = chars.map((c) => c.history[0]?.d).filter(Boolean).sort()[0];
    const last = chars.map((c) => c.history.at(-1)?.d).filter(Boolean).sort().at(-1);
    view.innerHTML = `
      <div class="chart-toolbar view-toolbar ${state.toolbarPinned ? "pinned" : ""} reveal">
        <div><span class="eyebrow">Charts</span><span class="range-note" data-range-note></span></div>
        <div class="toolbar-right">${rangeControl(spanDays(first, last))}${toolbarPin("period")}</div>
      </div>
      <section class="card section reveal">
        <div class="eyebrow">Compare</div><h2>EXP per day</h2>
        <p class="hint">EXP gained each day, from one daily snapshot to the next</p>
        <div class="legend" style="margin-top:8px">${chars.map((c) => `<span class="line" style="--c:${colorOf(c._i)}">${esc(c.name)}</span>`).join("")}</div>
        <div class="chart" style="height:340px"><canvas id="cmp-perday"></canvas></div>
      </section>
      <div class="grid g-2 section">
        <section class="card reveal" style="--i:1">
          <h2 id="cmp-gain-title">EXP gained</h2>
          <p class="hint" id="cmp-gain-hint">Total EXP over the period</p>
          <div class="pie-wrap"><div class="chart pie"><canvas id="cmp-gain"></canvas><div class="pie-total" id="cmp-gain-total"></div></div>
            <ul class="pie-legend" id="cmp-gain-legend"></ul></div>
        </section>
        <section class="card reveal" style="--i:2">
          <h2>Culvert per week</h2>
          <p class="hint">Shows at least the last 8 weeks</p>
          <div class="legend">${chars.filter((c) => !c.culvert_ignored).map((c) => `<span style="--c:${colorOf(c._i)}">${esc(c.name)}</span>`).join("")}</div>
          <div class="chart"><canvas id="cmp-culvert"></canvas></div>
        </section>
      </div>
      <section class="card section reveal" style="--i:3">
        <h2>Summary</h2>
        <div class="tbl-wrap"><table>
          <thead><tr><th>Character</th><th>Class</th><th>World</th><th>Level</th><th>EXP %</th><th>EXP / day</th><th>Next level</th><th>Overall</th><th>Class</th><th title="Share of the ~100 class peers ranked around this character that gain less EXP per day">Faster than</th><th>Culvert</th></tr></thead>
          <tbody>${chars.map((c) => {
            const Lt = c.latest, w = [...(c.weekly || [])].reverse().find((x) => x.culvert !== null), b = c.benchmark;
            return `<tr><td><i class="sw" style="background:${colorOf(c._i)}"></i><b>${esc(c.name)}</b></td>
              <td>${esc(c.job)}</td><td>${esc(c.world_name)}</td><td class="num">${Lt.level}</td><td class="num">${Lt.exp_pct === null ? "MAX" : nf2.format(Lt.exp_pct)}</td>
              <td class="num">${big(c.pace.reference)}</td><td class="num">${c.eta.next_level.date ? date(c.eta.next_level.date) : "—"}</td>
              <td class="num">${int(Lt.rank_overall)}</td><td class="num">${int(Lt.rank_job)}</td>
              <td class="num">${b && b.status === "ok" ? `${Math.round(b.percentile)}% of peers` : "—"}</td><td class="num">${w ? int(w.culvert) : "—"}</td></tr>`;
          }).join("")}</tbody>
        </table></div>
      </section>`;

    state.remount = () => { state.remounting = true; mountCompareCharts(chars, first, last); state.remounting = false; };
    mountCompareCharts(chars, first, last);
  }

  function mountCompareCharts(chars, first, last) {
    const w = windowOf(first, last);
    document.querySelectorAll("[data-range-note]").forEach((el) => (el.textContent = rangeLabel(w)));
    const emptyRange = "No snapshot in this date range.";
    mount("cmp-perday", { type: "line", data: { datasets: chars.map((c) =>
      line(c.name, colorOf(c._i), c.history.filter((r) => within(w, r.d) && r.per_day !== null && r.per_day !== undefined)
        .map((r) => ({ x: r.d, y: r.per_day })))) },
      options: (() => { const o = clampX(baseOptions({ yFmt: big }), w); o.scales.y.beginAtZero = true; return o; })() },
      { timed: true, empty: emptyRange });

    // EXP gained over the last N days: latest total minus the total N days earlier (or the first snapshot)
    const days = state.range, gained = chars.map((c) => {
      const end = c.history.at(-1);
      if (!end) return null;
      const base = days ? addDays(end.d, -days) : null;
      const start = (base && [...c.history].reverse().find((r) => r.d <= base)) || c.history[0];
      return end.total - start.total;
    });
    const short = days && spanDays(first, last) <= days;
    document.getElementById("cmp-gain-title").textContent = days ? `EXP gained — last ${days} days` : "EXP gained — all history";
    document.getElementById("cmp-gain-hint").textContent = short
      ? `Total EXP over the period (only ${plural(spanDays(first, last) - 1, "day")} of history so far)` : "Total EXP over the period";
    // Share of the period's EXP, per character (a doughnut cannot show losses: those count as 0)
    const share = gained.map((g) => Math.max(0, g || 0)), total = share.reduce((a, b) => a + b, 0);
    const pctOf = (v) => (total ? pct(v / total * 100, 1) : "—");
    document.getElementById("cmp-gain-total").innerHTML = total ? `<b>${big(total)}</b><small>EXP in total</small>` : "";
    const legend = document.getElementById("cmp-gain-legend");
    legend.innerHTML = chars.map((c, i) => `<li style="--c:${colorOf(c._i)}" data-i="${i}" tabindex="0">
      <span class="n">${esc(c.name)}</span><b>${big(share[i])}</b><small>${pctOf(share[i])}</small></li>`).join("");
    const base = baseOptions({ time: false });
    mount("cmp-gain", { type: "doughnut", data: { labels: chars.map((c) => c.name), datasets: [{
      data: total ? share : [], backgroundColor: chars.map((c) => colorOf(c._i)), borderColor: css("--surface-solid"), borderWidth: 2,
      hoverOffset: 10 }] },
      options: { responsive: true, maintainAspectRatio: false, cutout: "62%", animation: base.animation,
        // Hovering a slice also highlights its line in the legend
        // Only while the pointer is over the ring: Chart.js replays the last hover after each redraw
        onHover: (_, els) => { if (pointerIn) focusSlice(els.length ? els[0].index : null); },
        plugins: { legend: { display: false }, tooltip: { ...base.plugins.tooltip, callbacks: {
          title: () => "", label: (ctx) => ` ${ctx.label}: ${big(ctx.parsed)} EXP · ${pctOf(ctx.parsed)}` } } } } },
      { timed: true, empty: "No EXP gained in this date range." });

    // Hovering (or focusing) a name in the legend highlights its slice of the ring, with its tooltip;
    // hovering a slice highlights its name. The other slices fade out.
    const colors = chars.map((c) => colorOf(c._i));
    let focused = null, pointerIn = false;
    function focusSlice(i) {
      if (i === focused) return;
      focused = i;
      legend.querySelectorAll("li").forEach((li) => li.classList.toggle("on", Number(li.dataset.i) === i));
      legend.classList.toggle("has-on", i !== null);
      const ch = Chart.getChart(document.getElementById("cmp-gain"));
      if (!ch) return;
      ch.data.datasets[0].backgroundColor = colors.map((c, j) => (i === null || j === i ? c : rgba(c, .28)));
      ch.update("none");
    }
    function highlight(i) {
      const ch = Chart.getChart(document.getElementById("cmp-gain"));
      if (!ch) return;
      const els = i === null || !share[i] ? [] : [{ datasetIndex: 0, index: i }];
      ch.setActiveElements(els);
      const arc = els.length && ch.getDatasetMeta(0).data[i];
      ch.tooltip.setActiveElements(els, arc ? arc.tooltipPosition() : { x: 0, y: 0 });
      focusSlice(els.length ? i : null);
      ch.update();
    }
    const ring = document.getElementById("cmp-gain");          // properties, not listeners: no duplicates on redraw
    pointerIn = ring.matches(":hover");                       // already over it when redrawn (period change)
    ring.onmouseenter = () => { pointerIn = true; };
    ring.onmouseleave = () => { pointerIn = false; focusSlice(null); };
    legend.querySelectorAll("li").forEach((li) => {
      const i = Number(li.dataset.i);
      li.addEventListener("mouseenter", () => highlight(i));
      li.addEventListener("focus", () => highlight(i));
      li.addEventListener("mouseleave", () => highlight(null));
      li.addEventListener("blur", () => highlight(null));
    });

    const ww = windowOf(first, last, days && Math.max(days, 56));
    // Grouped bars: one group per week, one bar per character
    mount("cmp-culvert", { type: "bar", data: { datasets: chars.filter((c) => !c.culvert_ignored).map((c) => ({
      label: c.name, data: (c.weekly || []).filter((x) => x.culvert !== null && (!days || addDays(x.week_start, 6) >= ww.from))
        .map((x) => ({ x: x.week_start, y: x.culvert })),
      backgroundColor: colorOf(c._i), borderRadius: 4, borderSkipped: "start", maxBarThickness: 22,
      categoryPercentage: .8, barPercentage: .9 })) },
      options: (() => { const o = baseOptions({ yFmt: int }); Object.assign(o.scales.x.time, { unit: "week", isoWeekday: 4 }); /* weeks start on Thursday (GMS reset) */
        o.scales.x.offset = true; o.scales.y.beginAtZero = true;
        o.plugins.tooltip.callbacks.title = (it) => "Week of " + date(it[0].raw.x); return o; })() },
      { timed: true, empty: "No Culvert score in this date range." });
  }

  // ------------------------------------------------------------------ project 3: Demographics
  function renderInsights(view) {
    const ins = state.insights;
    const regionKey = (state.data?.characters?.[0]?.region) || Object.keys(ins?.regions || {})[0];
    const R = ins && ins.regions && (ins.regions[regionKey] || Object.values(ins.regions)[0]);
    if (!R) {
      view.innerHTML = `<div class="notice">No demographics snapshot yet. Run <code>python -m tracker demographics</code>
        (or the <b>Weekly GMS insights</b> workflow, which runs every Thursday).</div>`;
      return;
    }
    const ths = [260, 270, 280, 285, 290, 295, 300];
    const lab = (t) => (t === 300 ? "300" : t + "+");
    const region = esc((regionKey || "").toUpperCase());
    const has = (v) => v !== null && v !== undefined;
    const tracked = new Set(R.tracked_jobs || []);
    const chars = state.data?.characters || [];
    const share = (a, b) => (b && has(a) ? pct(a / b * 100, 2) : "—");
    // Week-on-week change, e.g. "▲ 274" (nothing when the previous week has no value for it)
    const prevNote = R.prev_date ? `vs the week of ${date(R.prev_date)}` : "";
    const chg = (now, before, { pctOf = false } = {}) => {
      if (!has(now) || !has(before)) return "";
      const d = now - before, cls = d > 0 ? "up" : d < 0 ? "down" : "flat";
      const txt = d === 0 ? "= 0" : `${d > 0 ? "▲" : "▼"} ${int(Math.abs(d))}${pctOf && before ? ` (${d > 0 ? "+" : "−"}${nf1.format(Math.abs(d) / before * 100)}%)` : ""}`;
      return `<span class="chg ${cls}" title="Net change ${prevNote} (arrivals minus characters who left the leaderboards)">${txt}</span>`;
    };
    const sumPrev = (rows, k) => (rows.length && rows.every((r) => r.prev && has(r.prev[k]))
      ? rows.reduce((a, r) => a + r.prev[k], 0) : null);
    const counted = (T) => !(R.jobs.length && R.jobs.every((j) => !has(j[`ge_${T}`])));
    const ranked = R.worlds.reduce((s, w) => s + (w.total || 0), 0) || R.jobs.reduce((s, j) => s + j.total, 0);
    const rankedPrev = sumPrev(R.worlds, "total") ?? sumPrev(R.jobs, "total");
    if (!R.jobs.length || !ranked) {
      view.innerHTML = `<div class="notice">The latest demographics snapshot is empty. Re-run the <b>Weekly GMS insights</b> workflow.</div>`;
      return;
    }

    /** Everything that depends on the level threshold. */
    function model(T) {
      const key = `ge_${T}`;
      const jobs = [...R.jobs].sort((a, b) => (b[key] ?? -1) - (a[key] ?? -1) || b.total - a.total);
      const sumJobs = jobs.reduce((s, j) => s + (j[key] || 0), 0);
      const movers = R.jobs.filter((j) => j.prev && has(j.prev[key]) && has(j[key]))
        .map((j) => ({ ...j, d: j[key] - j.prev[key] })).sort((a, b) => b.d - a.d || b[key] - a[key]);
      return { T, key, jobs, sumJobs, lead: jobs[0], levelPrev: sumPrev(R.jobs, key), movers };
    }
    const S = { m: model(state.threshold), mode: null, ct: "share", hidden: new Set() };   // current model, read by the chart callbacks

    // `animate`: first display counts up (render() runs countUp); a level change just shows the new values
    const kpis = (m, animate = false) => [
      ["Ranked characters", `<div class="v num">${animate ? counter(ranked) : int(ranked)}</div>`,
        `${R.complete === false ? `${int(R.jobs.length)} classes counted so far` : "all levels, all worlds"} ${chg(ranked, rankedPrev)}`],
      [`Level ${lab(m.T)}`, `<div class="v num">${animate ? counter(m.sumJobs) : int(m.sumJobs)}</div>`,
        `${share(m.sumJobs, ranked)} of ranked characters${R.complete === false ? " (counted classes)" : ""} ${chg(m.sumJobs, m.levelPrev, { pctOf: true })}`],
      [`Most played at ${lab(m.T)}`, `<div class="v" style="font-size:26px">${esc(m.lead.key)}</div>`,
        `${plural(m.lead[m.key], "character")} · ${share(m.lead[m.key], m.sumJobs)} ${chg(m.lead[m.key], m.lead.prev?.[m.key])}`],
      ["Classes tracked", `<div class="v num">${tracked.size}</div>`, [...tracked].map(esc).join(" · ") || "—"],
    ].map(([k, v, d]) => `<div class="eyebrow">${k}</div>${v}<div class="d">${d}</div>`);
    const moversHtml = (m) => (m.movers.length ? `
      <h2>This week's changes · Lv ${lab(m.T)}</h2>
      <p class="hint">Classes with the biggest net change at this level ${prevNote}</p>
      <div class="tbl-wrap"><table>
        <thead><tr><th>Class</th><th>Lv ${lab(m.T)}</th><th>Change</th></tr></thead>
        <tbody>${m.movers.slice(0, 5).map((j) => `<tr><td>${tracked.has(j.key) ? "<b>" + esc(j.key) + "</b>" : esc(j.key)}</td>
          <td class="num">${int(j[m.key])}</td><td class="num">${chg(j[m.key], j.prev[m.key], { pctOf: true }) || "—"}</td></tr>`).join("")}</tbody>
      </table></div>
      <p class="hint" style="margin:8px 0 0">${(() => { const up = m.movers.filter((j) => j.d > 0).length, down = m.movers.filter((j) => j.d < 0).length;
        return `${up} class${up === 1 ? "" : "es"} up, ${down} down, ${m.movers.length - up - down} unchanged`; })()}</p>` : "");
    const yoursHtml = (m) => (chars.length ? `<div class="tbl-wrap"><table>
        <thead><tr><th>Character</th><th>Class rank</th><th>Top</th><th title="Rank of the class by number of Lv ${lab(m.T)} characters">Class pop.</th></tr></thead>
        <tbody>${chars.map((c) => {
          const j = R.jobs.find((x) => x.key === c.job), pop = m.jobs.findIndex((x) => x.key === c.job) + 1;
          const top = j && j.ge_260 && c.latest.level >= 260 ? c.latest.rank_job / j.ge_260 * 100 : null;
          return `<tr><td><i class="sw" style="background:${colorOf(c._i)}"></i>${esc(c.name)}</td><td class="num">#${int(c.latest.rank_job)}</td>
            <td class="num">${top !== null ? pct(top) : "—"}</td><td class="num">${pop ? ordinal(pop) + " / " + m.jobs.length : "—"}</td></tr>`;
        }).join("")}</tbody></table></div>` : `<p class="empty">Your characters appear here after their first daily snapshot.</p>`);
    const notice = (T) => `<section class="card reveal"><h2 style="font-size:24px">Who plays what at endgame?</h2>
      <p class="empty">Lv ${lab(T)} is not counted in this snapshot yet: it was added after it was taken. The next weekly run fills it in.</p></section>`;

    /** One layout per page of the tab; the level selector above drives them all but Departures. */
    const layouts = {};
    layouts.overview = (m) => `
      <section class="card reveal">
        <h2 style="font-size:24px">Who plays what at endgame?</h2>
        <p class="hint">Characters per class reaching a level, from the official class leaderboards (counted every Thursday).</p>
        ${R.complete === false ? `<p class="hint" style="color:var(--bad)">Partial snapshot: some classes are still missing. The weekly job completes it in catch-up passes (Thursday and Friday), or run the workflow by hand.</p>` : ""}
        ${R.prev_date ? `<p class="hint">▲ ▼ = net change ${prevNote}: characters who reached the level, minus characters who left the leaderboards (deleted or banned). Small drops are possible.</p>` : ""}
      </section>
      <div class="kpis section">${kpis(m, true).map((h, i) => `<section class="card kpi reveal" style="--i:${i + 1}" data-kpi="${i}">${h}</section>`).join("")}</div>
      <div class="grid g-2 section" style="align-items:start">
        <section class="card reveal" style="--i:5">
          <h2>Worlds</h2>
          <p class="hint">Share of each world's characters reaching each level</p>
          ${R.worlds.length ? `<div class="tbl-wrap"><table class="worlds">
            <thead><tr><th>Level</th>${R.worlds.map((w) => `<th>${esc(w.key)}</th>`).join("")}</tr></thead>
            <tbody><tr><td>Ranked</td>${R.worlds.map((w) => `<td class="num">${int(w.total)}</td>`).join("")}</tr>
              ${ths.map((t) => `<tr class="${t === m.T ? "on" : ""}" data-t="${t}"><td>Lv ${lab(t)}</td>${R.worlds.map((w) => `<td class="num">${int(w["ge_" + t])}
                <small>${share(w["ge_" + t], w.total)} ${chg(w["ge_" + t], w.prev?.["ge_" + t])}</small></td>`).join("")}</tr>`).join("")}</tbody>
          </table></div>` : `<p class="empty">Worlds are counted after the classes: not done yet this week.</p>`}
        </section>
        <section class="card reveal" style="--i:6">
          <h2>Your characters in their class</h2>
          <p class="hint">Position among the class's Lv 260+ population</p>
          <div data-ins="yours">${yoursHtml(m)}</div>
        </section>
      </div>`;
    layouts.classes = (m) => `
      <div class="grid g-21">
        <section class="card reveal" style="--i:1">
          <h2 data-ins="jobs-title">Characters per class · Lv ${lab(m.T)}</h2>
          <div class="legend" style="margin-top:8px"><span style="--c:${css("--maple-1")}">your classes</span><span style="--c:${rgba("#8b6cff", .55)}">other classes</span></div>
          <div class="chart tall" style="height:${Math.max(420, m.jobs.length * 19)}px"><canvas id="ins-jobs"></canvas></div>
        </section>
        <section class="card reveal" style="--i:2" data-ins="movers" ${m.movers.length ? "" : "hidden"}>${moversHtml(m)}</section>
      </div>`;
    layouts.trends = (m) => `
      <section class="card reveal" style="--i:1">
        <h2 data-ins="trend-title">All classes · Lv ${lab(m.T)}</h2>
        <p class="hint">Characters at this level, weekly snapshots</p>
        <div class="chart" style="height:220px"><canvas id="ins-trend"></canvas></div>
      </section>
      <section class="card section reveal class-trend" style="--i:3">
        <div class="card-head"><div><div class="eyebrow">Over time</div><h2 data-ins="ct-title">Class trends · Lv ${lab(m.T)}</h2>
          <p class="hint">Weekly snapshots · the most played classes at this level, plus yours (★, thicker) · click a name to hide it</p></div>
          <div class="seg ct-mode" role="group" aria-label="Measure">
            <button data-ct="share" class="${S.ct === "share" ? "on" : ""}" aria-pressed="${S.ct === "share"}">Share</button>
            <button data-ct="count" class="${S.ct === "count" ? "on" : ""}" aria-pressed="${S.ct === "count"}">Characters</button></div></div>
        <div class="ct-grid">
          <div><div class="ct-legend" data-ct-legend></div><div class="chart" style="height:340px"><canvas id="ins-classtrend"></canvas></div></div>
          <div data-ct-side></div>
        </div>
      </section>`;
    layouts.departures = () => churnCard() || `<div class="notice">No list of high-level characters stored yet.</div>`;

    const barColors = (m) => m.jobs.map((j) => (tracked.has(j.key) ? css("--maple-1") : rgba("#8b6cff", .55)));

    // ---- characters leaving the leaderboards (weekly Lv 290+ lists; independent of the level selector)
    const C = R.churn;
    const rate = (left, base) => (base ? nf2.format(left / base * 100) + "%" : "—");
    function churnCard() {
      if (!C) return "";
      const head = `<div class="eyebrow">Leaderboard departures</div><h2>Who leaves the Lv ${C.min_level}+ rankings?</h2>`;
      if (!C.weeks.length) {
        const first = C.first, list1 = addDays(gmsWeek(), 7);
        return `<section class="card section reveal churn" style="--i:10">${head}
          <p class="hint">Every Thursday the weekly job lists all Lv ${C.min_level}+ characters of each world. A name missing the next week
            has left the rankings (deleted, banned or renamed): a level never goes down.</p>
          <p class="empty">${first ? `First list stored for the week of ${date(first)}: the first departure rate appears with the next one, on ${date(addDays(first, 7))}.`
            : `The first list is taken on Thursday ${date(list1)}; the first departure rate appears a week later, on ${date(addDays(list1, 7))}.`}</p></section>`;
      }
      const L = C.weeks.at(-1), net = L.joined - L.left;
      const span = L.days && L.days !== 7 ? ` (lists ${plural(L.days, "day")} apart)` : "";
      const jobs = [...C.jobs].filter((j) => j.left > 0).sort((a, b) => b.left - a.left || b.left / b.base - a.left / a.base).slice(0, 8);
      return `<section class="card section reveal churn" style="--i:10">
        <div class="card-head"><div>${head}
          <p class="hint">Week of ${date(L.from)} → ${date(L.to)}${span}: every Lv ${C.min_level}+ character of each world, compared name by name.
            A missing name has left the rankings (deleted or banned); a level never goes down. Renames are matched and counted apart.</p></div></div>
        <div class="tiles" style="margin-top:14px">
          ${tile("Left the rankings", int(L.left), `${rate(L.left, L.base)} of ${int(L.base)} characters`, "linear-gradient(90deg,#fbbf24,#f87171)")}
          ${tile(`New at Lv ${C.min_level}+`, int(L.joined), "reached the level (or came back)", "linear-gradient(90deg,#4ade80,#22d3ee)")}
          ${tile("Net change", `${net > 0 ? "+" : net < 0 ? "−" : ""}${int(Math.abs(net))}`, "new minus departures")}
          ${tile("Likely renames", int(L.renamed), "same class, world and EXP", "linear-gradient(90deg,#8b6cff,#22d3ee)")}
        </div>
        <div class="ct-grid">
          <div><div class="rv-head"><span>Every week</span><span>left · new</span></div>
            <div class="chart" style="height:260px"><canvas id="ins-churn"></canvas></div></div>
          <div>
            <div class="rv-head"><span>By world</span><span>left · rate</span></div>
            <ul class="ct-moves">${Object.entries(L.worlds).map(([w, x]) => `<li><span>${esc(w)}</span><span class="num">${int(x.left)} / ${int(x.base)}</span>
              <span class="num">${rate(x.left, x.base)}</span></li>`).join("")}</ul>
            <div class="rv-head" style="margin-top:16px"><span>Classes with the most departures</span><span>left · rate</span></div>
            ${jobs.length ? `<ul class="ct-moves">${jobs.map((j) => `<li><span>${tracked.has(j.key) ? "<b>" + esc(j.key) + "</b>" : esc(j.key)}</span>
              <span class="num">${int(j.left)} / ${int(j.base)}</span><span class="num">${rate(j.left, j.base)}</span></li>`).join("")}</ul>`
              : `<p class="empty">Nobody left this week.</p>`}
          </div>
        </div>
      </section>`;
    }
    function drawChurn() {
      if (!C || !C.weeks.length || !document.getElementById("ins-churn")) return;
      const W = C.weeks;
      mount("ins-churn", { type: "bar", data: { labels: W.map((w) => w.to), datasets: [
        { label: "Left", data: W.map((w) => -w.left), ...barStyle(css("--bad") || "#ef4444"), borderRadius: 4, borderSkipped: false, maxBarThickness: 30 },
        { label: "New", data: W.map((w) => w.joined), ...barStyle(css("--good") || "#22c55e"), borderRadius: 4, borderSkipped: false, maxBarThickness: 30 },
      ] }, options: (() => {
        const o = baseOptions({ time: false, yFmt: (v) => int(Math.abs(v)) });
        o.scales.x.stacked = o.scales.y.stacked = true;
        o.scales.x.ticks.callback = (_v, i) => dshort(W[i].to);
        o.plugins.tooltip.callbacks.title = (it) => `Week of ${date(W[it[0].dataIndex].from)}`;
        o.plugins.tooltip.callbacks.label = (ctx) => {
          const w = W[ctx.dataIndex];
          return ctx.datasetIndex === 0 ? ` Left: ${int(w.left)} (${rate(w.left, w.base)})` : ` New: ${int(w.joined)}`;
        };
        o.plugins.legend = { display: true, position: "bottom", labels: { color: css("--text-secondary"), usePointStyle: true, boxWidth: 8 } };
        return o;
      })() });
    }

    // ---- class trends: share (or count) of each class among the characters at the level, week by week
    const CT_COLORS = ["#338ced", "#ff8a3d", "#22c55e", "#e879f9", "#f59e0b", "#06b6d4", "#ef4444", "#8b5cf6", "#84cc16", "#ec4899", "#14b8a6", "#94a3b8"];
    function classTrend(m) {
      const t = R.trend || { weeks: [], jobs: {} }, weeks = t.weeks;
      const totals = weeks.map((_, i) => Object.values(t.jobs).reduce((a, j) => a + (j[m.key]?.[i] || 0), 0));
      const val = (j, i) => {
        const v = t.jobs[j]?.[m.key]?.[i];
        if (!has(v)) return null;
        return S.ct === "share" ? (totals[i] ? v / totals[i] * 100 : null) : v;
      };
      const top = m.jobs.filter((j) => has(j[m.key])).slice(0, 8).map((j) => j.key);
      const keys = [...top, ...[...tracked].filter((k) => !top.includes(k) && t.jobs[k])];
      const color = new Map(keys.map((k, i) => [k, CT_COLORS[i % CT_COLORS.length]]));
      // Biggest moves in share since the first week with a value at this level (all classes)
      const firstI = totals.findIndex((x) => x > 0), lastI = totals.length - 1;
      const shareAt = (j, i) => { const v = t.jobs[j]?.[m.key]?.[i]; return has(v) && totals[i] ? v / totals[i] * 100 : null; };
      const moves = firstI >= 0 && lastI > firstI ? Object.keys(t.jobs).map((j) => ({ j, a: shareAt(j, firstI), b: shareAt(j, lastI) }))
        .filter((x) => x.a !== null && x.b !== null).map((x) => ({ ...x, d: x.b - x.a })).sort((x, y) => y.d - x.d) : [];
      return { weeks, keys, color, val, moves, from: weeks[firstI], to: weeks[lastI] };
    }
    function drawClassTrend() {
      const card = view.querySelector(".class-trend");
      if (!card) return;
      const m = S.m, ct = classTrend(m);
      card.querySelector('[data-ins="ct-title"]').textContent = `Class trends · Lv ${lab(m.T)}`;
      card.querySelector("[data-ct-legend]").innerHTML = ct.keys.map((k) => `<button class="ct-key ${S.hidden.has(k) ? "off" : ""} ${tracked.has(k) ? "mine" : ""}"
        style="--c:${ct.color.get(k)}" data-ct-key="${esc(k)}" aria-pressed="${!S.hidden.has(k)}">${tracked.has(k) ? "★ " : ""}${esc(k)}</button>`).join("");
      const tiny = (v) => Math.abs(v) < 0.005;
      const pp = (v) => (tiny(v) ? "≈ 0 pt" : `${v > 0 ? "+" : "−"}${nf2.format(Math.abs(v))} pt`);
      const list = (arr) => arr.map((x) => `<li><span>${tracked.has(x.j) ? "<b>" + esc(x.j) + "</b>" : esc(x.j)}</span>
        <span class="num">${nf2.format(x.b)}%</span><span class="chg ${tiny(x.d) ? "flat" : x.d > 0 ? "up" : "down"} num">${pp(x.d)}</span></li>`).join("");
      card.querySelector("[data-ct-side]").innerHTML = ct.moves.length ? `
        <div class="rv-head"><span>Rising since ${dshort(ct.from)}</span><span>share · change</span></div><ul class="ct-moves">${list(ct.moves.slice(0, 4))}</ul>
        <div class="rv-head" style="margin-top:16px"><span>Falling</span><span></span></div><ul class="ct-moves">${list(ct.moves.slice(-4).reverse())}</ul>
        <p class="hint" style="margin-top:10px">Change in share of the Lv ${lab(m.T)} population (percentage points), ${plural(ct.weeks.length, "weekly snapshot")}.</p>`
        : `<p class="empty">Rising and falling classes appear with two weekly snapshots counted at Lv ${lab(m.T)}.</p>`;
      const datasets = ct.keys.map((k) => line(k, ct.color.get(k), ct.weeks.map((w, i) => ({ x: w, y: ct.val(k, i) })),
        { borderWidth: tracked.has(k) ? 3.5 : 2, pointRadius: ct.weeks.length < 20 ? (tracked.has(k) ? 4 : 3) : 0, hidden: S.hidden.has(k), cubicInterpolationMode: "default" }));
      const yFmt = S.ct === "share" ? (v) => nf1.format(v) + "%" : int;
      const chart = Chart.getChart(document.getElementById("ins-classtrend"));
      if (chart) {                       // level or measure change: new lines in the same chart (they animate)
        datasets.forEach((d, i) => {     // a class already drawn keeps its dataset object, so its line moves
          const old = chart.data.datasets.find((x) => x.label === d.label);
          if (old) datasets[i] = Object.assign(old, { data: d.data, borderColor: d.borderColor, backgroundColor: d.backgroundColor,
            pointBackgroundColor: d.pointBackgroundColor, borderWidth: d.borderWidth, pointRadius: d.pointRadius, hidden: d.hidden });
        });
        chart.data.datasets = datasets;
        chart.options.scales.y.ticks.callback = yFmt;
        chart.update();
        return;
      }
      const o = baseOptions({ yFmt, tip: (ctx) => ` ${ctx.dataset.label}: ${S.ct === "share" ? nf2.format(ctx.parsed.y) + "%" : plural(ctx.parsed.y, "character")}` });
      Object.assign(o.scales.x.time, { unit: "week", isoWeekday: 4 });
      o.interaction = { mode: "nearest", axis: "xy", intersect: false };
      o.plugins.tooltip.callbacks.title = (it) => "Week of " + date(it[0].raw.x);
      o.scales.y.ticks.callback = yFmt;
      mount("ins-classtrend", { type: "line", data: { datasets }, options: o },
        { empty: "The trend appears once two complete weekly snapshots are stored." });
    }
    const trendPoints = (m) => (R.history || []).map((r) => ({ x: r.d, y: r[m.key] }));
    /** Charts of the open page (a chart whose canvas is on another page is skipped). */
    function draw() {
      const m0 = S.m;
      mount("ins-jobs", { type: "bar", data: { labels: m0.jobs.map((j) => j.key), datasets: [{
        label: `Lv ${lab(m0.T)}`, data: m0.jobs.map((j) => j[m0.key]), backgroundColor: barColors(m0),
        borderRadius: { topRight: 5, bottomRight: 5 }, borderSkipped: "start", barPercentage: .82, categoryPercentage: .9 }] },
        options: (() => {
          const o = baseOptions({ time: false, yFmt: int });
          o.indexAxis = "y";
          o.interaction = { mode: "nearest", axis: "y", intersect: false };
          o.scales = {
            x: { grid: { color: css("--grid") }, border: { display: false }, ticks: { color: css("--text-secondary"), callback: (v) => int(v), precision: 0 } },
            y: { grid: { display: false }, ticks: { color: css("--text-secondary"), autoSkip: false, font: { size: 11.5 } } },
          };
          o.plugins.tooltip.callbacks.title = (it) => it[0].label;
          o.plugins.tooltip.callbacks.label = (ctx) => {          // reads the current model: follows the level selector
            const m = S.m, j = m.jobs[ctx.dataIndex], p = j.prev?.[m.key], d = has(p) ? j[m.key] - p : null;
            return [` ${plural(j[m.key], "character")} at Lv ${lab(m.T)}`, ` ${share(j[m.key], m.sumJobs)} of the Lv ${lab(m.T)} population`,
              ...(d === null ? [] : [` ${d > 0 ? "▲ +" : d < 0 ? "▼ −" : "= "}${int(Math.abs(d))} ${prevNote}`]), ` ${int(j.total)} ranked in total`];
          };
          return o;
        })() });
      mount("ins-trend", { type: "line", data: { datasets: [line(`Lv ${lab(m0.T)}`, css("--maple-2"), trendPoints(m0),
        { fill: "start", backgroundColor: gradientFill(css("--maple-2") || "#ff4d8d") })] },
        options: (() => { const o = baseOptions({ yFmt: int }); Object.assign(o.scales.x.time, { unit: "week", isoWeekday: 4 }); /* weeks start on Thursday (GMS reset) */ return o; })() },
      { empty: "The trend appears once two complete weekly snapshots are stored." });
      drawClassTrend();
      drawChurn();
      const card = view.querySelector(".class-trend");
      card?.addEventListener("click", (e) => {
        const mode = e.target.closest("[data-ct]"), key = e.target.closest("[data-ct-key]");
        if (mode && mode.dataset.ct !== S.ct) {
          S.ct = mode.dataset.ct;
          card.querySelectorAll("[data-ct]").forEach((b) => { const on = b === mode; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); });
          drawClassTrend();
        } else if (key) {
          const k = key.dataset.ctKey;
          S.hidden.has(k) ? S.hidden.delete(k) : S.hidden.add(k);
          drawClassTrend();
        }
      });
    }
    function showBody(T) {
      const body = view.querySelector("[data-ins-body]"), page = pageOf("demographics");
      state.charts.splice(0).forEach((c) => c.destroy());
      view.querySelector(".th-seg").hidden = page === "departures";      // one fixed level there
      const first = S.mode === null;
      if (page === "departures" || counted(T)) { body.innerHTML = layouts[page](S.m); draw(); if (!first) countUp(body); S.mode = "full"; }
      else { body.innerHTML = notice(T); S.mode = "notice"; }
    }
    state.showPage = () => showBody(S.m.T);
    /** Level change: new figures and chart data in place (the charts animate to the new values). */
    function update(T) {
      S.m = model(T);
      view.querySelectorAll("[data-th]").forEach((b) => {
        const on = Number(b.dataset.th) === T;
        b.classList.toggle("on", on); b.setAttribute("aria-pressed", on);
      });
      if (!counted(T) || S.mode !== "full") { showBody(T); return; }
      const m = S.m;
      const part = (q, fill) => { const el = view.querySelector(q); if (el) fill(el); };     // parts of the other pages are not there
      kpis(m).forEach((h, i) => part(`[data-kpi="${i}"]`, (el) => { el.innerHTML = h; }));
      part('[data-ins="jobs-title"]', (el) => { el.textContent = `Characters per class · Lv ${lab(T)}`; });
      part('[data-ins="trend-title"]', (el) => { el.textContent = `All classes · Lv ${lab(T)}`; });
      view.querySelectorAll("table.worlds tr[data-t]").forEach((tr) => tr.classList.toggle("on", Number(tr.dataset.t) === T));
      part('[data-ins="movers"]', (el) => { el.innerHTML = moversHtml(m); el.hidden = !m.movers.length; });
      part('[data-ins="yours"]', (el) => { el.innerHTML = yoursHtml(m); });
      const jobsChart = Chart.getChart(document.getElementById("ins-jobs"));
      if (jobsChart) {
        jobsChart.data.labels = m.jobs.map((j) => j.key);
        Object.assign(jobsChart.data.datasets[0], { label: `Lv ${lab(T)}`, data: m.jobs.map((j) => j[m.key]), backgroundColor: barColors(m) });
        jobsChart.update();
      }
      const trend = Chart.getChart(document.getElementById("ins-trend"));
      if (trend) { trend.data.datasets[0].data = trendPoints(m); trend.data.datasets[0].label = `Lv ${lab(T)}`; trend.update(); }
      drawClassTrend();
    }

    view.innerHTML = `<div class="page-head view-toolbar ${state.toolbarPinned ? "pinned" : ""}">
      ${subnav("demographics", "Demographics pages")}
      <div class="chart-toolbar">
        <div><span class="eyebrow">Demographics</span><span class="range-note">${region} · week of ${date(R.date)}</span></div>
        <div class="toolbar-right"><div class="seg th-seg" role="group" aria-label="Level threshold">${ths.map((t) =>
          `<button data-th="${t}" class="${t === S.m.T ? "on" : ""}" aria-pressed="${t === S.m.T}">${lab(t)}</button>`).join("")}</div>
          ${toolbarPin("page menu and the level")}</div></div></div>
      <div data-ins-body></div>`;
    watchStuck();
    showBody(S.m.T);
    markPage(view.querySelector(".subnav"), pageOf("demographics"));
    view.querySelectorAll("[data-th]").forEach((b) => b.addEventListener("click", () => {
      const T = Number(b.dataset.th);
      if (T === S.m.T) return;
      state.threshold = T;
      const u = new URL(location.href); u.searchParams.set("lv", T); history.replaceState(null, "", u);
      update(T);
    }));
  }

  // ------------------------------------------------------------------ boot
  if (params.has("demo")) {                    // old links to the removed demo mode open the live data
    const u = new URL(location.href); u.searchParams.delete("demo"); history.replaceState(null, "", u);
  }
  if (location.hostname.endsWith(".github.io")) {
    const user = location.hostname.split(".")[0], repo = location.pathname.split("/").filter(Boolean)[0] || "";
    document.getElementById("repo-link").href = `https://github.com/${user}/${repo}`;
  }
  const setTopbarHeight = () => document.documentElement.style.setProperty(
    "--topbar-h", document.querySelector(".topbar").offsetHeight + "px");
  setTopbarHeight();
  const onHeaderSize = () => {
    setTopbarHeight();
    if (state.view === "characters") watchRoster(document.getElementById("view"));
    watchStuck();
  };
  addEventListener("resize", onHeaderSize);
  new ResizeObserver(onHeaderSize).observe(document.querySelector(".topbar"));   // e.g. once the web fonts are loaded
  matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => render());
  load();
})();
