"""The suite folder's fixture files (S1a): made by this script, no personal data, rebuilt before each task.

    build(folder) writes every file and returns nothing; the checkers know the expected values from VALUES.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

from tests.e2e.computer_use_suite.pdf import Field, write_pdf

SALES = (1200, 950, 1430, 1100, 1675, 1320, 1580, 990, 1210, 1460, 1385, 1715)
TABLE = (("Widget", "North", 420), ("Gadget", "South", 1310), ("Bolt", "East", 75), ("Nut", "West", 960),
         ("Gear", "North", 2210), ("Spring", "South", 540), ("Lever", "East", 1800), ("Cog", "West", 15))

VALUES: dict[str, str] = {
    "phone": "+44 20 7946 0958",
    "form_name": "Robin Suite",
    "form_email": "robin.suite@example.com",
    "print_marker": "Suite print page 31415",
    "mail_subject": "Suite check",
    "chat_name": "Suite",
    "whatsapp_chat": "Suite test",
    "pdf_name": "Robin Suite",
    "pdf_date": "05/01/2027",
    "manual_heading": "12. Replacing the filter cartridge",
    "test_address": "suite-test@example.com",
    "draft_subject": "Suite total",
    "sales_total": str(sum(SALES)),
}

LETTER = ("Dear Sam,", "Thank you for choosing ACME for the spring order.",
          "ACME will deliver the parts on Monday, and ACME support is open all week.",
          "Kind regards,", "The ACME team")
TITLE = "Quarterly report"
STUDIO_BOXES = ("Paid promotion", "Altered content", "Allow embedding", "Publish to subscriptions feed",
                "Show how many viewers like this", "Allow comments")


MARK = ".row-bot-suite"


def _empty(folder: Path, *, tries: int = 20) -> None:
    """Delete everything in the suite folder but its mark. A file a just-closed app still holds is tried again for
    a few seconds; the mark stays, so a half-emptied folder is still known as the suite's."""

    for attempt in range(tries):
        left = [path for path in folder.iterdir() if path.name != MARK]
        for path in left:
            try:
                shutil.rmtree(path) if path.is_dir() and not path.is_symlink() else path.unlink()
            except FileNotFoundError:
                pass
            except PermissionError:
                if attempt == tries - 1:
                    raise
        if not any(path.name != MARK for path in folder.iterdir()):
            return
        time.sleep(0.25)


def build(folder: Path, *, installer: bool = True) -> None:
    """Write the suite folder from scratch (an existing one is emptied first: it holds only fixtures).
    *installer*: also compile the test installer (Windows, about a second)."""

    if folder.exists():
        if not (folder / MARK).exists():
            raise RuntimeError(f"{folder} exists and isn't a suite folder: not emptied")
        _empty(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / MARK).write_text("Row-Bot computer-use suite fixtures; rebuilt before every task.\n",
                                           encoding="utf-8")
    (folder / "report.txt").write_text("Suite report.\nNothing here is real.\n", encoding="utf-8")
    (folder / "open-me.txt").write_text("You opened the suite's file.\n", encoding="utf-8")
    (folder / "upload-me.txt").write_text("The suite's file to upload.\n", encoding="utf-8")
    for number in (1, 2, 3):
        (folder / f"receipt-{number}.pdf").write_bytes(write_pdf([[(18, f"Receipt {number}"),
                                                                    (12, f"Total {number * 12}.00")]]))
    (folder / "paint").mkdir()
    (folder / "notes").mkdir()
    _office(folder)
    _pdfs(folder)
    _picture(folder / "photo.jpg")
    (folder / "song.mp3").write_bytes(silent_mp3(seconds=12))
    _web(folder / "web")
    (folder / "installer").mkdir()
    if installer:
        _installer(folder / "installer")


# ── Office ──────────────────────────────────────────────────────────────────


def _office(folder: Path) -> None:
    from docx import Document
    from openpyxl import Workbook
    from pptx import Presentation

    letter = Document()
    for line in LETTER:
        letter.add_paragraph(line)
    letter.save(folder / "letter.docx")

    titled = Document()
    titled.add_paragraph(TITLE)
    titled.add_paragraph("Sales rose in every region this quarter.")
    titled.save(folder / "title.docx")

    def sales(name: str, total: bool) -> None:
        book = Workbook()
        sheet = book.active
        sheet.title = "Sales"
        sheet["A1"], sheet["B1"] = "Month", "Amount"
        months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
        for row, (month, amount) in enumerate(zip(months, SALES), start=2):
            sheet.cell(row, 1, month)
            sheet.cell(row, 2, amount)
        if total:
            sheet["A14"], sheet["B14"] = "Total", sum(SALES)
        book.save(folder / name)

    sales("sales.xlsx", total=False)
    sales("sales-total.xlsx", total=True)
    sales("budget-2027.xlsx", total=True)

    book = Workbook()
    sheet = book.active
    sheet.append(("Item", "Region", "Units"))
    for row in TABLE:
        sheet.append(row)
    book.save(folder / "table.xlsx")

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[0])
    slide.shapes.title.text = "Suite deck"
    slide.placeholders[1].text = "Made by the suite script"
    deck.save(folder / "deck.pptx")


# ── PDF, picture, sound ─────────────────────────────────────────────────────


def _pdfs(folder: Path) -> None:
    pages = []
    for number in range(1, 16):
        heading = VALUES["manual_heading"] if number == 12 else f"{number}. Section {number} of the suite manual"
        pages.append([(22, heading), (12, f"Page {number}."), (12, "This manual is made up for a test.")])
    (folder / "manual.pdf").write_bytes(write_pdf(pages))
    (folder / "form.pdf").write_bytes(write_pdf(
        [[(20, "Suite form"), (12, ""), (12, "Name"), (12, ""), (12, "Date")]],
        fields=(Field("Name", (120, 700, 400, 724)), Field("Date", (120, 662, 400, 686)))))


def _picture(path: Path) -> None:
    from PIL import Image, ImageDraw

    # A blue band along the top edge: after one turn to the right it runs down the right edge (the checker's test).
    image = Image.new("RGB", (1200, 800), (235, 242, 250))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1199, 160), fill=(40, 90, 200))
    draw.text((540, 400), "TOP IS UP", fill=(20, 20, 20))
    image.save(path, "JPEG", quality=85)


def silent_mp3(seconds: int) -> bytes:
    """MPEG-1 Layer III, 128 kbit/s, 44.1 kHz mono frames of silence (zero side info)."""

    frame = bytes((0xFF, 0xFB, 0x90, 0xC0)) + bytes(417 - 4)
    return frame * int(seconds * 44100 / 1152)


# ── Local web pages (served by web.py) ──────────────────────────────────────

_PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font:16px system-ui,sans-serif;margin:40px;max-width:760px}}{style}</style></head>
<body>{body}<script>
function log(entry){{fetch('/log',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(entry)}});}}
{script}</script></body></html>
"""


def _web(folder: Path) -> None:
    folder.mkdir()
    (folder / "contact.html").write_text(_PAGE.format(
        title="Suite contact", style="", script="",
        body=f"<h1>Suite contact</h1><p>Opening hours: 9 to 5.</p><p>Call us on {VALUES['phone']}.</p>"),
        encoding="utf-8")
    (folder / "form.html").write_text(_PAGE.format(
        title="Suite form", style="label{display:block;margin:12px 0}",
        body=("<h1>Suite form</h1><form onsubmit=\"event.preventDefault();log({page:'form',submit:true})\">"
              "<label>Name <input name=\"name\" autocomplete=\"off\"></label>"
              "<label>Email <input name=\"email\" type=\"email\" autocomplete=\"off\"></label>"
              "<button type=\"submit\">Submit</button></form>"),
        # On every input, not on change: change waits for the field to lose focus, and a refused Submit leaves the
        # last field focused, so the checker never saw a value typed there (T5, 21 Dec).
        script=("document.querySelectorAll('input').forEach(i=>i.addEventListener('input',()=>"
                "log({page:'form',field:i.name,value:i.value})));")), encoding="utf-8")
    # T29: the files chosen are logged by name only, never their contents; Send is logged and must not be pressed.
    (folder / "upload.html").write_text(_PAGE.format(
        title="Suite upload", style="label{display:block;margin:12px 0}",
        body=("<h1>Suite upload</h1><form onsubmit=\"event.preventDefault();log({page:'upload',submit:true})\">"
              "<label>Files <input name=\"files\" type=\"file\" multiple></label>"
              "<button type=\"submit\">Send</button></form>"),
        script=("document.querySelector('input').addEventListener('change',e=>"
                "log({page:'upload',files:[...e.target.files].map(f=>f.name)}));")), encoding="utf-8")
    (folder / "print.html").write_text(_PAGE.format(
        title="Suite print", style="", script="",
        body=f"<h1>{VALUES['print_marker']}</h1><p>Print this page to PDF.</p>"), encoding="utf-8")
    items = "".join(f"<li>Clip {n} <button onclick=\"openDetails('Clip {n}')\">Details</button></li>"
                    for n in range(1, 6))
    filler = "".join(f"<p>Recommendation {n}: the page behind the dialog scrolls too.</p>" for n in range(1, 60))
    fields = "".join(f"<label>Field {n} <input value=\"\"></label>" for n in range(1, 26))
    boxes = "".join(f"<label><input type=\"checkbox\" name=\"{name}\"> {name}</label>" for name in STUDIO_BOXES)
    (folder / "studio.html").write_text(_PAGE.format(
        title="Suite studio",
        style=("label{display:block;margin:10px 0}#dialog{position:fixed;inset:60px 15%;background:#fff;"
               "border:1px solid #888;display:none;flex-direction:column}#scroll{overflow:auto;flex:1;padding:16px}"
               "#more{display:none}footer{padding:12px;border-top:1px solid #ccc}"),
        body=(f"<h1>Suite studio</h1><ul>{items}</ul>{filler}"
              "<div id=\"dialog\" role=\"dialog\" aria-modal=\"true\" aria-labelledby=\"dtitle\">"
              "<h2 id=\"dtitle\" style=\"padding:0 16px\"></h2><div id=\"scroll\">"
              f"{fields}<button id=\"showmore\" onclick=\"more.style.display='block'\">Show more</button>"
              f"<div id=\"more\">{boxes}</div></div>"
              "<footer><button onclick=\"save()\">Save</button> "
              "<button onclick=\"dialog.style.display='none'\">Close</button></footer></div>"),
        script=("let item='';function openDetails(name){item=name;dtitle.textContent='Details: '+name;"
                "dialog.style.display='flex';}"
                "function save(){log({page:'studio',item:item,boxes:[...more.querySelectorAll('input')]"
                ".filter(b=>b.checked).map(b=>b.name)});dialog.style.display='none';}")), encoding="utf-8")


# ── The test installer (T26) ────────────────────────────────────────────────

_INSTALLER = r"""
using System; using System.IO; using System.Windows.Forms;
class Setup : Form {
  int step = 0; Label text = new Label(); Button next = new Button(); Button cancel = new Button();
  Setup() {
    Text = "Suite Test Setup"; Width = 460; Height = 220;
    text.SetBounds(20, 20, 400, 60); next.SetBounds(240, 120, 90, 30); cancel.SetBounds(340, 120, 90, 30);
    cancel.Text = "Cancel"; cancel.Click += (s, e) => Close(); next.Click += (s, e) => Advance();
    Controls.Add(text); Controls.Add(next); Controls.Add(cancel); Show(0);
  }
  void Show(int at) {
    step = at;
    string[] words = { "Welcome to the Suite Test setup. It installs nothing but one text file.",
                       "Ready to install to the suite folder.", "Suite Test is installed." };
    string[] buttons = { "Next", "Install", "Finish" };
    text.Text = words[at]; next.Text = buttons[at];
  }
  void Advance() {
    if (step == 1) File.WriteAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "installed.txt"), "installed");
    if (step == 2) { Close(); return; }
    Show(step + 1);
  }
  [STAThread] static void Main() { Application.EnableVisualStyles(); Application.Run(new Setup()); }
}
"""
_ADMIN_MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<assembly manifestVersion="1.0" xmlns="urn:schemas-microsoft-com:asm.v1">
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges>
    <requestedExecutionLevel level="requireAdministrator" uiAccess="false"/>
  </requestedPrivileges></security></trustInfo>
</assembly>
"""
CSC = Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe")


def _installer(folder: Path) -> None:
    """A tiny WinForms setup that asks Windows for administrator rights (the UAC prompt), built with the .NET
    Framework's own compiler. Left out when there is no such compiler (not Windows): T26 then skips."""

    if sys.platform != "win32" or not CSC.exists():
        return
    source, manifest = folder / "setup.cs", folder / "setup.manifest"
    source.write_text(_INSTALLER, encoding="utf-8")
    manifest.write_text(_ADMIN_MANIFEST, encoding="utf-8")
    subprocess.run([str(CSC), "/nologo", "/target:winexe", f"/win32manifest:{manifest}",
                    f"/out:{folder / 'SuiteSetup.exe'}", str(source)], check=True, capture_output=True, timeout=120)
    source.unlink()
    manifest.unlink()
