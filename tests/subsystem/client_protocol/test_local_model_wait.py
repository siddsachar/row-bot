"""Before a local model's first word, the chat says whether it is loading or reading (P1-6c)."""
from __future__ import annotations

import threading

import pytest
from langchain_core.messages import AIMessage

from row_bot import models
from row_bot.application import model_wait
from tests.contracts.client_platform.test_headless_lifecycle import platform, submit  # noqa: F401
from tests.helpers.client_platform_fakes import CheckpointCommit, ScriptedAgentStream, StreamBarrier, fixture_id

pytestmark = pytest.mark.subsystem


def _seen(model_ref: str, within: float = 2.0) -> list[str]:
    phases: list[str] = []
    published = threading.Event()

    def publish(phase: str) -> None:
        phases.append(phase)
        published.set()

    done = threading.Event()
    model_wait.watch(model_ref, publish, done, poll=0.01)
    published.wait(within)
    done.set()
    return phases


@pytest.mark.parametrize(("in_memory", "phase"), [([], "loading"), (["qwen3.8:27b"], "reading")])
def test_an_ollama_model_loads_when_it_was_not_in_memory_and_reads_when_it_was(monkeypatch, in_memory, phase):
    asked: list[str] = []

    def ollama(path, payload=None, *, timeout=4.0):
        asked.append(path)
        return {"models": [{"name": name, "model": name} for name in in_memory]}

    monkeypatch.setattr(models, "_ollama_http_json", ollama)

    # Said once: Ollama lists a model from its load's start, so only the turn's start tells the two apart.
    assert _seen("model:ollama:qwen3.8:27b") == [phase]
    assert asked == ["/api/ps"]


def test_the_wait_is_said_again_while_it_lasts_for_a_client_that_reads_the_chat_later(monkeypatch):
    monkeypatch.setattr(model_wait, "REPEAT_SECONDS", 0.05)
    monkeypatch.setattr(model_wait, "_probe", lambda model_ref: lambda: "loading")
    phases: list[str] = []
    again = threading.Event()

    def publish(phase: str) -> None:
        phases.append(phase)
        if len(phases) >= 3:
            again.set()

    done = threading.Event()
    model_wait.watch("model:ollama:qwen3.8:27b", publish, done, poll=0.01)
    assert again.wait(5)
    done.set()
    assert set(phases) == {"loading"}


def test_a_model_whose_server_tells_nothing_keeps_the_plain_waiting_line(monkeypatch):
    def unreachable(path, payload=None, *, timeout=4.0):
        raise OSError("connection refused")

    monkeypatch.setattr(models, "_ollama_http_json", unreachable)
    assert _seen("model:ollama:qwen3.8:27b", 0.2) == []
    for elsewhere in ("model:openai:gpt-6", "model:custom_openai_lmstudio:qwen3.8-27b", "fixture/model"):
        assert _seen(elsewhere, 0.2) == []


def test_a_turn_says_the_wait_before_the_first_word_and_never_after_it(platform, monkeypatch):  # noqa: F811
    phases = iter(["loading", "loading", "reading"])
    monkeypatch.setattr(model_wait, "POLL_SECONDS", 0.01)
    monkeypatch.setattr(model_wait, "_probe", lambda model_ref: lambda: next(phases, "reading"))
    before = platform.snapshot("conversation-a")["cursor"]
    waiting, answered = StreamBarrier(), StreamBarrier()
    answer = fixture_id("answer")
    fake = ScriptedAgentStream((waiting, ("token", "Hello."), answered,
                                CheckpointCommit((AIMessage(content="Hello.", id=answer),), answer), ("done", "Hello.")))

    def kinds() -> list[tuple[str, dict]]:
        events = platform.events_since("conversation-a", before)["events"]
        return [(event["type"], event["payload"]) for event in events
                if event["type"] in {"generation.wait", "transcript.delta"}]

    receipt = submit(platform, fake, "wait")
    handle = platform.registry.get(receipt["execution_id"])
    assert waiting.entered.wait(10)
    for _ in range(500):  # the model is silent: its server says it loads, then reads
        if len(kinds()) >= 2:
            break
        threading.Event().wait(0.01)
    assert kinds() == [("generation.wait", {"phase": "loading"}), ("generation.wait", {"phase": "reading"})]

    waiting.release.set()
    assert answered.entered.wait(10)
    threading.Event().wait(0.1)  # time for a wait the watcher might still have said
    answered.release.set()
    assert handle.producer_done.wait(10)
    seen = kinds()
    assert seen[-1][0] == "transcript.delta"
    assert [kind for kind, _ in seen].count("generation.wait") == 2
