"""One UDP socket per listening address, shared by every listener that needs it.

The kernel hands a unicast datagram to only one of several sockets bound to the same address and port, so relay
listeners for the same local address cannot each have their own socket. Every listener subscribes here instead, and
each datagram is routed to the subscriptions whose relay source and serial match it. A socket opens with its first
subscription and closes with its last.
"""

import asyncio
import socket
import struct
from typing import TYPE_CHECKING

from custom_components.defa_balancer.api import parse_packet
from custom_components.defa_balancer.const import DOMAIN, LOGGER
from homeassistant.helpers.singleton import singleton
from homeassistant.util.hass_dict import HassKey

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .listeners import UDPBalancerListener

DATA_SHARED_LISTENER: HassKey[SharedBalancerListener] = HassKey(f"{DOMAIN}_shared_listener")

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


@singleton(DATA_SHARED_LISTENER)
def async_get_shared_listener(hass: HomeAssistant) -> SharedBalancerListener:
    """Return the shared listener, creating it on first use.

    A config flow can need it before the integration's async_setup has run.
    """
    return SharedBalancerListener()


class _SharedSocket(asyncio.DatagramProtocol):
    """One bound UDP socket and the subscriptions that receive its datagrams."""

    def __init__(self) -> None:
        self.subscriptions: list[UDPBalancerListener] = []
        self._ignored_sources: set[str] = set()

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport

    def add(self, subscription: UDPBalancerListener) -> None:
        """Route datagrams to *subscription* too, and log ignored sources afresh for the new set of relays."""
        self.subscriptions.append(subscription)
        self._ignored_sources.clear()

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        source = addr[0]
        receivers = [sub for sub in self.subscriptions if sub.relay_source in (None, source)]
        if not receivers:
            self._note_ignored_source(source)
            return
        packet = parse_packet(data)
        if packet is None:
            return
        for subscription in receivers:
            if subscription.serial in (None, packet.serial):
                subscription.push(packet)

    def _note_ignored_source(self, source: str) -> None:
        """Log the first packet from each source no relay subscription accepts, up to a fixed number of sources."""
        if source in self._ignored_sources or len(self._ignored_sources) >= _MAX_LOGGED_IGNORED_SOURCES:
            return
        self._ignored_sources.add(source)
        relays = sorted({sub.relay_source for sub in self.subscriptions if sub.relay_source})
        LOGGER.debug("Ignoring packets from %s; only the relays %s are accepted", source, ", ".join(relays))


class SharedBalancerListener:
    """The sockets of this integration, keyed by the address and port they are bound to."""

    def __init__(self) -> None:
        """Initialize without any open socket."""
        self._sockets: dict[tuple[str, int], _SharedSocket] = {}
        self._lock = asyncio.Lock()

    async def async_subscribe(self, subscription: UDPBalancerListener) -> str:
        """Route matching datagrams to *subscription*, opening its socket if needed; return the bound address.

        Raises OSError when there is no route to the relay or the socket cannot be opened.
        """
        if subscription.relay_source:
            bind_address = _local_address_towards(subscription.relay_source)
            if bind_address is None:
                raise OSError(f"No local address routes to the relay {subscription.relay_source}")
        else:
            bind_address = subscription.multicast_group
        key = (bind_address, subscription.multicast_port)

        async with self._lock:
            shared = self._sockets.get(key)
            if shared is None:
                shared = await self._async_open(
                    bind_address, subscription.multicast_port, join_group=not subscription.relay_source
                )
                self._sockets[key] = shared
            shared.add(subscription)
        return bind_address

    def async_unsubscribe(self, subscription: UDPBalancerListener, bind_address: str) -> None:
        """Stop routing datagrams to *subscription*, and close the socket once nobody else subscribes to it."""
        key = (bind_address, subscription.multicast_port)
        shared = self._sockets[key]
        shared.subscriptions.remove(subscription)
        if not shared.subscriptions:
            shared.transport.close()
            del self._sockets[key]
            LOGGER.debug("UDP listener stopped for %s:%s", *key)

    @staticmethod
    async def _async_open(address: str, port: int, *, join_group: bool) -> _SharedSocket:
        """Bind a socket to *address*, joining it as a multicast group when asked."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            # Relay mode binds one local address, never all interfaces: only the address facing the relay accepts.
            sock.bind((address, port))
            if join_group:
                # Use fixed-size ip_mreq layout for cross-platform compatibility.
                mreq = struct.pack("=4s4s", socket.inet_aton(address), socket.inet_aton("0.0.0.0"))
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
            sock.setblocking(False)

            shared = _SharedSocket()
            await asyncio.get_running_loop().create_datagram_endpoint(lambda: shared, sock=sock)
        except OSError:
            sock.close()
            raise
        LOGGER.debug("UDP listener started for %s:%s", address, port)
        return shared
