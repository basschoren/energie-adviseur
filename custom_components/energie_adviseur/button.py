"""Knop om een droogbeurt die klaarlag af te melden."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .appliance import ApplianceManager
from .entity import EAEntity


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    manager = entry.runtime_data
    if isinstance(manager, ApplianceManager) and manager.is_washer:
        async_add_entities([DryDoneButton(manager, "dry_done")])


class DryDoneButton(EAEntity, ButtonEntity):
    """Voor als de droger een droogbeurt niet (apart) heeft gezien: die verdwijnt dan uit de wasplanning."""

    _attr_icon = "mdi:tumble-dryer-off"

    async def async_press(self) -> None:
        self.manager.mark_dry_done()
