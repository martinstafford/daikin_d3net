"""Coordinator for the Daikin DIII-NET Modbus integration."""

from __future__ import annotations

import asyncio
from datetime import timedelta
import logging

from modbus_connection import ModbusError

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME, CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry, DeviceInfo
from homeassistant.helpers.device_registry import async_get as async_get_device_registry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_UPDATE_TIMEOUT,
    DEFAULT_UPDATE_INTERVAL,
    DEFAULT_UPDATE_TIMEOUT,
    DOMAIN,
    MANUFACTURER,
    MODEL,
)
from .d3net.gateway import D3netGateway, D3netUnit

_LOGGER = logging.getLogger(__name__)

type D3netConfigEntry = ConfigEntry[D3netCoordinator]


class D3netCoordinator(DataUpdateCoordinator[None]):
    """Daikin Modbus Coordinator."""

    config_entry: D3netConfigEntry

    def __init__(
        self, hass: HomeAssistant, gateway: D3netGateway, entry: D3netConfigEntry
    ) -> None:
        """Initialize my coordinator."""
        self._gateway = gateway
        self._system_device_id: str | None = None
        self._update_timeout: int = entry.options.get(
            CONF_UPDATE_TIMEOUT, DEFAULT_UPDATE_TIMEOUT
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.data[CONF_NAME],
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_UPDATE_INTERVAL)
            ),
        )

    @property
    def gateway(self) -> D3netGateway:
        """The Coordinator's Gateway."""
        return self._gateway

    def device_name(self, unit: D3netUnit) -> str:
        """Return the device name for a unit."""
        return f"{self.name} {unit.unit_id}"

    def device_info(self, unit: D3netUnit) -> DeviceInfo:
        """Return a unit based device_info block."""
        device_name = self.device_name(unit)
        return DeviceInfo(
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=device_name,
            identifiers={(DOMAIN, device_name)},
            via_device_id=self._system_device_id,
        )

    @property
    def system_name(self) -> str:
        """Return the device name for the adapter and the system it's on."""
        return f"{self.name} System"

    @property
    def system_device_info(self) -> DeviceInfo:
        """Return the device_info block of the adapter and the system it's on."""
        return DeviceInfo(
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=self.system_name,
            identifiers={(DOMAIN, self.config_entry.entry_id)},
        )

    def has_device(self, device: DeviceEntry) -> bool:
        """Whether a device is the system or one of its units."""
        infos = [
            self.system_device_info,
            *(self.device_info(unit) for unit in self._gateway.units),
        ]
        return any(not device.identifiers.isdisjoint(i["identifiers"]) for i in infos)

    def register_system_device(self) -> None:
        """Add the system device, which has to exist before units can link to it."""
        device = async_get_device_registry(self.hass).async_get_or_create_from_info(
            config_entry_id=self.config_entry.entry_id,
            device_info=self.system_device_info,
        )
        self._system_device_id = device.id

    async def _async_update_data(self) -> None:
        """Update the status of all units."""
        try:
            async with asyncio.timeout(self._update_timeout):
                await self._gateway.async_update()
        except ModbusError as ex:
            # A single clean warning and an automatic retry on the next poll.
            # Entities go unavailable until a poll reconnects successfully.
            raise UpdateFailed(f"Error communicating with Daikin gateway: {ex}") from ex
        except TimeoutError as ex:
            raise UpdateFailed(
                f"Timed out after {self._update_timeout} seconds polling the "
                "Daikin gateway"
            ) from ex
        if self._gateway.new_unit_found:
            # Discover the units again
            _LOGGER.info("Found a unit that is new or was skipped, reloading")
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
