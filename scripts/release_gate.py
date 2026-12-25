"""Release gate: a release builds only a commit that CI has already passed.

For the commit being released it checks that the requested version matches
src/row_bot/version.py and installer/row_bot_setup.iss, and refuses the commit
unless a `CI / ci-ok` check on it succeeded. It then reports, as
`nightly_green=true|false` in $GITHUB_OUTPUT, whether a nightly run already
passed on that commit, so release.yml runs the nightly suite only when none has.
A run that left a part out doesn't count: the weekly one, and one started by hand
without some of its parts.
A nightly run still going on that commit (dispatched with the release) is waited
for, up to --nightly-wait minutes, instead of starting a second one beside it.

A real release must run from its tag (`--ref refs/tags/vX.Y.Z`), because the
draft release it creates belongs to that tag. A dry run (`--dry-run`) builds any
branch: it skips the checks that only matter for publishing (the tag, CI and
nightly) and reports `nightly_green=true` so the nightly suite does not run.

Reads GitHub through the `gh` CLI (GH_TOKEN and GH_REPO come from the workflow).
Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path


class GateError(Exception):
    pass


def _gh(*args: str) -> object:
    result = subprocess.run(["gh", *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise GateError(f"could not read the commit's runs from GitHub ({result.stderr.strip() or result.returncode})")
    return json.loads(result.stdout or "null")


def _source_versions(root: Path) -> tuple[str | None, str | None]:
    version_py = (root / "src/row_bot/version.py").read_text(encoding="utf-8")
    setup_iss = (root / "installer/row_bot_setup.iss").read_text(encoding="utf-8")
    py_match = re.search(r'__version__\s*=\s*"([^"]+)"', version_py)
    iss_match = re.search(r'#define\s+MyAppVersion\s+"([^"]+)"', setup_iss)
    return (py_match.group(1) if py_match else None, iss_match.group(1) if iss_match else None)


def ci_passed(sha: str, repository: str) -> bool:
    runs = _gh("api", f"repos/{repository}/commits/{sha}/check-runs?check_name=ci-ok&per_page=100")
    return any(
        run.get("status") == "completed" and run.get("conclusion") == "success"
        for run in (runs or {}).get("check_runs", [])
    )


NIGHTLY_POLL_SECONDS = 60
#: How long a release waits for a nightly run still going on its commit; release.yml's gate job allows for it.
NIGHTLY_WAIT_MINUTES = 150


#: How the names of nightly.yml's jobs start, for each part a release needs.
NIGHTLY_PARTS = ("Full suite (ubuntu", "Full suite (windows", "Full suite (macos", "Browser nightly set",
                 "Linux package / verify-linux")


def _ran_every_part(run_id: object, repository: str) -> bool:
    """Whether each part of the nightly ran in the run, and passed. A skipped job doesn't fail a run, so the weekly
    run, or one started by hand without some parts, succeeds without them."""
    found = _gh("api", f"repos/{repository}/actions/runs/{run_id}/jobs?per_page=100") or {}
    ended = [(str(job.get("name")), job.get("conclusion")) for job in found.get("jobs", [])]
    parts = [[conclusion for name, conclusion in ended if name.startswith(part)] for part in NIGHTLY_PARTS]
    return all(part and set(part) == {"success"} for part in parts)


def nightly_passed(sha: str, repository: str, *, wait_minutes: int) -> bool:
    """Whether a nightly run passed on *sha*. One still going is waited for, up to *wait_minutes*: the
    release would otherwise run the whole suite again beside it."""
    polls = 0
    while True:
        runs = _gh("run", "list", "--workflow", "nightly.yml", "--commit", sha,
                   "--json", "databaseId,status,conclusion", "--limit", "20") or []
        if any(run.get("status") == "completed" and run.get("conclusion") == "success"
               and _ran_every_part(run.get("databaseId"), repository) for run in runs):
            return True
        going = [run for run in runs if run.get("status") != "completed"]
        if not going or polls * NIGHTLY_POLL_SECONDS >= wait_minutes * 60:
            return False
        if polls == 0:
            print(f"nightly run {going[0].get('databaseId')} is still going on {sha}: waiting for it", flush=True)
        polls += 1
        time.sleep(NIGHTLY_POLL_SECONDS)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--repository", default=os.environ.get("GH_REPO", ""))
    parser.add_argument("--root", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--ref", default=os.environ.get("GITHUB_REF", ""), help="the ref the workflow runs from")
    parser.add_argument("--dry-run", action="store_true", help="build without the publishing checks")
    parser.add_argument("--nightly-wait", type=int, default=NIGHTLY_WAIT_MINUTES, metavar="MINUTES",
                        help="how long to wait for a nightly run still going on the commit")
    args = parser.parse_args(argv)
    if not args.repository and not args.dry_run:
        parser.error("--repository (or GH_REPO) is required")

    versions = _source_versions(Path(args.root))
    if versions != (args.version, args.version):
        print(f"::error::version mismatch: input={args.version!r}, version.py={versions[0]!r}, iss={versions[1]!r}")
        return 1
    if args.dry_run:
        print(f"version {args.version}; dry run of {args.ref or args.sha}: no tag, CI or nightly checks, nothing published")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write("nightly_green=true\n")
        return 0
    if args.ref != f"refs/tags/v{args.version}":
        print(f"::error::a release runs from its tag: run release.yml with --ref v{args.version} (not {args.ref or 'no ref'}),"
              " or set dry_run to build without publishing")
        return 1
    try:
        if not ci_passed(args.sha, args.repository):
            print(f"::error::{args.sha} has no successful CI (CI / ci-ok). Wait for CI on this commit, then release it.")
            return 1
        nightly = nightly_passed(args.sha, args.repository, wait_minutes=args.nightly_wait)
    except GateError as error:
        print(f"::error::{error}")
        return 1
    print(f"version {args.version}; CI passed on {args.sha}; nightly {'passed' if nightly else 'has not run'} on it")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"nightly_green={'true' if nightly else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
