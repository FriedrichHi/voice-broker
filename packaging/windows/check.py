"""Whether every file of the program is there and is what was packed. The installer runs its own copy of this with the
Python it looks at: check.py FOLDER [CHECKSUM OF THE LIST]"""
import hashlib
from pathlib import Path
import sys

LIST = "files.txt"


def listing(program):
    """One line for each file, and one at the end with their number: a list that was cut off doesn't pass."""
    lines = [f"{hashlib.sha256(path.read_bytes()).hexdigest()} {path.relative_to(program).as_posix()}\n"
             for path in sorted(program.rglob("*")) if path.is_file() and path.name != LIST]
    return "".join(lines) + f"end {len(lines)}\n"


def damaged(program, expected=""):
    """The files that are missing or changed. `expected` is the checksum of the list itself."""
    try:
        data = (program / LIST).read_bytes()
    except OSError:
        return [LIST]
    *lines, end = data.decode("utf-8", errors="replace").splitlines() or [""]
    if (expected and hashlib.sha256(data).hexdigest() != expected) or not lines or end != f"end {len(lines)}":
        return [LIST]
    wrong = []
    for line in lines:
        digest, _, name = line.partition(" ")
        try:
            if hashlib.sha256((program / name).read_bytes()).hexdigest() != digest:
                wrong.append(name)
        except OSError:
            wrong.append(name)
    return wrong


if __name__ == "__main__":
    found = damaged(Path(sys.argv[1]), *sys.argv[2:3])
    print("\n".join(found))
    sys.exit(bool(found))
