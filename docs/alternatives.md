# Similar projects

Checked on 26 December 2026, from each project's own README, documentation or product page. Nothing was installed for this. If something is wrong or out of date, please open an issue.

None of the single parts here is new. Approving from the phone, passkeys, ntfy, time windows and an assistant that can't approve itself all exist elsewhere, some of them together.

| Project | What it is for | How approval works there |
| --- | --- | --- |
| [Claude Voice](https://github.com/roykollensvendsen/claude-voice) | driving Claude Code by voice; this project started next to it | the assistant can answer permission prompts, or the owner in an app |
| [kelno's Claude Voice](https://github.com/kelno/claude-voice) | the same, developed much further | the assistant can't answer; the owner confirms each one with a passkey |
| [warden](https://github.com/caldrin-dev/warden) | a broker for access that agents ask for | phone notification (also ntfy), passkey, then access for a set time |
| [scro](https://github.com/dsfaccini/scro) | keeping credentials away from agents | calls are allowed, asked about or denied; risky ones wait for a passkey on the phone |
| [root-broker](https://github.com/AlexanderPezarro/root-broker) | letting an agent ask for one exact root command | phone page or terminal, repeat approval for a limited time |
| [agent-tap-to-approve](https://github.com/Harry-Schlechter/agent-tap-to-approve) | an approval tool over MCP | Approve and Deny through ntfy; the agent has to choose to ask |
| [Happy](https://github.com/slopus/happy) | coding agents from phone, web and desktop | buttons for each call, or allow for the session |
| [HAPI](https://hapi.run/) | a self-hosted hub for coding agents | from the phone; the voice assistant can approve too |
| [Happier](https://github.com/happier-dev/happier) | several coding agents in one client | an inbox with rules for each action; the voice assistant can answer |
| [Voice Desk](https://github.com/natask/voice-desk) | a voice and text workspace for Codex and Claude | no approval feature seen |
| [Claude Code Remote Control](https://code.claude.com/docs/en/remote-control) | steering a Claude Code session from the phone | in the app, with push |
| [Codex on mobile](https://openai.com/index/work-with-codex-from-anywhere/) | the same for Codex | in the app |

## When this one makes sense

- You already have an MCP client and want a small, separate program to decide what it may do.
- You want fixed rules that the assistant can't change: a list of named actions, three levels, and windows that can be limited to the sessions you name.
- You run it as a Linux service with your own policy file and want the same rules for things that aren't coding sessions, such as reading a server's state or restarting a service.

If you want one finished app for coding from your phone, one of the others will serve you better.

A good test for any of them takes three minutes: allow one session for a while, use it, then try the same thing on a second session. Then ask for something sensitive while the window is open. Then stop and try the first thing again.
