"""The Daikin DIII-NET Modbus integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

from modbus_connection import ModbusError, ModbusSerialParams, ModbusTcpParams

from homeassistant.components.modbus import async_get_unit
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_DEVICE, CONF_HOST, CONF_NAME, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers.device_registry import DeviceEntry

from .const import (
    CONF_BAUDRATE,
    CONF_FILTER_RESET_TIME,
    CONF_REPORT_TIMEOUT,
    CONF_FRAMING,
    CONF_PROTOCOL,
    CONF_SLAVE,
    DOMAIN,
    FRAMINGS,
    PROTOCOL_TCP,
)
from .coordinator import D3netConfigEntry, D3netCoordinator
from .d3net.gateway import FILTER_RESET_TIME, REPORT_TIMEOUT, D3netGateway

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.FAN,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]


def modbus_params(config: Mapping[str, Any]) -> ModbusTcpParams | ModbusSerialParams:
    """Return how to connect with a set of connection settings."""
    if CONF_DEVICE in config:
        parity, stopbits = FRAMINGS[config[CONF_FRAMING]]
        return ModbusSerialParams(
            device=config[CONF_DEVICE],
            baudrate=config[CONF_BAUDRATE],
            parity=parity,
            stopbits=stopbits,
        )
    host, port = config[CONF_HOST], config[CONF_PORT]
    if config.get(CONF_PROTOCOL, PROTOCOL_TCP) == PROTOCOL_TCP:
        return ModbusTcpParams(host=host, port=port)
    # RTU over TCP is a serial line that is reached through a socket. The speed
    # only sets the gap between messages. This is the one Home Assistant uses for
    # the same link, which has to match to share it with other integrations.
    if ":" in host:
        host = f"[{host}]"
    return ModbusSerialParams(
        device=f"socket://{host}:{port}", framer="rtu", baudrate=115200
    )


async def async_setup_entry(hass: HomeAssistant, entry: D3netConfigEntry) -> bool:
    """Set up Daikin Modbus from a config entry."""
    _LOGGER.debug("Setup %s.%s", DOMAIN, entry.data[CONF_NAME])

    try:
        # Home Assistant closes the connection when the last entry using it unloads
        modbus = async_get_unit(
            hass, entry, modbus_params(entry.data), entry.data[CONF_SLAVE]
        )
        gateway = D3netGateway(
            modbus,
            entry.options.get(CONF_REPORT_TIMEOUT, REPORT_TIMEOUT),
            entry.options.get(CONF_FILTER_RESET_TIME, FILTER_RESET_TIME),
        )
        await gateway.async_setup()
    except (ModbusError, HomeAssistantError) as ex:
        raise ConfigEntryNotReady(str(ex)) from ex

    coordinator = D3netCoordinator(hass, gateway, entry)
    await coordinator.async_config_entry_first_refresh()
    coordinator.register_system_device()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: D3netConfigEntry) -> bool:
    """Unload Daikin Modbus entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: D3netConfigEntry, device: DeviceEntry
) -> bool:
    """Let the user delete the device of a unit that isn't there any more."""
    return entry.state is ConfigEntryState.LOADED and not entry.runtime_data.has_device(
        device
    )
