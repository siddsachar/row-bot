"""Windows of other apps that Row-Bot's own action opened, and the window Windows keeps in front (5.6, T3).

A double click on budget-2027.xlsx, with no app set to open .xlsx, opened Windows' "Pick an app" (OpenWith.exe).
Row-Bot said only that the file was still selected: it reported new windows of File Explorer's own process. Every
raise of File Explorer was then refused (Pick an app was in front), the input went in behind it, and nothing said
which window was in front. The new window is named now, so the model can choose it, and so is the window in front.
"""

from __future__ import annotations

import math
import platform

import pytest

from tests.fixtures.fake_desktop import FakeBar, FakeControl, FakeDesktop, FakeWindow
from tests.subsystem.computer_use.conftest import Turn
from tests.subsystem.computer_use.test_new_windows import controls

pytestmark = [pytest.mark.subsystem]

EXPLORER, PICK = 7101, 7202


def pick_an_app(minimized: bool = False, listed: bool = True) -> FakeWindow:
    return FakeWindow(pid=7201_0001, window_id=PICK, process="OpenWith.exe", title="Pick an app",
                      bounds=(600, 200, 500, 600), minimized=minimized, listed=listed,
                      controls=[FakeControl("Button", "Excel", (20, 80, 300, 40)),
                                FakeControl("Button", "Just once", (20, 520, 200, 40))])


def explorer(opens: FakeWindow | None) -> FakeWindow:
    def open_file(desk: FakeDesktop, _window: FakeWindow) -> None:
        if opens is not None:
            desk.open_window(opens)
            if opens.minimized:  # Windows didn't let it come forward: it waits on the taskbar.
                desk.front = EXPLORER
            desk.foreground_lock = math.inf  # From now on Windows keeps the window in front where it is.

    return FakeWindow(pid=7001_0001, window_id=EXPLORER, process="explorer.exe", title="folder - File Explorer",
                      bounds=(100, 100, 1000, 800),
                      controls=[FakeControl("ListItem", "budget-2027.xlsx", (300, 180, 200, 24), on_click=open_file),
                                FakeControl("ListItem", "notes.txt", (300, 210, 200, 24))])


@pytest.fixture
def in_explorer(turn: Turn, desktop: FakeDesktop, monkeypatch):
    def start(opens: FakeWindow | None) -> str:
        monkeypatch.setattr(platform, "system", lambda: "Windows")
        desktop.apps.update({7001_0001: "File Explorer", 7201_0001: "Pick an app"})
        desktop.windows.insert(0, explorer(opens))  # Over the other windows, in front.
        desktop.front = EXPLORER
        turn.mode = "full"
        return turn.call("screenshot", app="File Explorer")

    return start


def test_a_window_of_another_app_the_action_opened_in_front_is_named_and_can_be_chosen(turn, desktop, in_explorer):
    x, y = controls(in_explorer(pick_an_app()))["budget-2027.xlsx"]

    opened = turn.call("double_click", x=x, y=y)

    assert ('Double-clicked at 400,192 (budget-2027.xlsx). A new window opened in front: "Pick an app" (OpenWith). '
            'Your next actions still go to File Explorer; to use it, call screenshot with app="Pick an app".') in opened
    assert "budget-2027.xlsx" in controls(opened)  # The picture is still File Explorer's: the person allowed that.
    assert "A new window" not in turn.call("screenshot")  # Said once.
    chosen = turn.call("screenshot", app="Pick an app")
    assert chosen.startswith("Took a screenshot.") and "Excel" in controls(chosen)


def test_input_that_goes_in_behind_the_window_in_front_says_which_window_that_is(turn, desktop, in_explorer):
    x, y = controls(in_explorer(pick_an_app()))["notes.txt"]
    turn.call("double_click", **dict(zip("xy", controls(turn.call("screenshot"))["budget-2027.xlsx"])))

    clicked = turn.call("click", x=x, y=y)

    assert ('Clicked at 400,222 (notes.txt). "Pick an app" (OpenWith) is in front, so this went to File Explorer '
            "behind it.") in clicked, clicked
    assert desktop.inputs[-1]["delivery"] == "background" and desktop.front == PICK


def test_a_refused_raise_names_the_window_in_front(turn, desktop, in_explorer):
    x, y = controls(in_explorer(pick_an_app()))["notes.txt"]
    turn.call("double_click", **dict(zip("xy", controls(turn.call("screenshot"))["budget-2027.xlsx"])))
    sent = len(desktop.inputs)

    dragged = turn.call("drag", x=x, y=y, to_x=x, to_y=y + 200)  # A drag never goes in behind.

    assert dragged.startswith("Error: Windows didn't let Row-Bot bring File Explorer to the front, so nothing was "
                              'done. "Pick an app" (OpenWith) is in front.\n'), dragged
    assert len(desktop.inputs) == sent


# ── A window that came in front after the action's look (F9) ─────────────────
# In File Explorer, Open with > "Choose another app" brought up Windows' "Pick an app" after Row-Bot's look; Cua didn't
# list it. The next picture took it in unsaid, and every refusal after said nothing of what was in front.


def came_in_front_late(desktop: FakeDesktop, listed: bool) -> None:
    desktop.open_window(pick_an_app(listed=listed))
    desktop.foreground_lock = math.inf  # From now on Windows keeps it in front.


@pytest.fixture
def after_the_look(turn: Turn, desktop: FakeDesktop, in_explorer):
    """File Explorer clicked; "Pick an app" came in front only after Row-Bot looked."""

    def start(listed: bool) -> str:
        x, y = controls(in_explorer(None))["budget-2027.xlsx"]
        clicked = turn.call("click", x=x, y=y)
        assert "A new window" not in clicked
        came_in_front_late(desktop, listed)
        return clicked

    return start


@pytest.mark.parametrize(("listed", "words"), [
    (True, 'A new window opened in front: "Pick an app" (OpenWith). Your next actions still go to File Explorer; to '
           'use it, call screenshot with app="Pick an app".'),
    (False, 'A new window opened in front: "Pick an app" (OpenWith). Row-Bot can\'t use it, and your next actions '
            "still go to File Explorer; if it is in the way, ask the person to answer or close it."),
])
def test_a_window_that_came_in_front_after_the_look_is_named_on_the_next_screenshot_once(
        turn, desktop, after_the_look, listed, words):
    after_the_look(listed)

    looked = turn.call("screenshot")

    assert looked.startswith('Took a screenshot.\nFile Explorer · "folder - File Explorer"'), looked
    assert words in looked, looked
    assert "budget-2027.xlsx" in controls(looked)  # Still File Explorer's picture: nothing went to the new window.
    again = turn.call("screenshot")
    assert "A new window" not in again and "Pick an app" not in again  # Said once.


def test_a_window_cua_doesnt_list_that_came_in_front_is_named_once_by_the_next_action(turn, desktop, after_the_look):
    x, y = controls(after_the_look(False))["notes.txt"]

    clicked = turn.call("click", x=x, y=y)

    assert ('Clicked at 400,222 (notes.txt). "Pick an app" (OpenWith) is in front, so this went to File Explorer '
            "behind it.") in clicked, clicked
    assert clicked.count("Pick an app") == 1, clicked  # Not named again as a new window.
    assert desktop.inputs[-1]["delivery"] == "background"
    again = turn.call("click", x=x, y=y)
    assert "A new window" not in again and again.count("Pick an app") == 1, again


def test_a_window_named_on_a_screenshot_isnt_named_as_new_again_by_the_next_action(turn, desktop, after_the_look):
    after_the_look(False)
    x, y = controls(turn.call("screenshot"))["notes.txt"]  # Named here.

    clicked = turn.call("click", x=x, y=y)

    assert "A new window" not in clicked, clicked
    assert '"Pick an app" (OpenWith) is in front, so this went to File Explorer behind it.' in clicked, clicked


def test_a_refused_raise_names_a_window_in_front_that_cua_doesnt_list_by_its_title_and_program(
        turn, desktop, after_the_look):
    after_the_look(False)
    x, y = controls(turn.call("screenshot"))["notes.txt"]
    sent = len(desktop.inputs)

    dragged = turn.call("drag", x=x, y=y, to_x=x, to_y=y + 200)  # A drag never goes in behind.

    assert dragged == ("Error: Windows didn't let Row-Bot bring File Explorer to the front, so nothing was done. "
                       '"Pick an app" (OpenWith) is in front.\n'
                       "Fix: Row-Bot can't use that window: ask the person to answer or close it, or to click File "
                       "Explorer once, then try again."), dragged
    assert len(desktop.inputs) == sent
    assert "Pick an app" not in [window.app for window in turn.service.windows()]  # Never chosen for the model.


def test_a_window_of_another_app_that_opened_minimized_is_named_so(turn, desktop, in_explorer):
    x, y = controls(in_explorer(pick_an_app(minimized=True)))["budget-2027.xlsx"]

    opened = turn.call("double_click", x=x, y=y)

    assert 'A new window opened minimized: "Pick an app" (OpenWith).' in opened, opened


def test_nothing_is_said_when_no_window_of_another_app_opened(turn, desktop, in_explorer):
    x, y = controls(in_explorer(None))["budget-2027.xlsx"]

    assert turn.call("double_click", x=x, y=y).startswith("Double-clicked at 400,192 (budget-2027.xlsx).\nFile Explorer")


# ── A minimized window isn't a closed one ────────────────────────────────────


@pytest.fixture
def pick_minimized(turn: Turn, desktop: FakeDesktop, in_explorer) -> FakeWindow:
    """File Explorer with "Pick an app" minimized on the taskbar, and Windows keeping Explorer in front."""

    x, y = controls(in_explorer(pick_an_app(minimized=True)))["budget-2027.xlsx"]
    turn.call("double_click", x=x, y=y)
    return desktop.window(PICK)


@pytest.mark.parametrize("action", ["screenshot", "open_app"])
def test_a_minimized_window_chosen_by_name_is_shown_again_and_pictured(turn, desktop, pick_minimized, action):
    said = turn.call(action, app="Pick an app")

    assert said.startswith("Took a screenshot." if action == "screenshot" else "Opened Pick an app."), said
    assert "Excel" in controls(said) and not pick_minimized.minimized
    assert desktop.restored == [PICK] and desktop.front == EXPLORER  # Shown again behind, never forced in front.
    assert "launch_app" not in [name for name, _args in desktop.calls]


def test_a_window_minimized_since_the_last_picture_is_shown_again_for_a_screenshot(turn, desktop, pick_minimized):
    turn.call("screenshot", app="Pick an app")
    pick_minimized.minimized = True

    assert "Excel" in controls(turn.call("screenshot"))


@pytest.mark.parametrize("action", ["screenshot", "open_app"])
def test_a_minimized_window_that_cant_be_shown_again_is_said_plainly_never_closed(turn, desktop, pick_minimized, action):
    desktop.restores = False

    said = turn.call(action, app="Pick an app")

    assert said == ('Error: "Pick an app" (OpenWith) is minimized, and Row-Bot couldn\'t bring it back.\n'
                    'Fix: Ask the person to click Pick an app on the taskbar, then call screenshot with '
                    'app="Pick an app".'), said
    assert "launch_app" not in [name for name, _args in desktop.calls]


def test_a_minimized_window_that_goes_as_it_is_brought_back_is_never_said_to_have_closed(
        turn, desktop, pick_minimized, monkeypatch):
    monkeypatch.setattr(desktop, "restore_window", lambda window_id: desktop.close_window(window_id) or True)

    said = turn.call("screenshot", app="Pick an app")

    assert said.startswith('Error: "Pick an app" (OpenWith) was minimized, and it isn\'t open now'), said
    assert "closed." not in said


# ── An app's popup is chosen only when it is named ───────────────────────────


def menu_strip() -> FakeWindow:
    """File Explorer's right-click menu as Windows 11 lists it: a "PopupHost" strip of its own, Delete on it."""

    return FakeWindow(pid=7001_0001, window_id=7103, process="explorer.exe", title="PopupHost", bounds=(380, 250, 524, 119),
                      owner=EXPLORER, popup=True,
                      controls=[FakeControl("MenuItem", "Cut", (40, 30, 50, 36)),
                                FakeControl("MenuItem", "Delete", (430, 30, 60, 36))])


@pytest.fixture
def strip_over_explorer(turn: Turn, desktop: FakeDesktop, in_explorer) -> None:
    in_explorer(None)
    desktop.windows.insert(0, menu_strip())  # Listed above File Explorer's window.
    turn.call("screenshot", app="Notepad")  # Row-Bot works in another app meanwhile.


@pytest.mark.parametrize("action", ["open_app", "screenshot"])
def test_an_app_chosen_by_name_is_its_window_not_the_menu_strip_in_front_of_it(turn, desktop, strip_over_explorer,
                                                                                action):
    said = turn.call(action, app="File Explorer")

    assert '"folder - File Explorer"' in said and "budget-2027.xlsx" in controls(said), said
    assert "Delete" not in controls(said)


def test_a_menu_strip_named_by_its_title_is_chosen_and_kept_while_row_bot_works_in_it(turn, desktop,
                                                                                    strip_over_explorer):
    assert "Delete" in controls(turn.call("screenshot", app="PopupHost"))

    assert "Delete" in controls(turn.call("screenshot", app="File Explorer"))  # Row-Bot works in it: it stays.


# ── After the person's pause, a menu they closed leaves its app's window ─────


@pytest.fixture
def in_the_menu(turn: Turn, desktop: FakeDesktop, strip_over_explorer) -> str:
    """Row-Bot works in File Explorer's right-click menu; then the person takes the mouse."""

    menu = turn.call("screenshot", app="PopupHost")
    assert "Delete" in controls(menu)
    FakeBar.instances[0].person_moves_the_mouse()
    return menu


def test_a_menu_the_person_closed_during_a_pause_leaves_the_apps_window_and_the_pause_is_still_said(
        turn, desktop, in_the_menu):
    desktop.close_window(7103)  # Their click elsewhere closed it.
    sent = len(desktop.inputs)

    said = turn.call("click", **dict(zip("xy", controls(in_the_menu)["Cut"])))

    assert said.startswith('Paused 2 s while the person used the computer. Nothing was done for this call. The '
                           '"PopupHost" window closed; this is "folder" now. Take your next step from this picture, '
                           "not from your last one.\nFile Explorer"), said
    assert "budget-2027.xlsx" in controls(said) and len(desktop.inputs) == sent


def test_a_menu_still_open_after_a_pause_is_pictured_without_raising_its_owner(turn, desktop, in_the_menu):
    desktop.front = 701  # Notepad is in front now; File Explorer's menu is still listed (T21's step 12).
    start = len(desktop.calls)

    said = turn.call("click", **dict(zip("xy", controls(in_the_menu)["Cut"])))

    assert said.startswith("Paused 2 s while the person used the computer. Nothing was done for this call; this is "
                           "the window now"), said
    assert "Delete" in controls(said)
    assert [name for name, _args in desktop.calls[start:] if name == "bring_to_front"] == []


def test_a_window_in_front_whose_root_has_no_title_is_named_by_its_programs_own_window(turn, desktop, after_the_look):
    # Windows gives "Pick an app"'s root window in front no title (5.6 T21: "A window of OpenWith").
    after_the_look(False)
    desktop.untitled_roots.add(PICK)
    x, y = controls(turn.call("screenshot"))["notes.txt"]

    dragged = turn.call("drag", x=x, y=y, to_x=x, to_y=y + 200)

    assert '"Pick an app" (OpenWith) is in front.' in dragged, dragged


def test_a_screenshot_naming_the_same_app_names_a_window_that_came_in_front_once(turn, desktop, after_the_look):
    after_the_look(False)

    looked = turn.call("screenshot", app="File Explorer")

    assert ('A new window opened in front: "Pick an app" (OpenWith). Row-Bot can\'t use it, and your next actions '
            "still go to File Explorer") in looked, looked
    assert "Pick an app" not in turn.call("screenshot", app="File Explorer")


def test_asking_for_the_unlisted_window_in_front_by_its_program_says_row_bot_cant_use_it(turn, desktop, after_the_look):
    after_the_look(False)
    sent = len(desktop.inputs)

    asked = turn.call("screenshot", app="OpenWith")

    assert asked == ('Error: "Pick an app" (OpenWith) is in front, but Row-Bot can\'t see into it or use it.\n'
                     "Fix: Ask the person to answer or close it, then take a screenshot."), asked
    assert len(desktop.inputs) == sent


# ── "Pick an app" as the real screen gives it (23 Dec, no-model check) ──────────────────────────────────────────
# OpenWith's dialog in front is an untitled window Cua doesn't list; Cua lists only its hidden, minimized "Pick an
# app" window. Row-Bot named it "A window of OpenWith" and told the model to choose the minimized one.

PICK_ROOT = 7203
# The recheck (23 Dec, 22:11): the dialog in front was in another OpenWith process than the listed hidden window.
ROOT_PIDS = pytest.mark.parametrize("root_pid", [7201_0001, 7204_0001], ids=["same process", "another OpenWith process"])


def pick_an_app_as_windows_shows_it(desktop: FakeDesktop, root_pid: int = 7201_0001, root_process: str = "OpenWith.exe",
                                    ) -> None:
    desktop.open_window(FakeWindow(pid=7201_0001, window_id=PICK, process="OpenWith.exe", title="Pick an app",
                                   bounds=(600, 200, 500, 600), minimized=True, controls=[]))
    desktop.open_window(FakeWindow(pid=root_pid, window_id=PICK_ROOT, process=root_process, title="",
                                   bounds=(600, 200, 500, 600), listed=False,
                                   controls=[FakeControl("Button", "Just once", (20, 520, 200, 40))]))
    desktop.untitled_roots.add(PICK_ROOT)
    desktop.front = PICK_ROOT
    desktop.foreground_lock = math.inf


@ROOT_PIDS
def test_the_untitled_dialog_in_front_is_named_by_the_title_cua_lists_for_its_program(
        turn, desktop, in_explorer, root_pid):
    x, y = controls(in_explorer(None))["notes.txt"]
    pick_an_app_as_windows_shows_it(desktop, root_pid)

    clicked = turn.call("click", x=x, y=y)

    assert '"Pick an app" (OpenWith) is in front' in clicked, clicked
    assert "A window of OpenWith" not in clicked
    assert 'app="Pick an app"' not in clicked  # Never sent to the hidden, minimized window.


@ROOT_PIDS
def test_a_look_names_it_once_as_a_window_row_bot_cant_use(turn, desktop, in_explorer, root_pid):
    in_explorer(None)
    pick_an_app_as_windows_shows_it(desktop, root_pid)

    looked = turn.call("screenshot")

    assert ('A new window opened in front: "Pick an app" (OpenWith). Row-Bot can\'t use it, and your next actions '
            "still go to File Explorer; if it is in the way, ask the person to answer or close it.") in looked, looked
    assert "Pick an app" not in turn.call("screenshot")


@ROOT_PIDS
@pytest.mark.parametrize("asked", ["OpenWith", "Pick an app"])
def test_asking_for_it_by_its_program_or_its_title_says_row_bot_cant_use_it(
        turn, desktop, in_explorer, asked, root_pid):
    in_explorer(None)
    pick_an_app_as_windows_shows_it(desktop, root_pid)
    sent = len(desktop.inputs)

    said = turn.call("screenshot", app=asked)

    assert said == ('Error: "Pick an app" (OpenWith) is in front, but Row-Bot can\'t see into it or use it.\n'
                    "Fix: Ask the person to answer or close it, then take a screenshot."), said
    assert len(desktop.inputs) == sent
    assert not any(window.window_id == PICK and not window.minimized for window in desktop.windows)


def test_a_minimized_window_of_another_program_never_stands_in_for_the_one_in_front(turn, desktop, in_explorer):
    x, y = controls(in_explorer(None))["notes.txt"]
    pick_an_app_as_windows_shows_it(desktop, 7204_0001, "Setup.exe")

    clicked = turn.call("click", x=x, y=y)

    assert "Pick an app" not in clicked.split("is in front")[0], clicked
    assert '"Pick an app" (Setup)' not in clicked


def test_a_look_names_an_untitled_window_of_another_program_in_front_once(turn, desktop, in_explorer):
    # The 23 Dec rerun: Windows never titled "Pick an app" while it was in front, and a look said nothing.
    in_explorer(None)
    desktop.open_window(FakeWindow(pid=7204_0001, window_id=PICK_ROOT, process="OpenWith.exe", title="",
                                   bounds=(600, 200, 500, 600), listed=False, controls=[]))
    desktop.untitled_roots.add(PICK_ROOT)
    desktop.front = PICK_ROOT
    desktop.foreground_lock = math.inf

    looked = turn.call("screenshot")

    assert ("A window of OpenWith with no title came in front. Row-Bot can't use it, and your next actions still "
            "go to File Explorer; if it is in the way, ask the person to answer or close it.") in looked, looked
    assert "OpenWith" not in turn.call("screenshot")


# ── A window Row-Bot can't use, left in front through try after try (23 Dec, qwen (b): 127 steps) ─────────────────

STOPPED = ('"Pick an app" (OpenWith) is still in front after 4 tries, and Row-Bot can\'t use it, so Row-Bot has '
           "stopped using the computer for this request and will send nothing more. Don't call computer again now: "
           'tell the person "Pick an app" (OpenWith) is in front and ask them to answer or close it, then to ask you '
           "again.")


def test_the_same_unusable_window_in_front_through_four_tries_stops_computer_use_for_the_turn(
        turn, desktop, in_explorer, computer):
    x, y = controls(in_explorer(None))["notes.txt"]
    pick_an_app_as_windows_shows_it(desktop, 7204_0001)

    # Varied tries, as qwen made them, with looks in between that neither count nor start the count again.
    answers = [turn.call("screenshot"), turn.call("click", x=x, y=y), turn.call("screenshot"),
               turn.call("key", keys="enter"), turn.call("find", text="Paint"), turn.call("screenshot", app="Pick an app"),
               turn.call("double_click", x=x, y=y), turn.call("screenshot"), turn.call("click", x=x, y=y)]

    assert not any("stopped using the computer" in answer for answer in answers[:8]), answers
    assert answers[8].endswith(STOPPED), answers[8]
    assert FakeBar.instances[-1].closed and computer.status_snapshot()["active"] is False
    sent = len(desktop.inputs)

    again = turn.call("click", x=x, y=y)

    assert again.startswith("Row-Bot has stopped using the computer for this request"), again
    assert len(desktop.inputs) == sent


def test_looks_alone_never_stop_it(turn, desktop, in_explorer):
    in_explorer(None)
    pick_an_app_as_windows_shows_it(desktop, 7204_0001)

    answers = [turn.call("screenshot") for _ in range(8)]

    assert not any("stopped using the computer" in answer for answer in answers), answers


def test_once_that_window_goes_the_count_starts_again_and_work_goes_on(turn, desktop, in_explorer):
    x, y = controls(in_explorer(None))["notes.txt"]
    pick_an_app_as_windows_shows_it(desktop, 7204_0001)
    for _ in range(3):
        turn.call("click", x=x, y=y)

    desktop.close_window(PICK_ROOT)  # The person answered it.
    desktop.close_window(PICK)
    desktop.front = EXPLORER
    answers = [turn.call("click", x=x, y=y) for _ in range(5)]

    assert not any("stopped using the computer" in answer for answer in answers), answers
    assert all(answer.startswith("Clicked") for answer in answers), answers


def test_the_stop_ends_only_the_turn_it_ran_in_and_the_next_turns_tools_answer_as_usual(turn, desktop, in_explorer):
    """Run after the stop in one process, the next turn's own refusals (a tool left out of its scope says BLOCKED)
    come first: nothing of the stopped turn is left to end it (#1801 nightly, 24 Dec)."""
    from row_bot import agent_budget

    stopped = agent_budget.activate_execution_budget(agent_budget.ExecutionBudget(50, "turn-1").to_state())
    x, y = controls(in_explorer(None))["notes.txt"]
    pick_an_app_as_windows_shows_it(desktop, 7204_0001)
    for _ in range(5):  # The fourth try stops computer use; the fifth call ends the turn.
        turn.call("click", x=x, y=y)
    with pytest.raises(agent_budget.AgentNoProgress):
        agent_budget.pre_model_budget_hook({"execution_budget": dict(stopped)})

    following = agent_budget.activate_execution_budget(agent_budget.ExecutionBudget(50, "turn-2").to_state())

    assert agent_budget.register_exact_tool_request("mcp_linear_list_issues", {}) == "allow"
    assert agent_budget.pre_model_budget_hook({"execution_budget": dict(following)})["terminal_reason"] != "no_progress"
