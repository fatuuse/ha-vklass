"""Setup, entities and unload in a real Home Assistant. Invented data only."""

from __future__ import annotations

from collections.abc import AsyncGenerator

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.vklass.const import (
    AUTH_PASSWORD,
    CONF_AUTH_METHOD,
    DATA_PASSWORD,
    DATA_SCHOOL_IDS,
    DATA_USERNAME,
    DOMAIN,
)
from custom_components.vklass.models import ChildData, VklassData

from .conftest import STUDENT_A, FakeVklassClient


@pytest.fixture
async def loaded_entry(
    hass: HomeAssistant, fake_client: FakeVklassClient
) -> AsyncGenerator[MockConfigEntry]:
    """A loaded entry. Unloaded afterwards, so no timers are left running."""
    entry = _entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield entry
    if entry.state is ConfigEntryState.LOADED:
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


def _entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Vklass (test)",
        unique_id="test-user",
        data={
            CONF_AUTH_METHOD: AUTH_PASSWORD,
            DATA_USERNAME: "test-user",
            DATA_PASSWORD: "test-pass",
        },
    )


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
    assert {"sensor", "binary_sensor", "calendar", "button", "number"} <= platforms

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


async def test_interval_number_is_disabled_by_default(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    entry = loaded_entry

    registry = er.async_get(hass)
    number = registry.async_get_entity_id(
        "number", DOMAIN, f"{entry.entry_id}_keepalive_interval"
    )
    assert number is not None
    assert (
        registry.async_get(number).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    )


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


async def test_grades_and_courses_are_fetched_once_a_day(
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
    from custom_components.vklass.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry = loaded_entry

    text = repr(await async_get_config_entry_diagnostics(hass, entry))
    for secret in ("test-user", "test-pass", "Test Child A", str(STUDENT_A)):
        assert secret not in text, secret
