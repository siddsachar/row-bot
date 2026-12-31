"""Card numbers never reach a log: a filter on each of Row-Bot's handlers (file, console, launcher, headless) and
the crash report's text (PAY2). Nor does a memory's text: a filter on the loggers that handle memories (F2).

A second line of defence: no code logs a card. A card number is 15, 16 or 19 digits starting 2-6, unbroken or
grouped 4-4-4-4 or 4-6-5, that passes the card checksum; a timestamp or an order number is left as it is. Only
fields named for card data are hidden whatever they hold.
"""

from __future__ import annotations

import logging
from pathlib import Path
import re
import traceback

HIDDEN = "[card]"
CARD_FIELDS = ("card_number", "cvc", "cvv", "pan", "exp_month", "exp_year")

_CARD = re.compile(
    r"(?<![\d-])(?:"
    r"[2-6]\d{14}(?:\d|\d{4})?"
    r"|[2-6]\d{3}([ -])\d{4}\1\d{4}\1\d{4}"
    r"|[2-6]\d{3}([ -])\d{6}\2\d{5}"
    r")(?![\d-])")


def _luhn(digits: str) -> bool:
    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit) * (2 if index % 2 else 1)
        total += value - 9 if value > 9 else value
    return total % 10 == 0


def hide_cards(text: str) -> str:
    """*text* with every card number in it hidden."""

    if not text or not any(char.isdigit() for char in text):
        return text
    return _CARD.sub(lambda match: HIDDEN if _luhn(re.sub(r"\D", "", match[0])) else match[0], text)


class CardRedaction(logging.Filter):
    """Hides card numbers in a record's message and exception, and card-named fields; drops nothing."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # A record whose arguments don't fit its message: leave it to the handler.
            return True
        shown = hide_cards(message)
        if shown != message:
            record.msg, record.args = shown, ()
        if record.exc_info and record.exc_info[0] is not None and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = hide_cards(record.exc_text)
        if record.stack_info:
            record.stack_info = hide_cards(record.stack_info)
        for name in CARD_FIELDS:
            if getattr(record, name, None) is not None:
                setattr(record, name, "[hidden]")
        return True


def what_failed(error: BaseException) -> str:
    """An error by its kind and code. Its message can quote what was being worked on: a file named after a memory,
    or the text a model was sent."""

    codes = (getattr(error, name, None) for name in ("code", "sqlite_errorname", "status_code", "winerror", "errno"))
    code = next((value for value in codes if isinstance(value, (str, int)) and value), None)
    return type(error).__name__ if code is None else f"{type(error).__name__} {code}"


def where_failed(error: BaseException) -> str:
    """An error for a record that is kept: its kind, its code and the line of Row-Bot's it came through last."""

    lines = [(Path(frame.filename), frame.lineno) for frame in traceback.extract_tb(error.__traceback__)]
    ours = [f"{path.name}:{line}" for path, line in lines if path.is_relative_to(Path(__file__).parent)]
    return f"{what_failed(error)} at {ours[-1]}" if ours else what_failed(error)


def _where_it_failed(error: BaseException) -> str:
    """A traceback without the messages: what the errors were and the lines they went through."""

    parts: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        parts.append("".join(traceback.format_tb(current.__traceback__)) + what_failed(current))
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return "\n\nAfter:\n".join(parts)


class MemoryWords(logging.Filter):
    """For the loggers of code that handles memories: an error is logged by its kind and place, never its message.

    People share their log when they ask for help, and a forgotten memory must not be in it. The lines themselves
    name a memory by its id, which says nothing once it is forgotten.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(what_failed(arg) if isinstance(arg, BaseException) else arg for arg in record.args)
        if record.exc_info and record.exc_info[1] is not None:
            record.exc_text = _where_it_failed(record.exc_info[1])
        return True


def memory_logger(name: str) -> logging.Logger:
    """The logger of a module that handles memories."""

    logger = logging.getLogger(name)
    if not any(isinstance(item, MemoryWords) for item in logger.filters):
        logger.addFilter(MemoryWords())
    return logger


# The HTTP libraries write each request's whole address, and a web search's address holds the words searched.
_NOISY_LIBRARIES = (
    "httpx", "httpcore", "urllib3", "asyncio", "multipart", "watchfiles", "uvicorn.error", "uvicorn.access",
    "sentence_transformers", "transformers", "huggingface_hub", "primp", "ddgs", "ddgs.ddgs", "faster_whisper",
    "streamlit", "kaleido", "choreographer", "pyngrok", "pyngrok.process", "pyngrok.process.ngrok")


def quiet_libraries() -> None:
    """Only warnings and errors of the libraries Row-Bot uses reach its logs, in the app and in ``row-bot run``."""

    for name in _NOISY_LIBRARIES:
        logging.getLogger(name).setLevel(logging.WARNING)


def protect(handler: logging.Handler) -> logging.Handler:
    """*handler* with the card filter on it (once)."""

    if not any(isinstance(item, CardRedaction) for item in handler.filters):
        handler.addFilter(CardRedaction())
    return handler
