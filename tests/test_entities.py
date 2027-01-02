"""Every platform sets up its entities. Needs Home Assistant."""

import importlib

import pytest

pytest.importorskip("homeassistant")

from custom_components.daikin_d3net import PLATFORMS  # noqa: E402
from ha_helpers import entities_of  # noqa: E402

# The property each platform's entities get their state from. Fan is only for
# ventilation units, and is in test_fan.py.
STATE = {
    "binary_sensor": "is_on",
    "button": None,
    "climate": "hvac_mode",
    "number": "native_value",
    "select": "current_option",
    "sensor": "native_value",
    "switch": "is_on",
}


def test_every_platform_is_covered():
    assert {*STATE, "fan"} == set(PLATFORMS)


@pytest.mark.parametrize("platform", STATE)
def test_platform_sets_up_entities_with_a_state(platform, coordinator):
    entities = entities_of(platform, coordinator)
    devices = {entity.device_info["name"] for entity in entities}
    assert devices - {"Daikin System"} == {"Daikin 1-02", "Daikin 1-07"}
    if STATE[platform]:
        for entity in entities:
            assert getattr(entity, STATE[platform]) is not None


def test_unique_ids_do_not_clash(coordinator):
    for platform in PLATFORMS:
        ids = [entity.unique_id for entity in entities_of(platform, coordinator)]
        assert len(ids) == len(set(ids))


def test_filter_warning_is_listed_with_the_sensors(coordinator):
    # Home Assistant lists entities with a category separately
    categories = {
        entity.translation_key: entity.entity_category
        for entity in entities_of("binary_sensor", coordinator)
        if entity.unique_id.startswith("Daikin 1-02 ")
    }
    assert categories["filter_warning"] is None
    assert categories["problem"] == "diagnostic"


def test_config_flow_imports():
    importlib.import_module("custom_components.daikin_d3net.config_flow")
