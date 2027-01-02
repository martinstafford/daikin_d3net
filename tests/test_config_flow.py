"""The setup, reconfigure and options forms. Needs Home Assistant."""

import asyncio
from contextlib import asynccontextmanager
import json
import pathlib
import sys

import pytest

pytest.importorskip("homeassistant")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from modbus_connection.mock import MockModbusConnection  # noqa: E402

from homeassistant import bootstrap, loader  # noqa: E402
from homeassistant.components.modbus import connection  # noqa: E402
from homeassistant.config_entries import (  # noqa: E402
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigEntries,
    ConfigEntryState,
)
from homeassistant.const import (  # noqa: E402
    CONF_DEVICE,
    CONF_HOST,
    CONF_NAME,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
)
from homeassistant.core import HomeAssistant  # noqa: E402
from homeassistant.data_entry_flow import FlowResultType, InvalidData  # noqa: E402
from homeassistant.helpers import (  # noqa: E402
    device_registry as dr,
    entity_registry as er,
)

from custom_components.daikin_d3net import config_flow, diagnostics  # noqa: E402
from custom_components.daikin_d3net.const import (  # noqa: E402
    CONF_BAUDRATE,
    CONF_FRAMING,
    CONF_PROTOCOL,
    CONF_SLAVE,
    DOMAIN,
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
)
from custom_components.daikin_d3net.d3net.encoding import (  # noqa: E402
    SystemStatus,
    UnitError,
    UnitStatus,
)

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


@pytest.fixture
def clients(monkeypatch, fake_client):
    """Connect to a gateway with unit 1-00, recording the connections made."""
    fake_client.set_input(0, [1, 1])
    fake_client.set_input(1000, [0xD517, 0x1220, 0x0E1C])
    fake_client.set_input(2000, [1, 0x0202, 240, 0, 232, 0])
    built = []

    class Connection(MockModbusConnection):
        def __init__(self, params):
            super().__init__()
            built.append(params)

        def for_unit(self, unit_id):
            return fake_client

    monkeypatch.setattr(connection, "ModbusConnection", Connection)
    return built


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


def test_setup_rejects_a_configured_adapter(tmp_path, clients):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            result = await submit_setup(hass, "Other", OLD)
            assert result["type"] is FlowResultType.FORM
            assert result["errors"] == {"base": "already_configured"}
            assert hass.config_entries.async_entries(DOMAIN) == [entry]

    asyncio.run(run())


def test_setup_adds_nothing_until_the_gateway_answers(tmp_path, clients, fake_client):
    async def run():
        async with home_assistant(tmp_path) as hass:
            # More wrong responses than the gateway retries
            fake_client.wrong_reads = 100
            form = await submit_setup(hass, "Daikin", OLD)
            assert form["type"] is FlowResultType.FORM
            assert form["errors"] == {"base": "cannot_connect"}
            assert not hass.config_entries.async_entries(DOMAIN)

            fake_client.wrong_reads = 0
            result = await submit(hass, form, {CONF_NAME: "Daikin", **OLD})
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert result["result"].state is ConfigEntryState.LOADED

    asyncio.run(run())


def test_form_shows_the_current_settings_without_the_name(tmp_path, clients):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", NEW)
            form = await open_form(hass, entry)
            return {
                str(key): key.description["suggested_value"]
                for key in form["data_schema"].schema
            }

    assert asyncio.run(run()) == NEW


def test_changes_the_settings_and_keeps_the_entities(tmp_path, clients):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            before = registered(hass, entry)
            assert all(before)
            clients.clear()

            result = await submit(hass, await open_form(hass, entry), NEW)

            assert result["type"] is FlowResultType.ABORT
            assert result["reason"] == "reconfigure_successful"
            assert entry.data == {CONF_NAME: "Daikin", **NEW}
            assert entry.title == "Daikin"
            assert entry.state is ConfigEntryState.LOADED
            assert registered(hass, entry) == before

    asyncio.run(run())
    # Once for the connection test and once for the reloaded entry
    assert [(c.device, c.framer) for c in clients] == [
        ("socket://192.0.2.2:8899", "rtu")
    ] * 2


def test_can_keep_the_host(tmp_path, clients):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            form = await open_form(hass, entry)
            result = await submit(hass, form, {**OLD, CONF_SLAVE: 3})
            assert result["reason"] == "reconfigure_successful"
            assert entry.data == {CONF_NAME: "Daikin", **OLD, CONF_SLAVE: 3}

    asyncio.run(run())


def test_rejects_the_adapter_of_another_entry(tmp_path, clients):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            await add_entry(hass, "Other", NEW)
            result = await submit(hass, await open_form(hass, entry), NEW)
            assert result["type"] is FlowResultType.FORM
            assert result["errors"] == {"base": "already_configured"}
            assert entry.data == {CONF_NAME: "Daikin", **OLD}

    asyncio.run(run())


def test_saves_nothing_until_the_gateway_answers(tmp_path, clients, fake_client):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            # More wrong responses than the gateway retries
            fake_client.wrong_reads = 100
            form = await submit(hass, await open_form(hass, entry), NEW)
            assert form["type"] is FlowResultType.FORM
            assert form["errors"] == {"base": "cannot_connect"}
            assert entry.data == {CONF_NAME: "Daikin", **OLD}

            fake_client.wrong_reads = 0
            result = await submit(hass, form, NEW)
            assert result["reason"] == "reconfigure_successful"
            assert entry.data == {CONF_NAME: "Daikin", **NEW}

    asyncio.run(run())


def test_reconfigure_during_a_poll_does_not_overlap(
    tmp_path, clients, shared_gateway, monkeypatch
):
    monkeypatch.setattr(connection, "ModbusConnection", shared_gateway.connect)

    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            form = await open_form(hass, entry)

            shared_gateway.hold = UnitStatus.ADDRESS
            poll = asyncio.create_task(entry.runtime_data.async_refresh())
            await shared_gateway.held.wait()
            built = len(shared_gateway.connections)
            submitting = asyncio.create_task(submit(hass, form, NEW))
            await asyncio.sleep(0.05)
            # The connection test is waiting for the read
            assert len(shared_gateway.connections) == built

            shared_gateway.release.set()
            result = await submitting
            await poll
            assert result["reason"] == "reconfigure_successful"
            assert entry.state is ConfigEntryState.LOADED

    asyncio.run(run())
    assert shared_gateway.overlaps == []


def test_reload_during_a_poll_does_not_overlap(
    tmp_path, clients, shared_gateway, monkeypatch, caplog
):
    monkeypatch.setattr(connection, "ModbusConnection", shared_gateway.connect)

    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            shared_gateway.hold = UnitStatus.ADDRESS
            poll = asyncio.create_task(entry.runtime_data.async_refresh())
            await shared_gateway.held.wait()
            reloading = asyncio.create_task(
                hass.config_entries.async_reload(entry.entry_id)
            )
            await asyncio.sleep(0.05)
            assert not reloading.done()
            shared_gateway.release.set()
            assert await reloading
            await poll
            assert entry.state is ConfigEntryState.LOADED

    asyncio.run(run())
    assert shared_gateway.overlaps == []
    # The poll finished normally
    assert "Error fetching" not in caplog.text


def test_connection_test_gives_up(tmp_path, clients, shared_gateway, monkeypatch):
    monkeypatch.setattr(connection, "ModbusConnection", shared_gateway.connect)
    monkeypatch.setattr(config_flow, "CONNECTION_TEST_TIMEOUT", 0.05)

    async def run():
        async with home_assistant(tmp_path) as hass:
            shared_gateway.hold = SystemStatus.ADDRESS
            form = await submit_setup(hass, "Daikin", OLD)
            assert form["errors"] == {"base": "cannot_connect"}

    asyncio.run(run())
    assert not any(client.connected for client in shared_gateway.connections)


def test_options_change_the_polling_interval(tmp_path, clients):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            assert entry.runtime_data.update_interval.total_seconds() == 10
            before = registered(hass, entry)

            options = hass.config_entries.options
            form = await options.async_init(entry.entry_id)
            assert form["step_id"] == "init"
            for interval in (4, 301):
                with pytest.raises(InvalidData):
                    await options.async_configure(
                        form["flow_id"], {CONF_SCAN_INTERVAL: interval}
                    )
            result = await options.async_configure(
                form["flow_id"], {CONF_SCAN_INTERVAL: 30.0}
            )
            await hass.async_block_till_done()
            assert result["type"] is FlowResultType.CREATE_ENTRY
            assert entry.state is ConfigEntryState.LOADED
            assert entry.runtime_data.update_interval.total_seconds() == 30
            assert registered(hass, entry) == before

            # The options survive a reconfigure
            await submit(hass, await open_form(hass, entry), NEW)
            assert entry.options == {CONF_SCAN_INTERVAL: 30}
            assert entry.runtime_data.update_interval.total_seconds() == 30

    asyncio.run(run())


def test_diagnostics_report_the_registers_without_the_address(
    tmp_path, clients, fake_client
):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            await entry.runtime_data.async_refresh()
            reads = fake_client.reads
            loaded = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            assert fake_client.reads == reads

            await hass.config_entries.async_unload(entry.entry_id)
            unloaded = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            return loaded, unloaded

    loaded, unloaded = asyncio.run(run())
    assert OLD[CONF_HOST] not in json.dumps([loaded, unloaded])
    assert loaded["entry"]["data"][CONF_PORT] == OLD[CONF_PORT]
    assert loaded["last_update_success"] is True
    (unit,) = loaded["units"]
    assert unit["unit_id"] == "1-00"
    assert unit["status"] == str(UnitStatus([1, 0x0202, 240, 0, 232, 0]))
    assert unit["holding"].startswith("UnitHolding [ ")
    assert unit["errors"] == str(UnitError([0, 0]))
    assert loaded["system"] == str(SystemStatus([1, 1, 0, 0, 0, 0, 0, 0, 0]))
    assert unloaded["state"] == "not_loaded"
    assert "units" not in unloaded


def states(hass, entry):
    """Return the states of the entry's entities by unique id."""
    return {
        entity.unique_id: hass.states.get(entity.entity_id)
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


def test_unit_problem_is_reported(tmp_path, clients, fake_client):
    # Error C7, sub code 5
    fake_client.set_input(UnitError.ADDRESS, [0x4337, 1 << 8 | 5])

    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            return states(hass, entry)

    found = asyncio.run(run())
    assert found["Daikin 1-00 Error Code"].state == "C7"
    assert found["Daikin 1-00 Error Description"].state == "c7"
    problem = found["Daikin 1-00 Problem"]
    assert problem.state == "on"
    assert problem.attributes["severity"] == "error"
    assert problem.attributes["sub_code"] == 5


def test_lost_unit_is_unavailable_and_says_why(tmp_path, clients, fake_client):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            fake_client.set_input(0, [1, 1, 0, 0, 0, 1])
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            lost = states(hass, entry)
            fake_client.set_input(0, [1, 1, 0, 0, 0, 0])
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            return lost, states(hass, entry)

    lost, back = asyncio.run(run())
    assert lost.pop("Daikin 1-00 Communication").state == "off"
    unit = {state.state for key, state in lost.items() if key.startswith("Daikin 1-00")}
    assert unit == {"unavailable"}
    assert back["Daikin 1-00 Communication"].state == "on"
    assert back["Daikin 1-00 Temperature"].state == "23.2"


def test_skipped_unit_is_added_when_it_returns(tmp_path, clients, fake_client):
    fake_client.set_input(0, [1, 0b11, 0, 0, 0, 0b10])
    fake_client.set_input(1003, [0xD517, 0x1220, 0x0E1C])
    fake_client.set_input(2006, [1, 0x0202, 240, 0, 232, 0])

    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            assert [u.unit_id for u in entry.runtime_data.gateway.units] == ["1-00"]
            fake_client.set_input(5, [0])
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            assert entry.state is ConfigEntryState.LOADED
            units = entry.runtime_data.gateway.units
            assert [u.unit_id for u in units] == ["1-00", "1-01"]
            assert "Daikin 1-01 Communication" in states(hass, entry)

    asyncio.run(run())


def test_setup_rejects_a_name_in_use(tmp_path, clients):
    """The unique ids of the second entry's entities would be taken."""

    async def run():
        async with home_assistant(tmp_path) as hass:
            await add_entry(hass, "Daikin", OLD)
            result = await submit_setup(hass, "Daikin", NEW)
            assert result["errors"] == {CONF_NAME: "name_exists"}

    asyncio.run(run())


def test_reconfigure_an_entry_with_the_host_as_its_unique_id(tmp_path, clients):
    """Entries had one before adapters could share a gateway."""

    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            hass.config_entries.async_update_entry(entry, unique_id=OLD[CONF_HOST])
            result = await submit(hass, await open_form(hass, entry), NEW)
            assert result["reason"] == "reconfigure_successful"
            assert entry.unique_id is None
            # Its old host is free for another entry
            await add_entry(hass, "Other", OLD)
            assert len(hass.config_entries.async_entries(DOMAIN)) == 2

    asyncio.run(run())


def test_adapters_behind_one_gateway_take_turns(
    tmp_path, clients, shared_gateway, monkeypatch
):
    monkeypatch.setattr(connection, "ModbusConnection", shared_gateway.connect)
    other = {**OLD, CONF_SLAVE: 2}

    async def run():
        async with home_assistant(tmp_path) as hass:
            first = await add_entry(hass, "Daikin", OLD)
            # Poll the first while the second is tested and set up
            polls = asyncio.create_task(_poll(first, 5))
            second = await add_entry(hass, "Other", other)
            await polls
            await asyncio.gather(_poll(first, 3), _poll(second, 3))
            for entry in (first, second):
                assert entry.state is ConfigEntryState.LOADED
                assert entry.runtime_data.last_update_success

            # The first had one for its test and one for its entry. The second
            # shares that one for both.
            assert len(shared_gateway.connections) == 2

            # The other keeps working without it
            await hass.config_entries.async_unload(first.entry_id)
            await _poll(second, 1)
            assert second.runtime_data.last_update_success
            await hass.config_entries.async_unload(second.entry_id)
            assert not shared_gateway.connections[-1].connected

    async def _poll(entry, times):
        for _ in range(times):
            await entry.runtime_data.async_refresh()

    asyncio.run(run())
    assert shared_gateway.overlaps == []


def test_another_port_of_a_gateway_is_tested_without_overlap(
    tmp_path, clients, shared_gateway, monkeypatch
):
    """It is a connection of its own, unlike another adapter on the same port."""
    monkeypatch.setattr(connection, "ModbusConnection", shared_gateway.connect)

    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            flow = config_flow.D3netConfigFlow()
            flow.hass = hass
            result = await asyncio.gather(
                flow._async_validate({**OLD, CONF_NAME: "Other", CONF_PORT: 503}),
                *(entry.runtime_data.async_refresh() for _ in range(3)),
            )
            assert result[0] == {}
            assert entry.runtime_data.last_update_success

    asyncio.run(run())
    assert len(shared_gateway.connections) == 3
    assert shared_gateway.overlaps == []


@pytest.mark.parametrize("protocol", [PROTOCOL_TCP, PROTOCOL_RTU_OVER_TCP])
def test_setup_and_command_over_a_real_connection(tmp_path, fake_client, protocol):
    """With Home Assistant's own connection, to a gateway on this computer."""
    from test_link import connected

    fake_client.set_input(0, [1, 1])
    fake_client.set_input(1000, [0xD517, 0x1220, 0x0E1C])
    fake_client.set_input(2000, [0, 0x0202, 240, 0, 232, 0])

    async def run():
        async with (
            connected(protocol == PROTOCOL_RTU_OVER_TCP) as (server, unused),
            home_assistant(tmp_path) as hass,
        ):
            server.input = fake_client.input
            host, port = unused._target.removeprefix("socket://").split(":")
            settings = {**OLD, CONF_HOST: host, CONF_PORT: int(port)}
            entry = await add_entry(
                hass, "Daikin", {**settings, CONF_PROTOCOL: protocol}
            )
            found = states(hass, entry)
            assert found["Daikin 1-00 Temperature"].state == "23.2"
            assert found["Daikin 1-00"].state == "off"
            server.writes.clear()
            await hass.services.async_call(
                "switch",
                "turn_on",
                {"entity_id": found["Daikin 1-00 Power"].entity_id},
                blocking=True,
            )
            assert [(a, values[0] & 1) for a, values in server.writes] == [(2000, 1)]
            assert states(hass, entry)["Daikin 1-00"].state == "cool"
            assert server.most_open == 1
            await hass.config_entries.async_unload(entry.entry_id)
            await asyncio.sleep(0.05)
            assert server.open == 0

    asyncio.run(run())


def test_serial_setup_uses_the_settings(tmp_path, clients):
    async def run():
        async with home_assistant(tmp_path) as hass:
            settings = {**SERIAL, CONF_BAUDRATE: "19200", CONF_FRAMING: "none_2"}
            entry = await add_entry(hass, "Daikin", settings)
            assert entry.data == {
                CONF_NAME: "Daikin",
                **settings,
                CONF_BAUDRATE: 19200,
            }
            form = await open_form(hass, entry, "serial")
            shown = {
                str(key): key.description["suggested_value"]
                for key in form["data_schema"].schema
            }
            assert shown == settings
            report = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
            assert "FTDI" not in json.dumps(report)

    asyncio.run(run())
    for params in clients:
        assert (params.device, params.framer) == (SERIAL[CONF_DEVICE], "rtu")
        assert (params.baudrate, params.parity, params.stopbits) == (19200, "N", 2)


@pytest.mark.parametrize(
    "change", [{CONF_SLAVE: 0}, {CONF_SLAVE: 16}, {CONF_BAUDRATE: "4800"}]
)
def test_serial_settings_the_adapter_does_not_have(tmp_path, clients, change):
    async def run():
        async with home_assistant(tmp_path) as hass:
            with pytest.raises(InvalidData):
                await submit_setup(hass, "Daikin", {**SERIAL, **change})

    asyncio.run(run())


def test_adapters_on_one_serial_port(tmp_path, clients):
    async def run():
        async with home_assistant(tmp_path) as hass:
            await add_entry(hass, "Daikin", SERIAL)
            result = await submit_setup(hass, "Other", SERIAL)
            assert result["errors"] == {"base": "already_configured"}
            # They are on the same line, so they have the same speed
            other = {**SERIAL, CONF_SLAVE: 2}
            result = await submit_setup(
                hass, "Other", {**other, CONF_BAUDRATE: "19200"}
            )
            assert result["errors"] == {"base": "device_in_use"}
            await add_entry(hass, "Other", other)

    asyncio.run(run())
    # One for the first test, and one that the entries share
    assert len(clients) == 2


def test_changes_from_a_gateway_to_serial_and_back(tmp_path, clients):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            before = registered(hass, entry)
            for kind, settings in (("serial", SERIAL), ("network", NEW)):
                form = await open_form(hass, entry, kind)
                result = await submit(hass, form, settings)
                assert result["reason"] == "reconfigure_successful"
                assert entry.state is ConfigEntryState.LOADED
                # Without the settings of the other kind
                assert entry.data.keys() == {CONF_NAME, *settings}
                assert registered(hass, entry) == before

    asyncio.run(run())


def test_changes_the_speed_of_the_port_it_has_open(tmp_path, clients, fake_client):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", SERIAL)
            faster = {**SERIAL, CONF_BAUDRATE: "19200"}
            fake_client.wrong_reads = 2
            form = await submit(hass, await open_form(hass, entry, "serial"), faster)
            assert form["errors"] == {"base": "cannot_connect"}
            # It goes back to the settings that it had
            assert entry.data[CONF_BAUDRATE] == 9600
            assert entry.state is ConfigEntryState.LOADED
            assert clients[-1].baudrate == 9600

            result = await submit(hass, form, faster)
            assert result["reason"] == "reconfigure_successful"
            assert entry.state is ConfigEntryState.LOADED
            assert clients[-1].baudrate == 19200

    asyncio.run(run())


@pytest.mark.skipif(sys.platform == "win32", reason="needs a virtual serial port")
def test_setup_over_a_real_serial_port(tmp_path, fake_client):
    from test_link import serial_port

    fake_client.set_input(0, [1, 1])
    fake_client.set_input(1000, [0xD517, 0x1220, 0x0E1C])
    fake_client.set_input(2000, [1, 0x0202, 240, 0, 232, 0])

    async def run():
        async with serial_port() as (server, device), home_assistant(tmp_path) as hass:
            server.input = fake_client.input
            # Linux refuses parity on a virtual port the second time it is opened
            settings = {**SERIAL, CONF_DEVICE: device, CONF_FRAMING: "none_1"}
            entry = await add_entry(hass, "Daikin", settings)
            assert states(hass, entry)["Daikin 1-00 Temperature"].state == "23.2"
            await entry.runtime_data.async_refresh()
            assert entry.runtime_data.last_update_success
            await hass.config_entries.async_unload(entry.entry_id)

    asyncio.run(run())


LANGUAGES = sorted(pathlib.Path(config_flow.__file__).parent.glob("translations/*"))


@pytest.mark.parametrize("path", LANGUAGES, ids=lambda path: path.stem)
def test_every_form_has_its_texts_in_every_language(path):
    texts = json.loads(path.read_text(encoding="utf-8"))
    steps = texts["config"]["step"]
    for menu, prefix in (("user", ""), ("reconfigure", "reconfigure_")):
        options = {f"{prefix}network", f"{prefix}serial"}
        assert set(steps[menu]["menu_options"]) == options
    for kind in ("network", "serial"):
        schema = getattr(config_flow, f"{kind.upper()}_SCHEMA").schema
        fields = {str(key) for key in schema}
        assert set(steps[f"reconfigure_{kind}"]["data"]) == fields
        # Says why the prefix isn't there
        assert steps[f"reconfigure_{kind}"]["description"]
        assert set(steps[kind]["data"]) == fields | {CONF_NAME}
    assert set(texts["selector"][CONF_FRAMING]["options"]) == set(config_flow.FRAMINGS)
    errors = {"already_configured", "cannot_connect", "device_in_use", "name_exists"}
    assert errors <= set(texts["config"]["error"])
