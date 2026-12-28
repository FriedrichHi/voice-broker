"""Put the Windows installer together: Python, the packages, Voice Broker itself, then Inno Setup.

    python packaging/windows/build.py OUTPUT_FOLDER            everything, on Windows with Inno Setup 6.7
    python packaging/windows/build.py OUTPUT_FOLDER --collect  only collect the files, on any system

Everything that comes from the internet is pinned and checked: Python by the checksum below, the packages by
requirements.txt. Nothing is downloaded on the computer where Voice Broker gets installed.
"""
import argparse
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.request
import zipfile

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
# Python made for being part of another program. 3.13 gets security fixes as source code only since October 2026,
# so it has to be a series that still comes as a Windows package.
PYTHON = "3.14.11"
PYTHON_SHA256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
SERIES = "".join(PYTHON.split(".")[:2])
# What Python looks at, and nothing else: no registry, no environment, no packages of another Python.
SEARCH = f"python{SERIES}.zip\n.\nLib\\site-packages\nimport site\n"
STAGES = {"a": 0, "b": 30, "rc": 60}
FINAL = 100


def version():
    return tomllib.loads((BASE / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def windows_version(text):
    """Four numbers that grow in the right order: 0.1.0a7 is 0.1.0.7, betas start at 31, release candidates at 61,
    and the finished 0.1.0 is 0.1.0.100."""
    found = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:(a|b|rc)(\d+))?", text)
    if not found:
        raise ValueError(f"No Windows version for {text}")
    *numbers, stage, count = found.groups()
    if stage and not 1 <= int(count) <= 30:
        raise ValueError(f"Only 1 to 30 fit between two stages, not {text}")
    if max(map(int, numbers)) > 65535:
        raise ValueError(f"Windows has no version number that large: {text}")
    return ".".join([*numbers, str(STAGES[stage] + int(count) if stage else FINAL)])


def python(folder):
    address = f"https://www.python.org/ftp/python/{PYTHON}/python-{PYTHON}-embed-amd64.zip"
    with urllib.request.urlopen(address, timeout=60) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != PYTHON_SHA256:
        raise SystemExit("The Python download doesn't have the expected checksum.")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        archive.extractall(folder)
    (folder / f"python{SERIES}._pth").write_text(SEARCH, encoding="ascii")


def packages(folder):
    """The same command on every system, because it asks for Windows' files by name."""
    subprocess.run([sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-deps", "--no-compile",
                    "--only-binary", ":all:", "--require-hashes", "--platform", "win_amd64", "--implementation", "cp",
                    "--python-version", PYTHON.rpartition(".")[0], "--target", str(folder),
                    "-r", str(HERE / "requirements.txt")], check=True)
    shutil.rmtree(folder / "bin", ignore_errors=True)       # start programs for another Python
    shutil.copytree(BASE / "voice_broker", folder / "voice_broker", ignore=shutil.ignore_patterns("__pycache__"))


def pictures(folder):
    sys.path.insert(0, str(BASE))
    from voice_broker import icon
    (folder / "program/voice-broker.ico").write_bytes(icon.ico())
    # The sizes Inno Setup shows on the sharpest screens.
    (folder / "small.png").write_bytes(icon.png(159))
    wide, high, logo = 430, 824, 300
    left, top = (wide - logo) / 2, (high - logo) / 2
    (folder / "panel.png").write_bytes(icon.picture(
        wide, high, lambda x, y: icon.colour((x - left) * icon.SIDE / logo, (y - top) * icon.SIDE / logo) or icon.GROUND))


def listed(program):
    """The list that check.py compares the files with after they were copied."""
    shutil.copy(HERE / "check.py", program)
    sys.path.insert(0, str(HERE))
    import check
    (program / check.LIST).write_text(check.listing(program), encoding="utf-8", newline="\n")
    return hashlib.sha256((program / check.LIST).read_bytes()).hexdigest()


def collect(folder):
    if folder.exists():
        raise SystemExit(f"{folder} is already there. Choose a new folder.")
    program = folder / "program"
    program.mkdir(parents=True)
    python(program / "python")
    packages(program / "python/Lib/site-packages")
    for name, there in (("LICENSE", "LICENSE.txt"), ("NOTICE.md", "NOTICE.txt")):    # Windows opens these with a click
        shutil.copy(BASE / name, program / there)
    pictures(folder)
    return listed(program)


def compile_installer(folder, manifest, *trial):
    compiler = Path(os.environ["ProgramFiles(x86)"]) / "Inno Setup 6/ISCC.exe"
    subprocess.run([str(compiler), "/Qp", *trial, f"/DVersion={version()}", f"/DWindowsVersion={windows_version(version())}",
                    f"/DPython={PYTHON}", f"/DFiles={folder}", f"/DManifest={manifest}", f"/O{folder}", str(HERE / "voice-broker.iss")], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--collect", action="store_true")
    parser.add_argument("--trial", action="store_true", help="also four installers that go wrong on purpose, for try.ps1")
    args = parser.parse_args()
    folder = args.folder.resolve()
    manifest = collect(folder)
    if not args.collect:
        compile_installer(folder, manifest)
    if args.trial:
        compile_installer(folder, manifest, "/DTrial=halfway", "/DFailHalfway")     # stops after the files were copied
        compile_installer(folder, manifest, "/DTrial=blind", "/DBlind")             # sees nothing that runs, whatever it asks
        compile_installer(folder, manifest, "/DTrial=broken", "/DBroken")           # brings a program that can't load
        compile_installer(folder, manifest, "/DTrial=stays", "/DBlind", "/DStays")  # can't give the folder its name back


if __name__ == "__main__":
    main()
