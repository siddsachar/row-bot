from __future__ import annotations

import base64
import re
import struct
import sys
from types import SimpleNamespace

import pytest


PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMB/6X"
    "8z9sAAAAASUVORK5CYII="
)


def _set_workspace(tmp_path, monkeypatch):
    data_dir = tmp_path / ".row-bot"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(data_dir))
    inbox = tmp_path / "inbox"
    workspace = tmp_path / "workspace"
    import row_bot.channels.media as media
    from row_bot.tools import registry

    monkeypatch.setattr(media, "_INBOX_DIR", inbox)
    registry.set_tool_config("filesystem", "workspace_root", str(workspace))
    # Auto, a new chat's level: a new file in the workspace is saved without asking (#1822).
    monkeypatch.setattr("row_bot.tools.approval_gate.current_approval_mode", lambda: "auto")
    return workspace


def test_a_chat_attachment_is_kept_once_and_read_by_its_name(tmp_path, monkeypatch, reload_for_data_dir):
    """S2: a file attached in the app stays in its chat only (no inbox or "Received Files" copies); the model is
    told its name, and workspace_read_file reads it from the chat."""
    workspace = _set_workspace(tmp_path, monkeypatch)
    (threads,) = reload_for_data_dir(tmp_path / ".row-bot", "row_bot.threads")
    from row_bot.application.attachment_context import prepared_attachments
    from row_bot.application.attachments import read_attachment, register_attachment
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool

    chat = threads.create_thread("Notes", seed_default_skills=False)
    kept = register_attachment(chat, "note.txt", b"hello from the chat")
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: chat)
    files = [{"name": kept["name"], "data": read_attachment(kept["attachment_ref"])[1]}]

    with prepared_attachments(chat, files) as context:
        assert ('In this chat as note.txt. For full file access, call workspace_read_file with file_path '
                '"note.txt". It isn\'t in the workspace: to use it from code, first copy it there with '
                'workspace_copy_file from "note.txt".') in context

    assert not (workspace / "Received Files").exists() and not (tmp_path / "inbox").exists()
    read_tool = _make_pdf_aware_read_tool(str(workspace))
    assert read_tool.invoke({"file_path": "note.txt"}) == "hello from the chat"


def _chat_with_files(tmp_path, monkeypatch, reload_for_data_dir, *named: tuple[str, bytes]):
    workspace = _set_workspace(tmp_path, monkeypatch)
    workspace.mkdir(parents=True, exist_ok=True)
    (threads,) = reload_for_data_dir(tmp_path / ".row-bot", "row_bot.threads")
    from row_bot.application.attachments import register_attachment

    chat = threads.create_thread("Reports", seed_default_skills=False)
    monkeypatch.setattr("row_bot.tool_outputs.current_thread_id", lambda: chat)
    return workspace, [register_attachment(chat, name, data)["name"] for name, data in named]


def test_the_name_an_attachment_is_given_reads_that_attachment_not_a_workspace_file(
        tmp_path, monkeypatch, reload_for_data_dir):
    """S2: the line names the chat's file; a workspace file of the same name never stands in for it, and is
    still read as "./name"."""
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool

    workspace, _names = _chat_with_files(tmp_path, monkeypatch, reload_for_data_dir, ("report.txt", b"new report"))
    (workspace / "report.txt").write_text("old report", encoding="utf-8")
    read_tool = _make_pdf_aware_read_tool(str(workspace))

    assert read_tool.invoke({"file_path": "report.txt"}) == (
        'This is the file attached to this chat; the workspace\'s own report.txt is "./report.txt".\nnew report')
    assert read_tool.invoke({"file_path": "./report.txt"}) == "old report"


def test_two_attachments_of_one_name_in_a_chat_each_keep_a_name_of_their_own(
        tmp_path, monkeypatch, reload_for_data_dir):
    """S2: a second image.png in the chat is image-2.png, so the first message's line still reads the first."""
    from row_bot.file_context import process_attached_files
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool

    workspace, names = _chat_with_files(tmp_path, monkeypatch, reload_for_data_dir,
                                        ("notes.txt", b"first notes"), ("notes.txt", b"second notes"))
    read_tool = _make_pdf_aware_read_tool(str(workspace))

    assert names == ["notes.txt", "notes-2.txt"]
    context, _images, _warnings = process_attached_files([{"name": names[1], "data": b"second notes"}], None, {})
    assert 'workspace_read_file with file_path "notes-2.txt"' in context
    assert read_tool.invoke({"file_path": "notes.txt"}) == "first notes"
    assert read_tool.invoke({"file_path": "notes-2.txt"}) == "second notes"


def test_code_gets_an_attachment_by_copying_it_into_the_workspace_by_its_name(
        tmp_path, monkeypatch, reload_for_data_dir):
    """S2: an attachment isn't a workspace file, so a script reaches it through a copy made by its name, even
    when the workspace already has an older file of that name."""
    from row_bot.tools.filesystem_tool import FileSystemTool

    workspace, _names = _chat_with_files(tmp_path, monkeypatch, reload_for_data_dir, ("data.csv", b"a,b\n1,2\n"))
    (workspace / "data.csv").write_text("old,data\n", encoding="utf-8")
    filesystem = FileSystemTool()
    monkeypatch.setattr(filesystem, "_get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr(filesystem, "_get_selected_operations", lambda: ["copy_file"])
    copy = {tool.name: tool for tool in filesystem.as_langchain_tools()}["workspace_copy_file"]

    result = copy.invoke({"source_path": "data.csv", "destination_path": "work/data.csv"})

    assert (workspace / "work" / "data.csv").read_bytes() == b"a,b\n1,2\n"
    assert result.startswith("Copied data.csv from this chat to ") and result.endswith(
        'in the workspace. The workspace\'s own data.csv is "./data.csv".')
    copy.invoke({"source_path": "./data.csv", "destination_path": "work/old.csv"})
    assert (workspace / "work" / "old.csv").read_text(encoding="utf-8") == "old,data\n"


def test_an_attachment_copied_under_its_own_name_is_not_called_the_workspaces_own_file(
        tmp_path, monkeypatch, reload_for_data_dir):
    """S2: copying an attachment into a workspace without that name says only that it was copied."""
    from row_bot.tools.filesystem_tool import FileSystemTool

    workspace, _names = _chat_with_files(tmp_path, monkeypatch, reload_for_data_dir, ("sales.csv", b"a,b\n1,2\n"))
    filesystem = FileSystemTool()
    monkeypatch.setattr(filesystem, "_get_workspace_root", lambda: str(workspace))
    monkeypatch.setattr(filesystem, "_get_selected_operations", lambda: ["copy_file"])
    copy = {tool.name: tool for tool in filesystem.as_langchain_tools()}["workspace_copy_file"]

    result = copy.invoke({"source_path": "sales.csv", "destination_path": "sales.csv"})

    assert (workspace / "sales.csv").read_bytes() == b"a,b\n1,2\n"
    assert result.startswith("Copied sales.csv from this chat to ") and result.endswith(" in the workspace.")


def test_process_attached_files_includes_original_names_chat_hints_and_cache(monkeypatch):
    from row_bot.file_context import process_attached_files
    import row_bot.data_reader as data_reader

    class FakePage:
        def extract_text(self):
            return "pdf body"

    class FakePdfReader:
        def __init__(self, source):
            self.pages = [FakePage()]

    monkeypatch.setitem(sys.modules, "pypdf", SimpleNamespace(PdfReader=FakePdfReader))
    monkeypatch.setattr(
        data_reader,
        "read_data_file",
        lambda source, *, name="", **_options: f"summary for {name}",
    )

    files = [
        {"name": "note.txt", "data": b"hello"},
        {"name": "rows.csv", "data": b"a,b\n1,2\n"},
        {"name": "doc.json", "data": b'{"a": 1}'},
        {"name": "book.xlsx", "data": b"xlsx"},
        {"name": "legacy.xls", "data": b"xls"},
        {"name": "paper.pdf", "data": b"%PDF"},
        {"name": "photo.png", "data": PNG_1X1},
    ]
    cache = {}

    context, images, warnings = process_attached_files(files, None, cache, model_name="qwen")

    assert warnings == []
    for f in files:
        assert (f'In this chat as {f["name"]}. For full file access, call workspace_read_file with file_path '
                f'"{f["name"]}".') in context
    assert "pdf body" in context
    assert "summary for book.xlsx" in context
    assert images
    assert set(cache) == {"rows.csv", "doc.json", "book.xlsx", "legacy.xls"}


def test_workspace_read_file_reads_received_file_paths_and_bare_alias(tmp_path, monkeypatch):
    workspace = _set_workspace(tmp_path, monkeypatch)
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool
    received = workspace / "Received Files"
    received.mkdir(parents=True)
    (received / "note.txt").write_text("hello", encoding="utf-8")
    (received / "rows.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (received / "doc.json").write_text('[{"a": 1, "b": 2}]', encoding="utf-8")
    (received / "photo.png").write_bytes(PNG_1X1)

    class FakePage:
        def extract_text(self):
            return "pdf body"

    class FakePdfReader:
        def __init__(self, source):
            self.pages = [FakePage()]

    monkeypatch.setitem(sys.modules, "pypdf", SimpleNamespace(PdfReader=FakePdfReader))
    (received / "paper.pdf").write_bytes(b"%PDF")

    read_tool = _make_pdf_aware_read_tool(str(workspace))

    assert read_tool.invoke({"file_path": "Received Files/note.txt"}) == "hello"
    assert read_tool.invoke({"file_path": "note.txt"}) == "hello"
    assert "rows.csv" in read_tool.invoke({"file_path": "Received Files/rows.csv"})
    assert "doc.json" in read_tool.invoke({"file_path": "Received Files/doc.json"})
    assert "pdf body" in read_tool.invoke({"file_path": "Received Files/paper.pdf"})
    image = read_tool.invoke({"file_path": "Received Files/photo.png"})
    # Nothing is shown by reading it: the result says so, and how to show it (no "shown inline" claim).
    assert image.startswith("Image: Received Files/photo.png (") and "shown inline" not in image
    assert image.endswith("to show it to the person, use present.")


def test_workspace_read_file_reads_xlsx_when_dependency_available(tmp_path, monkeypatch):
    pytest.importorskip("openpyxl")
    import pandas as pd

    workspace = _set_workspace(tmp_path, monkeypatch)
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool
    received = workspace / "Received Files"
    received.mkdir(parents=True)
    path = received / "book.xlsx"
    pd.DataFrame({"a": [1], "b": [2]}).to_excel(path, index=False)

    result = _make_pdf_aware_read_tool(str(workspace)).invoke({"file_path": "Received Files/book.xlsx"})

    assert "book.xlsx" in result
    assert "a" in result
    assert "b" in result


def _old_excel_file(*rows) -> bytes:
    """An .xls file as Excel 2.1 wrote it, the one kind simple enough to write by hand: a record for each cell."""
    def record(kind: int, data: bytes) -> bytes:
        return struct.pack("<HH", kind, len(data)) + data

    cells = b""
    for row, values in enumerate(rows):
        for column, value in enumerate(values):
            at = struct.pack("<HH3x", row, column)
            if isinstance(value, str):
                cells += record(4, at + bytes([len(value)]) + value.encode("cp1252"))
            else:
                cells += record(3, at + struct.pack("<d", value))
    return record(9, struct.pack("<HH", 7, 16)) + record(66, struct.pack("<H", 1252)) + cells + record(10, b"")


def test_an_old_excel_file_is_read_and_charted(tmp_path, monkeypatch):
    workspace = _set_workspace(tmp_path, monkeypatch)
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool
    received = workspace / "Received Files"
    received.mkdir(parents=True)
    path = received / "legacy.xls"
    path.write_bytes(_old_excel_file(["Café", "Cups", "Price"], ["Nørrebro", 12, 3.5], ["Østerbro", 7, 4]))

    result = _make_pdf_aware_read_tool(str(workspace)).invoke({"file_path": "Received Files/legacy.xls"})

    assert "2 rows × 3 columns" in result
    assert {"Café,Cups,Price", "Nørrebro,12,3.5", "Østerbro,7,4"} <= set(result.splitlines())

    from row_bot.tools.chart_tool import _create_chart

    chart = _create_chart("bar", "Received Files/legacy.xls", x_column="Café", y_column="Cups")

    assert "Chart created" in chart and "(2 data points)" in chart, chart


def test_transcript_reload_strips_hidden_attachment_context():
    from langchain_core.messages import HumanMessage
    from row_bot.file_context import wrap_attachment_context
    from row_bot.message_projection import langchain_messages_to_ui_messages

    hidden = wrap_attachment_context(
        "[Attached data file: rows.csv]\n"
        "Workspace path: Received Files/rows.csv\n"
        "For full file access, call workspace_read_file with this exact workspace-relative path.\n\n"
        "Columns:\n  a (int64)"
    )

    ui_messages = langchain_messages_to_ui_messages([
        HumanMessage(content=f"{hidden}\n\nplease total column a")
    ])

    assert ui_messages == [
        {"role": "user", "content": "\U0001f4ce rows.csv\n\nplease total column a"}
    ]


def _manual(monkeypatch, pages: int = 32):
    """A PDF of *pages* pages of about 600 characters; the fact sits on page 27."""

    class Page:
        def __init__(self, number):
            self.number = number

        def extract_text(self):
            fact = "The access code is QX-27.\n" if self.number == 27 else ""
            return f"Section {self.number}.\n{fact}" + "Field notes, routine checks.\n" * 20

    class Reader:
        def __init__(self, source):
            self.pages = [Page(number) for number in range(1, pages + 1)]

    monkeypatch.setitem(sys.modules, "pypdf", SimpleNamespace(PdfReader=Reader))


def test_a_long_pdf_says_which_pages_are_missing_and_where_to_read_on(tmp_path, monkeypatch):
    """B: the model saw pages 1-21 under "32 pages" and "[showing first 137,625 of 138,956 chars]", and said it
    had read all 32 pages. What it sees now names the missing pages, and the offset reads on from the first."""
    import row_bot.file_context as file_context
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool

    workspace = _set_workspace(tmp_path, monkeypatch)
    _manual(monkeypatch)
    monkeypatch.setattr(file_context, "file_budget", lambda _model=None: 10_000)
    (workspace / "Received Files").mkdir(parents=True)
    (workspace / "Received Files" / "manual.pdf").write_bytes(b"%PDF")
    files = [{"name": "manual.pdf", "data": b"%PDF", "workspace_path": "Received Files/manual.pdf"}]

    context, _images, warnings = file_context.process_attached_files(files, None, {}, model_name="qwen")

    head = context.splitlines()[0]
    shown = int(head.split("pages 1–")[1].split(" ")[0])
    assert 10 < shown < 27 and len(context) <= 10_000
    assert head == f"[Attached PDF: manual.pdf, 32 pages; pages 1–{shown} are shown here, pages {shown + 1}–32 are not]"
    end = context.splitlines()[-1]
    assert end.startswith(f"[Pages {shown + 1}–32 of manual.pdf aren't shown. Read them with workspace_read_file "
                          '(file_path "manual.pdf", offset ')
    assert end.endswith(") before saying the file doesn't hold something.]")
    assert f"--- Page {shown} ---" in context and f"--- Page {shown + 1} ---" not in context
    assert "Trimmed" not in context and " chars]" not in context and "QX-27" not in context
    assert warnings == [f"📎 manual.pdf: 32 pages, only the first {shown} shown"]

    offset = int(end.split(", offset ")[1].split(")")[0])
    read_on = _make_pdf_aware_read_tool(str(workspace)).invoke(
        {"file_path": "Received Files/manual.pdf", "offset": offset})
    assert read_on.startswith(f"--- Page {shown + 1} ---\n"), "the offset lands on the first page not shown"


def test_the_total_budget_cuts_each_attachment_on_a_page_or_line_and_says_so(tmp_path, monkeypatch):
    """G: a text file cut once, then again to share the budget, lost its own marker and read as 99.85% shown."""
    import row_bot.file_context as file_context
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool

    workspace = _set_workspace(tmp_path, monkeypatch)
    _manual(monkeypatch)
    monkeypatch.setattr(file_context, "file_budget", lambda _model=None: 12_000)
    terms = "".join(f"Clause {number}: standard terms apply.\n" for number in range(1, 400)) + "Schedule F: 3.75%.\n"
    (workspace / "Received Files").mkdir(parents=True)
    (workspace / "Received Files" / "terms.txt").write_text(terms, encoding="utf-8", newline="")
    files = [{"name": "manual.pdf", "data": b"%PDF", "workspace_path": "Received Files/manual.pdf"},
             {"name": "terms.txt", "data": terms.encode(), "workspace_path": "Received Files/terms.txt"}]

    context, _images, _warnings = file_context.process_attached_files(files, None, {}, model_name="qwen")

    pdf, text = context.split("\n\n[Attached file: terms.txt")
    text = "[Attached file: terms.txt" + text
    assert len(pdf) < 7_000 and len(text) < 7_000, "each cut to its share"
    assert ", 32 pages; pages 1–" in pdf.splitlines()[0] and pdf.splitlines()[-1].startswith("[Pages ")
    shown = int(text.splitlines()[0].split("lines 1–")[1].split(" ")[0])
    assert text.splitlines()[0] == (f"[Attached file: terms.txt, 400 lines; lines 1–{shown} are shown here, "
                                    f"lines {shown + 1}–400 are not]")
    assert text.splitlines()[-1] == (f"[Lines {shown + 1}–400 of terms.txt aren't shown. Read them with "
                                     f'workspace_read_file (file_path "terms.txt", offset {shown + 1}) '
                                     "before saying the file doesn't hold something.]")
    assert f"Clause {shown}: " in text and f"Clause {shown + 1}: " not in text and "Trimmed" not in context
    read_on = _make_pdf_aware_read_tool(str(workspace)).invoke(
        {"file_path": "Received Files/terms.txt", "offset": shown + 1})
    assert read_on.startswith(f"Clause {shown + 1}: "), "the offset lands on the first line not shown"


def test_a_file_that_fits_is_shown_whole_with_no_marker(monkeypatch):
    import row_bot.file_context as file_context

    _manual(monkeypatch, pages=3)
    monkeypatch.setattr(file_context, "file_budget", lambda _model=None: 10_000)
    files = [{"name": "manual.pdf", "data": b"%PDF"}, {"name": "note.txt", "data": b"one\ntwo\n"}]

    context, _images, warnings = file_context.process_attached_files(files, None, {}, model_name="qwen")

    pdf, note = context.split("\n\n[Attached file: note.txt]\n")
    assert pdf.startswith("[Attached PDF: manual.pdf, 3 pages]\nIn this chat as manual.pdf.")
    assert "--- Page 3 ---" in pdf and note.endswith("\none\ntwo") and warnings == []
    assert "aren't shown" not in context


def test_an_attached_table_says_how_to_read_the_rest(monkeypatch):
    import row_bot.file_context as file_context

    monkeypatch.setattr(file_context, "file_budget", lambda _model=None: 4_000)
    data = b"row,value\n" + b"one,two\n" * 1_000
    files = [{"name": "rows.csv", "data": data}, {"name": "more.csv", "data": data}]

    context, _images, _warnings = file_context.process_attached_files(files, None, {}, model_name="qwen")

    rows, more = context.split("\n\n[Attached data file: more.csv]")
    for part, name in ((rows, "rows.csv"), (more, "more.csv")):
        last = int(re.search(r"Rows 1–(\d+) of 1,000", part)[1])
        assert part.endswith(f"[Rows 1–{last} of 1,000. {1_000 - last} more aren't shown. Read them with "
                             f'workspace_read_file (file_path "{name}", offset {last + 1}) before saying the file '
                             "doesn't hold something.]")


def test_a_word_file_is_cut_on_a_paragraph_and_the_offset_reads_on_from_the_next(tmp_path, monkeypatch):
    """H1: a Word file was "unsupported" in chat though Documents takes it. It reads a paragraph a line, cut on
    a whole one, and the tile is told the same cut the model is."""
    import row_bot.file_context as file_context
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool
    from tests.fixtures.office_files import docx_bytes

    workspace = _set_workspace(tmp_path, monkeypatch)
    monkeypatch.setattr(file_context, "file_budget", lambda _model=None: 8_000)
    data = docx_bytes([f"Clause {number}: standard terms apply." for number in range(1, 400)]
                      + ["Schedule F: the rate is 3.75%."], empty_between=True)
    (workspace / "Received Files").mkdir(parents=True)
    (workspace / "Received Files" / "terms.docx").write_bytes(data)
    files = [{"name": "terms.docx", "data": data, "workspace_path": "Received Files/terms.docx"}]

    context, _images, warnings = file_context.process_attached_files(files, None, {}, model_name="qwen")

    head = context.splitlines()[0]
    shown = int(head.split("paragraphs 1–")[1].split(" ")[0])
    assert 50 < shown < 399 and len(context) <= 8_000
    assert head == (f"[Attached Word document: terms.docx, 400 paragraphs; paragraphs 1–{shown} are shown here, "
                    f"paragraphs {shown + 1}–400 are not]")
    assert context.splitlines()[-1] == (
        f"[Paragraphs {shown + 1}–400 of terms.docx aren't shown. Read them with workspace_read_file (file_path "
        f'"terms.docx", offset {shown + 1}) before saying the file doesn\'t hold something.]')
    assert f"Clause {shown}: " in context and f"Clause {shown + 1}: " not in context and "3.75%" not in context
    assert warnings == [f"📎 terms.docx: 400 paragraphs, only the first {shown} shown"]
    assert file_context.attachment_cuts(files, "qwen") == [
        {"unit": "paragraph", "shown": shown, "total": 400, "partial": False}]

    read_on = _make_pdf_aware_read_tool(str(workspace)).invoke(
        {"file_path": "Received Files/terms.docx", "offset": shown + 1})
    assert read_on.startswith(f"Clause {shown + 1}: "), "the offset lands on the first paragraph not shown"
    last = _make_pdf_aware_read_tool(str(workspace)).invoke({"file_path": "Received Files/terms.docx", "offset": 400})
    assert last.startswith("Schedule F: the rate is 3.75%.")


def test_an_epub_is_read_by_its_sections_in_reading_order(tmp_path, monkeypatch):
    import row_bot.file_context as file_context
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool
    from tests.fixtures.office_files import epub_bytes

    workspace = _set_workspace(tmp_path, monkeypatch)
    monkeypatch.setattr(file_context, "file_budget", lambda _model=None: 9_000)
    sections = [(f"Chapter {number}", "The keeper walks the shore.\n" * 25) for number in range(1, 30)]
    sections.append(("Chapter 30", "The lamp's code is HARBOUR-9."))
    data = epub_bytes(sections, blank_page=True)
    (workspace / "Received Files").mkdir(parents=True)
    (workspace / "Received Files" / "lighthouse.epub").write_bytes(data)
    files = [{"name": "lighthouse.epub", "data": data, "workspace_path": "Received Files/lighthouse.epub"}]

    context, _images, _warnings = file_context.process_attached_files(files, None, {}, model_name="qwen")

    head = context.splitlines()[0]
    shown = int(head.split("sections 1–")[1].split(" ")[0])
    assert 2 < shown < 29
    assert head == (f"[Attached EPUB: lighthouse.epub, 30 sections; sections 1–{shown} are shown here, "
                    f"sections {shown + 1}–30 are not]")
    assert "--- Section 1: Chapter 1 ---\nThe keeper walks the shore." in context
    assert f"--- Section {shown + 1}: " not in context and "HARBOUR-9" not in context
    assert "color: red" not in context and "Not in the reading order" not in context
    offset = int(context.splitlines()[-1].split(", offset ")[1].split(")")[0])
    read_on = _make_pdf_aware_read_tool(str(workspace)).invoke(
        {"file_path": "Received Files/lighthouse.epub", "offset": offset})
    assert read_on.startswith(f"--- Section {shown + 1}: Chapter {shown + 1} ---\n"), "lands on the next section"
    assert file_context.attachment_cuts(files) == [
        {"unit": "section", "shown": shown, "total": 30, "partial": False}]


def test_a_small_word_file_is_shown_whole_with_its_table_and_an_old_one_says_what_to_do(monkeypatch):
    import row_bot.file_context as file_context
    from tests.fixtures.office_files import docx_bytes

    monkeypatch.setattr(file_context, "file_budget", lambda _model=None: 10_000)
    memo = docx_bytes(["Quarterly memo", "Owner:\tPriya\nDue Friday"], table=[["Region", "Total"], ["North", "42"]])
    files = [{"name": "memo.docx", "data": memo}, {"name": "old.doc", "data": b"\xd0\xcf\x11\xe0"},
             {"name": "broken.docx", "data": b"not a zip"}, {"name": "page.htm", "data": b"<p>Hello</p>"}]

    context, _images, warnings = file_context.process_attached_files(files, None, {}, model_name="qwen")

    memo_part, old, broken, page = context.split("\n\n")
    assert memo_part == ("[Attached Word document: memo.docx]\nIn this chat as memo.docx. For full file access, call "
                         'workspace_read_file with file_path "memo.docx". It isn\'t in the workspace: to use it from '
                         'code, first copy it there with workspace_copy_file from "memo.docx".\n'
                         "Quarterly memo\nOwner: Priya Due Friday\nRegion | Total\nNorth | 42")
    assert old.startswith("[Attached file: old.doc — Old Word files (.doc) can't be read. Open it in Word, save it "
                          "as .docx")
    assert broken.startswith("[Attached Word document: broken.docx — This isn't a readable Word file")
    assert page.startswith("[Attached file: page.htm]") and page.endswith("<p>Hello</p>")
    assert "unsupported" not in context and warnings == []
    assert file_context.attachment_cuts(files) == [None, None, None, None]


MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + b"\x00\x01x264" * 40


@pytest.mark.parametrize("head", [MP4, b"\x1aE\xdf\xa3\x9fB\x86\x81\x01B\x82\x84webm" + b"\x00" * 60,
                                  b"RIFF\x00\x10\x00\x00AVI LIST" + b"\x00" * 60], ids=["mp4", "webm", "avi"])
def test_reading_a_video_says_what_shows_it_and_never_its_bytes(tmp_path, monkeypatch, head):
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool

    (tmp_path / "hop.mp4").write_bytes(head)
    read_tool = _make_pdf_aware_read_tool(str(tmp_path))
    assert read_tool.invoke({"file_path": "hop.mp4"}) == (
        "Video: hop.mp4 (1 KB), not text. watch_video shows it: video='hop.mp4'.")

    monkeypatch.setattr("row_bot.agent.tool_offered", lambda name, *, parent: False)
    assert "watch_video" not in (said := read_tool.invoke({"file_path": "hop.mp4"})) and "can't be watched here" in said


def test_text_with_a_videos_ending_and_typescript_stay_readable(tmp_path):
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool

    read_tool = _make_pdf_aware_read_tool(str(tmp_path))
    for name, text in (("notes.mp4", "Shot list: the harbour at dawn"), ("index.ts", "export const port = 8080;")):
        (tmp_path / name).write_text(text, encoding="utf-8")
        assert text in read_tool.invoke({"file_path": name}) and "Video:" not in read_tool.invoke({"file_path": name})


@pytest.mark.parametrize("data", [b"\x00\x00\x00\x20ftypM4A \x00\x00", b"\x00\x00\x00\x20ftypheic\x00\x00",
                                  b"PK\x03\x04rest", b"\x7fELF\x02\x01"], ids=["m4a", "heic", "zip", "program"])
def test_other_files_that_arent_text_read_as_before(tmp_path, data):
    from row_bot import text_files
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool

    (tmp_path / "file.bin").write_bytes(data)
    assert _make_pdf_aware_read_tool(str(tmp_path)).invoke({"file_path": "file.bin"}) == text_files.plain_newlines(
        text_files.decode(data, "replace")[0])
