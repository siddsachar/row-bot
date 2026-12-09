"""Card numbers never reach a log: a filter on each of Row-Bot's handlers (file, console, launcher, headless) and
the crash report's text (PAY2).

A second line of defence: no code logs a card. A card number is 15, 16 or 19 digits starting 2-6, unbroken or
grouped 4-4-4-4 or 4-6-5, that passes the card checksum; a timestamp or an order number is left as it is. Only
fields named for card data are hidden whatever they hold.
"""

from __future__ import annotations

import logging
import re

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


def protect(handler: logging.Handler) -> logging.Handler:
    """*handler* with the card filter on it (once)."""

    if not any(isinstance(item, CardRedaction) for item in handler.filters):
        handler.addFilter(CardRedaction())
    return handler
