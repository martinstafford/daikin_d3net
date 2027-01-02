"""Constants for the Daikin DIII-NET Modbus integration."""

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

DEFAULT_NAME = "Daikin"
DEFAULT_PORT = 502
DEFAULT_SLAVE = 1

# Seconds between polls, which can be changed in the options
DEFAULT_UPDATE_INTERVAL = 10
MIN_UPDATE_INTERVAL = 5
MAX_UPDATE_INTERVAL = 300


# Seconds allowed for testing the connection settings entered in a form. Polling
# waits for the test, so this has to stay well below UPDATE_TIMEOUT.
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
MODE_TEXT_DAIKIN = {value: key for key, value in MODE_DAIKIN_TEXT.items()}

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
