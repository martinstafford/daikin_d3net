"""Entities are named after their device, also when it was renamed. Needs Home Assistant."""

import asyncio

import pytest

pytest.importorskip("homeassistant")

from homeassistant.exceptions import HomeAssistantError  # noqa: E402
from homeassistant.helpers import (  # noqa: E402
    device_registry as dr,
    entity_registry as er,
)

from custom_components.daikin_d3net.entity import (  # noqa: E402
    D3netEntity,
    D3netSystemEntity,
)
from test_config_flow import (  # noqa: E402, F401
    OLD,
    add_entry,
    clients,
    home_assistant,
    states,
)


@pytest.fixture
def unit(clients, fake_client):  # noqa: F811
    """A unit that can gain Low Noise, as it only heats and cools."""
    fake_client.set_input(1000, [0b110, 0x1220, 0x0E1C])
    return fake_client


def _run(tmp_path, step):
    async def run():
        async with home_assistant(tmp_path) as hass:
            entry = await add_entry(hass, "Daikin", OLD)
            await entry.runtime_data.async_refresh()
            await hass.async_block_till_done()
            await step(hass, entry)

    asyncio.run(run())


def _entries(hass, entry):
    return {
        entity.unique_id: entity
        for entity in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


def _rename(hass, entry, old, new):
    devices = dr.async_get(hass)
    (device,) = (
        device
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id)
        if device.name == old
    )
    devices.async_update_device(device.id, name_by_user=new)


async def _reload(hass, entry):
    await hass.config_entries.async_reload(entry.entry_id)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


def test_names_and_ids_without_a_rename(tmp_path, unit):
    async def step(hass, entry):
        found = states(hass, entry)
        for unique_id, entity_id, name in (
            ("Daikin 1-00", "climate.daikin_1_00", "Daikin 1-00"),
            ("Daikin 1-00 Power", "switch.daikin_1_00_power", "Daikin 1-00 Power"),
            (
                f"{entry.entry_id}_demand",
                "binary_sensor.daikin_system_demand",
                "Daikin System Demand",
            ),
        ):
            state = found[unique_id]
            assert (state.entity_id, state.name) == (entity_id, name)

    _run(tmp_path, step)


def test_new_entity_uses_the_name_of_a_renamed_device(tmp_path, unit):
    async def step(hass, entry):
        before = _entries(hass, entry)
        _rename(hass, entry, "Daikin 1-00", "Lounge")
        unit.set_input(1400, [0b100])
        await _reload(hass, entry)
        after = _entries(hass, entry)
        assert after.keys() - before.keys() == {"Daikin 1-00 Low Noise"}
        assert after["Daikin 1-00 Low Noise"].entity_id == "switch.lounge_low_noise"
        found = states(hass, entry)
        assert found["Daikin 1-00 Low Noise"].name == "Lounge Low Noise"
        assert found["Daikin 1-00 Power"].name == "Lounge Power"
        assert found["Daikin 1-00"].name == "Lounge"

    _run(tmp_path, step)


def test_system_entities_follow_their_device(tmp_path, unit):
    async def step(hass, entry):
        _rename(hass, entry, "Daikin System", "Plant")
        await _reload(hass, entry)
        assert states(hass, entry)[f"{entry.entry_id}_demand"].name == "Plant Demand"

    _run(tmp_path, step)


def test_update_from_names_with_the_original_prefix(tmp_path, unit):
    """Entities from before this was changed keep their ids and the user's names."""

    def old_name(self):
        if isinstance(self, D3netSystemEntity):
            name = self.translation_key.replace("_", " ").title()
            return f"{self.coordinator.system_name} {name}"
        return self._attr_unique_id

    async def step(hass, entry):
        registry = er.async_get(hass)
        _rename(hass, entry, "Daikin 1-00", "Lounge")
        _rename(hass, entry, "Daikin System", "Plant")
        registry.async_update_entity(
            "switch.daikin_1_00_power", new_entity_id="switch.my_power"
        )
        registry.async_update_entity("sensor.daikin_1_00_state", name="My State")
        # Added after the rename, so it gets both names
        unit.set_input(1400, [0b100])
        await _reload(hass, entry)
        before = _entries(hass, entry)
        low_noise = states(hass, entry)["Daikin 1-00 Low Noise"]
        assert low_noise.name == "Lounge Daikin 1-00 Low Noise"

        old_names.undo()
        await _reload(hass, entry)
        after = _entries(hass, entry)
        assert {key: e.entity_id for key, e in after.items()} == {
            key: e.entity_id for key, e in before.items()
        }
        names = {key: state.name for key, state in states(hass, entry).items()}
        assert names["Daikin 1-00"] == "Lounge"
        assert names["Daikin 1-00 Power"] == "Lounge Power"
        assert names["Daikin 1-00 State"] == "Lounge My State"
        assert names["Daikin 1-00 Low Noise"] == "Lounge Low Noise"
        assert names[f"{entry.entry_id}_demand"] == "Plant Demand"
        # What Home Assistant's option to recreate entity ids gives
        entity_id = registry.async_regenerate_entity_id(after["Daikin 1-00 Low Noise"])
        assert entity_id == "switch.lounge_low_noise"

    # Separate from the monkeypatch fixture, which the gateway stand-in uses
    with pytest.MonkeyPatch.context() as old_names:
        for base in (D3netEntity, D3netSystemEntity):
            old_names.setattr(
                base, "has_entity_name", property(lambda self: False), raising=False
            )
            old_names.setattr(base, "name", property(old_name), raising=False)
        _run(tmp_path, step)


@pytest.mark.parametrize(
    ("domain", "entity_id", "name"),
    [
        ("switch", "switch.daikin_1_00_power", "Lounge Power"),
        ("climate", "climate.daikin_1_00", "Lounge"),
    ],
)
def test_failed_command_names_the_device(tmp_path, unit, domain, entity_id, name):
    async def step(hass, entry):
        _rename(hass, entry, "Daikin 1-00", "Lounge")
        await hass.async_block_till_done()
        unit.fail_writes = True
        with pytest.raises(HomeAssistantError, match=f"^{name}: "):
            await hass.services.async_call(
                domain, "turn_off", {"entity_id": entity_id}, blocking=True
            )

    _run(tmp_path, step)
