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


# ── A Custom Tool from a local folder ────────────────────────────────────────

@pytest.fixture
def folder(here, monkeypatch):
    """Runs the builder on real folders; ``sent`` is what the model was given."""
    from types import SimpleNamespace

    from row_bot.developer import storage, tool_capsules, tool_context
    from row_bot.tools import custom_tool_builder_tool

    sent: list[str] = []
    answer = json.dumps({"name": "Useful", "commands": [{"name": "List", "command": "python -c \"print(1)\""}]})
    monkeypatch.setattr("row_bot.models.get_llm_for", lambda _model: SimpleNamespace(
        invoke=lambda messages: sent.append(messages[0].content) or SimpleNamespace(content=answer)))
    monkeypatch.setattr(tool_capsules, "CUSTOM_TOOL_DRAFTS_PATH", here.data / "drafts.json")
    monkeypatch.setattr(custom_tool_builder_tool, "_allowed", set(), raising=False)
    monkeypatch.setattr(storage, "get_workspace", lambda _id: SimpleNamespace(path=str(here.bound)))
    here.bound = here.elsewhere.parent / "bound"
    tokens = tool_context.set_context(thread_id="chat-one")
    for place in (here.workspace, here.elsewhere, here.data, here.bound):
        (place / "tool").mkdir(parents=True)
        (place / "tool" / "README.md").write_text(f"words of {place.name}", encoding="utf-8")

    def build(action: str, **said) -> dict:
        return json.loads(custom_tool_builder_tool._run_builder(action, **said))

    def link(at: pathlib.Path, to: pathlib.Path) -> pathlib.Path:
        if sys.platform == "win32":  # A junction needs no special rights.
            subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(to)], check=True, capture_output=True)
        else:
            at.symlink_to(to, target_is_directory=True)
        return at

    yield SimpleNamespace(build=build, sent=sent, link=link, context=tool_context)
    tool_context.reset_context(tokens)


@pytest.mark.parametrize(("level", "asked", "reviewed", "reads"), [
    ("approve", 1, 0, True), ("auto", 0, 1, True), ("allow_all", 0, 1, True), ("full", 0, 0, True),
    ("block", 0, 0, False)])
def test_a_custom_tool_from_a_folder_elsewhere_follows_the_level(here, folder, level, asked, reviewed, reads):
    here.level(level)

    said = folder.build("start", source_path=str(here.elsewhere / "tool"))

    assert (len(here.asked), len(here.reviewed)) == (asked, reviewed) and ("draft" in said) is reads
    assert ["words of elsewhere" in text for text in folder.sent] == [True] * reads
    for card in (*here.asked, *here.reviewed):
        assert str((here.elsewhere / "tool").resolve()) in card["description"]


def test_a_no_reads_nothing_of_the_folder(here, folder):
    here.answer = False

    said = folder.build("start", source_path=str(here.elsewhere / "tool"))

    assert "didn't allow" in said["message"] and not folder.sent and folder.build("list")["drafts"] == []


@pytest.mark.parametrize("level", ["approve", "block"])
def test_the_workspace_and_the_chat_s_code_folder_need_no_card(here, folder, level):
    here.level(level)
    tokens = folder.context.set_context(workspace_id="bound", thread_id="chat-one")
    try:
        assert "draft" in folder.build("start", source_path=str(here.workspace / "tool"))
        assert "draft" in folder.build("start", source_path=str(here.bound / "tool"))
    finally:
        folder.context.reset_context(tokens)
    assert not here.asked and len(folder.sent) == 2


def test_a_folder_is_judged_by_where_its_link_leads(here, folder):
    out = folder.link(here.workspace / "out", here.elsewhere / "tool")
    back = folder.link(here.elsewhere / "back", here.workspace / "tool")
    own = folder.link(here.workspace / "own", here.data / "tool")

    assert "draft" in folder.build("start", source_path=str(back)) and not here.asked
    assert "draft" in folder.build("start", source_path=str(out)) and len(here.asked) == 1
    assert str((here.elsewhere / "tool").resolve()) in here.asked[0]["description"]
    assert PRIVATE in folder.build("start", source_path=str(own))["message"]
    assert len(here.asked) == 1 and len(folder.sent) == 2


def test_the_same_folder_asks_once_in_a_chat_and_another_one_asks_again(here, folder):
    draft = folder.build("start", source_path=str(here.elsewhere / "tool"))["draft"]["id"]
    folder.build("refine", draft_id=draft, instruction="Fewer commands")
    assert len(here.asked) == 1 and len(folder.sent) == 2
    here.level("block")
    assert folder.build("refine", draft_id=draft, instruction="Fewer commands")["blocked"]
    here.level("approve")

    (here.elsewhere / "other").mkdir()
    here.answer = False
    said = folder.build("update", draft_id=draft, fields={"installed_path": str(here.elsewhere / "other")})
    assert said["blocked"] and len(here.asked) == 2
    assert PRIVATE in folder.build("update", draft_id=draft, fields={"installed_path": str(here.data)})["message"]
    tokens = folder.context.set_context(thread_id="chat-two")
    try:
        assert folder.build("refine", draft_id=draft, instruction="Fewer commands")["blocked"]
    finally:
        folder.context.reset_context(tokens)
    assert len(here.asked) == 3 and len(folder.sent) == 2


def test_a_repository_that_is_there_already_asks_before_it_is_read(here, folder):
    (here.elsewhere / "useful").mkdir()
    (here.elsewhere / "useful" / "README.md").write_text("useful words", encoding="utf-8")
    here.answer = False

    said = folder.build("start", source_url=SOURCE, fields={"clone_parent": str(here.elsewhere)})

    assert said["blocked"] and str(here.elsewhere / "useful") in here.asked[0]["description"] and not folder.sent


def test_a_link_in_the_folder_gives_nothing_from_elsewhere(here, folder):
    tool = here.elsewhere / "tool"
    for name, place in (("private", here.data), ("other", here.elsewhere.parent / "not-named"), ("work", here.workspace)):
        (place / "docs").mkdir(parents=True)
        (place / "docs" / f"{name}.md").write_text("words", encoding="utf-8")
    folder.link(tool / "docs", here.data / "docs")
    folder.link(tool / "examples", here.elsewhere.parent / "not-named" / "docs")
    folder.link(tool / "data", here.workspace / "docs")

    folder.build("start", source_path=str(tool))

    assert "private.md" not in folder.sent[0] and "other.md" not in folder.sent[0] and "work.md" in folder.sent[0]


def test_allowing_a_reading_in_a_chat_allows_no_saving_and_no_running(here, folder):
    from row_bot.application.approval_grants import approval_kinds

    here.chart(data=here.elsewhere / "own.csv")
    here.chart(here.elsewhere / "sales.png")
    folder.build("start", source_path=str(here.elsewhere / "tool"))
    read_table, save, read_folder = (approval_kinds(card) for card in here.asked)

    assert read_table and save and read_folder
    assert not read_table & save and "custom_tool_builder" not in read_folder


def test_a_custom_tool_is_never_made_from_private_data(here, clone):
    from row_bot.tools import custom_tool_builder_tool

    assert PRIVATE in custom_tool_builder_tool._run_builder("start", source_path=str(here.data))


@pytest.fixture
def creates(here, folder, monkeypatch):
    """The ``folder`` steps, with a create's own card asked and its level read as the others' are."""
    from row_bot.developer import tool_capsules
    from row_bot.tools import approval_gate, custom_tool_builder_tool

    monkeypatch.setattr(custom_tool_builder_tool, "interrupt", lambda card: here.asked.append(card) or here.answer)
    monkeypatch.setattr(custom_tool_builder_tool, "_active_approval_mode", lambda: approval_gate.current_approval_mode())
    monkeypatch.setattr(tool_capsules, "CAPSULES_PATH", here.data / "capsules.json")
    return folder


@pytest.mark.parametrize("level", ["approve", "auto", "full"])
def test_creating_a_custom_tool_says_which_file_it_writes(here, creates, level):
    source = here.workspace / "tool"
    config = source.resolve() / "row-bot-custom-tool.json"
    draft = creates.build("start", source_path=str(source))["draft"]["id"]
    here.level(level)

    creates.build("create", draft_id=draft)

    assert config.is_file()
    for card in (*here.asked, *here.reviewed):
        assert f"Row-Bot will save its settings as {config}." in card["description"]
    assert len(here.asked) + len(here.reviewed) == (level != "full")


def test_creating_a_custom_tool_again_says_when_it_replaces_the_file(here, creates):
    from row_bot.tools import custom_tool_builder_tool

    source = here.workspace / "tool"
    draft = creates.build("start", source_path=str(source))["draft"]["id"]
    theirs = source / "capsule.json"
    theirs.write_text('{"name": "Theirs", "commands": [{"name": "a", "command": "echo a"}]}', encoding="utf-8")
    before = theirs.read_bytes()

    creates.build("create", draft_id=draft)
    assert "settings" not in here.asked[-1]["description"] and theirs.read_bytes() == before, "the file there is kept"

    here.answer = False
    assert custom_tool_builder_tool._run_builder("create", draft_id=draft, overwrite=True) == "Cancelled by user."
    card = here.asked[-1]
    assert f"Row-Bot will replace {theirs.resolve()} with its settings." in card["description"]
    assert theirs.read_bytes() == before, "a no keeps it"

    theirs.write_text("{}", encoding="utf-8")
    custom_tool_builder_tool._run_builder("create", draft_id=draft, overwrite=True)
    assert here.asked[-1]["binding"] != card["binding"], "a yes is for the file that was there"

    here.answer = True
    creates.build("create", draft_id=draft, overwrite=True)
    assert "Useful" in theirs.read_text(encoding="utf-8") and not (source / "row-bot-custom-tool.json").exists()


# ── Moving a file ────────────────────────────────────────────────────────────

@pytest.fixture
def move(here):
    """``workspace_move_file`` as the agent gets it, behind its approval gate."""
    from row_bot import agent
    from row_bot.tools import filesystem_tool

    files = filesystem_tool.FileSystemTool()
    here.monkeypatch.setattr(files, "_get_workspace_root", lambda: str(here.workspace))
    here.monkeypatch.setattr(files, "_get_selected_operations", lambda: list(filesystem_tool.ALL_OPERATIONS))
    here.monkeypatch.setattr(agent, "interrupt", lambda card: here.asked.append(card) or here.answer, raising=False)
    [tool] = [tool for tool in files.as_langchain_tools() if tool.name == "workspace_move_file"]
    here.ungated = tool.model_copy()
    agent._wrap_with_interrupt_gate(tool)
    (here.workspace / "draft.txt").write_text("draft", encoding="utf-8")
    (here.workspace / "final.txt").write_text("final", encoding="utf-8")
    return lambda source, to: str(tool.invoke({"source_path": str(source), "destination_path": str(to)}))


def test_a_move_onto_a_file_is_refused_with_no_card(here, move):
    (here.workspace / "Done").mkdir()
    (here.workspace / "Done" / "draft.txt").write_text("kept", encoding="utf-8")

    for to in ("final.txt", here.workspace / "final.txt", "Done", "Done/", "Done/draft.txt"):
        assert "is there already, so nothing was moved" in move("draft.txt", to), to

    assert not here.asked and (here.workspace / "draft.txt").read_text(encoding="utf-8") == "draft"
    assert (here.workspace / "final.txt").read_text(encoding="utf-8") == "final"
    assert (here.workspace / "Done" / "draft.txt").read_text(encoding="utf-8") == "kept"


def test_a_move_outside_the_workspace_never_replaces_a_file_either(here, move):
    (here.elsewhere / "final.txt").write_text("theirs", encoding="utf-8")

    said = str(here.ungated.invoke({"source_path": "draft.txt",
                                    "destination_path": str(here.elsewhere / "final.txt")}))

    assert "is there already, so nothing was moved" in said and len(here.asked) == 1
    assert (here.elsewhere / "final.txt").read_text(encoding="utf-8") == "theirs"
    assert (here.workspace / "draft.txt").is_file()


def test_a_file_that_appears_at_the_new_place_while_moving_is_kept(here, move):
    from row_bot.tools import filesystem_tool

    here.monkeypatch.setattr(filesystem_tool, "_make_folder_for", lambda saving, root: (
        here.workspace / saving).write_text("theirs", encoding="utf-8"))

    said = str(here.ungated.invoke({"source_path": "draft.txt", "destination_path": "new.txt"}))

    assert "is there already" in said and (here.workspace / "new.txt").read_text(encoding="utf-8") == "theirs"


def test_a_move_to_a_free_place_still_moves(here, move):
    (here.workspace / "Done").mkdir()
    here.ungated.invoke({"source_path": "draft.txt", "destination_path": "Done"})
    here.ungated.invoke({"source_path": "final.txt", "destination_path": "Made/last.txt"})

    assert (here.workspace / "Done" / "draft.txt").read_text(encoding="utf-8") == "draft"
    assert (here.workspace / "Made" / "last.txt").read_text(encoding="utf-8") == "final"
    here.ungated.invoke({"source_path": "Made/last.txt", "destination_path": "Made/Last.txt"})
    assert [item.read_text(encoding="utf-8") for item in (here.workspace / "Made").iterdir()] == ["final"]
