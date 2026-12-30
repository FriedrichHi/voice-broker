# Changes

## 0.1.0a7, not released yet

The first public version. Earlier numbers were private previews.

**New since 0.1.0a6**

- Voice Broker starts with a double click on Windows and macOS and with one line on Linux. The first start installs it for your user, adds an icon and opens the settings page. If the icon can't open the page, a window says why (on Linux only if zenity, kdialog or notify-send is installed).
- The settings page says at its top, in plain words, whether the broker is running and since when.
- The first start leads through the setup step by step: what you need, agents and folder, phone, a summary before anything is saved, real checks, and one next step at the end.
- The settings page is new. Every setting says in one line what it does, explains more on request, marks its default and can go back to it. Saving restarts Voice Broker by itself if you agree.
- You choose what each action needs: nothing, a tap, or a tap and your passkey. How loud requests and reminders are, how many requests may wait and how many steps a window may have are settings, too. Everything starts out as it was.
- In the policy file an action can say that it sends something out, deletes something or spends money, and `[levels]` sets the level for each of these and for actions without a level. The starting value is the passkey.
- Saving while Voice Broker runs is one step: everything is checked first, and a Stop in between counts.
- The log is written however Voice Broker was started, and says when that was.
- "What runs and where" shows where things are kept, what runs in the background, what leaves this computer, and the log.
- Voice Broker can start with the computer. It is off until you switch it on there.
- Requests on the phone are in plain words: Start “footer” (Codex) instead of worker.start_codex_session, how long there is to answer, and what else is waiting in one short line. The page shows the text from the chat in a box of its own and the exact request under Details. After your answer it says what happened, what runs now and how to stop it.
- Errors say what happened, what stayed as it was and what to do, at the field they belong to, and stay until it is put right. A start that fails says why.
- An installer for Windows that brings its own Python and needs no administrator rights, in `packaging/windows`. It isn't offered for download yet.
- `voice-desktop quit` stops Voice Broker for an update, unless an agent is working.
- `voice-broker mcp` does the same as `voice-desktop mcp`, for clients that only know the name of the package.

**Fixed since 0.1.0a6**

- Interrupting or ending a session, or running out of time, now stops the programs the session started. On Linux that includes ones that detached. Before, a command could go on and still change files. The status says `interrupted` only when it is certain that nothing is left, and `stop-unverified` otherwise.
- On Linux, programs a turn left running are stopped when the turn ends. If the supervising process itself is killed, a detached program can be missed, and the status says so.
- An approved interrupt only counts for the session that was shown, not for a later one with the same name.
- A session whose worker crashed no longer stays busy for good. It shows as `lost` or `not-started`, and can be used or ended again. Nothing is repeated on its own.
- Phone setup saves exactly what the confirmation page showed. Before, a folder changed in between was shown but not saved.
- Behind an HTTPS proxy, all phone buttons use the phone's address. `listen` is new in the policy file for this. A policy that would send the phone to a loopback address, or to something that isn't a whole address, is refused.
- Voice Broker explicitly disables Codex analytics for new and resumed sessions. Before, switching them off in Codex' own settings had no effect in these sessions.
- An older answer is labelled as older when the last turn failed, was stopped or is still running.
- An agent that is switched off may be missing without keeping the broker from starting.
- The output of a turn and long histories are read within fixed limits.
- The settings page says beside the switch which records it does not clear.
- `examples/broker.toml` is part of a clean checkout.
- Desktop version: on a slow disk, a client could answer "unknown" after one second although the request had run, and the broker itself could stop. Both now try again until the shared file is free or the usual time is up. A request that was taken from it too late is refused instead of started.

**Safer since 0.1.0a6**

- Long text from the assistant is marked so that it doesn't look like the broker's own lines on the phone.
- The Approve button is in the notification only for short text. Longer text is approved on the page.
- A command that ran out of time, or whose SSH connection broke, is reported as unknown instead of failed.
- For Windows targets, values that PowerShell could split into several arguments are refused, and so are `.cmd` and `.bat` files as commands.
- A misspelt setting or a limit far out of range in the policy is refused instead of ignored.
- One window lets a limited number of actions through before the phone is asked again, 60 unless you change it. Another open window that covers the request still counts.
- The phone says so when an approval came too late or the settings changed. Before, the page said "Approved" although nothing ran.
- The assistant and the network side can't use up each other's lines in the audit file.

**Updating from a private preview:** end all running sessions first. This version can't reliably recognise or stop what an older one started.

**Taken out:** standing orders, scheduled actions and the Telegram reminder. They came from the private setup, nothing here used them, and there were no tests here that really ran them.
