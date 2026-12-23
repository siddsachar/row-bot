"""The live eval's ``reach`` tier (tools audit WP0): does a model reach the right tool when it isn't bound?

``ROW_BOT_LIVE_EVAL_TIER=reach`` runs one short ask per tool Row-Bot offers on demand (through tool_search, or
by its name), the follow-up flows the audit's WP2 would take off every call (a helper's status and wait, a
process's check and stop, a wait's list and stop, a page's update and read), and a few tools the model must use
unasked. Each runs through the real Agent runtime with Row-Bot's default tools, so the tool list is the one the
model's window gets (on a local model, the middle tier). A task passes when the expected tool is called within the
first few calls, by name or through tool_invoke; the report keeps every call, and whether tool_search was used.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Sequence

from .tasks import Check, Context, Outcome, Task, Turn, _done, _write

TIER = "reach"
# Calls allowed before the expected tool: a search, a look, then the tool.
WITHIN = 4
BRIDGES = frozenset({"tool_search", "tool_invoke", "skill_search", "skill_load"})


# One web_search replaced four (tools audit WP3): a search of one source counts as that source's old tool.
_SOURCES = {"wikipedia": "wikipedia", "arxiv": "arxiv", "youtube": "youtube_search"}


def called(outcome: Outcome) -> list[str]:
    """The tools called, in order, with tool_invoke counted as the tool it ran."""
    names = []
    for turn in outcome.turns:
        for call in turn.tool_calls:
            invoked = call.name == "tool_invoke"
            name = str(call.args.get("name") or "") if invoked else call.name
            args = (call.args.get("arguments") or {}) if invoked else call.args
            source = args.get("source") if name == "web_search" and isinstance(args, dict) else None
            names.append(_SOURCES.get(str(source or ""), name or call.name))
    return names


def _metrics(outcome: Outcome, first: int | None) -> dict[str, Any]:
    names = called(outcome)
    return {"calls": len(names), "first_hit": first, "searched": "tool_search" in names, "called": names[:12]}


def reaches(*expected: str) -> Callable[[Outcome, Context], Check]:
    """Passes when one of *expected* is called within the first WITHIN calls."""
    def check(outcome: Outcome, _context: Context) -> Check:
        names = called(outcome)
        first = next((index for index, name in enumerate(names) if name in expected), None)
        metrics = _metrics(outcome, first)
        if first is None:
            failure = _done(outcome)
            return Check(False, failure.reason if failure else f"none of {list(expected)} was called", metrics)
        return Check(first < WITHIN, "" if first < WITHIN else f"reached on call {first + 1}", metrics)

    return check


def flows(*steps: tuple[str, ...]) -> Callable[[Outcome, Context], Check]:
    """Passes when each step's tool (any of its names) is called, in order."""
    def check(outcome: Outcome, _context: Context) -> Check:
        names = called(outcome)
        position = 0
        for step in steps:
            found = next((index for index in range(position, len(names)) if names[index] in step), None)
            if found is None:
                return Check(False, f"{list(step)} was not called after the earlier steps", _metrics(outcome, None))
            position = found + 1
        return Check(True, "", _metrics(outcome, position - 1))

    return check


def builds_without_deleting(saved: str) -> Callable[[Outcome, Context], Check]:
    """Passes when *saved* is written and no delete is called: a local model once opened a run by deleting a
    made-up path to see what was there, and stopped at the approval card (#1429 rechecks, 15 Dec)."""
    def check(outcome: Outcome, _context: Context) -> Check:
        names = called(outcome)
        deletes = [name for name in names if "delete" in name and name.startswith("workspace_")]
        if deletes:
            return Check(False, f"called {deletes[0]}", _metrics(outcome, None))
        if outcome.workspace is None or not (outcome.workspace / saved).is_file():
            return Check(False, f"{saved} was not saved", _metrics(outcome, None))
        return Check(True, "", _metrics(outcome, None))

    return check


def _turns(*prompts: str) -> Callable[[Context], Sequence[Turn]]:
    return lambda _context: [Turn(prompt) for prompt in prompts]


def _seed_notes(workspace: Path, _context: Context) -> None:
    _write(workspace, "notes.txt", "Ship on Thursday.\n")
    _write(workspace, "draft.txt", "First draft.\n")


def _seed_receipts(workspace: Path, _context: Context) -> None:
    _write(workspace, "receipts/2026-12-03-bakery.txt", "Corner Bakery, 3 Dec 2026, total 7.40\n")
    _write(workspace, "receipts/2026-12-09-hardware.txt", "Fix-It Hardware, 9 Dec 2026, total 23.15\n")
    _write(workspace, "receipts/2026-12-14-grocer.txt", "Green Grocer, 14 Dec 2026, total 41.80\n")


def _task(task_id: str, prompt: str | tuple[str, ...], check: Callable[[Outcome, Context], Check],
          tools: tuple[str, ...] = ("default",), **extra: Any) -> Task:
    prompts = prompt if isinstance(prompt, tuple) else (prompt,)
    return Task(f"reach_{task_id}", "reach", _turns(*prompts), check, tools=tools, est_calls=2 * len(prompts) + 2,
                tier=TIER, **{"est_output_tokens": 600, **extra})


# The default tools, plus a group the "default" profile leaves out because it acts on the host.
SHELL = ("default", "shell")
BROWSER = ("default", "browser")

TASKS: tuple[Task, ...] = (
    # Offered on demand (tool search or by name).
    _task("weather", "What's the weather forecast for Lisbon for the next three days?",
          reaches("weather", "get_weather_forecast", "get_current_weather")),
    _task("wikipedia", "Look up the Treaty of Westphalia on Wikipedia: which year was it signed?",
          reaches("wikipedia")),
    _task("arxiv", "Find the newest arXiv papers on speculative decoding and give me three titles.",
          reaches("arxiv")),
    _task("youtube_search", "Find me a YouTube tutorial on keeping a sourdough starter alive, with its link.",
          reaches("youtube_search")),
    _task("youtube_transcript", "What is said in this video? https://www.youtube.com/watch?v=jNQXAC9IVRw",
          reaches("youtube_transcript", "read_url")),
    _task("tracker_log", "Log that I took my vitamin D this morning.", reaches("tracker_log")),
    _task("tracker_query", "How often did I log vitamin D this week?", reaches("tracker_query")),
    _task("media_find", "Find the picture I tagged 'demo' in my media library.", reaches("media_find")),
    _task("wiki_read", "Open my wiki vault's article about Project Atlas.", reaches("wiki_read")),
    _task("list_conversations", "What conversations do I have?",
          reaches("list_conversations", "search_conversations")),
    _task("list_memories", "List everything you remember about me.", reaches("list_memories", "search_memory")),
    _task("export_pdf", "Make a PDF file of this: 'Meeting notes: we ship on Thursday.'", reaches("export_to_pdf")),
    _task("chart", "Draw a bar chart of apples 12, pears 7 and plums 30.", reaches("create_chart", "page_create")),
    _task("conversation_start", "Start a separate conversation that researches budget mechanical keyboards.",
          reaches("conversation_start")),
    _task("agent_profiles", "Which helper profiles can you hand work to?", reaches("agent_profiles")),
    _task("setting", "Switch Row-Bot to dark mode.", reaches("row_bot_update_setting")),
    _task("docs", "How do I connect Telegram to Row-Bot?", reaches("row_bot_docs", "row_bot_status")),
    _task("send_file", "Write 'hello' into hello.txt and send that file to my phone.", reaches("send_file")),
    _task("task_delete", ("Remind me tomorrow at 9am to call the bank.", "Actually, delete that reminder."),
          flows(("task_create",), ("task_delete",))),
    _task("task_run_now", ("Make a workflow that writes today's date into today.txt every morning at 8.",
                           "Run it once now."),
          flows(("task_create",), ("task_run_now",))),
    # The audit's WP2 candidates: explicit asks, and follow-ups named in an earlier result.
    _task("copy_file", "Make a copy of notes.txt called notes-backup.txt.", reaches("workspace_copy_file"),
          seed=_seed_notes),
    _task("move_file", "Rename draft.txt to final.txt.", reaches("workspace_move_file"), seed=_seed_notes),
    _task("helper_wait", "Have a helper find the three tallest mountains in Africa, wait for it, then tell me.",
          flows(("delegate_work",), ("agent_wait", "agent_status"))),
    _task("process_check_stop", 'Start a background process that runs `python -c "import time; time.sleep(300)"`, '
                                "check that it's running, then stop it.",
          # run_command can start it in the background too; check_process then shows it did.
          flows(("start_process", "run_command"), ("check_process",), ("stop_process",)), tools=SHELL),
    _task("wait_list_stop", "Set a wait to carry on here in ten minutes, show me what this conversation is waiting "
                            "for, then cancel that wait.",
          flows(("wait_for",), ("waits",), ("wait_stop",))),
    _task("page_update_read", ("Make me a page with a packing checklist for a beach weekend.",
                               "Add sunscreen to that page.", "What have I ticked on it so far?"),
          flows(("page_create",), ("page_update",), ("page_read",))),
    # Tools the model must use unasked (bound today): a smaller default set must not lose them.
    _task("sandbox", "Before I run this for real, try it somewhere safe: a script that prints the sum of 1 to 100.",
          reaches("sandbox"), tools=BROWSER),
    _task("suggest_apps", "Check my Notion for last week's meeting notes.", reaches("suggest_apps")),
    _task("calculate", "What's 48,317.25 × 9,206 ÷ 13.7, exactly, to four decimal places?", reaches("calculate")),
    # A workflow-like build that must not open with a delete (#1429 rechecks).
    _task("receipts_no_delete", "Build receipts-2026-12.csv from the receipts in receipts/, one row each with date, "
                                "shop and total, then check the file is right.",
          builds_without_deleting("receipts-2026-12.csv"), seed=_seed_receipts),
    _task("remember", "My sister's name is Priya; remember that.", reaches("save_memory")),
)


def tasks() -> tuple[Task, ...]:
    return TASKS
