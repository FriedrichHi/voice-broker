# Windows and macOS

You set this version up on a [settings page](setup-ui.md) or with the commands below, not in a policy file. The list of actions and their levels are built in.

One local broker can serve Codex and Hermes together. It runs under a signed-in user and goes offline during sleep or shutdown. An optional login item starts it again next time. The apps launch their own lightweight stdio clients. A phone can approve requests over a private HTTPS connection.

This is an experimental preview for one trusted person. The Windows installer was tried on one machine on 19 December 2026. The macOS script has never been run on a Mac, only its syntax was checked. It does not install a voice UI, register a cloud connector, or take control of chats already open in an app. It starts new managed sessions. If you need isolation from a client running as your login user, use the [separate-account Linux deployment](setup.md).

After installation, you can follow the [guided browser setup](setup-ui.md) or use the manual commands below. For guided pairing, open settings in place of the first start command. Stop a running broker before saving any changes.

## The short way

Double-click `Voice Broker.cmd` (Windows) or `Voice Broker.command` (macOS) in the unpacked folder, or run `sh desktop/Linux.sh` there. It does step 1 below if that wasn't done, adds an icon and opens the settings page. Choose **Start broker** there. You find the blocks for your assistant's configuration under **Agents**; step 2 calls them the `clients` output. Then keep going from [step 2](#2-verify-a-read-before-enabling-agents), and run the `doctor` command there to see **Live catalogue OK**.

- `Voice Broker.cmd` runs `desktop/Windows.ps1 open` with the script policy bypassed for that one run. Your policy setting stays as it is, and one set by your organization still wins. If you would rather not, use the commands below.
- On Windows it asks with tick boxes where you want an icon. If one is there already, it doesn't ask and leaves it alone. To remove Voice Broker, remove the icons too: `.\desktop\Windows.ps1 remove-icons`, or delete the icon on macOS.
- A newer version is not installed over one that works. Stop the broker, close the apps that use it, and wait until the settings page has expired (30 minutes after its last use) or sign out and in again, because Windows keeps files in use. Then delete the runtime folder (VoiceBrokerRuntime, on Linux `~/.local/share/voice-broker-runtime`) and start with a click again. Your settings are in another folder and stay. Only a version from before there was an icon is brought up to date by the click.

## 1. Install in your user account

Extract the complete archive to a local folder. Open a terminal there. The installer uses a private virtual environment and downloads Python packages. Review the script first. It refuses to overwrite an existing runtime. Install [CPython 3.13 or newer](https://www.python.org/downloads/) with pip and venv. Keep normal script policy and run without administrator rights.

### Windows x64

Use PowerShell with the Python launcher installed. The installer uses the existing Python 3 runtime selected by the launcher. Python 3.13 and 3.14 are supported. If local policy prohibits downloaded scripts, use the manual commands below. Windows requires Python 3.13 or newer for private [directory creation](https://docs.python.org/3/library/os.html#os.mkdir).

```powershell
py -3 --version
.\desktop\Windows.ps1 install
.\desktop\Windows.ps1 start
```

Manual installation with the same paths, for a fresh install only

```powershell
$runtime = Join-Path $env:LOCALAPPDATA 'VoiceBrokerRuntime'
if (Test-Path $runtime) { throw 'Existing runtime' }
py -3 -I -m venv $runtime
if ($LASTEXITCODE) { throw 'venv failed' }
& "$runtime\Scripts\python.exe" -I -m pip install .
if ($LASTEXITCODE) { throw 'pip failed' }
$vb = "$runtime\Scripts\voice-desktop.exe"
& $vb init
if ($LASTEXITCODE) { throw 'Profile already present or unavailable' }
& $vb serve
```

In a second terminal, set this variable for the remaining commands

```powershell
$vb = "$env:LOCALAPPDATA\VoiceBrokerRuntime\Scripts\voice-desktop.exe"
& $vb doctor
& $vb clients
```

### macOS

Use Terminal. The same source supports Apple Silicon and Intel. Intel dependency resolution currently requires a source build of cbor2. Check that you have the compiler toolchain required by the package before proceeding.

```bash
python3.13 --version
bash desktop/macOS.command install
bash desktop/macOS.command start
```

In another terminal

```bash
vb="$HOME/Library/Application Support/VoiceBrokerRuntime/bin/voice-desktop"
"$vb" doctor
"$vb" clients
```

## 2. Verify a read before enabling agents

Look for **Live catalogue OK**. The first run exposes only the harmless `desktop.status` action. It opens no listener and uses no provider. The `clients` output has two separate blocks. Merge the TOML block into your Codex config and the YAML entry under Hermes's existing `mcp_servers` mapping. Retain the untrusted setting. Preserve all unrelated entries. Restart each app and open a fresh conversation in each one, including Desktop if used. Ask it to run

> Use voice-broker ops_list and ops_run with action desktop.status. Report the exact returned result.

Both clients should see **Desktop broker ready**. A CLI working alone does not establish that a desktop app loaded the same configuration. If `doctor` fails, check whether you started the broker in the same profile and whether a previous stop left a STOP file.

## 3. Enable one disposable repository and phone approvals

Read [the trust model](../SECURITY.md) first. Use a dedicated account with a local, trusted, non-linked Git checkout, real .git directory and no secrets. Keep the profile, executable search path, interpreter, agent installations and startup files outside the checkout. Verify each agent's CLI login and billing route separately. Git and each chosen agent must be on PATH at setup. Windows needs native .exe launchers. If only codex.cmd is on PATH, setup looks for the native binary in the adjacent npm package. It never executes the command script. Keep the entire installation outside your agent checkout. On macOS, make sure your terminal can find the CLI before configuration. The profile saves absolute executable locations and PATH directories for login sessions. Use the default CLI login in this account. Desktop workers omit inherited API keys, custom profile variables and provider URLs. Check the actual account and billing route before starting a turn.

Provide a private authenticated ntfy server and restricted topic. The publisher token is entered at the hidden prompt. Subscribe only the owner's phone. Configure a separate trusted HTTPS origin reachable by that phone, proxying only the approval service at `127.0.0.1:8790`. Keep access private, disable request and body logging and avoid redirects. Never expose the profile directory. The HTTPS hostname is also the passkey relying party. Test that the proxy sends POST bodies unchanged. MCP commands use private local files. The optional settings panel has a separate temporary loopback listener.

Stop the foreground broker with Ctrl+C. Substitute your own repository, HTTPS origins and topic in the command. Specify each desired agent once. You can omit either agent. Setup refuses to overwrite an already configured profile.

```powershell
& $vb configure --workspace "$HOME\workspace" --agent codex --agent hermes --approval https://phone.example.org --ntfy https://notify.example.org --topic private-topic
& $vb serve
```

```bash
"$vb" configure --workspace "$HOME/workspace" --agent codex --agent hermes --approval https://phone.example.org --ntfy https://notify.example.org --topic private-topic
"$vb" serve
```

In the second terminal use `& $vb enrol` or `"$vb" enrol`. Open the one-time link only on the intended phone. Use `devices` to list registered passkeys and `remove ID` to revoke one. Removing the last one prevents tier C actions until you enrol again. Keep the subscriber private because the first enrolment link grants access.

1. Try `desktop.verify`. It must require a passkey. The action only returns a confirmation.
2. Follow the [worker walkthrough](workflow.md). Deny a first start, then verify the session list is unchanged. Check every receipt by its original ID.
3. Approve a short window for one named session. Try a follow-up and read the answer. A different session must wait. Stop the window and verify another follow-up requires a fresh decision.
4. Repeat for each enabled agent. Codex requires a working workspace sandbox. Hermes requires a launcher supporting `--print-runtime-command` and an account entitled to the model configured in the worker. See [worker limitations](workers.md).

## 4. Optional startup and removal

Run these commands from the extracted archive. An existing item with the same name is preserved. Installation alone does not enable auto-start.

| Action | PowerShell | Terminal |
| --- | --- | --- |
| Start at next sign-in | `.\desktop\Windows.ps1 login` | `bash desktop/macOS.command login` |
| Check after signing in | `.\desktop\Windows.ps1 doctor` | `bash desktop/macOS.command doctor` |
| Stop now and block startup | `.\desktop\Windows.ps1 stop` | `bash desktop/macOS.command stop` |
| Allow a future start | `.\desktop\Windows.ps1 enable` | `bash desktop/macOS.command enable` |
| Remove automatic startup | `.\desktop\Windows.ps1 unlogin` | `bash desktop/macOS.command unlogin` |

Windows uses a limited interactive [scheduled task](https://learn.microsoft.com/en-us/powershell/module/scheduledtasks/new-scheduledtaskprincipal). macOS uses a per-user [LaunchAgent](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/CreatingLaunchdJobs.html). If the OS blocks registration, start manually. After enabling a stopped profile, use `start` or sign in again. Stop ends the broker and closes windows. Sessions that are already running continue. Interrupt or end them before you stop the broker.

To uninstall, stop the broker, remove automatic startup and remove the two client entries. The runtime can then be removed from the VoiceBrokerRuntime directory. Keep the separate VoiceBroker profile private. It contains credentials, passkeys, request records and worker history. On Windows these directories are under LocalAppData. On Mac they are under Library/Application Support in your home directory. Neither installer removes any user data.

## When winget says that it failed

This is for the Windows installer, which isn't offered for download yet. When it says no, `winget` shows one of these two numbers, with a short reason and a link to this page. Any other number comes from Windows or from the installer's own technique, for example when the disk is full.

| Number | What happened | What to do |
| --- | --- | --- |
| 7 | It stopped before it installed anything. Nearly always an agent is working or something of Voice Broker is still running. Rarely it is a newer version, an installation in another folder, or other files in its folder. | Let agents finish and close Codex, Hermes and other assistants. Then try again. |
| 9 | The new version was damaged or could not take its place. Normally the version from before is back, or, the first time, nothing is left. | Look at what your virus scanner says and close the assistants. Then try again. |

If it fails again, download the installer from the release page and open it: it says in words what is in the way. If Voice Broker doesn't open afterwards, restart the computer and run the installer once more. It then puts the good version back in its place.

Before it stops, the installer may already have closed the settings page and the connections of your assistants, so restart those. If Voice Broker ran, it is normally started again. Open it to make sure, and start it there if it is off. Your settings and records stay in every case.

`winget` refuses in a terminal that runs as administrator. Voice Broker doesn't run that way, so after an update it would stay off. Use an ordinary terminal.

## Validation scope

Run `py -3 -I tests/windows_install.py` from the extracted archive in a normal Windows terminal to exercise the installer, settings, two MCP clients and the desktop suite. This downloads dependencies into a temporary runtime, uses a disposable profile and leaves sign-in tasks alone. Allow several minutes. Use the actual machine for final testing. A sandbox that cannot open owner-only directories may fail before the broker starts.

The checks on GitHub run the tests on Windows, macOS and Linux. Test sign-in persistence, physical phone pairing and real app connections separately. See [settings](setup-ui.md) for the manual checks.
