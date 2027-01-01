"""An app file (MCP bundle) the person picks, the way the page adds it: picked, opened, agreed to, set up, connected."""
# ruff: noqa: F811 -- shared isolated fixtures
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from row_bot.application import client_integrations as api
from row_bot.integrations import facts, plans, uploads
from row_bot.mcp_client import config, packages, requirements, runtime
from tests.helpers import install_plans
from tests.subsystem.integrations.test_plans import FakeRuntimes
from tests.subsystem.integrations.test_runtimes import _registry_bundle, bundled, context  # noqa: F401
from tests.subsystem.mcp.test_bundles import MANIFEST, archive
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]


def _file(*, settings: bool, python: bool = False) -> bytes:
    manifest = json.loads(json.dumps(MANIFEST))
    launch, entry = manifest["server"]["mcp_config"], "server/main.py" if python else "server/index.js"
    if python:
        manifest["server"].update(type="python", entry_point=entry)
        launch.update(command="python", args=["${__dirname}/server/main.py", "--root", "${user_config.folder}"])
        launch["env"].pop("NODE_PATH")
    if not settings:
        del manifest["user_config"]
        launch["args"] = launch["args"][:1]
        launch["env"].pop("NOTES_TOKEN")
    return archive(manifest, {entry: "# made up"})


def _opened(data: bytes) -> tuple[dict, dict, dict]:
    """The picked file, its page and what its page offers to do."""
    page = api.upload_file(owner_id="owner", data=data, filename="notes.mcpb")
    where = {"item_id": page["items"][0]["id"], "revision": page["revision"]}
    detail, plan = api.read_item(owner_id="owner", **where)
    return where, detail, plan


def _set_up(where: dict, plan: dict) -> dict:
    """Agree and answer each question, until the plan ends."""
    shown = install_plans.start(context(), plan_id=(plan_id := str(uuid4())), **where, digest=plan["digest"])
    while shown["state"] == "paused":
        step = next(step for step in shown["steps"] if step["id"] == shown["current_step"])
        answer = {"digest_changed": lambda: {"review_digest": step["review"]["digest"]},
                  "inputs": lambda: {"inputs": {"api_key": "synthetic-bundle-key", "folder": "notes"}},
                  "access": lambda: {"tools_digest": step["access"]["tools_digest"]}}[shown["pause"]]()
        shown = install_plans.go_on(context(**answer), plan_id)
    return shown


def _apps() -> dict:
    return {name: cfg for name, cfg in config.read_saved_configuration().document["servers"].items() if cfg.get("bundle")}


@pytest.mark.parametrize("settings", [True, False], ids=["with settings", "without settings"])
def test_an_app_file_is_added_and_turned_on(bundled, settings):
    where, _, plan = _opened(_file(settings=settings))
    assert any(step["type"] == "inputs" for step in plan["steps"]) is settings
    done = _set_up(where, plan)
    assert done["state"] == "completed", done
    (name, saved), = _apps().items()
    assert saved["enabled"] and runtime._servers[name]._connected_admitted


@pytest.mark.parametrize("settings", [True, False], ids=["with settings", "without settings"])
@pytest.mark.parametrize("again", ["the same page", "the file picked again", "the file picked again days later"])
def test_trying_again_after_a_failed_first_try_goes_on_with_that_app(bundled, monkeypatch, settings, again):
    data = _file(settings=settings)
    where, _, plan = _opened(data)
    with monkeypatch.context() as broken:
        def unresolved(*_args, **_kwargs):
            raise ValueError("mcp_package_unreadable")
        broken.setattr(packages, "resolve", unresolved)
        failed = _set_up(where, plan)
    assert failed["state"] == "failed" and len(_apps()) == 1, failed
    facts.invalidate()

    if again == "the same page":
        _, plan = api.read_item(owner_id="owner", **where)
    else:
        if again.endswith("later"):
            for kept in uploads._root().iterdir():
                kept.unlink()  # Picked files are kept a day.
        where, _, plan = _opened(data)
    done = _set_up(where, plan)

    assert done["state"] == "completed", done
    assert len(_apps()) == 1


@pytest.fixture
def without(monkeypatch):
    """A computer that has neither Node.js nor uv, and Row-Bot's own installer for them."""
    monkeypatch.setattr(requirements, "check_requirement",
                        lambda requirement, env=None: requirements.RuntimeCheck(requirement=requirement, available=False))
    monkeypatch.setattr(requirements, "runtime_install_revision", lambda runtime_id: "r" * 64)
    return FakeRuntimes()


@pytest.mark.parametrize(("python", "needs", "said"), [(True, "uv", "the uv installer"), (False, "node", "Node.js LTS")])
def test_what_an_app_file_runs_with_is_offered_and_only_downloaded_once_agreed(bundled, without, python, needs, said):
    where, _, plan = _opened(_file(settings=False, python=python))
    assert [step["runtime"]["id"] for step in plan["steps"] if step["type"] == "runtime"] == [needs, "mcpb"]
    assert said in plan["consent"]["downloads"] and not without.started
    running = api.start_plan(context(runtimes=without, read_policy=lambda _operation: {}), plan_id=str(uuid4()), **where,
                             digest=plan["digest"])
    assert running["state"] == "running" and without.started == ["mcp.runtime.resolve"]


@pytest.mark.parametrize(("python", "label"), [(True, "uv"), (False, "Node.js")])
def test_what_a_registry_bundle_turns_out_to_need_is_asked_before_it_is_downloaded(bundled, without, monkeypatch, python, label):
    from row_bot.integrations import safe
    from row_bot.mcp_client import registry_snapshot
    data = _file(settings=False, python=python)
    row, reference = _registry_bundle(data)
    monkeypatch.setattr(safe, "fetch", lambda url, **_: data)
    monkeypatch.setattr(registry_snapshot, "revalidate_entry", lambda entry: entry)
    plan, plan_id = plans.compute(row, reference), str(uuid4())
    able = {"runtimes": without, "read_policy": lambda _operation: {}}
    asked = plans.start(context(**able), row, reference, digest=plan["digest"], plan_id=plan_id)
    review = next(step["review"] for step in asked["steps"] if step["id"] == asked["current_step"])
    assert asked["pause"] == "digest_changed" and label in " ".join([review["summary"], *review["lines"]])
    assert not without.started
    plans.resume(context(**able, review_digest=review["digest"]), plan_id)
    assert without.started == ["mcp.runtime.resolve"]
