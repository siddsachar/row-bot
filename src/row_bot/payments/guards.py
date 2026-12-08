"""Checks on who is paid and how much, from what code read, never from what the model says."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from row_bot.payments.model import Payment

# Never paid, whatever the person's settings: providers forbid them for agents, and so does Row-Bot.
NEVER_PAY_CATEGORIES = frozenset({"gambling", "trading", "crypto"})


def payee_host(url: str) -> str:
    """The host a payment goes to, as one comparable name ("shop.example.com", punycode for other scripts), or ""
    when it isn't a page Row-Bot pays on: only https, or http on this computer (a test shop)."""

    try:
        parts = urlsplit(str(url or "").strip())
        host = (parts.hostname or "").rstrip(".").lower()
    except ValueError:
        return ""
    if not host:
        return ""
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        return ""
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return ""
    return host.removeprefix("www.")


def never_pay(payment: Payment, blocked_hosts: tuple[str, ...] = ()) -> str:
    """Why this payment is never made, or ""."""

    if payment.category.lower() in NEVER_PAY_CATEGORIES:
        return "Row-Bot never pays for gambling, trading or crypto."
    host = payment.payee.host
    if any(host == blocked or host.endswith("." + blocked) for blocked in blocked_hosts):
        return f"{host} is on your never-pay list."
    return ""
