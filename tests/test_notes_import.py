"""Canonical exercise names of the note parser."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import notes_import as ni


@pytest.mark.parametrize("name, expected", [
    ("Cable Fly", "Cable Fly"), ("Cable Row", "Cable Row"), ("Cable Curl", "Cable Curl"),
    ("Cable Lateral Raise", "Cable Lateral Raise"), ("Cable Lat Raise", "Cable Lateral Raise"),
    ("Cable Overhead Triceps Extension", "Cable Overhead Triceps Extension"),
    ("Straight-Arm Pulldown", "Straight-Arm Pulldown"), ("Lat Pulldown", "Lat Pulldown"), ("Face Pulls", "Face Pull"),
    ("Row", "Barbell Row"), ("Curls", "Barbell Curl"), ("DB Lat Raise", "DB Lateral Raise"),
    ("Overhead Triceps", "Overhead Triceps Extension"), ("Pullups", "Pull-up"), ("Klimmzüge", "Pull-up")])
def test_cable_lifts_are_their_own_exercises(name, expected):
    assert ni.canonical_exercise(name, 1, 20.0) == expected
