"""Every byte a test's data folder keeps, to prove that a secret isn't in it."""

from __future__ import annotations

from pathlib import Path

from tests.helpers.turn_workers import join_turn_workers, settle_activity_log


def read_every_file(folder: Path, *, turn_running: bool = False) -> dict[Path, bytes]:
    """Each file in *folder* and what it holds, once the test's turns have ended.

    A turn's worker goes on after its answer is back: it writes, and it locks its chat's file in
    ``.checkpoint-locks``, which Windows then refuses to read. So this waits for the workers and for the activity
    log. A file that can't be read fails the test: one left out could be the one with the secret. Only SQLite's
    ``-shm`` files are left out: they index the ``-wal`` beside them, which is read, and hold no text.

    *turn_running* is for a test that holds a turn open while it looks.
    """
    if not turn_running:
        left = join_turn_workers(set(), 10)
        assert not left, f"still running, so files may change: {left}"
    assert settle_activity_log(), "the activity log is still being written"
    return {path: path.read_bytes() for path in sorted(folder.rglob("*"))
            if path.is_file() and not path.name.endswith("-shm")}
