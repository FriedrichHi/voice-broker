# Origin and credits

Voice Broker is free software under the GNU General Public License, version 3 or later. The full text is in [LICENSE](LICENSE).

**Where it comes from.** The broker was written for a private setup in which a voice assistant steers coding sessions. This repository is a cleaned-up copy of the general part. Service accounts, addresses, keys, data and the private action list were left out. Its earlier history is private.

**Claude Voice.** The passkey part (`voice_broker/passkey.py`) follows the design of [Claude Voice](https://github.com/roykollensvendsen/claude-voice) by Roy Kollen Svendsen and contributors, by way of [kelno's version at the commit used](https://github.com/kelno/claude-voice/tree/0d75e871fde9e4fb0084a333f31c116078d69412). Claude Voice is under GPL-3.0-or-later, and so is this project. The private setup uses Claude Voice as its gateway. The gateway is a separate project and is not included here.

**Used at run time**, each under its own licence and installed separately: the [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk), [py_webauthn](https://github.com/duo-labs/py_webauthn) and [segno](https://github.com/heuer/segno).

**Works with, but not included and not connected to this project:** ntfy, Codex, Hermes Agent, Claude and OpenViking.
