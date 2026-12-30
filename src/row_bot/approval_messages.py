from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# A secret after its name: the name, the scheme of an "Authorization: Bearer …", and the value. "hidden (14
# characters)" is what ``_field_value`` writes for one: nothing is left to hide there.
_SECRET_VALUE_RE = re.compile(
    r"(?i)(api[_-]?key|token|secret|password|passwd|authorization)\s*[:=]\s*(?!hidden \(\d)"
    r"([\"']?(?:bearer|basic|token)\s+)?([^\s,;]+)"
)


def _clean_text(value: object) -> str:
    return " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split())


def _truncate(text: str, max_chars: int) -> str:
    clean = _clean_text(text)
    if len(clean) <= max_chars:
        return clean
    return clean[: max(0, max_chars - 3)].rstrip() + "..."


def _redact(text: str) -> str:
    return _SECRET_VALUE_RE.sub(lambda m: f"{m.group(1)}={m.group(2) or ''}<redacted>{_closing_quote(m.group(3))}",
                                str(text or ""))


def _closing_quote(value: str) -> str:
    """The quote that ends an argument (``-H "Authorization: Bearer …"``) is no part of its secret."""
    return value[-1] if value[-1:] in ("'", '"') and value.count(value[-1]) == 1 and len(value) > 1 else ""


def _is_a_key(value: str) -> bool:
    """Whether a hidden value looks like a key: one run of 16 or more letters, digits, "-" and "_", a digit among
    them. A path, an address, a word or a command doesn't, and neither does a short or odd password."""
    return re.fullmatch(r"(?=\D*\d)[A-Za-z0-9][A-Za-z0-9_-]{15,}", value, re.ASCII) is not None


def _hides_more(text: str) -> bool:
    """Whether what ``_redact`` hides in *text* may be something the person must see: anything but a key right after
    its name. After "NAME= " or on the next line a shell runs even that."""
    return any(not _is_a_key(found.group(3).removesuffix(_closing_quote(found.group(3)) or "\0"))
               or re.search(r"=\s|[\r\n]", found.group(0)) for found in _SECRET_VALUE_RE.finditer(text))


def sanitize_approval_reason(value: object, *, max_chars: int = 180) -> str:
    """Return compact, display-safe model-authored approval copy."""

    return _truncate(_redact(value), max_chars)


def reviewer_reason(item: object) -> str:
    """Under Auto, the reviewer's reason for asking the person about one interrupt (empty otherwise)."""

    review = item.get("review") if isinstance(item, Mapping) else None
    if not isinstance(review, Mapping) or review.get("decision") != "ask":
        return ""
    if item.get("person_only") or review.get("by") == "rule":
        # The person's own rule (Always ask me, an incognito chat's memory) or the level's, not the reviewer (U19).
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


@dataclass(frozen=True)
class ApprovalText:
    """All a request says, line by line, for a place outside its own card (a chat app). ``whole``: nothing of it was
    cut on the way here. Only a request that is shown whole may be approved there."""

    lines: tuple[tuple[str, str], ...]  # ("lead" or "said", its words)
    whole: bool = True

    @property
    def text(self) -> str:
        return "\n".join(words if kind == "lead" else f"  {words}" for kind, words in self.lines)


def _flat(text: object) -> str:
    return " ".join(str(text or "").replace("\\n", " ").split()).casefold()


def _names(text: str, words: str) -> bool:
    """Whether *text* names these words by themselves, not as part of a longer word, name or path ("notes.txt" in
    "notes.txt.bak"). The app's rule for what an approval says (``approvalSays``)."""
    wanted = _flat(words)
    return bool(wanted) and re.search(
        r"(?:^|[\s\"'“”‘’`()\[\]{},;:=])" + re.escape(wanted)
        + r"(?:[.?!…]*$|[.?!…]*[\s\"'“”‘’`()\[\]{},;:])", _flat(text)) is not None


# Row-Bot's own signs that a text went on past what it kept.
_CUT = re.compile(r"\s*(?:…|\.{3})?\s*\((?:cut here: )?[\d,]+ characters in all\)|…|\.{3}")
_BY_NAME_ONLY = re.compile(r"^Also sent: |^And \d+ more actions that don't fit", re.MULTILINE)


def _strings(value: object) -> list[str]:
    if isinstance(value, Mapping):
        return [text for item in value.values() for text in _strings(item)]
    if isinstance(value, (list, tuple, set)):
        return [text for item in value for text in _strings(item)]
    return [value] if isinstance(value, str) and value.strip() else []


def _inside(said: str, start: int, end: int, value: str) -> bool:
    """Whether this part of *said* belongs to a *value* that stands there by itself, so its "…" is the person's own.
    One of dots alone ("." or "...") proves nothing."""
    if not re.search(r"\w", value):
        return False
    at = said.find(value)
    while at >= 0:
        if at <= start and end <= at + len(value) and not (at and said[at - 1].isalnum() and value[0].isalnum()):
            return True
        at = said.find(value, at + 1)
    return False


def _cut_text(said: str, args: Mapping[str, object]) -> bool:
    """Whether *said* was cut where nothing else shows the rest. What an argument holds isn't a cut (its own "…"),
    and an argument that was cut there is listed whole beside it."""
    values = _strings(args)
    if _BY_NAME_ONLY.search(said) and not args:
        return True
    held = [_flat(value) for value in values]
    for mark in _CUT.finditer(said):
        if any(_inside(said, *mark.span(), value) for value in values):
            continue
        before = _flat(said[:mark.start()])[-24:]
        if not before or not any(before in value for value in held):
            return True
    return False


def _unnamed(said: str, args: Mapping[str, object]) -> list[str]:
    """The settings a request carries that *said* doesn't name, whole, one labelled entry each; a secret stays hidden,
    and one left empty isn't said."""
    lines = []
    for key, value in args.items():
        if value is None or value in ("", [], {}, ()):
            continue
        shown, label = _field_value(key, value), _field_label(key)
        flat = _flat(said)
        if f"{_flat(label)}: {_flat(shown)}" in flat or f"{key}={value!r}".casefold() in flat:
            continue
        if isinstance(value, str) and _names(said, value):
            continue
        if isinstance(value, (list, tuple, set)) and all(isinstance(item, str) and _names(said, item)
                                                         for item in value):
            continue
        block = "\n" in shown or len(shown) > _BLOCK
        lines.append(f"{label}:\n{shown}" if block else f"{label}: {shown}")
    return lines


# What an item carries that no card shows: names, codes and ids, the words of its buttons, what a standing rule or an
# answer is bound to, and what only the Auto reviewer reads. Any other key is said (``_beside``) or the item isn't
# whole.
_NEVER_SHOWN = frozenset({
    "tool", "name", "label", "type", "id", "__interrupt_id", "tool_call_id", "call_id", "action", "approve_verb",
    "after_no", "grant_kind", "first_in_chat", "always_allow", "binding", "person_only", "folder_path", "review_files",
    "x_post_files", "external_discovery_active", "command_covers"})
_SAID_ELSEWHERE = frozenset({"description", "question", "args", "actions", "folder", "risk_class", "risk", "review",
                             "approval_reason", "reason"})


def _some(value: object) -> bool:
    return value is not None and value is not False and value not in ("", [], {}, ())


def _take(source: Mapping[str, Any], *keys: str) -> tuple[list[str], bool]:
    """These parts of a card, as words, and whether they are all it holds."""
    return ([str(source.get(key) if _some(source.get(key)) else "").strip() for key in keys],
            not any(_some(value) for key, value in source.items() if key not in keys))


def _each(value: object) -> tuple[list[Mapping[str, Any]], bool]:
    """The entries of a card's list, and whether all of them can be read."""
    entries = value if isinstance(value, (list, tuple)) else [value] if _some(value) else []
    read = [entry for entry in entries if isinstance(entry, Mapping)]
    return read, len(read) == len(entries)


def _files_say(value: object) -> tuple[list[str], bool]:
    files, whole = _each(value)
    names = [str(entry.get("name") or "") for entry in files]
    return [f"File: {name}" for name in names if name], whole and all(names)


def _dollars(value: float, *, floor: bool = False) -> str:
    return ("$0.01" if floor else "under $0.01") if value < 0.01 else f"${value:.2f}"


def _price_says(price: Mapping[str, Any]) -> tuple[list[str], bool]:
    """A paid call's price in the card's words: "Price: About $0.40 (OpenAI's list price)"."""
    (status, _low, _high, basis), whole = _take(price, "status", "low_usd", "high_usd", "basis")
    low, high = price.get("low_usd"), price.get("high_usd")
    if status != "known" or not all(isinstance(value, (int, float)) for value in (low, high)):
        return ["Price unknown (Row-Bot has no list price for this model)"], whole
    words = (f"About {_dollars(low, floor=True)}–{_dollars(high)}" if _dollars(low) != _dollars(high)
             else "Under $0.01" if low < 0.01 else f"About {_dollars(low)}")
    return [f"Price: {words}" + (f" ({basis})" if basis else "")], whole


def _change_says(change: Mapping[str, Any]) -> tuple[list[str], bool]:
    """A change of a setting or of a kept item's field, both values in full."""
    (label, where, before, after, *_rest), whole = _take(change, "label", "where", "before", "after", "href", "tier",
                                                         "action")
    long = "\n" in before + after or len(before) + len(after) > _BLOCK
    said = (f"{label}: {before} → {after}" if before and not long else
            f"{label}, before:\n{before}\n{label}, after:\n{after or '(empty)'}" if before else
            f"{label}:\n{after}" if long else f"{label}: {after or '(empty)'}")
    return [said, *([where] if where else [])], whole and bool(label)


def _keep_says(keep: Mapping[str, Any]) -> tuple[list[str], bool]:
    """What keeping a sandbox's item changes here, every field in full, and what isn't copied."""
    (_name, _kind, item, *_rest), whole = _take(keep, "name", "kind", "item", "new", "changes", "notes")
    lines = [item]
    changes, read = _each(keep.get("changes"))
    for change in changes:
        said, all_there = _change_says(change)
        lines += said
        whole = whole and all_there
    notes = keep.get("notes") or []
    lines += [str(note) for note in (notes if isinstance(notes, (list, tuple)) else [notes])]
    return lines, whole and read and bool(changes)


def _post_says(post: Mapping[str, Any]) -> tuple[list[str], bool]:
    """What goes out on X, and as whom."""
    (_id, username, name, action, text, _target, url, target_text, _limit, when, _media), whole = _take(
        post, "account_id", "username", "name", "action", "text", "target_id", "target_url", "target_text", "limit",
        "post_at", "media")
    lines = [f"On X: {action}", f"Account: {name} (@{username})" if name else f"Account: @{username}", text]
    if target_text:
        lines.append(f"The post it {'deletes' if action == 'delete' else 'answers'}:\n{target_text}")
    files, read = _files_say(post.get("media"))
    whole = whole and (action == "post" or bool(url or target_text))  # Which post it deletes, answers or quotes.
    return [*lines, url, f"Goes out at {when.replace('T', ' ')}" if when else "", *files], whole and read


def _payment_says(payment: Mapping[str, Any]) -> tuple[list[str], bool]:
    (total, how, warning, _items), whole = _take(payment, "total", "how", "warning", "items")
    items, read = _each(payment.get("items"))
    return [*(f"{entry.get('name')}: {entry.get('price')}" for entry in items), f"Total: {total}", how,
            warning], whole and read


def _sandbox_says(sandbox: Mapping[str, Any]) -> tuple[list[str], bool]:
    (name, action, hint), whole = _take(sandbox, "name", "action", "hint")
    return [f"Sandbox: {name}", action, hint], whole


def _setup_says(setup: Mapping[str, Any]) -> tuple[list[str], bool]:
    """A tool to turn on. A folder is chosen on the card itself, so that one waits for the app."""
    (kind, label, url, _folders), whole = _take(setup, "kind", "label", "repo_url", "folders")
    return [label, url], whole and kind == "tool" and not setup.get("folders")


def _rule_card_says(card: Mapping[str, Any]) -> tuple[list[str], bool]:
    """The card of the person's own "Always ask me" rule."""
    (action, destination, account, text, _media), whole = _take(card, "action", "destination", "account", "text", "media")
    files, read = _files_say(card.get("media"))
    return [action, f"To: {destination}" if destination else "", f"Account: {account}" if account else "", text,
            *files], whole and read


def _memory_says(memory: Mapping[str, Any]) -> tuple[list[str], bool]:
    """The exact text a helper asks to save (N11)."""
    (text,), whole = _take(memory, "text")
    return [text], whole and bool(text)


def _file_change_says(change: Mapping[str, Any]) -> tuple[list[str], bool]:
    """How much a file changes: what the stored card knows. Its text comes from memory (``_file_change_text``)."""
    _counts, whole = _take(change, "added", "removed")
    parts = [f"{verb} {count:,} line{'' if count == 1 else 's'}" for verb, key in (("adds", "added"), ("removes", "removed"))
             if isinstance(count := change.get(key), int) and count > 0]
    counted = all(isinstance(change.get(key, 0), int) for key in ("added", "removed"))
    return [f"It {' and '.join(parts)}."] if parts else [], whole and counted


def _file_change_text(item: Mapping[str, Any]) -> tuple[list[str], bool]:
    """What a waiting card's file would change, as commands' text goes to a chat app: all of it, or there is no
    Approve there. Nothing of an incognito chat's file is sent, nor is there any after Row-Bot restarted."""
    from row_bot import waiting_changes

    words = waiting_changes.words_of(str(item.get("binding") or ""), incognito=False)
    if words is None:
        return ["What changes in the file can't be shown here."], False
    return ["\n\n".join(words)], True


_PARTS = {"file_change": _file_change_says, "memory_save": _memory_says, "price": _price_says, "change": _change_says, "sandbox_keep": _keep_says, "x_post": _post_says,
          "payment": _payment_says, "sandbox": _sandbox_says, "setup": _setup_says, "card": _rule_card_says}


def _beside(item: Mapping[str, Any]) -> tuple[list[str], bool]:
    """What an item's card shows beside its description and arguments, and whether that is all: a key nothing here
    knows means that the person may not see something, so the item isn't whole."""
    lines: list[str] = []
    whole = True
    for key, value in item.items():
        if key == "whole":  # The card itself says whether it shows everything.
            whole = whole and value is True
            continue
        if key in _NEVER_SHOWN or key in _SAID_ELSEWHERE or not _some(value):
            continue
        if key in _PARTS and isinstance(value, Mapping):
            said, all_there = _PARTS[key](value)
            if key == "file_change":
                text, shown = _file_change_text(item)
                said, all_there = [*said, *text], all_there and shown
        elif key == "changed":
            said, all_there = ["This changed since you were last asked."], value is True
        elif key == "file_changes":  # Only that the description is a file's difference.
            said, all_there = [], value is True
        elif key == "app_only":
            said, all_there = [], False  # A real payment: only the person approves it, and only in the app.
        elif key == "incomplete":
            said, all_there = [], False  # Computer use couldn't read or had to cut some of it, and its text says so.
        elif key in {"scope", "consequence", "origin_and_path"} and isinstance(value, str):
            said, all_there = [f"Page: {value}" if key == "origin_and_path" else value], True
        else:
            said, all_there = [], False
        lines += said
        whole = whole and all_there
    return [line for line in lines if line], whole


def _said(item: Mapping[str, Any]) -> tuple[str, Mapping[str, object]]:
    """An action's own words, an app's call with every field in full, and its arguments."""
    raw = item.get("args")
    args: Mapping[str, object] = raw if isinstance(raw, Mapping) else {"input": raw} if raw else {}
    said = str(item.get("description") or item.get("reason") or "").strip()
    if args and (short := approval_fields(args)) and short in said:  # An app's call: every field, none shortened.
        said = said.replace(short, approval_fields(args, max_chars=sum(map(len, _strings(args))) * 2 + 100_000))
    return said, args


# A text the action carries that its card must not leave out unsaid: longer than any name, path or setting.
_LONG_TEXT = 180


def said_in_full(item: Mapping[str, Any]) -> tuple[str, bool]:
    """An action's own words for Review in the app, and whether nothing is missing from them. When Row-Bot shortened
    them (an email's body, a long argument), or they leave out a long text the action carries, that follows in full."""
    said, args = _said(item)
    if is_cut(said):
        return "\n".join([said, *_unnamed(said, args)]), not _cut_text(said, args)
    if item.get("file_change"):  # Its text is shown as the change.
        return said, True
    card = "\n".join([said, *_strings({key: value for key, value in item.items() if key != "args"})])
    if any(len(value) > _LONG_TEXT and not _names(card, value) for value in _strings(args)):
        return "\n".join([said, *_unnamed(card, args)]), True
    return said, True


def is_cut(text: str) -> bool:
    """Whether *text* shows a sign that Row-Bot shortened it. Dots of the person's own only mean one tap more."""
    return bool(_BY_NAME_ONLY.search(text) or _CUT.search(text))


def _item_words(item: Mapping[str, Any]) -> tuple[list[str], bool]:
    """What one action does, in all its words, and whether they are all there."""
    said, args = _said(item)
    question = str(item.get("question") or "").strip()
    lines = [question] if question and not _names(said, question) else []
    if said:
        lines.append(said)
    lines.extend(_unnamed("\n".join(lines), args))
    actions = item.get("actions") or []
    more = [str(entry) for entry in (actions if isinstance(actions, (list, tuple)) else [actions])
            if str(entry or "").strip()]
    beside, whole = _beside(item)
    lines.extend(entry for entry in [*more, *beside] if not _names("\n".join(lines), entry))
    folder = re.split(r"[\\/]", str(item.get("folder") or "").rstrip("\\/"))[-1]
    if folder:
        lines.append(f"Runs in {folder}")
    risk = str(item.get("risk_class") or item.get("risk") or "").casefold()
    if risk in {"high", "critical"}:
        lines.append(f"{risk.capitalize()} risk")
    # An argument said as "hidden (14 characters)" is held to the same rule as a secret in a text.
    whole = whole and all(_is_a_key(str(value)) for key, value in args.items() if _is_hidden(key, value))
    return lines, whole and not _cut_text("\n".join([question, said, *more]), args)


def approval_words(items: object) -> ApprovalText:
    """All that the actions asked together say, each in full (``ApprovalText``)."""
    lines: list[tuple[str, str]] = []
    whole = True
    for item in items if isinstance(items, list) else [items]:
        if not isinstance(item, Mapping):
            lines.append(("lead", str(item)))
            whole = whole and not _cut_text(str(item), {})
            continue
        memory = item.get("memory_save")
        if isinstance(memory, Mapping) and memory.get("text"):
            # A memory write in an incognito chat (N11): the exact text, the person's alone to save.
            whole = whole and _beside({key: value for key, value in item.items() if key != "memory_save"})[1]
            lines += [("lead", str(item.get("question") or "Save to memory?")), ("said", str(memory["text"]))]
            continue
        lines.append(("lead", f"⚠️ {item.get('tool', item.get('name', 'Unknown tool'))} needs your approval:"))
        words, all_there = _item_words(item)
        lines += [("said", line) for line in words]
        whole = whole and all_there
        # Under Auto: why the reviewer asked rather than approving it.
        if note := reviewer_note(item):
            lines.append(("said", note))
    return ApprovalText(tuple(lines), whole)


def helper_words(payload: Mapping[str, Any] | None) -> ApprovalText:
    """All that a helper's (or a parent agent's) request says, from its stored payload, with secrets hidden: never
    the short notice ``compact_message`` writes."""
    data = dict(payload or {})
    items = _interrupt_items(data.get("interrupts")) if data.get("interrupts") else []
    title = str(data.get("title") or "Approval required.")
    lines = [("lead", _redact(title))]
    whole = not _hides_more(title)
    if not items:  # A request that kept only its short notice.
        kept = [str(data.get(key) or "") for key in ("reason", "raw_action")]
        lines += [("said", _redact(f"{label}: {words}")) for label, words in zip(("Reason", "Action"), kept) if words]
        whole = whole and not any(words.endswith(("...", "…")) or _hides_more(words) for words in kept)
        return ApprovalText(tuple(lines), whole)
    for item in items:
        if len(items) > 1:
            lines.append(("lead", f"⚠️ {item.get('tool') or item.get('name') or 'An action'}:"))
        words, all_there = _item_words(item)
        whole = whole and all_there
        why = next((str(source[key]).strip() for source in (item, item.get("args")) if isinstance(source, Mapping)
                    for key in ("approval_reason", "reason") if str(source.get(key) or "").strip()), "")
        if why and not _names("\n".join(words), why):
            words.append(f"Reason: {why}")
        if note := reviewer_note(item):
            words.append(note)
        whole = whole and not any(map(_hides_more, words))
        lines += [("said", _redact(line)) for line in words]
    return ApprovalText(tuple(lines), whole)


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


def _is_hidden(key: object, value: object) -> bool:
    words = _key_words(key)
    return bool(_SECRET_WORDS & set(words) or "api key" in " ".join(words)) and value not in (None, "")


def _field_value(key: object, value: object) -> str:
    if _is_hidden(key, value):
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
    return shown.rstrip(" .,;:!?") + "…"  # "good…", never "good.…"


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
