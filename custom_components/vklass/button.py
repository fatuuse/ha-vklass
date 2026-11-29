"""Button platform: report an absence for today, one button per child.

The button is disabled by default in the entity registry. Enable it deliberately,
because pressing it reports an absence to the school.
"""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import VklassConfigEntry
from .api import VklassAuthError, VklassConnectionError
from .const import DOMAIN
from .coordinator import VklassCoordinator
from .entity import VklassChildEntity, async_track_child_removal


class VklassReportAbsenceButton(VklassChildEntity, ButtonEntity):
    _attr_icon = "mdi:account-off-outline"
    _attr_translation_key = "report_absence"
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, coordinator: VklassCoordinator, entry: VklassConfigEntry, child_key: str
    ) -> None:
        super().__init__(coordinator, entry, child_key, "report_absence")
        self._attr_translation_placeholders = {"namn": self.child.get("name", "")}

    async def async_press(self) -> None:
        try:
            result = await self.coordinator.async_report_absence_today(self.child["id"])
        except VklassAuthError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="login_rejected"
            ) from err
        except VklassConnectionError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="absence_report_failed",
                translation_placeholders={"error": str(err)},
            ) from err

        if result == "already_absent":
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="absence_already_reported"
            )
        await self.coordinator.async_request_refresh()


class VklassUpdateButton(VklassChildEntity, ButtonEntity):
    """Refreshes all Vklass data now. One per child, so it can be used from any child's device."""

    _attr_icon = "mdi:refresh"
    _attr_translation_key = "update"

    def __init__(
        self, coordinator: VklassCoordinator, entry: VklassConfigEntry, child_key: str
    ) -> None:
        super().__init__(coordinator, entry, child_key, "update")

    async def async_press(self) -> None:
        await self.coordinator.async_request_refresh()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VklassConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities_by_child: dict[str, list] = {
        key: [
            VklassReportAbsenceButton(coordinator, entry, key),
            VklassUpdateButton(coordinator, entry, key),
        ]
        for key, child in coordinator.data["children"].items()
        if child["id"] is not None
    }
    async_add_entities(e for elist in entities_by_child.values() for e in elist)
    async_track_child_removal(coordinator, entry, entities_by_child)
