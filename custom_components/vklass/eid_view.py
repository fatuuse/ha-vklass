"""A page with the BankID QR code during the config flow.

The QR code changes every second, and a config flow form cannot update a picture. The flow
links to this page instead: it shows the latest code and reloads it every second. The address
holds a random token that lives only while the login waits, so the page needs no login of its
own (it may be opened on another screen than Home Assistant's).
"""

from __future__ import annotations

import secrets
from typing import Final

from aiohttp import web
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import HomeAssistantView

from .const import DOMAIN

DATA_QR: Final = f"{DOMAIN}_bankid_qr"
URL_PAGE: Final = "/api/vklass/bankid/{token}"
URL_IMAGE: Final = "/api/vklass/bankid/{token}/qr.png"

_PAGE: Final = """<!DOCTYPE html>
<html lang="sv"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BankID</title>
<style>body{font-family:sans-serif;text-align:center;margin:2em}img{width:260px;height:260px}</style>
</head><body>
<p>Öppna BankID-appen och skanna QR-koden.</p>
<img id="qr" alt="BankID QR" src="{image}">
<script>
setInterval(function () {
  document.getElementById("qr").src = "{image}?t=" + Date.now();
}, 1000);
</script>
</body></html>
"""


def _codes(hass: HomeAssistant) -> dict[str, bytes | None]:
    codes: dict[str, bytes | None] = hass.data.setdefault(DATA_QR, {})
    return codes


def register_qr(hass: HomeAssistant) -> str:
    """A new token for one login. Registers the views the first time."""
    # Without the http integration there is no page: the autostart link still works
    if not hass.data.get(f"{DATA_QR}_views") and getattr(hass, "http", None):
        hass.http.register_view(BankIdQrPageView())
        hass.http.register_view(BankIdQrImageView())
        hass.data[f"{DATA_QR}_views"] = True
    token = secrets.token_urlsafe(24)
    _codes(hass)[token] = None
    return token


def set_qr(hass: HomeAssistant, token: str, image: bytes | None) -> None:
    """The latest QR code for a login."""
    if token in _codes(hass):
        _codes(hass)[token] = image


def unregister_qr(hass: HomeAssistant, token: str | None) -> None:
    """The login is over: its page and image are gone."""
    if token is not None:
        _codes(hass).pop(token, None)


def qr_page_path(token: str) -> str:
    """The address of the QR page, relative to Home Assistant."""
    return URL_PAGE.format(token=token)


class BankIdQrPageView(HomeAssistantView):
    """The page that shows and reloads the QR code."""

    url = URL_PAGE
    name = "api:vklass:bankid_qr_page"
    requires_auth = False

    async def get(self, request: web.Request, token: str) -> web.Response:
        if token not in _codes(request.app["hass"]):
            raise web.HTTPNotFound
        # The token is URL-safe base64: nothing in it needs escaping in the page
        page = _PAGE.replace("{image}", URL_IMAGE.format(token=token))
        return web.Response(
            text=page,
            content_type="text/html",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )


class BankIdQrImageView(HomeAssistantView):
    """The latest QR code."""

    url = URL_IMAGE
    name = "api:vklass:bankid_qr_image"
    requires_auth = False

    async def get(self, request: web.Request, token: str) -> web.Response:
        codes = _codes(request.app["hass"])
        if token not in codes:
            raise web.HTTPNotFound
        image = codes[token]
        if image is None:
            return web.Response(status=204, headers={"Cache-Control": "no-store"})
        return web.Response(
            body=image,
            content_type="image/png",
            headers={"Cache-Control": "no-store"},
        )
