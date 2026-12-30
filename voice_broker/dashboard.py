"""Owner-only desktop settings. This listener never handles approval decisions."""
from contextlib import closing, contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import urllib.error
import urllib.request
import webbrowser

import segno

from voice_broker import autostart, desktop, desktop_ipc as ipc, desktop_policy as policy, workflow
from voice_broker.desktop import LOG, LOG_BEGINS, STOP_SECONDS
from voice_broker.notify import _NoRedirect
from voice_broker.problems import Problem, Said, UNCHANGED
from voice_broker.server import BoundedHTTPServer

UI = Path(__file__).parent / "ui"
ASSETS = {"/": ("index.html", "text/html"), "/style.css": ("style.css", "text/css"),
          "/app.js": ("app.js", "text/javascript"), "/words.js": ("words.js", "text/javascript"),
          "/picture.js": ("picture.js", "text/javascript"),
          "/ntfy.yaml": ("ntfy.yaml", "text/plain")}
TTL = 1800
MAX_SETTINGS_BYTES = 32768
CODE_SECONDS, CODE_TRIES, CODE_PAUSE = 300, 5, 30
START_SECONDS = 20          # a slow computer may need a while to load the program
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{71B5396C-F43C-4AFA-B969-69C9CAD3D5D2}_is1"
SLOW_SECONDS = 60           # for an allowed request that stops or starts the broker
LOG_SHOWN = 20000
CHANGES = {"send", "pair", "save", "apply", "autostart", "start"}
NOT_SAVED = "No code was sent and nothing was saved."
NOT_SURE = "Nothing was saved. The code may still arrive, but it won't count."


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
    off = ipc.Off(root)
    stop = off.mark()
    # Asked to stop is not stopped: only then the lock is looked at, so that a start is never in the way of this.
    stopping = off.exists() and not ipc.let_go(root, 0)
    # Asked to stop comes first: the broker may have answered a moment before.
    asked = bool(stop) or off.exists()
    return dict(verified=bool(verified), busy=busy and not asked, online=(busy or "windows" in snap) and not asked,
                windows=[] if asked else snap.get("windows", []), since=None if asked else snap.get("since"),
                stopped=bool(stop) and not stopping, stopping=stopping, stop=stop,
                sessions=policy.sessions.overview(root / "managed"),
                keys=read_rows(root / "passkeys.db",
                               "SELECT substr(id,1,8) AS prefix,created FROM passkeys ORDER BY created"),
                # One that ran out of time is only marked so when somebody asks for it.
                recent=read_rows(root / "broker.db", "SELECT target,tier,CASE WHEN state='pending' AND expires<="
                                 f"{time.time():.3f} THEN 'expired' ELSE state END AS state,created "
                                 "FROM approvals ORDER BY rowid DESC LIMIT 12"))


def usable(path):
    """Whether a program saved at pairing is still there. What counts is this path, not PATH today."""
    return Path(path).is_file() and os.access(path, os.X_OK)


def state(root):
    settings = json.loads((root / "desktop.json").read_bytes())
    prefs = workflow.load(root)
    return dict(**status(root), backup=(root / "previous-workflow.json").is_file(), schema=workflow.FIELDS, presets=workflow.PRESETS,
                portable=list(workflow.PORTABLE), prefs=prefs, revision=revision(prefs),
                platform=sys.platform, command=desktop.command(root), installed=installed(), older=str(older() or ""),
                clients=desktop.client_config(root).split("\n\n"),
                available={n: available(n) for n in ("git", "codex", "hermes")},
                agents=sorted(set(settings.get("tools", {})) - {"git"}),
                missing=sorted(n for n, path in settings.get("tools", {}).items() if not usable(path)),
                workspace=settings.get("workspace", ""), phone=settings.get("phone"),
                port=policy.LISTEN.rpartition(":")[2], topic="voice-" + secrets.token_hex(12))


def topic_address(body):
    ntfy, topic = policy.origin(body["ntfy"], "ntfy"), body["topic"]
    if not isinstance(topic, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", topic):
        raise Problem("This topic name can't be used.",
                      "Use letters, digits, underscores or dashes, without spaces, up to 64 of them.", field="topic", kept=UNCHANGED)
    return ntfy + "/" + topic


def no_answer(error):
    """Why a server couldn't be reached, in words. The detail names the kind of error and nothing else."""
    reason = getattr(error, "reason", error)
    detail = type(reason).__name__
    if isinstance(reason, ssl.SSLError):
        return Problem("This computer doesn't trust your ntfy server's certificate.",
                       "Check that the address is right and that the certificate is valid for it.",
                       kept=NOT_SAVED, field="ntfy", action="again", detail=detail)
    if isinstance(reason, TimeoutError):
        return Problem("Your ntfy server took too long to answer.", "Check whether it is running, then try again.",
                       kept=NOT_SAVED, field="ntfy", action="again", detail=detail)
    return Problem("Your ntfy server can't be reached.",
                   "Check the address, whether the server is running, and whether this computer is online.",
                   kept=NOT_SAVED, field="ntfy", action="again", detail=detail)


def answered_with(status, where, asked):
    """An answer that isn't the hoped-for one."""
    if status >= 500:
        return Problem("Your ntfy server has a problem of its own.", "Look at its log, or try again in a minute.",
                       kept=NOT_SAVED, field="ntfy", action="again", detail=f"HTTP {status} {asked}")
    if where == "token":
        return Problem("Your ntfy server didn't accept the access token.",
                       "Create a token for a user who may write to this topic, and paste it again.",
                       kept=NOT_SAVED, field="secret", detail=f"HTTP {status} {asked}")
    return Problem("This doesn't look like a protected ntfy server.",
                   "Check the address. It should lead straight to your ntfy server, without a detour to another page.",
                   kept=NOT_SAVED, field="ntfy", detail=f"HTTP {status} {asked}")


def check_private(address):
    """Ask for the topic without a login. Only a server that refuses keeps strangers out."""
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(address + "/json?poll=1&since=latest", timeout=3):
            raise Problem("Anybody can read this topic without signing in.",
                          "Switch that off on your ntfy server first. Otherwise strangers could read your requests and approve them.",
                          kept=NOT_SAVED, field="topic", detail="anonymous read allowed")
    except urllib.error.HTTPError as error:
        error.close()
        if error.code not in (401, 403):
            raise answered_with(error.code, "server", "when asked for the topic") from None
    except (OSError, ValueError) as error:
        if isinstance(error, Problem):
            raise
        raise no_answer(error) from None
    return opener


def send_code(address, token, code):
    opener = check_private(address)
    origin, topic = address.rsplit("/", 1)
    data = json.dumps(dict(topic=topic, title="Voice Broker setup",
                           message=f"Enter {code} on your computer within five minutes.")).encode()
    request = urllib.request.Request(origin, data=data, headers={
        "Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with opener.open(request, timeout=4) as response:
            if response.status != 200:
                raise answered_with(response.status, "token", "when sending")
    except urllib.error.HTTPError as error:
        error.close()
        raise answered_with(error.code, "token", "when sending") from None
    except (OSError, ValueError) as error:
        if isinstance(error, Problem):
            raise
        found = no_answer(error)
        # Only a server that was never reached surely sent nothing.
        if not isinstance(getattr(error, "reason", error), (ConnectionRefusedError, socket.gaierror, ssl.SSLCertVerificationError)):
            found.kept = NOT_SURE
        raise found from None


def check_folder(body, root):
    """The project folder, checked in the order in which a person can fix things."""
    given = body["workspace"]
    if not isinstance(given, str) or not given.strip():
        raise Problem("Voice Broker needs a project folder.", "Enter the full path of a folder that uses Git.", field="workspace", kept=UNCHANGED)
    repo = Path(given.strip())
    example = r"C:\Projects\sample" if os.name == "nt" else "/home/you/projects/sample"
    if not repo.is_absolute():
        raise Problem("This isn't a full path.", f"Start at the top, for example {example}.", field="workspace", kept=UNCHANGED)
    if repo == root or root in repo.parents or repo in root.parents:
        raise Problem("This folder contains Voice Broker's own settings.", "Choose a separate project folder.", field="workspace", kept=UNCHANGED)
    try:
        policy.sessions.validate_folder(repo.as_posix(), None, expected=repo)
    except (OSError, ValueError):
        if not repo.is_dir():
            raise Problem("There is no folder at this path.", "Check the spelling, or create the folder first.",
                          field="workspace", kept=UNCHANGED) from None
        if not (repo / ".git").is_dir():
            raise Problem("This folder doesn't use Git yet.",
                          "Choose the main folder of a Git project, or open a terminal in this folder and run: git init",
                          field="workspace", kept=UNCHANGED) from None
        raise Problem("This folder can't be used, because it is a link, on a network drive, or belongs to somebody else.",
                      "Choose a normal folder of your own on this computer.", field="workspace", kept=UNCHANGED) from None
    desktop.check_path(repo)
    return repo


def check_agents(body):
    agents = body["agents"]
    if not isinstance(agents, list) or not agents or not set(agents) <= {"hermes", "codex"}:
        raise Problem("No agent is selected.", "Choose Codex, Hermes or both.", field="agents", kept=UNCHANGED)
    tools = {n: policy.discover(n) for n in set(agents) | {"git"}}
    policy.check_tools(tools)
    return agents, tools


def log_end(root, size):
    """The last part of the log, without reading more than that."""
    with (root / LOG).open("rb") as file:
        file.seek(0, os.SEEK_END)
        file.seek(max(0, file.tell() - size))
        return file.read(size).decode("utf-8", errors="replace")


def last_words(root):
    """The last line the broker wrote before it stopped."""
    try:
        lines = [line.strip() for line in log_end(root, LOG_SHOWN).splitlines()]
    except OSError:
        return ""
    return next((line for line in reversed(lines) if line and not line.startswith(LOG_BEGINS)), "")


def start(root, seen="", resume=False):
    """Start the broker because the owner said so, or, with `resume`, after a pause of our own. `seen` is the
    mark of the Stop the owner had in front of them. Only that one ends. A later one counts, also while it starts."""
    off = ipc.Off(root)
    with ipc.owner(root), desktop.logged(root):
        policy.load(root)
        if resume and off.stopped():
            return
        if not resume and not off.lift(seen):
            raise Problem("Voice Broker was stopped in the meantime, so it wasn't started.",
                          "If you want it to run, refresh, then start it again.", kept="It stays off.", action="refresh")
        proc = subprocess.Popen([sys.executable, "-I", "-X", "utf8", "-m", "voice_broker.desktop",
                                 "--profile", str(root), "serve"], cwd=Path.home(),
                                env=policy.sessions.desktop_environment(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=os.name != "nt",
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    until = time.monotonic() + START_SECONDS
    while time.monotonic() < until:
        if off.stopped() or "windows" in ipc.call(root, {"op": "snapshot"}, timeout=.4):
            return
        if proc.poll() is not None:
            raise Problem("Voice Broker stopped right after starting.", last_words(root) or "Open the log below for the reason.",
                          kept="Your settings are unchanged.", action="log", detail=f"exit code {proc.returncode}")
        time.sleep(.1)
    raise Problem("Voice Broker is taking longer than usual to start.",
                  "It may still be on its way. Wait a moment, then refresh.", kept="Your settings are unchanged.", action="refresh")


def stop(root):
    """The owner's Stop. Answers only when the broker is really gone."""
    ipc.Off(root).ask()
    if not ipc.let_go(root, STOP_SECONDS):
        raise Problem("Voice Broker hasn't stopped yet.", "It is finishing something. Wait a moment, then refresh.",
                      kept="It takes no new requests.", action="refresh")


@contextmanager
def paused(root):
    """No broker runs inside, and an owner's Stop is left alone. Starting again is the caller's part.
    If the broker needs too long, the pause stays, so that the page goes on saying "Stopping". The next start clears it."""
    pause = ipc.Off(root).pause
    pause.touch()
    if not ipc.let_go(root, STOP_SECONDS):
        raise Problem("Voice Broker is still finishing something, so the settings can't be changed right now.",
                      "It stops when that is done. Wait a moment, then refresh, start it and save again.",
                      kept="Nothing was saved.", action="refresh")
    try:
        yield
    finally:
        pause.unlink(missing_ok=True)


def size(path):
    try:
        return path.stat().st_size
    except OSError:
        return None


def installed():
    """Whether Windows' own list of installed apps can remove this: it knows the folder above the program's."""
    if os.name != "nt" or Path(sys.prefix).parent.name != "program":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
            return Path(winreg.QueryValueEx(key, "InstallLocation")[0]) == Path(sys.prefix).parent.parent
    except OSError:
        return False


def older():
    """An installation from the source code beside this one. The installer leaves it alone, so the page has to say it's there."""
    if os.name != "nt" or "LOCALAPPDATA" not in os.environ:
        return None
    path = Path(os.environ["LOCALAPPDATA"]) / "VoiceBrokerRuntime"
    ours = (path / "Scripts/pythonw.exe").is_file() and (path / "Lib/site-packages/voice_broker").is_dir()
    return path if ours and path.resolve() != Path(sys.prefix).resolve() else None


def places(root):
    """Everything Voice Broker keeps on this computer. The ids are what `reveal` accepts."""
    found = json.loads((root / "desktop.json").read_bytes())
    rows = [("settings", root, None), ("requests", root / "broker.db", True), ("audit", root / "audit.jsonl", True),
            ("sessions", root / "managed", None), ("log", root / LOG, True), ("program", Path(sys.prefix), None)]
    if found.get("workspace"):
        rows.append(("workspace", Path(found["workspace"]), None))
    if older():
        rows.append(("older", older(), None))
    return [dict(id=name, path=str(path), there=path.exists(), size=size(path) if is_file else None)
            for name, path, is_file in rows]


def reveal(root, name):
    """Show one of our own places in the file manager. The page can only name it, never give a path."""
    path = next((Path(p["path"]) for p in places(root) if p["id"] == name), None)
    if path is None:
        raise Said("Unknown place")
    folder = path if path.is_dir() else path.parent
    try:
        if os.name == "nt":
            os.startfile(folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as error:
        raise Problem("Your file manager didn't open.", "Copy the path and open it yourself.",
                      detail=type(error).__name__, kept=UNCHANGED) from None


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

    def unpaired(self):
        if json.loads((self.root / "desktop.json").read_bytes()) != {"format": 1}:
            raise Problem("This computer is already set up with a phone.",
                          "To use another phone connection or folder, set up a new profile. The guide says how.", kept=UNCHANGED)

    def prepare(self, body):
        self.unpaired()
        repo = check_folder(body, self.root)
        agents, tools = check_agents(body)
        address = topic_address(body)
        approval = policy.origin(body["approval"], "approval")
        token = body["token"]
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~-]{8,512}", token):
            raise Problem("The access token is missing or incomplete.",
                          "Copy the whole token from your ntfy server. It usually starts with tk_.", field="secret", kept=UNCHANGED)
        # Everything that will be saved is fixed here, before the code goes out. The page shows this
        # summary, not its own form, and has to name its revision to confirm it.
        args = SimpleNamespace(approval=approval, ntfy=policy.origin(body["ntfy"], "ntfy"),
                               topic=body["topic"], agent=agents, workspace=repo, tools=tools)
        if args.approval == args.ntfy:
            raise Problem("Both addresses are the same.",
                          "Your approval page needs an address of its own, separate from the ntfy server.", field="approval", kept=UNCHANGED)
        wait = self.next_send - time.monotonic()
        if wait > 0:
            raise Problem("A code was sent just now.", f"Wait {int(wait) + 1} seconds, then send another one.", action="again", kept=UNCHANGED)
        with ipc.owner(self.root):
            self.pending = None
        # The final configure operation takes the lock again and rechecks the empty profile.
        code = f"{secrets.randbelow(1000000):06d}"
        send_code(address, token, code)
        self.next_send = time.monotonic() + CODE_PAUSE
        self.pending = SimpleNamespace(args=args, token=token, code=code, left=CODE_TRIES,
                                       revision=secrets.token_hex(16), expires=time.monotonic() + CODE_SECONDS)

    def check(self, body):
        """One step of the setup by itself, so that the page can show what is done and what isn't.
        `prepare` checks everything again: this decides nothing."""
        part = body["part"]
        self.unpaired()
        if part == "folder":
            check_folder(body, self.root)
        elif part == "agents":
            check_agents(body)
        elif part == "server":
            check_private(topic_address(body))
        else:
            raise Said("Unknown check")
        return {}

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
        if op in CHANGES and desktop.in_setup():     # the installer ends this page, but never in the middle of saving
            raise Problem("Voice Broker is being installed, updated or removed right now.", "Wait until that is done, then open it again.", kept=UNCHANGED)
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
            # A page names the setup it shows. An older one must not take away the code of a newer one.
            if self.pending and body.get("revision", self.pending.revision) == self.pending.revision:
                self.pending = None
            return {}
        if op == "pair":
            p = self.pending
            if not p:
                raise Problem("There is no code waiting any more.", "Codes work for five minutes. Choose Start over for a new code. What you entered stays, except the access token.",
                              kept="Nothing was saved.", action="cancel")
            if body.get("revision") != p.revision:
                raise Problem("This setup was changed or replaced in another open Voice Broker page.", "Choose Start over for a new code. What you entered on this page stays, except the access token.",
                              kept="Nothing was saved.", action="cancel")
            p.left -= 1
            if p.left == 0:
                self.pending = None
            if not secrets.compare_digest(p.code, body["code"]):
                if not p.left:
                    raise Problem("That code doesn't match either, and it was the last try.", "Choose Start over for a new code. What you entered stays, except the access token.",
                                  kept="Nothing was saved.", action="cancel")
                raise Problem("That code doesn't match.",
                              f"Use the newest message on your phone. {p.left} {'try' if p.left == 1 else 'tries'} left.",
                              kept="Nothing was saved.", field="code")
            self.pending = None
            desktop.configure(root, p.args, token=p.token, tools=p.args.tools)
        elif op == "export":
            return workflow.export(workflow.load(root))
        elif op == "previous":
            try:
                return {"text": (root / "previous-workflow.json").read_text(encoding="utf-8")}
            except FileNotFoundError:
                raise Problem("No previous settings yet.", "They are kept from your first import on.", kept=UNCHANGED) from None
        elif op == "preview":
            prefs = workflow.load(root)
            values = workflow.preview(body["text"], prefs)
            return dict(changes={k: values[k] for k in workflow.PORTABLE if values[k] != prefs[k]},
                        revision=revision(prefs))
        elif op in ("save", "apply"):
            return self.save(body)
        elif op == "check":
            return self.check(body)
        elif op == "where":
            return dict(places=places(root), autostart=autostart.state(root), port=policy.LISTEN.rpartition(":")[2])
        elif op == "log":
            try:
                return dict(text=log_end(root, LOG_SHOWN))
            except FileNotFoundError:
                return dict(text="")
        elif op == "reveal":
            reveal(root, body["place"])
            return {}
        elif op == "autostart":
            autostart.switch(body["on"] is True, root)
            return dict(autostart=autostart.state(root))
        elif op == "start":
            seen = body.get("seen", "")
            start(root, seen if isinstance(seen, str) else "")
        elif op == "stop":
            stop(root)
        elif op == "enrol":
            desktop.run(SimpleNamespace(profile=root, command="enrol"))
        elif op in ("tap", "verify", "close"):
            target = {"tap": "desktop.check", "verify": "desktop.verify", "close": "worker.stop"}[op]
            receipt = ipc.call(root, {"op": "request", "request": {
                "kind": "action", "target": target, "idempotency_key": secrets.token_hex(16)}}, timeout=7)
            if receipt.get("state") == "failed":
                raise Problem("Your phone couldn't be reached.",
                              "Check that your ntfy server is running and this computer is online, then send another one.",
                              kept="Nothing was started or changed.", action="refresh", detail="notification not sent")
            if receipt.get("state") not in {"pending", "done", "running", "approved"}:
                raise Problem("Voice Broker couldn't pass this on.",
                              "Look at the recent requests first, so that nothing is asked twice.",
                              kept="No session was started or changed.", action="refresh", detail=str(receipt.get("state") or receipt.get("outcome"))[:40])
        else:
            raise Said("Unknown settings operation.")
        return self.view()

    def wanted(self, body):
        """The settings as they would be saved, after every check that needs no stopped broker."""
        prefs = workflow.load(self.root)
        if body["revision"] != revision(prefs):
            raise Problem("The settings were changed in another open Voice Broker page.",
                          "Load the current ones, then make your change again.",
                          kept="Your change was not saved.", action="reload")
        values = workflow.preview(body["text"], prefs) if body["op"] == "apply" else workflow.validate(body["prefs"])
        self.check_enabled(prefs, values)
        self.check_passkey(prefs, values)
        return prefs, values

    def write(self, body):
        with desktop.changing(self.root):
            prefs, values = self.wanted(body)
            if body["op"] == "apply":
                workflow.save_private(self.root / "previous-workflow.json", workflow.export(prefs))
            workflow.save_private(self.root / "workflow.json", values)

    def save(self, body):
        """The broker reads its settings when it starts. If it runs and the owner agreed, it pauses for the change."""
        root = self.root
        _, values = self.wanted(body)
        if ipc.let_go(root, 0):
            self.write(body)
            return self.view()
        if body.get("restart") is not True or ipc.Off(root).exists():
            raise ipc.Running
        policy.load(root, values)               # would it start again with these? Asked before it is stopped
        trouble = None
        with paused(root):
            try:
                self.write(body)
            except Exception as exc:
                trouble = explained(exc)
        try:
            start(root, resume=True)
        except Exception as exc:
            later = explained(exc)
            if trouble is None:                 # saved, but not running: both have to be said
                later.kept = "Your new settings are saved."
                later.action = "log" if later.action == "log" else "start"
                return dict(**self.view(), trouble=later.page())
            trouble.kept = f"{trouble.kept} Voice Broker is not running now.".strip()
        if trouble:
            raise trouble
        return self.view()

    def check_enabled(self, before, after):
        """An agent that is switched on again has to be there."""
        tools = json.loads((self.root / "desktop.json").read_bytes()).get("tools", {})
        added = {a for a in ("codex", "hermes") if a in tools and after[a] and not before[a]}
        if added:
            policy.check_tools(tools, added)

    def check_passkey(self, before, after):
        """Without a passkey nobody could approve what needs one, so it would only ever be refused."""
        added = [k for k in workflow.LEVELS if after[k] == "passkey" != before[k]]
        if added and not read_rows(self.root / "passkeys.db", "SELECT 1 FROM passkeys LIMIT 1"):
            raise Problem("There is no passkey yet, so nobody could approve this.",
                          "Add one under Phone first, then choose it here.", field=added[0], action="open-phone",
                          kept=UNCHANGED)


EXPIRED = Problem("This page locked itself, because it hadn't loaded or saved anything for 30 minutes.",
                  "Open Voice Broker again from the Start menu, the app menu, or with its icon.",
                  kept="Everything you saved is still there. Voice Broker itself keeps running.")


def explained(exc):
    """Every error in the same shape. An unexpected one shows its kind, never its text: that may hold anything."""
    if isinstance(exc, Problem):
        return exc
    if isinstance(exc, json.JSONDecodeError):
        return Problem("Something Voice Broker needs to read is damaged.",
                       "Start it again. If that doesn't help, look at the settings files in its folder. The guide says where it is and how.", kept="",
                       detail="not valid JSON")
    if isinstance(exc, ipc.Running):
        return Problem("Voice Broker is running, so this can't be changed right now.", "Stop it first, then try again.",
                       action="refresh", kept=UNCHANGED)
    if isinstance(exc, Said):
        return Problem(str(exc), "", kept="")
    return Problem("Something unexpected went wrong.", "Try again. If it happens again, copy the details and report it.",
                   kept="", action="again", detail=type(exc).__name__)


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
                self.server.allow(self.connection, SLOW_SECONDS)
                with panel.lock:
                    if time.monotonic() >= panel.deadline:
                        return self.reply(403, dict(error=str(EXPIRED), problem=EXPIRED.page()))
                    if body["op"] != "status":
                        panel.deadline = time.monotonic() + TTL
                    result = panel.act(body)
                    panel.opened = True
                self.reply(200, result)
            except Exception as exc:
                problem = explained(exc)
                self.reply(400, dict(error=str(problem), problem=problem.page()))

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
