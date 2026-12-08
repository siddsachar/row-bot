"""Reading a shop's own checkout page: the total it will charge, and what the page says after Place order.

Only the page's text is read, never its fields' values. A total Row-Bot can't read for sure is no total: two
different totals, or none, and Row-Bot doesn't pay there.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from row_bot.payments.model import Money, MoneyError

_SYMBOLS = {"£": "GBP", "€": "EUR", "¥": "JPY", "₹": "INR", "US$": "USD", "CA$": "CAD", "C$": "CAD", "A$": "AUD",
            "AU$": "AUD", "NZ$": "NZD"}
_DOLLARS = {"USD", "CAD", "AUD", "NZD", "SGD", "HKD", "MXN"}
_CODES = "GBP|USD|EUR|CAD|AUD|NZD|CHF|JPY|INR|SEK|NOK|DKK|PLN|SGD|HKD|MXN"
_NUMBER = r"\d{1,3}(?:[,.  ]\d{3})*(?:[.,]\d{1,3})?|\d+(?:[.,]\d{1,3})?"
_AMOUNT = re.compile(
    rf"(?P<pre>US\$|CA\$|C\$|AU\$|A\$|NZ\$|[£€¥₹$]|\b(?:{_CODES})\b)\s?(?P<a>{_NUMBER})"
    rf"|(?P<b>{_NUMBER})\s?(?P<post>[£€]|\b(?:{_CODES})\b)")
# "Subtotal", "Total savings", "Total before tax" and "Total (excl. VAT)" are never what is charged.
_TOTAL = re.compile(r"(?<!sub)(?<!sub )(?<!sub-)\btotal\b(?! ?(?:savings|saved|discount|items?\b|before\b|\(?excl))"
                    r"|\bamount (?:due|to pay)\b|\byou pay\b", re.I)

_CONFIRMED = re.compile(r"thank you for your (?:order|purchase|booking|payment)|thanks for your (?:order|purchase)|"
                        r"order (?:is )?confirmed|your order has been (?:placed|received)|order (?:placed|received)|"
                        r"payment (?:successful|received|complete)|booking confirmed|purchase complete", re.I)
_REFERENCE = re.compile(r"\b(?:order|booking|confirmation)\s*(?:number|no\.?|#|reference|ref\.?|id)\s*[:#]?\s*"
                        r"#?([A-Z0-9][A-Z0-9-]{3,30})\b", re.I)
_DECLINED = re.compile(r"(?:payment|card|transaction) (?:was |has been )?declined|payment (?:failed|unsuccessful)|"
                       r"(?:couldn't|could not|unable to) (?:process|take|complete) (?:your |the )?payment", re.I)
_BANK_CHECK = re.compile(r"3-?D ?Secure|verified by visa|mastercard (?:securecode|identity check)|"
                         r"verify (?:it's|it is) (?:you|really you)|(?:approve|confirm) (?:this|the|your) "
                         r"(?:payment|purchase) in your (?:bank(?:ing)?|card) app|one-time (?:passcode|code)|"
                         r"enter the code we sent|authenticat(?:e|ion) (?:this|your) (?:payment|purchase)", re.I)


def _money(match: re.Match[str], currency: str) -> Money | None:
    mark = match.group("pre") or match.group("post") or ""
    number = (match.group("a") or match.group("b") or "").replace(" ", "").replace(" ", "")
    if mark == "$":
        code = currency if currency in _DOLLARS else "USD"
    else:
        code = _SYMBOLS.get(mark, mark.upper())
    # "1,234.56" and "1.234,56": the last separator followed by 1-3 digits at the end is the decimal mark when
    # the other one is used for thousands, or when it isn't followed by exactly three digits.
    last = max(number.rfind(","), number.rfind("."))
    if last >= 0:
        tail = number[last + 1:]
        other = "." if number[last] == "," else ","
        if other in number[:last] or len(tail) != 3:
            number = number[:last].replace(",", "").replace(".", "") + "." + tail
        else:
            number = number.replace(",", "").replace(".", "")
    try:
        return Money.parse(Decimal(number), code)
    except (MoneyError, InvalidOperation):
        return None


def _amount_after(line: str, start: int, currency: str) -> Money | None:
    found = _AMOUNT.search(line, start)
    return _money(found, currency) if found else None


def read_total(text: str, currency: str = "") -> Money | None:
    """The total a checkout page shows, or None when it shows none or more than one.

    *currency* is the person's own currency: what a bare ``$`` means when it is a dollar currency.
    """

    lines = [line.strip() for line in str(text or "").splitlines()]
    found: set[Money] = set()
    for index, line in enumerate(lines):
        match = _TOTAL.search(line)
        if not match:
            continue
        amount = _amount_after(line, match.end(), currency)
        if amount is None:
            following = next((later for later in lines[index + 1:index + 3] if later), "")
            amount = _amount_after(following, 0, currency) if _AMOUNT.match(following) else None
        if amount is not None:
            found.add(amount)
    return next(iter(found)) if len(found) == 1 else None


@dataclass(frozen=True)
class AfterPaying:
    """What the page shows after Place order: "paid" (with the shop's reference), "declined", "bank" (the bank
    asks the person to confirm) or "" (it doesn't say)."""

    status: str
    reference: str = ""


def after_paying(text: str) -> AfterPaying:
    text = str(text or "")
    if _BANK_CHECK.search(text):
        return AfterPaying("bank")
    if _DECLINED.search(text):
        return AfterPaying("declined")
    if _CONFIRMED.search(text):
        reference = _REFERENCE.search(text)
        return AfterPaying("paid", reference.group(1) if reference else "")
    return AfterPaying("")
