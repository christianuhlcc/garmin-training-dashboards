import sys
from pathlib import Path

import pandas as pd
import pytest

from src.metrics import next_workout as nw

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import notes_import  # noqa: E402

DB = [2, 3, 4, 5, 7, 8, 9, 10, 11, 14, 16, 18, 20, 23, 24]
PLAN = {"ladders": {"bar": 2.5, "db": DB}, "days": {
    "push": [{"exercise": "Bench Press", "log_as": "Bench Press", "sets": 4, "reps": [8, 10], "ladder": "bar"},
             {"exercise": "DB Lateral Raise", "log_as": "DB Lat Raise", "sets": 3, "reps": [10, 12], "ladder": "db", "pair": True}],
    "shoulders": [{"exercise": "Overhead Press", "log_as": "OHP", "sets": 4, "reps": [8, 10], "ladder": "bar"},
                  {"exercise": "DB Lateral Raise", "log_as": "DB Lat Raise", "sets": 4, "reps": [10, 12], "ladder": "db", "pair": True}]}}
BAR = {"exercise": "X", "sets": 4, "reps": [8, 10], "ladder": 2.5}


def H(*rows, start="2026-12-01"):
    """(weight, reps) per session, 3 days apart."""
    return [{"date": pd.Timestamp(start) + pd.Timedelta(days=3 * i), "weight": w, "reps": list(r)} for i, (w, r) in enumerate(rows)]


def rx(ex, hist, today="2026-12-20"):
    out = nw.prescribe(ex, hist, today)
    return out["weight"], out["reps"], out["status"]


# all weights and reps are invented
def test_not_all_sets_done_adds_reps():
    assert rx(BAR, H((20, [10, 9, 8, 8]))) == (20, [10, 10, 9, 9], "reps")
    assert rx(BAR, H((47.5, [10, 10, 10, 8]))) == (47.5, [10, 10, 10, 9], "reps")     # 2 reps short: not done


def test_top_set_alone_is_not_enough():
    assert rx(BAR, H((50, [10, 9, 7, 7])))[2] == "reps"


def test_all_sets_done_goes_up_one_missing_rep_is_fine():
    assert rx(BAR, H((20, [10] * 4))) == (22.5, [8] * 4, "up")
    assert rx(BAR, H((22.5, [10, 10, 10, 9]))) == (25, [8] * 4, "up")


def test_fewer_sets_than_planned_is_not_done():
    assert rx(BAR, H((25, [10, 10, 10]))) == (25, [10] * 4, "reps")


def test_plateau_goes_up_with_fewer_reps():
    ohp = H(*[(25, [10, 9, 9, 8])] * 3)
    assert rx(BAR, ohp) == (27.5, [8] * 4, "up")
    assert rx(BAR, ohp[:2])[2] == "reps"                                               # only two sessions
    low = H(*[(25, [9, 9, 8, 8])] * 3)
    assert rx(BAR, low)[2] == "reps"                                                   # top set below the limit: weight stays


@pytest.mark.parametrize("w, up, reps", [(8, 9, 10), (9, 10, 10), (14, 16, 10), (11, 14, 8)])
def test_dumbbell_steps(w, up, reps):
    ex = {"exercise": "X", "sets": 3, "reps": [8, 12], "ladder": DB}
    assert rx(ex, H((w, [12] * 3))) == (up, [reps] * 3, "up")                          # 11 -> 14 kg is a big jump: 8 reps


def test_heaviest_dumbbell():
    assert rx({"exercise": "X", "sets": 3, "reps": [8, 12], "ladder": DB}, H((24, [12] * 3)))[2] == "top"


def test_hold_keeps_the_weight():
    assert rx(BAR | {"hold": "some reason"}, H((55, [10] * 4))) == (55, [10] * 4, "hold")


def test_pullups_one_rep_at_a_time():
    ex = {"exercise": "Pull-up", "sets": 4, "reps": [6, 10]}
    assert rx(ex, H((None, [6, 6, 6, 5]))) == (None, [6, 6, 6, 6], "reps")


def test_break_and_start_weight():
    old = H((50, [10] * 4), start="2025-08-01")
    assert rx(BAR, old) == (45, [8] * 4, "restart")
    assert rx(BAR | {"start": 30}, old) == (30, [10] * 4, "start")
    assert rx(BAR | {"start": 30}, H((32.5, [10] * 4))) == (35, [8] * 4, "up")          # start is ignored once there is history


def _frame(rows):  # (session, date, exercise, weight, implements, reps)
    return pd.DataFrame([{"session": s, "date": pd.Timestamp(d), "exercise": e, "weight_kg": w, "implements": i, "reps": r}
                         for s, d, e, w, i, rs in rows for r in rs])


SETS = _frame([(1, "2026-12-21", "Overhead Press", 25, 1, [10] * 4), (1, "2026-12-21", "DB Lateral Raise", 4, 2, [12] * 4),
               (2, "2026-12-24", "Bench Press", 50, 1, [9, 9, 8, 8]), (2, "2026-12-24", "DB Lateral Raise", 4, 2, [10] * 3)])
TYPES = pd.Series({1: "shoulders", 2: "push"})


def test_lateral_raises_are_tracked_per_split_day():
    sh = nw.build(PLAN, "shoulders", SETS, TYPES, "2026-12-27")["exercises"]
    assert [x["line"] for x in sh] == ["OHP 4x8 27,5kg", "DB Lat Raise 4x10 2x5kg"]    # push day (4 kg x 10) does not hold it back
    pu = nw.build(PLAN, "push", SETS, TYPES, "2026-12-27")["exercises"]
    assert [x["line"] for x in pu] == ["Bench Press 10/10/9/9 50kg", "DB Lat Raise 3x11 2x4kg"]


def test_only_the_planned_day_counts_even_if_the_other_day_dropped_the_exercise():
    plan = {**PLAN, "days": {"push": PLAN["days"]["push"]}}
    s = pd.concat([SETS, _frame([(3, "2026-12-26", "DB Lateral Raise", 6, 2, [12] * 4)])])
    t = pd.Series({1: "shoulders", 2: "push", 3: "shoulders"})
    assert nw.build(plan, "push", s, t, "2026-12-27")["exercises"][1]["line"] == "DB Lat Raise 3x11 2x4kg"


def test_barbell_and_dumbbell_rdl_do_not_mix():
    s = _frame([(1, "2026-12-14", "Romanian Deadlift", 10, 2, [10] * 3)])
    ex = {"exercise": "Romanian Deadlift", "implements": 1}
    assert nw.history(s, ex, "legs", pd.Series({1: "legs"})) == []


def test_easy_day_shows_light_variant_without_more_weight():
    out = nw.build(PLAN, "shoulders", SETS, TYPES, "2026-12-27", "easy")
    assert out["variant"] == "light" and nw.build(PLAN, "shoulders", SETS, TYPES, "2026-12-27", "go")["variant"] == "full"
    assert [x["light"]["line"] for x in out["exercises"]] == ["OHP 2x8 25kg", "DB Lat Raise 2x10 2x4kg"]
    assert out["exercises"][0]["line"] == "OHP 4x8 27,5kg"                             # the full plan stays available


def test_texts_for_the_pages():
    bench, raises = nw.build(PLAN, "push", SETS, TYPES, "2026-12-27")["exercises"]
    assert bench["target"] == "10/10/9/9 · 50 kg" and bench["last"]["text"] == "9/9/8/8 · 50 kg"
    assert raises["target"] == "3×11 · 2×4 kg" and raises["light"]["target"] == "2×10 · 2×4 kg"
    assert nw.describe([6, 6, 5], None, False) == "6/6/5"


def test_new_weight_shows_a_rep_range_but_the_note_line_stays_parseable():
    press, raises = nw.build(PLAN, "shoulders", SETS, TYPES, "2026-12-27")["exercises"]
    assert press["target"] == "4×8–10 · 27.5 kg" and press["reps_max"] == 10 and press["line"] == "OHP 4x8 27,5kg"
    assert raises["target"] == "4×10–12 · 2×5 kg" and raises["light"]["target"] == "2×10 · 2×4 kg"


def test_four_weeks_off_starts_lighter():
    h = H((50, [10] * 4), start="2026-11-01")
    assert rx(BAR, h, "2026-11-29")[2] == "up"                                         # 28 days: carry on
    assert rx(BAR, h, "2026-11-30") == (45, [8] * 4, "restart")
    pull = nw.prescribe({"exercise": "Pull-up", "sets": 3, "reps": [6, 10]}, H((None, [7, 7, 6]), start="2026-11-01"), "2026-11-30")
    assert pull["reps"] == [6] * 3 and pull["status"] == "restart" and "weight" not in pull["reason"]


def test_pullups_with_added_weight_need_no_ladder():
    plan = {"ladders": {}, "days": {"pull": [{"exercise": "Pull-up", "log_as": "Pullups", "sets": 3, "reps": [6, 10]}]}}
    for w, reps, line in [(5, 10, "Pullups 3x6 7,5kg"), (5, 7, "Pullups 3x8 5kg"), (0, 7, "Pullups 8/7/7")]:
        s = _frame([(1, "2026-12-24", "Pull-up", w, None, [reps] * 3)])
        assert nw.build(plan, "pull", s, pd.Series({1: "pull"}), "2026-12-27", "easy")["exercises"][0]["line"] == line


def test_no_plan_for_the_day():
    assert nw.build({}, "push", SETS, TYPES, "2026-12-27") is None
    assert nw.build(PLAN, "legs", SETS, TYPES, "2026-12-27") is None


def test_lines_can_be_pasted_into_the_note():
    for day in PLAN["days"]:
        for x in nw.build(PLAN, day, SETS, TYPES, "2026-12-27")["exercises"]:
            p = notes_import.parse_exercise(x["line"])
            s = p["sets"][0]
            assert p["flag"] is None and [q["reps"] for q in p["sets"]] == x["reps"] and s["weight"] == x["weight"]
            assert notes_import.canonical_exercise(p["name"], s["implements"], s["weight"]) == x["exercise"]


def _build_next(monkeypatch, plan, readiness, today_types=()):
    from src import build_metrics as bm
    from src.metrics import readiness as rd
    monkeypatch.setattr(bm.st, "session_types", lambda *a: TYPES)
    nxt = {"type": "push", "last_of_type": None, "days_since_type": 5, "today_types": list(today_types), "muscles": [],
           "hints": [{"exercise": "Bench Press", "status": "flat"}]}
    strength = {"next_session": nxt}
    if readiness:
        readiness["plan"] = rd.plan(nxt, readiness["verdict"])
    return bm.build_next({"strength": {"plan": plan}}, strength, readiness, SETS, None, "2026-12-27"), strength


def test_payload_with_plan_replaces_the_progression_hint(monkeypatch):
    R = {"verdict": "go"}
    out, strength = _build_next(monkeypatch, PLAN, R)
    assert out["status"] == "go" and R["plan"]["workout"] is out["workout"] and R["plan"]["hint"] is None and strength["has_workout"]


def test_payload_without_plan_changes_nothing(monkeypatch):
    R = {"verdict": "go"}
    out, strength = _build_next(monkeypatch, None, R)
    assert out["workout"] is None and "workout" not in R["plan"] and "Bench Press" in R["plan"]["hint"] and "has_workout" not in strength


def test_payload_without_readiness_and_after_training(monkeypatch):
    out, _ = _build_next(monkeypatch, PLAN, None)
    assert out["workout"]["variant"] == "full" and out["status"] == "go"
    assert _build_next(monkeypatch, PLAN, {"verdict": "easy"})[0]["workout"]["variant"] == "light"
    out, _ = _build_next(monkeypatch, PLAN, {"verdict": "easy"}, ["pull"])  # today's verdict is not for the next session
    assert out["workout"]["variant"] == "full" and out["status"] == "done"


def test_next_md():
    from src import render_md
    w = nw.build(PLAN, "push", SETS, TYPES, "2026-12-27")
    md = render_md.render_next({"meta": {"data_through": "2026-12-26"}, "type": "push", "action": "Train as planned.", "workout": w})
    assert "\n- Data through: 2026-12-26" in md and "| Bench Press | 10/10/9/9 · 50 kg | 9/9/8/8 · 50 kg (2026-12-24) |" in md
    assert "\nBench Press 10/10/9/9 50kg\n" in md
    assert "No exercises planned" in render_md.render_next({"type": "legs", "workout": None})
