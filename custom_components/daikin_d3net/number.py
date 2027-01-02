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
        if not unit.is_ventilation:
            entities.append(D3netNumberSetpoint(coordinator, unit))
        entities.extend(
            D3netNumberWaterSetpoint(coordinator, unit, name)
            for name in ("heating_water", "cooling_water")
            if unit.supports(f"{name}_setpoint")
        )
        if unit.supports("storage_setpoint"):
            entities.append(D3netNumberStorageSetpoint(coordinator, unit))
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


class D3netNumberWaterSetpoint(D3netEntity, NumberEntity):
    """Number object for a leaving water setpoint, for heating or cooling."""

    def __init__(
        self, coordinator: D3netCoordinator, unit: D3netUnit, name: str
    ) -> None:
        """Initialize custom properties for heating_water or cooling_water."""
        super().__init__(coordinator, unit)
        self._property = f"{name}_setpoint"
        self._attr_device_class = NumberDeviceClass.TEMPERATURE
        self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
        self._attr_mode = NumberMode.BOX
        self._attr_icon = "mdi:thermometer-water"
        self._attr_name = f"{self._unit_name} {name.replace('_', ' ').title()} Setpoint"
        self._attr_unique_id = self._attr_name
        self._attr_native_step = 0.1
        self._attr_native_min_value, self._attr_native_max_value = getattr(
            unit.extras.capabilities, f"{name}_limits"
        )

    @property
    def native_value(self) -> float:
        """Setpoint of the water leaving the unit."""
        return getattr(self._unit.extras.status, self._property)

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""
        await self._async_set_extra(self._property, value)


class D3netNumberStorageSetpoint(D3netEntity, NumberEntity):
    """Number object for the stored hot water setpoint."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this setpoint."""
        super().__init__(coordinator, unit)
        self._attr_device_class = NumberDeviceClass.TEMPERATURE
        self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
        self._attr_mode = NumberMode.BOX
        self._attr_icon = "mdi:water-thermometer"
        self._attr_name = self._unit_name + " Hot Water Setpoint"
        self._attr_unique_id = self._attr_name
        self._attr_native_step = 1
        # The adapter doesn't report the unit's limits, but keeps to them itself
        self._attr_native_min_value = 30
        self._attr_native_max_value = 80

    @property
    def native_value(self) -> int:
        """Setpoint of the stored hot water."""
        return self._unit.extras.status.storage_setpoint

    async def async_set_native_value(self, value: float) -> None:
        """Update the current value."""
        await self._async_set_extra("storage_setpoint", value)
