"""Setpoint limits come from the unit, for the mode it is in."""

from d3net.const import D3netOperationMode as Mode
from d3net.encoding import UnitCapability
import pytest

COOL = 1 << 1
HEAT = 1 << 2


def capability(modes, cool=(18, 32), heat=(-5, 28)):
    def limits(low, high):
        return (low & 0xFF) << 8 | high & 0xFF

    return UnitCapability([modes, limits(*cool), limits(*heat)])


@pytest.mark.parametrize(
    ("modes", "mode", "expected"),
    [
        (COOL | HEAT, Mode.COOL, (18, 32)),
        (COOL | HEAT, Mode.HEAT, (-5, 28)),
        (COOL | HEAT, Mode.AUTO, (-5, 32)),
        (COOL | HEAT, Mode.DRY, (-5, 32)),
        (COOL | HEAT, Mode.FAN, (-5, 32)),
        (COOL, Mode.DRY, (18, 32)),
        (HEAT, Mode.FAN, (-5, 28)),
    ],
)
def test_limits_for_mode(modes, mode, expected):
    assert capability(modes).setpoint_limits(mode) == expected


def test_cooling_only_unit_ignores_empty_heat_limits():
    unit = capability(COOL, heat=(0, 0))
    for mode in Mode:
        assert unit.setpoint_limits(mode) == (18, 32)


def test_registers_from_a_real_unit():
    unit = UnitCapability([0xD517, 0x1020, 0x1020])
    for mode in Mode:
        assert unit.setpoint_limits(mode) == (16, 32)
