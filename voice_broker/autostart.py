"""Start with the computer: off until the owner switches it on, and only ever our own entry is touched."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
from xml.parsers.expat import ExpatError

from voice_broker.problems import Problem, UNCHANGED

NAME = "VoiceBroker"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
LABEL = "local.voicebroker.desktop"


def program():
    """The Python this runs with. On Windows the one that opens no console window."""
    python = Path(sys.executable).absolute()
    quiet = python.with_name("pythonw.exe")
    return str(quiet if os.name == "nt" and quiet.is_file() else python)


def serve(root):
    """Another profile than the usual one has to be named, or the wrong one would start."""
    from voice_broker.desktop import location
    return ["-I", "-m", "voice_broker.desktop", *([] if root == location() else ["--profile", str(root)]), "serve"]


def _escaped(text):
    for mark in ("\\", '"', "`", "$"):
        text = text.replace(mark, "\\" + mark)
    # The file format reads one level of backslashes itself, before the command line does.
    return text.replace("\\", "\\\\").replace("%", "%%")


def _file():
    if sys.platform == "darwin":
        return Path.home() / f"Library/LaunchAgents/{LABEL}.plist"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart/voice-broker.desktop"


def _wanted(root):
    if sys.platform == "darwin":
        # The same job as desktop/macOS.command writes, so that either of them can take it away again.
        return plistlib.dumps({"Label": LABEL, "ProgramArguments": [program(), *serve(root)], "RunAtLoad": True,
                               "WorkingDirectory": sys.prefix})
    return (f'[Desktop Entry]\nType=Application\nName=Voice Broker\nComment=Lets your assistants ask, and your phone decide\n'
            f'Exec={" ".join(chr(34) + _escaped(part) + chr(34) for part in [program(), *serve(root)])}\nTerminal=false\n').encode()


def _registry(root, value=None, remove=False):
    """The entry in the user's own part of the Windows registry: read it, or write or remove it."""
    import winreg
    command = f'"{program()}" {subprocess.list2cmdline(serve(root))}'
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


def _task():
    """The sign-in task that desktop/Windows.ps1 can make. It starts Voice Broker too, and this page can't change it."""
    def ask(*command):
        return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=10,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        sid = ask("whoami", "/user", "/fo", "csv", "/nh").stdout.strip().rsplit(",", 1)[-1].strip('"')
        return ask("schtasks", "/query", "/tn", "\\VoiceBroker-" + sid).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def state(root):
    """'on', 'off', 'task' when the script's sign-in task does it, or 'other' when an entry of that name
    exists that this program didn't make for this profile."""
    if os.name == "nt":
        found, command = _registry(root)
        if found is None:
            return "task" if _task() else "off"
        return "on" if found == command else "other"
    file = _file()
    if file.is_symlink():
        return "other"
    try:
        found = file.read_bytes()
    except FileNotFoundError:
        return "off"
    except OSError:
        return "other"
    if sys.platform == "darwin":
        try:
            return "on" if plistlib.loads(found) == plistlib.loads(_wanted(root)) else "other"
        except (ValueError, plistlib.InvalidFileException, ExpatError):
            return "other"
    return "on" if found == _wanted(root) else "other"


def switch(on, root):
    now = state(root)
    if now == "task":
        raise Problem("Voice Broker already starts when you sign in. The script from the source code set that up.",
                      r"To change it, run .\desktop\Windows.ps1 unlogin in the folder with the source code.", field="autostart", kept=UNCHANGED)
    if now == "other":
        raise Problem("There is already a start entry with this name that Voice Broker didn't make for these settings.",
                      "Remove it in your system's settings for startup apps, then try again.", field="autostart", kept=UNCHANGED)
    if (now == "on") == bool(on):
        return
    if os.name == "nt":
        _registry(root, value=_registry(root)[1] if on else None, remove=not on)
    elif on:
        file = _file()
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("xb") as out:
            out.write(_wanted(root))
    else:
        _file().unlink()
