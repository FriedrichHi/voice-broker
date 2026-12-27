"""Whether every file of the program is there and is what was packed. The installer asks before the new version stays."""
import hashlib
from pathlib import Path
import sys

LIST = "files.txt"


def listing(program):
    return "".join(f"{hashlib.sha256(path.read_bytes()).hexdigest()} {path.relative_to(program).as_posix()}\n"
                   for path in sorted(program.rglob("*")) if path.is_file() and path.name != LIST)


def damaged(program):
    wrong = []
    for line in (program / LIST).read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition(" ")
        try:
            if hashlib.sha256((program / name).read_bytes()).hexdigest() != digest:
                wrong.append(name)
        except OSError:
            wrong.append(name)
    return wrong


if __name__ == "__main__":
    found = damaged(Path(__file__).resolve().parent)
    print("\n".join(found))
    sys.exit(bool(found))
