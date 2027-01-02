"""Shared test setup.

The d3net package only depends on modbus-connection, not Home Assistant, so the tests
import it directly from custom_components/daikin_d3net.
"""

import asyncio
import pathlib
import sys
import time

from modbus_connection import ModbusConnectionError, ModbusDesyncError
from modbus_connection.mock import MockModbusConnection, MockModbusUnit, WriteEvent
import pytest

sys.path.insert(
    0,
    str(
        pathlib.Path(__file__).resolve().parents[1]
        / "custom_components"
        / "daikin_d3net"
    ),
)


def regs(text: str) -> list[int]:
    """Parse register dumps in the integration's debug-log format (MSB first)."""
    return [int(word, 2) for word in text.split()]


class FakeAdapter(MockModbusUnit):
    """A DTA116A51 that records every write with its perf_counter() time."""

    def __init__(self):
        super().__init__(MockModbusConnection(), 1)
        self.writes: list[tuple[float, int, list[int]]] = []
        self.fail_writes = False
        # Number of reads to answer with the wrong response
        self.wrong_reads = 0
        # Number of reads that find the connection was lost
        self.lost_reads = 0
        self.disconnects = 0
        self.on_write(self._record)

    def _record(self, event: WriteEvent):
        self.writes.append((time.perf_counter(), event.address, event.values))

    @property
    def reads(self) -> int:
        return len(self.read_events)

    @property
    def holding_reads(self) -> list[int]:
        return [e.address for e in self.read_events if e.register_type == "holding"]

    def set_input(self, address: int, values: list[int]):
        self.input.update(enumerate(values, address))

    def set_holding(self, address: int, values: list[int]):
        self.holding.update(enumerate(values, address))

    async def _dispatch_read(self, register_type, address, count):
        await super()._dispatch_read(register_type, address, count)
        if self.wrong_reads:
            self.wrong_reads -= 1
            raise ModbusDesyncError("simulated wrong response")
        if self.lost_reads:
            self.lost_reads -= 1
            self._conn.simulate_connection_lost()
            raise ModbusConnectionError("simulated lost connection")

    async def write_registers(self, address, values):
        if self.fail_writes:
            raise ModbusConnectionError("simulated write failure")
        await super().write_registers(address, values)

    async def disconnect(self):
        self.disconnects += 1
        await super().disconnect()


class SharedGateway:
    """A modbus gateway that records when connections to it overlap.

    Use connect() in place of ModbusConnection. Its connections all reach the
    registers of fake_client.
    """

    def __init__(self, fake_client: FakeAdapter):
        self.fake = fake_client
        self.connections: list[_SharedConnection] = []
        # Requests made while another connection was open
        self.overlaps: list[int] = []
        # Set hold to an address to block the next read of it until release is set
        self.hold: int | None = None
        self.held = asyncio.Event()
        self.release = asyncio.Event()

    def connect(self, _params=None):
        connection = _SharedConnection(self)
        self.connections.append(connection)
        return connection


class _SharedConnection(MockModbusConnection):
    def __init__(self, gateway: SharedGateway):
        super().__init__()
        self.gateway = gateway

    def for_unit(self, unit_id):
        return _SharedUnit(self, unit_id)


class _SharedUnit(MockModbusUnit):
    async def _request(self, method, address, argument):
        gateway = self._conn.gateway
        # The mock doesn't take turns, unlike a real connection
        async with self._conn._pacer.paced(self._unit_id):
            await self._conn.connect()
            if any(c.connected for c in gateway.connections if c is not self._conn):
                gateway.overlaps.append(address)
            if address == gateway.hold:
                gateway.hold = None
                gateway.held.set()
                await gateway.release.wait()
            # A real request takes time, which lets other tasks in
            await asyncio.sleep(0.01)
            return await getattr(gateway.fake, method)(address, argument)

    async def read_input_registers(self, address, count):
        return await self._request("read_input_registers", address, count)

    async def read_holding_registers(self, address, count):
        return await self._request("read_holding_registers", address, count)

    async def write_registers(self, address, values):
        return await self._request("write_registers", address, values)


@pytest.fixture
def shared_gateway(fake_client):
    return SharedGateway(fake_client)


@pytest.fixture
def fake_client():
    return FakeAdapter()
