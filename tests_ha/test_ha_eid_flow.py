"""Logging in with BankID and Freja eID in the config flow, with a fake Vklass login."""

from __future__ import annotations

from collections.abc import Generator
from datetime import timedelta
from typing import Any, ClassVar
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.vklass_guardian.config_flow import same_account
from custom_components.vklass_guardian.const import (
    AUTH_BANKID,
    AUTH_COOKIE,
    AUTH_FREJA,
    CONF_AUTH_METHOD,
    DATA_COOKIE,
    DATA_ORGANISATION_ID,
    DOMAIN,
)
from custom_components.vklass_guardian.eid import (
    EidHttpError,
    EidPending,
    EidRefusedError,
    EidStatus,
)

from .test_ha_config_flow import CHILDREN, CHILDREN_FOR_COOKIE

EID_LOGIN = "custom_components.vklass_guardian.config_flow.eid.EidLogin"


@pytest.fixture(autouse=True)
def no_eid_waiting() -> Generator[None]:
    """The login page's waits, without waiting."""
    with (
        patch("custom_components.vklass_guardian.config_flow.EID_QR_INTERVAL", 0),
        patch(
            "custom_components.vklass_guardian.config_flow.EID_POLL_INTERVAL",
            {AUTH_BANKID: 0, AUTH_FREJA: 0},
        ),
    ):
        yield


class FakeEidLogin:
    """Confirms on the first status call. Remembers what it was given."""

    started_with: ClassVar[list[str]] = []
    fail: ClassVar[bool] = False
    # HTTP errors before the first answer, as Vklass gives when asked too early
    http_errors: ClassVar[int] = 0
    # Status calls that time out before the first answer
    timeouts: ClassVar[int] = 0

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
            # Vklass' own words, shown to the user
            raise EidRefusedError("Avbruten.")
        if FakeEidLogin.timeouts:
            FakeEidLogin.timeouts -= 1
            raise TimeoutError
        if FakeEidLogin.http_errors:
            FakeEidLogin.http_errors -= 1
            raise EidHttpError("status returned HTTP 403")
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
    # A few HTTP errors are retried, as on the login page
    FakeEidLogin.http_errors = 3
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
        assert placeholders["qr_url"].startswith("/api/vklass_guardian/bankid/")
        # The https link: Home Assistant's markdown keeps it as a link (bankid:/// does not work there)
        assert placeholders["autostart_url"].startswith(
            "https://app.bankid.com/?autostarttoken="
        )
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
        assert result["description_placeholders"]["message"] == "Avbruten."
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        assert result["step_id"] == "eid"
    FakeEidLogin.fail = False


async def test_organisation_methods_limit_the_choice(hass: HomeAssistant) -> None:
    """An organisation with only its own login offers just the cookie."""
    from custom_components.vklass_guardian.eid import LoginMethod

    with patch(
        "custom_components.vklass_guardian.config_flow.eid.fetch_login_methods",
        return_value={LoginMethod.SAML},
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {DATA_ORGANISATION_ID: "211"}
        )
    schema = result["data_schema"].schema
    selector = schema[next(iter(schema))]
    assert selector.config["options"] == ["cookie"]


async def _submit_and_wait(
    hass: HomeAssistant, result: dict[str, Any]
) -> dict[str, Any]:
    """Send the personal identity number and let the (fake) login run to its end."""
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"ssn": "19121212-1212"}
    )
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    await hass.async_block_till_done()
    return await hass.config_entries.flow.async_configure(result["flow_id"])


async def test_eid_login_times_out(hass: HomeAssistant) -> None:
    """No confirmation in time: the user is told and can try again."""
    FakeEidLogin.fail = False
    FakeEidLogin.http_errors = 0
    with (
        patch(EID_LOGIN, FakeEidLogin),
        patch(
            "custom_components.vklass_guardian.config_flow.EID_TIMEOUT", timedelta(0)
        ),
    ):
        result = await _start(hass, AUTH_FREJA)
        result = await _submit_and_wait(hass, result)
    assert result["step_id"] == "eid_failed"
    assert result["errors"] == {"base": "eid_timeout"}


async def test_eid_login_gives_up_after_ten_http_errors(hass: HomeAssistant) -> None:
    FakeEidLogin.fail = False
    FakeEidLogin.http_errors = 10
    with patch(EID_LOGIN, FakeEidLogin):
        result = await _start(hass, AUTH_FREJA)
        result = await _submit_and_wait(hass, result)
    assert result["step_id"] == "eid_failed"
    assert result["errors"] == {"base": "eid_failed"}
    FakeEidLogin.http_errors = 0


async def test_reauth_with_freja_renews_the_cookie(
    hass: HomeAssistant, fake_client: Any
) -> None:
    """An expired e-ID session is renewed with the same e-ID, in the same entry."""
    FakeEidLogin.fail = False
    FakeEidLogin.http_errors = 0
    FakeEidLogin.started_with = []
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="cookie-900001",
        data={
            CONF_AUTH_METHOD: AUTH_FREJA,
            DATA_COOKIE: "OLD-COOKIE",
            DATA_ORGANISATION_ID: 211,
        },
    )
    entry.add_to_hass(hass)
    with (
        patch(EID_LOGIN, FakeEidLogin),
        patch(CHILDREN_FOR_COOKIE, return_value=CHILDREN),
    ):
        result = await entry.start_reauth_flow(hass)
        # Straight to the personal identity number: the method is known
        assert result["step_id"] == "eid"
        result = await _submit_and_wait(hass, result)
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[DATA_COOKIE] == "test-eid-cookie"
    assert entry.data[CONF_AUTH_METHOD] == AUTH_FREJA
    assert "ssn" not in entry.data
    assert FakeEidLogin.started_with == ["19121212-1212"]
    if entry.state is config_entries.ConfigEntryState.LOADED:
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_a_slow_status_answer_is_retried(hass: HomeAssistant) -> None:
    """One status call that times out must not end the login as "too late"."""
    FakeEidLogin.fail = False
    FakeEidLogin.http_errors = 0
    FakeEidLogin.timeouts = 2
    with (
        patch(EID_LOGIN, FakeEidLogin),
        patch(CHILDREN_FOR_COOKIE, return_value=CHILDREN),
    ):
        result = await _start(hass, AUTH_FREJA)
        result = await _submit_and_wait(hass, result)
    assert result["step_id"] == "settings"
    assert FakeEidLogin.timeouts == 0


async def test_reauth_with_another_account_is_refused(
    hass: HomeAssistant, fake_client: Any
) -> None:
    """Another guardian's e-ID must not replace the session of this entry."""
    FakeEidLogin.fail = False
    FakeEidLogin.http_errors = 0
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="cookie-111111",
        data={CONF_AUTH_METHOD: AUTH_FREJA, DATA_COOKIE: "OLD-COOKIE"},
    )
    entry.add_to_hass(hass)
    with (
        patch(EID_LOGIN, FakeEidLogin),
        patch(CHILDREN_FOR_COOKIE, return_value=CHILDREN),
    ):
        result = await entry.start_reauth_flow(hass)
        result = await _submit_and_wait(hass, result)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert entry.data[DATA_COOKIE] == "OLD-COOKIE"


async def test_cookie_reauth_with_another_account_is_refused(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="cookie-111111",
        data={CONF_AUTH_METHOD: AUTH_COOKIE, DATA_COOKIE: "OLD-COOKIE"},
    )
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    with patch(CHILDREN_FOR_COOKIE, return_value=CHILDREN):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {DATA_COOKIE: "SOMEONE-ELSES"}
        )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert entry.data[DATA_COOKIE] == "OLD-COOKIE"


def test_same_account_needs_one_child_in_common() -> None:
    children = {"1": {"id": 900001}, "2": {"id": 900003}}
    assert same_account("cookie-900001-900002", children)  # a child added or gone
    assert not same_account("cookie-111111", children)
    assert same_account("test-user", children)  # password entries are not checked here
    assert same_account(None, children)


async def test_without_an_organisation_every_method_is_offered(
    hass: HomeAssistant,
) -> None:
    """An organisation that is not listed still gets BankID and Freja eID."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {DATA_ORGANISATION_ID: "other"}
    )
    assert result["step_id"] == "method"
    schema = result["data_schema"].schema
    selector = schema[next(iter(schema))]
    assert selector.config["options"] == ["password", "bankid", "freja", "cookie"]


async def test_organisation_list_unreadable_offers_every_method(
    hass: HomeAssistant,
) -> None:
    with patch(
        "custom_components.vklass_guardian.config_flow.eid.fetch_organisations",
        side_effect=TimeoutError,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
    assert result["step_id"] == "method"
    schema = result["data_schema"].schema
    selector = schema[next(iter(schema))]
    assert selector.config["options"] == ["password", "bankid", "freja", "cookie"]
