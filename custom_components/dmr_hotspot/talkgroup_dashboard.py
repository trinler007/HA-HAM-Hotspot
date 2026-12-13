"""Read talkgroup labels already shown in the local WPSD dashboard."""

from dataclasses import replace
from html.parser import HTMLParser
import re

from .model import SLOT_RE, _talkgroup

ALIAS = re.compile(r"\s*([0-9]{1,8})\s*[,=:]\s*(\S.*?)\s*\Z")
LIVE_FIELDS = re.compile(r"\bMode\s*:\s*(.*?)\s+Target\s*:\s*(.+)", re.IGNORECASE)


def parse_aliases(value):
    """Parse optional ID-to-name overrides entered in this hotspot's options."""
    aliases = {}
    for line in value.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = ALIAS.fullmatch(line)
        if not match or not 1 <= int(match[1]) <= 16777215 or len(match[2]) > 255:
            raise ValueError("Invalid talkgroup alias")
        aliases[int(match[1])] = match[2], None
    return aliases


class _LastHeardTable(HTMLParser):
    """Only collect labels from the target cell of a DMR timeslot row."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.names = {}
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
            self._cell = None
        elif tag == "td" and self._row is not None:
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag == "td" and self._cell is not None:
            self._row.append(" ".join(" ".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            for mode, target in zip(self._row, self._row[1:]):
                if SLOT_RE.fullmatch(mode):
                    identifier, name, network = _talkgroup({}, target)
                    if identifier and name:
                        self.names.setdefault(identifier, (name, network))
                    break
            self._row = self._cell = None


def parse_dashboard_names(html):
    """Extract the newest WPSD dashboard label for each on-air group ID."""
    table = _LastHeardTable()
    table.feed(html)
    table.close()
    return table.names


class _LiveCaller(HTMLParser):
    """Read the Mode and Target values in WPSD's Live Caller details."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.details = []
        self._span_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag != "span":
            return
        classes = (dict(attrs).get("class") or "").split()
        if self._span_depth or "dc_info" in classes and not self.details:
            self._span_depth += 1

    def handle_endtag(self, tag):
        if tag == "span" and self._span_depth:
            self._span_depth -= 1

    def handle_data(self, data):
        if self._span_depth:
            self.details.append(data)


def parse_live_caller_names(html):
    """Read a named DMR group from the currently displayed WPSD caller."""
    live = _LiveCaller()
    live.feed(html)
    live.close()
    match = LIVE_FIELDS.search(" ".join(" ".join(live.details).split()))
    if match and SLOT_RE.fullmatch(match[1]):
        identifier, name, network = _talkgroup({}, match[2])
        if identifier is not None and name:
            return {identifier: (name, network)}
    return {}


def with_talkgroup_names(snapshot, aliases, names, lookup_status):
    """Apply local aliases and fill unknown names with WPSD's dashboard labels."""

    def enrich(call):
        if call is None or call.talkgroup_id is None:
            return call
        match = aliases.get(call.talkgroup_id)
        if match is None and not call.talkgroup_name:
            match = names.get(call.talkgroup_id)
        if match is None:
            return call
        name, network = match
        return replace(call, talkgroup_name=name,
                       talkgroup_network=call.talkgroup_network or network)

    current = tuple(enrich(call) for call in snapshot.current)
    last = tuple(enrich(call) for call in snapshot.last)
    unresolved = {call.talkgroup_id for call in (*current, *last)
                  if call and call.talkgroup_id is not None and not call.talkgroup_name}
    return replace(snapshot, latest=enrich(snapshot.latest), current=current, last=last,
                   talkgroup_lookup=lookup_status, talkgroup_unresolved_ids=tuple(sorted(unresolved)))

