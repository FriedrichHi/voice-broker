"""Fixed desktop catalogue. The owner picks a repository and agents, never command templates."""

from contextlib import closing
from dataclasses import replace
import hashlib
import json
import os
import platform
from pathlib import Path
import re
import shutil
import time
from urllib.parse import urlsplit

from voice_broker import config, workflow
from voice_broker.problems import Problem, Said, UNCHANGED
from voice_broker.runner import Result
from voice_broker.workers import managed_sessions as sessions


LISTEN = "http://127.0.0.1:8790"  # the only address the phone proxy forwards to


NAMES = {"git": "Git", "codex": "Codex", "hermes": "Hermes"}
TIERS = {"nothing": "A", "tap": "B", "passkey": "C"}
COVERED = ("start", "message", "end")       # what a window can cover, as far as it takes a tap


def origin(value, field=""):
    if not isinstance(value, str) or not value.strip():
        raise Problem("This address is missing.", "Enter it in full, for example https://phone.example.org.", field=field, kept=UNCHANGED)
    if not value.startswith("https://"):
        raise Problem("This address isn't protected.", "It has to start with https://, for example https://phone.example.org.",
                      field=field, kept=UNCHANGED)
    try:
        return config.phone_origin(value)
    except config.ConfigError as exc:
        if "loopback" in str(exc):
            raise Problem("This address leads your phone back to itself.",
                          "Enter the address under which your phone reaches this computer.", field=field, kept=UNCHANGED) from None
        raise Problem("This address can't be used.",
                      "Enter only https:// and the name, for example https://phone.example.org, with nothing after it.",
                      field=field, kept=UNCHANGED) from None


def npm_codex(wrapper, machine):
    """Locate a Windows npm binary without reading or executing the .cmd file."""
    shim = Path(wrapper)
    if not shim.is_absolute() or shim.name.lower() != "codex.cmd" or not shim.is_file():
        return None
    target = {"amd64": ("x64", "x86_64"), "x86_64": ("x64", "x86_64"),
              "arm64": ("arm64", "aarch64")}.get(machine.lower())
    if not target:
        return None
    package = shim.parent / "node_modules/@openai/codex"
    if not (package / "bin/codex.js").is_file():
        return None
    name = "codex-win32-" + target[0]
    for base in (package / "node_modules/@openai" / name, package.parent / name, package):
        path = base / "vendor" / (target[1] + "-pc-windows-msvc") / "bin/codex.exe"
        if path.is_file() and path.resolve(strict=True) == path and os.access(path, os.X_OK):
            return str(path)
    return None


def discover(name):
    exe = shutil.which(name + ".exe" if os.name == "nt" else name)
    if os.name == "nt" and name == "codex" and not exe:
        wrapper = shutil.which("codex.cmd")
        if wrapper:
            exe = npm_codex(wrapper, platform.machine())
    if not exe or not Path(exe).is_absolute():
        raise Problem(f"{NAMES.get(name, name)} isn't installed, or Voice Broker can't find it.",
                      "Install it, then close this page and open Voice Broker again.", field="agents", action="get-" + name,
                      detail=f"no {name} on PATH", kept=UNCHANGED)
    return str(Path(exe).absolute())


def check_tools(tools, agents=None):
    """Check the programs that will be used: Git and the given agents (all configured ones by default)."""
    if not tools.keys() <= {"git", "codex", "hermes"} or "git" not in tools or len(tools) < 2:
        raise Problem("There is nothing to work with yet.", "Choose Codex or Hermes. Git has to be installed as well.", field="agents", kept=UNCHANGED)
    if agents is not None:
        tools = {name: tools[name] for name in {"git", *agents}}
    for name, location in tools.items():
        path = Path(location)
        if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
            raise Problem(f"{NAMES[name]} is no longer where it was when you set it up.",
                          f"Install {NAMES[name]} there again" + ("." if name == "git" else ", or switch it off under Agents."), field="agents",
                          detail=f"{name} missing or not executable", kept=UNCHANGED)
        if os.name == "nt" and (path.suffix.lower() != ".exe" or len(path.drive) != 2):
            raise Problem(f"The {NAMES[name]} that was found can't be used.",
                          "Voice Broker needs the .exe version of it on this computer's own drive.", field="agents",
                          detail=f"{name} is not a local .exe", kept=UNCHANGED)


def folder_words(workspace):
    """The project folder by its last name, if that can't be read as anything else, for the sentences on the phone."""
    name = Path(workspace).name
    return f"the folder “{name}”" if re.fullmatch(r"\w[\w .-]{0,39}", name) else "your project folder"


def words(agent, workspace, clear=False, prefs=workflow.DEFAULTS):
    """What the phone says for each command: the title, the sentence, what runs once it is approved, and the
    description. The exact request always comes with them."""
    who, where = NAMES[agent], folder_words(workspace)
    look = "Your assistant can tell you how it is going."
    stop = (f"Your assistant can tell you whether it did, and how it is going. To stop {who}, ask it to interrupt "
            "this session." + (" That needs your yes, too." if prefs["levelInterrupt"] != "nothing" else ""))
    return {
        "list": dict(label=f"List the {who} sessions", says=f"Tell your assistant which {who} sessions there are.",
                     description=f"List the {who} sessions. They work in {workspace}."),
        "start": dict(label=f"Start {{name}} ({who})", says=f"Start a {who} session called {{name}} in {where}.",
                      after=f"The task is waiting for {who}, which should start on it in a moment. {stop}",
                      description=f"Start a {who} session. It works in {workspace}."),
        "message": dict(label=f"Message {{target}} ({who})", says=f"Send a message to {{target}}, a {who} session in {where}.",
                        after=f"The message is waiting for {who}, which should start on it in a moment. {stop}",
                        description=f"Send a message to a {who} session. It works in {workspace}."),
        "end": dict(label=f"End {{target}} ({who})", says=f"End {{target}}, a {who} session. If it is still working, it is told to stop."
                         + (" Its transcript is deleted." if clear else ""),
                    after=f"The session is told to end. What it changed in the folder stays. {look}",
                    description=f"End a {who} session{' and delete its transcript' if clear else ''}. It works in {workspace}."),
        "interrupt": dict(label=f"Interrupt {{target}} ({who})",
                          says=f"Interrupt {{target}}, a {who} session. It is told to stop what it is doing right now.",
                          after=f"The session is told to stop. It stays, so you can send it another message later. {look}",
                          description=f"Interrupt a {who} session. It works in {workspace}."),
        "answer": dict(label=f"Read an answer of {{target}}, part {{part}} ({who})",
                       says=f"Let your assistant read the last answer of {{target}}, a {who} session, part {{part}}.",
                       description=f"Read the last answer of a {who} session. It works in {workspace}."),
        "transcript": dict(label=f"Read the conversation of {{target}}, part {{part}} ({who})",
                           says=f"Let your assistant read the questions and answers of {{target}}, a {who} session, part {{part}}.",
                           description=f"Read all of a {who} session. It works in {workspace}."),
    }


def actions(agents, workspace, clear=False, prefs=workflow.DEFAULTS):
    """`clear`: ending a session deletes its transcript. `prefs` says what each action needs."""
    needs = {cmd: TIERS[prefs[key]] for cmd, key in (
        ("start", "levelStart"), ("message", "levelMessage"), ("interrupt", "levelInterrupt"), ("end", "levelEnd"),
        ("list", "levelList"), ("answer", "levelRead"), ("transcript", "levelRead"))}
    table = {"desktop.status": dict(tier="A", argv=["health"], description="Check the local broker")}
    if not agents:
        return table
    covered = []
    for agent in sorted(agents):
        if agent not in ("codex", "hermes"):
            raise Said("Unknown desktop agent")

        said = words(agent, workspace, clear, prefs)

        def add(name, cmd, args=(), params=None, resolve=None):
            key = "worker." + name.format(agent)
            action = dict(tier=needs[cmd], argv=[agent + "-" + cmd, *args], params=params or {},
                          **said[cmd])
            if resolve:
                action["resolve"] = [agent + "-resolve", "{session}", resolve]
            if cmd in COVERED and needs[cmd] == "B":
                covered.append(key)
            table[key] = action

        add("{}_sessions", "list")
        add("start_{}_session", "start", [workspace, "{name}", "{text}"],
            {"name": "session", "text": "text"})
        add("message_{}_session", "message", ["{resolved}", "{text}"],
            {"session": "session", "text": "text"}, "message")
        add("end_{}_session", "end", ["{resolved}"], {"session": "session"}, "end")
        add("interrupt_{}_session", "interrupt", ["{resolved}"], {"session": "session"}, "interrupt")
        # A read that waits for an approval belongs to the session that was found, not to a later one of that name.
        asked = needs["answer"] != "A"
        if not asked:
            for part in ("answer", "transcript"):
                said[part] = {"description": said[part]["description"]}
        for part in ("answer", "transcript"):
            add("read_{}_" + part, part, ["{resolved}" if asked else "{session}", "{part}"],
                {"session": "session", "part": "number"}, "read" if asked else None)
    if covered:         # with nothing that takes a tap, there is nothing a window could allow
        table["worker.window"] = dict(tier=TIERS[prefs["levelWindow"]], params={"minutes": "minutes", "sessions": "sessions"},
                                      max_minutes=120, window=covered,
                                      description="Allow what the list names, for a while, without a tap each time")
    table["worker.stop"] = dict(tier="A", internal="stop_windows", description="Close session windows")
    table["desktop.verify"] = dict(tier="C", argv=["verify"], description="Test the phone passkey")
    return table


def load(root, prefs=None):
    """With `prefs`: whether it would start with these settings."""
    raw = (root / "desktop.json").read_bytes()
    settings = json.loads(raw)
    prefs = prefs or workflow.load(root)
    if settings.get("format") != 1:
        raise Said("Unrecognized desktop profile")
    token = root / "ntfy-token"
    phone = settings.get("phone")
    agents, workspace = set(), ""
    if phone:
        url, ntfy = origin(phone["approval"]), origin(phone["ntfy"])
        topic = phone["topic"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic) or not token.is_file():
            raise Said("Invalid phone settings")
        agents = {a for a in settings["tools"] if a != "git" and prefs[a]}
        # An agent that is switched off may be missing without keeping the other one from starting.
        check_tools(settings["tools"], agents)
        repo = Path(settings["workspace"])
        if repo == root or repo in root.parents or root in repo.parents:
            raise Said("Keep the repository separate from the desktop profile")
        sessions.configure(root, repo, {n: p for n, p in settings["tools"].items() if n in agents | {"git"}}, prefs)
        try:
            workspace = sessions.validate_folder(repo.as_posix(), None).as_posix()
        except (OSError, ValueError):
            raise Problem("Your project folder is no longer there, or doesn't use Git any more.",
                          "Bring it back to the same place, then start again. For another folder, set up a new profile.",
                          kept="Your settings are unchanged.", action="again", detail="project folder check failed") from None
        if not workspace.isprintable() or "|" in workspace or len(workspace) > 400:
            raise Said("The repository path cannot be represented safely")
    else:
        url = ntfy = "https://offline.invalid"
        topic = "disabled"
    table = actions(agents, workspace, prefs["history"] == "clear-on-end", prefs)
    if phone:
        table["desktop.check"] = dict(
            tier="B", argv=["check"], description="Test a phone tap", label="Test request",
            says="This is a test. Approving it does nothing.",
            after="Your phone reaches this computer. Nothing else happened.")
        table["desktop.verify"] = dict(
            tier="C", argv=["verify"], description="Test the phone passkey", label="Test your passkey",
            says="This is a test of your passkey. Approving it does nothing else.",
            after="Your passkey works. Nothing else happened.")
    if "worker.window" in table:
        if prefs["ceiling"]:
            table["worker.window"]["max_minutes"] = prefs["ceiling"]
        else:
            del table["worker.window"]
    data = {
        "broker": dict(ssh_key="unused", known_hosts="unused", approval_url=url, listen=LISTEN,
                       approval_seconds=prefs["expiry"] * 60, max_per_hour=prefs["limit"], max_pending=prefs["waiting"], max_per_window=prefs["windowSteps"],
                       passkey_url=url if phone else "", rp_id=urlsplit(url).hostname if phone else ""),
        "ntfy": dict(url=ntfy, topic=topic, token_file=str(token),
                     in_window_priority=prefs["priority"], request_priority=prefs["askLoud"]),
        "nudge": dict(enabled=prefs["nudge"], every_minutes=prefs["cadence"],
                      max_count=prefs["reminders"], combine_waiting=prefs["combine"], priority=prefs["remindLoud"]),
        "escalation": dict(quiet_hours=prefs["quiet"], after_minutes=[]),
        "actions": table,
    }
    version = hashlib.sha256(raw + json.dumps(prefs, sort_keys=True).encode()).hexdigest()[:16]
    return replace(config.parse(data, version), named_windows_only=prefs["namesOnly"])


class DesktopRunner:
    """Only direct calls into the bounded worker dispatcher. No shell or general subprocess."""
    def run(self, argv, timeout, cap, stdin=None):
        start = time.monotonic()
        if argv == ["check"]:
            return Result(0, "Phone tap verified", 0, False)
        if argv in (["health"], ["verify"]):
            return Result(0, "Desktop broker ready" if argv == ["health"] else "Passkey verified", 0, False)
        try:
            if stdin is not None or argv[0].partition("-")[0] not in sessions.TOOLS:
                raise ValueError
            with closing(sessions.database()) as db:
                answer = sessions.dispatch(db, argv, lambda value: sessions.validate_folder(value, None))
            return Result(0, answer[:cap], time.monotonic() - start, len(answer) > cap)
        except (ValueError, KeyError, OSError):
            return Result(2, "Check the selected repository, agent and session state.", 0, False)
