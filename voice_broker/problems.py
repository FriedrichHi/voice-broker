"""Errors that help: what happened, what stayed as it was, and what to do now."""


UNCHANGED = "Nothing was changed."


class Said(ValueError):
    """One sentence of our own, without anything that was typed in or read. Only what is raised as this, or as a
    Problem, is ever shown or logged in its own words. Of every other error only the kind is: it may hold anything."""


class Problem(Said):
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
