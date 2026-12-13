"""Check timeslot handling and the transmit agent without a radio or HA runtime."""

from datetime import datetime, timezone
from http.client import HTTPConnection
import importlib
import json
from pathlib import Path
import socket
import sys
import threading
from tempfile import TemporaryDirectory
import time
from types import ModuleType
import unittest
from unittest.mock import patch

from agent.activity import Activity, ActivityLog
from agent.dmr import Relay, homebrew_frame, sms_bursts
from agent.hotspot_agent import Agent, AgentServer
from agent.talkgroups import Talkgroups

ROOT = Path(__file__).resolve().parents[1]
package = ModuleType("_wpsd_test")
package.__path__ = [str(ROOT / "custom_components" / "dmr_hotspot")]
sys.modules[package.__name__] = package
model = importlib.import_module("_wpsd_test.model")
talkgroup_dashboard = importlib.import_module("_wpsd_test.talkgroup_dashboard")
normalize = model.normalize
NOW = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)


def heard(slot, callsign, hourminute, duration):
    return {"mode": f"DMR Slot {slot}", "callsign": callsign, "time_utc": f"2026-12-12 {hourminute}",
            "duration": duration, "target": "TG 91", "src": "RF", "ber": "0.5%"}


class WPSDTest(unittest.TestCase):
    def test_dashboard_fills_bare_talkgroups_and_respects_hotspot_aliases(self):
        names = talkgroup_dashboard.parse_dashboard_names("""
            <table>
              <tr><td>12:01</td><td>DG1SR</td><td>DE</td><td>DMR TS1</td>
                <td>TG 262 <span class='noMob'>(BM: Deutschland)</span></td></tr>
              <tr><td>12:00</td><td>AG0X</td><td>US</td><td>DMR Slot 2</td>
                <td>TG 2628 <span>(BM: Bayern &amp; Umgebung)</span></td></tr>
              <tr><td>DMR TS1</td><td>Private Call to 262</td></tr>
              <tr><td>DMR TS1</td><td>TG 91</td></tr>
              <tr><td>DMR TS2</td><td>TG 262 <span>(BM: Older name)</span></td></tr>
              <tr><td>NXDN</td><td>TG 12 <span>(Other mode)</span></td></tr>
            </table>
        """)
        self.assertEqual(names, {262: ("Deutschland", "BM"), 2628: ("Bayern & Umgebung", "BM")})
        calls = normalize([
            {**heard(1, "DG1SR", "11:59:59", ""), "target": "TG 262"},
            {**heard(2, "AG0X", "11:59:58", "2.0"), "target": "TG 2628"},
        ], now=NOW)
        resolved = talkgroup_dashboard.with_talkgroup_names(calls, {}, names, "dashboard")
        self.assertEqual(resolved.current[0].talkgroup_name, "Deutschland")
        self.assertEqual(resolved.last[1].talkgroup_name, "Bayern & Umgebung")
        self.assertEqual(resolved.current[0].fields["talkgroup"], "TG 262")
        overrides = talkgroup_dashboard.parse_aliases("262,Deutschland\n2628=Bayern")
        resolved = talkgroup_dashboard.with_talkgroup_names(resolved, overrides, names, "dashboard")
        self.assertEqual(resolved.last[1].talkgroup_name, "Bayern")
        with self.assertRaises(ValueError):
            talkgroup_dashboard.parse_aliases("unbekannt")

    def test_partial_dashboard_match_can_use_live_caller_and_reports_missing_ids(self):
        names = {262: ("Deutschland", "BM")}
        calls = normalize([
            {**heard(1, "DG1SR", "11:59:59", ""), "target": "TG 262"},
            {**heard(2, "AG0X", "11:59:58", "2.0"), "target": "TG 2628"},
        ], now=NOW)
        partial = talkgroup_dashboard.with_talkgroup_names(calls, {}, names, "dashboard")
        self.assertEqual(partial.current[0].talkgroup_name, "Deutschland")
        self.assertEqual(partial.talkgroup_unresolved_ids, (2628,))
        live = """
          <span class="dc_info">
            Source: <span class="dc_info_def">Net</span><br>
            Mode: <span class="dc_info_def">DMR Slot 2</span><br>
            Target: <span class="dc_info_def">TG 2628 <span>(BM: Bayern)</span></span>
          </span>
          <span class="dc_info">TX Duration: <span>6.0 seconds</span></span>
        """
        names.update(talkgroup_dashboard.parse_live_caller_names(live))
        resolved = talkgroup_dashboard.with_talkgroup_names(calls, {}, names, "dashboard")
        self.assertEqual(resolved.last[1].talkgroup_name, "Bayern")
        self.assertEqual(resolved.talkgroup_unresolved_ids, ())
        self.assertEqual(talkgroup_dashboard.parse_live_caller_names(
            live.replace("DMR Slot 2", "NXDN")), {})

    def test_talkgroup_fields_preserve_raw_target_and_ignore_private_ids(self):
        target = "TG 2000262 <span>(BM: TG 262 Deutschland)</span>"
        data = normalize([
            {**heard(1, "DG1SR", "11:59:59", ""), "target": target},
            {**heard(2, "AG0X", "11:59:58", "2.0"), "target": "262"},
        ], now=NOW)
        call = data.current[0]
        self.assertEqual(call.fields["talkgroup"], target)
        self.assertEqual(call.talkgroup_id, 2000262)
        self.assertEqual(call.talkgroup_name, "Deutschland")
        self.assertIsNone(data.last[1].talkgroup_id)

    def test_duplex_and_pocsag(self):
        rows = [heard(1, "TEST1", "11:59:59", ""), heard(2, "TEST2", "11:59:58", "2.0"),
                heard(1, "TEST3", "11:59:55", "4.0"), {"mode": "POCSAG", "callsign": "DAPNET"}]
        data = normalize(rows, now=NOW)
        self.assertEqual(data.current[0].callsign, "TEST1")
        self.assertIsNone(data.current[1])
        self.assertEqual(data.last[0].callsign, "TEST3")
        self.assertEqual(data.last[1].attributes()["slot"], 2)
        self.assertEqual(data.last[1].fields["ber"], 0.5)
        self.assertEqual(data.pocsag.callsign, "DAPNET")
        self.assertEqual(data.latest.fields["talkgroup"], "TG 91")

    def test_stale_current_and_cached_last(self):
        old = normalize([heard(2, "TEST2", "11:55:00", "1.0")], now=NOW)
        data = normalize({"entries": [heard(2, "TEST1", "11:56:59", "---")]}, old, NOW)
        self.assertEqual(data.current, (None, None))
        self.assertEqual(data.last[1], old.last[1])

    def test_rejects_non_wpsd_payload(self):
        for raw in ({}, {"error": "failed"}, [None], [{"error": "failed"}]):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                normalize(raw)
        self.assertEqual(normalize([]).count, 0)

    def test_infers_country_for_a_duplex_response_without_country_fields(self):
        data = normalize([
            heard(1, "AG0X", "11:59:59", ""),
            {**heard(2, "DG1SR/P", "11:59:56", "4"), "country": "Unknown"},
            {"mode": "POCSAG", "callsign": "DAPNET"},
        ], now=NOW)
        self.assertEqual(data.current[0].attributes()["country_code"], "US")
        self.assertEqual(data.last[1].attributes()["country_code"], "DE")
        self.assertTrue(data.last[1].attributes()["country_inferred"])
        self.assertNotIn("country", data.last[1].attributes())
        self.assertNotIn("country_code", data.pocsag.attributes())

    def test_uses_explicit_country_code_and_skips_ambiguous_calls(self):
        data = normalize([
            {**heard(1, "AG0X", "11:59:59", "1"), "country_code": "ca"},
            heard(2, "VP8ABC", "11:59:56", "4"),
        ], now=NOW)
        self.assertEqual(data.last[0].attributes()["country_code"], "CA")
        self.assertNotIn("country_inferred", data.last[0].attributes())
        self.assertNotIn("country_code", data.last[1].attributes())


class CodecTest(unittest.TestCase):
    def test_bursts_match_hardware_reference(self):
        fixture = (ROOT / "tests" / "fixtures" / "golden-hello.txt").read_text()
        expected = [line for line in fixture.splitlines() if line and not line.startswith("#")]
        actual = [f"{kind:02x} {payload.hex()}"
                  for kind, payload in sms_bursts(1234567, 7654321, "hello", 1, 1)]
        self.assertEqual(actual, expected)

    def test_utf16_unit_limit(self):
        self.assertTrue(list(sms_bursts(1234567, 7654321, "🚀" * 61 + "a", 9, 1)))
        with self.assertRaises(ValueError):
            list(sms_bursts(1234567, 7654321, "🚀" * 62, 9, 1))

    def test_homebrew_flags(self):
        for slot, flag in ((1, 0x66), (2, 0xE6)):
            frame = homebrew_frame(1234567, 7654321, slot, 6, bytes(33), 1, 5)
            self.assertEqual(len(frame), 55)
            self.assertEqual(frame[:5], b"DMRD\x01")
            self.assertEqual(int.from_bytes(frame[8:11], "big"), 7654321)
            self.assertEqual(frame[15], flag)
            self.assertEqual(frame[16:20], b"\0\0\0\5")


class ActivityTest(unittest.TestCase):
    def test_wpsd_talkgroup_catalogues_use_the_primary_network_and_routed_id(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            gateway = root / "dmrgateway"
            aliases = root / "aliases.csv"
            gateway.write_text(
                "[General]\nPrimary=4\n[DMR Network 1]\nName=BM_2621\nEnabled=1\n"
                "[DMR Network 4]\nName=TGIF_Network\nEnabled=1\n",
            )
            (root / "groups.txt").write_text('"262: Deutschland",0\n"91: Worldwide",0\n')
            (root / "TGList_TGIF.txt").write_text('5000262;"TGIF 262"\n')
            aliases.write_text("9,Lokal\n")
            lookup = Talkgroups(gateway, root, aliases)
            self.assertEqual(lookup.annotate({"target": "TG 262"})["talkgroup_name"], "TGIF 262")
            routed = lookup.annotate({"target": "TG 2000262"})
            self.assertEqual(routed["talkgroup_name"], "Deutschland")
            self.assertEqual(routed["talkgroup_network"], "BrandMeister")
            self.assertEqual(lookup.annotate({"target": "TG 9"})["talkgroup_name"], "Lokal")
            self.assertNotIn("talkgroup_name", lookup.annotate({"target": "TG 91"}))
            self.assertNotIn("talkgroup_name", lookup.annotate({"target": "262"}))

    def test_duplex_starts_ends_timeouts_and_paging(self):
        state = Activity()
        lines = [
            "DMR Slot 1, received RF voice header from DG1SR to TG 262",
            "DMR Slot 2, received network late entry from AG0X to TG 91",
            "DMR Slot 1, received RF end of voice transmission, 2.0 seconds, BER: 0.4%",
            "POCSAG, transmitted 1 frame(s) of data from 1 message(s)",
            "DMR Slot 2, network watchdog has expired, 3.0 seconds, 2% packet loss, BER: 0.0%",
        ]
        for index, line in enumerate(lines):
            state.ingest(f"M: 2026-12-12 12:00:0{index}.200 {line}")
            if index == 1:
                self.assertEqual([call["callsign"] for call in state.current], ["DG1SR", "AG0X"])
            if index == 2:
                self.assertIsNone(state.current[0])
                self.assertEqual(state.current[1]["callsign"], "AG0X")
        self.assertEqual(state.current, [None, None])
        self.assertEqual(state.last[0]["ber"], "0.4")
        self.assertEqual(state.last[1]["loss"], "2%")
        self.assertEqual(state.pocsag["callsign"], "POCSAG")
        state.ingest("M: 2026-12-12 12:00:10.000 DMR Slot 1, received RF voice header from DG1SR to TG 262")
        state.ingest("M: 2026-12-12 12:00:11.000 DMR Slot 1, RF user has timed out")
        self.assertIsNone(state.current[0])
        state.ingest("M: 2026-12-12 12:00:12.000 DMR Slot 1, received RF voice header from DG1SR to TG 262")
        state.expire(NOW.timestamp() + 193)
        self.assertIsNone(state.current[0])

    def test_push_clears_active_even_while_api_reports_same_call(self):
        api = normalize([
            {**heard(1, "DG1SR", "11:59:59", ""), "name": "Stefan"},
            heard(2, "AG0X", "11:59:58", "2"),
        ], now=NOW)
        pushed = model.normalize_activity({
            "current": [None, None],
            "last": [heard(1, "DG1SR", "11:59:59", "2.0"), None],
            "pocsag": None,
        })
        merged = model.merge_activity(api, pushed)
        self.assertEqual(merged.current, (None, None))
        self.assertEqual(merged.last[0].fields["name"], "Stefan")
        self.assertEqual(merged.last[1].callsign, "AG0X")
        self.assertEqual(merged.activity_update, "push")

    def test_pushed_page_preserves_metadata_from_same_api_event(self):
        page = {"mode": "POCSAG", "time_utc": "2026-12-12 11:59:59", "duration": "POCSAG"}
        api = normalize([{**page, "callsign": "DAPNET", "country": "Deutschland"}])
        pushed = model.normalize_activity({
            "current": [None, None], "last": [None, None],
            "pocsag": {**page, "callsign": "POCSAG", "time_utc": "2026-12-12 11:59:59.2"},
        })
        self.assertEqual(model.merge_activity(api, pushed).pocsag.fields["country"], "Deutschland")

    def test_authenticated_stream_pushes_start_end_and_rotation(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "MMDVM-2026-12-11.log"
            path.touch()
            aliases = Path(directory) / "aliases.csv"
            aliases.write_text("262,Deutschland\n")
            talkgroups = Talkgroups(Path(directory) / "missing", directory, aliases)
            activity = ActivityLog(directory, talkgroups)
            agent = Agent("a" * 32, None, 7642, activity=activity)
            try:
                revision, initial = activity.wait(0, timeout=2)
                self.assertGreater(revision, 0)
                self.assertIsNotNone(initial)
                with AgentServer(("127.0.0.1", 0), agent, None) as server:
                    worker = threading.Thread(target=server.serve_forever)
                    worker.start()
                    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    try:
                        connection.request("GET", "/v1/activity")
                        unauthenticated = connection.getresponse()
                        self.assertEqual(unauthenticated.status, 401)
                        unauthenticated.read()
                        connection.request("GET", "/v1/activity",
                                           headers={"Authorization": "Bearer " + "a" * 32})
                        response = connection.getresponse()
                        self.assertEqual(response.getheader("Content-Type"), "text/event-stream")

                        def read_snapshot():
                            line = response.readline()
                            while line in (b"\n", b": heartbeat\n"):
                                line = response.readline()
                            self.assertTrue(line.startswith(b"data: "), line)
                            return json.loads(line[6:])

                        self.assertEqual(read_snapshot()["current"], [None, None])
                        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
                        start = time.monotonic()
                        path.write_text(f"M: {stamp}.000 DMR Slot 1, received RF voice header from DG1SR to TG 262\n")
                        current = read_snapshot()["current"][0]
                        self.assertEqual(current["callsign"], "DG1SR")
                        self.assertEqual(current["talkgroup_name"], "Deutschland")
                        self.assertLess(time.monotonic() - start, 2)
                        rotated = Path(directory) / "MMDVM-2026-12-12.log"
                        rotated.write_text(f"M: {stamp}.900 DMR Slot 1, received RF end of voice transmission, 0.9 seconds\n")
                        ended = read_snapshot()
                        self.assertIsNone(ended["current"][0])
                        self.assertEqual(ended["last"][0]["duration"], "0.9")
                    finally:
                        connection.close()
                        server.shutdown()
                        worker.join()
            finally:
                activity.close()


class AgentTest(unittest.TestCase):
    def test_pocsag_exact_argv(self):
        agent = Agent("a" * 32, "/bin/RemoteCommand", 7642)
        with patch("agent.hotspot_agent.subprocess.run") as run:
            result = agent.send("pocsag", {"ric": 123, "message": 'hello "foo" & bar'})
        self.assertEqual(result, {"status": "submitted", "protocol": "pocsag"})
        self.assertEqual(run.call_args.args[0],
                         ["/bin/RemoteCommand", "7642", "page", "123", 'hello "foo" & bar'])

    def test_invalid_and_disabled_actions(self):
        agent = Agent("a" * 32, None, 7642)
        for payload in ({"ric": 123, "message": "Grüße"}, {"ric": True, "message": "Hello"}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                agent.send("pocsag", payload)
        with self.assertRaises(RuntimeError):
            agent.send("dmr", {"destination": 1, "slot": 2, "message": "Hello"})

    def test_http_authorization_and_send(self):
        agent = Agent("a" * 32, "/bin/RemoteCommand", 7642)
        with AgentServer(("127.0.0.1", 0), agent, None) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
            try:
                connection.request("GET", "/v1/capabilities")
                response = connection.getresponse()
                self.assertEqual(response.status, 401)
                response.read()
                headers = {"Authorization": "Bearer " + "a" * 32,
                           "Content-Type": "application/json"}
                connection.request("GET", "/v1/capabilities", headers=headers)
                response = connection.getresponse()
                self.assertEqual(json.load(response)["api"], "wpsd-hotspot-agent/v1")
                with patch("agent.hotspot_agent.subprocess.run"):
                    connection.request("POST", "/v1/pocsag",
                                       json.dumps({"ric": 42, "message": "Test"}), headers)
                    response = connection.getresponse()
                    self.assertEqual(response.status, 202)
                    self.assertEqual(json.load(response)["status"], "submitted")
            finally:
                connection.close()
                server.shutdown()
                worker.join()

    def test_udp_relays_both_directions_and_injects_toward_host(self):
        with socket.socket(type=socket.SOCK_DGRAM) as host, \
             socket.socket(type=socket.SOCK_DGRAM) as gateway:
            for peer in (host, gateway):
                peer.bind(("127.0.0.1", 0))
                peer.settimeout(3)
            relay = Relay(host.getsockname()[1], gateway.getsockname()[1], 0, 0, 1234567, 1)
            try:
                host_endpoint, gateway_endpoint = [sock.getsockname() for sock in relay._sockets]
                host.sendto(b"DMRP", host_endpoint)
                self.assertEqual(gateway.recvfrom(1024), (b"DMRP", gateway_endpoint))
                gateway.sendto(b"DMRB", gateway_endpoint)
                self.assertEqual(host.recvfrom(1024), (b"DMRB", host_endpoint))
                relay.send(7654321, 2, "hello")
                datagram, sender = host.recvfrom(1024)
                self.assertEqual(sender, host_endpoint)
                self.assertEqual(datagram[:4], b"DMRD")
                self.assertEqual(datagram[15], 0xE3)
            finally:
                relay.close()

