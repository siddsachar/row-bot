"""Learning's real-runtime evaluation worker (L2c2, O56): an owned process with its own throwaway
data folder, credentials handed over on its standard input and kept in memory there, refreshed
tokens written back only to the person's own store, and its whole tree ended on stop and on quit.

The process tests run a fake worker (``tests/fixtures/learning_eval_worker.py``, standard library
only) that speaks the real worker's lines; the worker's own setup is tested in this process with
fakes. A slow test runs the real worker once against a scripted local model."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from row_bot.learning import eval_worker
from row_bot.learning.evaluation import Arm, Budget, LimitReached
from row_bot.learning.packs import visible_tasks
from row_bot.learning.spending import TokenMeter
from tests.fixtures.learning import process_alive, wait_for_file

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]

FAKE = Path(__file__).resolve().parents[2] / "fixtures" / "learning_eval_worker.py"


def _python() -> str:
    base = getattr(sys, "_base_executable", "") or sys.executable
    return base if Path(base).is_file() else sys.executable


def _worker(tmp_path, person, *, fake=None, credentials=(), on_refreshed=None, arms=None) -> eval_worker.EvalWorker:
    spec = {"arms": arms or [{"name": "new", "model_ref": "model:ollama:row-bot-personal-v1:abcd"},
                             {"name": "main", "model_ref": "model:openai:gpt-5.6-sol"}],
            "tools": ["filesystem", "calculator"], "providers": {}, "fake": fake or {}}
    options = {"on_refreshed": on_refreshed} if on_refreshed is not None else {}
    return eval_worker.EvalWorker(spec, credentials=list(credentials), person_data=person,
                                  command=[_python(), "-I", str(FAKE)], scratch=tmp_path / "temp", **options)


@pytest.fixture
def person(tmp_path):
    folder = tmp_path / "person"
    folder.mkdir()
    (folder / "threads.db").write_bytes(b"the person's conversations")
    return folder


def test_the_worker_gets_its_own_throwaway_folder_and_the_spec_on_its_standard_input(tmp_path, person):
    worker = _worker(tmp_path, person)
    worker.start()
    try:
        assert worker.alive and worker.notes == ["fake worker"]
        folder = worker.folder
        assert folder is not None and folder.name.startswith(eval_worker.PREFIX)
        assert not str(folder.resolve()).startswith(str(person.resolve()))
        seen = json.loads((folder / "data" / "seen.json").read_text(encoding="utf-8"))
        assert seen["arms"] == ["new", "main"] and seen["tools"] == ["filesystem", "calculator"]
        assert sorted(path.name for path in person.iterdir()) == ["threads.db"]  # nothing of the person's touched
    finally:
        worker.stop()
    assert not folder.exists()  # the throwaway folder goes with it


def test_a_folder_inside_the_persons_data_folder_is_refused(tmp_path, person):
    worker = eval_worker.EvalWorker({"arms": []}, person_data=person, command=[_python(), "-I", str(FAKE)],
                                    scratch=person / "inside")
    with pytest.raises(eval_worker.EvalWorkerError) as refused:
        worker.start()
    assert refused.value.code == "refused"
    assert not list((person / "inside").iterdir())


def test_a_worker_that_wont_start_is_ended_and_says_why(tmp_path, person):
    worker = _worker(tmp_path, person, fake={"refuse": True})
    with pytest.raises(eval_worker.EvalWorkerError) as failed:
        worker.start()
    assert failed.value.code == "not_ready"
    assert worker.folder is not None and not worker.folder.exists()


def test_stop_ends_the_workers_whole_process_tree(tmp_path, person):
    worker = _worker(tmp_path, person, fake={"spawn_child": True})
    worker.start()
    child = int(wait_for_file(worker.folder / "work" / "child.pid"))
    assert process_alive(child)

    assert worker.stop()

    deadline = time.monotonic() + 5
    while process_alive(child) and time.monotonic() < deadline:  # Windows ends a job's processes asynchronously
        time.sleep(0.05)
    assert not process_alive(child) and not worker.alive


def test_quitting_row_bot_stops_every_evaluation_worker(tmp_path, person):
    worker = _worker(tmp_path, person, fake={"spawn_child": True})
    worker.start()
    child = int(wait_for_file(worker.folder / "work" / "child.pid"))

    assert eval_worker.stop_all() == 1

    deadline = time.monotonic() + 5
    while process_alive(child) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not process_alive(child) and not worker.alive


def test_credentials_go_on_standard_input_never_into_the_command_line_environment_or_log(tmp_path, person):
    secret = "sk-test-0123456789abcdef"
    credential = eval_worker.Credential("openai", "api_key", {"api_key": secret})
    worker = _worker(tmp_path, person, fake={"leak": True}, credentials=[credential])
    worker.start()
    try:
        process = worker._process  # noqa: SLF001 - the test looks at what was started
        assert secret not in " ".join(process.args)
        assert all(secret not in value for value in eval_worker.worker_environment(worker.folder / "data").values())
        deadline = time.monotonic() + 5
        while "debug:" not in worker.log_tail() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert "debug: using [redacted]" in worker.log_tail() and secret not in worker.log_tail()
        seen = json.loads((worker.folder / "data" / "seen.json").read_text(encoding="utf-8"))
        assert seen["credential_kinds"] == ["api_key"]
        assert secret not in "".join(path.read_text(encoding="utf-8", errors="replace")
                                     for path in worker.folder.rglob("*") if path.is_file())
    finally:
        worker.stop()


def test_a_token_the_worker_refreshes_is_handed_back_to_be_written_to_the_persons_store(tmp_path, person):
    written = []
    credential = eval_worker.Credential("codex", "codex_oauth", {"access_token": "old", "refresh_token": "r"},
                                        revision="rev-1")
    worker = _worker(tmp_path, person, fake={"refresh": True}, credentials=[credential],
                     on_refreshed=lambda item, bundle: written.append((item.provider, dict(bundle))) or "written")
    worker.start()
    try:
        task = visible_tasks()[0]
        worker.run(task.to_dict(), "main", budget={"task_tokens": 1000})
    finally:
        worker.stop()
    assert written == [("codex", {"access_token": "fresh-access-token", "refresh_token": "fresh-refresh-token"})]
    assert worker.write_backs == ["written"]


def test_the_worker_environment_is_bound_to_the_throwaway_folder_without_keys_or_row_bot_switches(monkeypatch,
                                                                                                tmp_path):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", "C:/the/person")
    monkeypatch.setenv("ROW_BOT_LEARNING_PRACTICE", "1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-from-the-environment")
    monkeypatch.setenv("PYTHONPATH", "somewhere")

    environment = eval_worker.worker_environment(tmp_path / "data")

    assert environment["ROW_BOT_DATA_DIR"] == str(tmp_path / "data")
    assert "ROW_BOT_LEARNING_PRACTICE" not in environment and "OPENAI_API_KEY" not in environment
    assert "PYTHONPATH" not in environment and environment["ROW_BOT_AUTO_START_OLLAMA"] == "0"


def test_only_tools_that_stay_inside_the_test_are_bound():
    tools = eval_worker.safe_tools(["shell", "browser", "duckduckgo", "weather", "memory", "calculator", "gmail",
                                    "task", "goal", "documents"])

    assert tools == ["filesystem", "memory", "calculator", "documents"]


# ── The runner evaluation uses ──────────────────────────────────────────────


class FakeWorker:
    """The worker as RuntimeRunner sees it: one result per task, what it was asked kept."""

    def __init__(self, status="passed", tokens=1000, local=False, refuse_limit=False):
        self.asked: list[tuple[str, str, dict]] = []
        self.status, self.tokens, self.local, self.refuse_limit = status, tokens, local, refuse_limit

    def run(self, task, arm, *, budget, timeout=0):
        self.asked.append((task["id"], arm, dict(budget)))
        status = "not_run" if self.refuse_limit else self.status
        return {"type": "result", "case": {"task_id": task["id"], "status": status, "check": "answer",
                                           "tokens": self.tokens, "local_tokens": self.tokens if self.local else 0,
                                           "steps": 3, "seconds": 2.0, "detail": "limit" if self.refuse_limit else ""},
                "usage": [{"provider": "openai", "model": "gpt-5.6-sol", "input": 900, "output": 100}]}


def test_the_runner_records_the_workers_calls_in_the_persons_ledger_and_charges_the_month():
    recorded = []
    worker = FakeWorker(tokens=1000)
    runner = eval_worker.RuntimeRunner(worker, {"main": eval_worker.WorkerArm("main", "model:openai:gpt-5.6-sol")},
                                       record_usage=recorded.extend)
    meter = TokenMeter(100_000)
    task = visible_tasks()[0]

    case = runner.run(task, Arm("main", "model:openai:gpt-5.6-sol"), budget=Budget(task_tokens=50_000), meter=meter,
                      arm_left=None)

    assert case.status == "passed" and case.tokens == 1000 and meter.spent == 1000
    assert recorded == [{"provider": "openai", "model": "gpt-5.6-sol", "input": 900, "output": 100}]
    assert worker.asked[0][2]["task_tokens"] == 50_000 and worker.asked[0][2]["cloud_cap"] == 100_000


def test_a_cloud_task_that_would_pass_the_monthly_limit_isnt_sent():
    worker = FakeWorker()
    runner = eval_worker.RuntimeRunner(worker, {"main": eval_worker.WorkerArm("main", "model:openai:gpt-5.6-sol")})
    task = visible_tasks()[0]

    with pytest.raises(LimitReached):
        runner.run(task, Arm("main", "model:openai:gpt-5.6-sol"), budget=Budget(), meter=TokenMeter(10), arm_left=None)
    assert worker.asked == []


def test_a_task_the_worker_stopped_at_the_limit_stops_the_comparison():
    runner = eval_worker.RuntimeRunner(FakeWorker(refuse_limit=True),
                                       {"main": eval_worker.WorkerArm("main", "model:openai:gpt-5.6-sol")})

    with pytest.raises(LimitReached):
        runner.run(visible_tasks()[0], Arm("main", "model:openai:gpt-5.6-sol"), budget=Budget(),
                   meter=TokenMeter(1_000_000), arm_left=None)


def test_a_local_arm_is_free_and_never_refused_by_the_month():
    worker = FakeWorker(local=True)
    runner = eval_worker.RuntimeRunner(worker, {"new": eval_worker.WorkerArm("new", "model:ollama:p", local=True)})
    meter = TokenMeter(0)

    case = runner.run(visible_tasks()[0], Arm("new", "model:ollama:p"), budget=Budget(), meter=meter, arm_left=None)

    assert case.status == "passed" and meter.spent == 0 and meter.local_tokens == 1000
    assert worker.asked[0][2]["cloud_cap"] is None


# ── The worker's side, in this process ──────────────────────────────────────


@pytest.fixture
def memory_keyring(monkeypatch):
    from row_bot import secret_store

    monkeypatch.setattr(secret_store, "_backend_override", None)
    backend = secret_store.use_memory_backend()
    yield backend
    secret_store._set_backend_for_tests(None)  # noqa: SLF001


def test_the_workers_secrets_live_in_memory_and_a_refresh_is_reported(memory_keyring, tmp_path, monkeypatch):
    from row_bot.providers import codex

    saved = []
    monkeypatch.setattr(codex, "save_codex_oauth_tokens", lambda token_set, **kw: saved.append(token_set) or {})
    frames: list[dict] = []
    secrets: list[str] = []

    eval_worker._seed_credentials([{"provider": "codex", "kind": "codex_oauth", "values": {  # noqa: SLF001
        "access_token": "access-1", "refresh_token": "refresh-1"}}], frames.append, secrets)
    codex.save_codex_oauth_tokens(codex.CodexTokenSet(access_token="access-2", refresh_token="refresh-2"))

    assert [item.access_token for item in saved] == ["access-1", "access-2"]
    assert frames == [{"type": "refreshed", "provider": "codex", "bundle": {
        "access_token": "access-2", "refresh_token": "refresh-2", "id_token": "", "account_id": "", "expires_at": "",
        "plan_type": ""}}]
    assert {"access-1", "refresh-1", "access-2", "refresh-2"} <= set(secrets)


def test_a_redacting_log_never_shows_a_credential():
    import logging

    formatter = eval_worker._Redacting(["sk-secret-value"])  # noqa: SLF001
    record = logging.LogRecord("row_bot.x", logging.INFO, __file__, 1, "calling with sk-secret-value", (), None)

    assert "sk-secret-value" not in formatter.format(record) and "[redacted]" in formatter.format(record)


def test_write_back_saves_only_changed_tokens_and_never_over_a_newer_sign_in(monkeypatch):
    from row_bot.providers import auth_store, codex
    from row_bot.providers.config import ProviderConfigError

    calls = []

    def save(token_set, *, expected_revision=None, **_kw):
        calls.append((token_set.access_token, expected_revision))
        if expected_revision == "stale":
            raise ProviderConfigError("revision changed")
        return {}

    monkeypatch.setattr(codex, "save_codex_oauth_tokens", save)
    monkeypatch.setattr(auth_store, "read_provider_oauth_bundle_snapshot", lambda provider: ({}, {}, "rev-2"))
    credential = eval_worker.Credential("codex", "codex_oauth", {"access_token": "a1", "refresh_token": "r1"}, "rev-1")

    assert eval_worker.write_back(credential, {"access_token": "a1", "refresh_token": "r1"}) == "unchanged"
    assert eval_worker.write_back(credential, {"access_token": "a2"}) == "written"
    assert calls == [("a2", "rev-1")] and credential.revision == "rev-2"
    stale = eval_worker.Credential("codex", "codex_oauth", {"access_token": "a1"}, "stale")
    assert eval_worker.write_back(stale, {"access_token": "a3"}) == "not_written"
    api_key = eval_worker.Credential("openai", "api_key", {"api_key": "k"})
    assert eval_worker.write_back(api_key, {"api_key": "other"}) == "unchanged"


def test_write_back_keeps_a_renewal_when_another_setting_was_saved_meanwhile(monkeypatch):
    """ChatGPT used up the refresh token the worker spent: dropping its new one would sign the person out."""
    from row_bot.providers import auth_store, codex
    from row_bot.providers.config import ProviderConfigError

    saved = []

    def save(token_set, *, expected_revision=None, **_kw):
        if expected_revision != "rev-2":
            raise ProviderConfigError("revision_conflict")
        saved.append(token_set.refresh_token)
        return {}

    store = {"refresh_token": "r1"}
    monkeypatch.setattr(codex, "save_codex_oauth_tokens", save)
    monkeypatch.setattr(auth_store, "read_provider_oauth_bundle_snapshot",
                        lambda provider: (dict(store), {"configured": True}, "rev-2"))
    credential = eval_worker.Credential("codex", "codex_oauth", {"access_token": "a1", "refresh_token": "r1"}, "rev-1")

    assert eval_worker.write_back(credential, {"access_token": "a2", "refresh_token": "r2"}) == "written"
    assert saved == ["r2"]
    # The person signed in again meanwhile: theirs is newer, and stays.
    store["refresh_token"] = "theirs"
    other = eval_worker.Credential("codex", "codex_oauth", {"access_token": "a1", "refresh_token": "r1"}, "rev-1")
    assert eval_worker.write_back(other, {"access_token": "a3", "refresh_token": "r3"}) == "not_written"
    assert saved == ["r2"]


def test_gather_reads_the_persons_credentials_once_and_never_refreshes(monkeypatch):
    from row_bot.providers import auth_store

    reads = []
    monkeypatch.setattr(auth_store, "get_provider_secret", lambda provider, name="api_key": reads.append(provider)
                        or "sk-openai")
    monkeypatch.setattr(auth_store, "read_provider_oauth_bundle_snapshot", lambda provider: (
        {"access_token": "acc", "refresh_token": "ref", "id_token": "", "account": "acct"},
        {"expires_at": "2026-10-20T00:00:00Z", "plan_type": "plus"}, "rev-9"))

    credentials, providers, unsupported = eval_worker.gather([
        eval_worker.WorkerArm("a", "model:openai:gpt-5.6-sol"), eval_worker.WorkerArm("b", "model:openai:gpt-6.1-sol"),
        eval_worker.WorkerArm("c", "model:codex:gpt-6.1-sol"), eval_worker.WorkerArm("d", "model:ollama:qwen3:8b"),
        eval_worker.WorkerArm("e", "model:claude_subscription:opus"),
    ])

    assert reads == ["openai"]  # one read per provider
    kinds = {item.provider: item.kind for item in credentials}
    assert kinds == {"openai": "api_key", "codex": "codex_oauth"}
    assert next(item for item in credentials if item.provider == "codex").revision == "rev-9"
    assert unsupported == ["e"] and providers["custom_endpoints"] == []


# ── The real worker, once (slow) ────────────────────────────────────────────


@pytest.mark.slow
def test_the_real_worker_runs_a_pack_task_as_a_real_agent_turn(tmp_path, monkeypatch, data_dir):
    """A real worker process (Row-Bot itself, the throwaway folder, the Agent runtime) against a
    scripted loopback model served like llama-server: the task's turn runs and is verified."""

    from tests.e2e.learning.scripted_model import ALIAS, ScriptedModel

    with ScriptedModel() as scripted:
        endpoint = {"id": "eval-scripted", "name": "Scripted", "base_url": scripted.base_url, "profile": "llama_cpp",
                    "execution_location": "local", "auth_required": False}
        ref = f"model:custom_openai_eval-scripted:{ALIAS}"
        spec = {"arms": [{"name": "main", "model_ref": ref}], "tools": ["calculator"],
                "providers": {"custom_endpoints": [endpoint], "local_model_settings": {}}, "code_backend": "local"}
        worker = eval_worker.EvalWorker(spec, person_data=data_dir, scratch=tmp_path / "temp")
        worker.start()
        try:
            task = next(item for item in visible_tasks() if item.pack == "document_lookups")
            frame = worker.run(task.to_dict(), "main", budget={"task_tokens": 100_000, "max_steps": None})
        finally:
            folder = worker.folder
            tail = worker.log_tail()
            worker.stop()
    case = frame["case"]
    # Verified either way (the scripted model only knows calculations).
    assert case["task_id"] == task.id and case["status"] in ("passed", "failed"), (case, worker.notes, tail[-2000:])
    assert case["tokens"] > 0 and frame["usage"]
    assert scripted.requests > 0 and not folder.exists()


def test_the_tasks_time_limit_reaches_a_local_request_stuck_in_its_runtime(data_dir, monkeypatch):
    """The worker runs each turn under a cancellation scope its timer cancels, so the limit ends a request
    that streams nothing (a model stuck in a tool call), not only the agent's checks between chunks."""

    import threading

    from row_bot import agent, models, threads
    from row_bot.cancellation import current_cancellation_scope
    from row_bot.tools import registry

    monkeypatch.setattr(threads, "create_thread", lambda *args, **kwargs: None)
    monkeypatch.setattr(models, "adopt_saved_default", lambda ref: None)
    monkeypatch.setattr(registry, "set_tool_config", lambda *args, **kwargs: None)
    monkeypatch.setattr(eval_worker, "_ledger_rows", lambda after: ([], 0))
    monkeypatch.setattr(eval_worker, "_forget_task", lambda thread_id: None)
    closed = threading.Event()

    def stuck(prompt, tools, config, stop_event=None):
        scope = current_cancellation_scope()
        assert scope is not None and scope.stop_event is stop_event
        scope.register(closed.set, "request")  # what a transport does when its request starts (#509)
        closed.wait(10)
        raise InterruptedError("execution_cancelled")
        yield  # pragma: no cover

    monkeypatch.setattr(agent, "stream_agent", stuck)
    task = next(item for item in visible_tasks() if item.pack == "document_lookups")
    spec = {"arms": [{"name": "new", "model_ref": "model:ollama:row-bot-personal-v1:abcd"}], "code_backend": "local"}
    message = {"id": 1, "task": task.to_dict(), "arm": "new", "budget": {"task_tokens": 1000}, "timeout": 0.1}

    frame = eval_worker._run_task(message, spec, [], eval_worker._TaskGate(), data_dir)  # noqa: SLF001

    assert closed.is_set()
    assert frame["case"]["status"] == "budget" and frame["case"]["detail"] == "ran out of time"


def test_row_bots_own_server_is_handed_over_while_it_runs_with_its_current_key(monkeypatch):
    from row_bot.providers import auth_store, custom

    endpoint = {"id": "row-bot-personal-row-bot", "name": "Personal model (Row-Bot)", "provider_id":
                "custom_openai_row-bot-personal-row-bot", "base_url": "http://127.0.0.1:8123/v1", "profile": "llama_cpp",
                "execution_location": "local", "auth_required": False, "managed": "learning", "enabled": True}
    monkeypatch.setattr(custom, "get_custom_endpoint", lambda provider: dict(endpoint))
    monkeypatch.setattr(custom, "managed_connection", lambda found, start=True: ("http://127.0.0.1:8124/v1", "key-1"))
    monkeypatch.setattr(auth_store, "get_provider_secret", lambda *args, **kwargs: pytest.fail("no stored key"))

    credentials, providers, unsupported = eval_worker.gather([
        eval_worker.WorkerArm("new", "model:custom_openai_row-bot-personal-row-bot:row-bot-personal-v2")])

    assert unsupported == []
    handed = providers["custom_endpoints"][0]
    assert handed["base_url"] == "http://127.0.0.1:8124/v1" and handed["auth_required"] is True
    assert "managed" not in handed  # in the worker it is a plain local endpoint
    assert [(item.provider, item.values["api_key"]) for item in credentials] == [
        ("custom_openai_row-bot-personal-row-bot", "key-1")]

    monkeypatch.setattr(custom, "managed_connection", lambda found, start=True: None)  # it can't run now
    _credentials, _providers, unsupported = eval_worker.gather([
        eval_worker.WorkerArm("new", "model:custom_openai_row-bot-personal-row-bot:row-bot-personal-v2")])
    assert unsupported == ["new"]


def test_personal_arms_free_the_card_from_the_built_in_server_unless_an_arm_runs_on_it(monkeypatch):
    import sys
    import types

    from row_bot.providers import custom

    released: list[bool] = []
    built_in = types.ModuleType("row_bot.local_runtime.server")
    built_in.release_gpu = lambda: released.append(True) or True
    monkeypatch.setitem(sys.modules, "row_bot.local_runtime.server", built_in)
    endpoints = {
        "custom_openai_row-bot-personal-row-bot": {"id": "row-bot-personal-row-bot", "profile": "llama_cpp",
                                                   "base_url": "http://127.0.0.1:8123/v1", "managed": "learning"},
        "custom_openai_llamacpp": {"id": "llamacpp", "profile": "llama_cpp", "base_url": "http://127.0.0.1:8125/v1",
                                   "managed": "local"},
    }
    monkeypatch.setattr(custom, "get_custom_endpoint", lambda provider: dict(endpoints[provider]))
    monkeypatch.setattr(custom, "managed_connection", lambda found, start=True: ("http://127.0.0.1:8124/v1", "key-1"))
    personal = eval_worker.WorkerArm("new", "model:custom_openai_row-bot-personal-row-bot:row-bot-personal-v2")
    on_built_in = eval_worker.WorkerArm("main", "model:custom_openai_llamacpp:qwen3.5-9b")

    eval_worker.gather([personal])
    assert released == [True]  # the personal arm loads alone

    released.clear()
    eval_worker.gather([personal, on_built_in])
    assert released == []  # the built-in server keeps running for its own arm


def test_each_arm_on_row_bots_server_hands_its_own_probe_to_the_worker(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    from row_bot.providers import custom

    probes = {model: {"ok": True, "model_id": model, "tool_calling": True, "tool_round_trip": True}
              for model in ("row-bot-personal-base", "row-bot-personal-v2")}
    endpoint = {"id": "row-bot-personal-row-bot", "provider_id": "custom_openai_row-bot-personal-row-bot",
                "base_url": "http://127.0.0.1:8123/v1", "profile": "llama_cpp", "auth_required": False,
                "managed": "learning", "model_probes": probes,
                "last_probe": probes["row-bot-personal-v2"]}
    stored = custom.get_custom_endpoint
    monkeypatch.setattr(custom, "get_custom_endpoint", lambda provider: dict(endpoint))
    monkeypatch.setattr(custom, "managed_connection", lambda found, start=True: ("http://127.0.0.1:8124/v1", "key-1"))

    _credentials, providers, unsupported = eval_worker.gather([
        eval_worker.WorkerArm("base", "model:custom_openai_row-bot-personal-row-bot:row-bot-personal-base"),
        eval_worker.WorkerArm("new", "model:custom_openai_row-bot-personal-row-bot:row-bot-personal-v2")])

    assert unsupported == []
    (handed,) = providers["custom_endpoints"]
    # In the worker (a fresh provider config), Row-Bot's readiness finds each arm's own probe.
    monkeypatch.setattr(custom, "get_custom_endpoint", stored)
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    custom.save_custom_endpoint(dict(handed), manage_secret=False)
    there = custom.get_custom_endpoint("custom_openai_row-bot-personal-row-bot")
    for model in probes:
        assert custom.custom_probe_for_model(there, model)["model_id"] == model


def test_a_local_endpoints_key_is_saved_with_its_endpoint_so_the_worker_can_use_it(memory_keyring, tmp_path,
                                                                                   monkeypatch):
    import row_bot.providers.config as provider_config
    from row_bot.providers import auth_store, custom, runtime

    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(custom, "refresh_custom_endpoint_models", lambda *args, **kwargs: [])
    provider = "custom_openai_row-bot-personal-row-bot"
    secrets: list[str] = []

    keys = eval_worker._seed_credentials([{"provider": provider, "kind": "api_key",  # noqa: SLF001
                                           "values": {"api_key": "key-1"}}], lambda frame: None, secrets)
    eval_worker._setup_providers({"providers": {"custom_endpoints": [{  # noqa: SLF001
        "id": "row-bot-personal-row-bot", "base_url": "http://127.0.0.1:8124/v1", "profile": "llama_cpp",
        "auth_required": True}]}}, [], keys)

    assert runtime.provider_status(provider)["configured"] is True  # Row-Bot's readiness asks this first
    assert auth_store.get_provider_secret(provider, "api_key") == "key-1" and "key-1" in secrets


def test_the_workers_copy_of_a_models_settings_keeps_whose_they_are(tmp_path, monkeypatch):
    """Learning's entries reach the worker still marked Learning's (served as trained, never given a preset or the
    person's choice), whatever the model is called; the person's own stay the person's."""
    from row_bot import models

    monkeypatch.setattr(models, "_SETTINGS_PATH", tmp_path / "model_settings.json")
    monkeypatch.setattr(models, "_local_model_settings", {})

    eval_worker._setup_providers({"providers": {"local_model_settings": {  # noqa: SLF001
        "arm-9b:abcd1234": {"context": 32768, "reasoning": "off", "owner": "learning"},
        "qwen3.5:9b": {"context": 16384}}}}, [])

    assert models.is_learning_local_entry(models.local_settings_key("ollama", "arm-9b:abcd1234"),
                                          models.local_model_settings("arm-9b:abcd1234"))
    assert models.person_local_model_settings("ollama", "arm-9b:abcd1234") == {}
    assert models.local_model_settings("qwen3.5:9b") == {"context": 16384}
    assert models.person_local_model_settings("ollama", "qwen3.5:9b") == {"context": 16384}


def test_only_a_passing_practice_task_brings_back_its_turn_as_sent(data_dir, monkeypatch):
    """L4b: the training data's practice slice is a passing practice task's last request and reply exactly as the real
    runtime sent them; a sample or hidden task, a failed one, or one not asked for never brings its turn back."""

    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    from row_bot import agent, models, threads
    from row_bot.learning.practice import generate
    from row_bot.tools import registry
    from tests.subsystem.learning.test_learning_practice import GOOD

    monkeypatch.setattr(threads, "create_thread", lambda *args, **kwargs: None)
    monkeypatch.setattr(models, "adopt_saved_default", lambda ref: None)
    monkeypatch.setattr(registry, "set_tool_config", lambda *args, **kwargs: None)
    monkeypatch.setattr(eval_worker, "_ledger_rows", lambda after: ([], 0))
    monkeypatch.setattr(eval_worker, "_forget_task", lambda thread_id: None)
    gate = eval_worker._TaskGate()  # noqa: SLF001
    schema = {"type": "function", "function": {"name": "workspace_read_file", "description": "Read a file.",
                                               "parameters": {"type": "object", "properties": {}}}}
    replies: dict[str, str] = {}

    def turn(prompt, tools, config, stop_event=None):
        # What the usage ledger's callback hands the gate around the turn's one model call.
        gate.sending([SystemMessage(content="You are Row-Bot."), HumanMessage(content=prompt)], [schema])
        gate.replied(LLMResult(generations=[[ChatGeneration(message=AIMessage(content=replies[prompt]))]]))
        yield ("done", replies[prompt])

    monkeypatch.setattr(agent, "stream_agent", turn)
    spec = {"arms": [{"name": "main", "model_ref": "model:openai:gpt-5.6-sol"}], "code_backend": "local"}
    practice = generate.task_from(GOOD, "document_lookups")
    sample = next(item for item in visible_tasks() if item.pack == "document_lookups")

    def run(task, answer, *, asked=True):
        replies[task.prompt] = answer
        message = {"id": 1, "task": task.to_dict(), "arm": "main", "budget": {"task_tokens": 100_000},
                   "timeout": 30, **({"turn": True} if asked else {})}
        return eval_worker._run_task(message, spec, [], gate, data_dir)  # noqa: SLF001

    kept = run(practice, practice.reference.answer)
    assert kept["case"]["status"] == "passed"
    assert kept["turn"]["purpose"] == "agent" and kept["turn"]["tools"] == [schema]
    assert [item["data"]["content"] for item in kept["turn"]["messages"]] == ["You are Row-Bot.", practice.prompt]
    assert kept["turn"]["reply"]["data"]["content"] == practice.reference.answer
    assert "turn" not in run(practice, practice.decoy.answer)  # it failed
    assert "turn" not in run(practice, practice.reference.answer, asked=False)
    assert "turn" not in run(sample, sample.reference.answer)  # a sample task's turn never leaves the worker


def test_the_runner_asks_for_turns_only_for_practice_tasks_and_keeps_a_passing_ones():
    from row_bot.learning.practice import generate
    from tests.subsystem.learning.test_learning_practice import GOOD

    class TurnWorker(FakeWorker):
        def run(self, task, arm, *, budget, timeout=0, **options):
            frame = super().run(task, arm, budget=budget, timeout=timeout)
            self.asked[-1] = (*self.asked[-1], options)
            if options.get("turn"):
                frame["turn"] = {"messages": [], "tools": None, "reply": {"type": "ai", "data": {"content": "x"}}}
            return frame

    worker = TurnWorker()
    runner = eval_worker.RuntimeRunner(worker, {"main": eval_worker.WorkerArm("main", "model:openai:gpt-5.6-sol")},
                                       keep_turns=True)
    practice = generate.task_from(GOOD, "document_lookups")
    arm, budget = Arm("main", "model:openai:gpt-5.6-sol"), Budget(task_tokens=50_000)

    kept = runner.run(practice, arm, budget=budget, meter=TokenMeter(10**6), arm_left=None)
    sample = runner.run(visible_tasks()[0], arm, budget=budget, meter=TokenMeter(10**6), arm_left=None)

    assert kept.turn is not None and sample.turn is None
    assert [asked[3] for asked in worker.asked] == [{"turn": True}, {}]


def test_an_endpoint_elsewhere_that_answers_empty_twice_fails_the_task_and_is_counted(data_dir, monkeypatch):
    """A custom endpoint elsewhere that sends no answer is asked once more, then its error ends the turn. In an
    evaluation that is the same failed, counted "no answer" a local model's empty turn is, never a model-call
    error dropped from the comparison."""

    import row_bot.providers.config as provider_config
    import row_bot.providers.runtime as runtime
    from row_bot import models, secret_store
    from langchain_core.tools import tool

    from row_bot.learning.evaluation import CaseResult
    from row_bot.providers import custom, usage_ledger
    from row_bot.tools import registry
    from tests.helpers.fake_chat_endpoint import MODEL, ScriptedReply, fake_chat_endpoint
    from tests.helpers.learning_turns import AgentTurns

    @tool
    def look(path: str) -> str:
        """List a folder."""
        return ""

    monkeypatch.setattr(provider_config, "CONFIG_PATH", data_dir / "providers.json")
    monkeypatch.setattr(secret_store, "_backend_override", secret_store.MemoryBackend())
    monkeypatch.setattr(models, "adopt_saved_default", lambda ref: None)
    monkeypatch.setattr(registry, "set_tool_config", lambda *args, **kwargs: None)
    monkeypatch.setattr(eval_worker, "_ledger_rows", lambda after: ([], 0))
    monkeypatch.setattr(eval_worker, "_forget_task", lambda thread_id: None)
    for name in ("on_chat_model_start", "on_llm_end", "on_llm_error", "raise_error"):
        monkeypatch.setattr(usage_ledger.UsageLedgerCallback, name, getattr(usage_ledger.UsageLedgerCallback, name))
    gate = eval_worker._TaskGate()  # noqa: SLF001 - the worker's own gate, on the usage ledger's callback
    eval_worker._install_gate(gate)  # noqa: SLF001
    task = next(item for item in visible_tasks() if item.pack == "document_lookups")

    with fake_chat_endpoint([ScriptedReply()]) as fake:
        custom.save_custom_endpoint({"id": "elsewhere", "base_url": fake.url, "transport": "openai_chat",
                                     "auth_required": False})
        model = runtime.create_chat_model(MODEL, provider_id=custom.custom_provider_id("elsewhere"))
        usage_ledger.attach_usage_ledger(model, provider_id=custom.custom_provider_id("elsewhere"), model_name=MODEL)
        turns = AgentTurns(monkeypatch, model, [look])
        spec = {"arms": [{"name": "main", "model_ref": turns.model_ref}], "code_backend": "local"}
        message = {"id": 1, "task": task.to_dict(), "arm": "main", "budget": {"task_tokens": 100_000}, "timeout": 30}
        frame = eval_worker._run_task(message, spec, [], gate, data_dir)  # noqa: SLF001

    assert len(fake.agent_requests()) == 2, "asked once more, then the turn ended"
    case = frame["case"]
    assert (case["status"], case["detail"], case["cause"]) == ("failed", "the turn ended without an answer", "no_answer")
    assert CaseResult(task.id, "pack", task.kind_of_work, case["status"], case["check"]).counted
