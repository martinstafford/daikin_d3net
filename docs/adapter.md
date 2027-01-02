# The DTA116A51 adapter

## Documents

Comments in the code refer to the first two by number and page:

- **CB13A033**, D3NET-Modbus Communication Adaptor Functional Specifications, for the DTA116A51. Daikin doesn't appear to publish it online.
- **4P642495-1A**, the [Design Guide Modbus Interface DIII](https://www.daikin-ce.com/content/dam/document-library/Installer-reference-guide/ac/vrv/ekmbdxb/EKMBDXB_Design%20guide_4PEN642495-1A_English.pdf) for the EKMBDXB, a later adapter with the same registers and some more. It is the source for everything called "extra" in the code.
- [Modbus Interface DIII installation manual](https://www.daikin.co.uk/content/dam/document-library/installation-manuals/opt-and-acc/controls/ekmbdxb/EKMBDXB_4PEN635058-1_Installation%20manual_English.pdf) for the EKMBDXB (4PEN635058-1).
- **DCM014A51**, the [design guide of the iTM's BACnet gateway](https://daikincomfort.com/docs/default-source/itm-bacnet-server-gateway-option/itmv2-10_bacnetservergatewaydesignguide.pdf), another controller on the same bus. It describes how units behave, such as masters and groups.
- [Building Automation Application Guide](https://daikincomfort.com/docs/default-source/interface-for-use-bacnet-/ag-2020-building-automation-ap.pdf), which describes the DTA116A51 and what it can monitor and control.

Check a claim about a register against these, and not against other projects.

## Addresses

The documents number registers from 1 with a prefix: 30001 is input register 0, and 40001 is holding register 0. Units have an index from 0 to 63, where index = (first digit - 1) × 16 + second number. So 1-00 is 0, 2-03 is 19 and 4-15 is 63.

| Class | Documents | Address | Per unit | Type |
|---|---|---|---|---|
| `SystemStatus` | 30001 | 0 | - | Input |
| `UnitCapability` | 31001 | 1000 + 3 × index | 3 | Input |
| `UnitExtraCapability` | 31401 | 1400 + 4 × index | 3 of 4 | Input |
| `UnitStatus` | 32001 | 2000 + 6 × index | 6 | Input |
| `UnitExtraStatus` | 32801 | 2800 + 4 × index | 4 | Input |
| `UnitError` | 33601 | 3600 + 2 × index | 2 | Input |
| `UnitHolding` | 42001 | 2000 + 3 × index | 3 | Holding |
| `UnitExtraHolding` | 42401 | 2400 + 4 × index | 4 | Holding |

In `encoding.py` bits are numbered through the whole block. Bit 20 is bit 4 of the second register. The debug log and diagnostics print registers in binary with the highest bit first.

Not used: 41001 (force every unit off) and the locks for wall controllers.

## Rules

### Commands only act on a change

The adapter sends a command to a unit only when the value of a holding register changes. A wall controller changes the status, but not the holding registers. So if someone turns a unit off at the wall, the holding register still says on, and writing on again does nothing.

Status therefore has to be copied to the holding registers whenever it is read. Don't remove this to save writes.

### Writes need time between them

Writes to the same register must be more than 0.5 seconds apart, or a change can be missed. `WRITE_INTERVAL` is longer than that, and applies to any two writes to a unit, including copies of the status.

### Fan control flag

Bits 4 to 7 of the first holding register must be 6 for the fan speed and direction to have any effect, and 0 for a unit without a fan. The flag covers both together, so if either is unknown, both are left out and the flag is 0. Ventilation units ignore it.

### Filter reset

Writing 15 to the field clears the filter sign, but [not if it is the only change](#filter-reset-needs-another-change-with-it). So setting `UnitHolding.filter_reset` also changes the heat/cool selector, in bits 8 and 9 of the same register, between 1 and 2.

The reset has to go back to 0, or the sign never appears again. The command only turns it on. `UnitHolding.sync` ends it in the next copy or command, which for a poll is after `gateway.filter_reset_time` seconds (an option, `FILTER_RESET_TIME` by default), and that changes the selector back. Nothing has to be remembered, so this also works after a restart. A selector that was 0 ends up as 1.

In auto mode the selector decides whether the setpoint is for heating or cooling (CB13A033 p26), so there the reset is refused. In other modes it doesn't matter, and we write it nowhere else.

The warning and the reset have the same address and bits, but the warning is in an input register (32002) and the reset in a holding register (42002).

### Waiting for a command to be reported

Copying a status from before a command to the holding registers would undo the command. So `_keep_commands` puts commands that are still pending in each new status first. A property stops being pending when the unit reports its value, or after `gateway.report_timeout` seconds.

A command that replaces a pending one for the same property always waits the full time, and the unit's value is only compared with the last one written then. After off and then on, a unit that reports on could still be in the state from before both, and report off next.

Until it is reported, a change of the same property at the wall doesn't show. A command that the unit ignores shows as if it worked until the time is up.

### Modes

Writing a mode that the unit isn't capable of is answered with an "illegal data" error, so only capable modes are offered. In a unit that isn't the cool/heat master the mode can read as "dependent", which has no equivalent in Home Assistant.

### Ventilation rate

A low rate is 3 in the status, but 2 in the holding register. Copying 3 would make it high. `VENTILATION_LOW` of each class handles this.

### Starting up and losing contact

After power on the registers aren't correct until the adapter reports that it is initialised. It can take up to 10 minutes to notice a unit that has been added or lost. A lost unit's registers keep their last values, so check `unit.communicating` before trusting them.

## Kinds of unit

There is no register for the kind, so it is worked out:

| Kind | Recognised by |
|---|---|
| Ordinary | Any fan control, fan mode or dry mode |
| Ventilation (VAM) | Ventilation as its operating mode. It reports no capabilities. |
| Hydrobox, heating, applied | None of the above, so their extra registers are read |
| Applied | Also no setpoint limits, so no room temperature or setpoint |

Only ordinary units have been tested on real hardware.

## Seen on real hardware, and not in the documents

- **Wrong responses.** A few times a day it answers a read as if it had been another kind. The same read then works, so requests are repeated once.
- **Late responses.** An RTU response doesn't say what it answers. After a request that was given up on, the connection is dropped first, or the late response could be taken for another unit's.
- **Normal operation bit.** The specification says it is off during an error, but units have been seen running well with it off. Only a *change* of it is used, to read errors early.
- **Fan running bit.** It was off in registers captured from a unit that was cooling, so don't work out other states from it. See [Demand, Fan Running and Heater](#demand-fan-running-and-heater).
- **Fan speed is slow to come back.** The adapter appears to update it only about once a minute, while power and the setpoint show much sooner. On a DTA116A51 on 2 January 2027 it took from 11 seconds to nearly a minute, and on the maintainer's adapter between 55 and 65 seconds the one time it was measured. `REPORT_TIMEOUT` has to be longer than that. Setpoints there were reported by the next poll, 3 to 10 seconds after the command. Other properties haven't been measured. Users can change it in the options. The lowest value allowed, `MIN_REPORT_TIMEOUT`, is a guess.
- **Gateways that mix up clients.** Some network gateways send one connection the responses of another. Within one Home Assistant the connection is shared, and the connection test pauses polling (`async_paused`) where two could overlap. Nothing protects against a second Home Assistant, or another program, on the same gateway. It happened with a development copy: the log filled with unknown or unexpected responses, setup failed at times, and one unit was given another's fan speed, as the other's status was taken for its own and copied to its holding registers.

## Not confirmed on real hardware

### Filter reset needs another change with it

This isn't in the documents. What the maintainer has tried:

| Date | Tried | Unit | Warning | Evidence |
|---|---|---|---|---|
| Before 30 December 2026 | 15, then 0 with a second write | Not recorded | Stayed on | Reported |
| 30 December 2026 | 15 in a write of all three registers, left for at least 35 seconds | Not recorded | Stayed on | Reported |
| 2 January 2027 | 15 written with function 06 to its own register only, left for 43 seconds | 1-04, off | Stayed on, also 12 minutes later | Log |
| 2 January 2027 | The same | 1-07, on and cooling | Stayed on | Reported |
| 2 January 2027 | 15 and a change from Cool to Fan in one write of all three, left for 42 seconds | 1-07, on and cooling | **Cleared** | Log |
| 2 January 2027 | 15 and the selector from 1 to 2 in one write of all three, left for 42 seconds | 1-06, on in Cool | **Cleared**, and stayed off after the reset ended | Log |

The code does the last one. It has worked on one unit, so these are still open:

- Whether it works on a unit that is off, in another mode than Cool, or of another model.
- Whether a shorter reset is enough. With `FILTER_RESET_TIME` and the default polling interval it can be shorter than the ones above that worked. Users can choose one as short as `MIN_FILTER_RESET_TIME`.
- Whether it works with the EKMBDXB. Its guide leaves the selector's bits undefined (4P642495-1A p34).

For units that share a wall controller, DCM014A51 (pp24-25) says to send commands only to the group's designated unit, as others may not follow them. The maintainer's units each have their own.

### Reading a unit right after a command

Up to v2.1.5 polls skipped a unit for 35 seconds after a command. Now they read it and copy its status, apart from the pending properties. If a unit briefly reports something wrong in another property while it changes, that is sent back to it. It didn't happen in a log of 2 January 2027, with six setpoint changes and one of the fan speed on unit 1-02 while it was cooling. Three of the setpoints were within two seconds. Power, the mode, the fan direction and a filter reset weren't in it, so they are still to be checked. The debug log has how long each property took to be reported.

### Demand, Fan Running and Heater

`fan` and `thermo` were on in a log of 2 January 2027 for both units that were on, and off for the seven that were off. So they do work, but `thermo` is in doubt: both units were cooling to 23 degrees with their rooms at 20.2 and 19.5. An earlier dump, of another unit that was on with its room below the setpoint, had both off. `heat` hasn't been seen on. Climate's idle action and the system's Demand and Units Calling depend on `thermo`. To check, cool a room from well above the setpoint for a few minutes, then download diagnostics. In the first register of the unit's status, the 9th, 10th and 11th digits are demand, heater and fan.
