"""Daikin DIII-NET Interface Gateway."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
import logging
import time

from pymodbus.client import ModbusBaseClient
from pymodbus.exceptions import ModbusException

# from pymodbus.pdu import ModbusResponse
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
# Seconds before we read from a unit after writing to it.
# This is how long we don't care what manual changes are made on the panel and we'll overwrite them.
# The fan speed change takes a long time to propagate back to the modbus gateway so needs to be this high.
CACHE_WRITE = 35
# Seconds before we reload status information
CACHE_READ = 60
# Seconds before we reload error information, or try again after failing to
CACHE_ERROR = 60
# Seconds allowed for a complete poll of every unit.
# pymodbus bounds each individual request at MODBUS_TIMEOUT * (MODBUS_RETRIES + 1),
# but a gateway that accepts a connection and then never answers would stall a
# poll for that long *per unit* - minutes on a large install. Capping the whole
# poll keeps entity availability responsive.
UPDATE_TIMEOUT = 30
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
# Times to repeat a read that was answered with the wrong response before giving
# up. The DTA116A51 does this now and then, and answers the same read properly
# when it is sent again. 0 disables repeats. Repeats count towards UPDATE_TIMEOUT.
READ_RETRIES = 1
# Modbus exception code for a register that the adapter doesn't have
ILLEGAL_DATA_ADDRESS = 2
# Seconds to wait before each repeat.
READ_RETRY_DELAY = 0.5
# Polls in a row that can fail to sync a unit's holding registers before it's
# logged as a warning. A single failure is put right by the next poll.
SYNC_FAILURES_WARN = 3


class UnsupportedRegisterError(ConnectionError):
    """The adapter doesn't have the registers that were read."""


def format_unit_id(index: int) -> str:
    """Return the Daikin unit ID, such as 1-07, for a unit index."""
    return f"{index // 16 + 1}-{index % 16:02d}"


class D3netGateway:
    """Daikin DIII-NET Interface Gateway."""

    def __init__(
        self, client_factory: Callable[[], ModbusBaseClient], device_id: int
    ) -> None:
        """Initialise the D3net Gateway.

        client_factory is called to build a modbus client. A new client is built
        whenever the previous one has been discarded after a communications
        failure, so that a restarted gateway is picked up on the next poll.
        """
        self._device_id = device_id
        self._client_factory = client_factory
        self._client: ModbusBaseClient | None = None
        self._units: list[D3netUnit] | None = None
        self._system: SystemStatus | None = None
        # Indexes of the units that discovery left out
        self._skipped: list[int] = []
        # Time that reading errors last failed
        self._errors_failed: float | None = None
        self._throttle = None
        self._lock = asyncio.Lock()

    @property
    def units(self):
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
        indexes = [*self._skipped, *(unit.index for unit in self._units or [])]
        return [
            format_unit_id(index)
            for index in sorted(indexes)
            if not self.communicating(index)
        ]

    @property
    def skipped_unit_returned(self) -> bool:
        """Whether a unit that discovery left out can now be discovered."""
        return any(self.communicating(index) for index in self._skipped)

    @property
    def connected(self) -> bool:
        """Whether we currently hold a connection to the gateway."""
        return self._client is not None and self._client.connected

    async def _throttle_start(self):
        """Check if we need to delay and sleep."""
        if self._throttle:
            delay = time.perf_counter() - self._throttle
            if delay < THROTTLE_DELAY:
                await asyncio.sleep(THROTTLE_DELAY - delay)

    async def _throttle_end(self):
        """Register the time that we finished the last operation."""
        self._throttle = time.perf_counter()

    def _discard_client(self):
        """Throw away the current client after a failure.

        The next connection attempt then starts from a clean client, which is
        what allows us to recover from the remote gateway being restarted.
        """
        if self._client is not None:
            try:
                self._client.close()
            except Exception:  # noqa: BLE001 - closing must never mask the original error
                _LOGGER.debug("Daikin Modbus error while closing", exc_info=True)
            self._client = None

    async def _async_connect(self):
        """Connect modbus client."""
        if self._client is None:
            self._client = self._client_factory()
        if self._client.connected:
            return

        host = self._client.comm_params.host
        port = self._client.comm_params.port
        try:
            result = await self._client.connect()
        except (ModbusException, OSError, asyncio.TimeoutError) as ex:
            self._discard_client()
            _LOGGER.debug("Daikin Modbus unable to connect to %s:%s", host, port)
            raise ConnectionError(
                f"Daikin Modbus unable to connect to {host}:{port}: {ex}"
            ) from ex

        if not result:
            self._discard_client()
            _LOGGER.debug("Daikin Modbus unable to connect to %s:%s", host, port)
            raise ConnectionError(f"Daikin Modbus unable to connect to {host}:{port}")

        _LOGGER.debug("Daikin Modbus connected to %s:%s", host, port)

    async def async_close(self):
        """Disconnect modbus client."""
        async with self._lock:
            if self._client is not None:
                try:
                    self._client.close()
                except (ModbusException, OSError) as ex:
                    # Closing runs in a finally block, so a failure here must
                    # never replace the error that caused the close.
                    _LOGGER.debug("Daikin Modbus error while closing: %s", ex)
                    self._client = None

    async def async_disconnect(self):
        """Force the connection closed and discard the client.

        Used when an operation was cancelled part way through, which leaves the
        client's transaction state unknown and the connection untrustworthy.
        """
        async with self._lock:
            self._discard_client()

    @asynccontextmanager
    async def async_paused(self) -> AsyncIterator[None]:
        """Disconnect, and hold off all reads and writes until the block ends.

        Some modbus gateways mix up the responses of clients that are connected
        at the same time. This lets another client have the gateway to itself.
        The next read or write reconnects.
        """
        async with self._lock:
            self._discard_client()
            yield

    async def async_setup(self):
        """Return a bool array of connected units."""
        async with self._lock:
            try:
                async with asyncio.timeout(SETUP_TIMEOUT):
                    await self._async_setup()
            except TimeoutError as ex:
                self._discard_client()
                raise ConnectionError(
                    f"Daikin Modbus discovery timed out after {SETUP_TIMEOUT} seconds"
                ) from ex

    async def _async_setup(self):
        """Discover units. Must already hold the lock."""
        await self._async_connect()
        if not self._units:
            self._units = []
            self._skipped = []
            system_decoder: SystemStatus = await self._async_read(SystemStatus)
            self._system = system_decoder
            _LOGGER.debug(
                "System Initialised: %s, Other Devices Exist: %s",
                system_decoder.initialised,
                system_decoder.other_device_exists,
            )

            for index, connected in enumerate(system_decoder.units_connected):
                if not connected:
                    continue
                if system_decoder.units_error[index]:
                    self._skipped.append(index)
                    continue
                capabilities: UnitCapability = await self._async_read(
                    UnitCapability, index
                )
                status: UnitStatus = await self._async_read(UnitStatus, index)
                unit = D3netUnit(self, index, capabilities, status)
                self._units.append(unit)
            await self._async_discover_extras()

            # Logged once discovery has succeeded, so that failed attempts
            # don't repeat it.
            if self._skipped:
                _LOGGER.warning(
                    "Skipped units the Daikin gateway reports a communication "
                    "error for: %s. They won't be available until it is in "
                    "contact with them again",
                    ", ".join(format_unit_id(index) for index in self._skipped),
                )
            if self._units:
                _LOGGER.info("Discovered %s units", len(self._units))
            else:
                _LOGGER.warning("Discovered no usable units on the Daikin gateway")

    async def _async_discover_extras(self):
        """Find what specialised units support. Must already hold the lock.

        A failure only leaves out what hasn't been found by then. Ordinary units
        don't need these registers, and not every adapter may have them.
        """
        capabilities: dict[int, UnitExtraCapability] = {}
        try:
            async with asyncio.timeout(EXTRAS_TIMEOUT):
                try:
                    for unit in self._units:
                        # Ventilation units don't report any capabilities
                        if (
                            unit.capabilities.may_have_extras
                            and not unit.is_ventilation
                        ):
                            capabilities[unit.index] = await self._async_read(
                                UnitExtraCapability, unit.index
                            )
                except UnsupportedRegisterError as ex:
                    _LOGGER.debug("No extra capabilities: %s", ex)
                for unit in self._units:
                    capability = capabilities.get(unit.index)
                    if unit.is_ventilation or (
                        capability and D3netUnitExtras.supported(capability)
                    ):
                        status = await self._async_read(UnitExtraStatus, unit.index)
                        unit.add_extras(capability, status)
        except UnsupportedRegisterError as ex:
            _LOGGER.debug("No extra status: %s", ex)
        except (ConnectionError, TimeoutError) as ex:
            # A timeout can leave a request unanswered
            self._discard_client()
            _LOGGER.warning(
                "Could not check for ventilation, water heating and low noise "
                "functions, so some may be missing until the integration is "
                "reloaded: %s",
                str(ex) or "timed out",
            )

    async def async_update(self):
        """Update the system status, and the status and errors of all units."""
        self._system = await self.async_read(SystemStatus)
        units = [unit for unit in self._units if unit.communicating]
        for unit in units:
            await unit.async_update_status()
            if unit.extras:
                await unit.extras.async_update()
        await self._async_update_errors(units)

    async def _async_update_errors(self, units: list["D3netUnit"]):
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
            except ConnectionError as ex:
                self._errors_failed = time.perf_counter()
                _LOGGER.debug("Errors %s not updated: %s", unit.unit_id, ex)
                return

    async def async_read(self, Decoder: type[InputBase], index: int = 0) -> InputBase:
        """Load registers and return a decode object."""
        async with self._lock:
            return await self._async_read(Decoder, index)

    async def _async_read(self, Decoder: type[InputBase], index: int = 0) -> InputBase:
        """Load registers and return a decode object. Must already hold the lock."""
        address = Decoder.address(index)
        for read_retries in range(READ_RETRIES, -1, -1):
            await self._async_connect()
            await self._throttle_start()
            try:
                if Decoder.TYPE == D3netRegisterType.Holding:
                    response = await self._client.read_holding_registers(
                        address=address,
                        count=Decoder.COUNT,
                        device_id=self._device_id,
                    )
                else:
                    response = await self._client.read_input_registers(
                        address=address,
                        count=Decoder.COUNT,
                        device_id=self._device_id,
                    )
            except (ModbusException, OSError, asyncio.TimeoutError) as ex:
                self._discard_client()
                raise ConnectionError(
                    f"Daikin Modbus read of address {address} failed: {ex}"
                ) from ex

            if response.isError():
                self._discard_client()
                unsupported = (
                    getattr(response, "exception_code", None) == ILLEGAL_DATA_ADDRESS
                )
                raise (UnsupportedRegisterError if unsupported else ConnectionError)(
                    f"Daikin Modbus read of address {address} returned an error: {response}"
                )

            if len(response.registers) == Decoder.COUNT:
                break

            # Not a response to a register read. Repeat the read on a new connection.
            self._discard_client()
            if not read_retries:
                raise ConnectionError(
                    f"Daikin Modbus read of address {address} returned "
                    f"{len(response.registers)} registers instead of {Decoder.COUNT}"
                )
            _LOGGER.debug(
                "Read of address %s returned %s, reading again", address, response
            )
            await asyncio.sleep(READ_RETRY_DELAY)

        decoder = Decoder(response.registers)
        _LOGGER.debug(
            "Read %02i %s",
            index,
            decoder,
        )
        await self._throttle_end()
        return decoder

    async def async_write(
        self, decode: HoldingBase, index: int, timestamp: bool = True
    ):
        """Write a register.

        timestamp=False marks a write that only copies the unit's current
        state into the holding registers (see D3netUnit.async_sync_holding).
        """
        _LOGGER.debug(
            "%s %02i %s", ("Write" if decode.dirty else "Skipped write"), index, decode
        )
        if decode.dirty:
            # Space out writes to the same unit. Wait before taking the lock so
            # writes to other units aren't held up.
            wait = decode.writeDelay(WRITE_INTERVAL)
            if wait > 0:
                _LOGGER.debug("Write %02i waiting %.2f s", index, wait)
                await asyncio.sleep(wait)
            async with self._lock:
                await self._async_connect()
                await self._throttle_start()
                address = decode.address(index)
                try:
                    response = await self._client.write_registers(
                        address=address,
                        device_id=self._device_id,
                        values=decode.registers,
                    )
                except (ModbusException, OSError, asyncio.TimeoutError) as ex:
                    self._discard_client()
                    raise ConnectionError(
                        f"Daikin Modbus write of address {address} failed: {ex}"
                    ) from ex

                if response.isError():
                    self._discard_client()
                    raise ConnectionError(
                        f"Daikin Modbus write of address {address} returned an error: {response}"
                    )

                await self._throttle_end()
                decode.written(timestamp)


class D3netUnitExtras:
    """What a specialised unit has beyond an ordinary indoor unit.

    Each property is only in `properties` when the unit supports it.
    """

    def __init__(
        self,
        gateway: D3netGateway,
        index: int,
        capabilities: UnitExtraCapability | None,
        status: UnitExtraStatus,
    ) -> None:
        """Initialize. Only a ventilation unit has no capabilities."""
        self._gateway = gateway
        self._index = index
        self._capabilities = capabilities
        self._status = status
        self._holding: UnitExtraHolding | None = None
        # Keeps a poll and commands from changing the holding registers together
        self._lock = asyncio.Lock()
        if capabilities:
            self._properties = self.supported(capabilities)
        else:
            # There is no capability for this, but a unit with it always has a mode
            self._properties = ["ventilation_mode"] if status.ventilation_mode else []

    @staticmethod
    def supported(capabilities: UnitExtraCapability) -> list[str]:
        """Names of the properties that a unit with these capabilities has."""
        properties = []
        if capabilities.leaving_water_capable:
            # A unit that only heats or only cools has no limits for the other
            for name in ("heating_water", "cooling_water"):
                low, high = getattr(capabilities, f"{name}_limits")
                if low < high:
                    properties.append(f"{name}_setpoint")
        if capabilities.low_noise_capable:
            properties.append("low_noise")
        if capabilities.reheat_capable:
            properties += ["reheat", "storage_setpoint"]
        return properties

    @property
    def properties(self) -> list[str]:
        """Names of the properties that the unit supports."""
        return self._properties

    @property
    def capabilities(self) -> UnitExtraCapability | None:
        """Capabilities object, or None for a ventilation unit."""
        return self._capabilities

    @property
    def status(self) -> UnitExtraStatus:
        """Status object."""
        return self._status

    @property
    def holding(self) -> UnitExtraHolding | None:
        """Holding registers as last read or written, or None if not read yet."""
        return self._holding

    async def async_update(self):
        """Load the status, unless a command was just sent."""
        async with self._lock:
            if self._holding and self._holding.writeWithin(CACHE_WRITE):
                return
            self._status = await self._gateway.async_read(UnitExtraStatus, self._index)
            try:
                await self._async_sync_holding()
            except ConnectionError as ex:
                # The next poll or command tries again
                _LOGGER.debug("Extra holding %02i sync failed: %s", self._index, ex)

    async def async_set(self, name: str, value):
        """Send a command to change a property."""
        if name not in self._properties:
            raise ValueError(f"The unit doesn't support {name}")
        async with self._lock:
            if self._holding is None:
                await self._async_sync_holding()
            setattr(self._holding, name, value)
            await self._async_write()
            setattr(self._status, name, value)

    async def _async_sync_holding(self):
        """Copy the status into the holding registers if they differ.

        Only a change of them is sent to the unit. See D3netUnit.async_sync_holding.
        """
        if self._holding is None:
            self._holding = await self._gateway.async_read(
                UnitExtraHolding, self._index
            )
        self._holding.sync(self._status, self._properties)
        await self._async_write(timestamp=False)

    async def _async_write(self, timestamp: bool = True):
        """Write the holding registers if they changed, or forget them on failure."""
        try:
            await self._gateway.async_write(self._holding, self._index, timestamp)
        except ConnectionError:
            self._holding = None
            raise


class D3netUnit:
    """Daikin Modbus Unit Configration."""

    SYNC_PROPERTIES = [
        "power",
        "fan_direct",
        "fan_speed",
        "operating_mode",
        "temp_setpoint",
    ]

    def __init__(
        self,
        gateway: D3netGateway,
        index: int,
        capabilities: UnitCapability,
        status: UnitStatus,
    ) -> None:
        """Unit Initialize"""
        self._gateway = gateway
        self._index = index
        self._capabilities: UnitCapability = capabilities
        self._status: UnitStatus = status
        self._holding: UnitHolding | None = None
        self._sync_failures = 0
        self._errors: UnitError | None = None
        # The status bit when the errors were last read
        self._errors_normal_operation: bool | None = None
        # Only ventilation units have this mode, and they have no other
        self._is_ventilation = status.operating_mode == D3netOperationMode.VENT
        self._has_ventilation_rate = (
            self._is_ventilation and status.ventilation_rate is not None
        )
        self._extras: D3netUnitExtras | None = None
        self._sync_properties = self.SYNC_PROPERTIES
        if self._is_ventilation:
            self._sync_properties = ["power"]
            if self._has_ventilation_rate:
                self._sync_properties.append("ventilation_rate")

    @property
    def index(self) -> int:
        """Return unit index."""
        return self._index

    @property
    def unit_id(self) -> str:
        """Return the Daikin unit ID."""
        return format_unit_id(self._index)

    @property
    def capabilities(self) -> UnitCapability:
        """Capabilities object for the unit."""
        return self._capabilities

    @property
    def status(self) -> UnitStatus:
        """Status object for the unit."""
        return self._status

    @property
    def holding(self) -> UnitHolding | None:
        """Holding registers as last read or written, or None if not read yet."""
        return self._holding

    @property
    def setpoint_limits(self) -> tuple[int, int]:
        """Lowest and highest setpoint for the unit's current operating mode."""
        return self._capabilities.setpoint_limits(self._status.operating_mode)

    @property
    def communicating(self) -> bool:
        """Whether the adapter is in contact with the unit."""
        return self._gateway.communicating(self._index)

    @property
    def demand(self) -> bool:
        """Whether the unit is calling for heating or cooling."""
        return self._status.power and self._status.thermo

    @property
    def errors(self) -> UnitError | None:
        """Error object for the unit, or None if not read yet."""
        return self._errors

    @property
    def is_ventilation(self) -> bool:
        """Whether this is a ventilation unit, which doesn't heat or cool."""
        return self._is_ventilation

    @property
    def has_ventilation_rate(self) -> bool:
        """Whether this is a ventilation unit with a rate that can be changed."""
        return self._has_ventilation_rate

    @property
    def extras(self) -> D3netUnitExtras | None:
        """What a specialised unit has beyond others, or None without any."""
        return self._extras

    def add_extras(
        self, capabilities: UnitExtraCapability | None, status: UnitExtraStatus
    ):
        """Add what discovery found, if the unit supports any of it."""
        extras = D3netUnitExtras(self._gateway, self._index, capabilities, status)
        if extras.properties:
            self._extras = extras

    def supports(self, name: str) -> bool:
        """Whether the unit has a property of D3netUnitExtras."""
        return self._extras is not None and name in self._extras.properties

    def filter_reset(self):
        """Reset the filter status."""
        self._holding.filter_reset = True

    async def async_update_status(self):
        """Load unit status."""
        # Don't update status if we've just written
        if self._holding is None or not self._holding.writeWithin(CACHE_WRITE):
            self._status = await self._gateway.async_read(UnitStatus, self._index)
            await self.async_sync_holding()
        else:
            _LOGGER.debug(
                "Read %02i skipped on read-after-write delay",
                self._index,
            )

    async def async_update_errors(self):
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

    async def async_sync_holding(self):
        """Copy the unit's status into the holding registers if they differ.

        The DTA116A51 only sends a command to a unit when a holding register
        value changes, and changes made elsewhere (wall controllers, central
        controllers, timers) don't update the holding registers. The spec
        (CB13A033 p13) says the BMS must copy status into holding whenever it
        reads status, "otherwise an operation from the HA system will be
        ignored". Keeping them in sync here means every later command is a
        real change, so async_write_prepare() has nothing to sync.

        Only called after a status read, which never happens within
        CACHE_WRITE of a command, so this can't undo a command the unit
        hasn't reported yet.
        """
        try:
            if self._holding is None:
                # Read once. After that only this integration writes them.
                self._holding = await self._gateway.async_read(UnitHolding, self._index)
            if self._holding.dirty:
                return
            if not self._holding.differs(self._status, self._sync_properties):
                self._sync_succeeded()
                return
            _LOGGER.debug(
                "Holding %02i out of sync with status, syncing", self._index
            )
            self._holding.sync(self._status, self._sync_properties)
            # This copies the unit's own state, so status won't lag behind it:
            # don't start the read-after-write delay.
            await self._gateway.async_write(
                self._holding, self._index, timestamp=False
            )
            self._sync_succeeded()
        except ConnectionError as ex:
            # Status was read fine; drop the cache so the next poll or command
            # reads the holding registers again.
            self._holding = None
            self._sync_failures += 1
            if self._sync_failures == SYNC_FAILURES_WARN:
                _LOGGER.warning(
                    "Unable to sync unit %s's holding registers with its status, so "
                    "it may ignore commands: %s",
                    self.unit_id,
                    ex,
                )
            else:
                _LOGGER.debug("Unit %s holding sync failed: %s", self.unit_id, ex)

    def _sync_succeeded(self):
        """Note that the holding registers match status, and log it after a warning."""
        if self._sync_failures >= SYNC_FAILURES_WARN:
            _LOGGER.info(
                "Unit %s's holding registers are in sync with its status again",
                self.unit_id,
            )
        self._sync_failures = 0

    async def async_write_prepare(self):
        """Prepare the holding registers for a write by reading them and making sure they match the current status."""
        # Only reload holding if it's not dirty and older than CACHE_WRITE, otherwise assume we're authorative.
        # Also keep it just after a sync write, as it holds the time the next write has to be spaced from.
        if self._holding is None or (
            not self._holding.dirty
            and not self._holding.readWithin(CACHE_WRITE)
            and not self._holding.writeWithin(CACHE_WRITE)
            and not self._holding.writeDelay(WRITE_INTERVAL)
        ):
            self._holding = await self._gateway.async_read(UnitHolding, self._index)
            self._holding.sync(self._status, self._sync_properties)
            if self._holding.dirty:
                # The holding registers are out of sync with status, so update them before making changes.
                # This is the whole point of doing a Prepare.
                _LOGGER.debug(
                    "Holding %02i out of sync with status, performing sync write",
                    self._index,
                )
                await self._gateway.async_write(self._holding, self._index)
        else:
            _LOGGER.debug(
                "Prepare %02i skipped on read-after-write delay",
                self._index,
            )

    async def async_write_commit(self):
        """Write any dirty holding registers."""
        # Copy the updated status registers into the holding registers
        self._holding.sync(self._status, self._sync_properties)
        # They'll only write if there was something made dirty
        await self._gateway.async_write(self._holding, self._index)

        # If we're resetting the filter, we need to clear the reset and write it again
        if self._holding.filter_reset:
            self._holding.filter_reset = False
            await self._gateway.async_write(self._holding, self._index)
