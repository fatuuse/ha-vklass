"""Service registration for the Vklass integration.

Kept out of __init__.py so async_setup_entry stays thin.
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final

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

from .api import VklassAuthError, VklassConnectionError
from .const import DOMAIN
from .files import FileNotKnownError, file_view_path

if TYPE_CHECKING:
    from .coordinator import VklassConfigEntry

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


SERVICE_GET_ARTICLE: Final = "get_article"
SERVICE_GET_ASSIGNMENT: Final = "get_assignment"
_LOOKUP_ID: Final = "id"
_LOOKUP_ENTRY: Final = "config_entry_id"
GET_ITEM_SCHEMA: Final = vol.Schema(
    {
        vol.Required(_LOOKUP_ID): cv.positive_int,
        vol.Optional(_LOOKUP_ENTRY): cv.string,
    }
)


def _loaded_entries(
    hass: HomeAssistant, entry_id: str | None
) -> list[VklassConfigEntry]:
    """The loaded Vklass entries to look in: the given one, or all of them."""
    entries = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
        and (entry_id is None or entry.entry_id == entry_id)
    ]
    if not entries:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="entry_not_loaded"
        )
    return entries


async def _handle_get_article(
    hass: HomeAssistant, call: ServiceCall
) -> ServiceResponse:
    """A news article with its full text, for automations such as an AI summary.

    The text is only returned, never stored in a state or attribute. An article older than the
    news days is fetched from Vklass.
    """
    article_id: int = call.data[_LOOKUP_ID]
    failed: Exception | None = None
    for entry in _loaded_entries(hass, call.data.get(_LOOKUP_ENTRY)):
        try:
            article = await entry.runtime_data.async_get_article(article_id)
        except (VklassAuthError, VklassConnectionError) as err:
            # Another account may still have it: one expired session must not stop the rest
            failed = err
            continue
        if article is not None:
            # dict[str, Any]: the values are JSON, but their TypedDict types are narrower
            response: dict[str, Any] = {
                "id": article_id,
                "title": article.get("title"),
                "publish_date": article.get("publish_date"),
                "author": article.get("author"),
                "children": list(article.get("children") or []),
                "url": article.get("url"),
                "intro": article.get("intro") or "",
                # The full body. An article with only an intro has that as its text.
                "text": article.get("text") or article.get("intro") or "",
                "tags": article.get("tags"),
                "files": _files(article.get("files")),
            }
            return response
    if failed is not None:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="lookup_failed"
        ) from failed
    raise HomeAssistantError(
        translation_domain=DOMAIN, translation_key="article_not_found"
    )


async def _handle_get_assignment(
    hass: HomeAssistant, call: ServiceCall
) -> ServiceResponse:
    """An assignment with its full description and attachments.

    One outside the fetched calendar is read from its own page, which has no title, date or
    description: those are then None.
    """
    assignment_id: int = call.data[_LOOKUP_ID]
    failed: Exception | None = None
    for entry in _loaded_entries(hass, call.data.get(_LOOKUP_ENTRY)):
        try:
            assignment = await entry.runtime_data.async_get_assignment(assignment_id)
        except (VklassAuthError, VklassConnectionError) as err:
            failed = err
            continue
        if assignment is not None:
            assignment["files"] = _files(assignment.get("files"))
            return assignment
    if failed is not None:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="lookup_failed"
        ) from failed
    raise HomeAssistantError(
        translation_domain=DOMAIN, translation_key="assignment_not_found"
    )


def _files(files: object) -> list[dict[str, Any]]:
    """Attachments as media selector values, ready for AI Task. Never the Vklass link."""
    return [
        {
            "media_content_id": file["media_content_id"],
            "media_content_type": file.get("media_content_type", ""),
            "metadata": {"title": file.get("name")},
        }
        for file in (files if isinstance(files, list) else [])
        if isinstance(file, dict) and file.get("media_content_id")
    ]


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

    async def _article_handler(call: ServiceCall) -> ServiceResponse:
        return await _handle_get_article(hass, call)

    async def _assignment_handler(call: ServiceCall) -> ServiceResponse:
        return await _handle_get_assignment(hass, call)

    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_ARTICLE,
        _article_handler,
        schema=GET_ITEM_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_ASSIGNMENT,
        _assignment_handler,
        schema=GET_ITEM_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )

    async def _service_handler(call: ServiceCall) -> None:
        await _handle_set_care_day(hass, call)

    hass.services.async_register(
        DOMAIN, SERVICE_SET_CARE_DAY, _service_handler, schema=SET_CARE_DAY_SCHEMA
    )
