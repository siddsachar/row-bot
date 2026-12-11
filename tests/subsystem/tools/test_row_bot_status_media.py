import sys
from types import SimpleNamespace

import pytest


def _is_local_model(*installed):
    installed_set = set(installed)
    return lambda model: model in installed_set


def _write_ollama_catalog_cache(monkeypatch, tmp_path, rows):
    import row_bot.providers.model_catalog_cache as cache

    monkeypatch.setattr(cache, "CATALOG_CACHE_PATH", tmp_path / "model_catalog_cache.json")
    cache.write_model_catalog_cache(cache.CatalogCacheSnapshot(
        version=cache.CACHE_VERSION,
        generated_at=123.0,
        cloud_cache={},
        ollama_rows=list(rows),
        provider_status={"ollama": {"status": "ok", "count": len(rows)}},
        warnings=(),
        reason="test",
    ))


@pytest.fixture(autouse=True)
def _isolated_row_bot_data(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))


def test_row_bot_status_normalizes_dynamic_image_model_label(monkeypatch):
    import row_bot.tools.image_gen_tool as image_gen_tool
    from row_bot.self_settings import normalize_media_model

    monkeypatch.setattr(image_gen_tool, "get_available_image_models", lambda: {
        "openai/gpt-image-2": "⬡  GPT Image 2  (OpenAI)",
        "google/gemini-3-pro-image-preview": "💎  Nano Banana Pro  (Google)",
    })

    assert normalize_media_model("GPT Image 2", image_gen_tool.get_available_image_models()) == "openai/gpt-image-2"
    assert normalize_media_model("gpt-image-2", image_gen_tool.get_available_image_models()) == "openai/gpt-image-2"
    assert normalize_media_model("Nano Banana Pro", image_gen_tool.get_available_image_models()) == "google/gemini-3-pro-image-preview"


def test_row_bot_status_normalizes_dynamic_video_model_label(monkeypatch):
    import row_bot.tools.video_gen_tool as video_gen_tool
    from row_bot.self_settings import normalize_media_model

    monkeypatch.setattr(video_gen_tool, "get_available_video_models", lambda: {
        "google/veo-3.1-generate-preview": "💎  Veo 3.1  (Google)",
        "xai/grok-imagine-video": "𝕏  Grok Imagine Video  (xAI)",
    })

    assert normalize_media_model("Veo 3.1", video_gen_tool.get_available_video_models()) == "google/veo-3.1-generate-preview"
    assert normalize_media_model("grok-imagine-video", video_gen_tool.get_available_video_models()) == "xai/grok-imagine-video"


def test_row_bot_status_leaves_ambiguous_media_bare_id_unchanged(monkeypatch):
    import row_bot.tools.image_gen_tool as image_gen_tool
    from row_bot.self_settings import normalize_media_model

    monkeypatch.setattr(image_gen_tool, "get_available_image_models", lambda: {
        "openai/shared-image": "⬡  Shared Image  (OpenAI)",
        "custom_openai_lab/shared-image": "↔  Shared Image  (Lab)",
    })

    assert normalize_media_model("shared-image", image_gen_tool.get_available_image_models()) == "shared-image"


def test_row_bot_status_resolves_explicit_xai_oauth_media_label(monkeypatch):
    import row_bot.tools.image_gen_tool as image_gen_tool
    import row_bot.tools.video_gen_tool as video_gen_tool
    from row_bot.self_settings import normalize_media_model

    monkeypatch.setattr(image_gen_tool, "get_available_image_models", lambda: {
        "xai/grok-imagine-image": "ð•  Grok Imagine  (xAI)",
        "xai_oauth/grok-imagine-image": "X  Grok Imagine  (xAI Grok)",
    })
    monkeypatch.setattr(video_gen_tool, "get_available_video_models", lambda: {
        "xai/grok-imagine-video": "ð•  Grok Imagine Video  (xAI)",
        "xai_oauth/grok-imagine-video": "X  Grok Imagine Video  (xAI Grok)",
    })

    assert normalize_media_model("Grok Imagine (xAI Grok)", image_gen_tool.get_available_image_models()) == "xai_oauth/grok-imagine-image"
    assert normalize_media_model("grok-imagine-image", image_gen_tool.get_available_image_models()) == "grok-imagine-image"
    assert normalize_media_model("Grok Imagine Video (xAI Grok)", video_gen_tool.get_available_video_models()) == "xai_oauth/grok-imagine-video"
    assert normalize_media_model("grok-imagine-video", video_gen_tool.get_available_video_models()) == "grok-imagine-video"


def test_row_bot_status_voice_says_read_aloud_is_ready_once_kokoro_is_installed(monkeypatch):
    from row_bot.tools.row_bot_status_tool import _query_voice
    from row_bot.tts import TTSService

    monkeypatch.setattr("row_bot.voice.provider_base.provider_api_key", lambda name: "")
    monkeypatch.setattr(TTSService, "is_installed", lambda self: True)

    lines = _query_voice().splitlines()

    assert "- Read aloud and spoken replies: Kokoro, installed" in lines
    assert not any("not installed" in line for line in lines if line.startswith("- Read aloud"))


def test_row_bot_status_voice_reports_runtime_and_realtime(monkeypatch):
    from row_bot.tools.row_bot_status_tool import _query_voice

    monkeypatch.setattr("row_bot.voice.provider_base.provider_api_key", lambda name: "")

    output = _query_voice()

    assert "Talk provider:" in output
    assert "Talk model:" in output
    assert "Dictation provider:" in output
    assert "Speech output provider:" in output
    assert "- Read aloud and spoken replies: Kokoro, not installed" in output
    # On a computer without voice's downloads, Row-Bot can offer them (5.5.1).
    assert "Kokoro voice" in output and "row_bot_update_setting setting 'voice_setup' value 'now'" in output
    assert "Realtime fallback" not in output and "TTS enabled" not in output
    assert ("- Live voice: OpenAI Realtime, Gemini Live and Grok Voice need a key "
            "(the person adds it in [Providers](/settings/models#providers-api))") in output
    assert "User-facing modes: Talk, Dictate" in output
    assert "Dictate policy: STT-only" in output
    assert "Realtime brain strategy: row-bot-consult" in output
    assert "Realtime direct normal-tool access: blocked" in output
    assert "row_bot_agent_consult" in output
    assert "row_bot_agent_control" in output
    assert "Realtime quiet idle tool: wait_for_user" in output
    assert "Active Row-Bot run:" in output
    assert "sk_" not in output
    assert "ek_" not in output


def test_row_bot_status_voice_reports_active_run_controls(monkeypatch):
    from row_bot.runtime import executions
    from row_bot.tools.row_bot_status_tool import _query_voice

    monkeypatch.setattr("row_bot.voice.provider_base.provider_api_key", lambda name: "")
    registry = executions.GenerationRuntimeRegistry()
    monkeypatch.setattr(executions, "generation_registry", registry)
    handle = registry.register("thread123")
    handle.approval_id = "approval-1"

    output = _query_voice()

    assert "Active Row-Bot runs: 1" in output
    assert "thread123: running" in output
    assert "approval=yes" in output
    assert "cancel=available" in output


def test_row_bot_status_media_update_saves_the_tool_model(monkeypatch):
    import langgraph.types
    import row_bot.tools.image_gen_tool as image_gen_tool
    import row_bot.tools.registry as tool_registry
    from row_bot.tools.row_bot_status_tool import _update_setting

    calls = []
    monkeypatch.setattr(langgraph.types, "interrupt", lambda payload: True)
    monkeypatch.setattr(image_gen_tool, "get_available_image_models", lambda: {
        "openai/gpt-image-2": "⬡  GPT Image 2  (OpenAI)",
    })
    monkeypatch.setattr(tool_registry, "set_tool_config", lambda tool, key, value: calls.append((tool, key, value)))

    result = _update_setting("image_gen_model", "GPT Image 2")

    assert result.splitlines()[0] == "Image generation model set to: openai/gpt-image-2"
    assert calls == [("image_gen", "model", "openai/gpt-image-2")]


def test_row_bot_status_rejects_unknown_provider_chat_model(tmp_path, monkeypatch):
    import row_bot.api_keys as api_keys
    import row_bot.models as models
    import row_bot.providers.config as provider_config

    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(api_keys, "get_cloud_config", lambda: {"starred_models": []})
    monkeypatch.setattr(models, "is_model_local", _is_local_model())
    monkeypatch.setattr(models, "list_cloud_models", lambda provider=None: [])
    monkeypatch.setattr(models, "list_cloud_vision_models", lambda: [])

    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: pytest.fail("an invalid model reached a card"))

    from row_bot.self_settings import change

    assert "not pinned for Brain" in change("default_model", "gpt-99-fictional")


def test_row_bot_status_rejects_installed_unknown_local_chat_model(tmp_path, monkeypatch):
    import row_bot.api_keys as api_keys
    import row_bot.models as models
    import row_bot.providers.config as provider_config

    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(api_keys, "get_cloud_config", lambda: {"starred_models": []})
    monkeypatch.setattr(models, "is_model_local", _is_local_model("gemma4:e4b"))
    monkeypatch.setattr(models, "list_cloud_models", lambda provider=None: [])
    monkeypatch.setattr(models, "list_cloud_vision_models", lambda: [])

    monkeypatch.setattr("row_bot.self_settings.approve", lambda _change: pytest.fail("an invalid model reached a card"))

    from row_bot.self_settings import change

    assert "not pinned for Brain" in change("default_model", "gemma4:e4b")


def test_row_bot_status_rejects_local_model_without_vision_metadata(tmp_path, monkeypatch):
    import row_bot.api_keys as api_keys
    import row_bot.models as models
    import row_bot.providers.config as provider_config
    from row_bot.self_settings import resolve_model_update_value as _resolve_model_update_value

    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(api_keys, "get_cloud_config", lambda: {"starred_models": []})
    monkeypatch.setattr(models, "is_model_local", _is_local_model("gemma4:e4b"))
    monkeypatch.setattr(models, "list_cloud_models", lambda provider=None: [])
    monkeypatch.setattr(models, "list_cloud_vision_models", lambda: [])

    model_value, error = _resolve_model_update_value("gemma4:e4b", surface="vision")

    assert model_value is None
    assert "does not have Vision capability metadata" in str(error)


def test_row_bot_status_allows_installed_local_vision_from_cached_ollama_metadata(tmp_path, monkeypatch):
    import row_bot.api_keys as api_keys
    import row_bot.models as models
    import row_bot.providers.config as provider_config
    from row_bot.self_settings import resolve_model_update_value as _resolve_model_update_value

    model_id = "qwen3.6:35b-a3b-mtp-q4_K_M"
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(api_keys, "get_cloud_config", lambda: {"starred_models": []})
    monkeypatch.setattr(models, "is_model_local", _is_local_model(model_id))
    monkeypatch.setattr(models, "list_cloud_models", lambda provider=None: [])
    monkeypatch.setattr(models, "list_cloud_vision_models", lambda: [])
    _write_ollama_catalog_cache(monkeypatch, tmp_path, [{
        "provider_id": "ollama",
        "model_id": model_id,
        "capabilities_snapshot": {
            "capabilities": ["chat", "streaming", "text", "vision"],
            "input_modalities": ["image", "text"],
            "output_modalities": ["text"],
            "tasks": ["chat"],
            "transport": "ollama_chat",
        },
    }])

    model_value, error = _resolve_model_update_value(model_id, surface="vision")

    assert error is None
    assert model_value == model_id


def test_row_bot_status_vision_model_update_persists_valid_model(tmp_path, monkeypatch):
    import row_bot.api_keys as api_keys
    import langgraph.types
    import row_bot.models as models
    import row_bot.providers.config as provider_config
    import row_bot.tools.vision_tool as vision_tool
    from row_bot.tools.row_bot_status_tool import _update_setting

    calls = []
    vision_service = SimpleNamespace(model="moondream:latest")
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(api_keys, "get_cloud_config", lambda: {"starred_models": []})
    monkeypatch.setattr(langgraph.types, "interrupt", lambda payload: True)
    monkeypatch.setattr(models, "is_model_local", _is_local_model("gemma3:4b"))
    monkeypatch.setattr(models, "list_cloud_models", lambda provider=None: [])
    monkeypatch.setattr(models, "list_cloud_vision_models", lambda: [])
    monkeypatch.setattr(vision_tool, "_get_vision_service", lambda: vision_service)
    fake_agent = SimpleNamespace(clear_agent_cache=lambda: calls.append("clear"))
    monkeypatch.setitem(sys.modules, "agent", fake_agent)
    monkeypatch.setitem(sys.modules, "row_bot.agent", fake_agent)

    result = _update_setting("vision_model", "gemma3:4b")

    assert result.splitlines()[0] == "Vision model changed to: gemma3:4b"
    assert vision_service.model == "gemma3:4b"
    assert calls == ["clear"]


def test_row_bot_status_allows_a_starred_codex_vision_model(tmp_path, monkeypatch):
    import row_bot.models as models
    from row_bot.providers.codex import fallback_codex_model_infos
    from row_bot.self_settings import resolve_model_update_value as _resolve_model_update_value
    from tests.helpers.starred_models import starred_profile

    model_info = next(info for info in fallback_codex_model_infos() if info.model_id == "gpt-5.5")
    monkeypatch.setattr(models, "is_model_local", _is_local_model())
    starred_profile(tmp_path, monkeypatch, {"model:codex:gpt-5.5": "GPT-5.5"},
                    snapshot=model_info.capability_snapshot())

    model_value, error = _resolve_model_update_value("model:codex:gpt-5.5", surface="vision")

    assert error is None
    assert model_value == "gpt-5.5"


def test_row_bot_status_vision_reports_custom_provider_probe(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    import row_bot.vision as vision
    from row_bot.providers.custom import custom_provider_id, save_custom_endpoint
    from row_bot.tools.row_bot_status_tool import _query_vision

    provider_id = custom_provider_id("lm-studio")
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(vision, "_load_settings", lambda: {
        "model": f"model:{provider_id}:qwen/qwen3.5-vl",
        "enabled": True,
        "camera_index": 1,
    })
    save_custom_endpoint({
        "id": "lm-studio",
        "name": "LM Studio",
        "base_url": "http://127.0.0.1:1234/v1",
        "auth_required": False,
        "last_probe": {
            "vision_ok": True,
            "vision_model": "qwen/qwen3.5-vl",
            "vision_content_format": "openai_image_url",
        },
    })

    output = _query_vision()

    assert "- Provider: LM Studio" in output
    assert "- Vision readiness: vision verified" in output
    assert "- Vision probe model: qwen/qwen3.5-vl" in output
    assert "- Vision content format: openai_image_url" in output
    assert "Ollama" not in output


def test_row_bot_status_vision_reports_custom_provider_failure_without_ollama_wording(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    import row_bot.vision as vision
    from row_bot.providers.custom import custom_provider_id, save_custom_endpoint
    from row_bot.tools.row_bot_status_tool import _query_vision

    provider_id = custom_provider_id("lab")
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(vision, "_load_settings", lambda: {
        "model": f"model:{provider_id}:local-vl",
        "enabled": True,
        "camera_index": 0,
    })
    save_custom_endpoint({
        "id": "lab",
        "name": "Lab Endpoint",
        "base_url": "http://127.0.0.1:8000/v1",
        "auth_required": False,
        "last_probe": {
            "vision_ok": False,
            "vision_error": "image input unsupported",
            "vision_model": "local-vl",
        },
    })

    output = _query_vision()

    assert "- Provider: Lab Endpoint" in output
    assert "- Vision readiness: vision failed" in output
    assert "image input unsupported" in output
    assert "not exposed by Ollama" not in output


def test_row_bot_status_vision_treats_stale_empty_probe_as_unverified(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    import row_bot.vision as vision
    from row_bot.providers.custom import custom_provider_id, save_custom_endpoint
    from row_bot.tools.row_bot_status_tool import _query_vision

    provider_id = custom_provider_id("lm-studio")
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(vision, "_load_settings", lambda: {
        "model": f"model:{provider_id}:qwen/qwen3.5-vl",
        "enabled": True,
        "camera_index": 0,
    })
    save_custom_endpoint({
        "id": "lm-studio",
        "name": "LM Studio",
        "base_url": "http://127.0.0.1:1234/v1",
        "auth_required": False,
        "last_probe": {
            "vision_ok": False,
            "vision_error": "unexpected response: <empty>",
            "vision_model": "qwen/qwen3.5-vl",
            "vision_content_format": "openai_image_url",
        },
    })

    output = _query_vision()

    assert "- Vision readiness: vision unverified" in output
    assert "- Vision probe note: unexpected response: <empty>" in output
    assert "vision failed" not in output


def test_row_bot_status_vision_reports_manual_disabled_custom_endpoint(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    import row_bot.vision as vision
    from row_bot.providers.custom import custom_provider_id, save_custom_endpoint
    from row_bot.tools.row_bot_status_tool import _query_vision

    provider_id = custom_provider_id("lm-studio")
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(vision, "_load_settings", lambda: {
        "model": f"model:{provider_id}:qwen/qwen3.5-9b",
        "enabled": True,
        "camera_index": 0,
    })
    save_custom_endpoint({
        "id": "lm-studio",
        "name": "LM Studio",
        "base_url": "http://127.0.0.1:1234/v1",
        "auth_required": False,
        "manual_capabilities": {"vision": False},
        "models": [{
            "id": "qwen/qwen3.5-9b",
            "model_id": "qwen/qwen3.5-9b",
            "capabilities_snapshot": {
                "tasks": ["chat"],
                "input_modalities": ["text"],
                "output_modalities": ["text"],
            },
        }],
        "last_probe": {
            "vision_ok": None,
            "vision_probed": False,
            "vision_probe_skip_reason": "manual vision capability disabled",
            "vision_model": "qwen/qwen3.5-9b",
        },
    })

    output = _query_vision()

    assert "- Provider: LM Studio" in output
    assert "- Vision readiness: vision disabled for endpoint" in output
    assert "- Vision probe skipped: manual vision capability disabled" in output
    assert "- Vision compatibility: manual vision capability disabled" in output


def test_row_bot_status_update_setting_offers_vision_model():
    from row_bot.tools.row_bot_status_tool import RowBotStatusTool

    tools = {tool.name: tool for tool in RowBotStatusTool().as_langchain_tools()}
    schema = tools["row_bot_update_setting"].args_schema.model_json_schema()

    assert "vision_model" in schema["properties"]["setting"]["enum"]


def test_provider_status_summarizes_custom_probe_without_reprobe(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    from row_bot.providers.custom import save_custom_endpoint
    from row_bot.providers.status import summarize_providers

    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    save_custom_endpoint({
        "id": "lm-studio",
        "name": "LM Studio",
        "base_url": "http://127.0.0.1:1234/v1",
        "auth_required": False,
        "models": [{"id": "qwen/qwen3.5-9b", "model_id": "qwen/qwen3.5-9b"}],
        "last_probe": {
            "classification": "agent_ready",
            "tool_round_trip": True,
            "streaming_tool_calling": True,
            "vision_probed": False,
            "vision_probe_skip_reason": "manual vision capability disabled",
        },
    })

    output = summarize_providers()

    assert "LM Studio" in output
    assert "probe agent ready" in output
    assert "round-trip ok" in output
    assert "stream tools ok" in output
    assert "vision not run (manual vision capability disabled)" in output



@pytest.mark.parametrize("saved,line", [
    ({"openai", "google"}, "- Live voice: OpenAI Realtime and Gemini Live ready; Grok Voice needs a key "
                           "(the person adds it in [Providers](/settings/models#providers-api))"),
    ({"openai", "google", "xai"}, "- Live voice: OpenAI Realtime, Gemini Live and Grok Voice ready\n"),
])
def test_row_bot_status_voice_says_which_live_voice_fronts_need_a_key(monkeypatch, saved, line):
    from row_bot.tools.row_bot_status_tool import _query_voice

    monkeypatch.setattr("row_bot.voice.provider_base.provider_api_key",
                        lambda credential: "synthetic-key" if credential in saved else "")
    output = _query_voice() + "\n"
    assert line in output and "synthetic-key" not in output


def test_row_bot_status_storage_says_what_row_bot_keeps_and_the_free_space(monkeypatch):
    from row_bot import storage_areas
    from row_bot.tools.row_bot_status_tool import _QUERY_HANDLERS

    monkeypatch.setattr(storage_areas, "view", lambda: {
        "drive": "D:", "free_bytes": 250 * 1024**3, "summing": False,
        "areas": [{"label": "Models and runtimes", "size_bytes": 3 * 1024**3},
                  {"label": "Chats", "size_bytes": None}]})

    lines = _QUERY_HANDLERS["storage"]().splitlines()

    assert lines[0].startswith("**Storage**") and "/settings/storage#storage-areas" in lines[0]
    assert lines[1].startswith("- Free: ") and lines[1].endswith(" on D:")
    assert lines[3] == "- Chats: still counting"
