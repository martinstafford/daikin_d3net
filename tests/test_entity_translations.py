"""Names come from the translations, and icons are on the entities. Needs Home Assistant."""

import json
import pathlib

import pytest

pytest.importorskip("homeassistant")

from custom_components.daikin_d3net import PLATFORMS  # noqa: E402
from custom_components.daikin_d3net.const import ENTITY_ICONS  # noqa: E402
from test_entities import _entities, stand_in  # noqa: E402
from test_extras import set_units  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1] / "custom_components/daikin_d3net"
LANGUAGES = sorted((ROOT / "translations").glob("*.json"))


@pytest.fixture
def found(fake_client):
    """The entities of every kind of unit, by platform and translation key."""
    set_units(fake_client)
    # An ordinary unit with every capability
    fake_client.set_input(1000, [0xDD1F])
    coordinator = stand_in(fake_client)
    return {
        platform: {e.translation_key: e for e in _entities(platform, coordinator)}
        for platform in PLATFORMS
    }


def _load(path):
    return json.loads(path.read_text(encoding="utf-8"))["entity"]


@pytest.mark.parametrize("path", LANGUAGES, ids=lambda path: path.stem)
def test_every_entity_has_a_name_in_every_language(found, path):
    names = {
        platform: {key for key, value in keys.items() if value["name"].strip()}
        for platform, keys in _load(path).items()
    }
    # Climate is the main entity of a unit, so it has no name of its own
    found.pop("climate")
    assert names == {platform: set(entities) for platform, entities in found.items()}


def test_english_names_match_the_unique_ids(found):
    """So that entities keep the names, and new ones the ids, that they had."""
    found.pop("climate")
    english = _load(ROOT / "translations" / "en.json")
    for platform, entities in found.items():
        for key, entity in entities.items():
            if entity.unique_id.startswith("Daikin "):
                name = entity.unique_id.split(" ", 2)[2]
                assert english[platform][key]["name"] == name


def test_icons_are_on_the_entities(found):
    """Cards and templates can only use an icon that is in the state."""
    keys = {key for entities in found.values() for key in entities}
    assert set(ENTITY_ICONS) <= keys
    for entities in found.values():
        for key, entity in entities.items():
            assert key is None or entity.icon == ENTITY_ICONS.get(key, entity.icon)
    assert found["climate"][None].icon.startswith("mdi:")
