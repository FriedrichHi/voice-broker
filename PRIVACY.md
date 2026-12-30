# Privacy

Voice Broker runs on your own computer. The people who make it run no server for it, need no account from you, and get no data from it. It does pass things on to the services that you connect: that's its job. This page lists them.

The first part is about the desktop version, the one with the settings page. [The Linux service](#as-a-service-on-a-linux-server) follows below.

## What is stored on your computer

- Your settings: what you chose, your project folder, where Git and the agents are on this computer, the addresses and the topic for your phone, the access token for your ntfy server, and what you wrote for your assistant in your own words.
- Your passkeys: only the public part, with an ID, a counter and when each was added. Also traces of the one-time codes for adding and checking one, which only work for minutes. Your fingerprint or face never leaves the phone.
- Requests with their text, their state and their results. They are cleaned up 30 days after they were asked, unless you change that. The cleaning runs when the program starts, and then at most once a day when requests come in. So they can stay longer while nothing happens.
- `audit.jsonl`: the lasting record. What was asked, with its text, also what ran at once or was refused, what you decided and how it ended, windows, and passkeys that were added or removed. For a decision it also has the network address it came from, and the one that a program in front of the approval page reports. That can be your phone's. At about 60 MB the oldest part goes.
- Coding sessions: questions and answers, with the name, the agent, the folder, times and state of each session. They stay, unless you choose "Delete them" for "When a session ends" on the settings page, under Permissions. That counts for sessions that end from then on. If ending a session requests a stop and Voice Broker can't confirm it, which is normal on Windows and a Mac, the session and its conversation stay in the list. Look whether it stopped, then end it again. It doesn't delete the copies in the requests, in `audit.jsonl` or at the agent.
- `inbox.db`: how assistants and Voice Broker pass messages to each other. A message is normally deleted as soon as it is answered. What is left goes a little later, or at the next start.
- `broker.log`: what the program said since its last start. It can contain folder names.

On Windows, Windows encrypts the access token for your user account. A copy of the file alone doesn't reveal it, but programs that run under your account can still have Windows open it. A token that an earlier version saved is encrypted when Voice Broker starts. If Windows can't do that just then, it stays readable and the next start tries again. The settings page says how it is, under "What runs and where". Backups from before that still have it readable.

Nothing else here is encrypted by the program, and on a Mac and on Linux the token isn't either. On Windows all of it is in `%LOCALAPPDATA%\VoiceBroker`, on a Mac in `Library/Application Support/VoiceBroker` and on a Linux desktop in `.local/share/voice-broker-desktop`, both in your home folder, unless you started it with another folder (`--profile`). Removing the program leaves this folder where it is. The agents and the companies behind them may keep records of their own.

A few things are elsewhere. If you let it start with the computer, there is an entry for that in your user account, which goes when you switch it off or when the Windows installer removes the program. Installing can leave a log with folder names: the Windows installer's is in your folder for temporary files, and the one from the source code is `install.log` in the folder of the program.

The settings page has a temporary key. It is in your browser until you close the tab, and for a moment in a small file that opens the page. It stops working 30 minutes after the page last loaded or saved something. A settings file or a support report that you save or copy goes nowhere by itself. When you load settings from a file, the choices from before stay in your folder as `previous-workflow.json`. If you switch on notices on this computer, your browser shows how a request ended, but not what it was about.

## What leaves your computer, and to whom

**The assistant you connect**, such as Codex or Hermes. It may pass everything it gets on to the company behind it.

- When it connects: how you want it to work, including the free text you can write in the settings. Never put a password there.
- Without asking you: the list of actions, the full path of your project folder, requests with their text, state and results, also those that wait or were refused, and sessions with their names, folder, questions and answers. Reading is level A.
- If you allow it, the assistant may look things up in a memory service that you connected to it. Voice Broker only passes on that wish. It gives no access and doesn't contact the service.

**Your ntfy server**, and through it your phone.

- The text of requests, reminders and notices, with what they concern: actions, folders, sessions, commands. A request also names others that wait.
- The private address of your approval page, and a one-time key for each button.
- The buttons to approve, refuse or stop. **Everyone who can read the topic can use them**, so [keep it private](SECURITY.md). A request that needs a passkey can't be approved without yours.
- During setup: a look without a login, to see whether strangers can read the topic, then a test code. Later, a link that lets a phone register its passkey. While there is no passkey, the link alone is enough, so somebody else who reads the topic could be faster than you. A further one has to be confirmed with one you have. When a passkey is added or removed, a notice with the start of its ID.

The server also gets your access token, because the program signs in with it. The phone doesn't.

The server and the phone can keep copies. Depending on how your server and your phone are set up, ntfy also uses services of Google, Apple or ntfy.sh to deliver, and some setups send the text through them. [ntfy explains which](https://docs.ntfy.sh/config/).

**The web address in front of the approval page.** Your phone opens the full request there, registers and uses its passkey, and sends your decision, also from the buttons in a message. Whoever runs that address can see this and could log it. Use your own, and switch off its request log.

**The company behind the coding agent**, for sessions you approve or that run in a window you opened: your task, earlier questions and answers of that session, names of files and folders in your project, contents of files the agent reads, and results of its work. Hermes sessions use OpenAI's Codex service, like Codex itself. Codex can also [report its use to OpenAI](https://learn.chatgpt.com/docs/config-file/config-advanced). Voice Broker switches that off for the Codex sessions it starts or continues. When you use Codex yourself, your own Codex settings count.

**The place you get the program from**, when you install or update it. The Windows installer brings everything along and downloads nothing. It comes from GitHub, and with `winget` Microsoft's package service is asked as well. The other ways of installing normally ask the Python package site (pypi.org and its download servers) for the program or the parts it needs. Voice Broker itself never looks for updates.

Online services see the internet address the connection comes from, and their own privacy rules apply to what they get.

## As a service on a Linux server

Whoever writes the policy file decides which actions exist and where they send something. On top of the list above:

- Actions can run on other computers over SSH. Those get the command with its values, and coding sessions there keep their own history. Some actions look something up on the other computer before you are asked. While a command runs, other people with an account on either computer may be able to see its text, also a task for an agent.
- The policy file, the ntfy token and keys for SSH are in `/etc/voice-broker` in the examples. The records are in `/var/lib/voice-broker`, and those of the coding sessions in `.local/state/voice-broker` of the account that runs them, unless you set it up differently.
- Parts of the record also go into the server's system log: names, addresses, times, IDs and how it ended, but not the text of tasks. The log has its own rules for how long it keeps them.

## Switching it off

Stopping the broker prevents new requests and closes windows. It does not end a coding session that is already running: interrupt or end that first, and look whether it really stopped. Setting up a phone on the settings page and removing a passkey can still send a message while the broker is stopped. What was already sent can't be called back.

## Questions

Open an [issue](https://github.com/FriedrichHi/voice-broker/issues), without private details. For a security problem use the [private way](SECURITY.md).

*Last changed on 30 December 2026.*
