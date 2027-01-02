"""Polls log what changed, and raw registers have their own logger."""

import asyncio
import logging

from conftest import CAPABILITY, add_unit
from d3net.gateway import D3netGateway

INDEX = 17
# On, cooling, 24.0 setpoint, 23.2 room, fan speed auto
COOLING = [0x0001, 0x0202, 240, 0, 232, 0]
LOGGER = "d3net.gateway"
RAW = "d3net.gateway.raw"


def _poll(fake_client, caplog, registers, before=COOLING, capability=CAPABILITY):
    """Poll a unit once and return the changes and raw registers that are logged."""
    fake_client.set_input(0, [1, 0, 1 << INDEX - 16])
    add_unit(fake_client, INDEX, capability, before)
    gateway = D3netGateway(fake_client)
    asyncio.run(gateway.async_setup())
    add_unit(fake_client, INDEX, capability, registers)
    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger=LOGGER):
        asyncio.run(gateway.async_update())
    changes, raw = (
        [r.getMessage() for r in caplog.records if r.name == name]
        for name in (LOGGER, RAW)
    )
    return [message for message in changes if "changed:" in message], raw


def test_changes_are_logged_by_name(fake_client, caplog):
    changes, _ = _poll(fake_client, caplog, [0x5000, 0x0201, 215, 0, 232, 0])
    assert changes == [
        "2-01 changed: power on -> off, operating_mode COOL -> HEAT, "
        "fan_speed Auto -> High, temp_setpoint 24.0 -> 21.5"
    ]


def test_room_temperature_alone_is_not_logged(fake_client, caplog):
    changes, _ = _poll(fake_client, caplog, [*COOLING[:4], 240, 0])
    assert changes == []


def test_raw_registers_use_their_own_logger(fake_client, caplog):
    _, raw = _poll(fake_client, caplog, COOLING)
    assert raw[0].startswith("Read SystemStatus [")
    assert raw[1].startswith("Read 2-01 UnitStatus [")
    assert not any(
        "UnitStatus [" in r.getMessage() for r in caplog.records if r.name == LOGGER
    )


def test_raw_registers_can_be_turned_off(fake_client, caplog):
    with caplog.at_level(logging.INFO, logger=RAW):
        changes, raw = _poll(fake_client, caplog, [0x0000, *COOLING[1:]])
    assert raw == []
    assert changes == ["2-01 changed: power on -> off"]


def test_a_ventilation_unit_logs_its_rate(fake_client, caplog):
    changes, _ = _poll(
        fake_client,
        caplog,
        [0x7001, 0x0004, 0, 0, 0, 0],
        before=[0x3001, 0x0004, 0, 0, 0, 0],
        capability=[0, 0, 0],
    )
    assert changes == ["2-01 changed: ventilation_rate LOW -> HIGH"]
