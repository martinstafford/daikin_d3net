"""Writes are logged once they succeed, and failed requests name the unit."""

import asyncio
import logging

from modbus_connection import ModbusError, ServerDeviceFailureError
import pytest

from conftest import ON
from d3net import gateway as gateway_module
from d3net.encoding import SystemStatus, UnitHolding, UnitStatus
from d3net.gateway import D3netGateway

INDEX = 17
TARGET = "unit 2-01 (address 2051)"


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(gateway_module, "RETRY_DELAY", 0)


def _write(fake_client, caplog, change=True):
    holding = UnitHolding([0, 0, 0])
    holding.power = change
    with caplog.at_level(logging.DEBUG, logger="d3net.gateway"):
        asyncio.run(D3netGateway(fake_client).async_write(holding, INDEX))


def test_a_write_is_logged_after_it_succeeds(fake_client, caplog):
    _write(fake_client, caplog)
    (message,) = caplog.messages
    assert message.startswith(f"Wrote to {TARGET}: UnitHolding [ 0000000000000001 ")


def test_a_failed_write_is_not_logged_as_written(fake_client, caplog):
    fake_client.fail_writes = True
    with pytest.raises(ModbusError):
        _write(fake_client, caplog)
    assert caplog.messages == [f"Failed to write to {TARGET}: simulated write failure"]


def test_a_write_that_changes_nothing_is_not_logged(fake_client, caplog):
    _write(fake_client, caplog, change=False)
    assert caplog.messages == []


@pytest.mark.parametrize(
    ("registers", "index", "target"),
    [
        (UnitStatus, INDEX, "unit 2-01 (address 2102)"),
        (SystemStatus, 0, "address 0"),
    ],
)
def test_a_wrong_response_names_the_unit(fake_client, caplog, registers, index, target):
    asyncio.run(fake_client._conn.connect())
    fake_client.wrong_reads = gateway_module.REQUEST_RETRIES + 1
    with caplog.at_level(logging.DEBUG, logger="d3net.gateway"):
        with pytest.raises(ModbusError):
            asyncio.run(D3netGateway(fake_client).async_read(registers, index))
    assert caplog.messages == [
        f"Failed to read {target}, trying again: simulated wrong response",
        f"Failed to read {target}: simulated wrong response",
    ]


def test_an_error_from_the_adapter_names_the_unit(fake_client, caplog):
    fake_client.set_input(2102, ON)
    error = ServerDeviceFailureError(message="simulated error")
    fake_client.fail_read(2102, error, register_type="input")
    with caplog.at_level(logging.DEBUG, logger="d3net.gateway"):
        with pytest.raises(ServerDeviceFailureError):
            asyncio.run(D3netGateway(fake_client).async_read(UnitStatus, INDEX))
    assert caplog.messages == [
        "Failed to read unit 2-01 (address 2102): simulated error"
    ]
