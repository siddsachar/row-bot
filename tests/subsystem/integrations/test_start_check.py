"""While an app's files are checked before it starts, its setup and its page say how far it is, and Stop works
at once, wherever the start came from. Fakes only: the check is one the test holds, and nothing starts."""
# ruff: noqa: F811 -- shared isolated fixtures
import asyncio
import json
import threading
import time
from uuid import uuid4

import pytest

from row_bot.api.v1 import schemas as dto
from row_bot.application import capability_runtime_controls
from row_bot.application import client_integrations as api
from row_bot.application import client_monitor
from row_bot.integrations import facts, plans
from row_bot.mcp_client import packages, runtime
from row_bot.runtime import admissions
from tests.helpers import install_plans
from tests.subsystem.integrations.test_runner_and_access import connect, ctx, item  # noqa: F401
from tests.subsystem.integrations.test_plans import needs_you
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]

SAID = "Checking its files before it starts (12,000 of 18,000)"


class Check:
    """An app's check, 12,000 files of 18,000 in: it goes on when told to, or ends when the start is stopped."""

    def __init__(self, monkeypatch) -> None:
        self.under_way, self.go, self.connect = threading.Event(), threading.Event(), runtime.McpServerRuntime._connect

        def check_launch(_cfg, *, check, progress):
            progress(12000, 18000)
            self.under_way.set()
            while not self.go.wait(0.01):
                check()

        async def connect(server):
            await server._check_files()
            server._validate_launch()
            await self.connect(server)
        monkeypatch.setattr(packages, "check_launch", check_launch)
        monkeypatch.setattr(runtime.McpServerRuntime, "_connect", connect)
        execute = capability_runtime_controls.execute_mcp_runtime_command
        monkeypatch.setattr(capability_runtime_controls, "execute_mcp_runtime_command",
                            lambda **fields: execute(**{**fields, "observe_seconds": self.observe}))
        self.observe = 0.2


@pytest.fixture
def held(item, monkeypatch):  # After the app itself, so that it is let go before the app's fixtures end.
    check = Check(monkeypatch)
    yield check
    check.go.set()


def setting_up(item_id, **fields):
    plan_id = str(uuid4())
    _, plan = api.read_item(owner_id="owner", item_id=item_id)
    return plan_id, api.start_plan(ctx(), plan_id=plan_id, item_id=item_id, digest=plan["digest"], **fields)


def current(plan):
    return next(step for step in plan["steps"] if step["id"] == plan["current_step"])


def page(item_id):
    return api.read_item(owner_id="owner", item_id=item_id, context=ctx())[0]


def test_setup_says_how_far_the_check_is_and_goes_on_when_it_is_done(item, owner, held):
    plan_id, running = setting_up(item)
    assert running["state"] == "running" and held.under_way.wait(10)
    seen = plans.read_plan(ctx(), plan_id)
    dto.InstallPlan.model_validate_json(json.dumps(seen))
    assert (current(seen)["type"], current(seen)["message"], current(seen)["can_stop"]) == ("test", SAID, True)
    held.go.set()
    checked = runtime._servers.get("Synthetic")
    assert checked is None or checked._finished.wait(10)
    after = plans.read_plan(ctx(), plan_id)
    assert current(after)["message"] == "" and not current(after).get("can_stop")
    assert install_plans.go_on(ctx(), plan_id)["pause"] == "access"


def test_stop_during_setup_ends_the_check_and_nothing_connects(item, owner, held):
    plan_id, _ = setting_up(item)
    began = time.monotonic()
    stopped = plans.cancel(ctx(), plan_id)
    assert time.monotonic() - began < 4
    assert (stopped["state"], stopped["message"]) == ("cancelled", "Stopped. Anything already done is kept.")
    assert "Synthetic" not in runtime._servers and "connect" not in owner.calls
    assert facts.read(item)["next_action"]["kind"] == "continue_setup"
    assert not admissions.read_unfinished_commands(prefixes=("settings:",), limit=8)["items"]
    held.go.set()  # The person changes their mind: setting it up again works.
    _, again = setting_up(item)
    again = install_plans.settled(ctx(), again)
    assert again["pause"] == "access", again


def test_stop_right_after_setup_starts_is_never_lost(item, owner, held):
    """The step is still being watched on its own thread then: Stop used to be refused, and then forgotten."""
    held.observe = 5
    plan_id, _ = setting_up(item, background=True)
    assert held.under_way.wait(10)
    began = time.monotonic()
    assert plans.cancel(ctx(), plan_id)["state"] == "cancelled"
    assert time.monotonic() - began < 4 and "Synthetic" not in runtime._servers and "connect" not in owner.calls
    assert plans.read_plan(ctx(), plan_id)["state"] == "cancelled"


def test_an_apps_page_shows_the_check_when_row_bot_starts_it_and_stops_it(item, owner, monkeypatch):
    connect(item, "ask")
    runtime.shutdown()
    held = Check(monkeypatch)
    try:
        runtime.discover_enabled_servers()  # Row-Bot opens again.
        assert held.under_way.wait(10)
        shown = page(item)
        dto.IntegrationDetail.model_validate_json(json.dumps(shown))
        assert (shown["entry"]["readiness"], shown["entry"]["next_action"]["kind"]) == ("working", "none")
        assert [b["message"] for b in shown["entry"]["blockers"]] == [SAID]
        began = time.monotonic()
        stopped = api.stop_item(ctx(), item_id=item)["entry"]
        assert time.monotonic() - began < 4 and "Synthetic" not in runtime._servers
        assert stopped["next_action"] == {"kind": "fix", "label": "Try again"}
        assert [b["message"] for b in stopped["blockers"]] == ["You stopped it before it started."]
        assert needs_you() == client_monitor._mcp_problems() == []  # The person did that: Home doesn't call them to it.
    finally:
        held.go.set()
    plan_id, again = setting_up(item)
    again = install_plans.settled(ctx(), again)
    if again["pause"] == "access":
        digest = current(again)["access"]["tools_digest"]
        again = install_plans.go_on(ctx(tools_digest=digest), plan_id)
    assert again["state"] == "completed" and page(item)["entry"]["readiness"] == "ready"


@pytest.mark.parametrize("intent", ["turn_off", "remove"])
def test_turning_the_app_off_or_removing_it_ends_the_check(item, owner, monkeypatch, intent):
    connect(item, "ask")
    runtime.shutdown()
    held = Check(monkeypatch)
    try:
        runtime.discover_enabled_servers()
        assert held.under_way.wait(10)
        _, plan = api.read_item(owner_id="owner", item_id=item, intent=intent)
        began = time.monotonic()
        done = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item, intent=intent, digest=plan["digest"])
        assert done["state"] == "completed", done
        assert time.monotonic() - began < 5 and "Synthetic" not in runtime._servers
    finally:
        held.go.set()


def test_a_check_that_took_too_long_says_so_with_try_again(item, owner, held, monkeypatch):
    from row_bot.mcp_client import package_check
    monkeypatch.setattr(package_check, "LIMIT", 0.2)
    held.observe = 5
    _, failed = setting_up(item)
    failed = install_plans.settled(ctx(), failed)
    assert failed["state"] == "failed" and "took more than 10 minutes" in failed["message"]
    assert failed["next_action"]["kind"] == "retry"


def test_a_connected_app_is_never_stopped_by_a_late_stop(item, owner):
    connect(item, "ask")
    assert api.stop_item(ctx(), item_id=item)["entry"]["readiness"] == "ready"
    assert runtime._servers["Synthetic"]._connected_admitted


def test_an_app_that_is_only_connecting_says_so_and_asks_for_nothing(item, owner, monkeypatch):
    """When Row-Bot opened, every app said "Finish setup" with Continue setup until it had connected."""
    connect(item, "ask")
    runtime.shutdown()
    inner, held = runtime.McpServerRuntime._connect, threading.Event()

    async def slow(server):
        while not held.is_set():
            await asyncio.sleep(0.01)
        await inner(server)
    monkeypatch.setattr(runtime.McpServerRuntime, "_connect", slow)
    try:
        runtime.discover_enabled_servers()  # Row-Bot opens again.
        entry = page(item)["entry"]
        assert entry["readiness"] == "working" and entry["next_action"] == {"kind": "none", "label": ""}
        assert [(b["code"], b["message"]) for b in entry["blockers"]] == [("connecting", "Row-Bot is connecting to it.")]
        assert needs_you() == []
    finally:
        held.set()
    for _ in range(500):
        if page(item)["entry"]["readiness"] == "ready":
            break
        time.sleep(0.01)
    assert page(item)["entry"]["readiness"] == "ready"
