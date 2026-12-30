"""Fill in the winget entry for the version in pyproject.toml, once that version is released.

    python packaging/winget/entry.py OUTPUT_FOLDER

It downloads the installer from the release page, because the checksum has to be that of the file people get.
Without a release it stops. It sends nothing to winget."""
import hashlib
import importlib.util
from pathlib import Path
import sys
import time
import urllib.error
import urllib.request

HERE = Path(__file__).resolve().parent
NAME = "FriedrichHirler.VoiceBroker"
ADDRESS = "https://github.com/FriedrichHi/voice-broker/releases/download/v{0}/VoiceBroker-{0}-Setup.exe"

_spec = importlib.util.spec_from_file_location("windows_build", HERE.parent / "windows/build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


def entry(version, installer, date):
    """The three files, by name."""
    if not installer.startswith(b"MZ"):
        raise SystemExit("That is not a Windows program.")
    values = {"@VERSION@": version, "@WINDOWS_VERSION@": build.windows_version(version), "@DATE@": date,
              "@SHA256@": hashlib.sha256(installer).hexdigest().upper()}
    files = {}
    for path in sorted(HERE.glob(NAME + "*.yaml")):
        text = path.read_text(encoding="utf-8")
        for mark, value in values.items():
            text = text.replace(mark, value)
        files[path.name] = text
    return files


def main(output):
    version = build.version()
    try:
        with urllib.request.urlopen(ADDRESS.format(version), timeout=120) as response:
            installer = response.read()
    except urllib.error.HTTPError as error:
        raise SystemExit(f"No released installer for {version}: GitHub answered {error.code}.") from None
    # The folder that winget's repository wants.
    publisher, program = NAME.split(".")
    folder = Path(output) / "manifests" / publisher[0].lower() / publisher / program / build.windows_version(version)
    folder.mkdir(parents=True)
    for name, text in entry(version, installer, time.strftime("%Y-%m-%d", time.gmtime())).items():
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
    print(folder)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    main(sys.argv[1])
