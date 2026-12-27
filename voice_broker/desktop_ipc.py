"""One local broker per private profile. No command socket, pickle or HTTP RPC."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
import json
from pathlib import Path
import sqlite3
import sys
import time
import uuid

from voice_broker.server import MAX_LINE_BYTES, dispatch

MAX_WAITING = 32
CLIENT_TIMEOUT = 13
MAX_AGE = 3  # never start a request left in the queue by an absent broker
LATE = {"outcome": "unavailable", "say": "Voice Broker couldn't start this in time, so nothing was done. Try again in a moment."}
LATE_QUESTION = {"outcome": "unavailable", "say": "Voice Broker couldn't look this up in time. That says nothing about a "
                                                  "request made earlier. Ask again in a moment, and don't submit it again."}
LOCK_WAIT = 1.0  # how long one attempt waits for a locked mailbox
TIDY_WAIT = .1  # the same for removing a row, which the broker does by itself later


@contextmanager
def owner(root: Path):
    # A separate, lifetime SQLite lock. Take it BEFORE Broker() can cancel pending calls.
    with closing(sqlite3.connect(root / "owner.db", timeout=0)) as db:
        try:
            db.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            raise RuntimeError("Another desktop broker is already running") from exc
        yield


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
    raw = json.dumps(message)
    if len(raw) > MAX_LINE_BYTES:
        return {"error": "Request too large"}
    if not path.is_file() or (root / "STOP").exists():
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
                return offline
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
    except (sqlite3.Error, TimeoutError, ValueError):
        if not sent:
            return offline
    return {"outcome": "unknown", "request_key": message.get("request", {}).get("idempotency_key", ""),
            "say": "No final answer. Use ops_check with the original ID or key. Do not resubmit."}


def _reply(root, broker, ticket, raw, created):
    try:
        message = json.loads(raw)
        # Asked again here, as the last thing before it starts: taking it from the mailbox may have been slow.
        if not -1 <= time.time() - created <= MAX_AGE:
            answer = LATE if isinstance(message, dict) and message.get("op") == "request" else LATE_QUESTION
        elif message == {"op": "snapshot"}:
            answer = {"windows": [{"sessions": list(w["sessions"]), "until": w["until"]}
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
                            running.add(pool.submit(_reply, root, broker, *row))
                            continue
                except sqlite3.OperationalError as exc:
                    if not locked(exc):
                        raise
                    # The next round does what this one could not.
                stop.wait(.07)
        finally:
            tidy(db, "UPDATE heartbeat SET stamp=0")   # without it, it is too old in three seconds
