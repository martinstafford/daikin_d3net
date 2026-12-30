"""Shared test setup.

The d3net package only depends on pymodbus, not Home Assistant, so the tests
import it directly from custom_components/daikin_d3net.
"""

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


FC_READ_COILS = 1
FC_READ_HOLDING = 3
FC_READ_INPUT = 4
FC_WRITE_REGISTERS = 16


class _Response:
    def __init__(self, function_code, registers=None, error=False):
        self.function_code = function_code
        self.registers = registers if registers is not None else []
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
        # Fail writes once this many have succeeded
        self.fail_writes_after: int | None = None
        # Take writes but fail before answering, as when the reply is lost
        self.lose_write_replies = False
        # Responses to hand out, in order, in place of the right answer
        self.bad_responses: list[_Response] = []
        self.requests = 0
        self.closed = 0

    async def connect(self):
        self.connected = True
        return True

    def close(self):
        self.closed += 1
        self.connected = False

    def queue_error(self, function_code: int):
        """Answer the next request with a modbus exception response."""
        self.bad_responses.append(_Response(function_code | 0x80, error=True))

    def queue_wrong_type(self):
        """Answer the next request with a response to a different request."""
        self.bad_responses.append(_Response(FC_READ_COILS))

    def queue_short(self, function_code: int, registers: list[int]):
        """Answer the next request with the wrong number of registers."""
        self.bad_responses.append(_Response(function_code, registers))

    def _bad_response(self):
        self.requests += 1
        return self.bad_responses.pop(0) if self.bad_responses else None

    def set_input(self, address: int, values: list[int]):
        for offset, value in enumerate(values):
            self.input[address + offset] = value

    def set_holding(self, address: int, values: list[int]):
        for offset, value in enumerate(values):
            self.holding[address + offset] = value

    async def read_input_registers(self, address, count, device_id):
        if bad := self._bad_response():
            return bad
        return _Response(
            FC_READ_INPUT, [self.input.get(address + i, 0) for i in range(count)]
        )

    async def read_holding_registers(self, address, count, device_id):
        if bad := self._bad_response():
            return bad
        self.holding_reads.append(address)
        return _Response(
            FC_READ_HOLDING, [self.holding.get(address + i, 0) for i in range(count)]
        )

    async def write_registers(self, address, device_id, values):
        if self.fail_writes or (
            self.fail_writes_after is not None
            and len(self.writes) >= self.fail_writes_after
        ):
            raise OSError("simulated write failure")
        if bad := self._bad_response():
            return bad
        self.writes.append((time.perf_counter(), address, list(values)))
        self.set_holding(address, values)
        if self.lose_write_replies:
            raise OSError("simulated lost reply")
        return _Response(FC_WRITE_REGISTERS)


@pytest.fixture
def fake_client():
    return FakeModbusClient()
