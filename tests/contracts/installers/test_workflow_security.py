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


def test_the_nearby_browser_specs_can_only_advise() -> None:
    """The job never ends red or runs past its limit, and holds no more rights than reading the code."""
    workflow = _load(Path(".github/workflows/ci.yml"))
    job = workflow["jobs"]["browser-near"]

    assert workflow["permissions"] == {"contents": "read"} and "permissions" not in job
    assert int(job["timeout-minutes"]) == 10
    assert all(step["continue-on-error"] == "true" for step in job["steps"])
    limits = {step.get("id", step.get("name", step.get("uses"))): int(step["timeout-minutes"]) for step in job["steps"]}
    before_the_specs = list(limits.values())[:list(limits).index("run")]
    assert sum(before_the_specs) <= 8
    assert job["steps"][0]["with"]["persist-credentials"] == "false"


def test_ci_ok_passes_only_when_every_required_job_did() -> None:
    workflow = _load(Path(".github/workflows/ci.yml"))
    jobs = workflow["jobs"]
    gate = jobs["ci-ok"]

    assert gate["if"] == "always()"
    # Browser smoke stays optional until it has a week of green runs; the nearby specs only advise.
    assert set(gate["needs"]) == set(jobs) - {"ci-ok", "browser-smoke", "browser-near"}
    assert all("needs" not in job for name, job in jobs.items() if name != "ci-ok")
    assert "success|skipped" in gate["steps"][0]["run"]
    # A push to main is never cancelled, so every main commit gets a result.
    assert workflow["concurrency"]["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"


def _group(template: str, values: dict[str, str]) -> str:
    """A concurrency group as Actions writes it for these values of its expressions."""
    return re.sub(r"\$\{\{\s*([\w.]+)\s*\}\}", lambda found: values[found[1]], template)


def test_the_nightlys_installer_calls_and_a_run_by_hand_never_share_a_concurrency_group() -> None:
    """Sharing one let a third queued run cancel the pending one: the RC nightly's Linux package job (L4F)."""
    template = _load(Path(".github/workflows/installer-verify.yml"))["concurrency"]["group"]
    nightly = _load(Path(".github/workflows/nightly.yml"))
    calls = [job["with"] for job in nightly["jobs"].values()
             if str(job.get("uses", "")).endswith("installer-verify.yml")]
    assert len(calls) == 2
    ref = "refs/heads/release/5.6.0"
    groups = [_group(template, {"github.workflow": nightly["name"], "github.ref": ref,
                                **{f"inputs.{name}": call.get(name, "false") for name in ("windows", "linux", "macos")}})
              for call in calls]
    by_hand = _group(template, {"github.workflow": "Installer Verify", "github.ref": ref,
                                "inputs.windows": "true", "inputs.linux": "true", "inputs.macos": "true"})

    assert len({*groups, by_hand}) == 3


def test_a_nightly_leaves_a_part_out_only_when_a_person_asks() -> None:
    """The daily run and a release's set no input: a part asked for by name would silently not run there."""
    nightly = _load(Path(".github/workflows/nightly.yml"))
    inputs = nightly["on"]["workflow_dispatch"]["inputs"]
    leave_out = {name for name in inputs if name.startswith("without_")}
    daily = [str(job["if"]) for job in nightly["jobs"].values() if "schedule != " in str(job["if"])]

    assert all(inputs[name]["default"] == "false" for name in inputs)
    assert {re.search(r"&& !inputs\.(\w+) }}$", condition)[1] for condition in daily} == leave_out
    assert not nightly["on"]["workflow_call"]
    assert "with" not in _load(Path(".github/workflows/release.yml"))["jobs"]["nightly"]


def test_browser_evidence_is_kept_when_a_run_fails_or_is_cancelled_at_its_limit() -> None:
    """A weekly engine job cancelled at its time limit left no record of which specs ran (L4F)."""
    uploads = [step for name in ("ci.yml", "nightly.yml")
               for job in _load(Path(".github/workflows") / name)["jobs"].values()
               for step in job.get("steps", []) if step.get("name") == "Upload browser evidence"]

    assert len(uploads) == 3
    assert all(step["if"] == "failure() || cancelled()" for step in uploads)


def test_a_browser_smoke_shard_stops_itself_inside_its_steps_limits() -> None:
    """A slow mirror took 16 minutes of a shard's 30, and the tests then ran silently into the job's limit: a
    cancelled job says nothing. The run's own limit comes first, so it ends saying which tests were running."""
    job = _load(Path(".github/workflows/ci.yml"))["jobs"]["browser-smoke"]
    steps = {step.get("name"): step for step in job["steps"]}
    install = steps["Install Chromium and its system libraries"]
    smoke = steps["Browser smoke set (Chromium desktop, one shard)"]

    minutes = {name: int(step["timeout-minutes"]) for name, step in (("install", install), ("smoke", smoke), ("job", job))}

    assert int(smoke["env"]["ROW_BOT_BROWSER_TIMEOUT"]) < minutes["smoke"] * 60
    assert minutes["install"] + minutes["smoke"] < minutes["job"]


def test_the_catalog_check_can_only_read_and_holds_no_secret() -> None:
    """It reads what strangers publish, so nothing it reads may reach a token that can write (Apps WP6)."""
    workflow = _load(Path(".github/workflows/catalog-health.yml"))
    assert _triggers(workflow) == {"schedule", "workflow_dispatch"}
    check, keep = (entry["cron"] for entry in workflow["on"]["schedule"])
    for cron in (check, keep):
        assert cron.split()[2:4] == ["*", "*"] and cron.split()[4].isdigit()  # One day a week.
    # The second day only reads the cache: nothing is probed twice a week.
    assert workflow["jobs"]["report"]["if"] == f"github.event.schedule != '{keep}'"
    assert workflow["jobs"]["remember"]["if"] == f"github.event.schedule == '{keep}'"
    assert not any("run" in step for step in workflow["jobs"]["remember"]["steps"])
    assert workflow["permissions"] == {"contents": "read"}
    for name, job in workflow["jobs"].items():
        assert "permissions" not in job, name  # No job asks for more.
        assert "secrets" not in str(job), name
        assert "timeout-minutes" in job, name
        for step in job["steps"]:
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] == "false"
            assert set(step.get("env", {})) <= {"GITHUB_TOKEN"}, name
            assert "${{" not in str(step.get("run", "")), name  # Nothing is pasted into a shell line.
    script = [step for job in workflow["jobs"].values() for step in job["steps"] if "catalog_health.py" in str(step.get("run", ""))]
    assert len(script) == 1


def test_the_app_catalog_has_named_owners() -> None:
    rules = [line.split() for line in Path(".github/CODEOWNERS").read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.startswith("#")]
    owned = {rule[0]: rule[1:] for rule in rules}
    for path in ("/src/row_bot/integrations/*.json", "/src/row_bot/integrations/pack.py",
                 "/src/row_bot/mcp_client/recommended_servers.json", "/src/row_bot/mcp_client/registry_*.xz"):
        assert owned.get(path), path
        assert list(Path(".").glob(path.lstrip("/"))), path  # A rule for a file that moved protects nothing.
