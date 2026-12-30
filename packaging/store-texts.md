# Texts and answers for stores

Says what the program does today. Read it again before each release.

**Name:** Voice Broker
**Publisher:** Friedrich Hirler
**Category:** Developer tools
**Price:** free. The agents it works with may cost money

**Short (67 characters):** Approve on your phone what an AI assistant may do on your computer.

**Long:**

> **You need** the command-line version of Codex or Hermes, installed as a normal program and signed in (Hermes with access to OpenAI's Codex), Git and a project folder that is a normal Git checkout, the ntfy app on your phone, an ntfy server of your own with a login, and a second private web address (HTTPS) that your phone can open. The agents may cost money at their makers.
>
> Voice Broker sits between an AI assistant and your own computer. The assistant can ask for things from a fixed list. Reading runs at once. Starting, messaging or ending a coding session waits for a tap on your phone, unless a window you opened covers it. Interrupting always waits for a tap. The program that decides is separate, and the assistant has no button for approving its own request.
>
> - Approve each request on your phone, or open a window with one tap: for up to two hours and at most 60 actions, for all sessions or for the names you give. A name counts for both agents, also when it is used again.
> - For each action that a window covers, a notice goes to your phone, with a button that closes the window. The action doesn't wait until you have seen it. For reading there is no notice, and none for what an agent does by itself within its task.
> - See the last 12 requests and what became of them.
>
> This is an experimental preview for one person and their own computers. It has had automated tests and code reviews, but no independent security audit. In the desktop version a tap is enough for every real action; the passkey is only tested. It does not protect you from a malicious program running under your own account.

**Keywords:** AI agent, approval, Codex, Hermes, MCP, ntfy, passkey

## Privacy answers

- Privacy page: https://github.com/FriedrichHi/voice-broker/blob/main/PRIVACY.md
- Does the maker collect data? No. The maker runs no server and no account.
- Does it send data to others? Yes, to what the user connects: the assistant, their ntfy server, the private web address of the approval page, and the coding agent with the company behind it. ntfy may use Google's, Apple's or ntfy.sh's services to deliver. Codex' own usage reports are switched off for the sessions Voice Broker starts or continues.
- Does it store personal information? Yes, on the computer. On Windows, a new access token is encrypted by Windows for the user's account. For one from an earlier version, the program tries that at every start. The rest isn't encrypted by the program: settings with folders and addresses, the public part of passkeys, requests with their results, decisions with the network address they came from, and the questions and answers of coding sessions.

## Age rating answers

For what the program itself contains: no violence, no sexual content, no strong language, no drugs, no gambling, no purchases, no location. People can't meet or write to each other through it, and it has no way to post anything publicly. It shows text from the user's own files and from AI models, without a filter.

## For testers

The program can be tried without a phone, an agent or an account. Open "Voice Broker" from the Start menu: the settings page opens without any of them. A few requests with a simulated phone, in PowerShell:

```powershell
& "$env:LOCALAPPDATA\Programs\Voice Broker\program\python\python.exe" -I -m voice_broker.demo
```

Don't open Voice Broker as administrator: it doesn't run that way.

**Microsoft Store, if it ever goes there:** a full-trust MSIX package needs the permission `runFullTrust`. Reason to give: it is a normal desktop program that starts the coding agents the user has installed, and works in the folder the user has chosen. What the program depends on has to stand at the beginning of the description (policy 10.2.4). The list there is for an installer that brings its own Python.
