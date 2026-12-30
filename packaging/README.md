# Files for app stores and package sites

Nothing here has been submitted anywhere, and there is no release yet.

| Folder or file | For | Before it can be used |
| --- | --- | --- |
| `../.github/workflows/publish-pypi.yml` | the Python package site, for `uv tool install voice-broker` | the settings below, and a version tag. Started by hand |
| `mcp/server.json` | the [MCP registry](https://github.com/modelcontextprotocol/registry) | the package on PyPI. The registry looks for the hidden line `mcp-name` at the end of the README there. The entry calls `voice-broker mcp`, which only answers usefully once Voice Broker runs on that computer and is set up |
| `winget/` | Windows' own `winget install` | a tested release with the installer. `entry.py` then fills in the version, the date and the checksum |
| `windows/` | the Windows installer itself | see its own [README](windows/README.md) |
| `store-texts.md` | descriptions, keywords and the answers stores ask for | reading them again when the program changes |

## Once, before the first release

1. In the repository's settings, create the environment `pypi`: only tags that match `v*`, and one person has to approve. Without this, GitHub makes the environment by itself, with no protection.
2. A rule for tags `v*`: only the owner can create them, nobody can move or delete them. The publishing workflow can also be started through GitHub's interface for programs, so these two settings are what protects it.
3. On PyPI, name exactly this repository, `publish-pypi.yml` and `pypi` as the publisher. PyPI only reserves the name with the first upload.

## A release, in this order

1. On `main`, reviewed: the version in `pyproject.toml` and `mcp/server.json`, the date in `CHANGELOG.md`, and the sentences that say there is no release or no download yet (`grep -rn "yet" README.md docs packaging`). The README says how to install from PyPI: `uv tool install --python 3.13 voice-broker` (without the number, uv may take a Python that is too old for macOS and Windows), then `voice-desktop open`.
2. A tag `v` with that version, on that commit.
3. Start the workflow "Windows installer" on the tag, and download the installer from that run. Try it on a real Windows computer: install, connect a phone, one session, update, remove.
4. A release on GitHub for the tag, marked as a preview while the version has an `a`, `b` or `rc`. Attach the installer under the name it has, and put its checksum into the text. Never replace the file afterwards: winget refuses one with another checksum.
5. Start "Publish to PyPI" on the tag, and approve it.
6. The MCP registry, with its own program: `mcp-publisher login github`, then `mcp-publisher publish` in `mcp/`.
7. winget, as below.

## winget

1. `python packaging/winget/entry.py OUTPUT_FOLDER`, on the released commit. It downloads the installer from the release, so the checksum is that of the file people get, and makes the folder winget wants.
2. On Windows: `winget validate` with that folder, then a try in Windows Sandbox with `Tools\SandboxTest.ps1` from [winget's repository](https://github.com/microsoft/winget-pkgs). Try a silent installation, and an update as soon as there are two versions.
3. The owner sends it as a pull request to that repository and accepts Microsoft's agreement for contributors.

What the entry says and why:

- The version has four numbers, because winget compares versions partly as text: `0.1.0a10` could count as older than `0.1.0a7`. [How they are counted](windows/README.md#building-it).
- The product code is the installer's `AppId` with `_is1` behind it, as Inno Setup registers it. It never changes, because Windows recognizes the program by it.
- It isn't installed from a terminal that runs as administrator. Voice Broker doesn't run that way, so after an update it would stay off.
- [Two numbers](../docs/desktop.md#when-winget-says-that-it-failed) with which the installer says no.

**To decide before it is sent:** winget's [rule 1.5.4](https://learn.microsoft.com/en-us/windows/package-manager/package/windows-package-manager-policies) says that a program that stores personal information must do so "securely, by using modern cryptography methods". The access token and the records are plain files in the user's own folder today. Suggestion: first let Windows encrypt the access token for the user's account (DPAPI, which needs no new package). The records stay readable for their owner, and [PRIVACY.md](../PRIVACY.md) says so.

The entries were checked on 30 December 2026 against the schemas of winget 1.28 and of the MCP registry (2025-12-11). winget itself hasn't seen them.
