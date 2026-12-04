"""Config flow in a real Home Assistant. Vklass is never called. Invented data only."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.vklass.api import VklassAuthError, VklassConnectionError
from custom_components.vklass.const import (
    AUTH_PASSWORD,
    CONF_AUTH_METHOD,
    DATA_PASSWORD,
    DATA_USERNAME,
    DOMAIN,
)

from .conftest import SCHOOL, STUDENT_A

CHILDREN: dict[str, dict[str, Any]] = {
    str(STUDENT_A): {
        "name": "Test Child A",
        "id": STUDENT_A,
        "school_id": SCHOOL,
        "school_candidates": [SCHOOL],
        "caretime": None,
        "check": None,
        "food": {},
    }
}
CHILDREN_FOR_PASSWORD = "custom_components.vklass.config_flow._children_for_password"


async def _start_password_flow(hass: HomeAssistant) -> dict[str, Any]:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_AUTH_METHOD: AUTH_PASSWORD}
    )
    assert result["step_id"] == "password"
    return result


async def test_password_flow_creates_an_entry(
    hass: HomeAssistant, fake_client: Any
) -> None:
    result = await _start_password_flow(hass)
    with patch(CHILDREN_FOR_PASSWORD, return_value=CHILDREN):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {DATA_USERNAME: " Test-User ", DATA_PASSWORD: "test-pass"},
        )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "settings"

    defaults = result["data_schema"]({})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], defaults)
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][DATA_USERNAME] == "Test-User"
    entry = result["result"]
    assert entry.unique_id == "test-user"
    # The new entry is set up with the fake client. Unload it so no timers are left running.
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_wrong_password_shows_an_error(hass: HomeAssistant) -> None:
    result = await _start_password_flow(hass)
    with patch(CHILDREN_FOR_PASSWORD, side_effect=VklassAuthError("no")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {DATA_USERNAME: "test-user", DATA_PASSWORD: "wrong"}
        )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}


async def test_connection_error_shows_an_error(hass: HomeAssistant) -> None:
    result = await _start_password_flow(hass)
    with patch(CHILDREN_FOR_PASSWORD, side_effect=VklassConnectionError("down")):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {DATA_USERNAME: "test-user", DATA_PASSWORD: "x"}
        )
    assert result["errors"] == {"base": "cannot_connect"}
