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

1. In the repository's settings, create the environment `pypi`: only tags that match `v*`, and the owner as the one who has to approve. Without this, GitHub makes the environment by itself, with no protection.
2. A rule for tags `v*`: nobody can move or delete them, the owner included. Only somebody who may write to the repository can make one.
3. On PyPI, name exactly this repository, `publish-pypi.yml` and `pypi` as the publisher. PyPI only reserves the name with the first upload.

## A release, in this order

With `0.1.0a7` as the example. Step 2 makes the tag public, and step 3 files that people signed in to GitHub can download. The release itself begins with step 5.

1. On `main`, reviewed: the version in `pyproject.toml` and `mcp/server.json`, the date in `CHANGELOG.md`, and the sentences that say there is no release or no download yet (`grep -rn "yet" README.md CHANGELOG.md docs packaging`). The README says how to install from PyPI: `uv tool install --python 3.13 voice-broker` (without the number, uv may take a Python that is too old for macOS and Windows), then `voice-desktop open`.
2. The tag, on exactly that commit: `git tag v0.1.0a7 COMMIT`, then `git push origin v0.1.0a7`. It starts nothing by itself.
3. Both workflows, on the tag: `gh workflow run windows-installer.yml --ref v0.1.0a7` and `gh workflow run publish-pypi.yml --ref v0.1.0a7`. The second one builds and checks the package, then waits for the approval. Look whether both runs show the commit of the tag.
4. Download the installer from its run, and note the checksum that the run shows. Try it on a real Windows computer: install, connect a phone, one session, update, remove.
5. Approve the waiting run. Then look whether the page on PyPI is right, and install it from there once.
6. A release on GitHub for the tag, marked as a preview while the version has an `a`, `b` or `rc`. Attach the installer that was tried, under the name it has, and put its checksum into the text. Never replace the file afterwards: winget refuses one with another checksum.
7. The MCP registry, with its own program: `mcp-publisher login github`, then `mcp-publisher publish` in `mcp/`.
8. winget, as below.

If something goes wrong after step 2, the tag stays, and the next try gets the next number. First cancel a publishing run that still waits for the approval, or the next one waits behind it.

## winget

1. `python packaging/winget/entry.py CHECKSUM OUTPUT_FOLDER`, on the released commit, with the checksum from step 4 above. It downloads the installer from the release and stops if that isn't the file that was tried. Then it makes the folder winget wants.
2. On Windows: `winget validate` with that folder, then a try in Windows Sandbox with `Tools\SandboxTest.ps1` from [winget's repository](https://github.com/microsoft/winget-pkgs). Try a silent installation, and an update as soon as there are two versions.
3. The owner sends it as a pull request to that repository and accepts Microsoft's agreement for contributors.

What the entry says and why:

- The version has four numbers, because winget compares versions partly as text: `0.1.0a10` could count as older than `0.1.0a7`. [How they are counted](windows/README.md#building-it).
- The product code is the installer's `AppId` with `_is1` behind it, as Inno Setup registers it. It never changes, because Windows recognizes the program by it.
- winget doesn't install it from a terminal that runs as administrator. The installer alone would, but Voice Broker doesn't run that way, so after an update it would stay off.
- [Two numbers](../docs/desktop.md#when-winget-says-that-it-failed) with which the installer says no.

**To decide before it is sent:** winget's [rule 1.5.4](https://learn.microsoft.com/en-us/windows/package-manager/package/windows-package-manager-policies) says that a program that stores personal information must do so "securely, by using modern cryptography methods". Windows encrypts the access token for the user's account (DPAPI). One from an earlier version is encrypted at the next start, or stays readable if Windows can't do it then. The records, such as requests and conversations, are plain files in the user's own folder, and [PRIVACY.md](../PRIVACY.md) says so. Whether that is enough is for winget's reviewers to say.

The entries were checked on 30 December 2026 against the schemas of winget 1.28 and of the MCP registry (2025-12-11). winget itself hasn't seen them.
