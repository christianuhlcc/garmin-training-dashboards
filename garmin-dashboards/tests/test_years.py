"""Year files (src/metrics/years, render_md.render_year): source rule, sums, honesty about gaps. Invented data."""

import json
from pathlib import Path

import pandas as pd
import pytest

from src import render_md
from src.metrics import strength, years

BUILD = Path(__file__).resolve().parents[1] / "build"
META = {"data_through": "2026-11-15", "generated_at": "2026-11-15 08:00"}


def _notebook(*rows):
    cols = ["date", "type", "title", "duration_min", "avg_hr", "sets", "tonnage"]
    return pd.DataFrame(rows, columns=cols).assign(date=lambda d: pd.to_datetime(d["date"]))


def _garmin(*rows):
    """(start, minutes, avg_hr)"""
    d = pd.DataFrame(rows, columns=["start_ts_local", "min", "avg_hr"])
    d["start_ts_local"] = pd.to_datetime(d["start_ts_local"])
    d["duration_s"] = d["min"] * 60.0
    d["date"] = d["start_ts_local"].dt.normalize()
    d["end_ts_local"] = d["start_ts_local"] + pd.to_timedelta(d["duration_s"], unit="s")
    return d


def _best():
    raw = [("2026-02-02", 20260202, "Bench Press", 40, 8), ("2026-02-02", 20260202, "Bench Press", 40, 6),
           ("2026-05-05", 20260505, "Bench Press", 50, 5), ("2026-05-05", 20260505, "Pull-up", None, 6)]
    s = pd.DataFrame(raw, columns=["date", "workout_id", "exercise", "weight_kg", "reps"]).assign(
        source="manual", set_type="active", implements=1)
    return strength.session_best(strength.prepare_sets(s, strength.load_exercise_map(), pd.Series(dtype=float), 70))


NOTES = _notebook(("2026-02-02", "push", "Workout A", 45, 101, 2, 560), ("2026-05-05", "push", None, None, None, 2, 670))
RIDES = pd.DataFrame({"date": pd.to_datetime(["2024-07-01", "2026-03-01", "2026-03-09"]), "km": [10.0, 20.04, 30.04],
                      "hours": [0.5, 1.0, 1.5], "elev_gain_m": [None, 100.0, None]})


def _build(garmin):
    return years.build(years.strength_sessions(NOTES, garmin), _best(), RIDES, "2026-11-15")


@pytest.mark.parametrize("logged, day, want", [(True, "2026-09-30", "notebook"), (True, "2026-10-01", "notebook"),
                                               (False, "2026-09-30", "garmin"), (False, "2026-10-01", "ignored")])
def test_source_rule(logged, day, want):
    assert years.count_source(logged, day) == want


def test_cutoff_accepts_a_yaml_date():
    assert years.count_source(False, "2026-01-31", pd.Timestamp("2026-02-01").date()) == "garmin"


def test_note_with_garmin_is_one_notebook_session():
    # linked activities never reach `unlinked`; their duration and HR are already in the note's row
    s = years.strength_sessions(NOTES, _garmin())
    assert [(x["source"], x["min"]) for x in s] == [("notebook", 45), ("notebook", None)]


def test_false_starts_never_count():
    s = years.strength_sessions(NOTES.iloc[:0], _garmin(("2026-03-01 10:00", 4.9, 90), ("2026-11-01 10:00", 4, 90)))
    assert s == []


def test_restarted_watch_is_one_session():
    m = years.merge_restarts(_garmin(("2026-03-01 10:00", 20, 90), ("2026-03-01 10:49", 10, 120), ("2026-03-01 11:29", 15, 100),
                                     ("2026-03-02 10:00", 30, None)))
    assert [(x["duration_s"] / 60, x["avg_hr"]) for x in m] == [(30, 100), (15, 100), (30, None)]  # gaps 29 and 30 min


def test_garmin_sessions_add_no_sets_or_bests():
    g = _garmin(("2026-02-20 10:00", 50, 105))
    a, b = _build(_garmin())["2026"]["strength"], _build(g)["2026"]["strength"]
    assert a["exercises"] == b["exercises"]
    assert a["months"][1]["sets"] == b["months"][1]["sets"] == 2
    only = [s for s in b["sessions"] if s["source"] == "garmin"]
    assert len(only) == 1 and only[0]["sets"] is None and only[0]["tonnage"] is None and only[0]["min"] == 50


def test_months_match_the_session_list():
    y = _build(_garmin(("2026-02-20 10:00", 50, 105), ("2026-09-30 10:00", 40, 95), ("2026-10-01 10:00", 41, 95)))["2026"]["strength"]
    months = {m["month"]: m for m in y["months"]}
    assert list(months)[-1] == "2026-11" and len(months) == 11  # running year ends with the current month
    for k, m in months.items():
        mine = [s for s in y["sessions"] if str(s["date"])[:7] == k]
        assert (m["sessions"] or 0) == len(mine) and (m["min"] or 0) == sum(s["min"] or 0 for s in mine)
        assert (m["sets"] or 0) == sum(s["sets"] or 0 for s in mine)
    assert months["2026-01"]["sessions"] is None                    # before the first record: unknown
    assert months["2026-03"]["sessions"] == 0                       # a real gap stays visible
    assert months["2026-10"]["sessions"] == 0 and months["2026-10"]["ignored"] == 1
    assert [str(s["date"]) for s in y["not_counted"]] == ["2026-10-01"]


def test_exercise_stats():
    bench, pull = _build(_garmin())["2026"]["strength"]["exercises"]
    assert (bench["exercise"], bench["sessions"], bench["sets"]) == ("Bench Press", 2, 3)
    assert render_md._top(bench["first"], True).startswith("40×8 (2026-02-02") and bench["heaviest"]["weight"] == 50
    assert bench["e1rm"] == 58.3 and str(bench["e1rm_date"]) == "2026-05-05"
    assert render_md._top(pull["heaviest"]) == "BW×6"


def test_ride_months_sum_to_the_year():
    c = _build(_garmin())["2026"]["cycling"]
    assert c["months"][2] == {"month": "2026-03", "rides": 2, "km": 50.1, "hours": 2.5, "elev_m": 100}
    assert c["total"]["rides"] == 2 and c["months"][0]["rides"] == 0


def test_markdown():
    ys = _build(_garmin(("2026-02-20 10:00", 50, 105), ("2026-10-01 10:00", 41, 95)))
    md = render_md.render_year(ys["2026"], META)
    assert md.startswith("# Year 2026\n\n- Data through: 2026-11-15 ·") and "year to date (until 2026-11-15)" in md
    assert "| 2026-02-20 | garmin | – | – | 50 | 105 | – | – |" in md
    assert "maybe a forgotten entry): 2026-10-01 (41 min)" in md and ".html" not in md
    old = render_md.render_year(ys["2024"], META)
    assert "_no strength data recorded in this year_" in old and "year to date" not in old
    assert list(ys) == ["2024", "2025", "2026"]


def test_too_large_drops_exercises_not_sessions():
    y = _build(_garmin(("2026-02-20 10:00", 50, 105)))["2026"]
    full = render_md.render_year(y, META)
    small = render_md.fit_year(y, META, len(full.encode()))
    assert "Pull-up" not in small and "1 rarely trained exercise(s) left out" in small
    assert all(f"| {s['date']} | {s['source']} |" in small for s in y["strength"]["sessions"])


@pytest.mark.skipif(not (BUILD / "data" / "years.json").exists(), reason="run make all first")
def test_built_years():
    d = json.loads((BUILD / "data" / "years.json").read_text())["years"]
    yoy = json.loads((BUILD / "data" / "cycling.json").read_text())["yoy"]
    for y, p in d.items():
        f = BUILD / "site" / f"year-{y}.md"
        assert f.stat().st_size < 30_000
        if y in yoy:  # same rides as "Year totals" on the cycling page
            assert p["cycling"]["total"]["hours"] == pytest.approx(yoy[y]["hours"][-1][1], abs=0.11)
            assert p["cycling"]["total"]["km"] == pytest.approx(yoy[y]["km"][-1][1], abs=1)
        for key in ("rides", "km", "hours"):
            assert sum(m[key] for m in p["cycling"]["months"]) == pytest.approx(p["cycling"]["total"][key], abs=0.7)
        if p["strength"]:
            assert sum(m["sessions"] or 0 for m in p["strength"]["months"]) == len(p["strength"]["sessions"])
            assert sum(m["sets"] or 0 for m in p["strength"]["months"]) == sum(e["sets"] for e in p["strength"]["exercises"])
