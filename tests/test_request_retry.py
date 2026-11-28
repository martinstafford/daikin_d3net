"""Requests the gateway answers badly are repeated before giving up.

A DTA116A51 occasionally answers a good request with a modbus error, or with
a response that belongs to a different request. pymodbus hands both back as
if they were answers, so the gateway class has to check and repeat them.
"""

import asyncio

import pytest

from conftest import FC_READ_INPUT, FC_WRITE_REGISTERS, regs
from d3net import gateway as gateway_module
from d3net.encoding import UnitHolding, UnitStatus
from d3net.gateway import REQUEST_ATTEMPTS, D3netGateway

STATUS = (
    "0001000000000001 0100001000010010 0000000011110000 "
    "0000000000000000 0000000011101000 1000000000000000"
)
HOLDING = "0001000001100001 0000001000000010 0000000011110000"


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(gateway_module, "REQUEST_RETRY_DELAY", 0)


def _gateway(fake_client) -> D3netGateway:
    fake_client.set_input(2000, regs(STATUS))
    fake_client.set_holding(2000, regs(HOLDING))
    return D3netGateway(lambda: fake_client, 1)


def test_read_answered_with_another_response_type_is_repeated(fake_client):
    gateway = _gateway(fake_client)
    fake_client.queue_wrong_type()

    status = asyncio.run(gateway.async_read(UnitStatus, 0))

    assert status.power
    assert fake_client.requests == 2
    # The connection isn't trusted after a bad answer
    assert fake_client.closed == 1


def test_read_answered_with_a_modbus_error_is_repeated(fake_client):
    gateway = _gateway(fake_client)
    fake_client.queue_error(FC_READ_INPUT)

    status = asyncio.run(gateway.async_read(UnitStatus, 0))

    assert status.power
    assert fake_client.requests == 2


def test_read_answered_with_too_few_registers_is_repeated(fake_client):
    gateway = _gateway(fake_client)
    fake_client.queue_short(FC_READ_INPUT, [0, 0])

    status = asyncio.run(gateway.async_read(UnitStatus, 0))

    assert status.power
    assert fake_client.requests == 2


def test_read_gives_up_with_a_connection_error(fake_client):
    gateway = _gateway(fake_client)
    for _ in range(REQUEST_ATTEMPTS):
        fake_client.queue_wrong_type()

    with pytest.raises(ConnectionError):
        asyncio.run(gateway.async_read(UnitStatus, 0))

    assert fake_client.requests == REQUEST_ATTEMPTS


def test_write_answered_with_a_modbus_error_is_repeated(fake_client):
    gateway = _gateway(fake_client)
    holding = UnitHolding(regs(HOLDING))
    holding.power = False
    fake_client.queue_error(FC_WRITE_REGISTERS)

    asyncio.run(gateway.async_write(holding, 0))

    assert len(fake_client.writes) == 1
    assert not holding.dirty


def test_write_that_keeps_failing_stays_dirty(fake_client):
    gateway = _gateway(fake_client)
    holding = UnitHolding(regs(HOLDING))
    holding.power = False
    for _ in range(REQUEST_ATTEMPTS):
        fake_client.queue_error(FC_WRITE_REGISTERS)

    with pytest.raises(ConnectionError):
        asyncio.run(gateway.async_write(holding, 0))

    assert fake_client.writes == []
    assert holding.dirty
