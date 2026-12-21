# Changelog

All notable changes to this project will be documented in this file.

## [2.0.0](https://github.com/janmilinds/ha-defa-balancer/compare/v1.2.0...v2.0.0) (2026-12-21)


### ⚠ BREAKING CHANGES

* **sensor:** The Packet count sensor is gone. It was off by default, so this concerns you only if you turned it on: remove it from your dashboards and automations. To notice that readings have stopped, use an automation that triggers when a current sensor becomes unavailable.
* **entity:** After this update you cannot go back to version 1.x without restoring a backup made before it. The update itself is automatic: entities keep their entity IDs, history and settings, and there is nothing to set up again.

### 🎉 What's new

* **config-flow:** connect to the Balancer over Bluetooth ([#96](https://github.com/janmilinds/ha-defa-balancer/issues/96)) ([58c07c3](https://github.com/janmilinds/ha-defa-balancer/commit/58c07c3a9ad1546c12a380d1f44e4ea7573485b9))
* **entity:** derive unique IDs from the Balancer's serial number ([#101](https://github.com/janmilinds/ha-defa-balancer/issues/101)) ([47420e3](https://github.com/janmilinds/ha-defa-balancer/commit/47420e35bff38f54024c989926df0c435fdb0cfe))
* **sensor:** remove the packet count sensor ([#103](https://github.com/janmilinds/ha-defa-balancer/issues/103)) ([dab214e](https://github.com/janmilinds/ha-defa-balancer/commit/dab214e18e1839f1c81baf0aad3c5512ceb1c3d2))
* **sensor:** show how the Balancer is connected ([#97](https://github.com/janmilinds/ha-defa-balancer/issues/97)) ([8cb504d](https://github.com/janmilinds/ha-defa-balancer/commit/8cb504dc50df2f2a23288dbc123029b3f3fbaa4d))
* **sensor:** write the English sensor names in sentence case ([#102](https://github.com/janmilinds/ha-defa-balancer/issues/102)) ([cd89fbf](https://github.com/janmilinds/ha-defa-balancer/commit/cd89fbfe6867d27ebcdb40c8a105821a8edadbb2))


### 🐛 Fixed

* **coordinator:** retry at once and say why when Bluetooth is missing ([#99](https://github.com/janmilinds/ha-defa-balancer/issues/99)) ([8d69662](https://github.com/janmilinds/ha-defa-balancer/commit/8d6966274416a14fe8e01e250251cc77474c3441))
* **repairs:** say in plain words what keeps network data from arriving ([#100](https://github.com/janmilinds/ha-defa-balancer/issues/100)) ([d18794e](https://github.com/janmilinds/ha-defa-balancer/commit/d18794e4f02d636de46887ef3bb4bb521a9193f7))

## [1.2.0](https://github.com/janmilinds/ha-defa-balancer/compare/v1.1.0...v1.2.0) (2026-12-06)


### 🎉 What's new

* **config-flow:** set up a Balancer behind a unicast relay ([#81](https://github.com/janmilinds/ha-defa-balancer/issues/81)) ([57f0e8f](https://github.com/janmilinds/ha-defa-balancer/commit/57f0e8fb05e40eb4d02c443d51677dfb16b6ebc7))
* **coordinator:** share one UDP socket between entries and the setup scan ([#84](https://github.com/janmilinds/ha-defa-balancer/issues/84)) ([906936e](https://github.com/janmilinds/ha-defa-balancer/commit/906936efc1331833d25190a8967d622d9b7aa766))

## [1.1.0](https://github.com/janmilinds/ha-defa-balancer/compare/v1.0.1...v1.1.0) (2026-11-30)


### 🎉 What's new

* require Home Assistant 2026.11 and adopt the current integration blueprint ([dd6429c](https://github.com/janmilinds/ha-defa-balancer/commit/dd6429c53054ab338f0d39ddb62a37fc300bcdcc))


### 🐛 Fixed

* **coordinator:** leave readings from before an outage out of the average ([#75](https://github.com/janmilinds/ha-defa-balancer/issues/75)) ([00add38](https://github.com/janmilinds/ha-defa-balancer/commit/00add38f1d20fd6551c57a0cbf54bdd304ec4ce6))

## [1.0.1] - 2026-11-26

### Fixed

- Home Assistant now retries setting up the integration when the network is not ready yet at startup, instead of stopping at "Failed to set up".
- A failed setup attempt no longer leaves a network socket open.
- Removing a device that was offline now also removes its "Device unreachable" repair. Repairs left behind by devices removed in earlier versions are cleared at startup.
- The reason shown while setup is being retried is now the actual message instead of "None".
- The integration now accepts only readings sent to the device's multicast group, not data sent directly to Home Assistant's port.

### Changed

- The documentation now notes that the device's packets are not authenticated, so the device and Home Assistant should be on a trusted network.

---
**Full Changelog**: https://github.com/janmilinds/ha-defa-balancer/compare/v1.0.0...v1.0.1

## [1.0.0] - 2026-04-12

### Added

- Automatic device discovery from the local network during setup.
- Energy monitoring sensors for phase currents (A) and power (W) for all three phases (L1, L2, L3) and total power.
- Configurable phase voltage setting for power calculations (default 230 V).
- Sensors show as unavailable when the device stops sending data and recover automatically when data resumes.
- Device offline detection with a persistent Home Assistant issue and troubleshooting checklist.
- Device details shown in Home Assistant: manufacturer, model, firmware version, and serial number.
- Diagnostic sensors exposing internal health data.
- Language support for Finnish, Swedish, Danish, Norwegian, and German.

---
**Full Changelog**: https://github.com/janmilinds/ha-defa-balancer/commits/v1.0.0

## [1.0.0-rc.1] - 2026-04-06

### Changed

- Increased test coverage to 100 % for config flow and listeners; 100 % overall.

### Removed

- Reconfiguration flow as integration does not have any user-changeable configuration settings.

---
**Full Changelog**: https://github.com/janmilinds/ha-defa-balancer/compare/v1.0.0-beta.4...v1.0.0-rc.1

## [1.0.0-beta.4] - 2026-04-06

### Added

- Options flow and a reconfiguration flow to change integration settings after setup.
- Diagnostic sensors exposing internal health and diagnostics data.
- Icons configuration for entities to improve UI presentation.

### Changed

- Reduced device scan timeout and improved scanning behavior for faster discovery.
- Localized and clearer `ConfigEntryNotReady` messages and better edge-case handling.
- Expanded documentation and quality-scale checklist: usage examples, automation examples, known limitations, data update mechanism, and uninstall instructions.
- Refactored and consolidated imports and code layout; quality and test coverage improvements.

### Removed

- Unused `entity_utils` helpers package.

---
**Full Changelog**: https://github.com/janmilinds/ha-defa-balancer/compare/v1.0.0-beta.3...v1.0.0-beta.4


The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0-beta.3] - 2026-04-04

### Added

- Comprehensive test coverage for coordinator, config flow, and entity behavior.
- Raise an issue when the device is unreachable, with a checklist of troubleshooting steps in the issue description.

### Changed

- Diagnostics now redact serial numbers from the config entry title and redact `serial` fields in returned diagnostics data by default.
- Documentation and README updated to reflect troubleshooting guidance and the new behavior.
- Better serial parsing for UDP packets: extract the fixed serial length from the right-hand side.

### Removed

- Interactive repairs/fix flow stub; the "device unreachable" issue is non-fixable.
- Unused utility modules and `entity_utils` helpers.

---
**Full Changelog**: https://github.com/janmilinds/ha-defa-balancer/compare/v1.0.0-beta.2...v1.0.0-beta.3

## [1.0.0-beta.2] - 2026-04-01

### Added

- Translations for Finnish, Swedish, Danish, Norwegian, and German.
- Sensors show as unavailable when the device stops sending data and recover automatically when data resumes.

### Changed

- Setup error message is now clearer when the device is not reachable at startup.

### Fixed

- L1 phase current was read from wrong position in the data stream and showed values roughly 40 times too high.

---
**Full Changelog**: https://github.com/janmilinds/ha-defa-balancer/compare/v1.0.0-beta.1...v1.0.0-beta.2

## [1.0.0-beta.1] - 2026-03-31

### Added

- First beta release of the DEFA Balancer Home Assistant integration.
- Automatic device discovery from the local network during setup.
- Energy monitoring sensors for phase currents, phase power, and total power.
- Clearer setup flow with scanning progress and retry guidance when no device is found.
- Device details shown in Home Assistant (manufacturer, model, firmware, and serial number).
- Local mock balancer script for easy development and testing.

---
**Full Changelog**: https://github.com/janmilinds/ha-defa-balancer/commits/v1.0.0-beta.1
