"""Daikin Modbus Climate Entity."""

from __future__ import annotations

import logging

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    ClimateServiceArgument,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .__init__ import D3netCoordinator
from .const import (
    FANSPEED_DAIKIN_HA,
    FANSPEED_HA_DAIKIN,
    FANSPEEDCAPABILITY_DAIKIN_HA,
    OPERATION_MODE_ICONS,
    SWINGMODE_DAIKIN_HA,
    SWINGMODE_HA_DAIKIN,
    SWINGMODECAPABILITY_DAIKIN_HA,
)
from .d3net.encoding import D3netOperationMode
from .d3net.gateway import D3netUnit
from .entity import D3netEntity

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Initialize all the Climate Entities."""
    coordinator: D3netCoordinator = entry.runtime_data
    entities = [
        D3netClimate(coordinator, unit)
        for unit in coordinator.gateway.units
        if not unit.is_ventilation
    ]
    async_add_entities(entities)


MODE_DAIKIN_HA = {
    D3netOperationMode.AUTO: HVACMode.AUTO,
    D3netOperationMode.COOL: HVACMode.COOL,
    D3netOperationMode.DRY: HVACMode.DRY,
    D3netOperationMode.FAN: HVACMode.FAN_ONLY,
    D3netOperationMode.HEAT: HVACMode.HEAT,
}
MODE_HA_DAIKIN = {
    HVACMode.AUTO: D3netOperationMode.AUTO,
    HVACMode.COOL: D3netOperationMode.COOL,
    HVACMode.DRY: D3netOperationMode.DRY,
    HVACMode.FAN_ONLY: D3netOperationMode.FAN,
    HVACMode.HEAT: D3netOperationMode.HEAT,
}
MODE_HA_TEXT = {
    HVACMode.AUTO: "Auto",
    HVACMode.COOL: "Cool",
    HVACMode.DRY: "Dry",
    HVACMode.FAN_ONLY: "Fan",
    HVACMode.HEAT: "Heat",
    HVACMode.OFF: "Off",
}

ACTION_DAIKIN_HA = {
    D3netOperationMode.HEAT: HVACAction.HEATING,
    D3netOperationMode.COOL: HVACAction.COOLING,
    D3netOperationMode.FAN: HVACAction.FAN,
}


class D3netClimate(D3netEntity, ClimateEntity):
    """Daikin Modbus Climate Entity."""

    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Daikin Modbus Climate Entity Initialization."""
        super().__init__(coordinator, unit)
        self._set_name(None)

        self._attr_supported_features: ClimateEntityFeature = (
            ClimateEntityFeature.TURN_ON
            | ClimateEntityFeature.TURN_OFF
            | ClimateEntityFeature.TARGET_TEMPERATURE
        )

        if (
            unit.capabilities.fan_speed_capable
            and unit.capabilities.fan_speed_steps is not None
        ):
            self._attr_supported_features |= ClimateEntityFeature.FAN_MODE
            self._attr_fan_modes = FANSPEEDCAPABILITY_DAIKIN_HA[
                unit.capabilities.fan_speed_steps
            ]

        if (
            unit.capabilities.fan_direct_capable
            and unit.capabilities.fan_direct_steps is not None
        ):
            self._attr_supported_features |= ClimateEntityFeature.SWING_MODE
            self._attr_swing_modes = SWINGMODECAPABILITY_DAIKIN_HA[
                unit.capabilities.fan_direct_steps
            ]

        self._attr_hvac_modes = []
        self._attr_hvac_modes.append(HVACMode.OFF)
        if unit.capabilities.cool_mode_capable:
            self._attr_hvac_modes.append(HVACMode.COOL)
        if unit.capabilities.heat_mode_capable:
            self._attr_hvac_modes.append(HVACMode.HEAT)
        if unit.capabilities.auto_mode_capable:
            self._attr_hvac_modes.append(HVACMode.AUTO)
        if unit.capabilities.dry_mode_capable:
            self._attr_hvac_modes.append(HVACMode.DRY)
        if unit.capabilities.fan_mode_capable:
            self._attr_hvac_modes.append(HVACMode.FAN_ONLY)

    @property
    def icon(self) -> str:
        """Icon for setpoint."""
        if not self._unit.status.power:
            return "mdi:power-standby"
        return OPERATION_MODE_ICONS.get(self._unit.status.operating_mode, "mdi:hvac")

    @property
    def max_temp(self) -> float:
        """Maximum Temperature."""
        return self._unit.setpoint_limits[1]

    @property
    def min_temp(self) -> float:
        """Minimum Temperature."""
        return self._unit.setpoint_limits[0]

    @property
    def hvac_mode(self) -> HVACMode | None:
        """The HVAC mode that Unit is in, or None for one without an equivalent."""
        if self._unit.status.power:
            return MODE_DAIKIN_HA.get(self._unit.status.operating_mode)
        return HVACMode.OFF

    @property
    def hvac_action(self) -> HVACAction | None:
        """What the unit is doing now, or None if unknown."""
        status = self._unit.status
        if not status.power:
            return HVACAction.OFF
        if status.operating_mode == D3netOperationMode.FAN:
            return HVACAction.FAN
        # Units report cooling or heating even when they aren't calling for it
        if not self._unit.demand:
            return HVACAction.IDLE
        if status.operating_mode == D3netOperationMode.DRY:
            return HVACAction.DRYING
        return ACTION_DAIKIN_HA.get(status.operating_current)

    @property
    def native_current_temperature(self) -> float | None:
        """Current room temperature."""
        return self._unit.status.temp_current

    @property
    def native_target_temperature(self) -> float | None:
        """Target room temperature."""
        return self._unit.status.temp_setpoint

    @property
    def fan_mode(self):
        """The current fan mode."""
        return FANSPEED_DAIKIN_HA.get(self._unit.status.fan_speed)

    @property
    def swing_mode(self):
        """The current swing mode."""
        return SWINGMODE_DAIKIN_HA.get(self._unit.status.fan_direct)

    async def async_turn_on(self) -> None:
        """Turn on the unit."""
        async with self._async_write() as unit:
            unit.status.power = True

    async def async_turn_off(self) -> None:
        """Turn off the unit."""
        async with self._async_write() as unit:
            unit.status.power = False

    @staticmethod
    def _apply_hvac_mode(unit: D3netUnit, hvac_mode: HVACMode) -> None:
        """Set power and operating mode on the unit status for an HVAC mode."""
        if hvac_mode == HVACMode.OFF:
            unit.status.power = False
        else:
            # Look the mode up first so an unknown one changes nothing
            operating_mode = MODE_HA_DAIKIN[hvac_mode]
            unit.status.power = True
            unit.status.operating_mode = operating_mode

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set the HVAC mode."""
        async with self._async_write() as unit:
            self._apply_hvac_mode(unit, hvac_mode)

    async def async_set_temperature(self, **kwargs) -> None:
        """Set new target temperature, and the HVAC mode if one is given."""
        async with self._async_write() as unit:
            # climate.set_temperature passes hvac_mode through for the entity to apply
            if (hvac_mode := kwargs.get(ClimateServiceArgument.HVAC_MODE)) is not None:
                self._apply_hvac_mode(unit, hvac_mode)
            if (temperature := kwargs.get(ATTR_TEMPERATURE)) is not None:
                unit.status.temp_setpoint = temperature

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set new fan mode."""
        async with self._async_write() as unit:
            unit.status.fan_speed = FANSPEED_HA_DAIKIN[fan_mode]

    async def async_set_swing_mode(self, swing_mode) -> None:
        """Set new swing mode."""
        async with self._async_write() as unit:
            unit.status.fan_direct = SWINGMODE_HA_DAIKIN[swing_mode]
