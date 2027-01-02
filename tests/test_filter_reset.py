"""The Filter Reset button. Needs Home Assistant."""

import json

import pytest

pytest.importorskip("homeassistant")

from homeassistant.exceptions import ServiceValidationError  # noqa: E402

from d3net.encoding import UnitHolding  # noqa: E402
from ha_helpers import LANGUAGES, poll, states  # noqa: E402


async def _press(hass):
    await hass.services.async_call(
        "button",
        "press",
        {"entity_id": "button.daikin_1_00_filter_reset"},
        blocking=True,
    )


def test_button_resets_without_changing_the_mode(with_entry, fake_client):
    async def test(hass, entry):
        fake_client.writes.clear()
        modes = [states(hass, entry)["Daikin 1-00"].state]
        await _press(hass)
        modes.append(states(hass, entry)["Daikin 1-00"].state)
        entry.runtime_data.gateway.units[0].holding._timeWrite -= 1000
        await poll(hass, entry)
        modes.append(states(hass, entry)["Daikin 1-00"].state)
        return modes

    assert with_entry(test) == ["cool"] * 3
    written = [UnitHolding(list(values)) for _, _, values in fake_client.writes]
    assert [holding.filter_reset for holding in written] == [True, False]


def test_button_says_why_it_cant_reset_in_auto_mode(with_entry, fake_client):
    async def test(hass, entry):
        fake_client.set_input(2001, [0x0213])
        await poll(hass, entry)
        fake_client.writes.clear()
        with pytest.raises(ServiceValidationError, match="in Auto mode"):
            await _press(hass)

    with_entry(test)
    assert fake_client.writes == []


@pytest.mark.parametrize("path", LANGUAGES, ids=lambda path: path.stem)
def test_error_is_in_every_language(path):
    messages = json.loads(path.read_text(encoding="utf-8"))["exceptions"]
    assert messages.keys() == {"filter_reset_in_auto_mode"}
    assert messages["filter_reset_in_auto_mode"]["message"].strip()
