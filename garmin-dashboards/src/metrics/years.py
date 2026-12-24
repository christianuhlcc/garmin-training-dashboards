"""One calendar year at a glance (build/data/years.json -> build/site/year-<year>.md, read by the logbook connector).

Which strength sessions count here (and only here; the pages keep their own rules):
the note log always wins; a Garmin session without a note is a fallback, and only before a cutoff date
(config strength.garmin_fallback_before). Later ones are reported as "not counted", so a forgotten note stands out.
Garmin sessions carry duration and HR only: its auto-detected sets are never used, unknown values stay None (not 0).
"""

from __future__ import annotations

import pandas as pd

GARMIN_FALLBACK_BEFORE = "2026-10-01"
MIN_SESSION_S = 5 * 60    # shorter Garmin activities are false starts (same rule as the strength page)
RESTART_GAP_MIN = 30      # watch stopped and restarted: a shorter gap is still the same session


def count_source(logged: bool, day, cutoff=GARMIN_FALLBACK_BEFORE) -> str:
    """'notebook' (note entry), 'garmin' (no note, before the cutoff) or 'ignored' (no note, from the cutoff on)."""
    if logged:
        return "notebook"
    return "garmin" if pd.Timestamp(day) < pd.Timestamp(cutoff) else "ignored"


def _int(v):
    return None if v is None or pd.isna(v) else int(round(float(v)))


def _num(v, digits: int = 1):
    return None if v is None or pd.isna(v) else round(float(v), digits)


def merge_restarts(acts: pd.DataFrame, gap_min: float = RESTART_GAP_MIN) -> list[dict]:
    """Garmin activities without a note -> sessions. Activities under 5 minutes are dropped; activities of one day
    less than gap_min apart are one session (duration summed, HR weighted by duration).
    acts: date, start_ts_local, end_ts_local, duration_s, avg_hr."""
    out: list[dict] = []
    for a in acts[acts["duration_s"].fillna(0) >= MIN_SESSION_S].sort_values("start_ts_local").itertuples():
        hr = None if pd.isna(a.avg_hr) else float(a.avg_hr)
        last = out[-1] if out else None
        if last and last["date"] == a.date and a.start_ts_local - last["end"] < pd.Timedelta(minutes=gap_min):
            last["duration_s"] += a.duration_s
            last["end"] = max(last["end"], a.end_ts_local)
        else:
            last = {"date": a.date, "end": a.end_ts_local, "duration_s": a.duration_s, "hr_sum": 0.0, "hr_s": 0.0}
            out.append(last)
        if hr is not None:
            last["hr_sum"] += hr * a.duration_s
            last["hr_s"] += a.duration_s
    return [{"date": s["date"], "duration_s": s["duration_s"],
             "avg_hr": s["hr_sum"] / s["hr_s"] if s["hr_s"] else None} for s in out]


def strength_sessions(notebook: pd.DataFrame, unlinked: pd.DataFrame, cutoff=GARMIN_FALLBACK_BEFORE) -> list[dict]:
    """All sessions, oldest first, each with its source (see count_source).

    notebook: one row per note entry (date, type, title, duration_min, avg_hr, sets, tonnage);
    unlinked: Garmin strength activities that belong to no note entry (see merge_restarts)."""
    rows = [{"date": r.date, "source": count_source(True, r.date, cutoff), "type": r.type, "title": r.title or None,
             "min": _int(r.duration_min), "avg_hr": _int(r.avg_hr),
             "sets": _int(r.sets) or None, "tonnage": _int(r.tonnage) or None} for r in notebook.itertuples()]
    rows += [{"date": g["date"], "source": count_source(False, g["date"], cutoff), "type": None, "title": None,
              "min": _int(g["duration_s"] / 60), "avg_hr": _int(g["avg_hr"]), "sets": None, "tonnage": None}
             for g in merge_restarts(unlinked)]
    return sorted(rows, key=lambda r: r["date"])


def months_of(year: int, today) -> list[str]:
    """All months of the year; for the running year up to the current one."""
    t = pd.Timestamp(today)
    return [f"{year}-{m:02d}" for m in range(1, (t.month if year == t.year else 12) + 1)]


def _total(values):
    known = [v for v in values if v is not None]
    return sum(known) if known else None


def strength_months(sessions: list[dict], months: list[str], recorded_from: str) -> list[dict]:
    """Per month: counted sessions by source, sessions not counted, minutes and hard sets of the counted ones.
    Months before the first strength record ever are unknown (None), not zero."""
    out = []
    for m in months:
        if m < recorded_from:
            out.append({"month": m, **dict.fromkeys(("sessions", "notebook", "garmin", "ignored", "min", "sets"))})
            continue
        rows = [s for s in sessions if f"{s['date']:%Y-%m}" == m]
        counted = [s for s in rows if s["source"] != "ignored"]
        n = {k: sum(s["source"] == k for s in rows) for k in ("notebook", "garmin", "ignored")}
        out.append({"month": m, "sessions": len(counted), **n, "min": _total(s["min"] for s in counted),
                    "sets": _total(s["sets"] for s in counted)})
    return out


def exercise_stats(best: pd.DataFrame) -> list[dict]:
    """Per exercise, most trained first. best: strength.session_best rows of one year (note log only)."""
    def top(r):
        return {"date": r["date"].date(), "weight": _num(r["top_weight"]), "reps": int(r["top_reps"]) if pd.notna(r["top_reps"]) else None,
                "implements": _int(r["implements"]), "bw": bool(r["bodyweight_lift"])}
    out = []
    for ex, g in best.sort_values("date").groupby("exercise"):
        heavy = g.sort_values(["top_eff_weight", "top_reps"], ascending=False, kind="stable").iloc[0]
        e = g.loc[g["e1rm"].idxmax()] if g["e1rm"].notna().any() else None
        out.append({"exercise": ex, "sessions": int(g["session"].nunique()), "sets": int(g["sets"].sum()),
                    "first": top(g.iloc[0]), "heaviest": top(heavy) if pd.notna(heavy["top_eff_weight"]) else None,
                    "e1rm": _num(e["e1rm"]) if e is not None else None,
                    "e1rm_date": e["date"].date() if e is not None else None})
    return sorted(out, key=lambda r: (-r["sessions"], -r["sets"], r["exercise"]))


def _ride_sums(g: pd.DataFrame) -> dict:
    return {"rides": int(len(g)), "km": _num(g["km"].sum()), "hours": _num(g["hours"].sum()),
            "elev_m": _int(g["elev_gain_m"].sum(min_count=1)) if len(g) else 0}


def ride_months(rides: pd.DataFrame, year: int, today) -> dict:
    """Rides per month and for the year. rides: date, km, hours, elev_gain_m, already without e-bike."""
    y = rides[rides["date"].dt.year == year]
    key = y["date"].dt.strftime("%Y-%m")
    return {"months": [{"month": m, **_ride_sums(y[key == m])} for m in months_of(year, today)], "total": _ride_sums(y)}


def build(sessions: list[dict], best: pd.DataFrame, rides: pd.DataFrame, today, cutoff=GARMIN_FALLBACK_BEFORE) -> dict:
    """{year: {...}} for every calendar year from the first record to today."""
    this_year = pd.Timestamp(today).year
    recorded_from = f"{sessions[0]['date']:%Y-%m}" if sessions else "9999"
    first = min([s["date"].year for s in sessions[:1]] + ([int(rides["date"].dt.year.min())] if len(rides) else [])
                + [this_year])
    out = {}
    for y in range(first, this_year + 1):
        mine = [s for s in sessions if s["date"].year == y]
        out[str(y)] = {
            "year": y, "to_date": y == this_year, "cutoff": pd.Timestamp(cutoff).date(),
            "strength_from": recorded_from if recorded_from[:4] == str(y) else None,
            "strength": None if str(y) < recorded_from[:4] else {
                "months": strength_months(mine, months_of(y, today), recorded_from),
                "sessions": [{**s, "date": s["date"].date()} for s in mine if s["source"] != "ignored"],
                "not_counted": [{"date": s["date"].date(), "min": s["min"]} for s in mine if s["source"] == "ignored"],
                "exercises": exercise_stats(best[best["date"].dt.year == y]) if len(best) else []},
            "cycling": ride_months(rides, y, today)}
    return out
