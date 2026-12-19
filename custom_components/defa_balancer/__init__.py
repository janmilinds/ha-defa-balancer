"""Set up DEFA Balancer integration."""

from datetime import timedelta
from typing import TYPE_CHECKING

from homeassistant.components import bluetooth
from homeassistant.const import Platform
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import (
    BLUETOOTH_DOCS_URL,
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
    ISSUE_ID_BLUETOOTH_UNAVAILABLE_PREFIX,
    LOGGER,
)
from .coordinator import (
    BluetoothBalancerListener,
    BufferedBalancerListener,
    DEFABalancerDataUpdateCoordinator,
    UDPBalancerListener,
    device_unreachable_issue_id,
)
from .data import DEFABalancerData

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .data import DEFABalancerConfigEntry

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
]

# This integration is configured via config entries only
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the integration from YAML (config-entry only)."""
    _delete_orphaned_issues(hass)
    return True


def _delete_orphaned_issues(hass: HomeAssistant) -> None:
    """Delete device unreachable issues left behind by entries removed before async_remove_entry existed."""
    prefix = device_unreachable_issue_id("")
    current = {device_unreachable_issue_id(entry.entry_id) for entry in hass.config_entries.async_entries(DOMAIN)}
    for domain, issue_id in list(ir.async_get(hass).issues):
        if domain == DOMAIN and issue_id.startswith(prefix) and issue_id not in current:
            ir.async_delete_issue(hass, DOMAIN, issue_id)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: DEFABalancerConfigEntry,
) -> None:
    """Set up DEFA Balancer from a config entry."""
    listener = _create_listener(hass, entry)
    try:
        await listener.start()
    except OSError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_listen",
            translation_placeholders={"error": str(err)},
        ) from err
    entry.async_on_unload(listener.stop)

    if not await listener.wait_for_packet(timeout=listener.first_packet_timeout):
        raise ConfigEntryNotReady(translation_domain=DOMAIN, translation_key="device_unreachable")

    coordinator = DEFABalancerDataUpdateCoordinator(
        hass=hass,
        logger=LOGGER,
        name=DOMAIN,
        update_interval=timedelta(seconds=entry.data.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_SECONDS)),
        listener=listener,
        config_entry=entry,
    )

    entry.runtime_data = DEFABalancerData(
        listener=listener,
        coordinator=coordinator,
    )

    await coordinator.async_config_entry_first_refresh()

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)


def _create_listener(hass: HomeAssistant, entry: DEFABalancerConfigEntry) -> BufferedBalancerListener:
    """Return the listener for the entry's route: Bluetooth when it has an address, UDP otherwise.

    Raises ConfigEntryNotReady when the route is Bluetooth and the Balancer cannot be connected to now.
    """
    address: str | None = entry.data.get(CONF_BLUETOOTH_ADDRESS)
    serial: str = entry.data.get(CONF_SERIAL) or entry.unique_id or ""
    issue_id = f"{ISSUE_ID_BLUETOOTH_UNAVAILABLE_PREFIX}_{entry.entry_id}"
    if address and "bluetooth" not in hass.config.components:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            config_entry_id=entry.entry_id,
            is_fixable=False,
            learn_more_url=BLUETOOTH_DOCS_URL,
            severity=ir.IssueSeverity.ERROR,
            translation_key="bluetooth_unavailable",
            translation_placeholders={"serial": serial},
        )
        raise ConfigEntryNotReady(translation_domain=DOMAIN, translation_key="bluetooth_unavailable")
    ir.async_delete_issue(hass, DOMAIN, issue_id)

    if address:
        if not bluetooth.async_address_present(hass, address, connectable=True):
            raise ConfigEntryNotReady(translation_domain=DOMAIN, translation_key="bluetooth_out_of_range")
        return BluetoothBalancerListener(hass, entry, address, serial)
    return UDPBalancerListener(
        hass,
        multicast_group=entry.data.get(CONF_MULTICAST_GROUP, DEFAULT_MULTICAST_GROUP),
        multicast_port=entry.data.get(CONF_MULTICAST_PORT, DEFAULT_MULTICAST_PORT),
        serial=entry.data.get(CONF_SERIAL),
        relay_source=entry.data.get(CONF_RELAY_SOURCE),
    )


async def async_unload_entry(
    hass: HomeAssistant,
    entry: DEFABalancerConfigEntry,
) -> None:
    """Unload a config entry; the listener stops through its unload callback."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant,
    entry: DEFABalancerConfigEntry,
) -> None:
    """Delete the entry's device unreachable issue, which has no fix flow to dismiss it."""
    ir.async_delete_issue(hass, DOMAIN, device_unreachable_issue_id(entry.entry_id))
