import sqlite3
from datetime import date

import pytest

import illness_import as ii

TODAY = date(2026, 12, 30)


def _p(line, year=2026):
    r = ii.parse_line(line, year, TODAY)
    return r["start"].isoformat(), r["end"] and r["end"].isoformat(), r["kind"]


@pytest.mark.parametrize("line, expected", [
    ("3.2 - 9.2 Erkältung", ("2026-02-03", "2026-02-09", "Erkältung")),
    ("3.2.-9.2. Erkältung", ("2026-02-03", "2026-02-09", "Erkältung")),
    ("03.02.2026 – 09.02.26 Grippe", ("2026-02-03", "2026-02-09", "Grippe")),
    ("3.2 bis 9.2 Magen-Darm", ("2026-02-03", "2026-02-09", "Magen-Darm")),
    ("3.2 Migräne", ("2026-02-03", "2026-02-03", "Migräne")),
    ("28.12 - Erkältung", ("2026-12-28", None, "Erkältung")),
    ("28.12 -", ("2026-12-28", None, "Krank")),
    ("seit 28.12 Erkältung", ("2026-12-28", None, "Erkältung")),
    ("28.12 - 4.1 Grippe", ("2026-12-28", "2027-01-04", "Grippe")),
    ("3.2 - 9.2", ("2026-02-03", "2026-02-09", "Krank"))])
def test_lines(line, expected):
    assert _p(line) == expected


def test_extra_text_is_a_note():
    r = ii.parse_line("3.2 - 9.2 Grippe, mit Fieber", 2026, TODAY)
    assert (r["kind"], r["note"]) == ("Grippe", "mit Fieber")
    assert ii.parse_line("3.2 Grippe (Test positiv)", 2026, TODAY)["note"] == "Test positiv"


@pytest.mark.parametrize("line", ["31.2 - 3.3 Grippe", "19.9 - 3.9 Grippe", "3.2 - 40.2 Grippe"])
def test_typos_are_reported_not_guessed(line):
    rows, problems = ii.parse_note(line, 2026, TODAY)
    assert rows == [] and len(problems) == 1


def test_future_start_is_reported():
    assert ii.parse_note("3.2 Grippe", 2027, TODAY)[1]


def test_note_ignores_title_questions_and_text():
    note = "Krank 2026\n\nFormat: Start - Ende Art\n\n• 5.5\u00a0- 7.5 Grippe\n? 1.3 - 4.3 Erkältung\n3.2 - 9.2 Erkältung\n"
    rows, problems = ii.parse_note(note, 2026, TODAY)
    assert [r["start"].isoformat() for r in rows] == ["2026-02-03", "2026-05-05"] and problems == []


def test_import_replaces_only_its_year_and_survives_a_broken_note():
    db = sqlite3.connect(":memory:")
    starts = lambda: [r[0] for r in db.execute("SELECT start_date FROM illnesses ORDER BY 1")]  # noqa: E731
    assert ii.import_note(db, "Krank 2025", "1.3 Grippe") and ii.import_note(db, "Krank 2026", "3.2 Grippe\n5.5 Migräne")
    assert ii.import_note(db, "Krank 2026", "3.2 - 4.2 Grippe")
    assert starts() == ["2025-03-01", "2026-02-03"]
    assert not ii.import_note(db, "Krank 2026", "99.9 Grippe")
    assert starts() == ["2025-03-01", "2026-02-03"]
    assert ii.import_note(db, "Krank 2026", "Krank 2026\n")          # emptied on purpose
    assert starts() == ["2025-03-01"]
