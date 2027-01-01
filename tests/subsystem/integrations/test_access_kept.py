"""An app that has its access already keeps it when it is fixed, signed in to again or given other settings.

What Row-Bot says it may do comes from its tools as they are; a new or changed tool is shown first and never does more
than the app could; and a choice that does come is followed, never less strictly than it was made."""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from row_bot.api.v1 import schemas as dto
from row_bot.application import client_integrations as api
from row_bot.integrations import facts, plans, presets
from row_bot.mcp_client import config, runtime as mcp_runtime
from tests.helpers import install_plans
from tests.subsystem.integrations.test_declared_inputs import declared
from tests.subsystem.integrations.test_runner_and_access import ctx, gate, item, saved  # noqa: F401
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]

SEND = {"name": "tag_record", "description": "Tag a synthetic record", "inputSchema": {}}
NEW = {"name": "archive_record", "description": "Archive a synthetic record", "inputSchema": {}}


@pytest.fixture
def app(item, owner):  # noqa: F811
    """Set up as the person chose, then unable to connect."""
    owner.tools.append(dict(SEND))
    document = json.loads(config.CONFIG_PATH.read_text())
    document["servers"]["Synthetic"].update(env={"NOTES_SPACE": "{space}"}, input_values={"space": "work"}, inputs=[
        declared("space", "env", "NOTES_SPACE", required=True, choices=["work", "home"])])
    config.CONFIG_PATH.write_text(json.dumps(document))
    facts.invalidate()

    def set_up(preset, overrides=None):
        _, plan = api.read_item(owner_id="owner", item_id=item)
        plan_id = str(uuid4())
        paused = install_plans.start(ctx(), plan_id=plan_id, item_id=item, digest=plan["digest"], preset=preset)
        done = install_plans.go_on(ctx(tools_digest=access(paused)["tools_digest"]), plan_id, overrides=overrides)
        assert done["state"] == "completed", done
        failed()
        return item
    return set_up


def failed():
    mcp_runtime.stop_server("Synthetic")
    mcp_runtime._update_status("Synthetic", status="failed", last_error="connection refused")
    facts.invalidate()


def access(plan):
    return next(s for s in plan["steps"] if s["type"] == "access")["access"]


def run(item_id, intent, preset="", overrides=None):
    """The plan as it was shown, and how it ended; what it showed on the way when it asked about new tools."""
    _, plan = api.read_item(owner_id="owner", item_id=item_id, intent=intent)
    dto.InstallPlan.model_validate_json(json.dumps(plans.view(plan)))
    plan_id, asked = str(uuid4()), None
    inputs = {"space": "home"} if intent == "settings" else {}
    done = install_plans.start(ctx(inputs=inputs), plan_id=plan_id, item_id=item_id, intent=intent,
                               digest=plan["digest"], preset=preset)
    if done["pause"] == "access":
        dto.InstallPlan.model_validate_json(json.dumps(done))
        asked = access(done)
        done = install_plans.go_on(ctx(tools_digest=asked["tools_digest"]), plan_id, overrides=overrides)
    assert done["state"] == "completed", done
    return plan, asked


BEFORE = [
    ("full", None, "Keeps the access you gave it: Full access."),
    ("ask", None, "Keeps the access you gave it: Ask before changes."),
    ("read_only", None, "Keeps the access you gave it: Read only."),
    ("ask", {"update_record": "use"}, "Keeps the access you gave it: 5 of 5 actions on, 1 that makes changes without asking."),
    ("ask", {"tag_record": "off"}, "Keeps the access you gave it: 4 of 5 actions on, none that makes changes without asking."),
]


@pytest.mark.parametrize(("preset", "overrides", "says"), BEFORE)
@pytest.mark.parametrize("intent", ["fix", "settings"])
def test_it_keeps_its_access_and_says_which(app, owner, intent, preset, overrides, says):  # noqa: F811
    item_id = app(preset, overrides)
    before, tools = gate(owner.tools), saved()["tools"]

    plan, asked = run(item_id, intent)

    assert access(plan)["keeps"] == says
    assert asked is None, "nothing about its tools changed, so nothing is asked"
    assert gate(owner.tools) == before
    assert presets.current(saved()["tools"]) == presets.current(tools)


@pytest.mark.parametrize(("preset", "overrides", "new", "changed", "says"), [
    ("full", None, "ask", "ask", "Changes need approval."),
    ("ask", None, "ask", "ask", "Changes need approval."),
    ("ask", {"update_record": "off"}, "ask", "off", "Those that make changes need approval, or are off."),
    ("read_only", None, "off", "off", "Those that make changes are off."),
])
@pytest.mark.parametrize("intent", ["fix", "settings"])
def test_new_and_changed_tools_are_shown_and_never_run_without_asking(
        app, owner, intent, preset, overrides, new, changed, says):  # noqa: F811
    item_id = app(preset, overrides)
    before = gate(owner.tools)
    owner.tools.append(dict(NEW))
    next(t for t in owner.tools if t["name"] == "update_record")["description"] = "Change a synthetic record and tell its owner"

    _, asked = run(item_id, intent)

    assert asked is not None and asked["keeps"].startswith("Keeps the access you gave it: ")
    assert "New or changed: " in asked["keeps"] and "Archive record" in asked["keeps"] and "Update record" in asked["keeps"]
    assert asked["keeps"].endswith(says)
    shown = {tool["name"]: tool["state"] for tool in asked["tools"]}
    now = gate(owner.tools)
    assert (now["archive_record"], now["update_record"]) == (new, changed)
    assert shown == now, "what it shows is what is saved"
    assert {n: s for n, s in now.items() if n not in {"archive_record", "update_record"}} == {
        n: s for n, s in before.items() if n != "update_record"}


@pytest.mark.parametrize(("preset", "expected"), [("full", "ask"), ("ask", "ask"), ("read_only", "off")])
def test_a_look_up_that_now_makes_changes_asks_or_is_off(app, owner, preset, expected):  # noqa: F811
    item_id = app(preset)
    next(t for t in owner.tools if t["name"] == "get_record").update(annotations={"readOnlyHint": False})
    before = gate(owner.tools)

    _, asked = run(item_id, "fix")

    shown = {tool["name"]: tool["state"] for tool in asked["tools"]}
    assert shown == gate(owner.tools)
    assert shown["get_record"] == expected and shown["tag_record"] == before["tag_record"]


def test_a_tool_that_comes_back_counts_as_new(app, owner):  # noqa: F811
    item_id = app("full")
    gone = next(t for t in owner.tools if t["name"] == "tag_record")
    owner.tools.remove(gone)
    run(item_id, "fix")
    failed()
    owner.tools.append(gone)

    _, asked = run(item_id, "fix")

    assert "Tag record" in asked["keeps"]
    assert {tool["name"]: tool["state"] for tool in asked["tools"]}["tag_record"] == gate(owner.tools)["tag_record"] == "ask"


@pytest.mark.parametrize(("before", "overrides", "chosen", "update", "tag"), [
    ("full", None, "read_only", "off", "off"),
    ("full", None, "ask", "ask", "ask"),
    ("ask", {"tag_record": "off"}, "full", "ask", "off"),
    ("ask", {"update_record": "use"}, "ask", "ask", "ask"),
])
def test_a_choice_that_comes_is_followed_and_never_gives_more_than_it_had(
        app, owner, before, overrides, chosen, update, tag):  # noqa: F811
    """A page still open from before an update asks, and sends what was picked."""
    item_id = app(before, overrides)

    run(item_id, "fix", preset=chosen)

    now = gate(owner.tools)
    assert (now["update_record"], now["tag_record"], now["get_record"]) == (update, tag, "use")


def test_an_app_with_very_many_actions_keeps_its_access(app, owner):  # noqa: F811
    owner.tools += [{"name": f"update_part_{n}", "description": "Change one part", "inputSchema": {}} for n in range(600)]
    item_id = app("full")

    run(item_id, "fix", preset="read_only")

    assert {name for name, state in gate(owner.tools).items() if state != "off"} == {"get_record"}


def test_a_choice_for_one_new_tool_is_followed(app, owner):  # noqa: F811
    item_id = app("ask")
    owner.tools.append(dict(NEW))

    run(item_id, "fix", overrides={"archive_record": "use"})

    assert gate(owner.tools)["archive_record"] == "use"


def test_an_app_without_access_yet_is_asked_about_as_before(item, owner):  # noqa: F811
    _, plan = api.read_item(owner_id="owner", item_id=item)

    assert "keeps" not in access(plan)
    paused = install_plans.start(ctx(), plan_id=str(uuid4()), item_id=item, digest=plan["digest"], preset="read_only")
    assert paused["pause"] == "access" and "keeps" not in access(paused)
    assert {t["name"]: t["state"] for t in access(paused)["tools"]}["update_record"] == "off"


@pytest.mark.parametrize(("preset", "chosen", "expected"), [("ask", "", "ask"), ("full", "read_only", "gone")])
def test_in_a_chat_the_change_asks_or_is_gone(app, owner, preset, chosen, expected):  # noqa: F811
    """What a chat gets: the tool itself, as its gate treats it."""
    item_id = app(preset)
    run(item_id, "fix", preset=chosen)

    found = mcp_runtime._normalize_tools("Synthetic", saved(), owner.tools)["update_record"]

    assert ("gone" if not found.enabled else "ask" if found.requires_approval else "use") == expected
    assert config.read_saved_configuration().document["servers"]["Synthetic"]["enabled"] is True
