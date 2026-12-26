#!/bin/sh
# Installs Voice Broker for your user if needed, adds it to your app menu and opens its settings page.
# Run it as yourself, without sudo. It changes nothing outside your home folder.
set -eu
umask 077
[ "$(id -u)" -ne 0 ] || { echo "Run this without sudo." >&2; exit 1; }
src=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
base="$HOME/.local/share/voice-broker-runtime"
python="$base/bin/python"
entry="${XDG_DATA_HOME:-$HOME/.local/share}/applications/voice-broker.desktop"

# An older version, or an installation that broke off, does not know what the icon runs.
if ! "$python" -I -c 'from voice_broker.desktop import open_app' 2>/dev/null; then
  found=
  for name in python3 python3.14 python3.13 python3.12; do
    if command -v "$name" >/dev/null && "$name" -I -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then found=$name; break; fi
  done
  [ -n "$found" ] || { echo "Voice Broker needs Python 3.12 or newer. Install it with your system's package manager, then run this again." >&2; exit 1; }
  echo "Installing Voice Broker into $base (about a minute) ..."
  "$found" -I -m venv "$base" || { echo "Python can't make its private folder. On Debian and Ubuntu run: sudo apt install python3-venv" >&2; exit 1; }
  "$python" -I -m pip install -q --disable-pip-version-check "$src"
fi

add_to_menu() {
  [ -e "$base/voice-broker.png" ] || "$python" -I -m voice_broker.desktop icon "$base/voice-broker.png" || return 1
  [ ! -e "$entry" ] || return 0
  mkdir -p "$(dirname "$entry")" || return 1
  cat > "$entry" <<X || return 1
[Desktop Entry]
Type=Application
Name=Voice Broker
Comment=Is it running, stop and start it, and its settings
Exec="$python" -I -m voice_broker.desktop open
Icon=$base/voice-broker.png
Terminal=false
Categories=Utility;
X
  echo "Voice Broker is in your app menu now."
}
# Without a menu entry it still opens.
add_to_menu || echo "No entry in the app menu this time. Start it with this file again." >&2
exec "$python" -I -m voice_broker.desktop open
