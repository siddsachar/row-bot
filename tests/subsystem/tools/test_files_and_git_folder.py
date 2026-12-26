"""The ordinary file tools leave Git's own files alone too, at every approval level and however the name is written."""

from __future__ import annotations

import pathlib
import subprocess
import sys

import pytest

from row_bot import approval_review
from row_bot.approval_policy import normalize_approval_mode
from row_bot.tools import filesystem_tool

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

REFUSAL = "Row-Bot doesn't change Git's own files here."
LEVELS = {"approve": "Ask", "auto": "Auto", "allow_all": "Auto, by its old name", "full": "Hands-off",
          "block": "Block"}
WAYS = {
    "a new file": ("workspace_write_file", {"file_path": "{}", "text": "text\n"}),
    "a copy": ("workspace_copy_file", {"source_path": "mine.txt", "destination_path": "{}"}),
    "a move": ("workspace_move_file", {"source_path": "mine.txt", "destination_path": "{}"}),
    "a PDF": ("export_to_pdf", {"content": "# text", "filename": "{}.pdf"}),
}


class Files:
    def __init__(self, tmp_path, monkeypatch) -> None:
        self.root = tmp_path / "ws"
        self.root.mkdir()
        subprocess.run(["git", "init", "--quiet", str(self.root)], check=True, capture_output=True)
        (self.root / "mine.txt").write_text("mine\n", encoding="utf-8", newline="\n")
        if sys.platform == "win32":  # A junction needs no special rights.
            subprocess.run(["cmd", "/c", "mklink", "/J", str(self.root / "link"), str(self.root / ".git")],
                           check=True, capture_output=True)
        else:
            (self.root / "link").symlink_to(self.root / ".git", target_is_directory=True)
        self.asked: list[object] = []
        self.monkeypatch = monkeypatch
        self.level("full")
        monkeypatch.setattr("langgraph.types.interrupt", lambda card: self.asked.append(card) or True)
        monkeypatch.setattr(approval_review, "review", lambda payload, **_said: self.asked.append(payload)
                            or approval_review.ReviewVerdict("approve", "fixture"))
        monkeypatch.setattr(filesystem_tool, "_render_pdf",
                            lambda _content, path: path.write_bytes(b"%PDF") and f"PDF saved to: {path}")
        tool = filesystem_tool.FileSystemTool()
        monkeypatch.setattr(tool, "_get_workspace_root", lambda: str(self.root))
        monkeypatch.setattr(tool, "_get_selected_operations", lambda: list(filesystem_tool.ALL_OPERATIONS))
        self.tools = {made.name: made for made in tool.as_langchain_tools()}

    def level(self, mode: str) -> None:
        self.monkeypatch.setattr("row_bot.tools.approval_gate.current_approval_mode",
                                 lambda: normalize_approval_mode(mode))

    def now(self) -> dict[str, bytes]:
        return {str(path): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}

    def use(self, way: str, path: str) -> str:
        name, arguments = WAYS[way]
        return str(self.tools[name].invoke({key: value.format(path) for key, value in arguments.items()}))


@pytest.fixture
def files(tmp_path, monkeypatch) -> Files:
    return Files(tmp_path, monkeypatch)


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("way", WAYS)
def test_nothing_is_saved_there_at_any_level(files, way, level):
    files.level(level)
    before = files.now()

    assert REFUSAL in files.use(way, ".git/note")
    assert files.now() == before
    assert not files.asked


@pytest.mark.parametrize("path", [".GIT/note", ".git./note", "link/note", "app/.git", "app/.git/note", ".g\u200cit/note"])
def test_however_its_name_is_written(files, path):
    before = files.now()

    assert REFUSAL in files.use("a new file", path)
    assert files.now() == before


@pytest.mark.parametrize("change", [
    ("workspace_write_file", {"file_path": ".git/config", "text": "text\n", "allow_shorter": True}),
    ("workspace_write_file", {"file_path": ".git/config", "text": "text\n", "append": True}),
    ("workspace_edit_file", {"file_path": ".git/config", "edits": [{"old_text": "[core]", "new_text": "[text]"}]}),
], ids=["replace", "append", "edit"])
@pytest.mark.parametrize("level", ["auto", "allow_all", "full"])
def test_its_files_are_not_changed(files, change, level):
    files.level(level)
    before = files.now()
    name, arguments = change

    assert REFUSAL in str(files.tools[name].invoke(arguments))
    assert files.now() == before


def test_a_move_there_is_refused_before_anyone_is_asked(files):
    refuses = files.tools["workspace_move_file"].func.row_bot_refuses_first

    assert REFUSAL in refuses({"source_path": "mine.txt", "destination_path": ".git/note"})
    assert not refuses({"source_path": "mine.txt", "destination_path": "yours.txt"})


@pytest.mark.parametrize("level", ["approve", "auto", "allow_all", "full"])
@pytest.mark.parametrize(("source", "to"), [
    (".git", "moved"), (".git/config", "moved.txt"), ("link/config", "moved.txt"), (".git", "app/.git"),
    ("notes", "app/.git"), ("notes", ".git/notes"), ("notes/HEAD", "moved.txt")])
def test_git_s_folder_is_not_moved_either_way(files, level, source, to):
    """``notes`` holds ordinary files under the names Git uses."""
    files.level(level)
    for name in ("HEAD", "objects/a.txt", "refs/a.txt"):
        (files.root / "notes" / name).parent.mkdir(parents=True, exist_ok=True)
        (files.root / "notes" / name).write_text("a\n", encoding="utf-8")
    before = files.now()

    assert REFUSAL in str(files.tools["workspace_move_file"].invoke({"source_path": source, "destination_path": to}))
    assert files.now() == before


def test_a_folder_that_holds_a_repository_moves_as_ever(files):
    subprocess.run(["git", "init", "--quiet", str(files.root / "project")], check=True, capture_output=True)
    subprocess.run(["git", "init", "--quiet", "--bare", str(files.root / "history")], check=True, capture_output=True)

    for name in ("project", "history"):
        files.tools["workspace_move_file"].invoke({"source_path": name, "destination_path": f"moved-{name}"})
    assert (files.root / "moved-project" / ".git" / "HEAD").is_file()
    assert (files.root / "moved-history" / "HEAD").is_file()


def test_a_chart_is_not_saved_there(files, monkeypatch):
    from row_bot.tools import chart_tool, registry

    monkeypatch.setattr(registry.get_tool("filesystem"), "get_config", lambda *_args: str(files.root))
    monkeypatch.setattr("plotly.graph_objects.Figure.write_image",
                        lambda _figure, path, **_said: pathlib.Path(path).write_bytes(b"PNG"))
    before = files.now()

    def chart(path: str) -> str:
        return str(chart_tool._create_chart(chart_type="bar", data_source="a,b\n1,2\n3,4", save_to_file=path))
    assert REFUSAL in chart(".git/chart.png") and REFUSAL in chart("link/chart.png")
    assert files.now() == before
    assert REFUSAL not in chart("chart.png")
    assert (files.root / "chart.png").is_file()


@pytest.mark.parametrize("path", [".git/clip.mp4", ".GIT/clip.mp4", ".git./clip.mp4", "GIT~1/clip.mp4", "history/clip.mp4"])
def test_a_video_is_not_saved_there(files, path):
    from row_bot.media_sources import SourceError, workspace_target

    subprocess.run(["git", "init", "--quiet", "--bare", str(files.root / "history")], check=True, capture_output=True)
    with pytest.raises(SourceError):
        workspace_target(files.root, path)
    assert workspace_target(files.root, "videos/clip.mp4")[1] == "videos/clip.mp4"


def test_an_app_s_save_window_does_not_save_there(files):
    from row_bot.computer_use import recipes
    from row_bot.computer_use.service import ComputerError

    for path in (".git/notes.txt", "link/notes.txt", ".GIT/notes.txt"):
        with pytest.raises(ComputerError) as refused:
            recipes._file(str(files.root / path), "save_as")
        assert REFUSAL in str(refused.value)
    assert recipes._file(str(files.root / "notes.txt"), "save_as") == files.root / "notes.txt"


def test_a_repository_outside_the_workspace_counts_too(files, tmp_path):
    other = tmp_path / "other"
    subprocess.run(["git", "init", "--quiet", str(other)], check=True, capture_output=True)
    subprocess.run(["git", "init", "--quiet", "--bare", str(tmp_path / "history")], check=True, capture_output=True)

    for place in (other / ".git", tmp_path / "history"):
        assert REFUSAL in files.use("a new file", str(place / "note"))
        assert not (place / "note").exists()
    files.use("a new file", str(other / "note.txt"))
    assert (other / "note.txt").exists()


@pytest.mark.parametrize("path", [".gitignore", ".github/workflows/ci.yml", "app/.gitkeep", "git/note.md"])
def test_files_that_only_sound_like_it_are_saved_as_ever(files, path):
    files.use("a new file", path)
    assert (files.root / pathlib.PurePosixPath(path)).read_bytes().split() == [b"text"]
