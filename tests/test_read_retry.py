"""A request that wasn't answered properly is repeated, up to REQUEST_RETRIES times.

A DTA116A51 now and then answers a read of input registers with the response to
a read of coils. The same read succeeds when sent again.
"""

import asyncio

from modbus_connection import (
    IllegalDataAddressError,
    ModbusConnectionError,
    ModbusDesyncError,
    ModbusTimeoutError,
)
import pytest

from d3net import gateway as gateway_module
from d3net.encoding import UnitHolding, UnitStatus
from d3net.gateway import D3netGateway


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(gateway_module, "RETRY_DELAY", 0)


@pytest.fixture
def gateway(fake_client):
    fake_client.set_input(2000, [1, 0x0202, 240, 0, 232, 0])
    return D3netGateway(fake_client)


@pytest.mark.parametrize("retries", [0, 1, 3])
def test_read_succeeds_on_the_last_retry(gateway, fake_client, monkeypatch, retries):
    monkeypatch.setattr(gateway_module, "REQUEST_RETRIES", retries)
    asyncio.run(fake_client._conn.connect())
    fake_client.wrong_reads = retries
    assert asyncio.run(gateway.async_read(UnitStatus)).power
    assert fake_client.reads == retries + 1
    # Each on a new connection
    assert fake_client.disconnects == retries


@pytest.mark.parametrize("retries", [0, 1, 3])
def test_read_that_is_always_wrong_fails(gateway, fake_client, monkeypatch, retries):
    monkeypatch.setattr(gateway_module, "REQUEST_RETRIES", retries)
    asyncio.run(fake_client._conn.connect())
    fake_client.wrong_reads = retries + 1
    with pytest.raises(ModbusDesyncError):
        asyncio.run(gateway.async_read(UnitStatus))
    assert fake_client.reads == retries + 1


def test_good_read_is_not_repeated(gateway, fake_client):
    asyncio.run(gateway.async_read(UnitStatus))
    assert fake_client.reads == 1
    assert fake_client.disconnects == 0


def test_lost_connection_is_made_again(gateway, fake_client):
    """A gateway may close a connection that stays open between polls."""
    asyncio.run(fake_client._conn.connect())
    fake_client.lost_reads = 1
    assert asyncio.run(gateway.async_read(UnitStatus)).power
    assert fake_client.reads == 2


def test_gateway_that_cannot_be_reached_is_not_tried_again(
    gateway, fake_client, monkeypatch
):
    attempts = []

    async def refuse():
        attempts.append(1)
        raise ModbusConnectionError("refused")

    monkeypatch.setattr(fake_client._conn, "_connect_client", refuse)
    with pytest.raises(ModbusConnectionError):
        asyncio.run(gateway.async_read(UnitStatus))
    assert len(attempts) == 1


def test_error_from_the_adapter_is_not_repeated(gateway, fake_client):
    fake_client.fail_read(2000, IllegalDataAddressError(), register_type="input")
    with pytest.raises(IllegalDataAddressError):
        asyncio.run(gateway.async_read(UnitStatus))
    assert fake_client.reads == 1


def test_write_is_repeated(gateway, fake_client, monkeypatch):
    asyncio.run(fake_client._conn.connect())
    write = fake_client.write_registers
    failures = [ModbusTimeoutError("simulated")]

    async def unanswered(address, values):
        await write(address, values)
        if failures:
            raise failures.pop()

    monkeypatch.setattr(fake_client, "write_registers", unanswered)
    holding = UnitHolding([0, 0, 0])
    holding.power = True
    asyncio.run(gateway.async_write(holding, 0))
    assert [values for _, _, values in fake_client.writes] == [[1, 0, 0]] * 2
    assert not holding.dirty


def test_request_after_a_cancelled_one_uses_a_new_connection(gateway, fake_client):
    """The response to the cancelled one could still arrive."""

    async def run():
        read = fake_client.read_input_registers
        fake_client.read_input_registers = lambda *_: asyncio.sleep(60)
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.01):
                await gateway.async_read(UnitStatus)
        fake_client.read_input_registers = read
        assert fake_client.disconnects == 0
        await gateway.async_read(UnitStatus)
        await gateway.async_read(UnitStatus)

    asyncio.run(run())
    assert fake_client.disconnects == 1


def test_endless_request_is_a_modbus_error(gateway, fake_client, monkeypatch):
    """The connection repeats a request answered with "busy" for up to a minute."""
    monkeypatch.setattr(gateway_module, "UPDATE_TIMEOUT", 0.01)
    monkeypatch.setattr(
        fake_client, "read_input_registers", lambda *_: asyncio.sleep(60)
    )
    with pytest.raises(ModbusTimeoutError):
        asyncio.run(gateway.async_read(UnitStatus))
