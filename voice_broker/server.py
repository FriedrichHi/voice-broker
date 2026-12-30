"""Unix socket for the MCP client and HTTP handler for phone approval."""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import struct
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from voice_broker import config, pages
from voice_broker.audit import Audit
from voice_broker.core import APPROVED_ALREADY, Broker
from voice_broker.escalate import Escalator
from voice_broker.notify import NtfyNotifier
from voice_broker.runner import SubprocessRunner
from voice_broker.store import Store

MAX_LINE_BYTES = 256 * 1024  # a request carries texts of up to 20,000 characters
MAX_HTTP_BODY = 16 * 1024  # a passkey registration response fits easily
HTTP_TIMEOUT_SECONDS = 5
HTTP_DEADLINE_SECONDS = 10
MAX_HTTP_CONNECTIONS = 8
MAX_SOCKET_CLIENTS = 16
MAX_SOURCE_CHARS = 80
SOCKET_READ_SECONDS = 5
SOCKET_MODE = 0o660
DEFAULT_CONFIG = "/etc/voice-broker/broker.toml"
DEFAULT_STATE = "/var/lib/voice-broker"
DEFAULT_SOCKET = "/run/voice-broker/broker.sock"
DEFAULT_CLIENT_USER = "agent"
def peer_uid(sock: socket.socket) -> int:
    creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", creds)[1]


def dispatch(broker: Broker, msg: Any) -> dict[str, Any]:
    """Every caller gets an answer: an error nobody expected is recorded and reported, not dropped."""
    try:
        return _dispatch(broker, msg)
    except Exception as exc:  # noqa: BLE001
        broker._audit_rejection("internal_error", where="socket", error=type(exc).__name__)
        return {"error": "the broker hit an internal error. I can't tell whether anything ran; "
                         "check the request before trying again"}


def _dispatch(broker: Broker, msg: Any) -> dict[str, Any]:
    if not isinstance(msg, dict):
        return {"error": "a request is a JSON object"}
    op = msg.get("op")
    if op == "request":
        req = msg.get("request")
        req = req if isinstance(req, dict) else {}
        requester = "voice"
        return broker.request(req, requester)
    if op == "status":
        wait = msg.get("wait", 0)
        return broker.wait_status(str(msg.get("id", "")), float(wait) if isinstance(wait, (int, float)) else 0.0)
    if op == "catalogue":
        return broker.catalogue()
    return {"error": "op must be request, status or catalogue"}


async def _client(broker: Broker, allowed_uid: int, slots: asyncio.Semaphore,
                  reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                  handle: Any = dispatch) -> None:
    try:
        if slots.locked():
            answer: dict[str, Any] = {"error": "busy"}
        elif peer_uid(writer.get_extra_info("socket")) != allowed_uid:
            answer = {"error": "not allowed"}
        else:
            async with slots:
                try:
                    msg = json.loads(await asyncio.wait_for(reader.readline(), SOCKET_READ_SECONDS))
                except (ValueError, asyncio.LimitOverrunError, TimeoutError):
                    msg = None
                answer = await asyncio.to_thread(handle, broker, msg)
        writer.write(json.dumps(answer).encode() + b"\n")
        await writer.drain()
    finally:
        writer.close()


async def serve_socket(broker: Broker, path: Path, allowed_uid: int, handle: Any = dispatch,
                       mode: int = SOCKET_MODE) -> None:
    path.unlink(missing_ok=True)
    slots = asyncio.Semaphore(MAX_SOCKET_CLIENTS)
    server = await asyncio.start_unix_server(
        lambda r, w: _client(broker, allowed_uid, slots, r, w, handle), path=str(path), limit=MAX_LINE_BYTES
    )
    os.chmod(path, mode)
    async with server:
        await server.serve_forever()


REQUEST_ID = re.compile(r"[0-9a-f]{32}")
APPROVE_PATH = re.compile(r"^/c/([0-9a-f]{32})(?:/(details|options|confirm))?$")
REVIEW_PATH = re.compile(r"^/b/([0-9a-f]{32})(/details)?$")


def decide_handler(broker: Broker) -> type[BaseHTTPRequestHandler]:
    class Decide(BaseHTTPRequestHandler):
        timeout = HTTP_TIMEOUT_SECONDS

        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            match = APPROVE_PATH.match(self.path)
            if match and match.group(2) is None:
                return self._raw(200, pages.APPROVE_PAGE.encode(), pages.PAGE_HEADERS)
            review = REVIEW_PATH.match(self.path)
            if review and review.group(2) is None:
                return self._raw(200, pages.REVIEW_PAGE.encode(), pages.PAGE_HEADERS)
            if self.path == "/enroll":
                return self._raw(200, pages.ENROL_PAGE.encode(), pages.PAGE_HEADERS)
            if self.path == "/static/broker.js":
                return self._raw(200, pages.SCRIPT.encode(), pages.SCRIPT_HEADERS)
            return self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            body = self._body()
            if body is None:
                return None
            token = str(body.get("token", ""))
            match = APPROVE_PATH.match(self.path)
            review = REVIEW_PATH.match(self.path)
            source = self._source()
            try:
                if review and review.group(2):
                    answer = broker.review_details(review.group(1), token, source)
                elif self.path == "/decide":
                    wanted = str(body.get("id", ""))
                    if not REQUEST_ID.fullmatch(wanted) or not token.isascii():
                        return self._send(403, {"ok": False, "reason": "unknown request or wrong token"})
                    answer = broker.decide(wanted, token, str(body.get("decision", "")), source)
                elif self.path == "/enroll/options":
                    answer = broker.enrol_options(token)
                elif self.path == "/enroll/finish":
                    answer = broker.enrol_finish(token, body.get("credential"), body.get("existing"), source)
                elif match and match.group(2) == "details":
                    answer = broker.tier_c_details(match.group(1), token, source=source)
                elif match and match.group(2) == "options":
                    answer = broker.tier_c_options(match.group(1), token, source)
                elif match and match.group(2) == "confirm":
                    answer = broker.tier_c_confirm(match.group(1), token, body.get("credential"), source)
                else:
                    return self._send(404, {"error": "not found"})
                # Only the page asks for this. A button in the notification gets its answer at once.
                if body.get("page") is True and answer.get("ok") and answer.get("state") in APPROVED_ALREADY:
                    answer = {**answer, "state": broker.outcome(match.group(1) if match else str(body.get("id", "")))}
            except Exception as exc:  # noqa: BLE001 (the phone gets an answer; the error is recorded)
                broker._audit_rejection("internal_error", where="phone", error=type(exc).__name__, source=source)
                return self._send(500, {"error": "the broker hit an internal error"})
            return self._send(200 if answer.get("ok") else 403, answer)

        def _source(self) -> str:
            """Where the request came from, for the audit log: the connecting address, and what the
            proxy in front of the page says about the device behind it. The second part is a header
            that anyone who reaches the listener could set; it is recorded, never trusted."""
            peer = str(self.client_address[0])
            said = "".join(ch for ch in self.headers.get("X-Forwarded-For", "") if ch.isascii() and ch.isprintable())
            return (f"{peer} (forwarded for {said})" if said else peer)[:MAX_SOURCE_CHARS]

        def _body(self) -> dict[str, Any] | None:
            length = self.headers.get("Content-Length", "")
            if not length.isdigit() or not 0 < int(length) <= MAX_HTTP_BODY:
                self._send(413, {"error": "body missing or too large"})
                return None
            try:
                body = json.loads(self.rfile.read(int(length)))
            except ValueError:
                self._send(400, {"error": "not JSON"})
                return None
            if not isinstance(body, dict):
                self._send(400, {"error": "not a JSON object"})
                return None
            return body

        def _send(self, status: int, body: dict[str, Any]) -> None:
            self._raw(status, json.dumps(body).encode(), {"Content-Type": "application/json", "Cache-Control": "no-store"})

        def _raw(self, status: int, data: bytes, headers: dict[str, str]) -> None:
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            """Decisions go to the audit log; request lines are not logged."""

    return Decide


class BoundedHTTPServer(ThreadingHTTPServer):
    """At most MAX_HTTP_CONNECTIONS at once; each connection is closed after HTTP_DEADLINE_SECONDS
    in total, so drip-fed requests can't hold threads."""

    daemon_threads = True
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler],
                 max_connections: int = MAX_HTTP_CONNECTIONS) -> None:
        super().__init__(address, handler)
        self._slots = threading.BoundedSemaphore(max_connections)
        self._timers: dict[Any, threading.Timer] = {}

    def process_request(self, request: Any, client_address: Any) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        self._timers[request] = self._cut_after(request, HTTP_DEADLINE_SECONDS)
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._timers.pop(request).cancel()
            self._slots.release()

    def _cut_after(self, request: Any, seconds: float) -> threading.Timer:
        timer = threading.Timer(seconds, _cut, args=(request,))
        timer.daemon = True
        timer.start()
        return timer

    def allow(self, request: Any, seconds: float) -> None:
        """More time to answer one request. Only for one that was read whole and allowed: until then the
        short deadline counts, so that a stranger can't hold a thread."""
        self._timers[request].cancel()
        self._timers[request] = self._cut_after(request, seconds)


def _cut(request: socket.socket) -> None:
    try:
        request.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def build_broker(cfg_path: Path, state: Path) -> tuple[Broker, config.Config]:
    def load() -> config.Config:
        return config.load(cfg_path)

    cfg = load()
    notifier = NtfyNotifier(cfg.ntfy_url, cfg.ntfy_topic, cfg.ntfy_token_file, cfg.approval_url, cfg.passkey_url,
                            cfg.request_priority)
    passkeys = None
    if cfg.rp_id and cfg.passkey_url:
        from voice_broker.passkey import Passkeys  # needs the webauthn package (the release's environment)

        passkeys = Passkeys(state / "passkeys.db", cfg.rp_id, cfg.passkey_url)
    broker = Broker(load, Store(state / "broker.db"), SubprocessRunner(), notifier,
                    Audit(state / "audit.jsonl", mirror=sys.stderr), state / "STOP", passkeys=passkeys)
    return broker, cfg


def start_escalator(broker: Broker) -> threading.Event:
    """Approvals left waiting are announced again (escalate.py); the thread ends with the broker."""
    stop = threading.Event()
    escalator = Escalator(broker.load_config, broker.store, broker.notifier, broker.audit,
                          broker.stop_flag, drop_outdated=broker.drop_outdated_now)
    threading.Thread(target=escalator.run_forever, args=(stop,), daemon=True, name="escalator").start()
    return stop


def listener_address(address: str) -> tuple[str, int]:
    """The embedded listener speaks plain HTTP. TLS belongs on a separate proxy."""
    url = urllib.parse.urlsplit(address)
    if (url.scheme != "http" or not url.hostname or url.username is not None
            or url.password is not None or not url.port or url.path not in ("", "/")
            or url.query or url.fragment or url.hostname in ("0.0.0.0", "::")):
        raise config.ConfigError("listen (or approval_url without it) must be http://host:port on a private interface")
    return url.hostname, url.port


def main() -> None:
    if sys.argv[1:] == ["mcp"]:
        # The name of the package has to be enough for a client to start the desktop version's connection.
        from voice_broker import desktop
        raise SystemExit(desktop.main(["mcp"]))
    if not sys.platform.startswith("linux"):
        raise SystemExit("Use voice-desktop serve on this platform.")
    import pwd
    cfg_path = Path(os.environ.get("VOICE_BROKER_CONFIG", DEFAULT_CONFIG))
    state = Path(os.environ.get("VOICE_BROKER_STATE", DEFAULT_STATE))
    sock = Path(os.environ.get("VOICE_BROKER_SOCKET", DEFAULT_SOCKET))
    client_uid = pwd.getpwnam(os.environ.get("VOICE_BROKER_CLIENT_USER", DEFAULT_CLIENT_USER)).pw_uid
    broker, cfg = build_broker(cfg_path, state)
    for line in config.looser(cfg):
        print("Good to know: " + line, file=sys.stderr)
    http = BoundedHTTPServer(listener_address(cfg.listen or cfg.approval_url), decide_handler(broker))
    threading.Thread(target=http.serve_forever, daemon=True).start()
    start_escalator(broker)
    asyncio.run(serve_socket(broker, sock, client_uid))


if __name__ == "__main__":
    main()
