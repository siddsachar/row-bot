"""No card number reaches Row-Bot's log file or a crash report, whichever logger it came through (PAY2).

A second line of defence (no code logs a card): every record through Row-Bot's own handlers is filtered. A
timestamp, an order number or a number that fails the card checksum is left as it is. Security tests: they stay in
the pull request lane.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

pytestmark = pytest.mark.subsystem

CARD = "4242424242424242"  # A published test card number: passes the checksum.
GROUPED = "4242 4242 4242 4242"
LEFT = ("1765238400123", "1765238400123456", "4242424242424241", "A-1042")  # Epoch ms and µs, a failed checksum, an order


@pytest.fixture
def log_file(reload_for_data_dir, tmp_path):
    (logging_config,) = reload_for_data_dir(tmp_path, "row_bot.logging_config")
    logging_config.setup_file_logging()
    root = logging.getLogger()
    level = root.level
    root.setLevel(logging.INFO)

    def read() -> str:
        handler = logging_config._file_handler
        handler.flush()
        return Path(handler.baseFilename).read_text(encoding="utf-8")

    try:
        yield read
    finally:
        root.setLevel(level)
        handler = logging_config._file_handler
        root.removeHandler(handler)
        handler.close()
        logging_config._file_handler = None


def test_a_card_number_is_hidden_in_the_log_file_whichever_logger_wrote_it(log_file):
    loggers = (logging.getLogger("row_bot.payments.providers.link.child"), logging.getLogger("row_bot.tools.browser_tool"),
               logging.getLogger())
    for logger in loggers:
        logger.info("Card %s, grouped %s, at %s, after %s, not %s, order %s", CARD, GROUPED, *LEFT)
        logger.info("Filled the card", extra={"card_number": CARD, "cvc": "its CVC 123"})
        try:
            raise ValueError(f"The page rejected {CARD}")
        except ValueError:
            logger.exception("Checkout failed")

    text = log_file()
    assert CARD not in text and GROUPED not in text and "its CVC" not in text
    assert text.count("[card]") == 3 * len(loggers)  # The message's two and the exception's one.
    # Timestamps, an order number and a number that isn't a card are kept as they were.
    assert text.count("Card [card], grouped [card], at {}, after {}, not {}, order {}".format(*LEFT)) == len(loggers)


def test_a_card_number_is_hidden_in_a_crash_report(tmp_path, monkeypatch):
    from row_bot import stability

    monkeypatch.setattr(stability, "_CRASH_DIR", tmp_path / "crashes")
    try:
        raise RuntimeError(f"The card field held {GROUPED}")
    except RuntimeError as exc:
        stability._sys_excepthook(RuntimeError, exc, exc.__traceback__)

    [report] = (tmp_path / "crashes").glob("*.json")
    text = report.read_text(encoding="utf-8")
    assert GROUPED not in text and "[card]" in text
