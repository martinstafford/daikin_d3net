"""The Fan entity of ventilation units. Needs Home Assistant."""

import pytest

pytest.importorskip("homeassistant")

from homeassistant.components.fan import FanEntityFeature  # noqa: E402
from homeassistant.exceptions import (  # noqa: E402
    HomeAssistantError,
    ServiceValidationError,
)

from ha_helpers import poll, states  # noqa: E402
from test_extras import PLAIN_VENTILATION, VENTILATION, set_units  # noqa: E402

FAN = "fan.daikin_1_02"
ON_OFF = FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF
# The first holding register has the power and rate, and the last one the mode
CONTROL = 2000 + VENTILATION * 3
MODE = 2400 + VENTILATION * 4 + 3
LOW, HIGH = 2 << 12, 7 << 12


@pytest.fixture
def units(clients, fake_client):
    set_units(fake_client)
    return fake_client


def _turn_off(units):
    """Turn off the unit at a wall controller."""
    units.set_input(2000 + VENTILATION * 6, [HIGH, 4, 0, 0, 0, 0])


async def _call(hass, service, **data):
    await hass.services.async_call(
        "fan", service, {"entity_id": FAN, **data}, blocking=True
    )


def test_only_ventilation_units_have_a_fan(with_entry, units):
    async def step(hass, entry):
        found = states(hass, entry)
        fans = {
            key: state
            for key, state in found.items()
            if state.entity_id.startswith("fan.")
        }
        assert fans.keys() == {"Daikin 1-02", "Daikin 1-03"}

        fan = fans["Daikin 1-02"]
        assert (fan.entity_id, fan.name, fan.state) == (FAN, "Daikin 1-02", "on")
        assert fan.attributes["supported_features"] == (
            ON_OFF | FanEntityFeature.SET_SPEED | FanEntityFeature.PRESET_MODE
        )
        assert fan.attributes["percentage"] == 100
        assert fan.attributes["percentage_step"] == 50
        assert fan.attributes["preset_mode"] == "Energy Recovery"
        assert fan.attributes["preset_modes"] == ["Auto", "Energy Recovery", "Bypass"]
        assert fan.attributes["icon"] == "mdi:weather-windy"

        # Without a rate or mode it can only be turned on and off
        plain = fans["Daikin 1-03"]
        assert plain.state == "on"
        assert plain.attributes["supported_features"] == ON_OFF
        assert "percentage" not in plain.attributes

    with_entry(step)


def test_off_at_the_wall(with_entry, units):
    """It is off although the unit still has a rate and a mode."""

    async def step(hass, entry):
        _turn_off(units)
        await poll(hass, entry)
        fan = hass.states.get(FAN)
        assert fan.state == "off"
        assert fan.attributes["percentage"] == 0
        assert fan.attributes["preset_mode"] == "Energy Recovery"
        assert fan.attributes["icon"] == "mdi:power-standby"

    with_entry(step)


@pytest.mark.parametrize(
    ("service", "data", "control", "mode"),
    [
        ("turn_on", {}, HIGH | 1, 2),
        ("turn_on", {"percentage": 50}, LOW | 1, 2),
        ("turn_on", {"percentage": 50, "preset_mode": "Bypass"}, LOW | 1, 3),
        ("turn_on", {"percentage": 0, "preset_mode": "Bypass"}, HIGH, 2),
        ("set_percentage", {"percentage": 1}, LOW | 1, 2),
        ("set_percentage", {"percentage": 51}, HIGH | 1, 2),
        ("increase_speed", {}, LOW | 1, 2),
        ("set_preset_mode", {"preset_mode": "Auto"}, HIGH, 1),
    ],
)
def test_commands_while_off(with_entry, units, service, data, control, mode):
    async def step(hass, entry):
        _turn_off(units)
        await poll(hass, entry)
        await _call(hass, service, **data)
        assert units.holding[CONTROL] == control
        assert units.holding[MODE] == mode << 6
        fan = hass.states.get(FAN)
        assert fan.state == ("on" if control & 1 else "off")
        rate = 50 if control & HIGH == LOW else 100
        assert fan.attributes["percentage"] == (rate if control & 1 else 0)

    with_entry(step)


@pytest.mark.parametrize(
    ("service", "data", "control"),
    [
        ("turn_off", {}, HIGH),
        ("set_percentage", {"percentage": 0}, HIGH),
        ("set_percentage", {"percentage": 50}, LOW | 1),
        ("decrease_speed", {}, LOW | 1),
    ],
)
def test_commands_while_on(with_entry, units, service, data, control):
    async def step(hass, entry):
        await _call(hass, service, **data)
        assert units.holding[CONTROL] == control

    with_entry(step)


def test_other_entities_follow(with_entry, units):
    async def step(hass, entry):
        await _call(hass, "turn_on", percentage=50, preset_mode="Bypass")
        found = states(hass, entry)
        assert found["Daikin 1-02 Ventilation Rate"].state == "Low"
        assert found["Daikin 1-02 Ventilation Mode"].state == "Bypass"
        await _call(hass, "turn_off")
        assert states(hass, entry)["Daikin 1-02 Power"].state == "off"

    with_entry(step)


def test_unit_without_a_rate_or_mode(with_entry, units):
    async def step(hass, entry):
        plain = {"entity_id": "fan.daikin_1_03"}
        control = 2000 + PLAIN_VENTILATION * 3
        await hass.services.async_call("fan", "turn_off", plain, blocking=True)
        assert units.holding[control] == 0
        await hass.services.async_call("fan", "turn_on", plain, blocking=True)
        assert units.holding[control] == 1

    with_entry(step)


def test_failures(with_entry, units):
    async def step(hass, entry):
        with pytest.raises(ServiceValidationError):
            await _call(hass, "set_preset_mode", preset_mode="Breeze")
        units.fail_writes = True
        with pytest.raises(HomeAssistantError, match="^Daikin 1-02: "):
            await _call(hass, "turn_off")
        assert hass.states.get(FAN).state == "on"

    with_entry(step)
