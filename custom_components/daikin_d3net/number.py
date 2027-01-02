"""Daikin Modbus Number Entities."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import D3netConfigEntry, D3netCoordinator
from .d3net.gateway import D3netUnit
from .entity import D3netEntity

# The gateway makes its requests one at a time
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class D3netNumberDescription(NumberEntityDescription):
    """Description of a setpoint. The name is part of its unique id.

    The key is the property of D3netUnitExtras, or of the unit's own status.
    """

    name: str
    native_step: float = 0.1
    limits: Callable[[D3netUnit], tuple[float, float]]


SETPOINT = D3netNumberDescription(
    key="temp_setpoint",
    name="Setpoint",
    # These depend on the unit's current mode
    limits=lambda unit: unit.setpoint_limits,
)

EXTRA_SETPOINTS = (
    D3netNumberDescription(
        key="heating_water_setpoint",
        name="Heating Water Setpoint",
        limits=lambda unit: unit.extras.capabilities.heating_water_limits,
    ),
    D3netNumberDescription(
        key="cooling_water_setpoint",
        name="Cooling Water Setpoint",
        limits=lambda unit: unit.extras.capabilities.cooling_water_limits,
    ),
    D3netNumberDescription(
        key="storage_setpoint",
        name="Hot Water Setpoint",
        native_step=1,
        # The adapter doesn't report the unit's limits, but keeps to them itself
        limits=lambda unit: (30, 80),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: D3netConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Initialize all the Number Entities."""
    coordinator = entry.runtime_data
    entities: list[D3netNumber] = []
    for unit in coordinator.gateway.units:
        if unit.has_room_temperature:
            entities.append(D3netNumber(coordinator, unit, SETPOINT))
        entities.extend(
            D3netNumberExtra(coordinator, unit, description)
            for description in EXTRA_SETPOINTS
            if unit.supports(description.key)
        )
    async_add_entities(entities)


class D3netNumber(D3netEntity, NumberEntity):
    """Number object for a setpoint."""

    entity_description: D3netNumberDescription

    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_mode = NumberMode.BOX

    def __init__(
        self,
        coordinator: D3netCoordinator,
        unit: D3netUnit,
        description: D3netNumberDescription,
    ) -> None:
        """Initialize the setpoint from its description."""
        super().__init__(coordinator, unit, description.name)
        self.entity_description = description

    @property
    def native_min_value(self) -> float:
        """Lowest setpoint."""
        return self.entity_description.limits(self._unit)[0]

    @property
    def native_max_value(self) -> float:
        """Highest setpoint."""
        return self.entity_description.limits(self._unit)[1]

    @property
    def native_value(self) -> float:
        """Current setpoint."""
        return getattr(self._unit.status, self.entity_description.key)

    async def async_set_native_value(self, value: float) -> None:
        """Change the setpoint."""
        await self._async_set(**{self.entity_description.key: value})


class D3netNumberExtra(D3netNumber):
    """Number object for a setpoint that only specialised units have."""

    @property
    def native_value(self) -> float:
        """Current setpoint."""
        return getattr(self._unit.extras.status, self.entity_description.key)

    async def async_set_native_value(self, value: float) -> None:
        """Change the setpoint."""
        await self._async_set_extra(**{self.entity_description.key: value})
