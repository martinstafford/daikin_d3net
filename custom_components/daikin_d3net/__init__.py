"""The Daikin DIII-NET Modbus integration."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import timedelta
import logging
from typing import Any

from pymodbus.client import AsyncModbusTcpClient
from pymodbus.exceptions import ModbusException
from pymodbus.framer import FramerType as ModbusFramer

from homeassistant.config_entries import ConfigEntry, ConfigEntryNotReady
from homeassistant.const import (
    CONF_HOST,
    CONF_NAME,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    Platform,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo, async_get as async_get_device_registry
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_PROTOCOL,
    CONF_SLAVE,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    MANUFACTURER,
    MODBUS_RETRIES,
    MODBUS_TIMEOUT,
    MODEL,
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
)
from .d3net.gateway import UPDATE_TIMEOUT, D3netGateway, D3netUnit

_LOGGER = logging.getLogger(__name__)


PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


def create_gateway(config: Mapping[str, Any]) -> D3netGateway:
    """Create the gateway for a set of connection settings."""
    host = config[CONF_HOST]
    port = config[CONF_PORT]
    protocol = config.get(CONF_PROTOCOL, PROTOCOL_TCP)

    def client_factory() -> AsyncModbusTcpClient:
        """Build a fresh modbus client.

        The gateway calls this again whenever it has discarded a client after a
        communications failure, so a restarted modbus gateway is picked up on
        the next poll without reloading the config entry.
        """
        if protocol == PROTOCOL_RTU_OVER_TCP:
            return AsyncModbusTcpClient(
                host=host,
                port=port,
                timeout=MODBUS_TIMEOUT,
                retries=MODBUS_RETRIES,
                framer=ModbusFramer.RTU,
            )
        return AsyncModbusTcpClient(
            host=host,
            port=port,
            timeout=MODBUS_TIMEOUT,
            retries=MODBUS_RETRIES,
        )

    return D3netGateway(client_factory, config[CONF_SLAVE])


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Daikin Modbus from a config entry."""
    _LOGGER.debug("Setup %s.%s", DOMAIN, entry.data[CONF_NAME])

    gateway = create_gateway(entry.data)
    try:
        await gateway.async_setup()
        entry.runtime_data = D3netCoordinator(hass, gateway, entry)
        entry.runtime_data.register_system_device()
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except ConnectionError as ex:
        raise ConfigEntryNotReady(str(ex)) from ex
    else:
        return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload Daikin Modbus entry."""
    unload_ok = all(
        await asyncio.gather(
            *[
                hass.config_entries.async_forward_entry_unload(entry, component)
                for component in PLATFORMS
            ]
        )
    )
    if not unload_ok:
        return False

    coordinator: D3netCoordinator = entry.runtime_data
    await coordinator.async_disconnect()

    return True


class D3netCoordinator(DataUpdateCoordinator):
    """Daikin Modbus Coordinator."""

    def __init__(
        self, hass: HomeAssistant, gateway: D3netGateway, entry: ConfigEntry
    ) -> None:
        """Initialize my coordinator."""
        self._gateway = gateway
        self._system_device_id: str | None = None
        # Held for the whole of each poll
        self._poll_lock = asyncio.Lock()
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.data[CONF_NAME],
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_UPDATE_INTERVAL)
            ),
            always_update=True,
        )

    @property
    def gateway(self):
        """The Coordinator's Gateway."""
        return self._gateway

    def device_name(self, unit: D3netUnit) -> str:
        """Return the device name for a unit."""
        return self.name + " " + unit.unit_id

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
        return self.name + " System"

    @property
    def system_device_info(self) -> DeviceInfo:
        """Return the device_info block of the adapter and the system it's on."""
        return DeviceInfo(
            manufacturer=MANUFACTURER,
            model=MODEL,
            name=self.system_name,
            identifiers={(DOMAIN, self.config_entry.entry_id)},
        )

    def register_system_device(self) -> None:
        """Add the system device, which has to exist before units can link to it."""
        device = async_get_device_registry(self.hass).async_get_or_create_from_info(
            config_entry_id=self.config_entry.entry_id,
            device_info=self.system_device_info,
        )
        self._system_device_id = device.id

    @property
    def name(self):
        """The Integration instance name."""
        return self._name

    @name.setter
    def name(self, name):
        """Integration Instance name."""
        self._name = name

    async def async_disconnect(self) -> None:
        """Wait for a running poll to finish, then disconnect.

        Unloading the entry stops later polls but not a running one, which would
        reconnect between its reads, alongside the gateway of a reloaded entry.
        """
        async with self._poll_lock:
            await self._gateway.async_close()

    async def _async_update_data(self):
        """Update the status of all units."""
        async with self._poll_lock:
            try:
                async with asyncio.timeout(UPDATE_TIMEOUT):
                    await self._gateway.async_update()
            except TimeoutError as ex:
                # Cancelled mid request, so the connection state is unknown.
                # Drop it rather than reusing it on the next poll.
                await self._gateway.async_disconnect()
                raise UpdateFailed(
                    f"Timed out after {UPDATE_TIMEOUT} seconds polling the Daikin gateway"
                ) from ex
            except (ConnectionError, ModbusException) as ex:
                # A single clean warning and an automatic retry on the next poll.
                # Entities go unavailable until a poll reconnects successfully.
                raise UpdateFailed(
                    f"Error communicating with Daikin gateway: {ex}"
                ) from ex
            finally:
                # Close connection after each update to prevent timeouts
                await self._gateway.async_close()
        if self._gateway.skipped_unit_returned:
            # Discover the units again. Unloading waits for this poll to finish.
            _LOGGER.info("A unit that was skipped at startup is back, reloading")
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
