"""The status bits of a unit, and what the gateway sums up from its units."""

import asyncio

import pytest

from conftest import regs
from d3net.const import D3netCoolHeatMaster
from d3net.encoding import UnitStatus
from d3net.gateway import D3netGateway

ON = [1, 0x0202, 240, 0, 232, 0]


@pytest.mark.parametrize(
    ("register", "bit", "name"),
    [(0, 5, "fan"), (0, 6, "heat"), (0, 7, "thermo"), (1, 13, "defrost")],
)
def test_each_bit_sets_only_its_own_status(register, bit, name):
    registers = [0] * 6
    registers[register] = 1 << bit
    status = UnitStatus(registers)
    names = ("fan", "heat", "thermo", "defrost", "forced_off", "power")
    assert [n for n in names if getattr(status, n)] == [name]


@pytest.mark.parametrize(
    ("value", "master"),
    [
        (0, D3netCoolHeatMaster.UNDECIDED),
        (1, D3netCoolHeatMaster.SLAVE),
        (2, D3netCoolHeatMaster.MASTER),
        (3, None),
    ],
)
def test_cool_heat_master(value, master):
    assert UnitStatus([0, value << 14, 0, 0, 0, 0]).cool_heat_master is master


def test_cool_heat_master_of_a_real_unit():
    status = UnitStatus(
        regs(
            "0001000000000001 0100001000010010 0000000011110000 "
            "0000000000000000 0000000011101000 1000000000000000"
        )
    )
    assert status.cool_heat_master is D3netCoolHeatMaster.SLAVE


@pytest.mark.parametrize(
    ("register", "demand"), [(0, False), (1, False), (1 << 7, False), (1 << 7 | 1, True)]
)
def test_demand_needs_the_unit_to_be_on(fake_client, register, demand):
    fake_client.set_input(0, [1, 1])
    fake_client.set_input(2000, [register, *ON[1:]])
    gateway = D3netGateway(lambda: fake_client, 1)
    asyncio.run(gateway.async_setup())
    assert gateway.units[0].demand is demand


def test_lost_units_include_the_ones_discovery_skipped(fake_client):
    fake_client.set_input(0, [1, 0b111, 0, 0, 0, 0b001])
    for index in range(3):
        fake_client.set_input(2000 + index * 6, ON)
    gateway = D3netGateway(lambda: fake_client, 1)
    asyncio.run(gateway.async_setup())
    assert gateway.lost_units == ["1-00"]
    fake_client.set_input(5, [0b101])
    asyncio.run(gateway.async_update())
    assert gateway.lost_units == ["1-00", "1-02"]
