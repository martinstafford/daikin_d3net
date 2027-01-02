"""Diagnostics for the Daikin DIII-NET Modbus integration."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_DEVICE, CONF_HOST
from homeassistant.core import HomeAssistant

from .coordinator import D3netConfigEntry
from .d3net.gateway import D3netUnit

# A serial port can have the serial number of its converter in its path, and the
# unique id of an older entry is its host
TO_REDACT = {CONF_DEVICE, CONF_HOST, "unique_id"}


def _unit_diagnostics(unit: D3netUnit) -> dict[str, Any]:
    """Return a unit's registers in the format of the debug log."""
    diagnostics = {
        "unit_id": unit.unit_id,
        "capabilities": str(unit.capabilities),
        "status": str(unit.status),
        "holding": str(unit.holding) if unit.holding else None,
        "errors": str(unit.errors) if unit.errors else None,
    }
    if extras := unit.extras:
        diagnostics["extras"] = {
            "capabilities": str(extras.capabilities) if extras.capabilities else None,
            "status": str(extras.status),
            "holding": str(extras.holding) if extras.holding else None,
        }
    return diagnostics


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: D3netConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for an entry.

    Only reports what is already known, so it adds no traffic to the gateway.
    Error messages are left out because they can contain its address.
    """
    diagnostics: dict[str, Any] = {
        "entry": async_redact_data(entry.as_dict(), TO_REDACT),
        "state": entry.state.value,
    }
    if entry.state is ConfigEntryState.LOADED:
        coordinator = entry.runtime_data
        diagnostics["last_update_success"] = coordinator.last_update_success
        diagnostics["update_interval"] = coordinator.update_interval.total_seconds()
        diagnostics["system"] = str(coordinator.gateway.system)
        diagnostics["units"] = [
            _unit_diagnostics(unit) for unit in coordinator.gateway.units
        ]
    return diagnostics
