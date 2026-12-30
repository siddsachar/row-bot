"""Tells what a person wrote in a wiki article apart from what Row-Bot wrote there.

A person may write anywhere in an article. The title's text, names, tags and status sync into the memory; the
rest (their own properties, text above the title, text in and below Connections) belongs to the file alone, so
each export has to carry it over. Text only: this module reads no files and no memories.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import asdict, dataclass, fields

import yaml

# Lines every article has. A sync takes the first group's values into the memory.
_SYNCED = frozenset({"id", "type", "subject", "aliases", "tags", "source"})
_STAMPS = frozenset({"created", "updated", "recalled_at"})
# Properties Row-Bot saves with memories, for an article whose export recorded none (5.5.x).
_SAVED = frozenset({
    "status", "memory_tier", "confidence", "evidence", "evidence_count", "source_context", "supersedes",
    "superseded_by", "review_reason", "review_candidate", "last_user_modified_at", "last_evolved_at", "decayed_at",
    "last_reviewed_at", "source_thread_ids", "source_thread_id", "source_thread_name", "source_message_index",
    "learned_from", "called_before", "chat_project_id", "extraction_method", "recall_count",
})

_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---[ \t]*(?:\n|\Z)", re.DOTALL)
_HEADER = re.compile(r"<!--\s*(?:Auto-generated|Managed) by (?:Row-Bot|Thoth)[^>]*-->\s*")
_CONNECTIONS = re.compile(r"^## Connections[ \t]*$", re.MULTILINE)
_HEADING = re.compile(r"#{1,6}\s")
_LIST_ITEM = re.compile(r"\s*(?:[-*+]|\d+[.)])\s|\s{2,}\S|\t")
# How Row-Bot writes a connection. A person may write a line that looks the same.
LINK = re.compile(r"- [^\s\[]+ → \[\[[^\]]+\]\]|- \[\[[^\]]+\]\] → [^\s\[]+")
_LINK_LABEL = re.compile(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]")

# Why a sync leaves an article as it is.
UNREADABLE = "unreadable"
TITLE = "title"
DETAILS = "details"
CONNECTION = "connection"


class NotTaken(ValueError):
    """The article holds an edit Row-Bot can neither save nor carry over; ``reason`` says which kind."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class OwnText:
    """A person's text that lives only in the article, by where it stands."""

    details: str = ""  # Their own property lines.
    above: str = ""  # Between the properties and the title.
    lead: str = ""  # Under the Connections heading, before the first link.
    below: str = ""  # After the last link.

    def __bool__(self) -> bool:
        return any(asdict(self).values())

    def saved(self) -> dict[str, str]:
        return {name: value for name, value in asdict(self).items() if value}

    @classmethod
    def load(cls, saved: object) -> OwnText:
        if not isinstance(saved, Mapping):
            return cls()
        return cls(**{field.name: str(saved.get(field.name) or "") for field in fields(cls)})

    def join(self, other: OwnText) -> OwnText:
        """Both texts, each once."""
        def both(name: str, gap: str) -> str:
            mine, theirs = getattr(self, name), getattr(other, name)
            if not theirs or theirs in mine:
                return mine
            return theirs if not mine or mine in theirs else f"{mine}{gap}{theirs}"
        return OwnText(both("details", "\n"), both("above", "\n\n"), both("lead", "\n\n"), both("below", "\n\n"))

    def missing_from(self, text: str) -> bool:
        """Whether any line of it isn't in *text*."""
        there = {line.strip() for line in normal(text).split("\n")}
        return any(line.strip() not in there for value in self.saved().values() for line in value.split("\n")
                   if line.strip())


def normal(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n").removeprefix("\ufeff")


def _trim(text: str) -> str:
    """Without the blank lines around it; the text itself as written."""
    return re.sub(r"\A(?:[ \t]*\n)+", "", text).rstrip()


def split_article(text: str) -> tuple[str, str] | None:
    """The property lines and the body below them, or None when the article has no such lines."""
    text = _HEADER.sub("", normal(text), count=1)
    found = _FRONTMATTER.match(text)
    return (found.group(1), text[found.end():]) if found else None


def detail_blocks(details: str) -> list[tuple[str, str]]:
    """Each property as (name, its lines). A list or a nested value under a name belongs to it; a comment or a
    line that names nothing has the name ``""``."""
    blocks: list[tuple[str, list[str]]] = []
    for line in details.split("\n"):
        nested = not line.strip() or line[0] in " \t" or line.startswith("- ") or line == "-"
        if nested and blocks:
            blocks[-1][1].append(line)
        elif line.strip():
            name = "" if line.startswith("#") or ":" not in line else line.partition(":")[0].strip().strip("\"'")
            blocks.append((name, [line]))
    return [(name, "\n".join(lines).rstrip()) for name, lines in blocks]


def _plain(node: yaml.Node | None) -> object:
    """A value however it is written: editors rewrite quotes and turn ``[a, b]`` into a list of lines."""
    if isinstance(node, yaml.MappingNode):
        return sorted(([_plain(key), _plain(value)] for key, value in node.value), key=str)
    if isinstance(node, yaml.SequenceNode):
        return [_plain(item) for item in node.value]
    return "" if node is None or node.tag == "tag:yaml.org,2002:null" else str(node.value)


def _value(block: str) -> object:
    try:
        node = yaml.compose(block, Loader=yaml.SafeLoader)
        if isinstance(node, yaml.MappingNode) and len(node.value) == 1:
            return _plain(node.value[0][1])
    except (yaml.YAMLError, ValueError, RecursionError):
        pass
    return block.partition(":")[2].strip()


def list_value(block: str) -> str | None:
    """A list of names, on one line or one to a line, as the comma-separated text a memory keeps; None for
    anything else."""
    value = _value(block)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        return None
    return ", ".join(item for item in value if item)


def text_value(block: str) -> str:
    """One name as its property says it, however it is quoted; "" when it is no single value."""
    value = _value(block)
    return value if isinstance(value, str) else ""


def header_reads(details: str, ours: str) -> bool:
    """Whether an article's property lines are the YAML they should be: a lost quote or colon makes them say
    something nobody wrote. Lines as they stand in *ours*, what Row-Bot writes, count as read: it doesn't quote
    every value, and nobody changed them."""
    written = {block for _name, block in detail_blocks(normal(ours))}
    changed = "\n".join(block for _name, block in detail_blocks(details) if block not in written)
    try:
        node = yaml.compose(changed, Loader=yaml.SafeLoader)
    except (yaml.YAMLError, ValueError, RecursionError):
        return False
    return node is None or isinstance(node, yaml.MappingNode)


def _mark(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode("utf-8")).hexdigest()[:6]


def record(details: str, links: Iterable[str], words: str = "") -> dict[str, object]:
    """What an export wrote, so a later sync can tell a person's lines from it: Row-Bot's properties, the
    connections, and a mark for each line of the memory's text (*words*)."""
    marks = {name: _mark(_value(block)) for name, block in detail_blocks(details)
             if name and name not in _SYNCED and name != "recalled_at"}
    return {"details": marks, "links": list(links), "lines": sorted(_line_marks(words))}


def _line_marks(text: str) -> set[str]:
    return {_mark(line.strip()) for line in normal(text).split("\n") if line.strip()}


def _own_section(words: str, ours: Collection[str]) -> int | None:
    """Where the person's own text starts at the end of an article without connections: at a heading Row-Bot didn't
    write, with none of the memory's text (*ours*, its lines' marks) moved below it. None when there is none."""
    lines, before, fenced, at = words.split("\n"), set(), False, 0
    for number, line in enumerate(lines):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
        elif before and not fenced and _HEADING.match(line) and _mark(line.strip()) not in ours \
                and _line_marks("\n".join(lines[number:])) & set(ours) <= before:
            return at
        if line.strip():
            before.add(_mark(line.strip()))
        at += len(line) + 1
    return None


def find_title(body: str, subjects: Collection[str]) -> re.Match[str] | None:
    """The title line: the one that names the memory, else None."""
    names = {f"# {str(subject).split(chr(10))[0].strip()}".rstrip() for subject in subjects if subject}
    return next((line for line in re.finditer(r"^# .*$", body, re.MULTILINE) if line.group().rstrip() in names), None)


def link_key(line: str) -> str:
    """A connection line by what it says, whatever file its link names."""
    return _LINK_LABEL.sub(lambda found: f"[[{found.group(1)}]]", line.strip())


def _own_details(details: str, marks: Mapping[str, str] | None, saved: Collection[str], known: OwnText,
                 strict: bool) -> str:
    theirs = {name for name, _block in detail_blocks(known.details) if name}
    kept = []
    for name, block in detail_blocks(details):
        if name in _SYNCED or name == "recalled_at":
            continue
        ours = name in _STAMPS or (name in marks if marks is not None else name in _SAVED or name in saved)
        if not ours or name in theirs:
            kept.append(block)
            continue
        if not strict or name == "status":
            continue  # A sync takes the status.
        value = _value(block)
        commented = re.search(r"\s#", block) and "#" not in json.dumps(value)
        if commented or marks is not None and name in marks and marks[name] != _mark(value):
            raise NotTaken(DETAILS)
    return "\n".join(kept)


def _own_links(section: str, links: Collection[str], known: OwnText, strict: bool) -> tuple[str, str]:
    """The person's text in and below Connections."""
    lines = section.split("\n")
    exact = {line.strip() for line in links}
    end = next((at for at, line in enumerate(lines) if _HEADING.match(line)), len(lines))
    ours = [at for at in range(end) if lines[at].strip() in exact]
    if strict and exact - {lines[at].strip() for at in ours}:
        raise NotTaken(CONNECTION)  # A connection line was changed or removed.
    first, last = (ours[0], ours[-1]) if ours else (0, -1)
    between = [lines[at] for at in range(first, last + 1) if at not in ours and lines[at].strip()]
    lead, below = "\n".join(lines[:first]), "\n".join(lines[last + 1:])
    if strict:
        carried = {line.strip() for line in f"{known.lead}\n{known.below}".split("\n")}
        added = bool(between)
        for text in (lead, below):
            # A list item next to the links is a new connection; after their own paragraph or heading it is text.
            line = next((line for line in text.split("\n") if line.strip()), "")
            added = added or bool(_LIST_ITEM.match(line)) and line.strip() not in carried
        if added:
            raise NotTaken(CONNECTION)
    return _trim(lead), _trim("\n".join([*between, below]))


def read(text: str, *, subjects: Collection[str], description: str, links: Collection[str],
         details: Mapping[str, str] | None, lines: Collection[str] | None = None, saved: Collection[str] = (),
         known: OwnText | None = None, strict: bool = True) -> tuple[str, OwnText]:
    """The memory's text in an article, and the person's own text around it.

    *links*, *details* and *lines* are what the last export wrote (``details`` None: it recorded none, so *saved*
    names the memory's properties; ``lines`` None: *description* has the memory's text), *known* the person's text it carried. A strict reading raises :class:`NotTaken` for an
    edit that would be lost; otherwise every line that isn't surely Row-Bot's counts as the person's.
    """
    known = known or OwnText()
    parts = split_article(text)
    if parts is None:
        raise NotTaken(UNREADABLE)
    front, body = parts
    own = _own_details(front, details, saved, known, strict)
    title = find_title(body, subjects)
    changed_title = ""
    if title is None:
        title = re.search(r"^# .*$", body, re.MULTILINE)
        if title is None or strict:
            raise NotTaken(UNREADABLE if title is None else TITLE)
        changed_title = title.group()
    above = _trim("\n\n".join(part for part in (_trim(body[:title.start()]), changed_title) if part))
    rest = body[title.end():]
    headings = list(_CONNECTIONS.finditer(rest))
    if not links:
        # Row-Bot wrote no Connections here: one the person added is text, unless it lists connections.
        extra = headings[len(_CONNECTIONS.findall(description)):]
        if strict and extra and re.search(r"^\s*[-*+]\s", rest[extra[0].end():], re.MULTILINE):
            raise NotTaken(CONNECTION)
        words = _trim(rest)
        for name in ("below", "lead"):  # Their notes, carried since the links went.
            note = getattr(known, name)
            if note and words.endswith(f"\n\n{note}"):
                words = words[:-len(note)].rstrip()
            elif note:
                known = OwnText(**{**asdict(known), name: ""})
        # With no memory text to compare with, a copy from before 5.6: its sync took all of this into the memory.
        ours = set(lines) if lines is not None else _line_marks(description)
        start = _own_section(words, ours) if ours else None
        if start is None:
            return words.strip(), OwnText(own, above, known.lead, known.below)
        theirs = "\n\n".join(part for part in (words[start:].rstrip(), known.lead, known.below) if part)
        return words[:start].strip(), OwnText(own, above, "", theirs)
    exact = {line.strip() for line in links}
    section = next((found for found in headings
                    if next((line for line in rest[found.end():].split("\n") if line.strip()), "").strip() in exact),
                   headings[-1] if headings else None)
    if section is None:
        if strict:
            raise NotTaken(CONNECTION)
        return rest.strip(), OwnText(own, above)
    lead, below = _own_links(rest[section.end():].removeprefix("\n"), exact, known, strict)
    return rest[:section.start()].strip(), OwnText(own, above, lead, below)


def read_copy(text: str) -> tuple[OwnText, list[str]]:
    """The person's own text in a copy that nothing was recorded about (kept before 5.6), and the lines that may be
    theirs or Row-Bot's connections. Raises :class:`NotTaken` when the memory's text can't be told apart from it.

    A sync before 5.6 took the title's text up to Connections into the memory, so that part is the memory's.
    """
    parts = split_article(text)
    if parts is None:
        raise NotTaken(UNREADABLE)
    front, body = parts
    subject = next((_value(block) for name, block in detail_blocks(front) if name == "subject"), "")
    headings = list(_CONNECTIONS.finditer(body))
    after = body[headings[0].end():] if headings else body
    links = [line for line in after.split("\n") if LINK.fullmatch(line.strip())]
    # Two such headings, one with no connection under it, or connections with none: whose text is whose is a guess.
    if len(headings) > 1 or bool(headings) != bool(links):
        raise NotTaken(CONNECTION)
    own = read(text, subjects=[str(subject)], description="", links=links, details=None, strict=False)[1]
    return own, [line.strip() for line in links]


def notes_file(subject: str, own: OwnText, unsure: Collection[str] = ()) -> str:
    """The person's own text as a file of its own, once the memory is gone."""
    parts = [f"# Your notes from “{' '.join(str(subject).split())}”",
             *(part for part in (own.above, own.lead, own.below) if part)]
    if own.details:
        parts += ["## Properties you added", "\n".join(f"    {line}" for line in own.details.split("\n"))]
    if unsure:
        parts += ["## Lines that may be yours", "Row-Bot can't tell whether you wrote these or it did.",
                  "\n".join(unsure)]
    return "\n\n".join(parts) + "\n"
