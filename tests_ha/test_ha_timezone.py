"""Calendar times in Home Assistant's zone (Europe/Stockholm) on a UTC system.

Vklass gives wall-clock times without a zone. They must come out of the calendar entity
with the Stockholm offset of their date, also over a daylight saving change and midnight.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import STUDENT_A, FakeVklassClient, make_entry


@pytest.fixture(autouse=True)
def utc_system() -> Iterator[None]:
    """The operating system in UTC, as in a container."""
    old = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()
    yield
    if old is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = old
    time.tzset()


async def _events(hass: HomeAssistant, start: datetime, end: datetime) -> list[dict]:
    entity_id = next(
        s.entity_id
        for s in hass.states.async_all("calendar")
        if s.entity_id.endswith("_a_schedule")
    )
    result = await hass.services.async_call(
        "calendar",
        "get_events",
        {"entity_id": entity_id, "start_date_time": start, "end_date_time": end},
        blocking=True,
        return_response=True,
    )
    return result[entity_id]["events"]


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_event_over_midnight_into_summer_time(
    hass: HomeAssistant, fake_client: FakeVklassClient, freezer: FrozenDateTimeFactory
) -> None:
    # Friday before the spring change, in the evening Stockholm time
    freezer.move_to(datetime(2026, 3, 27, 18, tzinfo=UTC))
    fake_client.calendar[STUDENT_A] = [
        {
            "title": "Night hike",
            "start": "2026-03-28T22:00:00",
            "end": "2026-03-29T04:00:00",
            "category": "other",
            "cancelled": False,
            "all_day": False,
        },
        {
            "title": "Lesson",
            "start": "2026-03-30T08:00:00",
            "end": "2026-03-30T09:00:00",
            "category": "lecture",
            "cancelled": False,
            "all_day": False,
        },
    ]
    entry = await _setup(hass)
    assert str(dt_util.get_default_time_zone()) == "Europe/Stockholm"

    zone = dt_util.get_default_time_zone()
    events = await _events(
        hass,
        datetime(2026, 3, 28, tzinfo=zone),
        datetime(2026, 3, 31, tzinfo=zone),
    )
    by_title = {e["summary"]: e for e in events}
    # Winter time before the change, summer time after
    assert by_title["Night hike"]["start"] == "2026-03-28T22:00:00+01:00"
    assert by_title["Night hike"]["end"] == "2026-03-29T04:00:00+02:00"
    assert by_title["Lesson"]["start"] == "2026-03-30T08:00:00+02:00"

    # The event passing midnight is found when asking for the next day only
    sunday = await _events(
        hass,
        datetime(2026, 3, 29, tzinfo=zone),
        datetime(2026, 3, 30, tzinfo=zone),
    )
    assert [e["summary"] for e in sunday] == ["Night hike"]

    # Asked in UTC: 06:00 UTC on Monday is 08:00 summer time
    monday = await _events(
        hass,
        datetime(2026, 3, 30, 6, tzinfo=UTC),
        datetime(2026, 3, 30, 6, 30, tzinfo=UTC),
    )
    assert [e["summary"] for e in monday] == ["Lesson"]

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_winter_lesson_has_the_winter_offset(
    hass: HomeAssistant, fake_client: FakeVklassClient, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(datetime(2026, 12, 14, 6, tzinfo=UTC))
    fake_client.calendar[STUDENT_A] = [
        {
            "title": "Lesson",
            "start": "2026-12-14T08:00:00",
            "end": "2026-12-14T09:00:00",
            "category": "lecture",
            "cancelled": False,
            "all_day": False,
        }
    ]
    entry = await _setup(hass)
    zone = dt_util.get_default_time_zone()
    events = await _events(
        hass,
        datetime(2026, 12, 14, tzinfo=zone),
        datetime(2026, 12, 14, tzinfo=zone) + timedelta(days=1),
    )
    assert [e["start"] for e in events] == ["2026-12-14T08:00:00+01:00"]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
