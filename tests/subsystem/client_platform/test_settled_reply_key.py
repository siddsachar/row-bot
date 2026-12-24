"""A saved answer keeps the key of the live row it replaced (``live_row_id``), so a client keeps it in place.

A streamed answer is a live row (``assistant:live:<pass>:<segment>``) until its saved message replaces it
(``assistant:checkpoint:<message>``). Keyed by its own id, a client drew the answer anew as it settled: a video
playing in it started again. The server says which live row each saved answer replaced, from what it holds in
memory only: a saved answer read in afresh has none.
"""
from __future__ import annotations

from langchain_core.messages import AIMessage
import pytest

from row_bot.api.v1.schemas import TranscriptRow
from row_bot.projection.conversation import ConversationProjection
from tests.contracts.client_platform.test_headless_lifecycle import platform, submit
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, fixture_id

# ruff: noqa: F401, F811 -- the imported pytest fixture is requested by name.

pytestmark = pytest.mark.subsystem

CHAT = "conversation-a"
ASKED = {"id": "user:submission:asked", "message_id": "asked", "role": "user",
         "blocks": [{"type": "text", "text": "Show me the clip."}], "tool_call_ids": [], "tool_call_id": ""}


def _saved(message_id: str, text: str, **extra) -> dict:
    return {"id": f"assistant:checkpoint:{message_id}", "message_id": message_id, "role": "assistant",
            "blocks": [{"type": "text", "text": text}], "tool_call_ids": [], "tool_call_id": "", **extra}


def _stream(projection: ConversationProjection, segment: str, text: str) -> str:
    row_id = f"assistant:live:pass:{segment}"
    projection.publish(CHAT, "transcript.delta", {
        "pass_id": "pass", "segment_id": segment, "row_id": row_id,
        "render_revision": str(projection.revision(CHAT) + 1), "public_text_delta": text})
    return row_id


def _keys(projection: ConversationProjection) -> dict[str, str | None]:
    return {row["id"]: row.get("live_row_id") for row in projection.snapshot(CHAT)["rows"]}


def test_a_streamed_answer_once_saved_carries_the_live_row_it_replaced(platform):
    native_id = fixture_id("saved-answer")
    fake = ScriptedAgentStream((("token", "Here is the clip."),
                               CheckpointCommit((AIMessage(content="Here is the clip.", id=native_id),), native_id),
                               ("done", "Here is the clip.")))
    handle = platform.registry.get(submit(platform, fake)["execution_id"])
    assert handle.producer_done.wait(10)

    streamed = {event["payload"]["row_id"] for event in platform.projection.events_since(CHAT, "0")["events"]
                if event["type"] == "transcript.delta"}
    rows = platform.snapshot(CHAT)["rows"]
    answer = next(row for row in rows if row["id"] == "assistant:checkpoint:" + native_id)
    assert streamed == {answer["live_row_id"]} and answer["live_row_id"].startswith("assistant:live:")
    assert not any(row["id"] == answer["live_row_id"] for row in rows), "the live row is gone, not shown twice"
    assert TranscriptRow.model_validate(answer).live_row_id == answer["live_row_id"]
    # The person's own message keeps its id as it is saved: it needs no key.
    assert next(row for row in rows if row["role"] == "user").get("live_row_id") is None

    # A server that starts again (or a projection read in afresh) remembers nothing: the saved id is the key.
    platform.projection = ConversationProjection("restarted-epoch")
    assert all(row.get("live_row_id") is None for row in platform.snapshot(CHAT)["rows"])


def test_two_live_rows_saved_as_one_answer_key_it_by_the_first():
    projection = ConversationProjection("epoch")
    projection.install_rows(CHAT, "c1", [ASKED])
    first = _stream(projection, "one", "Here is ")
    second = _stream(projection, "two", "Here is the clip.")
    rows = [ASKED, _saved("answer", "Here is the clip.")]

    projection.install_rows(CHAT, "c2", rows, settle=(first, True), settled_as="assistant:checkpoint:answer")
    projection.settle_live(CHAT, second, adopted=False, settled_as="assistant:checkpoint:answer")

    assert _keys(projection) == {"user:submission:asked": None, "assistant:checkpoint:answer": first}


def test_a_live_row_retired_as_its_saved_twin_keys_that_answer():
    projection = ConversationProjection("epoch")
    projection.install_rows(CHAT, "c1", [ASKED])
    live = _stream(projection, "one", "Here is the clip.")
    # Saved a moment before Row-Bot binds the two: the same words, twice in this turn; the first one takes it.
    rows = [ASKED, _saved("earlier", "Here is the clip."), _saved("again", "Here is the clip.")]

    projection.install_rows(CHAT, "c2", rows)

    assert _keys(projection) == {"user:submission:asked": None, "assistant:checkpoint:earlier": live,
                                 "assistant:checkpoint:again": None}


def test_a_live_row_saved_as_no_row_shown_keys_nothing():
    projection = ConversationProjection("epoch")
    projection.install_rows(CHAT, "c1", [ASKED])
    beyond = _stream(projection, "one", "A step.")
    unsaved = _stream(projection, "two", "Nothing kept.")
    rows = [ASKED, _saved("answer", "Here is the clip.")]

    # Its saved message is not among the rows read in (further up, or out of the bound), or it has none.
    projection.install_rows(CHAT, "c2", rows, settle=(beyond, False), settled_as="assistant:checkpoint:elsewhere")
    projection.settle_live(CHAT, unsaved, adopted=False)

    assert _keys(projection) == {"user:submission:asked": None, "assistant:checkpoint:answer": None}


def test_a_key_goes_with_its_saved_row():
    projection = ConversationProjection("epoch")
    projection.install_rows(CHAT, "c1", [ASKED])
    live = _stream(projection, "one", "Here is the clip.")
    projection.install_rows(CHAT, "c2", [ASKED, _saved("answer", "Here is the clip.")], settle=(live, True),
                            settled_as="assistant:checkpoint:answer")
    assert _keys(projection)["assistant:checkpoint:answer"] == live

    # The answer was removed (an edit and resend): a later answer with its id would not inherit the key.
    projection.install_rows(CHAT, "c3", [ASKED])
    projection.install_rows(CHAT, "c4", [ASKED, _saved("answer", "Another clip.")])

    assert _keys(projection) == {"user:submission:asked": None, "assistant:checkpoint:answer": None}
