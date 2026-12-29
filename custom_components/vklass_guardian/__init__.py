"""The Vklass integration."""

from __future__ import annotations

import logging
from typing import Final

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.typing import ConfigType
from homeassistant.loader import async_get_integration

from .const import (
    ABSENCE_CATEGORY,
    DOMAIN,
    LEAVE_CATEGORY,
    OPTION_CALENDAR_CATEGORIES,
)
from .coordinator import VklassConfigEntry, VklassCoordinator
from .file_view import async_register_file_view
from .files import AttachmentCache, cache_directory
from .migrations import migrate_light_refresh
from .services import async_register_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.CALENDAR,
    Platform.BUTTON,
    Platform.EVENT,
    Platform.DEVICE_TRACKER,
]

CONFIG_VERSION: Final = 1

# Set up from the UI only
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


__all__ = ["VklassConfigEntry"]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services once, so they exist even before an entry is loaded."""
    async_register_services(hass)
    async_register_file_view(hass)
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: VklassConfigEntry) -> bool:
    """Migrate old config entries.

    1.2 and 1.3: absences and leave applications became calendar categories. Saved category
    choices get them, so they show for those who had chosen categories before they existed.
    1.4: the light refresh interval moved from a number entity to the options.
    """
    _LOGGER.debug(
        "Vklass config entry is at version %s.%s", entry.version, entry.minor_version
    )
    if entry.version == 1 and entry.minor_version < 3:
        added = [ABSENCE_CATEGORY, LEAVE_CATEGORY][entry.minor_version - 1 :]
        options = dict(entry.options)
        categories = options.get(OPTION_CALENDAR_CATEGORIES)
        if isinstance(categories, list):
            options[OPTION_CALENDAR_CATEGORIES] = [
                *categories,
                *(c for c in added if c not in categories),
            ]
        hass.config_entries.async_update_entry(entry, options=options, minor_version=3)
    if entry.version == 1 and entry.minor_version < 4:
        hass.config_entries.async_update_entry(
            entry,
            options=migrate_light_refresh(hass, entry),
            minor_version=4,
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: VklassConfigEntry) -> bool:
    integration = await async_get_integration(hass, DOMAIN)
    _LOGGER.debug("Vklass %s starting", integration.version)
    coordinator = VklassCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    coordinator.async_start(entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: VklassConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: VklassConfigEntry) -> None:
    """Delete the entry's downloaded attachments when the integration is removed."""
    await hass.async_add_executor_job(
        AttachmentCache(cache_directory(hass, entry.entry_id)).remove_all
    )


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: VklassConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow deleting a child's device in the UI once the child is no longer on the account.

    While the entry is not loaded the children are not known: only the account device is kept.
    """
    if entry.state is not ConfigEntryState.LOADED:
        return (DOMAIN, entry.entry_id) not in device.identifiers
    return not entry.runtime_data.is_current_device(device.identifiers)
