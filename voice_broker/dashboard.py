"""Owner-only desktop settings. This listener never handles approval decisions."""
from contextlib import closing
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import urllib.error
import urllib.request
import webbrowser

import segno

from voice_broker import desktop, desktop_ipc as ipc, desktop_policy as policy, workflow
from voice_broker.notify import _NoRedirect
from voice_broker.server import BoundedHTTPServer

UI = Path(__file__).parent / "ui"
ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript"), "/ntfy.yaml": ("ntfy.yaml", "text/plain")}
TTL = 1800
MAX_SETTINGS_BYTES = 32768


def revision(prefs):
    return sha256(json.dumps(prefs, sort_keys=True).encode()).hexdigest()


def read_rows(path, sql):
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.5)) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql)]


def available(name):
    try:
        policy.discover(name)
        return True
    except ValueError:
        return False


def status(root):
    snap = ipc.call(root, {"op": "snapshot"}, timeout=.8)
    verified = read_rows(root / "broker.db", "SELECT 1 FROM approvals WHERE target='desktop.verify' "
                         "AND state='done' LIMIT 1")
    # No answer in time is not the same as not running: then its sign of life was there a moment ago.
    busy = snap.get("outcome") == "unknown" or bool(snap.get("busy"))
    return dict(verified=bool(verified), busy=busy, online=busy or "windows" in snap, windows=snap.get("windows", []), since=snap.get("since"),
                stopped=(root / "STOP").exists(),
                sessions=policy.sessions.overview(root / "managed"),
                keys=read_rows(root / "passkeys.db",
                               "SELECT substr(id,1,8) AS prefix,created FROM passkeys ORDER BY created"),
                recent=read_rows(root / "broker.db",
                                 "SELECT target,tier,state,created FROM approvals ORDER BY rowid DESC LIMIT 12"))


def usable(path):
    """Whether a program saved at pairing is still there. What counts is this path, not PATH today."""
    return Path(path).is_file() and os.access(path, os.X_OK)


def state(root):
    settings = json.loads((root / "desktop.json").read_bytes())
    prefs = workflow.load(root)
    return dict(**status(root), backup=(root / "previous-workflow.json").is_file(), schema=workflow.FIELDS, presets=workflow.PRESETS,
                portable=list(workflow.PORTABLE), prefs=prefs, revision=revision(prefs),
                platform=sys.platform, clients=desktop.client_config(root).split("\n\n"),
                available={n: available(n) for n in ("git", "codex", "hermes")},
                agents=sorted(set(settings.get("tools", {})) - {"git"}),
                missing=sorted(n for n, path in settings.get("tools", {}).items() if not usable(path)),
                workspace=settings.get("workspace", ""), phone=settings.get("phone"),
                topic="voice-" + secrets.token_hex(12))


def topic_address(body):
    ntfy, topic = policy.origin(body["ntfy"]), body["topic"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", topic):
        raise ValueError("Use letters, digits, underscores or dashes for the topic.")
    return ntfy + "/" + topic


def send_code(address, token, code):
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(address + "/json?poll=1&since=latest", timeout=3):
            raise ValueError("Anonymous reading is enabled. Restrict access before pairing.")
    except urllib.error.HTTPError as error:
        error.close()
        if error.code not in (401, 403):
            raise ValueError("Could not verify topic privacy. Check the ntfy address.") from None
    origin, topic = address.rsplit("/", 1)
    data = json.dumps(dict(topic=topic, title="Voice Broker setup",
                           message=f"Enter {code} on your computer within five minutes.")).encode()
    request = urllib.request.Request(origin, data=data, headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with opener.open(request, timeout=4) as response:
        if response.status != 200:
            raise ValueError("Check your publish token and topic.")


def start(root):
    with ipc.owner(root):
        policy.load(root)
        (root / "STOP").unlink(missing_ok=True)
        subprocess.Popen([sys.executable, "-I", "-m", "voice_broker.desktop",
                          "--profile", str(root), "serve"], cwd=Path.home(),
                         env=policy.sessions.desktop_environment(), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=os.name != "nt",
                         creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    for _ in range(25):
        if "windows" in ipc.call(root, {"op": "snapshot"}, timeout=.4):
            return
        time.sleep(.1)
    raise ValueError("Start unconfirmed. Refresh or run voice-desktop serve to see diagnostics.")


class Panel:
    def __init__(self, root):
        self.root = root
        self.key = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.deadline = time.monotonic() + TTL
        self.pending = None
        self.next_send = 0
        self.opened = False

    def expire(self):
        if self.pending and self.pending.expires <= time.monotonic():
            self.pending = None

    def prepare(self, body):
        if json.loads((self.root / "desktop.json").read_bytes()) != {"format": 1}:
            raise ValueError("This profile is already paired.")
        address = topic_address(body)
        token = body["token"]
        if not re.fullmatch(r"[A-Za-z0-9._~-]{8,512}", token):
            raise ValueError("Check your ntfy publish token.")
        repo = Path(body["workspace"])
        if not repo.is_absolute() or repo == self.root or self.root in repo.parents or repo in self.root.parents:
            raise ValueError("Choose an absolute path to a separate disposable Git checkout.")
        agents = body["agents"]
        if not isinstance(agents, list) or not agents or not set(agents) <= {"hermes", "codex"}:
            raise ValueError("Select an installed agent.")
        tools = {n: policy.discover(n) for n in set(agents) | {"git"}}
        policy.check_tools(tools)
        try:
            policy.sessions.validate_folder(repo.as_posix(), None, expected=repo)
        except (OSError, ValueError):
            raise ValueError("Choose a local Git checkout without links and with a .git directory.") from None
        # Everything that will be saved is fixed here, before the code goes out. The page shows this
        # summary, not its own form, and has to name its revision to confirm it.
        args = SimpleNamespace(approval=policy.origin(body["approval"]), ntfy=policy.origin(body["ntfy"]),
                               topic=body["topic"], agent=agents, workspace=repo, tools=tools)
        if args.approval == args.ntfy:
            raise ValueError("Use separate approval and ntfy origins.")
        if time.monotonic() < self.next_send:
            raise ValueError("Wait 30 seconds before sending another code.")
        with ipc.owner(self.root):
            self.pending = None
        # The final configure operation takes the lock again and rechecks the empty profile.
        code = f"{secrets.randbelow(1000000):06d}"
        send_code(address, token, code)
        self.next_send = time.monotonic() + 30
        self.pending = SimpleNamespace(args=args, token=token, code=code, left=5,
                                       revision=secrets.token_hex(16), expires=time.monotonic() + 300)

    def awaiting(self):
        """The setup that waits for its code, without the code and the token."""
        p = self.pending
        if p is None:
            return None
        return dict(revision=p.revision, agents=sorted(p.args.agent), workspace=str(p.args.workspace),
                    ntfy=p.args.ntfy, topic=p.args.topic, approval=p.args.approval, programs=p.args.tools)

    def view(self):
        return dict(**state(self.root), pending=self.awaiting())

    def act(self, body):
        root = self.root
        desktop.check(root)
        self.expire()
        op = body["op"]
        if op == "state":
            return self.view()
        if op == "status":
            return status(root)
        if op == "qr":
            url = topic_address(body)
            return dict(url=url, image=segno.make_qr(url).png_data_uri(scale=5))
        if op == "send":
            self.prepare(body)
            return self.awaiting()
        if op == "cancel":
            self.pending = None
            return {}
        if op == "pair":
            p = self.pending
            if not p:
                raise ValueError("Request a new code.")
            if body.get("revision") != p.revision:
                raise ValueError("This setup was changed or replaced. Start over and request a new code.")
            p.left -= 1
            if p.left == 0:
                self.pending = None
            if not secrets.compare_digest(p.code, body["code"]):
                raise ValueError("That code did not match." if p.left else "Request a new code.")
            self.pending = None
            desktop.configure(root, p.args, token=p.token, tools=p.args.tools)
        elif op == "export":
            return workflow.export(workflow.load(root))
        elif op == "previous":
            try:
                return {"text": (root / "previous-workflow.json").read_text(encoding="utf-8")}
            except FileNotFoundError:
                raise ValueError("No previous settings yet.") from None
        elif op == "preview":
            prefs = workflow.load(root)
            values = workflow.preview(body["text"], prefs)
            return dict(changes={k: values[k] for k in workflow.PORTABLE if values[k] != prefs[k]},
                        revision=revision(prefs))
        elif op in ("save", "apply"):
            with ipc.owner(root):
                prefs = workflow.load(root)
                if body["revision"] != revision(prefs):
                    raise ValueError("Settings changed in another window. Reload and review them again.")
                values = (workflow.preview(body["text"], prefs) if op == "apply"
                          else workflow.validate(body["prefs"]))
                self.check_enabled(prefs, values)
                if op == "apply":
                    workflow.save_private(root / "previous-workflow.json", workflow.export(prefs))
                workflow.save_private(root / "workflow.json", values)
        elif op == "start":
            start(root)
        elif op == "stop":
            (root / "STOP").touch()
        elif op == "enrol":
            desktop.run(SimpleNamespace(profile=root, command="enrol"))
        elif op in ("tap", "verify", "close"):
            target = {"tap": "desktop.check", "verify": "desktop.verify", "close": "worker.stop"}[op]
            receipt = ipc.call(root, {"op": "request", "request": {
                "kind": "action", "target": target, "idempotency_key": secrets.token_hex(16)}}, timeout=7)
            if receipt.get("state") not in {"pending", "done", "running", "approved"}:
                raise ValueError("Check recent activity and broker status before trying again.")
        else:
            raise ValueError("Unknown settings operation.")
        return self.view()

    def check_enabled(self, before, after):
        """An agent that is switched on again has to be there."""
        tools = json.loads((self.root / "desktop.json").read_bytes()).get("tools", {})
        added = {a for a in ("codex", "hermes") if a in tools and after[a] and not before[a]}
        if added:
            policy.check_tools(tools, added)


def listener(panel):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, number, value, mime="application/json"):
            data = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(number)
            self.send_header("Content-Type", mime + "; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; "
                             "frame-ancestors 'none'; form-action 'none'; base-uri 'none'; object-src 'none'")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def host(self):
            return "127.0.0.1:" + str(self.server.server_port)

        def do_GET(self):
            if self.headers.get_all("Host") != [self.host()] or self.path not in ASSETS:
                return self.reply(404, {})
            name, mime = ASSETS[self.path]
            self.reply(200, (UI / name).read_bytes(), mime)

        def do_POST(self):
            lengths = self.headers.get_all("Content-Length", [])
            if ("Transfer-Encoding" in self.headers or len(lengths) != 1
                    or not re.fullmatch(r"[0-9]{1,10}", lengths[0])):
                return self.reply(400, {})
            size = int(lengths[0])
            # Windows may reset the socket when a handler closes it with POST data
            # unread. Consume small rejected requests too, without parsing them.
            # The server also enforces a wall-clock deadline on each connection.
            if size > 2 * MAX_SETTINGS_BYTES:
                return self.reply(413, {})
            raw = self.rfile.read(size)
            if len(raw) != size:
                return self.reply(400, {})
            if (self.path != "/api" or self.headers.get_all("Host") != [self.host()]
                    or self.headers.get_all("Origin") != ["http://" + self.host()]
                    or self.headers.get_all("Content-Type") != ["application/json"]
                    or len(self.headers.get_all("X-Voice-Session", [])) != 1
                    or not secrets.compare_digest(self.headers.get("X-Voice-Session", "").encode(),
                                                  panel.key.encode())):
                return self.reply(403, {"error": "Open settings from the desktop command."})
            if not 0 < size <= MAX_SETTINGS_BYTES:
                return self.reply(413, {})
            try:
                body = json.loads(raw, object_pairs_hook=workflow.unique)
                with panel.lock:
                    if time.monotonic() >= panel.deadline:
                        return self.reply(403, {"error": "This page expired. Open Voice Broker again with its icon, or from the terminal."})
                    if body["op"] != "status":
                        panel.deadline = time.monotonic() + TTL
                    result = panel.act(body)
                    panel.opened = True
                self.reply(200, result)
            except Exception as exc:
                message = "Check your configuration, network and broker status."
                if type(exc) in (ValueError, RuntimeError) and str(exc):
                    message = str(exc)
                if isinstance(exc, json.JSONDecodeError):
                    message = "Invalid JSON. Choose a Voice Broker profile."
                self.reply(400, {"error": message})

    return BoundedHTTPServer(("127.0.0.1", 0), Handler)


def show(address, failed):
    """Open the browser, and don't fail in silence: whoever clicked an icon has no terminal to look at."""
    try:
        opened = webbrowser.open(address)
    except Exception:
        opened = False
    if not opened:
        failed(f"Your browser did not open. Open this file in it, on this computer only:\n\n{address}")


def open_panel(root, no_browser=False, failed=print):
    desktop.require_standard_user()
    panel = Panel(root)
    with listener(panel) as server:
        server.timeout = 1
        url = f"http://127.0.0.1:{server.server_port}/#{panel.key}"
        link = root / ("open-" + secrets.token_hex(6) + ".html")
        try:
            # Keep the capability out of terminal logs, server request URLs and browser launch argv.
            with os.fdopen(os.open(link, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as file:
                file.write(f'<meta name="referrer" content="no-referrer"><meta http-equiv="refresh" '
                           f'content="0;url={url}"><a href="{url}">Open Voice Broker</a>')
            print("Open this private file on this computer only. Ctrl+C closes settings.", flush=True)
            print(link.as_uri(), flush=True)
            if not no_browser:
                threading.Thread(target=show, args=(link.as_uri(), failed), daemon=True).start()
            while time.monotonic() < panel.deadline:
                server.handle_request()
                with panel.lock:
                    panel.expire()
                    if panel.opened:
                        link.unlink(missing_ok=True)
        finally:
            link.unlink(missing_ok=True)
