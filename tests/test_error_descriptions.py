"""Meanings of the error codes, in every language. Needs Home Assistant."""

import asyncio
import json
import pathlib
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from homeassistant.helpers.translation import async_get_translations  # noqa: E402

from custom_components.daikin_d3net.const import DOMAIN  # noqa: E402
from custom_components.daikin_d3net.d3net.const import (  # noqa: E402
    D3netCoolHeatMaster,
)
from custom_components.daikin_d3net.d3net.encoding import UnitError  # noqa: E402
from custom_components.daikin_d3net.sensor import (  # noqa: E402
    D3netSensorErrorDescription,
)
from test_config_flow import home_assistant  # noqa: E402

TRANSLATIONS = ROOT / "custom_components" / "daikin_d3net" / "translations"
LANGUAGES = sorted(TRANSLATIONS.glob("*.json"))


def _meanings(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["entity"]["sensor"]["error_description"]["state"]


def _sensor(errors):
    unit = SimpleNamespace(errors=errors)
    coordinator = SimpleNamespace(
        device_name=lambda unit: "Daikin 1-00", device_info=lambda unit: {}
    )
    return D3netSensorErrorDescription(coordinator, unit)


@pytest.mark.parametrize("path", LANGUAGES, ids=lambda path: path.stem)
def test_every_language_has_every_code(path):
    meanings = _meanings(path)
    assert set(meanings) == set(_meanings(TRANSLATIONS / "en.json"))
    assert all(meaning.strip() for meaning in meanings.values())


@pytest.mark.parametrize("path", LANGUAGES, ids=lambda path: path.stem)
def test_every_language_has_the_cool_heat_master_states(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    states = data["entity"]["sensor"]["cool_heat_master"]["state"]
    assert set(states) == {state.name.lower() for state in D3netCoolHeatMaster}


@pytest.mark.parametrize(
    ("errors", "state"),
    [
        (None, None),
        (UnitError([0x3030, 0]), "none"),
        (UnitError([0x5534, 1 << 8]), "u4"),
        (UnitError([0x3641, 1 << 8]), "6a"),
        (UnitError([0x5A5A, 1 << 8]), "zz"),
    ],
)
def test_state(errors, state):
    assert _sensor(errors).native_value == state


@pytest.mark.parametrize("path", LANGUAGES, ids=lambda path: path.stem)
def test_home_assistant_loads_the_meanings(tmp_path, path):
    (tmp_path / "custom_components").symlink_to(ROOT / "custom_components")

    async def run():
        async with home_assistant(tmp_path) as hass:
            return await async_get_translations(hass, path.stem, "entity", [DOMAIN])

    loaded = asyncio.run(run())
    key = f"component.{DOMAIN}.entity.sensor.error_description.state.u4"
    assert loaded[key] == _meanings(path)["u4"]
