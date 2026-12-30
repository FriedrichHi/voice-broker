"""What the owner chooses: what each desktop action needs, how loud things are, and levels by kind in a policy file."""
import json
import os
import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path

import pytest

from voice_broker import config, core, dashboard, desktop, desktop_policy as policy, notify, workflow
from voice_broker.workers import managed_sessions as sessions

BASE = Path(__file__).parents[1]
EXAMPLE = (BASE / "examples/broker.toml").read_text(encoding="utf-8")
ROWS = {"levelStart": ["start_{}_session"], "levelMessage": ["message_{}_session"], "levelInterrupt": ["interrupt_{}_session"],
        "levelEnd": ["end_{}_session"], "levelRead": ["read_{}_answer", "read_{}_transcript"], "levelList": ["{}_sessions"]}
AGENTS = ("codex", "hermes")


@pytest.fixture
def panel(tmp_path, monkeypatch):
    for k in ("OPTIONS", "STATE", "REPO", "TOOLS"):
        monkeypatch.setattr(sessions, k, getattr(sessions, k))
    root = tmp_path.resolve() / "Private"
    desktop.initialize(root)
    return dashboard.Panel(root)


def table(**prefs):
    return policy.actions(set(AGENTS), "/srv/website", prefs={**workflow.DEFAULTS, **prefs})


def names(key):
    return {"worker." + n.format(agent) for n in ROWS[key] for agent in AGENTS}


def test_at_first_everything_needs_what_it_always_did():
    tiers = {name: action["tier"] for name, action in table().items()}
    assert {n for n, t in tiers.items() if t == "A"} == names("levelRead") | names("levelList") | {"desktop.status", "worker.stop"}
    assert {n for n, t in tiers.items() if t == "C"} == {"desktop.verify"}
    assert set(table()["worker.window"]["window"]) == names("levelStart") | names("levelMessage") | names("levelEnd")
    assert workflow.DEFAULTS["askLoud"] == notify.HIGH_PRIORITY == config.DEFAULT_REQUEST_PRIORITY
    assert workflow.DEFAULTS["remindLoud"] == config.DEFAULT_NUDGE_PRIORITY
    assert workflow.DEFAULTS["waiting"] == config.DEFAULT_MAX_PENDING and workflow.DEFAULTS["windowSteps"] == config.DEFAULT_MAX_PER_WINDOW


@pytest.mark.parametrize("key", ROWS)
def test_each_choice_changes_its_own_actions_and_nothing_else(key):
    before = table()
    for choice, tier in (("nothing", "A"), ("tap", "B"), ("passkey", "C")):
        after = table(**{key: choice})
        for name in before:
            assert after[name]["tier"] == (tier if name in names(key) else before[name]["tier"]), (name, choice)
        # a window covers only what takes a tap, and never interrupting or reading
        covered = {n for k in ("levelStart", "levelMessage", "levelEnd") if (choice if k == key else "tap") == "tap" for n in names(k)}
        assert set(after["worker.window"]["window"]) == covered


def test_with_nothing_that_takes_a_tap_there_is_no_window():
    assert "worker.window" not in table(levelStart="nothing", levelMessage="passkey", levelEnd="nothing")
    assert table(levelWindow="passkey")["worker.window"]["tier"] == "C"


def test_a_window_can_never_be_set_to_nothing(panel):
    with pytest.raises(ValueError):
        workflow.validate(dict(workflow.DEFAULTS, levelWindow="nothing"))


def test_settings_from_before_are_read_and_mean_the_same(panel):
    old = {k: v for k, v in workflow.DEFAULTS.items() if k not in workflow.LATER}
    workflow.save_private(panel.root / "workflow.json", dict(old, ceiling=15, history="clear-on-end"))
    assert workflow.load(panel.root) == dict(workflow.DEFAULTS, ceiling=15, history="clear-on-end")
    for wrong in ({**old, "levelStart": "never"}, {**old, "unknown": 1}, {k: v for k, v in old.items() if k != "ceiling"}, []):
        workflow.save_private(panel.root / "workflow.json", wrong)
        with pytest.raises(ValueError):
            workflow.load(panel.root)


def test_no_level_travels_in_a_settings_file():
    assert not set(workflow.LATER) & set(workflow.PORTABLE)
    assert not set(workflow.LATER) & set(workflow.export(workflow.DEFAULTS)["preferences"])


def save(panel, **changes):
    prefs = workflow.load(panel.root)
    return panel.act(dict(op="save", prefs={**prefs, **changes}, revision=dashboard.revision(prefs)))


def add_passkey(root):
    with closing(sqlite3.connect(root / "passkeys.db")) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS passkeys(id TEXT PRIMARY KEY, public_key BLOB, sign_count INTEGER, created REAL)")
        db.execute("INSERT INTO passkeys VALUES('k',x'00',0,0)")


@pytest.mark.parametrize("key", workflow.LEVELS)
def test_the_passkey_can_be_chosen_once_there_is_one(panel, key):
    with pytest.raises(ValueError, match="no passkey yet"):
        save(panel, **{key: "passkey"})
    assert workflow.load(panel.root) == workflow.DEFAULTS
    save(panel, **{key: "nothing" if key != "levelWindow" else "tap"}, reminders=5)     # anything else needs none
    add_passkey(panel.root)
    assert save(panel, **{key: "passkey"})["prefs"][key] == "passkey"


def test_a_lost_passkey_does_not_keep_other_settings_from_being_saved(panel):
    add_passkey(panel.root)
    save(panel, levelStart="passkey")
    os.unlink(panel.root / "passkeys.db")
    assert save(panel, levelStart="passkey", reminders=5)["prefs"]["reminders"] == 5
    assert save(panel, levelStart="tap")["prefs"]["levelStart"] == "tap"


def test_every_new_setting_reaches_the_broker(panel, tmp_path, monkeypatch):
    repo = tmp_path.resolve() / "website"
    repo.mkdir()
    monkeypatch.setattr(policy, "check_tools", lambda tools, agents=None: None)
    monkeypatch.setattr(sessions, "configure", lambda *a: None)
    monkeypatch.setattr(sessions, "validate_folder", lambda folder, root: Path(folder))
    (panel.root / "ntfy-token").write_text("dummy")
    data = json.loads((panel.root / "desktop.json").read_bytes())
    data.update(tools={"git": "/usr/bin/git", "codex": "/usr/bin/codex"}, workspace=str(repo),
                phone=dict(approval="https://phone.example.org", ntfy="https://notify.example.org", topic="voice-sample"))
    (panel.root / "desktop.json").write_text(json.dumps(data))
    prefs = dict(workflow.DEFAULTS, levelStart="nothing", levelRead="tap", waiting=1, windowSteps=10, askLoud=2, remindLoud=3)
    cfg = policy.load(panel.root, prefs)
    assert cfg.actions["worker.start_codex_session"].tier == "A" and cfg.actions["worker.read_codex_answer"].tier == "B"
    assert (cfg.max_pending, cfg.max_per_window, cfg.request_priority, cfg.nudge.priority) == (1, 10, 2, 3)
    assert cfg.policy_version != policy.load(panel.root, workflow.DEFAULTS).policy_version      # so windows and waiting requests end
    line = sessions.line(dict(agent="codex", name="docs", gen="0" * 16, thread="-", folder=repo.as_posix()))
    plan = core.build_plan(cfg, dict(kind="action", target="worker.read_codex_answer",
                                     command=core.params_command(dict(session="docs", part="1", resolved=line))))
    assert plan.tier == "B" and "docs" in plan.label and "part 1" in plan.says and "worker." not in plan.label and plan.argv[1] == line


def test_only_a_request_follows_its_loudness(tmp_path, monkeypatch):
    sent = []
    phone = notify.NtfyNotifier("https://notify.example.org", "t", tmp_path / "x", "https://phone.example.org", "https://phone.example.org", 1)
    monkeypatch.setattr(phone, "_post", sent.append)
    for tier in ("B", "C"):
        phone.send({"id": "a", "kind": "action", "target": "x", "tier": tier}, "T", "details", label="x")
    phone.urgent("t", "x")
    assert [m["priority"] for m in sent] == [1, 1, 5] and sent[0]["actions"]


# -- the policy file ------------------------------------------------------------------------------------------------

def parsed(extra: str):
    return config.parse(tomllib.loads(EXAMPLE + extra), "v")


def action(name: str, *lines: str) -> str:
    return "\n".join(["", f'[actions."{name}"]', 'argv = ["/usr/bin/printf", "x"]', *lines, ""])


@pytest.mark.parametrize("kind", ["", *config.KINDS])
def test_an_action_without_a_level_needs_the_passkey_until_its_owner_says_otherwise(kind):
    new = action("demo.new", *([f'kind = "{kind}"'] if kind else []))
    assert parsed(new).actions["demo.new"].tier == "C"
    for tier in config.TIERS:
        cfg = parsed(f'\n[levels]\n{kind or "other"} = "{tier}"\n' + new + action("demo.own", 'tier = "B"'))
        assert cfg.actions["demo.new"].tier == tier and cfg.actions["demo.own"].tier == "B"
        assert {n: a.tier for n, a in cfg.actions.items() if n in parsed("").actions} == {n: a.tier for n, a in parsed("").actions.items()}


@pytest.mark.parametrize("wrong", ['\n[levels]\ndelete = "D"\n', '\n[levels]\nerase = "C"\n', '\n[levels]\ndelete = 1\n',
                                   action("demo.new", 'kind = "harmless"'), action("demo.new", 'kind = ""'), action("demo.new", 'tier = ""')])
def test_a_slip_in_the_levels_keeps_the_service_from_starting(wrong):
    with pytest.raises(config.ConfigError):
        parsed(wrong)


def test_a_looser_choice_is_said_in_one_sentence_and_not_refused():
    assert config.looser(parsed("")) == []
    assert config.looser(parsed(action("demo.erase", 'kind = "delete"'))) == []
    once, = config.looser(parsed(action("demo.erase", 'kind = "delete"', 'tier = "A"')))
    assert once.startswith("demo.erase deletes something and runs without asking you")
    tap, = config.looser(parsed(action("demo.mail", 'kind = "outside"', 'tier = "B"')))
    assert "sends something out and needs only a tap" in tap
    said = config.looser(parsed(action("demo.mail", 'kind = "outside"', 'tier = "B"')
                                + '\n[actions."demo.more"]\ntier = "B"\nparams = { minutes = "minutes", sessions = "sessions" }\n'
                                  'window = ["demo.mail"]\n'))
    assert len(said) == 2 and "a window can cover it" in said[1]


def test_a_free_command_below_the_passkey_is_said_too():
    host = '\n[hosts.box]\naddress = "box.example.org"\nuser = "demo"\n\n[free.box_exec]\nhost = "box"\ntier = "%s"\n'
    assert config.looser(parsed(host % "C")) == []
    assert "can run anything on box and runs without asking you" in config.looser(parsed(host % "A"))[0]


def test_the_loudness_of_a_request_is_a_whole_number_from_1_to_5():
    where = 'topic = "replace-with-private-topic"'
    assert config.parse(tomllib.loads(EXAMPLE), "v").request_priority == 4
    assert config.parse(tomllib.loads(EXAMPLE.replace(where, where + "\nrequest_priority = 2")), "v").request_priority == 2
    for wrong in ("0", "6", "true", '"4"'):
        with pytest.raises(config.ConfigError):
            config.parse(tomllib.loads(EXAMPLE.replace(where, where + "\nrequest_priority = " + wrong)), "v")


# -- texts and limits that follow the choices ------------------------------------------------------------------------------

@pytest.mark.parametrize("agent", AGENTS)
@pytest.mark.parametrize("cmd", ["answer", "transcript"])
def test_an_approved_read_never_shows_a_later_session_of_that_name(tmp_path, monkeypatch, agent, cmd):
    monkeypatch.setattr(sessions, "STATE", tmp_path)
    monkeypatch.setattr(sessions, "launch", lambda turn: None)
    folder = str(tmp_path)
    with closing(sessions.database()) as db:
        def run(*args):
            return sessions.dispatch(db, [f"{agent}-{args[0]}", *args[1:]], lambda p: Path(p))
        run("start", folder, "docs", "first task")
        line = run("resolve", "docs", "read")
        assert run(cmd, line, "1") == run(cmd, "docs", "1")
        with db:
            db.execute("DELETE FROM sessions")
        run("start", folder, "docs", "second task")
        assert run(cmd, "docs", "1")
        with pytest.raises(ValueError):
            run(cmd, line, "1")


def test_reading_looks_its_session_up_only_if_it_has_to_ask():
    free, asked = table()["worker.read_codex_answer"], table(levelRead="tap")["worker.read_codex_answer"]
    assert free["argv"][1] == "{session}" and "resolve" not in free
    assert asked["argv"][1] == "{resolved}" and asked["resolve"][-1] == "read"
    for part in ("answer", "transcript"):       # two parts that wait can be told apart
        assert "{part}" in table(levelRead="tap")[f"worker.read_codex_{part}"]["label"]


def test_the_assistant_is_only_told_of_windows_that_can_exist():
    say = lambda **prefs: workflow.instructions(dict(workflow.DEFAULTS, **prefs))  # noqa: E731
    assert "named window of 60 minutes" in say() and "named window" in say(levelStart="nothing", levelEnd="passkey")
    assert "Windows disabled" in say(levelStart="nothing", levelMessage="passkey", levelEnd="nothing")
    assert "Windows disabled" in say(codex=False, hermes=False)
    assert "Windows disabled" in workflow.instructions(dict(workflow.DEFAULTS, codex=False), ["codex"])


def test_a_start_says_that_interrupting_asks_only_if_it_does():
    assert "That needs your yes, too" in table()["worker.start_codex_session"]["after"]
    assert "needs your yes" not in table(levelInterrupt="nothing")["worker.start_codex_session"]["after"]


@pytest.mark.parametrize("tier,said", [("A", 1), ("B", 1), ("C", 0)])
def test_a_lower_level_for_all_others_is_said_too(tier, said):
    lines = config.looser(parsed(f'\n[levels]\nother = "{tier}"\n' + action("demo.new")))
    assert len(lines) == said and all(line.startswith("demo.new names no level of its own") for line in lines)


def test_a_window_over_an_action_without_a_level_is_said():
    window = ('\n[actions."demo.more"]\ntier = "B"\nparams = { minutes = "minutes", sessions = "sessions" }\n'
              'window = ["demo.new"]\n')
    assert "a window can cover it" in config.looser(parsed('\n[levels]\nother = "B"\n' + action("demo.new") + window))[1]


@pytest.mark.parametrize("kind", ['["delete"]', "1", "{ a = 1 }"])
def test_a_kind_of_the_wrong_type_is_named_as_the_mistake(kind):
    with pytest.raises(config.ConfigError, match="demo.new.kind"):
        parsed(action("demo.new", f"kind = {kind}"))


def test_a_changed_loudness_asks_for_a_restart_like_the_rest_of_the_notification():
    where = 'topic = "replace-with-private-topic"'
    louder = config.parse(tomllib.loads(EXAMPLE.replace(where, where + "\nrequest_priority = 5")), "v")
    assert core.transport_of(louder) != core.transport_of(parsed(""))


# -- a change of the settings while something is on its way ------------------------------------------------------------------

LOOK = action("demo.look", 'tier = "B"', 'params = { session = "session" }', 'resolve = ["/usr/bin/printf", "{session}"]').replace(
    '["/usr/bin/printf", "x"]', '["/usr/bin/printf", "{resolved}"]')


class Desk:
    """A real broker with a phone and commands that only take notes, and settings that can change at any moment."""

    def __init__(self, root):
        from voice_broker.audit import Audit
        from voice_broker.runner import Result
        from voice_broker.store import Store
        self.version, self.sent, self.ran, self.nudges, self.looking = "one", [], [], [], lambda: None
        desk = self

        class Phone:
            def send(self, approval, token, *a, **k):
                desk.sent.append((approval["id"], token))
                return "title"

            def nudge(self, title, text, priority=5):
                desk.nudges.append(title)

            urgent = nudge

        class Runner:
            def run(self, argv, timeout, cap, stdin=None):
                if argv[-1] == "docs":
                    desk.looking()
                    return Result(0, "found docs", 0, False)
                desk.ran.append(argv)
                return Result(0, "ok", 0, False)

        self.broker = core.Broker(self.load, Store(root / "b.db"), Runner(), Phone(), Audit(root / "a.jsonl"), root / "STOP")

    def load(self):
        return config.parse(tomllib.loads(EXAMPLE + LOOK + action("demo.free", 'tier = "A"', 'params = { session = "session" }',
                                                                  'resolve = ["/usr/bin/printf", "{session}"]').replace(
            '["/usr/bin/printf", "x"]', '["/usr/bin/printf", "{resolved}"]')), self.version)

    def ask(self, target="demo.preview", **params):
        return self.broker.request(dict(kind="action", target=target, params=params or {"name": "docs"}), "test")


def test_a_request_of_older_settings_never_takes_the_place_of_a_newer_one(tmp_path):
    desk = Desk(tmp_path)
    newer = []

    def change():
        desk.looking = lambda: None
        desk.version = "two"
        newer.append(desk.ask())
    desk.looking = change
    assert desk.ask("demo.look", session="docs")["state"] == "refused"
    assert desk.broker.store.get(newer[0]["id"])["state"] == "pending" and len(desk.sent) == 1


def test_requests_of_older_settings_take_up_no_place_and_remind_nobody(tmp_path):
    from voice_broker.escalate import Escalator
    desk = Desk(tmp_path)
    old = [desk.ask()["id"] for _ in range(3)]
    assert desk.ask()["state"] == "refused"                         # three may wait
    escalator = Escalator(desk.load, desk.broker.store, desk.broker.notifier, desk.broker.audit, desk.broker.stop_flag,
                          clock=lambda: desk.broker.clock() + 70)
    desk.version = "two"
    assert escalator.tick() is None and desk.nudges == []
    assert desk.ask()["state"] == "pending"
    assert {desk.broker.store.get(i)["state"] for i in old} == {"cancelled"}


def test_a_tap_never_starts_what_was_asked_under_older_settings(tmp_path, monkeypatch):
    desk = Desk(tmp_path)
    desk.ask()
    get = desk.broker.store.get

    def change(ident):                                              # between reading the settings and the approval
        desk.version = "two"
        return get(ident)
    monkeypatch.setattr(desk.broker.store, "get", change)
    answer = desk.broker.decide(*desk.sent[0], "approve")
    assert not answer["ok"] and "settings changed" in answer["reason"] and desk.ran == []


def test_an_approved_command_looks_once_more_before_it_starts(tmp_path):
    desk = Desk(tmp_path)
    asked = desk.ask()
    desk.broker.store.transition(asked["id"], "pending", "approved")
    cfg = desk.load()
    plan = core.build_plan(cfg, dict(kind="action", target="demo.preview", command=core.params_command({"name": "docs"})))
    desk.version = "two"
    desk.broker._execute_approved(cfg, plan, asked["id"])
    assert desk.broker.store.get(asked["id"])["state"] == "cancelled" and desk.ran == []


def test_look_ups_for_what_runs_at_once_leave_the_others_their_places(tmp_path):
    desk = Desk(tmp_path)
    limit = desk.load().max_per_hour
    for _ in range(limit + 1):
        assert desk.ask("demo.free", session="docs")["state"] != "refused"
    assert desk.ask("demo.look", session="docs")["state"] == "pending"


def test_a_settings_file_that_breaks_leaves_no_approved_command_hanging(tmp_path):
    desk = Desk(tmp_path)
    asked = desk.ask()
    desk.broker.store.transition(asked["id"], "pending", "approved")
    cfg = desk.load()
    plan = core.build_plan(cfg, dict(kind="action", target="demo.preview", command=core.params_command({"name": "docs"})))
    desk.broker.load_config = lambda: tomllib.loads("not = = toml")
    desk.broker._execute_approved(cfg, plan, asked["id"])
    assert desk.broker.store.get(asked["id"])["state"] == "cancelled" and desk.ran == []


def test_going_back_to_earlier_settings_revives_no_request(tmp_path):
    from voice_broker.escalate import Escalator
    desk = Desk(tmp_path)
    desk.ask()
    escalator = Escalator(desk.load, desk.broker.store, desk.broker.notifier, desk.broker.audit, desk.broker.stop_flag,
                          drop_outdated=desk.broker.drop_outdated_now)
    desk.version = "two"
    escalator.tick()
    desk.version = "one"
    assert not desk.broker.decide(*desk.sent[0], "approve")["ok"] and desk.ran == []


def window(desk, *actions, policy=None):
    desk.broker._windows["w"] = {"id": "w", "stop": "s", "actions": actions, "sessions": (), "until": desk.broker.clock() + 600,
                                 "policy": policy or desk.version, "used": 0}


def test_a_request_of_older_settings_closes_no_window_of_the_new_ones(tmp_path):
    desk = Desk(tmp_path)
    older = desk.load()
    desk.version = "two"
    window(desk, "demo.preview")
    assert [w["id"] for w in desk.broker._open_windows(older)] == ["w"]
    desk.version = "three"
    assert desk.broker._open_windows(older) == []


def test_look_ups_for_what_a_window_covers_leave_the_others_their_places(tmp_path):
    desk = Desk(tmp_path)
    window(desk, "demo.look")
    for _ in range(desk.load().max_per_hour + 1):
        assert desk.broker._resolve(desk.load(), desk.load().actions["demo.look"], {"session": "docs"}) == "found docs"
    desk.broker._windows.clear()
    assert desk.ask("demo.look", session="docs")["state"] == "pending"


def test_settings_that_cannot_be_read_for_a_moment_use_up_no_alert(tmp_path):
    import dataclasses
    from voice_broker.escalate import Escalator
    desk, reads = Desk(tmp_path), []

    def load():
        reads.append(1)
        if len(reads) == 2:
            raise OSError("busy")
        cfg = desk.load()
        return dataclasses.replace(cfg, nudge=dataclasses.replace(cfg.nudge, enabled=False),
                                   escalation=dataclasses.replace(cfg.escalation, after_minutes=(1,)))
    desk.ask()
    escalator = Escalator(load, desk.broker.store, desk.broker.notifier, desk.broker.audit, desk.broker.stop_flag,
                          clock=lambda: desk.broker.clock() + 70)
    with pytest.raises(OSError):
        escalator.tick()
    assert desk.nudges == [] and escalator.tick()["kind"] == "alert" and len(desk.nudges) == 1


def test_a_policy_file_put_back_is_not_the_one_from_before(tmp_path):
    path = tmp_path / "broker.toml"
    path.write_text(EXAMPLE, encoding="utf-8")
    first = config.load(path).policy_version
    assert config.load(path).policy_version == first                # reading it changes nothing
    kept = tmp_path / "kept.toml"
    path.rename(kept)
    path.write_text(EXAMPLE.replace("max_pending = 3", "max_pending = 2"), encoding="utf-8")
    second = config.load(path).policy_version
    path.unlink()
    path.write_text(EXAMPLE, encoding="utf-8")
    assert len({first, second, config.load(path).policy_version}) == 3


def test_a_window_that_ends_while_the_settings_are_read_is_over(tmp_path):
    desk = Desk(tmp_path)
    window(desk, "demo.preview")
    now, load = [desk.broker.clock()], desk.load
    desk.broker.clock = lambda: now[0]

    def slow():
        now[0] += 700
        return load()
    desk.broker.load_config = slow
    assert desk.broker._open_windows(load()) == []


def test_settings_that_break_cancel_what_a_window_let_in(tmp_path):
    desk = Desk(tmp_path)
    window(desk, "demo.preview")
    desk.broker.load_config = lambda: tomllib.loads("not = = toml")
    assert desk.broker._window_still_open("w") is False


def test_a_used_up_window_takes_no_look_ups_from_the_instant_ones(tmp_path):
    desk = Desk(tmp_path)
    window(desk, "demo.look")
    desk.broker._windows["w"]["used"] = desk.load().max_per_window
    desk.broker._resolve(desk.load(), desk.load().actions["demo.look"], {"session": "docs"})
    assert (len(desk.broker._resolves[True]), len(desk.broker._resolves[False])) == (0, 1)
