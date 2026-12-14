"""Shared base for per-child Vklass entities.

Children are keyed internally by student id. The device and entity names come from the child's name.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import VklassCoordinator
from .models import ChildData
from .summaries import entity_enabled_by_default

_LOGGER = logging.getLogger(__name__)


class VklassChildEntity(CoordinatorEntity[VklassCoordinator]):
    """An entity belonging to one child's device."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: VklassCoordinator,
        entry: ConfigEntry,
        child_key: str,
        key: str,
    ) -> None:
        super().__init__(coordinator)
        self._child_key = child_key
        child = coordinator.data.children[child_key]
        # Shown while the child is missing from the data, until the entity is removed
        self._last_child = child

        self._attr_unique_id = f"{entry.entry_id}_{child_key}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{child_key}")},
            name=child.name,
            manufacturer="Vklass",
        )
        self._attr_entity_registry_enabled_default = entity_enabled_by_default(
            child, key
        )

    async def async_update(self) -> None:
        """Called by homeassistant.update_entity. Refreshes all Vklass data."""
        await self.coordinator.async_request_refresh()

    @property
    def child(self) -> ChildData:
        return self.coordinator.data.children.get(self._child_key, self._last_child)

    @property
    def available(self) -> bool:
        return super().available and self._child_key in self.coordinator.data.children


@callback
def async_add_child_entities(
    coordinator: VklassCoordinator,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    build: Callable[[str, ChildData], list[VklassChildEntity]],
) -> None:
    """Add per-child entities now, for children that appear later, and remove them when a child goes.

    Call once per platform. `build` returns the entities for one child (may be empty).
    Account-level entities are not handled here.
    """
    entities_by_child: dict[str, list[VklassChildEntity]] = {}

    @callback
    def _add_new() -> None:
        new: list[VklassChildEntity] = []
        for key, child in coordinator.data.children.items():
            if key not in entities_by_child:
                entities_by_child[key] = build(key, child)
                new.extend(entities_by_child[key])
        if new:
            async_add_entities(new)

    async def _remove_gone() -> None:
        current = coordinator.data.children
        for key in [k for k in entities_by_child if k not in current]:
            _LOGGER.debug(
                "Removing entities for a child that is no longer on the account"
            )
            for entity in entities_by_child.pop(key):
                await entity.async_remove()

    @callback
    def _on_update() -> None:
        if len(entities_by_child) != len(coordinator.data.children) or any(
            key not in entities_by_child for key in coordinator.data.children
        ):
            _add_new()
            coordinator.hass.async_create_task(_remove_gone())

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_on_update))
