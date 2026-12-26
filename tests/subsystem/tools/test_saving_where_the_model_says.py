"""Tools that save to, or read, a path the model names follow the file tools' rules: the workspace by the approval
level, elsewhere on this computer only after asking, Row-Bot's private data and Git's own folder never."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

from row_bot import approval_review
from row_bot.approval_policy import normalize_approval_mode

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

PRIVATE = "private data folder"
TABLE = "a,b\n1,2\n3,4"


class Here:
    def __init__(self, tmp_path, monkeypatch) -> None:
        self.monkeypatch = monkeypatch
        self.workspace, self.elsewhere, self.data = tmp_path / "ws", tmp_path / "elsewhere", tmp_path / "data"
        for folder in (self.workspace, self.elsewhere, self.data):
            folder.mkdir()
        monkeypatch.setenv("ROW_BOT_DATA_DIR", str(self.data))
        self.workspace_is(self.workspace)
        monkeypatch.setattr("plotly.graph_objects.Figure.write_image",
                            lambda _figure, path, **_said: pathlib.Path(path).write_bytes(b"PNG"))
        self.answer, self.asked, self.reviewed = True, [], []
        monkeypatch.setattr("langgraph.types.interrupt", lambda card: self.asked.append(card) or self.answer)
        monkeypatch.setattr(approval_review, "review", lambda payload, **_said: self.reviewed.append(payload)
                            or approval_review.ReviewVerdict("approve", "fixture"))
        self.level("approve")

    def workspace_is(self, folder: pathlib.Path) -> None:
        self.monkeypatch.setattr("row_bot.tools.registry.get_tool_config", lambda *_args: str(folder))

    def level(self, mode: str) -> None:
        self.monkeypatch.setattr("row_bot.tools.approval_gate.current_approval_mode",
                                 lambda: normalize_approval_mode(mode))

    def chart(self, save_to: object = "", data: object = TABLE) -> str:
        from row_bot.tools import chart_tool

        return str(chart_tool._create_chart(chart_type="bar", data_source=str(data), save_to_file=str(save_to)))


@pytest.fixture
def here(tmp_path, monkeypatch) -> Here:
    return Here(tmp_path, monkeypatch)


# ── A chart's picture ────────────────────────────────────────────────────────

@pytest.mark.parametrize("level", ["approve", "auto", "allow_all", "full", "block"])
def test_a_chart_is_never_saved_in_private_data(here, level):
    here.level(level)

    said = here.chart(here.data / "sales.png")

    assert PRIVATE in said and "Chart created" in said
    assert not list(here.data.rglob("*.png")) and not here.asked and not here.reviewed


@pytest.mark.parametrize(("level", "asked", "reviewed", "saved"), [
    ("approve", 1, 0, True), ("auto", 0, 1, True), ("allow_all", 0, 1, True), ("full", 0, 0, True),
    ("block", 0, 0, False)])
def test_a_chart_outside_the_workspace_follows_the_level(here, level, asked, reviewed, saved):
    here.level(level)

    said = here.chart(here.elsewhere / "sales.png")

    assert (len(here.asked), len(here.reviewed)) == (asked, reviewed)
    assert (here.elsewhere / "sales.png").is_file() is saved
    assert ("Chart saved to" in said) is saved and "Chart created" in said
    for card in (*here.asked, *here.reviewed):
        assert str(here.elsewhere / "sales.png") in json.dumps(card, ensure_ascii=False).replace("\\\\", "\\")


def test_a_no_keeps_the_chart_and_saves_nothing(here):
    here.answer = False

    said = here.chart(here.elsewhere / "sales.png")

    assert "Chart created" in said and "Chart saved to" not in said and not list(here.elsewhere.iterdir())


def test_a_chart_in_the_workspace_asks_as_a_new_file_does_and_says_when_it_replaces_one(here):
    assert "Chart saved to" in here.chart("sales")
    assert here.asked[-1]["question"] == "Save sales.png in the workspace?"
    here.chart("sales.png")
    assert here.asked[-1]["question"] == "Replace sales.png in the workspace?"
    here.level("auto")
    here.chart("more.png")
    assert (here.workspace / "more.png").is_file() and len(here.asked) == 2 and not here.reviewed


def test_a_chart_goes_to_the_default_workspace_while_the_chosen_one_is_gone(here, tmp_path, monkeypatch):
    here.workspace_is(tmp_path / "unplugged")
    monkeypatch.setenv("ROW_BOT_WORKSPACE", str(tmp_path / "default"))
    monkeypatch.chdir(here.elsewhere)

    assert "Chart saved to" in here.chart("sales.png")
    assert (tmp_path / "default" / "sales.png").is_file() and not list(here.elsewhere.iterdir())


def test_a_chart_doesn_t_climb_out_of_the_workspace(here):
    here.level("full")

    said = here.chart("../elsewhere/sales.png")
    assert "Chart saved to" not in said and "give the file's full path" in said
    assert not list(here.elsewhere.iterdir())


def test_a_link_in_the_workspace_is_judged_by_where_it_leads(here):
    (here.workspace / "tables").mkdir()
    for folder in (here.workspace / "tables", here.elsewhere, here.data):
        (folder / "own.csv").write_text(TABLE, encoding="utf-8")
    for name, target in (("in", here.workspace / "tables"), ("out", here.elsewhere), ("own", here.data)):
        if sys.platform == "win32":  # A junction needs no special rights.
            subprocess.run(["cmd", "/c", "mklink", "/J", str(here.workspace / name), str(target)], check=True,
                           capture_output=True)
        else:
            (here.workspace / name).symlink_to(target, target_is_directory=True)

    assert "Chart created" in here.chart(data="in/own.csv") and not here.asked
    assert "Chart created" in here.chart(data="out/own.csv")
    assert str((here.elsewhere / "own.csv").resolve()) in here.asked[-1]["description"]
    assert PRIVATE in here.chart(data="own/own.csv")
    assert "Chart saved to" in here.chart("out/sales.png") and (here.elsewhere / "sales.png").is_file()
    assert str((here.elsewhere / "sales.png").resolve()) in here.asked[-1]["description"] and len(here.asked) == 2
    assert PRIVATE in here.chart("own/sales.png") and len(here.asked) == 2


# ── A chart's table ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_a_chart_never_reads_private_data(here, level):
    here.level(level)
    (here.data / "own.csv").write_text(TABLE, encoding="utf-8")

    said = here.chart(data=here.data / "own.csv")

    assert PRIVATE in said and "Chart created" not in said and not here.asked


def test_a_table_outside_the_workspace_asks_first(here):
    (here.elsewhere / "own.csv").write_text(TABLE, encoding="utf-8")

    assert "Chart created" in here.chart(data=here.elsewhere / "own.csv")
    assert here.asked[-1]["label"] == "Read outside the workspace?"
    here.answer = False
    assert "Chart created" not in here.chart(data=here.elsewhere / "own.csv")
    assert "Chart created" not in here.chart(data="../elsewhere/own.csv")


def test_the_workspace_s_tables_and_the_tracker_s_exports_need_no_yes(here):
    (here.workspace / "sales.csv").write_text(TABLE, encoding="utf-8")
    exports = here.data / "tracker" / "exports"
    exports.mkdir(parents=True)
    (exports / "water.csv").write_text(TABLE, encoding="utf-8")

    for table in ("sales.csv", here.workspace / "sales.csv", exports / "water.csv"):
        assert "Chart created" in here.chart(data=table)
    assert not here.asked


# ── A Custom Tool's repository ───────────────────────────────────────────────

SOURCE = "https://github.com/example/useful"


@pytest.fixture
def clone(here, monkeypatch):
    from row_bot.developer import tool_capsules
    from row_bot.tools import custom_tool_builder_tool

    cloned: list[str] = []
    monkeypatch.setattr(tool_capsules, "clone_capsule_repository",
                        lambda _source, parent: cloned.append(str(parent)) or pathlib.Path(parent))
    monkeypatch.setattr(tool_capsules, "create_custom_tool_draft", lambda path, **_said: path)
    monkeypatch.setattr(tool_capsules, "_draft_summary", str)

    def start(parent: object, **fields) -> str:
        return custom_tool_builder_tool._run_builder("start", source_url=SOURCE,
                                                     fields={"clone_parent": str(parent), **fields})
    start.cloned = cloned
    return start


@pytest.mark.parametrize(("level", "asked", "reviewed", "goes"), [
    ("approve", 1, 0, True), ("auto", 0, 1, True), ("allow_all", 0, 1, True), ("full", 0, 0, True),
    ("block", 0, 0, False)])
def test_a_repository_is_cloned_by_the_level(here, clone, level, asked, reviewed, goes):
    here.level(level)

    clone(here.elsewhere)

    assert (len(here.asked), len(here.reviewed)) == (asked, reviewed) and bool(clone.cloned) is goes
    for card in (*here.asked, *here.reviewed):
        assert SOURCE in card["description"] and str(here.elsewhere / "useful") in card["description"]


def test_a_no_makes_no_folder_for_it(here, clone):
    here.answer = False

    said = clone(here.elsewhere / "new", create_clone_parent=True)

    assert "didn't allow" in said and not clone.cloned and not (here.elsewhere / "new").exists()


@pytest.mark.parametrize("level", ["approve", "full"])
def test_a_repository_is_never_cloned_into_private_data_or_git_s_folder(here, clone, level):
    here.level(level)
    subprocess.run(["git", "init", "--quiet", str(here.elsewhere)], check=True, capture_output=True)

    assert PRIVATE in clone(here.data)
    assert "Git's own files" in clone(here.elsewhere / ".git")
    assert not clone.cloned and not here.asked


def test_a_custom_tool_is_never_made_from_private_data(here, clone):
    from row_bot.tools import custom_tool_builder_tool

    assert PRIVATE in custom_tool_builder_tool._run_builder("start", source_path=str(here.data))
