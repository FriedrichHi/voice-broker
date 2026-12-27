#!/bin/sh
# Installs Voice Broker for your user if needed, adds it to your app menu and opens its settings page.
# Run it as yourself, without sudo. It changes nothing outside your home folder.
set -eu
umask 077
# What happened, what stayed as it was, what to do.
trouble() { printf '\n%s\n%s\n\n%s\n' "$1" "$2" "$3" >&2; exit 1; }
[ "$(id -u)" -ne 0 ] || trouble "Voice Broker belongs to one person, so it doesn't run as administrator (root)." "Nothing was changed." "Run this again without sudo."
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
  [ -n "$found" ] || trouble "Voice Broker needs Python 3.12 or newer, and this computer doesn't have it." "Nothing was changed." \
    "Install it with your system's package manager, then run this again. On Debian and Ubuntu: sudo apt install python3 python3-venv"
  echo "Installing Voice Broker for your user. Nothing starts by itself."
  echo "  Goes into   $base"
  echo "  Downloads   the parts it needs, from pypi.org"
  echo
  echo "1 of 2  Making a private folder for its files"
  "$found" -I -m venv "$base" >/dev/null 2>&1 || trouble "Python can't make a private folder for Voice Broker here." \
    "Nothing else was changed. An unfinished folder may be left, and it is used again next time." \
    "On Debian and Ubuntu run: sudo apt install python3-venv
Then run this again. If that doesn't help, this command shows the reason: $found -m venv \"$base\""
  echo "2 of 2  Downloading and installing"
  "$python" -I -m pip install -q --disable-pip-version-check "$src" >"$base/install.log" 2>&1 || trouble "Voice Broker couldn't be installed." \
    "Your settings are in another folder and weren't touched. What is already there is used again next time." \
    "Usually the download failed. Check your internet connection, then run this again. The whole story is in $base/install.log"
  echo "Done."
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
add_to_menu || echo "No entry in the app menu this time. Voice Broker still opens. Next time, run this file again." >&2
exec "$python" -I -m voice_broker.desktop open
