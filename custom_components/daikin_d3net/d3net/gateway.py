"""Daikin DIII-NET Interface Gateway."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
import logging
import time
from typing import Any

from modbus_connection import (
    IllegalDataAddressError,
    ModbusConnectionError,
    ModbusError,
    ModbusProtocolError,
    ModbusTimeoutError,
    ModbusUnit,
)

from .const import D3netOperationMode, D3netRegisterType
from .encoding import (
    HoldingBase,
    InputBase,
    SystemStatus,
    UnitCapability,
    UnitError,
    UnitExtraCapability,
    UnitExtraHolding,
    UnitExtraStatus,
    UnitHolding,
    UnitStatus,
)

_LOGGER = logging.getLogger(__name__)

# Seconds between modbus access
THROTTLE_DELAY = 0.025
# Seconds allowed for a unit to report a command, unless the gateway is given
# another value. Until then polls keep what was commanded, and after that they
# believe what the unit reports instead. The DTA116A51 appears to update the fan
# speed only about once a minute, and on a real unit it has taken nearly that long.
REPORT_TIMEOUT = 75
# Seconds to leave a filter reset on for, unless the gateway is given another
# value. The next poll after that ends it. Resets that worked on a real unit were
# on for about 42 seconds, and shorter ones haven't been tested.
FILTER_RESET_TIME = 30
# Seconds before we reload error information, or try again after failing to
CACHE_ERROR = 60
# Seconds to wait for a connection, and for the response to each request.
REQUEST_TIMEOUT = 10
# Times to repeat a request that got no response, or the wrong one, or found that
# the connection was lost. The DTA116A51 now and then answers a read with the
# wrong response, and answers the same read properly when it is sent again.
REQUEST_RETRIES = 1
# Seconds to wait before each repeat.
RETRY_DELAY = 0.5
# Seconds allowed for any one request, as the connection repeats one that is
# answered with "busy" for up to a minute.
BUSY_TIMEOUT = 30
# Seconds allowed for unit discovery, which makes two reads per connected unit,
# and up to two more for the ones that could be specialised.
SETUP_TIMEOUT = 90
# Seconds of that allowed for finding what specialised units support. An adapter
# that doesn't have those registers might not answer, which mustn't stop setup.
EXTRAS_TIMEOUT = 30
# Minimum seconds between writes to the same unit's holding registers.
# The DTA116A51 spec (CB13A033 p31) requires writes to the same register to be
# at least 0.5 s apart. The interface only sends a command when a holding value
# changes, and appears to sample the registers rather than react to each write,
# so two writes closer together than this can be seen as no change at all.
WRITE_INTERVAL = 1.0


class AdapterStartingError(ModbusError):
    """The adapter isn't ready, so its registers aren't correct yet."""


class FilterResetError(Exception):
    """The filter sign can't be reset in the unit's current mode."""


def format_unit_id(index: int) -> str:
    """Return the Daikin unit ID, such as 1-07, for a unit index."""
    return f"{index // 16 + 1}-{index % 16:02d}"


class D3netGateway:
    """Daikin DIII-NET Interface Gateway."""

    def __init__(
        self,
        modbus: ModbusUnit,
        report_timeout: float = REPORT_TIMEOUT,
        filter_reset_time: float = FILTER_RESET_TIME,
    ) -> None:
        """Initialise the D3net Gateway.

        modbus is the adapter, on a connection that other devices may share. It
        stays open between requests, and reconnects by itself when it is lost.

        report_timeout is how many seconds a unit has to report a command. If it
        takes longer, the next poll undoes the command.

        filter_reset_time is how many seconds polls leave a filter reset on for.
        """
        self._modbus = modbus
        self._report_timeout = report_timeout
        self._filter_reset_time = filter_reset_time
        modbus.set_message_spacing(THROTTLE_DELAY)
        modbus.require_timeout(REQUEST_TIMEOUT)
        # Held for each request and its repeats
        self._lock = asyncio.Lock()
        # Whether the last request was given up on, so its response could still come
        self._unanswered = False
        self._units: list[D3netUnit] = []
        self._system: SystemStatus | None = None
        # Indexes of the units that discovery left out
        self._skipped: list[int] = []
        # Time that reading errors last failed
        self._errors_failed: float | None = None

    @property
    def report_timeout(self) -> float:
        """Seconds that a unit has to report a command."""
        return self._report_timeout

    @property
    def filter_reset_time(self) -> float:
        """Seconds that polls leave a filter reset on for."""
        return self._filter_reset_time

    @property
    def units(self) -> list["D3netUnit"]:
        """Return the Units."""
        return self._units

    @property
    def system(self) -> SystemStatus | None:
        """System status as last read, or None if not read yet."""
        return self._system

    def communicating(self, index: int) -> bool:
        """Whether the adapter is in contact with a unit.

        When it isn't, the unit's registers keep the last values it reported.
        """
        if self._system is None:
            return True
        return (
            self._system.units_connected[index] and not self._system.units_error[index]
        )

    @property
    def lost_units(self) -> list[str]:
        """IDs of the units that the adapter has lost contact with.

        Includes the ones that discovery left out because of it.
        """
        indexes = [*self._skipped, *(unit.index for unit in self._units)]
        return [
            format_unit_id(index)
            for index in sorted(indexes)
            if not self.communicating(index)
        ]

    @property
    def new_unit_found(self) -> bool:
        """Whether there is a unit that discovery didn't find, or had to leave out."""
        if self._system is None or not self._system.initialised:
            return False
        known = {unit.index for unit in self._units}
        return any(
            self.communicating(index)
            for index in range(len(self._system.units_connected))
            if index not in known
        )

    async def _async_reconnect(self) -> None:
        """Drop the connection. The next request makes a new one.

        Must already hold the lock.
        """
        with suppress(ModbusConnectionError):
            await self._modbus.disconnect()
        self._unanswered = False

    @asynccontextmanager
    async def async_paused(self) -> AsyncIterator[None]:
        """Disconnect, and hold off all reads and writes until the block ends.

        Some modbus gateways mix up the responses of clients that are connected
        at the same time. This lets another connection have the gateway to itself.
        """
        async with self._lock:
            await self._async_reconnect()
            yield

    async def _async_request[T](self, request: Callable[[], Awaitable[T]]) -> T:
        """Send a request, and repeat it if it wasn't answered properly.

        Writes can be repeated too, as writing the same values again changes
        nothing. An error that the adapter answers with isn't repeated.
        """
        async with self._lock:
            retries = REQUEST_RETRIES
            while True:
                if self._unanswered:
                    # RTU responses don't say what they answer, so a late one
                    # could be taken for the response to this request
                    await self._async_reconnect()
                connected = self._modbus.connected
                try:
                    async with asyncio.timeout(BUSY_TIMEOUT):
                        return await request()
                except asyncio.CancelledError:
                    self._unanswered = True
                    raise
                except TimeoutError as ex:
                    self._unanswered = True
                    error = ex
                    if not isinstance(ex, ModbusError):
                        error = ModbusTimeoutError(
                            f"no answer within {BUSY_TIMEOUT} seconds"
                        )
                except ModbusProtocolError as ex:
                    self._unanswered = True
                    error = ex
                except ModbusConnectionError as ex:
                    error = ex
                # Nothing is gained by trying again at once to reach a gateway
                # that can't be connected to
                reached = connected or self._modbus.connected
                if not retries or not (
                    reached or isinstance(error, ModbusProtocolError)
                ):
                    raise error
                _LOGGER.debug("Repeating a request: %s", error)
                retries -= 1
                await asyncio.sleep(RETRY_DELAY)

    async def async_setup(self) -> None:
        """Discover the units."""
        try:
            async with asyncio.timeout(SETUP_TIMEOUT):
                await self._async_discover()
        except ModbusError:
            raise
        except TimeoutError as ex:
            raise ModbusTimeoutError(
                f"Discovery timed out after {SETUP_TIMEOUT} seconds"
            ) from ex

    async def _async_discover(self) -> None:
        """Find the units that are connected, and what they support."""
        system: SystemStatus = await self.async_read(SystemStatus)
        self._system = system
        _LOGGER.debug(
            "System Initialised: %s, Other Devices Exist: %s",
            system.initialised,
            system.other_device_exists,
        )
        if not system.initialised:
            # Its registers are only correct once it is ready (4P642495-1A p15)
            raise AdapterStartingError("The Daikin adapter is still starting up")

        units: list[D3netUnit] = []
        skipped: list[int] = []
        for index, connected in enumerate(system.units_connected):
            if not connected:
                continue
            if system.units_error[index]:
                skipped.append(index)
                continue
            capabilities = await self.async_read(UnitCapability, index)
            status = await self.async_read(UnitStatus, index)
            units.append(D3netUnit(self, index, capabilities, status))
        await self._async_discover_extras(units)
        self._units = units
        self._skipped = skipped

        # Logged once discovery has succeeded, so that failed attempts
        # don't repeat it.
        if skipped:
            _LOGGER.warning(
                "Skipped units the Daikin gateway reports a communication "
                "error for: %s. They won't be available until it is in "
                "contact with them again",
                ", ".join(format_unit_id(index) for index in skipped),
            )
        if units:
            _LOGGER.info("Discovered %s units", len(units))
        else:
            _LOGGER.warning("Discovered no usable units on the Daikin gateway")

    async def _async_discover_extras(self, units: list["D3netUnit"]) -> None:
        """Find what specialised units support.

        A failure only leaves out what hasn't been found by then. Ordinary units
        don't need these registers, and not every adapter may have them.
        """
        capabilities: dict[int, UnitExtraCapability] = {}
        try:
            async with asyncio.timeout(EXTRAS_TIMEOUT):
                try:
                    for unit in units:
                        # Ventilation units don't report any capabilities
                        if (
                            unit.capabilities.may_have_extras
                            and not unit.is_ventilation
                        ):
                            capabilities[unit.index] = await self.async_read(
                                UnitExtraCapability, unit.index
                            )
                except IllegalDataAddressError as ex:
                    _LOGGER.debug("No extra capabilities: %s", ex)
                for unit in units:
                    capability = capabilities.get(unit.index)
                    if unit.is_ventilation or (capability and capability.settable):
                        status = await self.async_read(UnitExtraStatus, unit.index)
                        unit.add_extras(capability, status)
        except IllegalDataAddressError as ex:
            _LOGGER.debug("No extra status: %s", ex)
        except (ModbusError, TimeoutError) as ex:
            _LOGGER.warning(
                "Could not check for ventilation, water heating and low noise "
                "functions, so some may be missing until the integration is "
                "reloaded: %s",
                str(ex) or "timed out",
            )

    async def async_update(self) -> None:
        """Update the system status, and the status and errors of all units."""
        self._system = await self.async_read(SystemStatus)
        units = [unit for unit in self._units if unit.communicating]
        for unit in units:
            await unit.async_update()
            if unit.extras:
                await unit.extras.async_update()
        await self._async_update_errors(units)

    async def _async_update_errors(self, units: list["D3netUnit"]) -> None:
        """Update the errors of the units that are due.

        A failure is only logged, as the status of the units is still good. It
        also holds off the reads of every unit, so that an adapter that doesn't
        answer them can't take up the time allowed for each poll.
        """
        if (
            self._errors_failed is not None
            and time.perf_counter() - self._errors_failed < CACHE_ERROR
        ):
            return
        self._errors_failed = None
        for unit in units:
            try:
                await unit.async_update_errors()
            except ModbusError as ex:
                self._errors_failed = time.perf_counter()
                _LOGGER.debug("Errors %s not updated: %s", unit.unit_id, ex)
                return

    async def async_read[D: InputBase](self, decoder: type[D], index: int = 0) -> D:
        """Load registers and return a decode object."""
        read = (
            self._modbus.read_holding_registers
            if decoder.TYPE == D3netRegisterType.Holding
            else self._modbus.read_input_registers
        )
        decoded = decoder(
            await self._async_request(
                lambda: read(decoder.address(index), decoder.COUNT)
            )
        )
        _LOGGER.debug("Read %02i %s", index, decoded)
        return decoded

    async def async_write(self, holding: HoldingBase, index: int) -> None:
        """Write holding registers, if they changed."""
        if not holding.dirty:
            return
        _LOGGER.debug("Write %02i %s", index, holding)
        # Space out writes to the same unit
        wait = holding.writeDelay(WRITE_INTERVAL)
        if wait > 0:
            _LOGGER.debug("Write %02i waiting %.2f s", index, wait)
            await asyncio.sleep(wait)
        await self._async_request(
            lambda: self._modbus.write_registers(
                holding.address(index), holding.registers
            )
        )
        holding.written()


class D3netRegisters[S: InputBase, H: HoldingBase]:
    """The status of a unit, and the holding registers that change it.

    The DTA116A51 only sends a command to a unit when a holding register value
    changes, and changes made elsewhere (wall controllers, central controllers,
    timers) don't update the holding registers. The spec (CB13A033 p13) says the
    BMS must copy status into holding whenever it reads status, "otherwise an
    operation from the HA system will be ignored". Keeping them in sync here
    means every command is a real change.
    """

    HOLDING: type[H]

    def __init__(
        self, gateway: D3netGateway, index: int, status: S, properties: list[str]
    ) -> None:
        """Initialize. properties are the ones of the status that can be set."""
        self._gateway = gateway
        self._index = index
        self._status = status
        self._properties = properties
        self._holding: H | None = None
        # Properties with a command that the unit hasn't reported yet: when the last
        # one was sent, and whether it replaced another that was still pending
        self._pending: dict[str, tuple[float, bool]] = {}
        # Keeps polls and commands apart. A poll that started before a command
        # would otherwise replace its result with the state from before it.
        self._lock = asyncio.Lock()

    @property
    def index(self) -> int:
        """Return unit index."""
        return self._index

    @property
    def properties(self) -> list[str]:
        """Names of the properties that can be set."""
        return self._properties

    @property
    def status(self) -> S:
        """Status object."""
        return self._status

    @property
    def holding(self) -> H | None:
        """Holding registers as last read or written, or None if not read yet."""
        return self._holding

    async def async_update(self) -> None:
        """Load the status, and copy it to the holding registers."""
        async with self._lock:
            status = await self._gateway.async_read(type(self._status), self._index)
            self._keep_commands(status)
            self._status = status
            try:
                if self._holding is None:
                    await self._async_read_holding()
                if not self._resetting_filter:
                    await self._async_sync()
            except ModbusError as ex:
                # Status was read fine. The next poll or command tries again.
                _LOGGER.debug("Holding %02i sync failed: %s", self._index, ex)

    @property
    def _resetting_filter(self) -> bool:
        """Whether a filter reset needs more time. A sync would end it."""
        return False

    def _keep_commands(self, status: S) -> None:
        """Put commands that the unit hasn't reported yet in a new status.

        Copying the old values to the holding registers would undo them.

        A command that replaced another is only checked when the time is up. After
        off and then on, a unit that reports on could be in the state from before
        both, and report off next.
        """
        for name, (sent, replaced) in list(self._pending.items()):
            value = getattr(self._status, name)
            age = time.perf_counter() - sent
            expired = age >= self._gateway.report_timeout
            if getattr(status, name) == value and (expired or not replaced):
                _LOGGER.debug("Verified %02i %s in %.0fs", self._index, name, age)
                del self._pending[name]
            elif expired:
                _LOGGER.warning("Timeout %02i %s verification", self._index, name)
                del self._pending[name]
            else:
                setattr(status, name, value)

    async def async_set(self, **changes: Any) -> None:
        """Send a command to change properties, together.

        If it fails the status is left as it was.
        """
        if unsupported := changes.keys() - set(self._properties):
            raise ValueError(f"The unit doesn't support {', '.join(unsupported)}")
        async with self._lock:
            await self._async_prepare()
            status = self._status.copy()
            for name, value in changes.items():
                setattr(status, name, value)
            self._holding.sync(status, self._properties)
            await self._async_write()
            now = time.perf_counter()
            for name in changes:
                if getattr(status, name) != getattr(self._status, name):
                    self._pending[name] = (now, name in self._pending)
            self._status = status

    async def _async_prepare(self) -> None:
        """Make sure that the holding registers match the status before a command."""
        # Only reload them if they're older than report_timeout, otherwise assume
        # we're authoritative. Also keep them just after a write, as they hold
        # the time the next write has to be spaced from.
        if self._holding is None or not (
            self._holding.readWithin(self._gateway.report_timeout)
            or self._holding.writtenWithin(self._gateway.report_timeout)
            or self._holding.writeDelay(WRITE_INTERVAL)
        ):
            await self._async_read_holding()
        # Polls don't do this during a filter reset
        await self._async_sync()

    async def _async_read_holding(self) -> None:
        """Load the holding registers."""
        self._holding = await self._gateway.async_read(self.HOLDING, self._index)

    async def _async_sync(self) -> None:
        """Copy the status into the holding registers, if they differ.

        This also ends a filter reset.
        """
        self._holding.sync(self._status, self._properties)
        await self._async_write()

    async def _async_write(self) -> None:
        """Write the holding registers if they changed, or forget them on failure.

        What the adapter has is then unknown, so they have to be read again.
        """
        try:
            await self._gateway.async_write(self._holding, self._index)
        except BaseException:
            self._holding = None
            raise


class D3netUnitExtras(D3netRegisters[UnitExtraStatus, UnitExtraHolding]):
    """What a specialised unit has beyond an ordinary indoor unit.

    Each property is only in `properties` when the unit supports it.
    """

    HOLDING = UnitExtraHolding

    def __init__(
        self,
        gateway: D3netGateway,
        index: int,
        capabilities: UnitExtraCapability | None,
        status: UnitExtraStatus,
    ) -> None:
        """Initialize. Only a ventilation unit has no capabilities."""
        if capabilities:
            properties = capabilities.settable
        else:
            # There is no capability for this, but a unit with it always has a mode
            properties = ["ventilation_mode"] if status.ventilation_mode else []
        super().__init__(gateway, index, status, properties)
        self._capabilities = capabilities

    @property
    def capabilities(self) -> UnitExtraCapability | None:
        """Capabilities object, or None for a ventilation unit."""
        return self._capabilities


class D3netUnit(D3netRegisters[UnitStatus, UnitHolding]):
    """Daikin Modbus Unit."""

    HOLDING = UnitHolding

    def __init__(
        self,
        gateway: D3netGateway,
        index: int,
        capabilities: UnitCapability,
        status: UnitStatus,
    ) -> None:
        """Unit Initialize"""
        # Only ventilation units have this mode, and they have no other
        self._is_ventilation = status.operating_mode == D3netOperationMode.VENT
        self._has_room_temperature = (
            not self._is_ventilation and capabilities.room_temperature_capable
        )
        properties = ["power"]
        if not self._is_ventilation:
            properties.append("operating_mode")
            if capabilities.fan_speed_capable or capabilities.fan_direct_capable:
                properties += ["fan_direct", "fan_speed"]
            if self._has_room_temperature:
                properties.append("temp_setpoint")
        elif status.ventilation_rate is not None:
            properties.append("ventilation_rate")
        super().__init__(gateway, index, status, properties)
        self._capabilities = capabilities
        self._errors: UnitError | None = None
        # The status bit when the errors were last read
        self._errors_normal_operation: bool | None = None
        self._extras: D3netUnitExtras | None = None

    @property
    def unit_id(self) -> str:
        """Return the Daikin unit ID."""
        return format_unit_id(self._index)

    @property
    def capabilities(self) -> UnitCapability:
        """Capabilities object for the unit."""
        return self._capabilities

    @property
    def setpoint_limits(self) -> tuple[int, int]:
        """Lowest and highest setpoint for the unit's current operating mode."""
        return self._capabilities.setpoint_limits(self._status.operating_mode)

    @property
    def communicating(self) -> bool:
        """Whether the adapter is in contact with the unit."""
        return self._gateway.communicating(self._index)

    @property
    def errors(self) -> UnitError | None:
        """Error object for the unit, or None if not read yet."""
        return self._errors

    @property
    def is_ventilation(self) -> bool:
        """Whether this is a ventilation unit, which doesn't heat or cool."""
        return self._is_ventilation

    @property
    def has_room_temperature(self) -> bool:
        """Whether the unit has a room temperature and setpoint."""
        return self._has_room_temperature

    @property
    def extras(self) -> D3netUnitExtras | None:
        """What a specialised unit has beyond others, or None without any."""
        return self._extras

    def add_extras(
        self, capabilities: UnitExtraCapability | None, status: UnitExtraStatus
    ) -> None:
        """Add what discovery found, if the unit supports any of it."""
        extras = D3netUnitExtras(self._gateway, self._index, capabilities, status)
        if extras.properties:
            self._extras = extras

    def _is_extra(self, name: str) -> bool:
        """Whether a property is one of the extras."""
        return self._extras is not None and name in self._extras.properties

    def supports(self, name: str) -> bool:
        """Whether the unit has a property that can be set, of its own or an extra."""
        return name in self._properties or self._is_extra(name)

    def value(self, name: str) -> Any:
        """Current value of a property that the unit supports."""
        source = self._extras if self._is_extra(name) else self
        return getattr(source.status, name)

    async def async_set(self, **changes: Any) -> None:
        """Send a command to change properties, together.

        The extras have registers of their own, so they can't be mixed with others.
        """
        if changes and all(self._is_extra(name) for name in changes):
            await self._extras.async_set(**changes)
        else:
            await super().async_set(**changes)

    @property
    def _resetting_filter(self) -> bool:
        """Whether a filter reset needs more time. A sync would end it."""
        return (
            self._holding is not None
            and self._holding.filter_reset
            and self._holding.writtenWithin(self._gateway.filter_reset_time)
        )

    async def async_reset_filter(self) -> None:
        """Reset the filter sign.

        The next command, or a poll after filter_reset_time, turns it off again.
        Otherwise the sign would never come back.

        Not in auto mode, as what the reset changes with it decides there whether
        the setpoint is for heating or cooling.
        """
        async with self._lock:
            if self._resetting_filter:
                return
            await self._async_prepare()
            if self._status.operating_mode is D3netOperationMode.AUTO:
                raise FilterResetError("The unit is in Auto mode")
            self._holding.filter_reset = True
            await self._async_write()

    async def async_update_errors(self) -> None:
        """Load unit errors, if they are old or the unit's status suggests a change.

        The spec says the normal operation bit is off during an error, but real
        units have been seen running normally with it off. So only a change of
        it is used, as a hint to read the errors early.
        """
        normal_operation = self._status.normal_operation
        if (
            self._errors is None
            or normal_operation != self._errors_normal_operation
            or not self._errors.readWithin(CACHE_ERROR)
        ):
            self._errors = await self._gateway.async_read(UnitError, self._index)
            self._errors_normal_operation = normal_operation
