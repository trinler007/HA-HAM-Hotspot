"""One live activity connection and API coordinator per hotspot."""

import asyncio
from dataclasses import replace
from datetime import timedelta
import logging

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HotspotError
from .const import CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN
from .model import merge_activity, normalize_activity

_LOGGER = logging.getLogger(__name__)


class HotspotCoordinator(DataUpdateCoordinator):
    """Use push for radio activity while keeping the native WPSD API available."""

    def __init__(self, hass, entry, client):
        self.client = client
        self._api_data = None
        self._activity = None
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
        if self._activity is not None:
            return merge_activity(self._api_data, self._activity)
        return self._api_data

    async def async_listen_activity(self):
        """Receive events until entry unload, falling back while reconnecting."""
        while True:
            try:
                async for raw in self.client.activity_stream():
                    self._activity = normalize_activity(raw)
                    self.update_interval = self._push_interval
                    self.async_set_updated_data(merge_activity(self._api_data, self._activity))
            except (HotspotError, ValueError) as err:
                _LOGGER.debug("Live activity unavailable for %s: %s", self.name, err)
            if self._activity is not None:
                self._activity = None
                self.update_interval = self._poll_interval
                # The last API snapshot may predate the disconnect and hold an old TX.
                self.async_set_updated_data(replace(self._api_data, current=(None, None)))
                await self.async_request_refresh()
            await asyncio.sleep(10)

