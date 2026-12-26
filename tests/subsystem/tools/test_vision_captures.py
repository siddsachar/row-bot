"""What the vision tool may capture, and when it asks (B327).

A page in Row-Bot's own browser or a workspace file needs no capture. The person's screen or camera can show
anything, so capturing them needs approval every time and says what it captures: Ask asks, Auto's reviewer
approves only a capture the person clearly asked for (A0), Hands-off allows it, and Block refuses it.
"""

from __future__ import annotations

import io
import subprocess
import sys

from PIL import Image
import pytest

from row_bot.tools import approval_gate, browser_tool, vision_tool

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


class FakeVision:
    def __init__(self) -> None:
        self.captured: list[str] = []
        self.looked: list[bytes] = []
        self.analyzed: list[tuple[bytes, str]] = []

    def cannot_see(self) -> str:
        return ""

    def analyze_many(self, pictures: list[tuple[bytes, str]], question: str) -> str:
        self.looked.extend(data for data, _caption in pictures)
        return "saw the files"

    def look_at(self, image: bytes, question: str) -> str:
        self.looked.append(image)
        return "saw the file"

    def capture_and_analyze(self, question: str, source: str = "camera") -> str:
        self.captured.append(source)
        return f"saw the {source}"

    def analyze(self, image: bytes, question: str) -> str:
        self.analyzed.append((image, question))
        return "saw the page"


class FakeBrowser:
    def __init__(self, page: bytes | None) -> None:
        self.page = page

    def take_screenshot(self, thread_id: str) -> bytes | None:
        return self.page


@pytest.fixture
def setup(monkeypatch):
    vision = FakeVision()
    asked: list[dict] = []
    answer = {"value": True}
    mode = {"value": "approve"}
    monkeypatch.setattr(vision_tool, "_get_vision_service", lambda: vision)
    monkeypatch.setattr(approval_gate, "current_approval_mode", lambda: mode["value"])
    monkeypatch.setattr("langgraph.types.interrupt", lambda payload: asked.append(payload) or answer["value"])
    monkeypatch.setattr(browser_tool, "get_session_manager", lambda: FakeBrowser(b"page-png"))
    return vision, asked, answer, mode


def test_a_browser_page_is_looked_at_without_asking_or_capturing_the_desktop(setup) -> None:
    vision, asked, _answer, _mode = setup

    assert vision_tool._analyze_image("What's at the top?", source="browser") == "saw the page"

    assert asked == []
    assert vision.captured == []
    assert vision.analyzed == [(b"page-png", "This is the page open in Row-Bot's browser. What's at the top?")]


def test_no_open_page_says_so_instead_of_capturing_anything(setup, monkeypatch) -> None:
    vision, asked, _answer, _mode = setup
    monkeypatch.setattr(browser_tool, "get_session_manager", lambda: FakeBrowser(None))

    assert "No page is open in Row-Bot's browser" in vision_tool._analyze_image("Look", source="browser")
    assert asked == [] and vision.captured == []


@pytest.mark.parametrize("approval_mode", ["approve", "auto"])
@pytest.mark.parametrize(("source", "label"), [("screen", "Capture your whole screen?"),
                                               ("camera", "Take a picture with your camera?")])
def test_the_screen_and_camera_ask_every_time_unless_the_reviewer_approves(setup, monkeypatch, approval_mode, source,
                                                                           label) -> None:
    from row_bot.approval_review import ReviewVerdict

    vision, asked, _answer, mode = setup
    mode["value"] = approval_mode
    monkeypatch.setattr("row_bot.approval_review.review",
                        lambda *_a, **_k: ReviewVerdict("ask", "You didn't ask to be looked at."))

    result = vision_tool._analyze_image("What's showing?", source=source)

    assert [payload["label"] for payload in asked] == [label]
    assert ("every open window" if source == "screen" else "webcam") in asked[0]["description"]
    assert vision.captured == [source]
    assert result.endswith(f"saw the {source}")


def test_a_denied_capture_captures_nothing(setup) -> None:
    vision, asked, answer, _mode = setup
    answer["value"] = False

    assert "Capture cancelled by user." in vision_tool._analyze_image("What's showing?", source="screen")
    assert len(asked) == 1 and vision.captured == []


def test_block_refuses_a_capture_without_asking(setup) -> None:
    vision, asked, _answer, mode = setup
    mode["value"] = "block"

    assert vision_tool._analyze_image("What's showing?", source="camera").startswith("BLOCKED:")
    assert asked == [] and vision.captured == []


@pytest.fixture
def places(setup, tmp_path, monkeypatch):
    """The workspace, a folder elsewhere and Row-Bot's own, each with a picture ``photo.jpg``."""
    folders = {name: tmp_path / name for name in ("workspace", "elsewhere", "data")}
    for name, folder in folders.items():
        folder.mkdir()
        (folder / "photo.jpg").write_bytes(b"\xff\xd8\xff" + name.encode())
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(folders["data"]))
    monkeypatch.setattr("row_bot.data_paths.workspace_folder", lambda **_said: folders["workspace"])
    return folders


@pytest.mark.parametrize(("level", "asks", "reviews", "looks"), [
    ("approve", 1, 0, True), ("auto", 0, 1, True), ("allow_all", 0, 1, True), ("full", 0, 0, True),
    ("block", 0, 0, False)])
@pytest.mark.parametrize("way", ["file_path", "files"])
def test_a_picture_outside_the_workspace_follows_the_level(setup, places, monkeypatch, way, level, asks, reviews, looks):
    from row_bot.approval_review import ReviewVerdict

    vision, asked, _answer, mode = setup
    mode["value"] = level
    reviewed: list[object] = []
    monkeypatch.setattr("row_bot.approval_review.review",
                        lambda payload, **_said: reviewed.append(payload) or ReviewVerdict("approve", "fixture"))
    picture = str(places["elsewhere"] / "photo.jpg")

    result = vision_tool._analyze_image("Describe it", **{way: picture if way == "file_path" else [picture]})

    assert (len(asked), len(reviewed)) == (asks, reviews)
    assert vision.looked == ([b"\xff\xd8\xffelsewhere"] if looks else []), result
    assert all("elsewhere" in str(card) for card in (*asked, *reviewed))


def test_a_no_leaves_a_picture_outside_the_workspace_unread(setup, places) -> None:
    vision, asked, answer, _mode = setup
    answer["value"] = False

    vision_tool._analyze_image("Describe it", file_path=str(places["elsewhere"] / "photo.jpg"))

    assert len(asked) == 1 and vision.looked == []


@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_a_picture_in_private_data_is_never_read(setup, places, level) -> None:
    vision, asked, _answer, mode = setup
    mode["value"] = level

    result = vision_tool._analyze_image("Describe it", file_path=str(places["data"] / "photo.jpg"))

    assert "private data folder" in result and vision.looked == [] and asked == []


def _link(link, target) -> None:
    if sys.platform == "win32":  # A junction needs no special rights.
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.mark.parametrize("way", ["file_path", "files"])
def test_a_link_in_the_workspace_is_judged_by_where_it_leads(setup, places, way) -> None:
    vision, asked, _answer, _mode = setup
    (places["workspace"] / "shots").mkdir()
    (places["workspace"] / "shots" / "photo.jpg").write_bytes(b"\xff\xd8\xffshots")
    for name, target in (("in", places["workspace"] / "shots"), ("out", places["elsewhere"]), ("own", places["data"])):
        _link(places["workspace"] / name, target)

    def look(path: str) -> str:
        return vision_tool._analyze_image("Describe it", **{way: path if way == "file_path" else [path]})

    look("in/photo.jpg")
    assert vision.looked.pop() == b"\xff\xd8\xffshots" and asked == []
    look("out/photo.jpg")
    assert vision.looked.pop() == b"\xff\xd8\xffelsewhere" and len(asked) == 1
    assert str((places["elsewhere"] / "photo.jpg").resolve()) in asked[0]["description"]
    assert "private data folder" in look("own/photo.jpg") and vision.looked == [] and len(asked) == 1


def _saved_as(kind: str, mode: str = "RGB", colour: object = (200, 30, 40)) -> bytes:
    made = io.BytesIO()
    Image.new(mode, (40, 30), colour).save(made, format=kind)
    return made.getvalue()


@pytest.mark.parametrize(("name", "kind"), [
    ("scan.tiff", "TIFF"), ("scan", "TIFF"), ("phone.avif", "AVIF"), ("old.bmp", "BMP"), ("icon.ico", "ICO"),
    ("camera.jp2", "JPEG2000")])
@pytest.mark.parametrize("outside", [False, True])
def test_other_picture_formats_are_turned_into_png(setup, places, name, kind, outside) -> None:
    vision, asked, _answer, _mode = setup
    folder = places["elsewhere" if outside else "workspace"]
    (folder / name).write_bytes(_saved_as(kind))

    assert vision_tool._analyze_image("Describe it", file_path=str(folder / name) if outside else name) == "saw the file"

    with Image.open(io.BytesIO(vision.looked.pop())) as seen:
        assert seen.format == "PNG"
        red, green, _blue = seen.convert("RGB").getpixel((seen.width // 2, seen.height // 2))
        assert red > 150 > green
    assert len(asked) == int(outside)


def test_a_scan_with_16_bits_keeps_its_greys(setup, places) -> None:
    vision, _asked, _answer, _mode = setup
    (places["workspace"] / "scan.tif").write_bytes(_saved_as("TIFF", "I;16", 0x8000))

    vision_tool._analyze_image("Describe it", file_path="scan.tif")

    with Image.open(io.BytesIO(vision.looked.pop())) as seen:
        assert seen.convert("L").getpixel((5, 5)) == 0x80


@pytest.mark.parametrize("name", ["photo.jfif", "photo", "photo.dat"])
def test_a_picture_is_known_by_what_is_in_it(setup, places, name) -> None:
    vision, _asked, _answer, _mode = setup
    (places["workspace"] / name).write_bytes(_saved_as("JPEG"))

    vision_tool._analyze_image("Describe it", file_path=name)

    assert vision.looked == [_saved_as("JPEG")]


def test_a_heic_picture_goes_as_it_is_and_a_model_that_can_t_take_it_is_explained(setup, places, monkeypatch) -> None:
    from row_bot.vision import _encoded_image_mime

    vision, _asked, _answer, _mode = setup
    heic = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 40
    (places["workspace"] / "phone.heic").write_bytes(heic)

    assert vision_tool._analyze_image("Describe it", file_path="phone.heic") == "saw the file"
    assert vision.looked == [heic] and _encoded_image_mime(heic) == "image/heic"
    monkeypatch.setattr(vision, "look_at", lambda _data, _question: "Vision analysis failed: unsupported image")
    said = vision_tool._analyze_image("Describe it", file_path="phone.heic")
    assert "unsupported image" in said and "HEIC" in said and "TIFF" in said


@pytest.mark.parametrize(("name", "data"), [("logo.svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>"),
                                            ("notes.txt", b"words"), ("empty.png", b"")])
def test_what_is_no_picture_says_which_formats_work(setup, places, name, data) -> None:
    vision, _asked, _answer, _mode = setup
    (places["workspace"] / name).write_bytes(data)

    said = vision_tool._analyze_image("Describe it", file_path=name)

    assert "PNG, JPEG, WebP" in said and "AVIF" in said and vision.looked == []
    assert ("workspace_read_file" in said) is (name == "logo.svg")


def test_a_workspace_file_needs_no_approval(setup, places) -> None:
    vision, asked, _answer, _mode = setup

    full = str(places["workspace"] / "photo.jpg")
    assert vision_tool._analyze_image("Describe it", file_path=full) == "saw the file"
    assert vision_tool._analyze_image("Describe it", source="file", file_path="photo.jpg") == "saw the file"
    assert asked == []


@pytest.mark.parametrize("source", ["webcam", "Camera feed", "clipboard", ""])
def test_a_source_that_is_not_offered_never_reaches_the_camera(setup, source) -> None:
    """Any other value used to capture the webcam without asking; the tool now offers only its four sources."""
    vision, asked, _answer, _mode = setup

    result = vision_tool._analyze_image("What's in front of me?", source=source or "  ")

    assert vision.captured == [] and asked == []
    assert result.startswith("Unknown source")


@pytest.mark.parametrize(("approval_mode", "first_line"), [
    ("auto", "Approval: approved by the reviewer: You asked what's on your screen"),
    ("full", "Approval: allowed by Hands-off"),
])
def test_a_capture_the_reviewer_approves_or_full_autonomy_allows_runs_without_asking(setup, monkeypatch, approval_mode,
                                                                                     first_line) -> None:
    from row_bot.approval_review import ReviewVerdict

    vision, asked, _answer, mode = setup
    mode["value"] = approval_mode
    risks: list[tuple] = []
    monkeypatch.setattr("row_bot.approval_review.review", lambda _payload, **kw: risks.append(
        tuple(kw.get("risks", ()))) or ReviewVerdict("approve", "You asked what's on your screen."))

    result = vision_tool._analyze_image("What's on my screen?", source="screen")

    assert asked == [] and vision.captured == ["screen"]
    assert result.splitlines()[0] == first_line
    assert risks == ([("captures the person's screen",)] if approval_mode == "auto" else [])


def test_a_file_path_without_a_source_is_looked_at_not_the_camera(setup, places) -> None:
    vision, asked, _answer, _mode = setup

    assert vision_tool._analyze_image("What does it show?", file_path="photo.jpg") == "saw the file"
    assert vision.captured == [] and asked == [] and vision.looked == [b"\xff\xd8\xffworkspace"]


def test_nothing_to_look_at_is_said_and_nothing_is_captured(setup) -> None:
    vision, asked, _answer, _mode = setup

    result = vision_tool._analyze_image("What's in this picture?")

    assert vision.captured == [] and asked == []
    assert result.startswith("Say what to look at:") and "'camera' only when the person asks" in result
