"""Run as the broker service account to manage registered passkeys."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from voice_broker import config
from voice_broker.audit import Audit, SyslogMirror
from voice_broker.notify import NtfyNotifier, send_link
from voice_broker.passkey import Passkeys
from voice_broker.server import DEFAULT_CONFIG, DEFAULT_STATE

MIN_ID_PREFIX = 6
SHOWN_ID_CHARS = 12
USAGE = "usage: voice-passkey [--list | --remove ID]"


def show(passkeys: Passkeys) -> int:
    rows = passkeys.listing()
    if not rows:
        print("voice-passkey: no passkey is registered; fingerprint requests are refused until one is added.")
        return 0
    for key_id, created, uses in rows:
        added = time.strftime("%Y-%m-%d %H:%M", time.localtime(created))
        print(f"{key_id[:SHOWN_ID_CHARS]}  added {added}  use counter {uses}")
    return 0


def remove(passkeys: Passkeys, audit: Audit, notifier: NtfyNotifier, wanted: str) -> int:
    matches = [key_id for key_id, _, _ in passkeys.listing() if key_id == wanted or
               (len(wanted) >= MIN_ID_PREFIX and key_id.startswith(wanted))]
    if len(matches) != 1:
        print(f"voice-passkey: {wanted!r} names {len(matches)} passkeys; give an id from --list "
              f"(at least {MIN_ID_PREFIX} characters).", file=sys.stderr)
        return 1
    if not passkeys.remove(matches[0]):
        print("voice-passkey: that passkey is already gone.", file=sys.stderr)
        return 1
    audit.write("passkey_removed", credential=matches[0])
    left = len(passkeys.listing())
    print(f"voice-passkey: removed {matches[0][:SHOWN_ID_CHARS]}; {left} passkey(s) left."
          + ("" if left else " Fingerprint requests are refused until a new one is added."))
    try:
        notifier.notice("A passkey was removed from voice approvals",
                        f"Passkey {matches[0][:SHOWN_ID_CHARS]} was removed on the broker machine; {left} left.")
    except OSError:
        print("voice-passkey: (the phone could not be told)", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args not in ([], ["--list"]) and not (len(args) == 2 and args[0] == "--remove"):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        cfg = config.load(Path(os.environ.get("VOICE_BROKER_CONFIG", DEFAULT_CONFIG)))
    except (OSError, ValueError):
        print("voice-passkey: check the broker configuration and its permissions.", file=sys.stderr)
        return 1
    if not (cfg.rp_id and cfg.passkey_url):
        print("voice-passkey: passkey_url and rp_id are not set in broker.toml", file=sys.stderr)
        return 1
    state = Path(os.environ.get("VOICE_BROKER_STATE", DEFAULT_STATE))
    passkeys = Passkeys(state / "passkeys.db", cfg.rp_id, cfg.passkey_url)
    audit = Audit(state / "audit.jsonl", mirror=SyslogMirror() if os.name == "posix" else None)
    notifier = NtfyNotifier(cfg.ntfy_url, cfg.ntfy_topic, cfg.ntfy_token_file, cfg.approval_url, cfg.passkey_url)
    if args == ["--list"]:
        return show(passkeys)
    if args:
        return remove(passkeys, audit, notifier, args[1])
    token = passkeys.new_enrolment()
    further = bool(passkeys.registered())
    try:
        send_link(notifier, "Add your passkey", "Opens a page that registers this phone's fingerprint for the most "
                  "sensitive voice approvals. Valid for 15 minutes, once."
                  + (" You will first be asked to confirm with a passkey you already have." if further else ""),
                  "Add passkey", f"{cfg.passkey_url}/enroll#{token}")
    except (OSError, ValueError):
        print("voice-passkey: delivery unconfirmed. Check the phone and ntfy settings.", file=sys.stderr)
        return 1
    audit.write("enrolment_link_sent")
    print("voice-passkey: the link is on your phone via ntfy. Open it within 15 minutes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
