"""Row-Bot changes Live voice's OpenAI Realtime voice and model when asked in a chat (row_bot_update_setting
'realtime_voice' and 'realtime_model'): the same rows as Settings › Voice › Live voice, approved by the chat's level,
with an Undo. Nothing here reaches OpenAI.
"""
from __future__ import annotations

import pytest

from row_bot import self_settings
from row_bot.voice.openai_realtime import DEFAULT_REALTIME_MODEL, DEFAULT_REALTIME_VOICE
from row_bot.voice.runtime import load_voice_runtime_settings
from tests.subsystem.tools.test_row_bot_update_setting import _voice_runtime, level, person, profile  # noqa: F401

pytestmark = pytest.mark.subsystem


def _undo(answer: str) -> tuple[str, str]:
    found = self_settings.parse_undo(answer)
    assert found is not None, answer
    return self_settings.undo(found["setting"], found["value"], found["now"])


def test_the_realtime_voice_is_named_as_the_person_says_it_and_undone(profile, level, person):  # noqa: F811
    answer = self_settings.change("realtime_voice", "cedar")

    [card] = person["cards"]
    assert card["label"] == "Change Realtime voice" and card["change"]["label"] == "Realtime voice"
    assert card["change"]["where"] == "Settings › Voice › Live voice"
    assert card["change"]["href"] == "/settings/voice#live-voice"
    assert (card["change"]["before"], card["change"]["after"]) == ("Marin", "Cedar")
    assert answer.startswith("Realtime voice is now Cedar. It's used the next time Live voice starts")
    assert load_voice_runtime_settings().realtime_voice == "cedar"

    assert _undo(answer)[0] == "undone"
    assert load_voice_runtime_settings().realtime_voice == DEFAULT_REALTIME_VOICE


def test_the_realtime_model_takes_a_gpt_realtime_name_and_is_undone(profile, level, person):  # noqa: F811
    answer = self_settings.change("realtime_model", "gpt-realtime-mini")

    [card] = person["cards"]
    assert (card["change"]["before"], card["change"]["after"]) == (DEFAULT_REALTIME_MODEL, "gpt-realtime-mini")
    assert answer.startswith("Realtime model is now gpt-realtime-mini.")
    assert _voice_runtime(profile)["realtime_model"] == "gpt-realtime-mini"

    assert _undo(answer)[0] == "undone"
    assert load_voice_runtime_settings().realtime_model == DEFAULT_REALTIME_MODEL


def test_default_puts_the_realtime_model_back(profile, level, person):  # noqa: F811
    self_settings.change("realtime_model", "gpt-realtime-mini")

    answer = self_settings.change("realtime_model", "default")

    assert answer.startswith(f"Realtime model is now {DEFAULT_REALTIME_MODEL}.")


@pytest.mark.parametrize(("setting", "value", "why"), [
    ("realtime_voice", "Morgan Freeman", "isn't one of OpenAI Realtime's voices"),
    ("realtime_model", "gpt-5", "isn't a gpt-realtime model"),
    ("realtime_model", "gpt-realtime; rm -rf /", "isn't a gpt-realtime model"),
    ("realtime_model", "gpt-realtime-" + "x" * 200, "isn't a gpt-realtime model"),
])
def test_what_settings_would_refuse_is_refused_before_any_card(profile, level, person, setting, value, why):  # noqa: F811
    assert why in self_settings.change(setting, value)
    assert person["cards"] == []


def test_the_same_voice_is_said_without_a_card(profile, level, person):  # noqa: F811
    assert self_settings.change("realtime_voice", "Marin") == "Realtime voice is already Marin."
    assert person["cards"] == []


def test_hands_off_changes_it_without_a_card(profile, level, person):  # noqa: F811
    level("full")

    self_settings.change("realtime_voice", "Sage")

    assert person["cards"] == [] and load_voice_runtime_settings().realtime_voice == "sage"


def test_a_declined_change_saves_nothing(profile, level, person):  # noqa: F811
    person["answer"] = False

    assert self_settings.change("realtime_model", "gpt-realtime-mini") == "Realtime model wasn't changed."
    assert load_voice_runtime_settings().realtime_model == DEFAULT_REALTIME_MODEL
