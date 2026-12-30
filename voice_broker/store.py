"""Approval records in SQLite. Every state change is one conditional UPDATE, so a record moves
from pending to approved (or anything else) exactly once, however many decisions arrive."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

PENDING, APPROVED, DENIED, EXPIRED, CANCELLED = "pending", "approved", "denied", "expired", "cancelled"
RUNNING, DONE, FAILED, REFUSED = "running", "done", "failed", "refused"
INTERRUPTED = "interrupted"
IDEMPOTENCY_SECONDS = 600

SCHEMA = """
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  target TEXT NOT NULL,
  command TEXT,
  requester TEXT NOT NULL,
  tier TEXT NOT NULL,
  policy TEXT NOT NULL,
  canonical_hash TEXT NOT NULL,
  token_hash TEXT,
  state TEXT NOT NULL,
  created REAL NOT NULL,
  expires REAL NOT NULL,
  idem_key TEXT,
  result TEXT
);
"""
# Older stores could hold the same key twice; keep it only on the newest record, then index.
MIGRATE_KEYS = """
DROP INDEX IF EXISTS approvals_idem;
UPDATE approvals SET idem_key=NULL WHERE idem_key IS NOT NULL AND rowid NOT IN
  (SELECT MAX(rowid) FROM approvals WHERE idem_key IS NOT NULL GROUP BY idem_key);
CREATE UNIQUE INDEX IF NOT EXISTS approvals_idem_unique ON approvals(idem_key) WHERE idem_key IS NOT NULL;
"""
FIELDS = ("id", "kind", "target", "command", "requester", "tier", "policy", "canonical_hash",
          "token_hash", "state", "created", "expires", "idem_key", "result")


class Store:
    def __init__(self, path: Path | str) -> None:
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)
            self._db.executescript("BEGIN;" + MIGRATE_KEYS + "COMMIT;")

    def close(self):
        with self._lock:
            self._db.close()

    def insert(self, record: dict[str, Any]) -> None:
        cols = ",".join(FIELDS)
        marks = ",".join("?" for _ in FIELDS)
        with self._lock:
            self._db.execute(f"INSERT INTO approvals({cols}) VALUES({marks})", [record.get(f) for f in FIELDS])

    def get(self, approval_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(f"SELECT {','.join(FIELDS)} FROM approvals WHERE id=?", (approval_id,)).fetchone()
        return dict(zip(FIELDS, row)) if row else None

    def by_idem_key(self, key: str, now: float) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                f"SELECT {','.join(FIELDS)} FROM approvals WHERE idem_key=? AND created>?",
                (key, now - IDEMPOTENCY_SECONDS),
            ).fetchone()
        return dict(zip(FIELDS, row)) if row else None

    def release_idem_key(self, key: str, now: float) -> None:
        """Free a key whose window has passed, so it can name a new request."""
        with self._lock:
            self._db.execute(
                "UPDATE approvals SET idem_key=NULL WHERE idem_key=? AND created<=?", (key, now - IDEMPOTENCY_SECONDS)
            )

    def transition(self, approval_id: str, from_state: str, to_state: str, extra_where: str = "", args: tuple = ()) -> bool:
        """Move one record between states; True only for the caller that made the move."""
        with self._lock:
            cur = self._db.execute(
                f"UPDATE approvals SET state=? WHERE id=? AND state=? {extra_where}",
                (to_state, approval_id, from_state, *args),
            )
        return cur.rowcount == 1

    def finish(self, approval_id: str, state: str, result: dict[str, Any]) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE approvals SET state=?, result=? WHERE id=?", (state, json.dumps(result), approval_id)
            )

    def count_pending(self, now: float) -> int:
        with self._lock:
            return self._db.execute(
                "SELECT COUNT(*) FROM approvals WHERE state=? AND expires>?", (PENDING, now)
            ).fetchone()[0]

    def waiting(self, now: float, policy: str | None = None) -> list[dict[str, Any]]:
        """Requests still waiting for the owner and not yet expired, oldest first: kind, target, tier and
        times only, never the command or its text. With `policy`: only those that can still be approved."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id, kind, target, tier, created, expires FROM approvals WHERE state=? AND expires>? "
                "AND policy=coalesce(?,policy) ORDER BY created", (PENDING, now, policy)).fetchall()
        return [dict(zip(("id", "kind", "target", "tier", "created", "expires"), r)) for r in rows]

    def count_pending_by(self, requester: str, now: float) -> int:
        with self._lock:
            return self._db.execute(
                "SELECT COUNT(*) FROM approvals WHERE state=? AND expires>? AND requester=?", (PENDING, now, requester)
            ).fetchone()[0]

    def count_since(self, since: float, tiers: tuple[str, ...]) -> int:
        marks = ",".join("?" for _ in tiers)
        with self._lock:
            return self._db.execute(f"SELECT COUNT(*) FROM approvals WHERE created>? AND tier IN ({marks})",
                                    (since, *tiers)).fetchone()[0]

    def prune(self, before: float, states: tuple[str, ...]) -> int:
        """Delete records in a final state that were created before `before`."""
        marks = ",".join("?" for _ in states)
        with self._lock:
            return self._db.execute(f"DELETE FROM approvals WHERE created<? AND state IN ({marks})",
                                    (before, *states)).rowcount

    def expire_pending(self, now: float) -> int:
        """Settle requests that ran out without anybody looking at them again."""
        with self._lock:
            return self._db.execute("UPDATE approvals SET state=? WHERE state=? AND expires<=?",
                                    (EXPIRED, PENDING, now)).rowcount

    def interrupt_unfinished(self) -> list[str]:
        """At startup: anything approved or running when the broker stopped has an unknown outcome."""
        with self._lock:
            rows = self._db.execute("SELECT id FROM approvals WHERE state IN (?,?)", (APPROVED, RUNNING)).fetchall()
            self._db.execute(
                "UPDATE approvals SET state=?, result=? WHERE state IN (?,?)",
                (INTERRUPTED, json.dumps({"reason": "the broker stopped while this was running"}), APPROVED, RUNNING),
            )
        return [r[0] for r in rows]

    def by_any_key(self, key: str) -> dict[str, Any] | None:
        """A record by its id, or by the idempotency key the caller chose."""
        found = self.get(key)
        if found:
            return found
        with self._lock:
            row = self._db.execute(f"SELECT {','.join(FIELDS)} FROM approvals WHERE idem_key=?", (key,)).fetchone()
        return dict(zip(FIELDS, row)) if row else None

    def cancel_outdated(self, policy: str) -> int:
        """Requests that wait although the settings they were made under are gone."""
        with self._lock:
            return self._db.execute("UPDATE approvals SET state=? WHERE state=? AND policy<>?",
                                    (CANCELLED, PENDING, policy)).rowcount

    def cancel_pending(self) -> int:
        with self._lock:
            return self._db.execute("UPDATE approvals SET state=? WHERE state=?", (CANCELLED, PENDING)).rowcount
