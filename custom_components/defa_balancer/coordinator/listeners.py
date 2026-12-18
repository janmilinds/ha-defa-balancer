"""Listener abstractions: the subscription to the shared UDP socket, and an in-memory mock."""

from abc import ABC, abstractmethod
import asyncio
from collections import deque
from collections.abc import Iterable
from typing import TYPE_CHECKING

from custom_components.defa_balancer.api import BalancerPacket

from .shared_listener import async_get_shared_listener

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant


class BalancerListener(ABC):
    """Abstract listener for Balancer packets."""

    @abstractmethod
    async def start(self) -> None:
        """Start receiving packets."""

    @abstractmethod
    async def stop(self) -> None:
        """Stop receiving packets and release resources."""

    @abstractmethod
    def get_latest(self, max_age: float | None = None) -> list[BalancerPacket]:
        """Return the buffered packets, only those at most *max_age* seconds old when given."""

    @abstractmethod
    def get_last_packet_age(self) -> float | None:
        """Return age of the latest packet in seconds, or None if no packet exists."""


class BufferedBalancerListener(BalancerListener):
    """A listener that keeps the latest packets in a ring buffer with their arrival times."""

    first_packet_timeout: float = 5.0
    """How long setup waits for the first packet before it retries later."""

    def __init__(self, *, buffer_size: int = 25) -> None:
        """Initialize an empty buffer."""
        self._buffer: deque[tuple[float, BalancerPacket]] = deque(maxlen=buffer_size)
        self._packet_event: asyncio.Event = asyncio.Event()
        self._last_packet_timestamp: float | None = None

    def get_latest(self, max_age: float | None = None) -> list[BalancerPacket]:
        """Return a snapshot of the buffered packets, only those at most *max_age* seconds old when given."""
        if max_age is None:
            return [packet for _, packet in self._buffer]
        cutoff = asyncio.get_running_loop().time() - max_age
        return [packet for received, packet in self._buffer if received >= cutoff]

    def get_last_packet_age(self) -> float | None:
        """Return age of the latest packet in seconds."""
        if self._last_packet_timestamp is None:
            return None
        return asyncio.get_running_loop().time() - self._last_packet_timestamp

    async def wait_for_packet(self, timeout: float) -> bool:
        """Wait up to *timeout* seconds for the first packet. Returns True if received."""
        try:
            await asyncio.wait_for(self._packet_event.wait(), timeout=timeout)
        except TimeoutError:
            return False
        else:
            return True

    def get_all_serials(self) -> list[str]:
        """Return all unique serial numbers seen in the buffer (insertion order)."""
        return list(dict.fromkeys(packet.serial for _, packet in self._buffer))

    def push(self, packet: BalancerPacket) -> None:
        """Add a parsed packet to the ring buffer and signal waiters."""
        self._last_packet_timestamp = asyncio.get_running_loop().time()
        self._buffer.append((self._last_packet_timestamp, packet))
        self._packet_event.set()


class UDPBalancerListener(BufferedBalancerListener):
    """Receive one Balancer's packets, or every Balancer's during a scan, through the shared socket."""

    def __init__(
        self,
        hass: HomeAssistant,
        multicast_group: str,
        multicast_port: int,
        serial: str | None,
        *,
        buffer_size: int = 25,
        relay_source: str | None = None,
    ) -> None:
        """Initialize with the multicast endpoint, an optional serial filter and an optional relay source."""
        super().__init__(buffer_size=buffer_size)
        self._shared = async_get_shared_listener(hass)
        self.multicast_group = multicast_group
        self.multicast_port = multicast_port
        self.serial = serial or None
        self.relay_source = relay_source or None
        self.bind_address: str | None = None

    async def start(self) -> None:
        """Subscribe to the shared socket, opening it if no other listener has.

        Raises OSError when the socket cannot be opened or no local address routes to the relay.
        """
        if self.bind_address is None:
            self.bind_address = await self._shared.async_subscribe(self)

    async def stop(self) -> None:
        """Unsubscribe; the shared socket closes once no listener is left on it."""
        if self.bind_address is not None:
            self._shared.async_unsubscribe(self, self.bind_address)
            self.bind_address = None


class MockBalancerListener(BalancerListener):
    """In-memory listener for tests and local development."""

    def __init__(self, packets: Iterable[BalancerPacket] | None = None) -> None:
        """Initialize with a predefined packet sequence."""
        self._packets: list[BalancerPacket] = list(packets or [])

    async def start(self) -> None:
        """No-op start."""

    async def stop(self) -> None:
        """No-op stop."""

    def get_latest(self, max_age: float | None = None) -> list[BalancerPacket]:
        """Return the configured packets, or none when they are older than *max_age*."""
        age = self.get_last_packet_age()
        if max_age is not None and (age is None or age > max_age):
            return []
        return list(self._packets)

    def get_last_packet_age(self) -> float | None:
        """Return packet age for tests; static fixtures are considered always fresh."""
        if not self._packets:
            return None
        return 0.0

    def get_all_serials(self) -> list[str]:
        """Return all unique serial numbers from configured packets."""
        return list(dict.fromkeys(p.serial for p in self._packets))
