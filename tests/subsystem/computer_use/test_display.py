"""What Windows itself says about a window, asked of a real one that is never shown."""

from __future__ import annotations

import os
import sys
import threading

import pytest

from row_bot.computer_use import display

pytestmark = pytest.mark.platform


def test_a_mac_whose_private_window_call_is_missing_goes_on_to_activating_the_app_and_says_so_once(monkeypatch, caplog):
    """_AXUIElementCreateWithRemoteToken is private: a macOS without it, or a failing call, is never a crash."""

    def missing(_pid: int, _window_id: int):
        raise AttributeError("dlsym(RTLD_DEFAULT, _AXUIElementCreateWithRemoteToken): symbol not found")

    monkeypatch.setattr(display.sys, "platform", "darwin")
    monkeypatch.setattr(display, "_mac_window", missing)
    monkeypatch.setattr(display, "_raise_failed_said", False)
    with caplog.at_level("INFO", logger=display.logger.name):
        assert display.raise_window(3001, 701) is False
        assert display.raise_window(3001, 701) is False
    said = [record for record in caplog.records if "activating its app instead" in record.getMessage()]
    assert len(said) == 1 and said[0].levelname == "INFO" and "symbol not found" in said[0].getMessage()


def test_row_bots_own_picture_that_takes_too_long_is_none(monkeypatch, caplog):
    """A copy of the screen that doesn't finish in time (a desktop too busy to answer) gives no picture."""

    from contextlib import nullcontext

    release = threading.Event()
    monkeypatch.setattr(display.sys, "platform", "win32")
    monkeypatch.setattr(display, "_physical", nullcontext)
    monkeypatch.setattr(display, "_shown", lambda _window_id: True)
    monkeypatch.setattr(display, "picture_of_its_own", lambda *_args: release.wait(10) and None)
    monkeypatch.setattr(display, "OWN_PICTURE_SECONDS", 0.01)
    monkeypatch.setattr(display, "LAYERS_SECONDS", 0.01)
    try:
        with caplog.at_level("INFO", logger=display.logger.name):
            assert display.own_picture(5105, 5001) is None
    finally:
        release.set()
    assert any("took too long" in record.getMessage() for record in caplog.records)


def test_only_row_bots_own_processes_are_row_bots(monkeypatch):
    """This process is Row-Bot's; the process that started it only when Row-Bot's launcher did (it says so)."""

    import os

    monkeypatch.delenv("ROW_BOT_NATIVE", raising=False)
    assert display.row_bot_process(os.getpid())
    assert not display.row_bot_process(os.getppid())

    monkeypatch.setenv("ROW_BOT_NATIVE", "1")
    assert display.row_bot_process(os.getppid())


def test_row_bots_own_picture_is_never_taken_off_windows(monkeypatch):
    monkeypatch.setattr(display.sys, "platform", "darwin")
    monkeypatch.setattr(display, "picture_of_its_own", lambda *_args: pytest.fail("no picture off Windows"))

    assert display.own_picture(5105, 5001) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_a_window_answers_only_while_its_app_takes_messages():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    user32.CreateWindowExW.restype = wintypes.HWND
    made, ready, stop_work, quit_app = [], threading.Event(), threading.Event(), threading.Event()

    def app() -> None:
        made.append(user32.CreateWindowExW(0, "STATIC", "Row-Bot test", 0, 0, 0, 10, 10, None, None, None, None))
        ready.set()
        stop_work.wait(10)  # Busy: messages wait.
        message = wintypes.MSG()
        while not quit_app.wait(0.005):
            while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                user32.DispatchMessageW(ctypes.byref(message))
        user32.DestroyWindow(wintypes.HWND(made[0]))

    thread = threading.Thread(target=app, daemon=True)
    thread.start()
    try:
        assert ready.wait(10) and made[0]
        assert not display.answers(made[0], 50)
        stop_work.set()
        assert display.answers(made[0], 5000)
    finally:
        stop_work.set()
        quit_app.set()
        thread.join(10)
    assert display.answers(made[0])  # A window that is gone isn't a busy one: the read says so itself.


def test_where_nobody_can_say_an_app_answers():
    assert display.answers(0)


def test_how_long_the_desktop_has_had_no_input_is_said_on_windows_only(monkeypatch):
    if sys.platform == "win32":
        idle = display.idle_seconds()
        assert idle is not None and 0 <= idle < 49.8 * 24 * 3600  # GetLastInputInfo's tick count wraps after 49.7 days.
    monkeypatch.setattr(display.sys, "platform", "darwin")
    assert display.idle_seconds() is None


@pytest.mark.parametrize(("class_name", "style", "ex_style", "kind"), [
    ("REListBox20W", 0x54808041, 0x88, "list"),  # Office's dropdown list (Excel's Sort dialog, 23 Dec).
    ("ComboLBox", 0x84A00101, 0x88, "list"),  # Windows' own combo box list.
    ("MsoCommandBar", 0x96000000, 0x0, "popup"),  # Word's floating Apply Styles pane: no title bar.
    ("#32768", 0x84800000, 0x181, "popup"),  # A menu.
    ("NUIDialog", 0x94CC0000, 0x501, ""),  # A dialog with a title bar.
    ("XLMAIN", 0x1ECF0000, 0x110, ""),
])
def test_a_dropdowns_list_is_told_by_its_class_and_any_other_popup_only_as_maybe_one(class_name, style, ex_style,
                                                                                     kind):
    assert display.dropdown_kind(class_name, style, ex_style) == kind


@pytest.mark.parametrize(("class_name", "kind"), [
    ("SysListView32", "list"),
    ("SysTreeView32", "list"),
    ("ListBox", "list"),
    ("DirectUIHWND", "maybe"),  # File Explorer's file list (25 Dec), or a search box drawn without its own window.
    ("Edit", ""),  # Its rename box, a text box of its own.
    ("RichEditD2DPT", ""),  # Notepad.
    ("Chrome_RenderWidgetHostHWND", ""),
    ("", ""),
])
def test_a_list_that_takes_no_text_is_told_by_its_class(class_name, kind):
    assert display.list_class(class_name) == kind


def test_a_dropdowns_list_is_never_read_off_windows(monkeypatch):
    monkeypatch.setattr(display.sys, "platform", "darwin")

    assert display.list_items(1234) is None and display.dropdown_list_kind(1234) == ""
    assert display.list_kind(1234) == ""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_a_list_boxs_items_are_read_with_their_places_and_a_window_that_isnt_one_reads_as_none():
    """A real list box that is never shown, in a thread that takes messages as an app does."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32")
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                       wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.SendMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
    made, ready, quit_app = [], threading.Event(), threading.Event()

    def app() -> None:
        made.append(user32.CreateWindowExW(0x88, "LISTBOX", "", 0x80000000 | 0x8041, 300, 200, 135, 60, None, None,
                                           None, None))
        made.append(user32.CreateWindowExW(0, "STATIC", "Row-Bot test", 0, 0, 0, 10, 10, None, None, None, None))
        for word in ("Item", "Region", "Units", "Year"):
            user32.SendMessageW(made[0], 0x0180, 0, ctypes.cast(ctypes.c_wchar_p(word), ctypes.c_void_p))
        ready.set()
        message = wintypes.MSG()
        while not quit_app.wait(0.005):
            while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                user32.DispatchMessageW(ctypes.byref(message))
        for window in made:
            user32.DestroyWindow(window)

    thread = threading.Thread(target=app, daemon=True)
    thread.start()
    try:
        assert ready.wait(10) and all(made)
        items = display.list_items(made[0])
        assert items is not None and [text for text, _rect in items][:3] == ["Item", "Region", "Units"]
        tops = [rect[1] for _text, rect in items]
        assert tops == sorted(tops) and all(rect[2] > rect[0] and rect[3] > rect[1] for _text, rect in items)
        assert display.dropdown_list_kind(made[0]) == "list"
        assert display.list_items(made[1]) is None  # Not a list box: it holds no items.
    finally:
        quit_app.set()
        thread.join(10)


# ── The Start menu's shortcuts (open_app's installed names, 5.6 T8) ─────────

_LNK_HEADER = b"\x4c\x00\x00\x00\x01\x14\x02\x00\x00\x00\x00\x00\xc0\x00\x00\x00\x00\x00\x00\x46"


def _shortcut(target: str = "", *, wide: bool = True, relative: str = "") -> bytes:
    """A Windows shortcut as [MS-SHLLINK] lays it out: its target in its LinkInfo (Unicode or the code page), and
    a relative path in its StringData."""

    import struct

    flags = 0x80 | (0x2 if target else 0) | (0x8 if relative else 0)
    data = _LNK_HEADER + struct.pack("<I", flags) + b"\0" * (0x4C - 24)
    if target:
        header = 0x24 if wide else 0x1C
        volume = struct.pack("<IIII", 0x10, 3, 0, 0x10)
        ansi = (b"" if wide else target.encode("ascii")) + b"\0"
        suffix = b"\0"
        unicode = target.encode("utf-16-le") + b"\0\0" if wide else b""
        local = header + len(volume)
        offsets = [header, local, 0, local + len(ansi)]
        if wide:
            offsets += [local + len(ansi) + len(suffix), local + len(ansi) + len(suffix) + len(unicode)]
        body = volume + ansi + suffix + unicode + (b"\0\0" if wide else b"")
        size = header + len(body)
        data += struct.pack("<III", size, header, 0x1) + struct.pack(f"<{len(offsets)}I", *offsets) + body
    if relative:
        data += struct.pack("<H", len(relative)) + relative.encode("utf-16-le")
    return data + b"\0\0\0\0"


WINWORD = r"C:\Program Files\Microsoft Office\root\Office16\WINWORD.EXE"


@pytest.mark.parametrize(("data", "target"), [
    (_shortcut(WINWORD), WINWORD),
    (_shortcut(r"C:\Tools\app.exe", wide=False), r"C:\Tools\app.exe"),
    (_shortcut(relative=r"..\..\Program Files\Tool\tool.exe"), r"..\..\Program Files\Tool\tool.exe"),
    (_shortcut(), ""),  # A shell item (File Explorer, Run): no path.
    (_shortcut(WINWORD)[:90], ""),  # Cut short.
    (b"[InternetShortcut]\r\nURL=https://example.com\r\n", ""),  # Not a shortcut.
], ids=["unicode", "code page", "relative", "shell item", "cut short", "not a shortcut"])
def test_a_shortcut_says_the_path_it_starts_and_a_bad_one_says_nothing(data, target):
    assert display.shortcut_target(data) == target


def test_the_start_menu_apps_are_everyones_and_the_persons_shortcuts_and_none_off_windows(monkeypatch, tmp_path):
    for variable, name, target in (("ProgramData", "Word", WINWORD), ("APPDATA", "Tool", r"C:\Tools\tool.exe")):
        folder = tmp_path / variable / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Some Folder"
        folder.mkdir(parents=True)
        (folder / f"{name}.lnk").write_bytes(_shortcut(target))
        (folder / "Broken.lnk").write_bytes(b"not a shortcut")
        (folder / "notes.txt").write_text("not one either")
        monkeypatch.setenv(variable, str(tmp_path / variable))
    monkeypatch.setattr(display.sys, "platform", "win32")

    assert sorted(display.start_menu_apps()) == [("Tool", r"C:\Tools\tool.exe"), ("Word", WINWORD)]

    monkeypatch.setattr(display.sys, "platform", "linux")
    assert display.start_menu_apps() == []


def test_a_programs_path_and_whether_a_program_file_exists(tmp_path):
    not_a_program = tmp_path / "notes.txt"
    not_a_program.write_text("x", encoding="utf-8")
    assert display.program_exists(str(not_a_program)) is False
    assert display.program_exists(str(tmp_path / "missing.exe")) is False
    assert display.process_path(0) == "" and display.process_path(-5) == ""
    if sys.platform == "win32":
        assert display.program_exists(sys.executable) is True
        own = display.process_path(os.getpid())  # A venv's python.exe may hand over to the base interpreter.
        assert own.casefold().endswith("python.exe") and display.program_exists(own)
    else:
        assert display.process_path(os.getpid()) == ""


def test_a_process_with_no_titled_window_has_no_title_to_give():
    assert display.titled_window_of(0) == "" and display.titled_window_of(-1) == ""
    if sys.platform != "win32":
        assert display.titled_window_of(os.getpid()) == ""
    else:  # This test process shows no window.
        assert isinstance(display.titled_window_of(os.getpid()), str)
