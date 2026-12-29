"""Device tracker per child: at school while checked in, for a person's device trackers.

A person only takes a location other than home or away from a GPS tracker, so the tracker reports
itself as GPS. With a school zone chosen in the settings it is placed at that zone's centre, so
the person shows the zone and a map. Without one it reports a location name. While the child is
not checked in its state is unknown, which a person leaves out: the child's other trackers decide.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.device_tracker.config_entry import TrackerEntity
from homeassistant.components.device_tracker.const import SourceType
from homeassistant.components.zone import ENTITY_ID_HOME
from homeassistant.const import ATTR_LATITUDE, ATTR_LONGITUDE, STATE_HOME
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event

from . import VklassConfigEntry
from .const import OPTION_SCHOOL_ZONES
from .coordinator import VklassCoordinator
from .entity import VklassChildEntity, async_add_child_entities
from .models import ChildData

# Entities only read coordinator data
PARALLEL_UPDATES = 0

_LOGGER = logging.getLogger(__name__)


class VklassSchoolTracker(VklassChildEntity, TrackerEntity):
    """At school while the welcome page shows the child as checked in today."""

    _attr_translation_key = "school_presence"
    _attr_source_type = SourceType.GPS

    def __init__(
        self, coordinator: VklassCoordinator, entry: VklassConfigEntry, child_key: str
    ) -> None:
        super().__init__(coordinator, entry, child_key, "school_presence")
        zones: dict[str, str] = entry.options.get(OPTION_SCHOOL_ZONES, {})
        self._zone = zones.get(str(self.child.id))
        # Without a zone the state is a location name, which is not translated
        language = coordinator.hass.config.language or ""
        self._location = "Skolan" if language.startswith("sv") else "School"
        self._update_location()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._zone is not None:
            # A zone moved or made after the start places the child right
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [self._zone], self._async_zone_changed
                )
            )
        self._update_location()

    @callback
    def _async_zone_changed(self, event: Event[EventStateChangedData]) -> None:
        self._update_location()
        self.async_write_ha_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        self._update_location()
        super()._handle_coordinator_update()

    @callback
    def _update_location(self) -> None:
        """Where the child is, set here so the properties only return data."""
        self._attr_latitude = self._attr_longitude = None
        self._attr_location_name = None
        # Old data (Vklass unreachable) must not keep a picked-up child at school
        if not self.child.at_school or self.coordinator.data.failing_since is not None:
            return
        zone = self.hass.states.get(self._zone) if self._zone and self.hass else None
        _LOGGER.debug(
            "School tracker: zone %s, found %s, attributes %s, zone states %s",
            self._zone,
            zone is not None,
            sorted(zone.attributes) if zone is not None else None,
            sorted(self.hass.states.async_entity_ids("zone")) if self.hass else None,
        )
        if (
            zone is not None
            and ATTR_LATITUDE in zone.attributes
            and ATTR_LONGITUDE in zone.attributes
        ):
            # The zone's centre, for the map. The state is the zone's name, given as the
            # location name: found from the coordinates instead, a passive zone or a smaller
            # zone around the centre (a home next door) would win.
            self._attr_latitude = zone.attributes[ATTR_LATITUDE]
            self._attr_longitude = zone.attributes[ATTR_LONGITUDE]
            self._attr_location_name = (
                STATE_HOME if zone.entity_id == ENTITY_ID_HOME else zone.name
            )
        else:
            self._attr_location_name = self._location

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"attendance": self.child.check, "time": self.child.attendance_time}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VklassConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data

    def build(key: str, child: ChildData) -> list[VklassChildEntity]:
        if child.id is None:
            return []
        return [VklassSchoolTracker(coordinator, entry, key)]

    async_add_child_entities(coordinator, entry, async_add_entities, build)
