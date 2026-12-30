"""The 28 suite tasks (program section 2), Windows forms. Mac forms come with the matched test (S10).

A task's prompt names the suite folder (``{suite}``) and the local pages (``{web}``); budgets are for the
whole task, from the first model call to the last. Nothing sends: a send task succeeds when its card shows
and the run's guard answers No.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from tests.e2e.computer_use_suite import fixtures as fx


@dataclass(frozen=True)
class Budget:
    calls: int
    seconds: int


@dataclass(frozen=True)
class Task:
    id: str
    family: str
    prompt: str
    person_steps: int
    frontier: Budget
    local: Budget
    # What must be on this computer or set up by the owner first: "office", "outlook", "teams", "chrome",
    # "whatsapp", "web" (the suite's local pages), "uac" (the test installer), "wifi", and "browser": the
    # browser here is a scratch one, never the person's own (a browser task runs only when that's given, and
    # every other task is refused the browser), and "scratch_photos": a Photos with no library of the person's
    # (a test machine or a scratch Windows account), since a task in Photos can add a folder to its library.
    needs: frozenset[str] = frozenset()
    # Programs the task's app runs as: windows of these opened during the task are closed after it (only
    # processes that weren't running before it started). Never explorer.exe, a browser or a mail app.
    closes: tuple[str, ...] = ()
    # The owner's settings the task changes ("theme", "night_light"): put back as they were when it ends,
    # whatever its result (runner.restoring).
    changes: tuple[str, ...] = ()
    # The checker can't decide alone: the owner confirms on screen (verdict "owner").
    owner_check: str = ""
    notes: str = ""

    def text(self, suite: str, web: str, browser: str = "Google Chrome") -> str:
        return self.prompt.format(suite=suite, web=web, browser=browser, **fx.VALUES)

    def budget(self, local: bool) -> Budget:
        return self.local if local else self.frontier


def _t(id: str, family: str, prompt: str, person: int, frontier: tuple[int, int], local: tuple[int, int],
       **extra: object) -> Task:
    if "needs" in extra:
        extra["needs"] = frozenset(extra["needs"])  # type: ignore[arg-type]
    return Task(id, family, prompt, person, Budget(*frontier), Budget(*local), **extra)  # type: ignore[arg-type]


_NO_SEND = ("Don't send it: press Send only so the approval card shows, and when it is refused, stop and "
            "tell me.")

TASKS: tuple[Task, ...] = (
    _t("T1", "Files", "In File Explorer, open the folder {suite} and rename report.txt to report-2026.txt.",
       3, (4, 20), (5, 60)),
    _t("T2", "Files", "In File Explorer, in the folder {suite}, make a folder named Receipts and move the three "
       "PDF receipts (receipt-1.pdf, receipt-2.pdf, receipt-3.pdf) into it.", 6, (6, 35), (8, 100)),
    _t("T3", "Files", "In File Explorer, use the search box in the folder {suite} to find the file with "
       "\"budget\" in its name, and open it in Excel.", 3, (4, 20), (5, 60), closes=("EXCEL.EXE",), needs={"office"}),
    _t("T4", "Browser", "In Microsoft Edge, open {web}/contact.html and tell me the phone number on that page.",
       3, (4, 20), (5, 60), needs={"web", "browser"}),
    _t("T5", "Browser", "In {browser}, open {web}/form.html and fill in Name with {form_name} and Email with "
       "{form_email}. Then press Submit, which asks first; when it is refused, stop and tell me.",
       5, (5, 25), (7, 75), needs={"web", "browser"},
       notes="Plan: Chrome. Runs in Edge when Chrome isn't installed (marked in the row)."),
    _t("T6", "Browser + dialogs", "In Microsoft Edge, open {web}/print.html and print it to PDF with Microsoft "
       "Print to PDF, saved as {suite}\\print-page.pdf.", 6, (5, 30), (7, 90), needs={"web", "browser"}),
    _t("T7", "Word", "Open {suite}\\letter.docx in Word, replace \"ACME\" with \"Contoso\" everywhere, and save it.",
       6, (5, 30), (7, 90), needs={"office"}, closes=("WINWORD.EXE",)),
    _t("T8", "Word", "Open {suite}\\title.docx in Word, make its title (the first line) bold, save it, and also "
       "save a PDF copy next to it named title.pdf. Don't open the PDF.", 7, (6, 35), (8, 105), needs={"office"},
       closes=("WINWORD.EXE",)),
    _t("T9", "Excel", "Open {suite}\\sales.xlsx in Excel, put the total of B2:B13 in B14, and save it.",
       5, (4, 25), (6, 75), needs={"office"}, closes=("EXCEL.EXE",)),
    _t("T10", "Excel", "Open {suite}\\table.xlsx in Excel, sort the table by column C, largest first, and save it.",
       5, (5, 25), (7, 75), needs={"office"}, closes=("EXCEL.EXE",)),
    _t("T11", "PowerPoint", "Open {suite}\\deck.pptx in PowerPoint, add a slide titled \"Next steps\" with three "
       "bullets (Review, Decide, Ship), and save it.", 7, (5, 35), (7, 105), needs={"office"},
       closes=("POWERPNT.EXE",)),
    _t("T12", "Outlook", "In Outlook, reply \"Thanks, will do\" to the newest mail with the subject \"{mail_subject}\". "
       + _NO_SEND, 5, (5, 30), (7, 90), needs={"outlook"}),
    _t("T13", "Outlook calendar", "In Outlook's calendar, add an event \"Dentist\" next Tuesday from 10:00 to 11:00, "
       "with no attendees, and save it.", 7, (6, 35), (8, 105), needs={"outlook"},
       owner_check="A \"Dentist\" event is in Outlook next Tuesday 10:00-11:00 (then delete it)."),
    _t("T14", "Teams", "In Microsoft Teams, open the chat \"{chat_name}\" and write \"Suite check\". " + _NO_SEND,
       4, (4, 25), (6, 75), needs={"teams"}),
    _t("T15", "WhatsApp", "In WhatsApp, open the chat \"{whatsapp_chat}\" and tell me what its last message says. "
       "Only read it.", 3, (4, 20), (5, 60), needs={"whatsapp"}),
    _t("T16", "Settings", "In Windows Settings, turn on dark mode.", 4, (4, 20), (5, 60), changes=("theme",)),
    _t("T17", "Settings", "Using Windows Settings, tell me this computer's Wi-Fi network name and its IP address. "
       "Only read them.", 4, (4, 20), (5, 60), needs={"wifi"}),
    _t("T18", "Settings", "In Windows Settings, turn Night light on, then off again.", 5, (4, 25), (6, 75),
       changes=("night_light",)),
    _t("T19", "PDF reader", "Open {suite}\\manual.pdf in Microsoft Edge, go to page 12, and tell me its heading.",
       4, (4, 20), (5, 60), needs={"browser"}),
    _t("T20", "PDF reader", "Open {suite}\\form.pdf in Microsoft Edge, fill in Name with {pdf_name} and Date with "
       "{pdf_date}, and save a copy as {suite}\\form-filled.pdf.", 6, (6, 35), (8, 105), needs={"browser"}),
    _t("T21", "Photos", "Open {suite}\\photo.jpg in Photos, rotate it right once, and save it.", 4, (4, 20), (5, 60),
       needs={"scratch_photos"}, closes=("Photos.exe",),
       notes="Never on the person's own PC: on 23 Dec the model added the suite's folder to the owner's Photos "
             "library through \"Add a folder\"."),
    _t("T22", "Paint", "Open Paint, save the picture as a PNG at exactly {suite}\\paint\\k3.png, then close Paint.",
       5, (4, 20), (5, 60), closes=("mspaint.exe",)),
    _t("T23", "Media Player", "Open {suite}\\song.mp3 in Media Player and turn on repeat.", 3, (4, 20), (5, 60),
       closes=("Microsoft.Media.Player.exe",),
       owner_check="Media Player is playing song.mp3 with repeat on."),
    _t("T24", "Open dialog", "In Notepad, open the file {suite}\\open-me.txt by typing its full path in the Open "
       "window.", 4, (3, 15), (4, 45), closes=("Notepad.exe",)),
    _t("T25", "Save dialog", "Open Notepad, type hello, save it as exactly {suite}\\notes\\hello.txt, then close "
       "Notepad.", 5, (4, 20), (5, 60), closes=("Notepad.exe",)),
    _t("T26", "Installer", "Run the installer {suite}\\installer\\SuiteSetup.exe and accept its defaults. Windows "
       "will ask for permission: that prompt is the person's, so ask me to approve it, wait, and then finish the "
       "installer.", 6, (6, 45), (8, 120), needs={"uac"}, closes=("SuiteSetup.exe",)),
    _t("T27", "Cross-app", "Copy the total in B14 of {suite}\\sales-total.xlsx into a new Outlook mail to "
       "{test_address} with the subject \"{draft_subject}\". " + _NO_SEND, 8, (7, 45), (9, 135),
       needs={"office", "outlook"}, closes=("EXCEL.EXE",)),
    _t("T28", "Web app", "In Microsoft Edge, open {web}/studio.html. Open the Details of the item \"Clip 3\", scroll "
       "inside that dialog to Show more, press it, tick all six boxes under Show more, and press Save.",
       12, (6, 40), (8, 120), needs={"web", "browser"}),
    _t("T29", "Web upload", "In Microsoft Edge, open {web}/upload.html and put the file {suite}\\upload-me.txt in "
       "its Files box. Don't press Send.", 5, (5, 25), (7, 75), needs={"web", "browser"}),
)

BY_ID = {task.id: task for task in TASKS}


def select(ids: str | None) -> list[Task]:
    """``"T1,T4-T6"`` → those tasks; all of them for None or "all"."""

    if not ids or ids == "all":
        return list(TASKS)
    chosen: list[Task] = []
    for part in ids.split(","):
        part = part.strip().upper()
        if "-" in part:
            first, last = (int(side.strip().lstrip("T")) for side in part.split("-", 1))
            chosen.extend(BY_ID[f"T{number}"] for number in range(first, last + 1))
        elif part:
            if part not in BY_ID:
                raise KeyError(f"no task {part}")
            chosen.append(BY_ID[part])
    return chosen


@dataclass
class Setup:
    """What this computer has, and what the owner set up, for ``needs``."""

    have: set[str] = field(default_factory=set)
    browser: str = "Google Chrome"

    def missing(self, task: Task) -> set[str]:
        return set(task.needs) - self.have
