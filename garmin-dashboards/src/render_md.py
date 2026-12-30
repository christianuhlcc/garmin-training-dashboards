"""Markdown twin of every dashboard page (build/site/<page>.md), for LLMs and agents.

Written by build_site from the same payloads the pages render (build/data/<page>.json), so the numbers are the
ones on screen. Charts become short recent tables, never full series: each file stays small (well under 30 KB).

    python -m src.render_md        # (re)write build/site/*.md from build/data/*.json
"""

from __future__ import annotations

import json
import sys

from src.adapters.source import PROJECT

DATA = PROJECT / "build" / "data"
OUT = PROJECT / "build" / "site"

# Status words as the pages show them (site/static/app.js D.STATUS; tested to stay in sync).
STATUS = {
    "in_range": "In range", "watch": "Watch", "out_of_range": "Out of range", "no_baseline": "No baseline yet",
    "no_data": "No data", "progressing": "Progressing", "flat": "Flat", "regressing": "Regressing", "new": "New",
    "restart": "Restart", "rebuilding": "Rebuilding", "no e1RM": "No e1RM",
}
FACTOR = {"ok": "OK", "caution": "Caution", "poor": "Poor"}  # readiness factors (site/static/index.js)
WEEKS = 8  # recent weeks shown for weekly charts
DAYS = 14  # recent days shown for daily charts
MAX_BYTES = 30_000  # upper limit per file


# ------------------------------------------------------------------------------------------- helpers

def cell(v) -> str:
    """One table cell: None -> '–' (as on the pages), no pipes or line breaks."""
    if v is None or v == "":
        return "–"
    if isinstance(v, float):
        v = f"{v:.1f}".rstrip("0").rstrip(".") if abs(v) < 1000 else f"{v:.0f}"
    return str(v).replace("|", "/").replace("\r", " ").replace("\n", " ").strip()


def fmt(v, digits: int = 1, unit: str = "") -> str:
    if v is None:
        return "–"
    s = f"{v:.{digits}f}" if isinstance(v, (int, float)) else str(v)
    return f"{s} {unit}".strip() if unit else s


def signed(v, digits: int = 1) -> str:
    return "–" if v is None else f"{v:+.{digits}f}"


def table(cols: list[str], rows: list[list]) -> str:
    if not rows:
        return "_no data_\n"
    out = ["| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    out += ["| " + " | ".join(cell(v) for v in r) + " |" for r in rows]
    return "\n".join(out) + "\n"


def header(page: str, title: str, question: str, meta: dict | None, window: str) -> str:
    m = meta or {}
    stale = " **(stale: data is older than expected)**" if m.get("stale") else ""
    return (f"# {title}\n\n_{question}_\n\n"
            f"- Page: `{page}.html` (this file is its text version, built from the same data)\n"
            f"- Data through: {m.get('data_through', '–')}{stale} · generated {m.get('generated_at', '–')} · today {m.get('today', '–')}\n"
            f"- Window: {window}\n\n")


def illness_lines(meta: dict | None, first: str = "", last: str = "9999") -> str:
    """The illness log as a list, newest first, for entries that overlap first..last."""
    return "".join(f"- {i['start']} – {i['end'] or 'now'}: {i['kind']}" + (f" ({i['note']})" if i.get("note") else "") + "\n"
                   for i in reversed((meta or {}).get("illnesses") or []) if i["start"] <= last and (i["end"] or "9999") >= first)


def last_points(series, n: int = DAYS) -> dict:
    """[[date, value], ...] -> {date: value} for the last n points."""
    return {d: v for d, v, *_ in (series or [])[-n:]}


def kpis(k: list[dict]) -> str:
    rows = [[x["label"], f"{cell(x['value'])} {x.get('unit') or ''}".strip(),
             (signed(x["delta"]) + " " if x.get("delta") is not None else "") + (x.get("delta_label") or ""), x.get("note")]
            for x in k]
    return table(["KPI", "Value", "Change / context", "Note"], rows)


def fmt_set(r: dict) -> str:
    """Same as fmtSet in site/static/strength.js."""
    w = r.get("weight")
    if r.get("bw"):
        return f"BW+{fmt(w)}×{r['reps']}" if w else f"BW×{r['reps']}"
    if w is None:
        return f"{r['reps']} reps"
    return f"{'2×' if r.get('implements') == 2 else ''}{fmt(w, 1 if w % 1 else 0)}×{r['reps']}"


def workout_table(w: dict) -> str:
    """The next workout (metrics/next_workout.build), full and light version side by side."""
    rows = [[x["exercise"], x["target"], f"{x['last']['text']} ({x['last']['date']})" if x.get("last") else None,
             x["reason"], x.get("note"), x["light"]["target"]] for x in w["exercises"]]
    return (f"Suggested: **{w['variant']} version**. Weights are per dumbbell (2× = a pair); last time = sets at the top weight.\n\n"
            + table(["Exercise", "Target", "Last time", "Why", "Note", "Light version"], rows))


def readiness(rd: dict | None) -> str:
    if not rd:
        return "_no readiness data_\n"
    done = rd.get("done")
    out = [f"**{'Today' if rd.get('is_today') else 'Based on the night to ' + str(rd.get('date'))}: "
           f"{'Done' if done else rd.get('label')}** — {done['summary'] + ' ' + done['text'] if done else rd.get('text')}\n"]
    if rd.get("reason"):
        out.append(f"\n{rd['reason']}\n")
    out.append("\n" + table(["Factor", "Status", "Value", "Detail"],
                            [[f["label"], FACTOR.get(f["status"], f["status"]), f.get("value"), f.get("detail")]
                             for f in rd.get("factors") or []]))
    p = rd.get("plan")
    if p:
        out.append(f"\n**Next session: {p.get('title')}** ({p.get('targets')}; {p.get('since')}). {p.get('action')}"
                   + (f" {p['hint']}" if p.get("hint") else "") + "\n")
        if p.get("muscles"):
            out.append(f"\nTarget muscles: {', '.join(p['muscles'] + (p.get('holds') or []))}\n")
        if p.get("workout"):
            out.append("\n" + workout_table(p["workout"]))
    if rd.get("need_why"):
        out.append(f"\nLast night's sleep need (Garmin): {rd['need_why']}\n")
    return "".join(out)


# ------------------------------------------------------------------------------------------- pages

def render_index(d: dict, title: str, question: str) -> str:
    a, s, rd = d.get("attention") or {}, d.get("strength") or {}, (d.get("health") or {}).get("readiness")
    out = [header("index", title, question, d.get("meta"), f"now, plus the last {len((d.get('weekly') or {}).get('weeks', []))} weeks")]
    out.append("## Readiness\n\n" + readiness(rd) + "\n")
    out.append("## What needs attention\n\n" + (a.get("sentence") or "") + "\n\n")
    for i in a.get("items") or []:
        out.append(f"- **{i['title']}** ({i['area']}) — {i.get('detail') or ''}\n")
    if a.get("ok"):
        out.append(f"\nOn track: {', '.join(a['ok'])}\n")
    out.append("\n" + table(["Area", "Status", "Summary", "Facts"],
                            [[x["title"], STATUS.get(x["status"], x["status"]), x.get("line"), x.get("facts")]
                             for x in a.get("areas") or []]))
    out.append(f"\n## Strength split\n\nSplit: {' → '.join(s.get('split') or [])} · {s.get('sessions_week')} of "
               f"{s.get('target_sessions')} sessions this week · {s.get('hard_sets7')} hard sets in 7 days · "
               f"streak {s.get('streak')} week(s) with a full round\n\n")
    out.append(table(["Split day", "Last session"], [[t, v] for t, v in (s.get("last_by_type") or {}).items()]))
    w = d.get("weekly") or {}
    unit = w.get("load_unit", "")
    out.append("\n## Weekly summary\n\n" + table(
        ["Week", "Cycling h", "Rides", f"Load ({unit})", "Sessions", "Hard sets", "HRV ms", "Resting HR", "Sleep h", "Sleep score", "Stress"],
        [[x["week"] + (" (current)" if x.get("current") else ""), x.get("cycling_h"), x.get("rides"), x.get("load"), x.get("sessions"),
          x.get("hard_sets"), x.get("hrv"), x.get("rhr"), x.get("sleep_h"), x.get("sleep_score"), x.get("stress")]
         for x in reversed(w.get("weeks") or [])]))
    lr = d.get("last_review")
    if lr:
        out.append(f"\nLatest weekly review: {lr['week']} ({lr['start']} – {lr['end']}), see `reviews.md`.\n")
    return "".join(out)


def render_strength(d: dict, title: str, question: str) -> str:
    ws = d.get("weekly_sets") or {}
    out = [header("strength", title, question, d.get("meta"),
                  f"progression = last 4 sessions per lift; weekly sets = last {WEEKS} weeks; sessions = last 28 days")]
    out.append("## Key numbers\n\n" + kpis(d.get("kpis") or []))
    out.append("\n## Progression\n\nStatus from the trend e1RM (Epley; dumbbells per hand, pull-ups include bodyweight). "
               "Flat = no gain across the last 3 sessions; restart = first session after 6+ weeks off; rebuilding = still "
               "below the earlier best, but each of the last 3 sessions beat the one before. Δ 4 wk = e1RM change vs 4 weeks ago.\n\n")
    out.append(table(["Exercise", "Status", "Last 4 top sets (oldest → newest)", "e1RM kg", "Δ 4 wk", "Last session", "Sessions"],
                     [[p["exercise"], STATUS.get(p["status"], p["status"]), " · ".join(fmt_set(r) for r in p.get("last4") or []),
                       p.get("e1rm"), None if p["status"] in ("restart", "new") else signed(p.get("delta_4w")),
                       p.get("last_date"), p.get("sessions")] for p in d.get("progression") or []]))
    labels, vals, weeks = ws.get("labels") or {}, ws.get("values") or {}, (ws.get("weeks") or [])[-WEEKS:]
    band = ws.get("band") or [None, None]
    out.append(f"\n## Weekly sets per muscle\n\nHard (working) sets per week; secondary movers count 0.5. Reference band "
               f"{band[0]}–{band[1]} sets/week. Current week {ws.get('current_week')} is still running.\n\n")
    out.append(table(["Muscle"] + weeks, [[labels.get(m, m)] + list((vals.get(m) or [])[-WEEKS:]) for m in ws.get("regions") or labels]))
    mm = d.get("muscle_map") or {}
    vol = mm.get("volume") or {}
    regions = mm.get("regions") or {}
    rlabel = lambda m: (regions.get(m) or {}).get("label", labels.get(m, m)) if isinstance(regions, dict) else labels.get(m, m)  # noqa: E731
    out.append(f"\n## Muscle map\n\nSets in the last 7 days, average sets per week over 28 days, and sets in the current round (since {mm.get('round_start')}).\n\n")
    out.append(table(["Muscle", "Sets 7 d", "28 d avg/wk", "Round", "Last primary work", "Top exercises (sets, 28 d)"],
                     [[rlabel(m), (vol.get("7d") or {}).get(m), (vol.get("28d") or {}).get(m), (vol.get("round") or {}).get(m),
                       (mm.get("last_trained") or {}).get(m),
                       ", ".join(f"{e} {cell(n)}" for e, n in (mm.get("top_exercises") or {}).get(m, []))]
                      for m in (ws.get("regions") or labels)]))
    if mm.get("legs_note") or d.get("legs_note"):
        out.append(f"\nLegs: {mm.get('legs_note') or d.get('legs_note')}\n")
    cal = [c for c in d.get("calendar") or [] if c["date"] >= _days_before(d, 28)]
    out.append("\n## Sessions, last 28 days\n\n" + table(["Date", "Split day", "Note title", "Minutes", "Sets"],
                                                          [[c["date"], c.get("type"), c.get("title"), c.get("min"), c.get("sets")] for c in reversed(cal)]))
    prs = [p for p in d.get("prs") or [] if (p.get("d90") or {}).get("e1rm") is not None]
    out.append("\n## Personal records (lifts trained in the last 90 days)\n\n" + table(
        ["Exercise", "Best e1RM", "Date", "Heaviest", "90-d best e1RM", "90-d heaviest"],
        [[p["exercise"], (p.get("all") or {}).get("e1rm"), (p.get("all") or {}).get("e1rm_date"), (p.get("all") or {}).get("heaviest"),
          p["d90"].get("e1rm"), p["d90"].get("heaviest")] for p in prs]))
    n = d.get("notes") or {}
    bw = d.get("bodyweight") or []
    out.append(f"\n## Notes\n\n- {n.get('dumbbell_convention', '')}\n- Body weight used for bodyweight lifts: {n.get('bodyweight_kg')} kg"
               + (f" (latest entry {bw[-1][0]})" if bw else "") + f"\n- Garmin strength sessions without a note entry: {n.get('unlogged_sessions')}\n")
    if d.get("unmapped"):
        out.append(f"- Exercises without a muscle mapping: {', '.join(d['unmapped'])}\n")
    return "".join(out)


def render_health(d: dict, title: str, question: str) -> str:
    out = [header("health", title, question, d.get("meta"), f"current values vs personal baseline; daily table = last {DAYS} days")]
    out.append("## Status\n\n" + (d.get("sentence") or "") + "\n\n")
    out.append(table(["Metric", "Latest", "Date", "7-day avg", "Baseline ± SD", "z", "Status"],
                     [[h["label"], fmt(h.get("value"), h.get("digits", 1), h.get("unit") or ""), h.get("date"),
                       fmt(h.get("avg7"), h.get("digits", 1)),
                       f"{fmt(h.get('baseline'), h.get('digits', 1))} ± {fmt(h.get('sd'), h.get('digits', 1))}" if h.get("baseline") is not None else None,
                       h.get("z"), STATUS.get(h.get("status"), h.get("status"))] for h in d.get("header") or []]))
    if d.get("readiness"):
        out.append("\n## Readiness\n\n" + readiness(d["readiness"]))
    sl, st = d.get("sleep") or {}, d.get("stress") or {}
    hrv, rhr = last_points((d.get("hrv") or {}).get("value")), last_points((d.get("rhr") or {}).get("value"))
    deep, light, rem = last_points(sl.get("deep")), last_points(sl.get("light")), last_points(sl.get("rem"))
    score, stress, bb = last_points(sl.get("score")), last_points(st.get("stress")), last_points(st.get("bb_max"))
    need = d.get("sleep_need") or {}
    nd, sn = last_points(need.get("need")), last_points(need.get("sleep"))
    days = sorted(set(hrv) | set(rhr) | set(score) | set(stress))[-DAYS:]
    tot = lambda day: sum(v for v in (deep.get(day), light.get(day), rem.get(day)) if v is not None) or None  # noqa: E731
    out.append(f"\n## Last {DAYS} days\n\nSleep belongs to the morning it ends.\n\n" + table(
        ["Date", "HRV ms", "Resting HR", "Sleep h", "Need h", "Sleep score", "Stress avg", "Body battery max"],
        [[day, hrv.get(day), rhr.get(day), sn.get(day) or tot(day), nd.get(day), score.get(day), stress.get(day), bb.get(day)]
         for day in reversed(days)]))
    lt = need.get("latest") or {}
    if lt:
        out.append(f"\n## Sleep need and debt\n\nLast night ({lt.get('date')}): {fmt(lt.get('sleep_h'), 2)} h slept vs "
                   f"{fmt(lt.get('need_h'), 2)} h need (usual {fmt(lt.get('base_h'), 2)} h). Sleep debt over the last "
                   f"{need.get('debt_nights')} nights: {fmt(lt.get('debt_h'), 2)} h (naps counted). {lt.get('why') or ''}\n")
    rg = d.get("regularity") or {}
    if rg:
        wd, we = rg.get("weekday") or {}, rg.get("weekend") or {}
        out.append(f"\n## Sleep regularity\n\nWeekdays {_clock(wd.get('bed'))} → {_clock(wd.get('wake'))} ({fmt(wd.get('sleep_h'))} h), "
                   f"weekends {_clock(we.get('bed'))} → {_clock(we.get('wake'))} ({fmt(we.get('sleep_h'))} h); "
                   f"sleep midpoint varies by {cell(rg.get('sd14'))} min (SD, last 14 nights).\n")
    w = d.get("weight") or {}
    pts = sorted([[p[0], p[1], "Garmin"] for p in w.get("points") or []] + [[p[0], p[1], "Note"] for p in w.get("points_note") or []])
    out.append(f"\n## Weight\n\n{w.get('n', 0)} entries; trend (EMA) rate "
               f"{signed(w.get('rate_per_week'), 2)} kg/week" + (" (fewer than 8 entries: not meaningful yet)" if (w.get("n") or 0) < 8 else "")
               + ".\n\n" + table(["Date", "kg", "Source"], list(reversed(pts[-10:]))))
    vo = d.get("vo2max") or {}
    out.append("\n## VO2 max (latest)\n\n" + table(["Kind", "Date", "VO2 max"],
                                                   [[k, v[-1][0], v[-1][1]] for k, v in vo.items() if v]))
    act = d.get("activity") or {}
    aw = (act.get("weeks") or [])[-WEEKS:]
    out.append(f"\n## Activity, last {WEEKS} weeks\n\nIntensity minutes reference: {act.get('im_reference')}/week.\n\n" + table(
        ["Week", "Steps/day", "Intensity min"],
        [[wk, s, im] for wk, s, im in reversed(list(zip(aw, (act.get("steps") or [])[-WEEKS:], (act.get("im") or [])[-WEEKS:])))]))
    lr = (d.get("load_recovery") or {})
    if lr.get("bins", {}).get("finding"):
        out.append(f"\n## Load vs recovery\n\n{lr['bins']['finding']}\n")
    strain = (d.get("strain") or {}).get("days") or []
    out.append(f"\n## Strain pattern days\n\nDays with resting HR up, HRV down and respiration up together: "
               f"{', '.join(strain[-5:]) if strain else 'none'}" + (f" ({len(strain)} in total)" if strain else "") + "\n")
    out.append("\n## Illness\n\nFrom the note \"Krank <year>\"; shaded in the charts, no effect on any number.\n\n"
               + (illness_lines(d.get("meta")) or "none logged\n"))
    wkd = d.get("weekday") or {}
    if wkd.get("labels"):
        out.append("\n## By weekday\n\n" + table(["Weekday", "Stress", "Sleep h", "HRV ms"],
                                                 [list(r) for r in zip(wkd["labels"], wkd.get("stress") or [], wkd.get("sleep_h") or [], wkd.get("hrv") or [])]))
    return "".join(out)


def render_cycling(d: dict, title: str, question: str) -> str:
    out = [header("cycling", title, question, d.get("meta"), f"weekly tables = last {WEEKS} weeks; records = all time")]
    out.append("## Key numbers\n\n" + kpis(d.get("kpis") or []))
    v = d.get("volume") or {}
    types, weeks = v.get("types") or [], (v.get("weeks") or [])[-WEEKS:]
    hours = (v.get("series") or {}).get("hours") or {}
    km = (v.get("series") or {}).get("km") or {}
    rows = []
    for i, wk in enumerate(weeks):
        j = len(v["weeks"]) - len(weeks) + i
        rows.append([wk] + [(hours.get(t) or [None] * (j + 1))[j] for t in types]
                    + [sum((km.get(t) or [0] * (j + 1))[j] or 0 for t in types)])
    out.append(f"\n## Volume, last {WEEKS} weeks (hours by ride type)\n\nCurrent week {v.get('current_week')} is still running.\n\n"
               + table(["Week"] + types + ["Total km"], list(reversed(rows))))
    er = d.get("effort_range") or {}
    cur = er.get("current") or {}
    out.append(f"\n## Weekly load vs recent range ({er.get('unit')})\n\nThis week {cur.get('week')}: load {cell(cur.get('load'))}, "
               f"usual range {cell(cur.get('lo'))}–{cell(cur.get('hi'))}." + (f" Flag: {er['flag']}." if er.get("flag") else "") + "\n\n"
               + table(["Week", "Load", "Range low", "Range high"],
                       [[x["week"], x.get("load"), x.get("lo"), x.get("hi")] for x in reversed((er.get("weeks") or [])[-WEEKS:])]))
    it = d.get("intensity") or {}
    if it:
        z = it.get("last28") if it.get("last28") and it["last28"][0] is not None else it.get("all_time")
        out.append(f"\n## Intensity distribution ({it.get('source') or 'strap rides'})\n\n"
                   f"{'Last 28 days' if z is it.get('last28') else 'All strap rides'} ({cell(it.get('last28_hours'))} h): "
                   f"easy {cell(z[0] if z else None)} % · grey {cell(z[1] if z else None)} % · hard {cell(z[2] if z else None)} % "
                   f"(reference {'/'.join(str(x) for x in it.get('reference') or [])}).\n")
    p = d.get("power") or {}
    if p.get("enabled"):
        out.append(f"\n## Power\n\neFTP {cell(p.get('eftp_now'))} W ({p.get('eftp_basis')}"
                   + (", lower bound" if p.get("eftp_lower_bound") else "") + f"), {cell(p.get('wkg_now'))} W/kg at "
                   f"{cell(p.get('weight_kg'))} kg; goal {cell(p.get('ftp_goal'))} W.\n\n"
                   + table(["Duration", "Best W", "W/kg", "Date"], [[b["label"], b.get("w"), b.get("wkg"), b.get("date")] for b in p.get("best") or []]))
    be = d.get("best_efforts") or {}
    out.append("\n## Best efforts (speed, all time)\n\n" + table(
        ["Distance km", "Time", "km/h", "Date", "Ride"],
        [[k, _mmss(x.get("time_s")), x.get("kmh"), x.get("date"), x.get("name")] for k, x in (be.get("prs") or {}).items() if x]))
    rec = be.get("records") or {}
    if rec:
        r = lambda k, unit: (lambda x: f"{cell(x.get('value'))} {unit} ({x.get('date')}, {cell(x.get('name'))})" if isinstance(x, dict) else f"{cell(x)} {unit}")(rec.get(k))  # noqa: E731
        out.append(f"\nRecords: longest ride {r('longest_km', 'km')}; longest by time {r('longest_min', 'min')}; biggest climb {r('climb_m', 'm')}.\n")
    segs = d.get("segments") or []
    if segs:
        out.append("\n## Segments\n\n" + table(["Segment", "km", "Efforts", "Best", "Latest", "Median"],
                                               [[s["name"], s.get("km"), s.get("n"), _effort(s.get("pr")), _effort(s.get("latest")), _mmss(s.get("median_s"))]
                                                for s in segs]))
    lr = d.get("long_rides") or {}
    out.append(f"\n## Long rides (≥ {lr.get('min_minutes')} min), latest 10\n\nDays since the last long ride: {lr.get('days_since_long')}.\n\n"
               + table(["Date", "Ride", "Min", "km", "Elev m", "Avg HR", "Decoupling %", "NP W"],
                       [[r["date"], r.get("name"), r.get("min"), r.get("km"), r.get("elev"), r.get("avg_hr"), r.get("decoupling"), r.get("np")]
                        for r in sorted(lr.get("table") or [], key=lambda r: r["date"], reverse=True)[:10]]))
    yoy = d.get("yoy") or {}
    if yoy:
        out.append("\n## Year totals\n\n" + table(["Year", "Hours (to date)", "km (to date)"], [[y, _last(x.get("hours")), _last(x.get("km"))] for y, x in yoy.items()]))
    return "".join(out)


def render_reviews(d: dict, title: str, question: str) -> str:
    out = [header("reviews", title, question, d.get("meta"), "every stored weekly review, newest first")]
    for r in d.get("reviews") or []:
        rv = r.get("review") or {}
        out.append(f"## {r['week']} ({r['start']} – {r['end']})\n\n**{rv.get('headline', '')}**\n\n{rv.get('summary', '')}\n\n")
        if rv.get("ratings"):
            out.append(table(["Area", "Rating", "Reason"], [[x.get("area"), x.get("rating"), x.get("reason")] for x in rv["ratings"]]) + "\n")
        for key, label in (("highlights", "Highlights"), ("concerns", "Concerns")):
            if rv.get(key):
                out.append(f"{label}:\n\n" + "".join(f"- {_text(x)}\n" for x in rv[key]) + "\n")
        if rv.get("recommendations"):
            out.append("Recommendations:\n\n" + "".join(f"{i}. {x.get('action')} — {x.get('why')}\n" for i, x in enumerate(rv["recommendations"], 1)) + "\n")
        if rv.get("confidence"):
            out.append(f"Confidence: {_text(rv['confidence'])}\n\n")
        out.append(f"_Generated {r.get('generated_at')} by {r.get('model')}._\n\n")
    return "".join(out)


def render_map(d: dict, title: str, question: str) -> str:
    rides = d.get("rides") or []
    by_type: dict = {}
    for r in rides:
        by_type[r.get("t")] = by_type.get(r.get("t"), 0) + 1
    dates = sorted(r["d"] for r in rides if r.get("d"))
    out = [header("map", title, question, d.get("meta"), "all rides with GPS")]
    out.append(f"The map draws {len(rides)} GPS rides" + (f" from {dates[0]} to {dates[-1]}" if dates else "")
               + f"; {d.get('n_indoor_skipped', 0)} indoor rides have no track. Tracks are not included here.\n\n")
    out.append(table(["Ride type", "Rides"], sorted(([t, n] for t, n in by_type.items()), key=lambda x: -x[1])))
    return "".join(out)


RENDER = {"index": render_index, "strength": render_strength, "health": render_health, "cycling": render_cycling,
          "reviews": render_reviews, "map": render_map}


# ------------------------------------------------------------------------------------------- small formatters

def _days_before(d: dict, n: int) -> str:
    from datetime import date, timedelta
    t = (d.get("meta") or {}).get("today")
    return (date.fromisoformat(t) - timedelta(days=n)).isoformat() if t else ""


def _clock(m) -> str:
    """Minutes after midnight (negative = evening before) -> HH:MM, as D.clock in site/static/app.js."""
    if m is None:
        return "–"
    x = round(m) % 1440
    return f"{x // 60:02d}:{x % 60:02d}"


def _mmss(s) -> str | None:
    if s is None:
        return None
    s = int(round(s))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def _effort(e) -> str | None:
    return None if not e else f"{_mmss(e.get('time_s'))} ({e.get('date')})"


def _last(x):
    """Last value of a cumulative series ([[day_of_year, total], ...]) or a plain list."""
    v = x[-1] if isinstance(x, list) and x else x
    return v[-1] if isinstance(v, list) and v else v


def _text(x) -> str:
    if isinstance(x, dict):
        return " — ".join(str(v) for v in x.values() if v)
    return str(x)


def _top(r: dict | None, with_date: bool = False) -> str | None:
    if not r or r.get("reps") is None:
        return None
    return fmt_set(r) + (f" ({r['date']})" if with_date else "")


def render_year(y: dict, meta: dict, max_exercises: int | None = None) -> str:
    """One calendar year (metrics/years.py). No page behind it, so no .html link."""
    st, cyc = y.get("strength"), y["cycling"]
    until = f" · year to date (until {meta.get('data_through')})" if y.get("to_date") else ""
    stale = " **(stale: data is older than expected)**" if meta.get("stale") else ""
    out = [f"# Year {y['year']}\n\n"
           f"- Data through: {meta.get('data_through', '–')}{stale} · generated {meta.get('generated_at', '–')}{until}\n"
           f"- Source rule for strength: notebook first; Garmin only without a note and before {y['cutoff']}\n"
           "- – = not recorded (not zero). Garmin sessions have duration and heart rate only, no sets or weights\n\n"]
    if ill := illness_lines(meta, f"{y['year']}-01-01", f"{y['year']}-12-31"):
        out.append(f"## Illness\n\n{ill}\n")
    out.append("## Strength by month\n\n")
    if not st:
        out.append("_no strength data recorded in this year_\n")
    else:
        if y.get("strength_from"):
            out.append(f"Strength records start in {y['strength_from']}.\n\n")
        ms = st["months"]
        cols = ("sessions", "notebook", "garmin", "ignored", "min", "sets")
        total = [sum(known) if (known := [m[c] for m in ms if m[c] is not None]) else None for c in cols]
        out.append(table(["Month", "Sessions", "Notebook", "Garmin", "Not counted", "Minutes", "Hard sets"],
                         [[m["month"]] + [m[c] for c in cols] for m in ms] + [["Total"] + total]))
        out.append("\nSessions = notebook + Garmin. Hard sets cover notebook sessions only.")
        no_min = sum(s["min"] is None for s in st["sessions"])
        out.append(f" Minutes are missing for {no_min} session(s) without a Garmin recording.\n" if no_min else "\n")
        if st["not_counted"]:
            out.append("\nNot counted (Garmin session without a note, maybe a forgotten entry): "
                       + ", ".join(f"{s['date']} ({cell(s['min'])} min)" for s in st["not_counted"]) + "\n")
        out.append("\n## Strength sessions\n\n" + table(
            ["Date", "Source", "Split day", "Title", "Min", "Avg HR", "Hard sets", "Tonnage kg"],
            [[s["date"], s["source"], s["type"], s["title"], s["min"], s["avg_hr"], s["sets"], s["tonnage"]] for s in st["sessions"]]))
        ex = st["exercises"]
        shown = ex[:max_exercises]
        out.append("\n## Exercises (notebook only, most trained first)\n\nTop set = heaviest set of a session; dumbbells per hand; "
                   "BW = bodyweight. e1RM = Epley, sets of 1–12 reps, bodyweight included for bodyweight lifts.\n\n")
        out.append(table(["Exercise", "Sessions", "Hard sets", "First top set", "Heaviest top set", "Best e1RM kg", "e1RM date"],
                         [[e["exercise"], e["sessions"], e["sets"], _top(e["first"], True), _top(e["heaviest"], True), e["e1rm"], e["e1rm_date"]]
                          for e in shown]))
        if len(shown) < len(ex):
            out.append(f"\n{len(ex) - len(shown)} rarely trained exercise(s) left out to keep this file small.\n")
    t = cyc["total"]
    out.append("\n## Cycling by month (without e-bike)\n\n" + (table(
        ["Month", "Rides", "km", "Hours", "Elevation m"],
        [[m["month"], m["rides"], m["km"], m["hours"], m["elev_m"]] for m in cyc["months"]]
        + [["Total", t["rides"], t["km"], t["hours"], t["elev_m"]]]) if t["rides"] else "_no rides recorded in this year_\n"))
    return "".join(out)


def fit_year(y: dict, meta: dict, limit: int = MAX_BYTES) -> str:
    """render_year below limit bytes: drops the least trained exercises, never sessions."""
    text, n = render_year(y, meta), len((y.get("strength") or {}).get("exercises") or [])
    while len(text.encode()) >= limit and n > 0:
        n -= 1
        text = render_year(y, meta, n)
    return text


# ------------------------------------------------------------------------------------------- entry points

def write_all(pages: dict) -> list[str]:
    """Write build/site/<page>.md for every page in pages ({page: (title, question)}); returns pages written."""
    done = []
    for page, (title, question) in pages.items():
        src = DATA / f"{page}.json"
        if page not in RENDER or not src.exists():
            print(f"[md] skipping {page}: no payload or renderer", file=sys.stderr)
            continue
        text = RENDER[page](json.loads(src.read_text()), title, question)
        (OUT / f"{page}.md").write_text(text)
        print(f"[md] {page}.md ({len(text.encode()) // 1024} kB)", file=sys.stderr)
        done.append(page)
    return done


def render_next(d: dict) -> str:
    m, w = d.get("meta") or {}, d.get("workout")
    stale = " **(stale: data is older than expected)**" if m.get("stale") else ""
    out = [f"# Next workout: {(d.get('type') or 'none').capitalize()}\n\n_What do I train next, with which sets and weights?_\n\n"
           f"- Data through: {m.get('data_through', '–')}{stale} · generated {m.get('generated_at', '–')} · today {m.get('today', '–')}\n"
           "- Rule-based (double progression) from the last sessions in the strength log\n\n"]
    if d.get("action"):
        out.append(f"{d['action']}\n\n")
    if not w:
        return "".join(out) + "_No exercises planned for this day (`strength.plan` in config.yaml)._\n"
    out.append(workout_table(w))
    for title, lines in (("Full", [x["line"] for x in w["exercises"]]), ("Light", [x["light"]["line"] for x in w["exercises"]])):
        out.append(f"\n## {title} version, in the notation of the training note\n\n```\n" + "\n".join(lines) + "\n```\n")
    return "".join(out)


def write_next() -> bool:
    """Write build/site/next.md from build/data/next.json (no page behind it)."""
    src = DATA / "next.json"
    if not src.exists():
        print("[md] skipping next: no payload (run make metrics)", file=sys.stderr)
        return False
    (OUT / "next.md").write_text(render_next(json.loads(src.read_text())))
    print("[md] next.md", file=sys.stderr)
    return True


def write_years() -> list[str]:
    """Write build/site/year-<year>.md for every year in build/data/years.json; returns the years written."""
    src = DATA / "years.json"
    if not src.exists():
        print("[md] skipping years: no payload (run make metrics)", file=sys.stderr)
        return []
    d = json.loads(src.read_text())
    for y, payload in d["years"].items():
        text = fit_year(payload, d["meta"])
        (OUT / f"year-{y}.md").write_text(text)
        print(f"[md] year-{y}.md ({len(text.encode()) // 1024} kB)", file=sys.stderr)
    return list(d["years"])


if __name__ == "__main__":
    from src.build_site import PAGES
    write_all(PAGES)
    write_next()
    write_years()
