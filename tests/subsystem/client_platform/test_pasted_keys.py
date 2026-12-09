"""A key or sign-in code pasted into a chat (V17) never reaches its history, its memory or the model.

Real admission, checkpoint, draft and queue owners; the model is a scripted stream that records what it read.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from tests.contracts.client_platform.test_headless_lifecycle import command, platform  # noqa: F401
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, StreamBarrier, fixture_id

pytestmark = pytest.mark.subsystem

CONVERSATION = "conversation-a"
MODEL = {"provider_id": "fixture", "model_ref": "fixture/model"}
OPENROUTER_KEY = "sk-or-v1-" + "0123456789abcdef" * 4
OPENAI_KEY = "sk-proj-" + "Zx9_" * 10
CODE = "Synthetic4code7Value9#state2X"
OPENROUTER_REMOVED = ("[OpenRouter key removed: Row-Bot kept it out of this chat. To use it, add it in "
                      "Settings › Models]")


def _execute(service, kind: str, label: str, payload: dict) -> dict:
    return service.execute(owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"),
                           target=CONVERSATION, command=command(kind, label, payload))


def _send(service, fake: ScriptedAgentStream, label: str, text: str, read: list[str]) -> dict:
    """Submit ``text``; ``read`` records each text the model is given."""
    def stream(given, *args, **kwargs):
        read.append(given)
        return fake.stream(given, *args, **kwargs)

    service.stream_factory = stream
    service.resume_factory = fake.resume
    return _execute(service, "conversation.submit", label, {
        "submission_id": fixture_id(label), "text": text, "attachment_refs": [], "model_selection": MODEL})


def _answered(label: str, *before):
    native = fixture_id(label + ":assistant")
    return (*before, CheckpointCommit((AIMessage(content="Noted.", id=native),), native), ("done", "Noted."))


def _stored() -> bytes:
    """Every byte this profile keeps on disk: history, drafts, queue, memory and their logs.

    A SQLite ``-shm`` file is only the write-ahead log's index (the rows are in the
    database and its ``-wal``), and Windows refuses to read it while a connection
    holds its locks, so it is left out.
    """
    from row_bot.data_paths import get_row_bot_data_dir

    return b"".join(path.read_bytes() for path in Path(get_row_bot_data_dir()).rglob("*")
                    if path.is_file() and not path.name.endswith("-shm"))


def _user_rows(service) -> list[dict]:
    return [row for row in service.snapshot(CONVERSATION)["rows"] if row["role"] == "user"]


def test_a_pasted_key_never_reaches_history_memory_learning_or_the_model_and_the_chat_says_where_it_goes(
        platform, monkeypatch):  # noqa: F811
    from row_bot import threads
    from row_bot.application.conversation_drafts import read_draft, save_draft

    text = f"Use this for OpenRouter: {OPENROUTER_KEY} and this one {OPENAI_KEY}, thanks"
    from row_bot import learning

    routed: list[str] = []
    real_route = learning.route_turn
    monkeypatch.setattr(learning, "route_turn", lambda **kwargs: routed.append(kwargs["text"]) or real_route(**kwargs))
    threads._THREAD_UI_DIR.mkdir(parents=True, exist_ok=True)
    save_draft(platform, CONVERSATION, {"text": text, "attachment_refs": [],
                                        "expected_revision": read_draft(platform, CONVERSATION)["revision"]})
    read: list[str] = []
    receipt = _send(platform, ScriptedAgentStream(_answered("keys")), "keys", text, read)
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)

    where = ": Row-Bot kept it out of this chat. To use it, add it in Settings › Models]"
    cleaned = f"Use this for OpenRouter: [OpenRouter key removed{where} and this one [OpenAI API key removed{where}, thanks"
    assert read == [cleaned], "the model reads the message without the keys, and where they go instead"
    assert routed == [cleaned], "and so does Learning"
    [human] = [message for message in threads.get_latest_checkpoint_messages(CONVERSATION) if message.type == "human"]
    assert human.content == cleaned
    [row] = _user_rows(platform)
    assert row["kept_out"] == [{"provider_id": "openrouter", "name": "OpenRouter"},
                               {"provider_id": "openai", "name": "OpenAI API"}], "the chat says which, and where"
    assert read_draft(platform, CONVERSATION)["text"] == "", "the draft it was typed in went with it"
    stored = _stored()
    assert OPENROUTER_KEY.encode() not in stored and OPENAI_KEY.encode() not in stored, "nowhere on disk"


def test_a_key_sent_while_a_reply_runs_waits_in_the_queue_without_it(platform):  # noqa: F811
    from row_bot.application import client_queue

    barrier = StreamBarrier()
    read: list[str] = []
    first = _send(platform, ScriptedAgentStream(_answered("first", barrier), _answered("queued")), "first",
                  "Hello", read)
    assert barrier.entered.wait(10)
    try:
        _execute(platform, "conversation.steer", "queued",
                 {"steering_id": fixture_id("queued"), "text": f"Also {OPENROUTER_KEY}"})
        _, staged = client_queue._staged(CONVERSATION)
        assert [message.content for message in staged["messages"]] == [f"Also {OPENROUTER_REMOVED}"]
        assert OPENROUTER_KEY.encode() not in _stored(), "not even while it waits"
    finally:
        barrier.release.set()
    assert platform.registry.get(first["execution_id"]).producer_done.wait(10)
    from row_bot.application.client_platform import _COMMAND_LOCK
    with _COMMAND_LOCK:
        pass
    for handle in platform.registry.active(CONVERSATION):
        assert handle.producer_done.wait(10)
    assert read == ["Hello", f"Also {OPENROUTER_REMOVED}"]
    assert _user_rows(platform)[-1]["kept_out"] == [{"provider_id": "openrouter", "name": "OpenRouter"}]


@pytest.mark.parametrize("waiting", [False, True])
def test_a_sign_in_code_is_kept_out_only_while_a_sign_in_waits_for_it(platform, monkeypatch, waiting):  # noqa: F811
    from row_bot.providers import claude_sign_in

    class SignIns:
        def running(self) -> bool:
            return waiting

    monkeypatch.setattr(claude_sign_in, "_sign_ins", SignIns())
    read: list[str] = []
    receipt = _send(platform, ScriptedAgentStream(_answered("code")), "code", f"  {CODE}\n", read)
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    [row] = _user_rows(platform)
    if waiting:
        assert read == ["[sign-in code removed: Row-Bot kept it out of this chat. Enter it in the sign-in panel]"]
        assert row["kept_out"] == [{"provider_id": "sign_in_code", "name": ""}]
        assert CODE.encode() not in _stored()
    else:
        assert read == [f"  {CODE}\n"], "with no sign-in waiting, a word like this is just a word"
        assert not row.get("kept_out")


def test_only_known_key_shapes_are_removed_and_cleaning_twice_changes_nothing(tmp_path, monkeypatch):
    from row_bot.pasted_keys import KEY_REMOVED, scrub

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))

    shapes = {
        "sk-ant-api03-" + "a1" * 20: "anthropic", OPENROUTER_KEY: "openrouter", OPENAI_KEY: "openai",
        "sk-" + "b2" * 24: "", "AIza" + "c3" * 17 + "c": "google", "xai-" + "d4" * 20: "xai",
        "gsk_" + "e5" * 20: "groq", "ghp_" + "f6" * 18: "", "github_pat_" + "g7" * 20: "", "hf_" + "h8" * 17: "",
        "AKIA" + "J9" * 8: "", "oc_sk_" + "k1" * 20: "opencode_zen",
    }
    names = {"anthropic": "Anthropic API ", "openrouter": "OpenRouter ", "openai": "OpenAI API ", "": "",
             "google": "Google AI API ", "xai": "xAI API ", "groq": "Groq ",
             "opencode_zen": "OpenCode Console "}
    for key, provider in shapes.items():
        cleaned = scrub(f"key: {key}.")
        model_key = provider or key.startswith("sk-")
        expected = (f"[{names[provider]}key removed: Row-Bot kept it out of this chat. To use it, add it in "
                    "Settings › Models]") if model_key else KEY_REMOVED
        assert (cleaned.text, cleaned.removed) == (f"key: {expected}.", (provider,)), key
        assert scrub(cleaned.text) == type(cleaned)(cleaned.text), "cleaning twice changes nothing"
    # Prose and code that only mention a prefix, or have no digit, stay as written.
    for ordinary in ("Ask about task-1234567890abcdefghijk", "sk-short", "my-sk-" + "x" * 30,
                     "We use sk-learn for this", "The sk-ant colony", "sk-ant-colony-optimization-algorithm",
                     "sk-learn-pipeline-for-text-classification", "AWS keys start with AKIA, see the docs",
                     "AKIA1234 is too short", "open hf_model_weights.bin", "gsk_client = Groq(api_key=key)",
                     "ghp_ tokens are GitHub's", "The order 1234-5678-AB is late", "Summarise this: abc123DEF456"):
        assert scrub(ordinary) == type(scrub(ordinary))(ordinary), ordinary
