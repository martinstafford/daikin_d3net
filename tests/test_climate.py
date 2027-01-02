"""Climate, and the entities with the same state or settings. Needs Home Assistant."""

import asyncio
from functools import partial
from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")

from homeassistant.components.climate import HVACAction  # noqa: E402
from homeassistant.exceptions import ServiceValidationError  # noqa: E402

from conftest import CAPABILITY, ON  # noqa: E402
from custom_components.daikin_d3net import const  # noqa: E402
from custom_components.daikin_d3net.climate import D3netClimate  # noqa: E402
from custom_components.daikin_d3net.d3net.const import (  # noqa: E402
    D3netFanDirection,
    D3netFanDirectionCapability,
    D3netFanSpeed,
    D3netFanSpeedCapability,
    D3netOperationMode,
)
from custom_components.daikin_d3net.d3net.encoding import (  # noqa: E402
    UnitCapability,
    UnitStatus,
)
from custom_components.daikin_d3net.d3net.gateway import (  # noqa: E402
    D3netGateway,
    D3netUnit,
)
from custom_components.daikin_d3net.number import SETPOINTS, D3netNumber  # noqa: E402
from custom_components.daikin_d3net.select import SELECTS, D3netSelect  # noqa: E402
from ha_helpers import entities_of  # noqa: E402

# A stand-in for the coordinator of one unit
COORDINATOR = SimpleNamespace(
    async_update_listeners=lambda: None,
    device_name=lambda unit: "Daikin 1-00",
    device_info=lambda unit: None,
)


FAN_SPEED = next(select for select in SELECTS if select.key == "fan_speed")


def make(entity_class, client, steps=5):
    capability = UnitCapability(list(CAPABILITY))
    capability._encode_uint(12, 3, steps)
    gateway = D3netGateway(client)
    unit = D3netUnit(gateway, 0, capability, UnitStatus(list(ON)))
    entity = entity_class(COORDINATOR, unit)
    entity.async_write_ha_state = lambda: None
    return entity


HEATING, COOLING, FAN_ONLY = 1, 2, 0


def set_status(
    unit, power=True, thermo=True, mode=D3netOperationMode.COOL, current=COOLING
):
    status = unit.status
    status.power = power
    status._encode_bit(7, thermo)
    status._encode_uint(16, 4, mode if isinstance(mode, int) else mode.value)
    status._encode_uint(24, 4, current)


@pytest.mark.parametrize(
    ("changes", "action"),
    [
        ({}, HVACAction.COOLING),
        ({"mode": D3netOperationMode.HEAT, "current": HEATING}, HVACAction.HEATING),
        ({"mode": D3netOperationMode.AUTO, "current": HEATING}, HVACAction.HEATING),
        ({"current": FAN_ONLY}, HVACAction.FAN),
        ({"power": False}, HVACAction.OFF),
        ({"thermo": False}, HVACAction.IDLE),
        ({"mode": D3netOperationMode.DRY}, HVACAction.DRYING),
        ({"mode": D3netOperationMode.DRY, "thermo": False}, HVACAction.IDLE),
        # Never calls for heating or cooling
        ({"mode": D3netOperationMode.FAN, "thermo": False}, HVACAction.FAN),
        ({"current": 15}, None),
    ],
)
def test_hvac_action(coordinator, changes, action):
    climate = entities_of("climate", coordinator)[0]
    set_status(climate._unit, **changes)
    assert climate.hvac_action == action


@pytest.mark.parametrize(
    "mode", [D3netOperationMode.UNDEFINED, D3netOperationMode.SLAVE, 8]
)
def test_a_mode_without_an_equivalent_is_unknown(coordinator, mode):
    unit = coordinator.gateway.units[0]
    set_status(unit, mode=mode)
    climate = entities_of("climate", coordinator)[0]
    assert climate.hvac_mode is None
    assert climate.min_temp < climate.max_temp
    for platform, name, state in (
        ("select", "Mode", "current_option"),
        ("sensor", "State", "native_value"),
    ):
        entity = next(
            e
            for e in entities_of(platform, coordinator)
            if e._attr_unique_id == f"Daikin {unit.unit_id} {name}"
        )
        assert getattr(entity, state) is None
        assert entity.icon


def test_unknown_fan_values_are_unknown(coordinator):
    unit = coordinator.gateway.units[0]
    unit.status._encode_uint(8, 3, 5)
    unit.status._encode_uint(12, 3, 6)
    climate = entities_of("climate", coordinator)[0]
    assert climate.fan_mode is None
    assert climate.swing_mode is None
    selects = {
        e.translation_key: e
        for e in entities_of("select", coordinator)
        if e._unit is unit
    }
    assert selects["fan_speed"].current_option is None
    assert selects["fan_direction"].current_option is None


@pytest.mark.parametrize("steps", [0, D3netFanDirectionCapability.Fixed.value, 7])
def test_no_direction_to_select(coordinator, steps):
    unit = coordinator.gateway.units[0]
    unit.capabilities._encode_uint(8, 3, steps)
    names = {
        e.translation_key for e in entities_of("select", coordinator) if e._unit is unit
    }
    assert names == {"mode", "fan_speed"}
    assert len(entities_of("climate", coordinator)) == 2


def test_unknown_fan_speed_steps_leave_out_the_fan_speed(coordinator):
    unit = coordinator.gateway.units[0]
    unit.capabilities._encode_uint(12, 3, 7)
    names = {
        e.translation_key for e in entities_of("select", coordinator) if e._unit is unit
    }
    assert names == {"mode", "fan_direction"}
    assert len(entities_of("climate", coordinator)) == 2


def test_auto_is_a_mode_with_a_setpoint(coordinator):
    climate = entities_of("climate", coordinator)[0]
    set_status(climate._unit, mode=D3netOperationMode.AUTO)
    assert climate.hvac_mode == "heat_cool"
    assert "auto" not in climate.hvac_modes


def test_only_modes_the_unit_is_capable_of_are_offered(coordinator):
    unit = coordinator.gateway.units[0]
    # Cooling and fan only
    unit.capabilities._encode_uint(0, 5, 0b00011)
    climate = entities_of("climate", coordinator)[0]
    assert climate.hvac_modes == ["off", "cool", "fan_only"]
    select = entities_of("select", coordinator)[0]
    assert select.options == ["Cool", "Fan"]


@pytest.mark.parametrize("hvac_mode", ["auto", "heat_cool"])
def test_setpoint_with_a_mode_the_unit_does_not_have(
    with_entry, fake_client, hvac_mode
):
    """Home Assistant passes it on. It was a KeyError, and auto used to be a mode."""

    async def run(hass, entry):
        fake_client.writes.clear()
        with pytest.raises(
            ServiceValidationError, match=f"mode {hvac_mode} is not valid"
        ):
            await hass.services.async_call(
                "climate",
                "set_temperature",
                {
                    "entity_id": "climate.daikin_1_00",
                    "temperature": 22,
                    "hvac_mode": hvac_mode,
                },
                blocking=True,
            )

    with_entry(run)
    assert fake_client.writes == []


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
    assert {
        const.FANSPEED_HA_DAIKIN[mode].value for mode in climate.fan_modes
    } == values


def test_select_offers_the_same_speeds(fake_client):
    climate = make(D3netClimate, fake_client)
    select = make(partial(D3netSelect, description=FAN_SPEED), fake_client)
    assert select.options == [mode.title() for mode in climate.fan_modes]


def test_limits_follow_the_mode():
    unit = D3netUnit(None, 0, UnitCapability(list(CAPABILITY)), UnitStatus(list(ON)))
    climate = D3netClimate(COORDINATOR, unit)
    number = D3netNumber(COORDINATOR, unit, SETPOINTS[0])
    for mode, limits in (
        (D3netOperationMode.COOL, (18, 32)),
        (D3netOperationMode.HEAT, (14, 28)),
        (D3netOperationMode.FAN, (14, 32)),
    ):
        unit.status.operating_mode = mode
        assert (climate.min_temp, climate.max_temp) == limits
        assert (number.native_min_value, number.native_max_value) == limits
