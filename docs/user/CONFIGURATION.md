# Configuration Reference

This document describes all configuration options for the DEFA Balancer custom integration.

## Discovery and Setup

The DEFA Balancer uses automatic network discovery. When you add the integration:

1. The integration scans your network for DEFA Balancer devices (multicast group `234.222.250.1` on UDP port `57082`)
2. Devices are detected and listed automatically
3. Select a device to begin monitoring

**No manual IP or authentication configuration is needed.**

If the Balancer is on a different network than Home Assistant and its packets reach Home Assistant through a relay, choose **Balancer on another network** when the scan finds nothing. See [Balancer behind a relay](#balancer-behind-a-relay).

If a charging station with firmware 4.14.x or newer is online, the scan finds nothing, because the charging station takes the Balancer's network data. Choose **Connect over Bluetooth** instead. See [Bluetooth connection](#bluetooth-connection).

## Supported Devices

All DEFA Balancer devices that broadcast via multicast UDP should be compatible. The integration communicates using the standard Balancer multicast protocol.

| Part Number | Device          | Status                |
| ----------- | --------------- | --------------------- |
| P/N: 715004 | DEFA Balancer   | Verified              |
| P/N: 715008 | DEFA Balancer S | Compatible (untested) |

The Bluetooth connection has been verified on P/N: 715004.

If you have a DEFA Balancer model not listed here, please report your experience via [GitHub Issues](https://github.com/janmilinds/ha-defa-balancer/issues).

## Multicast Network Requirements

For discovery and operation:

- Home Assistant must receive the Balancer's multicast traffic to `234.222.250.1:57082`. The simplest way is to keep both on the same subnet or VLAN.
- Multicast traffic to `234.222.250.1:57082` must be allowed (check router/firewall)
- Both devices should be on IPv4 networks (IPv6 multicast not currently supported)

### Home Assistant on a different VLAN

The Balancer has no cloud service and no API that Home Assistant connects to. It sends its measurements as UDP multicast on its own network, and the integration only listens. There is no IP address to enter, and the integration cannot reach across a VLAN boundary by itself.

Routers do not forward multicast between VLANs by default, so the network has to do it. You have three options:

1. **Move the Balancer to the same VLAN as Home Assistant.** This needs no further configuration.
2. **Forward the Balancer's multicast traffic to the Home Assistant VLAN.** This needs a multicast relay or multicast routing on your router, configured for group `234.222.250.1` and UDP port `57082`, and a firewall rule that allows that traffic from the Balancer's VLAN to Home Assistant. Forwarding in one direction, from the Balancer's VLAN to Home Assistant's, is enough.
3. **Run a relay that sends the packets to Home Assistant's own address.** See [Balancer behind a relay](#balancer-behind-a-relay).

mDNS reflectors, such as Avahi or a router's "Multicast DNS" setting, do not help here. They forward only mDNS traffic on port `5353`.

UniFi gateways have no setting that forwards this traffic between networks: IGMP snooping works within one network, the Multicast DNS proxy forwards only mDNS, and the IGMP proxy for IPTV takes its source from the WAN. Checked on a UniFi Cloud Gateway Ultra with UniFi Network 11.0.103. Run the relay on a separate host instead.

Multicast routing forwards only packets whose time to live (TTL) is greater than 1. If routing is set up but no packets arrive, use a relay instead, because a relay sends the packets again.

To confirm that the traffic arrives, run `tcpdump -v -i <interface> udp port 57082` on the Home Assistant host while the setup scan is running. With IGMP snooping on, the switch forwards multicast only to hosts that have joined the group. Home Assistant joins it during the scan and once the integration is set up.

### Balancer behind a relay

A relay is a small program on a host that can see the Balancer's network. It receives the Balancer's multicast packets and sends each one on, unchanged, to Home Assistant's IP address on UDP port `57082`. Home Assistant then needs no multicast at all.

The relay must:

- send to the address Home Assistant uses on the network the relay is on, on UDP port `57082`
- send from one fixed IPv4 address. Home Assistant accepts packets only from the relay address you enter and ignores the rest.
- be allowed through the firewall from the relay to Home Assistant, on UDP port `57082`

Give Home Assistant a fixed IP address. The relay sends to that address, and Home Assistant keeps listening on the address it had when the integration was loaded.

To set it up:

1. Add the integration. When the scan finds nothing, choose **Balancer on another network**.
2. Enter the relay's IPv4 address, for example `192.168.40.20`.
3. Home Assistant listens for packets from the relay for up to 10 seconds and lists the Balancer it hears. Select it.

If nothing arrives, the next screen shows the address and port Home Assistant listened on. Check that the relay sends to exactly that address and port, then listen again.

The relay's address is part of the device's setup, not an option. To change it, or to move a Balancer between a relay and the local network, use **Reconfigure**:

1. Go to **Settings** → **Devices & Services** → **DEFA Balancer**.
2. Click the three dots next to the entry and select **Reconfigure**.
3. Choose **On this network**, **Balancer on another network**, or **Over Bluetooth**, and enter the new relay address if asked.

Home Assistant listens again and saves the change only if it hears the same Balancer. If it hears a different one, the reconfiguration stops and nothing is changed.

## Bluetooth connection

The Balancer also reports its currents over Bluetooth. Use it when a charging station with firmware 4.14.x or newer is online: the charging station then takes the Balancer's network data, and nothing reaches Home Assistant over the network. The Bluetooth connection keeps working while the charging station uses the network.

You need:

- Home Assistant's **Bluetooth** integration, set up with a Bluetooth adapter or a Bluetooth proxy within range of the Balancer
- An adapter or proxy that can connect to devices, not only listen to them. An ESPHome Bluetooth proxy needs active connections turned on. Home Assistant keeps one connection to the Balancer open all the time, so it takes one of the proxy's connection slots
- The Balancer's external antenna, which comes with the Balancer, attached. It extends the Balancer's Bluetooth range, which matters when the Balancer sits in an electrical cabinet
- The DEFA Power Setup app not connected to the Balancer while Home Assistant connects

Home Assistant offers **Connect over Bluetooth** and **Over Bluetooth** only when it has an adapter or proxy that can connect to devices.

To set up a new Balancer:

1. Add the integration. When the network scan finds nothing, choose **Connect over Bluetooth**.
2. Home Assistant looks for Balancers within range and reads their serial numbers. This can take up to a minute.
3. Select your Balancer. A neighbor's Balancer may be within range too, so compare the serial number with the one on your Balancer's label.
4. Home Assistant connects, checks the serial number, and waits for the first readings before it creates the device.

To move a Balancer you already set up onto Bluetooth, go to **Settings** > **Devices & services** > **DEFA Balancer**, select the three dots next to the entry, select **Reconfigure**, and choose **Over Bluetooth**. Home Assistant saves the change only if it finds the same Balancer and its readings arrive. To go back to the network, reconfigure it again and choose **On this network**.

The Balancer accepts one Bluetooth connection at a time. While Home Assistant holds it, the DEFA Power Setup app cannot find or connect to the Balancer. To use the app, disable the DEFA Balancer entry: select the three dots next to it, select **Disable**, and enable it again when you are done.

If the connection drops, Home Assistant reconnects on its own: first after 5 seconds, then waiting longer after each failed attempt, up to a minute.

## How Data Is Updated

The DEFA Balancer uses a **push architecture** — data flows from device to Home Assistant without polling:

1. **Device broadcasts:** The Balancer continuously sends UDP multicast packets containing current measurements and firmware version. A relay, if you use one, sends the same packets on to Home Assistant. Over Bluetooth, the Balancer sends its currents about once a second on the connection Home Assistant keeps open.
2. **Listener captures:** Balancers that reach Home Assistant the same way — through multicast, or through relays that arrive on the same local address — share one connection; a Balancer connected over Bluetooth has a connection of its own. Home Assistant passes each packet to the device it belongs to, which keeps its last 25 packets
3. **Coordinator reads:** Every 10 seconds, the DataUpdateCoordinator reads the latest packets from the buffer and updates entity states
4. **Unavailability detection:** If no fresh packet arrives within 15 seconds, the sensors are marked "unavailable". The Connection sensor keeps showing the route
5. **Offline repair issue:** If the device remains unreachable for 60 seconds, a persistent repair issue is created to notify the user

### Power calculation

The DEFA Balancer measures current only. It does not measure voltage, and it cannot tell how the current relates to the voltage. The power sensors are therefore calculated as current (A) × phase voltage. The phase voltage is 230 V by default and can be changed per device in **Settings** > **Devices & services** > **DEFA Balancer** > **Configure**.

The result is an estimate of **apparent power**, not the **active power** your electricity meter measures:

- **Active power** (W) is the power that does work — heats, lights, turns a motor. Your electricity meter measures it, and it is what you pay for.
- **Apparent power** (VA) is voltage × current. It also counts current that flows back and forth without doing any work, caused by motors, compressors and many electronic power supplies. Fuses and cables carry that current too.
- The ratio between the two is the **power factor**. Heaters, water heaters and EV charging have a power factor close to 1, so the two are nearly equal. Heat pumps, compressors and electronics can be as low as 0.7–0.95, and then the reading is about 5–40 % above the active power.

The actual grid voltage also differs from the configured one, usually by a few percent, and the reading moves with it.

The sensors still use watts so that they work with power cards and the **Integral** helper. Read them as an estimate:

- ✅ Good for following the load on each phase, fuse headroom, phase imbalance, and seeing when large loads switch on or off.
- ❌ Not a substitute for your electricity meter. An energy sensor built with the **Integral** helper carries the same error.

For accurate active power and energy, use a device built to measure them, such as a DIN-rail energy meter or a reader for your electricity meter's customer port. This integration does not aim to replace one; it gets more out of a load management unit you already have.

### Options

| Option        | Default | Range     | Description                        |
| ------------- | ------- | --------- | ---------------------------------- |
| Phase voltage | 230 V   | 100–250 V | Voltage used for power calculation |

## Entity Customization

You can customize individual entity properties via the Home Assistant UI:

1. Go to **Settings** → **Devices & Services** → **Entities**
2. Find and click the entity (e.g., "Balancer L1 Current")
3. Click the settings icon
4. Modify:
   - **Entity ID** - Unique identifier (used in automations)
   - **Name** - Display name
   - **Icon** - Visual icon (e.g., `mdi:lightning-bolt`)
   - **Area assignment** - Organize into rooms/areas

### Disabling Entities

If you don't need certain entities:

1. Go to **Settings** → **Devices & Services** → **Entities**
2. Find the entity
3. Click it, then click **Settings** icon
4. Toggle **Enable entity** off

Disabled entities won't update or consume resources.

## Sensors Provided

The integration creates the following sensors for each DEFA Balancer:

### Per-Phase Sensors

- **L1 Current** (A) - Amperage on phase 1
- **L2 Current** (A) - Amperage on phase 2
- **L3 Current** (A) - Amperage on phase 3
- **L1 Power** (W) - Estimated power on phase 1 (current × phase voltage)
- **L2 Power** (W) - Estimated power on phase 2 (current × phase voltage)
- **L3 Power** (W) - Estimated power on phase 3 (current × phase voltage)

### Total Sensor

- **Total Power** (W) - Sum of L1, L2, and L3 power

The power sensors are estimates of apparent power, not measured active power — see [Power calculation](#power-calculation).

All values update every 10 seconds.

## Troubleshooting

### "No devices found" during setup

1. Verify DEFA Balancer is powered on and connected to network
2. Confirm Home Assistant is on the same subnet/VLAN
3. Check if multicast traffic is allowed:
   - Log in to your router
   - Disable IGMP snooping (if available)
   - Ensure multicast is not blocked
4. Power-cycle the DEFA Balancer by turning it off and on again
5. Try adding the integration again (scans for up to 10 seconds)

### Nothing arrives through the relay

1. Check that the relay is running and still receives the Balancer's multicast
2. Run `tcpdump -v -i <interface> udp port 57082` on the Home Assistant host. Packets should arrive from the relay's address, addressed to the address shown in the setup screen
3. If packets arrive from a different address than the one you entered, enter that address instead. Turn on debug logging to see which addresses were ignored
4. Check that the firewall allows UDP port `57082` from the relay to Home Assistant

If the Balancer was set up through a relay and becomes unreachable, the repair issue names the relay address. Check the relay first.

### Bluetooth problems

If no Balancer is found over Bluetooth, or its sensors show "unavailable":

1. Close the DEFA Power Setup app, or turn off Bluetooth on the phone running it. The Balancer accepts only one connection
2. Check that a Bluetooth adapter or proxy that can connect to devices is within range of the Balancer. If the signal is weak, attach the external antenna that comes with the Balancer, or move a proxy closer
3. If the setup says the Balancer did not show its data service, wait a minute and try again
4. Power-cycle the DEFA Balancer by turning it off and on again

A Balancer connected over Bluetooth that stops sending data gets a repair issue of its own, with these same checks. Home Assistant keeps reconnecting in the background, and the sensors come back once readings arrive.

If Bluetooth is no longer set up in Home Assistant, a repair issue says so. Set up the Bluetooth integration again, or reconfigure the Balancer to use the network.

### Sensors show "unavailable"

1. Check power to DEFA Balancer
2. Verify network cable is connected
3. Check if Balancer is on same subnet as Home Assistant
4. Power-cycle the DEFA Balancer by turning it off and on again
5. Restart the integration:
   - Go to **Settings** → **Devices & Services**
   - Find "DEFA Balancer"
   - Click the three dots
   - Select "Reload"

### Stale data warning

If sensors show "unavailable" after 15 seconds without updates (or stay "unknown" and never receive a first value):

1. Check network connectivity
2. Look for firewall or multicast blocking
3. Power-cycle the DEFA Balancer by turning it off and on again
4. Restart Home Assistant to force reconnection

## Known Limitations

- **Power is estimated, not measured:** The Balancer measures current only, so the power sensors show current × phase voltage — apparent power. With heat pumps, compressors or electronics running, the reading can be up to about 40 % above the active power your electricity meter measures. This is a deliberate trade-off and the sensors will stay as they are; see [Power calculation](#power-calculation).
- **Multicast, a relay, or Bluetooth:** Over the network, the device communicates via multicast UDP. If Home Assistant cannot receive multicast traffic, for example on another VLAN or behind a VPN, it needs a relay that sends the packets on to it; see [Balancer behind a relay](#balancer-behind-a-relay). When a charging station with firmware 4.14.x or newer takes the network data, the only way left is Bluetooth; see [Bluetooth connection](#bluetooth-connection).
- **One Bluetooth connection:** Over Bluetooth, Home Assistant holds the Balancer's only connection, so the DEFA Power Setup app cannot connect while the integration runs.
- **IPv4 only:** IPv6 multicast is not supported.
- **No device control:** The integration is read-only — it monitors current and power but cannot control the Balancer or connected charging stations.
- **Single network interface:** The listener joins the multicast group on the interface the operating system picks by default (`0.0.0.0`). On hosts with several network interfaces, it may listen on a different interface than the one the device is on.
- **No energy dashboard support:** Sensors report instantaneous power (W), not energy (kWh). A Riemann integration helper can be used to create energy sensors.
- **Fixed multicast address:** The multicast group and port are determined by the device firmware and cannot be changed.
- **No authentication:** The device's packets are neither signed nor encrypted. Anyone on the same local network can send packets that Home Assistant accepts as readings from your device. Keep the device and Home Assistant on a network you trust.

## Diagnostic Data

The integration provides diagnostic data for troubleshooting:

1. Go to **Settings** → **Devices & Services**
2. Find "DEFA Balancer"
3. Click on the device
4. Click **Download Diagnostics**

Diagnostic data includes current sensor states and connection information. The serial number, the relay address, and the Bluetooth address are redacted. Review before sharing publicly.

## Removing the Integration

### Remove a Single Device

1. Go to **Settings** → **Devices & Services**
2. Find "DEFA Balancer"
3. Click the three dots next to the entry
4. Select **Delete**
5. Confirm removal

This removes the config entry and all associated entities. Automations referencing these entities will need to be updated.

### Uninstall the Integration Completely

1. Remove all DEFA Balancer config entries (see above)
2. If installed through the Marketplace:
   - Open the **Marketplace**, find "DEFA Balancer" and remove it
3. If installed manually:
   - Delete the `custom_components/defa_balancer/` directory
4. Restart Home Assistant
