# Voice Broker

Voice Broker sits between an AI assistant and your own machines. The assistant can ask for things. Every action has a level: it runs at once, it waits for a tap on your phone, or it needs your passkey. On your own computer you set the broker up on a settings page. You only write a policy file by hand if you run it as a service on a Linux server.

I wanted to steer my coding sessions by voice, away from the desk. But a voice session normally has no access to my machines. This gives it access, within limits. The approvals aren't there because an agent could mishear me or get something wrong. I work with independent agents all day. The real risk is that somebody else drives them, by getting into a session or through instructions hidden in something it reads. Then the damage has to stay small. So the part that decides is a separate program, and the assistant has no button for approving its own request.

![You ask an assistant. It asks the broker for a named action. The broker looks up the action and its level, asks your phone if needed, runs the fixed command and sends back a receipt.](docs/request.svg)

**Status: experimental preview, for one person and their own machines.** It has had automated tests and code reviews, but no independent security audit. Please read [the limits](#limits) before you connect anything you care about.

## Start it with a click

On your own computer, for one person. Download the source ("Code", then "Download ZIP"), unpack it, and open the folder.

| | Do this |
| --- | --- |
| **Windows** | Double-click `Voice Broker.cmd`. Windows may warn because the file came from the internet: choose "More info", then "Run anyway". |
| **macOS** | Double-click `Voice Broker.command`. If macOS blocks it, open System Settings, "Privacy & Security", and choose "Open Anyway" there. Only do this if you downloaded it from this page. |
| **Linux** | Run `sh desktop/Linux.sh` in that folder. |

You need [Python](https://www.python.org/downloads/): 3.13 or newer on Windows, 3.13 on macOS, 3.12 or newer on Linux. The first start installs into a private folder of your user, adds an icon (Windows asks where, macOS puts it on the desktop, Linux in the app menu) and opens the settings page in your browser. At its top you see whether the broker is running, and start or stop it. From then on, use the icon.

No administrator rights, and nothing starts by itself when you sign in. Out of the box it can only report its own status. [The desktop guide](docs/desktop.md) says how to connect your assistant and your phone.

## Try it in a minute

A demo in the terminal, without installing anything, without keys and without a phone. You need Python 3.12 or newer (3.13 on Windows and macOS).

```sh
git clone https://github.com/FriedrichHi/voice-broker
cd voice-broker
python3 -m voice_broker.demo
```

On Windows use `py -3` instead of `python3`. You should see this:

```text
window {'minutes': '5', 'sessions': 'docs'} -> pending
Simulated phone approves a five-minute window for docs
preview {'name': 'docs'} -> done
preview {'name': 'release'} -> pending
stop {} -> done
preview {'name': 'docs'} -> pending
```

The decisions are the real ones. The phone and the command are simulated. The window covers `docs` but not `release`, and after Stop even `docs` has to ask again.

## The three levels

| Level | What it takes | Example |
| --- | --- | --- |
| **A** | nothing, it runs at once | list the sessions, read the last answer |
| **B** | one tap on your phone | start a coding session, send it a message, interrupt it |
| **C** | a tap and your passkey (fingerprint, face or device PIN) | actions of your own that you would not want to approve by accident |

Two more things make this usable for longer work:

- **Windows.** One tap can allow the listed level B actions for, say, 30 minutes and only for the sessions you name. Every step is still sent to your phone, with a Stop button. A window never covers level C.
- **Stop.** Closing windows never needs permission.

## What you set where

**On Windows, macOS or a Linux desktop: the settings page.** No policy file to write.

- Once, when you connect your phone: Codex, Hermes or both, one repository folder, your ntfy server and topic, and the address of the approval page.
- Whenever you like, with the broker stopped: switch a connected agent on or off, how long a window may be (none, or 10 to 120 minutes), whether it has to name its sessions, how long a request waits for you, how many may ask you in an hour, reminders, quiet hours, and how long records are kept.

**You can't change the level of an action there.** The desktop version comes with a fixed list of actions for coding sessions, and their levels are built in. Reading is level A. Starting, messaging, interrupting and ending a session are level B, and so is opening a window. **So in the desktop version no real action needs your passkey today, a tap is enough.** Only the passkey test is level C. You can't add your own actions either. To change the folder, the phone connection or which agents are connected, you set up a new profile.

**As a service on a Linux server: one file, written by hand.** There is no settings page for it. In return you decide everything: your own actions, the level of each one, what a window covers, and other machines over SSH. [How to write a policy](docs/policy.md) explains the file, and [examples/broker.toml](examples/broker.toml) is a harmless one to start from.

## What is in this repository, and what isn't

**In it:** the broker, a small MCP server with three tools (`ops_list`, `ops_run`, `ops_check`), phone approval through [ntfy](https://ntfy.sh) and a web page with passkeys, a settings page for the desktop, and an optional worker that runs Codex or Hermes sessions in one repository.

**Not in it:** the voice part. The broker has no microphone and no speech recognition. Any MCP client can use it. To talk to it from a phone you need a gateway that connects a voice assistant to your machine, for example [Claude Voice](https://github.com/roykollensvendsen/claude-voice), which is a separate project by other people.

## Install

**Linux** is the main platform. On Debian and Ubuntu install `python3-venv` first, otherwise the first line fails.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
```

Then choose one:

- **With the settings page**, for one trusted user on their own computer: run `voice-desktop init` once, then `voice-desktop settings`. [The settings guide](docs/setup-ui.md) goes through it.
- **As a service**, with separate accounts and your own policy file: follow [the service guide](docs/setup.md). It starts with a local check that needs no phone, then separates the accounts, then pairs your phone.

**Windows and macOS** have the version with the settings page and an install script. See [the desktop guide](docs/desktop.md).

| | Linux | Windows | macOS |
| --- | --- | --- | --- |
| Automated tests | pass | pass on GitHub's machine | pass on GitHub's machine |
| Installer | not needed | installing, going over the same version and removing pass on GitHub's machine. Not offered for download yet | only its syntax was checked |
| Start with a click | tried in a clean Debian container, without a desktop | not yet on a real Windows | only its syntax was checked |
| Real phone with this package | not yet | not yet | not yet |
| Real Codex or Hermes turn with this package | not yet | not yet | not yet |
| Stopping a session | confirmed: every program it started is gone. Not after a crash of the supervising process, then it says so | attempted, reported as `stop-unverified` | attempted, reported as `stop-unverified` |

"Not yet" is meant literally. The approval code comes from a private setup that is used every day, but this package is a cleaned-up copy, and those four things were not tried with it.

## Limits

- It limits what an assistant can **ask for**. What an approved coding session then does inside its folder is up to that session and its sandbox.
- Level A runs without asking, so what it prints can reach the assistant. In your own policy file, only put harmless things there.
- Whoever can read your ntfy topic can approve level B requests. Use a private server with a login. [SECURITY.md](SECURITY.md) explains who can do what.
- The version with the settings page does not protect you from a malicious program running under your own account. That is true on Windows, macOS and Linux. The Linux service can keep the two apart, if you give it separate accounts.
- Your computer has to be awake.
- If a command runs out of time or the connection breaks, the broker says it doesn't know how it ended. Then look yourself.
- Stopping the broker does not stop work that is already running. Interrupt or end the session for that.
- There is no undo. An approved command that ran has run.

If you want one finished app for coding from your phone, look at Happy, HAPI, Claude Code Remote Control or Codex on mobile first. [Similar projects](docs/alternatives.md) compares them, including several that also approve with a passkey.

## More

- [How a conversation looks](docs/workflow.md)
- [Coding sessions with Codex or Hermes](docs/workers.md)
- [Settings page](docs/setup-ui.md)
- [Security model and reporting a problem](SECURITY.md)
- [Privacy: what stays on your computer and what leaves it](PRIVACY.md)
- [Contributing](CONTRIBUTING.md) and [changes](CHANGELOG.md)

Tests, in an activated environment. They take two to three minutes and need no accounts:

```sh
python -m pip install '.[test]'
python -m pytest -q
```

## Credits and license

GPL-3.0-or-later, see [LICENSE](LICENSE). The passkey part follows the design of [Claude Voice](https://github.com/roykollensvendsen/claude-voice) by Roy Kollen Svendsen and contributors. [NOTICE.md](NOTICE.md) has the details. This is an independent project, not connected to the makers of the tools it works with.

<!-- mcp-name: io.github.FriedrichHi/voice-broker -->
