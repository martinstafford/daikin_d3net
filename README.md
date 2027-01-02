# daikin_d3net

## Overview
Home Assistant Daikin DIII-Net Modbus Integration.

Home Assistant custom component to integrate with the Daikin DTA116A51 DIII-Net/Modbus Adapter.

Developed against a VRV IV-S system, DTA116A51 and Modbus RTU/TCP gateway. 

It supports **Modbus TCP** and **Modbus RTU over TCP**, through a network gateway, and **serial Modbus RTU**, through a USB to RS-485 converter. Unfortunately, the DCPA01 is not supported and no documentation is available.

Enumerates units attached to DIII-Net bus, provides Climate entities for each.

Entities are named after their device. When you rename a device, such as Daikin 1-00 to Lounge, entities that are added later use the new name too.

Entity names are in your Home Assistant language. The options and states of Mode, State and the fan and ventilation entities are in English.

### Auto mode

In a unit's auto mode the system chooses between heating and cooling to keep to the setpoint. Climate shows this as `heat_cool`, as Home Assistant's `auto` is for modes where you can't set the temperature. It was `auto` in v2.0.1 and earlier, so change any automations that use that with Climate. The Mode and State entities still call it Auto.

### Unit status

As well as its controls and temperature, each unit has:

- **Demand**, on when the unit is calling for heating or cooling.
- **Defrost or Hot Start**, on during either. The adapter doesn't say which.
- **Fan Running**, **Heater** and **Cool/Heat Master**, as diagnostic entities. Only the cool/heat master can change the system between cooling and heating.

### Specialised units

Some units have more than an ordinary indoor unit. These entities are only added for units that report the function:

- **Heating Water Setpoint** and **Cooling Water Setpoint**, for the water leaving a hydrobox, heating or applied unit.
- **Hot Water Setpoint**, **Hot Water Reheat** and **Hot Water Requested**, for stored hot water. The adapter doesn't report the limits of the setpoint, and changes one that the unit doesn't allow to the nearest it does.
- **Low Noise**, to run more quietly.
- **Ventilation Mode** and **Ventilation Rate**, for a VAM ventilation unit. Ventilation units don't have the entities for heating and cooling, such as Climate.

Applied units don't report a room temperature or setpoint, so they don't have those entities. They are recognised by not reporting any limits for the setpoint.

What a unit supports is checked when the integration starts, so reload it after changing a unit for a different one. These follow Daikin's design guide, but haven't been tested with real units. Please report how they work with yours.

### System

A device named after the entity prefix, such as Daikin System, covers the adapter and all its units:

- **Units Calling** and **Demand** are the number of units with demand, and whether there are any. They don't show whether the compressor is running, which the adapter doesn't report.
- **Problem** is on when any unit has a problem or the adapter has lost contact with it. Its attributes list the units.
- **Filter Warning** is on when any unit's filter needs cleaning.
- **Adapter Ready** is off while the adapter is starting up.
- **Other Controller Present** is on when there is another central controller on the DIII-Net bus.

Opening **Demand**, **Problem** or **Filter Warning** shows the units behind it.

If several outdoor units share an adapter they share this device, as the adapter doesn't say which units belong to which.

### Errors

Each unit has diagnostic entities for its error information:

- **Problem** is on when the unit reports an error, alarm or warning. Its attributes say which. Only an error stops the unit.
- **Error Code** is the Daikin error code, such as `U4`, or `None`.
- **Error Description** is the meaning of the error code, in your Home Assistant language. A code without a known meaning is shown as it is.
- **Communication** is off when the adapter has lost contact with the unit, which it can take up to 10 minutes to notice. The unit's other entities are unavailable until it is back.
- **Forced Off** is on when the unit is forced off, by a contact or a central controller, and can't be turned on.

In templates, such as for a notification, use `state_translated` to get the meaning instead of the code: `{{ state_translated('sensor.daikin_1_00_error_description') }}`.

The meanings are a guide. They can differ between models, so check your unit's service manual before acting on one. They come from Daikin's [malfunction code chart](https://my.daikin.eu/content/dam/DASW/supportavdelningen/Felkoder_SM-TS3errorcode_chart.pdf) (SM-TS3) and the VRV IV-S installation manual (4P482275-1C), without the codes for gas engines and chillers. Codes that those leave out, such as the ones for air handling units, come from the [Intesis gateway manual](https://www.hms-networks.com/docs/default-source/products/intesis/manuals-and-guides---manuals/user-manual-inbacdai001i000.pdf) for Daikin units. To correct or add one, edit every file in `translations`.

## Installation
Requires Home Assistant 2026.11.0 or later.

Install with [HACS](https://hacs.xyz), currently as a custom repository by manually adding this repository or with the link below

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=martinstafford&repository=daikin_d3net&category=integration)

OR

Download the [latest release](https://github.com/martinstafford/daikin_d3net/releases) and place the content in the Home Assistant `config/custom_components/daikin_d3net` folder.

After rebooting Home Assistant, this integration can be configured through the integration setup UI. The connection is tested before it is saved, so the gateway or adapter needs to be online.

First choose how the adapter is connected:

- **Network gateway**, for a Modbus TCP or Modbus RTU over TCP gateway.
- **Serial port**, for a USB to RS-485 converter on the computer that runs Home Assistant. The speed, parity and stop bits have to match the switches on the adapter, which are 9600 bps, even parity and 1 stop bit when they are all off. This hasn't been tested with a real converter yet, so please report how it works with yours.

See [hardware.md](hardware.md) for examples.

Several adapters can share a Modbus gateway or a serial port, each with its own slave ID. Add the integration once for each, with the same connection settings but a different prefix. They take turns on one connection, along with any other Home Assistant integration that uses it through Home Assistant's Modbus integration.

The connection stays open between polls. If something outside Home Assistant also uses the gateway, make sure that the gateway supports several connections.

If the adapter is still starting up, the integration waits and tries again until it is ready.

A unit that you add later is found by itself. After removing one, reload the integration and delete its device from the device's page.

To change the gateway address, port, slave ID or protocol later, open the integration in Settings > Devices & services and choose Reconfigure from the entry's menu. You can also change between a gateway and a serial port, and keep your entities. If several adapters share a serial port, changing its speed, parity or stop bits for one changes them for all. The new settings are tested in the same way. The entity prefix can't be changed.

How often the units are polled, every 10 seconds by default, can be changed with Configure on the same page.

When reporting a problem, please attach the file from Download diagnostics in the entry's menu. It contains the settings and the registers of each unit, with the gateway address removed.

## Communication Specification

Communication details are based on the [Daikin Design Guide Modbus Interface DIII](https://www.daikin-ce.com/content/dam/document-library/Installer-reference-guide/ac/vrv/ekmbdxb/EKMBDXB_Design%20guide_4PEN642495-1A_English.pdf).

## References

Adapter:

- D3NET-Modbus Communication Adaptor Functional Specifications for the DTA116A51 (Daikin document CB13A033). Comments in the code that give a CB13A033 page or section refer to this. Daikin doesn't appear to publish it online.
- [Modbus Interface DIII installation manual](https://www.daikin.co.uk/content/dam/document-library/installation-manuals/opt-and-acc/controls/ekmbdxb/EKMBDXB_4PEN635058-1_Installation%20manual_English.pdf) for the EKMBDXB (4PEN635058-1).
- [Building Automation Application Guide](https://daikincomfort.com/docs/default-source/interface-for-use-bacnet-/ag-2020-building-automation-ap.pdf), which describes the DTA116A51 and what it can monitor and control.

Error codes:

- [Simple Self-Diagnosis by Malfunction Code](https://www.daikin.com/-/media/Project/Daikin/daikin_com/products/ac/services/error_codes/pdf/sm-ts3_p1-6_errorcode-pdf.pdf) (SM-TS3), with likely causes for many of the codes.
- [VRV IV+ Heat Pump service manual](https://www.daikin.co.uk/content/dam/DameaWebsite/ProductGroups/VRV/VRV-IV-Heat-pump/VRV%20IV%2B%20Service%20Manual.pdf) (a 90 MB download), with troubleshooting for each code. Other models have their own.

## Development

The code is in two layers:

- `custom_components/daikin_d3net/d3net` talks to the Daikin adapter: registers, encoding, timing and retries. It doesn't depend on Home Assistant, so other Python programs can use it. Please keep Home Assistant imports out of it.
- `custom_components/daikin_d3net` is the Home Assistant integration built on it: setup, configuration and entities.

To run the tests:

```
pip install -r requirements_test.txt
pytest
```

### Releasing

Publish a GitHub release with a new tag like `v1.11.0`. The release workflow sets the version in `manifest.json` from the tag and attaches the zip that HACS installs. There's no need to change the version by hand.

## Screens

![Integration](/images/integration.png)

![Device List](/images/devices.png)

![Device Details](/images/device.png)

## Hardware

[Example DIY hardware implementation](hardware.md)
