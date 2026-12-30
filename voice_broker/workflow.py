"""Portable, typed preferences. Only a fixed vocabulary crosses the profile boundary."""
import json
import os
import re
import secrets

from voice_broker.problems import Problem, Said, UNCHANGED

FORMAT = "voice-broker/workflow/v1"
# First item is the default. No user-authored strings, paths or executable settings.
PORTABLE = {
    "appearance": ["system", "light", "dark"],
    "clock": ["local", "UTC"],
    "preferred": ["ask", "codex", "hermes"],
    "speech": ["brief", "detailed"],
    "readback": [True, False],
    "clarify": [True, False],
    "continueChat": [True, False],
    "progress": ["milestones", "completion", "frequent"],
    "window": [60, 10, 15, 30, 90, 120],
    "renew": ["ask", "stop"],
    "combine": [True, False],
    "cadence": [1, 2, 3, 5, 10],
    "reminders": [2, 1, 3, 5],
    "priority": [2, 1, 3, 4],
}
# What an action needs: nothing, a tap, or a tap and the passkey. The first is how it starts out.
ASKS, FREE = ["tap", "nothing", "passkey"], ["nothing", "tap", "passkey"]
LEVELS = {
    "levelStart": ASKS, "levelMessage": ASKS, "levelInterrupt": ASKS, "levelEnd": ASKS,
    "levelRead": FREE, "levelList": FREE,
    "levelWindow": ["tap", "passkey"],      # a window for nothing would make every other level nothing
}
COVERED = ("levelStart", "levelMessage", "levelEnd")     # what a window can stand for, as far as it takes a tap
LATER = {
    **LEVELS,
    "waiting": [3, 1, 2, 5, 10],
    "windowSteps": [60, 10, 20, 30, 120],
    "askLoud": [4, 1, 2, 3, 5],
    "remindLoud": [5, 1, 2, 3, 4],
}
LOCAL = {
    "ceiling": [120, 0, 10, 15, 30, 60, 90],
    "expiry": [2, 1, 3, 5, 10],
    "limit": [30, 5, 10, 20, 60],
    "namesOnly": [False, True],
    "quiet": "",
    "nudge": [True, False],
    "retention": [30, 7, 14, 1],
    "history": ["retain", "clear-on-end"],
    "memory": ["off", "ask", "openviking"],
    "events": ["off", "failures", "all"],
    "codex": [True, False], "hermes": [True, False],
    "codexModel": "", "hermesModel": "", "effort": ["default", "low", "medium", "high"],
    "note": "",
    **LATER,        # settings files from before these are read with the first choice of each
}
PRESETS = {
    "Guided": dict(window=15, speech="detailed", progress="frequent", readback=True, clarify=True),
    "Balanced": dict(window=60, speech="brief", progress="milestones", readback=True, clarify=True),
    "Advanced": dict(window=90, speech="brief", progress="completion", readback=False, clarify=True),
}
FIELDS = {**PORTABLE, **LOCAL}
DEFAULTS = {k: v[0] if isinstance(v, list) else v for k, v in FIELDS.items()}


MODEL = ("This model name can't be used.", "Use letters, digits, dots, dashes or underscores, without spaces.")
WRONG = {
    "quiet": ("Quiet hours need a beginning and an end that differ.", "Fill in both times, or empty both."),
    "note": ("This text is too long, or contains characters that can't be passed on.", "Use up to 500 normal characters."),
    "codexModel": MODEL, "hermesModel": MODEL,
}


def validate(values, schema=FIELDS):
    if not isinstance(values, dict) or set(values) != set(schema):
        raise Problem("These settings are incomplete, or contain something this version doesn't know.",
                      "Save them to a file again with the same version of Voice Broker.", field="file", kept=UNCHANGED)
    for name, options in schema.items():
        value = values[name]
        if isinstance(options, list):
            valid = type(value) is type(options[0]) and value in options
        elif not isinstance(value, str):
            valid = False
        elif name == "quiet":
            valid = not value or (re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]-(?:[01][0-9]|2[0-3]):[0-5][0-9]", value)
                                  and value[:5] != value[-5:])
        elif name == "note":
            valid = len(value) <= 500 and value.replace("\n", "").isprintable()
        else:
            valid = not value or re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,80}", value)
        if not valid:
            raise Problem(*WRONG.get(name, ("One of these settings has a value that doesn't exist.", "Choose one from the list.")),
                          field=name, detail="value of " + name, kept=UNCHANGED)
    return dict(values)


def unique(pairs):
    if len(pairs) != len(dict(pairs)):
        raise Said("Duplicate JSON fields are not allowed")
    return dict(pairs)


def load(root):
    path = root / "workflow.json"
    if not path.exists():
        return DEFAULTS.copy()
    saved = json.loads(path.read_bytes(), object_pairs_hook=unique)
    return validate({**{k: DEFAULTS[k] for k in LATER}, **saved} if isinstance(saved, dict) else saved)


def save_private(path, data):
    temporary = path.with_name("." + secrets.token_hex(16) + ".tmp")
    fd = os.open(temporary, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def export(values):
    clean = validate(values)
    return {"format": FORMAT, "preferences": {k: clean[k] for k in PORTABLE}}


def preview(text, current):
    if not isinstance(text, str) or len(text.encode()) > 8192:
        raise Problem("This file is too big to be Voice Broker settings.", "Choose the file that Voice Broker saved.", field="file", kept=UNCHANGED)
    try:
        doc = json.loads(text, object_pairs_hook=unique)
    except ValueError:
        raise Problem("This file can't be read.", "Choose the file that Voice Broker saved.", field="file", kept=UNCHANGED) from None
    if not isinstance(doc, dict) or set(doc) != {"format", "preferences"} or doc["format"] != FORMAT:
        raise Problem("This isn't a Voice Broker settings file.", "Choose the file that Voice Broker saved.", field="file", kept=UNCHANGED)
    return validate({**current, **validate(doc["preferences"], PORTABLE)})


def instructions(values, agents=("codex", "hermes")):
    """`agents`: the connected ones. A window needs one that is switched on."""
    v = validate(values)
    minutes = min(v["ceiling"], v["window"]) if any(v[k] == "tap" for k in COVERED) and any(v[a] for a in agents) else 0
    lines = [
        f'Use {v["speech"]} spoken answers. Report progress at {v["progress"]} intervals.',
        f'Prefer {v["preferred"]} if available and authorized.' if v["preferred"] != "ask" else
        "Ask which agent to use if the user has not specified one.",
        (f'Offer a named window of {minutes} minutes. ' +
         ("Ask before renewing expired windows." if v["renew"] == "ask" else "Stop steering on expiry."))
        if minutes else "Windows disabled. Request each eligible action separately.",
        "Read back intended changes first." if v["readback"] else "",
        "Clarify ambiguous voice commands." if v["clarify"] else "",
        "Monitor outstanding work in text after a voice call if the client remains active."
        if v["continueChat"] else "Pause at the end of the call.",
        {"off": "Do not use external memory for bridge tasks.",
         "ask": "Ask before using any external memory connector.",
         "openviking": "When authorized, use an existing OpenViking connector for relevant context."}[v["memory"]],
    ]
    if v["note"]:
        lines += ["Local owner preference, subject to all tool and approval limits:", v["note"]]
    return "\n".join(filter(None, lines))
