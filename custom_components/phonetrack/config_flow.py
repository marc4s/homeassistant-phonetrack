"""Config flow for PhoneTrack."""

from __future__ import annotations

import logging
from typing import Any

import requests
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_DEVICES, CONF_NAME, CONF_TOKEN, CONF_URL
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.redact import async_redact_data

from .const import (
    CONF_MAX_GPS_ACCURACY,
    CONF_RECONNECT_INTERVAL,
    CONF_UPDATE_TIME_MINUTES,
    CONF_UPDATE_TIME_SECONDS,
    CONF_VERIFY_SSL,
    DEFAULT_MAX_GPS_ACCURACY,
    DEFAULT_NAME,
    DEFAULT_RECONNECT_INTERVAL,
    DEFAULT_UPDATE_TIME_MINUTES,
    DEFAULT_UPDATE_TIME_SECONDS,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

# Config keys whose values must never end up in a log
REDACT_KEYS = {CONF_TOKEN}

API_ENDPOINT = "apps/phonetrack/api/getlastpositions"

DATA_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_NAME, default=DEFAULT_NAME): str,
        vol.Required(CONF_URL): str,
        vol.Required(CONF_TOKEN): str,
        vol.Optional(CONF_VERIFY_SSL, default=DEFAULT_VERIFY_SSL): bool,
        vol.Optional(
            CONF_RECONNECT_INTERVAL, default=DEFAULT_RECONNECT_INTERVAL
        ): vol.Coerce(int),
        vol.Optional(
            CONF_UPDATE_TIME_MINUTES, default=DEFAULT_UPDATE_TIME_MINUTES
        ): vol.Coerce(int),
        vol.Optional(
            CONF_UPDATE_TIME_SECONDS, default=DEFAULT_UPDATE_TIME_SECONDS
        ): vol.Coerce(int),
        vol.Optional(
            CONF_MAX_GPS_ACCURACY, default=DEFAULT_MAX_GPS_ACCURACY
        ): vol.Coerce(float),
    }
)


def _get_json(url: str, token: str, verify_ssl: bool) -> dict[str, Any]:
    """Fetch the getlastpositions JSON from the server (runs in an executor).

    The token is appended as last path part, matching the PhoneTrack API.
    """
    response = requests.get(
        f"{url.rstrip('/')}/{token}",
        timeout=10,
        verify=verify_ssl,
    )
    response.raise_for_status()
    return response.json()


def _clean_error(err: Exception, token: str) -> str:
    """Return an exception message with the token redacted."""
    return str(err).replace(token, "***")


async def async_test_url(
    hass: HomeAssistant, url: str, token: str, verify_ssl: bool
) -> tuple[bool, str]:
    """Test a URL and return (success, error_message)."""
    try:
        url = url.rstrip("/")
        _LOGGER.debug("Testing URL: %s", url)
        data = await hass.async_add_executor_job(_get_json, url, token, verify_ssl)
        if token in data:
            _LOGGER.debug("Successfully connected to URL: %s", url)
            return True, ""
        _LOGGER.debug("Token not found in response for %s", url)
        return False, "Token not found in server response"
    except requests.exceptions.RequestException as err:
        _LOGGER.debug("Failed to connect to %s: %s", url, err)
        return False, _clean_error(err, token)
    except ValueError as err:
        _LOGGER.debug("Invalid JSON response from %s: %s", url, err)
        return False, str(err)


def _build_url_variants(base_url: str) -> list[str]:
    """Build the list of candidate endpoint URLs from a user supplied base URL."""
    base_url = base_url.strip().rstrip("/")
    if not base_url:
        raise InvalidUrl("URL is empty")

    if base_url.startswith(("http://", "https://")):
        candidates = [base_url]
    else:
        # No scheme given: try https first, then http
        candidates = [f"https://{base_url}", f"http://{base_url}"]

    variants: list[str] = []
    for candidate in candidates:
        if "index.php" in candidate or "/api/" in candidate:
            # Looks like a full endpoint URL, use it as-is
            variants.append(candidate)
        else:
            variants.append(f"{candidate}/index.php/{API_ENDPOINT}")
            variants.append(f"{candidate}/{API_ENDPOINT}")

    # Remove duplicates while preserving order
    seen: set[str] = set()
    return [url for url in variants if not (url in seen or seen.add(url))]


async def async_test_url_with_fallback(
    hass: HomeAssistant, base_url: str, token: str, verify_ssl: bool
) -> tuple[bool, str, str]:
    """Try multiple URL formats and return (success, actual_url, error_message)."""
    try:
        url_variants = _build_url_variants(base_url)
    except InvalidUrl as err:
        _LOGGER.error("Invalid URL: %s", err)
        return False, "", str(err)

    _LOGGER.debug("URL variants to try: %s", url_variants)

    last_error = "No URL variants to try"
    for url in url_variants:
        success, error_message = await async_test_url(hass, url, token, verify_ssl)
        if success:
            _LOGGER.info("Successfully connected using URL: %s", url)
            return True, url, ""
        last_error = error_message

    _LOGGER.error("All URL attempts failed: %s", last_error)
    return False, "", last_error


async def async_get_available_devices(
    hass: HomeAssistant, url: str, token: str, verify_ssl: bool = True
) -> list[str]:
    """Get available devices from the PhoneTrack server.

    Raises CannotConnect when the server cannot be reached or the token is
    not accepted, so the config flow shows an error instead of silently
    storing an empty device list.
    """
    _LOGGER.debug("Fetching devices from %s with verify_ssl=%s", url, verify_ssl)
    if not url.endswith("/getlastpositions"):
        url = url.rstrip("/") + "/getlastpositions"

    try:
        data = await hass.async_add_executor_job(_get_json, url, token, verify_ssl)
    except requests.exceptions.RequestException as err:
        raise CannotConnect(f"Could not fetch devices: {_clean_error(err, token)}") from err
    except ValueError as err:
        raise CannotConnect(f"Invalid JSON response from server: {err}") from err

    if token not in data:
        raise CannotConnect("Token not found in server response")

    devices = list(data[token].keys())
    _LOGGER.debug("Found %d devices", len(devices))
    return devices


async def validate_input(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, str]:
    """Validate the user input allows us to connect.

    Data has the keys from DATA_SCHEMA with values provided by the user.
    """
    url = data[CONF_URL]
    token = data[CONF_TOKEN]
    verify_ssl = data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
    _LOGGER.debug("validate_input with url=%s, verify_ssl=%s", url, verify_ssl)

    # Test connection to PhoneTrack server with URL fallback
    success, actual_url, error_msg = await async_test_url_with_fallback(
        hass, url, token, verify_ssl
    )

    if not success:
        _LOGGER.error("Connection test failed: %s", error_msg)
        raise CannotConnect(error_msg)

    _LOGGER.info("Successfully connected to PhoneTrack at %s", actual_url)

    # Use the configured name as title, fallback to the default name
    name = data.get(CONF_NAME, "").strip() or DEFAULT_NAME

    # Return the actual working URL
    return {"title": name, "actual_url": actual_url}


class PhoneTrackConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for PhoneTrack."""

    VERSION = 1
    MINOR_VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the initial step."""
        _LOGGER.debug(
            "async_step_user called with: %s",
            async_redact_data(user_input, REDACT_KEYS),
        )
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                info = await validate_input(self.hass, user_input)
                devices = await async_get_available_devices(
                    self.hass,
                    info["actual_url"],
                    user_input[CONF_TOKEN],
                    user_input.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
                )
            except CannotConnect as err:
                _LOGGER.error("Cannot connect to PhoneTrack server: %s", err)
                errors["base"] = "cannot_connect"
            except InvalidUrl as err:
                _LOGGER.error("Invalid URL: %s", err)
                errors["base"] = "invalid_url"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected error during configuration")
                errors["base"] = "unknown"
            else:
                user_input[CONF_DEVICES] = devices
                user_input[CONF_NAME] = info["title"]
                user_input[CONF_URL] = info["actual_url"]
                _LOGGER.info(
                    "Configuration successful. URL: %s, Devices: %d, Name: %s",
                    user_input[CONF_URL],
                    len(devices),
                    info["title"],
                )
                return self.async_create_entry(
                    title=info["title"],
                    data=user_input,
                )

        _LOGGER.debug("Showing form with errors: %s", errors)
        return self.async_show_form(
            step_id="user", data_schema=DATA_SCHEMA, errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle reconfiguration of the integration."""
        entry_id = self.context.get("entry_id")
        if entry_id is None:
            _LOGGER.error("No entry_id provided for reconfigure")
            return self.async_abort(reason="no_entry_id")

        reconfigure_entry = self.hass.config_entries.async_get_entry(entry_id)
        if reconfigure_entry is None:
            _LOGGER.error("Entry not found for reconfigure: %s", entry_id)
            return self.async_abort(reason="entry_not_found")

        _LOGGER.debug(
            "Reconfigure entry data: %s",
            async_redact_data(reconfigure_entry.data, REDACT_KEYS),
        )

        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                info = await validate_input(self.hass, user_input)
                devices = await async_get_available_devices(
                    self.hass,
                    info["actual_url"],
                    user_input[CONF_TOKEN],
                    user_input.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL),
                )
            except CannotConnect as err:
                _LOGGER.error("Cannot connect to PhoneTrack server during reconfigure: %s", err)
                errors["base"] = "cannot_connect"
            except InvalidUrl as err:
                _LOGGER.error("Invalid URL during reconfiguration: %s", err)
                errors["base"] = "invalid_url"
            except Exception:  # pylint: disable=broad-except
                _LOGGER.exception("Unexpected error during reconfiguration")
                errors["base"] = "unknown"
            else:
                user_input[CONF_DEVICES] = devices
                user_input[CONF_URL] = info["actual_url"]
                _LOGGER.info(
                    "Reconfiguration successful. URL: %s, Devices: %d",
                    user_input[CONF_URL],
                    len(devices),
                )
                self.hass.config_entries.async_update_entry(
                    reconfigure_entry,
                    data=user_input,
                )
                return self.async_abort(
                    reason="reconfigure_successful",
                    description_placeholders={"name": reconfigure_entry.title},
                )

        # Pre-populate the form with the stored values
        data_schema = self.add_suggested_values_to_schema(
            DATA_SCHEMA, reconfigure_entry.data
        )

        _LOGGER.debug("Showing reconfigure form with errors: %s", errors)
        return self.async_show_form(
            step_id="reconfigure", data_schema=data_schema, errors=errors
        )


class CannotConnect(HomeAssistantError):
    """Error to indicate we cannot connect to the PhoneTrack server."""


class InvalidUrl(HomeAssistantError):
    """Error to indicate the URL is invalid."""
