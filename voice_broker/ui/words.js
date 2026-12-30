"use strict";
// Every word about a setting in one place. `line` stands under the setting, `more` behind its info button.
// `risk` says what a choice opens up; it is shown as soon as one of the values in `when` is chosen.
const minutes = (n) => (n === 0 ? "No windows" : n === 60 ? "1 hour" : n === 120 ? "2 hours" : n === 1 ? "1 minute" : n + " minutes");
// What an action can need. The order is from the least to the most, whichever is the default.
const ASKS = { nothing: "Nothing", tap: "A tap", passkey: "Tap and passkey" };
const LEVEL = { values: ASKS, order: ["nothing", "tap", "passkey"] };
const WORDS = {
  levelStart: {
    ...LEVEL,
    name: "Start a session",
    line: "Codex or Hermes gets a task and works in your project folder.",
    more: "With a tap, a permission window can cover this. With your passkey, it asks you every time, also while a window is open.",
    risk: { when: ["nothing"], text: "Whoever controls your assistant can then start sessions that change your files and use up your allowance, and your phone won't tell you." },
  },
  levelMessage: {
    ...LEVEL,
    name: "Send a session a message",
    line: "A message can give a session a whole new task.",
    more: "With a tap, a permission window can cover this. With your passkey, it asks you every time, also while a window is open.",
    risk: { when: ["nothing"], text: "Whoever controls your assistant can then make a running session do anything that session may do, and your phone won't tell you." },
  },
  levelInterrupt: {
    ...LEVEL,
    name: "Interrupt a session",
    line: "It stops what it is doing and can go on later. No window covers this.",
    risk: { when: ["nothing"], text: "Work can then be stopped halfway without you noticing." },
  },
  levelEnd: {
    ...LEVEL,
    name: "End a session",
    line: "If it is still working, it is told to stop. What it changed in the folder stays.",
    more: "With a tap, a permission window can cover this. With your passkey, it asks you every time, also while a window is open.",
    risk: { when: ["nothing"], text: "A session can then end without you noticing, and with it its conversation if you chose Delete them below." },
  },
  levelRead: {
    ...LEVEL,
    name: "Read what a session wrote",
    line: "Its last answer, or all its questions and answers.",
    more: "Your assistant needs this to tell you how a session is going. With a tap, a long conversation asks you once for each part. No window covers this.",
  },
  levelList: {
    ...LEVEL,
    name: "List the sessions",
    line: "Their names and whether they are working.",
  },
  levelWindow: {
    ...LEVEL,
    name: "Open a permission window",
    line: "For a while, starting, messaging and ending then run without a tap each time, if they take one above.",
    more: "A window counts only for those of the three that take a tap above. What needs your passkey keeps asking, and so do interrupting, reading and listing if you set them to ask. If none of the three takes a tap, there is no window. A window can't be opened without asking you.",
  },
  waiting: {
    name: "Requests that may wait at once",
    line: "Further ones are refused until you have answered.",
    show: (n) => (n === 1 ? "One" : String(n)),
    risk: { when: [5, 10], text: "Many requests at once are easier to mix up." },
  },
  windowSteps: {
    name: "Steps in one window",
    line: "After so many, your phone is asked again, unless another open window covers the step.",
    more: "This is a brake in case your assistant runs wild.",
    show: (n) => n + " steps",
    risk: { when: [120], text: "More can then happen on one tap." },
  },
  askLoud: {
    name: "How loud a request is",
    line: "For the notification you approve with.",
    more: "Your phone's own settings have the last word on sounds.",
    values: { 1: "Silent, at the bottom of the list", 2: "Silent", 3: "Normal", 4: "Loud", 5: "Loudest" },
    risk: { when: [1, 2], text: "You may only notice a request when you look, and it runs out after a few minutes." },
  },
  remindLoud: {
    name: "How loud a reminder is",
    line: "For the notifications that follow while a request waits.",
    more: "Your phone's own settings have the last word on sounds.",
    values: { 1: "Silent, at the bottom of the list", 2: "Silent", 3: "Normal", 4: "Loud", 5: "Loudest" },
  },
  ceiling: {
    name: "Longest permission window",
    line: "No window can be open longer than this.",
    more: "A permission window lets your assistant do for a while what takes a tap, without asking each time: start, message and end sessions. You open every window yourself, Voice Broker sends your phone a notice about each step, and Stop closes it. The safest choice is No windows: then whatever takes a tap asks you every time. What you set to Nothing runs at once either way.",
    show: minutes,
    risk: { when: [60, 90, 120], text: "While a window is open, whoever controls your assistant can use it too. A shorter window keeps that time short." },
  },
  namesOnly: {
    name: "Windows must name their sessions",
    line: "Refuses a window that would count for all sessions at once.",
    more: "With this on, a window only covers the sessions it names. That is the safer choice. With it off, your assistant may also ask for a window for all sessions, and your phone then says so.",
  },
  expiry: {
    name: "How long a request waits for you",
    line: "After this time a request is refused by itself.",
    more: "A short time means an old notification can't be approved by accident. A longer time helps if you don't always have your phone at hand.",
    show: minutes,
  },
  limit: {
    name: "Requests per hour",
    line: "Your assistant can ask for your yes at most this often in an hour.",
    more: "This protects you from being flooded until you tap without reading. When the limit is reached, further requests that need your yes are refused. What runs without asking you, and reminders, are counted separately.",
    show: (n) => n + " an hour",
  },
  retention: {
    name: "Keep finished requests",
    line: "What was asked and what came of it. Older entries are cleaned up, at most once a day.",
    more: "The cleaning happens when Voice Broker starts and while it works. The entries contain the text of your tasks. A shorter time keeps less of it on this computer. It doesn't touch the audit file, which is a separate record.",
    show: (n) => (n === 1 ? "1 day" : n + " days"),
  },
  history: {
    name: "When a session ends",
    line: "What happens to Voice Broker's copy of its questions and answers.",
    more: "This counts for sessions that end from now on, not for older ones. The text of your tasks also stays in the requests and in the audit file, and Codex and Hermes keep files of their own.",
    values: { retain: "Keep them", "clear-on-end": "Delete them" },
  },
  nudge: {
    name: "Remind me about waiting requests",
    line: "Sends another notification while a request waits.",
    more: "Reminders have no buttons. You approve in the first notification or on its page.",
  },
  combine: {
    name: "One reminder for several requests",
    line: "Puts reminders that are due at the same time into one notification.",
    more: "With this off, each waiting request reminds you separately.",
  },
  cadence: {
    name: "Time between reminders",
    line: "How often you are reminded while a request waits.",
    more: "A reminder can only come before the request runs out. If this time is longer than the waiting time of a request, no reminder is sent.",
    show: minutes,
  },
  reminders: {
    name: "Reminders per request",
    line: "No request reminds you more often than this.",
    more: "The first notification doesn't count as a reminder.",
    show: (n) => "At most " + n,
  },
  priority: {
    name: "How loud a step in a window is",
    line: "For the notice that is sent to your phone about each step while a window is open.",
    more: "These notices need nothing from you, so quiet is the normal choice. They still have the button that closes the window. Your phone's own settings have the last word on sounds.",
    values: { 1: "Silent, at the bottom of the list", 2: "Silent", 3: "Normal", 4: "Loud" },
  },
  quiet: {
    name: "Quiet hours",
    line: "No reminders between these times. Leave both empty for none.",
    more: "Only reminders pause. New requests and notices about open windows still arrive, because you may be waiting for them. The times are this computer's local time.",
  },
  events: {
    name: "Notices on this computer",
    line: "Your browser tells you when a request is finished, as long as this page is open.",
    more: "The notice only says how a request ended, never what it was about. If many end within a few seconds, some may be missing. Your browser asks you once for permission.",
    values: { off: "Off", failures: "Only when something failed", all: "For finished requests" },
  },
  speech: {
    name: "Length of spoken answers",
    line: "How much your assistant says out loud.",
    values: { brief: "Short", detailed: "Detailed" },
  },
  progress: {
    name: "Progress reports",
    line: "When your assistant tells you how far it is.",
    values: { milestones: "At important steps", completion: "Only at the end", frequent: "Often" },
  },
  readback: {
    name: "Repeat changes before making them",
    line: "Your assistant reads back what it understood first.",
  },
  clarify: {
    name: "Ask back when something is unclear",
    line: "Better one more question than a wrong guess.",
  },
  continueChat: {
    name: "Keep reporting after a voice call",
    line: "When a call ends, your assistant goes on in the written chat.",
  },
  window: {
    name: "Suggested length of a window",
    line: "What your assistant suggests when it asks for a permission window.",
    more: "It can never be longer than the longest window you allow under Permissions.",
    show: minutes,
  },
  renew: {
    name: "When a window runs out",
    line: "Whether your assistant may ask for a new one.",
    more: "A new window always needs your tap again. No window is ever renewed by itself.",
    values: { ask: "Ask me for a new one", stop: "Stop there" },
  },
  memory: {
    name: "Use of an outside memory",
    line: "Whether your assistant may look things up in a memory service you have connected to it.",
    more: "This only tells your assistant what you want. It doesn't connect a service and gives no access to one.",
    values: { off: "Don't use one", ask: "Ask me first", openviking: "Use OpenViking if connected" },
  },
  note: {
    name: "Something else it should know",
    line: "In your own words, up to 500 characters. Never put a password here.",
    more: "This text goes to every assistant that connects, and so to the company that runs it. It can't change what needs your approval.",
  },
  preferred: {
    name: "Agent to use first",
    line: "If you don't say which one you want.",
    values: { ask: "Ask me", codex: "Codex", hermes: "Hermes" },
  },
  codex: { name: "Codex", line: "Your assistant may ask for Codex sessions in your project folder." },
  hermes: { name: "Hermes", line: "Your assistant may ask for Hermes sessions in your project folder." },
  codexModel: {
    name: "Codex model",
    line: "Leave it empty to use Codex's own default. What you set in Codex's settings file doesn't count here.",
    more: "Enter the model's exact name. Voice Broker can't check whether your account may use it. If not, the session's next step fails.",
    hint: "Codex decides",
  },
  hermesModel: {
    name: "Hermes model",
    line: "Leave it empty to use the built-in choice.",
    more: "Enter the model's exact name. Voice Broker can't check whether your account may use it. If not, the session's next step fails.",
    hint: "Built-in choice",
  },
  effort: {
    name: "How hard Codex thinks",
    line: "More thinking takes longer and uses up more of your allowance.",
    values: { default: "Codex decides", low: "Little", medium: "Medium", high: "A lot" },
  },
  appearance: {
    name: "Light or dark",
    line: "How this page looks.",
    values: { system: "Same as this computer", light: "Light", dark: "Dark" },
  },
  clock: {
    name: "Times on this page",
    line: "Which clock the times follow.",
    values: { local: "This computer's time", UTC: "UTC" },
  },
};
const GUIDANCE =
  "These are wishes that Voice Broker passes on. A good assistant follows them, but Voice Broker can't force it to. What needs your approval doesn't depend on them.";

// What a request is called on this page.
const agentName = { codex: "Codex", hermes: "Hermes", git: "Git" };
function requestName(target) {
  const fixed = {
    "desktop.status": "Check whether Voice Broker is there",
    "desktop.check": "Test request",
    "desktop.verify": "Passkey test",
    "worker.window": "Open a permission window",
    "worker.stop": "Close all windows",
  };
  if (fixed[target]) return fixed[target];
  const m = /^worker\.(?:(start|message|end|interrupt)_(codex|hermes)_session|(codex|hermes)_sessions|read_(codex|hermes)_(answer|transcript))$/.exec(target);
  if (!m) return target;
  const who = agentName[m[2] || m[3] || m[4]];
  if (m[3]) return `List the ${who} sessions`;
  if (m[4]) return m[5] === "answer" ? `Read an answer from ${who}` : `Read a ${who} conversation`;
  return { start: `Start a ${who} session`, message: `Send a message to ${who}`, end: `End a ${who} session`, interrupt: `Interrupt ${who}` }[m[1]];
}
const OUTCOMES = {
  pending: "Waiting for you",
  approved: "Approved",
  running: "Running",
  done: "Done",
  denied: "You said no",
  expired: "Ran out of time",
  cancelled: "Cancelled",
  failed: "Failed",
  interrupted: "Outcome unknown",
  refused: "Refused",
};
const SESSION = {
  starting: "Starting",
  running: "Working",
  stopping: "Stopping",
  ending: "Ending",
  idle: "Ready for the next message",
  interrupted: "Interrupted",
  "timed-out": "Stopped, took too long",
  "output-limit": "Stopped, wrote too much",
  failed: "Failed",
  "not-started": "Never started",
  lost: "Unknown, look at the folder",
  "stop-unverified": "Asked to stop. Something may still run",
};
const PLACES = {
  settings: ["Settings and records", "Everything Voice Broker keeps about you: settings, the access token, passkeys and the records below."],
  requests: ["Requests", "What was asked and what came of it, with the text of your tasks. Finished ones are cleaned up after the time you chose."],
  audit: ["Audit file", "Requests and decisions, with the text of each task. It is never cleared by these settings. It also notes the network address a decision came from, which may be that of a program in front. The oldest part goes after about 60 MB."],
  sessions: ["Session conversations", "Questions and answers of your Codex and Hermes sessions. They stay unless you chose Delete them under Permissions before a session ended."],
  log: ["Log", "What Voice Broker said since its last start. Useful when something doesn't work."],
  program: ["The program itself", "Voice Broker and the Python it runs with. No settings are in here."],
  older: ["An earlier installation", "It came from the source code, and this version doesn't need it. First give Codex and Hermes the new text under Agents, because they may still start the old one. Then delete this folder. It uses the same settings, which stay. If it started when you signed in, also remove the task whose name begins with VoiceBroker in Windows' Task Scheduler."],
  workspace: ["Your project folder", "The folder that sessions are started for."],
};
