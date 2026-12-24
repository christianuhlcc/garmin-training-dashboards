#!/usr/bin/env python3
"""Import the SQLite backup (Workout.db) of the workout app used 2019-2024 into the manual strength tables of garmin.db.

    python workout_app_import.py path/to/Workout.db [--dry-run] [--db garmin.db]

Same tables as notes_import.py (manual_workouts / manual_sets), stored with source = 'workout_app'. Re-running replaces
those rows only (idempotent); the Apple Note and Fitbod imports never touch them. Stdlib only, reads the backup read-only.

- One app session = one manual_workouts row (two on one day stay two); title = the training program.
- reps <= 0 means the set was planned but not done: kept, flagged `skipped`, never counted.
- weight 0 means bodyweight (NULL), as in the other imports. All lifts are barbell or bodyweight, so implements = 1.
- The app repeats the last body weight on every session. Only a changed value is taken as a weigh-in.
- Session length goes into `comments`, unless the timer was obviously left running (> MAX_MINUTES).
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from datetime import datetime, timezone
from itertools import groupby
from pathlib import Path
from zoneinfo import ZoneInfo

import notes_import as ni

SOURCE = "workout_app"
TZ = ZoneInfo("Europe/Berlin")
MAX_MINUTES = 150

APP_NAMES = {
    "Squat": "Back Squat", "Front Squat": "Front Squat", "Deadlift": "Deadlift", "Sumo Deadlift": "Sumo Deadlift",
    "Bench Press": "Bench Press", "Close Grip Bench Press": "Close-Grip Bench Press",
    "Incline Bench Press": "Incline Bench Press", "Overhead Press": "Overhead Press", "Barbell Row": "Barbell Row",
    "Chinups": "Chin-up", "Curls": "Barbell Curl",
}


def read_backup(path: Path) -> list[dict]:
    """Sessions, oldest first, each with its sets in training order."""
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        weights = {r["date"]: r["weight"] for r in con.execute("SELECT date, weight FROM body_weight")}
        sets: dict[int, list] = {}
        for r in con.execute("SELECT x.*, e.exercise_name AS name FROM history_exercises x "
                             "JOIN exercises e ON e.id = x.exercise_id "
                             "ORDER BY x.history_id, x.exercise_number, x.set_number"):
            sets.setdefault(r["history_id"], []).append(r)
        sessions, last_bw = [], None
        for h in con.execute("SELECT h.*, p.routine FROM history h LEFT JOIN programs p ON p.id = h.program_id "
                             "ORDER BY h.date"):
            bw = round(weights[h["date"]], 1) if weights.get(h["date"]) else None
            minutes = round((h["duration"] or 0) / 60)
            sessions.append({"ts": datetime.fromtimestamp(h["date"] / 1000, TZ), "title": h["routine"],
                             "minutes": minutes if 0 < minutes <= MAX_MINUTES else None,
                             "body_weight": bw if bw != last_bw else None, "sets": sets.get(h["id"], [])})
            last_bw = bw or last_bw
        return sessions
    finally:
        con.close()


def rows_for(session: dict, wid: int) -> tuple[list[tuple], list[str]]:
    rows, lines = [], []
    day = session["ts"].date().isoformat()
    for ex_no, (_, group) in enumerate(groupby(session["sets"], key=lambda r: r["exercise_number"]), 1):
        parts = []
        for set_no, r in enumerate(group, 1):
            name = r["name"]
            reps = r["reps"] if r["reps"] and r["reps"] > 0 else None
            weight = r["weightkg"] if r["weightkg"] and r["weightkg"] > 0 else None
            note = f"target {r['max_reps']}" if reps and r["max_reps"] and reps < r["max_reps"] else None
            text = f"{reps or '-'}{f'x{weight:g}' if weight else ''}"
            rows.append((wid, day, ex_no, set_no, APP_NAMES.get(name, name), name, reps, weight, 1 if weight else None,
                         weight, 0, 0, 0 if reps else 1, None if reps else "planned, not done", note, f"{name} {text}"))
            parts.append(text)
        lines.append(f"{name}: " + " / ".join(parts))
    return rows, lines


def store(db: sqlite3.Connection, sessions: list[dict]) -> tuple[int, int]:
    """Replace this source's rows. Returns (counted sets, sets planned but not done)."""
    db.executescript(ni.SCHEMA)
    db.executescript(ni.VIEWS)
    db.execute("DELETE FROM manual_sets WHERE workout_id IN (SELECT workout_id FROM manual_workouts WHERE source = ?)", (SOURCE,))
    db.execute("DELETE FROM manual_workouts WHERE source = ?", (SOURCE,))
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    counted = skipped = 0
    for s in sessions:
        day = s["ts"].date().isoformat()
        wid = int(day.replace("-", "")) * 10 + 1
        while db.execute("SELECT 1 FROM manual_workouts WHERE workout_id = ?", (wid,)).fetchone():
            wid += 1
        rows, lines = rows_for(s, wid)
        db.executemany(f"INSERT INTO manual_sets VALUES ({', '.join('?' * 16)})", rows)
        n = sum(not r[12] for r in rows)
        counted, skipped = counted + n, skipped + len(rows) - n
        db.execute("INSERT INTO manual_workouts (workout_id, source, workout_date, date_raw, title, comments, n_exercises, "
                   "n_sets, raw_block, imported_at, body_weight_kg) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                   (wid, SOURCE, day, s["ts"].isoformat(timespec="seconds"), s["title"],
                    f"{s['minutes']} min" if s["minutes"] else None, len(lines), n, "\n".join(lines), now, s["body_weight"]))
    ni.link_garmin(db)
    db.commit()
    return counted, skipped


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("backup", type=Path)
    ap.add_argument("--db", type=Path, default=ni.DB_PATH, help="target database (default: garmin.db)")
    ap.add_argument("--dry-run", action="store_true", help="read and summarise, write nothing")
    args = ap.parse_args()
    sessions = read_backup(args.backup)
    if not sessions:
        raise SystemExit(f"{args.backup.name}: no sessions found")
    unknown = sorted({r["name"] for s in sessions for r in s["sets"]} - APP_NAMES.keys())
    print(f"{SOURCE}: {len(sessions)} sessions ({sessions[0]['ts']:%Y-%m-%d} to {sessions[-1]['ts']:%Y-%m-%d}), "
          f"{sum(len(s['sets']) for s in sessions)} set rows" + (f"; unmapped names (kept as spelled): {unknown}" if unknown else ""))
    if args.dry_run:
        return
    db = sqlite3.connect(args.db)
    counted, skipped = store(db, sessions)
    db.close()
    print(f"{SOURCE}: stored {counted} counted sets, {skipped} planned but not done (kept, not counted)")


if __name__ == "__main__":
    sys.exit(main())
