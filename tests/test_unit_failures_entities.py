"""Only the entities of a unit without a valid answer are unavailable. Needs Home Assistant."""

import pytest

pytest.importorskip("homeassistant")

from homeassistant.const import STATE_UNAVAILABLE  # noqa: E402
from modbus_connection import ServerDeviceFailureError  # noqa: E402

from conftest import add_unit  # noqa: E402
from ha_helpers import poll, states  # noqa: E402


def test_other_units_stay_available(with_entry, fake_client):
    fake_client.set_input(0, [1, 0b11])
    add_unit(fake_client, 1)

    async def step(hass, entry):
        fake_client.fail_read(2006, ServerDeviceFailureError(), register_type="input")
        await poll(hass, entry)
        found = states(hass, entry)
        assert found["Daikin 1-01"].state == STATE_UNAVAILABLE
        assert found["Daikin 1-00"].state == "cool"

    with_entry(step)
