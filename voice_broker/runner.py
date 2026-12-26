"""Runs commands: argument lists only, never a local shell. Remote commands go over SSH with
pinned host keys and every forwarding switched off. Output is read as it arrives and only the
first `cap` characters are kept, so a noisy command can't exhaust the broker's memory."""

from __future__ import annotations

import base64
import json
import os
import selectors
import shlex
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Protocol

from voice_broker.config import Config, Host

SSH_OPTIONS = (
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=yes",
    "-o", "IdentitiesOnly=yes",
    "-o", "ForwardAgent=no",
    "-o", "ForwardX11=no",
    "-o", "ClearAllForwardings=yes",
    "-o", "PermitLocalCommand=no",
    "-o", "ConnectTimeout=10",
    "-o", "ServerAliveInterval=15",
    "-T",
)
READ_CHUNK = 65536
# The Windows SSH server hands the command to cmd.exe, which takes at most 8191 characters. A
# longer one would be cut or refused there; it is refused here, before anyone is asked to approve it.
MAX_WINDOWS_COMMAND_CHARS = 8000


class CommandTooLong(ValueError):
    """A command that can't be put on the target machine's command line: too long, or not safely."""


class LaunchFailed(OSError):
    """The program could not be started at all, so nothing ran. Any other error from a runner
    means it may have run."""
KILL_GRACE_SECONDS = 2.0
TIMEOUT_EXIT_CODE = 124
SSH_ERROR = 255


@dataclass(frozen=True)
class Result:
    exit_code: int
    output: str
    seconds: float
    truncated: bool
    unknown: bool = False  # it was started, but how it ended can't be told


class Runner(Protocol):
    def run(self, argv: list[str], timeout: int, cap: int, stdin: bytes | None = None) -> Result: ...


class SubprocessRunner:
    def run(self, argv: list[str], timeout: int, cap: int, stdin: bytes | None = None) -> Result:
        """`stdin`, when given, is written to the program's standard input, which is then closed;
        otherwise the program gets no input at all."""
        start = time.monotonic()
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            raise LaunchFailed(str(exc)) from exc
        try:
            assert proc.stdout is not None
            if stdin is not None:
                _feed(proc, stdin)
            deadline = start + timeout
            kept, total, timed_out = _drain(proc.stdout, deadline, cap)
            if not timed_out:
                try:
                    proc.wait(max(0.0, deadline - time.monotonic()))
                except subprocess.TimeoutExpired:
                    timed_out = True
        except BaseException:
            _kill_group(proc)  # it was started: stop what is still running here, and let the caller know it may have run
            raise
        if timed_out:
            _kill_group(proc)
        code = TIMEOUT_EXIT_CODE if timed_out else proc.returncode
        text = kept.decode(errors="replace") + ("\n[timed out]" if timed_out else "")
        # ssh answers 255 for its own errors, also when the connection broke while the command ran
        unknown = timed_out or (os.path.basename(argv[0]) == "ssh" and code == SSH_ERROR)
        return Result(code, text, round(time.monotonic() - start, 2), total > cap, unknown)


def _feed(proc: subprocess.Popen, data: bytes) -> None:
    """Write the input from a thread, so that a program which answers before it has read all of
    it can never block both sides (the output is drained meanwhile). A program that exits or is
    stopped before reading it all just ends the write."""
    assert proc.stdin is not None
    pipe = proc.stdin

    def write() -> None:
        try:
            pipe.write(data)
        except (BrokenPipeError, ValueError, OSError):
            pass
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    threading.Thread(target=write, name="runner-stdin", daemon=True).start()


def _drain(stream, deadline: float, cap: int) -> tuple[bytes, int, bool]:
    """Read until EOF or the deadline, keeping at most `cap` bytes and counting the rest."""
    kept, total = bytearray(), 0
    with selectors.DefaultSelector() as sel:
        sel.register(stream, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return bytes(kept), total, True
            if not sel.select(remaining):
                continue
            chunk = os.read(stream.fileno(), READ_CHUNK)
            if not chunk:
                return bytes(kept), total, False
            total += len(chunk)
            if len(kept) < cap:
                kept.extend(chunk[: cap - len(kept)])


def _kill_group(proc: subprocess.Popen) -> None:
    """SIGTERM the whole group, give it a moment, then SIGKILL whatever is left of the group,
    whether or not the leader has already exited."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            break
        time.sleep(KILL_GRACE_SECONDS if sig == signal.SIGTERM else 0)
    try:
        proc.wait(KILL_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        pass


def ssh_argv(cfg: Config, host: Host, remote: str) -> list[str]:
    return [
        "ssh", "-F", "/dev/null",
        "-i", str(cfg.ssh_key),
        "-o", f"UserKnownHostsFile={cfg.known_hosts}",
        *SSH_OPTIONS,
        "-p", str(host.port),
        f"{host.user}@{host.address}",
        "--", remote,
    ]


def remote_for_argv(host: Host, argv: tuple[str, ...]) -> tuple[str, bytes | None]:
    """A fixed argument list as the remote command string, quoted for the host's shell, and the
    input to send it (None for none).

    On a PowerShell host the argument list travels on standard input, so that its length does not
    count against the Windows command line: packed and encoded twice, a text of about 1,800
    characters (or 330 accented ones) already filled the 8,000 it allows."""
    if host.shell == "powershell":
        # Windows PowerShell hands a script its arguments as they are, but builds one command line for
        # a program without escaping it: a quotation mark, or a backslash at the end, would let one
        # value become several arguments there.
        if not argv[0].lower().endswith(".ps1") and any('"' in a or a.endswith("\\") for a in argv[1:]):
            raise CommandTooLong("a quotation mark or a backslash at the end can't be passed safely to that Windows program")
        return powershell_encoded(PS_RUN_ARGV_FROM_STDIN), pack_argv(argv)
    return _with_path(host, shlex.join(argv)), None


def pack_argv(argv: tuple[str, ...]) -> bytes:
    """The argument list as one line of base64 of ASCII-only JSON: nothing in it depends on the
    console code page at the other end."""
    return base64.b64encode(json.dumps(list(argv)).encode()) + b"\n"


def remote_for_free(host: Host, command: str) -> str:
    """A free-form command: run by the remote shell as written (that is the approved action)."""
    return powershell_encoded(command) if host.shell == "powershell" else _with_path(host, command)


def _with_path(host: Host, command: str) -> str:
    """SSH commands get the system PATH only; a host can name the directories its tools live in."""
    return f"PATH={shlex.quote(host.path)}; export PATH; {command}" if host.path else command


# A login on a Windows host may carry administrator rights, so nothing an ordinary program of
# that user can plant may be picked up on the way in. PowerShell is started by its full path
# (the SSH server's shell would otherwise look in the login folder first), and before the first
# command that lives in a module, modules are limited to the system's own folders (PowerShell
# would otherwise load a same-named module from the user's Documents).
POWERSHELL_EXE = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
PS_SYSTEM_MODULES_ONLY = (
    "$env:PSModulePath = [Environment]::GetFolderPath('ProgramFiles') + '\\WindowsPowerShell\\Modules;' + "
    "[Environment]::GetFolderPath('System') + '\\WindowsPowerShell\\v1.0\\Modules'; "
    "$ProgressPreference = 'SilentlyContinue'; "  # progress records would arrive as XML noise in the output
)


def powershell_encoded(script: str) -> str:
    encoded = base64.b64encode((PS_SYSTEM_MODULES_ONLY + script).encode("utf-16-le")).decode()
    remote = f"{POWERSHELL_EXE} -NoProfile -NonInteractive -EncodedCommand {encoded}"
    if len(remote) > MAX_WINDOWS_COMMAND_CHARS:
        raise CommandTooLong("that is too long for the Windows machine's command line; make the text shorter")
    return remote


# Arguments reach PowerShell as data, never as source text: PowerShell reads several typographic
# quote characters as string delimiters, so quoting a value into a script cannot be made safe.
# The list arrives on standard input as one line of base64 of ASCII-only JSON (pack_argv); every
# element is a string; the first is the command and the rest are passed to it one by one (for a program
# instead of a script, remote_for_argv refuses what PowerShell could not pass on whole). The script itself is fixed, so the command line has the same length for any text.
PS_RUN_ARGV_FROM_STDIN = (
    "$p = [Console]::In.ReadToEnd().Trim(); "
    "$a = ConvertFrom-Json -InputObject ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($p))); "
    "$a = @($a | ForEach-Object { [string]$_ }); $r = @($a | Select-Object -Skip 1); "
    "& $a[0] @r; exit $LASTEXITCODE"
)
