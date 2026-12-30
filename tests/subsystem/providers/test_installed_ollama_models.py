"""What Ollama has on this computer can be chosen without a Refresh (U86).

Settings > Models said "6 installed" from a live look at Ollama, while every picker read a saved list that only
a Refresh filled. The look now saves what it finds. Ollama is a fake one on loopback.
"""
from __future__ import annotations

import threading
import time

import pytest

from row_bot.application import client_first_run
from row_bot.application import live_updates as live_module
from row_bot.application.live_updates import LiveUpdates
from row_bot.providers import model_catalog_cache as cache
from row_bot.providers.client_status import picker_choices
from tests.helpers.fake_ollama import fake_streaming_ollama

pytestmark = pytest.mark.subsystem

OFFER = cache.offer_installed_ollama  # Other tests leave it out (tests/conftest.py).
CLOUD = {"model:claude_subscription:claude-sonnet-5": {"provider": "claude_subscription", "label": "Claude Sonnet 5"}}


@pytest.fixture
def ollama(tmp_path, monkeypatch):
    live = LiveUpdates()
    monkeypatch.setattr(live_module, "live_updates", live)
    monkeypatch.setattr(cache, "CATALOG_CACHE_PATH", tmp_path / "model_catalog_cache.json")
    monkeypatch.setattr(cache, "offer_installed_ollama", OFFER)
    monkeypatch.setattr(cache, "_refresh_cloud_cache", lambda **_how: pytest.fail("A cloud provider was asked"))
    with fake_streaming_ollama(tokens=[], show={"capabilities": ["completion", "tools"]}) as server:
        server.installed = ["qwen3.8:27b", "gemma4:12b", "nomic-embed-text:latest"]
        monkeypatch.setenv("OLLAMA_HOST", server.url)
        yield server, live
        _settled()


def _settled() -> None:
    for thread in threading.enumerate():
        if thread.name == "ollama-installed-models":
            thread.join(5)
            assert not thread.is_alive()


def _look() -> None:
    assert client_first_run.detect_local_runtime()["state"] == "running"
    _settled()


def _offered() -> set[str]:
    return {row["model_id"] for row in cache.read_model_catalog_cache().ollama_rows}


def _save(age: float, rows=()) -> float:
    at = time.time() - age
    cache.write_model_catalog_cache(cache.CatalogCacheSnapshot(
        cache.CACHE_VERSION, at, dict(CLOUD), list(rows), {"claude_subscription": {"status": "live"}}, (), "startup"))
    return at


def test_installed_models_are_in_the_pickers_once_ollama_is_found(ollama):
    _server, live = ollama
    assert not [row for row in picker_choices("chat") if row["provider_id"] == "ollama"]
    seen = live.frame()["topics"]["models"]

    _look()

    offered = {row["selection_ref"] for row in picker_choices("chat") if row["provider_id"] == "ollama"}
    assert offered == {"model:ollama:qwen3.8:27b", "model:ollama:gemma4:12b"}  # Not the embedding model.
    assert live.frame()["topics"]["models"] > seen  # Open pages read their lists again.


def test_only_a_changed_list_is_read_again(ollama):
    server, live = ollama
    _look()
    seen, asked = live.frame()["topics"]["models"], len(server.requests)

    _look()
    assert live.frame()["topics"]["models"] == seen and len(server.requests) == asked

    server.installed = ["qwen3.8:27b", "llama4:latest"]  # One pulled, one removed outside Row-Bot.
    _look()
    assert _offered() == {"qwen3.8:27b", "llama4:latest"}


def test_the_cloud_providers_list_stays_as_it_is_and_as_old(ollama):
    at = _save(age=5 * 60 * 60)

    _look()

    saved = cache.read_model_catalog_cache()
    assert saved.cloud_cache == CLOUD and saved.provider_status["claude_subscription"] == {"status": "live"}
    assert saved.generated_at == pytest.approx(at)  # Or its six-hourly refresh would come late.


def test_an_ollama_that_stops_answering_keeps_its_models(ollama, monkeypatch):
    _look()
    before = _offered()
    monkeypatch.setattr(cache, "_refresh_ollama_rows", lambda: [])

    assert cache.offer_installed_ollama([]) is False
    assert cache.offer_installed_ollama(["another:7b"]) is True
    _settled()
    assert _offered() == before


@pytest.mark.parametrize("host", ["192.168.1.20:11434", "http://models.example:11434", "localhost.example"])
def test_an_ollama_elsewhere_on_the_network_waits_for_a_refresh(ollama, monkeypatch, host):
    monkeypatch.setattr(cache, "_refresh_ollama_rows", lambda: pytest.fail("Another computer was asked"))
    monkeypatch.setenv("OLLAMA_HOST", host)

    assert cache.offer_installed_ollama(["qwen3.8:27b"]) is False
    assert _offered() == set()


def test_a_list_that_cannot_be_read_never_breaks_the_look(ollama, monkeypatch):
    monkeypatch.setattr(cache, "offer_installed_ollama", lambda _names: (_ for _ in ()).throw(OSError("disk")))

    assert len(client_first_run.detect_local_runtime()["models"]) == 3
