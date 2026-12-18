"""Find Balancers over Bluetooth, tell them apart by serial, and check that their measurements arrive."""

import asyncio
from dataclasses import dataclass, field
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
    parse_serial,
    serial_matches,
)
from custom_components.defa_balancer.const import BLUETOOTH_PROBE_PACKETS, BLUETOOTH_PROBE_TIMEOUT, LOGGER
from homeassistant.components import bluetooth

if TYPE_CHECKING:
    from bleak.backends.device import BLEDevice

    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
    from homeassistant.core import HomeAssistant

_ERROR_PRIORITY = ("no_bluetooth_data", "bluetooth_services_missing", "cannot_connect_bluetooth", "wrong_device")
_PROBE_CONNECT_ATTEMPTS = 2


@dataclass(frozen=True, slots=True)
class BluetoothProbeResult:
    """The address of the Balancer that answered, or the abort reason and the serial another Balancer reported."""

    address: str | None = None
    error: str | None = None
    found: str = ""


@dataclass(frozen=True, slots=True)
class BluetoothBalancer:
    """A Balancer found over Bluetooth, and its serial in the form the UDP packet gives it."""

    address: str
    serial: str


@dataclass(frozen=True, slots=True)
class BluetoothScanResult:
    """The Balancers that could be identified, and the reason when none could."""

    found: list[BluetoothBalancer] = field(default_factory=list)
    error: str | None = None


async def async_probe_bluetooth(hass: HomeAssistant, expected_serial: str) -> BluetoothProbeResult:
    """Connect to the advertising Balancers until one reports *expected_serial*.

    A Balancer whose name already carries *expected_serial* goes first, one whose name carries another serial is
    skipped without connecting, and the rest follow, strongest signal first. Nothing is written to a Balancer before
    its serial matches, and each connection is closed again, as the Balancer serves only one at a time.
    """
    infos = _advertising_balancers(hass)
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
        result = await _async_verify_device(hass, info.device, expected_serial)
        if result.address is not None:
            return result
        failures.append(result)
    return _worst(failures)


async def async_scan_bluetooth(hass: HomeAssistant) -> BluetoothScanResult:
    """Return every advertising Balancer whose serial can be found, without writing to any of them.

    A Balancer whose name carries its serial is listed without connecting; the others are connected to and read.
    """
    infos = sorted(_advertising_balancers(hass), key=lambda info: -info.rssi)
    if not infos:
        return BluetoothScanResult(error="no_bluetooth_device")

    found: dict[str, BluetoothBalancer] = {}
    failures: list[BluetoothProbeResult] = []
    for info in infos:
        serial = advertised_serial(info.name)
        if serial is None:
            client = DEFABalancerBluetoothClient(info.device)
            try:
                await client.connect(max_attempts=_PROBE_CONNECT_ATTEMPTS)
                serial, _raw = await _async_read_serial(hass, client, info.address)
            except DEFABalancerApiClientCommunicationError as err:
                failures.append(_failure(info.address, err))
                continue
            finally:
                await client.disconnect()
        if serial is None:
            failures.append(BluetoothProbeResult(error="cannot_connect_bluetooth"))
            continue
        found.setdefault(serial, BluetoothBalancer(info.address, serial))

    if found:
        return BluetoothScanResult(found=list(found.values()))
    return BluetoothScanResult(error=_worst(failures).error)


async def async_verify_bluetooth(hass: HomeAssistant, balancer: BluetoothBalancer) -> BluetoothProbeResult:
    """Check that the chosen Balancer still reports its serial and that its measurements arrive."""
    device = bluetooth.async_ble_device_from_address(hass, balancer.address, connectable=True)
    if device is None:
        return BluetoothProbeResult(error="cannot_connect_bluetooth")
    return await _async_verify_device(hass, device, balancer.serial)


def _advertising_balancers(hass: HomeAssistant) -> list[BluetoothServiceInfoBleak]:
    return [
        info
        for info in bluetooth.async_discovered_service_info(hass, connectable=True)
        if is_balancer_advertisement(info.name, info.manufacturer_data)
    ]


def _worst(failures: list[BluetoothProbeResult]) -> BluetoothProbeResult:
    """Return the failure that tells the user most: one from the right Balancer over another one's serial."""
    if not failures:
        return BluetoothProbeResult(error="cannot_connect_bluetooth")
    return min(failures, key=lambda result: _ERROR_PRIORITY.index(result.error or "cannot_connect_bluetooth"))


def _failure(address: str, err: DEFABalancerApiClientCommunicationError) -> BluetoothProbeResult:
    LOGGER.debug("Bluetooth probe of %s failed: %s", address, err)
    if isinstance(err, DEFABalancerBluetoothServicesError):
        return BluetoothProbeResult(error="bluetooth_services_missing")
    return BluetoothProbeResult(error="cannot_connect_bluetooth")


async def _async_read_serial(
    hass: HomeAssistant, client: DEFABalancerBluetoothClient, address: str
) -> tuple[str | None, bytes]:
    """Return the serial of a connected Balancer, and the raw serial number characteristic.

    The name `DEFA-Balancer-<serial>` is the known form, so it is preferred: from Generic Access where the Bluetooth
    stack exposes it, else as Home Assistant learned it on connecting. The serial number characteristic is the last
    resort.
    """
    raw = await client.read_serial()
    gatt_name = await client.read_device_name()
    info = bluetooth.async_last_service_info(hass, address, connectable=False)
    known_name = info.name if info is not None else None
    LOGGER.debug(
        "Bluetooth device %s: device name %r, known as %r, serial number characteristic %r",
        address,
        gatt_name,
        known_name,
        decode_text(raw),
    )
    return advertised_serial(gatt_name) or advertised_serial(known_name) or parse_serial(raw), raw


async def _async_verify_device(hass: HomeAssistant, device: BLEDevice, expected_serial: str) -> BluetoothProbeResult:
    """Connect, confirm the serial, and only then unlock and wait for the first measurements."""
    client = DEFABalancerBluetoothClient(device)
    try:
        await client.connect(max_attempts=_PROBE_CONNECT_ATTEMPTS)
        serial, raw = await _async_read_serial(hass, client, device.address)
        if (
            serial != expected_serial
            and not serial_matches(raw, expected_serial)
            and advertised_serial(device.name) != expected_serial
        ):
            return BluetoothProbeResult(error="wrong_device", found=serial or decode_text(raw))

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
    except DEFABalancerApiClientCommunicationError as err:
        return _failure(device.address, err)
    finally:
        await client.disconnect()
