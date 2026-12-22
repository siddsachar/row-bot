"""Payments (preview): the switch.

Payments exist only in a build run with ``ROW_BOT_PAYMENTS_PREVIEW=1``, and only once the person turns them on
in Settings › Payments. Off, or paused, nothing pays. Importing this package loads nothing else from
``row_bot.payments``, and while Payments are off the data folder holds no payments file:
``payments.db`` is created by the first payment quoted while they are on (``store.py``).

Row-Bot never holds money, card or bank numbers: licensed providers move the money, and every payment is the
person's own call (``approval_gate.payment_approval``), except one inside an allowance they made by hand
(``policy.py``).

Settings live in ``payments_config.json`` in the data folder::

    {"enabled": true, "paused": false, "monthly_limit": "200.00", "currency": "GBP",
     "never_pay": ["example-casino.com"], "link": false}

Every key is optional. With no monthly limit nothing pays: the person sets one when they turn Payments on.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass, field, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path

from row_bot import file_replace
from row_bot.data_paths import get_row_bot_data_dir

logger = logging.getLogger(__name__)

PREVIEW_ENV = "ROW_BOT_PAYMENTS_PREVIEW"
SETTINGS_FILE = "payments_config.json"
STORE_FILE = "payments.db"


@dataclass(frozen=True)
class Settings:
    """The person's payment settings: only Settings › Payments changes them, never a tool."""

    enabled: bool = False
    paused: bool = False
    # The most Row-Bot pays in a calendar month, in ``currency``; None until the person sets it.
    monthly_limit: Decimal | None = None
    currency: str = ""
    never_pay: tuple[str, ...] = field(default_factory=tuple)
    # Link (US and Canada): pay shops that ask for a card with a one-time card from the person's own Link,
    # approved in their Link app (``payments/link.py``).
    link: bool = False


_lock = threading.Lock()
_cached: tuple[tuple[str, float], Settings] | None = None


def preview() -> bool:
    """Whether this build shows Payments at all."""

    return os.environ.get(PREVIEW_ENV, "").strip() == "1"


def _settings_path() -> Path:
    return get_row_bot_data_dir(create=False) / SETTINGS_FILE


def _parse(raw: object) -> Settings:
    if not isinstance(raw, dict):
        return Settings()
    limit = raw.get("monthly_limit")
    try:
        amount = Decimal(str(limit)) if limit not in (None, "") else None
    except InvalidOperation:
        amount = None
    currency = str(raw.get("currency") or "").strip().upper()
    valid = amount is not None and amount.is_finite() and amount >= 0 and len(currency) == 3 and currency.isalpha()
    never = raw.get("never_pay") if isinstance(raw.get("never_pay"), list) else []
    return Settings(enabled=raw.get("enabled") is True, paused=raw.get("paused") is True,
                    monthly_limit=amount if valid else None, currency=currency if valid else "",
                    never_pay=tuple(str(host).strip().lower() for host in never if str(host).strip()),
                    link=raw.get("link") is True)


def settings() -> Settings:
    """The saved settings, read again only when the file changes; Payments off when they can't be read."""

    global _cached
    path = _settings_path()
    try:
        stamp = (str(path), path.stat().st_mtime)
    except OSError:
        return Settings()
    with _lock:
        if _cached is not None and _cached[0] == stamp:
            return _cached[1]
    try:
        loaded = _parse(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        logger.warning("Payments settings can't be read; Payments stay off")
        loaded = Settings()
    with _lock:
        _cached = (stamp, loaded)
    return loaded


def save_settings(value: Settings) -> None:
    """Save the person's settings (Settings › Payments only)."""

    global _cached
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"enabled": value.enabled, "paused": value.paused,
            "monthly_limit": None if value.monthly_limit is None else str(value.monthly_limit),
            "currency": value.currency, "never_pay": list(value.never_pay), "link": value.link}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf-8")
    file_replace.replace(temporary, path)
    with _lock:
        _cached = None


def is_enabled() -> bool:
    """Whether Row-Bot may pay at all: the preview build, the person's switch, and not paused."""

    if not preview():
        return False
    current = settings()
    return current.enabled and not current.paused


def is_paused() -> bool:
    return preview() and settings().paused


def set_paused(paused: bool) -> None:
    """Pause or resume every payment at once (the kill switch); pausing also stops those not yet paid
    (``flow.pause``)."""

    save_settings(replace(settings(), paused=paused))
