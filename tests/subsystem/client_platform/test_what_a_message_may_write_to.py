"""A message goes on whatever became of its folder's content, and stops when what it may write to is not what it
was: another place, other permissions, another folder. And one that was refused goes again at most once (U113)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
import subprocess
import sys
import threading

import pytest

from tests.contracts.client_platform.test_headless_lifecycle import command, platform as platform
from tests.helpers.client_platform_fakes import ScriptedAgentStream, StreamBarrier, fixture_id
from tests.subsystem.client_platform.test_client_queue import _in_chat, _quit_once_reserved, completed, settle
from row_bot import conversation_resources as resources
from row_bot.application import client_queue
from row_bot.runtime import admissions

pytestmark = pytest.mark.subsystem

MODEL = {"provider_id": "fixture", "model_ref": "fixture/model"}


def _link(link, folder):
    if sys.platform == "win32":  # A junction needs no special rights.
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(folder)], check=True, capture_output=True)
    else:
        link.symlink_to(folder, target_is_directory=True)


class Folder:
    """conversation-a's code folder: a link to a real one, so it can also be led elsewhere."""

    def __init__(self, tmp_path, monkeypatch):
        from row_bot.application import conversation_writer, workspace_setup
        from row_bot.developer import storage
        from row_bot.developer.state import DeveloperWorkspace
        self.root = tmp_path
        for name in ("one", "other"):
            (tmp_path / name).mkdir()
        self.link = tmp_path / "folder"
        _link(self.link, tmp_path / "one")
        self.saved = DeveloperWorkspace(id="folder-a", name="Garden", path=str(self.link), approval_mode="approve",
                                        updated_at="first")
        self.shed = DeveloperWorkspace(id="folder-b", name="Shed", path=str(tmp_path / "other"), updated_at="first")
        self.gone = False
        monkeypatch.setattr(storage, "get_workspace", lambda identity: None if self.gone else {
            "folder-a": self.saved, "folder-b": self.shed}.get(identity))
        monkeypatch.setattr(workspace_setup, "generation_readiness", lambda *args: True)
        monkeypatch.setattr(conversation_writer, "writer_run", lambda *args, **kwargs: nullcontext(""))
        self.bound = resources.bind("conversation-a", "workspace", "folder-a", expected_revision="0", role="primary")

    def target(self, version):
        binding = self.bound.bindings[0]
        return {"kind": "workspace", "binding_id": binding.binding_id, "resource_id": binding.resource_id,
                "binding_revision": binding.revision, "resource_revision": version or self.saved.updated_at}

    def leads_elsewhere(self):
        if sys.platform == "win32":
            self.link.rmdir()
        else:
            self.link.unlink()
        _link(self.link, self.root / "other")

    def is_another(self):
        without = resources.unbind("conversation-a", self.bound.bindings[0].binding_id,
                                   expected_revision=self.bound.revision)
        resources.bind("conversation-a", "workspace", "folder-b", expected_revision=without.revision, role="primary")

    def is_gone(self):
        self.gone = True

    def is_away(self):
        (self.root / "one").rename(self.root / "unplugged")

    def is_back(self):
        (self.root / "unplugged").rename(self.root / "one")

    def change(self, what):
        if callable(what):
            what(self)
        else:
            for name, value in what.items():
                setattr(self.saved, name, value)
        self.saved.updated_at = "later"  # The version moves on with every change, the harmless ones too.


@pytest.fixture
def folder(platform, tmp_path, monkeypatch):
    return Folder(tmp_path, monkeypatch)


def send(platform, folder, *, version=None, label="message"):
    return platform.execute(
        owner_id="fixture-owner", idempotency_key=fixture_id(label + ":key"), target="conversation-a",
        command={**command("conversation.submit", label, {
            "submission_id": fixture_id(label), "text": "Make it blue", "model_selection": MODEL,
            "write_targets": [folder.target(version)]}), "expected_revision": folder.bound.revision})


STOPS = {
    "moved": {"path": "D:/another/place"},
    "its link leads elsewhere": Folder.leads_elsewhere,
    "another folder": Folder.is_another,
    "another repository": {"repo_url": "https://example.invalid/other.git"},
    "in a container now": {"execution_mode": "docker"},
    "the container's network": {"sandbox_network": "on"},
    "the container's image": {"sandbox_image": "another/image"},
    "the container's environment": {"sandbox_env_allowlist": ["TOKEN"]},
    "no longer trusted": {"trusted": False},
    "a stricter level of its own": {"approval_mode": "block"},
    "a looser level of its own": {"approval_mode": "full"},
}
GOES = {
    "only worked in": {},
    "another name": {"name": "Allotment"},
    "off the list": {"hidden": True},
    "another chat's origin": {"origin_conversation_id": "conversation-b", "default_thread_id": "conversation-b"},
}
CHANGES = [pytest.param(change, goes, id=name) for goes, some in ((False, STOPS), (True, GOES))
           for name, change in some.items()]


class Waiting:
    """A turn at work in the folder, sent as the page sends it, and "And then this" waiting behind it."""

    def __init__(self, platform, folder):
        self.platform, self.folder = platform, folder
        self.barrier = StreamBarrier()
        self.fake = ScriptedAgentStream(completed("first", self.barrier), completed("waiting"), completed("more"))
        self.went = threading.Event()

        def stream(text, *args, **kwargs):
            if text == "And then this":
                self.went.set()
            return self.fake.stream(text, *args, **kwargs)

        platform.stream_factory = stream
        self.first = send(platform, folder, label="first")
        assert self.barrier.entered.wait(10)
        client_queue.enqueue(platform, "conversation-a", fixture_id("waiting"), "And then this")

    def ends_its_turn(self):
        self.barrier.release.set()
        assert self.platform.registry.get(self.first["execution_id"]).producer_done.wait(10)
        return self

    @property
    def item(self):
        return next(item for item in settle(self.platform).items if item.id == fixture_id("waiting"))

    def press(self, shown=""):
        """The person presses Send now on it, as the page sends that."""
        item = self.item
        self.presses = getattr(self, "presses", 0) + 1
        return self.platform.execute(
            owner_id="fixture-owner", idempotency_key=fixture_id(f"press:{self.presses}"), target="conversation-a",
            command={**command("conversation.queue.dispatch", f"press-{self.presses}", {
                "submission_id": item.id, "expected_queue_revision": item.revision,
                **({"shown": shown} if shown else {})}),
                "expected_revision": str(self.platform._metadata("conversation-a")["client_revision"])})

    def stays(self):
        assert self.item.state == "paused" and self.item.editable
        assert not self.went.is_set() and len(self.fake.calls) == 1


@pytest.mark.parametrize(("change", "goes"), CHANGES)
def test_a_waiting_message(platform, folder, change, goes):
    waiting = Waiting(platform, folder)
    folder.change(change)
    waiting.ends_its_turn()
    if goes:
        assert waiting.went.wait(10)
    else:
        waiting.stays()
        assert waiting.item.stopped


def test_a_waiting_message_kept_by_an_older_row_bot_is_held_to_the_version_it_knew(platform, folder, monkeypatch):
    real = client_queue.freeze_context
    monkeypatch.setattr(client_queue, "freeze_context", lambda *args, **kwargs: {
        key: value for key, value in real(*args, **kwargs).items() if key != "write_places"})
    waiting = Waiting(platform, folder)
    folder.change({})
    waiting.ends_its_turn().stays()
    assert (waiting.item.stopped.reason, waiting.item.stopped.shown) == ("unknown", "")


TOLD = {
    "moved": ("folder", "folder", "place"),
    "its link leads elsewhere": ("leads_to", "one", "other"),
    "another repository": ("repository", "", "https://example.invalid/other.git"),
    "in a container now": ("runs", "local", "docker"),
    "the container's network": ("network", "off", "on"),
    "the container's environment": ("environment", "", "TOKEN"),
    "a stricter level of its own": ("level", "approve", "block"),
    "a looser level of its own": ("level", "approve", "full"),
}


@pytest.mark.parametrize("name", TOLD)
def test_a_stopped_message_says_what_changed_and_goes_when_the_person_presses_send_on_it(platform, folder, name):
    waiting = Waiting(platform, folder)
    if name == "moved":
        (folder.root / "new" / "place").mkdir(parents=True)
        folder.change({"path": str(folder.root / "new" / "place")})
    else:
        folder.change(STOPS[name])
    waiting.ends_its_turn().stays()
    stopped = waiting.item.stopped
    part, before, now = TOLD[name]
    told = {change.part: change for change in stopped.changes}[part]
    assert stopped.reason == "changed" and told.folder == "Garden"
    assert told.before.endswith(before) and told.now.endswith(now)
    # A page gets enough of a place to tell it apart, never the whole path.
    assert str(folder.root) not in told.before + told.now
    with pytest.raises(ValueError, match="^resource_target_changed$"):
        waiting.press()  # From a page that hasn't shown what changed.
    waiting.stays()
    waiting.press(waiting.item.stopped.shown)
    assert waiting.went.wait(10)


def test_a_press_counts_only_for_what_was_shown(platform, folder):
    waiting = Waiting(platform, folder)
    folder.change({"sandbox_network": "ask"})
    waiting.ends_its_turn()
    shown = waiting.item.stopped.shown
    folder.change({"sandbox_network": "on"})
    with pytest.raises(ValueError, match="^resource_target_changed$"):
        waiting.press(shown)
    waiting.stays()
    assert [(change.before, change.now) for change in waiting.item.stopped.changes] == [("off", "on")]
    waiting.press(waiting.item.stopped.shown)
    assert waiting.went.wait(10)


def test_the_folder_is_compared_as_the_turn_starts_not_only_as_the_button_is_pressed(platform, folder, monkeypatch):
    from row_bot.application import attachment_context
    waiting = Waiting(platform, folder)
    folder.change({"sandbox_network": "ask"})
    waiting.ends_its_turn()
    real = attachment_context.prepared_attachments

    @contextmanager
    def meanwhile(*args, **kwargs):
        folder.change({"sandbox_network": "on"})
        with real(*args, **kwargs) as value:
            yield value

    monkeypatch.setattr(attachment_context, "prepared_attachments", meanwhile)
    receipt = waiting.press(waiting.item.stopped.shown)
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    assert not waiting.went.is_set()


def test_a_press_sends_one_message_and_leaves_the_next_waiting(platform, folder):
    waiting = Waiting(platform, folder)
    client_queue.enqueue(platform, "conversation-a", fixture_id("after"), "And after that")
    folder.change({"sandbox_network": "on"})
    waiting.ends_its_turn()
    receipt = waiting.press(waiting.item.stopped.shown)
    assert waiting.went.wait(10)
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    after = next(item for item in settle(platform).items if item.id == fixture_id("after"))
    assert after.state == "paused" and after.stopped.reason == "changed"
    assert len(waiting.fake.calls) == 2


def test_a_message_written_while_an_accepted_one_works_goes_after_it(platform, folder):
    waiting = Waiting(platform, folder)
    folder.change({"sandbox_network": "on"})
    waiting.ends_its_turn()
    slow, next_one = StreamBarrier(), StreamBarrier()
    later = ScriptedAgentStream(completed("accepted", slow), completed("written-meanwhile", next_one))
    platform.stream_factory = later.stream
    receipt = waiting.press(waiting.item.stopped.shown)
    assert slow.entered.wait(10)
    client_queue.enqueue(platform, "conversation-a", fixture_id("meanwhile"), "One more")
    slow.release.set()
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    try:
        assert next_one.entered.wait(10)
    finally:
        next_one.release.set()
        settle(platform)


def test_a_press_does_not_outlive_a_stop_before_the_message_reached_the_chat(platform, folder, monkeypatch):
    waiting = Waiting(platform, folder)
    folder.change({"sandbox_network": "on"})
    waiting.ends_its_turn()
    item = waiting.item
    _quit_once_reserved(platform, monkeypatch, submission_id=item.id, expected_revision=item.revision,
                        shown=item.stopped.shown)
    platform.registry.server_epoch = "restart-one"
    admissions.recover("restart-one")
    waiting.stays()  # It waits again (#2132), and still says why it stopped.
    assert waiting.item.stopped.reason == "changed"
    with pytest.raises(ValueError, match="^resource_target_changed$"):
        waiting.press()
    waiting.press(waiting.item.stopped.shown)
    assert waiting.went.wait(10)
    settle(platform)
    assert _in_chat(item.id) == 1


@pytest.mark.parametrize("how", ["ends its turn", "a follow-up", "an older press"])
def test_only_the_persons_press_sends_a_stopped_message(platform, folder, how):
    waiting = Waiting(platform, folder)
    folder.change({"sandbox_network": "on"})
    waiting.ends_its_turn()
    if how == "a follow-up":  # Row-Bot's own look for the next message never takes one that stopped.
        assert client_queue.dispatch(platform, "conversation-a", automatic=True,
                                     shown=waiting.item.stopped.shown) is None
    elif how == "an older press":
        with pytest.raises(ValueError, match="^resource_target_changed$"):
            waiting.press("0" * 64)
    waiting.stays()


@pytest.mark.parametrize(("change", "reason"), [
    ({"trusted": False}, "untrusted"),
    ({"trusted": False, "sandbox_network": "on"}, "untrusted"),
    (Folder.is_another, "another"),
    (Folder.is_gone, "deleted"),
    (Folder.is_away, "missing"),
], ids=["not trusted", "not trusted and more", "another folder", "gone", "its drive is away"])
def test_a_folder_the_message_may_not_use_takes_no_press(platform, folder, change, reason):
    waiting = Waiting(platform, folder)
    folder.change({"sandbox_network": "on"})  # Something the person could have accepted, had it been all.
    seen = resources.write_scope(folder.bound.bindings[0])
    folder.change(change)
    waiting.ends_its_turn()
    stopped = waiting.item.stopped
    assert (stopped.reason, stopped.shown) == (reason, "")
    for shown in ("", seen):
        with pytest.raises(ValueError, match="^resource_"):
            waiting.press(shown)
    waiting.stays()


def test_a_folder_whose_drive_is_away_is_never_the_same_until_it_is_back(platform, folder):
    waiting = Waiting(platform, folder)
    folder.is_away()
    waiting.ends_its_turn().stays()
    assert waiting.item.stopped.reason == "missing"
    assert resources.write_scope(folder.bound.bindings[0]) == ""
    folder.is_back()
    assert waiting.item.stopped is None
    waiting.press()
    assert waiting.went.wait(10)


def test_a_page_reading_the_folder_never_makes_a_turn_miss_it(platform, folder, monkeypatch):
    """Pages look at the same folder all the time: also as a turn ends and the message waiting behind it starts."""
    isdir, looks, over = resources.os.path.isdir, [], threading.Event()

    def slow(path):
        if path != folder.saved.path:
            return isdir(path)
        looks.append(path)
        over.wait(0.3)  # A disk that takes its time, well within the limit.
        return isdir(path)

    waiting = Waiting(platform, folder)
    monkeypatch.setattr(resources.os.path, "isdir", slow)
    binding, scopes = folder.bound.bindings[0], []

    def page():
        while not over.is_set():
            scopes.append(resources.write_scope(binding))
            client_queue.read_queue(platform, "conversation-a", waiting=True)

    with ThreadPoolExecutor(8) as pages:
        reading = [pages.submit(page) for _ in range(8)]
        try:
            waiting.ends_its_turn()
            assert waiting.went.wait(20)
        finally:
            over.set()
        assert all(page.result(20) is None for page in reading)
    assert set(scopes) == {resources.write_scope(binding)} and "" not in scopes
    assert len(looks) < len(scopes)  # One look for all who ask while it is out.


def test_only_a_look_past_its_limit_answers_at_once(folder, monkeypatch):
    import time
    answers, binding = threading.Event(), folder.bound.bindings[0]
    monkeypatch.setattr(resources, "_LOOK_SECONDS", 1.0)
    monkeypatch.setattr(resources.os.path, "isdir", lambda path: answers.wait(20))
    started = time.monotonic()
    with ThreadPoolExecutor(4) as readers:
        assert not any(place["leads_to"] for place in readers.map(resources.write_place, [binding] * 4))
    asked = time.monotonic()
    assert asked - started >= 1
    assert resources.write_place(binding)["leads_to"] is None
    assert time.monotonic() - asked < 0.5
    answers.set()


@pytest.mark.parametrize("meanwhile", ["nothing else", "other settings"])
def test_a_new_message_to_a_folder_whose_disk_was_asleep_goes_when_all_else_is_the_same(
        platform, folder, monkeypatch, meanwhile):
    from row_bot.application import attachment_context
    real, isdir = attachment_context.prepared_attachments, resources.os.path.isdir
    awake = threading.Event()
    monkeypatch.setattr(resources, "_LOOK_SECONDS", 0.2)
    monkeypatch.setattr(resources.os.path, "isdir", lambda path: isdir(path) and (
        path != folder.saved.path or awake.wait(20)))

    @contextmanager
    def wakes(*args, **kwargs):
        looks = list(resources._LOOKS.values())
        awake.set()
        assert all(look.over.wait(10) for look in looks)
        monkeypatch.setattr(resources, "_LOOK_SECONDS", 10)
        if meanwhile == "other settings":
            folder.change({"sandbox_network": "on"})
        with real(*args, **kwargs) as value:
            yield value

    with monkeypatch.context() as patch:
        patch.setattr(attachment_context, "prepared_attachments", wakes)
        if meanwhile == "other settings":
            fake = ScriptedAgentStream(completed("asleep"))
            platform.stream_factory = fake.stream
            receipt = send(platform, folder)
            assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
            assert not fake.calls
            return
        waiting = Waiting(platform, folder)
    # What was written behind it waits on the place found since, and goes on.
    waiting.ends_its_turn()
    assert waiting.went.wait(10)


def test_a_waiting_message_written_when_the_folder_could_not_be_found_says_where_it_leads_now(platform, folder):
    folder.is_away()
    waiting = Waiting(platform, folder)
    folder.is_back()
    waiting.ends_its_turn().stays()
    change, = waiting.item.stopped.changes
    assert (waiting.item.stopped.reason, change.part, change.before) == ("changed", "leads_to", "")
    assert change.now.endswith("one")
    waiting.press(waiting.item.stopped.shown)
    assert waiting.went.wait(10)


def test_a_repositorys_sign_in_is_never_kept_or_shown(folder):
    folder.change({"repo_url": "https://person:secret@example.invalid/garden.git?token=secret"})
    place = resources.write_place(folder.bound.bindings[0])
    assert place["repo_url"] == "https://example.invalid/garden.git"


@pytest.mark.parametrize(("change", "goes"), CHANGES)
def test_a_message_just_taken(platform, folder, monkeypatch, change, goes):
    from row_bot.application import attachment_context
    real = attachment_context.prepared_attachments

    @contextmanager
    def meanwhile(*args, **kwargs):
        folder.change(change)
        with real(*args, **kwargs) as value:
            yield value

    monkeypatch.setattr(attachment_context, "prepared_attachments", meanwhile)
    fake = ScriptedAgentStream(completed("taken"))
    platform.stream_factory = fake.stream
    receipt = send(platform, folder)
    assert platform.registry.get(receipt["execution_id"]).producer_done.wait(10)
    assert len(fake.calls) == (1 if goes else 0)


def test_the_page_can_tell_a_folder_that_writes_elsewhere_from_one_with_new_content(folder):
    def scope():
        return resources.write_scope(folder.bound.bindings[0])

    before = scope()
    folder.change({"name": "Allotment"})
    assert scope() == before
    folder.change({"sandbox_network": "on"})
    assert scope() != before
    assert str(folder.root) not in scope()  # It says that it changed, never where the folder is.


def test_two_tabs_sending_one_refused_message_again_at_once_send_it_once(platform, folder):
    barrier = StreamBarrier()
    fake = ScriptedAgentStream(completed("message", barrier))
    platform.stream_factory = fake.stream
    with pytest.raises(ValueError, match="^resource_revision_conflict$"):
        send(platform, folder, version="old")
    together = threading.Barrier(8)

    def tab(number):
        together.wait(10)
        try:
            # Half of them read the version it has now, half are behind once more.
            return send(platform, folder, version=None if number % 2 else f"old-{number}")["status"]
        except ValueError as refused:
            return str(refused)

    with ThreadPoolExecutor(8) as tabs:
        answers = list(tabs.map(tab, range(8)))
    try:
        assert "accepted" in answers
        assert set(answers) <= {"accepted", "admitting", "idempotency_mismatch", "resource_revision_conflict"}
        assert barrier.entered.wait(10)
    finally:
        running = platform.registry.active("conversation-a")
        barrier.release.set()
    assert all(item.producer_done.wait(10) for item in running)
    assert len(fake.calls) == 1


class Stops(BaseException):
    """Row-Bot's process ends here: nothing after it runs and no refusal is written."""


@pytest.mark.parametrize("when", ["before its turn began", "after its turn began"])
def test_a_message_the_server_stopped_on_never_goes_again_by_itself(platform, folder, monkeypatch, when):
    fake = ScriptedAgentStream(completed("message"))
    platform.stream_factory = fake.stream
    with pytest.raises(ValueError, match="^resource_revision_conflict$"):
        send(platform, folder, version="old")
    start, begun = platform._start, []

    def stops(*args, **kwargs):
        if when == "after its turn began":
            begun.append(start(*args, **kwargs)["execution_id"])
        raise Stops

    with monkeypatch.context() as patch:
        patch.setattr(platform, "_start", stops)
        with pytest.raises(Stops):
            send(platform, folder)
    assert all(platform.registry.get(turn).producer_done.wait(10) for turn in begun)
    ran = len(fake.calls)
    assert ran == (1 if when == "after its turn began" else 0)
    folder.saved.updated_at = "later"
    with pytest.raises(ValueError, match="^idempotency_mismatch$"):
        send(platform, folder)
    # The next start decides what became of it; the id stays that one message's for good.
    admissions.recover("the-next-start")
    with pytest.raises(ValueError, match="^idempotency_mismatch$"):
        send(platform, folder)
    assert len(fake.calls) == ran


def test_a_message_refused_for_anything_but_a_version_never_goes_again_under_its_id(platform, folder):
    fake = ScriptedAgentStream(completed("message"))
    platform.stream_factory = fake.stream
    folder.gone = True
    with pytest.raises(ValueError, match="^resource_unavailable$"):
        send(platform, folder)
    folder.gone = False
    folder.saved.updated_at = "later"
    with pytest.raises(ValueError, match="^idempotency_mismatch$"):
        send(platform, folder)
    assert not fake.calls
