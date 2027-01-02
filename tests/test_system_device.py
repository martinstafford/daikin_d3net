"""The device for the adapter and all its units. Needs Home Assistant."""

import pytest

pytest.importorskip("homeassistant")

from homeassistant.helpers import (  # noqa: E402
    device_registry as dr,
    entity_registry as er,
)

from conftest import ON, add_unit  # noqa: E402
from custom_components.daikin_d3net.const import DOMAIN  # noqa: E402
from ha_helpers import OLD, add_entry, poll, states  # noqa: E402

CALLING = [1 << 7 | 1, *ON[1:]]


@pytest.fixture
def units(clients, fake_client):
    """Connect to a gateway with units 1-00 to 1-02, all calling."""
    fake_client.set_input(0, [1, 0b111])
    for index in range(3):
        add_unit(fake_client, index, status=CALLING)
    return fake_client


def _run(with_entry, *changes):
    """Return the system's states after setup and a poll, then after each change."""

    async def run(hass, entry):
        found = []
        for change in (None, *changes):
            if change:
                change()
                await poll(hass, entry)
            prefix = f"{entry.entry_id}_"
            found.append(
                {
                    unique_id.removeprefix(prefix): state
                    for unique_id, state in states(hass, entry).items()
                    if unique_id.startswith(prefix)
                }
            )
        return found

    return with_entry(run)


def test_units_are_connected_via_the_system(in_hass, units, caplog):
    async def run(hass):
        entry = await add_entry(hass, "Daikin", OLD)
        devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
        by_name = {device.name: device for device in devices}
        system = by_name.pop("Daikin System")
        assert system.identifiers == {(DOMAIN, entry.entry_id)}
        assert system.via_device_id is None
        assert set(by_name) == {"Daikin 1-00", "Daikin 1-01", "Daikin 1-02"}
        assert {d.via_device_id for d in by_name.values()} == {system.id}

    in_hass(run)
    assert "deprecated" not in caplog.text


def test_all_well(with_entry, units):
    (found,) = _run(with_entry)
    assert found["problem"].entity_id == "binary_sensor.daikin_system_problem"
    assert found["problem"].name == "Daikin System Problem"
    assert {key: state.state for key, state in found.items()} == {
        "units_calling": "3",
        "demand": "on",
        "filter_warning": "off",
        "problem": "off",
        "adapter_ready": "on",
        "other_controller": "off",
    }


def test_lost_unit_is_a_problem_and_not_counted(with_entry, units):
    _, lost = _run(with_entry, lambda: units.set_input(5, [0b010]))
    assert lost["units_calling"].state == "2"
    assert lost["problem"].state == "on"
    assert lost["problem"].attributes["units_without_contact"] == ["1-01"]
    assert lost["problem"].attributes["units_with_problem"] == []


def test_unit_error_is_a_problem(with_entry, units):
    units.set_input(3604, [0x5534, 1 << 8])
    (found,) = _run(with_entry)
    assert found["problem"].state == "on"
    assert found["problem"].attributes["units_with_problem"] == ["1-02"]


def test_no_demand_when_every_unit_is_off(with_entry, units):
    for index in range(3):
        units.set_input(2000 + index * 6, [0, *CALLING[1:]])
    (found,) = _run(with_entry)
    assert found["units_calling"].state == "0"
    assert found["demand"].state == "off"


def test_adapter_state(with_entry, units):
    _, found = _run(with_entry, lambda: units.set_input(0, [0b10]))
    assert found["adapter_ready"].state == "off"
    assert found["other_controller"].state == "on"


def test_every_unit_skipped_at_startup_is_reported_then_added(with_entry, units):
    units.set_input(5, [0b111])
    lost, back = _run(with_entry, lambda: units.set_input(5, [0]))
    assert lost["problem"].attributes["units_without_contact"] == [
        "1-00",
        "1-01",
        "1-02",
    ]
    assert back["units_calling"].state == "3"


def test_demand_groups_only_the_units_calling(with_entry, units):
    off = [0, *CALLING[1:]]
    every, two, one, none = _run(
        with_entry,
        lambda: units.set_input(2000, off),
        # Out of contact, so its last demand doesn't count
        lambda: units.set_input(5, [0b010]),
        lambda: units.set_input(2012, off),
    )
    members = [f"binary_sensor.daikin_1_0{index}_demand" for index in range(3)]
    found = [f["demand"].attributes["group_entities"] for f in (every, two, one, none)]
    assert found == [members, members[1:], members[2:], []]
    counts = [int(f["units_calling"].state) for f in (every, two, one, none)]
    assert counts == [len(group) for group in found]


def test_group_follows_a_renamed_sensor(in_hass, units):
    async def run(hass):
        await add_entry(hass, "Daikin", OLD)
        er.async_get(hass).async_update_entity(
            "binary_sensor.daikin_1_00_demand",
            new_entity_id="binary_sensor.lounge",
        )
        await hass.async_block_till_done()
        system = hass.states.get("binary_sensor.daikin_system_demand")
        assert system.attributes["group_entities"][0] == "binary_sensor.lounge"

    in_hass(run)


def test_problem_groups_only_the_affected_units(with_entry, units):
    well, error, lost, cleared = _run(
        with_entry,
        # A change of the normal operation bit has the errors read early
        lambda: (
            units.set_input(3604, [0x5534, 1 << 8]),
            units.set_input(2012, [CALLING[0] | 1 << 3, *CALLING[1:]]),
        ),
        lambda: units.set_input(5, [0b010]),
        lambda: (
            units.set_input(5, [0]),
            units.set_input(3604, [0x3030, 0]),
            units.set_input(2012, CALLING),
        ),
    )

    def members(found):
        return found["problem"].attributes["group_entities"]

    assert members(well) == []
    assert members(error) == ["binary_sensor.daikin_1_02_problem"]
    assert members(lost) == [
        "binary_sensor.daikin_1_01_communication",
        "binary_sensor.daikin_1_02_problem",
    ]
    assert members(cleared) == []
    assert [f["problem"].state for f in (well, error, lost, cleared)] == [
        "off",
        "on",
        "on",
        "off",
    ]


def test_filter_warning_groups_only_the_units_with_one(with_entry, units):
    dirty = [CALLING[0], CALLING[1] | 1 << 4, *CALLING[2:]]
    clean, two, one, cleaned = _run(
        with_entry,
        lambda: (units.set_input(2000, dirty), units.set_input(2006, dirty)),
        # Out of contact, so its last warning doesn't count
        lambda: units.set_input(5, [0b010]),
        lambda: units.set_input(2000, CALLING),
    )
    found = [f["filter_warning"] for f in (clean, two, one, cleaned)]
    assert [state.state for state in found] == ["off", "on", "on", "off"]
    members = [f"binary_sensor.daikin_1_0{index}_filter_warning" for index in (0, 1)]
    assert [state.attributes["group_entities"] for state in found] == [
        [],
        members,
        members[:1],
        [],
    ]
    assert found[0].entity_id == "binary_sensor.daikin_system_filter_warning"
    assert found[0].name == "Daikin System Filter Warning"
    assert found[0].attributes["icon"] == "mdi:air-filter"
