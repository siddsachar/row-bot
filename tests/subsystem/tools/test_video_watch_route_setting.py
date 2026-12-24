"""Row-Bot turns a native way of watching videos on when the person says yes (5.6 W4, D4): ``video_watch_route``
goes through the one settings path, its card says what is sent and the price, and Undo puts Row-Bot's frames back.
Only an offered route whose key is connected can be chosen; Settings › Models offers the same choices."""

from __future__ import annotations

import pytest

from row_bot import self_settings, video_watch_routes

pytestmark = pytest.mark.subsystem


class Vision:
    watch_route = "frames"


@pytest.fixture
def chat(tmp_path, monkeypatch):
    """Astra offered and its key connected; the chat on Ask; every card the person saw, answered yes."""
    import langgraph.types

    from row_bot import agent

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ROW_BOT_ASTRA_VIDEO", "1")
    state = {"vision": Vision(), "key": "sk-test", "cards": []}
    monkeypatch.setattr("row_bot.vision_runtime.get_vision_service", lambda: state["vision"])
    monkeypatch.setattr("row_bot.providers.media.media_api_key", lambda provider: state["key"])
    monkeypatch.setattr(langgraph.types, "interrupt", lambda payload: state["cards"].append(payload) or True)
    token = agent._approval_mode_var.set("approve")
    yield state
    agent._approval_mode_var.reset(token)


def test_a_yes_turns_astra_on_with_what_it_sends_and_costs_and_undo_puts_the_frames_back(chat):
    answer = self_settings.change("video_watch_route", "astra")

    [card] = chat["cards"]
    assert card["change"] == {"label": "Watch videos with", "where": "Settings › Models › Watch videos with",
                              "href": "/settings/models#video-watch",
                              "before": "Row-Bot's frames (on this computer)",
                              "after": "GPT-6.3 Astra (your OpenAI key)", "tier": "preference"}
    assert card["description"].endswith("Sends the stretches it watches, picture and sound, to OpenAI, from about "
                                        "$0.20 a minute with sound; looking closer costs more. Each watch shows its "
                                        "cost.")
    assert chat["vision"].watch_route == "astra"
    assert answer.splitlines()[0] == "Videos are now watched with GPT-6.3 Astra (your OpenAI key)."
    assert self_settings.BY_ID["video_watch_route"].current().canonical == "astra"

    undo = self_settings.parse_undo(answer)
    assert (undo["setting"], undo["value"], undo["now"]) == ("video_watch_route", "frames", "astra")
    assert self_settings.undo(undo["setting"], undo["value"], undo["now"]) == (
        "undone", "Undone: Watch videos with is back to Row-Bot's frames (on this computer).")
    assert chat["vision"].watch_route == "frames"


def test_a_person_who_says_no_keeps_row_bots_frames(chat, monkeypatch):
    import langgraph.types

    monkeypatch.setattr(langgraph.types, "interrupt", lambda payload: False)

    assert self_settings.change("video_watch_route", "astra") == "Watch videos with wasn't changed."
    assert chat["vision"].watch_route == "frames"


def test_a_route_without_its_key_is_refused_before_anyone_is_asked_and_points_at_models(chat):
    chat["key"] = ""

    answer = self_settings.change("video_watch_route", "astra")

    assert answer == ("GPT-6.3 Astra needs your OpenAI key first, which only the person adds: "
                      "[Models](/settings/models?provider=openai). Row-Bot never asks for keys in a chat.")
    assert chat["cards"] == [] and chat["vision"].watch_route == "frames"
    assert [option["value"] for option in video_watch_routes.settings_options() if option["available"]] == ["frames"]


def test_a_route_not_offered_yet_cant_be_chosen_and_settings_shows_no_choice(chat, monkeypatch):
    monkeypatch.delenv("ROW_BOT_ASTRA_VIDEO")

    answer = self_settings.change("video_watch_route", "astra")

    assert answer == "'astra' isn't one of the choices. Use one of: frames."
    assert chat["cards"] == [] and video_watch_routes.settings_options() == []


def test_settings_offers_frames_and_each_connected_route_with_its_cost(chat):
    from row_bot.application.client_models_settings import update_model_surface

    options = video_watch_routes.settings_options()

    assert [(option["value"], option["available"]) for option in options] == [("frames", True), ("astra", True)]
    assert options[1]["hint"] == ("Sends the stretches it watches, picture and sound, to OpenAI, from about $0.20 a "
                                  "minute with sound; looking closer costs more.")
    # The Settings row's own line: what the person must know, short enough for two lines on a phone.
    assert options[1]["summary"] == "From about $0.20 a minute; looking closer costs more."
    chat["key"] = ""
    with pytest.raises(ValueError, match="model_configuration_unavailable"):
        update_model_surface("vision", "watch_route", route="astra", validate=lambda: None)
    assert chat["vision"].watch_route == "frames"
