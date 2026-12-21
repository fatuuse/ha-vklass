"""Service registration for the Vklass integration.

Kept out of __init__.py so async_setup_entry stays thin.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import Final

import voluptuous as vol
from homeassistant.components.http.auth import async_sign_path
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .files import FileNotKnownError, file_view_path

_LOGGER = logging.getLogger(__name__)

SERVICE_SET_CARE_DAY = "set_care_day"
SET_CARE_DAY_SCHEMA = vol.Schema(
    {
        vol.Required("student_id"): cv.positive_int,
        vol.Required("school_id"): cv.positive_int,
        vol.Required("date"): cv.date,
        vol.Required("start"): cv.string,
        vol.Required("end"): cv.string,
        vol.Optional("on_leave", default=False): cv.boolean,
        vol.Optional("message", default=""): cv.string,
    }
)


async def _handle_set_care_day(hass: HomeAssistant, call: ServiceCall) -> None:
    # Only administrators may change school data. Calls without a user (automations, scripts)
    # are system calls and are allowed.
    if call.context.user_id is not None:
        user = await hass.auth.async_get_user(call.context.user_id)
        if user is None or not user.is_admin:
            raise Unauthorized(context=call.context)

    student_id = call.data["student_id"]
    for loaded in hass.config_entries.async_entries(DOMAIN):
        if loaded.state is not ConfigEntryState.LOADED:
            continue
        coordinator = loaded.runtime_data
        children = coordinator.data.children
        if any(child.id == student_id for child in children.values()):
            break
    else:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="student_not_found"
        )

    await coordinator.async_set_care_day(
        student_id,
        call.data["school_id"],
        call.data["date"],
        call.data["start"],
        call.data["end"],
        call.data["on_leave"],
        call.data["message"],
    )


SERVICE_GET_ATTACHMENT_URL: Final = "get_attachment_url"
_MEDIA_ID_RE: Final = re.compile(rf"^media-source://{DOMAIN}/([^/]+)/([^/]+)$")
GET_ATTACHMENT_URL_SCHEMA: Final = vol.Schema(
    {
        vol.Required("media_content_id"): cv.string,
        # Minutes the link works. A restart of Home Assistant ends all signed links.
        vol.Optional("expires", default=60): vol.All(
            vol.Coerce(int), vol.Range(min=1, max=7 * 24 * 60)
        ),
    }
)


async def _handle_get_attachment_url(
    hass: HomeAssistant, call: ServiceCall
) -> ServiceResponse:
    """A signed, time-limited link to an attachment, for example for a notification.

    The link is made on request and never stored in states or attributes, so it does not end up
    in the history.
    """
    match = _MEDIA_ID_RE.match(call.data["media_content_id"])
    if match is None:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="attachment_not_found"
        )
    entry_id, key = match.groups()
    entry = hass.config_entries.async_get_entry(entry_id)
    if (
        entry is None
        or entry.domain != DOMAIN
        or entry.state is not ConfigEntryState.LOADED
    ):
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="attachment_not_found"
        )
    try:
        # Only checks that the file is known: it is downloaded when the link is opened
        await entry.runtime_data.attachments.async_ref(key)
    except FileNotKnownError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="attachment_not_found"
        ) from err
    expires = timedelta(minutes=call.data["expires"])
    path = async_sign_path(hass, file_view_path(entry_id, key), expires)
    try:
        url = get_url(hass) + path
    except NoURLAvailableError:
        url = path
    return {"url": url, "path": path, "expires": (dt_util.now() + expires).isoformat()}


def async_register_services(hass: HomeAssistant) -> None:
    """Register the integration's services, once per Home Assistant instance."""
    if hass.services.has_service(DOMAIN, SERVICE_SET_CARE_DAY):
        return

    async def _attachment_url_handler(call: ServiceCall) -> ServiceResponse:
        return await _handle_get_attachment_url(hass, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_ATTACHMENT_URL,
        _attachment_url_handler,
        schema=GET_ATTACHMENT_URL_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )

    async def _service_handler(call: ServiceCall) -> None:
        await _handle_set_care_day(hass, call)

    hass.services.async_register(
        DOMAIN, SERVICE_SET_CARE_DAY, _service_handler, schema=SET_CARE_DAY_SCHEMA
    )
