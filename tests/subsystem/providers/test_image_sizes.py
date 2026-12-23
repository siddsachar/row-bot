"""A picture size no other provider takes still reaches the one that does: generate_image takes any width x
height and each provider family is sent that size or the nearest it takes (fake HTTP and SDKs only)."""
# ruff: noqa: F401, F811 (the media fixture is imported)
from __future__ import annotations

import base64
import io
import sys
from types import SimpleNamespace

import pytest
from PIL import Image

from tests.subsystem.providers.test_media_routes import _Response, media

pytestmark = pytest.mark.subsystem


def _png(width: int, height: int) -> str:
    out = io.BytesIO()
    Image.new("RGB", (width, height), (40, 90, 160)).save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")


@pytest.mark.parametrize(("selection", "path", "sent"), [
    ("openrouter/bytedance-seed/seedream-4.5", "/images", {"aspect_ratio": "4:3"}),
    ("together/black-forest-labs/FLUX.1-schnell", "/images/generations", {"width": 1280, "height": 960}),
    ("minimax/image-01", "/image_generation", {"aspect_ratio": "4:3"}),
    ("minimax/MiniMax-H3-Image", "/images/generations", {"size": "1280x960"}),
])
def test_providers_on_their_own_apis_get_the_size_or_their_nearest_shape(media, selection, path, sent):
    media.image = selection
    media.answers[("POST", path)] = [_Response({"data": {"image_base64": [_png(128, 96)]}, "base_resp": {}}
                                               if path == "/image_generation" else {"data": [{"b64_json": _png(128, 96)}]})]

    result = media.image_tool._generate_image("a lighthouse", size="1280x960")

    assert result.startswith("Image generated successfully.")
    assert sent.items() <= media.calls[0].json.items()


def test_zai_gets_its_nearest_size_and_the_picture_is_cropped_to_the_shape_asked(media):
    media.image = "zai/glm-image"
    media.answers[("POST", "/images/generations")] = [_Response({"data": [{"url": "https://cdn.z.ai/out/1.png"}]})]
    media.answers[("GET", "/out/1.png")] = [_Response(content=base64.b64decode(_png(147, 99)))]

    result = media.image_tool._generate_image("a lighthouse", size="1280x960")

    assert media.calls[0].json["size"] == "1568x1056"
    assert "Cropped to 4:3" in result


def test_qwen_gets_the_size_asked(media):
    media.image = "dashscope/qwen-image-2.0"
    media.answers[("POST", "/multimodal-generation/generation")] = [_Response({"output": {"choices": [
        {"message": {"content": [{"image": "https://oss.example/1.png"}]}}]}})]
    media.answers[("GET", "/1.png")] = [_Response(content=base64.b64decode(_png(128, 96)))]

    media.image_tool._generate_image("a lighthouse", size="2048x1536")

    assert media.calls[0].json["parameters"]["size"] == "2048*1536"


@pytest.mark.parametrize(("model", "sent"), [("gpt-image-2", "2560x1440"), ("gpt-image-1.5", "1536x1024")])
def test_openai_gets_the_size_asked_or_a_fixed_size_models_nearest(media, monkeypatch, model, sent):
    requests = []
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=lambda **kwargs: SimpleNamespace(
        images=SimpleNamespace(generate=lambda **request: requests.append(request) or SimpleNamespace(
            data=[SimpleNamespace(b64_json=_png(160, 90))])))))
    media.image = f"openai/{model}"

    media.image_tool._generate_image("a lighthouse", size="2560x1440")

    assert requests[0]["size"] == sent


@pytest.mark.parametrize(("model", "aspect"), [("gemini-3.1-flash-image-preview", "21:9"),
                                               ("imagen-5.0-generate-001", "16:9")])
def test_google_gets_its_nearest_aspect_ratio(media, monkeypatch, model, aspect):
    sent = []

    def generate_images(**request):
        sent.append(request["config"].aspect_ratio)
        return SimpleNamespace(generated_images=[SimpleNamespace(image=SimpleNamespace(
            image_bytes=base64.b64decode(_png(160, 90))))])

    def generate_content(**request):
        sent.append(request["config"].image_config.aspect_ratio)
        part = SimpleNamespace(inline_data=SimpleNamespace(data=base64.b64decode(_png(210, 90))))
        return SimpleNamespace(parts=[part])

    client = SimpleNamespace(models=SimpleNamespace(generate_images=generate_images, generate_content=generate_content))
    monkeypatch.setattr(media.image_tool, "_get_client", lambda: (client, "Google", "google"))
    media.image = f"google/{model}"

    result = media.image_tool._generate_image("a lighthouse", size="2520x1080")

    assert sent == [aspect] and f"Aspect ratio: {aspect}" in result


def test_xai_gets_its_nearest_aspect_ratio(media, monkeypatch):
    from row_bot.providers import xai_media

    sent = []
    monkeypatch.setattr(xai_media, "xai_media_json_request", lambda provider, method, path, *, json, timeout: (
        sent.append(json) or {"data": [{"b64_json": _png(200, 100)}]}))
    media.image = "xai/grok-imagine-image"

    media.image_tool._generate_image("a lighthouse", size="2000x1000")

    assert sent[0]["aspect_ratio"] == "2:1"

