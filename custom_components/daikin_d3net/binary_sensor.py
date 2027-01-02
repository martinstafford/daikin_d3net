from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.group import IntegrationSpecificGroup

from .__init__ import D3netCoordinator
from .d3net.gateway import D3netUnit
from .entity import D3netEntity, D3netSystemEntity

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class D3netUnitStatusDescription(BinarySensorEntityDescription):
    """Description of a Binary Sensor that shows part of a unit's status."""

    value: Callable[[D3netUnit], bool]


UNIT_STATUS = (
    D3netUnitStatusDescription(
        key="demand",
        name="Demand",
        icon="mdi:thermostat",
        value=lambda unit: unit.demand,
    ),
    D3netUnitStatusDescription(
        key="defrost",
        name="Defrost or Hot Start",
        icon="mdi:snowflake-melt",
        value=lambda unit: unit.status.defrost,
    ),
    D3netUnitStatusDescription(
        key="fan",
        name="Fan Running",
        icon="mdi:fan",
        device_class=BinarySensorDeviceClass.RUNNING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda unit: unit.status.fan,
    ),
    D3netUnitStatusDescription(
        key="heater",
        name="Heater",
        icon="mdi:radiator",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda unit: unit.status.heat,
    ),
)


# Only for units that heat stored hot water
HOT_WATER = D3netUnitStatusDescription(
    key="storage_requested",
    name="Hot Water Requested",
    icon="mdi:water-sync",
    value=lambda unit: unit.extras.status.storage_requested,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Initialize all the Binary Sensor Entities."""
    coordinator: D3netCoordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        D3netBinarySensorSystemDemand(coordinator),
        D3netBinarySensorSystemProblem(coordinator),
        D3netBinarySensorAdapterReady(coordinator),
        D3netBinarySensorOtherController(coordinator),
    ]
    for unit in coordinator.gateway.units:
        entities.append(D3netBinarySensorFilter(coordinator, unit))
        entities.append(D3netBinarySensorProblem(coordinator, unit))
        entities.append(D3netBinarySensorCommunication(coordinator, unit))
        if unit.supports("reheat"):
            entities.append(D3netBinarySensorStatus(coordinator, unit, HOT_WATER))
        if unit.is_ventilation:
            # Doesn't report the rest
            continue
        entities.append(D3netBinarySensorForcedOff(coordinator, unit))
        entities.extend(
            D3netBinarySensorStatus(coordinator, unit, description)
            for description in UNIT_STATUS
        )
    async_add_entities(entities)


class D3netBinarySensorFilter(D3netEntity, BinarySensorEntity):
    """Binary Sensor object for filter cleaning alter."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_device_class = BinarySensorDeviceClass.PROBLEM
        self._attr_name = self._unit_name + " Filter Warning"
        self._attr_unique_id = self._attr_name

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


class D3netBinarySensorStatus(D3netEntity, BinarySensorEntity):
    """Binary Sensor object for part of a unit's status."""

    entity_description: D3netUnitStatusDescription

    def __init__(
        self,
        coordinator: D3netCoordinator,
        unit: D3netUnit,
        description: D3netUnitStatusDescription,
    ) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self.entity_description = description
        self._attr_name = f"{self._unit_name} {description.name}"
        self._attr_unique_id = self._attr_name

    @property
    def is_on(self) -> bool:
        """State of this part of the status."""
        return self.entity_description.value(self._unit)


class D3netBinarySensorSystemGroup(D3netSystemEntity, BinarySensorEntity):
    """Base for a Binary Sensor that groups the sensors of the units behind its state."""

    def __init__(self, coordinator: D3netCoordinator, key: str, name: str) -> None:
        """Initialize the group."""
        super().__init__(coordinator, key, name)
        self.group = IntegrationSpecificGroup(self, self._members)

    @property
    def _members(self) -> list[str]:
        """Unique ids of the sensors to group now."""
        raise NotImplementedError

    @callback
    def _handle_coordinator_update(self) -> None:
        """Update the group along with the state."""
        self.group.member_unique_ids = self._members
        super()._handle_coordinator_update()


class D3netBinarySensorSystemDemand(D3netBinarySensorSystemGroup):
    """Binary Sensor object for any unit calling for heating or cooling.

    This isn't the state of the compressor, which the adapter doesn't report.
    """

    def __init__(self, coordinator: D3netCoordinator) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, "demand", "Demand")
        self._attr_icon = "mdi:thermostat"

    @property
    def _members(self) -> list[str]:
        """The Demand sensors of the units that are calling."""
        return [
            f"{self.coordinator.device_name(unit)} Demand"
            for unit in self._units
            if unit.demand
        ]

    @property
    def is_on(self) -> bool:
        """Whether any unit is calling."""
        return any(unit.demand for unit in self._units)


class D3netBinarySensorSystemProblem(D3netBinarySensorSystemGroup):
    """Binary Sensor object for a problem with any unit."""

    def __init__(self, coordinator: D3netCoordinator) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, "problem", "Problem")
        self._attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def _members(self) -> list[str]:
        """The sensors that show what is wrong with each affected unit."""
        sensors = []
        for unit in self.coordinator.gateway.units:
            name = self.coordinator.device_name(unit)
            if not unit.communicating:
                # Its Problem sensor is unavailable
                sensors.append(f"{name} Communication")
            elif unit.errors and unit.errors.severity:
                sensors.append(f"{name} Problem")
        return sensors

    @property
    def _problem_units(self) -> list[str]:
        """IDs of the units that report a problem."""
        return [
            unit.unit_id for unit in self._units if unit.errors and unit.errors.severity
        ]

    @property
    def is_on(self) -> bool | None:
        """Whether any unit has a problem, or None if not every unit has been read."""
        if self._problem_units or self.coordinator.gateway.lost_units:
            return True
        if any(unit.errors is None for unit in self._units):
            return None
        return False

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The units that are affected."""
        return {
            "units_with_problem": self._problem_units,
            "units_without_contact": self.coordinator.gateway.lost_units,
        }


class D3netBinarySensorAdapterReady(D3netSystemEntity, BinarySensorEntity):
    """Binary Sensor object for the adapter having finished starting up."""

    def __init__(self, coordinator: D3netCoordinator) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, "adapter_ready", "Adapter Ready")
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_icon = "mdi:check-network-outline"

    @property
    def is_on(self) -> bool | None:
        """Whether the adapter is ready."""
        system = self.coordinator.gateway.system
        return None if system is None else system.initialised


class D3netBinarySensorOtherController(D3netSystemEntity, BinarySensorEntity):
    """Binary Sensor object for another central controller on the DIII-Net bus."""

    def __init__(self, coordinator: D3netCoordinator) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, "other_controller", "Other Controller Present")
        self._attr_entity_category = EntityCategory.DIAGNOSTIC
        self._attr_icon = "mdi:lan"

    @property
    def is_on(self) -> bool | None:
        """Whether there is another controller."""
        system = self.coordinator.gateway.system
        return None if system is None else system.other_device_exists
