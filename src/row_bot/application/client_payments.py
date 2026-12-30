"""The client's side of Payments (preview): Settings › Payments.

- ``read_payments``: the switch, Pause, the monthly limit and what was spent this month, Link's state (with its
  test-mode line), the allowances with their use this month, and the latest payments with why each ended.
- ``update_settings``: the switch, the monthly limit and currency, never-pay and Link. Turning Payments on needs
  a monthly limit.
- ``set_paused``: Pause stops every payment not yet sent (and Link's open requests); Resume is the person's.
- ``add_allowance`` / ``pause_allowance`` / ``delete_allowance``: payees the person lets Row-Bot pay without asking.
- ``link_sign_in`` / ``link_sign_out``: Link's own sign-in page and phrase; Row-Bot never sees Link's password.

Only the person changes any of this, here in the app: no tool, workflow, reviewer or Hands-off can, apart from Pause,
which Row-Bot may also do when asked in a chat (``self_settings``' ``pause_payments``, approved by the chat's level):
it only stops payments. Resume stays the person's. Nothing here carries a card number. Reading creates no payments file while there is none.
"""

from __future__ import annotations

import re
import time
from decimal import Decimal, InvalidOperation
from typing import Any

from row_bot.application.client_platform import ClientPlatformError

RECENT = 50
MAX_ALLOWANCE_DAYS = 366
def _in_your_words(reason: str) -> str:
    """A payment's reason as the person reads it: Link's are written for the model ("The person didn't...")."""
    from row_bot.payments.providers import link

    return {link.NOT_APPROVED: "You didn't approve it in Link.",
            link.NOT_IN_TIME: "You didn't approve it in Link in time."}.get(reason, reason)


_HOST = re.compile(r"^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$")


def _available() -> None:
    import row_bot.payments as payments

    if not payments.preview():
        raise ClientPlatformError("action_unavailable")


def _has_store() -> bool:
    import row_bot.payments as payments
    from row_bot.data_paths import get_row_bot_data_dir

    return (get_row_bot_data_dir(create=False) / payments.STORE_FILE).exists()


def _link_view() -> dict[str, Any]:
    from row_bot.payments.link import INSTALL, REGIONS, TEST_MODE, LinkCli

    account = LinkCli().account()
    return {"state": account.state, "words": account.words, "install": INSTALL, "regions": REGIONS,
            "test_mode": TEST_MODE}


def _shown_reference(reference: str) -> str:
    """The shop's order number; never Link's own request id."""

    return "" if reference.startswith("lsrq_") else reference


def read_payments() -> dict[str, Any]:
    import row_bot.payments as payments

    if not payments.preview():
        return {"schema_version": 1, "available": False, "enabled": False, "paused": False, "monthly_limit": "",
                "currency": "", "spent_this_month": "", "unconfirmed_this_month": "", "never_pay": [], "link_on": False,
                "link": None,
                "allowances": [], "recent": []}
    from row_bot.payments import store
    from row_bot.payments.flow import _month_start
    from row_bot.payments.model import Money

    saved = payments.settings()
    now = time.time()
    month = _month_start(now)
    stored = _has_store()
    spent = unconfirmed = ""
    if saved.currency:
        spent = Money(store.spent(saved.currency, month) if stored else 0, saved.currency).words()
        unsure = store.spent(saved.currency, month, statuses=("unsure",)) if stored else 0
        # Counted against the limit (it may have gone through), and said so.
        unconfirmed = Money(unsure, saved.currency).words() if unsure else ""
    allowances = []
    for allowance in store.allowances() if stored else []:
        used = store.spent(allowance.per_month.currency, month, allowance_id=allowance.id)
        allowances.append({
            "allowance_id": allowance.id, "payee_host": allowance.payee_host,
            "per_payment": allowance.per_payment.words(), "per_month": allowance.per_month.words(),
            "used_this_month": Money(used, allowance.per_month.currency).words(), "ends_at": allowance.ends_at,
            "paused": allowance.paused, "ended": now >= allowance.ends_at})
    recent = [{"payment_id": payment.id, "payee_host": payment.payee.host, "total": payment.total.words(),
               "status": payment.status, "reason": _in_your_words(payment.reason)[:300], "way": payment.way,
               "reference": _shown_reference(payment.reference)[:120], "at": at}
              for payment, at in (store.recent(RECENT) if stored else [])]
    return {"schema_version": 1, "available": True, "enabled": saved.enabled, "paused": saved.paused,
            "monthly_limit": "" if saved.monthly_limit is None else f"{saved.monthly_limit:f}",
            "currency": saved.currency, "spent_this_month": spent, "unconfirmed_this_month": unconfirmed,
            "never_pay": list(saved.never_pay),
            "link_on": saved.link, "link": _link_view(), "allowances": allowances, "recent": recent}


def _amount(value: str) -> Decimal:
    try:
        amount = Decimal(value.strip())
    except InvalidOperation:
        raise ClientPlatformError("invalid_command") from None
    if not amount.is_finite() or amount < 0:
        raise ClientPlatformError("invalid_command")
    return amount


def _host(value: str) -> str:
    host = value.strip().lower().removeprefix("https://").removeprefix("http://").split("/")[0].rstrip(".")
    if not _HOST.match(host):
        raise ClientPlatformError("invalid_command")
    return host


def update_settings(changes: dict[str, Any]) -> dict[str, Any]:
    from dataclasses import replace

    import row_bot.payments as payments

    _available()
    saved = payments.settings()
    updated = replace(
        saved,
        enabled=changes.get("enabled", saved.enabled),
        monthly_limit=_amount(changes["monthly_limit"]) if "monthly_limit" in changes else saved.monthly_limit,
        currency=changes.get("currency", saved.currency),
        never_pay=tuple(dict.fromkeys(_host(host) for host in changes["never_pay"])) if "never_pay" in changes
        else saved.never_pay,
        link=changes.get("link", saved.link))
    if updated.enabled and (updated.monthly_limit is None or not updated.currency):
        # Payments go on only with a monthly limit: with none, nothing would pay.
        raise ClientPlatformError("invalid_command")
    payments.save_settings(updated)
    if updated.enabled != saved.enabled:
        # The next turn's tools offer Pause payments, or stop offering it (self_settings.offered_ids). A turn already
        # running keeps the tools it was given.
        from row_bot.channels.registry import clear_agent_cache_if_loaded

        clear_agent_cache_if_loaded()
    return read_payments()


class _LinkCancel:
    """What Pause needs from Link: drop an open request, as the payment flow would."""

    way = "link"

    def cancel(self, payment: Any) -> None:
        from row_bot.payments.link import LinkCli

        if payment.reference.startswith("lsrq_"):
            LinkCli().cancel(payment.reference)


def set_paused(paused: bool) -> dict[str, Any]:
    import row_bot.payments as payments
    from row_bot.payments import flow

    _available()
    if paused:
        flow.pause({"link": _LinkCancel()})  # type: ignore[dict-item]
    else:
        payments.set_paused(False)
    return read_payments()


def add_allowance(change: dict[str, Any]) -> dict[str, Any]:
    import row_bot.payments as payments
    from row_bot.payments import store
    from row_bot.payments.model import Allowance, Money, MoneyError

    _available()
    currency = payments.settings().currency
    days = int(change["days"])
    if not currency or not 1 <= days <= MAX_ALLOWANCE_DAYS:
        raise ClientPlatformError("invalid_command")
    try:
        each = Money.parse(_amount(change["per_payment"]), currency)
        month = Money.parse(_amount(change["per_month"]), currency)
    except MoneyError:
        raise ClientPlatformError("invalid_command") from None
    if each.minor <= 0 or month.minor < each.minor:
        raise ClientPlatformError("invalid_command")
    store.add_allowance(Allowance(payee_host=_host(change["payee_host"]), per_payment=each, per_month=month,
                                  ends_at=time.time() + days * 86400))
    return read_payments()


def pause_allowance(allowance_id: str, paused: bool) -> dict[str, Any]:
    from row_bot.payments import store

    _available()
    if not _has_store() or not store.pause_allowance(allowance_id, paused):
        raise ClientPlatformError("not_found")
    return read_payments()


def delete_allowance(allowance_id: str) -> dict[str, Any]:
    from row_bot.payments import store

    _available()
    if not _has_store() or all(allowance.id != allowance_id for allowance in store.allowances()):
        raise ClientPlatformError("not_found")
    store.remove_allowance(allowance_id)
    return read_payments()


def link_sign_in() -> dict[str, Any]:
    """Start Link's own sign-in: the page to open and the phrase to check there, or why it can't start."""

    from row_bot.payments.link import LinkCli, LinkError

    _available()
    try:
        started = LinkCli().sign_in()
    except LinkError as exc:
        return {"url": "", "phrase": "", "problem": str(exc)[:300]}
    return {"url": started.url, "phrase": started.phrase[:64], "problem": ""}


def link_sign_out() -> dict[str, Any]:
    from row_bot.payments.link import LinkCli, LinkError

    _available()
    try:
        LinkCli().sign_out()
    except LinkError:
        pass  # Shown as it is now: still signed in, or not.
    return read_payments()
