"""Daikin Modbus Climate Entity."""

from __future__ import annotations

from typing import Any

from homeassistant.components.climate import DOMAIN as CLIMATE_DOMAIN
from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    ClimateServiceArgument,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    ACTION_DAIKIN_HA,
    FANSPEED_DAIKIN_HA,
    FANSPEED_HA_DAIKIN,
    FANSPEEDCAPABILITY_DAIKIN_HA,
    MODE_DAIKIN_HA,
    MODE_HA_DAIKIN,
    SWINGMODE_DAIKIN_HA,
    SWINGMODE_HA_DAIKIN,
    SWINGMODECAPABILITY_DAIKIN_HA,
)
from .coordinator import D3netConfigEntry, D3netCoordinator
from .d3net.encoding import D3netOperationMode
from .d3net.gateway import D3netUnit
from .entity import D3netEntity

# The gateway makes its requests one at a time
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: D3netConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Initialize all the Climate Entities."""
    coordinator = entry.runtime_data
    entities = [
        D3netClimate(coordinator, unit)
        for unit in coordinator.gateway.units
        if not unit.is_ventilation
    ]
    async_add_entities(entities)


class D3netClimate(D3netEntity, ClimateEntity):
    """Daikin Modbus Climate Entity."""

    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Daikin Modbus Climate Entity Initialization."""
        super().__init__(coordinator, unit, None)

        self._attr_supported_features: ClimateEntityFeature = (
            ClimateEntityFeature.TURN_ON | ClimateEntityFeature.TURN_OFF
        )
        if unit.has_room_temperature:
            self._attr_supported_features |= ClimateEntityFeature.TARGET_TEMPERATURE

        if (steps := unit.capabilities.fan_speed_steps) is not None:
            self._attr_supported_features |= ClimateEntityFeature.FAN_MODE
            self._attr_fan_modes = FANSPEEDCAPABILITY_DAIKIN_HA[steps]

        if (steps := unit.capabilities.fan_direct_steps) is not None:
            self._attr_supported_features |= ClimateEntityFeature.SWING_MODE
            self._attr_swing_modes = SWINGMODECAPABILITY_DAIKIN_HA[steps]

        self._attr_hvac_modes = [
            HVACMode.OFF,
            *(
                hvac_mode
                for mode, hvac_mode in MODE_DAIKIN_HA.items()
                if mode in unit.capabilities.modes
            ),
        ]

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
    def icon(self) -> str:
        """Icon for the current mode."""
        return self._state_icon

    @property
    def native_current_temperature(self) -> float | None:
        """Current room temperature, or None for a unit without one."""
        if not self._unit.has_room_temperature:
            return None
        return self._unit.status.temp_current

    @property
    def native_target_temperature(self) -> float | None:
        """Target room temperature, or None for a unit without one."""
        if not self._unit.has_room_temperature:
            return None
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
        await self._async_set(power=True)

    async def async_turn_off(self) -> None:
        """Turn off the unit."""
        await self._async_set(power=False)

    def _hvac_mode_changes(self, hvac_mode: HVACMode) -> dict[str, Any]:
        """Return the properties to change for an HVAC mode."""
        if hvac_mode not in self.hvac_modes:
            # Home Assistant only checks this for climate.set_hvac_mode
            raise ServiceValidationError(
                translation_domain=CLIMATE_DOMAIN,
                translation_key="not_valid_hvac_mode",
                translation_placeholders={
                    "mode": hvac_mode,
                    "modes": ", ".join(self.hvac_modes),
                },
            )
        if hvac_mode == HVACMode.OFF:
            return {"power": False}
        return {"power": True, "operating_mode": MODE_HA_DAIKIN[hvac_mode]}

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set the HVAC mode."""
        await self._async_set(**self._hvac_mode_changes(hvac_mode))

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set new target temperature, and the HVAC mode if one is given."""
        changes = {}
        # climate.set_temperature passes hvac_mode through for the entity to apply
        if (hvac_mode := kwargs.get(ClimateServiceArgument.HVAC_MODE)) is not None:
            changes = self._hvac_mode_changes(hvac_mode)
        if (temperature := kwargs.get(ATTR_TEMPERATURE)) is not None:
            changes["temp_setpoint"] = temperature
        await self._async_set(**changes)

    async def async_set_fan_mode(self, fan_mode: str) -> None:
        """Set new fan mode."""
        await self._async_set(fan_speed=FANSPEED_HA_DAIKIN[fan_mode])

    async def async_set_swing_mode(self, swing_mode) -> None:
        """Set new swing mode."""
        await self._async_set(fan_direct=SWINGMODE_HA_DAIKIN[swing_mode])
