"""Bluetooth client for the DEFA Balancer's measurement notifications.

The Balancer serves the same phase currents over Bluetooth as over UDP, independently of the network receiver slot a
charger may hold. The recipe and what must never be written are in the protocol instructions and the decision record
docs/development/decisions/20261217-bluetooth-instead-of-the-receiver-slot.md.
"""

import asyncio
from collections.abc import Callable, Iterable
from contextlib import suppress
import json
from logging import getLogger
from typing import TYPE_CHECKING, Any

from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from .client import SERIAL_LENGTH
from .exceptions import DEFABalancerApiClientCommunicationError, DEFABalancerBluetoothServicesError

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.device import BLEDevice

LOGGER = getLogger(__package__)

BALANCER_LOCAL_NAME = "DEFA-Balancer"
DEFA_MANUFACTURER_ID = 0x027B

UNLOCK_UUID = "6cac6a5a-8c3c-4903-8f01-4e5e947a0d3d"
UNLOCK_TOKEN = b"defaecm"
MEASUREMENT_UUID = "25836070-7241-426a-9d80-0fbf884bfe17"
SERIAL_UUID = "00002a25-0000-1000-8000-00805f9b34fb"
FIRMWARE_UUID = "00002a26-0000-1000-8000-00805f9b34fb"

MEASUREMENT_LENGTH = 9

SERVICE_DISCOVERY_CONNECTIONS = 3
SERVICE_DISCOVERY_SETTLE_SECONDS = 3

type Currents = tuple[float, float, float]


def parse_measurement(data: bytes | bytearray) -> Currents | None:
    """Return L1, L2 and L3 in amperes from one notification: three uint24 LE milliamps, or None for another size."""
    if len(data) != MEASUREMENT_LENGTH:
        return None
    return (
        int.from_bytes(data[0:3], "little") / 1000,
        int.from_bytes(data[3:6], "little") / 1000,
        int.from_bytes(data[6:9], "little") / 1000,
    )


def decode_text(data: bytes | bytearray) -> str:
    """Return a characteristic value as text, without the NUL padding the Balancer adds."""
    return bytes(data).split(b"\x00", 1)[0].decode("utf-8", errors="replace").strip()


def _json_field(text: str, key_part: str) -> str | None:
    """Return the first string value whose key contains *key_part*, or None when *text* is not such JSON."""
    try:
        value: Any = json.loads(text)
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    for key, item in value.items():
        if key_part in str(key).lower() and isinstance(item, str):
            return item
    return None


def parse_firmware(data: bytes | bytearray) -> str:
    """Return the firmware version from `{"fwVersion":"4.0.0",…}`, or the raw text when it is not that JSON."""
    text = decode_text(data)
    return _json_field(text, "fwversion") or text


def serial_matches(data: bytes | bytearray, expected: str) -> bool:
    """Return True when the serial number characteristic names the Balancer with serial *expected*.

    The UDP packet's serial is the last nine characters of a longer field, so the Bluetooth value only has to contain
    it.
    """
    return bool(expected) and expected in decode_text(data)


def parse_serial(data: bytes | bytearray) -> str | None:
    """Return the serial from the serial number characteristic, in the form the UDP packet gives it.

    The value is NUL-padded JSON with a key containing "serial"; like the UDP packet's field it may carry a prefix,
    so only its last SERIAL_LENGTH characters are kept.
    """
    return _udp_form(_json_field(decode_text(data), "serial"))


def advertised_serial(name: str | None) -> str | None:
    """Return the serial in a name such as `DEFA-Balancer-3540571A0` in the UDP packet's form, or None without one.

    The advertisement itself says only `DEFA-Balancer`; Home Assistant may learn the longer name from the device once it
    has been connected to, and may keep the NUL padding the Balancer sends.
    """
    prefix = f"{BALANCER_LOCAL_NAME}-"
    name = name.split("\x00", 1)[0] if name else ""
    return _udp_form(name.removeprefix(prefix)) if name.startswith(prefix) else None


def _udp_form(value: str | None) -> str | None:
    """Return the last SERIAL_LENGTH characters of *value*, as the UDP packet's field gives the serial, or None."""
    value = (value or "").strip()
    return value[-SERIAL_LENGTH:] if len(value) >= SERIAL_LENGTH else None


def is_balancer_advertisement(name: str | None, manufacturer_ids: Iterable[int]) -> bool:
    """Return True for the local name a Balancer advertises, or DEFA's manufacturer ID when no name was heard.

    A passive scan can miss the name, so the manufacturer ID alone makes a candidate too; the serial number is
    checked before anything is written to it.
    """
    if name and str(name).startswith(BALANCER_LOCAL_NAME):
        return True
    return DEFA_MANUFACTURER_ID in manufacturer_ids


class DEFABalancerBluetoothClient:
    """One Bluetooth connection to a Balancer.

    The Balancer serves a single connection at a time, so every connection opened here must be closed with
    disconnect(), also on failure.
    """

    def __init__(
        self,
        device: BLEDevice,
        *,
        on_disconnect: Callable[[], None] | None = None,
    ) -> None:
        """Initialize for *device*; *on_disconnect* runs whenever the connection drops."""
        self._device = device
        self._on_disconnect = on_disconnect
        self._client: BleakClientWithServiceCache | None = None

    @property
    def is_connected(self) -> bool:
        """Return True while the connection is up."""
        return self._client is not None and self._client.is_connected

    async def connect(self, *, max_attempts: int = 4) -> None:
        """Connect and make sure the vendor characteristics were discovered.

        The first service discovery after BlueZ meets the Balancer afresh returns only the generic services. The
        complete table appears on a later connection, provided the device is not removed from BlueZ in between:
        clearing the cache does exactly that, so an incomplete table is answered by holding the connection a moment,
        reconnecting, and discovering again without Bleak's cache.

        Raises DEFABalancerApiClientCommunicationError when the Balancer cannot be reached, and
        DEFABalancerBluetoothServicesError when its measurement characteristic stays missing.
        """
        for attempt in range(SERVICE_DISCOVERY_CONNECTIONS):
            try:
                client = await establish_connection(
                    BleakClientWithServiceCache,
                    self._device,
                    self._device.name or self._device.address,
                    disconnected_callback=self._handle_disconnect,
                    max_attempts=max_attempts,
                    use_services_cache=attempt == 0,
                )
            except (BleakError, TimeoutError) as err:
                raise DEFABalancerApiClientCommunicationError(str(err)) from err
            try:
                services = list(client.services)
                complete = client.services.get_characteristic(MEASUREMENT_UUID) is not None
            except BleakError:
                services, complete = [], False
            if complete:
                self._client = client
                return
            LOGGER.debug(
                "Service discovery of %s on connection %s found only %s; reconnecting",
                self._device.address,
                attempt + 1,
                ", ".join(service.uuid for service in services) or "no services",
            )
            try:
                await asyncio.sleep(SERVICE_DISCOVERY_SETTLE_SECONDS)
            finally:
                with suppress(BleakError, TimeoutError):
                    await client.disconnect()
            if attempt < SERVICE_DISCOVERY_CONNECTIONS - 1:
                await asyncio.sleep(SERVICE_DISCOVERY_SETTLE_SECONDS)
        raise DEFABalancerBluetoothServicesError("The Balancer's measurement characteristic was not found")

    async def read_serial(self) -> bytes:
        """Return the raw value of the serial number characteristic."""
        return await self._read(SERIAL_UUID)

    async def read_firmware(self) -> str:
        """Return the firmware version."""
        return parse_firmware(await self._read(FIRMWARE_UUID))

    async def start_measurements(self, callback: Callable[[Currents], None]) -> None:
        """Unlock the measurement notifications and pass every reading to *callback*.

        Raises DEFABalancerApiClientCommunicationError when the write or the subscription fails.
        """
        client = self._connected_client()

        def _handle(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if (currents := parse_measurement(data)) is not None:
                callback(currents)

        try:
            await client.write_gatt_char(UNLOCK_UUID, UNLOCK_TOKEN, response=True)
            await client.start_notify(MEASUREMENT_UUID, _handle)
        except (BleakError, TimeoutError) as err:
            raise DEFABalancerApiClientCommunicationError(str(err)) from err

    async def disconnect(self) -> None:
        """Close the connection, if one is open."""
        client, self._client = self._client, None
        if client is not None:
            with suppress(BleakError, TimeoutError):
                await client.disconnect()

    async def _read(self, uuid: str) -> bytes:
        try:
            return bytes(await self._connected_client().read_gatt_char(uuid))
        except (BleakError, TimeoutError) as err:
            raise DEFABalancerApiClientCommunicationError(str(err)) from err

    def _connected_client(self) -> BleakClientWithServiceCache:
        if self._client is None or not self._client.is_connected:
            raise DEFABalancerApiClientCommunicationError("Not connected")
        return self._client

    def _handle_disconnect(self, client: Any) -> None:
        if self._on_disconnect is not None and client is self._client:
            self._on_disconnect()
