"""Constants for the Daikin DIII-NET Modbus integration."""

from typing import Literal

from homeassistant.components.climate import (
    FAN_AUTO,
    FAN_HIGH,
    FAN_LOW,
    FAN_MEDIUM,
    FAN_MIDDLE,
    FAN_TOP,
    SWING_OFF,
    SWING_ON,
    HVACAction,
    HVACMode,
)

from .d3net.const import D3netVentilationMode
from .d3net.encoding import (
    D3netFanDirection,
    D3netFanDirectionCapability,
    D3netFanSpeed,
    D3netFanSpeedCapability,
    D3netOperationMode,
)

DOMAIN = "daikin_d3net"
MANUFACTURER = "Daikin"
MODEL = "DIII-Net Modbus"

CONF_SLAVE = "d3net_slave"
CONF_PROTOCOL = "modbus_protocol"

PROTOCOL_TCP = "tcp"
PROTOCOL_RTU_OVER_TCP = "rtu_over_tcp"

# For a serial connection, which has a CONF_DEVICE in place of a host and port
CONF_BAUDRATE = "baudrate"
CONF_FRAMING = "framing"
# What the switches on the adapter can be set to (4P642495-1A p7), with the
# factory setting first
BAUDRATES = (9600, 19200)
# Parity and stop bits
FRAMINGS: dict[str, tuple[Literal["N", "E", "O"], Literal[1, 2]]] = {
    "even_1": ("E", 1),
    "odd_1": ("O", 1),
    "none_2": ("N", 2),
    "none_1": ("N", 1),
}

DEFAULT_NAME = "Daikin"
DEFAULT_PORT = 502
DEFAULT_SLAVE = 1

# Seconds between polls, which can be changed in the options
DEFAULT_UPDATE_INTERVAL = 10
MIN_UPDATE_INTERVAL = 5
MAX_UPDATE_INTERVAL = 300

# Seconds that a unit has to report a command. The default is REPORT_TIMEOUT.
# If it takes longer, the next poll undoes the command. The lowest value is a
# guess, and hasn't been tested on real units.
CONF_REPORT_TIMEOUT = "report_timeout"
MIN_REPORT_TIMEOUT = 15
MAX_REPORT_TIMEOUT = 120

# Seconds that a filter reset is left on for. The default is FILTER_RESET_TIME.
# Resets shorter than about 42 seconds haven't been tested on real units.
CONF_FILTER_RESET_TIME = "filter_reset_time"
MIN_FILTER_RESET_TIME = 5
MAX_FILTER_RESET_TIME = 120

# Seconds allowed for a complete poll of every unit. Without it a gateway that
# accepts a connection and then never answers would stall a poll for a long time,
# as each unit would use up its own timeouts.
CONF_UPDATE_TIMEOUT = "update_timeout"
DEFAULT_UPDATE_TIMEOUT = 30
MIN_UPDATE_TIMEOUT = 30
MAX_UPDATE_TIMEOUT = 300

# Seconds allowed for testing the connection settings entered in a form. Polling
# waits for the test, so this has to stay well below MIN_UPDATE_TIMEOUT.
CONNECTION_TEST_TIMEOUT = 10

OPERATION_MODE_ICONS = {
    D3netOperationMode.FAN: "mdi:fan",
    D3netOperationMode.HEAT: "mdi:fire",
    D3netOperationMode.COOL: "mdi:snowflake",
    D3netOperationMode.AUTO: "mdi:thermostat-auto",
    D3netOperationMode.VENT: "mdi:weather-windy",
    D3netOperationMode.UNDEFINED: "mdi:hvac",
    D3netOperationMode.SLAVE: "mdi:flowchart",
    D3netOperationMode.DRY: "mdi:water-percent",
}

MODE_DAIKIN_HA = {
    D3netOperationMode.COOL: HVACMode.COOL,
    D3netOperationMode.HEAT: HVACMode.HEAT,
    # It keeps to the setpoint. HVACMode.AUTO is for when that can't be set.
    D3netOperationMode.AUTO: HVACMode.HEAT_COOL,
    D3netOperationMode.DRY: HVACMode.DRY,
    D3netOperationMode.FAN: HVACMode.FAN_ONLY,
}
MODE_HA_DAIKIN = {value: key for key, value in MODE_DAIKIN_HA.items()}

# Options of the Mode select, and states of the State sensor
MODE_DAIKIN_TEXT = {
    D3netOperationMode.AUTO: "Auto",
    D3netOperationMode.COOL: "Cool",
    D3netOperationMode.DRY: "Dry",
    D3netOperationMode.FAN: "Fan",
    D3netOperationMode.HEAT: "Heat",
}

# Options of the Ventilation Mode select, and presets of Fan
VENTILATIONMODE_DAIKIN_TEXT = {
    D3netVentilationMode.AUTO: "Auto",
    D3netVentilationMode.ENERGY_RECOVERY: "Energy Recovery",
    D3netVentilationMode.BYPASS: "Bypass",
}
VENTILATIONMODE_TEXT_DAIKIN = {
    value: key for key, value in VENTILATIONMODE_DAIKIN_TEXT.items()
}

ACTION_DAIKIN_HA = {
    D3netOperationMode.HEAT: HVACAction.HEATING,
    D3netOperationMode.COOL: HVACAction.COOLING,
    D3netOperationMode.FAN: HVACAction.FAN,
}

FANSPEEDCAPABILITY_DAIKIN_HA = {
    D3netFanSpeedCapability.Fixed: [FAN_TOP],
    D3netFanSpeedCapability.Step2: [FAN_AUTO, FAN_LOW, FAN_TOP],
    D3netFanSpeedCapability.Step3: [
        FAN_AUTO,
        FAN_LOW,
        FAN_MIDDLE,
        FAN_TOP,
    ],
    D3netFanSpeedCapability.Step4: [
        FAN_AUTO,
        FAN_LOW,
        FAN_MIDDLE,
        FAN_HIGH,
    ],
    D3netFanSpeedCapability.Step5: [
        FAN_AUTO,
        FAN_LOW,
        FAN_MEDIUM,
        FAN_MIDDLE,
        FAN_HIGH,
        FAN_TOP,
    ],
}

# Each has as many positions, starting from horizontal. Fixed has none to select.
FANDIRECTIONCAPABILITY_DAIKIN_HA = {
    capability: [
        D3netFanDirection.Swing,
        D3netFanDirection.Stop,
        *(D3netFanDirection(position) for position in range(capability.value)),
    ]
    for capability in D3netFanDirectionCapability
    if capability is not D3netFanDirectionCapability.Fixed
}

SWINGMODECAPABILITY_DAIKIN_HA = {
    capability: [SWING_OFF]
    if capability is D3netFanDirectionCapability.Fixed
    else [SWING_ON, SWING_OFF]
    for capability in D3netFanDirectionCapability
}

FANSPEED_DAIKIN_HA = {
    D3netFanSpeed.Auto: FAN_AUTO,
    D3netFanSpeed.Low: FAN_LOW,
    D3netFanSpeed.LowMedium: FAN_MEDIUM,
    D3netFanSpeed.Medium: FAN_MIDDLE,
    D3netFanSpeed.HighMedium: FAN_HIGH,
    D3netFanSpeed.High: FAN_TOP,
}

FANSPEED_HA_DAIKIN = {value: key for key, value in FANSPEED_DAIKIN_HA.items()}

# A fixed position isn't swinging
SWINGMODE_DAIKIN_HA = {
    direction: SWING_ON if direction is D3netFanDirection.Swing else SWING_OFF
    for direction in D3netFanDirection
}

SWINGMODE_HA_DAIKIN = {
    SWING_ON: D3netFanDirection.Swing,
    SWING_OFF: D3netFanDirection.Stop,
}

# Icons of the entities, by translation key. They are set on the entities, and not
# in icons.json, so that they are in the state for cards and templates to use.
ENTITY_ICONS = {
    "filter_warning": "mdi:air-filter",
    "hot_water_requested": "mdi:water-sync",
    "forced_off": "mdi:power-off",
    "demand": "mdi:thermostat",
    "defrost_or_hot_start": "mdi:snowflake-melt",
    "fan_running": "mdi:fan",
    "heater": "mdi:radiator",
    "adapter_ready": "mdi:check-network-outline",
    "other_controller": "mdi:lan",
    "filter_reset": "mdi:vacuum",
    "setpoint": "mdi:thermometer-check",
    "heating_water_setpoint": "mdi:thermometer-water",
    "cooling_water_setpoint": "mdi:thermometer-water",
    "hot_water_setpoint": "mdi:water-thermometer",
    "fan_speed": "mdi:fan",
    "fan_direction": "mdi:arrow-decision",
    "ventilation_mode": "mdi:hvac",
    "ventilation_rate": "mdi:fan",
    "error_code": "mdi:alert-circle-outline",
    "error_description": "mdi:alert-circle-outline",
    "cool_heat_master": "mdi:sun-snowflake-variant",
    "units_calling": "mdi:thermostat",
    "power": "mdi:power-standby",
    "hot_water_reheat": "mdi:water-boiler",
    "low_noise": "mdi:volume-low",
}
