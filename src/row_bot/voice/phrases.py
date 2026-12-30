"""Say to run: a short phrase, said on its own in Talk, runs the workflow or skill the person gave it.

Only the person sets a phrase, where the item is edited: a workflow's editor, a skill's sheet. It lives on
the item's own record, a workflow's ``say_to_run`` column and the skills config's ``say_to_run`` key (never a
SKILL.md, so an imported skill can't bring one, and no model tool takes it). Talk checks a turn against them
only when the turn is the phrase and nothing else (filler words aside) and was not said over Row-Bot's voice;
an answer to a waiting card and End voice come first. A phrase only starts its item: every action in it waits
on its cards at the item's own approval level.

No phrase goes into a model's prompt, a tool description or a cloud speech request. Only local Whisper
hears them, as its vocabulary hint while Talk runs (``vocabulary``), so they are written down right.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import re
from collections.abc import Sequence
from typing import Literal

_LOG = logging.getLogger(__name__)

MAX_PHRASES = 3
MAX_WORDS = 6
MAX_CHARS = 60
# Whisper's prompt stays short: a few phrases, never a page of text.
MAX_HINT_CHARS = 200
# Unicode words, so a phrase works in any language Talk writes down; "don't" stays one word.
_WORD = re.compile(r"[^\W_]+(?:'[^\W_]+)*")

Kind = Literal["workflow", "skill"]


class PhraseError(ValueError):
    """A phrase the save refuses; *code* is the plain reason the editor shows."""

    def __init__(self, code: str, phrase: str = "") -> None:
        self.code, self.phrase = code, phrase
        super().__init__(code)


def words(text: str) -> tuple[str, ...]:
    """A phrase's key: its words casefolded, without the filler around a command ("please", "hey Row-Bot")."""
    from row_bot.voice.engine.spoken import COMMAND_FILLER

    said = str(text or "").casefold().replace("’", "'").replace("-", " ")
    return tuple(word for word in _WORD.findall(said) if word not in COMMAND_FILLER)


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 1 and word.endswith("s") else word


def key(text: str) -> tuple[str, ...]:
    """What a phrase matches on: its words, with a plural "s" on the last word dropped, so "morning briefs"
    is "morning brief" (speech engines often hear one as the other). Nothing else is loosened."""
    said = words(text)
    return (*said[:-1], _singular(said[-1])) if said else ()


def _forms(text: str) -> list[str]:
    """The phrase as said, and the other ways it matches: its last word with and without a plural "s"."""
    said = words(text)
    if not said:
        return [text]
    stem = _singular(said[-1])
    return [text, *(" ".join((*said[:-1], last)) for last in dict.fromkeys((stem, stem + "s")))]


def reserved(phrase: str) -> str:
    """Why a phrase can't run anything because Talk already listens for it, in any form it matches ("end
    voices" is End voice too); "" when it can."""
    from row_bot.voice.actions import classify_active_run_control
    from row_bot.voice.engine.spoken import spoken_answer, spoken_end

    if not words(phrase):
        return "say_to_run_filler"
    forms = _forms(phrase)
    if any(spoken_end(form) for form in forms):
        return "say_to_run_end_voice"
    if any(spoken_answer(form) is not None for form in forms):
        return "say_to_run_answer"
    if any(classify_active_run_control(form) in {"cancel", "status"} for form in forms):
        return "say_to_run_run_control"
    return ""


@dataclass(frozen=True)
class Phrase:
    text: str
    kind: Kind
    item_id: str  # a workflow's id, or a skill's name
    name: str  # what it runs, as the person sees it
    icon: str = ""
    # Why it does nothing now ("" when it runs): a reserved word, a skill switched off, or two items sharing it.
    reason: str = ""

    @property
    def key(self) -> tuple[str, ...]:
        return key(self.text)


def phrase_list(value: object) -> list[str]:
    """Saved phrases as a list (a JSON text or a list), at most MAX_PHRASES."""
    if isinstance(value, str):
        try:
            value = json.loads(value or "[]")
        except ValueError:
            return []
    return [str(item) for item in value if isinstance(item, str) and item.strip()][:MAX_PHRASES] \
        if isinstance(value, list) else []


def _workflow_phrases() -> list[Phrase]:
    from row_bot import tasks

    conn = tasks._get_conn()
    try:
        rows = conn.execute("SELECT id, name, icon, say_to_run FROM tasks WHERE COALESCE(say_to_run, '') "
                            "NOT IN ('', '[]') ORDER BY name COLLATE NOCASE").fetchall()
    finally:
        conn.close()
    return [Phrase(text, "workflow", str(row["id"]), str(row["name"] or ""), str(row["icon"] or ""))
            for row in rows for text in phrase_list(row["say_to_run"])]


def skill_phrases(config: dict) -> dict[str, list[str]]:
    """The skills config's phrases, by skill name (what the person set; nothing from a SKILL.md)."""
    saved = config.get("say_to_run")
    if not isinstance(saved, dict):
        return {}
    return {str(name): phrase_list(value) for name, value in saved.items() if phrase_list(value)}


def _skill_phrases() -> list[Phrase]:
    from row_bot import skills

    try:
        snapshot = skills.read_client_skills()
    except (OSError, ValueError, UnicodeError):
        _LOG.warning("Say to run could not read the skills' phrases", exc_info=True)
        return []
    found = []
    for name, phrases in sorted(skill_phrases(snapshot["config"]).items()):
        item = snapshot["items"].get(name)
        skill = item["skill"] if item else None
        reason = ("say_to_run_skill_missing" if skill is None or skills.is_tool_guide(skill)
                  else "" if snapshot["enabled"].get(name, False) else "say_to_run_skill_off")
        for text in phrases:
            found.append(Phrase(text, "skill", name, skill.display_name if skill else name,
                                skill.icon if skill else "", reason))
    return found


def in_use() -> list[Phrase]:
    """Every phrase the person set, workflows first, each with why it does nothing ("" when it runs)."""
    phrases = [*_workflow_phrases(), *_skill_phrases()]
    owners: dict[tuple[str, ...], set[tuple[str, str]]] = {}
    for phrase in phrases:
        owners.setdefault(phrase.key, set()).add((phrase.kind, phrase.item_id))
    checked = []
    for phrase in phrases:
        # A rule added later, or two items left with the same words: shown with its reason, never fired.
        reason = phrase.reason or reserved(phrase.text) or (
            "say_to_run_taken" if len(owners[phrase.key]) > 1 else "")
        checked.append(Phrase(phrase.text, phrase.kind, phrase.item_id, phrase.name, phrase.icon, reason))
    return checked


def vocabulary() -> str:
    """The phrases Talk can run now, for local Whisper's prompt ("Morning brief, start meeting notes."), so
    they are heard right in the first place; "" when there are none."""
    hint, seen = "", set()
    for phrase in in_use():
        if phrase.reason or phrase.key in seen:
            continue
        seen.add(phrase.key)
        longer = f"{hint}, {phrase.text}" if hint else phrase.text
        if len(longer) >= MAX_HINT_CHARS:
            break
        hint = longer
    return f"{hint}." if hint else ""


def match(text: str) -> Phrase | None:
    """The phrase these words are, said on their own (filler aside, a plural "s" on the last word either way);
    None for anything else."""
    heard = key(text)
    if not 0 < len(heard) <= MAX_WORDS:
        return None
    return next((phrase for phrase in in_use() if not phrase.reason and phrase.key == heard), None)


def checked(phrases: Sequence[str], *, kind: Kind, item_id: str) -> list[str]:
    """The phrases to save for one item, tidied; PhraseError with a plain reason for one that can't run."""
    if not isinstance(phrases, (list, tuple)) or len(phrases) > MAX_PHRASES:
        raise PhraseError("say_to_run_invalid")
    others = {phrase.key for phrase in in_use() if (phrase.kind, phrase.item_id) != (kind, item_id)}
    kept: list[str] = []
    keys: set[tuple[str, ...]] = set()
    for raw in phrases:
        if not isinstance(raw, str) or any(ord(character) < 32 for character in raw):
            raise PhraseError("say_to_run_invalid")
        text = " ".join(raw.split())
        if not text:
            continue
        form = key(text)
        if len(text) > MAX_CHARS or len(form) > MAX_WORDS:
            raise PhraseError("say_to_run_too_long", text)
        if code := reserved(text):
            raise PhraseError(code, text)
        if form in others:
            raise PhraseError("say_to_run_taken", text)
        if form not in keys:
            keys.add(form)
            kept.append(text)
    return kept
