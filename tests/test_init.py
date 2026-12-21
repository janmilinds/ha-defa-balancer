"""Tests for DEFA Balancer integration setup lifecycle."""

import asyncio
import contextlib
from datetime import timedelta
import socket
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.defa_balancer import (
    CONF_MULTICAST_GROUP,
    CONF_MULTICAST_PORT,
    CONF_SERIAL,
    CONF_UPDATE_INTERVAL,
    DEFAULT_MULTICAST_GROUP,
    DEFAULT_MULTICAST_PORT,
    DEFAULT_UPDATE_INTERVAL_SECONDS,
    DOMAIN,
    async_setup,
    async_setup_entry,
    async_unload_entry,
)
from custom_components.defa_balancer.api import BalancerPacket
from custom_components.defa_balancer.const import CONF_RELAY_SOURCE, ISSUE_ID_DEVICE_UNREACHABLE_PREFIX
from custom_components.defa_balancer.coordinator import MockBalancerListener
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import device_registry as dr, entity_registry as er, issue_registry as ir
from homeassistant.util.dt import utcnow
from tests.packets import build_packet_bytes
from tests.test_constants import FAKE_DUPLICATE_SERIAL, FAKE_RELAY_IP, FAKE_SERIAL


def _mock_entry() -> MockConfigEntry:
    """Create a config entry for tests."""
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_MULTICAST_GROUP: DEFAULT_MULTICAST_GROUP,
            CONF_MULTICAST_PORT: DEFAULT_MULTICAST_PORT,
            CONF_SERIAL: FAKE_SERIAL,
            CONF_UPDATE_INTERVAL: DEFAULT_UPDATE_INTERVAL_SECONDS,
        },
        entry_id="entry_test",
    )


class _FakeUDPListener(MockBalancerListener):
    """Minimal listener used for integration-style setup tests."""

    def __init__(self, packets: list[BalancerPacket]) -> None:
        super().__init__(packets)
        self.packet_age = 0.0
        self.start = AsyncMock()
        self.stop = AsyncMock()
        self.wait_for_packet = AsyncMock(return_value=True)
        self.first_packet_timeout = 5.0

    def get_last_packet_age(self) -> float | None:
        """Return the age set by the test, or None without packets."""
        if not self._packets:
            return None
        return self.packet_age


@pytest.mark.unit
async def test_async_setup_returns_true(hass: HomeAssistant) -> None:
    """Test config-entry-only async_setup returns True."""
    assert await async_setup(hass, {}) is True


@pytest.mark.unit
async def test_async_setup_deletes_issues_of_removed_entries(hass: HomeAssistant) -> None:
    """Startup should delete device unreachable issues whose entry was removed before the fix."""
    entry = _mock_entry()
    entry.add_to_hass(hass)
    kept_issue_id = f"{ISSUE_ID_DEVICE_UNREACHABLE_PREFIX}_{entry.entry_id}"
    orphaned_issue_id = f"{ISSUE_ID_DEVICE_UNREACHABLE_PREFIX}_removed_entry"
    other_issue_id = "some_other_issue"
    for issue_id in (kept_issue_id, orphaned_issue_id, other_issue_id):
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.ERROR,
            translation_key="device_unreachable",
        )

    assert await async_setup(hass, {}) is True

    issue_registry = ir.async_get(hass)
    assert issue_registry.async_get_issue(DOMAIN, orphaned_issue_id) is None
    assert issue_registry.async_get_issue(DOMAIN, kept_issue_id) is not None
    assert issue_registry.async_get_issue(DOMAIN, other_issue_id) is not None


@pytest.mark.unit
@pytest.mark.parametrize("relay", [None, FAKE_RELAY_IP], ids=["multicast", "relay"])
async def test_async_setup_entry_success(hass: HomeAssistant, relay: str | None) -> None:
    """Test async_setup_entry creates runtime data and forwards platforms, listening through the relay if set."""
    data = dict(_mock_entry().data)
    if relay:
        data[CONF_RELAY_SOURCE] = relay
    entry = MockConfigEntry(domain=DOMAIN, data=data, entry_id="setup_test")
    entry.add_to_hass(hass)

    listener = MagicMock()
    listener.start = AsyncMock()
    listener.wait_for_packet = AsyncMock(return_value=True)
    listener.first_packet_timeout = 5.0
    listener.stop = AsyncMock()

    coordinator = MagicMock()
    coordinator.async_config_entry_first_refresh = AsyncMock()

    with (
        patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener) as listener_cls,
        patch("custom_components.defa_balancer.DEFABalancerDataUpdateCoordinator", return_value=coordinator),
        patch.object(hass.config_entries, "async_forward_entry_setups", AsyncMock(return_value=True)) as forward,
    ):
        await async_setup_entry(hass, entry)

    listener.start.assert_awaited_once()
    listener.wait_for_packet.assert_awaited_once_with(timeout=5.0)
    coordinator.async_config_entry_first_refresh.assert_awaited_once()
    forward.assert_awaited_once()
    assert listener_cls.call_args.kwargs["relay_source"] == relay

    assert entry.runtime_data.listener is listener
    assert entry.runtime_data.coordinator is coordinator


@pytest.mark.integration
async def test_setup_retry_reason_is_translated_when_no_packets(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """The retry reason should be the translated message, not the string "None"."""
    entry = _mock_entry()
    entry.add_to_hass(hass)

    listener = _FakeUDPListener(packets=[])
    listener.wait_for_packet.return_value = False

    with patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.reason == "No data received from DEFA Balancer – check device is powered on and reachable"
    listener.stop.assert_awaited_once()


@pytest.mark.integration
async def test_setup_stops_listener_when_first_refresh_fails(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """A failed first refresh should retry setup and release the listener."""
    entry = _mock_entry()
    entry.add_to_hass(hass)

    listener = _FakeUDPListener(packets=[])

    with patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    listener.stop.assert_awaited_once()


@pytest.mark.integration
async def test_setup_stops_listener_when_platform_setup_raises(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """An unexpected error while forwarding platforms should release the listener."""
    entry = _mock_entry()
    entry.add_to_hass(hass)

    listener = _FakeUDPListener(
        packets=[BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0")],
    )

    with (
        patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(side_effect=RuntimeError("platform failed")),
        ),
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
    listener.stop.assert_awaited_once()


@pytest.mark.integration
async def test_setup_retries_when_listener_cannot_start(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """An OSError while opening the socket should retry setup instead of failing for good."""
    entry = _mock_entry()
    entry.add_to_hass(hass)

    listener = _FakeUDPListener(packets=[])
    listener.start.side_effect = OSError(19, "No such device")

    with patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert entry.reason == "Could not start receiving the Balancer's data: [Errno 19] No such device"
    listener.wait_for_packet.assert_not_awaited()


@pytest.mark.integration
async def test_remove_entry_deletes_device_unreachable_issue(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """Removing the entry should delete its device unreachable issue, which the user cannot dismiss."""
    entry = _mock_entry()
    entry.add_to_hass(hass)
    issue_id = f"{ISSUE_ID_DEVICE_UNREACHABLE_PREFIX}_{entry.entry_id}"
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        is_persistent=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key="device_unreachable",
    )

    listener = _FakeUDPListener(packets=[])
    listener.wait_for_packet.return_value = False

    with patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_RETRY

        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()

    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


@pytest.mark.unit
async def test_async_unload_entry_raises_when_platforms_fail_to_unload(hass: HomeAssistant) -> None:
    """Test async_unload_entry raises when a platform does not unload."""
    entry = _mock_entry()

    with (
        patch.object(hass.config_entries, "async_unload_platforms", AsyncMock(return_value=False)),
        pytest.raises(ConfigEntryError),
    ):
        await async_unload_entry(hass, entry)


@pytest.mark.integration
async def test_failed_unload_keeps_listener_running(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """When a platform fails to unload, the listener keeps running."""
    entry = _mock_entry()
    entry.add_to_hass(hass)
    listener = _FakeUDPListener(
        packets=[BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0")],
    )

    with patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    with patch.object(hass.config_entries, "async_unload_platforms", AsyncMock(return_value=False)):
        assert not await hass.config_entries.async_unload(entry.entry_id)

    assert entry.state is ConfigEntryState.FAILED_UNLOAD
    listener.stop.assert_not_awaited()


@pytest.mark.integration
async def test_e2e_setup_entry_creates_sensor_entities(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """E2E: config entry setup creates 7 sensor entities with valid states."""
    entry = _mock_entry()
    entry.add_to_hass(hass)

    listener = _FakeUDPListener(
        packets=[
            BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0"),
        ]
    )

    with patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    registry = er.async_get(hass)
    entities = er.async_entries_for_config_entry(registry, entry.entry_id)
    assert len(entities) == 10

    # The 7 measurement sensors and the connection sensor are enabled; firmware and packet count are not.
    enabled_entities = [e for e in entities if e.disabled_by is None]
    assert len(enabled_entities) == 8
    for entity in enabled_entities:
        assert hass.states.get(entity.entity_id) is not None


@pytest.mark.integration
async def test_e2e_refresh_updates_sensor_state(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """E2E: coordinator refresh updates all 7 sensor state values."""
    entry = _mock_entry()
    entry.add_to_hass(hass)

    listener = _FakeUDPListener(
        packets=[
            BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0"),
        ]
    )

    with patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        entities = er.async_entries_for_config_entry(registry, entry.entry_id)

        def _state(suffix: str) -> float:
            entity = next(e for e in entities if e.unique_id.endswith(suffix))
            return float(hass.states.get(entity.entity_id).state)  # type: ignore[union-attr]

        # Initial values: l1=8.5, l2=7.2, l3=6.9, voltage=230V
        assert _state("_l1") == pytest.approx(8.5, abs=0.001)
        assert _state("_l2") == pytest.approx(7.2, abs=0.001)
        assert _state("_l3") == pytest.approx(6.9, abs=0.001)
        assert _state("_l1_power") == pytest.approx(1955.0, abs=0.1)
        assert _state("_l2_power") == pytest.approx(1656.0, abs=0.1)
        assert _state("_l3_power") == pytest.approx(1587.0, abs=0.1)
        assert _state("_total_power") == pytest.approx(5198.0, abs=0.1)

        # Update l1 only — only l1, l1_power and total_power should change
        listener._packets = [
            BalancerPacket(serial=FAKE_SERIAL, l1=9.1, l2=7.2, l3=6.9, firmware="4.0.0"),
        ]
        await entry.runtime_data.coordinator.async_request_refresh()
        await hass.async_block_till_done()

        assert _state("_l1") == pytest.approx(9.1, abs=0.001)
        assert _state("_l2") == pytest.approx(7.2, abs=0.001)
        assert _state("_l3") == pytest.approx(6.9, abs=0.001)
        assert _state("_l1_power") == pytest.approx(2093.0, abs=0.1)
        assert _state("_l2_power") == pytest.approx(1656.0, abs=0.1)
        assert _state("_l3_power") == pytest.approx(1587.0, abs=0.1)
        assert _state("_total_power") == pytest.approx(5336.0, abs=0.1)


@pytest.mark.integration
async def test_e2e_unload_entry_removes_sensor_states(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """E2E: unloading config entry removes entity states and stops listener."""
    entry = _mock_entry()
    entry.add_to_hass(hass)

    listener = _FakeUDPListener(
        packets=[
            BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0"),
        ]
    )

    with patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        entities = er.async_entries_for_config_entry(registry, entry.entry_id)
        entity_ids = [entity.entity_id for entity in entities]
        assert entity_ids

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()

    for entity_id in entity_ids:
        state = hass.states.get(entity_id)
        assert state is None or state.state == "unavailable"

    listener.stop.assert_awaited_once()


@pytest.mark.integration
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_e2e_setup_registers_device(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """E2E: setup registers one device per entry with the Balancer's details, and its entities on it."""
    entry = _mock_entry()
    entry.add_to_hass(hass)
    listener = _FakeUDPListener(
        packets=[BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0")],
    )

    with patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    device = device_registry.async_get_device_by_identifier((DOMAIN, FAKE_SERIAL), entry.entry_id)
    assert device is not None
    assert device.name == f"DEFA Balancer {FAKE_SERIAL}"
    assert device.manufacturer == "DEFA"
    assert device.model == "DEFA Balancer"
    assert device.serial_number == FAKE_SERIAL
    assert device.sw_version == "4.0.0"
    assert len(dr.async_entries_for_config_entry(device_registry, entry.entry_id)) == 1

    l1_entity_id = entity_registry.async_get_entity_id("sensor", DOMAIN, f"{entry.entry_id}_l1")
    assert l1_entity_id is not None
    l1_entity = entity_registry.async_get(l1_entity_id)
    assert l1_entity is not None
    assert l1_entity.device_id == device.id


@pytest.mark.integration
async def test_e2e_stale_data_marks_entities_unavailable(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """E2E: stale coordinator data marks entities unavailable and logs the translated reason."""
    entry = _mock_entry()
    entry.add_to_hass(hass)

    listener = _FakeUDPListener(
        packets=[
            BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0"),
        ]
    )

    with patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        entities = er.async_entries_for_config_entry(registry, entry.entry_id)
        l1_entity = next(item for item in entities if item.unique_id.endswith("_l1"))

        listener.packet_age = 20.0
        async_fire_time_changed(hass, utcnow() + timedelta(seconds=DEFAULT_UPDATE_INTERVAL_SECONDS + 1))
        await hass.async_block_till_done()

        state = hass.states.get(l1_entity.entity_id)
        assert state is not None
        assert state.state == "unavailable"

        connection_entity = next(item for item in entities if item.unique_id.endswith("_connection"))
        connection_state = hass.states.get(connection_entity.entity_id)
        assert connection_state is not None
        assert connection_state.state == "multicast"

    assert "No data received from DEFA Balancer in the last 15 seconds. The latest data is 20 seconds old" in (
        caplog.text
    )


@pytest.mark.integration
async def test_e2e_fresh_data_restores_entities_from_unavailable(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """E2E: fresh coordinator data restores entities after a stale-data failure."""
    entry = _mock_entry()
    entry.add_to_hass(hass)

    listener = _FakeUDPListener(
        packets=[
            BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0"),
        ]
    )

    with patch("custom_components.defa_balancer.UDPBalancerListener", return_value=listener):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        registry = er.async_get(hass)
        entities = er.async_entries_for_config_entry(registry, entry.entry_id)
        l1_entity = next(item for item in entities if item.unique_id.endswith("_l1"))

        listener.packet_age = 20.0
        await entry.runtime_data.coordinator.async_request_refresh()
        await hass.async_block_till_done()

        unavailable_state = hass.states.get(l1_entity.entity_id)
        assert unavailable_state is not None
        assert unavailable_state.state == "unavailable"

        # Prepare fresh data and advance time past the coordinator's update
        # interval so the next scheduled refresh picks up the recovery.
        listener.packet_age = 0.0
        listener._packets = [
            BalancerPacket(serial=FAKE_SERIAL, l1=9.3, l2=7.4, l3=7.0, firmware="4.0.0"),
        ]
        async_fire_time_changed(hass, utcnow() + timedelta(seconds=DEFAULT_UPDATE_INTERVAL_SECONDS + 1))
        await hass.async_block_till_done()

        assert entry.runtime_data.coordinator.last_update_success is True
        assert entry.runtime_data.coordinator.data is not None
        assert entry.runtime_data.coordinator.data["l1"] == pytest.approx(9.3, abs=0.001)

        recovered_state = hass.states.get(l1_entity.entity_id)
        assert recovered_state is not None
        assert recovered_state.state != "unavailable"
        assert float(recovered_state.state) == pytest.approx(9.3, abs=0.001)


@pytest.mark.integration
async def test_e2e_reload_entry_recreates_runtime_objects(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """E2E: reloading entry stops old listener and creates a new one."""
    entry = _mock_entry()
    entry.add_to_hass(hass)

    first_listener = _FakeUDPListener(
        packets=[
            BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0"),
        ]
    )
    second_listener = _FakeUDPListener(
        packets=[
            BalancerPacket(serial=FAKE_SERIAL, l1=9.0, l2=7.5, l3=7.1, firmware="4.0.0"),
        ]
    )

    with patch(
        "custom_components.defa_balancer.UDPBalancerListener",
        side_effect=[first_listener, second_listener],
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        assert entry.runtime_data.listener is first_listener

        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

        first_listener.stop.assert_awaited_once()
        assert second_listener.start.await_count == 1
        assert entry.runtime_data.listener is second_listener


@pytest.mark.integration
async def test_e2e_setup_retry_recovery(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """E2E: setup failure followed by successful reload puts entry in LOADED state."""
    entry = _mock_entry()
    entry.add_to_hass(hass)

    # First listener: wait_for_packet returns False → ConfigEntryNotReady
    failing_listener = MagicMock()
    failing_listener.start = AsyncMock()
    failing_listener.stop = AsyncMock()
    failing_listener.wait_for_packet = AsyncMock(return_value=False)
    failing_listener.first_packet_timeout = 5.0

    # Second listener: succeeds normally
    recovery_listener = _FakeUDPListener(
        packets=[
            BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0"),
        ]
    )

    with patch(
        "custom_components.defa_balancer.UDPBalancerListener",
        side_effect=[failing_listener, recovery_listener],
    ):
        # First attempt fails: entry enters SETUP_RETRY
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_RETRY

        failing_listener.stop.assert_awaited_once()

        # Recovery: reload succeeds
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED

        recovery_listener.start.assert_awaited_once()
        assert entry.runtime_data.listener is recovery_listener


@pytest.mark.integration
@pytest.mark.enable_socket
async def test_two_balancers_behind_one_relay_both_report(
    hass: HomeAssistant, socket_enabled: None, unused_udp_port: int
) -> None:
    """E2E over real sockets: two entries behind the same relay both load and each shows its own Balancer."""
    del socket_enabled
    port = unused_udp_port
    currents_ma = {FAKE_SERIAL: 8500, FAKE_DUPLICATE_SERIAL: 3000}
    entries = [
        MockConfigEntry(
            domain=DOMAIN,
            unique_id=serial,
            data={
                CONF_MULTICAST_GROUP: DEFAULT_MULTICAST_GROUP,
                CONF_MULTICAST_PORT: port,
                CONF_SERIAL: serial,
                CONF_RELAY_SOURCE: "127.0.0.1",
            },
        )
        for serial in currents_ma
    ]

    async def _relay(sender: socket.socket) -> None:
        while True:
            for serial, l1_ma in currents_ma.items():
                sender.sendto(build_packet_bytes(serial=serial, l1_ma=l1_ma), ("127.0.0.1", port))
            await asyncio.sleep(0.05)

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sender:
        sender.bind(("127.0.0.1", 0))
        relay = asyncio.create_task(_relay(sender))
        try:
            for entry in entries:
                entry.add_to_hass(hass)
                assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
        finally:
            relay.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await relay

    registry = er.async_get(hass)
    for entry in entries:
        assert entry.state is ConfigEntryState.LOADED
        l1_entity = next(
            item
            for item in er.async_entries_for_config_entry(registry, entry.entry_id)
            if item.unique_id.endswith("_l1")
        )
        state = hass.states.get(l1_entity.entity_id)
        assert state is not None
        assert float(state.state) == pytest.approx(currents_ma[entry.data[CONF_SERIAL]] / 1000, abs=0.001)

    for entry in entries:
        assert await hass.config_entries.async_unload(entry.entry_id)
