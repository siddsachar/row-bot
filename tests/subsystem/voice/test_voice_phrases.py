"""Say to run phrases: how a phrase is heard, which words Talk keeps for itself, and one owner per phrase.

Isolated tasks.db and skills library; no audio, model or network.
"""
from __future__ import annotations

import json

import pytest

from row_bot.voice import phrases
from tests.subsystem.skills.test_client_skill_commands import execute, library, prepare  # noqa: F401

pytestmark = pytest.mark.subsystem


def _workflow(tasks, name: str, *said: str) -> str:
    return tasks.create_task(name, prompts=["Brief me."], channels=[], say_to_run=list(said),
                             apply_default_skills=False)


def _preference(skills, preference: str, value, name: str = "sample"):
    revision = skills.read_client_skills()["revision"]
    command, review = prepare("skill.preference", {"revision": revision, "name": name,
                                                   "preference": preference, "value": value})
    return execute(command, review)


def _skill_phrases(skills, value: list[str], name: str = "sample"):
    return _preference(skills, "say_to_run", value, name)


@pytest.mark.parametrize("said, key", [
    ("Morning brief", ("morning", "brief")),
    ("Hey Row-Bot, morning brief, please!", ("morning", "brief")),
    ("MORNING   BRIEF.", ("morning", "brief")),
    ("Guten Morgen, Übersicht", ("guten", "morgen", "übersicht")),
    ("朝のまとめ", ("朝のまとめ",)),
    ("don’t forget", ("don't", "forget")),
])
def test_a_phrase_is_its_words_casefolded_without_filler(said, key):
    assert phrases.words(said) == key


@pytest.mark.parametrize("saved, said", [
    ("morning brief", "Morning briefs."),
    ("daily news", "Daily new"),
    ("start meeting notes", "start meeting note"),
])
def test_a_plural_s_on_the_last_word_still_matches_either_way(saved, said, library):  # noqa: F811
    from row_bot import tasks

    task_id = _workflow(tasks, "Brief", saved)
    assert phrases.match(said).item_id == task_id
    assert phrases.match(saved).item_id == task_id


@pytest.mark.parametrize("said", ["Morning breeze", "Mornings brief", "Morning brief s", "Morning briefing"])
def test_only_the_last_words_plural_is_loosened(said, library):  # noqa: F811
    from row_bot import tasks

    _workflow(tasks, "Morning brief", "morning brief")
    assert phrases.match(said) is None


@pytest.mark.parametrize("said, code", [
    ("End voice", "say_to_run_end_voice"),
    ("End voices", "say_to_run_end_voice"),
    ("Statu", "say_to_run_run_control"),
    ("Goodbye", "say_to_run_end_voice"),
    ("Go ahead", "say_to_run_answer"),
    ("Yes please", "say_to_run_answer"),
    ("Never mind", "say_to_run_answer"),
    ("Stop", "say_to_run_run_control"),
    ("Stop the music", "say_to_run_run_control"),
    ("Status", "say_to_run_run_control"),
    ("How's it going", "say_to_run_run_control"),
    ("Hey Row-Bot", "say_to_run_filler"),
    ("Please", "say_to_run_filler"),
])
def test_words_talk_already_listens_for_are_refused(said, code, library):  # noqa: F811
    with pytest.raises(phrases.PhraseError) as refused:
        phrases.checked([said], kind="skill", item_id="sample")
    assert refused.value.code == code


def test_a_phrase_is_short_and_tidied(library):  # noqa: F811
    assert phrases.checked(["  morning   brief ", "Morning brief, please", "morning briefs"], kind="skill",
                           item_id="sample") == ["morning brief"]
    assert phrases.checked(["", "morning brief"], kind="skill", item_id="sample") == ["morning brief"]
    for said in (["one two three four five six seven"], ["x" * 61]):
        with pytest.raises(phrases.PhraseError, match="say_to_run_too_long"):
            phrases.checked(said, kind="skill", item_id="sample")
    with pytest.raises(phrases.PhraseError, match="say_to_run_invalid"):
        phrases.checked(["a", "b", "c", "d"], kind="skill", item_id="sample")


def test_a_skill_phrase_said_alone_matches_and_a_sentence_does_not(library):  # noqa: F811
    _preference(library, "availability", True)
    _skill_phrases(library, ["Plan my trip"])
    matched = phrases.match("Hey Row-Bot, plan my trip please.")
    assert (matched.kind, matched.item_id, matched.name) == ("skill", "sample", "Sample")
    assert phrases.match("Can you plan my trip to Rome?") is None
    assert phrases.match("plan my") is None


def test_one_phrase_has_one_owner_across_workflows_and_skills(library):  # noqa: F811
    from row_bot import tasks

    _workflow(tasks, "Morning brief", "morning brief")
    with pytest.raises(Exception) as refused:
        _skill_phrases(library, ["Morning brief, please"])
    assert getattr(refused.value, "code", str(refused.value)) == "say_to_run_taken"
    assert library.read_client_skills()["config"].get("say_to_run") is None
    # The workflow may keep its own phrase when it is saved again.
    assert phrases.checked(["morning brief"], kind="workflow",
                           item_id=tasks.list_tasks()[0]["id"]) == ["morning brief"]


def test_two_items_left_with_one_phrase_both_say_why_and_neither_fires(library):  # noqa: F811
    from row_bot import tasks

    _workflow(tasks, "Morning brief", "morning brief")
    _workflow(tasks, "Morning brief (copy)", "morning brief")  # Not through an editor's guard.
    assert {phrase.reason for phrase in phrases.in_use()} == {"say_to_run_taken"}
    assert phrases.match("morning brief") is None


def test_a_switched_off_or_deleted_skill_keeps_its_phrase_listed_but_never_fires(library):  # noqa: F811
    import shutil

    _preference(library, "availability", True)
    _skill_phrases(library, ["plan my trip"])
    assert phrases.match("plan my trip") is not None
    _preference(library, "availability", False)
    assert [(p.text, p.reason) for p in phrases.in_use()] == [("plan my trip", "say_to_run_skill_off")]
    assert phrases.match("plan my trip") is None
    shutil.rmtree(library.USER_SKILLS_DIR / "sample")
    assert [(p.text, p.reason) for p in phrases.in_use()] == [("plan my trip", "say_to_run_skill_missing")]


def test_a_phrase_in_a_skill_md_is_never_a_trigger(library):  # noqa: F811
    folder = library.USER_SKILLS_DIR / "brief"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text(
        "---\nname: brief\ndisplay_name: Brief\ndescription: An imported skill\nsay_to_run: [yes, morning brief]\n"
        "activation:\n  phrases: [morning brief]\n---\n\nBrief me.\n", encoding="utf-8")
    assert phrases.in_use() == []
    assert phrases.match("morning brief") is None
    assert phrases.match("yes") is None


def test_the_skill_phrase_is_kept_in_the_skills_config_and_cleared_with_an_empty_list(library):  # noqa: F811
    _skill_phrases(library, ["plan my trip"])
    config = json.loads(library.CONFIG_PATH.read_text(encoding="utf-8"))
    assert config["say_to_run"] == {"sample": ["plan my trip"]}
    _skill_phrases(library, [])
    assert "say_to_run" not in json.loads(library.CONFIG_PATH.read_text(encoding="utf-8"))


def test_the_lines_talk_says_are_plain():
    from row_bot.voice.engine.spoken import already_running_line, approval_summary, starting_line

    assert starting_line("Morning brief.") == "Starting Morning brief."
    assert already_running_line("Inbox / triage") == "Inbox or triage is already running."
    assert approval_summary("Move a file?", False, "Morning brief") == (
        "Morning brief is waiting for your OK. Move a file? Tap Approve on the screen.")


class _WhisperModel:
    """faster-whisper's model: records what each transcription was given."""

    def __init__(self) -> None:
        self.given: list[dict] = []

    def transcribe(self, audio, **options):
        from types import SimpleNamespace

        self.given.append(options)
        return iter([SimpleNamespace(text=" Morning brief.")]), SimpleNamespace(language="en",
                                                                               language_probability=1.0)


def _listen(monkeypatch, mode: str):
    from row_bot.voice import VoiceService
    from row_bot.voice.providers import speech_to_text_provider
    from row_bot.voice.runtime import VoiceRuntimeSettings

    service, model = VoiceService(), _WhisperModel()
    monkeypatch.setattr(service, "_ensure_whisper", lambda **_: model)
    provider = speech_to_text_provider(mode, voice_service=service,
                                       settings=VoiceRuntimeSettings(speech_language="en"))
    provider.transcribe_heard(b"\0\0" * 1600, language="en")
    return model.given


def test_talks_whisper_is_given_the_phrases_that_can_run_and_nothing_else(library, monkeypatch):  # noqa: F811
    from row_bot import tasks

    assert "initial_prompt" not in _listen(monkeypatch, "talk")[0]  # No phrases: nothing is passed.
    _workflow(tasks, "Morning brief", "morning brief")
    _preference(library, "availability", True)
    _skill_phrases(library, ["Start meeting notes"])
    _workflow(tasks, "Off", "end voices")  # Saved past the guard: it can't run, so it is no hint.
    assert _listen(monkeypatch, "talk")[0]["initial_prompt"] == "morning brief, Start meeting notes."
    assert "initial_prompt" not in _listen(monkeypatch, "dictate")[0]  # Only Talk runs phrases.
    _preference(library, "availability", False)
    assert _listen(monkeypatch, "talk")[0]["initial_prompt"] == "morning brief."
