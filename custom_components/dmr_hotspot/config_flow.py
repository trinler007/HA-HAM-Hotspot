"""Configure each WPSD host and its optional transmit agent."""

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.const import CONF_NAME, CONF_URL
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .api import HotspotClient, HotspotError, base_url
from .const import (
    CONF_AGENT_TOKEN,
    CONF_AGENT_URL,
    CONF_SCAN_INTERVAL,
    CONF_TALKGROUP_ALIASES,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from .talkgroup_dashboard import parse_aliases


class HotspotConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Add one entry per WPSD URL."""

    VERSION = 1

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            try:
                url = str(base_url(user_input[CONF_URL]))
            except ValueError:
                errors[CONF_URL] = "invalid_url"
            else:
                await self.async_set_unique_id(url)
                self._abort_if_unique_id_configured()
                try:
                    await HotspotClient(async_get_clientsession(self.hass), url).read()
                except HotspotError:
                    errors["base"] = "cannot_connect"
                else:
                    name = user_input[CONF_NAME].strip() or "DMR Hotspot"
                    return self.async_create_entry(title=name, data={CONF_URL: url})
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_NAME, default="DMR Hotspot"): str,
                vol.Required(CONF_URL, default="http://wpsd.local"): str,
            }),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return HotspotOptions()


class HotspotOptions(config_entries.OptionsFlowWithReload):
    """Configure the polling interval and the transmit agent."""

    async def async_step_init(self, user_input=None):
        errors = {}
        options = self.config_entry.options
        if user_input is not None:
            agent_url = user_input.get(CONF_AGENT_URL, "").strip()
            token = user_input.get(CONF_AGENT_TOKEN, "").strip()
            aliases = user_input.get(CONF_TALKGROUP_ALIASES, "").strip()
            try:
                parse_aliases(aliases)
            except ValueError:
                errors[CONF_TALKGROUP_ALIASES] = "invalid_talkgroup_aliases"
            if token and not agent_url:
                errors[CONF_AGENT_URL] = "invalid_url"
            elif agent_url:
                if not token:
                    errors[CONF_AGENT_TOKEN] = "missing_token"
                else:
                    try:
                        agent_url = str(base_url(agent_url))
                    except ValueError:
                        errors[CONF_AGENT_URL] = "invalid_url"
                    else:
                        if (agent_url, token) != (options.get(CONF_AGENT_URL), options.get(CONF_AGENT_TOKEN)):
                            client = HotspotClient(
                                async_get_clientsession(self.hass),
                                self.config_entry.data[CONF_URL], agent_url, token,
                            )
                            try:
                                await client.agent_request("capabilities")
                            except HotspotError:
                                errors["base"] = "agent_unavailable"
            if not errors:
                return self.async_create_entry(title="", data={
                    CONF_SCAN_INTERVAL: user_input[CONF_SCAN_INTERVAL],
                    CONF_AGENT_URL: agent_url,
                    CONF_AGENT_TOKEN: token,
                    CONF_TALKGROUP_ALIASES: aliases,
                })
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Required(CONF_SCAN_INTERVAL, default=options.get(
                    CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL,
                )): vol.All(vol.Coerce(int), vol.Range(min=2, max=300)),
                vol.Optional(CONF_AGENT_URL, default=options.get(CONF_AGENT_URL, "")): str,
                vol.Optional(CONF_AGENT_TOKEN, default=options.get(CONF_AGENT_TOKEN, "")):
                    TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
                vol.Optional(CONF_TALKGROUP_ALIASES, default=options.get(CONF_TALKGROUP_ALIASES, "")):
                    TextSelector(TextSelectorConfig(multiline=True)),
            }),
            errors=errors,
        )

