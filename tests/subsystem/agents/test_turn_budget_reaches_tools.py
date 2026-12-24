"""A turn's budget reaches its tools (5.6).

LangGraph runs every node and tool in a copy of the context it starts the step from, so the budget the model
hook activated never reached the tools: the exact-repeat stop (a fourth identical call blocked, a fifth ends the
turn), tool_search's search-loop end and every tool that ends a turn wrote to no turn at all. The graph runners
now activate the turn's budget in their own context for the length of each run.

These run Row-Bot's real tool wrapper (from ``get_agent_graph``), a real LangGraph graph with the budget hooks
and a checkpointer, and the app's own runners (``_invoke_agent_graph``, ``_resume_invoke_agent_graph``,
``_stream_graph``), with a fake model. The repeat stop is a safety stop for the person's computer, so these stay
in the pull request lane.
"""
from __future__ import annotations

import json
import uuid
from contextvars import ContextVar
from types import SimpleNamespace
from typing import Any

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.prebuilt import create_react_agent
from langgraph.types import interrupt

from row_bot import agent_budget
from row_bot.agent_budget import (
    RowBotAgentState,
    current_execution_budget_id,
    execution_budget_scope,
    post_model_budget_hook,
    pre_model_budget_hook,
    reset_agent_budget_test_state,
)

pytestmark = pytest.mark.subsystem

# What the person reads when the repeat stop ends a turn: a user-facing contract.
NO_PROGRESS = "Row-Bot stopped: it ran the same step 5 times without getting anywhere. Ask it to try a different way."
NO_CHANGE = ("Row-Bot stopped: it checked the same thing 50 times with no change. Ask it to check again later or "
             "try a different way.")


@pytest.fixture(autouse=True)
def _clean_turn_state():
    import row_bot.agent as agent

    reset_agent_budget_test_state()
    variables = {value for value in vars(agent).values() if isinstance(value, ContextVar)}
    tokens = [(variable, variable.set(variable.get(None))) for variable in variables]
    try:
        yield
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)
        reset_agent_budget_test_state()
        agent.clear_agent_cache()


class _Clock:
    """The polling backstop's clock: each poll's result is read *step* seconds after the one before."""

    def __init__(self, step: float) -> None:
        self.now, self.step = 0.0, step

    def __call__(self) -> float:
        now, self.now = self.now, self.now + self.step
        return now


@pytest.fixture(autouse=True)
def clock(monkeypatch) -> _Clock:
    """Polls 15 s apart unless a test says otherwise, so 50 identical ones span the backstop's 10 minutes."""
    fake = _Clock(15.0)
    monkeypatch.setattr(agent_budget, "_monotonic", fake, raising=False)
    return fake


class _Model(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        del tools, kwargs
        return self


class _FailingModel(_Model):
    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        raise RuntimeError("the provider went away")


def _ended(result: Any, message: str = NO_PROGRESS) -> bool:
    """The turn ended on the repeat stop, with the person told why in exactly these words."""
    return (isinstance(result, dict) and result.get("terminal_reason") == "no_progress"
            and result.get("message") == message)


def _call(tool_name: str, /, **args: Any) -> dict:
    return {"name": tool_name, "args": args, "id": f"call-{uuid.uuid4().hex[:8]}", "type": "tool_call"}


def _step(*calls: dict) -> AIMessage:
    return AIMessage(content="", tool_calls=list(calls))


def _tool(name: str, ran: list, *, asks: bool = False) -> StructuredTool:
    """A tool that records the turn's budget id it sees; *asks* pauses for an answer first, as an approval does."""

    def run(value: str = "", action: str = "") -> str:
        answer = interrupt({"tool": name, "value": value}) if asks else True
        ran.append((name, value or action, current_execution_budget_id()))
        return f"{name}:{value or action}:{answer}"

    return StructuredTool.from_function(func=run, name=name, description=f"{name} test tool")


def _poll(name: str, ran: list, results: Any) -> StructuredTool:
    """A polling tool whose results, call after call, come from *results* (one per call)."""
    replies = iter(results)

    def run(value: str = "", action: str = "") -> str:
        ran.append((name, value or action, current_execution_budget_id()))
        return next(replies)

    return StructuredTool.from_function(func=run, name=name, description=f"{name} test tool")


class Turns:
    """Row-Bot's wrapped tools in a real graph, run through the app's own graph runners."""

    def __init__(self, monkeypatch, tools: list, *, loading: str = "eager") -> None:
        import row_bot.agent as agent
        from row_bot.channels import registry as channel_registry
        from row_bot.plugins import registry as plugin_registry

        self.agent = agent
        self.monkeypatch = monkeypatch
        agent.clear_agent_cache()
        agent._approval_mode_var.set("auto")
        monkeypatch.setattr(agent, "_build_runtime_skill_snapshot", lambda: ((), (), False, "test-skills"))
        monkeypatch.setattr(agent, "get_current_model", lambda: "model:test")
        monkeypatch.setattr(agent, "get_llm", lambda: object())
        monkeypatch.setattr(agent, "get_context_size", lambda model_name=None: 200_000)
        monkeypatch.setattr(agent, "get_agent_system_prompt", lambda: "system")
        monkeypatch.setattr(agent, "_ensure_agent_mode_ready", lambda model_name: SimpleNamespace(
            provider_id="test", runtime_model="test", capability_source="test", confidence="high"))
        monkeypatch.setattr(agent, "create_react_agent", lambda **kwargs: SimpleNamespace(**kwargs))
        monkeypatch.setattr(plugin_registry, "get_langchain_tools", lambda allow_names=None, **_kw: list(tools))
        monkeypatch.setattr(plugin_registry, "get_destructive_names", lambda allow_names=None: set())
        monkeypatch.setattr(channel_registry, "running_channels", lambda: [])
        monkeypatch.setattr(agent.tool_registry, "get_external_tool_loading_mode", lambda: loading)
        # The tools exactly as the app binds them: approvals, profile limits and the repeat guard around each.
        self.tool_node = agent.get_agent_graph([]).tools  # with the app's own wrap of each tool call
        self.bound = dict(self.tool_node.tools_by_name)
        self.thread_id = f"budget-turn-{uuid.uuid4().hex[:8]}"
        self.checkpointer = InMemorySaver()
        self.graph = None

    def use(self, responses: list[AIMessage], *, model=None):
        def trim(state):
            return {"llm_input_messages": state["messages"], "execution_budget": pre_model_budget_hook(state)}

        self.graph = create_react_agent(
            model=model or _Model(responses=responses),
            tools=self.tool_node,
            state_schema=RowBotAgentState,
            pre_model_hook=trim,
            post_model_hook=post_model_budget_hook,
            version="v2",
            checkpointer=self.checkpointer,
        )
        self.monkeypatch.setattr(self.agent, "get_agent_graph", lambda *args, **kwargs: self.graph)
        return self.graph

    @property
    def config(self) -> dict:
        return {"configurable": {"thread_id": self.thread_id, "approval_mode": "auto"}}

    def invoke(self, text: str = "go") -> Any:
        return self.agent._invoke_agent_graph(text, [], self.config)

    def resume(self) -> Any:
        return self.agent._resume_invoke_agent_graph([], self.config, True)

    def stream(self, text: str = "go"):
        config, initial = self.agent._new_agent_graph_input(text, self.config, agent=self.graph)
        return self.agent._stream_graph(self.graph, initial, config)

    def budget(self) -> dict:
        return self.graph.get_state(self.config).values["execution_budget"]


def test_a_tool_sees_its_own_turns_budget_when_invoked(monkeypatch):
    ran: list = []
    turns = Turns(monkeypatch, [_tool("probe", ran)])
    turns.use([_step(_call("probe", value="a")), AIMessage(content="done")])

    assert turns.invoke() == "done"

    budget_id = turns.budget()["budget_id"]
    assert budget_id and ran == [("probe", "a", budget_id)]


def test_a_tool_sees_its_own_turns_budget_when_streamed_in_the_apps_modes(monkeypatch):
    ran: list = []
    turns = Turns(monkeypatch, [_tool("probe", ran)])
    turns.use([_step(_call("probe", value="a")), AIMessage(content="done")])

    events = list(turns.stream())

    assert ("done", "done") in [(kind, payload) for kind, payload, *_ in events]
    budget_id = turns.budget()["budget_id"]
    assert budget_id and ran == [("probe", "a", budget_id)]


def test_parallel_tool_calls_in_one_model_message_all_see_the_turns_budget(monkeypatch):
    ran: list = []
    turns = Turns(monkeypatch, [_tool("probe", ran)])
    turns.use([_step(*(_call("probe", value=value) for value in "abc")), AIMessage(content="done")])

    turns.invoke()

    budget_id = turns.budget()["budget_id"]
    assert sorted(ran) == [("probe", value, budget_id) for value in "abc"]


def test_each_turn_has_its_own_budget(monkeypatch):
    ran: list = []
    turns = Turns(monkeypatch, [_tool("probe", ran)])
    turns.use([_step(_call("probe", value="a")), AIMessage(content="one"),
               _step(_call("probe", value="a")), AIMessage(content="two")])

    turns.invoke()
    first = turns.budget()["budget_id"]
    turns.invoke()
    second = turns.budget()["budget_id"]

    assert first != second and [seen for *_, seen in ran] == [first, second]


def test_a_resumed_turn_goes_on_with_its_checkpointed_budget(monkeypatch):
    """An approval pauses the turn; the resume runs the paused call again from its start, in the same turn."""
    ran: list = []
    turns = Turns(monkeypatch, [_tool("change", ran, asks=True)])
    turns.use([_step(_call("change", value="a")), AIMessage(content="done")])

    paused = turns.invoke()
    assert paused["type"] == "interrupt" and ran == []
    budget_id = turns.budget()["budget_id"]

    assert turns.resume() == "done"
    assert ran == [("change", "a", budget_id)]


def test_a_resumed_streamed_turn_goes_on_with_its_checkpointed_budget(monkeypatch):
    from langgraph.types import Command

    ran: list = []
    turns = Turns(monkeypatch, [_tool("change", ran, asks=True)])
    turns.use([_step(_call("change", value="a")), AIMessage(content="done")])
    list(turns.stream())
    budget_id = turns.budget()["budget_id"]

    config = turns.agent._resume_agent_graph_config(turns.graph, turns.config)
    events = list(turns.agent._stream_graph(turns.graph, Command(resume=True), config))

    assert ("done", "done") in [(kind, payload) for kind, payload, *_ in events]
    assert ran == [("change", "a", budget_id)]


def test_an_approved_call_made_twice_is_not_counted_four_times(monkeypatch):
    """The paused call runs again when its approval comes: the same call, not a repeat. Two identical approved
    calls are two calls, so neither is blocked."""
    ran: list = []
    turns = Turns(monkeypatch, [_tool("change", ran, asks=True)])
    turns.use([_step(_call("change", value="a")), _step(_call("change", value="a")), AIMessage(content="done")])

    assert turns.invoke()["type"] == "interrupt"
    assert turns.resume()["type"] == "interrupt"
    assert turns.resume() == "done"

    assert [value for _name, value, _id in ran] == ["a", "a"]


def test_after_a_resume_identical_calls_still_count_toward_the_stop(monkeypatch):
    """Only the approved call's own replay goes uncounted. A question the person answers in the middle of a run
    of identical calls doesn't hand the next one a free pass: the stop still comes on the fifth counted call."""
    ran: list = []
    turns = Turns(monkeypatch, [_tool("look", ran)])
    question = _call("ask_person", questions=[{
        "header": "Which", "question": "Which file?", "options": [{"label": "a (Recommended)"}, {"label": "b"}]}])
    looks = [_step(_call("look", value="same")) for _ in range(3)]
    more = [_step(_call("look", value="same")) for _ in range(3)]
    turns.use([*looks, _step(question), *more, AIMessage(content="must not run")])

    assert turns.invoke()["type"] == "interrupt"
    result = turns.resume()

    assert _ended(result)
    assert len(ran) == 3  # the fourth look was blocked and the fifth ended the turn, as without the question


def test_the_fifth_identical_call_ends_the_turn(monkeypatch):
    ran: list = []
    turns = Turns(monkeypatch, [_tool("look", ran)])
    turns.use([*(_step(_call("look", value="same")) for _ in range(5)), AIMessage(content="must not run")])

    result = turns.invoke()

    assert _ended(result)
    assert len(ran) == 3  # the fourth was blocked, the fifth ended the turn
    replies = [message.content for message in turns.graph.get_state(turns.config).values["messages"]
               if message.type == "tool"]
    assert [json.loads(reply)["error_code"] for reply in replies[3:]] == ["repeated_action_blocked", "no_progress"]
    assert turns.budget()["terminal_reason"] == "no_progress"


def test_the_fifth_identical_call_ends_a_streamed_turn(monkeypatch):
    ran: list = []
    turns = Turns(monkeypatch, [_tool("look", ran)])
    turns.use([*(_step(_call("look", value="same")) for _ in range(5)), AIMessage(content="must not run")])

    events = list(turns.stream())

    [terminal] = [payload for kind, payload, *_ in events if kind == "terminal"]
    assert terminal["terminal_reason"] == "no_progress"
    assert len(ran) == 3


def test_a_different_call_between_identical_ones_starts_the_count_again(monkeypatch):
    ran: list = []
    turns = Turns(monkeypatch, [_tool("look", ran)])

    def same() -> list[AIMessage]:
        return [_step(_call("look", value="same")) for _ in range(3)]

    turns.use([*same(), _step(_call("look", value="other")), *same(), AIMessage(content="done")])

    assert turns.invoke() == "done"
    assert len(ran) == 7


def test_a_tool_given_the_runs_config_is_still_seen_repeating(monkeypatch):
    """LangChain hands a tool with a ``config`` parameter the run's config, new on every call: the same call
    with the same arguments is still the same call."""
    started: list = []

    def start_job(name: str, config: RunnableConfig) -> str:
        started.append(name)
        return f"started {name}"

    job = StructuredTool.from_function(func=start_job, name="start_job", description="Start a job.")
    turns = Turns(monkeypatch, [job])
    turns.use([*(_step(_call("start_job", name="build")) for _ in range(5)), AIMessage(content="must not run")])

    assert _ended(turns.invoke())
    assert started == ["build"] * 3


@pytest.mark.parametrize(("name", "args"), [
    ("agent_wait", {"value": "run-1"}),
    ("check_process", {"value": "proc-1"}),
    ("computer", {"action": "screenshot"}),
    ("computer", {"action": "wait"}),
    ("edit_video", {"action": "status"}),
    ("sandbox", {"action": "send"}),  # reading its reply: no message
])
def test_waiting_for_something_with_the_same_call_is_never_stopped(monkeypatch, name, args):
    """A helper, a process, the screen or an encode takes as long as it takes: polling it is waiting, not a loop."""
    ran: list = []
    turns = Turns(monkeypatch, [_tool(name, ran)])
    turns.use([*(_step(_call(name, **args)) for _ in range(8)), AIMessage(content="it finished")])

    assert turns.invoke() == "it finished"
    assert len(ran) == 8
    assert turns.budget()["terminal_reason"] == ""


def test_a_poll_whose_result_keeps_changing_is_never_stopped(monkeypatch):
    """A long encode reports its progress at every status call: 60 polls, each further on, run to the end."""
    ran: list = []
    progress = [f"Video edit ve-1: editing, {percent}% done." for percent in range(1, 61)]
    turns = Turns(monkeypatch, [_poll("edit_video", ran, progress)])
    turns.use([*(_step(_call("edit_video", action="status")) for _ in range(60)), AIMessage(content="saved")])

    assert turns.invoke() == "saved"
    assert len(ran) == 60 and turns.budget()["terminal_reason"] == ""


@pytest.mark.parametrize(("name", "results"), [
    ("edit_video", ["Video edit ve-1: editing, 40% done."] * 50),
    # Only the clock moves: its elapsed time is left out, so these are the same result.
    ("check_process", [f"Background process p-1: running for {index}m 5s.\nNo output yet." for index in range(50)]),
    ("agent_wait", [json.dumps({"ok": True, "run": {"id": "run-1", "status": "running",
                                                    "last_event_at": f"2026-12-24T02:{index:02d}:00"}})
                    for index in range(50)]),
])
def test_fifty_identical_polls_with_the_same_result_end_the_turn(monkeypatch, name, results):
    ran: list = []
    turns = Turns(monkeypatch, [_poll(name, ran, results)])
    turns.use([*(_step(_call(name, action="status")) for _ in range(50)), AIMessage(content="must not run")])

    assert _ended(turns.invoke(), NO_CHANGE)
    assert len(ran) == 50  # never blocked; the fiftieth's result, unchanged again, ended the turn


def _screen(*boxes: tuple[int, int, int, int], size: tuple[int, int] = (1280, 800)) -> bytes:
    """A window picture (1280×800 by default), white with black *boxes* (left, top, right, bottom), as the
    driver's PNG."""
    import io

    from PIL import Image, ImageDraw

    picture = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(picture)
    for box in boxes:
        draw.rectangle(box, fill="black")
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def _screenshots(monkeypatch, ran: list, pictures: list[bytes]) -> StructuredTool:
    """The computer tool's screenshot result, made by its own ``_result`` from a real Shot of each picture: the
    same words every time, while the picture is what it is."""
    import io

    from row_bot.browser import model_view
    from row_bot.computer_use.screen import Window, take
    from row_bot.tools import computer_use_tool

    monkeypatch.setattr(model_view, "model_sees_images", lambda *args, **kwargs: False)
    window = Window(pid=7, window_id=70, app="render", title="Render - Studio", bounds=(0, 0, 1280, 800))
    shots = iter(pictures)

    def computer(action: str) -> str:
        ran.append(action)
        picture = next(shots)
        from PIL import Image

        with Image.open(io.BytesIO(picture)) as image:
            size = image.size
        shot = take(window, picture, size, ())
        return computer_use_tool._result("Took a screenshot.", shot, "budget-thread")

    return StructuredTool.from_function(func=computer, name="computer", description="The computer.")


def test_screenshots_of_a_picture_that_keeps_changing_are_never_stopped(monkeypatch):
    """A render's progress bar grows with no words changing: what changes on screen is progress."""
    ran: list = []
    pictures = [_screen((100, 700, 100 + 10 * index, 720)) for index in range(1, 56)]
    turns = Turns(monkeypatch, [_screenshots(monkeypatch, ran, pictures)])
    turns.use([*(_step(_call("computer", action="screenshot")) for _ in range(55)), AIMessage(content="rendered")])

    assert turns.invoke() == "rendered"
    assert len(ran) == 55


# Pictures are made when the test runs, not when it is collected.
_NO_CHANGE_ON_SCREEN = {
    "identical": lambda index: _screen((100, 700, 600, 720)),
    # A pixel here, then there: noise, not progress.
    "one-pixel": lambda index: _screen((100, 700, 600, 720), (200 + index, 300, 200 + index, 300)),
    # A caret moving along a line of text, as the person types elsewhere: not progress.
    "cursor": lambda index: _screen((100, 700, 600, 720), (300 + 8 * index, 200, 301 + 8 * index, 215)),
    "blinking-cursor": lambda index: _screen((100, 700, 600, 720), *([(300, 200, 301, 215)] if index % 2 else [])),
}


@pytest.mark.parametrize("change", sorted(_NO_CHANGE_ON_SCREEN))
def test_fifty_screenshots_with_no_change_on_screen_end_the_turn(monkeypatch, change):
    ran: list = []
    pictures = [_NO_CHANGE_ON_SCREEN[change](index) for index in range(50)]
    turns = Turns(monkeypatch, [_screenshots(monkeypatch, ran, pictures)])
    turns.use([*(_step(_call("computer", action="screenshot")) for _ in range(50)), AIMessage(content="must not run")])

    assert _ended(turns.invoke(), NO_CHANGE)
    assert len(ran) == 50


def test_screenshots_of_a_bar_that_grows_slowly_are_never_stopped(monkeypatch):
    """A slow install: its bar grows 2 px a shot, too little for any thumbnail cell to change from one shot to the
    next, but the screen changes a lot over the run."""
    ran: list = []
    pictures = [_screen((100, 700, 100 + 2 * index, 710)) for index in range(1, 61)]
    turns = Turns(monkeypatch, [_screenshots(monkeypatch, ran, pictures)])
    turns.use([*(_step(_call("computer", action="screenshot")) for _ in range(60)), AIMessage(content="installed")])

    assert turns.invoke() == "installed"
    assert len(ran) == 60


def test_a_cursor_blinking_in_a_small_window_is_not_progress(monkeypatch):
    """In a small window a caret is a big part of a thumbnail cell, so its first blink is a change (the count starts
    again: it can't yet be told from progress); after that every picture matches one of the run's two pictures."""
    ran: list = []
    pictures = [_screen((20, 170, 200, 180), *([(100, 60, 101, 75)] if index % 2 else []), size=(320, 200))
                for index in range(51)]
    turns = Turns(monkeypatch, [_screenshots(monkeypatch, ran, pictures)])
    turns.use([*(_step(_call("computer", action="screenshot")) for _ in range(51)), AIMessage(content="must not run")])

    assert _ended(turns.invoke(), NO_CHANGE)
    assert len(ran) == 51


def test_a_change_late_in_a_run_of_polls_starts_the_count_again(monkeypatch):
    ran: list = []
    results = ["40% done."] * 45 + ["41% done."] * 49
    turns = Turns(monkeypatch, [_poll("edit_video", ran, results)])
    turns.use([*(_step(_call("edit_video", action="status")) for _ in range(94)), AIMessage(content="saved")])

    assert turns.invoke() == "saved"
    assert len(ran) == 94


def test_identical_polls_inside_ten_minutes_are_never_stopped(monkeypatch, clock):
    """A model polling a silent process every few seconds (qwen did, 52 times in 45 s) waits for it, not a loop."""
    clock.step = 5.0
    ran: list = []
    turns = Turns(monkeypatch, [_poll("edit_video", ran, ["40% done."] * 60)])
    turns.use([*(_step(_call("edit_video", action="status")) for _ in range(60)), AIMessage(content="saved")])

    assert turns.invoke() == "saved"
    assert len(ran) == 60


def test_fifty_identical_polls_over_ten_minutes_end_the_turn(monkeypatch, clock):
    clock.step = 12.5  # The 50th comes 612.5 s after the first.
    ran: list = []
    turns = Turns(monkeypatch, [_poll("edit_video", ran, ["40% done."] * 50)])
    turns.use([*(_step(_call("edit_video", action="status")) for _ in range(50)), AIMessage(content="must not run")])

    assert _ended(turns.invoke(), NO_CHANGE)
    assert len(ran) == 50


def test_a_change_at_minute_nine_starts_the_count_and_the_clock_again(monkeypatch, clock):
    """Polls 10 s apart: 55 the same up to minute 9, then a change. The run starts again from the change, so it
    ends at the first identical poll 10 minutes after it (the 116th), not at the 50th after it (the 105th)."""
    clock.step = 10.0
    ran: list = []
    results = ["40% done."] * 55 + ["41% done."] * 65
    turns = Turns(monkeypatch, [_poll("edit_video", ran, results)])
    turns.use([*(_step(_call("edit_video", action="status")) for _ in range(120)), AIMessage(content="must not run")])

    assert _ended(turns.invoke(), NO_CHANGE)
    assert len(ran) == 116


def test_the_computers_input_actions_are_still_counted(monkeypatch):
    ran: list = []
    turns = Turns(monkeypatch, [_tool("computer", ran)])
    turns.use([*(_step(_call("computer", action="click")) for _ in range(5)), AIMessage(content="must not run")])

    assert _ended(turns.invoke())
    assert len(ran) == 3


def test_a_wait_between_identical_calls_starts_their_count_again(monkeypatch):
    """Refresh, wait, refresh, wait...: each refresh comes after a wait, so none repeats the one before it."""
    ran: list = []
    turns = Turns(monkeypatch, [_tool("refresh", ran), _tool("agent_wait", ran)])
    steps = [message for _ in range(5)
             for message in (_step(_call("refresh", value="page")), _step(_call("agent_wait", value="run-1")))]
    turns.use([*steps, AIMessage(content="done")])

    assert turns.invoke() == "done"
    assert len(ran) == 10


def test_tool_searchs_search_loop_ends_the_turn_and_the_next_turn_starts_afresh(monkeypatch):
    """A qwen3.8:27b run searched for the same tool 118 times: a fifth identical search ends the turn, and the
    next turn's first search gets the full reply again."""
    turns = Turns(monkeypatch, [_tool("plugin_lookup", [])], loading="auto")
    assert "tool_search" in turns.bound
    search = _call("tool_search", query="lookup", limit=1)
    turns.use([*(_step({**search, "id": f"s{index}"}) for index in range(5)), AIMessage(content="must not run")])

    assert _ended(turns.invoke())
    assert turns.budget()["terminal_reason"] == "no_progress"

    turns.use([_step({**search, "id": "next"}), AIMessage(content="found it")])
    assert turns.invoke() == "found it"
    [reply] = [json.loads(message.content) for message in turns.graph.get_state(turns.config).values["messages"]
               if message.type == "tool" and message.tool_call_id == "next"]
    assert reply["results"][0]["name"] == "plugin_lookup" and "input_schema" in reply["results"][0]


@pytest.mark.skipif(not hasattr(agent_budget, "end_turn_without_progress"),
                    reason="computer use's end_turn_without_progress lands with the computer-use stack")
def test_a_tool_that_ends_the_turn_ends_it_at_the_next_model_call(monkeypatch):
    """Computer use, told to stop and called again, ends the turn (``end_turn_without_progress``)."""
    ended: list = []

    def computer(action: str) -> str:
        ended.append(agent_budget.end_turn_without_progress())
        return "Computer use stopped for this turn."

    tool = StructuredTool.from_function(func=computer, name="computer", description="The computer.")
    turns = Turns(monkeypatch, [tool])
    turns.use([_step(_call("computer", action="click")), AIMessage(content="must not run")])

    assert _ended(turns.invoke())
    assert ended == [True] and turns.budget()["terminal_reason"] == "no_progress"


def test_no_budget_reaches_the_caller_after_a_run(monkeypatch):
    ran: list = []
    turns = Turns(monkeypatch, [_tool("probe", ran)])
    budgets = []
    with execution_budget_scope("outer"):
        turns.use([_step(_call("probe", value="a")), AIMessage(content="done")])
        turns.invoke()
        budgets.append(turns.budget()["budget_id"])
        assert current_execution_budget_id() == "outer"
        turns.use([_step(_call("probe", value="b")), AIMessage(content="done")])
        list(turns.stream())
        budgets.append(turns.budget()["budget_id"])
        assert current_execution_budget_id() == "outer"
    assert current_execution_budget_id() == ""
    assert [seen for *_, seen in ran] == budgets


def test_no_budget_reaches_the_caller_after_a_failed_run(monkeypatch):
    turns = Turns(monkeypatch, [_tool("probe", [])])
    turns.use([], model=_FailingModel(responses=[AIMessage(content="never")]))

    with execution_budget_scope("outer"):
        with pytest.raises(RuntimeError, match="the provider went away"):
            turns.invoke()
        assert current_execution_budget_id() == "outer"


def test_whoever_reads_a_streamed_turn_never_sees_its_budget_even_when_it_stops_reading(monkeypatch):
    ran: list = []
    turns = Turns(monkeypatch, [_tool("probe", ran)])
    turns.use([_step(_call("probe", value="a")), _step(_call("probe", value="b")), AIMessage(content="done")])

    with execution_budget_scope("outer"):
        events = turns.stream()
        seen_between = []
        for _event in events:
            seen_between.append(current_execution_budget_id())
            if ran:  # stop reading mid-turn, after its first tool ran
                break
        events.close()
        assert set(seen_between) == {"outer"}
        assert current_execution_budget_id() == "outer"
    assert ran and {seen for *_, seen in ran} == {turns.budget()["budget_id"]}
