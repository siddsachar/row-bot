"""Serving a version (L2c, D10, O26, O30, O33): Ollama is automated (its own Qwen3.5 renderer and
parser, the served context and thinking off saved as the model's own settings, the catalog refreshed
from Ollama's answer), the other runtimes wait for the person with one command; a version is ready
only after Row-Bot's probe and one real Agent turn with a tool, and nothing half-working is left
in Ollama."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from row_bot.learning.training import hardware, server_files, serving

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]  # processes, paths and the model settings file


class FakeOllama:
    def __init__(self, *, version: str | None = "0.40.4", executable: str | None = "ollama", create_ok: bool = True,
                 base_url: str = "http://127.0.0.1:11434") -> None:
        self._version = version
        self._executable = executable
        self.create_ok = create_ok
        self.base_url = base_url
        self.created: list[tuple[str, str]] = []
        self.deleted: list[str] = []
        self.unloaded: list[str] = []

    def version(self):
        return self._version

    def executable(self):
        return self._executable

    def create(self, name, modelfile):
        self.created.append((name, Path(modelfile).read_text(encoding="utf-8")))
        return self.create_ok

    def unload(self, name):
        self.unloaded.append(name)
        return True

    def delete(self, name):
        self.deleted.append(name)
        return True


class FakeVerifier:
    def __init__(self, *, ready: bool = True, turn_ok: bool = True) -> None:
        self.ready = ready
        self.turn_ok = turn_ok
        self.calls: list[tuple] = []

    def probe(self, model_ref, *, runtime, endpoint=None, model_id=None):
        self.calls.append(("probe", model_ref, runtime, endpoint, model_id))
        return {"agent_ready": self.ready, "context": 32768, "errors": [] if self.ready else ["no tools"]}

    def tool_turn(self, model_ref):
        self.calls.append(("tool_turn", model_ref))
        return {"ok": self.turn_ok, "tool_calls": 1 if self.turn_ok else 0, "answered": self.turn_ok}


@pytest.fixture
def model_settings(tmp_path, monkeypatch):
    """Row-Bot's model settings file, isolated (the per-model settings are saved there)."""

    from row_bot import models

    monkeypatch.setattr(models, "_SETTINGS_PATH", tmp_path / "model_settings.json")
    monkeypatch.setattr(models, "_local_model_settings", {})
    return models


@pytest.fixture
def version_files(tmp_path):
    folder = tmp_path / "versions" / "v1"
    folder.mkdir(parents=True)
    gguf = folder / "row-bot-personal-v1-Q8_0.gguf"
    gguf.write_bytes(b"GGUF")
    return folder, gguf


def _serve_ollama(version_files, data_dir, *, ollama, verifier, catalog=None, saved=None):
    folder, gguf = version_files
    refreshed = catalog if catalog is not None else []
    return serving.serve("ollama", version=1, gguf=gguf, serve_context=32768, folder=folder, ollama=ollama,
                         verifier=verifier, catalog=lambda: refreshed.append(1) or 3,
                         save_model_settings=(lambda name, **values: saved.append((name, values)))
                         if saved is not None else None, root=data_dir)


def test_ollama_registers_the_gguf_with_its_renderer_and_context_and_is_ready_after_both_checks(
        version_files, data_dir, model_settings):
    ollama, verifier, refreshed, saved = FakeOllama(), FakeVerifier(), [], []

    outcome = _serve_ollama(version_files, data_dir, ollama=ollama, verifier=verifier, catalog=refreshed, saved=saved)

    tag = serving.ollama_tag(1, data_dir)
    assert outcome.state == "ready" and outcome.model_ref == f"model:ollama:{tag}"
    assert outcome.runtime_version == "0.40.4" and tag.startswith("row-bot-personal-v1:")
    [(name, modelfile)] = ollama.created
    folder, gguf = version_files
    assert name == tag and modelfile == (f"FROM {gguf.resolve()}\nRENDERER qwen3.5\nPARSER qwen3.5\n"
                                         "PARAMETER num_ctx 32768\n")
    assert (folder / "Modelfile").read_text(encoding="utf-8") == modelfile
    assert saved == [(tag, {"context": 32768, "reasoning": "off", "owner": "learning"})]  # O30, O24, #1045
    assert refreshed == [1]  # capabilities come from Ollama's own /api/show (O33)
    assert [call[0] for call in verifier.calls] == ["probe", "tool_turn"]
    assert ollama.deleted == [] and ollama.unloaded == [tag]  # no graphics memory held after the checks


def test_a_named_model_is_served_under_its_own_name_and_never_replaces_the_version(
        version_files, data_dir, model_settings):
    # The untouched starting model a first version is compared with (L2c2): its own Ollama model,
    # never written over the version's (the 5070 e2e caught that once).
    folder, gguf = version_files
    ollama, verifier, saved = FakeOllama(), FakeVerifier(), []

    outcome = serving.serve("ollama", version=1, gguf=gguf, serve_context=32768, folder=folder, ollama=ollama,
                            verifier=verifier, catalog=lambda: 3, root=data_dir, tag="row-bot-personal-base:abcd1234",
                            tool_turn=False, save_model_settings=lambda name, **values: saved.append(name))

    assert outcome.state == "ready" and outcome.model_ref == "model:ollama:row-bot-personal-base:abcd1234"
    assert [name for name, _ in ollama.created] == ["row-bot-personal-base:abcd1234"]
    assert serving.ollama_tag(1, data_dir) not in {name for name, _ in ollama.created}
    assert saved == ["row-bot-personal-base:abcd1234"] and ollama.unloaded == ["row-bot-personal-base:abcd1234"]
    assert [call[0] for call in verifier.calls] == ["probe"]  # it never learned the tool bridge


@pytest.mark.parametrize("ready, turn_ok, reason", [(False, True, "probe_failed"), (True, False, "tool_turn_failed")])
def test_a_version_that_fails_a_check_is_never_ready_and_is_taken_back_out_of_ollama(
        version_files, data_dir, model_settings, ready, turn_ok, reason):
    ollama, verifier, refreshed = FakeOllama(), FakeVerifier(ready=ready, turn_ok=turn_ok), []

    outcome = _serve_ollama(version_files, data_dir, ollama=ollama, verifier=verifier, catalog=refreshed)

    tag = serving.ollama_tag(1, data_dir)
    assert (outcome.state, outcome.reason) == ("failed", reason)
    assert ollama.deleted == [tag] and refreshed == [1, 1] and tag in ollama.unloaded
    assert model_settings.local_model_settings(tag) == {}  # its saved settings go with it
    assert ("tool_turn", outcome.model_ref) in verifier.calls if ready else len(verifier.calls) == 1
    assert version_files[1].is_file()  # the version's file stays: Try again needs no new export


@pytest.mark.parametrize("ollama, reason", [
    (FakeOllama(version=None), "not_running"),
    (FakeOllama(version=None, executable=None), "not_installed"),
    (FakeOllama(base_url="http://192.168.1.20:11434"), "not_local"),
    (FakeOllama(create_ok=False), "create_failed"),
])
def test_ollama_problems_are_said_and_nothing_is_checked(version_files, data_dir, model_settings, ollama, reason):
    verifier = FakeVerifier()

    outcome = _serve_ollama(version_files, data_dir, ollama=ollama, verifier=verifier)

    assert (outcome.state, outcome.reason) == ("failed", reason) and verifier.calls == []
    if reason == "not_local":
        assert ollama.created == []  # the files never leave this computer


def test_a_runtime_the_person_starts_waits_for_them_with_one_command_then_is_checked(version_files, data_dir):
    folder, gguf = version_files
    listed: list = [None]
    registered: list = []
    verifier = FakeVerifier()

    def serve():
        return serving.serve("llama_cpp", version=1, gguf=gguf, serve_context=32768, folder=folder,
                             verifier=verifier, list_models=lambda url: listed[0],
                             register=lambda runtime, *, serve_context: registered.append((runtime, serve_context))
                             or "custom_openai_row-bot-personal-llama-cpp", root=data_dir)

    waiting = serve()
    assert (waiting.state, waiting.reason) == ("waiting_for_you", "not_running")
    assert waiting.command == (f'llama-server -m "{gguf.resolve()}" -a row-bot-personal-v1 --host 127.0.0.1 '
                               "--port 8181 -c 32768 -ngl 99 --jinja --offline --no-webui --reasoning off")
    listed[0] = ["some-other-model"]
    assert serve().reason == "not_loaded" and registered == [] and verifier.calls == []

    listed[0] = ["row-bot-personal-v1"]
    ready = serve()

    assert ready.state == "ready" and registered == [("llama_cpp", 32768)]
    assert ready.model_ref == "model:custom_openai_row-bot-personal-llama-cpp:row-bot-personal-v1"
    assert verifier.calls[0] == ("probe", ready.model_ref, "llama_cpp", "custom_openai_row-bot-personal-llama-cpp",
                                 "row-bot-personal-v1")


def test_each_runtimes_command_and_which_this_computer_offers(tmp_path, monkeypatch):
    gguf = tmp_path / "v1.gguf"
    lms = serving.command_for("lmstudio", gguf=gguf, version=2, serve_context=32768)
    vllm = serving.command_for("vllm", gguf=gguf, version=2, serve_context=32768, base_model=tmp_path / "base",
                               adapter=tmp_path / "adapter")

    assert lms == (f'lms import "{gguf.resolve()}" && lms load row-bot-personal-v2 --identifier row-bot-personal-v2 '
                   "--context-length 32768")
    assert "--enable-lora" in vllm and f"row-bot-personal-v2=\"{(tmp_path / 'adapter').resolve()}\"" in vllm
    assert "--host 127.0.0.1" in vllm
    monkeypatch.setattr(sys, "platform", "win32")
    assert serving.available_runtimes() == ("ollama", "lmstudio", "llama_cpp")
    monkeypatch.setattr(sys, "platform", "linux")
    assert serving.available_runtimes() == ("ollama", "lmstudio", "llama_cpp", "vllm")


def test_two_data_folders_never_share_an_ollama_model(tmp_path):
    one, two = tmp_path / "a", tmp_path / "b"

    assert serving.ollama_tag(3, one) != serving.ollama_tag(3, two)
    assert serving.ollama_tag(3, one) == serving.ollama_tag(3, one)
    assert serving.ollama_tag(3, one).split(":")[0] == "row-bot-personal-v3"


def test_only_a_server_on_this_computer_is_asked_for_its_models():
    assert serving.served_models("http://192.168.1.20:1234/v1") is None
    assert serving.served_models("https://example.com/v1") is None


def test_ollama_create_gets_no_secrets_from_row_bots_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-for-ollama")
    monkeypatch.setenv("OLLAMA_MODELS", str(tmp_path / "models"))
    seen = {}

    def runner(argv, *, cwd, env, timeout, check):
        seen.update(argv=argv, env=env, cwd=cwd)
        return SimpleNamespace(code=0)

    modelfile = tmp_path / "Modelfile"
    modelfile.write_text("FROM x\n", encoding="utf-8")
    runtime = serving.OllamaRuntime("http://127.0.0.1:11434", executable="ollama", runner=runner)

    assert runtime.create("row-bot-personal-v1:abcd1234", modelfile) is True
    assert seen["argv"] == ["ollama", "create", "row-bot-personal-v1:abcd1234", "-f", str(modelfile)]
    assert "OPENAI_API_KEY" not in seen["env"] and seen["env"]["OLLAMA_HOST"] == "http://127.0.0.1:11434"
    assert seen["env"]["OLLAMA_MODELS"] == str(tmp_path / "models")  # the person's own Ollama store


def test_a_saved_context_and_thinking_off_are_how_row_bot_serves_that_model(model_settings):
    models = model_settings

    models.set_local_model_settings("row-bot-personal-v1:abcd1234", context=32768, reasoning="off")

    assert models.local_model_settings("row-bot-personal-v1:abcd1234") == {"context": 32768, "reasoning": "off"}
    assert models.local_model_settings("qwen3:8b") == {}
    assert models._local_num_ctx_for("row-bot-personal-v1:abcd1234") <= 32768  # noqa: SLF001 - O30
    import json

    saved = json.loads(models._SETTINGS_PATH.read_text(encoding="utf-8"))  # noqa: SLF001
    assert saved["local_model_settings"] == {"row-bot-personal-v1:abcd1234": {"context": 32768, "reasoning": "off"}}
    with pytest.raises(ValueError):
        models.set_local_model_settings("qwen3:8b", reasoning="high")
    models.clear_local_model_settings("row-bot-personal-v1:abcd1234")
    assert models.local_model_settings("row-bot-personal-v1:abcd1234") == {}


@pytest.fixture
def check_turn(monkeypatch):
    """The check turn's Agent turn, scripted: the events ``stream_agent`` yields (``script``), what it was
    asked (``seen``) and the conversations removed after it (``removed``)."""

    from row_bot import agent, thread_cleanup, threads

    turn = SimpleNamespace(script=[], seen={}, removed=[])
    monkeypatch.setattr(thread_cleanup, "delete_thread", lambda thread_id: turn.removed.append(thread_id))
    monkeypatch.setattr(threads, "_purge_thread_rows", lambda thread_id: turn.removed.append(thread_id))

    def stream(prompt, tools, config, stop_event=None):
        turn.seen.update(prompt=prompt, tools=tools, config=config["configurable"])
        yield from turn.script

    monkeypatch.setattr(agent, "stream_agent", stream)
    return turn


def _called(name: str, result: str) -> list[tuple[str, dict]]:
    """One tool call and its result, as the Agent turn reports them."""

    return [("tool_call", {"name": name}), ("tool_done", {"raw_name": name, "content": result})]


def test_the_check_turn_passes_only_with_a_tool_call_and_its_result_and_leaves_no_chat(check_turn):
    check_turn.script[:] = [*_called("calculate", "1234 * 5678 = 7006652"), ("done", "1234 * 5678 = 7,006,652")]

    passed = serving.agent_tool_turn("model:ollama:row-bot-personal-v1:abcd1234")

    seen = check_turn.seen
    assert passed["ok"] and passed["tool_calls"] == 1 and passed["answered"] and passed["result_held"]
    assert seen["prompt"] == serving.CHECK_PROMPT and seen["tools"] == ["calculator"]
    assert seen["config"]["thread_id"].startswith("learning-check-") and seen["config"]["approval_mode"] == "approve"
    assert check_turn.removed == [seen["config"]["thread_id"]] * 2  # never a chat in the list

    check_turn.script[:] = [("done", "7006652")]  # answered without the tool
    assert serving.agent_tool_turn("model:x").get("ok") is False
    check_turn.script[:] = [*_called("calculate", "1234 * 5678 = 7006652"), ("done", "It is about seven million.")]
    assert serving.agent_tool_turn("model:x").get("ok") is False
    check_turn.script[:] = [("tool_call", {"name": "shell"}), ("interrupt", {}), ("done", "7006652")]
    asked = serving.agent_tool_turn("model:x")
    assert asked["ok"] is False and asked["errors"] == ["asked_for_approval"]


def test_a_check_turn_whose_tool_calls_all_fail_fails_however_right_its_answer(check_turn):
    # L-1: v1 called "calculator:calculate" through tool_invoke, was told three times that no such tool exists,
    # then answered 7006652 by itself. The check passed it and it was made ready, its tool calls all failing.
    unknown = json.dumps({"ok": False, "error": {"code": "unknown_tool",
                                                 "message": "target is no longer available in this invocation"}})
    check_turn.script[:] = [*_called("tool_invoke", unknown) * 3, ("done", "7006652")]

    failed = serving.agent_tool_turn("model:x")

    assert failed["ok"] is False and failed["answered"] and not failed["result_held"]
    assert (failed["tool_calls"], failed["tool_results"], failed["failed_results"]) == (3, 3, 3)
    # A call that worked but whose result isn't the answer, answered from the model's own sum: still not ready.
    check_turn.script[:] = [*_called("tool_invoke", "1234 + 5678 = 6912"), ("done", "7006652")]
    assert serving.agent_tool_turn("model:x")["ok"] is False


def test_a_check_turn_that_finds_the_tool_and_answers_with_its_result_passes(check_turn):
    found = json.dumps({"ok": True, "query": "calculator", "results": [
        {"name": "calculate", "source": "core", "description": "Evaluate a math expression.", "input_schema": {}}]})
    refused = json.dumps({"ok": False, "error": {"code": "invalid_arguments", "fields": ["expression"]}})
    # A first call refused and put right, through the bridge, as a served personal model reaches the calculator.
    check_turn.script[:] = [*_called("tool_search", found), *_called("tool_invoke", refused),
                            *_called("tool_invoke", "1234 * 5678 = 7006652"), ("done", "7,006,652")]

    passed = serving.agent_tool_turn("model:x")

    assert passed["ok"] is True and passed["result_held"]
    assert (passed["tool_calls"], passed["tool_results"], passed["failed_results"]) == (3, 3, 1)


class _HoldsVerifier(FakeVerifier):
    """Notes whether Learning's lease says a check holds the card while each check runs."""

    def __init__(self, *, fail: bool = False) -> None:
        super().__init__()
        self.fail = fail
        self.held: list[bool] = []

    def probe(self, model_ref, **kwargs):
        from row_bot.learning import lease

        self.held.append(lease.evaluation_holds())
        return super().probe(model_ref, **kwargs)

    def tool_turn(self, model_ref):
        from row_bot.learning import lease

        self.held.append(lease.evaluation_holds())
        if self.fail:
            raise RuntimeError("the model's runtime went away")
        return super().tool_turn(model_ref)


def test_a_versions_ready_check_holds_the_card_while_it_runs_and_not_after(version_files, data_dir, model_settings):
    # Row-Bot gives local models' memory back when it is idle (local_release); never in the middle of a check.
    from row_bot.learning import lease

    assert lease.evaluation_holds() is False
    verifier = _HoldsVerifier()
    assert _serve_ollama(version_files, data_dir, ollama=FakeOllama(), verifier=verifier, saved=[]).state == "ready"
    assert verifier.held == [True, True] and lease.evaluation_holds() is False

    failing = _HoldsVerifier(fail=True)
    with pytest.raises(RuntimeError):
        _serve_ollama(version_files, data_dir, ollama=FakeOllama(), verifier=failing, saved=[])
    assert failing.held == [True, True] and lease.evaluation_holds() is False


def test_the_check_turn_holds_the_card_while_it_runs_and_not_after_even_when_it_fails(check_turn, monkeypatch):
    # A model's check (C1 Part 4) runs the check turn without ``serve``.
    from row_bot import agent
    from row_bot.learning import lease

    held: list[bool] = []

    def stream(prompt, tools, config, stop_event=None):
        held.append(lease.evaluation_holds())
        yield from [*_called("calculate", "1234 * 5678 = 7006652"), ("done", "7006652")]

    monkeypatch.setattr(agent, "stream_agent", stream)
    assert serving.agent_tool_turn("model:x")["ok"] and held == [True] and lease.evaluation_holds() is False

    def broken(prompt, tools, config, stop_event=None):
        held.append(lease.evaluation_holds())
        raise RuntimeError("the runtime went away")

    monkeypatch.setattr(agent, "stream_agent", broken)
    assert serving.agent_tool_turn("model:x")["ok"] is False
    assert held == [True, True] and lease.evaluation_holds() is False


# ── Row-Bot's own server (L2x, O75) ──────────────────────────────────────────


class FakeServer:
    """Row-Bot's own model server as ``serve`` uses it (the real one: ``test_learning_llama_server.py``)."""

    def __init__(self, *, files: str = "installed", load_error: str | None = None) -> None:
        self._files = files
        self.load_error = load_error
        self.registered: list[tuple[str, str, int]] = []
        self.unregistered: list[str] = []
        self.loaded: list[str] = []
        self.unloaded: list[str] = []
        self.held = 0
        self.held_during_checks = False

    def files(self):
        return SimpleNamespace(installed=self._files == "installed", state=self._files)

    def register(self, name, gguf, context):
        self.registered.append((name, Path(gguf).name, int(context)))

    def unregister(self, name):
        self.unregistered.append(name)

    def hold(self):
        import contextlib

        @contextlib.contextmanager
        def held():
            self.held += 1
            try:
                yield None
            finally:
                self.held -= 1

        return held()

    def load(self, name):
        from row_bot.learning.training.llama_server import ServerError

        if self.load_error:
            raise ServerError(self.load_error)
        self.loaded.append(name)

    def unload(self, name):
        self.unloaded.append(name)


class HeldVerifier(FakeVerifier):
    def __init__(self, server: FakeServer, **options) -> None:
        super().__init__(**options)
        self.server = server

    def probe(self, model_ref, **options):
        self.server.held_during_checks = self.server.held > 0
        return super().probe(model_ref, **options)


def test_row_bot_registers_the_gguf_loads_it_checks_it_and_gives_its_memory_back(version_files, data_dir):
    folder, gguf = version_files
    server = FakeServer()
    verifier = HeldVerifier(server)

    ready = serving.serve("row_bot", version=1, gguf=gguf, serve_context=32768, folder=folder, verifier=verifier,
                          managed=server)

    assert ready.state == "ready" and ready.runtime_version == "b11669"
    assert ready.model_ref == "model:custom_openai_row-bot-personal-row-bot:row-bot-personal-v1"
    assert server.registered == [("row-bot-personal-v1", gguf.name, 32768)]
    assert server.loaded == ["row-bot-personal-v1"] and server.unloaded == ["row-bot-personal-v1"]
    assert server.held_during_checks and server.held == 0  # running through the checks, released after
    assert verifier.calls == [("probe", ready.model_ref, "row_bot", "custom_openai_row-bot-personal-row-bot",
                               "row-bot-personal-v1"), ("tool_turn", ready.model_ref)]
    assert not server.unregistered


def test_a_version_that_fails_its_check_in_row_bot_is_taken_off_the_servers_list(version_files, data_dir):
    folder, gguf = version_files
    server = FakeServer()

    failed = serving.serve("row_bot", version=1, gguf=gguf, serve_context=32768, folder=folder,
                           verifier=FakeVerifier(turn_ok=False), managed=server)

    assert failed.state == "failed" and failed.reason == "tool_turn_failed"
    assert server.unregistered == ["row-bot-personal-v1"]


@pytest.mark.parametrize(("files", "load_error", "reason"), [
    ("not_installed", None, "server_missing"), ("unavailable", None, "server_unavailable"),
    ("installed", "load_failed", "load_failed"), ("installed", "crashed", "server_failed"),
    ("installed", "start_failed", "server_failed"),
])
def test_row_bots_server_problems_are_said(version_files, data_dir, files, load_error, reason):
    folder, gguf = version_files
    server = FakeServer(files=files, load_error=load_error)
    verifier = FakeVerifier()

    failed = serving.serve("row_bot", version=1, gguf=gguf, serve_context=32768, folder=folder, verifier=verifier,
                           managed=server)

    assert failed.state == "failed" and failed.reason == reason and not verifier.calls
    if files != "installed":
        assert not server.registered  # nothing is put on a list it can't serve


def test_the_starting_model_runs_in_row_bot_under_its_own_name_with_the_probe_only(version_files, data_dir):
    folder, gguf = version_files
    server = FakeServer()
    verifier = FakeVerifier()

    ready = serving.serve("row_bot", version=1, gguf=gguf, serve_context=32768, folder=folder, verifier=verifier,
                          managed=server, tag="row-bot-personal-base", tool_turn=False)

    assert ready.state == "ready" and ready.model_ref.endswith(":row-bot-personal-base")
    assert [call[0] for call in verifier.calls] == ["probe"]


def test_new_versions_run_in_row_bot_where_it_can_and_in_ollama_where_it_cant(monkeypatch):
    from row_bot.learning.training import hardware, lockfile

    card = hardware.classify([hardware.Gpu("NVIDIA GeForce RTX 5090", 32_607, "610.60")])
    monkeypatch.setattr(lockfile, "tools_platform", lambda platforms=None: "windows-x64")
    monkeypatch.setattr(sys, "platform", "win32")

    assert serving.effective_runtime(None, card) == "row_bot"  # the default (O75)
    assert serving.effective_runtime("row_bot", card) == "row_bot"
    assert serving.effective_runtime("ollama", card) == "ollama"  # the person's choice stays
    assert serving.effective_runtime("lmstudio", card) == "lmstudio"
    assert serving.available_runtimes(card) == ("row_bot", "ollama", "lmstudio", "llama_cpp")
    no_card = hardware.classify([])
    assert serving.effective_runtime("row_bot", no_card) == "ollama"  # not on this computer: Ollama
    assert "row_bot" not in serving.available_runtimes(no_card)
    monkeypatch.setattr(lockfile, "tools_platform", lambda platforms=None: None)  # a Mac, an Arm laptop
    assert serving.effective_runtime(None, card) == "ollama"


def test_the_check_turns_time_limit_reaches_a_request_stuck_in_the_runtime(monkeypatch):
    import threading

    from row_bot import agent, thread_cleanup, threads
    from row_bot.cancellation import current_cancellation_scope

    monkeypatch.setattr(thread_cleanup, "delete_thread", lambda thread_id: None)
    monkeypatch.setattr(threads, "_purge_thread_rows", lambda thread_id: None)
    closed = threading.Event()

    def stuck(prompt, tools, config, stop_event=None):
        scope = current_cancellation_scope()
        assert scope is not None  # the turn runs under a scope, as a chat does
        scope.register(closed.set, "request")  # a transport registers its request when it starts (#509)
        closed.wait(10)  # a request that streams nothing until it is closed
        raise InterruptedError("execution_cancelled")
        yield  # pragma: no cover - a generator, like the real one

    monkeypatch.setattr(agent, "stream_agent", stuck)

    result = serving.agent_tool_turn("model:x", timeout=0.1)

    assert closed.is_set() and result["timed_out"] and result["ok"] is False


@pytest.mark.skipif(not server_files.plan("cu130"), reason="Row-Bot's own server has no build for this platform")
def test_runs_in_offers_row_bots_own_runner_before_anything_else_asked_about_the_card(monkeypatch):
    # FL4: right after a start nothing has checked the card yet; a computer with an NVIDIA card still has one.
    hardware.forget()
    monkeypatch.setattr(hardware, "detect",
                        lambda: hardware.classify([hardware.Gpu("NVIDIA RTX 5090", 32607, "610")]))

    assert serving.ROW_BOT in serving.available_runtimes()
    assert serving.effective_runtime(None) == serving.ROW_BOT
