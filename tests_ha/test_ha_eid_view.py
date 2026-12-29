"""The BankID QR image stream and the e-ID session, with Home Assistant's web server."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator
from yarl import URL

from custom_components.vklass_guardian import eid
from custom_components.vklass_guardian.eid_view import (
    frame,
    qr_image_path,
    register_qr,
    set_qr,
    unregister_qr,
)


async def test_qr_stream_sends_each_code_and_ends_with_the_login(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    """No Home Assistant login needed (another screen can show it); ends when the login does."""
    assert await async_setup_component(hass, "http", {})
    token = register_qr(hass)
    set_qr(hass, token, b"PNG-1")
    client = await hass_client_no_auth()
    with patch("custom_components.vklass_guardian.eid_view.FRAME_CHECK", 0.01):
        resp = await client.get(qr_image_path(token))
        assert resp.status == 200
        assert resp.headers["Content-Type"].startswith("multipart/x-mixed-replace")
        assert resp.headers["Cache-Control"] == "no-store"
        await asyncio.sleep(0.05)
        set_qr(hass, token, b"PNG-2")
        await asyncio.sleep(0.05)
        unregister_qr(hass, token)
        body = await resp.read()
    assert frame(b"PNG-1") in body
    assert frame(b"PNG-2") in body
    # Each code once, not once per check
    assert body.count(b"PNG-1") == 1


async def test_qr_stream_of_an_unknown_or_ended_login_is_not_found(
    hass: HomeAssistant, hass_client_no_auth: ClientSessionGenerator
) -> None:
    assert await async_setup_component(hass, "http", {})
    token = register_qr(hass)
    unregister_qr(hass, token)
    client = await hass_client_no_auth()
    assert (await client.get(qr_image_path(token))).status == 404
    assert (await client.get(qr_image_path("made-up-token"))).status == 404


async def test_e_id_session_sends_cookie_values_unquoted(hass: HomeAssistant) -> None:
    """aiohttp quotes values like "a:b/c" by default; Vklass then answers HTTP 403."""
    session = eid.new_session()
    try:
        url = URL("https://auth.vklass.se/freja/status")
        session.cookie_jar.update_cookies({"bbn_client_id": "a:b/c"}, url)
        cookie = session.cookie_jar.filter_cookies(url)["bbn_client_id"]
        assert cookie.coded_value == "a:b/c"
    finally:
        await session.close()
