"""Entities of specialised units, and the ones hidden from others. Needs Home Assistant."""

import asyncio

import pytest

pytest.importorskip("homeassistant")

from test_config_flow import (  # noqa: E402, F401
    OLD,
    add_entry,
    clients,
    home_assistant,
    states,
)
from test_extras import HYDROBOX, set_units  # noqa: E402

WATER = {"Heating Water Setpoint", "Cooling Water Setpoint"}
HOT_WATER = {"Hot Water Setpoint", "Hot Water Reheat", "Hot Water Requested"}
VENTILATION = {"Ventilation Mode", "Ventilation Rate"}
EXTRAS = WATER | HOT_WATER | VENTILATION | {"Low Noise"}


@pytest.fixture
def units(clients, fake_client):  # noqa: F811
    set_units(fake_client)
    return fake_client


def _run(tmp_path, step):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            return await step(hass, entry)

    return asyncio.run(run())


async def _states(hass, entry):
    return states(hass, entry)


def _of(found, unit):
    prefix = f"Daikin {unit}"
    return {
        key.removeprefix(prefix).strip(): state.state
        for key, state in found.items()
        if key.startswith(prefix)
    }


def test_only_supported_entities_exist(tmp_path, units, caplog):
    found = _run(tmp_path, _states)
    assert EXTRAS.isdisjoint(_of(found, "1-00"))
    assert EXTRAS & _of(found, "1-01").keys() == EXTRAS - VENTILATION
    assert EXTRAS & _of(found, "1-02").keys() == VENTILATION
    assert EXTRAS.isdisjoint(_of(found, "1-03"))
    assert EXTRAS & _of(found, "1-04").keys() == {"Heating Water Setpoint"}
    # Specialised units that heat keep what ordinary units have, without a fan
    fan = {"Fan Speed", "Fan Direction"}
    assert _of(found, "1-00").keys() - fan < _of(found, "1-01").keys()
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


def test_ventilation_unit_has_no_heating_or_cooling_entities(tmp_path, units):
    found = _of(_run(tmp_path, _states), "1-02")
    assert found.pop("Filter Reset") == "unknown"
    assert found == {
        "Power": "on",
        "State": "Ventilation",
        "Ventilation Mode": "Energy Recovery",
        "Ventilation Rate": "High",
        "Filter Warning": "off",
        "Problem": "off",
        "Communication": "on",
        "Error Code": "None",
        "Error Description": "none",
    }


def test_states_of_a_water_heating_unit(tmp_path, units):
    found = _of(_run(tmp_path, _states), "1-01")
    assert {name: found[name] for name in EXTRAS - VENTILATION} == {
        "Heating Water Setpoint": "35.5",
        "Cooling Water Setpoint": "-2.0",
        "Hot Water Setpoint": "45",
        "Hot Water Reheat": "on",
        "Hot Water Requested": "on",
        "Low Noise": "off",
    }


def test_commands(tmp_path, units):
    async def step(hass, entry):
        for domain, service, entity, data in (
            ("number", "set_value", "1_01_heating_water_setpoint", {"value": 40.5}),
            ("number", "set_value", "1_01_hot_water_setpoint", {"value": 50}),
            ("switch", "turn_off", "1_01_hot_water_reheat", {}),
            ("switch", "turn_on", "1_01_low_noise", {}),
            ("select", "select_option", "1_02_ventilation_mode", {"option": "Bypass"}),
            ("select", "select_option", "1_02_ventilation_rate", {"option": "Low"}),
        ):
            await hass.services.async_call(
                domain,
                service,
                {"entity_id": f"{domain}.daikin_{entity}", **data},
                blocking=True,
            )
        return states(hass, entry)

    found = _run(tmp_path, step)
    assert [units.holding[2400 + HYDROBOX * 4 + i] for i in range(4)] == [
        405, 0x10000 - 20, 50 << 8 | 0b100, 0,
    ]
    assert units.holding[2400 + 2 * 4 + 3] == 3 << 6
    assert units.holding[2000 + 2 * 3] == 2 << 12 | 1
    assert _of(found, "1-02")["Ventilation Mode"] == "Bypass"
    assert _of(found, "1-02")["Ventilation Rate"] == "Low"


def test_applied_unit_has_no_room_temperature(tmp_path, units):
    """It has neither a temperature, a setpoint nor limits for one."""
    units.set_input(1000 + 4 * 3, [0b110, 0, 0])
    units.set_input(2000 + 4 * 6, [1, 0x0202, 0, 0, 0, 0])

    async def step(hass, entry):
        return states(hass, entry)

    found = _run(tmp_path, step)
    applied = _of(found, "1-04")
    assert {"Temperature", "Setpoint"}.isdisjoint(applied)
    assert {"Mode", "Power", "Heating Water Setpoint"} < applied.keys()
    climate = found["Daikin 1-04"]
    assert climate.state == "cool"
    assert climate.attributes.get("current_temperature") is None
    assert "temperature" not in climate.attributes
    # Unlike a hydrobox
    assert {"Temperature", "Setpoint"} < _of(found, "1-01").keys()
