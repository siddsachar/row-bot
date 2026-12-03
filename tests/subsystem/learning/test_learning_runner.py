"""The quiet-hours runner and the resource lease (L2a).

Training starts only in quiet hours (Dream Cycle's), after Dream, with Train during quiet
hours on, on this computer, with an engine and a job, and only when nothing heavy runs and
nobody used Row-Bot for a few minutes; a run paused after Train now continues as soon as the
computer is free; stopped runs wait for the person. Until L2b and L2c there is no engine or
dataset, and the runner says so. The lease reads chats (local or cloud), workflows, document
reading, Dream and the person's activity, and Dream waits while training holds it."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from row_bot.learning import lease as lease_module
from row_bot.learning.lease import LeaseState, ResourceLease
from row_bot.learning.runner import DREAM_GRACE_SECONDS, LearningRunner, QuietHours
from row_bot.learning.store import LearningStore
from row_bot.learning.training import planner as planner_module
from row_bot.learning.training import recipes
from row_bot.learning.training.dataset import DatasetSummary
from row_bot.learning.training.supervisor import TrainingSupervisor
from tests.fixtures.learning import FakeDataset, FakeEngine, FakeLease, save_learning_settings

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

NIGHT = datetime(2026, 10, 16, 2, 30)  # inside the default quiet hours, 1:00–5:00
DAY = datetime(2026, 10, 16, 14, 0)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def setup(learning_on, clock):
    save_learning_settings(learning_on, train_in_quiet_hours=True)  # off by default (O195)
    LearningStore(learning_on).create()
    when = Clock(NIGHT)
    lease = FakeLease()
    engine = FakeEngine()
    supervisor = TrainingSupervisor(root=learning_on, clock=clock, engine=engine, dataset=FakeDataset(),
                                    lease=lease, start_threads=False)
    runner = LearningRunner(supervisor, root=learning_on, hours=QuietHours(learning_on, now=when))
    found = SimpleNamespace(root=learning_on, when=when, lease=lease, engine=engine, supervisor=supervisor,
                            runner=runner)
    yield found
    supervisor.shutdown()
    supervisor.wait_idle(15)


def _journal(root, moment: datetime) -> None:
    (root / "dream_journal.json").write_text(json.dumps([{"timestamp": moment.isoformat(), "summary": "ok"}]),
                                             encoding="utf-8")


def _plan(setup):
    return setup.supervisor.jobs.plan(steps_total=10, checkpoint_every=5)


def test_with_no_engine_or_no_data_the_runner_finds_nothing_to_do_and_says_why(setup):
    setup.engine.is_ready = False
    assert (setup.runner.status().state, setup.runner.status().reason) == ("nothing_to_do", "no_engine")
    setup.engine.is_ready = True
    assert setup.runner.status().reason == "no_data"
    save_learning_settings(setup.root, train_in_quiet_hours=False)
    assert setup.runner.status().reason == "train_off"
    save_learning_settings(setup.root, train_in_quiet_hours=True, train_where="hugging_face")
    assert setup.runner.status().reason == "hugging_face"
    assert setup.runner.check().state == "nothing_to_do"
    assert setup.engine.commands == []


def test_a_planned_run_waits_for_quiet_hours_and_dream_then_starts(setup):
    _plan(setup)
    setup.when.now = DAY
    assert (setup.runner.status().state, setup.runner.status().reason) == ("scheduled", "quiet_hours")
    setup.when.now = datetime(2026, 10, 16, 1, 20)  # 20 minutes in; Dream hasn't run tonight
    assert setup.runner.status().reason == "after_dream"
    _journal(setup.root, datetime(2026, 10, 15, 1, 40))  # last night's Dream doesn't count
    assert setup.runner.status().reason == "after_dream"
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    assert (setup.runner.status().state, setup.runner.status().reason) == ("scheduled", "now")
    setup.lease.set(since_activity=60.0)  # someone used Row-Bot a minute ago
    assert (setup.runner.status().state, setup.runner.status().reason) == ("waiting", "in_use")
    setup.lease.set(since_activity=600.0)
    assert setup.runner.check().state == "training"
    job = setup.supervisor.wait_for(lambda job: job.state == "running")
    assert job.trigger == "quiet_hours"
    assert setup.runner.status().state == "training"


def test_dream_running_holds_training_back_and_an_overdue_dream_does_not(setup, monkeypatch):
    _plan(setup)
    dream = SimpleNamespace(is_dreaming=lambda: True)
    monkeypatch.setitem(sys.modules, "row_bot.dream_cycle", dream)
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    assert setup.runner.status().reason == "after_dream"
    dream.is_dreaming = lambda: False
    (setup.root / "dream_journal.json").unlink()
    setup.when.now = datetime(2026, 10, 16, 1, 0) + timedelta(seconds=DREAM_GRACE_SECONDS)
    assert setup.runner.status().reason == "now"
    (setup.root / "dream_config.json").write_text(json.dumps({"enabled": False}), encoding="utf-8")
    setup.when.now = datetime(2026, 10, 16, 1, 5)
    assert setup.runner.status().reason == "now"  # Dream is off: nothing to wait for


def test_quiet_hours_that_wrap_midnight(setup):
    (setup.root / "dream_config.json").write_text(json.dumps({"window_start": 23, "window_end": 3}),
                                                  encoding="utf-8")
    hours = setup.runner.hours
    for moment, inside in ((datetime(2026, 10, 16, 23, 30), True), (datetime(2026, 10, 17, 2, 0), True),
                           (datetime(2026, 10, 17, 3, 0), False), (datetime(2026, 10, 16, 12, 0), False)):
        setup.when.now = moment
        assert hours.inside() is inside
    setup.when.now = datetime(2026, 10, 17, 0, 30)
    assert hours.started_at() == datetime(2026, 10, 16, 23, 0)


def test_a_run_paused_after_train_now_continues_once_the_computer_is_free_at_any_hour(setup):
    job = _plan(setup)
    setup.when.now = DAY
    setup.supervisor.train_now(job.id)
    setup.supervisor.wait_for(lambda job: job.state == "running")
    setup.supervisor.live_worker().advance(5)
    setup.supervisor.wait_for(lambda job: job.steps_done == 5)
    setup.lease.set(chat_cloud=True)
    setup.supervisor.watch()
    setup.supervisor.live_worker().advance(1)
    job = setup.supervisor.wait_for(lambda job: job.state == "paused")
    assert setup.supervisor.wait_idle(10)
    setup.lease.set(since_activity=30.0)
    assert (setup.runner.check().state, setup.runner.status().reason) == ("waiting", "in_use")
    setup.lease.set(since_activity=900.0)
    assert setup.runner.check().state == "training"
    job = setup.supervisor.wait_for(lambda job: job.state == "running")
    assert job.steps_done == 6


def test_training_waits_while_another_app_holds_the_graphics_cards_memory(setup):
    job = _plan(setup)
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    setup.lease.set(since_activity=900.0)
    card = {"free": False}  # a local model still loaded in Ollama, say (L2c)
    setup.supervisor.gpu_free = lambda: card["free"]

    assert (setup.runner.status().state, setup.runner.status().reason) == ("waiting", "gpu_busy")
    assert (setup.runner.check().state, setup.runner.check().reason) == ("waiting", "gpu_busy")
    assert setup.engine.commands == [] and setup.supervisor.jobs.get(job.id).state == "planned"
    setup.when.now = DAY
    waiting = setup.supervisor.train_now(job.id)  # Train now waits for the card too
    assert waiting.state == "waiting" and setup.engine.commands == []

    card["free"] = True
    setup.supervisor.watch()
    assert setup.supervisor.wait_for(lambda job: job.state == "running").trigger == "train_now"


class Card:
    """The graphics card with Row-Bot's own chat model still loaded (Ollama keeps it half an hour after a chat),
    and ``local_release``'s guard: nothing is released while training holds the card."""

    def __init__(self) -> None:
        self.own_model = True
        self.other_app = False
        self.asked: list[bool] = []  # whether training held the card when Row-Bot asked its model to go

    def free(self) -> bool:
        return not self.own_model and not self.other_app

    def release(self) -> bool:
        self.asked.append(lease_module.training_holds())
        if lease_module.training_holds() or not self.own_model:
            return False
        self.own_model = False
        return True


def _card(setup) -> Card:
    card = Card()
    setup.supervisor.gpu_free = card.free
    setup.supervisor.release_idle = card.release
    return card


def test_train_now_frees_row_bots_own_idle_chat_model_before_training_takes_the_card(setup):
    # L-2: after one chat on a local model, Train now waited half an hour for Ollama's keep-alive.
    job = _plan(setup)
    setup.when.now = DAY
    card = _card(setup)

    started = setup.supervisor.train_now(job.id)

    assert started.state == "preparing" and setup.supervisor.wait_for(lambda job: job.state == "running")
    # Released before training held the card: the release's own guard would skip it afterwards.
    assert card.asked == [False] and lease_module.training_holds()


def test_train_now_releases_through_local_release_before_training_holds_the_card(setup, monkeypatch):
    # local_release gives nothing back while Learning's lease says training_holds() (#1181), so Train now's release
    # has to run before training claims the card. This goes through the real release with a fake Ollama.
    from row_bot import local_release, models
    from row_bot.local_runtime import server
    from row_bot.runtime import executions

    loaded = ["qwen3.8:27b"]
    held_when_unloaded: list[bool] = []

    def ollama(path, payload=None, *, timeout=4.0):
        if path == "/api/ps":
            return {"models": [{"name": name} for name in loaded]}
        held_when_unloaded.append(lease_module.training_holds())
        loaded.remove(payload["model"])
        return {}

    monkeypatch.setattr(models, "_ollama_http_json", ollama)
    monkeypatch.setattr(models, "get_current_model", lambda: "model:ollama:qwen3.8:27b")
    monkeypatch.setattr(server, "loaded", lambda: [])
    monkeypatch.setattr(executions, "generation_registry", SimpleNamespace(active=lambda: ()))
    local_release._forget()
    try:
        with local_release.answering("ollama", "qwen3.8:27b"):  # one chat on Row-Bot's own local model, now done
            pass
        job = _plan(setup)
        setup.when.now = DAY
        setup.supervisor.gpu_free = lambda: not loaded
        setup.supervisor.release_idle = None  # the real release

        assert setup.supervisor.train_now(job.id).state == "preparing"
        assert held_when_unloaded == [False] and loaded == []

        loaded.append("qwen3.8:27b")  # the person chats on it again while it trains
        assert lease_module.training_holds() and local_release.release_idle_models() == []
        assert loaded == ["qwen3.8:27b"]
    finally:
        local_release._forget()


def test_train_now_never_frees_a_model_while_a_chat_is_answered(setup):
    job = _plan(setup)
    setup.when.now = DAY
    card = _card(setup)
    setup.lease.set(chat_local=True)

    assert setup.supervisor.train_now(job.id).state == "waiting"
    assert card.asked == [] and card.own_model
    setup.lease.set(since_activity=30.0)  # the chat ended; the person is still here
    assert (setup.runner.check().state, setup.runner.status().reason) == ("waiting", "gpu_busy")
    assert card.asked == [] and setup.engine.commands == []

    setup.lease.set(since_activity=900.0)  # nobody has used Row-Bot for a few minutes: Train now's run goes on
    assert setup.runner.check().state == "training"
    assert card.asked == [False]


def test_a_train_now_run_paused_for_a_chat_continues_once_the_person_is_done(setup):
    # L-2: it paused for the chat, then waited on the chat's model for half an hour ("paused while you use
    # Row-Bot"). Once nobody has used Row-Bot for a few minutes, Row-Bot's own model goes and it continues.
    job = _plan(setup)
    setup.when.now = DAY
    card = _card(setup)
    card.own_model = False
    setup.supervisor.train_now(job.id)
    setup.supervisor.wait_for(lambda job: job.state == "running")
    setup.lease.set(chat_local=True)
    card.own_model = True  # the chat loads its model
    setup.supervisor.watch()
    setup.supervisor.wait_for(lambda job: job.state == "paused")
    assert setup.supervisor.wait_idle(10)

    setup.lease.set(since_activity=60.0)
    assert (setup.runner.check().state, setup.runner.status().reason) == ("waiting", "in_use")
    setup.lease.set(since_activity=900.0)
    assert setup.runner.status().reason == "gpu_busy"  # what the view says until the runner's next pass
    assert setup.runner.check().state == "training"
    assert card.asked == [False]


def test_automatic_training_keeps_the_quiet_hours_rule_for_row_bots_own_model(setup, monkeypatch):
    # O51 is unchanged: an automatic run never frees the card this way (only after half an hour, in quiet hours).
    from row_bot.learning.training import hardware

    monkeypatch.setattr(hardware, "gpu_memory", lambda **_kwargs: None)  # never the real nvidia-smi
    _plan(setup)
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    setup.lease.set(since_activity=900.0)
    card = _card(setup)

    assert (setup.runner.check().state, setup.runner.status().reason) == ("waiting", "gpu_busy")
    assert card.asked == [] and card.own_model


def test_training_waits_while_other_apps_hold_the_computers_memory(setup):
    # O105: Windows charges what a run holds on the card to RAM and virtual memory too; Row-Bot waits for
    # that memory and never closes another app.
    job = _plan(setup)
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    setup.lease.set(since_activity=900.0)
    memory = {"free": False}
    setup.supervisor.gpu_free = lambda: True
    setup.supervisor.memory_free = lambda: memory["free"]

    assert (setup.runner.status().state, setup.runner.status().reason) == ("waiting", "memory_busy")
    assert (setup.runner.check().state, setup.runner.check().reason) == ("waiting", "memory_busy")
    assert setup.engine.commands == [] and setup.supervisor.jobs.get(job.id).state == "planned"
    setup.when.now = DAY
    waiting = setup.supervisor.train_now(job.id)  # Train now waits for the memory too
    assert waiting.state == "waiting" and setup.engine.commands == []

    memory["free"] = True
    setup.supervisor.watch()
    assert setup.supervisor.wait_for(lambda job: job.state == "running").trigger == "train_now"


def test_train_now_waiting_for_a_chat_starts_once_it_ends_even_after_a_restart(setup):
    job = _plan(setup)
    setup.when.now = DAY
    setup.supervisor.jobs.move(job.id, "waiting", reason="train_now", trigger="train_now")  # then Row-Bot restarted
    setup.lease.set(chat_cloud=True)
    assert (setup.runner.check().state, setup.runner.status().reason) == ("waiting", "chat")
    assert setup.engine.commands == []
    setup.lease.set(since_activity=20.0)  # the chat ended; Train now doesn't wait for quiet
    assert setup.runner.check().state == "training"
    assert setup.supervisor.wait_for(lambda job: job.state == "running").trigger == "train_now"


def test_runs_stopped_for_the_person_wait_for_them_and_failures_show_their_reason(setup):
    job = _plan(setup)
    moved = setup.supervisor.jobs.move(job.id, "preparing")
    moved = setup.supervisor.jobs.move(moved.id, "paused", pause_reason="app_closed")
    assert (setup.runner.check().state, setup.runner.status().reason) == ("held", "app_closed")
    assert setup.engine.commands == []
    moved = setup.supervisor.jobs.move(moved.id, "failed", error_code="out_of_gpu_memory")
    assert (setup.runner.status().state, setup.runner.status().reason) == ("failed", "out_of_gpu_memory")


@pytest.mark.parametrize("state", ["off", "paused"])
def test_nothing_starts_while_learning_is_off_or_paused(setup, state):
    _plan(setup)
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    if state == "off":
        save_learning_settings(setup.root, enabled=False)
    else:
        save_learning_settings(setup.root, paused=True)
    assert setup.runner.check().state in ("off", "paused")
    assert setup.engine.commands == [] and setup.supervisor.training() is False


# ── The lease ───────────────────────────────────────────────────────────────


def test_the_lease_reads_chats_by_where_their_model_runs_and_the_other_holders():
    handles = [SimpleNamespace(model_ref="model:ollama:qwen3.5:2b")]
    flags = {"workflows": False, "indexing": False, "dreaming": False}
    calls = {"indexing": 0}

    def indexing() -> bool:
        calls["indexing"] += 1
        return flags["indexing"]

    ticks = [0.0]
    lease = ResourceLease(
        generations=lambda: list(handles), is_local=lambda ref: ref.startswith("model:ollama:"),
        workflows=lambda: flags["workflows"], indexing=indexing, dreaming=lambda: flags["dreaming"],
        since_activity=lambda: 400.0, clock=lambda: ticks[0],
    )
    state = lease.read()
    assert state.chat_local and not state.chat_cloud and state.busy and state.holder == "chat"
    handles[0] = SimpleNamespace(model_ref="model:openai:gpt-5.6-sol")
    state = lease.read()
    assert state.chat_cloud and not state.chat_local
    handles.clear()
    flags.update(workflows=True)
    assert lease.read().holder == "workflow"
    flags.update(workflows=False, dreaming=True)
    assert lease.read().holder == "dream"
    flags.update(dreaming=False, indexing=True)
    assert lease.read().indexing is False  # read at most every few seconds
    ticks[0] = 6.0
    assert lease.read().holder == "indexing"
    assert calls["indexing"] == 2
    assert LeaseState(since_activity=400.0).free and not LeaseState(since_activity=60.0).free
    assert LeaseState(since_activity=None).free  # unknown activity doesn't block training


def test_a_chat_whose_model_is_unknown_counts_as_local_so_training_stops_for_it(monkeypatch):
    monkeypatch.setattr(lease_module, "_default_model_ref", lambda: "")
    assert lease_module.model_is_local("") is False  # no model chosen: no chat can run
    monkeypatch.setattr(lease_module, "_default_model_ref", lambda: "model:ollama:qwen3.5:2b")
    assert lease_module.model_is_local("") is True  # the default model is local
    assert lease_module.model_is_local("model:ollama:qwen3:8b") is True


def test_dream_waits_while_training_holds_the_lease(monkeypatch):
    import row_bot.dream_cycle as dream_cycle
    from row_bot.runtime import executions

    monkeypatch.setattr(dream_cycle, "is_enabled", lambda: True)
    monkeypatch.setattr(dream_cycle, "_already_ran_today", lambda: False)
    monkeypatch.setattr(dream_cycle, "_in_dream_window", lambda: True)
    monkeypatch.setattr(dream_cycle, "_is_idle", lambda: True)
    monkeypatch.setattr(dream_cycle, "_model_chosen", lambda: True)
    monkeypatch.setattr(executions.generation_registry, "active", lambda conversation_id="": ())
    assert dream_cycle._should_dream() is True
    lease_module.claim_training()
    try:
        assert dream_cycle._should_dream() is False
    finally:
        lease_module.release_training()
    assert dream_cycle._should_dream() is True
    assert dream_cycle.is_dreaming() is False


class CountedPlanner(planner_module.Planner):
    """The real planner on a count the test sets; a plan the person asks for is planned without compiling."""

    def __init__(self, setup, **counts) -> None:
        super().__init__(setup.root, jobs=setup.supervisor.jobs, engine=setup.engine,
                         recipe_for=lambda: recipes.load("16gb"), trained_ids=lambda: set())
        self.count = DatasetSummary(**{"examples": 685, "needed": 90, "new_examples": 685, "left_out": 0, "at": 0.0,
                                       "starts": {"search_notes": 300, "read_file": 200, "": 185}, **counts})
        self.asked: list[bool] = []

    def summary(self, *, compute: bool = True) -> DatasetSummary:
        return self.count

    def plan(self, *, force: bool = False, retrain: bool = False):
        outcome = super().plan(force=force, retrain=retrain)
        self.asked.append(force)
        return outcome


def test_a_version_that_couldnt_start_holds_the_next_one_until_the_person_asks(setup, monkeypatch):
    # L-7: v2 was planned for quiet hours while v1, which failed its ready check, still waited for the person.
    from row_bot.learning.training import releases

    first = _plan(setup)
    for state in ("preparing", "running", "evaluating"):
        setup.supervisor.jobs.move(first.id, state)
    folder = releases.version_dir(1, setup.root)
    planner = CountedPlanner(setup)
    monkeypatch.setattr(planner_module, "lease", lambda job, compiled, root=None: 0)
    monkeypatch.setattr(planner_module.dataset_module, "compile_dataset",
                        lambda *args, **kwargs: SimpleNamespace(examples=685, id="ds_" + "a" * 32))
    monkeypatch.setattr(planner_module.dataset_module, "summarize", lambda *args, **kwargs: planner.count)
    runner = LearningRunner(setup.supervisor, root=setup.root, hours=setup.runner.hours, planner=planner)
    releases.write_state(folder, releases.VersionState(version=1, phase=releases.MAKING_READY, job_id=first.id))
    assert (runner.status().state, runner.status().reason) == ("trained", None)  # being made ready

    releases.write_state(folder, releases.VersionState(version=1, phase=releases.RUNTIME_FAILED, job_id=first.id,
                                                       failure="tool_turn_failed"))
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    setup.lease.set(since_activity=900.0)
    assert (runner.check().state, runner.status().reason) == ("trained", "couldnt_start")
    assert len(setup.supervisor.jobs.all()) == 1 and planner.asked == []  # nothing planned by itself

    outcome = runner.plan_now()  # Train now
    assert outcome.job.version == 2 and planner.asked == [True]
    assert setup.supervisor.jobs.get(first.id).state == "evaluating"  # v1 keeps its ways out
    assert runner.plan_now() is None  # v2 is current: Train now trains it


def test_examples_that_mostly_begin_the_same_way_say_so_instead_of_planning(setup):
    # FL13: enough examples, but nearly all begin the same way: nothing is planned, and the runner says why.
    planner = CountedPlanner(setup, examples=97, new_examples=97, starts={"read_file": 93, "": 4})
    runner = LearningRunner(setup.supervisor, root=setup.root, hours=setup.runner.hours, planner=planner)

    assert (runner.status().state, runner.status().reason) == ("nothing_to_do", "narrow_data")


def test_once_the_examples_pass_train_now_plans_them_at_once(setup, monkeypatch):
    # L-5: "Getting 685 examples ready to train…" had no button while automatic planning waited out its spacing.
    planner = CountedPlanner(setup)
    measured = {"ok": False}

    def compile_dataset(*args, **kwargs):
        if not measured["ok"]:
            raise planner_module.dataset_module.DatasetError("measure_failed")
        return SimpleNamespace(examples=685, id="ds_" + "a" * 32)

    monkeypatch.setattr(planner_module, "lease", lambda job, compiled, root=None: 0)
    monkeypatch.setattr(planner_module.dataset_module, "compile_dataset", compile_dataset)
    monkeypatch.setattr(planner_module.dataset_module, "summarize", lambda *args, **kwargs: planner.count)
    runner = LearningRunner(setup.supervisor, root=setup.root, hours=setup.runner.hours, planner=planner)
    setup.when.now = DAY
    assert planner.plan().reason == "failed"  # a moment ago: the next automatic pass is half an hour away
    measured["ok"] = True

    assert (runner.check().state, runner.status().reason) == ("nothing_to_do", "planning")
    assert setup.supervisor.jobs.all() == []

    planned = runner.plan_now()
    assert planned.job is not None and planner.asked == [False, True]
    assert setup.supervisor.train_now(planned.job.id).state == "preparing"


def test_after_two_quiet_hours_nights_without_room_on_the_card_the_runner_says_so(setup, monkeypatch):
    # O112: no silent forever-wait. Each night training waited for room on the card is noted once (with
    # what was free and what it needs); a run that starts forgets them.
    from row_bot.learning import runner as runner_module
    from row_bot.learning.training import hardware

    monkeypatch.setattr(hardware, "gpu_memory", lambda **_: (25_000, 32_607))
    monkeypatch.setattr(hardware, "training_need_mib", lambda found=None: 15_616)
    job = _plan(setup)
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    setup.lease.set(since_activity=900.0)
    card = {"free": False}
    setup.supervisor.gpu_free = lambda: card["free"]

    assert setup.runner.check().reason == "gpu_busy"
    assert setup.runner.check().reason == "gpu_busy"  # the same night counts once
    assert runner_module.card_room(setup.root)["nights"] == ["2026-10-16"]
    setup.when.now = datetime(2026, 10, 17, 2, 30)
    _journal(setup.root, datetime(2026, 10, 17, 1, 10))
    setup.runner.check()
    room = runner_module.card_room(setup.root)
    assert room["nights"] == ["2026-10-16", "2026-10-17"]
    assert (room["free_mib"], room["need_mib"], room["model"]) == (7_607, 15_616, "qwen3.5-9b")

    card["free"] = True
    assert setup.runner.check().state == "training"
    assert runner_module.card_room(setup.root) is None and setup.supervisor.jobs.get(job.id).state != "planned"


# ── L3a: the night's look for things to improve, between Dream and training ──


def _look(setup, monkeypatch, *, stop_after: int | None = None):
    """The runner with a night's look whose diagnosis is recorded, not called."""

    from row_bot.learning import diagnosis
    from row_bot.learning.runner import NightLook

    runs = []

    def run(store, *, client, night, should_stop, check_model, **_kwargs):
        runs.append({"night": night, "training": setup.supervisor.training(), "stopped": should_stop()})
        report = diagnosis.NightReport(night, state="stopped" if stop_after is not None and len(runs) <= stop_after
                                       else "done", diagnosed=1)
        diagnosis._save(store, report)
        return report

    monkeypatch.setattr(diagnosis, "run", run)
    setup.runner.look = NightLook(lease=setup.lease, root=setup.root, hours=setup.runner.hours, client=object())
    return runs


def test_the_nights_look_runs_after_dream_and_before_training(setup, monkeypatch):
    runs = _look(setup, monkeypatch)
    _plan(setup)
    setup.when.now = datetime(2026, 10, 16, 1, 20)
    setup.lease.set(since_activity=600.0)
    setup.runner.check()
    assert runs == [] and not setup.supervisor.training()  # Dream hasn't run tonight

    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    assert setup.runner.check().state == "training"

    assert runs == [{"night": "2026-10-16", "training": False, "stopped": False}]
    setup.supervisor.wait_for(lambda job: job.state == "running")
    setup.runner.check()
    assert len(runs) == 1  # once a night


def test_the_look_waits_for_the_person_and_training_waits_for_the_look(setup, monkeypatch):
    runs = _look(setup, monkeypatch, stop_after=1)
    _plan(setup)
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    setup.lease.set(since_activity=60.0)  # someone used Row-Bot a minute ago
    assert setup.runner.check().state == "waiting" and runs == []

    setup.lease.set(since_activity=600.0)
    assert setup.runner.check().state == "waiting"  # the look stopped part-way: training waits for it
    assert len(runs) == 1 and not setup.supervisor.training()

    assert setup.runner.check().state == "training"  # the look finishes, then training starts
    assert len(runs) == 2


def test_a_paused_learning_runs_no_look(setup, monkeypatch):
    runs = _look(setup, monkeypatch)
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    setup.lease.set(since_activity=600.0)
    save_learning_settings(setup.root, enabled=True, paused=True)

    setup.runner.check()

    assert runs == []


def test_with_experimental_learning_off_the_night_runs_no_strategy_trial_and_still_finishes(setup, monkeypatch):
    # O195: comparing methods (L4a), like practice and the quick question, waits for the person's Experimental switch.
    from row_bot.learning.improver import meta

    trials = []
    monkeypatch.setattr(meta, "run_trial", lambda *args, **kwargs: trials.append(kwargs.get("night")))
    runs = _look(setup, monkeypatch)
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    setup.lease.set(since_activity=600.0)

    setup.runner.check()

    assert len(runs) == 1 and trials == [] and setup.runner.look.done_tonight()
    save_learning_settings(setup.root, experimental=True)
    assert not setup.runner.look.done_tonight()  # turned on: tonight's practice and trial are still to run


# ── L3b: tonight's drafts are tested after the look and before training; a morning summary ──


def test_tonights_drafts_are_tested_after_the_look_and_before_training_then_summed_up_in_the_morning(setup,
                                                                                                    monkeypatch):
    from row_bot.learning import changes

    runs = _look(setup, monkeypatch)
    tested = []

    def test_waiting(tester, *, night, should_stop, **_kwargs):
        tested.append({"night": night, "after_look": bool(runs), "training": setup.supervisor.training()})
        report = changes.NightTests(night, tested=2, ready=1, not_better=0, used=1)
        tester.store.set_meta_values({changes.NIGHT_KEY: json.dumps(report.to_dict())})
        return report

    monkeypatch.setattr(changes, "test_waiting", test_waiting)
    monkeypatch.setattr(changes, "due", lambda: [{"id": "proposal_1"}])
    setup.runner.look.tester = lambda **_kwargs: changes.Tester(setup.root)
    _plan(setup)
    _journal(setup.root, datetime(2026, 10, 16, 1, 10))
    setup.lease.set(since_activity=600.0)

    assert setup.runner.check().state == "training"
    assert tested == [{"night": "2026-10-16", "after_look": True, "training": False}]

    said = []
    assert setup.runner.look.morning(said.append) is None  # still quiet hours: nothing yet
    setup.when.now = datetime(2026, 10, 16, 8, 0)
    text = setup.runner.look.morning(said.append)
    assert text == "Overnight: 1 change put into use by itself (Undo in Learning)"
    assert said == [text] and setup.runner.look.morning(said.append) is None  # once a morning
