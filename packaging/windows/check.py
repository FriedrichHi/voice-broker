"""Whether every file of the program is there and is what was packed. The installer asks before the new version stays."""
import hashlib
from pathlib import Path
import sys

LIST = "files.txt"
NEEDED = {"check.py", "python/python.exe", "python/pythonw.exe"}       # a list that was cut off doesn't pass for a short one


def listing(program):
    return "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()} {path.relative_to(program).as_posix()}\n"
                   for path in sorted(program.rglob("*")) if path.is_file() and path.name != LIST)


def damaged(program, expected=""):
    """`expected` is the checksum of the list itself, which the installer knows."""
    if expected and hashlib.sha256((program / LIST).read_bytes()).hexdigest() != expected:
        return [LIST]
    listed, wrong = set(), []
    for line in (program / LIST).read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition(" ")
        listed.add(name)
        try:
            if hashlib.sha256((program / name).read_bytes()).hexdigest() != digest:
                wrong.append(name)
        except OSError:
            wrong.append(name)
    return wrong + sorted(NEEDED - listed)


if __name__ == "__main__":
    found = damaged(Path(__file__).resolve().parent, *sys.argv[1:2])
    print("\n".join(found))
    sys.exit(bool(found))
