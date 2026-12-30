"use strict";
window.previewCall = async (op, b) => {
  const d = window.previewData;
  if (op === "cancel") d.pending = null;
  if (op === "send")
    return (d.pending = {
      revision: "preview-" + Date.now(),
      agents: [...b.agents],
      workspace: b.workspace,
      ntfy: b.ntfy,
      topic: b.topic,
      approval: b.approval,
      programs: { git: "/usr/bin/git" },
    });
  if (op === "check" || op === "reveal") return {};
  if (op === "log") return { text: "Voice Broker ready. Press Ctrl+C to stop.\n" };
  if (op === "autostart") return { autostart: (d.autostart = b.on ? "on" : "off") };
  if (op === "where")
    return {
      autostart: d.autostart || "off",
      port: "8790",
      places: [
        ["settings", "VoiceBroker", null],
        ["requests", "VoiceBroker/broker.db", 45056],
        ["audit", "VoiceBroker/audit.jsonl", 8192],
        ["sessions", "VoiceBroker/managed", null],
        ["log", "VoiceBroker/broker.log", 60],
        ["program", "VoiceBrokerRuntime", null],
      ].map(([id, path, size]) => ({ id, path: "/home/you/" + path, there: true, size })),
    };
  if (op === "state") d.topic = "voice-" + Math.random().toString(36).slice(2);
  if (op === "save") {
    const locked = Object.keys(b.prefs).find((k) => k.startsWith("level") && b.prefs[k] === "passkey" && d.prefs[k] !== "passkey");
    if (locked && !d.keys.length) throw Object.assign(Error(), { problem: { what: "There is no passkey yet, so nobody could approve this.", do: "Add one under Phone first, then choose it here.", kept: "Your settings are unchanged.", field: locked, action: "open-phone" } });
    d.prefs = { ...b.prefs };
    d.revision++;
  }
  if (op === "export")
    return {
      format: "voice-broker/workflow/v1",
      preferences: Object.fromEntries(d.portable.map((k) => [k, d.prefs[k]])),
    };
  if (op === "previous") return { text: d.previous };
  if (op === "preview" || op === "apply") {
    let doc;
    try {
      doc = JSON.parse(b.text);
    } catch {
      doc = null;
    }
    const p = doc?.preferences;
    if (
      !p ||
      Object.keys(doc).length !== 2 ||
      doc.format !== "voice-broker/workflow/v1" ||
      Object.keys(p).length !== d.portable.length ||
      !d.portable.every((k) => d.schema[k].includes(p[k]))
    )
      throw Object.assign(Error(), { problem: { what: "This isn't a complete Voice Broker settings file.", do: "Choose the file that Voice Broker saved.", kept: "Nothing was changed.", field: "file" } });
    const changes = Object.fromEntries(d.portable.filter((k) => p[k] !== d.prefs[k]).map((k) => [k, p[k]]));
    if (op === "preview") return { changes, revision: d.revision };
    d.previous = JSON.stringify(await window.previewCall("export", {}));
    d.backup = true;
    Object.assign(d.prefs, changes);
    d.revision++;
  }
  if (op === "qr") return { url: "Sample only · https://notify.example.org/voice-sample", image: d.sample };
  if (op === "pair") {
    if (b.code !== "123456") throw Object.assign(Error(), { problem: { what: "That code doesn't match.", do: "In this preview it is 123456.", kept: "Nothing was saved.", field: "code" } });
    if (!d.pending || b.revision !== d.pending.revision) throw Object.assign(Error(), { problem: { what: "There is no code waiting any more.", do: "Choose Start over for a new code. What you entered stays, except the access token.", kept: "Nothing was saved.", action: "cancel" } });
    const { ntfy, topic, approval, agents, workspace } = d.pending;
    d.phone = { ntfy, topic, approval };
    d.agents = agents;
    d.workspace = workspace;
    d.pending = null;
  }
  if (op === "enrol") d.keys = [{ prefix: "sample", created: Date.now() / 1000 }];
  if (op === "verify") d.verified = true;
  if (op === "tap" || op === "verify")
    d.recent.unshift({
      target: op === "tap" ? "desktop.check" : "desktop.verify",
      state: op === "tap" ? "denied" : "done",
      tier: op === "tap" ? "B" : "C",
      created: Date.now() / 1000,
    });
  if (op === "start" || op === "stop") {
    d.online = op === "start";
    d.stopped = !d.online;
    d.since = d.online ? Date.now() / 1000 : null;
  }
  return structuredClone(d);
};
