"""Build raw Balancer datagrams for tests."""

from tests.test_constants import DEFAULT_MOCK_L1, DEFAULT_MOCK_L2, DEFAULT_MOCK_L3, FAKE_FIRMWARE, FAKE_SERIAL


def build_packet_bytes(
    *,
    serial: str = FAKE_SERIAL,
    serial_prefix: str = "L4",
    l1_ma: int = round(DEFAULT_MOCK_L1 * 1000),
    l2_ma: int = round(DEFAULT_MOCK_L2 * 1000),
    l3_ma: int = round(DEFAULT_MOCK_L3 * 1000),
    firmware: str = FAKE_FIRMWARE,
) -> bytes:
    """Build a synthetic 54-byte DEFA-like packet with safe test data."""
    packet = bytearray(54)
    packet[0:11] = f"{serial_prefix}{serial}".encode("ascii")[:11].ljust(11, b"\x00")
    packet[19] = 0x41
    packet[20:22] = int(l1_ma).to_bytes(2, "little")
    packet[23:26] = int(l2_ma).to_bytes(3, "little")
    packet[26:29] = int(l3_ma).to_bytes(3, "little")
    packet[33:38] = firmware.encode("ascii")[:5].ljust(5, b"\x00")
    return bytes(packet)
