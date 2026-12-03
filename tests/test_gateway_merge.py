"""Check upstream connection handling with the HRV discovery extensions."""

import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'custom_components' / 'daikin_d3net'))
from d3net.gateway import D3netGateway
from d3net.encoding import SystemStatus, UnitCapability, UnitError, UnitStatus, UnitVentilation


def make_client():
    client = MagicMock()
    client.connected = True
    client.comm_params = SimpleNamespace(host='test', port=502)
    return client


def test_discovery_reads_hrv_blocks_outside_lock():
    async def check():
        gateway = D3netGateway(make_client, 1)
        system = SimpleNamespace(units_connected=[True], units_error=[False], initialised=True, other_device_exists=False)
        responses = {
            SystemStatus: system,
            UnitCapability: SimpleNamespace(),
            UnitStatus: SimpleNamespace(),
            UnitError: UnitError([0, 0]),
            UnitVentilation: UnitVentilation([0, 0, 0, 0]),
        }
        gateway._async_read = AsyncMock(side_effect=lambda decoder, index=0: responses[decoder])
        await asyncio.wait_for(gateway.async_setup(), timeout=1)
        assert gateway.system is system
        assert len(gateway.units) == 1
        assert gateway.units[0].errors is responses[UnitError]
        assert gateway.units[0].ventilation is responses[UnitVentilation]
        assert gateway.connected
    asyncio.run(check())


def test_read_failure_discards_client_and_next_read_reconnects():
    async def check():
        first, second = make_client(), make_client()
        first.read_input_registers = AsyncMock(side_effect=OSError('gateway restarted'))
        second.read_input_registers = AsyncMock(return_value=SimpleNamespace(isError=lambda: False, registers=[0, 0]))
        factory = MagicMock(side_effect=[first, second])
        gateway = D3netGateway(factory, 1)
        try:
            await gateway.async_read(UnitError)
        except ConnectionError:
            pass
        else:
            raise AssertionError('read failure must propagate')
        assert not gateway.connected
        first.close.assert_called_once()
        result = await gateway.async_read(UnitError)
        assert isinstance(result, UnitError)
        assert gateway.connected
        assert factory.call_count == 2
    asyncio.run(check())
