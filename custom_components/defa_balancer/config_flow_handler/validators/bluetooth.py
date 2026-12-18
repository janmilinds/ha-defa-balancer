"""Find a configured Balancer over Bluetooth and check that its measurements arrive."""

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from custom_components.defa_balancer.api import (
    DEFABalancerApiClientCommunicationError,
    DEFABalancerBluetoothServicesError,
)
from custom_components.defa_balancer.api.bluetooth import (
    Currents,
    DEFABalancerBluetoothClient,
    advertised_serial,
    decode_text,
    is_balancer_advertisement,
    serial_matches,
)
from custom_components.defa_balancer.const import BLUETOOTH_PROBE_PACKETS, BLUETOOTH_PROBE_TIMEOUT, LOGGER
from homeassistant.components import bluetooth

if TYPE_CHECKING:
    from bleak.backends.device import BLEDevice

    from homeassistant.core import HomeAssistant

_ERROR_PRIORITY = ("no_bluetooth_data", "bluetooth_services_missing", "cannot_connect_bluetooth", "wrong_device")
_PROBE_CONNECT_ATTEMPTS = 2


@dataclass(frozen=True, slots=True)
class BluetoothProbeResult:
    """The address of the Balancer that answered, or the abort reason and the serial another Balancer reported."""

    address: str | None = None
    error: str | None = None
    found: str = ""


async def async_probe_bluetooth(hass: HomeAssistant, expected_serial: str) -> BluetoothProbeResult:
    """Connect to the advertising Balancers until one reports *expected_serial*.

    A Balancer whose name already carries *expected_serial* goes first, one whose name carries another serial is
    skipped without connecting, and the rest follow, strongest signal first. Nothing is written to a Balancer before
    its serial matches, and each connection is closed again, as the Balancer serves only one at a time.
    """
    infos = [
        info
        for info in bluetooth.async_discovered_service_info(hass, connectable=True)
        if is_balancer_advertisement(info.name, info.manufacturer_data)
    ]
    if not infos:
        return BluetoothProbeResult(error="no_bluetooth_device")

    failures: list[BluetoothProbeResult] = []
    candidates = []
    for info in infos:
        named = advertised_serial(info.name)
        if named is not None and named != expected_serial:
            failures.append(BluetoothProbeResult(error="wrong_device", found=named))
        else:
            candidates.append(info)
    candidates.sort(key=lambda info: (advertised_serial(info.name) != expected_serial, -info.rssi))

    for info in candidates:
        try:
            result = await _async_probe_one(info.device, expected_serial)
        except DEFABalancerBluetoothServicesError as err:
            LOGGER.debug("Bluetooth probe of %s failed: %s", info.address, err)
            result = BluetoothProbeResult(error="bluetooth_services_missing")
        except DEFABalancerApiClientCommunicationError as err:
            LOGGER.debug("Bluetooth probe of %s failed: %s", info.address, err)
            result = BluetoothProbeResult(error="cannot_connect_bluetooth")
        if result.address is not None:
            return result
        failures.append(result)
    return min(failures, key=lambda result: _ERROR_PRIORITY.index(result.error or "cannot_connect_bluetooth"))


async def _async_probe_one(device: BLEDevice, expected_serial: str) -> BluetoothProbeResult:
    """Read the serial of one Balancer and, when it matches, wait for its first measurements."""
    client = DEFABalancerBluetoothClient(device)
    try:
        await client.connect(max_attempts=_PROBE_CONNECT_ATTEMPTS)
        serial = await client.read_serial()
        if not serial_matches(serial, expected_serial) and advertised_serial(device.name) != expected_serial:
            return BluetoothProbeResult(error="wrong_device", found=decode_text(serial))

        received = 0
        enough = asyncio.Event()

        def _on_measurement(_currents: Currents) -> None:
            nonlocal received
            received += 1
            if received >= BLUETOOTH_PROBE_PACKETS:
                enough.set()

        await client.start_measurements(_on_measurement)
        try:
            async with asyncio.timeout(BLUETOOTH_PROBE_TIMEOUT):
                await enough.wait()
        except TimeoutError:
            return BluetoothProbeResult(error="no_bluetooth_data")
        return BluetoothProbeResult(address=device.address)
    finally:
        await client.disconnect()
