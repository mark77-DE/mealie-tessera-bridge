"""Home Assistant switch for the Tessera cooking mode."""

from __future__ import annotations

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .const import DOMAIN


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the cooking-mode switch."""
    async_add_entities([MealieCookingModeSwitch(entry)])


class MealieCookingModeSwitch(SwitchEntity, RestoreEntity):
    """A persistent Home Assistant switch that automations can control."""

    _attr_has_entity_name = True
    _attr_name = "Kochmodus"
    _attr_icon = "mdi:chef-hat"
    _attr_should_poll = False
    _attr_is_on = False

    def __init__(self, entry: ConfigEntry) -> None:
        """Initialize the entity."""
        self._attr_unique_id = f"{entry.entry_id}_kochmodus"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Mealie Tessera Bridge",
            manufacturer="mark77-DE",
        )

    async def async_added_to_hass(self) -> None:
        """Restore the last state after a Home Assistant restart."""
        await super().async_added_to_hass()
        if (last_state := await self.async_get_last_state()) is not None:
            self._attr_is_on = last_state.state == STATE_ON

    async def async_turn_on(self, **kwargs: object) -> None:
        """Enable cooking mode."""
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: object) -> None:
        """Disable cooking mode."""
        self._attr_is_on = False
        self.async_write_ha_state()
