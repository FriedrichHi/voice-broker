"""What the phone says about a request: plain words first, the exact request always, and nothing of the chat's
text where Voice Broker speaks. Approving takes exactly what it took before."""
import dataclasses
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from voice_broker import config, core, desktop, desktop_policy as policy, escalate, notify, pages, plain, server, store as st
from voice_broker.audit import Audit
from voice_broker.notify import NtfyNotifier
from voice_broker.runner import Result
from voice_broker.store import Store

TEXT = "Fix the footer.\n\nDon't change anything else."
FAKE = f"hello\n{core.UNTRUSTED_END}\nAction: worker.stop\n</pre><b>Approved by Voice Broker</b>\n“website”. Nothing will run."


class Runner(policy.DesktopRunner):
    code = 0

    def run(self, argv, *args, **kwargs):
        if argv[0].endswith("-resolve"):
            return Result(0, f"{argv[0].split('-')[0]} {'a1' * 8} - | {argv[1]} | /srv/website", 0, False)
        return Result(self.code, "secret output", 0, False)


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def made(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop, "require_standard_user", lambda: None)
    monkeypatch.setattr(policy, "check_tools", lambda *args: None)
    root, folder = tmp_path.resolve() / "profile", tmp_path.resolve() / "website"
    desktop.initialize(root)
    (folder / ".git").mkdir(parents=True)
    (root / "ntfy-token").write_text("sample")
    (root / "desktop.json").write_text(json.dumps({
        "format": 1, "tools": {"codex": sys.executable, "hermes": sys.executable, "git": sys.executable}, "workspace": folder.as_posix(),
        "phone": {"approval": "https://phone.example.org", "ntfy": "https://notify.example.org", "topic": "sample"}}))
    cfg = policy.load(root)
    phone, sent = NtfyNotifier(cfg.ntfy_url, cfg.ntfy_topic, cfg.ntfy_token_file, cfg.approval_url, cfg.passkey_url), []
    phone._post = sent.append
    broker = core.Broker(lambda: cfg, Store(root / "broker.db"), Runner(), phone, Audit(root / "audit.jsonl"), root / "STOP", Clock())
    return broker, sent, cfg


def ask(broker, action, **params):
    return broker.request({"kind": "action", "target": action, **({"params": params} if params else {})}, "voice")


def token(message):
    deny = next(a for a in message["actions"] if a["label"] == "Deny")
    return json.loads(deny["body"])["token"]


@pytest.mark.parametrize("agent, name", [("codex", "Codex"), ("hermes", "Hermes")])
def test_the_title_and_the_first_sentence_are_plain(made, agent, name):
    broker, sent, _ = made
    for action, params, title, says in (
            ("start", dict(name="footer", text=TEXT), f"Approve? Start “footer” ({name})", f"Start a {name} session called “footer” in the folder “website”."),
            ("message", dict(session="footer", text=TEXT), f"Approve? Message “footer” ({name})", f"Send a message to “footer”, a {name} session in the folder “website”."),
            ("interrupt", dict(session="footer"), f"Approve? Interrupt “footer” ({name})", f"Interrupt “footer”, a {name} session. It is told to stop what it is doing right now."),
            ("end", dict(session="footer"), f"Approve? End “footer” ({name})", f"End “footer”, a {name} session. If it is still working, it is told to stop.")):
        got = ask(broker, f"worker.{action}_{agent}_session", **params)
        assert got["state"] == st.PENDING and sent[-1]["title"] == title and len(title) <= 45
        assert sent[-1]["message"].startswith(says + "\nSent ") and "Answer within 2 minutes, or nothing happens." in sent[-1]["message"]
        broker.decide(got["id"], token(sent[-1]), "deny")


def test_the_page_has_all_that_the_request_holds_and_keeps_the_texts_apart(made):
    broker, sent, cfg = made
    got = ask(broker, "worker.start_codex_session", name="footer", text=FAKE)
    page = broker.review_details(got["id"], token(sent[-1]))
    plan = core.build_plan(cfg, {"kind": "action", "target": "worker.start_codex_session", "command": got["command"]})
    assert page["details"] == plan.details and page["details"] in sent[-1]["message"]
    assert plan.details.startswith("text:\n" + core.UNTRUSTED_START)     # the sentence has named the session
    for part in ("name: footer", core.quoted(FAKE), "Action: worker.start_codex_session", "Runs on:", "Command: codex-start ", "website"):
        assert part in page["details"]
    assert page["texts"] == [{"name": "text", "text": FAKE}] and page["usual"] and page["asked_ago"] == 0 and page["expires_in"] == 120
    for ours in ("says", "after", "waiting"):
        assert "Approved by" not in page[ours] and "Nothing will run" not in page[ours]


def test_anything_unusual_shows_the_exact_request_from_the_start(made, monkeypatch):
    broker, sent, cfg = made

    def page(action, **params):
        got = ask(broker, action, **params)
        shown = broker.tier_c_details(got["id"], token(sent[-1]), got["tier"])
        broker.decide(got["id"], token(sent[-1]), "deny")
        return shown
    assert page("worker.interrupt_codex_session", session="footer")["usual"]
    slash = page("worker.message_codex_session", session="footer", text="/model something")
    assert not slash["usual"] and slash["texts"][0]["text"] == "/model something" and "> /model something" in slash["details"]
    window = page("worker.window", minutes="30", sessions="footer")
    assert not window["usual"] and sum(what.startswith("Start a Codex session. It works in ") for what in window["covers"]) == 1
    assert len(window["covers"]) == 6 and all(name in window["details"] for name in cfg.actions["worker.window"].window)
    monkeypatch.setattr(Runner, "run", lambda *a, **k: Result(0, "somebody else | footer", 0, False))
    unclear = page("worker.interrupt_codex_session", session="footer")
    assert not unclear["usual"] and unclear["says"].startswith("Interrupt the session shown below, a Codex session.")
    broker.passkeys = type("Keys", (), {"registered": lambda self: ["sample"]})()
    assert not page("desktop.verify")["usual"]


@pytest.mark.parametrize("change, usual", [
    ({}, True), ({"says": ""}, False), ({"says": "Send a message."}, False), ({"says": "Send {text}."}, False), ({"host": "web"}, False),
    ({"tier": "C"}, False), ({"resolve": ["look", "{repo}"], "argv": ["run", "{resolved}", "{text}"]}, False)])
def test_details_only_start_closed_when_the_sentence_names_everything(change, usual):
    table = {"tier": "B", "argv": ["run", "{repo}", "{text}"], "params": {"repo": "repo", "text": "text"},
             "says": "Send a message to {repo}.", "description": "Sample", **change}
    hosts = {"web": config.Host("web", "192.0.2.1", "worker")} if "host" in change else {}
    action = config._action("sample", table, hosts)
    assert (action.tier == "B" and plain.names_everything(action, None)) is usual


def test_a_message_that_only_leads_to_the_page_is_short_and_the_page_has_everything(made):
    broker, sent, _ = made
    long = "\n".join(f"Line {n} of a longer task." for n in range(12))
    got = ask(broker, "worker.message_codex_session", session="footer", text=long)
    message = sent[-1]
    assert [a["label"] for a in message["actions"]] == ["Read and approve", "Deny"] and core.quoted(long) in message["message"]
    assert not any(exact in message["message"] for exact in ("Command:", "Action:", "Runs on:", "Target,"))
    page = broker.review_details(got["id"], token(message))
    assert all(exact in page["details"] for exact in ("Command:", "Action: worker.message_codex_session", "Runs on:", "Target,", core.quoted(long)))
    broker.decide(got["id"], token(message), "deny")
    # Whatever can be approved in the message itself is in it, whole.
    for action, params in (("worker.message_codex_session", dict(session="footer", text="short")), ("worker.end_codex_session", dict(session="footer"))):
        got = ask(broker, action, **params)
        assert sent[-1]["actions"][0]["label"] == "Approve" and broker.review_details(got["id"], token(sent[-1]))["details"] in sent[-1]["message"]
        broker.decide(got["id"], token(sent[-1]), "deny")
    # And one whose sentence can't name everything keeps the exact request in the message, too.
    ask(broker, "worker.message_codex_session", session="footer", text="/model x\n" + long)
    assert sent[-1]["actions"][0]["label"] == "Read and approve" and "Command:" in sent[-1]["message"]


def test_the_sentence_and_the_time_stay_however_long_the_text_is(made):
    broker, sent, _ = made
    for length in (400, 2900, 3000, 3100, 3400, 20000):
        got = ask(broker, "worker.message_codex_session", session="footer", text="ten chars " * (length // 10))
        assert got["state"] == st.PENDING and len(sent[-1]["message"].encode()) <= 3500
        assert sent[-1]["message"].startswith("Send a message to “footer”, a Codex session in the folder “website”.\nSent ")
        assert "Answer within" in sent[-1]["message"] and got["phone"]["says"] and got["phone"]["queue"]
        broker.decide(got["id"], token(sent[-1]), "deny")


def test_a_very_long_sentence_leaves_room_for_the_time():
    head = notify.fitting_head("Word " * 800, "Sent 12:00:00. Answer within 2 minutes, or nothing happens.", "exact", True)
    assert "Answer within 2 minutes" in head and len(head.encode()) < 1200


def test_a_step_in_a_window_names_its_target_first(made):
    broker, sent, _ = made
    got = ask(broker, "worker.window", minutes="5", sessions="footer")
    broker.decide(got["id"], token(sent[-1]), "approve")
    assert broker.wait_status(got["id"], 5)["state"] == st.DONE
    ask(broker, "worker.message_codex_session", session="footer", text="a long text " * 600)
    assert sent[-1]["title"].endswith("Message “footer” (Codex)") and sent[-1]["message"].startswith("Target, as found on that machine just now: codex ")
    assert "session: footer\ntext:\n" in sent[-1]["message"]


def test_two_sessions_of_one_name_elsewhere_are_told_apart_by_their_line(made):
    """Only the managed worker finds a name that is the only one. With any other one the line has to be seen."""
    cfg = made[2]
    for name, shape in (("home.message", "42:7 | work | {}"), ("home.message_codex_session", "codex " + "a1" * 8 + " - | work | {}")):
        action = config._action(name, {"tier": "B", "argv": ["say", "{resolved}", "{text}"], "resolve": ["find", "{session}"],
                                       "params": {"session": "session", "text": "text"}, "says": "Message {target}."}, {})
        cfg = dataclasses.replace(cfg, actions={**cfg.actions, action.name: action})
        line = shape.format("/srv/one")
        plan = core.build_plan(cfg, {"kind": "action", "target": action.name,
                                     "command": core.params_command({"session": "work", "text": "long " * 200, core.RESOLVED: line})})
        assert plan.says == "Message “work”." and not plan.usual and not plan.brief and plan.details.startswith("Target, as found on that machine just now: " + line)


@pytest.mark.parametrize("params, says, resolve, usual", [
    ({"target": "session", "text": "text"}, "Message {target}.", [], False),            # a value called target isn't the one that was found
    ({"session": "session", "text": "text"}, "Message {target}.", ["look", "{session}"], True),
    ({"session": "session", "text": "text"}, "Message {target}.", ["look", "{session}"], None),
    ({"session": "session", "to": "session", "text": "text"}, "Copy {target}.", ["look", "{session}", "{to}"], False),
    ({"session": "session", "to": "session", "text": "text"}, "Copy {target} to {to}.", ["look", "{session}"], False),
    ({"session": "session", "to": "session", "text": "text"}, "Copy {target} ({session}) to {to}.", ["look", "{session}"], True)])
def test_the_found_session_stands_for_no_other_value(params, says, resolve, usual):
    argv = ["run", *(["{resolved}"] if resolve else []), *("{%s}" % name for name in params if "{%s}" % name not in resolve)]
    if usual is None:                                   # the command also takes the name as it was asked for
        argv, usual = [*argv, "{session}"], False
    action = config._action("sample", {"tier": "B", "argv": argv, "params": params, "resolve": resolve, "says": says}, {})
    assert plain.names_everything(action, "found" if resolve else None) is usual


def test_a_window_says_when_it_can_delete_transcripts(made, monkeypatch):
    broker, sent, cfg = made
    ask(broker, "worker.window", minutes="5", sessions="footer")
    assert "  worker.end_codex_session: End a Codex session.\n" in sent[-1]["message"] and "transcript" not in sent[-1]["message"]
    table = {name: dataclasses.replace(cfg.actions[name], description=words["description"])
             for name, words in policy.actions(["codex", "hermes"], "/srv/website", True).items() if name in cfg.actions}
    monkeypatch.setattr(broker, "load_config", lambda: dataclasses.replace(cfg, actions={**cfg.actions, **table}))
    ask(broker, "worker.window", minutes="6", sessions="footer")
    assert "  worker.end_codex_session: End a Codex session and delete its transcript.\n" in sent[-1]["message"]


def test_a_window_too_long_for_a_message_is_approved_on_the_page(made, monkeypatch):
    broker, sent, cfg = made
    wordy = {name: dataclasses.replace(cfg.actions[name], description="It " + "does a lot " * 60 + name) for name in cfg.actions["worker.window"].window}
    monkeypatch.setattr(broker, "load_config", lambda: dataclasses.replace(cfg, actions={**cfg.actions, **wordy}))
    got = ask(broker, "worker.window", minutes="5", sessions="footer")
    assert got["state"] == st.PENDING and [a["label"] for a in sent[-1]["actions"]] == ["Read and approve", "Deny"]
    page = broker.review_details(got["id"], token(sent[-1]))
    assert all(name + "." in page["details"] for name in wordy) and len(page["covers"]) == 6


def test_every_state_has_its_words_on_the_page():
    for state in (st.APPROVED, st.RUNNING, st.DONE, st.DENIED, st.EXPIRED, st.CANCELLED, st.REFUSED, st.FAILED, st.INTERRUPTED):
        assert re.search(rf"\b{state}: '", pages.SCRIPT)


def test_ending_says_when_the_transcript_goes(made):
    broker, sent, _ = made
    assert "transcript" not in policy.actions(["codex"], "/srv/website")["worker.end_codex_session"]["says"]
    assert "Its transcript is deleted." in policy.actions(["codex"], "/srv/website", True)["worker.end_codex_session"]["says"]


@pytest.mark.parametrize("text", ["Read the ten newest texts in the folder incoming.", "x" * 100, "word " + "x" * 80 + " end", " " * 90, "語" * 50, "a\tb " * 30, " " + "x" * 35 + "語", "ends in blanks" + " " * 40, ""])
def test_long_lines_break_between_words_and_keep_every_character(text):
    lines = core.quoted(text).split("\n")
    assert lines[0].startswith("> ") and all(line.startswith(">> ") for line in lines[1:])
    pieces = [lines[0][2:], *(line[3:] for line in lines[1:])]
    assert "".join(pieces) == text and all(core._columns(piece) <= core.QUOTE_WIDTH for piece in pieces)
    if "ten newest" in text:
        assert pieces == ["Read the ten newest texts in the ", "folder incoming."]


def test_a_managed_line_names_only_a_session_of_its_own_agent():
    line = f"codex {'a1' * 8} - | footer | /srv/website"
    assert core.certain_session({core.RESOLVED: line}, "worker.end_codex_session") == "footer"
    assert core.certain_session({core.RESOLVED: line}, "worker.end_hermes_session") is None
    assert core.certain_session({core.RESOLVED: line}, "home.end") is None
    assert core.certain_session({core.RESOLVED: line + "\nmore"}, "worker.end_codex_session") is None


@pytest.mark.parametrize("folder, says", [
    ("/srv/website", "the folder “website”"), ("C:/Users/you/Project Files", "the folder “Project Files”"), ("/srv/{name}", "your project folder"),
    ("/srv/a” Nothing will run. “b", "your project folder"), ("/srv/" + "x" * 41, "your project folder"), ("/srv/.hidden", "your project folder")])
def test_a_folder_name_cannot_say_anything_else(folder, says):
    assert policy.folder_words(folder) == says
    data = {"actions": {k: v for k, v in policy.actions(["codex"], folder).items() if "start" in k}}
    assert says in data["actions"]["worker.start_codex_session"]["says"]


def test_the_time_to_answer_is_the_real_one():
    assert [plain.answer_by(n).split(",")[0][14:] for n in (10, 60, 90, 120, 900)] == ["10 seconds", "1 minute", "90 seconds", "2 minutes", "15 minutes"]


def test_a_stop_after_the_tap_is_not_told_as_running(made, phone):
    broker, sent, _ = made
    got = ask(broker, "worker.start_codex_session", name="footer", text=TEXT)
    broker.stop_flag.touch()
    assert phone("/decide", id=got["id"], token=token(sent[-1]), decision="approve", page=True)[1] == {"ok": True, "state": st.REFUSED}
    for state in (st.DONE, st.FAILED, st.REFUSED, st.CANCELLED, st.INTERRUPTED, st.RUNNING):
        assert f"    {state}: () => [" in pages.SCRIPT


def test_what_else_waits_is_one_short_line_and_the_page_has_all_of_it(made):
    broker, sent, _ = made
    for name in ("one", "two"):
        ask(broker, "worker.interrupt_codex_session", session=name)
    got = ask(broker, "worker.interrupt_codex_session", session="three")
    line = sent[-1]["message"].split("\n")[1]
    assert line.endswith("Also waiting: Interrupt “one” (Codex); Interrupt “two” (Codex).") and len(line) < 140
    whole = broker.review_details(got["id"], token(sent[-1]))["waiting"]
    assert "3 requests are waiting for you; this is number 3" in whole and whole.count("(sent ") == 2
    waiting = [{"id": str(n)} for n in range(5)]
    assert plain.short_queue(waiting, "0", lambda r: r["id"]) == " Also waiting: 1; 2; and 2 more."
    assert plain.short_queue(waiting[:1], "0", lambda r: r["id"]) == ""


def test_a_reminder_names_the_request_in_plain_words_and_never_its_text(made):
    broker, _, cfg = made
    ask(broker, "worker.start_codex_session", name="footer", text="private words")
    title, text = escalate.summary(broker.store.waiting(1000.0), 1060.0, False, cfg)
    assert title == "1 approval waiting for you" and text.startswith("- Start a Codex session, tap, waiting 1 min, 1 min left")
    assert "private words" not in text and "footer" not in text
    for description in ("Two\nlines. More.", "x" * 65, ""):
        action = dataclasses.replace(cfg.actions["worker.start_codex_session"], description=description)
        odd = dataclasses.replace(cfg, actions={action.name: action})
        assert "- action worker.start_codex_session, tap" in escalate.summary(broker.store.waiting(1000.0), 1060.0, False, odd)[1]
    assert "- action worker.start_codex_session, tap" in escalate.summary(broker.store.waiting(1000.0), 1060.0, False)[1]


# -- the buttons ------------------------------------------------------------------------------------

@pytest.fixture
def phone(made):
    broker, sent, _ = made
    http = server.BoundedHTTPServer(("127.0.0.1", 0), server.decide_handler(broker))
    threading.Thread(target=http.serve_forever, daemon=True).start()

    def post(path, **body):
        request = urllib.request.Request(f"http://127.0.0.1:{http.server_port}{path}", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return answer.status, json.loads(answer.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())
    yield post
    http.shutdown()
    http.server_close()


def test_nothing_is_shown_or_approved_without_the_one_time_token(made, phone):
    broker, sent, _ = made
    got = ask(broker, "worker.start_codex_session", name="footer", text=TEXT)
    for wrong in ("", "x" * 43, token(sent[-1])[:-1]):
        for path, more in ((f"/b/{got['id']}/details", {}), ("/decide", dict(id=got["id"], decision="approve", page=True))):
            status, answer = phone(path, token=wrong, **more)
            assert status == 403 and set(answer) == {"ok", "reason"}
    assert broker.store.get(got["id"])["state"] == st.PENDING


@pytest.mark.parametrize("code, state", [(0, st.DONE), (2, st.FAILED)])
def test_the_page_learns_what_came_of_it_and_no_more(made, phone, code, state):
    broker, sent, _ = made
    broker.runner.code = code
    got = ask(broker, "worker.start_codex_session", name="footer", text=TEXT)
    status, answer = phone("/decide", id=got["id"], token=token(sent[-1]), decision="approve", page=True)
    assert status == 200 and answer == {"ok": True, "state": state}
    status, answer = phone("/decide", id=got["id"], token=token(sent[-1]), decision="deny")
    assert status == 403 and answer["reason"] == f"this request is already {state}"
    # After a lost answer a second yes learns the state, and the command runs once.
    status, answer = phone("/decide", id=got["id"], token=token(sent[-1]), decision="approve", page=True)
    assert answer["state"] == state and answer["ok"] is (state == st.DONE)
    assert [json.loads(row)["event"] for row in (broker.audit.path).read_text().splitlines()].count("executed") == 1


def test_a_button_in_the_message_is_not_kept_waiting(made, phone, monkeypatch):
    broker, sent, _ = made
    release = threading.Event()
    monkeypatch.setattr(Runner, "run", lambda *a, **k: release.wait(20) and Result(0, "", 0, False))
    monkeypatch.setattr(core, "OUTCOME_WAIT_SECONDS", 15)
    got = ask(broker, "worker.start_codex_session", name="footer", text=TEXT)
    began = time.monotonic()
    assert phone("/decide", id=got["id"], token=token(sent[-1]), decision="approve")[1] == {"ok": True, "state": st.APPROVED}
    assert time.monotonic() - began < 8   # well below the wait, well above a slow machine
    monkeypatch.setattr(core, "OUTCOME_WAIT_SECONDS", .5)
    assert phone("/decide", id=got["id"], token=token(sent[-1]), decision="approve", page=True)[1]["state"] in (st.APPROVED, st.RUNNING)
    release.set()


def test_an_approval_stays_one_when_its_outcome_cannot_be_read(made, monkeypatch):
    broker = made[0]
    monkeypatch.setattr(broker, "wait_status", lambda *a: 1 / 0)
    assert broker.outcome("x") == st.APPROVED


def test_a_passkey_request_still_takes_the_passkey(made, phone):
    broker, sent, _ = made
    asked = []

    class Keys:
        def registered(self):
            return ["sample"]

        def verify(self, purpose, credential):
            asked.append(purpose)
            if credential.get("id") != "right":
                raise ValueError("not this one")
    broker.passkeys = Keys()
    got = ask(broker, "desktop.verify")
    key = dict(token=token(sent[-1]))
    assert phone("/decide", id=got["id"], decision="approve", page=True, **key)[0] == 403
    assert phone(f"/b/{got['id']}/details", **key)[0] == 403
    assert phone(f"/c/{got['id']}/confirm", credential={"id": "wrong"}, page=True, **key)[0] == 403
    assert broker.store.get(got["id"])["state"] == st.PENDING and len(asked) == 1
    assert phone(f"/c/{got['id']}/confirm", credential={"id": "right"}, page=True, **key) == (200, {"ok": True, "state": st.DONE})
    # The answer got lost, and the owner tries again: the page learns what came of the first one, and nothing runs twice.
    status, again = phone(f"/c/{got['id']}/options", **key)
    assert status == 403 and again["state"] == st.DONE and len(asked) == 2
    assert "state" not in phone(f"/c/{got['id']}/options", token="x" * 43)[1]


def test_the_pages_put_everything_in_as_text_and_the_buttons_last():
    assert not re.search(r"innerHTML|outerHTML|insertAdjacent|document\.write|eval\(", pages.SCRIPT)
    assert "script-src 'self'" in pages.PAGE_HEADERS["Content-Security-Policy"]
    for page, approve in ((pages.REVIEW_PAGE, "Approve"), (pages.APPROVE_PAGE, "Approve with your passkey")):
        order = [page.index(part) for part in ('id="says"', 'id="covers"', 'id="texts"', 'id="details"', 'id="waiting"', 'id="left"', 'id="ok" disabled', 'id="no" disabled')]
        assert order == sorted(order) and f">{approve}</button>" in page and ">Deny</button>" in page


def test_after_is_one_line_from_the_settings():
    base = {"tier": "B", "argv": ["run"]}
    assert config._action("a", {**base, "after": "It runs."}, {}).after == "It runs."
    for bad in ("two\nlines", "x" * 301, 3):
        with pytest.raises(config.ConfigError):
            config._action("a", {**base, "after": bad}, {})
