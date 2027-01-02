"""Base entity for the Daikin DIII-NET Modbus integration."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from modbus_connection import ModbusError

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import ENTITY_ICONS
from .coordinator import D3netCoordinator
from .d3net.gateway import D3netUnit


class D3netEntity(CoordinatorEntity[D3netCoordinator]):
    """Base for all entities belonging to a Daikin unit."""

    # Home Assistant puts the device's current name in front of the entity's
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: D3netCoordinator, unit: D3netUnit, name: str | None
    ) -> None:
        """Initialize the entity for a unit. The main entity of a unit has no name.

        The unique id has the original device name and this English name. It
        must not change, as it is how Home Assistant recognises the entity. The
        name that is shown comes from the translations, and the icon from
        ENTITY_ICONS. Their key is this name in lower case with underscores.
        """
        super().__init__(coordinator, context=unit)
        self._unit = unit
        self._unit_name: str = coordinator.device_name(unit)
        self._attr_device_info = coordinator.device_info(unit)
        if name is None:
            self._attr_name = None
            self._attr_unique_id = self._unit_name
        else:
            self._attr_translation_key = slugify(name)
            if icon := ENTITY_ICONS.get(self._attr_translation_key):
                self._attr_icon = icon
            self._attr_unique_id = f"{self._unit_name} {name}"

    def _error(self, ex: ModbusError) -> HomeAssistantError:
        """Return the error for a failed command, naming the device and entity."""
        device = self.device_entry
        name = (device and (device.name_by_user or device.name)) or self._unit_name
        if self.name:
            name = f"{name} {self.name}"
        return HomeAssistantError(f"{name}: {ex}")

    @property
    def available(self) -> bool:
        """Whether the state is current.

        The adapter keeps reporting the last state of a unit it has lost contact with.
        """
        return super().available and self._unit.communicating

    async def _async_command(self, command: Awaitable[None]) -> None:
        """Send a command to the unit, and show its result.

        A gateway failure is reported as a HomeAssistantError, so the service
        call fails with a message instead of a traceback.
        """
        try:
            await command
        except ModbusError as ex:
            raise self._error(ex) from ex
        # Other entities show the same state, such as Climate and Power
        self.coordinator.async_update_listeners()

    async def _async_set(self, **changes: Any) -> None:
        """Change properties of the unit together."""
        await self._async_command(self._unit.async_set(**changes))

    async def _async_set_extra(self, **changes: Any) -> None:
        """Change properties that only specialised units have."""
        await self._async_command(self._unit.extras.async_set(**changes))


class D3netSystemEntity(CoordinatorEntity[D3netCoordinator]):
    """Base for the entities of the adapter and all its units together."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: D3netCoordinator, key: str) -> None:
        """Initialize the entity. The key has to be unique in its platform."""
        super().__init__(coordinator)
        self._attr_translation_key = key
        if icon := ENTITY_ICONS.get(key):
            self._attr_icon = icon
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{key}"
        self._attr_device_info = coordinator.system_device_info

    @property
    def _units(self) -> list[D3netUnit]:
        """The units with a current state."""
        return [unit for unit in self.coordinator.gateway.units if unit.communicating]
