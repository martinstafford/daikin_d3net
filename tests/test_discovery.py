"""Discovery says which units it leaves out."""

import asyncio
import logging

from modbus_connection import ModbusError
import pytest

from conftest import add_unit, unit_bits
from d3net.gateway import D3netGateway, format_unit_id


def _discover(fake_client, caplog, connected, errors=()):
    """Run discovery and return the unit IDs found and the warnings logged."""
    fake_client.set_input(0, [1, *unit_bits(connected), *unit_bits(errors)])
    gateway = D3netGateway(fake_client)
    with caplog.at_level(logging.WARNING):
        asyncio.run(gateway.async_setup())
    return [unit.unit_id for unit in gateway.units], caplog.messages


@pytest.mark.parametrize(
    ("index", "unit_id"), [(0, "1-00"), (7, "1-07"), (16, "2-00"), (63, "4-15")]
)
def test_format_unit_id(index, unit_id):
    assert format_unit_id(index) == unit_id


def test_no_warning_when_every_unit_is_found(fake_client, caplog):
    units, warnings = _discover(fake_client, caplog, connected=[2, 17])
    assert units == ["1-02", "2-01"]
    assert warnings == []


def test_skipped_units_are_named(fake_client, caplog):
    units, warnings = _discover(
        fake_client, caplog, connected=[2, 7, 17], errors=[7, 17]
    )
    assert units == ["1-02"]
    assert len(warnings) == 1
    assert "1-07, 2-01" in warnings[0]


def test_error_flag_on_an_unconnected_unit_is_ignored(fake_client, caplog):
    units, warnings = _discover(fake_client, caplog, connected=[2], errors=[7])
    assert units == ["1-02"]
    assert warnings == []


def test_no_units_is_a_warning(fake_client, caplog):
    units, warnings = _discover(fake_client, caplog, connected=[])
    assert units == []
    assert warnings == ["Discovered no usable units on the Daikin gateway"]


def test_waits_for_the_adapter_to_start(fake_client):
    """Its registers aren't correct yet, so units would be missing."""
    fake_client.set_input(0, [0, 1])
    gateway = D3netGateway(fake_client)
    with pytest.raises(ModbusError, match="starting up"):
        asyncio.run(gateway.async_setup())
    fake_client.set_input(0, [1, 0b11])
    asyncio.run(gateway.async_setup())
    assert [unit.unit_id for unit in gateway.units] == ["1-00", "1-01"]


def test_new_unit_is_noticed_once_the_adapter_is_ready(fake_client):
    fake_client.set_input(0, [1, 0b1])
    add_unit(fake_client, 0)
    gateway = D3netGateway(fake_client)
    asyncio.run(gateway.async_setup())
    for system, found in (
        ([1, 0b01], False),
        # Restarting, when its registers aren't correct
        ([0, 0b11], False),
        ([1, 0b11], True),
        ([1, 0b11, 0, 0, 0, 0b10], False),
    ):
        fake_client.set_input(0, [*system, *[0] * (9 - len(system))])
        asyncio.run(gateway.async_update())
        assert gateway.new_unit_found is found
