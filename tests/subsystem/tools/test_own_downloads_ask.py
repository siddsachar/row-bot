"""Whatever Row-Bot downloads or installs for itself on the way is the person's to approve under Auto (the owner's
"Always ask", 29 Dec 2026): its reviewer never answers that card. Hands-off runs it, Block refuses it.

Each case starts at the function a chat's tool calls. Approval tests: they stay in the pull request lane.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from row_bot import ffmpeg_runtime, python_runtime, tts
from row_bot.tools import approval_gate, browser_tool, computer_use_tool, sound_tool, updater_tool
from row_bot.tools import video_editing_tool, video_project_tool

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

WHEEL = SimpleNamespace(platform="Windows", size=30_000_000, licence="GPL version 3 or later", ffmpeg_version="7.1")


@pytest.fixture
def gate(monkeypatch):
    """The level, and who was asked: nothing is really downloaded, only noted."""
    state = SimpleNamespace(mode="auto", asked=[], done=[], answer=False)

    def note(what, result=None):
        return lambda *_args, **_kwargs: state.done.append(what) or result

    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: state.mode)
    monkeypatch.setattr(approval_gate, "_interrupt", lambda card: state.asked.append(card) or state.answer)
    monkeypatch.setattr("row_bot.approval_review.review", lambda *_a, **_k: pytest.fail("the reviewer was asked"))

    monkeypatch.setattr(python_runtime, "on_path", lambda _path: None)
    monkeypatch.setattr(python_runtime, "installed", lambda: None)
    monkeypatch.setattr(python_runtime, "install", note("python", {"version": "3.13", "executable": "python"}))
    monkeypatch.setattr(ffmpeg_runtime, "find", lambda: None)
    monkeypatch.setattr(ffmpeg_runtime, "current_wheel", lambda: WHEEL)
    monkeypatch.setattr(ffmpeg_runtime, "install", note("ffmpeg", SimpleNamespace(folder="", source="row_bot")))
    monkeypatch.setattr(tts.TTSService, "is_installed", lambda _self: False)
    monkeypatch.setattr(tts.TTSService, "download_model", note("voice"))
    whisper = SimpleNamespace(whisper_model_available=lambda: False, whisper_size="small",
                              install_whisper_model=note("whisper"))
    monkeypatch.setattr("row_bot.voice.get_voice_service", lambda: whisper)
    monkeypatch.setattr("row_bot.browser.runtime.install_managed_browser_runtime",
                        note("browser", SimpleNamespace(ok=True, message="")))
    info = SimpleNamespace(version="9.9.9", html_url="https://github.com/x/releases/9.9.9", asset_size=400_000_000)
    engine = SimpleNamespace(apply=note("restart"), status=lambda: SimpleNamespace(phase="downloading"))
    state.ready = ""
    monkeypatch.setattr("row_bot.updater.is_dev_install", lambda: False)
    monkeypatch.setattr("row_bot.updater.get_engine", lambda: engine)
    monkeypatch.setattr("row_bot.updater.ready_update", lambda: state.ready)
    monkeypatch.setattr("row_bot.updater.get_update_state", lambda: SimpleNamespace(available=info))
    monkeypatch.setattr("row_bot.updater.start_background_update", note("update", True))
    monkeypatch.setattr(updater_tool, "external_mode", lambda: False)
    return state


# What a chat calls, what is then downloaded, and what the card must say: from where and how big.
OWN = {
    "python": (lambda: python_runtime.ensure("run_command", ""), "python", ("GitHub", " MB", "This happens once.")),
    "ffmpeg for a command": (lambda: ffmpeg_runtime.ensure("command", "run_command"), "ffmpeg",
                             ("PyPI", " MB", "This happens once.")),
    "ffmpeg for an edit": (lambda: video_editing_tool.ffmpeg_consent("edit", "edit_video"), None,
                           ("PyPI", " MB", "This happens once.")),
    "ffmpeg and a voice": (video_project_tool._both_downloads_consent, "voice",
                           ("PyPI", tts.VOICE_DOWNLOAD_HOST, " MB", "This happens once.")),
    "a browser": (browser_tool._own_browser_consent, "browser", (" MB", "This happens once.")),
    "a voice": (lambda: sound_tool.voice_consent("speak", "To speak"), "voice",
                (tts.VOICE_DOWNLOAD_HOST, " MB", "This happens once.")),
    "a speech model": (lambda: sound_tool.speech_model_consent("transcribe"), "whisper",
                       ("Hugging Face", " MB", "This happens once.")),
    "an update": (updater_tool._install_update, "update",
                  ("github.com", "400 MB", "This happens once for each new version.")),
}


@pytest.mark.parametrize("what", OWN)
def test_auto_asks_the_person_what_from_where_and_how_big(gate, what):
    start, downloaded, said = OWN[what]

    start()
    [card] = gate.asked
    assert all(words in card["description"] for words in said), card["description"]
    assert card["review"]["reason"] == "Only you can decide what Row-Bot downloads for itself."
    assert gate.done == [], "a no downloads nothing"

    gate.answer = True
    start()
    assert gate.done == ([downloaded] if downloaded else [])


@pytest.mark.parametrize("what", OWN)
def test_hands_off_downloads_it_without_asking_and_block_refuses(gate, what):
    start, downloaded, _said = OWN[what]

    gate.mode = "block"
    start()
    assert gate.asked == [] and gate.done == []
    gate.mode = "full"
    start()
    assert gate.asked == [] and gate.done == ([downloaded] if downloaded else [])


def test_a_run_waits_on_the_card_and_downloads_once_after_the_yes(gate, monkeypatch):
    """A workflow's or a helper's turn stops at the card, as at any the person alone answers: nobody there, no download."""
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, MessagesState, StateGraph
    from langgraph.types import Command, interrupt

    monkeypatch.setattr(approval_gate, "_interrupt", interrupt)
    builder = StateGraph(MessagesState)
    builder.add_node("tool", lambda _state: python_runtime.ensure("run_command", "") and {"messages": []})
    builder.add_edge(START, "tool")
    builder.add_edge("tool", END)
    graph = builder.compile(checkpointer=InMemorySaver())
    config = {"configurable": {"thread_id": "a-run"}}

    graph.invoke({"messages": []}, config)
    [waiting] = [item.value for task in graph.get_state(config).tasks for item in task.interrupts]
    assert waiting["label"] == "Install Python" and gate.done == []

    graph.invoke(Command(resume=True), config)
    assert gate.done == ["python"]


def test_auto_asks_the_person_before_it_restarts_into_an_update(gate):
    gate.ready = "9.9.9"

    assert "cancelled" in updater_tool._install_update()
    assert gate.asked[0]["label"] == "Restart Row-Bot to install v9.9.9" and gate.done == []


def test_auto_asks_the_person_when_recording_the_screen_downloads_ffmpeg_first(gate, monkeypatch):
    monkeypatch.setattr(computer_use_tool.platform, "system", lambda: "Windows")
    risks = ffmpeg_runtime.consent_risks(WHEEL)

    assert approval_gate.OWN_DOWNLOAD_RISK in risks
    refusal, _line = approval_gate.approval_check({"tool": "computer_record", "label": "Record the screen"},
                                                  risks=("records the whole screen", *risks))
    assert refusal and len(gate.asked) == 1


def test_no_earlier_allowance_covers_it():
    """"Allow in this chat" was for the person's commands, not for what Row-Bot fetches for itself."""
    for mode in ("approve", "auto"):
        assert approval_gate._allowance({"tool": "run_command"}, mode, (approval_gate.OWN_DOWNLOAD_RISK,)) == ""
