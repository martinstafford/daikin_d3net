"""Daikin Modbus Select Entities."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    FANDIRECTIONCAPABILITY_DAIKIN_HA,
    FANSPEED_HA_DAIKIN,
    FANSPEEDCAPABILITY_DAIKIN_HA,
    MODE_DAIKIN_TEXT,
)
from .coordinator import D3netConfigEntry, D3netCoordinator
from .d3net.const import D3netVentilationMode, D3netVentilationRate
from .d3net.gateway import D3netUnit
from .entity import D3netEntity

# The gateway makes its requests one at a time
PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class D3netSelectDescription(SelectEntityDescription):
    """Description of a Select. The name is part of its unique id.

    The key is the property of the unit.
    """

    name: str
    # The value for each option that the unit has
    values: Callable[[D3netUnit], dict[str, Enum]]


def _modes(unit: D3netUnit) -> dict[str, Enum]:
    """Return the modes, without ones that the adapter would reject."""
    return {
        text: mode
        for mode, text in MODE_DAIKIN_TEXT.items()
        if mode in unit.capabilities.modes
    }


def _fan_speeds(unit: D3netUnit) -> dict[str, Enum]:
    """Return the fan speeds."""
    speeds = FANSPEEDCAPABILITY_DAIKIN_HA.get(unit.capabilities.fan_speed_steps, ())
    return {speed.title(): FANSPEED_HA_DAIKIN[speed] for speed in speeds}


def _fan_directions(unit: D3netUnit) -> dict[str, Enum]:
    """Return the fan directions. A fixed direction has nothing to select."""
    steps = unit.capabilities.fan_direct_steps
    directions = FANDIRECTIONCAPABILITY_DAIKIN_HA.get(steps, ())
    return {direction.name: direction for direction in directions}


def _members(enum: type[Enum]) -> dict[str, Enum]:
    """Return an option for each member, such as Energy Recovery."""
    return {member.name.replace("_", " ").title(): member for member in enum}


MODE = D3netSelectDescription(key="operating_mode", name="Mode", values=_modes)

SELECTS = (
    D3netSelectDescription(
        key="ventilation_mode",
        name="Ventilation Mode",
        values=lambda unit: _members(D3netVentilationMode),
    ),
    D3netSelectDescription(
        key="ventilation_rate",
        name="Ventilation Rate",
        values=lambda unit: _members(D3netVentilationRate),
    ),
    D3netSelectDescription(key="fan_speed", name="Fan Speed", values=_fan_speeds),
    D3netSelectDescription(
        key="fan_direct", name="Fan Direction", values=_fan_directions
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: D3netConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Initialize all the Select Entities."""
    coordinator = entry.runtime_data
    entities: list[D3netSelect] = []
    for unit in coordinator.gateway.units:
        if unit.supports(MODE.key):
            entities.append(D3netSelectMode(coordinator, unit, MODE))
        entities.extend(
            D3netSelect(coordinator, unit, description)
            for description in SELECTS
            if unit.supports(description.key) and description.values(unit)
        )
    async_add_entities(entities)


class D3netSelect(D3netEntity, SelectEntity):
    """Select object for a property of a unit."""

    def __init__(
        self,
        coordinator: D3netCoordinator,
        unit: D3netUnit,
        description: D3netSelectDescription,
    ) -> None:
        """Initialize the select from its description."""
        super().__init__(coordinator, unit, description.name)
        self.entity_description = description
        self._values = description.values(unit)
        self._attr_options = list(self._values)

    @property
    def current_option(self) -> str | None:
        """Current option, or None for a value that isn't one of them."""
        current = self._unit.value(self.entity_description.key)
        for option, value in self._values.items():
            if value is current:
                return option
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the selected option."""
        await self._async_set(**{self.entity_description.key: self._values[option]})


class D3netSelectMode(D3netSelect):
    """Mode Select entity."""

    @property
    def icon(self) -> str:
        """Icon for Operating Mode."""
        return self._mode_icon
