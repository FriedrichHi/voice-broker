# How to write a policy

You only need this for the Linux service. The desktop version on Windows, macOS and Linux has a [settings page](setup-ui.md) and a built-in list of actions, and doesn't read this file.

The policy is one TOML file. An action that isn't in it doesn't exist for the assistant. The broker reads the file again for every request. Changing it closes all windows and voids every request that still waits, also if you change it back. Settings of the notification itself need a restart.

Start from [examples/broker.toml](../examples/broker.toml). For coding sessions there is [examples/worker.toml](../examples/worker.toml).

## An action

```toml
[actions."web.restart"]
tier = "B"
host = "web"
argv = ["/usr/bin/systemctl", "restart", "example.service"]
description = "Restart the example website"
```

| Field | Meaning |
| --- | --- |
| `tier` | `A` runs at once, `B` needs a tap, `C` a tap and a passkey. Without it the action gets the level under `[levels]` |
| `kind` | what the action does, if it is one of these: `outside` sends something out, `delete` deletes something, `pay` spends money |
| `argv` | the command as a fixed list. On another machine every element is quoted for its login shell. On a Windows machine the first element is a `.ps1` script or a program, never a `.cmd` or `.bat` file |
| `host` | a machine from `[hosts]`, reached over SSH. Without it the command runs where the broker runs |
| `params` | values the assistant may fill in, each with a kind. `"{name}"` in `argv` stands for the whole element |
| `description` | shown in the list. Its first sentence is what the phone shows |
| `says`, `label` | better words for the phone, if the description isn't enough. The page keeps the exact request of a level B action behind **Details** only if `says` names every value that isn't free text, as `{param}`, or `{target}` for a session that `resolve` found, and the action has no `host`. Otherwise it shows everything from the start |
| `after` | what the page says once an approved action went well, for example how to stop it |
| `resolve` | a command that only looks, and prints one line saying which session or process is meant. It runs before you are asked, so it must not change anything. The phone shows that line, and `argv` gets it as `"{resolved}"` |
| `own_tap` | `true` means no window may ever cover this action |

**Kinds of values:** `session`, `sessions`, `text`, `number`, `minutes`, `pid`, `folder`, `path`, `repo`, `pr`, `digest`. A value that doesn't fit is refused before your phone hears about it. Only `text` is free, up to 20,000 characters, and the phone always sets it apart from Voice Broker's own words. It may start with a dash, so if your program reads options, put `"--"` before `"{text}"`.

## Levels by kind

```toml
[levels]
other = "C"      # an action without a tier and without a kind
outside = "C"
delete = "C"
pay = "C"
```

These are the starting values, so you can leave the table out. An action that names its own `tier` keeps it. That way you decide once for everything that deletes, for example, and a new action that you forgot to give a level needs your passkey, unless you lower `other`.

A lower level is your choice, and nothing is refused. Level A means that whoever steers your assistant can do it, as often as `max_instant_per_hour` allows. Level B means that one tap is enough, and everybody who can read your ntfy topic can give it. When it starts, the service says in one sentence each which free commands, marked actions and actions without a level of their own need less than your passkey, and which of them a window can cover.

## A window

```toml
[actions."demo.window"]
tier = "B"
params = { minutes = "minutes", sessions = "sessions" }
window = ["demo.preview"]
max_minutes = 30
description = "Allow previews for a named session"
```

`window` lists the level B actions it covers. A request for more than `max_minutes` is refused. More than 120 minutes always takes a passkey and named sessions. The assistant can also ask for `all` sessions, and the phone then says so. A window lets 60 actions through unless you set `max_per_window`, then the phone is asked again, unless another open window covers the request.

Give the assistant a way to stop:

```toml
[actions."demo.stop"]
tier = "A"
internal = "stop_windows"
description = "Close all session windows"
```

## Addresses and limits

| `[broker]` | Meaning |
| --- | --- |
| `approval_url` | what the phone opens, without a path. With a proxy: its HTTPS address. A loopback address is refused, because on the phone it would mean the phone |
| `listen` | where this machine waits for that proxy, for example port 8790 on the loopback address |
| `passkey_url`, `rp_id` | the same HTTPS address and its host name, needed for level C |
| `approval_seconds` | how long a request waits for you |
| `max_pending`, `max_per_hour` | how many requests may wait, and how many may ask you in an hour |
| `max_instant_per_hour` | how many actions may run without asking, level A and inside windows together |
| `max_per_window` | how many actions one window lets through |
| `timeout_seconds`, `output_cap` | how long a command may run, and how much of its output is kept |

`[ntfy]` holds the server, the topic and the path of the file with the token. `request_priority` (4) and `in_window_priority` (2) say how loud a request and a step in a window are, from 1 to 5. 1 and 2 are silent.

`[nudge]` and `[escalation]` control reminders while a request waits, with quiet hours. Reminders never have buttons.

## Rules of thumb

- Level A only for things you wouldn't mind if anybody triggered them a hundred times, and whose output you wouldn't mind in a chat.
- One action for one thing. "Deploy the staging site" is a good action, "run a script" isn't.
- Interrupting stays out of windows, so it always gets your attention.
- There is a `[free]` table for free-form commands. The examples leave it out, and you should too unless it is level C on a machine you can lose.
