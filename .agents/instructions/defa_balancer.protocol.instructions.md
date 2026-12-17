---
name: "DEFA Balancer Protocol"
description: "How the Balancer is read, the receiver slot that must never be taken, and the Bluetooth route"
applyTo: "custom_components/defa_balancer/api/**/*.py, custom_components/defa_balancer/coordinator/**/*.py"
paths:
  - "custom_components/defa_balancer/api/**/*.py"
  - "custom_components/defa_balancer/coordinator/**/*.py"
---

# DEFA Balancer Protocol Instructions

**Procedure:** `haci-coordinator-debug` (plugin `haci-build`) — load it before working on the coordinator or the
client. This file adds only what is specific to this device.

## The rule

- **Never register Home Assistant as the Balancer's receiver.** Its TCP service on port 57085 accepts a
  NUL-terminated `{"serial","ip","port","rxCount"}` and answers `{"accepted":true,"error":""}` — and the Balancer
  keeps exactly one receiver slot, whatever IP, serial or `rxCount` the request carries. Registering therefore takes
  the measurement stream away from the charger that is balancing a live main fuse. The same prohibition covers
  posing as the Balancer over mDNS to relay for the charger, and writing `serverIp`/`serverPort` to the Bluetooth
  characteristic `d15aa9d9-418e-4392-8ef7-922078d11fb3`.

Source: docs/development/decisions/20261217-bluetooth-instead-of-the-receiver-slot.md

## How the device behaves

- The Balancer multicasts 54-byte packets to `234.222.250.1:57082` from source port 4568, about two a second.
- A charger running firmware **4.14.x or newer** discovers it over mDNS (`_defa-balancer._tcp`, SRV port 57085),
  registers over TCP 57085 and renews every ~61 s with the packets it received in between. While those renewals
  arrive the Balancer unicasts to the charger and **stops multicasting**; multicast returns 120 s after the last
  one. This is the cause of every entity going unavailable when a charger comes online, and nothing is logged,
  because the parser drops anything that is not 54 bytes. The version boundary comes from the maintainer's own
  charger and was not measured — treat 4.14.x as "the first version known to do this", not a tested threshold.
- Bluetooth is independent of all of that and keeps working while a charger holds the network slot.

## The Bluetooth route

1. Connect. BlueZ's first service discovery after a fresh pairing state returns only the two generic services, so a
   throwaway connection comes first.
2. Write the seven ASCII bytes `defaecm`, with no terminator, to `6cac6a5a-8c3c-4903-8f01-4e5e947a0d3d`. Without it
   the measurement notifications never start.
3. Subscribe to `25836070-7241-426a-9d80-0fbf884bfe17`. Each notification is 9 bytes: three uint24 LE milliamps,
   L1, L2, L3 — the same encoding as the UDP packet.

The Balancer serves one connection and, apparently, one notification subscription at a time: subscribe to the
measurements only, and remember that holding the connection locks the DEFA Power Setup app out of the device.

**Do not write to `be2775a6-…` or `f4e6ec3c-…`.** Both are write-only and undocumented; they may reboot the device
or clear installer settings such as `currentConstant` and `sensorName`.
