"""The pages the owner's phone opens: read and approve a one-tap request that carries free text,
approve a tier C request with a passkey, and enrol a passkey. No secrets in them: the one-time token travels in the URL
fragment, which the browser never sends to a server, and the script moves it into request bodies.

Three voices are on the page and never mix. What Voice Broker says stands in its own elements. What the chat wrote
stands in a box with a border, a heading before and a line after it. The exact request stands under Details,
unshortened, and every line of the chat's text is marked there as well."""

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

# The colors of the settings page (ui/style.css). Gold is what asks for a yes.
_STYLE = """<style>
:root{color-scheme:light;--paper:#f3f8f5;--surface:#fff;--ink:#082e2b;--soft:#3f5f56;--accent:#00715d;--line:#c3d6ce;
--edge:#5d7d73;--ground:#dff1e8;--gold:#ffca50;--bad:#a33a1a;--bad-ground:#ffeae2;--said:#fff7e0;--mark:#8a6100}
@media (prefers-color-scheme:dark){:root{color-scheme:dark;--paper:#041e1e;--surface:#0b292a;--ink:#eff9f4;--soft:#b4cec5;
--accent:#84edc5;--line:#2c524c;--edge:#7fa196;--ground:#0c3835;--bad:#ff997e;--bad-ground:#3a211b;--said:#2b2a1a;--mark:#d9a93a}}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--paper);color:var(--ink);font:1rem/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
header,main{max-width:640px;margin:0 auto;padding:16px 18px}main{padding-bottom:40px}
header{display:flex;align-items:center;gap:10px;font-weight:700}
h1{margin:14px 0 10px;font-size:1.5rem;line-height:1.25;letter-spacing:-.015em;text-wrap:balance;overflow-wrap:anywhere;outline:none}
h2{margin:0 0 2px;font-size:1.06rem}p,ul{margin:0 0 10px}ul{padding-left:22px}section{margin:24px 0}
.soft{color:var(--soft)}small{font-size:.875rem;color:var(--soft)}
.chat{margin:10px 0 6px;padding:12px 14px;border:1px solid var(--mark);border-left-width:5px;border-radius:5px;background:var(--said);
white-space:pre-wrap;overflow-wrap:anywhere;unicode-bidi:isolate;tab-size:4}
details{margin:24px 0;border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
summary{padding:12px 0;min-height:44px;font-weight:650;color:var(--accent);cursor:pointer}
pre{margin:0 0 12px;padding:12px;border:1px solid var(--line);border-radius:5px;background:var(--surface);
font:.8125rem/1.5 ui-monospace,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
.said{border-left:5px solid var(--mark);background:var(--said);padding-left:8px}
.actions{display:grid;grid-template-columns:repeat(auto-fit,minmax(9rem,1fr));gap:12px;margin-top:24px}
button{min-height:54px;padding:12px 20px;border:1.5px solid var(--edge);border-radius:27px;background:var(--surface);color:var(--ink);
font:inherit;font-size:1.06rem;font-weight:700;cursor:pointer}
#ok:enabled,#enrol:enabled{border-color:#052f2c;background:var(--gold);color:#052f2c}
button:disabled{border-color:var(--line);color:var(--soft);cursor:not-allowed}
:focus-visible{outline:3px solid var(--accent);outline-offset:3px;border-radius:5px}button:focus-visible{border-radius:27px}
#msg{margin-top:20px}#msg:not(:empty){padding:14px 16px;border-left:5px solid var(--accent);background:var(--ground);border-radius:5px}
#msg.bad{border-color:var(--bad);background:var(--bad-ground)}#msg strong{display:block;font-size:1.125rem}#msg p{margin:4px 0 0}
</style>"""

_MARK = ('<svg width="30" height="30" viewBox="0 0 100 100" aria-hidden="true"><rect width="100" height="100" rx="21" fill="#052f2c"/>'
         '<path fill="#f3f8f5" d="M26 22h8v58h-8zM66 22h8v58h-8z"/><rect x="8" y="62" width="84" height="8" rx="1.5" fill="#ffca50"/></svg>')


def _page(title: str, content: str) -> str:
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title} | Voice Broker</title>{_STYLE}</head>
<body><header>{_MARK}Voice Broker</header><main>{content}
<div id="msg" role="status" tabindex="-1"></div><noscript><p>This page needs JavaScript.</p></noscript></main>
<script src="/static/broker.js"></script></body></html>"""


def _request(title: str, approve: str) -> str:
    """The buttons come after everything else, so that nobody can approve above a text not yet read."""
    return _page(title, f"""<h1 id="says" tabindex="-1">Loading the request…</h1>
<p id="when" class="soft"></p>
<section id="covers" hidden><h2>Without asking you each time</h2><ul></ul></section>
<section id="text" hidden><h2>The text from the chat</h2><small>Word for word. Voice Broker doesn't check it.</small>
<div id="texts"></div><small>The text from the chat ends here.</small></section>
<details id="more" hidden><summary>Details</summary><p class="soft">The exact request: what will run, where, and with what.</p>
<pre id="details"></pre><p id="waiting" class="soft"></p></details>
<p id="left"></p>
<div class="actions"><button type="button" id="ok" disabled>{approve}</button><button type="button" id="no" disabled>Deny</button></div>""")


APPROVE_PAGE = _request("Approve with your passkey", "Approve with your passkey")
REVIEW_PAGE = _request("Read and approve", "Approve")
ENROL_PAGE = _page("Add your passkey", """<h1>Add your passkey</h1>
<p>This lets you approve requests that ask for a passkey, with your fingerprint, face or device PIN.</p>
<div class="actions"><button type="button" id="enrol">Add passkey</button></div>""")

SCRIPT = r"""(() => {
  const $ = (id) => document.getElementById(id);
  // Always as text, never as HTML: a reason can name what the chat asked for.
  const msg = (head, more = '', bad = false) => {
    const strong = document.createElement('strong'), p = document.createElement('p');
    strong.textContent = head; p.textContent = more;
    $('msg').className = bad ? 'bad' : '';
    $('msg').replaceChildren(strong, ...(more ? [p] : []));
    $('msg').scrollIntoView({block: 'nearest'});
  };
  // After a final answer the page closes itself, so approval tabs do not pile up in the browser. Browsers
  // allow this only for a tab that a link or notification opened fresh; otherwise the tab stays open and
  // the message says it can be closed. Whoever wants to go on reading touches the page.
  const done = (head, more, seconds, bad = false) => {
    document.querySelector('.actions').hidden = true;
    msg(head, more, bad);
    $('msg').focus({preventScroll: true});
    const note = document.createElement('p');
    note.textContent = 'This page closes by itself in ' + seconds + ' seconds. Touch it to keep it open.';
    $('msg').append(note);
    const timer = setTimeout(() => { window.close(); note.textContent = 'You can close this page.'; }, seconds * 1000);
    const keep = () => { clearTimeout(timer); note.textContent = 'You can close this page.'; };
    for (const what of ['pointerdown', 'keydown', 'wheel', 'touchmove']) addEventListener(what, keep, {once: true, passive: true});
  };
  const b64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  const unb64 = (s) => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/') + '==='.slice((s.length + 3) % 4)), c => c.charCodeAt(0));
  const token = location.hash.slice(1);
  history.replaceState(null, '', location.pathname);
  const sentence = (t) => t.charAt(0).toUpperCase() + t.slice(1) + (/[.!?]$/.test(t) ? '' : '.');
  const post = async (url, body) => {
    let r;
    // Also a proxy in between may give up while the answer has long arrived.
    const unsure = () => Object.assign(new Error('It isn\'t clear whether that reached your computer. Check that both are online, then try again. Your answer counts only once.'), {unsure: true});
    try { r = await fetch(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}); }
    catch { throw unsure(); }
    if (r.status >= 500) throw unsure();
    const j = await r.json().catch(() => ({}));
    if (r.ok && j?.ok !== true) throw unsure();  // the answer was cut off
    if (!r.ok) throw Object.assign(new Error(sentence(j.reason || j.error || ('error ' + r.status))), {state: j.state});
    return j;
  };
  const ask = (what) => what.catch(() => { throw new Error('Your phone didn\'t confirm the passkey.'); });
  const enrolButton = $('enrol');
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
          const a = await ask(navigator.credentials.get({publicKey: q}));
          existing = {id: a.id, rawId: b64(a.rawId), type: a.type,
            response: {clientDataJSON: b64(a.response.clientDataJSON), authenticatorData: b64(a.response.authenticatorData),
                       signature: b64(a.response.signature), userHandle: a.response.userHandle ? b64(a.response.userHandle) : null}};
          msg('Now add the new passkey.');
        }
        const c = await navigator.credentials.create({publicKey: o});
        await post('/enroll/finish', {token, existing, credential: {id: c.id, rawId: b64(c.rawId), type: c.type,
          response: {clientDataJSON: b64(c.response.clientDataJSON), attestationObject: b64(c.response.attestationObject),
                     transports: c.response.getTransports ? c.response.getTransports() : []}}});
        enrolButton.disabled = true; done('Passkey added.', 'Try it on your computer, under Phone.', 10);
      } catch (e) {
        if (e.unsure) msg('It isn\'t clear whether the passkey was added.', 'Look on your computer, under Phone, before you try again.', true);
        else msg('No passkey was added.', e.message, true);
      }
    };
    return;
  }
  const id = location.pathname.split('/')[2];
  const tapOnly = location.pathname.startsWith('/b/');  // one tap, no fingerprint
  const ok = $('ok'), no = $('no');
  const buttons = (on) => { ok.disabled = no.disabled = !on; };
  const over = () => { buttons(false); document.querySelector('.actions').hidden = true; $('left').textContent = ''; };
  const clock = (ms) => new Date(ms).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
  let after = '', ends = 0, answered = false, ticking;
  const tick = () => {
    const left = ends - Date.now(), minutes = Math.round(left / 60000);
    if (left > 0) {
      const words = left < 60000 ? 'You have less than a minute left to answer' : 'You have about ' + minutes + (minutes === 1 ? ' minute' : ' minutes') + ' to answer, until ' + clock(ends);
      $('left').textContent = words + '. If nobody does, nothing happens.';
    } else {
      clearInterval(ticking);
      if (!answered) { over(); msg('The time to answer is over.', 'If nobody answered in time, nothing happened.', true); }
    }
  };
  // A request that was over before this answer. Nobody says here that it was approved unless its state shows that.
  const PAST = {
    approved: 'It was approved before.', running: 'It was approved before and is running.', done: 'It was approved before, and it ran.',
    denied: 'It was denied before, so it didn\'t run.', expired: 'The time to answer ran out, so it didn\'t run.',
    cancelled: 'It was cancelled, so it didn\'t run.', refused: 'It was refused, so it didn\'t run.',
    failed: 'It ended with an error, or never got to you or started. Your assistant can tell you more.',
    interrupted: 'It was cut off, and nobody can tell whether it ran. Check before you ask for it again.',
  };
  post((tapOnly ? '/b/' : '/c/') + id + '/details', {token}).then(d => {
    after = d.after;
    $('says').textContent = d.says;
    $('when').textContent = 'An assistant connected to Voice Broker asked for this at ' + clock(Date.now() - d.asked_ago * 1000) + '.';
    for (const what of d.covers) {
      const row = document.createElement('li');
      row.textContent = what;
      $('covers').querySelector('ul').append(row);
    }
    $('covers').hidden = !d.covers.length;
    for (const text of d.texts) {
      const box = document.createElement('div');
      if (d.texts.length > 1) {
        const name = document.createElement('small');
        name.textContent = 'Its part “' + text.name + '”:';
        $('texts').append(name);
      }
      box.className = 'chat'; box.dir = 'auto'; box.textContent = text.text;
      $('texts').append(box);
    }
    $('text').hidden = !d.texts.length;
    // Text that came from the chat gets its own background here too, whatever it says and however it wraps.
    for (const line of d.details.split('\n')) {
      const row = document.createElement('div');
      row.textContent = line || ' ';
      if (line.startsWith('>')) row.className = 'said';
      $('details').append(row);
    }
    $('waiting').textContent = d.waiting;
    $('more').open = !d.usual;
    $('more').hidden = false;
    ends = Date.now() + d.expires_in * 1000;
    ticking = setInterval(tick, 5000);
    tick();
    if (d.expires_in > 0) buttons(true);
  }).catch(e => { $('says').textContent = 'There is nothing to answer here'; over(); msg(e.unsure ? 'This page can\'t reach your computer.' : PAST[e.state] || e.message, e.unsure ? 'Check that both are online, then open it from the message again.' : '', true); });
  const CAME = {
    done: () => ['Approved.', after || 'It ran without an error. Your assistant gets the result.'],
    failed: () => ['Approved, but it ended with an error.', 'Your assistant can tell you more. Look at what happened before you ask for it again.'],
    refused: () => ['Approved, but it didn\'t run.', 'Voice Broker is being stopped, so it starts nothing.'],
    cancelled: () => ['Approved, but it didn\'t run.', 'It was cancelled before it could start.'],
    running: () => ['Approved.', 'It is running. Your assistant gets the result.'],
    interrupted: () => ['Approved, but it was cut off.', 'Nobody can tell whether it ran. Check before you ask for it again.'],
  };
  const approved = (answer) => {
    // Somebody was faster, perhaps on another device: what was true then may be over by now.
    if (answer.reason === 'already approved') return done('This request is over.', PAST[answer.state] || PAST.approved, 20);
    const [head, more] = (CAME[answer.state] || (() => ['Approved.', 'Your assistant can tell you what comes of it.']))();
    done(head, more, 20, ['failed', 'refused', 'cancelled', 'interrupted'].includes(answer.state));
  };
  const answer = async (what, not) => {
    buttons(false); answered = true;
    try { await what(); clearInterval(ticking); $('left').textContent = ''; }
    catch (e) {
      if (PAST[e.state]) { clearInterval(ticking); over(); return msg('This request is over.', PAST[e.state], !['approved', 'running', 'done'].includes(e.state)); }
      answered = false;
      msg(e.unsure ? 'No answer from your computer.' : not, e.message, true);
      if (Date.now() < ends) buttons(true); else over();
    }
  };
  ok.onclick = () => answer(async () => {
    msg('Sending your answer…');
    if (tapOnly) return approved(await post('/decide', {id, token, decision: 'approve', page: true}));
    const o = (await post('/c/' + id + '/options', {token})).options;
    o.challenge = unb64(o.challenge); (o.allowCredentials || []).forEach(c => c.id = unb64(c.id));
    const a = await ask(navigator.credentials.get({publicKey: o}));
    approved(await post('/c/' + id + '/confirm', {token, page: true, credential: {id: a.id, rawId: b64(a.rawId), type: a.type,
      response: {clientDataJSON: b64(a.response.clientDataJSON), authenticatorData: b64(a.response.authenticatorData),
                 signature: b64(a.response.signature), userHandle: a.response.userHandle ? b64(a.response.userHandle) : null}}}));
  }, 'Not approved.');
  no.onclick = () => answer(async () => {
    await post('/decide', {id, token, decision: 'deny'});
    done('Denied. Nothing ran.', 'Your assistant sees that you said no.', 5);
  }, 'Your no didn\'t get through.');
})();
"""
