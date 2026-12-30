from __future__ import annotations

import logging

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .__init__ import D3netCoordinator
from .d3net.gateway import D3netUnit
from .entity import D3netEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Initialize all the Button Entities."""
    coordinator: D3netCoordinator = entry.runtime_data
    entities = []
    for unit in coordinator.gateway.units:
        entities.append(D3netButtonFilter(coordinator, unit))
    async_add_entities(entities)


class D3netButtonFilter(D3netEntity, ButtonEntity):
    """Button object for filter cleaning reset."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_device_class = ButtonDeviceClass.UPDATE
        self._attr_name = self._attr_device_info["name"] + " Filter Reset"
        self._attr_unique_id = self._attr_name
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def icon(self) -> str:
        """Icon for filter reset."""
        return "mdi:vacuum"

    async def async_press(self) -> None:
        """Handle the button press."""
        async with self._async_write() as unit:
            unit.filter_reset()
