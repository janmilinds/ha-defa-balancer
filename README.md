<!-- ha-marketplace:exclude-start -->

# DEFA Balancer Home Assistant

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![License][license-shield]](LICENSE)

![Project Maintenance][maintenance-shield]

Monitor real-time phase currents and estimated power from your [DEFA Balancer](https://www.defa.com/) load management unit directly in Home Assistant.

<!-- ha-marketplace:exclude-end -->

The DEFA Balancer is a load management module designed for EV charging installations. It continuously broadcasts electrical measurements over the local network and reports them over Bluetooth, and this integration picks them up automatically — no cloud, no account, no polling.

> [!IMPORTANT]
> **With a charging station on firmware 4.14.x or newer, connect over Bluetooth.**
>
> From that firmware version, the charging station asks the Balancer to send measurements to the charging station alone, and the Balancer stops broadcasting them on the network. Readings over the network stop for as long as the charging station is online.
>
> The Balancer serves one network receiver at a time, and that receiver has to be the charging station — it is what keeps your main fuse from being overloaded while a car charges. This integration will not take that away.
>
> The Balancer also reports the same currents over Bluetooth, on a separate connection that keeps working while the charging station uses the network one. Choose **Connect over Bluetooth** when the network scan finds nothing, or move a Balancer you already set up with **Reconfigure**. See [Bluetooth connection](docs/user/CONFIGURATION.md#bluetooth-connection).

## Features

- **Automatic discovery** — finds the Balancer on your network or over Bluetooth, no IP or credentials needed
- **Real-time data** — values updated every 10 seconds from the Balancer's live measurements
- **Per-phase monitoring** — current readings and estimated power for L1, L2, and L3
- **Local only** — all communication stays on your local network or Bluetooth

## Sensors

| Sensor      | Unit | Description                                |
| ----------- | ---- | ------------------------------------------ |
| L1 current  | A    | Phase 1 current                            |
| L2 current  | A    | Phase 2 current                            |
| L3 current  | A    | Phase 3 current                            |
| L1 power    | W    | Phase 1 power, estimated                   |
| L2 power    | W    | Phase 2 power, estimated                   |
| L3 power    | W    | Phase 3 power, estimated                   |
| Total power | W    | Combined estimated power across all phases |

A diagnostic **Connection** sensor shows how the Balancer is connected: over the local network, through a relay, or over Bluetooth.

The Balancer measures current only. The power sensors are calculated as current × phase voltage, which gives apparent power rather than the active power your electricity meter measures — close for heaters and EV charging, up to about 40 % too high for heat pumps and electronics. They are good for following load and fuse headroom, not as an energy meter. Details: [power calculation](docs/user/CONFIGURATION.md#power-calculation).

## Requirements

- Home Assistant 2026.11.0 or newer
- One of these:
  - **Over the network:** DEFA Balancer connected to the same network/subnet/VLAN as Home Assistant, or its multicast traffic forwarded to Home Assistant's VLAN ([details](docs/user/CONFIGURATION.md#home-assistant-on-a-different-vlan)), and multicast UDP traffic to `234.222.250.1:57082` allowed on your network
  - **Over Bluetooth:** a Bluetooth adapter or Bluetooth proxy within range of the Balancer that can connect to devices, set up in Home Assistant's Bluetooth integration ([details](docs/user/CONFIGURATION.md#bluetooth-connection))

<!-- ha-marketplace:exclude-start -->

## Installation

### Marketplace (recommended)

In the Marketplace, search for "DEFA Balancer" and select **Download**.

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=janmilinds&repository=ha-defa-balancer&category=integration)

An installation made through HACS earlier carries over to the Marketplace on its own.

### Manual

1. Download `defa_balancer.zip` from the latest [release](https://github.com/janmilinds/ha-defa-balancer/releases)
2. Extract it into a `custom_components/defa_balancer` folder in your Home Assistant configuration directory
3. Restart Home Assistant

<!-- ha-marketplace:exclude-end -->

## Setup

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=defa_balancer)

Or go to **Settings** → **Devices & Services** → **Add Integration** → search for **DEFA Balancer**.

The integration scans the network for up to 10 seconds. If your Balancer is on and reachable, it will appear automatically — just confirm the device and you're done. If nothing is found, you can search the network again, set up a Balancer on another network through a relay, or connect over Bluetooth.

For more details on setup, configuration, and troubleshooting, see the [getting started guide](docs/user/GETTING_STARTED.md) and [configuration documentation](docs/user/CONFIGURATION.md).

## Troubleshooting

If no device is found during setup, check the following:

- Balancer is powered on and connected to the network
- No charging station with firmware 4.14.x or newer is connected to the Balancer — see the note at the top of this page. If one is, choose **Connect over Bluetooth** instead
- Home Assistant is on the same subnet/VLAN as the Balancer, or the Balancer's multicast traffic is forwarded to it
- Your router or switch allows multicast traffic (check your router configuration)

For more detailed troubleshooting steps, see the [configuration documentation](docs/user/CONFIGURATION.md).

<!-- ha-marketplace:exclude-start -->

## Contributing

Contributions welcome — open an issue or pull request.

### Development Setup

[![Open in GitHub Codespaces](https://github.com/codespaces/badge.svg)](https://codespaces.new/janmilinds/ha-defa-balancer?quickstart=1)

Or locally with Docker and VS Code Dev Containers. See [`docs/development/`](docs/development/) for details.

<!-- ha-marketplace:exclude-end -->

## License

MIT — see [LICENSE](LICENSE).

---

[commits-shield]: https://img.shields.io/github/commit-activity/y/janmilinds/ha-defa-balancer.svg?style=for-the-badge
[commits]: https://github.com/janmilinds/ha-defa-balancer/commits/main
[license-shield]: https://img.shields.io/github/license/janmilinds/ha-defa-balancer.svg?style=for-the-badge
[maintenance-shield]: https://img.shields.io/badge/maintainer-%40janmilinds-blue.svg?style=for-the-badge
[releases-shield]: https://img.shields.io/github/release/janmilinds/ha-defa-balancer.svg?style=for-the-badge
[releases]: https://github.com/janmilinds/ha-defa-balancer/releases
