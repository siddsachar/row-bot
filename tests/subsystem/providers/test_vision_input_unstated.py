"""A picture for a custom endpoint whose server doesn't say if its model sees images (Vision input on Auto).

Row-Bot sends no picture and says what to turn on. Where it knows the model can't see, it says that instead. The
endpoint is a small gateway on loopback; nothing leaves the machine.
"""

from __future__ import annotations

import io
import json
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from row_bot import vision, vision_runtime
from row_bot.application import workspace_setup
from row_bot.file_context import process_attached_files
from row_bot.providers import custom
from tests.subsystem.providers import test_anthropic_format_endpoints as gateways

store = gateways.store
own_store = gateways.own_store
pytestmark = pytest.mark.subsystem

REF = f"model:{gateways.PROVIDER}:{gateways.MODEL}"
CANT_TELL = "Row-Bot can't tell if the chat model sees images"
CANT_SEE = "The chat model can't see images."


@pytest.fixture(autouse=True)
def service(monkeypatch) -> vision.VisionService:
    """Vision on, "Same as main model"."""
    chosen = vision.VisionService()
    chosen._model, chosen._enabled = "", True
    monkeypatch.setattr(vision_runtime, "_vision_service", chosen)
    return chosen


def _attach(service: vision.VisionService, ref: str = REF) -> str:
    """What the model reads for a message with a picture."""
    picture = io.BytesIO()
    Image.new("RGB", (32, 32), "red").save(picture, format="PNG")
    context, _, _ = process_attached_files([{"name": "card.png", "data": picture.getvalue()}], service, {}, ref)
    return context


def _status(ref: str = REF) -> tuple[bool | None, str]:
    status = workspace_setup.model_status(
        SimpleNamespace(readiness_factory=lambda _controls: True),
        {"model_selection": {"provider_id": ref.split(":")[1], "model_ref": ref}, "runtime_mode": "agent"})
    return status["sees_images"], status["vision_endpoint_id"]


def _pictures(asked: list[tuple[str, dict[str, Any]]]) -> int:
    return sum('"type": "image"' in json.dumps(body) for _path, body in asked)


def test_on_auto_no_picture_goes_out_until_vision_input_is_turned_on(service):
    with gateways._gateway() as gateway:
        gateways._create(gateway.url)
        gateways._act("probe")
        assert _status() == (False, "gateway")
        assert CANT_TELL in _attach(service) and "vision analysis failed" in _attach(service)
        assert _pictures(gateway.asked) == 0, "neither the endpoint's check nor the chat sent one"

        gateways.execute(gateways.command("provider.endpoint.save", gateways._fields(gateway.url, vision_mode="on")))
        assert _status() == (None, ""), "the message box's note goes with the change, before its models are read again"
        gateways._act("refresh")
        assert _status() == (None, "")
        assert "ALREADY ANALYZED" in (said := _attach(service)) and "red" in said
        assert _pictures(gateway.asked) == 1

        gateways.execute(gateways.command("provider.endpoint.save", gateways._fields(gateway.url, vision_mode="off")))
        gateways._act("refresh")
        assert _status() == (False, "")
        assert CANT_SEE in _attach(service)
        assert _pictures(gateway.asked) == 1


def test_a_chosen_vision_model_describes_the_picture_and_nothing_is_said(service, monkeypatch):
    with gateways._gateway() as gateway:
        gateways._create(gateway.url)
        gateways._act("refresh")
        service._model = "model:openai:gpt-5"
        monkeypatch.setattr(service, "_invoke_provider", lambda _content, model: f"A red card, says {model}.")

        assert _status() == (None, "")
        assert "A red card, says model:openai:gpt-5." in _attach(service)
        service._enabled = False
        assert _status() == (False, ""), "with Vision off the endpoint isn't what stops it"


@pytest.mark.parametrize(("says", "endpoint"), [
    ({}, "gateway"),
    ({"type": "model", "display_name": "Sonnet"}, "gateway"),
    ({"supports_vision": None, "input": 0.000003}, "gateway"),  # Null says nothing; a price isn't a kind of input.
    ({"modalities": {"audio": False}}, "gateway"),
    ({"supports_vision": False}, ""),
    ({"input_modalities": ["text"]}, ""),
    ({"modalities": {"vision": False, "audio": False}}, ""),  # llama.cpp
    ({"type": "llm"}, ""),  # LM Studio
    ({"capabilities": {"vision": False, "trained_for_tool_use": True}}, ""),
    ({"capabilities": ["completion"]}, ""),
    ({"model_info": {"supports_vision": False}}, ""),
])
@pytest.mark.parametrize("transport", ["openai_chat", "anthropic_messages"])
def test_only_a_server_that_says_nothing_leaves_it_open(service, says, endpoint, transport):
    custom.save_custom_endpoint({"id": "gateway", "base_url": "http://127.0.0.1:9/v1", "transport": transport})
    saved = custom.get_custom_endpoint("gateway")
    custom._store_custom_endpoint_models("gateway", custom.model_infos_from_openai_compatible_catalog(
        saved, {"data": [{"id": gateways.MODEL, **says}]}))

    assert _status() == (False, endpoint)
    assert (CANT_TELL if endpoint else CANT_SEE) in service.cannot_see(REF)


def test_ollamas_own_text_model_keeps_its_words(service, monkeypatch):
    monkeypatch.setattr("row_bot.providers.capability_resolution.ollama_vision_snapshot", lambda _model: {
        "tasks": ["chat"], "input_modalities": ["text"], "output_modalities": ["text"], "capabilities": ["chat"]})

    assert _status("model:ollama:qwen3:8b") == (False, "")
    assert service.cannot_see("model:ollama:qwen3:8b").startswith(CANT_SEE)
