"""What a waiting card for a file would change, for as long as the card waits.

A card's payload is stored: in the chat's checkpoint, the approval's row, the activity log. A file's text belongs in
none of them, so the card says only which file, and its text is kept here, in this process's memory, until the person
answers. It is read when the person opens the card (``application.approval_projection.waiting_file_changes``) and
when the card goes to a chat app. When Row-Bot restarts it is gone: the card says so, and a yes to it asks again with
the change (``filesystem_tool``).
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
import threading
from typing import Any, TypeVar

# A longer change isn't shown at all: the card gives the file's size instead.
MOST_CHARS = 1_000_000
_MOST_CARDS = 100
_MOST_KEPT = 32_000_000


@dataclass(frozen=True)
class _Waiting:
    conversation: str
    words: tuple[str, ...]


_Answer = TypeVar("_Answer")
_LOCK = threading.Lock()
_WAITING: OrderedDict[tuple[str, str], _Waiting] = OrderedDict()  # By tool call and the card's binding.


def keep(call: str, binding: str, words: Sequence[str], *, conversation: str = "") -> None:
    """Keep what *call*'s card (bound to *binding*) changes, instead of what an earlier card of the call did."""
    with _LOCK:
        for key in [key for key in _WAITING if key[0] == call]:
            del _WAITING[key]
        _WAITING[(call, binding)] = _Waiting(conversation, tuple(words))
        while len(_WAITING) > 1 and (len(_WAITING) > _MOST_CARDS or sum(
                len(text) for entry in _WAITING.values() for text in entry.words) > _MOST_KEPT):
            _WAITING.popitem(last=False)


def words_of(binding: str, *, incognito: bool = True) -> tuple[str, ...] | None:
    """What the card bound to *binding* changes; None when it isn't known (any more), or, with *incognito* False,
    when an incognito chat asks."""
    with _LOCK:
        entry = next((entry for (_call, bound), entry in _WAITING.items() if bound == binding), None)
    if entry is None:
        return None
    if not incognito and _incognito(entry.conversation):
        return None
    return entry.words


def _incognito(conversation: str) -> bool:
    """Whether *conversation*, or a chat that started it as its helper, is incognito now."""
    from row_bot.agent_runs import get_agent_run_for_thread
    from row_bot.threads import incognito_state

    seen: set[str] = set()
    while conversation and conversation not in seen:
        if incognito_state(conversation).incognito:
            return True
        seen.add(conversation)
        conversation = str((get_agent_run_for_thread(conversation) or {}).get("parent_thread_id") or "")
    return False


def done(call: str) -> None:
    """*call*'s card was answered."""
    with _LOCK:
        for key in [key for key in _WAITING if key[0] == call]:
            del _WAITING[key]


def end_chat(conversation: str) -> None:
    """The conversation was deleted: what its cards showed goes with it."""
    with _LOCK:
        for key in [key for key, entry in _WAITING.items() if entry.conversation == conversation]:
            del _WAITING[key]


def ask_showing(card: dict[str, Any], show: Callable[[], Sequence[str]], ask: Callable[[dict[str, Any]], _Answer],
                *, asks: bool = True) -> tuple[_Answer, bool]:
    """*ask* with *card* (bound to its change), which shows what *show* gives for as long as it waits; *asks*: whether
    the person may be asked at this level. Also whether the answer is to a card that couldn't show it, one from before
    Row-Bot restarted: a yes to that one is a yes to nothing."""
    from row_bot.agent_budget import current_tool_call_id
    from row_bot.tool_outputs import current_thread_id
    from row_bot.tools.approval_gate import answers_card

    binding, conversation = str(card["binding"]), str(current_thread_id() or "")
    call = f"{conversation}:{current_tool_call_id() or binding}"
    words = words_of(binding)
    unseen = words is None and answers_card(card)
    if words is None and asks:
        words = tuple(show())
    if words is not None:
        keep(call, binding, words, conversation=conversation)
    # When it asks, the call stops here and runs again after the answer: until then the text stays.
    answer = ask({**card, "file_change": counts(words or ())})
    done(call)
    return answer, unseen


def counts(words: Sequence[str]) -> dict[str, int]:
    """How many lines a change adds and removes: all that the stored card says of it."""
    rows = [row for text in words for row in _rows(text)]
    return {"added": sum(row.startswith("+") for row in rows), "removed": sum(row.startswith("-") for row in rows)}


def _rows(text: str) -> list[str]:
    lines = text.split("\n")
    first = next((at for at, line in enumerate(lines) if line.startswith("@@")), len(lines))
    return lines[first:]

