"""Local desktop and optional SSH worker for Hermes and Codex. The broker supplies approved targets.

One file on purpose: the SSH setup copies it to a worker account and runs it with `python -I`, where
a neighbouring module could not be imported.

A turn is one approved task for one agent. A detached worker process supervises it and holds a lock
for as long as it lives, so that a worker that vanished can be told from one that is busy. Stopping a
turn means every program it started, and it only counts as stopped once none of them is left."""

from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import sqlite3
import subprocess as sp
import sys
import threading
import time
import uuid

HERE = Path(__file__).resolve().parent
STATE = Path.home() / ".local/state/voice-broker/managed"
REPO = Path.home() / "workspace"
TOOLS = {}
OPTIONS = {}


def configure(root, repo, tools, prefs=None):
    global STATE, REPO, TOOLS, OPTIONS
    OPTIONS = {k: v for k, v in (prefs or {}).items() if k in {"history", "codexModel", "hermesModel", "effort"}}
    STATE, REPO, TOOLS = root / "managed", repo, tools


NAME = re.compile("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,39}")
DEADLINE = 3600
MAX_SESSIONS = 40
PAGE_CHARS = 1900
LAUNCH_GRACE_SECONDS = 20  # a new worker has this long to take its lock before it counts as lost
STOP_GRACE_SECONDS = 3.0  # between asking a turn's programs to stop and killing them
STOP_LIMIT_SECONDS = 10.0  # then say that the stop could not be confirmed
POLL_SECONDS = 0.5
MAX_EVENT_BYTES = 1024 * 1024  # one line of agent output; a longer one is skipped, not stored
MAX_STREAM_BYTES = 64 * 1024 * 1024  # all output of one turn; beyond it the turn is stopped
MAX_ANSWER_CHARS = 200_000
CUT = "\n[cut here: the answer was longer than the worker keeps]"
# Every program of a turn inherits this variable, so it can be found again after its worker is gone.
MARK = "VOICE_BROKER_TURN"

# What a session's status can say. BUSY means a worker is responsible for it right now.
BUSY = ("starting", "running", "stopping", "ending")
FINISHED = "idle"
NOT_STARTED = "not-started"  # the worker never began, so nothing ran
LOST = "lost"  # the worker vanished during the turn: what it did is unknown
UNVERIFIED = "stop-unverified"  # a stop was carried out but could not be confirmed

# Noted before a turn's agent is started, until its real process is known. A turn with nothing noted
# never got that far, so there is nothing to stop.
CLAIMED = "claimed"

# True only in a worker process on Linux that programs come back to when they detach. Without it, or
# after the first worker of a turn was lost, a stop can be carried out but not confirmed.
SUPERVISOR = False


def database():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if STATE.resolve() != STATE or (
        os.name != "nt"
        and (STATE.stat().st_uid != os.getuid() or STATE.stat().st_mode & 0o077)
    ):
        raise ValueError
    db = sqlite3.connect(STATE / "sessions.db")
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sessions (
          gen TEXT PRIMARY KEY, agent TEXT, name TEXT COLLATE NOCASE, folder TEXT,
          thread TEXT DEFAULT '-', turn TEXT, status TEXT, started REAL, launched REAL, process TEXT,
          clear INTEGER, UNIQUE(agent,name));
        CREATE TABLE IF NOT EXISTS history (
          gen TEXT, turn TEXT PRIMARY KEY, question TEXT, answer TEXT, outcome TEXT);
    """)
    for table, column in (("sessions", "launched REAL"), ("sessions", "process TEXT"),
                          ("sessions", "clear INTEGER"), ("history", "outcome TEXT")):
        if column.split()[0] not in {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}:
            try:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass  # another process added it at the same moment
    return db


# -- which worker is alive -----------------------------------------------------------------------


@contextmanager
def lease(turn):
    """Held by a turn's worker for its whole life. The operating system lets go of it when the
    process ends, however it ends, so there is no process number or clock to trust."""
    with closing(sqlite3.connect(lock_file(turn), timeout=5)) as db:
        try:
            db.execute("BEGIN EXCLUSIVE")
        except sqlite3.DatabaseError:
            yield False
            return
        yield True


def lock_file(turn, state=None):
    return (state or STATE) / f"turn-{turn}.lock"


def leased(turn, state=None):
    """Whether a worker is alive for this turn. None if its lock can't be read, which proves nothing."""
    path = lock_file(turn, state)
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(path, timeout=0)) as db:
            db.execute("BEGIN EXCLUSIVE")
        return False
    except sqlite3.DatabaseError as exc:
        return True if exc.sqlite_errorcode & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) else None


def drop_locks(db):
    """Remove the lock files of turns that no worker will be started for again. Never done by a
    worker: another one could just have taken the same file."""
    current = {f"turn-{r['turn']}.lock" for r in db.execute("SELECT turn FROM sessions")}
    for path in STATE.glob("turn-*.lock"):
        if path.name not in current and leased(path.stem.removeprefix("turn-")) is False:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass  # an unheld lock file means nothing


def vanished(s, state=None):
    """A session that claims to be busy although no worker is responsible for it (any more)."""
    if s["status"] not in BUSY:
        return False
    since = time.time() - (s["launched"] or 0)
    if s["status"] != "running" and 0 <= since < LAUNCH_GRACE_SECONDS:
        return False
    return leased(s["turn"], state) is False


def reconcile(db):
    """Settle what lost workers left behind. Nothing is started again: only the owner decides that."""
    for s in db.execute("SELECT * FROM sessions").fetchall():
        if vanished(s):
            outcome = NOT_STARTED if s["status"] == "starting" else LOST
            db.execute("UPDATE sessions SET status=? WHERE gen=?", (outcome, s["gen"]))
            db.execute("UPDATE history SET outcome=? WHERE turn=?", (outcome, s["turn"]))


def overview(state):
    """The sessions as the settings page shows them. Reads only; the next command settles them."""
    path = state / "sessions.db"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute("SELECT * FROM sessions ORDER BY started DESC LIMIT 50")]
    return [
        {
            "agent": s["agent"],
            "name": s["name"],
            "status": LOST if vanished({"launched": 0, **s}, state) else s["status"],
        }
        for s in rows
    ]


def working(state):
    """Whether a turn runs there or is about to. What can't be read counts as one."""
    try:
        state.stat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    try:
        locks = [name for name in os.listdir(state) if name.startswith("turn-") and name.endswith(".lock")]
        if any(leased(name[len("turn-"):-len(".lock")], state) is not False for name in locks):
            return True
        if not (state / "sessions.db").exists():
            return False
        with closing(sqlite3.connect((state / "sessions.db").as_uri() + "?mode=ro", uri=True, timeout=.5)) as db:
            db.row_factory = sqlite3.Row
            rows = [dict(row) for row in db.execute("SELECT * FROM sessions")]
        return any(s["status"] in BUSY and not vanished({"launched": 0, **s}, state) for s in rows)
    except (OSError, sqlite3.Error):
        return True


# -- a turn's programs ---------------------------------------------------------------------------


def processes():
    """Every running process this account can see: pid -> (parent, session, when it was born)."""
    table = {}
    if sys.platform == "linux":
        for entry in os.listdir("/proc"):
            if entry.isdigit():
                try:
                    fields = Path("/proc", entry, "stat").read_text(errors="replace").rsplit(")", 1)[1].split()
                except OSError:
                    continue  # it ended while we looked
                if fields[0] not in "ZX":
                    table[int(entry)] = (int(fields[1]), int(fields[3]), fields[19])
    elif os.name == "posix":
        listing = sp.run(["/bin/ps", "-axo", "pid=,ppid=,stat=,lstart="], capture_output=True, text=True,
                         timeout=10, env={"LC_ALL": "C"})
        for row in listing.stdout.splitlines():
            pid, parent, state, born = row.split(None, 3)
            if not state.startswith("Z"):
                table[int(pid)] = (int(parent), 0, born)
    return table


def boot():
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return "-"


def identity(pid):
    """A process so that another one with the same number is never taken for it, also after a reboot."""
    found = processes().get(pid)
    return f"{pid}|{boot()}|{found[2]}" if found else None


def marked(pid, turn):
    try:
        return f"{MARK}={turn}".encode() in Path("/proc", str(pid), "environ").read_bytes().split(b"\0")
    except OSError:
        return False


def members(turn, process, held=False):
    """The turn's running programs: pid -> when it was born. Found by descent from the agent, by coming
    back to this worker as an orphan, and on Linux by the inherited mark.

    `process` is the agent's identity, checked at every look. `held` says that this worker has not
    collected the agent's exit yet: until then nobody else can get its number, so its session counts too."""
    table = processes()
    found = set()
    if process and process != CLAIMED:
        number, booted, born = process.split("|", 2)
        root = int(number)
        if held:
            found = {pid for pid, (_, session, _) in table.items() if root in (pid, session)}
        elif root in table and table[root][2] == born and booted == boot():
            found = {root}
    roots = {os.getpid()} if SUPERVISOR else set()
    while True:
        more = {pid for pid, (parent, _, _) in table.items() if parent in found | roots} - found
        if not more:
            break
        found |= more
    if sys.platform == "linux":
        found |= {pid for pid in table.keys() - found if marked(pid, turn)}
    found.discard(os.getpid())
    return {pid: table[pid][2] for pid in found}


def send(pid, born, sig):
    """Signal this very process, never a newer one that got its number."""
    try:
        if sys.platform == "linux":
            fd = os.pidfd_open(pid)
            try:
                if processes().get(pid, (0, 0, None))[2] == born:
                    signal.pidfd_send_signal(fd, sig)
            finally:
                os.close(fd)
        elif processes().get(pid, (0, 0, None))[2] == born:
            os.kill(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass  # gone, or not ours to stop: the next look tells


def stop_programs(turn, process, held=False):
    """Stop everything the turn started. True once nothing is left, False if something is, None if
    nothing is visible but something could have been missed. Asks first, then kills, in bounded time."""
    if os.name == "nt":
        if held:
            taskkill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
            sp.run([str(taskkill), "/PID", process.split("|", 1)[0], "/T", "/F"], capture_output=True, timeout=10)
        return None
    begun, asked, clear = time.monotonic(), set(), 0
    while True:
        left = members(turn, process, held)
        spent = time.monotonic() - begun
        if not left:
            clear += 1
            if clear == 2:  # one look can miss a program that was being started
                return True if held and SUPERVISOR else None
        elif spent > STOP_LIMIT_SECONDS:
            return False
        else:
            clear = 0
            for pid, born in left.items():
                if spent > STOP_GRACE_SECONDS:
                    send(pid, born, signal.SIGKILL)
                elif pid not in asked:
                    asked.add(pid)
                    send(pid, born, signal.SIGTERM)
        time.sleep(0.05)


def survivors(s):
    """Programs of a turn that nobody supervises any more, as far as this system shows them."""
    return bool(members(s["turn"], s["process"])) if sys.platform == "linux" else False


def adopt_orphans():
    """Linux: a program that detaches from the agent becomes this worker's child instead of init's."""
    if sys.platform != "linux":
        return False
    import ctypes

    PR_SET_CHILD_SUBREAPER = 36
    return ctypes.CDLL(None, use_errno=True).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) == 0


# -- commands from the broker --------------------------------------------------------------------


def line(s):
    return f"{s['agent']} {s['gen']} {s['thread']} | {s['name']} | {s['folder']}"


def desktop_environment():
    # Allow native runtime discovery and the signed-in user's CLI login. Never forward a
    # shell's API keys, Python startup overrides, provider URLs or arbitrary tool options.
    keep = {
        "HOME", "USER", "LOGNAME", "PATH", "SHELL", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR",
        "TMP", "TEMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMDRIVE", "SYSTEMROOT",
        "PROGRAMDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "WINDIR", "PATHEXT", "COMSPEC",
        "USERNAME", "USERDOMAIN", "HOMEDRIVE", "HOMEPATH", "VOLTA_HOME", "XDG_RUNTIME_DIR",
    }
    return {k: v for k, v in os.environ.items() if k.upper() in keep}


def launch(turn):
    command = [sys.executable, "-IB", str(Path(__file__).resolve()), "worker", turn]
    if TOOLS:
        command.extend((str(STATE.parent), str(REPO), json.dumps(TOOLS), json.dumps(OPTIONS)))
    sp.Popen(
        command,
        env=desktop_environment() if TOOLS else None,
        cwd=Path.home(),
        stdin=sp.DEVNULL,
        stdout=sp.DEVNULL,
        stderr=sp.DEVNULL,
        start_new_session=os.name != "nt",
        creationflags=(sp.CREATE_NEW_PROCESS_GROUP | sp.CREATE_NO_WINDOW)
        if os.name == "nt"
        else 0,
    )


def answer_page(db, s, page):
    """The last turn's answer. An older one is only shown as what it is: an older one."""
    status = s["status"]
    count = db.execute("SELECT count(*) FROM history WHERE gen=?", (s["gen"],)).fetchone()[0]
    found = db.execute(
        "SELECT rowid, length(answer) AS size FROM history WHERE gen=? AND answer<>'' ORDER BY rowid DESC LIMIT 1",
        (s["gen"],),
    ).fetchone()
    if found is None:
        return f"[turn {count}, {status}] No answer."
    parts = -(-found["size"] // PAGE_CHARS)
    if page >= parts:
        return f"[turn {count}, {status}] No such part. The answer has {parts}."
    n = db.execute(
        "SELECT count(*) FROM history WHERE gen=? AND rowid<=?", (s["gen"], found["rowid"])
    ).fetchone()[0]
    head = f"[turn {count}, {status}, part {page + 1} of {parts}]"
    if n != count:
        head = f"[turn {count}, {status}, has NO answer. Below is the OLDER answer of turn {n}, part {page + 1} of {parts}]"
    return head + "\n" + stored(db, "answer", found["rowid"], page * PAGE_CHARS, (page + 1) * PAGE_CHARS)


def stored(db, column, rowid, start, stop):
    """Characters start to stop of one stored text, without loading the rest into memory here."""
    row = db.execute(
        f"SELECT substr({column},?,?) FROM history WHERE rowid=?", (start + 1, stop - start, rowid)
    )
    return row.fetchone()[0]


def transcript_page(db, s, page):
    """Pages count from the end. Only the asked page is read into memory, however long the history is."""
    first, last = page * PAGE_CHARS, (page + 1) * PAGE_CHARS  # distance from the end
    passed, shown = 0, []
    for h in db.execute(
        "SELECT rowid, outcome, length(question) AS q, coalesce(length(answer),0) AS a "
        "FROM history WHERE gen=? ORDER BY rowid DESC",
        (s["gen"],),
    ):
        pieces = [("Asked: ", 7), ("question", h["q"]), (said := f"\n{s['agent']}: ", len(said))]
        none = f"(no answer, {h['outcome'] or s['status']})"
        pieces.append(("answer", h["a"]) if h["a"] else (none, len(none)))
        if h["a"] and h["outcome"] not in (None, FINISHED):
            pieces.append((note := f"\n({h['outcome']})", len(note)))
        if passed:
            pieces.append(("\n", 1))
        for text, size in reversed(pieces):
            start, stop = max(0, size - (last - passed)), size - max(0, first - passed)
            if start < stop:
                column = text in ("question", "answer")
                shown.append(stored(db, text, h["rowid"], start, stop) if column else text[start:stop])
            passed += size
        if passed >= last:
            break
    return "".join(reversed(shown)) or "No such part."


def queue(db, s, status):
    """Hand the session to a new worker, which acts on `status`."""
    db.execute(
        "UPDATE sessions SET status=?, launched=? WHERE gen=?", (status, time.time(), s["gen"])
    )
    launch(s["turn"])


def interrupt(db, s):
    if s["status"] in BUSY:
        if s["status"] != "ending":
            db.execute("UPDATE sessions SET status='stopping' WHERE gen=?", (s["gen"],))
        return "Stop requested, not confirmed yet. The session list says interrupted once everything it started has stopped."
    if survivors(s):
        queue(db, s, "stopping")
        return "Its worker was gone but programs of the turn still run. Stop requested. Look at the session list."
    if s["status"] == LOST:
        db.execute("UPDATE sessions SET status=? WHERE gen=?", (UNVERIFIED, s["gen"]))
        db.execute("UPDATE history SET outcome=? WHERE turn=?", (f"{LOST}, {UNVERIFIED}", s["turn"]))
        return "Nothing of it is visible any more, but its worker was lost, so that is not certain. Check what it did."
    return "No active turn."


def end(db, s):
    # What the owner chose for the transcript when ending it counts, not what an older worker was told.
    clear = OPTIONS.get("history") == "clear-on-end"
    db.execute("UPDATE sessions SET clear=? WHERE gen=?", (clear, s["gen"]))
    if s["status"] in BUSY:
        db.execute("UPDATE sessions SET status='ending' WHERE gen=?", (s["gen"],))
        return "Stop requested, not confirmed yet. The session leaves the list once everything it started has stopped."
    if survivors(s):
        queue(db, s, "ending")
        return "Programs of its last turn still run. Stop requested. Look at the session list, then end it again."
    forget(db, s, clear)
    unsure = "Its last turn could not be confirmed as stopped, so check the folder. " if s["status"] in (LOST, UNVERIFIED) else ""
    return "Tracking ended. " + unsure + ("Worker transcript cleared." if clear else "The transcript is retained.")


def forget(db, s, clear):
    db.execute("DELETE FROM sessions WHERE gen=?", (s["gen"],))
    if clear:
        db.execute("DELETE FROM history WHERE gen=?", (s["gen"],))


ARGUMENTS = {"list": 0, "start": 3, "resolve": 2, "message": 2, "answer": 2, "transcript": 2, "interrupt": 1, "end": 1}


def dispatch(db, argv, validate):
    agent, cmd = argv[0].split("-", 1)
    args = argv[1:]
    if agent not in ("codex", "hermes") or len(args) != ARGUMENTS.get(cmd):
        raise ValueError
    with db:
        db.execute("BEGIN IMMEDIATE")
        reconcile(db)
        rows = db.execute(
            "SELECT * FROM sessions WHERE agent=? ORDER BY started DESC", (agent,)
        ).fetchall()
        if cmd == "list":
            return "\n".join(map(listed, rows)) or "No managed sessions."
        if cmd == "start":
            folder, name, text = args
            if len(rows) >= MAX_SESSIONS or not NAME.fullmatch(name):
                raise ValueError
            gen = secrets.token_hex(8)
            db.execute(
                "INSERT INTO sessions(gen,agent,name,folder) VALUES(?,?,?,?)",
                (gen, agent, name, folder),
            )
        else:
            s = find(rows, args[0], exact=cmd in ("end", "message", "interrupt") or "|" in args[0])   # an approved read names the line, too
            name, folder, gen = s["name"], s["folder"], s["gen"]
            # an unsupervised program could still be changing files under a follow-up
            occupied = s["status"] in BUSY or (cmd in ("resolve", "message") and survivors(s))
            if cmd == "resolve":
                if args[1] in ("end", "interrupt", "read") or (args[1] == "message" and not occupied):
                    return line(s)
                raise ValueError
            if cmd == "end":
                return end(db, s)
            if cmd == "interrupt":
                return interrupt(db, s)
            if cmd in ("answer", "transcript"):
                if not re.fullmatch("[1-9][0-9]{0,5}", args[1]):
                    raise ValueError
                show = answer_page if cmd == "answer" else transcript_page
                return show(db, s, int(args[1]) - 1)
            if occupied:
                raise ValueError
            text = args[1]
        if (
            not text.strip()
            or len(text) > 20000
            or "|" in folder
            or not folder.isprintable()
            or len(folder) > 400
            or validate(folder) != Path(folder)
        ):
            raise ValueError
        turn, now = uuid.uuid4().hex, time.time()
        db.execute(
            "INSERT INTO history(gen,turn,question) VALUES(?,?,?)", (gen, turn, text)
        )
        db.execute(
            "UPDATE sessions SET turn=?, status='starting', started=?, launched=?, process=NULL WHERE gen=?",
            (turn, now, now, gen),
        )
        drop_locks(db)
        launch(turn)
    return f"Queued {agent} turn for {name}. Check sessions for progress."


def listed(s):
    status = s["status"]
    if status in (LOST, UNVERIFIED) and survivors(s):
        status += " (programs still running, interrupt it)"
    elif status in BUSY and leased(s["turn"]) is None:
        status += " (its worker's lock can't be read)"
    return f"{s['name']} [{s['gen'][-8:]}] {status} {s['folder']}"


def find(rows, key, exact):
    """One session, by the line the owner approved (exact) or by its name or id. A first turn that
    finished in the meantime has got its thread since; the generation still makes it the same session."""
    matches = [
        r
        for r in rows
        if (
            key in (line(r), line({**dict(r), "thread": "-"}))
            if exact
            else key.lower() in (r["name"].lower(), r["gen"][-8:], r["gen"])
        )
    ]
    if len(matches) != 1:
        raise ValueError
    return matches[0]


def hermes_command():
    launcher = TOOLS.get("hermes") or (
        shutil.which("hermes")
        if os.name == "nt"
        else str(Path.home() / ".local/bin/hermes")
    )
    if not launcher or not Path(launcher).is_file() or not os.access(launcher, os.X_OK):
        raise ValueError("Check the installed Hermes launcher")
    runtime = json.loads(
        sp.check_output([launcher, "--print-runtime-command"], timeout=10)
    )
    if runtime[1:3] != ["-I", "-c"] or "import hermes_bootstrap;" not in runtime[3]:
        raise ValueError
    init = runtime[3].split("import hermes_bootstrap;", 1)[0]
    return [
        runtime[0],
        "-IB",
        "-c",
        init
        + "import hermes_bootstrap; runpy.run_path(sys.argv[1],run_name='__main__')",
        str(HERE / "hermes_turn.py"),
    ]


def codex_command(thread, folder):
    exe = TOOLS.get("codex") or shutil.which("codex")
    if not exe:
        raise ValueError
    prefix = [exe]
    if os.name == "nt" and not exe.lower().endswith(".exe"):
        raise ValueError("Select the native codex.exe, not a command script")
    off = (
        "apps",
        "plugins",
        "remote_plugin",
        "plugin_sharing",
        "in_app_local_automation",
        "computer_use",
        "browser_use",
        "browser_use_external",
        "browser_use_full_cdp_access",
        "hooks",
    )
    held = [
        "--json",
        "--ignore-rules",
        "--ignore-user-config",
        *(part for key in off for part in ("--disable", key)),
        # Codex sends usage reports unless told otherwise, and --ignore-user-config drops the owner's own "no".
        "-c",
        "analytics.enabled=false",
        "-c",
        'sandbox_mode="workspace-write"',
        "-c",
        'approval_policy="never"',
        "-c",
        "sandbox_workspace_write.network_access=false",
        "-c",
        "sandbox_workspace_write.writable_roots=[]",
    ]
    if os.name == "nt":
        held.extend(["-c", 'windows.sandbox="unelevated"'])
    if OPTIONS.get("codexModel"):
        held.extend(["--model", OPTIONS["codexModel"]])
    if OPTIONS.get("effort", "default") != "default":
        held.extend(["-c", 'model_reasoning_effort="' + OPTIONS["effort"] + '"'])
    if thread == "-":
        return [
            *prefix,
            "exec",
            *held,
            "--sandbox",
            "workspace-write",
            "-C",
            folder,
            "-",
        ]
    return [*prefix, "exec", "resume", *held, str(uuid.UUID(thread)), "-"]


class Output:
    """Reads an agent's output as it arrives and keeps only what the turn needs, whatever it prints."""

    def __init__(self, hermes):
        self.hermes = hermes
        self.thread = self.answer = None
        self.over = self.broken = self.missed = False

    def read(self, stream):
        line, skipping, total = bytearray(), False, 0
        while chunk := stream.read1(65536):
            total += len(chunk)
            if total > MAX_STREAM_BYTES:
                self.over = True
                return
            *ended, rest = chunk.split(b"\n")
            for part in ended:
                if not skipping and len(line) + len(part) <= MAX_EVENT_BYTES:
                    self.event(bytes(line + part))
                elif not skipping:
                    self.skipped()
                line, skipping = bytearray(), False
            if skipping:
                continue
            line += rest
            if len(line) > MAX_EVENT_BYTES:
                self.skipped()
                line, skipping = bytearray(), True
        if line and not skipping:
            self.event(bytes(line))

    def skipped(self):
        """Too long to keep, so nobody knows what it said. It could have been the answer: an earlier
        message must not stand in for it. A later one counts again."""
        self.answer, self.missed = None, True

    def event(self, raw):
        if not raw.strip():
            return
        try:
            if self.hermes:
                self.answer = tidy(json.loads(raw))
                return
            event = json.loads(raw)
            if event["type"] == "thread.started":
                self.thread = str(uuid.UUID(event["thread_id"]))
            elif event["type"] == "item.completed" and event["item"]["type"] == "agent_message":
                self.answer = tidy(event["item"]["text"])
        except (ValueError, KeyError, TypeError, AttributeError):
            self.broken = True


def tidy(answer):
    if not isinstance(answer, str):
        raise ValueError
    answer = answer.encode("utf-8", "replace").decode().replace("\0", "")
    return answer if len(answer) <= MAX_ANSWER_CHARS else answer[:MAX_ANSWER_CHARS] + CUT


def feed(pipe, data):
    try:
        with pipe:
            pipe.write(data)
    except (OSError, ValueError):
        pass  # the agent ended or was stopped before it had read everything


def prepare(db, s):
    """The agent's command and what it gets to read."""
    rows = db.execute(
        "SELECT * FROM history WHERE gen=? ORDER BY rowid DESC LIMIT 20", (s["gen"],)
    ).fetchall()
    text = rows[0]["question"]
    if s["agent"] != "hermes":
        return codex_command(s["thread"], s["folder"]), text
    history = [
        dict(role=role, content=h[field])
        for h in reversed(rows[1:])
        if h["answer"]
        for role, field in [("user", "question"), ("assistant", "answer")]
    ]
    job = dict(text=text, history=history, folder=s["folder"], model=OPTIONS.get("hermesModel"))
    return hermes_command(), json.dumps(job)


def exited(proc):
    """Whether the agent has ended, without collecting its exit: as long as that is open, the system
    gives its number to nobody else, and what it left behind can still be found by it."""
    if hasattr(os, "waitid"):
        return os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None
    return proc.poll() is not None


def execute(db, s):
    """Run the turn. Answers (outcome, what stop_programs found out about everything it started)."""
    turn, folder = s["turn"], s["folder"]
    validate_folder(folder, s["agent"])
    argv, text = prepare(db, s)

    def wanted():
        return db.execute(
            "SELECT 1 FROM sessions WHERE turn=? AND status='running'", (turn,)
        ).fetchone()

    if not wanted():
        return "interrupted", True
    env = {**desktop_environment(), "VOICE_WORKER_GIT": TOOLS["git"]} if TOOLS else dict(os.environ)
    deadline = time.monotonic() + DEADLINE
    hermes = s["agent"] == "hermes"
    proc = sp.Popen(
        argv,
        cwd=Path.home() if hermes else folder,
        env={**env, MARK: turn},
        stdin=sp.PIPE,
        stdout=sp.PIPE,
        stderr=sp.DEVNULL,
        start_new_session=os.name != "nt",
    )
    process, out, stopped, known = identity(proc.pid) or f"{proc.pid}|{boot()}|-", Output(hermes), None, False
    reader = threading.Thread(target=out.read, args=(proc.stdout,), daemon=True)
    try:
        with db:
            db.execute("UPDATE sessions SET process=? WHERE turn=?", (process, turn))
        reader.start()
        threading.Thread(target=feed, args=(proc.stdin, text.encode()), daemon=True).start()
        while not exited(proc) and not stopped:
            if not wanted():
                stopped = "interrupted"
            elif time.monotonic() >= deadline:
                stopped = "timed-out"
            elif out.over:
                stopped = "output-limit"
            else:
                look_again = time.monotonic() + POLL_SECONDS
                while not exited(proc) and time.monotonic() < look_again:
                    time.sleep(0.05)
    finally:
        # Also after an ordinary end: nothing of a turn should run on once the turn is over.
        known = stop_programs(turn, process, held=proc.returncode is None)
        if not exited(proc):
            proc.kill()
        try:
            proc.wait(5)
        except sp.TimeoutExpired:
            known = False  # it can't be ended, for example while it hangs in the disk system
    reader.join(5)
    if stopped is None and (out.over or (out.missed and not out.answer)):
        stopped = "output-limit"
    if out.thread:
        if s["thread"] not in ("-", out.thread):
            return "failed", known
        with db:
            db.execute("UPDATE sessions SET thread=? WHERE turn=?", (out.thread, turn))
    if stopped:
        return stopped, known
    if proc.returncode or out.broken or reader.is_alive() or not out.answer:
        return "failed", known
    with db:
        db.execute("UPDATE history SET answer=? WHERE turn=?", (out.answer, turn))
    return FINISHED, known


def settle(db, turn, outcome, known):
    """Write down how a turn ended. `known` is what stop_programs found out."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        s = db.execute("SELECT * FROM sessions WHERE turn=?", (turn,)).fetchone()
        if s is None:
            return
        ending = s["status"] == "ending"
        db.execute("UPDATE history SET outcome=? WHERE turn=?", (outcome, turn))
        if ending and known:
            forget(db, s, s["clear"])
            return
        # An agent that ended by itself ended, whatever this system can show about the rest. Everything
        # else was a stop, and a stop that isn't confirmed is never written down as one that is.
        by_itself = outcome in (FINISHED, "failed") and known is None and s["status"] == "running"
        status = outcome if known or by_itself else UNVERIFIED
        db.execute("UPDATE sessions SET status=? WHERE turn=?", (status, turn))
        if status != outcome:
            db.execute("UPDATE history SET outcome=? WHERE turn=?", (f"{outcome}, {status}", turn))


def worker(db, turn):
    with lease(turn) as held:
        if not held:
            return
        with db:
            db.execute("BEGIN IMMEDIATE")
            s = db.execute("SELECT * FROM sessions WHERE turn=?", (turn,)).fetchone()
            if s is None or s["status"] not in ("starting", "stopping", "ending"):
                return
            if s["status"] == "starting":
                db.execute("UPDATE sessions SET status='running', process=? WHERE turn=?", (CLAIMED, turn))
        if s["status"] != "starting":
            # Stopped before it began, or its first worker was lost and may have left programs behind.
            settle(db, turn, "interrupted", stop_programs(turn, s["process"]) if s["process"] else True)
            return
        outcome, known = "failed", False
        try:
            outcome, known = execute(db, s)
        except (OSError, ValueError, KeyError, sp.SubprocessError):
            # Refused before anything started, or the supervision itself broke: look once more.
            s = db.execute("SELECT * FROM sessions WHERE turn=?", (turn,)).fetchone()
            known = stop_programs(turn, s["process"] if s else None)
        finally:
            settle(db, turn, outcome, known)


def validate_folder(folder, agent, *, expected=None):
    # A dedicated worker account gets exactly one disposable repository.
    repo = expected or REPO
    gitdir = repo / ".git"
    if (str(folder) != repo.as_posix() or not repo.is_absolute()
            or repo.resolve(strict=True) != repo or repo.is_symlink() or repo.is_junction()
            or not gitdir.is_dir() or gitdir.is_symlink() or gitdir.is_junction()
            or gitdir.resolve(strict=True) != gitdir
            or (os.name == "nt" and (not repo.drive or len(repo.drive) != 2))
            or (os.name == "posix" and repo.stat().st_uid != os.getuid())):
        raise ValueError
    return repo


def main(argv, validate):
    try:
        print(dispatch(database(), argv, validate))
        return 0
    except Exception:
        print(
            "REFUSED: Check the repository, exact name or id, idle status and installed runtime."
        )
        return 2


if __name__ == "__main__":
    if len(sys.argv) in (3, 7) and sys.argv[1] == "worker":
        if len(sys.argv) == 7:
            configure(Path(sys.argv[3]), Path(sys.argv[4]), json.loads(sys.argv[5]), json.loads(sys.argv[6]))
        SUPERVISOR = adopt_orphans()
        worker(database(), sys.argv[2])
    else:
        sys.exit(main(sys.argv[1:], lambda folder: validate_folder(folder, None)))
