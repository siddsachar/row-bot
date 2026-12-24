"""Row-Bot pauses Payments when asked in a chat (row_bot_update_setting 'pause_payments'): the same kill switch as
Settings › Payments' Pause, approved by the chat's level. Resuming stays the person's own: no value resumes, at any
level, and there is no Undo for Row-Bot to call.

Payments and approvals: these stay in the pull-request lane.
"""
from __future__ import annotations

import pytest

import row_bot.payments as payments
from row_bot import self_settings
from row_bot.payments import store
from row_bot.payments.model import Money, Payee, Payment
from row_bot.tools import approval_gate
from tests.subsystem.tools.test_row_bot_update_setting import level, person  # noqa: F401

pytestmark = pytest.mark.subsystem


@pytest.fixture(autouse=True)
def _no_agent_cache(monkeypatch):
    monkeypatch.setattr("row_bot.agent.clear_agent_cache", lambda: None)


def _waiting() -> Payment:
    return store.quote(Payment(payee=Payee("shop.example"), total=Money.parse("35.99", "GBP"), way="website",
                               origin="person"))


def test_pausing_from_a_chat_stops_what_is_waiting_and_offers_no_undo(on, level, person):  # noqa: F811
    waiting = _waiting()

    answer = self_settings.change("pause_payments", "now")

    [card] = person["cards"]
    assert card["label"] == "Pause payments"
    assert answer.startswith("Payments are paused: nothing pays")
    assert "Only the person resumes them" in answer and "/settings/payments" in answer
    assert self_settings.UNDO_PREFIX not in answer, "resuming is the person's: there's nothing for Row-Bot to undo"
    assert payments.is_paused() and payments.is_enabled() is False
    assert store.get(waiting.id).status == "cancelled"


@pytest.mark.parametrize("mode", ["approve", "auto", "full"])
@pytest.mark.parametrize("value", ["off", "resume", "unpause"])
def test_row_bot_never_resumes_payments_at_any_level(on, level, person, monkeypatch, mode, value):  # noqa: F811
    from row_bot import approval_review
    from row_bot.approval_review import ReviewVerdict

    monkeypatch.setattr(approval_review, "review", lambda *_a, **_k: ReviewVerdict("approve", "Asked for."))
    payments.set_paused(True)
    level(mode)

    with approval_gate.collect_decisions() as decisions:
        answer = self_settings.change("pause_payments", value)

    assert answer.startswith("Only the person resumes payments")
    assert person["cards"] == [] and decisions == []
    assert payments.is_paused()


def test_the_persons_undo_has_nothing_to_put_back(on, level, person):  # noqa: F811
    self_settings.change("pause_payments", "now")

    status, _words = self_settings.undo("pause_payments", "off", "paused")

    assert status != "undone" and payments.is_paused()


def test_hands_off_pauses_without_asking(on, level, person):  # noqa: F811
    level("full")

    with approval_gate.collect_decisions() as decisions:
        answer = self_settings.change("pause_payments", "now")

    assert answer.startswith("Payments are paused") and person["cards"] == []
    assert decisions == ["Approval: allowed by Hands-off"] and payments.is_paused()


def test_a_declined_pause_leaves_payments_as_they_were(on, level, person):  # noqa: F811
    waiting = _waiting()
    person["answer"] = False

    assert self_settings.change("pause_payments", "now") == "Payments weren't paused."
    assert not payments.is_paused() and store.get(waiting.id).status == "quoted"


def test_already_paused_or_off_is_said_before_anyone_is_asked(data, level, person):  # noqa: F811
    assert self_settings.change("pause_payments", "now").startswith("Payments are off")
    payments.save_settings(payments.Settings(enabled=True, paused=True))
    assert self_settings.change("pause_payments", "now").startswith("Payments are already paused.")
    assert person["cards"] == []


def test_without_the_preview_row_bot_neither_offers_nor_pauses_payments(tmp_path, monkeypatch, level, person):  # noqa: F811
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv(payments.PREVIEW_ENV, raising=False)

    assert "pause_payments" not in self_settings.describe()
    assert self_settings.change("pause_payments", "now").startswith("Payments aren't part of this Row-Bot")
    assert person["cards"] == [] and not (tmp_path / "payments_config.json").exists()


def test_with_the_preview_row_bot_offers_the_pause_and_says_resuming_is_the_persons(on):
    line = next(line for line in self_settings.describe().splitlines() if line.startswith("- pause_payments"))
    assert "resuming is the person's own" in line
