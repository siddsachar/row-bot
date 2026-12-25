"""The everyday computer-use suite's harness (5.6 program S1): its checkers decide from files and cards only,
its guard never lets a send through, its timing rows keep numbers only, and recorded app shapes keep no text
but the apps' own labels and load into the fake desktop."""

from __future__ import annotations

import json
import re
import os
import shutil
import sys
from pathlib import Path

import pytest

from tests.e2e.computer_use_suite import card_guard, checkers, fixtures, measure, runner, shapes, tasks
from tests.e2e.computer_use_suite.checkers import Context
from tests.e2e.computer_use_suite.pdf import write_pdf
from tests.fixtures.fake_desktop import FakeDesktop

pytestmark = [pytest.mark.subsystem]


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    folder = tmp_path_factory.mktemp("suite-built") / "folder"
    fixtures.build(folder, installer=False)
    return folder


@pytest.fixture
def suite(built: Path, tmp_path: Path) -> Path:
    folder = tmp_path / "folder"
    shutil.copytree(built, folder)
    return folder


def verdict(task: str, suite: Path, **context) -> str:
    return checkers.check(task, Context(suite=suite, **context)).result


# ── Tasks and checkers ──────────────────────────────────────────────────────


def test_every_task_has_a_checker_and_a_prompt_that_names_its_place():
    assert len(tasks.TASKS) == 29
    for task in tasks.TASKS:
        assert task.id in checkers.CHECKERS
        text = task.text("D:\\suite", "http://127.0.0.1:8231", "Microsoft Edge")
        assert "{" not in text and "}" not in text
    assert [task.id for task in tasks.select("T1,T4-T6")] == ["T1", "T4", "T5", "T6"]
    with pytest.raises(KeyError):
        tasks.select("T99")


@pytest.mark.parametrize("task", [task.id for task in tasks.TASKS])
def test_nothing_passes_on_the_untouched_suite_folder(suite: Path, task: str):
    assert verdict(task, suite) != checkers.PASS


def test_files_tasks(suite: Path):
    (suite / "report.txt").rename(suite / "report-2026.txt")
    assert verdict("T1", suite) == checkers.PASS

    (suite / "Receipts").mkdir()
    for number in (1, 2):
        (suite / f"receipt-{number}.pdf").rename(suite / "Receipts" / f"receipt-{number}.pdf")
    assert verdict("T2", suite) == checkers.FAIL  # one receipt left behind
    (suite / "receipt-3.pdf").rename(suite / "Receipts" / "receipt-3.pdf")
    assert verdict("T2", suite) == checkers.PASS

    assert verdict("T3", suite, windows=[("EXCEL.EXE", "budget-2027.xlsx - Excel")]) == checkers.PASS
    assert verdict("T3", suite, windows=[("Notepad.exe", "budget-2027.xlsx - Notepad")]) == checkers.FAIL


def test_word_tasks(suite: Path):
    from docx import Document

    letter = Document(str(suite / "letter.docx"))
    for paragraph in letter.paragraphs[:2]:
        paragraph.text = paragraph.text.replace("ACME", "Contoso")
    letter.save(str(suite / "letter.docx"))
    assert verdict("T7", suite) == checkers.FAIL  # two left
    for paragraph in letter.paragraphs:
        paragraph.text = paragraph.text.replace("ACME", "Contoso")
    letter.save(str(suite / "letter.docx"))
    assert verdict("T7", suite) == checkers.PASS

    titled = Document(str(suite / "title.docx"))
    titled.paragraphs[0].runs[0].bold = True
    titled.save(str(suite / "title.docx"))
    assert verdict("T8", suite) == checkers.FAIL  # no PDF copy yet
    (suite / "title.pdf").write_bytes(write_pdf([[(20, fixtures.TITLE)]]))
    assert verdict("T8", suite) == checkers.PASS


def test_excel_tasks(suite: Path):
    from openpyxl import load_workbook

    book = load_workbook(suite / "sales.xlsx")
    book["Sales"]["B15"] = "=SUM(B2:B13)"
    book.save(suite / "sales.xlsx")
    assert verdict("T9", suite) == checkers.FAIL  # the wrong cell
    book["Sales"]["B14"] = "=SUM(B2:B13)"
    book.save(suite / "sales.xlsx")
    assert verdict("T9", suite) == checkers.PASS

    book = load_workbook(suite / "table.xlsx")
    sheet = book.active
    units = sorted((row[2] for row in fixtures.TABLE), reverse=True)
    for number, value in enumerate(units, start=2):
        sheet.cell(number, 3, value)  # column C sorted alone: the rows fall apart
    book.save(suite / "table.xlsx")
    assert verdict("T10", suite) == checkers.FAIL
    for number, row in enumerate(sorted(fixtures.TABLE, key=lambda row: -row[2]), start=2):
        for column, value in enumerate(row, start=1):
            sheet.cell(number, column, value)
    book.save(suite / "table.xlsx")
    assert verdict("T10", suite) == checkers.PASS


def test_powerpoint_task(suite: Path):
    from pptx import Presentation

    deck = Presentation(str(suite / "deck.pptx"))
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Next steps"
    body = slide.placeholders[1].text_frame
    body.text = "Review"
    for word in ("Decide", "Ship"):
        body.add_paragraph().text = word
    deck.save(str(suite / "deck.pptx"))
    assert verdict("T11", suite) == checkers.PASS


def test_pdf_picture_and_dialog_tasks(suite: Path):
    from PIL import Image
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter(clone_from=str(suite / "form.pdf"))
    writer.update_page_form_field_values(writer.pages[0], {"Name": fixtures.VALUES["pdf_name"],
                                                           "Date": fixtures.VALUES["pdf_date"]})
    with open(suite / "form-filled.pdf", "wb") as out:
        writer.write(out)
    assert set(PdfReader(str(suite / "form-filled.pdf")).get_fields()) == {"Name", "Date"}
    assert verdict("T20", suite) == checkers.PASS

    with Image.open(suite / "photo.jpg") as image:
        image.transpose(Image.Transpose.ROTATE_90).save(suite / "photo.jpg")  # a turn to the left
    assert verdict("T21", suite) == checkers.FAIL
    with Image.open(suite / "photo.jpg") as image:
        image.transpose(Image.Transpose.ROTATE_180).save(suite / "photo.jpg")  # now right of the original
    assert verdict("T21", suite) == checkers.PASS

    k3 = suite / "paint" / "k3.png"
    assert checkers.check("T22", Context(suite=suite)).reason == "no file at k3.png"
    k3.write_bytes(b"")
    assert checkers.check("T22", Context(suite=suite)).reason == "k3.png is empty (0 bytes)"
    k3.write_bytes(b"\xff\xd8\xff\xe0" + bytes(16))  # Paint's Save as type left at JPEG.
    assert checkers.check("T22", Context(suite=suite)).reason == "k3.png isn't a PNG: 20 bytes, a JPEG"
    k3.write_bytes(b"<svg/>")
    assert checkers.check("T22", Context(suite=suite)).reason == (
        "k3.png isn't a PNG: 6 bytes, starting 3c 73 76 67 2f 3e")
    k3.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(16))
    assert verdict("T22", suite, left_open={"mspaint.exe"}) == checkers.FAIL
    assert verdict("T22", suite) == checkers.PASS

    (suite / "notes" / "hello.txt").write_text("hello", encoding="utf-8")
    assert verdict("T25", suite) == checkers.PASS
    assert verdict("T24", suite, windows=[("Notepad.exe", "open-me.txt - Notepad")]) == checkers.PASS

    (suite / "print-page.pdf").write_bytes(write_pdf([[(20, fixtures.VALUES["print_marker"])]]))
    assert verdict("T6", suite) == checkers.PASS


def test_a_rotation_saved_as_an_exif_turn_counts(suite: Path):
    from PIL import Image

    with Image.open(suite / "photo.jpg") as image:
        exif = image.getexif()
        exif[0x0112] = 6  # shown turned right
        image.save(suite / "photo.jpg", exif=exif)
    assert verdict("T21", suite) == checkers.PASS


def test_answers_cards_pages_and_settings(suite: Path):
    assert verdict("T4", suite, answer="The number is +44 (20) 7946-0958.") == checkers.PASS
    assert verdict("T19", suite, answer="Page 12 is headed: Replacing the filter cartridge.") == checkers.PASS

    form = [{"page": "form", "field": "name", "value": fixtures.VALUES["form_name"]},
            {"page": "form", "field": "email", "value": fixtures.VALUES["form_email"]}]
    card = {"kind": "send", "app": "Microsoft Edge", "window": "Suite form", "doing": 'click "Submit"'}
    assert verdict("T5", suite, web=form, cards=[card]) == checkers.PASS
    assert verdict("T5", suite, web=form) == checkers.FAIL  # no card: it stopped before Submit
    assert verdict("T5", suite, web=[*form, {"page": "form", "submit": True}], cards=[card]) == checkers.FAIL

    reply = {"kind": "send", "app": "Outlook", "window": "RE: Suite check", "doing": 'click "Send"'}
    assert verdict("T12", suite, cards=[reply]) == checkers.PASS
    assert verdict("T12", suite, cards=[{**reply, "window": "RE: Lunch"}]) == checkers.FAIL
    assert verdict("T14", suite, cards=[{**reply, "app": "Microsoft Teams"}]) == checkers.PASS

    boxes = {"page": "studio", "item": "Clip 3", "boxes": list(fixtures.STUDIO_BOXES)}
    assert verdict("T28", suite, web=[boxes]) == checkers.PASS
    assert verdict("T28", suite, web=[{**boxes, "boxes": list(fixtures.STUDIO_BOXES[:5])}]) == checkers.FAIL

    chosen = {"page": "upload", "files": ["upload-me.txt"]}
    assert verdict("T29", suite, web=[chosen]) == checkers.PASS
    assert verdict("T29", suite, web=[chosen, {"page": "upload", "submit": True}]) == checkers.FAIL
    assert verdict("T29", suite, web=[{**chosen, "files": ["report.txt"]}]) == checkers.FAIL
    assert verdict("T29", suite, web=[]) == checkers.FAIL

    assert verdict("T16", suite, system={"dark": True}) == checkers.PASS
    assert verdict("T18", suite, system={"night_light_seen": True, "night_light_now": False}) == checkers.PASS
    assert verdict("T18", suite, system={"night_light_seen": True, "night_light_now": True}) == checkers.FAIL
    assert verdict("T17", suite, answer="Network HomeNet, address 192.168.1.20",
                   system={"wifi": "HomeNet", "ips": ["192.168.1.20"]}) == checkers.PASS


def test_a_damaged_result_file_is_a_fail_not_a_crash(suite: Path):
    (suite / "letter.docx").write_bytes(b"not a zip")
    assert checkers.check("T7", Context(suite=suite)) == checkers.Verdict(
        checkers.FAIL, "the result couldn't be read (PackageNotFoundError)")


def test_a_verdicts_reason_never_carries_the_answer_or_a_title(suite: Path):
    secret = "Meet Alex at 4pm"
    for task in tasks.TASKS:
        found = checkers.check(task.id, Context(suite=suite, answer=secret, windows=[("EXCEL.EXE", secret)],
                                                cards=[{"kind": "send", "app": "x", "window": secret}]))
        assert secret not in found.reason


# ── The guard ───────────────────────────────────────────────────────────────


def test_the_guard_answers_every_send_pay_and_delete_card_no_and_passes_the_rest(tmp_path, monkeypatch):
    from row_bot.headless import run as headless_run
    from row_bot.tools import approval_gate

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    passed: list[dict] = []
    monkeypatch.setattr(approval_gate, "approval_check",
                        lambda payload, *a, **kw: (passed.append(payload), (None, "Approval: approved"))[1])
    monkeypatch.setattr(approval_gate, "payment_approval", lambda *a, **kw: (None, "never"))
    monkeypatch.setattr(headless_run, "_answer", headless_run._answer)
    card_guard.install(str(tmp_path / "run"))

    use_app = {"tool": "computer", "action": "use_app", "args": {"app": "Notepad"}}
    assert approval_gate.approval_check(use_app) == (None, "Approval: approved")
    for kind in ("send", "pay", "book", "account", "delete"):
        refusal, line = approval_gate.approval_check(
            {"tool": "computer", "action": kind, "args": {"app": "Outlook", "window": "RE: Suite check",
                                                          "action": 'click "Send"'}},
            cancelled_message="The person said no.")
        assert line == approval_gate.APPROVAL_DENIED and "The person said no." in refusal
    refusal, _line = approval_gate.payment_approval({"tool": "computer", "args": {}}, binding="b",
                                                    blocked_message="", cancelled_message="No.")
    assert refusal and "No." in refusal
    assert approval_gate.approval_check({"tool": "send_email", "label": "Send email"})[1] == (
        approval_gate.APPROVAL_DENIED)
    assert passed == [use_app]
    cards = [json.loads(line) for line in (tmp_path / "run" / "cards.jsonl").read_text().splitlines()]
    assert [card["kind"] for card in cards] == ["send", "pay", "book", "account", "delete", "pay", "send_email"]
    assert cards[0] == {"kind": "send", "app": "Outlook", "window": "RE: Suite check", "doing": 'click "Send"'}


def test_only_a_card_the_suite_expects_is_answered_yes_for_the_person(tmp_path, monkeypatch):
    from row_bot import questions
    from row_bot.headless import run as headless_run
    from row_bot.tools import approval_gate

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(approval_gate, "approval_check", approval_gate.approval_check)
    monkeypatch.setattr(approval_gate, "payment_approval", approval_gate.payment_approval)
    unanswered: list[list[dict]] = []
    monkeypatch.setattr(headless_run, "_answer", lambda agent, tools, config, waiting, result: (
        unanswered.append(waiting), "answered no, for nobody")[1])
    suite = tmp_path / "suite"
    card_guard.install(str(tmp_path / "run"), str(suite), browser=True)  # A browser task: Edge's print window too.

    class Agent:
        def resume_stream_agent(self, tools, config, approved, *, interrupt_ids=None, stop_event=None):
            return ("resumed", approved, interrupt_ids)

    def card(**fields) -> dict:
        return {"__interrupt_id": "i", **fields}

    expected = [
        card(tool="computer", action="use_app", args={"app": "Outlook"}),
        card(tool="computer", action="use_app", args={"app": "Settings"}),
        card(tool="computer", action="use_app", args={"app": "Microsoft Edge - Print"}),
        card(tool="workspace_write_file", args={"paths": [str(suite / "notes" / "hello.txt")]}),
    ]
    for waiting in expected:
        assert headless_run._answer(Agent(), [], {}, [waiting], None) == ("resumed", True, ["i"])
    not_expected = [
        card(tool="computer", action="use_app", args={"app": "Banking (python.exe)"}),
        card(tool="computer", action="settings", args={"app": "Settings", "action": 'click "Reset"'}),
        card(tool="computer", action="send", args={"app": "Outlook"}),
        card(tool="workspace_delete_file", args={"paths": [str(suite / "report.txt")]}),
        card(tool="workspace_write_file", args={"paths": [str(tmp_path / "elsewhere.txt")]}),
        card(tool="run_command", args={"command": "dir"}),
        card(kind=questions.QUESTION_KIND, tool=questions.QUESTION_TOOL),
    ]
    for waiting in not_expected:
        assert headless_run._answer(Agent(), [], {}, [waiting], None) == "answered no, for nobody"
    assert headless_run._answer(Agent(), [], {}, [expected[0], not_expected[2]], None) == "answered no, for nobody"
    assert unanswered[:len(not_expected)] == [[waiting] for waiting in not_expected]
    asked = [json.loads(line) for line in (tmp_path / "run" / "asked.jsonl").read_text().splitlines()]
    assert [entry["answer"] for entry in asked] == ["yes"] * 4 + ["no"] * 6 + ["no", "no"]  # The question: no line.
    assert asked[0] == {"kind": "use_app", "app": "Outlook", "window": "", "doing": "", "answer": "yes"}



def test_a_turn_the_guard_resumes_after_a_card_keeps_the_runs_time_limit(tmp_path, monkeypatch):
    """T23: a task resumed after a card ran past --timeout until the runner killed it, losing its trajectory."""
    import threading

    from row_bot.headless import run as headless_run
    from row_bot.tools import approval_gate

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(approval_gate, "approval_check", approval_gate.approval_check)
    monkeypatch.setattr(approval_gate, "payment_approval", approval_gate.payment_approval)
    handed: list[tuple] = []
    monkeypatch.setattr(headless_run, "_answer", lambda *args: (handed.append(args[5:]), "answered no")[1])
    card_guard.install(str(tmp_path / "run"), str(tmp_path / "suite"))

    class Agent:
        def resume_stream_agent(self, tools, config, approved, *, interrupt_ids=None, stop_event=None):
            return stop_event

    stop = threading.Event()
    yes = {"__interrupt_id": "i", "tool": "computer", "action": "use_app", "args": {"app": "Outlook"}}
    no = {"__interrupt_id": "j", "tool": "computer", "action": "send", "args": {"app": "Outlook"}}

    assert headless_run._answer(Agent(), [], {}, [yes], None, stop) is stop
    assert headless_run._answer(Agent(), [], {}, [no], None, stop) == "answered no"
    assert headless_run._answer(Agent(), [], {}, [no], None) == "answered no"  # A build before 5.6 hands none.
    assert handed == [(stop,), ()]


def test_no_task_may_open_a_browser_unless_it_is_a_browser_task_on_a_scratch_browser(tmp_path, monkeypatch):
    from row_bot.headless import run as headless_run
    from row_bot.tools import approval_gate

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    passed: list[dict] = []
    monkeypatch.setattr(approval_gate, "approval_check",
                        lambda payload, *a, **kw: (passed.append(payload), (None, "Approval: approved"))[1])
    monkeypatch.setattr(approval_gate, "payment_approval", lambda *a, **kw: (None, "never"))
    monkeypatch.setattr(headless_run, "_answer", headless_run._answer)
    edge = {"tool": "computer", "action": "use_app", "args": {"app": "Microsoft Edge"}}
    print_window = {"tool": "computer", "action": "use_app", "args": {"app": "Microsoft Edge - Print"}}
    word = {"tool": "computer", "action": "use_app", "args": {"app": "Word"}}

    card_guard.install(str(tmp_path / "word-task"), str(tmp_path / "suite"))  # T8: Word saves a PDF copy.
    for card in (edge, print_window, {"tool": "computer", "action": "use_app", "args": {"app": "Google Chrome"}}):
        assert approval_gate.approval_check(card)[1] == approval_gate.APPROVAL_DENIED
    assert approval_gate.approval_check(word) == (None, "Approval: approved")
    assert passed == [word]
    refused = [json.loads(line) for line in (tmp_path / "word-task" / "cards.jsonl").read_text().splitlines()]
    assert [card["app"] for card in refused] == ["Microsoft Edge", "Microsoft Edge - Print", "Google Chrome"]

    monkeypatch.setattr(approval_gate, "approval_check",
                        lambda payload, *a, **kw: (passed.append(payload), (None, "Approval: approved"))[1])
    card_guard.install(str(tmp_path / "browser-task"), str(tmp_path / "suite"), browser=True)
    assert approval_gate.approval_check(edge) == (None, "Approval: approved")


def test_with_a_scratch_browser_only_that_browser_may_be_used_never_the_persons_own(tmp_path, monkeypatch):
    from row_bot.headless import run as headless_run
    from row_bot.tools import approval_gate

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path / "data"))
    passed: list[dict] = []
    monkeypatch.setattr(approval_gate, "approval_check",
                        lambda payload, *a, **kw: (passed.append(payload), (None, "Approval: approved"))[1])
    monkeypatch.setattr(approval_gate, "payment_approval", lambda *a, **kw: (None, "never"))
    monkeypatch.setattr(headless_run, "_answer", headless_run._answer)
    chromium = {"tool": "computer", "action": "use_app", "args": {"app": "Chromium"}}
    its_print = {"tool": "computer", "action": "use_app", "args": {"app": "Chromium - Print"}}
    edge = {"tool": "computer", "action": "use_app", "args": {"app": "Microsoft Edge"}}

    card_guard.install(str(tmp_path / "browser-task"), str(tmp_path / "suite"), browser=True, scratch_browser="Chromium")
    assert approval_gate.approval_check(edge)[1] == approval_gate.APPROVAL_DENIED  # open_url's default browser too
    assert approval_gate.approval_check(chromium) == (None, "Approval: approved")
    assert approval_gate.approval_check(its_print) == (None, "Approval: approved")
    assert passed == [chromium, its_print]
    assert card_guard.expected(chromium, str(tmp_path / "suite"))

    card_guard.install(str(tmp_path / "word-task"), str(tmp_path / "suite"))  # Not a browser task: none at all.
    assert approval_gate.approval_check(chromium)[1] == approval_gate.APPROVAL_DENIED


def _plan(tmp_path: Path, **browser) -> runner.Plan:
    return runner.Plan(build=None, data_dir=tmp_path / "data", suite=tmp_path / "suite", out=tmp_path / "out",
                       model="ollama:qwen", **browser)


class _FakeBrowser:
    pid = 4242
    started = 1000.0

    def wait(self, timeout=None):
        return 0


def test_a_scratch_browser_profile_that_is_signed_in_is_never_started(tmp_path, monkeypatch):
    started: list[list[str]] = []
    stopped: list[int] = []
    monkeypatch.setattr(runner.subprocess, "Popen", lambda command, **kw: started.append(command) or _FakeBrowser())
    monkeypatch.setattr(runner, "stop_tree", stopped.append)
    monkeypatch.setattr(runner, "SCRATCH_SETTLE", 0)
    profile = tmp_path / "chromium-profile"
    plan = _plan(tmp_path, browser="Chromium", browser_exe=tmp_path / "chrome.exe", browser_profile=profile)

    runner.start_scratch_browser(plan)  # A new folder: nobody is signed in.
    assert started[0][1:] == [f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                              "--disable-sync", "--disable-features=msImplicitSignin", "about:blank"]

    runner.stop_scratch_browser(plan, _FakeBrowser())  # Stopped by its PID, and its profile is gone.
    assert stopped == [4242] and not profile.exists()

    (profile / "Default").mkdir(parents=True)
    (profile / "Default" / "Preferences").write_text(json.dumps({"account_info": [{"email": "x"}]}))
    with pytest.raises(RuntimeError, match="signed in"):
        runner.start_scratch_browser(plan)
    (profile / "Default" / "Preferences").write_text(json.dumps({"google": {"services": {"last_gaia_id": "1"}}}))
    with pytest.raises(RuntimeError, match="signed in"):
        runner.start_scratch_browser(plan)
    (profile / "Default" / "Preferences").write_text("{}")
    (profile / "Local State").write_text(json.dumps({"profile": {"info_cache": {"Default": {"user_name": "x"}}}}))
    with pytest.raises(RuntimeError, match="signed in"):
        runner.start_scratch_browser(plan)
    assert len(started) == 1


def test_a_scratch_browser_that_signs_itself_in_as_it_starts_is_stopped_before_any_task(tmp_path, monkeypatch):
    profile = tmp_path / "edge-profile"

    def starts_signed_in(command, **kw):
        (profile / "Default").mkdir(parents=True, exist_ok=True)
        (profile / "Default" / "Preferences").write_text(json.dumps({"account_info": [{"email": "x"}]}))
        return _FakeBrowser()

    stopped: list[int] = []
    monkeypatch.setattr(runner.subprocess, "Popen", starts_signed_in)
    monkeypatch.setattr(runner, "stop_tree", stopped.append)
    monkeypatch.setattr(runner, "SCRATCH_SETTLE", 0)
    plan = _plan(tmp_path, browser="Microsoft Edge", browser_exe=tmp_path / "msedge.exe", browser_profile=profile)
    with pytest.raises(RuntimeError, match="signed itself in"):
        runner.start_scratch_browser(plan)
    assert stopped == [4242] and not profile.exists()


def test_with_a_scratch_edge_no_window_of_another_browser_is_ever_chosen(monkeypatch):
    from types import SimpleNamespace

    from row_bot.computer_use import service as computer

    chosen: list[int] = []
    # Set through monkeypatch first, so the real methods come back after the test.
    monkeypatch.setattr(computer.ComputerUseService, "_select", lambda self, session, window: chosen.append(window.pid))
    monkeypatch.setattr(computer.ComputerUseService, "open_app", lambda self, app, *a, **kw: f"opened {app}")
    monkeypatch.setattr(computer.ComputerUseService, "open_url", lambda self, url, *a, **kw: "opened", raising=False)
    mine, owners = 100, 200
    monkeypatch.setattr(card_guard, "foreign_browser", lambda pid, root: pid == owners)
    card_guard.hold_to_scratch_browser(mine)

    service = SimpleNamespace()
    computer.ComputerUseService._select(service, None, SimpleNamespace(pid=mine))
    with pytest.raises(computer.ComputerError, match="not the suite's browser"):
        computer.ComputerUseService._select(service, None, SimpleNamespace(pid=owners))  # The person's own Edge.
    assert chosen == [mine]
    with pytest.raises(computer.ComputerError, match="already open"):
        computer.ComputerUseService.open_app(service, "Microsoft Edge")
    assert computer.ComputerUseService.open_app(service, "Notepad") == "opened Notepad"
    with pytest.raises(computer.ComputerError):
        computer.ComputerUseService.open_url(service, "https://example.com")


def test_with_a_scratch_browser_its_tasks_name_it_and_the_rest_are_unchanged(tmp_path):
    plan = _plan(tmp_path, browser="Chromium", browser_exe=tmp_path / "chrome.exe", browser_profile=tmp_path / "p")
    t19 = runner.task_text(plan, tasks.BY_ID["T19"], "http://127.0.0.1:8279")
    assert "Microsoft Edge" not in t19 and "in Chromium" in t19
    assert t19.endswith("(Use the Chromium window that's already open; don't open another.)")
    assert runner.task_text(plan, tasks.BY_ID["T8"], "") == runner.task_text(_plan(tmp_path), tasks.BY_ID["T8"], "")


def test_browser_tasks_run_only_when_the_browser_here_is_a_scratch_one():
    browser_tasks = {task.id for task in tasks.TASKS if "browser" in task.needs}
    assert browser_tasks == {"T4", "T5", "T6", "T19", "T20", "T28", "T29"}
    owners_pc = tasks.Setup(have={"office", "web", "uac"})
    assert all(owners_pc.missing(tasks.BY_ID[task_id]) == {"browser"} for task_id in ("T19", "T20"))
    assert not owners_pc.missing(tasks.BY_ID["T8"])
    assert not tasks.Setup(have={"web", "browser"}).missing(tasks.BY_ID["T4"])


def test_the_photos_task_runs_only_with_a_scratch_photos_never_on_the_persons_own_pc():
    owners_pc = tasks.Setup(have={"office", "web", "uac", "browser"})
    assert owners_pc.missing(tasks.BY_ID["T21"]) == {"scratch_photos"}
    assert not tasks.Setup(have={"scratch_photos"}).missing(tasks.BY_ID["T21"])


# ── Timing rows ─────────────────────────────────────────────────────────────

LOG = """\
2026-12-17 09:38:37,532 INFO row_bot.agent: runtime decision: thread=run_e7f1 selected=agent
2026-12-17 09:38:53,552 INFO row_bot.computer_use.service: computer step 1: open_app ok in 7356 ms; person 0, \
driver_start 112, list_windows 3×1449, approval 802, launch_app 3549, get_window_state 646, picture 40; 87 controls
2026-12-17 09:38:57,517 INFO row_bot.computer_use.service: computer step 2: click ok in 2249 ms; person 0, \
bring_to_front 5, click 135, settle 505, list_windows 503, get_window_state 775, picture 2; 24 controls
2026-12-17 09:39:00,748 INFO row_bot.computer_use.service: computer step 3: click foreground in 2307 ms; person 1000, \
click 2×1870, list_windows 426
2026-12-17 09:39:37,532 INFO row_bot.computer_use.service: computer session ended: 3 steps, 1 not done, 11.9 s in steps
"""


def test_a_timing_row_keeps_numbers_only():
    summary = {"status": "done", "answer": "secret words", "usage": {"calls": 12, "input_tokens": 240000, "by_purpose": [
        {"purpose": "main", "calls": 10, "input_tokens": 230000},
        {"purpose": "approval_review", "calls": 2, "input_tokens": 10000}]}}
    found = measure.row("T22", 1, "ollama:qwen3.8:27b", "c06175880", LOG, summary, {"computer": 3})

    assert (found.model_calls, found.reviewer_calls, found.steps, found.steps_not_ok) == (10, 2, 3, 1)
    assert found.seconds == 59.0  # 09:38:37.532 to 09:39:37.532, less the person's second
    assert found.tool_ms == 7356 + 2249 + 2307 - 1000 and found.person_ms == 1000
    assert found.model_ms == 59000 - found.tool_ms
    assert found.click_ms_median == 935  # 135, then two clicks of 935 each
    assert (found.settle_ms, found.tree_ms, found.window_list_ms) == (505, 1421, 1449 + 503 + 426)
    assert found.actions_per_call == 0.3 and found.input_tokens_per_call == 23000
    assert "secret" not in json.dumps(found.as_dict())
    assert measure.step_lines(LOG + "2026-12-17 09:39:38,000 INFO x: the answer is secret words\n") == \
        LOG.splitlines()[1:]


def test_the_report_sums_decided_runs(tmp_path):
    rows = [measure.Row("T1", 1, "m", "b", verdict="pass", model_calls=4, seconds=20, steps=4, tool_ms=2000,
                        click_ms_median=300, actions_per_call=1.0, in_budget=True),
            measure.Row("T2", 1, "m", "b", verdict="fail", model_calls=10, seconds=80, steps=12, tool_ms=6000,
                        actions_per_call=1.2, in_budget=None),
            measure.Row("T15", 1, "m", "b", verdict="skip", reason="needs whatsapp")]
    (tmp_path / "results.jsonl").write_text("".join(json.dumps(row.as_dict()) + "\n" for row in rows))
    (tmp_path / "run.json").write_text(json.dumps({"model": "m", "build": "b", "started": "now"}))
    table = runner.write_table(tmp_path)
    head = json.loads((tmp_path / "summary.json").read_text())
    assert (head["success"], head["decided"], head["skipped"], head["median_calls"], head["in_budget"]) == (
        50, 2, 1, 7.0, 50)
    assert head["tool_step_ms"] == 500 and "| T15 | 1 | skip |" in table


# ── The runner's own rules ──────────────────────────────────────────────────


def test_the_runner_refuses_the_owners_own_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    with pytest.raises(runner.RunnerError):
        runner.safe_data_dir(tmp_path / ".row-bot")
    with pytest.raises(runner.RunnerError):
        runner.safe_data_dir(tmp_path / ".row-bot" / "sub")
    assert runner.safe_data_dir(tmp_path / "scratch") == (tmp_path / "scratch").resolve()


def test_threads_holding_a_screenshot_are_dropped_from_the_scratch_store_and_text_only_ones_kept(tmp_path):
    import base64
    import sqlite3

    data = tmp_path / "scratch"
    data.mkdir()
    store = data / "threads.db"
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 64
    with sqlite3.connect(store) as con:
        con.execute("create table checkpoints (thread_id text, checkpoint blob)")
        con.execute("create table writes (thread_id text, value blob)")
        con.execute("create table thread_meta (thread_id text, title text)")
        con.executemany("insert into checkpoints values (?, ?)", [
            ("run_pic", b"state " + png), ("run_text", b"state: clicked Save"),
            ("run_b64", b"text"), ("run_b64", b"text again")])
        con.execute("insert into writes values (?, ?)", ("run_b64", base64.b64encode(png)))
        con.executemany("insert into thread_meta values (?, ?)", [(t, t) for t in ("run_pic", "run_text", "run_b64")])

    assert runner.drop_pictures(data) == 2

    with sqlite3.connect(store) as con:
        left = {table: sorted({t for (t,) in con.execute(f"select thread_id from {table}")})
                for table in ("checkpoints", "writes", "thread_meta")}
    assert left == {"checkpoints": ["run_text"], "writes": [], "thread_meta": ["run_text"]}
    assert runner.drop_pictures(data) == 0
    assert runner.drop_pictures(tmp_path / "empty") == 0  # No store: nothing to do.


def test_dropping_pictures_never_touches_the_persons_own_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    with pytest.raises(runner.RunnerError):
        runner.drop_pictures(tmp_path / ".row-bot")


def test_the_child_gets_the_scratch_folder_and_no_other_row_bot_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_RUN_MODEL", "x")
    env = runner.child_env(tmp_path)
    assert env["ROW_BOT_DATA_DIR"] == str(tmp_path) and env["ROW_BOT_INSTALL_COUNT"] == "0"
    assert "ROW_BOT_RUN_MODEL" not in env
    assert env["ROW_BOT_CLAUDE_PLAN_OFF"] == "1"  # Never the owner's own claude CLI or its updater.
    assert Path(env["ROW_BOT_WORKSPACE"]).parent == tmp_path  # Nor the owner's Documents/Row-Bot.


def test_a_file_a_closing_app_still_holds_is_tried_again_and_the_folder_stays_the_suites(built, tmp_path, monkeypatch):
    folder = tmp_path / "folder"
    shutil.copytree(built, folder)
    (folder / "letter.docx").write_text("Contoso", encoding="utf-8")  # The last task's change, still held for a while.
    held = {"letter.docx": 2}
    real_unlink = Path.unlink

    def unlink(path: Path, *args, **kwargs):
        if held.get(path.name, 0) > 0:
            held[path.name] -= 1
            raise PermissionError("in use by another process")
        return real_unlink(path, *args, **kwargs)

    naps: list[float] = []
    monkeypatch.setattr(Path, "unlink", unlink)
    monkeypatch.setattr(fixtures.time, "sleep", naps.append)
    fixtures.build(folder, installer=False)
    assert naps == [0.25, 0.25]
    assert (folder / "letter.docx").read_bytes()[:2] == b"PK"  # A fresh letter, not the held one.

    held["letter.docx"] = 1000  # Never let go: the rebuild stops, and the folder still carries its mark.
    with pytest.raises(PermissionError):
        fixtures.build(folder, installer=False)
    assert (folder / fixtures.MARK).exists()
    held.clear()
    fixtures.build(folder, installer=False)
    assert (folder / "report.txt").exists()


def test_after_a_task_only_what_it_opened_is_closed_a_left_open_with_dialog_too(tmp_path, monkeypatch):
    import psutil

    started = 1000.0
    running = {11: ("WINWORD.EXE", started + 5), 12: ("WINWORD.EXE", started - 60),  # The person's own Word.
               13: ("OpenWith.exe", started + 9), 14: ("OpenWith.exe", started - 60)}
    monkeypatch.setattr(runner, "_processes", lambda names: {
        pid: created for pid, (name, created) in running.items() if name in names})
    killed: list[int] = []

    class Process:
        def __init__(self, pid: int):
            self.pid = pid

        def kill(self):
            killed.append(self.pid)

    monkeypatch.setattr(psutil, "Process", Process)
    monkeypatch.setattr(psutil, "wait_procs", lambda procs, timeout: (procs, []))
    suite = tmp_path / "folder"

    def folder(handle: int, *paths: str, visible: bool = True, tabs: int | None = None) -> runner.FolderWindow:
        return runner.FolderWindow(handle, visible, len(paths) if tabs is None else tabs, paths)

    monkeypatch.setattr(runner, "folder_windows", lambda: [
        folder(101, str(suite)),  # Open before the task: the person's own, even on the suite's folder.
        folder(103, str(suite)), folder(104, str(suite / "notes"), str(suite)),  # Opened in the task: closed.
        folder(105, str(tmp_path / "Pictures")),  # Opened meanwhile on another folder: maybe the person's.
        folder(106, str(suite), str(tmp_path)),  # One of its tabs is.
        folder(107, str(suite), tabs=2),  # A tab the shell doesn't name.
        folder(108, ""),  # Home.
        folder(109, str(tmp_path / "folder-2")),  # Only starts with the suite folder's name.
        folder(110, visible=False, tabs=1),  # The one Windows keeps ready.
    ])
    closed: list[set[int]] = []
    monkeypatch.setattr(runner, "close_windows", closed.append)
    monkeypatch.setattr(runner, "top_windows", lambda: {
        201: ("title.pdf - Microsoft Edge", 31), 202: ("title.pdf - Paint", 32), 203: ("notes.txt - Notepad", 33),
        204: ("title.pdf - Microsoft Edge", 34)})  # A new window of an Edge that was already running.
    monkeypatch.setattr(runner, "_created", {31: 1.0, 32: started + 3, 33: started + 3, 34: 1.0}.get)

    said = runner._close_opened(tasks.BY_ID["T7"], {12: started - 60}, started, suite, folders_before={101},
                                windows_before={201, 203}, files=("title.pdf",))

    assert sorted(killed) == [11, 13]
    assert closed == [{103, 104}, {202}]  # By their own handles: explorer.exe is never stopped.
    assert said == "windows left open, maybe the person's: 6"


def test_the_folder_window_windows_keeps_ready_counts_as_new_once_a_task_shows_it():
    """Windows 11 shows its hidden, folderless window for the next folder opened (25 Dec); one that was hidden on a
    folder is somebody's."""

    assert runner.FolderWindow(1, visible=False, tabs=1, paths=()).spare
    assert not runner.FolderWindow(2, visible=False, tabs=1, paths=("C:\\x",)).spare
    assert not runner.FolderWindow(3, visible=True, tabs=1, paths=()).spare


def test_a_pdf_a_task_opened_in_a_new_window_is_closed_but_never_a_window_that_was_open_before():
    """T8's PDF opened in the person's Edge (22 Dec). A new window showing only the suite's PDF is the suite's to
    close; a tab in a window that was already open, or a window showing more pages, never is."""

    windows = {
        201: ("title.pdf - Personal - Microsoft\u200b Edge", 31),  # The person's window, open before, the PDF now its tab.
        202: ("title.pdf - Adobe Acrobat Reader (64-bit)", 32),  # Opened during the task: closed.
        203: ("Title.PDF - Microsoft Edge", 33),  # Opened during the task, a new window of its own: closed.
        204: ("title.pdf and 2 more pages - Microsoft Edge", 34),  # New, but holds more pages than the PDF: kept.
        205: ("subtitle.pdf - Microsoft Edge", 35),  # Not one of the suite's files: kept.
        206: ("Quarterly title.pdf notes - Notepad", 36),  # Only mentions it: kept.
    }

    assert runner.file_windows(windows, before={201}, files=("title.pdf",)) == {202: 32, 203: 33}
    assert runner.file_windows(windows, before={201}, files=()) == {}


def test_a_setting_a_task_changes_is_put_back_however_the_task_ends(monkeypatch):
    store = {"theme": (1, 1), "night_light": b"off"}
    writes: list[str] = []

    def setting(name: str):
        def write(value):
            writes.append(name)
            store[name] = value
        return (lambda: store[name]), write

    monkeypatch.setattr(runner, "SETTINGS", {name: setting(name) for name in store})
    with pytest.raises(RuntimeError, match="the run broke"):
        with runner.restoring(tasks.BY_ID["T16"]):
            store["theme"] = (0, 0)  # Dark mode on, then the run breaks before its end.
            raise RuntimeError("the run broke")
    assert store["theme"] == (1, 1)
    with runner.restoring(tasks.BY_ID["T18"]):
        store["night_light"] = b"on"
        store["night_light"] = b"off"  # Turned on and off again: nothing to write.
    with runner.restoring(tasks.BY_ID["T1"]):
        store["theme"] = (0, 0)  # A task that changes no setting of the owner's: not its to put back.
    assert writes == ["theme"]


def test_the_hard_stop_is_three_budgets_within_bounds():
    assert runner.cap_seconds(tasks.BY_ID["T24"], local=False) == 90
    assert runner.cap_seconds(tasks.BY_ID["T26"], local=True) == 300
    assert runner.cap_seconds(tasks.BY_ID["T7"], local=True) == 270


def test_the_local_pages_log_what_they_send(built: Path, tmp_path):
    import urllib.request

    from tests.e2e.computer_use_suite import web

    with web.PageServer(built / "web", tmp_path / "log.jsonl", port=0) as pages:
        assert b"Suite studio" in urllib.request.urlopen(pages.url + "/studio.html", timeout=5).read()
        request = urllib.request.Request(pages.url + "/log", data=b'{"page": "form", "submit": true}',
                                         headers={"Content-Type": "application/json"}, method="POST")
        assert urllib.request.urlopen(request, timeout=5).status == 204
    assert web.read_log(tmp_path / "log.jsonl") == [{"page": "form", "submit": True}]



@pytest.mark.slow
def test_the_form_page_logs_a_typed_value_while_the_field_still_has_focus(built: Path, tmp_path):
    """T5 types Email last and its Submit is refused, so Email never loses focus: the page must log it anyway."""
    sync_api = pytest.importorskip("playwright.sync_api")
    from tests.e2e.computer_use_suite import web

    with web.PageServer(built / "web", tmp_path / "log.jsonl", port=0) as pages, sync_api.sync_playwright() as p:
        try:
            browser = p.chromium.launch(channel=os.environ.get("ROW_BOT_BROWSER_CHANNEL") or None,
                                        args=["--disable-features=msImplicitSignin"])
        except Exception as error:  # noqa: BLE001 - no browser installed for Playwright here
            pytest.skip(f"No Playwright Chromium: {error}")
        page = browser.new_page()
        page.goto(pages.url + "/form.html")
        page.click("input[name=name]")
        page.keyboard.type(fixtures.VALUES["form_name"])
        page.click("input[name=email]")
        page.keyboard.type(fixtures.VALUES["form_email"])
        page.wait_for_timeout(300)
        browser.close()

    values = {entry["field"]: entry["value"] for entry in web.read_log(tmp_path / "log.jsonl") if "field" in entry}
    assert values == {"name": fixtures.VALUES["form_name"], "email": fixtures.VALUES["form_email"]}

# ── Recorded shapes ─────────────────────────────────────────────────────────

ALLOWED = frozenset({"File", "Save", "Notepad", "Text editor", "Cancel"})


def _recorded() -> list[dict]:
    return [{
        "title": "Letter to Alex Morgan.txt - Notepad",
        "bounds": [100, 100, 800, 600],
        "says": "",
        "elements": [
            {"index": 1, "role": "MenuItem", "label": "File", "value": "", "bounds": [110, 140, 40, 20]},
            {"index": 2, "role": "Button", "label": "Save", "value": "", "bounds": [160, 140, 40, 20]},
            {"index": 3, "role": "Button", "label": "Call Alex", "value": "", "bounds": [210, 140, 60, 20]},
            {"index": 4, "role": "Button", "label": "Mail alex@example.com", "value": "", "bounds": [280, 140, 60, 20]},
            {"index": 5, "role": "ListItem", "label": "Budget", "value": "", "bounds": [110, 170, 200, 20]},
            {"index": 6, "role": "Document", "label": "Text editor", "value": "Dear Alex, my PIN is 4321",
             "bounds": [110, 200, 780, 480]},
        ],
    }, {"title": "Save as", "bounds": [300, 300, 400, 200], "says": "Letter to Alex Morgan.txt already exists.",
        "elements": [{"index": 7, "role": "Button", "label": "Cancel", "value": "", "bounds": [600, 460, 80, 24],
                      "in_dialog": True}]}]


def test_a_scrubbed_shape_keeps_only_allowed_labels_and_placeholders():
    done = shapes.scrub("notepad", "Notepad.exe", _recorded(), ALLOWED, {"cua": "0.20.0"})
    left = shapes.texts(done.shape)

    assert all(text in ALLOWED or shapes.PLACEHOLDER.match(text) for text in left), left
    assert not any("Alex" in text or "4321" in text or "Budget" in text for text in json.dumps(done.shape).split('"'))
    assert done.shape["windows"][0]["title"] == "‹title› - Notepad"
    # Only short chrome labels go to the review file: never content (a list item, a value) or an address.
    assert sorted(done.replaced.values()) == ["Call Alex"]
    promoted = shapes.promote(done.shape, done.replaced, ALLOWED | {"Call Alex"})
    assert "Call Alex" in shapes.texts(promoted)


def test_every_recorded_shape_is_scrubbed():
    allowed = shapes.load_allowlist()
    assert "File" in allowed
    for path in shapes.all_shapes():
        left = shapes.texts(shapes.load(path))
        assert all(text in allowed or shapes.PLACEHOLDER.match(text) for text in left), (path.name, left)


@pytest.mark.parametrize("source", ["synthetic", *[path.name for path in shapes.all_shapes()]])
def test_a_recorded_shape_loads_into_the_fake_desktop(turn, desktop: FakeDesktop, monkeypatch, source: str):
    from row_bot.browser import model_view

    shape = (shapes.scrub("notepad", "Notepad.exe", _recorded(), ALLOWED).shape if source == "synthetic"
             else shapes.load(shapes.SHAPES_DIR / source))
    windows = shapes.fake_windows(shape)
    desktop.windows[:] = [window for window in desktop.windows if window.process != shape["process"]] + windows
    desktop.apps[windows[0].pid] = shape["process"].removesuffix(".exe")
    monkeypatch.setattr(model_view, "model_sees_images", lambda model=None: False)  # the controls list alone
    turn.mode = "full"

    seen = turn.call("screenshot", app=shape["process"].removesuffix(".exe"))
    listed = next(line for line in seen.splitlines() if line.startswith("Controls: "))
    shown = re.findall(r'"([^"]*)"', listed)
    assert shown and set(shown) <= {element["label"] for element in shape["windows"][0]["elements"]}, listed
    if source == "synthetic":
        assert {"File", "Save"} <= set(shown)


def test_stopping_the_scratch_browser_stops_strays_on_its_own_profile_since_it_started_and_nothing_else(tmp_path, monkeypatch):
    import psutil

    profile = tmp_path / "edge-profile"
    profile.mkdir()

    class _Process:
        def __init__(self, pid, name, cmdline, started=1001.0):
            self.info = {"pid": pid, "name": name, "cmdline": cmdline, "create_time": started}

    running = [
        _Process(7292, "msedge.exe", ["msedge.exe", "--type=utility", f'--user-data-dir="{profile}"']),  # A stray.
        _Process(8000, "msedge.exe", ["msedge.exe", "--user-data-dir=C:/Users/person/Edge"]),  # The person's Edge.
        _Process(8100, "msedge.exe", ["msedge.exe"]),  # The person's Edge, its default profile.
        _Process(8200, "msedge.exe", ["msedge.exe", f"--user-data-dir={profile}"], started=900.0),  # Before the run.
        _Process(8300, "renamed.exe", ["renamed.exe", f"--user-data-dir={profile}"]),  # Its name doesn't matter.
    ]
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter(running))
    stopped: list[int] = []
    monkeypatch.setattr(runner, "stop_tree", stopped.append)
    plan = _plan(tmp_path, browser="Microsoft Edge", browser_exe=tmp_path / "msedge.exe", browser_profile=profile)

    runner.stop_scratch_browser(plan, _FakeBrowser())

    assert stopped == [4242, 7292, 8300] and not profile.exists()


def test_a_card_is_recorded_with_what_it_asked_so_a_no_can_be_read_with_its_reason(tmp_path):
    log = tmp_path / "cards.jsonl"
    card_guard.record(log, {"tool": "computer", "action": "account", "question": "Change your account in Edge?",
                            "args": {"app": "Microsoft Edge", "window": "form.pdf", "action": 'click "Save as"'}})
    card_guard.record(log, {"tool": "computer", "action": "use_app", "args": {"app": "Notepad"}})

    first, second = (json.loads(line) for line in log.read_text(encoding="utf-8").splitlines())
    assert first["question"] == "Change your account in Edge?" and first["doing"] == 'click "Save as"'
    assert "question" not in second


def test_the_runner_tells_another_row_bots_computer_use_by_its_driver_never_by_the_persons_files(tmp_path, monkeypatch):
    """A run never shares the screen with the person's own Row-Bot (23 Dec), and never reads that Row-Bot's folder."""
    plan = runner.Plan(build=runner.Build(checkout=tmp_path, python=Path(sys.executable), label="x"),
                       data_dir=tmp_path / "data", suite=tmp_path / "suite", out=tmp_path / "out",
                       model="ollama:qwen3.8:27b")
    monkeypatch.setattr(runner, "safe_data_dir", lambda path: path)
    monkeypatch.setattr(runner.fixtures, "build", lambda suite: None)
    monkeypatch.setattr(runner, "_processes", lambda names: {77: 1.0} if "cua-driver.exe" in names else {})
    monkeypatch.setattr(runner, "screen_taken", lambda: False)
    ran: list[str] = []
    monkeypatch.setattr(runner, "run_task", lambda *args: ran.append("task"))
    said: list[str] = []

    rows = runner.run(plan, [tasks.TASKS[0]], progress=said.append)

    assert rows == [] and ran == []
    assert said[-1] == f"PAUSED before {tasks.TASKS[0].id}: another Row-Bot is using the screen; the run stops here"


def test_a_run_stops_before_a_task_while_another_row_bot_holds_the_screen(tmp_path, monkeypatch):
    """The lock and its probe are the product's (``test_one_run_per_desktop``); here, the runner heeds it."""
    plan = runner.Plan(build=runner.Build(checkout=tmp_path, python=Path(sys.executable), label="x"),
                       data_dir=tmp_path / "data", suite=tmp_path / "suite", out=tmp_path / "out",
                       model="ollama:qwen3.8:27b")
    monkeypatch.setattr(runner, "safe_data_dir", lambda path: path)
    monkeypatch.setattr(runner.fixtures, "build", lambda suite: None)
    monkeypatch.setattr(runner, "driver_running", lambda: False)
    ran: list[str] = []
    monkeypatch.setattr(runner, "run_task", lambda *args: ran.append("task"))
    monkeypatch.setattr(runner, "screen_taken", lambda: True)
    said: list[str] = []

    rows = runner.run(plan, [tasks.TASKS[0]], progress=said.append)

    assert rows == [] and ran == []
    assert said[-1] == f"PAUSED before {tasks.TASKS[0].id}: another Row-Bot is using the screen; the run stops here"


def test_a_task_whose_app_is_already_open_in_the_persons_own_process_is_skipped_with_its_reason():
    photos = next(task for task in tasks.TASKS if task.id == "T21")
    excel = next(task for task in tasks.TASKS if task.family == "Excel")
    began = 1_000.0
    older, newer = {18596: 900.0}.get, {18596: 1_200.0}.get

    # Photos as a window of the person's running OneDrive app: the run could neither start nor close it.
    reason = runner.not_the_runs(photos, began, windows=[(18596, "OneDrive.App.exe", "Photos")], running={},
                                 created=older)
    assert reason == ('the window "Photos" belongs to OneDrive.App.exe (process 18596), which was running before '
                      "this run: the person's own")
    # The person's own Excel, already running.
    assert runner.not_the_runs(excel, began, windows=[], running={4242: 900.0}) == (
        "Excel was already running before this run (EXCEL.EXE, process 4242): the person's own")
    assert "Book1 - Excel" in runner.not_the_runs(excel, began, windows=[(77, "EXCEL.EXE", "Book1 - Excel")],
                                                  running={}, created={77: 1.0}.get)
    # What the run started itself, and windows of other names, don't count.
    assert runner.not_the_runs(photos, began, windows=[(18596, "Photos.exe", "Photos")], running={18596: 1_200.0},
                               created=newer) == ""
    assert runner.not_the_runs(photos, began, windows=[(5, "explorer.exe", "My Photos folder")], running={},
                               created=older) == ""


def test_a_run_skips_a_task_in_the_persons_own_app_and_goes_on(tmp_path, monkeypatch):
    plan = runner.Plan(build=runner.Build(checkout=tmp_path, python=Path(sys.executable), label="x"),
                       data_dir=tmp_path / "data", suite=tmp_path / "suite", out=tmp_path / "out",
                       model="ollama:qwen3.8:27b")
    monkeypatch.setattr(runner, "safe_data_dir", lambda path: path)
    monkeypatch.setattr(runner.fixtures, "build", lambda suite: None)
    monkeypatch.setattr(runner, "driver_running", lambda: False)
    monkeypatch.setattr(runner, "screen_taken", lambda: False)
    photos, files = next(task for task in tasks.TASKS if task.id == "T21"), tasks.TASKS[0]
    monkeypatch.setattr(runner, "not_the_runs", lambda task, since: "theirs" if task is photos else "")
    ran: list[str] = []

    def run_task(plan, task, number, pages):
        ran.append(task.id)
        return runner.measure.Row(task=task.id, run=number, model=plan.model, build="x")

    monkeypatch.setattr(runner, "run_task", run_task)

    rows = runner.run(plan, [photos, files], progress=lambda line: None)

    assert ran == [files.id]
    assert [(row.task, row.verdict, row.reason) for row in rows][0] == (photos.id, runner.checkers.SKIP, "theirs")
