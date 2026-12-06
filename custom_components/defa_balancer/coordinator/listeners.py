"""Listener abstractions and UDP multicast implementation."""

from abc import ABC, abstractmethod
import asyncio
from collections import deque
from collections.abc import Iterable
import socket
import struct

from custom_components.defa_balancer.api import BalancerPacket, parse_packet
from custom_components.defa_balancer.const import LOGGER

_MAX_LOGGED_IGNORED_SOURCES = 32


def _local_address_towards(target: str) -> str | None:
    """Return the local IPv4 address this host sends packets to target from, or None without a route.

    Connecting a UDP socket only looks up the route; nothing is sent.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect((target, 9))
        except OSError:
            return None
        return probe.getsockname()[0]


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


class _DatagramProtocol(asyncio.DatagramProtocol):
    """UDP protocol that parses incoming packets into a shared queue."""

    def __init__(self, listener: UDPBalancerListener) -> None:
        self._listener = listener

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        if self._listener.relay_source and addr[0] != self._listener.relay_source:
            self._listener.note_ignored_source(addr[0])
            return
        packet = parse_packet(data)
        if packet is None:
            return

        if self._listener.serial and packet.serial != self._listener.serial:
            return

        self._listener.push(packet)


class UDPBalancerListener(BalancerListener):
    """Listen DEFA Balancer multicast UDP packets continuously."""

    def __init__(
        self,
        multicast_group: str,
        multicast_port: int,
        serial: str | None,
        *,
        buffer_size: int = 25,
        relay_source: str | None = None,
    ) -> None:
        """Initialize listener with multicast endpoint and optional serial filter."""
        self._multicast_group = multicast_group
        self._multicast_port = multicast_port
        self.serial = serial
        self.relay_source = relay_source
        self.bind_address: str | None = None
        self._ignored_sources: set[str] = set()
        self._buffer: deque[tuple[float, BalancerPacket]] = deque(maxlen=buffer_size)
        self._transport: asyncio.DatagramTransport | None = None
        self._packet_event: asyncio.Event = asyncio.Event()
        self._last_packet_timestamp: float | None = None

    async def start(self) -> None:
        """Open the listening socket and start receiving datagrams."""
        if self._transport is not None:
            return

        if self.relay_source:
            self.bind_address = _local_address_towards(self.relay_source)
            if self.bind_address is None:
                raise OSError(f"No local address routes to the relay {self.relay_source}")

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if self.relay_source:
                # Never all interfaces: only the address that faces the relay accepts its packets.
                sock.bind((self.bind_address, self._multicast_port))
            else:
                sock.bind((self._multicast_group, self._multicast_port))
                # Use fixed-size ip_mreq layout for cross-platform compatibility.
                mreq = struct.pack("=4s4s", socket.inet_aton(self._multicast_group), socket.inet_aton("0.0.0.0"))
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)

            sock.setblocking(False)

            loop = asyncio.get_running_loop()
            transport, _ = await loop.create_datagram_endpoint(
                lambda: _DatagramProtocol(self),
                sock=sock,
            )
        except OSError:
            sock.close()
            raise
        self._transport = transport
        LOGGER.debug(
            "UDP listener started for %s:%s",
            self.bind_address if self.relay_source else self._multicast_group,
            self._multicast_port,
        )

    async def stop(self) -> None:
        """Close the underlying UDP transport."""
        if self._transport is None:
            return
        self._transport.close()
        self._transport = None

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

    def note_ignored_source(self, source: str) -> None:
        """Log the first packet from each source that is not the configured relay, up to a fixed number of sources."""
        if source in self._ignored_sources or len(self._ignored_sources) >= _MAX_LOGGED_IGNORED_SOURCES:
            return
        self._ignored_sources.add(source)
        LOGGER.debug("Ignoring packets from %s; only the relay %s is accepted", source, self.relay_source)

    def push(self, packet: BalancerPacket) -> None:
        """Add a parsed packet to the ring buffer and signal waiters."""
        self._last_packet_timestamp = asyncio.get_running_loop().time()
        self._buffer.append((self._last_packet_timestamp, packet))
        self._packet_event.set()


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
