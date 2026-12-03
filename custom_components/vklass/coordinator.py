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
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import (
    async_call_later,
    async_track_time_change,
    async_track_time_interval,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import VklassAuthError, VklassConnectionError, client_for_data
from .const import (
    CALENDAR_CATEGORIES,
    DATA_COOKIE,
    DOMAIN,
    FULL_REFRESH_HOURS,
    KEEPALIVE_INTERVAL,
    KEEPALIVE_QUIET_END_HOUR,
    KEEPALIVE_QUIET_START_HOUR,
    OPTION_CALENDAR_CATEGORIES,
    OPTION_HIDE_MULTIDAY_ALLDAY,
    OPTION_SCHOOL_IDS,
    PRESENCE_INTERVAL,
    RECOMPUTE_INTERVAL,
)
from .models import AbsenceReportResult, VklassData
from .summaries import (
    is_presence_window,
    next_calendar_event,
    next_lesson_boundary,
    shown_week_monday,
    summarize_absences,
    summarize_calendar,
    summarize_care,
    summarize_courses,
    summarize_grades,
    summarize_menu,
    summarize_news,
)

_LOGGER = logging.getLogger(__name__)


def _recompute(
    children: dict[str, dict[str, Any]], now: datetime, options: Mapping[str, Any]
) -> None:
    """Derive time-dependent values from stored raw data. Makes no network calls."""
    allowed = set(options.get(OPTION_CALENDAR_CATEGORIES, CALENDAR_CATEGORIES))
    hide_multiday = bool(options.get(OPTION_HIDE_MULTIDAY_ALLDAY, False))
    for child in children.values():
        child["next_calendar_event"] = next_calendar_event(
            child.get("calendar_events") or [], now, allowed, hide_multiday
        )
        child.update(summarize_calendar(child.get("calendar_events") or [], now))
        child.update(summarize_care(child.get("care_raw") or {}, now.date()))
        child.update(summarize_menu(child.get("food") or {}, now))
        reports = child.get("absence_reports")
        if reports is None:
            child.update(summarize_absences(None, child["id"], now))
        else:
            child.update(summarize_absences({child["id"]: reports}, child["id"], now))


class VklassCoordinator(DataUpdateCoordinator[VklassData]):
    """Polls Vklass for all children, news, scoreboard and school data."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            # No interval polling. Full refreshes run at fixed times, see async_start.
            update_interval=None,
        )
        # A private session per config entry, so each account's cookies stay isolated from
        # one another and from any other integration using the shared HA session.
        session = async_create_clientsession(hass)
        self.client = client_for_data(
            session, entry.data, on_cookie_update=self._on_cookie_update
        )
        # Options as they were when this coordinator was built. Used to tell option changes from data changes.
        self.applied_options = dict(entry.options)
        self._discovered: dict[int, list[int]] = {}
        self._boundary_unsub = None
        self._issue_id = f"session_expired_{entry.entry_id}"
        self._expired_logged = False
        self._failing_sources: set[str] = set()
        self._keepalive_interval = KEEPALIVE_INTERVAL
        self._keepalive_unsub: CALLBACK_TYPE | None = None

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
        # Clock-dependent values, without network calls
        entry.async_on_unload(
            async_track_time_interval(
                self.hass, self.async_recompute, RECOMPUTE_INTERVAL
            )
        )
        entry.async_on_unload(self.cancel_boundary)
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
        """Called directly from the event loop when Vklass rotates the session cookie."""
        self._save_cookie(cookie)

    @callback
    def _save_cookie(self, cookie: str) -> None:
        if self.config_entry.data.get(DATA_COOKIE) == cookie:
            return
        self.hass.config_entries.async_update_entry(
            self.config_entry, data={**self.config_entry.data, DATA_COOKIE: cookie}
        )

    def _log_source_failure(
        self, source: str, label: str, err: VklassConnectionError
    ) -> None:
        """Warn when a source starts failing. Repeats while it keeps failing go to debug."""
        level = logging.DEBUG if source in self._failing_sources else logging.WARNING
        self._failing_sources.add(source)
        _LOGGER.log(level, "Could not fetch %s: %s", label, err)

    @callback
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

    @callback
    def _session_expired(self) -> None:
        """Show a Repairs issue and start re-authentication. Safe to call more than once."""
        if not self._expired_logged:
            # Keepalive keeps failing every 10 minutes until the user logs in again. Log it once.
            _LOGGER.warning(
                "The Vklass session has expired, re-authentication is needed"
            )
            self._expired_logged = True
        self._create_session_issue()
        self.config_entry.async_start_reauth(self.hass)

    @callback
    def _session_ok(self) -> None:
        """Remove the Repairs issue once a refresh has worked again."""
        self._expired_logged = False
        ir.async_delete_issue(self.hass, DOMAIN, self._issue_id)

    def _keepalive_paused(self) -> bool:
        """Password logins sign in again on demand, so keepalive can rest at night. Cookie logins never pause."""
        if DATA_COOKIE in self.config_entry.data:
            return False
        hour = datetime.now().hour
        if KEEPALIVE_QUIET_START_HOUR > KEEPALIVE_QUIET_END_HOUR:
            return hour >= KEEPALIVE_QUIET_START_HOUR or hour < KEEPALIVE_QUIET_END_HOUR
        return KEEPALIVE_QUIET_START_HOUR <= hour < KEEPALIVE_QUIET_END_HOUR

    @callback
    def async_set_keepalive_interval(self, interval: timedelta) -> None:
        """Use another keepalive interval from now on. Used by the keepalive number entity."""
        if interval == self._keepalive_interval:
            return
        self._keepalive_interval = interval
        _LOGGER.debug(
            "Keepalive interval set to %d min", interval.total_seconds() // 60
        )
        self._start_keepalive()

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
        """Ping Vklass so the session does not expire from inactivity."""
        if self._keepalive_paused():
            return
        idle_min = self.client.idle_seconds() / 60
        try:
            alive = await self.client.check_session()
        except VklassConnectionError as err:
            _LOGGER.debug("Vklass keepalive failed: %s", err)
            return
        if alive:
            # These two lines are what the keepalive test reads, see examples/keepalive_test.yaml
            _LOGGER.debug("Keepalive: session alive after %.0f min idle", idle_min)
            return
        _LOGGER.debug("Keepalive: session expired after %.0f min idle", idle_min)
        if DATA_COOKIE in self.config_entry.data:
            self._session_expired()
            return
        try:
            await self.client.relogin()
        except VklassAuthError:
            self._session_expired()
        except VklassConnectionError as err:
            _LOGGER.debug("Vklass keepalive sign-in failed: %s", err)

    async def async_report_absence_today(self, student_id: int) -> AbsenceReportResult:
        """Report an absence for today for one child."""
        return await self.client.report_absence_today(student_id, datetime.now())

    async def async_get_calendar_events(
        self, student_id: int, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Fetch calendar events for one child in a date range."""
        return await self.client.get_calendar(student_id, start, end)

    async def async_presence_refresh(self, _now: datetime | None = None) -> None:
        """During school start, refresh attendance and care times, and nothing else."""
        if not is_presence_window(datetime.now()) or self.data is None:
            return
        try:
            await self._async_fetch_presence()
        except VklassAuthError:
            self._session_expired()
            return
        except VklassConnectionError as err:
            _LOGGER.debug("Presence refresh failed: %s", err)
            return
        _LOGGER.debug("Presence refresh completed")
        self.async_update_listeners()
        self._schedule_next_boundary(self.data.children)

    async def async_recompute(self, _now: datetime | None = None) -> None:
        """Recompute clock-dependent values from stored data. No network calls."""
        if self.data is None:
            return
        _recompute(self.data.children, datetime.now(), self.config_entry.options)
        self.async_update_listeners()
        self._schedule_next_boundary(self.data.children)

    def cancel_boundary(self) -> None:
        """Stop the wake-up for the next lesson boundary."""
        if self._boundary_unsub is not None:
            self._boundary_unsub()
            self._boundary_unsub = None

    def _schedule_next_boundary(self, children: dict[str, dict[str, Any]]) -> None:
        """Wake up right after the next lesson starts or ends, so the next lesson sensor changes on time."""
        self.cancel_boundary()
        now = datetime.now()
        when = next_lesson_boundary(children, now)
        if when is None:
            return
        delay = (when - now).total_seconds() + 1
        self._boundary_unsub = async_call_later(self.hass, delay, self._on_boundary)

    @callback
    def _on_boundary(self, _now: datetime) -> None:
        self._boundary_unsub = None
        if self.data is None:
            return
        _recompute(self.data.children, datetime.now(), self.config_entry.options)
        self.async_update_listeners()
        self._schedule_next_boundary(self.data.children)

    async def _async_update_data(self) -> VklassData:
        try:
            data = await self._async_fetch()
            self._schedule_next_boundary(data.children)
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
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    async def _async_fetch(self) -> VklassData:
        """Full refresh."""
        _t0 = time.monotonic()
        await self.client.ensure_login()
        children = await self.client.get_children()
        overrides: dict[str, int] = self.config_entry.options.get(OPTION_SCHOOL_IDS, {})

        # School ids: discovered automatically, kept if found, and overridable in the options flow.
        for child in children.values():
            if child["id"] is None:
                child["school_candidates"] = []
                continue
            if child["id"] not in self._discovered:
                found = await self.client.discover_school_ids(child["id"])
                if found:
                    self._discovered[child["id"]] = found
            candidates = set(self._discovered.get(child["id"], []))
            if child["school_id"] is not None:
                candidates.add(child["school_id"])
            child["school_candidates"] = sorted(candidates)

            key = str(child["id"])
            if key in overrides:
                child["school_id"] = int(overrides[key])
            elif child["school_id"] is None and candidates:
                preferred = self._discovered.get(child["id"]) or []
                child["school_id"] = preferred[0] if preferred else min(candidates)

        # A broken care page should not take calendar and news down with it.
        care_error: str | None = None
        try:
            care = await self.client.get_care_schedule()
            self._failing_sources.discard("care")
        except VklassConnectionError as err:
            self._log_source_failure("care", "care schedule", err)
            care = {}
            care_error = str(err)
        await self._async_ensure_shown_week(care)

        try:
            absences: (
                dict[int, list[dict[str, Any]]] | None
            ) = await self.client.get_absences()
            self._failing_sources.discard("absences")
        except VklassConnectionError as err:
            self._log_source_failure("absences", "absences", err)
            absences = None

        now = datetime.now()
        for child in children.values():
            events: list[dict[str, Any]] = []
            if child["id"] is not None:
                events = await self.client.get_calendar(child["id"])
            child["calendar_events"] = events
            child["care_raw"] = care.get(child["id"], {})
            child["absence_reports"] = (
                None if absences is None else absences.get(child["id"], [])
            )

            if care_error is not None:
                _LOGGER.debug(
                    "Care status for student %s: error: %s", child["id"], care_error
                )
            elif child["id"] not in care:
                _LOGGER.debug(
                    "Care status for student %s: no care schedule found", child["id"]
                )
            else:
                _LOGGER.debug("Care status for student %s: ok", child["id"])

            if child["id"] is not None and child["school_id"] is not None:
                child.update(await self._async_fetch_school_data(child))

        _recompute(children, now, self.config_entry.options)

        try:
            scoreboard = await self.client.get_scoreboard()
            self._failing_sources.discard("scoreboard")
        except VklassConnectionError as err:
            self._log_source_failure("scoreboard", "scoreboard", err)
            scoreboard = {}

        _elapsed = time.monotonic() - _t0
        _LOGGER.debug(
            "Vklass refresh completed in %.1f s (%d children)", _elapsed, len(children)
        )
        if _elapsed > 60:
            _LOGGER.warning(
                "Vklass refresh took %.0f s. Enable debug logging to see per-step timing.",
                _elapsed,
            )
        news = await self.client.get_news()
        return VklassData(
            children=children,
            news=news,
            # Built once per refresh, so the news sensor's properties only return data
            news_summary=summarize_news(news),
            scoreboard=scoreboard,
        )

    async def _async_fetch_presence(self) -> None:
        """Attendance (welcome page) and care times (care schedule)."""
        await self.client.ensure_login()
        fresh = await self.client.get_children()
        care = await self.client.get_care_schedule()
        await self._async_ensure_shown_week(care)
        now = datetime.now()
        for key, child in self.data.children.items():
            new = fresh.get(key)
            if new is not None:
                child["caretime"] = new["caretime"]
                child["check"] = new["check"]
                child["food"] = new["food"]
            child["care_raw"] = (
                care.get(child["id"], {}) if child["id"] is not None else {}
            )
        _recompute(self.data.children, now, self.config_entry.options)

    async def _async_ensure_shown_week(self, care: dict[int, dict[str, Any]]) -> None:
        """The overview page covers about four weeks. If the week shown is not in it, load that week too."""
        monday = shown_week_monday(datetime.now().date())
        if any(
            monday.isoformat() in entry.get("schedule", {}) for entry in care.values()
        ):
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

    async def _async_fetch_school_data(self, child: dict[str, Any]) -> dict[str, Any]:
        """Grades (grades 7-9 style) and courses (judgements). Either may be missing for a school."""
        data: dict[str, Any] = {}
        try:
            data.update(
                summarize_grades(
                    await self.client.get_grades(child["id"], child["school_id"])
                )
            )
        except VklassConnectionError as err:
            _LOGGER.debug("No grades for student %s: %s", child["id"], err)
            data.update(summarize_grades({}))
        try:
            data.update(
                summarize_courses(
                    await self.client.get_courses(child["id"], child["school_id"])
                )
            )
        except VklassConnectionError as err:
            _LOGGER.debug("No courses for student %s: %s", child["id"], err)
            data.update(summarize_courses({}))
        return data
