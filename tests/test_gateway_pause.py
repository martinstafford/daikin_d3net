"""Pausing a gateway while another client uses it."""

import asyncio

from d3net.encoding import SystemStatus
from d3net.gateway import D3netGateway


def test_paused_waits_for_the_read_then_holds_off_the_next(shared_gateway):
    async def run():
        connection = shared_gateway.connect()
        gateway = D3netGateway(connection.for_unit(1))
        shared_gateway.hold = SystemStatus.ADDRESS
        reading = asyncio.create_task(gateway.async_read(SystemStatus))
        await shared_gateway.held.wait()

        paused = asyncio.Event()
        resume = asyncio.Event()

        async def pause():
            async with gateway.async_paused():
                paused.set()
                await resume.wait()

        pausing = asyncio.create_task(pause())
        await asyncio.sleep(0.05)
        assert not paused.is_set()

        shared_gateway.release.set()
        await reading
        await paused.wait()
        assert not connection.connected

        waiting = asyncio.create_task(gateway.async_read(SystemStatus))
        await asyncio.sleep(0.05)
        assert not waiting.done()
        assert not connection.connected

        resume.set()
        await pausing
        await waiting
        assert connection.connected

    asyncio.run(run())
