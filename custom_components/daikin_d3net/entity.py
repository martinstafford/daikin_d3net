"""Base entity for the Daikin DIII-NET Modbus integration."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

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
        self._unit_name: str = coordinator.device_name(unit)
        self._attr_device_info: DeviceInfo = coordinator.device_info(unit)

    @property
    def available(self) -> bool:
        """Whether the state is current.

        The adapter keeps reporting the last state of a unit it has lost contact with.
        """
        return super().available and self._unit.communicating

    @asynccontextmanager
    async def _async_write(self) -> AsyncIterator[D3netUnit]:
        """Prepare the unit, let the caller change it, then commit the changes.

        A gateway failure is reported as a HomeAssistantError, so the service
        call fails with a message instead of a traceback.
        """
        try:
            await self._unit.async_write_prepare()
            yield self._unit
            await self._unit.async_write_commit()
        except ConnectionError as ex:
            raise HomeAssistantError(f"{self.name}: {ex}") from ex
        self.async_write_ha_state()

    async def _async_set_extra(self, name: str, value: Any) -> None:
        """Change a property that only specialised units have."""
        try:
            await self._unit.extras.async_set(name, value)
        except ConnectionError as ex:
            raise HomeAssistantError(f"{self.name}: {ex}") from ex
        self.async_write_ha_state()


class D3netSystemEntity(CoordinatorEntity[D3netCoordinator]):
    """Base for the entities of the adapter and all its units together."""

    def __init__(self, coordinator: D3netCoordinator, key: str, name: str) -> None:
        """Initialize the entity. The key has to be unique in its platform."""
        super().__init__(coordinator)
        self._attr_name = f"{coordinator.system_name} {name}"
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{key}"
        self._attr_device_info = coordinator.system_device_info

    @property
    def _units(self) -> list[D3netUnit]:
        """The units with a current state."""
        return [unit for unit in self.coordinator.gateway.units if unit.communicating]
