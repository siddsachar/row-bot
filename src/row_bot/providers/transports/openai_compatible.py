from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from contextlib import nullcontext
from typing import Any, Iterator, Sequence

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from pydantic import Field, model_validator

from row_bot.cancellation import current_cancellation_scope
from row_bot.prompt_cache import conversation_cache_ttl, token_usage_to_keep, usage_metadata_from_provider_usage
from row_bot.providers import sampling_presets
from row_bot.providers.capabilities import PROMPT_CACHE_ROUTE_REQUESTY, prompt_cache_route
from row_bot.providers.model_visibility import is_personal_model_endpoint
from row_bot.providers.reasoning import built_in_model_thinks, takes_per_chat_thinking
from row_bot.providers.stop_reason import (CUT_CALL_KEY, THINKING_LIMIT_NOTE_KIND, broken_off, cut_in_a_call,
                                           is_cut_call, stopped_at_output_limit)
from row_bot.providers.tool_protocol import TEXT_CALL_PREFIX, UNREADABLE_CALLS_KEY, new_call_id, read_arguments
from row_bot.providers.tool_schema import gemini_openai_tool, is_gemini_model
from row_bot.providers.transports import local_silence
from row_bot.providers.transports import prompt_cache_breakpoints as cache_breakpoints
from row_bot.providers.transports.local_silence import LocalModelSilentError
from row_bot.turn_context import is_request_only

logger = logging.getLogger(__name__)

# What a server refused by name (HTTP 400) on a route (provider, model), left out from then on: "replay", the
# model's reasoning sent back with its earlier answers, and "effort", the reasoning effort.
_REFUSED: dict[tuple[str, str], set[str]] = {}
_REFUSED_LOCK = threading.Lock()
_REPLAY_FIELDS = ("reasoning_content", "reasoning_details", "reasoning")
_MORE_THAN_LOW = frozenset({"medium", "high", "xhigh", "max", "ultra"})


class EmptyAnswerError(RuntimeError):
    """A server elsewhere sent no text and no tool call, twice in a row: the step ends with no answer."""

OPENAI_COMPATIBLE_READ_TIMEOUT_ENV = "ROW_BOT_OPENAI_COMPATIBLE_READ_TIMEOUT"
DEFAULT_OPENAI_COMPATIBLE_READ_TIMEOUT = 900.0
OPENAI_COMPATIBLE_CONNECT_TIMEOUT = 10.0
OPENAI_COMPATIBLE_WRITE_TIMEOUT = 120.0
OPENAI_COMPATIBLE_POOL_TIMEOUT = 10.0
#: An endpoint that says it is busy (rate-limited or overloaded), or that the network failed to reach (a refused or
#: dropped connection, "Network is unreachable", a timeout), is asked again after these waits, before anything reached
#: the caller: "temporarily rate-limited upstream, retry shortly" and a network blip pass in seconds, and a headless
#: run has nobody to press Try again. The OpenRouter transport backs off the same way.
BUSY_STATUSES = frozenset({429, 502, 503, 504, 529})
BUSY_WAITS_S = (2.0, 5.0, 15.0, 30.0)
# llama-server's own default is no limit, so a local model caught in a loop can write until its window
# is full (one wrote 49K tokens and the server ran out of memory). Qwen's guidance for its thinking
# models is 32,768 output tokens for most work; a caller's or the endpoint's own max_tokens wins.
LLAMA_CPP_REPLY_TOKEN_LIMIT = 32_768


def _default_read_timeout() -> float:
    raw = str(os.environ.get(OPENAI_COMPATIBLE_READ_TIMEOUT_ENV) or "").strip()
    if not raw:
        return DEFAULT_OPENAI_COMPATIBLE_READ_TIMEOUT
    try:
        timeout = float(raw)
    except ValueError:
        timeout = 0.0
    if math.isfinite(timeout) and timeout > 0:
        return timeout
    logger.warning(
        "Ignoring invalid %s; using %.0f seconds",
        OPENAI_COMPATIBLE_READ_TIMEOUT_ENV,
        DEFAULT_OPENAI_COMPATIBLE_READ_TIMEOUT,
    )
    return DEFAULT_OPENAI_COMPATIBLE_READ_TIMEOUT


def _local_runtime_unavailable() -> str:
    """Why the model on this computer (Run on this computer) can't answer now, in words."""

    try:
        from row_bot.local_runtime import server

        reason = server.failure()
    except Exception:  # noqa: BLE001
        reason = None
    if reason == "card_busy":
        return "The graphics card is busy training your personal model; this model runs again when it finishes."
    if reason == "not_installed":
        return "This model isn't on this computer any more. Download it again in Settings › Models."
    return "Row-Bot couldn't start the model on this computer. Repair it in Settings › Models › This computer."


class EndpointBusyError(RuntimeError):
    """The endpoint answered that it is busy (``BUSY_STATUSES``): worth asking again after a wait."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


def _wait_unless_cancelled(seconds: float, scope: Any) -> bool:
    """Sleep *seconds*, waking early (False) if the turn is stopped meanwhile."""
    deadline = time.monotonic() + seconds
    while True:
        if scope is not None and scope.is_cancelled():
            return False
        left = deadline - time.monotonic()
        if left <= 0:
            return True
        time.sleep(min(0.25, left))


class ChatOpenAICompatible(BaseChatModel):
    """OpenAI-compatible chat transport with endpoint-specific normalization."""

    model_name: str
    api_key: str = "not-needed"
    base_url: str
    endpoint: dict[str, Any] = Field(default_factory=dict)
    timeout: float = Field(default_factory=_default_read_timeout)
    http_client: Any | None = None
    reasoning_plan: Any | None = None
    context_captured: bool = False
    captured_context_size: int | None = None
    # The longest reply, unless a call asks for its own (``runtime.with_reply_limit``).
    max_tokens: int | None = None

    @model_validator(mode="after")
    def _personal_models_as_trained(self) -> ChatOpenAICompatible:
        # Learning's personal models think as their endpoint says (off), whatever the chat chose (its L4 constraint).
        if self.reasoning_plan is not None and is_personal_model_endpoint(self.endpoint):
            self.reasoning_plan = None
        return self

    @property
    def _llm_type(self) -> str:
        return "openai_compatible_chat"

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Any],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable:
        return self.bind(tools=[_openai_tool(tool) for tool in tools], tool_choice=tool_choice or "auto", **kwargs)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        body = self._request_body(messages, stream=False, stop=stop, **kwargs)
        response = self._post(body)
        payload = _answer(response, self.endpoint)
        choice = _first_choice(payload)
        message_payload = choice.get("message") if isinstance(choice.get("message"), dict) else {}
        metadata = _response_metadata(payload)
        stop_reason = str(metadata.get("finish_reason") or "")
        _raise_if_broken_off(stop_reason, self.endpoint, self.model_name, payload.get("stop_details"))
        content = _choice_content(message_payload, choice)
        known_tool_names = _known_tool_names(kwargs.get("tools") or [])
        content_text_calls: list[dict[str, Any]] = []
        if known_tool_names:
            cleaned_content, content_text_calls = _clean_text_tool_calls(
                content,
                known_tool_names=known_tool_names,
            )
            content = "" if content_text_calls else cleaned_content
        raw_calls = [call for call in message_payload.get("tool_calls") or [] if isinstance(call, dict)]
        whole_calls = [call for call in raw_calls if not (
            isinstance(call.get("function"), dict) and is_cut_call(call["function"].get("arguments"), stop_reason))]
        if len(whole_calls) < len(raw_calls):
            self._leave_out_cut_call(stop_reason)
            metadata[CUT_CALL_KEY] = True
        unreadable: dict[str, str] = {}
        tool_calls = _tool_calls_from_openai(whole_calls, unreadable)
        additional_kwargs: dict[str, Any] = {UNREADABLE_CALLS_KEY: unreadable} if unreadable else {}
        reasoning = _reasoning_content(message_payload, choice)
        if reasoning:
            additional_kwargs["reasoning_content"] = reasoning
        details = message_payload.get("reasoning_details")
        if isinstance(details, list) and details:
            additional_kwargs["reasoning_details"] = details  # Sent back as they came (OpenRouter's form).
        if not tool_calls:
            tool_calls = content_text_calls or _recover_text_tool_calls_for_empty_response(
                content=content,
                reasoning=reasoning,
                known_tool_names=known_tool_names,
            )
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(
                content=content,
                tool_calls=tool_calls,
                additional_kwargs=additional_kwargs,
                response_metadata=metadata,
                usage_metadata=usage_metadata_from_provider_usage(metadata.get("token_usage")),
            ))],
            llm_output=metadata,
        )

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        """The reply as it streams, or through one non-stream request where streaming can't carry it.

        A stream that shows nothing (no text, thinking or tool call) is asked again without streaming, for a
        server that can't stream what it wrote (a tool call it only returns whole). For a server on this
        computer (``execution_location: "local"``), asking again generates the whole reply a second time, so
        it is asked again only while that can help: when the request carried tools, or no event of the
        stream could be read. A local reply that stopped at its length limit showing nothing ends with
        ``LocalModelSilentError`` (asked again, it fills its limit again), and one the server finished
        empty without tools ends empty; a local stream that receives nothing for
        ``LOCAL_CHAT_IDLE_SECONDS`` ends with the same error, never asked again.

        A reply that reached its length limit while still thinking isn't empty, and the same request mostly
        ends the same way: it ends here as it came, and the caller decides on a next try (the agent does).
        """
        tools = kwargs.get("tools") or []
        if not _endpoint_streaming_supported(
            self.endpoint,
            model_name=self.model_name,
            has_tools=bool(tools),
        ):
            yield from self._stream_via_non_stream(messages, stop=stop, **kwargs)
            return
        body = self._request_body(messages, stream=True, stop=stop, **kwargs)
        logger.info(
            "custom_openai_stream: start provider=%s model=%s base_url=%s profile=%s messages=%d roles=%s content_chars=%d tools=%d",
            self.endpoint.get("provider_id") or "custom",
            self.model_name,
            self.base_url,
            self.endpoint.get("profile") or "generic",
            len(body.get("messages") or []),
            ",".join(str(item.get("role") or "?") for item in body.get("messages") or [] if isinstance(item, dict)),
            sum(len(str(item.get("content") or "")) for item in body.get("messages") or [] if isinstance(item, dict)),
            len(body.get("tools") or []),
        )
        content_seen = False
        reasoning_seen = False
        tool_seen = False
        payload_seen = False
        tool_assembler = _StreamToolCallAssembler(
            provider=str(self.endpoint.get("provider_id") or "custom"),
            model=self.model_name,
        )
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        atlas_anthropic_route = _is_atlascloud_anthropic_route(self.endpoint, self.model_name)
        shown = _ShownText(hold_tool_calls=bool(tools))
        anthropic_tool_assembler = _AnthropicStreamToolCallAssembler(
            provider=str(self.endpoint.get("provider_id") or "custom"),
            model=self.model_name,
        )
        stream_usage: dict[str, Any] = {}
        stop_reason = ""
        stop_details: Any = None
        scope = current_cancellation_scope()
        for payload in self._iter_stream_events(body):
            if scope is not None and scope.is_cancelled():
                return
            payload_seen = True
            if atlas_anthropic_route and _is_anthropic_stream_payload(payload):
                event_payload = _anthropic_event_payload(payload)
                event_type = _anthropic_event_type(event_payload)
                _merge_anthropic_stream_usage(stream_usage, event_payload)
                stop_reason = _anthropic_stop_reason(event_payload) or stop_reason
                stop_details = (event_payload.get("delta") or {}).get("stop_details") or stop_details
                if event_type == "content_block_start":
                    block = event_payload.get("content_block") if isinstance(event_payload.get("content_block"), dict) else {}
                    block_type = str(block.get("type") or "").strip()
                    index = _anthropic_content_block_index(event_payload)
                    if block_type == "tool_use":
                        anthropic_tool_assembler.add_start(index, block)
                    elif block_type == "text":
                        content = str(block.get("text") or "")
                        if content:
                            content_seen = True
                            content_parts.append(content)
                            visible_content = shown.add(content)
                            chunk = ChatGenerationChunk(message=AIMessageChunk(content=visible_content))
                            if visible_content and run_manager:
                                run_manager.on_llm_new_token(visible_content, chunk=chunk)
                            yield chunk
                    elif block_type in {"thinking", "redacted_thinking"}:
                        reasoning = str(block.get("thinking") or block.get("text") or "")
                        if reasoning:
                            reasoning_seen = True
                            reasoning_parts.append(reasoning)
                            yield ChatGenerationChunk(message=AIMessageChunk(content="", additional_kwargs={"reasoning_content": reasoning}))
                    continue
                if event_type == "content_block_delta":
                    delta = event_payload.get("delta") if isinstance(event_payload.get("delta"), dict) else {}
                    delta_type = str(delta.get("type") or "").strip()
                    if delta_type == "text_delta":
                        content = str(delta.get("text") or "")
                        if content:
                            content_seen = True
                            content_parts.append(content)
                            visible_content = shown.add(content)
                            chunk = ChatGenerationChunk(message=AIMessageChunk(content=visible_content))
                            if visible_content and run_manager:
                                run_manager.on_llm_new_token(visible_content, chunk=chunk)
                            yield chunk
                    elif delta_type == "thinking_delta":
                        reasoning = str(delta.get("thinking") or "")
                        if reasoning:
                            reasoning_seen = True
                            reasoning_parts.append(reasoning)
                            yield ChatGenerationChunk(message=AIMessageChunk(content="", additional_kwargs={"reasoning_content": reasoning}))
                    elif delta_type == "input_json_delta":
                        anthropic_tool_assembler.add_delta(
                            _anthropic_content_block_index(event_payload),
                            str(delta.get("partial_json") or ""),
                        )
                    continue
                if event_type in {"message_start", "message_delta", "message_stop", "content_block_stop", "ping"}:
                    continue
            usage = payload.get("usage")
            if isinstance(usage, dict) and usage:
                # The final chunk of an include_usage stream (choices is empty).
                stream_usage = dict(usage)
            choice = _first_choice(payload)
            if isinstance(choice.get("finish_reason"), str) and choice["finish_reason"]:
                stop_reason = choice["finish_reason"]
            delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
            content = _content_parts(delta.get("content"))[0]
            reasoning = _reasoning_content(delta, choice)
            details = delta.get("reasoning_details")
            if isinstance(details, list) and details:
                # Parts of each detail, joined by their index as the reply is put together.
                yield ChatGenerationChunk(message=AIMessageChunk(content="", additional_kwargs={
                    "reasoning_details": details}))
            if content or reasoning:
                content_seen = content_seen or bool(content)
                reasoning_seen = reasoning_seen or bool(reasoning)
                if content:
                    content_parts.append(content)
                if reasoning:
                    reasoning_parts.append(reasoning)
                additional_kwargs = {"reasoning_content": reasoning} if reasoning else {}
                visible_content = shown.add(content)
                chunk = ChatGenerationChunk(message=AIMessageChunk(content=visible_content, additional_kwargs=additional_kwargs))
                if visible_content and run_manager:
                    run_manager.on_llm_new_token(visible_content, chunk=chunk)
                yield chunk
            for call in delta.get("tool_calls") or []:
                tool_assembler.add(call)
        if scope is not None and scope.is_cancelled():
            return
        _raise_if_broken_off(stop_reason, self.endpoint, self.model_name, stop_details)
        written_calls = tool_assembler.finalize()
        if atlas_anthropic_route:
            written_calls.extend(anthropic_tool_assembler.finalize())
        finalized_tool_calls = [call for call in written_calls if not is_cut_call(call["args"], stop_reason)]
        cut_call = len(finalized_tool_calls) < len(written_calls)
        if cut_call:
            self._leave_out_cut_call(stop_reason)
        known_tool_names = _known_tool_names(tools)
        raw_content = "".join(content_parts)
        if known_tool_names:
            cleaned_content, content_text_calls = _clean_text_tool_calls(
                raw_content,
                known_tool_names=known_tool_names,
            )
        else:
            cleaned_content, content_text_calls = raw_content, []
        # What was held back, once it turns out to be text. Beside a tool call, a blank rest is nothing to show;
        # text around a call written as text is the model's guess at the result.
        rest = cleaned_content[len(shown.text):]
        if rest and not content_text_calls and (rest.strip() or not finalized_tool_calls):
            chunk = ChatGenerationChunk(message=AIMessageChunk(content=rest))
            if run_manager:
                run_manager.on_llm_new_token(rest, chunk=chunk)
            yield chunk
        streamed_ids: set[str] = set()
        for chunk_payload in finalized_tool_calls:
            tool_seen = True
            if chunk_payload["id"] in streamed_ids:
                chunk_payload["id"] = new_call_id(chunk_payload["id"], streamed_ids)
            streamed_ids.add(chunk_payload["id"])
            arguments, fault = read_arguments(chunk_payload["args"])
            if not arguments:
                chunk_payload["args"] = "{}"
            yield ChatGenerationChunk(message=AIMessageChunk(
                content="", tool_call_chunks=[chunk_payload],
                additional_kwargs={UNREADABLE_CALLS_KEY: {chunk_payload["id"]: fault}} if fault else {}))
        if not finalized_tool_calls:
            recovered_calls = content_text_calls or _recover_text_tool_calls_for_empty_response(
                content=cleaned_content,
                reasoning="".join(reasoning_parts),
                known_tool_names=known_tool_names,
            )
            for index, call in enumerate(recovered_calls):
                chunk_payload = _tool_call_chunk_from_parsed(call, index)
                tool_seen = True
                logger.info(
                    "custom_openai_stream: recovered text tool call provider=%s model=%s tool=%s",
                    self.endpoint.get("provider_id") or "custom",
                    self.model_name,
                    call.get("name"),
                )
                yield ChatGenerationChunk(message=AIMessageChunk(content="", tool_call_chunks=[chunk_payload]))
        if cut_call and not tool_seen:
            yield _final_usage_chunk(stream_usage, stop_reason, cut_call=True)
            return
        local = _runs_on_this_computer(self.endpoint)
        if local and stop_reason == "length" and not (cleaned_content.strip() or reasoning_seen or tool_seen):
            raise LocalModelSilentError.reply_limit()
        if not (local or cleaned_content.strip() or tool_seen) and _cut_while_thinking(
                stop_reason, reasoning_seen, stream_usage):
            logger.warning("custom_openai_stream: reply limit reached while thinking provider=%s model=%s",
                           self.endpoint.get("provider_id") or "custom", self.model_name)
            yield _final_usage_chunk(stream_usage, stop_reason)
            return
        if not content_seen and not reasoning_seen and not tool_seen:
            if payload_seen and atlas_anthropic_route:
                raise RuntimeError(
                    "Atlas Cloud returned streaming events for "
                    f"{self.model_name}, but Row-Bot could not find supported text, reasoning, or tool-call deltas. "
                    "Skipped non-stream fallback to avoid a long Claude timeout."
                )
            if not (local and payload_seen and stop_reason and not tools):
                logger.warning(
                    "custom_openai_stream: empty stream; retrying non-stream fallback provider=%s model=%s payload_seen=%s",
                    self.endpoint.get("provider_id") or "custom",
                    self.model_name,
                    payload_seen,
                )
                yield from self._stream_via_non_stream(messages, stop=stop, asked_again=True, **kwargs)
                return
        if not (content_seen or tool_seen or local):  # Thinking only: as empty as no answer at all.
            logger.warning("custom_openai_stream: thinking but no answer; asking once more provider=%s model=%s",
                           self.endpoint.get("provider_id") or "custom", self.model_name)
            yield from self._stream_via_non_stream(messages, stop=stop, asked_again=True, **kwargs)
            return
        if not content_seen:
            logger.warning(
                "custom_openai_stream: completed without content provider=%s model=%s reasoning_seen=%s tool_seen=%s",
                self.endpoint.get("provider_id") or "custom",
                self.model_name,
                reasoning_seen,
                tool_seen,
            )
        else:
            logger.info(
                "custom_openai_stream: complete provider=%s model=%s reasoning_seen=%s tool_seen=%s",
                self.endpoint.get("provider_id") or "custom",
                self.model_name,
                reasoning_seen,
                tool_seen,
            )
        yield _final_usage_chunk(stream_usage, stop_reason, cut_call=cut_call)

    def _leave_out_cut_call(self, stop_reason: str) -> None:
        """A tool call the stream stopped in the middle of never runs: repaired, it would run with half its input (a
        file written halfway). At the reply's own limit the reply ends without it, and the agent goes on from there;
        anywhere else the reply broke off."""
        logger.warning("custom_openai: a tool call was cut off, so it doesn't run provider=%s model=%s stop=%s",
                       self.endpoint.get("provider_id") or "custom", self.model_name, stop_reason or "-")
        if not stopped_at_output_limit(stop_reason.strip().lower()):
            raise RuntimeError(cut_in_a_call(_endpoint_name(self.endpoint)))

    def _stream_via_non_stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        *,
        asked_again: bool = False,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        """The reply through one non-stream request. An empty answer (no text and no tool call) from a server
        elsewhere is asked for once more, then ends the step saying so; one on this computer ends empty, and so
        does one that reached its length limit while still thinking (see ``_stream``)."""
        logger.info(
            "custom_openai_stream: using non-stream fallback provider=%s model=%s base_url=%s",
            self.endpoint.get("provider_id") or "custom",
            self.model_name,
            self.base_url,
        )
        result = self._generate(messages, stop=stop, **kwargs)
        message = result.generations[0].message if result.generations else AIMessage(content="")
        thinking = {name: value for name, value in (getattr(message, "additional_kwargs", None) or {}).items()
                    if name in ("reasoning_content", "reasoning_details") and value}
        reasoning = str(thinking.get("reasoning_content") or "")
        content = str(getattr(message, "content", "") or "")
        tool_calls = getattr(message, "tool_calls", []) or []
        known_tool_names = _known_tool_names(kwargs.get("tools") or [])
        content_text_calls: list[dict[str, Any]] = []
        if known_tool_names:
            cleaned_content, content_text_calls = _clean_text_tool_calls(
                content,
                known_tool_names=known_tool_names,
            )
            content = "" if content_text_calls else cleaned_content
        if content_text_calls and not tool_calls:
            tool_calls = content_text_calls
        metadata = getattr(message, "response_metadata", None) or {}
        finish_reason = str(metadata.get("finish_reason") or "")
        if metadata.get(CUT_CALL_KEY) and not (content.strip() or tool_calls):
            usage = metadata.get("token_usage")
            yield _final_usage_chunk(usage if isinstance(usage, dict) else {}, finish_reason, cut_call=True)
            return
        if (finish_reason == "length" and not (content.strip() or reasoning or tool_calls)
                and _runs_on_this_computer(self.endpoint)):
            raise LocalModelSilentError.reply_limit()
        if (not (content.strip() or tool_calls) and not _runs_on_this_computer(self.endpoint)
                and not _cut_while_thinking(finish_reason, bool(thinking), metadata.get("token_usage"))):
            name = str(self.endpoint.get("display_name") or self.endpoint.get("name") or "The endpoint")
            if asked_again:
                raise EmptyAnswerError(f"{name} sent an empty answer twice for {self.model_name}, so Row-Bot stopped "
                                   "this step. Try again, or try another model or host.")
            logger.warning("custom_openai_stream: empty answer; asking once more provider=%s model=%s",
                           self.endpoint.get("provider_id") or "custom", self.model_name)
            yield from self._stream_via_non_stream(messages, stop=stop, asked_again=True, **kwargs)
            return
        if thinking:
            yield ChatGenerationChunk(message=AIMessageChunk(content="", additional_kwargs=thinking))
        if content or tool_calls:
            unreadable = (getattr(message, "additional_kwargs", None) or {}).get(UNREADABLE_CALLS_KEY)
            yield ChatGenerationChunk(message=AIMessageChunk(
                content=content, tool_calls=tool_calls,
                additional_kwargs={UNREADABLE_CALLS_KEY: unreadable} if unreadable else {}))
        if not content and not tool_calls:
            logger.warning(
                "custom_openai_stream: non-stream fallback returned no content provider=%s model=%s reasoning_seen=%s tool_seen=%s",
                self.endpoint.get("provider_id") or "custom",
                self.model_name,
                bool(reasoning),
                bool(tool_calls),
            )
        token_usage = metadata.get("token_usage")
        yield _final_usage_chunk(token_usage if isinstance(token_usage, dict) else {}, finish_reason,
                                 cut_call=bool(metadata.get(CUT_CALL_KEY)))

    def _request_body(
        self,
        messages: list[BaseMessage],
        *,
        stream: bool,
        stop: list[str] | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        accepts_tools = _endpoint_accepts_tools(self.endpoint)
        include_tool_history = accepts_tools and _use_native_tool_history(self.endpoint, self.model_name)
        refused = _refused(self._cache_route())
        body: dict[str, Any] = {
            "model": self.model_name,
            "messages": _openai_messages(messages, endpoint=self.endpoint, include_tool_fields=include_tool_history,
                                         replay="replay" not in refused),
            "stream": stream,
        }
        if stop:
            body["stop"] = stop
        extra_body = self.endpoint.get("extra_body")
        if isinstance(extra_body, dict):
            body.update(extra_body)
        _apply_reasoning_request_config(body, self.endpoint, self.model_name)
        own_limit = _person_reply_limit(self.endpoint, self.model_name)
        if own_limit:
            body["max_tokens"] = own_limit  # the person's reply limit for this model (U1); a caller's still wins
        self._apply_context_override(body)
        tools = kwargs.get("tools") or []
        if tools and accepts_tools:
            body["tools"] = [_openai_tool(tool) for tool in tools]
            if is_gemini_model(self.model_name):
                # A gateway passes the schema on to Google, which refuses an empty choice.
                body["tools"] = [gemini_openai_tool(tool) for tool in body["tools"]]
            tool_choice = kwargs.get("tool_choice")
            if tool_choice:
                body["tool_choice"] = tool_choice
        for key in ("temperature", "top_p", "max_tokens", "presence_penalty", "frequency_penalty"):
            if key in kwargs and kwargs[key] is not None:
                body[key] = kwargs[key]
        if self.max_tokens:
            body.setdefault("max_tokens", self.max_tokens)
        if str(self.endpoint.get("profile") or "").lower() == "llama_cpp":
            body.setdefault("max_tokens", LLAMA_CPP_REPLY_TOKEN_LIMIT)
        if stream and _endpoint_stream_usage_supported(self.endpoint):
            body.setdefault("stream_options", {"include_usage": True})
        _apply_dynamic_reasoning_plan(body, self.reasoning_plan)
        _say_rapid_mlx_thinking(body, self.endpoint)
        sampling_presets.apply_to_openai_compatible(body, self.endpoint, self.model_name)
        if "effort" in refused:
            body.pop("reasoning_effort", None)
        if messages and (messages[-1].additional_kwargs or {}).get("row_bot_note") == THINKING_LIMIT_NOTE_KIND:
            _think_less(body)
        if self.endpoint.get("drop_unsupported_params", True):
            _drop_empty_or_unsupported(body, accepts_tools=accepts_tools)
        if self._requests_auto_cache(messages):
            body = cache_breakpoints.with_requesty_auto_cache(body)
        return body

    # ── Prompt caching (Requesty Claude routes) ─────────────────────────────

    def _cache_route(self) -> tuple[str, str]:
        return (str(self.endpoint.get("provider_id") or ""), str(self.model_name or ""))

    def _requests_auto_cache(self, messages: list[BaseMessage]) -> bool:
        """Requesty's documented auto-cache flag, on Claude routes, for conversation requests only."""
        provider_id = str(self.endpoint.get("provider_id") or "")
        if prompt_cache_route(provider_id, self.model_name) != PROMPT_CACHE_ROUTE_REQUESTY:
            return False
        if cache_breakpoints.cache_markers_rejected(self._cache_route()):
            return False
        return bool(conversation_cache_ttl(messages))

    def _cache_retry_body(self, body: dict[str, Any], exc: BaseException) -> dict[str, Any] | None:
        """The one retry without cache instructions, for a 400 that names them (the route is remembered)."""
        if not cache_breakpoints.has_cache_markers(body) or not cache_breakpoints.is_cache_control_rejection(exc):
            return None
        scope = current_cancellation_scope()
        if scope is not None and scope.is_cancelled():
            return None
        cache_breakpoints.remember_cache_markers_rejected(self._cache_route())
        cache_breakpoints.log_cache_retry(self._cache_route(), remembered=True)
        return cache_breakpoints.without_cache_markers(body)

    def _refused_field_retry_body(self, body: dict[str, Any], exc: BaseException) -> dict[str, Any] | None:
        """The retry without the reasoning sent back or the reasoning effort, for a 400 that names them (the
        route is remembered, so later requests leave them out)."""
        text = str(exc)
        if "HTTP 400" not in text:
            return None
        scope = current_cancellation_scope()
        if scope is not None and scope.is_cancelled():
            return None
        messages = body.get("messages") if isinstance(body.get("messages"), list) else []
        replayed = any(isinstance(item, dict) and item.get("role") == "assistant"
                       and any(field in item for field in _REPLAY_FIELDS) for item in messages)
        refused = set()
        if "reasoning_effort" in body and "reasoning_effort" in text:
            refused.add("effort")
        if replayed and re.search(r"reasoning(?!_effort)", text):
            refused.add("replay")
        if not refused:
            return None
        # An effort lowered for this request only says nothing of the person's own, which the endpoint takes.
        lasting = refused - {"effort"} if isinstance(body.get("reasoning_effort"), _LoweredEffort) else refused
        with _REFUSED_LOCK:
            _REFUSED.setdefault(self._cache_route(), set()).update(lasting)
        logger.warning("custom_openai: endpoint refused %s; asking again without provider=%s model=%s",
                       sorted(refused), self.endpoint.get("provider_id") or "custom", self.model_name)
        retry = dict(body)
        if "effort" in refused:
            retry.pop("reasoning_effort", None)
        if "replay" in refused:
            retry["messages"] = [{key: value for key, value in item.items() if key not in _REPLAY_FIELDS}
                                 if isinstance(item, dict) and item.get("role") == "assistant" else item
                                 for item in messages]
        return retry

    def _retry_body(self, body: dict[str, Any], exc: BaseException) -> dict[str, Any] | None:
        return self._cache_retry_body(body, exc) or self._refused_field_retry_body(body, exc)

    def _post(self, body: dict[str, Any]) -> Any:
        for _ in range(2):  # Cache instructions, then a refused field, each left out once.
            try:
                return self._post_when_free(body)
            except RuntimeError as exc:
                retry = self._retry_body(body, exc)
                if retry is None:
                    raise
                body = retry
        return self._post_when_free(body)

    def _post_when_free(self, body: dict[str, Any]) -> Any:
        scope = current_cancellation_scope()
        for wait in (*BUSY_WAITS_S, None):
            try:
                return self._post_once(body)
            except Exception as exc:
                if wait is None or not self._worth_asking_again(exc) or not self._wait_for_busy(exc, wait, scope):
                    raise
        raise AssertionError("unreachable")

    def _worth_asking_again(self, exc: BaseException) -> bool:
        """A busy endpoint, or a network failure that may pass. A server on this computer that refuses the
        connection isn't running, and one that went silent is reported as such: neither passes with a wait."""
        import httpx

        if isinstance(exc, EndpointBusyError):
            return True
        if not isinstance(exc, httpx.TransportError):
            return False
        return not (_runs_on_this_computer(self.endpoint) and isinstance(exc, (httpx.ConnectError, httpx.ReadTimeout)))

    def _wait_for_busy(self, exc: BaseException, wait: float, scope: Any) -> bool:
        why = f"busy (HTTP {exc.status_code})" if isinstance(exc, EndpointBusyError) else type(exc).__name__
        logger.warning(
            "custom_openai: endpoint %s; asking again in %.0fs provider=%s model=%s",
            why, wait, self.endpoint.get("provider_id") or "custom", self.model_name,
        )
        return _wait_unless_cancelled(wait, scope)

    def _post_once(self, body: dict[str, Any]) -> Any:
        import httpx

        client = self.http_client or _new_http_client(self.timeout)
        owns_client = self.http_client is None
        request_timeout = _httpx_timeout(self.timeout)
        try:
            base_url, api_key = self._target()
            response = client.post(
                _chat_url(base_url),
                json=body,
                headers=self._headers(api_key),
                timeout=request_timeout,
                **self._connection_check(),
            )
            _raise_for_status(response, self.endpoint, api_key)
            _raise_for_error_body(response, self.endpoint, api_key)
            return response
        except httpx.ReadTimeout as exc:
            if _runs_on_this_computer(self.endpoint):
                raise LocalModelSilentError.idle(self.timeout) from exc
            raise
        finally:
            if owns_client:
                client.close()

    def _iter_stream_events(self, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        for _ in range(2):  # Cache instructions, then a refused field, each left out once.
            produced = False
            try:
                for payload in self._iter_stream_attempts(body):
                    produced = produced or _carries_reply(payload)
                    yield payload
                return
            except RuntimeError as exc:
                # A rejection before the first words: nothing has reached the person yet.
                retry = None if produced else self._retry_body(body, exc)
                if retry is None:
                    raise
                body = retry
        yield from self._iter_stream_attempts(body)

    def _iter_stream_attempts(self, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        import httpx

        scope = current_cancellation_scope()
        waits = list(BUSY_WAITS_S)
        while True:
            if scope is not None and scope.is_cancelled():
                return
            produced = False
            try:
                for payload in self._iter_stream_events_once(body):
                    produced = produced or _carries_reply(payload)
                    yield payload
                return
            except Exception as exc:
                if scope is not None and scope.is_cancelled() and isinstance(exc, httpx.TransportError):
                    return
                exc.reply_started = produced  # type: ignore[attr-defined]  # Read by the agent's own retry.
                if isinstance(exc, httpx.ReadTimeout) and _runs_on_this_computer(self.endpoint):
                    # Asked again, a local model that went silent generates the whole reply again, and the
                    # person waits for it twice.
                    raise LocalModelSilentError.idle(self._stream_idle_seconds()) from exc
                # Only before anything was sent on: after that, asking again would say it twice.
                if (produced or not waits or not self._worth_asking_again(exc)
                        or not self._wait_for_busy(exc, waits.pop(0), scope)):
                    raise

    def _stream_idle_seconds(self) -> float:
        """The longest a stream may receive nothing: for a server on this computer, at most
        ``LOCAL_CHAT_IDLE_SECONDS``, as on Ollama (a non-stream request sends nothing until it is done, so it
        keeps the whole read timeout)."""

        if _runs_on_this_computer(self.endpoint):
            return min(self.timeout, local_silence.LOCAL_CHAT_IDLE_SECONDS)
        return self.timeout

    def _iter_stream_events_once(self, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        client = self.http_client or _new_http_client(self.timeout)
        owns_client = self.http_client is None
        request_timeout = _httpx_timeout(self._stream_idle_seconds())
        scope = current_cancellation_scope()
        raw_lines = 0
        data_lines = 0
        decoded_events = 0
        done_seen = False
        try:
            base_url, api_key = self._target()
            context = client.stream(
                "POST",
                _chat_url(base_url),
                json=body,
                headers=self._headers(api_key),
                timeout=request_timeout,
                **self._connection_check(),
            ) if hasattr(client, "stream") else nullcontext(client.post(
                _chat_url(base_url),
                json=body,
                headers=self._headers(api_key),
                timeout=request_timeout,
                **self._connection_check(),
            ))
            with context as response:
                _raise_for_status(response, self.endpoint, api_key)
                event = ""
                for line in response.iter_lines():
                    if scope is not None and scope.is_cancelled():
                        return
                    if line:
                        raw_lines += 1
                        text = line.decode("utf-8", errors="replace") if isinstance(line, bytes) else str(line)
                        stripped = text.strip()
                        if stripped.startswith("data:"):
                            data_lines += 1
                            if stripped[5:].strip() == "[DONE]":
                                done_seen = True
                        elif stripped.startswith("event:"):
                            event = stripped[6:].strip()
                    payload = _decode_sse_line(line)
                    if payload:
                        error = _reply_error(payload, event)
                        if error is not None:
                            raise _refusal(_error_status(error), _error_detail(error), self.endpoint, api_key)
                        event = ""
                        decoded_events += 1
                        yield payload
        except Exception:
            if scope is not None and scope.is_cancelled():
                logger.debug("custom_openai_stream: stream cancelled provider=%s model=%s", self.endpoint.get("provider_id") or "custom", self.model_name)
                return
            raise
        finally:
            cancelled = scope is not None and scope.is_cancelled()
            if cancelled:
                logger.debug(
                    "custom_openai_stream: cancelled provider=%s model=%s raw_lines=%d data_lines=%d decoded=%d",
                    self.endpoint.get("provider_id") or "custom",
                    self.model_name,
                    raw_lines,
                    data_lines,
                    decoded_events,
                )
            elif decoded_events == 0:
                logger.warning(
                    "custom_openai_stream: no decoded SSE events provider=%s model=%s raw_lines=%d data_lines=%d done_seen=%s",
                    self.endpoint.get("provider_id") or "custom",
                    self.model_name,
                    raw_lines,
                    data_lines,
                    done_seen,
                )
            else:
                logger.debug(
                    "custom_openai_stream: decoded SSE events provider=%s model=%s raw_lines=%d data_lines=%d decoded=%d done_seen=%s",
                    self.endpoint.get("provider_id") or "custom",
                    self.model_name,
                    raw_lines,
                    data_lines,
                    decoded_events,
                    done_seen,
                )
            if owns_client:
                client.close()

    def _target(self) -> tuple[str, str]:
        """Where this request goes and its key. A server Row-Bot runs itself (a personal model's,
        ``managed``) answers on an address and key that exist only while it runs: they are asked for
        now, and it starts if it isn't running."""

        if not self.endpoint.get("managed"):
            return self.base_url, self.api_key
        from row_bot.providers.custom import managed_connection

        found = managed_connection(self.endpoint)
        if found is None:
            if self.endpoint.get("managed") == "local":
                raise RuntimeError(_local_runtime_unavailable())
            raise RuntimeError("Row-Bot couldn't start the server that runs your personal model.")
        return found

    def _connection_check(self) -> dict[str, Any]:
        """On a hosted server, a custom endpoint's connection is checked before anything is sent (H16)."""

        from row_bot.providers.endpoint_addresses import connection_check

        check = connection_check(self.endpoint)
        return {} if check is None else {"extensions": {"trace": check.trace(None)}}

    def _headers(self, api_key: str | None = None) -> dict[str, str]:
        headers = dict(self.endpoint.get("headers") or {})
        key = self.api_key if api_key is None else api_key
        if key:
            header_name = str(self.endpoint.get("api_key_header") or "Authorization")
            headers[header_name] = f"Bearer {key}" if header_name.lower() == "authorization" else key
        headers.setdefault("Accept", "application/json")
        headers.setdefault("Content-Type", "application/json")
        if self.endpoint.get("profile") == "opencode":
            from row_bot.providers.opencode import opencode_request_headers

            headers.update(opencode_request_headers())
        return headers

    def _apply_context_override(self, body: dict[str, Any]) -> None:
        # llama.cpp selects context when the server starts (normally with
        # --ctx-size); n_ctx is not a documented chat-completions parameter.
        if str(self.endpoint.get("profile") or "").strip().lower() == "llama_cpp":
            return
        if not self.endpoint.get("supports_runtime_context_override"):
            return
        param_name = str(self.endpoint.get("context_param_name") or "").strip()
        if not param_name:
            return
        if self.context_captured:
            if self.captured_context_size and self.captured_context_size > 0:
                body[param_name] = int(self.captured_context_size)
            return
        try:
            from row_bot.models import get_context_policy
            from row_bot.providers.selection import model_ref

            provider_id = str(self.endpoint.get("provider_id") or "").strip()
            model_name = model_ref(provider_id, self.model_name) if provider_id else self.model_name
            context_size = get_context_policy(model_name).effective_limit_tokens
        except Exception:
            return
        if context_size and context_size > 0:
            body[param_name] = int(context_size)


def _openai_messages(messages: list[BaseMessage], *, endpoint: dict[str, Any], include_tool_fields: bool,
                     replay: bool = True) -> list[dict[str, Any]]:
    ordered = _system_first(messages) if endpoint.get("system_message_mode") == "system_first" else list(messages)
    # The turn still at work: everything after the person's last message (its tool calls and their results). A
    # message Row-Bot adds to one request only (a note, a page picture) starts no turn: counted as one, it left the
    # turn's reasoning out of that request alone, so the request after it no longer matched the cached prefix.
    turn = next((index + 1 for index in range(len(ordered) - 1, -1, -1)
                 if isinstance(ordered[index], HumanMessage) and not is_request_only(ordered[index])), 0)
    return [_openai_message(message, endpoint=endpoint, include_tool_fields=include_tool_fields,
                            replay=replay and (index >= turn or bool(endpoint.get("supports_reasoning_replay"))))
            for index, message in enumerate(ordered)]


def _system_first(messages: list[BaseMessage]) -> list[BaseMessage]:
    system = [message for message in messages if isinstance(message, SystemMessage)]
    rest = [message for message in messages if not isinstance(message, SystemMessage)]
    if not system:
        return rest
    if len(system) == 1:
        return [system[0], *rest]
    content = "\n\n".join(_message_text(message) for message in system if _message_text(message).strip())
    return [SystemMessage(content=content), *rest]


def _openai_message(message: BaseMessage, *, endpoint: dict[str, Any], include_tool_fields: bool,
                    replay: bool = False) -> dict[str, Any]:
    role = "user"
    if isinstance(message, SystemMessage):
        role = "system"
    elif isinstance(message, AIMessage):
        role = "assistant"
    elif isinstance(message, ToolMessage):
        role = "tool"
    elif isinstance(message, HumanMessage):
        role = "user"
    content = _message_content(message, endpoint)
    if not include_tool_fields and isinstance(message, ToolMessage):
        name = str(getattr(message, "name", "") or getattr(message, "tool_call_id", "") or "tool")
        return {"role": "user", "content": f"[Tool result from {name}]: {_message_text(message)}"}
    payload: dict[str, Any] = {"role": role, "content": content}
    if include_tool_fields and isinstance(message, AIMessage) and getattr(message, "tool_calls", None):
        payload["tool_calls"] = [_tool_call_to_openai(call, index) for index, call in enumerate(message.tool_calls) if isinstance(call, dict)]
    if replay:
        payload.update(_reasoning_for_replay(message))
    if include_tool_fields and isinstance(message, ToolMessage):
        payload["tool_call_id"] = str(getattr(message, "tool_call_id", "") or getattr(message, "name", "") or "tool")
    return payload


def _reasoning_for_replay(message: BaseMessage) -> dict[str, Any]:
    """The model's reasoning, sent back with its answer: always within the turn still calling tools (a model that
    thinks between tool calls, DeepSeek's among them, needs its own plan back), and across the conversation where
    the endpoint is set to replay it. As the server sent it: its ``reasoning_details`` (with their text as
    ``reasoning``), else ``reasoning_content``."""
    if not isinstance(message, AIMessage):
        return {}
    for call in getattr(message, "tool_calls", None) or []:
        if isinstance(call, dict) and str(call.get("id") or "").startswith(TEXT_CALL_PREFIX):
            return {}
    additional_kwargs = getattr(message, "additional_kwargs", None) or {}
    reasoning = additional_kwargs.get("reasoning_content") or additional_kwargs.get("reasoning")
    reasoning = reasoning if isinstance(reasoning, str) else ""
    if "<tool_call>" in reasoning or "<function=" in reasoning:
        return {}
    details = additional_kwargs.get("reasoning_details")
    if isinstance(details, list) and details:
        return {"reasoning": reasoning, "reasoning_details": details} if reasoning else {"reasoning_details": details}
    return {"reasoning_content": reasoning} if reasoning else {}


def _refused(route: tuple[str, str]) -> set[str]:
    with _REFUSED_LOCK:
        return set(_REFUSED.get(route, ()))


def _message_content(message: BaseMessage, endpoint: dict[str, Any]) -> Any:
    if endpoint.get("message_content_mode") == "string_text" and not _message_has_multimodal_content(message):
        return _message_text(message)
    normalized = _normalize_openai_content_parts(message.content)
    if normalized is not None:
        return normalized
    return message.content


def _message_has_multimodal_content(message: BaseMessage) -> bool:
    content = message.content
    if isinstance(content, list):
        return any(_normalize_image_part(item) is not None for item in content if isinstance(item, dict))
    return False


def _normalize_openai_content_parts(content: Any) -> list[dict[str, Any]] | None:
    if not isinstance(content, list):
        return None
    parts: list[dict[str, Any]] = []
    for item in content:
        if isinstance(item, str):
            if item:
                parts.append({"type": "text", "text": item})
            continue
        if not isinstance(item, dict):
            continue
        image_part = _normalize_image_part(item)
        if image_part is not None:
            parts.append(image_part)
            continue
        text = item.get("text") or item.get("input") or item.get("content")
        if isinstance(text, str) and text:
            parts.append({"type": "text", "text": text})
    return parts


def _normalize_image_part(item: dict[str, Any]) -> dict[str, Any] | None:
    part_type = str(item.get("type") or "").strip()
    if part_type not in {"image_url", "input_image", "image"} and not any(key in item for key in ("image_url", "image")):
        return None

    url = ""
    image_url = item.get("image_url")
    image = item.get("image")
    if isinstance(image_url, str):
        url = image_url
    elif isinstance(image_url, dict):
        raw = image_url.get("url")
        if isinstance(raw, str):
            url = raw
    if not url:
        if isinstance(image, str):
            url = image
        elif isinstance(image, dict):
            raw = image.get("url")
            if isinstance(raw, str):
                url = raw
    if not url:
        raw_url = item.get("url")
        if isinstance(raw_url, str):
            url = raw_url
    url = str(url or "").strip()
    if not url:
        return None
    return {"type": "image_url", "image_url": {"url": url}}


def _message_text(message: BaseMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("input") or item.get("content")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return str(content or "")


def _is_atlascloud_endpoint(endpoint: dict[str, Any]) -> bool:
    provider_id = str(endpoint.get("provider_id") or "").strip().lower()
    profile = str(endpoint.get("profile") or "").strip().lower()
    return provider_id == "atlascloud" or profile == "atlascloud"


def _is_atlascloud_anthropic_route(endpoint: dict[str, Any], model_name: str) -> bool:
    return _is_atlascloud_endpoint(endpoint) and str(model_name or "").strip().lower().startswith("anthropic/")


class _ShownText:
    """A streamed reply's text as the person sees it.

    Some servers write a tool call into the text (``_TEXT_TOOL_CALL_RE``), and its markup is never shown. With
    tools on, text goes out as it comes until such a call may be starting; from there it is held back, for the
    end of the reply to read. Blank text before the first words is held too: many models write one before a
    tool call.
    """

    _START = "<tool_call>"

    def __init__(self, *, hold_tool_calls: bool) -> None:
        self._hold = hold_tool_calls
        self._held = ""
        self.text = ""  # What went out: always the start of the reply without its tool calls.

    def add(self, content: str) -> str:
        """The text to show now that *content* arrived."""
        ready, self._held = self._held + content, ""
        if self._hold:
            at = ready.find(self._START)
            if at < 0:  # The call's first characters may be the last ones so far.
                at = next((len(ready) - size for size in range(min(len(ready), len(self._START) - 1), 0, -1)
                           if self._START.startswith(ready[-size:])), len(ready))
            if not self.text and not ready[:at].strip():
                at = 0
            ready, self._held = ready[:at], ready[at:]
        self.text += ready
        return ready


def _anthropic_event_payload(payload: dict[str, Any]) -> dict[str, Any]:
    data = payload.get("data")
    if isinstance(data, dict):
        merged = dict(data)
        if not merged.get("type") and payload.get("event"):
            merged["type"] = payload.get("event")
        return merged
    return payload


def _anthropic_event_type(payload: dict[str, Any]) -> str:
    return str(payload.get("type") or payload.get("event") or "").strip()


def _is_anthropic_stream_payload(payload: dict[str, Any]) -> bool:
    event_payload = _anthropic_event_payload(payload)
    event_type = _anthropic_event_type(event_payload)
    return event_type in {
        "message_start",
        "message_delta",
        "message_stop",
        "content_block_start",
        "content_block_delta",
        "content_block_stop",
        "ping",
    }


def _anthropic_content_block_index(payload: dict[str, Any]) -> int:
    try:
        return int(payload.get("index") or 0)
    except (TypeError, ValueError):
        return 0


def _endpoint_accepts_tools(endpoint: dict[str, Any]) -> bool:
    return True


def _runs_on_this_computer(endpoint: dict[str, Any]) -> bool:
    """A server on this computer (llama.cpp, LM Studio, vLLM, SGLang, Run on this computer, a personal model)."""

    return str(endpoint.get("execution_location") or "").strip().lower() == "local"


def _use_native_tool_history(endpoint: dict[str, Any], model_name: str) -> bool:
    if _is_atlascloud_anthropic_route(endpoint, model_name):
        return False
    mode = str(endpoint.get("tool_history_mode") or "native_required").strip().lower()
    return mode in {"", "native_required", "native"}


def _endpoint_streaming_supported(
    endpoint: dict[str, Any],
    *,
    model_name: str,
    has_tools: bool = False,
) -> bool:
    try:
        from row_bot.providers.custom import custom_probe_for_model

        probe = custom_probe_for_model(endpoint, model_name)
        if has_tools and probe.get("streaming_tool_calling") is None:
            # This client may be older than the check (the first run asks the model before it): read the saved one.
            probe = custom_probe_for_model(str(endpoint.get("provider_id") or ""), model_name) or probe
    except Exception:
        probe = {}
    if probe.get("streaming_ok") is False:
        return False
    provider_id = str(endpoint.get("provider_id") or "")
    if has_tools and provider_id.startswith("custom_openai_"):
        if probe.get("streaming_tool_calling") is True:
            return True
        logger.info(
            "custom_openai_stream: tool request using non-stream fallback provider=%s streaming_tool_calling=%s",
            provider_id or "custom",
            probe.get("streaming_tool_calling"),
        )
        return False
    return True


# Servers whose OpenAI-compatible API documents ``stream_options``. Other
# endpoints (generic, oMLX, LocalAI, LM Studio, llama.cpp, hosted routers)
# never get the field, since a strict server may reject it; usage they send
# unasked in a final chunk (llama.cpp does) is still read.
# Rapid-MLX sends the usage trailer when asked (its docs, SDK compatibility note L-04).
_STREAM_USAGE_PROFILES = frozenset({"vllm", "sglang", "litellm", "rapid_mlx"})


def _endpoint_stream_usage_supported(endpoint: dict[str, Any]) -> bool:
    profile = str(endpoint.get("profile") or "").strip().lower()
    return profile in _STREAM_USAGE_PROFILES


def _merge_anthropic_stream_usage(usage: dict[str, Any], event_payload: dict[str, Any]) -> None:
    """Fold ``message_start`` and ``message_delta`` usage into one raw Anthropic record."""
    message = event_payload.get("message") if isinstance(event_payload.get("message"), dict) else {}
    for candidate in (message.get("usage"), event_payload.get("usage")):
        if isinstance(candidate, dict):
            usage.update({key: value for key, value in candidate.items() if value is not None})


def _final_usage_chunk(token_usage: dict[str, Any], stop_reason: str = "", *, cut_call: bool = False) -> ChatGenerationChunk:
    """The closing chunk, carrying the usage the endpoint reported and why it stopped, if known.

    The stop reason goes out as ``finish_reason`` whatever the route's own
    word for it, so the cut-short notice reads it (F17).
    """
    usage_metadata = usage_metadata_from_provider_usage(token_usage)
    stop: dict[str, Any] = {"finish_reason": stop_reason} if stop_reason else {}
    if cut_call:
        stop[CUT_CALL_KEY] = True
    if usage_metadata is None:
        return ChatGenerationChunk(message=AIMessageChunk(content="", chunk_position="last", response_metadata=stop))
    return ChatGenerationChunk(message=AIMessageChunk(
        content="",
        chunk_position="last",
        usage_metadata=usage_metadata,
        response_metadata={"token_usage": dict(token_usage), **stop},
    ))


def _cut_while_thinking(stop_reason: str, thinking_seen: bool, token_usage: Any) -> bool:
    """Whether a reply with no text and no tool call reached its length limit while still thinking: thinking the
    server sent, or only counted in its usage."""
    if not stopped_at_output_limit(stop_reason.strip().lower()):
        return False
    usage = usage_metadata_from_provider_usage(token_usage) if isinstance(token_usage, dict) else None
    return thinking_seen or bool(((usage or {}).get("output_token_details") or {}).get("reasoning"))


class _LoweredEffort(str):
    """A reasoning effort lowered for one request (``_think_less``), not the person's choice."""


def _think_less(body: dict[str, Any]) -> None:
    """Low reasoning effort for this one request, where it asks for more; the person's setting stays."""
    nested = body.get("reasoning")
    if body.get("reasoning_effort") in _MORE_THAN_LOW:
        body["reasoning_effort"] = _LoweredEffort("low")
    if isinstance(nested, dict) and nested.get("effort") in _MORE_THAN_LOW:
        body["reasoning"] = {**nested, "effort": "low"}


def _anthropic_stop_reason(event_payload: dict[str, Any]) -> str:
    """An Anthropic-shaped stream says why it stopped on ``message_delta``."""
    delta = event_payload.get("delta") if isinstance(event_payload.get("delta"), dict) else {}
    reason = delta.get("stop_reason")
    return reason if isinstance(reason, str) else ""


def _merge_chat_template_kwargs(body: dict[str, Any], values: dict[str, Any]) -> None:
    existing = body.get("chat_template_kwargs")
    merged = dict(existing) if isinstance(existing, dict) else {}
    merged.update(values)
    body["chat_template_kwargs"] = merged


def _local_model_of(endpoint: dict[str, Any], model_name: str) -> tuple[str, str] | None:
    """(provider id, model id) of a model on a server on this computer that the person's per-model settings
    reach; None for a remote endpoint or one serving Learning's personal models (served as trained)."""
    if (not isinstance(endpoint, dict) or is_personal_model_endpoint(endpoint)
            or str(endpoint.get("execution_location") or "").strip().lower() != "local"):
        return None
    provider_id = str(endpoint.get("provider_id") or "")
    return (provider_id, str(model_name or "")) if provider_id and model_name else None


def _person_reply_limit(endpoint: dict[str, Any], model_name: str) -> int | None:
    found = _local_model_of(endpoint, model_name)
    if found is None:
        return None
    from row_bot.models import local_reply_limit

    return local_reply_limit(*found)


def _apply_reasoning_request_config(body: dict[str, Any], endpoint: dict[str, Any], model_name: str) -> None:
    """The person's Thinking for this model (U1), else the endpoint's own thinking setting, else a Run on this
    computer model's (D3); the chat's own choice (``_apply_dynamic_reasoning_plan``) is applied after this and
    wins."""
    found = _local_model_of(endpoint, model_name) if takes_per_chat_thinking(endpoint) else None
    if found is not None:
        from row_bot.models import local_thinking

        own = local_thinking(*found)
        if own is not None:
            _merge_chat_template_kwargs(body, {"enable_thinking": own})
            return
    mode = str(endpoint.get("reasoning_mode") or "auto").strip().lower()
    profile = str(endpoint.get("profile") or "").strip().lower()
    template_profiles = {"llama_cpp", "vllm", "sglang", "rapid_mlx"}
    if mode == "off":
        if profile in template_profiles or endpoint.get("supports_reasoning_content"):
            _merge_chat_template_kwargs(body, {"enable_thinking": False})
        body.pop("reasoning", None)
        body.pop("reasoning_effort", None)
        return
    if mode == "on" and (profile in template_profiles or endpoint.get("supports_reasoning_content")):
        _merge_chat_template_kwargs(body, {"enable_thinking": True})
    template = body.get("chat_template_kwargs")
    thinks = built_in_model_thinks(endpoint, model_name) if mode == "auto" else None
    if thinks is not None and not (isinstance(template, dict) and "enable_thinking" in template):
        _merge_chat_template_kwargs(body, {"enable_thinking": thinks})
    budget = endpoint.get("thinking_budget")
    if budget not in (None, "", 0):
        try:
            parsed = int(budget)
        except (TypeError, ValueError):
            parsed = 0
        if parsed > 0 and (profile in template_profiles or endpoint.get("supports_reasoning_content")):
            _merge_chat_template_kwargs(body, {"thinking_budget": parsed})
    effort = str(endpoint.get("reasoning_effort") or "").strip().lower()
    if effort:  # The endpoint's own effort (``row-bot run --reasoning-effort``), in Chat Completions' field.
        body["reasoning_effort"] = effort


def _say_rapid_mlx_thinking(body: dict[str, Any], endpoint: dict[str, Any]) -> None:
    """Rapid-MLX turns a model's thinking off for a request with tools unless the request says otherwise. Said
    here, so the model's sampling values are the non-thinking ones it then runs with (S8)."""
    template = body.get("chat_template_kwargs")
    if (str(endpoint.get("profile") or "").strip().lower() == "rapid_mlx" and body.get("tools")
            and not (isinstance(template, dict) and "enable_thinking" in template)):
        _merge_chat_template_kwargs(body, {"enable_thinking": False})


def _apply_dynamic_reasoning_plan(body: dict[str, Any], plan: Any | None) -> None:
    if plan is None or getattr(plan, "is_default", True):
        return
    selection = plan.selection
    style = str(getattr(getattr(plan, "capabilities", None), "request_style", "") or "")
    if style == "openrouter":
        if selection.kind == "effort":
            body["reasoning"] = {"effort": selection.effort}
        elif selection.kind in {"on", "off"}:
            body["reasoning"] = {"enabled": selection.kind == "on"}
        elif selection.kind == "budget":
            body["reasoning"] = {"max_tokens": selection.budget}
        return
    if style in {"anthropic", "openai_responses", "xai_responses"}:
        if selection.kind == "effort":
            body["reasoning"] = {"effort": selection.effort}
        return
    if style == "thinking_type":  # Z.AI, DeepSeek, Kimi
        if selection.kind in {"on", "off"}:
            body["thinking"] = {"type": "enabled" if selection.kind == "on" else "disabled"}
        return
    if style == "enable_thinking":  # Qwen (Alibaba Cloud)
        if selection.kind in {"on", "off"}:
            body["enable_thinking"] = selection.kind == "on"
        return
    if style == "chat_template":  # the model's template on llama.cpp, vLLM or SGLang on this computer
        if selection.kind in {"on", "off"}:
            _merge_chat_template_kwargs(body, {"enable_thinking": selection.kind == "on"})
        return
    if selection.kind == "effort":
        body["reasoning_effort"] = selection.effort
    elif selection.kind in {"on", "off"}:
        body["reasoning"] = {"enabled": selection.kind == "on"}
    elif selection.kind == "budget":
        body["reasoning"] = {"max_tokens": selection.budget}


class _StreamToolCallAssembler:
    def __init__(self, *, provider: str, model: str):
        self.provider = provider
        self.model = model
        self._order: list[int] = []
        self._calls: dict[int, dict[str, Any]] = {}

    def add(self, call: Any) -> None:
        if not isinstance(call, dict):
            return
        stream_index = self._stream_index(call)
        if stream_index not in self._calls:
            self._calls[stream_index] = {
                "index": stream_index,
                "id": "",
                "type": "",
                "name": "",
                "arguments": [],
            }
            self._order.append(stream_index)
        state = self._calls[stream_index]
        if call.get("id") and not state["id"]:
            state["id"] = str(call.get("id"))
        if call.get("type") and not state["type"]:
            state["type"] = str(call.get("type"))
        function = call.get("function") if isinstance(call.get("function"), dict) else {}
        if function.get("name") and not state["name"]:
            state["name"] = str(function.get("name")).strip()
        if "arguments" in function:
            arguments = function.get("arguments")
            if not isinstance(arguments, str):
                arguments = json.dumps(arguments if arguments is not None else {})
            state["arguments"].append(arguments)

    def finalize(self) -> list[dict[str, Any]]:
        chunks: list[dict[str, Any]] = []
        for stream_index in self._order:
            state = self._calls[stream_index]
            name = str(state.get("name") or "").strip()
            if not name:
                logger.warning(
                    "custom_openai_stream: dropped streamed tool call without name provider=%s model=%s index=%s args_chars=%d",
                    self.provider,
                    self.model,
                    stream_index,
                    len("".join(state.get("arguments") or [])),
                )
                continue
            call_id = str(state.get("id") or new_call_id())
            chunks.append({
                "name": name,
                "args": "".join(state.get("arguments") or []),
                "id": call_id,
                "index": int(stream_index),
            })
        return chunks

    def _stream_index(self, call: dict[str, Any]) -> int:
        raw_index = call.get("index")
        if raw_index is None:
            if len(self._order) == 1:
                return self._order[0]
            return len(self._order)
        try:
            return int(raw_index)
        except (TypeError, ValueError):
            return len(self._order)


class _AnthropicStreamToolCallAssembler:
    def __init__(self, *, provider: str, model: str):
        self.provider = provider
        self.model = model
        self._order: list[int] = []
        self._calls: dict[int, dict[str, Any]] = {}

    def add_start(self, stream_index: int, block: dict[str, Any]) -> None:
        state = self._state(stream_index)
        if block.get("id") and not state["id"]:
            state["id"] = str(block.get("id"))
        if block.get("name") and not state["name"]:
            state["name"] = str(block.get("name")).strip()
        input_value = block.get("input")
        if isinstance(input_value, dict):
            state["input"] = input_value

    def add_delta(self, stream_index: int, partial_json: str) -> None:
        state = self._state(stream_index)
        if partial_json:
            state["arguments"].append(partial_json)

    def finalize(self) -> list[dict[str, Any]]:
        chunks: list[dict[str, Any]] = []
        for stream_index in self._order:
            state = self._calls[stream_index]
            name = str(state.get("name") or "").strip()
            if not name:
                logger.warning(
                    "custom_openai_stream: dropped anthropic streamed tool call without name provider=%s model=%s index=%s args_chars=%d",
                    self.provider,
                    self.model,
                    stream_index,
                    len("".join(state.get("arguments") or [])),
                )
                continue
            arguments = "".join(state.get("arguments") or [])
            if not arguments:
                input_value = state.get("input") if isinstance(state.get("input"), dict) else {}
                arguments = json.dumps(input_value)
            chunks.append({
                "name": name,
                "args": arguments,
                "id": str(state.get("id") or new_call_id()),
                "index": int(stream_index),
            })
        return chunks

    def _state(self, stream_index: int) -> dict[str, Any]:
        if stream_index not in self._calls:
            self._calls[stream_index] = {
                "index": stream_index,
                "id": "",
                "name": "",
                "input": {},
                "arguments": [],
            }
            self._order.append(stream_index)
        return self._calls[stream_index]


def _drop_empty_or_unsupported(body: dict[str, Any], *, accepts_tools: bool) -> None:
    if not accepts_tools:
        body.pop("tools", None)
        body.pop("tool_choice", None)
    for key in ("parallel_tool_calls", "reasoning", "reasoning_effort", "response_format"):
        if key in body and body[key] in (None, "", {}, []):
            body.pop(key, None)


def _openai_tool(tool: dict[str, Any] | type | Any) -> dict[str, Any]:
    if isinstance(tool, dict) and tool.get("type") == "function" and isinstance(tool.get("function"), dict):
        return tool
    try:
        from langchain_core.utils.function_calling import convert_to_openai_tool

        converted = convert_to_openai_tool(tool)
        if isinstance(converted, dict):
            return converted
    except Exception:
        pass
    if isinstance(tool, dict):
        return tool
    name = getattr(tool, "name", tool.__class__.__name__)
    description = getattr(tool, "description", "")
    schema = getattr(tool, "args_schema", None)
    parameters = schema.model_json_schema() if hasattr(schema, "model_json_schema") else {"type": "object", "properties": {}}
    return {"type": "function", "function": {"name": str(name), "description": str(description or ""), "parameters": parameters}}


def _tool_call_to_openai(call: dict[str, Any], index: int) -> dict[str, Any]:
    return {
        "id": str(call.get("id") or f"call_{index}"),
        "type": "function",
        "function": {
            "name": str(call.get("name") or ""),
            "arguments": json.dumps(call.get("args") or {}),
        },
    }


def _tool_calls_from_openai(calls: list[Any], unreadable: dict[str, str]) -> list[dict[str, Any]]:
    """The calls of a whole answer; one whose arguments can't be read is noted in *unreadable*, by its id."""
    result: list[dict[str, Any]] = []
    ids: set[str] = set()
    for call in calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function") if isinstance(call.get("function"), dict) else {}
        args, fault = read_arguments(function.get("arguments"))
        call_id = str(call.get("id") or "")
        if not call_id or call_id in ids:
            call_id = new_call_id(call_id, ids)
        ids.add(call_id)
        if fault:
            unreadable[call_id] = fault
        result.append({
            "name": str(function.get("name") or ""),
            "args": args,
            "id": call_id,
            "type": "tool_call",
        })
    return result


def _tool_call_chunk_from_openai(call: Any, index: int) -> dict[str, Any] | None:
    if not isinstance(call, dict):
        return None
    function = call.get("function") if isinstance(call.get("function"), dict) else {}
    name = str(function.get("name") or "").strip()
    arguments = function.get("arguments") or ""
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments)
    call_index = call.get("index")
    if call_index is None:
        call_index = index
    call_id = str(call.get("id") or f"openai_call_{call_index}")
    if not name and not arguments:
        return None
    return {
        "name": name,
        "args": arguments,
        "id": call_id,
        "index": int(call_index),
    }


def _tool_call_chunk_from_parsed(call: dict[str, Any], index: int) -> dict[str, Any]:
    return {
        "name": str(call.get("name") or ""),
        "args": json.dumps(call.get("args") if isinstance(call.get("args"), dict) else {}),
        "id": str(call.get("id") or new_call_id(TEXT_CALL_PREFIX)),
        "index": int(index),
    }


_TEXT_TOOL_CALL_RE = re.compile(
    r"<tool_call>\s*<function=(?P<name>[A-Za-z0-9_.:-]+)>(?P<body>.*?)</function>\s*</tool_call>",
    re.DOTALL,
)
_TEXT_TOOL_PARAM_RE = re.compile(
    r"<parameter=(?P<name>[A-Za-z0-9_.:-]+)>(?P<value>.*?)</parameter>",
    re.DOTALL,
)


def _known_tool_names(tools: Sequence[dict[str, Any] | type | Any]) -> set[str]:
    names: set[str] = set()
    for tool in tools:
        try:
            normalized = _openai_tool(tool)
        except Exception:
            normalized = tool
        function = normalized.get("function") if isinstance(normalized, dict) and isinstance(normalized.get("function"), dict) else {}
        name = str(function.get("name") or getattr(tool, "name", "") or "").strip()
        if name:
            names.add(name)
    return names


def _recover_text_tool_calls_for_empty_response(
    *,
    content: str,
    reasoning: str,
    known_tool_names: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Recover local-model text tool calls only when no final text exists.

    Some small OpenAI-compatible local models emit a native tool call first, then
    after a validation repair emit an XML-ish tool-call envelope inside
    reasoning_content. When there is no user-visible content, treating that
    envelope as a real tool call lets the graph continue without adding prompt
    bloat or touching normal provider output.
    """
    if str(content or "").strip():
        return []
    calls = _text_tool_calls_from_content(reasoning)
    if known_tool_names:
        calls = [call for call in calls if str(call.get("name") or "") in known_tool_names]
    return _dedupe_text_tool_calls([call for call in calls if str(call.get("name") or "").strip()])


def _clean_text_tool_calls(
    text: str,
    *,
    known_tool_names: set[str] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Remove XML-ish text tool-call blocks from visible content.

    Local OpenAI-compatible servers sometimes put legacy tool-call envelopes in
    assistant text instead of native ``tool_calls``.  The envelope should be
    recovered for execution when it names a known bound tool, but the raw XML-ish
    block is never user-facing answer text.
    """

    raw = str(text or "")
    calls: list[dict[str, Any]] = []

    def _replace(match: re.Match[str]) -> str:
        parsed = _text_tool_call_from_match(match, len(calls))
        if parsed is None:
            return ""
        if known_tool_names and str(parsed.get("name") or "") not in known_tool_names:
            return ""
        calls.append(parsed)
        return ""

    cleaned = _TEXT_TOOL_CALL_RE.sub(_replace, raw)
    return cleaned, _dedupe_text_tool_calls(calls)


def _dedupe_text_tool_calls(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for call in calls:
        name = str(call.get("name") or "").strip()
        if not name:
            continue
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        signature = f"{name}:{json.dumps(args, sort_keys=True, default=str)}"
        if signature in seen:
            continue
        seen.add(signature)
        next_call = dict(call)
        next_call["id"] = new_call_id(TEXT_CALL_PREFIX)
        deduped.append(next_call)
    return deduped


def _text_tool_calls_from_content(text: str) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for match in _TEXT_TOOL_CALL_RE.finditer(str(text or "")):
        call = _text_tool_call_from_match(match, len(calls))
        if call is not None:
            calls.append(call)
    return _dedupe_text_tool_calls(calls)


def _text_tool_call_from_match(match: re.Match[str], index: int) -> dict[str, Any] | None:
    name = str(match.group("name") or "").strip()
    if not name:
        return None
    args: dict[str, Any] = {}
    body = match.group("body") or ""
    for param in _TEXT_TOOL_PARAM_RE.finditer(body):
        param_name = str(param.group("name") or "").strip()
        if not param_name:
            continue
        args[param_name] = str(param.group("value") or "").strip()
    return {
        "name": name,
        "args": args,
        "id": new_call_id(TEXT_CALL_PREFIX),
        "type": "tool_call",
    }


def _new_http_client(timeout: float) -> Any:
    # Its requests register with Stop as they start; Stop shuts their sockets down (``cancellable_http``).
    from row_bot.providers.transports.cancellable_http import cancellable_http_client

    return cancellable_http_client(timeout=_httpx_timeout(timeout))


def _httpx_timeout(read_timeout: float) -> Any:
    import httpx

    return httpx.Timeout(
        connect=OPENAI_COMPATIBLE_CONNECT_TIMEOUT,
        read=float(read_timeout),
        write=OPENAI_COMPATIBLE_WRITE_TIMEOUT,
        pool=OPENAI_COMPATIBLE_POOL_TIMEOUT,
    )


def _chat_url(base_url: str) -> str:
    return f"{str(base_url or '').rstrip('/')}/chat/completions"


_UPSTREAM_REASON_LIMIT = 600


def _endpoint_name(endpoint: dict[str, Any]) -> str:
    return str(endpoint.get("display_name") or endpoint.get("name") or "custom endpoint")


def _raise_for_status(response: Any, endpoint: dict[str, Any], api_key: str = "") -> None:
    status_code = int(getattr(response, "status_code", 0) or 0)
    if 200 <= status_code < 300 or status_code == 0:
        return
    raise _refusal(status_code, _safe_response_text(response), endpoint, api_key)


def _answer(response: Any, endpoint: dict[str, Any]) -> dict[str, Any]:
    """The answer to a chat request. One that isn't a model's (a web page, a proxy's note) says so in words."""
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        return payload
    raise RuntimeError(f"{_endpoint_name(endpoint)} answered with something Row-Bot can't read, not a model's reply. "
                       "Check its address in Settings › Models, then try again.")


def _raise_for_error_body(response: Any, endpoint: dict[str, Any], api_key: str) -> None:
    """An error sent as an ordinary answer (HTTP 200) is a refusal like any other."""
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001 - Not JSON: whoever reads the answer says so.
        return
    error = _reply_error(payload) if isinstance(payload, dict) else None
    if error is not None:
        raise _refusal(_error_status(error), _error_detail(error), endpoint, api_key)


def _refusal(status_code: int, detail: str, endpoint: dict[str, Any], api_key: str) -> RuntimeError:
    """The failure of a request the endpoint refused or a reply it broke off, whichever way it said so: the same
    words, never with the key (a provider may repeat it, and only some keys have a shape redaction knows)."""
    name = _endpoint_name(endpoint)
    if len(api_key or "") >= 8:
        detail = detail.replace(api_key, "[redacted-secret]")
    suffix = f" Details: {detail}" if detail else ""
    if status_code == 400:
        return RuntimeError(
            f"{name} rejected the chat request (HTTP 400). The endpoint profile or selected model "
            f"may not accept this message/tool payload.{suffix}"
        )
    failed = f"{name} request failed with HTTP {status_code}.{suffix}" if status_code else f"{name} request failed.{suffix}"
    return EndpointBusyError(failed, status_code) if status_code in BUSY_STATUSES else RuntimeError(failed)


# The names providers give a failure inside an answer, as the HTTP status a refused request has for it.
_ERROR_STATUS = {
    "invalid_request_error": 400, "context_length_exceeded": 400,
    "authentication_error": 401, "invalid_api_key": 401,
    "insufficient_quota": 402, "insufficient_credits": 402, "payment_required": 402, "billing_error": 402,
    "permission_error": 403, "not_found_error": 404, "model_not_found": 404,
    "rate_limit_exceeded": 429, "rate_limit_error": 429, "too_many_requests": 429,
    "server_error": 500, "internal_server_error": 500, "api_error": 500,
    "overloaded": 529, "overloaded_error": 529,
}


def _reply_error(payload: dict[str, Any], event: str = "") -> Any:
    """What an answer says went wrong, or None: ``error`` on it or on its choice (an object or plain words, beside
    choices or alone), or an event that is an error itself. An empty ``error`` says nothing went wrong."""
    body = _anthropic_event_payload(payload)
    choice = _first_choice(body)
    for error in (body.get("error"), choice.get("error")):
        if any(error.values()) if isinstance(error, dict) else error:
            return error
    if not choice and "error" in (event, body.get("type"), body.get("object")):
        return body
    return None


def _error_status(error: Any) -> int:
    """The HTTP status an error inside an answer stands for, by its number or its name; 0 when it says neither."""
    for key in ("code", "status", "status_code", "type") if isinstance(error, dict) else ():
        value = str(error.get(key) or "").strip().lower()
        if re.fullmatch(r"[45]\d\d", value):
            return int(value)
        if value in _ERROR_STATUS:
            return _ERROR_STATUS[value]
    return 0


def _error_detail(error: Any) -> str:
    """The provider's reason in an ``error``, with the upstream's own where a router kept it."""
    if not isinstance(error, dict):
        return str(error)[:300]
    said = error.get("message") or error.get("detail") or error.get("code") or error.get("type") or error
    return str(said)[:300] + _upstream_reason(error)


def _raise_if_broken_off(stop_reason: str, endpoint: dict[str, Any], model: str, details: Any = None) -> None:
    """A stop reason that says the reply isn't whole fails the turn."""
    stopped = broken_off(stop_reason, _endpoint_name(endpoint), model=model, details=details)
    if stopped is not None:
        raise stopped


def _carries_reply(payload: dict[str, Any]) -> bool:
    """Whether a stream's event holds any of the reply. A first event often holds only the role: a request refused
    right after it can still be asked again, for nothing was shown."""
    if _is_anthropic_stream_payload(payload):
        return _anthropic_event_type(_anthropic_event_payload(payload)).startswith("content_block")
    choice = _first_choice(payload)
    delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
    return bool(choice.get("finish_reason") or choice.get("text") or choice.get("reasoning_content")
                or any(value for key, value in delta.items() if key != "role"))


def _upstream_reason(error: dict[str, Any]) -> str:
    """The reason a router such as OpenRouter keeps behind "Provider returned error": the upstream provider's name
    and its own reply (``error.metadata``), secrets, local paths and emails taken out (F2, 13 Dec: a request over the
    window read only "Provider returned error", so it was not seen as too long). For the person and the log only:
    a run's stored error drops it (``agent_runs.finish_agent_run``)."""
    metadata = error.get("metadata")
    if not isinstance(metadata, dict):
        return ""
    raw = metadata.get("raw")
    raw = raw if isinstance(raw, str) else json.dumps(raw) if raw is not None else ""
    provider = str(metadata.get("provider_name") or "")
    if not raw and not provider:
        return ""
    from row_bot.providers.transports.openrouter_errors import upstream_reason

    return upstream_reason(provider, raw, limit=_UPSTREAM_REASON_LIMIT)


def _safe_response_text(response: Any) -> str:
    def _message_from_payload(payload: Any) -> str:
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, str) and error.strip() or isinstance(error, dict) and error.get("message"):
                return _error_detail(error)
            for key in ("message", "detail"):
                if payload.get(key):
                    return str(payload.get(key))[:300]
            return str(payload)[:300]
        return ""

    try:
        payload = response.json()
        message = _message_from_payload(payload)
        if message:
            return message
    except Exception:
        pass
    try:
        raw = response.read() if hasattr(response, "read") else b""
        if isinstance(raw, bytes):
            text = raw.decode("utf-8", errors="replace")
        else:
            text = str(raw or "")
        if text:
            try:
                message = _message_from_payload(json.loads(text))
                if message:
                    return message
            except json.JSONDecodeError:
                pass
            return text[:300]
    except Exception:
        pass
    try:
        return str(getattr(response, "text", "") or "")[:300]
    except Exception:
        return ""


def _first_choice(payload: dict[str, Any]) -> dict[str, Any]:
    choices = payload.get("choices") if isinstance(payload, dict) else []
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        return choices[0]
    return {}


def _chunk_text(value: Any) -> str:
    """The text in a content value: a string, or a list of ``{"type": "text", "text": ...}`` parts."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(
            str(part.get("text") or "") for part in value
            if isinstance(part, dict) and part.get("type") in (None, "text")
        )
    return ""


def _content_parts(content: Any) -> tuple[str, str]:
    """A message's ``content`` as (answer text, thinking text).

    Most providers send a string. Mistral's reasoning models send a list of chunks, a
    ``{"type": "thinking", "thinking": [{"type": "text", ...}]}`` chunk for the thinking and
    ``{"type": "text", "text": ...}`` chunks for the answer.
    """
    if isinstance(content, str):
        return content, ""
    if not isinstance(content, list):
        return "", ""
    text: list[str] = []
    thinking: list[str] = []
    for part in content:
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind == "text":
            text.append(str(part.get("text") or ""))
        elif kind in {"thinking", "reasoning"}:
            thinking.append(_chunk_text(part.get("thinking") if "thinking" in part else part.get("text")))
    return "".join(text), "".join(thinking)


def _choice_content(message_payload: dict[str, Any], choice: dict[str, Any]) -> str:
    content = message_payload.get("content")
    if isinstance(content, (str, list)):
        return _content_parts(content)[0]
    text = choice.get("text")
    return str(text or "")


def _reasoning_content(message_payload: dict[str, Any], choice: dict[str, Any]) -> str:
    reasoning = message_payload.get("reasoning_content")
    if isinstance(reasoning, str):
        return reasoning
    reasoning = message_payload.get("reasoning")
    if isinstance(reasoning, str):
        return reasoning
    reasoning = choice.get("reasoning_content")
    if isinstance(reasoning, str):
        return reasoning
    return _content_parts(message_payload.get("content"))[1]


def _response_metadata(payload: dict[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    if "model" in payload:
        metadata["model"] = payload["model"]
    usage = payload.get("usage")
    if isinstance(usage, dict):
        metadata["token_usage"] = token_usage_to_keep(usage)
    finish_reason = _first_choice(payload).get("finish_reason") or payload.get("stop_reason")
    if isinstance(finish_reason, str) and finish_reason:
        metadata["finish_reason"] = finish_reason
    return metadata


def _decode_sse_line(line: Any) -> dict[str, Any] | None:
    if not line:
        return None
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    text = str(line).strip()
    if text.startswith("data:"):
        text = text[5:].strip()
    elif text.startswith("error:"):  # llama.cpp's servers name the line itself.
        text = '{"error": ' + text[6:] + "}"
    if text == "[DONE]":
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None
