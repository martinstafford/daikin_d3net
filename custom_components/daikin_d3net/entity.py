"""Base entity for the Daikin DIII-NET Modbus integration."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any

from modbus_connection import ModbusError

from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import ENTITY_ICONS, OPERATION_MODE_ICONS
from .coordinator import D3netCoordinator
from .d3net.gateway import D3netUnit


class D3netBaseEntity(CoordinatorEntity[D3netCoordinator]):
    """Base for all entities."""

    # Home Assistant puts the device's current name in front of the entity's
    _attr_has_entity_name = True

    def _set_key(self, key: str) -> None:
        """Set the key of the entity's name in the translations, and of its icon."""
        self._attr_translation_key = key
        if icon := ENTITY_ICONS.get(key):
            self._attr_icon = icon


class D3netEntity(D3netBaseEntity):
    """Base for all entities belonging to a Daikin unit."""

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
            self._set_key(slugify(name))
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

        The adapter keeps reporting the last state of a unit it has lost contact
        with, and can fail to give a valid answer for a unit.
        """
        return super().available and self._unit.available

    @property
    def _mode_icon(self) -> str:
        """Icon for the unit's operating mode."""
        return OPERATION_MODE_ICONS.get(self._unit.status.operating_mode, "mdi:hvac")

    @property
    def _state_icon(self) -> str:
        """Icon for the unit's operating mode, or for off."""
        return self._mode_icon if self._unit.status.power else "mdi:power-standby"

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


class D3netSystemEntity(D3netBaseEntity):
    """Base for the entities of the adapter and all its units together."""

    def __init__(self, coordinator: D3netCoordinator, key: str) -> None:
        """Initialize the entity. The key has to be unique in its platform."""
        super().__init__(coordinator)
        self._set_key(key)
        self._attr_unique_id = f"{coordinator.config_entry.entry_id}_{key}"
        self._attr_device_info = coordinator.system_device_info

    @property
    def _units(self) -> list[D3netUnit]:
        """The units with a current state."""
        return [unit for unit in self.coordinator.gateway.units if unit.available]
