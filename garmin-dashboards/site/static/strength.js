/* Strength: am I progressing on my lifts, and is each muscle group getting enough work?
   Sets come from the hand-written Apple Notes log (source of truth); Garmin only adds duration and HR. */
(function () {
  "use strict";
  const D = window.Dash;
  if (!D.init("strength")) return;
  const S = D.data;
  const M = S.muscle_map;
  // "All" on this page starts at the first logged session, which is years before the first Garmin day
  if (S.calendar.length && S.calendar[0].date < D.meta.first_day) D.meta.first_day = S.calendar[0].date;
  const root = document.getElementById("content");
  D.attention(root);
  D.kpis(root, S.kpis);

  let selected = null; // muscle filter
  const filterHooks = [];
  const onFilter = (fn) => { filterHooks.push(fn); fn(); };
  const setFilter = (m) => { selected = selected === m ? null : m; filterHooks.forEach((f) => f()); };
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && selected) setFilter(selected); });

  // ---------------------------------------------------------------- year stepper (‹ 2025 ›), shared by the panels that use it
  // year = null follows the date range in the top bar. "All" is too long for the week and day grids: they show one year.
  const YEARS = [...new Set(S.calendar.map((r) => r.date.slice(0, 4)))].sort();
  const RANGE_LABELS = { "6w": "6 weeks", "3m": "3 months", "12m": "12 months", all: "All years" };
  let year = null;
  const shownYear = (oneYear) => year || (oneYear && D.range === "all" ? YEARS[YEARS.length - 1] : null);
  const period = (oneYear) => {
    const y = shownYear(oneYear);
    if (!y) return { start: D.rangeStart(), end: D.meta.today };
    const end = y + "-12-31";
    return { start: y + "-01-01", end: end > D.meta.today ? D.meta.today : end };
  };
  const within = (iso, w) => iso >= w.start && iso <= w.end;
  const rangeSeg = document.getElementById("range");
  if (rangeSeg) rangeSeg.addEventListener("click", (e) => { if (e.target.closest("button")) year = null; }, true);  // before app.js redraws
  function yearStepper(p, oneYear) {
    if (!YEARS.length) return;
    const box = D.el("div", { class: "year-step", role: "group", "aria-label": "Year" });
    const prev = D.el("button", { type: "button" }, "‹"), next = D.el("button", { type: "button" }, "›");
    const label = D.el("span", { class: "label" });
    /** The year one step away, null for the top bar's range (one step after the last year), undefined if there is none. */
    const target = (dir) => {
      const y = shownYear(oneYear), last = YEARS.length - 1;
      if (!y) return dir < 0 ? YEARS[last] : undefined;
      const i = YEARS.indexOf(y) + dir;
      if (i > last) return oneYear && D.range === "all" ? undefined : null;  // "All" shows the last year here anyway
      return YEARS[i];
    };
    [[prev, -1], [next, 1]].forEach(([b, dir]) => b.addEventListener("click", () => {
      const t = target(dir);
      if (t === undefined) return;
      document.querySelectorAll(".year-step .label").forEach((l) => l.removeAttribute("aria-live"));
      label.setAttribute("aria-live", "polite");  // only the stepper in use announces the change
      year = t; D.refresh();
    }));
    box.append(prev, label, next);
    p.tools.prepend(box);
    D.onRefresh(() => {
      label.textContent = shownYear(oneYear) || RANGE_LABELS[D.range];
      [[prev, -1, "Previous year"], [next, 1, "Next"]].forEach(([b, dir, name]) => {
        const t = target(dir);
        b.setAttribute("aria-disabled", String(t === undefined));
        b.setAttribute("aria-label", t === undefined ? `${name}: none` : `${name}: ${t || RANGE_LABELS[D.range]}`);
      });
    });
  }

  const fmtSet = (r) => r.bw ? (r.weight ? `BW+${D.fmt(r.weight, 1)}×${r.reps}` : `BW×${r.reps}`)
    : r.weight === null ? `${r.reps} reps` : `${r.implements === 2 ? "2×" : ""}${D.fmt(r.weight, r.weight % 1 ? 1 : 0)}×${r.reps}`;

  // ================================================================ hero row: muscle map + progression table
  const hero = D.el("div", { class: "hero-row" });
  root.appendChild(hero);

  // ---------------------------------------------------------------- 10 muscle map
  {
    const p = D.panel(hero, { id: "musclemap", title: "Muscle map",
      caption: "Working sets per muscle. Click a region or row to filter the page; Esc clears.",
      method: "A set counts 1 for the primary mover and ½ for each secondary muscle. Hover a region for its numbers." });
    let mode = "volume", win = "7d";
    const modes = D.el("div", { class: "seg", role: "group", "aria-label": "Map mode" });
    [["volume", "Volume"], ["load", "Load"], ["recency", "Recency"]].forEach(([k, l]) => {
      const b = D.el("button", { type: "button", "aria-pressed": String(k === mode) }, l);
      b.addEventListener("click", () => { mode = k; modes.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); winSeg.hidden = k !== "volume"; draw(); });
      modes.appendChild(b);
    });
    const winSeg = D.el("div", { class: "seg", role: "group", "aria-label": "Volume window" });
    [["7d", "7 days"], ["28d", "28 d avg/wk"], ["round", "Current round"]].forEach(([k, l]) => {
      const b = D.el("button", { type: "button", "aria-pressed": String(k === win) }, l);
      b.addEventListener("click", () => { win = k; winSeg.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); draw(); });
      winSeg.appendChild(b);
    });
    const ctrl = D.el("div", { style: "display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px" });
    ctrl.appendChild(modes); ctrl.appendChild(winSeg);
    const pill = D.el("button", { type: "button", class: "filter-pill" });
    pill.addEventListener("click", () => selected && setFilter(selected));
    ctrl.appendChild(pill);
    p.body.appendChild(ctrl);

    const wrap = D.el("div", { class: "mm" });
    const fig = D.el("div", { class: "mm-figure" });
    const tpl = document.getElementById("body-svg");
    fig.innerHTML = tpl ? tpl.innerHTML : "";
    const side = D.el("div");
    const list = D.el("ul", { class: "mm-list", "aria-label": "Muscles ranked" });
    const legend = D.el("div", { class: "mm-legend" });
    const note = D.el("p", { class: "legend-note" });
    side.appendChild(list); side.appendChild(legend); side.appendChild(note);
    wrap.appendChild(fig); wrap.appendChild(side);
    p.body.appendChild(wrap);
    const svg = fig.querySelector("svg");
    if (svg) { svg.removeAttribute("width"); svg.style.width = "100%"; svg.style.maxWidth = "440px"; }
    const band = M.band;

    const legKeys = Object.keys(M.regions).filter((k) => M.regions[k].group === "legs");
    const value = (m) => (mode === "volume" ? M.volume[win][m] : mode === "load" ? M.load[m] : M.recency[m]) || 0;
    const unitTxt = () => (mode === "volume" ? (win === "28d" ? "sets/week (avg of 28 days)" : win === "round" ? `sets since ${D.dateLabel(M.round_start)} (last 3 sessions)` : "sets, last 7 days")
      : mode === "load" ? "load, last 7 days ÷ the muscle's best week in 8 weeks" : "recent-work index (1 ≈ a typical session today, halves every 3 days)");
    function color(m) {
      const c = D.colors(), v = value(m);
      if (!v) return c.seq[0];
      if (mode === "volume") {
        const hi = win === "round" ? band[1] / 2 : band[1];
        if (v > hi) return c.over;
        return c.seq[Math.min(6, 1 + Math.floor((v / hi) * 5.999))];
      }
      const x = Math.min(1, v / (mode === "recency" ? 1.5 : 1));
      return c.seq[Math.min(6, 1 + Math.floor(x * 5.999))];
    }
    function tip(m) {
      const r = M.regions[m], top = (M.top_exercises[m] || []).map(([e, v]) => `${D.esc(e)} (${D.fmt(v, 1)})`).join("<br>");
      return `<b>${D.esc(r.label)}</b><br>Sets 7 d: ${D.fmt(M.volume["7d"][m], 1)} · 28 d avg/wk: ${D.fmt(M.volume["28d"][m], 1)}` +
        `<br>Tonnage 28 d: ${D.fmt(M.tonnage_28d[m] || 0, 0)} kg` +
        `<br>Last trained: ${M.last_trained[m] ? D.dateLabel(M.last_trained[m]) : "never"}` + (top ? `<br><span class="small">Top exercises (28 d):</span><br>${top}` : "");
    }
    function draw() {
      const c = D.colors();
      fig.querySelectorAll(".region").forEach((g) => {
        const m = g.dataset.muscle;
        const isLegs = legKeys.includes(m) && M.legs_note === "leg training not started";
        g.style.fill = isLegs ? c.surface2 : color(m);
        g.classList.toggle("selected", m === selected);
        g.setAttribute("aria-label", `${M.regions[m].label}: ${D.fmt(value(m), 1)}`);
        g.setAttribute("aria-pressed", String(m === selected));
      });
      const keys = Object.keys(M.regions).sort((a, b) => value(b) - value(a));
      const max = Math.max(...keys.map(value), mode === "volume" ? (win === "round" ? band[1] / 2 : band[1]) : 1);
      list.innerHTML = "";
      keys.forEach((m) => {
        const v = value(m);
        const li = D.el("li", { tabindex: "0", role: "button", class: m === selected ? "selected" : "", "aria-pressed": String(m === selected) },
          `<span>${D.esc(M.regions[m].label)}</span><span class="bar" style="width:${(100 * v / max).toFixed(1)}%;background:${color(m)}"></span><span class="val">${D.fmt(v, mode === "volume" ? 1 : 2)}</span>`);
        li.addEventListener("click", () => setFilter(m));
        li.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setFilter(m); } });
        li.addEventListener("mousemove", (e) => D.tip.show(tip(m), e.clientX, e.clientY));
        li.addEventListener("mouseleave", () => D.tip.hide());
        list.appendChild(li);
      });
      const ramp = `linear-gradient(90deg, ${c.seq.slice(1).join(",")})`;
      legend.innerHTML = mode === "volume"
        ? `<span>0</span><span class="ramp" style="background:${ramp}"></span><span>${win === "round" ? band[1] / 2 : band[1]}</span>` +
          `<span class="sw" style="background:${c.over}"></span><span>above band</span><span class="small mm-target">Weekly target ${band[0]}–${band[1]} sets per muscle</span>`
        : `<span>low</span><span class="ramp" style="background:${ramp}"></span><span>high</span>`;
      note.innerHTML = D.esc(unitTxt()) + (M.legs_note ? `<br><b>${D.esc(D.isoDatesToLabels(M.legs_note[0].toUpperCase() + M.legs_note.slice(1)))}</b>` : "");
      pill.classList.toggle("on", !!selected);
      pill.textContent = selected ? `Filtered: ${M.regions[selected].label} ✕` : "";
    }
    fig.querySelectorAll(".region").forEach((g) => {
      const m = g.dataset.muscle;
      g.addEventListener("click", () => setFilter(m));
      g.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setFilter(m); } });
      g.addEventListener("mousemove", (e) => D.tip.show(tip(m), e.clientX, e.clientY));
      g.addEventListener("mouseleave", () => D.tip.hide());
      g.addEventListener("focus", () => { const r = g.getBoundingClientRect(); D.tip.show(tip(m), r.right, r.top); });
      g.addEventListener("blur", () => D.tip.hide());
    });
    onFilter(draw);
    D.hooks.push(draw);
  }

  // ---------------------------------------------------------------- 5 progression table
  {
    const p = D.panel(hero, { id: "progression", title: "Progression",
      caption: "Your recent top sets per lift and whether they are still moving up. Stalled lifts first.",
      method: "Top set = heaviest, then most reps, of each of the last 4 sessions. e1RM = estimated one-rep max (Epley; dumbbells per hand, pull-ups include bodyweight), Δ = change vs 4 weeks ago. " +
        "Flat = no e1RM gain across the last 3 sessions; restart = first session after 6+ weeks off; rebuilding = still below the earlier best, but each of the last 3 sessions beat the one before." });
    const tbl = D.el("div", { class: "table-wrap", style: "max-height:560px" });
    p.body.appendChild(tbl);
    const draw = () => {
      const rows = S.progression.filter((r) => !selected || r.muscles.includes(selected));
      D.table(tbl, {
        cols: [
          { key: "exercise", label: "Exercise" },
          { key: "status", label: "Status", html: true, fmt: (v) => D.chip(v) },
          { key: "last4", label: "Last 4 top sets →", wrap: true, fmt: (v) => v.map(fmtSet).join(" · ") },
          { key: "e1rm", label: "e1RM kg", num: true, fmt: (v) => D.fmt(v, 1) },
          { key: "delta_4w", label: "Δ 4 wk", num: true, html: true, fmt: (v, r) => {
            // a restart or a new lift has no meaningful 4-week change: a red −48.7 would punish a planned re-entry
            if (v === null || r.status === "restart" || r.status === "new") return '<span class="small" title="no comparable session 4 weeks ago">–</span>';
            // colour only changes of 5 % or more; while rebuilding, a drop vs 4 weeks ago is expected, so keep it grey
            const big = r.status !== "rebuilding" && Math.abs(v) >= 0.05 * Math.max(r.e1rm || 0, 1);
            return `<span style="color:var(${!big ? "--ink-2" : v > 0 ? "--good-text" : "--bad-text"})">${D.signed(v, 1)}</span>`; } },
        ],
        rows: rows.map((r) => Object.assign({ _dim: (new Date(D.meta.today) - new Date(r.last_date)) / 864e5 > 42 }, r)),
      });
    };
    onFilter(draw);
    p.panel.appendChild(D.el("p", { class: "legend-note" }, "Grayed rows: not trained in the last 6 weeks. " + D.esc(S.notes.dumbbell_convention)));
  }

  const grid = D.el("div", { class: "grid" });
  root.appendChild(grid);

  const liftTitle = (ex) => ex + (S.e1rm[ex].bodyweight ? " (incl. bodyweight)" : "") + " · kg";
  const PINNED = ["Back Squat"];  // always shown when trained in the window: legs come up once a round, so they miss the top six
  /** The lifts with an e1RM in the window, most sessions first: the top six plus PINNED, or all that train the selected muscle. */
  const liftsIn = (win) => {
    const n = (ex) => S.e1rm[ex].points.filter((x) => within(x[0], win)).length;
    const trained = Object.keys(S.e1rm).filter((ex) => n(ex)).sort((a, b) => n(b) - n(a) || a.localeCompare(b));
    return selected ? trained.filter((ex) => (M.exercise_muscles[ex] || {})[selected]) : trained.filter((ex, i) => i < 6 || PINNED.includes(ex));
  };
  /** One lift's e1RM chart: a dot per session, a line for the best of 3. */
  const e1rmOption = (ctx, ex, win, extra, dots = {}) => {
    const c = ctx.c, E = S.e1rm[ex];
    // only the period's values: older ones would stretch the y-axis although they are out of view
    const inWin = (pts) => pts.filter((x) => within(x[0], win));
    return D.base(ctx, Object.assign({
      legend: { show: false }, grid: { left: 8, right: 12, top: 30, bottom: 6, containLabel: true },
      title: { text: liftTitle(ex), left: 0, top: 0, textStyle: { fontSize: 12, fontWeight: 600, color: c.ink } },
      tooltip: { trigger: "item", backgroundColor: c.surface, borderColor: c.axis, textStyle: { color: c.ink, fontSize: 12 },
        formatter: (q) => q.seriesName === "Session" ? `<b>${D.dateLabel(q.value[0])}</b><br>e1RM ${D.fmt(q.value[1], 1)} kg<br>top set ${q.value[2] === null ? "BW" : D.fmt(q.value[2], 1) + " kg"} × ${q.value[3]}` : `${D.dateLabel(q.value[0])}: best of 3 ${D.fmt(q.value[1], 1)} kg` },
      yAxis: D.valueAxis(ctx, ""),
      series: [D.line("Best of 3", inWin(E.best3), c.s[0], { step: "end" }), D.dots("Session", inWin(E.points), c.s[0], ctx, dots)],
    }, extra));
  };

  // ---------------------------------------------------------------- 2 e1RM small multiples (+ 9 bodyweight)
  {
    const p = D.panel(grid, { id: "e1rm", title: "Estimated 1RM per lift", full: true,
      caption: "Estimated one-rep max per session for the six lifts you trained most in the period shown plus the back squat, or the lifts for the muscle selected on the map.",
      method: "Dots = best e1RM of each session (Epley), line = rolling best of the last 3 sessions; it stops where a lift paused for more than 6 weeks. " +
        `Pull-ups use bodyweight (${D.fmt(S.notes.bodyweight_kg, 1)} kg, last weigh-in) plus added load.` });
    const box = D.el("div", { style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:12px" });
    p.body.appendChild(box);
    yearStepper(p, false);
    const charts = [];
    const draw = () => {
      const win = period(false), manyYears = Date.parse(win.end) - Date.parse(win.start) > 3 * 365 * 864e5;
      charts.forEach((c) => { c.inst.dispose(); D.charts.splice(D.charts.indexOf(c), 1); });
      charts.length = 0; box.innerHTML = "";
      const list = liftsIn(win);
      if (!list.length) { D.placeholder(box, selected ? "no lift for this muscle in this period" : "no lifts logged in this period"); return; }
      list.forEach((ex) => {
        const cell = D.el("div");
        box.appendChild(cell);
        charts.push(D.chart(cell, (ctx) => e1rmOption(ctx, ex, win, {
          _aria: `e1RM trend for ${ex}`,
          xAxis: D.timeAxis(ctx, Object.assign({ min: win.start, max: win.end, splitNumber: 3 }, manyYears ? {  // small cell: few date ticks
            minInterval: 360 * 864e5, axisLabel: { color: ctx.c.muted, hideOverlap: true, fontSize: 11, formatter: "{yyyy}" } } : {})),
        }), "short"));
      });
    };
    onFilter(draw);
    D.hooks.push(draw);
    if (S.bodyweight.length >= 2) {
      const bw = D.el("div", { style: "margin-top:8px" });
      p.body.appendChild(bw);
      D.chart(bw, (ctx) => {
        const win = period(false);
        const pts = S.bodyweight.filter((x) => within(x[0], win));
        const before = S.bodyweight.filter((x) => x[0] < win.start).pop();  // the weight the period starts with: line only, no dot
        return D.base(ctx, {
          _aria: "Bodyweight entries", legend: { show: false }, grid: { left: 8, right: 12, top: 46, bottom: 6, containLabel: true },
          title: { text: `Bodyweight (${pts.length} ${pts.length === 1 ? "entry" : "entries"})`, left: 0, top: 0, textStyle: { fontSize: 12, fontWeight: 600, color: ctx.c.ink2 } },
          xAxis: D.timeAxis(ctx, { min: win.start, max: win.end }), yAxis: D.valueAxis(ctx, "kg"),
          series: [D.line("Bodyweight", [...(before && pts.length ? [{ value: [win.start, before[1]], symbol: "none" }] : []), ...pts], ctx.c.neutral, { showSymbol: true, step: "end" })],
        });
      }).el.style.height = "160px";
    }
  }

  // ---------------------------------------------------------------- 2b e1RM, all years: one wide strip per lift
  {
    const p = D.panel(grid, { id: "e1rm-all", title: "Estimated 1RM, all time", full: true,
      caption: "Every session since the first logged one, whatever the date range: your six most-trained lifts plus the back squat, or the lifts for the muscle selected on the map.",
      method: "Same numbers as above. All strips share one time axis, so the years line up; each has its own kg scale. Gaps are breaks of more than 6 weeks." });
    const box = D.el("div");
    p.body.appendChild(box);
    const win = { start: D.meta.first_day, end: D.meta.today };
    const charts = [];
    onFilter(() => {
      charts.forEach((c) => { c.inst.dispose(); D.charts.splice(D.charts.indexOf(c), 1); });
      charts.length = 0; box.innerHTML = "";
      const list = liftsIn(win);
      if (!list.length) { D.placeholder(box, "no logged lift hits this muscle"); return; }
      list.forEach((ex) => {
        const top = S.e1rm[ex].points.reduce((a, b) => (b[1] > a[1] ? b : a));
        const ch = D.chart(box, (ctx) => e1rmOption(ctx, ex, win, {
          _aria: `All-time e1RM for ${ex}, best ${D.fmt(top[1], 1)} kg on ${D.dateLabel(top[0])}`,
          title: { text: liftTitle(ex), subtext: `best ${D.fmt(top[1], 1)} on ${D.dateLabel(top[0])}`, left: 0, top: 0, itemGap: 3,
            textStyle: { fontSize: 12, fontWeight: 600, color: ctx.c.ink }, subtextStyle: { fontSize: 11, color: ctx.c.ink2 } },
          grid: { left: 34, right: 12, top: 42, bottom: 22 },  // fixed, so the strips' years line up
          xAxis: D.timeAxis(ctx, { min: win.start, max: win.end, minInterval: 360 * 864e5, splitLine: { show: true, lineStyle: { color: ctx.c.grid } },
            axisLabel: { color: ctx.c.muted, hideOverlap: true, fontSize: 11, formatter: "{yyyy}" } }),
          yAxis: D.valueAxis(ctx, "", { splitNumber: 3 }),
        }, { symbolSize: 6, itemStyle: { color: ctx.c.s[0], borderColor: ctx.c.surface, borderWidth: 1 } }));
        ch.el.style.height = "170px"; ch.inst.resize();
        charts.push(ch);
      });
    });
  }

  // ---------------------------------------------------------------- 3 weekly hard sets per muscle
  {
    const W = S.weekly_sets;
    const weeksShown = () => {
      const win = period(true);
      return W.weeks.filter((w) => w >= D.weekStart(win.start) && w <= win.end && w >= D.weekStart(W.logged_from));
    };
    const p = D.panel(grid, { id: "weeklysets", title: "Weekly sets per muscle", full: true,
      caption: `Sets per muscle per week against a ${W.band[0]}–${W.band[1]} set target: pale = below, blue = in band, orange = above.`,
      method: `Working sets per ISO week (primary 1, secondary ½). ` +
        `Logged sets start ${D.dateLabel(W.logged_from)}. An empty week has no logged sets; hover a cell or open the table for the numbers.` +
        (S.legs_note ? ` Legs: ${D.esc(D.isoDatesToLabels(S.legs_note))}.` : ""),
      table: () => {
        const weeks = weeksShown();
        return { cols: [{ key: "m", label: "Muscle" }, ...weeks.map((w) => ({ key: w, label: w.slice(5), num: true, fmt: (v) => D.fmt(v, 1) }))],
          rows: W.regions.filter((m) => !selected || m === selected).map((m) => Object.assign({ m: W.labels[m] }, Object.fromEntries(weeks.map((w) => [w, W.values[m][W.weeks.indexOf(w)]])))) };
      } });
    yearStepper(p, true);
    const ch = D.chart(p.body, (ctx) => {
      const c = ctx.c;
      const weeks = weeksShown();
      const cell = (ctx.width - 100) / Math.max(1, weeks.length);  // px per week next to the muscle names
      const roomy = cell >= 27;  // room for a number like 10.5; narrower cells show colour only
      const every = cell < 10 ? 3 : 1;  // phones: a label per quarter
      const month = (w) => new Date(w + "T00:00:00").toLocaleDateString("en-GB", { month: "short" });
      const regions = W.regions.filter((m) => !selected || m === selected).slice().reverse();
      const data = [];
      const fill = (v) => (!v ? c.seq[0] : v < W.band[0] ? c.seq[2] : v <= W.band[1] ? c.seq[5] : c.over);
      regions.forEach((m, yi) => weeks.forEach((w, xi) => {
        const v = W.values[m][W.weeks.indexOf(w)] || 0;
        data.push({ value: [xi, yi, v], label: { color: D.textOn(fill(v)) } });  // label readable on its own cell
      }));
      return {
        _aria: "Weekly working sets per muscle group", animation: false,
        grid: { left: 8, right: 16, top: 8, bottom: 44, containLabel: true },
        tooltip: { backgroundColor: c.surface, borderColor: c.axis, textStyle: { color: c.ink, fontSize: 12 },
          formatter: (q) => `${D.esc(W.labels[regions[q.value[1]]])}, week of ${D.dateLabel(weeks[q.value[0]])}: <b>${D.fmt(q.value[2], 1)} sets</b>` + (weeks[q.value[0]] === W.current_week ? " (week in progress)" : "") },
        xAxis: { type: "category", data: weeks.map((w) => w.slice(5)), axisLine: { lineStyle: { color: c.axis } }, axisTick: { show: false },
          // narrow cells: name the month at its first full week instead of every date
          axisLabel: roomy ? { color: c.muted, fontSize: 11 } : { color: c.muted, fontSize: 11, hideOverlap: true, interval: (i) => weeks[i].slice(8) <= "07" && (Number(weeks[i].slice(5, 7)) - 1) % every === 0, formatter: (v, i) => month(weeks[i]) } },
        yAxis: { type: "category", data: regions.map((m) => W.labels[m]), axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: c.ink2, fontSize: 11 } },
        visualMap: { type: "piecewise", orient: "horizontal", left: 0, bottom: 0, itemWidth: 12, itemHeight: 12, textStyle: { color: c.ink2, fontSize: 11 },
          pieces: [{ value: 0, label: "0", color: c.seq[0] }, { gt: 0, lt: W.band[0], label: `< ${W.band[0]}`, color: c.seq[2] },
            { gte: W.band[0], lte: W.band[1], label: `${W.band[0]}–${W.band[1]} (band)`, color: c.seq[5] }, { gt: W.band[1], label: `> ${W.band[1]}`, color: c.over }] },
        series: [{ type: "heatmap", data, itemStyle: { borderColor: c.surface, borderWidth: cell < 10 ? 0.5 : cell < 16 ? 1 : 2, borderRadius: cell < 10 ? 1 : 3 },
          label: { show: roomy, fontSize: 11, formatter: (q) => (q.value[2] ? D.fmt(q.value[2], q.value[2] % 1 ? 1 : 0) : "") } }],
      };
    });
    const resize = () => { const n = selected ? 1 : W.regions.length; ch.el.style.height = (60 + n * 22) + "px"; ch.inst.resize(); ch.draw(); };
    onFilter(resize);
  }

  // ---------------------------------------------------------------- 1 session calendar
  {
    const TYPES = { push: "Push", pull: "Pull", shoulders: "Shoulders", legs: "Legs", core: "Core", unlogged: "Unlogged (Garmin only)", other: "Other" };
    const typeColor = (c, t) => ({ push: c.s[0], pull: c.s[1], shoulders: c.s[2], legs: c.s[3], core: c.s[4] }[t] || c.neutral);
    const p = D.panel(grid, { id: "sessions", title: "Session calendar",
      caption: `One mark per session, coloured by split day (${S.split.join(" → ")}); gray = no sets logged in the notes.`,
      table: () => ({ cols: [{ key: "date", label: "Date" }, { key: "type", label: "Type", fmt: (v) => TYPES[v] || v }, { key: "title", label: "Note" }, { key: "min", label: "Min", num: true }, { key: "sets", label: "Sets", num: true }],
        rows: S.calendar.filter((r) => within(r.date, period(true))).reverse() }) });
    yearStepper(p, true);
    /** Split the period at month starts into as many stacked rows as it takes to keep the day cells readable. */
    const calRows = (win, width) => {
      const months = [];
      for (let d = win.start; d <= win.end;) {
        const [y, m] = d.split("-").map(Number);
        const next = m === 12 ? `${y + 1}-01-01` : `${y}-${String(m + 1).padStart(2, "0")}-01`;
        const last = D.addDays(next, -1);
        months.push([d, last < win.end ? last : win.end]);
        d = next;
      }
      const weeks = (Date.parse(win.end) - Date.parse(win.start)) / 6048e5 + 1;
      const n = Math.min(months.length, Math.max(1, Math.ceil(weeks * 11 / Math.max(1, width - 40)))), per = Math.ceil(months.length / n);
      const rows = [];
      for (let i = 0; i < months.length; i += per) rows.push([months[i][0], months[Math.min(i + per, months.length) - 1][1]]);
      return rows;
    };
    const ROW_H = 152;
    const cal = D.chart(p.body, (ctx) => {
      const c = ctx.c;
      const win = period(true), rows = calRows(win, ctx.width);
      const shown = S.calendar.filter((r) => within(r.date, win));
      const weeksIn = ([a, b]) => (Date.parse(D.weekStart(b)) - Date.parse(D.weekStart(a))) / 6048e5 + 1;
      const cellW = Math.min(24, (ctx.width - 40) / Math.max(...rows.map(weeksIn)));  // one width for all rows, so they line up
      const mark = Math.max(5, Math.min(12, cellW - 3));
      const order = ["push", "pull", "shoulders", "legs", "core", "other", "unlogged"];
      const present = order.filter((t) => shown.some((r) => r.type === t));
      return {
        _aria: "Strength sessions by type on a calendar", animation: false,
        legend: { top: 0, left: 0, icon: "roundRect", itemWidth: 12, itemHeight: 10, textStyle: { color: c.ink2, fontSize: 12 }, data: present.map((t) => TYPES[t] || t) },
        tooltip: { backgroundColor: c.surface, borderColor: c.axis, textStyle: { color: c.ink, fontSize: 12 },
          formatter: (q) => `<b>${D.dateLabel(q.value[0])}</b><br>${q.seriesName}${q.data.title ? " · " + D.esc(q.data.title) : ""}<br>${q.data.min ?? "–"} min${q.data.sets ? ", " + q.data.sets + " sets" : ""}` },
        calendar: rows.map((range, i) => ({ range, top: 48 + i * ROW_H, left: 30, cellSize: [cellW, 16], orient: "horizontal",
          itemStyle: { color: c.surface2, borderColor: c.surface, borderWidth: 2 }, splitLine: { show: false }, yearLabel: { show: false },
          dayLabel: { color: c.muted, fontSize: 11, firstDay: 1, nameMap: ["S", "M", "T", "W", "T", "F", "S"] }, monthLabel: { color: c.muted, fontSize: 11 } })),
        series: rows.flatMap((range, i) => present.map((t) => ({ type: "scatter", coordinateSystem: "calendar", calendarIndex: i, name: TYPES[t] || t, symbol: "roundRect", symbolSize: mark,
          itemStyle: { color: typeColor(c, t) },
          data: shown.filter((r) => r.type === t && r.date >= range[0] && r.date <= range[1]).map((r) => ({ value: [r.date, 1], title: r.title, min: r.min, sets: r.sets })) }))),
      };
    });
    // the height follows the number of rows (narrow screens stack the year)
    const fit = () => {
      const h = 16 + calRows(period(true), cal.el.clientWidth).length * ROW_H + "px";
      if (cal.el.style.height !== h) { cal.el.style.height = h; cal.inst.resize(); }
    };
    D.onRefresh(fit);
    window.addEventListener("resize", fit);
  }

  // ---------------------------------------------------------------- 4 push / pull balance
  {
    const B = S.balance;
    const p = D.panel(grid, { id: "balance", title: "Push / pull balance",
      caption: "Pressing sets ÷ pulling sets over a rolling 4 weeks (isolation work excluded). 1.0 = balanced; above 1 = more pushing than pulling.",
      table: () => ({ cols: [{ key: "w", label: "Week of" }, { key: "push", label: "Push sets", num: true }, { key: "pull", label: "Pull sets", num: true }, { key: "r", label: "Ratio (4 wk)", num: true, fmt: (v) => D.fmt(v, 2) }],
        rows: B.weeks.map((w, i) => ({ w, push: B.push[i], pull: B.pull[i], r: B.ratio[i] })).filter((r) => r.r !== null && r.w >= D.weekStart(D.rangeStart())).reverse() }) });
    D.chart(p.body, (ctx) => D.base(ctx, {
      _aria: "Push to pull ratio", legend: { show: false },
      xAxis: D.timeAxis(ctx), yAxis: D.valueAxis(ctx, "push ÷ pull", { min: 0, scale: false }),
      tooltip: Object.assign(D.base(ctx).tooltip, { formatter: D.tooltipFormatter((v) => D.fmt(v, 2)) }),
      series: [D.line("Push/pull ratio", B.weeks.map((w, i) => [w, B.ratio[i]]).filter((x) => x[0] >= D.weekStart(ctx.start)), ctx.c.s[0], { showSymbol: true, symbolSize: 6,
        markLine: { silent: true, symbol: "none", lineStyle: { color: ctx.c.ink2, width: 1, type: "solid" }, label: { formatter: "balanced", color: ctx.c.ink2, position: "insideEndTop" }, data: [{ yAxis: 1 }] } })],
    }), "short");
  }

  // ---------------------------------------------------------------- 6 PR board
  {
    const p = D.panel(grid, { id: "prs", title: "Personal records",
      caption: "All-time and last-90-day bests per exercise.",
      method: "Heaviest working weight (per hand for dumbbells, added load for pull-ups), the reps achieved at that weight, and the best e1RM." });
    const tbl = D.el("div", { class: "table-wrap" });
    p.body.appendChild(tbl);
    const w = (v, r) => (r.bodyweight ? (v ? "BW+" + D.fmt(v, 1) : "BW") : (v === null || v === undefined ? "–" : D.fmt(v, 1)));
    onFilter(() => D.table(tbl, {
      cols: [{ key: "exercise", label: "Exercise" },
        { key: "aw", label: "Heaviest", num: true, fmt: (v, r) => w(r.all.heaviest, r) + (r.all.reps_at_heaviest ? " × " + r.all.reps_at_heaviest : "") },
        { key: "ae", label: "Best e1RM", num: true, fmt: (v, r) => D.fmt(r.all.e1rm, 1) },
        { key: "ad", label: "on", fmt: (v, r) => r.all.e1rm_date || "–" },
        { key: "nw", label: "90 d heaviest", num: true, fmt: (v, r) => (!r.d90.reps_at_heaviest ? "–" : w(r.d90.heaviest, r) + " × " + r.d90.reps_at_heaviest) },
        { key: "ne", label: "90 d e1RM", num: true, fmt: (v, r) => D.fmt(r.d90.e1rm, 1) }],
      rows: S.prs.filter((r) => !selected || (M.exercise_muscles[r.exercise] || {})[selected]).sort((a, b) => (b.all.e1rm || 0) - (a.all.e1rm || 0)),
    }));
  }

  // ---------------------------------------------------------------- 7 session load & density
  {
    const Dn = S.density;
    const p = D.panel(grid, { id: "density", title: "Session load and density",
      caption: "Total weight moved per week; the table adds each session's duration, heart rate and pace.",
      method: "Tonnage = Σ weight × reps of working sets (dumbbells per hand, pull-ups with bodyweight). Duration and average HR come from Garmin.",
      table: () => ({ cols: [{ key: "date", label: "Date" }, { key: "type", label: "Type" }, { key: "min", label: "Min", num: true }, { key: "avg_hr", label: "Avg HR", num: true },
        { key: "sets", label: "Sets", num: true }, { key: "sets_per_hour", label: "Sets/h", num: true }, { key: "tonnage", label: "Tonnage kg", num: true, fmt: (v) => D.fmt(v, 0) }],
        rows: Dn.sessions.filter((r) => D.inRange(r.date)).reverse() }) });
    D.chart(p.body, (ctx) => D.base(ctx, {
      _aria: "Weekly tonnage", legend: { show: false },
      xAxis: D.timeAxis(ctx, { min: D.weekAxisMin(ctx.start) }), yAxis: D.valueAxis(ctx, "kg per week", { min: 0, scale: false }),
      tooltip: Object.assign(D.base(ctx).tooltip, { formatter: D.tooltipFormatter((v) => D.fmt(v, 0) + " kg") }),
      series: [D.bar("Tonnage", D.weekData(Dn.weeks, Dn.tonnage, S.weekly_sets.current_week, ctx).filter((x) => (Array.isArray(x) ? x[1] : x.value[1])), ctx.c.s[0], { barMaxWidth: 16 })],
    }), "short");
  }

  if (S.unmapped && S.unmapped.length) {
    root.appendChild(D.el("p", { class: "legend-note" }, "Unmapped exercises (no muscle data): " + D.esc(S.unmapped.join(", ")) + " · run make review-exercises"));
  }
  D.arrange(root, [
    { id: "g-now", title: "This week", intro: "Which muscles got work, and which lifts are moving.", layout: "hero-row", ids: ["musclemap", "progression"] },
    { id: "g-trend", title: "Lifts over time", ids: ["e1rm", "e1rm-all", "weeklysets"] },
    { id: "g-routine", title: "Routine and balance", ids: ["sessions", "balance"] },
  ], ["prs", "density"]);
})();
