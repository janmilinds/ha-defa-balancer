"""Tests for the shared UDP socket and the routing of its datagrams to listeners."""

import asyncio
from collections.abc import AsyncGenerator
import logging
import socket
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from custom_components.defa_balancer.coordinator.listeners import UDPBalancerListener
from custom_components.defa_balancer.coordinator.shared_listener import (
    _local_address_towards,
    _SharedSocket,
    async_get_shared_listener,
)
from homeassistant.core import HomeAssistant
from tests.test_constants import FAKE_FIRMWARE, FAKE_LISTEN_IP, FAKE_RELAY_IP, FAKE_SERIAL

_SHARED = "custom_components.defa_balancer.coordinator.shared_listener"
_GROUP = "234.222.250.1"
_PORT = 57082
_OTHER_SERIAL = "F0E1D2C3B"
_OTHER_RELAY_IP = "192.168.50.20"


def build_packet_bytes(
    *,
    serial: str = FAKE_SERIAL,
    l1_ma: int = 8500,
    l2_ma: int = 7200,
    l3_ma: int = 6900,
    firmware: str = FAKE_FIRMWARE,
) -> bytes:
    """Build a parsable 54-byte DEFA-like UDP payload."""
    packet = bytearray(54)
    packet[0:11] = f"L4{serial}".encode("ascii")[:11].ljust(11, b"\x00")
    packet[19] = 0x41
    packet[20:22] = int(l1_ma).to_bytes(2, "little")
    packet[23:26] = int(l2_ma).to_bytes(3, "little")
    packet[26:29] = int(l3_ma).to_bytes(3, "little")
    packet[33:38] = firmware.encode("ascii")[:5].ljust(5, b"\x00")
    return bytes(packet)


def _listener(hass: HomeAssistant, serial: str | None = FAKE_SERIAL, relay: str | None = None) -> UDPBalancerListener:
    """Return a listener on the default endpoint."""
    return UDPBalancerListener(hass, _GROUP, _PORT, serial=serial, relay_source=relay)


@pytest.fixture
async def mock_socket() -> AsyncGenerator[dict[str, Any]]:
    """Replace socket creation, the route lookup and the datagram endpoint with mocks."""
    sockets: list[MagicMock] = []
    transports: list[MagicMock] = []

    def _socket(*_args: Any) -> MagicMock:
        sockets.append(MagicMock())
        return sockets[-1]

    async def _endpoint(factory: Any, sock: Any) -> tuple[MagicMock, Any]:
        transports.append(MagicMock())
        return transports[-1], factory()

    loop = asyncio.get_running_loop()
    with (
        patch(f"{_SHARED}.socket.socket", side_effect=_socket),
        patch(f"{_SHARED}._local_address_towards", return_value=FAKE_LISTEN_IP) as local_address,
        patch.object(loop, "create_datagram_endpoint", side_effect=_endpoint) as endpoint,
    ):
        yield {"sockets": sockets, "transports": transports, "local_address": local_address, "endpoint": endpoint}


@pytest.mark.unit
async def test_get_shared_listener_returns_one_instance(hass: HomeAssistant) -> None:
    """Every caller gets the same shared listener."""
    assert async_get_shared_listener(hass) is async_get_shared_listener(hass)


@pytest.mark.unit
async def test_multicast_binds_to_group_and_joins_it(hass: HomeAssistant, mock_socket: dict[str, Any]) -> None:
    """A multicast listener binds the group address, so unicast datagrams are not accepted, and joins the group."""
    listener = _listener(hass)

    await listener.start()

    sock = mock_socket["sockets"][0]
    sock.bind.assert_called_once_with((_GROUP, _PORT))
    assert any(call.args[1] == socket.IP_ADD_MEMBERSHIP for call in sock.setsockopt.call_args_list)
    assert listener.bind_address == _GROUP
    await listener.stop()


@pytest.mark.unit
async def test_relay_binds_to_local_address_without_joining(hass: HomeAssistant, mock_socket: dict[str, Any]) -> None:
    """A relay listener binds the one local address that routes to the relay, never all interfaces."""
    listener = _listener(hass, relay=FAKE_RELAY_IP)

    await listener.start()

    mock_socket["local_address"].assert_called_once_with(FAKE_RELAY_IP)
    sock = mock_socket["sockets"][0]
    sock.bind.assert_called_once_with((FAKE_LISTEN_IP, _PORT))
    assert all(call.args[1] != socket.IP_ADD_MEMBERSHIP for call in sock.setsockopt.call_args_list)
    assert listener.bind_address == FAKE_LISTEN_IP
    await listener.stop()


@pytest.mark.unit
async def test_relay_without_route_raises_before_opening(hass: HomeAssistant, mock_socket: dict[str, Any]) -> None:
    """No route to the relay raises OSError and opens no socket."""
    mock_socket["local_address"].return_value = None

    with pytest.raises(OSError, match=FAKE_RELAY_IP):
        await _listener(hass, relay=FAKE_RELAY_IP).start()

    assert mock_socket["sockets"] == []


@pytest.mark.unit
async def test_listeners_share_one_socket_until_the_last_stops(
    hass: HomeAssistant, mock_socket: dict[str, Any]
) -> None:
    """Two relay listeners on one local address share a socket; it closes only when both have stopped."""
    first = _listener(hass, relay=FAKE_RELAY_IP)
    second = _listener(hass, serial=_OTHER_SERIAL, relay=_OTHER_RELAY_IP)

    await first.start()
    await second.start()
    assert len(mock_socket["sockets"]) == 1
    transport = mock_socket["transports"][0]

    await first.stop()
    transport.close.assert_not_called()

    await second.stop()
    transport.close.assert_called_once()


@pytest.mark.unit
async def test_socket_reopens_after_the_last_listener_stopped(hass: HomeAssistant, mock_socket: dict[str, Any]) -> None:
    """A listener that starts after the socket closed opens a new one."""
    listener = _listener(hass)
    await listener.start()
    await listener.stop()

    await listener.start()

    assert len(mock_socket["sockets"]) == 2
    await listener.stop()


@pytest.mark.unit
async def test_multicast_and_relay_use_separate_sockets(hass: HomeAssistant, mock_socket: dict[str, Any]) -> None:
    """The multicast group and a relay's local address are different sockets."""
    multicast = _listener(hass)
    relay = _listener(hass, serial=_OTHER_SERIAL, relay=FAKE_RELAY_IP)

    await multicast.start()
    await relay.start()

    assert [sock.bind.call_args.args[0] for sock in mock_socket["sockets"]] == [
        (_GROUP, _PORT),
        (FAKE_LISTEN_IP, _PORT),
    ]
    await multicast.stop()
    await relay.stop()


@pytest.mark.unit
async def test_start_and_stop_are_idempotent(hass: HomeAssistant, mock_socket: dict[str, Any]) -> None:
    """A second start subscribes nothing more, and stop without start does nothing."""
    listener = _listener(hass)
    await listener.stop()

    await listener.start()
    await listener.start()
    assert len(mock_socket["sockets"]) == 1

    await listener.stop()
    await listener.stop()
    mock_socket["transports"][0].close.assert_called_once()


@pytest.mark.unit
async def test_concurrent_starts_open_one_socket(hass: HomeAssistant, mock_socket: dict[str, Any]) -> None:
    """Listeners starting at the same time do not each open the socket."""
    listeners = [_listener(hass, serial=f"SERIAL{index}") for index in range(3)]

    await asyncio.gather(*(listener.start() for listener in listeners))

    assert len(mock_socket["sockets"]) == 1
    for listener in listeners:
        await listener.stop()


@pytest.mark.unit
@pytest.mark.parametrize("failing_step", ["bind", "join_group", "endpoint"])
async def test_open_failure_closes_socket_and_keeps_nothing(
    hass: HomeAssistant, mock_socket: dict[str, Any], failing_step: str
) -> None:
    """A failing socket call closes the socket and re-raises, and the next start tries again."""
    error = OSError(19, "No such device")
    failing_socket = MagicMock()
    if failing_step == "bind":
        failing_socket.bind.side_effect = error
    elif failing_step == "join_group":

        def _setsockopt(level: int, option: int, value: object) -> None:
            if option == socket.IP_ADD_MEMBERSHIP:
                raise error

        failing_socket.setsockopt.side_effect = _setsockopt
    elif failing_step == "endpoint":
        mock_socket["endpoint"].side_effect = error
    listener = _listener(hass)

    with patch(f"{_SHARED}.socket.socket", return_value=failing_socket), pytest.raises(OSError, match="No such device"):
        await listener.start()

    failing_socket.close.assert_called_once()
    assert listener.bind_address is None
    mock_socket["endpoint"].side_effect = None
    mock_socket["endpoint"].return_value = (MagicMock(), None)
    await listener.start()
    assert len(mock_socket["sockets"]) == 1
    await listener.stop()


@pytest.mark.unit
async def test_routes_by_serial_and_relay_source(hass: HomeAssistant) -> None:
    """Each listener gets only the packets of its relay and its serial; a scan gets every serial of its relay."""
    shared = _SharedSocket()
    first = _listener(hass, relay=FAKE_RELAY_IP)
    second = _listener(hass, serial=_OTHER_SERIAL, relay=FAKE_RELAY_IP)
    other_relay = _listener(hass, relay=_OTHER_RELAY_IP)
    scan = _listener(hass, serial=None, relay=FAKE_RELAY_IP)
    shared.subscriptions.extend([first, second, other_relay, scan])

    shared.datagram_received(build_packet_bytes(serial=FAKE_SERIAL), (FAKE_RELAY_IP, _PORT))
    shared.datagram_received(build_packet_bytes(serial=_OTHER_SERIAL), (FAKE_RELAY_IP, _PORT))

    assert [packet.serial for packet in first.get_latest()] == [FAKE_SERIAL]
    assert [packet.serial for packet in second.get_latest()] == [_OTHER_SERIAL]
    assert other_relay.get_latest() == []
    assert scan.get_all_serials() == [FAKE_SERIAL, _OTHER_SERIAL]


@pytest.mark.unit
async def test_multicast_listeners_accept_any_source(hass: HomeAssistant) -> None:
    """Without a relay, the source address does not matter."""
    shared = _SharedSocket()
    listener = _listener(hass)
    shared.subscriptions.append(listener)

    shared.datagram_received(build_packet_bytes(), ("192.168.1.77", _PORT))

    assert len(listener.get_latest()) == 1


@pytest.mark.unit
async def test_unknown_source_is_logged_once(hass: HomeAssistant, caplog: pytest.LogCaptureFixture) -> None:
    """A source no relay listener accepts is dropped and logged once."""
    shared = _SharedSocket()
    listener = _listener(hass, relay=FAKE_RELAY_IP)
    shared.subscriptions.append(listener)

    with caplog.at_level(logging.DEBUG, logger="custom_components.defa_balancer"):
        shared.datagram_received(build_packet_bytes(), ("192.168.40.99", _PORT))
        shared.datagram_received(build_packet_bytes(), ("192.168.40.99", _PORT))

    assert listener.get_latest() == []
    assert sum("192.168.40.99" in record.getMessage() for record in caplog.records) == 1


@pytest.mark.unit
async def test_unparsable_datagram_is_dropped(hass: HomeAssistant) -> None:
    """Data that does not parse as a packet reaches no listener."""
    shared = _SharedSocket()
    listener = _listener(hass, serial=None)
    shared.subscriptions.append(listener)

    shared.datagram_received(b"garbage", ("127.0.0.1", 9999))

    assert listener.get_latest() == []


@pytest.mark.unit
@pytest.mark.parametrize(
    ("connect_error", "expected"), [(None, FAKE_LISTEN_IP), (OSError(101, "Network is unreachable"), None)]
)
def test_local_address_towards_uses_the_routed_source(connect_error: OSError | None, expected: str | None) -> None:
    """The local address is the one the route to the relay uses, or None without a route."""
    probe = MagicMock()
    probe.__enter__.return_value = probe
    probe.connect.side_effect = connect_error
    probe.getsockname.return_value = (FAKE_LISTEN_IP, 40000)
    with patch(f"{_SHARED}.socket.socket", return_value=probe):
        assert _local_address_towards(FAKE_RELAY_IP) == expected


def _free_udp_port(address: str) -> int:
    """Return a UDP port that is free on *address* right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as temp_sock:
        temp_sock.bind((address, 0))
        return temp_sock.getsockname()[1]


@pytest.mark.integration
@pytest.mark.enable_socket
async def test_two_relay_listeners_on_one_address_both_receive(hass: HomeAssistant, socket_enabled: None) -> None:
    """Two Balancers behind one relay both get their packets — with a socket each, the kernel fed only one."""
    del socket_enabled
    port = _free_udp_port("127.0.0.1")
    first = UDPBalancerListener(hass, _GROUP, port, serial=FAKE_SERIAL, relay_source="127.0.0.1")
    second = UDPBalancerListener(hass, _GROUP, port, serial=_OTHER_SERIAL, relay_source="127.0.0.1")
    await first.start()
    await second.start()

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sender:
            sender.bind(("127.0.0.1", 0))
            sender.sendto(build_packet_bytes(serial=FAKE_SERIAL), ("127.0.0.1", port))
            sender.sendto(build_packet_bytes(serial=_OTHER_SERIAL), ("127.0.0.1", port))

            assert await first.wait_for_packet(timeout=1.0)
            assert await second.wait_for_packet(timeout=1.0)

        assert [packet.serial for packet in first.get_latest()] == [FAKE_SERIAL]
        assert [packet.serial for packet in second.get_latest()] == [_OTHER_SERIAL]
    finally:
        await first.stop()
        await second.stop()


@pytest.mark.integration
@pytest.mark.enable_socket
async def test_listener_receives_real_multicast_packet(hass: HomeAssistant, socket_enabled: None) -> None:
    """A multicast listener receives and parses a real UDP multicast datagram."""
    del socket_enabled
    multicast_group = "239.255.0.10"
    multicast_port = _free_udp_port(multicast_group)

    listener = UDPBalancerListener(hass, multicast_group, multicast_port, serial=FAKE_SERIAL)
    try:
        await listener.start()
    except OSError:
        pytest.skip("Multicast not available in this environment")

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sender:
            sender.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
            sender.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
            sender.sendto(build_packet_bytes(), (multicast_group, multicast_port))

            if not await listener.wait_for_packet(timeout=1.0):
                pytest.skip("Multicast datagram not received; environment likely blocks multicast traffic")

        packets = listener.get_latest()
        assert len(packets) == 1
        assert packets[0].serial == FAKE_SERIAL
        assert packets[0].l1 == pytest.approx(8.5, abs=0.001)
        assert packets[0].l2 == pytest.approx(7.2, abs=0.001)
        assert packets[0].l3 == pytest.approx(6.9, abs=0.001)
        assert packets[0].firmware == FAKE_FIRMWARE
    finally:
        await listener.stop()
