# Optional Linux workers

The two worker files are part of the Python package, because the desktop version uses them directly. This page is about the other way: a separate Linux machine that the broker reaches over SSH. It gets a copy of the two files and doesn't need the package. Workers are experimental. They can use up model quota and change files. The offline demo and default policy never start them.

## Before connecting

Use a dedicated non-administrator account named `worker` on an isolated Linux test machine. Give it a disposable, trusted Git checkout at `/home/worker/workspace` with a real .git directory. Keep every other project, signing key, deployment credential and desktop browser profile off the test machine. Set no model API keys in the worker environment. Check the actual login and billing route of each enabled CLI.

Copy only `voice_broker/workers/managed_sessions.py` and `voice_broker/workers/hermes_turn.py` into `/opt/voice-workers` on the target. Make these files administrator-owned and read-only to the worker. Use Python 3.12 or newer, Git, and a PATH with the chosen launcher under `/home/worker/.local/bin`. Check with the worker account

```sh
/usr/bin/python3 -IB /opt/voice-workers/managed_sessions.py codex-list
/usr/bin/python3 -IB /opt/voice-workers/managed_sessions.py hermes-list
```

These list checks do not contact a model. Review the worker scripts before enabling model turns. Test stopping and recovery on the target before you rely on them.

* **Codex** uses a workspace-write sandbox and requests disabled workspace network access. The CLI itself needs a connection to its provider. The example uses recent Codex CLI flags. Confirm support for the selected release and verify the actual sandbox on the target.
* **Hermes** uses a managed Hermes installation and its runtime launcher. It requests OpenAI Codex OAuth, checks the provider endpoint, disables built-in model tools and offers a limited interface to tracked text. The model identifier is pinned in the example. Confirm account entitlement before use. A model can still read sensitive content inside an allowed file and write harmful code. Review every diff independently.

## Connect the broker

Start with `examples/worker.toml` as a separate policy. Replace the sample host and notification settings. Provision a dedicated SSH key and verify the target's host key independently. The policy runs a fixed Python command over SSH. The SSH account itself has wider rights, so isolate it and protect the private key. Test with the listing actions before approving a turn.

New sessions always use the one workspace. A follow-up first resolves a session name to its generation and thread. The worker refuses a mismatched target. The operator may grant up to 120 minutes for the eligible operations. Interrupts require their own tap in this example. Ending a session keeps its transcript under the worker's private state directory. Ending or interrupting doesn't reverse edits and can't call back something already sent elsewhere.

## What a session's status says

Each turn has its own worker process. It holds a lock for as long as it lives, so a turn whose worker is gone is noticed at a look at the list, for a turn that was just starting or stopping after 20 seconds.

| Status | Meaning |
| --- | --- |
| `starting`, `running` | a worker is responsible for it |
| `stopping`, `ending` | the stop was requested and isn't confirmed yet |
| `idle` | finished with an answer, ready for a follow-up |
| `interrupted`, `timed-out`, `output-limit` | stopped, and every program it started is gone. `output-limit` can also mean that the answer itself was too long to keep |
| `failed` | the agent ended without a usable answer |
| `not-started` | its worker never began, so nothing ran |
| `lost` | its worker vanished during the turn. What the turn did is unknown, and whether something of it still runs can't be ruled out. Look at the folder before you go on. An interrupt stops what can still be found and turns this into `stop-unverified` |
| `stop-unverified` | the stop was carried out, but it can't be shown that nothing is left, or something would not stop. Ending the session again removes it from the list, unless something of it can still be seen running. Then that is stopped first |

The receipt of a start or an interrupt only says that the request arrived. The status says what came of it. A turn is stopped after an hour, after 64 MB of output, or when you interrupt or end it: first with a polite request, after three seconds by force (on Windows by force at once). When a turn ends normally, programs it left running are stopped as well, except on Windows. Nothing is ever started again on its own. On Linux the list says so if programs of a lost turn can still be seen running. Then a follow-up is refused, and an interrupt stops them.

On Linux this covers every program the turn started, including ones that detached, as long as the turn's worker lives. If the worker itself was killed, a program that detached and dropped its environment can't be found any more, so it may run on, and a later stop only says `stop-unverified`. On macOS programs that detached can be missed, and Windows only stops the tree that is still connected, so both always say `stop-unverified`.

An answer starts with a line such as `[turn 3, idle, part 1 of 2]`. If the last turn has no answer, that line says so and names the older turn the text comes from.
