"""The school device tracker in a real Home Assistant, alone and in a person."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import STUDENT_A, FakeVklassClient


def _add_zone(
    hass: HomeAssistant, entity_id: str, name: str, *, passive: bool = False
) -> None:
    """Put a zone state in place, as the zone component does for a configured zone.

    async_setup_component("zone", ...) does nothing here: the zone component is already set up
    when the entry loads, so the zones passed in a test are never created.
    """
    hass.states.async_set(
        entity_id,
        "0",
        {
            "friendly_name": name,
            "latitude": 59.0,
            "longitude": 18.0,
            "radius": 150,
            "passive": passive,
            "editable": False,
        },
    )


async def _enabled_tracker(hass: HomeAssistant, entry: MockConfigEntry) -> str:
    """The tracker is disabled by default: enable it and reload, as a user would."""
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "device_tracker",
        "vklass_guardian",
        f"{entry.entry_id}_{STUDENT_A}_school_presence",
    )
    assert entity_id is not None
    assert (
        registry.async_get(entity_id).disabled_by
        is er.RegistryEntryDisabler.INTEGRATION
    )
    registry.async_update_entity(entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entity_id


async def test_tracker_is_at_school_while_checked_in(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    fake_client.children[str(STUDENT_A)]["check"] = "Ej närvarande"
    entity_id = await _enabled_tracker(hass, loaded_entry)
    assert hass.states.get(entity_id).state == "unknown"
    assert hass.states.get(entity_id).attributes["source_type"] == "gps"

    fake_client.children[str(STUDENT_A)]["check"] = "Incheckad (08:12)"
    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state.state == "School"
    assert state.attributes["time"] == "08:12"

    fake_client.children[str(STUDENT_A)]["check"] = "Utcheckad (16:05)"
    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "unknown"


async def test_person_is_at_school_through_the_tracker(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    """A person takes the location from it; while unknown it is left out."""
    fake_client.children[str(STUDENT_A)]["check"] = "Incheckad (08:12)"
    entity_id = await _enabled_tracker(hass, loaded_entry)
    assert await async_setup_component(
        hass,
        "person",
        {"person": [{"id": "child", "name": "Child", "device_trackers": [entity_id]}]},
    )
    await hass.async_block_till_done()
    assert hass.states.get("person.child").state == "School"

    fake_client.children[str(STUDENT_A)]["check"] = "Utcheckad (16:05)"
    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get("person.child").state == "unknown"


async def test_tracker_is_placed_in_the_chosen_school_zone(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    """With a zone chosen under Configure, the child and the person are in that zone."""
    _add_zone(hass, "zone.testskolan", "Testskolan")
    fake_client.children[str(STUDENT_A)]["check"] = "Incheckad (08:12)"
    entity_id = await _enabled_tracker(hass, loaded_entry)

    # Configure: the zone field sits next to the child's school id field
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    zone_field = "Test Child A – school zone"
    user_input = result["data_schema"]({zone_field: "zone.testskolan"})
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input
    )
    await hass.async_block_till_done()
    assert loaded_entry.options["school_zones"] == {str(STUDENT_A): "zone.testskolan"}

    state = hass.states.get(entity_id)
    assert state.state == "Testskolan"
    assert state.attributes["latitude"] == 59.0
    assert state.attributes["longitude"] == 18.0

    assert await async_setup_component(
        hass,
        "person",
        {"person": [{"id": "child", "name": "Child", "device_trackers": [entity_id]}]},
    )
    await hass.async_block_till_done()
    person = hass.states.get("person.child")
    assert person.state == "Testskolan"
    assert person.attributes["latitude"] == 59.0

    # Checked out: unknown again, so the person is left to the other trackers
    fake_client.children[str(STUDENT_A)]["check"] = "Utcheckad (16:05)"
    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "unknown"


async def test_passive_zone_still_names_the_school(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    """A passive zone (no automations) is not found from coordinates: the name is given."""
    _add_zone(hass, "zone.tyst_skola", "Tyst skola", passive=True)
    fake_client.children[str(STUDENT_A)]["check"] = "Incheckad (08:12)"
    entity_id = await _enabled_tracker(hass, loaded_entry)
    hass.config_entries.async_update_entry(
        loaded_entry,
        options={
            **loaded_entry.options,
            "school_zones": {str(STUDENT_A): "zone.tyst_skola"},
        },
    )
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "Tyst skola"


async def test_old_data_does_not_keep_the_child_at_school(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    """While Vklass cannot be reached the check-in may be hours old: unknown instead."""
    from custom_components.vklass_guardian.api import VklassConnectionError

    fake_client.children[str(STUDENT_A)]["check"] = "Incheckad (08:12)"
    entity_id = await _enabled_tracker(hass, loaded_entry)
    assert hass.states.get(entity_id).state == "School"

    async def unreachable(*args: object, **kwargs: object) -> None:
        raise VklassConnectionError("down")

    fake_client.get_children = unreachable  # type: ignore[method-assign]
    await loaded_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "unknown"
