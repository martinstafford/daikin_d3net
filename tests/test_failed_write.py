"""A write that fails leaves nothing behind.

An entity changes the unit's status between async_write_prepare() and
async_write_commit(). If the gateway then refuses the write, the change has
to be undone, or it is shown in Home Assistant and sent with the next command.
"""

import asyncio

import pytest

from conftest import FC_WRITE_REGISTERS, regs
from d3net import gateway as gateway_module
from d3net.encoding import UnitCapability, UnitStatus
from d3net.gateway import CACHE_WRITE, REQUEST_ATTEMPTS, D3netGateway, D3netUnit

# A unit that is off with a 24.0 setpoint, and its holding registers in sync.
STATUS_OFF = (
    "0001000000000000 0100001000010010 0000000011110000 "
    "0000000000000000 0000000011101000 1000000000000000"
)
STATUS_ON = (
    "0001000000000001 0100001000010010 0000000011110000 "
    "0000000000000000 0000000011101000 1000000000000000"
)
HOLDING_OFF = "0001000001100000 0000001000000010 0000000011110000"
HOLDING_ON = "0001000001100001 0000001000000010 0000000011110000"
POWER_BIT = 1
FILTER_RESET_BITS = 0b11110000


@pytest.fixture(autouse=True)
def no_retry_delay(monkeypatch):
    monkeypatch.setattr(gateway_module, "REQUEST_RETRY_DELAY", 0)


def _unit(fake_client, status: str = STATUS_OFF, holding: str = HOLDING_OFF):
    fake_client.set_input(2000, regs(status))
    fake_client.set_holding(2000, regs(holding))
    gateway = D3netGateway(lambda: fake_client, 1)
    return D3netUnit(gateway, 0, UnitCapability([0, 0, 0]), UnitStatus(regs(status)))


async def _set_power(unit: D3netUnit, power: bool):
    async with unit.async_write():
        unit.status.power = power


async def _turn_on(unit: D3netUnit):
    await _set_power(unit, True)


async def _set_setpoint(unit: D3netUnit, temperature: float):
    async with unit.async_write():
        unit.status.temp_setpoint = temperature


async def _reset_filter(unit: D3netUnit):
    async with unit.async_write():
        unit.filter_reset()


def test_failed_commit_puts_status_back(fake_client):
    unit = _unit(fake_client)
    fake_client.fail_writes = True

    with pytest.raises(ConnectionError):
        asyncio.run(_turn_on(unit))

    assert not unit.status.power
    assert not unit._holding.dirty
    assert unit._holding.registers == regs(HOLDING_OFF)


def test_command_after_a_failed_one_only_sends_its_own_change(fake_client):
    unit = _unit(fake_client)
    fake_client.fail_writes = True
    with pytest.raises(ConnectionError):
        asyncio.run(_turn_on(unit))
    fake_client.fail_writes = False

    asyncio.run(_set_setpoint(unit, 22.0))

    # The setpoint is written; the failed "on" is not sent along with it.
    assert len(fake_client.writes) == 1
    _, address, values = fake_client.writes[0]
    assert address == 2000
    assert not values[0] & POWER_BIT
    assert values[2] == 220
    assert not unit.status.power
    assert unit.status.temp_setpoint == 22.0


def test_failed_commit_keeps_an_earlier_commands_read_delay(fake_client):
    unit = _unit(fake_client)
    asyncio.run(_turn_on(unit))
    fake_client.fail_writes = True

    with pytest.raises(ConnectionError):
        asyncio.run(_set_setpoint(unit, 22.0))

    # The "on" was sent and the unit may not report it yet: status must not
    # be read, and copied over the holding registers, before it has.
    assert unit._holding.writeWithin(CACHE_WRITE)
    assert unit.status.power
    assert unit.status.temp_setpoint == 24.0
    assert unit._holding.registers == regs(HOLDING_ON)


def test_poll_still_follows_the_unit_after_a_failed_commit(fake_client):
    unit = _unit(fake_client)
    fake_client.fail_writes = True
    with pytest.raises(ConnectionError):
        asyncio.run(_turn_on(unit))
    fake_client.fail_writes = False

    # The unit is then turned on at the wall.
    fake_client.set_input(2000, regs(STATUS_ON))
    asyncio.run(unit.async_update_status())

    assert unit.status.power
    assert [values for _, _, values in fake_client.writes] == [regs(HOLDING_ON)]


def test_abort_undoes_changes_that_were_never_committed(fake_client):
    unit = _unit(fake_client)

    async def change_and_fail():
        async with unit.async_write():
            unit.status.power = True
            unit.status.temp_setpoint = 22.0
            raise KeyError("an option the entity can't map")

    with pytest.raises(KeyError):
        asyncio.run(change_and_fail())

    assert not unit.status.power
    assert unit.status.temp_setpoint == 24.0
    assert fake_client.writes == []


def test_abort_after_a_successful_commit_changes_nothing(fake_client):
    unit = _unit(fake_client)
    asyncio.run(_turn_on(unit))

    unit.write_abort()

    assert unit.status.power
    assert unit._holding.registers == regs(HOLDING_ON)


def test_failed_prepare_drops_the_holding_registers(fake_client):
    # Holding is out of step with status, so prepare has to write first.
    unit = _unit(fake_client, STATUS_OFF, HOLDING_ON)
    fake_client.fail_writes = True

    with pytest.raises(ConnectionError):
        asyncio.run(_turn_on(unit))

    assert unit._holding is None
    assert not unit.status.power


def test_command_after_a_write_whose_reply_was_lost_is_still_sent(fake_client):
    unit = _unit(fake_client)
    fake_client.lose_write_replies = True
    with pytest.raises(ConnectionError):
        asyncio.run(_turn_on(unit))
    fake_client.lose_write_replies = False
    # The gateway took the "on", but we were told it failed and show off.
    assert fake_client.holding[2000] & POWER_BIT
    assert not unit.status.power

    asyncio.run(_set_power(unit, False))

    # Off has to be written even though it is what we already show.
    assert not fake_client.holding[2000] & POWER_BIT
    assert not unit.status.power


def test_rereading_after_a_failed_write_keeps_the_read_delay(fake_client):
    unit = _unit(fake_client)
    asyncio.run(_turn_on(unit))
    fake_client.fail_writes = True
    with pytest.raises(ConnectionError):
        asyncio.run(_set_setpoint(unit, 22.0))
    fake_client.fail_writes = False

    asyncio.run(_set_setpoint(unit, 24.0))

    # Nothing to write, and the "on" sent earlier is still settling.
    assert unit._holding.writeWithin(CACHE_WRITE)
    assert unit.status.power


def test_writes_to_a_unit_take_turns(fake_client):
    unit = _unit(fake_client)

    async def failing_on_then_setpoint():
        # The "on" fails every attempt; the setpoint change arrives meanwhile.
        for _ in range(REQUEST_ATTEMPTS):
            fake_client.queue_error(FC_WRITE_REGISTERS)
        return await asyncio.gather(
            _turn_on(unit), _set_setpoint(unit, 22.0), return_exceptions=True
        )

    # The holding registers are read first, so the errors meet the write.
    asyncio.run(unit.async_update_status())
    on, setpoint = asyncio.run(failing_on_then_setpoint())

    assert isinstance(on, ConnectionError)
    assert setpoint is None
    assert not unit.status.power
    assert unit.status.temp_setpoint == 22.0
    assert [values for _, _, values in fake_client.writes] == [
        [regs(HOLDING_OFF)[0], regs(HOLDING_OFF)[1], 220]
    ]


def test_filter_reset_that_was_never_cleared_is_cleared_by_the_next_write(
    fake_client,
):
    unit = _unit(fake_client)
    # The reset is written, then the write that clears it fails.
    fake_client.fail_writes_after = 1
    with pytest.raises(ConnectionError):
        asyncio.run(_reset_filter(unit))
    fake_client.fail_writes_after = None
    assert fake_client.holding[2001] & FILTER_RESET_BITS

    asyncio.run(_reset_filter(unit))

    # Cleared first, so the reset that follows is a change the gateway acts on.
    resets = [bool(values[1] & FILTER_RESET_BITS) for _, _, values in fake_client.writes]
    assert resets == [True, False, True, False]
