"""Accepting a weekly catalog patch: made from strangers' text, it may change one file and nothing else."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

import pytest

import scripts.apply_catalog_drift as drift
import scripts.catalog_health as health

NAME = "scripts/catalog_health_baseline.json"
OLD = health.written({"schema_version": 1, "registry_watermark": "", "ways": {}, "packages": {}, "unchecked": []})
NEW = OLD.replace('"registry_watermark": ""', '"registry_watermark": "2026-12-20T00:00:00.000Z"')
GOOD = health.patch(OLD, NEW)


def git(root: Path, *arguments: str) -> str:
    return subprocess.run(["git", *arguments], cwd=root, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def checkout(monkeypatch, tmp_path) -> Path:
    """A clone of a tiny repository of its own, with a branch checked out; no git setting of the person's applies."""
    for name, value in {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CEILING_DIRECTORIES": str(tmp_path),
                        "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.test", "GIT_COMMITTER_NAME": "Test",
                        "GIT_COMMITTER_EMAIL": "test@example.test"}.items():
        monkeypatch.setenv(name, value)
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    (origin / "scripts").mkdir(parents=True)
    (origin / NAME).write_text(OLD, encoding="utf-8", newline="\n")
    (origin / "app.py").write_text("print()\n", encoding="utf-8", newline="\n")
    (origin / ".gitignore").write_text(".tmp/\n", encoding="utf-8", newline="\n")
    git(origin, "init", "--quiet", "--initial-branch=main")
    git(origin, "add", "-A")
    git(origin, "commit", "--quiet", "-m", "one")
    git(tmp_path, "clone", "--quiet", str(origin), str(clone))
    git(clone, "switch", "--quiet", "--create", "work")
    monkeypatch.setattr(drift, "check_result", lambda root: None)
    return clone


@pytest.fixture
def download(monkeypatch, checkout):
    """GitHub, faked: ``download(patch, run)`` accepts a run whose artifact holds this patch."""
    real, asked = drift._run, []

    def accept(patch: str | bytes | None = GOOD, **run) -> int:
        found = {"path": ".github/workflows/catalog-health.yml@refs/heads/main", "head_branch": "main", "event": "schedule",
                 "status": "completed", "conclusion": "failure", **run}

        def fake(*command, root):
            if command[0] != "gh":
                return real(*command, root=root)
            asked.append(command[1:3])
            if command[1] == "api":
                return json.dumps(found)
            folder = Path(command[-1])
            folder.mkdir(parents=True)
            if patch is not None:
                (folder / drift.PATCH).write_bytes(patch if isinstance(patch, bytes) else patch.encode())
            return ""
        monkeypatch.setattr(drift, "_run", fake)
        return drift.main(["42"], root=checkout)
    accept.asked = asked
    return accept


def as_it_was(checkout: Path) -> bool:
    return (git(checkout, "branch", "--format=%(refname:short)").split() == ["main", "work"]
            and git(checkout, "rev-parse", "--abbrev-ref", "HEAD").strip() == "work"
            and git(checkout, "status", "--porcelain") == "" and (checkout / NAME).read_text(encoding="utf-8") == OLD)


def test_a_good_patch_is_staged_on_a_new_branch_and_nothing_leaves(checkout, download, capsys):
    assert download() == 0
    assert git(checkout, "rev-parse", "--abbrev-ref", "HEAD").strip() == "catalog-drift-42"
    assert git(checkout, "status", "--porcelain") == f"M  {NAME}\n"
    assert (checkout / NAME).read_text(encoding="utf-8") == NEW
    assert git(checkout, "rev-parse", "HEAD") == git(checkout, "rev-parse", "origin/main")  # Staged, not committed.
    assert download.asked == [("api", "repos/{owner}/{repo}/actions/runs/42"), ("run", "download")]
    assert "report.md" in capsys.readouterr().out


OTHER = "diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-print()\n+import os\n"
HOSTILE = {
    "another file": OTHER,
    "another file after a good change": GOOD + OTHER,
    "a second file with no diff line": GOOD + OTHER.split("\n", 1)[1],
    "a file under a good header": GOOD.splitlines()[0] + "\n" + OTHER.split("\n", 1)[1],
    "a new file": "diff --git a/x.py b/x.py\nnew file mode 100644\n--- /dev/null\n+++ b/x.py\n@@ -0,0 +1 @@\n+x\n",
    "outside the checkout": OTHER.replace("app.py", "../app.py"),
    "a workflow": OTHER.replace("app.py", ".github/workflows/ci.yml"),
    "a rename": f"diff --git a/{NAME} b/app2.py\nsimilarity index 100%\nrename from {NAME}\nrename to app2.py\n",
    "a deletion": f"diff --git a/{NAME} b/{NAME}\ndeleted file mode 100644\n--- a/{NAME}\n+++ /dev/null\n"
                  f"@@ -1,{OLD.count(chr(10))} +0,0 @@\n" + "".join("-" + line for line in OLD.splitlines(keepends=True)),
    "a mode": f"diff --git a/{NAME} b/{NAME}\nold mode 100644\nnew mode 100755\n",
    "a link": f"diff --git a/{NAME} b/{NAME}\nold mode 100644\nnew mode 120000\n",
    "nothing": "",
    "not text": b"\xff\xfe",
    "no patch": None,
}


@pytest.mark.parametrize("patch", HOSTILE.values(), ids=HOSTILE)
def test_a_patch_that_does_anything_else_changes_nothing(checkout, download, capsys, patch):
    assert download(patch) == 1
    assert "Refused" in capsys.readouterr().err
    assert as_it_was(checkout)


def test_a_patch_whose_result_fails_the_checks_is_taken_back(checkout, download, monkeypatch, capsys):
    def fails(root):
        assert (root / NAME).read_text(encoding="utf-8") == NEW
        raise drift.Refused("the directory's checks failed")
    monkeypatch.setattr(drift, "check_result", fails)
    assert download() == 1 and "checks failed" in capsys.readouterr().err
    assert as_it_was(checkout)


@pytest.mark.parametrize("run", [{"path": ".github/workflows/ci.yml"}, {"head_branch": "someone/else"},
                                 {"event": "pull_request"}, {"status": "in_progress"}])
def test_only_the_weekly_run_on_main_is_downloaded(checkout, download, run):
    assert download(**run) == 1
    assert download.asked == [("api", "repos/{owner}/{repo}/actions/runs/42")]
    assert as_it_was(checkout)


def test_a_checkout_with_changes_of_its_own_is_left_alone(checkout, download):
    (checkout / "app.py").write_text("mine\n", encoding="utf-8")
    assert download() == 1
    assert (checkout / "app.py").read_text(encoding="utf-8") == "mine\n"


@pytest.mark.parametrize("run_id", ["", "0", "12;rm", "--help-me", "../1"])
def test_a_run_id_is_a_number(run_id):
    with pytest.raises(SystemExit):
        drift.main(["--", run_id])


def test_the_directorys_own_checks_run_on_the_result(monkeypatch, tmp_path):
    started = []
    monkeypatch.setattr(drift, "_run", lambda *command, root: started.append([Path(part).name for part in command[1:]]) or "")
    drift.check_result(tmp_path)
    assert started == [["catalog_health.py", "--check"], ["catalog_review.py"]]
