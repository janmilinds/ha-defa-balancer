"""Config flow for DEFA Balancer."""

import asyncio
import ipaddress
from typing import Any

import probatio

from custom_components.defa_balancer.const import (
    CONF_BLUETOOTH_ADDRESS,
    CONF_MULTICAST_GROUP,
    CONF_MULTICAST_PORT,
    CONF_RELAY_SOURCE,
    CONF_SERIAL,
    CONF_UPDATE_INTERVAL,
    DEFAULT_MULTICAST_GROUP,
    DEFAULT_MULTICAST_PORT,
    DEFAULT_UPDATE_INTERVAL_SECONDS,
    DOMAIN,
    LOGGER,
    SCAN_TIMEOUT_INITIAL,
    SCAN_TIMEOUT_RETRY,
)
from custom_components.defa_balancer.coordinator.listeners import UDPBalancerListener
from homeassistant import config_entries
from homeassistant.helpers.selector import SelectOptionDict, SelectSelector, SelectSelectorConfig

from .options_flow import DEFABalancerOptionsFlow
from .schemas import RELAY_SCHEMA
from .validators import BluetoothProbeResult, async_probe_bluetooth


def _valid_relay_source(value: str) -> bool:
    """Return True for a single IPv4 unicast address."""
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return ip.version == 4 and not (
        ip.is_multicast or ip.is_loopback or ip.is_unspecified or ip.is_reserved or ip.is_link_local
    )


class DEFABalancerConfigFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle DEFA Balancer config flow."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize config flow state."""
        self._listener: UDPBalancerListener | None = None
        self._detected_serials: list[str] = []
        self._scan_task: asyncio.Task[list[str]] | None = None
        self._relay_source: str | None = None
        self._listen_address: str | None = None
        self._relay_error: str | None = None
        self._bluetooth_task: asyncio.Task[BluetoothProbeResult] | None = None
        self._bluetooth_result: BluetoothProbeResult | None = None

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> DEFABalancerOptionsFlow:
        """Get the options flow for this handler."""
        return DEFABalancerOptionsFlow()

    def async_remove(self) -> None:
        """Clean up background task and listener when the flow is dismissed."""
        if self._scan_task is not None and not self._scan_task.done():
            self._scan_task.cancel()
        self._scan_task = None
        if self._bluetooth_task is not None and not self._bluetooth_task.done():
            self._bluetooth_task.cancel()
        self._bluetooth_task = None
        if self._listener is not None:
            self.hass.async_create_task(self._listener.stop())
            self._listener = None

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Start a new scan of this network, discarding any scan still running."""
        await self._cancel_scan()
        self._relay_source = None
        return await self.async_step_scanning()

    async def async_step_scanning(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Scan this network for multicast packets."""
        if (result := await self._async_scan_progress("scanning")) is not None:
            return result
        if self.source == config_entries.SOURCE_RECONFIGURE:
            return self.async_show_progress_done(next_step_id="reconfigure_finish")
        if not self._detected_serials:
            return self.async_show_progress_done(next_step_id="retry")
        return self.async_show_progress_done(next_step_id="select")

    async def async_step_relay(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Ask for the relay address."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if (result := await self._async_listen_through_relay(user_input)) is not None:
                return result
            errors[CONF_RELAY_SOURCE] = "invalid_relay_source"

        return self.async_show_form(
            step_id="relay",
            data_schema=self._relay_schema(user_input[CONF_RELAY_SOURCE] if user_input else self._relay_source),
            errors=errors,
        )

    async def async_step_relay_scanning(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Listen for packets from the relay."""
        if (result := await self._async_scan_progress("relay_scanning")) is not None:
            return result
        if self.source == config_entries.SOURCE_RECONFIGURE:
            if not self._detected_serials:
                self._relay_error = "no_packets"
                return self.async_show_progress_done(next_step_id="reconfigure_relay")
            return self.async_show_progress_done(next_step_id="reconfigure_finish")
        if not self._detected_serials:
            return self.async_show_progress_done(next_step_id="relay_failed")
        return self.async_show_progress_done(next_step_id="select")

    async def async_step_relay_failed(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """No packets from the relay: listen again, change address, or scan this network."""
        return self.async_show_menu(
            step_id="relay_failed",
            menu_options=["relay_scanning", "relay", "user"],
            description_placeholders={
                "relay": self._relay_source or "",
                "listen_address": self._listen_address or "",
                "port": str(DEFAULT_MULTICAST_PORT),
            },
        )

    async def async_step_select(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Let user choose which discovered device(s) to set up."""
        already_configured = {entry.unique_id for entry in self.hass.config_entries.async_entries(DOMAIN)}
        available = [s for s in self._detected_serials if s not in already_configured]

        if not available:
            return await self.async_step_already_configured()

        if user_input is not None:
            serial: str = user_input[CONF_SERIAL]
            await self.async_set_unique_id(serial)
            self._abort_if_unique_id_configured(description_placeholders={"serial": serial})
            data: dict[str, Any] = {
                CONF_MULTICAST_GROUP: DEFAULT_MULTICAST_GROUP,
                CONF_MULTICAST_PORT: DEFAULT_MULTICAST_PORT,
                CONF_SERIAL: serial,
                CONF_UPDATE_INTERVAL: DEFAULT_UPDATE_INTERVAL_SECONDS,
            }
            if self._relay_source:
                data[CONF_RELAY_SOURCE] = self._relay_source
            return self.async_create_entry(title=f"DEFA Balancer {serial}", data=data)

        options = [SelectOptionDict(value=s, label=f"DEFA Balancer \u2013 {s}") for s in available]
        return self.async_show_form(
            step_id="select",
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_SERIAL): SelectSelector(
                        SelectSelectorConfig(options=options, multiple=False)
                    ),
                }
            ),
            description_placeholders={"count": str(len(available))},
        )

    async def async_step_retry(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Nothing found: scan again or set up through a relay."""
        return self.async_show_menu(
            step_id="retry",
            menu_options=["user", "relay"],
        )

    async def async_step_already_configured(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Only configured devices found: scan again or set up through a relay."""
        return self.async_show_menu(
            step_id="already_configured",
            menu_options=["user", "relay"],
        )

    async def async_step_connection_error(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Show a recoverable error when listener startup fails."""
        if user_input is not None:
            if self._relay_source:
                return await self.async_step_relay_scanning()
            return await self.async_step_user()

        return self.async_show_form(
            step_id="connection_error",
            data_schema=probatio.Schema({}),
            errors={"base": "cannot_connect"},
        )

    async def async_step_reconfigure(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Ask where the Balancer is now."""
        entry = self._get_reconfigure_entry()
        return self.async_show_menu(
            step_id="reconfigure",
            menu_options=["reconfigure_local", "reconfigure_relay", "reconfigure_bluetooth"],
            description_placeholders={"serial": entry.unique_id or ""},
        )

    async def async_step_reconfigure_local(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Balancer is on this network: scan multicast, then check the serial."""
        return await self.async_step_user()

    async def async_step_reconfigure_relay(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Balancer is behind a relay: ask for the address, prefilled."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if self._relay_error:
            errors["base"] = self._relay_error
            self._relay_error = None

        if user_input is not None:
            if (result := await self._async_listen_through_relay(user_input)) is not None:
                return result
            errors[CONF_RELAY_SOURCE] = "invalid_relay_source"

        return self.async_show_form(
            step_id="reconfigure_relay",
            data_schema=self._relay_schema(
                user_input[CONF_RELAY_SOURCE] if user_input else self._relay_source or entry.data.get(CONF_RELAY_SOURCE)
            ),
            errors=errors,
            description_placeholders={"serial": entry.unique_id or ""},
        )

    async def async_step_reconfigure_bluetooth(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Find the same Balancer over Bluetooth and wait for its measurements."""
        if "bluetooth" not in self.hass.config.components:
            return self.async_abort(reason="bluetooth_unavailable")
        entry = self._get_reconfigure_entry()
        started_now = self._bluetooth_task is None
        if self._bluetooth_task is None:
            self._bluetooth_task = self.hass.async_create_task(async_probe_bluetooth(self.hass, entry.unique_id or ""))
        task = self._bluetooth_task
        if not task.done():
            return self.async_show_progress(
                step_id="reconfigure_bluetooth",
                progress_action="bluetooth_probing",
                progress_task=task,
                description_placeholders={"serial": entry.unique_id or ""},
            )
        self._bluetooth_task = None
        try:
            self._bluetooth_result = task.result()
        except Exception:  # noqa: BLE001 - last handler of a flow step, logged with its traceback
            LOGGER.exception("Unexpected error while probing the Balancer over Bluetooth")
            self._bluetooth_result = BluetoothProbeResult(error="cannot_connect_bluetooth")
        if started_now:
            return await self.async_step_reconfigure_bluetooth_finish()
        return self.async_show_progress_done(next_step_id="reconfigure_bluetooth_finish")

    async def async_step_reconfigure_bluetooth_finish(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Save the Bluetooth address of the Balancer that answered with the entry's serial."""
        entry = self._get_reconfigure_entry()
        result = self._bluetooth_result or BluetoothProbeResult(error="cannot_connect_bluetooth")
        if result.address is None:
            reason = result.error or "cannot_connect_bluetooth"
            return self.async_abort(
                reason=reason,
                description_placeholders={"found": result.found, "expected": entry.unique_id or ""}
                if reason == "wrong_device"
                else None,
            )
        data = {
            key: value for key, value in entry.data.items() if key not in (CONF_RELAY_SOURCE, CONF_BLUETOOTH_ADDRESS)
        }
        data[CONF_BLUETOOTH_ADDRESS] = result.address
        return self.async_update_reload_and_abort(entry, data=data)

    async def async_step_reconfigure_finish(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Save only if the same Balancer answered."""
        if not self._detected_serials:
            return self.async_abort(reason="no_device_found")
        entry = self._get_reconfigure_entry()
        expected = entry.unique_id or ""
        found = expected if expected in self._detected_serials else self._detected_serials[0]
        await self.async_set_unique_id(found, raise_on_progress=False)
        self._abort_if_unique_id_mismatch(
            reason="wrong_device",
            description_placeholders={"found": found, "expected": expected},
        )
        data = {
            key: value for key, value in entry.data.items() if key not in (CONF_RELAY_SOURCE, CONF_BLUETOOTH_ADDRESS)
        }
        if self._relay_source:
            data[CONF_RELAY_SOURCE] = self._relay_source
        return self.async_update_reload_and_abort(entry, data=data)

    def _relay_schema(self, current: str | None) -> probatio.Schema:
        """Return the relay address form, prefilled with the current address."""
        return self.add_suggested_values_to_schema(RELAY_SCHEMA, {CONF_RELAY_SOURCE: current} if current else None)

    async def _async_listen_through_relay(self, user_input: dict[str, Any]) -> config_entries.ConfigFlowResult | None:
        """Start listening through the entered relay, or return None when the address is not valid."""
        relay = user_input[CONF_RELAY_SOURCE].strip()
        if not _valid_relay_source(relay):
            return None
        await self._cancel_scan()
        self._relay_source = relay
        return await self.async_step_relay_scanning()

    async def _async_scan_progress(self, step_id: str) -> config_entries.ConfigFlowResult | None:
        """Show the scan's progress, or None once its serials are in _detected_serials.

        A listener that cannot be opened shows the error form directly: progress_done would hand the input of the
        previous step on to it.
        """
        scan_task = self._scan_task or await self._start_scan()
        if scan_task is None:
            return await self.async_step_connection_error()
        if not scan_task.done():
            return self.async_show_progress(
                step_id=step_id,
                progress_action=step_id,
                progress_task=scan_task,
                description_placeholders={"relay": self._relay_source} if self._relay_source else None,
            )
        self._detected_serials = await self._finish_scan(scan_task)
        return None

    async def _start_scan(self) -> asyncio.Task[list[str]] | None:
        """Subscribe a listener (multicast, or relay mode if a relay is set) and start the scan.

        Returns the scan task, or None when the listener could not be opened.
        """
        listener = self._listener = UDPBalancerListener(
            self.hass,
            DEFAULT_MULTICAST_GROUP,
            DEFAULT_MULTICAST_PORT,
            serial=None,
            relay_source=self._relay_source,
        )
        try:
            await listener.start()
        except OSError:
            await self._stop_listener()
            return None
        if self._listener is not listener:
            # async_remove ran while start() was awaiting; its stop() came too early to unsubscribe.
            await listener.stop()
            return None
        self._listen_address = listener.bind_address
        self._scan_task = self.hass.async_create_task(self._do_scan())
        return self._scan_task

    async def _finish_scan(self, scan_task: asyncio.Task[list[str]]) -> list[str]:
        """Collect scan results and release the listener."""
        try:
            serials = scan_task.result()
        except Exception:  # noqa: BLE001
            serials = []
        self._scan_task = None
        await self._stop_listener()
        return serials

    async def _cancel_scan(self) -> None:
        """Cancel any running scan and release the listener."""
        if self._scan_task is not None and not self._scan_task.done():
            self._scan_task.cancel()
        self._scan_task = None
        await self._stop_listener()

    async def _do_scan(self) -> list[str]:
        """Run the full two-phase scan: 2s initial, then auto-extend 8s.

        Always waits the full window so multiple devices can be discovered.
        Returns list of unique serial numbers found, empty if none.
        """
        if self._listener is None:
            return []

        await asyncio.sleep(SCAN_TIMEOUT_INITIAL)
        serials = self._listener.get_all_serials()
        if serials:
            return serials

        await asyncio.sleep(SCAN_TIMEOUT_RETRY)
        return self._listener.get_all_serials()

    async def _stop_listener(self) -> None:
        """Stop and discard the active listener."""
        if self._listener is not None:
            await self._listener.stop()
            self._listener = None


__all__ = ["DEFABalancerConfigFlowHandler"]
