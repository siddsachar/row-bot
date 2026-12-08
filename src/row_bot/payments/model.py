"""What a payment is: money, payee, items and where the request came from. No card or bank data, ever."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

# Digits after the point, by ISO 4217 code; every other currency has two.
_EXPONENTS = {"JPY": 0, "KRW": 0, "VND": 0, "CLP": 0, "ISK": 0, "BHD": 3, "KWD": 3, "OMR": 3, "JOD": 3,
              "TND": 3}
_SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$", "JPY": "¥", "INR": "₹"}

# Where a payment request came from: only the person's own message, or a workflow they saved that names an
# allowance, can use an allowance; anything Row-Bot read or suggested itself always asks.
Origin = Literal["person", "workflow", "suggestion", "background", "group_chat", "content"]
Status = Literal["quoted", "approved", "credential_requested", "submitting", "paid", "failed", "unsure", "cancelled",
                 "blocked"]


class MoneyError(ValueError):
    """An amount or currency Row-Bot can't take as money."""


@dataclass(frozen=True)
class Money:
    """An amount in minor units (pence, cents) of an ISO 4217 currency."""

    minor: int
    currency: str

    @classmethod
    def parse(cls, amount: str | int | Decimal, currency: str) -> Money:
        code = str(currency or "").strip().upper()
        if len(code) != 3 or not code.isalpha():
            raise MoneyError(f"Not a currency: {currency!r}")
        try:
            value = Decimal(str(amount).strip())
        except InvalidOperation as exc:
            raise MoneyError(f"Not an amount: {amount!r}") from exc
        exponent = _EXPONENTS.get(code, 2)
        minor = value.scaleb(exponent)
        if not value.is_finite() or value < 0 or minor != minor.to_integral_value():
            raise MoneyError(f"Not an amount in {code}: {amount!r}")
        return cls(int(minor), code)

    @property
    def amount(self) -> Decimal:
        return Decimal(self.minor).scaleb(-_EXPONENTS.get(self.currency, 2))

    def words(self) -> str:
        """"£35.99", "35.99 CHF"."""

        exponent = _EXPONENTS.get(self.currency, 2)
        text = f"{self.amount.quantize(Decimal(1).scaleb(-exponent), rounding=ROUND_HALF_UP):,}"
        symbol = _SYMBOLS.get(self.currency)
        return f"{symbol}{text}" if symbol else f"{text} {self.currency}"


@dataclass(frozen=True)
class Payee:
    """Who is paid: the verified host (or a provider's merchant id), and the name the shop gives itself."""

    host: str
    name: str = ""

    def words(self) -> str:
        return self.host


@dataclass(frozen=True)
class Item:
    name: str
    price: Money


@dataclass(frozen=True)
class Payment:
    """One payment, from its quote to its end. The id is also the provider's idempotency key."""

    payee: Payee
    total: Money
    way: str
    origin: Origin
    items: tuple[Item, ...] = ()
    # A workflow names the allowance it may use; a person's message may use any that matches.
    allowance_id: str = ""
    # The amount or payee first appeared in something Row-Bot read, not in the person's own words.
    from_content: bool = False
    # What it buys, when the provider or page says ("gambling", "trading", "crypto" are never paid).
    category: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: Status = "quoted"
    reason: str = ""
    reference: str = ""

    def binding(self) -> str:
        """What the person approves, exactly: any change to payee, total, way to pay or items is a new question."""

        items = [[item.name, item.price.minor, item.price.currency] for item in self.items]
        raw = json.dumps([self.id, self.payee.host, self.total.minor, self.total.currency, self.way, items],
                         ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Allowance:
    """Payments the person lets go through without asking: one payee, a cap per payment and per month, an end."""

    payee_host: str
    per_payment: Money
    per_month: Money
    ends_at: float
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    paused: bool = False
    created_at: float = 0.0
