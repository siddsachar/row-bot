"""The GitHub workflows keep secrets out of reach and main's CI result honest.

No workflow runs pull-request code with repository secrets (pull_request_target),
workflows started by events rather than by a person declare their token
permissions, third-party actions are pinned to a release, only the jobs that
sign or publish read secrets, and `CI / ci-ok` passes only when every required
job did (B196).
"""
from __future__ import annotations

from pathlib import Path
import re

import pytest
import yaml


pytestmark = [pytest.mark.contract, pytest.mark.installer]

WORKFLOWS = sorted(Path(".github/workflows").glob("*.yml"))
ACTIONS = sorted(Path(".github/actions").glob("*/action.yml"))
EVENT_TRIGGERS = {"pull_request", "push", "schedule", "release", "workflow_run"}
# Jobs allowed to read secrets: signing, notarization, publishing, the
# workflow token for labels and the update manifest, and the live eval's
# provider keys (a manual dispatch only; see the test below).
SECRET_READERS = {
    ("container.yml", "release-image"),
    ("container.yml", "release-manifest"),
    ("labels.yml", "sync"),
    ("live-e2e.yml", "live-eval"),
    ("notarize-finish.yml", "finish"),
    ("release.yml", "build-macos"),
    ("update-manifest.yml", "manifest"),
}


def _load(path: Path) -> dict:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def _triggers(workflow: dict) -> set[str]:
    on = workflow["on"]
    return {on} if isinstance(on, str) else set(on)


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_no_workflow_runs_pull_request_code_with_secrets(path: Path) -> None:
    assert "pull_request_target" not in _triggers(_load(path))


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda path: path.name)
def test_event_triggered_workflows_declare_their_token_permissions(path: Path) -> None:
    workflow = _load(path)
    if _triggers(workflow) & EVENT_TRIGGERS:
        assert "permissions" in workflow
        assert "write-all" not in str(workflow["permissions"])


def test_third_party_actions_are_pinned_to_a_release() -> None:
    for path in [*WORKFLOWS, *ACTIONS]:
        for reference in re.findall(r"uses:\s*([^\s#]+)", path.read_text(encoding="utf-8")):
            if reference.startswith("./"):
                continue
            action, _, ref = reference.partition("@")
            assert re.fullmatch(r"v\d+(\.\d+)*|[0-9a-f]{40}", ref), f"{path.name}: {reference}"


def test_only_signing_and_publishing_jobs_read_secrets() -> None:
    readers = {
        (path.name, name)
        for path in WORKFLOWS
        for name, job in _load(path).get("jobs", {}).items()
        if "secrets." in str(job)
    }
    assert readers <= SECRET_READERS


def test_provider_keys_reach_the_live_eval_only_when_a_person_starts_it() -> None:
    workflow = _load(Path(".github/workflows/live-e2e.yml"))
    assert _triggers(workflow) == {"workflow_dispatch"}
    job = workflow["jobs"]["live-eval"]
    assert job["if"] == "${{ inputs.run_live_eval }}"
    assert workflow["on"]["workflow_dispatch"]["inputs"]["run_live_eval"]["default"] == "false"
    assert "secrets." not in str(workflow["jobs"]["live-e2e"])


def test_every_shard_of_a_split_job_runs() -> None:
    """A shard left out of a matrix, or a step tied to one that isn't there, would drop checks without a failure."""
    split = 0
    for path in WORKFLOWS:
        for name, job in _load(path).get("jobs", {}).items():
            matrix = job.get("strategy", {}).get("matrix", {})
            groups: dict[str, list[str]] = {}
            for entry in matrix.get("include", []):
                if "shard" in entry:
                    groups.setdefault(entry["os"], []).append(entry["shard"])
            if "shard" in matrix:
                groups["all"] = matrix["shard"]
            for shards in groups.values():
                assert shards == [f"{index}/{len(shards)}" for index in range(1, len(shards) + 1)], f"{path.name}: {name}"
            named = set(re.findall(r"matrix\.shard == '([^']+)'", str(job.get("steps", "")).replace("\\'", "'")))
            assert named <= {shard for shards in groups.values() for shard in shards}, f"{path.name}: {name}"
            split += bool(groups)
    assert split


def test_ci_ok_passes_only_when_every_required_job_did() -> None:
    workflow = _load(Path(".github/workflows/ci.yml"))
    jobs = workflow["jobs"]
    gate = jobs["ci-ok"]

    assert gate["if"] == "always()"
    # Browser smoke stays optional until it has a week of green runs.
    assert set(gate["needs"]) == set(jobs) - {"ci-ok", "browser-smoke"}
    assert all("needs" not in job for name, job in jobs.items() if name != "ci-ok")
    assert "success|skipped" in gate["steps"][0]["run"]
    # A push to main is never cancelled, so every main commit gets a result.
    assert workflow["concurrency"]["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
