"""The person lets Row-Bot use one of their sandboxes for them, approvals there included (5.5.2).

Once per sandbox and conversation, Row-Bot asks: "Let Row-Bot use the “Trial run” sandbox for you?". With the
person's yes, it clicks anything on that sandbox's own pages and answers what its chats wait on, with no card here.
Without it, everything a sandbox waits on is the person's own card, as before.

What holds whatever anyone chose:

- Only the person gives it: no approval level, reviewer, rule, workflow or page does (``approval_gate.person_approval``),
  and their answer holds for this sandbox, this conversation and the connections the card named. It is kept here, with
  this Row-Bot's own activity, never in the sandbox's folder, so a sandbox can't give itself one.
- The sandbox is known by its record and the port of the process this Row-Bot started (``sandboxes.at``), never by what
  a page says.
- A new connection there (an MCP server, a channel, a sign-in) asks once more, naming it. So does a sandbox where
  something may run at a looser approval level than this chat, before Row-Bot presses or answers anything there.
- Real payments stay the person's (``Standing.payment``).
- Neither asked for nor used under Block, in a chat app, or in a conversation other people share.

A helper agent may use its parent conversation's yes; one given in a helper covers only that helper. A no holds until
the person next writes in that chat, so they aren't asked at every click and can still change their mind there. A yes
holds until they take it back in the sandbox's menu.

``standing_here`` is the other side: what a sandbox tells the Row-Bot that made it, read in the sandbox's own process.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
import unicodedata
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PERSON_ONLY_REASON = "Only you can let Row-Bot use a sandbox for you."
HINT = "Real payments still ask you. Take this back any time in the sandbox's menu."
_SCHEMA = ("CREATE TABLE IF NOT EXISTS sandbox_use (conversation_id TEXT NOT NULL, sandbox_id TEXT NOT NULL, "
           "allowed INTEGER NOT NULL, connections TEXT NOT NULL, request TEXT NOT NULL, "
           "answered_at REAL NOT NULL, "
           "PRIMARY KEY (conversation_id, sandbox_id))")
_MAX_CONNECTIONS = 200
_NAMED = 8


@dataclass(frozen=True)
class Standing:
    """What a running sandbox is connected to ({id: name}) and waits on now ({id: what})."""

    connections: Mapping[str, str] = field(default_factory=dict)
    waiting: Mapping[str, str] = field(default_factory=dict)
    # One of those is a real payment: the person's alone.
    payment: bool = False
    # The loosest approval level anything there may run at.
    level: str = "full"


# ── In the sandbox: what it tells the Row-Bot that made it ────────────────────


def _clean(value: Any, limit: int = 48) -> str:
    """A name a sandbox gives, safe to show: one line, no control or direction characters."""
    text = "".join(char for char in unicodedata.normalize("NFKC", str(value or ""))
                   if unicodedata.category(char)[0] != "C" or char in "\n\t ")
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


_models: tuple[Any, list[tuple[str, str]]] | None = None


def _model_sign_ins() -> list[tuple[str, str]]:
    """The providers it can answer with; read again only once a secret or the provider settings changed."""
    global _models
    from row_bot import sandboxes, secret_store
    from row_bot.providers.config import CONFIG_PATH, load_provider_config

    try:
        saved = CONFIG_PATH.stat().st_mtime_ns
    except OSError:
        saved = 0
    key = (str(CONFIG_PATH), saved, secret_store.change_count(), int(time.monotonic() // 60))
    if _models is not None and _models[0] == key:
        return _models[1]
    found = [(f"model:{item['provider_id']}", str(item["name"])) for item in sandboxes.offered_sign_ins()
             if item["provider_id"] != sandboxes.GITHUB]
    for endpoint in load_provider_config().get("custom_endpoints") or []:
        if isinstance(endpoint, dict):
            where = str(endpoint.get("base_url") or "")
            found.append((f"endpoint:{endpoint.get('provider_id') or endpoint.get('id') or ''}:{_digest(where)}",
                          str(endpoint.get("name") or endpoint.get("display_name") or "A model server")))
    _models = (key, found)
    return found


def _digest(value: Any) -> str:
    import hashlib

    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:12]


def connections_here() -> list[dict[str, str]]:
    """What this Row-Bot can reach as someone: sign-ins, MCP servers, channels, accounts, key tools and plugins that
    are on. An MCP server whose address or command changed is another connection."""
    from row_bot import sandbox_outbox
    from row_bot.integrations import builtin, facts
    from row_bot.mcp_client import config

    found = list(_model_sign_ins())
    if config.is_globally_enabled():
        for name, server in config.get_servers(enabled_only=True).items():
            at = {key: server.get(key) for key in ("transport", "command", "args", "url", "cwd")}
            found.append((f"mcp:{name}:{_digest(at)}", str(server.get("label") or name)))
    for row in builtin.rows():
        channel = str(row["id"]).removeprefix("builtin:channel:")
        outbox = channel != row["id"] and sandbox_outbox.is_outbox(channel)  # Reaches nobody.
        if row["lifecycle"] == "installed" and not row["blockers"] and not outbox:
            found.append((str(row["id"]), str(row["name"])))
    rows, _errors = facts.inventory(lambda: None)
    found += [(str(row["id"]), str(row["name"])) for row in rows
              if row["kind"] == "plugin" and row["lifecycle"] == "installed"]
    named = {key[:256]: _clean(name) or "An app" for key, name in found}
    return [{"id": key, "name": name} for key, name in sorted(named.items())][:_MAX_CONNECTIONS]


def _loosest_here() -> str:
    """The loosest approval level anything here may run at: a new chat, a chat there is, or a workflow."""
    from row_bot.approval_policy import approval_rank, normalize_approval_mode
    from row_bot.full_autonomy import new_level
    from row_bot.tasks import get_task_approval_mode, list_tasks
    from row_bot.threads import approval_levels_in_use

    levels = [new_level(), *approval_levels_in_use(), *(get_task_approval_mode(task) for task in list_tasks())]
    return normalize_approval_mode(max(levels, key=approval_rank))


def standing_here() -> dict[str, Any]:
    """This sandbox's connections, and what it waits on: the answer to ``GET /api/v1/sandbox-standing``."""
    from row_bot.application.client_monitor import read_pending_approvals
    from row_bot.tasks import get_pending_approvals
    from row_bot.tools.approval_gate import app_only_card

    page = read_pending_approvals()
    now = datetime.now().isoformat()
    return {"connections": connections_here(),
            "waiting": [{"id": item["id"], "what": _clean(item.get("what") or item.get("title"), 160) or "Something"}
                        for item in page["items"]][:50],
            "payment": any(app_only_card(row.get("approval_payload_json")) for row in get_pending_approvals()
                           if not row.get("timeout_at") or row["timeout_at"] >= now),
            "level": _loosest_here()}


# ── Here: the person's answers ────────────────────────────────────────────────


@dataclass(frozen=True)
class Answer:
    """What the person said for one conversation and sandbox."""

    conversation_id: str
    allowed: bool
    connections: frozenset[str]
    request: str = ""  # The person's message it was asked for (``_request``).


def _path() -> Path:
    from row_bot.data_paths import get_activity_db_path

    return get_activity_db_path(create_parent=False)


def _connect() -> sqlite3.Connection:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=5)
    connection.execute(_SCHEMA)
    return connection


def answer_for(conversations: list[str], sandbox_id: str) -> Answer | None:
    """The nearest conversation's answer: this one's, else its parent's. Raises when the store can't be read."""
    if not conversations or not _path().is_file():
        return None
    with closing(_connect()) as connection:
        rows = {str(row[0]): row for row in connection.execute(
            "SELECT conversation_id, allowed, connections, request FROM sandbox_use WHERE sandbox_id = ?", (sandbox_id,))}
    for conversation in conversations:
        row = rows.get(conversation)
        if row is not None:
            return Answer(conversation, row[1] == 1, frozenset(str(item) for item in json.loads(row[2])), str(row[3]))
    return None


def _keep(conversation_id: str, sandbox_id: str, allowed: bool, connections: Mapping[str, str],
          request: str) -> None:
    with closing(_connect()) as connection, connection:
        connection.execute("INSERT OR REPLACE INTO sandbox_use VALUES (?, ?, ?, ?, ?, ?)",
                           (conversation_id, sandbox_id, int(allowed), json.dumps(sorted(connections)), request,
                            time.time()))


def forget(*, sandbox_id: str = "", conversation_id: str = "") -> int:
    """Drop the answers for a sandbox (deleted, or taken back) or a conversation (deleted); how many."""
    if bool(sandbox_id) == bool(conversation_id):
        return 0
    for key in [key for key in list(_TOLD_NO) if (conversation_id or sandbox_id) in key]:
        _TOLD_NO.pop(key, None)
    if not _path().is_file():
        return 0
    column, value = ("sandbox_id", sandbox_id) if sandbox_id else ("conversation_id", conversation_id)
    with closing(_connect()) as connection, connection:
        return int(connection.execute(f"DELETE FROM sandbox_use WHERE {column} = ?", (value,)).rowcount or 0)


def in_use(sandbox_id: str) -> bool:
    """Whether the person let Row-Bot use it in some chat: its menu takes that back."""
    try:
        if not _path().is_file():
            return False
        with closing(_connect()) as connection:
            return connection.execute("SELECT 1 FROM sandbox_use WHERE sandbox_id = ? AND allowed = 1",
                                      (sandbox_id,)).fetchone() is not None
    except sqlite3.Error:
        logger.warning("Whether Row-Bot may use a sandbox couldn't be read", exc_info=True)
        return False


# ── Here: may Row-Bot go ahead? ───────────────────────────────────────────────


def standing(sandbox_id: str) -> Standing:
    """What the running sandbox is connected to and waits on; a ``SandboxChatError`` when it doesn't say."""
    from row_bot import sandbox_chat
    from row_bot.approval_policy import known_approval_mode

    found = sandbox_chat.signed_in(sandbox_id, lambda client: client.standing())
    # Never one of this Row-Bot's own marks for a level the person said yes to (``_LEVEL``).
    connections = {f"other:{item['id']}" if str(item["id"]).startswith(_LEVEL) else str(item["id"]):
                   _clean(item["name"]) for item in found["connections"]}
    return Standing(connections, {str(item["id"]): _clean(item["what"], 160) for item in found["waiting"]},
                    found["payment"] is True, known_approval_mode(found.get("level")) or "full")


_LEVEL = "approval-level:"  # Kept with the connections a yes covers: the loosest level it covers there.


def on_block() -> bool:
    """Whether this chat is on Block: it changes nothing in a sandbox either. Fails closed."""
    from row_bot.approval_policy import decision_for_action, normalize_approval_mode
    from row_bot.tools import approval_gate

    return decision_for_action(normalize_approval_mode(approval_gate.current_approval_mode())) == "block"


def looser(now: Standing) -> str:
    """The level something there may run at when it's looser than this chat's, else ""."""
    from row_bot.approval_policy import approval_rank
    from row_bot.tools import approval_gate

    return now.level if approval_rank(now.level) > approval_rank(approval_gate.current_approval_mode()) else ""


def _covers(said: Answer, level: str) -> bool:
    """Whether the person's yes was given for a sandbox that ran things at *level*."""
    from row_bot.approval_policy import approval_rank

    return not level or any(approval_rank(key.removeprefix(_LEVEL)) >= approval_rank(level)
                            for key in said.connections if key.startswith(_LEVEL))


def answered(sandbox_id: str, before: Mapping[str, str]) -> list[str]:
    """What an action there just answered: of what the sandbox waited on before it, what it no longer does. All of
    it when the sandbox doesn't say."""
    from row_bot import sandbox_chat, sandboxes

    for wait in (0.0, 0.5):  # An answer still on its way gets a moment.
        time.sleep(wait)
        try:
            now = standing(sandbox_id).waiting
        except (sandbox_chat.SandboxChatError, sandboxes.SandboxError):
            return list(before.values())
        if gone := [what for key, what in before.items() if key not in now]:
            return gone
    return []


def _usable_here() -> bool:
    """Never under Block, in a chat app, or where other people write too. Fails closed."""
    from row_bot.approval_policy import decision_for_action, normalize_approval_mode
    from row_bot.approval_rules import shared_here
    from row_bot.tools import approval_gate

    level = normalize_approval_mode(approval_gate.current_approval_mode())
    return decision_for_action(level) != "block" and not approval_gate.in_chat_app() and not shared_here()


def _request(conversations: list[str]) -> str:
    """The person's latest message in the chat this is for (a helper's is its parent's), by its id; "" when there is
    none to tell, as in a workflow's run, whose prompts are no one writing."""
    from row_bot import agent
    from row_bot.approval_review import is_persons_own
    from row_bot.threads import get_latest_checkpoint_messages

    if agent.is_background_workflow():
        return ""
    live = agent.current_turn_messages() if len(conversations) == 1 else ()
    for message in reversed(live or get_latest_checkpoint_messages(conversations[-1])):
        if is_persons_own(message):
            return str(getattr(message, "id", "") or "")
    return ""


def _listed(names: list[str]) -> str:
    shown = [f"“{name}”" for name in dict.fromkeys(names)]
    if len(shown) > _NAMED:
        shown = [*shown[:_NAMED], f"{len(shown) - _NAMED} more"]
    return shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]


def card(item: Any, now: Standing, new: list[str], *, level: str = "", again: bool = False) -> dict[str, Any]:
    """The one question, as the person's card: what it would do there, and what the sandbox is connected to. *level*:
    the looser approval level it has to name; *again*: the person said yes before, to less."""
    from row_bot.approval_policy import approval_label
    from row_bot.sandboxes import called
    from row_bot.tools.approval_gate import current_approval_mode

    where = f"the “{_clean(item.name, 60)}” sandbox"
    if again:
        question = f"Let Row-Bot go on using {where} for you?"
        lines = [f"It's now also connected to {_listed([now.connections[key] for key in new])}, and Row-Bot would use "
                 "that there too."] if new else []
    else:
        question = f"Let Row-Bot use {where} for you?"
        lines = []
    if level:
        lines.append(f"Things there can run on {approval_label(level)}, which is looser than this chat "
                     f"({approval_label(current_approval_mode())}).")
    lines.append("In this chat, Row-Bot will click and approve things there by itself. Commands it approves there run "
                 "on this computer.")
    if not new:
        names = list(now.connections.values())
        lines.append(f"Connected to {_listed(names)}: what it does with {'it' if len(names) == 1 else 'them'} there is "
                     "real." if names else "It isn't connected to anything.")
    return {"tool": "sandbox", "label": f"Let Row-Bot use the {called(item.name)}"[:120], "question": question,
            "description": "\n".join(lines), "args": {}, "risk_class": "medium",
            "sandbox": {"name": item.name, "action": "", "hint": HINT}}


def allowed(item: Any, now: Standing, *, needed: bool) -> bool:
    """Whether Row-Bot may use this sandbox by itself in this conversation.

    *needed*: this step can't go ahead without it, so the person is asked when they haven't been, or when their yes was
    for a sandbox no looser than the chat and this one is. A yes whose sandbox gained a connection is always asked
    about again, and a no may be once the person wrote again. Anything that can't be read is a no that isn't kept.
    """
    from row_bot.approval_rules import conversations_here
    from row_bot.tools import approval_gate

    try:
        if not _usable_here():
            return False
        conversations = conversations_here()
        said = answer_for(conversations, item.sandbox_id)
        request = _request(conversations) if said is None or not said.allowed else ""
        level = looser(now) if needed else ""
    except Exception:
        logger.warning("Whether Row-Bot may use a sandbox couldn't be read; it asks as usual", exc_info=True)
        return False
    if said is not None and not said.allowed and request and request != said.request:
        said = None  # The person wrote since they said no.
    if not conversations or (said is not None and not said.allowed) or (said is None and not needed):
        return False
    new = [key for key in now.connections if key not in said.connections] if said is not None else []
    if said is not None and _covers(said, level):
        level = ""
        if not new:
            return True
    binding = approval_gate.call_binding("sandbox_use", {
        "sandbox": item.sandbox_id, "conversation": conversations[0], "connections": sorted(now.connections),
        "new": sorted(new), "level": level})
    yes, line = approval_gate.person_approval(card(item, now, new, level=level, again=said is not None),
                                              binding=binding, reason=PERSON_ONLY_REASON)
    if line == approval_gate.APPROVAL_CHANGED or approval_gate.asks_nobody():
        return False  # Nobody answered this very question: asked again when it's next needed.
    _keep(conversations[0], item.sandbox_id, yes,
          {**dict.fromkeys(said.connections if said else (), ""), **now.connections,
           **({f"{_LEVEL}{level}": ""} if level else {})}, request)
    return yes


def may(sandbox_id: str) -> bool:
    """Whether the person has let Row-Bot use it here, asking nobody (for what a result tells the model)."""
    from row_bot.approval_rules import conversations_here

    try:
        said = answer_for(conversations_here(), sandbox_id) if _usable_here() else None
    except Exception:
        return False
    return said is not None and said.allowed


# What the person didn't approve of what a sandbox's chats wait on: {(conversation, sandbox): (their message, what)}.
_TOLD_NO: dict[tuple[str, str], tuple[str, set[str]]] = {}


def _asks(card: Mapping[str, Any]) -> str:
    from row_bot.tools.approval_gate import call_binding

    return call_binding("sandbox_no", card)


def _for_message(sandbox_id: str) -> tuple[tuple[str, str], str] | None:
    """Where a no is kept, and the person's message it holds for; None when that can't be told: they're asked."""
    from row_bot.approval_rules import conversations_here

    try:
        conversations = conversations_here()
        request = _request(conversations) if conversations else ""
    except Exception:
        logger.warning("What the person last wrote couldn't be read; it asks as usual", exc_info=True)
        return None
    return ((conversations[-1], sandbox_id), request) if request else None  # A helper's is its parent's too.


def hold_no(sandbox_id: str, card: Mapping[str, Any]) -> None:
    """The person didn't approve what this card asks: the same request there gets that answer, without a new card,
    until they write again."""
    from row_bot.tools.approval_gate import asks_nobody

    if asks_nobody() or (here := _for_message(sandbox_id)) is None:
        return
    key, request = here
    said = _TOLD_NO.get(key)
    _TOLD_NO[key] = (request, (said[1] if said and said[0] == request else set()) | {_asks(card)})


def told_no(sandbox_id: str, card: Mapping[str, Any]) -> bool:
    """Whether the person already didn't approve exactly this since they last wrote."""
    if not _TOLD_NO or (here := _for_message(sandbox_id)) is None:
        return False
    key, request = here
    said = _TOLD_NO.get(key)
    return said is not None and said[0] == request and _asks(card) in said[1]


_ANSWER = re.compile(r"\s+")


def decision_of(words: str) -> bool | None:
    """Row-Bot's own "approve" or "deny"; None for anything else."""
    said = _ANSWER.sub(" ", str(words or "")).strip(" .!").casefold()
    return True if said in {"approve", "yes", "allow"} else False if said in {"deny", "no", "reject"} else None
