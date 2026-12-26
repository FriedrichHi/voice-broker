"""Start with the computer: off until the owner switches it on, and only ever our own entry is touched."""
import os
from pathlib import Path
import plistlib
import sys

from voice_broker.problems import Problem, UNCHANGED

NAME = "VoiceBroker"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
LABEL = "local.voicebroker.desktop"
SERVE = ["-I", "-m", "voice_broker.desktop", "serve"]


def program():
    """The Python this runs with. On Windows the one that opens no console window."""
    python = Path(sys.executable).absolute()
    quiet = python.with_name("pythonw.exe")
    return str(quiet if os.name == "nt" and quiet.is_file() else python)


def _escaped(text):
    for mark in ("\\", '"', "`", "$"):
        text = text.replace(mark, "\\" + mark)
    # The file format reads one level of backslashes itself, before the command line does.
    return text.replace("\\", "\\\\").replace("%", "%%")


def _file():
    if sys.platform == "darwin":
        return Path.home() / f"Library/LaunchAgents/{LABEL}.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart/voice-broker.desktop"


def _wanted():
    if sys.platform == "darwin":
        # The same job as desktop/macOS.command writes, so that either of them can take it away again.
        return plistlib.dumps({"Label": LABEL, "ProgramArguments": [program(), *SERVE], "RunAtLoad": True,
                               "WorkingDirectory": sys.prefix})
    return (f'[Desktop Entry]\nType=Application\nName=Voice Broker\nComment=Lets your assistants ask, and your phone decide\n'
            f'Exec="{_escaped(program())}" {" ".join(SERVE)}\nTerminal=false\n').encode()


def _registry(value=None, remove=False):
    """The entry in the user's own part of the Windows registry: read it, or write or remove it."""
    import winreg
    command = f'"{program()}" {" ".join(SERVE)}'
    if value is None and not remove:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                return winreg.QueryValueEx(key, NAME)[0], command
        except FileNotFoundError:
            return None, command
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if remove:
            winreg.DeleteValue(key, NAME)
        else:
            winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, value)
    return None, command


def state():
    """'on', 'off', or 'other' when an entry of that name exists that this program didn't make."""
    if os.name == "nt":
        found, command = _registry()
        return "off" if found is None else "on" if found == command else "other"
    file = _file()
    if file.is_symlink():
        return "other"
    try:
        found = file.read_bytes()
    except FileNotFoundError:
        return "off"
    if sys.platform == "darwin":
        try:
            return "on" if plistlib.loads(found) == plistlib.loads(_wanted()) else "other"
        except (ValueError, plistlib.InvalidFileException):
            return "other"
    return "on" if found == _wanted() else "other"


def switch(on):
    now = state()
    if now == "other":
        raise Problem("There is already a start entry with this name that Voice Broker didn't make.",
                      "Remove it in your system's settings for startup apps, then try again.", field="autostart", kept=UNCHANGED)
    if (now == "on") == bool(on):
        return
    if os.name == "nt":
        _registry(value=_registry()[1] if on else None, remove=not on)
    elif on:
        file = _file()
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("xb") as out:
            out.write(_wanted())
    else:
        _file().unlink()
