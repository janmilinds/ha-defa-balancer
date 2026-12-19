"""Tests for the Bluetooth route: the client, the config flow probe and the listener."""

import asyncio
from collections.abc import Callable, Generator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

from bleak.exc import BleakError
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.defa_balancer.api import (
    DEFABalancerApiClientCommunicationError,
    DEFABalancerBluetoothServicesError,
)
from custom_components.defa_balancer.api.bluetooth import (
    MEASUREMENT_UUID,
    UNLOCK_TOKEN,
    UNLOCK_UUID,
    Currents,
    DEFABalancerBluetoothClient,
    advertised_serial,
    is_balancer_advertisement,
    parse_firmware,
    parse_measurement,
    parse_serial,
    serial_matches,
)
from custom_components.defa_balancer.config_flow_handler.validators import (
    BluetoothBalancer,
    BluetoothProbeResult,
    async_probe_bluetooth,
    async_scan_bluetooth,
)
from custom_components.defa_balancer.const import CONF_BLUETOOTH_ADDRESS, CONF_RELAY_SOURCE, CONF_SERIAL, DOMAIN
from custom_components.defa_balancer.coordinator import BluetoothBalancerListener
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from tests.test_constants import FAKE_DUPLICATE_SERIAL, FAKE_FIRMWARE, FAKE_RELAY_IP, FAKE_SERIAL

FAKE_ADDRESS = "AA:BB:CC:DD:EE:FF"
OTHER_ADDRESS = "11:22:33:44:55:66"

_INIT = "custom_components.defa_balancer"
_API = "custom_components.defa_balancer.api.bluetooth"
_PROBE = "custom_components.defa_balancer.config_flow_handler.validators.bluetooth"
_FLOW = "custom_components.defa_balancer.config_flow_handler.config_flow"
_BT_FLOW = "custom_components.defa_balancer.config_flow_handler.bluetooth_flow"
_LISTENER = "custom_components.defa_balancer.coordinator.bluetooth_listener"


def _measurement(l1_ma: int, l2_ma: int, l3_ma: int) -> bytes:
    return b"".join(value.to_bytes(3, "little") for value in (l1_ma, l2_ma, l3_ma))


def _serial_value(serial: str) -> bytes:
    return f'{{"serialNo":"L4{serial}"}}'.encode() + b"\x00" * 8


class _FakeClient:
    """Stand-in for DEFABalancerBluetoothClient that replays notifications."""

    instances: list[_FakeClient] = []

    def __init__(
        self,
        device: Any,
        *,
        on_disconnect: Callable[[], None] | None = None,
        serial: str = FAKE_SERIAL,
        notifications: int = 2,
        connect_error: bool = False,
        services_error: bool = False,
    ) -> None:
        self.device = device
        self.on_disconnect = on_disconnect
        self.serial = serial
        self.notifications = notifications
        self.connect_error = connect_error
        self.services_error = services_error
        self.connected = False
        self.started = False
        self.disconnected = False
        _FakeClient.instances.append(self)

    async def connect(self, *, max_attempts: int = 4) -> None:
        if self.connect_error:
            raise DEFABalancerApiClientCommunicationError("unreachable")
        if self.services_error:
            raise DEFABalancerBluetoothServicesError("incomplete")
        self.connected = True

    async def read_serial(self) -> bytes:
        return _serial_value(self.serial)

    async def read_firmware(self) -> str:
        return FAKE_FIRMWARE

    async def start_measurements(self, callback: Callable[[Currents], None]) -> None:
        self.started = True
        for _ in range(self.notifications):
            callback((1.0, 2.0, 3.0))

    async def disconnect(self) -> None:
        self.disconnected = True


def _fake_client_factory(**per_address: dict[str, Any]) -> Callable[..., _FakeClient]:
    def _factory(device: Any, **kwargs: Any) -> _FakeClient:
        return _FakeClient(device, **kwargs, **per_address.get(device.address, {}))

    return _factory


def _service_info(address: str, name: str = "DEFA-Balancer", rssi: int = -60) -> SimpleNamespace:
    return SimpleNamespace(
        address=address, name=name, rssi=rssi, manufacturer_data={}, device=SimpleNamespace(address=address, name=name)
    )


@pytest.fixture(autouse=True)
def _reset_fake_clients() -> Generator[None]:
    _FakeClient.instances.clear()
    with (
        patch(f"{_PROBE}.bluetooth.async_last_service_info", return_value=None),
        patch(f"{_BT_FLOW}.bluetooth.async_scanner_count", return_value=1),
        patch(f"{_INIT}.bluetooth.async_address_present", return_value=True),
    ):
        yield


@pytest.mark.unit
def test_parse_measurement_reads_three_uint24_milliamps() -> None:
    """A 9-byte notification is L1, L2, L3 in milliamps; any other size is ignored."""
    assert parse_measurement(bytes.fromhex("a803 00ae 0300 8e07 00".replace(" ", ""))) == (0.936, 0.942, 1.934)
    assert parse_measurement(_measurement(80000, 0, 16_777_215)) == (80.0, 0.0, 16777.215)
    assert parse_measurement(b"\x00" * 8) is None
    assert parse_measurement(b"\x00" * 20) is None


@pytest.mark.unit
def test_parse_firmware_reads_json_or_falls_back_to_text() -> None:
    """The firmware characteristic holds NUL-padded JSON; plain text is passed through."""
    assert parse_firmware(b'{"fwVersion":"4.0.0","dirtyFlag":"C","confirmed":true}\x00\x00') == "4.0.0"
    assert parse_firmware(b"4.0.1\x00") == "4.0.1"


@pytest.mark.unit
def test_serial_matches_finds_the_udp_serial_in_the_bluetooth_value() -> None:
    """The UDP serial is the tail of a longer field, so the Bluetooth value only has to contain it."""
    assert serial_matches(_serial_value(FAKE_SERIAL), FAKE_SERIAL)
    assert not serial_matches(_serial_value(FAKE_DUPLICATE_SERIAL), FAKE_SERIAL)
    assert not serial_matches(_serial_value(FAKE_SERIAL), "")


@pytest.mark.unit
def test_is_balancer_advertisement() -> None:
    """The Balancer's name makes a candidate, and so does DEFA's manufacturer ID when the name was not heard."""
    assert is_balancer_advertisement("DEFA-Balancer", {})
    assert is_balancer_advertisement("AA:BB:CC:DD:EE:FF", {0x027B: b""})
    assert not is_balancer_advertisement("Other", {0x004C: b""})
    assert not is_balancer_advertisement(None, {})


def _bleak_client(*, has_measurement: bool) -> MagicMock:
    client = MagicMock()
    client.is_connected = True
    client.services.get_characteristic.return_value = object() if has_measurement else None
    client.clear_cache = AsyncMock()
    client.disconnect = AsyncMock()
    client.read_gatt_char = AsyncMock()
    client.write_gatt_char = AsyncMock()
    client.start_notify = AsyncMock()
    return client


@pytest.mark.unit
async def test_client_reconnects_without_cache_when_the_first_discovery_is_incomplete() -> None:
    """An incomplete GATT table is answered by reconnecting without Bleak's cache, never by removing the device."""
    incomplete, complete = _bleak_client(has_measurement=False), _bleak_client(has_measurement=True)
    device = SimpleNamespace(address=FAKE_ADDRESS, name="DEFA-Balancer")
    connect = AsyncMock(side_effect=[incomplete, complete])
    with patch(f"{_API}.establish_connection", connect), patch(f"{_API}.SERVICE_DISCOVERY_SETTLE_SECONDS", 0):
        client = DEFABalancerBluetoothClient(device)  # type: ignore[arg-type] - a stand-in BLEDevice
        await client.connect()

    incomplete.clear_cache.assert_not_awaited()
    incomplete.disconnect.assert_awaited_once()
    assert [call.kwargs["use_services_cache"] for call in connect.await_args_list] == [True, False]
    assert client.is_connected


@pytest.mark.unit
async def test_client_treats_undiscovered_services_as_incomplete() -> None:
    """A connection whose service discovery never ran is reconnected like an incomplete one, not raised through."""
    undiscovered, complete = _bleak_client(has_measurement=False), _bleak_client(has_measurement=True)
    type(undiscovered).services = PropertyMock(side_effect=BleakError("Service Discovery has not been performed yet"))
    device = SimpleNamespace(address=FAKE_ADDRESS, name="DEFA-Balancer")
    connect = AsyncMock(side_effect=[undiscovered, complete])
    with patch(f"{_API}.establish_connection", connect), patch(f"{_API}.SERVICE_DISCOVERY_SETTLE_SECONDS", 0):
        client = DEFABalancerBluetoothClient(device)  # type: ignore[arg-type] - a stand-in BLEDevice
        await client.connect()

    undiscovered.disconnect.assert_awaited_once()
    assert client.is_connected


@pytest.mark.unit
async def test_client_gives_up_when_the_measurement_characteristic_stays_missing() -> None:
    """Three incomplete discoveries raise the services error."""
    device = SimpleNamespace(address=FAKE_ADDRESS, name="DEFA-Balancer")
    clients = [_bleak_client(has_measurement=False) for _ in range(3)]
    with (
        patch(f"{_API}.establish_connection", AsyncMock(side_effect=clients)),
        patch(f"{_API}.SERVICE_DISCOVERY_SETTLE_SECONDS", 0),
        pytest.raises(DEFABalancerBluetoothServicesError),
    ):
        await DEFABalancerBluetoothClient(device).connect()  # type: ignore[arg-type] - a stand-in BLEDevice


@pytest.mark.unit
async def test_client_ignores_the_disconnect_of_a_discarded_discovery_connection() -> None:
    """Closing an incomplete discovery's connection is not reported as losing the connection that replaced it."""
    incomplete, complete = _bleak_client(has_measurement=False), _bleak_client(has_measurement=True)
    device = SimpleNamespace(address=FAKE_ADDRESS, name="DEFA-Balancer")
    disconnects: list[None] = []
    connect = AsyncMock(side_effect=[incomplete, complete])
    with patch(f"{_API}.establish_connection", connect), patch(f"{_API}.SERVICE_DISCOVERY_SETTLE_SECONDS", 0):
        client = DEFABalancerBluetoothClient(device, on_disconnect=lambda: disconnects.append(None))  # type: ignore[arg-type] - a stand-in BLEDevice
        await client.connect()

    callback = connect.await_args_list[0].kwargs["disconnected_callback"]
    callback(incomplete)
    assert disconnects == []
    callback(complete)
    assert disconnects == [None]


@pytest.mark.unit
async def test_client_closes_the_discovery_connection_when_cancelled() -> None:
    """Cancelling while an incomplete discovery's connection is held still closes it."""
    incomplete = _bleak_client(has_measurement=False)
    device = SimpleNamespace(address=FAKE_ADDRESS, name="DEFA-Balancer")
    with patch(f"{_API}.establish_connection", AsyncMock(return_value=incomplete)):
        task = asyncio.create_task(DEFABalancerBluetoothClient(device).connect())  # type: ignore[arg-type] - a stand-in BLEDevice
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    incomplete.disconnect.assert_awaited_once()


@pytest.mark.unit
def test_advertised_serial() -> None:
    """The serial is read from the long name Home Assistant learns after a connection."""
    assert advertised_serial("DEFA-Balancer-3540571A0") == "3540571A0"
    assert advertised_serial("DEFA-Balancer-3540571A0\x00") == "3540571A0"
    assert advertised_serial("DEFA-Balancer-L43540571A0") == "3540571A0"
    assert advertised_serial("DEFA-Balancer-123") is None
    assert advertised_serial("DEFA-Balancer") is None
    assert advertised_serial("DEFA-Balancer\x00") is None
    assert advertised_serial(None) is None


@pytest.mark.unit
async def test_client_unlocks_before_subscribing_and_decodes_notifications() -> None:
    """The unlock token is written, then the measurements are subscribed and decoded."""
    bleak = _bleak_client(has_measurement=True)
    device = SimpleNamespace(address=FAKE_ADDRESS, name="DEFA-Balancer")
    received: list[Currents] = []
    with patch(f"{_API}.establish_connection", AsyncMock(return_value=bleak)):
        client = DEFABalancerBluetoothClient(device)  # type: ignore[arg-type] - a stand-in BLEDevice
        await client.connect()
        await client.start_measurements(received.append)

    bleak.write_gatt_char.assert_awaited_once_with(UNLOCK_UUID, UNLOCK_TOKEN, response=True)
    assert bleak.start_notify.await_args.args[0] == MEASUREMENT_UUID
    handler = bleak.start_notify.await_args.args[1]
    handler(None, bytearray(_measurement(1000, 2000, 3000)))
    handler(None, bytearray(b"\x00" * 4))
    assert received == [(1.0, 2.0, 3.0)]


@pytest.mark.unit
async def test_probe_without_any_balancer_in_range(hass: HomeAssistant) -> None:
    """No advertising Balancer is reported as such."""
    with patch(f"{_PROBE}.bluetooth.async_discovered_service_info", return_value=[_service_info(OTHER_ADDRESS, "X")]):
        result = await async_probe_bluetooth(hass, FAKE_SERIAL)

    assert result == BluetoothProbeResult(error="no_bluetooth_device")


@pytest.mark.unit
async def test_probe_skips_another_balancer_and_accepts_the_matching_one(hass: HomeAssistant) -> None:
    """A Balancer with another serial is passed over without writing to it, the matching one is accepted."""
    infos = [_service_info(OTHER_ADDRESS, rssi=-40), _service_info(FAKE_ADDRESS, rssi=-70)]
    factory = _fake_client_factory(**{OTHER_ADDRESS: {"serial": FAKE_DUPLICATE_SERIAL}})
    with (
        patch(f"{_PROBE}.bluetooth.async_discovered_service_info", return_value=infos),
        patch(f"{_PROBE}.DEFABalancerBluetoothClient", side_effect=factory),
    ):
        result = await async_probe_bluetooth(hass, FAKE_SERIAL)

    assert result == BluetoothProbeResult(address=FAKE_ADDRESS)
    other, matching = _FakeClient.instances
    assert not other.started
    assert matching.started
    assert other.disconnected
    assert matching.disconnected


@pytest.mark.unit
@pytest.mark.parametrize(
    ("client_kwargs", "expected"),
    [
        (
            {"serial": FAKE_DUPLICATE_SERIAL},
            BluetoothProbeResult(error="wrong_device", found=FAKE_DUPLICATE_SERIAL),
        ),
        ({"notifications": 0}, BluetoothProbeResult(error="no_bluetooth_data")),
        ({"connect_error": True}, BluetoothProbeResult(error="cannot_connect_bluetooth")),
    ],
    ids=["wrong_serial", "no_data", "cannot_connect"],
)
async def test_probe_failures(
    hass: HomeAssistant, client_kwargs: dict[str, Any], expected: BluetoothProbeResult
) -> None:
    """Each way the only Balancer can fail is reported with its own reason."""
    with (
        patch(f"{_PROBE}.bluetooth.async_discovered_service_info", return_value=[_service_info(FAKE_ADDRESS)]),
        patch(
            f"{_PROBE}.DEFABalancerBluetoothClient", side_effect=_fake_client_factory(**{FAKE_ADDRESS: client_kwargs})
        ),
        patch(f"{_PROBE}.BLUETOOTH_PROBE_TIMEOUT", 0.01),
    ):
        result = await async_probe_bluetooth(hass, FAKE_SERIAL)

    assert result == expected
    assert all(client.disconnected for client in _FakeClient.instances)


@pytest.mark.unit
async def test_probe_skips_a_balancer_named_with_another_serial(hass: HomeAssistant) -> None:
    """A Balancer whose name carries another serial is never connected to; the named match goes first."""
    infos = [
        _service_info(OTHER_ADDRESS, name=f"DEFA-Balancer-{FAKE_DUPLICATE_SERIAL}", rssi=-30),
        _service_info("22:22:22:22:22:22", name="DEFA-Balancer", rssi=-40),
        _service_info(FAKE_ADDRESS, name=f"DEFA-Balancer-{FAKE_SERIAL}", rssi=-90),
    ]
    with (
        patch(f"{_PROBE}.bluetooth.async_discovered_service_info", return_value=infos),
        patch(f"{_PROBE}.DEFABalancerBluetoothClient", side_effect=_fake_client_factory()),
    ):
        result = await async_probe_bluetooth(hass, FAKE_SERIAL)

    assert result == BluetoothProbeResult(address=FAKE_ADDRESS)
    assert [client.device.address for client in _FakeClient.instances] == [FAKE_ADDRESS]


@pytest.mark.unit
async def test_probe_trusts_the_name_when_the_serial_characteristic_differs(hass: HomeAssistant) -> None:
    """A Balancer named with the expected serial is accepted even if its serial characteristic is formatted otherwise."""
    info = _service_info(FAKE_ADDRESS, name=f"DEFA-Balancer-{FAKE_SERIAL}")
    factory = _fake_client_factory(**{FAKE_ADDRESS: {"serial": "unrelated"}})
    with (
        patch(f"{_PROBE}.bluetooth.async_discovered_service_info", return_value=[info]),
        patch(f"{_PROBE}.DEFABalancerBluetoothClient", side_effect=factory),
    ):
        result = await async_probe_bluetooth(hass, FAKE_SERIAL)

    assert result == BluetoothProbeResult(address=FAKE_ADDRESS)


@pytest.mark.unit
async def test_probe_reports_the_own_balancer_failure_over_an_unreachable_neighbour(hass: HomeAssistant) -> None:
    """The failure of the Balancer named with the serial is what the user sees, not the neighbour's."""
    infos = [_service_info(FAKE_ADDRESS, name=f"DEFA-Balancer-{FAKE_SERIAL}"), _service_info(OTHER_ADDRESS)]
    factory = _fake_client_factory(**{FAKE_ADDRESS: {"services_error": True}, OTHER_ADDRESS: {"connect_error": True}})
    with (
        patch(f"{_PROBE}.bluetooth.async_discovered_service_info", return_value=infos),
        patch(f"{_PROBE}.DEFABalancerBluetoothClient", side_effect=factory),
    ):
        result = await async_probe_bluetooth(hass, FAKE_SERIAL)

    assert result == BluetoothProbeResult(error="bluetooth_services_missing")


async def _reconfigure_bluetooth(hass: HomeAssistant, entry: MockConfigEntry) -> dict:
    result = await entry.start_reconfigure_flow(hass)
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "reconfigure_bluetooth"})


@pytest.mark.unit
@pytest.mark.parametrize("slow_probe", [False, True], ids=["immediate", "with_progress"])
async def test_reconfigure_moves_the_entry_onto_bluetooth(
    hass: HomeAssistant, enable_custom_integrations: None, slow_probe: bool
) -> None:
    """A matching Balancer over Bluetooth replaces the relay with its address."""
    hass.config.components.add("bluetooth")
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_SERIAL: FAKE_SERIAL, CONF_RELAY_SOURCE: FAKE_RELAY_IP}, unique_id=FAKE_SERIAL
    )
    entry.add_to_hass(hass)
    release = asyncio.Event()

    async def _probe(_hass: HomeAssistant, serial: str) -> BluetoothProbeResult:
        assert serial == FAKE_SERIAL
        if slow_probe:
            await release.wait()
        return BluetoothProbeResult(address=FAKE_ADDRESS)

    with (
        patch(f"{_BT_FLOW}.async_probe_bluetooth", side_effect=_probe),
        patch.object(hass.config_entries, "async_schedule_reload"),
    ):
        result = await _reconfigure_bluetooth(hass, entry)
        if slow_probe:
            assert result["type"] == FlowResultType.SHOW_PROGRESS
            assert result["progress_action"] == "bluetooth_probing"
            release.set()
            await hass.async_block_till_done()
            result = await hass.config_entries.flow.async_configure(result["flow_id"])

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {CONF_SERIAL: FAKE_SERIAL, CONF_BLUETOOTH_ADDRESS: FAKE_ADDRESS}


@pytest.mark.unit
async def test_reconfigure_bluetooth_aborts_on_another_balancer(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Another serial over Bluetooth aborts without changing the entry."""
    hass.config.components.add("bluetooth")
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_SERIAL: FAKE_SERIAL}, unique_id=FAKE_SERIAL)
    entry.add_to_hass(hass)
    probe = AsyncMock(return_value=BluetoothProbeResult(error="wrong_device", found=FAKE_DUPLICATE_SERIAL))
    with patch(f"{_BT_FLOW}.async_probe_bluetooth", probe):
        result = await _reconfigure_bluetooth(hass, entry)

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert result["description_placeholders"] == {"found": FAKE_DUPLICATE_SERIAL, "expected": FAKE_SERIAL}
    assert entry.data == {CONF_SERIAL: FAKE_SERIAL}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("integration", "scanners"), [(False, 1), (True, 0)], ids=["no_integration", "no_connectable_adapter"]
)
async def test_bluetooth_is_offered_only_where_it_can_connect(
    hass: HomeAssistant, enable_custom_integrations: None, integration: bool, scanners: int
) -> None:
    """Without an adapter or proxy that can connect, neither setup nor reconfigure offers Bluetooth."""
    if integration:
        hass.config.components.add("bluetooth")
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_SERIAL: FAKE_SERIAL}, unique_id=FAKE_SERIAL)
    entry.add_to_hass(hass)
    listener = MagicMock(start=AsyncMock(), stop=AsyncMock(), bind_address=None)

    async def _scan(_self: Any) -> list[str]:
        return []

    with (
        patch(f"{_BT_FLOW}.bluetooth.async_scanner_count", return_value=scanners),
        patch(f"{_FLOW}.UDPBalancerListener", return_value=listener),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan),
    ):
        reconfigure = await entry.start_reconfigure_flow(hass)
        setup = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        while setup["type"] in (FlowResultType.SHOW_PROGRESS, FlowResultType.SHOW_PROGRESS_DONE):
            await asyncio.sleep(0)
            setup = await hass.config_entries.flow.async_configure(setup["flow_id"])

    assert reconfigure["menu_options"] == ["reconfigure_local", "reconfigure_relay"]
    assert setup["step_id"] == "retry"
    assert setup["menu_options"] == ["user", "relay"]


@pytest.mark.unit
async def test_reconfigure_does_not_offer_bluetooth_to_an_entry_already_on_it(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """The entry's own connection holds the Balancer, so probing it again over Bluetooth could only fail."""
    hass.config.components.add("bluetooth")
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_SERIAL: FAKE_SERIAL, CONF_BLUETOOTH_ADDRESS: FAKE_ADDRESS}, unique_id=FAKE_SERIAL
    )
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)

    assert result["menu_options"] == ["reconfigure_local", "reconfigure_relay"]


@pytest.mark.unit
async def test_reconfigure_local_drops_the_bluetooth_address(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Moving back to this network removes the Bluetooth address."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_SERIAL: FAKE_SERIAL, CONF_BLUETOOTH_ADDRESS: FAKE_ADDRESS}, unique_id=FAKE_SERIAL
    )
    entry.add_to_hass(hass)
    listener = MagicMock(start=AsyncMock(), stop=AsyncMock(), bind_address=None)

    async def _scan(_self: Any) -> list[str]:
        await asyncio.sleep(0)
        return [FAKE_SERIAL]

    with (
        patch(f"{_FLOW}.UDPBalancerListener", return_value=listener),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan),
        patch.object(hass.config_entries, "async_schedule_reload"),
    ):
        result = await entry.start_reconfigure_flow(hass)
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "reconfigure_local"}
        )
        while result["type"] in (FlowResultType.SHOW_PROGRESS, FlowResultType.SHOW_PROGRESS_DONE):
            await asyncio.sleep(0)
            result = await hass.config_entries.flow.async_configure(result["flow_id"])

    assert result["reason"] == "reconfigure_successful"
    assert entry.data == {CONF_SERIAL: FAKE_SERIAL}


@pytest.mark.unit
async def test_setup_uses_the_bluetooth_listener(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    """An entry with a Bluetooth address loads with readings from the Bluetooth listener."""
    hass.config.components.add("bluetooth")
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_SERIAL: FAKE_SERIAL, CONF_BLUETOOTH_ADDRESS: FAKE_ADDRESS}, unique_id=FAKE_SERIAL
    )
    entry.add_to_hass(hass)
    with (
        patch(
            f"{_LISTENER}.bluetooth.async_ble_device_from_address", return_value=SimpleNamespace(address=FAKE_ADDRESS)
        ),
        patch(f"{_LISTENER}.DEFABalancerBluetoothClient", side_effect=_fake_client_factory()),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        states = {
            entity.unique_id.removeprefix(f"{entry.entry_id}_"): state.state
            for entity in entities
            if (state := hass.states.get(entity.entity_id)) is not None
        }
        assert entry.state is ConfigEntryState.LOADED
        assert states["l1"] == "1.0"
        assert states["l3"] == "3.0"
        assert states["l2"] == "2.0"
        assert states["connection"] == "bluetooth"
        assert await hass.config_entries.async_unload(entry.entry_id)

    assert _FakeClient.instances[0].disconnected


def _bluetooth_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_SERIAL: FAKE_SERIAL, CONF_BLUETOOTH_ADDRESS: FAKE_ADDRESS}, unique_id=FAKE_SERIAL
    )
    entry.add_to_hass(hass)
    return entry


@pytest.mark.unit
async def test_setup_without_the_bluetooth_integration_raises_an_issue(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A Bluetooth entry retries instead of falling back to UDP, and the issue goes away once Bluetooth is there."""
    entry = _bluetooth_entry(hass)
    issue_id = f"bluetooth_unavailable_{entry.entry_id}"
    with patch(f"{_INIT}.UDPBalancerListener") as udp:
        await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY
    udp.assert_not_called()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_placeholders == {"serial": FAKE_SERIAL}

    hass.config.components.add("bluetooth")
    with patch(f"{_INIT}.bluetooth.async_address_present", return_value=False):
        await hass.config_entries.async_reload(entry.entry_id)

    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.unit
async def test_moving_back_to_the_network_clears_the_bluetooth_issue(
    hass: HomeAssistant, enable_custom_integrations: None, mock_api: Any
) -> None:
    """Reconfiguring the entry onto the network is the issue's other way out."""
    entry = _bluetooth_entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    issue_id = f"bluetooth_unavailable_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None

    hass.config_entries.async_update_entry(entry, data={CONF_SERIAL: FAKE_SERIAL})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.unit
async def test_setup_retries_at_once_when_no_adapter_sees_the_balancer(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Out of range, setup leaves the waiting to Home Assistant's retries instead of holding the first packet wait."""
    hass.config.components.add("bluetooth")
    entry = _bluetooth_entry(hass)
    with (
        patch(f"{_INIT}.bluetooth.async_address_present", return_value=False) as present,
        patch(f"{_INIT}.BluetoothBalancerListener") as listener,
    ):
        await hass.config_entries.async_setup(entry.entry_id)

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.error_reason_translation_key == "bluetooth_out_of_range"
    present.assert_called_once_with(hass, FAKE_ADDRESS, connectable=True)
    listener.assert_not_called()


@pytest.mark.unit
async def test_listener_session_ends_when_the_balancer_falls_silent(hass: HomeAssistant) -> None:
    """A connection that stops delivering measurements is closed so the loop can reconnect."""
    entry = MockConfigEntry(domain=DOMAIN, data={}, unique_id=FAKE_SERIAL)
    listener = BluetoothBalancerListener(hass, entry, FAKE_ADDRESS, FAKE_SERIAL)
    with (
        patch(
            f"{_LISTENER}.bluetooth.async_ble_device_from_address", return_value=SimpleNamespace(address=FAKE_ADDRESS)
        ),
        patch(
            f"{_LISTENER}.DEFABalancerBluetoothClient",
            side_effect=_fake_client_factory(**{FAKE_ADDRESS: {"notifications": 0}}),
        ),
        patch(f"{_LISTENER}.SILENCE_TIMEOUT_SECONDS", 0.01),
        pytest.raises(DEFABalancerApiClientCommunicationError, match="No measurement"),
    ):
        await listener._async_session()

    assert _FakeClient.instances[0].disconnected


@pytest.mark.unit
async def test_listener_session_fails_when_the_balancer_is_out_of_range(hass: HomeAssistant) -> None:
    """No connectable adapter or proxy sees the Balancer: the session fails without connecting."""
    entry = MockConfigEntry(domain=DOMAIN, data={}, unique_id=FAKE_SERIAL)
    listener = BluetoothBalancerListener(hass, entry, FAKE_ADDRESS, FAKE_SERIAL)
    with (
        patch(f"{_LISTENER}.bluetooth.async_ble_device_from_address", return_value=None),
        pytest.raises(DEFABalancerApiClientCommunicationError),
    ):
        await listener._async_session()

    assert not _FakeClient.instances


@pytest.mark.unit
def test_parse_serial_keeps_the_udp_form() -> None:
    """The serial characteristic's value loses its prefix like the UDP packet's field does."""
    assert parse_serial(_serial_value(FAKE_SERIAL)) == FAKE_SERIAL
    assert parse_serial(b'{"serialNo":"3540571A0"}\x00') == "3540571A0"
    assert parse_serial(b"not json\x00") is None
    assert parse_serial(b'{"serialNo":"123"}\x00') is None


@pytest.mark.unit
async def test_scan_lists_named_balancers_without_connecting_and_reads_the_others(hass: HomeAssistant) -> None:
    """A name carrying the serial is enough; an unnamed Balancer is connected to and identified, never written to."""
    infos = [
        _service_info(OTHER_ADDRESS, name=f"DEFA-Balancer-{FAKE_DUPLICATE_SERIAL}", rssi=-40),
        _service_info(FAKE_ADDRESS, rssi=-60),
    ]
    with (
        patch(f"{_PROBE}.bluetooth.async_discovered_service_info", return_value=infos),
        patch(f"{_PROBE}.DEFABalancerBluetoothClient", side_effect=_fake_client_factory()),
    ):
        result = await async_scan_bluetooth(hass)

    assert result == [
        BluetoothBalancer(OTHER_ADDRESS, FAKE_DUPLICATE_SERIAL),
        BluetoothBalancer(FAKE_ADDRESS, FAKE_SERIAL),
    ]
    (client,) = _FakeClient.instances
    assert client.device.address == FAKE_ADDRESS
    assert not client.started
    assert client.disconnected


@pytest.mark.unit
async def test_scan_prefers_the_name_learned_on_connecting_over_the_serial_characteristic(hass: HomeAssistant) -> None:
    """A DEFA-Balancer-<serial> name learned on connecting wins over the serial number characteristic."""
    factory = _fake_client_factory(**{FAKE_ADDRESS: {"serial": "unrelated"}})
    learned = SimpleNamespace(name=f"DEFA-Balancer-{FAKE_SERIAL}\x00")
    with (
        patch(f"{_PROBE}.bluetooth.async_discovered_service_info", return_value=[_service_info(FAKE_ADDRESS)]),
        patch(f"{_PROBE}.bluetooth.async_last_service_info", return_value=learned),
        patch(f"{_PROBE}.DEFABalancerBluetoothClient", side_effect=factory),
    ):
        result = await async_scan_bluetooth(hass)

    assert result == [BluetoothBalancer(FAKE_ADDRESS, FAKE_SERIAL)]


@pytest.mark.unit
@pytest.mark.parametrize("infos", [[], [_service_info(FAKE_ADDRESS)]], ids=["nothing_advertising", "unreachable"])
async def test_scan_finds_nothing_without_a_readable_balancer(
    hass: HomeAssistant, infos: list[SimpleNamespace]
) -> None:
    """No Balancer in range, or none that could be read, gives an empty list."""
    factory = _fake_client_factory(**{FAKE_ADDRESS: {"connect_error": True}})
    with (
        patch(f"{_PROBE}.bluetooth.async_discovered_service_info", return_value=infos),
        patch(f"{_PROBE}.DEFABalancerBluetoothClient", side_effect=factory),
    ):
        result = await async_scan_bluetooth(hass)

    assert result == []


async def _to_bluetooth_scan(hass: HomeAssistant) -> dict:
    """Start setup, find nothing on this network, and choose Bluetooth from the menu."""
    listener = MagicMock(start=AsyncMock(), stop=AsyncMock(), bind_address=None)

    async def _scan(_self: Any) -> list[str]:
        await asyncio.sleep(0)
        return []

    with (
        patch(f"{_FLOW}.UDPBalancerListener", return_value=listener),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        while result["type"] in (FlowResultType.SHOW_PROGRESS, FlowResultType.SHOW_PROGRESS_DONE):
            await asyncio.sleep(0)
            result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["step_id"] == "retry"
    assert "bluetooth_scan" in result["menu_options"]
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "bluetooth_scan"})


@pytest.mark.unit
async def test_setup_over_bluetooth_creates_the_chosen_balancer(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Configured Balancers are left out of the choice; the chosen one is verified and set up over Bluetooth."""
    hass.config.components.add("bluetooth")
    MockConfigEntry(domain=DOMAIN, data={CONF_SERIAL: "999999999"}, unique_id="999999999").add_to_hass(hass)
    scan = AsyncMock(
        return_value=[
            BluetoothBalancer(OTHER_ADDRESS, "999999999"),
            BluetoothBalancer(FAKE_ADDRESS, FAKE_SERIAL),
            BluetoothBalancer("22:22:22:22:22:22", FAKE_DUPLICATE_SERIAL),
        ]
    )
    verify = AsyncMock(return_value=BluetoothProbeResult(address=FAKE_ADDRESS))
    with (
        patch(f"{_BT_FLOW}.async_scan_bluetooth", scan),
        patch(f"{_BT_FLOW}.async_verify_bluetooth", verify),
        patch("custom_components.defa_balancer.async_setup_entry", AsyncMock(return_value=True)),
    ):
        result = await _to_bluetooth_scan(hass)
        assert result["step_id"] == "bluetooth_select"
        options = result["data_schema"].schema[CONF_SERIAL].config["options"]
        assert [option["value"] for option in options] == [FAKE_SERIAL, FAKE_DUPLICATE_SERIAL]
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SERIAL: FAKE_SERIAL})

    assert verify.await_args.args[1] == BluetoothBalancer(FAKE_ADDRESS, FAKE_SERIAL)
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == FAKE_SERIAL
    assert result["data"][CONF_BLUETOOTH_ADDRESS] == FAKE_ADDRESS
    assert result["data"][CONF_SERIAL] == FAKE_SERIAL


@pytest.mark.unit
async def test_setup_over_bluetooth_offers_the_menu_again_when_nothing_is_found(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Nothing identified over Bluetooth leads to a menu to search again, scan the network or use a relay."""
    hass.config.components.add("bluetooth")
    with patch(f"{_BT_FLOW}.async_scan_bluetooth", AsyncMock(return_value=[])):
        result = await _to_bluetooth_scan(hass)

    assert result["type"] == FlowResultType.MENU
    assert result["step_id"] == "bluetooth_failed"
    assert result["menu_options"] == ["bluetooth_scan", "user", "relay"]


@pytest.mark.unit
async def test_setup_over_bluetooth_with_only_configured_balancers(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Only configured Balancers within range leads to the already configured menu."""
    hass.config.components.add("bluetooth")
    MockConfigEntry(domain=DOMAIN, data={CONF_SERIAL: FAKE_SERIAL}, unique_id=FAKE_SERIAL).add_to_hass(hass)
    found = [BluetoothBalancer(FAKE_ADDRESS, FAKE_SERIAL)]
    with patch(f"{_BT_FLOW}.async_scan_bluetooth", AsyncMock(return_value=found)):
        result = await _to_bluetooth_scan(hass)

    assert result["step_id"] == "already_configured"


@pytest.mark.unit
async def test_setup_over_bluetooth_aborts_when_no_data_arrives(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A chosen Balancer that sends no measurements aborts without creating an entry, after showing progress."""
    hass.config.components.add("bluetooth")
    release = asyncio.Event()

    async def _verify(_hass: HomeAssistant, _balancer: BluetoothBalancer) -> BluetoothProbeResult:
        await release.wait()
        return BluetoothProbeResult(error="no_bluetooth_data")

    found = [BluetoothBalancer(FAKE_ADDRESS, FAKE_SERIAL)]
    with (
        patch(f"{_BT_FLOW}.async_scan_bluetooth", AsyncMock(return_value=found)),
        patch(f"{_BT_FLOW}.async_verify_bluetooth", side_effect=_verify),
    ):
        result = await _to_bluetooth_scan(hass)
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SERIAL: FAKE_SERIAL})
        assert result["type"] == FlowResultType.SHOW_PROGRESS
        assert result["progress_action"] == "bluetooth_probing"
        release.set()
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "no_bluetooth_data"
    assert not hass.config_entries.async_entries(DOMAIN)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("data", "connection"),
    [({}, "multicast"), ({CONF_RELAY_SOURCE: FAKE_RELAY_IP}, "relay")],
    ids=["multicast", "relay"],
)
async def test_udp_routes_show_their_connection(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    mock_api: Any,
    data: dict[str, str],
    connection: str,
) -> None:
    """A UDP entry names its route in the connection sensor."""
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_SERIAL: FAKE_SERIAL, **data}, unique_id=FAKE_SERIAL)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    connection_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_connection")
    assert connection_id is not None
    assert hass.states.get(connection_id).state == connection  # type: ignore[union-attr]
