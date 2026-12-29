"""Only the person makes a folder one Row-Bot edits in without asking: a helper or chat a model starts gets this chat's
folder, one the person has added, or asks first, on one card.

Nothing here starts a helper: what would have started is recorded.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

CHAT = "chat-1"


def _link(link: Path, folder: Path) -> None:
    """A link to a folder that any account can make."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(folder), str(link))
    else:
        link.symlink_to(folder, target_is_directory=True)


def _repository(folder: Path) -> Path:
    folder.mkdir(parents=True)
    for args in (["init", "-q"], ["config", "user.email", "a@example.com"], ["config", "user.name", "A"],
                 ["commit", "-q", "--allow-empty", "-m", "Start"]):
        subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)
    return folder


class Place:
    def __init__(self, tmp_path: Path, monkeypatch, reload_for_data_dir) -> None:
        self.home = tmp_path / "home"
        self.data = self.home / ".row-bot"
        self.data.mkdir(parents=True)
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv("USERPROFILE", str(self.home))
        (*_, self.runner, self.storage, self.worktrees, self.access, self.gate, self.agents) = reload_for_data_dir(
            self.data, "row_bot.tasks", "row_bot.threads", "row_bot.chat_projects", "row_bot.agent_profiles",
            "row_bot.agent_runs", "row_bot.agent_context", "row_bot.agent_runner", "row_bot.developer.storage",
            "row_bot.developer.worktrees", "row_bot.developer.folder_access", "row_bot.tools.approval_gate",
            "row_bot.tools.agent_tool")
        import row_bot.models as models
        from row_bot import approval_review, threads

        monkeypatch.setattr(models, "_current_model", "model:ollama:fixture-model")
        self.threads, self.monkeypatch = threads, monkeypatch
        self.own = self.home / "code" / "site"
        self.own.mkdir(parents=True)
        self.other = self.home / "code" / "taxes"
        self.other.mkdir()
        self.workspace = self.storage.add_or_update_local_workspace(str(self.own))
        threads.create_thread("Chat", thread_id=CHAT, developer_workspace_id=self.workspace.id,
                              project_workspace_id=self.workspace.id)
        self.chat = CHAT
        self.cards: list[dict] = []
        self.judged: list[tuple[dict, tuple]] = []
        self.started: list[dict] = []
        self.answer, self.verdict = True, "approve"
        monkeypatch.setattr(self.gate, "_interrupt", lambda card: self.cards.append(card) or self.answer)
        monkeypatch.setattr(approval_review, "review", self._review)
        monkeypatch.setattr(self.runner, "spawn_agent_run", self._spawn)
        self.level("approve")

    def _review(self, payload, *, risks=(), **_kwargs):
        from row_bot.approval_review import ReviewVerdict

        self.judged.append((payload, tuple(risks)))
        return ReviewVerdict(self.verdict, "Checked.")

    def _spawn(self, objective, **kwargs):
        self.started.append(kwargs)
        return {"id": f"run-{len(self.started)}", "status": "completed", "workspace_id": kwargs["developer_workspace_id"]}

    def level(self, mode: str) -> None:
        self.monkeypatch.setattr(self.gate, "current_approval_mode", lambda: mode)
        self.monkeypatch.setattr(self.agents, "_runtime_context", lambda: {
            "thread_id": self.chat, "approval_mode": mode, "generation_id": "turn-1"})

    def delegate(self, folder: object = "", **kwargs) -> dict:
        kwargs = {"objective": "Tidy up.", "wait": True, **kwargs}
        return json.loads(self.agents._delegate_work(code_folder=str(folder), **kwargs))

    def listed(self) -> set[str]:
        return {item.path for item in self.storage.list_workspaces()}


@pytest.fixture
def place(tmp_path, monkeypatch, reload_for_data_dir):
    return Place(tmp_path, monkeypatch, reload_for_data_dir)


# ── A folder a model names ──────────────────────────────────────────────────


def test_a_folder_the_person_hasnt_added_asks_with_its_whole_path_before_a_helper_starts(place):
    place.answer = False

    said = place.delegate(place.other)

    [card] = place.cards
    assert card["question"] == "Let a helper work in taxes?"
    assert str(place.other) in card["description"] and "without asking each time" in card["description"]
    assert card["args"] == {"task": "Tidy up."}
    assert not said["ok"] and "didn't allow" in said["message"]
    assert not place.started and str(place.other) not in place.listed()
    assert place.storage.get_workspace(place.storage._workspace_id_for_path(place.other)) is None


def test_the_persons_yes_adds_the_folder_and_isnt_asked_again(place):
    first, second = place.delegate(place.other), place.delegate(place.other)

    assert first["ok"] and second["ok"] and len(place.cards) == 1
    assert str(place.other) in place.listed()
    assert {run["developer_workspace_id"] for run in place.started} == {first["run"]["workspace"]["id"]}


def test_at_block_it_is_refused_unasked(place):
    place.level("block")

    said = place.delegate(place.other)

    assert not said["ok"] and "is on Block" in said["message"]
    assert not place.cards and not place.started and str(place.other) not in place.listed()


@pytest.mark.parametrize("level", ["auto", "full"])
def test_without_the_persons_own_yes_the_folder_is_for_that_helper_alone(place, level):
    place.level(level)

    assert place.delegate(place.other)["ok"] and place.delegate(place.other)["ok"]

    assert not place.cards and str(place.other) not in place.listed()
    if level == "auto":
        assert len(place.judged) == 2, "a reviewer's yes never makes a folder trusted"
        assert place.judged[0][1] == (place.access.NEW_FOLDER_RISK,)
    place.level("approve")
    place.answer = False
    assert not place.delegate(place.other)["ok"] and len(place.cards) == 1, "the person is still asked"


def test_the_chats_own_folder_one_the_person_added_and_what_lies_in_them_start_unasked(place):
    added = place.storage.add_or_update_local_workspace(str(place.other))
    (place.own / "src").mkdir()
    (place.other / "2026").mkdir()

    for given in ("", place.own, place.workspace.id, place.own / "src", place.other, added.id, place.other / "2026"):
        assert place.delegate(given)["ok"], given

    assert not place.cards
    assert place.listed() == {str(place.own), str(place.other)}, "a part of a folder doesn't join the list"


def test_a_folder_the_person_took_off_the_list_asks_again_by_path_and_by_id(place):
    added = place.storage.add_or_update_local_workspace(str(place.other))
    place.storage.set_workspace_hidden(added.id, True)
    place.answer = False

    assert not place.delegate(place.other)["ok"] and not place.delegate(added.id)["ok"]

    assert len(place.cards) == 2 and str(place.other) in place.cards[1]["description"]
    assert str(place.other) not in place.listed()


def test_a_projects_folder_starts_unasked(place):
    from row_bot import chat_projects

    added = place.storage.add_or_update_local_workspace(str(place.other))
    place.storage.set_workspace_hidden(added.id, True)
    place.monkeypatch.setattr(chat_projects, "project_of", lambda _chat: "p1")
    place.monkeypatch.setattr(chat_projects, "get_project", lambda _id: {"defaults": {"workspace_id": added.id}})

    assert place.delegate(place.other)["ok"] and not place.cards


@pytest.mark.parametrize("level", ["block", "approve", "auto", "full"])
def test_the_home_folder_a_drive_the_system_and_row_bots_data_are_never_given(place, level):
    place.level(level)
    (place.data / "notes").mkdir()
    system = os.environ["SystemRoot"] if sys.platform == "win32" else "/etc"
    # Even one the person has opened themselves is never handed on.
    home = place.storage.add_or_update_local_workspace(str(place.home))
    given = {place.home: "home folder", home.id: "home folder", "~": "home folder",
             place.home.parent: "home folder is in it", place.home.anchor: "whole drive", system: "system",
             place.data: "Row-Bot's own data", place.data / "notes": "Row-Bot's own data",
             place.own / ".." / ".." / ".row-bot": "Row-Bot's own data"}
    if sys.platform == "win32":
        given |= {f"\\\\?\\{place.home}": "home folder", f"\\\\.\\{place.data}": "Row-Bot's own data"}
    if (place.home / ".ROW-BOT").exists():  # A disk that doesn't tell the cases apart.
        given |= {place.home / ".ROW-BOT": "Row-Bot's own data", str(place.home).swapcase(): "home folder"}

    for folder, why in given.items():
        said = place.delegate(folder)
        assert not said["ok"] and why in said["message"], (folder, said["message"])
    assert not place.cards and not place.judged and not place.started

    # Nor does the home folder on the list open what lies in it.
    place.level("approve")
    place.answer = False
    assert not place.delegate(place.other)["ok"] and len(place.cards) == 1


def test_a_link_is_asked_about_as_the_folder_it_leads_to(place):
    link = place.own / "shortcut"
    _link(link, place.other)
    place.answer = False

    assert not place.delegate(link)["ok"]

    assert str(place.other) in place.cards[0]["description"]


def test_a_folder_on_another_computer_is_refused_without_looking_at_it(place):
    def looked(*_args, **_kwargs):
        raise AssertionError("it was looked at")

    with place.monkeypatch.context() as watched:
        watched.setattr(place.access.Path, "resolve", looked)
        watched.setattr(place.access.Path, "is_dir", looked)
        said = place.delegate(r"\\files.example.test\share")

    assert not said["ok"] and "another computer" in said["message"] and not place.cards


@pytest.mark.skipif(sys.platform != "win32", reason="Windows names network folders like this")
def test_a_folder_in_a_network_folder_the_person_added_is_theirs(place):
    share = place.storage.DeveloperWorkspace(id="dev_share", name="share", path=r"\\files.example.test\share")
    assert not place.access._on_another_computer(r"\\Files.example.test\share\site", [share])
    assert not place.access._on_another_computer("//files.example.test/share", [share])
    assert place.access._on_another_computer(r"\\files.example.test\shared", [share])
    site = place.storage.DeveloperWorkspace(id="dev_site", name="site", path=r"\\files.example.test\share\site")
    assert place.access._on_another_computer(r"\\files.example.test\share\site\..\payroll", [site])


def test_a_call_approved_by_its_arguments_doesnt_add_the_folder_it_leads_to(place):
    link = place.home / "link"
    _link(link, place.other)

    with place.gate.approved_by_person("the call"):
        assert place.delegate(link)["ok"]

    assert place.started and str(place.other) not in place.listed()


def test_an_id_no_folder_has_starts_nothing(place):
    said = place.delegate("dev_nosuch")

    assert not said["ok"] and "dev_nosuch" in said["message"] and not place.started


def test_the_card_waits_in_a_real_turn_and_the_helper_starts_once(place):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt

    place.monkeypatch.setattr(place.gate, "_interrupt", interrupt)
    builder = StateGraph(dict)
    builder.add_node("act", lambda _state: {"said": place.delegate(place.other)})
    builder.add_edge(START, "act")
    builder.add_edge("act", END)
    graph, config = builder.compile(checkpointer=InMemorySaver()), {"configurable": {"thread_id": "paused"}}

    [asked] = graph.invoke({}, config)["__interrupt__"]
    assert str(place.other) in asked.value["description"]
    assert not place.started and str(place.other) not in place.listed()

    assert graph.invoke(Command(resume=True), config)["said"]["ok"]
    assert len(place.started) == 1 and str(place.other) in place.listed()


def test_a_yes_never_counts_for_a_folder_the_link_was_moved_to_meanwhile(place):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import Command, interrupt

    third = place.home / "code" / "letters"
    third.mkdir()
    link = place.home / "link"
    _link(link, place.other)
    place.monkeypatch.setattr(place.gate, "_interrupt", interrupt)
    builder = StateGraph(dict)
    builder.add_node("act", lambda _state: {"said": place.delegate(link)})
    builder.add_edge(START, "act")
    builder.add_edge("act", END)
    graph, config = builder.compile(checkpointer=InMemorySaver()), {"configurable": {"thread_id": "moved"}}
    graph.invoke({}, config)
    link.rmdir() if sys.platform == "win32" else link.unlink()
    _link(link, third)

    [asked] = graph.invoke(Command(resume=True), config)["__interrupt__"]

    assert str(third) in asked.value["description"] and not place.started
    assert not {str(third), str(place.other)} & place.listed()


# ── Its own copy of a repository ────────────────────────────────────────────


def _in_repository(place: Place) -> Path:
    folder = _repository(place.home / "code" / "app")
    workspace = place.storage.add_or_update_local_workspace(str(folder))
    place.chat = "chat-2"
    place.threads.create_thread("App", thread_id=place.chat, developer_workspace_id=workspace.id,
                                project_workspace_id=workspace.id)
    return folder


def test_a_helpers_own_copy_asks_once_and_says_where_it_goes(place):
    folder = _in_repository(place)

    # Asked for, or made because writers side by side can't share a checkout.
    assert place.delegate(workspace_mode="worktree")["ok"]
    assert place.delegate(profile="worker", wait=False)["ok"]

    assert len(place.cards) == 2
    for card in place.cards:
        assert card["question"] == "Start a helper in its own copy of app?"
        assert str(folder.parent / ".row-bot-worktrees") in card["description"] and "Git branch" in card["description"]


def test_a_new_repository_and_the_copy_of_it_are_one_card(place):
    folder = _repository(place.home / "code" / "api")

    assert place.delegate(folder, workspace_mode="worktree")["ok"]

    [card] = place.cards
    assert f"Folder: {folder}" in card["description"] and "its own copy of api" in card["description"]


def test_allowing_copies_in_the_chat_never_allows_a_new_folder(place):
    from row_bot.application import approval_grants

    _in_repository(place)
    assert place.delegate(workspace_mode="worktree")["ok"]
    approval_grants.grant(place.chat, approval_grants.approval_kinds(place.cards[0]), "chat")
    place.monkeypatch.setattr(place.gate, "_conversations_here", lambda: [place.chat])

    assert place.delegate(workspace_mode="worktree")["ok"] and len(place.cards) == 1
    place.answer = False
    assert not place.delegate(place.other)["ok"] and len(place.cards) == 2


def test_a_helper_that_only_reads_or_works_here_alone_asks_nothing(place):
    _in_repository(place)

    assert place.delegate(profile="review", wait=False)["ok"]
    assert place.delegate(profile="worker", wait=True)["ok"]

    assert not place.cards


def test_at_block_no_copy_is_made_and_a_helper_can_still_read(place):
    _in_repository(place)
    place.level("block")

    said = place.delegate(workspace_mode="worktree")
    assert not said["ok"] and "is on Block" in said["message"] and not place.started
    assert place.delegate(profile="worker", wait=False)["ok"], "it works in the folder itself, where nothing is written"
    assert not place.cards


@pytest.mark.parametrize(("level", "mode", "expected"), [
    ("approve", "", "worktree"), ("block", "", "single_writer"), ("approve", "single_writer", "worktree")])
def test_what_the_card_says_is_how_the_helper_then_runs(place, level, mode, expected):
    """The card's forecast and the run's own choice are one rule."""
    from row_bot.agent_profiles import resolve_profile_for_run

    folder = _in_repository(place)
    resolved = resolve_profile_for_run("worker", parent_approval_mode=level)
    runs = place.runner._run_workspace_mode(
        resolved["profile_snapshot"], mode, use_worktree=False, orchestrated=True,
        level=resolved["effective_approval_mode"], in_repository=lambda: True)

    assert runs == expected
    assert place.runner.gets_own_copy(profile="worker", workspace_mode=mode, orchestrated=True, level=level,
                                      folder=str(folder)) is (expected == "worktree")


def _retried(place, workspace_id: str, mode: str = "") -> SimpleNamespace:
    """A helper that ended and could be tried again; how often it was."""
    from row_bot import agent_orchestrator

    place.monkeypatch.setattr(agent_orchestrator, "member_to_retry", lambda _id, **_kwargs: ({}, {}, {}))
    place.monkeypatch.setattr(place.agents, "get_agent_run", lambda _id: {
        "workspace_mode": mode, "workspace_id": workspace_id, "prompt": "Tidy up."})
    tried = SimpleNamespace(count=0)

    def retry(_run_id, **_kwargs):
        tried.count += 1
        return {"id": "run-2"}

    place.monkeypatch.setattr(agent_orchestrator, "retry_member", retry)
    return tried


def test_trying_a_helper_again_asks_for_its_copy_again(place):
    folder = _in_repository(place)
    tried = _retried(place, place.storage._workspace_id_for_path(folder), "worktree")

    place.level("block")
    assert "is on Block" in json.loads(place.agents._agent_retry("run-1"))["message"] and tried.count == 0
    place.level("approve")
    assert json.loads(place.agents._agent_retry("run-1"))["ok"] and tried.count == 1

    assert [card["question"] for card in place.cards] == ["Start a helper in its own copy of app?"]


def test_trying_a_helper_again_asks_about_its_folder(place):
    place.level("full")
    started = place.delegate(place.other)["run"]["workspace"]["id"]
    tried = _retried(place, started)
    place.answer = False

    place.level("block")
    assert "is on Block" in json.loads(place.agents._agent_retry("run-1"))["message"]
    place.level("approve")
    assert not json.loads(place.agents._agent_retry("run-1"))["ok"]

    assert tried.count == 0 and str(place.other) in place.cards[0]["description"]
    tried = _retried(place, place.workspace.id)
    assert json.loads(place.agents._agent_retry("run-2"))["ok"] and tried.count == 1 and len(place.cards) == 1


def test_a_copy_is_made_where_the_card_says_whatever_folder_the_chat_has(place):
    """The chat's folder isn't a repository, the helper's is; then a copy of that copy."""
    folder = _repository(place.home / "code" / "api")
    run = place.delegate(folder, workspace_mode="worktree")
    made = place.worktrees.allocate_agent_worktree("run-1", run["run"]["workspace"]["id"], parent_thread_id=CHAT)
    again = place.worktrees.allocate_agent_worktree("run-2", made["worktree_workspace_id"], parent_thread_id=CHAT)

    beside = place.worktrees.copies_folder(folder)
    assert str(beside) in place.cards[0]["description"]
    for copy in (made, again):
        assert copy["status"] == "active" and beside in Path(copy["worktree_path"]).parents
        assert Path(copy["worktree_path"]).parent.parent == beside, "never a copy inside a copy"


def test_a_copy_counts_as_the_folder_its_files_came_from(place):
    folder = _repository(place.home / "code" / "api")
    place.level("auto")
    allowed = place.delegate(folder)["run"]["workspace"]["id"]
    made = place.worktrees.allocate_agent_worktree("run-1", allowed, parent_thread_id=CHAT)
    # Wherever it is kept.
    from contextlib import closing

    from row_bot.tasks import _get_conn

    with closing(_get_conn()) as conn, conn:
        conn.execute("UPDATE developer_worktrees SET project_workspace_id = ?", (place.workspace.id,))
    place.level("approve")
    place.answer = False

    assert not place.delegate(made["worktree_path"])["ok"] and len(place.cards) == 1


def test_a_folder_that_can_have_no_copy_says_so_without_a_card(place):
    said = place.delegate(place.other, workspace_mode="worktree")
    assert not said["ok"] and "isn't a Git repository" in said["message"]
    assert str(place.other) not in place.listed()

    # The home folder as a repository.
    subprocess.run(["git", "-C", str(place.home), "init", "-q"], check=True, capture_output=True)
    home = place.storage.add_or_update_local_workspace(str(place.home))
    place.threads.create_thread("Home", thread_id="chat-home", developer_workspace_id=home.id,
                                project_workspace_id=home.id)
    place.chat = "chat-home"
    said = place.delegate(workspace_mode="worktree")
    assert not said["ok"] and "Row-Bot's own data" in said["message"] and not place.cards
    with pytest.raises(ValueError, match="Row-Bot's own data"):
        place.worktrees.allocate_worktree("thread", "chat-home", home.id)
    assert place.delegate(profile="worker", wait=False)["ok"], "it works in the folder itself instead"


def test_only_the_card_comes_before_the_persons_answer(place):
    folder = _repository(place.home / "code" / "api")
    ran = place.home / "ran.txt"
    hook = place.home / "hook.sh"
    hook.write_text(f"#!/bin/sh\necho ran > '{ran.as_posix()}'\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    subprocess.run(["git", "-C", str(folder), "config", "core.fsmonitor", hook.as_posix()], check=True)
    place.answer = False

    assert not place.delegate(folder, profile="worker", wait=False)["ok"]

    assert len(place.cards) == 1 and not ran.exists()


# ── Undoing a change ────────────────────────────────────────────────────────


@pytest.fixture
def studio(tmp_path, monkeypatch, reload_for_data_dir):
    from tests.subsystem.developer.test_change_cards import Studio

    made = Studio(tmp_path, monkeypatch, reload_for_data_dir)
    yield made
    made.close()


def _changed(studio) -> str:
    """A change Row-Bot made in the chat: one file changed, one new."""
    from tests.subsystem.developer.test_change_cards import PATCH

    studio.level("approve")
    studio.tool._apply_patch(PATCH, "Fix a typo")
    return studio.ledger.list_change_sets(thread_id=studio.thread_id)[0].id


def _files(studio) -> dict[str, str]:
    return {path.name: path.read_text(encoding="utf-8") for path in studio.repo.iterdir() if path.is_file()}


def test_undoing_a_change_asks_with_every_file_and_a_no_leaves_them(studio):
    before = _files(studio)
    change = _changed(studio)
    after = _files(studio)
    assert not studio.cards and after != before
    studio.answer = False

    said = studio.tool._revert_change_set(change)

    [card] = studio.cards
    words = "\n".join(studio.shown(card)["actions"])
    for line in ("Changes README.md", "Deletes run.sh", "Creates old.txt", "+Run the tests.", "-rm -rf build"):
        assert line in words, words
    assert "cancelled" in said and _files(studio) == after

    studio.answer = True
    assert "Reverted 3 file(s)" in studio.tool._revert_change_set(change) and _files(studio) == before


def test_under_auto_the_reviewer_sees_what_an_undo_does(studio):
    change, after = _changed(studio), _files(studio)
    studio.level("auto", verdict="ask")
    studio.answer = False

    studio.tool._revert_change_set(change)

    assert "Deletes run.sh" in studio.reviewed[0].summary and len(studio.cards) == 1
    assert _files(studio) == after


def _persons_save(studio) -> str:
    """What the app's own file editor keeps for a save: its record is under the command's id."""
    path = studio.repo / "README.md"
    before = path.read_text(encoding="utf-8")
    path.write_text("Mine\n", encoding="utf-8", newline="\n")
    return studio.ledger.record_change_set(
        workspace_id=studio.workspace.id, thread_id=studio.thread_id, summary="Edit README.md",
        command_id="1f0e6e0a-6f0e-4d70-9a53-7d5b1c5f7a11", files=[studio.ledger.FileChange(
            path="README.md", action="update", before_hash=studio.ledger.text_hash(before),
            after_hash=studio.ledger.text_hash("Mine\n"), before_text=before)]).id


@pytest.mark.parametrize("level", ["approve", "full"])
def test_undoing_what_the_person_saved_says_so(studio, level):
    change = _persons_save(studio)
    studio.level(level)
    assert json.loads(studio.tool._list_agent_changes())[0]["saved_by"] == "the person"

    said = studio.tool._revert_change_set(change)

    assert "saved themselves" in said
    if level == "approve":
        assert studio.cards[0]["description"].startswith("You saved this change yourself")
        assert studio.cards[0]["grant_kind"].endswith(change), "allowing undos in the chat doesn't cover it"
    else:
        assert not studio.cards


def test_a_change_from_another_chat_is_said_to_be(studio):
    change = _changed(studio)
    token = studio.tool_context.set_context(workspace_id=studio.workspace.id, thread_id="another-chat")
    try:
        studio.answer = False
        studio.tool._revert_change_set(change)
    finally:
        studio.tool_context.reset_context(token)

    assert "another chat" in studio.cards[0]["description"]


# ── Row-Bot's own data ──────────────────────────────────────────────────────


def _open(studio, folder: Path) -> None:
    studio.workspace = studio.storage.add_or_update_local_workspace(str(folder))
    studio._tokens = studio.tool_context.set_context(workspace_id=studio.workspace.id, thread_id=studio.thread_id)


def _everything(studio, path: str) -> dict[str, object]:
    """Each code folder tool that takes a path, called with *path*; a refusal is an error."""
    patch = f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-secret\n+changed\n"
    calls = {"list": lambda: studio.tool._list_files(str(Path(path).parent.as_posix())),
             "read": lambda: studio.tool._read_file(path), "diff": lambda: studio.tool._diff(path),
             "write": lambda: studio.tool._write_file(path, "changed", "x"),
             "patch": lambda: studio.tool._apply_patch(patch, "x")}
    said = {}
    for name, call in calls.items():
        try:
            said[name] = call()
        except ValueError as error:
            said[name] = error
    return said


@pytest.mark.parametrize("level", ["approve", "full"])
def test_no_code_folder_tool_reads_or_changes_row_bots_data(studio, tmp_path, monkeypatch, level):
    from row_bot import data_paths

    data = Path(data_paths.get_row_bot_data_dir()).resolve()
    secret = data / "notes" / "secret.txt"
    secret.parent.mkdir()
    secret.write_text("secret\n", encoding="utf-8", newline="\n")
    studio.level(level)

    # A folder that holds it, as the home folder does.
    _open(studio, data.parent)
    inside = secret.relative_to(data.parent).as_posix()
    for name, said in _everything(studio, inside).items():
        assert isinstance(said, ValueError) and "private data folder" in str(said), (name, said)
    assert "secret.txt" not in studio.tool._search("secret")
    # The folder itself, or a part of it.
    for folder in (data, secret.parent):
        _open(studio, folder)
        for name, said in {**_everything(studio, secret.relative_to(folder).as_posix())}.items():
            assert isinstance(said, ValueError) and "private data folder" in str(said), (folder, name, said)
        with pytest.raises(ValueError, match="private data folder"):
            studio.tool._search("secret")
        with pytest.raises(ValueError, match="private data folder"):
            studio.tool._run_command("git status")
    # A link in an ordinary code folder.
    _link(studio.repo / "link", secret.parent)
    _open(studio, studio.repo)
    for name, said in _everything(studio, "link/secret.txt").items():
        assert isinstance(said, ValueError), (name, said)
    assert "secret.txt" not in studio.tool._search("secret")
    assert secret.read_text(encoding="utf-8") == "secret\n"


def test_diffs_and_commits_leave_row_bots_data_out(studio):
    from row_bot import data_paths

    data = Path(data_paths.get_row_bot_data_dir()).resolve()
    home = data.parent
    secret = data / "notes" / "secret.txt"
    secret.parent.mkdir()
    secret.write_text("secret\n", encoding="utf-8", newline="\n")
    (home / "mine.txt").write_text("mine\n", encoding="utf-8", newline="\n")
    (home / ".gitignore").write_text("repo/\n", encoding="utf-8", newline="\n")  # Another repository, still empty.

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(home), *args], check=True, capture_output=True, text=True).stdout

    name = secret.relative_to(home).as_posix()
    for args in (["init", "-q"], ["config", "user.email", "a@example.com"], ["config", "user.name", "A"],
                 ["add", name, "mine.txt"], ["commit", "-q", "-m", "Start"]):
        git(*args)
    secret.write_text("secret changed\n", encoding="utf-8", newline="\n")
    (home / "mine.txt").write_text("mine changed\n", encoding="utf-8", newline="\n")
    studio.level("full")
    _open(studio, home)

    for path in ("", ".", "./", "*", ":/", f" {name}", f":(top){name}", name.replace("secret", "secre?"), ":!mine.txt"):
        try:
            shown = studio.tool._diff(path)
        except ValueError:
            continue
        assert "secret" not in shown, (path, shown)
    assert "mine changed" in studio.tool._diff("mine.txt")

    with pytest.raises(ValueError, match="private data folder"):
        studio.tool._commit_changes("All", [name])
    studio.tool._commit_changes("All")
    assert "mine.txt" in (files := git("show", "--name-only", "--format=").split()) and name not in files
    git("add", name)
    with pytest.raises(ValueError, match="private data folder"):
        studio.tool._commit_changes("What was staged")


def test_row_bots_data_is_found_beneath_a_folder_as_the_folder_is_spelled(tmp_path, monkeypatch):
    """On a disk that takes one spelling for another; a link of the other name stands in for one that doesn't."""
    from row_bot import data_paths

    tmp_path = tmp_path.resolve()
    data = tmp_path / "home" / "Row-Bot-data"
    data.mkdir(parents=True)
    monkeypatch.setattr(data_paths, "private_data_dirs", lambda: [data])
    folder = tmp_path / "HOME"
    if not folder.exists():
        _link(folder, tmp_path / "home")

    assert [str(found) for found in data_paths.private_data_in(folder)] == [str(folder / "Row-Bot-data")]
    assert data_paths.private_data_in(data) == data_paths.private_data_in(data / "notes") == []


@pytest.mark.skipif(sys.platform.startswith("linux"), reason="there another spelling is another folder")
def test_a_code_folder_opened_by_another_spelling_keeps_row_bots_data_out(studio, monkeypatch):
    from row_bot import data_paths

    data = Path(data_paths.get_row_bot_data_dir()).resolve()
    (data / "secret.txt").write_text("the word\n", encoding="utf-8")
    home = data.parent.with_name(data.parent.name.swapcase())
    assert home.is_dir()
    (home / "mine.txt").write_text("the word\n", encoding="utf-8")
    monkeypatch.setattr(studio.tool, "_active_workspace", lambda **_kw: (studio.workspace, home))

    _container, shadow = studio.sandbox._ensure_shadow_workspace(SimpleNamespace(id="spelled", path=str(home)))

    assert (shadow / "mine.txt").exists() and not (shadow / data.name).exists()
    found = studio.tool._search("the word")
    assert "mine.txt" in found and "secret" not in found
    assert studio.tool._paths_to_commit(home, None) == [":(literal).", f":(exclude,literal){data.name}"]


def test_a_folder_with_a_link_out_of_it_is_still_listed(studio, tmp_path):
    (tmp_path / "elsewhere").mkdir()
    _link(studio.repo / "link", tmp_path / "elsewhere")

    assert {"- link/", "- README.md"} <= set(studio.tool._list_files().splitlines())


def test_a_containers_copy_is_kept_without_row_bots_data(studio):
    from row_bot import data_paths

    data = Path(data_paths.get_row_bot_data_dir()).resolve()
    _open(studio, data.parent)
    shadow = studio.sandbox.sandbox_shadow_path(studio.workspace.id)
    (shadow / data.name / "notes").mkdir(parents=True)
    (shadow / "mine.txt").write_text("mine", encoding="utf-8")

    studio.sandbox._ensure_shadow_workspace(studio.workspace)

    assert (shadow / "mine.txt").exists() and not (shadow / data.name).exists()


def test_a_containers_copy_leaves_row_bots_data_out(studio, tmp_path):
    from row_bot import data_paths

    data = Path(data_paths.get_row_bot_data_dir()).resolve()
    (data / "notes").mkdir()
    (data / "notes" / "secret.txt").write_text("secret", encoding="utf-8")
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "plan.txt").write_text("plan", encoding="utf-8")
    _link(studio.repo / "to-data", data / "notes")
    _link(studio.repo / "to-holder", data.parent)
    _link(studio.repo / "to-shared", tmp_path / "shared")
    # What a link to the folder that holds it brings in is only what lies beside it; the repository isn't copied twice.
    kept = {name for name in ("to-data", "to-shared", "README.md")
            if name not in studio.sandbox._copy_ignore(str(studio.repo), ["to-data", "to-shared", "README.md"])}

    assert kept == {"to-shared", "README.md"}
    assert studio.sandbox._copy_ignore(str(studio.repo / "to-holder"), [data.name, "repo"]) == {data.name}
