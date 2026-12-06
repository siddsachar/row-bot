from types import SimpleNamespace


class _FakeOllamaClient:
    def __init__(self):
        self.calls = []

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        return {"message": {"content": "vision ok"}}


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


def test_local_vision_strips_ollama_provider_ref(monkeypatch):
    import row_bot.vision as vision

    client = _FakeOllamaClient()
    svc = vision.VisionService()
    svc._model = "model:ollama:gemma3:4b"

    monkeypatch.setattr(vision, "_ollama_mod", SimpleNamespace())
    monkeypatch.setattr("row_bot.models._ollama_client", lambda: client)

    assert svc._analyze_ollama_local("abc123", "what is visible?") == "vision ok"
    assert client.calls[0]["model"] == "gemma3:4b"


def test_local_vision_keeps_bare_ollama_model(monkeypatch):
    import row_bot.vision as vision

    client = _FakeOllamaClient()
    svc = vision.VisionService()
    svc._model = "gemma3:4b"

    monkeypatch.setattr(vision, "_ollama_mod", SimpleNamespace())
    monkeypatch.setattr("row_bot.models._ollama_client", lambda: client)

    assert svc._analyze_ollama_local("abc123", "what is visible?") == "vision ok"
    assert client.calls[0]["model"] == "gemma3:4b"


def test_vision_provider_ref_routes_provider_path(monkeypatch):
    import row_bot.vision as vision

    calls = []
    svc = vision.VisionService()
    svc._model = "model:codex:gpt-5.5"

    monkeypatch.setattr(
        svc,
        "_analyze_provider",
        lambda b64, question, **_kwargs: calls.append((b64, question)) or "provider ok",
    )
    monkeypatch.setattr(svc, "_analyze_ollama_local", lambda b64, question: "local bad")

    assert svc.analyze(b"image-bytes", "describe") == "provider ok"
    assert calls and calls[0][1] == "describe"


def test_custom_openai_vision_ref_routes_provider_runtime(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    import row_bot.vision as vision

    captured = {}
    svc = vision.VisionService()
    svc._model = "model:custom_openai_lm-studio:qwen/qwen3.5-vl"
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")

    class _FakeLLM:
        def invoke(self, messages):
            captured["messages"] = messages
            return SimpleNamespace(content="custom vision ok")

    def _get_llm_for(model_ref):
        captured["model_ref"] = model_ref
        return _FakeLLM()

    monkeypatch.setattr("row_bot.models.get_llm_for", _get_llm_for)
    monkeypatch.setattr(svc, "_analyze_ollama_local", lambda b64, question: "ollama bad")

    assert svc.analyze(b"image-bytes", "describe") == "custom vision ok"
    assert captured["model_ref"] == "model:custom_openai_lm-studio:qwen/qwen3.5-vl"
    content = captured["messages"][0].content
    assert content[0] == {"type": "text", "text": "describe"}
    assert content[1]["type"] == "image_url"


def test_provider_vision_preserves_png_mime_type(monkeypatch):
    import row_bot.vision as vision

    captured = {}
    svc = vision.VisionService()
    svc._model = "model:codex:gpt-5.6-sol"

    class _FakeLLM:
        def invoke(self, messages):
            captured["messages"] = messages
            return SimpleNamespace(content="png vision ok")

    monkeypatch.setattr("row_bot.models.get_llm_for", lambda _model_ref: _FakeLLM())

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"deterministic-test-image"
    assert svc.analyze(png_bytes, "locate the canvas") == "png vision ok"
    content = captured["messages"][0].content
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_vision_compatibility_uses_cached_ollama_vision_metadata(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    import row_bot.vision as vision

    model_id = "qwen3.6:35b-a3b-mtp-q4_K_M"
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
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

    result = vision.vision_model_compatibility(f"model:ollama:{model_id}")

    assert result["usable"] is True
    assert result["explicit"] is False


def test_vision_compatibility_rejects_cached_text_only_ollama_metadata(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    import row_bot.vision as vision

    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    _write_ollama_catalog_cache(monkeypatch, tmp_path, [{
        "provider_id": "ollama",
        "model_id": "plain-text-local:latest",
        "capabilities_snapshot": {
            "capabilities": ["chat", "streaming", "text"],
            "input_modalities": ["text"],
            "output_modalities": ["text"],
            "tasks": ["chat"],
            "transport": "ollama_chat",
        },
    }])

    result = vision.vision_model_compatibility("model:ollama:plain-text-local:latest")

    assert result["usable"] is False
    assert result["explicit"] is True
    assert "not compatible with vision" in result["reason"]


def test_custom_openai_vision_ref_blocks_manual_disabled_endpoint(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    import row_bot.vision as vision
    from row_bot.providers.custom import custom_provider_id, save_custom_endpoint

    provider_id = custom_provider_id("lm-studio")
    svc = vision.VisionService()
    svc._model = f"model:{provider_id}:qwen/qwen3.5-9b"
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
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
    })

    monkeypatch.setattr(svc, "_analyze_provider", lambda b64, question: (_ for _ in ()).throw(AssertionError("provider called")))

    result = svc.analyze(b"image-bytes", "describe")

    assert "no longer marked as image-capable" in result
    assert "manual vision capability disabled" in result


def test_vision_compatibility_allows_unknown_provider_metadata(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    import row_bot.vision as vision

    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")

    result = vision.vision_model_compatibility("model:custom_openai_lab:unknown-vl")

    assert result["usable"] is True
    assert result["explicit"] is False


def test_provider_vision_error_names_selected_provider_not_ollama(monkeypatch):
    import row_bot.vision as vision

    svc = vision.VisionService()
    svc._model = "model:custom_openai_lab:local-vl"

    def _raise(model_ref):
        raise ValueError("connection refused")

    monkeypatch.setattr("row_bot.models.get_llm_for", _raise)

    result = svc.analyze(b"image-bytes", "describe")

    assert "custom_openai_lab" in result
    assert "local-vl" in result
    assert "Ollama" not in result


def _ollama_reports(monkeypatch, tmp_path, reports, host=None):
    """No catalog yet (a fresh profile); the Ollama here reports *reports* per model; the shows asked are listed."""
    import row_bot.providers.capability_resolution as resolution
    import row_bot.providers.config as provider_config
    import row_bot.providers.model_catalog as catalog

    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    _write_ollama_catalog_cache(monkeypatch, tmp_path, [])
    monkeypatch.setattr(resolution, "_OLLAMA_REPORTED", {})
    if host is None:
        monkeypatch.delenv("OLLAMA_HOST", raising=False)
    else:
        monkeypatch.setenv("OLLAMA_HOST", host)
    asked = []

    def show(model_ids):
        asked.extend(model_ids)
        return {model_id: {"capabilities": reports[model_id]} for model_id in model_ids if model_id in reports}

    monkeypatch.setattr(catalog, "_probe_ollama_show_metadata", show)
    return asked


def test_a_local_model_ollama_says_can_see_gets_images_on_a_fresh_profile(tmp_path, monkeypatch):
    import row_bot.vision as vision
    from row_bot.browser import model_view

    model = "row-bot-personal-v9:abc"  # In no family list: only Ollama knows it sees.
    asked = _ollama_reports(monkeypatch, tmp_path, {model: ["completion", "vision", "tools"]})

    assert vision.vision_model_compatibility(f"model:ollama:{model}")["usable"] is True
    assert model_view.model_sees_images(f"model:ollama:{model}") is True
    assert asked == [model], "asked once, then kept"


def test_ollamas_own_answer_wins_over_the_family_list(tmp_path, monkeypatch):
    import row_bot.vision as vision

    _ollama_reports(monkeypatch, tmp_path, {"qwen3.5:4b-prec": ["completion", "tools"]})

    result = vision.vision_model_compatibility("model:ollama:qwen3.5:4b-prec")

    assert result["usable"] is False and result["explicit"] is True, "built without its image part, so no images"


def test_without_an_answer_the_family_list_knows_the_newer_qwen_models_see(tmp_path, monkeypatch):
    import row_bot.vision as vision

    _ollama_reports(monkeypatch, tmp_path, {})

    for model in ("qwen3.5:9b", "qwen3.6:27b-q4_K_M", "qwen3.8:27b"):
        assert vision.vision_model_compatibility(f"model:ollama:{model}")["usable"] is True, model


def test_an_ollama_on_another_computer_is_never_asked(tmp_path, monkeypatch):
    import row_bot.vision as vision

    asked = _ollama_reports(monkeypatch, tmp_path, {"row-bot-personal-v9:abc": ["vision"]}, host="192.168.1.20")

    result = vision.vision_model_compatibility("model:ollama:row-bot-personal-v9:abc")

    assert asked == [] and result["usable"] is False, "only the family list's guess, which doesn't know it"


def test_an_older_ollama_that_doesnt_list_capabilities_leaves_it_to_the_family_list(tmp_path, monkeypatch):
    import row_bot.providers.capability_resolution as resolution
    import row_bot.providers.config as provider_config
    import row_bot.providers.model_catalog as catalog
    import row_bot.vision as vision

    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    _write_ollama_catalog_cache(monkeypatch, tmp_path, [])
    monkeypatch.setattr(resolution, "_OLLAMA_REPORTED", {})
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setattr(catalog, "_probe_ollama_show_metadata", lambda model_ids: {
        model_id: {"family": "qwen35", "context_window": 32768} for model_id in model_ids})

    assert vision.vision_model_compatibility("model:ollama:qwen3.8:27b")["usable"] is True, "not 'no vision'"
    assert vision.vision_model_compatibility("model:ollama:plain-local:1b")["usable"] is False
