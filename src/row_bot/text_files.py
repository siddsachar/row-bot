"""Changing a text file without losing the rest of it: exact edits, a file's own encoding and line endings, and the
stop before a whole-file write that would drop most of a file (GitHub #1495)."""
from __future__ import annotations

import codecs
import os
import re
import shutil
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from row_bot import file_replace

_BOMS = ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be"))
# One line break as the file has it; "\r\n" is never matched as two.
_LINE_BREAK = r"(?:\r\n|(?<!\r)\n|\r(?!\n))"
# Windows runs a batch file reliably only with its own line endings.
_WINDOWS_SCRIPTS = {".bat", ".cmd"}

# A whole-file write stops when it would keep less than two thirds of a file and drop this much of it, by lines or by
# characters. A cut write keeps a page or a few lines of a long file; a rewrite, even a much tighter one, mostly keeps
# more. Under 50 lines (or about 8,000 characters, for text in long lines) a file fits in one reply, so a short file is
# replaced freely. Being wrong costs one more call, with the argument that says the file is meant to be that short.
_KEPT_SHARE = 2 / 3
_LOST_LINES = 50
_LOST_CHARS = 8_000


class EditError(ValueError):
    """The edits can't be made as asked; nothing was changed."""


class Edit(Protocol):
    old_text: str
    new_text: str
    replace_all: bool


def decode(data: bytes, errors: str = "surrogateescape") -> tuple[str, bytes, str]:
    """The text, its byte order mark and its codec. Bytes that aren't UTF-8 survive a round trip."""
    for bom, codec in _BOMS:
        if data.startswith(bom):
            return data[len(bom):].decode(codec, errors), bom, codec
    return data.decode("utf-8", errors), b"", "utf-8"


def plain_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _newline_of(text: str) -> str:
    """The line ending *text* mostly uses; "" when it has none."""
    windows = text.count("\r\n")
    unix = text.count("\n") - windows
    return "\r\n" if windows > unix else "\n" if unix else ""


def encode_like(text: str, old: bytes | None, *, suffix: str = "", append: bool = False) -> bytes:
    """*text* as the bytes of a file that now holds *old* (None: a new file): its encoding, byte order mark and line
    endings. A new file keeps the text as given. With *append*, the bytes to add to the end."""
    newline, bom, codec = "", b"", "utf-8"
    if old is None:
        newline = "\r\n" if suffix.lower() in _WINDOWS_SCRIPTS else ""
    elif not is_binary(old):
        before, bom, codec = decode(old)
        newline = _newline_of(before)
    if newline:
        text = plain_newlines(text).replace("\n", newline)
    if bom:
        text = text.removeprefix("\ufeff")
    return (b"" if append else bom) + text.encode(codec)


def is_binary(data: bytes) -> bool:
    try:
        return "\0" in decode(data)[0]
    except UnicodeDecodeError:
        return True


def line_count(text: str) -> int:
    """Lines as the read tools number them."""
    return len(text.splitlines())


def _breaks(text: str) -> int:
    return len((text + "x").splitlines()) - 1


def much_shorter(old: bytes, text: str) -> bool:
    """Whether replacing *old* with *text* would drop most of a long file."""
    before = plain_newlines(decode(old, "replace")[0])
    after = plain_newlines(text)
    return any(
        was - now >= lost and now < was * _KEPT_SHARE
        for was, now, lost in (
            (line_count(before), line_count(after), _LOST_LINES),
            (len(before), len(after), _LOST_CHARS),
        )
    )


def shorter_refusal(path: str, old: bytes, text: str, *, edit_with: str) -> str:
    """What a whole-file write that ``much_shorter`` stopped returns: the file is as it was."""
    if is_binary(old):
        size = f"It isn't a text file ({len(old):,} bytes), and this would replace it with {_lines(line_count(text))}"
    else:
        size = (f"It has {_lines(line_count(decode(old, 'replace')[0]))} and this text has {line_count(text):,}, so "
                "the rest would be lost")
    return (f"Error: nothing was written; {path} is unchanged. {size}. To change part of the file, use {edit_with}. "
            "Set allow_shorter only if the person wants the file to be this short.")


def apply_edits(data: bytes, edits: Sequence[Edit]) -> tuple[bytes, str]:
    """The file with every edit made, and what changed in words. Raises ``EditError``, saying which edits can't be
    made, and then none is. Each old_text is looked for in the file as it was, so edits don't depend on their order."""
    text, bom, codec, spans = _placed(data, edits)
    parts: list[str] = []
    changed: list[tuple[int, int]] = []
    line, position = 1, 0
    for start, end, new, _number in spans:
        line += _breaks(text[position:start])
        last = line + _breaks(new)
        changed.append((line, last - 1 if last > line and new.endswith(("\n", "\r")) else last))
        line = last
        parts += [text[position:start], new]
        position = end
    result = "".join([*parts, text[position:]])
    return bom + result.encode(codec, "surrogateescape"), (
        f"Lines changed: {_ranges(changed[:20], len(changed) - 20)}. {counts(line_count(text), line_count(result))}")


def edited_lines(data: bytes, edits: Sequence[Edit]) -> list[str]:
    """Every line the edits change, whole, as it is now: what a yes to them is about, wherever else the file changes.
    Raises ``EditError`` as ``apply_edits`` does."""
    text, _bom, _codec, spans = _placed(data, edits)
    lines = []
    for start, end, _new, _number in spans:
        until = min((at for at in (text.find("\n", max(start, end - 1)), text.find("\r", max(start, end - 1))) if at >= 0),
                    default=len(text))
        lines.append(text[max(text.rfind("\n", 0, start), text.rfind("\r", 0, start)) + 1:until])
    return lines


def _placed(data: bytes, edits: Sequence[Edit]) -> tuple[str, bytes, str, list[tuple[int, int, str, int]]]:
    """The file's text, byte order mark and codec, and where each edit goes in it, in order: (start, end, new text,
    the edit's number)."""
    if is_binary(data):
        raise EditError("it isn't a text file")
    text, bom, codec = decode(data)
    if not edits:
        raise EditError("no edits were given")
    if any("\udc80" <= char <= "\udcff" for char in text) and not all(edit.new_text.isascii() for edit in edits):
        raise EditError("it isn't saved as UTF-8, so new_text can only have plain ASCII characters")
    problems: list[str] = []
    spans: list[tuple[int, int, str, int]] = []
    for number, edit in enumerate(edits, 1):
        old, new = plain_newlines(edit.old_text), plain_newlines(edit.new_text)
        if not old:
            problems.append(f"Edit {number}: old_text is empty.")
            continue
        if old == new:
            problems.append(f"Edit {number}: old_text and new_text are the same.")
            continue
        found = _find(text, old, overlapping=not edit.replace_all)
        if not found:
            problems.append(f"Edit {number}: its old_text isn't in the file. Read that part again and copy it exactly.")
        elif len(found) > 1 and not edit.replace_all:
            at = _ranges([(line, line) for line in (1 + _breaks(text[:start]) for start, _end in found[:20])],
                         len(found) - 20)
            problems.append(f"Edit {number}: its old_text is in the file {len(found)} times (lines {at}). Add the text "
                            "around the one you mean, or set replace_all.")
        for start, end in found:
            newline = _newline_of(text[start:end]) or _newline_of(text)
            spans.append((start, end, new.replace("\n", newline) if newline else new, number))
    spans.sort()
    if not problems:
        for (_start, end, _new, one), (start, _end, _text, other) in zip(spans, spans[1:]):
            if start < end:
                problems.append(f"Edits {min(one, other)} and {max(one, other)} change the same text; make them one edit.")
                break
    if problems:
        raise EditError(" ".join(problems))
    return text, bom, codec, spans


def replaced_counts(old: bytes, text: str) -> str:
    """The old and new line counts of a file replaced with *text*; "" when the old one wasn't text."""
    return "" if is_binary(old) else counts(line_count(decode(old, "replace")[0]), line_count(text))


def counts(before: int, after: int) -> str:
    if before == after:
        return f"It still has {_lines(after)}."
    return f"It had {_lines(before)} and now has {after:,}."


def _lines(number: int) -> str:
    return f"{number:,} line{'' if number == 1 else 's'}"


def _find(text: str, old: str, *, overlapping: bool) -> list[tuple[int, int]]:
    pattern = re.compile(_LINE_BREAK.join(re.escape(part) for part in old.split("\n")))
    found: list[tuple[int, int]] = []
    position = 0
    while match := pattern.search(text, position):
        found.append(match.span())
        position = match.start() + 1 if overlapping else match.end()
    return found


def _ranges(ranges: list[tuple[int, int]], more: int) -> str:
    shown = ", ".join(dict.fromkeys(str(first) if first == last else f"{first}-{last}" for first, last in ranges))
    return f"{shown} and {more} more" if more > 0 else shown


def replace_file(path: Path, data: bytes) -> None:
    """Replace an existing file in one step: whoever reads it sees the old file or the new one, never half."""
    if not os.access(path, os.W_OK):
        raise PermissionError(f"{path.name} is read-only")
    info = path.stat()
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name[:40]}.", suffix=".tmp")
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if hasattr(os, "chown"):
            try:
                os.chown(temporary, info.st_uid, info.st_gid)
            except OSError:
                pass  # Only root may give a file away; the file is then this account's, as a new one is.
        shutil.copymode(path, temporary)
        file_replace.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
