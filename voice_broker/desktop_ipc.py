"""One local broker per private profile. No command socket, pickle or HTTP RPC."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import uuid

from voice_broker.problems import Said
from voice_broker.server import MAX_LINE_BYTES, dispatch

MAX_WAITING = 32
BUSY = "Voice Broker is busy. This request was not sent. Try again in a few seconds."
BUSY_QUESTION = ("Voice Broker is busy, so it could not be asked. Ask again in a few seconds, for a request with the same ID. "
                 "Do not submit an earlier request again.")
CLIENT_TIMEOUT = 13
MAX_AGE = 3  # never start a request left in the queue by an absent broker
# "busy" tells the settings page that a broker is there: whoever answers like this runs.
LATE = {"outcome": "unavailable", "busy": True,
        "say": "Voice Broker couldn't start this in time, so nothing was done. Try again in a moment."}
LATE_QUESTION = {"outcome": "unavailable", "busy": True,
                 "say": "Voice Broker couldn't look this up in time. That says nothing about a "
                        "request made earlier. Ask again in a moment, and don't submit it again."}
LOCK_WAIT = 1.0  # how long one attempt waits for a locked mailbox
TIDY_WAIT = .1  # the same for removing a row, which the broker does by itself later


class Running(Said, RuntimeError):
    """A broker of this profile holds the lock."""


@contextmanager
def owner(root: Path):
    # A separate, lifetime SQLite lock. Take it BEFORE Broker() can cancel pending calls.
    with closing(sqlite3.connect(root / "owner.db", timeout=0)) as db:
        try:
            db.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            raise Running("Another desktop broker is already running") from exc
        whose(root, clear=True)         # whoever gets the lock knows that no broker is there
        yield


def whose(root, installation=None, clear=False):
    """The installation the running broker belongs to. Empty if whoever holds the lock is no broker, but a
    settings page that writes. The broker says so with `installation`."""
    path = root / "RUNNING"
    try:
        if clear:
            path.unlink(missing_ok=True)
        elif installation:
            path.write_text(installation, encoding="utf-8")
        else:
            return path.read_text(encoding="utf-8")
    except OSError:
        pass                            # not there, or read by somebody this very moment
    return ""


def let_go(root, seconds):
    """Wait until no broker holds the lock any more. False if one still does."""
    until = time.monotonic() + seconds
    while True:
        try:
            with owner(root):
                return True
        except Running:
            if time.monotonic() >= until:
                return False
            time.sleep(.1)


def runs(root):
    """Whether a broker is there, without asking it. Its name alone can be left over from one that crashed. Without
    a name the lock isn't touched, so that this is hardly ever in the way of a start."""
    return bool(whose(root)) and not let_go(root, 0)


def _patiently(change, *paths):
    """Windows doesn't let go of a file that somebody is reading this very moment."""
    for left in range(20, -1, -1):
        try:
            return change(*paths)
        except PermissionError:
            if not left:
                raise
            time.sleep(.05)


class Off:
    """What the broker looks at to know whether it should end: the owner's Stop, or a short pause of our own
    for new settings or an update. Two files, so that ending a pause can never undo a Stop. A third one is only
    there while a Stop is being ended. Until that is settled it counts as a Stop, also after a crash or on a full disk."""

    def __init__(self, root):
        self.stop, self.ending, self.pause = root / "STOP", root / "STOP.ending", root / "PAUSE"

    def exists(self):
        return self.stopped() or self.pause.exists()

    def stopped(self):
        return self.stop.exists() or self.ending.exists() or self.stop.exists()     # it may change its name meanwhile

    def ask(self):
        """The owner's Stop. Each has a name of its own, and takes its place in one step when it is complete."""
        name = uuid.uuid4().hex
        new = self.stop.with_name("STOP." + name)
        new.write_text(name)
        _patiently(os.replace, new, self.stop)

    def mark(self):
        """Which Stop this is: its name, and its time for one that somebody made by hand. Empty if there is none."""
        return _mark(self.stop) or _mark(self.ending) or _mark(self.stop)

    def lift(self, seen):
        """End the Stop with this mark, and only that one. False if there is another. Needs the lock."""
        if self.mark() != seen:
            return False
        if seen:
            if self.stop.exists():
                _patiently(os.replace, self.stop, self.ending)      # one step, so a Stop that comes now makes a file of its own
            if _mark(self.ending) != seen:
                self.ask()                          # never the file from before: it could hide one that came since
                _patiently(os.unlink, self.ending)
                return False
            _patiently(os.unlink, self.ending)
        return True

    def clear(self):
        """Whatever Stop there is, because the owner typed that."""
        for path in (self.stop, self.ending):
            if path.exists():
                _patiently(os.unlink, path)


def _mark(path):
    try:
        with path.open("rb") as file:
            return f"{file.read(32).hex()}-{os.fstat(file.fileno()).st_mtime_ns}"
    except FileNotFoundError:
        return ""


def connect(root):
    return sqlite3.connect(root / "inbox.db", timeout=LOCK_WAIT, isolation_level=None)


def locked(exc):
    """Another connection is writing at this moment, which can take a while on a slow disk. SQLite has
    changed nothing then. The low byte is the kind of error, the rest only says more about it."""
    return getattr(exc, "sqlite_errorcode", 0) & 0xff == sqlite3.SQLITE_BUSY


def wait_at_most(db, seconds):
    db.execute(f"PRAGMA busy_timeout={max(1, int(min(seconds, LOCK_WAIT) * 1000))}")


def when_free(db, until, step):
    """Do one step on the mailbox, again and again while it is locked. No attempt begins once `until` has
    come, and each may wait for the lock for the time that was left when its limit was set. So it can end
    later than `until` by the moment that setting the limit takes."""
    problem = TimeoutError("no time left for the mailbox")
    while True:
        wait_at_most(db, until - time.monotonic())
        if time.monotonic() >= until:
            raise problem
        try:
            return step()
        except sqlite3.OperationalError as exc:
            if not locked(exc):
                raise
            problem = exc
        time.sleep(max(0, min(.05, until - time.monotonic())))


def tidy(db, sql, *args):
    """A step nothing depends on. If it fails, what is known already still counts."""
    try:
        wait_at_most(db, TIDY_WAIT)
        db.execute(sql, args)
    except sqlite3.Error as exc:
        if not locked(exc) and sys.stderr:
            with suppress(OSError, ValueError):   # nobody may be listening there
                print(f"Voice Broker mailbox: could not tidy up ({type(exc).__name__}: {exc})", file=sys.stderr, flush=True)


def call(root, message, timeout=CLIENT_TIMEOUT):
    """Use a fresh private row per call. Never retry a submission on a lost answer."""
    path = root / "inbox.db"
    offline = {"outcome": "unavailable", "say": "Start voice-desktop serve in this profile."}
    full = {"outcome": "unavailable", "busy": True, "say": BUSY if message.get("op") == "request" else BUSY_QUESTION}
    raw = json.dumps(message)
    if len(raw) > MAX_LINE_BYTES:
        return {"error": "Request too large"}
    if not path.is_file() or Off(root).exists():
        return offline
    sent = False
    key = uuid.uuid4().hex
    until = time.monotonic() + timeout
    try:
        with closing(connect(root)) as db:
            def send():
                now = time.time()
                return db.execute(
                    "INSERT INTO calls(ticket,created,body) SELECT ?,?,? "
                    "WHERE (SELECT stamp FROM heartbeat) BETWEEN ? AND ? "
                    "AND (SELECT count(*) FROM calls) < ?",
                    (key, now, raw, now - MAX_AGE, now + 1, MAX_WAITING)).rowcount

            if not when_free(db, until, send):
                now = time.time()
                alive = when_free(db, until, lambda: db.execute(
                    "SELECT 1 FROM heartbeat WHERE stamp BETWEEN ? AND ?", (now - MAX_AGE, now + 1)).fetchone())
                return full if alive else offline
            sent = True
            while time.monotonic() < until:
                row = when_free(db, until, lambda: db.execute(
                    "SELECT answer FROM calls WHERE ticket=?", (key,)).fetchone())
                if not row:
                    break
                if row[0] is not None:
                    answer = json.loads(row[0])
                    tidy(db, "DELETE FROM calls WHERE ticket=?", key)
                    return answer
                time.sleep(.05)
            tidy(db, "DELETE FROM calls WHERE ticket=?", key)
    except (sqlite3.Error, TimeoutError, ValueError) as exc:
        if not sent:
            # A mailbox that somebody keeps locked says nothing about the broker. Its own lock does.
            return full if (isinstance(exc, TimeoutError) or locked(exc)) and runs(root) else offline
    return {"outcome": "unknown", "request_key": message.get("request", {}).get("idempotency_key", ""),
            "say": "No final answer. Use ops_check with the original ID or key. Do not resubmit."}


def _reply(root, broker, since, ticket, raw, created):
    try:
        message = json.loads(raw)
        # Asked again here, as the last thing before it starts: taking it from the mailbox may have been slow.
        if not -1 <= time.time() - created <= MAX_AGE:
            answer = LATE if isinstance(message, dict) and message.get("op") == "request" else LATE_QUESTION
        elif message == {"op": "snapshot"}:
            answer = {"since": since, "windows": [{"sessions": list(w["sessions"]), "until": w["until"]}
                                                for w in broker._open_windows(broker.load_config())]}
        else:
            answer = dispatch(broker, message)
    except (ValueError, RecursionError):
        answer = {"error": "Invalid request"}
    with closing(connect(root)) as db:
        when_free(db, time.monotonic() + CLIENT_TIMEOUT, lambda: db.execute(
            "UPDATE calls SET answer=? WHERE ticket=?", (json.dumps(answer), ticket)))


def serve(root, broker, stop):
    """Session windows and phone decisions belong to this one broker, across MCP clients."""
    since = time.time()
    with closing(connect(root)) as db, ThreadPoolExecutor(max_workers=8) as pool:
        when_free(db, time.monotonic() + CLIENT_TIMEOUT, lambda: db.executescript("""
            PRAGMA secure_delete=ON;
            DROP TABLE IF EXISTS calls;
            DROP TABLE IF EXISTS heartbeat;
            CREATE TABLE calls(ticket TEXT PRIMARY KEY, created REAL, body TEXT, answer TEXT);
            CREATE TABLE heartbeat(stamp REAL);
            INSERT INTO heartbeat VALUES(0);
        """))
        wait_at_most(db, LOCK_WAIT)
        running = set()
        tick = 0
        try:
            while not stop.is_set() and not broker.stop_flag.exists():
                try:
                    now = time.time()
                    if time.monotonic() >= tick:
                        db.execute("UPDATE heartbeat SET stamp=?", (now,))
                        db.execute("DELETE FROM calls WHERE created<? OR created>?", (now - 30, now + 1))
                        tick = time.monotonic() + 1
                    running = {task for task in running if not task.done()}
                    if len(running) < 8:
                        row = db.execute("SELECT ticket,body,created FROM calls WHERE body IS NOT NULL "
                                         "AND created BETWEEN ? AND ? ORDER BY created LIMIT 1",
                                         (now - MAX_AGE, now + 1)).fetchone()
                        if row and db.execute("UPDATE calls SET body=NULL WHERE ticket=?", (row[0],)).rowcount:
                            running.add(pool.submit(_reply, root, broker, since, *row))
                            continue
                except sqlite3.OperationalError as exc:
                    if not locked(exc):
                        raise
                    # The next round does what this one could not.
                stop.wait(.07)
        finally:
            tidy(db, "UPDATE heartbeat SET stamp=0")   # without it, it is too old in three seconds
