"""Row-Bot changes its own settings on one path (self system, WP2): checked before anyone is asked,
approved by the chat's approval level, saved by the owner Settings uses, and undoable.

Security behaviour: these stay in the pull-request lane.
"""
from __future__ import annotations

import json
import re

import pytest

from row_bot import approval_review, self_settings
from row_bot.approval_review import ReviewVerdict
from row_bot.tools import approval_gate

pytestmark = pytest.mark.subsystem


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr("row_bot.agent.clear_agent_cache", lambda: None)
    return tmp_path


@pytest.fixture
def level():
    """The chat's approval level for the test (Ask until it says otherwise)."""
    from row_bot import agent

    tokens = []

    def choose(mode: str) -> None:
        tokens.append(agent._approval_mode_var.set(mode))

    choose("approve")
    yield choose
    for token in reversed(tokens):
        agent._approval_mode_var.reset(token)


@pytest.fixture
def person(monkeypatch):
    """The person's answers on cards, and every card they saw."""
    import langgraph.types

    state = {"answer": True, "cards": []}

    def interrupt(payload):
        state["cards"].append(payload)
        return state["answer"]

    monkeypatch.setattr(langgraph.types, "interrupt", interrupt)
    return state


@pytest.fixture
def reviewer(monkeypatch):
    state = {"verdict": ReviewVerdict("approve", "You asked for this."), "seen": []}

    def review(payload, *, risks=(), **_kwargs):
        state["seen"].append((dict(payload), tuple(risks)))
        return state["verdict"]

    monkeypatch.setattr(approval_review, "review", review)
    return state


def _dream(profile) -> dict:
    return json.loads((profile / "dream_config.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(("setting", "value", "why"), [
    ("dream_window", "5-5", "two different hours"),
    ("dream_window", "25-3", "two different hours"),
    ("context_size", "5", "between"),
    ("cloud_context_size", "lots", "whole number"),
    ("name", "   ", "1 to 128 characters"),
    ("log_detail", "loud", "debug, info, warning or error"),
    ("dream_cycle", "maybe", "'on' or 'off'"),
    ("skill_toggle", "no-colon", "skill_name:on"),
    ("tool_toggle", "no-such-tool-anywhere:on", "Unknown tool"),
])
def test_an_invalid_value_is_refused_before_anyone_is_asked(profile, level, person, setting, value, why):
    """G13: the person approved "Set ... to 5 tokens" and only then heard it couldn't be done."""
    answer = self_settings.change(setting, value)

    assert why in answer
    assert person["cards"] == []


def test_an_image_model_must_be_one_row_bot_can_use(profile, level, person, monkeypatch):
    """G14: any text used to be saved as the image model."""
    import row_bot.tools.image_gen_tool as image_gen_tool

    monkeypatch.setattr(image_gen_tool, "get_available_image_models", lambda: {"openai/gpt-image-2": "GPT Image 2"})

    answer = self_settings.change("image_gen_model", "dall-e-9000")

    assert "isn't one of the image models" in answer and "GPT Image 2" in answer
    assert person["cards"] == []


def test_ask_shows_the_change_in_words_with_its_row_then_saves_it_with_its_undo(profile, level, person):
    answer = self_settings.change("dream_window", "2-6")

    [card] = person["cards"]
    assert card["label"] == "Change the Dream Cycle hours"
    assert card["change"] == {"label": "Dream Cycle", "where": "Settings › Memory & documents › Dream Cycle",
                              "href": "/settings/knowledge#dream-cycle", "before": "1:00–5:00",
                              "after": "2:00–6:00", "tier": "preference"}
    assert card["args"] == {"setting": "dream_window", "value": "2-6"}
    assert (_dream(profile)["window_start"], _dream(profile)["window_end"]) == (2, 6)
    assert answer.splitlines()[0] == "Dream cycle window set to 2:00–6:00."
    assert self_settings.parse_undo(answer) == {
        "setting": "dream_window", "value": "1-5", "now": "2-6", "label": "Dream Cycle",
        "where": "Settings › Memory & documents › Dream Cycle", "href": "/settings/knowledge#dream-cycle",
        "before": "1:00–5:00", "after": "2:00–6:00"}


def test_a_change_the_person_declines_is_not_saved(profile, level, person):
    person["answer"] = False

    answer = self_settings.change("dream_window", "2-6")

    assert answer == "Dream Cycle wasn't changed."
    assert not (profile / "dream_config.json").exists()


def test_a_value_it_already_has_asks_nothing(profile, level, person):
    assert self_settings.change("dream_window", "1-5") == "Dream Cycle is already 1:00–5:00."
    assert person["cards"] == []


def test_auto_saves_what_the_reviewer_approves_and_records_why(profile, level, person, reviewer):
    level("auto")

    with approval_gate.collect_decisions() as decisions:
        answer = self_settings.change("dream_cycle", "off")

    assert answer.startswith("Dream cycle disabled.")
    assert person["cards"] == [] and _dream(profile)["enabled"] is False
    assert decisions == ["Approval: approved by the reviewer: You asked for this"]
    [(_payload, risks)] = reviewer["seen"]
    assert risks == ("changes one of the person's Row-Bot settings, which they can undo",)


def test_auto_always_asks_the_person_to_turn_on_a_tool_that_acts_on_this_computer(profile, level, person,
                                                                                    reviewer, monkeypatch):
    from row_bot.tools import registry

    level("auto")
    turned: list[tuple[str, bool]] = []
    monkeypatch.setattr(registry, "is_enabled", lambda name: False)
    monkeypatch.setattr(registry, "set_enabled", lambda name, on: turned.append((name, on)))
    person["answer"] = False

    answer = self_settings.change("tool_toggle", "shell:on")

    [card] = person["cards"]
    assert card["setup"]["kind"] == "tool" and card["change"]["tier"] == "security"
    assert card["review"]["reason"] == "Only you can turn on a tool that acts on this computer."
    assert reviewer["seen"] == [] and turned == []
    assert "chose Not now" in answer


def test_hands_off_saves_without_asking_and_records_it(profile, level, person):
    level("full")

    with approval_gate.collect_decisions() as decisions:
        answer = self_settings.change("log_detail", "warning")

    assert answer.startswith("Log detail set to Warning.")
    assert person["cards"] == [] and decisions == ["Approval: allowed by Hands-off"]
    assert json.loads((profile / "user_config.json").read_text(encoding="utf-8"))["file_log_level"] == "WARNING"


def test_row_bot_turns_notification_details_off_on_the_persons_ok_and_undoes_it(profile, level, person):
    from row_bot.access.push import PushStore

    answer = self_settings.change("notification_details", "off")

    [card] = person["cards"]
    assert card["change"]["where"] == "Settings › Devices & remote access › Show details in notifications"
    assert answer.startswith("Phone notifications now say only")
    assert PushStore(profile).show_details() is False
    undo = json.loads(answer.split(self_settings.UNDO_PREFIX, 1)[1].splitlines()[0])
    assert (undo["setting"], undo["value"]) == ("notification_details", "on")


def test_row_bot_turns_desktop_notifications_off_on_the_persons_ok_and_undoes_it(profile, level, person):
    from row_bot import notifications

    answer = self_settings.change("desktop_notifications", "off")

    [card] = person["cards"]
    assert card["change"] == {"label": "Desktop notifications",
                              "where": "Settings › Preferences › Desktop notifications",
                              "href": "/settings/preferences#desktop_notifications", "before": "On", "after": "Off",
                              "tier": "preference"}
    assert answer.startswith("Desktop notifications are off.")
    assert notifications.desktop_enabled() is False
    undo = self_settings.parse_undo(answer)
    assert self_settings.undo(undo["setting"], undo["value"], undo["now"])[0] == "undone"
    assert notifications.desktop_enabled() is True


def test_create_skills_while_chatting_is_shown_at_its_skills_row_and_undoes(profile, level, person,
                                                                           reload_for_data_dir):
    """Preferences' "Learn new skills" is Settings › Skills › Create skills while chatting (D29, audit #9)."""
    [identity] = reload_for_data_dir(profile, "row_bot.identity")

    answer = self_settings.change("self_improvement", "off")

    [card] = person["cards"]
    assert card["change"] == {"label": "Create skills while chatting",
                              "where": "Settings › Skills › Create skills while chatting",
                              "href": "/settings/skills#identity.self_improvement_enabled", "before": "On",
                              "after": "Off", "tier": "preference"}
    assert answer.startswith("Create skills while chatting is off.")
    assert identity.is_self_improvement_enabled() is False
    undo = self_settings.parse_undo(answer)
    assert self_settings.undo(undo["setting"], undo["value"], undo["now"])[0] == "undone"
    assert identity.is_self_improvement_enabled() is True


def test_block_refuses_on_both_turn_on_paths(profile, level, person, monkeypatch):
    """G22: the setup tool's "Turn on" used to ask the person under Block while the setting tool refused."""
    from row_bot.tools import registry

    level("block")
    monkeypatch.setattr(registry, "is_enabled", lambda name: False)
    monkeypatch.setattr(registry, "set_enabled", lambda name, on: pytest.fail("Block turned a tool on"))

    assert self_settings.change("tool_toggle", "web_search:on").startswith("BLOCKED")
    assert self_settings.turn_on("developer", "Developer tools", "Row-Bot needs Developer tools.") is False
    assert person["cards"] == []


def test_row_bot_never_turns_off_its_own_settings_tool(profile, level, person):
    """G16: with row_bot_status off, Row-Bot could turn nothing back on."""
    answer = self_settings.change("tool_toggle", "row_bot_status:off")

    assert "can't turn off" in answer and "/settings/tools#built-in-tools" in answer
    assert person["cards"] == []


@pytest.mark.parametrize("mode", ["approve", "full"])
def test_computer_use_not_set_up_shows_its_setup_steps_and_nothing_presses_them(profile, level, person, monkeypatch,
                                                                                mode):
    """Even on Hands-off: the card only shows the steps; turning it on and installing are the person's."""
    import row_bot.tools.computer_use_tool  # noqa: F401  (registers the Computer use tool)
    from row_bot.application.conversation_traces import specialize_tool_result
    from row_bot.computer_use import readiness
    from row_bot.tools import registry

    switched = []
    monkeypatch.setattr(registry, "is_enabled", lambda name: False)
    monkeypatch.setattr(registry, "set_enabled", lambda *args: switched.append(args))
    monkeypatch.setattr(readiness, "resolve_cua_executable", lambda: "")
    monkeypatch.setattr(readiness, "install_cua_runtime", lambda **_kwargs: switched.append("install"))
    level(mode)

    answer = self_settings.change("tool_toggle", "computer_use:on")

    card = json.loads(answer)
    assert card["kind"] == "computer_use_setup" and "only they can press them" in card["next"]
    assert person["cards"] == [] and switched == []
    trace = specialize_tool_result({"name": "row_bot_update_setting", "content": answer})
    assert trace is not None and trace.kind == "computer_use_setup"


def _main_model_sheet(monkeypatch, view: dict | None) -> list[dict]:
    """The main model's settings sheet (None: it has none, a cloud model), and every save to it."""
    from row_bot.application import client_local_model_settings as sheet

    saves: list[dict] = []

    def read(model_ref, **_kwargs):
        if view is None:
            raise ValueError("model_configuration_unavailable")
        return view

    monkeypatch.setattr(sheet, "read_local_model_settings", read)
    monkeypatch.setattr(sheet, "save_local_model_settings", lambda model_ref, **kwargs: saves.append(kwargs))
    return saves


def test_the_main_local_models_window_can_go_back_to_auto_by_its_old_name_too(profile, level, person,
                                                                             monkeypatch):
    """G15: only a number was accepted, so Auto was out of reach. U2: the window is the main model's own."""
    saves = _main_model_sheet(monkeypatch, {
        "name": "qwen3:8b", "context": {"editable": True, "chosen": 65_536,
                                        "choices": [{"tokens": 32_768}, {"tokens": 65_536}]},
        "thinking": {"value": "off"}, "reply_limit": {"value": None}})

    answer = self_settings.change("context_size", "auto")

    assert person["cards"][0]["change"]["before"] == "64K tokens"
    assert person["cards"][0]["change"]["after"] == "Automatic"
    assert saves == [{"context": None, "thinking": "off", "reply_limit": None, "validate": saves[0]["validate"]}]
    assert answer.startswith("qwen3:8b now reads Automatic.")
    assert self_settings.parse_undo(answer)["setting"] == "local_model_context"


def test_a_window_the_main_model_cant_take_is_refused_before_anyone_is_asked(profile, level, person, monkeypatch):
    _main_model_sheet(monkeypatch, None)  # a cloud model

    answer = self_settings.change("local_model_context", "65536")

    assert "cloud_reading_limit" in answer and person["cards"] == []


def test_renaming_row_bot_keeps_learn_new_skills_as_the_person_set_it(profile, level, person, reload_for_data_dir):
    """Saving the name used to rewrite the identity without "Learn new skills", turning it back on."""
    [identity] = reload_for_data_dir(profile, "row_bot.identity")
    (profile / "user_config.json").write_text(json.dumps({"identity": {"name": "Row-Bot", "self_improvement": False}}),
                                              encoding="utf-8")

    answer = self_settings.change("name", "Rowan")

    assert answer.splitlines()[0] == "Assistant name changed to: Rowan"
    assert identity.get_assistant_name() == "Rowan"
    assert identity.is_self_improvement_enabled() is False


def test_the_persons_undo_restores_the_old_value(profile, level, person):
    answer = self_settings.change("dream_window", "2-6")
    undo = self_settings.parse_undo(answer)
    person["cards"].clear()

    result = self_settings.undo(undo["setting"], undo["value"], undo["now"])

    assert result == ("undone", "Undone: Dream Cycle is back to 1:00–5:00.")
    assert (_dream(profile)["window_start"], _dream(profile)["window_end"]) == (1, 5)
    assert person["cards"] == []  # The person pressed Undo: nothing to approve.


def test_undo_leaves_a_setting_changed_since_alone(profile, level, person):
    undo = self_settings.parse_undo(self_settings.change("dream_window", "2-6"))
    self_settings.change("dream_window", "3-7")

    result = self_settings.undo(undo["setting"], undo["value"], undo["now"])

    assert result == ("changed_since", "Dream Cycle has changed since, so it wasn't undone. Change it in Settings.")
    assert (_dream(profile)["window_start"], _dream(profile)["window_end"]) == (3, 7)


def test_running_the_dream_cycle_needs_it_on(profile, level, person):
    self_settings.change("dream_cycle", "off")
    person["cards"].clear()

    assert "The Dream Cycle is off" in self_settings.change("run_dream_cycle", "now")
    assert person["cards"] == []


@pytest.mark.parametrize(("setting", "after", "verb", "doing", "declined"), [
    ("run_dream_cycle", "Run the Dream Cycle now", "Run", "Running the Dream Cycle…", "The Dream Cycle didn't run."),
    ("open_logs", "Open Row-Bot's log folder", "Open", "Opening the log folder…", "The log folder wasn't opened."),
])
def test_an_action_is_asked_as_itself_and_says_in_its_words_when_declined(profile, level, person, setting, after,
                                                                         verb, doing, declined):
    person["answer"] = False

    answer = self_settings.change(setting, "now")

    [card] = person["cards"]
    assert card["change"]["before"] == "" and card["change"]["after"] == after
    assert card["change"]["action"] == {"verb": verb, "doing": doing, "declined": declined}
    assert answer == declined  # What the card says is what Row-Bot hears: nothing ran.


def test_a_setting_change_carries_no_action(profile, level, person):
    person["answer"] = False

    self_settings.change("dream_window", "2-6")
    self_settings.change("dream_cycle", "off")

    assert [card["change"].get("action") for card in person["cards"]] == [None, None]


def test_settings_lists_what_row_bot_can_change_and_what_it_never_does(profile):
    text = self_settings.describe()

    assert "- dream_window: Dream Cycle [Memory & documents › Dream Cycle](/settings/knowledge#dream-cycle). Now: 1:00–5:00." in text
    assert "- log_detail: Log detail [System › Log detail](/settings/system#logging.level)." in text
    assert "never changes these" in text and "approval levels" in text and "Learning" in text


# ── Downloads the person asks for (5.5.1): only the person approves them, under every level ──


@pytest.fixture
def voice_missing(monkeypatch):
    """Voice still needs Whisper and Kokoro; running setup only records it."""
    from row_bot.voice import setup as voice_setup

    parts = [voice_setup.Part("whisper", "Whisper small speech model", "about 486 MB", "Hugging Face",
                              "Talk and Dictate"),
             voice_setup.Part("kokoro", "Kokoro voice", "about 337 MB", "GitHub", "spoken replies and Read aloud")]
    state = {"parts": parts, "runs": 0}

    def run():
        state["runs"] += 1
        return ["Whisper small speech model downloaded.", "Kokoro voice downloaded."]

    monkeypatch.setattr(voice_setup, "missing", lambda: list(state["parts"]))
    monkeypatch.setattr(voice_setup, "run", run)
    return state


def test_ask_shows_what_setting_up_voice_downloads_then_downloads_it_without_an_undo(profile, level, person,
                                                                                     voice_missing):
    answer = self_settings.change("voice_setup", "now")

    [card] = person["cards"]
    assert card["label"] == "Set up voice"
    assert card["question"] == ("To set up voice, Row-Bot needs two one-time downloads: a speech model (about 486 MB) "
                                "and a voice (about 337 MB).")
    assert card["approve_verb"] == "Download"
    assert "Whisper small speech model (about 486 MB, from Hugging Face) for Talk and Dictate" in card["description"]
    assert "Kokoro voice (about 337 MB, from GitHub)" in card["description"]
    assert "change" not in card and card["args"] == {"setting": "voice_setup", "value": "now"}
    assert voice_missing["runs"] == 1
    assert answer.startswith("Whisper small speech model downloaded. Kokoro voice downloaded.")
    assert self_settings.parse_undo(answer) is None


@pytest.mark.parametrize("mode", ["auto", "full"])
def test_auto_and_hands_off_still_ask_the_person_before_a_download(profile, level, person, reviewer, voice_missing,
                                                                   mode):
    level(mode)
    person["answer"] = False

    answer = self_settings.change("voice_setup", "now")

    [card] = person["cards"]
    assert card["review"]["reason"] == "Only you can approve a download."
    assert reviewer["seen"] == [] and voice_missing["runs"] == 0
    assert "nothing was downloaded" in answer


def test_block_refuses_a_download_without_asking(profile, level, person, voice_missing):
    level("block")

    answer = self_settings.change("voice_setup", "now")

    assert answer.startswith("BLOCKED") and person["cards"] == [] and voice_missing["runs"] == 0


def test_a_standing_rule_never_approves_a_download():
    from row_bot.tools.approval_gate import ASKED_DOWNLOAD_RISK, _allowance

    assert _allowance({"tool": "row_bot_update_setting"}, "approve", (ASKED_DOWNLOAD_RISK,)) == ""


def test_voice_already_set_up_is_said_without_a_card(profile, level, person, voice_missing):
    voice_missing["parts"] = []

    answer = self_settings.change("voice_setup", "now")

    assert answer.startswith("Voice is already set up") and person["cards"] == []


def test_a_failed_voice_download_is_said_in_words(profile, level, person, voice_missing, monkeypatch):
    from row_bot import disk_space
    from row_bot.voice import setup as voice_setup

    def full():
        raise disk_space.NotEnoughSpace(disk_space.Shortfall(600_000_000, 100_000_000, "C:"))

    monkeypatch.setattr(voice_setup, "run", full)

    answer = self_settings.change("voice_setup", "now")

    assert answer.startswith("Voice couldn't be downloaded: Needs ")
    assert disk_space.TELL_THE_PERSON in answer


def test_row_bots_browser_is_downloaded_on_the_persons_ok(profile, level, person, monkeypatch):
    from row_bot.browser import runtime

    installs = []
    monkeypatch.setattr(runtime, "check_managed_browser_runtime",
                        lambda *a, **k: runtime.BrowserRuntimeReadiness(False, "missing", "Not installed"))
    monkeypatch.setattr(runtime, "install_managed_browser_runtime",
                        lambda *a, **k: installs.append(1) or runtime.BrowserRuntimeInstallResult(True, "ok"))

    answer = self_settings.change("browser_runtime", "now")

    [card] = person["cards"]
    assert card["label"] == "Download Row-Bot's browser" and "cdn.playwright.dev" in card["description"]
    assert installs == [1] and answer.startswith("Row-Bot's browser is installed")


def test_the_browser_already_installed_is_said_without_a_card(profile, level, person, monkeypatch):
    from row_bot.browser import runtime

    monkeypatch.setattr(runtime, "check_managed_browser_runtime",
                        lambda *a, **k: runtime.BrowserRuntimeReadiness(True, "ready", "Ready"))

    answer = self_settings.change("browser_runtime", "now")

    assert answer == "Row-Bot's own browser is already installed." and person["cards"] == []


def test_the_search_model_is_downloaded_on_the_persons_ok(profile, level, person, monkeypatch):
    import row_bot.embedding_config as embedding_config
    import row_bot.embedding_providers as embedding_providers

    downloads = []
    monkeypatch.setattr(embedding_config, "get_embedding_config",
                        lambda: {"provider": "local", "local_model": "mxbai-large-v1"})
    monkeypatch.setattr(embedding_providers, "get_local_embedding_status",
                        lambda **_k: {"state": "missing", "model_key": "mxbai-large-v1",
                                      "label": "Mixedbread Embed Large v1"})
    monkeypatch.setattr(embedding_providers, "download_local_embedding_model",
                        lambda key, **_k: downloads.append(key))

    answer = self_settings.change("search_model", "now")

    [card] = person["cards"]
    assert "about 671 MB" in card["description"]
    assert card["question"] == "To search your documents and memory, Row-Bot needs a one-time 671 MB download."
    assert "Mixedbread Embed Large v1" in card["description"] and card["approve_verb"] == "Download"
    assert downloads == ["mxbai-large-v1"]
    assert answer == "The search model (Mixedbread Embed Large v1) is downloaded."


def test_a_cloud_search_model_has_nothing_to_download(profile, level, person, monkeypatch):
    import row_bot.embedding_config as embedding_config

    monkeypatch.setattr(embedding_config, "get_embedding_config", lambda: {"provider": "cloud"})

    answer = self_settings.change("search_model", "now")

    assert "nothing to download" in answer and person["cards"] == []


@pytest.mark.parametrize("key", ["qwen3-0.6b", "nomic-v1.5", "mxbai-large-v1"])
def test_every_search_model_card_says_how_big_the_download_is(profile, level, person, monkeypatch, key):
    import row_bot.embedding_config as embedding_config
    import row_bot.embedding_providers as embedding_providers

    label = embedding_config.LOCAL_MODELS[key]["label"]
    monkeypatch.setattr(embedding_config, "get_embedding_config", lambda: {"provider": "local", "local_model": key})
    monkeypatch.setattr(embedding_providers, "get_local_embedding_status",
                        lambda **_k: {"state": "missing", "model_key": key, "label": label})
    person["answer"] = False

    self_settings.change("search_model", "now")

    [card] = person["cards"]
    assert re.search(r"a one-time [0-9.]+ (MB|GB) download\.$", card["question"])


# ── Choices Row-Bot can change for the person (5.5.1): voice, Learning, the window, updates ──


def _voice_runtime(profile) -> dict:
    return json.loads((profile / "voice_runtime_settings.json").read_text(encoding="utf-8"))


def test_the_read_aloud_voice_is_named_as_the_person_says_it_and_undone(profile, level, person):
    answer = self_settings.change("read_aloud_voice", "Bella")

    [card] = person["cards"]
    assert card["change"]["before"] == "Heart (American Female)"
    assert card["change"]["after"] == "Bella (American Female)"
    assert answer.startswith("Read aloud is now Bella (American Female).")
    undo = self_settings.parse_undo(answer)
    assert (undo["setting"], undo["value"]) == ("read_aloud_voice", "af_heart")


@pytest.mark.parametrize(("setting", "value", "why"), [
    ("read_aloud_speed", "3", "0.5 to 2"),
    ("read_aloud_voice", "Gandalf", "isn't one of the choices"),
    ("speech_language", "Klingon", "isn't one of the choices"),
    ("learning", "on", "only pause Learning or turn it off"),
    ("update_channel", "nightly", "isn't one of the choices"),
])
def test_a_choice_that_isnt_offered_is_refused_before_anyone_is_asked(profile, level, person, setting, value, why):
    assert why in self_settings.change(setting, value)
    assert person["cards"] == []


def test_talk_never_switches_to_a_cloud_service_whose_key_is_missing(profile, level, person, monkeypatch):
    from row_bot.voice import cloud_speech

    monkeypatch.setattr(cloud_speech, "key_saved", lambda option: False)
    listen = cloud_speech.LISTEN_OPTIONS[0]

    answer = self_settings.change("talk_with", listen.id)

    assert "needs its key first, which only the person adds" in answer and person["cards"] == []


def test_talk_and_the_pause_are_saved_where_voice_reads_them(profile, level, person):
    self_settings.change("when_you_pause", "Answer quickly")
    self_settings.change("speech_language", "French")
    self_settings.change("read_aloud_speed", "1.5")
    self_settings.change("push_to_talk", "on")

    saved = _voice_runtime(profile)
    assert (saved["turn_eagerness"], saved["speech_language"], saved["push_to_talk"]) == ("eager", "fr", True)
    assert len(person["cards"]) == 4


def test_row_bot_pauses_learning_but_never_resumes_it(profile, level, person):
    from row_bot import learning

    answer = self_settings.change("learning", "pause")

    [card] = person["cards"]
    assert card["label"] == "Pause Learning" and card["change"]["href"] == "/settings/learning"
    assert answer.startswith("Learning is paused")
    assert learning.read_settings(profile).paused is True
    assert "already paused" in self_settings.change("learning", "pause")
    undo = self_settings.parse_undo(answer)
    # Its Undo resumes it, which Row-Bot never does itself: the person's button only.
    assert self_settings.undo(undo["setting"], undo["value"], undo["now"])[0] == "unavailable"


def test_the_settings_table_never_turns_learning_on_for_row_bot(profile):
    from row_bot.application.settings_commands import SettingsCommandError, apply_settings_change

    for field, value in (("enabled", True), ("paused", False), ("sources.past_chats", True)):
        with pytest.raises(SettingsCommandError):
            apply_settings_change("learning", field, value)


def test_the_window_and_the_update_channel_are_preferences(profile, level, person):
    assert self_settings.change("window_mode", "your browser").startswith("Open Row-Bot in is now Your browser.")
    assert self_settings.change("update_channel", "beta").startswith("Update channel is now Beta.")
    assert [card["change"]["where"] for card in person["cards"]] == [
        "Settings › Preferences › Open Row-Bot in", "Settings › Updates › Update channel"]


def test_open_logs_opens_the_folder_on_the_persons_ok(profile, level, person, monkeypatch):
    from row_bot.application import settings_commands

    opened = []
    monkeypatch.setattr(settings_commands, "_run_system_action", opened.append)

    answer = self_settings.change("open_logs", "now")

    assert opened == ["logging.open"] and answer == "Opened Row-Bot's log folder."
    assert person["cards"][0]["change"]["tier"] == "repair"


def test_memory_is_turned_off_from_its_own_page(profile, level, person, monkeypatch):
    from row_bot.tools import registry

    monkeypatch.setattr(registry, "is_enabled", lambda name: True)
    monkeypatch.setattr(registry, "set_enabled", lambda name, on: None)

    self_settings.change("tool_toggle", "memory:off")

    [card] = person["cards"]
    assert card["change"]["where"] == "Settings › Memory & documents" and card["change"]["href"] == "/settings/knowledge"


def test_turning_memory_off_says_what_that_means_on_its_card(profile, level, person, monkeypatch):
    from row_bot.tools import registry

    monkeypatch.setattr(registry, "is_enabled", lambda name: True)
    monkeypatch.setattr(registry, "set_enabled", lambda name, on: None)
    person["answer"] = False

    self_settings.change("tool_toggle", "memory:off")

    [card] = person["cards"]
    assert card["description"] == ("Memory: On → Off. Row-Bot stops recalling memories and saving new ones; "
                                   "what it remembers now is kept. What you say while it's off is never read for "
                                   "memories later.")


def test_dark_mode_from_a_chat_is_saved_and_every_open_window_reads_it_again(profile, level, person):
    from row_bot import appearance
    from row_bot.application.live_updates import live_updates

    appearance.save({"version": 1, "appearance": "light", "accent": "teal", "density": "compact",
                     "reduce_transparency": True})
    heard = live_updates.frame()["topics"]["appearance"]

    answer = self_settings.change("appearance", "dark")

    assert person["cards"][0]["change"]["before"] == "Light"
    assert person["cards"][0]["change"]["after"] == "Dark"
    assert answer.splitlines()[0] == "Light or dark is now Dark in every open Row-Bot window."
    assert appearance.load() == {"version": 1, "appearance": "dark", "accent": "teal", "density": "compact",
                                 "reduce_transparency": True}
    assert live_updates.frame()["topics"]["appearance"] == heard + 1
    undo = self_settings.parse_undo(answer)
    assert (undo["setting"], undo["value"]) == ("appearance", "light")


def test_the_look_starts_from_the_default_when_none_was_saved_and_takes_its_words(profile, level, person):
    from row_bot import appearance

    self_settings.change("accent", "Violet")
    self_settings.change("reduce_transparency", "on")

    assert person["cards"][0]["change"]["before"] == "Blue"
    assert appearance.load() == {"version": 1, "appearance": "system", "accent": "violet", "density": "comfortable",
                                 "reduce_transparency": True}


def test_a_look_row_bot_doesnt_have_is_refused_before_anyone_is_asked(profile, level, person):
    from row_bot import appearance

    answer = self_settings.change("accent", "pink")

    assert "Blue, Teal, Violet, Amber" in answer
    assert person["cards"] == [] and appearance.load() is None


def test_a_declined_look_stays_as_it_was(profile, level, person):
    from row_bot import appearance

    person["answer"] = False

    self_settings.change("density", "compact")

    assert appearance.load() is None


def test_connect_a_provider_shows_a_card_and_asks_nothing(profile, level, person, monkeypatch):
    """The key or sign-in never passes through the chat: the card opens the provider's sheet in Models."""
    monkeypatch.setattr("row_bot.providers.runtime.provider_status", lambda _provider_id, **_how: {"configured": False})

    answer = json.loads(self_settings.change("connect_provider", "OpenAI API"))

    assert (answer["kind"], answer["provider"], answer["label"]) == ("connect_provider", "openai", "OpenAI API")
    assert "never see" in answer["next"] and person["cards"] == []
    assert answer["next"].endswith("their next message says when it is.")  # The card has no Continue.


def test_a_provider_already_connected_is_said_without_a_card(profile, level, person, monkeypatch):
    monkeypatch.setattr("row_bot.providers.runtime.provider_status", lambda _provider_id, **_how: {"configured": True})

    answer = self_settings.change("connect_provider", "anthropic")

    assert answer.startswith("Anthropic API is already connected") and person["cards"] == []


def test_the_providers_status_says_how_to_connect_one_thats_not_set(profile, monkeypatch):
    """Asked about providers, Row-Bot learns that a Connect card connects one, with each unset id (5.5.1 S2)."""
    from row_bot.providers.status import summarize_providers

    for owner in ("row_bot.providers.status", "row_bot.providers.runtime"):
        monkeypatch.setattr(f"{owner}.provider_status",
                            lambda provider_id, **_how: {"configured": provider_id == "openai"})

    footer = summarize_providers().splitlines()[-1]

    assert "row_bot_update_setting connect_provider" in footer and "Connect card" in footer
    ids = footer.rsplit(": ", 1)[1].rstrip(".").split(", ")
    assert {"openrouter", "xai"} <= set(ids) and "openai" not in ids
    for provider_id in ("openrouter", "xai"):  # Each id it names is one connect_provider takes.
        assert json.loads(self_settings.change("connect_provider", provider_id))["provider"] == provider_id

def test_a_provider_row_bot_doesnt_know_is_refused(profile, level, person):
    answer = self_settings.change("connect_provider", "acme-llm")

    assert answer.startswith("'acme-llm' isn't a provider Row-Bot knows") and "openai" in answer


@pytest.fixture
def local_models(monkeypatch):
    """Run on this computer, with two models and the build not yet downloaded; starting records it."""
    from row_bot.application import client_local_runtime

    def row(model_id, name, fit, installed=False):
        return {"id": model_id, "name": name, "model_ref": f"model:llamacpp:{model_id}", "fit": fit,
                "installed": installed, "download_bytes": 6_000_000_000}

    state = {"view": {"state": "not_installed", "recommended": "qwen-9b", "build_installed": False,
                      "failure": None, "models": [row("qwen-9b", "Qwen3.5 9B", "gpu"),
                                                  row("qwen-27b", "Qwen3.8 27B", "too_big")]},
             "started": []}

    def install(model_id, download_bytes):
        state["started"].append((model_id, download_bytes))
        return {**state["view"], "state": "downloading"}

    monkeypatch.setattr(client_local_runtime, "snapshot", lambda: state["view"])
    monkeypatch.setattr(client_local_runtime, "install_model", install)
    return state


def test_a_model_to_run_here_is_downloaded_in_the_background_on_the_persons_ok(profile, level, person, local_models):
    answer = self_settings.change("local_model", "recommended")

    [card] = person["cards"]
    assert card["label"] == "Download Qwen3.5 9B"
    assert card["question"] == "To run Qwen3.5 9B on this computer, Row-Bot needs a one-time 6.0 GB download."
    assert "Hugging Face" in card["description"] and "GitHub" in card["description"]
    assert local_models["started"] == [("qwen-9b", 6_000_000_000)]
    assert "downloading in the background" in answer and "default_model model:llamacpp:qwen-9b" in answer
    assert self_settings.parse_undo(answer) is None


def test_hands_off_still_asks_the_person_before_a_model_download(profile, level, person, local_models):
    level("full")

    self_settings.change("local_model", "Qwen3.5 9B")

    assert len(person["cards"]) == 1 and local_models["started"] == [("qwen-9b", 6_000_000_000)]


@pytest.mark.parametrize(("value", "words"), [("Qwen3.8 27B", "doesn't fit this computer's memory"),
                                               ("llama 70b", "Use one of: Qwen3.5 9B, Qwen3.8 27B")])
def test_a_model_that_cant_run_here_is_refused_before_anyone_is_asked(profile, level, person, local_models,
                                                                      value, words):
    answer = self_settings.change("local_model", value)

    assert words in answer and person["cards"] == [] and local_models["started"] == []


def test_a_declined_model_download_downloads_nothing(profile, level, person, local_models):
    person["answer"] = False

    self_settings.change("local_model", "recommended")

    assert local_models["started"] == []


def test_a_model_download_without_room_says_so_and_how_to_make_room(profile, level, person, local_models,
                                                                    monkeypatch):
    from row_bot.application import client_local_runtime

    monkeypatch.setattr(client_local_runtime, "install_model", lambda *_how: {
        **local_models["view"], "state": "failed", "failure": {"reason": "out_of_disk"}})

    answer = self_settings.change("local_model", "recommended")

    assert "there isn't enough free space" in answer and "Settings › Storage" in answer


@pytest.fixture
def speech_models(monkeypatch):
    """Faster speech models for Talk, none downloaded yet; starting records it."""
    from row_bot.application import client_speech_models

    def row(model_id, name, installed=False):
        return {"id": model_id, "name": name, "installed": installed, "download_bytes": 250_000_000,
                "source": "Hugging Face", "licence": "MIT"}

    state = {"view": {"state": "not_installed", "recommended": "moonshine-base-en", "failure": None,
                      "models": [row("moonshine-base-en", "Moonshine Base"),
                                 row("nemotron-streaming-en", "Nemotron Streaming", installed=True)]},
             "started": []}

    def install(model_id, download_bytes):
        state["started"].append((model_id, download_bytes))
        return {**state["view"], "state": "downloading"}

    monkeypatch.setattr(client_speech_models, "snapshot", lambda: state["view"])
    monkeypatch.setattr(client_speech_models, "install", install)
    return state


def test_talks_speech_model_is_downloaded_in_the_background_on_the_persons_ok(profile, level, person,
                                                                              speech_models):
    level("full")

    answer = self_settings.change("speech_model", "recommended")

    [card] = person["cards"]  # Hands-off still asks: only the person approves a download.
    assert card["question"] == "To use Moonshine Base for Talk, Row-Bot needs a one-time 250 MB download."
    assert "Hugging Face" in card["description"] and "MIT" in card["description"]
    assert speech_models["started"] == [("moonshine-base-en", 250_000_000)]
    assert "Talk listens with it" in answer and self_settings.parse_undo(answer) is None


@pytest.mark.parametrize(("value", "words"), [("Nemotron Streaming", "already downloaded"),
                                               ("whisper", "Use 'recommended' or one of")])
def test_a_speech_model_already_here_or_unknown_is_said_before_anyone_is_asked(profile, level, person,
                                                                               speech_models, value, words):
    answer = self_settings.change("speech_model", value)

    assert words in answer and person["cards"] == [] and speech_models["started"] == []


def test_a_declined_speech_model_download_downloads_nothing(profile, level, person, speech_models):
    person["answer"] = False

    self_settings.change("speech_model", "recommended")

    assert speech_models["started"] == []
