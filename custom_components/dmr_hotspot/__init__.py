"""Connect local WPSD Hotspots to Home Assistant."""

from pathlib import Path
import re

import voluptuous as vol

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_URL, Platform
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HotspotClient, HotspotError
from .const import CONF_AGENT_TOKEN, CONF_AGENT_URL, DOMAIN
from .coordinator import HotspotCoordinator

PLATFORMS = [Platform.SENSOR]


def integer(minimum, maximum):
    """Validate an integer without silently rounding a fractional number."""
    def convert(value):
        if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
            return int(value)
        if type(value) is int or (type(value) is float and value.is_integer()):
            return int(value)
        raise vol.Invalid("expected a whole number")

    return vol.All(convert, vol.Range(min=minimum, max=maximum))


async def async_setup(hass, config):
    """Register the optional dashboard resource and the transmit actions."""
    frontend = Path(__file__).parent / "frontend"
    await hass.http.async_register_static_paths([
        StaticPathConfig("/ham-radio-hotspot/caller-board.js", str(frontend / "caller-board.js"), False),
        StaticPathConfig("/ham-radio-hotspot/flags.webp", str(frontend / "flags.webp"), True),
    ])

    async def send(call):
        entry = hass.config_entries.async_get_entry(call.data["config_entry_id"])
        if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
            raise HomeAssistantError("Der gewählte WPSD-Hotspot ist nicht geladen.")
        payload = dict(call.data)
        payload.pop("config_entry_id")
        kind = "pocsag" if call.service == "send_pocsag" else "dmr"
        try:
            return await entry.runtime_data.client.agent_request(kind, payload)
        except HotspotError as err:
            raise HomeAssistantError(str(err)) from err

    common = {
        vol.Required("config_entry_id"): cv.string,
        vol.Required("message"): vol.All(cv.string, vol.Length(min=1, max=160)),
    }
    hass.services.async_register(
        DOMAIN, "send_pocsag", send, schema=vol.Schema({
            **common, vol.Required("ric"): integer(1, 2097151),
        }), supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN, "send_dmr", send, schema=vol.Schema({
            **common, vol.Required("destination"): integer(1, 16777215),
            vol.Required("slot", default=2): integer(1, 2),
        }), supports_response=SupportsResponse.OPTIONAL,
    )
    return True


async def async_setup_entry(hass, entry):
    """Load one independent WPSD hotspot."""
    client = HotspotClient(
        async_get_clientsession(hass), entry.data[CONF_URL],
        entry.options.get(CONF_AGENT_URL, ""), entry.options.get(CONF_AGENT_TOKEN, ""),
    )
    coordinator = HotspotCoordinator(hass, entry, client)
    entry.async_on_unload(coordinator.cancel_talkgroup_lookup)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if client.agent_url is not None:
        task = entry.async_create_background_task(
            hass, coordinator.async_listen_activity(), "ham-radio-hotspot-live-activity",
        )
        entry.async_on_unload(task.cancel)
    return True


async def async_unload_entry(hass, entry):
    """Unload only this hotspot's platforms."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

