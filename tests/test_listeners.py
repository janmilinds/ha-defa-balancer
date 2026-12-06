"""Tests for listener edge cases."""

import asyncio
from unittest.mock import patch

import pytest

from custom_components.defa_balancer.api import BalancerPacket, parse_packet
from custom_components.defa_balancer.coordinator.listeners import MockBalancerListener, UDPBalancerListener
from homeassistant.core import HomeAssistant
from tests.test_constants import FAKE_FIRMWARE, FAKE_SERIAL


def _packet(serial: str = FAKE_SERIAL, l1: float = 1.0, l2: float = 1.0, l3: float = 1.0) -> BalancerPacket:
    """Create a simple packet fixture."""
    return BalancerPacket(serial=serial, l1=l1, l2=l2, l3=l3, firmware=FAKE_FIRMWARE)


@pytest.mark.unit
def test_mock_listener_get_all_serials_unique_order() -> None:
    """Mock listener should return unique serials in insertion order."""
    packets = [_packet("A1"), _packet("B2"), _packet("A1"), _packet("C3")]
    listener = MockBalancerListener(packets)

    assert listener.get_all_serials() == ["A1", "B2", "C3"]


@pytest.mark.unit
async def test_udp_listener_get_all_serials_unique_order(hass: HomeAssistant) -> None:
    """UDP listener should return unique serials in insertion order after pushes."""
    listener = UDPBalancerListener(hass, "234.222.250.1", 57082, serial=None)

    # Push packets with duplicate serials
    listener.push(_packet("A1"))
    listener.push(_packet("B2"))
    listener.push(_packet("A1"))
    listener.push(_packet("C3"))

    assert listener.get_all_serials() == ["A1", "B2", "C3"]


@pytest.mark.unit
async def test_udp_listener_wait_for_packet_timeout_returns_false(hass: HomeAssistant) -> None:
    """wait_for_packet should return False when timeout expires."""
    listener = UDPBalancerListener(hass, "234.222.250.1", 57082, serial=None)

    assert await listener.wait_for_packet(timeout=0.01) is False


@pytest.mark.unit
async def test_udp_listener_wait_for_packet_returns_true_after_push(hass: HomeAssistant) -> None:
    """wait_for_packet should return True when a packet is pushed."""
    listener = UDPBalancerListener(hass, "234.222.250.1", 57082, serial=None)

    asyncio.get_running_loop().call_soon(listener.push, _packet())

    assert await listener.wait_for_packet(timeout=0.2) is True


@pytest.mark.unit
async def test_udp_listener_ring_buffer_respects_maxlen(hass: HomeAssistant) -> None:
    """Listener ring buffer should only keep the latest N packets."""
    listener = UDPBalancerListener(hass, "234.222.250.1", 57082, serial=None, buffer_size=2)

    listener.push(_packet(l1=1.0))
    listener.push(_packet(l1=2.0))
    listener.push(_packet(l1=3.0))

    latest = listener.get_latest()
    assert len(latest) == 2
    assert latest[0].l1 == 2.0
    assert latest[1].l1 == 3.0


@pytest.mark.unit
async def test_udp_listener_get_latest_drops_packets_older_than_max_age(hass: HomeAssistant) -> None:
    """get_latest(max_age) should leave out packets received more than max_age seconds ago."""
    listener = UDPBalancerListener(hass, "234.222.250.1", 57082, serial=None)
    loop = asyncio.get_running_loop()

    with patch.object(loop, "time", return_value=100.0):
        listener.push(_packet(l1=1.0))
    with patch.object(loop, "time", return_value=105.0):
        listener.push(_packet(l1=2.0))
    with patch.object(loop, "time", return_value=120.0):
        latest = listener.get_latest(max_age=15)

    assert [packet.l1 for packet in latest] == [2.0]
    assert len(listener.get_latest()) == 2


@pytest.mark.unit
def test_mock_listener_get_latest_empty_when_older_than_max_age() -> None:
    """MockBalancerListener.get_latest(max_age) returns nothing when its packets are too old."""
    listener = MockBalancerListener([_packet()])

    with patch.object(listener, "get_last_packet_age", return_value=20.0):
        assert listener.get_latest(max_age=15) == []
        assert len(listener.get_latest()) == 1


@pytest.mark.unit
async def test_udp_listener_get_last_packet_age_none_without_packets(hass: HomeAssistant) -> None:
    """get_last_packet_age should return None when no packet has been received."""
    listener = UDPBalancerListener(hass, "234.222.250.1", 57082, serial=None)

    assert listener.get_last_packet_age() is None


@pytest.mark.unit
async def test_udp_listener_get_last_packet_age_after_push(hass: HomeAssistant) -> None:
    """get_last_packet_age should return a non-negative age after push."""
    listener = UDPBalancerListener(hass, "234.222.250.1", 57082, serial=None)
    listener.push(_packet())

    await asyncio.sleep(0)
    age = listener.get_last_packet_age()

    assert age is not None
    assert age >= 0


@pytest.mark.unit
async def test_udp_listener_get_latest_returns_copy(hass: HomeAssistant) -> None:
    """get_latest should return a snapshot copy and not expose internal deque."""
    listener = UDPBalancerListener(hass, "234.222.250.1", 57082, serial=None)
    listener.push(_packet(l1=1.0))

    latest = listener.get_latest()
    latest.append(_packet(l1=99.0))

    assert len(listener.get_latest()) == 1


@pytest.mark.unit
def test_parse_packet_returns_none_for_invalid_data() -> None:
    """parse_packet should return None for data that cannot be decoded."""
    assert parse_packet(b"invalid") is None
    assert parse_packet(b"") is None
    assert parse_packet(b"\x00" * 10) is None


@pytest.mark.unit
async def test_listener_push_buffers_any_packet(hass: HomeAssistant) -> None:
    """push() should unconditionally buffer the given packet."""
    listener = UDPBalancerListener(hass, "234.222.250.1", 57082, serial=FAKE_SERIAL)
    packet = _packet(serial=FAKE_SERIAL)

    listener.push(packet)

    packets = listener.get_latest()
    assert len(packets) == 1
    assert packets[0] is packet


@pytest.mark.unit
async def test_listener_serial_attribute_is_set(hass: HomeAssistant) -> None:
    """Listener should store the serial filter for protocol-level filtering."""
    listener = UDPBalancerListener(hass, "234.222.250.1", 57082, serial=FAKE_SERIAL)
    assert listener.serial == FAKE_SERIAL

    listener_no_filter = UDPBalancerListener(hass, "234.222.250.1", 57082, serial=None)
    assert listener_no_filter.serial is None


@pytest.mark.unit
def test_mock_listener_get_last_packet_age_with_packets() -> None:
    """MockBalancerListener.get_last_packet_age returns 0.0 when packets exist."""
    listener = MockBalancerListener([_packet()])
    assert listener.get_last_packet_age() == 0.0


@pytest.mark.unit
def test_mock_listener_get_last_packet_age_without_packets() -> None:
    """MockBalancerListener.get_last_packet_age returns None when empty."""
    listener = MockBalancerListener()
    assert listener.get_last_packet_age() is None
