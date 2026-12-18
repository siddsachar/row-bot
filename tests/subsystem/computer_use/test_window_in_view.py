"""Where an app's window is now and what lies over it: teach mode's marks go when that changes."""

from __future__ import annotations

import os
import sys

import pytest

from row_bot.computer_use.display import InView, mac_window_in_view, window_in_view

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def test_on_a_mac_only_another_apps_window_in_front_and_over_the_place_covers_it():
    def window(number, pid, box, *, layer=0, owner="App"):
        return {"kCGWindowNumber": number, "kCGWindowOwnerPID": pid, "kCGWindowLayer": layer,
                "kCGWindowOwnerName": owner, "kCGWindowBounds": dict(zip(("X", "Y", "Width", "Height"), box))}

    textedit = window(7, 70, (100, 100, 800, 600), owner="TextEdit")
    mail = window(9, 90, (0, 0, 300, 300), owner="Mail")
    stage, sheet = window(3, 30, (0, 0, 1920, 1080), layer=3), window(8, 70, (150, 150, 300, 200))
    box, place = (100.0, 100.0, 800.0, 600.0), [(200.0, 200.0)]
    # Front to back, as macOS lists them: Buddy's stage (above every app) and the app's own sheet cover nothing.
    assert mac_window_in_view([stage, sheet, textedit, mail], 7, 70, place) == InView(box)
    assert mac_window_in_view([mail, textedit], 7, 70, place) == InView(box, "Mail")
    assert mac_window_in_view([mail, textedit], 7, 70, [(600.0, 500.0)]) == InView(box)
    # Closed, minimized or on another desktop: it isn't in the list.
    assert mac_window_in_view([mail], 7, 70, place) == InView(None)


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows about a real window")
def test_windows_says_where_a_window_is_until_it_is_minimized_or_closed():
    import ctypes

    tkinter = pytest.importorskip("tkinter")
    root = tkinter.Tk()
    try:
        root.overrideredirect(True)
        root.geometry("120x90+40+20000")  # Below every screen.
        root.update()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        view = window_in_view(hwnd, os.getpid(), [])
        assert view is not None and view.box is not None and view.covered_by is None
        root.geometry("120x90+90+20000")
        root.update()
        assert window_in_view(hwnd, os.getpid(), []).box[0] > view.box[0]
        root.withdraw()
        root.update()
        assert window_in_view(hwnd, os.getpid(), []) == InView(None)
    finally:
        root.destroy()
    assert window_in_view(hwnd, os.getpid(), []) == InView(None)
