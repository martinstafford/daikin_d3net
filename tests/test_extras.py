"""Registers that only ventilation, water heating and other specialised units use."""

import asyncio

from modbus_connection import (
    IllegalDataAddressError,
    ModbusConnectionError,
    ModbusError,
)
import pytest

from conftest import CAPABILITY, add_unit
from d3net import gateway as gateway_module
from d3net.const import D3netFanSpeed, D3netVentilationMode, D3netVentilationRate
from d3net.encoding import (
    UnitCapability,
    UnitExtraCapability,
    UnitExtraHolding,
    UnitExtraStatus,
    UnitHolding,
    UnitStatus,
)
from d3net.gateway import D3netGateway

ORDINARY, HYDROBOX, VENTILATION, PLAIN_VENTILATION, HEATER = range(5)
# Heating water 35.5, cooling water -2.0, 45 degree storage requested, reheat on
HYDROBOX_STATUS = [355, 0x10000 - 20, 45 << 8 | 0b011, 0]


def set_units(fake_client):
    """Set up one unit of each kind."""
    fake_client.set_input(0, [1, 0b11111])
    for index in (ORDINARY, HYDROBOX, HEATER):
        # Units that heat water only have heating and cooling modes
        modes = CAPABILITY[0] if index == ORDINARY else 0b110
        add_unit(fake_client, index, [modes, *CAPABILITY[1:]])
    # Every capability. Cooling -5 to 20, heating 25 to 55
    fake_client.set_input(1400 + HYDROBOX * 4, [0b110110, 0x14FB, 0x3719])
    fake_client.set_input(2800 + HYDROBOX * 4, HYDROBOX_STATUS)
    # Leaving water, without limits for cooling
    fake_client.set_input(1400 + HEATER * 4, [0b10, 0, 0x3719])
    fake_client.set_input(2800 + HEATER * 4, [300, 0, 0, 0])
    # On, high rate, energy recovery
    fake_client.set_input(2000 + VENTILATION * 6, [7 << 12 | 1, 4, 0, 0, 0, 0])
    fake_client.set_input(2800 + VENTILATION * 4, [0, 0, 0, 2 << 6])
    # Without a mode or rate
    fake_client.set_input(2000 + PLAIN_VENTILATION * 6, [1, 4, 0, 0, 0, 0])


@pytest.fixture
def gateway(fake_client):
    set_units(fake_client)
    gateway = D3netGateway(fake_client)
    asyncio.run(gateway.async_setup())
    return gateway


def _properties(gateway):
    return [unit.extras.properties if unit.extras else None for unit in gateway.units]


def test_only_supported_properties_are_found(gateway):
    assert _properties(gateway) == [
        None,
        [
            "heating_water_setpoint",
            "cooling_water_setpoint",
            "low_noise",
            "reheat",
            "storage_setpoint",
        ],
        ["ventilation_mode"],
        None,
        ["heating_water_setpoint"],
    ]
    assert [unit.supports("ventilation_rate") for unit in gateway.units] == [
        False,
        False,
        True,
        False,
        False,
    ]


def test_ordinary_units_need_no_extra_reads(fake_client):
    set_units(fake_client)
    fake_client.set_input(0, [1, 1 << ORDINARY])
    asyncio.run(D3netGateway(fake_client).async_setup())
    # The system, and the unit's capabilities and status
    assert fake_client.reads == 3


@pytest.mark.parametrize(
    ("registers", "expected"),
    [
        (0b110, True),
        (0b1110, True),
        (1, False),
        (1 << 4, False),
        (1 << 11, False),
        (1 << 15, False),
    ],
)
def test_units_with_fan_or_dry_control_have_no_extras(registers, expected):
    assert UnitCapability([registers, 0, 0]).may_have_extras is expected


def test_decoding():
    capability = UnitExtraCapability([0b110110, 0x14FB, 0x3719])
    assert capability.cooling_water_limits == (-5, 20)
    assert capability.heating_water_limits == (25, 55)
    status = UnitExtraStatus(list(HYDROBOX_STATUS))
    assert status.heating_water_setpoint == 35.5
    assert status.cooling_water_setpoint == -2.0
    assert status.storage_setpoint == 45
    assert (status.reheat, status.storage_requested, status.low_noise) == (
        True,
        True,
        False,
    )


@pytest.mark.parametrize("index", [0, 1, 63])
def test_addresses_match_the_design_guide(index):
    # Register 30001 and 40001 are address 0
    assert UnitExtraCapability.address(index) == 31401 - 30001 + index * 4
    assert UnitExtraStatus.address(index) == 32801 - 30001 + index * 4
    assert UnitExtraHolding.address(index) == 42401 - 40001 + index * 4


def test_ventilation_rate_values_differ_between_status_and_holding():
    status, holding = UnitStatus([3 << 12, 4, 0, 0, 0, 0]), UnitHolding([0, 0, 0])
    assert status.ventilation_rate is D3netVentilationRate.LOW
    holding.sync(status, ["ventilation_rate"])
    assert holding.registers[0] == 2 << 12
    assert holding.ventilation_rate is D3netVentilationRate.LOW
    status.ventilation_rate = D3netVentilationRate.HIGH
    holding.sync(status, ["ventilation_rate"])
    assert holding.registers[0] == 7 << 12


def test_polling_copies_only_supported_status_to_holding(gateway, fake_client):
    asyncio.run(gateway.async_update())
    written = {address: values for _, address, values in fake_client.writes}
    # Without the storage request, which can't be set
    assert written[2400 + HYDROBOX * 4] == [355, 0x10000 - 20, 45 << 8 | 1, 0]
    assert written[2400 + VENTILATION * 4] == [0, 0, 0, 2 << 6]
    # Power and rate, without the mode that other units have
    assert written[2000 + VENTILATION * 3] == [7 << 12 | 1, 0, 0]
    assert written[2000 + PLAIN_VENTILATION * 3] == [1, 0, 0]
    assert 2400 not in written
    fake_client.writes.clear()
    asyncio.run(gateway.async_update())
    assert fake_client.writes == []


def test_command_changes_one_field_and_holds_off_polls(gateway, fake_client):
    extras = gateway.units[HYDROBOX].extras

    async def run():
        await gateway.async_update()
        fake_client.writes.clear()
        await extras.async_set(low_noise=True)
        # The unit hasn't reported it yet
        await gateway.async_update()

    asyncio.run(run())
    assert [(address, values) for _, address, values in fake_client.writes] == [
        (2400 + HYDROBOX * 4, [355, 0x10000 - 20, 45 << 8 | 0b101, 0])
    ]
    assert extras.status.low_noise


def test_command_before_the_first_poll_is_a_change(gateway, fake_client):
    # Holding already has the wanted value, but the unit was changed since
    fake_client.set_holding(2400 + VENTILATION * 4, [0, 0, 0, 3 << 6])
    extras = gateway.units[VENTILATION].extras
    asyncio.run(extras.async_set(ventilation_mode=D3netVentilationMode.BYPASS))
    assert [values[3] >> 6 for _, _, values in fake_client.writes] == [2, 3]


def test_failed_command_keeps_the_state(gateway, fake_client):
    extras = gateway.units[HYDROBOX].extras
    asyncio.run(gateway.async_update())
    fake_client.fail_writes = True
    with pytest.raises(ModbusError):
        asyncio.run(extras.async_set(low_noise=True))
    assert not extras.status.low_noise
    assert extras.holding is None


def test_unsupported_property_is_not_written(gateway, fake_client):
    with pytest.raises(ValueError):
        asyncio.run(gateway.units[HEATER].extras.async_set(reheat=True))
    assert fake_client.writes == []


@pytest.mark.parametrize("failure", ["unsupported", "error", "silent"])
def test_adapter_without_the_registers_still_works(fake_client, monkeypatch, failure):
    """Setup must not depend on registers that ordinary units don't need."""
    set_units(fake_client)
    monkeypatch.setattr(gateway_module, "EXTRAS_TIMEOUT", 0.2)
    read = fake_client.read_input_registers
    tried = []

    async def limited(address, count):
        if not (1400 <= address < 1656 or 2800 <= address < 3056):
            return await read(address, count)
        tried.append(address)
        if failure == "silent":
            await asyncio.sleep(60)
        if failure == "error":
            raise ModbusConnectionError("simulated read failure")
        raise IllegalDataAddressError

    monkeypatch.setattr(fake_client, "read_input_registers", limited)
    gateway = D3netGateway(fake_client)
    asyncio.run(gateway.async_setup())
    asyncio.run(gateway.async_update())
    assert _properties(gateway) == [None] * 5
    # Not tried for every unit, nor again when polling
    assert len(tried) <= 2


def test_fan_control_is_off_without_a_fan(gateway, fake_client):
    """4P642495-1A p34. It was on for every unit that heats or cools."""
    # An earlier version left it on
    fake_client.set_holding(2000 + HYDROBOX * 3, [0x61, 2, 240])
    asyncio.run(gateway.async_update())
    control = [
        UnitHolding([fake_client.holding[2000 + index * 3], 0, 0]).fan_control
        for index in (ORDINARY, HYDROBOX, HEATER)
    ]
    assert control == [True, False, False]
    with pytest.raises(ValueError, match="fan_speed"):
        asyncio.run(gateway.units[HYDROBOX].async_set(fan_speed=D3netFanSpeed.Low))


def test_unit_sends_extras_to_their_own_registers(gateway, fake_client):
    unit = gateway.units[HYDROBOX]
    asyncio.run(gateway.async_update())
    fake_client.writes.clear()
    asyncio.run(unit.async_set(low_noise=True))
    asyncio.run(unit.async_set(power=False))
    assert [address for _, address, _ in fake_client.writes] == [
        2400 + HYDROBOX * 4,
        2000 + HYDROBOX * 3,
    ]
    assert (unit.value("low_noise"), unit.value("power")) == (True, False)
    with pytest.raises(ValueError):
        asyncio.run(unit.async_set(low_noise=False, power=True))
