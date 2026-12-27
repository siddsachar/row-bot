"""A model Ollama runs in its own cloud is no local model to Learning: its tokens count against the monthly limit,
"No model calls" stops it, and it needs no graphics card. The person's own servers stay free."""

from __future__ import annotations

import contextlib
import json
import shutil
import time
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

# Imported at collection, before a test moves the data folder: patching its path then restores the real one.
import row_bot.providers.config as provider_config
from row_bot.learning import corrections, diagnosis, lease, spending
from row_bot.learning.calls import LedgerModelClient
from row_bot.learning.spending import TokenMeter
from row_bot.learning.store import LearningStore
from row_bot.prompt_cache import ModelUsage
from row_bot.providers.usage_ledger import UsageRecord, record_model_usage
from tests.fixtures.learning import CapturedWork, save_learning_settings, signal
from tests.fixtures.learning_eval import ScriptedClient

pytestmark = [pytest.mark.subsystem]

HERE, HOME, PUBLIC = "http://127.0.0.1:8000/v1", "http://192.168.1.20:8000/v1", "https://models.example.com/v1"
CLOUD = "model:ollama:gpt-oss:120b-cloud"
OLLAMA = "model:ollama:qwen3.8:27b"
RACK = "model:custom_openai_rack:qwen"


@pytest.fixture
def connected(tmp_path, monkeypatch):
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.delenv("OLLAMA_HOST", raising=False)

    def connect(host: str = "", address: str = "", marked: str = "local") -> None:
        from row_bot.providers.custom import custom_provider_id, save_custom_endpoint

        if host:
            monkeypatch.setenv("OLLAMA_HOST", host)
        if address:
            save_custom_endpoint({"id": "rack", "name": "Home rack", "base_url": address, "profile": "vllm",
                                  "execution_location": marked, "auth_required": False, "models": [
                                      {"id": "qwen", "model_id": "qwen", "provider": custom_provider_id("rack")}]})
    return connect


@pytest.mark.parametrize("model, host, address, marked, free, uses_the_card", [
    (OLLAMA, "", "", "", True, True),
    (OLLAMA, "192.168.1.30", "", "", True, False),
    (OLLAMA, "ollama.example.com", "", "", False, False),
    (CLOUD, "", "", "", False, False),
    (RACK, "", HERE, "local", True, True),
    (RACK, "", HOME, "local", True, False),
    (RACK, "", PUBLIC, "local", False, False),
    (RACK, "", HERE, "remote", False, True),  # It passes words on, and may still use the card.
    (RACK, "", "", "", False, False),  # Removed since: nothing says it was the person's own.
    ("model:openai:gpt-5", "", "", "", False, False),
])
def test_what_is_free_and_what_needs_this_computers_card(
        connected, model, host, address, marked, free, uses_the_card):
    connected(host, address, marked)
    assert spending.is_local_ref(model) is free
    assert lease.model_is_local(model) is uses_the_card


def test_this_months_tokens_tell_ollamas_cloud_models_from_the_ones_here(learning_on, connected):
    connected()
    now = 1_800_000_000.0
    for model, tokens in (("qwen3.8:27b", 9_000), ("gpt-oss:120b-cloud", 1_000), ("qwen3.5:cloud", 200)):
        assert record_model_usage(UsageRecord(
            purpose="learning_test", provider="ollama", model=model, created_at=spending.month_start(now) + 10,
            usage=ModelUsage(input_tokens=tokens, output_tokens=0)))
    assert spending.used_this_month(now=now) == 1_200


# ── Every part of Learning that calls a model ───────────────────────────────

NIGHT = "2027-01-16"
PERSONAL = "model:custom_openai_learning_test:row-bot-v3"
LESSON = {"finding": "It read the old rota.", "looks_like_bug": False, "change": "lesson", "title": "Current rota",
          "text": "Answer from the current rota and say which version you used."}
UNSURE = {"finding": "Not clear which rota is right.", "looks_like_bug": False, "change": "needs_examples"}


@pytest.fixture
def sent(monkeypatch):
    """The model references every real request would have gone to; the personal model's calls fail."""

    from row_bot import models
    from row_bot.providers import usage_ledger

    requests = []

    def llm(ref, **_options):
        def invoke(_messages, *_a, **_k):
            requests.append(ref)
            if ref == PERSONAL:
                raise ConnectionError("the personal model isn't running")
            return AIMessage(content="{}")
        fake = SimpleNamespace(invoke=invoke)
        fake.bind_tools = lambda *_a, **_k: fake
        return fake

    monkeypatch.setattr(models, "get_llm_for", llm)
    monkeypatch.setattr(usage_ledger, "with_usage_purpose", lambda model, *_a, **_k: model)
    return requests


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """Where the captured work below is kept once a test built it, and the clock after it."""

    return {"folder": tmp_path_factory.mktemp("limit") / "world", "ended": 0.0}


@pytest.fixture
def world(built, learning_on, writer, chats, clock, monkeypatch):
    """A store with twenty-two corrected lookups (built once; each test has its own copy)."""

    from datetime import datetime, timezone

    from row_bot import evolution, learning

    monkeypatch.setattr(evolution, "_now", lambda: datetime.fromtimestamp(clock.now, tz=timezone.utc).isoformat())
    if built["ended"]:
        shutil.copytree(built["folder"], learning_on, dirs_exist_ok=True)
        learning.invalidate()
        clock.now = built["ended"]
        return LearningStore(learning_on, clock=clock)
    work, store = CapturedWork(writer, chats, clock), LearningStore(learning_on, clock=clock)
    for index in range(22):
        reply = work.turn(f"chat-{index}", f"According to the rota policy, how many work shift {index}?", "Three.",
                          tool=False, person_message=True)[-1]
        store.put(signal(f"chat-{index}", f"sig_{index}", decision_id=reply, created_at=clock.now, note="Old rota",
                         category="wrong_answer"))
        clock.advance(60)
    clock.advance(3600)
    corrections.confirm(store)
    shutil.copytree(learning_on, built["folder"])
    built["ended"] = clock.now
    return store


def _look(store, answer) -> None:
    diagnosis.run(store, client=ScriptedClient(lambda *_a: AIMessage(content=json.dumps(answer))), night="2027-01-15",
                  context="", meter=TokenMeter(10**9))


def _tester(store, model, **options):
    from row_bot.learning import changes

    return changes.Tester(store.root, store=store, client=LedgerModelClient(), main_ref=lambda: model,
                          container=lambda: False, check_model=lambda: None, **options)


def the_nightly_look(store, _model):
    diagnosis.run(store, client=LedgerModelClient(), night=NIGHT, context="", check_model=lambda: None)


def the_test_of_a_change(store, model):
    from row_bot.learning import changes

    _look(store, LESSON)
    tester = _tester(store, model, plan=changes.TestPlan(runtime=False))
    assert changes.test_waiting(tester, night=NIGHT).state != "nothing"


def the_test_in_a_real_chat(store, model):
    """The tester's sandbox: a task handed to its worker is a request to the arm's model."""

    from row_bot.learning import changes, evaluation
    from row_bot.learning.eval_worker import RuntimeRunner, WorkerArm
    from row_bot.learning.packs import visible_tasks

    class Worker:
        def run(self, *_a, **_k):
            from row_bot import models

            models.get_llm_for(model).invoke([])
            return {"case": {"status": "passed"}}

    runner = RuntimeRunner(Worker(), {"main": WorkerArm("main", model, changes._local(model))})
    evaluation.compare([evaluation.Arm("main", model)], tasks=visible_tasks()[:1], runner=runner, store=store)


def the_judge(_store, model):
    from row_bot.learning import evaluation

    with contextlib.suppress(evaluation.LimitReached, evaluation._LimitReached):
        evaluation.ModelJudge(meter=TokenMeter.for_month()).judge("Task", "Three", "Four")


def practice_tasks(store, model):
    from row_bot.learning import practice
    from row_bot.learning.improver import strategy

    practice.practise(store, night=NIGHT, client=LedgerModelClient(), tester=_tester(store, model),
                      method=strategy.FIRST)


def the_quick_question(store, _model):
    from row_bot.learning import question

    _look(store, UNSURE)
    assert question._uncertain(store, store.now())
    question.maybe_ask(store, client=LedgerModelClient(), night=NIGHT)


def a_new_methods_words(store, _model):
    from row_bot.learning.improver import meta

    for seed in range(12):  # A quarter of the seeds ask the model.
        meta.propose(store, seed=str(seed), client=LedgerModelClient(), meter=TokenMeter.for_month())


def the_personal_models_job_test(store, _model):
    from row_bot.learning.improver import jobs

    jobs.qualify(store, jobs.DRAFTING, client=LedgerModelClient(), version=3, model_ref=PERSONAL)


def the_default_model_after_the_personal_one_fails(store, _model):
    from row_bot.learning.improver import jobs

    jobs._save(store, {jobs.DRAFTING: {"by": "personal", "version": 3, "model_ref": PERSONAL}})
    client = jobs.client_for(store, jobs.DRAFTING, LedgerModelClient())
    diagnosis.run(store, client=client, night=NIGHT, context="", check_model=lambda: None)
    assert jobs.state(store)[jobs.DRAFTING]["reason"] == "not_served"


@pytest.mark.parametrize("place, limit", [
    *((place, 0) for place in ("here", "ollama's cloud", "a public ollama", "marked remote", "since removed")),
    ("here", "reached"), ("ollama's cloud", "reached")])
@pytest.mark.parametrize("caller", [
    the_nightly_look, the_test_of_a_change, the_test_in_a_real_chat, the_judge, practice_tasks, the_quick_question,
    a_new_methods_words, the_personal_models_job_test, the_default_model_after_the_personal_one_fails])
def test_at_the_limit_only_the_persons_own_computers_are_asked(
        world, connected, sent, monkeypatch, caller, place, limit):
    from row_bot import learning
    from row_bot.learning.improver import jobs
    from row_bot.providers import background
    from row_bot.providers.custom import save_custom_endpoint

    model, host, address, marked = {
        "here": (OLLAMA, "", "", ""), "ollama's cloud": (CLOUD, "", "", ""),
        "a public ollama": (OLLAMA, "ollama.example.com", "", ""), "marked remote": (RACK, "", HERE, "remote"),
        "since removed": (RACK, "", "", "")}[place]
    connected(host, address, marked)
    save_custom_endpoint({"id": "learning_test", "name": "Personal", "base_url": "http://127.0.0.1:8001/v1",
                          "profile": "vllm", "execution_location": "local", "auth_required": False, "models": []})
    monkeypatch.setattr(background, "background_model_ref", lambda _purpose, task_model=None, **_k: task_model or model)
    monkeypatch.setenv(learning.JOBS_ENV, "1")
    monkeypatch.setattr(jobs, "newest_ready", lambda root=None: (3, PERSONAL))
    save_learning_settings(world.root, experimental=True, monthly_token_limit=1_000_000 if limit == "reached" else limit)
    if limit == "reached":
        for purpose in ("learning_test", "learning_meta"):
            assert record_model_usage(UsageRecord(
                purpose=purpose, provider="openai", model="gpt-5", created_at=time.time(),
                usage=ModelUsage(input_tokens=2_000_000, output_tokens=0)))

    caller(world, model)

    assert (model in sent) is (place == "here")
    assert set(sent) <= {model, PERSONAL}


@pytest.mark.parametrize("limit", [0, 1_000_000])
@pytest.mark.parametrize("model, state", [(CLOUD, "limit"), (OLLAMA, "ready")])
def test_a_trial_of_a_new_method_starts_only_on_a_model_the_limit_allows(
        world, connected, sent, monkeypatch, model, state, limit):
    from row_bot.learning import changes, evaluation
    from row_bot.learning.improver import meta

    connected()
    monkeypatch.setattr(evaluation, "fresh_problems", lambda **_k: {"fresh": 40, "tokens_per_run": 1_000})
    save_learning_settings(world.root, experimental=True, monthly_token_limit=limit)
    assert record_model_usage(UsageRecord(
        purpose="learning_meta", provider="ollama", model="gpt-oss:120b-cloud", created_at=time.time(),
        usage=ModelUsage(input_tokens=2_000_000, output_tokens=0)))

    assert meta.plan(world, local=changes._local(model)).state == state
    if state == "limit":
        report = meta.run_trial(world, night=NIGHT, client=LedgerModelClient(), tester_factory=None,
                                local=changes._local(model))
        assert report.state == "limit" and sent == []


def test_a_place_that_cant_be_read_counts(connected, monkeypatch):
    from row_bot.providers import catalog

    connected()

    def broken(*_a, **_k):
        raise OSError("unreadable")

    monkeypatch.setattr(catalog, "provider_billing", broken)
    assert spending.is_local_ref(OLLAMA) is False
