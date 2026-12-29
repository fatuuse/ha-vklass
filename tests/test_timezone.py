"""Vklass' times are wall-clock times in Home Assistant's zone, not the system's.

Home Assistant runs in Europe/Stockholm here and the operating system in UTC, as in a
container. Covers daylight saving time and calendar events that pass midnight.
"""

from __future__ import annotations

import importlib
import os
import pathlib
import sys
import time
import types
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _fakeha

_fakeha.install()

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = "vklass_under_test_platforms"
if PKG not in sys.modules:
    _pkg = types.ModuleType(PKG)
    _pkg.__path__ = [str(ROOT / "custom_components" / "vklass_guardian")]
    _pkg.VklassConfigEntry = object  # type: ignore[attr-defined]
    sys.modules[PKG] = _pkg
    sys.modules[f"{PKG}.entity"] = types.SimpleNamespace(  # type: ignore[assignment]
        VklassChildEntity=type("VklassChildEntity", (), {}),
        async_add_child_entities=lambda *a, **k: None,
    )

clock = importlib.import_module(f"{PKG}.clock")
coordinator_module = importlib.import_module(f"{PKG}.coordinator")
files = importlib.import_module(f"{PKG}.files")

STOCKHOLM = ZoneInfo("Europe/Stockholm")


@pytest.fixture(autouse=True)
def stockholm_on_a_utc_system() -> Iterator[None]:
    """Home Assistant in Europe/Stockholm, the operating system in UTC."""
    old_tz = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    clock.set_time_zone(STOCKHOLM)
    yield
    if old_tz is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old_tz
    time.tzset()


def test_the_system_really_runs_in_utc():
    assert datetime.now().astimezone().utcoffset() == timedelta(0)


def test_now_is_stockholm_time_not_system_time():
    expected = datetime.now(STOCKHOLM).replace(tzinfo=None)
    assert abs(clock.now() - expected) < timedelta(seconds=5)
    # Stockholm is one or two hours ahead of the UTC system
    system_now = datetime.now(UTC).astimezone().replace(tzinfo=None)
    ahead = clock.now() - system_now
    assert timedelta(minutes=55) < ahead < timedelta(hours=2, minutes=5)


def test_winter_and_summer_offsets():
    assert clock.aware(datetime(2026, 1, 15, 12)).utcoffset() == timedelta(hours=1)
    assert clock.aware(datetime(2026, 7, 15, 12)).utcoffset() == timedelta(hours=2)
    # Same instant whatever zone it came in
    utc = datetime(2026, 7, 15, 10, tzinfo=UTC)
    assert clock.aware(utc) == utc
    assert clock.aware(utc).hour == 12


def test_spring_forward_night_is_an_hour_shorter():
    # 29 March 2026: the clocks go from 02:00 to 03:00
    evening, morning = datetime(2026, 3, 28, 22), datetime(2026, 3, 29, 8)
    assert clock.elapsed(evening, morning) == timedelta(hours=9)
    # Plain subtraction would give wall-clock time
    assert morning - evening == timedelta(hours=10)


def test_fall_back_night_is_an_hour_longer():
    # 25 October 2026: the clocks go from 03:00 back to 02:00
    evening, morning = datetime(2026, 10, 24, 22), datetime(2026, 10, 25, 8)
    assert clock.elapsed(evening, morning) == timedelta(hours=11)


def test_calendar_window_starts_at_local_midnight_across_dst():
    # Thursday before the spring change: the window ends two weeks later, in summer time
    start, end = coordinator_module.calendar_window(datetime(2026, 3, 26, 9, 30))
    assert start == datetime(2026, 3, 23, tzinfo=STOCKHOLM)
    assert start.utcoffset() == timedelta(hours=1)
    assert (end.month, end.day, end.hour) == (4, 9, 0)
    assert end.utcoffset() == timedelta(hours=2)
    # Sent to Vklass with the Stockholm offset, not the system's UTC
    assert start.isoformat() == "2026-03-23T00:00:00+01:00"


def test_event_passing_midnight_overlaps_both_days():
    event = {"start": "2026-12-25T22:00:00", "end": "2026-12-26T02:00:00"}
    christmas = datetime(2026, 12, 25, tzinfo=STOCKHOLM)
    boxing_day = datetime(2026, 12, 26, tzinfo=STOCKHOLM)
    assert coordinator_module._overlaps(event, christmas, boxing_day)
    assert coordinator_module._overlaps(
        event, boxing_day, boxing_day + timedelta(days=1)
    )
    assert not coordinator_module._overlaps(
        event, boxing_day + timedelta(days=1), boxing_day + timedelta(days=2)
    )
    # Home Assistant may ask in UTC: 26 Dec 00:00 Stockholm is 25 Dec 23:00 UTC
    in_utc = datetime(2026, 12, 25, 23, tzinfo=UTC)
    assert coordinator_module._overlaps(event, in_utc, in_utc + timedelta(hours=1))
    # An hour before 22:00 Stockholm is 20:00 UTC: not yet
    early = datetime(2026, 12, 25, 20, tzinfo=UTC)
    assert not coordinator_module._overlaps(event, early, early + timedelta(hours=1))


def test_event_passing_midnight_into_summer_time():
    # 22:00 to 04:00 over the spring change: five hours, not six
    event = {"start": "2026-03-28T22:00:00", "end": "2026-03-29T04:00:00"}
    start = datetime.fromisoformat(event["start"])
    end = datetime.fromisoformat(event["end"])
    assert clock.elapsed(start, end) == timedelta(hours=5)
    assert coordinator_module._overlaps(
        event,
        datetime(2026, 3, 29, 1, 30, tzinfo=UTC),  # 03:30 summer time
        datetime(2026, 3, 29, 1, 45, tzinfo=UTC),
    )


def test_attachment_month_from_a_timestamp_uses_stockholm():
    # 31 January 23:30 UTC is already 1 February in Stockholm
    seconds = datetime(2026, 1, 31, 23, 30, tzinfo=UTC).timestamp()
    assert clock.from_timestamp(seconds).strftime("%Y-%m") == "2026-02"


def test_today_follows_stockholm_around_midnight():
    # The system's date may lag Stockholm's by an hour or two after midnight
    assert clock.today() == datetime.now(STOCKHOLM).date()
    assert isinstance(clock.today(), date)


def test_next_lesson_wakeup_counts_real_time_over_dst():
    """The timer after the spring change night must not fire an hour late."""
    delays = []
    coordinator = object.__new__(coordinator_module.VklassCoordinator)
    coordinator.hass = None
    coordinator._boundary_unsub = None
    original_now, original_call_later = clock.now, coordinator_module.async_call_later
    clock.now = lambda: datetime(2026, 3, 28, 22)  # type: ignore[assignment]
    coordinator_module.async_call_later = lambda hass, delay, action: (
        delays.append(delay) or (lambda: None)
    )
    try:
        child = coordinator_module.ChildData(
            id=1,
            name="Alex",
            calendar_events=[
                {
                    "category": "lecture",
                    "start": "2026-03-29T07:50:00",
                    "end": "2026-03-29T08:30:00",
                }
            ],
        )
        coordinator._schedule_next_boundary({"1": child})
    finally:
        clock.now = original_now  # type: ignore[assignment]
        coordinator_module.async_call_later = original_call_later
    # 22:00 to 08:00 (07:50 + 10 min) over the night is 9 hours, plus one second
    assert delays == [9 * 3600 + 1]
