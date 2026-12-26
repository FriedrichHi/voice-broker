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
  if (op === "state") d.topic = "voice-" + Math.random().toString(36).slice(2);
  if (op === "save") {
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
    const doc = JSON.parse(b.text),
      p = doc?.preferences;
    if (
      !p ||
      Object.keys(doc).length !== 2 ||
      doc.format !== "voice-broker/workflow/v1" ||
      Object.keys(p).length !== d.portable.length ||
      !d.portable.every((k) => d.schema[k].includes(p[k]))
    )
      throw Error("Use a complete Voice Broker v1 profile.");
    const changes = Object.fromEntries(d.portable.filter((k) => p[k] !== d.prefs[k]).map((k) => [k, p[k]]));
    if (op === "preview") return { changes, revision: d.revision };
    d.previous = JSON.stringify(await window.previewCall("export", {}));
    d.backup = true;
    Object.assign(d.prefs, changes);
    d.revision++;
  }
  if (op === "qr") return { url: "Sample only · https://notify.example.org/voice-sample", image: d.sample };
  if (op === "pair") {
    if (b.code !== "123456") throw Error("Enter 123456 for this preview.");
    if (!d.pending || b.revision !== d.pending.revision) throw Error("Start over and request a new code.");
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
  }
  return structuredClone(d);
};
