"""Write a self-contained, offline walkthrough using entirely synthetic data."""
import json
from pathlib import Path
import secrets

import segno

from voice_broker import workflow

UI = Path(__file__).parent / "ui"


def build():
    origin = "https://notify.example.org"
    topic = "voice-sample"
    data = dict(online=False, busy=False, since=None, windows=[], stopped=False, sessions=[], keys=[], recent=[],
                schema=workflow.FIELDS, presets=workflow.PRESETS, prefs=workflow.DEFAULTS,
                revision=0, portable=list(workflow.PORTABLE), platform="darwin", agents=[],
                available=dict(git=True, codex=True, hermes=True), phone=None, workspace="", missing=[], pending=None,
                clients=["# Preview only. Your installation generates a Codex TOML block.",
                         "# Preview only. Your installation generates a Hermes YAML block."],
                port="8790", command="voice-desktop", topic=topic, compose=(UI / "ntfy.yaml").read_text(),
                sample=segno.make_qr(origin + "/" + topic).png_data_uri(scale=5))
    nonce = secrets.token_urlsafe(16)
    csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
           "img-src data:; form-action 'none'; base-uri 'none'")
    html = (UI / "index.html").read_text(encoding="utf-8")
    html = html.replace("<title>", f'<meta http-equiv="Content-Security-Policy" content="{csp}"><title>')
    html = html.replace('<link rel="stylesheet" href="/style.css">',
                        f'<style nonce="{nonce}">' + (UI / "style.css").read_text() + '</style>')
    script = "window.previewData=" + json.dumps(data).replace("<", "\\u003c") + ";\n"
    script += "\n".join((UI / name).read_text(encoding="utf-8").replace('"use strict";\n', "", 1)
                        for name in ("preview.js", "words.js", "picture.js", "app.js"))
    script = '"use strict";\n' + script
    html = html.replace('<script src="/words.js"></script>\n', "").replace('<script src="/picture.js"></script>\n', "")
    return html.replace('<script src="/app.js"></script>', f'<script nonce="{nonce}">' + script + '</script>')


if __name__ == "__main__":
    with Path("voice-broker-preview.html").open("x", encoding="utf-8") as file:
        file.write(build())
