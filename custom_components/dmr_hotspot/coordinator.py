"""A separate polling coordinator per configured hotspot."""

from datetime import timedelta
import logging

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import HotspotError
from .const import CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL, DOMAIN

_LOGGER = logging.getLogger(__name__)


class HotspotCoordinator(DataUpdateCoordinator):
    """Poll the native WPSD API."""

    def __init__(self, hass, entry, client):
        self.client = client
        super().__init__(
            hass, _LOGGER, name=f"{DOMAIN}:{entry.title}", config_entry=entry,
            update_interval=timedelta(
                seconds=entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ),
            always_update=False,
        )

    async def _async_update_data(self):
        try:
            return await self.client.read(self.data)
        except HotspotError as err:
            raise UpdateFailed(str(err)) from err

