"""Normalize the WPSD last-heard API."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
import re

from .dxcc_prefixes import country_from_callsign

SLOT_RE = re.compile(r"DMR\s+(?:SLOT\s*|TS\s*)?([12])", re.IGNORECASE)
ACTIVE_MAX_AGE = timedelta(minutes=3)
CALL_FIELDS = {
    "callsign": ("callsign",),
    "name": ("name",),
    "country": ("country", "country_name"),
    "mode": ("mode",),
    "network": ("network",),
    "talkgroup": ("target", "talkgroup"),
    "source": ("src", "source"),
    "timestamp": ("time_utc", "timestamp"),
    "duration": ("duration",),
    "loss": ("loss",),
    "ber": ("ber",),
}


def text(value):
    """Return a displayable API scalar."""
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        value = str(value).strip()
        if value not in ("", "-", "--", "---", "—"):
            return value
    return None


def number(value):
    """Parse an optional numeric API field."""
    try:
        result = float(str(value).rstrip("%").strip())
        return result if float("-inf") < result < float("inf") else None
    except (ValueError, TypeError):
        return None


def country_text(value):
    """Discard placeholders used in some WPSD responses."""
    value = text(value)
    if value and value.casefold() not in {"unknown", "unbekannt", "n/a", "none", "null", "0"}:
        return value
    return None


@dataclass(frozen=True)
class Call:
    """One WPSD API record."""

    fields: dict
    slot: int | None
    started: datetime | None
    completed: bool
    country_code: str | None = None
    country_inferred: bool = False

    @property
    def callsign(self):
        return self.fields["callsign"]

    def attributes(self):
        attributes = {key: value for key, value in self.fields.items() if value is not None}
        if self.slot is not None:
            attributes["slot"] = self.slot
        if self.country_code:
            attributes["country_code"] = self.country_code
            if self.country_inferred:
                attributes["country_inferred"] = True
        return attributes


@dataclass(frozen=True)
class Snapshot:
    """One hotspot's current state and most recent completed calls."""

    latest: Call | None
    count: int
    current: tuple[Call | None, Call | None]
    last: tuple[Call | None, Call | None]
    pocsag: Call | None
    temperature: float | None
    activity_update: str = "poll"


def normalize(raw, previous=None, now=None):
    """Keep the two timeslots independent, even when a slot leaves the API window."""
    if isinstance(raw, dict):
        rows = next(
            (raw[key] for key in ("data", "entries", "last_heard", "lastHeard", "heard")
             if isinstance(raw.get(key), list)),
            None,
        )
        if rows is None and "mode" in raw and "callsign" in raw:
            rows = [raw]
    else:
        rows = raw
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("Unexpected WPSD last-heard response")
    if rows and not any("mode" in row and "callsign" in row for row in rows):
        raise ValueError("Response does not contain WPSD last-heard fields")

    now = now or datetime.now(timezone.utc)
    calls = []
    for row in rows:
        row = {key.lower(): val for key, val in row.items()}
        fields = {
            field: next((value for key in keys if (value := text(row.get(key)))), None)
            for field, keys in CALL_FIELDS.items()
        }
        fields["ber"] = number(fields["ber"])
        if not fields["mode"] or not fields["callsign"]:
            continue
        fields["country"] = next(
            (value for key in CALL_FIELDS["country"] if (value := country_text(row.get(key)))),
            None,
        )
        slot_match = SLOT_RE.fullmatch(fields["mode"])
        slot_value = text(row.get("slot")) or text(row.get("timeslot"))
        slot = int(slot_match[1]) if slot_match else (
            int(slot_value) if fields["mode"].upper() == "DMR" and slot_value in ("1", "2")
            else None
        )
        try:
            started = datetime.fromisoformat(fields["timestamp"].replace("Z", "+00:00"))
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
        except (AttributeError, ValueError):
            started = None
        duration = fields["duration"]
        completed = duration is not None and duration.lower() not in {
            "active", "tx", "transmitting", "receiving",
        }
        code = next(
            (value.upper() for key in ("country_code", "countrycode", "iso2")
             if (value := text(row.get(key))) and re.fullmatch(r"[a-zA-Z]{2}", value)
             and value.upper() not in {"XX", "ZZ"}),
            None,
        )
        inferred = not code and slot is not None
        if inferred:
            code = country_from_callsign(fields["callsign"])
        calls.append(Call(fields, slot, started, completed, code, bool(inferred and code)))

    current = []
    last = []
    for slot in (1, 2):
        slot_calls = [call for call in calls if call.slot == slot]
        first = slot_calls[0] if slot_calls else None
        recent_active = (
            first and not first.completed and first.started
            and timedelta(0) <= now - first.started <= ACTIVE_MAX_AGE
        )
        current.append(first if recent_active else None)
        latest_completed = next((call for call in slot_calls if call.completed), None)
        old = previous.last[slot - 1] if previous else None
        if old and (not latest_completed or (
            old.started and latest_completed.started and old.started > latest_completed.started
        )):
            latest_completed = old
        last.append(latest_completed)

    pocsag = next((call for call in calls if call.fields["mode"].upper().startswith("POCSAG")),
                  previous.pocsag if previous else None)
    root = raw if isinstance(raw, dict) else {}
    first_row = rows[0] if rows else {}
    temperature = next(
        (value for source in (root, first_row)
         for key in ("temperature", "cpu_temp", "cpuTemp", "cpu_temperature")
         if (value := number(source.get(key))) is not None),
        None,
    )
    return Snapshot(calls[0] if calls else None, len(calls), tuple(current), tuple(last),
                    pocsag, temperature)


def normalize_activity(raw):
    """Validate a push snapshot and use the same normalized fields as WPSD."""
    if not isinstance(raw, dict):
        raise ValueError("Invalid live activity snapshot")
    current, last = raw.get("current"), raw.get("last")
    if not all(isinstance(slots, list) and len(slots) == 2 for slots in (current, last)):
        raise ValueError("Invalid live DMR timeslots")
    if "pocsag" not in raw:
        raise ValueError("Invalid live POCSAG activity")
    rows = [row for row in (*current, *last, raw["pocsag"]) if row is not None]
    if any(not isinstance(row, dict) for row in rows):
        raise ValueError("Invalid live activity record")
    rows.sort(key=lambda row: text(row.get("time_utc")) or "", reverse=True)
    return normalize(rows)


def _newest(*calls):
    minimum = datetime.min.replace(tzinfo=timezone.utc)
    return max((call for call in calls if call), default=None,
               key=lambda call: call.started or minimum)


def merge_activity(base, activity):
    """Prefer the agent's live slot state and fill descriptive fields from WPSD."""
    api_calls = (*base.current, *base.last, base.latest, base.pocsag)

    def enrich(call):
        if call is None:
            return None
        matching = next(
            (row for row in api_calls if row and row.slot == call.slot
             and row.callsign.casefold() == call.callsign.casefold()),
            None,
        )
        if call is activity.pocsag and base.pocsag and call.started and base.pocsag.started:
            if abs(call.started - base.pocsag.started) < timedelta(seconds=1):
                matching = base.pocsag
        if matching is None:
            return call
        fields = dict(call.fields)
        for key in ("name", "country"):
            fields[key] = matching.fields[key] or fields[key]
        if matching.country_code and not matching.country_inferred:
            return replace(call, fields=fields, country_code=matching.country_code,
                           country_inferred=False)
        return replace(call, fields=fields)

    current = tuple(enrich(call) for call in activity.current)
    last = tuple(_newest(enrich(live), api) for live, api in zip(activity.last, base.last))
    pocsag = _newest(enrich(activity.pocsag), base.pocsag)
    return replace(
        base,
        latest=_newest(*current, *last, pocsag, base.latest),
        current=current,
        last=last,
        pocsag=pocsag,
        activity_update="push",
    )

