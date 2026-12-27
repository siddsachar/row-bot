"""Every place that tells the person where their words go gives the same answer: this computer, a server they
connected (by its name), a provider's cloud, or not known."""

from __future__ import annotations

import contextvars
import time
from datetime import datetime

import pytest

import row_bot.providers.config as provider_config
from row_bot.providers.custom import custom_provider_id, save_custom_endpoint
from row_bot.providers.resolution import where_a_model_runs, who_reads_it

pytestmark = pytest.mark.subsystem

LAN, PUBLIC, HERE = "http://192.168.1.20:8000/v1", "https://models.example.com/v1", "http://127.0.0.1:8000/v1"
#: name: (the model, OLLAMA_HOST, a custom endpoint's address, where it runs, who gets the words)
PLACES = {
    "ollama here": ("model:ollama:qwen3.8:27b", "", "", "local", ""),
    "a server here": ("model:custom_openai_rack:qwen", "", HERE, "local", ""),
    "ollama elsewhere": ("model:ollama:qwen3.8:27b", "192.168.1.30", "", "remote", "Ollama on 192.168.1.30"),
    "a server at home": ("model:custom_openai_rack:qwen", "", LAN, "remote", "Home rack"),
    "a public address": ("model:custom_openai_rack:qwen", "", PUBLIC, "remote", "Home rack"),
    "a provider": ("model:openai:gpt-5", "", "", "cloud", "OpenAI API"),
    "ollama's cloud": ("model:ollama:gpt-oss:120b-cloud", "", "", "cloud", "Ollama Cloud"),
    "a provider since removed": ("model:gone:some-model", "", "", "unknown", None),
}


@pytest.fixture(params=PLACES.values(), ids=PLACES.keys())
def place(request, tmp_path, monkeypatch):
    model, host, address, where, who = request.param
    _connect(tmp_path, monkeypatch, host=host, address=address)
    return model, where, who


def _without_address(who: str) -> str:
    return "Ollama on another computer" if who.startswith("Ollama on ") else who


def _connect(tmp_path, monkeypatch, *, host: str = "", address: str = "") -> None:
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    if host:
        monkeypatch.setenv("OLLAMA_HOST", host)
    if address:
        save_custom_endpoint({"id": "rack", "name": "Home rack", "base_url": address, "profile": "vllm",
                              "execution_location": "local", "auth_required": False,
                              "models": [{"id": "qwen", "model_id": "qwen",
                                          "provider": custom_provider_id("rack")}]})


def test_one_answer_says_where_a_model_runs_and_who_gets_the_words(place):
    model, where, who = place
    found = who_reads_it(model)
    assert found["execution_location"] == where_a_model_runs(model)[0] == where
    if where == "remote":
        assert where_a_model_runs(model)[1] == who.removeprefix("Ollama on ")
    if who:
        assert found["provider"] == who
    assert found["provider"]


@pytest.mark.parametrize("job, module", [("dream", "memory_review"), ("extraction", "memory_import")])
def test_clean_up_suggestions_and_memory_import_say_it(place, monkeypatch, job, module):
    import importlib

    from row_bot.providers import background

    model, where, who = place
    monkeypatch.setattr(background, "background_model_ref", lambda purpose: model if purpose == job else "")
    shown = importlib.import_module(f"row_bot.application.{module}")._model()
    assert shown["name"] == model.split(":", 2)[2]
    assert shown["execution_location"] == where
    assert not who or shown["provider"] == who


@pytest.mark.parametrize("place", [item for item in PLACES.values() if item[3] != "unknown"], indirect=True)
def test_a_document_names_the_same_server_and_never_keeps_an_address(place):
    from types import SimpleNamespace

    from row_bot.application.document_processing import _read_with
    from row_bot.providers.resolution import resolve_provider_config

    model, where, who = place
    found = _read_with(SimpleNamespace(resolved=resolve_provider_config(model)))
    named = _without_address(who) if where == "remote" else None
    assert (found["execution_location"], found.get("connection")) == (where, named)


@pytest.mark.parametrize("host, address, model, spend", [
    ("", "", ("ollama", "qwen3.8:27b"), {"billing": "local", "cost_usd": None, "on_this_computer": True}),
    ("192.168.1.30", "", ("ollama", "qwen3.8:27b"),
     {"billing": "local", "cost_usd": None, "on_this_computer": False}),
    ("", HERE, ("custom_openai_rack", "qwen"), {"billing": "local", "cost_usd": None, "on_this_computer": True}),
    ("", LAN, ("custom_openai_rack", "qwen"), {"billing": "local", "cost_usd": None, "on_this_computer": False}),
    # What a server at a public address, or Ollama's cloud, costs isn't known: never "free".
    ("", PUBLIC, ("custom_openai_rack", "qwen"), None),
    ("", "", ("ollama", "gpt-oss:120b-cloud"), None),
])
def test_keep_going_is_free_on_the_persons_own_server_and_says_here_only_here(
        tmp_path, monkeypatch, host, address, model, spend):
    from row_bot.application.client_goal_profile_commands import _spend
    from row_bot.prompt_cache import ModelUsage
    from row_bot.providers.usage_ledger import UsageRecord, record_model_usage

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    _connect(tmp_path, monkeypatch, host=host, address=address)
    now = time.time()
    assert record_model_usage(UsageRecord(
        purpose="main", provider=model[0], model=model[1], thread_id="chat", created_at=now,
        usage=ModelUsage(input_tokens=100, output_tokens=10, cost=None)))
    started = datetime.fromtimestamp(now - 60).isoformat()
    assert _spend({"thread_id": "chat", "created_at": started}) == spend


@pytest.mark.parametrize("provider, host, address, name", [
    ("ollama", "", "", ""),
    ("ollama", "192.168.1.30", "", "192.168.1.30"),
    ("custom_openai_rack", "", HERE, ""),
    ("custom_openai_rack", "", LAN, "Home rack"),
    ("openai", "", "", ""),
])
def test_a_settings_card_names_the_persons_server_elsewhere(tmp_path, monkeypatch, provider, host, address, name):
    from row_bot.providers.live_settings import _server_name

    _connect(tmp_path, monkeypatch, host=host, address=address)
    assert _server_name(provider) == name


@pytest.mark.parametrize("model, host, local, server", [
    ("model:ollama:qwen3.8:27b", "", True, ""),
    ("model:ollama:qwen3.8:27b", "192.168.1.30", True, "192.168.1.30"),
    ("model:ollama:gpt-oss:120b-cloud", "", False, ""),  # Its tokens count: the limit is shown.
    ("model:openai:gpt-5", "", False, ""),
])
def test_learnings_introduction_names_a_server_elsewhere(tmp_path, monkeypatch, model, host, local, server):
    from row_bot.application import client_first_run, client_learning

    _connect(tmp_path, monkeypatch, host=host)
    monkeypatch.setattr(client_first_run, "saved_default_model", lambda: model)
    found, where = client_learning._default_model_local()
    assert (found, where if found else "") == (local, server)


def test_the_status_tool_says_where_the_words_go(place, monkeypatch):
    import row_bot.models as models
    from row_bot.tools import row_bot_status_tool

    model, where, who = place
    if where == "unknown":
        said = "Row-Bot doesn't know where"
    elif where == "local":
        said = "on this computer; what it is sent stays here"
    elif where == "remote":
        said = f"through {_without_address(who)}; what it is sent goes there"
    else:
        said = f"in the cloud; what it is sent goes to {'Ollama' if 'ollama' in model else 'OpenAI'}"
    monkeypatch.setattr(models, "get_current_model", lambda: model)
    # No chat's own model, also when an earlier test's turn left one.
    monkeypatch.setattr(models, "_active_model_override", contextvars.ContextVar("no_chat_model", default=""))
    monkeypatch.setattr(models, "_ollama_reachable", lambda *_args, **_kwargs: False)  # Its server isn't asked.
    monkeypatch.setattr(models, "_ollama_http_json", lambda *_args, **_kwargs: {})
    assert f"- Runs: {said}" in row_bot_status_tool._query_model()


@pytest.mark.parametrize("model, host, address, where, server", [
    ("model:ollama:qwen3.8:27b", "", "", "local", ""),
    ("model:ollama:qwen3.8:27b", "192.168.1.30", "", "remote", "192.168.1.30"),
    ("model:custom_openai_rack:qwen", "", LAN, "remote", "Home rack"),
])
def test_a_local_models_sheet_names_the_computer_it_runs_on(
        tmp_path, monkeypatch, model, host, address, where, server):
    import row_bot.models as models
    from row_bot.application.client_local_model_settings import read_local_model_settings

    monkeypatch.setattr(models, "_SETTINGS_PATH", tmp_path / "model_settings.json")
    _connect(tmp_path, monkeypatch, host=host, address=address)
    sheet = read_local_model_settings(model)
    assert (sheet["execution_location"], sheet["server_name"]) == (where, server)
