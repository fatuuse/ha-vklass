"""Models, precomputed next calendar event and warn-once logging. Invented data only."""

from __future__ import annotations

import importlib
import logging
import pathlib
import sys
import types
from datetime import datetime

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _fakeha

_fakeha.install()

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = "vklass_under_test_round2"
_pkg = types.ModuleType(PKG)
_pkg.__path__ = [str(ROOT / "custom_components" / "vklass")]
sys.modules[PKG] = _pkg

summaries = importlib.import_module(f"{PKG}.summaries")
models = importlib.import_module(f"{PKG}.models")

NOW = datetime(2026, 11, 3, 10, 0)


def _event(start: str, end: str, category: str = "Lektion", cancelled: bool = False):
    return {
        "start": start,
        "end": end,
        "category": category,
        "cancelled": cancelled,
        "all_day": False,
    }


def test_next_event_skips_ended_cancelled_and_disallowed():
    events = [
        _event("2026-11-03T08:00:00", "2026-11-03T09:00:00"),
        _event("2026-11-03T10:30:00", "2026-11-03T11:00:00", cancelled=True),
        _event("2026-11-03T10:45:00", "2026-11-03T11:15:00", category="Annat"),
        _event("2026-11-03T13:00:00", "2026-11-03T14:00:00"),
        _event("2026-11-03T11:30:00", "2026-11-03T12:00:00"),
    ]
    best = summaries.next_calendar_event(events, NOW, {"Lektion"}, False)
    assert best is not None
    assert best["start"] == "2026-11-03T11:30:00"


def test_next_event_is_none_without_events():
    assert summaries.next_calendar_event([], NOW, {"Lektion"}, False) is None


def test_news_summary_attributes_roundtrip():
    summary = models.NewsSummary(count=1, articles=[{"id": 1}], latest_text="x")
    assert summary.as_attributes() == {
        "count": 1,
        "articles": [{"id": 1}],
        "latest_text": "x",
    }


def test_absence_result_values_are_stable():
    assert models.AbsenceReportResult("reported") is models.AbsenceReportResult.REPORTED
    assert models.AbsenceReportResult.ALREADY_ABSENT == "already_absent"


def test_repeated_source_failure_warns_once(caplog):
    coordinator_module = importlib.import_module(f"{PKG}.coordinator")
    coordinator = coordinator_module.VklassCoordinator.__new__(
        coordinator_module.VklassCoordinator
    )
    coordinator._failing_sources = set()
    err = importlib.import_module(f"{PKG}.api").VklassConnectionError("boom")
    with caplog.at_level(logging.DEBUG):
        for _ in range(3):
            coordinator._log_source_failure("care", "care schedule", err)
    levels = [r.levelno for r in caplog.records if "care schedule" in r.getMessage()]
    assert levels == [logging.WARNING, logging.DEBUG, logging.DEBUG]
