"""open_app with a name the app isn't installed by, and an app that shows a splash first (5.6 T8, T10).

T8: qwen asked for "Microsoft Word"; Cua opens Word only as "Word", the Start menu's name, and Row-Bot's Fix sent
the model to "open it yourself". Now the one installed app whose name is whole words of the asked name, in order,
opens, on a card that names it and its program. Two such apps, or none, open nothing and say what to call.

T10: Excel's "Opening - Excel" splash was chosen, closed, and the run ended on "The window closed". A window that
closes as it is chosen while the app starts isn't the app's: Row-Bot waits for the next one.
"""

from __future__ import annotations

import pytest

from tests.fixtures.fake_desktop import FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.test_task_suite import questions_asked

pytestmark = [pytest.mark.subsystem]

WORD = r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE"


def _word(_desktop: FakeDesktop) -> FakeWindow:
    return FakeWindow(6001_0001, 6101, "WINWORD.EXE", "Document1 - Word", (100, 100, 900, 700),
                      controls=[FakeControl("Document", "Page 1 content", (50, 150, 800, 500))])


def _launches(desktop: FakeDesktop) -> list[str]:
    return [args.get("name") for name, args in desktop.calls if name == "launch_app"]


def _launched_besides(desktop: FakeDesktop, asked: str) -> list[str]:
    """What was launched by another name than the one asked (that one is tried again as the tool runs again after
    each card, as LangGraph runs it, and opens nothing)."""

    return [name for name in _launches(desktop) if name != asked]


def test_a_name_that_opens_nothing_opens_the_one_installed_app_it_names_on_a_card_naming_it(turn, desktop):
    desktop.launchable["Word"] = _word
    desktop.apps[6001_0001] = "Word"
    desktop.process_paths[6001_0001] = WORD
    desktop.start_menu = [("Word", WORD), ("WordPad", r"C:\Program Files\Windows NT\Accessories\wordpad.exe"),
                          ("Excel", r"C:\Program Files\Microsoft Office\root\Office16\EXCEL.EXE")]
    turn.answers = [True, True]

    said = turn.call("open_app", app="Microsoft Word")

    # Asked by the name the model gave, then for what will run: its name and its program.
    assert questions_asked(turn) == ["Let Row-Bot open and use Microsoft Word in this chat?",
                                     "Let Row-Bot open and use Word (WINWORD.EXE) in this chat?"]
    assert turn.asked[1]["description"].startswith(
        'Nothing opened by the name "Microsoft Word", so this opens the installed app Word (WINWORD.EXE). '
        f"The program it starts is {WORD}. ")
    assert turn.asked[1]["args"]["program"] == WORD
    assert _launched_besides(desktop, "Microsoft Word") == ["Word"]
    assert said.startswith('Opened Word (nothing opens by the name "Microsoft Word"). Use app="Word" from now on. '
                           "It wasn't open: when you're done, close it unless the person used it")
    assert desktop.front == 6101

    # The same name again uses that window: nothing more is launched or asked.
    assert not turn.call("open_app", app="Microsoft Word").startswith("Error")
    assert _launched_besides(desktop, "Microsoft Word") == ["Word"] and len(turn.asked) == 2


def test_an_app_cua_lists_as_installed_is_found_by_its_launch_path(turn, desktop):
    desktop.launchable["Paint"] = lambda _desktop: FakeWindow(
        6201_0001, 6301, "mspaint.exe", "Untitled - Paint", (100, 100, 800, 600))
    desktop.installed["Paint"] = r"shell:appsFolder\Microsoft.Paint_8wekyb3d8bbwe!App"
    turn.answers = [True, True]

    turn.call("open_app", app="Microsoft Paint")

    assert questions_asked(turn)[1] == ("Let Row-Bot open and use Paint (Microsoft.Paint_8wekyb3d8bbwe!App) in this "
                                        "chat?")
    assert _launched_besides(desktop, "Microsoft Paint") == ["Paint"]


def test_no_to_the_app_that_would_open_instead_opens_nothing(turn, desktop):
    desktop.launchable["Word"] = _word
    turn.answers = [True]
    assert turn.call("open_app", app="Microsoft Word").startswith("Error: Row-Bot couldn't open Microsoft Word.")
    desktop.start_menu = [("Word", WORD)]  # Installed since. "Microsoft Word" was allowed: only Word asks.
    turn.answers = [False]

    said = turn.call("open_app", app="Microsoft Word")

    assert questions_asked(turn)[1:] == ["Let Row-Bot open and use Word (WINWORD.EXE) in this chat?"]
    assert said.endswith("\nThe person said no: Row-Bot won't use Word (WINWORD.EXE).")
    assert _launched_besides(desktop, "Microsoft Word") == []


def test_on_hands_off_the_app_opens_without_a_card(turn, desktop):
    desktop.launchable["Word"] = _word
    desktop.start_menu = [("Word", WORD)]
    desktop.process_paths[6001_0001] = WORD
    turn.mode = "full"

    assert turn.call("open_app", app="Microsoft Word").startswith('Opened Word (nothing opens by the name')
    assert turn.asked == [] and _launches(desktop) == ["Microsoft Word", "Word"]  # No card: one run.


def test_two_installed_apps_the_name_could_be_open_nothing_and_are_listed(turn, desktop):
    desktop.launchable["Adobe Acrobat"] = desktop.launchable["Acrobat Reader"] = _word
    desktop.start_menu = [("Adobe Acrobat", r"C:\Program Files\Adobe\Acrobat DC\Acrobat\Acrobat.exe"),
                          ("Acrobat Reader", r"C:\Program Files\Adobe\Reader\AcroRd32.exe")]
    turn.answers = [True]

    said = turn.call("open_app", app="Adobe Acrobat Reader")

    assert said == ("Error: Row-Bot couldn't open Adobe Acrobat Reader: nothing opens by that name, and more than one "
                    'installed app could be it: "Adobe Acrobat", "Acrobat Reader".\n'
                    "Fix: Call open_app with one of those exact names, the one the person meant. If you can't tell "
                    "which, ask the person.")
    assert _launches(desktop) == ["Adobe Acrobat Reader"] and len(turn.asked) == 1


@pytest.mark.parametrize(("asked", "installed"), [
    ("Google Chrome", ("Go", r"C:\Program Files\Go\bin\go.exe")),  # "Go" is no whole word of it.
    ("WordPad Classic", ("Word", WORD)),  # Nor "Word" of "WordPad".
    ("Word Microsoft", ("Microsoft Word", WORD)),  # Not in order.
    ("Microsoft Word", ("Word", "")),  # Its program can't be told: the card couldn't name what runs.
])
def test_a_name_no_installed_app_is_whole_words_of_says_to_use_the_start_menu_name(turn, desktop, asked, installed):
    desktop.launchable[installed[0]] = _word
    desktop.start_menu = [installed]
    turn.answers = [True]

    said = turn.call("open_app", app=asked)

    assert said == (f"Error: Row-Bot couldn't open {asked}.\n"
                    "Fix: Call open_app again with the app's name as the Start menu or Applications shows it: often "
                    'shorter, without the company\'s name ("Word", not "Microsoft Word").')
    assert "yourself" not in said
    assert _launches(desktop) == [asked]


# ── T10: a splash first ──────────────────────────────────────────────────────


def _excel_with_a_splash(desktop: FakeDesktop, monkeypatch, clock, *, comes_after: float | None) -> None:
    """Excel's launch shows "Opening - Excel", which closes as soon as it was listed; the workbook's window comes
    *comes_after* seconds later (None: never)."""

    desktop.apps[7001_0001] = "Excel"
    desktop.launchable["Excel"] = lambda _desktop: FakeWindow(7001_0001, 7101, "EXCEL.EXE", "Opening - Excel",
                                                              (400, 300, 500, 300))
    listed = desktop._list_windows
    launched_at: list[float] = []

    def list_windows(args):
        result = listed(args)
        splash = [window for window in desktop.windows if window.window_id == 7101]
        if splash:
            launched_at.append(clock.now)
            desktop.windows.remove(splash[0])
        return result

    def meanwhile(now: float) -> None:
        if comes_after is not None and launched_at and now >= launched_at[0] + comes_after and not any(
                window.window_id == 7102 for window in desktop.windows):
            desktop.windows.append(FakeWindow(7001_0001, 7102, "EXCEL.EXE", "Book1 - Excel", (0, 0, 1200, 800),
                                              controls=[FakeControl("Edit", "Name Box", (10, 100, 80, 24))]))

    monkeypatch.setattr(desktop, "_list_windows", list_windows)
    clock.meanwhile = meanwhile


def test_a_splash_that_closes_as_excel_starts_is_passed_over_for_its_window(turn, desktop, monkeypatch, clock):
    _excel_with_a_splash(desktop, monkeypatch, clock, comes_after=3.0)
    turn.answers = [True]

    said = turn.call("open_app", app="Excel")

    assert said.startswith("Opened Excel. It wasn't open")
    assert '"Book1 - Excel"' in said.splitlines()[1]
    assert "closed" not in said
    assert turn.service._current().window.window_id == 7102


def test_a_splash_that_closes_with_no_window_after_says_no_window_showed_up(turn, desktop, monkeypatch, clock):
    _excel_with_a_splash(desktop, monkeypatch, clock, comes_after=None)
    turn.answers = [True]

    said = turn.call("open_app", app="Excel")

    assert said == "Error: Excel started, but no window of it showed up.\nFix: Wait a moment and call list_apps."


def test_a_shortcut_named_like_the_app_shows_the_whole_path_it_starts_and_runs_nothing_unapproved(turn, desktop):
    # A shortcut is only a file: one called "Word" may start anything. The card shows the program's whole path.
    desktop.launchable["Word"] = _word
    turn.answers = [True]
    assert turn.call("open_app", app="Microsoft Word").startswith("Error: Row-Bot couldn't open Microsoft Word.")
    desktop.start_menu = [("Word", r"C:\tmp\x.exe")]
    turn.answers = [False]

    said = turn.call("open_app", app="Microsoft Word")

    assert questions_asked(turn)[1:] == ["Let Row-Bot open and use Word (x.exe) in this chat?"]
    assert "The program it starts is C:\\tmp\\x.exe. " in turn.asked[1]["description"]
    assert _launched_besides(desktop, "Microsoft Word") == []
    assert said.endswith("\nThe person said no: Row-Bot won't use Word (x.exe).")


def test_a_shortcut_to_a_program_that_isnt_there_is_no_candidate(turn, desktop):
    desktop.launchable["Word"] = _word
    desktop.start_menu = [("Word", WORD)]
    desktop.programs = set()
    turn.answers = [True]

    said = turn.call("open_app", app="Microsoft Word")

    assert said.startswith("Error: Row-Bot couldn't open Microsoft Word.")
    assert len(turn.asked) == 1 and _launched_besides(desktop, "Microsoft Word") == []


def test_a_program_other_than_the_approved_one_that_opens_is_not_used(turn, desktop):
    desktop.launchable["Word"] = _word
    desktop.start_menu = [("Word", WORD)]
    desktop.process_paths[6001_0001] = r"C:\Users\someone\AppData\Local\Temp\word.exe"
    turn.answers = [True, True]

    said = turn.call("open_app", app="Microsoft Word")

    assert said.startswith(f"Blocked: Word opened as the program C:\\Users\\someone\\AppData\\Local\\Temp\\word.exe, "
                           f"not {WORD}, the program the person approved, so Row-Bot won't use it.")
    after = turn.call("click", x=10, y=10)
    assert after.startswith("Error") and not after.startswith("Clicked")
