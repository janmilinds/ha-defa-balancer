"""Tests for DEFA Balancer config flow."""

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.defa_balancer.api import BalancerPacket
from custom_components.defa_balancer.config_flow_handler.config_flow import DEFABalancerConfigFlowHandler
from custom_components.defa_balancer.const import (
    CONF_RELAY_SOURCE,
    CONF_SERIAL,
    DEFAULT_MULTICAST_GROUP,
    DEFAULT_MULTICAST_PORT,
    DOMAIN,
)
from custom_components.defa_balancer.coordinator import MockBalancerListener, UDPBalancerListener
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from tests.conftest import MockUDPSockets
from tests.packets import build_packet_bytes
from tests.test_constants import FAKE_DUPLICATE_SERIAL, FAKE_LISTEN_IP, FAKE_RELAY_IP, FAKE_SERIAL


class _FakeScanListener:
    """Minimal scan listener for config flow e2e tests."""

    def __init__(self) -> None:
        self.start = AsyncMock()
        self.stop = AsyncMock()
        self.bind_address: str | None = None

    def get_all_serials(self) -> list[str]:
        """Return a single discovered serial."""
        return [FAKE_SERIAL]


class _FakeUDPListener(MockBalancerListener):
    """Minimal setup listener used after config flow entry creation."""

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


def _mock_listener() -> MagicMock:
    """Return a MagicMock UDPBalancerListener with awaitable start/stop."""
    listener = MagicMock()
    listener.start = AsyncMock()
    listener.stop = AsyncMock()
    listener.get_all_serials.return_value = []
    listener.get_latest.return_value = []
    listener.bind_address = FAKE_LISTEN_IP
    return listener


async def _poll_until_done(hass: HomeAssistant, result: dict, max_steps: int = 5) -> dict:
    """Poll an in-progress flow until it reaches a non-progress step."""
    for _ in range(max_steps):
        if result["type"] not in (FlowResultType.SHOW_PROGRESS, FlowResultType.SHOW_PROGRESS_DONE):
            break
        # Yield to the event loop so background scan tasks have a chance to run
        await asyncio.sleep(0)
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    return result


_FLOW = "custom_components.defa_balancer.config_flow_handler.config_flow"


def _scan_results(*results: list[str]):
    """Return a _do_scan replacement that returns one result per call."""
    queue = list(results)

    async def _scan(self) -> list[str]:
        await asyncio.sleep(0)
        return queue.pop(0)

    return _scan


def _entry(relay: str | None) -> MockConfigEntry:
    """Return an entry for FAKE_SERIAL, behind a relay or on this network."""
    data = {CONF_SERIAL: FAKE_SERIAL}
    if relay:
        data[CONF_RELAY_SOURCE] = relay
    return MockConfigEntry(domain=DOMAIN, data=data, unique_id=FAKE_SERIAL)


async def _submit_relay(hass: HomeAssistant, relay: str = FAKE_RELAY_IP) -> dict:
    """Start setup, find nothing on this network, and submit a relay address."""
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await _poll_until_done(hass, result)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "relay"})
    return await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_RELAY_SOURCE: relay})


async def _reconfigure(hass: HomeAssistant, entry: MockConfigEntry, menu_choice: str) -> dict:
    """Start reconfigure, choose a menu option, and submit the relay address when asked for one."""
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": menu_choice})
    if menu_choice == "reconfigure_relay":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_RELAY_SOURCE: FAKE_RELAY_IP})
    return result


@pytest.mark.unit
async def test_config_flow_user_step_starts_scanning(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    """Test user step immediately starts scanning progress."""

    async def instant_scan(self) -> list[str]:
        # Yield once so the scan runs as a background task and progress is shown
        await asyncio.sleep(0)
        return []

    with (
        patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.UDPBalancerListener",
            return_value=_mock_listener(),
        ),
        patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.DEFABalancerConfigFlowHandler._do_scan",
            instant_scan,
        ),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})

        # The flow skips the form and goes straight to scanning progress
        assert result["type"] in (FlowResultType.SHOW_PROGRESS, FlowResultType.SHOW_PROGRESS_DONE)


@pytest.mark.unit
async def test_config_flow_no_device_shows_retry_menu(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    """Test retry menu appears when no device is found."""
    with patch(
        "custom_components.defa_balancer.config_flow_handler.config_flow.UDPBalancerListener",
        return_value=_mock_listener(),
    ):

        async def empty_scan(self) -> list[str]:
            # Yield once to force progress state before completion
            await asyncio.sleep(0)
            return []

        with patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.DEFABalancerConfigFlowHandler._do_scan",
            empty_scan,
        ):
            result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
            result = await _poll_until_done(hass, result)

            # After scan completes with no devices, show retry menu
            assert result["type"] == FlowResultType.MENU


@pytest.mark.unit
async def test_config_flow_device_found_shows_select_form(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Test device selection form appears when device is found."""
    mock_serial = FAKE_SERIAL

    with patch(
        "custom_components.defa_balancer.config_flow_handler.config_flow.UDPBalancerListener",
        return_value=_mock_listener(),
    ):

        async def one_device_scan(self) -> list[str]:
            # Yield once so the progress state is observed before the scan completes
            await asyncio.sleep(0)
            return [mock_serial]

        with patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.DEFABalancerConfigFlowHandler._do_scan",
            one_device_scan,
        ):
            result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
            result = await _poll_until_done(hass, result)

            assert result["type"] == FlowResultType.FORM
            assert result["step_id"] == "select"


@pytest.mark.unit
async def test_config_flow_select_creates_entry_with_serial(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Test selecting a device creates the config entry with correct serial."""
    mock_serial = FAKE_SERIAL

    with patch(
        "custom_components.defa_balancer.config_flow_handler.config_flow.UDPBalancerListener",
        return_value=_mock_listener(),
    ):

        async def one_device_scan(self) -> list[str]:
            # Yield once so the progress state is observed before the scan completes
            await asyncio.sleep(0)
            return [mock_serial]

        with patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.DEFABalancerConfigFlowHandler._do_scan",
            one_device_scan,
        ):
            result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
            result = await _poll_until_done(hass, result)
            assert result["step_id"] == "select"

            result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SERIAL: mock_serial})
            assert result["type"] == FlowResultType.CREATE_ENTRY
            assert result["data"][CONF_SERIAL] == mock_serial


@pytest.mark.unit
async def test_config_flow_duplicate_serial_menu(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    """Test that all found serials already configured shows dedicated menu."""
    mock_serial = FAKE_DUPLICATE_SERIAL
    existing_entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_SERIAL: mock_serial},
        unique_id=mock_serial,
    )
    existing_entry.add_to_hass(hass)

    with patch(
        "custom_components.defa_balancer.config_flow_handler.config_flow.UDPBalancerListener",
        return_value=_mock_listener(),
    ):

        async def duplicate_scan(self) -> list[str]:
            # Yield once so the progress state is observed before completion
            await asyncio.sleep(0)
            return [mock_serial]

        with patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.DEFABalancerConfigFlowHandler._do_scan",
            duplicate_scan,
        ):
            result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
            result = await _poll_until_done(hass, result)

            assert result["type"] == FlowResultType.MENU
            assert result["step_id"] == "already_configured"


@pytest.mark.unit
async def test_config_flow_listener_start_failure_shows_connection_error(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Test listener startup OSError routes flow to connection_error step."""
    listener = _mock_listener()
    listener.start = AsyncMock(side_effect=OSError)

    with patch(
        "custom_components.defa_balancer.config_flow_handler.config_flow.UDPBalancerListener",
        return_value=listener,
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "connection_error"


@pytest.mark.unit
async def test_config_flow_scan_again_after_listener_error_shows_error_form(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """A listener failure after a menu choice stops at the error form instead of retrying with the menu input."""
    listener = _mock_listener()
    listener.start = AsyncMock(side_effect=[None, OSError, OSError])
    with (
        patch(f"{_FLOW}.UDPBalancerListener", return_value=listener),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan_results([])),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await _poll_until_done(hass, result)
        assert result["step_id"] == "retry"

        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "user"})

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "connection_error"
    assert listener.start.await_count == 2


@pytest.mark.unit
async def test_config_flow_scan_exception_shows_retry(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    """Test scan task raising exception shows retry menu (no crash)."""
    with patch(
        "custom_components.defa_balancer.config_flow_handler.config_flow.UDPBalancerListener",
        return_value=_mock_listener(),
    ):

        async def failing_scan(self) -> list[str]:
            # Yield once to ensure the scan task runs asynchronously
            await asyncio.sleep(0)
            raise RuntimeError("unexpected failure")

        with patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.DEFABalancerConfigFlowHandler._do_scan",
            failing_scan,
        ):
            result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
            result = await _poll_until_done(hass, result)

            assert result["type"] == FlowResultType.MENU


@pytest.mark.integration
async def test_e2e_config_flow_create_entry_and_setup(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """E2E: config flow creates an entry that loads the integration successfully."""
    scan_listener = _FakeScanListener()
    setup_listener = _FakeUDPListener(
        packets=[
            BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0"),
        ]
    )

    async def one_device_scan(self) -> list[str]:
        # Ensure this scan yields to the event loop so the progress
        # state is shown before the scan completes, preventing the
        # user_input from being forwarded to the next step.
        await asyncio.sleep(0)
        return [FAKE_SERIAL]

    with (
        patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.UDPBalancerListener",
            return_value=scan_listener,
        ),
        patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.DEFABalancerConfigFlowHandler._do_scan",
            one_device_scan,
        ),
        patch("custom_components.defa_balancer.UDPBalancerListener", return_value=setup_listener),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await _poll_until_done(hass, result, max_steps=10)

        assert result["type"] == FlowResultType.FORM
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SERIAL: FAKE_SERIAL})
        assert result["type"] == FlowResultType.CREATE_ENTRY

        entry = hass.config_entries.async_entries(DOMAIN)[0]
        await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED


@pytest.mark.integration
async def test_e2e_config_flow_connection_error_then_retry_success(
    hass: HomeAssistant,
    enable_custom_integrations: None,
) -> None:
    """E2E: a failed flow does not block a subsequent successful setup attempt."""
    failing_scan_listener = _FakeScanListener()
    failing_scan_listener.start = AsyncMock(side_effect=OSError)
    successful_scan_listener = _FakeScanListener()
    setup_listener = _FakeUDPListener(
        packets=[
            BalancerPacket(serial=FAKE_SERIAL, l1=8.5, l2=7.2, l3=6.9, firmware="4.0.0"),
        ]
    )

    async def one_device_scan(self) -> list[str]:
        # Yield to the event loop to ensure the scan task is incomplete
        # at first and the progress state is used instead of forwarding
        # the original user_input to the next step.
        await asyncio.sleep(0)
        return [FAKE_SERIAL]

    with (
        patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.UDPBalancerListener",
            side_effect=[failing_scan_listener, successful_scan_listener],
        ),
        patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.DEFABalancerConfigFlowHandler._do_scan",
            one_device_scan,
        ),
        patch("custom_components.defa_balancer.UDPBalancerListener", return_value=setup_listener),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await _poll_until_done(hass, result)

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "connection_error"

        # Start a fresh user flow after the failed attempt.
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await _poll_until_done(hass, result)

        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "select"

        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SERIAL: FAKE_SERIAL})
        assert result["type"] == FlowResultType.CREATE_ENTRY

        entry = hass.config_entries.async_entries(DOMAIN)[0]
        await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        successful_scan_listener.stop.assert_awaited_once()


@pytest.mark.unit
async def test_config_flow_connection_error_form_retry_to_user(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Test that submitting the connection_error form restarts scanning."""
    failing_listener = _mock_listener()
    failing_listener.start = AsyncMock(side_effect=OSError)
    success_listener = _mock_listener()

    async def one_device_scan(self) -> list[str]:
        # Yield to the event loop so the scan runs as a background task
        # and the flow enters the progress state before completion.
        await asyncio.sleep(0)
        return [FAKE_SERIAL]

    with (
        patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.UDPBalancerListener",
            side_effect=[failing_listener, success_listener],
        ),
        patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.DEFABalancerConfigFlowHandler._do_scan",
            one_device_scan,
        ),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await _poll_until_done(hass, result)
        assert result["step_id"] == "connection_error"
        assert result["errors"]["base"] == "cannot_connect"

        # Start a fresh user flow after the failed attempt to ensure retry works
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await _poll_until_done(hass, result)

        # The fresh flow should proceed to the select form
        assert result["type"] == FlowResultType.FORM


@pytest.mark.unit
async def test_config_flow_already_configured_menu(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    """Test dedicated already_configured menu when all devices exist."""
    existing = MockConfigEntry(domain=DOMAIN, data={CONF_SERIAL: FAKE_SERIAL}, unique_id=FAKE_SERIAL)
    existing.add_to_hass(hass)

    async def one_device_scan(self) -> list[str]:
        # Yield once to ensure progress state is entered before completion
        await asyncio.sleep(0)
        return [FAKE_SERIAL]

    with (
        patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.UDPBalancerListener",
            return_value=_mock_listener(),
        ),
        patch(
            "custom_components.defa_balancer.config_flow_handler.config_flow.DEFABalancerConfigFlowHandler._do_scan",
            one_device_scan,
        ),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await _poll_until_done(hass, result)
        assert result["type"] == FlowResultType.MENU
        assert result["step_id"] == "already_configured"


@pytest.mark.unit
async def test_config_flow_async_remove_cancels_task_and_stops_listener(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Test async_remove cleans up scan task and listener."""
    flow = DEFABalancerConfigFlowHandler()
    flow.hass = hass

    # Simulate an in-progress scan task
    mock_task = MagicMock()
    mock_task.done.return_value = False
    flow._scan_task = mock_task

    # Simulate an active listener
    listener = _mock_listener()
    flow._listener = listener

    flow.async_remove()

    mock_task.cancel.assert_called_once()
    assert flow._scan_task is None
    assert flow._listener is None


@pytest.mark.unit
async def test_flow_removed_while_listener_starts_leaves_no_subscription(
    hass: HomeAssistant, mock_udp_sockets: MockUDPSockets
) -> None:
    """Closing the flow while its listener is still opening the socket unsubscribes it once the open finishes."""
    flow = DEFABalancerConfigFlowHandler()
    flow.hass = hass
    open_endpoint = mock_udp_sockets.endpoint.side_effect

    async def _remove_flow_while_opening(*args: Any, **kwargs: Any) -> Any:
        flow.async_remove()
        return await open_endpoint(*args, **kwargs)

    mock_udp_sockets.endpoint.side_effect = _remove_flow_while_opening

    assert await flow._start_scan() is None
    await hass.async_block_till_done()

    mock_udp_sockets.transports[DEFAULT_MULTICAST_GROUP].close.assert_called_once()
    assert flow._scan_task is None


@pytest.mark.unit
async def test_async_step_user_cancels_scan_task(hass: HomeAssistant) -> None:
    """`async_step_user` cancels an in-progress scan task before scanning."""
    flow = DEFABalancerConfigFlowHandler()
    flow.hass = hass

    # Simulate an in-progress task that is not done
    mock_task = MagicMock()
    mock_task.done.return_value = False
    flow._scan_task = mock_task

    # Patch the subsequent scanning step to avoid running the full scan
    with patch.object(
        DEFABalancerConfigFlowHandler, "async_step_scanning", AsyncMock(return_value={"type": FlowResultType.FORM})
    ):
        result = await flow.async_step_user()

    mock_task.cancel.assert_called_once()
    assert flow._scan_task is None
    assert result["type"] == FlowResultType.FORM


@pytest.mark.unit
async def test_connection_error_submit_restarts_scanning(hass: HomeAssistant) -> None:
    """Submitting the connection_error form restarts scanning."""
    flow = DEFABalancerConfigFlowHandler()
    flow.hass = hass

    with patch.object(DEFABalancerConfigFlowHandler, "async_step_user", AsyncMock(return_value={"type": "restarted"})):
        result = await flow.async_step_connection_error(user_input={})

    assert result["type"] == "restarted"


@pytest.mark.unit
async def test_do_scan_second_phase_returns_after_retry(hass: HomeAssistant) -> None:
    """_do_scan should wait initial window then retry and return later serials."""
    flow = DEFABalancerConfigFlowHandler()
    flow.hass = hass

    listener = MagicMock()
    # First call returns empty, second returns the found serial
    listener.get_all_serials.side_effect = [[], [FAKE_SERIAL]]
    flow._listener = listener

    # Patch sleep to avoid delays
    with patch("custom_components.defa_balancer.config_flow_handler.config_flow.asyncio.sleep", AsyncMock()):
        res = await flow._do_scan()

    assert res == [FAKE_SERIAL]


@pytest.mark.unit
async def test_do_scan_returns_empty_when_no_listener(hass: HomeAssistant) -> None:
    """_do_scan returns empty list immediately if no listener is set."""
    flow = DEFABalancerConfigFlowHandler()
    flow.hass = hass

    flow._listener = None
    res = await flow._do_scan()
    assert res == []


@pytest.mark.unit
async def test_do_scan_returns_immediately_if_serials_present(hass: HomeAssistant) -> None:
    """_do_scan should return immediately if listener already has serials."""
    flow = DEFABalancerConfigFlowHandler()
    flow.hass = hass

    listener = MagicMock()
    listener.get_all_serials.return_value = [FAKE_SERIAL]
    flow._listener = listener

    with patch("custom_components.defa_balancer.config_flow_handler.config_flow.asyncio.sleep", AsyncMock()):
        res = await flow._do_scan()

    assert res == [FAKE_SERIAL]


@pytest.mark.unit
async def test_config_flow_relay_creates_entry_with_relay_ip(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Nothing found locally; the relay path finds the Balancer and stores the relay IP."""
    listener_cls = MagicMock(return_value=_mock_listener())
    with (
        patch(f"{_FLOW}.UDPBalancerListener", listener_cls),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan_results([], [FAKE_SERIAL])),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        result = await _poll_until_done(hass, result)
        assert result["step_id"] == "retry"
        assert "relay" in result["menu_options"]

        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "relay"})
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "relay"

        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_RELAY_SOURCE: FAKE_RELAY_IP})
        result = await _poll_until_done(hass, result)
        assert result["step_id"] == "select"

        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SERIAL: FAKE_SERIAL})

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_RELAY_SOURCE] == FAKE_RELAY_IP
    assert result["result"].unique_id == FAKE_SERIAL
    assert listener_cls.call_args.kwargs["relay_source"] == FAKE_RELAY_IP


@pytest.mark.unit
async def test_config_flow_relay_no_packets_shows_listen_address(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """No packets from the relay shows the address Home Assistant listens on."""
    with (
        patch(f"{_FLOW}.UDPBalancerListener", return_value=_mock_listener()),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan_results([], [])),
    ):
        result = await _poll_until_done(hass, await _submit_relay(hass))

    assert result["type"] == FlowResultType.MENU
    assert result["step_id"] == "relay_failed"
    assert result["description_placeholders"]["relay"] == FAKE_RELAY_IP
    assert result["description_placeholders"]["listen_address"] == FAKE_LISTEN_IP


@pytest.mark.unit
@pytest.mark.parametrize(
    "value",
    ["234.222.250.1", "127.0.0.1", "0.0.0.0", "255.255.255.255", "240.0.0.1", "169.254.10.1", "not-an-ip"],
)
async def test_config_flow_relay_rejects_invalid_address(
    hass: HomeAssistant, enable_custom_integrations: None, value: str
) -> None:
    """The relay form only accepts a single IPv4 unicast address."""
    with (
        patch(f"{_FLOW}.UDPBalancerListener", return_value=_mock_listener()),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan_results([])),
    ):
        result = await _submit_relay(hass, value)

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "relay"
    assert result["errors"] == {CONF_RELAY_SOURCE: "invalid_relay_source"}
    (marker,) = result["data_schema"].schema
    assert marker.description == {"suggested_value": value}


@pytest.mark.unit
async def test_reconfigure_relay_rejects_invalid_address(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    """The reconfigure relay form rejects an invalid address and keeps what the user typed."""
    entry = _entry(relay=FAKE_RELAY_IP)
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "reconfigure_relay"})
    (marker,) = result["data_schema"].schema
    assert marker.description == {"suggested_value": FAKE_RELAY_IP}

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_RELAY_SOURCE: "192.168.40.2O"})

    assert result["step_id"] == "reconfigure_relay"
    assert result["errors"] == {CONF_RELAY_SOURCE: "invalid_relay_source"}
    (marker,) = result["data_schema"].schema
    assert marker.description == {"suggested_value": "192.168.40.2O"}


@pytest.mark.unit
async def test_reconfigure_local_aborts_when_nothing_found(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Reconfigure onto this network aborts without changes when no Balancer answers."""
    entry = _entry(relay=FAKE_RELAY_IP)
    entry.add_to_hass(hass)
    with (
        patch(f"{_FLOW}.UDPBalancerListener", return_value=_mock_listener()),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan_results([])),
    ):
        result = await _poll_until_done(hass, await _reconfigure(hass, entry, "reconfigure_local"))

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "no_device_found"
    assert entry.data[CONF_RELAY_SOURCE] == FAKE_RELAY_IP


@pytest.mark.unit
async def test_reconfigure_menu_names_the_balancer(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    """The reconfigure menu asks where this Balancer is now."""
    entry = _entry(relay=None)
    entry.add_to_hass(hass)

    result = await entry.start_reconfigure_flow(hass)

    assert result["type"] == FlowResultType.MENU
    assert result["step_id"] == "reconfigure"
    assert result["description_placeholders"] == {"serial": FAKE_SERIAL}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("menu_choice", "relay_before", "relay_after"),
    [("reconfigure_relay", None, FAKE_RELAY_IP), ("reconfigure_local", FAKE_RELAY_IP, None)],
    ids=["onto_relay", "back_to_this_network"],
)
@pytest.mark.parametrize("listener_fails_first", [False, True], ids=["", "after_listener_error"])
async def test_reconfigure_moves_the_connection(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    menu_choice: str,
    relay_before: str | None,
    relay_after: str | None,
    listener_fails_first: bool,
) -> None:
    """Reconfigure saves the chosen connection when the same serial answers, also after retrying the error form."""
    entry = _entry(relay=relay_before)
    entry.add_to_hass(hass)
    listener = _mock_listener()
    if listener_fails_first:
        listener.start = AsyncMock(side_effect=[OSError, None])
    with (
        patch(f"{_FLOW}.UDPBalancerListener", return_value=listener),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan_results([FAKE_DUPLICATE_SERIAL, FAKE_SERIAL])),
        patch.object(hass.config_entries, "async_schedule_reload"),
    ):
        result = await _reconfigure(hass, entry, menu_choice)
        if listener_fails_first:
            assert result["step_id"] == "connection_error"
            result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        result = await _poll_until_done(hass, result)

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data.get(CONF_RELAY_SOURCE) == relay_after
    assert (CONF_RELAY_SOURCE in entry.data) == bool(relay_after)


@pytest.mark.unit
async def test_reconfigure_aborts_on_different_serial(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    """A different Balancer answering aborts without changing the entry."""
    entry = _entry(relay=None)
    entry.add_to_hass(hass)
    with (
        patch(f"{_FLOW}.UDPBalancerListener", return_value=_mock_listener()),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan_results([FAKE_DUPLICATE_SERIAL])),
        patch.object(hass.config_entries, "async_schedule_reload") as reload,
    ):
        result = await _poll_until_done(hass, await _reconfigure(hass, entry, "reconfigure_relay"))

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "wrong_device"
    assert result["description_placeholders"] == {"found": FAKE_DUPLICATE_SERIAL, "expected": FAKE_SERIAL}
    assert CONF_RELAY_SOURCE not in entry.data
    reload.assert_not_called()


@pytest.mark.unit
async def test_reconfigure_relay_no_packets_shows_error(hass: HomeAssistant, enable_custom_integrations: None) -> None:
    """No packets during reconfigure returns to the relay form with an error."""
    entry = _entry(relay=None)
    entry.add_to_hass(hass)
    with (
        patch(f"{_FLOW}.UDPBalancerListener", return_value=_mock_listener()),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan_results([])),
    ):
        result = await _poll_until_done(hass, await _reconfigure(hass, entry, "reconfigure_relay"))

    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reconfigure_relay"
    assert result["errors"] == {"base": "no_packets"}
    (marker,) = result["data_schema"].schema
    assert marker.description == {"suggested_value": FAKE_RELAY_IP}


@pytest.mark.unit
async def test_config_flow_relay_retry_after_listener_error_stays_on_relay(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Retrying from the error form listens through the relay again instead of scanning this network."""
    listener = _mock_listener()
    listener.start = AsyncMock(side_effect=[None, OSError, None])
    listener_cls = MagicMock(return_value=listener)
    with (
        patch(f"{_FLOW}.UDPBalancerListener", listener_cls),
        patch(f"{_FLOW}.DEFABalancerConfigFlowHandler._do_scan", _scan_results([], [FAKE_SERIAL])),
    ):
        result = await _submit_relay(hass)
        assert result["step_id"] == "connection_error"

        result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
        result = await _poll_until_done(hass, result)

    assert result["step_id"] == "select"
    assert listener_cls.call_args.kwargs["relay_source"] == FAKE_RELAY_IP


@pytest.mark.unit
async def test_relay_scan_shares_the_socket_of_a_loaded_relay_entry(
    hass: HomeAssistant, enable_custom_integrations: None, mock_udp_sockets: MockUDPSockets
) -> None:
    """A relay scan beside a loaded relay entry on the same address takes none of its packets and keeps its socket."""
    del enable_custom_integrations
    with (
        patch(f"{_FLOW}.SCAN_TIMEOUT_INITIAL", 0.01),
        patch(f"{_FLOW}.SCAN_TIMEOUT_RETRY", 0.01),
    ):
        entry_listener = UDPBalancerListener(
            hass, DEFAULT_MULTICAST_GROUP, DEFAULT_MULTICAST_PORT, serial=FAKE_SERIAL, relay_source=FAKE_RELAY_IP
        )
        await entry_listener.start()

        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
        await hass.async_block_till_done()
        result = await _poll_until_done(hass, await hass.config_entries.flow.async_configure(result["flow_id"]))
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "relay"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_RELAY_SOURCE: FAKE_RELAY_IP})
        assert result["step_id"] == "relay_scanning"

        relay_socket = mock_udp_sockets.protocols[FAKE_LISTEN_IP]
        relay_socket.datagram_received(build_packet_bytes(serial=FAKE_SERIAL), (FAKE_RELAY_IP, DEFAULT_MULTICAST_PORT))
        relay_socket.datagram_received(
            build_packet_bytes(serial=FAKE_DUPLICATE_SERIAL), (FAKE_RELAY_IP, DEFAULT_MULTICAST_PORT)
        )
        await hass.async_block_till_done()
        result = await _poll_until_done(hass, await hass.config_entries.flow.async_configure(result["flow_id"]))

        assert result["step_id"] == "select"
        assert result["description_placeholders"]["count"] == "2"
        assert [packet.serial for packet in entry_listener.get_latest()] == [FAKE_SERIAL]

        hass.config_entries.flow.async_abort(result["flow_id"])
        await hass.async_block_till_done()
        mock_udp_sockets.transports[FAKE_LISTEN_IP].close.assert_not_called()
        mock_udp_sockets.transports[DEFAULT_MULTICAST_GROUP].close.assert_called_once()

        relay_socket.datagram_received(build_packet_bytes(serial=FAKE_SERIAL), (FAKE_RELAY_IP, DEFAULT_MULTICAST_PORT))
        assert len(entry_listener.get_latest()) == 2

        await entry_listener.stop()
