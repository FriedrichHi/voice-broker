"use strict";
const $ = (q, at = document) => at.querySelector(q);
const $$ = (q, at = document) => [...at.querySelectorAll(q)];
const esc = (s) =>
  String(s ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const demo = window.previewData;
const nav = {
  home: "Overview",
  phone: "Phone",
  agents: "Agents",
  limits: "Permissions",
  alerts: "Reminders",
  talk: "How it talks to you",
  where: "What runs and where",
  transfer: "Copy settings",
  help: "Help",
};
const STEPS = { welcome: "Welcome", choose: "Agents and folder", phone: "Your phone", summary: "Summary", code: "Code from your phone", finish: "Done" };
const FIELD_STEP = { agents: "choose", workspace: "choose", ntfy: "phone", topic: "phone", secret: "phone", approval: "phone" };
const GUIDE = "https://github.com/FriedrichHi/voice-broker/blob/main/docs/setup-ui.md";
const LINKS = {
  git: ["Get Git", "https://git-scm.com/downloads"],
  codex: ["Get Codex", "https://developers.openai.com/codex/cli"],
  hermes: ["Get Hermes", "https://hermes-agent.nousresearch.com"],
  phone: ["Get the app", "https://docs.ntfy.sh/subscribe/phone/"],
  server: ["How to run one", GUIDE + "#optional-private-ntfy-server"],
  address: ["What Tailscale is", "https://tailscale.com/kb/1151/what-is-tailscale"],
  guide: ["Open the guide", GUIDE],
};
const away = (name) => `<a href="${LINKS[name][1]}" target="_blank" rel="noreferrer">${LINKS[name][0]}</a>`;
const SLOW_MS = 8000;
let token = "",
  page = "home",
  s,
  draft,
  // The step of the first setup, or null when the settings pages are shown.
  flow = null,
  // The setup the server is waiting to confirm, as the server reported it. While it waits, nothing in it
  // can be changed: what the page shows is what will be saved.
  pending = null,
  stopSeen = "", // the Stop that was there when the code was sent: starting after the setup ends that one and no other
  secret = "", // the access token, only while the setup runs and only in this page's memory
  checks = [],
  qr = null,
  where = null,
  log = null,
  profile = "",
  changes = null,
  busy = false,
  lost = false,
  halted = false,
  again = null,
  toastTimer;
const setup = { workspace: "", ntfy: "", approval: "", topic: "", agents: [] };
if (!demo) {
  token = location.hash.slice(1) || sessionStorage.getItem("voiceSession") || "";
  history.replaceState(null, "", "/");
  sessionStorage.setItem("voiceSession", token);
}

// -- talking to the server, and saying what went wrong ----------------------------------------
class Trouble extends Error {
  constructor(problem) {
    super(problem.what);
    this.problem = problem;
  }
}
// `kept` is said every time, by whoever knows it.
const trouble = (what, todo, kept, more = {}) => new Trouble({ what, do: todo, kept, ...more });
async function api(op, data = {}) {
  if (demo) return window.previewCall(op, data);
  let response, result;
  try {
    response = await fetch("/api", {
      method: "POST",
      headers: { "X-Voice-Session": token, "Content-Type": "application/json" },
      body: JSON.stringify({ op, ...data }),
    });
    result = await response.json();
  } catch {
    throw trouble("This page lost its connection to Voice Broker's settings.", "Open Voice Broker again from the Start menu, the app menu, or with its icon.", "What you saved is still there. Voice Broker itself may still be running.");
  }
  if (!response.ok)
    throw new Trouble(
      result.problem || { what: "This page is no longer valid.", do: "Open Voice Broker again from the Start menu, the app menu, or with its icon.", kept: "What you saved is still there." },
    );
  return result;
}
const HELP_BUTTONS = {
  again: () => button("try-again", "Try again"),
  refresh: () => button("refresh", "Refresh"),
  "open-phone": () => link("phone", "Go to Phone"),
  reload: () => button("reload", "Load the current settings"),
  log: () => button("show-log", "Show the log"),
  cancel: () => button("cancel", "Start over"),
  start: () => button("start", "Start again"),
};
function problemHtml(p) {
  const link = LINKS[(p.action || "").replace("get-", "")];
  return (
    `<div class="problem" role="group" aria-label="What went wrong"><strong tabindex="-1">${esc(p.what)}</strong>${p.kept ? `<p class="kept">${esc(p.kept)}</p>` : ""}${p.do ? `<p>${esc(p.do)}</p>` : ""}` +
    (link ? `<p><a href="${link[1]}" target="_blank" rel="noreferrer">${link[0]}</a></p>` : "") +
    (HELP_BUTTONS[p.action] ? controls(HELP_BUTTONS[p.action]()) : "") +
    (p.detail
      ? `<details><summary>Details for a report</summary><code>${esc(p.detail)}</code> ${button("copy-detail", "Copy", "quiet")}</details>`
      : "") +
    "</div>"
  );
}
function clearProblem() {
  for (const el of $$(".problem")) el.remove();
  for (const el of $$("[data-described]")) {
    el.removeAttribute("aria-invalid");
    el.setAttribute("aria-describedby", el.dataset.described);
    el.removeAttribute("data-described");
  }
}
function showProblem(p) {
  if (flow && FIELD_STEP[p.field] && FIELD_STEP[p.field] !== flow) {
    flow = FIELD_STEP[p.field]; // back to the step where it can be put right
    render();
  }
  clearProblem();
  const box = document.createElement("div");
  box.innerHTML = problemHtml(p);
  const node = box.firstElementChild,
    at = p.field && $(`[data-field="${p.field}"]`);
  let input = null;
  if (at) {
    node.id = "problem";
    at.append(node);
    input = p.field === "file" ? $("[data-action=pick]", at) : $("input:not([type=checkbox]),select,textarea", at) || $("input", at);
    if (input) {
      input.dataset.described = input.getAttribute("aria-describedby") || "";
      if (p.field !== "file") input.setAttribute("aria-invalid", "true");
      input.setAttribute("aria-describedby", (input.dataset.described + " problem").trim());
      input.focus();
    }
  } else {
    ($("#trouble") || $("#main")).prepend(node);
  }
  if (!input || document.activeElement !== input) $("strong", node).focus({ preventScroll: true });
  node.scrollIntoView({ block: "nearest" });
}
function toast(msg) {
  clearTimeout(toastTimer);
  $("#toast").hidden = false;
  $("#toast").textContent = msg;
  toastTimer = setTimeout(() => ($("#toast").hidden = true), 6500);
}
function confirmAction(title, text, label, risky = false) {
  const dialog = $("#modal");
  dialog.returnValue = "no";
  $("#question").innerHTML = `<h2 id="ask">${esc(title)}</h2><p id="ask-more">${esc(text)}</p>`;
  $("#confirm").textContent = label;
  $("#confirm").className = risky ? "danger" : "primary";
  dialog.showModal();
  return new Promise((resolve) => (dialog.onclose = () => resolve(dialog.returnValue === "yes")));
}

// -- small pieces --------------------------------------------------------------------------------
const button = (id, text, kind = "", disabled = false) =>
  `<button type="button" data-action="${id}" class="${kind}" ${disabled ? "disabled" : ""}>${text}</button>`;
const link = (id, text, kind = "") => button("go-" + id, text, kind);
const title = (name, sub = "") => `<h1 tabindex="-1">${name}</h1>${sub ? `<p class="lead">${sub}</p>` : ""}<div id="trouble"></div>`;
const section = (name, sub, content) =>
  `<section><h2>${name}</h2>${sub ? `<p>${sub}</p>` : ""}${content}</section>`;
const row = (name, sub, control = "") =>
  `<div class="row"><div><h3>${name}</h3>${sub ? `<p>${sub}</p>` : ""}</div>${control ? `<div class="control">${control}</div>` : ""}</div>`;
const controls = (...buttons) => `<div class="actions">${buttons.join("")}</div>`;
const mark = (text, kind = "") => `<span class="mark ${kind}">${esc(text)}</span>`;
// Explanations open below the line they belong to, by mouse, touch or keyboard.
const info = (about, text) => {
  const id = "more-" + about.toLowerCase().replace(/[^a-z0-9]+/g, "-"); // the same each time, so that nothing looks new that isn't
  return [
    `<button type="button" class="info" aria-expanded="false" aria-controls="${id}" aria-label="More about: ${esc(about)}">i</button>`,
    `<div class="more" id="${id}" hidden>${text}</div>`,
  ];
};
function time(t, day = {}) {
  return new Date(t * 1000).toLocaleString([], {
    ...day,
    hour: "2-digit",
    minute: "2-digit",
    timeZone: s.prefs.clock === "UTC" ? "UTC" : undefined,
    timeZoneName: s.prefs.clock === "UTC" ? "short" : undefined,
  });
}
const DAY = { day: "numeric", month: "short", year: "numeric" };
const fileSize = (n) => (n === null ? "" : n < 1024 * 1024 ? Math.max(1, Math.round(n / 1024)) + " KB" : (n / 1024 / 1024).toFixed(1) + " MB");
const dirty = () => s && Object.keys(draft).some((k) => draft[k] !== s.prefs[k]);

// On the overview the picture shows how things are. Off is also what this page shows when it can't tell.
const way = () => picture(!s.online || s.busy || lost ? "off" : s.recent.some((r) => r.state === "pending") ? "waits" : "on");

// -- settings ------------------------------------------------------------------------------------
const same = (k, v) => v === firstChoice(k);
const firstChoice = (k) => (Array.isArray(s.schema[k]) ? s.schema[k][0] : s.schema[k]);
function pretty(k, v) {
  const w = WORDS[k];
  if (v === "") return k === "quiet" ? "None" : w.hint || "Empty";
  if (typeof v === "boolean") return v ? "On" : "Off";
  return w.values?.[v] ?? (w.show ? w.show(v) : String(v));
}
const hasList = (k) => k !== "quiet" && Array.isArray(s.schema[k]) && typeof s.schema[k][0] !== "boolean";
function defaultLine(k) {
  const v = draft[k];
  if (same(k, v)) return hasList(k) ? "" : `<small>This is the default.</small>`; // a list marks its default itself
  return `<small><b>Changed.</b> Default: ${esc(pretty(k, firstChoice(k)))}</small> ${button("default-" + k, "Use the default", "quiet")}`;
}
const riskOf = (k) => (WORDS[k].risk?.when.includes(draft[k]) ? `<p class="risk"><b>Good to know:</b> ${esc(WORDS[k].risk.text)}</p>` : "");
function setting(k) {
  const w = WORDS[k],
    v = draft[k],
    options = s.schema[k],
    [open, more] = w.more ? info(w.name, `<p>${esc(w.more)}</p>`) : ["", ""],
    common = `id="set-${k}" data-pref="${k}" aria-describedby="line-${k}"`;
  let input;
  if (k === "quiet") {
    const [from, to] = v ? v.split("-") : ["", ""];
    input = `<div class="times"><label for="quiet-from">From</label><input type="time" id="quiet-from" data-quiet value="${esc(from)}" aria-describedby="line-quiet"><label for="quiet-to">to</label><input type="time" id="quiet-to" data-quiet value="${esc(to)}" aria-describedby="line-quiet"></div>`;
  } else if (Array.isArray(options) && typeof options[0] === "boolean")
    input = `<input type="checkbox" role="switch" ${common} ${v ? "checked" : ""}>`;
  else if (Array.isArray(options)) {
    const sorted = options.every((o) => typeof o === "number") ? [...options].sort((a, b) => a - b) : w.order ? w.order.filter((o) => options.includes(o)) : options;
    input = `<select ${common}>${sorted
      .map((o) => `<option value="${esc(o)}" ${o === v ? "selected" : ""}>${esc(pretty(k, o))}${same(k, o) ? " (default)" : ""}</option>`)
      .join("")}</select>`;
  } else if (k === "note") input = `<textarea ${common} maxlength="500" rows="4">${esc(v)}</textarea>`;
  else input = `<input type="text" ${common} value="${esc(v)}" placeholder="${esc(w.hint || "")}" autocomplete="off" spellcheck="false">`;
  const name = k === "quiet" ? `<h3>${esc(w.name)}</h3>` : `<label for="set-${k}">${esc(w.name)}</label>`;
  return `<div class="row setting ${k === "note" ? "wide" : ""}" data-field="${k}"><div><div class="name">${name}${open}</div><p id="line-${k}">${esc(w.line)}</p>${more}<div data-risk="${k}">${riskOf(k)}</div><div class="default" data-default="${k}">${defaultLine(k)}</div></div><div class="control">${input}</div></div>`;
}
const settings = (...keys) => keys.map(setting).join("");
let shown = "",
  barShown = "";
function saveBar() {
  const bar = $("#save");
  const n = s && !flow ? Object.keys(draft).filter((k) => draft[k] !== s.prefs[k]).length : 0;
  bar.hidden = !n;
  if (!n) return;
  const html = `<div><strong>${n === 1 ? "1 change is" : n + " changes are"} not saved yet.</strong> <small>${s.online ? "Saving restarts Voice Broker. Open windows close and waiting requests are cancelled." : ""}</small></div>${controls(button("reset", "Discard"), button("save", s.online ? "Save and restart" : "Save", "primary"))}`;
  if (html !== barShown || !bar.firstChild) bar.innerHTML = barShown = html; // left alone while it says the same: somebody may be in it
}

// -- the first setup -------------------------------------------------------------------------------
function stepper() {
  const names = Object.keys(STEPS),
    at = names.indexOf(flow);
  return `<ol class="steps" aria-label="Setup">${names
    .map((k, i) => `<li ${i === at ? 'aria-current="step"' : ""} class="${i < at ? "past" : ""}"><span>${STEPS[k]}</span>${i < at ? '<span class="sr"> done</span>' : ""}</li>`)
    .join("")}</ol>`;
}
function textField(key, label, line, more, extra = "") {
  const [open, box] = info(label, more);
  const value = key === "secret" ? secret : setup[key];
  return `<div class="field" data-field="${key}"><div class="name"><label for="in-${key}">${label}</label>${open}</div><p id="line-${key}">${line}</p>${box}<input id="in-${key}" type="${key === "secret" ? "password" : "text"}" data-setup="${key}" value="${esc(value)}" aria-describedby="line-${key}" autocomplete="off" autocapitalize="off" spellcheck="false" ${extra}></div>`;
}
// What needs what, in words, from the saved settings.
const DOES = { levelStart: "starting a session", levelMessage: "messaging a session", levelInterrupt: "interrupting a session", levelEnd: "ending a session", levelList: "listing the sessions", levelRead: "reading what sessions wrote", levelWindow: "opening a permission window" };
const COVERED = ["levelStart", "levelMessage", "levelEnd"];
const noWindows = () => (COVERED.some((k) => draft[k] === "tap") ? "" : "There are no windows with these choices, because none of starting, messaging and ending takes a tap.");
const needing = (choice) => Object.keys(DOES).filter((k) => s.prefs[k] === choice && (k !== "levelWindow" || canWindow(s.prefs))).map((k) => DOES[k]).join(", ");
const sentence = (text) => text[0].toUpperCase() + text.slice(1);
const canWindow = (prefs) => prefs.ceiling > 0 && COVERED.some((k) => prefs[k] === "tap");
const needsFacts = () =>
  `<dt>Runs without asking you</dt><dd>Asking whether Voice Broker is there, reading requests with their text, also refused ones, closing windows${needing("nothing") ? ", " + needing("nothing") : ""}.</dd>` +
  (needing("tap") ? `<dt>Takes your tap</dt><dd>${sentence(needing("tap"))}.${canWindow(s.prefs) ? ` A permission window is a time you allow, in which these need no tap each time: ${COVERED.filter((k) => s.prefs[k] === "tap").map((k) => DOES[k]).join(", ")}.` : ""}</dd>` : "") +
  (needing("passkey") ? `<dt>Takes your passkey</dt><dd>${sentence(needing("passkey"))}.</dd>` : "");
const example = () => (s.platform === "win32" ? "C:\\Projects\\sample" : "/home/you/projects/sample");
const flowScreens = {
  welcome: () => {
    const [open, more] = info("what needs your yes", `<dl class="facts">${needsFacts()}</dl><p>You can change this under Permissions. What a session does once it works, it does without asking again.</p>`);
    return `<h1 tabindex="-1">Ask in a chat.<br>Approve on your phone.<br>It gets done here.</h1>
<p class="lead">Voice Broker is the part in the middle. It asks you before something happens on this computer, as you choose. ${open}</p>${more}
<div id="trouble"></div>${picture("on")}
<section><h2>What you need</h2><p>Four things. The first is looked up for you, the other three you get yourself. If words like server and Git are new to you, do this together with somebody who knows them.</p>
${row("A coding agent and Git", `Codex or Hermes on this computer. The ChatGPT app or website alone isn't enough. Git keeps track of changes in your project folder.`, s.available.git && (s.available.codex || s.available.hermes) ? mark("Found", "good") : mark("Not found yet", "bad"))}
${row("Your phone with the ntfy app", "ntfy is a free app that shows notifications from a server you choose.", away("phone"))}
${row("An ntfy server with a login", "It passes the messages to your phone and has to keep strangers out. Without one nothing can reach your phone.", away("server"))}
${row("A private web address for this computer", "So that your phone, and nobody else, can open the page where you approve. One way is Tailscale, on this computer and on your phone.", away("address"))}
${s.older ? row("An earlier installation is still here", "It came from the source code and isn't needed any more. What runs and where says how to remove it.") : ""}
<p>The server takes the longest if you start from nothing. Phone, folder and agents are only saved once you enter a code from your phone, so you can stop at any point and start again later.</p></section>
${controls(button("step-choose", "Set it up", "primary"), button("skip", "Look around first"))}`;
  },
  choose: () => {
    const [open, more] = info("the project folder", "<p>Sessions are started for this folder and may change what is in it. Codex may write only there and in the folders for temporary files, Hermes gets a few file tools for it. Both also keep files of their own elsewhere. Use a copy you could do without, not your only one. Keep passwords and keys out of it. Git makes it possible to see and undo changes.</p>");
    return `<h1 tabindex="-1">Which agent, and in which folder?</h1><p class="lead">Voice Broker starts these programs for you. They use the login you already have.</p><div id="trouble"></div>
<fieldset data-field="agents"><legend>Agents</legend>${["codex", "hermes"]
      .map((a) =>
        row(
          agentName[a],
          s.available[a] ? "Found on this computer." : `Not found. <a href="${LINKS[a][1]}" target="_blank" rel="noreferrer">${LINKS[a][0]}</a>, then choose Look again.`,
          `<label class="tick"><input type="checkbox" data-agent="${a}" ${setup.agents.includes(a) ? "checked" : ""} ${s.available[a] ? "" : "disabled"}> Use ${agentName[a]}</label>`,
        ),
      )
      .join("")}
${row("Git", s.available.git ? "Found on this computer." : `Needed for the project folder. <a href="${LINKS.git[1]}" target="_blank" rel="noreferrer">${LINKS.git[0]}</a>, then choose Look again.`, s.available.git ? mark("Ready", "good") : mark("Missing", "bad"))}</fieldset>
<div class="field" data-field="workspace"><div class="name"><label for="in-workspace">Project folder</label>${open}</div><p id="line-workspace">The full path of one folder that uses Git. Sessions are started for this folder.${s.platform === "win32" ? " In Explorer, open the folder, click into the address bar and copy what it shows." : ""}</p>${more}<input id="in-workspace" type="text" data-setup="workspace" value="${esc(setup.workspace)}" placeholder="${esc(example())}" aria-describedby="line-workspace" autocomplete="off" spellcheck="false"></div>
${controls(button("step-welcome", "Back"), button("refresh", "Look again"), button("choose-done", "Next", "primary"))}`;
  },
  phone: () =>
    `<h1 tabindex="-1">Connect your phone</h1><p class="lead">Two addresses and a token. Each one has an explanation behind the i.</p><div id="trouble"></div>
<section><h2>Notifications</h2><p>Install the <a href="https://docs.ntfy.sh/subscribe/phone/" target="_blank" rel="noreferrer">ntfy app</a> on your phone, add your server and sign in there.</p>
${textField("ntfy", "Address of your ntfy server", "For example https://notify.example.org", `<p>ntfy passes short messages from this computer to your phone. The server has to ask for a login, because whoever can read your messages can also approve requests. You can run your own: ${button("compose", "Download a starter file", "quiet")} and follow the guide: ${away("server")}.</p>`, 'inputmode="url"')}
${textField("topic", "Topic", "The name of the channel your phone listens to. This one was made up for you.", "<p>A topic is like a channel. The name has to be the same here and in the app. Allow only your phone to read it. A name that is hard to guess is not enough by itself.</p>")}
${controls(button("qr", "Show as QR code"), button("generate", "Make up a new name"))}
${qr ? `<figure class="qr"><img src="${esc(qr.image)}" alt="QR code with the address of the topic"><figcaption>${esc(qr.url)}<br>Contains only this address, no token. If your camera opens a browser, type the name into the app instead.</figcaption></figure>` : ""}
${textField("secret", "Access token", "A key that lets this computer send to the topic. You make it on your ntfy server. It usually starts with tk_.", `<p>Make a separate user on your ntfy server who may only write to this topic, and a token for that user. The guide has the commands: ${away("server")}. The token is saved on this computer, in a file only you can read. It is only used to sign in to that server, never shown again, and never part of the file under Copy settings.</p>`)}</section>
<section><h2>Your approval page</h2>
${textField("approval", "Private address of this computer", "The address your phone opens to approve. For example https://phone.example.org", `<p>Your phone needs a protected way to this computer, and nobody else should have it. One way is Tailscale, a private network between your own devices. Install it here and on your phone, then run this command on this computer: <code>tailscale serve --bg ${port()}</code> It shows you the address to enter here. Any other private address works too, if it leads to port ${port()} on this computer. Never forward the address of this settings page.</p>`, 'inputmode="url"')}</section>
${controls(button("step-choose", "Back"), button("phone-done", "Next", "primary"))}`,
  summary: () => {
    const list = setup.agents.map((a) => agentName[a]).join(" and ");
    return `<h1 tabindex="-1">Before anything is saved</h1><p class="lead">Read this once. The next step checks the programs, the folder and the server, and sends a code to your phone.</p><div id="trouble"></div>
<dl class="facts"><dt>Agents</dt><dd>${esc(list)}</dd><dt>Sessions work in</dt><dd class="path">${esc(setup.workspace)}</dd><dt>Messages go to</dt><dd class="path">${esc(setup.ntfy)}, topic ${esc(setup.topic)}</dd><dt>You approve at</dt><dd class="path">${esc(setup.approval)}</dd>
<dt>Saved on this computer</dt><dd>These choices and the access token, in a folder only you can read.</dd>
<dt>Leaves this computer</dt><dd>Each request that needs your yes goes to your ntfy server and to your phone, with the text of the task. A long text is shortened there and complete on the approval page. Your tasks, the files that Codex or Hermes read and their answers go to the company that runs the model. Choose a folder without anything that must not go there.</dd>
<dt>Who can approve</dt><dd>Everybody who can read the topic on your ntfy server. Allow only your phone to read it.</dd>
<dt>Works while</dt><dd>This computer is switched on, awake and online.</dd>
<dt>Starts by itself</dt><dd>${STARTS.includes(where?.autostart) ? "Yes, that is switched on already." : where?.autostart === "off" ? "Not unless you switch it on." : "This page can't tell. Look under What runs and where."}</dd>
${needsFacts()}</dl>
${progress()}
${busy ? (checks.at(-1)?.state === "running" ? "<p>The code is on its way.</p>" : controls(button("halt", "Stop checking"))) : controls(button("step-phone", "Back"), button("send", "Check and send a code", "primary"))}`;
  },
  code: () =>
    pending
      ? `<h1 tabindex="-1">Enter the code from your phone</h1><p class="lead">It came as a message from Voice Broker setup. It works for five minutes.</p><div id="trouble"></div>
<div class="field code" data-field="code"><div class="name"><label for="code">Six digits</label></div><p id="line-code">${demo ? "In this preview the code is 123456." : "No message? Check that the app is signed in and listens to exactly this topic."}</p><input id="code" inputmode="numeric" maxlength="6" autocomplete="one-time-code" aria-describedby="line-code"></div>
<section><h2>This will be saved</h2><dl class="facts"><dt>Agents</dt><dd>${esc(pending.agents.map((a) => agentName[a] || a).join(" and "))}</dd><dt>Folder</dt><dd class="path">${esc(pending.workspace)}</dd><dt>Messages go to</dt><dd class="path">${esc(pending.ntfy)}, topic ${esc(pending.topic)}</dd><dt>You approve at</dt><dd class="path">${esc(pending.approval)}</dd><dt>Programs</dt><dd class="path">${Object.entries(pending.programs)
          .map(([name, path]) => esc((agentName[name] || name) + ": " + path))
          .join("<br>")}</dd></dl></section>
${progress()}${controls(button("cancel", "Start over"), button("pair", "Save and start", "primary"))}`
      : flowScreens.summary(),
  finish: () =>
    `<h1 tabindex="-1">${s.online ? "Set up, and running" : "Your setup is saved"}</h1><p class="lead">${s.online ? "The code reached your phone, and Voice Broker is running. Send a test below to see whether your phone also reaches this computer. It works while this computer is switched on, awake and online." : "The code reached your phone. Voice Broker isn't running yet."}</p><div id="trouble"></div>${way()}
${s.online ? "" : controls(button("start", "Start Voice Broker", "primary"))}
<section><h2>One more step: tell your assistant</h2><p>Your assistant is the chat you ask in. It has to know that Voice Broker is there. Copy the text for the program you use into its settings file, then restart that program.</p>${clients()}</section>
<section><h2>Try it</h2>${row("Send a test request to your phone", "It does nothing, whether you approve it or not.", button("tap", "Send a test", "", !s.online))}${autostartRow()}</section>
${controls(button("flow-done", "Go to the overview", "primary"))}`,
};
const port = () => esc(s.port || "8790");
function progress() {
  if (!checks.length) return "";
  const words = { done: "Done", running: "Working on it", waiting: "Waiting", failed: "Stopped here" };
  return `<ol class="checks">${checks.map((c) => `<li class="${c.state}"><strong>${esc(c.name)}</strong> <span>${words[c.state]}</span>${c.slow ? `<small>${esc(c.slow)}</small>` : ""}</li>`).join("")}</ol>`;
}
// Runs named steps one after the other. A step is only called done when it is. The last part of a step is what
// was entered for it: when somebody tries again, a step that went well with the same entries isn't repeated.
let passed = {};
async function runSteps(steps) {
  halted = false;
  checks = steps.map(([name]) => ({ name, state: "waiting" }));
  for (const [i, [name, slow, fn, given]] of steps.entries()) {
    if (halted) {
      checks = [];
      render();
      throw trouble("You stopped the check.", "Choose Check and send a code when you want to go on.", "Nothing was saved.");
    }
    const entries = given && JSON.stringify(given);
    if (entries && passed[name] === entries) {
      checks[i].state = "done";
      continue;
    }
    checks[i].state = "running";
    $("#progress").textContent = `Step ${i + 1} of ${checks.length}: ${checks[i].name}`;
    render(false);
    const timer = setTimeout(() => {
      checks[i].slow = slow;
      render(false);
    }, SLOW_MS);
    try {
      await fn();
      passed[name] = entries;
      checks[i].state = "done";
      if (i === checks.length - 1) $("#progress").textContent = "All steps are done.";
      checks[i].slow = "";
    } catch (e) {
      checks[i].state = "failed";
      checks[i].slow = "";
      render(false);
      throw e;
    } finally {
      clearTimeout(timer);
    }
  }
  render(false);
}

// -- pages ---------------------------------------------------------------------------------------
const stateLine = () =>
  lost
    ? ["Connection lost", "This page no longer knows whether Voice Broker runs. Open Voice Broker again from the Start menu, the app menu, or with its icon."]
    : s.busy
      ? ["Not answering right now", "It runs, but is busy. This page asks again in a few seconds."]
      : s.stopping
        ? ["Stopping", "It is finishing something. No new request gets through."]
        : s.online
        ? ["Running", (s.since ? "Since " + time(s.since, DAY) + ". " : "") + "Your assistants can ask it."]
        : [s.stopped ? "Stopped" : "Not running", (s.stopped ? "You stopped it. " : "") + "No request gets through."];
const activity = () =>
  section(
    "Recent requests",
    "The last 12. The text of a task isn't shown here.",
    s.recent.length
      ? s.recent.map((r) => row(esc(requestName(r.target)), time(r.created, DAY), mark(OUTCOMES[r.state] || r.state, ["failed", "interrupted", "refused"].includes(r.state) ? "bad" : r.state === "done" ? "good" : ""))).join("")
      : '<p class="empty">Nothing was asked yet.</p>',
  );
const clients = () =>
  s.clients
    .map((v, i) => {
      const name = i ? "Hermes" : "Codex";
      return `<details class="client" ${s.agents.length === 1 && s.agents[0] === name.toLowerCase() ? "open" : ""}><summary>${name}</summary><p>${i ? "Add this to Hermes's settings file. If there is a line mcp_servers: already, leave ours out and put the rest below that one. Keep the line “trust: untrusted” as it is." : `Add this to the end of this file: <span class="path">${s.platform === "win32" ? "%USERPROFILE%\\.codex\\config.toml" : "~/.codex/config.toml"}</span>`}</p><pre tabindex="0">${esc(v)}</pre>${controls(button("copy-" + i, "Copy the text"))}</details>`;
    })
    .join("") + "<p>Then ask your assistant: “Use voice-broker and check desktop.status.” It should answer “Desktop broker ready”.</p>";
const STARTS = ["on", "task", "both", "perhaps"];
const autostartRow = () => {
  const now = where?.autostart,
    script = "The script from the source code set this up, so it is changed there: .\\desktop\\Windows.ps1 unlogin",
    foreign = { task: "On. " + script, unknown: "Windows doesn't say right now whether it starts by itself.", other: "Something else uses this start entry, perhaps Voice Broker with other settings. Look in your system's settings for startup apps." }[now],
    line = {
      on: "On. It starts when you sign in.",
      both: "On twice: here, and through the script. Switching it off here leaves the other. " + script,
      perhaps: "On. Windows doesn't say right now whether the script from the source code starts it too.",
    }[now],
    [open, more] = info("starting with this computer", "<p>With this on, Voice Broker starts when you sign in and waits for requests. What needs your approval stays the same. If you stop it on this page, it stays off until you start it again.</p>");
  return `<div class="row setting" data-field="autostart"><div><div class="name"><label for="autostart">Start with this computer</label>${open}</div><p id="line-autostart">${foreign || line || (where ? "Off until you switch it on." : "This page can't tell right now.")}</p>${more}</div><div class="control"><input type="checkbox" role="switch" id="autostart" data-autostart aria-describedby="line-autostart" ${STARTS.includes(now) ? "checked" : ""} ${where && !foreign ? "" : "disabled"}></div></div>`;
};
const pages = {
  home() {
    const [head, sub] = stateLine();
    const connected = s.recent.some((r) => !["desktop.check", "desktop.verify"].includes(r.target));
    const todo = s.phone
      ? [connected || ["Tell your assistant about Voice Broker", "Your assistant is the chat you ask in, today Codex or Hermes. Copy a few lines into its settings file.", link("agents", "Show me")]].filter(Array.isArray)
      : [["Connect your phone", "Your assistant is the chat you ask in, today Codex or Hermes. Until your phone is connected, it can only ask whether Voice Broker is there.", button("step-welcome", "Set it up", "primary")]];
    if (s.older) todo.push(["Remove the earlier installation", "The one from the source code is still on this computer. It isn't needed any more.", link("where", "Show me how")]);
    return (
      title({ Running: "Voice Broker is running", Stopped: "Voice Broker is stopped", "Not running": "Voice Broker isn't running", Stopping: "Voice Broker is stopping" }[head] || esc(head), esc(sub)) +
      way() +
      controls(
        s.online ? button("stop", "Stop Voice Broker", "danger") : button("start", s.stopped ? "Start again" : "Start Voice Broker", "primary", s.stopping),
        button("refresh", "Refresh"),
      ) +
      (todo.length ? section("Still to do", "", todo.map((t) => row(...t)).join("")) : "") +
      section(
        "Open now",
        "Permission windows, in which your assistant need not ask each time, and sessions.",
        s.windows.map((w) => row(w.sessions.length ? "Window for " + esc(w.sessions.join(", ")) : "Window for all sessions", "Open until " + time(w.until))).join("") +
          s.sessions.map((a) => row(esc(a.name), esc(agentName[a.agent] || a.agent), mark(SESSION[a.status] || a.status))).join("") +
          (s.busy ? '<p class="risk">Voice Broker is busy, so windows may be open that this page can\'t show right now.</p>' : "") +
          (!s.busy && !s.windows.length && !s.sessions.length ? '<p class="empty">No window and no session is open.</p>' : "") +
          (s.windows.length || s.busy ? controls(button("close", "Close all windows", "danger")) : ""),
      ) +
      activity()
    );
  },
  phone() {
    if (!s.phone)
      return (
        title("Phone", "Your phone isn't connected yet. Without it nothing on this computer can be started or changed through Voice Broker.") +
        controls(button("step-welcome", "Set it up", "primary"))
      );
    const [open, more] = info("passkeys", "<p>A passkey is your phone's own way to prove that it is you, with a fingerprint, your face or a code. An action asks for it if you choose so under Permissions. The passkey test always asks for it, and adding another passkey needs one you already have.</p>");
    return (
      title("Phone", "How requests reach you, and a way to try it.") +
      section(
        "Connection",
        "Saved once, when you entered the code. For another phone connection or folder, set up a new profile. The guide says how.",
        `<dl class="facts"><dt>Messages go to</dt><dd class="path">${esc(s.phone.ntfy)}, topic ${esc(s.phone.topic)}</dd><dt>You approve at</dt><dd class="path">${esc(s.phone.approval)}</dd></dl>`,
      ) +
      section(
        "Try it",
        s.online ? "These requests do nothing, whether you approve them or not." : "Start Voice Broker first, then you can try it.",
        row("Test request", "Approve it or say no. The result appears under Recent requests.", button("tap", "Send a test", "", !s.online)) +
          row("Passkey test", s.keys.length ? "Asks for your fingerprint, face or code." : "Add a passkey first.", button("verify", "Test the passkey", "", !s.online || !s.keys.length)),
      ) +
      `<section data-field="passkeys"><div class="name"><h2>Passkeys</h2>${open}</div>${more}` +
      (s.keys.length
        ? s.keys.map((k) => row("Passkey " + esc(k.prefix), "Added " + new Date(k.created * 1000).toLocaleDateString())).join("")
        : '<p class="empty">No passkey yet.</p>') +
      controls(button("enrol", "Send a link to add one", "", !s.online), button("refresh", "Refresh")) +
      `<p>The link works once, for 15 minutes. To remove a passkey, type this in a terminal, then the same with remove and the ID it shows instead of devices:</p><pre tabindex="0">${esc(s.command)} devices</pre></section>` +
      activity()
    );
  },
  agents() {
    return (
      title("Agents", "The programs that do the work in a session. They use the login you already have.") +
      (s.phone
        ? `<section data-field="agents"><h2>In use</h2><p>Sessions are started for <span class="path">${esc(s.workspace)}</span></p>${settings(...s.agents)}${s.missing
            .map((n) => `<p class="risk">${n === "git" || s.prefs[n] ? `<b>${esc(agentName[n])} is missing.</b> Voice Broker can't start until it is installed where it was${n === "git" ? "" : ", or switched off here"}.` : `${esc(agentName[n])} is missing, but it is switched off, so nothing depends on it.`}</p>`)
            .join("")}</section>`
        : section("None yet", "You choose them when you connect your phone.", controls(button("step-welcome", "Set it up", "primary")))) +
      section("Tell your assistant about Voice Broker", "Copy the text for the program you use into its settings file, then restart that program.", clients()) +
      section("Models", "Only if you want something other than the usual choice.", settings("codexModel", "effort", "hermesModel", "preferred"))
    );
  },
  limits() {
    return (
      title("Permissions", "What your assistant may do without asking each time, and how often it may ask. These settings are never copied to or from another computer.") +
      section("What each action needs", s.keys.length ? "" : `To choose your passkey, add one under ${link("phone", "Phone", "quiet")} first.`, settings("levelStart", "levelMessage", "levelInterrupt", "levelEnd", "levelRead", "levelList", "levelWindow")) +
      section("Always at once", "", "<p>Asking whether Voice Broker is there, reading requests with their text, also refused ones, and closing windows. These only look, or take permission away.</p>") +
      section("Windows", "", `<p id="no-windows">${noWindows()}</p>` + settings("ceiling", "namesOnly", "windowSteps")) +
      section("Requests", "", settings("expiry", "limit", "waiting")) +
      section("What is kept", "Two of three records can be shortened here. The audit file can't.", settings("retention", "history") + controls(link("where", "See all files")))
    );
  },
  alerts() {
    return (
      title("Reminders", "How your phone gets your attention while a request waits.") +
      section("While a request waits", draft.cadence >= draft.expiry ? `<b>Good to know:</b> requests run out after ${esc(pretty("expiry", draft.expiry))}, so the first reminder would come too late.` : "", settings("nudge", "cadence", "reminders", "remindLoud", "combine", "quiet")) +
      section("How loud", "", settings("askLoud", "priority", "events") + (window.Notification?.permission === "granted" || demo ? "" : controls(button("permission", "Allow notices in this browser"))))
    );
  },
  talk() {
    const [open, more] = info("these wishes", `<p>${GUIDANCE}</p>`);
    return (
      title("How it talks to you", "Wishes for your assistant. They count from the next time it connects.") +
      `<section><div class="name"><h2>Start with a style</h2>${open}</div>${more}<div class="styles">${Object.entries(s.presets)
        .map(([id, p]) => `<button type="button" data-action="preset-${id}" aria-pressed="${Object.keys(p).every((k) => draft[k] === p[k])}"><strong>${esc(id)}</strong><span>${esc(pretty("speech", p.speech))} answers, reports: ${esc(pretty("progress", p.progress).toLowerCase())}, windows of ${esc(minutes(p.window))}</span></button>`)
        .join("")}</div></section>` +
      section("Talking", "", settings("speech", "progress", "readback", "clarify", "continueChat")) +
      section("Windows", "", settings("window", "renew")) +
      section("More", "", settings("memory", "note")) +
      section("This page", "", settings("appearance", "clock"))
    );
  },
  where() {
    if (!where) return title("What runs and where") + "<p>Loading…</p>";
    const [head, sub] = stateLine();
    return (
      title("What runs and where", "Where Voice Broker keeps things, what it runs, and what it sends.") +
      section(
        "Runs in the background",
        "",
        row("Voice Broker", esc(sub), mark(head, s.online ? "good" : "")) +
          row("This settings page", "Only this computer can open it. It locks itself when it hasn't loaded or saved anything for 30 minutes.", mark("Open now")) +
          row("Your approval page", s.phone ? `Listens on port ${port()} of this computer while Voice Broker runs. Your private address leads there.` : "Not in use, because no phone is connected.", mark(s.online && s.phone ? "Listening" : "Off")) +
          autostartRow(),
      ) +
      section(
        "Leaves this computer",
        "Voice Broker itself contacts only the ntfy server you entered. It sends no usage data and doesn't look for updates.",
        (s.phone
          ? row("To your ntfy server", `Each request that needs your yes with the text of its task, reminders, and notices about steps in a window. Goes to <span class="path">${esc(s.phone.ntfy)}</span> and from there to your phone. The buttons in these messages work for everybody who can read the topic. How ntfy delivers them, and through whom, depends on your server and phone.`)
          : row("Nothing yet", "No phone is connected.")) +
          (s.phone ? row("Through your private address", "Your phone opens the full request there and sends back your decision. Whoever runs that address, or a program in front of it, can see both. Use your own and switch off its request log.") : "") +
          row("To your assistant", "When it connects: your wishes under How it talks to you, with your own words. Without asking you: the list of actions, the path of your project folder, requests with their text, state and results, also those that wait or were refused, and, unless you chose otherwise under Permissions, the names, questions and answers of sessions. It may pass all of this on to the company that runs it, for example OpenAI or Anthropic.") +
          row("From Codex and Hermes", "Your tasks, the files they read and the results go to the company that runs the model."),
      ) +
      section(
        "Is kept here",
        "Voice Broker doesn't encrypt these files. Whoever can open your folders can read them.",
        where.places
          .map((p) => {
            const [name, holds] = PLACES[p.id];
            return `<div class="row place"><div><h3>${name}${p.size !== null ? ` <small>${fileSize(p.size)}</small>` : ""}</h3><p>${holds}</p><p class="path">${esc(p.path)}</p></div><div class="control">${p.there ? button("reveal-" + p.id, "Open folder") : mark("Not there yet")}${p.id === "log" && p.there ? button("show-log", "Show here") : ""}</div></div>`;
          })
          .join("") + (log !== null ? `<div class="log"><h3>Log since the last start</h3><pre tabindex="0">${esc(log || "Empty. That is a good sign.")}</pre>${controls(button("copy-log", "Copy"), button("hide-log", "Close"))}<p>It may contain folder names. Read it before you send it to somebody.</p></div>` : ""),
      ) +
      section("Removing it", "", `<p>${s.installed ? "Open Windows' settings, then Apps, Installed apps, Voice Broker, Uninstall. That also stops it and switches off starting with this computer." : "Stop Voice Broker and switch off starting with this computer. Then remove the program."} Your settings and records stay in the first folder above until you delete it yourself.</p>`)
    );
  },
  transfer() {
    return (
      title("Copy settings", "Take your wishes and reminders to another computer in a small file.") +
      section(
        "Save to a file",
        "Contains only choices from lists. Never the access token, passkeys, folders, your own words or what you set under Permissions.",
        `<details><summary>See what is in it</summary>${s.portable.map((k) => row(esc(WORDS[k].name), esc(pretty(k, s.prefs[k])))).join("")}</details>` + controls(button("export", "Save to a file")),
      ) +
      `<section data-field="file"><h2>Load from a file</h2><p>You see every change before it counts.</p><input id="file" type="file" accept=".json,application/json" hidden>` +
      controls(button("pick", "Choose a file"), s.backup ? button("previous", "See the settings before the last import") : "") +
      (changes
        ? Object.keys(changes).length
          ? `<div class="review"><h3>${Object.keys(changes).length === 1 ? "1 setting changes" : Object.keys(changes).length + " settings change"}</h3>${Object.keys(changes)
              .map((k) => row(esc(WORDS[k].name), `${esc(pretty(k, s.prefs[k]))} becomes <b>${esc(pretty(k, changes[k]))}</b>`))
              .join("")}${controls(button("dismiss", "Keep mine"), button("apply", s.online ? "Use these and restart" : "Use these", "primary"))}</div>`
          : '<p class="empty">Everything in this file is already set like this.</p>'
        : "") +
      "</section>"
    );
  },
  help() {
    const terminal = !s.installed && { win32: ".\\desktop\\Windows.ps1", darwin: "bash desktop/macOS.command" }[s.platform];
    return (
      title("Help", "The usual hurdles, and a report you can send.") +
      section(
        "When something doesn't work",
        "",
        row("No message on the phone", "Open the ntfy app and check that it is signed in and listens to exactly your topic. Then send a test.", link("phone", "Phone")) +
          row("Codex or Hermes isn't found", "Install it, then close this page and open Voice Broker again. It only looks where your computer looks for programs.", link("agents", "Agents")) +
          row("Your assistant doesn't know Voice Broker", "Check that the text is in its settings file, and restart that program.", link("agents", "Show the text")) +
          row("Voice Broker doesn't start", "The log usually says why.", link("where", "Show the log")) +
          row("Nothing works while you are away", "This computer has to be switched on, awake and online."),
      ) +
      (terminal ? section("From the source code", "Only if you installed it from there. These commands work in the extracted folder.", `<pre tabindex="0">${terminal} settings\n${terminal} doctor\n${terminal} stop</pre>`) : "") +
      section("Report", "Says which system you have, what was found and whether Voice Broker runs. No addresses, names or texts. It is only saved on this computer, never sent.", `<pre tabindex="0">${esc(diagnostics())}</pre>` + controls(button("report", "Save the report"), button("copy-report", "Copy")))
    );
  },
};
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

// -- showing it -----------------------------------------------------------------------------------
function theme() {
  const v = draft?.appearance || "system";
  const dark = v === "dark" || (v === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.classList.toggle("dark", dark);
}
function service() {
  const [head, sub] = stateLine();
  $("#service").innerHTML = `<div class="line"><i class="dot ${s.online && !s.busy && !lost ? "on" : ""}"></i><strong>${esc(head)}</strong></div><small>${esc(sub)}</small>`;
}
function explain(box, open) {
  if (!box) return;
  box.hidden = !open;
  $(`[aria-controls="${box.id}"]`).setAttribute("aria-expanded", String(open));
}
function render(focus = true) {
  theme();
  service();
  const before = document.activeElement;
  document.body.classList.toggle("flow", !!flow);
  $("nav").innerHTML = flow
    ? ""
    : Object.entries(nav)
        .map(([k, v]) => `<button type="button" data-action="go-${k}" ${page === k ? 'aria-current="page"' : ""}>${v}</button>`)
        .join("");
  $("#mode").innerHTML = demo ? 'Preview<span class="wide"> with made-up data</span>' : "";
  shown = flow ? stepper() + flowScreens[flow]() : pages[page]();
  const open = focus ? [] : $$(".more:not([hidden])").map((box) => box.id);
  $("#main").innerHTML = shown;
  for (const id of open) explain(document.getElementById(id), true); // what somebody is reading stays open
  document.title = (flow ? STEPS[flow] : nav[page]) + " | Voice Broker";
  saveBar();
  // A button that is gone must not take the keyboard's place with it: the same one again, or else the heading.
  if (focus || (before !== document.body && (!before?.isConnected || before.closest("[hidden]")))) {
    const same = !focus && (document.getElementById(before.id) || $(`#main [data-action="${before.dataset.action}"]`));
    (same || $("h1"))?.focus({ preventScroll: true });
  }
}
// The page follows the state also while an error stands on it, and the error stays.
function renderAround(problem) {
  const at = problem?.contains(document.activeElement) && document.activeElement;
  render(false);
  if (problem) $("#trouble").append(problem);
  if (at) at.focus({ preventScroll: true });
}
function load(result) {
  if (s && s.revision !== result.revision) {
    profile = ""; // a reviewed file was compared with the settings as they were: choose it again
    changes = null;
  }
  s = result;
  draft = { ...s.prefs };
  pending = s.pending;
  if (pending && !setup.workspace) // after a reload the form knows again what was entered
    Object.assign(setup, { workspace: pending.workspace, agents: [...pending.agents], ntfy: pending.ntfy, topic: pending.topic, approval: pending.approval });
  setup.topic ||= s.topic;
  if (demo && !s.phone && !setup.workspace)
    Object.assign(setup, {
      workspace: "/projects/sample",
      agents: ["codex"],
      ntfy: "https://notify.example.org",
      approval: "https://phone.example.org",
    });
  if (demo && !s.phone) secret ||= "made-up-token";
}
const loadWhere = async () => (where = await api("where"));
function download(name, data, type = "application/json") {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([data], { type }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
}
async function copy(text, said) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    throw trouble("Your browser didn't allow copying.", "Select the text and copy it yourself.", "");
  }
  toast(said);
}
async function leave() {
  if (!dirty()) return true;
  if (!(await confirmAction("Leave without saving?", "Your changes on this page are lost. What was saved before stays.", "Leave", true))) return false;
  draft = { ...s.prefs };
  return true;
}
async function go(id) {
  if (page !== id && !(await leave())) return;
  page = id;
  flow = null;
  log = null;
  render();
  window.scrollTo(0, 0);
  if (id === "where") {
    await loadWhere();
    if (page === "where" && !flow) render();
  }
}
async function step(id) {
  if (!(await leave())) return;
  flow = id;
  checks = [];
  render();
  window.scrollTo(0, 0);
}
const QUESTIONS = {
  start: () => s.stopped && ["Start Voice Broker again?", "You stopped it. From now on it takes requests again, and if you switched that on, it also starts when you sign in.", "Start again"],
  stop: () => ["Stop Voice Broker?", "All open windows close and no assistant can ask any more. Sessions that are working go on. It stays off, also after a restart, until you start it here again.", "Stop it", true],
  close: () => ["Close all windows?", "Your assistant then has to ask you again for everything that takes a tap.", "Close them", true],
  enrol: () => ["Send the link to your phone?", "For your first passkey the link alone is enough, so whoever opens it first can add theirs. Only go on if nobody else reads this topic. Later ones also need a passkey you already have.", "Send it"],
};
async function act(id, seen = s?.stop) {
  if (id.startsWith("go-")) return go(id.slice(3));
  if (id.startsWith("step-")) return step(id.slice(5));
  if (id.startsWith("default-")) {
    const k = id.slice(8);
    draft[k] = firstChoice(k);
    render(false);
    return ($(`#set-${k}`) || $("#quiet-from"))?.focus();
  }
  if (id.startsWith("preset-")) {
    Object.assign(draft, s.presets[id.slice(7)]);
    render(false);
    return $(`[data-action="${id}"]`)?.focus();
  }
  if (id === "copy-log") return copy(log, "Copied the log.");
  if (id === "copy-report") return copy(diagnostics(), "Copied the report.");
  if (id.startsWith("copy-")) return copy(s.clients[Number(id.slice(5))], "Copied. Now paste it into the settings file.");
  if (id.startsWith("reveal-")) return api("reveal", { place: id.slice(7) });
  if (id === "show-log") {
    log = (await api("log")).text;
    if (!where) await loadWhere();
    flow = null;
    page = "where";
    render(false);
    $(".log pre").focus({ preventScroll: true });
    return $(".log").scrollIntoView();
  }
  if (id === "hide-log") {
    log = null;
    return render(false);
  }
  if (id === "skip") return go("home");
  if (id === "flow-done") return go("home");
  if (id === "reload") {
    load(await api("state"));
    return render();
  }
  if (id === "choose-done") {
    if (!setup.agents.length) throw trouble("No agent is selected.", "Choose Codex, Hermes or both.", "", { field: "agents" });
    await api("check", { part: "agents", agents: setup.agents });
    await api("check", { part: "folder", workspace: setup.workspace });
    return step("phone");
  }
  if (id === "phone-done") {
    for (const [field, what] of [["ntfy", "The address of your ntfy server is missing."], ["topic", "The topic is missing."], ["secret", "The access token is missing."], ["approval", "The private address of this computer is missing."]])
      if (!(field === "secret" ? secret : setup[field]).trim()) throw trouble(what, "Fill it in to go on. The i explains what it is.", "", { field });
    await loadWhere().catch(() => {}); // whether it starts by itself is part of the summary
    return step("summary");
  }
  if (id === "generate") {
    setup.topic = (await api("state")).topic;
    qr = null;
    return render(false);
  }
  if (id === "qr") {
    qr = await api("qr", { ntfy: setup.ntfy, topic: setup.topic });
    return render(false);
  }
  if (id === "compose")
    return download("ntfy.yaml", demo ? demo.compose : await (await fetch("/ntfy.yaml")).text(), "text/yaml");
  if (id === "send") {
    passed = {};
    return sendCode();
  }
  if (id === "cancel") {
    await api("cancel", { revision: pending?.revision || "" });
    pending = null;
    return step("phone");
  }
  if (id === "pair") {
    const code = $("#code").value.trim();
    if (!/^\d{6}$/.test(code)) throw trouble("The code has six digits.", "Enter all of them, without spaces.", "Nothing was saved.", { field: "code" });
    const seen = stopSeen;
    load(await api("pair", { code, revision: pending.revision }));
    flow = "finish";
    await loadWhere().catch(() => {}); // only for the switch on the next page
    render();
    try {
      return await act("start", seen);
    } catch (e) {
      e.again = () => act("start", seen); // the setup is saved: only the start is left to repeat
      throw e;
    }
  }
  if (id === "report") return download("voice-broker-support.json", diagnostics());
  if (id === "export") return download("voice-workflow.json", JSON.stringify(await api("export"), null, 2));
  if (id === "pick") return $("#file").click();
  if (id === "previous") {
    const { text } = await api("previous");
    return review(text);
  }
  if (id === "dismiss") {
    changes = null;
    profile = "";
    return render(false);
  }
  if (id === "reset") {
    draft = { ...s.prefs };
    return render(false);
  }
  if (id === "save" || id === "apply") {
    if (
      id === "save" &&
      draft.retention < s.prefs.retention &&
      !(await confirmAction("Keep requests for a shorter time?", "Older ones are deleted at the next start and can't be brought back.", "Shorten it", true))
    )
      return;
    if (s.online && !(await confirmAction("Restart Voice Broker?", "The new settings count from the next start. Open windows close and waiting requests are cancelled. Sessions that are working go on. This takes a few seconds.", id === "save" ? "Save and restart" : "Use these and restart"))) return;
    const sent = { ...draft };
    const result = await api(id, { revision: s.revision, restart: s.online, ...(id === "save" ? { prefs: sent } : { text: profile }) });
    const later = Object.entries(draft).filter(([k, v]) => v !== sent[k]); // changed while it was being saved
    load(result);
    Object.assign(draft, Object.fromEntries(later));
    changes = null;
    profile = "";
    render(false);
    if (result.trouble) throw new Trouble(result.trouble);
    return toast(demo ? "Saved in this preview only." : "Saved. What you changed under How it talks counts when your assistant connects again.");
  }
  if (id === "permission") {
    if (!("Notification" in window)) throw trouble("This browser can't show notices.", "Try another browser, or leave them off.", "");
    const answer = await Notification.requestPermission();
    render(false);
    return toast(answer === "granted" ? "Notices are allowed." : "Your browser doesn't allow notices. You can change that in its settings for this page.");
  }
  const question = QUESTIONS[id]?.();
  if (question) {
    if (id === "start") seen = s.stop; // the question is about this Stop, and the answer counts for no other
    if (!(await confirmAction(...question))) return;
  }
  const old = draft,
    preserve = dirty(),
    previousRevision = s.revision;
  load(await api(id === "refresh" ? "state" : id, id === "start" ? { seen } : {}));
  if (previousRevision !== s.revision) {
    profile = "";
    changes = null;
    if (preserve) toast("The settings were changed elsewhere. This page now shows the saved ones.");
  } else if (preserve) draft = old;
  lost = false;
  render(false);
  if (id === "enrol") toast(demo ? "The preview added a sample passkey." : "Sent. Open the link on your phone, then choose Refresh.");
  if (["tap", "verify"].includes(id)) toast(demo ? "The preview answered for your phone." : "Sent. Answer it on your phone, then choose Refresh.");
  if (id === "start") toast(s.online ? "Voice Broker is running." : s.stop ? "Voice Broker was stopped again while it started." : "Voice Broker isn't running yet. Refresh in a moment.");
}
async function sendCode() {
  const check = (part, given) => [() => api("check", { part, ...given }), given];
  let sent;
  const stop = s.stop;
  flow = "summary"; // an error may have led back to the step with its field
  try {
    await runSteps([
      ["Agents and Git", "Still looking for the programs.", ...check("agents", { agents: setup.agents })],
      ["Project folder", "Still looking at the folder.", ...check("folder", { workspace: setup.workspace })],
      ["ntfy server refuses reading without a login", "Longer than usual. Waiting for your ntfy server.", ...check("server", { ntfy: setup.ntfy, topic: setup.topic })],
      ["Send the code", "Longer than usual. Waiting for your ntfy server.", async () => (sent = await api("send", { ...setup, token: secret }))],
    ]);
  } catch (e) {
    e.again = sendCode;
    throw e;
  }
  pending = sent;
  stopSeen = stop;
  secret = "";
  checks = [];
  flow = "code";
  render();
  $("#code").focus();
}
async function review(text) {
  const result = await api("preview", { text });
  if (result.revision !== s.revision)
    throw trouble("The settings were changed in another open Voice Broker page.", "Load the current ones, then choose the file again.", "Nothing was changed.", { action: "reload" });
  profile = text;
  changes = result.changes;
  render(false);
}
async function task(fn) {
  if (busy) return;
  busy = true;
  clearProblem();
  $("#main").setAttribute("aria-busy", "true");
  try {
    await fn();
  } catch (e) {
    again = e.again || fn;
    busy = false;
    if (flow === "summary") render(false);
    showProblem(e.problem || { what: "Something unexpected went wrong on this page.", do: "Reload it and try again.", kept: "", detail: e.name });
  } finally {
    const wasFlow = flow === "summary" && busy;
    busy = false;
    $("#main").removeAttribute("aria-busy");
    if (wasFlow) render(false);
  }
}
document.addEventListener("click", (e) => {
  const more = e.target.closest(".info");
  if (more) {
    const box = document.getElementById(more.getAttribute("aria-controls"));
    return explain(box, box.hidden);
  }
  const id = e.target.closest("[data-action]")?.dataset.action;
  if (id === "halt") {
    halted = true;
    e.target.closest("button").textContent = "Stopping after this step";
    return;
  }
  if (id === "try-again") return again && task(again);
  if (id === "copy-detail") return void copy($(".problem code").textContent, "Copied.").catch(() => toast("Your browser didn't allow copying. Select the text instead.")); // the error stays
  if (id) task(() => act(id));
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    const own = e.target.closest(".info")?.getAttribute("aria-controls"),
      box = own ? $(`#${own}:not([hidden])`) : e.target.closest(".row, .field, section")?.querySelector(".more:not([hidden])");
    if (box) $(`[aria-controls="${box.id}"]`).click();
  }
  if (e.key === "Enter" && e.target.id === "code") task(() => act("pair"));
});
function changed(k) {
  $(`[data-default="${k}"]`).innerHTML = defaultLine(k);
  $(`[data-risk="${k}"]`).innerHTML = riskOf(k);
  if ($("#no-windows")) $("#no-windows").textContent = noWindows();
  saveBar();
}
document.addEventListener("input", (e) => {
  const el = e.target,
    k = el.dataset.pref;
  if (el.closest("[data-field]")?.querySelector(".problem")) clearProblem();
  if (k) {
    const options = s.schema[k];
    draft[k] = el.type === "checkbox" ? el.checked : el.tagName === "SELECT" ? options.find((o) => String(o) === el.value) : el.value;
    changed(k);
    if (k === "appearance") theme();
    for (const choice of $$("[data-action^=preset-]")) {
      const preset = s.presets[choice.dataset.action.slice(7)];
      choice.setAttribute("aria-pressed", String(Object.keys(preset).every((name) => draft[name] === preset[name])));
    }
  }
  if ("quiet" in el.dataset) {
    const [from, to] = $$("[data-quiet]").map((x) => x.value);
    draft.quiet = from || to ? `${from}-${to}` : "";
    changed("quiet");
  }
  if (el.dataset.agent) setup.agents = $$("[data-agent]:checked").map((x) => x.dataset.agent);
  if (el.dataset.setup === "secret") secret = el.value;
  else if (el.dataset.setup) {
    setup[el.dataset.setup] = el.value;
    if (qr && ["ntfy", "topic"].includes(el.dataset.setup)) {
      qr = null;
      $(".qr")?.remove();
    }
  }
});
document.addEventListener("change", (e) => {
  if ("autostart" in e.target.dataset) {
    const box = e.target,
      on = box.checked;
    if (busy) return void (box.checked = !on);
    task(async () => {
      box.disabled = true;
      try {
        where.autostart = (await api("autostart", { on })).autostart;
        const now = where.autostart;
        toast(STARTS.includes(now) ? (on ? "Voice Broker now starts when you sign in." : "Switched off here, but the script still starts it.") : now === "off" ? "Voice Broker no longer starts by itself." : "This page can't tell now whether it starts by itself.");
      } finally {
        busy = false; // the row is drawn anew with what is true now
        render(false);
        $("#autostart")?.focus();
      }
    });
  }
  if (e.target.id !== "file") return;
  const f = e.target.files[0];
  e.target.value = "";
  if (!f) return;
  task(async () => {
    profile = "";
    changes = null;
    render(false);
    if (f.size > 8192) throw trouble("This file is too big to be Voice Broker settings.", "Choose the file that Voice Broker saved.", "Nothing was changed.", { field: "file" });
    await review(await f.text());
  });
});
window.addEventListener("beforeunload", (e) => {
  if (draft && dirty()) {
    e.preventDefault();
    e.returnValue = true;
  }
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", theme);
// Only an extra: whatever the browser does with a notice, the page itself is up to date by now.
function notices(news) {
  if (s.prefs.events === "off" || window.Notification?.permission !== "granted") return;
  const wanted = s.prefs.events === "all" ? ["done", "failed", "denied", "expired", "interrupted", "cancelled"] : ["failed", "interrupted"];
  try {
    for (const r of news)
      if (wanted.includes(r.state)) new Notification("Voice Broker", { body: "A request ended: " + (OUTCOMES[r.state] || r.state).toLowerCase() + "." });
  } catch {}
}
async function init() {
  try {
    load(await api("state"));
    if (!s.phone) flow = pending ? "code" : "welcome";
    stopSeen = s.stop;
    render(false);
  } catch (e) {
    $("#main").innerHTML = `<h1>The settings can't be shown</h1>` + problemHtml({ ...(e.problem || { what: "Something unexpected went wrong.", do: "Open Voice Broker again.", detail: e.name }), action: "" });
    return;
  }
  if (demo) return;
  let failures = 0;
  setInterval(async () => {
    if (busy) return;
    try {
      const data = await api("status");
      failures = 0;
      const back = lost;
      lost = false;
      if (busy) return;
      const news = data.recent.filter((r) => !s.recent.some((a) => a.created === r.created && a.state === r.state));
      Object.assign(s, data);
      service();
      if (back) {
        clearProblem();
        toast("The connection is back.");
      }
      // Drawn anew only when there is something new. render() gives the focus back to the same button.
      if (!flow && ["home", "phone"].includes(page) && !$("#modal").open && pages[page]() !== shown) renderAround($("#trouble .problem"));
      saveBar();
      notices(news);
    } catch {
      if (++failures !== 3) return; // said once; it goes on asking, so the page recovers by itself
      lost = true;
      service();
      if (!flow && page === "home" && !$("#modal").open) render(false);
      toast("This page lost its connection. Open Voice Broker again from the Start menu, the app menu, or with its icon.");
    }
  }, 8000);
}
init();
