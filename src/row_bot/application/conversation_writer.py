"""Share Developer's durable checkout writer lock with ordinary chat runs."""

from __future__ import annotations

import time
from contextlib import contextmanager
from threading import Event, Lock
from typing import Callable, Iterator

# The turns that may work in a code folder, by run id: each takes its folder the first time it uses it.
_TURNS: dict[str, "_FolderTurn"] = {}


class _FolderTurn:
    """One turn's claim on its code folder. It takes the folder's single-writer lock when a tool first reads or
    changes something there, and keeps it to its end: what it read stays as it was. A turn that never uses its folder
    holds nobody up."""

    def __init__(self, conversation_id: str, workspace_id: str, run_id: str, stop_event: Event,
                 on_status: Callable[[str, str], None] | None, patience: float | None) -> None:
        self.conversation_id, self.workspace_id, self.run_id = conversation_id, workspace_id, run_id
        self.key = f"developer:{workspace_id}"
        self.waiting = False
        self._stop, self._on_status, self._patience = stop_event, on_status, patience
        self._lock, self._held, self._over = Lock(), False, False

    def say(self, status: str) -> None:
        if self._on_status:
            self._on_status(status, self.run_id)

    def _taken(self) -> bool:
        from row_bot import agent_runs

        return agent_runs.acquire_agent_write_lock(
            self.key, self.run_id, thread_id=self.conversation_id, workspace_id=self.workspace_id,
            metadata_json={"runtime_surface": "normal_chat"})

    def take(self) -> bool:
        """Hold the folder, after whoever works in it now; False when a turn that can't wait long gave up."""
        from row_bot import agent_runs

        with self._lock:  # Two tools of one turn can come at once.
            if self._held:
                return not self._over
            until = None if self._patience is None else time.monotonic() + self._patience
            try:
                while not self._over and not self._taken():
                    if self._stop.is_set():
                        raise RuntimeError("checkout_writer_cancelled")
                    if until is not None and time.monotonic() > until:
                        return False
                    if not self.waiting:
                        self._wait(True)
                        agent_runs.update_agent_status(self.run_id, "queued", "Waiting for the code folder")
                        self.say("queued")
                    self._stop.wait(0.1)
                self._held = not self._over
            finally:
                if self.waiting:
                    self._wait(False)
                    agent_runs.update_agent_status(self.run_id, "running", "")
                    self.say("running")
            return self._held

    def _wait(self, waiting: bool) -> None:
        """The lists that show this chat say what it waits for."""
        from row_bot.application.live_updates import publish

        self.waiting = waiting
        publish("conversations")
        publish("links")

    def let_go(self) -> None:
        """The turn is over: a tool of it that still waits gives up, and the folder is free."""
        from row_bot import agent_runs

        self._over = True
        with self._lock:
            if self._held:
                agent_runs.release_agent_write_lock(run_id=self.run_id)


@contextmanager
def writer_run(conversation_id: str, workspace_id: str, execution_id: str,
               stop_event: Event, on_status: Callable[[str, str], None] | None = None,
               final_status: Callable[[], str] | None = None, *, patience: float | None = None) -> Iterator[str]:
    """A turn that may work in a code folder. It is the folder's only writer from the first time it uses it until it
    ends; before that it waits for the one who works there, no longer than *patience* seconds when given."""
    from row_bot import agent_runs

    run_id = f"chat-{execution_id}"
    agent_runs.create_agent_run(
        run_id=run_id, kind="workflow", status="queued", thread_id=conversation_id,
        workspace_id=workspace_id, workspace_mode="single_writer",
        write_lock_key=f"developer:{workspace_id}", display_name="Conversation coding run",
    )
    turn = _TURNS[run_id] = _FolderTurn(conversation_id, workspace_id, run_id, stop_event, on_status, patience)
    try:
        agent_runs.start_agent_run(run_id)
        turn.say("running")
        yield run_id
        turn.let_go()
        outcome = final_status() if final_status else "completed"
        if outcome == "interrupted":
            outcome = "failed"
        if outcome not in {"completed", "failed", "stopped", "waiting_approval"}:
            outcome = "failed"
        agent_runs.finish_agent_run(run_id, outcome)
        turn.say(outcome)
    except BaseException:
        turn.let_go()
        ended = "stopped" if stop_event.is_set() else "failed"
        agent_runs.finish_agent_run(run_id, ended)
        turn.say(ended)
        raise
    finally:
        _TURNS.pop(run_id, None)


def hold_folder(run_id: str) -> bool:
    """Take this turn's code folder now, as its first tool there does."""
    turn = _TURNS.get(run_id)
    return bool(turn and turn.take())


def works_with_folder(conversation_id: str, workspace_id: str) -> bool:
    """Whether a turn of this conversation goes on now that has, or may yet take, this code folder."""
    return any(turn.conversation_id == conversation_id and turn.workspace_id == workspace_id
               for turn in list(_TURNS.values()))


def waiting_for_folder() -> set[str]:
    """The conversations whose turn waits for a code folder another one works in."""
    return {turn.conversation_id for turn in list(_TURNS.values()) if turn.waiting}


def require_execution_writer(workspace_id: str, *, write: bool = True) -> None:
    """Validate captured targets, take the folder for a chat's turn that first uses it, and require an owned lease for
    run mutations."""
    from row_bot.conversation_resources import current_execution_context

    context = current_execution_context()
    if context is not None:
        binding = context.resolve("workspace")
        if binding is None or binding.resource_id != workspace_id:
            raise ValueError("resource_binding_revoked")
    from row_bot.agent import get_active_runtime_context
    from row_bot.agent_runs import get_agent_write_lock

    runtime = get_active_runtime_context()
    run_id = str(runtime.get("agent_run_id") or "")
    turn = _TURNS.get(run_id)
    if turn and turn.workspace_id == workspace_id:
        turn.take()
    if not write:
        return
    if not run_id and not runtime.get("platform_command_id"):
        return  # Existing direct Developer Studio and legacy sessions keep their owner.
    lease = get_agent_write_lock(f"developer:{workspace_id}")
    if not run_id or not lease or lease.get("run_id") != run_id:
        raise ValueError("checkout_writer_unavailable")


def writer_status(conversation_id: str) -> str:
    """Return the latest chat writer state for snapshot recovery."""
    from row_bot import agent_runs

    agent_runs.ensure_agent_run_schema()
    connection = agent_runs._get_conn()
    try:
        row = connection.execute(
            "SELECT status FROM agent_runs WHERE thread_id=? AND id LIKE 'chat-%' "
            "ORDER BY created_at DESC LIMIT 1", (conversation_id,),
        ).fetchone()
        return str(row[0]) if row else ""
    finally:
        connection.close()
