"""Offline tests for diagnostics, the set_care_day service and the buttons. Invented data only."""

from __future__ import annotations

import importlib
import logging
import pathlib
import sys
import types
from datetime import timedelta
from types import SimpleNamespace

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _fakeha
from _fakeaio import run_tests

_fakeha.install()

ROOT = pathlib.Path(__file__).resolve().parents[1]
PKG = "vklass_under_test_platforms"
_pkg = types.ModuleType(PKG)
_pkg.__path__ = [str(ROOT / "custom_components" / "vklass")]
sys.modules[PKG] = _pkg
# diagnostics, services and button do `from . import VklassConfigEntry`; avoid importing the real __init__.
_pkg.VklassConfigEntry = object  # type: ignore[attr-defined]
# entity.py needs Home Assistant base classes the stub does not model; replace it.
sys.modules[f"{PKG}.entity"] = types.SimpleNamespace(  # type: ignore[assignment]
    VklassChildEntity=type("VklassChildEntity", (), {}),
    async_add_child_entities=lambda *a, **k: None,
)

api = importlib.import_module(f"{PKG}.api")
diagnostics = importlib.import_module(f"{PKG}.diagnostics")
services = importlib.import_module(f"{PKG}.services")
models = importlib.import_module(f"{PKG}.models")
button = importlib.import_module(f"{PKG}.button")
coordinator_module = importlib.import_module(f"{PKG}.coordinator")
HomeAssistantError = sys.modules["homeassistant.exceptions"].HomeAssistantError
Unauthorized = sys.modules["homeassistant.exceptions"].Unauthorized


# ── diagnostics ──────────────────────────────────────────────────────────────
async def _stats():
    return SimpleNamespace(files=2, bytes=1024, links=3)


async def test_diagnostics_redacts_credentials_and_omits_names_and_ids():
    entry = SimpleNamespace(
        data={
            "username": "test-user",
            "password": "test-pass",
            "cookie": "TEST-COOKIE",
            "auth_method": "password",
            "discovered_school_ids": {"111111": [222222]},
            "known_children": {"111111": "Test Child A"},
        },
        options={"school_ids": {"111111": 222222}},
        runtime_data=SimpleNamespace(
            data=SimpleNamespace(
                children={
                    "111111": models.ChildData(
                        name="Test Child A",
                        id=111111,
                        school_id=222222,
                        calendar_events=[{"title": "x"}],
                    )
                },
                news=[1, 2],
                scoreboard={"b": 1, "a": 2},
            ),
            attachments=SimpleNamespace(
                known={"ded21ca3-709f-42f7-9373-6c5dc15ad576.pdf": object()},
                async_stats=_stats,
            ),
            assignment_details={1: {}},
        ),
    )
    result = await diagnostics.async_get_config_entry_diagnostics(None, entry)
    text = repr(result)
    for secret in (
        "test-user",
        "test-pass",
        "TEST-COOKIE",
        "Test Child A",
        "111111",
        "222222",
    ):
        assert secret not in text, secret
    assert result["school_ids_configured"] == 1
    assert result["school_ids_discovered"] == 1
    assert result["children_remembered"] == 1
    assert result["children"] == [
        {
            "has_school_id": True,
            "fields_with_data": ["calendar_events", "id", "name", "school_id"],
        }
    ]
    assert result["news_items"] == 2
    assert result["scoreboard_keys"] == ["a", "b"]
    assert result["attachments"] == {
        "known_now": 1,
        "cached_files": 2,
        "cached_bytes": 1024,
        "known_links": 3,
    }
    assert result["assignment_pages_read"] == 1
    assert "ded21ca3" not in text


# ── services ─────────────────────────────────────────────────────────────────
class _Client:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple] = []
        self.error = error

    async def set_care_day(self, *args):
        self.calls.append(args)
        if self.error:
            raise self.error


def _coordinator(client: _Client):
    """The real coordinator object, built without Home Assistant (no __init__)."""
    coordinator = coordinator_module.VklassCoordinator.__new__(
        coordinator_module.VklassCoordinator
    )
    coordinator.client = client
    coordinator.data = SimpleNamespace(children={"111111": models.ChildData(id=111111)})
    coordinator.refreshed = 0

    async def refresh() -> None:
        coordinator.refreshed += 1

    coordinator.async_request_refresh = refresh
    return coordinator


def _hass(coordinator, *, user=None, loaded=True):
    state = sys.modules["homeassistant.config_entries"].ConfigEntryState
    entry = SimpleNamespace(
        state=state.LOADED if loaded else state.NOT_LOADED, runtime_data=coordinator
    )

    async def get_user(user_id):
        return user

    return SimpleNamespace(
        config_entries=SimpleNamespace(async_entries=lambda domain: [entry]),
        auth=SimpleNamespace(async_get_user=get_user),
    )


def _call(user_id=None, student_id=111111):
    return SimpleNamespace(
        context=SimpleNamespace(user_id=user_id),
        data={
            "student_id": student_id,
            "school_id": 222222,
            "date": "2026-01-05",
            "start": "07:00",
            "end": "16:00",
            "on_leave": False,
            "message": "",
        },
    )


async def test_service_runs_for_a_system_call_and_refreshes():
    coordinator = _coordinator(_Client())
    await services._handle_set_care_day(_hass(coordinator), _call())
    assert len(coordinator.client.calls) == 1
    assert coordinator.refreshed == 1


async def test_service_rejects_a_non_admin_user():
    coordinator = _coordinator(_Client())
    hass = _hass(coordinator, user=SimpleNamespace(is_admin=False))
    try:
        await services._handle_set_care_day(hass, _call(user_id="u1"))
    except Unauthorized:
        pass
    else:
        raise AssertionError("expected Unauthorized")
    assert coordinator.client.calls == []


async def test_service_allows_an_admin_user():
    coordinator = _coordinator(_Client())
    hass = _hass(coordinator, user=SimpleNamespace(is_admin=True))
    await services._handle_set_care_day(hass, _call(user_id="u1"))
    assert len(coordinator.client.calls) == 1


async def test_service_unknown_student_raises_a_translated_error():
    coordinator = _coordinator(_Client())
    try:
        await services._handle_set_care_day(
            _hass(coordinator), _call(student_id=999999)
        )
    except HomeAssistantError as err:
        assert err.translation_key == "student_not_found"
        assert err.translation_domain == "vklass"
    else:
        raise AssertionError("expected HomeAssistantError")


async def test_service_connection_error_is_translated_with_the_reason():
    coordinator = _coordinator(_Client(api.VklassConnectionError("boom")))
    try:
        await services._handle_set_care_day(_hass(coordinator), _call())
    except HomeAssistantError as err:
        assert err.translation_key == "set_care_day_failed"
        assert err.translation_placeholders == {"error": "boom"}
    else:
        raise AssertionError("expected HomeAssistantError")
    assert coordinator.refreshed == 0


# ── buttons ──────────────────────────────────────────────────────────────────
def _absence_button(result=None, error: Exception | None = None):
    class _C:
        refreshed = 0

        async def async_report_absence_today(self, student_id):
            if error:
                raise error
            return result

        async def async_request_refresh(self):
            self.refreshed += 1

    obj = button.VklassReportAbsenceButton.__new__(button.VklassReportAbsenceButton)
    obj.coordinator = _C()
    obj._child_key = "111111"
    obj.child = models.ChildData(id=111111)
    return obj


async def test_absence_button_refreshes_after_success():
    obj = _absence_button(result=models.AbsenceReportResult.REPORTED)
    await obj.async_press()
    assert obj.coordinator.refreshed == 1


async def test_absence_button_maps_errors_to_translated_errors():
    cases = [
        (api.VklassAuthError("x"), "login_rejected"),
        (api.VklassConnectionError("x"), "absence_report_failed"),
    ]
    for error, key in cases:
        try:
            await _absence_button(error=error).async_press()
        except HomeAssistantError as err:
            assert err.translation_key == key, key
        else:
            raise AssertionError(key)
    try:
        await _absence_button(
            result=models.AbsenceReportResult.ALREADY_ABSENT
        ).async_press()
    except HomeAssistantError as err:
        assert err.translation_key == "absence_already_reported"
    else:
        raise AssertionError("already_absent")


async def test_update_button_refreshes():
    class _C:
        refreshed = 0

        async def async_request_refresh(self):
            self.refreshed += 1

    obj = button.VklassUpdateButton.__new__(button.VklassUpdateButton)
    obj.coordinator = _C()
    await obj.async_press()
    assert obj.coordinator.refreshed == 1


# ── coordinator: session expiry, translated errors, thin setup ──────────────
def _bare_coordinator():
    coordinator = coordinator_module.VklassCoordinator.__new__(
        coordinator_module.VklassCoordinator
    )
    coordinator.hass = object()
    coordinator.reauth_started = 0
    coordinator.config_entry = SimpleNamespace(
        entry_id="entry1",
        async_start_reauth=lambda hass: setattr(
            coordinator, "reauth_started", coordinator.reauth_started + 1
        ),
    )
    coordinator._issue_id = "session_expired_test"
    coordinator._expired_logged = False
    coordinator._keepalive_interval = coordinator_module.KEEPALIVE_INTERVAL
    coordinator.news_days = coordinator_module.NEWS_DAYS_RANGE[0]
    coordinator._keepalive_unsub = None
    coordinator.data = None
    coordinator._retry_unsub = None

    async def _no_op(*args):
        return None

    coordinator.attachments = SimpleNamespace(async_update=_no_op, async_cleanup=_no_op)
    return coordinator


class _LogCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


async def test_session_expired_logs_once_but_keeps_the_repairs_issue_and_reauth():
    coordinator = _bare_coordinator()
    capture = _LogCapture()
    logger = logging.getLogger(coordinator_module.__name__)
    logger.addHandler(capture)
    try:
        for _ in range(3):
            coordinator._session_expired()
    finally:
        logger.removeHandler(capture)
    assert len(capture.messages) == 1
    assert coordinator.reauth_started == 3
    issues = sys.modules["homeassistant.helpers.issue_registry"].recorded
    assert ("create", "session_expired_test") in issues


async def test_a_working_refresh_removes_the_issue_and_allows_a_new_warning():
    coordinator = _bare_coordinator()
    coordinator._session_expired()
    coordinator._session_ok()
    assert coordinator._expired_logged is False
    assert ("delete", "session_expired_test") in sys.modules[
        "homeassistant.helpers.issue_registry"
    ].recorded


async def test_update_errors_are_translated():
    coordinator = _bare_coordinator()
    cases = [
        (api.VklassAuthError("nope"), "login_failed"),
        (api.VklassConnectionError("down"), "update_failed"),
    ]
    for error, key in cases:

        async def fetch(error=error):
            raise error

        coordinator._async_fetch = fetch
        try:
            await coordinator._async_update_data()
        except HomeAssistantError as err:
            assert err.translation_key == key
            assert err.translation_placeholders == {"error": str(error)}
        else:
            raise AssertionError(key)


async def test_options_listener_reloads_only_when_options_changed():
    coordinator = _bare_coordinator()
    coordinator.applied_options = {"a": 1}
    reloaded: list[str] = []

    async def reload(entry_id):
        reloaded.append(entry_id)

    hass = SimpleNamespace(config_entries=SimpleNamespace(async_reload=reload))
    same = SimpleNamespace(options={"a": 1}, entry_id="e1")
    changed = SimpleNamespace(options={"a": 2}, entry_id="e1")
    await coordinator._async_options_updated(hass, same)
    assert reloaded == []
    await coordinator._async_options_updated(hass, changed)
    assert reloaded == ["e1"]


async def test_async_start_registers_timers_and_listener_for_unload():
    coordinator = _bare_coordinator()
    coordinator.cancel_boundary = lambda: None
    unloads: list[object] = []
    entry = SimpleNamespace(
        async_on_unload=unloads.append,
        add_update_listener=lambda listener: lambda: None,
    )
    coordinator.async_start(entry)
    # Includes the recompute right after midnight
    assert len(unloads) == 8


class _LightClient:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    async def get_scoreboard(self) -> dict[str, int]:
        if self.error:
            raise self.error
        return {"messages": 3, "notifications": 1}

    async def get_news(self, days: int = 7) -> list[dict[str, str]]:
        return [{"title": "Test news", "published": "2026-12-04", "intro": "x"}]


def _light_coordinator(error: Exception | None = None, cookie: bool = False):
    coordinator = _bare_coordinator()
    coordinator.client = _LightClient(error)
    coordinator.config_entry.data = {"cookie": "TEST-COOKIE"} if cookie else {}
    coordinator._keepalive_paused = lambda: False
    coordinator._skip_on_weekend = lambda now: False
    coordinator.data = models.VklassData(
        children={},
        news=[],
        news_summary=models.NewsSummary(count=0, articles=[], latest_text=""),
        scoreboard={},
    )
    pushed: list[object] = []
    coordinator.async_update_listeners = lambda: pushed.append(coordinator.data)
    coordinator._session_ok = lambda: None
    return coordinator, pushed


async def test_light_refresh_updates_scoreboard_and_news():
    coordinator, pushed = _light_coordinator()
    await coordinator.async_keepalive()
    assert coordinator.data.scoreboard == {"messages": 3, "notifications": 1}
    assert coordinator.data.news_summary.count == 1
    assert pushed == [coordinator.data]


async def test_light_refresh_failure_keeps_old_data_and_marks_it():
    coordinator, pushed = _light_coordinator(api.VklassConnectionError("down"))
    await coordinator.async_keepalive()
    assert coordinator.data.scoreboard == {}
    failing_since = coordinator.data.failing_since
    assert failing_since is not None
    # Pushed once, so the notifications sensor shows that the data is old
    assert pushed == [coordinator.data]
    await coordinator.async_keepalive()
    assert coordinator.data.failing_since == failing_since
    assert len(pushed) == 1
    # Works again: marked as current
    coordinator.client.error = None
    await coordinator.async_keepalive()
    assert coordinator.data.failing_since is None
    assert coordinator.data.updated_at is not None


async def test_light_refresh_with_expired_cookie_starts_reauth():
    coordinator, pushed = _light_coordinator(api.VklassAuthError("gone"), cookie=True)
    await coordinator.async_keepalive()
    assert coordinator.reauth_started == 1
    assert pushed == []


def test_keepalive_interval_change_restarts_the_timer():
    coordinator = _bare_coordinator()
    started: list[int] = []
    coordinator._start_keepalive = lambda: started.append(1)
    coordinator.async_set_keepalive_interval(coordinator_module.KEEPALIVE_INTERVAL)
    assert started == []
    coordinator.async_set_keepalive_interval(timedelta(minutes=30))
    assert started == [1]
    assert coordinator._keepalive_interval == timedelta(minutes=30)


def test_care_issue_appears_after_two_days_and_goes_away():
    from datetime import datetime as dt

    coordinator = _bare_coordinator()
    coordinator._care_issue_id = "care_test"
    coordinator._care_failing_since = None
    saved: list[dict] = []
    coordinator.config_entry.data = {}

    def update_entry(entry, data):
        entry.data = data
        saved.append(data)

    coordinator.hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_update_entry=update_entry)
    )
    issues = sys.modules["homeassistant.helpers.issue_registry"].recorded
    issues.clear()
    start = dt(2026, 12, 1, 7, 0)
    coordinator._care_failed(start)
    coordinator._care_failed(start + timedelta(days=1))
    assert ("create", "care_test") not in issues
    coordinator._care_failed(start + timedelta(days=2))
    assert ("create", "care_test") in issues
    # The start of the failure was saved once, so a restart keeps counting from it
    assert saved[0] == {"care_failing_since": "2026-12-01T07:00:00"}
    coordinator._care_ok()
    assert ("delete", "care_test") in issues
    assert coordinator._care_failing_since is None
    assert saved[-1] == {}
    assert len(saved) == 2


def test_light_refresh_runs_once_a_day_on_weekends():
    from datetime import datetime as dt

    coordinator = _bare_coordinator()
    coordinator._weekend_refresh_day = None
    friday = dt(2026, 12, 11, 8, 0)
    saturday_morning = dt(2026, 12, 12, 11, 0)
    saturday_noon = dt(2026, 12, 12, 12, 0)
    saturday_later = dt(2026, 12, 12, 13, 0)
    sunday_noon = dt(2026, 12, 13, 12, 0)
    assert coordinator._skip_on_weekend(friday) is False
    assert coordinator._skip_on_weekend(saturday_morning) is True
    assert coordinator._skip_on_weekend(saturday_noon) is False
    assert coordinator._skip_on_weekend(saturday_later) is True
    assert coordinator._skip_on_weekend(sunday_noon) is False


if __name__ == "__main__":
    run_tests(globals())


async def test_connection_error_keeps_the_previous_data():
    coordinator = _bare_coordinator()
    previous = models.VklassData(
        children={},
        news=[],
        news_summary=models.NewsSummary(count=0, articles=[], latest_text=""),
        scoreboard={},
    )
    coordinator.data = previous

    async def fetch():
        raise api.VklassConnectionError("no network")

    coordinator._async_fetch = fetch
    assert await coordinator._async_update_data() is previous
    assert previous.failing_since is not None
    assert coordinator._retry_unsub is not None
    # An auth error is still raised, also with previous data
    coordinator._create_session_issue = lambda: None

    async def refused():
        raise api.VklassAuthError("nope")

    coordinator._async_fetch = refused
    try:
        await coordinator._async_update_data()
    except HomeAssistantError:
        return
    raise AssertionError("expected an auth error")


# ── get_attachment_url ───────────────────────────────────────────────────────
GUID = "ded21ca3-709f-42f7-9373-6c5dc15ad576"


def _attachment_hass(known: bool):
    files_module = importlib.import_module(f"{PKG}.files")

    async def async_ref(key):
        if not known:
            raise files_module.FileNotKnownError(key)
        return object()

    entry = SimpleNamespace(
        domain="vklass",
        state=services.ConfigEntryState.LOADED,
        runtime_data=SimpleNamespace(attachments=SimpleNamespace(async_ref=async_ref)),
    )
    return SimpleNamespace(
        config_entries=SimpleNamespace(
            async_get_entry=lambda entry_id: entry if entry_id == "entry1" else None
        )
    )


async def test_attachment_url_is_signed_and_limited_in_time():
    call = SimpleNamespace(
        data={
            "media_content_id": f"media-source://vklass/entry1/{GUID}.pdf",
            "expires": 30,
        }
    )
    result = await services._handle_get_attachment_url(_attachment_hass(True), call)
    assert result["path"] == f"/api/vklass/file/entry1/{GUID}.pdf?authSig=test"
    # No external URL configured in the test: the path is the link
    assert result["url"] == result["path"]
    assert "expires" in result


async def test_attachment_url_for_unknown_files_is_refused():
    for media_id in (
        f"media-source://vklass/entry1/{GUID}.pdf",
        f"media-source://vklass/other/{GUID}.pdf",
        "media-source://media_source/local/secret.pdf",
    ):
        call = SimpleNamespace(data={"media_content_id": media_id, "expires": 30})
        try:
            await services._handle_get_attachment_url(_attachment_hass(False), call)
        except HomeAssistantError as err:
            assert err.translation_key == "attachment_not_found"
        else:
            raise AssertionError(media_id)


# ── assignment pages ─────────────────────────────────────────────────────────
class _DetailsClient:
    def __init__(self, missing: set[int] | None = None) -> None:
        self.read: list[str] = []
        self.missing = missing or set()

    async def get_assignment_details(self, url):
        self.read.append(url)
        if int(url.rsplit("/", 1)[1]) in self.missing:
            raise api.VklassNotAvailableError("403")
        return {
            "kind": "Prov",
            "subject": "Matematik",
            "assessment": "Ingen bedömning",
            "files": [
                {"name": "Glosor.pdf", "url": f"https://files.vklass.se/{GUID}.pdf"}
            ],
        }


def _assignments(count: int):
    from datetime import date

    today = date.today().isoformat()
    return [
        {
            "id": n,
            "title": f"Assignment {n}",
            "category": "assignment",
            "cancelled": False,
            "start": f"{today}T00:00:00",
            "url": f"https://custodian.vklass.se/Calendar/Assignment/{n}",
        }
        for n in range(count)
    ]


async def test_assignment_pages_read_once_and_a_few_per_refresh():
    from datetime import date

    coordinator = _bare_coordinator()
    coordinator.client = _DetailsClient(missing={1})
    coordinator._assignment_details = {}
    events = _assignments(7)
    children = {"1": models.ChildData(id=1, name="Alex", calendar_events=events)}

    await coordinator._async_assignment_details(children, date.today())
    limit = coordinator_module.ASSIGNMENT_DETAILS_PER_REFRESH
    assert len(coordinator.client.read) == limit
    first = events[0]
    assert first["assessment"] == "Ingen bedömning"
    assert (first["kind"], first["subject"]) == ("Prov", "Matematik")
    assert first["files"][0]["media_content_id"].startswith(
        "media-source://vklass/entry1/"
    )
    # A page the account cannot open is remembered as empty, not read again
    assert events[1]["files"] == []

    # Next refresh: only the rest
    await coordinator._async_assignment_details(children, date.today())
    assert len(coordinator.client.read) == 7
    await coordinator._async_assignment_details(children, date.today())
    assert len(coordinator.client.read) == 7

    # Assignments that are gone are forgotten
    children["1"].calendar_events = events[:2]
    await coordinator._async_assignment_details(children, date.today())
    assert set(coordinator.assignment_details) == {0, 1}


# ── calendar view ────────────────────────────────────────────────────────────
class _CalendarClient:
    def __init__(self) -> None:
        self.requests = 0

    async def get_calendar(self, student_id, start=None, end=None):
        self.requests += 1
        return [{"title": "Fetched", "start": "2026-01-05T08:00:00", "end": None}]


def _calendar_coordinator():
    from datetime import datetime

    coordinator = _bare_coordinator()
    coordinator.client = _CalendarClient()
    midnight = (
        datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    )
    coordinator._calendar_windows = {111: (midnight, midnight + timedelta(days=14))}
    coordinator._calendar_ranges = {}
    tomorrow = (midnight + timedelta(days=1)).replace(tzinfo=None)
    coordinator.data = models.VklassData(
        children={
            "1": models.ChildData(
                id=111,
                name="Alex",
                calendar_events=[
                    {
                        "title": "Math",
                        "start": tomorrow.replace(hour=8).isoformat(),
                        "end": tomorrow.replace(hour=9).isoformat(),
                    },
                    {
                        "title": "Later",
                        "start": (tomorrow + timedelta(days=5)).isoformat(),
                        "end": None,
                    },
                ],
            )
        },
        news=[],
        news_summary=models.NewsSummary(count=0, articles=[], latest_text=""),
        scoreboard={},
    )
    return coordinator, midnight


async def test_calendar_view_inside_the_window_makes_no_request():
    coordinator, midnight = _calendar_coordinator()
    events = await coordinator.async_get_calendar_events(
        111, midnight + timedelta(days=1), midnight + timedelta(days=2)
    )
    assert [e["title"] for e in events] == ["Math"]
    assert coordinator.client.requests == 0


async def test_calendar_view_outside_the_window_is_fetched_once():
    coordinator, midnight = _calendar_coordinator()
    start, end = midnight - timedelta(days=7), midnight + timedelta(days=28)
    first = await coordinator.async_get_calendar_events(111, start, end)
    again = await coordinator.async_get_calendar_events(111, start, end)
    assert first == again
    assert coordinator.client.requests == 1
    # Another child, or another range, is its own request
    await coordinator.async_get_calendar_events(222, start, end)
    assert coordinator.client.requests == 2


async def test_full_refresh_fetches_the_calendar_from_monday():
    from datetime import datetime

    calls = []

    class _Client:
        async def get_calendar(self, student_id, start=None, end=None):
            calls.append((start, end))
            return []

    coordinator = _bare_coordinator()
    coordinator.client = _Client()
    coordinator._calendar_windows = {}
    coordinator._calendar_ranges = {}
    # Only the calendar part of a full refresh is exercised here
    now = datetime.now().astimezone()
    window = coordinator_module.calendar_window(now)
    assert window[0].weekday() == 0
    assert window[0] <= now.replace(hour=0, minute=0, second=0, microsecond=0)
    assert (
        window[1] - now.replace(hour=0, minute=0, second=0, microsecond=0)
    ).days == 14


async def test_reported_absences_show_in_the_calendar_view():
    coordinator, midnight = _calendar_coordinator()
    summaries = importlib.import_module(f"{PKG}.summaries")
    tomorrow = (midnight + timedelta(days=1)).replace(tzinfo=None)
    report = {
        "id": 5,
        "start": tomorrow.replace(hour=6, minute=16).isoformat(),
        "end": tomorrow.replace(hour=23, minute=59).isoformat(),
        "type": "VALID",
        "created": None,
        "created_by": "Test Guardian",
    }
    child = coordinator.data.children["1"]
    child.absence_events = summaries.absence_calendar_items([report])
    events = await coordinator.async_get_calendar_events(
        111, midnight + timedelta(days=1), midnight + timedelta(days=2)
    )
    absence = [e for e in events if e.get("category") == "absence"]
    assert len(absence) == 1
    assert absence[0]["title"] == "Frånvaro"
    # No names of who reported it
    assert "Test Guardian" not in repr(absence)
    assert coordinator.client.requests == 0
