from __future__ import annotations

import logging

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .__init__ import D3netCoordinator
from .d3net.gateway import D3netUnit
from .entity import D3netEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Initialize all the Climate Entities."""
    coordinator: D3netCoordinator = entry.runtime_data
    entities = []
    for unit in coordinator.gateway.units:
        entities.append(D3netNumberSetpoint(coordinator, unit))
    async_add_entities(entities)


class D3netNumberSetpoint(D3netEntity, NumberEntity):
    """Binary Sensor object for filter cleaning alter."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_device_class = NumberDeviceClass.TEMPERATURE
        self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
        self._attr_mode = NumberMode.BOX
        self._attr_icon = "mdi:thermometer-check"
        self._attr_name = self._unit_name + " Setpoint"
        self._attr_unique_id = self._attr_name
        self._attr_native_step = 0.1

    @property
    def native_min_value(self) -> float:
        """Lowest setpoint for the unit's current mode."""
        return self._unit.setpoint_limits[0]

    @property
    def native_max_value(self) -> float:
        """Highest setpoint for the unit's current mode."""
        return self._unit.setpoint_limits[1]

    @property
    def native_value(self) -> float:
        """Setpoint temperature in the room."""
        return self._unit.status.temp_setpoint

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""
        async with self._async_write() as unit:
            unit.status.temp_setpoint = value
