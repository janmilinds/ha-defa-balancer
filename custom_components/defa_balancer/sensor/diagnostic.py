"""DEFA Balancer diagnostic sensors."""

from typing import Any

from custom_components.defa_balancer.const import CONNECTIONS, DATA_CONNECTION, DATA_FIRMWARE, DATA_PACKET_COUNT
from custom_components.defa_balancer.entity import DEFABalancerEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription
from homeassistant.const import EntityCategory

DIAGNOSTIC_ENTITY_DESCRIPTIONS = (
    SensorEntityDescription(
        key=DATA_FIRMWARE,
        translation_key="firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    SensorEntityDescription(
        key=DATA_PACKET_COUNT,
        translation_key="packet_count",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    SensorEntityDescription(
        key=DATA_CONNECTION,
        translation_key="connection",
        device_class=SensorDeviceClass.ENUM,
        options=CONNECTIONS,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


class DEFABalancerDiagnosticSensor(SensorEntity, DEFABalancerEntity):
    """DEFA Balancer diagnostic sensor for diagnostic fields."""

    @property
    def native_value(self) -> Any | None:
        """Return diagnostic sensor value from coordinator data."""
        if not self.coordinator.data:
            return None
        return self.coordinator.data.get(self.entity_description.key)
