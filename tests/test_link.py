"""The connection that Home Assistant uses, to a modbus gateway on this computer."""

import asyncio
from contextlib import asynccontextmanager
import os
import struct

import pytest

pytest.importorskip("tmodbus")

from modbus_connection import ModbusSerialParams, ModbusTcpParams  # noqa: E402
from modbus_connection.tmodbus import ModbusConnection  # noqa: E402

from d3net import gateway as gateway_module  # noqa: E402
from d3net.encoding import UnitHolding, UnitStatus  # noqa: E402
from d3net.gateway import D3netGateway  # noqa: E402

READ_COILS, WRITE = 1, 16


def _crc(data: bytes) -> bytes:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = crc >> 1 ^ (0xA001 if crc & 1 else 0)
    return struct.pack("<H", crc)


class Server:
    """A modbus gateway. Each adapter has its ID in its units' setpoints."""

    def __init__(self, rtu: bool):
        self.rtu = rtu
        self.connections = 0
        self.open = 0
        self.most_open = 0
        self.writes = []
        # Input registers, in place of the setpoints
        self.input: dict[int, int] | None = None
        # Each applies to the next request only
        self.wrong_response = False
        self.hang_up_after = False
        self.delay = 0.0

    async def _read_request(self, reader) -> tuple[bytes, int, bytes]:
        """Return the transaction ID, the adapter and the request."""
        if not self.rtu:
            header = await reader.readexactly(7)
            transaction, _, length, adapter = struct.unpack(">2sHHB", header)
            return transaction, adapter, await reader.readexactly(length - 1)
        start = await reader.readexactly(7)
        rest = await reader.readexactly(start[6] + 2 if start[1] == WRITE else 1)
        return b"", start[0], (start + rest)[1:-2]

    def _respond(self, adapter: int, request: bytes) -> bytes:
        function, address, count = struct.unpack(">BHH", request[:5])
        if self.wrong_response:
            self.wrong_response = False
            return bytes([READ_COILS, 1, 0])
        if function == WRITE:
            values = struct.unpack(f">{count}H", request[6:])
            self.writes.append((address, list(values)))
            return request[:5]
        unit = (address - 2000) // 6
        registers = [1, 2, adapter * 100 + unit, 0, 232, 0][:count]
        if self.input is not None:
            registers = [self.input.get(address + i, 0) for i in range(count)]
        return struct.pack(f">BB{count}H", function, count * 2, *registers)

    async def handle(self, reader, writer):
        self.connections += 1
        self.open += 1
        self.most_open = max(self.most_open, self.open)
        try:
            while True:
                transaction, adapter, request = await self._read_request(reader)
                response = bytes([adapter]) + self._respond(adapter, request)
                delay, self.delay = self.delay, 0.0
                await asyncio.sleep(delay)
                if self.rtu:
                    writer.write(response + _crc(response))
                else:
                    header = struct.pack(">2sHH", transaction, 0, len(response))
                    writer.write(header + response)
                await writer.drain()
                if self.hang_up_after:
                    self.hang_up_after = False
                    break
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.open -= 1
            writer.close()


@asynccontextmanager
async def connected(rtu: bool):
    """Return a gateway and a connection to it."""
    server = Server(rtu)
    listener = await asyncio.start_server(server.handle, "127.0.0.1", 0)
    host, port = listener.sockets[0].getsockname()
    connection = ModbusConnection(
        ModbusSerialParams(
            device=f"socket://{host}:{port}", framer="rtu", baudrate=115200
        )
        if rtu
        else ModbusTcpParams(host=host, port=port)
    )
    try:
        yield server, connection
    finally:
        await connection.close()
        listener.close()


@asynccontextmanager
async def serial_port():
    """Return an adapter on a virtual serial port, and the port's path."""
    import tty

    ours, theirs = os.openpty()
    tty.setraw(theirs)
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    incoming, _ = await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), os.fdopen(ours, "rb", 0)
    )

    class Writer:
        write = staticmethod(lambda data: os.write(ours, data))
        close = staticmethod(lambda: None)

        async def drain(self):
            pass

    server = Server(rtu=True)
    handling = asyncio.create_task(server.handle(reader, Writer()))
    try:
        yield server, os.ttyname(theirs)
    finally:
        handling.cancel()
        await asyncio.gather(handling, return_exceptions=True)
        incoming.close()
        os.close(theirs)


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
