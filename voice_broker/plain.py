"""Approval text, one sentence of what will happen and to which session or machine,
a short label that tells two waiting requests apart, and the side effects a person would not
guess. The exact request follows them unchanged; these words only say what it is.

The sentence sits above the fenced text from the voice, where the broker's own words are, so it
never carries that text: a value goes in only when its kind already limits it to plain
characters, and always between quotation marks, which no such value can contain. Of a text
parameter only a leading slash command (and one plain word after it) is used."""

from __future__ import annotations

import re
from typing import Any

from voice_broker.config import RESOLVED, SLASH_WORD, TEMPLATE_FIELD, Action

PLAIN_WORD = re.compile(r"[A-Za-z0-9._:@-]{1,40}")
# a resolved line as it may appear in the sentence: plain characters, no quotation marks
SAFE_LINE = re.compile(r"[A-Za-z0-9 ._/:@+,=~()|-]{1,160}")
OPEN, CLOSE = "\u201c", "\u201d"
SHOWN_BELOW = {RESOLVED: "the target shown below", "target": "the session shown below"}
TEXT_SHOWN_BELOW = "the text shown below"
BARE_KINDS = ("pid", "number", "minutes", "pr", "repo", "digest")   # patterns without blanks


def quote(value: str) -> str:
    return f"{OPEN}{value}{CLOSE}"


def slash_words(text: str) -> str:
    """A slash command at the start of a text, with at most one plain word after it
    ("/model claude-opus-5-5"), or "" if the text does not start with one."""
    words = text.strip().split("\n", 1)[0].split()
    if not words or not SLASH_WORD.fullmatch(words[0]):
        return ""
    head = words[0]
    if len(words) > 1 and PLAIN_WORD.fullmatch(words[1]):
        head += " " + words[1]
    return head


def _field(name: str, action: Action, values: dict[str, str], target: str | None) -> str:
    if name == "target":
        return quote(target) if target else SHOWN_BELOW["target"]
    value = values.get(name, "")
    if name == RESOLVED:
        return quote(value) if SAFE_LINE.fullmatch(value) else SHOWN_BELOW[RESOLVED]
    kind = dict(action.params).get(name)
    if kind == "text":
        words = slash_words(value)
        return quote(words) if words else TEXT_SHOWN_BELOW
    # a checked value: one without blanks by its kind (a number, a repository) reads as itself;
    # any other (a session name, a folder) between quotation marks
    return value if kind in BARE_KINDS else quote(value)


def fill(template: str, action: Action, values: dict[str, str], target: str | None) -> str:
    return TEMPLATE_FIELD.sub(lambda m: _field(m.group(1), action, values, target), template)


def first_sentence(description: str) -> str:
    text = description.strip()
    # not at " (": a bracket can carry what matters most ("... on the VPS (production)")
    for end in (". ", "; "):
        cut = text.find(end)
        if cut > 0:
            text = text[:cut]
    return text.rstrip(".") + "." if text else ""


def notes(action: Action, values: dict[str, str]) -> list[str]:
    """The side effects named for the slash command a text parameter starts with."""
    found = []
    for pname, word, note in action.notes:
        head = slash_words(values.get(pname, "")).split(" ", 1)[0].lower()
        if head == word:
            found.append(note)
    return found


def action_words(action: Action, values: dict[str, str], target: str | None) -> tuple[str, str]:
    """(label, sentence) for a named action."""
    label = fill(action.label, action, values, target) if action.label else (
        f"{action.name} {quote(target)}" if target else action.name)
    says = fill(action.says, action, values, target) if action.says else (
        first_sentence(action.description) or f"Run {action.name}.")
    return label, " ".join([says, *notes(action, values)])


def head(says: str, queue: str = "") -> str:
    """What a notification or the review page shows above the exact request."""
    return says + ("\n" + queue if queue else "") + "\n\n"


def answer_by(seconds: int) -> str:
    many, unit = (seconds, "second") if seconds % 60 else (seconds // 60, "minute")
    return f"Answer within {many} {unit}{'' if many == 1 else 's'}, or nothing happens."


def names_everything(action: Action, target: str | None) -> bool:
    """Whether the action's sentence names every value of the request that isn't free text, and the session that was
    found. Only then can the exact request stand behind "Details". Free text has its own place on the page."""
    named = set(TEMPLATE_FIELD.findall(action.says))
    if not action.says or action.host is not None or "target" in dict(action.params):
        return False                                # {target} is what was found, never a value of that name
    if action.resolve and (target is None or "target" not in named):
        return False
    sessions = [name for name, kind in action.params if kind == "session"]
    # The found session stands for the one that was asked for, if that is the only one there is.
    found = {name for name in sessions if len(sessions) == 1 and "{%s}" % name in action.resolve and "{%s}" % name not in action.argv}
    return all(name in named | found for name, kind in action.params if kind != "text")


def short_queue(waiting: list[dict[str, Any]], mine: str, label_of: Any, limit: int = 2) -> str:
    """For the notification: what else waits, in one short line. The page has all of it (queue_line)."""
    others = [r for r in waiting if r["id"] != mine]
    if not others:
        return ""
    more = f"; and {len(others) - limit} more" if len(others) > limit else ""
    return " Also waiting: " + "; ".join(label_of(r) for r in others[:limit]) + more + "."


def queue_line(sent: str, mine: str, waiting: list[dict[str, Any]], label_of: Any, limit: int = 5) -> str:
    """When it was sent and, if more are waiting, which of them this is and what the others are.
    `waiting` is oldest first and includes this request; `label_of(record)` names a record."""
    if len(waiting) <= 1:
        return f"Sent {sent}."
    ids = [r["id"] for r in waiting]
    number = ids.index(mine) + 1 if mine in ids else len(ids)
    others = [r for r in waiting if r["id"] != mine]
    named = "; ".join(f"{label_of(r)} (sent {r['sent']})" for r in others[:limit])
    more = f"; and {len(others) - limit} more" if len(others) > limit else ""
    return (f"Sent {sent}. {len(waiting)} requests are waiting for you; this is number {number} "
            f"(oldest first). The others: {named}{more}.")
