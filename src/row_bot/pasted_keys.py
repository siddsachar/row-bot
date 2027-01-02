"""API keys and sign-in codes pasted into a chat (V17): kept out of its saved history, its memory and the model.

A message is cleaned where it enters the chat, before anything reads or saves it (``scrub``). Every API key of a
known shape is replaced by a note the model reads, saying it was kept out and where it goes instead, so the model
points there rather than asking for it again. A sign-in code has no shape of its own, so it is caught only while a
sign-in Row-Bot started waits for one (Claude's sign-in panel): then a message that is nothing but such a code is
replaced the same way. The chat says under the person's message what it kept out, and where a key goes. Cleaning
is idempotent: a cleaned message cleans to itself.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

# What the model reads in place of what was kept out (reviewed by the Learning chat). A model provider's key says
# where it goes; any other key only that it was kept out.
_KEPT = "Row-Bot kept it out of this chat"
MODEL_KEY_REMOVED = "[{name}key removed: " + _KEPT + ". To use it, add it in Settings › Models]"
KEY_REMOVED = "[key removed: " + _KEPT + "]"
CODE_REMOVED = "[sign-in code removed: " + _KEPT + ". Enter it in the sign-in panel]"
# A key shape that isn't a model provider's (``_SHAPES``).
_NOT_A_MODEL_KEY = "-"
# What ``Cleaned.removed`` names for a sign-in code (a key names its provider, or "").
SIGN_IN_CODE = "sign_in_code"
MAX_KEPT_OUT = 8

# Known key shapes, the more specific first, each with the model provider it signs in to: "" for a model provider's
# key that several providers share the shape of, ``_NOT_A_MODEL_KEY`` for any other service's. Each needs its full
# length in its own alphabet and a digit (``_KEY``), so prose and code that merely mention a prefix stay.
_SHAPES: tuple[tuple[str, str], ...] = (
    ("anthropic", r"sk-ant-[A-Za-z0-9_-]{20,}"),
    ("openrouter", r"sk-or-v1-[A-Za-z0-9]{20,}"),
    ("openai", r"sk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{20,}"),
    ("", r"sk-[A-Za-z0-9_-]{20,}"),
    ("google", r"AIza[0-9A-Za-z_-]{35}"),
    ("xai", r"xai-[A-Za-z0-9]{20,}"),
    ("groq", r"gsk_[A-Za-z0-9]{20,}"),
    ("opencode_zen", r"oc_sk_[A-Za-z0-9_-]{20,}"),
    ("aiapi_network", r"aiapi_[a-z0-9]{20,}"),
    (_NOT_A_MODEL_KEY, r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"),
    (_NOT_A_MODEL_KEY, r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    (_NOT_A_MODEL_KEY, r"hf_[A-Za-z0-9]{30,}"),
    (_NOT_A_MODEL_KEY, r"AKIA[0-9A-Z]{16}"),
)
_KEY = re.compile("(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*[0-9])(?:"
                  + "|".join(f"(?P<k{index}>{shape})" for index, (_, shape) in enumerate(_SHAPES))
                  + ")(?![A-Za-z0-9_-])")
# A pasted sign-in code: one word of code characters with letters and digits (Claude's is ``code#state``).
_CODE = re.compile(r"(?=[^\s]*[0-9])(?=[^\s]*[A-Za-z])[A-Za-z0-9_\-#.~]{8,512}")


@dataclass(frozen=True)
class Cleaned:
    text: str
    # What was kept out, in order, once each: a model key's provider id, "" for any other key, SIGN_IN_CODE.
    removed: tuple[str, ...] = ()


def _sign_in_waiting() -> bool:
    """A sign-in Row-Bot started is open and waits for the code the person pastes (Claude's sign-in panel)."""
    try:
        from row_bot.providers.claude_sign_in import claude_sign_ins

        return claude_sign_ins().running()
    except Exception:
        logger.debug("Couldn't tell whether a sign-in waits for its code", exc_info=True)
        return False


def scrub(text: str) -> Cleaned:
    """``text`` with each pasted API key, and a sign-in code pasted while a sign-in waits for it, removed."""
    value = str(text or "")
    removed: list[str] = []

    def key(match: re.Match[str]) -> str:
        shape = next(_SHAPES[int(name[1:])][0] for name, found in match.groupdict().items() if found)
        provider = "" if shape == _NOT_A_MODEL_KEY else shape
        if provider not in removed:
            removed.append(provider)
        if shape == _NOT_A_MODEL_KEY:
            return KEY_REMOVED
        from row_bot.providers.selection import provider_display_label

        return MODEL_KEY_REMOVED.format(name=f"{provider_display_label(provider)} " if provider else "")

    value = _KEY.sub(key, value)
    if _CODE.fullmatch(value.strip()) and _sign_in_waiting():
        value, removed = CODE_REMOVED, [*removed, SIGN_IN_CODE]
    return Cleaned(value, tuple(removed))


def kept_out(removed: tuple[str, ...] | list[str]) -> list[dict[str, Any]]:
    """What the chat shows under the message: each kind kept out, with a key's provider by name."""
    from row_bot.providers.selection import provider_display_label

    items: list[dict[str, Any]] = []
    for item in list(dict.fromkeys(str(entry) for entry in removed))[:MAX_KEPT_OUT]:
        name = provider_display_label(item) if item and item != SIGN_IN_CODE else ""
        items.append({"provider_id": item, "name": name})
    return items
