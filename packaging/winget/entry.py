"""Fill in the winget entry for the version in pyproject.toml, once that version is released.

    python packaging/winget/entry.py CHECKSUM OUTPUT_FOLDER

CHECKSUM is the SHA-256 of the installer that was built and tried. The script downloads the one from the release page
and stops if it is another file, or if there is no release. It sends nothing to winget."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
NAME = "FriedrichHirler.VoiceBroker"
RELEASE = "https://api.github.com/repos/FriedrichHi/voice-broker/releases/tags/v"
FILE = "https://github.com/FriedrichHi/voice-broker/releases/download/v{0}/VoiceBroker-{0}-Setup.exe"

_spec = importlib.util.spec_from_file_location("windows_build", HERE.parent / "windows/build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


def fetch(address):
    with urllib.request.urlopen(address, timeout=120) as response:
        return response.read()


def entry(version, checksum, date):
    """The three files, by name."""
    values = {"@FILE@": FILE.format(version), "@VERSION@": version, "@WINDOWS_VERSION@": build.windows_version(version),
              "@DATE@": date, "@SHA256@": checksum.upper()}
    files = {}
    for path in sorted(HERE.glob(NAME + "*.yaml")):
        text = path.read_text(encoding="utf-8")
        for mark, value in values.items():
            text = text.replace(mark, value)
        files[path.name] = text
    return files


def main(checksum, output):
    version = build.version()
    try:
        date = json.loads(fetch(RELEASE + version))["published_at"][:10]
        found = hashlib.sha256(fetch(FILE.format(version))).hexdigest()
    except urllib.error.HTTPError as error:
        raise SystemExit(f"No released installer for {version}: GitHub answered {error.code}.") from None
    if found != checksum.lower():
        raise SystemExit(f"The released file is not the one that was tried. Its checksum is {found}.")
    # The folder that winget's repository wants.
    publisher, program = NAME.split(".")
    folder = Path(output) / "manifests" / publisher[0].lower() / publisher / program / build.windows_version(version)
    folder.mkdir(parents=True)
    for name, text in entry(version, found, date).items():
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
    print(folder)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
