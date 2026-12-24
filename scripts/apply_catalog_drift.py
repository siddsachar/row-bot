"""Put a weekly catalog report's patch on a new branch, once it is checked.

    python scripts/apply_catalog_drift.py <run id>

Downloads the "Catalog health" run's report and patch, refuses a patch that touches anything but the file
that remembers what the last accepted run saw, checks the result, and leaves it staged on a new branch cut
from origin/main. It never commits, pushes or opens a pull request: a person reads the report first
(docs/INTEGRATION_SOURCES.md, "Catalog review").

The patch is made from what vendors and publishers write, so it is untrusted until it has passed here.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
WORKFLOW = ".github/workflows/catalog-health.yml"
PATCH, REPORT = "catalog-drift.patch", "report.md"
#: What the weekly run writes. The directory itself changes by hand, with a vendor's source.
ALLOWED = {"scripts/catalog_health_baseline.json"}
MAX_PATCH = 4 * 1024 * 1024
_HEADER = re.compile(r"diff --git a/(\S+) b/(\S+)")


class Refused(Exception):
    """Why a patch was not applied."""


def _run(*command: str, root: Path) -> str:
    done = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding="utf-8", check=False)  # noqa: S603
    if done.returncode:
        raise Refused(f"`{' '.join(command[:3])}` failed: {(done.stderr or done.stdout).strip()[:500]}")
    return done.stdout


def check_run(run_id: str, root: Path) -> None:
    """The run is this repository's own weekly report, made from main."""
    run = json.loads(_run("gh", "api", f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}", root=root))
    if (str(run.get("path", "")).split("@")[0] != WORKFLOW or run.get("head_branch") != "main"
            or run.get("event") not in {"schedule", "workflow_dispatch"} or run.get("status") != "completed"):
        raise Refused(f"run {run_id} is not a finished Catalog health run on main")


def check_patch(path: Path, root: Path) -> None:
    """The patch changes text in the allowed files, and does nothing else."""
    if not path.is_file():
        raise Refused("the run left no patch: there is nothing to accept")
    if path.stat().st_size > MAX_PATCH:
        raise Refused("the patch is too large")
    text = path.read_bytes().decode("utf-8", "strict")
    headers = [line for line in text.splitlines() if line.startswith("diff ")]
    for line in headers:
        found = _HEADER.fullmatch(line)
        if found is None or found[1] != found[2] or found[1] not in ALLOWED:
            raise Refused(f"the patch touches something else: {line[:200]!r}")
    # What git itself makes of it is what counts: a patch without a "diff" line still names files.
    touched = _run("git", "apply", "--numstat", "-z", str(path), root=root).split("\0")
    names = [row.split("\t") for row in touched if row]
    if not headers or not names or any(len(row) != 3 or row[2] not in ALLOWED or not row[0].isdigit() for row in names):
        raise Refused("the patch touches something else than the catalog's own record")
    changes = [line for line in _run("git", "apply", "--summary", str(path), root=root).splitlines() if line.strip()]
    if any(not re.fullmatch(r" create mode 100644 \S+", line) for line in changes):
        raise Refused("the patch deletes, renames or changes the mode of a file")


def check_result(root: Path) -> None:
    """What the patch leaves behind is well formed, and the directory still passes its own checks."""
    for script, *arguments in (["catalog_health.py", "--check"], ["catalog_review.py"]):
        _run(sys.executable, str(root / "scripts" / script), *arguments, root=root)


def apply(run_id: str, folder: Path, root: Path = ROOT) -> str:
    """Check the downloaded patch and stage it on a new branch; on any failure, everything is as it was."""
    if _run("git", "status", "--porcelain", root=root).strip():
        raise Refused("this checkout has changes of its own; commit them or use another checkout")
    path, branch = folder / PATCH, f"catalog-drift-{run_id}"
    check_patch(path, root)
    before = _run("git", "rev-parse", "--abbrev-ref", "HEAD", root=root).strip()
    before = _run("git", "rev-parse", "HEAD", root=root).strip() if before == "HEAD" else before
    _run("git", "fetch", "origin", "main", root=root)
    _run("git", "switch", "--no-track", "--create", branch, "origin/main", root=root)
    try:
        _run("git", "apply", "--index", str(path), root=root)
        staged = set(_run("git", "diff", "--cached", "--name-only", "-z", root=root).split("\0")) - {""}
        if not staged or staged - ALLOWED:
            raise Refused("the patch staged something else than the catalog's own record")
        check_result(root)
    except BaseException:
        _run("git", "reset", "--hard", "--quiet", root=root)  # Only what this patch changed: the checkout was clean.
        _run("git", "switch", *(["--detach"] if re.fullmatch(r"[0-9a-f]{40}", before) else []), before, root=root)
        _run("git", "branch", "--delete", "--force", branch, root=root)
        raise
    return branch


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run_id", help="the Catalog health run, from its address")
    run_id = parser.parse_args(argv).run_id
    if not re.fullmatch(r"[1-9]\d{0,19}", run_id):
        parser.error("the run id is the number in the run's address")
    folder = root / ".tmp" / f"catalog-drift-{run_id}"
    try:
        check_run(run_id, root)
        if folder.exists() and any(folder.iterdir()):
            raise Refused(f"{folder} already holds a download; move it away first")
        _run("gh", "run", "download", run_id, "--name", "catalog-health", "--dir", str(folder), root=root)
        branch = apply(run_id, folder, root)
    except (Refused, OSError, ValueError) as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 1
    print(f"The patch is staged on {branch}. Nothing is committed or pushed.")
    print(f"Next: read {folder / REPORT}, then docs/INTEGRATION_SOURCES.md, \"Catalog review\".")
    return 0


if __name__ == "__main__":
    sys.exit(main())
