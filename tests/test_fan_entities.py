"""The climate and select entities report and set the fan. Needs Home Assistant."""

import asyncio
import pathlib
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from custom_components.daikin_d3net import const  # noqa: E402
from custom_components.daikin_d3net.climate import D3netClimate  # noqa: E402
from custom_components.daikin_d3net.d3net.const import (  # noqa: E402
    D3netFanDirection,
    D3netFanSpeed,
    D3netFanSpeedCapability,
)
from custom_components.daikin_d3net.d3net.encoding import (  # noqa: E402
    UnitCapability,
    UnitStatus,
)
from custom_components.daikin_d3net.d3net.gateway import (  # noqa: E402
    D3netGateway,
    D3netUnit,
)
from custom_components.daikin_d3net.select import D3netSelectFanSpeed  # noqa: E402

COORDINATOR = SimpleNamespace(
    async_update_listeners=lambda: None,
    device_name=lambda unit: "Daikin 1-00", device_info=lambda unit: None
)
# A 5 speed unit, cooling. Its status has never had bit 5 (UnitStatus.fan) set.
CAPABILITY = [0xD517, 0x1020, 0x1020]
COOLING = [0x0001, 0x0202, 240, 0, 232, 0]


def make(entity_class, client, steps=5):
    capability = UnitCapability(list(CAPABILITY))
    capability._encode_uint(12, 3, steps)
    gateway = D3netGateway(client)
    unit = D3netUnit(gateway, 0, capability, UnitStatus(list(COOLING)))
    entity = entity_class(COORDINATOR, unit)
    entity.async_write_ha_state = lambda: None
    return entity


@pytest.mark.parametrize("speed", D3netFanSpeed)
def test_fan_mode_is_the_reported_speed(fake_client, speed):
    climate = make(D3netClimate, fake_client)
    climate._unit.status.fan_speed = speed
    assert not climate._unit.status.fan
    assert climate.fan_mode == const.FANSPEED_DAIKIN_HA[speed]
    assert climate.fan_mode in climate.fan_modes


def test_swing_mode_is_the_reported_direction(fake_client):
    climate = make(D3netClimate, fake_client)
    climate._unit.status.fan_direct = D3netFanDirection.Swing
    assert climate.swing_mode == "on"
    climate._unit.status.fan_direct = D3netFanDirection.P1
    assert climate.swing_mode == "off"


@pytest.mark.parametrize("steps", D3netFanSpeedCapability)
def test_every_offered_fan_mode_can_be_set(fake_client, steps):
    climate = make(D3netClimate, fake_client, steps.value)
    for mode in climate.fan_modes:
        climate._unit._holding = None
        asyncio.run(climate.async_set_fan_mode(mode))
        assert climate.fan_mode == mode
        written = (fake_client.holding[2000] >> 12) & 7
        assert written == const.FANSPEED_HA_DAIKIN[mode].value


@pytest.mark.parametrize(
    ("steps", "values"), [(1, {5}), (2, {0, 1, 5}), (3, {0, 1, 3, 5})]
)
def test_offered_speeds_match_the_spec(fake_client, steps, values):
    """CB13A033 p20 and p25, plus 0 (auto), which units report but it leaves out."""
    climate = make(D3netClimate, fake_client, steps)
    assert {const.FANSPEED_HA_DAIKIN[mode].value for mode in climate.fan_modes} == values


def test_select_offers_the_same_speeds(fake_client):
    climate = make(D3netClimate, fake_client)
    select = make(D3netSelectFanSpeed, fake_client)
    assert select.options == [mode.title() for mode in climate.fan_modes]
