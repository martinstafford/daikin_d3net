# Development

## Set up

The oldest supported Home Assistant is in `hacs.json`, and needs Python 3.14. From the top folder:

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt homeassistant==2026.11.0 pytest-xdist ruff
.venv/bin/python -c 'import json, pathlib, homeassistant.components as c; print(*json.loads((pathlib.Path(c.__path__[0]) / "modbus/manifest.json").read_text())["requirements"], sep="\n")' > /tmp/modbus.txt
.venv/bin/pip install -r /tmp/modbus.txt
```

The last two lines install what Home Assistant's own `modbus` integration needs. Without them the tests fail on import. `pytest-xdist` and `ruff` are only for convenience.

## Test

```bash
.venv/bin/python -m pytest -q -n 4
```

It takes about 10 seconds. GitHub runs it on the oldest supported and the latest Home Assistant, and on Python 3.13 without Home Assistant, where the files that need it are skipped. Before changing something that depends on Home Assistant, test with both versions.

There is no lint configuration in the repository. The code follows `ruff format`, and this finds real mistakes:

```bash
.venv/bin/ruff format custom_components tests
.venv/bin/ruff check --select F,E7,E9 custom_components tests
```

Validate on GitHub checks the manifest. Its keys have to be in order: `domain`, `name`, then alphabetical.

### What to use

| In `tests/` | For |
|---|---|
| `fake_client` | An adapter with registers you set (`set_input`, `set_holding`), which records `writes`. Can fail or answer wrongly. |
| `add_unit(client, index, ...)`, `CAPABILITY`, `ON` | Registers of an ordinary unit that is cooling |
| `with_entry(test)` | Runs `async def test(hass, entry)` in Home Assistant, with unit 1-00 set up and polled |
| `in_hass(test)` | Runs `async def test(hass)`, to set up entries yourself |
| `clients` | Makes Home Assistant connect to `fake_client`, and lists the connections |
| `shared_gateway` | Finds requests that overlap between connections, and can hold one back |
| `ha_helpers.py` | `add_entry`, `open_form`, `submit`, `poll`, `states` (by unique id) |
| `modbus_server.py` | A real server and virtual serial port on this computer |

Tests are ordinary functions that call `asyncio.run`, or use a fixture that does. There is no pytest plugin for asyncio or Home Assistant.

### On a real adapter

Stop every other Home Assistant that uses the same gateway first, or disable the integration there. [Some gateways mix up the responses](adapter.md#seen-on-real-hardware-and-not-in-the-documents), which can send one unit's settings to another. Errors about unknown or unexpected responses are the sign of it.

[Not confirmed on real hardware](adapter.md#not-confirmed-on-real-hardware) lists what is worth checking while you have one.

### Traps

- **Home Assistant's deprecation warnings only show in newer versions.** Test with the latest version too. For example, `DeviceInfo` is a dataclass since 2026.11, and reading it as a dict (`info["name"]` or `**info`) stops working in 2027.12.
- **`d3net` is imported twice.** Tests without Home Assistant import `d3net.gateway`. The integration imports `custom_components.daikin_d3net.d3net.gateway`. They are separate modules, so a monkeypatch of one doesn't affect the other, and their classes aren't equal.
- **Files that need Home Assistant** start with `pytest.importorskip("homeassistant")`, before importing it or `ha_helpers`.
- **`WRITE_INTERVAL` is 0 in tests**, apart from the ones about it, which set their own.
- **Polls keep a command until the unit reports it**, or for `REPORT_TIMEOUT` seconds. After one, set the unit's registers in `fake_client` to the result, or a poll keeps showing what was commanded.
- **Linux refuses parity on a virtual serial port** the second time it is opened. macOS doesn't.
- **Check that a new test can fail.** Undo the fix, and see it fail.

## Common changes

### Raise the oldest supported Home Assistant

It is 2026.11.0 because Climate needs `ClimateServiceArgument` and the `native_` temperature properties, which are new in that version. Users of older versions stop getting updates, so raise it only for something that needs it. Change it in `hacs.json`, the README, `tests.yml` and the setup above, and put it first in the release notes.

### Add an entity to units

1. If the register isn't decoded yet, add a property to its class in `encoding.py`, with the document and page. Add a setter on the class that the status and holding registers share if it can be changed.
2. If it can be changed, add its name to `properties`, in `D3netUnit.__init__` or `UnitExtraCapability.settable`, only for units that have it.
3. Add a description to the list in the platform.
4. Add the icon to `ENTITY_ICONS`, and the name to all six translations, under the slug of its English name.
5. Add it to the README and to `test_extra_entities.py` or `test_entities.py`.

### Add an entity to the system

Use `D3netSystemDescription` if it is in the system status. Use a subclass of `D3netBinarySensorSystemGroup` if it sums up the units. If it has the same key as the unit's entity, it shares its translation and icon. Update `test_all_well` in `test_system_device.py`.

### Add a connection setting

Change the schema in `config_flow.py`, `modbus_params` in `__init__.py`, and the texts in all six translations for both setup and Reconfigure. Existing entries don't have the setting, so read it with a default.

### Add an option

Add it to `OPTIONS_SCHEMA` in `config_flow.py`, with its limits in `const.py`, and to the texts in all six translations. Entries don't have it until the form is saved, so read it with a default. Pass it to `D3netGateway` if `d3net/` needs it, as nothing there can read the entry. Saving the form reloads the entry.

### Add or correct an error code

Edit every file in `translations/`. The meanings come from Daikin's [malfunction code chart](https://my.daikin.eu/content/dam/DASW/supportavdelningen/Felkoder_SM-TS3errorcode_chart.pdf) (SM-TS3) and the VRV IV-S installation manual (4P482275-1C), without the codes for gas engines and chillers. Codes that those leave out, such as the ones for air handling units, come from the [Intesis gateway manual](https://www.hms-networks.com/docs/default-source/products/intesis/manuals-and-guides---manuals/user-manual-inbacdai001i000.pdf) for Daikin units.

The Intesis manual is for Daikin's domestic range, so its codes are less certain. Where two sources disagree, such as for `HH`, the text gives both meanings.

`test_error_descriptions.py` checks that the files have the same codes. Most translations haven't been checked by a native speaker.

### Find a bug from a user's report

Ask for the diagnostics download, which has every register. Turn a line of it into registers with `regs()` from `conftest.py`, and put them in `fake_client` for a test. For a problem over time, ask for a debug log, which has every read and write:

```yaml
logger:
  logs:
    custom_components.daikin_d3net: debug
```

## Release

1. Merge to `main` once Tests and Validate pass.
2. Create a GitHub release with a new tag like `v2.1.2` on `main`. Put breaking changes first in the notes, and say what hasn't been tested on real hardware.
3. The Release workflow sets the version in the zip's `manifest.json` from the tag, and attaches `daikin_d3net.zip`, which HACS installs. Check that it is there. Without it nobody can install the release.

The version in the repository's own `manifest.json` doesn't have to be changed by hand. Doing so keeps it in step with the release.

Users get a release as soon as it is published, so create one only when the maintainer asks.
