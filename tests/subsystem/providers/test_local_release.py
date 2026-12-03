"""Row-Bot gives the graphics card back: only its own local models, never while one is answering (5.4.1 A1)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import platform  # noqa: F401

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

QWEN = "model:ollama:qwen3.8:27b"


@pytest.fixture
def card(monkeypatch):
    """A fake Ollama (what it holds, what it was asked to unload), Row-Bot's own llama.cpp server and its chats."""
    from row_bot import local_release, models
    from row_bot.local_runtime import server
    from row_bot.runtime import executions

    ollama = SimpleNamespace(loaded=["qwen3.8:27b", "gemma4:12b"], unloaded=[])

    def http(path, payload=None, *, timeout=4.0):
        assert timeout <= 4.0, "a release never waits long"
        if path == "/api/ps":
            return {"models": [{"name": name} for name in ollama.loaded]}
        assert path == "/api/generate" and payload["keep_alive"] == 0
        ollama.unloaded.append(payload["model"])
        ollama.loaded.remove(payload["model"])
        return {}

    llama = SimpleNamespace(state="stopped", busy=False, stopped=0)

    def release_gpu():
        if llama.busy:
            return False
        llama.state, llama.stopped = "stopped", llama.stopped + 1
        return True

    turns: list[str] = []
    monkeypatch.setattr(models, "_ollama_http_json", http)
    monkeypatch.setattr(models, "get_current_model", lambda: QWEN)
    monkeypatch.setattr(server, "loaded", lambda: [SimpleNamespace(state=llama.state, release_gpu=release_gpu)])
    monkeypatch.setattr(executions, "generation_registry", SimpleNamespace(
        active=lambda: tuple(SimpleNamespace(model_ref=ref) for ref in turns)))
    local_release._forget()
    yield SimpleNamespace(ollama=ollama, llama=llama, turns=turns, release=local_release)
    local_release._forget()


def _used(card, model="qwen3.8:27b"):
    with card.release.answering("ollama", model):
        pass


def test_only_the_ollama_models_this_row_bot_used_are_unloaded(card):
    assert card.release.release_idle_models() == [], "nothing used yet: another app's or profile's models stay"
    _used(card)

    assert card.release.release_idle_models() == [("ollama", "qwen3.8:27b")]
    assert card.ollama.unloaded == ["qwen3.8:27b"] and card.ollama.loaded == ["gemma4:12b"]
    assert card.release.release_idle_models() == [], "not loaded any more: never loaded again just to unload it"


def test_nothing_is_released_where_something_is_being_answered(card):
    _used(card)
    with card.release.answering("ollama", "qwen3.8:27b"):
        assert card.release.release_idle_models() == []
    card.turns.append("")  # A chat on the default model (Ollama's qwen) between two model calls.
    assert card.release.release_idle_models() == []
    card.turns.clear()
    assert card.release.release_idle_models() == [("ollama", "qwen3.8:27b")]


def test_a_chat_on_one_local_runtime_gives_the_card_back_from_the_other(card):
    from row_bot import local_runtime
    llama_ref = f"model:{local_runtime.PROVIDER_ID}:qwen3.5-9b"
    _used(card)
    card.turns.append(llama_ref)

    assert card.release.before_turn(llama_ref) == [("ollama", "qwen3.8:27b")]
    assert card.llama.stopped == 0, "the server the chat is about to use stays"

    card.llama.state = "running"
    card.turns[:] = [QWEN]
    assert card.release.before_turn(QWEN) == [("llamacpp", "qwen3.5-9b")]
    assert card.release.before_turn("model:openai:gpt-5.5") == [], "a cloud chat leaves both alone"


def test_a_busy_llama_server_and_a_failing_ollama_are_left_and_nothing_raises(card, monkeypatch):
    from row_bot import models
    card.llama.state, card.llama.busy = "running", True
    _used(card)
    monkeypatch.setattr(models, "_ollama_http_json", lambda *_a, **_k: (_ for _ in ()).throw(OSError("refused")))

    assert card.release.release_idle_models() == []
    assert card.llama.stopped == 0


def test_a_chat_model_streaming_through_ollama_is_kept_until_it_has_answered(card):
    from langchain_core.messages import HumanMessage

    from row_bot.providers.transports.ollama_local import RowBotChatOllama
    from tests.helpers.fake_ollama import fake_streaming_ollama

    with fake_streaming_ollama(tokens=["Four", "."], model="qwen3.8:27b") as server:
        stream = RowBotChatOllama(model="qwen3.8:27b", base_url=server.url).stream([HumanMessage("2 + 2?")])
        next(stream)
        assert card.release.release_idle_models() == [], "mid-answer: it stays"
        list(stream)

    assert card.release.release_idle_models() == [("ollama", "qwen3.8:27b")]


def test_a_chat_turn_makes_room_for_its_model_before_it_starts(platform, monkeypatch):  # noqa: F811
    from row_bot import local_release
    from tests.contracts.client_platform.test_headless_lifecycle import submit
    from tests.helpers.client_platform_fakes import ScriptedAgentStream

    asked = []
    monkeypatch.setattr(local_release, "before_turn", asked.append)
    receipt = submit(platform, ScriptedAgentStream((("token", "Hi"), ("done", "Hi"))))

    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    assert asked == ["model:fixture:fixture/model"], "the turn's own model, before the model is called"


@pytest.mark.parametrize("hold", ["training_holds", "evaluation_holds"])
def test_nothing_is_released_while_learning_trains_or_checks_a_version_on_the_card(card, monkeypatch, hold):
    import sys

    holding = SimpleNamespace(now=True)
    monkeypatch.setitem(sys.modules, "row_bot.learning.lease", SimpleNamespace(**{hold: lambda: holding.now}))
    _used(card)
    card.llama.state = "running"

    assert card.release.release_idle_models() == []
    assert card.ollama.unloaded == [] and card.llama.stopped == 0
    holding.now = False
    assert card.release.release_idle_models() == [("ollama", "qwen3.8:27b"), ("llamacpp", "")]
