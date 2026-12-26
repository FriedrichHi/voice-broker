"""Action parameters, host PATH and the session-helper helper's rules."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest

from voice_broker import config, core, store as st
from voice_broker.audit import Audit

from voice_broker.runner import Result, remote_for_argv

from test_broker import TOML, Clock, FakeNotifier, FakeRunner, wait_settled

PARAM_TOML = TOML + """
[hosts.home]
address = "127.0.0.1"
user = "owner"
path = "/home/owner/.local/bin:/usr/bin:/bin"

[actions."home.read"]
tier = "A"
host = "home"
params = { session = "session" }
argv = ["/usr/local/libexec/voice-broker/session-helper", "read", "{session}"]

[actions."home.end"]
tier = "B"
host = "home"
params = { pid = "pid" }
argv = ["/usr/local/libexec/voice-broker/session-helper", "end", "{pid}"]

[actions."home.message"]
tier = "B"
host = "home"
params = { session = "session", text = "text" }
argv = ["/usr/local/libexec/voice-broker/session-helper", "message", "{session}", "{text}"]

[actions."home.stop"]
tier = "B"
host = "home"
params = { session = "session" }
resolve = ["/usr/local/libexec/voice-broker/session-helper", "resolve", "{session}", "end"]
argv = ["/usr/local/libexec/voice-broker/session-helper", "end", "{resolved}"]

[actions."home.tell"]
tier = "B"
host = "home"
params = { session = "session", text = "text" }
resolve = ["/usr/local/libexec/voice-broker/session-helper", "resolve", "{session}", "message"]
argv = ["/usr/local/libexec/voice-broker/session-helper", "message", "{resolved}", "{text}"]

[hosts.laptop]
address = "192.0.2.10"
user = "owner"
shell = "powershell"

[actions."laptop.start"]
tier = "B"
host = "laptop"
params = { folder = "folder", name = "session" }
argv = ["C:/Program Files/voice-broker/session-helper.ps1", "start", "{folder}", "{name}"]

[free.home_exec]
host = "home"
tier = "C"
"""




@pytest.fixture
def pworld(tmp_path: Path):
    cfg_file = tmp_path / "broker.toml"
    cfg_file.write_text(PARAM_TOML)
    runner, notifier, clock = FakeRunner(), FakeNotifier(), Clock()
    broker = core.Broker(lambda: config.load(cfg_file), st.Store(tmp_path / "b.db"), runner, notifier,
                         Audit(tmp_path / "audit.jsonl"), tmp_path / "STOP", clock)
    return broker, runner, notifier, clock, tmp_path


def act(broker: core.Broker, target: str, params: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    req: dict[str, Any] = {"kind": "action", "target": target, **extra}
    if params is not None:
        req["params"] = params
    return broker.request(req, "voice")


# -- settings -------------------------------------------------------------------------------------

def parse(extra: str) -> config.Config:
    return config.parse(__import__("tomllib").loads(TOML + extra), "v")


def test_params_must_match_the_placeholders():
    with pytest.raises(config.ConfigError):
        parse('[actions.x]\ntier = "A"\nparams = { pid = "pid" }\nargv = ["kill"]\n')
    with pytest.raises(config.ConfigError):
        parse('[actions.x]\ntier = "A"\nargv = ["kill", "{pid}"]\n')
    with pytest.raises(config.ConfigError):
        parse('[actions.x]\ntier = "A"\nparams = { pid = "shell" }\nargv = ["kill", "{pid}"]\n')


def test_a_host_path_must_be_plain_absolute_directories():
    for bad in ('"bin:/usr/bin"', '"/usr/bin;rm -rf /"', '"/usr/bin $(id)"'):
        with pytest.raises(config.ConfigError):
            parse(f'[hosts.h]\naddress = "192.0.2.4"\nuser = "u"\npath = {bad}\n')
    with pytest.raises(config.ConfigError):
        parse('[hosts.h]\naddress = "192.0.2.4"\nuser = "u"\nshell = "powershell"\npath = "/usr/bin"\n')


def test_the_catalogue_lists_params(pworld):
    broker, *_ = pworld
    actions = {a["name"]: a for a in broker.catalogue()["actions"]}
    assert actions["home.message"]["params"] == {"session": "session", "text": "text"}
    assert "params" not in actions["status.uptime"]


# -- requests -------------------------------------------------------------------------------------

def test_a_param_becomes_one_argv_element_with_the_host_path(pworld):
    broker, runner, *_ = pworld
    out = act(broker, "home.read", {"session": "sample-b9"})
    assert out["state"] == st.DONE
    remote = runner.calls[0][-1]
    assert remote == ("PATH=/home/owner/.local/bin:/usr/bin:/bin; export PATH; "
                      "/usr/local/libexec/voice-broker/session-helper read sample-b9")


def test_a_free_command_on_a_host_with_path_gets_it_and_shows_it(pworld):
    broker, _, notifier, *_ = pworld
    broker.passkeys = type("P", (), {"registered": lambda self: ["k"]})()
    act_out = broker.request({"kind": "free", "target": "home_exec", "command": "claude --version"}, "voice")
    assert act_out["state"] == st.PENDING
    assert "PATH: /home/owner/.local/bin:/usr/bin:/bin" in notifier.sent[0][2]


@pytest.mark.parametrize("params,reason", [
    (None, "needs params"),
    ({}, "needs exactly"),
    ({"pid": "1", "extra": "x"}, "needs exactly"),
    ({"pid": "0"}, "not a valid pid"),
    ({"pid": "12; reboot"}, "not a valid pid"),
    ({"pid": 12}, "params must map"),
])
def test_bad_params_are_refused_before_anything_is_recorded(pworld, params, reason):
    broker, runner, notifier, *_ = pworld
    out = act(broker, "home.end", params)
    assert out["state"] == st.REFUSED and reason in out["say"] + str(out.get("reason", ""))
    assert not runner.calls and not notifier.sent


def test_session_names_cannot_start_an_option_or_carry_shell_text(pworld):
    broker, runner, *_ = pworld
    for bad in ("-rf", "--help", "a" * 81, "x$(id)", "x`id`", "x;y"):
        out = act(broker, "home.read", {"session": bad})
        assert out["state"] == st.REFUSED, bad
    assert not runner.calls


def test_an_action_without_params_refuses_them(pworld):
    broker, runner, *_ = pworld
    out = act(broker, "status.uptime", {"x": "1"})
    assert out["state"] == st.REFUSED and not runner.calls


def test_message_text_is_checked_and_shown_exactly(pworld):
    broker, runner, notifier, *_ = pworld
    assert act(broker, "home.message", {"session": "s1", "text": "hi‮evil"})["state"] == st.REFUSED
    assert act(broker, "home.message", {"session": "s1", "text": "x" * (core.MAX_PARAM_TEXT_CHARS + 1)})["state"] == st.REFUSED
    text = "Please stop the run; it's done.\nThanks"
    out = act(broker, "home.message", {"session": "s1", "text": text})
    assert out["state"] == st.PENDING
    details = notifier.sent[-1][2]
    assert f"{core.UNTRUSTED_START}\n{core.quoted(text)}\n{core.UNTRUSTED_END}" in details and "session: s1" in details


def test_approval_runs_exactly_the_params_that_were_shown(pworld):
    broker, runner, notifier, *_ = pworld
    out = act(broker, "home.message", {"session": "s1", "text": "it's 'quoted' $(not run)"})
    rec, token, _ = notifier.sent[-1]
    assert broker.decide(rec["id"], token, "approve")["ok"]
    assert wait_settled(broker, rec["id"])["state"] == st.DONE
    remote = runner.calls[-1][-1]
    assert remote.endswith("""session-helper message s1 'it'"'"'s '"'"'quoted'"'"' $(not run)'""")
    assert out["id"] == rec["id"]


def test_different_params_are_different_requests(pworld):
    broker, _, notifier, *_ = pworld
    a = act(broker, "home.end", {"pid": "111"}, idempotency_key="k1")
    b = act(broker, "home.end", {"pid": "222"}, idempotency_key="k1")
    assert a["state"] == st.PENDING and b["state"] == st.REFUSED
    first = notifier.sent[0][0]
    c = act(broker, "home.end", {"pid": "222"})
    assert notifier.sent[-1][0]["canonical_hash"] != first["canonical_hash"] and c["state"] == st.PENDING


# -- resolving the target before the owner is asked ------------------------------------------------------

LINE = "4242:9001 | sample-b9 | /home/owner/Projects/sample"


class ResolvingRunner(FakeRunner):
    """Answers a helper's `resolve` call with a line (or a refusal); everything else is `out`."""

    def __init__(self, line: str = LINE, exit_code: int = 0) -> None:
        super().__init__()
        self.line, self.resolve_exit = line, exit_code

    def run(self, argv: list[str], timeout: int, cap: int, stdin: bytes | None = None) -> Result:
        self.calls.append(argv)
        self.stdins.append(stdin)
        if " resolve " in argv[-1]:
            return Result(self.resolve_exit, self.line + "\n", 0.01, False)
        return Result(0, "out", 0.01, False)


@pytest.fixture
def rworld(tmp_path: Path):
    cfg_file = tmp_path / "broker.toml"
    cfg_file.write_text(PARAM_TOML)
    runner, notifier, clock = ResolvingRunner(), FakeNotifier(), Clock()
    broker = core.Broker(lambda: config.load(cfg_file), st.Store(tmp_path / "b.db"), runner, notifier,
                         Audit(tmp_path / "audit.jsonl"), tmp_path / "STOP", clock)
    return broker, runner, notifier, tmp_path


def test_the_phone_shows_the_resolved_target_and_the_approval_runs_exactly_it(rworld):
    broker, runner, notifier, _ = rworld
    out = act(broker, "home.stop", {"session": "sample-b9"})
    assert out["state"] == st.PENDING
    assert runner.calls[0][-1].endswith("session-helper resolve sample-b9 end")
    rec, token, details = notifier.sent[-1]
    assert f"Target, as found on that machine just now: {LINE}" in details
    assert json.loads(rec["command"]) == {"session": "sample-b9", "resolved": LINE}
    runner.line = "1:1 | someone else | /tmp"  # the target changes after the owner was asked
    assert broker.decide(rec["id"], token, "approve")["ok"]
    assert wait_settled(broker, rec["id"])["state"] == st.DONE
    assert len(runner.calls) == 2  # resolved once, before the approval; never again
    assert runner.calls[-1][-1].endswith(f"session-helper end '{LINE}'")


def test_a_message_carries_the_resolved_target_and_the_exact_text(rworld):
    broker, runner, notifier, _ = rworld
    act(broker, "home.tell", {"session": "4242", "text": "stop; it's enough"})
    rec, token, details = notifier.sent[-1]
    assert LINE in details and f"{core.UNTRUSTED_START}\n> stop; it's enough\n{core.UNTRUSTED_END}" in details
    broker.decide(rec["id"], token, "approve")
    wait_settled(broker, rec["id"])
    assert runner.calls[-1][-1].endswith(f"""session-helper message '{LINE}' 'stop; it'"'"'s enough'""")


def test_a_target_that_cannot_be_resolved_is_refused_and_nothing_is_recorded(rworld):
    broker, runner, notifier, _ = rworld
    runner.line, runner.resolve_exit = "2 sessions match 'dup'; use a pid: 7, 8", 2
    out = act(broker, "home.stop", {"session": "dup"})
    assert out["state"] == st.REFUSED and "2 sessions match" in out["say"]
    assert not notifier.sent and len(runner.calls) == 1


@pytest.mark.parametrize("line", ["two\nlines", "x" * 901, "", "tab\there", "hidden\u202eevil"])
def test_an_odd_resolve_answer_is_refused(rworld, line):
    broker, runner, notifier, _ = rworld
    runner.line = line
    assert act(broker, "home.stop", {"session": "s1"})["state"] == st.REFUSED
    assert not notifier.sent


def test_a_caller_cannot_supply_the_resolved_target(rworld):
    broker, runner, notifier, _ = rworld
    out = act(broker, "home.stop", {"session": "s1", "resolved": "1:1 | init | /"})
    assert out["state"] == st.REFUSED and not runner.calls and not notifier.sent


def test_bad_params_are_refused_before_the_target_machine_is_asked(rworld):
    broker, runner, _, _ = rworld
    assert act(broker, "home.stop", {"session": "x; reboot"})["state"] == st.REFUSED
    assert act(broker, "home.stop", None)["state"] == st.REFUSED
    assert not runner.calls


def test_the_kill_switch_stops_resolving_too(rworld):
    broker, runner, _, tmp_path = rworld
    (tmp_path / "STOP").touch()
    assert act(broker, "home.stop", {"session": "s1"})["state"] == st.REFUSED
    assert not runner.calls


def test_resolving_is_capped_like_requests(rworld):
    broker, runner, _, _ = rworld
    runner.resolve_exit = 2  # refused lookups are not recorded, so they need their own cap
    cap = broker.load_config().max_per_hour
    for _ in range(cap + 10):
        act(broker, "home.stop", {"session": "s1"})
    assert len(runner.calls) == cap


def test_a_stored_request_with_a_tampered_target_does_not_run(rworld):
    broker, *_ = rworld
    cfg = broker.load_config()
    for command in ('{"session":"s1"}', '{"session":"s1","resolved":"a\\nb"}', '{"resolved":"x"}'):
        with pytest.raises(core.RequestError):
            core.build_plan(cfg, {"kind": "action", "target": "home.stop", "command": command})


def test_resolve_settings_are_checked():
    ok = '[actions.x]\ntier = "B"\nparams = { s = "session" }\nresolve = ["h", "resolve", "{s}"]\nargv = ["h", "end", "{resolved}"]\n'
    assert parse(ok).actions["x"].resolve == ("h", "resolve", "{s}")
    for bad in (
        '[actions.x]\ntier = "B"\nparams = { s = "session" }\nresolve = ["h", "{s}"]\nargv = ["h", "{s}"]\n',  # no {resolved}
        '[actions.x]\ntier = "B"\nparams = { s = "session" }\nresolve = ["h"]\nargv = ["h", "{resolved}", "{s}"]\n',  # resolve ignores params
        '[actions.x]\ntier = "B"\nresolve = ["h"]\nargv = ["h", "{resolved}"]\n',  # no params
        '[actions.x]\ntier = "B"\nparams = { resolved = "session" }\nargv = ["h", "{resolved}"]\n',  # reserved name
        '[actions.x]\ntier = "B"\nparams = { s = "session" }\nargv = ["h", "{s}", "{resolved}"]\n',  # {resolved} without resolve
        '[actions.x]\ntier = "B"\nparams = { s = "session", t = "text" }\nresolve = ["h", "{s}"]\nargv = ["h", "{resolved}"]\n',  # t unused
    ):
        with pytest.raises(config.ConfigError):
            parse(bad)


def test_a_folder_is_an_absolute_path_with_forward_slashes(rworld):
    broker, runner, notifier, _ = rworld
    good = "C:/Users/owner/Workspace/My files/1 - Projects/Example Project"
    assert act(broker, "laptop.start", {"folder": good, "name": "voice-1"})["state"] == st.PENDING
    for bad in ("GitHub/x", "C:\\Users\\owner", "C:/Users/owner/../Public", "/home/owner/$(id)", "C:/x;y", "C:/" + "a" * 200):
        assert act(broker, "laptop.start", {"folder": bad, "name": "voice-1"})["state"] == st.REFUSED, bad
    assert len(notifier.sent) == 1 and not runner.calls


# -- PowerShell hosts: arguments are data ------------------------------------------------------------

def unpack_args(stdin: bytes) -> list[str]:
    """The argument list a PowerShell host is sent on standard input."""
    assert stdin.isascii() and stdin.endswith(b"\n") and stdin.count(b"\n") == 1
    return json.loads(base64.b64decode(stdin.strip()))


def powershell_script_and_args(remote: str, stdin: bytes | None) -> tuple[str, list[str]]:
    """The script a PowerShell host is sent, and the argument list it reads from standard input."""
    script = base64.b64decode(remote.split()[-1]).decode("utf-16-le")
    assert stdin is not None
    return script, unpack_args(stdin)


def test_powershell_arguments_travel_as_data_never_as_script_text():
    host = config.Host("laptop", "192.0.2.10", "owner", shell="powershell")
    # PowerShell reads the typographic quotes U+2018, U+2019, U+201A and U+201B as string
    # delimiters, so none of these may ever reach the script itself
    nasty = ("C:\\Program Files\\voice-broker\\session-helper.ps1", "message",
             "7:9 | it\u2019s; whoami; # | C:\\x", "ok\u2018\u2019\u201a\u201b; whoami; #", "'; whoami; '",
             "-Second", "$(whoami) `whoami` \u201cq\u201d", "line\nbreak")
    remote, stdin = remote_for_argv(host, nasty)
    script, args = powershell_script_and_args(remote, stdin)
    assert args == list(nasty)
    assert script.isascii()
    for part in ("whoami", "\u2019", "-Second", "session-helper", "FromBase64String('"):
        assert part not in script
    # the script is the same whatever the arguments: nothing they contain reaches the command line
    assert remote == remote_for_argv(host, ("x.ps1",))[0]
    # PowerShell by its full path, and system modules only before the first module command
    assert remote.startswith("C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe -NoProfile ")
    assert script.startswith("$env:PSModulePath = ") and script.index("PSModulePath") < script.index("ConvertFrom-Json")


def test_an_approved_laptop_action_runs_with_exactly_the_shown_values(rworld):
    broker, runner, notifier, _ = rworld
    folder = "C:/Users/owner/GitHub/x (old)"
    act(broker, "laptop.start", {"folder": folder, "name": "voice-1"})
    assert "folder: C:/Users/owner/GitHub/x (old)" in notifier.sent[-1][2] and "name: voice-1" in notifier.sent[-1][2]
    rec, token, _ = notifier.sent[-1]
    broker.decide(rec["id"], token, "approve")
    wait_settled(broker, rec["id"])
    _, args = powershell_script_and_args(runner.calls[-1][-1], runner.stdins[-1])
    assert args == ["C:/Program Files/voice-broker/session-helper.ps1", "start", folder, "voice-1"]


# -- session-helper helper -----------------------------------------------------------------------
