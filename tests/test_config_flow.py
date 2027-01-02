"""The setup, reconfigure and options forms. Needs Home Assistant."""

import asyncio
import json
import sys

import pytest

pytest.importorskip("homeassistant")

from homeassistant.components.modbus import connection  # noqa: E402
from homeassistant.config_entries import ConfigEntryState  # noqa: E402
from homeassistant.const import (  # noqa: E402
    CONF_DEVICE,
    CONF_HOST,
    CONF_NAME,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
)
from homeassistant.data_entry_flow import FlowResultType, InvalidData  # noqa: E402
from homeassistant.helpers import device_registry as dr  # noqa: E402

from conftest import ON, add_unit  # noqa: E402
from custom_components.daikin_d3net import (  # noqa: E402
    async_remove_config_entry_device,
    config_flow,
    diagnostics,
)
from custom_components.daikin_d3net.const import (  # noqa: E402
    CONF_BAUDRATE,
    CONF_FILTER_RESET_TIME,
    CONF_REPORT_TIMEOUT,
    CONF_FRAMING,
    CONF_PROTOCOL,
    CONF_SLAVE,
    CONF_UPDATE_TIMEOUT,
    DOMAIN,
    PROTOCOL_RTU_OVER_TCP,
    PROTOCOL_TCP,
)
from custom_components.daikin_d3net.d3net.encoding import (  # noqa: E402
    SystemStatus,
    UnitError,
    UnitStatus,
)
from ha_helpers import (  # noqa: E402
    LANGUAGES,
    NEW,
    OLD,
    SERIAL,
    add_entry,
    home_assistant,
    open_form,
    poll,
    registered,
    states,
    submit,
    submit_setup,
)
from modbus_server import connected, serial_port  # noqa: E402


def test_setup_rejects_a_configured_adapter(in_hass, clients):
    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        result = await submit_setup(hass, "Other", OLD)
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "already_configured"}
        assert hass.config_entries.async_entries(DOMAIN) == [entry]

    in_hass(run)


def test_setup_adds_nothing_until_the_gateway_answers(in_hass, clients, fake_client):
    async def run(hass):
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

    in_hass(run)


def test_form_shows_the_current_settings_without_the_name(in_hass, clients):
    async def run(hass):
        entry = await add_entry(hass, "Daikin", NEW)
        form = await open_form(hass, entry)
        return {
            str(key): key.description["suggested_value"]
            for key in form["data_schema"].schema
        }

    assert in_hass(run) == NEW


def test_changes_the_settings_and_keeps_the_entities(in_hass, clients):
    async def run(hass):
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

    in_hass(run)
    # Once for the connection test and once for the reloaded entry
    assert [(c.device, c.framer) for c in clients] == [
        ("socket://192.0.2.2:8899", "rtu")
    ] * 2


def test_can_keep_the_host(in_hass, clients):
    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        form = await open_form(hass, entry)
        result = await submit(hass, form, {**OLD, CONF_SLAVE: 3})
        assert result["reason"] == "reconfigure_successful"
        assert entry.data == {CONF_NAME: "Daikin", **OLD, CONF_SLAVE: 3}

    in_hass(run)


def test_rejects_the_adapter_of_another_entry(in_hass, clients):
    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        await add_entry(hass, "Other", NEW)
        result = await submit(hass, await open_form(hass, entry), NEW)
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "already_configured"}
        assert entry.data == {CONF_NAME: "Daikin", **OLD}

    in_hass(run)


def test_saves_nothing_until_the_gateway_answers(in_hass, clients, fake_client):
    async def run(hass):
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

    in_hass(run)


def test_reconfigure_during_a_poll_does_not_overlap(
    in_hass, clients, shared_gateway, monkeypatch
):
    monkeypatch.setattr(connection, "ModbusConnection", shared_gateway.connect)

    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        form = await open_form(hass, entry)

        shared_gateway.hold = UnitStatus.ADDRESS
        polling = asyncio.create_task(entry.runtime_data.async_refresh())
        await shared_gateway.held.wait()
        built = len(shared_gateway.connections)
        submitting = asyncio.create_task(submit(hass, form, NEW))
        await asyncio.sleep(0.05)
        # The connection test is waiting for the read
        assert len(shared_gateway.connections) == built

        shared_gateway.release.set()
        result = await submitting
        await polling
        assert result["reason"] == "reconfigure_successful"
        assert entry.state is ConfigEntryState.LOADED

    in_hass(run)
    assert shared_gateway.overlaps == []


def test_reload_during_a_poll_does_not_overlap(
    in_hass, clients, shared_gateway, monkeypatch, caplog
):
    monkeypatch.setattr(connection, "ModbusConnection", shared_gateway.connect)

    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        shared_gateway.hold = UnitStatus.ADDRESS
        polling = asyncio.create_task(entry.runtime_data.async_refresh())
        await shared_gateway.held.wait()
        reloading = asyncio.create_task(
            hass.config_entries.async_reload(entry.entry_id)
        )
        await asyncio.sleep(0.05)
        assert not reloading.done()
        shared_gateway.release.set()
        assert await reloading
        await polling
        assert entry.state is ConfigEntryState.LOADED

    in_hass(run)
    assert shared_gateway.overlaps == []
    # The poll finished normally
    assert "Error fetching" not in caplog.text


def test_connection_test_gives_up(in_hass, clients, shared_gateway, monkeypatch):
    monkeypatch.setattr(connection, "ModbusConnection", shared_gateway.connect)
    monkeypatch.setattr(config_flow, "CONNECTION_TEST_TIMEOUT", 0.05)

    async def run(hass):
        shared_gateway.hold = SystemStatus.ADDRESS
        form = await submit_setup(hass, "Daikin", OLD)
        assert form["errors"] == {"base": "cannot_connect"}

    in_hass(run)
    assert not any(client.connected for client in shared_gateway.connections)


def test_options_change_the_timing(in_hass, clients):
    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        assert entry.runtime_data.update_interval.total_seconds() == 10
        assert entry.runtime_data.gateway.report_timeout == 75
        assert entry.runtime_data.gateway.filter_reset_time == 30
        before = registered(hass, entry)

        options = hass.config_entries.options
        form = await options.async_init(entry.entry_id)
        assert form["step_id"] == "init"
        for key, *wrong in (
            (CONF_SCAN_INTERVAL, 4, 301),
            (CONF_REPORT_TIMEOUT, 14, 121),
            (CONF_FILTER_RESET_TIME, 4, 121),
            (CONF_UPDATE_TIMEOUT, 29, 301),
        ):
            for value in wrong:
                with pytest.raises(InvalidData):
                    await options.async_configure(form["flow_id"], {key: value})
        result = await options.async_configure(
            form["flow_id"],
            {
                CONF_SCAN_INTERVAL: 30.0,
                CONF_REPORT_TIMEOUT: 60.0,
                CONF_FILTER_RESET_TIME: 50.0,
            },
        )
        await hass.async_block_till_done()
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.state is ConfigEntryState.LOADED
        assert entry.runtime_data.update_interval.total_seconds() == 30
        assert entry.runtime_data.gateway.report_timeout == 60
        assert entry.runtime_data.gateway.filter_reset_time == 50
        assert registered(hass, entry) == before

        # The options survive a reconfigure
        await submit(hass, await open_form(hass, entry), NEW)
        assert entry.options == {
            CONF_SCAN_INTERVAL: 30,
            CONF_REPORT_TIMEOUT: 60,
            CONF_FILTER_RESET_TIME: 50,
            CONF_UPDATE_TIMEOUT: 30,
        }
        assert entry.runtime_data.update_interval.total_seconds() == 30
        assert entry.runtime_data.gateway.report_timeout == 60
        assert entry.runtime_data.gateway.filter_reset_time == 50

    in_hass(run)


def test_poll_stops_at_the_time_limit_of_the_options(
    in_hass, clients, fake_client, monkeypatch
):
    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        # Shorter than the form allows, to keep the test short
        hass.config_entries.async_update_entry(
            entry, options={CONF_UPDATE_TIMEOUT: 0.05}
        )
        await hass.config_entries.async_reload(entry.entry_id)
        assert entry.state is ConfigEntryState.LOADED

        monkeypatch.setattr(
            fake_client, "read_input_registers", lambda *_: asyncio.sleep(60)
        )
        async with asyncio.timeout(5):
            await poll(hass, entry)
        assert not entry.runtime_data.last_update_success
        assert "after 0.05 seconds" in str(entry.runtime_data.last_exception)

    in_hass(run)


def test_diagnostics_report_the_registers_without_the_address(
    in_hass, clients, fake_client
):
    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        await entry.runtime_data.async_refresh()
        reads = fake_client.reads
        loaded = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        assert fake_client.reads == reads

        await hass.config_entries.async_unload(entry.entry_id)
        unloaded = await diagnostics.async_get_config_entry_diagnostics(hass, entry)
        return loaded, unloaded

    loaded, unloaded = in_hass(run)
    assert OLD[CONF_HOST] not in json.dumps([loaded, unloaded])
    assert loaded["entry"]["data"][CONF_PORT] == OLD[CONF_PORT]
    assert loaded["last_update_success"] is True
    (unit,) = loaded["units"]
    assert unit["unit_id"] == "1-00"
    assert unit["status"] == str(UnitStatus(list(ON)))
    assert unit["holding"].startswith("UnitHolding [ ")
    assert unit["errors"] == str(UnitError([0, 0]))
    assert loaded["system"] == str(SystemStatus([1, 1, 0, 0, 0, 0, 0, 0, 0]))
    assert unloaded["state"] == "not_loaded"
    assert "units" not in unloaded


def test_unit_problem_is_reported(in_hass, clients, fake_client):
    # Error C7, sub code 5
    fake_client.set_input(UnitError.ADDRESS, [0x4337, 1 << 8 | 5])

    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        await poll(hass, entry)
        return states(hass, entry)

    found = in_hass(run)
    assert found["Daikin 1-00 Error Code"].state == "C7"
    assert found["Daikin 1-00 Error Description"].state == "c7"
    problem = found["Daikin 1-00 Problem"]
    assert problem.state == "on"
    assert problem.attributes["severity"] == "error"
    assert problem.attributes["sub_code"] == 5


def test_lost_unit_is_unavailable_and_says_why(in_hass, clients, fake_client):
    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        fake_client.set_input(0, [1, 1, 0, 0, 0, 1])
        await poll(hass, entry)
        lost = states(hass, entry)
        fake_client.set_input(0, [1, 1, 0, 0, 0, 0])
        await poll(hass, entry)
        return lost, states(hass, entry)

    lost, back = in_hass(run)
    assert lost.pop("Daikin 1-00 Communication").state == "off"
    unit = {state.state for key, state in lost.items() if key.startswith("Daikin 1-00")}
    assert unit == {"unavailable"}
    assert back["Daikin 1-00 Communication"].state == "on"
    assert back["Daikin 1-00 Temperature"].state == "23.2"


def test_skipped_unit_is_added_when_it_returns(in_hass, clients, fake_client):
    fake_client.set_input(0, [1, 0b11, 0, 0, 0, 0b10])
    add_unit(fake_client, 1)

    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        assert [u.unit_id for u in entry.runtime_data.gateway.units] == ["1-00"]
        fake_client.set_input(5, [0])
        await poll(hass, entry)
        assert entry.state is ConfigEntryState.LOADED
        units = entry.runtime_data.gateway.units
        assert [u.unit_id for u in units] == ["1-00", "1-01"]
        assert "Daikin 1-01 Communication" in states(hass, entry)

    in_hass(run)


def test_new_unit_is_added_and_a_removed_one_can_be_deleted(with_entry, fake_client):
    async def run(hass, entry):
        def device(name):
            devices = dr.async_entries_for_config_entry(
                dr.async_get(hass), entry.entry_id
            )
            return next((device for device in devices if device.name == name), None)

        async def can_delete(name):
            return await async_remove_config_entry_device(hass, entry, device(name))

        assert device("Daikin 1-01") is None
        add_unit(fake_client, 1)
        fake_client.set_input(1, [0b11])
        await poll(hass, entry)
        assert entry.state is ConfigEntryState.LOADED
        assert states(hass, entry)["Daikin 1-01"].state == "cool"
        for name in ("Daikin System", "Daikin 1-00", "Daikin 1-01"):
            assert not await can_delete(name)

        fake_client.set_input(1, [0b01])
        await hass.config_entries.async_reload(entry.entry_id)
        assert await can_delete("Daikin 1-01")
        assert not await can_delete("Daikin 1-00")
        await hass.config_entries.async_unload(entry.entry_id)
        assert not await can_delete("Daikin 1-01")

    with_entry(run)


def test_setup_rejects_a_name_in_use(in_hass, clients):
    """The unique ids of the second entry's entities would be taken."""

    async def run(hass):
        await add_entry(hass, "Daikin", OLD)
        result = await submit_setup(hass, "Daikin", NEW)
        assert result["errors"] == {CONF_NAME: "name_exists"}

    in_hass(run)


def test_reconfigure_an_entry_with_the_host_as_its_unique_id(in_hass, clients):
    """Entries had one before adapters could share a gateway."""

    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        hass.config_entries.async_update_entry(entry, unique_id=OLD[CONF_HOST])
        result = await submit(hass, await open_form(hass, entry), NEW)
        assert result["reason"] == "reconfigure_successful"
        assert entry.unique_id is None
        # Its old host is free for another entry
        await add_entry(hass, "Other", OLD)
        assert len(hass.config_entries.async_entries(DOMAIN)) == 2

    in_hass(run)


def test_adapters_behind_one_gateway_take_turns(
    in_hass, clients, shared_gateway, monkeypatch
):
    monkeypatch.setattr(connection, "ModbusConnection", shared_gateway.connect)
    other = {**OLD, CONF_SLAVE: 2}

    async def run(hass):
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

    in_hass(run)
    assert shared_gateway.overlaps == []


def test_another_port_of_a_gateway_is_tested_without_overlap(
    in_hass, clients, shared_gateway, monkeypatch
):
    """It is a connection of its own, unlike another adapter on the same port."""
    monkeypatch.setattr(connection, "ModbusConnection", shared_gateway.connect)

    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        flow = config_flow.D3netConfigFlow()
        flow.hass = hass
        result = await asyncio.gather(
            flow._async_validate({**OLD, CONF_NAME: "Other", CONF_PORT: 503}),
            *(entry.runtime_data.async_refresh() for _ in range(3)),
        )
        assert result[0] == {}
        assert entry.runtime_data.last_update_success

    in_hass(run)
    assert len(shared_gateway.connections) == 3
    assert shared_gateway.overlaps == []


@pytest.mark.parametrize("protocol", [PROTOCOL_TCP, PROTOCOL_RTU_OVER_TCP])
def test_setup_and_command_over_a_real_connection(tmp_path, fake_client, protocol):
    """With Home Assistant's own connection, to a gateway on this computer."""
    fake_client.set_input(0, [1, 1])
    add_unit(fake_client, 0, status=[0, *ON[1:]])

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


def test_serial_setup_uses_the_settings(in_hass, clients):
    async def run(hass):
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

    in_hass(run)
    for params in clients:
        assert (params.device, params.framer) == (SERIAL[CONF_DEVICE], "rtu")
        assert (params.baudrate, params.parity, params.stopbits) == (19200, "N", 2)


@pytest.mark.parametrize(
    ("settings", "change"),
    [
        (OLD, {CONF_SLAVE: 0}),
        (OLD, {CONF_SLAVE: 248}),
        (OLD, {CONF_PORT: 0}),
        (OLD, {CONF_PORT: 65536}),
        (SERIAL, {CONF_SLAVE: 0}),
        (SERIAL, {CONF_SLAVE: 16}),
        (SERIAL, {CONF_BAUDRATE: "4800"}),
    ],
)
def test_settings_that_cannot_be_right(in_hass, clients, settings, change):
    async def run(hass):
        with pytest.raises(InvalidData):
            await submit_setup(hass, "Daikin", {**settings, **change})

    in_hass(run)


def test_adapters_on_one_serial_port(in_hass, clients):
    async def run(hass):
        await add_entry(hass, "Daikin", SERIAL)
        result = await submit_setup(hass, "Other", SERIAL)
        assert result["errors"] == {"base": "already_configured"}
        # They are on the same line, so they have the same speed
        other = {**SERIAL, CONF_SLAVE: 2}
        result = await submit_setup(hass, "Other", {**other, CONF_BAUDRATE: "19200"})
        assert result["errors"] == {"base": "device_in_use"}
        await add_entry(hass, "Other", other)

    in_hass(run)
    # One for the first test, and one that the entries share
    assert len(clients) == 2


def test_changes_from_a_gateway_to_serial_and_back(in_hass, clients):
    async def run(hass):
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

    in_hass(run)


def test_changes_the_speed_of_the_port_it_has_open(in_hass, clients, fake_client):
    async def run(hass):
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

    in_hass(run)


@pytest.mark.parametrize("answers", [True, False])
def test_changes_the_speed_of_every_adapter_on_the_port(
    in_hass, clients, fake_client, answers
):
    async def run(hass):
        first = await add_entry(hass, "Daikin", SERIAL)
        second = await add_entry(hass, "Other", {**SERIAL, CONF_SLAVE: 2})
        elsewhere = await add_entry(hass, "Elsewhere", OLD)
        if not answers:
            fake_client.wrong_reads = 2
        form = await open_form(hass, first, "serial")
        changed = {**SERIAL, CONF_BAUDRATE: "19200", CONF_FRAMING: "odd_1"}
        result = await submit(hass, form, changed)
        if answers:
            assert result["reason"] == "reconfigure_successful"
        else:
            assert result["errors"] == {"base": "cannot_connect"}
        line = (19200, "odd_1") if answers else (9600, "even_1")
        for slave, entry in enumerate((first, second), 1):
            assert entry.state is ConfigEntryState.LOADED
            assert entry.data[CONF_SLAVE] == slave
            assert (entry.data[CONF_BAUDRATE], entry.data[CONF_FRAMING]) == line
        assert elsewhere.data == {CONF_NAME: "Elsewhere", **OLD}
        assert clients[-1].baudrate == line[0]

    in_hass(run)


@pytest.mark.skipif(sys.platform == "win32", reason="needs a virtual serial port")
def test_setup_over_a_real_serial_port(tmp_path, fake_client):
    fake_client.set_input(0, [1, 1])
    add_unit(fake_client, 0)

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
    fields = {str(key) for key in config_flow.OPTIONS_SCHEMA.schema}
    for part in ("data", "data_description"):
        assert set(texts["options"]["step"]["init"][part]) == fields
    assert set(texts["selector"][CONF_FRAMING]["options"]) == set(config_flow.FRAMINGS)
    errors = {"already_configured", "cannot_connect", "device_in_use", "name_exists"}
    assert errors <= set(texts["config"]["error"])
