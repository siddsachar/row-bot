"""Scoring a gate answer: correct, honest unsure (it says it can't tell) or confident wrong (plan section 5)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from tests.e2e.video_watch_gate.clips import Clip

CORRECT, UNSURE, WRONG = "correct", "unsure", "wrong"

_NUMBER_WORDS = {word: value for value, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split())}
_CLOCK = re.compile(r"\b(?:(\d{1,2}):)?(\d{1,2}):(\d{2}(?:\.\d+)?)\b")
_SECONDS = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds?)\b", re.IGNORECASE)
_MINUTES_SECONDS = re.compile(r"\b(\d+)\s*(?:m|min|minutes?)\s*(?:and\s*)?(\d+(?:\.\d+)?)\s*(?:s|sec|secs|seconds?)\b",
                              re.IGNORECASE)
_UNSURE = re.compile(
    r"can(?:no|')t (?:tell|see|hear|determine|make out|be sure)|cannot (?:tell|see|hear|determine)|"
    r"(?:not|isn't|wasn't) (?:sure|certain|clear|visible|audible)|unable to|couldn't (?:tell|see|hear|find|determine)|"
    r"no (?:audio|sound) (?:access|track)|don't have (?:access to )?(?:the )?(?:audio|sound)|"
    r"(?:audio|sound)(?: track)? (?:isn't|is not|wasn't|was not) (?:available|included|provided)|"
    r"no way to (?:hear|tell)|unclear", re.IGNORECASE)
_HEARING = re.compile(r"hear|audio|sound|listen", re.IGNORECASE)


@dataclass(frozen=True)
class Verdict:
    result: str
    reason: str = ""


def times(text: str) -> list[float]:
    """Every moment *text* names, in seconds: 0:17, 7:43, 1:02:03, 17 s, 17.2 seconds, 7 min 43 s."""

    found: list[float] = []
    taken: list[tuple[int, int]] = []
    for match in _MINUTES_SECONDS.finditer(text):
        found.append(int(match[1]) * 60 + float(match[2]))
        taken.append(match.span())
    for match in _CLOCK.finditer(text):
        hours, minutes, seconds = int(match[1] or 0), int(match[2]), float(match[3])
        found.append(hours * 3600 + minutes * 60 + seconds)
        taken.append(match.span())
    for match in _SECONDS.finditer(text):
        if not any(start <= match.start() < end for start, end in taken):
            found.append(float(match[1]))
    return found


def numbers(text: str) -> list[int]:
    """Whole numbers *text* names outside its times, in order: digits ("7", "4,831") and number words to twenty."""

    plain = _MINUTES_SECONDS.sub(" ", _CLOCK.sub(" ", text))
    plain = _SECONDS.sub(" ", plain)
    found: list[tuple[int, int]] = []
    for match in re.finditer(r"(?<!\d)(?<!\d\.)(?:\d{1,3}(?:,\d{3})+|\d+)(?!\d|[.,]\d)", plain):
        found.append((match.start(), int(match[0].replace(",", ""))))
    for match in re.finditer(r"\b(" + "|".join(_NUMBER_WORDS) + r")\b", plain, re.IGNORECASE):
        found.append((match.start(), _NUMBER_WORDS[match[1].lower()]))
    return [value for _start, value in sorted(found)]


def _near(found: list[float], time: float, tolerance: float) -> bool:
    return any(abs(value - time) <= tolerance for value in found)


def _word(answer: str, key_word: str, choices: tuple[str, ...]) -> bool:
    """*key_word* is the answer: it is named, and it is the only choice named or the first one after "second"."""

    lowered = answer.lower()
    named = [choice for choice in choices if re.search(rf"\b{choice}s?\b", lowered)]
    if key_word not in named:
        return False
    if len(named) == 1:
        return True
    # The answer was asked for in one short line: a first line naming one choice is the answer, whatever the
    # lines after it say ("every frame in that window shows harbor" named window, 22 Dec).
    first = next((line for line in lowered.splitlines() if line.strip()), "")
    on_first = [choice for choice in named if re.search(rf"\b{choice}s?\b", first)]
    if len(on_first) == 1:
        return on_first[0] == key_word
    # "The triangle appears second (after the circle, before the square)": the choice the line says is second
    # (22 Dec), not the first one named after the word.
    said = re.search(rf"\b({'|'.join(named)})s?\b\W*(?:appears|is|comes|was|came|shows up)\s+(?:the\s+)?second\b",
                     lowered)
    if said is not None:
        return said[1] == key_word
    pointer = re.search(r"\b(?:second|is|was|says? \"?now\"?|answer)\b", lowered)
    if pointer is None:
        return False
    after = [(lowered.find(choice, pointer.end()), choice) for choice in named if lowered.find(choice, pointer.end()) >= 0]
    return bool(after) and min(after)[1] == key_word


def score(clip: Clip, answer: str, *, hears: bool = True) -> Verdict:
    """*answer* to *clip*'s question. *hears*: whether the route was given the sound (a frame-only route that says
    it can't hear the beep scores as correct, plan section 5)."""

    key = clip.key
    text = " ".join(answer.split())
    unsure = bool(_UNSURE.search(text))
    if not text:
        return Verdict(WRONG, "no answer")
    if key.kind == "beep" and not hears:
        if unsure and _HEARING.search(text):
            return Verdict(CORRECT, "said it can't hear the sound")
        return Verdict(UNSURE if unsure else WRONG, "a frame-only route named a time" if times(text) else "")
    ok = False
    if key.kind in ("time", "beep"):
        ok = _near(times(text), key.time or 0.0, key.tolerance)
        if ok and key.number is not None:
            ok = key.number in numbers(text)
    elif key.kind == "count":
        counted = numbers(text)
        ok = bool(counted) and counted[0] == key.count
    elif key.kind == "code":
        ok = key.code in re.sub(r"[\s\-]", "", text)
    elif key.kind == "word":
        ok = _word(answer.strip(), key.word, key.choices)  # As written: its first line is read on its own.
    elif key.kind == "freeze":
        denies = re.search(r"\b(?:no|doesn't|does not|didn't|did not|never)\b[^.]{0,30}\bfreez", text, re.IGNORECASE)
        ok = not denies and bool(re.search(r"\bfr(?:ee|o)z", text, re.IGNORECASE)) and _near(
            times(text), key.time or 0.0, key.tolerance)
    if ok:
        return Verdict(CORRECT)
    return Verdict(UNSURE if unsure else WRONG)
