"""Helpers for assembling channel-facing agent output."""

from __future__ import annotations

from collections.abc import Sequence


def break_before_tool(parts: list[str]) -> None:
    """End the paragraph when a tool runs mid-answer, so the words after it don't run on ("…you like.I found…")."""
    if "".join(parts).strip() and not parts[-1][-1:].isspace():
        parts.append("\n\n")


def take_back_if_withdrawn(parts: list[str], refusal: object) -> None:
    """Claude took its reply back (a ``provider_refusal`` event): none of its words go out; the notice follows."""
    from row_bot.providers.stop_reason import WITHDRAWN

    if isinstance(refusal, dict) and refusal.get("code") == WITHDRAWN:
        parts.clear()


def assemble_agent_answer(
    answer: str,
    tool_reports: Sequence[str],
    notices: Sequence[str] = (),
    *,
    paused: bool = False,
) -> str:
    """Return final channel text, favoring the model's answer over tool logs.

    Links to Row-Bot's own pages become words: nothing in a chat app can open them. Answer
    components (tables, checklists, figures, choices…) become their plain text, never JSON.
    A turn *paused* on a question or approval never falls back to its tool log: its card follows.
    """
    from row_bot.application.answer_components import components_as_text
    from row_bot.application.client_self import channel_words

    notice_lines = list(dict.fromkeys(str(notice) for notice in notices if str(notice).strip()))
    if str(answer or "").strip():
        return channel_words(components_as_text(answer)) +("\n\n" + "\n".join(notice_lines) if notice_lines else "")
    reports = [] if paused else [str(report) for report in tool_reports if str(report).strip()]
    if reports:
        base = "\n".join(reports)
        return base + ("\n\n" + "\n".join(notice_lines) if notice_lines else "")
    return "\n".join(notice_lines)
