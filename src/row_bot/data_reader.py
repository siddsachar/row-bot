"""Shared reader for tables: CSV, Excel and JSON files.

Used by both the filesystem tool (agent reads from workspace) and the
attachment handler (user drags a file into the chat).

A table is shown as a summary (columns, and statistics of the columns that hold only numbers) and its first rows,
then read on by rows. Every row is shown as it stands in the file and counted, also one that doesn't fit the heading.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
from array import array
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from itertools import chain, islice
from pathlib import Path
from typing import Any, BinaryIO

# ── Tunables ─────────────────────────────────────────────────────────────────
def _preview_rows() -> int:
    from row_bot.models import get_context_size
    return min(500, max(30, get_context_size() // 800))

def _max_output_chars() -> int:
    from row_bot.models import get_tool_budget
    return get_tool_budget(0.25, floor=30_000, ceiling=300_000)

_DATA_EXTENSIONS = {".csv", ".xlsx", ".xls", ".json", ".jsonl", ".tsv"}
# Rows of a CSV looked at together: a column at a time is far quicker than a cell at a time.
_CHUNK = 4_096
# How many uneven rows are named and shown, and how much of each.
_UNEVEN_SHOWN, _UNEVEN_CHARS = 5, 200
# Excel on Windows still saves a plain CSV this way.
_NOT_UTF8 = "The file isn't UTF-8. It was read as Windows-1252, so some letters may be wrong."


class NotATable(ValueError):
    """The file holds no table; it reads as text. ``str()`` is what to say about it, if anything."""


def is_data_file(name_or_path: str) -> bool:
    """Return True if the file extension is a supported structured data format."""
    return Path(name_or_path).suffix.lower() in _DATA_EXTENSIONS


def can_read_data_files() -> bool:
    """Whether pandas is installed (the ``designer``, ``media`` and ``all`` extras): without it, a data file is
    read as plain text, as on a headless install with no extras."""
    try:
        import pandas  # noqa: F401
    except ImportError:
        return False
    return True


def read_data_file(source: str | Path | io.BytesIO, *, name: str = "", sheet: str = "",
                   max_chars: int | None = None, read_on: str = "") -> str:
    """A table's summary and first rows, or a file's text when it holds no table, in at most *max_chars*.

    For a file sent in a chat or a channel: *source* may be its bytes, and *name* is its file name. *read_on* is
    as in ``read_table``.
    """
    if max_chars is None:
        max_chars = _max_output_chars()
    name = name or Path(str(source)).name
    try:
        return read_table(source, name=name, sheet=sheet, max_chars=max_chars, read_on=read_on)
    except NotATable as why:
        from row_bot.text_files import decode, plain_newlines

        data = source.getvalue() if isinstance(source, io.BytesIO) else Path(source).read_bytes()
        text = plain_newlines(decode(data, "replace")[0])
        head = "\n".join(part for part in (f"[{_label(name)}: {name}]", str(why)) if part)
        if len(text) > max_chars:
            text = f"{text[:max_chars]}\n\n[Cut here: {max_chars:,} of {len(text):,} characters.]"
        return f"{head}\n\n{text}"


def read_table(source: str | Path | io.BytesIO, *, name: str = "", sheet: str = "", offset: int = 0,
               limit: int | None = None, max_chars: int, read_on: str = "") -> str:
    """A table from row *offset* (1-based; 0 is the summary and the first rows), at most *limit* rows.

    *read_on* is how the rows after these are read, with ``{offset}`` for the next one; "" where they can't be.
    Raises ``NotATable``.
    """
    name = name or Path(str(source)).name
    suffix = Path(name).suffix.lower()
    rows = limit if limit and limit > 0 else None
    if offset <= 0:
        rows = min(rows or _preview_rows(), _preview_rows())
    page = _Page(first=max(1, offset), limit=rows, max_chars=max_chars)
    try:
        if suffix in (".csv", ".tsv"):
            table = _read_csv(source, "\t" if suffix == ".tsv" else ",", page)
        elif suffix in (".xlsx", ".xls"):
            table = _read_excel(source, sheet, page)
        elif suffix in (".json", ".jsonl"):
            table = _read_json(source, suffix == ".jsonl", page)
        else:
            raise ValueError(f"Unsupported file format: '{suffix}'")
    except NotATable:
        raise
    except Exception as exc:
        return f"Error reading '{name}': {exc}"
    return _show(table, page, name, summary=offset <= 0, max_chars=max_chars, read_on=read_on)


# ── What a table is made of ──────────────────────────────────────────────────

@dataclass
class _Page:
    """The rows to show. Every row goes through ``skips``, so the count is the file's, not the page's."""

    first: int
    limit: int | None
    max_chars: int
    count: int = 0
    shown: list[str] = field(default_factory=list)
    size: int = 0
    full: bool = False

    def restart(self) -> None:
        self.count = self.size = 0
        self.shown.clear()
        self.full = False

    def needs(self, rows: int) -> bool:
        """Whether one of the next *rows* may be shown; counts them if none is."""
        if self.full or self.count + rows < self.first:
            self.count += rows
            return False
        return True

    def skips(self) -> bool:
        """Count the next row and say whether the page has no use for it; if it has, ``add`` it."""
        self.count += 1
        return self.full or self.count < self.first

    def add(self, text: str) -> None:
        """The row just counted, as it stands in the file."""
        if self.shown and (len(self.shown) == self.limit or self.size + len(text) + 1 > self.max_chars):
            self.full = True
            return
        self.shown.append(text)
        self.size += len(text) + 1


@dataclass
class _Column:
    name: str
    filled: int = 0
    numbers: array | None = field(default_factory=lambda: array("d"))  # None: a cell isn't a number

    def add(self, values: list[Any]) -> None:
        """Cells with a value; numbers only while every one of them is."""
        self.filled += len(values)
        if self.numbers is None:
            return
        try:
            if all(type(value) in (int, float) for value in values):
                self.numbers.extend(values)
                return
        except OverflowError:
            pass
        self.numbers = None

    def add_text(self, cells: Sequence[str]) -> None:
        """Cells of a text file. One that a number would change ("00123", "+44…") makes the column text."""
        values = [cell for cell in cells if cell] if "" in cells else cells
        self.filled += len(values)
        if self.numbers is None or not values:
            return
        try:
            numbers = array("d", map(float, values))
        except ValueError:
            self.numbers = None
            return
        text = "\n" + "\n".join(values)
        if _CODE.search(text) or "_" in text or not math.isfinite(sum(numbers)):  # "nan" and "1_000" are text too
            self.numbers = None
        else:
            self.numbers.extend(numbers)


# At the start of a cell, what a number would lose: "00123", "+44…".
_CODE = re.compile(r"\n[ \t]*(?:\+|-?0\d)")


@dataclass
class _Table:
    columns: list[_Column]
    rows: int  # the rows the columns were counted from
    heading: str = ""  # as it stands in the file; "" when the rows carry their own names
    notes: list[str] = field(default_factory=list)


# ── CSV ──────────────────────────────────────────────────────────────────────

def _read_csv(source: str | Path | io.BytesIO, delimiter: str, page: _Page) -> _Table:
    if isinstance(source, io.BytesIO):
        raw, close = source, False
    else:
        raw, close = open(source, "rb"), True
    utf16 = raw.read(2) in (b"\xff\xfe", b"\xfe\xff")
    try:
        try:
            codec, errors = ("utf-16", "replace") if utf16 else ("utf-8-sig", "strict")
            return _csv_table(raw, codec, errors, delimiter, page)
        except UnicodeDecodeError:  # met only where the first such letter is: from the top again
            page.restart()
            table = _csv_table(raw, "cp1252", "replace", delimiter, page)
            table.notes.insert(0, _NOT_UTF8)
            return table
    except csv.Error as exc:
        raise NotATable(f"It couldn't be read as a table ({exc}), so this is its text.") from None
    finally:
        if close:
            raw.close()


def _csv_table(raw: BinaryIO, codec: str, errors: str, delimiter: str, page: _Page) -> _Table:
    raw.seek(0)
    stream = io.TextIOWrapper(raw, encoding=codec, errors=errors)
    try:
        return _CsvRows(stream, delimiter, page).table()
    finally:
        stream.detach()


class _CsvRows:
    """A CSV read once, line by line, so a big one is never held whole."""

    def __init__(self, stream: Iterable[str], delimiter: str, page: _Page) -> None:
        self.stream, self.delimiter, self.page = iter(stream), delimiter, page
        self.line = 0  # the lines read so far
        self.uneven = self.too_many = self.blank = 0
        self.examples: list[tuple[int, int, str]] = []
        names, self.heading, _line = next((row for row in self._parsed(self.stream) if row[0]), ([], "", 0))
        self.blank = 0  # before the heading
        self.width = len(names)
        self.named = max((index for index, name in enumerate(names, 1) if name.strip()), default=0)
        self.columns = [_Column(name.strip() or "(no name)") for name in names]

    def table(self) -> _Table:
        while lines := list(islice(self.stream, _CHUNK)):
            text = "".join(lines)
            if '"' in text:  # from here on a row may hold commas and line breaks
                rows = self._parsed(chain(lines, self.stream))
                while block := list(islice(rows, _CHUNK)):
                    self._count(block)
            elif self.width > 1 and {line.count(self.delimiter) for line in lines} == {self.width - 1}:
                self._count_even(lines, text)
            else:
                first = self.line + 1
                self.line += len(lines)
                self._count([(line.split(self.delimiter) if line else [], line, number)
                             for number, line in enumerate(text.removesuffix("\n").split("\n"), first)])
        notes = [f"{_many(self.blank, 'empty line')} not counted."] if self.blank else []
        if self.uneven:
            notes.append(_uneven_note(self.uneven, self.page.count, self.width, self.examples))
        return _Table(self.columns, self.page.count - self.too_many, self.heading, notes)

    def _parsed(self, lines: Iterable[str]) -> Iterator[tuple[list[str], str, int]]:
        """Each row's cells, its text in the file and its first line."""
        taken: list[str] = []

        def feed() -> Iterator[str]:
            for line in lines:
                taken.append(line)
                yield line

        for cells in csv.reader(feed(), delimiter=self.delimiter):
            first = self.line + 1
            self.line += len(taken)
            text = "".join(taken)
            if len(taken) > 1 and text.count('"') % 2:
                raise NotATable(f"The quote opened in line {first:,} is never closed, so this is the file's text, "
                                "not a table.")
            taken.clear()
            yield cells, text.removesuffix("\n"), first

    def _count_even(self, lines: list[str], text: str) -> None:
        """Rows that all fit the heading, without a quote: the usual case, a block at a time."""
        self.line += len(lines)
        for line in lines if self.page.needs(len(lines)) else ():
            if not self.page.skips():
                self.page.add(line.removesuffix("\n"))
        cells = text.removesuffix("\n").replace("\n", self.delimiter).split(self.delimiter)
        for index, column in enumerate(self.columns):
            column.add_text(cells[index::self.width])

    def _count(self, rows: list[tuple[list[str], str, int]]) -> None:
        """Rows in any state: blank, or with more or fewer values than the heading."""
        even: list[list[str]] = []
        for cells, text, line in rows:
            size = len(cells)
            if not text.strip() and size < 2:
                self.blank += 1
                continue
            if not self.page.skips():
                self.page.add(text)
            if size != self.width:
                extra = any(cells[self.width:])  # only commas at the end are no fault
                if extra or size < self.named:
                    self.uneven += 1
                    if len(self.examples) < _UNEVEN_SHOWN:
                        self.examples.append((line, size, text))
                if extra:
                    self.too_many += 1
                    continue
                cells = [*cells[:self.width], *[""] * (self.width - size)]
            even.append(cells)
        for column, cells in zip(self.columns, zip(*even)):
            column.add_text(cells)


def _uneven_note(uneven: int, rows: int, width: int, examples: list[tuple[int, int, str]]) -> str:
    """Rows with more or fewer values than the heading: how many, which lines, and what they hold."""
    some = "" if uneven == len(examples) else f" The first {len(examples)}:"
    note = [f"{uneven:,} of {_many(rows, 'row')} {'has' if uneven == 1 else 'have'} more or fewer values than the "
            f"{_many(width, 'column')} of the heading, so a value may stand under the wrong name.{some}"]
    for line, size, text in examples:
        text = text.replace("\n", " ")
        note.append(f"  Line {line:,} has {size}: {text[:_UNEVEN_CHARS]}{'…' if len(text) > _UNEVEN_CHARS else ''}")
    note.append("They are counted as rows. One with too many values isn't in the statistics.")
    return "\n".join(note)


# ── Excel ────────────────────────────────────────────────────────────────────

def _read_excel(source: str | Path | io.BytesIO, sheet: str, page: _Page) -> _Table:
    import pandas as pd

    with pd.ExcelFile(source) as book:
        target = sheet if sheet in book.sheet_names else book.sheet_names[0]
        notes = [f"Sheets: {', '.join(map(str, book.sheet_names))}"]
        if sheet and sheet != target:
            notes.append(f"(Requested sheet '{sheet}' not found — reading '{target}' instead)")
        notes.append(f"Reading sheet: '{target}'")
        # Cells as they are: no heading, no types guessed, no text read as "missing".
        cells = pd.read_excel(book, sheet_name=target, header=None, dtype=object, na_filter=False)
    rows = cells.itertuples(index=False, name=None)
    names = [_cell(value) for value in next(rows, ())]
    for row in rows:
        if not page.skips():
            page.add(_csv_line(row))
    columns = [_Column(name.strip() or "(no name)") for name in names]
    for index, column in enumerate(columns):
        column.add([value for value in cells.iloc[1:, index] if not _is_empty(value)])
    return _Table(columns, page.count, _csv_line(names), notes)


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value)


def _cell(value: Any) -> str:
    """An Excel cell as text. Whole numbers have no ".0", a date without a time is only a date."""
    if value is None:
        return ""
    if isinstance(value, float):  # pandas gives an error cell (#N/A, #DIV/0!) as nan
        return f"{value:.15g}" if math.isfinite(value) else "#ERROR"
    if isinstance(value, datetime):
        text = value.isoformat(sep=" ")
        return text.removesuffix(" 00:00:00")
    return value.isoformat() if isinstance(value, date) else str(value)


def _csv_line(values: Iterable[Any]) -> str:
    line = io.StringIO()
    csv.writer(line, lineterminator="").writerow([_cell(value) for value in values])
    return line.getvalue()


# ── JSON ─────────────────────────────────────────────────────────────────────

def _read_json(source: str | Path | io.BytesIO, by_lines: bool, page: _Page) -> _Table:
    from row_bot.text_files import decode

    data = source.getvalue() if isinstance(source, io.BytesIO) else Path(source).read_bytes()
    notes: list[str] = []
    try:
        text = decode(data, "strict")[0]
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")
        notes.append(_NOT_UTF8)
    del data
    try:
        rows = _json_lines(text, notes) if by_lines else _json_rows(text, notes)
        return _json_table(rows, page, notes)
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, NotATable):
            raise
        raise NotATable(f"It isn't valid JSON ({exc}), so this is its text.") from None


def _json_table(rows: Iterable[tuple[Any, str]], page: _Page, notes: list[str]) -> _Table:
    columns: dict[str, _Column] = {}
    objects = 0
    for value, text in rows:
        if not page.skips():
            page.add(text)
        if not isinstance(value, dict):
            continue
        objects += 1
        for key, cell in value.items():
            column = columns.get(key) or columns.setdefault(key, _Column(key))
            if not _is_empty(cell):
                column.add([cell])
    return _Table(list(columns.values()), objects, "", notes)


def _json_lines(text: str, notes: list[str]) -> Iterator[tuple[Any, str]]:
    wrong: list[int] = []
    for number, line in enumerate(text.split("\n"), 1):
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except ValueError:
            value = None
            wrong.append(number)
        yield value, line
    if wrong:
        which = ", ".join(f"{number:,}" for number in wrong[:_UNEVEN_SHOWN])
        more = f" and {len(wrong) - _UNEVEN_SHOWN:,} more" if len(wrong) > _UNEVEN_SHOWN else ""
        notes.append(f"{_many(len(wrong), 'row')} not valid JSON: line {which}{more}. Counted as rows, not in the "
                     "statistics.")


def _json_rows(text: str, notes: list[str]) -> Iterator[tuple[Any, str]]:
    """The items of a list, or of the first list of objects in an object, each with its own text in the file."""
    start = _JSON_SPACE.match(text, 0).end()
    if text[start:start + 1] == "[":
        yield from ((value, part) for _key, value, part, _at in _json_items(text, start))
        return
    if text[start:start + 1] != "{":
        raise NotATable
    items = list(_json_items(text, start))
    rows = next((item for item in items if isinstance(item[1], list) and item[1]
                 and isinstance(item[1][0], dict)), None)
    if rows is None:
        raise NotATable
    notes.append(f"The rows are the list under '{rows[0]}'.")
    beside = ", ".join(f"{json.dumps(key, ensure_ascii=False)}: {part}" for key, _value, part, _at in items
                       if key != rows[0])
    if beside:
        notes.append(f"Beside it: {beside[:2_000]}{'… (cut)' if len(beside) > 2_000 else ''}")
    at = rows[3]
    del items, rows
    yield from ((value, part) for _key, value, part, _at in _json_items(text, at))


_JSON_SPACE = re.compile(r"[ \t\r\n]*")


def _json_items(text: str, start: int) -> Iterator[tuple[str, Any, str, int]]:
    """The items of the list or object at *start*: (key, value, its text, where that starts)."""
    read = json.JSONDecoder().raw_decode
    keyed, at, closing = text[start] == "{", start + 1, "}" if text[start] == "{" else "]"
    at = _JSON_SPACE.match(text, at).end()
    if text[at:at + 1] == closing:
        return _json_end(text, at, start)
    while True:
        key = ""
        if keyed:
            key, at = read(text, at)
            at = _expect(text, at, ":")
        value, end = read(text, at)
        yield key, value, text[at:end], at
        at = _JSON_SPACE.match(text, end).end()
        if text[at:at + 1] == closing:
            return _json_end(text, at, start)
        at = _expect(text, at, ",")


def _expect(text: str, at: int, mark: str) -> int:
    at = _JSON_SPACE.match(text, at).end()
    if text[at:at + 1] != mark:
        raise json.JSONDecodeError(f"Expecting '{mark}'", text, at)
    return _JSON_SPACE.match(text, at + 1).end()


def _json_end(text: str, at: int, start: int) -> None:
    """Nothing may follow the outermost list or object."""
    if not text[:start].strip() and text[at + 1:].strip():
        raise json.JSONDecodeError("Extra data", text, at + 1)


# ── Words ────────────────────────────────────────────────────────────────────

def _show(table: _Table, page: _Page, name: str, *, summary: bool, max_chars: int, read_on: str) -> str:
    rows = page.count
    width = f" × {_many(len(table.columns), 'column')}" if table.columns else ""
    header = " (the header row isn't counted)" if table.heading else ""
    head = [f"[{_label(name)}: {name} | {_many(rows, 'row')}{width}{header}]"]
    if summary:
        head += table.notes
        head += _column_lines(table, max_chars // 4)
    elif table.notes:
        head += [note.split("\n")[0] for note in table.notes]
    if rows and page.first > rows:
        return "\n\n".join([*head, f"[Row {page.first:,} is past the end: the table has {_many(rows, 'row')}.]"])
    heading = [table.heading[:max_chars // 4]] if table.heading else []
    # The summary takes room too: rows that no longer fit wait for the next page, whole.
    room = max_chars - sum(len(part) + 2 for part in [*head, *heading]) - 300
    while len(page.shown) > 1 and page.size > room:
        page.size -= len(page.shown.pop()) + 1
    cut = ""
    if page.shown and len(page.shown[0]) > max(room, 1_000):
        cut = _cut_first(page, max(room, 1_000))
    last = page.first + len(page.shown) - 1
    body = "\n".join(chain(heading, page.shown))
    if not rows:
        end = "[No rows.]"
    else:
        end = f"Rows {page.first:,}–{last:,} of {rows:,}."
        if last == rows:
            end += " End of the table."
        else:
            end += f" {rows - last:,} more aren't shown. {read_on.replace('{offset}', str(last + 1))}".rstrip()
        end = f"[{end}{cut}]"
    return "\n\n".join([*head, "\n".join(part for part in (body, end) if part)])


def _cut_first(page: _Page, room: int) -> str:
    """A row longer than a page: its start, and how to read the rest of it."""
    from row_bot.tool_outputs import READER_TOOL_NAME, current_thread_id, spill

    row = page.shown[0]
    page.shown[0] = row[:room]
    handle = spill(row, source="workspace_read_file") if current_thread_id() else None
    rest = f'; read the rest with {READER_TOOL_NAME}(handle="{handle}", offset={room})' if handle else ""
    return f" Row {page.first:,} is {len(row):,} characters and is cut here{rest}."


def _column_lines(table: _Table, room: int) -> list[str]:
    if not table.columns:
        return []
    names, stats = [], []
    for column in table.columns:
        numbers = column.numbers if column.filled else None
        kind = "number" if numbers is not None else "text"
        empty = table.rows - column.filled
        names.append(f"  {column.name} ({kind}{f', {empty:,} empty' if empty else ''})")
        if numbers is not None:
            stats.append(f"  {column.name}: {_statistics(numbers)}")
    parts = ["Columns:\n" + _within(names, room)]
    if stats:
        parts.append("Statistics (columns of numbers):\n" + _within(stats, room))
    return parts


def _within(lines: list[str], room: int) -> str:
    size = 0
    for index, line in enumerate(lines):
        size += len(line) + 1
        if size > room and index:
            return "\n".join([*lines[:index], f"  … and {len(lines) - index:,} more"])
    return "\n".join(lines)


def _statistics(numbers: array) -> str:
    import numpy as np

    values = np.frombuffer(numbers, dtype=float)
    std = values.std(ddof=1) if len(values) > 1 else math.nan
    return (f"min={_fmt(values.min())}, max={_fmt(values.max())}, mean={_fmt(values.mean())}, "
            f"median={_fmt(np.median(values))}, std={_fmt(std)}")


def _fmt(value: float) -> str:
    """Format a numeric value for display."""
    if not math.isfinite(value):
        return "N/A"
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return f"{value:,.4f}".rstrip("0").rstrip(".")


def _label(name: str) -> str:
    return Path(name).suffix.lstrip(".").upper()


def _many(count: int, what: str) -> str:
    return f"{count:,} {what}{'' if count == 1 else 's'}"
