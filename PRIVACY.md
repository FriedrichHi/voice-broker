# Privacy

Voice Broker runs on your own computer. The people who make it run no server for it, need no account from you, and get no data from it. It does pass things on to the services that you connect: that's its job. This page lists them.

The first part is about the desktop version, the one with the settings page. [The Linux service](#as-a-service-on-a-linux-server) follows below.

## What is stored on your computer

- Your settings, the access key (token) for your ntfy server, and the public part of your passkeys. Your fingerprint or face never leaves the phone.
- Requests with their text and their results. Finished ones are cleaned up once they are 30 days old, unless you change that. The cleaning runs when the program starts, and then at most once a day when requests come in.
- `audit.jsonl`: decisions with the text of the request, and the network address they came from. That can be your phone's. At about 60 MB the oldest part goes.
- Questions and answers of coding sessions. They stay, unless you switch on "Clear on end". That deletes them when the session ends, but not the copies in the requests, in `audit.jsonl` or at the agent.

None of this is encrypted by the program. On Windows it is in `%LOCALAPPDATA%\VoiceBroker`, on a Mac in `Library/Application Support/VoiceBroker` and on a Linux desktop in `.local/share/voice-broker-desktop`, both in your home folder. Removing the program leaves this folder where it is. The agents and the companies behind them may keep records of their own.

The settings page keeps its temporary key in the browser until you close the tab. An exported settings file or a support report is only saved when you press the button, and is sent to nobody.

## What leaves your computer, and to whom

**The assistant you connect**, such as Codex or Hermes. It may pass everything it gets on to the company behind it.

- When it connects: how you want it to work, including the free text you can write in the settings. Never put a password there.
- Without asking you: the list of actions, the full path of your project folder, requests with their text, state and results, also those that wait or were refused, the names of sessions, and their questions and answers. Reading is level A.

**Your ntfy server**, and through it your phone.

- The text of requests, reminders and notices, with what they concern: actions, folders, sessions, commands.
- The buttons to approve, refuse or stop. **Everyone who can read the topic can use them**, so [keep it private](SECURITY.md). Only approving a request that needs a passkey still takes your passkey.
- During setup: a test code, and a link that lets a phone register its passkey. For the very first passkey the link alone is enough, so somebody else who reads the topic could be faster than you. Later, notices when a passkey is added or removed.

The server also gets your access key, because the program signs in with it. The phone doesn't.

The server and the phone can keep copies. Depending on how your server and your phone are set up, ntfy also uses services of Google, Apple or ntfy.sh to deliver, and some setups send the text through them. [ntfy explains which](https://docs.ntfy.sh/config/).

**The web address in front of the approval page.** Your phone opens the full request there, registers its passkey, and sends your decision. Whoever runs that address can see this and could log it. Use your own, and switch off its request log.

**The company behind the coding agent**, for sessions you approve or that run in a window you opened: your task, the earlier questions and answers of that session, names and contents of files the agent reads, and results of its work. Hermes sessions use OpenAI's Codex service, like Codex itself. Codex also [reports its use to OpenAI](https://developers.openai.com/codex/config-advanced/) by default. Voice Broker starts it without your own Codex settings, so if you switched that off there, it may not count for these sessions.

**The Python package site** (normally pypi.org and its download servers), when you install the program, the parts it needs or an update.

Online services see the internet address the connection comes from, and their own privacy rules apply to what they get.

## As a service on a Linux server

Whoever writes the policy file decides which actions exist and where they send something. On top of the list above:

- Actions can run on other computers over SSH. Those get the command with its values, and coding sessions there keep their own history. Some actions look something up on the other computer before you are asked. While a command runs, other people with an account on either computer may be able to see its text, also a task for an agent.
- Parts of the record also go into the server's system log: names, addresses and times, but not the text of tasks. The log has its own rules for how long it keeps them.

## Switching it off

Stopping the broker prevents new requests and closes windows. It does not end a coding session that is already running: interrupt or end that first, and look whether it really stopped. The settings page and the commands for passkeys can still send a notice while the broker is stopped. What was already sent can't be called back.

## Questions

Open an [issue](https://github.com/FriedrichHi/voice-broker/issues), without private details. For a security problem use the [private way](SECURITY.md).

*Last changed on 26 December 2026.*
