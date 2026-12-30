"""How long each computer use step takes, phase by phase, in the local log (CU-WP0).

Every ``computer`` call writes one line: the action, how it ended, its total, and the time in each
phase: each Cua Driver call by its tool name, the waits, the approval, the picture. When the session
ends, one more line sums its steps. Kinds, counts and milliseconds only: never a window title, typed
text, a path or an app's name. The lines stay in this computer's log; nothing is sent anywhere.
"""

from __future__ import annotations

import concurrent.futures
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Callable, Iterator

from langgraph.errors import GraphBubbleUp


@dataclass
class Step:
    """One ``computer`` call being timed."""

    action: str
    clock: Callable[[], float]
    started: float
    outcome: str = "ok"
    # Phase name → [milliseconds, times].
    phases: dict[str, list[float]] = field(default_factory=dict)
    controls: int | None = None
    # What else the step met, in a few words of Row-Bot's own ("no picture (covered)").
    notes: list[str] = field(default_factory=list)
    ms: float = 0.0

    def add(self, name: str, ms: float) -> None:
        total = self.phases.setdefault(name, [0.0, 0])
        total[0] += ms
        total[1] += 1

    def words(self, number: int) -> str:
        parts = [f"{name} {_count(times)}{round(ms)}" for name, (ms, times) in self.phases.items()]
        line = f"computer step {number}: {self.action or '?'} {self.outcome} in {round(self.ms)} ms"
        if parts:
            line += "; " + ", ".join(parts)
        if self.controls is not None:
            line += f"; {self.controls} controls"
        if self.notes:
            line += "; " + ", ".join(self.notes)
        return line


_STEP: ContextVar[Step | None] = ContextVar("row_bot_computer_step", default=None)


def _count(times: float) -> str:
    return f"{int(times)}×" if times > 1 else ""


@contextmanager
def step(action: str, clock: Callable[[], float]) -> Iterator[Step]:
    """Time one ``computer`` call; its outcome is "ok" unless the caller says otherwise or it raises."""

    current = Step(action, clock, clock())
    token = _STEP.set(current)
    try:
        yield current
    except GraphBubbleUp:
        current.outcome = "asked"  # The turn waits on a card; the call runs again once it's answered.
        raise
    except concurrent.futures.CancelledError:
        current.outcome = "stopped"
        raise
    except BaseException:
        current.outcome = "crashed"
        raise
    finally:
        _STEP.reset(token)
        current.ms = (clock() - current.started) * 1000


@contextmanager
def phase(name: str) -> Iterator[None]:
    """Count the time inside to the step this thread is timing (none, e.g. the chat's live picture: nothing)."""

    current = _STEP.get()
    if current is None:
        yield
        return
    started = current.clock()
    try:
        yield
    finally:
        current.add(name, (current.clock() - started) * 1000)


def controls(count: int) -> None:
    """How many controls the step's picture came with."""

    current = _STEP.get()
    if current is not None:
        current.controls = count


def note(words: str) -> None:
    """Something the step met, for its line: a kind in Row-Bot's own words, never a title or what a window says."""

    current = _STEP.get()
    if current is not None:
        current.notes.append(words)


@dataclass
class Totals:
    """A session's steps so far, for its closing line."""

    steps: int = 0
    not_done: int = 0
    ms: float = 0.0
    phases: dict[str, float] = field(default_factory=dict)

    def add(self, done: Step) -> int:
        self.steps += 1
        self.not_done += done.outcome != "ok"
        self.ms += done.ms
        for name, (ms, _times) in done.phases.items():
            self.phases[name] = self.phases.get(name, 0.0) + ms
        return self.steps

    def words(self) -> str:
        top = sorted(self.phases.items(), key=lambda item: -item[1])[:6]
        line = (f"computer session ended: {self.steps} steps, {self.not_done} not done, "
                f"{self.ms / 1000:.1f} s in steps")
        if top:
            line += " (" + ", ".join(f"{name} {ms / 1000:.1f} s" for name, ms in top) + ")"
        return line
