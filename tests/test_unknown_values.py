"""Register values that the spec doesn't define only affect what they describe."""

import asyncio

import pytest

from d3net.const import D3netFanDirection, D3netFanSpeed, D3netOperationMode
from d3net.encoding import UnitCapability, UnitHolding, UnitStatus
from d3net.gateway import D3netGateway

CAPABILITY = [0xDD1F, 0x1020, 0x1020]
# On, cooling, 24.0 setpoint, 23.2 room
ON = [1, 0x0202, 240, 0, 232, 0]
FAN = ["fan_direct", "fan_speed"]


def status_with(start, length, value):
    status = UnitStatus(list(ON))
    status._encode_uint(start, length, value)
    return status


@pytest.mark.parametrize(
    ("start", "length", "value", "name"),
    [
        (8, 3, 5, "fan_direct"),
        (12, 3, 6, "fan_speed"),
        (12, 3, 7, "fan_speed"),
        (16, 4, 8, "operating_mode"),
        (24, 4, 15, "operating_current"),
    ],
)
def test_unknown_status_values_are_none(start, length, value, name):
    assert getattr(status_with(start, length, value), name) is None


@pytest.mark.parametrize("value", [0, 6, 7])
def test_unknown_capability_steps_are_none(value):
    capability = UnitCapability(list(CAPABILITY))
    capability._encode_uint(8, 3, value)
    capability._encode_uint(12, 3, value)
    assert capability.fan_direct_steps is None
    assert capability.fan_speed_steps is None


def test_an_unknown_mode_is_not_copied_to_the_unit():
    holding = UnitHolding([1, D3netOperationMode.HEAT.value, 200])
    holding.sync(status_with(16, 4, 8), ["operating_mode", "temp_setpoint"])
    assert holding.operating_mode is D3netOperationMode.HEAT
    assert holding.temp_setpoint == 24


@pytest.mark.parametrize(("start", "value"), [(8, 5), (12, 6)])
def test_an_unknown_fan_value_turns_fan_control_off(start, value):
    holding = UnitHolding([0, 0, 0])
    holding.fan_speed = D3netFanSpeed.Low
    holding.fan_direct = D3netFanDirection.P1
    status = status_with(start, 3, value)
    holding.sync(status, FAN)
    assert not holding.fan_control
    assert holding.fan_speed is D3netFanSpeed.Low
    assert holding.fan_direct is D3netFanDirection.P1
    # Or every poll would write them again
    holding.written()
    holding.sync(status, FAN)
    assert not holding.dirty
    holding.sync(UnitStatus(list(ON)), FAN)
    assert holding.fan_control


@pytest.mark.parametrize(
    ("start", "length", "value"), [(8, 3, 5), (12, 3, 6), (16, 4, 8), (24, 4, 15)]
)
def test_one_odd_unit_does_not_stop_the_others(fake_client, start, length, value):
    odd = status_with(start, length, value)._registers
    fake_client.set_input(0, [1, 0b11])
    for index, registers in enumerate((odd, ON)):
        fake_client.set_input(1000 + index * 3, CAPABILITY)
        fake_client.set_input(2000 + index * 6, registers)
    gateway = D3netGateway(fake_client)
    asyncio.run(gateway.async_setup())
    asyncio.run(gateway.async_update())
    writes = len(fake_client.writes)
    fake_client.set_input(2010, [250])
    asyncio.run(gateway.async_update())
    assert gateway.units[1].status.temp_current == 25
    # The registers already match, so nothing is written again
    assert len(fake_client.writes) == writes
