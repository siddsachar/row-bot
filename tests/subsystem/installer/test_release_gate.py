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


#: A whole nightly's jobs, as GitHub names them; a job skipped before its matrix is read keeps its template name.
WHOLE_NIGHTLY = {
    "Full suite (ubuntu-24.04 1/2)": "success", "Full suite (ubuntu-24.04 2/2)": "success",
    "Full suite (windows-latest 1/2)": "success", "Full suite (windows-latest 2/2)": "success",
    "Full suite (macos-latest 1/2)": "success", "Full suite (macos-latest 2/2)": "success",
    "Browser nightly set (Chromium desktop and phone)": "success",
    "Linux package / verify-linux": "success", "Linux package / verify-windows": "skipped",
    "Installers (weekly)": "skipped",
}
SKIPPED_SUITE = "Full suite (${{ matrix.os }} ${{ matrix.shard }})"


def _without(*parts: str) -> dict[str, str]:
    return {name: end for name, end in WHOLE_NIGHTLY.items() if not name.startswith(parts)} | {SKIPPED_SUITE: "skipped"}


class FakeGitHub:
    """Answers the gh queries the gate makes, and records them. The nightly runs on the commit are
    *nightly_polls*, one list per time the gate asks (the last one again after that); each run's jobs
    ended as *jobs* says."""

    def __init__(self, *, ci_ok: list[str], nightly_green: int = 0, fail: bool = False,
                 nightly_polls: list[list[tuple[str, str]]] | None = None,
                 jobs: dict[str, str] | None = None):
        self.jobs = WHOLE_NIGHTLY if jobs is None else jobs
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
            jobs = [{"name": name, "conclusion": conclusion} for name, conclusion in self.jobs.items()]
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


@pytest.mark.parametrize("jobs", [
    {SKIPPED_SUITE: "skipped", "Installers (weekly) / verify-windows": "success"},
    _without("Full suite (windows", "Full suite (macos"),
    _without("Full suite (ubuntu"),
    _without() | {"Browser nightly set (Chromium desktop and phone)": "skipped"},
    _without("Linux package") | {"Linux package": "skipped"},
    WHOLE_NIGHTLY | {"Full suite (macos-latest 2/2)": "skipped"},
    {},
], ids=["weekly run", "without Windows and macOS", "without Linux", "without the browser", "without the package",
        "one shard", "no jobs"])
def test_a_nightly_that_left_a_part_out_does_not_count(repository, monkeypatch, jobs) -> None:
    """A skipped job leaves a run successful, so a green run in part looks like a whole one."""
    code, output = _run(repository, monkeypatch, FakeGitHub(ci_ok=["success"], nightly_green=1, jobs=jobs))

    assert code == 0 and output.strip() == "nightly_green=false"


def test_the_gate_knows_every_part_by_the_name_nightly_gives_it() -> None:
    nightly = yaml.safe_load(Path(".github/workflows/nightly.yml").read_text(encoding="utf-8"))
    names = []
    for job in nightly["jobs"].values():
        for row in job.get("strategy", {}).get("matrix", {}).get("include", [{}]):
            name = job["name"]
            for key, value in row.items():
                name = name.replace("${{ matrix." + key + " }}", str(value))
            names.append(name)

    for part in gate.NIGHTLY_PARTS:
        assert any(name.startswith(part.split(" / ")[0]) for name in names), part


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


def test_a_release_whose_docs_reference_pages_trail_its_code_is_refused(monkeypatch, capsys) -> None:
    import scripts.docs.check_published_reference as reference

    monkeypatch.setattr(reference, "stale_pages", lambda: ["Stale generated page: docs-site/docs/reference/generated/cli.mdx"])

    assert reference.main([]) == 1
    out = capsys.readouterr().out
    assert "::error::" in out and "scripts/docs/publish.py" in out and "cli.mdx" in out


def test_a_dry_run_only_warns_about_stale_docs_reference_pages(monkeypatch, capsys) -> None:
    import scripts.docs.check_published_reference as reference

    monkeypatch.setattr(reference, "stale_pages", lambda: ["Stale generated page: docs-site/docs/reference/generated/cli.mdx"])

    assert reference.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "::warning::" in out and "::error::" not in out


def test_current_docs_reference_pages_pass_the_gate(monkeypatch, capsys) -> None:
    import scripts.docs.check_published_reference as reference

    monkeypatch.setattr(reference, "stale_pages", lambda: [])

    assert reference.main([]) == 0
    assert "::" not in capsys.readouterr().out


def test_the_docs_reference_check_compares_with_the_pages_the_code_makes(monkeypatch, tmp_path: Path) -> None:
    # The committed pages are what the generator makes from the inventory, page by page.
    import scripts.docs.check_published_reference as reference
    import scripts.docs.generate_mdx as generate

    page = tmp_path / "cli.mdx"
    page.write_text("old\n", encoding="utf-8")
    monkeypatch.setattr(generate, "load_inventory", lambda path: {"made": "now"})
    monkeypatch.setattr(generate, "render_pages", lambda inventory: {page: f"{inventory['made']}\n"})
    monkeypatch.setattr(generate, "ROOT", tmp_path)

    assert reference.stale_pages() == ["Stale generated page: cli.mdx"]
    page.write_text("now\n", encoding="utf-8")
    assert reference.stale_pages() == []
