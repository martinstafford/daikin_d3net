"""The climate and number entities use the unit's setpoint limits. Needs Home Assistant."""

import pathlib
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from custom_components.daikin_d3net.climate import D3netClimate  # noqa: E402
from custom_components.daikin_d3net.d3net.const import D3netOperationMode  # noqa: E402
from custom_components.daikin_d3net.d3net.encoding import (  # noqa: E402
    UnitCapability,
    UnitStatus,
)
from custom_components.daikin_d3net.d3net.gateway import D3netUnit  # noqa: E402
from custom_components.daikin_d3net.number import SETPOINT, D3netNumber  # noqa: E402

COORDINATOR = SimpleNamespace(
    device_name=lambda unit: "Daikin 1-00", device_info=lambda unit: None
)


def test_limits_follow_the_mode():
    # Cooling 18 to 32, heating 14 to 28
    capability = UnitCapability([0xD517, 0x1220, 0x0E1C])
    unit = D3netUnit(None, 0, capability, UnitStatus([1, 0x0202, 240, 0, 232, 0]))
    climate = D3netClimate(COORDINATOR, unit)
    number = D3netNumber(COORDINATOR, unit, SETPOINT)
    for mode, limits in (
        (D3netOperationMode.COOL, (18, 32)),
        (D3netOperationMode.HEAT, (14, 28)),
        (D3netOperationMode.FAN, (14, 32)),
    ):
        unit.status.operating_mode = mode
        assert (climate.min_temp, climate.max_temp) == limits
        assert (number.native_min_value, number.native_max_value) == limits
