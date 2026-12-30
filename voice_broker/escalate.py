"""Approvals left waiting unseen block work. When requests have waited
`after_minutes` (3, then 7 by default), one summary alert goes out again: on ntfy at its top
priority, which a phone can let through silent mode and do not disturb.

- One alert per batch, never one per request: an alert lists every request still waiting, and
  each one listed counts as announced for that alert's threshold (but at most one threshold past
  what it has reached itself), so a request that came a minute after another does not set off
  alerts of its own a minute later. A request is announced at most once per threshold.
- A request that was answered or expired is not waiting, so it sets off nothing. Neither does one
  about to expire.
- Nothing goes out in quiet hours or while the kill switch is on. A request still waiting when the
  quiet hours end gets one alert, not one for each threshold it passed meanwhile.
- The alert has no buttons and no links. It changes nothing about a request: approving stays in
  the request's own notification or page, at the request's own tier.
- Only kind, target name, tier and times are sent, never a command or text from the voice.

Repeat nudges (settings in [nudge]): while a request waits, a fresh ntfy
notification goes out every `every_minutes` (1), at `priority` (5), so the phone alerts
again; each request is in at most `max_count` (5) of them. They follow the same rules: nothing for an answered, expired or nearly expired
request, nothing in quiet hours or with the kill switch on, no buttons.

- Counted by what really went out: a minute held back (quiet hours, kill switch, a late tick) is
  not spent, and the nudges resume when it is over. A send ntfy refused is tried again an
  interval later and is not counted either. An alert counts as one of the nudges of every
  request it lists, and a request's next nudge comes a full interval after its last one.
- With `combine_waiting` (on), one nudge lists every request due, and nothing goes to ntfy more
  than once an interval: an alert that falls due right after a nudge waits for the next minute,
  unless that wait would take a request past the point where it is no longer announced.
  Off, each request gets its own nudges at its own pace.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from typing import Any

from voice_broker import plain
from voice_broker import store as st
from voice_broker.audit import Audit
from voice_broker.config import Config, Escalation, Nudge

TICK_SECONDS = 15.0
MIN_LEFT_SECONDS = 45            # a request about to expire is not worth waking the owner for
MAX_LISTED = 10
MAX_NAME_CHARS = 64
MAX_TEXT_BYTES = 3500           # ntfy takes 4096 bytes of message text
FAILURE_LOG_EVERY_SECONDS = 600  # a failure that keeps coming back is logged once per 10 minutes
# In a name only these characters pass, anything else becomes "?".
NOT_PLAIN = re.compile(r"[^A-Za-z0-9._-]")
HOW = {"B": "tap", "C": "fingerprint"}
FOOTER = "Approve or deny it in its own notification or page; this alert has no buttons."
# Ticks come every 15 s, give or take: a nudge due on the minute is not held to the next tick for
# a fraction of a second.
NUDGE_SLACK_SECONDS = 1.0


class Escalator:
    def __init__(self, load_config: Callable[[], Config], store: st.Store, notifier: Any,
                 audit: Audit, stop_flag: Any, clock: Callable[[], float] = time.time,
                 local_minutes: Callable[[float], int] | None = None,
                 drop_outdated: Callable[[], None] | None = None) -> None:
        self.drop_outdated = drop_outdated
        self.load_config, self.store, self.notifier = load_config, store, notifier
        self.audit, self.stop_flag, self.clock = audit, stop_flag, clock
        self.local_minutes = local_minutes or _local_minutes
        self._announced: dict[str, int] = {}   # request id -> how many thresholds it was announced for
        # What really went out, never what was due: a minute held back by quiet hours, the kill
        # switch or a late tick is not spent. A request counts each nudge or alert it was in.
        self._pings: dict[str, int] = {}         # request id -> nudges and alerts it was in
        self._last_ping: dict[str, float] = {}   # request id -> when it was last in one
        self._last_any: float | None = None      # when the last nudge or alert went to ntfy
        # request id -> the alert stage held behind a nudge; a hold is for that stage only
        self._held: dict[str, int] = {}

    def run_forever(self, stop: threading.Event) -> None:
        failing: tuple[str, float] | None = None     # the error that keeps coming back, and when it was logged
        while not stop.wait(TICK_SECONDS):
            try:
                self.tick()
                failing = None
            except Exception as exc:  # noqa: BLE001 (the loop must outlive one bad tick)
                error, now = type(exc).__name__, time.monotonic()
                if failing is None or failing[0] != error or now - failing[1] >= FAILURE_LOG_EVERY_SECONDS:
                    self._audit("escalation_failed", error=error)
                    failing = (error, now)

    def tick(self) -> dict[str, Any] | None:
        """Send one alert, or else the nudges, that are due; answer what was sent (for tests and
        the audit)."""
        if self.drop_outdated is not None:
            self.drop_outdated()
        cfg = self.load_config()
        now = self.clock()
        waiting = self.store.waiting(now, cfg.policy_version)
        ids = {r["id"] for r in waiting}
        self._announced = {k: v for k, v in self._announced.items() if k in ids}
        self._pings = {k: v for k, v in self._pings.items() if k in ids}
        self._last_ping = {k: v for k, v in self._last_ping.items() if k in ids}
        # A hold lasts while the stage it was for is the one due and not yet announced: gone,
        # answered, thresholds changed or turned off, it is dropped, on every tick (quiet hours
        # and the kill switch included).
        stage_now = {r["id"]: _reached(cfg.escalation, now - r["created"]) for r in waiting}
        self._held = {k: v for k, v in self._held.items()
                      if stage_now.get(k) == v and v > self._announced.get(k, 0)}
        if not waiting or self.stop_flag.exists() or self._quiet(cfg.escalation, now):
            return None
        alert = self._escalate(cfg, waiting, now)
        if alert is not None:
            # the alert is this minute's nudge for all it lists (if ntfy took it)
            self._pinged(waiting, now, delivered=alert["ntfy"])
            return alert
        return self._nudge(cfg, waiting, now)

    def _escalate(self, cfg: Config, waiting: list[dict[str, Any]], now: float) -> dict[str, Any] | None:
        esc = cfg.escalation
        if not esc.after_minutes:
            return None
        reached = {r["id"]: _reached(esc, now - r["created"]) for r in waiting}
        # A held alert still goes out with under 45 s left: holding it must not lose it.
        due = [r for r in waiting
               if reached[r["id"]] > self._announced.get(r["id"], 0)
               and (r["expires"] - now >= MIN_LEFT_SECONDS or r["id"] in self._held)]
        if not due:
            return None
        nd = cfg.nudge
        if nd.enabled and nd.combine_waiting and self._too_soon(nd, now):
            # One buzz a minute: a nudge just went, so the alert waits for the next minute, unless
            # a request it is for would have under 45 s left by the first tick after the wait.
            free_at = self._last_any + nd.every_minutes * 60 - NUDGE_SLACK_SECONDS  # type: ignore[operator]
            if all(r["expires"] - (free_at + TICK_SECONDS) >= MIN_LEFT_SECONDS for r in due):
                self._held.update({r["id"]: reached[r["id"]] for r in due})
                return None
        if self.load_config().policy_version != cfg.policy_version:
            return None                             # nobody can approve these any more
        stage = max(reached[r["id"]] for r in due)
        for r in waiting:
            # Listed now, so it counts as announced, as far as this alert's stage goes, but never
            # more than one step past what it has reached itself: a request that came just before
            # a 7-minute alert still gets its own at 7 minutes, one that came a minute after the
            # first request is done with the first one.
            own = self._announced.get(r["id"], 0)
            self._announced[r["id"]] = max(own, min(stage, reached[r["id"]] + 1))
        # the last reminder: nothing listed will be announced again (those about to expire won't be)
        last = all(self._announced[r["id"]] >= len(esc.after_minutes) or r["expires"] - now < MIN_LEFT_SECONDS
                   for r in waiting)
        title, text = summary(waiting, now, last, cfg)
        sent = {"ntfy": self._ntfy(title, text)}
        for r in waiting:                           # the alert covers every request it lists
            self._held.pop(r["id"], None)
        self._audit("escalated", count=len(waiting), ids=[r["id"] for r in waiting], due=[r["id"] for r in due], **sent)
        return {"kind": "alert", "title": title, "text": text, **sent}

    def _nudge(self, cfg: Config, waiting: list[dict[str, Any]], now: float) -> dict[str, Any] | None:
        nd = cfg.nudge
        if not nd.enabled:
            return None
        every = nd.every_minutes * 60 - NUDGE_SLACK_SECONDS
        due = [r for r in waiting
               if self._pings.get(r["id"], 0) < nd.max_count
               and now - self._last_ping.get(r["id"], r["created"]) >= every
               and r["expires"] - now >= MIN_LEFT_SECONDS]
        if not due:
            return None
        if nd.combine_waiting:
            if self._too_soon(nd, now):
                return None
            groups = [due]                      # one nudge for everything due this minute
        else:
            groups = [[r] for r in due]         # each request at its own pace
        sent = []
        for listed in groups:
            listed = self._still_due(cfg, listed)   # an earlier send took time: look again
            if not listed:
                continue
            at = self.clock()
            title, text = summary(listed, at, False, cfg)
            ok = self._send_nudge(title, text, nd.priority)
            self._pinged(listed, at, delivered=ok)
            self._audit("nudged", count=len(listed), ids=[r["id"] for r in listed], priority=nd.priority, ntfy=ok)
            sent.append({"title": title, "text": text, "ntfy": ok})
        return {"kind": "nudge", "nudges": sent} if sent else None

    def _too_soon(self, nd: Nudge, now: float) -> bool:
        return self._last_any is not None and now - self._last_any < nd.every_minutes * 60 - NUDGE_SLACK_SECONDS

    def _still_due(self, cfg: Config, listed: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Those of `listed` still waiting, with time left, outside quiet hours and with the kill
        switch off, as of now."""
        now = self.clock()
        if self.stop_flag.exists() or self._quiet(cfg.escalation, now):
            return []
        current = {r["id"] for r in self.store.waiting(now, self.load_config().policy_version)}
        return [r for r in listed if r["id"] in current and r["expires"] - now >= MIN_LEFT_SECONDS]

    def _pinged(self, listed: list[dict[str, Any]], at: float, delivered: bool) -> None:
        """A nudge or alert was tried: the next try waits an interval either way, but only one
        ntfy took counts against max_count."""
        for r in listed:
            if delivered:
                self._pings[r["id"]] = self._pings.get(r["id"], 0) + 1
            self._last_ping[r["id"]] = at
        self._last_any = at

    def _send_nudge(self, title: str, text: str, priority: int) -> bool:
        try:
            self.notifier.nudge(title, text, priority)
            return True
        except Exception as exc:  # noqa: BLE001 (the next one still comes)
            self._audit("notify_failed", about="nudge", error=type(exc).__name__)
            return False

    def _quiet(self, esc: Escalation, now: float) -> bool:
        if esc.quiet is None:
            return False
        start, end = esc.quiet
        minute = self.local_minutes(now)
        return start <= minute < end if start < end else (minute >= start or minute < end)

    def _ntfy(self, title: str, text: str) -> bool:
        try:
            self.notifier.urgent(title, text)
            return True
        except Exception as exc:  # noqa: BLE001 (the nudges still come)
            self._audit("notify_failed", about="escalation", error=type(exc).__name__)
            return False

    def _audit(self, event: str, **fields: Any) -> None:
        try:
            self.audit.write(event, **fields)
        except Exception:  # noqa: BLE001,S110 (an alert must not fail for want of a log line)
            pass


def _reached(esc: Escalation, waited: float) -> int:
    return sum(1 for m in esc.after_minutes if waited >= m * 60)


def _local_minutes(now: float) -> int:
    t = time.localtime(now)
    return t.tm_hour * 60 + t.tm_min


def _name(record: dict[str, Any], cfg: Config | None) -> str:
    """The broker's own words for it, never text from the chat: the first sentence of the description, for an
    action whose settings have plain words, else its kind and name in plain characters, with no ":" after them."""
    action = cfg.actions.get(record["target"]) if cfg and record["kind"] == "action" else None
    said = plain.first_sentence(action.description).rstrip(".") if action and action.says else ""
    return said if 0 < len(said) <= MAX_NAME_CHARS and said.isprintable() else f"{_plain(record['kind'])} {_plain(record['target'])}"


def summary(waiting: list[dict[str, Any]], now: float, last: bool, cfg: Config | None = None) -> tuple[str, str]:
    n = len(waiting)
    title = f"{n} approval{'s' if n != 1 else ''} waiting for you" + (" (last reminder)" if last else "")
    lines = []
    for r in waiting[:MAX_LISTED]:
        name = _name(r, cfg)
        waited = int((now - r["created"]) // 60)
        left = max(0, int((r["expires"] - now) // 60))
        lines.append(f"- {name}, {HOW.get(r['tier'], _plain(r['tier']))}, waiting {waited} min, {left} min left")
    if n > MAX_LISTED:
        lines.append(f"- and {n - MAX_LISTED} more")
    while lines and len(("\n".join(lines) + "\n\n" + FOOTER).encode()) > MAX_TEXT_BYTES:
        lines = lines[:-2]                                  # cut the list, and say how many are not shown
        lines.append(f"- and {n - len(lines)} more")
    return title, "\n".join(lines) + "\n\n" + FOOTER


def _plain(name: Any) -> str:
    return NOT_PLAIN.sub("?", str(name))[:MAX_NAME_CHARS]
