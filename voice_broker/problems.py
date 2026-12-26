"""Errors that help: what happened, what stayed as it was, and what to do now."""
from pathlib import Path


UNCHANGED = "Nothing was changed."


def ours(exc):
    """Whether this program raised it itself, in words meant for people. Those of a library may hold anything."""
    if isinstance(exc, Problem):
        return True
    where = exc.__traceback__
    while where and where.tb_next:
        where = where.tb_next
    return (type(exc) in (ValueError, RuntimeError) and bool(str(exc)) and where is not None
            and Path(where.tb_frame.f_code.co_filename).resolve().is_relative_to(Path(__file__).resolve().parent))


class Problem(ValueError):
    """`kept` has no default: whoever writes an error has to know what it leaves behind. `field` names the form field it belongs to and `action` a button that helps. `detail` is for a
    report, so it never holds an address, a topic, a token or a path."""

    def __init__(self, what, do, *, kept, field="", action="", detail=""):
        super().__init__(f"{what} {do}".strip())
        self.what, self.do, self.kept, self.field, self.action, self.detail = what, do, kept, field, action, detail

    def words(self):
        """For a terminal, a window or a log, where there are no fields and buttons."""
        return "\n".join(part for part in (self.what, self.kept, self.do) if part)

    def page(self):
        return {name: getattr(self, name) for name in ("what", "kept", "do", "field", "action", "detail")}
