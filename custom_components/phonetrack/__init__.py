"""The PhoneTrack integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import (
    CONF_DEVICES,
    CONF_RECONNECT_INTERVAL,
    DEFAULT_RECONNECT_INTERVAL,
    DOMAIN,
)
from .device_tracker import PhoneTrackDataUpdateCoordinator

PLATFORMS = [Platform.DEVICE_TRACKER, Platform.SENSOR]
_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up PhoneTrack from a config entry."""
    # One coordinator per entry, shared by all platforms
    coordinator = PhoneTrackDataUpdateCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    entry.async_on_unload(entry.add_update_listener(async_update_options))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        hass.data[DOMAIN].pop(entry.entry_id)
    return unload_ok


async def async_update_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the config entry when it is updated."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate old config entry."""
    _LOGGER.debug(
        "Migrating from entry version %s.%s", entry.version, entry.minor_version
    )

    if entry.version > 1:
        # We don't support newer major versions than 1
        _LOGGER.error("Unsupported entry version: %s", entry.version)
        return False

    if entry.version == 1 and entry.minor_version < 1:
        # Migrate from legacy format to new format
        new_data = {**entry.data}

        # Add default reconnect interval if not present
        if CONF_RECONNECT_INTERVAL not in new_data:
            new_data[CONF_RECONNECT_INTERVAL] = DEFAULT_RECONNECT_INTERVAL
            _LOGGER.debug("Added default reconnect interval")

        # Convert devices from comma separated string to list (legacy format)
        devices = new_data.get(CONF_DEVICES, [])
        if isinstance(devices, str):
            new_data[CONF_DEVICES] = [
                device.strip() for device in devices.split(",") if device.strip()
            ]
            _LOGGER.debug("Converted devices string to list")

        hass.config_entries.async_update_entry(
            entry,
            data=new_data,
            version=1,
            minor_version=1,
        )

        _LOGGER.info("Migration to version 1.1 complete")

    return True
