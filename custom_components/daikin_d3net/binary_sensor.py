"""Daikin Modbus Binary Sensor Entities."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.group import IntegrationSpecificGroup

from .coordinator import D3netConfigEntry, D3netCoordinator
from .d3net.encoding import SystemStatus
from .d3net.gateway import D3netUnit
from .entity import D3netEntity, D3netSystemEntity

# The gateway makes its requests one at a time
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class D3netUnitDescription(BinarySensorEntityDescription):
    """Description of a Binary Sensor of a unit. The name is part of its unique id."""

    name: str
    value: Callable[[D3netUnit], bool | None]
    supported: Callable[[D3netUnit], bool] = lambda unit: True


@dataclass(frozen=True, kw_only=True)
class D3netSystemDescription(BinarySensorEntityDescription):
    """Description of a Binary Sensor that shows part of the adapter's status."""

    value: Callable[[SystemStatus], bool]


def _heats_or_cools(unit: D3netUnit) -> bool:
    """Whether the unit reports what ventilation units don't."""
    return not unit.is_ventilation


DEMAND = D3netUnitDescription(
    key="demand",
    name="Demand",
    value=lambda unit: unit.status.demand,
    supported=_heats_or_cools,
)

FILTER_WARNING = D3netUnitDescription(
    key="filter_warning",
    name="Filter Warning",
    device_class=BinarySensorDeviceClass.PROBLEM,
    value=lambda unit: unit.status.filter_warning,
)

UNIT_SENSORS = (
    FILTER_WARNING,
    D3netUnitDescription(
        key="storage_requested",
        name="Hot Water Requested",
        value=lambda unit: unit.extras.status.storage_requested,
        supported=lambda unit: unit.supports("reheat"),
    ),
    D3netUnitDescription(
        key="forced_off",
        name="Forced Off",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda unit: unit.status.forced_off,
        supported=_heats_or_cools,
    ),
    DEMAND,
    D3netUnitDescription(
        key="defrost",
        name="Defrost or Hot Start",
        value=lambda unit: unit.status.defrost,
        supported=_heats_or_cools,
    ),
    D3netUnitDescription(
        key="fan",
        name="Fan Running",
        device_class=BinarySensorDeviceClass.RUNNING,
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda unit: unit.status.fan,
        supported=_heats_or_cools,
    ),
    D3netUnitDescription(
        key="heater",
        name="Heater",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda unit: unit.status.heat,
        supported=_heats_or_cools,
    ),
)

PROBLEM = D3netUnitDescription(
    key="problem",
    name="Problem",
    device_class=BinarySensorDeviceClass.PROBLEM,
    entity_category=EntityCategory.DIAGNOSTIC,
    # None if not read yet
    value=lambda unit: (
        None if unit.errors is None else unit.errors.severity is not None
    ),
)

COMMUNICATION = D3netUnitDescription(
    key="communication",
    name="Communication",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
    entity_category=EntityCategory.DIAGNOSTIC,
    value=lambda unit: unit.communicating,
)

ADAPTER_SENSORS = (
    D3netSystemDescription(
        key="adapter_ready",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda system: system.initialised,
    ),
    # Another central controller on the DIII-Net bus
    D3netSystemDescription(
        key="other_controller",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda system: system.other_device_exists,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: D3netConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Initialize all the Binary Sensor Entities."""
    coordinator = entry.runtime_data
    entities: list[BinarySensorEntity] = [
        D3netBinarySensorSystemDemand(coordinator),
        D3netBinarySensorSystemFilter(coordinator),
        D3netBinarySensorSystemProblem(coordinator),
        *(
            D3netBinarySensorAdapter(coordinator, description)
            for description in ADAPTER_SENSORS
        ),
    ]
    for unit in coordinator.gateway.units:
        entities.append(D3netBinarySensorProblem(coordinator, unit, PROBLEM))
        entities.append(
            D3netBinarySensorCommunication(coordinator, unit, COMMUNICATION)
        )
        entities.extend(
            D3netBinarySensor(coordinator, unit, description)
            for description in UNIT_SENSORS
            if description.supported(unit)
        )
    async_add_entities(entities)


class D3netBinarySensor(D3netEntity, BinarySensorEntity):
    """Binary Sensor object for part of a unit's state."""

    entity_description: D3netUnitDescription

    def __init__(
        self,
        coordinator: D3netCoordinator,
        unit: D3netUnit,
        description: D3netUnitDescription,
    ) -> None:
        """Initialize the sensor from its description."""
        super().__init__(coordinator, unit, description.name)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """This part of the state."""
        return self.entity_description.value(self._unit)


class D3netBinarySensorProblem(D3netBinarySensor):
    """Binary Sensor object for an error, alarm or warning."""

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


class D3netBinarySensorCommunication(D3netBinarySensor):
    """Binary Sensor object for the adapter's contact with the unit."""

    @property
    def available(self) -> bool:
        """Stay available when the unit isn't, to say why."""
        return self.coordinator.last_update_success


class D3netBinarySensorAdapter(D3netSystemEntity, BinarySensorEntity):
    """Binary Sensor object for part of the adapter's status."""

    entity_description: D3netSystemDescription

    def __init__(
        self, coordinator: D3netCoordinator, description: D3netSystemDescription
    ) -> None:
        """Initialize the sensor from its description."""
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        """This part of the status."""
        system = self.coordinator.gateway.system
        return None if system is None else self.entity_description.value(system)


class D3netBinarySensorSystemGroup(D3netSystemEntity, BinarySensorEntity):
    """Base for a Binary Sensor that groups the sensors of the units behind its state."""

    def __init__(self, coordinator: D3netCoordinator, key: str) -> None:
        """Initialize the group."""
        super().__init__(coordinator, key)
        self.group = IntegrationSpecificGroup(self, self._members)

    @property
    def _members(self) -> list[str]:
        """Unique ids of the sensors to group now."""
        raise NotImplementedError

    def _member(self, unit: D3netUnit, description: D3netUnitDescription) -> str:
        """Unique id of a unit's sensor."""
        return f"{self.coordinator.device_name(unit)} {description.name}"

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
        super().__init__(coordinator, "demand")

    @property
    def _members(self) -> list[str]:
        """The Demand sensors of the units that are calling."""
        return [
            self._member(unit, DEMAND) for unit in self._units if unit.status.demand
        ]

    @property
    def is_on(self) -> bool:
        """Whether any unit is calling."""
        return any(unit.status.demand for unit in self._units)


class D3netBinarySensorSystemFilter(D3netBinarySensorSystemGroup):
    """Binary Sensor object for any unit with a filter that needs cleaning."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: D3netCoordinator) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, "filter_warning")

    @property
    def _members(self) -> list[str]:
        """The Filter Warning sensors of the units that have one."""
        return [
            self._member(unit, FILTER_WARNING)
            for unit in self._units
            if unit.status.filter_warning
        ]

    @property
    def is_on(self) -> bool:
        """Whether any unit has a warning."""
        return any(unit.status.filter_warning for unit in self._units)


class D3netBinarySensorSystemProblem(D3netBinarySensorSystemGroup):
    """Binary Sensor object for a problem with any unit."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: D3netCoordinator) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, "problem")

    @property
    def _members(self) -> list[str]:
        """The sensors that show what is wrong with each affected unit."""
        sensors = []
        for unit in self.coordinator.gateway.units:
            if not unit.communicating:
                # Its Problem sensor is unavailable
                sensors.append(self._member(unit, COMMUNICATION))
            elif unit.available and unit.errors and unit.errors.severity:
                sensors.append(self._member(unit, PROBLEM))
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
