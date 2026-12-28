#!/bin/bash
# Builds the source archive, builds the wheel from that archive, installs it in a new environment and
# uses it from an empty folder. Run from a checkout. Needs access to the Python package index.
set -euo pipefail
source="$(cd "$(dirname "$0")/.." && pwd -P)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
python="${PYTHON:-python3}"
"$python" -m venv "$work/build"
"$work/build/bin/python" -m pip install -q build
git -C "$source" archive --prefix=source/ HEAD | tar -x -C "$work"
"$work/build/bin/python" -m build --outdir "$work/dist" "$work/source" >"$work/build.log" 2>&1 || { tail -n 30 "$work/build.log"; exit 1; }
! grep -iE "warning: no files found|importable" "$work/build.log" || { echo "packaging warning"; exit 1; }
tar -tzf "$work"/dist/*.tar.gz | sed 's|^[^/]*/||' | sort >"$work/packed"
for file in "Voice Broker.cmd" "Voice Broker.command" desktop/Linux.sh docs/request.svg examples/broker.toml examples/worker.toml desktop/Windows.ps1 desktop/macOS.command LICENSE NOTICE.md SECURITY.md CHANGELOG.md; do
  grep -qx "$file" "$work/packed" || { echo "missing in the source archive: $file"; exit 1; }
done
"$python" -m venv "$work/run"
"$work/run/bin/python" -m pip install -q "$work"/dist/*.whl
mkdir "$work/empty" && cd "$work/empty"
bin="$work/run/bin"
"$bin/python" -m pip check
"$bin/python" -I - <<'PY'
from importlib import metadata, resources
import voice_broker
assert "site-packages" in voice_broker.__file__, voice_broker.__file__
for name in ("app.js", "index.html", "ntfy.yaml", "picture.js", "preview.js", "style.css", "words.js"):
    assert (resources.files("voice_broker.ui") / name).read_text(encoding="utf-8")
names = {str(f) for f in metadata.files("voice-broker")}
assert any(n.endswith("licenses/LICENSE") for n in names) and any(n.endswith("licenses/NOTICE.md") for n in names)
PY
"$bin/voice-demo"
"$bin/python" -I -m voice_broker.preview
test -s voice-broker-preview.html
"$bin/voice-desktop" --profile "$work/profile" init
"$bin/voice-desktop" --profile "$work/profile" clients >/dev/null
"$bin/voice-desktop" --profile "$work/profile" icon "$work/icon.png"
test -s "$work/icon.png"
for name in voice-broker voice-ops voice-passkey; do test -x "$bin/$name"; done
echo "PASS package check"
