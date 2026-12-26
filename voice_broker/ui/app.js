"use strict";
const $ = (q) => document.querySelector(q);
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const demo = window.previewData;
const nav = {
  home: "Overview",
  agents: "Agents",
  phone: "Phone & ntfy",
  workflow: "Workflow",
  alerts: "Notifications",
  privacy: "Privacy & access",
  transfer: "Transfer settings",
  help: "Support",
};
const paths = {
  home: "M3 4h7v7H3z M14 4h7v7h-7z M3 15h7v6H3z M14 15h7v6h-7z",
  agents: "M3 5h18v14H3z M7 9l3 3-3 3m6 0h4",
  phone: "M8 2h8q2 0 2 2v16q0 2-2 2H8q-2 0-2-2V4q0-2 2-2 M11 18h2",
  workflow: "M3 6h4m4 0h10M3 12h10m4 0h4M3 18h6m4 0h8M7 4h4v4H7zM13 10h4v4h-4zM9 16h4v4H9z",
  alerts: "M6 10a6 6 0 1 1 12 0q0 5 2 7H4q2-2 2-7M10 20q2 3 4 0M12 2v2",
  privacy: "M12 2 3.5 6v5Q4 18 12 22q8-4 8.5-11V6Z M8.5 11.5l2.5 2.5 5-5",
  transfer: "M3 7h17m-4-4 4 4-4 4M21 17H4m4 4-4-4 4-4",
  help: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 4 3q-1 .5-1 2M12 17v.2",
  arrow: "M4 12h15m-6-6 6 6-6 6",
  check: "M4 12l5 5L20 6",
  moon: "M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11Z",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1",
};
const icon = (key, size = 19) =>
  `<svg aria-hidden="true" width="${size}" height="${size}" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" fill="none" viewBox="0 0 24 24"><path d="${paths[key]}"/></svg>`;
const art = `<svg class="art" aria-hidden="true" viewBox="0 0 342 213" fill="none" stroke="#1b5749" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
<ellipse cx="176" cy="187" rx="148" ry="12" fill="#70af98" opacity=".23" stroke="none"/>
<circle cx="181" cy="109" r="95" fill="#93ccaf" opacity=".27" stroke="none"/>
<path d="M37 67v-9q0-30 30-30h177q37 0 37 37v20" stroke="#639684" stroke-dasharray="3 7"/>
<path d="M36 177V74q0-9 10-9h153q10 0 10 9v103" fill="#fafff8"/>
<path d="M44 74h157v92H44z" fill="#1b5749"/>
<path d="M18 175h207l-9 11H28z" fill="#b9ddc9"/><path d="M97 176h44l-3 4h-38z" fill="#fff"/>
<path d="M60 92l8 6-8 6m14 0h11" stroke="#fff" stroke-width="3"/>
<path d="M62 121h38m-38 12h66m-66 12h49" stroke="#83cfae" stroke-width="4"/>
<rect x="144" y="15" width="69" height="45" rx="15" fill="#f8c779"/><path d="M158 36v4m7-10v15m7-21v27m7-18v9m7-14v19m7-15v10m7-6v3" stroke-width="3"/>
<rect x="237" y="62" width="75" height="128" rx="14" fill="#76b69c"/><rect x="232" y="59" width="75" height="128" rx="14" fill="#fffdf7"/>
<path d="M261 68h16M259 178h21" stroke-width="3"/>
<rect x="241" y="89" width="57" height="65" rx="9" fill="#daf0e3" stroke="none"/>
<circle cx="269" cy="113" r="16" fill="#17765e"/><path d="M262 113l5 5 10-11" stroke="#fff" stroke-width="3"/>
<path d="M254 139h30m-25 6h20" stroke="#629c88" stroke-width="3"/>
<path d="M11 103h12m-6-6v12M304 35h13m-6-6v12M93 41h9m-4-5v10" stroke="#5b9885"/>
</svg>`;
let token = "",
  page = "home",
  s,
  draft,
  // The setup the server is waiting to confirm, as the server reported it. While it waits, the form
  // is locked: what the page shows is what will be saved.
  pending = null,
  method = "guided",
  qr = null,
  profile = "",
  changes = null,
  busy = false,
  lost = false,
  toastTimer,
  themeOverride;
const setup = { workspace: "", ntfy: "", approval: "", topic: "", agents: [] };
if (!demo) {
  token = location.hash.slice(1) || sessionStorage.getItem("voiceSession") || "";
  history.replaceState(null, "", "/");
  sessionStorage.setItem("voiceSession", token);
}
function toast(msg) {
  clearTimeout(toastTimer);
  $("#toast").hidden = false;
  $("#toast").textContent = msg;
  toastTimer = setTimeout(() => ($("#toast").hidden = true), 6500);
}
function confirmAction(title, text, label) {
  const dialog = $("#modal");
  dialog.returnValue = "no";
  $("#question").innerHTML = `<h2>${esc(title)}</h2><p>${esc(text)}</p>`;
  $("#confirm").textContent = label;
  dialog.showModal();
  return new Promise((resolve) => (dialog.onclose = () => resolve(dialog.returnValue === "yes")));
}
async function api(op, data = {}) {
  if (demo) return window.previewCall(op, data);
  const response = await fetch("/api", {
    method: "POST",
    headers: { "X-Voice-Session": token, "Content-Type": "application/json" },
    body: JSON.stringify({ op, ...data }),
  });
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "Open Voice Broker again with its icon, or from the terminal.");
  return result;
}
const button = (id, text, kind = "", disabled = false) =>
  `<button data-action="${id}" class="${kind}" ${disabled ? "disabled" : ""}>${text}</button>`;
const link = (id, text, kind = "") => button("go-" + id, text, kind);
const tip = (text, warn = false) => `<div class="tip ${warn ? "warn" : ""}">${text}</div>`;
const title = (name, sub) => `<h1>${name}</h1><p>${sub}</p>`;
const card = (name, sub, content) =>
  `<section class="card"><h2>${name}</h2>${sub ? `<p>${sub}</p>` : ""}${content}</section>`;
const row = (text, sub, control = "") =>
  `<div class="step"><div><h3>${text}</h3><p>${sub}</p></div>${control}</div>`;
const controls = (...buttons) => `<div class="actions">${buttons.join("")}</div>`;
const badge = (text) => `<span class="pill">${esc(text)}</span>`;
const grid = (...controls) => `<div class="grid">${controls.join("")}</div>`;
const labels = {
  appearance: "Appearance",
  clock: "Clock",
  preferred: "Preferred agent",
  speech: "Spoken answers",
  progress: "Progress updates",
  readback: "Read back changes first",
  clarify: "Clarify ambiguous requests",
  continueChat: "Continue in text after a call",
  window: "Suggested window",
  renew: "When a window expires",
  combine: "Group waiting requests",
  cadence: "Remind every",
  reminders: "Maximum reminders",
  priority: "Window notice priority",
  ceiling: "Maximum window",
  expiry: "Approval timeout",
  limit: "Approvals per hour",
  namesOnly: "Require named sessions",
  quiet: "Quiet hours (local)",
  nudge: "Repeat waiting alerts",
  retention: "Settled requests",
  history: "Worker transcript",
  memory: "Memory guidance",
  events: "Desktop notifications",
  codex: "Allow Codex",
  hermes: "Allow Hermes",
  codexModel: "Codex model",
  hermesModel: "Hermes model",
  effort: "Codex reasoning effort",
  note: "Additional guidance for connected clients",
};
const names = {
  "clear-on-end": "Clear on end",
  openviking: "Use connected OpenViking",
  frequent: "Frequently",
  milestones: "At milestones",
  completion: "On completion",
  retain: "Keep",
  off: "Off",
  failures: "Failures only",
  all: "All outcomes",
  stop: "Stop steering",
  ask: "Ask first",
  codex: "Codex",
  hermes: "Hermes",
  true: "On",
  false: "Off",
};
function pretty(k, v) {
  if (k === "priority") return ["", "Minimum", "Low", "Normal", "High"][v];
  if (["window", "ceiling", "expiry", "cadence"].includes(k)) return v ? v + " min" : "Off";
  if (k === "retention") return v + (v === 1 ? " day" : " days");
  return names[v] || String(v).replace(/^./, (c) => c.toUpperCase());
}
function field(k) {
  const v = draft[k],
    opts = s.schema[k],
    id = `data-pref="${k}"`;
  if (typeof v === "boolean")
    return `<label class="check"><input ${id} type="checkbox" ${v ? "checked" : ""}>${labels[k]}</label>`;
  let input;
  if (k === "note") input = `<textarea ${id} maxlength="500">${esc(v)}</textarea>`;
  else if (Array.isArray(opts))
    input = `<select ${id}>${opts.map((a, i) => `<option value="${i}" ${a === v ? "selected" : ""}>${esc(pretty(k, a))}</option>`).join("")}</select>`;
  else
    input = `<input ${id} placeholder="${k === "quiet" ? "22:00-07:00" : "Use worker default"}" value="${esc(v)}">`;
  return `<label>${labels[k]}${input}</label>`;
}
const fields = (...ks) => grid(...ks.map(field));
const dirty = () => Object.keys(draft).some((k) => draft[k] !== s.prefs[k]);
const save = () =>
  controls(button("save", "Save settings", "primary"), button("reset", "Discard edits")) +
  (s.online ? tip("Stop the broker before saving. Open windows close when it stops.") : "");
function time(t, day = {}) {
  return (
    new Date(t * 1000).toLocaleString([], {
      ...day,
      hour: "2-digit",
      minute: "2-digit",
      timeZone: s.prefs.clock === "UTC" ? "UTC" : undefined,
    }) + (s.prefs.clock === "UTC" ? " UTC" : "")
  );
}
function activity() {
  const rows = s.recent
    .map((r) => row(esc(r.target), time(r.created) + " · Tier " + esc(r.tier), badge(r.state)))
    .join("");
  return card(
    "Recent activity",
    "The last 12 requests. Prompts and replies stay hidden.",
    rows || tip("No requests yet."),
  );
}
function overview() {
  const steps = [
    [
      s.agents.length > 0,
      "agents",
      "Choose an agent",
      s.agents.length
        ? s.agents.map((a) => names[a]).join(" and ") + " · " + esc(s.workspace)
        : "Connect Codex or Hermes to one Git repository.",
    ],
    [
      !!s.phone,
      "phone",
      "Connect your phone",
      s.phone ? "Private ntfy topic configured." : "Check your private ntfy topic and enter a test code.",
    ],
    [
      !!s.keys.length,
      "phone",
      "Add a passkey",
      s.keys.length
        ? "Passkey registered on this profile."
        : "Used by the passkey test. Coding sessions need a tap only.",
    ],
    [s.verified, "phone", "Test an approval", "Verify your passkey with a harmless request."],
  ];
  const complete = steps.filter((x) => x[0]).length;
  const next = steps.find((x) => !x[0]);
  const intro = next ? "Set up Voice Broker" : "Your broker";
  const call = next
    ? link(next[1], (complete ? "Continue setup" : "Get started") + " " + icon("arrow"), "primary")
    : button("refresh", "Refresh status", "primary");
  return (
    `<section class="hero"><div><div class="eyebrow">${demo ? "Interactive preview" : "Personal workspace"}</div><h1>${intro}</h1><p>Guide a coding session from your phone. You decide what runs and when access ends.</p>${controls(call)}</div>${art}</section>` +
    `<section class="card"><div class="row"><h2>Setup checklist</h2>${badge(complete + " of 4")}</div><div class="track">${steps.map((x) => `<i class="${x[0] ? "filled" : ""}"></i>`).join("")}</div>${steps.map(([ok, id, name, sub], i) => `<div class="step"><span class="number ${ok ? "done" : ""}">${ok ? icon("check") : i + 1}</span><div><h3>${name}</h3><p>${sub}</p></div>${link(id, ok ? "Review" : i === 0 ? "Choose" : i === 1 ? "Connect" : i === 2 ? "Add key" : "Test")}</div>`).join("")}</section>` +
    `<section class="card strip">${icon("transfer", 23)}<div><strong>Moving to a new computer?</strong><br>Bring your preferences and pair this machine separately.</div>${link("transfer", "Transfer settings")}</section>` +
    card(
      "Live sessions",
      "Refresh to check running turns and remaining windows.",
      s.windows
        .map((w) => row(esc(w.sessions.join(", ") || "All sessions"), "Until " + time(w.until)))
        .join("") +
        s.sessions.map((a) => row(esc(a.name), esc(a.agent), badge(a.status))).join("") +
        (s.busy ? tip("The broker is busy, so windows may be open that this page can't show right now.", true) : "") +
        (!s.busy && !s.windows.length && !s.sessions.length ? tip("No managed sessions or windows reported.") : "") +
        controls(
          button("refresh", "Refresh"),
          s.windows.length || s.busy ? button("close", "Close all windows", "danger") : "",
        ),
    ) +
    activity()
  );
}
function textInput(key, label, placeholder) {
  return `<label>${label}<input data-setup="${key}" value="${esc((pending || setup)[key])}" ${pending ? "disabled" : ""} placeholder="${placeholder}" autocomplete="off" spellcheck="false"></label>`;
}
function agents() {
  return (
    title(
      "Agents",
      "Choose the tools this machine can use. Check each CLI login and billing route separately.",
    ) +
    (s.phone
      ? card(
          "Connected agents",
          esc(s.workspace),
          grid(...s.agents.map(field)) +
            s.missing
              .map((n) =>
                tip(
                  names[n]
                    ? `The ${names[n]} program saved at setup is missing. ${s.prefs[n] ? "The broker will not start until you reinstall it there or switch it off." : "It is switched off, so nothing depends on it."}`
                    : "The Git program saved at setup is missing. The broker will not start without it.",
                  n === "git" || s.prefs[n],
                ),
              )
              .join(""),
        )
      : card(
          "Choose your tools",
          "Discovery checks for command-line programs on this computer.",
          ["codex", "hermes"]
            .map((a) =>
              row(
                names[a],
                s.available[a] ? "Found on PATH" : "Install the native CLI, then reopen settings.",
                `<label class="check"><input type="checkbox" data-agent="${a}" ${(pending || setup).agents.includes(a) ? "checked" : ""} ${!s.available[a] || pending ? "disabled" : ""}>Use ${names[a]}</label>`,
              ),
            )
            .join("") +
            tip(
              "Use a disposable local checkout with a real .git directory. Keep credentials, runtimes and your profile outside it.",
            ) +
            grid(
              textInput(
                "workspace",
                "Repository folder",
                s.platform === "win32" ? "C:\\Projects\\sample" : "/path/to/repository",
              ),
              `<p>${s.available.git ? "Git detected" : "Git is missing from PATH."} Choices are saved when you verify your phone.</p>`,
            ) +
            (pending ? tip("A code was sent for this setup. To change anything, choose Start over on the phone page.") : "") +
            controls(
              button("next", (pending ? "Back to the code " : "Continue to phone ") + icon("arrow"), "primary"),
              button("refresh", "Check again"),
            ),
        )) +
    card(
      "Model preferences",
      "Optional model IDs use the existing provider and login. Check model availability before changing them.",
      fields("codexModel", "hermesModel", "effort", "preferred") + save(),
    ) +
    card(
      "Connect an MCP client",
      "Merge the matching block into your client settings. Keep Hermes untrusted and restart the app. Test desktop.status in a fresh conversation.",
      s.clients
        .map(
          (v, i) =>
            `<details><summary>${i ? "Hermes · YAML" : "Codex · TOML"}</summary><pre>${esc(v)}</pre>${controls(button("copy-" + i, "Copy block"))}</details>`,
        )
        .join(""),
    )
  );
}
function phone() {
  let top = title(
    "Phone & ntfy",
    "Notifications reach your phone through ntfy. Your broker checks every decision.",
  );
  if (s.phone)
    return (
      top +
      card(
        "Paired topic",
        esc(s.phone.ntfy) + " · " + esc(s.phone.topic),
        tip("Approval origin · " + esc(s.phone.approval)) +
          (!s.online ? controls(button("start", "Start broker", "primary")) : ""),
      ) +
      card(
        "Passkeys",
        "Open the enrolment link on your phone within 15 minutes. Keep it private.",
        s.keys
          .map((k) =>
            row("Device · " + esc(k.prefix), "Added " + new Date(k.created * 1000).toLocaleDateString()),
          )
          .join("") +
          controls(
            button("enrol", "Send enrolment link", "primary", !s.online),
            button("refresh", "Refresh devices"),
          ) +
          tip("Use voice-desktop devices and voice-desktop remove ID locally to revoke a device."),
      ) +
      card(
        "Test phone controls",
        "Try declining a tap first. Then confirm a passkey request. Neither test runs an agent.",
        controls(
          button("tap", "Test tap", "", !s.online),
          button("verify", "Test passkey", "primary", !s.online || !s.keys.length),
          button("refresh", "Check results"),
        ),
      ) +
      activity()
    );
  if (pending)
    return (
      top +
      card(
        "Check your phone",
        demo
          ? "Use 123456 for this simulation."
          : "Enter the six-digit code within five minutes. Five attempts are allowed.",
        grid(
          '<label>Verification code<input id="code" inputmode="numeric" maxlength="6" autocomplete="one-time-code"></label>',
        ) +
          tip(
            "Will save " +
              esc(pending.agents.map((a) => names[a] || a).join(" + ")) +
              " for <strong>" +
              esc(pending.workspace) +
              "</strong> and pair " +
              esc(pending.ntfy) +
              "/" +
              esc(pending.topic) +
              " with " +
              esc(pending.approval) +
              ". Programs: " +
              esc(
                Object.entries(pending.programs)
                  .map(([name, path]) => name + " at " + path)
                  .join(", "),
              ) +
              ".",
          ) +
          controls(button("pair", "Verify and save", "primary"), button("cancel", "Start over")),
      )
    );
  const choices = [
    ["guided", "Guided setup", "Walk through the phone app."],
    ["existing", "Existing topic", "Use your private server."],
    ["host", "Self-host", "Get a Compose file."],
  ];
  return (
    top +
    card(
      "Choose a setup path",
      "You can skip this step and use status checks only.",
      controls(
        ...choices.map(
          ([id, n, sub]) =>
            `<button class="choice" data-action="method-${id}" aria-pressed="${method === id}">${n}<small>${sub}</small></button>`,
        ),
      ) +
        (method === "host"
          ? tip(
              "Run the supplied Compose file on a trusted host. It binds to loopback and denies anonymous access. Set up HTTPS, two users and per-topic permissions using docs/setup-ui.md before continuing.",
            ) + controls(button("compose", "Download ntfy.yaml"))
          : method === "guided"
            ? tip(
                'Install <a href="https://docs.ntfy.sh/subscribe/phone/" target="_blank" rel="noreferrer">ntfy on your phone</a>. Add your private server and sign in as the read-only subscriber. If you have no server, choose Self-host. A random topic name alone is public.',
              )
            : ""),
    ) +
    card(
      "1. Subscribe on your phone",
      "Use a trusted HTTPS server and a topic restricted to your phone and publisher.",
      grid(
        textInput("ntfy", "ntfy server", "https://notify.example.org"),
        textInput("topic", "Private topic", "voice-private"),
      ) +
        controls(button("qr", "Show topic QR"), button("generate", "Generate new topic")) +
        (qr
          ? `<div class="tip"><img class="qr" src="${esc(qr.image)}" alt="Topic URL"><strong>${esc(qr.url)}</strong><p>Scan the address or add the topic manually in ntfy. Keep this QR private. It contains no token.</p></div>`
          : ""),
    ) +
    card(
      "2. Check delivery",
      "Use a separate private HTTPS address for the phone approval page. Forward it to 127.0.0.1:8790 on this computer. Never forward the settings port.",
      grid(
        textInput("approval", "Approval origin", "https://phone.example.org"),
        demo
          ? tip("Simulation only. No token needed.")
          : '<label>Write-only publisher token<input type="password" id="secret" autocomplete="off"></label>',
      ) +
        tip(
          "Sending checks anonymous read access first. Only send to a server you trust. Confirm that no other subscriber has access.",
        ) +
        (s.online ? tip("Stop the broker before pairing.", true) : "") +
        controls(
          button("send", demo ? "Simulate code" : "Send test code", "primary", s.online),
          link("agents", "Check agent selection"),
        ),
    )
  );
}
function workflow() {
  return (
    title(
      "Workflow",
      "Set the guidance sent to new MCP clients. Each action still follows the local approval rules.",
    ) +
    card(
      "Starting points",
      "Choose a preset, adjust the fields below and save.",
      controls(
        ...Object.entries(s.presets).map(
          ([id, p]) =>
            `<button class="choice" data-action="preset-${id}" aria-pressed="${Object.keys(p).every((k) => draft[k] === p[k])}">${id}<small>${pretty("window", p.window)} · ${pretty("progress", p.progress)}</small></button>`,
        ),
      ),
    ) +
    card(
      "Voice and follow-up",
      "These preferences guide a connected assistant. The client controls speech and background work.",
      fields("speech", "progress", "readback", "clarify", "continueChat") +
        field("note") +
        tip("Guidance is sent to your MCP client. Keep secrets out of it."),
    ) +
    card(
      "Session windows",
      "Suggested times are capped on this machine. Each new window requires approval.",
      fields("window", "renew"),
    ) +
    card("Display", "", fields("appearance", "clock") + save())
  );
}
function alerts() {
  return (
    title("Notifications", "Control how often your phone reminds you about waiting requests.") +
    card(
      "ntfy",
      s.phone ? "Paired with " + esc(s.phone.ntfy) : "Pair your phone to receive approval requests.",
      controls(link("phone", s.phone ? "Phone settings" : "Connect phone")) +
        fields("nudge", "combine", "cadence", "reminders", "priority", "quiet") +
        tip(
          "Quiet hours pause reminders only. Initial requests and window notices still arrive. Requests expire after " +
            draft.expiry +
            " min." +
            (draft.cadence >= draft.expiry ? " The first reminder would fall outside this timeout." : ""),
        ),
    ) +
    card(
      "Desktop alerts",
      "Show generic browser notifications while this panel is open. No approval links or prompts leave the panel.",
      grid(field("events")) +
        controls(button("permission", "Allow browser notifications", "", !!demo)) +
        save(),
    )
  );
}
function privacy() {
  return (
    title(
      "Privacy & access",
      "These controls stay on this machine. A transferred profile cannot change them.",
    ) +
    card(
      "Approval limits",
      "In this version no real action needs your passkey, a tap is enough. Only the passkey test asks for it. A window covers starts, follow-ups and ends of sessions.",
      fields("namesOnly", "ceiling", "expiry", "limit"),
    ) +
    card(
      "Data retention",
      "Three separate records can hold the text of a task. This switch clears only the first.",
      fields("retention", "history") +
        tip(
          "<strong>Worker transcript:</strong> questions and answers of a session. Clear on end deletes them when the session ends.<br>" +
            "<strong>Settled requests:</strong> your inputs and their results, kept for the number of days above. A shorter period takes effect at the next broker start.<br>" +
            "<strong>Audit file:</strong> what was asked and decided, with the text of each task. It is never cleared by these settings. The oldest part is dropped after about 60 MB.<br>" +
            "The agent keeps its own files as well.",
        ),
    ) +
    card(
      "External memory",
      "Guidance for the MCP client. This setting never connects a service or changes connector permissions.",
      grid(field("memory")) + save(),
    )
  );
}
function transfer() {
  return (
    title("Transfer settings", "Carry your workflow to another machine using a small JSON file.") +
    card(
      "Export this workflow",
      "Only saved preferences are included. Inspect the contents before sharing.",
      `<details><summary>View all ${s.portable.length} preferences</summary>${s.portable.map((k) => row(labels[k], esc(pretty(k, s.prefs[k])))).join("")}</details>` +
        controls(button("export", "Export settings", "primary")),
    ) +
    card(
      "Import on this machine",
      "Choose a v1 file up to 8 KB. You can review each change before applying it.",
      '<input id="file" type="file" accept=".json,application/json" hidden>' +
        controls(
          button("pick", "Choose JSON file"),
          s.backup ? button("previous", "Review previous settings") : "",
        ) +
        (changes
          ? Object.keys(changes).length
            ? `<div class="tip"><h3>Review ${Object.keys(changes).length} change${Object.keys(changes).length === 1 ? "" : "s"}</h3>${Object.keys(
                changes,
              )
                .map((k) => row(labels[k], esc(pretty(k, s.prefs[k])) + " → " + esc(pretty(k, changes[k]))))
                .join("")}</div>` +
              controls(button("apply", "Apply changes", "primary"), button("dismiss", "Cancel")) +
              (s.online ? tip("Stop the broker before applying changes.") : "")
            : tip("Everything already matches.")
          : ""),
    ) +
    card(
      "Stays on this machine",
      "Tokens, passkeys, paths, agents, model IDs, instructions, memory, approval limits, data retention and live sessions are excluded. Pair each new computer separately.",
      "",
    )
  );
}
function diagnostics() {
  return JSON.stringify(
    {
      format: "voice-broker/support/v1",
      platform: s.platform,
      broker: s.online ? "online" : s.stopped ? "stopped" : "offline",
      detected: s.available,
      paired: !!s.phone,
      passkey: !!s.keys.length,
      windows: s.windows.length,
      sessions: s.sessions.length,
    },
    null,
    2,
  );
}
function help() {
  const commands = { win32: ".\\desktop\\Windows.ps1", darwin: "bash desktop/macOS.command" };
  return (
    title("Support", "Check your installation without sharing credentials or conversation history.") +
    card(
      "Run at sign-in",
      "This computer must be awake and connected. You can close the settings panel after starting the broker.",
      commands[s.platform]
        ? tip(
            "From the extracted folder, use the first command to enable automatic startup or the second to remove it.",
          ) + `<pre>${commands[s.platform]} login\n${commands[s.platform]} unlogin</pre>`
        : tip("Start on demand with voice-desktop serve. For a separate Linux host, see docs/setup.md."),
    ) +
    card(
      "Troubleshooting",
      "",
      row(
        "Agent missing",
        "Reopen settings from a terminal where the native CLI and Git are on PATH.",
        link("agents", "Agents"),
      ) +
        row(
          "No phone alert",
          "Verify the subscription, private HTTPS origins and write-only token. Check recent activity before retrying.",
          link("phone", "Phone"),
        ) +
        row(
          "Client disconnected",
          "Check the matching MCP block, restart the client and ask for desktop.status.",
          button("refresh", "Refresh"),
        ),
    ) +
    card(
      "Support report",
      "Review the full report below. Downloading saves a local file. Nothing is submitted.",
      `<pre>${esc(diagnostics())}</pre>` + controls(button("report", "Download report")),
    )
  );
}
function theme() {
  const v = themeOverride || draft.appearance;
  const dark = v === "dark" || (v === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
  $("#theme").innerHTML = icon(dark ? "sun" : "moon");
}
function service() {
  if (lost) {
    // What the page last heard may be long over, so it says nothing about the broker any more.
    $("#service").innerHTML =
      '<div><div class="line"><i class="dot"></i><strong>Connection lost</strong></div><small>This page no longer knows whether the broker runs. Open Voice Broker again with its icon, or from the terminal.</small></div>';
    return;
  }
  $("#service").innerHTML =
    `<div><div class="line"><i class="dot ${s.online ? "on" : ""}"></i><strong>${s.busy ? "Not answering right now" : s.online ? "Running" : s.stopped ? "Stopped" : "Not running"}</strong></div><small>${s.busy ? "It runs, but is busy. This page asks again in a few seconds." : s.online ? (s.since ? "Since " + esc(time(s.since, { day: "numeric", month: "short", year: "numeric" })) + ". " : "") + "Your assistants can ask it." : (s.stopped ? "You stopped it. " : "") + "No assistant can reach this computer through it."}</small></div>` +
    (s.online
      ? button("stop", "Stop broker", "danger")
      : button("start", s.stopped ? "Start again" : "Start broker"));
}
function render() {
  theme();
  service();
  if (demo) $("#mode").textContent = "Offline preview";
  $("nav").innerHTML = Object.entries(nav)
    .map(
      ([k, v]) =>
        `<button data-action="go-${k}" ${page === k ? 'aria-current="page"' : ""}>${icon(k)}${v}</button>`,
    )
    .join("");
  const html = { home: overview, agents, phone, workflow, alerts, privacy, transfer, help }[page]();
  $("#main").innerHTML = html;
  document.title = nav[page] + " · Voice Broker";
}
function download(name, data, type = "application/json") {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([data], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
}
function load(result) {
  s = result;
  draft = { ...s.prefs };
  pending = s.pending;
  setup.topic ||= s.topic;
  if (demo && !s.phone && !setup.workspace)
    Object.assign(setup, {
      workspace: "/projects/sample",
      agents: ["codex"],
      ntfy: "https://notify.example.org",
      approval: "https://phone.example.org",
    });
}
function selected() {
  if (!setup.agents.length || !setup.workspace.trim() || !s.available.git)
    throw Error("Select an agent and Git repository on the Agents page first.");
}
async function go(id) {
  if (page !== id && dirty()) {
    if (
      !(await confirmAction(
        "Discard unsaved changes?",
        "Your saved preferences will stay as they are.",
        "Discard edits",
      ))
    )
      return;
    draft = { ...s.prefs };
    themeOverride = null;
  }
  page = id;
  render();
  window.scrollTo(0, 0);
  $("#main").focus({ preventScroll: true });
  $("nav button[aria-current]").scrollIntoView({ block: "nearest", inline: "nearest" });
}
async function act(id) {
  if (id.startsWith("go-")) return go(id.slice(3));
  if (id.startsWith("method-")) {
    method = id.slice(7);
    return render();
  }
  if (id.startsWith("preset-")) {
    Object.assign(draft, s.presets[id.slice(7)]);
    return render();
  }
  if (id.startsWith("copy-")) {
    await navigator.clipboard.writeText(s.clients[Number(id.slice(5))]);
    return toast("Copied client settings.");
  }
  if (id === "next") {
    if (!pending) selected();
    return go("phone");
  }
  if (id === "generate") {
    setup.topic = (await api("state")).topic;
    qr = null;
    return render();
  }
  if (id === "qr") {
    qr = await api("qr", { ntfy: setup.ntfy, topic: setup.topic });
    return render();
  }
  if (id === "compose")
    return download("ntfy.yaml", demo ? demo.compose : await (await fetch("/ntfy.yaml")).text(), "text/yaml");
  if (id === "send") {
    selected();
    if (
      !(await confirmAction(
        "Send a private test code?",
        setup.ntfy +
          "/" +
          setup.topic +
          " will receive a generic code. Only proceed if you control this server and topic.",
        "Send code",
      ))
    )
      return;
    const secret = $("#secret");
    try {
      pending = await api("send", { ...setup, token: secret?.value || "" });
      render();
    } finally {
      if (secret) secret.value = "";
    }
    return;
  }
  if (id === "cancel") {
    await api("cancel");
    pending = null;
    return render();
  }
  if (id === "pair") {
    load(await api(id, { code: $("#code").value, revision: pending.revision }));
    render();
    return toast("Phone settings saved. Start the broker to add a passkey.");
  }
  if (id === "report") return download("voice-broker-support.json", diagnostics());
  if (id === "export") return download("voice-workflow.json", JSON.stringify(await api("export"), null, 2));
  if (id === "pick") return $("#file").click();
  if (id === "previous") {
    const { text } = await api("previous"),
      result = await api("preview", { text });
    if (result.revision !== s.revision) throw Error("Refresh before reviewing this file.");
    profile = text;
    changes = result.changes;
    return render();
  }
  if (id === "dismiss") {
    changes = null;
    profile = "";
    return render();
  }
  if (id === "reset") {
    draft = { ...s.prefs };
    themeOverride = null;
    return render();
  }
  if (id === "save" || id === "apply") {
    if (s.online) throw Error("Stop the broker before saving settings.");
    if (
      id === "save" &&
      draft.retention < s.prefs.retention &&
      !(await confirmAction(
        "Shorten retention?",
        "Older settled requests will be deleted at the next broker start.",
        "Save shorter retention",
      ))
    )
      return;
    load(await api(id, { revision: s.revision, ...(id === "save" ? { prefs: draft } : { text: profile }) }));
    changes = null;
    profile = "";
    themeOverride = null;
    render();
    return toast(
      demo
        ? "Preview updated for this tab."
        : "Settings saved. Restart your MCP clients to load new guidance.",
    );
  }
  if (id === "permission") {
    if (!("Notification" in window)) throw Error("Browser notifications are unavailable here.");
    return toast("Notification permission · " + (await Notification.requestPermission()));
  }
  const questions = {
    stop: [
      "Stop this broker?",
      "This closes all approval windows. Running turns may continue. Startup stays disabled until you enable it again.",
      "Stop broker",
    ],
    close: ["Close all windows?", "New eligible actions will need another approval.", "Close windows"],
    enrol: [
      "Send a passkey link?",
      "Only proceed if the intended phone is the only subscriber.",
      "Send link",
    ],
    start: s.stopped
      ? [
          "Start the broker again?",
          "This clears the stop switch and resumes any configured sign-in startup.",
          "Start again",
        ]
      : null,
  };
  if (questions[id] && !(await confirmAction(...questions[id]))) return;
  const old = draft,
    preserve = dirty(),
    previousRevision = s.revision;
  load(await api(id === "refresh" ? "state" : id));
  if (previousRevision !== s.revision) {
    profile = "";
    changes = null;
    if (preserve) toast("Settings changed elsewhere. Loaded the latest saved version.");
  } else if (preserve) draft = old;
  render();
  if (["enrol", "tap", "verify"].includes(id))
    toast(demo ? "Simulated phone response received." : "Check your phone, then refresh to see the result.");
}
async function task(fn) {
  if (busy) return;
  busy = true;
  document.body.setAttribute("aria-busy", "true");
  try {
    await fn();
  } catch (e) {
    toast(e.message);
  } finally {
    busy = false;
    document.body.removeAttribute("aria-busy");
  }
}
document.addEventListener("click", (e) => {
  const id = e.target.closest("[data-action]")?.dataset.action;
  if (id) task(() => act(id));
});
document.addEventListener("input", (e) => {
  const el = e.target,
    k = el.dataset.pref;
  if (k) {
    draft[k] =
      el.type === "checkbox"
        ? el.checked
        : el.tagName === "SELECT"
          ? s.schema[k][el.selectedIndex]
          : el.value;
    if (k === "appearance") {
      themeOverride = null;
      theme();
    }
    if (["speech", "progress", "window", "readback", "clarify"].includes(k)) {
      for (const choice of document.querySelectorAll("[data-action^=preset-]")) {
        const preset = s.presets[choice.dataset.action.slice(7)];
        choice.setAttribute("aria-pressed", String(Object.keys(preset).every((k) => draft[k] === preset[k])));
      }
    }
  }
  if (el.dataset.agent)
    setup.agents = [...document.querySelectorAll("[data-agent]:checked")].map((x) => x.dataset.agent);
  if (el.dataset.setup) {
    setup[el.dataset.setup] = el.value;
    if (qr && ["ntfy", "topic"].includes(el.dataset.setup)) {
      qr = null;
      $(".qr")?.parentElement.remove();
    }
  }
});
document.addEventListener("change", (e) => {
  if (e.target.id !== "file") return;
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  task(async () => {
    profile = "";
    changes = null;
    render();
    if (f.size > 8192) throw Error("Choose a JSON file of 8 KB or less.");
    const text = await f.text(),
      result = await api("preview", { text });
    if (result.revision !== s.revision) throw Error("Refresh before reviewing this file.");
    profile = text;
    changes = result.changes;
    render();
  });
});
window.addEventListener("beforeunload", (e) => {
  if (draft && dirty()) {
    e.preventDefault();
    e.returnValue = true;
  }
});
$("#theme").onclick = () => {
  themeOverride = document.documentElement.classList.contains("dark") ? "light" : "dark";
  theme();
};
async function init() {
  try {
    load(await api("state"));
    render();
  } catch (e) {
    $("#main").innerHTML = title("Settings unavailable", esc(e.message));
    return;
  }
  if (demo) return;
  let failures = 0;
  setInterval(async () => {
    if (busy) return;
    try {
      const data = await api("status");
      failures = 0;
      lost = false;
      if (busy) return;
      if (s.prefs.events !== "off" && window.Notification?.permission === "granted") {
        const outcomes =
          s.prefs.events === "all"
            ? ["done", "failed", "denied", "expired", "interrupted", "cancelled"]
            : ["failed", "interrupted"];
        for (const r of data.recent)
          if (
            outcomes.includes(r.state) &&
            !s.recent.some((a) => a.created === r.created && a.state === r.state)
          )
            new Notification("Voice Broker", {
              body: "Request " + r.state + ". Check activity for details.",
            });
      }
      Object.assign(s, data);
      service();
      // A field or button in use is left alone. The panel itself has the focus after every change of page.
      const at = document.activeElement;
      const using = at !== $("#main") && $("#main").contains(at);
      if (page === "home" && !dirty() && !$("#modal").open && !using)
        render();
    } catch {
      if (++failures !== 3) return;       // said once; it goes on asking, so the page recovers by itself
      lost = true;
      service();
      toast("This page lost its connection. Open Voice Broker again with its icon, or from the terminal.");
    }
  }, 8000);
}
init();
