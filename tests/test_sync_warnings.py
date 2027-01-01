"""Holding register syncs that keep failing are logged once, and when they recover."""

import asyncio
import logging

from d3net.encoding import UnitCapability, UnitStatus
from d3net.gateway import SYNC_FAILURES_WARN, D3netGateway, D3netUnit
import pytest

INDEX = 17
COOLING = [0x0001, 0x0202, 240, 0, 232, 0x8000]


@pytest.fixture
def poll(fake_client, caplog):
    """Return a function that polls, and returns what was logged at info and above."""
    fake_client.set_input(UnitStatus.ADDRESS + INDEX * UnitStatus.COUNT, COOLING)
    unit = D3netUnit(
        D3netGateway(lambda: fake_client, 1),
        INDEX,
        UnitCapability([0, 0, 0]),
        UnitStatus(list(COOLING)),
    )

    def _poll(times=1, fail=False):
        fake_client.fail_writes = fail
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="d3net.gateway"):
            for _ in range(times):
                asyncio.run(unit.async_update_status())
        return [(r.levelname, r.getMessage()) for r in caplog.records]

    return _poll


def test_brief_failures_are_not_warned_about(poll):
    assert poll(SYNC_FAILURES_WARN - 1, fail=True) == []
    assert poll() == []


def test_lasting_failure_warns_once_and_logs_recovery(poll):
    logged = poll(SYNC_FAILURES_WARN + 3, fail=True)
    assert [level for level, _ in logged] == ["WARNING"]
    assert "unit 2-01" in logged[0][1]
    assert "simulated write failure" in logged[0][1]

    assert poll(2) == [
        ("INFO", "Unit 2-01's holding registers are in sync with its status again")
    ]


def test_count_starts_again_after_a_success(poll, fake_client):
    poll(SYNC_FAILURES_WARN - 1, fail=True)
    poll()
    # Turned off at the wall, so there is something to sync again
    fake_client.set_input(
        UnitStatus.ADDRESS + INDEX * UnitStatus.COUNT, [0, *COOLING[1:]]
    )
    assert poll(SYNC_FAILURES_WARN - 1, fail=True) == []
    assert [level for level, _ in poll(fail=True)] == ["WARNING"]
