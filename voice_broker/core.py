"""The broker's decisions: what runs at once (tier A), what waits for the owner's tap (tier B), and
what is refused (tier C until the passkey step exists, and anything malformed).

The settings are read afresh for every request and every decision, and an approval only runs if
the settings are still the ones it was given under (policy version). Admission (idempotency,
caps, insert) happens under one lock, so concurrent requests can't slip past the caps."""

from __future__ import annotations

import dataclasses
import hashlib
import hmac
import json
import re
import secrets
import shlex
import threading
import time
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from voice_broker import plain
from voice_broker import store as st
from voice_broker.audit import Audit
from voice_broker.config import PLACEHOLDER, RESOLVED, Action, Config
from voice_broker.notify import MAX_MESSAGE_BYTES, Notifier, TooLongToShow, fitting_head
from voice_broker.runner import CommandTooLong, LaunchFailed, Runner, remote_for_argv, remote_for_free, ssh_argv

MAX_COMMAND_CHARS = 2000  # anything longer can't be shown whole on the phone, so it's refused
MAX_KEY_CHARS = 128
HOUR_SECONDS = 3600
MAX_WAIT_SECONDS = 10.0
TIER_A_WAIT_SECONDS = 8.0
OUTCOME_WAIT_SECONDS = 4.0  # the page's connection is cut after 10 (server.HTTP_DEADLINE_SECONDS)
WAIT_STEP_SECONDS = 0.25
MAX_AUDITED_REJECTIONS_PER_HOUR = 100
ALLOWED_CONTROLS = {"\n", "\t"}
# Characters that would let text hide something or draw a fake screen on the phone: controls and
# format characters, line separators, lone surrogates, private-use and unassigned code points, any
# space other than the ordinary one, and letters that render as nothing.
HIDDEN_CATEGORIES = ("Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn")
BLANK_LOOKALIKES = {"⠀", "ㅤ", "ᅟ", "ᅠ", "ﾠ"}
# Unicode's "default ignorable" code points that are not already caught by their category: they
# are drawn as nothing, so "report" and "report" plus one of them look the same and are not.
# (Ordinary combining marks, as in accented letters written in two parts, are not in here.)
IGNORABLE_RANGES = ((0x034F, 0x034F), (0x17B4, 0x17B5), (0x180B, 0x180F), (0xFE00, 0xFE0F), (0xE0000, 0xE0FFF))
QUOTE_MARK = "> "  # every line of text from the voice is shown behind this mark
MORE_MARK = ">> "  # and the rest of a long line behind this one
QUOTE_WIDTH = 36  # so that no phone has to wrap a line by itself and drop the mark
BLANKS = re.compile(" {2,}")
# Only this much text can be approved in the notification itself. A phone shows the start of a long
# notification and puts Approve right below it, so anything longer is approved on the page.
SHORT_TEXT_CHARS, SHORT_TEXT_ROWS = 300, 8
KEEP_SETTLED_SECONDS = 30 * 24 * 3600  # results and texts of finished requests are kept this long
PRUNE_EVERY_SECONDS = 24 * 3600
SETTLED = (st.DENIED, st.EXPIRED, st.CANCELLED, st.DONE, st.FAILED, st.REFUSED, st.INTERRUPTED)
# States only an approval leads to. FAILED is not one of them: a notification that could not be
# sent settles a request as failed too, and a second Approve on that must not read as a success.
APPROVED_ALREADY = (st.APPROVED, st.RUNNING, st.DONE)
UNTRUSTED_START = ("----- text from the chat, word for word, not checked by Voice Broker; "
                   "each line is marked >, the rest of a long line >> -----")
UNTRUSTED_END = "----- end of the text -----"


def _columns(text: str) -> int:
    return sum(4 if ch == "\t" else 2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)


def quoted(text: str) -> str:
    """Text from the voice as the phone shows it: every line behind a mark, so no line of it can
    pass for one of the broker's own lines (the end marker, a field name). Long lines are broken here,
    because a line that the phone wraps goes on without its mark."""
    shown = []
    for line in text.split("\n"):
        pieces, width = [""], 0
        for ch in line:
            columns = _columns(ch)
            if width + columns > QUOTE_WIDTH:
                # after the last blank, if there is one, so that no word is torn; every character stays
                kept, blank, rest = pieces[-1].rpartition(" ")
                if not blank or ch == " ":
                    kept, blank, rest = pieces[-1], "", ""
                pieces[-1] = kept + blank
                pieces.append(rest)
                width = _columns(rest)
                if width + columns > QUOTE_WIDTH:   # a wide character after a word that fills the line
                    pieces.append("")
                    width = 0
            pieces[-1] += ch
            width += columns
        shown += [QUOTE_MARK + pieces[0], *(MORE_MARK + piece for piece in pieces[1:])]
    return "\n".join(shown)


def visible(value: str) -> str:
    """A short value as the phone shows it: a row of blanks could push what follows into a new line."""
    return BLANKS.sub(lambda m: "␣" * len(m.group()), value)


def review_of(*texts: str) -> str:
    """How a one-tap request that carries free text is approved: see Plan.review."""
    rows = sum(quoted(text).count("\n") + 1 for text in texts)
    if not texts:
        return ""
    return REVIEW_EITHER if sum(map(len, texts)) <= SHORT_TEXT_CHARS and rows <= SHORT_TEXT_ROWS else REVIEW_PAGE


class RequestError(ValueError):
    """A request the broker refuses before recording it."""


# What an action parameter may contain. Values become single argv elements, never shell text.
PARAM_PATTERNS = {
    "pid": re.compile(r"[1-9][0-9]{0,9}"),
    "session": re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._:@/-]{0,79}"),
    # a directory, written with forward slashes on every system: C:/Users/owner/x or /home/owner/x
    "folder": re.compile(r"(?:[A-Za-z]:)?/[A-Za-z0-9 ._()/-]{0,199}"),
    # a file or folder to read, on the home server
    "path": re.compile(r"/[A-Za-z0-9 ._()/+,@#=~-]{0,299}"),
    "number": re.compile(r"[1-9][0-9]{0,2}"),
    "minutes": re.compile(r"[1-9][0-9]{0,2}"),
    # "all", or up to eight session names separated by commas
    "sessions": re.compile(r"all|[A-Za-z0-9][A-Za-z0-9 ._:@/-]{0,79}(?:, ?[A-Za-z0-9][A-Za-z0-9 ._:@/-]{0,79}){0,7}"),
    # a GitHub repository by its short name, optionally with its owner; the helper knows which exist
    "repo": re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9-]{0,38}/)?\.?[A-Za-z0-9][A-Za-z0-9._-]{0,58}"),
    # a pull request number
    "pr": re.compile(r"[1-9][0-9]{0,6}"),
    # a sha256 in hex: names a file whose content it pins
    "digest": re.compile(r"[0-9a-f]{64}"),
}
ALL_SESSIONS = "all"
STOP_WINDOWS = "stop_windows"
REVIEW_PAGE, REVIEW_EITHER = "page", "either"
# The line a helper prints about a session is made for reading: "pid:start | name | folder", with
# the name cleaned and cut to 80 characters. A named window trusts the name in it only when the
# whole line has exactly this plain form: a name of letters, digits, dot, underscore, dash and colon
# (some clients name sessions like "Remote Control: ..."),
# with single blanks between words, short enough not to have been cut, and no "|" anywhere in
# name or folder. Any other session (a name with "|", doubled or trailing blanks, a very long
# one) is not covered by a named window and needs a tap.
CERTAIN_SESSION_LINE = re.compile(
    r"[1-9][0-9]{0,9}:[0-9]{1,20} \| ([A-Za-z0-9][A-Za-z0-9._:-]*(?: [A-Za-z0-9._:-]+)*) \| [^|]+")
MANAGED_LINE = re.compile(
    r"(codex|hermes) [0-9a-f]{16} (?:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|-) "
    r"\| ([A-Za-z0-9][A-Za-z0-9._-]{0,39}) \| (?:[A-Za-z]:)?/[^|\r\n]{1,400}")
CERTAIN_NAME_CHARS = 60
MAX_PARAM_TEXT_CHARS = 20000  # a longer text is approved on the page, which shows all of it
# A question a session waits on is shown whole in its resolved line, so the owner sees what is being answered.
MAX_RESOLVED_CHARS = 900
RESOLVE_TIMEOUT_SECONDS = 9  # the MCP adapter waits 13 seconds for the broker's answer
RESOLVE_OUTPUT_CAP = 4 * MAX_RESOLVED_CHARS + 16  # bytes: room for a line of the longest characters, and its newline


@dataclass(frozen=True)
class Plan:
    kind: str
    target: str
    command: str | None
    tier: str
    argv: list[str]
    details: str
    # A one-tap request that carries free text: REVIEW_PAGE means it is approved on a page that
    # shows all of it (a phone cuts a long notification, and Approve must not be reachable above
    # text not yet read); REVIEW_EITHER means the text is short enough to be seen whole in the
    # notification, which then offers Approve as well as the page.
    review: str = ""
    # the checked parameter values, for deciding whether an open window covers this request
    values: dict[str, str] = dataclasses.field(default_factory=dict)
    # set on a window request: what approving it opens
    opens: "Window | None" = None
    # set on a request that runs inside a window: which one, so that it is checked again right
    # before the command starts
    window_id: str = ""
    # set on an action the broker answers itself
    internal: str = ""
    # what the command is sent on standard input: on a PowerShell host, its argument list
    stdin: bytes | None = None
    # the plain words the owner reads first (plain.py): a short label for the title, one sentence
    label: str = ""
    says: str = ""
    # what the page says once it runs
    after: str = ""
    # what the chat wrote, by parameter, for the page to show in ordinary type
    texts: tuple[tuple[str, str], ...] = ()
    # the sentence names everything else there is to know, so the page may keep the exact request behind "Details".
    # It shows that of every other request from the start.
    usual: bool = False
    # what the notification shows instead of `details`, for a request that can only be approved on its page
    brief: str = ""
    # what the notice about a step in a window shows: always the target first, because that text may be cut
    notice: str = ""


@dataclass(frozen=True)
class Window:
    """What one approval lets the voice do without a further tap, and until when."""
    actions: tuple[str, ...]
    sessions: tuple[str, ...]  # lower-case names; empty means every session
    minutes: int


def build_plan(cfg: Config, req: dict[str, Any]) -> Plan:
    kind, target = req.get("kind"), req.get("target")
    if not isinstance(target, str) or not target or len(target) > MAX_KEY_CHARS:
        raise RequestError("target must be a short non-empty name")
    if kind == "action":
        return _action_plan(cfg, target, req.get("command"))
    if kind == "free":
        return _free_plan(cfg, target, req.get("command"))
    raise RequestError("kind must be 'action' or 'free'")


def params_command(params: Any) -> str:
    """The parameters of an action request as the canonical text stored, hashed and approved."""
    if not isinstance(params, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in params.items()):
        raise RequestError("params must map names to text")
    return json.dumps(params, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _param_values(action: Action, command: Any, with_resolved: bool = True) -> dict[str, str]:
    """The checked values of an action's parameters. A recorded request of an action that resolves
    its target also carries the resolved line; a request from a caller never may."""
    if not action.params:
        if command is not None:
            raise RequestError(f"{action.name} takes no parameters")
        return {}
    try:
        values = json.loads(command) if isinstance(command, str) else None
    except ValueError:
        values = None
    if not isinstance(values, dict):
        raise RequestError(f"{action.name} needs params: {', '.join(n for n, _ in action.params)}")
    wanted = dict(action.params)
    keys = set(wanted) | ({RESOLVED} if action.resolve and with_resolved else set())
    if set(values) != keys:
        raise RequestError(f"{action.name} needs exactly these params: {', '.join(wanted)}")
    for pname, kind in wanted.items():
        value = values[pname]
        if not isinstance(value, str):
            raise RequestError(f"param {pname} must be text")
        if kind == "text":
            check_command_text(value, MAX_PARAM_TEXT_CHARS, f"param {pname}")
        elif not PARAM_PATTERNS[kind].fullmatch(value) or (
            kind in ("folder", "path", "session", "sessions")
            and any(".." in item.strip().split("/") for item in value.split(","))
        ):
            raise RequestError(f"param {pname} is not a valid {kind}")
    if RESOLVED in keys:
        check_resolved(values[RESOLVED])
    return values


def check_resolved(line: Any) -> str:
    """What a resolve command printed: one short line of visible text."""
    check_command_text(line, MAX_RESOLVED_CHARS, "the resolved target")
    if "\n" in line or "\t" in line or line != line.strip():
        raise RequestError("the resolved target must be a single line")
    return line


def _on_host(cfg: Config, action: Action, argv: tuple[str, ...],
             values: dict[str, str]) -> tuple[list[str], bytes | None]:
    """`argv` with each `{name}` element replaced by its value, as the command to run: locally,
    or over SSH on the action's host; and the input to send it (None for none)."""
    filled = tuple(values[m.group(1)] if (m := PLACEHOLDER.fullmatch(a)) else a for a in argv)
    host = cfg.hosts[action.host] if action.host else None
    if host is None:
        return list(filled), None
    try:
        remote, stdin = remote_for_argv(host, filled)
        return ssh_argv(cfg, host, remote), stdin
    except CommandTooLong as exc:
        raise RequestError(str(exc)) from exc


def resolve_argv(cfg: Config, action: Action, values: dict[str, str]) -> tuple[list[str], bytes | None]:
    return _on_host(cfg, action, action.resolve, values)


# Windows up to this long take the window action's own tier (one tap); a longer one takes the owner's
# fingerprint and must name its sessions.
ONE_TAP_WINDOW_MINUTES = 120


def clock_time(at: float) -> str:
    """A moment as the clock on the server shows it, e.g. 04:30 (with the day if it is not today)."""
    when, today = time.localtime(at), time.localtime()
    same_day = (when.tm_year, when.tm_yday) == (today.tm_year, today.tm_yday)
    # with the zone, since the owner may read it somewhere else (overnight, travelling)
    return time.strftime("%H:%M %Z" if same_day else "%a %H:%M %Z", when)


def _ends(minutes: int) -> str:
    return (f"It runs for {minutes} minutes from your approval: until about {clock_time(time.time() + minutes * 60)} "
            "if you approve now.\n")


def _what(cfg: Config, name: str) -> str:
    """What a covered action does, after its name, if its description is one line."""
    said = cfg.actions[name].description
    return ": " + plain.first_sentence(said) if said.strip() and said.isprintable() else ""


def _window_plan(cfg: Config, action: Action, command: Any, values: dict[str, str]) -> Plan:
    minutes = int(values["minutes"])
    if minutes > action.max_minutes:
        raise RequestError(f"a window can be at most {action.max_minutes} minutes")
    asked = values["sessions"]
    names = () if asked == ALL_SESSIONS else tuple(sorted({n.strip().lower() for n in asked.split(",")}))
    long_window = minutes > ONE_TAP_WINDOW_MINUTES
    if long_window and not names:
        raise RequestError(f"a window longer than {ONE_TAP_WINDOW_MINUTES} minutes must name its sessions, not all")
    agents = "managed agent"
    whom = f"ALL of your {agents} sessions these actions can reach" if not names else "only these sessions: " + ", ".join(names)
    # what the owner decides on comes first: how long, for whom
    details = (f"WINDOW of {minutes} minutes, for {whom}.\n" + _ends(minutes)
               + (f"Longer than {ONE_TAP_WINDOW_MINUTES} minutes, so it takes your fingerprint.\n" if long_window else "")
               + "In it these run WITHOUT a further tap:\n"
               + "".join(f"  {covered}{_what(cfg, covered)}\n" for covered in action.window)
               + ("If one of them can start or reopen a session, a new one under one of these names counts too.\n"
                  if names else "")
               + "Each one is sent to your phone as it runs, with a Stop button that closes the window.\n"
               f"({action.name}: {action.description})")
    sessions = f"all your {agents} sessions" if not names else (
        f"{'this session' if len(names) == 1 else 'these sessions'}: " + ", ".join(map(plain.quote, names)))
    says = (f"For {minutes} minutes, allow the listed actions for {sessions}, "
            "without asking you each time.")
    if names:
        says += " The same names apply across the listed actions."
    label = f"{minutes}-minute window, " + ("all sessions" if not names else ", ".join(map(plain.quote, names)))
    # Too long for a notification: then it is read and approved on the page, like a long text.
    review = REVIEW_PAGE if len(details.encode()) > MAX_MESSAGE_BYTES else ""
    return Plan("action", action.name, command, "C" if long_window else action.tier, [], details, review, values,
                Window(action.window, names, minutes), label=label, says=says,
                after="The window is open. Every step in it sends you a message with a button that closes the window.")


def _action_plan(cfg: Config, name: str, command: Any = None) -> Plan:
    action = cfg.actions.get(name)
    if action is None:
        raise RequestError(f"there is no action called {name!r}")
    if action.internal:
        if command is not None:
            raise RequestError(f"{name} takes no parameters")
        return Plan("action", name, None, "A", [], f"Action: {name}\n{action.description}", internal=action.internal)
    values = _param_values(action, command)
    if action.window:
        if cfg.named_windows_only and values["sessions"] == ALL_SESSIONS:
            raise RequestError("This machine requires a named session")
        return _window_plan(cfg, action, command, values)
    host = cfg.hosts[action.host] if action.host else None
    argv, stdin = _on_host(cfg, action, action.argv, values)
    if action.stdin:
        stdin = values[action.stdin].encode()
    where = f"{host.user}@{host.address}" if host else "the broker host (service account)"
    # What the owner decides on comes first, the rest follows.
    texts = [(pname, values[pname]) for pname, kind in action.params if kind == "text"]
    said = "".join(f"{pname}:\n{UNTRUSTED_START}\n{quoted(text)}\n{UNTRUSTED_END}\n" for pname, text in texts)
    found = f"Target, as found on that machine just now: {visible(values[RESOLVED])}\n" if action.resolve else ""
    found += "".join(f"{pname}: {visible(values[pname])}\n" for pname, kind in action.params if kind != "text")
    details = f"Action: {name}\n{action.description}\nRuns on: {where}\nCommand: {shlex.join(action.argv)}"
    details += f" < {action.stdin}" if action.stdin else ""
    review = review_of(*(text for _, text in texts)) if action.tier == "B" else ""
    target = certain_session(values, name)
    label, says = plain.action_words(action, values, target)
    # Only the managed worker finds a session by a name that is the only one of its kind. Elsewhere two can share one,
    # and their folders tell them apart.
    managed = action.resolve[:1] in (("codex-resolve",), ("hermes-resolve",))
    usual = (action.tier == "B" and plain.names_everything(action, target) and (managed or not action.resolve)
             and not any(plain.slash_words(text) for _, text in texts)
             and all(visible(values[pname]) == values[pname] for pname, kind in action.params if kind != "text"))
    # The target stands above the text, unless the sentence above both has named it already.
    notice = found + said + details
    details = said + found + details if usual else notice
    # A message that can't approve, only lead to the page, needs no more than the sentence and the text. The page has
    # the rest. Whatever can be approved from the message itself is in it, whole.
    brief = said.rstrip() if usual and review == REVIEW_PAGE else ""
    return Plan("action", name, command if action.params else None, action.tier, argv, details, review, values,
                stdin=stdin, label=label, says=says, after=action.after, texts=tuple(texts), usual=usual, brief=brief,
                notice=notice)


def certain_session(values: dict[str, str], action: str = "") -> str | None:
    """The session a resolved line names, when the line has the plain form that names it for
    certain (CERTAIN_SESSION_LINE, or MANAGED_LINE of the same agent); None for any other line, or none."""
    for agent in ("codex", "hermes"):
        if action.endswith((f"_{agent}_session", f".read_{agent}_answer", f".read_{agent}_transcript")):
            managed = MANAGED_LINE.fullmatch(values.get(RESOLVED, ""))
            return managed.group(2) if managed and managed.group(1) == agent else None
    line = CERTAIN_SESSION_LINE.fullmatch(values.get(RESOLVED, ""))
    return line.group(1) if line and len(line.group(1)) <= CERTAIN_NAME_CHARS else None


def check_command_text(command: Any, limit: int = 0, what: str = "the command") -> str:
    limit = limit or MAX_COMMAND_CHARS
    if not isinstance(command, str) or not command.strip():
        raise RequestError(f"{what} needs text")
    if len(command) > limit:
        raise RequestError(f"{what} is longer than {limit} characters")
    for ch in command:
        category = unicodedata.category(ch)
        hidden = ((category in HIDDEN_CATEGORIES and ch not in ALLOWED_CONTROLS) or ch in BLANK_LOOKALIKES
                  or any(low <= ord(ch) <= high for low, high in IGNORABLE_RANGES))
        if hidden or (category == "Zs" and ch != " "):
            raise RequestError(f"{what} contains a hidden, control or unusual blank character (U+{ord(ch):04X})")
    return command


def _free_plan(cfg: Config, kind: str, command: Any) -> Plan:
    free = cfg.free.get(kind)
    if free is None:
        raise RequestError(f"free commands of kind {kind!r} are not allowed")
    command = check_command_text(command)
    host = cfg.hosts[free.host]
    details = (
        f"Free command ({kind}): runs arbitrary code as {host.user}\n"
        f"Runs on: {host.user}@{host.address} ({host.shell})\n"
        + (f"PATH: {host.path}\n" if host.path else "")
        + ("Windows PowerShell, system modules only\n" if host.shell == "powershell" else "") +
        f"{UNTRUSTED_START}\n{quoted(command)}\n{UNTRUSTED_END}"
    )
    try:
        remote = remote_for_free(host, command)
    except CommandTooLong as exc:
        raise RequestError(str(exc)) from exc
    says = (f"Run the command shown below as {plain.quote(host.user)} on {plain.quote(host.address)} "
            f"({free.host}). It can do anything that user can do there.")
    return Plan("free", kind, command, free.tier, ssh_argv(cfg, host, remote), details,
                review_of(command) if free.tier == "B" else "",
                label=f"free command as {host.user} on {free.host}", says=says)


CHANGED_NOW = "the settings changed at this very moment; ask again"


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def transport_of(cfg: Config) -> tuple[str, ...]:
    """The settings the running notifier, phone endpoint and passkey page were built from."""
    return (cfg.ntfy_url, cfg.ntfy_topic, str(cfg.ntfy_token_file), cfg.approval_url, cfg.passkey_url, cfg.rp_id,
            cfg.listen, str(cfg.request_priority))


class Broker:
    def __init__(
        self,
        load_config: Callable[[], Config],
        store: st.Store,
        runner: Runner,
        notifier: Notifier,
        audit: Audit,
        stop_flag: Path,
        clock: Callable[[], float] = time.time,
        passkeys: Any = None,
        retention_seconds: int = KEEP_SETTLED_SECONDS,
    ) -> None:
        self.passkeys = passkeys
        self.retention_seconds = retention_seconds
        self.load_config, self.store, self.runner = load_config, store, runner
        self.notifier, self.audit, self.stop_flag, self.clock = notifier, audit, stop_flag, clock
        self.transport = transport_of(load_config())
        self._admit = threading.Lock()
        self._enrolling = threading.Lock()
        self._rejecting = threading.Lock()
        # Open windows live in memory only: a restart of the broker (an update, for example) closes them all.
        self._windows: dict[str, dict[str, Any]] = {}
        self._rejections: dict[str, list[float]] = {}
        self._resolves: dict[bool, list[float]] = {True: [], False: []}     # for what runs at once, and what asks
        for approval_id in self.store.interrupt_unfinished():
            self.audit.write("interrupted", id=approval_id, reason="broker restarted while it was running")
        # A request still waiting for the owner when the broker stopped (an update, for example) does not
        # come back to life with it.
        cancelled = self.store.cancel_pending()
        if cancelled:
            self.audit.write("cancelled", count=cancelled, reason="broker restarted while they were waiting")
        self._pruned_at = 0.0
        self._prune()

    def _prune(self) -> None:
        """Finished requests (their texts and results) are not kept for ever; the audit log is the record."""
        now = self.clock()
        if now - self._pruned_at < PRUNE_EVERY_SECONDS:
            return
        self._pruned_at = now
        self.store.expire_pending(now)   # nobody asked about them again; now they count as finished
        removed = self.store.prune(now - self.retention_seconds, SETTLED)
        if removed:
            self.audit.write("pruned", count=removed)

    # -- requests ------------------------------------------------------------------

    def request(self, req: dict[str, Any], requester: str) -> dict[str, Any]:
        cfg = self.load_config()
        if transport_of(cfg) != self.transport:
            return self._refuse(requester, "the notification settings changed; restart the broker first")
        if self.stop_flag.exists():
            self._open_windows(cfg)  # whatever becomes of this request, the kill switch has closed every window
        idem = req.get("idempotency_key")
        if idem is not None and (not isinstance(idem, str) or not idem or len(idem) > MAX_KEY_CHARS):
            return self._refuse(requester, "idempotency_key must be a short string")
        try:
            if req.get("kind") == "action":
                # an action's only variable part is its params, stored as canonical text in `command`
                req = {**req, "command": self._action_command(cfg, req)}
            plan = build_plan(cfg, req)
        except RequestError as exc:
            return self._refuse(requester, str(exc))
        if plan.internal == STOP_WINDOWS:
            # Stopping only takes permission away: it is never capped, and it is not recorded as a
            # request, so a flood of stops neither fills the store nor crowds out other actions.
            # What it closes is audited as window_closed.
            return self._stop_now(cfg)
        window = self._window_covering(cfg, plan)
        with self._admit:
            self._prune()
            # Taken under the lock: a window that was stopped or used up since is not used.
            if window is not None and (window["id"] not in self._windows or window["used"] >= cfg.max_per_window):
                window = None
            if window is not None:
                # the owner approved this kind of action for this session for a while: it runs like an
                # instant action, and it is shown on the phone as it runs.
                plan = dataclasses.replace(plan, tier="A", review="")
            if self.load_config().policy_version != cfg.policy_version:
                return self._refuse(requester, CHANGED_NOW)     # looking up the target takes time
            admitted = self._admit_locked(cfg, plan, requester, idem)
            if window is not None and admitted.get("record") and not admitted.get("existing"):
                window["used"] += 1
        if "record" not in admitted:
            return admitted
        if admitted.get("existing"):
            return self.view(admitted["record"])
        record = admitted["record"]
        if window is not None:
            return self._run_in_window(cfg, plan, record, window)
        if plan.tier == "A":
            return self._start_now(cfg, plan, record)
        return self._notify(plan, record, admitted["token"])

    # -- windows: one approval, then no taps for a while ---------------------------------------

    def _window_covering(self, cfg: Config, plan: Plan) -> dict[str, Any] | None:
        """An open window that covers this request, if any. Only one-tap actions with parameters can
        be covered; the session is the one found on the target machine (not the caller's word for
        it), or for a new session the name it is to get."""
        open_now = self._open_windows(cfg)
        if plan.kind != "action" or plan.tier != "B" or plan.opens is not None or not open_now:
            return None
        named = None                                # the one session this request is about, if that is certain
        if "session" in plan.values:
            # the line the target machine printed; only a line of the plain form names a session for certain
            resolved = plan.values.get(RESOLVED, "")
            if plan.target.endswith(("_codex_session", "_hermes_session")):
                managed = MANAGED_LINE.fullmatch(resolved)
                if managed and plan.target.endswith(f"_{managed.group(1)}_session"):
                    named = managed.group(2).lower()
            else:
                certain = CERTAIN_SESSION_LINE.fullmatch(resolved)
                if certain and len(certain.group(1)) <= CERTAIN_NAME_CHARS:
                    named = certain.group(1).lower()
        elif "name" in plan.values:
            named = plan.values["name"].strip().lower()   # a session about to be started under this name
        for win in open_now:
            if plan.target not in win["actions"] or win["used"] >= cfg.max_per_window:
                continue
            if not win["sessions"] or (named is not None and named in win["sessions"]):
                return win
        return None

    def _open_windows(self, cfg: Config) -> list[dict[str, Any]]:
        """The windows that are open right now. The kill switch closes every window for good (taking
        the flag away again does not bring one back); so do its end and a change of the settings."""
        with self._admit:
            if self.stop_flag.exists():
                closed = list(self._windows)
            else:
                policy = self.load_config().policy_version      # in force now: a slow request may still hold an older one
                now = self.clock()                              # after that, because it takes a moment
                closed = [w for w, win in self._windows.items()
                          if win["until"] <= now or win["policy"] != policy]
            for window_id in closed:
                del self._windows[window_id]
            open_now = list(self._windows.values())
        for window_id in closed:
            self.audit.write("window_closed", window=window_id, about="ended, settings changed or kill switch")
        return open_now

    def _run_in_window(self, cfg: Config, plan: Plan, record: dict[str, Any], window: dict[str, Any]) -> dict[str, Any]:
        left = max(1, round((window["until"] - self.clock()) / 60))
        self.audit.write("window_used", id=record["id"], window=window["id"])
        plan = dataclasses.replace(plan, window_id=window["id"])
        try:
            # The notice goes out before the command starts; if it cannot be sent, nothing runs.
            self.notifier.window_notice(
                f"Requested in your window ({left} min left): {plan.label if cfg.actions[plan.target].label else plan.target}", plan.notice or plan.details, window["id"], window["stop"],
                priority=cfg.in_window_priority)
        except (OSError, TooLongToShow) as exc:
            self.store.finish(record["id"], st.FAILED, {"error": "could not show it on the phone: " + type(exc).__name__})
            self.audit.write("notify_failed", id=record["id"], error=type(exc).__name__)
            return {**self.view(self.store.get(record["id"])),
                    "say": "I couldn't show that on your phone, so it was not done."}
        # Sending the notice took time. Whether the window is still open is checked in the worker,
        # as the last thing before the command starts (_execute).
        return self._start_now(cfg, plan, record)

    def _window_still_open(self, window_id: str) -> bool:
        """The last check before a windowed command starts. The look at the windows is made under
        the same lock that Stop takes, so Stop either comes first (and the command is cancelled) or
        comes after this command was let through."""
        try:
            return any(win["id"] == window_id for win in self._open_windows(self.load_config()))
        except Exception:  # noqa: BLE001 (settings that can't be read allow nothing)
            return False

    def _open_window(self, cfg: Config, plan: Plan, approval_id: str) -> None:
        opens = plan.opens
        window_id = uuid.uuid4().hex
        window = {"id": window_id, "stop": secrets.token_urlsafe(32), "actions": opens.actions,
                  "sessions": opens.sessions, "until": self.clock() + opens.minutes * 60,
                  "policy": cfg.policy_version, "used": 0}
        with self._admit:
            self._windows[window_id] = window
        whom = "all sessions" if not opens.sessions else ", ".join(opens.sessions)
        output = f"The window is open for {opens.minutes} minutes, until {clock_time(window['until'])}, for {whom}."
        self._safe_audit("window_opened", id=approval_id, window=window_id, count=opens.minutes)
        self.store.finish(approval_id, st.DONE, {"exit_code": 0, "seconds": 0.0, "truncated": False, "output": output})

    def _safe_audit(self, event: str, **fields: Any) -> None:
        try:
            self.audit.write(event, **fields)
        except Exception:  # noqa: BLE001 (what it is about must not depend on the audit file)
            pass

    def _stop_now(self, cfg: Config) -> dict[str, Any]:
        """Close every open window. Never capped and not recorded as a request."""
        open_now = self._open_windows(cfg)
        with self._admit:
            stopped = [w for w in open_now if self._windows.pop(w["id"], None)]
        for w in stopped:
            self._safe_audit("window_closed", window=w["id"], source="voice")
        text = f"Closed {len(stopped)} window(s)." if stopped else "No window was open."
        return {"id": None, "state": st.DONE, "kind": "action", "target": STOP_WINDOWS, "tier": "A", "command": None,
                "expires_in": 0, "result": {"exit_code": 0, "seconds": 0.0, "truncated": False, "output": text},
                "say": text}

    def _stop_window(self, window_id: str, token: str, source: str) -> dict[str, Any]:
        with self._admit:
            window = self._windows.get(window_id)
            stopped = window is not None and hmac.compare_digest(window["stop"], token)
            if stopped:
                del self._windows[window_id]
        if not stopped:
            self._audit_rejection("decision_rejected", id=window_id[:64], reason="no such open window", source=source)
            return {"ok": False, "reason": "that window is not open (any more)"}
        self.audit.write("window_closed", window=window_id, source=source)
        return {"ok": True, "state": "closed"}

    def _action_command(self, cfg: Config, req: dict[str, Any]) -> str | None:
        command = params_command(req["params"]) if "params" in req else None
        action = cfg.actions.get(req.get("target")) if isinstance(req.get("target"), str) else None
        if action is None or not action.resolve:
            return command
        values = _param_values(action, command, with_resolved=False)
        return params_command({**values, RESOLVED: self._resolve(cfg, action, values)})

    def _resolve(self, cfg: Config, action: Action, values: dict[str, str]) -> str:
        """Ask the target machine what the caller's words point at, before anything is recorded.
        This runs unapproved, so a resolve command must only look; it is capped like requests."""
        if self.stop_flag.exists():
            raise RequestError("the kill switch is on")
        # what an open window may cover runs without asking, so it counts as that
        instant = action.tier == "A" or any(
            action.name in win["actions"] and win["used"] < cfg.max_per_window for win in self._open_windows(cfg))
        now = time.monotonic()
        with self._admit:       # counted apart, like the requests themselves
            recent = self._resolves[instant] = [t for t in self._resolves[instant] if now - t < HOUR_SECONDS]
            if len(recent) >= (cfg.max_instant_per_hour if instant else cfg.max_per_hour):
                raise RequestError("too many requests in the last hour")
            recent.append(now)
        try:
            argv, stdin = resolve_argv(cfg, action, values)
            result = self.runner.run(argv, RESOLVE_TIMEOUT_SECONDS, RESOLVE_OUTPUT_CAP, stdin)
        except OSError as exc:
            raise RequestError(f"could not look up the target ({type(exc).__name__})") from exc
        line = result.output.strip()
        if result.exit_code != 0 or result.truncated:
            shown = "".join(ch if ch.isprintable() else " " for ch in line)[:MAX_RESOLVED_CHARS]
            raise RequestError(f"the target could not be identified: {shown or 'no answer'}")
        return check_resolved(line)

    def _admit_locked(self, cfg: Config, plan: Plan, requester: str, idem: str | None) -> dict[str, Any]:
        now = self.clock()
        if idem:
            existing = self.store.by_idem_key(idem, now)
            if existing:
                if (existing["kind"], existing["target"], existing["command"]) != (plan.kind, plan.target, plan.command):
                    return self._refuse(requester, "that idempotency_key was used for a different request")
                return {"existing": True, "record": existing}
            self.store.release_idem_key(idem, now)
        # Instant actions and requests for approval are counted apart, so a burst of the first
        # cannot lock the owner's own approvals out for an hour.
        counted = ("A",) if plan.tier == "A" else ("B", "C")
        limit = cfg.max_instant_per_hour if plan.tier == "A" else cfg.max_per_hour
        if self.store.count_since(now - HOUR_SECONDS, counted) >= limit:
            return self._refuse(requester, "too many requests in the last hour")
        if plan.tier == "C" and not (self.passkeys and self.passkeys.registered()):
            return self._refuse(requester, "fingerprint approval isn't set up yet (no passkey registered)")
        self.drop_outdated(cfg)
        if plan.tier in ("B", "C") and self.store.count_pending(now) >= cfg.max_pending:
            return self._refuse(requester, "too many requests are already waiting for approval")
        record = self._record(cfg, plan, requester, now, idem)
        token = None
        if plan.tier == "A":
            record["state"] = st.RUNNING
        else:
            token = secrets.token_urlsafe(32)
            record.update(state=st.PENDING, token_hash=token_hash(token))
        self.store.insert(record)
        self.audit.write("requested", id=record["id"], kind=plan.kind,
                         target=plan.target, tier=plan.tier, command=plan.command, requester=record["requester"],
                         canonical_hash=record["canonical_hash"])
        return {"record": self.store.get(record["id"]), "token": token}

    def drop_outdated(self, cfg: Config) -> None:
        """A request made under other settings can't be approved any more, so it takes up no place and reminds nobody."""
        cancelled = self.store.cancel_outdated(cfg.policy_version)
        if cancelled:
            self._safe_audit("cancelled", count=cancelled, reason="the settings changed while they were waiting")

    def drop_outdated_now(self) -> None:
        """For the reminders, which look all the time: going back to earlier settings revives nothing."""
        with self._admit:
            self.drop_outdated(self.load_config())

    def _record(self, cfg: Config, plan: Plan, requester: str, now: float, idem: str | None) -> dict[str, Any]:
        rec = {"id": uuid.uuid4().hex, "kind": plan.kind, "target": plan.target, "command": plan.command,
               "requester": requester[:40], "tier": plan.tier, "policy": cfg.policy_version,
               "created": now, "expires": now + cfg.approval_seconds, "idem_key": idem}
        canonical = json.dumps({k: rec[k] for k in ("kind", "target", "command", "requester", "tier", "policy",
                                                    "created", "expires")}, sort_keys=True, separators=(",", ":"))
        return {**rec, "canonical_hash": hashlib.sha256(canonical.encode()).hexdigest()}

    def _start_now(self, cfg: Config, plan: Plan, rec: dict[str, Any]) -> dict[str, Any]:
        """Tier A runs in the background; the caller gets the record id at once and the result if
        it finishes within a few seconds, so a slow action never leaves the voice guessing."""
        if not self._spawn(self._execute, cfg, plan, rec["id"]):
            return self.view(self.store.get(rec["id"]))
        return self.wait_status(rec["id"], TIER_A_WAIT_SECONDS)

    def _spawn(self, target: Callable[..., None], cfg: Config, plan: Plan, approval_id: str) -> bool:
        try:
            threading.Thread(target=target, args=(cfg, plan, approval_id), daemon=True).start()
        except RuntimeError as exc:
            self.store.finish(approval_id, st.FAILED, {"error": "could not start: " + type(exc).__name__})
            self.audit.write("execute_failed", id=approval_id, error=type(exc).__name__)
            return False
        return True

    def _notify(self, plan: Plan, rec: dict[str, Any], token: str) -> dict[str, Any]:
        queue, details = self._queue_line(rec), plan.brief or plan.details
        try:
            title = self.notifier.send(rec, token, details, plan.review,
                                       label=plan.label, says=plan.says, queue=queue)
        except (OSError, TooLongToShow) as exc:
            # The notification may have gone out even though sending reported an error (a reply that
            # never came). If the owner has decided it meanwhile, the record says what happened; "nothing
            # was done" is only true if this failure is what settled the request.
            settled_here = self.store.transition(rec["id"], st.PENDING, st.FAILED)
            self.audit.write("notify_failed", id=rec["id"], error=type(exc).__name__)
            current = self.view(self.store.get(rec["id"]))
            if not settled_here:
                return current
            say = ("That request is too long to show whole on your phone, so nothing was done."
                   if isinstance(exc, TooLongToShow) else
                   "I couldn't reach your phone for the approval, so nothing was done.")
            return {**current, "say": say}
        current = self.view(self.store.get(rec["id"]))
        if current.get("state") != st.PENDING:
            return current   # decided already, in the moment since it was sent
        # The caller cannot see the phone: it gets the same words, to tell the owner what to look for.
        # `phone` is what the notification shows: the words give way when the exact request would
        # not fit with them (notify.fitting_head), and then the phone shows none.
        shown = fitting_head(plan.says, queue, details, rec["tier"] == "C" or plan.review == REVIEW_PAGE)
        phone = {"title": title if isinstance(title, str) else plan.label,
                 "says": plan.says if shown else "",
                 "queue": queue if shown == plain.head(plan.says, queue) else ""}
        how = ("confirm it with your fingerprint" if rec["tier"] == "C" else "approve it there")
        said = f"What it does: {plan.says} {queue}" if plan.says else queue
        return {**current, "phone": phone,
                "say": f"I've sent it to your phone as \"{phone['title']}\". {said} Open it and {how} to run it."}

    def _queue_line(self, rec: dict[str, Any], whole: bool = False) -> str:
        """When it was sent, how long there is to answer and what else is waiting. `whole`, for the page:
        also which one of them this is, and when each was sent."""
        now = self.clock()
        try:
            waiting = [{**r, "sent": time.strftime("%H:%M:%S", time.localtime(r["created"]))}
                       for r in self.store.waiting(now)]
        except Exception:  # noqa: BLE001 (the request still goes out; only this line is lost)
            waiting = []
        sent = time.strftime("%H:%M:%S", time.localtime(rec["created"]))
        if whole:
            return plain.queue_line(sent, rec["id"], waiting, self._label_of)
        return f"Sent {sent}. {plain.answer_by(round(rec['expires'] - rec['created']))}" + plain.short_queue(waiting, rec["id"], self._label_of)

    def _label_of(self, rec: dict[str, Any]) -> str:
        """The label a waiting request was sent under, built again from its record."""
        full = self.store.get(rec["id"]) or {}
        try:
            plan = build_plan(self.load_config(), {"kind": full.get("kind"), "target": full.get("target"),
                                                    "command": full.get("command")})
            return plan.label or plan.target   # a label quotes its own values
        except Exception:  # noqa: BLE001 (settings changed since: name it by its action)
            return str(rec.get("target", "?"))

    def _refuse(self, requester: str, reason: str) -> dict[str, Any]:
        self._audit_rejection("refused", requester=requester[:40], reason=reason)
        return {"state": st.REFUSED, "say": f"I can't do that: {reason}."}

    def _audit_rejection(self, event: str, **fields: Any) -> None:
        """At most so many an hour, counted apart for the assistant and for the phone's side, so that
        neither can use up the lines that would show what the other one tried."""
        now, side = time.monotonic(), "phone" if "source" in fields else "client"
        with self._rejecting:
            recent = [t for t in self._rejections.get(side, []) if now - t < HOUR_SECONDS]
            count = len(recent)
            if count <= MAX_AUDITED_REJECTIONS_PER_HOUR:
                recent.append(now)
            self._rejections[side] = recent
        if count < MAX_AUDITED_REJECTIONS_PER_HOUR:
            self.audit.write(event, **fields)
        elif count == MAX_AUDITED_REJECTIONS_PER_HOUR:
            self.audit.write("audit_suppressed", reason="too many rejections this hour", where=side)

    # -- decisions from the phone ---------------------------------------------------

    def decide(self, approval_id: str, token: str, decision: str, source: str = "") -> dict[str, Any]:
        """`source` is the network address the decision arrived from, kept in the audit log."""
        if decision == "stop":
            return self._stop_window(approval_id, token, source)
        cfg, now = self.load_config(), self.clock()
        rec = self.store.get(approval_id)
        if rec is None or not rec["token_hash"] or not hmac.compare_digest(rec["token_hash"], token_hash(token)):
            self._audit_rejection("decision_rejected", id=approval_id[:64], reason="unknown request or wrong token",
                                  source=source)
            return {"ok": False, "reason": "unknown request or wrong token"}
        if decision == "deny":
            settled = self._settle(rec, st.DENIED, "denied", source)
            if not settled["ok"]:
                state = (self.store.get(approval_id) or rec)["state"]
                settled = {"ok": False, "state": state, "reason": f"this request is already {state}"}
            return settled
        if decision != "approve":
            return {"ok": False, "reason": "decision must be approve or deny"}
        if rec["state"] in APPROVED_ALREADY:
            return self._repeated(rec, source)
        if rec["tier"] == "C":
            return {"ok": False, "reason": "this one needs your fingerprint: open the link in the notification"}
        return self._approve(rec, cfg, now, via="tap", source=source)

    def _repeated(self, rec: dict[str, Any], source: str) -> dict[str, Any]:
        """A second Approve for a request that is approved already (a double tap before the
        notification cleared, or the same notification on a second device). The phone marks any
        answer but 2xx as failed, so an error here would read as "failed" although the first tap had
        started it. Nothing more happens: the request runs once. Recorded, never silent."""
        self._audit_rejection("decision_repeated", id=rec["id"], state=rec["state"], source=source)
        return {"ok": True, "state": rec["state"], "reason": "already approved"}

    def _approve(self, rec: dict[str, Any], cfg: Config, now: float, via: str, source: str = "") -> dict[str, Any]:
        approval_id, cfg = rec["id"], self.load_config()        # the ones in force now, not when the page was opened
        if rec["expires"] <= now:
            return self._came_to_nothing(rec, st.EXPIRED, "this request expired, nothing ran", source)
        if rec["policy"] != cfg.policy_version or transport_of(cfg) != self.transport:
            return self._came_to_nothing(rec, st.CANCELLED, "the settings changed since the request, nothing ran", source)
        if not self.store.transition(approval_id, st.PENDING, st.APPROVED, "AND expires>?", (now,)):
            current = self.store.get(approval_id)
            if current is not None and current["state"] in APPROVED_ALREADY:
                return self._repeated(current, source)   # a second tap that lost the race to the first
            state = (current or rec)["state"]
            return {"ok": False, "reason": f"this request is already {state}", "state": state}
        self.audit.write("approved", id=approval_id, canonical_hash=rec["canonical_hash"], via=via, source=source)
        try:
            plan = build_plan(cfg, {"kind": rec["kind"], "target": rec["target"], "command": rec["command"]})
        except Exception as exc:  # noqa: BLE001 (an approved record must never be left neither run nor settled)
            self.store.finish(approval_id, st.FAILED, {"error": "could not prepare it: " + type(exc).__name__})
            self.audit.write("execute_failed", id=approval_id, error=type(exc).__name__)
            return {"ok": False, "reason": "could not start it"}
        if not self._spawn(self._execute_approved, cfg, plan, approval_id):
            return {"ok": False, "reason": "could not start it"}
        return {"ok": True, "state": st.APPROVED}

    def _came_to_nothing(self, rec: dict[str, Any], state: str, reason: str, source: str) -> dict[str, Any]:
        """The answer to an approval that starts nothing. "Nothing ran" is only true if this is what
        settled the request; an earlier approval may have started it, with whatever came of that."""
        if self._settle(rec, state, reason, source)["ok"]:
            return {"ok": False, "state": state, "reason": reason}
        current = self.store.get(rec["id"]) or rec
        result = json.loads(current["result"]) if current["result"] else None
        return {"ok": False, "state": current["state"],
                "reason": "this was decided before. " + _say(current["state"], result, current["tier"])}

    # -- tier C: the fingerprint page -------------------------------------------------

    def _tier_c_record(self, approval_id: str, token: str, tier: str = "C",
                       source: str = "") -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        rec = self.store.get(approval_id)
        if rec is None or not rec["token_hash"] or not hmac.compare_digest(rec["token_hash"], token_hash(token)):
            self._audit_rejection("decision_rejected", id=approval_id[:64], reason="unknown request or wrong token",
                                  source=source)
            return None, {"ok": False, "reason": "unknown request or wrong token"}
        if rec["tier"] != tier:
            return None, {"ok": False, "reason": "this request is not approved on this page"}
        if rec["state"] == st.PENDING and rec["expires"] <= self.clock():
            self._settle(rec, st.EXPIRED, "expired", source)
            return None, {"ok": False, "reason": "this request expired"}
        if rec["state"] != st.PENDING:
            return None, {"ok": False, "reason": f"this request is already {rec['state']}", "state": rec["state"]}
        return rec, None

    @staticmethod
    def _purpose(rec: dict[str, Any]) -> str:
        """A passkey signature counts for this one request, as it was recorded."""
        return f"approve:{rec['id']}:{rec['canonical_hash']}"

    def review_details(self, approval_id: str, token: str, source: str = "") -> dict[str, Any]:
        """Everything a waiting one-tap request will do, for the page the owner reads before the tap."""
        return self.tier_c_details(approval_id, token, "B", source)

    def tier_c_details(self, approval_id: str, token: str, tier: str = "C", source: str = "") -> dict[str, Any]:
        rec, err = self._tier_c_record(approval_id, token, tier, source)
        if err:
            return err
        cfg, now = self.load_config(), self.clock()
        try:
            plan = build_plan(cfg, {"kind": rec["kind"], "target": rec["target"], "command": rec["command"]})
        except RequestError as exc:
            return {"ok": False, "reason": str(exc)}
        covered = plan.opens.actions if plan.opens else ()
        # The page shows the same plain words as the notification, and always the exact request. `texts` is what
        # the chat wrote, a second time and in ordinary type. It is a field of its own, so that the page can keep
        # it apart from its own words.
        return {"ok": True, "details": plan.details, "says": plan.says or plan.label or plan.target, "after": plan.after,
                "texts": [{"name": name, "text": text} for name, text in plan.texts], "usual": plan.usual,
                "covers": [cfg.actions[name].description or name for name in covered],
                "waiting": self._queue_line(rec, whole=True), "asked_ago": max(0, round(now - rec["created"])),
                "expires_in": max(0, round(rec["expires"] - now))}

    def outcome(self, approval_id: str) -> str:
        """What came of a request that was approved on a page just now, if that shows within a few seconds.
        Only its state: what it printed goes to the one who asked. The caller has checked the token."""
        try:
            return str(self.wait_status(approval_id, OUTCOME_WAIT_SECONDS)["state"])
        except Exception:  # noqa: BLE001 (it is approved all the same, and the page must not say otherwise)
            return st.APPROVED

    def tier_c_options(self, approval_id: str, token: str, source: str = "") -> dict[str, Any]:
        rec, err = self._tier_c_record(approval_id, token, source=source)
        if err:
            return err
        try:
            return {"ok": True, "options": self.passkeys.options_for(self._purpose(rec))}
        except ValueError as exc:
            return {"ok": False, "reason": str(exc)}

    def tier_c_confirm(self, approval_id: str, token: str, credential: Any, source: str = "") -> dict[str, Any]:
        rec, err = self._tier_c_record(approval_id, token, source=source)
        if err:
            return err
        if not isinstance(credential, dict):
            self._audit_rejection("decision_rejected", id=rec["id"], reason="not a passkey response", source=source)
            return {"ok": False, "reason": "not a passkey response"}
        try:
            self.passkeys.verify(self._purpose(rec), credential)
        except ValueError as exc:
            self._audit_rejection("decision_rejected", id=rec["id"], reason=str(exc), source=source)
            return {"ok": False, "reason": str(exc)}
        return self._approve(rec, self.load_config(), self.clock(), via="fingerprint", source=source)

    def _settle(self, rec: dict[str, Any], state: str, reason: str, source: str = "") -> dict[str, Any]:
        moved = self.store.transition(rec["id"], st.PENDING, state)
        if moved:
            self.audit.write(state, id=rec["id"], reason=reason, source=source)
        else:
            self._audit_rejection("decision_rejected", id=rec["id"], reason="already decided", source=source)
        return {"ok": moved, "state": state if moved else rec["state"], "reason": reason}

    def _execute_approved(self, cfg: Config, plan: Plan, approval_id: str) -> None:
        if not self.store.transition(approval_id, st.APPROVED, st.RUNNING):
            return
        try:
            same = self.load_config().policy_version == cfg.policy_version
        except Exception:  # noqa: BLE001 (a settings file that can't be read allows nothing)
            same = False
        if not same:
            self.store.finish(approval_id, st.CANCELLED, {"reason": "the settings changed before this could run"})
            self._safe_audit("cancelled", id=approval_id, reason="settings changed before it ran")
            return
        self._execute(cfg, plan, approval_id)

    def _execute(self, cfg: Config, plan: Plan, approval_id: str) -> None:
        if self.stop_flag.exists():
            self.store.finish(approval_id, st.REFUSED, {"reason": "the kill switch is on"})
            self.audit.write("refused", id=approval_id, reason="stop flag")
            self._open_windows(cfg)  # the kill switch closes every window
            return
        if plan.opens is not None:
            self._open_window(cfg, plan, approval_id)
            return
        if plan.window_id and not self._window_still_open(plan.window_id):
            # the owner pressed Stop, or the window ended, or the settings changed since it was let in.
            self.store.finish(approval_id, st.CANCELLED, {"reason": "the window was closed before this could run"})
            self.audit.write("cancelled", id=approval_id, reason="window closed before it ran", window=plan.window_id)
            return
        try:
            result = self.runner.run(plan.argv, cfg.timeout_seconds, cfg.output_cap, plan.stdin)
        except LaunchFailed as exc:  # the program could not be started, so nothing ran
            self.store.finish(approval_id, st.FAILED, {"error": type(exc).__name__})
            self.audit.write("execute_failed", id=approval_id, error=type(exc).__name__)
            return
        except Exception as exc:  # noqa: BLE001 (it may have run; the record is settled as "outcome unknown")
            self._outcome_unknown(approval_id, exc)
            return
        try:
            # Out of time or a lost connection: something may have run, or may still be running there.
            state = st.INTERRUPTED if result.unknown else st.DONE if result.exit_code == 0 else st.FAILED
            self.store.finish(approval_id, state, dataclasses.asdict(result))
        except Exception as exc:  # noqa: BLE001 (it did run; only the result could not be kept)
            self._outcome_unknown(approval_id, exc)
            return
        self.audit.write("executed", id=approval_id, exit_code=result.exit_code, seconds=result.seconds)

    def _outcome_unknown(self, approval_id: str, exc: Exception) -> None:
        """Something went wrong after the command may have started: say so, never "it did not run"."""
        self.audit.write("outcome_unknown", id=approval_id, error=type(exc).__name__)
        try:
            self.store.finish(approval_id, st.INTERRUPTED,
                              {"reason": "the broker hit an error after starting this; it may have run"})
        except Exception:  # noqa: BLE001 (the audit line above is then the only record; restart marks it interrupted)
            pass

    # -- passkey enrolment (link made by voice-passkey, opened on the phone) ---------

    @staticmethod
    def _enrol_purpose(token: str) -> str:
        """What an existing passkey signs to let a further one in: this one enrolment link."""
        return f"enrol:{token_hash(token)}"

    def enrol_options(self, token: str) -> dict[str, Any]:
        if not self.passkeys:
            return {"ok": False, "reason": "fingerprint approval isn't configured"}
        try:
            out = {"ok": True, "options": self.passkeys.enrolment_options(token)}  # refuses a dead link first
            if self.passkeys.registered():
                # The link alone (it travels through ntfy) adds only the first passkey. A further
                # one also needs a fingerprint with a passkey that is already registered.
                out["confirm"] = self.passkeys.options_for(self._enrol_purpose(token))
            return out
        except ValueError as exc:
            return {"ok": False, "reason": str(exc)}

    def enrol_finish(self, token: str, credential: Any, existing: Any = None, source: str = "") -> dict[str, Any]:
        if not self.passkeys or not isinstance(credential, dict):
            return {"ok": False, "reason": "not a passkey response"}
        try:
            # One enrolment at a time, and the store itself refuses an unconfirmed key unless it is
            # the first: two links used at the same moment cannot both count as "the first passkey".
            with self._enrolling:
                confirmed = False
                if self.passkeys.registered():
                    if not isinstance(existing, dict):
                        raise ValueError("Adding a further passkey needs a confirmation with one you already have. "
                                         "If that one is lost, use the owner recovery procedure.")
                    self.passkeys.verify(self._enrol_purpose(token), existing)
                    confirmed = True
                key_id = self.passkeys.enrol(token, credential, only_if_first=not confirmed)
        except ValueError as exc:
            self._audit_rejection("enrolment_rejected", reason=str(exc), source=source)
            return {"ok": False, "reason": str(exc)}
        self.audit.write("passkey_added", credential=key_id, source=source)
        try:
            self.notifier.notice("A passkey was added for voice approvals",
                                 f"Passkey {str(key_id)[:12]} can now confirm fingerprint requests. If this was "
                                 "not you, stop the broker immediately and check the enrolled devices.")
        except OSError as exc:
            self.audit.write("notify_failed", about="passkey_added", error=type(exc).__name__)
        return {"ok": True}

    # -- reading back ---------------------------------------------------------------

    def wait_status(self, approval_id: str, wait: float) -> dict[str, Any]:
        deadline = time.monotonic() + max(0.0, min(wait, MAX_WAIT_SECONDS))
        while True:
            rec = self.store.by_any_key(approval_id)
            if rec is None:
                return {"state": "unknown", "say": "I don't know that request."}
            if rec["state"] == st.PENDING and rec["expires"] <= self.clock():
                self.store.transition(rec["id"], st.PENDING, st.EXPIRED)
                rec = self.store.get(rec["id"])
            if rec["state"] in SETTLED or time.monotonic() >= deadline:
                return self.view(rec)
            time.sleep(WAIT_STEP_SECONDS)

    def view(self, rec: dict[str, Any] | None) -> dict[str, Any]:
        if rec is None:
            return {"state": "unknown"}
        result = json.loads(rec["result"]) if rec["result"] else None
        out = {k: rec[k] for k in ("id", "state", "kind", "target", "tier", "command")}
        out["expires_in"] = max(0, round(rec["expires"] - self.clock()))
        if result is not None:
            out["result"] = result
        return {**out, "say": _say(rec["state"], result, rec["tier"])}

    def catalogue(self) -> dict[str, Any]:
        cfg = self.load_config()
        return {
            "actions": [{"name": a.name, "tier": a.tier, "description": a.description, "host": a.host,
                         **({"params": dict(a.params)} if a.params else {})}
                        for a in cfg.actions.values()],
            "free": [{"kind": f.kind, "host": f.host, "tier": f.tier} for f in cfg.free.values()],
        }


def _say(state: str, result: dict[str, Any] | None, tier: str = "B") -> str:
    if state == st.PENDING and tier == "C":
        return "I've sent it to your phone. Open it and confirm with your fingerprint to run it."
    if state == st.PENDING:
        return "I've sent it to your phone. Approve it there to run it."
    if state in (st.APPROVED, st.RUNNING):
        return "It's running; ask me to check it in a moment."
    if state == st.DONE:
        return "Done. It finished without errors."
    if state == st.FAILED:
        code = result.get("exit_code") if result else None
        return f"It ran but failed (exit code {code})." if code is not None else "It failed before running."
    reasons = {st.DENIED: "You denied it.", st.EXPIRED: "The approval expired, so it didn't run.",
               st.CANCELLED: "It was cancelled before it ran, so it was not done.", st.REFUSED: "It was refused and didn't run.",
               st.INTERRUPTED: "It was interrupted; I can't tell whether it ran or finished. Check before trying again."}
    return reasons.get(state, f"Its state is {state}.")
