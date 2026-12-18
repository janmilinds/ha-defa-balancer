# Architecture Overview

This document describes the technical architecture of the DEFA Balancer custom component for Home Assistant.

## Directory Structure

```text
custom_components/defa_balancer/
├── __init__.py              # Integration setup and unload
├── config_flow.py           # Config flow entry point
├── const.py                 # Constants and configuration keys
├── data.py                  # Data classes and type definitions
├── diagnostics.py           # Diagnostic data for troubleshooting
├── manifest.json            # Integration metadata
├── repairs.py               # Repair flows for fixing issues
├── api/                     # UDP packet parser and Bluetooth client
│   ├── __init__.py
│   ├── bluetooth.py         # DEFABalancerBluetoothClient and its parsers
│   ├── client.py            # parse_packet() function
│   └── exceptions.py        # API client exceptions
├── coordinator/             # Data update coordinator
│   ├── __init__.py          # Exports coordinator class
│   ├── base.py              # Main coordinator class
│   ├── bluetooth_listener.py # Bluetooth connection held in the background
│   ├── listeners.py         # Listener interface, UDP subscription, mock
│   └── shared_listener.py   # Shared UDP sockets and packet routing
├── entity/                  # Base entity class
│   ├── __init__.py
│   └── base.py              # DEFABalancerEntity
├── entity_utils/            # Entity helpers
│   ├── __init__.py
│   ├── device_info.py       # Device info mapping
│   └── state_helpers.py     # State formatting
├── config_flow_handler/     # Config flow
│   ├── __init__.py
│   ├── bluetooth_flow.py    # Bluetooth setup and reconfigure steps (mixin)
│   ├── config_flow.py       # Discovery and setup + inline config form schemas
│   ├── schemas/             # Reserved for future form schemas (currently unused)
│   │   ├── __init__.py
│   │   └── config.py        # Placeholder for extracted config form schema
│   └── validators/
│       ├── __init__.py
│       └── bluetooth.py     # Bluetooth scan, serial check and measurement probe
├── sensor/                  # Sensor entities
│   ├── __init__.py          # Platform setup
│   └── measurement.py       # Individual sensors (L1/L2/L3 current/power, total)
├── translations/            # Localization files (da, de, en, fi, nb, sv)
├── utils/                   # Integration-wide utilities
└── brand/                   # Brand assets (logos, etc.)
```

## Core Components

### Data Update Coordinator

**Directory:** `coordinator/`

The coordinator package manages data aggregation from UDP multicast packets or Bluetooth notifications and
distributes updates to all entities:

**Package structure:**

- `base.py` - Main coordinator class (`DEFABalancerDataUpdateCoordinator`)
- `listeners.py` - The `BalancerListener` interface, `UDPBalancerListener` (one subscription with its own ring buffer) and `MockBalancerListener`
- `shared_listener.py` - `SharedBalancerListener`: the UDP sockets, shared by every subscription, and the routing of each packet to them
- `bluetooth_listener.py` - `BluetoothBalancerListener`: one entry's Bluetooth connection, held by a background task that reconnects with a growing delay and turns each notification into a `BalancerPacket`

**Core functionality:**

- Updates every 10 seconds from device broadcasts
- Aggregates an average over the buffered packets from the last 15 seconds (up to 25) for current values (L1, L2, L3)
- Calculates phase power as current × the configured phase voltage (default 230 V)
- Error handling (stale timeout after 15 seconds)
- Shared data access for all entities
- Automatic retry on failures

**Key classes:**

- `DEFABalancerDataUpdateCoordinator` (exported from `coordinator/__init__.py`)
- `UDPBalancerListener` (a subscription to the shared socket: one entry, or one config flow scan)
- `SharedBalancerListener` (one per Home Assistant instance, in `hass.data`)
- `BluetoothBalancerListener` (one per entry whose data holds a Bluetooth address; shares the ring buffer of `BufferedBalancerListener` with `UDPBalancerListener`)
- `MockBalancerListener` (for testing)

**Design rationale:**

The coordinator aggregates packet data to smooth out individual transmission noise:

- **Ring buffer averaging**: Averages the buffered packets from the last 15 seconds (up to 25) to reduce jitter in reported currents, so packets from before an outage never mix into the first reading after it
- **Power calculation**: Current × configured phase voltage — apparent power, kept in W on purpose ([decision](decisions/20261126-power-sensors-stay-estimates.md))
- **Stale timeout**: Marks unavailable after 15 seconds without data
- **Packet buffering**: Maintains ring buffer of 25 latest packets
- **Shared sockets**: One socket per listening address — the multicast group, or the local address towards a relay — opened with its first subscription and closed with its last. The kernel delivers a unicast datagram to only one of several sockets bound to the same address and port, so per-entry sockets let a second relay entry, or a setup scan, take the first entry's packets. Each datagram goes to every subscription whose relay source and serial match

### API Client (Packet Parser)

**Directory:** `api/`

Handles parsing of incoming UDP multicast packets:

- `parse_packet()`: Validates and parses 54-byte DEFA protocol packets
- Extracts: serial number (L4-prefixed), L1/L2/L3 currents (A), firmware version
- Returns `BalancerPacket` dataclass or `None` on parse error
- Rejects packets not exactly 54 bytes

**Key functions:** `parse_packet()`

`bluetooth.py` holds `DEFABalancerBluetoothClient`: one connection, the unlock write, the measurement subscription and the reads of the serial number and firmware characteristics, with the parsers for their values. The GATT layout and the BlueZ quirks it works around are in `.agents/instructions/defa_balancer.protocol.instructions.md`.

**Protocol format:** 54-byte little-endian binary with fixed field layout

It imports nothing from `homeassistant` or the rest of the integration, so it can become a library unchanged
([Moving code into a library](#moving-code-into-a-library)).

### Config Flow

**Directory:** `config_flow_handler/`

Implements the discovery and configuration UI for the integration:

**Structure:**

- `config_flow.py`: Main flow (discovery, selection, connection error handling)
- `bluetooth_flow.py`: `DEFABalancerBluetoothFlowMixin`, the Bluetooth steps of setup and reconfigure, each running as one background task behind a progress screen
- `validators/bluetooth.py`: finds Balancers over Bluetooth, tells them apart by serial, and checks that measurements arrive; nothing is written to a Balancer before its serial matches
- `schemas/`: Voluptuous schemas for forms

**Supported flows:**

- **User (discovery):** Network scan → device selection → entry creation
- **Connection error:** Handles multicast socket failures during discovery
- **Retry:** Menu-based retry after empty scan
- **Bluetooth:** Bluetooth scan → device selection → serial check and first measurements → entry creation, offered from the retry menu
- **Reconfigure:** Moves an entry between the local network, a relay and Bluetooth, and checks that the same device answers

**Key class:** `DEFABalancerConfigFlowHandler`

**Flow design:**

- Scans network for up to 15 seconds (5s initial + 10s retry if nothing found)
- No credentials or IP entry needed (all via multicast discovery)
- Handles multiple devices on same network

### Base Entity

**Package:** `entity/`

Provides common functionality for all entities in the integration:

- Device information
- Unique ID generation
- Coordinator integration
- Availability tracking

**Key class:** `DEFABalancerEntity` (in `entity/base.py`)

## Platform Organization

Each platform (sensor, binary_sensor, switch, etc.) follows this pattern:

```text
<platform>/
├── __init__.py              # Platform setup: async_setup_entry()
└── <entity_name>.py         # Individual entity implementation
```

Platform entities inherit from both:

1. Home Assistant platform base (e.g., `SensorEntity`)
2. `DEFABalancerEntity` for common functionality

## Data Flow

```text
┌─────────────────┐
│  Config Entry   │ ← Created by config flow
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│ Listener        │ ← Shared UDP socket routing by relay source and serial, or one Bluetooth connection
└────────┬────────┘
         │
         ▼
┌─────────────────┐
│  Coordinator    │ ← Aggregates packets every 10 seconds
└────────┬────────┘
         │
         ▼
    ┌────┴────┐
    │  Data   │ ← Stored in coordinator.data
    └────┬────┘
         │
    ┌────┴────────────────┐
    │         ...         │
    ▼                     ▼
┌─────────┐         ┌─────────┐
│ Sensor  │         │ Sensor  │ ← 7 sensor entities
└─────────┘         └─────────┘
```

## AI Agent Instructions

The agent instructions come from the integration blueprint and are kept current by the weekly template sync:
[`AGENTS.md`](../../AGENTS.md) is the always-loaded entry point, `.agents/instructions/` holds the per-file rules and
`.agents/skills/` the task procedures. [`AI_AGENTS.md`](AI_AGENTS.md) describes the setup.

## Key Design Decisions

Architectural decisions are recorded one per file in [`decisions/`](decisions/README.md).

## Extension Points

To add new functionality:

### Adding a New Platform

1. Create directory: `custom_components/defa_balancer/<platform>/`
2. Implement `__init__.py` with `async_setup_entry()`
3. Create entity classes inheriting from platform base + `DEFABalancerEntity`
4. Add platform to `PLATFORMS` in `__init__.py`

### Adding a New Service Action

1. Create service action handler in `service_actions/<service_name>.py`
2. Define service action in `services.yaml` (legacy filename) with schema
3. Register service action in `__init__.py:async_setup()` (NOT `async_setup_entry`)

### Moving code into a library

Nothing here has to be a separate package from the start. When it should be — Home Assistant Core accepts only
integrations whose device and service communication is a PyPI library — `api/` moves out as it is, because it imports
nothing from Home Assistant. The integration then lists the library in `manifest.json` → `requirements` and imports it
in place of the package.

### Modifying Data Structure

1. Update coordinator data type in `coordinator.py`
2. Adjust API client response parsing in `api/client.py`
3. Update entity property implementations to match new structure

## Testing Strategy

- **Unit tests:** Test individual functions and classes in isolation
- **Integration tests:** Test coordinator with mocked API
- **Fixtures:** Shared test fixtures in `tests/conftest.py`

Tests mirror the source structure under `tests/`.

## Dependencies

Core dependencies (see `manifest.json`):

- `aiohttp` - Async HTTP client
- Home Assistant 2025.7.0+ - Platform requirements

Development dependencies (see `requirements_dev.txt`, `requirements_test.txt`).
