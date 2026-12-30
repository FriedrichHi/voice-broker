# Security

## Reporting a problem

Please report it privately: open the **Security** tab of this repository and choose **Report a vulnerability**. Don't open a public issue for it. Leave out real tokens, approval links, topic names and transcripts. A made-up example that shows the problem is best.

One person maintains this in their spare time, so there is no guaranteed response time. Only the latest version gets fixes.

If you think somebody already used a hole: stop the broker, stop the worker account, replace the ntfy token and the SSH key, and remove the passkeys before you start it again.

## The idea

The broker gives an assistant access to your machines, within limits. The main risk is that somebody else drives the assistant, by getting into a session or through instructions hidden in something it reads. Then the damage has to stay small. So the assistant is not trusted. It can only ask, for actions on a fixed list, and a separate program decides. In the desktop version that list is built in, and you choose the level of each action. With the Linux service you write it yourself. Everything else has to be trusted: the machine the broker runs on, your phone, the ntfy server and the proxy in front of the approval page.

## Who can do what

| Somebody controls | They can | They can't |
| --- | --- | --- |
| **the assistant**, or a text it reads | run every level A action and see its output, ask for anything else in the policy, use a window that is open right now (each one up to a number of actions, 60 unless your policy file says otherwise; then the phone is asked again, unless another open window covers the request) | approve, change the policy, run something that isn't listed, ask more often than the limits allow |
| **read access to your ntfy topic** | read your requests, **approve level B requests** (in the desktop version that is every real action that asks, unless you set it to your passkey), close windows, and use the very first passkey enrolment link if they are faster than you | approve level C without your passkey |
| **a login to your ntfy server that may publish** | send you fake notifications | make the broker accept them: it checks a one-time token |
| **the network between phone and broker** | keep the approval page busy, so that Approve, Deny and Stop don't get through. With plain HTTP also: read a button and press it themselves | approve something, if you use HTTPS |
| **the broker's account**, its policy file or its code | everything the broker can do | |
| **your own user account**, if you use the version with the settings page (Windows, macOS or Linux) | everything, including the token and the history | |
| **an approved coding session** | everything its sandbox and its account allow: change files in its folder, use up model quota, write harmful code | use the broker's tools to approve something |

## What the broker does about it

- Actions are fixed argument lists, and values are checked against a pattern. On this machine there is no shell in between. On another machine SSH always goes through the login shell, so every element is quoted for it. For a Windows target the values travel as data. A value that Windows PowerShell could split into several arguments of a program is refused, and so are `.cmd` and `.bat` files. None of this was tried on a real Windows target with this version.
- For an action on a session, the machine is asked which session is meant, and the phone shows that answer. If it is another one by the time you approve, the worker refuses.
- Some actions look up their target before you are asked, for example which session a name means. That lookup runs without an approval, so it must only read.
- An approval belongs to one exact request, works once, expires after a few minutes and is void if the policy changed.
- Text from the assistant is marked on the phone, line by line. Long lines are broken early, so that the mark isn't lost when the phone wraps them. With very large letters a phone can still wrap a line once more. The approval page also gives this text its own background. Hidden and look-alike blank characters are refused.
- The Approve button is in the notification only if the text is short. Longer text is approved on the page that shows all of it.
- That page keeps three things apart: what Voice Broker says, the text from the chat in a box of its own, and the exact request under **Details**. Details are open from the start for passkey requests, windows, free commands and actions on another machine, and whenever the plain sentence doesn't name every value that isn't free text. Each free text has its own box above them. A free command only stands in Details, marked line by line. The buttons come after all of it.
- With the Linux service: a setting in the policy file that the broker doesn't know, or a limit far out of range, keeps it from starting.
- A window only covers the level B actions listed for it. It never covers level C or other windows. It ends on time, on Stop, on a restart and when the policy changes.
- If the notice about an action inside a window can't be sent, the action doesn't run.
- A result that isn't known is reported as unknown, also when a command ran out of time or the SSH connection broke. Nothing is retried on its own.
- A stopped coding session counts as stopped only when every program it started is gone. Where that can't be shown, it says so: `stop-unverified` on Windows and macOS, and `lost` or `stop-unverified` on Linux after the process that supervised the session was lost.

## What it doesn't protect you from

- Approving something without reading it.
- A secret inside a file that a session is allowed to read. No filter recognises those reliably. Use a repository without secrets.
- A level you set lower yourself. In the desktop version, an action set to Nothing runs for whoever steers your assistant, and your phone hears nothing about it. It is only listed under Recent requests and in the audit file. The page says so where you choose it.
- With the Linux service: a policy file of your own that puts something dangerous on level A, or contains a free-form command. The examples contain none. For actions you marked with a `kind`, and for free commands, the service says at its start which ones need less than your passkey.
- Other users of the same machine who look at the list of running programs. For an action over SSH the text of a task is part of the command line, here and on the other machine.
- Two sessions with the same name. A window names sessions, and a new session can take a name that was used before.
- On macOS, a very small gap: the broker checks that a process number still belongs to the session and then stops it by that number. On Linux both happen in one step.
- Work that has already happened. Stop closes the door, it doesn't undo.

## Setting it up safely

**Linux service.** Use separate accounts for the assistant's MCP server, the broker and the worker. The policy file belongs to the administrator. Keep SSH host key checking on. Give the worker its own account on a machine without anything valuable, and one disposable repository.

**The version with the settings page, on Windows, macOS or Linux.** The profile folder is the boundary. It runs under your own account, so any program you start there can reach it. Use an account without administrator rights, keep the folder off synced or shared storage, and keep it outside the repository your sessions work in. The settings page only listens on this computer, needs the secret from its private start file and can't approve anything. Never forward its port.

**Phone.** Run ntfy with accounts and deny anonymous access. The phone gets a login that can only read the topic, the broker a token that can only write to it. A random topic name on a public server is not enough. Put the approval page behind HTTPS on a private network, and switch off request logging in the proxy.

**What is stored.** The broker keeps requests and results in its database (30 days by default), every decision with the text of the request in `audit.jsonl` (about 60 MB, then the oldest part goes), and the worker keeps questions and answers until you clear them. All of it can contain private text. Leave these files out of bug reports.

**Imported settings.** A settings file from somebody else can only contain a fixed list of choices, and never tokens, paths or approval limits. You still see every change before it applies.
