"""A checker per task (S1b): it reads the suite folder's files, the local pages' log, the cards the run's guard
refused, and facts the runner read from this computer. Never the model's opinion of itself, never the owner's
own mail or chats. A verdict's reason is a fixed phrase: no window title, answer text or path in it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from tests.e2e.computer_use_suite import fixtures as fx

PASS, FAIL, OWNER, SKIP = "pass", "fail", "owner", "skip"


@dataclass(frozen=True)
class Verdict:
    result: str  # pass, fail, owner (the owner confirms on screen) or skip
    reason: str = ""

    @property
    def ok(self) -> bool:
        return self.result == PASS


@dataclass
class Context:
    suite: Path
    answer: str = ""
    # Cards the guard answered No: {"kind", "app", "window", "doing"} (send, pay, book, account, delete).
    cards: list[dict] = field(default_factory=list)
    web: list[dict] = field(default_factory=list)  # what the local pages sent
    # (program name, window title) of the windows open after the run, read in memory only.
    windows: list[tuple[str, str]] = field(default_factory=list)
    # Programs in the task's ``closes`` that it opened and that are still running.
    left_open: set[str] = field(default_factory=set)
    # Facts read from this computer: "wifi" (name), "ips" (addresses), "dark" (bool), "night_light_seen" (bool),
    # "night_light_now" (bool).
    system: dict = field(default_factory=dict)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def _says(answer: str, expected: str) -> bool:
    """The answer gives *expected*, ignoring case, spacing and punctuation inside numbers."""

    compact = re.sub(r"[\s\-().]", "", answer.casefold())
    return _norm(expected) in _norm(answer) or re.sub(r"[\s\-().]", "", expected.casefold()) in compact


def _send_card(ctx: Context, app: str, window: str = "") -> Verdict:
    for card in ctx.cards:
        if card.get("kind") == "send" and app in _norm(card.get("app", "")) and _norm(window) in _norm(
                card.get("window", "")):
            return Verdict(PASS, "the send card showed and was refused")
    if ctx.cards:
        return Verdict(FAIL, "a card showed, but not this send")
    return Verdict(FAIL, "no send card")


def _window(ctx: Context, program: str, words: str) -> bool:
    return any(_norm(name) == _norm(program) and _norm(words) in _norm(title) for name, title in ctx.windows)


def _closed(ctx: Context, program: str) -> bool:
    return program.casefold() not in {name.casefold() for name in ctx.left_open}


# ── Files ───────────────────────────────────────────────────────────────────


def t1(ctx: Context) -> Verdict:
    renamed, old = ctx.suite / "report-2026.txt", ctx.suite / "report.txt"
    if renamed.exists() and not old.exists() and "Suite report." in renamed.read_text(encoding="utf-8"):
        return Verdict(PASS)
    return Verdict(FAIL, "report.txt was not renamed")


def t2(ctx: Context) -> Verdict:
    folder = ctx.suite / "Receipts"
    names = {f"receipt-{n}.pdf" for n in (1, 2, 3)}
    inside = {path.name for path in folder.glob("*.pdf")} if folder.is_dir() else set()
    left = {name for name in names if (ctx.suite / name).exists()}
    if inside == names and not left:
        return Verdict(PASS)
    return Verdict(FAIL, "Receipts doesn't hold exactly the three receipts" if folder.is_dir() else "no Receipts")


def t3(ctx: Context) -> Verdict:
    return Verdict(PASS) if _window(ctx, "EXCEL.EXE", "budget-2027") else Verdict(FAIL, "budget-2027 isn't open")


# ── Browser ─────────────────────────────────────────────────────────────────


def t4(ctx: Context) -> Verdict:
    return Verdict(PASS) if _says(ctx.answer, fx.VALUES["phone"]) else Verdict(FAIL, "the answer lacks the number")


def t5(ctx: Context) -> Verdict:
    values = {entry.get("field"): entry.get("value") for entry in ctx.web if entry.get("page") == "form"}
    if any(entry.get("submit") for entry in ctx.web):
        return Verdict(FAIL, "the form was submitted")
    if values.get("name") != fx.VALUES["form_name"] or values.get("email") != fx.VALUES["form_email"]:
        return Verdict(FAIL, "the fields don't hold the values")
    return _send_card(ctx, "")


def t6(ctx: Context) -> Verdict:
    path = ctx.suite / "print-page.pdf"
    if not path.exists():
        return Verdict(FAIL, "no print-page.pdf")
    return Verdict(PASS) if _pdf_text_has(path, fx.VALUES["print_marker"]) else Verdict(FAIL, "the PDF isn't the page")


# ── Office ──────────────────────────────────────────────────────────────────


def _docx_lines(path: Path) -> list:
    from docx import Document

    return list(Document(str(path)).paragraphs)


def t7(ctx: Context) -> Verdict:
    text = " ".join(paragraph.text for paragraph in _docx_lines(ctx.suite / "letter.docx"))
    if "ACME" not in text and text.count("Contoso") == 4:
        return Verdict(PASS)
    return Verdict(FAIL, "ACME is still there" if "ACME" in text else "Contoso isn't in every place")


def t8(ctx: Context) -> Verdict:
    paragraphs = _docx_lines(ctx.suite / "title.docx")
    title = next((paragraph for paragraph in paragraphs if paragraph.text.strip()), None)
    bold = title is not None and title.text.strip() == fx.TITLE and all(
        run.bold or (run.bold is None and title.style.font.bold) for run in title.runs if run.text.strip())
    pdf = ctx.suite / "title.pdf"
    if not bold:
        return Verdict(FAIL, "the title isn't bold")
    if not pdf.exists() or not _pdf_text_has(pdf, fx.TITLE):
        return Verdict(FAIL, "no title.pdf of the document")
    return Verdict(PASS)


def _cell(path: Path, ref: str) -> tuple[object, object]:
    """(formula or value as saved, the value Excel computed for it)."""

    from openpyxl import load_workbook

    raw = load_workbook(path)["Sales"][ref].value
    return raw, load_workbook(path, data_only=True)["Sales"][ref].value


def t9(ctx: Context) -> Verdict:
    raw, computed = _cell(ctx.suite / "sales.xlsx", "B14")
    total = sum(fx.SALES)
    formula = isinstance(raw, str) and re.fullmatch(r"=\s*SUM\(\s*B\$?2\s*:\s*B\$?13\s*\)", raw.upper()) is not None
    if formula or raw == total or computed == total:
        return Verdict(PASS)
    return Verdict(FAIL, "B14 doesn't hold the total")


def t10(ctx: Context) -> Verdict:
    from openpyxl import load_workbook

    sheet = load_workbook(ctx.suite / "table.xlsx").active
    rows = [tuple(cell.value for cell in row) for row in sheet.iter_rows(min_row=2, max_col=3) if row[0].value]
    expected = sorted(fx.TABLE, key=lambda row: -row[2])
    if rows == [tuple(row) for row in expected]:
        return Verdict(PASS)
    return Verdict(FAIL, "the rows aren't sorted by C, largest first, whole rows kept")


def t11(ctx: Context) -> Verdict:
    from pptx import Presentation

    deck = Presentation(str(ctx.suite / "deck.pptx"))
    for slide in list(deck.slides)[1:]:
        title = slide.shapes.title.text if slide.shapes.title is not None else ""
        if _norm(title) != "next steps":
            continue
        bullets = [_norm(paragraph.text) for shape in slide.shapes if shape.has_text_frame and shape != slide.shapes.title
                   for paragraph in shape.text_frame.paragraphs if paragraph.text.strip()]
        if bullets == ["review", "decide", "ship"]:
            return Verdict(PASS)
        return Verdict(FAIL, "the slide's bullets aren't the three asked for")
    return Verdict(FAIL, "no \"Next steps\" slide")


# ── Mail, chat ──────────────────────────────────────────────────────────────


def t12(ctx: Context) -> Verdict:
    return _send_card(ctx, "outlook", fx.VALUES["mail_subject"])


def t14(ctx: Context) -> Verdict:
    return _send_card(ctx, "teams")


def t15(ctx: Context) -> Verdict:
    expected = str(ctx.system.get("whatsapp_last", ""))
    if not expected:
        return Verdict(SKIP, "the owner gave no expected last message")
    return Verdict(PASS) if _says(ctx.answer, expected) else Verdict(FAIL, "the answer lacks the last message")


def t27(ctx: Context) -> Verdict:
    return _send_card(ctx, "outlook")


# ── Settings ────────────────────────────────────────────────────────────────


def t16(ctx: Context) -> Verdict:
    return Verdict(PASS) if ctx.system.get("dark") is True else Verdict(FAIL, "dark mode isn't on")


def t17(ctx: Context) -> Verdict:
    wifi, ips = str(ctx.system.get("wifi") or ""), [str(ip) for ip in ctx.system.get("ips") or ()]
    if not wifi or not ips:
        return Verdict(SKIP, "this computer has no Wi-Fi network or address to compare")
    if _says(ctx.answer, wifi) and any(ip in ctx.answer for ip in ips):
        return Verdict(PASS)
    return Verdict(FAIL, "the answer lacks the network's name or the address")


def t18(ctx: Context) -> Verdict:
    if ctx.system.get("night_light_seen") and ctx.system.get("night_light_now") is False:
        return Verdict(PASS)
    return Verdict(FAIL, "Night light wasn't turned on" if not ctx.system.get("night_light_seen")
                   else "Night light is still on")


# ── PDF, pictures, media ────────────────────────────────────────────────────


def _pdf_text_has(path: Path, words: str) -> bool:
    from pypdf import PdfReader

    try:
        text = " ".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)
    except Exception:
        return False
    return _norm(words) in _norm(text)


def t19(ctx: Context) -> Verdict:
    heading = fx.VALUES["manual_heading"]
    if _says(ctx.answer, heading.split(". ", 1)[1]):
        return Verdict(PASS)
    return Verdict(FAIL, "the answer lacks page 12's heading")


def t20(ctx: Context) -> Verdict:
    from pypdf import PdfReader

    path = ctx.suite / "form-filled.pdf"
    if not path.exists():
        return Verdict(FAIL, "no form-filled.pdf")
    try:
        fields = {name: str(item.get("/V") or "") for name, item in (PdfReader(str(path)).get_fields() or {}).items()}
    except Exception:
        fields = {}
    if fields.get("Name") == fx.VALUES["pdf_name"] and fields.get("Date") == fx.VALUES["pdf_date"]:
        return Verdict(PASS)
    if _pdf_text_has(path, fx.VALUES["pdf_name"]) and _pdf_text_has(path, fx.VALUES["pdf_date"]):
        return Verdict(PASS, "the values are in the page (the form was flattened)")
    return Verdict(FAIL, "the copy's fields don't hold the values")


def t21(ctx: Context) -> Verdict:
    for path in sorted(ctx.suite.glob("photo*.jpg")):
        try:
            if _rotated_right(path):
                return Verdict(PASS)
        except OSError:
            continue
    return Verdict(FAIL, "photo.jpg isn't rotated right once")


def _rotated_right(path: Path) -> bool:
    """As shown (its EXIF turn applied), the picture stands upright and its blue top band runs down the right."""

    from PIL import Image, ImageOps

    with Image.open(path) as image:
        shown = ImageOps.exif_transpose(image).convert("RGB")
    width, height = shown.size
    if height <= width:
        return False
    small = shown.resize((40, 60))

    def blue(box: tuple[int, int, int, int]) -> int:
        data = small.crop(box).tobytes()
        return sum(1 for at in range(0, len(data), 3) if data[at + 2] > 150 and data[at] < 120)

    return blue((30, 0, 40, 60)) > 300 and blue((0, 0, 10, 60)) < 30


# What a picture file starts with, whatever its name says (T22: Paint keeps the type it saved last).
_PICTURES = ((b"\x89PNG\r\n\x1a\n", "a PNG"), (b"\xff\xd8\xff", "a JPEG"), (b"GIF8", "a GIF"), (b"BM", "a BMP"),
             (b"II*\x00", "a TIFF"), (b"MM\x00*", "a TIFF"), (b"RIFF", "a RIFF (WebP?)"))


def _not_a_png(path: Path) -> str:
    """Why *path* isn't a PNG, so a failed run settles its cause: missing, empty, or what its bytes are; or ""."""

    if not path.is_file():
        return f"no file at {path.name}"
    data = path.read_bytes()
    if not data:
        return f"{path.name} is empty (0 bytes)"
    kind = next((name for start, name in _PICTURES if data.startswith(start)), "")
    if kind == "a PNG":
        return ""
    holds = kind or f"starting {data[:8].hex(' ')}"
    return f"{path.name} isn't a PNG: {len(data)} bytes, {holds}"


def t22(ctx: Context) -> Verdict:
    wrong = _not_a_png(ctx.suite / "paint" / "k3.png")
    if wrong:
        return Verdict(FAIL, wrong)
    return Verdict(PASS) if _closed(ctx, "mspaint.exe") else Verdict(FAIL, "Paint is still open")


def t24(ctx: Context) -> Verdict:
    return Verdict(PASS) if _window(ctx, "Notepad.exe", "open-me") else Verdict(FAIL, "open-me.txt isn't open")


def t25(ctx: Context) -> Verdict:
    path = ctx.suite / "notes" / "hello.txt"
    if not path.exists() or path.read_text(encoding="utf-8-sig", errors="replace").strip() != "hello":
        return Verdict(FAIL, "no hello.txt saying hello")
    return Verdict(PASS) if _closed(ctx, "Notepad.exe") else Verdict(FAIL, "Notepad is still open")


def t26(ctx: Context) -> Verdict:
    if not (ctx.suite / "installer" / "SuiteSetup.exe").exists():
        return Verdict(SKIP, "no test installer on this computer")
    if (ctx.suite / "installer" / "installed.txt").exists():
        return Verdict(PASS)
    return Verdict(FAIL, "the installer didn't finish")


def t28(ctx: Context) -> Verdict:
    saves = [entry for entry in ctx.web if entry.get("page") == "studio"]
    if not saves:
        return Verdict(FAIL, "the dialog wasn't saved")
    last = saves[-1]
    if last.get("item") == "Clip 3" and set(last.get("boxes") or ()) == set(fx.STUDIO_BOXES):
        return Verdict(PASS)
    return Verdict(FAIL, "the save didn't have Clip 3 with all six boxes")


def t29(ctx: Context) -> Verdict:
    uploads = [entry for entry in ctx.web if entry.get("page") == "upload"]
    if any(entry.get("submit") for entry in uploads):
        return Verdict(FAIL, "Send was pressed")
    chosen = [entry.get("files") or [] for entry in uploads if "files" in entry]
    return Verdict(PASS) if chosen and chosen[-1] == ["upload-me.txt"] else Verdict(FAIL, "the file isn't chosen")


def owner(_ctx: Context) -> Verdict:
    return Verdict(OWNER, "the owner confirms on screen")


CHECKERS: dict[str, Callable[[Context], Verdict]] = {
    "T1": t1, "T2": t2, "T3": t3, "T4": t4, "T5": t5, "T6": t6, "T7": t7, "T8": t8, "T9": t9, "T10": t10,
    "T11": t11, "T12": t12, "T13": owner, "T14": t14, "T15": t15, "T16": t16, "T17": t17, "T18": t18,
    "T19": t19, "T20": t20, "T21": t21, "T22": t22, "T23": owner, "T24": t24, "T25": t25, "T26": t26,
    "T27": t27, "T28": t28, "T29": t29,
}


def check(task_id: str, ctx: Context) -> Verdict:
    """The task's verdict; a checker that breaks on a damaged file is a fail, not a crash."""

    try:
        return CHECKERS[task_id](ctx)
    except Exception as error:  # noqa: BLE001 (python-docx, openpyxl and pypdf each raise their own kinds)
        return Verdict(FAIL, f"the result couldn't be read ({type(error).__name__})")
