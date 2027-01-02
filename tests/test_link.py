"""The connection that Home Assistant uses, to a modbus gateway on this computer."""

import asyncio

import pytest

pytest.importorskip("tmodbus")

from d3net import gateway as gateway_module  # noqa: E402
from d3net.encoding import UnitHolding, UnitStatus  # noqa: E402
from d3net.gateway import D3netGateway  # noqa: E402
from modbus_server import connected  # noqa: E402


@pytest.fixture(autouse=True)
def short_delay(monkeypatch):
    monkeypatch.setattr(gateway_module, "RETRY_DELAY", 0.01)


both = pytest.mark.parametrize("rtu", [False, True], ids=["tcp", "rtu"])


@both
def test_reads_and_writes_on_one_connection(rtu):
    async def run():
        async with connected(rtu) as (server, connection):
            gateway = D3netGateway(connection.for_unit(1))
            for unit in range(3):
                status = await gateway.async_read(UnitStatus, unit)
                assert status.temp_setpoint == 10 + unit / 10
            holding = UnitHolding([0, 0, 0])
            holding.power = True
            await gateway.async_write(holding, 1)
            assert server.writes == [(2003, [1, 0, 0])]
            assert server.connections == 1

    asyncio.run(run())


def test_wrong_response_is_read_again():
    """The DTA116A51 answers a few reads a day as if they were of coils."""

    async def run():
        async with connected(rtu=False) as (server, connection):
            gateway = D3netGateway(connection.for_unit(1))
            for _ in range(2):
                server.wrong_response = True
                assert (await gateway.async_read(UnitStatus)).power
            assert server.connections == 3

    asyncio.run(run())


@both
def test_gateway_that_hangs_up_is_connected_to_again(rtu):
    async def run():
        async with connected(rtu) as (server, connection):
            gateway = D3netGateway(connection.for_unit(1))
            for _ in range(2):
                server.hang_up_after = True
                assert (await gateway.async_read(UnitStatus)).power
            assert (await gateway.async_read(UnitStatus)).power
            assert server.most_open == 1

    asyncio.run(run())


@both
def test_late_response_is_not_taken_for_the_next_one(rtu):
    """A poll that times out leaves a request unanswered."""

    async def run():
        async with connected(rtu) as (server, connection):
            gateway = D3netGateway(connection.for_unit(1))
            await gateway.async_read(UnitStatus)
            server.delay = 0.1
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.05):
                    await gateway.async_read(UnitStatus, 1)
            status = await gateway.async_read(UnitStatus, 2)
            assert status.temp_setpoint == 10.2

    asyncio.run(run())


@both
def test_late_response_is_not_taken_for_a_waiting_request(rtu):
    """A command can be waiting for its turn when a poll times out."""

    async def run():
        async with connected(rtu) as (server, connection):
            gateway = D3netGateway(connection.for_unit(1))
            await gateway.async_read(UnitStatus)
            server.delay = 0.1

            async def poll():
                async with asyncio.timeout(0.05):
                    await gateway.async_read(UnitStatus, 1)

            polling = asyncio.create_task(poll())
            await asyncio.sleep(0.01)
            waiting = asyncio.create_task(gateway.async_read(UnitStatus, 2))
            with pytest.raises(TimeoutError):
                await polling
            assert (await waiting).temp_setpoint == 10.2

    asyncio.run(run())


@both
def test_adapters_take_turns(rtu):
    async def run():
        async with connected(rtu) as (server, connection):
            gateways = [D3netGateway(connection.for_unit(i)) for i in (1, 2)]
            found = await asyncio.gather(
                *(g.async_read(UnitStatus, unit) for unit in range(4) for g in gateways)
            )
            assert [status.temp_setpoint for status in found] == [
                adapter * 10 + unit / 10 for unit in range(4) for adapter in (1, 2)
            ]
            assert server.connections == 1

    asyncio.run(run())
