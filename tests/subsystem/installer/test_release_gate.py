"""A release builds only a commit that CI has already passed (B195).

release.yml used to re-run the whole PR matrix inside a 30-minute job that the
suite had outgrown. Its gate now reuses the commit's own results: it refuses a
commit without a successful `CI / ci-ok` check, and reports whether a nightly run
already passed on that commit so the nightly suite runs at most once more.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

import scripts.release_gate as gate


pytestmark = [pytest.mark.subsystem, pytest.mark.installer]

SHA = "0123456789abcdef0123456789abcdef01234567"


class FakeGitHub:
    """Answers the gh queries the gate makes, and records them. The nightly runs on the commit are
    *nightly_polls*, one list per time the gate asks (the last one again after that); each run's full
    suite ended as *suite* says, one conclusion per job."""

    def __init__(self, *, ci_ok: list[str], nightly_green: int = 0, fail: bool = False,
                 nightly_polls: list[list[tuple[str, str]]] | None = None,
                 suite: tuple[str, ...] = ("success", "success")):
        self.suite = suite
        self.ci_ok = ci_ok
        self.nightly_polls = nightly_polls or [[("completed", "success")] * nightly_green]
        self.fail = fail
        self.calls: list[list[str]] = []
        self.sleeps: list[float] = []

    def __call__(self, argv, **_kwargs):
        self.calls.append(argv)
        if self.fail:
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="HTTP 401")
        if argv[:2] == ["gh", "api"] and "/actions/runs/" in argv[2]:
            assert argv[2].startswith("repos/owner/row-bot/actions/runs/10")
            jobs = [{"name": "Linux package / verify-linux", "conclusion": "success"},
                    *({"name": f"Full suite (an-os {n}/{len(self.suite)})", "conclusion": conclusion}
                      for n, conclusion in enumerate(self.suite, 1))]
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"jobs": jobs}), stderr="")
        if argv[:2] == ["gh", "api"]:
            assert argv[2].startswith(f"repos/owner/row-bot/commits/{SHA}/check-runs?check_name=ci-ok")
            runs = [{"name": "ci-ok", "status": "completed", "conclusion": value} for value in self.ci_ok]
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"check_runs": runs}), stderr="")
        assert argv[:3] == ["gh", "run", "list"] and "nightly.yml" in argv and SHA in argv
        polls = [call for call in self.calls if call[:3] == ["gh", "run", "list"]]
        runs = self.nightly_polls[min(len(polls), len(self.nightly_polls)) - 1]
        listed = [{"databaseId": 100 + n, "status": status, "conclusion": conclusion}
                  for n, (status, conclusion) in enumerate(runs)]
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(listed), stderr="")


@pytest.fixture
def repository(tmp_path):
    (tmp_path / "src/row_bot").mkdir(parents=True)
    (tmp_path / "installer").mkdir()
    (tmp_path / "src/row_bot/version.py").write_text('__version__ = "4.10.0"\n', encoding="utf-8")
    (tmp_path / "installer/row_bot_setup.iss").write_text('#define MyAppVersion "4.10.0"\n', encoding="utf-8")
    return tmp_path


def _run(repository, monkeypatch, github, version="4.10.0", *extra, ref="refs/tags/v4.10.0"):
    output = repository / "github-output.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GH_REPO", "owner/row-bot")
    monkeypatch.setattr(gate.subprocess, "run", github)
    monkeypatch.setattr(gate.time, "sleep", github.sleeps.append)
    code = gate.main(["--version", version, "--sha", SHA, "--root", str(repository), "--ref", ref, *extra])
    return code, output.read_text(encoding="utf-8") if output.exists() else ""


def test_a_commit_without_a_green_ci_run_is_refused(repository, monkeypatch, capsys) -> None:
    code, output = _run(repository, monkeypatch, FakeGitHub(ci_ok=["failure"], nightly_green=1))

    assert code == 1
    assert "no successful CI" in capsys.readouterr().out
    assert "nightly_green" not in output


def test_a_commit_ci_never_ran_on_is_refused(repository, monkeypatch) -> None:
    assert _run(repository, monkeypatch, FakeGitHub(ci_ok=[], nightly_green=0))[0] == 1


def test_an_unreadable_ci_status_is_refused(repository, monkeypatch) -> None:
    assert _run(repository, monkeypatch, FakeGitHub(ci_ok=["success"], nightly_green=1, fail=True))[0] == 1


@pytest.mark.parametrize(("nightly_runs", "expected"), [(0, "false"), (1, "true")])
def test_a_green_commit_passes_and_says_whether_a_nightly_run_passed(
    repository, monkeypatch, nightly_runs, expected,
) -> None:
    code, output = _run(repository, monkeypatch, FakeGitHub(ci_ok=["failure", "success"], nightly_green=nightly_runs))

    assert code == 0
    assert output.strip() == f"nightly_green={expected}"


@pytest.mark.parametrize("suite", [("skipped",), ("success", "skipped"), ()], ids=["weekly run", "one shard", "no suite"])
def test_a_nightly_that_did_not_run_the_whole_full_suite_does_not_count(repository, monkeypatch, suite) -> None:
    """A skipped job leaves a run successful, as the weekly run's full suite does."""
    code, output = _run(repository, monkeypatch, FakeGitHub(ci_ok=["success"], nightly_green=1, suite=suite))

    assert code == 0 and output.strip() == "nightly_green=false"


def test_the_gate_knows_the_full_suites_jobs_by_the_name_nightly_gives_them() -> None:
    nightly = yaml.safe_load(Path(".github/workflows/nightly.yml").read_text(encoding="utf-8"))

    assert nightly["jobs"]["python-full"]["name"].startswith("Full suite (")


def test_a_nightly_still_going_on_the_commit_is_waited_for_instead_of_run_again(repository, monkeypatch) -> None:
    going = [("completed", "failure"), ("in_progress", "")]
    github = FakeGitHub(ci_ok=["success"], nightly_polls=[going, going, [("completed", "failure"), ("completed", "success")]])

    code, output = _run(repository, monkeypatch, github)

    assert code == 0 and output.strip() == "nightly_green=true"
    assert github.sleeps == [gate.NIGHTLY_POLL_SECONDS] * 2


def test_a_nightly_that_fails_after_the_wait_is_run_again_by_the_release(repository, monkeypatch) -> None:
    github = FakeGitHub(ci_ok=["success"], nightly_polls=[[("queued", "")], [("completed", "failure")]])

    code, output = _run(repository, monkeypatch, github)

    assert code == 0 and output.strip() == "nightly_green=false"
    assert len(github.sleeps) == 1


def test_the_wait_for_a_nightly_ends_after_the_minutes_given(repository, monkeypatch) -> None:
    github = FakeGitHub(ci_ok=["success"], nightly_polls=[[("in_progress", "")]])

    code, output = _run(repository, monkeypatch, github, "4.10.0", "--nightly-wait", "3")

    assert code == 0 and output.strip() == "nightly_green=false"
    assert sum(github.sleeps) == 3 * 60


def test_the_release_workflows_gate_job_has_room_to_wait_for_a_nightly() -> None:
    workflow = yaml.load(Path(".github/workflows/release.yml").read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    gate_job = workflow["jobs"]["release-gate"]

    assert "--nightly-wait" not in str(gate_job["steps"])
    assert int(gate_job["timeout-minutes"]) >= gate.NIGHTLY_WAIT_MINUTES + 10


def test_a_version_that_does_not_match_the_source_is_refused(repository, monkeypatch) -> None:
    github = FakeGitHub(ci_ok=["success"], nightly_green=1)

    assert _run(repository, monkeypatch, github, version="4.10.1")[0] == 1
    assert github.calls == []


def test_a_release_that_does_not_run_from_its_tag_is_refused(repository, monkeypatch, capsys) -> None:
    github = FakeGitHub(ci_ok=["success"], nightly_green=1)

    code, output = _run(repository, monkeypatch, github, ref="refs/heads/main")

    assert code == 1
    assert "runs from its tag" in capsys.readouterr().out
    assert github.calls == [] and output == ""


def test_a_dry_run_builds_any_branch_without_the_publishing_checks(repository, monkeypatch) -> None:
    github = FakeGitHub(ci_ok=[], nightly_green=0)

    code, output = _run(repository, monkeypatch, github, "4.10.0", "--dry-run", ref="refs/heads/feature")

    assert code == 0
    # The nightly suite is not run for a dry run, and GitHub is not asked about CI.
    assert output.strip() == "nightly_green=true"
    assert github.calls == []


def test_a_dry_run_still_needs_the_source_version(repository, monkeypatch) -> None:
    code, _ = _run(repository, monkeypatch, FakeGitHub(ci_ok=[], nightly_green=0), "4.10.1", "--dry-run")

    assert code == 1
