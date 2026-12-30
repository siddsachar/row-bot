"""A test that never ends names itself, instead of using up its CI job in silence.

A pytest plugin that ``scripts/run_test_matrix.py`` loads (``-p tests.helpers.hung_tests``). A test still
running after ``hung_test_seconds`` is failed where it stands, with every thread's stack in the log, and the run
goes on. That needs a signal, so Windows has only the second step, which also catches a test that will not be
interrupted: pytest's own ``faulthandler_timeout`` ends the worker, and pytest-xdist says which test it was running.
"""

from __future__ import annotations

import faulthandler
import os
import signal
import sys
import threading
from collections.abc import Generator
from typing import Any, TextIO

import pytest

_LOG = pytest.StashKey[TextIO]()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addini("hung_test_seconds", "Fail a test still running after this many seconds (0: never).", default="0")


def pytest_configure(config: pytest.Config) -> None:
    # Kept from before pytest captures a test's output: that would hold the stacks back.
    config.stash[_LOG] = os.fdopen(os.dup(sys.__stderr__.fileno()), "w", encoding="utf-8")


def pytest_unconfigure(config: pytest.Config) -> None:
    if _LOG in config.stash:
        config.stash[_LOG].close()
        del config.stash[_LOG]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item: pytest.Item) -> Generator[None, Any, Any]:
    seconds = float(item.config.getini("hung_test_seconds"))
    if not seconds or not hasattr(signal, "setitimer") or threading.current_thread() is not threading.main_thread():
        return (yield)

    def hung(_signal: int, _frame: Any) -> None:
        log = item.config.stash[_LOG]
        log.write(f"\n\nHung test: {item.nodeid} is still running after {seconds:g} seconds. Its threads:\n")
        log.flush()
        faulthandler.dump_traceback(file=log, all_threads=True)
        pytest.fail(f"Still running after {seconds:g} seconds. Every thread's stack is in the log, under \"Hung test\".")

    before = signal.signal(signal.SIGALRM, hung)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        return (yield)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
