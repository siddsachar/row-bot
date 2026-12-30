"""The first run asks how Row-Bot should think; nothing is chosen for the person.

Fakes stand in for Ollama, the provider validators and the model: no test
reaches a network, a real runtime or the keychain.
"""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from row_bot import models
from row_bot.application import client_first_run, client_onboarding
from tests.subsystem.client_protocol.test_protocol_security import bootstrap, client_app

pytestmark = pytest.mark.subsystem


@pytest.fixture
def fake_ollama(monkeypatch):
    state = {"running": False, "installed": False, "models": []}
    monkeypatch.setattr(client_first_run, "ollama_running", lambda: state["running"])
    monkeypatch.setattr(client_first_run, "ollama_installed", lambda: state["installed"])
    monkeypatch.setattr(client_first_run, "local_models", lambda: list(state["models"]))
    return state


def test_local_runtime_is_detected_without_asking(fake_ollama):
    assert client_first_run.detect_local_runtime()["state"] == "not_installed"
    fake_ollama["installed"] = True
    assert client_first_run.detect_local_runtime()["state"] == "installed"
    fake_ollama.update(running=True, models=["qwen3.8:27b", "llava:7b"])
    snapshot = client_first_run.detect_local_runtime()
    assert snapshot["state"] == "running"
    assert snapshot["platform"] in {"windows", "macos", "linux"}
    assert snapshot["download_url"] == "https://ollama.com/download"
    assert [row["model_ref"] for row in snapshot["models"]] == [
        "model:ollama:qwen3.8:27b", "model:ollama:llava:7b",
    ]


def test_local_runtime_names_the_port_ollama_answers_on(fake_ollama, monkeypatch):
    """G20: setup said "port 11434" for a server on OLLAMA_HOST=127.0.0.1:11435."""
    from row_bot.api.v1.schemas import LocalRuntimeSnapshot

    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    assert client_first_run.detect_local_runtime()["port"] == 11434
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:11435")
    snapshot = client_first_run.detect_local_runtime()
    assert snapshot["port"] == 11435
    LocalRuntimeSnapshot.model_validate({**snapshot, "on_this_computer": True})


def test_first_pick_becomes_the_default(tmp_path, monkeypatch, fake_ollama):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(models, "_current_model", "")
    refreshed: list[str] = []
    monkeypatch.setattr("row_bot.providers.model_catalog_cache.refresh_model_catalog_cache",
                        lambda **kwargs: refreshed.append(kwargs["provider_id"]))
    fake_ollama.update(running=True, models=["qwen3.8:27b"])
    first = client_onboarding.read_onboarding()
    assert first["needs_model"] is True

    with pytest.raises(Exception, match="model_configuration_unavailable"):
        client_onboarding.execute_onboarding(
            command_id=str(uuid4()), expected_revision=first["revision"], action="choose_model",
            profile=[], step="", model_ref="model:ollama:not-installed",
        )
    with pytest.raises(Exception, match="invalid_model_selection"):
        client_onboarding.execute_onboarding(
            command_id=str(uuid4()), expected_revision=first["revision"], action="choose_model",
            profile=[], step="", model_ref="qwen3.8:27b",
        )
    chosen = client_onboarding.execute_onboarding(
        command_id=str(uuid4()), expected_revision=first["revision"], action="choose_model",
        profile=[], step="", model_ref="model:ollama:qwen3.8:27b",
    )["snapshot"]

    assert chosen["needs_model"] is False
    assert chosen["default_model"] == "model:ollama:qwen3.8:27b"
    saved = json.loads((tmp_path / "model_settings.json").read_text(encoding="utf-8"))
    assert saved["model"] == "model:ollama:qwen3.8:27b"
    # Starred too, so every picker lists it.
    assert saved["model_visibility"] == {"favourites": ["model:ollama:qwen3.8:27b"]}
    assert models.get_current_model() == "model:ollama:qwen3.8:27b"
    assert refreshed == ["ollama"]


def test_setup_shows_the_real_state(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    (tmp_path / "app_config.json").write_text(json.dumps({
        "setup_complete": True, "onboarding_version": 4,
        "onboarding_completed_steps": ["models", "voice"],
        "onboarding_skipped_steps": ["developer", "channels"],
    }), encoding="utf-8")
    snapshot = client_onboarding.read_onboarding()
    # Developer tools being on by default (decision 13) isn't something the person set up.
    assert "developer" not in snapshot["live_done"]
    assert snapshot["skipped_steps"] == ["developer", "apps"]  # Channels joined Apps: a step skipped then reads as Apps.
    # "Models" is done only while a default model exists.
    assert "models" not in snapshot["completed_steps"]
    (tmp_path / "model_settings.json").write_text(json.dumps({"model": "model:codex:gpt-5.6-sol"}), encoding="utf-8")
    snapshot = client_onboarding.read_onboarding()
    assert "models" in snapshot["completed_steps"]
    assert snapshot["default_model"] == "model:codex:gpt-5.6-sol"


def test_an_existing_default_is_never_taken_over(tmp_path, monkeypatch):
    """A profile with a saved default never lands in the first run, finished or not."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    (tmp_path / "model_settings.json").write_text(json.dumps({"model": "model:codex:gpt-5.6-sol"}), encoding="utf-8")
    snapshot = client_onboarding.read_onboarding()
    assert snapshot["needs_model"] is False
    assert snapshot["setup_complete"] is True


def test_import_is_offered_only_when_another_assistant_is_found(tmp_path, monkeypatch):
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    assert client_first_run.import_sources() == []
    (tmp_path / ".hermes").mkdir()
    (tmp_path / ".hermes" / "config.yaml").write_text("model: x\n", encoding="utf-8")
    assert client_first_run.import_sources() == [{"id": "hermes", "label": "Hermes Agent"}]


def test_model_test_reports_in_words(monkeypatch):
    monkeypatch.setattr(models, "_current_model", "")
    assert client_first_run.run_model_test() == {
        "schema_version": 1, "ok": False, "detail": models.NO_MODEL_CHOSEN, "elapsed_ms": 0,
    }
    monkeypatch.setattr(models, "_current_model", "model:ollama:qwen3.8:27b")
    calls: list[str] = []
    monkeypatch.setattr(client_first_run, "test_invoker", lambda ref: calls.append(ref) or "ready")
    result = client_first_run.run_model_test()
    assert result["ok"] is True and result["detail"] == "qwen3.8:27b answered."
    assert calls == ["model:ollama:qwen3.8:27b"]

    def refuse(_ref):
        raise RuntimeError("model 'qwen3.8:27b' not found")

    monkeypatch.setattr(client_first_run, "test_invoker", refuse)
    failed = client_first_run.run_model_test()
    assert failed["ok"] is False
    assert failed["detail"].startswith("qwen3.8:27b via ")
    assert "not found" in failed["detail"]
    monkeypatch.setattr(client_first_run, "test_invoker", lambda _ref: "  ")
    assert client_first_run.run_model_test()["ok"] is False


def test_key_check_asks_the_provider_and_saves_nothing(monkeypatch):
    from row_bot.providers import auth_store

    def no_write(*_args, **_kwargs):
        raise AssertionError("a key check must not save the key")

    monkeypatch.setattr(auth_store, "replace_provider_api_key", no_write)
    monkeypatch.setattr(auth_store, "set_provider_secret", no_write)
    seen: list[str] = []

    def validator(key):
        seen.append(key)
        if key == "sk-offline":
            raise OSError("no route")
        return key == "sk-good-fixture"

    monkeypatch.setattr(client_first_run, "key_validators", lambda: {"openai": validator})
    assert client_first_run.check_provider_key("openai", "  sk-good-fixture \n")["state"] == "valid"
    assert client_first_run.check_provider_key("openai", "sk-bad-fixture")["state"] == "invalid"
    unreachable = client_first_run.check_provider_key("openai", "sk-offline")
    assert unreachable["state"] == "unreachable"
    assert "sk-offline" not in unreachable["detail"]
    assert seen == ["sk-good-fixture", "sk-bad-fixture", "sk-offline"]
    assert client_first_run.check_provider_key("opencode_zen", "zen-fixture")["state"] == "unchecked"
    with pytest.raises(Exception, match="not_found"):
        client_first_run.check_provider_key("not_a_provider", "value")
    with pytest.raises(Exception, match="invalid_command"):
        client_first_run.check_provider_key("openai", "   ")


ASKED_ONLINE = [name for name in client_first_run._key_validators()]


@pytest.mark.parametrize("provider_id", ASKED_ONLINE)
def test_a_key_nobody_could_check_isnt_called_refused(monkeypatch, provider_id):
    """U152: offline, seven providers' checks said "didn't accept this key", though nobody was asked."""
    import httpx

    def answers(act):
        monkeypatch.setattr(httpx, "get", act)
        return client_first_run.check_provider_key(provider_id, "synthetic-key-0123456789")

    def offline(url, **_kwargs):
        raise httpx.ConnectError("synthetic: no route", request=httpx.Request("GET", url))

    def status(code, body="{}"):
        return lambda url, **_kwargs: httpx.Response(code, text=body, request=httpx.Request("GET", url))

    unreached = answers(offline)
    assert unreached["state"] == "unreachable"
    assert "couldn't reach" in unreached["detail"] and "wasn't checked or saved" in unreached["detail"]
    for code in (302, 429, 500, 503):
        busy = answers(status(code))
        assert (busy["state"], "couldn't check this key just now, so it wasn't saved" in busy["detail"]) == ("unreachable", True), code
    refused = answers(status(401))
    assert refused["state"] == "invalid" and "didn't accept this key" in refused["detail"]
    assert answers(status(200, '{"data": []}'))["state"] == "valid"


@pytest.mark.parametrize("provider_id", ["google", "xai"])
def test_google_and_xai_refuse_an_unknown_key_with_400(monkeypatch, provider_id):
    import httpx

    monkeypatch.setattr(httpx, "get", lambda url, **_kwargs: httpx.Response(400, request=httpx.Request("GET", url)))
    assert client_first_run.check_provider_key(provider_id, "synthetic-key-0123456789")["state"] == "invalid"


def test_first_run_routes(tmp_path, monkeypatch, fake_ollama):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(models, "_current_model", "")
    monkeypatch.setattr(client_first_run, "key_validators", lambda: {"anthropic": lambda key: key == "sk-ant-good"})
    fake_ollama.update(installed=True)
    client, _, _ = client_app()
    with client:
        assert client.get("/api/v1/setup/local-runtime").status_code in {401, 403}
        _, headers = bootstrap(client)
        runtime = client.get("/api/v1/setup/local-runtime", headers=headers)
        assert runtime.status_code == 200, runtime.text
        assert runtime.json()["state"] == "installed"
        tested = client.post("/api/v1/setup/model-test", headers=headers)
        assert tested.status_code == 200, tested.text
        assert tested.json()["ok"] is False
        checked = client.post("/api/v1/setup/provider-key/check", headers=headers,
                              json={"provider_id": "anthropic", "value": "sk-ant-wrong"})
        assert checked.status_code == 200, checked.text
        assert checked.json()["state"] == "invalid"
        assert "sk-ant-wrong" not in checked.text
        snapshot = client.get("/api/v1/setup/onboarding", headers=headers).json()
        assert snapshot["needs_model"] is True


@pytest.mark.parametrize("remote", [False, True])
def test_local_runtime_says_whether_the_browser_is_on_row_bots_computer(tmp_path, monkeypatch, fake_ollama, remote):
    """From a phone, an Ollama download link would land on the phone, so Setup offers it only on Row-Bot's computer."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    client, _, _ = client_app(remote=remote)
    with client:
        _, headers = bootstrap(client)
        runtime = client.get("/api/v1/setup/local-runtime", headers=headers)
        assert runtime.status_code == 200, runtime.text
        assert runtime.json()["on_this_computer"] is (not remote)


def test_home_health_follows_the_first_pick_at_once(tmp_path, monkeypatch, fake_ollama):
    """B295: the start-up check ran while Setup was open; choosing a model checks the model again now."""
    from row_bot import status_checks
    from row_bot.application import client_diagnosis
    from tests.subsystem.runtime.test_monitor_checks import FakeScheduler

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(models, "_current_model", "")
    monkeypatch.setattr("row_bot.providers.model_catalog_cache.refresh_model_catalog_cache", lambda **_kw: None)
    monkeypatch.setattr(status_checks, "LOCAL_CHECKS", (status_checks.check_active_model,))
    scheduler = FakeScheduler()
    monkeypatch.setattr(client_diagnosis, "_scheduler", scheduler)
    fake_ollama.update(running=True, models=["qwen3.8:27b"])

    def model_check() -> dict:
        return next(check for check in client_diagnosis.read_system_health()["checks"] if check["name"] == "Model")

    from row_bot.application.live_updates import live_updates

    def learning_topic() -> int:
        return live_updates.frame()["topics"]["learning"]

    client_diagnosis.run_local_checks()
    assert (model_check()["status"], model_check()["detail"]) == ("warn", "No model selected")
    first = client_onboarding.read_onboarding()
    before = learning_topic()
    client_onboarding.execute_onboarding(
        command_id=str(uuid4()), expected_revision=first["revision"], action="choose_model",
        profile=[], step="", model_ref="model:ollama:qwen3.8:27b",
    )
    scheduler.jobs[client_diagnosis.DEFAULT_MODEL_JOB].func()

    assert model_check()["status"] == "ok"
    # G6: Learning's Home note names the default model; open windows read it again.
    assert learning_topic() > before


def test_local_models_carry_stars_and_suggested_picks(tmp_path, monkeypatch, fake_ollama):
    """Setup lists starred models first, then Row-Bot's picks, then "Show all models"."""
    from row_bot.providers import model_visibility

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    tools = {"qwen3:8b", "qwen3:32b", "llama3.1:8b", "mistral:7b", "gpt-oss:20b"}
    monkeypatch.setattr(models, "is_tool_compatible", lambda name: name in tools)
    fake_ollama.update(running=True, models=[
        "gemma3:4b", "gpt-oss:20b", "llama3.1:8b", "mistral:7b", "nomic-embed-text:latest", "qwen3:32b", "qwen3:8b",
    ])
    # Nothing chosen: the three largest tool-using chat models are suggested (N16), the strongest first (U3).
    rows = {row["name"]: row for row in client_first_run.detect_local_runtime()["models"]}
    assert [name for name, row in rows.items() if row.get("recommended")] == ["qwen3:32b", "gpt-oss:20b", "llama3.1:8b"]
    assert not any("favourite_rank" in row for row in rows.values())

    (tmp_path / "model_settings.json").write_text(json.dumps({"model": "model:ollama:qwen3:8b"}), encoding="utf-8")
    model_visibility.update_model_visibility("favourite", "model:ollama:gemma3:4b")
    model_visibility.update_model_visibility("favourite", "model:ollama:qwen3:32b")
    model_visibility.update_model_visibility("favourite", "model:ollama:removed:1b")
    rows = {row["name"]: row for row in client_first_run.detect_local_runtime()["models"]}
    assert rows["gemma3:4b"]["favourite_rank"] == 1 and rows["qwen3:32b"]["favourite_rank"] == 2
    # Starred models aren't suggested again, and the saved default is picked first.
    assert sorted(name for name, row in rows.items() if row.get("recommended")) == [
        "gpt-oss:20b", "llama3.1:8b", "qwen3:8b",
    ]
    assert "removed:1b" not in rows and "recommended" not in rows["nomic-embed-text:latest"]


def test_setup_puts_the_newer_of_two_versions_of_one_size_first(tmp_path, monkeypatch, fake_ollama):
    """U48: qwen3.6:27b stood above qwen3.8:27b, as Ollama lists them by when they were pulled."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(models, "is_tool_compatible", lambda name: True)

    def recommended(*names):
        fake_ollama.update(running=True, models=list(names))
        return [row["name"] for row in client_first_run.detect_local_runtime()["models"] if row.get("recommended")]

    assert recommended("qwen3.6:27b-q4_K_M", "qwen3.8:27b", "qwen3.5:9b") == [
        "qwen3.8:27b", "qwen3.6:27b-q4_K_M", "qwen3.5:9b"]
    # Size still comes first, other families keep their place, and 3.10 is newer than 3.9.
    assert recommended("qwen3.8:9b", "qwen3.6:27b") == ["qwen3.6:27b", "qwen3.8:9b"]
    assert recommended("qwen3.9:27b", "gemma4:27b", "qwen3.10:27b") == ["qwen3.10:27b", "gemma4:27b", "qwen3.9:27b"]
    # The saved default stays first, whatever its version.
    (tmp_path / "model_settings.json").write_text(json.dumps({"model": "model:ollama:qwen3.6:27b"}), encoding="utf-8")
    assert recommended("qwen3.6:27b", "qwen3.8:27b")[0] == "qwen3.6:27b"


def test_setup_suggests_the_most_capable_models_and_never_an_uncensored_variant(tmp_path, monkeypatch, fake_ollama):
    """N16: a fresh profile suggested an "abliterated" DeepSeek and mistral:7b ahead of qwen3.8:27b."""
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    fake_ollama.update(running=True, models=[
        "gpt-oss:20b", "huihui_ai/deepseek-r1-abliterated:14b", "mistral:7b", "llama3.1:8b-uncensored",
        "qwen3.8:27b", "qwen3:8b", "nomic-embed-text:latest",
    ])
    tools = {"gpt-oss:20b", "huihui_ai/deepseek-r1-abliterated:14b", "mistral:7b", "llama3.1:8b-uncensored",
             "qwen3.8:27b", "qwen3:8b"}
    monkeypatch.setattr(models, "is_tool_compatible", lambda name: name in tools)

    rows = {row["name"]: row for row in client_first_run.detect_local_runtime()["models"]}

    assert sorted(name for name, row in rows.items() if row.get("recommended")) == [
        "gpt-oss:20b", "qwen3.8:27b", "qwen3:8b",
    ]
    # They are still listed, under "Show all models".
    assert "huihui_ai/deepseek-r1-abliterated:14b" in rows and "llama3.1:8b-uncensored" in rows


def test_qwen3_8_is_known_to_use_tools():
    from row_bot.providers.ollama import is_ollama_tool_capable

    assert is_ollama_tool_capable("qwen3.8:27b")
