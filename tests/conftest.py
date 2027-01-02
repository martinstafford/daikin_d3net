"""Shared test setup.

The d3net package only depends on pymodbus, not Home Assistant, so the tests
import it directly from custom_components/daikin_d3net.
"""

import asyncio
import pathlib
import sys
import time

import pytest

sys.path.insert(
    0, str(pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "daikin_d3net")
)


def regs(text: str) -> list[int]:
    """Parse register dumps in the integration's debug-log format (MSB first)."""
    return [int(word, 2) for word in text.split()]


class _Response:
    def __init__(self, registers=None, error=False):
        self.registers = registers
        self._error = error

    def isError(self):
        return self._error


class FakeModbusClient:
    """Minimal stand-in for a pymodbus client talking to a DTA116A51.

    Keeps separate input and holding register maps, and records every write
    with its perf_counter() time.
    """

    class comm_params:
        host = "fake"
        port = 0

    def __init__(self):
        self.connected = True
        self.input: dict[int, int] = {}
        self.holding: dict[int, int] = {}
        self.writes: list[tuple[float, int, list[int]]] = []
        self.holding_reads: list[int] = []
        self.fail_writes = False
        # Number of reads to answer with a response that has no registers
        self.empty_reads = 0
        self.reads = 0

    async def connect(self):
        self.connected = True
        return True

    def close(self):
        pass

    def set_input(self, address: int, values: list[int]):
        for offset, value in enumerate(values):
            self.input[address + offset] = value

    def set_holding(self, address: int, values: list[int]):
        for offset, value in enumerate(values):
            self.holding[address + offset] = value

    def _empty_read(self):
        self.reads += 1
        if self.empty_reads:
            self.empty_reads -= 1
            return _Response([])
        return None

    async def read_input_registers(self, address, count, device_id):
        if empty := self._empty_read():
            return empty
        return _Response([self.input.get(address + i, 0) for i in range(count)])

    async def read_holding_registers(self, address, count, device_id):
        if empty := self._empty_read():
            return empty
        self.holding_reads.append(address)
        return _Response([self.holding.get(address + i, 0) for i in range(count)])

    async def write_registers(self, address, device_id, values):
        if self.fail_writes:
            raise OSError("simulated write failure")
        self.writes.append((time.perf_counter(), address, list(values)))
        self.set_holding(address, values)
        return _Response()


class SharedGateway:
    """A gateway reached by separate clients, which records when they overlap.

    Use connect() as the client factory. Its clients share the registers of
    fake_client, but each has its own connection.
    """

    def __init__(self, fake_client: FakeModbusClient):
        self.fake = fake_client
        self.clients = []
        # Requests made while another client was connected
        self.overlaps: list[int] = []
        # Set hold to an address to block the next read of it until release is set
        self.hold: int | None = None
        self.held = asyncio.Event()
        self.release = asyncio.Event()

    def connect(self, **_kwargs):
        client = _SharedClient(self)
        self.clients.append(client)
        return client


class _SharedClient:
    comm_params = FakeModbusClient.comm_params

    def __init__(self, gateway: SharedGateway):
        self._gateway = gateway
        self.connected = False

    async def connect(self):
        self.connected = True
        return True

    def close(self):
        self.connected = False

    async def _request(self, method, address, **kwargs):
        gateway = self._gateway
        if any(c.connected for c in gateway.clients if c is not self):
            gateway.overlaps.append(address)
        if address == gateway.hold:
            gateway.hold = None
            gateway.held.set()
            await gateway.release.wait()
        # A real request takes time, which lets other tasks in
        await asyncio.sleep(0.01)
        return await getattr(gateway.fake, method)(address=address, **kwargs)

    async def read_input_registers(self, **kwargs):
        return await self._request("read_input_registers", **kwargs)

    async def read_holding_registers(self, **kwargs):
        return await self._request("read_holding_registers", **kwargs)

    async def write_registers(self, **kwargs):
        return await self._request("write_registers", **kwargs)


@pytest.fixture
def shared_gateway(fake_client):
    return SharedGateway(fake_client)


@pytest.fixture
def fake_client():
    return FakeModbusClient()
