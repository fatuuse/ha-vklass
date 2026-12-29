"""The BankID QR code during the config flow, as an image that updates itself.

The QR code changes every second, and a config flow form cannot update a picture. The flow
shows this image instead: a multipart/x-mixed-replace stream (as Home Assistant's MJPEG
cameras) that sends each new code as a frame. It is an image, not a page, so the frontend
cannot take over the address. The address holds a random token that lives only while the
login waits, so the image needs no login of its own.
"""

from __future__ import annotations

import asyncio
import secrets
from typing import Final

from aiohttp import web
from homeassistant.core import HomeAssistant
from homeassistant.helpers.http import HomeAssistantView

from .const import DOMAIN

DATA_QR: Final = f"{DOMAIN}_bankid_qr"
URL_IMAGE: Final = "/api/vklass_guardian/bankid/{token}/qr"
BOUNDARY: Final = "vklassqr"
# How often the stream looks for a new code; Vklass gives one every second
FRAME_CHECK: Final = 0.25


def _codes(hass: HomeAssistant) -> dict[str, bytes | None]:
    codes: dict[str, bytes | None] = hass.data.setdefault(DATA_QR, {})
    return codes


def register_qr(hass: HomeAssistant) -> str:
    """A new token for one login. Registers the view the first time."""
    # Without the http integration there is no image: the autostart link still works
    if not hass.data.get(f"{DATA_QR}_views") and getattr(hass, "http", None):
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
    """The login is over: its image stream ends."""
    if token is not None:
        _codes(hass).pop(token, None)


def qr_image_path(token: str) -> str:
    """The address of the QR image, relative to Home Assistant."""
    return URL_IMAGE.format(token=token)


def frame(image: bytes) -> bytes:
    """One part of the multipart stream."""
    head = (
        f"--{BOUNDARY}\r\nContent-Type: image/png\r\n"
        f"Content-Length: {len(image)}\r\n\r\n"
    )
    return head.encode() + image + b"\r\n"


class BankIdQrImageView(HomeAssistantView):
    """The QR code, a new frame each time Vklass gives a new code."""

    url = URL_IMAGE
    name = "api:vklass_guardian:bankid_qr"
    requires_auth = False

    async def get(self, request: web.Request, token: str) -> web.StreamResponse:
        codes = _codes(request.app["hass"])
        if token not in codes:
            raise web.HTTPNotFound
        response = web.StreamResponse(
            headers={
                "Content-Type": f"multipart/x-mixed-replace; boundary={BOUNDARY}",
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
            }
        )
        await response.prepare(request)
        sent: bytes | None = None
        try:
            while token in codes:
                image = codes.get(token)
                if image is not None and image is not sent:
                    await response.write(frame(image))
                    sent = image
                await asyncio.sleep(FRAME_CHECK)
        except ConnectionResetError:
            # The dialog was closed or moved on: the browser stopped reading
            pass
        return response
