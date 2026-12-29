"""Errors that must reach the user as a message, not as a failed request in the log."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.vklass_guardian import async_remove_config_entry_device
from custom_components.vklass_guardian.api import VklassConnectionError
from custom_components.vklass_guardian.const import DOMAIN

from .conftest import FakeVklassClient, make_entry


async def test_calendar_view_shows_an_error_when_vklass_cannot_be_reached(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    fake_client: FakeVklassClient,
    loaded_entry: MockConfigEntry,
) -> None:
    """A range outside the last refresh is fetched; a failure is a 500 with a message, not a traceback."""
    entity_id = next(
        e.entity_id
        for e in er.async_entries_for_config_entry(
            er.async_get(hass), loaded_entry.entry_id
        )
        if e.domain == "calendar"
    )

    async def unreachable(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        raise VklassConnectionError("down")

    fake_client.get_calendar = unreachable  # type: ignore[method-assign]
    start = dt_util.now() + timedelta(days=200)
    end = start + timedelta(days=7)
    client = await hass_client()
    resp = await client.get(
        f"/api/calendars/{entity_id}",
        params={"start": start.isoformat(), "end": end.isoformat()},
    )
    # Home Assistant's calendar view answers any HomeAssistantError with 500
    # and "Error reading events: ..."; ServiceValidationError is a subclass.
    assert resp.status == 500
    assert "Could not fetch the calendar from Vklass" in await resp.text()


async def test_device_removal_while_the_entry_is_not_loaded(
    hass: HomeAssistant,
) -> None:
    """The children are not known then: a child's device may go, the account device stays."""
    entry = make_entry()
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    account = registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, entry.entry_id)}
    )
    child = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, f"{entry.entry_id}_900001")},
    )
    assert not await async_remove_config_entry_device(hass, entry, account)
    assert await async_remove_config_entry_device(hass, entry, child)


async def test_contact_confirmation_shows_a_repairs_issue_and_keeps_the_data(
    hass: HomeAssistant, fake_client: FakeVklassClient, loaded_entry: MockConfigEntry
) -> None:
    """No re-authentication: the user confirms in Vklass, and the issue goes when it works."""
    from homeassistant.helpers import issue_registry as ir

    from custom_components.vklass_guardian.api import VklassContactConfirmationError

    original = fake_client.get_children

    async def confirm_first(*args: Any, **kwargs: Any) -> Any:
        raise VklassContactConfirmationError("confirm")

    fake_client.get_children = confirm_first  # type: ignore[method-assign]
    coordinator = loaded_entry.runtime_data
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    issue_id = f"session_expired_{loaded_entry.entry_id}_contact"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "confirm_contact_details"
    assert coordinator.data.children
    assert not hass.config_entries.flow.async_progress_by_handler(DOMAIN)

    fake_client.get_children = original  # type: ignore[method-assign]
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
