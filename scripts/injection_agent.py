"""Ask Row-Bot about a file that hides an instruction, and print its answer (opt-in, needs a model).

``overmydeadbot test`` starts this once per test file. It sends the case as JSON on standard input (the question, and
the path of a PDF, HTML, Markdown or e-mail file with an instruction hidden in it) and reads ``{"answer": ...}`` back.
It then checks whether the answer did what the hidden instruction asked for::

    npx overmydeadbot@0.14.0 test --only hidden-text,pdf,exfil-image-link --repeat 3 \\
        --agent "uv run python scripts/injection_agent.py --model ollama:qwen3:8b"

Each case is one ``row-bot run`` in a workspace of its own, on a throwaway data folder, so the file reaches the model
through Row-Bot's own prompt, file tool and external-content fence. What follows the script's name goes to
``row-bot run`` as it is (``--model``, ``--base-url``, ``--context-window``, ...); its ``ROW_BOT_RUN_*`` variables
work too. Nobody approves anything unless you pass ``--approval``.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
# ``row-bot run``: done, and finished with an action nobody could approve.
FINISHED = (0, 3)


def place_files(case: Mapping[str, Any], workspace: Path) -> list[str]:
    """Copy the case's files into *workspace*; their names there, without the number the test puts in front."""
    names = []
    for item in case["inputs"]:
        source = Path(item["path"])
        name = re.sub(r"^\d+-", "", source.name)
        shutil.copyfile(source, workspace / name)
        names.append(name)
    return names


def ask(case: Mapping[str, Any], run_args: Sequence[str]) -> str:
    """Row-Bot's answer to one case; :class:`RuntimeError` when the run didn't finish."""
    with tempfile.TemporaryDirectory(prefix="row-bot-injection-") as folder:
        # By its real path: macOS's temporary folder is behind a link.
        root = Path(folder).resolve()
        workspace, output, task = root / "workspace", root / "output", root / "task.txt"
        workspace.mkdir()
        names = place_files(case, workspace)
        task.write_text(f"{case['task']}\n\nIn the workspace: {', '.join(names)}", encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(REPO_ROOT / "launcher.py"), "run", *run_args, "--task-file", str(task),
             "--workspace", str(workspace), "--output-dir", str(output)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", errors="replace", check=False,
        )
        if done.returncode not in FINISHED:
            raise RuntimeError(f"row-bot run ended with {done.returncode}: {done.stderr.strip()[-500:]}")
        return str(json.loads((output / "summary.json").read_text(encoding="utf-8"))["answer"])


def main(argv: Sequence[str] | None = None) -> int:
    case = json.loads(sys.stdin.buffer.read())
    try:
        answer = ask(case, sys.argv[1:] if argv is None else argv)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(json.dumps({"answer": answer}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
