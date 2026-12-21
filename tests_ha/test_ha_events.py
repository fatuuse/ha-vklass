"""Event entities in a real Home Assistant: one for the account, one per child."""

from __future__ import annotations

from datetime import date

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import STUDENT_A, FakeVklassClient


def _event_entity(hass: HomeAssistant, entry: MockConfigEntry, unique_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id("event", "vklass", unique_id)
    assert entity_id is not None, unique_id
    return entity_id


async def test_events_fire_on_changes_not_at_start(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    entry = loaded_entry
    account = _event_entity(hass, entry, f"{entry.entry_id}_events")
    child = _event_entity(hass, entry, f"{entry.entry_id}_{STUDENT_A}_events")

    # Start-up only records: no event yet
    assert hass.states.get(account).state == "unknown"
    assert hass.states.get(child).state == "unknown"

    fake_client.children[str(STUDENT_A)]["check"] = "Närvarande"
    fake_client.news = [
        {
            "id": 42,
            "title": "Test letter",
            "publish_date": date.today().isoformat(),
            "author": None,
            "intro": "",
            "text": "",
            "tags": [],
            "files": [],
            "children": ["Test Child A"],
            "url": None,
        }
    ]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get(child)
    assert state.attributes["event_type"] == "attendance_changed"
    assert state.attributes["status"] == "Närvarande"
    assert state.attributes["child"] == "Test Child A"

    state = hass.states.get(account)
    assert state.attributes["event_type"] == "new_article"
    assert state.attributes["title"] == "Test letter"

    # The same data again: no new event
    fired_at = hass.states.get(child).state
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(child).state == fired_at
