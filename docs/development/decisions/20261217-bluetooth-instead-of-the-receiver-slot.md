---
id: 20261217-bluetooth-instead-of-the-receiver-slot
status: accepted
rule: .agents/instructions/defa_balancer.protocol.instructions.md
---

# Read the Balancer over Bluetooth, never take its network receiver slot

## Context

The integration was built against a Balancer that multicasts its 54-byte measurement packets to
`234.222.250.1:57082`, where anything on the network can listen. Newer charger firmware does not rely on that —
the maintainer reports the behaviour from charger firmware **4.14.x** onward, on their own charger; the exact
version where it starts was not measured, and the Balancer's own firmware (4.0.0) did not change.
The charger finds the Balancer over mDNS (`_defa-balancer._tcp`), registers over TCP 57085 with a NUL-terminated
`{"serial","ip","port","rxCount"}` and renews every ~61 s. The Balancer then unicasts the identical packets to that
receiver and stops multicasting; multicast returns 120 s after the last renewal. Every entity goes unavailable, and
nothing is logged, because the parser drops anything that is not 54 bytes.

Testing showed the Balancer keeps exactly **one** receiver slot, whatever IP, serial or `rxCount` the request
carries. Home Assistant can register and is accepted — which is the trap. It would take the stream from the charger,
whose only reason for having a Balancer is load balancing against the main fuse.

Over Bluetooth the Balancer serves the same measurements independently of the network, and keeps doing so while a
charger holds the network slot.

## Decision

The integration never registers itself as the Balancer's receiver, and never poses as the Balancer to get into the
charger's path. It keeps the passive multicast listener for installations where no charger has taken the stream, and
adds Bluetooth as a second route for the ones where a charger has.

## Considered options

- **Register over TCP 57085.** It works, and it is a few lines of code. It also removes the charger's load
  balancing silently, which makes it the one thing this record exists to forbid.
- **Relay — advertise ourselves over mDNS, register with the Balancer, forward the packets to the charger.** This
  puts Home Assistant in the path of a safety function. Every restart, upgrade or crash then interrupts load
  balancing on a live main fuse.
- **Declare the integration unsupported from this charger firmware on.** The Bluetooth route makes that
  unnecessary.

## Consequences

- The Balancer serves one Bluetooth connection at a time, so a permanent connection locks the DEFA Power Setup app
  out of the device. The connection model is a separate choice.
- The measurement notification carries the three currents and nothing else. Serial, firmware and a packet counter
  equivalent are separate readable characteristics (`2a25`, `2a26`, `ee4fab5f`), so the diagnostic sensors can still
  be fed — by reading them, not by parsing the stream.
- `d15aa9d9-…` over Bluetooth can rewrite `serverIp`/`serverPort`. Writing it would redirect the Balancer away from
  its multicast group and is covered by the same prohibition.
