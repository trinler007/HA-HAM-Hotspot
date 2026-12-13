"""HTTP endpoints for local radio activity and transmission."""

import argparse
from hmac import compare_digest
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import shutil
import signal
import ssl
import subprocess
import threading

from .activity import ActivityLog
from .dmr import Relay
from .talkgroups import Talkgroups

_LOGGER = logging.getLogger(__name__)
MAX_REQUEST_BYTES = 4096


def checked_int(value, minimum, maximum):
    """Validate an integer JSON value."""
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"Expected an integer between {minimum} and {maximum}")
    return value


class Agent:
    """Submit transmissions to processes on this hotspot."""

    def __init__(self, token, remote_command, pocsag_port, relay=None, activity=None):
        self.auth = f"Bearer {token}".encode("ascii")
        self.remote_command = remote_command
        self.pocsag_port = pocsag_port
        self.relay = relay
        self.activity = activity
        self._transmit = threading.Lock()
        self.activity_clients = threading.BoundedSemaphore(8)

    def capabilities(self):
        return {"api": "wpsd-hotspot-agent/v1", "pocsag": bool(self.remote_command),
                "dmr": self.relay is not None, "dmr_format": "m-sms" if self.relay else None,
                "live_activity": bool(self.activity and self.activity.available)}

    def send(self, protocol, payload):
        if not isinstance(payload, dict):
            raise ValueError("Expected a JSON object")
        expected = {"ric", "message"} if protocol == "pocsag" else {
            "destination", "slot", "message",
        }
        if set(payload) != expected:
            raise ValueError("Unexpected or missing fields")
        message = payload["message"]
        if not isinstance(message, str) or not message.strip() or len(message) > 160:
            raise ValueError("Message must contain 1 to 160 characters")
        if not all(char.isprintable() for char in message):
            raise ValueError("Message contains non-printable characters")
        if not self._transmit.acquire(blocking=False):
            raise RuntimeError("A local send action is already running")
        try:
            if protocol == "pocsag":
                ric = checked_int(payload["ric"], 1, 2097151)
                if not message.isascii():
                    raise ValueError("POCSAG requires printable ASCII")
                if not self.remote_command:
                    raise RuntimeError("Local RemoteCommand binary unavailable")
                subprocess.run(
                    [self.remote_command, str(self.pocsag_port), "page", str(ric), message],
                    timeout=8, check=True, stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
            else:
                destination = checked_int(payload["destination"], 1, 16777215)
                slot = checked_int(payload["slot"], 1, 2)
                if self.relay is None:
                    raise RuntimeError("Local DMR relay is disabled")
                self.relay.send(destination, slot, message)
        finally:
            self._transmit.release()
        return {"status": "submitted", "protocol": protocol}


class Handler(BaseHTTPRequestHandler):
    """Authenticate and dispatch the agent's endpoints."""

    def setup(self):
        self.request.settimeout(8)
        super().setup()

    def log_message(self, format, *args):
        return  # Keep payloads, query strings and credentials out of access logs.

    def _json(self, status, body):
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self):
        if compare_digest(self.headers.get("Authorization", "").encode("latin-1"),
                          self.server.agent.auth):
            return True
        self._json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid agent token"})
        return False

    def do_GET(self):
        if not self._authorized():
            return
        if self.path == "/v1/capabilities":
            self._json(HTTPStatus.OK, self.server.agent.capabilities())
        elif self.path == "/v1/activity":
            self._activity()
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint"})

    def _activity(self):
        agent = self.server.agent
        if agent.activity is None or not agent.activity.available:
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "MMDVM activity log unavailable"})
            return
        if not agent.activity_clients.acquire(blocking=False):
            self._json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": "Too many activity subscribers"})
            return
        try:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache, no-transform")
            self.send_header("X-Accel-Buffering", "no")
            self.send_header("Connection", "close")
            self.end_headers()
            revision = -1
            while True:
                new_revision, payload = agent.activity.wait(revision, timeout=5)
                if payload is None:
                    return
                if new_revision != revision:
                    self.wfile.write(b"data: " + payload + b"\n\n")
                    revision = new_revision
                else:
                    self.wfile.write(b": heartbeat\n\n")
                self.wfile.flush()
        except OSError:
            pass  # The subscriber closed the stream.
        finally:
            agent.activity_clients.release()

    def do_POST(self):
        if not self._authorized():
            return
        protocol = {"/v1/pocsag": "pocsag", "/v1/dmr": "dmr"}.get(self.path)
        if protocol is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Unknown endpoint"})
            return
        if (self.headers.get_content_type() != "application/json"
                or self.headers.get("Transfer-Encoding") is not None):
            self._json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Expected JSON"})
            return
        try:
            length = checked_int(int(self.headers.get("Content-Length", "0")),
                                 1, MAX_REQUEST_BYTES)
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            result = self.server.agent.send(protocol, payload)
        except ValueError as err:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(err)})
        except RuntimeError as err:
            self._json(HTTPStatus.CONFLICT, {"error": str(err)})
        except (OSError, subprocess.SubprocessError) as err:
            _LOGGER.warning("Local %s transmit failed (%s)", protocol, type(err).__name__)
            self._json(HTTPStatus.BAD_GATEWAY, {"error": "Local transmit failed or timed out"})
        else:
            self._json(HTTPStatus.ACCEPTED, result)


class AgentServer(ThreadingHTTPServer):
    """Serve the API, optionally with TLS."""

    def __init__(self, address, agent, tls):
        self.agent = agent
        self.tls = tls
        super().__init__(address, Handler)

    def finish_request(self, request, client_address):
        if self.tls:
            request.settimeout(8)
            with self.tls.wrap_socket(request, server_side=True) as secure:
                super().finish_request(secure, client_address)
        else:
            super().finish_request(request, client_address)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--pocsag-port", type=int, default=7642)
    parser.add_argument("--remote-command", default="RemoteCommand")
    parser.add_argument("--tls-cert")
    parser.add_argument("--tls-key")
    parser.add_argument("--dmr-source", type=int, help="Local DMR ID, enables the relay")
    parser.add_argument("--dmr-color-code", type=int, default=1)
    parser.add_argument("--host-port", type=int, default=62032)
    parser.add_argument("--gateway-port", type=int, default=62031)
    parser.add_argument("--host-bind", type=int, default=62033)
    parser.add_argument("--gateway-bind", type=int, default=62034)
    parser.add_argument(
        "--activity-log", default="/var/log/pi-star",
        help="MMDVMHost log file or directory (default: /var/log/pi-star; 'off' disables live activity)",
    )
    parser.add_argument("--dmrgateway-config", default="/etc/dmrgateway")
    parser.add_argument("--talkgroup-directory", default="/usr/local/etc")
    parser.add_argument("--talkgroup-aliases", default="/etc/wpsd-hotspot-talkgroups.csv")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    token = os.environ.get("WPSD_AGENT_TOKEN", "")
    if len(token) < 32 or not token.isascii() or not token.isalnum():
        parser.error("Set WPSD_AGENT_TOKEN to at least 32 ASCII letters/digits")
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("Provide both TLS arguments")
    tls = None
    if args.tls_cert:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(Path(args.tls_cert), Path(args.tls_key))
    relay = activity = None
    try:
        try:
            checked_int(args.port, 1, 65535)
            checked_int(args.pocsag_port, 1, 65535)
            if args.dmr_source is not None:
                checked_int(args.dmr_source, 1, 16777215)
                checked_int(args.dmr_color_code, 0, 15)
                ports = (args.host_port, args.gateway_port, args.host_bind, args.gateway_bind)
                if len(set(ports)) != 4:
                    raise ValueError("The four DMR loopback ports must be different")
                for port in ports:
                    checked_int(port, 1024, 65535)
                relay = Relay(*ports, args.dmr_source, args.dmr_color_code)
        except ValueError as err:
            parser.error(str(err))
        if args.activity_log != "off":
            talkgroups = Talkgroups(args.dmrgateway_config, args.talkgroup_directory,
                                    args.talkgroup_aliases)
            activity = ActivityLog(args.activity_log, talkgroups)
        agent = Agent(token, shutil.which(args.remote_command), args.pocsag_port, relay, activity)
        with AgentServer((args.bind, args.port), agent, tls) as server:
            def stop(signum, frame):
                threading.Thread(target=server.shutdown, daemon=True).start()

            signal.signal(signal.SIGTERM, stop)
            _LOGGER.info("WPSD agent listening on %s:%s (TLS=%s, POCSAG=%s, DMR=%s)",
                         args.bind, args.port, bool(tls), bool(agent.remote_command), bool(relay))
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    finally:
        if activity:
            activity.close()
        if relay:
            relay.close()


if __name__ == "__main__":
    main()

