"""Thinking a model writes into its answer between ``<think>`` and ``</think>``, told apart from the answer.

Some models think in their answer's text, and some write a lone tag there though their thinking came separately
(qwen3.8:27b through Ollama, U110). The live answer, the saved message and a saved chat's transcript all read the
text through here, so they agree:

* text between the tags is thinking; a lone closing tag is dropped;
* a tag may come cut in pieces: what could be the start of one waits for the next piece;
* a tag in Markdown code (a fenced block or `inline code`) is the answer's own text.
"""
from __future__ import annotations

import re

OPEN, CLOSE = "<think>", "</think>"
_TOKEN = re.compile(r"\n|`+|~+|</?think>")
# What may stand before a code fence on its line: spaces, quote marks, one list marker.
_BEFORE_FENCE = re.compile(r"[\s>]*(?:(?:[-*+]|\d{1,9}[.)])\s+)?")
_LINE_KEPT = 64


def _tag_start(text: str) -> int:
    """How many characters at the end of *text* could be the start of a tag."""
    at = text.rfind("<", -len(CLOSE) + 1)
    tail = text[at:] if at >= 0 else ""
    return len(tail) if tail and (OPEN.startswith(tail) or CLOSE.startswith(tail)) and tail != OPEN else 0


class InlineThinking:
    """Reads one message, whole or piece by piece, into ("text" | "reasoning", words) parts."""

    def __init__(self) -> None:
        self._reset()

    def _reset(self) -> None:
        self.in_think = False
        self.held = ""  # What could be the start of a tag.
        self._line = ""  # The current line's start, to tell a fence from inline code.
        self._run = ""  # Backticks or tildes still being written.
        self._fence = ""
        self._fence_opened_on_line = False
        self._ticks = 0

    def feed(self, piece: str) -> list[tuple[str, str]]:
        text = self.held + piece
        waiting = _tag_start(text)
        self.held = text[len(text) - waiting:]
        return [(kind, words) for kind, words in self._read(text[:len(text) - waiting]) if words]

    def finish(self) -> list[tuple[str, str]]:
        """The message ended: what was held back is text after all. The next piece starts a new message."""
        rest = [("reasoning" if self.in_think else "text", self.held)] if self.held else []
        self._reset()
        return rest

    def _read(self, text: str) -> list[tuple[str, str]]:
        parts: list[tuple[str, str]] = []

        def add(kind: str, words: str) -> None:
            if parts and parts[-1][0] == kind:
                parts[-1] = (kind, parts[-1][1] + words)
            elif words:
                parts.append((kind, words))

        at = 0
        while at < len(text):
            if self.in_think:
                close = text.find(CLOSE, at)
                add("reasoning", text[at:] if close < 0 else text[at:close])
                if close < 0:
                    break
                self.in_think, at = False, close + len(CLOSE)
                continue
            token = _TOKEN.search(text, at)
            words = text[at:token.start() if token else len(text)]
            if words:
                self._end_run()
                self._line = (self._line + words)[:_LINE_KEPT]
                add("text", words)
            if token is None:
                break
            mark, at = token[0], token.end()
            if mark[0] in "`~":
                if self._run and self._run[0] != mark[0]:
                    self._end_run()
                self._run += mark
                add("text", mark)
                continue
            self._end_run()
            if mark == "\n":
                self._line, self._ticks, self._fence_opened_on_line = "", 0, False
                add("text", mark)
            elif self._fence or self._ticks:
                self._line = (self._line + mark)[:_LINE_KEPT]
                add("text", mark)
            elif mark == OPEN:
                self.in_think = True
                parts.append(("reasoning", ""))
        return parts

    def _end_run(self) -> None:
        """A run of backticks or tildes is complete: it opens or closes code."""
        run, self._run = self._run, ""
        if not run:
            return
        starts_line = _BEFORE_FENCE.fullmatch(self._line) is not None
        if self._fence:
            closes = starts_line and run[0] == self._fence[0] and len(run) >= len(self._fence)
            # Backticks again on the line that opened it: that was inline code.
            if closes or (self._fence_opened_on_line and run[0] == "`" == self._fence[0]):
                self._fence = ""
        elif self._ticks:
            if run[0] == "`" and len(run) == self._ticks:
                self._ticks = 0
        elif starts_line and len(run) >= 3:
            self._fence, self._fence_opened_on_line = run, True
        elif run[0] == "`":
            self._ticks = len(run)
        self._line = (self._line + run)[:_LINE_KEPT]


def split_inline_thinking(text: str) -> tuple[str, list[str]]:
    """A whole answer without its inline thinking, and that thinking. An opening tag that is never closed stays
    in the answer with what follows it: there is no telling where the thinking ends."""
    if OPEN not in text and CLOSE not in text:
        return text, []
    reader = InlineThinking()
    parts = reader._read(text)
    unclosed = OPEN + parts.pop()[1] if reader.in_think else ""
    answer = "".join(words for kind, words in parts if kind == "text") + unclosed
    return answer, [words for kind, words in parts if kind == "reasoning" and words]
