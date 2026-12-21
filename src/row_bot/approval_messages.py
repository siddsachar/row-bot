from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

_SECRET_VALUE_RE = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|passwd|authorization)\s*[:=]\s*([^\s,;]+)"
)


def _clean_text(value: object) -> str:
    return " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split())


def _truncate(text: str, max_chars: int) -> str:
    clean = _clean_text(text)
    if len(clean) <= max_chars:
        return clean
    return clean[: max(0, max_chars - 3)].rstrip() + "..."


def _redact(text: str) -> str:
    return _SECRET_VALUE_RE.sub(lambda m: f"{m.group(1)}=<redacted>", str(text or ""))


def sanitize_approval_reason(value: object, *, max_chars: int = 180) -> str:
    """Return compact, display-safe model-authored approval copy."""

    return _truncate(_redact(value), max_chars)


def reviewer_reason(item: object) -> str:
    """Under Auto, the reviewer's reason for asking the person about one interrupt (empty otherwise)."""

    review = item.get("review") if isinstance(item, Mapping) else None
    if not isinstance(review, Mapping) or review.get("decision") != "ask":
        return ""
    if item.get("person_only"):
        # The person's own rule (Always ask me, an incognito chat's memory), not the reviewer (U19).
        return ""
    return sanitize_approval_reason(review.get("reason"), max_chars=200)


def reviewer_note(item: object) -> str:
    """"The reviewer asked you: …" for an interrupt the Auto reviewer handed to the person."""

    reason = reviewer_reason(item)
    return f"The reviewer asked you: {reason}" if reason else ""


def _first_mapping(value: object) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if isinstance(value, list):
        for item in value:
            if isinstance(item, Mapping):
                return item
    return {}


def _interrupt_items(interrupts: object) -> list[dict[str, Any]]:
    items = interrupts if isinstance(interrupts, list) else [interrupts]
    result: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, Mapping):
            result.append(dict(item))
        elif item is not None:
            result.append({"description": str(item)})
    return result


def _tool_action(tool: str, label: str) -> str:
    tool_name = str(tool or "").strip()
    label_text = str(label or "").strip()
    if tool_name in {"run_command", "shell"}:
        return "run a command"
    if tool_name == "developer_run_command":
        return "run a Developer command"
    if tool_name in {"developer_apply_patch"}:
        return "apply a patch"
    if tool_name in {"developer_write_file"}:
        return "write a file"
    if tool_name in {
        "developer_create_branch",
        "developer_switch_branch",
        "developer_commit_changes",
        "developer_push_current_branch",
        "developer_fast_forward_merge",
    }:
        return "update Git"
    if tool_name == "developer_create_pull_request":
        return "open a pull request"
    if label_text:
        lowered = label_text[:1].lower() + label_text[1:]
        return lowered
    return "continue"


def _reason_from_item(item: Mapping[str, Any]) -> str:
    for key in ("approval_reason", "reason", "summary"):
        reason = sanitize_approval_reason(item.get(key))
        if reason:
            return reason
    args = item.get("args")
    if isinstance(args, Mapping):
        for key in ("approval_reason", "reason", "summary"):
            reason = sanitize_approval_reason(args.get(key))
            if reason:
                return reason
    desc = sanitize_approval_reason(item.get("description"), max_chars=220)
    if desc:
        return desc
    return ""


def _raw_action_from_item(item: Mapping[str, Any]) -> str:
    args = item.get("args")
    if isinstance(args, Mapping):
        command = args.get("command")
        if command:
            return _truncate(_redact(command), 500)
        path = args.get("path")
        if path:
            return _truncate(_redact(path), 500)
        branch = args.get("branch_name")
        if branch:
            return _truncate(_redact(branch), 500)
        message = args.get("message")
        if message:
            return _truncate(_redact(message), 500)
        summary = args.get("summary")
        if summary:
            return _truncate(_redact(summary), 500)
    desc = item.get("description")
    if desc:
        return _truncate(_redact(desc), 500)
    return ""


def normalize_interrupts(
    interrupts: object,
    *,
    source_label: str = "",
    agent_run_id: str = "",
    parent_thread_id: str = "",
) -> dict[str, Any]:
    """Normalize LangGraph interrupt payloads for durable approval display."""

    items = _interrupt_items(interrupts)
    first = _first_mapping(items)
    source = _truncate(source_label or "Child Agent", 80)
    tool = str(first.get("tool") or first.get("name") or "").strip()
    label = str(first.get("label") or "").strip()
    if len(items) > 1:
        action = f"continue with {len(items)} actions"
    else:
        action = _tool_action(tool, label)
    title = f"{source} needs approval to {action}."
    reason = _reason_from_item(first)
    raw_action = _raw_action_from_item(first)
    from row_bot.questions import question_item

    asked = question_item(items)
    if asked is not None:
        # A helper's question (N4) is asked, not approved: the notice names the question.
        title, reason, raw_action = f"{source} has a question: {asked['questions'][0]['question']}", "", ""
    # A memory write of an incognito chat (N11) goes to the person alone: no reviewer asked, as on its card.
    note = "" if isinstance(first.get("memory_save"), Mapping) else reviewer_note(first)
    return {
        "kind": "agent_run",
        "source_label": source,
        "title": title,
        "reason": reason,
        "reviewer_note": note,
        "tool": tool,
        "action_label": label,
        "raw_action": raw_action,
        "agent_run_id": str(agent_run_id or ""),
        "parent_thread_id": str(parent_thread_id or ""),
        "interrupts": items,
    }


def payload_from_row(row: Mapping[str, Any] | None) -> dict[str, Any]:
    if not row:
        return {}
    raw = row.get("approval_payload_json")
    if isinstance(raw, Mapping):
        payload = dict(raw)
    elif isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            payload = dict(loaded) if isinstance(loaded, Mapping) else {}
        except Exception:
            payload = {}
    else:
        payload = {}
    if not payload:
        payload = {
            "title": _clean_text(row.get("message") or "Approval required."),
            "reason": "",
            "raw_action": "",
            "source_label": _clean_text(row.get("source_label") or row.get("task_name") or "Approval"),
        }
    return payload


def compact_message(payload: Mapping[str, Any] | None, *, max_chars: int = 420) -> str:
    data = dict(payload or {})
    title = _truncate(data.get("title") or "Approval required.", 160)
    reason = sanitize_approval_reason(data.get("reason"), max_chars=180)
    raw_action = _truncate(_redact(data.get("raw_action") or ""), 180)
    parts = [title]
    if reason and reason.lower() not in title.lower():
        parts.append(f"Reason: {reason}")
    note = sanitize_approval_reason(data.get("reviewer_note"), max_chars=220)
    if note:
        parts.append(note)
    if raw_action:
        tool = str(data.get("tool") or "").strip()
        label = "Command" if tool in {"run_command", "developer_run_command", "shell", "start_process"} else "Action"
        parts.append(f"{label}: {raw_action}")
    return _truncate("\n".join(parts), max_chars)


def channel_message(payload: Mapping[str, Any] | None, *, max_chars: int = 420) -> str:
    return compact_message(payload, max_chars=max_chars)


def readable_value(value: object, nested: bool = False) -> str:
    """A structured argument in words: ``[{"sku": "A1", "qty": 2}]`` reads "sku A1, qty 2". Every key and value
    is kept, an empty one too (it is still sent: it can clear a field); only the code punctuation goes, and a
    list item holding a separator is quoted."""
    if isinstance(value, Mapping):
        text = ", ".join(f"{str(key).replace('_', ' ')} {readable_value(item, True)}" for key, item in value.items())
        return f"({text})" if nested else text
    if isinstance(value, (list, tuple, set)):
        items = list(value)
        structured = any(isinstance(item, (Mapping, list, tuple, set)) for item in items)
        text = ("; " if structured else ", ").join(
            f'"{item}"' if isinstance(item, str) and ("," in item or ";" in item) else readable_value(item)
            for item in items)
        return f"({text})" if nested and structured else text
    if isinstance(value, bool):
        return "yes" if value else "no"
    return "empty" if value is None else str(value)


# A key whose value is a secret: an approval says one is sent, never what it is.
_SECRET_WORDS = {"password", "passwd", "secret", "token", "authorization", "credential", "credentials", "apikey"}
_ACRONYMS = {"id", "ids", "url", "urls", "uri", "api", "ip", "sql", "html", "json", "csv", "pdf", "sku"}
_BLOCK = 80  # A longer value, or one over several lines, starts on its own line under its label.


def _key_words(key: object) -> list[str]:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(key)).replace("_", " ").replace("-", " ").lower().split()


def _field_label(key: object) -> str:
    text = " ".join(word.upper() if word in _ACRONYMS else word for word in _key_words(key))[:64]
    return text[:1].upper() + text[1:] or "Value"


def _field_value(key: object, value: object) -> str:
    words = _key_words(key)
    if (_SECRET_WORDS & set(words) or "api key" in " ".join(words)) and value not in (None, ""):
        return f"hidden ({len(str(value)):,} characters)"
    if not isinstance(value, str):
        return readable_value(value)
    text = "".join(c for c in value.replace("\r\n", "\n").replace("\r", "\n") if c in "\n\t" or ord(c) >= 32)
    return text.strip("\n").rstrip() or "empty"


def approval_fields(args: Mapping[str, object], *, max_chars: int = 1000) -> str:
    """An app tool's call in words for its approval card (B332): one labelled line per argument ("Title: Daily
    summary crashes"), and a long or multi-line value (a Markdown body) under its label with its own line
    breaks, never an escaped dump of the call. Every argument given is named, so nothing that will be sent goes
    unmentioned: when they don't all fit in ``max_chars`` the longest values are shortened alike, each saying
    how long it is in all. Short values come first, so a long body never pushes them out of sight. An argument
    left unset (None) is not part of the call."""
    fields = [(_field_label(key), _field_value(key, value)) for key, value in args.items() if value is not None]
    if not fields:
        return ""
    fields = ([f for f in fields if "\n" not in f[1] and len(f[1]) <= _BLOCK]
              + [f for f in fields if "\n" in f[1] or len(f[1]) > _BLOCK])
    labels, values = [label for label, _ in fields], [value for _, value in fields]
    block = ["\n" in value or len(value) > _BLOCK for value in values]

    def render(shown: list[str]) -> str:
        return "\n".join(f"{label}:\n{value}" if own_line else f"{label}: {value}"
                         for label, value, own_line in zip(labels, shown, block))

    def capped(cap: int) -> list[str]:
        return [value if len(value) <= cap else f"{value[:cap].rstrip()}… ({len(value):,} characters in all)"
                for value in values]

    text = render(values)
    if len(text) <= max_chars:
        return text
    low, high = 0, max(len(value) for value in values)
    while low < high:  # The most of each long value that lets every argument show.
        middle = (low + high + 1) // 2
        if len(render(capped(middle))) <= max_chars:
            low = middle
        else:
            high = middle - 1
    text = render(capped(low))
    if len(text) <= max_chars:
        return text
    # More arguments than the card can show values for: the first ones with short values, the rest by name.
    lines, rest = [], list(labels)
    for label, value in zip(labels, capped(24)):
        line = f"{label}: {' '.join(value.split())}"
        if sum(len(kept) + 1 for kept in lines) + len(line) > max_chars // 2:
            break
        lines.append(line)
        rest.pop(0)
    if rest:
        lines.append("Also sent: " + ", ".join(rest))
    text = "\n".join(lines)
    return text if len(text) <= max_chars else text[: max_chars - 1].rstrip() + "…"


def excerpt(text: object, *, lines: int = 4, max_chars: int = 320) -> str:
    """The opening of a long text for a card (an email's body): its first lines, cut with "…" when there's more.
    The whole text stays in the card's details."""
    whole = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    shown = "\n".join(whole.split("\n")[:lines]).rstrip()
    if len(shown) > max_chars:
        shown = shown[:max_chars].rstrip()
    if len(shown) >= len(whole):
        return shown
    # Cut at a line's end, the line is whole: the mark stands apart from its full stop.
    return shown + (" …" if whole[len(shown):][:1].isspace() else "…")


def plain_tool_call(tool: str, args: object, *, label: str = "", max_chars: int = 220) -> str:
    """A tool call in words for an approval message, never a Python dump of its arguments (B312).

    "mcp_riverside_shop_save_purchase_orders" with three orders reads "Save purchase orders
    (riverside shop): 3 orders"."""
    name = str(tool or "").strip()
    words = str(label or "").strip()
    if not words or words == name:
        server = ""
        if name.startswith("mcp_"):
            server, _, name = name[4:].partition("_") if "_" in name[4:] else ("", "", name[4:])
        words = name.replace("_", " ").strip().capitalize() or "Run a tool"
        if server:
            # The server's name can itself contain "_"; keep the last verb phrase readable.
            parts = name.split("_")
            for split in range(1, len(parts)):
                if parts[split] in {"save", "get", "list", "create", "update", "delete", "send", "read", "add",
                                    "remove", "set", "run", "post", "write"}:
                    server = "_".join([server, *parts[:split]])
                    words = " ".join(parts[split:]).capitalize()
                    break
            words = f"{words} ({server.replace('_', ' ')})"
    details = []
    if isinstance(args, Mapping):
        for key, value in list(args.items())[:3]:
            key_words = str(key).replace("_", " ")
            if isinstance(value, (list, tuple)):
                details.append(f"{len(value)} {key_words}")
            elif isinstance(value, Mapping):
                details.append(key_words)
            elif value not in (None, ""):
                details.append(f"{key_words} {_truncate(_redact(value), 40)}")
        if len(args) > 3:
            details.append("…")
    return _truncate(f"{words}: {', '.join(details)}" if details else words, max_chars)
