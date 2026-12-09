"""MiniMax model capabilities and the API region used by the configured account."""
from __future__ import annotations

import os

API_ORIGIN = "https://api.minimax.cn" if os.getenv("ROW_BOT_MINIMAX_CN") == "1" else "https://api.minimax.io"
ANTHROPIC_BASE_URL = f"{API_ORIGIN}/anthropic"

H3_IMAGE_MODELS = {
    "MiniMax-H3-Image": "MiniMax H3 Image",
    "MiniMax-H3-Image-Highspeed": "MiniMax H3 Image Highspeed",
}


def supports_multimodal_input(model_id: str) -> bool:
    model_id = model_id.lower()
    return model_id == "minimax-m4" or model_id.startswith("minimax-m3")
