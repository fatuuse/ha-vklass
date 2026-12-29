"""Setup, entities and unload in a real Home Assistant. Invented data only."""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from pathlib import Path

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.vklass_guardian.api import VklassConnectionError
from custom_components.vklass_guardian.const import (
    DATA_SCHOOL_IDS,
    DOMAIN,
    FAILED_REFRESH_RETRY,
    STATUS_URL,
)
from custom_components.vklass_guardian.models import ChildData, VklassData

from .conftest import STUDENT_A, FakeVklassClient, make_child
from .conftest import make_entry as _entry


async def test_setup_creates_entities_and_unloads(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    entry = loaded_entry

    assert entry.state is ConfigEntryState.LOADED
    data = entry.runtime_data.data
    assert isinstance(data, VklassData)
    assert all(isinstance(c, ChildData) for c in data.children.values())
    assert data.children[str(STUDENT_A)].care_today["state"] == "07:30-16:00"

    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert entities
    platforms = {e.domain for e in entities}
    assert {"sensor", "binary_sensor", "calendar", "button", "event"} <= platforms

    # Every entity has a translated name, not a fallback
    for entity in entities:
        assert entity.translation_key or entity.original_name, entity.entity_id

    messages = next(e for e in entities if e.unique_id == f"{entry.entry_id}_messages")
    state = hass.states.get(messages.entity_id)
    assert state is not None
    assert state.state == "2"

    # The hourly light refresh updates the counters without a full refresh
    calls_before = fake_client.calls.count("children")
    await entry.runtime_data.async_keepalive()
    await hass.async_block_till_done()
    assert fake_client.calls.count("children") == calls_before

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_interval_number_moves_to_the_options(
    hass: HomeAssistant, fake_client: FakeVklassClient
) -> None:
    """Before 0.5.2 the light refresh interval was a number entity, now an option."""
    entry = _entry()
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    number = registry.async_get_or_create(
        "number", DOMAIN, f"{entry.entry_id}_keepalive_interval", config_entry=entry
    ).entity_id
    mock_restore_cache_with_extra_data(
        hass, ((State(number, "30"), {"native_value": 30.0}),)
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.minor_version == 4
    assert entry.options["light_refresh_minutes"] == 30
    assert registry.async_get(number) is None
    assert entry.runtime_data._keepalive_interval == timedelta(minutes=30)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_school_ids_are_kept_and_not_looked_up_again(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    entry = loaded_entry
    assert fake_client.calls.count("discover") == 2
    assert entry.data[DATA_SCHOOL_IDS] == {str(STUDENT_A): [9001], "900002": [9001]}
    # Saving the ids must not reload the entry
    assert entry.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert fake_client.calls.count("discover") == 2


async def test_grades_and_courses_are_not_fetched_again_the_same_week(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    entry = loaded_entry
    assert fake_client.calls.count("grades") == 2

    await entry.runtime_data.async_refresh()
    assert fake_client.calls.count("grades") == 2
    assert fake_client.calls.count("children") == 2


async def test_diagnostics_have_no_personal_data(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    from custom_components.vklass_guardian.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = loaded_entry

    text = repr(await async_get_config_entry_diagnostics(hass, entry))
    for secret in ("test-user", "test-pass", "Test Child A", str(STUDENT_A)):
        assert secret not in text, secret


async def test_version_is_logged_at_start(
    hass: HomeAssistant,
    fake_client: FakeVklassClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    manifest = (
        Path(__file__).resolve().parents[1]
        / "custom_components/vklass_guardian/manifest.json"
    )
    version = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    caplog.set_level(logging.DEBUG, logger="custom_components.vklass_guardian")
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert f"Vklass {version} starting" in caplog.text
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_new_child_gets_entities_without_reload(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    registry = er.async_get(hass)
    before = len(er.async_entries_for_config_entry(registry, loaded_entry.entry_id))
    fake_client.children["900003"] = make_child(900003, "Test Child C")

    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    entities = er.async_entries_for_config_entry(registry, loaded_entry.entry_id)
    assert len(entities) > before
    assert any("_900003_" in (e.unique_id or "") for e in entities)


async def test_child_that_returns_gets_entities_again(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    child = fake_client.children.pop("900002")
    for _ in range(2):
        await loaded_entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    fake_client.children["900002"] = child
    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, loaded_entry.entry_id)
    assert any("_900002_" in (e.unique_id or "") for e in entities)


async def test_device_of_a_removed_child_goes_after_two_refreshes(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    devices = dr.async_get(hass)
    ident = (DOMAIN, f"{loaded_entry.entry_id}_900002")
    assert devices.async_get_device(identifiers={ident}) is not None

    entities = er.async_get(hass)
    calendar_id = entities.async_get_entity_id(
        "calendar", DOMAIN, f"{loaded_entry.entry_id}_900002_schedule"
    )

    del fake_client.children["900002"]
    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    # One refresh without the child is not enough: its entities are only unavailable
    assert devices.async_get_device(identifiers={ident}) is not None
    assert calendar_id is not None
    state = hass.states.get(calendar_id)
    assert state is not None and state.state == "unavailable"

    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert devices.async_get_device(identifiers={ident}) is None
    assert entities.async_get(calendar_id) is None
    # The account device stays
    assert devices.async_get_device(identifiers={(DOMAIN, loaded_entry.entry_id)})


async def test_failed_full_refresh_keeps_data_and_retries_every_hour(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    """No network at a full refresh: the old data stays, and it is tried again every hour."""
    coordinator = loaded_entry.runtime_data
    before = coordinator.data
    fake_client.fail_with = VklassConnectionError("no network")
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.data is before
    assert before.failing_since is not None
    state = hass.states.get("sensor.vklass_notifications")
    assert state is not None
    assert state.attributes["data_current"] is False
    failed = fake_client.calls.count("children")

    # Still down an hour later: one more try, the data is kept
    async_fire_time_changed(hass, dt_util.utcnow() + FAILED_REFRESH_RETRY)
    await hass.async_block_till_done()
    assert fake_client.calls.count("children") == failed + 1
    assert coordinator.data is before

    # Back up: the next hourly try brings new data and no further retry is left
    fake_client.fail_with = None
    async_fire_time_changed(hass, dt_util.utcnow() + FAILED_REFRESH_RETRY * 2)
    await hass.async_block_till_done()
    assert coordinator.data is not before
    assert coordinator._retry_unsub is None
    assert coordinator.data.failing_since is None
    assert coordinator.data.updated_at is not None


async def test_account_without_care_sets_up_and_stops_asking_for_care(
    hass: HomeAssistant, fake_client: FakeVklassClient
) -> None:
    """HTTP 403 on the care pages: setup works, no re-auth, no Repairs issue, care not polled."""
    fake_client.care_forbidden = True
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    try:
        assert entry.state is ConfigEntryState.LOADED
        assert not list(entry.async_get_active_flows(hass, {"reauth"}))
        coordinator = entry.runtime_data
        assert coordinator.last_update_success
        child = coordinator.data.children[str(STUDENT_A)]
        assert child.care_raw is None
        # The week view is not asked for either
        assert "care_days" not in fake_client.calls
        assert not [
            issue
            for (domain, _), issue in ir.async_get(hass).issues.items()
            if domain == DOMAIN
        ]

        # Presence refreshes read only the welcome page
        care_calls = fake_client.calls.count("care")
        await coordinator._async_fetch_presence()
        assert fake_client.calls.count("care") == care_calls

        # A full refresh checks the care page again
        await coordinator.async_refresh()
        assert fake_client.calls.count("care") == care_calls + 1
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_saved_calendar_categories_get_absences(
    hass: HomeAssistant, fake_client: FakeVklassClient
) -> None:
    """Entries from before 1.2 with chosen categories get absences and leave applications."""
    template = _entry()
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=template.title,
        data=dict(template.data),
        options={"calendar_categories": ["lecture", "assignment"]},
        version=1,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    try:
        assert entry.minor_version == 4
        assert entry.options["calendar_categories"] == [
            "lecture",
            "assignment",
            "absence",
            "leave",
        ]
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_account_device_links_to_the_vklass_status_page(
    hass: HomeAssistant, loaded_entry: MockConfigEntry
) -> None:
    """The account device's link opens Vklass' page about outages; child devices have none."""
    registry = dr.async_get(hass)
    account = registry.async_get_device(identifiers={(DOMAIN, loaded_entry.entry_id)})
    assert account is not None
    assert account.configuration_url == STATUS_URL
    children = [
        device
        for device in dr.async_entries_for_config_entry(registry, loaded_entry.entry_id)
        if device.id != account.id
    ]
    assert children
    assert all(device.configuration_url is None for device in children)
