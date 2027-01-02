"""Config flow for Daikin DIII-NET Modbus integration."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import AsyncExitStack
import logging
from typing import Any

from modbus_connection import ModbusError
import voluptuous as vol

from homeassistant.components.modbus import async_get_temporary_unit
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import (
    CONF_DEVICE,
    CONF_HOST,
    CONF_NAME,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    SerialPortSelector,
)

from . import modbus_params
from .const import (
    BAUDRATES,
    CONF_BAUDRATE,
    CONF_FILTER_RESET_TIME,
    CONF_REPORT_TIMEOUT,
    CONF_FRAMING,
    CONF_PROTOCOL,
    CONF_SLAVE,
    CONF_UPDATE_TIMEOUT,
    CONNECTION_TEST_TIMEOUT,
    DEFAULT_NAME,
    DEFAULT_PORT,
    DEFAULT_SLAVE,
    DEFAULT_UPDATE_INTERVAL,
    DEFAULT_UPDATE_TIMEOUT,
    DOMAIN,
    FRAMINGS,
    MAX_FILTER_RESET_TIME,
    MAX_REPORT_TIMEOUT,
    MAX_UPDATE_INTERVAL,
    MAX_UPDATE_TIMEOUT,
    MIN_FILTER_RESET_TIME,
    MIN_REPORT_TIMEOUT,
    MIN_UPDATE_INTERVAL,
    MIN_UPDATE_TIMEOUT,
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
)
from .d3net.encoding import SystemStatus
from .d3net.gateway import FILTER_RESET_TIME, REPORT_TIMEOUT, D3netGateway

_LOGGER = logging.getLogger(__name__)

# The settings that tell one adapter from another. It doesn't report any serial
# number, and an address can change, so entries have no unique id.
ADAPTER_KEYS = (CONF_HOST, CONF_PORT, CONF_DEVICE, CONF_SLAVE)


def _slave_id(highest: int) -> vol.All:
    """Return the validator of a slave ID. 0 is for all the slaves on a line."""
    return vol.All(
        NumberSelector(
            NumberSelectorConfig(min=1, max=highest, mode=NumberSelectorMode.BOX)
        ),
        vol.Coerce(int),
    )


NETWORK_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PORT, default=DEFAULT_PORT): cv.port,
        # The highest address that modbus has, as a gateway could translate it
        vol.Optional(CONF_SLAVE, default=DEFAULT_SLAVE): _slave_id(247),
        vol.Optional(CONF_PROTOCOL, default=PROTOCOL_TCP): SelectSelector(
            SelectSelectorConfig(
                options=[
                    {"value": PROTOCOL_TCP, "label": "Modbus TCP"},
                    {"value": PROTOCOL_RTU_OVER_TCP, "label": "Modbus RTU over TCP"},
                ],
                mode=SelectSelectorMode.LIST,
            )
        ),
    }
)

SERIAL_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_DEVICE): SerialPortSelector(),
        # The switches on the adapter go up to this
        vol.Required(CONF_SLAVE, default=DEFAULT_SLAVE): _slave_id(15),
        vol.Required(CONF_BAUDRATE, default=str(BAUDRATES[0])): vol.All(
            SelectSelector(
                SelectSelectorConfig(
                    options=[
                        {"value": str(rate), "label": f"{rate} bps"}
                        for rate in BAUDRATES
                    ],
                    mode=SelectSelectorMode.LIST,
                )
            ),
            vol.Coerce(int),
        ),
        vol.Required(CONF_FRAMING, default=next(iter(FRAMINGS))): SelectSelector(
            SelectSelectorConfig(
                options=list(FRAMINGS),
                translation_key=CONF_FRAMING,
                mode=SelectSelectorMode.LIST,
            )
        ),
    }
)

NAME_SCHEMA = vol.Schema({vol.Optional(CONF_NAME, default=DEFAULT_NAME): str})


def _seconds(lowest: int, highest: int) -> vol.All:
    """Return the validator of a number of seconds."""
    return vol.All(
        NumberSelector(
            NumberSelectorConfig(
                min=lowest,
                max=highest,
                step=1,
                unit_of_measurement="s",
                mode=NumberSelectorMode.BOX,
            )
        ),
        vol.Coerce(int),
    )


OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_UPDATE_INTERVAL): _seconds(
            MIN_UPDATE_INTERVAL, MAX_UPDATE_INTERVAL
        ),
        vol.Required(CONF_REPORT_TIMEOUT, default=REPORT_TIMEOUT): _seconds(
            MIN_REPORT_TIMEOUT, MAX_REPORT_TIMEOUT
        ),
        vol.Required(CONF_FILTER_RESET_TIME, default=FILTER_RESET_TIME): _seconds(
            MIN_FILTER_RESET_TIME, MAX_FILTER_RESET_TIME
        ),
        vol.Required(CONF_UPDATE_TIMEOUT, default=DEFAULT_UPDATE_TIMEOUT): _seconds(
            MIN_UPDATE_TIMEOUT, MAX_UPDATE_TIMEOUT
        ),
    }
)


async def async_test_connection(
    hass: HomeAssistant, config: Mapping[str, Any]
) -> str | None:
    """Return the error if no Daikin adapter answers on these connection settings."""
    try:
        async with (
            asyncio.timeout(CONNECTION_TEST_TIMEOUT),
            async_get_temporary_unit(
                hass, modbus_params(config), config[CONF_SLAVE]
            ) as modbus,
        ):
            await D3netGateway(modbus).async_read(SystemStatus)
    except ModbusError as ex:
        _LOGGER.warning("Connection test failed: %s", ex)
        return "cannot_connect"
    except TimeoutError:
        _LOGGER.warning(
            "Connection test timed out after %s seconds", CONNECTION_TEST_TIMEOUT
        )
        return "cannot_connect"
    except HomeAssistantError as ex:
        _LOGGER.warning("Connection test failed: %s", ex)
        return "device_in_use"
    return None


class D3netConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Daikin DIII-NET Modbus."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> D3netOptionsFlow:
        """Return the options flow."""
        return D3netOptionsFlow()

    async def _async_validate(
        self, user_input: dict[str, Any], entry: ConfigEntry | None = None
    ) -> dict[str, str]:
        """Return the form errors for connection settings.

        entry is the one being reconfigured. Another entry can have the same
        host, for another adapter behind the same modbus gateway.
        """
        entries = self.hass.config_entries.async_entries(DOMAIN)
        others = [other for other in entries if other is not entry]
        if any(
            all(other.data.get(key) == user_input.get(key) for key in ADAPTER_KEYS)
            for other in others
        ):
            return {"base": "already_configured"}
        # The ids of devices and entities are built from the name
        if CONF_NAME in user_input and any(
            other.data[CONF_NAME] == user_input[CONF_NAME] for other in others
        ):
            return {CONF_NAME: "name_exists"}
        error = await self._async_test(user_input, entry)
        return {"base": error} if error else {}

    async def _async_test(
        self, user_input: dict[str, Any], entry: ConfigEntry | None
    ) -> str | None:
        """Test connection settings, and return the error if they don't work.

        The test makes another connection if the port or protocol is different.
        Some gateways mix up the responses of two, so keep the entries that
        could be using this one off it.
        """
        if entry is not None:
            old, new = modbus_params(entry.data), modbus_params(user_input)
            if old.endpoint == new.endpoint and old != new:
                return await self._async_test_unloaded(user_input, entry)

        host = user_input.get(CONF_HOST)
        async with AsyncExitStack() as paused:
            for loaded in self.hass.config_entries.async_entries(DOMAIN):
                if loaded.state is ConfigEntryState.LOADED and (
                    loaded is entry or (host and loaded.data.get(CONF_HOST) == host)
                ):
                    await paused.enter_async_context(
                        loaded.runtime_data.gateway.async_paused()
                    )
            return await async_test_connection(self.hass, user_input)

    async def _async_test_unloaded(
        self, user_input: dict[str, Any], entry: ConfigEntry
    ) -> str | None:
        """Test new settings for the serial port that an entry already uses.

        It can't be opened with other settings until every entry lets go of it.
        The others are for adapters on the same line, which have to use the same
        speed, parity and stop bits, so they get the new ones too.
        """
        endpoint = modbus_params(entry.data).endpoint
        sharing = [
            other
            for other in self.hass.config_entries.async_entries(DOMAIN)
            if modbus_params(other.data).endpoint == endpoint
        ]
        stopped: list[ConfigEntry] = []
        error: str | None = "cannot_connect"
        try:
            for other in sharing:
                if other.state in (
                    ConfigEntryState.LOADED,
                    ConfigEntryState.SETUP_RETRY,
                ):
                    stopped.append(other)
                    if not await self.hass.config_entries.async_unload(other.entry_id):
                        return error
            error = await async_test_connection(self.hass, user_input)
            if not error:
                # Saving the settings of this entry also loads it
                sharing.remove(entry)
                line = {key: user_input[key] for key in (CONF_BAUDRATE, CONF_FRAMING)}
                for other in sharing:
                    self.hass.config_entries.async_update_entry(
                        other, data={**other.data, **line}
                    )
        finally:
            for other in stopped:
                if other in sharing:
                    self.hass.config_entries.async_schedule_reload(other.entry_id)
        return error

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how the adapter is connected."""
        return self.async_show_menu(step_id="user", menu_options=["network", "serial"])

    async def async_step_network(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add an adapter behind a modbus gateway."""
        return await self._async_add("network", NETWORK_SCHEMA, user_input)

    async def async_step_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Add an adapter on a serial port."""
        return await self._async_add("serial", SERIAL_SCHEMA, user_input)

    async def _async_add(
        self, step_id: str, schema: vol.Schema, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Show the form for a new entry, or create it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_validate(user_input)
            if not errors:
                return self.async_create_entry(
                    title=user_input[CONF_NAME], data=user_input
                )
        return self._show_form(
            step_id, NAME_SCHEMA.extend(schema.schema), user_input, errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose how the adapter of an existing entry is connected now."""
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=["reconfigure_network", "reconfigure_serial"],
        )

    async def async_step_reconfigure_network(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Connect an existing entry through a modbus gateway."""
        return await self._async_reconfigure(
            "reconfigure_network", NETWORK_SCHEMA, user_input
        )

    async def async_step_reconfigure_serial(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Connect an existing entry through a serial port."""
        return await self._async_reconfigure(
            "reconfigure_serial", SERIAL_SCHEMA, user_input
        )

    async def _async_reconfigure(
        self, step_id: str, schema: vol.Schema, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Show the connection settings of an existing entry, or change them.

        The name isn't offered because the unique ids of the devices and
        entities are built from it, so changing it would orphan them.
        """
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            errors = await self._async_validate(user_input, entry)
            if not errors:
                # Entries used to have the host as their unique id. The data is
                # replaced, as the other kind of connection has other settings.
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=None,
                    data={CONF_NAME: entry.data[CONF_NAME], **user_input},
                )
        return self._show_form(step_id, schema, user_input or entry.data, errors)

    def _show_form(
        self,
        step_id: str,
        schema: vol.Schema,
        values: Mapping[str, Any] | None,
        errors: dict[str, str],
    ) -> ConfigFlowResult:
        """Show a form, filled in with the values it has."""
        values = dict(values or {})
        if CONF_BAUDRATE in values:
            # The options of a selector are text
            values[CONF_BAUDRATE] = str(values[CONF_BAUDRATE])
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, values),
            errors=errors,
        )


class D3netOptionsFlow(OptionsFlowWithReload):
    """Change how the integration behaves. The entry reloads if anything changed."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the options."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
