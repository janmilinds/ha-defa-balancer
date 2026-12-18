"""The Bluetooth steps of the DEFA Balancer config flow: setting up a Balancer, and moving an entry onto Bluetooth."""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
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
)
from homeassistant import config_entries
from homeassistant.components import bluetooth
from homeassistant.helpers.selector import SelectOptionDict, SelectSelector, SelectSelectorConfig

from .validators import (
    BluetoothBalancer,
    BluetoothProbeResult,
    BluetoothScanResult,
    async_probe_bluetooth,
    async_scan_bluetooth,
    async_verify_bluetooth,
)

_FAILED = BluetoothProbeResult(error="cannot_connect_bluetooth")


class DEFABalancerBluetoothFlowMixin(config_entries.ConfigFlow):
    """Bluetooth steps shared by setup and reconfigure; one Bluetooth task runs at a time."""

    def __init__(self) -> None:
        """Initialize without a Bluetooth task."""
        super().__init__()
        self._bluetooth_task: asyncio.Task[Any] | None = None
        self._bluetooth_outcome: object = None
        self._bluetooth_found: list[BluetoothBalancer] = []
        self._bluetooth_selected: BluetoothBalancer | None = None

    async def async_step_already_configured(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Only configured devices found; the flow handler implements it."""
        raise NotImplementedError

    def _bluetooth_available(self) -> bool:
        """Return True when Home Assistant has a Bluetooth adapter or proxy that can connect to devices."""
        return "bluetooth" in self.hass.config.components and bluetooth.async_scanner_count(self.hass) > 0

    def _with_bluetooth(self, *options: str) -> list[str]:
        """Return the menu *options*, with the Bluetooth scan added when Bluetooth can be used."""
        return [*options, "bluetooth_scan"] if self._bluetooth_available() else list(options)

    def _cancel_bluetooth_task(self) -> None:
        if self._bluetooth_task is not None and not self._bluetooth_task.done():
            self._bluetooth_task.cancel()
        self._bluetooth_task = None

    async def async_step_bluetooth_scan(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Look for Balancers over Bluetooth and read their serials."""
        if self._bluetooth_task is None and not self._bluetooth_available():
            return self.async_abort(reason="bluetooth_unavailable")
        return await self._async_bluetooth_progress(
            "bluetooth_scan",
            "bluetooth_scanning",
            lambda: async_scan_bluetooth(self.hass),
            "bluetooth_scan_finish",
            self.async_step_bluetooth_scan_finish,
        )

    async def async_step_bluetooth_scan_finish(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Offer the Balancers not yet configured, or say why none was found."""
        outcome = self._bluetooth_outcome
        if not isinstance(outcome, BluetoothScanResult) or not outcome.found:
            return await self.async_step_bluetooth_failed()
        configured = {entry.unique_id for entry in self.hass.config_entries.async_entries(DOMAIN)}
        self._bluetooth_found = [balancer for balancer in outcome.found if balancer.serial not in configured]
        if not self._bluetooth_found:
            return await self.async_step_already_configured()
        return await self.async_step_bluetooth_select()

    async def async_step_bluetooth_failed(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """No Balancer identified over Bluetooth: try again, scan the network, or use a relay."""
        return self.async_show_menu(step_id="bluetooth_failed", menu_options=["bluetooth_scan", "user", "relay"])

    async def async_step_bluetooth_select(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Let the user choose the Balancer, as a neighbour's may be within range too."""
        if user_input is not None:
            serial: str = user_input[CONF_SERIAL]
            await self.async_set_unique_id(serial)
            self._abort_if_unique_id_configured(description_placeholders={"serial": serial})
            self._bluetooth_selected = next(b for b in self._bluetooth_found if b.serial == serial)
            return await self.async_step_bluetooth_verify()

        options = [SelectOptionDict(value=b.serial, label=f"DEFA Balancer – {b.serial}") for b in self._bluetooth_found]
        return self.async_show_form(
            step_id="bluetooth_select",
            data_schema=probatio.Schema(
                {probatio.Required(CONF_SERIAL): SelectSelector(SelectSelectorConfig(options=options, multiple=False))}
            ),
            description_placeholders={"count": str(len(self._bluetooth_found))},
        )

    async def async_step_bluetooth_verify(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Connect to the chosen Balancer and wait for its measurements."""
        selected = self._bluetooth_selected
        if selected is None:
            return self.async_abort(reason="cannot_connect_bluetooth")
        return await self._async_bluetooth_progress(
            "bluetooth_verify",
            "bluetooth_probing",
            lambda: async_verify_bluetooth(self.hass, selected),
            "bluetooth_finish",
            self.async_step_bluetooth_finish,
            {"serial": selected.serial},
        )

    async def async_step_bluetooth_finish(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Create the entry once the chosen Balancer's measurements arrived."""
        result = self._bluetooth_outcome if isinstance(self._bluetooth_outcome, BluetoothProbeResult) else _FAILED
        selected = self._bluetooth_selected
        if result.address is None or selected is None:
            return self._async_abort_bluetooth(result, selected.serial if selected else "")
        return self.async_create_entry(
            title=f"DEFA Balancer {selected.serial}",
            data={
                CONF_BLUETOOTH_ADDRESS: result.address,
                CONF_MULTICAST_GROUP: DEFAULT_MULTICAST_GROUP,
                CONF_MULTICAST_PORT: DEFAULT_MULTICAST_PORT,
                CONF_SERIAL: selected.serial,
                CONF_UPDATE_INTERVAL: DEFAULT_UPDATE_INTERVAL_SECONDS,
            },
        )

    async def async_step_reconfigure_bluetooth(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Find the same Balancer over Bluetooth and wait for its measurements."""
        if self._bluetooth_task is None and not self._bluetooth_available():
            return self.async_abort(reason="bluetooth_unavailable")
        serial = self._get_reconfigure_entry().unique_id or ""
        return await self._async_bluetooth_progress(
            "reconfigure_bluetooth",
            "bluetooth_probing",
            lambda: async_probe_bluetooth(self.hass, serial),
            "reconfigure_bluetooth_finish",
            self.async_step_reconfigure_bluetooth_finish,
            {"serial": serial},
        )

    async def async_step_reconfigure_bluetooth_finish(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Save the Bluetooth address of the Balancer that answered with the entry's serial."""
        entry = self._get_reconfigure_entry()
        result = self._bluetooth_outcome if isinstance(self._bluetooth_outcome, BluetoothProbeResult) else _FAILED
        if result.address is None:
            return self._async_abort_bluetooth(result, entry.unique_id or "")
        data = {
            key: value for key, value in entry.data.items() if key not in (CONF_RELAY_SOURCE, CONF_BLUETOOTH_ADDRESS)
        }
        data[CONF_BLUETOOTH_ADDRESS] = result.address
        return self.async_update_reload_and_abort(entry, data=data)

    def _async_abort_bluetooth(self, result: BluetoothProbeResult, expected: str) -> config_entries.ConfigFlowResult:
        reason = result.error or "cannot_connect_bluetooth"
        return self.async_abort(
            reason=reason,
            description_placeholders={"found": result.found, "expected": expected}
            if reason == "wrong_device"
            else None,
        )

    async def _async_bluetooth_progress(
        self,
        step_id: str,
        progress_action: str,
        start: Callable[[], Coroutine[Any, Any, object]],
        next_step_id: str,
        next_step: Callable[[], Awaitable[config_entries.ConfigFlowResult]],
        placeholders: dict[str, str] | None = None,
    ) -> config_entries.ConfigFlowResult:
        """Run *start* as the flow's Bluetooth task, showing progress until it ends, then go on to *next_step*.

        A task that is already done when it starts skips the progress screen, which only a task still running may
        show.
        """
        started_now = self._bluetooth_task is None
        if self._bluetooth_task is None:
            self._bluetooth_task = self.hass.async_create_task(start())
        task = self._bluetooth_task
        if not task.done():
            return self.async_show_progress(
                step_id=step_id,
                progress_action=progress_action,
                progress_task=task,
                description_placeholders=placeholders,
            )
        self._bluetooth_task = None
        try:
            self._bluetooth_outcome = task.result()
        except Exception:  # noqa: BLE001 - last handler of a flow step, logged with its traceback
            LOGGER.exception("Unexpected error in the Bluetooth step %s", step_id)
            self._bluetooth_outcome = None
        if started_now:
            return await next_step()
        return self.async_show_progress_done(next_step_id=next_step_id)
