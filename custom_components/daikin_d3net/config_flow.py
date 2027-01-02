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
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT, CONF_SCAN_INTERVAL
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from . import modbus_params
from .const import (
    CONF_PROTOCOL,
    CONF_SLAVE,
    CONNECTION_TEST_TIMEOUT,
    DEFAULT_NAME,
    DEFAULT_PORT,
    DEFAULT_SLAVE,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    MAX_UPDATE_INTERVAL,
    MIN_UPDATE_INTERVAL,
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
)
from .d3net.encoding import SystemStatus
from .d3net.gateway import D3netGateway

_LOGGER = logging.getLogger(__name__)

# The settings that tell one adapter from another. It doesn't report any serial
# number, and an address can change, so entries have no unique id.
ADAPTER_KEYS = (CONF_HOST, CONF_PORT, CONF_SLAVE)

CONNECTION_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_PORT, default=DEFAULT_PORT): int,
        vol.Optional(CONF_SLAVE, default=DEFAULT_SLAVE): int,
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

STEP_USER_DATA_SCHEMA = vol.Schema(
    {vol.Optional(CONF_NAME, default=DEFAULT_NAME): str}
).extend(CONNECTION_SCHEMA.schema)

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_SCAN_INTERVAL, default=DEFAULT_UPDATE_INTERVAL): vol.All(
            NumberSelector(
                NumberSelectorConfig(
                    min=MIN_UPDATE_INTERVAL,
                    max=MAX_UPDATE_INTERVAL,
                    step=1,
                    unit_of_measurement="s",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Coerce(int),
        ),
    }
)


async def async_can_connect(hass: HomeAssistant, config: Mapping[str, Any]) -> bool:
    """Return True if a Daikin gateway answers on these connection settings."""
    try:
        async with (
            asyncio.timeout(CONNECTION_TEST_TIMEOUT),
            async_get_temporary_unit(
                hass, modbus_params(config), config[CONF_SLAVE]
            ) as modbus,
        ):
            await D3netGateway(modbus).async_read(SystemStatus)
    except (ModbusError, HomeAssistantError) as ex:
        _LOGGER.warning("Connection test failed: %s", ex)
        return False
    except TimeoutError:
        _LOGGER.warning(
            "Connection test timed out after %s seconds", CONNECTION_TEST_TIMEOUT
        )
        return False
    return True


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
        # The test makes another connection if the port or protocol is different.
        # Some gateways mix up the responses of two, so keep the entries that
        # could be using this one off it.
        async with AsyncExitStack() as paused:
            for loaded in entries:
                if loaded.state is ConfigEntryState.LOADED and (
                    loaded is entry or loaded.data[CONF_HOST] == user_input[CONF_HOST]
                ):
                    await paused.enter_async_context(
                        loaded.runtime_data.gateway.async_paused()
                    )
            if not await async_can_connect(self.hass, user_input):
                return {"base": "cannot_connect"}
        return {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_validate(user_input)
            if not errors:
                return self.async_create_entry(
                    title=user_input[CONF_NAME], data=user_input
                )

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the connection settings of an existing entry.

        The name isn't offered because the unique ids of the devices and
        entities are built from it, so changing it would orphan them.
        """
        errors: dict[str, str] = {}
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            errors = await self._async_validate(user_input, entry)
            if not errors:
                # Entries used to have the host as their unique id
                return self.async_update_reload_and_abort(
                    entry, unique_id=None, data_updates=user_input
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                CONNECTION_SCHEMA, user_input or entry.data
            ),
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
