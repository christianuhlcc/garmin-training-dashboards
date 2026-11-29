"""Optional per-day endpoints (food logs) must not fail the run or hold back last_window_end."""

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import garmin_sync as g  # noqa: E402


class FakeApi:
    def get(self, path, **kw):
        if "nutrition-service" in path:
            raise g.ApiError(500, path, "{}")
        if "/hrv-service/" in path and path.endswith("2026-11-29"):
            raise g.ApiError(503, path, "{}")
        if "fitnessage" in path:
            raise g.ApiError(404, path)
        return None


class NullDb:
    def commit(self):
        pass


def test_food_log_errors_are_warnings(monkeypatch):
    for kind, (fetch, _store) in list(g.PER_DAY.items()):
        monkeypatch.setitem(g.PER_DAY, kind, (fetch, lambda db, day, p: None))
    errors, warnings = [], []
    g.sync_per_day(FakeApi(), NullDb(), date(2026, 11, 28), date(2026, 11, 29), errors, warnings)
    assert len(warnings) == 2 and all("nutrition-service" in w for w in warnings)
    assert len(errors) == 1 and "hrv-service" in errors[0]   # a real endpoint still fails the run; 404 is ignored
