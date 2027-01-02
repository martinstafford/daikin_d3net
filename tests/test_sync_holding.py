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
from d3net.encoding import UnitCapability, UnitHolding, UnitStatus
from d3net.gateway import CACHE_WRITE, D3netGateway, D3netUnit

PROPS = ["power", "fan_direct", "fan_speed", "operating_mode", "temp_setpoint"]


def _unit(
    fake_client, status: str, holding: str, cache_write: float = CACHE_WRITE
) -> D3netUnit:
    fake_client.set_input(2000, regs(status))
    fake_client.set_holding(2000, regs(holding))
    gateway = D3netGateway(fake_client, cache_write)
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


def test_written_without_timestamp_does_not_start_read_delay():
    holding = UnitHolding(regs(HOLDING_ON))
    holding.power = False
    holding.written(timestamp=False)
    assert not holding.dirty
    assert not holding.writeWithin(CACHE_WRITE)


def test_poll_after_wall_change_syncs_holding_once(fake_client):
    # HA last turned the unit on; it has since been turned off at the wall.
    unit = _unit(fake_client, STATUS_OFF, HOLDING_ON)

    asyncio.run(unit.async_update())

    # One write, copying the unit's state: only the power bit changes.
    assert [(address, values) for _, address, values in fake_client.writes] == [
        (2000, regs(HOLDING_OFF))
    ]
    # Polling carries on as normal: the sync write isn't a command.
    assert not unit._holding.writeWithin(CACHE_WRITE)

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


@pytest.mark.parametrize(("cache_write", "skipped"), [(10, True), (5, False)])
def test_polls_skip_a_unit_for_as_long_as_the_gateway_is_told(
    fake_client, cache_write, skipped
):
    unit = _unit(fake_client, STATUS_OFF, HOLDING_OFF, cache_write)

    async def turn_on_then_poll():
        await unit.async_set(power=True)
        # As if the command was 7 seconds ago
        unit.holding._timeWrite -= 7
        fake_client.set_input(2000, regs(STATUS_ON))
        reads = fake_client.reads
        await unit.async_update()
        return fake_client.reads == reads

    assert asyncio.run(turn_on_then_poll()) is skipped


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
    # Polls wait for a while after any command
    asyncio.run(unit.async_update())
    assert resets() == [True]

    if ended_by == "command":
        asyncio.run(unit.async_set(power=False))
    else:
        if ended_by == "poll":
            unit.holding._timeWrite -= CACHE_WRITE + 1
        else:
            unit = D3netUnit(
                D3netGateway(fake_client), 0, unit.capabilities, unit.status
            )
        asyncio.run(unit.async_update())
    assert resets() == [True, False]
