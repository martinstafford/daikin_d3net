"""Home Assistant for the tests that need it. Import this after checking that it is there."""

import asyncio
from contextlib import asynccontextmanager
import importlib
import pathlib
from types import SimpleNamespace

from homeassistant import bootstrap, loader
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigEntries,
    ConfigEntryState,
)
from homeassistant.const import CONF_DEVICE, CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.daikin_d3net.const import (
    CONF_BAUDRATE,
    CONF_FRAMING,
    CONF_PROTOCOL,
    CONF_SLAVE,
    DOMAIN,
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
)
from custom_components.daikin_d3net.d3net.gateway import D3netGateway

ROOT = pathlib.Path(__file__).resolve().parents[1]
LANGUAGES = sorted(ROOT.glob("custom_components/daikin_d3net/translations/*.json"))

OLD = {
    CONF_HOST: "192.0.2.1",
    CONF_PORT: 502,
    CONF_SLAVE: 1,
    CONF_PROTOCOL: PROTOCOL_TCP,
}
NEW = {
    CONF_HOST: "192.0.2.2",
    CONF_PORT: 8899,
    CONF_SLAVE: 2,
    CONF_PROTOCOL: PROTOCOL_RTU_OVER_TCP,
}

SERIAL = {
    CONF_DEVICE: "/dev/serial/by-id/usb-FTDI_A10K",
    CONF_SLAVE: 1,
    CONF_BAUDRATE: "9600",
    CONF_FRAMING: "even_1",
}


@asynccontextmanager
async def home_assistant(config_dir):
    """Start enough of Home Assistant to set up config entries."""
    hass = HomeAssistant(str(config_dir))
    hass.config.skip_pip = True
    # It is only for listing serial ports, and would start the web server
    hass.config.components.add("usb")
    loader.async_setup(hass)
    hass.config_entries = ConfigEntries(hass, {})
    assert await bootstrap.async_load_base_functionality(hass)
    try:
        yield hass
    finally:
        await hass.async_stop(force=True)


async def submit_setup(hass, name, settings):
    """Submit the setup form."""
    flow = hass.config_entries.flow
    menu = await flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert menu["type"] is FlowResultType.MENU
    step = "serial" if CONF_DEVICE in settings else "network"
    form = await flow.async_configure(menu["flow_id"], {"next_step_id": step})
    return await submit(hass, form, {CONF_NAME: name, **settings})


async def add_entry(hass, name, settings):
    """Add an entry through the setup form."""
    result = await submit_setup(hass, name, settings)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.state is ConfigEntryState.LOADED
    return entry


async def open_form(hass, entry, kind="network"):
    """Open the reconfigure form."""
    flow = hass.config_entries.flow
    menu = await flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    assert menu["type"] is FlowResultType.MENU
    step = f"reconfigure_{kind}"
    form = await flow.async_configure(menu["flow_id"], {"next_step_id": step})
    assert form["type"] is FlowResultType.FORM
    assert form["step_id"] == step
    return form


async def submit(hass, form, settings):
    """Submit an open form."""
    result = await hass.config_entries.flow.async_configure(form["flow_id"], settings)
    await hass.async_block_till_done()
    return result


def registered(hass, entry):
    """Return the ids of the entry's entities and devices."""
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    return (
        {(entity.entity_id, entity.unique_id) for entity in entities},
        {device.id for device in devices},
    )


async def poll(hass, entry):
    """Poll the units of an entry, and wait for what that leads to."""
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def states(hass, entry):
    """Return the states of the entry's entities by unique id."""
    return {
        entity.unique_id: hass.states.get(entity.entity_id)
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


def stand_in(fake_client):
    """Return a stand-in coordinator for the units of a gateway."""
    gateway = D3netGateway(fake_client)
    asyncio.run(gateway.async_setup())
    asyncio.run(gateway.async_update())
    return SimpleNamespace(
        gateway=gateway,
        system_name="Daikin System",
        config_entry=SimpleNamespace(entry_id="abc"),
        system_device_info={"name": "Daikin System"},
        device_name=lambda unit: f"Daikin {unit.unit_id}",
        device_info=lambda unit: {"name": f"Daikin {unit.unit_id}"},
    )


def entities_of(platform, coordinator):
    """Return the entities that a platform adds."""
    module = importlib.import_module(f"custom_components.daikin_d3net.{platform}")
    entities = []
    entry = SimpleNamespace(runtime_data=coordinator)
    asyncio.run(module.async_setup_entry(None, entry, entities.extend))
    return entities
