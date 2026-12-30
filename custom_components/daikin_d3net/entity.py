"""Base entity for the Daikin DIII-NET Modbus integration."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import D3netCoordinator
from .d3net.gateway import D3netUnit


class D3netEntity(CoordinatorEntity[D3netCoordinator]):
    """Base for all entities belonging to a Daikin unit."""

    def __init__(self, coordinator: D3netCoordinator, unit: D3netUnit) -> None:
        """Initialize the entity for a unit."""
        super().__init__(coordinator, context=unit)
        self._unit = unit
        self._attr_device_info: DeviceInfo = coordinator.device_info(unit)

    @asynccontextmanager
    async def _async_write(self) -> AsyncIterator[D3netUnit]:
        """Write to the unit, changing its status inside the block.

        A gateway failure is reported as a HomeAssistantError, so the service
        call fails with a message instead of a traceback. The state is only
        written once the unit has taken the change.
        """
        try:
            async with self._unit.async_write() as unit:
                yield unit
        except ConnectionError as ex:
            raise HomeAssistantError(f"{self.name}: {ex}") from ex
        self.async_write_ha_state()
