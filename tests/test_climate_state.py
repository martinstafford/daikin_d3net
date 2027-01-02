"""The state and action of climate, and entities of odd units. Needs Home Assistant."""

import pytest

pytest.importorskip("homeassistant")

from homeassistant.components.climate import HVACAction  # noqa: E402

from test_entities import _entities, coordinator  # noqa: E402, F401
from custom_components.daikin_d3net.d3net.const import (  # noqa: E402
    D3netFanDirectionCapability,
    D3netOperationMode,
)

HEATING, COOLING, FAN_ONLY = 1, 2, 0


def set_status(unit, power=True, thermo=True, mode=D3netOperationMode.COOL, current=COOLING):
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
def test_hvac_action(coordinator, changes, action):  # noqa: F811
    climate = _entities("climate", coordinator)[0]
    set_status(climate._unit, **changes)
    assert climate.hvac_action == action


@pytest.mark.parametrize(
    "mode", [D3netOperationMode.UNDEFINED, D3netOperationMode.SLAVE, 8]
)
def test_a_mode_without_an_equivalent_is_unknown(coordinator, mode):  # noqa: F811
    unit = coordinator.gateway.units[0]
    set_status(unit, mode=mode)
    climate = _entities("climate", coordinator)[0]
    assert climate.hvac_mode is None
    assert climate.min_temp < climate.max_temp
    for platform, name, state in (
        ("select", "Mode", "current_option"),
        ("sensor", "State", "native_value"),
    ):
        entity = next(
            e
            for e in _entities(platform, coordinator)
            if e._attr_unique_id == f"Daikin {unit.unit_id} {name}"
        )
        assert getattr(entity, state) is None
        assert entity.icon


def test_unknown_fan_values_are_unknown(coordinator):  # noqa: F811
    unit = coordinator.gateway.units[0]
    unit.status._encode_uint(8, 3, 5)
    unit.status._encode_uint(12, 3, 6)
    climate = _entities("climate", coordinator)[0]
    assert climate.fan_mode is None
    assert climate.swing_mode is None
    selects = {e.translation_key: e for e in _entities("select", coordinator) if e._unit is unit}
    assert selects["fan_speed"].current_option is None
    assert selects["fan_direction"].current_option is None


@pytest.mark.parametrize("steps", [0, D3netFanDirectionCapability.Fixed.value, 7])
def test_no_direction_to_select(coordinator, steps):  # noqa: F811
    unit = coordinator.gateway.units[0]
    unit.capabilities._encode_uint(8, 3, steps)
    names = {e.translation_key for e in _entities("select", coordinator) if e._unit is unit}
    assert names == {"mode", "fan_speed"}
    assert len(_entities("climate", coordinator)) == 2


def test_unknown_fan_speed_steps_leave_out_the_fan_speed(coordinator):  # noqa: F811
    unit = coordinator.gateway.units[0]
    unit.capabilities._encode_uint(12, 3, 7)
    names = {e.translation_key for e in _entities("select", coordinator) if e._unit is unit}
    assert names == {"mode", "fan_direction"}
    assert len(_entities("climate", coordinator)) == 2


def test_auto_is_a_mode_with_a_setpoint(coordinator):  # noqa: F811
    climate = _entities("climate", coordinator)[0]
    set_status(climate._unit, mode=D3netOperationMode.AUTO)
    assert climate.hvac_mode == "heat_cool"
    assert "auto" not in climate.hvac_modes


def test_only_modes_the_unit_is_capable_of_are_offered(coordinator):  # noqa: F811
    unit = coordinator.gateway.units[0]
    # Cooling and fan only
    unit.capabilities._encode_uint(0, 5, 0b00011)
    climate = _entities("climate", coordinator)[0]
    assert climate.hvac_modes == ["off", "cool", "fan_only"]
    select = _entities("select", coordinator)[0]
    assert select.options == ["Cool", "Fan"]
