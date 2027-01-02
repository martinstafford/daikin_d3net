"""Daikin Modbus Fan Entities, for ventilation units."""

from __future__ import annotations

from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.percentage import (
    ordered_list_item_to_percentage,
    percentage_to_ordered_list_item,
)

from .const import VENTILATIONMODE_DAIKIN_TEXT, VENTILATIONMODE_TEXT_DAIKIN
from .coordinator import D3netConfigEntry, D3netCoordinator
from .d3net.const import D3netVentilationRate
from .d3net.gateway import D3netUnit
from .entity import D3netEntity

# The gateway makes its requests one at a time
PARALLEL_UPDATES = 0

# From the slowest
RATES = [D3netVentilationRate.LOW, D3netVentilationRate.HIGH]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: D3netConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Initialize all the Fan Entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        D3netFan(coordinator, unit)
        for unit in coordinator.gateway.units
        if unit.is_ventilation
    )


class D3netFan(D3netEntity, FanEntity):
    """Fan object for a ventilation unit. The presets are its ventilation modes."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize the fan with what the unit supports."""
        super().__init__(coordinator, unit, None)
        self._attr_supported_features = (
            FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF
        )
        if unit.supports("ventilation_rate"):
            self._attr_supported_features |= FanEntityFeature.SET_SPEED
            self._attr_speed_count = len(RATES)
        if unit.supports("ventilation_mode"):
            self._attr_supported_features |= FanEntityFeature.PRESET_MODE
            self._attr_preset_modes = list(VENTILATIONMODE_TEXT_DAIKIN)

    @property
    def icon(self) -> str:
        """Icon for ventilation, or for off."""
        return self._state_icon

    @property
    def is_on(self) -> bool:
        """Whether the unit is on. It has a rate and a mode when it is off too."""
        return self._unit.status.power

    @property
    def percentage(self) -> int | None:
        """Ventilation rate, 0 when off, or None if unknown."""
        if not self.is_on:
            return 0
        rate = self._unit.status.ventilation_rate
        return None if rate is None else ordered_list_item_to_percentage(RATES, rate)

    @property
    def preset_mode(self) -> str | None:
        """Ventilation mode, or None for a unit without one."""
        if not self._unit.supports("ventilation_mode"):
            return None
        return VENTILATIONMODE_DAIKIN_TEXT.get(self._unit.value("ventilation_mode"))

    async def async_turn_on(
        self,
        percentage: int | None = None,
        preset_mode: str | None = None,
        **kwargs: Any,
    ) -> None:
        """Turn on the unit, and set the rate and mode if they are given."""
        if percentage == 0:
            await self.async_turn_off()
            return
        changes: dict[str, Any] = {"power": True}
        if percentage is not None:
            changes["ventilation_rate"] = percentage_to_ordered_list_item(
                RATES, percentage
            )
        await self._async_set(**changes)
        # It is in other registers, so it can't be in the same write
        if preset_mode is not None:
            await self.async_set_preset_mode(preset_mode)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the unit."""
        await self._async_set(power=False)

    async def async_set_percentage(self, percentage: int) -> None:
        """Set the ventilation rate, which turns on the unit, or turn it off for 0."""
        await self.async_turn_on(percentage)

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        """Set the ventilation mode. It doesn't turn on the unit."""
        await self._async_set(ventilation_mode=VENTILATIONMODE_TEXT_DAIKIN[preset_mode])
