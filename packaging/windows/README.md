# The Windows installer

One file for Windows 10 and 11 (64-bit) that puts Voice Broker into the user's own programs folder, with its own Python. It needs no administrator rights, no Python and no internet connection. There is no release with it yet: in the public repository, every pull request that touches it or the program builds one on GitHub and tries it there, and if that went well, the file can be downloaded from that run for 14 days. It isn't signed, so Windows warns before it opens it.

It only installs. The guided setup is the program's own first start, because installers that come through winget run without showing anything.

| File | What it does |
|---|---|
| `build.py` | collects Python, the packages and Voice Broker, and calls Inno Setup |
| `requirements.txt` | the exact packages with their checksums |
| `voice-broker.iss` | the installer's pages, words and rules |
| `check.py` | compares every file with a list of checksums that was made when the installer was built. The installer runs its own copy |
| `try.ps1`, `try-as-user.ps1` | install, update while it runs, remove, and take pictures, on GitHub's machine only |

## What it promises

- A first installation starts nothing by itself. Only the last page offers to open the program.
- An update copies the new version beside the old one. Only when all of it is there, they change names, and the new version has to load and every file has to have its checksum. Otherwise the old one gets its name back. A Voice Broker that ran is started again either way. A first installation that fails this check is taken away again. If the computer goes off in between, the next run of the installer finds out which one is good and puts that in its place.
- It never ends an agent or a Voice Broker with other settings. It looks for them and says so, and the last word has Windows: the program's folder gets another name, and then its Python has to be free. Windows doesn't open the file of a running program for writing. Only connections of assistants and an open settings page are ended.
- Removing it takes the program, its icons and its own start entry. The settings folder stays, and it says where. The folder `Voice Broker` itself belongs to the installer: files somebody puts into `program` there go with it.
- It only uses an empty folder or its own, and never puts an older version over a newer one.
- An installation from the source code (`VoiceBrokerRuntime`) isn't touched. The settings page says that it is there and how to remove it.

One exception, for trial builds from before commit `d2c21bb` only: an update asks the version that is already there to stop, and those builds could stop a Voice Broker from the source code with it. Stop that one yourself before such an update.

Silent, with the switches winget uses: `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART`. winget itself hasn't been tried. No desktop icon then, and the program isn't opened.

## Building it

On Windows, with Python 3.12 or newer and [Inno Setup 6.7](https://jrsoftware.org/isinfo.php): `python packaging/windows/build.py out`.

New package versions, after changing `pyproject.toml`: `uv pip compile` for `x86_64-pc-windows-msvc` with `--generate-hashes --only-binary :all:`. A new Python: change version and checksum in `build.py`. It has to be a series that python.org still offers as a Windows embeddable package. Series that only get security fixes come as source code.

The version turns into four numbers, because Windows and winget compare those: 0.1.0a7 is 0.1.0.7, betas start at 31, release candidates at 61, and the finished 0.1.0 is 0.1.0.100. The `AppId` never changes.
