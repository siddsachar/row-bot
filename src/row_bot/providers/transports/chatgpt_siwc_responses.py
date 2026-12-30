"""Chat on ChatGPT's official route: ``POST https://api.openai.com/v1/responses`` with the person's plan (C1).

The request is the Codex transport's (``codex_responses``), which already keeps to what plan usage accepts
(developers.openai.com/siwc/token-sharing-open-source/preview-limitations): ``store: false`` and ``stream: true``,
the whole history in ``input``, the system prompt as ``instructions`` (never a system-role item), function tools only,
and none of temperature, max_output_tokens, metadata, truncation or the hosted tools. What differs is who signs the
request, where it goes, and what OpenAI's plan-usage errors mean to the person.
"""
from __future__ import annotations

import logging
from typing import Any, Iterator

from row_bot.version import __version__
from row_bot.providers import chatgpt_siwc as siwc
from row_bot.providers.transports import codex_responses
from row_bot.providers.transports.codex_responses import CodexBusyError, ChatCodexResponses, _safe_response_text

logger = logging.getLogger(__name__)

#: Fields Row-Bot adds for speed that plan usage might refuse (``subscription_sharing_unsupported_capability`` names
#: one in ``error.param``): the request is asked again once without it. Anything else refused is said plainly.
OPTIONAL_FIELDS = frozenset({"prompt_cache_key", "include", "parallel_tool_calls", "reasoning"})
_BUSY_CODES = frozenset({"subscription_sharing_usage_unavailable", "subscription_sharing_user_unavailable"})


class UnsupportedCapability(RuntimeError):
    def __init__(self, message: str, param: str) -> None:
        super().__init__(message)
        self.param = param


class ChatGPTPlanResponses(ChatCodexResponses):
    """LangChain chat model on the person's ChatGPT plan through OpenAI's official programme."""

    base_url: str = siwc.SIWC_BASE_URL

    @property
    def _llm_type(self) -> str:
        return "chatgpt_siwc_responses"

    def _request_body(self, messages: list, **kwargs: Any) -> dict[str, Any]:
        body = super()._request_body(messages, **kwargs)
        body.pop("client_metadata", None)  # Codex's own installation id: not this route's.
        return body

    def _iter_response_events(self, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        if siwc.usage_paused():
            raise RuntimeError(siwc.USAGE_LIMIT)
        dropped: set[str] = set()
        while True:
            try:
                finished = False
                for event in super()._iter_response_events(body):
                    finished = finished or event.get("type") in {"response.completed", "response.incomplete"}
                    yield event
                if not finished:
                    from row_bot.cancellation import current_cancellation_scope

                    scope = current_cancellation_scope()
                    if scope is None or not scope.is_cancelled():
                        # Only response.completed is success; a stream that stops before it was interrupted.
                        raise CodexBusyError("ChatGPT's reply stopped before it finished.")
                return
            except UnsupportedCapability as exc:
                if exc.param not in OPTIONAL_FIELDS or exc.param not in body or exc.param in dropped:
                    raise
                logger.info("chatgpt_siwc: plan usage refused %s; asking again without it", exc.param)
                dropped.add(exc.param)
                body = {key: value for key, value in body.items() if key != exc.param}
            except RuntimeError as exc:
                mapped = _stream_failure(exc)
                if mapped is exc:
                    raise
                raise mapped from exc

    def _refresh_access_token_if_possible(self) -> bool:
        if self._captured_snapshot is not None:
            return False
        credentials = siwc.chatgpt_siwc_runtime_credentials(refresh_if_needed=False)
        if not credentials.refresh_token:
            return False
        siwc.refresh_saved_chatgpt_siwc(credentials.refresh_token)
        return True

    def _raise_for_status(self, response: Any) -> None:
        status_code = int(getattr(response, "status_code", 0) or 0)
        if status_code < 200 or status_code >= 300:
            raise request_failed(status_code, response, self.model_name)

    def _headers(self) -> dict[str, str]:
        if self._captured_validate is not None:
            self._captured_validate()
        if self._captured_snapshot is None:
            credentials = siwc.chatgpt_siwc_runtime_credentials(refresh_if_needed=True)
        else:
            credentials = siwc.chatgpt_siwc_runtime_credentials(refresh_if_needed=False,
                                                                _snapshot=self._captured_snapshot)
        if not credentials.access_token:
            raise RuntimeError(siwc.SIGN_IN_AGAIN)
        if not credentials.plan_usage:
            # The granted scope is checked before any request uses the plan.
            raise RuntimeError(siwc.PLAN_USAGE_OFF)
        return {
            "Authorization": f"Bearer {credentials.access_token}",
            "User-Agent": f"Row-Bot/{__version__}",
            "Accept": "text/event-stream",
            "Content-Type": "application/json",
        }


def _error(response: Any) -> tuple[str, str]:
    try:
        if getattr(response, "is_stream_consumed", True) is False and hasattr(response, "read"):
            response.read()
        payload = response.json()
    except Exception:
        return "", ""
    error = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(error, dict):
        return "", ""
    return str(error.get("code") or "")[:100], str(error.get("param") or "")[:100]


def _for_code(code: str, status_code: int, detail: str, model: str) -> RuntimeError | None:
    """What one of OpenAI's plan-usage codes means to the person (errors-and-recovery), or None for another."""
    if code == "subscription_sharing_usage_limit_exceeded":
        siwc.pause_for_usage_limit()
        return RuntimeError(siwc.USAGE_LIMIT)
    if code == "subscription_sharing_user_not_eligible":
        siwc.mark_not_eligible()
        return RuntimeError(siwc.NOT_ELIGIBLE)
    if code in _BUSY_CODES:
        return CodexBusyError(f"ChatGPT's plan usage is unavailable for a moment (HTTP {status_code or 503}).")
    if code == "subscription_sharing_invalid_user":
        return RuntimeError(siwc.SIGN_IN_AGAIN)
    if code.startswith("chatpass_v2_") or code == "subscription_sharing_route_not_supported":
        return RuntimeError("OpenAI didn't accept this request on your ChatGPT plan "
                            f"({code}). Sign in again with the official route, or use the ChatGPT (Codex) sign-in.")
    return None


def request_failed(status_code: int, response: Any, model: str) -> RuntimeError:
    code, param = _error(response)
    detail = _safe_response_text(response)
    if code == "subscription_sharing_unsupported_capability":
        return UnsupportedCapability(
            f"{model} on your ChatGPT plan doesn't support {param or 'part of this request'}.", param)
    mapped = _for_code(code, status_code, detail, model)
    if mapped is not None:
        return mapped
    if status_code == 401:
        return RuntimeError(siwc.SIGN_IN_AGAIN)
    if status_code == 403:
        return RuntimeError(f"OpenAI refused this request on your ChatGPT plan: {detail}")
    return codex_responses._request_failed(status_code, response, model)


def _stream_failure(exc: RuntimeError) -> RuntimeError:
    """A ``response.failed`` partway through: the same meanings as before the stream opened."""
    code = getattr(exc, "code", "")
    if not code or isinstance(exc, UnsupportedCapability):
        return exc
    return _for_code(code, 0, str(exc), "") or exc


def responses_output(*, model: str, instructions: str, items: list[dict[str, Any]], tools: list[dict[str, Any]],
                     session: str = "", timeout: float = 300.0, http_client: Any | None = None) -> dict[str, Any]:
    """One request on the official route for a loop that keeps its own history (``watch_video`` on the plan, W8).

    The body is the chat's own (``_request_body``), so every rule above holds; only ``input`` is the caller's *items*,
    the whole history each time. Returns ``{"output": [...], "usage": {...}}``: the reply's finished items in the form
    they are sent back in a later ``input`` (reasoning with its ciphertext, function calls, the assistant's words),
    and its usage."""
    from langchain_core.messages import SystemMessage

    from row_bot.providers.transports.responses_reasoning import replayable_reasoning_item

    chat = ChatGPTPlanResponses(model_name=model, session_id=session, timeout=timeout, http_client=http_client)
    body = {**chat._request_body([SystemMessage(instructions)], tools=tools), "input": list(items)}
    events: list[dict[str, Any]] = []
    for event in chat._events_when_free(body, delivered=lambda: False):
        if event.get("type") == codex_responses._RESTART:
            events.clear()
        else:
            events.append(event)
    output: list[dict[str, Any]] = []
    for event in events:
        item = event.get("item") if event.get("type") == "response.output_item.done" else None
        if not isinstance(item, dict):
            continue
        if item.get("type") == "reasoning":
            replayed = replayable_reasoning_item(item)
            if replayed is not None:
                output.append(replayed)
        elif item.get("type") == "function_call":
            output.append({key: item.get(key) for key in ("type", "call_id", "name", "arguments")})
        elif item.get("type") == "message":
            output.append({"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": str(part.get("text") or "")} for part in item.get("content") or []
                if isinstance(part, dict) and part.get("type") == "output_text"]})
    final = next((event.get("response") for event in reversed(events)
                  if event.get("type") in codex_responses._FINAL_RESPONSE_EVENTS
                  and isinstance(event.get("response"), dict)), {})
    usage = final.get("usage")
    return {"output": output, "usage": dict(usage) if isinstance(usage, dict) else {}}
