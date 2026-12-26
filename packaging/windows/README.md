# The Windows installer

One file for Windows 10 and 11 (64-bit) that puts Voice Broker into the user's own programs folder, with its own Python. It needs no administrator rights, no Python and no internet connection. There is no release with it yet: every pull request that touches it builds one on GitHub and tries it there, and the file can be downloaded from that run for 14 days. It isn't signed, so Windows warns before it opens it.

It only installs. The guided setup is the program's own first start, because installers that come through winget run without showing anything.

| File | What it does |
|---|---|
| `build.py` | collects Python, the packages and Voice Broker, and calls Inno Setup |
| `requirements.txt` | the exact packages with their checksums |
| `voice-broker.iss` | the installer's pages, words and rules |
| `try.ps1`, `try-as-user.ps1` | install, update while it runs, remove, and take pictures, on GitHub's machine only |

## What it promises

- Nothing runs and nothing starts by itself after installing.
- An update stops a running Voice Broker and starts it again. Settings and records stay. While an agent works, or if Windows doesn't say which programs run, it changes nothing and says so.
- An update sets the old program aside whole. If anything goes wrong, the old one is put back and runs again.
- It only uses an empty folder or its own. Icons and start entries that aren't ours stay.
- Removing it takes the program, its icons and its own start entry. Settings and records stay, and it says where.
- An installation from the source code (`VoiceBrokerRuntime`) isn't touched. The settings page says that it is there and how to remove it.

Silent, as winget runs it: `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART`. No desktop icon then, and the program isn't opened.

## Building it

On Windows, with Python 3.12 or newer and [Inno Setup 6.7](https://jrsoftware.org/isinfo.php): `python packaging/windows/build.py out`.

New package versions, after changing `pyproject.toml`: `uv pip compile` for `x86_64-pc-windows-msvc` with `--generate-hashes --only-binary :all:`. A new Python: change version and checksum in `build.py`. It has to be a series that python.org still offers as a Windows embeddable package. Series that only get security fixes come as source code.

The version turns into four numbers, because Windows and winget compare those: 0.1.0a7 is 0.1.0.7, betas start at 31, release candidates at 61, and the finished 0.1.0 is 0.1.0.100. The `AppId` never changes.
