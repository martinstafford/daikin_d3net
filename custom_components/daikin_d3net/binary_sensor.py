from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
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
    """Initialize all the Binary Sensor Entities."""
    coordinator: D3netCoordinator = entry.runtime_data
    entities = []
    for unit in coordinator.gateway.units:
        entities.append(D3netBinarySensorFilter(coordinator, unit))
        entities.append(D3netBinarySensorProblem(coordinator, unit))
        entities.append(D3netBinarySensorCommunication(coordinator, unit))
        entities.append(D3netBinarySensorForcedOff(coordinator, unit))
    async_add_entities(entities)


class D3netBinarySensorFilter(D3netEntity, BinarySensorEntity):
    """Binary Sensor object for filter cleaning alter."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_device_class = BinarySensorDeviceClass.PROBLEM
        self._attr_name = self._unit_name + " Filter Warning"
        self._attr_unique_id = self._attr_name
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        """State of the Clean Filter warning."""
        return self._unit.status.filter_warning

    @property
    def icon(self) -> str:
        """Icon for filter warning."""
        return "mdi:air-filter"


class D3netBinarySensorProblem(D3netEntity, BinarySensorEntity):
    """Binary Sensor object for an error, alarm or warning."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_device_class = BinarySensorDeviceClass.PROBLEM
        self._attr_name = self._unit_name + " Problem"
        self._attr_unique_id = self._attr_name
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool | None:
        """Whether the unit reports a problem, or None if not read yet."""
        errors = self._unit.errors
        return None if errors is None else errors.severity is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Details of the problem."""
        errors = self._unit.errors
        if errors is None or errors.severity is None:
            return None
        return {
            "severity": errors.severity,
            "error_code": errors.error_code,
            "sub_code": errors.error_sub_code,
            "unit_number": errors.error_unit_number,
        }


class D3netBinarySensorCommunication(D3netEntity, BinarySensorEntity):
    """Binary Sensor object for the adapter's contact with the unit."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
        self._attr_name = self._unit_name + " Communication"
        self._attr_unique_id = self._attr_name
        self._attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def available(self) -> bool:
        """Stay available when the unit isn't, to say why."""
        return self.coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        """Whether the adapter is in contact with the unit."""
        return self._unit.communicating


class D3netBinarySensorForcedOff(D3netEntity, BinarySensorEntity):
    """Binary Sensor object for a unit that is forced off."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_name = self._unit_name + " Forced Off"
        self._attr_unique_id = self._attr_name
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_icon = "mdi:power-off"

    @property
    def is_on(self) -> bool:
        """Whether the unit is forced off, so it can't be turned on."""
        return self._unit.status.forced_off
