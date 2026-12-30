"""A built-in provider's saved key goes only to that provider's own address, with only what Row-Bot sends.

Provider SDKs, and LangChain around them, take an address, an account and headers from the computer's environment
where their caller names none. Row-Bot names them, from the provider catalog, wherever it hands over a key. Another
server, such as a company gateway, is a custom endpoint: the person adds it in Settings › Models and sees it there.

A proxy is something else: it passes the encrypted traffic on. The system's own, ``ANTHROPIC_PROXY`` and
``OPENAI_PROXY`` are used.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from functools import lru_cache
from typing import Any

logger = logging.getLogger(__name__)

# What the SDKs would follow: an address, an account, headers, or Google's other service.
NOT_FOLLOWED = (
    "OPENAI_BASE_URL", "OPENAI_API_BASE", "OPENAI_ORG_ID", "OPENAI_ORGANIZATION", "OPENAI_PROJECT_ID",
    "OPENAI_CUSTOM_HEADERS", "OPENAI_API_TYPE",
    "ANTHROPIC_BASE_URL", "ANTHROPIC_API_URL", "ANTHROPIC_CUSTOM_HEADERS",
    "GOOGLE_GEMINI_BASE_URL", "GOOGLE_VERTEX_BASE_URL", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_ENTERPRISE",
    "OPENROUTER_API_BASE",
)
# These SDKs add the version to the address themselves.
_VERSION = {"anthropic": "/v1", "google": "/v1beta"}


def provider_address(provider_id: str) -> str:
    """The built-in provider's own address, as its SDK takes it."""
    from row_bot.providers.catalog import get_provider_definition

    _say_what_is_not_followed()
    definition = get_provider_definition(provider_id)
    if definition is None or not definition.base_url:
        raise ValueError(f"{provider_id} has no address of its own")
    return definition.base_url.removesuffix(_VERSION.get(provider_id, ""))


def own_headers(client: Any, headers: Mapping[str, str] | None = None) -> Any:
    """*client*, an OpenAI or Anthropic SDK client, sending *headers* and nothing from the environment: no
    organization, project or header. The SDKs add the environment's headers to those they are given, so this is done
    to the finished client."""
    _say_what_is_not_followed()
    client._custom_headers = dict(headers or {})
    for account in ("organization", "project"):
        if hasattr(client, account):
            setattr(client, account, None)
    return client


def own_openai_model(model: Any) -> Any:
    """A LangChain model on the OpenAI SDK (chat or search), its clients sending only what Row-Bot gave it."""
    import openai

    clients = [getattr(getattr(model, name, None), "_client", None) for name in ("client", "async_client")]
    clients += [getattr(model, name, None) for name in ("root_client", "root_async_client")]
    for client in clients:
        if isinstance(client, (openai.OpenAI, openai.AsyncOpenAI)):
            own_headers(client, model.default_headers)
    return model


def openai_proxy() -> dict[str, str]:
    """``OPENAI_PROXY`` for an ``httpx`` client, as LangChain used it; nothing when it isn't set or can't be used."""
    address = os.environ.get("OPENAI_PROXY") or ""
    return {"proxy": address} if address and _usable_proxy(address) else {}


@lru_cache(maxsize=4)
def _usable_proxy(address: str) -> bool:
    import httpx

    try:
        httpx.HTTPTransport(proxy=address).close()
    except (ValueError, ImportError, httpx.InvalidURL):
        logger.warning("OPENAI_PROXY can't be used as a proxy address, so OpenAI chats connect without it")
        return False
    return True


@lru_cache(maxsize=1)
def _say_what_is_not_followed() -> None:
    """Once, and never a value: it may hold a key."""
    if found := [name for name in NOT_FOLLOWED if os.environ.get(name)]:
        logger.warning(
            "Set on this computer and not used with a provider's saved key: %s. To chat through a gateway, add it "
            "as a custom endpoint in Settings › Models.", ", ".join(found))
