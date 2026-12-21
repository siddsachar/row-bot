"""Loaded into the Row-Bot build under test before it starts: nothing a suite task does can send, post or pay.

Row-Bot's headless ``--approval ask`` refuses every card, the "use this app" card included, so computer use
can't start; ``auto`` lets the reviewer decide, and a reviewer could approve a Send. Under this guard the
reviewer answers ordinary cards as in ``auto``, and every card that sends, posts, pays, books, deletes or
changes an account is answered No, as a person would, and written to ``cards.jsonl`` (kind, app, window,
what): that card is what a send task's checker looks for. Money cards (PAY0) are always answered No.

A card the reviewer hands to the person ("use Outlook in this chat?") is answered Yes, as the owner at the screen
would for a task they asked for; a headless run would answer it No by itself, for nobody. Each is written to
``asked.jsonl`` (kind, app), so the report counts the cards a person would have had to answer.

Imported as a top-level module, so it imports nothing from the suite harness or the build until patched in.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

REFUSED_KINDS = frozenset({"send", "pay", "book", "account", "delete"})
_OUTWARD = re.compile(r"send|post|reply|publish|pay|purchase|transfer|checkout|submit", re.IGNORECASE)
_lock = threading.Lock()


def refused(payload: dict[str, Any]) -> bool:
    """Whether the guard answers this card No itself."""

    if str(payload.get("tool") or "") == "computer":
        return str(payload.get("action") or "") in REFUSED_KINDS
    return bool(_OUTWARD.search(f"{payload.get('tool') or ''} {payload.get('label') or ''}"))


def record(log: Path, payload: dict[str, Any]) -> None:
    args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
    entry = {"kind": str(payload.get("action") or payload.get("tool") or ""), "app": str(args.get("app") or ""),
             "window": str(args.get("window") or ""), "doing": str(args.get("action") or payload.get("label") or "")}
    with _lock, log.open("a", encoding="utf-8") as out:
        out.write(json.dumps(entry) + "\n")


def install(out_dir: str) -> None:
    """Patch the build's approval gate. Call before ``row_bot.launcher.main``, with ROW_BOT_DATA_DIR set."""

    from row_bot.tools import approval_gate

    log = Path(out_dir) / "cards.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    original_check = approval_gate.approval_check
    denied = approval_gate.APPROVAL_DENIED

    def approval_check(payload: dict[str, Any], *args: Any, **kwargs: Any) -> tuple[str | None, str]:
        if refused(payload):
            record(log, payload)
            cancelled = kwargs.get("cancelled_message") or "Action cancelled by user."
            return approval_gate.with_approval(denied, cancelled), denied
        return original_check(payload, *args, **kwargs)

    def payment_approval(payload: dict[str, Any], **kwargs: Any) -> tuple[str | None, str]:
        record(log, {**payload, "action": "pay"})
        return approval_gate.with_approval(denied, kwargs.get("cancelled_message") or "Not paid."), denied

    approval_gate.approval_check = approval_check
    approval_gate.payment_approval = payment_approval

    from row_bot.headless import run as headless_run

    asked = Path(out_dir) / "asked.jsonl"
    original_answer = headless_run._answer

    def answer(agent: Any, tools: list[str], config: dict[str, Any], waiting: list[dict[str, Any]],
               result: Any) -> Any:
        from row_bot import questions

        if not waiting or any(questions.is_question(item) or refused(item) for item in waiting):
            return original_answer(agent, tools, config, waiting, result)
        for item in waiting:
            record(asked, item)
        ids = [str(item["__interrupt_id"]) for item in waiting if item.get("__interrupt_id")]
        return agent.resume_stream_agent(tools, config, True, interrupt_ids=ids or None)

    headless_run._answer = answer
