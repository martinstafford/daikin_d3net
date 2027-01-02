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

ROOT = pathlib.Path(__file__).resolve().parents[1]
# The second is for the tests of the integration, which need Home Assistant
sys.path[:0] = [str(ROOT / "custom_components" / "daikin_d3net"), str(ROOT)]

# Registers of a unit. Every mode but auto, 5 fan speeds and directions, cooling
# 18 to 32 and heating 14 to 28 degrees
CAPABILITY = (0xD517, 0x1220, 0x0E1C)
# Every mode, and 16 to 32 degrees
EVERY_CAPABILITY = (0xDD1F, 0x1020, 0x1020)
# On, cooling, 24.0 setpoint, 23.2 room
ON = (1, 0x0202, 240, 0, 232, 0)


def regs(text: str) -> list[int]:
    """Parse register dumps in the integration's debug-log format (MSB first)."""
    return [int(word, 2) for word in text.split()]


# Real registers from a unit cooling at 24.0 degrees with the room at 23.2, before
# and after it was turned off at the wall
STATUS_ON = (
    "0001000000000001 0100001000010010 0000000011110000 "
    "0000000000000000 0000000011101000 1000000000000000"
)
STATUS_OFF = STATUS_ON.replace("0001000000000001", "0001000000000000", 1)
HOLDING_ON = "0001000001100001 0000001000000010 0000000011110000"
HOLDING_OFF = HOLDING_ON.replace("0001000001100001", "0001000001100000", 1)


def unit_bits(indexes) -> list[int]:
    """Return the 4 registers that flag the units with these indexes."""
    value = sum(1 << index for index in indexes)
    return [value >> shift & 0xFFFF for shift in range(0, 64, 16)]


def add_unit(client, index, capability=CAPABILITY, status=ON):
    """Set the registers of a unit."""
    client.set_input(1000 + index * 3, capability)
    client.set_input(2000 + index * 6, status)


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


@pytest.fixture(autouse=True)
def no_write_interval(monkeypatch):
    """Don't wait between writes. The tests of that wait set their own interval."""
    for name in ("d3net", "custom_components.daikin_d3net.d3net"):
        if module := sys.modules.get(f"{name}.gateway"):
            monkeypatch.setattr(module, "WRITE_INTERVAL", 0)


@pytest.fixture
def clients(monkeypatch, fake_client):
    """Connect to a gateway with unit 1-00, recording the connections made."""
    from homeassistant.components.modbus import connection

    fake_client.set_input(0, [1, 1])
    add_unit(fake_client, 0)
    built = []

    class Connection(MockModbusConnection):
        def __init__(self, params):
            super().__init__()
            built.append(params)

        def for_unit(self, unit_id):
            return fake_client

    monkeypatch.setattr(connection, "ModbusConnection", Connection)
    return built


@pytest.fixture
def in_hass(tmp_path):
    """Run a test's coroutine function in Home Assistant, and return its result."""
    from ha_helpers import home_assistant

    def run(test):
        async def start():
            async with home_assistant(tmp_path) as hass:
                return await test(hass)

        return asyncio.run(start())

    return run


@pytest.fixture
def with_entry(in_hass, clients):
    """Run a test's coroutine function with an entry that was set up and polled."""
    from ha_helpers import OLD, add_entry, poll

    def run(test):
        async def start(hass):
            entry = await add_entry(hass, "Daikin", OLD)
            await poll(hass, entry)
            return await test(hass, entry)

        return in_hass(start)

    return run


@pytest.fixture
def coordinator(fake_client):
    """Return a stand-in coordinator for a gateway with units 1-02 and 1-07."""
    from ha_helpers import stand_in

    fake_client.set_input(0, [1, 1 << 2 | 1 << 7])
    for index in (2, 7):
        add_unit(fake_client, index, EVERY_CAPABILITY)
    return stand_in(fake_client)
