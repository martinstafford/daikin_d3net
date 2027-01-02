"""Daikin DIII-Net Modbus data structures."""

from enum import Enum
import time
from typing import Self

from .const import (
    D3netCoolHeatMaster,
    D3netFanDirection,
    D3netFanDirectionCapability,
    D3netFanSpeed,
    D3netFanSpeedCapability,
    D3netOperationMode,
    D3netRegisterType,
    D3netVentilationMode,
    D3netVentilationRate,
)


class InputBase:
    """Base class of data structures."""

    ADDRESS = None
    COUNT = None
    # Registers from one unit to the next, when it isn't COUNT
    STEP = None
    TYPE = D3netRegisterType.Input

    def __init__(self, registers: list[int]) -> None:
        """Initialize the base object."""

        if self.ADDRESS is None:
            raise ValueError("Modbus address not set")
        if self.COUNT != len(registers):
            raise ValueError(
                f"Register array length ({len(registers)}) differs from "
                f"object expectation ({self.COUNT})"
            )

        self._registers = registers
        self._dirty = False
        self._timeRead = time.perf_counter()

    @classmethod
    def address(cls, index: int) -> int:
        """Address of the first register of a unit."""
        return cls.ADDRESS + index * (cls.STEP or cls.COUNT)

    def _bit(self, bit: int, value: bool | None = None):
        """Base bit manipulation of the register array"""
        register = int(bit / 16)
        mask = 1 << (bit % 16)

        if self.COUNT is None:
            raise ValueError("Object register count not set")
        if register >= self.COUNT:
            raise ValueError("Reading outside of register buffer")

        current = self._registers[register] & mask > 0
        if value is None or value == current:
            return current

        self._registers[register] += mask * (1 if value else -1)
        self._dirty = True
        return value

    def _decode_bit_array(self, start, length):
        """Decode a word into an array of bits."""
        return [self._bit(x) for x in range(start, start + length)]

    def _decode_bit(self, start) -> bool:
        """Decode a bit from the registers."""
        return self._bit(start)

    def _decode_uint(self, start, length) -> int:
        """Decode an unsigned int from the registers."""
        result: int = 0
        for bit in range(length):
            if self._bit(start + bit):
                result += 1 << bit
        return result

    def _decode_sint(self, start, length) -> int:
        """Decode a two's complement signed int from the registers.

        The DTA116A51 spec (CB13A033 section 5) gives every signed field its
        sign in the field's top bit, and 8 bit fields a range of -128 to 127.
        """
        result = self._decode_uint(start, length)
        if result & (1 << (length - 1)):
            result -= 1 << length
        return result

    def _decode_enum[E: Enum](self, enum: type[E], start: int, length: int) -> E | None:
        """Decode a member of an enum, or None for a value it doesn't have.

        An error here would stop the poll of every unit. None isn't replaced by
        a default, as status is copied back to the unit (see UnitHolding.sync).
        """
        try:
            return enum(self._decode_uint(start, length))
        except ValueError:
            return None

    def _encode_bit(self, start: int, value: bool):
        """Encode a bit into a position in a register."""
        self._bit(start, value)

    def _encode_uint(self, start: int, length: int, value: int):
        """Encode an unsigned int into a position in a register."""
        for bit in range(length):
            self._bit(start + bit, (value & 1 << bit) > 0)

    def _encode_sint(self, start: int, length: int, value: int):
        """Encode a two's complement signed int into a position in a register."""
        self._encode_uint(start, length, value & ((1 << length) - 1))

    def copy(self) -> Self:
        """Return a separate object with the same registers."""
        return type(self)(list(self._registers))

    def readWithin(self, seconds: float):
        """Whether the registers have been loaded from modbus within X seconds."""
        return time.perf_counter() - self._timeRead < seconds

    def __str__(self):
        """Return class name and register contents."""
        registers = "".join(f"{register:016b} " for register in self._registers)
        return f"{type(self).__name__} [ {registers}]"


class HoldingBase(InputBase):
    """Base class for Holding Registers."""

    TYPE = D3netRegisterType.Holding

    def __init__(self, registers) -> None:
        """Specific init for Holding registers."""
        super().__init__(registers)
        self._timeWrite = None
        # Whether the last write starts the read-after-write delay.
        self._delayRead = False

    @property
    def dirty(self) -> bool:
        """Return the dirty state of the object."""
        return self._dirty

    @property
    def registers(self) -> list[int]:
        """Internal register array."""
        return self._registers

    def sync(self, source, properties: list[str]):
        """Copy properties in from another object."""
        for prop in properties:
            setattr(self, prop, getattr(source, prop))

    def writeWithin(self, seconds: float):
        """Was a command written to modbus within the last X seconds."""
        if self._timeWrite is None or not self._delayRead:
            return False
        return time.perf_counter() - self._timeWrite < seconds

    def writeDelay(self, interval: float) -> float:
        """Seconds left until the last write, of any kind, is at least interval seconds old."""
        if self._timeWrite is None:
            return 0
        return max(0, interval - (time.perf_counter() - self._timeWrite))

    def written(self, timestamp: bool = True):
        """Update the object status to reflect that it has just been written.

        Pass timestamp=False for a write that only copies the unit's current
        state, so it doesn't start the read-after-write delay (writeWithin).
        It still counts towards the spacing between writes (writeDelay).
        """
        self._timeWrite = time.perf_counter()
        self._delayRead = timestamp
        self._dirty = False


class SystemStatus(InputBase):
    """Decode System Status."""

    ADDRESS = 0
    COUNT = 9

    @property
    def initialised(self) -> bool:
        """Is the interface initialised and communicating."""
        return self._decode_bit(0)

    @property
    def other_device_exists(self) -> bool:
        """Are other devices connected to DIII net."""
        return self._decode_bit(1)

    @property
    def units_connected(self):
        """Is the interface connected to other devices."""
        return self._decode_bit_array(16, 64)

    @property
    def units_error(self):
        """Array of units that have communication errors."""
        return self._decode_bit_array(80, 64)


class UnitCapability(InputBase):
    """Decode Unit Capabilities."""

    ADDRESS = 1000
    COUNT = 3

    @property
    def fan_mode_capable(self) -> bool:
        """Is the unit capable of FAN mode."""
        return self._decode_bit(0)

    @property
    def cool_mode_capable(self) -> bool:
        """Is the unit capable of COOL mode."""
        return self._decode_bit(1)

    @property
    def heat_mode_capable(self) -> bool:
        """Is the unit capable of HEAT mode."""
        return self._decode_bit(2)

    @property
    def auto_mode_capable(self) -> bool:
        """Is the unit capable of AUTO mode."""
        return self._decode_bit(3)

    @property
    def dry_mode_capable(self) -> bool:
        """Is the unit capable of DRY mode."""
        return self._decode_bit(4)

    @property
    def modes(self) -> set[D3netOperationMode]:
        """Operating modes that the unit is capable of."""
        capable = {
            D3netOperationMode.FAN: self.fan_mode_capable,
            D3netOperationMode.COOL: self.cool_mode_capable,
            D3netOperationMode.HEAT: self.heat_mode_capable,
            D3netOperationMode.AUTO: self.auto_mode_capable,
            D3netOperationMode.DRY: self.dry_mode_capable,
        }
        return {mode for mode, is_capable in capable.items() if is_capable}

    @property
    def fan_direct_capable(self) -> bool:
        """Is the unit capable of FAN DIRECTION."""
        return self._decode_bit(11)

    @property
    def fan_direct_steps(self) -> D3netFanDirectionCapability | None:
        """Enum of FAN DIRECTION STEPS, or None without any or for an unknown value."""
        if not self.fan_direct_capable:
            return None
        return self._decode_enum(D3netFanDirectionCapability, 8, 3)

    @property
    def fan_speed_capable(self) -> bool:
        """Is the unit capable of FAN SPEED."""
        return self._decode_bit(15)

    @property
    def fan_speed_steps(self) -> D3netFanSpeedCapability | None:
        """Enum of FAN SPEED STEPS, or None without any or for an unknown value."""
        if not self.fan_speed_capable:
            return None
        return self._decode_enum(D3netFanSpeedCapability, 12, 3)

    @property
    def may_have_extras(self) -> bool:
        """Whether the unit could have any of UnitExtraCapability.

        The units that do (hydrobox, heating and applied) only heat and cool.
        One with fan control, or a fan or dry mode, is an ordinary indoor unit.
        """
        return not (
            self.fan_speed_capable
            or self.fan_direct_capable
            or self.fan_mode_capable
            or self.dry_mode_capable
        )

    @property
    def room_temperature_capable(self) -> bool:
        """Whether the unit has a room temperature and setpoint.

        Applied units don't (4P642495-1A p27 and p28). There is no capability
        for it, so this relies on them not having any setpoint limits either.
        """
        return not self.may_have_extras or (
            self.cool_setpoint_lowerlimit < self.cool_setpoint_upperlimit
            or self.heat_setpoint_lowerlimit < self.heat_setpoint_upperlimit
        )

    @property
    def cool_setpoint_upperlimit(self) -> int:
        """Upper Limit of COOL temperature setpoint."""
        return self._decode_sint(16, 8)

    @property
    def cool_setpoint_lowerlimit(self) -> int:
        """Lower Limit of COOL temperature setpoint."""
        return self._decode_sint(24, 8)

    @property
    def heat_setpoint_upperlimit(self) -> int:
        """Upper Limit of HEAT temperature setpoint."""
        return self._decode_sint(32, 8)

    @property
    def heat_setpoint_lowerlimit(self) -> int:
        """Lower Limit of Heat temperature setpoint."""
        return self._decode_sint(40, 8)

    def setpoint_limits(self, mode: D3netOperationMode | None) -> tuple[int, int]:
        """Lowest and highest setpoint for an operating mode.

        The unit only reports limits for cooling and heating. Other modes get
        the full span of the ones it is capable of.
        """
        cool = (self.cool_setpoint_lowerlimit, self.cool_setpoint_upperlimit)
        heat = (self.heat_setpoint_lowerlimit, self.heat_setpoint_upperlimit)
        if not self.heat_mode_capable or mode == D3netOperationMode.COOL:
            return cool
        if not self.cool_mode_capable or mode == D3netOperationMode.HEAT:
            return heat
        return min(cool[0], heat[0]), max(cool[1], heat[1])


class UnitExtraCapability(InputBase):
    """Decode the capabilities of water heating and other specialised units.

    The registers from here on that are called extra are in the EKMBDXB design
    guide (4P642495-1A). Ordinary indoor units don't use them.
    """

    ADDRESS = 1400
    COUNT = 3
    STEP = 4

    @property
    def leaving_water_capable(self) -> bool:
        """Does the unit have leaving water setpoints."""
        return self._decode_bit(1)

    @property
    def low_noise_capable(self) -> bool:
        """Is the unit capable of low noise operation."""
        return self._decode_bit(2)

    @property
    def reheat_capable(self) -> bool:
        """Is the unit capable of reheating stored hot water."""
        return self._decode_bit(5)

    # The limits are the other way round from the ones in UnitCapability

    @property
    def cooling_water_limits(self) -> tuple[int, int]:
        """Lowest and highest leaving water setpoint for cooling."""
        return self._decode_sint(16, 8), self._decode_sint(24, 8)

    @property
    def heating_water_limits(self) -> tuple[int, int]:
        """Lowest and highest leaving water setpoint for heating."""
        return self._decode_sint(32, 8), self._decode_sint(40, 8)

    @property
    def settable(self) -> list[str]:
        """Names of the properties that a unit with these capabilities can set."""
        properties = []
        if self.leaving_water_capable:
            # A unit that only heats or only cools has no limits for the other
            for name in ("heating_water", "cooling_water"):
                low, high = getattr(self, f"{name}_limits")
                if low < high:
                    properties.append(f"{name}_setpoint")
        if self.low_noise_capable:
            properties.append("low_noise")
        if self.reheat_capable:
            properties += ["reheat", "storage_setpoint"]
        return properties


class _UnitControl:
    """The fields that the status and holding registers have in common."""

    # Values of a low ventilation rate. The adapter has a different one for each
    # register, and reads the low value of the status as high (4P642495-1A p33).
    VENTILATION_LOW: int
    VENTILATION_HIGH = 7

    @property
    def power(self) -> bool:
        """The power state of the unit."""
        return self._decode_bit(0)

    @power.setter
    def power(self, state: bool):
        """Set the power state of the unit."""
        self._encode_bit(0, state)

    @property
    def fan_direct(self) -> D3netFanDirection | None:
        """Fan Direction, or None for an unknown value."""
        return self._decode_enum(D3netFanDirection, 8, 3)

    @fan_direct.setter
    def fan_direct(self, direct: D3netFanDirection):
        """Set the fan direction."""
        self._encode_uint(8, 3, direct.value)

    @property
    def fan_speed(self) -> D3netFanSpeed | None:
        """Fan Speed, or None for an unknown value."""
        return self._decode_enum(D3netFanSpeed, 12, 3)

    @fan_speed.setter
    def fan_speed(self, speed: D3netFanSpeed):
        """Set the fan speed."""
        self._encode_uint(12, 3, speed.value)

    @property
    def ventilation_rate(self) -> D3netVentilationRate | None:
        """Ventilation rate, in place of the fan speed, or None without one."""
        value = self._decode_uint(12, 3)
        if not value:
            return None
        if value > self.VENTILATION_LOW:
            return D3netVentilationRate.HIGH
        return D3netVentilationRate.LOW

    @ventilation_rate.setter
    def ventilation_rate(self, rate: D3netVentilationRate | None):
        """Set the ventilation rate."""
        values = {
            D3netVentilationRate.LOW: self.VENTILATION_LOW,
            D3netVentilationRate.HIGH: self.VENTILATION_HIGH,
        }
        self._encode_uint(12, 3, values.get(rate, 0))

    @property
    def operating_mode(self) -> D3netOperationMode | None:
        """Operation mode setting, or None for an unknown value."""
        return self._decode_enum(D3netOperationMode, 16, 4)

    @operating_mode.setter
    def operating_mode(self, mode: D3netOperationMode):
        """Set the operating mode."""
        self._encode_uint(16, 4, mode.value)

    @property
    def temp_setpoint(self) -> float:
        """Temperature Set Point."""
        return self._decode_sint(32, 16) / 10

    @temp_setpoint.setter
    def temp_setpoint(self, setpoint: float):
        """Set the setpoint temperature, to the nearest 0.1 degrees."""
        self._encode_sint(32, 16, round(setpoint * 10))


class UnitStatus(_UnitControl, InputBase):
    """Decode Unit Status."""

    ADDRESS = 2000
    COUNT = 6

    VENTILATION_LOW = 3

    @property
    def forced_off(self) -> bool:
        """Has the unit been forced off."""
        return self._decode_bit(2)

    @property
    def normal_operation(self) -> bool:
        """Is the unit operating normally."""
        return self._decode_bit(3)

    @property
    def fan(self) -> bool:
        """Fan Status."""
        return self._decode_bit(5)

    @property
    def heat(self) -> bool:
        """Heat Status."""
        return self._decode_bit(6)

    @property
    def thermo(self) -> bool:
        """Thermo Status."""
        return self._decode_bit(7)

    @property
    def demand(self) -> bool:
        """Whether the unit is calling for heating or cooling."""
        return self.power and self.thermo

    @property
    def filter_warning(self) -> bool:
        """Filter sign status."""
        return self._decode_uint(20, 4) != 0

    @property
    def operating_current(self) -> D3netOperationMode | None:
        """What the unit is doing in its mode, or None for an unknown value."""
        return self._decode_enum(D3netOperationMode, 24, 4)

    @property
    def defrost(self) -> bool:
        """Defrost or hot start status. The two share a bit."""
        return self._decode_bit(29)

    @property
    def cool_heat_master(self) -> D3netCoolHeatMaster | None:
        """Whether the unit is the cool/heat master, or None for an unknown value."""
        return self._decode_enum(D3netCoolHeatMaster, 30, 2)

    @property
    def temp_current(self) -> float:
        """Current room temperature."""
        return self._decode_sint(64, 16) / 10


class UnitError(InputBase):
    """Decode Unit Errors."""

    ADDRESS = 3600
    COUNT = 2

    @property
    def error_code(self) -> str | None:
        """Unit Error Code, such as C7, or None when there isn't one."""
        # The first character is in the high byte
        code = chr(self._decode_uint(8, 8)) + chr(self._decode_uint(0, 8))
        return None if code in ("00", "\0\0") else code

    @property
    def error_sub_code(self) -> int:
        """Unit Error Sub Code."""
        return self._decode_uint(16, 6)

    @property
    def error(self) -> bool:
        """Unit Error State. The unit is stopped."""
        return self._decode_bit(24)

    @property
    def alarm(self) -> bool:
        """Unit Alarm State. The unit keeps running."""
        return self._decode_bit(25)

    @property
    def warning(self) -> bool:
        """Unit Warning State. The unit keeps running."""
        return self._decode_bit(26)

    @property
    def severity(self) -> str | None:
        """The most serious state that is set, or None when there is no problem."""
        if self.error:
            return "error"
        if self.alarm:
            return "alarm"
        if self.warning:
            return "warning"
        return None

    @property
    def error_unit_number(self) -> int:
        """Error Unit Number if different units are connected to the same DIII group address."""
        return self._decode_uint(28, 4)


class UnitHolding(_UnitControl, HoldingBase):
    """Decode the holding registers."""

    ADDRESS = 2000
    COUNT = 3

    VENTILATION_LOW = 2

    FAN_PROPERTIES = {"fan_direct", "fan_speed"}

    def sync(self, source, properties: list[str]):
        """Copy properties in from another object, except ones with an unknown value.

        Fan control applies to the fan speed and direction together. So if
        either is unknown both are left out and it is turned off, or the unit
        would be sent an old value of the unknown one. It is also off for a unit
        without a fan to control (4P642495-1A p34).

        Also ends a filter reset, which is only turned on by its command. The
        filter sign would never appear again if it was left on.
        """
        self.filter_reset = False
        unknown = {
            name
            for name in ("operating_mode", *self.FAN_PROPERTIES)
            if name in properties and getattr(source, name) is None
        }
        if unknown & self.FAN_PROPERTIES:
            unknown |= self.FAN_PROPERTIES
        known = [name for name in properties if name not in unknown]
        self.fan_control = not self.FAN_PROPERTIES.isdisjoint(known)
        super().sync(source, known)

    @property
    def fan_control(self) -> bool:
        """Status of fan control."""
        return self._decode_uint(4, 4) == 6

    @fan_control.setter
    def fan_control(self, enabled: bool):
        """Flag that fan control is enabled."""
        self._encode_uint(4, 4, 6 if enabled else 0)

    @property
    def filter_reset(self) -> bool:
        """Whether the filter sign is being reset."""
        return self._decode_uint(20, 4) != 0

    @filter_reset.setter
    def filter_reset(self, state: bool):
        """Start or end a reset of the filter sign.

        Nothing happens if only this changes, so the heat/cool selector changes
        with it. That only matters in auto mode (docs/adapter.md).
        """
        if state != self.filter_reset:
            self._encode_uint(20, 4, 15 if state else 0)
            self.heat_cool_selector = 1 if self.heat_cool_selector == 2 else 2

    @property
    def heat_cool_selector(self) -> int:
        """Whether a setpoint sent in auto mode is for heating (1) or cooling (2)."""
        return self._decode_uint(24, 4)

    @heat_cool_selector.setter
    def heat_cool_selector(self, value: int):
        """Set what a setpoint sent in auto mode is for."""
        self._encode_uint(24, 4, value)


class _UnitExtra:
    """The fields that the extra status and holding registers have in common."""

    @property
    def heating_water_setpoint(self) -> float:
        """Leaving water setpoint for heating."""
        return self._decode_sint(0, 16) / 10

    @heating_water_setpoint.setter
    def heating_water_setpoint(self, setpoint: float):
        """Set the leaving water setpoint for heating."""
        self._encode_sint(0, 16, round(setpoint * 10))

    @property
    def cooling_water_setpoint(self) -> float:
        """Leaving water setpoint for cooling."""
        return self._decode_sint(16, 16) / 10

    @cooling_water_setpoint.setter
    def cooling_water_setpoint(self, setpoint: float):
        """Set the leaving water setpoint for cooling."""
        self._encode_sint(16, 16, round(setpoint * 10))

    @property
    def reheat(self) -> bool:
        """Whether reheating stored hot water is on."""
        return self._decode_bit(32)

    @reheat.setter
    def reheat(self, state: bool):
        """Turn reheating stored hot water on or off."""
        self._encode_bit(32, state)

    @property
    def low_noise(self) -> bool:
        """Whether low noise operation is on."""
        return self._decode_bit(34)

    @low_noise.setter
    def low_noise(self, state: bool):
        """Turn low noise operation on or off."""
        self._encode_bit(34, state)

    @property
    def storage_setpoint(self) -> int:
        """Stored hot water setpoint, in whole degrees."""
        return self._decode_sint(40, 8)

    @storage_setpoint.setter
    def storage_setpoint(self, setpoint: float):
        """Set the stored hot water setpoint."""
        self._encode_sint(40, 8, round(setpoint))

    @property
    def ventilation_mode(self) -> D3netVentilationMode | None:
        """Ventilation operation mode, or None without one."""
        value = self._decode_uint(54, 2)
        return D3netVentilationMode(value) if value else None

    @ventilation_mode.setter
    def ventilation_mode(self, mode: D3netVentilationMode | None):
        """Set the ventilation operation mode."""
        self._encode_uint(54, 2, mode.value if mode else 0)


class UnitExtraStatus(_UnitExtra, InputBase):
    """Decode the status of water heating, ventilation and other specialised units."""

    ADDRESS = 2800
    COUNT = 4

    @property
    def storage_requested(self) -> bool:
        """Whether heating the stored hot water has been requested."""
        return self._decode_bit(33)


class UnitExtraHolding(_UnitExtra, HoldingBase):
    """Decode the holding registers of the same units."""

    ADDRESS = 2400
    COUNT = 4
