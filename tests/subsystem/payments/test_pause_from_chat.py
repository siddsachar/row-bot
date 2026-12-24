"""Row-Bot pauses Payments when asked in a chat (row_bot_update_setting 'pause_payments'): the same kill switch as
Settings › Payments' Pause, approved by the chat's level. Resuming stays the person's own: no value resumes, at any
level, and there is no Undo for Row-Bot to call.

Payments and approvals: these stay in the pull-request lane.
"""
from __future__ import annotations

from decimal import Decimal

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


def test_the_pause_is_asked_as_itself(on, level, person):  # noqa: F811
    # "Pause payments?" with a Pause button; declined, it says what Row-Bot hears.
    person["answer"] = False

    assert self_settings.change("pause_payments", "now") == "Payments weren't paused."
    [card] = person["cards"]
    assert card["change"]["after"] == "Pause payments" and card["change"]["before"] == ""
    assert card["change"]["href"] == "/settings/payments"  # Where resuming is the person's own.
    assert card["change"]["action"] == {"verb": "Pause", "doing": "Pausing payments…",
                                        "declined": "Payments weren't paused."}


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


def _update_tool():
    """row_bot_update_setting as a turn binds it."""
    from row_bot.tools.row_bot_status_tool import RowBotStatusTool

    return next(tool for tool in RowBotStatusTool().as_langchain_tools() if tool.name == "row_bot_update_setting")


def _schema(tool) -> str:
    import json

    from row_bot.providers.tool_schema import provider_tool

    return json.dumps(provider_tool(tool), ensure_ascii=False, sort_keys=True)


def test_the_tool_names_the_pause_only_while_payments_are_on(data):
    assert "pause_payments" not in _schema(_update_tool())  # The preview, but the person's switch is off.
    payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP"))
    assert "pause_payments" in _schema(_update_tool())


def test_without_the_preview_the_tool_says_nothing_of_payments(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv(payments.PREVIEW_ENV, raising=False)

    assert "payment" not in _schema(_update_tool()).lower()


@pytest.mark.parametrize("switched_on", [False, True])
def test_the_schema_is_byte_identical_while_nothing_changes(data, switched_on):
    if switched_on:
        payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP"))
    # The provider's prompt cache holds while the offered settings hold.
    assert len({_schema(_update_tool()) for _ in range(3)}) == 1


def test_the_switch_changes_the_next_turns_tools_never_the_running_ones(data, level, person, monkeypatch):  # noqa: F811
    from row_bot.application import client_payments
    from row_bot.channels import registry

    rebuilt = []
    monkeypatch.setattr(registry, "clear_agent_cache_if_loaded", lambda: rebuilt.append(True))
    running = _update_tool()  # A turn already under way with Payments off.
    before = _schema(running)

    client_payments.update_settings({"enabled": True, "monthly_limit": "200", "currency": "GBP"})

    assert rebuilt == [True], "the next turn binds its tools again"
    assert _schema(running) == before and "pause_payments" not in before, "the running turn's tools stay as given"
    assert "pause_payments" in _schema(_update_tool())

    client_payments.update_settings({"monthly_limit": "150"})  # Not the switch: the tools stay.
    assert rebuilt == [True]

    client_payments.update_settings({"enabled": False})
    assert rebuilt == [True, True] and "pause_payments" not in _schema(_update_tool())


@pytest.mark.parametrize("preview", [False, True])
def test_a_call_naming_a_pause_not_offered_is_refused_before_any_card(tmp_path, monkeypatch, level, person,  # noqa: F811
                                                                      preview):
    # From an old transcript or a guessing model, whatever the schema said.
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    if preview:
        monkeypatch.setenv(payments.PREVIEW_ENV, "1")  # The switch is off.
    else:
        monkeypatch.delenv(payments.PREVIEW_ENV, raising=False)
    from row_bot.tools.row_bot_status_tool import _update_setting

    answer = _update_setting("pause_payments", "now")

    assert answer.startswith("Payments are off" if preview else "Payments aren't part of this Row-Bot")
    assert person["cards"] == []


def _found(query: str) -> list[str]:
    """What tool_search finds for *query* among the setting tool and a tool that edits pauses out of videos."""
    from langchain_core.tools import StructuredTool

    from row_bot.capability_search import search_capabilities
    from row_bot.tools.discovery import ExternalToolRecord

    def edit_video(steps: str) -> str:
        """Edit videos: trim, join, speed, captions, tidy (pauses, fillers)."""
        return steps

    records = [ExternalToolRecord.from_tool(_update_tool(), source="core", parent="row_bot_status"),
               ExternalToolRecord.from_tool(StructuredTool.from_function(edit_video), source="core", parent="media")]
    return [document.name for document in search_capabilities([r.search_document() for r in records], query, limit=1)]


def test_a_search_for_pausing_payments_finds_the_setting_while_payments_are_on(on):
    # qwen3.8:27b searched "payments billing subscriptions cancel pause charge" and found only edit_video.
    assert _found("pause my payments") == ["row_bot_update_setting"]
    assert _found("payments billing subscriptions cancel pause charge") == ["row_bot_update_setting"]


def test_without_the_preview_a_search_finds_nothing_of_payments(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv(payments.PREVIEW_ENV, raising=False)

    assert _found("payments") == []


def test_search_follows_the_persons_switch_between_binds(data):
    # ("pause" alone also finds the tool by Voice's "When you pause"; Payments' words are what follow the switch.)
    assert _found("payments") == []  # The preview, the switch off: nothing to pause.
    payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP"))
    assert _found("payments") == ["row_bot_update_setting"]
    payments.save_settings(payments.Settings(enabled=False, monthly_limit=Decimal("200"), currency="GBP"))
    assert _found("payments") == []


def _state_line() -> list[str]:
    from row_bot.self_knowledge import get_dynamic_state

    return [line for line in get_dynamic_state().splitlines() if "Payments" in line]


def test_row_bot_knows_it_has_payments_only_while_the_person_has_them_on(data):
    assert _state_line() == []  # The preview, the switch off.
    payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP"))
    assert _state_line() == ["- Payments (preview): on. Row-Bot's own; pause_payments pauses them, resuming is the "
                             "person's own in Settings › Payments"]
    payments.save_settings(payments.Settings(enabled=True, paused=True, monthly_limit=Decimal("200"), currency="GBP"))
    assert _state_line()[0].startswith("- Payments (preview): paused.")


def test_without_the_preview_payments_cost_the_prompt_nothing(tmp_path, monkeypatch):
    from row_bot.self_knowledge import get_dynamic_state

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv(payments.PREVIEW_ENV, raising=False)
    before = get_dynamic_state()
    # Even a saved switch left on (a build that had the preview) adds not one byte while the preview is off.
    payments.save_settings(payments.Settings(enabled=True, monthly_limit=Decimal("200"), currency="GBP"))

    assert get_dynamic_state() == before and "Payments" not in before
