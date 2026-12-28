"""Logging in with BankID and Freja eID in the config flow, with a fake Vklass login."""

from __future__ import annotations

from typing import Any, ClassVar
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.vklass.const import (
    AUTH_BANKID,
    AUTH_FREJA,
    CONF_AUTH_METHOD,
    DATA_COOKIE,
    DATA_ORGANISATION_ID,
    DOMAIN,
)
from custom_components.vklass.eid import EidError, EidPending, EidStatus

from .test_ha_config_flow import CHILDREN, CHILDREN_FOR_COOKIE

EID_LOGIN = "custom_components.vklass.config_flow.eid.EidLogin"


class FakeEidLogin:
    """Confirms on the first status call. Remembers what it was given."""

    started_with: ClassVar[list[str]] = []
    fail: ClassVar[bool] = False

    def __init__(self, session: Any, method: Any, organisation_id: int | None) -> None:
        self.method = method
        self.organisation_id = organisation_id
        self.pending: EidPending | None = None
        self._polls = 0

    async def start(self, ssn: str) -> EidPending:
        FakeEidLogin.started_with.append(ssn)
        self.pending = EidPending(
            reference="ref",
            request_token="token",
            qr_context="qr" if self.method == "bankid" else None,
            autostart_token=(
                "11111111-2222-3333-4444-555555555555"
                if self.method == "bankid"
                else None
            ),
        )
        return self.pending

    async def qr_code(self) -> bytes | None:
        return b"\x89PNG-test" if self.method == "bankid" else None

    async def poll(self) -> EidStatus:
        if FakeEidLogin.fail:
            raise EidError("Avbruten.")
        self._polls += 1
        return EidStatus(done=self._polls >= 1, message=None)

    def session_cookie(self) -> str | None:
        return "test-eid-cookie"


async def _start(hass: HomeAssistant, method: str) -> dict[str, Any]:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {DATA_ORGANISATION_ID: "211"}
    )
    assert result["step_id"] == "method"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_AUTH_METHOD: method}
    )
    assert result["step_id"] == "eid"
    return result


async def test_freja_login_creates_a_cookie_entry(
    hass: HomeAssistant, fake_client: Any
) -> None:
    FakeEidLogin.started_with = []
    FakeEidLogin.fail = False
    with (
        patch(EID_LOGIN, FakeEidLogin),
        patch(CHILDREN_FOR_COOKIE, return_value=CHILDREN),
    ):
        result = await _start(hass, AUTH_FREJA)
        # A wrong personal identity number is caught before anything is sent
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"ssn": "19121212-1213"}
        )
        assert result["errors"] == {"ssn": "invalid_ssn"}
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"ssn": "191212121212"}
        )
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        assert result["progress_action"] == AUTH_FREJA
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
        assert result["step_id"] == "settings"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], result["data_schema"]({})
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert FakeEidLogin.started_with == ["19121212-1212"]
    assert result["data"][CONF_AUTH_METHOD] == AUTH_FREJA
    assert result["data"][DATA_COOKIE] == "test-eid-cookie"
    assert result["data"][DATA_ORGANISATION_ID] == 211
    # The personal identity number is never stored
    assert "ssn" not in result["data"]
    entry = result["result"]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def test_bankid_shows_the_qr_page_and_the_autostart_link(
    hass: HomeAssistant, fake_client: Any
) -> None:
    FakeEidLogin.fail = False
    with (
        patch(EID_LOGIN, FakeEidLogin),
        patch(CHILDREN_FOR_COOKIE, return_value=CHILDREN),
    ):
        result = await _start(hass, AUTH_BANKID)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"ssn": "19121212-1212"}
        )
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        placeholders = result["description_placeholders"]
        assert placeholders["qr_url"].startswith("/api/vklass/bankid/")
        assert placeholders["autostart_url"].startswith("bankid:///?autostarttoken=")
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
        assert result["step_id"] == "settings"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], result["data_schema"]({})
        )
        await hass.async_block_till_done()
    assert result["data"][CONF_AUTH_METHOD] == AUTH_BANKID
    assert await hass.config_entries.async_unload(result["result"].entry_id)
    await hass.async_block_till_done()


async def test_cancelled_eid_login_can_be_tried_again(hass: HomeAssistant) -> None:
    FakeEidLogin.fail = True
    with patch(EID_LOGIN, FakeEidLogin):
        result = await _start(hass, AUTH_FREJA)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"ssn": "19121212-1212"}
        )
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
        assert result["step_id"] == "eid_failed"
        assert result["errors"] == {"base": "eid_failed"}
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["step_id"] == "eid"
    FakeEidLogin.fail = False


async def test_organisation_methods_limit_the_choice(hass: HomeAssistant) -> None:
    """An organisation with only its own login offers just the cookie."""
    from custom_components.vklass.eid import LoginMethod

    with patch(
        "custom_components.vklass.config_flow.eid.fetch_login_methods",
        return_value={LoginMethod.SAML},
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {DATA_ORGANISATION_ID: "190"}
        )
    schema = result["data_schema"].schema
    selector = schema[next(iter(schema))]
    assert selector.config["options"] == ["cookie"]
