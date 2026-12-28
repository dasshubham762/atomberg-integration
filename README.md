# Atomberg

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![License][license-shield]](LICENSE)

![Project Maintenance][maintenance-shield]

[![Discord][discord-shield]][discord]
[![Community Forum][forum-shield]][forum]

*Integration for **[Atomberg smart fans](https://atomberg.com/atomberg-ceiling-fans/smart-fans)***

## Tested on
- **[Atomberg Renesa+ Ceiling Fan](https://atomberg.com/atomberg-renesa-smart-iot-enabled-ceiling-fans-with-bldc-motor-and-remote)**
- **[Atomberg Aris Ceiling Fan](https://atomberg.com/aris-ceiling-fan)**
- **[Atomberg Erica Ceiling Fan](https://atomberg.com/erica-ceiling-fan)**

## Installation

### Method 1: Using HACS

1. Open your Home Assistant UI.
2. Go to "HACS" (Home Assistant Community Store).
3. Search for "Atomberg" in the search bar.
4. You should see the Atomberg integration listed.
5. Click "Install" and follow any prompts to complete the installation.

### Method 2: Manual Installation

1. Using the tool of choice open the directory (folder) for your HA configuration (where you find `configuration.yaml`).
2. If you do not have a `custom_components` directory (folder) there, you need to create it.
3. In the `custom_components` directory (folder) create a new folder called `atomberg`.
4. Download _all_ the files from the `custom_components/atomberg/` directory (folder) in this repository.
5. Place the files you downloaded in the new directory (folder) you created.
6. Restart Home Assistant.

## Configuration

### Step 1: Generate API Key and Refresh Token
1. Go to [Atomberg Developer Portal](https://developer.atomberg-iot.com/#overview).
2. Follow the instructions to generate your `api_key` and `refresh_token`.

### Step 2: Add Atomberg Integration to Home Assistant
1. Open your Home Assistant UI.
2. Navigate to "Configuration" -> "Integrations".
3. Click the "+" icon to add a new integration.
4. Search for "Atomberg" in the integration search bar and select it.

### Step 3: Enter API Key and Refresh Token
1. Enter your `api_key` and `refresh_token` in the appropriate fields.
2. Submit the form.

## Compatibility and Requirements

- Please note that this integration is designed for the latest series of Atomberg fans and may not work with older models.
- The integration relies on cloud APIs for initialization (cloud control mode).
- This integration uses UDP port `5625` for updating the fan state locally, make sure that port is not in use by any other application and that it is not blocked by any firewall.

## Control Methods

This integration supports three control methods. You choose which one to use during setup.

### Cloud API Control

Uses the Atomberg cloud APIs for fan control. Requires an `api_key` and `refresh_token` from the [Atomberg Developer Portal](https://developer.atomberg-iot.com/#overview). Provides full two-way state feedback (speed, power, light, etc.).

#### Optional local commands with cloud state checks

Use this if Home Assistant can send UDP to your fans but cannot receive their broadcasts, for example across VLANs. The cloud is still required during setup. Commands go only to the fan over UDP. A failed check never resends a command.

1. In **Settings → Devices & services → Atomberg**, open **Configure** on the Cloud API entry.
2. Turn off cloud control and enable **Local commands only with cloud state checks**.
3. Enter a local IPv4 address or DNS name per fan. Names must resolve to one private IPv4 address. Leave an address blank only if Home Assistant can learn it from broadcasts.

By default, power, speed, sleep and timer changes trigger a check. Light changes are optional. Changes within 3 seconds of each other share one read across fans. Adjust the delay and command selection in **Configure**. A matching UDP report skips a speed-only check. The fan's `power_pending` attribute stays true after a power command until a state report confirms the current state.

Two additional checks are off by default (set to zero).

- **Periodic state check** reads all fans at an interval in minutes. Without broadcasts or periodic checks, wall switch and remote changes can go unnoticed until the next read.
- **Check offline fans** pings known offline fans at an interval in seconds. It requires ICMP support on the host and network. A reply prompts a cloud check, with up to three attempts while the fan stays reachable. A ping alone never marks the fan online.

To recheck a fan manually after restoring wall power, run this action from Developer Tools or a dashboard button.

```yaml
action: homeassistant.update_entity
target:
  entity_id: fan.example
```

All extra checks, including failed requests and manual checks, share a rolling limit of 100 reads per entry per 24 hours by default. The count survives restarts. Set the limit to zero to disable extra reads. Setup and authentication are separate. Choose the interval and limit together. For example, polling every 30 minutes uses 48 reads per day before other checks.

### Local UDP Control (no cloud)

Controls fans directly over your LAN. No `api_key` / `refresh_token` needed. Keeps working during Atomberg cloud outages.

Requires fan + Home Assistant on the same LAN/VLAN. Keep inbound UDP `5625` (listener) open in HA, and allow outbound commands to fan port `5600`.

Two related entries:

1. **Local Discovery (UDP)** — background/bootstrap entry. Listens for fan broadcasts and prompts you to add each discovered fan. Not tied to one device.
2. **Local UDP Device** — per-fan entry created after you confirm a discovery. This is what actually controls the fan.

Setup: Add integration → select **Local Discovery (UDP)** → confirm each discovered fan when prompted.

#### Known limitations — read before switching from Cloud

- **Passive state only, no active polling.** There is no known read-only state query — any probe packet acts as a control command.
- **Fans stay `unavailable` after HA restart until each fan sends its own broadcast.** The wait is fan-driven, not HA-driven — no timeout can be promised.
- **Control while `unavailable` works only if the fan IP is already known** (command sent to `:5600`, state resolves on next broadcast). If IP is unknown, the packet is dropped until the first broadcast arrives.
- **State can lag.** Physical remote / Atomberg app changes appear only on the next broadcast.
- **No command is sent at startup.** Home Assistant restores each fan's last known state after a restart instead of querying the fan, so fans are never switched on by a restart. Changes made with the remote or the Atomberg app while Home Assistant was down are not reflected until the fan is next controlled from Home Assistant.

### Infrared (IR) Control

Uses an infrared transmitter to send NEC protocol commands directly to your Atomberg fan. No cloud credentials needed. Requires Home Assistant 2026.4.0 or later.

#### Prerequisites

1. **Home Assistant 2026.4.0+** — The integration depends on HA's built-in `infrared` entity platform.
2. **An IR emitter device** — Any device that exposes an infrared transmitter entity to Home Assistant. Common options:
   - **ESPHome IR proxy** — ESP32/ESP8266 with an IR LED, using the [`ir_rf_proxy`](https://esphome.io/components/ir_rf_proxy/) component.
   - **Seeed XIAO IR Mate** — Dedicated IR blaster device.
   - **Broadlink RM devices** — Via the Broadlink integration's infrared transmitter entities.

#### Setup

1. Ensure your IR emitter device is already set up in Home Assistant and appears as an infrared transmitter entity.
2. Add the Atomberg integration and select **"Infrared (IR)"** as the control method.
3. Select your fan model from the dropdown.
4. Select the infrared transmitter entity to use.
5. Position the IR emitter so it has line-of-sight to your Atomberg fan's IR receiver.

#### Entities

The IR setup creates the following entities:

| Entity | Type | Description |
|--------|------|-------------|
| Fan | `fan` | On/off and speed control (6 speeds including boost) |
| Boost | `button` | Activate boost mode (speed 6) |
| LED | `button` | Toggle the fan's LED indicator |
| Sleep Mode | `button` | Toggle sleep mode |
| Timer | `button` | Toggle timer |
| Timer 1 Hour | `button` | Set timer to 1 hour |
| Timer 2 Hours | `button` | Set timer to 2 hours |
| Timer 3 Hours | `button` | Set timer to 3 hours |
| Timer 6 Hours | `button` | Set timer to 6 hours |

#### Important Limitations

- **One-way communication** — IR is transmit-only. The integration tracks assumed state internally but cannot detect if the fan is controlled by the physical remote. If you use the physical remote, resync the entity in Home Assistant by toggling it.
- **Line of sight required** — The IR emitter must be able to "see" the fan's IR receiver. Obstructions will prevent commands from being received.
- **NEC protocol** — Atomberg fans use NEC protocol with address `0xF300`. The IR codes are based on community-decoded values and are compatible with Gorilla Efficio, Renesa, Aris, Erica, and other Atomberg models.

## Contributions are welcome!

If you want to contribute to this please read the [Contribution guidelines](CONTRIBUTING.md)

## Credits

- Code template was mainly taken from [@Ludeeus](https://github.com/ludeeus)'s [integration_blueprint][integration_blueprint] template
- Atomberg IoT Team

## Legal & Disclaimer

This is an independent, third-party integration and is **not affiliated with, endorsed by Atomberg Technologies Pvt. Ltd.** All product and company names (including *Atomberg*, *Renesa*, *Aris*, *Erica*, and *Gorilla*) are trademarks of their respective owners and are used solely for identification and compatibility purposes.

Use of the Atomberg Cloud API is subject to the terms and conditions of the [Atomberg Developer Portal](https://developer.atomberg-iot.com/). This software is provided **"as is"** under the [MIT License](LICENSE), without warranty of any kind. The maintainers assume no liability for any hardware issues, service interruptions, or voided warranties resulting from its use.


[integration_blueprint]: https://github.com/ludeeus/integration_blueprint
[commits-shield]: https://img.shields.io/github/commit-activity/y/dasshubham762/atomberg-integration.svg?style=for-the-badge
[commits]: https://github.com/dasshubham762/atomberg-integration/commits/main
[discord]: https://discord.gg/Qa5fW2R
[discord-shield]: https://img.shields.io/discord/330944238910963714.svg?style=for-the-badge
[forum-shield]: https://img.shields.io/badge/community-forum-brightgreen.svg?style=for-the-badge
[forum]: https://community.home-assistant.io/
[license-shield]: https://img.shields.io/github/license/dasshubham762/atomberg-integration.svg?style=for-the-badge
[maintenance-shield]: https://img.shields.io/badge/maintainer-%40dasshubham762-blue.svg?style=for-the-badge
[releases-shield]: https://img.shields.io/github/release/dasshubham762/atomberg-integration.svg?style=for-the-badge
[releases]: https://github.com/dasshubham762/atomberg-integration/releases
