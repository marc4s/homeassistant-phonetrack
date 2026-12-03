"""Support for PhoneTrack device tracking."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import requests
from homeassistant.components.device_tracker import TrackerEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .const import (
    CONF_DEVICES,
    CONF_MAX_GPS_ACCURACY,
    CONF_RECONNECT_INTERVAL,
    CONF_TOKEN,
    CONF_URL,
    CONF_UPDATE_TIME_MINUTES,
    CONF_UPDATE_TIME_SECONDS,
    CONF_VERIFY_SSL,
    DEFAULT_MAX_GPS_ACCURACY,
    DEFAULT_RECONNECT_INTERVAL,
    DEFAULT_UPDATE_TIME_MINUTES,
    DEFAULT_UPDATE_TIME_SECONDS,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    MIN_UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)


def _to_float(value: Any, default: float | None = None) -> float | None:
    """Convert a value to float, return default when it is not a number."""
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up PhoneTrack device tracker from a config entry."""
    coordinator: PhoneTrackDataUpdateCoordinator = hass.data[DOMAIN][entry.entry_id]
    devices = entry.data.get(CONF_DEVICES, [])

    _LOGGER.debug("Configured devices: %s", devices)

    if not devices:
        _LOGGER.warning("No devices configured, no entities will be created")
        return

    if not isinstance(devices, list):
        _LOGGER.error("Devices must be a list, got %s", type(devices))
        return

    async_add_entities(
        [PhoneTrackDevice(coordinator, device, entry.entry_id) for device in devices],
        True,
    )


class PhoneTrackDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Class to manage fetching PhoneTrack data from the server."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        config = entry.data
        update_interval = max(
            timedelta(
                minutes=config.get(
                    CONF_UPDATE_TIME_MINUTES, DEFAULT_UPDATE_TIME_MINUTES
                ),
                seconds=config.get(
                    CONF_UPDATE_TIME_SECONDS, DEFAULT_UPDATE_TIME_SECONDS
                ),
            ),
            MIN_UPDATE_INTERVAL,
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=update_interval,
        )
        self.url: str = config[CONF_URL]
        self.token: str = config[CONF_TOKEN]
        self.devices: list[str] = config.get(CONF_DEVICES, [])
        self.max_gps_accuracy: float | None = config.get(
            CONF_MAX_GPS_ACCURACY, DEFAULT_MAX_GPS_ACCURACY
        )
        self.reconnect_interval: timedelta = max(
            timedelta(
                seconds=config.get(CONF_RECONNECT_INTERVAL, DEFAULT_RECONNECT_INTERVAL)
            ),
            MIN_UPDATE_INTERVAL,
        )
        self.verify_ssl: bool = config.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
        self._base_update_interval = update_interval
        self._connected = True

    async def _async_update_data(self) -> dict[str, Any]:
        """Update data from the PhoneTrack server."""

        def fetch_data() -> dict[str, Any]:
            """Fetch the latest positions from the PhoneTrack server."""
            url = self.url.rstrip("/")
            if not url.endswith("/getlastpositions"):
                url += "/getlastpositions"
            # Never log the full URL: it contains the token as last path part
            _LOGGER.debug("Fetching data from %s", url)
            response = requests.get(
                f"{url}/{self.token}", timeout=30, verify=self.verify_ssl
            )
            response.raise_for_status()
            return response.json()

        try:
            data = await self.hass.async_add_executor_job(fetch_data)
        except requests.exceptions.RequestException as err:
            self._async_set_connected(False, err)
            raise UpdateFailed(f"Error fetching PhoneTrack data: {err}") from err
        except ValueError as err:
            # Server answered but not with valid JSON
            self._async_set_connected(True)
            raise UpdateFailed(
                f"Invalid JSON data from PhoneTrack server: {err}"
            ) from err

        self._async_set_connected(True)

        if self.token not in data:
            _LOGGER.error("Server response does not contain expected token data")
            raise UpdateFailed("Missing token data in server response")

        _LOGGER.debug(
            "Successfully updated data for %d devices", len(data[self.token])
        )
        return data[self.token]

    def _async_set_connected(self, connected: bool, err: Exception | None = None) -> None:
        """Switch between the normal and the reconnect update interval."""
        if connected == self._connected:
            if not connected:
                _LOGGER.debug(
                    "Still disconnected from PhoneTrack server (retry in %s): %s",
                    self.reconnect_interval,
                    err,
                )
            return

        self._connected = connected
        if connected:
            _LOGGER.info("Reconnected to PhoneTrack server")
            self.update_interval = self._base_update_interval
        else:
            _LOGGER.warning(
                "Cannot connect to PhoneTrack server (will retry in %s): %s",
                self.reconnect_interval,
                err,
            )
            self.update_interval = self.reconnect_interval


class PhoneTrackDevice(CoordinatorEntity[PhoneTrackDataUpdateCoordinator], TrackerEntity):
    """A device tracker using PhoneTrack data."""

    _attr_has_entity_name = True
    _attr_name = None

    def __init__(
        self,
        coordinator: PhoneTrackDataUpdateCoordinator,
        device: str,
        entry_id: str,
    ) -> None:
        """Initialize the device tracker."""
        super().__init__(coordinator)
        self.device = device
        self._attr_unique_id = f"{entry_id}_{device}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self._attr_unique_id)},
            name=device,
            manufacturer="PhoneTrack",
        )

    def _device_data(self) -> dict[str, Any] | None:
        """Return the data of the tracked device, if available."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get(self.device)

    @property
    def in_zones(self) -> list[str] | None:
        """Return the zones the device is currently in."""
        # PhoneTrack doesn't provide zone information directly
        # We'll let Home Assistant determine zones based on coordinates
        return None

    @property
    def latitude(self) -> float | None:
        """Return latitude value of the device."""
        if (data := self._device_data()) is None:
            return None
        return _to_float(data.get("lat"))

    @property
    def longitude(self) -> float | None:
        """Return longitude value of the device."""
        if (data := self._device_data()) is None:
            return None
        return _to_float(data.get("lon"))

    @property
    def location_accuracy(self) -> float:
        """Return the gps accuracy of the device."""
        if (data := self._device_data()) is None:
            return 0
        return _to_float(data.get("accuracy"), 0.0)

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator.

        Skips writing the state when the fix is less accurate than configured,
        so the previous (better) position is kept.
        """
        data = self._device_data()
        max_accuracy = self.coordinator.max_gps_accuracy
        if data is not None and max_accuracy is not None:
            accuracy = _to_float(data.get("accuracy"), 0.0)
            if accuracy > max_accuracy:
                _LOGGER.info(
                    "Skipping update for %s because GPS accuracy (%s) is not met (max: %s)",
                    self.device,
                    data.get("accuracy"),
                    max_accuracy,
                )
                return

        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        """When entity is added to hass."""
        await super().async_added_to_hass()
        self._handle_coordinator_update()
