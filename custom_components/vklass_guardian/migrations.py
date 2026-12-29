"""Config entry migrations that need Home Assistant's registries."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.restore_state import async_get as async_get_restore_state

from .const import (
    DOMAIN,
    LEGACY_LIGHT_REFRESH_KEY,
    LIGHT_REFRESH_RANGE,
    OPTION_LIGHT_REFRESH,
)
from .settings import bounded_option

_LOGGER = logging.getLogger(__name__)


def migrate_light_refresh(hass: HomeAssistant, entry: ConfigEntry) -> dict[str, Any]:
    """The options with the old number entity's interval, and that entity removed.

    The entity was disabled by default: most have no value and get the default.
    """
    options = dict(entry.options)
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        "number", DOMAIN, f"{entry.entry_id}_{LEGACY_LIGHT_REFRESH_KEY}"
    )
    if entity_id is None:
        return options
    if OPTION_LIGHT_REFRESH not in options:
        value = _last_native_value(hass, entity_id)
        if value is not None:
            options[OPTION_LIGHT_REFRESH] = bounded_option(
                {OPTION_LIGHT_REFRESH: value}, OPTION_LIGHT_REFRESH, LIGHT_REFRESH_RANGE
            )
            _LOGGER.debug("Light refresh interval moved to the options")
    registry.async_remove(entity_id)
    return options


def _last_native_value(hass: HomeAssistant, entity_id: str) -> object:
    """The number entity's last value from the restore cache, or None.

    Never fails: without the value the default interval is used, and the migration goes on.
    """
    try:
        for stored in async_get_restore_state(hass).async_get_stored_states():
            if stored.state.entity_id == entity_id and stored.extra_data is not None:
                return stored.extra_data.as_dict().get("native_value")
    except (AttributeError, KeyError, TypeError, ValueError) as err:
        _LOGGER.debug("Light refresh interval: no stored value (%s)", err)
    return None
