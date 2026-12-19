"""A table read by the file tool: no row lost, no cell changed, and every row within reach."""
from __future__ import annotations

import io
import json
import re
from datetime import date, datetime

import pytest

from row_bot import tool_outputs
from row_bot.data_reader import read_data_file
from row_bot.file_context import process_attached_files

pytestmark = pytest.mark.subsystem


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(tool_outputs, "current_thread_id", lambda: "thread-tables")
    folder = tmp_path / "workspace"
    folder.mkdir()
    return folder


@pytest.fixture
def read(workspace):
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool

    tool = _make_pdf_aware_read_tool(str(workspace))

    def run(name: str, **arguments) -> str:
        return tool.invoke({"file_path": name, **arguments})

    return run


def _save_excel(path, *rows) -> None:
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    book.save(path)


def _next_offset(page: str) -> int | None:
    found = re.search(r"Continue with offset=(\d+)", page)
    return int(found[1]) if found else None


def _read_all(read, name: str, **arguments) -> list[str]:
    """Every page, following the offset each one names."""
    pages = [read(name, **arguments)]
    while (offset := _next_offset(pages[-1])) is not None:
        assert len(pages) < 500
        pages.append(read(name, offset=offset, **arguments))
    return pages


# ── No row is lost ──────────────────────────────────────────────────────────

def test_rows_with_too_many_or_too_few_values_are_counted_named_and_shown(workspace, read):
    (workspace / "tickets.csv").write_text(
        "id,severity,title\n1,S1,Printer\n2,S1,Printer, again\n3,S2,VPN\n4,S3\n5,S3,Fan\n", encoding="utf-8")

    page = read("tickets.csv")

    assert "5 rows × 3 columns" in page
    assert "2 of 5 rows have more or fewer values" in page
    assert "Line 3 has 4: 2,S1,Printer, again" in page
    assert "Line 5 has 2: 4,S3" in page
    for row in ("1,S1,Printer", "2,S1,Printer, again", "3,S2,VPN", "4,S3", "5,S3,Fan"):
        assert re.search(rf"^{row}$", page, re.M), row
    assert "Rows 1–5 of 5. End of the table." in page


def test_only_the_first_uneven_rows_are_spelled_out(workspace, read):
    (workspace / "a.csv").write_text("a,b\n" + "".join(f"{i},x,{'y' * 900}\n" for i in range(30)), encoding="utf-8")

    page = read("a.csv")

    assert "30 of 30 rows have more or fewer values" in page
    assert len(re.findall(r"^  Line \d+ has 3: ", page, re.M)) == 5


def test_one_value_more_in_every_row_does_not_move_the_names(workspace, read):
    (workspace / "shift.csv").write_text("name,age\nr1,Ada,36\nr2,Bo,41\n", encoding="utf-8")

    page = read("shift.csv")

    assert "2 rows × 2 columns" in page and "2 of 2 rows have more or fewer values" in page
    assert "r1,Ada,36" in page
    assert "mean=" not in page  # no statistics under a name that may not be theirs


def test_commas_at_the_end_of_every_row_are_no_fault(workspace, read):
    (workspace / "a.csv").write_text("a,b\n1,2,\n3,4,\n", encoding="utf-8")
    (workspace / "b.csv").write_text("a,b,\n1,2\n3,4\n", encoding="utf-8")

    for name in ("a.csv", "b.csv"):
        page = read(name)
        assert "2 rows" in page and "more or fewer" not in page
        assert "b: min=2, max=4, mean=3" in page


def test_a_line_break_inside_quotes_is_one_row_and_empty_lines_are_mentioned(workspace, read):
    (workspace / "notes.csv").write_bytes(b'id,note\r\n1,"first\r\nsecond"\r\n\r\n2,plain\r\n')

    page = read("notes.csv")

    assert "2 rows × 2 columns" in page and "1 empty line not counted" in page
    assert '1,"first\nsecond"\n2,plain' in page
    assert '1,"first\nsecond"' in read("notes.csv", offset=1, limit=1)
    assert read("notes.csv", offset=2).count("second") == 0


def test_a_quote_that_is_never_closed_gives_the_text_instead_of_a_wrong_count(workspace, read):
    (workspace / "open.csv").write_text('id,size\n1,"6 inch\n2,7 inch\n3,8 inch\n', encoding="utf-8")

    page = read("open.csv")

    assert "never closed" in page and "row" not in page.split("\n")[0].split("never")[0]
    assert "2,7 inch\n3,8 inch" in page


# ── Cells as they are ───────────────────────────────────────────────────────

def test_csv_cells_are_shown_as_they_stand_in_the_file(workspace, read):
    row = "00123,+441632960001,NA,None,4.10,,nan,1e3"
    (workspace / "codes.csv").write_text(
        f"code,phone,country,note,price,gap,word,size\n{row}\n00045,01632960002,GB,n/a,5.00,,x,2e3\n", encoding="utf-8")

    page = read("codes.csv")

    assert row in page
    assert "price: min=4.1, max=5, mean=4.55" in page and "size: min=1000, max=2000" in page
    for name in ("code", "phone", "country", "note", "word"):
        assert f"{name} (text)" in page and f"{name}: min" not in page
    assert "gap (text, 2 empty)" in page


@pytest.mark.parametrize("rows", [1, 20_000])  # the letter in the first block read, and far down the file
def test_a_csv_in_the_windows_code_page_keeps_its_letters_and_says_so(workspace, read, rows):
    plain = "".join(f"{i:05d},Schmidt,1\n" for i in range(1, rows))
    (workspace / "excel.csv").write_bytes(f"code,name,n\n{plain}{rows:05d},Müller €,5\n".encode("cp1252"))

    page = read("excel.csv")
    last = read("excel.csv", offset=rows)

    assert f"{rows:,} row" in page and "isn't UTF-8" in page and "Windows-1252" in page
    assert f"{rows:05d},Müller €,5" in last and "isn't UTF-8" in last and "Rows" in last
    assert "max=5" in page


@pytest.mark.parametrize("codec", ["utf-8", "utf-8-sig", "utf-16"])
def test_a_unicode_csv_needs_no_note(workspace, read, codec):
    (workspace / "a.csv").write_bytes("näme,n\nMüller €,5\n".encode(codec))

    page = read("a.csv")

    assert "1 row × 2 columns" in page and "näme (text)" in page and "Müller €,5" in page
    assert "UTF-8" not in page


def test_json_rows_in_the_windows_code_page_keep_their_letters_too(workspace, read):
    (workspace / "a.json").write_bytes('[{"name": "Müller"}]'.encode("cp1252"))

    assert '{"name": "Müller"}' in read("a.json") and "isn't UTF-8" in read("a.json")


def test_one_code_among_numbers_makes_the_column_text(workspace, read):
    (workspace / "a.csv").write_text("n\n" + "7\n" * 6_000 + "007\n", encoding="utf-8")

    assert "n (text)" in read("a.csv")


def test_the_count_says_that_the_header_row_is_not_in_it(workspace, read):
    rows = [["sku", "qty"], *([f"A{i}", i] for i in range(95))]
    _save_excel(workspace / "stock.xlsx", *rows)
    (workspace / "stock.csv").write_text("\n".join(f"{a},{b}" for a, b in rows) + "\n", encoding="utf-8")
    (workspace / "stock.json").write_text(json.dumps([{"sku": a, "qty": b} for a, b in rows[1:]]), encoding="utf-8")

    for name in ("stock.xlsx", "stock.csv"):
        assert "95 rows × 2 columns (the header row isn't counted)" in read(name)
    assert "95 rows × 2 columns]" in read("stock.json"), "its rows carry their own names: there is no header row"


def test_excel_cells_keep_their_kind(workspace, read):
    _save_excel(workspace / "book.xlsx",
                ["code", "country", "qty", "price", "day", "seen", "gap"],
                ["00123", "NA", 5, 4.25, date(2026, 12, 1), datetime(2026, 12, 1, 9, 30), "x"],
                ["00045", "None", 7, 5, date(2026, 12, 2), datetime(2026, 12, 2, 10, 0), None])

    page = read("book.xlsx")

    assert "00123,NA,5,4.25,2026-12-01,2026-12-01 09:30:00,x" in page
    assert "00045,None,7,5,2026-12-02,2026-12-02 10:00:00," in page
    assert "code (text)" in page and "qty: min=5, max=7, mean=6" in page
    assert "gap (text, 1 empty)" in page


def test_json_rows_keep_their_own_text(workspace, read):
    (workspace / "a.json").write_text(
        '[{"code": "00123", "qty": 5, "price": 4.10}, {"code": "7", "qty": null, "price": 5}]', encoding="utf-8")

    page = read("a.json")

    assert '{"code": "00123", "qty": 5, "price": 4.10}\n{"code": "7", "qty": null, "price": 5}' in page
    assert "2 rows × 3 columns" in page
    assert "qty (number, 1 empty)" in page and "code (text)" in page


def test_a_list_inside_a_json_object_is_the_table_and_the_rest_is_not_lost(workspace, read):
    (workspace / "dump.json").write_text(
        json.dumps({"page": 3, "items": [{"id": i} for i in range(5)], "more": True}), encoding="utf-8")

    page = read("dump.json")

    assert "5 rows" in page and "the list under 'items'" in page
    assert '"page": 3' in page and '"more": true' in page


def test_a_settings_file_reads_as_its_own_text(workspace, read):
    text = json.dumps({"a": {"b": [1, 2, 3]}, "long": "x" * 300}, indent=2)
    (workspace / "settings.json").write_text(text, encoding="utf-8", newline="\n")
    (workspace / "broken.json").write_text('{"a": 1,}\n', encoding="utf-8", newline="\n")

    assert read("settings.json") == text
    assert '{"a": 1,}' in read("broken.json") and "isn't valid JSON" in read("broken.json")


def test_a_bad_line_in_json_lines_is_counted_and_named(workspace, read):
    (workspace / "log.jsonl").write_text('{"n": 1}\n{"n": \n{"n": 3}\n', encoding="utf-8")

    page = read("log.jsonl")

    assert "3 rows" in page and "1 row not valid JSON: line 2" in page
    assert '\n{"n":\n' in page and "n: min=1, max=3" in page


# ── Every row within reach ──────────────────────────────────────────────────

def _thousand(workspace, name: str) -> None:
    items = [{"sku": f"SKU-{i:04d}", "qty": i} for i in range(1, 1_001)]
    if name.endswith(".xlsx"):
        _save_excel(workspace / name, ["sku", "qty"], *([item["sku"], item["qty"]] for item in items))
    elif name == "lines.json":
        (workspace / name).write_text(json.dumps(items, indent=2), encoding="utf-8")
    elif name.endswith(".json"):
        (workspace / name).write_text(json.dumps(items), encoding="utf-8")
    else:
        mark = "\t" if name.endswith(".tsv") else ","
        (workspace / name).write_text(
            f"sku{mark}qty\n" + "".join(f"{i['sku']}{mark}{i['qty']}\n" for i in items), encoding="utf-8")


@pytest.mark.parametrize("name", ["stock.csv", "stock.tsv", "stock.xlsx", "one-line.json", "lines.json"])
def test_the_offset_each_page_names_reaches_every_row_once(workspace, read, name):
    _thousand(workspace, name)

    pages = _read_all(read, name, limit=300)

    assert "1,000 rows × 2 columns" in pages[0] and len(pages) > 3
    found = [int(sku) for page in pages for sku in re.findall(r"SKU-(\d{4})", page)]
    assert found == list(range(1, 1_001))
    assert "SKU-0900" in read(name, offset=900, limit=1) and "SKU-0901" not in read(name, offset=900, limit=1)
    assert "Row 1,001 is past the end: the table has 1,000 rows." in read(name, offset=1_001)


@pytest.mark.parametrize("width", [40, 700, 3_000, 24_000])
def test_a_page_cut_by_its_size_ends_on_a_whole_row_and_names_the_next(workspace, read, width):
    rows = [f"{i},{'abcdefg ' * (width // 8)}end{i}" for i in range(1, 201)]
    (workspace / "wide.csv").write_text("id,text\n" + "\n".join(rows) + "\n", encoding="utf-8")

    pages = _read_all(read, "wide.csv")

    assert all(len(page) <= tool_outputs.PAGE_CHARS for page in pages)
    shown = [line for page in pages for line in page.split("\n") if re.match(r"\d+,abc", line)]
    assert shown == rows


def test_a_row_longer_than_a_page_is_cut_and_its_rest_can_be_read(workspace, read):
    (workspace / "long.csv").write_text(f"id,text\n1,{'a' * 120_000}END\n2,short\n", encoding="utf-8")

    page = read("long.csv")

    assert len(page) <= tool_outputs.PAGE_CHARS
    found = re.search(r'Row 1 is 120,005 characters and is cut here; read the rest with '
                      r'read_tool_output\(handle="(out_\w+)", offset=(\d+)\)', page)
    assert found and _next_offset(page) == 2
    rest, offset = "", int(found[2])
    while "END" not in rest:
        rest = tool_outputs.read_tool_output(found[1], offset=offset)
        offset += tool_outputs.READ_CHARS
    assert "2,short" in read("long.csv", offset=2)


def test_a_table_with_a_thousand_columns_still_fits_and_shows_its_rows(workspace, read):
    names = [f"column_{i:04d}_with_a_long_name" for i in range(1_500)]
    (workspace / "wide.csv").write_text(",".join(names) + "\n" + (",".join(["1"] * 1_500) + "\n") * 50, encoding="utf-8")

    pages = _read_all(read, "wide.csv")

    assert all(len(page) <= tool_outputs.PAGE_CHARS for page in pages)
    assert "1,500 columns" in pages[0] and re.search(r"… and [\d,]+ more", pages[0])
    assert sum(page.count(",".join(["1"] * 1_500)) for page in pages) == 50


def test_empty_tables_say_so(workspace, read):
    (workspace / "head.csv").write_text("a,b\n", encoding="utf-8")
    (workspace / "none.csv").write_text("", encoding="utf-8")
    (workspace / "none.json").write_text("[]", encoding="utf-8")
    _save_excel(workspace / "none.xlsx")

    for name in ("head.csv", "none.csv", "none.json", "none.xlsx"):
        assert "0 rows" in read(name) and "[No rows.]" in read(name), name


# ── Files sent in a chat or a channel ───────────────────────────────────────

def test_a_file_sent_to_a_channel_says_what_is_missing_without_naming_an_offset():
    data = ("code,n\n" + "".join(f"{i:05d},{i}\n" for i in range(1, 1_001))).encode()

    text = read_data_file(io.BytesIO(data), name="codes.csv", max_chars=4_000)

    assert len(text) <= 4_000 and "offset" not in text
    last, missing = re.search(r"Rows 1–(\d+) of 1,000\. (\d+) more aren't shown", text).groups()
    assert int(last) + int(missing) == 1_000
    assert f"{int(last):05d},{int(last)}\n" in text and f"{int(last) + 1:05d}" not in text


def test_a_settings_file_sent_to_a_chat_is_its_own_text():
    text = read_data_file(io.BytesIO(b'{"mode": "fast", "n": 4.10}'), name="a.json", max_chars=4_000)

    assert '{"mode": "fast", "n": 4.10}' in text


def test_attached_tables_cut_to_fit_still_end_on_a_whole_row(monkeypatch):
    import row_bot.file_context as file_context

    monkeypatch.setattr(file_context, "file_budget", lambda model=None: 6_000)
    data = ("code,text\n" + "".join(f"{i:05d},{'word ' * 20}end{i}\n" for i in range(1, 301))).encode()

    context, _images, warnings = process_attached_files(
        [{"name": "one.csv", "data": data}, {"name": "two.csv", "data": data}], None, {})

    assert len(re.findall(r"Rows 1–\d+ of 300\. \d+ more aren't shown\. Read them with workspace_read_file", context)) == 2
    assert len(context) <= 6_000 + 10
    for row in re.findall(r"^\d{5},.*$", context, re.M):
        assert re.fullmatch(r"\d{5},(word ){20}end\d+", row)
    assert warnings
