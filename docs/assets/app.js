/* Maple Tracker — tableau de bord statique (GitHub Pages).
 * Lit data/dashboard.json (données réelles) ou data/demo.json (?demo).
 */
(() => {
  "use strict";

  // ------------------------------------------------------------------ state
  const params = new URLSearchParams(location.search);
  const state = {
    source: params.has("demo") ? "demo" : "real",
    data: null,
    active: params.get("c") || null,       // character name, or "__compare"
    charts: [],
  };
  const COMPARE = "__compare";

  // ------------------------------------------------------------------ formatting
  const nf = new Intl.NumberFormat("fr-FR");
  const nf1 = new Intl.NumberFormat("fr-FR", { maximumFractionDigits: 1 });
  const nf2 = new Intl.NumberFormat("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const dfLong = new Intl.DateTimeFormat("fr-FR", { day: "numeric", month: "long", year: "numeric" });
  const dfShort = new Intl.DateTimeFormat("fr-FR", { day: "numeric", month: "short" });

  /** 4.81e12 -> "4,81 T" ; MapleStory players read EXP in B / T. */
  function big(n) {
    if (n === null || n === undefined || Number.isNaN(n)) return "—";
    const a = Math.abs(n);
    if (a >= 1e15) return nf2.format(n / 1e15) + " Q";
    if (a >= 1e12) return nf2.format(n / 1e12) + " T";
    if (a >= 1e9) return nf2.format(n / 1e9) + " B";
    if (a >= 1e6) return nf1.format(n / 1e6) + " M";
    return nf.format(Math.round(n));
  }
  const int = (n) => (n === null || n === undefined ? "—" : nf.format(n));
  const date = (s) => (s ? dfLong.format(new Date(s + "T00:00:00Z")) : "—");
  const dshort = (s) => (s ? dfShort.format(new Date(s + "T00:00:00Z")) : "—");
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  /** Rank change: positive gap = climbed (better). */
  function rankDelta(gap) {
    if (gap === null || gap === undefined || gap === 0) return `<span class="d">stable</span>`;
    const up = gap > 0;
    return `<span class="${up ? "up" : "down"}">${up ? "▲" : "▼"} ${int(Math.abs(gap))}</span>`;
  }
  function days(n) {
    if (n === null || n === undefined) return "—";
    if (n < 1) return "< 1 jour";
    if (n < 60) return `${nf.format(Math.round(n))} jours`;
    if (n < 730) return `${nf1.format(n / 30.44)} mois`;
    return `${nf1.format(n / 365.25)} ans`;
  }

  // ------------------------------------------------------------------ theme
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const SERIES = ["--series-1", "--series-2", "--series-3", "--series-4"];
  const colorOf = (i) => css(SERIES[i % SERIES.length]);

  function applyTheme(t) {
    if (t) document.documentElement.dataset.theme = t;
    try { t ? localStorage.setItem("mt-theme", t) : null; } catch (_) { /* storage blocked */ }
  }
  try { const saved = localStorage.getItem("mt-theme"); if (saved) applyTheme(saved); } catch (_) {}
  document.getElementById("theme").addEventListener("click", () => {
    const dark = document.documentElement.dataset.theme
      ? document.documentElement.dataset.theme === "dark"
      : matchMedia("(prefers-color-scheme: dark)").matches;
    applyTheme(dark ? "light" : "dark");
    render();
  });

  // ------------------------------------------------------------------ data
  async function load() {
    const file = state.source === "demo" ? "data/demo.json" : "data/dashboard.json";
    try {
      const r = await fetch(file, { cache: "no-store" });
      if (!r.ok) throw new Error(r.status);
      state.data = await r.json();
    } catch (e) {
      state.data = { characters: [], error: `Impossible de lire ${file} (${e.message}).` };
    }
    state.data.characters.forEach((c, i) => (c._i = i));
    const names = state.data.characters.map((c) => c.name);
    if (!names.includes(state.active) && state.active !== COMPARE) state.active = names[0] || null;
    document.querySelectorAll("[data-source]").forEach((b) => b.classList.toggle("on", b.dataset.source === state.source));
    document.getElementById("demo-banner").hidden = state.source !== "demo";
    const gen = state.data.generated_at ? new Date(state.data.generated_at) : null;
    document.getElementById("updated").textContent = gen
      ? `Mis à jour le ${dfLong.format(gen)} à ${gen.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" })}`
      : "Aucune donnée";
    render();
  }

  document.querySelectorAll("[data-source]").forEach((b) =>
    b.addEventListener("click", () => {
      state.source = b.dataset.source;
      const u = new URL(location.href);
      state.source === "demo" ? u.searchParams.set("demo", "") : u.searchParams.delete("demo");
      history.replaceState(null, "", u);
      load();
    }));

  // ------------------------------------------------------------------ charts (Chart.js)
  function baseOptions({ yReverse = false, yTitle = "", yFmt = (v) => v, tip = null } = {}) {
    const text = css("--text-secondary"), grid = css("--grid");
    return {
      responsive: true, maintainAspectRatio: false, animation: { duration: 300 },
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: css("--surface-1"), titleColor: css("--text-primary"), bodyColor: css("--text-primary"),
          borderColor: css("--border"), borderWidth: 1, padding: 10, boxPadding: 4, usePointStyle: true,
          callbacks: {
            title: (items) => (items[0] ? date(items[0].raw.x) : ""),
            label: tip || ((ctx) => ` ${ctx.dataset.label} : ${yFmt(ctx.parsed.y)}`),
          },
        },
      },
      scales: {
        x: {
          type: "time", time: { unit: "day", tooltipFormat: "PP", displayFormats: { day: "d MMM", week: "d MMM", month: "MMM yy" } },
          grid: { display: false }, border: { color: grid },
          ticks: { color: text, maxRotation: 0, autoSkipPadding: 18 },
        },
        y: {
          reverse: yReverse, grid: { color: grid }, border: { display: false },
          title: { display: !!yTitle, text: yTitle, color: text },
          ticks: { color: text, callback: yFmt, maxTicksLimit: 6 },
        },
      },
    };
  }

  function mount(id, config) {
    const el = document.getElementById(id);
    if (!el) return;
    const points = config.data.datasets.reduce((n, ds) => n + ds.data.filter((p) => (p && typeof p === "object" ? p.y : p) != null).length, 0);
    if (!points) {
      el.parentElement.innerHTML = `<p class="empty">Pas encore de données — elles apparaîtront au fil des relevés.</p>`;
      return;
    }
    state.charts.push(new Chart(el, config));
  }

  const line = (label, color, points, extra = {}) => ({
    type: "line", order: 0, label, data: points, borderColor: color, backgroundColor: color, borderWidth: 2,
    pointRadius: points.length < 40 ? 3 : 0, pointHoverRadius: 5, pointBorderColor: css("--surface-1"),
    pointBorderWidth: 2, tension: 0.25, spanGaps: true, ...extra,
  });

  // ------------------------------------------------------------------ helpers
  function rolling(arr, n) {
    return arr.map((_, i) => {
      const w = arr.slice(Math.max(0, i - n + 1), i + 1).filter((v) => v !== null && v !== undefined);
      return w.length ? w.reduce((a, b) => a + b, 0) / w.length : null;
    });
  }

  function avatar(c, size = "") {
    return c.img_url
      ? `<img src="${esc(c.img_url)}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.replaceWith(Object.assign(document.createElement('span'),{className:'ph',textContent:'${esc(c.name[0])}'}))">`
      : `<span class="ph">${esc(c.name[0])}</span>`;
  }

  // ------------------------------------------------------------------ render
  function render() {
    state.charts.forEach((c) => c.destroy());
    state.charts = [];
    renderTabs();
    const view = document.getElementById("view");
    const d = state.data;
    if (!d) return;
    if (d.error || !d.characters.length) {
      view.innerHTML = `<div class="notice">${esc(d.error || "Aucun personnage en base.")}
        Lance <code>python -m tracker update</code> puis recharge la page, ou
        <button class="btn" data-go-demo>voir la démo</button></div>`;
      bindDemoButton();
      return;
    }
    if (state.active === COMPARE) return renderCompare(view);
    renderCharacter(view, d.characters.find((c) => c.name === state.active));
  }

  function bindDemoButton() {
    document.querySelectorAll("[data-go-demo]").forEach((b) =>
      b.addEventListener("click", () => document.querySelector('[data-source="demo"]').click()));
  }

  function renderTabs() {
    const nav = document.getElementById("tabs");
    const chars = state.data?.characters || [];
    nav.innerHTML = chars.map((c) => `
      <button class="tab ${c.name === state.active ? "on" : ""}" data-c="${esc(c.name)}">
        <span class="ava">${avatar(c)}</span>
        <span><b><i class="sw" style="background:${colorOf(c._i)}"></i>${esc(c.name)}</b>
        <small>Lv ${c.latest.level} · ${esc(c.job || "")}</small></span>
      </button>`).join("") + (chars.length > 1 ? `
      <button class="tab compare ${state.active === COMPARE ? "on" : ""}" data-c="${COMPARE}">
        <span class="ava">⇄</span><span><b>Comparer</b><small>${chars.length} personnages</small></span>
      </button>` : "");
    nav.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
      state.active = t.dataset.c;
      const u = new URL(location.href); u.searchParams.set("c", state.active); history.replaceState(null, "", u);
      render();
    }));
  }

  // ------------------------------------------------------------------ character view
  function renderCharacter(view, c) {
    const L = c.latest, h = c.history, color = colorOf(c._i);
    const pace = c.pace || {}, next = c.eta.next_level;
    const lastWeek = [...(c.weekly || [])].reverse().find((w) => w.culvert !== null);
    const prevWeek = lastWeek ? [...c.weekly].reverse().find((w) => w.week_start < lastWeek.week_start && w.culvert !== null) : null;
    const pct = L.exp_pct ?? 100;
    const toNext = next.exp_left;

    view.innerHTML = `
      <div class="grid g-hero">
        <section class="card">
          <div class="hero">
            <div class="portrait">${avatar(c)}</div>
            <div style="min-width:0;flex:1">
              <h2>${esc(c.name)}</h2>
              <div class="meta">${esc(c.job || "?")} · ${esc(c.world_name || "?")} · GMS ${esc((c.region || "").toUpperCase())}
                ${c.label ? `<span class="chip">${esc(c.label)}</span>` : ""}</div>
              <div class="lvl"><span class="big num">Lv ${L.level}</span><span class="pct num">${L.exp_pct === null ? "MAX" : nf2.format(pct) + " %"}</span></div>
            </div>
          </div>
          <div class="bar" role="progressbar" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"><i style="width:${Math.min(100, pct)}%"></i></div>
          <div class="bar-caption"><span>${big(L.exp)} EXP dans le niveau</span><span>reste ${big(toNext)} → Lv ${next.target}</span></div>
        </section>

        <section class="card">
          <div class="tiles">
            ${tile("EXP / jour", big(pace.reference), pace.basis || "pas encore d'historique")}
            ${tile(`Lv ${next.target} estimé`, next.date ? dshort(next.date) : "—", next.days !== null ? "dans " + days(next.days) : "rythme inconnu")}
            ${tile("EXP cette semaine", big(L.exp_week), L.rank_week ? `#${int(L.rank_week)} au classement hebdo` : "classement Nexon")}
            ${tile("Culvert", lastWeek ? int(lastWeek.culvert) : "—", lastWeek ? `sem. du ${dshort(lastWeek.week_start)}` + (prevWeek ? ` · ${deltaPct(lastWeek.culvert, prevWeek.culvert)}` : "") : "à saisir chaque semaine")}
            ${tile("Rang global", L.rank_overall ? "#" + int(L.rank_overall) : "—", rankDelta(L.rank_overall_change) + " · GMS " + esc((c.region || "").toUpperCase()))}
            ${tile("Rang monde", L.rank_world ? "#" + int(L.rank_world) : "—", rankDelta(L.rank_world_change) + " · " + esc(c.world_name || ""))}
            ${tile("Rang classe", L.rank_job ? "#" + int(L.rank_job) : "—", esc(c.job || ""))}
            ${tile("Légion", L.legion_level ? int(L.legion_level) : "—", L.raid_power ? "raid power " + big(L.raid_power) : "")}
          </div>
        </section>
      </div>

      ${h.length < 2 ? `<div class="notice">Un seul relevé pour l'instant (${date(L.snapshot_date)}). Les courbes se rempliront automatiquement chaque jour ;
        le rythme est estimé à partir du classement hebdomadaire Nexon. <button class="btn" data-go-demo>Aperçu avec la démo</button></div>` : ""}

      <div class="grid g-2 section">
        <section class="card">
          <h2>Progression du niveau</h2>
          <p class="hint">Niveau + pourcentage d'EXP (294,55 = Lv 294 à 55 %)</p>
          <div class="chart"><canvas id="ch-level"></canvas></div>
        </section>
        <section class="card">
          <h2>EXP gagnée par jour</h2>
          <div class="legend"><span style="--c:${color}">EXP / jour</span><span class="line" style="--c:${css("--text-secondary")}">moyenne glissante 7 j</span></div>
          <div class="chart"><canvas id="ch-gain"></canvas></div>
        </section>
      </div>

      <section class="card section">
        <h2>Classements</h2>
        <p class="hint">Plus haut = meilleur rang. Échelles séparées : chaque classement a sa propre population.</p>
        <div class="grid g-3">
          ${mini("Global GMS " + (c.region || "").toUpperCase(), L.rank_overall, "ch-r1")}
          ${mini("Monde " + (c.world_name || ""), L.rank_world, "ch-r2")}
          ${mini("Classe " + (c.job || ""), L.rank_job, "ch-r3")}
        </div>
      </section>

      <div class="grid g-2 section">
        <section class="card">
          <h2>Culvert & Flag Race</h2>
          <p class="hint">Saisie hebdomadaire manuelle (formulaire GitHub ou <code>python -m tracker weekly</code>)</p>
          <div class="chart"><canvas id="ch-culvert"></canvas></div>
        </section>
        <section class="card">
          <h2>Légion — raid power</h2>
          <p class="hint">Niveau de Légion actuel : <b>${int(L.legion_level)}</b></p>
          <div class="chart"><canvas id="ch-raid"></canvas></div>
        </section>
      </div>

      <div class="grid g-2 section">
        <section class="card">
          <h2>Objectifs</h2>
          <p class="hint">Projection au rythme de référence (${esc(pace.basis || "—")})</p>
          <div class="tbl-wrap"><table>
            <thead><tr><th>Objectif</th><th>EXP restante</th><th>Durée</th><th>Date estimée</th></tr></thead>
            <tbody>${c.eta.milestones.map((m) => `<tr><td>Lv ${m.target}</td><td class="num">${big(m.exp_left)}</td>
              <td class="num">${m.reached ? "atteint" : days(m.days)}</td><td class="num">${m.date ? date(m.date) : "—"}</td></tr>`).join("")}</tbody>
          </table></div>
        </section>
        <section class="card">
          <h2>Level-ups observés</h2>
          <p class="hint">Premier jour où chaque niveau apparaît dans les relevés</p>
          ${c.level_ups.length > 1 ? `<ul class="timeline">${[...c.level_ups].reverse().map((u, i, arr) => {
            const prev = arr[i + 1];
            const span = prev ? Math.round((new Date(u.date) - new Date(prev.date)) / 864e5) : null;
            return `<li><span><b>Lv ${u.level}</b>${span !== null ? ` <span class="d" style="color:var(--text-muted)">· ${span} j</span>` : ""}</span><span>${date(u.date)}</span></li>`;
          }).join("")}</ul>` : `<p class="empty">Le premier level-up apparaîtra ici.</p>`}
        </section>
      </div>

      <section class="card section">
        <div class="row-actions"><div><h2>Historique</h2><p class="hint" style="margin:0">${h.length} relevé(s) depuis le ${date(c.first_seen)}</p></div>
          <button class="btn" id="csv">Télécharger CSV</button></div>
        <div class="tbl-wrap tbl-scroll"><table>
          <thead><tr><th>Date</th><th>Niveau</th><th>EXP %</th><th>EXP gagnée</th><th>EXP / jour</th><th>Rang global</th><th>Rang monde</th><th>Rang classe</th><th>Légion</th><th>Succès</th></tr></thead>
          <tbody>${[...h].reverse().map((r) => `<tr><td>${date(r.d)}</td><td class="num">${r.lvl}</td><td class="num">${r.pct === null ? "—" : nf2.format(r.pct)}</td>
            <td class="num">${big(r.gained)}</td><td class="num">${big(r.per_day)}</td><td class="num">${int(r.r_overall)}</td>
            <td class="num">${int(r.r_world)}</td><td class="num">${int(r.r_job)}</td><td class="num">${int(r.legion)}</td><td class="num">${int(r.ach)}</td></tr>`).join("")}</tbody>
        </table></div>
      </section>`;

    bindDemoButton();
    document.getElementById("csv").addEventListener("click", () => downloadCsv(c));

    const pts = (key) => h.map((r) => ({ x: r.d, y: r[key] })).filter((p) => p.y !== null && p.y !== undefined);

    // Level progression
    mount("ch-level", { type: "line", data: { datasets: [line("Niveau", color, pts("lvl_dec"), { fill: false })] },
      options: baseOptions({ yFmt: (v) => nf2.format(v), tip: (ctx) => {
        const r = h.find((x) => x.d === ctx.raw.x);
        return ` Lv ${r.lvl} · ${r.pct === null ? "MAX" : nf2.format(r.pct) + " %"}`;
      } }) });

    // Daily EXP + 7-day rolling mean (same unit, one axis)
    const gains = h.map((r) => r.per_day);
    const roll = rolling(gains, 7);
    mount("ch-gain", { type: "bar", data: { datasets: [
      { type: "bar", order: 1, label: "EXP / jour", data: h.map((r, i) => ({ x: r.d, y: gains[i] })), backgroundColor: color,
        borderRadius: { topLeft: 4, topRight: 4 }, borderSkipped: "start", maxBarThickness: 18, categoryPercentage: .85, barPercentage: .9 },
      line("Moyenne 7 j", css("--text-secondary"), h.map((r, i) => ({ x: r.d, y: roll[i] })), { pointRadius: 0, borderDash: [] }),
    ] }, options: (() => { const o = baseOptions({ yFmt: big }); o.scales.x.offset = true; return o; })() });

    // Ranks: small multiples, reversed axis
    [["r_overall", "ch-r1"], ["r_world", "ch-r2"], ["r_job", "ch-r3"]].forEach(([k, id]) =>
      mount(id, { type: "line", data: { datasets: [line("Rang", color, pts(k))] },
        options: (() => { const o = baseOptions({ yReverse: true, yFmt: (v) => "#" + int(Math.round(v)) }); o.scales.y.ticks.maxTicksLimit = 4; return o; })() }));

    // Culvert (bars) — Flag race goes in the tooltip, never on a second axis
    const wk = (c.weekly || []).filter((w) => w.culvert !== null);
    mount("ch-culvert", { type: "bar", data: { datasets: [{
      label: "Culvert", data: wk.map((w) => ({ x: w.week_start, y: w.culvert, flag: w.flag_race })),
      backgroundColor: color, borderRadius: { topLeft: 4, topRight: 4 }, borderSkipped: "start", maxBarThickness: 26 }] },
      options: (() => {
        const o = baseOptions({ yFmt: (v) => int(v), tip: (ctx) => [` Culvert : ${int(ctx.parsed.y)}`, ` Flag Race : ${int(ctx.raw.flag)}`] });
        o.scales.x.time.unit = "week"; o.scales.x.offset = true;
        o.plugins.tooltip.callbacks.title = (it) => "Semaine du " + date(it[0].raw.x);
        return o;
      })() });

    mount("ch-raid", { type: "line", data: { datasets: [line("Raid power", color, pts("raid"))] }, options: baseOptions({ yFmt: big }) });
  }

  function tile(k, v, d) {
    return `<div class="tile"><div class="k">${esc(k)}</div><div class="v num">${v}</div><div class="d">${d || "&nbsp;"}</div></div>`;
  }
  function mini(title, value, id) {
    return `<div><div class="mini-title"><span>${esc(title)}</span><b class="num">${value ? "#" + int(value) : "—"}</b></div>
      <div class="chart sm"><canvas id="${id}"></canvas></div></div>`;
  }
  function deltaPct(a, b) {
    if (!b) return "";
    const p = (a - b) / b * 100;
    return `<span class="${p >= 0 ? "up" : "down"}">${p >= 0 ? "+" : ""}${nf1.format(p)} %</span>`;
  }

  function downloadCsv(c) {
    const cols = ["d", "lvl", "pct", "lvl_dec", "total", "gained", "per_day", "r_overall", "r_world", "r_job", "legion", "raid", "ach", "fame", "exp_week"];
    const head = ["date", "niveau", "exp_pct", "niveau_decimal", "exp_totale", "exp_gagnee", "exp_par_jour", "rang_global", "rang_monde", "rang_classe", "legion", "raid_power", "succes", "renommee", "exp_semaine"];
    const rows = [head.join(";"), ...c.history.map((r) => cols.map((k) => r[k] ?? "").join(";"))];
    const a = Object.assign(document.createElement("a"), {
      href: URL.createObjectURL(new Blob(["﻿" + rows.join("\n")], { type: "text/csv" })),
      download: `${c.name}_historique.csv`,
    });
    a.click();
    URL.revokeObjectURL(a.href);
  }

  // ------------------------------------------------------------------ compare view
  function renderCompare(view) {
    const chars = state.data.characters;
    view.innerHTML = `
      <section class="card">
        <h2>Progression comparée</h2>
        <div class="legend">${chars.map((c) => `<span class="line" style="--c:${colorOf(c._i)}">${esc(c.name)}</span>`).join("")}</div>
        <div class="chart" style="height:320px"><canvas id="cmp-level"></canvas></div>
      </section>
      <div class="grid g-2 section">
        <section class="card">
          <h2>EXP gagnée — 30 derniers jours</h2>
          <p class="hint">Somme de l'EXP gagnée sur la période</p>
          <div class="chart"><canvas id="cmp-gain"></canvas></div>
        </section>
        <section class="card">
          <h2>Culvert par semaine</h2>
          <div class="legend">${chars.map((c) => `<span style="--c:${colorOf(c._i)}">${esc(c.name)}</span>`).join("")}</div>
          <div class="chart"><canvas id="cmp-culvert"></canvas></div>
        </section>
      </div>
      <section class="card section">
        <h2>Tableau récapitulatif</h2>
        <div class="tbl-wrap"><table>
          <thead><tr><th>Personnage</th><th>Classe</th><th>Monde</th><th>Niveau</th><th>EXP %</th><th>EXP / jour</th><th>Prochain niveau</th><th>Rang global</th><th>Rang classe</th><th>Culvert</th></tr></thead>
          <tbody>${chars.map((c) => {
            const L = c.latest, w = [...(c.weekly || [])].reverse().find((x) => x.culvert !== null);
            return `<tr><td><i class="sw" style="display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px;background:${colorOf(c._i)}"></i>${esc(c.name)}</td>
              <td>${esc(c.job)}</td><td>${esc(c.world_name)}</td><td class="num">${L.level}</td><td class="num">${L.exp_pct === null ? "MAX" : nf2.format(L.exp_pct)}</td>
              <td class="num">${big(c.pace.reference)}</td><td class="num">${c.eta.next_level.date ? date(c.eta.next_level.date) : "—"}</td>
              <td class="num">${int(L.rank_overall)}</td><td class="num">${int(L.rank_job)}</td><td class="num">${w ? int(w.culvert) : "—"}</td></tr>`;
          }).join("")}</tbody>
        </table></div>
      </section>`;

    mount("cmp-level", { type: "line", data: { datasets: chars.map((c) =>
      line(c.name, colorOf(c._i), c.history.map((r) => ({ x: r.d, y: r.lvl_dec })))) },
      options: baseOptions({ yFmt: (v) => nf1.format(v) }) });

    const gained30 = chars.map((c) => {
      const end = c.history.at(-1), cutoff = new Date(new Date(end.d) - 30 * 864e5).toISOString().slice(0, 10);
      const start = c.history.find((r) => r.d >= cutoff) || end;
      return end.total - start.total;
    });
    mount("cmp-gain", { type: "bar", data: { labels: chars.map((c) => c.name), datasets: [{
      label: "EXP 30 j", data: gained30, backgroundColor: chars.map((c) => colorOf(c._i)),
      borderRadius: { topLeft: 4, topRight: 4 }, borderSkipped: "start", maxBarThickness: 56 }] },
      options: (() => {
        const o = baseOptions({ yFmt: big });
        o.scales.x = { type: "category", grid: { display: false }, ticks: { color: css("--text-secondary") } };
        o.plugins.tooltip.callbacks.title = (it) => it[0].label;
        o.plugins.tooltip.callbacks.label = (ctx) => ` ${big(ctx.parsed.y)} EXP`;
        return o;
      })() });

    mount("cmp-culvert", { type: "line", data: { datasets: chars.map((c) =>
      line(c.name, colorOf(c._i), (c.weekly || []).filter((w) => w.culvert !== null).map((w) => ({ x: w.week_start, y: w.culvert })))) },
      options: (() => { const o = baseOptions({ yFmt: int }); o.scales.x.time.unit = "week";
        o.plugins.tooltip.callbacks.title = (it) => "Semaine du " + date(it[0].raw.x); return o; })() });
  }

  // Footer link → the repository this site is served from (user.github.io/repo)
  if (location.hostname.endsWith(".github.io")) {
    const user = location.hostname.split(".")[0], repo = location.pathname.split("/").filter(Boolean)[0] || "";
    document.getElementById("repo-link").href = `https://github.com/${user}/${repo}`;
  }

  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => render());
  load();
})();
