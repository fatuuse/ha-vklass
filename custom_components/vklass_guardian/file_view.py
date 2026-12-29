"""HTTP view that serves attachments from the cache, behind Home Assistant's sign-in.

The media source returns this path as the file's URL. Home Assistant signs it when the media
browser or AI Task asks, and a signed link can be put in a notification.
"""

from __future__ import annotations

import logging
from typing import Final
from urllib.parse import quote

from aiohttp import web
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_COMPONENT_LOADED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.http import HomeAssistantView
from homeassistant.util.hass_dict import HassKey

from .api import VklassConnectionError
from .const import DOMAIN
from .files import FileNotKnownError

_LOGGER = logging.getLogger(__name__)

# Set once the view is registered. Views live as long as Home Assistant, not one config entry.
VIEW_REGISTERED: Final[HassKey[bool]] = HassKey(f"{DOMAIN}_file_view")


class VklassFileView(HomeAssistantView):
    """GET /api/vklass_guardian/file/<entry_id>/<key>"""

    url = f"/api/{DOMAIN}/file/{{entry_id}}/{{key}}"
    name = f"api:{DOMAIN}:file"
    requires_auth = True

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def get(
        self, request: web.Request, entry_id: str, key: str
    ) -> web.StreamResponse:
        entry = self._hass.config_entries.async_get_entry(entry_id)
        if (
            entry is None
            or entry.domain != DOMAIN
            or entry.state is not ConfigEntryState.LOADED
        ):
            _LOGGER.debug("File view: no loaded Vklass entry for the request")
            raise web.HTTPNotFound
        try:
            ref, path, mime = await entry.runtime_data.attachments.async_file(key)
        except FileNotKnownError as err:
            raise web.HTTPNotFound from err
        except VklassConnectionError as err:
            _LOGGER.debug("File view: could not get the attachment: %s", err)
            raise web.HTTPBadGateway from err
        return web.FileResponse(
            path,
            headers={
                "Content-Type": mime,
                "Content-Disposition": f"inline; filename*=UTF-8''{quote(ref.name)}",
                "Cache-Control": "private, max-age=3600",
            },
        )


@callback
def async_register_file_view(hass: HomeAssistant) -> None:
    """Register the view once HTTP is set up: at once if it is, else when it loads.

    http is an after-dependency, not a dependency: it is always there in a real installation,
    and the integration still sets up where it is not (some test setups).
    """
    if hass.data.get(VIEW_REGISTERED):
        return
    if "http" in hass.config.components and getattr(hass, "http", None) is not None:
        hass.http.register_view(VklassFileView(hass))
        hass.data[VIEW_REGISTERED] = True
        return

    @callback
    def _http_loaded(event: Event) -> None:
        if event.data.get("component") == "http":
            async_register_file_view(hass)

    hass.bus.async_listen(EVENT_COMPONENT_LOADED, _http_loaded)
