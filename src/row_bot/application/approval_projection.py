"""Bounded public context for conversation approval prompts."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from row_bot.application.conversation_traces import (
    canonical_tool_name,
    safe_tool_call_args,
    safe_tool_input,
)


_RISK_CLASSES = {"low", "medium", "high", "critical"}
# The approve button of a one-time download's card, named by the tool; its other button reads "Not now".
APPROVE_VERBS = frozenset({"Download", "Install"})
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f]")  # Every control character but a new line and a tab.


def _text(value: Any, maximum: int) -> str:
    return _CONTROLS.sub("", str(value or "").strip()[:maximum])


# What one approval says it does. A longer text says it was cut, and how long it is, so nothing hides past its end.
REASON_CHARS = 16_000
# What one card shows of all its actions together, and how many it can list.
ACTIONS_CHARS = 64_000
ACTIONS_MAX = 200
# The same for Review, which shows all of it. Nothing people ask for is as long as this.
WHOLE_CHARS = 1_000_000
WHOLE_ACTIONS = 5_000
STREAMED_CHARS = 1024
STREAMED_MEMORY = 4096


def _words(value: Any, maximum: int = REASON_CHARS) -> str:
    text = _text(value, len(str(value or "")))
    if len(text) <= maximum:
        return text
    note = f"… (cut here: {len(text):,} characters in all)"
    return text[:maximum - len(note)].rstrip() + note


def listed_actions(actions: list[str], *, whole: bool = False) -> list[str]:
    """Every action on one card: the long ones share what the short ones leave, so a long one never hides another."""
    most = WHOLE_ACTIONS if whole else ACTIONS_MAX
    more = len(actions) - most
    if more > 0:
        actions = [*actions[:most - 1],
                   f"And {more + 1} more actions that don't fit on this card. Approve covers them too."]
    left, share = (WHOLE_CHARS, WHOLE_CHARS) if whole else (ACTIONS_CHARS, REASON_CHARS)
    for count, words in zip(range(len(actions), 0, -1), sorted(actions, key=len)):
        if len(words) > left // count:
            share = min(share, left // count)
            break
        left -= len(words)
    return [_words(words, share) for words in actions]


def _action_words(item: Mapping[str, Any], *, whole: bool = False) -> str:
    """One action of several on a card, saying by itself what it does: its own question or its app, then what is
    sent or run."""
    from row_bot.application.conversation_traces import app_of_tool
    from row_bot.approval_messages import plain_tool_call, said_in_full

    tool = str(item.get("tool") or item.get("name") or "")
    app = app_of_tool(tool, words=True)
    lead = _text(item.get("question"), 240) or (f"{app['name']} · {app['tool']}" if app and app.get("tool") else "")
    said = ((said_in_full(item)[0] if whole else item.get("description") or item.get("reason"))
            or ("" if lead else plain_tool_call(tool, {})))
    return _text("\n".join(part for part in (lead, str(said).strip()) if part), len(lead) + len(str(said)) + 1)


def streamed_context(projected: Mapping[str, Any]) -> dict[str, Any]:
    """The part of a card that is streamed with its turn, small enough for one event whatever the card says. The card
    itself, in full, is read with the approval (its nonce too): nothing is answered from this part."""
    short = {key: value for key, value in projected.items() if key not in {"actions", "sandbox_keep", "x_post", "app_only"}}
    if len(short["reason"]) > STREAMED_CHARS:
        short["reason"] = short["reason"][:STREAMED_CHARS - 1].rstrip() + "…"
    if len(short.get("memory_text") or "") > STREAMED_MEMORY:
        short["memory_text"] = short["memory_text"][:STREAMED_MEMORY - 1].rstrip() + "…"
    return short


# A card from before Row-Bot restarted: a yes to it writes nothing and asks again (``filesystem_tool``).
CHANGE_GONE = ("Row-Bot restarted since it asked, so what changes can't be shown now. Approve, and Row-Bot asks again "
               "with the change before it writes anything.")


def waiting_file_changes(value: Any) -> list[str]:
    """What the files a waiting card is about would change, one entry for each, from memory: the stored card names
    the file only. Read when the person opens the card, and never streamed or kept with it."""
    from row_bot import waiting_changes
    from row_bot.tools.approval_gate import asked_alone

    items = value if isinstance(value, list) else [value]
    alone = asked_alone(items)
    shown: list[str] = []
    for item in items if alone is None else [alone]:
        if not isinstance(item, Mapping) or not isinstance(item.get("file_change"), Mapping):
            continue
        words = waiting_changes.words_of(str(item.get("binding") or ""))
        if words is None:
            lead = [] if len(items) == 1 else [_text(item.get("question"), 240)]
            words = ("\n".join([*lead, CHANGE_GONE]),)
        shown += words
    return shown


# What a card shortens, and Review doesn't.
SHORTENED = ("question", "reason", "actions", "setting_change")


def whole_cut(value: Any, projected: Mapping[str, Any]) -> bool:
    """Whether even Review doesn't have all of it: something was shortened before the card was made."""
    from row_bot.approval_messages import is_cut, said_in_full

    items = [item for item in (value if isinstance(value, list) else [value]) if isinstance(item, Mapping)]
    return (any(not said_in_full(item)[1] or any(is_cut(str(words)) for words in item.get("actions") or ())
                for item in items)
            or len(projected["reason"]) >= WHOLE_CHARS)


def project_approval_context(value: Any, *, fallback_reason: str = "", whole: bool = False) -> dict[str, Any]:
    """Expose only reviewed, size-bounded interrupt metadata. *whole*: for Review, with every word of what is asked."""

    from row_bot.approval_messages import said_in_full
    from row_bot.questions import question_item
    from row_bot.tools.approval_gate import app_only_card, asked_alone

    items = value if isinstance(value, list) else [value]
    alone = asked_alone(items) if question_item(value) is None else None
    if alone is not None:
        # Only the person answers it, so its card is its own: an incognito chat's memory write (N11)
        # is asked as one, whatever else the step asks (B412). The rest ask again once it is answered.
        items = [alone]
    item = next((entry for entry in items if isinstance(entry, Mapping)), {})
    tool_name = _text(item.get("tool") or item.get("name"), 180)
    action_label = canonical_tool_name(tool_name) if tool_name else "Requested action"
    # One yes covers every action asked together, so the card names each of them.
    actions = listed_actions(
        [_action_words(entry, whole=whole) for entry in items if isinstance(entry, Mapping)] if len(items) > 1 else
        [str(entry) for entry in item.get("actions") or [] if _words(entry)], whole=whole)
    reason = _words(
        "\n".join(f"{number}. {words}" for number, words in enumerate(actions, 1))
        or (said_in_full(item)[0] if whole else item.get("description") or item.get("reason"))
        or fallback_reason
        or "This action requires approval under the current policy.",
        WHOLE_CHARS if whole else REASON_CHARS,
    )
    risk = _text(item.get("risk_class") or item.get("risk"), 32).casefold()
    if risk not in _RISK_CLASSES:
        risk = "unknown"
    scope = _text(item.get("scope") or item.get("consequence"), 1024)
    if not scope:
        scope = (
            f"{len(items)} requested actions will be resolved together."
            if len(items) > 1
            else "Only this requested action will be resolved."
        )
    requesting_trace_id = _text(
        item.get("tool_call_id")
        or item.get("call_id")
        or item.get("id")
        or item.get("__interrupt_id"),
        256,
    )
    from row_bot.approval_messages import reviewer_reason

    shown = safe_tool_call_args(item.get("args"))
    shown.pop("scripts_app", None)  # The step's note that its command scripts a Mac app, never an argument (T29).
    projected: dict[str, Any] = {
        "action_label": action_label,
        "reason": reason,
        "risk_class": risk,
        "scope": scope,
        "safe_argument_summary": "" if actions else safe_tool_input(shown),
        "requesting_trace_id": requesting_trace_id,
    }
    if actions:
        projected["actions"] = actions
    if len(items) == 1 and item.get("file_changes") is True:
        projected["file_changes"] = True  # Its text is a file's difference, or one for each file: shown as code.
    if item.get("changed") is True:  # Asked again: what the person answered a moment ago is no longer what it asks.
        projected["changed"] = True
    asked = reviewer_reason(item)
    if asked:  # Under Auto: why the reviewer asked the person rather than approving.
        projected["reviewer_reason"] = _text(asked, 240)
    question = (_words(item.get("question"), WHOLE_CHARS if whole else 240) if len(items) == 1
                else f"Allow these {len(items)} actions?")
    if question:  # Written by the tool (never the model), e.g. naming the local address it opens.
        projected["question"] = question
    verb = item.get("approve_verb") if len(items) == 1 else None
    if verb in APPROVE_VERBS:  # A one-time download's card, by the tool: "Download" or "Install", and "Not now".
        projected["approve_verb"] = verb
    # The folder a command runs in, by its name only, never its path (U7).
    folder = re.split(r"[\\/]", _text(item.get("folder"), 1024).rstrip("\\/"))[-1][:120] if len(items) == 1 else ""
    if folder:
        projected["folder"] = folder
    memory = item.get("memory_save") if len(items) == 1 else None
    memory_text = _words(memory.get("text"), WHOLE_CHARS) if isinstance(memory, Mapping) else ""
    if memory_text:
        # A memory write in an incognito chat (N11): the exact text, Save or Don't save, the person's alone.
        # No reviewer was asked: the card says why in its own question.
        projected["memory_text"] = memory_text
        projected.pop("reviewer_reason", None)
    # Turning on a tool the work needs reads as a setup card ("Turn on …"),
    # and a code folder to use or a repository to clone as a folder card
    # where the person picks the folder (B277).
    from row_bot.application.conversation_traces import app_of_tool
    # A tool this runtime didn't issue still names its app in words, never as a raw name (B388).
    app = app_of_tool(tool_name, words=True) if len(items) == 1 else None
    if app:  # Shown with its logo and name, so the person knows which app is asking.
        projected["app"] = app
    change = item.get("change")
    if isinstance(change, Mapping) and len(items) == 1 and tool_name == "row_bot_update_setting":
        card = _setting_change_card(change, whole=whole)
        if card:  # The change in words, with its row (self system).
            projected["setting_change"] = card
    sandbox = item.get("sandbox") if len(items) == 1 else None
    if isinstance(sandbox, Mapping) and _text(sandbox.get("name"), 80):
        # What one of the person's sandboxes waits on (SB5): the card names the sandbox, with its hint.
        projected["sandbox"] = {"name": _text(sandbox.get("name"), 80), "hint": _text(sandbox.get("hint"), 160),
                                "action": _text(sandbox.get("action"), 180)}
    keep = _sandbox_keep_card(item.get("sandbox_keep")) if len(items) == 1 else None
    if keep:  # Keeping a sandbox's item here (X2): what would change, field by field.
        projected["sandbox_keep"] = keep
    price = _price_card(item.get("price")) if len(items) == 1 else None
    if price:  # A paid picture or video: what it costs, roughly (D4).
        projected["price"] = price
    payment = _payment_card(item.get("payment")) if len(items) == 1 and item.get("person_only") else None
    if payment:  # The payment card (PAY0): its total, how Row-Bot pays, and a warning when one applies.
        projected["payment"] = payment
    if app_only_card({"interrupts": items}):
        projected["app_only"] = True  # A real payment, whatever its card shows: only the person approves it.
    setup = item.get("setup")
    if isinstance(setup, Mapping) and len(items) == 1:
        projected_setup = _setup_card(setup)
        if projected_setup:
            projected["setup"] = projected_setup
    post = item.get("x_post")
    if isinstance(post, Mapping) and len(items) == 1 and tool_name == "x_post":
        card = _x_post_card(post)
        if card:  # Exactly what goes out on X, and as whom (N7): the text is never cut.
            projected["x_post"] = card
    # Row-Bot's question with options (N4): its card asks it, answered by the person alone. An action asked
    # beside it in the same step is never answered with it; it asks again for itself once this is answered.
    asked = question_item(value)
    if asked is not None:
        projected.update({
            "action_label": "Row-Bot has a question",
            "reason": _text(asked["questions"][0]["question"], 1024),
            "changed": asked.get("changed") is True,
            "scope": "Only this question.",
            "safe_argument_summary": "",
            "requesting_trace_id": _text(asked.get("__interrupt_id"), 256),
            "questions": asked["questions"],
        })
        for key in ("app", "reviewer_reason", "actions", "question"):
            projected.pop(key, None)
    return projected


_DIGITS = re.compile(r"^[0-9]{1,20}$")
_HANDLE = re.compile(r"^[A-Za-z0-9_]{1,50}$")
_TARGET_URL = re.compile(r"^https://x\.com/[A-Za-z0-9_]+/status/[0-9]+$")
_THUMBNAIL = re.compile(r"^data:image/jpeg;base64,[A-Za-z0-9+/=]+$")
_SLOT = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d)?$")
_POST_FILE = re.compile(r"^(xpost:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})?$")
_MIME = re.compile(r"^([a-z]+/[A-Za-z0-9.+-]{1,100})?$")


def _x_post_card(post: Mapping[str, Any]) -> dict[str, Any] | None:
    """An X post's card as the tool wrote it, checked field by field; None if any key fact is off."""
    account_id, username = str(post.get("account_id") or ""), str(post.get("username") or "")
    action = post.get("action")
    target_id = str(post.get("target_id") or "")
    target_url = str(post.get("target_url") or "")
    if (not _DIGITS.fullmatch(account_id) or not _HANDLE.fullmatch(username)
            or action not in {"post", "reply", "quote", "delete"}
            or (target_id and not _DIGITS.fullmatch(target_id)) or (target_url and not _TARGET_URL.fullmatch(target_url))
            or not isinstance(post.get("text"), str) or len(post["text"]) > 25000):
        return None
    media = []
    for entry in post.get("media") if isinstance(post.get("media"), list) else []:
        if not isinstance(entry, Mapping) or len(media) == 4:
            return None  # A card that can't show every file it sends isn't shown at all.
        thumbnail = str(entry.get("thumbnail") or "")
        size = entry.get("size")
        if (not _text(entry.get("name"), 256) or not isinstance(size, int) or isinstance(size, bool) or size < 0
                or not re.fullmatch(r"[0-9a-f]{12}", str(entry.get("sha256") or ""))
                or entry.get("kind") not in {"image", "gif", "video"}):
            return None
        ref, mime = str(entry.get("ref") or ""), str(entry.get("mime") or "")
        media.append({"name": _text(entry.get("name"), 256), "size": size, "sha256": entry["sha256"],
                      "kind": entry["kind"],
                      "thumbnail": thumbnail if len(thumbnail) <= 32768 and _THUMBNAIL.fullmatch(thumbnail) else "",
                      # What opens it full size while the card waits, and a video with nothing to hear.
                      "ref": ref if _POST_FILE.fullmatch(ref) else "", "mime": mime if _MIME.fullmatch(mime) else "",
                      "silent": entry.get("silent") is True})
    limit = post.get("limit")
    return {"account_id": account_id, "username": username, "name": _text(post.get("name"), 80), "action": action,
            "text": post["text"], "target_id": target_id, "target_url": target_url,
            "target_text": str(post.get("target_text") or "")[:25000], "media": media,
            "limit": limit if isinstance(limit, int) and not isinstance(limit, bool) and 0 <= limit <= 25000 else 0,
            "post_at": str(post.get("post_at") or "") if _SLOT.fullmatch(str(post.get("post_at") or "")) else ""}


_SETTINGS_HREF = re.compile(r"^/settings/[A-Za-z0-9/?=&#._:-]{0,189}$")


def _setting_change_card(change: Mapping[str, Any], *, whole: bool = False) -> dict[str, Any] | None:
    """A setting change as its card shows it, checked field by field; None without a name or new value."""
    most = WHOLE_CHARS if whole else 240
    label, after = _text(change.get("label"), 120), _words(change.get("after"), most)
    if not label or not after:
        return None
    href = _text(change.get("href"), 200)
    card = {"label": label, "where": _text(change.get("where"), 200),
            "href": href if _SETTINGS_HREF.fullmatch(href) else "",
            "before": _words(change.get("before"), most), "after": after}
    action = change.get("action")
    if isinstance(action, Mapping) and not card["before"]:
        # An action (nothing it was): its card asks "{after}?" with its own verb, never one guessed from words.
        words = {"verb": _text(action.get("verb"), 40), "doing": _text(action.get("doing"), 160),
                 "declined": _text(action.get("declined"), 240)}
        if all(words.values()):
            card["action"] = words
    return card


def _sandbox_keep_card(keep: Any) -> dict[str, Any] | None:
    """A keep preview as its card shows it, checked; None without a sandbox, a kind or an item."""
    if not isinstance(keep, Mapping) or keep.get("kind") not in {"workflow", "skill", "agent"}:
        return None
    name, item = _text(keep.get("name"), 80), _text(keep.get("item"), 160)
    # In full: the person approves every word of it (the tool refuses a change too big for one card).
    changes = [{"label": _text(change.get("label"), 60), "before": _text(change.get("before"), 16000),
                "after": _text(change.get("after"), 16000)}
               for change in keep.get("changes") or [] if isinstance(change, Mapping)][:200]
    if not name or not item:
        return None
    notes = [_text(note, 300) for note in keep.get("notes") or [] if _text(note, 300)][:8]
    return {"name": name, "kind": keep["kind"], "item": item, "new": keep.get("new") is True,
            "changes": [change for change in changes if change["label"]], "notes": notes}


def _price_card(price: Any) -> dict[str, Any] | None:
    """A paid call's price as its card shows it, checked; None when there is none to show."""
    if not isinstance(price, Mapping):
        return None
    if price.get("status") == "unknown":
        return {"status": "unknown"}
    low, high = price.get("low_usd"), price.get("high_usd")
    if price.get("status") != "known" or not all(
            isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 100_000
            for value in (low, high)) or low > high:
        return None
    return {"status": "known", "low_usd": float(low), "high_usd": float(high),
            "basis": _text(price.get("basis"), 160)}


def _payment_card(payment: Any) -> dict[str, Any] | None:
    """A payment card's parts, checked; None when it has no total to show."""
    if not isinstance(payment, Mapping):
        return None
    total = _text(payment.get("total"), 64)
    if not total:
        return None
    items = [{"name": _text(entry.get("name"), 120), "price": _text(entry.get("price"), 64)}
             for entry in payment.get("items") or [] if isinstance(entry, Mapping)][:20]
    return {"total": total, "how": _text(payment.get("how"), 320), "warning": _text(payment.get("warning"), 320),
            "items": [entry for entry in items if entry["name"] and entry["price"]]}


def _setup_card(setup: Mapping[str, Any]) -> dict[str, Any] | None:
    kind = setup.get("kind")
    label = _text(setup.get("label"), 120)
    if not label or kind not in {"tool", "folder", "clone"}:
        return None
    if kind == "tool":
        return {"kind": "tool", "label": label}
    if kind == "clone":
        repo_url = _text(setup.get("repo_url"), 2048)
        return {"kind": "clone", "label": label, "repo_url": repo_url} if repo_url else None
    raw = setup.get("folders")
    folders = []
    for entry in raw if isinstance(raw, list) else []:
        if len(folders) == 8:
            break
        if not isinstance(entry, Mapping):
            continue
        folder = {"resource_id": _text(entry.get("resource_id"), 256), "name": _text(entry.get("name"), 120),
                  "revision": _text(entry.get("revision"), 128)}
        if folder["resource_id"] and folder["name"]:
            folders.append(folder)
    return {"kind": "folder", "label": label, "folders": folders}
