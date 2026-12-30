"""Approval requests to the owner's phone through ntfy, with Approve and Deny buttons that POST the
single-use token straight to the broker. The text shows the exact action; anything too long to
show whole is refused before it gets here."""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Any, Protocol

from voice_broker import plain

NTFY_TIMEOUT_SECONDS = 10
HIGH_PRIORITY = 4
DEFAULT_PRIORITY = 3
LOW_PRIORITY = 2  # ntfy: no sound and no vibration
# ntfy's highest: on Android its own notification channel ("Max priority"), which a phone
# can let through Do Not Disturb. Only the escalation of waiting approvals uses it.
URGENT_PRIORITY = 5
# ntfy takes 4096 bytes of message text. A request with a page shows its start in the
# notification and all of it on the page; one that is approved from the notification itself must
# fit whole or is not sent at all.
MAX_MESSAGE_BYTES = 3500
MAX_SENTENCE_BYTES = 1000  # of the plain words, in a message that only leads to the page
CUT_NOTE = "\n[... cut here; open it to read all of it]"
CUT_NOTICE = "\n[... shortened. The parameters of the request are in the audit file.]"  # it has no page to open


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        # A redirect could carry the publisher credential to a different host.
        return None


class TooLongToShow(ValueError):
    """A request whose details cannot be shown whole where the owner approves it."""


class Notifier(Protocol):
    def send(self, approval: dict[str, Any], token: str, details: str, review: str = "",
             label: str = "", says: str = "", queue: str = "") -> str | None: ...

    def notice(self, title: str, text: str, priority: int = DEFAULT_PRIORITY) -> None: ...

    def window_notice(self, title: str, text: str, window_id: str, stop_token: str,
                      priority: int = LOW_PRIORITY) -> None: ...


class NtfyNotifier:
    def __init__(self, url: str, topic: str, token_file: Path, approval_url: str, passkey_url: str = "",
                 request_priority: int = HIGH_PRIORITY) -> None:
        self.url, self.topic, self.token_file, self.approval_url = url, topic, token_file, approval_url
        self.passkey_url, self.request_priority = passkey_url, request_priority

    def send(self, approval: dict[str, Any], token: str, details: str, review: str = "",
             label: str = "", says: str = "", queue: str = "") -> str:
        """Sends it, and answers the title the phone shows, for the caller to repeat."""
        payload = message(self.topic, self.approval_url, approval, token, details, self.passkey_url, review,
                          label, says, queue, self.request_priority)
        self._post(payload)
        return payload["title"]

    def notice(self, title: str, text: str, priority: int = DEFAULT_PRIORITY) -> None:
        """Something the owner should know about; nothing to approve. It buzzes unless the caller is sure
        it needs nothing from him and passes LOW_PRIORITY."""
        self._post({"topic": self.topic, "title": title, "message": text, "priority": priority})

    def urgent(self, title: str, text: str) -> None:
        """Approvals still waiting: loud, through do not disturb, and with no button. Approving
        stays where it was (the request's own notification and page)."""
        self._post({"topic": self.topic, "title": title, "message": text, "priority": URGENT_PRIORITY,
                    "tags": ["rotating_light"]})

    def nudge(self, title: str, text: str, priority: int) -> None:
        """An approval still waiting: a fresh notification each time, so the phone buzzes again.
        No button, like the escalation: approving stays in the request's own notification."""
        self._post({"topic": self.topic, "title": title, "message": text, "priority": priority, "tags": ["bell"]})

    def window_notice(self, title: str, text: str, window_id: str, stop_token: str,
                      priority: int = LOW_PRIORITY) -> None:
        """Something that just ran inside a window the owner opened, with the button that closes the window."""
        if len(text.encode()) > MAX_MESSAGE_BYTES:
            text = text.encode()[:MAX_MESSAGE_BYTES - len(CUT_NOTICE.encode())].decode(errors="ignore") + CUT_NOTICE
        stop = _button("Stop the window", "stop", self.approval_url, window_id, stop_token)
        # Silent by default (its own setting, ntfy.in_window_priority):
        # a record of what the voice did and a way to stop it, not a question. It goes out before
        # the command starts, but nothing waits for the phone to show it.
        self._post({"topic": self.topic, "title": title, "message": text, "priority": priority,
                    "actions": [stop]})

    def _post(self, payload: dict[str, Any]) -> None:
        req = urllib.request.Request(self.url, data=json.dumps(payload).encode(), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {self.token_file.read_text().strip()}")
        with urllib.request.build_opener(_NoRedirect).open(req, timeout=NTFY_TIMEOUT_SECONDS) as resp:  # noqa: S310 (fixed URL from config)
            if resp.status >= 300:
                raise OSError(f"ntfy answered {resp.status}")


def send_link(notifier: "NtfyNotifier", title: str, text: str, label: str, url: str) -> None:
    body = json.dumps({"topic": notifier.topic, "title": title, "message": text, "priority": HIGH_PRIORITY,
                       "actions": [{"action": "view", "label": label, "url": url, "clear": True}]}).encode()
    req = urllib.request.Request(notifier.url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {notifier.token_file.read_text().strip()}")
    with urllib.request.build_opener(_NoRedirect).open(req, timeout=NTFY_TIMEOUT_SECONDS) as resp:  # noqa: S310 (fixed URL from config)
        if resp.status >= 300:
            raise OSError(f"ntfy answered {resp.status}")


REVIEW_NOTE = "Open it to read all of it. Approve is on that page.\n\n"


def fitting_head(says: str, queue: str, details: str, page_only: bool = False) -> str:
    """The plain words above the exact request, as many as fit with it whole: the sentence and the
    queue line, else the sentence alone, else none. Only the request itself must be shown, so the
    words never make a request too long to show. With `page_only` nothing is approved here and the page
    shows all of it, so the words stay and what follows them is cut."""
    if page_only:
        if len(says.encode()) > MAX_SENTENCE_BYTES:     # the time below it has to stay in view
            says = says.encode()[:MAX_SENTENCE_BYTES].decode(errors="ignore") + " [...]"
        return plain.head(says, queue) if says else ""
    for head in (plain.head(says, queue), plain.head(says)):
        if says and len((head + details).encode()) <= MAX_MESSAGE_BYTES:
            return head
    return plain.head(says, queue) if says and len(details.encode()) > MAX_MESSAGE_BYTES else ""


def message(topic: str, approval_url: str, approval: dict[str, Any], token: str, details: str,
            passkey_url: str = "", review: Any = "", label: str = "", says: str = "",
            queue: str = "", priority: int = HIGH_PRIORITY) -> dict[str, Any]:
    """`says` and `queue` (plain.py) go above the exact request: what will happen, in one sentence,
    and which of several waiting requests this is. `label` names it in the title; without one, the
    title names the action as before."""
    extra = []
    review = "page" if review is True else (review or "")
    name = label or f"{approval['kind']} {approval['target']}"
    head = fitting_head(says, queue, details, approval["tier"] == "C" or review == "page")
    exact, details = details, head + details
    page = {"action": "view", "label": "Read and approve",
            "url": f"{passkey_url or approval_url}/b/{approval['id']}#{token}", "clear": True}
    if review == "either" and approval["tier"] == "B" and len(details.encode()) <= MAX_MESSAGE_BYTES:
        # a request with text can be approved right here, and the
        # page stays as the second way. Only what fits a notification at all gets the button.
        approve = _button("Approve", "approve", approval_url, approval["id"], token)
        extra = [page]
        title = f"Approve? {name}"
    elif review and approval["tier"] == "B":
        # No Approve button here: the notification may show only the start of the text. The page
        # shows all of it (served over the same private address as the fingerprint page).
        approve = page
        title = f"Read and approve: {name}"
        details = head + REVIEW_NOTE + exact
    elif approval["tier"] == "C":
        # The token sits in the URL fragment, which the browser never sends; the page posts it.
        approve = {"action": "view", "label": "Approve with fingerprint",
                   "url": f"{passkey_url}/c/{approval['id']}#{token}", "clear": True}
        title = f"Fingerprint needed: {name}"
    else:
        approve = _button("Approve", "approve", approval_url, approval["id"], token)
        title = f"Approve? {name}" if label else f"Approve? {name} (tier {approval['tier']})"
    if len(details.encode()) > MAX_MESSAGE_BYTES:
        if approve["action"] != "view":
            raise TooLongToShow("the request is too long to show whole in a notification")
        room = MAX_MESSAGE_BYTES - len(CUT_NOTE.encode())
        details = details.encode()[:room].decode(errors="ignore") + CUT_NOTE
    return {
        "topic": topic,
        "title": title,
        "message": details,
        "priority": priority,
        "tags": ["warning"],
        "actions": [approve, *extra, _button("Deny", "deny", approval_url, approval["id"], token)],
    }


def _button(label: str, decision: str, approval_url: str, approval_id: str, token: str) -> dict[str, Any]:
    return {
        "action": "http",
        "label": label,
        "url": f"{approval_url}/decide",
        "method": "POST",
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps({"id": approval_id, "token": token, "decision": decision}),
        "clear": True,
    }
