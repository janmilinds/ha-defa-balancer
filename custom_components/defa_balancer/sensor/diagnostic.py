"""DEFA Balancer diagnostic sensors."""

from dataclasses import dataclass
from typing import Any

from custom_components.defa_balancer.const import CONNECTIONS, DATA_CONNECTION, DATA_FIRMWARE, DATA_PACKET_COUNT
from custom_components.defa_balancer.entity import DEFABalancerEntity
from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorEntityDescription
from homeassistant.const import EntityCategory


@dataclass(frozen=True, kw_only=True)
class DEFABalancerDiagnosticSensorEntityDescription(SensorEntityDescription):
    """Describes a diagnostic sensor and whether it stays available while the Balancer is unreachable."""

    available_while_unreachable: bool = False


DIAGNOSTIC_ENTITY_DESCRIPTIONS = (
    DEFABalancerDiagnosticSensorEntityDescription(
        key=DATA_FIRMWARE,
        translation_key="firmware",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    DEFABalancerDiagnosticSensorEntityDescription(
        key=DATA_PACKET_COUNT,
        translation_key="packet_count",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
    ),
    DEFABalancerDiagnosticSensorEntityDescription(
        key=DATA_CONNECTION,
        translation_key="connection",
        device_class=SensorDeviceClass.ENUM,
        options=CONNECTIONS,
        entity_category=EntityCategory.DIAGNOSTIC,
        available_while_unreachable=True,
    ),
)


class DEFABalancerDiagnosticSensor(SensorEntity, DEFABalancerEntity):
    """DEFA Balancer diagnostic sensor for diagnostic fields."""

    entity_description: DEFABalancerDiagnosticSensorEntityDescription

    @property
    def available(self) -> bool:
        """Return whether the sensor has a value to show, also while the Balancer is unreachable when described so."""
        if self.entity_description.available_while_unreachable:
            return self.coordinator.data is not None
        return super().available

    @property
    def native_value(self) -> Any | None:
        """Return diagnostic sensor value from coordinator data."""
        if not self.coordinator.data:
            return None
        return self.coordinator.data.get(self.entity_description.key)
