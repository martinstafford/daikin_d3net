# Architecture

## Layers

```
platforms (climate.py, sensor.py, ...)   what Home Assistant shows
  entity.py                              base classes: names, ids, icons, errors
    coordinator.py                       polling, devices
      d3net/gateway.py                   units, commands, retries
        d3net/encoding.py                registers to properties and back
          modbus_connection              provided by Home Assistant
```

Everything in `d3net/` works without Home Assistant. It gets a `ModbusUnit` from the `modbus_connection` library, and never opens a connection itself. So other Python programs can use it too.

| File in `custom_components/daikin_d3net/` | Holds |
|---|---|
| `__init__.py` | Setup, unload, `modbus_params` (settings to connection), device removal |
| `config_flow.py` | Setup, Reconfigure and options forms, and the connection test |
| `coordinator.py` | `D3netCoordinator`, the poll, device info, reload when a unit appears |
| `entity.py` | `D3netEntity` for a unit, `D3netSystemEntity` for the adapter |
| `const.py` | Mapping between Daikin and Home Assistant values, `ENTITY_ICONS`, settings and their limits |
| `diagnostics.py` | Registers for bug reports, with the address removed |
| `d3net/const.py` | Enums of register values |
| `d3net/encoding.py` | One class for each block of registers |
| `d3net/gateway.py` | `D3netGateway`, `D3netUnit`, `D3netUnitExtras`, and the timing of requests |

## The connection

Home Assistant's `modbus` integration owns it. `async_get_unit` returns the adapter on a connection that is shared with every entry, and every other integration, that uses the same endpoint. It closes when the last one unloads. Two users of an endpoint must have the same settings, or Home Assistant raises `HomeAssistantError`.

RTU over TCP is a serial connection with a `socket://` device. Its parameters have to match the ones Home Assistant itself uses for such a link, so that they can share it.

## Setup

1. Read the system status. If the adapter isn't initialised, raise `AdapterStartingError`, and Home Assistant tries again later.
2. For each connected unit read its capabilities and status. Units with a communication error are skipped, as their registers can't be trusted.
3. Read the extra registers, only for units that could be specialised. A failure here leaves functions out, but doesn't stop setup.
4. Make the first poll, then add the system device and the entities.

## A poll

`D3netGateway.async_update` reads the system status, then each unit in contact: status, extras if it has any, and errors when they are due.

After reading a unit's status it is **copied to the holding registers** if they differ (`_async_sync`), except during a filter reset. This is what makes the next command work; see [adapter.md](adapter.md#commands-only-act-on-a-change).

When a connected unit isn't known yet, the coordinator schedules a reload, which discovers it. A unit that was removed stays until the user reloads.

## A command

`unit.async_set(power=True, operating_mode=...)`:

1. Takes the unit's lock, so that a poll can't replace the result with an older state.
2. Makes sure the holding registers match the status, which also ends a filter reset.
3. Copies the status, applies the changes, and writes the holding registers if they changed.
4. Shows the new state at once, and every entity is updated.

The unit still reports its old state for a while. So polls keep each property that was changed as it was commanded, until the unit reports it, or for `gateway.report_timeout` seconds (an option, `REPORT_TIMEOUT` by default). Everything else the unit reports is used straight away. See [Waiting for a command to be reported](adapter.md#waiting-for-a-command-to-be-reported). If a write fails the status stays as it was, and the holding registers are read again next time.

Change several properties in one `async_set` call, and not in several, so that it is one write.

There are two locks. The unit's keeps polls and commands apart. The gateway's is held for a request and its repeats. Always take the unit's first.

## Properties of a unit

`unit.properties` lists what can be set, and is decided when the unit is discovered. `unit.extras` has the same for the extra registers. Entities don't need to know which block a property is in:

- `unit.supports(name)` is whether it can be set.
- `unit.value(name)` is its current value.
- `unit.async_set(name=value)` changes it.

One call can't mix extras with ordinary properties, as they are written separately.

## Entities

Switches, numbers, selects and most binary sensors are a list of descriptions and one class. A description's `key` is the property of the unit. Its `name` is in English and is part of the unique id.

The system device's Demand, Problem and Filter Warning are groups (`D3netBinarySensorSystemGroup`). Opening one shows the sensors of the units behind it. They only count units in contact (`self._units`), apart from Problem, which also reports lost units.

## Identity

| What | Made from |
|---|---|
| Unit's device | `<prefix> <unit id>`, such as `Daikin 1-00` |
| Unit's entity, unique id | `<prefix> <unit id> <English name>`. Climate and Fan have no name, and a unit only has one of them. |
| Translation key and icon key | The English name as a slug (`defrost_or_hot_start`) |
| System's device | The entry id |
| System's entity, unique id | `<entry id>_<key>` |

This is why the prefix can't be changed and must be unique, and why changing an English name in the code breaks existing entities. To change what users see, edit `translations/` and leave the code.

Entries have no unique id of their own, as several adapters can have the same host. Older entries have their host as one, which Reconfigure removes.
