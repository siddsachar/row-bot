"""Revisioned access to the retained thread draft owner, shared by both clients."""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from row_bot.application.client_platform import ClientPlatformError, _COMMAND_LOCK

# conversation -> (draft revision the server consumed, digest of what was sent)
_CONSUMED: dict[str, tuple[str, str]] = {}

# How long the window that asked for an incognito chat's waiting text may take to say it has it.
HAND_OVER_SECONDS = 60.0
# conversation -> (the claim of the window it was given to, until when no other gets it)
_GIVEN: dict[str, tuple[str, float]] = {}
# conversation -> the claims of the windows that have it: an answer that was lost is given again
_TAKEN: dict[str, set[str]] = {}


def _digest(text: str, attachment_refs: list[str]) -> str:
    return hashlib.sha256(json.dumps([text.strip(), list(attachment_refs)]).encode()).hexdigest()


def consume_admitted_draft(service: Any, conversation_id: str, text: str, attachment_refs: list[str]) -> bool:
    """A message the server admitted is no longer a draft (B151).

    The client clears its draft once the send is confirmed, but that clear
    can be lost (the page lost its server, a reload): the message and its
    files then came back as a draft and sending it again duplicated it. The
    server clears the draft itself when it admits the same text and files,
    and remembers that, so a save of the sent text still in flight stays
    ignored and an edit based on it continues from the empty draft.
    """
    from row_bot import threads
    with threads.checkpoint_mutation(conversation_id):
        current = read_draft(service, conversation_id)
        refs = [str(item.get("attachment_ref") or "") for item in current["attachments"]]
        if not current["text"].strip() and not refs:
            return False
        # The sent text had any pasted key removed (V17): the draft it was typed in still has it.
        from row_bot.pasted_keys import scrub
        if (scrub(current["text"]).text.strip() != scrub(str(text or "")).text.strip()
                or refs != list(attachment_refs)):
            return False
        threads.delete_thread_draft(conversation_id)
        _CONSUMED[conversation_id] = (current["revision"], _digest(current["text"], refs))
        return True


def read_draft(service: Any, conversation_id: str) -> dict:
    from row_bot import threads
    from row_bot.application.conversation_search import _require_readable
    _require_readable(service, conversation_id)
    value = threads.load_thread_draft(conversation_id) or {}
    text = str(value.get("text") or "")
    attachments = value.get("attachments") or []
    revision = _revision(text, attachments)
    waiting = threads.waiting_draft(conversation_id) is not None
    _require_readable(service, conversation_id)
    return {"conversation_id": conversation_id, "revision": revision, "text": text, "attachments": attachments,
            "waiting": waiting}


def _revision(text: str, attachments: list) -> str:
    return hashlib.sha256(json.dumps([text, attachments], sort_keys=True).encode()).hexdigest()


def hand_over(service: Any, conversation_id: str, claim: str, kept: str = "", validate: Any = None) -> dict:
    """Give an incognito chat's waiting text to one window, once.

    The first window to ask gets the text; Row-Bot deletes its copy only when that window says, with the text's
    revision in ``kept``, that it holds it. A window that doesn't within ``HAND_OVER_SECONDS`` loses its turn and
    the text waits on, so a page that fails half-way loses nothing. A window shows the text once it is ``taken``.
    """
    from row_bot import threads
    from row_bot.application.conversation_search import _require_readable
    with _COMMAND_LOCK, threads.checkpoint_mutation(conversation_id):
        if validate:
            validate()
        _require_readable(service, conversation_id)
        if threads._thread_write_blocked(conversation_id):
            raise ClientPlatformError("conversation_deleting")
        answer = {"conversation_id": conversation_id, "status": "none", "revision": "", "text": "",
                  "attachments": []}
        waiting = threads.waiting_draft(conversation_id)
        if waiting is None:
            _GIVEN.pop(conversation_id, None)
            if kept:
                # Deleted already. After a restart nobody knows for whom: better there twice than lost.
                taken = _TAKEN.get(conversation_id)
                answer["status"] = "taken" if not taken or claim in taken else "elsewhere"
            return answer
        text, attachments = str(waiting.get("text") or ""), waiting.get("attachments") or []
        revision = _revision(text, attachments)
        given = _GIVEN.get(conversation_id)
        if given and given[0] != claim and time.monotonic() < given[1]:
            return {**answer, "status": "elsewhere"}
        if kept:
            if kept != revision:
                return {**answer, "status": "elsewhere"}
            threads.delete_thread_draft(conversation_id)
            if threads.waiting_draft(conversation_id) is not None:
                raise ClientPlatformError("draft_save_failed")
            _GIVEN.pop(conversation_id, None)
            _TAKEN.setdefault(conversation_id, set()).add(claim)
            return {**answer, "status": "taken"}
        _GIVEN[conversation_id] = (claim, time.monotonic() + HAND_OVER_SECONDS)
        return {**answer, "status": "yours", "revision": revision, "text": text, "attachments": attachments}


def save_draft(service: Any, conversation_id: str, value: dict, validate: Any = None) -> dict:
    from row_bot import threads
    from row_bot.application.attachments import inspect_attachment
    with _COMMAND_LOCK, threads.checkpoint_mutation(conversation_id):
        if validate:
            validate()
        if (threads.incognito_state(conversation_id).incognito
                or threads.waiting_draft(conversation_id) is not None):
            # Its unsent text stays in the window it was written in, which keeps it on this answer.
            raise ClientPlatformError("draft_incognito")
        previous = read_draft(service, conversation_id)
        if any(not ref.startswith(conversation_id + ":") for ref in value["attachment_refs"]):
            raise ClientPlatformError("action_denied")
        attachments = [inspect_attachment(ref) for ref in value["attachment_refs"]]
        if previous["text"] == value["text"] and previous["attachments"] == attachments:
            return previous
        consumed = _CONSUMED.get(conversation_id)
        if (consumed is not None and value["expected_revision"] == consumed[0]
                and not previous["text"] and not previous["attachments"]):
            if _digest(value["text"], list(value["attachment_refs"])) == consumed[1]:
                return previous  # The sent message's own save, arriving late.
            # An edit made from the draft that was just sent continues here.
        elif previous["revision"] != value["expected_revision"]:
            raise ClientPlatformError("draft_revision_conflict")
        if threads._thread_write_blocked(conversation_id):
            raise ClientPlatformError("conversation_deleting")
        threads.save_thread_draft(conversation_id, value["text"], source="unified_client", attachments=attachments)
        _CONSUMED.pop(conversation_id, None)
        result = read_draft(service, conversation_id)
        if result["text"] != value["text"] or result["attachments"] != attachments:
            raise ClientPlatformError("draft_save_failed")
    # The person is typing (or dictating, or attaching) in a chat: that is use (L-3), as sending is.
    from row_bot.memory_extraction import mark_user_activity

    mark_user_activity("typing")
    return result
