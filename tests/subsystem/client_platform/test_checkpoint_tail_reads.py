"""A chat's last messages are read without walking the ones before them, and never from a stale place.

Each save is a new blob. The reader remembers where the messages of a chat's last read save start, and uses that
only when a later save's messages begin with exactly the same bytes: a save rewritten, compacted, restored or
changed in any way is walked again. Every read here is checked against a whole read of the same save, which
never uses what was remembered.
"""
from __future__ import annotations

from collections.abc import Callable

from langchain_core.messages import AIMessage, HumanMessage
import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform

# ruff: noqa: F401, F811 -- the imported pytest fixture is requested by name.

pytestmark = pytest.mark.subsystem

CHAT = "conversation-a"
TAIL = 20


def _history(count: int) -> list:
    return [(HumanMessage if index % 2 == 0 else AIMessage)(id=f"m{index}", content=f"Message {index}. " * 4)
            for index in range(count)]


def _save(messages: list) -> str:
    from langgraph.checkpoint.base import empty_checkpoint

    from row_bot import threads

    checkpoint = empty_checkpoint()
    checkpoint["channel_values"] = {"messages": list(messages)}
    checkpoint["channel_versions"] = {"messages": f"{len(messages):032d}.0000000000000000"}
    threads.checkpointer.put({"configurable": {"thread_id": CHAT, "checkpoint_ns": ""}}, checkpoint,
                             {"source": "loop", "step": len(messages)}, checkpoint["channel_versions"])
    return checkpoint["id"]


def _read(monkeypatch, *, start: int = -TAIL, revision: str = "") -> tuple[list, int]:
    """The records a read from *start* gives, and the checkpoint nodes it walked past to reach them (not
    the ones it decoded: every read of the same tail decodes the same messages)."""
    from row_bot.runtime.checkpoint_reader import BlobReader, open_checkpoint

    walked, decoding = [0], [0]
    node, message = BlobReader.node, BlobReader.message

    def counted(self, position):
        if not decoding[0]:
            walked[0] += 1
        return node(self, position)

    def decoded(self, position):
        decoding[0] += 1
        try:
            return message(self, position)
        finally:
            decoding[0] -= 1

    monkeypatch.setattr(BlobReader, "node", counted)
    monkeypatch.setattr(BlobReader, "message", decoded)
    with open_checkpoint(CHAT, revision) as reader:
        records = list(reader.records(start=start))
    monkeypatch.setattr(BlobReader, "node", node)
    monkeypatch.setattr(BlobReader, "message", message)
    return records, walked[0]


def _whole(monkeypatch, *, start: int = -TAIL, revision: str = "") -> list:
    """The same records from a whole read of the save (which never uses a remembered place)."""
    records, _ = _read(monkeypatch, start=0, revision=revision)
    return records[start:]


def test_a_longer_chat_reads_its_last_messages_without_walking_the_rest(platform, monkeypatch):
    messages = _history(1500)
    _save(messages)
    _first, cold = _read(monkeypatch)

    _save([*messages, *_history(1503)[1500:]])
    tail, warm = _read(monkeypatch)

    assert tail == _whole(monkeypatch)
    assert [record["message_id"] for _, record in tail][-1] == "m1502"
    assert warm * 4 < cold  # It walks the new messages and its tail, not the 1,500 before.


def _rewritten(messages: list) -> list:  # An earlier message rewritten longer: every later one moves.
    return [messages[0], HumanMessage(id="m1", content="Rewritten, and much longer than before. " * 8), *messages[2:]]


def _edited_in_place(messages: list) -> list:  # Same length, other words: the bytes differ, the places don't.
    return [messages[0], AIMessage(id="m1", content=messages[1].content.replace("Message", "Massage")), *messages[2:]]


def _compacted(messages: list) -> list:  # Compaction: a summary and the last few in place of the rest.
    return [HumanMessage(id="summary", content="Summary of the chat so far."), *messages[-6:]]


def _shortened(messages: list) -> list:  # Its last message taken away.
    return messages[:-1]


def _renamed(messages: list) -> list:  # Identities migrated: same words, other ids.
    return [type(message)(id=f"new-{message.id}", content=message.content) for message in messages]


@pytest.mark.parametrize("change", [_rewritten, _edited_in_place, _compacted, _shortened, _renamed])
def test_a_changed_save_never_reads_from_a_stale_place(platform, monkeypatch, change: Callable[[list], list]):
    messages = _history(300)
    _save(messages)
    assert _read(monkeypatch)[0] == _whole(monkeypatch)

    changed = change(messages)
    _save(changed)
    tail, _ = _read(monkeypatch)

    assert tail == _whole(monkeypatch)
    assert [record["message_id"] for _, record in tail] == [message.id for message in changed[-TAIL:]]


def test_an_older_save_read_after_a_newer_one_reads_its_own_messages(platform, monkeypatch):
    # A restore, or a page of a save before the newest: the newer save's places are never used for it.
    older = _history(300)
    first = _save(older)
    _save(_rewritten([*older, *_history(310)[300:]]))
    _read(monkeypatch)

    tail, _ = _read(monkeypatch, revision=first)

    assert tail == _whole(monkeypatch, revision=first)
    assert [record["message_id"] for _, record in tail] == [message.id for message in older[-TAIL:]]


def test_a_page_from_further_up_reads_the_same_messages(platform, monkeypatch):
    messages = _history(400)
    _save(messages)
    _read(monkeypatch)
    _save([*messages, *_history(404)[400:]])

    page, _ = _read(monkeypatch, start=150)

    assert page == _whole(monkeypatch, start=150)


def _blob(count: int, *, duplicate: bool) -> bytes:
    """A save of *count* stand-in messages; with *duplicate*, its top map names a key twice."""
    import msgpack

    pack = msgpack.packb
    head = [pack("v"), pack(1)] + ([pack("v"), pack(2)] if duplicate else [])
    pairs = len(head) // 2 + 1
    return bytes([0x80 | pairs]) + b"".join(head) + pack("channel_values") + pack({"messages": list(range(count))})


@pytest.mark.parametrize("duplicate", [False, True])
def test_a_save_naming_a_key_twice_is_walked_from_its_first_message(duplicate):
    """Row-Bot never writes a map with one key twice; a save that has one never uses or keeps remembered places."""
    import io

    from row_bot.runtime.checkpoint_reader import BlobReader

    def walk(blob: bytes) -> int:
        walked = [0]
        reader = BlobReader(io.BytesIO(blob), "r", f"duplicates-{duplicate}")
        node = reader.node

        def counted(position):
            walked[0] += 1
            return node(position)

        reader.node = counted
        assert list(reader.records(start=-5)) == []  # Stand-ins: no message to show.
        return walked[0]

    cold = walk(_blob(2000, duplicate=duplicate))
    warm = walk(_blob(2003, duplicate=duplicate))
    assert (warm * 4 >= cold) == duplicate
