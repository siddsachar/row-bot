"""The everyday computer-use suite (5.6 program S1): fixtures, the live runner, its report, and app shapes.

    uv run python scripts/computer_use_suite.py tasks
    uv run python scripts/computer_use_suite.py fixtures --suite D:/RowBotScratch/cu-suite/folder
    uv run python scripts/computer_use_suite.py prepare --build <checkout> --data-dir <scratch>
    uv run python scripts/computer_use_suite.py run --build <checkout> --data-dir <scratch> --model ollama:qwen3.8:27b \
        --suite <folder> --out <results> --have office,outlook,teams,web,uac,wifi --tasks T1-T28
        (add browser to --have only on a machine whose browser is a scratch one: never the person's own)
    uv run python scripts/computer_use_suite.py report <results>
    uv run python scripts/computer_use_suite.py record --data-dir <scratch> --suite <folder> --review <folder>

``run`` and ``record`` drive the real desktop: only with the owner at the screen, never on the owner's own
Row-Bot profile (refused). ``--build`` is any checkout with its own .venv, so a work package can be measured on
its branch, or the release on a worktree at its commit. Results keep timings and verdicts only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.e2e.computer_use_suite import fixtures, runner, tasks  # noqa: E402

DEFAULT_SUITE = Path("D:/RowBotScratch/cu-suite/folder") if sys.platform == "win32" else Path("/tmp/cu-suite/folder")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("tasks", help="List the tasks and their budgets")

    made = commands.add_parser("fixtures", help="Build the suite folder")
    made.add_argument("--suite", type=Path, default=DEFAULT_SUITE)

    prep = commands.add_parser("prepare", help="Ready a scratch data folder on a build (installs its Cua pin)")
    prep.add_argument("--build", type=Path, required=True)
    prep.add_argument("--data-dir", type=Path, required=True)
    prep.add_argument("--tools", choices=("computer", "default"), default="computer",
                      help="computer: only computer use on (default); default: the build's defaults plus it")
    prep.add_argument("--no-install", action="store_true", help="Only report readiness")

    go = commands.add_parser("run", help="Run tasks live and time them (the owner at the screen)")
    go.add_argument("--build", type=Path, required=True)
    go.add_argument("--data-dir", type=Path, required=True)
    go.add_argument("--model", default="")
    go.add_argument("--reasoning-effort", default="")
    go.add_argument("--base-url", default="", help="A custom endpoint for --model (llama.cpp, a dry run's dummy)")
    go.add_argument("--suite", type=Path, default=DEFAULT_SUITE)
    go.add_argument("--out", type=Path, required=True)
    go.add_argument("--tasks", default="all", help="T1,T4-T6 or all")
    go.add_argument("--runs", type=int, default=1)
    go.add_argument("--have", default="web,uac", help="What this computer has: office,outlook,teams,whatsapp,"
                                                      "chrome,web,uac,wifi,browser. browser: the browser here is "
                                                      "a scratch one, not the person's own; without it the "
                                                      "browser tasks are skipped and no task may open a browser")
    go.add_argument("--browser-exe", type=Path, default=None,
                    help="A scratch browser (Playwright's own Chromium) the runner starts for each browser task, "
                         "never the person's own; implies browser in --have")
    go.add_argument("--browser-profile", type=Path, default=None,
                    help="The scratch browser's own profile folder: new and empty, never signed in")
    go.add_argument("--browser-name", default="Chromium", help="The scratch browser's name, as its windows say it")
    go.add_argument("--whatsapp-last", default="", help="T15: the words of the Suite test chat's last message")
    go.add_argument("--port", type=int, default=8231)
    owner = go.add_mutually_exclusive_group(required=True)
    owner.add_argument("--yes-owner-at-screen", action="store_true",
                       help="The owner is at the screen and agreed to this run")
    owner.add_argument("--dry-run", action="store_true",
                       help="Check the plumbing with the repo's dummy endpoint, which never calls a tool: nothing "
                            "on the desktop is touched")

    report = commands.add_parser("report", help="Rewrite a results folder's table")
    report.add_argument("out", type=Path)

    record = commands.add_parser("record", help="Record the suite apps' shapes (the owner at the screen)")
    record.add_argument("--data-dir", type=Path, required=True)
    record.add_argument("--suite", type=Path, default=DEFAULT_SUITE)
    record.add_argument("--review", type=Path, required=True, help="Where the review files go (outside the repo)")
    record.add_argument("--apps", default="all")
    record.add_argument("--out", type=Path, default=None)
    record.add_argument("--yes-owner-at-screen", action="store_true", required=True)

    promote = commands.add_parser("promote", help="After reviewing: put back replaced labels now in the allowlist")
    promote.add_argument("--review", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "tasks":
        for task in tasks.TASKS:
            print(f"{task.id:4} {task.family:18} person {task.person_steps:>2}  frontier {task.frontier.calls}/"
                  f"{task.frontier.seconds}s  local {task.local.calls}/{task.local.seconds}s  needs "
                  f"{','.join(sorted(task.needs)) or '-'}")
        return 0
    if args.command == "fixtures":
        fixtures.build(args.suite)
        print(f"built {args.suite}")
        return 0
    if args.command == "prepare":
        print(json.dumps(runner.prepare(runner.Build.at(args.build), args.data_dir, tools=args.tools,
                                        install=not args.no_install)))
        return 0
    if args.command == "run":
        if args.dry_run:
            return _dry_run(args)
        if not args.model:
            raise SystemExit("--model is required")
        have = {part.strip() for part in args.have.split(",") if part.strip()}
        if args.browser_exe is not None:
            if args.browser_profile is None:
                raise SystemExit("--browser-exe needs --browser-profile, a new folder of its own")
            have.add("browser")
        plan = runner.Plan(build=runner.Build.at(args.build), data_dir=args.data_dir, suite=args.suite.resolve(),
                           out=args.out.resolve(), model=args.model, reasoning_effort=args.reasoning_effort,
                           base_url=args.base_url,
                           runs=args.runs, have=have, port=args.port, whatsapp_last=args.whatsapp_last,
                           browser=(args.browser_name if args.browser_exe is not None
                                    else "Google Chrome" if "chrome" in have else "Microsoft Edge"),
                           browser_exe=args.browser_exe, browser_profile=args.browser_profile)
        runner.run(plan, tasks.select(args.tasks), progress=lambda line: print(line, flush=True))
        print((plan.out / "table.md").read_text(encoding="utf-8"))
        return 0
    if args.command == "report":
        print(runner.write_table(args.out))
        return 0
    if args.command == "record":
        return _record(args)
    if args.command == "promote":
        from tests.e2e.computer_use_suite import shapes

        allowed = shapes.load_allowlist()
        for path in shapes.all_shapes():
            review = args.review / f"{path.stem}.review.json"
            if review.exists():
                shape = shapes.promote(shapes.load(path), json.loads(review.read_text(encoding="utf-8")), allowed)
                path.write_text(json.dumps(shape, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
                print(f"promoted {path.name}")
        return 0
    return 2


def _dry_run(args: argparse.Namespace) -> int:
    """The runner end to end against the dummy endpoint (it answers in words, never with a tool call)."""

    import threading
    from http.server import ThreadingHTTPServer

    from scripts.dummy_openai_endpoint import DummyOpenAIHandler

    server = ThreadingHTTPServer(("127.0.0.1", 0), DummyOpenAIHandler)
    server.api_key_sha256 = ""  # type: ignore[attr-defined]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    args.model = "row-bot-dummy-chat"
    args.base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    args.dry_run = False
    try:
        have = {part.strip() for part in args.have.split(",") if part.strip()}
        plan = runner.Plan(build=runner.Build.at(args.build), data_dir=args.data_dir, suite=args.suite.resolve(),
                           out=args.out.resolve(), model=args.model, base_url=args.base_url, runs=args.runs,
                           have=have, port=args.port)
        runner.run(plan, tasks.select(args.tasks), progress=lambda line: print(line, flush=True))
        print((plan.out / "table.md").read_text(encoding="utf-8"))
    finally:
        server.shutdown()
    return 0


def _record(args: argparse.Namespace) -> int:
    data_dir = runner.safe_data_dir(args.data_dir)
    os.environ["ROW_BOT_DATA_DIR"] = str(data_dir)  # before any row_bot import binds the data folder
    from row_bot.computer_use.client import default_client
    from row_bot.computer_use.readiness import load_cua_manifest

    from tests.e2e.computer_use_suite import record, shapes, web

    fixtures.build(args.suite.resolve())
    chosen = list(record.ENTRIES) if args.apps == "all" else [record.BY_KEY[key] for key in args.apps.split(",")]
    meta = {"cua": str(load_cua_manifest()["version"]), "os": sys.platform}
    client = default_client()
    try:
        with web.PageServer(args.suite.resolve() / "web", args.review / "web-log.jsonl") as pages:
            for entry in chosen:
                path = record.record_entry(client, entry, args.suite.resolve(), pages.url,
                                           args.out or shapes.SHAPES_DIR, args.review, shapes.load_allowlist(), meta)
                print(f"{entry.key}: {path or 'no window found'}", flush=True)
    finally:
        client.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
