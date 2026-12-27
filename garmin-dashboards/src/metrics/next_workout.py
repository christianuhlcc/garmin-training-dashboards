"""Next workout: concrete sets, reps and weights for the next split day (double progression, rule-based).

Pure functions: prepared sets (metrics/strength.prepare_sets) + the plan from config.yaml (strength.plan) in,
a plain dict out. Which split day is next is decided by strength.next_session, not here.
"""

from __future__ import annotations

import pandas as pd

BREAK_DAYS = 28      # longer off = start lighter instead of progressing (shorter than strength.BREAK_DAYS, which is for trends)
PLATEAU = 3          # sessions in a row at the same weight with the top set at the upper rep limit
MISS_OK = 1          # this many missing reps over all sets still count as "done" (10/10/10/9 = 4x10)
DEFAULT_STEP = 2.5   # kg, for exercises without a ladder (added weight on pull-ups)
BIG_JUMP = 0.20      # weight step above this: start 4 reps below the upper limit instead of 2


def next_weight(w: float, ladder) -> float | None:
    """Next available weight above w. ladder = list of weights (dumbbells) or a step in kg (barbell)."""
    if isinstance(ladder, (list, tuple)):
        return next((float(x) for x in sorted(ladder) if x > w + 1e-9), None)
    return (int(w / ladder + 1e-9) + 1) * float(ladder)


def available(w: float, ladder) -> float:
    """Heaviest available weight that is not above w."""
    if isinstance(ladder, (list, tuple)):
        return max((float(x) for x in ladder if x <= w + 1e-9), default=float(min(ladder)))
    return int(w / ladder + 1e-9) * float(ladder)


def history(sets: pd.DataFrame, ex: dict, day: str, types: pd.Series, shared: set) -> list[dict]:
    """Sessions with this exercise, oldest first: [{date, weight, reps: [...]}], only the sets at the top weight.
    An exercise planned on several split days (lateral raises) is tracked per day: it is weaker late in a push day."""
    s = sets[sets["exercise"] == ex["exercise"]]
    if ex.get("implements"):  # barbell vs dumbbell version logged under one name (RDL)
        s = s[s["implements"] == ex["implements"]]
    if ex["exercise"] in shared:
        same = s[s["session"].map(types) == day]
        s = same if len(same) else s
    out = []
    for _, g in s.groupby("session"):
        w = g["weight_kg"].replace(0, float("nan")).max()  # NaN for bodyweight
        top = g if pd.isna(w) else g[g["weight_kg"] == w]
        reps = [int(r) for r in top["reps"].dropna()]
        if reps:
            out.append({"date": g["date"].iloc[0], "weight": None if pd.isna(w) else float(w), "reps": reps})
    return sorted(out, key=lambda x: x["date"])


def prescribe(ex: dict, hist: list[dict], today) -> dict:
    """{weight, reps: [per set], status, reason} for one exercise."""
    n, (lo, hi) = ex["sets"], ex["reps"]
    ladder = ex.get("ladder")
    recent = [h for h in hist if (pd.Timestamp(today) - h["date"]).days <= BREAK_DAYS]
    if not recent:
        if ex.get("start") is not None:
            return {"weight": float(ex["start"]), "reps": [hi] * n, "status": "start", "reason": "Planned starting weight."}
        if hist and hist[-1]["weight"] and ladder:
            return {"weight": available(hist[-1]["weight"] * 0.9, ladder), "reps": [max(lo, hi - 2)] * n, "status": "restart",
                    "reason": f"More than {BREAK_DAYS // 7} weeks off: about 10 % lighter."}
        if hist and hist[-1]["weight"] is None:
            return {"weight": None, "reps": [lo] * n, "status": "restart", "reason": f"More than {BREAK_DAYS // 7} weeks off: fewer reps to start."}
        return {"weight": None, "reps": [lo] * n, "status": "start", "reason": "No recent history: pick a weight that leaves 2 reps."}
    last = recent[-1]
    w, reps = last["weight"], last["reps"][:n]
    reps = reps + [min(reps)] * (n - len(reps))
    logged_all = len(last["reps"]) >= n
    done = logged_all and sum(max(0, hi - r) for r in reps) <= MISS_OK
    if w is None:  # bodyweight: one more rep in total, on the first of the weakest sets
        if done:
            return {"weight": None, "reps": [hi] * n, "status": "top", "reason": "Rep goal reached: time to add weight."}
        i = reps.index(min(reps))
        return {"weight": None, "reps": reps[:i] + [reps[i] + 1] + reps[i + 1:], "status": "reps", "reason": "One more rep than last time."}
    tail = recent[-PLATEAU:]
    stuck = len(tail) == PLATEAU and all(h["weight"] == w and max(h["reps"]) >= hi for h in tail)
    if (done or stuck) and not ex.get("hold"):
        up = next_weight(w, ladder)
        if up is None:
            return {"weight": w, "reps": [hi] * n, "status": "top", "reason": "Heaviest weight available: slower reps, or change the exercise."}
        start = max(lo, hi - (4 if up / w - 1 > BIG_JUMP else 2))
        return {"weight": up, "reps": [start] * n, "status": "up",
                "reason": "All sets done: next weight, fewer reps." if done else f"Top set at {hi} for {PLATEAU} sessions: next weight, fewer reps."}
    return {"weight": available(w, ladder), "reps": [min(hi, r + 1) for r in reps], "status": "hold" if ex.get("hold") else "reps",
            "reason": f"Weight on hold: {ex['hold']}." if ex.get("hold") else "Same weight, one more rep per set."}


def lighter(rx: dict, ex: dict, hist: list[dict]) -> dict:
    """Easy-day version: about 2 fewer sets, 2 reps in reserve, never more weight than last time."""
    last = hist[-1]["weight"] if hist else None
    w = rx["weight"] if last is None or rx["weight"] is None else min(rx["weight"], available(last, ex["ladder"]))
    return {"weight": w, "reps": [min(max(1, ex["reps"][1] - 2), r) for r in rx["reps"][:max(2, ex["sets"] - 2)]]}


def fmt_kg(w: float) -> str:
    return f"{w:g}".replace(".", ",")


def note_line(ex: dict, rx: dict) -> str:
    """One line in the notation of the Apple Note (notes_import.parse_exercise reads it back unchanged)."""
    r = rx["reps"]
    sets = f"{len(r)}x{r[0]}" if len(set(r)) == 1 else "/".join(map(str, r))
    kg = "" if rx["weight"] is None else f" {'2x' if ex.get('pair') else ''}{fmt_kg(rx['weight'])}kg"
    return f"{ex['log_as']} {sets}{kg}"


def describe(reps: list[int], weight: float | None, pair: bool, reps_max: int | None = None) -> str:
    """Sets and weight as the pages show them: '4×8 · 40 kg', '4×8–10 · 40 kg', '10/9/8 · 2×8 kg', '6/6/5'."""
    sets = f"{len(reps)}×{reps[0]}–{reps_max}" if reps_max and reps_max > reps[0] else f"{len(reps)}×{reps[0]}" if len(set(reps)) == 1 else "/".join(map(str, reps))
    return sets if weight is None else f"{sets} · {'2×' if pair else ''}{weight:g} kg"


def build(plan: dict, day: str, sets: pd.DataFrame, types: pd.Series, today, verdict: str | None = None) -> dict | None:
    """The workout for split day `day`. plan = config strength.plan; types = session -> split day (strength.session_types)."""
    if not plan or not plan.get("days", {}).get(day):
        return None
    seen, shared = set(), set()
    for exs in plan["days"].values():
        for e in exs:
            (shared if e["exercise"] in seen else seen).add(e["exercise"])
    rows = []
    for e in plan["days"][day]:
        ex = {**e, "ladder": plan["ladders"][e["ladder"]] if e.get("ladder") else DEFAULT_STEP}
        hist = history(sets, ex, day, types, shared)
        rx = prescribe(ex, hist, today)
        light = lighter(rx, ex, hist)
        pair = bool(ex.get("pair"))
        last = hist[-1] if hist else None
        reps_max = ex["reps"][1] if rx["status"] == "up" else None  # new weight: reps are a minimum, more is welcome
        rows.append({"exercise": ex["exercise"], "pair": pair, **rx, "reps_max": reps_max,
                     "target": describe(rx["reps"], rx["weight"], pair, reps_max),
                     "note": ex.get("note"), "line": note_line(ex, rx),
                     "light": {**light, "target": describe(light["reps"], light["weight"], pair), "line": note_line(ex, light)},
                     "last": {**last, "date": last["date"].date(), "text": describe(last["reps"], last["weight"], pair)} if last else None})
    return {"type": day, "variant": "light" if verdict == "easy" else "full", "exercises": rows}
