"""Follow the local MMDVMHost log and publish a compact activity snapshot."""

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import threading
import time

_LOGGER = logging.getLogger(__name__)
SCAN_INTERVAL = 0.2
REPLAY_BYTES = 64 * 1024
MAX_ACTIVE_SECONDS = 180
STAMP = re.compile(r"^[A-Z]:\s+(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?)\s+(.*)$")
SLOT = re.compile(r"^DMR Slot ([12]),\s+(.+)$", re.IGNORECASE)
START = re.compile(
    r"^received (RF|network) (?:voice header|late entry) from (.+?) to ([^,]+)", re.IGNORECASE,
)
END = re.compile(
    r"^(?:received (RF|network) end of (?:voice )?transmission"
    r"|(RF|network) (?:voice )?transmission lost"
    r"|(RF|network) watchdog has expired|(?:(RF|network) )?user has timed out)\b", re.IGNORECASE,
)
STATIONS = re.compile(r"\bfrom (.+?) to ([^,]+)", re.IGNORECASE)
DURATION = re.compile(r"\b(\d+(?:\.\d+)?) seconds\b", re.IGNORECASE)
LOSS = re.compile(r"(\d+(?:\.\d+)?%) packet loss\b", re.IGNORECASE)
BER = re.compile(r"\bBER:\s*(\d+(?:\.\d+)?)%", re.IGNORECASE)
PAGE = re.compile(r"^POCSAG,\s+transmitted\b", re.IGNORECASE)


def _source(value):
    return "RF" if value.casefold() == "rf" else "Net"


def _time(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


class Activity:
    """Track independent DMR slots and the latest POCSAG transmission."""

    def __init__(self):
        self.current = [None, None]
        self.last = [None, None]
        self.pocsag = None
        self._starts = [None, None]

    def expire(self, now):
        for slot, started in enumerate(self._starts):
            if started is not None and now - started > MAX_ACTIVE_SECONDS:
                self.current[slot] = self._starts[slot] = None

    def snapshot(self):
        return {"current": self.current, "last": self.last, "pocsag": self.pocsag}

    def ingest(self, line):
        match = STAMP.match(line)
        if not match:
            return
        try:
            stamp = datetime.fromisoformat(match[1]).replace(tzinfo=timezone.utc)
        except ValueError:
            return
        when = stamp.timestamp()
        message = match[2]
        if PAGE.match(message):
            self.pocsag = {"mode": "POCSAG", "callsign": "POCSAG",
                           "time_utc": _time(when), "duration": "POCSAG"}
            return
        slot_match = SLOT.match(message)
        if not slot_match:
            return
        slot = int(slot_match[1]) - 1
        message = slot_match[2]
        active = self.current[slot]
        if start := START.match(message):
            source, callsign, target = _source(start[1]), start[2].strip(), start[3].strip()
            if active and (source, callsign, target) == (active["src"], active["callsign"], active["target"]):
                return
            self.current[slot] = self._record(slot, when, source, callsign, target)
            self._starts[slot] = when
            return
        if not (end := END.match(message)):
            return
        source = next((_source(value) for value in end.groups() if value), None)
        stations = STATIONS.search(message)
        duration = DURATION.search(message)
        if active and self._starts[slot] <= when and (source is None or active["src"] == source):
            if stations and active["callsign"] != stations[1].strip():
                return
            record = dict(active)
            elapsed = max(0, when - self._starts[slot])
            self.current[slot] = self._starts[slot] = None
        elif not active and source and stations and duration:
            elapsed = float(duration[1])
            record = self._record(slot, when - elapsed, source, stations[1].strip(), stations[2].strip())
        else:
            return
        record["duration"] = duration[1] if duration else f"{elapsed:.1f}"
        if loss := LOSS.search(message):
            record["loss"] = loss[1]
        if ber := BER.search(message):
            record["ber"] = ber[1]
        self.last[slot] = record

    @staticmethod
    def _record(slot, when, source, callsign, target):
        return {"mode": f"DMR Slot {slot + 1}", "callsign": callsign, "time_utc": _time(when),
                "target": target, "src": source, "duration": ""}


class ActivityLog:
    """One file follower shared by all authenticated activity subscribers."""

    def __init__(self, path, talkgroups=None):
        self.path = Path(path)
        self.talkgroups = talkgroups
        self._stop = threading.Event()
        self._changed = threading.Condition()
        self._revision = 0
        self._payload = None
        self._thread = threading.Thread(target=self._follow, name="mmdvm-activity", daemon=True)
        self._thread.start()

    @property
    def available(self):
        with self._changed:
            return self._payload is not None

    def wait(self, revision, timeout):
        """Return the most recent serialized state, waking on updates."""
        with self._changed:
            self._changed.wait_for(
                lambda: revision != self._revision or self._stop.is_set(), timeout,
            )
            return self._revision, self._payload

    def _publish(self, state):
        payload = json.dumps(state, separators=(",", ":")).encode() if state is not None else None
        with self._changed:
            if payload != self._payload:
                self._payload = payload
                self._revision += 1
                self._changed.notify_all()

    def _latest_file(self):
        candidates = [self.path] if self.path.is_file() else (
            *self.path.glob("MMDVM-*.log"), *self.path.glob("MMDVMHost-*.log"),
        )
        newest = None
        for path in candidates:
            try:
                info = path.stat()
            except FileNotFoundError:
                continue
            if newest is None or (info.st_mtime_ns, path.name) > (newest[1].st_mtime_ns, newest[0].name):
                newest = path, info
        return newest

    def _follow(self):
        state = Activity()
        stream = None
        opened = None
        error_reported = False
        has_read_log = False
        next_scan = 0.0
        try:
            while not self._stop.is_set():
                try:
                    if time.monotonic() >= next_scan:
                        next_scan = time.monotonic() + 1
                        latest = self._latest_file()
                        if latest is None:
                            raise FileNotFoundError("No readable MMDVM log found")
                        path, info = latest
                        identity = (path, info.st_dev, info.st_ino)
                        if identity != opened:
                            if stream is not None:
                                self._read(stream, state)
                                stream.close()
                                stream = None
                            stream = path.open("rb")
                            opened = identity
                            if not has_read_log and info.st_size > REPLAY_BYTES:
                                stream.seek(info.st_size - REPLAY_BYTES)
                                stream.readline()  # Discard the partial first line.
                            has_read_log = True
                    if stream is not None:
                        if os.fstat(stream.fileno()).st_size < stream.tell():
                            stream.seek(0)
                        self._read(stream, state)
                        state.expire(time.time())
                        snapshot = state.snapshot()
                        if self.talkgroups is not None:
                            for key in ("current", "last"):
                                snapshot[key] = [
                                    self.talkgroups.annotate(record) if record is not None else None
                                    for record in snapshot[key]
                                ]
                        self._publish(snapshot)
                        error_reported = False
                except OSError as err:
                    if not error_reported:
                        _LOGGER.warning("MMDVM activity log unavailable (%s)", err)
                        error_reported = True
                    self._publish(None)
                    state = Activity()
                    has_read_log = False
                    opened = None
                    if stream is not None:
                        stream.close()
                        stream = None
                self._stop.wait(SCAN_INTERVAL)
        finally:
            if stream is not None:
                stream.close()
            self._publish(None)

    @staticmethod
    def _read(stream, state):
        for _ in range(512):
            offset = stream.tell()
            line = stream.readline()
            if not line.endswith(b"\n"):
                stream.seek(offset)
                return
            state.ingest(line.decode("utf-8", errors="replace").rstrip())

    def close(self):
        """Stop the follower and release open resources."""
        self._stop.set()
        self._publish(None)
        self._thread.join()

