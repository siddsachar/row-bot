"""What writing, editing, adding to or copying over a file changes, as its approval card shows it: the same words and
the same difference as a code folder's card (``developer.change_cards``)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from row_bot import text_files
from row_bot.waiting_changes import MOST_CHARS

# A file longer than this is hashed by its size and time: a copied video is never read twice to ask about it.
_READ_BYTES = 64_000_000
_TAIL_CHARS = 2_000


def size(count: int) -> str:
    """How big a file is, as the person reads it: "812 bytes", "4.2 MB"."""
    if count < 1000:
        return f"{count} byte{'' if count == 1 else 's'}"
    for unit in ("KB", "MB", "GB"):
        count /= 1000
        if count < 999.95 or unit == "GB":
            return f"{count:.1f} {unit}"
    raise AssertionError


def mark(path: Path) -> str:
    """What *path* holds now, to tell whether it changed; "" when there is no such file."""
    try:
        info = path.stat()
        if not path.is_file():
            return ""
        if info.st_size > _READ_BYTES:
            return f"{info.st_size}:{info.st_mtime_ns}"
        return digest(path.read_bytes())
    except FileNotFoundError:
        return ""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def saved(path: str, before: bytes | None, after: bytes) -> str:
    """A new file's text, or the difference a write or an edit makes to the one there now."""
    from row_bot.developer.change_cards import file_change

    if before is not None and text_files.is_binary(before) and not text_files.is_binary(after):
        # What is there can't be shown, but what replaces it can.
        rows = saved(path, None, after).split("\n")[1:]
        return "\n".join([f"Changes {path} ({size(len(before))} → {size(len(after))})",
                          "What's there now isn't text, so it can't be shown here.", *rows])
    shown = file_change(path, before, after)
    if shown is None:
        return f"Changes nothing in {path}: it says exactly this already."
    if len(shown.words) > MOST_CHARS:
        sizes = " → ".join(size(len(data)) for data in (before, after) if data is not None)
        return f"{'Creates' if before is None else 'Changes'} {path} ({sizes})\nIt's too large to show here."
    return shown.words


def added(path: str, before: bytes, data: bytes) -> str:
    """The text a write adds to the end of a file, however long the file is."""
    if len(before) <= MOST_CHARS or text_files.is_binary(before):
        return saved(path, before, before + data)
    text, bom, codec = text_files.decode(before)
    end = text[-_TAIL_CHARS:].split("\n", 1)[-1].encode(codec, "surrogateescape")
    # Its last lines alone are compared, so where they are in the file isn't known.
    return "\n".join("@@ at the end @@" if row.startswith("@@") else row
                     for row in saved(path, bom + end, bom + end + data).split("\n"))


def not_text(path: str, what: str, before: int | None, after: int | None) -> str:
    """A change with no text to show: a copied file, a PDF or a picture, with the sizes that are known."""
    return not_texts([(path, before, after)], what)


def not_texts(files: list[tuple[str, int | None, int | None]], what: str) -> str:
    """The same for several files saved at once: how many, a line for each (its path, its size now and after), then
    *what*. The card shows the first line as its heading."""
    return "\n".join([*([_how_many(files)] if len(files) > 1 else []), *(_no_text_line(*file) for file in files), what])


def _how_many(files: list[tuple[str, int | None, int | None]]) -> str:
    there = sum(before is not None for _path, before, _after in files)
    if there in {0, len(files)}:
        return f"{'Changes' if there else 'Creates'} {len(files)} files"
    return f"Changes {there} file{'' if there == 1 else 's'} and creates {len(files) - there}"


def _no_text_line(path: str, before: int | None, after: int | None) -> str:
    sizes = " → ".join(size(count) for count in (before, after) if count is not None)
    if before is not None and after is None:
        sizes += " now"
    return f"{'Creates' if before is None else 'Changes'} {path}" + (f" ({sizes})" if sizes else "")
