"""A model Ollama runs in its own cloud is no local model to Learning: its tokens count against the monthly limit,
"No model calls" stops it, and it needs no graphics card. The person's own servers stay free."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

# Imported at collection, before a test moves the data folder: patching its path then restores the real one.
import row_bot.providers.config as provider_config
from row_bot.learning import diagnosis, lease, spending
from row_bot.learning.calls import LedgerModelClient
from row_bot.learning.spending import TokenMeter
from row_bot.learning.store import LearningStore
from row_bot.prompt_cache import ModelUsage
from row_bot.providers.usage_ledger import UsageRecord, record_model_usage
from tests.fixtures.learning import CapturedWork, save_learning_settings

pytestmark = [pytest.mark.subsystem]

HERE, HOME, PUBLIC = "http://127.0.0.1:8000/v1", "http://192.168.1.20:8000/v1", "https://models.example.com/v1"
CLOUD = "model:ollama:gpt-oss:120b-cloud"
OLLAMA = "model:ollama:qwen3.8:27b"
RACK = "model:custom_openai_rack:qwen"


@pytest.fixture
def connected(tmp_path, monkeypatch):
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)

    def connect(host: str = "", address: str = "", marked: str = "local") -> None:
        from row_bot.providers.custom import custom_provider_id, save_custom_endpoint

        if host:
            monkeypatch.setenv("OLLAMA_HOST", host)
        if address:
            save_custom_endpoint({"id": "rack", "name": "Home rack", "base_url": address, "profile": "vllm",
                                  "execution_location": marked, "auth_required": False, "models": [
                                      {"id": "qwen", "model_id": "qwen", "provider": custom_provider_id("rack")}]})
    return connect


@pytest.mark.parametrize("model, host, address, marked, free, uses_the_card", [
    (OLLAMA, "", "", "", True, True),
    (OLLAMA, "192.168.1.30", "", "", True, False),
    (OLLAMA, "ollama.example.com", "", "", False, False),
    (CLOUD, "", "", "", False, False),
    (RACK, "", HERE, "local", True, True),
    (RACK, "", HOME, "local", True, False),
    (RACK, "", PUBLIC, "local", False, False),
    (RACK, "", HERE, "remote", False, True),  # It passes words on, and may still use the card.
    (RACK, "", "", "", False, False),  # Removed since: nothing says it was the person's own.
    ("model:openai:gpt-5", "", "", "", False, False),
])
def test_what_is_free_and_what_needs_this_computers_card(
        connected, model, host, address, marked, free, uses_the_card):
    connected(host, address, marked)
    assert spending.is_local_ref(model) is free
    assert lease.model_is_local(model) is uses_the_card


def test_this_months_tokens_tell_ollamas_cloud_models_from_the_ones_here(learning_on, connected):
    connected()
    now = 1_800_000_000.0
    for model, tokens in (("qwen3.8:27b", 9_000), ("gpt-oss:120b-cloud", 1_000), ("qwen3.5:cloud", 200)):
        assert record_model_usage(UsageRecord(
            purpose="learning_test", provider="ollama", model=model, created_at=spending.month_start(now) + 10,
            usage=ModelUsage(input_tokens=tokens, output_tokens=0)))
    assert spending.used_this_month(now=now) == 1_200


@pytest.mark.parametrize("model, calls", [(CLOUD, 0), (OLLAMA, 1)])
def test_no_model_calls_sends_nothing_to_ollamas_cloud(
        learning_on, connected, writer, chats, clock, monkeypatch, model, calls):
    from row_bot import models
    from row_bot.providers import background

    connected()
    work = CapturedWork(writer, chats, clock)
    for index in range(2):
        work.turn(f"chat-{index}", f"According to the rota policy, how many on shift {index}?", "Three.",
                  tool=False, person_message=True)
        work.turn(f"chat-{index}", "No, that's the old policy.", "Four.",
                  tool=False, person_message=True)
    clock.advance(3600.0)
    sent = []
    fake = SimpleNamespace(invoke=lambda messages, *_a, **_k: sent.append(messages) or AIMessage(content="{}"))
    fake.with_config = lambda *_a, **_k: fake
    monkeypatch.setattr(models, "get_llm_for", lambda *_a, **_k: fake)
    monkeypatch.setattr("row_bot.providers.usage_ledger.with_usage_purpose", lambda model, *_a, **_k: model)
    monkeypatch.setattr(background, "background_model_ref", lambda *_a, **_k: model)
    save_learning_settings(learning_on, monthly_token_limit=0)

    report = diagnosis.run(LearningStore(learning_on, clock=clock), client=LedgerModelClient(), night="2027-01-16",
                           context="", check_model=lambda: None, meter=TokenMeter.for_month())

    assert len(sent) == calls
    assert (report.state == "limit") is (calls == 0)
