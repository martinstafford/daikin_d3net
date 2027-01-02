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


# The key is the property of D3netUnitExtras
EXTRA_SWITCHES = (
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
    entities = []
    for unit in coordinator.gateway.units:
        entities.append(D3netSwitchPower(coordinator, unit))
        entities.extend(
            D3netSwitchExtra(coordinator, unit, description)
            for description in EXTRA_SWITCHES
            if unit.supports(description.key)
        )
    async_add_entities(entities)


class D3netSwitchPower(D3netEntity, SwitchEntity):
    """Switch object for the power of a unit."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this switch."""
        super().__init__(coordinator, unit, "Power")
        self._attr_device_class = SwitchDeviceClass.SWITCH

    @property
    def is_on(self) -> bool:
        """State of the Unit power."""
        return self._unit.status.power

    async def async_turn_on(self, **kwargs):
        """Turn the entity on."""
        await self._async_set(power=True)

    async def async_turn_off(self, **kwargs):
        """Turn the entity off."""
        await self._async_set(power=False)


class D3netSwitchExtra(D3netEntity, SwitchEntity):
    """Switch object for a function that only some units have."""

    def __init__(
        self,
        coordinator: D3netCoordinator,
        unit: D3netUnit,
        description: SwitchEntityDescription,
    ) -> None:
        """Initialize custom properties for this switch."""
        super().__init__(coordinator, unit, description.name)
        self.entity_description = description

    @property
    def is_on(self) -> bool:
        """Whether the function is on."""
        return getattr(self._unit.extras.status, self.entity_description.key)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the function on."""
        await self._async_set_extra(**{self.entity_description.key: True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the function off."""
        await self._async_set_extra(**{self.entity_description.key: False})
