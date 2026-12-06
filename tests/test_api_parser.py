"""Tests for DEFA Balancer packet parsing."""

import pytest

from custom_components.defa_balancer.api import parse_packet
from tests.packets import build_packet_bytes
from tests.test_constants import FAKE_FIRMWARE, FAKE_SERIAL


@pytest.mark.unit
def test_parse_packet_valid() -> None:
    """Test parsing a valid 54-byte DEFA packet."""
    packet_data = build_packet_bytes(l1_ma=1211, l2_ma=801, l3_ma=780)

    packet = parse_packet(packet_data)

    assert packet is not None
    assert packet.serial == FAKE_SERIAL
    assert packet.l1 == pytest.approx(1.211, abs=0.01)  # ~1.2 A (not 46 A)
    assert packet.l2 == pytest.approx(0.801, abs=0.01)  # ~0.8 A
    assert packet.l3 == pytest.approx(0.780, abs=0.01)  # ~0.78 A
    assert packet.firmware == FAKE_FIRMWARE


@pytest.mark.unit
def test_parse_packet_different_currents() -> None:
    """Test packet with varying L1/L2/L3 currents."""
    packet_data = build_packet_bytes(l1_ma=2500, l2_ma=1600, l3_ma=900)

    packet = parse_packet(packet_data)
    assert packet is not None
    # Verify all three phases are extracted
    assert packet.l1 > 0
    assert packet.l2 > 0
    assert packet.l3 > 0
    # All should be A roughly the same magnitude (single-phase-like distribution)
    assert packet.l1 < 30
    assert packet.l2 < 30
    assert packet.l3 < 30


@pytest.mark.unit
def test_parse_packet_firmware_extraction() -> None:
    """Test firmware version is correctly extracted."""
    packet_data = build_packet_bytes(firmware=FAKE_FIRMWARE)

    packet = parse_packet(packet_data)
    assert packet is not None
    assert packet.firmware == FAKE_FIRMWARE


@pytest.mark.unit
def test_parse_packet_serial_extraction() -> None:
    """Test serial number is correctly extracted."""
    packet_data = build_packet_bytes(serial=FAKE_SERIAL)

    packet = parse_packet(packet_data)
    assert packet is not None
    assert packet.serial == FAKE_SERIAL


@pytest.mark.unit
def test_parse_packet_serial_extraction_without_prefix() -> None:
    """Test serial parsing also works when serial field has no prefix."""
    packet_data = build_packet_bytes(serial=FAKE_SERIAL, serial_prefix="")

    packet = parse_packet(packet_data)
    assert packet is not None
    assert packet.serial == FAKE_SERIAL


@pytest.mark.unit
def test_parse_packet_invalid_length() -> None:
    """Test parsing with invalid packet length returns None."""
    short_data = build_packet_bytes()[:11]  # Too short

    packet = parse_packet(short_data)
    assert packet is None


@pytest.mark.unit
def test_parse_packet_empty() -> None:
    """Test parsing empty data returns None."""
    packet = parse_packet(b"")
    assert packet is None
