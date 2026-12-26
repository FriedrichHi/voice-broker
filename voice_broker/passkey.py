"""Phone passkeys for tier C: enrolment through a one-time link, and assertions that count
for exactly one approval. Mirrors claude-voice's reviewed passkey code (user verification required,
origin and RP ID pinned, single-use challenges bound to a purpose, signature counter kept)."""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import webauthn
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

CHALLENGE_SECONDS = 120
ENROL_SECONDS = 900
USER_ID = b"voice-broker-owner"
SCHEMA = """
CREATE TABLE IF NOT EXISTS passkeys(id TEXT PRIMARY KEY, public_key BLOB NOT NULL, sign_count INTEGER NOT NULL,
                                    created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS enrolments(token_hash TEXT PRIMARY KEY, expires REAL NOT NULL, challenge TEXT,
                                      used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS challenges(challenge TEXT PRIMARY KEY, purpose TEXT NOT NULL, expires REAL NOT NULL);
"""


class PasskeyError(ValueError):
    """A passkey step that didn't check out; the message is safe to show the owner."""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Passkeys:
    def __init__(self, path: Path | str, rp_id: str, origin: str, clock: Callable[[], float] = time.time) -> None:
        self.rp_id, self.origin, self.clock = rp_id, origin, clock
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)

    # -- enrolment: a one-time link made on the server, opened on the phone ------------

    def new_enrolment(self) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._db.execute("INSERT INTO enrolments(token_hash, expires) VALUES(?,?)",
                             (_hash(token), self.clock() + ENROL_SECONDS))
        return token

    def _open_enrolment(self, token: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT expires, challenge, used FROM enrolments WHERE token_hash=?",
                                   (_hash(token),)).fetchone()
        if row is None or row[2] or self.clock() > row[0]:
            raise PasskeyError("This enrolment link is used or expired; make a new one with voice-passkey.")
        return row[1]

    def enrolment_options(self, token: str) -> dict[str, Any]:
        self._open_enrolment(token)
        options = webauthn.generate_registration_options(
            rp_id=self.rp_id,
            rp_name="voice-broker",
            user_name="owner",
            user_id=USER_ID,
            user_display_name="Device owner (voice approvals)",
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.PREFERRED,
                user_verification=UserVerificationRequirement.REQUIRED,
            ),
            exclude_credentials=self._descriptors(),
        )
        with self._lock:
            self._db.execute("UPDATE enrolments SET challenge=? WHERE token_hash=?",
                             (bytes_to_base64url(options.challenge), _hash(token)))
        return dict(json.loads(webauthn.options_to_json(options)))

    def enrol(self, token: str, credential: dict[str, Any], only_if_first: bool = False) -> str:
        """Adds the passkey this response registers; returns its id. With `only_if_first` the key
        is added only if no passkey exists at the moment of adding (checked with the insert, so two
        enrolments at once cannot both be "the first")."""
        challenge = self._open_enrolment(token)
        if not challenge:
            raise PasskeyError("Ask for the enrolment options first.")
        try:
            done = webauthn.verify_registration_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(challenge),
                expected_rp_id=self.rp_id,
                expected_origin=self.origin,
                require_user_verification=True,
            )
        except Exception as exc:  # the library raises several kinds for a bad response
            raise PasskeyError(f"The passkey couldn't be added ({type(exc).__name__}).") from None
        with self._lock:
            if only_if_first and self._db.execute("SELECT COUNT(*) FROM passkeys").fetchone()[0]:
                raise PasskeyError("A passkey was added in the meantime; adding a further one needs a "
                                   "confirmation with it. Make a new link with voice-passkey.")
            moved = self._db.execute("UPDATE enrolments SET used=1 WHERE token_hash=? AND used=0",
                                     (_hash(token),)).rowcount
            if moved != 1:
                raise PasskeyError("This enrolment link was already used.")
            key_id = bytes_to_base64url(done.credential_id)
            self._db.execute("INSERT INTO passkeys(id, public_key, sign_count, created) VALUES(?,?,?,?)",
                             (key_id, done.credential_public_key, done.sign_count, self.clock()))
        return key_id

    def registered(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._db.execute("SELECT id FROM passkeys ORDER BY created").fetchall()]

    def listing(self) -> list[tuple[str, float, int]]:
        """Every passkey: its id, when it was added, and how often its own counter says it was used."""
        with self._lock:
            return list(self._db.execute("SELECT id, created, sign_count FROM passkeys ORDER BY created").fetchall())

    def remove(self, key_id: str) -> bool:
        with self._lock:
            return self._db.execute("DELETE FROM passkeys WHERE id=?", (key_id,)).rowcount == 1

    def _descriptors(self) -> list[PublicKeyCredentialDescriptor]:
        return [PublicKeyCredentialDescriptor(id=base64url_to_bytes(k)) for k in self.registered()]

    # -- approval: a challenge for one purpose, signed by a registered passkey ---------

    def options_for(self, purpose: str) -> dict[str, Any]:
        if not self.registered():
            raise PasskeyError("No passkey is registered yet; add one with voice-passkey.")
        options = webauthn.generate_authentication_options(
            rp_id=self.rp_id,
            allow_credentials=self._descriptors(),
            user_verification=UserVerificationRequirement.REQUIRED,
        )
        with self._lock:
            self._db.execute("INSERT INTO challenges(challenge, purpose, expires) VALUES(?,?,?)",
                             (bytes_to_base64url(options.challenge), purpose, self.clock() + CHALLENGE_SECONDS))
        return dict(json.loads(webauthn.options_to_json(options)))

    def verify(self, purpose: str, credential: dict[str, Any]) -> None:
        """Raises PasskeyError unless a registered passkey signed a live challenge made for `purpose`."""
        try:
            client = json.loads(base64url_to_bytes(credential["response"]["clientDataJSON"]))
            challenge, key_id = str(client["challenge"]), str(credential["id"])
        except (KeyError, TypeError, ValueError):
            raise PasskeyError("Not a passkey response.") from None
        with self._lock:  # a challenge is used once, whatever comes of it
            row = self._db.execute("DELETE FROM challenges WHERE challenge=? RETURNING purpose, expires",
                                   (challenge,)).fetchone()
            key = self._db.execute("SELECT public_key, sign_count FROM passkeys WHERE id=?", (key_id,)).fetchone()
        if row is None or row[0] != purpose or self.clock() > row[1]:
            raise PasskeyError("This confirmation was made for something else, or expired; try again.")
        if key is None:
            raise PasskeyError("This passkey isn't registered with the broker.")
        try:
            done = webauthn.verify_authentication_response(
                credential=credential,
                expected_challenge=base64url_to_bytes(challenge),
                expected_rp_id=self.rp_id,
                expected_origin=self.origin,
                credential_public_key=key[0],
                credential_current_sign_count=key[1],
                require_user_verification=True,
            )
        except Exception as exc:  # the library raises several kinds for a bad signature
            raise PasskeyError(f"The passkey's answer didn't check out ({type(exc).__name__}).") from None
        with self._lock:
            self._db.execute("UPDATE passkeys SET sign_count=? WHERE id=?", (done.new_sign_count, key_id))
