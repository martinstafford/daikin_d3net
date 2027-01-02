"""Every platform sets up its entities. Needs Home Assistant."""

import asyncio
import importlib
import pathlib
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from custom_components.daikin_d3net import PLATFORMS  # noqa: E402
from custom_components.daikin_d3net.d3net.gateway import D3netGateway  # noqa: E402

# The property each platform's entities get their state from
STATE = {
    "binary_sensor": "is_on",
    "button": None,
    "climate": "hvac_mode",
    "number": "native_value",
    "select": "current_option",
    "sensor": "native_value",
    "switch": "is_on",
}


@pytest.fixture
def coordinator(fake_client):
    """Return a stand-in coordinator for a gateway with units 1-02 and 1-07."""
    fake_client.set_input(0, [1, 1 << 2 | 1 << 7])
    for index in (2, 7):
        # Every capability, 5 fan speeds and directions, 16 to 32 degrees
        fake_client.set_input(1000 + index * 3, [0xDD1F, 0x1020, 0x1020])
        # On, cooling, 24.0 setpoint, 23.2 room
        fake_client.set_input(2000 + index * 6, [1, 0x0202, 240, 0, 232, 0])
    return stand_in(fake_client)


def stand_in(fake_client):
    """Return a stand-in coordinator for the units of a gateway."""
    gateway = D3netGateway(fake_client)
    asyncio.run(gateway.async_setup())
    asyncio.run(gateway.async_update())
    return SimpleNamespace(
        gateway=gateway,
        system_name="Daikin System",
        config_entry=SimpleNamespace(entry_id="abc"),
        system_device_info={"name": "Daikin System"},
        device_name=lambda unit: f"Daikin {unit.unit_id}",
        device_info=lambda unit: {"name": f"Daikin {unit.unit_id}"},
    )


def _entities(platform, coordinator):
    module = importlib.import_module(f"custom_components.daikin_d3net.{platform}")
    entities = []
    entry = SimpleNamespace(runtime_data=coordinator)
    asyncio.run(module.async_setup_entry(None, entry, entities.extend))
    return entities


@pytest.mark.parametrize("platform", PLATFORMS)
def test_platform_sets_up_entities_with_a_state(platform, coordinator):
    entities = _entities(platform, coordinator)
    devices = {entity.device_info["name"] for entity in entities}
    assert devices - {"Daikin System"} == {"Daikin 1-02", "Daikin 1-07"}
    if STATE[platform]:
        for entity in entities:
            assert getattr(entity, STATE[platform]) is not None


def test_unique_ids_do_not_clash(coordinator):
    for platform in PLATFORMS:
        ids = [entity.unique_id for entity in _entities(platform, coordinator)]
        assert len(ids) == len(set(ids))


def test_filter_warning_is_listed_with_the_sensors(coordinator):
    # Home Assistant lists entities with a category separately
    categories = {
        entity.translation_key: entity.entity_category
        for entity in _entities("binary_sensor", coordinator)
        if entity.unique_id.startswith("Daikin 1-02 ")
    }
    assert categories["filter_warning"] is None
    assert categories["problem"] == "diagnostic"


def test_config_flow_imports():
    importlib.import_module("custom_components.daikin_d3net.config_flow")
