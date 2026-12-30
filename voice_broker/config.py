"""Broker settings from a root-owned TOML file. Its content and when it was written are the policy version: an
approval given under one version is never executed under another."""

from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TIERS = ("A", "B", "C")
# What an action does, as far as its owner marks it, and the level of one that names no `tier` of its own.
KINDS = {"outside": "sends something out", "delete": "deletes something", "pay": "spends money"}
OTHER = "other"
DEFAULT_LEVELS = {OTHER: "C", **{kind: "C" for kind in KINDS}}
LOOSE = {"A": "runs without asking you, whoever steers your assistant", "B": "needs only a tap, which works for everybody who can read your ntfy topic"}
SHELLS = ("posix", "powershell")
# Kinds of value an action parameter may take; core.py checks each value against its kind.
PARAM_KINDS = ("pid", "session", "text", "folder", "path", "number", "minutes", "sessions", "repo", "pr", "digest")
# Actions the broker answers itself, without running a command.
INTERNAL = ("stop_windows",)
# A window action runs nothing itself. Approving it lets the listed tier B actions run without a
# further tap for the minutes asked for, for the sessions asked for.
WINDOW_PARAMS = {"minutes": "minutes", "sessions": "sessions"}
DEFAULT_WINDOW_MINUTES = 120
LONGEST_WINDOW_MINUTES = 480
# An action with a `resolve` command gets one more value, made by the broker and never taken from
# the caller: what that command printed about the target before the owner was asked.
RESOLVED = "resolved"
PARAM_NAME = re.compile(r"[a-z][a-z_]{0,19}")
PLACEHOLDER = re.compile(r"\{([a-z][a-z_]{0,19})\}")
SEARCH_PATH = re.compile(r"/[A-Za-z0-9/._-]*(?::/[A-Za-z0-9/._-]*)*")
DEFAULT_APPROVAL_SECONDS = 120
DEFAULT_MAX_PENDING = 3
DEFAULT_MAX_PER_HOUR = 30
DEFAULT_MAX_INSTANT_PER_HOUR = 600  # reading a long transcript or file takes many instant calls
DEFAULT_MAX_PER_WINDOW = 60  # actions one window lets through before the phone is asked again
DEFAULT_OUTPUT_CAP = 8000
DEFAULT_TIMEOUT_SECONDS = 60
# name: (default, least, most). A limit far outside these is a slip of the keyboard, not a limit.
LIMITS = {
    "approval_seconds": (DEFAULT_APPROVAL_SECONDS, 10, 900),
    "max_pending": (DEFAULT_MAX_PENDING, 1, 20),
    "max_per_hour": (DEFAULT_MAX_PER_HOUR, 1, 1000),
    "max_instant_per_hour": (DEFAULT_MAX_INSTANT_PER_HOUR, 1, 10000),
    "max_per_window": (DEFAULT_MAX_PER_WINDOW, 1, 1000),
    "output_cap": (DEFAULT_OUTPUT_CAP, 100, 1_000_000),
    "timeout_seconds": (DEFAULT_TIMEOUT_SECONDS, 1, 3600),
}
BROKER_KEYS = {"ssh_key", "known_hosts", "approval_url", "listen", "passkey_url", "rp_id", *LIMITS}
ACTION_KEYS = {"kind", "tier", "argv", "host", "description", "params", "resolve", "own_tap", "stdin",
               "says", "label", "after", "notes"}
# Escalation: approvals left waiting unseen block work, so after these many
# minutes of waiting one summary alert goes out again, loud enough to come through silent and do
# not disturb. Empty turns it off.
DEFAULT_ESCALATE_AFTER_MINUTES = (3, 7)
MOST_ESCALATIONS = 3
LONGEST_ESCALATION_MINUTES = 60
# Repeat nudges while an approval waits: a fresh ntfy notification every
# minute, at most five times, at Max, several waiting requests in one nudge.
DEFAULT_NUDGE_EVERY_MINUTES = 1
DEFAULT_NUDGE_MAX_COUNT = 5
DEFAULT_NUDGE_PRIORITY = 5
LONGEST_NUDGE_MINUTES = 30
MOST_NUDGES = 20
# Notices of what ran inside a session window: low, so they show in the list without sound or
# buzz (only what needs a decision should).
DEFAULT_IN_WINDOW_PRIORITY = 2
DEFAULT_REQUEST_PRIORITY = 4
NTFY_PRIORITIES = range(1, 6)
QUIET_HOURS = re.compile(r"((?:[01][0-9]|2[0-3]):[0-5][0-9])-((?:[01][0-9]|2[0-3]):[0-5][0-9])")


class ConfigError(ValueError):
    """The settings file is missing something or has a value the broker refuses."""


@dataclass(frozen=True)
class Host:
    name: str
    address: str
    user: str
    port: int = 22
    shell: str = "posix"
    path: str = ""  # PATH for commands on this host (posix only); empty keeps the SSH default


@dataclass(frozen=True)
class Action:
    """A named command with a fixed argument list, run locally (host None) or on a host. An argv
    element that is exactly `{name}` is replaced by the checked value of parameter `name`."""

    name: str
    tier: str
    argv: tuple[str, ...]
    host: str | None = None
    description: str = ""
    params: tuple[tuple[str, str], ...] = ()  # (name, kind), in declaration order
    # A read-only command, run on the same host before the request is recorded, that prints one
    # line identifying the target (which session, which process). The line is shown on the phone,
    # covered by the approval and handed to argv as `{resolved}`, so the command that runs after
    # the tap can refuse if the target is no longer the one the owner saw.
    resolve: tuple[str, ...] = ()
    # Set on a window action: the names of the tier B actions its approval covers, and the longest
    # window that may be asked for.
    window: tuple[str, ...] = ()
    max_minutes: int = 0
    # Set on an action the broker answers itself (one of INTERNAL).
    internal: str = ""
    # Set on an action that must have its own tap every time: no window may cover it.
    own_tap: bool = False
    # The name of a text parameter that the command reads from its standard input instead of argv:
    # any local user can read the command line of a running program.
    stdin: str = ""
    # What the owner reads first on the phone: `says`, one plain sentence of what
    # will happen and to what, and `label`, a few words for the notification's title that tell two
    # waiting requests apart. Both may use `{param}`, `{resolved}` and `{target}` (see plain.py);
    # without them the first sentence of the description stands in. `notes` names side effects a
    # person would not guess, by text parameter and the slash command it starts with:
    # (param, "/model", "It also changes the default model for new sessions.").
    says: str = ""
    label: str = ""
    # What the page says after an approval that went well: what runs now, and how to stop it.
    after: str = ""
    kind: str = ""      # one of KINDS, or empty
    inherited: bool = False     # it names no tier, so it has the one under [levels]
    notes: tuple[tuple[str, str, str], ...] = ()


@dataclass(frozen=True)
class FreeCommand:
    """A free-form command allowed on one host, at one tier."""

    kind: str
    host: str
    tier: str


@dataclass(frozen=True)
class Escalation:
    """When waiting approvals are announced again, and where. `quiet` is a time of day range on
    the server's clock, as minutes since midnight (start, end), during which nothing goes out;
    the range may cross midnight."""

    after_minutes: tuple[int, ...] = DEFAULT_ESCALATE_AFTER_MINUTES
    quiet: tuple[int, int] | None = None


@dataclass(frozen=True)
class Nudge:
    """Repeat nudges on ntfy while approvals wait: one every `every_minutes`, at most `max_count`
    per request, at ntfy `priority`; with `combine_waiting`, one nudge lists every request waiting
    instead of one nudge per request."""

    enabled: bool = True
    every_minutes: int = DEFAULT_NUDGE_EVERY_MINUTES
    max_count: int = DEFAULT_NUDGE_MAX_COUNT
    priority: int = DEFAULT_NUDGE_PRIORITY
    combine_waiting: bool = True


@dataclass(frozen=True)
class Config:
    policy_version: str
    ssh_key: Path
    known_hosts: Path
    approval_url: str
    ntfy_url: str
    ntfy_topic: str
    ntfy_token_file: Path
    hosts: dict[str, Host] = field(default_factory=dict)
    actions: dict[str, Action] = field(default_factory=dict)
    free: dict[str, FreeCommand] = field(default_factory=dict)
    passkey_url: str = ""
    rp_id: str = ""
    # Where this machine listens for the phone, when that is not approval_url itself (behind a proxy).
    listen: str = ""
    approval_seconds: int = DEFAULT_APPROVAL_SECONDS
    max_pending: int = DEFAULT_MAX_PENDING
    max_per_hour: int = DEFAULT_MAX_PER_HOUR
    max_instant_per_hour: int = DEFAULT_MAX_INSTANT_PER_HOUR
    max_per_window: int = DEFAULT_MAX_PER_WINDOW
    output_cap: int = DEFAULT_OUTPUT_CAP
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    escalation: Escalation = Escalation()
    nudge: Nudge = Nudge()
    in_window_priority: int = DEFAULT_IN_WINDOW_PRIORITY
    request_priority: int = DEFAULT_REQUEST_PRIORITY
    named_windows_only: bool = False


def load(path: Path) -> Config:
    with path.open("rb") as file:
        raw, written = file.read(), os.fstat(file.fileno())
    # When it was written counts as well: a file put back to what it was revives no request and no window.
    version = hashlib.sha256(raw + f"|{written.st_ino}|{written.st_ctime_ns}".encode()).hexdigest()[:16]
    return parse(tomllib.loads(raw.decode()), version)


HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
ORIGIN = re.compile(rf"(https?)://({HOST_LABEL}(?:\.{HOST_LABEL})*|\[[0-9a-f:.]+\])(?::([0-9]{{1,5}}))?/?")
DEFAULT_PORTS = {"http": 80, "https": 443}


def phone_origin(address: str) -> str:
    """An address the phone opens, in the one form that browsers use: scheme, name and, if it isn't the
    usual one, port. Refused is what is not a whole address, and one that means the phone itself."""
    match = ORIGIN.fullmatch(address.strip().lower())
    port = int(match.group(3)) if match and match.group(3) else None
    if match is None or (port is not None and not 1 <= port <= 65535):
        raise ConfigError("it must be an address like https://phone.example.org, without a path")
    scheme, name = match.group(1), match.group(2)
    if name == "localhost" or name.endswith(".localhost"):
        raise ConfigError("it must be the address the phone opens, not this machine's own loopback address")
    # A name whose last part is a number is an IP address to a browser, also in short forms like 127.1.
    if name.startswith("[") or re.fullmatch(r"[0-9]+|0x[0-9a-f]*", name.rsplit(".", 1)[-1]):
        try:
            number = ipaddress.IPv6Address(name[1:-1]) if name.startswith("[") else ipaddress.IPv4Address(name)
        except ValueError:
            raise ConfigError("it must be an address like https://phone.example.org") from None
        mapped = getattr(number, "ipv4_mapped", None) or number
        if mapped.is_loopback or mapped.is_unspecified:
            raise ConfigError("it must be the address the phone opens, not this machine's own loopback address")
        name = f"[{number}]" if number.version == 6 else str(number)
    return f"{scheme}://{name}" + (f":{port}" if port and port != DEFAULT_PORTS[scheme] else "")


def _phone_addresses(broker: dict[str, Any]) -> tuple[str, str, str]:
    """approval_url is what the phone opens; listen is where this machine waits behind a proxy. The
    buttons in a notification carry approval_url, so a loopback one would point at the phone itself."""
    listen, found = str(broker.get("listen", "")).rstrip("/"), {}
    for name in ("approval_url", "passkey_url"):
        address = _str(broker, name) if name == "approval_url" else broker.get(name, "")
        try:
            found[name] = phone_origin(str(address)) if address else ""
        except ConfigError as exc:
            raise ConfigError(f"broker.{name}: {exc}. This machine's own address goes into broker.listen") from None
    if found["approval_url"].startswith("https:") and not listen:
        raise ConfigError("broker.approval_url is HTTPS, so a proxy serves it: set broker.listen to the plain "
                          "http://host:port this machine listens on")
    if found["passkey_url"].startswith("http:"):
        raise ConfigError("broker.passkey_url must be HTTPS, or no phone offers a passkey there")
    return found["approval_url"], listen, found["passkey_url"]


def parse(data: dict[str, Any], policy_version: str) -> Config:
    _known("the policy", data, {"broker", "ntfy", "hosts", "levels", "actions", "free", "nudge", "escalation"})
    broker = _table(data, "broker")
    _known("[broker]", broker, BROKER_KEYS)
    approval_url, listen, passkey_url = _phone_addresses(broker)
    ntfy = _table(data, "ntfy")
    _known("[ntfy]", ntfy, {"url", "topic", "token_file", "in_window_priority", "request_priority"})
    hosts = {name: _host(name, t) for name, t in data.get("hosts", {}).items()}
    levels = _levels(data.get("levels", {}))
    actions = {name: _action(name, t, hosts, levels) for name, t in data.get("actions", {}).items()}
    for action in actions.values():
        for covered in action.window:
            other = actions.get(covered)
            # only one-tap actions can be covered: nothing that needs a passkey and no window
            if other is None or other.tier != "B" or other.window or other.own_tap:
                raise ConfigError(f"actions.{action.name}.window may only name tier B actions; {covered!r} is not one")
    free = {kind: _free(kind, t, hosts) for kind, t in data.get("free", {}).items()}
    return Config(
        policy_version=policy_version,
        ssh_key=Path(_str(broker, "ssh_key")),
        known_hosts=Path(_str(broker, "known_hosts")),
        approval_url=approval_url,
        ntfy_url=_str(ntfy, "url").rstrip("/"),
        ntfy_topic=_str(ntfy, "topic"),
        ntfy_token_file=Path(_str(ntfy, "token_file")),
        hosts=hosts,
        actions=actions,
        free=free,
        passkey_url=passkey_url,
        listen=listen,
        rp_id=str(broker.get("rp_id", "")),
        **{name: _whole(broker.get(name, default), low, high, f"broker.{name}")
           for name, (default, low, high) in LIMITS.items()},
        escalation=_escalation(data.get("escalation", {})),
        nudge=_nudge(data.get("nudge", {})),
        in_window_priority=_priority(ntfy.get("in_window_priority", DEFAULT_IN_WINDOW_PRIORITY),
                                     "ntfy.in_window_priority"),
        request_priority=_priority(ntfy.get("request_priority", DEFAULT_REQUEST_PRIORITY), "ntfy.request_priority"),
    )


def _levels(t: Any) -> dict[str, str]:
    _known("[levels]", t, set(DEFAULT_LEVELS))
    if any(tier not in TIERS for tier in t.values()):
        raise ConfigError(f"[levels] takes only {TIERS}")
    return {**DEFAULT_LEVELS, **t}


def looser(cfg: Config) -> list[str]:
    """One plain sentence for each action that is marked or names no level, and each free command, that takes
    less than the passkey. It is the owner's choice, so nothing is refused."""
    said = [f"{a.name} {KINDS[a.kind] if a.kind else 'names no level of its own'} and {LOOSE[a.tier]}."
            for a in cfg.actions.values() if (a.kind or a.inherited) and a.tier in LOOSE]
    covered = {name for a in cfg.actions.values() for name in a.window}
    said += [f"{a.name} {KINDS[a.kind] if a.kind else 'names no level of its own'}, and a window can cover it. In one, it does not ask each time."
             for a in cfg.actions.values() if (a.kind or a.inherited) and a.name in covered]
    return said + [f"The free command {f.kind} can run anything on {f.host} and {LOOSE[f.tier]}." for f in cfg.free.values() if f.tier in LOOSE]


def _escalation(t: Any) -> Escalation:
    if not isinstance(t, dict) or set(t) - {"after_minutes", "quiet_hours"}:
        raise ConfigError("[escalation] takes only after_minutes, quiet_hours")
    after = t.get("after_minutes", list(DEFAULT_ESCALATE_AFTER_MINUTES))
    if (not isinstance(after, list) or len(after) > MOST_ESCALATIONS
            or not all(isinstance(m, int) and not isinstance(m, bool) and 1 <= m <= LONGEST_ESCALATION_MINUTES
                       for m in after)
            or any(b <= a for a, b in zip(after, after[1:]))):
        raise ConfigError(f"escalation.after_minutes must be up to {MOST_ESCALATIONS} rising minutes "
                          f"between 1 and {LONGEST_ESCALATION_MINUTES} ([] turns it off)")
    quiet_text = t.get("quiet_hours", "")
    quiet = None
    if quiet_text != "":
        m = QUIET_HOURS.fullmatch(quiet_text) if isinstance(quiet_text, str) else None
        if m is None or m.group(1) == m.group(2):
            raise ConfigError('escalation.quiet_hours must be "HH:MM-HH:MM" (24-hour, server clock) or ""')
        start, end = (int(x[:2]) * 60 + int(x[3:]) for x in m.groups())
        quiet = (start, end)
    return Escalation(tuple(after), quiet)


NUDGE_KEYS = {"enabled", "every_minutes", "max_count", "priority", "combine_waiting"}


def _nudge(t: Any) -> Nudge:
    if not isinstance(t, dict) or set(t) - NUDGE_KEYS:
        raise ConfigError("[nudge] takes only " + ", ".join(sorted(NUDGE_KEYS)))
    enabled, combine = t.get("enabled", True), t.get("combine_waiting", True)
    if not isinstance(enabled, bool) or not isinstance(combine, bool):
        raise ConfigError("nudge.enabled and nudge.combine_waiting must be true or false")
    every = _whole(t.get("every_minutes", DEFAULT_NUDGE_EVERY_MINUTES), 1, LONGEST_NUDGE_MINUTES, "nudge.every_minutes")
    most = _whole(t.get("max_count", DEFAULT_NUDGE_MAX_COUNT), 1, MOST_NUDGES, "nudge.max_count")
    return Nudge(enabled, every, most, _priority(t.get("priority", DEFAULT_NUDGE_PRIORITY), "nudge.priority"), combine)


def _priority(value: Any, name: str) -> int:
    return _whole(value, NTFY_PRIORITIES.start, NTFY_PRIORITIES.stop - 1, name)


def _whole(value: Any, low: int, high: int, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise ConfigError(f"{name} must be a whole number from {low} to {high}")
    return value


def _host(name: str, t: dict[str, Any]) -> Host:
    _known(f"hosts.{name}", t, {"address", "user", "port", "shell", "path"})
    shell = t.get("shell", "posix")
    if shell not in SHELLS:
        raise ConfigError(f"hosts.{name}.shell must be one of {SHELLS}")
    path = t.get("path", "")
    if path and (not isinstance(path, str) or not SEARCH_PATH.fullmatch(path) or shell != "posix"):
        raise ConfigError(f"hosts.{name}.path must be absolute directories joined by ':' (posix hosts only)")
    return Host(name, _str(t, "address"), _str(t, "user"), _whole(t.get("port", 22), 1, 65535, f"hosts.{name}.port"), shell, path)


def _known(where: str, table: Any, keys: set[str]) -> None:
    """A misspelt setting must not be a setting that silently isn't there."""
    if not isinstance(table, dict):
        raise ConfigError(f"{where} must be a table")
    unknown = sorted(set(table) - set(keys))
    if unknown:
        raise ConfigError(f"{where} has a setting the broker does not know: {', '.join(unknown)}")


def _window(name: str, t: dict[str, Any]) -> Action:
    covered = t["window"]
    if not isinstance(covered, list) or not covered or not all(isinstance(a, str) and a for a in covered):
        raise ConfigError(f"actions.{name}.window must be a non-empty list of action names")
    if set(t) - {"window", "tier", "params", "description", "max_minutes"}:
        raise ConfigError(f"actions.{name}: a window action takes only window, tier, params, description, max_minutes")
    if t.get("params") != WINDOW_PARAMS:
        raise ConfigError(f"actions.{name}.params must be {WINDOW_PARAMS}")
    tier = _tier(t, f"actions.{name}")
    if tier == "A":
        raise ConfigError(f"actions.{name}: a window must be approved (tier B or C)")
    longest = t.get("max_minutes", DEFAULT_WINDOW_MINUTES)
    if not isinstance(longest, int) or isinstance(longest, bool) or not 1 <= longest <= LONGEST_WINDOW_MINUTES:
        raise ConfigError(f"actions.{name}.max_minutes must be between 1 and {LONGEST_WINDOW_MINUTES}")
    return Action(name, tier, (), None, str(t.get("description", "")), tuple(WINDOW_PARAMS.items()), (),
                  tuple(covered), longest)


def _internal(name: str, t: dict[str, Any]) -> Action:
    if set(t) - {"internal", "tier", "description"} or t["internal"] not in INTERNAL:
        raise ConfigError(f"actions.{name}: internal must be one of {INTERNAL}, with only tier and description")
    if _tier(t, f"actions.{name}") != "A":
        raise ConfigError(f"actions.{name}: an internal action only reads or stops, so it is tier A")
    return Action(name, "A", (), None, str(t.get("description", "")), internal=t["internal"])


def _action(name: str, t: dict[str, Any], hosts: dict[str, Host],
            levels: Mapping[str, str] = DEFAULT_LEVELS) -> Action:
    if "window" in t:
        return _window(name, t)
    if "internal" in t:
        return _internal(name, t)
    _known(f"actions.{name}", t, ACTION_KEYS)
    argv = t.get("argv")
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
        raise ConfigError(f"actions.{name}.argv must be a non-empty list of strings")
    host = t.get("host")
    if host is not None and host not in hosts:
        raise ConfigError(f"actions.{name}.host {host!r} is not defined under [hosts]")
    resolve = t.get("resolve", [])
    if not isinstance(resolve, list) or not all(isinstance(a, str) and a for a in resolve):
        raise ConfigError(f"actions.{name}.resolve must be a list of strings")
    batch = [args for args in (argv, resolve) if args and args[0].lower().rstrip(". ").endswith((".cmd", ".bat"))]
    if batch and host is not None and hosts[host].shell == "powershell":
        raise ConfigError(f"actions.{name}: a .cmd or .bat file would read its arguments as commands; "
                          "name a .ps1 script or a program")
    declared = t.get("params", {})
    stdin = t.get("stdin", "")
    if stdin != "" and (host is not None or not isinstance(stdin, str) or not isinstance(declared, dict)
                        or declared.get(stdin) != "text" or "{%s}" % stdin in argv):
        raise ConfigError(f"actions.{name}.stdin must name a text param that is not in argv, on an action without a host")
    params = _params(name, declared, [*argv, "{%s}" % stdin] if stdin else argv, resolve)
    own_tap = t.get("own_tap", False)
    if not isinstance(own_tap, bool):
        raise ConfigError(f"actions.{name}.own_tap must be true or false")
    says, label, notes = _plain_words(name, t, params, bool(resolve))
    after = t.get("after", "")
    if not isinstance(after, str) or len(after) > MAX_SAYS_CHARS or not after.isprintable():
        raise ConfigError(f"actions.{name}.after must be one line of at most {MAX_SAYS_CHARS} characters")
    kind = t.get("kind", "")
    if "kind" in t and not (isinstance(kind, str) and kind in KINDS):
        raise ConfigError(f"actions.{name}.kind must be one of {tuple(KINDS)}")
    tier = _tier(t, f"actions.{name}") if "tier" in t else levels[kind or OTHER]
    return Action(name, tier, tuple(argv), host, str(t.get("description", "")), params,
                  tuple(resolve), own_tap=own_tap, stdin=stdin,
                  says=says, label=label, after=after, notes=notes, kind=kind, inherited="tier" not in t)


MAX_SAYS_CHARS, MAX_LABEL_CHARS, MAX_NOTE_CHARS = 300, 80, 300
SLASH_WORD = re.compile(r"/[A-Za-z0-9:_-]{1,40}")
TEMPLATE_FIELD = re.compile(r"\{([^{}]*)\}")


def _plain_words(name: str, t: dict[str, Any], params: tuple[tuple[str, str], ...],
                 resolves: bool) -> tuple[str, str, tuple[tuple[str, str, str], ...]]:
    """An action's `says`, `label` and `notes`, checked: one line of printable text each (no line
    or paragraph separators, no controls), templates use only its own parameters (and the
    resolved target, if it has one), and notes are keyed by a text parameter and a slash command."""
    kinds = dict(params)
    allowed = set(kinds) | ({RESOLVED, "target"} if resolves else set())
    out = []
    for key, limit in (("says", MAX_SAYS_CHARS), ("label", MAX_LABEL_CHARS)):
        text = t.get(key, "")
        if not isinstance(text, str) or len(text) > limit or not text.isprintable():
            raise ConfigError(f"actions.{name}.{key} must be one line of at most {limit} characters")
        fields = TEMPLATE_FIELD.findall(text)
        if not set(fields) <= allowed or text.count("{") != len(fields) or text.count("}") != len(fields):
            raise ConfigError(f"actions.{name}.{key} may use only {sorted(allowed)} in braces")
        out.append(text)
    notes = t.get("notes", {})
    if not isinstance(notes, dict):
        raise ConfigError(f"actions.{name}.notes must be a table of text param = {{ \"/command\" = \"note\" }}")
    flat = []
    for pname, by_word in notes.items():
        if kinds.get(pname) != "text" or not isinstance(by_word, dict):
            raise ConfigError(f"actions.{name}.notes.{pname} must name a text param and hold a table")
        for word, note in by_word.items():
            if (not SLASH_WORD.fullmatch(word) or not isinstance(note, str) or not 0 < len(note) <= MAX_NOTE_CHARS
                    or not note.isprintable()):
                raise ConfigError(f"actions.{name}.notes.{pname}: keys are slash commands, values short texts")
            flat.append((pname, word.lower(), note))
    return out[0], out[1], tuple(flat)


def _params(name: str, declared: Any, argv: list[str], resolve: list[str]) -> tuple[tuple[str, str], ...]:
    """Each declared parameter must be used in argv, and each `{x}` element must be declared.
    With `resolve`, argv must also take `{resolved}`, and resolve itself may use only the params."""
    if not isinstance(declared, dict):
        raise ConfigError(f"actions.{name}.params must be a table of name = kind")
    for pname, kind in declared.items():
        if not PARAM_NAME.fullmatch(pname) or kind not in PARAM_KINDS or pname == RESOLVED:
            raise ConfigError(f"actions.{name}.params.{pname} must be one of {PARAM_KINDS} (and not {RESOLVED!r})")

    def placeholders(args: list[str]) -> set[str]:
        return {m.group(1) for a in args if (m := PLACEHOLDER.fullmatch(a))}

    in_argv, in_resolve = placeholders(argv), placeholders(resolve)
    if not resolve and in_argv != set(declared):
        raise ConfigError(f"actions.{name}: params {sorted(declared)} must match the argv placeholders {sorted(in_argv)}")
    if resolve:
        if not in_resolve or not in_resolve <= set(declared):
            raise ConfigError(f"actions.{name}.resolve must use params, and only params, as placeholders")
        if RESOLVED not in in_argv or not in_argv <= set(declared) | {RESOLVED}:
            raise ConfigError(f"actions.{name}.argv must take {{{RESOLVED}}} and otherwise only declared params")
        if (in_argv | in_resolve) - {RESOLVED} != set(declared):
            raise ConfigError(f"actions.{name}: every param must be used in argv or resolve")
    return tuple(declared.items())


def _free(kind: str, t: dict[str, Any], hosts: dict[str, Host]) -> FreeCommand:
    _known(f"free.{kind}", t, {"host", "tier"})
    host = _str(t, "host")
    if host not in hosts:
        raise ConfigError(f"free.{kind}.host {host!r} is not defined under [hosts]")
    return FreeCommand(kind, host, _tier(t, f"free.{kind}"))


def _tier(t: dict[str, Any], where: str) -> str:
    tier = t.get("tier")
    if tier not in TIERS:
        raise ConfigError(f"{where}.tier must be one of {TIERS}")
    return tier


def _table(data: dict[str, Any], name: str) -> dict[str, Any]:
    t = data.get(name)
    if not isinstance(t, dict):
        raise ConfigError(f"[{name}] is missing")
    return t


def _str(t: dict[str, Any], key: str) -> str:
    v = t.get(key)
    if not isinstance(v, str) or not v:
        raise ConfigError(f"{key} must be a non-empty string")
    return v
