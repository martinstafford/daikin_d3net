# The DTA116A51 adapter

## Documents

Comments in the code refer to the first two by number and page:

- **CB13A033**, D3NET-Modbus Communication Adaptor Functional Specifications, for the DTA116A51. Daikin doesn't appear to publish it online.
- **4P642495-1A**, the [Design Guide Modbus Interface DIII](https://www.daikin-ce.com/content/dam/document-library/Installer-reference-guide/ac/vrv/ekmbdxb/EKMBDXB_Design%20guide_4PEN642495-1A_English.pdf) for the EKMBDXB, a later adapter with the same registers and some more. It is the source for everything called "extra" in the code.
- [Modbus Interface DIII installation manual](https://www.daikin.co.uk/content/dam/document-library/installation-manuals/opt-and-acc/controls/ekmbdxb/EKMBDXB_4PEN635058-1_Installation%20manual_English.pdf) for the EKMBDXB (4PEN635058-1).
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

Writing 15 to the field clears the filter sign. It has to go back to 0, or the sign never appears again. The command only turns it on. `UnitHolding.sync` turns it off in the next copy or command, which for a poll is after `gateway.cache_write` seconds. It [hasn't worked on a real unit](#filter-reset-doesnt-clear-the-warning) yet.

The warning and the reset have the same address and bits, but the warning is in an input register (32002) and the reset in a holding register (42002).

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
- **Fan speed is slow to come back.** This is why `CACHE_WRITE` is as long as it is. Users can change it in the options. The lowest value allowed, `MIN_CACHE_WRITE`, is a guess.
- **Gateways that mix up clients.** Some network gateways send one connection the responses of another. Within one Home Assistant the connection is shared, and the connection test pauses polling (`async_paused`) where two could overlap. Nothing protects against a second Home Assistant, or another program, on the same gateway. It happened with a development copy: the log filled with unknown or unexpected responses, setup failed at times, and one unit was given another's fan speed, as the other's status was taken for its own and copied to its holding registers.

## Not confirmed on real hardware

### Filter reset doesn't clear the warning

On 30 December 2026 the maintainer tried a version that wrote 15 and left it until the next poll, at least 35 seconds later, as the code does now. The log showed both writes, but the warning stayed on. The version before it, which turned the reset off with a second write, was reported as not working either. So the cause is unlikely to be a reset that is too short. The register, bits and value agree with both documents. No later try is recorded, so update this after one.

Resetting the sign at a wall controller does turn the warning off in Home Assistant, as the maintainer has confirmed. So the status is read correctly and the adapter keeps it up to date. What fails is the command: either the adapter doesn't send it, or the unit ignores it.

To tell which, watch the adapter's H1P LED while pressing Filter Reset with a warning on, and compare it with a change of setpoint. It lights when the adapter sends a command to the bus.

- If it doesn't light, the adapter ignores the write. Try writing only the second holding register, as all three are written together now.
- If it does, the unit ignores the command, which could depend on the model.

### Demand, Fan Running and Heater

These bits (`thermo`, `fan` and `heat`) have been off in every register dump from real units seen so far. Only one of those was from a unit that was on, and its room was already below the setpoint. Climate's idle action and the system's Demand and Units Calling depend on `thermo`. To check, cool a room from well above the setpoint for a few minutes, then download diagnostics. In the first register of the unit's status, the 9th, 10th and 11th digits are demand, heater and fan.
