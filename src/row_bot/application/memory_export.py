"""Export memories (5.6 F3): a local .zip a person keeps or takes to another app.

The archive holds:

* ``memories/<subject>-<id>.md``: one Markdown file per memory, with front matter (type, status, projects,
  source, dates, aliases, tags, links), then its subject as a heading and what it says;
* ``memories.json``: the same memories as data, for another app to read;
* ``export-report.md``: what is in it, and anything left out with the reason (Mem's pattern).

It is built on this computer from ``memory.db``, opened read only, in one snapshot, and read in bounded
batches (a document's projects come from ``threads.db``, read only too); nothing outside the data folder is read and nothing is written to the profile. The archive is held to
:data:`MAX_EXPORT_BYTES` of content: memories past that are named in the report, never cut silently. It is then
offered to save the one way every Export saves (``save_offers``): the desktop Save dialog or a download.

Front matter values are JSON strings, which YAML reads as the same double-quoted strings, so a subject with a
colon, quotes, ``---`` or a new line can't break out of its field.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
import io
import json
import re
import sqlite3
import stat
from typing import Any
import zipfile

from row_bot.data_paths import get_memory_db_path, get_row_bot_data_dir
from row_bot.knowledge_views import memory_origin
from row_bot.log_redaction import memory_logger
from row_bot.project_memory import Scopes

logger = memory_logger(__name__)

# Uncompressed content held for one archive: well under the save offer's own cap, so the whole archive is
# held in memory once at most. A memory is at most ~32 KB, so this is tens of thousands of memories.
MAX_EXPORT_BYTES = 96 * 1024 * 1024
MAX_LINKS_PER_MEMORY = 50
MAX_RELATIONS = 200_000
MAX_LEFT_OUT_NAMED = 200
GENERAL = "general"  # Knowledge's scope for memories of no project.
_BATCH = 256
_COLUMNS = ("id", "entity_type", "subject", "description", "aliases", "tags", "properties", "source",
            "created_at", "updated_at")
_STATUSES = {"active", "needs_review", "superseded", "archived"}
_ID = re.compile(r"[A-Za-z0-9:_-]{1,128}")
_PROJECT = re.compile(r"[A-Za-z0-9_-]{1,128}")


class MemoryExportError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class MemoryExport:
    file_name: str
    data: bytes
    exported: int
    left_out: int


# Reading -------------------------------------------------------------------------------------------------


def _linked(path) -> bool:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(metadata.st_mode) or bool(
        getattr(metadata, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _open_store() -> sqlite3.Connection | None:
    """``memory.db`` read only, or ``None`` when there is none; refused when it, its sidecars or a folder on the
    way leads out of the data folder."""
    root = get_row_bot_data_dir(create=False).absolute()
    path = get_memory_db_path(create_parent=False).absolute()
    try:
        relative = path.relative_to(root)
    except ValueError:
        raise MemoryExportError("knowledge_unavailable") from None
    if _linked(root):
        raise MemoryExportError("knowledge_unavailable")
    candidate = root
    for component in relative.parts:
        candidate = candidate / component
        if _linked(candidate):
            raise MemoryExportError("knowledge_unavailable")
    for sidecar in (path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        if _linked(sidecar):
            raise MemoryExportError("knowledge_unavailable")
    if not path.is_file():
        return None
    if path.resolve().parent != root.resolve():
        raise MemoryExportError("knowledge_unavailable")
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")  # One snapshot for every pass below.
        tables = {row[1] for row in conn.execute("PRAGMA table_list") if row[0] == "main" and row[2] == "table"}
        if "entities" not in tables:
            conn.close()
            raise MemoryExportError("knowledge_unavailable")
        columns = {row[1] for row in conn.execute('PRAGMA table_info("entities")')}
        if not set(_COLUMNS) <= columns:
            conn.close()
            raise MemoryExportError("knowledge_unavailable")
        return conn
    except sqlite3.Error:
        logger.warning("Memory export couldn't open the memory store", exc_info=False)
        raise MemoryExportError("knowledge_unavailable") from None


def _rows(conn: sqlite3.Connection, validate: Callable[[], None]) -> Iterator[sqlite3.Row]:
    cursor = conn.execute(f"SELECT {','.join(_COLUMNS)} FROM entities ORDER BY created_at, id")
    while batch := cursor.fetchmany(_BATCH):
        validate()
        yield from batch


def _links(conn: sqlite3.Connection, validate: Callable[[], None]) -> dict[str, list[tuple[str, str, str]]]:
    """Each memory's links: (relation, direction, the other memory's id), at most a bounded number in all."""
    tables = {row[1] for row in conn.execute("PRAGMA table_list") if row[0] == "main" and row[2] == "table"}
    if "relations" not in tables:
        return {}
    links: dict[str, list[tuple[str, str, str]]] = {}
    cursor = conn.execute(
        "SELECT source_id, target_id, relation_type FROM relations ORDER BY updated_at, id LIMIT ?",
        (MAX_RELATIONS,))
    while batch := cursor.fetchmany(1000):
        validate()
        for source_id, target_id, relation in batch:
            if not all(isinstance(value, str) for value in (source_id, target_id, relation)):
                continue
            relation = relation[:64]
            links.setdefault(source_id, []).append((relation, "outgoing", target_id))
            links.setdefault(target_id, []).append((relation, "incoming", source_id))
    return links


# Shaping -------------------------------------------------------------------------------------------------


def _props(raw: Any) -> dict[str, Any]:
    try:
        value = json.loads(raw) if isinstance(raw, str) and raw else {}
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("unreadable properties") from None
    if not isinstance(value, dict):
        raise ValueError("unreadable properties")
    return value


def _items(value: str) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()][:64]


def _source(source: str, props: dict[str, Any]) -> dict[str, str]:
    """Where it came from, in the person's terms; no file paths."""
    context = props.get("source_context") if isinstance(props.get("source_context"), dict) else {}
    origin = memory_origin(source, context)
    detail = ""
    if origin == "chat" or (origin == "manual" and props.get("source_thread_name")):
        detail = str(props.get("source_thread_name") or context.get("thread_name") or "")
    elif origin == "document":
        name = str(context.get("display_name") or context.get("document_title") or "")
        detail = name.replace("\\", "/").rsplit("/", 1)[-1]
    elif origin == "import":
        from row_bot.memory_import.sink import source_words

        detail = source_words(source.removeprefix("import:")) if source.startswith("import:") else ""
    return {"kind": origin, "detail": detail[:256]}


def _memory(row: sqlite3.Row, scopes: Scopes, scope: str = "") -> dict[str, Any]:
    """One memory as the export writes it; ``ValueError`` when it can't be read. One project's export (*scope*)
    names no other project the memory is in. When a memory's projects can't be told, there is no export: it would
    put them under general memory, or leave them out unsaid."""
    values = {key: row[key] for key in _COLUMNS}
    if not all(isinstance(values[key], str) for key in _COLUMNS if key != "properties") or not _ID.fullmatch(
            values["id"]):
        raise ValueError("unreadable memory")
    props = _props(values["properties"])
    status = str(props.get("status") or "active").lower()
    projects = scopes.of(values)
    if projects is None:
        raise MemoryExportError("knowledge_unavailable")
    return {
        "id": values["id"],
        "type": values["entity_type"][:64],
        "subject": values["subject"].replace("\0", "")[:256],
        "content": values["description"].replace("\0", ""),
        "status": status if status in _STATUSES else "active",
        "project_ids": [scope] if scope in projects else sorted(filter(_PROJECT.fullmatch, projects)),
        "source": _source(values["source"], props),
        "created_at": values["created_at"][:64],
        "updated_at": values["updated_at"][:64],
        "aliases": _items(values["aliases"]),
        "tags": _items(values["tags"]),
    }


def _with_links(memory: dict[str, Any], links: dict[str, list[tuple[str, str, str]]],
                subjects: dict[str, str]) -> dict[str, Any]:
    found = [
        {"relation": relation, "direction": direction, "id": peer, "subject": subjects[peer]}
        for relation, direction, peer in links.get(memory["id"], ())
        if peer in subjects
    ]
    return {**memory, "links": found[:MAX_LINKS_PER_MEMORY], "link_count": len(found)}


def _slug(subject: str) -> str:
    plain = re.sub(r"[^a-z0-9]+", "-", subject.lower()).strip("-")[:60].rstrip("-")
    return plain or "memory"


def file_name_for(memory: dict[str, Any]) -> str:
    """The memory's file in the archive: only letters, digits and dashes, unique by its id."""
    identifier = re.sub(r"[^A-Za-z0-9_-]", "-", memory["id"])
    return f"memories/{_slug(memory['subject'])}-{identifier}.md"


def _scalar(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def markdown(memory: dict[str, Any]) -> str:
    """One memory's Markdown file: front matter, its subject as a heading, then what it says."""
    lines = ["---"]
    for key in ("id", "type", "status", "subject"):
        lines.append(f"{key}: {_scalar(memory[key])}")
    if memory["project_ids"]:
        lines.append(f"projects: {_scalar(memory['project_ids'])}")
    lines.append(f"source: {_scalar(memory['source']['kind'])}")
    if memory["source"]["detail"]:
        lines.append(f"source_detail: {_scalar(memory['source']['detail'])}")
    lines.append(f"created: {_scalar(memory['created_at'])}")
    lines.append(f"updated: {_scalar(memory['updated_at'])}")
    lines.append(f"aliases: {_scalar(memory['aliases'])}")
    lines.append(f"tags: {_scalar(memory['tags'])}")
    if memory["links"]:
        lines.append("links:")
        for link in memory["links"]:
            lines.append(f"  - {_scalar({'relation': link['relation'], 'direction': link['direction'], 'subject': link['subject']})}")
    else:
        lines.append("links: []")
    lines.append("---")
    heading = " ".join(memory["subject"].split()) or "Memory"
    body = memory["content"].strip()
    return "\n".join(lines) + f"\n\n# {heading}\n\n" + (body + "\n" if body else "")


def _scope_words(scope: str) -> str:
    if scope == GENERAL:
        return "Only general memory: memories that belong to no project."
    if scope:
        from row_bot.chat_projects import saved_name

        name = " ".join(saved_name(scope).split())
        return f"Only the memories learned in one project: {name or f'`{scope}`'}."
    return "Every memory, from every project and general memory."


def _report(*, made_at: str, scope: str, exported: int, left_out: list[tuple[str, str]],
            left_out_count: int, unreadable_elsewhere: int, by_type: dict[str, int]) -> str:
    lines = [
        "# Row-Bot memory export",
        "",
        f"Made on this computer on {made_at}. {_scope_words(scope)}",
        "",
        f"- **{exported}** {'memory' if exported == 1 else 'memories'}, one Markdown file each in `memories/`, and "
        "all of them in `memories.json`.",
    ]
    if by_type:
        lines.append("- By type: " + ", ".join(f"{name} {count}" for name, count in sorted(by_type.items())) + ".")
    lines += [
        "- Every status is included (active, needs review, replaced, archived); each file says which.",
        "- Incognito chats hold no memories, so nothing from them is here.",
        "- Documents themselves aren't included, only what Row-Bot learned from them.",
        "",
        "## Left out",
        "",
    ]
    if not left_out_count:
        lines.append("Nothing was left out.")
    else:
        lines.append("1 memory was left out:" if left_out_count == 1 else f"{left_out_count} memories were left out:")
        lines.append("")
        lines += [f"- `{identifier}`: {reason}" for identifier, reason in left_out[:MAX_LEFT_OUT_NAMED]]
        if left_out_count > MAX_LEFT_OUT_NAMED:
            lines.append(f"- and {left_out_count - MAX_LEFT_OUT_NAMED} more.")
    if unreadable_elsewhere:
        lines += ["", "1 memory couldn't be read, so this export couldn't tell whether it belongs here. Export all "
                  "memories to see it listed." if unreadable_elsewhere == 1 else
                  f"{unreadable_elsewhere} memories couldn't be read, so this export couldn't tell whether they "
                  "belong here. Export all memories to see them listed."]
    return "\n".join(lines) + "\n"


# Building ------------------------------------------------------------------------------------------------


def build_memory_export(*, scope: str = "", validate: Callable[[], None] = lambda: None,
                        now: Callable[[], datetime] = datetime.now) -> MemoryExport:
    """The export, from one read-only snapshot of the memory store, read three times in batches: once to choose
    what fits, once for ``memories.json``, once for the Markdown files. No memory's text is held longer than it
    takes to write it.

    *scope* is Knowledge's: ``""`` every memory, ``"general"`` only memories of no project, or a project's id for
    exactly that project's memories. Links to a memory outside the scope are left out, so no other project's
    memory is named in it.
    """
    if not isinstance(scope, str) or not (scope in {"", GENERAL} or _PROJECT.fullmatch(scope)):
        raise MemoryExportError("invalid_command")
    validate()
    made = now()
    conn = _open_store()
    left_out: list[tuple[str, str]] = []
    left_out_count = 0
    unreadable_elsewhere = 0
    by_type: dict[str, int] = {}
    scopes = Scopes()
    subjects: dict[str, str] = {}  # The memories that fit, by id: their links name them.
    buffer = io.BytesIO()
    try:
        links: dict[str, list[tuple[str, str, str]]] = {}

        def chosen() -> Iterator[dict[str, Any]]:
            for row in _rows(conn, validate):
                if row["id"] in subjects:
                    yield _with_links(_memory(row, scopes, scope), links, subjects)

        if conn is not None:
            links = _links(conn, validate)
            used = 0
            for row in _rows(conn, validate):
                try:
                    memory = _memory(row, scopes, scope)
                except ValueError:
                    if scope:
                        unreadable_elsewhere += 1
                        continue
                    left_out_count += 1
                    identifier = row["id"] if isinstance(row["id"], str) and _ID.fullmatch(row["id"]) else "unnamed"
                    left_out.append((identifier, "it couldn't be read"))
                    continue
                if scope and (memory["project_ids"] if scope == GENERAL else scope not in memory["project_ids"]):
                    continue
                # Its file and its entry in memories.json, with room for its front matter and links.
                size = 2 * len(memory["content"].encode()) + 8192
                if used + size > MAX_EXPORT_BYTES:
                    left_out_count += 1
                    left_out.append((memory["id"], "the export reached its size limit"))
                    continue
                used += size
                subjects[memory["id"]] = memory["subject"]
                by_type[memory["type"]] = by_type.get(memory["type"], 0) + 1
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            with archive.open("memories.json", "w") as stream:
                stream.write(b'{"schema_version":1,"memories":[')
                for index, memory in enumerate(chosen() if conn is not None else ()):
                    stream.write((b"," if index else b"") + json.dumps(memory, ensure_ascii=False).encode())
                stream.write(b"]}")
            for memory in chosen() if conn is not None else ():
                archive.writestr(file_name_for(memory), markdown(memory))
            archive.writestr("export-report.md", _report(
                made_at=made.isoformat(timespec="minutes"), scope=scope, exported=len(subjects),
                left_out=left_out, left_out_count=left_out_count, unreadable_elsewhere=unreadable_elsewhere,
                by_type=by_type))
    finally:
        if conn is not None:
            conn.close()
    validate()
    return MemoryExport(f"row-bot-memories-{made:%Y-%m-%d}.zip", buffer.getvalue(), len(subjects), left_out_count)
