"""Support for PhoneTrack sensor entities."""

from __future__ import annotations

import logging

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_DEVICES, DOMAIN
from .device_tracker import PhoneTrackDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

# Sensor entity descriptions for PhoneTrack devices
SENSOR_DESCRIPTIONS = (
    SensorEntityDescription(
        key="batterylevel",
        name="Battery Level",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement="%",
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:battery",
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up PhoneTrack sensors from a config entry."""
    coordinator: PhoneTrackDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    devices = entry.data.get(CONF_DEVICES, [])

    _LOGGER.debug("Configured devices: %s", devices)

    if not devices:
        _LOGGER.warning("No devices configured, no sensor entities will be created")
        return

    async_add_entities(
        [
            PhoneTrackSensor(coordinator, device, description, entry.entry_id)
            for device in devices
            for description in SENSOR_DESCRIPTIONS
        ],
        True,
    )


class PhoneTrackSensor(
    CoordinatorEntity[PhoneTrackDataUpdateCoordinator], SensorEntity
):
    """A sensor entity using PhoneTrack data (battery level)."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: PhoneTrackDataUpdateCoordinator,
        device: str,
        description: SensorEntityDescription,
        entry_id: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.device = device
        self.entity_description = description
        self._attr_unique_id = f"{entry_id}_{device}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry_id}_{device}")},
            name=device,
            manufacturer="PhoneTrack",
        )

    @property
    def native_value(self) -> int | None:
        """Return the value of the sensor."""
        if (data := self.coordinator.data) is None or self.device not in data:
            return None
        value = data[self.device].get(self.entity_description.key)
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
