from datetime import date

import notes_import as n

OVER = "Workout 2026\n\n2.1\nBench 3x9 50kg\n\n26.12\nPullups 5/5/4\n\n24.12\nBench 3x9 50kg\n\n26.4\nSquat 3x8 50kg\n"


def _dates(text, year, today):
    return [s["date"].isoformat() for s in n.parse_note(text, year, today)]


def test_note_that_runs_past_new_year_keeps_its_dates():
    assert _dates(OVER, 2026, date(2027, 1, 2)) == ["2027-01-02", "2026-12-26", "2026-12-24", "2026-04-26"]


def test_new_note_with_december_tail_and_plain_note_are_unchanged():
    assert _dates(OVER.replace("2026", "2027"), 2027, date(2027, 1, 2)) == ["2027-01-02", "2026-12-26", "2026-12-24", "2026-04-26"]
    assert _dates("26.12\nPullups 5/4\n\n24.12\nBench 3x9 50kg\n", 2026, date(2026, 12, 26)) == ["2026-12-26", "2026-12-24"]
