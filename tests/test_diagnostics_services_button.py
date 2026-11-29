"""Offline tests for diagnostics, the set_care_day service and the buttons. Invented data only."""

from __future__ import annotations

import importlib
import pathlib
import sys
import types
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
# entity.py and coordinator.py need Home Assistant base classes the stub does not model; replace them.
sys.modules[f"{PKG}.coordinator"] = types.SimpleNamespace(VklassCoordinator=object)  # type: ignore[assignment]
sys.modules[f"{PKG}.entity"] = types.SimpleNamespace(  # type: ignore[assignment]
    VklassChildEntity=type("VklassChildEntity", (), {}),
    async_track_child_removal=lambda *a, **k: None,
)

api = importlib.import_module(f"{PKG}.api")
diagnostics = importlib.import_module(f"{PKG}.diagnostics")
services = importlib.import_module(f"{PKG}.services")
button = importlib.import_module(f"{PKG}.button")
HomeAssistantError = sys.modules["homeassistant.exceptions"].HomeAssistantError
Unauthorized = sys.modules["homeassistant.exceptions"].Unauthorized


# ── diagnostics ──────────────────────────────────────────────────────────────
async def test_diagnostics_redacts_credentials_and_omits_names_and_ids():
    entry = SimpleNamespace(
        data={
            "username": "test-user",
            "password": "test-pass",
            "cookie": "TEST-COOKIE",
            "auth_method": "password",
        },
        options={"school_ids": {"111111": 222222}},
        runtime_data=SimpleNamespace(
            data={
                "children": {
                    "111111": {
                        "name": "Test Child A",
                        "id": 111111,
                        "school_id": 222222,
                        "lessons": [1],
                        "empty": [],
                    }
                },
                "news": [1, 2],
                "scoreboard": {"b": 1, "a": 2},
            }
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
    assert result["children"] == [
        {
            "has_school_id": True,
            "fields_with_data": ["id", "lessons", "name", "school_id"],
        }
    ]
    assert result["news_items"] == 2
    assert result["scoreboard_keys"] == ["a", "b"]


# ── services ─────────────────────────────────────────────────────────────────
class _Client:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple] = []
        self.error = error

    async def set_care_day(self, *args):
        self.calls.append(args)
        if self.error:
            raise self.error


class _Coordinator:
    def __init__(self, client: _Client) -> None:
        self.client = client
        self.data = {"children": {"111111": {"id": 111111}}}
        self.refreshed = 0

    async def async_request_refresh(self) -> None:
        self.refreshed += 1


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
    coordinator = _Coordinator(_Client())
    await services._handle_set_care_day(_hass(coordinator), _call())
    assert len(coordinator.client.calls) == 1
    assert coordinator.refreshed == 1


async def test_service_rejects_a_non_admin_user():
    coordinator = _Coordinator(_Client())
    hass = _hass(coordinator, user=SimpleNamespace(is_admin=False))
    try:
        await services._handle_set_care_day(hass, _call(user_id="u1"))
    except Unauthorized:
        pass
    else:
        raise AssertionError("expected Unauthorized")
    assert coordinator.client.calls == []


async def test_service_allows_an_admin_user():
    coordinator = _Coordinator(_Client())
    hass = _hass(coordinator, user=SimpleNamespace(is_admin=True))
    await services._handle_set_care_day(hass, _call(user_id="u1"))
    assert len(coordinator.client.calls) == 1


async def test_service_unknown_student_raises_a_translated_error():
    coordinator = _Coordinator(_Client())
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
    coordinator = _Coordinator(_Client(api.VklassConnectionError("boom")))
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
    obj.child = {"id": 111111}
    return obj


async def test_absence_button_refreshes_after_success():
    obj = _absence_button(result="reported")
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
        await _absence_button(result="already_absent").async_press()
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


if __name__ == "__main__":
    run_tests(globals())
