"""Unit errors, and units the adapter has lost contact with."""

import asyncio

from modbus_connection import ServerDeviceFailureError
import pytest

from d3net import gateway as gateway_module
from d3net.encoding import UnitError
from d3net.gateway import D3netGateway

ERRORS = UnitError.ADDRESS
# Registers for the C7 example in the Daikin design guide
C7 = 0b0100001100110111
NO_ERROR = 0b0011000000110000
STATUS = [1, 0x0202, 240, 0, 232, 0]


def _bits(indexes) -> list[int]:
    value = sum(1 << index for index in indexes)
    return [value >> shift & 0xFFFF for shift in range(0, 64, 16)]


def _system(fake_client, connected, errors=()):
    fake_client.set_input(0, [1, *_bits(connected), *_bits(errors)])


@pytest.fixture
def reads(fake_client, monkeypatch):
    """Record the input registers read. Addresses in reads.failing fail."""

    class Reads(list):
        failing = set()

    reads = Reads()
    read = fake_client.read_input_registers

    async def record(address, count):
        reads.append(address)
        if address in reads.failing:
            raise ServerDeviceFailureError(message="simulated read failure")
        return await read(address, count)

    monkeypatch.setattr(fake_client, "read_input_registers", record)
    return reads


@pytest.fixture
def gateway(fake_client, reads):
    """Return a gateway that has discovered units 1-00 and 1-01."""
    _system(fake_client, [0, 1])
    for index in (0, 1):
        fake_client.set_input(2000 + index * 6, STATUS)
        fake_client.set_input(ERRORS + index * 2, [NO_ERROR, 0])
    gateway = D3netGateway(fake_client)
    asyncio.run(gateway.async_setup())
    reads.clear()
    return gateway


def _poll(gateway, reads):
    """Poll once and return the addresses read."""
    reads.clear()
    asyncio.run(gateway.async_update())
    return list(reads)


def test_decodes_the_example_in_the_guide():
    errors = UnitError([C7, 2 << 12 | 1 << 8 | 5])
    assert errors.error_code == "C7"
    assert errors.error_sub_code == 5
    assert errors.error_unit_number == 2
    assert errors.severity == "error"


@pytest.mark.parametrize("register", [NO_ERROR, 0])
def test_no_error(register):
    errors = UnitError([register, 0])
    assert errors.error_code is None
    assert errors.severity is None


@pytest.mark.parametrize(
    ("bits", "severity"),
    [(1 << 8, "error"), (1 << 9, "alarm"), (1 << 10, "warning"), (7 << 8, "error")],
)
def test_severity_is_the_most_serious(bits, severity):
    assert UnitError([C7, bits]).severity == severity


def test_errors_are_read_again_only_when_old(gateway, reads, monkeypatch):
    assert gateway.units[0].errors is None
    assert _poll(gateway, reads) == [0, 2000, 2006, ERRORS, ERRORS + 2]
    assert _poll(gateway, reads) == [0, 2000, 2006]
    monkeypatch.setattr(gateway_module, "CACHE_ERROR", 0)
    assert _poll(gateway, reads) == [0, 2000, 2006, ERRORS, ERRORS + 2]


def test_change_of_normal_operation_reads_errors_early(gateway, reads, fake_client):
    _poll(gateway, reads)
    fake_client.set_input(ERRORS + 2, [C7, 1 << 8])
    fake_client.set_input(2006, [STATUS[0] | 1 << 3, *STATUS[1:]])
    assert _poll(gateway, reads) == [0, 2000, 2006, ERRORS + 2]
    assert gateway.units[1].errors.error_code == "C7"

    fake_client.set_input(ERRORS + 2, [NO_ERROR, 0])
    fake_client.set_input(2006, STATUS)
    assert _poll(gateway, reads) == [0, 2000, 2006, ERRORS + 2]
    assert gateway.units[1].errors.error_code is None


def test_failure_to_read_errors_does_not_fail_the_poll(gateway, reads, monkeypatch):
    reads.failing = {ERRORS, ERRORS + 2}
    # Gives up after the first, and doesn't try again on the next poll
    assert _poll(gateway, reads) == [0, 2000, 2006, ERRORS]
    assert _poll(gateway, reads) == [0, 2000, 2006]
    assert gateway.units[0].errors is None

    reads.failing = set()
    monkeypatch.setattr(gateway_module, "CACHE_ERROR", 0)
    _poll(gateway, reads)
    assert gateway.units[0].errors.severity is None


@pytest.mark.parametrize(
    ("connected", "errors"),
    [([0, 1], [1]), ([0], [])],
    ids=["communication error", "not connected"],
)
def test_lost_unit_is_left_alone_until_it_is_back(
    gateway, reads, fake_client, connected, errors
):
    _poll(gateway, reads)
    _system(fake_client, connected, errors)
    fake_client.set_input(2006, [0] * 6)
    assert _poll(gateway, reads) == [0, 2000]
    assert [unit.communicating for unit in gateway.units] == [True, False]
    # Its registers aren't copied to the holding registers as a command
    assert not any(address == 2003 and not values[0] & 1
                   for _, address, values in fake_client.writes)

    _system(fake_client, [0, 1])
    fake_client.set_input(2006, STATUS)
    assert 2006 in _poll(gateway, reads)
    assert gateway.units[1].communicating


def test_skipped_unit_returns(fake_client, reads):
    _system(fake_client, [0, 1], errors=[1])
    fake_client.set_input(2000, STATUS)
    gateway = D3netGateway(fake_client)
    asyncio.run(gateway.async_setup())
    _poll(gateway, reads)
    assert not gateway.skipped_unit_returned
    _system(fake_client, [0, 1])
    _poll(gateway, reads)
    assert gateway.skipped_unit_returned
