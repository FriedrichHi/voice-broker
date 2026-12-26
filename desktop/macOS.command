#!/bin/bash
set -euo pipefail
umask 077
if [[ $EUID -eq 0 ]]; then echo "Run without sudo." >&2; exit 1; fi
src="$(cd "$(dirname "$0")/.." && pwd -P)"
base="$HOME/Library/Application Support/VoiceBrokerRuntime"
profile="$HOME/Library/Application Support/VoiceBroker"
python="$base/bin/python"
label="local.voicebroker.desktop"
plist="$HOME/Library/LaunchAgents/$label.plist"
case "${1:-install}" in
  install)
    if [[ -e "$base" || -L "$base" ]]; then echo "Existing runtime. No changes made." >&2; exit 1; fi
    python3.13 -I -m venv "$base"
    "$python" -I -m pip install --disable-pip-version-check "$src"
    if [[ ! -e "$profile" ]]; then "$python" -I -m voice_broker.desktop init; fi
    "$python" -I -m voice_broker.desktop clients
    echo "Open setup with bash desktop/macOS.command settings"
    ;;
  start) exec "$python" -I -m voice_broker.desktop serve ;;
  login|unlogin)
    "$python" -I - "$1" "$label" "$plist" "$base" <<'PY'
from pathlib import Path
import plistlib
import sys
action, label, file, base = sys.argv[1:]
path = Path(file)
job = {"Label": label, "ProgramArguments": [str(Path(base)/"bin/python"), "-I", "-m",
       "voice_broker.desktop", "serve"], "RunAtLoad": True, "WorkingDirectory": base}
if action == "login":
    path.parent.mkdir(exist_ok=True)
    with path.open("xb") as out:
        plistlib.dump(job, out)
    print("Starts at the next sign-in.")
else:
    if path.is_symlink() or plistlib.loads(path.read_bytes()) != job:
        raise SystemExit("Unexpected LaunchAgent. Left unchanged.")
    path.unlink()
    print("Login item removed. Use stop to end a running service.")
PY
    ;;
  settings|doctor|clients|stop|enable) exec "$python" -I -m voice_broker.desktop "$1" ;;
  *) echo "Use install, start, login, unlogin, settings, doctor, clients, stop or enable." >&2; exit 2 ;;
esac
