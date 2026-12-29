"""Data coordinator for Vklass.

Three kinds of work:
- a full refresh at FULL_REFRESH_HOURS and at start-up (network),
- a presence refresh every PRESENCE_INTERVAL during school start (welcome page and care schedule only),
- a recompute every RECOMPUTE_INTERVAL (no network), so values that depend on the clock (today, the lunch
  switch at 15:00, the week shown on Saturdays, the next lesson) stay right between refreshes.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import clock
from .api import (
    VklassAuthError,
    VklassConnectionError,
    VklassContactConfirmationError,
    VklassNotAvailableError,
    assignment_url,
    client_for_data,
)
from .const import (
    ASSIGNMENT_DETAILS_PER_REFRESH,
    ATTACHMENT_CACHE_MB_RANGE,
    ATTACHMENT_DAYS_RANGE,
    CALENDAR_CATEGORIES,
    CALENDAR_DAYS,
    CALENDAR_RANGE_CACHE_TTL,
    CARE_ISSUE_AFTER,
    CONF_AUTH_METHOD,
    CONTACT_CONFIRM_URL,
    COOKIE_AUTH_METHODS,
    DATA_CARE_FAILING_SINCE,
    DATA_COOKIE,
    DATA_KNOWN_CHILDREN,
    DATA_SCHOOL_IDS,
    DATA_SESSION,
    DOMAIN,
    FAILED_REFRESH_RETRY,
    FULL_REFRESH_HOURS,
    KEEPALIVE_QUIET_END_HOUR,
    KEEPALIVE_QUIET_START_HOUR,
    LIGHT_REFRESH_RANGE,
    NEWS_DAYS_RANGE,
    ONLINE_LOOKUP_TTL,
    OPTION_ATTACHMENT_CACHE_MB,
    OPTION_ATTACHMENT_DAYS,
    OPTION_CALENDAR_CATEGORIES,
    OPTION_HIDE_MULTIDAY_ALLDAY,
    OPTION_LIGHT_REFRESH,
    OPTION_NEWS_DAYS,
    OPTION_SCHOOL_IDS,
    PRESENCE_INTERVAL,
    RECOMPUTE_INTERVAL,
    SCHOOL_DATA_WEEKDAY,
    STALE_DEVICE_REFRESHES,
    STATUS_URL,
    WEEKEND_LIGHT_REFRESH_HOUR,
)
from .cookies import new_cookie_jar
from .events import Snapshot, VklassEvent, diff, snapshot
from .files import (
    AttachmentCache,
    FileRef,
    VklassAttachments,
    add_media_ids,
    cache_directory,
    day_of,
    file_ref,
    first_name,
    month_of,
)
from .models import (
    AbsenceReport,
    AbsenceReportResult,
    AssignmentDetails,
    CalendarItem,
    CareChild,
    ChildData,
    LeaveApplication,
    NewsFile,
    NewsItem,
    Scoreboard,
    VklassData,
)
from .settings import bounded_option
from .summaries import (
    absence_calendar_items,
    at_school,
    care_today,
    is_presence_window,
    leave_calendar_items,
    next_calendar_event,
    next_lesson_boundary,
    parse_attendance,
    shown_caretime,
    shown_week_monday,
    summarize_absences,
    summarize_assignments,
    summarize_calendar,
    summarize_care,
    summarize_courses,
    summarize_grades,
    summarize_menu,
    summarize_news,
)

_LOGGER = logging.getLogger(__name__)


def calendar_window(now: datetime) -> tuple[datetime, datetime]:
    """From Monday this week to CALENDAR_DAYS after today, with the local time zone."""
    midnight = clock.aware(now.replace(hour=0, minute=0, second=0, microsecond=0))
    return (
        midnight - timedelta(days=midnight.weekday()),
        midnight + timedelta(days=CALENDAR_DAYS),
    )


def _overlaps(event: CalendarItem, start: datetime, end: datetime) -> bool:
    """Whether an event (local times without zone) overlaps the range [start, end)."""
    try:
        begins = clock.aware(datetime.fromisoformat(event["start"]))
        raw_end = event.get("end")
        ends = (
            clock.aware(datetime.fromisoformat(raw_end))
            if raw_end
            else begins + timedelta(hours=1)
        )
    except (KeyError, ValueError):
        return False
    return begins < end and ends > start


def _recompute(
    children: dict[str, ChildData], now: datetime, options: Mapping[str, Any]
) -> None:
    """Derive time-dependent values from stored raw data. Makes no network calls."""
    allowed = set(options.get(OPTION_CALENDAR_CATEGORIES, CALENDAR_CATEGORIES))
    hide_multiday = bool(options.get(OPTION_HIDE_MULTIDAY_ALLDAY, False))
    for child in children.values():
        child.absence_events = absence_calendar_items(child.absence_reports)
        child.leave_events = leave_calendar_items(child.leave_applications)
        child.next_calendar_event = next_calendar_event(
            [
                *(child.calendar_events or []),
                *child.absence_events,
                *child.leave_events,
            ],
            now,
            allowed,
            hide_multiday,
        )
        child.apply(summarize_calendar(child.calendar_events or [], now))
        child.apply(summarize_assignments(child.calendar_events or [], now))
        state, shown_time = parse_attendance(child.check)
        child.attendance_state = state.value if state is not None else None
        child.attendance_time = shown_time
        child.at_school = at_school(child.check, child.caretime_date, now.date())
        child.apply(summarize_care(child.care_raw, now.date()))
        child.caretime_shown = shown_caretime(
            child.caretime, child.caretime_date, child.care_today, now.date()
        )
        child.apply(summarize_menu(child.food or {}, now))
        reports = child.absence_reports
        if reports is None:
            child.apply(summarize_absences(None, child.id, now))
        else:
            by_id = {child.id: reports} if child.id is not None else {}
            child.apply(summarize_absences(by_id, child.id, now))


type VklassConfigEntry = ConfigEntry[VklassCoordinator]


class VklassCoordinator(DataUpdateCoordinator[VklassData]):
    """Polls Vklass for all children, news, scoreboard and school data."""

    # Always set: the coordinator is created for one entry
    config_entry: VklassConfigEntry

    def __init__(self, hass: HomeAssistant, entry: VklassConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            # No interval polling. Full refreshes run at fixed times, see async_start.
            update_interval=None,
        )
        # Vklass' times are wall-clock times: compare them in Home Assistant's time zone,
        # not the operating system's
        clock.set_time_zone(dt_util.get_default_time_zone())
        # A private session per config entry, so each account's cookies stay isolated from
        # one another and from any other integration using the shared HA session.
        # Cookie values unquoted: quoted ones make Vklass refuse the sign-in (see cookies.py)
        session = async_create_clientsession(hass, cookie_jar=new_cookie_jar())
        # Attachments: no cookie jar, only the session cookie is sent (see download_file)
        file_session = async_create_clientsession(
            hass, cookie_jar=aiohttp.DummyCookieJar()
        )
        # Both are created during the entry's setup, so Home Assistant detaches them when the
        # entry unloads (and when it stops). Closing them here is not allowed.
        try:
            self.client = client_for_data(
                session,
                entry.data,
                on_cookie_update=self._on_cookie_update,
                executor=hass.async_add_executor_job,
                file_session=file_session,
            )
        except VklassAuthError as err:
            # A cookie entry without its cookie: asked to sign in again, not a traceback
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="cookie_missing",
            ) from err
        # Attachments are downloaded on demand into Home Assistant's cache folder
        self.attachments = VklassAttachments(
            hass,
            self.client,
            AttachmentCache(
                cache_directory(hass, entry.entry_id),
                max_age=timedelta(
                    days=bounded_option(
                        entry.options, OPTION_ATTACHMENT_DAYS, ATTACHMENT_DAYS_RANGE
                    )
                ),
                max_bytes=bounded_option(
                    entry.options, OPTION_ATTACHMENT_CACHE_MB, ATTACHMENT_CACHE_MB_RANGE
                )
                * 1_048_576,
            ),
        )
        self.news_days = bounded_option(
            entry.options, OPTION_NEWS_DAYS, NEWS_DAYS_RANGE
        )
        # Articles and assignments fetched online by the services: (when, result) by id
        self._online_articles: dict[int, tuple[float, NewsItem | None]] = {}
        self._online_assignments: dict[int, tuple[float, AssignmentDetails]] = {}
        # Options as they were when this coordinator was built. Used to tell option changes from data changes.
        self.applied_options = dict(entry.options)
        self._discovered: dict[int, list[int]] = {
            int(k): list(v) for k, v in entry.data.get(DATA_SCHOOL_IDS, {}).items()
        }
        # Grades and courses change rarely: fetched once a week (from Friday), reused by later refreshes
        # Child key -> (school id, the Friday it was fetched for, grades and courses)
        self._school_cache: dict[str, tuple[int, date, dict[str, Any]]] = {}
        self._boundary_unsub: CALLBACK_TYPE | None = None
        # Retry of a failed full refresh (no network, Vklass down)
        self._retry_unsub: CALLBACK_TYPE | None = None
        # The calendar window fetched at the last full refresh, per student id
        self._calendar_windows: dict[int, tuple[datetime, datetime]] = {}
        # Other ranges the calendar view asked for: (student id, start, end) -> (fetched, events)
        self._calendar_ranges: dict[
            tuple[int, datetime, datetime], tuple[float, list[CalendarItem]]
        ] = {}
        # Attachments and assessment type of upcoming assignments, by assignment id
        self._assignment_details: dict[int, AssignmentDetails] = {}
        self._issue_id = f"session_expired_{entry.entry_id}"
        self._expired_logged = False
        self._failing_sources: set[str] = set()
        # False when the care schedule is closed to this account (no child has care).
        # Checked again at each full refresh.
        self._care_available: bool | None = None
        # Full refreshes in a row that a child has been missing, by device identifier
        self._missing_refreshes: dict[str, int] = {}
        self._care_issue_id = f"care_schedule_unreadable_{entry.entry_id}"
        failing_since = entry.data.get(DATA_CARE_FAILING_SINCE)
        self._care_failing_since: datetime | None = (
            datetime.fromisoformat(failing_since) if failing_since else None
        )
        self._keepalive_interval = timedelta(
            minutes=bounded_option(
                entry.options, OPTION_LIGHT_REFRESH, LIGHT_REFRESH_RANGE
            )
        )
        self._keepalive_unsub: CALLBACK_TYPE | None = None
        # The day of the last weekend light refresh (it runs once a day on weekends)
        self._weekend_refresh_day: date | None = None

    @callback
    def async_start(self, entry: ConfigEntry) -> None:
        """Start the timers and the options listener. Everything is stopped when the entry unloads."""
        # Full refresh at fixed local times
        entry.async_on_unload(
            async_track_time_change(
                self.hass,
                self._async_scheduled_refresh,
                hour=list(FULL_REFRESH_HOURS),
                minute=0,
                second=0,
            )
        )
        # Keepalive keeps the session (and a rotated cookie) alive between data updates
        self._start_keepalive()
        entry.async_on_unload(self._cancel_keepalive)
        # Attendance and care times during school start
        entry.async_on_unload(
            async_track_time_interval(
                self.hass, self.async_presence_refresh, PRESENCE_INTERVAL
            )
        )
        # A new day's care time and care tomorrow right after midnight, from the schedule
        entry.async_on_unload(
            async_track_time_change(
                self.hass, self.async_recompute, hour=0, minute=0, second=5
            )
        )
        # Clock-dependent values, without network calls
        entry.async_on_unload(
            async_track_time_interval(
                self.hass, self.async_recompute, RECOMPUTE_INTERVAL
            )
        )
        entry.async_on_unload(self.cancel_boundary)
        entry.async_on_unload(self._cancel_retry)
        entry.async_on_unload(entry.add_update_listener(self._async_options_updated))

    async def _async_options_updated(
        self, hass: HomeAssistant, entry: ConfigEntry
    ) -> None:
        # Saving a rotated cookie also updates the entry. Only option changes should reload it.
        if dict(entry.options) == self.applied_options:
            return
        await hass.config_entries.async_reload(entry.entry_id)

    async def async_set_care_day(
        self,
        student_id: int,
        school_id: int,
        day: date,
        start: str,
        end: str,
        on_leave: bool,
        message: str,
    ) -> None:
        """Save care times for one child and one day, then refresh. Errors become HomeAssistantError."""
        try:
            await self.client.set_care_day(
                student_id, school_id, day, start, end, on_leave, message
            )
        except VklassConnectionError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="set_care_day_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        await self.async_request_refresh()

    def _on_cookie_update(self, cookie: str) -> None:
        """Called directly from the event loop when Vklass gives a new session cookie.

        A cookie entry keeps it as its login. A password entry keeps it as its session.
        """
        key = (
            DATA_COOKIE
            if self.config_entry.data.get(CONF_AUTH_METHOD) in COOKIE_AUTH_METHODS
            else DATA_SESSION
        )
        self._save_cookie(key, cookie)

    @callback
    def _save_cookie(self, key: str, cookie: str) -> None:
        if self.config_entry.data.get(key) == cookie:
            return
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**self.config_entry.data, key: cookie}
        )

    def _log_source_failure(
        self, source: str, label: str, err: VklassConnectionError
    ) -> None:
        """Warn when a source starts failing. Repeats while it keeps failing go to debug."""
        level = logging.DEBUG if source in self._failing_sources else logging.WARNING
        self._failing_sources.add(source)
        _LOGGER.log(level, "Could not fetch %s: %s", label, err)

    @callback
    def _contact_confirmation(self, err: VklassConnectionError) -> None:
        """A Repairs issue when Vklass asks to confirm the contact details; gone when it works."""
        if isinstance(err, VklassContactConfirmationError):
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"{self._issue_id}_contact",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="confirm_contact_details",
                learn_more_url=CONTACT_CONFIRM_URL,
            )

    def _create_session_issue(self) -> None:
        """Show the Repairs issue. Creating it again just updates it."""
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="session_expired",
        )

    def is_current_device(self, identifiers: set[tuple[str, str]]) -> bool:
        """True for the account device and for devices of children still on the account."""
        entry_id = self.config_entry.entry_id
        current = {entry_id} | {f"{entry_id}_{key}" for key in self.data.children}
        return any(
            domain == DOMAIN and ident in current for domain, ident in identifiers
        )

    @callback
    def _remove_stale_devices(self, children: Mapping[str, ChildData]) -> None:
        """Remove the device of a child that has been missing for STALE_DEVICE_REFRESHES full refreshes.

        Waiting more than one refresh keeps a page that briefly lacks a child from deleting its entities.
        """
        entry_id = self.config_entry.entry_id
        wanted = {f"{entry_id}_{key}" for key in children}
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(registry, entry_id):
            ids = {ident for domain, ident in device.identifiers if domain == DOMAIN}
            if not ids or ids & wanted or entry_id in ids:
                # The account device (identifier = entry id) is never removed
                self._missing_refreshes.pop(next(iter(ids), ""), None)
                continue
            ident = next(iter(ids))
            missed = self._missing_refreshes.get(ident, 0) + 1
            self._missing_refreshes[ident] = missed
            if missed >= STALE_DEVICE_REFRESHES:
                _LOGGER.debug(
                    "Removing the device of a child that is no longer on the account"
                )
                registry.async_update_device(device.id, remove_config_entry_id=entry_id)
                self._missing_refreshes.pop(ident, None)

    @callback
    def _care_failed(self, now: datetime) -> None:
        """Show a Repairs issue once the care schedule has been unreadable for CARE_ISSUE_AFTER."""
        if self._care_failing_since is None:
            self._care_failing_since = now
            self._save_care_failing_since()
        if now - self._care_failing_since < CARE_ISSUE_AFTER:
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._care_issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="care_schedule_unreadable",
            learn_more_url=STATUS_URL,
            translation_placeholders={
                "days": str(CARE_ISSUE_AFTER.days),
            },
        )

    @callback
    def _save_care_failing_since(self) -> None:
        """Keep the start of a care schedule failure in the entry data. Data changes do not reload."""
        data = dict(self.config_entry.data)
        if self._care_failing_since is None:
            data.pop(DATA_CARE_FAILING_SINCE, None)
        else:
            data[DATA_CARE_FAILING_SINCE] = self._care_failing_since.isoformat()
        if data != self.config_entry.data:
            self.hass.config_entries.async_update_entry(self.config_entry, data=data)

    @callback
    def _care_ok(self) -> None:
        if self._care_failing_since is None:
            return
        self._care_failing_since = None
        self._save_care_failing_since()
        ir.async_delete_issue(self.hass, DOMAIN, self._care_issue_id)

    @callback
    def _session_expired(self) -> None:
        """Show a Repairs issue and start re-authentication. Safe to call more than once."""
        if not self._expired_logged:
            # Keepalive keeps failing every 10 minutes until the user logs in again. Log it once.
            # Vklass being down can look like a refused sign-in: point to its status page
            _LOGGER.warning(
                "The Vklass session has expired, re-authentication is needed. "
                "If Vklass is down, it comes back by itself: %s",
                STATUS_URL,
            )
            self._expired_logged = True
        self._create_session_issue()
        self.config_entry.async_start_reauth(self.hass)

    @callback
    def _session_ok(self) -> None:
        """Remove the Repairs issue once a refresh has worked again."""
        self._expired_logged = False
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)
        ir.async_delete_issue(self.hass, DOMAIN, f"{self._issue_id}_contact")

    def _keepalive_paused(self) -> bool:
        """Password logins sign in again on demand, so the light refresh rests at night. Cookie logins never pause."""
        if DATA_COOKIE in self.config_entry.data:
            return False
        hour = clock.now().hour
        if KEEPALIVE_QUIET_START_HOUR > KEEPALIVE_QUIET_END_HOUR:
            return hour >= KEEPALIVE_QUIET_START_HOUR or hour < KEEPALIVE_QUIET_END_HOUR
        return KEEPALIVE_QUIET_START_HOUR <= hour < KEEPALIVE_QUIET_END_HOUR

    def _skip_on_weekend(self, now: datetime) -> bool:
        """On Saturdays and Sundays, run once a day from WEEKEND_LIGHT_REFRESH_HOUR. Weekdays never skip.

        Only decides: the day counts as done when a refresh has worked (see async_keepalive),
        so a failed one is tried again at the next interval.
        """
        if now.weekday() < 5:
            return False
        return (
            now.hour < WEEKEND_LIGHT_REFRESH_HOUR
            or self._weekend_refresh_day == now.date()
        )

    @callback
    def _start_keepalive(self) -> None:
        self._cancel_keepalive()
        self._keepalive_unsub = async_track_time_interval(
            self.hass, self.async_keepalive, self._keepalive_interval
        )

    @callback
    def _cancel_keepalive(self) -> None:
        if self._keepalive_unsub is not None:
            self._keepalive_unsub()
            self._keepalive_unsub = None

    async def _async_scheduled_refresh(self, _now: datetime) -> None:
        await self.async_refresh()

    async def async_keepalive(self, _now: datetime | None = None) -> None:
        """Light refresh: unread counters and news. Also keeps the session alive."""
        if self._keepalive_paused() or self.data is None:
            return
        now = clock.now()
        if self._skip_on_weekend(now):
            return
        try:
            scoreboard = await self.client.get_scoreboard()
            news = self._with_media_ids(await self.client.get_news(self.news_days))
        except VklassAuthError:
            self._session_expired()
            return
        except VklassConnectionError as err:
            _LOGGER.debug("Vklass light refresh failed: %s", err)
            self._contact_confirmation(err)
            if self._mark_failing():
                self.async_update_listeners()
            return
        self._session_ok()
        if now.weekday() >= 5:
            # The weekend's refresh for today is done
            self._weekend_refresh_day = now.date()
        before = self._snapshot()
        self.data.updated_at = dt_util.now()
        self.data.failing_since = None
        self.data.scoreboard = scoreboard
        self.data.news = news
        self.data.news_summary = summarize_news(news)
        await self.attachments.async_update(self.data)
        self._send_events(before, self.data)
        _LOGGER.debug(
            "Hourly check done: unread messages, notifications and %d news articles updated",
            len(news),
        )
        # Not async_set_updated_data: it logs "Manually updated vklass data", which reads as if
        # someone pressed something. The data object is updated in place, so only notify the entities.
        self.async_update_listeners()

    async def async_report_absence_today(self, student_id: int) -> AbsenceReportResult:
        """Report an absence for today for one child."""
        return await self.client.report_absence_today(student_id, clock.now())

    async def async_get_calendar_events(
        self, student_id: int, start: datetime, end: datetime
    ) -> list[CalendarItem]:
        """Calendar events for one child in a range, for the calendar view.

        A range inside the window fetched at the last full refresh is answered from that data,
        without a request. Other ranges are fetched and kept for CALENDAR_RANGE_CACHE_TTL, so
        opening the calendar again, or several cards for the same range, cost one request.
        """
        child = self._child_by_id(student_id)
        # Reported absences and leave applications come from their own pages
        absences = [
            e
            for e in ([*child.absence_events, *child.leave_events] if child else [])
            if _overlaps(e, start, end)
        ]
        return [*await self._async_calendar_range(student_id, start, end), *absences]

    async def _async_calendar_range(
        self, student_id: int, start: datetime, end: datetime
    ) -> list[CalendarItem]:
        window = self._calendar_windows.get(student_id)
        child = self._child_by_id(student_id)
        if (
            window is not None
            and child is not None
            and window[0] <= start
            and end <= window[1]
        ):
            _LOGGER.debug("Calendar view: range answered from the last refresh")
            return [e for e in child.calendar_events if _overlaps(e, start, end)]

        key = (student_id, start, end)
        now = time.monotonic()
        cached = self._calendar_ranges.get(key)
        if (
            cached is not None
            and now - cached[0] < CALENDAR_RANGE_CACHE_TTL.total_seconds()
        ):
            _LOGGER.debug("Calendar view: range answered from a recent request")
            return cached[1]
        try:
            events = await self.client.get_calendar(student_id, start, end)
        except VklassNotAvailableError:
            # HTTP 403: no calendar for this child, not "no lessons"
            _LOGGER.debug("Calendar view: not available for this child (HTTP 403)")
            events = []
        # Drop expired ranges, then keep this one
        self._calendar_ranges = {
            k: v
            for k, v in self._calendar_ranges.items()
            if now - v[0] < CALENDAR_RANGE_CACHE_TTL.total_seconds()
        }
        self._calendar_ranges[key] = (now, events)
        return events

    def _child_by_id(self, student_id: int) -> ChildData | None:
        if self.data is None:
            return None
        return next(
            (c for c in self.data.children.values() if c.id == student_id), None
        )

    async def async_presence_refresh(self, _now: datetime | None = None) -> None:
        """During school start, refresh attendance and care times, and nothing else."""
        now = clock.now()
        if not is_presence_window(now) or self.data is None:
            return
        if care_today(self.data.children, now.date()) is False:
            _LOGGER.debug("Presence refresh skipped: no child has care today")
            return
        before = self._snapshot()
        try:
            await self._async_fetch_presence()
        except VklassAuthError:
            self._session_expired()
            return
        except VklassConnectionError as err:
            _LOGGER.debug("Presence refresh failed: %s", err)
            self._contact_confirmation(err)
            return
        _LOGGER.debug("Presence refresh completed")
        self._send_events(before, self.data)
        self.async_update_listeners()
        self._schedule_next_boundary(self.data.children)

    async def async_recompute(self, _now: datetime | None = None) -> None:
        """Recompute clock-dependent values from stored data. No network calls."""
        if self.data is None:
            return
        _recompute(self.data.children, clock.now(), self.config_entry.options)
        self.async_update_listeners()
        self._schedule_next_boundary(self.data.children)

    def cancel_boundary(self) -> None:
        """Stop the wake-up for the next lesson boundary."""
        if self._boundary_unsub is not None:
            self._boundary_unsub()
            self._boundary_unsub = None

    def _schedule_next_boundary(self, children: dict[str, ChildData]) -> None:
        """Wake up right after the next lesson starts or ends, so the next lesson sensor changes on time."""
        self.cancel_boundary()
        now = clock.now()
        when = next_lesson_boundary(children, now)
        if when is None:
            return
        # Real time: a night with a daylight saving change is an hour shorter or longer
        delay = clock.elapsed(now, when).total_seconds() + 1
        self._boundary_unsub = async_call_later(self.hass, delay, self._on_boundary)

    @callback
    def _on_boundary(self, _now: datetime) -> None:
        self._boundary_unsub = None
        if self.data is None:
            return
        _recompute(self.data.children, clock.now(), self.config_entry.options)
        self.async_update_listeners()
        self._schedule_next_boundary(self.data.children)

    @callback
    def _mark_failing(self) -> bool:
        """Note that no new data could be fetched. True the first time in a row."""
        if self.data is None or self.data.failing_since is not None:
            return False
        self.data.failing_since = dt_util.now()
        return True

    @callback
    def _cancel_retry(self) -> None:
        if self._retry_unsub is not None:
            self._retry_unsub()
            self._retry_unsub = None

    @callback
    def _schedule_retry(self) -> None:
        """Try the full refresh again later, so the entities do not wait for the next fixed time.

        Not for the first refresh: Home Assistant retries a setup that failed by itself.
        """
        if self._retry_unsub is not None:
            return
        _LOGGER.debug(
            "Full refresh failed: trying again in %d min",
            FAILED_REFRESH_RETRY.total_seconds() // 60,
        )
        self._retry_unsub = async_call_later(
            self.hass, FAILED_REFRESH_RETRY, self._async_retry_refresh
        )

    async def _async_retry_refresh(self, _now: datetime) -> None:
        self._retry_unsub = None
        await self.async_refresh()

    @property
    def event_signal(self) -> str:
        """Dispatcher signal for the event entities of this config entry."""
        return f"{DOMAIN}_{self.config_entry.entry_id}_event"

    def _snapshot(self) -> Snapshot | None:
        if self.data is None:
            return None
        return snapshot(self.data, self.config_entry.entry_id)

    @callback
    def _send_events(self, before: Snapshot | None, after: VklassData) -> None:
        """Send what changed to the event entities. Nothing after the first update: it only records."""
        if before is None:
            return
        events: list[VklassEvent] = diff(
            before, snapshot(after, self.config_entry.entry_id)
        )
        if events:
            _LOGGER.debug(
                "Sending %d event(s): %s", len(events), [e.type for e in events]
            )
            async_dispatcher_send(self.hass, self.event_signal, events)

    async def _async_update_data(self) -> VklassData:
        before = self._snapshot()
        try:
            data = await self._async_fetch()
            await self.attachments.async_update(data)
            await self.attachments.async_cleanup()
            self._send_events(before, data)
            self._cancel_retry()
            if self.data is not None and self.data.failing_since is not None:
                _LOGGER.info("Vklass is reachable again, data updated")
            self._schedule_next_boundary(data.children)
            self._remove_stale_devices(data.children)
            self._session_ok()
            return data
        except VklassAuthError as err:
            self._create_session_issue()
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="login_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        except VklassConnectionError as err:
            self._contact_confirmation(err)
            if self.data is not None:
                # No network or Vklass down: keep the data from the last refresh that worked,
                # so the entities stay available, and try again every hour
                if self._mark_failing():
                    _LOGGER.warning(
                        "Could not update from Vklass, keeping the previous data: %s. "
                        "Vklass operating status: %s",
                        err,
                        STATUS_URL,
                    )
                else:
                    _LOGGER.debug("Vklass still unreachable: %s", err)
                self._schedule_retry()
                return self.data
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def _async_fetch(self) -> VklassData:
        """Full refresh."""
        _t0 = time.monotonic()
        await self.client.ensure_login()
        raw_children = await self.client.get_children(self._known_children())
        self._remember_children(raw_children)
        children = {key: ChildData.from_api(raw) for key, raw in raw_children.items()}
        for child in children.values():
            child.caretime_date = clock.today()
        overrides: dict[str, int] = self.config_entry.options.get(OPTION_SCHOOL_IDS, {})

        # School ids: discovered automatically, kept if found, and overridable in the options flow.
        for child in children.values():
            if child.id is None:
                child.school_candidates = []
                continue
            if child.id not in self._discovered:
                found = await self.client.discover_school_ids(child.id)
                if found:
                    self._discovered[child.id] = found
                    self._save_discovered()
            candidates = set(self._discovered.get(child.id, []))
            if child.school_id is not None:
                candidates.add(child.school_id)
            child.school_candidates = sorted(candidates)

            key = str(child.id)
            if key in overrides:
                child.school_id = int(overrides[key])
            elif child.school_id is None and candidates:
                preferred = self._discovered.get(child.id) or []
                child.school_id = preferred[0] if preferred else min(candidates)

        # A broken care page should not take calendar and news down with it.
        care_error: str | None = None
        care: dict[int, CareChild]
        try:
            care = await self.client.get_care_schedule()
            self._care_available = True
            self._failing_sources.discard("care")
            self._care_ok()
        except VklassNotAvailableError:
            if self._care_available is not False:
                _LOGGER.debug(
                    "No care schedule for this account: care entities stay empty"
                )
            self._care_available = False
            self._failing_sources.discard("care")
            self._care_ok()
            care = {}
        except VklassConnectionError as err:
            self._log_source_failure("care", "care schedule", err)
            self._care_failed(clock.now())
            care = {}
            care_error = str(err)
        if self._care_available:
            await self._async_ensure_shown_week(care)

        try:
            absences: (
                dict[int, list[AbsenceReport]] | None
            ) = await self.client.get_absences()
            self._failing_sources.discard("absences")
        except VklassNotAvailableError:
            # The account cannot open the absence page: no absences, and no failure
            _LOGGER.debug("Absences: not available for this account")
            self._failing_sources.discard("absences")
            absences = {}
        except VklassConnectionError as err:
            self._log_source_failure("absences", "absences", err)
            absences = None

        leave: dict[int, list[LeaveApplication]] | None
        try:
            leave = await self.client.get_leave_applications()
            self._failing_sources.discard("leave")
        except VklassNotAvailableError:
            leave = {}
        except VklassConnectionError as err:
            self._log_source_failure("leave", "leave applications", err)
            leave = None

        now = clock.now()
        # From Monday this week to CALENDAR_DAYS after today, in one request per child. Kept, so
        # the calendar view (week views start on Monday) is answered without a request.
        window = calendar_window(now)
        self._calendar_ranges.clear()
        calendar_failed = False
        for key, child in children.items():
            events: list[CalendarItem] = []
            if child.id is not None:
                try:
                    events = await self.client.get_calendar(child.id, *window)
                    self._calendar_windows[child.id] = window
                except VklassNotAvailableError:
                    # This child has no calendar: the others are still fetched
                    _LOGGER.debug("Calendar: not available for a child")
                    self._calendar_windows[child.id] = window
                except VklassConnectionError as err:
                    # One child's calendar failing does not stop the refresh: keep its last one
                    self._log_source_failure("calendar", "a child's calendar", err)
                    calendar_failed = True
                    previous = self.data.children.get(key) if self.data else None
                    events = list(previous.calendar_events) if previous else []
            child.calendar_events = events
            child.care_raw = care.get(child.id) if child.id is not None else None
            if leave is not None:
                child.leave_applications = (
                    leave.get(child.id, []) if child.id is not None else []
                )
            if absences is None:
                child.absence_reports = None
            else:
                child.absence_reports = (
                    absences.get(child.id, []) if child.id is not None else []
                )

            if care_error is None and child.id not in care:
                _LOGGER.debug("Care status: a child has no care schedule")

            if child.id is not None and child.school_id is not None:
                child.apply(
                    await self._async_school_data(
                        key, child.id, child.school_id, now.date()
                    )
                )

        if not calendar_failed:
            self._failing_sources.discard("calendar")
        await self._async_assignment_details(children, now.date())
        _recompute(children, now, self.config_entry.options)

        try:
            scoreboard = await self.client.get_scoreboard()
            self._failing_sources.discard("scoreboard")
        except VklassConnectionError as err:
            self._log_source_failure("scoreboard", "scoreboard", err)
            # The counters from before, not unknown until the next hourly check
            scoreboard = (
                self.data.scoreboard.copy() if self.data is not None else Scoreboard()
            )

        _elapsed = time.monotonic() - _t0
        _LOGGER.debug(
            "Vklass refresh completed in %.1f s (%d children)", _elapsed, len(children)
        )
        if _elapsed > 60:
            _LOGGER.warning(
                "Vklass refresh took %.0f s. Enable debug logging to see per-step timing.",
                _elapsed,
            )
        try:
            news = self._with_media_ids(await self.client.get_news(self.news_days))
            self._failing_sources.discard("news")
        except VklassConnectionError as err:
            # Everything else was fetched: keep it, with the news from before
            self._log_source_failure("news", "news", err)
            news = list(self.data.news) if self.data is not None else []
        return VklassData(
            updated_at=dt_util.now(),
            children=children,
            news=news,
            # Built once per refresh, so the news sensor's properties only return data
            news_summary=summarize_news(news),
            scoreboard=scoreboard,
        )

    @property
    def assignment_details(self) -> dict[int, AssignmentDetails]:
        """Assignment pages read so far, by assignment id."""
        return self._assignment_details

    async def async_get_article(self, article_id: int) -> NewsItem | None:
        """One news article with its full text: from the fetched news, else from Vklass.

        An article older than the news days is fetched from the news page, at most once per
        ONLINE_LOOKUP_TTL per article. Its attachments are remembered, so they can be opened.
        """
        if self.data is not None:
            for article in self.data.news:
                if article.get("id") == article_id:
                    return article
        cached = self._online_articles.get(article_id)
        if (
            cached is not None
            and time.monotonic() - cached[0] < ONLINE_LOOKUP_TTL.total_seconds()
        ):
            return cached[1]
        fetched = await self.client.get_article(article_id)
        if fetched is not None:
            files = fetched.get("files") or []
            add_media_ids(files, self.config_entry.entry_id)
            await self.attachments.async_remember(
                refs_for(
                    files,
                    f"news-{article_id}",
                    fetched.get("title"),
                    fetched.get("publish_date"),
                    fetched.get("children"),
                )
            )
        self._online_articles = _fresh(self._online_articles)
        self._online_articles[article_id] = (time.monotonic(), fetched)
        return fetched

    async def async_get_assignment(self, assignment_id: int) -> dict[str, Any] | None:
        """One assignment: from the calendar data, else its own page on Vklass.

        From the page alone there is no title, date or description: those come from the calendar.
        """
        if self.data is not None:
            for child in self.data.children.values():
                for item in child.calendar_events:
                    if (
                        item.get("category") == "assignment"
                        and item.get("id") == assignment_id
                    ):
                        return {
                            "id": assignment_id,
                            "child": child.name,
                            "title": item.get("title"),
                            "start": item.get("start"),
                            "end": item.get("end"),
                            "all_day": bool(item.get("all_day")),
                            "description": item.get("description") or "",
                            "url": item.get("url"),
                            "kind": item.get("kind"),
                            "subject": item.get("subject"),
                            "assessment": item.get("assessment"),
                            "files": list(item.get("files") or []),
                        }
        cached = self._online_assignments.get(assignment_id)
        if (
            cached is not None
            and time.monotonic() - cached[0] < ONLINE_LOOKUP_TTL.total_seconds()
        ):
            details = cached[1]
        else:
            try:
                details = await self.client.get_assignment(assignment_id)
            except VklassNotAvailableError:
                details = {
                    "kind": None,
                    "subject": None,
                    "assessment": None,
                    "files": [],
                }
            add_media_ids(details["files"], self.config_entry.entry_id)
            await self.attachments.async_remember(
                refs_for(details["files"], f"assignment-{assignment_id}", None, None)
            )
            self._online_assignments = _fresh(self._online_assignments)
            self._online_assignments[assignment_id] = (time.monotonic(), details)
        if (
            details["kind"] is None
            and details["subject"] is None
            and not details["files"]
        ):
            # Not an assignment this account can open
            return None
        return {
            "id": assignment_id,
            "child": None,
            "title": None,
            "start": None,
            "end": None,
            "all_day": None,
            "description": None,
            "url": assignment_url(assignment_id),
            "kind": details["kind"],
            "subject": details["subject"],
            "assessment": details["assessment"],
            "files": list(details["files"]),
        }

    def _with_media_ids(self, news: list[NewsItem]) -> list[NewsItem]:
        """Give the news' attachments media source ids, for the sensor's attributes."""
        for article in news:
            add_media_ids(article.get("files") or [], self.config_entry.entry_id)
        return news

    async def _async_assignment_details(
        self, children: dict[str, ChildData], today: date
    ) -> None:
        """Attachments and assessment type of upcoming assignments, from their own pages.

        Each page is read once and kept in memory, at most ASSIGNMENT_DETAILS_PER_REFRESH new
        ones per refresh, so a long list is read over a few refreshes instead of all at once.
        """
        budget = ASSIGNMENT_DETAILS_PER_REFRESH
        seen: set[int] = set()
        for child in children.values():
            for item in child.calendar_events:
                assignment_id = item.get("id")
                url = item.get("url")
                if (
                    item.get("category") != "assignment"
                    or item.get("cancelled")
                    or not isinstance(assignment_id, int)
                    or not url
                    or item["start"][:10] < today.isoformat()
                ):
                    continue
                seen.add(assignment_id)
                details = self._assignment_details.get(assignment_id)
                if details is None and budget > 0:
                    budget -= 1
                    try:
                        details = await self.client.get_assignment_details(url)
                    except VklassNotAvailableError:
                        details = {
                            "kind": None,
                            "subject": None,
                            "assessment": None,
                            "files": [],
                        }
                    except VklassConnectionError as err:
                        _LOGGER.debug("An assignment's page could not be read: %s", err)
                        continue
                    add_media_ids(details["files"], self.config_entry.entry_id)
                    self._assignment_details[assignment_id] = details
                if details is not None:
                    item["kind"] = details["kind"]
                    item["subject"] = details["subject"]
                    item["assessment"] = details["assessment"]
                    item["files"] = details["files"]
        # Forget assignments that are no longer upcoming
        for assignment_id in self._assignment_details.keys() - seen:
            del self._assignment_details[assignment_id]
        if budget < ASSIGNMENT_DETAILS_PER_REFRESH:
            _LOGGER.debug(
                "Read %d assignment page(s), %d known",
                ASSIGNMENT_DETAILS_PER_REFRESH - budget,
                len(self._assignment_details),
            )

    async def _async_fetch_presence(self) -> None:
        """Attendance (welcome page) and care times (care schedule)."""
        await self.client.ensure_login()
        fresh = await self.client.get_children(self._known_children())
        care: dict[int, CareChild] | None = None
        if self._care_available is not False:
            try:
                care = await self.client.get_care_schedule()
            except VklassNotAvailableError:
                self._care_available = False
            except VklassConnectionError as err:
                # Attendance from the welcome page still counts; care times stay as they were
                _LOGGER.debug("Presence refresh: care schedule not read: %s", err)
            else:
                self._care_available = True
                self._care_ok()
                await self._async_ensure_shown_week(care)
        now = clock.now()
        for key, child in self.data.children.items():
            new = fresh.get(key)
            if new is not None:
                child.caretime = new["caretime"]
                child.caretime_date = now.date()
                child.check = new["check"]
                child.food = new["food"]
            if care is not None:
                child.care_raw = care.get(child.id) if child.id is not None else None
        _recompute(self.data.children, now, self.config_entry.options)

    async def _async_ensure_shown_week(self, care: dict[int, CareChild]) -> None:
        """The overview page covers about four weeks. If the week shown is not in it, load that week too."""
        monday = shown_week_monday(clock.today())
        if any(monday.isoformat() in entry["schedule"] for entry in care.values()):
            return
        try:
            days = await self.client.get_care_days(monday)
        except VklassConnectionError as err:
            _LOGGER.debug(
                "Could not load the care schedule for the shown week: %s", err
            )
            return
        for student_id, schedule in days.items():
            care.setdefault(student_id, {"holidays": [], "schedule": {}})[
                "schedule"
            ].update(schedule)
        _LOGGER.debug("Care schedule for the shown week loaded from the week view")

    async def _async_school_data(
        self, key: str, student_id: int, school_id: int, today: date
    ) -> dict[str, Any]:
        """Grades and courses, fetched at the first refresh on a Friday and reused until the next Friday.

        Also fetched after a restart of Home Assistant, since the cache is kept in memory.
        """
        # The most recent SCHOOL_DATA_WEEKDAY, today included
        since = today - timedelta(days=(today.weekday() - SCHOOL_DATA_WEEKDAY) % 7)
        cached = self._school_cache.get(key)
        if cached is not None and cached[0] == school_id and cached[1] == since:
            return cached[2]
        data = await self._async_fetch_school_data(student_id, school_id)
        if data["grades_read"] and data["courses_read"]:
            self._school_cache[key] = (school_id, since, data)
            return data
        # A failed fetch is not kept for the week: the next refresh tries again. Until then the
        # last grades and courses that could be read stay, instead of none at all.
        if cached is not None and cached[0] == school_id:
            return cached[2]
        return data

    def _known_children(self) -> dict[int, str]:
        """Names of children seen before: the children's devices, then the saved list (which wins)."""
        entry_id = self.config_entry.entry_id
        known: dict[int, str] = {}
        registry = dr.async_get(self.hass)
        for device in dr.async_entries_for_config_entry(registry, entry_id):
            for domain, ident in device.identifiers:
                key = ident.removeprefix(f"{entry_id}_")
                if domain == DOMAIN and key != ident and key.isdigit() and device.name:
                    known[int(key)] = device.name
        stored: dict[str, str] = self.config_entry.data.get(DATA_KNOWN_CHILDREN, {})
        known.update({int(sid): name for sid, name in stored.items()})
        return known

    @callback
    def _remember_children(self, children: Mapping[str, Mapping[str, Any]]) -> None:
        """Keep each child's name and id in the entry data. Placeholder names are not kept."""
        stored: dict[str, str] = dict(
            self.config_entry.data.get(DATA_KNOWN_CHILDREN, {})
        )
        for key, child in children.items():
            name = child["name"]
            if name and not name.startswith("Student "):
                stored[key] = name
        if stored != self.config_entry.data.get(DATA_KNOWN_CHILDREN, {}):
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={**self.config_entry.data, DATA_KNOWN_CHILDREN: stored},
            )

    @callback
    def _save_discovered(self) -> None:
        """Keep discovered school ids in the entry data. Data changes do not reload the entry."""
        stored = {str(k): v for k, v in self._discovered.items()}
        if self.config_entry.data.get(DATA_SCHOOL_IDS) == stored:
            return
        self.hass.config_entries.async_update_entry(
            self.config_entry,
            data={**self.config_entry.data, DATA_SCHOOL_IDS: stored},
        )

    async def _async_fetch_school_data(
        self, student_id: int, school_id: int
    ) -> dict[str, Any]:
        """Grades (grades 7-9 style) and courses (judgements). Either may be missing for a school."""
        data: dict[str, Any] = {}
        try:
            data.update(
                summarize_grades(await self.client.get_grades(student_id, school_id))
            )
            data["grades_read"] = True
        except VklassNotAvailableError:
            # No grades page for this child: read, and empty
            data.update(summarize_grades(None))
            data["grades_read"] = True
        except VklassConnectionError as err:
            _LOGGER.debug("No grades for a child: %s", err)
            data.update(summarize_grades(None))
            data["grades_read"] = False
        try:
            data.update(
                summarize_courses(await self.client.get_courses(student_id, school_id))
            )
            data["courses_read"] = True
        except VklassNotAvailableError:
            data.update(summarize_courses(None))
            data["courses_read"] = True
        except VklassConnectionError as err:
            _LOGGER.debug("No courses for a child: %s", err)
            data.update(summarize_courses(None))
            data["courses_read"] = False
        return data


def refs_for(
    files: list[NewsFile],
    source: str,
    title: object,
    date: object,
    children: Sequence[object] | None = None,
) -> list[FileRef]:
    """FileRefs for a looked-up item's attachments on files.vklass.se."""
    month, day = month_of(date), day_of(date)
    if not month:
        month, day = clock.now().strftime("%Y-%m"), ""
    names = {first_name(n) for n in children or []} - {""}
    child = next(iter(names)) if len(names) == 1 else ""
    return [
        ref
        for file in files
        if (
            ref := file_ref(
                file.get("url"), file.get("name"), source, title, month, day, child
            )
        )
        is not None
    ]


def _fresh[T](cache: dict[int, tuple[float, T]]) -> dict[int, tuple[float, T]]:
    """The entries of an online lookup cache that are still fresh."""
    now = time.monotonic()
    return {
        key: value
        for key, value in cache.items()
        if now - value[0] < ONLINE_LOOKUP_TTL.total_seconds()
    }
