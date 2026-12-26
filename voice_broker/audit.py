"""Append-only audit log, one JSON object per line, flushed to disk before the broker answers."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, TextIO

LOG_MODE = 0o600
# The journal copy carries who, what kind and what came of it, never the words: a free command or
# a task text can hold private content, and the journal is read and kept more widely than the
# broker's own file. The canonical hash ties a journal line to the full line in the file.
JOURNAL_FIELDS = ("at", "event", "id", "kind", "target", "tier", "requester", "canonical_hash", "via", "source",
                  "exit_code", "seconds", "error", "count", "credential", "where", "about")
JOURNAL_IDENTIFIER = "voice-broker-audit"
MAX_LOG_BYTES = 10 * 1024 * 1024
KEEP_ROTATED = 5


class Audit:
    """`mirror` (the broker's stderr, which systemd puts in the journal) gets a copy of every line:
    the file belongs to the broker and could be rewritten by it, the journal cannot."""

    def __init__(self, path: Path, mirror: TextIO | None = None) -> None:
        self.path = path
        self.mirror = mirror
        self._lock = threading.Lock()

    def write(self, event: str, **fields: Any) -> None:
        line = json.dumps({"at": round(time.time(), 3), "event": event, **fields}, sort_keys=True) + "\n"
        with self._lock:
            self._rotate_if_full()
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, LOG_MODE)
            try:
                os.write(fd, line.encode())
                os.fsync(fd)
            finally:
                os.close(fd)
            if self.mirror is not None:
                record = json.loads(line)
                short = json.dumps({k: record[k] for k in JOURNAL_FIELDS if k in record}, sort_keys=True)
                try:
                    self.mirror.write("audit " + short + "\n")
                    self.mirror.flush()
                except (OSError, ValueError):
                    pass  # the file above is the record; a closed journal must not stop the broker

    def _rotate_if_full(self) -> None:
        try:
            if self.path.stat().st_size < MAX_LOG_BYTES:
                return
        except FileNotFoundError:
            return
        for n in range(KEEP_ROTATED - 1, 0, -1):
            older = self.path.with_name(f"{self.path.name}.{n}")
            if older.exists():
                older.replace(self.path.with_name(f"{self.path.name}.{n + 1}"))
        self.path.replace(self.path.with_name(f"{self.path.name}.1"))


class SyslogMirror:
    """A journal copy for the command-line tools (voice-passkey), which have no service's stderr:
    lines go to the system log under JOURNAL_IDENTIFIER (journalctl -t voice-broker-audit)."""

    def write(self, text: str) -> None:
        import syslog

        syslog.openlog(JOURNAL_IDENTIFIER, 0, syslog.LOG_AUTH)
        syslog.syslog(syslog.LOG_NOTICE, text.rstrip("\n"))

    def flush(self) -> None:
        """Each line is sent as it is written."""
