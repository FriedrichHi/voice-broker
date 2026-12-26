# The Linux service

This is the way with separate accounts and a policy file that you write by hand. It has no settings page. If you want to use the broker on your own computer with a settings page, follow [the settings guide](setup-ui.md) instead.

## Local smoke test

Run this section in an isolated Linux development account with the virtual environment from the README active. On Debian and Ubuntu that environment needs the `python3-venv` package. The example uses the same account on both sides for an uptime check. It offers no security separation. Keep clients with access to real files and credentials disconnected.

```sh
umask 077
export VOICE_BROKER_STATE="$(mktemp -d)"
export VOICE_BROKER_CONFIG="$PWD/examples/broker.toml"
export VOICE_BROKER_SOCKET="$VOICE_BROKER_STATE/ops.sock"
export VOICE_BROKER_CLIENT_USER="$(id -un)"
voice-broker &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
for i in $(seq 1 50); do test -S "$VOICE_BROKER_SOCKET" && break; sleep .1; done
python - <<'PY'
import asyncio
from voice_broker.mcp_adapter import ops_run
reply = asyncio.run(ops_run("demo.uptime"))
assert reply["state"] == "done", reply["state"]
print(reply["result"]["output"])
PY
kill "$pid"
wait "$pid" || true
trap - EXIT
```

Only loopback port 8790 is used. If the broker fails to bind, stop and check for a port conflict. The temporary directory contains the local test database and audit file. No notification server is required for this read. The other actions need a working approval channel.

## Separate the accounts before connecting a model

Install the wheel and configuration under administrator control. Give the broker its own unprivileged user, private state directory and read-only access to the policy and ntfy token. Run the MCP client as another user. Give it access only to the socket through a shared group and a setgid runtime directory. The broker checks the connecting Linux UID. It cannot distinguish clients that share that user.

| Broker setting | Purpose |
| --- | --- |
| VOICE_BROKER_CONFIG | Absolute path to a root-owned policy based on examples/broker.toml |
| VOICE_BROKER_STATE | Private directory for SQLite, passkeys, STOP and audit records |
| VOICE_BROKER_SOCKET | Socket path shared with the adapter |
| VOICE_BROKER_CLIENT_USER | Only account permitted to submit MCP requests |

For a local Codex client, configure an absolute path to the installed adapter. Replace both example paths to match the installation.

```toml
[mcp_servers.voice_ops]
command = "/opt/voice-broker/bin/voice-ops"

[mcp_servers.voice_ops.env]
VOICE_BROKER_SOCKET = "/run/voice-broker/broker.sock"
```

The equivalent Hermes configuration uses the same socket.

```yaml
mcp_servers:
  voice-ops:
    command: /opt/voice-broker/bin/voice-ops
    trust: untrusted
    env:
      VOICE_BROKER_SOCKET: /run/voice-broker/broker.sock
```

Restart the client and ask for `ops_list`, then `ops_run` with action `demo.uptime`. Check the returned id with `ops_check`. Never repeat a request after a timeout without looking up its request key. Use separate policies or service instances if different clients need different rights.

## Pair a phone

Use a private ntfy instance with authentication, a read-restricted topic and a separate publisher token. Place only the publisher token at the policy's token file path with owner-only permissions. Configure the phone as the sole subscriber. The broker posts the prompt and approval capabilities to that channel. Treat the server and subscriber as trusted.

The broker speaks plain HTTP and waits on the address in `listen`. Your own reverse proxy serves it to the phone over HTTPS. `approval_url` is that HTTPS address, because the buttons in a notification run on the phone. If it named a loopback address, the phone would call itself, so the broker refuses such a policy. Whether your phone can really reach the address only a test shows.

```toml
[broker]
approval_url = "https://phone.example.org"
listen = "http://127.0.0.1:8790"
passkey_url = "https://phone.example.org"
rp_id = "phone.example.org"
```

Passkeys need that trusted HTTPS address. `passkey_url` is the same address and `rp_id` its host name. Without a proxy you can leave out `listen` and give `approval_url` a plain `http://host:port` on an encrypted private network that the phone can reach. Use a port other than 80 there, or set `listen` as well. Level C then isn't available. Forward only the approval listener. Never expose the raw listener or Unix socket to the internet. Disable request and body logging at the proxy.

Run `voice-passkey` as the broker account with the same environment. Open the enrollment link on your phone. The first link authorizes enrollment, so protect the notification channel first. Verify with `voice-passkey --list`. Deny a preview first and verify nothing ran. Approve a second preview and check the receipt. Test `demo.verify` with a passkey. Test a five-minute named window and use Stop.

## Availability and shutdown

A service manager can start the broker at boot. Start the stdio adapter on demand from the client. A laptop-only installation goes offline during sleep or shutdown. An always-on hub can keep serving other targets while the laptop is asleep. The target must still be awake to run a task.

The Stop button on the phone closes the one window its notice belongs to. The stop action closes all of them. Requests that still wait are not affected: deny them, or let them run out. Place a file named STOP in the state directory for maintenance, then stop the service and check workers separately. A stopped broker cannot retract a completed command. A restart clears session windows. Keep disabled services disabled across restarts. This preview installs no background service automatically.
