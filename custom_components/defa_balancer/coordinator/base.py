"""DataUpdateCoordinator for DEFA Balancer multicast data."""

from collections.abc import Mapping
from datetime import timedelta
from logging import Logger
from time import monotonic
from typing import TYPE_CHECKING, Any

from custom_components.defa_balancer.const import (
    CONF_BLUETOOTH_ADDRESS,
    CONF_PHASE_VOLTAGE,
    CONF_RELAY_SOURCE,
    CONNECTION_BLUETOOTH,
    CONNECTION_MULTICAST,
    CONNECTION_RELAY,
    DATA_CONNECTION,
    DATA_FIRMWARE,
    DATA_L1,
    DATA_L1_POWER,
    DATA_L2,
    DATA_L2_POWER,
    DATA_L3,
    DATA_L3_POWER,
    DATA_PACKET_COUNT,
    DATA_TOTAL_POWER,
    DEFAULT_OFFLINE_REPAIRS_THRESHOLD_SECONDS,
    DEFAULT_PHASE_VOLTAGE,
    DEFAULT_UNAVAILABLE_TIMEOUT_SECONDS,
    DOMAIN,
    ISSUE_ID_DEVICE_UNREACHABLE_PREFIX,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .listeners import BalancerListener

if TYPE_CHECKING:
    from custom_components.defa_balancer.data import DEFABalancerConfigEntry


def connection_type(data: Mapping[str, Any]) -> str:
    """Return how the Balancer of an entry with *data* is read: bluetooth, relay or multicast."""
    if data.get(CONF_BLUETOOTH_ADDRESS):
        return CONNECTION_BLUETOOTH
    if data.get(CONF_RELAY_SOURCE):
        return CONNECTION_RELAY
    return CONNECTION_MULTICAST


def device_unreachable_issue_id(entry_id: str) -> str:
    """Return the device unreachable issue ID for a config entry."""
    return f"{ISSUE_ID_DEVICE_UNREACHABLE_PREFIX}_{entry_id}"


class DEFABalancerDataUpdateCoordinator(DataUpdateCoordinator[dict[str, float | int | str]]):
    """Coordinate packet aggregation for entity updates."""

    config_entry: DEFABalancerConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        logger: Logger,
        name: str,
        update_interval: timedelta,
        listener: BalancerListener,
        config_entry: DEFABalancerConfigEntry,
    ) -> None:
        """Initialize coordinator instance."""
        super().__init__(
            hass=hass,
            logger=logger,
            name=name,
            update_interval=update_interval,
            config_entry=config_entry,
        )
        self._listener = listener
        self._offline_since: float | None = None
        self._offline_issue_created = ir.async_get(hass).async_get_issue(DOMAIN, self._offline_issue_id) is not None

    @property
    def _offline_issue_id(self) -> str:
        """Return issue ID scoped to the config entry."""
        return device_unreachable_issue_id(self.config_entry.entry_id)

    def _track_unavailable_state(self) -> None:
        """Track continuous offline state and create an error issue if needed."""
        now = monotonic()
        if self._offline_since is None:
            self._offline_since = now

        if self._offline_issue_created:
            return

        if now - self._offline_since < DEFAULT_OFFLINE_REPAIRS_THRESHOLD_SECONDS:
            return

        relay: str | None = self.config_entry.data.get(CONF_RELAY_SOURCE)
        translation_key = "device_unreachable"
        placeholders: dict[str, str] | None = None
        if self.config_entry.data.get(CONF_BLUETOOTH_ADDRESS):
            translation_key = "device_unreachable_bluetooth"
        elif relay:
            translation_key = "device_unreachable_relay"
            placeholders = {"relay": relay}
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            self._offline_issue_id,
            data={"entry_id": self.config_entry.entry_id},
            is_fixable=False,
            is_persistent=True,
            severity=ir.IssueSeverity.ERROR,
            translation_key=translation_key,
            translation_placeholders=placeholders,
        )
        self._offline_issue_created = True

    def _clear_unavailable_state(self) -> None:
        """Clear offline tracking and remove existing error issue on recovery."""
        issue_registry = ir.async_get(self.hass)
        issue_exists = issue_registry.async_get_issue(DOMAIN, self._offline_issue_id) is not None

        if self._offline_since is None and not self._offline_issue_created and not issue_exists:
            return

        self._offline_since = None

        if issue_exists:
            ir.async_delete_issue(
                self.hass,
                DOMAIN,
                self._offline_issue_id,
            )
            self._offline_issue_created = False
        else:
            self._offline_issue_created = False

    async def _async_update_data(self) -> dict[str, float | int | str]:
        """Aggregate latest packet values for sensors."""
        packets = self._listener.get_latest(max_age=DEFAULT_UNAVAILABLE_TIMEOUT_SECONDS)
        if not packets:
            self._track_unavailable_state()
            last_packet_age = self._listener.get_last_packet_age()
            if last_packet_age is None:
                raise UpdateFailed(translation_domain=DOMAIN, translation_key="no_data")

            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="stale_data",
                translation_placeholders={
                    "timeout": str(DEFAULT_UNAVAILABLE_TIMEOUT_SECONDS),
                    "age": f"{last_packet_age:.0f}",
                },
            )

        self._clear_unavailable_state()

        packet_count = len(packets)
        l1 = sum(packet.l1 for packet in packets) / packet_count
        l2 = sum(packet.l2 for packet in packets) / packet_count
        l3 = sum(packet.l3 for packet in packets) / packet_count

        phase_voltage = int(self.config_entry.options.get(CONF_PHASE_VOLTAGE, DEFAULT_PHASE_VOLTAGE))

        l1_power = l1 * phase_voltage
        l2_power = l2 * phase_voltage
        l3_power = l3 * phase_voltage

        return {
            DATA_L1: round(l1, 3),
            DATA_L2: round(l2, 3),
            DATA_L3: round(l3, 3),
            DATA_L1_POWER: round(l1_power, 1),
            DATA_L2_POWER: round(l2_power, 1),
            DATA_L3_POWER: round(l3_power, 1),
            DATA_TOTAL_POWER: round(l1_power + l2_power + l3_power, 1),
            DATA_FIRMWARE: packets[-1].firmware,
            DATA_PACKET_COUNT: packet_count,
            DATA_CONNECTION: connection_type(self.config_entry.data),
        }
