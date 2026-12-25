"""A module's clock, stopped: everything it dates is made in the same second."""

from __future__ import annotations

from datetime import datetime
from types import ModuleType


def stop_clock(monkeypatch, module: ModuleType) -> None:
    """Make ``datetime.now()`` in *module* say the same moment every time."""

    class Stopped(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 1, 9, 0, tzinfo=tz)

    monkeypatch.setattr(module, "datetime", Stopped)
