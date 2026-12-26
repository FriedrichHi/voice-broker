#!/bin/bash
set -euo pipefail
umask 077
# What happened, what stayed as it was, what to do.
trouble() { printf '\n%s\n%s\n\n%s\n' "$1" "$2" "$3" >&2; exit 1; }
if [[ $EUID -eq 0 ]]; then trouble "Voice Broker belongs to one person, so it doesn't run as administrator (root)." "Nothing was changed." "Run this again without sudo."; fi
src="$(cd "$(dirname "$0")/.." && pwd -P)"
base="$HOME/Library/Application Support/VoiceBrokerRuntime"
profile="$HOME/Library/Application Support/VoiceBroker"
python="$base/bin/python"
no_python() {
  trouble "Voice Broker needs Python 3.13, and this Mac doesn't have it." "Nothing was changed." \
    "Install Python 3.13 from https://www.python.org/downloads/ and start this again. Another version beside it doesn't matter."
}
put_in_place() {
  echo "Downloading and installing (about a minute)" >&2
  "$python" -I -m pip install --disable-pip-version-check "$src" >"$base/install.log" 2>&1 || trouble "Voice Broker couldn't be installed." \
    "Your settings are in another folder and weren't touched. What is already there is used again next time." \
    "Usually the download failed. Check your internet connection, then double-click Voice Broker.command again. The whole story is in $base/install.log"
}
label="local.voicebroker.desktop"
plist="$HOME/Library/LaunchAgents/$label.plist"
case "${1:-install}" in
  open)
    # An older version, or an installation that broke off, does not know what the icon runs.
    if ! "$python" -I -c 'from voice_broker.desktop import open_app' 2>/dev/null; then
      if "$python" -I -m pip --version >/dev/null 2>&1; then
        put_in_place
      elif [[ -e "$base" ]]; then
        trouble "An earlier installation stopped halfway, and it can't go on from there." "Your settings are in another folder and stay: $profile" \
          "Delete this folder, then start again: $base"
      else
        command -v python3.13 >/dev/null || no_python
        echo "Installing Voice Broker for your user. Nothing starts by itself."
        echo "  Goes into   $base"
        echo "  Downloads   the parts it needs, from pypi.org"
        echo
        bash "$src/desktop/macOS.command" install >/dev/null
      fi
    fi
    icon="$HOME/Desktop/Voice Broker.command"
    if [[ ! -e "$icon" && ! -L "$icon" ]]; then
      # Without an icon it still opens: macOS may not let the terminal write to the desktop.
      if printf '#!/bin/bash\nexec "$HOME/Library/Application Support/VoiceBrokerRuntime/bin/python" -I -m voice_broker.desktop open\n' >"$icon" && chmod 700 "$icon"; then
        echo "Added an icon to your desktop: Voice Broker"
      else
        echo "No icon this time. Start it from here again, or allow Terminal to use the desktop."
      fi
    fi
    exec "$python" -I -m voice_broker.desktop open
    ;;
  install)
    if [[ -e "$base" || -L "$base" ]]; then
      trouble "Voice Broker is already installed here." "Nothing was changed." "Double-click Voice Broker.command to open it, also if it was never finished.
For a newer version, docs/desktop.md says how."
    fi
    command -v python3.13 >/dev/null || no_python
    python3.13 -I -m venv "$base"
    put_in_place
    if [[ ! -e "$profile" ]]; then "$python" -I -m voice_broker.desktop init; fi
    "$python" -I -m voice_broker.desktop clients
    echo "Installed. Now set it up with: bash desktop/macOS.command settings"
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
    print("Voice Broker starts when you sign in next time.")
else:
    if path.is_symlink() or plistlib.loads(path.read_bytes()) != job:
        raise SystemExit("The start entry isn't the one Voice Broker makes, so it was left alone. Remove it yourself: " + str(path))
    path.unlink()
    print("Voice Broker doesn't start by itself any more. If it is running, it goes on until you stop it.")
PY
    ;;
  settings|doctor|clients|stop|enable) exec "$python" -I -m voice_broker.desktop "$1" ;;
  *) echo "Use open, install, start, login, unlogin, settings, doctor, clients, stop or enable." >&2; exit 2 ;;
esac
