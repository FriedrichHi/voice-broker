# Files for app stores and package sites

Nothing here has been submitted anywhere, and there is no release yet.

| Folder or file | For | Before it can be used |
| --- | --- | --- |
| `winget/` | Windows' own `winget install` | a release with the installer; its address and checksum in the installer file; `winget validate` and a test in Windows Sandbox |
| `../.github/workflows/publish-pypi.yml` | the Python package site, for `uv tool install voice-broker` | an account there that trusts this workflow, and a version tag. Started by hand |
| `mcp/server.json` | the [MCP registry](https://github.com/modelcontextprotocol/registry) | the package on PyPI, the line `mcp-name: io.github.FriedrichHi/voice-broker` in the README that PyPI shows, and a command `voice-broker mcp` that does what `voice-desktop mcp` does today. The entry assumes a command with the package's name, because at least VS Code puts that name into the call. It only answers usefully once Voice Broker runs on that computer and is set up |
| `store-texts.md` | descriptions, keywords and the answers stores ask for | reading them again when the program changes |

## Before anything is published for the first time

1. In the repository's settings, create the environment `pypi`: only tags that match `v*`, and one person has to approve. Without this, GitHub makes the environment by itself, with no protection.
2. A rule for tags `v*`: only the owner can create them, nobody can move or delete them. Tag only a commit on `main` that was reviewed. The workflow can also be started through GitHub's interface for programs, so these two rules are what protects it.
3. On PyPI, name exactly this repository, `publish-pypi.yml` and `pypi` as the publisher.

## Before the entry goes to winget

- Winget compares versions partly as text, so `0.1.0a10` could count as older than `0.1.0a7`. For Windows the version is to become four plain numbers: `0.1.0a7` is `0.1.0.7`, and the final `0.1.0` will be `0.1.0.100`. The build for that comes with the installer, which has to report the same number. Test silent installation and an update.
- The [rules for winget](https://learn.microsoft.com/en-us/windows/package-manager/package/windows-package-manager-policies) (1.5.4) ask for safe storage of personal information. The access key and the records are plain files in the user's own folder today. Decide how the program meets this first.

The product code in the winget file is reserved for the planned installer: its `AppId` with `_is1` behind it, as Inno Setup registers it. After that it never changes, because Windows recognizes the program by it. Compare it with what the real installer registers.

The formats were checked on 26 December 2026 against the schemas of winget 1.28 and of the MCP registry (2025-12-11).
