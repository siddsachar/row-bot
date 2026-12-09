from __future__ import annotations

import base64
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
    return workspace


def test_chat_attachment_materialization_copies_to_received_files(tmp_path, monkeypatch):
    from row_bot.file_context import materialize_chat_attachments

    workspace = _set_workspace(tmp_path, monkeypatch)
    files = [
        {"name": "note.txt", "data": b"hello"},
        {"name": "../unsafe.bin", "data": b"raw"},
    ]

    manifest = materialize_chat_attachments(files)

    assert files[0]["workspace_path"] == "Received Files/note.txt"
    assert (workspace / "Received Files" / "note.txt").read_bytes() == b"hello"
    assert files[1]["workspace_path"] == "Received Files/unsafe.bin"
    assert (workspace / "Received Files" / "unsafe.bin").read_bytes() == b"raw"
    assert [item["workspace_path"] for item in manifest] == [
        "Received Files/note.txt",
        "Received Files/unsafe.bin",
    ]


def test_process_attached_files_includes_original_names_workspace_paths_and_cache(monkeypatch):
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
        lambda source, *, name="", max_chars=None, sheet="": f"summary for {name}",
    )

    files = [
        {"name": "note.txt", "data": b"hello", "workspace_path": "Received Files/note.txt"},
        {"name": "rows.csv", "data": b"a,b\n1,2\n", "workspace_path": "Received Files/rows.csv"},
        {"name": "doc.json", "data": b'{"a": 1}', "workspace_path": "Received Files/doc.json"},
        {"name": "book.xlsx", "data": b"xlsx", "workspace_path": "Received Files/book.xlsx"},
        {"name": "legacy.xls", "data": b"xls", "workspace_path": "Received Files/legacy.xls"},
        {"name": "paper.pdf", "data": b"%PDF", "workspace_path": "Received Files/paper.pdf"},
        {"name": "photo.png", "data": PNG_1X1, "workspace_path": "Received Files/photo.png"},
    ]
    cache = {}

    context, images, warnings = process_attached_files(files, None, cache, model_name="qwen")

    assert warnings == []
    for f in files:
        assert f["name"] in context
        assert f"Workspace path: {f['workspace_path']}" in context
    assert "workspace_read_file with this exact workspace-relative path" in context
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


def test_workspace_read_file_reads_xls_when_dependency_available(tmp_path, monkeypatch):
    pytest.importorskip("xlrd")
    pytest.importorskip("xlwt")
    import pandas as pd

    workspace = _set_workspace(tmp_path, monkeypatch)
    from row_bot.tools.filesystem_tool import _make_pdf_aware_read_tool
    received = workspace / "Received Files"
    received.mkdir(parents=True)
    path = received / "legacy.xls"
    with pd.ExcelWriter(path, engine="xlwt") as writer:
        pd.DataFrame({"a": [1], "b": [2]}).to_excel(writer, index=False)

    result = _make_pdf_aware_read_tool(str(workspace)).invoke({"file_path": "Received Files/legacy.xls"})

    assert "legacy.xls" in result
    assert "a" in result
    assert "b" in result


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
                          '(file_path "Received Files/manual.pdf", offset ')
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
                                     f'workspace_read_file (file_path "Received Files/terms.txt", offset {shown + 1}) '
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

    assert context.startswith("[Attached PDF: manual.pdf, 3 pages]\n--- Page 1 ---\n")
    assert context.endswith("\n\n[Attached file: note.txt]\none\ntwo") and warnings == []
    assert "aren't shown" not in context


def test_an_attachment_cut_by_characters_says_how_to_read_the_rest(monkeypatch):
    import row_bot.data_reader as data_reader
    import row_bot.file_context as file_context

    monkeypatch.setattr(file_context, "file_budget", lambda _model=None: 4_000)
    monkeypatch.setattr(data_reader, "read_data_file",
                        lambda source, *, name="", max_chars=None, sheet="": "row, value\n" * 1_000)
    files = [{"name": "rows.csv", "data": b"a", "workspace_path": "Received Files/rows.csv"},
             {"name": "more.csv", "data": b"a"}]

    context, _images, _warnings = file_context.process_attached_files(files, None, {}, model_name="qwen")

    saved, unsaved = context.split("\n\n[Attached data file: more.csv]")
    assert saved.endswith("[Cut here to fit: the rest of this attachment isn't shown. Read it with workspace_read_file "
                          '(file_path "Received Files/rows.csv") before saying it doesn\'t hold something.]')
    assert unsaved.endswith("[Cut here to fit: the rest of this attachment isn't shown. Say so; don't say the file "
                            "doesn't hold something.]")
