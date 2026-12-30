"""A new person's first message and the check of the model they just chose.

A server's model is checked (a reply, a tool call, its answer read back) before Row-Bot counts on it. The
check takes seconds, and a first message sent meanwhile was refused with "Probe it in Settings › Models",
with nothing telling the open page that the check had ended. Now the message waits for the check, which its
turn starts when none runs. A loopback fake stands in for the server; no real model is asked.
"""

from __future__ import annotations

import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from row_bot.application import client_first_run, live_updates, model_wait, workspace_setup
from row_bot.providers import custom
from scripts import dummy_openai_endpoint as fake_model

pytestmark = pytest.mark.subsystem

SERVICE = SimpleNamespace(readiness_factory=None)


class _Server:
    """An OpenAI-compatible server whose answers wait while ``held``; it counts the chats it was asked."""

    def __init__(self) -> None:
        self.go = threading.Event()
        self.go.set()
        self.asked = threading.Event()
        self.chats: list[str] = []
        self.streamed: list[bool] = []
        self.refuses = False
        fake = self

        class Handler(fake_model.DummyOpenAIHandler):
            def log_message(self, *args: object) -> None:
                return

            def do_GET(self) -> None:  # noqa: N802
                self._send_json({"object": "list", "data": [
                    {"id": name, "object": "model", "context_length": 131072} for name in ("first", "second")]})

            def do_POST(self) -> None:  # noqa: N802
                fake.asked.set()
                fake.go.wait(20)
                if fake.refuses:
                    self._read_json()
                    self._send_json({"error": {"message": "no such model"}}, status=404)
                    return
                super().do_POST()

            def _read_json(self):  # noqa: ANN202
                payload = super()._read_json()
                fake.chats.append(str(payload.get("model")))
                fake.streamed.append(bool(payload.get("stream")))
                return payload

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}/v1"
        threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self) -> None:
        self.go.set()
        self.http.shutdown()
        self.http.server_close()


def _let_checks_end() -> None:
    """A check goes on by itself after its turn was stopped. The next test's server and models have the same
    names, so its first message would join that check, and hear that it ended."""
    for thread in threading.enumerate():
        if thread.name == "row-bot-first-use-check":
            thread.join(20)
    assert custom._running_checks == [], "A model check still runs after its test"  # noqa: SLF001


@pytest.fixture
def server(tmp_path, monkeypatch):
    import row_bot.providers.config as provider_config
    from row_bot.application import client_diagnosis

    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(provider_config, "CONFIG_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(client_diagnosis, "_scheduler", None)
    workspace_setup.forget_model_readiness()
    fake = _Server()
    custom.save_custom_endpoint({"id": "found", "name": "LM Studio", "base_url": fake.url, "profile": "lmstudio",
                                 "execution_location": "local", "auth_required": False}, manage_secret=False)
    custom.refresh_custom_endpoint_models("found")
    yield fake
    fake.go.set()
    try:
        _let_checks_end()
    finally:
        fake.close()
        workspace_setup.forget_model_readiness()


FIRST, SECOND = "model:custom_openai_found:first", "model:custom_openai_found:second"


def _controls(ref: str = FIRST, mode: str = "agent") -> dict:
    return {"model_selection": {"provider_id": "custom_openai_found", "model_ref": ref}, "runtime_mode": mode}


def _models_revision() -> int:
    return live_updates.live_updates.frame()["topics"]["models"]


def test_a_model_not_checked_yet_takes_a_message_and_never_asks_the_person_to_probe(server):
    status = workspace_setup.model_status(SERVICE, _controls())

    assert (status["state"], status["fix"]) == ("checking", None)
    assert "Probe" not in status["reason"] and "Settings" not in status["reason"]
    assert workspace_setup.generation_readiness(SERVICE, _controls()) is True


def test_a_turn_waits_for_the_running_check_and_does_not_start_a_second(server):
    server.go.clear()
    check = threading.Thread(target=custom.probe_custom_endpoint, args=("found", "first"), daemon=True)
    check.start()
    assert server.asked.wait(10)
    assert "is checking" in workspace_setup.model_status(SERVICE, _controls())["reason"]

    waited: list[bool] = []
    turn = threading.Thread(target=lambda: waited.append(custom.check_before_first_use(FIRST)), daemon=True)
    turn.start()
    turn.join(0.3)
    assert turn.is_alive()  # it waits; nothing was refused
    server.go.set()
    turn.join(20)
    check.join(20)

    assert waited == [True]
    asked = len(server.chats)
    assert workspace_setup.model_status(SERVICE, _controls())["state"] == "ready"
    assert custom.check_before_first_use(FIRST) is False  # checked: the next turn waits for nothing
    assert len(server.chats) == asked


def test_a_turn_starts_the_check_when_none_runs_and_each_model_keeps_its_own(server):
    assert custom.check_before_first_use(FIRST) is True
    assert custom.check_before_first_use(SECOND) is True

    # Checking the second doesn't forget the first: two chats on two models of one server don't check in turns.
    for ref in (FIRST, SECOND):
        assert workspace_setup.model_status(SERVICE, _controls(ref))["state"] == "ready"
        assert custom.check_before_first_use(ref) is False


def test_the_persons_stop_ends_the_wait(server):
    server.go.clear()
    stop = threading.Event()
    turn = threading.Thread(target=custom.check_before_first_use, args=(FIRST, stop), daemon=True)
    turn.start()
    assert server.asked.wait(10)
    stop.set()
    turn.join(5)
    assert not turn.is_alive()


def test_every_open_page_hears_that_a_check_ended_and_that_a_server_was_added(server):
    before = _models_revision()
    custom.probe_custom_endpoint("found", "first")
    ended = _models_revision()
    assert ended > before

    custom.save_custom_endpoint({"id": "by-hand", "name": "vLLM", "base_url": server.url, "profile": "vllm",
                                 "execution_location": "local", "auth_required": False}, manage_secret=False)
    added = _models_revision()
    assert added > ended
    custom.refresh_custom_endpoint_models("by-hand")
    listed = _models_revision()
    assert listed > added
    custom.refresh_custom_endpoint_models("by-hand")
    assert _models_revision() == listed  # the same list again is no news


def test_connecting_ollama_tells_open_pages_its_models_are_listed(server, monkeypatch):
    from row_bot.application import client_local_servers as servers
    from row_bot.providers import model_catalog_cache

    monkeypatch.setattr(servers, "known", lambda: (servers.Known("ollama", "Ollama", 11434, "/api/tags"),))
    monkeypatch.setattr(servers, "_probe", lambda target: {"models": ["qwen3.8:27b"]})
    monkeypatch.setattr(model_catalog_cache, "refresh_model_catalog_cache", lambda **_kwargs: None)
    before = _models_revision()
    servers.connect("ollama", 11434)
    assert _models_revision() > before


def test_a_check_that_ran_out_of_time_is_tried_again_and_never_kept(server, monkeypatch):
    tries: list[str] = []

    def slow(endpoint: str, model: str, **_kwargs: object) -> dict:
        tries.append(model)
        return {"ok": False}  # out of time: nothing is kept

    monkeypatch.setattr(custom, "_probe_custom_endpoint", slow)
    assert custom.check_before_first_use(FIRST) is True
    assert tries == ["first"] * custom.FIRST_CHECK_TRIES
    assert custom.awaits_check("custom_openai_found", "first") is True


def test_a_turn_on_an_unchecked_model_goes_on_to_the_model_once_checked(server, monkeypatch):
    from row_bot import agent

    class Reached(Exception):
        pass

    seen: list[str] = []

    def graph(*_args: object, **_kwargs: object) -> None:
        seen.append(workspace_setup.model_status(SERVICE, _controls())["state"])
        raise Reached

    monkeypatch.setattr(agent, "get_agent_graph", graph)
    config = {"configurable": {"thread_id": "first-chat", "model_override": FIRST, "runtime_surface": "normal_chat",
                               "runtime_mode": "agent"}}
    with pytest.raises(Reached):
        list(agent.stream_agent_without_backup("What can you do for me?", [], config))
    assert seen == ["ready"]


def _listed() -> dict[str, tuple[str, bool]]:
    from row_bot.providers.client_status import list_cached_models

    return {row.model_id: (row.check, row.runtime_ready)
            for row in list_cached_models(provider_id="custom_openai_found", surface="chat", readiness=True).items}


def _wait_for_check(model: str) -> None:
    running = custom._running_check("custom_openai_found", model)
    assert running is None or running.done.wait(20)


def test_each_model_of_a_server_has_its_own_check_and_only_that_one_is_asked(server):
    custom.probe_custom_endpoint("found", "first")
    assert _listed() == {"first": ("", True), "second": ("waiting", False)}

    server.chats.clear()
    server.go.clear()
    assert custom.start_check(SECOND) is True
    assert _listed()["second"] == ("running", False)
    server.go.set()
    _wait_for_check("second")

    assert _listed() == {"first": ("", True), "second": ("", True)}
    assert set(server.chats) == {"second"}


def test_a_model_that_failed_its_check_can_be_checked_again(server):
    server.refuses = True
    assert custom.start_check(SECOND) is True
    _wait_for_check("second")
    assert _listed()["second"] == ("failed", False)

    server.refuses = False
    assert custom.start_check(SECOND) is True
    _wait_for_check("second")
    assert _listed()["second"] == ("", True)


def test_only_a_model_that_an_added_server_lists_can_be_checked(server):
    assert custom.start_check("model:openai:gpt-5") is False
    assert custom.start_check("model:custom_openai_found:not-listed") is False
    assert custom.start_check("model:custom_openai_gone:first") is False
    assert server.chats == []


def test_making_a_model_the_main_one_checks_it_and_no_other(server):
    custom.check_once_chosen(SECOND)
    _wait_for_check("second")
    assert set(server.chats) == {"second"}

    asked = len(server.chats)
    custom.check_once_chosen(SECOND)  # checked already
    custom.check_once_chosen("model:openai:gpt-5")
    _wait_for_check("second")
    assert len(server.chats) == asked


def test_a_client_made_before_the_check_streams_once_the_check_has_passed(server):
    """The first run asks the model one thing before its check ends; the first chat then uses that same client."""
    from row_bot import models

    tool = {"type": "function", "function": {"name": "look", "description": "Look.", "parameters": {"type": "object", "properties": {}}}}
    models.clear_llm_cache()
    client = models.get_llm_for(FIRST)
    assert custom.probe_custom_endpoint("found", "first")["streaming_tool_calling"] is True
    server.streamed.clear()

    assert models.get_llm_for(FIRST) is client
    assert list(client.bind_tools([tool]).stream("Hello"))
    assert server.streamed == [True]
    models.clear_llm_cache()


def test_a_model_that_fails_its_check_says_why_in_plain_words(server, monkeypatch):
    from row_bot import agent

    server.refuses = True
    monkeypatch.setattr(agent, "get_agent_graph", lambda *args, **kwargs: pytest.fail("it can't answer"))
    config = {"configurable": {"thread_id": "first-chat", "model_override": FIRST, "runtime_surface": "normal_chat",
                               "runtime_mode": "agent"}}
    [(kind, words)] = list(agent.stream_agent_without_backup("Hello", [], config))
    assert kind == "error"
    assert words.startswith("first can't answer: ")
    assert "proven" not in words and "Agent-ready" not in words


def test_the_chat_says_it_checks_the_model_while_the_turn_waits(server):
    probe = model_wait._probe(FIRST)
    assert probe is not None and probe() == "checking"
    custom.probe_custom_endpoint("found", "first")
    assert probe() == "reading"
    assert model_wait._probe(FIRST) is None  # checked before the turn: this server tells nothing


def test_home_does_not_call_a_model_not_checked_yet_a_problem(server, monkeypatch):
    from row_bot import models, status_checks

    monkeypatch.setattr(models, "_current_model", FIRST)
    check = status_checks.check_active_model()
    assert check.status == "ok", check.detail
    assert "Probe" not in check.detail


def test_home_hears_when_a_check_changes_what_needs_the_person(server):
    from row_bot import status_checks
    from row_bot.application import client_diagnosis

    def topic() -> int:
        return live_updates.live_updates.frame()["topics"]["monitor"]

    def record(status: str) -> None:
        client_diagnosis._record(client_diagnosis._results(
            (lambda: status_checks.CheckResult("Model", status, "words", settings_tab="Models"),), network=False))

    record("error")
    raised = topic()
    record("error")
    assert topic() == raised  # nothing new
    record("ok")
    assert topic() > raised


def test_a_servers_other_models_can_be_picked_before_their_check(server, monkeypatch, tmp_path):
    """Main model said "No models yet" after a server was added by hand, and its second model could never be
    picked: Probe checks the models in use, and only a checked one could be used."""
    from row_bot.providers import client_status

    monkeypatch.setattr(client_status, "_BUILT_MAX_AGE_SECONDS", 0)
    offered = {option["selection_ref"]: option["available"] for option in client_status.picker_choices("chat")}
    assert offered.get(FIRST) is True and offered.get(SECOND) is True
    # Not counted as ready, and offered for chat only.
    rows = {row.selection_ref: row for row in client_status.list_cached_models(readiness=True).items}
    assert (rows[FIRST].runtime_ready, rows[FIRST].runtime_state) == (False, "unknown")
    assert client_first_run._local_endpoint_lists("custom_openai_found", "second")


def test_two_first_messages_at_once_share_one_check(server, monkeypatch):
    started: list[str] = []
    go = threading.Event()

    def check(endpoint: str, model: str, **_kwargs: object) -> dict:
        started.append(model)
        go.wait(10)
        custom._store_custom_endpoint_probe(endpoint, {  # noqa: SLF001
            "ok": True, "model_id": model, "chat_ok": True, "tool_calling": True, "tool_round_trip": True})
        return {"ok": True}

    monkeypatch.setattr(custom, "_probe_custom_endpoint", check)
    turns = [threading.Thread(target=custom.check_before_first_use, args=(FIRST,), daemon=True) for _ in range(4)]
    for turn in turns:
        turn.start()
    go.set()
    for turn in turns:
        turn.join(10)
    assert started == ["first"]


def test_a_check_that_ends_as_a_message_arrives_is_not_made_again(server, monkeypatch):
    awaits_check, started = custom.awaits_check, []

    def awaits(provider: str, model: str) -> bool:
        unknown = awaits_check(provider, model)
        if unknown:  # The other message's check ends right after this one saw that there was none.
            custom._store_custom_endpoint_probe(provider, {  # noqa: SLF001
                "ok": True, "model_id": model, "chat_ok": True, "tool_calling": True, "tool_round_trip": True})
        return unknown

    monkeypatch.setattr(custom, "awaits_check", awaits)
    monkeypatch.setattr(custom, "_probe_custom_endpoint", lambda _endpoint, model, **_kwargs: started.append(model))

    assert custom.check_before_first_use(FIRST) is True
    assert started == [] and custom.awaits_check("custom_openai_found", "first") is False


NO_TOOLS = {"model_id": "first", "ok": False, "chat_ok": True, "streaming_ok": True, "tool_calling": False,
            "tool_round_trip": None, "classification": "chat_only"}
TOOLS = {**NO_TOOLS, "ok": True, "tool_calling": True, "tool_round_trip": True, "classification": "agent_ready"}


@pytest.mark.parametrize(("choice", "found", "agent"), [
    (None, NO_TOOLS, False), (True, NO_TOOLS, True), (None, TOOLS, True), (False, TOOLS, False),
])
def test_the_persons_tool_calling_choice_counts_over_what_the_check_saw(server, choice, found, agent):
    from row_bot.application import provider_configuration_controls as controls
    from row_bot.providers import model_catalog

    endpoint = {"id": "found", "name": "LM Studio", "base_url": server.url, "profile": "lmstudio",
                "execution_location": "local", "auth_required": False,
                "manual_capabilities": {} if choice is None else {"tool_calling": choice}}
    custom.save_custom_endpoint(endpoint, manage_secret=False)
    custom.refresh_custom_endpoint_models("found")
    custom._store_custom_endpoint_probe("found", found)  # noqa: SLF001

    # The chat, the pickers and the server's row in Settings say the same.
    assert (workspace_setup.model_status(SERVICE, _controls())["state"] == "ready") is agent
    assert workspace_setup.model_status(SERVICE, _controls(mode="chat_only"))["state"] == "ready"
    listed = model_catalog._catalog_runtime_summary(  # noqa: SLF001 - what every picker's row says
        provider_id="custom_openai_found", model_id="first", snapshot={"transport": "openai_chat"},
        context_window=131072, availability="", status_reason="")
    assert listed[:2] == (True, "agent" if agent else "chat_only")
    shown = controls._snapshot(custom.get_custom_endpoint("found"))  # noqa: SLF001
    assert shown.probe_state == ("agent_ready" if agent else "chat_only")


def test_tool_calling_on_does_not_make_a_server_that_answers_nothing_ready(server):
    endpoint = {**custom.get_custom_endpoint("found"), "manual_capabilities": {"tool_calling": True}}
    dead = {"model_id": "first", "ok": False, "chat_ok": False, "classification": "unavailable"}
    assert custom.with_tool_choice(endpoint, dead) == dead


def test_local_and_your_servers_agree_on_a_server_that_does_not_answer(server, monkeypatch):
    from row_bot.providers import live_settings

    monkeypatch.setattr(live_settings, "docs_capture_fake_provider_status", lambda: False)
    monkeypatch.setattr(live_settings, "provider_status_cards", lambda **_kwargs: [
        {"provider_id": "custom_openai_found", "display_name": "LM Studio", "group": "Custom Endpoints"}])

    def card() -> object:
        return next(item["last_runtime_probe_ok"] for item in live_settings.read_live_provider_cards()["providers"])

    assert card() is None  # not checked yet
    custom._store_custom_endpoint_probe("found", NO_TOOLS)  # noqa: SLF001
    assert card() is True  # it answers chats
    custom._store_custom_endpoint_probe("found", {"ok": False, "classification": "unavailable"})  # noqa: SLF001
    assert card() is False
