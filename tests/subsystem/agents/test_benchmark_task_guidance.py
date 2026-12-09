"""L1-7: a task from a published benchmark, course, exam or test set is solved, its answers never looked up.

Scored harnesses fail a trial that reads the task's hidden tests or reference solution, even when it passes. Docs,
library sources and the tests already in the workspace stay as they are. Every agent surface gets the line: the full
prompt, and the small-context one that headless runs and local models get.
"""

from __future__ import annotations

import pytest

from row_bot import prompts

pytestmark = pytest.mark.subsystem

_LINE = ("- A task taken from a published benchmark, course, exam or test set is yours to solve: don't look up its "
         "hidden tests, reference solution or the upstream fix it came from. Docs, library sources and the tests "
         "already in your workspace are fine.")


@pytest.mark.parametrize("small_context", [False, True])
def test_every_agent_prompt_solves_a_benchmark_task_rather_than_looking_up_its_answers(small_context):
    prompt = " ".join(prompts.get_agent_system_prompt(small_context=small_context).split())

    assert _LINE in prompt
    # Lookups in general are still asked for.
    assert "ALWAYS use your tools to look up information before answering factual questions." in prompt
