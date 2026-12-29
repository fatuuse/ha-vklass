"""Local time in Home Assistant's time zone.

Vklass gives times without a time zone: they are wall-clock times in Sweden. The integration
keeps them naive and compares them with "now" as a naive wall-clock time in the same zone.
That zone is Home Assistant's configured time zone, not the operating system's: the two
differ, for example, in a container that runs in UTC.

Kept free of Home Assistant imports, so the API client can use it. The coordinator sets the
zone from Home Assistant (see set_time_zone).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, tzinfo
from typing import Final
from zoneinfo import ZoneInfo

# Vklass is Swedish: the zone until Home Assistant's is set
DEFAULT_ZONE: Final = ZoneInfo("Europe/Stockholm")

_zone: tzinfo = DEFAULT_ZONE


def set_time_zone(zone: tzinfo) -> None:
    """Use Home Assistant's configured time zone."""
    global _zone
    _zone = zone


def zone() -> tzinfo:
    """The time zone wall-clock times are in."""
    return _zone


def now() -> datetime:
    """Now as a naive wall-clock time in the zone, comparable with Vklass' times."""
    return datetime.now(_zone).replace(tzinfo=None)


def today() -> date:
    """Today in the zone."""
    return now().date()


def aware(value: datetime) -> datetime:
    """A naive wall-clock time in the zone as an aware datetime; aware ones are converted.

    Daylight saving time is applied for the date: 12:00 is +01:00 in winter, +02:00 in summer.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=_zone)
    return value.astimezone(_zone)


def from_timestamp(seconds: float) -> datetime:
    """A Unix timestamp as a naive wall-clock time in the zone."""
    return datetime.fromtimestamp(seconds, _zone).replace(tzinfo=None)


def elapsed(start: datetime, end: datetime) -> timedelta:
    """Real time between two wall-clock times in the zone, daylight saving time included.

    Subtracting two datetimes in the same zone gives wall-clock time: 22:00 to 08:00 over
    the spring change is 10 hours that way, but only 9 really pass.
    """
    return timedelta(seconds=aware(end).timestamp() - aware(start).timestamp())
