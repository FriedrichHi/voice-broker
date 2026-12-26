# A walk through the workflow

Imagine you are away from the desk. A documentation task is in progress. You want to ask for a change, check the result, and leave the branch unpublished.

> **You:** List the sessions. Read the last answer from docs and tell me whether the draft is finished.
>
> **Assistant:** The draft is ready. The examples still use the old command.
>
> **You:** Request ten minutes for docs. Ask Hermes to update only the examples in the tracked guide. Ask Codex to check them. Leave publishing to me.
>
> **Phone:** Review the duration, target and covered actions. Approve only if they match.
>
> **You:** Read back the changed paragraphs. Stop the window.

This is an illustrative exchange. The offline demo simulates the authorization decisions. To operate real agents use the optional worker example and a private phone connection.

## What happens behind the conversation

| Step | Request | What to check |
| --- | --- | --- |
| Discover | `ops_list` | Read the catalogue for this installation |
| Inspect | `worker.hermes_sessions` | Match the name and current status |
| Authorize | `worker.window` with minutes `10` and sessions `docs` | Have the phone owner approve it, then use `ops_check` |
| Start | `worker.start_hermes_session` with name and text | Wait for the worker to become idle |
| Steer | `worker.message_hermes_session` with session and text | An idle follow-up targets the resolved session generation |
| Review | `worker.read_hermes_answer` with session and part `1` | Check the actual result separately from the launch receipt |
| Close | `worker.stop` | Windows close. Running turns are separate |

Replace `hermes` with `codex` for the other worker. Either worker can reuse a name during a grant. For single-agent access switch the other agent off on the settings page. With the Linux service remove its operations from the policy file, also from the list in `worker.window`. Prefer a single request instead of a window for a one-off job.

### How other connectors fit

* **Voice or text** submits the same MCP operation. A cloud chat service needs its own HTTPS gateway, registration, consent and grant. Local CLI sign-in does not supply those.
* **Memory** is a separate context source. An OpenViking search can find prior decisions. Check them against the repository. Memory never grants permission to run a task.
* **Project trackers** can supply a brief. Put the issue identifier in the task and read back the diff and test status before reporting completion. Keep write credentials away from the model worker.
* **Git hosting and deployment** belong behind explicit operations. Bind approval to the exact repository and revision. Treat production access as a separate decision. This example intentionally provides no publish operation.

When sharing a setup, publish synthetic policies, provider names, a diagram and tests. Leave out personal conversations, model credentials, machine names, notification topics and live project configuration.
