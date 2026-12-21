"""Tests for the config entry migration to serial-based unique IDs."""

from typing import Any

import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.defa_balancer import async_migrate_entry
from custom_components.defa_balancer.const import CONF_BLUETOOTH_ADDRESS, CONF_RELAY_SOURCE, CONF_SERIAL, DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from tests.test_constants import FAKE_RELAY_IP, FAKE_SERIAL

KEYS = ("l1", "l2", "l3", "l1_power", "l2_power", "l3_power", "total_power", "firmware")


def _version_1_entry(hass: HomeAssistant, **route: str) -> MockConfigEntry:
    """Add an entry as 1.2.0 stored it, plus a route where given."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=FAKE_SERIAL,
        version=1,
        data={
            "multicast_group": "234.222.250.1",
            "multicast_port": 57082,
            "update_interval": 10,
            CONF_SERIAL: FAKE_SERIAL,
            **route,
        },
        options={"phase_voltage": 240},
    )
    entry.add_to_hass(hass)
    return entry


def _register_version_1_entities(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    """Register the entities under entry_id-based unique IDs, as renamed by the user; return entity IDs by key."""
    registry = er.async_get(hass)
    return {
        key: registry.async_get_or_create(
            "sensor", DOMAIN, f"{entry.entry_id}_{key}", config_entry=entry, suggested_object_id=f"my_own_{key}"
        ).entity_id
        for key in (*KEYS, "packet_count")
    }


def _entity_ids(hass: HomeAssistant, entry: MockConfigEntry) -> dict[str, str]:
    return {
        entity.unique_id: entity.entity_id
        for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }


@pytest.mark.integration
async def test_setup_migrates_a_version_1_entry_and_keeps_its_entities(
    hass: HomeAssistant, enable_custom_integrations: None, mock_api: Any
) -> None:
    """The entities of 1.2.0 carry on under the same entity IDs, with no duplicates beside them."""
    entry = _version_1_entry(hass)
    before = _register_version_1_entities(hass, entry)
    packet_count = before.pop("packet_count")

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, 1)
    assert entry.data == {CONF_SERIAL: FAKE_SERIAL}
    assert entry.options == {"phase_voltage": 240}
    after = _entity_ids(hass, entry)
    assert {f"{FAKE_SERIAL}_{key}": entity_id for key, entity_id in before.items()}.items() <= after.items()
    assert set(after) - {f"{FAKE_SERIAL}_{key}" for key in KEYS} == {f"{FAKE_SERIAL}_connection"}
    assert er.async_get(hass).async_get(packet_count) is None
    state = hass.states.get(before["l1"])
    assert state is not None
    assert state.state not in ("unavailable", "unknown")


@pytest.mark.unit
@pytest.mark.parametrize(
    "route",
    [{CONF_RELAY_SOURCE: FAKE_RELAY_IP}, {CONF_BLUETOOTH_ADDRESS: "AA:BB:CC:DD:EE:FF"}],
    ids=["relay", "bluetooth"],
)
async def test_migration_keeps_the_route(hass: HomeAssistant, route: dict[str, str]) -> None:
    """A relay or Bluetooth entry keeps its address."""
    entry = _version_1_entry(hass, **route)
    _register_version_1_entities(hass, entry)

    await async_migrate_entry(hass, entry)

    assert entry.data == {CONF_SERIAL: FAKE_SERIAL, **route}
    assert set(_entity_ids(hass, entry)) == {f"{FAKE_SERIAL}_{key}" for key in KEYS}


@pytest.mark.unit
async def test_migration_twice_changes_nothing(hass: HomeAssistant) -> None:
    """A second run, on a version 2 entry or after an interrupted first one, leaves the result as it is."""
    entry = _version_1_entry(hass)
    _register_version_1_entities(hass, entry)
    await async_migrate_entry(hass, entry)
    migrated, data = _entity_ids(hass, entry), dict(entry.data)

    await async_migrate_entry(hass, entry)
    hass.config_entries.async_update_entry(entry, version=1)
    await async_migrate_entry(hass, entry)

    assert entry.version == 2
    assert _entity_ids(hass, entry) == migrated
    assert entry.data == data


@pytest.mark.unit
async def test_migration_keeps_the_old_entity_when_its_new_id_is_taken(hass: HomeAssistant) -> None:
    """Where the serial-based entity already exists, it gives way to the 1.x entity and its history."""
    entry = _version_1_entry(hass)
    kept = _register_version_1_entities(hass, entry)["l1"]
    registry = er.async_get(hass)
    taken = registry.async_get_or_create("sensor", DOMAIN, f"{FAKE_SERIAL}_l1", config_entry=entry).entity_id

    await async_migrate_entry(hass, entry)

    assert registry.async_get(taken) is None
    assert _entity_ids(hass, entry)[f"{FAKE_SERIAL}_l1"] == kept
