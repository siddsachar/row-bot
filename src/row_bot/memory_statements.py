"""What a memory says, statement by statement, so code and not a model decides what may be left out.

"Works for Anvil and is allergic to penicillin." says two things: a model asked which sentence a new job replaces
names all of it, and the allergy would go with the job (U90). Whatever Row-Bot shortens, joins or replaces is checked
here first. It reads words, not meaning, and errs one way: when it can't tell, nothing is dropped.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

# Where one statement ends and the next begins: punctuation, or a word that adds another thing (in the languages
# people write to Row-Bot most). A split too many only means less is dropped.
_BREAK = re.compile(
    r"[.!?;:,]+(?=\s|$)|[()\[\]\n•、，。；！？：（）]+|\s[-–—&+/|]\s|"
    r"\b(?:and|but|with|as|who|which|whose|while|plus|also|und|aber|sowie|mit|et|mais|avec|y|pero|con|ma|mas|com|"
    r"maar|och|men|og|и|но)\b", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]+")
_NOT = re.compile(r"\b(?:cannot|never|without|no|not|nicht|kein\w*|nie|ne|pas|jamais|nunca|non|niet|geen)\b|n['’]t\b",
                  re.IGNORECASE)
# Words that say nothing on their own.
_SMALL = frozenset(
    "a an are at be been by do does did for from had has have he her him his in is it its my of on or our she so that "
    "the their them they this to was we were will you your person user users me now currently still".split())
_UNSPACED = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]")
_AS_OF = re.compile(r"\bas\s+$", re.IGNORECASE)  # "(as of May 2026)" says when, nothing of its own.
_SENTENCE = re.compile(r"(?<=[.!?。！？])\s+")
_GLUED_CHARS = 12  # A word this long may be several run together, which a rewrite takes apart.
_ONE_THING_WORDS = 12  # A longer statement says more than one thing, whatever joins its parts.


def _stem(word: str) -> str:
    word = word.lower()
    if not word.isascii() or any(char.isdigit() for char in word):
        return word
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    for ending in ("ing", "ed", "e"):
        if len(word) > len(ending) + 2 and word.endswith(ending):
            return word[:-len(ending)]
    return word


def _words(text: str) -> list[str]:
    """The words that say something, as written; one letter of an apostrophe ("user's") says nothing."""
    return [word for word in _WORD.findall(_NOT.sub(" ", text))
            if word.lower() not in _SMALL and (len(word) > 1 or not word.isascii() or word.isdigit())]


class _Text:
    def __init__(self, text: str) -> None:
        self.stems = {_stem(word) for word in _words(text)}
        self.joined = "".join(_WORD.findall(text)).lower()
        self.negated = _NOT.search(text) is not None

    def has(self, word: str) -> bool:
        return _stem(word) in self.stems or (
            (len(word) >= _GLUED_CHARS or _UNSPACED.search(word) is not None) and word.lower() in self.joined)


class _Statement:
    def __init__(self, text: str, opens: bool, start: int = 0) -> None:
        self.text = text.strip()
        self.start = start + len(text) - len(text.lstrip())
        self.end = self.start + len(self.text)
        self.words = _words(text)
        self.negated = _NOT.search(text) is not None
        # A name or a number is never a matter of wording.
        self.exact = {word for number, word in enumerate(self.words)
                      if any(char.isdigit() for char in word) or (word[:1].isupper() and not (opens and number == 0))}
        said = _WORD.findall(text)
        first = next((number for number, word in enumerate(said) if word in self.exact), 0)
        self.link = {"at": "for"}.get(said[first - 1].lower(), said[first - 1].lower()) if first else ""

    def kept(self, text: _Text) -> bool:
        """Whether *text* still says it: its names, its numbers, its "not", and most of its other words."""
        missing = [word for word in self.words if not text.has(word)]
        return (not (self.negated and not text.negated) and not self.exact.intersection(missing)
                and len(missing) * 2 < max(len(self.words), 1))

    def changed_by(self, text: _Text) -> bool:
        """Whether *text*, which doesn't say it, may stand in its place."""
        # "Is a vegetarian nurse" and "Is no longer vegetarian": what is missing is not what changed.
        return (len(self.words) <= _ONE_THING_WORDS and not any(_UNSPACED.search(word) for word in self.words)
                and not (text.negated and self.touched(text)))

    def asks(self, names: frozenset[str]) -> tuple:
        """What it answers, its names and numbers left out: "Works for Anvil" and "Now works at Beacon" answer the
        same, "Works on Fridays" doesn't. *names* are those of whom it is about."""
        return (frozenset(_stem(word) for word in self.words if word not in self.exact and word.lower() not in names),
                self.link, self.negated)

    def touched(self, text: _Text) -> bool:
        return any(text.has(word) for word in self.words)


def _statements(text: str) -> list[_Statement]:
    text = str(text or "")
    found, start = [], 0
    for end, after in [*((match.start(), match.end()) for match in _BREAK.finditer(text)), (len(text), len(text))]:
        before = text[max(0, start - 20):start].rstrip(" \t\r)]")
        statement = _Statement(text[start:end], not before or before[-1] in ".!?\n•。！？", start)
        if statement.words:
            found.append(statement)
        start = after
    return found


def lost(sentences: Iterable[str], new: str) -> list[str]:
    """Those of *sentences* that *new* doesn't say all of."""
    text = _Text(new)
    return [sentence for sentence in sentences if not all(statement.kept(text) for statement in _statements(sentence))]


def keeps_all(old: str, new: str) -> bool:
    """Whether *new* still says everything *old* says."""
    return not lost([old], new)


def corrects(old: str, new: str) -> bool:
    """Whether *new* says everything *old* says but for one thing, which it says differently."""
    text = _Text(new)
    changed = [statement for statement in _statements(old) if not statement.kept(text)]
    return not changed or (len(changed) == 1 and changed[0].touched(text) and changed[0].changed_by(text))


def replaces(old: str, new: str) -> bool:
    """Whether *old* may go now that *new* is said: it says one thing, or nothing but that one is lost."""
    statements = _statements(old)
    return (len(statements) == 1 and statements[0].changed_by(_Text(new))) or corrects(old, new)


@dataclass(frozen=True)
class Change:
    """One thing a memory said (*said*), and what it says in its place; no *now*: nothing."""
    said: str
    now: str = ""


def unasked(old: str, new: str, asked: str = "", names: str = "") -> list[Change]:
    """What *old* says that *new* leaves out or answers with another name, though the person's words (*asked*) have
    nothing of it: the home that moved with a new job (U92). *names* are those of whom it is about."""
    known = frozenset(word.lower() for word in _WORD.findall(names)) | {"name", "named"}
    before, whole, words, now = _Text(old), _Text(new), _Text(asked), _statements(new)

    def answers(was: _Statement, other: _Statement) -> bool:
        about, *how = was.asks(known)
        instead, *there = other.asks(known)
        return bool(other.exact - was.exact) and how == there and not other.kept(before) and (
            bool(about) and about <= instead or bool(how[0]) and about == instead)

    def with_reason(was: _Statement, other: _Statement) -> str:
        """The new answer and what explains it right after: "Lives in London (moved from Leeds)"."""
        end = other.end
        bracket = re.match(r"\s*\([^()]*\)", new[end:])
        if bracket and not any(part.kept(before) for part in _statements(bracket[0])):
            end += bracket.end()
        else:
            after = next((part for part in now if part.start >= end), None)
            if after and after.exact and after.exact <= was.exact and re.fullmatch(r"\s*[,;–—-]\s*", new[end:after.start]):
                end = after.end
        return new[other.start:end]

    found: list[Change] = []
    last = None  # The last statement left out: one right after it in the same sentence is shown with it.
    for was in _statements(old):
        if all(word.lower() in known for word in was.words) or was.touched(words):
            last = None
            continue
        if last is None and re.match(r"of\b", was.text, re.IGNORECASE) and _AS_OF.search(old[:was.start]):
            continue
        anew = next((other for other in now if answers(was, other)), None) if was.exact else None
        if was.kept(whole) and (anew is None or any(was.kept(_Text(other.text)) for other in now)):
            last = None
        elif anew is not None:
            found.append(Change(was.text, with_reason(was, anew)))
            last = None
        elif last is not None and not _SENTENCE.search(old[last[0]:was.start]):
            last = (last[0], was.end)
            found[-1] = Change(old[last[0]:was.end])
        else:
            last = (was.start, was.end)
            found.append(Change(was.text))
    return found


def put_back(text: str, change: Change) -> str | None:
    """*text* with what *change* took: in the place of what it says now, or after everything it says. None when it
    doesn't say that any more, or says it twice."""
    said = change.said
    if not change.now:
        text = text.rstrip()
        between = "" if not text else " " if text[-1] in ".!?。！？" else ". "
        return f"{text}{between}{said[:1].upper()}{said[1:]}{'' if said[-1:] in '.!?。！？' else '.'}"
    there = [*re.finditer(rf"(?<!\w){re.escape(change.now)}(?!\w)", text)]
    if len(there) != 1:
        return None
    start, end = there[0].span()
    first = _WORD.match(said)
    if first and first[0] not in _Statement(said, True).exact:
        opens = not text[:start].strip() or text[:start].rstrip()[-1] in ".!?\n•。！？"
        said = (said[:1].upper() if opens else said[:1].lower()) + said[1:]
    return f"{text[:start]}{said}{text[end:]}"


def without(text: str, sentence: str) -> str:
    """*text* without one sentence of it, every other word as it is."""
    before, _sentence, after = text.partition(sentence)
    return f"{before.rstrip()} {after.lstrip()}" if before.strip() and after.strip() else (before + after).strip()


def _says_already(sentence: str, saved: str, names: frozenset[str]) -> bool:
    text = _Text(saved)
    return keeps_all(sentence, saved) and all(text.has(word) or word.lower() in names for word in _words(sentence))


def _answered_anew(sentence: str, fact: str, names: frozenset[str]) -> bool:
    """Whether all *sentence* says that *fact* doesn't is a name or number the fact gives another of."""
    text = _Text(fact)
    changed = [statement for statement in _statements(sentence) if not statement.kept(text)]
    if len(changed) != 1:
        # "Birthday is 14 May" and "Birthday is 15 May, not 14 May": the fact says all of it.
        return _says_already(sentence, fact, names)
    asks = changed[0].asks(names)
    return bool(changed[0].exact) and any(asks[:2]) and any(
        statement.exact and statement.asks(names) == asks for statement in _statements(fact))


def added(text: str, fact: str, names: str = "", *, changes: bool = False) -> str:
    """*text* and what *fact* says that it doesn't yet, last. With *changes* (the fact changes something here) the
    latest sentence it answers anew goes, so a third job doesn't stand beside the first two. *names* are those of
    whom the text is about."""
    known = frozenset(word.lower() for word in _WORD.findall(names))
    saved = [part for part in _SENTENCE.split(text.strip()) if part]
    new = " ".join(part for part in _SENTENCE.split(fact.strip())
                   if part and not any(_says_already(part, old, known) for old in saved))
    if not new:
        return text
    if changes:
        stale = next((old for old in reversed(saved) if _answered_anew(old, new, known)), None)
        if stale is not None and text.count(stale) == 1:
            text = without(text, stale)
    text = text.rstrip()
    return f"{text}{'' if text.endswith(('.', '!', '?', '。')) else '.'} {new}" if text else new


def leaves_out(fact: str, saved: str) -> bool:
    """Whether *fact* says more than one thing and *saved* has not a word of one of them."""
    statements, text = _statements(fact), _Text(saved)
    return len(statements) > 1 and not all(statement.touched(text) for statement in statements)
