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

The page opens in your browser. If it doesn't, open the private file whose address is shown, on that same computer. The file is removed after the first use. The page locks itself when it hasn't loaded or saved anything for 30 minutes. Keep its address private and never forward it. Closing the page doesn't stop Voice Broker. **Stop Voice Broker** does: it closes all windows, and it stays off until you start it again. Sessions that are already working go on.

To look at the page without setting anything up, run `python -m voice_broker.preview` from a writable folder with the installed environment active and open the file it makes. The code there is 123456. It uses made-up data and never touches your real settings.

## The first start

The page leads you through six steps. You can stop at any point: phone, folder and agents are only saved once you enter the code. What you change on the other pages before that is saved when you say so.

1. **Welcome** shows what you need and what was already found.
2. **Agents and folder.** Choose Codex, Hermes or both, and enter the full path of one folder that uses Git. Use a copy you could do without. Check beforehand that each agent works by itself and which account pays for it. Codex works in its workspace-write sandbox without network. Hermes gets a limited set of file tools and no shell. See the [security model](../SECURITY.md).
3. **Your phone.** Install the [ntfy app](https://docs.ntfy.sh/subscribe/phone/), add your server and sign in with a user who may only read the topic. On the page, enter the server, the topic, and an access token of a user who may only write to it. The QR code contains only the address of the topic.
   The **private address of this computer** is what your phone opens to approve. It has to start with https://, be reachable for your phone and for nobody else, and lead to `127.0.0.1:8790` on this computer. One way is [Tailscale Serve](https://tailscale.com/kb/1312/serve) with `tailscale serve --bg 8790`. With a proxy of your own: no redirects, no log of request bodies, and a name that stays the same, because passkeys belong to it. Never forward the settings page.
4. **Summary** says what will be saved, what leaves this computer, and what runs without asking you. **Check and send a code** then checks the programs, the folder and the server, and sends the code. The server check asks for the [latest message without signing in](https://docs.ntfy.sh/subscribe/api/) and goes on only if the server refuses. It can't tell who else has a login.
5. **Code.** Enter the six digits from your phone within five minutes. You have five tries. The page shows exactly what will be saved.
6. **Done.** The setup is saved, and Voice Broker is started. If it doesn't start, the page says why. Copy the text for your assistant into its settings file, leave `trust: untrusted` for Hermes as it is, and restart that program. Then ask it for `desktop.status` in a new conversation. You can also send a test request to your phone here.

Later, under **Phone**, you can add a passkey. No real action needs one in this version. To remove one, run `voice-desktop devices` and then `voice-desktop remove ID`, with the ID it shows.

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

## The settings

Every setting has one line that says what it does. The i beside it says more, and "Changed" marks what differs from the default. **Save and restart** is needed while Voice Broker runs, because it reads its settings when it starts.

| Page | What is there |
| --- | --- |
| Overview | whether it runs, open windows and sessions, the last requests |
| Phone | the connection, a test request, passkeys |
| Agents | which agents are in use, their models, and the text for your assistant |
| Permissions | the longest window, how long a request waits, how many may ask in an hour, what is kept |
| Reminders | reminders, quiet hours, how loud notices are |
| How it talks to you | wishes for your assistant. They count from the next time it connects. It can ignore them |
| What runs and where | where things are kept, what runs in the background, what leaves this computer, the log, and starting with this computer (off until you switch it on) |
| Copy settings | your wishes and reminders as a file for another computer. Never tokens, passkeys, folders, your own words or anything under Permissions |
| Help | the usual hurdles, and a report that you save and send yourself |

## What you can't change here

- **The level of an action.** The list of actions and their levels are built in. Status, listing and reading run at once, and so does closing windows. Starting, messaging, interrupting and ending a session, opening a window and the tap test need a tap. Only the passkey test needs the passkey, so no real action is protected by it today.
- **What a window covers.** Always starting, messaging and ending sessions, never interrupting. After 60 actions in one window the phone is asked again, unless another open window covers the request.
- **Your own actions or other machines.** They need the [Linux service](setup.md) and its [policy file](policy.md).
- **The repository folder, the phone connection and which agents are connected.** They are saved once, when you enter the code. After that you can only switch a connected agent off and on.

For another folder or phone connection set up a new profile: `voice-desktop --profile FOLDER init`, then `voice-desktop --profile FOLDER settings`, with the full path of a folder that doesn't exist yet. Only one of them can run at a time.

## If the access token can't be read any more, or you want a new one

On Windows the access token is encrypted for your user account. Windows can't open it any more if, for example, somebody else reset the password of that account, or if you copied the settings folder to another computer. Then Voice Broker doesn't start and says so.

1. Stop Voice Broker. Make a new token on your ntfy server, for the user who may only write to the topic, and delete the old one there.
2. Open the settings folder: **What runs and where**, then **Open folder** beside **Settings and records**. Open the file `ntfy-token` with a text editor, replace everything in it with the new token, and save it.
3. Start Voice Broker again. On Windows it then tries to have the file encrypted. **What runs and where** says whether that worked.

A version from before this was added (30 December 2026) can't read the encrypted file, and its messages don't reach your phone. So don't use an old and a new installation in turn with the same settings folder. If you go back to an old one, save a new token as above. It stays readable then. A newer version tries to have it encrypted again.

## If a settings file is damaged

Voice Broker never overwrites a file it can't read. Stop it, move its settings folder to another place and start again. You then set up your phone anew. The old folder still has your records.

| System | Settings folder |
| --- | --- |
| Windows | `%LOCALAPPDATA%\VoiceBroker` |
| macOS | `Library/Application Support/VoiceBroker` in your home folder |
| Linux | `.local/share/voice-broker-desktop` in your home folder |
