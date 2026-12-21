"""Event platform for Vklass: one event entity for the account and one per child.

The coordinator compares each update with the one before and sends the changes. The first
update after start-up only records the current state, so a restart sends no events.
"""

from __future__ import annotations

from homeassistant.components.event import EventEntity, EventEntityDescription
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import VklassConfigEntry
from .const import DOMAIN
from .coordinator import VklassCoordinator
from .entity import VklassChildEntity, async_add_child_entities
from .events import AccountEvent, ChildEvent, VklassEvent

# Entities only receive events from the coordinator
PARALLEL_UPDATES = 0

ACCOUNT_EVENTS = EventEntityDescription(
    key="events",
    translation_key="account_events",
    event_types=[e.value for e in AccountEvent],
)
CHILD_EVENTS = EventEntityDescription(
    key="events",
    translation_key="child_events",
    event_types=[e.value for e in ChildEvent],
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VklassConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([VklassAccountEvent(coordinator, entry)])
    async_add_child_entities(
        coordinator,
        entry,
        async_add_entities,
        lambda key, child: [VklassChildEvent(coordinator, entry, key)],
    )


class VklassAccountEvent(CoordinatorEntity[VklassCoordinator], EventEntity):
    """Events for the whole account, such as new news articles."""

    _attr_has_entity_name = True
    entity_description = ACCOUNT_EVENTS

    def __init__(
        self, coordinator: VklassCoordinator, entry: VklassConfigEntry
    ) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_events"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Vklass",
            manufacturer="Vklass",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self.coordinator.event_signal, self._async_handle_events
            )
        )

    @callback
    def _async_handle_events(self, events: list[VklassEvent]) -> None:
        mine = [e for e in events if e.child_key is None]
        for event in mine:
            self._trigger_event(event.type, event.data)
        if mine:
            self.async_write_ha_state()


class VklassChildEvent(VklassChildEntity, EventEntity):
    """Events for one child, such as attendance or a cancelled lesson."""

    entity_description = CHILD_EVENTS

    def __init__(
        self, coordinator: VklassCoordinator, entry: VklassConfigEntry, child_key: str
    ) -> None:
        super().__init__(coordinator, entry, child_key, CHILD_EVENTS.key)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, self.coordinator.event_signal, self._async_handle_events
            )
        )

    @callback
    def _async_handle_events(self, events: list[VklassEvent]) -> None:
        mine = [e for e in events if e.child_key == self._child_key]
        for event in mine:
            self._trigger_event(event.type, event.data)
        if mine:
            self.async_write_ha_state()
