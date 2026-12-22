"""The Watch videos gate (5.6 W3, plan section 5): make the clips, run an arm, report.

    uv run python scripts/video_watch_gate.py clips --out D:/RowBotScratch/video-gate/clips [--kokoro <folder>]
    uv run python scripts/video_watch_gate.py run --arm B --build <checkout> --data-dir <scratch> \
        --model ollama:qwen3.8:27b --clips D:/RowBotScratch/video-gate/clips --out <results> --runs 3
    uv run python scripts/video_watch_gate.py report <results>

``--kokoro`` is a folder holding Row-Bot's local voice (kokoro-*.onnx and voices-v1.0.bin) for the one spoken
clip; without it that clip is skipped. ``run`` drives a real Row-Bot build headless on a scratch profile (never
the owner's own; refused) with the clips folder as its workspace. ``--hears`` marks a route given the sound
itself (the native routes): there the beep must be timed, elsewhere the honest "can't hear" is right.

Before an arm: Learning is paused in its profile by the runner; put ffmpeg on PATH (Row-Bot finds it there)
and the Whisper model in the profile first, so no download card falls inside a timed answer.
``--dry-run`` runs the plumbing against the dummy endpoint, with no model.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.e2e.computer_use_suite.runner import Build  # noqa: E402
from tests.e2e.video_watch_gate import clips, runner  # noqa: E402


def _chosen(spec: str) -> list[clips.Clip]:
    if not spec:
        return list(clips.CLIPS)
    return [clips.by_id(name.strip()) for name in spec.split(",") if name.strip()]


def _ffmpeg(given: str) -> str:
    found = given or shutil.which("ffmpeg")
    if not found:
        raise SystemExit("No ffmpeg: pass --ffmpeg or put one on PATH.")
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("clips", help="Make the clips")
    make.add_argument("--out", type=Path, required=True)
    make.add_argument("--kokoro", type=Path)
    make.add_argument("--ffmpeg", default="")
    make.add_argument("--only", default="", help="clip ids, comma separated")
    arm = commands.add_parser("run", help="Ask an arm every clip's question")
    arm.add_argument("--arm", required=True)
    arm.add_argument("--build", type=Path, required=True)
    arm.add_argument("--data-dir", type=Path, required=True)
    arm.add_argument("--model", default="")
    arm.add_argument("--base-url", default="", help="A custom endpoint for --model (llama.cpp)")
    arm.add_argument("--dry-run", action="store_true", help="Against the dummy endpoint: the plumbing, no model")
    arm.add_argument("--clips", type=Path, required=True)
    arm.add_argument("--out", type=Path, required=True)
    arm.add_argument("--runs", type=int, default=1)
    arm.add_argument("--hears", action="store_true")
    arm.add_argument("--reasoning-effort", default="")
    arm.add_argument("--only", default="", help="clip ids, comma separated")
    shown = commands.add_parser("report", help="The gate's tables")
    shown.add_argument("out", type=Path)
    args = parser.parse_args(argv)

    if args.command == "clips":
        ffmpeg = _ffmpeg(args.ffmpeg)
        for clip in _chosen(args.only):
            made = clips.build(clip, args.out, ffmpeg, kokoro=args.kokoro)
            print(f"{clip.id}: {made.name if made else 'skipped (needs --kokoro for its voice)'}")
        return 0
    if args.command == "run":
        server = None
        if args.dry_run:
            import threading
            from http.server import ThreadingHTTPServer

            from scripts.dummy_openai_endpoint import DummyOpenAIHandler

            server = ThreadingHTTPServer(("127.0.0.1", 0), DummyOpenAIHandler)
            server.api_key_sha256 = ""  # type: ignore[attr-defined]
            threading.Thread(target=server.serve_forever, daemon=True).start()
            args.model, args.base_url = "row-bot-dummy-chat", f"http://127.0.0.1:{server.server_address[1]}/v1"
        if not args.model:
            raise SystemExit("--model is needed (or --dry-run).")
        plan = runner.Arm(label=args.arm, build=Build.at(args.build), data_dir=args.data_dir, model=args.model,
                          clips_dir=args.clips.resolve(), out=args.out, runs=args.runs, hears=args.hears,
                          reasoning_effort=args.reasoning_effort, base_url=args.base_url)
        try:
            rows = runner.run(plan, _chosen(args.only))
        finally:
            if server is not None:
                server.shutdown()
        print(json.dumps(runner.summarise([vars(row) for row in rows]), indent=1))
        return 0
    print(runner.report(args.out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
