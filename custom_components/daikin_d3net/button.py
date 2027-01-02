"""Daikin Modbus Button Entities."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import D3netConfigEntry, D3netCoordinator
from .d3net.gateway import D3netUnit
from .entity import D3netEntity

# The gateway makes its requests one at a time
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: D3netConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Initialize all the Button Entities."""
    coordinator = entry.runtime_data
    async_add_entities(
        D3netButtonFilter(coordinator, unit) for unit in coordinator.gateway.units
    )


class D3netButtonFilter(D3netEntity, ButtonEntity):
    """Button object for filter cleaning reset."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize the button."""
        super().__init__(coordinator, unit, "Filter Reset")

    async def async_press(self) -> None:
        """Handle the button press."""
        await self._async_command(self._unit.async_reset_filter())
