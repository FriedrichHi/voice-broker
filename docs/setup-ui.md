# Set up Voice Broker on this computer

Use a normal, private desktop account on a computer you trust. It needs to be awake for phone controls to work. A separate always-on machine is optional. This panel only manages a local desktop profile. The [Linux service](setup.md) has no panel, there an administrator writes the policy file by hand.

## Open settings

Use the Voice Broker icon if you have one. Or, after [desktop installation](desktop.md), open a terminal in the extracted folder. Choose the command for your system.

| Computer | Command |
| --- | --- |
| Windows | `.\desktop\Windows.ps1 settings` |
| macOS | `bash desktop/macOS.command settings` |
| Linux, installed with `desktop/Linux.sh` | `sh desktop/Linux.sh` |
| A manual install | `voice-desktop settings` in the installation environment |

For a fresh Linux desktop profile, create a Python 3.13 environment outside your agent checkout. Activate it, run `python -m pip install .` from the extracted source and run `voice-desktop init` once. Keep the environment available.

The panel opens in your browser. If necessary use the private file link printed by the command on that same computer. The link is removed after the first successful settings request. The panel expires after 30 minutes without an explicit request. Ctrl+C in the settings terminal closes the panel. Keep its temporary address private and never proxy it. The broker has its own lifecycle. To stop it, choose **Stop broker**. This closes approval windows and prevents automatic startup until you enable it again. An agent turn already running can continue.

To try the interface offline, run `python -m voice_broker.preview` from a writable folder with the installed environment active. Open the resulting HTML file. The simulated phone code is 123456. This file works without a server and uses sample data. Closing it clears your edits. It can export real portable preferences.

## First connection

1. **Agents** checks for Git, Codex and Hermes on PATH. Select one or both agents. Enter an absolute path to a separate disposable Git checkout. Check each CLI login and model billing route. Codex uses a workspace-write sandbox with network disabled. Hermes uses a restricted file interface without shell, delegation, scheduling, external messaging or approval tools. See the [security model](../SECURITY.md).
2. **Phone & ntfy** offers guided setup, an existing private topic, or a downloadable self-hosting template. You can postpone pairing and run the broker with only the local status action. The repository and agent selection are saved together when you verify the phone.
3. On your phone, install the [ntfy app](https://docs.ntfy.sh/subscribe/phone/). Add the server and sign in as the read-only subscriber. Subscribe to the exact protected topic. The QR image contains its HTTPS address only. If your camera opens a browser, enter the topic and server in the app manually. Protect the QR image.
4. Set up a second, private HTTPS origin pointing to the desktop approval listener on `127.0.0.1:8790`. Keep the hostname stable for passkeys. The phone must trust its certificate. Forward the approval service only. Avoid redirects and disable request body logging. Never forward the settings port.
5. Enter the write-only ntfy token on the computer. Choose **Send test code** and confirm the destination. The panel requests the [latest message without credentials](https://docs.ntfy.sh/subscribe/api/) and proceeds only when the server responds with 401 or 403. It sends a six-digit code to the topic. Enter it within five minutes. Five attempts are allowed. While the code waits, the page shows exactly what will be saved and locks the form. To change something, choose **Start over**. If delivery fails, verify credentials, subscription, routing, proxy headers and app background delivery. An anonymous access check cannot prove the identity of every authorized subscriber.
6. Start the broker. Choose **Send enrolment link** and open the link only on your phone. Refresh devices. Decline **Test tap**, then accept **Test passkey**. Check both outcomes in recent activity. These actions run no agent. To revoke a device, run `voice-desktop devices` and then `voice-desktop remove ID` locally, with the ID it shows.
7. In **Agents**, merge the client blocks into the matching configs. Leave Hermes untrusted. Restart each client, then check `desktop.status` in a fresh conversation in each app. The broker cannot infer client login, available quota or desktop integration from a CLI on PATH. See [desktop verification](desktop.md) for a sample request and sign-in startup options.

## Optional private ntfy server

Skip this section if you already have a restricted topic. The [Compose template](../voice_broker/ui/ntfy.yaml) uses the [ntfy 2.38.4 image](https://github.com/binwiederhier/ntfy/releases/tag/v2.38.4). Review the [installation instructions](https://docs.ntfy.sh/install/) and [authentication and access controls](https://docs.ntfy.sh/config/) before deploying. The installer never provisions a public channel, runs Docker or changes a firewall.

Use a new private project directory on a trusted host with Docker Compose. Save the template there as `ntfy.yaml`. Configure a private HTTPS reverse proxy to loopback port 8085. The template creates persistent data in a Docker volume, denies anonymous access and sets a 15-minute message cache. Protect the volume and any backups. Choose a unique topic and substitute your real HTTPS origin. Use the same values in the panel.

```sh
export NTFY_BASE_URL=https://notify.example.org
topic=voice-sample
docker compose -f ntfy.yaml config -q
docker compose -f ntfy.yaml up -d
docker compose -f ntfy.yaml exec ntfy ntfy user add subscriber
docker compose -f ntfy.yaml exec ntfy ntfy user add publisher
docker compose -f ntfy.yaml exec ntfy ntfy access subscriber "$topic" ro
docker compose -f ntfy.yaml exec ntfy ntfy access publisher "$topic" wo
docker compose -f ntfy.yaml exec ntfy ntfy token add publisher
```

Wait for the first startup to create the account database before adding users. Choose distinct passwords at the prompts. Keep the publisher token out of command history, chats and bug reports. Only the subscriber login belongs on the phone. Check that the publisher cannot read the topic, the phone cannot publish, and anonymous users have neither permission. Use a separate topic for each computer. Review mobile background delivery on your specific device before depending on alerts.

## What you can't change here

- **The level of an action.** The list of actions and their levels are built in. Status, listing and reading run at once, and so does closing windows. Starting, messaging, interrupting and ending a session, opening a window and the tap test need a tap. Only the passkey test needs the passkey, so no real action is protected by it today.
- **What a window covers.** Always starting, messaging and ending sessions, never interrupting. After 60 actions in one window the phone is asked again, unless another open window covers the request.
- **Your own actions or other machines.** They need the [Linux service](setup.md) and its [policy file](policy.md).
- **The repository folder, the phone connection and which agents are connected.** They are saved once, when you verify the phone. After that you can only switch a connected agent off and on. For anything else set up a new profile.

## Customize and transfer

**Workflow** has Guided, Balanced and Advanced starting points. Voice, progress, memory and renewal settings guide the connected assistant. The client controls whether speech or background continuation is available. Additional instructions are sent to the client. Never enter secrets. **Privacy & access** enforces local window limits, expiry and rate limits. A named window may cover the same session name across enabled agents. The broker always requires a fresh approval for new windows. Shortening retention removes older settled request records on startup. It does not erase backups, logs or agent files. **Clear on end** deletes a session's questions and answers when it ends. The audit file and the settled requests keep the text of the task.

**Notifications** controls reminders, quiet hours and priority. Optional browser notifications report generic outcomes while the panel is connected. Browser permission is scoped to the current local origin and may need to be granted again. ntfy handles phone decisions. The desktop panel sends no approval links through other messengers.

1. Stop the broker before saving settings. Start it again when ready. Reconnect MCP clients to refresh their guidance.
2. On the first computer, choose **Transfer settings → Export settings**. Share only the JSON file. Never copy a profile directory.
3. On another computer choose **Choose JSON file**. Inspect the old and new values. The panel accepts only a complete v1 profile up to 8 KB with recognized options. Extra fields, duplicate keys and unknown formats are rejected.
4. Choose **Apply changes**. To undo, select **Review previous settings**, review the differences and apply them. Each import replaces the previous portable backup. Repository paths, registered devices, secrets, live grants, agent permissions, model choices, free text, memory, retention, quiet hours and local approval limits stay on each computer.

**Support** shows the exact diagnostics available for download. It includes the OS family, broker state, detected tools, pairing flags and session counts. Review the report before sharing. No report is sent automatically.
