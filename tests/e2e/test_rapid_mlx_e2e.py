"""Opt-in chat smoke test against a running Rapid-MLX server."""

import os

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from row_bot.providers import config, custom, runtime


pytestmark = pytest.mark.e2e


def test_rapid_mlx_lists_models_and_completes_chat(tmp_path, monkeypatch) -> None:
    base_url = os.environ.get("ROW_BOT_RAPID_MLX_BASE_URL", "").strip()
    if not base_url:
        pytest.skip("Set ROW_BOT_RAPID_MLX_BASE_URL to a running Rapid-MLX server's /v1 URL")

    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "providers.json")
    custom.save_custom_endpoint({
        "id": "rapid-mlx",
        "name": "Rapid-MLX",
        "profile": "rapid_mlx",
        "base_url": base_url,
        "execution_location": "local",
        "reasoning_effort": "none",
    }, manage_secret=False)
    models = custom.refresh_custom_endpoint_models("rapid-mlx", strict=True)
    model_ids = [info.model_id for info in models]
    print(f"Rapid-MLX catalog: {model_ids}")
    model_id = os.environ.get("ROW_BOT_RAPID_MLX_MODEL") or next(
        (info.model_id for info in models if info.tool_calling), ""
    )
    assert model_id and model_id in model_ids, "Expected a chat model with tool calling in the catalog"
    chat = runtime.create_chat_model(model_id, provider_id=custom.custom_provider_id("rapid-mlx"))
    tool = {"type": "function", "function": {"name": "get_color", "parameters": {"type": "object"}}}
    reply = chat.bind_tools([tool], tool_choice="none").invoke([
        HumanMessage(content=[{"type": "text", "text": "Reply with just the color from the tool result."}]),
        AIMessage(content="", tool_calls=[{"name": "get_color", "args": {}, "id": "call_color"}]),
        ToolMessage(content="cobalt", tool_call_id="call_color"),
    ], max_tokens=64)
    print(f"Rapid-MLX chat ({model_id}): {reply.content!r}")
    assert isinstance(reply.content, str) and "cobalt" in reply.content.lower()
