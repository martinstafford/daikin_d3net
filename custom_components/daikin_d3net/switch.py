"""Daikin Modbus Switch Entities."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import (
    SwitchDeviceClass,
    SwitchEntity,
    SwitchEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import D3netConfigEntry, D3netCoordinator
from .d3net.gateway import D3netUnit
from .entity import D3netEntity

# The gateway makes its requests one at a time
PARALLEL_UPDATES = 0

# The key is the property of the unit, and the name is part of the unique id
SWITCHES = (
    SwitchEntityDescription(
        key="power", name="Power", device_class=SwitchDeviceClass.SWITCH
    ),
    SwitchEntityDescription(key="reheat", name="Hot Water Reheat"),
    SwitchEntityDescription(key="low_noise", name="Low Noise"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: D3netConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Initialize all the Switch Entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        D3netSwitch(coordinator, unit, description)
        for unit in coordinator.gateway.units
        for description in SWITCHES
        if unit.supports(description.key)
    )


class D3netSwitch(D3netEntity, SwitchEntity):
    """Switch object for the power or a function of a unit."""

    def __init__(
        self,
        coordinator: D3netCoordinator,
        unit: D3netUnit,
        description: SwitchEntityDescription,
    ) -> None:
        """Initialize the switch from its description."""
        super().__init__(coordinator, unit, description.name)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        """Whether the function is on."""
        return self._unit.value(self.entity_description.key)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the function on."""
        await self._async_set(**{self.entity_description.key: True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the function off."""
        await self._async_set(**{self.entity_description.key: False})
