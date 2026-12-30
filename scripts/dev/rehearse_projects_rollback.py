"""Rehearse an update to this branch and a rollback to 5.5.x on a copy of a large profile (Projects, P0).

The launcher goes back to the old version by itself when a new one fails to start, so a 5.5.x build must open a
data folder this branch has changed and still show every chat. This script copies a profile made by
``make_large_profile.py`` and opens it in turn:

1. with this branch: every chat listed, search, open, recall; projects made and chats moved where this branch
   has them (its own ``row_bot.chat_projects``), with the timings of a 500-chat move; and, where it has them,
   what else 5.6 writes for a project: documents linked (one always included), memories learned in it, a
   workflow saved in it and a paused Keep going run on one of its chats;
2. with the old checkout (its own ``src`` and ``.venv``): the same reads, the same chats, documents and
   workflows listed, that project data read back as ordinary data, and one turn with a scripted model on
   loopback;
3. with this branch again: every project membership, document link, memory's project, workflow's project and
   the paused run still there.

    uv run python scripts/dev/rehearse_projects_rollback.py --profile D:/scratch/large --old-checkout D:/scratch/v552

``--old-checkout`` is a checkout of the old tag with its own venv (``git worktree add --detach <dir> v5.5.2``,
then ``uv sync --locked --all-extras --group test`` in it). Each phase runs in its own process with
``ROW_BOT_DATA_DIR`` set to the copy; the original profile is never opened. Prints a table and writes
``rehearsal.json`` beside the copy. Stdlib only at the top: the phases import the Row-Bot they are run with.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
CHECKOUT = HERE.parents[2]
SEARCH_WORDS = ("sourdough", "Lisbon", "quarterly report")


def _scratch(path: Path) -> Path:
    real = (Path.home() / ".row-bot").resolve()
    path = path.resolve()
    if path == real or real in path.parents or path in real.parents:
        sys.exit(f"Refusing: {path} is (or holds) the real Row-Bot profile.")
    return path


def _python(checkout: Path) -> Path:
    for candidate in (checkout / ".venv" / "Scripts" / "python.exe", checkout / ".venv" / "bin" / "python"):
        if candidate.exists():
            return candidate
    sys.exit(f"No .venv in {checkout}: run `uv sync --locked --all-extras --group test` there first.")


def _phase(checkout: Path, phase: str, data_dir: Path, out: Path) -> dict:
    env = {name: value for name, value in os.environ.items() if not name.startswith("ROW_BOT_")}
    env.update(ROW_BOT_DATA_DIR=str(data_dir), ROW_BOT_INSTALL_COUNT="0", ROW_BOT_CLAUDE_PLAN_OFF="1",
               ROW_BOT_AUTO_START_OLLAMA="0", PYTHONPATH=str(checkout / "src"), PYTHONIOENCODING="utf-8")
    started = time.monotonic()
    finished = subprocess.run([str(_python(checkout)), str(HERE), "_phase", phase, str(out)], cwd=checkout,
                              env=env, capture_output=True, text=True, encoding="utf-8", timeout=1800, check=False)
    if finished.returncode != 0 or not out.exists():
        print(finished.stdout[-4000:], finished.stderr[-8000:], sep="\n")
        sys.exit(f"Phase {phase} failed in {checkout} (exit {finished.returncode}).")
    result = json.loads(out.read_text(encoding="utf-8"))
    result["process_seconds"] = round(time.monotonic() - started, 1)
    return result


# ── Inside a phase: runs on the Row-Bot of the checkout it was started from ────────────────────────────────────


def _timed(results: dict, name: str, call):
    started = time.perf_counter()
    value = call()
    results["timings_ms"][name] = round((time.perf_counter() - started) * 1000, 1)
    return value


def _listed(service) -> list[dict]:
    rows, cursor = [], None
    while True:
        page = service.list_conversations(limit=200, cursor=cursor)
        rows.extend(page["items"])
        cursor = page.get("next_cursor")
        if not cursor:
            return rows


def _reads(results: dict) -> None:
    import sqlite3
    from contextlib import closing

    from row_bot import knowledge_graph, threads
    from row_bot.application import conversation_search
    from row_bot.application.client_platform import ClientPlatformService

    service = ClientPlatformService()
    first = _timed(results, "sidebar_first_page", lambda: service.list_conversations(limit=50))
    rows = _timed(results, "list_every_chat", lambda: _listed(service))
    results["listed"] = sorted(row["id"] for row in rows)
    results["first_page"] = [row["id"] for row in first["items"]]
    with closing(sqlite3.connect(threads.DB_PATH)) as conn:
        results["stored_visible"] = sorted(tid for (tid,) in conn.execute(
            "SELECT thread_id FROM thread_meta WHERE COALESCE(deleted_at, '') = ''"))
        results["resource_kinds"] = sorted({item.get("kind") for (raw,) in conn.execute(
            "SELECT resource_bindings_json FROM thread_meta WHERE COALESCE(resource_bindings_json, '') != ''")
            for item in json.loads(raw)})
    found = {}
    for word in SEARCH_WORDS:
        hits = _timed(results, f"search_{word}", lambda: conversation_search.search(service, word))
        found[word] = len(hits.get("items") or hits.get("results") or [])
    results["search_hits"] = found
    opened, shown = 0, 0
    by_kind: dict[str, str] = {}
    for row in rows:
        by_kind.setdefault(str(row.get("category") or "chat"), row["id"])
    sample = list(dict.fromkeys([*by_kind.values(), *results["listed"][:: max(1, len(rows) // 20)]]))
    for conversation_id in sample:
        service.get_conversation(conversation_id)
        transcript = service.transcript(conversation_id, limit=50)
        opened += 1 if transcript.get("rows") else 0
        shown += len(transcript.get("rows") or [])
    results["opened"] = opened
    results["transcript_rows"] = shown
    results["categories"] = sorted(by_kind)
    results["recall_hits"] = len(knowledge_graph.fts_search_entities("garden", limit=20))
    results["documents_listed"] = _timed(results, "list_every_document", _documents)
    from row_bot import tasks

    results["workflows_listed"] = sorted(task["id"] for task in tasks.list_tasks())


def _documents() -> int:
    from row_bot import knowledge_views

    count, cursor = 0, None
    while True:
        page = knowledge_views.list_saved_documents(cursor=cursor, limit=100)
        count += len(page.items)
        cursor = page.next_cursor
        if not cursor:
            return count


def _projects(results: dict) -> None:
    """Make projects and move chats, where this Row-Bot has projects (from Projects P1)."""
    try:
        from row_bot import chat_projects
    except ImportError:
        results["projects"] = "none in this build"
        return
    listed = results["listed"]
    made = [chat_projects.create_project(name) for name in ("Writing", "Garden", "Big move")]
    memberships = {}
    for index, conversation_id in enumerate(listed[:60]):
        project = made[index % 2]
        chat_projects.move_conversations([conversation_id], project["id"])
        memberships[conversation_id] = project["id"]
    bulk = listed[60:560]
    _timed(results, "move_500_chats", lambda: chat_projects.move_conversations(bulk, made[2]["id"]))
    memberships.update({conversation_id: made[2]["id"] for conversation_id in bulk})
    results["projects"] = {"made": [project["id"] for project in made], "memberships": memberships}
    results["project_data"] = _project_data(made[0]["id"], listed[0])


def _properties(entity: dict) -> dict:
    raw = entity.get("properties") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    return dict(raw) if isinstance(raw, dict) else {}


def _project_data(project_id: str, conversation_id: str) -> dict:
    """What 5.6 writes for a project beyond its chats, made through this branch's own code where it has it."""
    import sqlite3
    from contextlib import closing

    from row_bot import goals, knowledge_graph, project_memory, tasks
    from row_bot.data_paths import get_row_bot_data_dir

    data: dict = {"project": project_id}
    try:
        from row_bot import project_documents
    except ImportError:
        project_documents = None
    jobs = get_row_bot_data_dir(create=False) / "document_ingestion" / "jobs.db"
    if project_documents is not None and jobs.is_file():
        with closing(sqlite3.connect(jobs)) as conn:
            ids = [row[0] for row in conn.execute(
                "SELECT document_id FROM document_records ORDER BY document_id LIMIT 3")]
        if ids:
            project_documents.add(project_id, ids)
            from row_bot import chat_projects

            chat_projects.set_always_include(project_id, ids[0], True)
            data["documents"] = chat_projects.document_links(project_id)
    tagged = {}
    for entity in knowledge_graph.list_entities(limit=40):
        if len(tagged) == 5:
            break
        properties = project_memory.tag(_properties(entity), project_id, entity.get("subject", ""))
        if properties.get(project_memory.KEY) != project_id:
            continue  # the person's own record stays general
        knowledge_graph.update_entity(entity["id"], entity.get("description") or "", properties=properties)
        tagged[entity["id"]] = entity.get("subject", "")
    data["memories"] = tagged
    data["workflow"] = tasks.create_task(name="Weekly writing notes", prompts=["Summarise this week's drafts."],
                                         chat_project_id=project_id)
    goals.start_goal(conversation_id, "Draft the chapter outline", done_means="An outline with five parts")
    paused = goals.pause_goal(conversation_id)
    data["goal"] = {"conversation": conversation_id, "id": paused["id"], "status": paused["status"]}
    return data


def _project_data_now(made: dict) -> dict:
    """The project data *made* in the first phase as the Row-Bot running now reads it."""
    from row_bot import goals, knowledge_graph, tasks

    now: dict = {}
    if "documents" in made:
        try:
            from row_bot import chat_projects
        except ImportError:
            now["documents"] = "none in this build"
        else:
            now["documents"] = chat_projects.document_links(made["project"])
    memories = {}
    for entity_id, subject in made["memories"].items():
        entity = knowledge_graph.get_entity(entity_id)
        recalled = {hit["id"] for hit in knowledge_graph.fts_search_entities(subject, limit=50)} if subject else set()
        memories[entity_id] = {"found": entity is not None, "recalled": entity_id in recalled,
                               "project": _properties(entity or {}).get("chat_project_id", "")}
    now["memories"] = memories
    task = tasks.get_task(made["workflow"]) or {}
    now["workflow"] = {"found": bool(task), "name": task.get("name", ""),
                       "project": task.get("chat_project_id", "")}
    goal = goals.get_current_goal(made["goal"]["conversation"], include_terminal=True) or {}
    now["goal"] = {"id": goal.get("id", ""), "status": goal.get("status", "")}
    limit_reached = getattr(goals, "turn_limit_reached", None)
    if goal and limit_reached is not None:
        now["goal"]["old_limit_reached"] = bool(limit_reached(goal)) or bool(goals.time_limit_reached(goal))
    return now


def _memberships(results: dict) -> None:
    try:
        from row_bot import chat_projects
    except ImportError:
        return
    results["memberships_now"] = chat_projects.memberships()


def _turn(results: dict) -> None:
    """One chat turn through the platform, against the repository's dummy OpenAI-style endpoint on loopback.

    The endpoint answers Row-Bot's tool probe, so the model counts as Agent ready, as a real one would."""
    import importlib.util
    import threading
    from http.server import ThreadingHTTPServer
    from uuid import NAMESPACE_URL, uuid5

    spec = importlib.util.spec_from_file_location("dummy_openai_endpoint", HERE.parents[1] / "dummy_openai_endpoint.py")
    dummy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dummy)

    class Quiet(dummy.DummyOpenAIHandler):
        def log_message(self, *_args) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Quiet)
    server.api_key_sha256 = ""
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        from row_bot.application.client_platform import ClientPlatformService
        from row_bot.providers.custom import probe_custom_endpoint, save_custom_endpoint

        model = dummy.MODELS[0]["id"]
        save_custom_endpoint({"id": "rehearsal", "name": "Rehearsal", "execution_location": "local",
                              "base_url": f"http://127.0.0.1:{server.server_address[1]}/v1"})
        probe_custom_endpoint("custom_openai_rehearsal", model)
        service = ClientPlatformService()
        conversation = results["listed"][0]

        def ident(name: str) -> str:
            return str(uuid5(NAMESPACE_URL, f"rehearsal:{results['phase']}:{name}"))

        accepted = service.execute(owner_id="rehearsal", idempotency_key=ident("key"), target=conversation, command={
            "command_id": ident("command"), "client_session_id": ident("session"), "type": "conversation.submit",
            # A chat moved into a project has a later revision than a fresh one.
            "expected_revision": service.get_conversation(conversation)["revision"], "payload": {
                "submission_id": ident("submission"), "text": "Are you still there?", "attachment_refs": [],
                "model_selection": {"provider_id": "custom_openai_rehearsal", "model_ref": model}}})
        handle = service.registry.get(accepted["execution_id"])
        handle.producer_done.wait(120)
        texts = json.dumps(service.transcript(conversation, limit=100).get("rows") or [])
        results["turn"] = "answered" if "Dummy endpoint stream OK" in texts else f"no reply ({handle.status})"
    finally:
        server.shutdown()


def _boot(results: dict) -> None:
    """Start this checkout's app on the copy, as the launcher would, and wait until it says it's ready."""
    import socket

    sys.path.insert(0, str(Path.cwd() / "scripts"))
    from smoke_app import run_app_smoke

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = int(probe.getsockname()[1])
    started = time.monotonic()
    smoke = run_app_smoke(command=[sys.executable, "app.py"], cwd=Path.cwd(), port=port, timeout=240, check_root=False,
                          wait_startup_ready=True, data_dir=os.environ["ROW_BOT_DATA_DIR"])
    results["startup_seconds"] = round(time.monotonic() - started, 1)
    if not smoke.ok:
        print("\n".join(f"{status}: {message}" for status, message in smoke.messages), file=sys.stderr)
        raise SystemExit("The app did not start on this profile.")


def run_phase(phase: str, out: Path) -> None:
    results: dict = {"phase": phase, "timings_ms": {}}
    _boot(results)
    _reads(results)
    if phase == "new-before":
        _projects(results)
    else:
        first = json.loads((out.parent / "new-before.json").read_text(encoding="utf-8"))
        if isinstance(first.get("projects"), dict):
            results["project_data_now"] = _project_data_now(first["project_data"])
    if phase == "old":
        _turn(results)
    if phase == "new-after":
        _memberships(results)
    out.write_text(json.dumps(results, indent=2), encoding="utf-8")


# ── The rehearsal ──────────────────────────────────────────────────────────────────────────────────────────────


def _project_data_checks(made: dict, old: dict, after: dict, old_workflows: list[str]) -> dict[str, bool]:
    """The project data the first phase made, as the old build read it and as this branch finds it again."""
    project = made["project"]
    memories = made["memories"]
    checks = {
        "old reads the project's memories and recalls them": bool(memories) and all(
            seen["found"] and seen["recalled"] for seen in old["memories"].values()),
        "old reads the project's workflow": (
            old["workflow"]["found"] and made["workflow"] in old_workflows
            and old["workflow"]["name"] == "Weekly writing notes"),
        "old sees the paused Keep going run, with no limit reached": (
            old["goal"]["id"] == made["goal"]["id"] and old["goal"]["status"] == made["goal"]["status"] == "paused"
            and old["goal"].get("old_limit_reached") is False),
        "memories keep their project after the round trip": all(
            seen["found"] and seen["project"] == project for seen in after["memories"].values()),
        "workflow keeps its project after the round trip": after["workflow"]["project"] == project,
        "paused run intact after the round trip": after["goal"] == {"id": made["goal"]["id"], "status": "paused"},
    }
    if "documents" in made:
        checks["document links intact after the round trip"] = (
            bool(made["documents"]) and after["documents"] == made["documents"]
            and any(link["always_include"] for link in made["documents"]))
    return checks


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if argv[:1] == ["_phase"]:
        run_phase(argv[1], Path(argv[2]))
        return 0
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--profile", type=Path, required=True, help="A profile made by make_large_profile.py")
    parser.add_argument("--old-checkout", type=Path, required=True, help="A 5.5.x checkout with its own .venv")
    parser.add_argument("--work", type=Path, help="Where the copy goes (default: beside the profile)")
    args = parser.parse_args(argv)
    profile = _scratch(args.profile)
    if not (profile / "synthetic-profile.json").exists():
        sys.exit("Refusing: that folder wasn't made by make_large_profile.py.")
    work = _scratch(args.work or profile.parent / f"{profile.name}-rehearsal-{time.strftime('%Y%m%d-%H%M%S')}")
    copy = work / "profile"
    shutil.copytree(profile, copy)
    old = args.old_checkout.resolve()

    phases = {}
    for phase, checkout in (("new-before", CHECKOUT), ("old", old), ("new-after", CHECKOUT)):
        print(f"{phase}: {checkout}", flush=True)
        phases[phase] = _phase(checkout, phase, copy, work / f"{phase}.json")

    before, rolled, after = phases["new-before"], phases["old"], phases["new-after"]
    projects = before.get("projects")
    checks = {
        "old lists every chat the new one did": rolled["listed"] == before["listed"],
        "old lists every stored chat": rolled["listed"] == rolled["stored_visible"],
        "only workspace and artifact resources": set(rolled["resource_kinds"]) <= {"workspace", "artifact"},
        "old search finds what the new one did": rolled["search_hits"] == before["search_hits"],
        "old opens the sampled chats": rolled["opened"] == before["opened"] > 0,
        "old shows the same messages": rolled["transcript_rows"] == before["transcript_rows"],
        "old recalls memories": rolled["recall_hits"] > 0,
        "old answers a turn": rolled.get("turn") == "answered",
        "new lists every chat again": after["listed"] == before["listed"],
        "memberships intact after the round trip": (
            not isinstance(projects, dict) or after.get("memberships_now") == projects["memberships"]),
        "old lists every document": rolled["documents_listed"] == before["documents_listed"],
        "old lists every workflow": rolled["workflows_listed"] == after["workflows_listed"],
    }
    if isinstance(projects, dict):
        checks.update(_project_data_checks(before["project_data"], rolled["project_data_now"],
                                           after["project_data_now"], rolled["workflows_listed"]))
    report = {"profile": str(profile), "copy": str(copy), "old_checkout": str(old), "checks": checks,
              "projects": projects if not isinstance(projects, dict) else f"{len(projects['memberships'])} chats moved",
              "chats_listed": len(before["listed"]),
              "timings_ms": {phase: result["timings_ms"] for phase, result in phases.items()},
              "process_seconds": {phase: result["process_seconds"] for phase, result in phases.items()}}
    (work / "rehearsal.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    failed = [name for name, ok in checks.items() if not ok]
    if failed:
        print("FAILED: " + "; ".join(failed))
        return 1
    print("Rehearsal passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
