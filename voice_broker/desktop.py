"""Per-user desktop broker and stdio client for Windows and macOS."""
import argparse
from contextlib import contextmanager
from functools import partial
from getpass import getpass
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time

from voice_broker import desktop_ipc as ipc, desktop_policy as policy, sealed, workflow
from voice_broker.audit import Audit
from voice_broker.core import Broker
from voice_broker.notify import NtfyNotifier, send_link
from voice_broker.passkey import Passkeys
from voice_broker.problems import Problem, Said, UNCHANGED
from voice_broker.server import BoundedHTTPServer, decide_handler, listener_address, start_escalator
from voice_broker.store import Store

EMPTY_PROFILE = '{"format":1}\n'
STOP_SECONDS = ipc.CLIENT_TIMEOUT + 2     # an answer on its way waits that long for a locked mailbox
# What `quit` says to the installer, which can only read a number.
WAS_OFF, STOPPED, WORKING, STUCK, STOPPED_BUT_WORKING, STILL_STOPPING = 0, 10, 11, 12, 13, 14
SETUP_MUTEX, SYNCHRONIZE = "VoiceBrokerSetup-71B5396C", 0x100000
LOG = "broker.log"          # what the running broker says; written anew at every start
LOG_BEGINS = "Started "
MAX_FOLDER = 400


def location():
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "VoiceBroker"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/VoiceBroker"
    return Path.home() / ".local/share/voice-broker-desktop"


def check(root):
    if (not root.is_absolute() or root.resolve(strict=True) != root or root.is_symlink()
            or root.is_junction() or not root.is_dir()):
        raise Said("Choose a local profile directory without links")
    if os.name == "nt":
        if sys.version_info < (3, 13) or len(root.drive) != 2:
            raise Said("Use Python 3.13 or newer with a local Windows user profile")
    elif root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise Said("The profile must be private to this user")
    for item in root.iterdir():
        try:
            linked = item.is_symlink() or item.is_junction() or (item.is_file() and item.stat().st_nlink != 1)
        except FileNotFoundError:  # SQLite journals may disappear during a concurrent read.
            continue
        if linked:
            raise Said("Linked profile files are not allowed")


def initialize(root):
    if os.name == "nt" and sys.version_info < (3, 13):
        raise Said("Windows requires Python 3.13 or newer")
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    check(root)
    with (root / "desktop.json").open("x", encoding="utf-8") as file:
        file.write(EMPTY_PROFILE)


def require_standard_user():
    if os.name == "nt":
        import ctypes
        if ctypes.windll.shell32.IsUserAnAdmin():
            raise Said("Use a non-elevated terminal")
    elif os.geteuid() == 0:
        raise Said("Run as a non-root desktop user")


def configure(root, args, *, token=None, tools=None):
    """`tools` are the programs the owner confirmed. Without them they are looked up now."""
    require_standard_user()
    with changing(root):
        if json.loads((root / "desktop.json").read_bytes()) != {"format": 1}:
            raise Said("Already configured. Refusing to replace an active profile.")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", args.topic):
            raise Said("Invalid ntfy topic")
        if tools is None:
            tools = {name: policy.discover(name) for name in sorted(set(args.agent) | {"git"})}
        policy.check_tools(tools)
        repo = args.workspace.absolute()
        if repo == root or repo in root.parents or root in repo.parents:
            raise Said("Choose a separate Git checkout")
        policy.sessions.configure(root, repo, tools)
        policy.sessions.validate_folder(repo.as_posix(), None)
        check_path(repo)
        data = {"format": 1, "tools": tools, "workspace": repo.as_posix(),
                "phone": {"approval": policy.origin(args.approval), "ntfy": policy.origin(args.ntfy),
                          "topic": args.topic}}
        # Preserve only the executable search directories, never a copy of the user's environment.
        data["path"] = [p for p in os.get_exec_path() if Path(p).is_absolute()
                        and Path(p).is_dir() and not Path(p).resolve().is_relative_to(repo)]
        if token is None:
            if not sys.stdin.isatty():
                raise Said("Configure from an interactive terminal")
            token = getpass("Private ntfy publish token (input hidden): ").strip()
        if not token or not token.isascii() or not token.isprintable():
            raise Said("Invalid publisher token")
        try:
            token = sealed.closed(token)
        except OSError as exc:
            raise Problem("Windows couldn't encrypt the access token.",
                          "Set it up once more. If that doesn't help, sign out of Windows and in again first.",
                          kept="Nothing was saved.", action="cancel", detail=type(exc).__name__) from None
        settings = root / "desktop.json"
        pending = root / "profile.new"
        secret = root / "ntfy-token"
        if pending.exists() or secret.exists():
            raise Said("Incomplete setup. Inspect profile.new and ntfy-token before retrying.")
        created = []
        try:
            with pending.open("x", encoding="utf-8") as file:
                created.append(pending)
                json.dump(data, file, indent=2)
            with os.fdopen(os.open(secret, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                           "w", encoding="utf-8") as file:
                created.append(secret)
                file.write(token)
            pending.replace(settings)
        except OSError:
            for path in created:
                path.unlink(missing_ok=True)
            raise


def check_path(repo):
    """A path has to fit into the lines that the phone and the session list show."""
    path = repo.as_posix()
    if not path.isprintable() or "|" in path or len(path) > MAX_FOLDER:
        raise Problem("The path of this folder can't be used.",
                      f"Choose one with at most {MAX_FOLDER} characters and without the character |.", field="workspace", kept=UNCHANGED)


def words(exc):
    """An error for people without the settings page. Never more than its kind if it isn't one of ours."""
    return exc.words() if isinstance(exc, Problem) else str(exc) if isinstance(exc, Said) else type(exc).__name__


@contextmanager
def logged(root):
    """A new log for a new start, whoever asked for it. Only chosen sentences go in, never a traceback or
    what a library says: those could hold addresses, paths or a task."""
    with os.fdopen(os.open(root / LOG, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600),
                   "w", encoding="utf-8", errors="replace", buffering=1) as log:
        print(LOG_BEGINS + time.strftime("%Y-%m-%d %H:%M:%S"), file=log)
        try:
            yield log
        except Exception as exc:
            print(words(exc), file=log)
            raise


@contextmanager
def quiet(log):
    """Without a terminal nobody reads what Python prints about a failed thread. The log says that it happened."""
    before, hook = sys.stderr, threading.excepthook
    if before is not None and before.isatty():
        yield
        return
    with open(os.devnull, "w", encoding="utf-8") as nowhere:
        sys.stderr = nowhere
        threading.excepthook = lambda failed: print(f"A part of Voice Broker failed: {failed.exc_type.__name__}", file=log)
        try:
            yield
        finally:
            sys.stderr, threading.excepthook = before, hook


def phone_services(cfg, root):
    notifier = NtfyNotifier(cfg.ntfy_url, cfg.ntfy_topic, cfg.ntfy_token_file, cfg.approval_url, cfg.passkey_url)
    keys = Passkeys(root / "passkeys.db", cfg.rp_id, cfg.passkey_url) if cfg.rp_id else None
    return notifier, keys


def protect_token(cfg, log):
    """On Windows, before the first message goes out. Without the token no request reaches the phone, so the start
    fails then."""
    if not sealed.ENCRYPTS:
        return
    try:
        done = sealed.renew(cfg.ntfy_token_file)
        sealed.read(cfg.ntfy_token_file)
    except OSError as exc:
        raise Problem("The access token for your phone messages can't be read any more.",
                      "Make a new one on your ntfy server and save it, and nothing else, in the file ntfy-token in the settings "
                      "folder. Then start again.", kept="Your settings are unchanged.", detail=type(exc).__name__) from None
    if not done:
        print("Windows couldn't encrypt the access token this time. It works as before, and the next start tries again.", file=log)


def serve(root):
    with ipc.owner(root), logged(root) as log, quiet(log):
        off = ipc.Off(root)
        if off.stopped():
            raise Problem("Voice Broker was stopped and stays off.", "Start it on its page, or run voice-desktop enable first.", kept=UNCHANGED)
        ipc.whose(root, sys.prefix)
        off.pause.unlink(missing_ok=True)       # left over: whoever paused it has let go of the lock
        cfg = policy.load(root)
        settings = json.loads((root / "desktop.json").read_bytes())
        if cfg.rp_id:
            require_standard_user()
            protect_token(cfg, log)
        if "path" in settings:
            os.environ["PATH"] = os.pathsep.join(settings["path"])
        notifier, keys = phone_services(cfg, root)
        broker = Broker(lambda: cfg, Store(root / "broker.db"), policy.DesktopRunner(),
                        notifier, Audit(root / "audit.jsonl"), off, passkeys=keys,
                        retention_seconds=workflow.load(root)["retention"] * 86400)
        http = None
        if keys is not None:
            try:
                http = BoundedHTTPServer(listener_address(cfg.listen), decide_handler(broker))
            except OSError as exc:
                raise Problem("Something else on this computer uses the place where Voice Broker listens (port 8790), usually a second Voice Broker.",
                              "Close it, then start again.", kept="") from exc
            threading.Thread(target=http.serve_forever, daemon=True).start()
        stop = start_escalator(broker)
        try:
            ready = "Voice Broker ready. Press Ctrl+C to stop."
            print(ready, file=log)
            print(ready, file=sys.stderr, flush=True)
            ipc.serve(root, broker, stop)
        finally:
            stop.set()
            if http:
                http.shutdown()
                http.server_close()


def command(root):
    """How to call this installation from a terminal, for the things that have no button."""
    exe = Path(sys.executable).absolute()
    if exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").is_file():
        exe = exe.with_name("python.exe")       # the one the icon starts can't show anything in a terminal
    call = f'"{exe}" -I -m voice_broker.desktop'
    if os.name == "nt":
        call = "& " + call          # PowerShell takes a quoted path for a text otherwise
    return call if root == location() else f'{call} --profile "{root}"'


def client_config(root):
    exe = str(Path(sys.executable).absolute())
    args = ["-I", "-m", "voice_broker.desktop", "--profile", str(root), "mcp"]
    return (f'[mcp_servers.voice-broker]\ncommand = {json.dumps(exe, ensure_ascii=False)}\n'
            f'args = {json.dumps(args, ensure_ascii=False)}\n\n'
            f'mcp_servers:\n  voice-broker:\n    command: {json.dumps(exe, ensure_ascii=False)}\n'
            f'    args: {json.dumps(args, ensure_ascii=False)}\n    trust: untrusted')


def tell(text):
    """A window for people who started this with a click and have no terminal to read."""
    print(text, file=sys.stderr)
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "Voice Broker", 0x40)
        return
    if sys.platform == "darwin":
        ways = [["osascript", "-e", "on run argv", "-e",
                 'display dialog (item 1 of argv) with title "Voice Broker" buttons {"OK"} default button 1',
                 "-e", "end run", text]]
    else:
        ways = [["zenity", "--info", "--no-markup", "--title=Voice Broker", "--text=" + text],
                ["kdialog", "--title", "Voice Broker", "--msgbox", text],
                ["notify-send", "--", "Voice Broker", text]]
    for command in ways:
        try:
            if not subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL).returncode:
                return
        except OSError:
            continue


def open_app(root):
    """What the icon does: make the profile if there is none, then open the settings page."""
    from voice_broker.dashboard import open_panel
    try:
        require_standard_user()
        if not root.exists():
            initialize(root)
        check(root)
        settings = root / "desktop.json"
        if not settings.is_file() or not settings.stat().st_size:
            # The very first start was cut off. Go on only if there is nothing yet that could be lost.
            if any(root.iterdir()):
                raise Said("Its settings file desktop.json is missing or empty. Move the folder below to another "
                                 "place, then start again. You then set up your phone anew.")
            with settings.open("x", encoding="utf-8") as file:   # never over settings that came back meanwhile
                file.write(EMPTY_PROFILE)
        open_panel(root, failed=tell)
    except (OSError, ValueError, RuntimeError) as exc:
        why = words(exc) if isinstance(exc, Said) else f"The profile folder can't be used ({type(exc).__name__})."
        tell(f"Voice Broker could not open.\n\n{why}\n\nIts settings are in {root}")
        return 1


def leave(root):
    """Stop the broker so that its files can be replaced or removed, but never under an agent's hands.
    Unlike after `stop`, it can be started again without `enable`."""
    if not root.is_dir():
        return WAS_OFF
    check(root)
    managed, found = root / "managed", WAS_OFF
    if policy.sessions.working(managed):
        return WORKING
    if not ipc.let_go(root, 0):
        broker = ipc.whose(root)
        if broker and broker != sys.prefix:
            return WAS_OFF                  # it belongs to another installation, and none of our files are in use
        pause = ipc.Off(root).pause         # the owner's own Stop stays what it is
        if broker:
            pause.touch()
        if not ipc.let_go(root, STOP_SECONDS):
            # The pause stays: the broker ends when it can, and the next start clears it. The installer has to
            # know that it ran, because nobody else would start it again.
            return STILL_STOPPING if broker and not ipc.Off(root).stopped() else STUCK
        found = STOPPED if broker and not ipc.Off(root).stopped() else WAS_OFF
        try:
            pause.unlink(missing_ok=True)
        except OSError:
            pass                            # the next start clears it
        if policy.sessions.working(managed):         # one that began in the last moment, and outlives the broker
            return STOPPED_BUT_WORKING
    try:
        for link in root.iterdir():                  # the way into a settings page that ends as well
            if re.fullmatch(r"open-[0-9a-f]{12}\.html", link.name):
                link.unlink(missing_ok=True)
    except OSError:
        pass                                         # it leads nowhere then, and what was found out counts
    return found


@contextmanager
def changing(root):
    """The lock for whoever writes settings. The installer may end a settings page, but only when no one holds this,
    and from the moment it is there nothing new begins."""
    with ipc.owner(root):
        if in_setup():
            raise Problem("Voice Broker is being installed, updated or removed right now.", "Wait until that is done, then open it again.", kept=UNCHANGED)
        yield


def in_setup():
    """Whether Windows' installer or remover is at work. It must not find a program that has just begun."""
    if os.name != "nt":
        return False
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenMutexW(SYNCHRONIZE, False, SETUP_MUTEX)
    if handle:
        kernel.CloseHandle(handle)
    return bool(handle)


def run(args):
    root, cmd = args.profile, args.command
    if cmd == "quit":
        return leave(root)
    if cmd == "open":
        return open_app(root)
    if cmd == "icon":
        from voice_broker import icon
        args.file.write_bytes(icon.ico() if args.file.suffix == ".ico" else icon.png(256))
        return None
    if cmd == "init":
        initialize(root)
        print(f"Private local profile created at {root}")
        return
    check(root)
    if cmd == "settings":
        from voice_broker.dashboard import open_panel
        return open_panel(root, args.no_browser)
    if cmd == "configure":
        configure(root, args)
        print("Phone and worker configured. Start the broker and enrol the phone.")
    elif cmd == "serve":
        if getattr(args, "after_setup", False):
            ipc.let_go(root, STOP_SECONDS)      # the one that was asked to stop may still be finishing something
        serve(root)
    elif cmd == "mcp":
        from voice_broker import mcp_adapter
        mcp_adapter.call = partial(ipc.call, root)
        guidance = mcp_adapter.RULES + "\n" + workflow.instructions(workflow.load(root))
        server = mcp_adapter.MCPServer("ops", instructions=guidance)
        for func in (mcp_adapter.ops_list, mcp_adapter.ops_check):
            server.tool(annotations=mcp_adapter.READ_ONLY)(func)
        server.tool()(mcp_adapter.ops_run)
        server.run()
    elif cmd == "clients":
        print(client_config(root))
    elif cmd == "stop":
        ipc.Off(root).ask()
        print("Stop requested. Running agent turns may continue.")
    elif cmd == "enable":
        with ipc.owner(root):
            ipc.Off(root).clear()
        print("Ready for the next start.")
    elif cmd == "doctor":
        cfg = policy.load(root)
        print("Profile:", root)
        print("Phone:", "configured" if cfg.rp_id else "off (status only)")
        print("Actions:", len(cfg.actions))
        result = ipc.call(root, {"op": "catalogue"}, timeout=2)
        if not result.get("actions"):
            raise Said("Broker offline or busy. Check STOP and voice-desktop serve.")
        if {a["name"] for a in result["actions"]} != set(cfg.actions):
            raise Said("Restart the broker to pick up the current profile")
        print("Live catalogue OK")
    elif cmd in ("devices", "remove"):
        from voice_broker import enrol
        cfg = policy.load(root)
        if not cfg.rp_id:
            raise Said("Configure the phone first")
        notifier, keys = phone_services(cfg, root)
        if cmd == "devices":
            return enrol.show(keys)
        require_standard_user()
        return enrol.remove(keys, Audit(root / "audit.jsonl"), notifier, args.id)
    elif cmd == "enrol":
        require_standard_user()
        cfg = policy.load(root)
        if not cfg.rp_id or not ipc.call(root, {"op": "catalogue"}, timeout=2).get("actions"):
            raise Said("Configure the phone and start the broker first")
        notifier, keys = phone_services(cfg, root)
        token = keys.new_enrolment()
        send_link(notifier, "Add your passkey", "Open once on your phone within 15 minutes.",
                  "Add passkey", f"{cfg.passkey_url}/enroll#{token}")
        Audit(root / "audit.jsonl").write("enrolment_link_sent")
        print("Check the private phone notification.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, default=location())
    parser.add_argument("--after-setup", action="store_true", help=argparse.SUPPRESS)      # the installer's own calls
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("open", "init", "serve", "mcp", "clients", "doctor", "stop", "enable", "quit", "enrol", "devices"):
        sub.add_parser(name)
    sub.add_parser("settings").add_argument("--no-browser", action="store_true")
    sub.add_parser("remove").add_argument("id")
    sub.add_parser("icon").add_argument("file", type=Path)
    setup = sub.add_parser("configure")
    setup.add_argument("--workspace", type=Path, required=True)
    setup.add_argument("--agent", action="append", choices=("codex", "hermes"), required=True)
    for name in ("approval", "ntfy", "topic"):
        setup.add_argument("--" + name, required=True)
    args = parser.parse_args(argv)
    if args.command != "quit" and not args.after_setup and in_setup():
        text = "Voice Broker is being installed, updated or removed right now. Try again when that is done."
        if args.command == "open":
            tell(text)
        else:
            print(text, file=sys.stderr)
        return 1
    try:
        return run(args)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        # Never put request bodies, tokens, or terminal configuration in diagnostics.
        print(words(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
