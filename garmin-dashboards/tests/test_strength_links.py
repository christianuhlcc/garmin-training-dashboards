"""One note entry, several Garmin activities (watch stopped and restarted): joined, not 'unlogged'."""

import sqlite3
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repo root: notes_import.py
import notes_import  # noqa: E402

from src.metrics import strength  # noqa: E402


def _db(activities, workouts):
    db = sqlite3.connect(":memory:")
    db.executescript(notes_import.SCHEMA)
    db.execute("CREATE TABLE activities (activity_id INTEGER PRIMARY KEY, calendar_date TEXT, type_key TEXT, "
               "duration_s REAL)")
    db.executemany("INSERT INTO activities VALUES (?, ?, 'strength_training', ?)", activities)
    db.executemany("INSERT INTO manual_workouts (workout_id, workout_date) VALUES (?, ?)", workouts)
    notes_import.link_garmin(db)
    return db


def _links(db):
    return sorted(db.execute("SELECT activity_id, workout_id, role FROM manual_workout_activities"))


def test_second_garmin_activity_joins_the_only_note_entry():
    db = _db([(1, "2026-11-26", 1740), (2, "2026-11-26", 1140)], [(202611261, "2026-11-26")])
    assert db.execute("SELECT garmin_activity_id FROM manual_workouts").fetchone()[0] == 1  # longest is primary
    assert _links(db) == [(1, 202611261, "primary"), (2, 202611261, "joined")]


def test_two_note_entries_keep_one_activity_each():
    db = _db([(1, "2026-11-26", 1740), (2, "2026-11-26", 1140), (3, "2026-11-26", 600)],
             [(202611261, "2026-11-26"), (202611262, "2026-11-26")])
    assert _links(db) == [(1, 202611261, "primary"), (2, 202611262, "primary")]  # 3 stays unassigned


def test_no_join_across_days():
    db = _db([(1, "2026-11-26", 1740), (2, "2026-11-27", 1140)], [(202611261, "2026-11-26"),
                                                                   (202611271, "2026-11-27")])
    assert _links(db) == [(1, 202611261, "primary"), (2, 202611271, "primary")]


def test_garmin_per_session_combines_activities():
    acts = pd.DataFrame({"activity_id": [1, 2, 3], "duration_s": [1740.0, 1140.0, 3000.0],
                         "avg_hr": [95.0, 85.0, 100.0], "trimp": [20.0, 10.0, 40.0]})
    links = pd.DataFrame({"workout_id": [11, 11, 12], "activity_id": [1, 2, 3], "role": ["primary", "joined", "primary"]})
    g = strength.garmin_per_session(acts, links)
    assert g.loc[11, "duration_s"] == 2880
    assert g.loc[11, "avg_hr"] == pytest.approx((95 * 1740 + 85 * 1140) / 2880)
    assert g.loc[11, "trimp"] == 30 and g.loc[11, "n_activities"] == 2
    assert g.loc[12, "duration_s"] == 3000 and g.loc[12, "n_activities"] == 1


@pytest.mark.parametrize("raw, canon", [("Split Squats", "Split Squat"), ("Bulgarian split squat", "Split Squat"),
                                        ("Squat", "Back Squat"), ("Back Squat", "Back Squat")])
def test_split_squat_is_its_own_exercise(raw, canon):
    # single-leg rehab work must not feed the back-squat trend (2026-11-29: 2x6 kg split squats read as a squat)
    assert notes_import.canonical_exercise(raw, None, None) == canon


@pytest.mark.parametrize("title, kg", [("well rested, 69,9 kg", 69.9), ("tired 69,8 kg", 69.8), ("70kg", 70.0),
                                       ("69.5 KG müde", 69.5), ("müde", None), (None, None), ("2x6kg", None),
                                       ("20 kg", None), ("1.5 kg", None)])
def test_body_weight_from_title(title, kg):
    assert notes_import.body_weight(title) == kg


def test_body_weight_stored_per_session():
    text = "Workout 2026\n29.11 69,8 kg\nSquat 4x10 50kg\n\n27.11\nOverhead Press 4x10 32,5kg\n"
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE activities (activity_id INTEGER PRIMARY KEY, calendar_date TEXT, type_key TEXT, duration_s REAL)")
    notes_import.store(db, "Workout 2026", notes_import.parse_note(text, 2026))
    assert sorted(db.execute("SELECT workout_date, body_weight_kg FROM manual_workouts")) == [("2026-11-27", None), ("2026-11-29", 69.8)]
    assert db.execute("SELECT MAX(weight_kg) FROM manual_sets").fetchone()[0] == 50.0  # training weight untouched
