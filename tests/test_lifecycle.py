"""What happens to a turn that is stopped, runs out of time, loses its worker or prints too much.

The tests with `real_worker` start the actual detached worker process with a stand-in for the Codex
program. The stand-in does what its prompt says. No agent, account or network is involved."""
from contextlib import closing
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import tracemalloc

import pytest

from voice_broker import dashboard
from voice_broker.workers import managed_sessions as sessions

linux = pytest.mark.skipif(sys.platform != "linux", reason="A stop can only be confirmed on Linux")
posix = pytest.mark.skipif(os.name != "posix", reason="The stand-in is a script with a #! line")

# Writes a file after a while, unless it is stopped before. "detached" leaves its session, loses its
# parent and drops the environment, "stubborn" ignores the polite request to stop. "held" writes only once
# it is told to, so that a test with it doesn't depend on how fast the machine is.
LATE_WRITE = """
import os, signal, sys, time
kind, path = sys.argv[1:]
if kind == "detached":
    if os.fork(): os._exit(0)
    os.setsid()
    if os.fork(): os._exit(0)
    os.execve(sys.executable, [sys.executable, "-I", "-c", open(path + ".py").read(), "plain", path], {})
if kind == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
open(path + ".started", "w").close()
if kind == "held":
    for _ in range(2400):  # two minutes, if a test ends before it says so
        if os.path.exists(path + ".go"): break
        time.sleep(.05)
    else: sys.exit()
else:
    time.sleep(4.5 if kind == "stubborn" else 2)
open(path, "w").close()
"""
AGENT = """#!%s -I
import json, os, subprocess, sys, time
job = json.loads(sys.stdin.read())
def say(text):
    print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}}), flush=True)
print(json.dumps({"type": "thread.started", "thread_id": "175a863e-9e97-4c0e-bad2-070c3600e394"}), flush=True)
for kind in job.get("late", []):
    path = os.path.join(os.getcwd(), "late-" + kind)
    open(path + ".py", "w").write(%r)
    subprocess.Popen([sys.executable, "-I", path + ".py", kind, path], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL)
for kind in job.get("late", []):
    while not os.path.exists("late-" + kind + ".started"): time.sleep(.01)
open("ready", "w").close()
if "first" in job: say(job["first"])
if "say" in job: say(job["say"])
time.sleep(job.get("sleep", 0))
sys.exit(job.get("exit", 0))
"""


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name in ("STATE", "REPO", "TOOLS", "OPTIONS"):
        monkeypatch.setattr(sessions, name, getattr(sessions, name))
    base = tmp_path.resolve()
    root, folder = base / "profile", base / "sample"
    root.mkdir(mode=0o700)
    (folder / ".git").mkdir(parents=True)
    agent = base / "codex"
    agent.write_text(AGENT % (sys.executable, LATE_WRITE))
    agent.chmod(0o700)
    sessions.configure(root, folder, {"git": sys.executable, "codex": str(agent)})
    return folder


def call(verb, *args):
    if verb == "interrupt" and "|" not in args[0]:
        args = (call("resolve", args[0], "interrupt"),)
    with closing(sessions.database()) as db:
        return sessions.dispatch(db, ["codex-" + verb, *args], lambda p: sessions.validate_folder(p, None))


def start(repo, name="docs", **job):
    return call("start", repo.as_posix(), name, json.dumps(job))


def follow_up(name="docs", **job):
    return call("message", call("resolve", name, "message"), json.dumps(job))


def row(name="docs"):
    with closing(sessions.database()) as db:
        return db.execute("SELECT * FROM sessions WHERE name=?", (name,)).fetchone()


def until(condition, seconds=12):
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"still waiting, sessions: {call('list')}"
        time.sleep(0.05)


def set_row(**values):
    with closing(sessions.database()) as db, db:
        for column, value in values.items():
            db.execute(f"UPDATE sessions SET {column}=?", (value,))


LATE = ["plain", "detached", "stubborn"]


@linux
def test_interrupt_stops_every_program_of_the_turn_and_nothing_else(repo):
    unrelated = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(30)"])
    try:
        start(repo, late=LATE, sleep=20)
        until((repo / "ready").exists)
        assert "not confirmed" in call("interrupt", "docs")
        assert row()["status"] in ("stopping", "interrupted")
        until(lambda: row()["status"] == "interrupted")
        time.sleep(2.5)  # longer than any of the stand-ins would have needed
        assert [k for k in LATE if (repo / f"late-{k}").exists()] == []
        assert unrelated.poll() is None
        follow_up(say="back again")
        until(lambda: row()["status"] == "idle")
        assert call("answer", "docs", "1").endswith("\nback again")
    finally:
        unrelated.kill()
        unrelated.wait()


@linux
def test_ending_keeps_the_session_listed_until_its_programs_have_stopped(repo):
    start(repo, late=LATE, sleep=20)
    until((repo / "ready").exists)
    assert "not confirmed" in call("end", call("resolve", "docs", "end"))
    assert row() is None or row()["status"] == "ending"
    until(lambda: row() is None)
    time.sleep(2.5)
    assert [k for k in LATE if (repo / f"late-{k}").exists()] == []


@linux
def test_a_finished_turn_leaves_nothing_running(repo):
    start(repo, late=["plain", "detached"], say="done")
    until(lambda: row()["status"] == "idle")
    time.sleep(2.2)
    assert [k for k in LATE if (repo / f"late-{k}").exists()] == []


@linux
def test_a_turn_out_of_time_is_stopped_and_says_so(repo, monkeypatch):
    launched = []
    monkeypatch.setattr(sessions, "launch", launched.append)
    start(repo, late=["plain", "detached"], sleep=20)
    run_worker(launched[0], DEADLINE=1)
    assert row()["status"] == "timed-out"
    time.sleep(2.2)
    assert not (repo / "late-plain").exists()
    assert "timed-out" in call("answer", "docs", "1")


def run_worker(turn, **limits):
    """The turn's worker as its own process, as in real use, with some of its limits changed."""
    code = f"""
import json, sys
from pathlib import Path
from voice_broker.workers import managed_sessions as m
for name, value in json.loads({json.dumps(json.dumps(limits))}).items(): setattr(m, name, value)
m.configure(Path(sys.argv[1]), Path(sys.argv[2]), json.loads(sys.argv[3]), json.loads(sys.argv[4]))
m.SUPERVISOR = m.adopt_orphans()
m.worker(m.database(), sys.argv[5])
"""
    subprocess.run([sys.executable, "-c", code, str(sessions.STATE.parent), str(sessions.REPO),
                    json.dumps(sessions.TOOLS), json.dumps(sessions.OPTIONS), turn], check=True, timeout=40)


def worker_of(turn):
    for entry in Path("/proc").iterdir():
        try:
            words = (entry / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if b"worker" in words and turn.encode() in words:
            return int(entry.name)


@linux
def test_a_killed_worker_is_noticed_and_its_programs_can_still_be_stopped(repo):
    start(repo, late=["held"], sleep=60)
    start(repo, name="other", say="fine", sleep=3)
    # Both write "ready" into the same folder, so wait for what only the first one does. A worker that is
    # killed before that may leave nothing running, and then the list rightly doesn't speak of programs.
    until((repo / "late-held.started").exists)
    until(lambda: row()["status"] == "running" and row()["process"] != sessions.CLAIMED)
    programs = sessions.members(row()["turn"], row()["process"])
    assert len(programs) >= 2  # the agent and the program it started
    os.kill(worker_of(row()["turn"]), signal.SIGKILL)
    until(lambda: "lost (programs still running, interrupt it)" in call("list"))
    assert {s["name"]: s["status"] for s in sessions.overview(sessions.STATE)}["docs"] == "lost"
    with pytest.raises(ValueError):  # no follow-up while something unsupervised could be writing
        call("resolve", "docs", "message")
    assert "still run" in call("interrupt", "docs")
    # Stopped, but the program that would have caught detached ones is gone, so that is all it says.
    until(lambda: row()["status"] == "stop-unverified")
    left = sessions.processes()
    assert [pid for pid, born in programs.items() if pid in left and left[pid][2] == born] == []
    (repo / "late-held.go").touch()
    time.sleep(1)
    assert not (repo / "late-held").exists()
    assert "No answer" in call("answer", "docs", "1")
    assert "(no answer, interrupted, stop-unverified)" in call("transcript", "docs", "1")
    until(lambda: row("other")["status"] == "idle")  # the live one next to it was left alone
    follow_up(say="usable again")
    until(lambda: row()["status"] == "idle")


def test_a_worker_that_never_came_does_not_strand_the_session(repo, monkeypatch):
    launched = []
    monkeypatch.setattr(sessions, "launch", launched.append)
    start(repo, say="late")
    assert "starting" in call("list")
    set_row(launched=time.time() - sessions.LAUNCH_GRACE_SECONDS - 1)
    assert dashboard.policy.sessions.overview(sessions.STATE)[0]["status"] == "lost"
    assert "not-started" in call("list")
    with closing(sessions.database()) as db:
        sessions.worker(db, launched[0])  # it comes after all, too late: the turn is settled
    assert "not-started" in call("list") and not (repo / "ready").exists()
    follow_up(say="again")
    assert len(launched) == 2  # only the owner's new message started something


def test_a_session_left_busy_by_the_previous_version_or_a_power_cut_can_be_used_again(repo, monkeypatch):
    sessions.STATE.mkdir(mode=0o700)
    with closing(sqlite3.connect(sessions.STATE / "sessions.db")) as db, db:
        db.executescript("""
            CREATE TABLE sessions (gen TEXT PRIMARY KEY, agent TEXT, name TEXT COLLATE NOCASE, folder TEXT,
              thread TEXT DEFAULT '-', turn TEXT, status TEXT, started REAL, UNIQUE(agent,name));
            CREATE TABLE history (gen TEXT, turn TEXT PRIMARY KEY, question TEXT, answer TEXT);
            INSERT INTO history VALUES('0123456789abcdef','t1','q',NULL);
        """)
        db.execute("INSERT INTO sessions VALUES('0123456789abcdef','codex','docs',?,'-','t1','running',1)",
                   (repo.as_posix(),))
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    assert "docs [89abcdef] lost" in call("list")
    assert "Check what it did" in call("interrupt", "docs") and "stop-unverified" in call("list")
    assert "Queued" in follow_up(say="on we go")


def test_a_live_worker_is_never_called_lost(repo, monkeypatch):
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    start(repo)
    set_row(status="running", launched=1)
    with sessions.lease(row()["turn"]) as held:
        assert held and "running" in call("list")
        with closing(sessions.database()) as db:
            sessions.settle(db, row()["turn"], "idle", True)
    assert "idle" in call("list")


@posix
def test_an_older_answer_is_labelled_as_older(repo, monkeypatch):
    launched = []
    monkeypatch.setattr(sessions, "launch", launched.append)

    def run():
        with closing(sessions.database()) as db:
            sessions.worker(db, launched[-1])

    start(repo, say="all tests pass")
    run()
    assert call("answer", "docs", "1") == "[turn 1, idle, part 1 of 1]\nall tests pass"
    follow_up(say="half a message", exit=3)
    pending = call("answer", "docs", "1")
    assert pending.startswith("[turn 2, starting, has NO answer. Below is the OLDER answer of turn 1")
    run()
    failed = call("answer", "docs", "1")
    assert failed.startswith("[turn 2, failed, has NO answer. Below is the OLDER answer of turn 1")
    assert "(no answer, failed)" in call("transcript", "docs", "1")


@posix
@pytest.mark.parametrize("job", [{"first": "half", "say": "x" * 3000}, {"first": "half", "say": "short"}])
def test_too_much_output_stops_the_turn(repo, monkeypatch, job):
    launched = []
    monkeypatch.setattr(sessions, "launch", launched.append)
    start(repo, **job)
    run_worker(launched[0], MAX_EVENT_BYTES=2000)
    stopped = "output-limit" if sys.platform == "linux" else "stop-unverified"
    assert row()["status"] == (stopped if len(job["say"]) > 2000 else "idle")
    assert ("half" in call("answer", "docs", "1")) is False  # the earlier message is not the answer


def test_output_is_read_within_its_limits(monkeypatch):
    class Endless:
        sent = 0

        def read1(self, size):
            self.sent += size
            return b"x" * size

    source, out = Endless(), sessions.Output(hermes=False)
    tracemalloc.start()
    out.read(source)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert out.over and source.sent <= sessions.MAX_STREAM_BYTES + 65536
    assert peak < 4 * sessions.MAX_EVENT_BYTES
    long = sessions.tidy("y" * (sessions.MAX_ANSWER_CHARS + 5))
    assert long.endswith(sessions.CUT) and len(long) == sessions.MAX_ANSWER_CHARS + len(sessions.CUT)


def test_pages_add_up_to_the_whole_text_without_loading_all_of_it(repo, monkeypatch):
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    start(repo)
    gen = row()["gen"]
    with closing(sessions.database()) as db, db:
        db.execute("DELETE FROM history")
        for n in range(30):
            db.execute("INSERT INTO history VALUES(?,?,?,?,?)", (gen, f"t{n}", f"question {n}",
                                                                 f"{n}é" * 60_000 if n else None, "idle"))
    set_row(turn="t29", status="idle")
    tracemalloc.start()
    call("transcript", "docs", "1")
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 2_000_000  # all thirty answers together are far more
    with closing(sessions.database()) as db, db:
        db.execute("DELETE FROM history WHERE rowid > 3")
        db.execute("UPDATE history SET answer=substr(answer,1,1890) || char(10,10,10,10,10,10) || substr(answer,1,2100)")
        turns = db.execute("SELECT question, answer FROM history ORDER BY rowid").fetchall()
    whole = "\n".join(f"Asked: {q}\ncodex: {a or '(no answer, idle)'}" for q, a in turns)
    pages, n = [], 1
    while (page := call("transcript", "docs", str(n))) != "No such part.":
        pages.insert(0, page)
        n += 1
    assert "".join(pages) == whole
    answer = "".join(call("answer", "docs", str(p)).split("\n", 1)[1] for p in (1, 2, 3))
    assert answer == turns[-1][1]
    assert "No such part" in call("answer", "docs", "4")


def test_two_workers_never_run_the_same_turn(repo, monkeypatch):
    launched, ran = [], []
    monkeypatch.setattr(sessions, "launch", launched.append)
    monkeypatch.setattr(sessions, "execute", lambda db, s: ran.append(s["turn"]) or ("idle", True))
    start(repo)

    def run():
        with closing(sessions.database()) as db:
            sessions.worker(db, launched[0])

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert ran == [launched[0]]


@posix
def test_the_other_way_to_find_programs_stops_them_too_but_claims_less(monkeypatch):
    """macOS has no /proc, so programs are listed with ps and the stop stays unconfirmed."""
    parent = subprocess.Popen([sys.executable, "-I", "-c",
                               "import subprocess, sys, time; c = subprocess.Popen([sys.executable, '-c', "
                               "'import time; time.sleep(30)']); print(c.pid, flush=True); time.sleep(30)"],
                              stdout=subprocess.PIPE, start_new_session=True)
    child = int(parent.stdout.readline())
    monkeypatch.setattr(sessions.sys, "platform", "darwin")
    agent = sessions.identity(parent.pid)
    assert {parent.pid, child} <= set(sessions.members("turn", agent))
    assert sessions.stop_programs("turn", agent, held=True) is None
    assert parent.wait(5) == -signal.SIGTERM
    assert child not in sessions.processes()
    parent.stdout.close()


@linux
def test_a_detached_program_of_a_lost_turn_is_never_called_stopped(repo):
    """Nobody can find it any more, so nobody may say it is gone."""
    start(repo, late=["detached"], sleep=20)
    until((repo / "ready").exists)
    until(lambda: row()["status"] == "running" and row()["process"] != sessions.CLAIMED)
    os.kill(worker_of(row()["turn"]), signal.SIGKILL)
    until(lambda: "lost" in call("list"))
    call("interrupt", "docs")
    until(lambda: row()["status"] not in sessions.BUSY)
    assert row()["status"] == "stop-unverified"
    until((repo / "late-detached").exists)  # and indeed it went on


@linux
def test_a_worker_lost_right_after_the_start_leaves_a_program_that_is_still_found(repo, monkeypatch):
    launched = []
    monkeypatch.setattr(sessions, "launch", launched.append)
    start(repo)
    turn = row()["turn"]
    agent = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(30)"],
                             env={sessions.MARK: turn}, start_new_session=True)
    try:
        set_row(status="running", process=sessions.CLAIMED, launched=1)  # the worker died here
        assert "programs still running" in call("list")
        call("interrupt", "docs")
        run_worker(turn)
        assert agent.wait(5) == -signal.SIGTERM
        assert row()["status"] == "stop-unverified"
    finally:
        agent.kill()


@linux
def test_a_process_with_a_reused_number_is_left_alone(monkeypatch):
    other = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(30)"], start_new_session=True)
    try:
        number, booted, born = sessions.identity(other.pid).split("|")
        for gone in (f"{number}|{booted}|{int(born) - 5}", f"{number}|another-boot|{born}", sessions.CLAIMED, None):
            assert sessions.members("no such turn", gone) == {}
            assert sessions.stop_programs("no such turn", gone) is None
        sessions.send(other.pid, "1", signal.SIGKILL)
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_an_interrupt_stops_the_session_that_was_approved_not_its_successor(repo, monkeypatch):
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    start(repo)
    approved = call("resolve", "docs", "interrupt")
    set_row(status="idle")
    call("end", call("resolve", "docs", "end"))
    start(repo)
    for target in (approved, "docs"):
        with closing(sessions.database()) as db, pytest.raises(ValueError):
            sessions.dispatch(db, ["codex-interrupt", target], None)
    assert row()["status"] == "starting"


def test_what_was_chosen_when_ending_decides_about_the_transcript(repo, monkeypatch):
    """The worker still has the settings from when the turn began."""
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    for before, after, left in (("retain", "clear-on-end", 0), ("clear-on-end", "retain", 1)):
        start(repo)
        turn = row()["turn"]
        set_row(status="running")
        with sessions.lease(turn):
            sessions.OPTIONS = {"history": after}
            call("end", call("resolve", "docs", "end"))
            sessions.OPTIONS = {"history": before}
            with closing(sessions.database()) as db:
                sessions.settle(db, turn, "interrupted", True)
                assert row() is None
                assert db.execute("SELECT count(*) FROM history WHERE turn=?", (turn,)).fetchone()[0] == left


def test_a_lock_that_cannot_be_read_proves_nothing(repo, monkeypatch):
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    start(repo)
    set_row(status="running", launched=1)
    sessions.lock_file(row()["turn"]).write_text("not a database" * 100)
    assert "running (its worker's lock can't be read)" in call("list")


def test_a_turn_that_ended_by_itself_keeps_its_outcome_where_stops_cannot_be_confirmed(repo, monkeypatch):
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    for status, outcome, shown in (("running", "idle", "idle"), ("running", "failed", "failed"),
                                   ("ending", "idle", "stop-unverified"), ("stopping", "interrupted", "stop-unverified")):
        start(repo, name=f"{status}-{outcome}")
        s = row(f"{status}-{outcome}")
        with closing(sessions.database()) as db, db:
            db.execute("UPDATE sessions SET status=? WHERE gen=?", (status, s["gen"]))
        with closing(sessions.database()) as db:
            sessions.settle(db, s["turn"], outcome, None)
        assert row(s["name"])["status"] == shown


def test_a_kept_transcript_says_how_the_ended_turn_went_and_old_locks_go(repo, monkeypatch):
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    start(repo)
    turn = row()["turn"]
    set_row(status="running")
    with sessions.lease(turn):
        call("end", call("resolve", "docs", "end"))
        with closing(sessions.database()) as db:
            sessions.settle(db, turn, "interrupted", True)
            assert db.execute("SELECT outcome FROM history WHERE turn=?", (turn,)).fetchone()[0] == "interrupted"
        start(repo)
        assert sessions.lock_file(turn).exists()  # still held
    start(repo, name="next")
    assert not sessions.lock_file(turn).exists()


def test_a_stop_that_raced_with_the_end_is_not_called_finished(repo, monkeypatch):
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    start(repo)
    set_row(status="stopping")
    with closing(sessions.database()) as db:
        sessions.settle(db, row()["turn"], "failed", None)
    assert row()["status"] == "stop-unverified"


def test_the_transcript_says_what_the_list_says(repo, monkeypatch):
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    start(repo)
    set_row(status="lost")
    call("interrupt", "docs")
    assert "(no answer, lost, stop-unverified)" in call("transcript", "docs", "1")
    set_row(status="stopping")
    with closing(sessions.database()) as db, db:
        db.execute("UPDATE history SET answer='all done'")
    with closing(sessions.database()) as db:
        sessions.settle(db, row()["turn"], "idle", None)
    assert call("transcript", "docs", "1").endswith("codex: all done\n(idle, stop-unverified)")
