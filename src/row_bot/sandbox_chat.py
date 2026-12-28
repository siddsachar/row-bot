"""Row-Bot talks to one of its sandboxes the way a signed-in window does (SB7, SB5).

The host holds each running sandbox's launch secret: with it the sandbox gives a one-time sign-in, which the
host claims like the window it opens, and then it uses the sandbox's own client API. Nothing is added to the
sandbox for this: its chats, approvals and questions are its own, with every check they have there (origin,
session, revision and nonce). A message goes to one of its chats (a new one unless one is named) and the host
follows the turn until it ends or waits on the person; an approval or question it waits on is answered with the
person's own choice, which the ``sandbox`` tool asks for in the host's chat, or with Row-Bot's once they let it use
that sandbox for them (``sandbox_use``). Both carry the level of the chat they come from: the sandbox's turn runs at
the stricter of that and its own. What a sandbox says is data, never the person's request.
"""
from __future__ import annotations

import http.cookiejar
import json
import logging
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

# One request to the sandbox: (method, path, JSON body or None, headers) -> (status, JSON answer or None);
# SandboxUnreachable when it didn't answer.
Transport = Callable[[str, str, Any, dict[str, str]], tuple[int, Any]]

# How long one send or answer follows the sandbox's turn before handing back "still working".
FOLLOW_SECONDS = 120.0
REPLY_LIMIT = 4000
# Well inside its read lane (two a second): a turn is read every second and a half.
POLL_SECONDS = 1.5
# A full lane (429) is asked again this many times, POLL_SECONDS * 2 apart: its commands refill one a second.
FULL_RETRIES = 3
_SETTLED = {"stopped", "waiting_approval", "completed", "interrupted"}


class SandboxChatError(Exception):
    """Something the person or Row-Bot should hear, in words."""


class SandboxBusy(SandboxChatError):
    """Its lane stayed full after a few tries: nothing was done, and trying again at once won't help."""

    def __init__(self) -> None:
        super().__init__("The sandbox is busy, so that wasn't done. Tell the person rather than retrying.")


class SandboxUnreachable(SandboxChatError):
    """The sandbox didn't answer a request: what was sent may or may not have arrived."""

    def __init__(self) -> None:
        super().__init__("The sandbox didn't answer: is it still running?")


@dataclass(frozen=True)
class Waiting:
    """An approval or question one of the sandbox's chats waits on."""

    approval_id: str
    kind: str  # "approval" or "question"
    title: str
    what: str
    chat: str


@dataclass(frozen=True)
class Exchange:
    """Where a send or answer left the sandbox's chat."""

    chat: str
    reply: str
    waiting: list[Waiting] = field(default_factory=list)
    working: bool = False


class SandboxClient:
    """One signed-in client of one running sandbox."""

    def __init__(self, request: Transport, origin: str, *, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._request, self.origin = request, origin
        self._sleep, self._clock = sleep, clock
        self._session = ""
        self._csrf = ""

    # ── The protocol ──────────────────────────────────────────────────────────

    def handshake(self) -> None:
        status, answer = self._request("POST", "/api/v1/handshake", {"client_build": "row-bot-host"},
                                       {"Origin": self.origin})
        if status != 200 or not isinstance(answer, dict):
            raise SandboxChatError("The sandbox didn't let Row-Bot in: try again in a moment.")
        self._session, self._csrf = str(answer["client_session_id"]), str(answer["csrf_token"])

    def _headers(self) -> dict[str, str]:
        return {"Origin": self.origin, "X-Client-Session": self._session, "X-CSRF-Token": self._csrf}

    def _sent(self, method: str, path: str, body: dict[str, Any] | None,
              headers: dict[str, str]) -> tuple[int, Any]:
        """The request, and while its lane is full for a moment (429, so nothing was done), the same one again a
        little later: a command keeps its idempotency key."""
        status, answer = self._request(method, path, body, headers)
        for _ in range(FULL_RETRIES):
            if status != 429:
                break
            self._sleep(POLL_SECONDS * 2)
            status, answer = self._request(method, path, body, headers)
        return status, answer

    def get(self, path: str) -> Any:
        status, answer = self._sent("GET", path, None, self._headers())
        if status != 200:
            raise _refused(status, answer)
        return answer

    def command(self, path: str, kind: str, payload: dict[str, Any], revision: str = "0") -> Any:
        """One of its commands, as its own window sends it (the command id is its idempotency key)."""
        command_id = str(uuid.uuid4())
        body = {"command_id": command_id, "client_session_id": self._session, "type": kind,
                "expected_revision": revision, "payload": payload}
        status, answer = self._sent("POST", path, body, {**self._headers(), "Idempotency-Key": command_id})
        if status not in {200, 202}:
            raise _refused(status, answer)
        return answer

    def review(self, path: str, body: dict[str, Any]) -> Any:
        """One of its reviews: what a command would change, with the review id that command needs."""
        status, answer = self._sent("POST", path, body, self._headers())
        if status != 200:
            raise _refused(status, answer)
        return answer

    # ── What the tool does ────────────────────────────────────────────────────

    def send(self, text: str, model_ref: str, chat: str = "", *, level: str = "",
             seconds: float = FOLLOW_SECONDS) -> Exchange:
        """*text* to the chat named (else a new one), answered on *model_ref*, at *level* at most (the level of the
        chat that sends it; "" for its own); the turn followed."""
        from row_bot.providers.selection import parse_model_ref

        parsed = parse_model_ref(model_ref)
        if parsed is None:
            raise SandboxChatError("It has no model yet: its chats can't answer until the person signs in inside it.")
        if chat:
            # A new message withdraws what the chat waits on, so it would decide that for the person.
            waits = [item.approval_id for item in self.waiting(chat)]
            if waits:
                raise SandboxChatError(f"It waits on the person ({', '.join(waits)}): use answer first.")
        else:
            chat = str(self.command("/api/v1/conversations/commands", "conversation.create",
                                     {"title": _title(text)}, "0")["conversation_id"])
        revision = str(self.get(f"/api/v1/conversations/{chat}")["revision"])
        try:
            self.command(f"/api/v1/conversations/{chat}/commands", "conversation.submit",
                          {"submission_id": str(uuid.uuid4()), "text": text,
                           "model_selection": {"provider_id": parsed[0], "model_ref": model_ref},
                           "level_limit": level or None}, revision)
        except SandboxUnreachable:
            raise SandboxChatError(f"It may have got the message: send with chat {chat} and no message to check "
                                   "before sending again.") from None
        try:
            return self.follow(chat, seconds=seconds)
        except SandboxChatError:  # Never sent twice: not even by signing in again.
            raise SandboxChatError(f"It got the message, but its reply couldn't be read: send with chat {chat} and "
                                   "no message to read it; don't send the message again.") from None

    def follow(self, chat: str, *, seconds: float = FOLLOW_SECONDS) -> Exchange:
        """The chat once its turn ends or waits on the person, or as it is after *seconds* (still working)."""
        deadline = self._clock() + seconds
        while True:
            page = self.get(f"/api/v1/conversations/{chat}/transcript")
            generation = page.get("generation") if isinstance(page, dict) else None
            settled = generation is None or generation.get("status") in _SETTLED
            if settled or self._clock() >= deadline:
                return Exchange(chat=chat, reply=_reply(page), waiting=self.waiting(chat), working=not settled)
            self._sleep(POLL_SECONDS)

    def waiting(self, chat: str = "") -> list[Waiting]:
        """What its chats wait on: *chat*'s (with its helpers'), or every chat's."""
        page = self.get("/api/v1/monitor/approvals")
        found = []
        for item in page.get("items") or []:
            where = str(item.get("parent_conversation_id") or item.get("conversation_id") or "")
            if not chat or chat in {item.get("conversation_id"), item.get("parent_conversation_id")}:
                found.append(Waiting(str(item["id"]), str(item.get("kind") or "approval"),
                                     str(item.get("title") or ""), str(item.get("what") or ""), where))
        return found

    def busy(self) -> bool:
        """It's in the middle of something stopping it would break: a chat answering or waiting on the person
        (an approval or question), or a workflow running."""
        if self.waiting():
            return True
        chats = self.get("/api/v1/conversations?limit=200").get("items") or []
        if any(chat.get("generation_state") or chat.get("activity_state") in {"active", "attention"}
               for chat in chats):
            return True
        return any(task.get("active_run") for task in self.get("/api/v1/tasks?limit=100").get("items") or [])

    def standing(self) -> dict[str, Any]:
        """What it is connected to and waits on now (``sandbox_use.standing_here``)."""
        return self.get("/api/v1/sandbox-standing")

    def approval(self, approval_id: str) -> dict[str, Any]:
        """All that it asks, as its Review shows it (ApprovalView): every word, and what its files would change."""
        return self.get(f"/api/v1/approvals/{approval_id}?whole=true")

    def resolve(self, approval_id: str, view: dict[str, Any], *, approve: bool,
                answers: list[dict[str, Any]] | None = None, level: str = "") -> None:
        """The answer to what it waits on; its turn goes on at *level* at most, as in ``send``."""
        payload: dict[str, Any] = {"decision": "approve" if approve else "reject", "nonce": view["nonce"],
                                   "scope": "once", "level_limit": level or None}
        if answers is not None:
            payload["answers"] = answers
        self.command(f"/api/v1/approvals/{approval_id}/commands", "approval.resolve", payload, str(view["revision"]))


SKILL_IMPORT_REFUSED = (
    "The sandbox refused that skill's SKILL.md. It needs YAML front matter with a name (2 to 64 lowercase letters, "
    "numbers, hyphens or underscores, starting with a letter) and instructions after it, and a skill that lists "
    "tools can't be brought in."
)


class NoSuchChat(SandboxChatError):
    """The chat (or approval) isn't in the sandbox any more: a reset clears its chats."""


class NoLongerWaiting(SandboxChatError):
    """What the person answered isn't waiting any more: answered in the sandbox itself, or out of time."""

    def __init__(self) -> None:
        super().__init__("The sandbox doesn't wait on that any more.")


def _refused(status: int, answer: Any) -> SandboxChatError:
    code = str(answer.get("code") or "") if isinstance(answer, dict) else ""
    if status == 429:
        return SandboxBusy()
    if status == 404 or code == "not_found":
        return NoSuchChat("The sandbox has no such chat or approval (any more).")
    if code == "generation_active":
        return SandboxChatError("That chat is still answering: send with this chat and no message to read its "
                                "reply; don't send the message again.")
    if code in {"approval_expired", "approval_already_resolved"}:
        return NoLongerWaiting()
    if code in {"revision_conflict", "approval_not_pending"}:
        return SandboxChatError("That changed in the sandbox meanwhile: send with its chat and no message to see "
                                "what it waits on now.")
    if code == "invalid_skill_import":  # what skill_commands' import checks (5.4.1 real-user test R4)
        return SandboxChatError(SKILL_IMPORT_REFUSED)
    return _Unauthorized() if status in {401, 403} else SandboxChatError(
        f"The sandbox refused that ({code or status}).")


class _Unauthorized(SandboxChatError):
    def __init__(self) -> None:
        super().__init__("The sandbox signed Row-Bot out: try again.")


def _title(text: str) -> str:
    words = " ".join(text.split())
    return (words[:60].rsplit(" ", 1)[0] + "…") if len(words) > 60 else (words or "From Row-Bot")


def _reply(page: Any) -> str:
    """The sandbox's words since the last message sent to it."""
    rows = page.get("rows") if isinstance(page, dict) else None
    if not isinstance(rows, list):
        return ""
    last_user = max((index for index, row in enumerate(rows) if row.get("role") == "user"), default=-1)
    parts = [str(block.get("text") or "") for row in rows[last_user + 1:] if row.get("role") == "assistant"
             for block in row.get("blocks") or [] if block.get("type") in {"text", "markdown"}]
    text = "\n\n".join(part.strip() for part in parts if part.strip())
    return text if len(text) <= REPLY_LIMIT else text[:REPLY_LIMIT].rstrip() + " …"


# ── One client per running sandbox ────────────────────────────────────────────

_CLIENTS: dict[str, tuple[str, SandboxClient]] = {}
_CLIENTS_LOCK = threading.Lock()


def _http(origin: str) -> Transport:
    """Requests to the sandbox on this computer, with its own cookies, never through a proxy."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                         urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(method: str, path: str, body: Any, headers: dict[str, str]) -> tuple[int, Any]:
        data = None if body is None else json.dumps(body).encode("utf-8")
        sent = urllib.request.Request(origin + path, data=data, method=method, headers={
            **headers, "Accept": "application/json", **({"Content-Type": "application/json"} if data else {})})
        try:
            with opener.open(sent, timeout=15) as response:
                status, raw = response.status, response.read(4_000_000)
        except urllib.error.HTTPError as error:
            status, raw = error.code, error.read(65536)
        except (OSError, urllib.error.URLError):
            raise SandboxUnreachable() from None
        try:
            return status, json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            return status, None

    return request


def client(sandbox_id: str, *, transport: Callable[[str], Transport] = _http) -> SandboxClient:
    """A signed-in client of the running sandbox, made once per run of it (a restart signs in again)."""
    from row_bot import sandboxes

    secret = sandboxes.running_secret(sandbox_id)
    with _CLIENTS_LOCK:
        kept = _CLIENTS.get(sandbox_id)
        if kept is not None and kept[0] == secret:
            return kept[1]
        _CLIENTS.pop(sandbox_id, None)  # A stopped or restarted sandbox's session is no use.
    item, invitation = sandboxes.sign_in_token(sandbox_id)
    origin = item.url.split("/app-v2", 1)[0]
    request = transport(origin)
    status, answer = request("POST", "/api/access/invitations/claim",
                             {"invitation": invitation, "display_name": "Row-Bot on this computer"},
                             {"Origin": origin})
    if status != 200 or not (isinstance(answer, dict) and answer.get("authenticated")):
        raise SandboxChatError("The sandbox didn't let Row-Bot in: try again in a moment.")
    made = SandboxClient(request, origin)
    made.handshake()
    with _CLIENTS_LOCK:
        _CLIENTS[sandbox_id] = (secret, made)
    return made


def forget(sandbox_id: str) -> None:
    with _CLIENTS_LOCK:
        _CLIENTS.pop(sandbox_id, None)


def signed_in(sandbox_id: str, act: Callable[[SandboxClient], Any]) -> Any:
    """*act* with the sandbox's client; signed in again once if the sandbox signed Row-Bot out."""
    try:
        return act(client(sandbox_id))
    except _Unauthorized:
        forget(sandbox_id)
        return act(client(sandbox_id))


def busy(sandbox_id: str) -> bool:
    """The running sandbox is in the middle of something a restart would break (``SandboxClient.busy``). One that
    doesn't answer counts as busy, so the person is asked first."""
    try:
        return bool(signed_in(sandbox_id, lambda made: made.busy()))
    except (SandboxChatError, ValueError):  # ValueError: sandboxes.SandboxError, it gave no sign-in.
        return True
