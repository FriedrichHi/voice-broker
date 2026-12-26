"""Offline demo. The simulated phone and runner are never used by the server."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from voice_broker import config, core, store
from voice_broker.audit import Audit
from voice_broker.runner import Result


class Phone:
    def send(self, approval, token, *args, **kwargs):
        self.pending = (approval["id"], token)
        return "Review request"

    def window_notice(self, *args, **kwargs):
        pass


class Preview:
    def run(self, argv, *args, **kwargs):
        return Result(0, " ".join(argv), 0.0, False)


def main():
    policy = {
        "broker": dict(ssh_key="unused", known_hosts="unused", approval_url="http://phone.example.org:8790"),
        "ntfy": dict(url="http://localhost", topic="offline", token_file="unused"),
        "actions": {
            "preview": dict(tier="B", params={"name": "session"}, argv=["preview", "{name}"]),
            "window": dict(tier="B", params={"minutes": "minutes", "sessions": "sessions"},
                           window=["preview"], max_minutes=30),
            "stop": dict(tier="A", internal="stop_windows"),
        },
    }
    with TemporaryDirectory() as work, closing(store.Store(Path(work) / "state.db")) as db:
        root, phone = Path(work), Phone()
        broker = core.Broker(lambda: config.parse(policy, "demo"), db,
                             Preview(), phone, Audit(root / "audit.jsonl"), root / "STOP")

        def ask(target, expected, **params):
            request = dict(kind="action", target=target)
            if params:
                request["params"] = params
            result = broker.request(request, "demo")
            print(target, params, "->", result["state"])
            if result["state"] != expected:
                raise RuntimeError("unexpected decision")
            return result["id"]

        ticket = ask("window", "pending", minutes="5", sessions="docs")
        print("Simulated phone approves a five-minute window for docs")
        broker.decide(*phone.pending, "approve")
        for _ in range(100):
            if broker.store.get(ticket)["state"] == "done":
                break
            time.sleep(.01)
        ask("preview", "done", name="docs")
        ask("preview", "pending", name="release")
        broker.decide(*phone.pending, "deny")
        ask("stop", "done")
        ask("preview", "pending", name="docs")
        broker.decide(*phone.pending, "deny")


if __name__ == "__main__":
    main()
