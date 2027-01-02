# Maintainer documentation

For AI agents and people who change this integration. It covers what you can't easily see from the code: how the adapter behaves, why things are the way they are, and how to make common changes. For using the integration see the [main README](../README.md).

| Read | When |
|---|---|
| [architecture.md](architecture.md) | Before any code change. Layers, files, and how a poll and a command work. |
| [adapter.md](adapter.md) | Before changing anything that reads or writes registers. |
| [decisions.md](decisions.md) | Before "fixing" something that looks wrong or unusual. |
| [development.md](development.md) | To set up, test, add entities, and release. |
| [hardware.md](hardware.md) | For wiring, switches and gateways. This one is for users. |

## The project in brief

A Home Assistant custom integration, installed through HACS, for Daikin's DTA116A51 adapter. The adapter connects air conditioning units on a DIII-Net bus to Modbus. One config entry is one adapter, with up to 64 units.

## Rules that are easy to break

1. **Nothing in `d3net/` may import Home Assistant** or the rest of the integration. `tests/test_standalone.py` checks this.
2. **Don't change a unique id, an entity's English name or a device identifier.** They depend on each other, and users would lose history and automations. See [Identity](architecture.md#identity).
3. **Don't write registers directly.** Use `async_set` on a unit, which keeps the holding registers in step with the status. The adapter ignores commands otherwise.
4. **Never guess a value for a register value you don't recognise.** Decode it as `None`. Status is copied back to the unit, so a guess becomes a command.
5. **Put every text in all six files in `translations/`.** There is no `strings.json`.
6. **Most functions for specialised units, and serial connections, haven't been tested on real hardware, and the filter reset has only worked on one unit there.** See [Not confirmed on real hardware](adapter.md#not-confirmed-on-real-hardware). Say so in release notes and the README, and don't claim otherwise because tests pass.

## Keeping this up to date

`AGENTS.md` in the top folder points AI agents to this page, and Claude Code loads it into every session, so keep it short. Change these files in the same pull request as the code they describe. They name constants rather than repeat their values, so look those up in the code. If a file here disagrees with the code, check which one is right before relying on either.
