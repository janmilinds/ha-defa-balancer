"""Set up DEFA Balancer integration."""

from datetime import timedelta
from typing import TYPE_CHECKING

from homeassistant.const import Platform
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.components import network

from .const import (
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
from .coordinator import DEFABalancerDataUpdateCoordinator, UDPBalancerListener, device_unreachable_issue_id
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
    relay_source = (entry.options.get(CONF_RELAY_SOURCE) or "").strip() or None
    bind_address = None
    if relay_source:
        bind_address = await network.async_get_source_ip(hass, target_ip=relay_source)
        LOGGER.info("Relay mode: listening on %s, accepting only %s", bind_address, relay_source)
    
    listener = UDPBalancerListener(
        multicast_group=entry.data.get(CONF_MULTICAST_GROUP, DEFAULT_MULTICAST_GROUP),
        multicast_port=entry.data.get(CONF_MULTICAST_PORT, DEFAULT_MULTICAST_PORT),
        serial=entry.data.get(CONF_SERIAL),
        relay_source=relay_source,
        bind_address=bind_address,
    )
    try:
        await listener.start()
    except OSError as err:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="cannot_listen",
            translation_placeholders={"error": str(err)},
        ) from err
    entry.async_on_unload(listener.stop)

    if not await listener.wait_for_packet(timeout=5.0):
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
