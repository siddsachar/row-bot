"""Build a large, made-up Row-Bot profile in a scratch data folder, with Row-Bot's own write functions.

For timing checks and the Projects rollback rehearsal (``rehearse_projects_rollback.py``). Every chat, message,
memory and document is invented from a fixed seed; nothing is copied from anyone's real profile. The same file
runs on an older Row-Bot (a 5.5.x checkout on ``PYTHONPATH``), so the profile can be made by the old code.

    ROW_BOT_DATA_DIR=D:/scratch/large uv run python scripts/dev/make_large_profile.py --chats 3000

``--made-by <checkout>`` runs it with another checkout's Row-Bot and venv instead, for a profile made by the old
code (the upgrade test): ``--made-by D:/scratch/v552`` for a 5.5.2 checkout made with ``git worktree add``.

It refuses to run unless ``ROW_BOT_DATA_DIR`` names an empty (or new) folder outside ``~/.row-bot``: importing
Row-Bot sets up its databases in that folder at once.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Per 3,000 chats, as the Projects plan (section 11) lays the profile out.
MIX = {
    "plain": 2300, "design": 300, "code": 150, "workflow": 80, "channel": 40,
    "fork": 30, "delegated": 60, "incognito": 40,
}
PINNED, HELD = 10, 50
MEMORIES, RELATIONS, DOCUMENTS, PROFILES, WORKFLOWS = 6000, 9000, 150, 20, 25

TOPICS = [
    ("garden", "raised beds", "tomatoes", "compost", "the allotment"),
    ("travel", "Lisbon", "train times", "the hotel", "a day trip"),
    ("cooking", "sourdough", "the starter", "a curry", "meal prep"),
    ("work", "the quarterly report", "a client brief", "the budget", "Monday's meeting"),
    ("fitness", "a 10k plan", "intervals", "the gym", "stretching"),
    ("money", "the savings pot", "a spreadsheet", "the energy bill", "a pension"),
    ("writing", "chapter three", "the villain", "a short story", "the edit"),
    ("home", "the boiler", "a new sofa", "painting the hall", "the landlord"),
    ("music", "the guitar", "a chord chart", "practice", "the setlist"),
    ("code", "the parser", "a failing test", "the release", "a refactor"),
]
PREDICATES = ["works_on", "likes", "lives_in", "knows", "part_of", "related_to", "uses", "visited"]
ENTITY_TYPES = ["fact", "preference", "person", "event", "place", "project", "concept", "organisation"]


def _require_scratch() -> Path:
    raw = os.environ.get("ROW_BOT_DATA_DIR", "").strip()
    if not raw:
        sys.exit("Set ROW_BOT_DATA_DIR to a scratch folder first.")
    folder = Path(raw).expanduser().resolve()
    real = (Path.home() / ".row-bot").resolve()
    if folder == real or real in folder.parents or folder in real.parents:
        sys.exit(f"Refusing: {folder} is (or holds) the real Row-Bot profile.")
    if folder.exists() and any(folder.iterdir()):
        sys.exit(f"Refusing: {folder} is not empty. Give a new or empty folder.")
    folder.mkdir(parents=True, exist_ok=True)
    # A profile for tests: no install count, no Claude plan, no Ollama start.
    os.environ.update(ROW_BOT_INSTALL_COUNT="0", ROW_BOT_CLAUDE_PLAN_OFF="1", ROW_BOT_AUTO_START_OLLAMA="0")
    return folder


class FixtureEmbeddings:
    """An 8-number embedding from a hash of the text, as ``tests/fixtures/search_5_5_1.py`` uses."""

    def embed_query(self, text: str) -> list[float]:
        return [(byte - 127.5) / 127.5 for byte in hashlib.sha256(text.encode()).digest()[:8]]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(text) for text in texts]


def _scaled(count: int, chats: int) -> int:
    return max(1, round(count * chats / 3000))


def _line(rng: random.Random, topic: tuple[str, ...]) -> str:
    _area, *things = topic
    a, b = rng.sample(things, 2)
    return rng.choice([
        f"Can you help me think through {a}? I keep going back and forth on {b}.",
        f"Here's where I am with {a}: mostly done, but {b} still needs work.",
        f"What's a sensible next step for {a}, given {b}?",
        f"Remind me what we decided about {a} and {b}.",
        f"Draft a short note about {a}, and mention {b} once.",
    ])


def _reply(rng: random.Random, topic: tuple[str, ...]) -> str:
    _area, *things = topic
    a, b = rng.sample(things, 2)
    return (f"For {a}, I'd start small: pick one thing to change this week and see how it goes. "
            f"On {b}, the main question is what you want from it. " + rng.choice([
                "Want me to write that up?", "I can make a checklist if that helps.", "Shall I set a reminder?"]))


def _messages(rng: random.Random, topic: tuple[str, ...], count: int, prefix: str) -> list:
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    out: list = []
    turn = 0
    while len(out) < count:
        out.append(HumanMessage(id=f"{prefix}-h{turn}", content=_line(rng, topic)))
        if rng.random() < 0.15:
            call = f"{prefix}-c{turn}"
            out.append(AIMessage(id=f"{prefix}-t{turn}", content="", tool_calls=[
                {"id": call, "name": "search_memory", "args": {"query": topic[1]}}]))
            out.append(ToolMessage(id=f"{prefix}-r{turn}", tool_call_id=call, name="search_memory",
                                   content=f"No saved notes about {topic[1]} yet."))
        out.append(AIMessage(id=f"{prefix}-a{turn}", content=_reply(rng, topic)))
        turn += 1
    return out


def _hold_for_undo(conn: sqlite3.Connection, thread_ids: list[str]) -> None:
    """Deleted moments ago, still in the store until Undo ends. In UTC with its zone, as Row-Bot writes this
    one time (its others are local): its start-up clean-up compares it."""
    now = datetime.now(timezone.utc).isoformat()
    conn.executemany("UPDATE thread_meta SET deleted_at=? WHERE thread_id=?", [(now, tid) for tid in thread_ids])


def build(chats: int, seed: int, folder: Path, log=print) -> dict:
    """Make the profile; returns the counts made, also written to ``synthetic-profile.json``."""
    rng = random.Random(seed)
    started = time.monotonic()
    from row_bot import agent_profiles, knowledge_graph, tasks, threads
    from row_bot.conversation_resources import bind
    from row_bot.designer.state import DesignerProject
    from row_bot.designer.storage import save_project
    from row_bot.developer.storage import add_or_update_local_workspace

    tasks.ensure_task_schema()
    mix = {kind: _scaled(count, chats) for kind, count in MIX.items()}
    mix["plain"] = max(1, chats - sum(count for kind, count in mix.items() if kind != "plain"))

    folders = []
    for name in ("synthetic-app", "synthetic-site"):
        path = folder / "code-folders" / name
        path.mkdir(parents=True, exist_ok=True)
        (path / "README.md").write_text(f"# {name}\n\nA made-up project for tests.\n", encoding="utf-8")
        folders.append(add_or_update_local_workspace(str(path)))

    profiles = [agent_profiles.save_agent_profile(
        {"display_name": f"Helper {index:02d}", "description": "A made-up agent profile.",
         "instructions": f"Be brief. Prefer lists. Profile {index}."}) for index in range(_scaled(PROFILES, chats))]

    workflow_ids = [tasks.create_task(f"Synthetic workflow {index:02d}", prompts=[f"Summarise topic {index}."],
                                      enabled=False, apply_default_skills=False)
                    for index in range(_scaled(WORKFLOWS, chats))]

    base = datetime(2026, 1, 5, 9, 0, 0)
    made: dict[str, list[str]] = {kind: [] for kind in mix}
    kinds = [kind for kind, count in mix.items() if kind not in {"fork", "channel"} for _ in range(count)]
    rng.shuffle(kinds)
    stamps = sorted(base + timedelta(minutes=rng.randint(0, 340 * 24 * 60)) for _ in kinds)
    dated: list[tuple[str, str, str]] = []
    designs: list[str] = []
    for index, (kind, stamp) in enumerate(zip(kinds, stamps)):
        topic = TOPICS[index % len(TOPICS)]
        tid = f"syn{index:05d}"
        name = f"{topic[0].title()}: {rng.choice(topic[1:])} #{index}"
        if kind == "design":
            project = DesignerProject(name=name, thread_id=tid)
            save_project(project)
            threads.create_thread(name, thread_id=tid, project_id=project.id, seed_default_skills=False)
            if designs and len(designs) % 3 == 0:
                # A second design as a reference: the chat's bindings are then written out, not derived.
                bind(tid, "artifact", designs[-1], expected_revision=0, role="reference")
            designs.append(project.id)
        elif kind == "code":
            workspace = folders[index % len(folders)]
            if len(made["code"]) % 2:
                # Bound from the chat, as choosing a code folder does: written to resource_bindings_json.
                threads.create_thread(name, thread_id=tid, thread_type="code", seed_default_skills=False)
                bind(tid, "workspace", workspace.id, expected_revision=0, role="primary")
            else:
                threads.create_thread(name, thread_id=tid, thread_type="code", developer_workspace_id=workspace.id,
                                      project_workspace_id=workspace.id, seed_default_skills=False)
        elif kind == "delegated":
            profile = profiles[index % len(profiles)] if profiles else {}
            threads.create_thread(f"Helper: {name}", thread_id=tid, thread_type="agent_child",
                                  agent_profile_id=str(profile.get("id") or ""),
                                  agent_profile_slug=str(profile.get("slug") or ""), seed_default_skills=False)
        else:
            threads.create_thread(name, thread_id=tid, seed_default_skills=False,
                                  incognito=kind == "incognito")
        count = max(2, int(rng.gauss(20, 8)))
        threads.append_checkpoint_messages(tid, _messages(rng, topic, count, tid))
        dated.append((stamp.isoformat(), stamp.isoformat(), tid))
        made[kind].append(tid)
        if index and index % 500 == 0:
            log(f"  {index} chats ({time.monotonic() - started:.0f} s)")

    with closing(tasks._get_conn()) as task_conn, task_conn:
        for index, tid in enumerate(made["workflow"]):
            task_id = workflow_ids[index % len(workflow_ids)]
            task_conn.execute(
                "INSERT INTO task_runs (id, task_id, thread_id, started_at, status, steps_total, steps_done, "
                "task_name, task_icon) VALUES (?, ?, ?, ?, 'completed', 1, 1, ?, '⚡')",
                (f"run-{tid}", task_id, tid, datetime(2026, 6, 1).isoformat(), f"Synthetic workflow {index}"))

    from row_bot.channels.conversations import ChannelConversation, current_thread

    channel_threads = []
    for index in range(mix["channel"]):
        conversation = ChannelConversation(channel="telegram", key=f"9000{index:04d}",
                                           default_thread_id=f"tg_9000{index:04d}",
                                           name=f"Telegram · Person {index}", target=f"9000{index:04d}")
        tid = current_thread(conversation)
        threads.append_checkpoint_messages(tid, _messages(rng, TOPICS[index % len(TOPICS)], 6, tid))
        channel_threads.append(tid)
    made["channel"] = channel_threads

    for index in range(mix["fork"]):
        source = made["plain"][index * 7 % len(made["plain"])]
        cut = next(message.id for message in threads.get_latest_checkpoint_messages(source)
                   if getattr(message, "type", "") == "ai" and message.content)
        made["fork"].append(threads.fork_conversation(source, at_message_id=cut, include_message=True).conversation_id)

    with closing(sqlite3.connect(threads.DB_PATH)) as conn, conn:
        # Spread over most of a year, oldest first, as a real profile's are.
        conn.executemany("UPDATE thread_meta SET created_at=?, updated_at=? WHERE thread_id=?", dated)
        everyday = [tid for kind in ("plain", "code", "design") for tid in made[kind]]
        for tid in rng.sample(everyday, min(PINNED, len(everyday))):
            conn.execute("UPDATE thread_meta SET pinned_at=? WHERE thread_id=?", (base.isoformat(), tid))
        held = rng.sample(made["plain"], min(_scaled(HELD, chats), len(made["plain"]) // 4))
        _hold_for_undo(conn, held)

    knowledge_graph._skip_reindex = True  # Vectors are built later from the fixture embedding, if at all.
    knowledge_graph._ensure_user_entity()
    sources = [tid for kind in ("plain", "code", "design", "channel") for tid in made[kind]]
    entity_ids = []
    for index in range(_scaled(MEMORIES, chats)):
        topic = TOPICS[index % len(TOPICS)]
        tid = sources[index * 13 % len(sources)]
        properties = {"source_thread_id": tid, "source_thread_name": f"chat {tid}"}
        if index % 40 == 0:
            properties["status"] = "archived"
        elif index % 25 == 0:
            properties["status"] = "superseded"
        entity = knowledge_graph.save_entity(
            ENTITY_TYPES[index % len(ENTITY_TYPES)], f"{topic[0].title()} note {index}",
            f"{_reply(rng, topic)} (made-up memory {index})", properties=properties, source="extraction")
        entity_ids.append(entity["id"])
        if index and index % 1000 == 0:
            log(f"  {index} memories ({time.monotonic() - started:.0f} s)")
    relations = 0
    for index in range(_scaled(RELATIONS, chats)):
        first, second = rng.sample(entity_ids, 2)
        if knowledge_graph.add_relation(first, second, PREDICATES[index % len(PREDICATES)], source="extraction",
                                        properties={"source_thread_ids": [sources[index % len(sources)]]}):
            relations += 1

    documents = _documents(folder, _scaled(DOCUMENTS, chats), rng)
    counts = {
        "seed": seed, "chats": {kind: len(ids) for kind, ids in made.items()},
        "visible_chats": sum(len(ids) for ids in made.values()) - len(held), "held_for_undo": len(held),
        "memories": len(entity_ids), "relations": relations, "documents": documents,
        "agent_profiles": len(profiles), "workflows": len(workflow_ids), "code_folders": len(folders),
        "seconds": round(time.monotonic() - started, 1),
    }
    (folder / "synthetic-profile.json").write_text(json.dumps(counts, indent=2), encoding="utf-8")
    return counts


def _documents(folder: Path, count: int, rng: random.Random) -> int:
    """Documents indexed with the fixture embedding: the library lists them and search finds them."""
    from row_bot import documents

    embeddings = FixtureEmbeddings()
    documents.get_embedding_model = lambda *_args, **_kwargs: embeddings
    source = folder / "synthetic-documents"
    source.mkdir(exist_ok=True)
    made = 0
    for index in range(count):
        topic = TOPICS[index % len(TOPICS)]
        path = source / f"{topic[0]}-notes-{index:03d}.md"
        body = "\n\n".join(_reply(rng, topic) for _ in range(12))
        path.write_text(f"# {topic[0].title()} notes {index}\n\n{body}\n", encoding="utf-8")
        documents.load_and_vectorize_document(str(path), display_name=path.name)
        made += 1
    return made


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--chats", type=int, default=3000, help="How many chats (default 3,000; the test slice is 200)")
    parser.add_argument("--seed", type=int, default=56)
    parser.add_argument("--made-by", type=Path, help="Another checkout (with its own .venv) whose Row-Bot makes it")
    args = parser.parse_args(argv)
    folder = _require_scratch()
    if args.made_by:
        checkout = args.made_by.resolve()
        python = next((path for path in (checkout / ".venv" / "Scripts" / "python.exe",
                                         checkout / ".venv" / "bin" / "python") if path.exists()), None)
        if python is None:
            sys.exit(f"No .venv in {checkout}.")
        env = {**os.environ, "PYTHONPATH": str(checkout / "src")}
        return subprocess.run([str(python), str(Path(__file__).resolve()), "--chats", str(args.chats),
                               "--seed", str(args.seed)], cwd=checkout, env=env, check=False).returncode
    print(f"Making a {args.chats}-chat profile in {folder}")
    counts = build(args.chats, args.seed, folder)
    print(json.dumps(counts, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
