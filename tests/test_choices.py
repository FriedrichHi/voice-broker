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
    line = sessions.line(dict(agent="codex", name="docs", gen="0" * 16, thread="-", folder=str(repo)))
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
