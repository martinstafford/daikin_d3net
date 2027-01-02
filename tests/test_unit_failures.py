"""A unit the adapter can't give a valid answer for doesn't affect the others."""

import asyncio
import logging

from modbus_connection import (
    ModbusConnectionError,
    ModbusDesyncError,
    ModbusTimeoutError,
    ServerDeviceFailureError,
)
import pytest

from conftest import ON, add_unit, unit_bits
from d3net import gateway as gateway_module
from d3net.encoding import UnitError, UnitStatus
from d3net.gateway import D3netGateway

UNITS = (2, 7, 17)
OFF = [0, *ON[1:]]


@pytest.fixture
def broken(fake_client, monkeypatch):
    """Errors to answer reads of a unit's status with, by unit index."""
    monkeypatch.setattr(gateway_module, "RETRY_DELAY", 0)
    broken = {}
    read = fake_client.read_input_registers

    async def _read(address, count):
        for index, error in broken.items():
            if address == UnitStatus.address(index):
                raise error
        return await read(address, count)

    monkeypatch.setattr(fake_client, "read_input_registers", _read)
    return broken


@pytest.fixture
def gateway(fake_client, broken):
    """Return a gateway with units 1-02, 1-07 and 2-01, all on."""
    fake_client.set_input(0, [1, *unit_bits(UNITS)])
    for index in UNITS:
        add_unit(fake_client, index)
        fake_client.set_input(UnitError.address(index), [0, 0])
    gateway = D3netGateway(fake_client)
    asyncio.run(gateway.async_setup())
    return gateway


def _state(gateway):
    return {unit.unit_id: (unit.available, unit.status.power) for unit in gateway.units}


@pytest.mark.parametrize(
    "error", [ServerDeviceFailureError(), ModbusDesyncError("wrong response")]
)
def test_only_the_failing_unit_is_unavailable(
    gateway, fake_client, broken, caplog, error
):
    for index in UNITS:
        add_unit(fake_client, index, status=OFF)
    broken[7] = error
    with caplog.at_level(logging.INFO):
        asyncio.run(gateway.async_update())
        asyncio.run(gateway.async_update())
    # The others were read, including the one after the failure
    assert _state(gateway) == {
        "1-02": (True, False),
        "1-07": (False, True),
        "2-01": (True, False),
    }
    (message,) = caplog.messages
    assert message.startswith("Unit 1-07 is unavailable: ")

    caplog.clear()
    broken.clear()
    with caplog.at_level(logging.INFO):
        asyncio.run(gateway.async_update())
    assert _state(gateway)["1-07"] == (True, False)
    assert caplog.messages == ["Unit 1-07 is available again"]


def test_poll_fails_if_every_unit_fails(gateway, broken, caplog):
    broken.update(dict.fromkeys(UNITS, ServerDeviceFailureError()))
    with pytest.raises(ServerDeviceFailureError):
        asyncio.run(gateway.async_update())
    assert caplog.messages == []


@pytest.mark.parametrize(
    "error", [ModbusConnectionError("lost"), ModbusTimeoutError("no answer")]
)
def test_poll_fails_if_the_connection_does(gateway, broken, error):
    broken[7] = error
    with pytest.raises(type(error)):
        asyncio.run(gateway.async_update())


def test_no_units_is_not_a_failure(fake_client):
    fake_client.set_input(0, [1, *unit_bits([])])
    gateway = D3netGateway(fake_client)
    asyncio.run(gateway.async_setup())
    asyncio.run(gateway.async_update())
