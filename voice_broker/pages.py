"""The pages the owner's phone opens: read and approve a one-tap request that carries free text,
approve a tier C request with a fingerprint, and enrol a passkey. No secrets in them: the one-time token travels in the URL fragment, which the browser
never sends to a server, and the script moves it into request bodies."""

from __future__ import annotations

PAGE_HEADERS = {
    "Content-Type": "text/html; charset=utf-8",
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
                               "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}
SCRIPT_HEADERS = {"Content-Type": "text/javascript; charset=utf-8", "Cache-Control": "no-store"}

_STYLE = """<style>
body{font-family:system-ui,sans-serif;margin:0;padding:16px;background:#111;color:#eee;max-width:640px}
h1{font-size:1.2rem}pre{white-space:pre-wrap;word-break:break-word;background:#222;padding:12px;border-radius:8px}
button{font-size:1.1rem;padding:14px;margin:8px 8px 0 0;border-radius:10px;border:0;min-width:45%}
.said{border-left:4px solid #c98a1b;background:#33291a;padding-left:8px}
#ok{background:#2e7d32;color:#fff}#no{background:#555;color:#fff}#msg{margin-top:16px;font-weight:600}
</style>"""

APPROVE_PAGE = f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Approve with fingerprint</title>{_STYLE}</head>
<body><h1>Approve with fingerprint</h1>
<p>Check the action below before approving. It runs exactly as shown.</p>
<pre id="details">Loading…</pre>
<button id="ok" disabled>Approve with fingerprint</button><button id="no" disabled>Deny</button>
<div id="msg"></div><script src="/static/broker.js"></script></body></html>"""

REVIEW_PAGE = f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Read and approve</title>{_STYLE}</head>
<body><h1>Read and approve</h1>
<p>This is everything the request will do. Read to the end; the buttons are below it.</p>
<pre id="details">Loading…</pre>
<button id="ok" disabled>Approve</button><button id="no" disabled>Deny</button>
<div id="msg"></div><script src="/static/broker.js"></script></body></html>"""

ENROL_PAGE = f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Add your passkey</title>{_STYLE}</head>
<body><h1>Add your passkey for voice approvals</h1>
<p>This lets you approve requests that ask for a passkey, with your fingerprint, face or device PIN.</p>
<button id="enrol">Add passkey</button><div id="msg"></div><script src="/static/broker.js"></script></body></html>"""

SCRIPT = r"""(() => {
  const msg = (t) => { document.getElementById('msg').textContent = t; };
  // After a final answer the page closes itself, so approval tabs do not pile up in the browser. Browsers
  // allow this only for a tab that a link or notification opened fresh; otherwise the tab stays open and
  // the message says it can be closed.
  const CLOSE_AFTER_MS = 1500;
  const done = (t) => { msg(t + ' This page closes itself; if it stays open, you can close it.');
                        setTimeout(() => window.close(), CLOSE_AFTER_MS); };
  const b64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const unb64 = (s) => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4)), c => c.charCodeAt(0));
  const token = location.hash.slice(1);
  history.replaceState(null, '', location.pathname);
  const post = async (url, body) => {
    const r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(j.reason || j.error || ('error ' + r.status));
    return j;
  };
  const enrolButton = document.getElementById('enrol');
  if (enrolButton) {
    enrolButton.onclick = async () => {
      try {
        const answer = await post('/enroll/options', {token});
        const o = answer.options;
        o.challenge = unb64(o.challenge); o.user.id = unb64(o.user.id);
        (o.excludeCredentials || []).forEach(c => c.id = unb64(c.id));
        let existing = null;
        if (answer.confirm) {  // a further passkey: first a fingerprint with one that is already registered
          msg('First confirm with a passkey you already have.');
          const q = answer.confirm;
          q.challenge = unb64(q.challenge); (q.allowCredentials || []).forEach(c => c.id = unb64(c.id));
          const a = await navigator.credentials.get({publicKey: q});
          existing = {id: a.id, rawId: b64(a.rawId), type: a.type,
            response: {clientDataJSON: b64(a.response.clientDataJSON), authenticatorData: b64(a.response.authenticatorData),
                       signature: b64(a.response.signature), userHandle: a.response.userHandle ? b64(a.response.userHandle) : null}};
          msg('Now add the new passkey.');
        }
        const c = await navigator.credentials.create({publicKey: o});
        await post('/enroll/finish', {token, existing, credential: {id: c.id, rawId: b64(c.rawId), type: c.type,
          response: {clientDataJSON: b64(c.response.clientDataJSON), attestationObject: b64(c.response.attestationObject),
                     transports: c.response.getTransports ? c.response.getTransports() : []}}});
        enrolButton.disabled = true; done('Passkey added.');
      } catch (e) { msg('Not added: ' + e.message); }
    };
    return;
  }
  const id = location.pathname.split('/')[2];
  const tapOnly = location.pathname.startsWith('/b/');  // one tap, no fingerprint
  const ok = document.getElementById('ok'), no = document.getElementById('no');
  post((tapOnly ? '/b/' : '/c/') + id + '/details', {token}).then(d => {
    // Text that came from the assistant gets its own background, whatever it says and however it wraps.
    const shown = document.getElementById('details');
    shown.textContent = '';
    for (const line of d.details.split('\n')) {
      const row = document.createElement('div');
      row.textContent = line || ' ';
      if (line.startsWith('>')) row.className = 'said';
      shown.append(row);
    }
    ok.disabled = false; no.disabled = false;
  }).catch(e => { document.getElementById('details').textContent = 'Cannot show this request: ' + e.message; });
  ok.onclick = async () => {
    ok.disabled = true; no.disabled = true;
    if (tapOnly) {
      try { await post('/decide', {id, token, decision: 'approve'}); done('Approved. The assistant gets the result.'); }
      catch (e) { msg('Not approved: ' + e.message); ok.disabled = false; no.disabled = false; }
      return;
    }
    try {
      const o = (await post('/c/' + id + '/options', {token})).options;
      o.challenge = unb64(o.challenge); (o.allowCredentials || []).forEach(c => c.id = unb64(c.id));
      const a = await navigator.credentials.get({publicKey: o});
      await post('/c/' + id + '/confirm', {token, credential: {id: a.id, rawId: b64(a.rawId), type: a.type,
        response: {clientDataJSON: b64(a.response.clientDataJSON), authenticatorData: b64(a.response.authenticatorData),
                   signature: b64(a.response.signature), userHandle: a.response.userHandle ? b64(a.response.userHandle) : null}}});
      done('Approved. The assistant gets the result.');
    } catch (e) { msg('Not approved: ' + e.message); ok.disabled = false; no.disabled = false; }
  };
  no.onclick = async () => {
    ok.disabled = true; no.disabled = true;
    try { await post('/decide', {id, token, decision: 'deny'}); done('Denied. Nothing ran.'); }
    catch (e) { msg('Could not deny: ' + e.message); }
  };
})();
"""
