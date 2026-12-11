"""A fake ``link-cli`` for the deterministic tests (PAY5): never Stripe, never the network, never real money.

``install(folder, monkeypatch)`` writes a ``link-cli`` shim (``link-cli.cmd`` on Windows) that runs this file
with the test's Python, puts it first on PATH and returns a ``FakeLink`` whose state file the program reads:
whether the person is signed in, what Link answers each ``retrieve`` with, and the one-time card. Every run's
arguments are appended to ``calls``. Run as a program it is the CLI itself. It answers as link-cli 1.7.1 does, one
object in a JSON list; ``shape="object"`` answers the bare object.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

# Stripe's published test card: never a real card.
TEST_CARD = {"number": "4242424242424242", "cvc": "314", "exp_month": 12, "exp_year": 2030,
             "billing_address": {"name": "Sam Doe", "postal_code": "94107"}}
STATE_ENV = "ROW_BOT_FAKE_LINK_STATE"


class FakeLink:
    def __init__(self, path: Path) -> None:
        self.path = path

    def state(self) -> dict:
        return json.loads(self.path.read_text(encoding="utf-8"))

    def set(self, **values) -> None:
        state = self.state()
        state.update(values)
        self.path.write_text(json.dumps(state), encoding="utf-8")

    @property
    def calls(self) -> list[list[str]]:
        return self.state()["calls"]


def install(folder: Path, monkeypatch, **state) -> FakeLink:
    folder.mkdir(parents=True, exist_ok=True)
    state_path = folder / "fake-link-state.json"
    initial = {"authenticated": True, "statuses": ["pending_approval", "approved"], "card": TEST_CARD,
               "fail": [], "calls": [], "shape": "list"}
    initial.update(state)
    state_path.write_text(json.dumps(initial), encoding="utf-8")
    script = Path(__file__).resolve()
    if os.name == "nt":
        (folder / "link-cli.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        shim = folder / "link-cli"
        shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        shim.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv(STATE_ENV, str(state_path))
    return FakeLink(state_path)


def _main(argv: list[str]) -> int:
    path = Path(os.environ[STATE_ENV])
    state = json.loads(path.read_text(encoding="utf-8"))
    state["calls"].append(argv)
    path.write_text(json.dumps(state), encoding="utf-8")
    words = [arg for arg in argv if not arg.startswith("--")]
    command = " ".join(words[:2])
    if command in state["fail"]:
        print("something went wrong", file=sys.stderr)
        return 1
    answer: dict
    if command == "auth status":
        answer = {"authenticated": state["authenticated"]}
    elif command == "auth login":
        answer = {"verification_url": "https://link.example/device", "phrase": "brave-otter-42",
                  "_next": {"command": "link-cli auth status"}}
    elif command == "auth logout":
        state["authenticated"] = False
        answer = {"ok": True}
    elif command == "spend-request create":
        answer = {"id": "lsrq_test123", "status": "created", "approval_url": "https://link.example/approve"}
    elif command == "spend-request retrieve":
        statuses = state["statuses"]
        status = statuses.pop(0) if len(statuses) > 1 else statuses[0]
        state["statuses"] = statuses
        answer = {"id": words[2], "status": status}
        if "--include" in argv and status == "approved":
            answer["card"] = state["card"]
    elif command == "spend-request cancel":
        answer = {"id": words[2], "status": "canceled"}
    else:
        print(f"unknown command {command}", file=sys.stderr)
        return 2
    path.write_text(json.dumps(state), encoding="utf-8")
    print(json.dumps([answer] if state.get("shape", "list") == "list" else answer, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
