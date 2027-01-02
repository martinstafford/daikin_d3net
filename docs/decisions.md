# Decisions

Choices that look like mistakes, or go against a Home Assistant guideline, but are deliberate. Don't change them as part of a cleanup. If one really needs to change, ask the maintainer first.

## Entities

**Icons are set in code (`ENTITY_ICONS`), not in `icons.json`.** Icons in `icons.json` aren't part of the entity's state, and the maintainer's cards and templates use them from there. They were moved once and had to be put back.

**Options of selects are capitalised English (`Cool`, `Energy Recovery`).** The guideline is lower case keys with translations. Existing automations use these texts.

**Climate shows Daikin's auto as `heat_cool`.** Home Assistant's `auto` is for modes where the user can't set the temperature. It was `auto` up to v2.0.1. The Mode and State entities still say Auto.

**"Slave ID" and "Cool/Heat Master" are the names on purpose.** They were replaced with other words once, and the maintainer had that reverted. They are also Modbus's and Daikin's terms.

**Filter Warning isn't a diagnostic entity**, unlike the errors. Someone in the house has to do something about it, and diagnostic entities are left out of automatic dashboards.

**Filter Reset also changes the heat/cool selector**, which looks unrelated. The reset [did nothing on its own](adapter.md#filter-reset-needs-another-change-with-it) on real units. A change to Fan worked too, but that stops the cooling. Don't simplify it to only writing the reset.

**The system's groups only contain the units that are affected now**, and so change with each poll. They contained every unit at first, which looked as if units without a problem had one.

**Ventilation units have no Climate entity.** They have no temperature or setpoint. They have a Fan entity instead, next to Ventilation Mode and Ventilation Rate.

**Fan shows a speed and a preset at once.** In many fans a preset replaces the speed, but a ventilation unit's rate and mode don't depend on each other. Setting a speed turns on the unit, as the speed is 0 when it is off. Setting a preset doesn't.

**Stored hot water has no Water Heater entity.** The design guide (4P642495-1A) has no register for the tank's temperature, and none to turn hot water on or off. The unit's power is only for space heating and cooling. Reheat isn't an on/off control either: [Daikin's manual for a hydrobox](https://www.daikin.ie/content/dam/document-library/operation-manuals/ac/vrv/hxhd-a8/HXHD-A8_OM_4PEN404572-1_2015_04_Operation%20Manuals_English.pdf) says it keeps the tank between limits of its own, while storage heats it to the setpoint separately. So the entity could say off while the tank is heated. Reconsider if registers from a real unit show a tank temperature.

**A setting can have more than one entity**, such as Climate and the Mode, Fan Speed and Power entities, or Fan and the Ventilation ones. They are for dashboards and automations that use one setting.

**Cool/Heat Master, Defrost or Hot Start, Forced Off and the errors are on units, not on the system.** The adapter reports them per unit. There can be several masters, and defrost shares its bit with hot start of the unit itself. To show something for the whole system, add a group and keep the unit's entity.

**Error Description's state is the code in lower case**, such as `c7`. Translations turn it into the meaning. A code without one is shown as it is. There is no list of codes in the code, as it would be one more to keep the same as the translations.

## Translations

**There is no `strings.json`.** Home Assistant only reads `translations/` in a custom integration. `strings.json` is the source for integrations that are part of Home Assistant, so `en.json` is the source here.

## Connection and polling

**We don't depend on `pymodbus`, or manage a connection.** Home Assistant does, so that integrations can share a gateway. Don't add a client or a lock for the connection.

**Errors of a failed sync are only logged at debug level.** The status was read correctly, and the next poll tries again.

**Errors are read less often than the status**, and a failure pauses them for every unit. An adapter that doesn't answer them mustn't use up the time for a poll.

**Writes that change nothing aren't logged.** It happens for every unit in every poll.

**`CONNECTION_TEST_TIMEOUT` is short.** Polls wait while a form tests its settings, so it has to stay well below `MIN_UPDATE_TIMEOUT`, the lowest limit that a user can set for a poll.

**Only four timings are options.** The polling interval, the time limit for a command to show, the filter reset duration and the time limit of a poll depend on the installation. The others, such as `WRITE_INTERVAL` and the retries, are for how the adapter works, and a wrong value loses commands.

**The time limit for a command isn't read from the old `cache_write` option.** That was how long polls skipped a unit for, with a default of 35 seconds, which saving the form stored. It is too short for the fan, so those entries get the new default.

## Settings

**A network slave ID can be up to 247, but a serial one only up to 15.** The adapter's switches go to 15. A network gateway could translate the address.

**Changing the speed or parity of a serial port changes it for every entry on that port.** They are on the same line. A port can't be open twice with different settings, so all of them are unloaded for the test, and get their old settings back if it fails.

**The entity prefix can't be changed.** Unique ids are made from it. See [Identity](architecture.md#identity).

## Not done

These were considered and left out:

- Forcing every unit off centrally (41001). A switch for it was built, and removed again at the maintainer's request before a release. It only works when there is no other central controller on the bus. Units drop it after losing contact, and sending it again means releasing every unit first.
- Locking the buttons of wall controllers (42801 to 42864). The same limits apply, and the adapter doesn't report the locks, so the state would be a guess.
- Reading several units in one request, to shorten a poll.
- Using `UpdateFailedUnreachable`. It isn't in the oldest Home Assistant that is supported.
