"""Workout app backup -> manual_* tables. Run: garmin-dashboards/.venv/bin/python -m pytest tests"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import notes_import as ni
import workout_app_import as wa


def ms(*args):
    return int(datetime(*args, tzinfo=wa.TZ).timestamp() * 1000)


@pytest.fixture
def backup(tmp_path):
    path = tmp_path / "Workout.db"
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE history (id integer primary key, date integer, program_id integer, duration integer);
        CREATE TABLE programs (id integer primary key, routine text);
        CREATE TABLE exercises (id integer primary key, exercise_name text);
        CREATE TABLE body_weight (id integer primary key, date integer, weight double);
        CREATE TABLE history_exercises (id integer primary key, history_id integer, exercise_id integer, weightkg real,
            reps integer, max_reps integer, set_number integer, exercise_number integer);
        INSERT INTO programs VALUES (1, '5x5');
        INSERT INTO exercises VALUES (1, 'Squat'), (2, 'Chinups');
    """)
    days = [ms(2019, 2, 3, 18, 0), ms(2019, 2, 3, 18, 40), ms(2019, 2, 5, 0, 30)]
    con.executemany("INSERT INTO history VALUES (?, ?, 1, ?)", zip((1, 2, 3), days, (1800, 448578, 2400)))
    con.executemany("INSERT INTO body_weight (date, weight) VALUES (?, ?)", zip(days, (65.000000000000014, 65.0, 64.2)))
    con.executemany("INSERT INTO history_exercises (history_id, exercise_id, weightkg, reps, max_reps, set_number, "
                    "exercise_number) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [(1, 1, 60, 5, 5, 1, 1), (1, 1, 60, 3, 5, 2, 1), (1, 1, 60, -1, 5, 3, 1),
                     (2, 2, 0, 8, 8, 1, 1), (3, 1, 62.5, 5, 5, 1, 1)])
    con.commit()
    con.close()
    return path


def test_import(backup):
    db = sqlite3.connect(":memory:")
    db.executescript(ni.SCHEMA)
    db.execute("INSERT INTO manual_workouts (workout_id, source, workout_date) VALUES (202604261, 'Workout 2026', '2026-04-26')")
    db.execute("CREATE TABLE activities (activity_id, calendar_date, start_time_local, duration_s, avg_hr, max_hr, calories, "
               "total_sets, total_reps, body_battery_delta, type_key)")
    for _ in range(2):  # re-running replaces, never duplicates
        assert wa.store(db, wa.read_backup(backup)) == (4, 1)
    assert db.execute("SELECT workout_id, comments, body_weight_kg, n_sets FROM manual_workouts WHERE source = ? "
                      "ORDER BY workout_id", (wa.SOURCE,)).fetchall() == [
        (201902031, "30 min", 65.0, 2),   # skipped set not counted
        (201902032, None, None, 1),       # timer left running; body weight only repeated
        (201902051, "40 min", 64.2, 1)]   # 00:30 local time stays on the local day
    assert db.execute("SELECT exercise, reps, weight_kg, implements, skipped, note FROM manual_sets "
                      "ORDER BY workout_id, set_no").fetchall() == [
        ("Back Squat", 5, 60, 1, 0, None), ("Back Squat", 3, 60, 1, 0, "target 5"), ("Back Squat", None, 60, 1, 1, None),
        ("Chin-up", 8, None, None, 0, None), ("Back Squat", 5, 62.5, 1, 0, None)]
    assert db.execute("SELECT COUNT(*) FROM manual_workouts WHERE source = 'Workout 2026'").fetchone() == (1,)
