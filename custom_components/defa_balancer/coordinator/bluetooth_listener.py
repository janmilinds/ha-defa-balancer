"""A listener that holds one Bluetooth connection to the Balancer and reconnects when it is lost."""

import asyncio
from contextlib import suppress
from typing import TYPE_CHECKING

from custom_components.defa_balancer.api import BalancerPacket, DEFABalancerApiClientCommunicationError
from custom_components.defa_balancer.api.bluetooth import Currents, DEFABalancerBluetoothClient
from custom_components.defa_balancer.const import BLUETOOTH_FIRST_PACKET_TIMEOUT, DOMAIN, LOGGER
from homeassistant.components import bluetooth

from .listeners import BufferedBalancerListener

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

SILENCE_TIMEOUT_SECONDS = 30
RECONNECT_DELAY_MIN_SECONDS = 5
RECONNECT_DELAY_MAX_SECONDS = 60


class BluetoothBalancerListener(BufferedBalancerListener):
    """Receive one Balancer's measurement notifications over a connection held open in the background.

    The Balancer serves one Bluetooth connection at a time, so while this listener runs the DEFA Power Setup app
    cannot connect to it.
    """

    first_packet_timeout = BLUETOOTH_FIRST_PACKET_TIMEOUT

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        address: str,
        serial: str,
    ) -> None:
        """Initialize for the Balancer at Bluetooth *address*, whose packets carry *serial*."""
        super().__init__()
        self._hass = hass
        self._entry = entry
        self.address = address
        self.serial = serial
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Start connecting in the background; packets arrive once the connection is up."""
        if self._task is None:
            self._task = self._entry.async_create_background_task(
                self._hass, self._async_run(), f"{DOMAIN} bluetooth {self.address}"
            )

    async def stop(self) -> None:
        """Stop the background task and close the connection."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def _async_run(self) -> None:
        """Connect, listen until the connection drops or falls silent, and reconnect with a growing delay."""
        delay = RECONNECT_DELAY_MIN_SECONDS
        while True:
            last_before = self._last_packet_timestamp
            try:
                await self._async_session()
            except DEFABalancerApiClientCommunicationError as err:
                LOGGER.debug("Bluetooth connection to %s lost or failed: %s", self.address, err)
            if self._last_packet_timestamp != last_before:
                delay = RECONNECT_DELAY_MIN_SECONDS
            await asyncio.sleep(delay)
            delay = min(delay * 2, RECONNECT_DELAY_MAX_SECONDS)

    async def _async_session(self) -> None:
        """Hold one connection until it drops or no measurement arrives for SILENCE_TIMEOUT_SECONDS.

        Raises DEFABalancerApiClientCommunicationError when the connection ends.
        """
        device = bluetooth.async_ble_device_from_address(self._hass, self.address, connectable=True)
        if device is None:
            raise DEFABalancerApiClientCommunicationError("Not in range of any connectable Bluetooth adapter or proxy")

        disconnected = asyncio.Event()
        client = DEFABalancerBluetoothClient(device, on_disconnect=disconnected.set)
        try:
            await client.connect()
            try:
                firmware = await client.read_firmware()
            except DEFABalancerApiClientCommunicationError:
                firmware = ""

            def _on_measurement(currents: Currents) -> None:
                self.push(BalancerPacket(self.serial, *currents, firmware=firmware))

            await client.start_measurements(_on_measurement)
            LOGGER.debug("Receiving measurements from %s over Bluetooth", self.address)

            while not disconnected.is_set():
                with suppress(TimeoutError):
                    async with asyncio.timeout(SILENCE_TIMEOUT_SECONDS):
                        await disconnected.wait()
                age = self.get_last_packet_age()
                if age is None or age > SILENCE_TIMEOUT_SECONDS:
                    raise DEFABalancerApiClientCommunicationError(
                        f"No measurement for {SILENCE_TIMEOUT_SECONDS} seconds"
                    )
            raise DEFABalancerApiClientCommunicationError("Disconnected")
        finally:
            await client.disconnect()
