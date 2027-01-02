from __future__ import annotations

import logging

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .__init__ import D3netCoordinator
from .const import MODE_DAIKIN_HA, MODE_HA_TEXT, OPERATION_MODE_ICONS
from .d3net.const import D3netCoolHeatMaster
from .d3net.gateway import D3netUnit
from .entity import D3netEntity, D3netSystemEntity

_LOGGER = logging.getLogger(__name__)

# State of a ventilation unit that is on
VENTILATION = "Ventilation"


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Initialize all the Climate Entities."""
    coordinator: D3netCoordinator = entry.runtime_data
    entities: list[SensorEntity] = [D3netSensorUnitsCalling(coordinator)]
    for unit in coordinator.gateway.units:
        if not unit.is_ventilation:
            entities.append(D3netSensorTemperature(coordinator, unit))
            entities.append(D3netSensorCoolHeatMaster(coordinator, unit))
        entities.append(D3netSensorState(coordinator, unit))
        entities.append(D3netSensorErrorCode(coordinator, unit))
        entities.append(D3netSensorErrorDescription(coordinator, unit))
    async_add_entities(entities)


class D3netSensorTemperature(D3netEntity, SensorEntity):
    """Sensor object for temperature data."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_device_class = SensorDeviceClass.TEMPERATURE
        self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
        self._attr_name = self._unit_name + " Temperature"
        self._attr_unique_id = self._attr_name
        self._attr_suggested_display_precision = 1

    @property
    def native_value(self) -> float:
        """Current temperature in the room."""
        return self._unit.status.temp_current


class D3netSensorState(D3netEntity, SensorEntity):
    """Sensor object for operating state data."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_device_class = SensorDeviceClass.ENUM
        self._attr_options = (
            [VENTILATION] if unit.is_ventilation else list(MODE_HA_TEXT.values())
        )
        self._attr_options.append("Off")
        self._attr_name = self._unit_name + " State"
        self._attr_unique_id = self._attr_name

    @property
    def native_value(self) -> str:
        """Current operating mode."""
        if not self._unit.status.power:
            return "Off"
        if self._unit.is_ventilation:
            return VENTILATION
        return MODE_HA_TEXT[MODE_DAIKIN_HA[self._unit.status.operating_mode]]

    @property
    def icon(self) -> str:
        """Icon for operating mode."""
        if not self._unit.status.power:
            return "mdi:power-standby"
        return OPERATION_MODE_ICONS[self._unit.status.operating_mode]


class D3netSensorErrorCode(D3netEntity, SensorEntity):
    """Sensor object for the unit's error code."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_name = self._unit_name + " Error Code"
        self._attr_unique_id = self._attr_name
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_icon = "mdi:alert-circle-outline"

    @property
    def native_value(self) -> str | None:
        """The Daikin error code, "None" without one, or None if not read yet."""
        errors = self._unit.errors
        return None if errors is None else errors.error_code or "None"


class D3netSensorErrorDescription(D3netEntity, SensorEntity):
    """Sensor object for the meaning of the unit's error code.

    The state is the code in lower case, which Home Assistant shows as its
    meaning in the user's language, or as it is when the translations don't
    have it.
    """

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_translation_key = "error_description"
        self._attr_name = self._unit_name + " Error Description"
        self._attr_unique_id = self._attr_name
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_icon = "mdi:alert-circle-outline"

    @property
    def native_value(self) -> str | None:
        """The state for the error code, or None if not read yet."""
        errors = self._unit.errors
        return None if errors is None else (errors.error_code or "none").lower()


class D3netSensorCoolHeatMaster(D3netEntity, SensorEntity):
    """Sensor object for which unit can change between cooling and heating."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_device_class = SensorDeviceClass.ENUM
        self._attr_options = [state.name.lower() for state in D3netCoolHeatMaster]
        self._attr_translation_key = "cool_heat_master"
        self._attr_name = self._unit_name + " Cool/Heat Master"
        self._attr_unique_id = self._attr_name
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_icon = "mdi:sun-snowflake-variant"

    @property
    def native_value(self) -> str | None:
        """Whether the unit is the master."""
        master = self._unit.status.cool_heat_master
        return None if master is None else master.name.lower()


class D3netSensorUnitsCalling(D3netSystemEntity, SensorEntity):
    """Sensor object for the number of units calling for heating or cooling."""

    def __init__(self, coordinator: D3netCoordinator) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, "units_calling", "Units Calling")
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_icon = "mdi:thermostat"

    @property
    def native_value(self) -> int:
        """Number of units that are calling."""
        return sum(unit.demand for unit in self._units)
