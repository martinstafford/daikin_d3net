from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.climate import HVACMode
from homeassistant.components.switch import (
    SwitchDeviceClass,
    SwitchEntity,
    SwitchEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .__init__ import D3netCoordinator
from .const import (
    MODE_DAIKIN_HA,
    MODE_HA_DAIKIN,
    MODE_HA_TEXT,
    MODE_TEXT_HA,
    OPERATION_MODE_ICONS,
)
from .d3net.gateway import D3netUnit
from .entity import D3netEntity

_LOGGER = logging.getLogger(__name__)


# The key is the property of D3netUnitExtras
EXTRA_SWITCHES = (
    SwitchEntityDescription(
        key="reheat", name="Hot Water Reheat", icon="mdi:water-boiler"
    ),
    SwitchEntityDescription(key="low_noise", name="Low Noise", icon="mdi:volume-low"),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Initialize all the Climate Entities."""
    coordinator: D3netCoordinator = entry.runtime_data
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
    """Binary Sensor object for filter cleaning alter."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize custom properties for this sensor."""
        super().__init__(coordinator, unit)
        self._attr_name = self._unit_name + " Power"
        self._attr_unique_id = self._attr_name
        self._attr_device_class = SwitchDeviceClass.SWITCH
        self._attr_icon = "mdi:power-standby"

    @property
    def is_on(self) -> bool:
        """State of the Unit power."""
        return self._unit.status.power

    async def async_turn_on(self, **kwargs):
        """Turn the entity on."""
        async with self._async_write() as unit:
            unit.status.power = True

    async def async_turn_off(self, **kwargs):
        """Turn the entity off."""
        async with self._async_write() as unit:
            unit.status.power = False


class D3netSwitchExtra(D3netEntity, SwitchEntity):
    """Switch object for a function that only some units have."""

    def __init__(
        self,
        coordinator: D3netCoordinator,
        unit: D3netUnit,
        description: SwitchEntityDescription,
    ) -> None:
        """Initialize custom properties for this switch."""
        super().__init__(coordinator, unit)
        self.entity_description = description
        self._attr_name = f"{self._unit_name} {description.name}"
        self._attr_unique_id = self._attr_name

    @property
    def is_on(self) -> bool:
        """Whether the function is on."""
        return getattr(self._unit.extras.status, self.entity_description.key)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the function on."""
        await self._async_set_extra(self.entity_description.key, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the function off."""
        await self._async_set_extra(self.entity_description.key, False)
