"""A read answered with the wrong response is repeated, up to READ_RETRIES times.

A DTA116A51 now and then answers a read of input registers with a response
that pymodbus decodes as one to a read of coils, so it has no registers:

    ReadCoilsResponse(dev_id=1, transaction_id=9, address=0, count=0,
                      bits=[...], registers=[], status=1)

isError() is False for it. The same read succeeds when sent again.
"""

import asyncio

import pytest

from conftest import regs
from d3net import gateway as gateway_module
from d3net.encoding import UnitStatus
from d3net.gateway import D3netGateway

STATUS_ON = (
    "0001000000000001 0100001000010010 0000000011110000 "
    "0000000000000000 0000000011101000 1000000000000000"
)
HOLDING_ON = "0001000001100001 0000001000000010 0000000011110000"


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(gateway_module, "READ_RETRY_DELAY", 0)


class _Clients:
    """Client factory that counts the clients it is asked for."""

    def __init__(self, fake_client):
        self.fake_client = fake_client
        self.built = 0

    def __call__(self):
        self.built += 1
        return self.fake_client


def _gateway(fake_client) -> tuple[D3netGateway, _Clients]:
    fake_client.set_input(2000, regs(STATUS_ON))
    fake_client.set_holding(2000, regs(HOLDING_ON))
    clients = _Clients(fake_client)
    return D3netGateway(clients, 1), clients


def test_read_answered_without_registers_is_repeated_on_a_new_connection(fake_client):
    gateway, clients = _gateway(fake_client)
    fake_client.empty_reads = 1

    status = asyncio.run(gateway.async_read(UnitStatus, 0))

    assert status.power
    assert fake_client.reads == 2
    assert clients.built == 2


@pytest.mark.parametrize("retries", [0, 1, 3])
def test_read_succeeds_on_the_last_retry(fake_client, monkeypatch, retries):
    monkeypatch.setattr(gateway_module, "READ_RETRIES", retries)
    gateway, clients = _gateway(fake_client)
    fake_client.empty_reads = retries

    status = asyncio.run(gateway.async_read(UnitStatus, 0))

    assert status.power
    assert fake_client.reads == retries + 1
    assert clients.built == retries + 1


@pytest.mark.parametrize("retries", [0, 1, 3])
def test_read_that_is_always_wrong_is_a_connection_error(
    fake_client, monkeypatch, retries
):
    monkeypatch.setattr(gateway_module, "READ_RETRIES", retries)
    gateway, _ = _gateway(fake_client)
    fake_client.empty_reads = retries + 1

    # Not the decoder's ValueError, which the coordinator doesn't catch.
    with pytest.raises(ConnectionError):
        asyncio.run(gateway.async_read(UnitStatus, 0))

    assert fake_client.reads == retries + 1


def test_good_read_is_not_repeated(fake_client):
    gateway, clients = _gateway(fake_client)

    asyncio.run(gateway.async_read(UnitStatus, 0))

    assert fake_client.reads == 1
    assert clients.built == 1
