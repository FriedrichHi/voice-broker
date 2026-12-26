"""Run from an extracted Windows archive as a standard desktop user, outside a sandbox."""
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time
import urllib.error
import urllib.request

SOURCE = Path(__file__).resolve().parents[1]


def smoke(root, env):
    python = root / "VoiceBrokerRuntime/Scripts/python.exe"
    profile = root / "VoiceBroker"
    ps = [str(Path(env["SYSTEMROOT"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"),
          "-NoProfile", "-NonInteractive", "-File", str(SOURCE / "desktop/Windows.ps1")]

    def run(*cmd, timeout=160):
        result = sp.run(cmd, env=env, cwd=SOURCE, stdin=sp.DEVNULL, capture_output=True,
                        timeout=timeout, text=True, errors="replace")
        if result.returncode:
            print((result.stdout + result.stderr)[-2400:], flush=True)
            result.check_returncode()
        return result.stdout

    run(*ps, "install")
    assert json.loads((profile / "desktop.json").read_bytes()) == {"format": 1}
    clients = run(*ps, "clients")
    assert "trust: untrusted" in clients and "mcp_servers.voice-broker" in clients
    print("PASS installer, private profile and client configuration", flush=True)
    run(python, "-I", "-m", "pip", "install", "--disable-pip-version-check", "pytest>=8,<10")
    run(python, "-I", "-m", "pip", "check")
    failures = False
    try:
        tests = run(python, "-I", "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=short",
                    "tests/test_desktop.py", "tests/test_dashboard.py", "tests/test_release.py")
        print(tests.strip().splitlines()[-1], flush=True)
    except sp.CalledProcessError:
        failures = True
        print("FAIL desktop suite, continuing with independent checks", flush=True)

    def launch(*args):
        return sp.Popen(args, cwd=root, env=env, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)

    panel = launch(python, "-I", "-m", "voice_broker.desktop", "settings", "--no-browser")
    broker = None
    try:
        for _ in range(160):
            files = list(profile.glob("open-*.html"))
            if files and files[0].stat().st_size:
                break
            if panel.poll() is not None:
                raise RuntimeError("Settings exited before providing a local launch file")
            time.sleep(.1)
        else:
            raise TimeoutError("Settings startup")
        link = re.search(r'(http://127[.]0[.]0[.]1:[0-9]+)/#([A-Za-z0-9_-]+)', files[0].read_text())
        origin, key = link.groups()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        def api(op, authenticated=True, **body):
            headers = {"Content-Type": "application/json", "Origin": origin}
            if authenticated:
                headers["X-Voice-Session"] = key
            req = urllib.request.Request(origin + "/api", json.dumps(dict(op=op, **body)).encode(), headers)
            with opener.open(req, timeout=6) as response:
                return json.load(response)

        try:
            api("state", authenticated=False)
        except urllib.error.HTTPError as error:
            error.close()
            assert error.code == 403
        else:
            raise AssertionError("Session check failed")
        before = api("state")
        assert not before["online"] and before["phone"] is None
        print("Detected tools", before["available"], flush=True)
        doc = api("export")
        doc["preferences"]["window"] = 15
        text = json.dumps(doc)
        preview = api("preview", text=text)
        assert preview["changes"] == {"window": 15}
        api("apply", text=text, revision=preview["revision"])
        assert api("export") == doc
        print("PASS access check, settings preview, apply and export", flush=True)
        for action in ("start", "restart"):
            if action == "restart":
                run(*ps, "enable")
            broker = launch(*ps, "start")
            for _ in range(90):
                if api("status")["online"]:
                    break
                if broker.poll() is not None:
                    raise RuntimeError("Broker startup failed")
                time.sleep(.1)
            else:
                raise TimeoutError("Broker startup")
            assert "Live catalogue OK" in run(*ps, "doctor")
            run(*ps, "stop")
            assert broker.wait(timeout=12) == 0
            status = api("status")
            assert status["stopped"] and not status["online"]
            print("PASS broker", action, "doctor and stop", flush=True)
    finally:
        if broker and broker.poll() is None:
            (profile / "STOP").touch()
            broker.wait(timeout=12)
        panel.terminate()
        panel.wait(timeout=10)
    return not failures


if __name__ == "__main__":
    if os.name != "nt" or sys.version_info < (3, 13) or not __debug__:
        raise SystemExit("Run under Windows with Python 3.13 or newer and assertions enabled")
    import ctypes
    if ctypes.windll.shell32.IsUserAnAdmin():
        raise SystemExit("Use a non-elevated terminal")
    print("Native Windows test with Python", sys.version.split()[0], flush=True)
    with tempfile.TemporaryDirectory(prefix="vb-test-") as folder:
        root = Path(folder).resolve()
        env = dict(os.environ, LOCALAPPDATA=str(root), TEMP=str(root), TMP=str(root),
                   PIP_CONFIG_FILE=os.devnull, PIP_DISABLE_PIP_VERSION_CHECK="1",
                   PIP_NO_CACHE_DIR="1", PYTHON_MANAGER_AUTOMATIC_INSTALL="false")
        for var in list(env):
            if var.startswith("PIP_") and var not in {"PIP_CONFIG_FILE", "PIP_DISABLE_PIP_VERSION_CHECK",
                                                      "PIP_NO_CACHE_DIR"}:
                del env[var]
        passed = smoke(root, env)
    if root.exists():
        raise SystemExit("Disposable runtime cleanup failed")
    print("PASS disposable runtime removed", flush=True)
    if not passed:
        raise SystemExit("Desktop suite failed")
