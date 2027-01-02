"""Holding registers kept in sync with status while polling (CB13A033 p13).

The DTA116A51 only sends a command when a holding register value changes, and
changes made at a wall controller don't update the holding registers. The BMS
has to copy status into holding when it reads status, "otherwise an operation
from the HA system will be ignored".
"""

import asyncio

from modbus_connection import ModbusError
import pytest

from conftest import CAPABILITY, HOLDING_OFF, HOLDING_ON, STATUS_OFF, STATUS_ON, regs
from d3net.const import (
    D3netFanDirection,
    D3netFanSpeed,
    D3netOperationMode,
    D3netVentilationRate,
)
from d3net.encoding import UnitCapability, UnitHolding, UnitStatus
from d3net.gateway import (
    FILTER_RESET_TIME,
    REPORT_TIMEOUT,
    D3netGateway,
    D3netUnit,
    FilterResetError,
)

PROPS = ["power", "fan_direct", "fan_speed", "operating_mode", "temp_setpoint"]


def _unit(fake_client, status: str, holding: str, **timing: float) -> D3netUnit:
    fake_client.set_input(2000, regs(status))
    fake_client.set_holding(2000, regs(holding))
    gateway = D3netGateway(fake_client, **timing)
    return D3netUnit(
        gateway, 0, UnitCapability(list(CAPABILITY)), UnitStatus(regs(status))
    )


@pytest.mark.parametrize(
    ("holding", "status", "dirty"),
    [
        (HOLDING_ON, STATUS_OFF, True),
        (HOLDING_ON, STATUS_ON, False),
        (HOLDING_OFF, STATUS_OFF, False),
    ],
)
def test_sync_is_only_dirty_when_it_changes_something(holding, status, dirty):
    registers = UnitHolding(regs(holding))
    registers.sync(UnitStatus(regs(status)), PROPS)
    assert registers.dirty is dirty


def test_poll_after_wall_change_syncs_holding_once(fake_client):
    # HA last turned the unit on; it has since been turned off at the wall.
    unit = _unit(fake_client, STATUS_OFF, HOLDING_ON)

    asyncio.run(unit.async_update())

    # One write, copying the unit's state: only the power bit changes.
    assert [(address, values) for _, address, values in fake_client.writes] == [
        (2000, regs(HOLDING_OFF))
    ]

    # Nothing more to do on later polls, and holding isn't re-read.
    asyncio.run(unit.async_update())
    assert len(fake_client.writes) == 1
    assert len(fake_client.holding_reads) == 1


def test_poll_in_sync_writes_nothing(fake_client):
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)

    asyncio.run(unit.async_update())
    asyncio.run(unit.async_update())

    assert fake_client.writes == []
    assert len(fake_client.holding_reads) == 1


def test_command_after_wall_change_is_a_single_write(fake_client):
    """The failure case from #16, with the poll in between.

    HA turned the unit on, someone turned it off at the wall, a poll saw that,
    and HA turns it on again. The command must be a real change of the holding
    register, not a sync write followed by a write back to the old value.
    """
    unit = _unit(fake_client, STATUS_OFF, HOLDING_ON)
    asyncio.run(unit.async_update())
    fake_client.writes.clear()

    async def turn_on():
        await unit.async_set(power=True)

    asyncio.run(turn_on())
    assert [UnitHolding(values).power for _, _, values in fake_client.writes] == [True]


def test_no_sync_while_a_command_is_pending(fake_client):
    # Right after a command the unit still reports its old state. A poll then
    # must not copy that back into holding, which would cancel the command.
    unit = _unit(fake_client, STATUS_OFF, HOLDING_OFF)

    async def turn_on_then_poll():
        await unit.async_set(power=True)
        await unit.async_update()

    asyncio.run(turn_on_then_poll())
    assert [UnitHolding(values).power for _, _, values in fake_client.writes] == [True]
    assert fake_client.holding[2000] & 1  # still on


@pytest.mark.parametrize(("report_timeout", "kept"), [(10, True), (5, False)])
def test_polls_keep_a_command_for_as_long_as_the_gateway_is_told(
    fake_client, report_timeout, kept
):
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON, report_timeout=report_timeout)

    async def run():
        await unit.async_set(power=False)
        await _poll(unit, fake_client, 7)

    asyncio.run(run())
    assert unit.status.power is not kept


def test_failed_sync_is_retried_on_the_next_poll(fake_client):
    unit = _unit(fake_client, STATUS_OFF, HOLDING_ON)

    fake_client.fail_writes = True
    asyncio.run(unit.async_update())  # must not raise
    assert unit.status.power is False
    assert fake_client.writes == []

    fake_client.fail_writes = False
    asyncio.run(unit.async_update())
    assert [values for _, _, values in fake_client.writes] == [regs(HOLDING_OFF)]
    # Holding was read again after the failure.
    assert len(fake_client.holding_reads) == 2


def test_failed_command_does_not_hide_a_later_change(fake_client):
    """A failed command used to stop polls from copying status to holding.

    The unit is then turned off at the wall, so turning it on has to write off
    first. Otherwise holding already has on, and the command is ignored.
    """
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)
    asyncio.run(unit.async_update())

    fake_client.fail_writes = True
    with pytest.raises(ModbusError):
        asyncio.run(unit.async_set(power=False))
    assert unit.status.power
    fake_client.fail_writes = False

    fake_client.set_input(2000, regs(STATUS_OFF))
    asyncio.run(unit.async_update())
    asyncio.run(unit.async_set(power=True))
    powers = [UnitHolding(values).power for _, _, values in fake_client.writes]
    assert powers == [False, True]


def test_command_during_a_poll_keeps_its_result(shared_gateway):
    """A poll that was already reading the old state used to replace the new one."""
    fake_client = shared_gateway.fake
    fake_client.set_input(2000, regs(STATUS_OFF))
    fake_client.set_holding(2000, regs(HOLDING_OFF))
    gateway = D3netGateway(shared_gateway.connect().for_unit(1))
    unit = D3netUnit(
        gateway, 0, UnitCapability(list(CAPABILITY)), UnitStatus(regs(STATUS_OFF))
    )

    async def run():
        await unit.async_update()
        shared_gateway.hold = 2000
        poll = asyncio.create_task(unit.async_update())
        await shared_gateway.held.wait()
        command = asyncio.create_task(unit.async_set(power=True))
        await asyncio.sleep(0.02)
        shared_gateway.release.set()
        await asyncio.gather(poll, command)

    asyncio.run(run())
    assert unit.status.power
    assert fake_client.holding[2000] & 1


@pytest.mark.parametrize("ended_by", ["poll", "command", "restart"])
def test_filter_reset_is_ended_by_the_next_sync(fake_client, ended_by):
    """The filter sign never comes back while the reset is left on."""
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)

    def resets():
        return [UnitHolding(values).filter_reset for _, _, values in fake_client.writes]

    asyncio.run(unit.async_update())
    fake_client.writes.clear()
    asyncio.run(unit.async_reset_filter())
    # Polls leave it on for a while
    asyncio.run(unit.async_update())
    assert resets() == [True]

    if ended_by == "command":
        asyncio.run(unit.async_set(power=False))
    else:
        if ended_by == "poll":
            unit.holding._timeWrite -= FILTER_RESET_TIME + 1
        else:
            unit = D3netUnit(
                D3netGateway(fake_client), 0, unit.capabilities, unit.status
            )
        asyncio.run(unit.async_update())
    # A command ends it in a write of its own first
    assert resets()[:2] == [True, False]
    assert not any(resets()[1:])


# The second register of unit 1-06, which these cleared the filter sign of on
# 2 January 2027. Its heat/cool selector was 1.
SELECTOR_1 = HOLDING_ON.replace("0000001000000010", "0000000100000010")
RESET = (2000, regs(HOLDING_ON.replace("0000001000000010", "0000001011110010")))
ENDED = (2000, regs(SELECTOR_1))


def _writes(fake_client):
    return [(address, list(values)) for _, address, values in fake_client.writes]


def _poll_later(unit):
    """Poll once a filter reset had enough time."""
    if unit.holding:
        unit.holding._timeWrite -= FILTER_RESET_TIME + 1
    asyncio.run(unit.async_update())


def test_filter_reset_changes_only_the_selector_with_it(fake_client):
    unit = _unit(fake_client, STATUS_ON, SELECTOR_1)

    asyncio.run(unit.async_reset_filter())
    assert _writes(fake_client) == [RESET]

    _poll_later(unit)
    _poll_later(unit)
    assert _writes(fake_client) == [RESET, ENDED]


@pytest.mark.parametrize(("before", "during"), [(0, 2), (1, 2), (2, 1)])
def test_filter_reset_always_changes_the_selector(before, during):
    """Also when it was never set. It is then left on 1, like the others."""
    holding = UnitHolding(regs(HOLDING_ON))
    holding.heat_cool_selector = before

    holding.filter_reset = True
    assert holding.heat_cool_selector == during
    holding.filter_reset = False
    assert holding.heat_cool_selector == (before or 1)


def test_command_during_a_filter_reset_ends_it(fake_client):
    unit = _unit(fake_client, STATUS_ON, SELECTOR_1)
    asyncio.run(unit.async_reset_filter())

    asyncio.run(unit.async_set(temp_setpoint=25))
    last = UnitHolding(_writes(fake_client)[-1][1])
    assert (last.filter_reset, last.heat_cool_selector) == (False, 1)
    assert last.temp_setpoint == 25


def test_second_press_during_a_filter_reset_does_nothing(fake_client):
    unit = _unit(fake_client, STATUS_ON, SELECTOR_1)
    asyncio.run(unit.async_reset_filter())
    asyncio.run(unit.async_reset_filter())
    assert _writes(fake_client) == [RESET]


def test_filter_reset_is_ended_after_a_restart(fake_client):
    unit = _unit(fake_client, STATUS_ON, SELECTOR_1)
    asyncio.run(unit.async_reset_filter())

    # The registers in the adapter are all that is left of it
    restarted = D3netUnit(
        D3netGateway(fake_client),
        0,
        UnitCapability(list(CAPABILITY)),
        UnitStatus(regs(STATUS_ON)),
    )
    asyncio.run(restarted.async_update())
    assert _writes(fake_client) == [RESET, ENDED]


def test_end_of_a_filter_reset_is_tried_again(fake_client):
    unit = _unit(fake_client, STATUS_ON, SELECTOR_1)
    asyncio.run(unit.async_reset_filter())

    fake_client.fail_writes = True
    _poll_later(unit)
    fake_client.fail_writes = False
    _poll_later(unit)
    assert _writes(fake_client) == [RESET, ENDED]


@pytest.mark.parametrize("fails", ["start", "end"])
def test_unanswered_filter_reset_still_ends(fake_client, monkeypatch, fails):
    """The adapter can have got a write that it didn't answer."""
    unit = _unit(fake_client, STATUS_ON, SELECTOR_1)
    write = fake_client.write_registers

    async def unanswered(address, values):
        await write(address, values)
        raise ModbusError("simulated lost response")

    if fails == "start":
        monkeypatch.setattr(fake_client, "write_registers", unanswered)
        with pytest.raises(ModbusError):
            asyncio.run(unit.async_reset_filter())
    else:
        asyncio.run(unit.async_reset_filter())
        monkeypatch.setattr(fake_client, "write_registers", unanswered)
        _poll_later(unit)
    monkeypatch.setattr(fake_client, "write_registers", write)
    _poll_later(unit)
    assert _writes(fake_client) == [RESET, ENDED]


def test_filter_reset_is_refused_in_auto_mode(fake_client):
    """The selector decides there which setpoint is changed."""
    auto = STATUS_ON.replace("0100001000010010", "0100001000010011", 1)
    unit = _unit(fake_client, auto, SELECTOR_1)

    with pytest.raises(FilterResetError):
        asyncio.run(unit.async_reset_filter())
    assert not any(UnitHolding(v).filter_reset for _, v in _writes(fake_client))


def _status(**changes) -> UnitStatus:
    """What the adapter reports for the unit that is on, with some changes."""
    status = UnitStatus(regs(STATUS_ON))
    for name, value in changes.items():
        setattr(status, name, value)
    return status


async def _poll(unit, fake_client, seconds: float, **reported):
    """Poll a unit that reports these values, this long after the last poll."""
    unit.holding._timeWrite -= seconds
    unit.holding._timeRead -= seconds
    for name, (sent, replaced) in unit._pending.items():
        unit._pending[name] = (sent - seconds, replaced)
    fake_client.set_input(2000, _status(**reported)._registers)
    await unit.async_update()


def _held_speed(fake_client) -> D3netFanSpeed:
    """Fan speed in the adapter's holding registers."""
    return UnitHolding([fake_client.holding[2000 + i] for i in range(3)]).fan_speed


def test_fan_command_is_kept_until_the_unit_reports_it(fake_client):
    """The adapter can take about a minute to report a new fan speed.

    The next poll then used to copy the old one back, which undid the command.
    Everything else the unit reports is still used.
    """
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)
    old = unit.status.fan_speed

    async def run():
        await unit.async_set(fan_speed=D3netFanSpeed.High)
        await _poll(unit, fake_client, 36, temp_setpoint=21)
        assert unit.status.fan_speed is D3netFanSpeed.High
        assert unit.status.temp_setpoint == 21
        assert _held_speed(fake_client) is D3netFanSpeed.High

        # Once it is reported, a change at the wall is seen straight away
        await _poll(unit, fake_client, 10, fan_speed=D3netFanSpeed.High)
        await _poll(unit, fake_client, 10, fan_speed=old)
        assert unit.status.fan_speed is old
        assert _held_speed(fake_client) is old

    assert old is not D3netFanSpeed.High
    asyncio.run(run())


def test_fan_command_the_unit_never_reports_is_given_up_on(fake_client):
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)
    old = unit.status.fan_speed

    async def run():
        await unit.async_set(fan_speed=D3netFanSpeed.High)
        await _poll(unit, fake_client, REPORT_TIMEOUT + 1)

    asyncio.run(run())
    assert unit.status.fan_speed is old
    assert _held_speed(fake_client) is old


def test_fan_direction_command_is_kept_too(fake_client):
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)
    new = next(d for d in D3netFanDirection if d is not unit.status.fan_direct)

    async def run():
        await unit.async_set(fan_direct=new)
        await _poll(unit, fake_client, 36)

    asyncio.run(run())
    assert unit.status.fan_direct is new


def test_other_commands_do_not_end_or_extend_the_wait_for_the_fan(fake_client):
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)
    old = unit.status.fan_speed

    async def run():
        await unit.async_set(fan_speed=D3netFanSpeed.High)
        await _poll(unit, fake_client, 30)
        await unit.async_set(temp_setpoint=22)
        await _poll(unit, fake_client, 36, temp_setpoint=22)
        assert unit.status.fan_speed is D3netFanSpeed.High
        await _poll(unit, fake_client, 10, temp_setpoint=22)
        assert unit.status.fan_speed is old

    asyncio.run(run())


def test_other_commands_do_not_hold_the_fan(fake_client):
    """A fan change at the wall is seen on the first poll after one."""
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)

    async def run():
        await unit.async_set(temp_setpoint=22, fan_speed=unit.status.fan_speed)
        await _poll(
            unit,
            fake_client,
            5,
            temp_setpoint=22,
            fan_speed=D3netFanSpeed.High,
        )

    asyncio.run(run())
    assert unit.status.fan_speed is D3netFanSpeed.High


def test_failed_fan_command_is_not_kept(fake_client):
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)
    old = unit.status.fan_speed
    asyncio.run(unit.async_update())

    fake_client.fail_writes = True
    with pytest.raises(ModbusError):
        asyncio.run(unit.async_set(fan_speed=D3netFanSpeed.High))
    fake_client.fail_writes = False

    asyncio.run(unit.async_update())
    assert unit.status.fan_speed is old


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("power", False),
        ("operating_mode", D3netOperationMode.HEAT),
        ("temp_setpoint", 21),
        ("fan_speed", D3netFanSpeed.High),
    ],
)
def test_any_command_is_kept_until_the_unit_reports_it(fake_client, name, value):
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)
    old = getattr(unit.status, name)

    async def run():
        await unit.async_set(**{name: value})
        await _poll(unit, fake_client, 40)
        assert getattr(unit.status, name) == value
        assert len(fake_client.writes) == 1

        await _poll(unit, fake_client, 1, **{name: value})
        await _poll(unit, fake_client, 1)
        assert getattr(unit.status, name) == old

    asyncio.run(run())


def test_ventilation_rate_command_is_kept(fake_client):
    """It is in the same bits as the fan speed of other units."""
    status = UnitStatus(regs(STATUS_ON))
    status.operating_mode = D3netOperationMode.VENT
    status.ventilation_rate = D3netVentilationRate.LOW
    fake_client.set_input(2000, list(status._registers))
    fake_client.set_holding(2000, regs(HOLDING_ON))
    unit = D3netUnit(D3netGateway(fake_client), 0, UnitCapability([0, 0, 0]), status)

    async def run():
        await unit.async_set(ventilation_rate=D3netVentilationRate.HIGH)
        await unit.async_update()

    asyncio.run(run())
    held = UnitHolding([fake_client.holding[2000 + i] for i in range(3)])
    assert unit.status.ventilation_rate is D3netVentilationRate.HIGH
    assert held.ventilation_rate is D3netVentilationRate.HIGH


def test_wall_change_shows_while_another_command_is_pending(fake_client):
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)

    async def run():
        await unit.async_set(fan_speed=D3netFanSpeed.High)
        await _poll(unit, fake_client, 5, power=False)

    asyncio.run(run())
    assert unit.status.power is False
    assert unit.status.fan_speed is D3netFanSpeed.High
    assert _held_speed(fake_client) is D3netFanSpeed.High


def test_old_state_is_not_taken_for_the_result_of_a_replaced_command(fake_client):
    """Off and on again: still on is from before both, and off is yet to come."""
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)

    async def run():
        await unit.async_set(power=False)
        await unit.async_set(power=True)
        await _poll(unit, fake_client, 5)
        await _poll(unit, fake_client, 10, power=False)

    asyncio.run(run())
    assert unit.status.power
    assert fake_client.holding[2000] & 1


@pytest.mark.parametrize(("filter_reset_time", "on"), [(10, True), (5, False)])
def test_filter_reset_lasts_as_long_as_the_gateway_is_told(
    fake_client, filter_reset_time, on
):
    unit = _unit(
        fake_client, STATUS_ON, HOLDING_ON, filter_reset_time=filter_reset_time
    )

    async def run():
        await unit.async_reset_filter()
        await _poll(unit, fake_client, 7, temp_setpoint=21)

    asyncio.run(run())
    assert unit.holding.filter_reset is on
    # The state is read all the same
    assert unit.status.temp_setpoint == 21


def test_command_after_a_wall_change_during_a_filter_reset(fake_client):
    """Polls don't copy the change then, so the command has to do it first.

    Otherwise the holding register already has on, and the command is ignored.
    """
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)

    async def run():
        await unit.async_reset_filter()
        await _poll(unit, fake_client, 5, power=False)
        fake_client.writes.clear()
        await unit.async_set(power=True)

    asyncio.run(run())
    powers = [UnitHolding(values).power for _, _, values in fake_client.writes]
    assert powers == [False, True]


def _outcomes(caplog) -> list[tuple[str, str]]:
    """Level and text of the messages about the result of a command."""
    return [
        (record.levelname, record.getMessage())
        for record in caplog.records
        if record.getMessage().startswith(("Verified", "Timeout"))
    ]


@pytest.mark.parametrize(
    ("reported", "level", "message"),
    [
        (23, "DEBUG", "Verified 00 temp_setpoint"),
        (22, "WARNING", "Timeout 00 temp_setpoint"),
    ],
)
def test_repeated_command_is_checked_when_the_time_is_up(
    fake_client, caplog, reported, level, message
):
    """Against the last value, and not before, whatever the unit reports."""
    caplog.set_level("DEBUG")
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)

    async def run():
        await unit.async_set(temp_setpoint=22)
        await unit.async_set(temp_setpoint=23)
        await _poll(unit, fake_client, 5, temp_setpoint=reported)
        assert unit.status.temp_setpoint == 23
        assert not _outcomes(caplog)
        await _poll(unit, fake_client, REPORT_TIMEOUT, temp_setpoint=reported)

    asyncio.run(run())
    assert unit.status.temp_setpoint == reported
    [(logged, text)] = _outcomes(caplog)
    assert logged == level
    assert text.startswith(message)


def test_single_command_is_verified_when_it_is_reported(fake_client, caplog):
    caplog.set_level("DEBUG")
    unit = _unit(fake_client, STATUS_ON, HOLDING_ON)

    async def run():
        await unit.async_set(temp_setpoint=22)
        await _poll(unit, fake_client, 5, temp_setpoint=22)

    asyncio.run(run())
    assert [level for level, _ in _outcomes(caplog)] == ["DEBUG"]
