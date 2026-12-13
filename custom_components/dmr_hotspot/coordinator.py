"""One live activity connection and API coordinator per hotspot."""

import asyncio
from dataclasses import replace
from datetime import timedelta
import logging

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HotspotError
from .const import CONF_SCAN_INTERVAL, CONF_TALKGROUP_ALIASES, DEFAULT_SCAN_INTERVAL, DOMAIN
from .model import merge_activity, normalize_activity
from .talkgroup_dashboard import parse_aliases, with_talkgroup_names

_LOGGER = logging.getLogger(__name__)


class HotspotCoordinator(DataUpdateCoordinator):
    """Use push for radio activity while keeping the native WPSD API available."""

    def __init__(self, hass, entry, client):
        self.client = client
        self._api_data = None
        self._activity = None
        self._aliases = parse_aliases(entry.options.get(CONF_TALKGROUP_ALIASES, ""))
        self._dashboard_names = {}
        self._lookup_status = "not_requested"
        self._look_up_after = 0.0
        self._names_expire_at = 0.0
        self._lookup_task = None
        seconds = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        self._poll_interval = timedelta(seconds=seconds)
        self._push_interval = timedelta(seconds=max(30, seconds))
        super().__init__(
            hass, _LOGGER, name=f"{DOMAIN}:{entry.title}", config_entry=entry,
            update_interval=self._poll_interval,
            always_update=False,
        )

    async def _async_update_data(self):
        try:
            self._api_data = await self.client.read(self._api_data)
        except HotspotError as err:
            if self._activity is None or self._api_data is None:
                raise UpdateFailed(str(err)) from err
        return self._snapshot()

    def _snapshot(self, schedule_lookup=True):
        data = self._api_data
        if self._activity is not None:
            data = merge_activity(data, self._activity)
        now = self.hass.loop.time()
        requested = {
            call.talkgroup_id for call in (*data.current, *data.last)
            if call and call.talkgroup_id is not None and not call.talkgroup_name
            and call.talkgroup_id not in self._aliases
            and (now >= self._names_expire_at or call.talkgroup_id not in self._dashboard_names)
        }
        if (schedule_lookup and now >= self._look_up_after
                and requested and (self._lookup_task is None or self._lookup_task.done())):
            self._look_up_after = now + 30
            self._lookup_task = self.config_entry.async_create_background_task(
                self.hass, self._read_dashboard_names(requested), "ham-radio-hotspot-talkgroup-lookup",
            )
        return with_talkgroup_names(data, self._aliases, self._dashboard_names, self._lookup_status)

    async def _read_dashboard_names(self, requested):
        """Fill missing names in the background without delaying live activity."""
        try:
            names = await self.client.dashboard_talkgroup_names(requested)
        except HotspotError as err:
            _LOGGER.debug("WPSD talkgroup fallback unavailable for %s: %s", self.name, err)
            self._lookup_status = "unavailable"
        else:
            self._lookup_status = "dashboard" if names else "no_names"
            known = {**self._dashboard_names, **names}
            self._dashboard_names = dict(list(known.items())[-256:])
            self._names_expire_at = self.hass.loop.time() + 300
        if self.last_update_success:
            self.async_set_updated_data(self._snapshot(schedule_lookup=False))

    def cancel_talkgroup_lookup(self):
        """Cancel the optional lookup on entry unload."""
        if self._lookup_task is not None:
            self._lookup_task.cancel()

    async def async_listen_activity(self):
        """Receive events until entry unload, falling back while reconnecting."""
        while True:
            try:
                async for raw in self.client.activity_stream():
                    self._activity = normalize_activity(raw)
                    self.update_interval = self._push_interval
                    self.async_set_updated_data(self._snapshot())
            except (HotspotError, ValueError) as err:
                _LOGGER.debug("Live activity unavailable for %s: %s", self.name, err)
            if self._activity is not None:
                self._activity = None
                self.update_interval = self._poll_interval
                # The last API snapshot may predate the disconnect and hold an old TX.
                self.async_set_updated_data(replace(self._snapshot(), current=(None, None)))
                await self.async_request_refresh()
            await asyncio.sleep(10)

