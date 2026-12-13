"""Local WPSD and optional transmit agent clients."""

import asyncio
import json

from aiohttp import ClientError, ClientTimeout
from yarl import URL

from .model import normalize
from .talkgroup_dashboard import parse_dashboard_names, parse_live_caller_names


class HotspotError(Exception):
    """The hotspot rejected a request or could not be contacted."""


def base_url(value):
    """Validate a local base URL, dropping a trailing slash."""
    url = URL(value.strip())
    if (url.scheme not in ("http", "https") or not url.host or url.user is not None
            or url.query_string or url.fragment):
        raise ValueError("Invalid base URL")
    _ = url.port
    return url.with_path(url.path.rstrip("/"))


class HotspotClient:
    """Fetch WPSD directly and send via a separately configured agent."""

    def __init__(self, session, url, agent_url="", agent_token=""):
        self.session = session
        self.url = base_url(url)
        self.agent_url = base_url(agent_url) if agent_url else None
        self.agent_token = agent_token

    async def read(self, previous=None):
        """Return the snapshot from the native WPSD API."""
        try:
            async with self.session.get(
                self.url / "api" / "",
                params={"limit": "40", "names": "true", "country": "true"},
                timeout=8,
            ) as response:
                response.raise_for_status()
                return normalize(await response.json(content_type=None), previous)
        except (ClientError, asyncio.TimeoutError, ValueError) as err:
            raise HotspotError("WPSD last-heard API is unavailable or invalid") from err

    async def agent_request(self, path, payload=None):
        """Validate an agent connection or submit an authorized transmission."""
        if self.agent_url is None:
            raise HotspotError("Configure a transmit agent for this hotspot first")
        try:
            async with self.session.request(
                "GET" if payload is None else "POST",
                self.agent_url / "v1" / path,
                headers={"Authorization": f"Bearer {self.agent_token}"},
                json=payload,
                timeout=20,
                allow_redirects=False,
            ) as response:
                try:
                    body = await response.json(content_type=None)
                except ValueError:
                    body = None
                if not isinstance(body, dict):
                    raise HotspotError(f"Unexpected agent response (HTTP {response.status})")
                if response.status >= 300:
                    detail = body.get("error")
                    raise HotspotError(str(detail)[:200] if detail else f"HTTP {response.status}")
                expected = "wpsd-hotspot-agent/v1" if payload is None else "submitted"
                key = "api" if payload is None else "status"
                if body.get(key) != expected:
                    raise HotspotError("Unexpected agent protocol response")
                return body
        except (ClientError, asyncio.TimeoutError) as err:
            raise HotspotError("Agent response unavailable; verify before retrying") from err

    async def activity_stream(self):
        """Yield authenticated local activity snapshots as the agent emits them."""
        try:
            async with self.session.get(
                self.agent_url / "v1" / "activity",
                headers={"Authorization": f"Bearer {self.agent_token}", "Accept": "text/event-stream"},
                timeout=ClientTimeout(total=None, sock_connect=8, sock_read=18),
                allow_redirects=False,
            ) as response:
                if response.status != 200 or response.content_type != "text/event-stream":
                    raise HotspotError(f"Live activity unavailable (HTTP {response.status})")
                async for line in response.content:
                    if line.startswith(b"data:"):
                        yield json.loads(line[5:])
        except (ClientError, asyncio.TimeoutError, ValueError) as err:
            raise HotspotError("Live activity stream interrupted") from err

    async def dashboard_talkgroup_names(self, requested_ids):
        """Read named groups from WPSD's history and, if needed, its Live Caller panel."""
        try:
            names = parse_dashboard_names(await self._dashboard_page("last_heard_table.php"))
        except HotspotError:
            # Some WPSD versions still expose Live Caller when the table is unavailable.
            live = await self._dashboard_page("live_caller_backend.php")
            return parse_live_caller_names(live)
        if requested_ids - names.keys():
            try:
                live = await self._dashboard_page("live_caller_backend.php")
            except HotspotError:
                return names
            names.update(parse_live_caller_names(live))
        return names

    async def _dashboard_page(self, filename):
        """Fetch and bound a local WPSD HTML fragment."""
        try:
            async with self.session.get(
                self.url / "mmdvmhost" / filename,
                timeout=4, allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise HotspotError(f"WPSD dashboard returned HTTP {response.status}")
                page = bytearray()
                async for chunk in response.content.iter_chunked(16384):
                    page.extend(chunk)
                    if len(page) > 512 * 1024:
                        raise HotspotError("WPSD dashboard response is too large")
                return page.decode("utf-8", errors="replace")
        except (ClientError, asyncio.TimeoutError, ValueError) as err:
            raise HotspotError("WPSD dashboard unavailable") from err

