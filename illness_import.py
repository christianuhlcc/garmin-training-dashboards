#!/usr/bin/env python3
"""Import the illness log from the Apple Note "Krank <year>" (one note per year) into garmin.db, table `illnesses`.

    .venv/bin/python illness_import.py                                        # all notes titled "Krank 20xx"
    .venv/bin/python illness_import.py --file notes/krank_2026.txt --title "Krank 2026"

One line per illness, in any order: start, end, kind (free text; it has no effect on any metric).

    3.2 - 9.2 Erkältung      from - to, both days included
    3.2 - Erkältung          still ill (no end yet); "seit 3.2 Erkältung" works too
    3.2 Migräne              one day
    ? 3.2 - 9.2 Grippe       not sure: ignored until the "?" is gone

The year comes from the title. A range that runs past New Year ("28.12 - 4.1") stays in the note of the year it started.
Text after a comma or in brackets is kept as a note. Lines that don't start with a date are ignored.
"""

from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from notes_import import DB_PATH, NOTES_DIR, _safe_date, clean_text, read_apple_notes

TITLE_RE = re.compile(r"krank (20\d\d)", re.I)
MAX_DAYS = 180  # longer = a typo in the month ("19.9 - 3.9" would run into the next year)

SCHEMA = """
CREATE TABLE IF NOT EXISTS illnesses (
    source TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT, kind TEXT, note TEXT, line_raw TEXT, imported_at TEXT,
    PRIMARY KEY (source, start_date, line_raw));  -- end_date NULL = still ill
"""

_D = r"(\d{1,2})\s*\.\s*(\d{1,2})(?:\s*\.\s*(20\d\d|\d\d)(?!\d))?\s*\.?"
LINE_RE = re.compile(rf"^(?P<since>seit\s+|ab\s+)?{_D}(?:\s*(?P<sep>-|–|—|bis\b)\s*(?:{_D})?)?\s*(?P<text>.*)$", re.I)


def _year(raw: str | None, default: int) -> int:
    return default if raw is None else int(raw) + (2000 if len(raw) == 2 else 0)


def parse_line(line: str, year: int, today: date) -> dict:
    """One illness from one line; raises ValueError with the reason if the line makes no sense."""
    m = LINE_RE.match(line)
    if not m:
        raise ValueError("not a date")
    _, d1, m1, y1, sep, d2, m2, y2, text = m.groups()
    start = _safe_date(_year(y1, year), int(m1), int(d1))
    if not start:
        raise ValueError("invalid start date")
    if d2:
        end = _safe_date(_year(y2, start.year), int(m2), int(d2))
        if end and end < start and not y2:
            end = _safe_date(start.year + 1, int(m2), int(d2))
        if not end or end < start:
            raise ValueError("invalid end date")
        if (end - start).days > MAX_DAYS:
            raise ValueError(f"longer than {MAX_DAYS} days")
    else:
        end = None if sep or m.group("since") else start
    if start > today + timedelta(days=1):
        raise ValueError("starts in the future")
    kind, note = re.match(r"([^,(]*)[,(]?\s*(.*?)\)?$", text.strip()).groups()
    return {"start": start, "end": end, "kind": kind.strip(" -–:") or "Krank", "note": note.strip() or None, "line": line}


def parse_note(text: str, year: int, today: date | None = None) -> tuple[list[dict], list[str]]:
    """(illnesses oldest first, problems). Only lines that start with a date (or "seit") count."""
    out, problems = {}, []
    for raw in clean_text(text).split("\n"):
        line = re.sub(r"^[\s•*–-]+", "", raw).strip()
        if not re.match(r"(seit\s+|ab\s+)?\d{1,2}\s*\.\s*\d", line, re.I):
            continue
        try:
            out[line] = parse_line(line, year, today or date.today())
        except ValueError as e:
            problems.append(f"{e}: {line}")
    return sorted(out.values(), key=lambda x: x["start"]), problems


def store(db: sqlite3.Connection, source: str, rows: list[dict]) -> None:
    """Replaces the rows of this note only."""
    db.executescript(SCHEMA)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    with db:
        db.execute("DELETE FROM illnesses WHERE source = ?", (source,))
        db.executemany("INSERT INTO illnesses VALUES (?, ?, ?, ?, ?, ?, ?)",
                       [(source, r["start"].isoformat(), r["end"].isoformat() if r["end"] else None, r["kind"], r["note"], r["line"], now)
                        for r in rows])


def import_note(db: sqlite3.Connection, title: str, text: str) -> bool:
    m = TITLE_RE.fullmatch(title.strip())
    if not m:
        raise SystemExit(f"title must be 'Krank <year>', got {title!r}")
    rows, problems = parse_note(text, int(m.group(1)))
    for p in problems:
        print(f"illness: line skipped, {p}")
    if problems and not rows:
        print(f"illness: '{title}': no usable line, keeping what is stored")
        return False
    store(db, f"Krank {m.group(1)}", rows)
    print(f"illness: '{title}': {len(rows)} entries")
    return not problems


def read_notes() -> list[tuple[str, str]]:
    return [(t, text) for t, text in read_apple_notes("krank 20") if TITLE_RE.fullmatch(t)]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", type=Path, help="parse a plain-text export instead of reading Apple Notes")
    ap.add_argument("--title", help="note title for --file, e.g. 'Krank 2026'")
    args = ap.parse_args()
    if args.file:
        notes = [(args.title or args.file.stem.replace("_", " "), args.file.read_text())]
    else:
        notes = read_notes()
        NOTES_DIR.mkdir(exist_ok=True)
        for t, text in notes:
            (NOTES_DIR / f"{t.lower().replace(' ', '_')}.txt").write_text(text)
    db = sqlite3.connect(DB_PATH)
    ok = [import_note(db, t, text) for t, text in notes]
    db.close()
    return 0 if all(ok) else 1


if __name__ == "__main__":
    sys.exit(main())
