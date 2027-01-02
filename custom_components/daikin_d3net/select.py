from __future__ import annotations

import logging

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .__init__ import D3netCoordinator
from .const import (
    FANDIRECTIONCAPABILITY_DAIKIN_HA,
    FANSPEED_DAIKIN_HA,
    FANSPEED_HA_DAIKIN,
    FANSPEEDCAPABILITY_DAIKIN_HA,
    MODE_DAIKIN_HA,
    MODE_HA_DAIKIN,
    MODE_HA_TEXT,
    MODE_TEXT_HA,
    OPERATION_MODE_ICONS,
)
from .d3net.const import (
    D3netFanDirection,
    D3netVentilationMode,
    D3netVentilationRate,
)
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
            entities.append(D3netSelectMode(coordinator, unit))
        if unit.supports("ventilation_mode"):
            entities.append(D3netSelectVentilationMode(coordinator, unit))
        if unit.has_ventilation_rate:
            entities.append(D3netSelectVentilationRate(coordinator, unit))
        if (
            unit.capabilities.fan_speed_capable
            and unit.capabilities.fan_speed_steps is not None
        ):
            entities.append(D3netSelectFanSpeed(coordinator, unit))
        # A fixed direction has nothing to select
        if (
            unit.capabilities.fan_direct_capable
            and unit.capabilities.fan_direct_steps in FANDIRECTIONCAPABILITY_DAIKIN_HA
        ):
            entities.append(D3netSelectFanDirection(coordinator, unit))

    async_add_entities(entities)


class D3netSelectMode(D3netEntity, SelectEntity):
    """Mode Select entity."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties the mode selector."""
        super().__init__(coordinator, unit)
        self._set_name("Mode")
        self._attr_options = [MODE_HA_TEXT[name] for name in MODE_HA_TEXT]

    @property
    def current_option(self) -> str | None:
        """Current Operating Mode, or None for an unknown one."""
        return MODE_HA_TEXT.get(MODE_DAIKIN_HA.get(self._unit.status.operating_mode))

    @property
    def icon(self) -> str:
        """Icon for Operating Mode."""
        return OPERATION_MODE_ICONS.get(self._unit.status.operating_mode, "mdi:hvac")

    async def async_select_option(self, option: str) -> None:
        """Change the selected Mode."""
        async with self._async_write() as unit:
            unit.status.operating_mode = MODE_HA_DAIKIN[MODE_TEXT_HA[option]]


class D3netSelectFanSpeed(D3netEntity, SelectEntity):
    """Fan Speed Select Entity."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for the Fan Speed selector."""
        super().__init__(coordinator, unit)
        self._set_name("Fan Speed")
        self._attr_options = []
        for step in FANSPEEDCAPABILITY_DAIKIN_HA[unit.capabilities.fan_speed_steps]:
            self._attr_options.append(step.title())
        self._attr_icon = "mdi:fan"

    @property
    def current_option(self) -> str | None:
        """Current Fan Speed, or None for an unknown one."""
        speed = self._unit.status.fan_speed
        return None if speed is None else FANSPEED_DAIKIN_HA[speed].title()

    async def async_select_option(self, option: str) -> None:
        """Change the Fan Speed."""
        async with self._async_write() as unit:
            unit.status.fan_speed = FANSPEED_HA_DAIKIN[option.lower()]


class D3netSelectFanDirection(D3netEntity, SelectEntity):
    """Fan Direction Select Entity."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for the Fan Direction selector."""
        super().__init__(coordinator, unit)
        self._set_name("Fan Direction")
        self._attr_options = []
        for step in FANDIRECTIONCAPABILITY_DAIKIN_HA[
            unit.capabilities.fan_direct_steps
        ]:
            self._attr_options.append(step.name)
        self._attr_icon = "mdi:arrow-decision"

    @property
    def current_option(self) -> str | None:
        """Current Fan Direction, or None for an unknown one."""
        direction = self._unit.status.fan_direct
        return None if direction is None else direction.name

    async def async_select_option(self, option: str) -> None:
        """Change the Fan Direction."""
        async with self._async_write() as unit:
            unit.status.fan_direct = D3netFanDirection[option.capitalize()]


def _option(value: D3netVentilationMode | D3netVentilationRate) -> str:
    """Return the option for a value, such as Energy Recovery."""
    return value.name.replace("_", " ").title()


class D3netSelectVentilationMode(D3netEntity, SelectEntity):
    """Ventilation Mode Select Entity, for a ventilation unit."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for the Ventilation Mode selector."""
        super().__init__(coordinator, unit)
        self._set_name("Ventilation Mode")
        self._attr_options = [_option(mode) for mode in D3netVentilationMode]
        self._attr_icon = "mdi:hvac"

    @property
    def current_option(self) -> str | None:
        """Current Ventilation Mode."""
        mode = self._unit.extras.status.ventilation_mode
        return None if mode is None else _option(mode)

    async def async_select_option(self, option: str) -> None:
        """Change the Ventilation Mode."""
        mode = D3netVentilationMode[option.replace(" ", "_").upper()]
        await self._async_set_extra("ventilation_mode", mode)


class D3netSelectVentilationRate(D3netEntity, SelectEntity):
    """Ventilation Rate Select Entity, for a ventilation unit."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for the Ventilation Rate selector."""
        super().__init__(coordinator, unit)
        self._set_name("Ventilation Rate")
        self._attr_options = [_option(rate) for rate in D3netVentilationRate]
        self._attr_icon = "mdi:fan"

    @property
    def current_option(self) -> str | None:
        """Current Ventilation Rate."""
        rate = self._unit.status.ventilation_rate
        return None if rate is None else _option(rate)

    async def async_select_option(self, option: str) -> None:
        """Change the Ventilation Rate."""
        async with self._async_write() as unit:
            unit.status.ventilation_rate = D3netVentilationRate[option.upper()]
