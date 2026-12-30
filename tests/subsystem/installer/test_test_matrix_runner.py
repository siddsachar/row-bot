from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import scripts.run_test_matrix as matrix


pytestmark = [pytest.mark.subsystem, pytest.mark.installer]


@pytest.fixture(autouse=True)
def _no_shard_of_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests run in one of CI's Python shards, whose number must not reach the tiers they ask for."""
    monkeypatch.delenv("ROW_BOT_TEST_SHARD", raising=False)


def test_the_pr_lane_runs_every_app_test_once() -> None:
    pytest_runs = [spec for spec in matrix.commands_for_tier("pr") if "pytest" in spec.argv]

    assert [spec.name for spec in pytest_runs] == ["python"]
    argv = pytest_runs[0].argv
    assert argv[argv.index("pytest") + 1] == "tests"
    assert "not slow and not live_provider and not e2e" in argv


def test_shards_split_the_test_files_without_dropping_any() -> None:
    from tests.conftest import shard_files

    files = {f"tests/area_{area}/test_{number}.py" for area in "abc" for number in range(7)}
    shards = [shard_files(files, f"{index}/3") for index in (1, 2, 3)]

    assert set().union(*shards) == files
    assert sum(len(shard) for shard in shards) == len(files)
    assert max(map(len, shards)) - min(map(len, shards)) <= 1
    with pytest.raises(ValueError):
        shard_files(files, "4/3")


def test_shards_take_the_heavy_files_apart_so_they_finish_together() -> None:
    from tests.conftest import shard_files

    weights = {"tests/a/test_big.py": 300.0, "tests/a/test_big2.py": 290.0, "tests/b/test_mid.py": 150.0}
    weights |= {f"tests/c/test_{number}.py": 10.0 for number in range(30)}
    files = set(weights) | {"tests/d/test_new.py"}

    shards = [shard_files(files, f"{index}/3", weights) for index in (1, 2, 3)]
    loads = [sum(weights.get(path, 10.0) for path in shard) for shard in shards]

    assert set().union(*shards) == files
    assert sum(len(shard) for shard in shards) == len(files)
    assert all(len({"tests/a/test_big.py", "tests/a/test_big2.py"} & shard) <= 1 for shard in shards)
    assert max(loads) - min(loads) <= 10.0


def test_browser_smoke_shards_run_every_spec_once(monkeypatch) -> None:
    def shard_specs(shard: str) -> list[str]:
        monkeypatch.setenv("ROW_BOT_TEST_SHARD", shard)
        (spec,) = matrix.commands_for_tier("browser-smoke")
        return [arg for arg in spec.argv if arg.endswith(r"\.spec\.ts")]

    first, second = shard_specs("1/2"), shard_specs("2/2")
    monkeypatch.delenv("ROW_BOT_TEST_SHARD")
    (whole,) = matrix.commands_for_tier("browser-smoke")

    assert sorted(first + second) == sorted(arg for arg in whole.argv if arg.endswith(r"\.spec\.ts"))
    assert not set(first) & set(second)
    with pytest.raises(ValueError):
        shard_specs("3/2")


def test_browser_smoke_shards_finish_together_and_a_new_spec_moves_no_other() -> None:
    weights = {"long": 200.0, "longer": 210.0, "middle": 120.0} | {f"short-{number}": 10.0 for number in range(20)}
    specs = tuple(sorted(weights))

    def shards(names: tuple[str, ...]) -> list[set[str]]:
        return [set(matrix.smoke_shard(f"{index}/3", names, weights)) for index in (1, 2, 3)]

    before, after = shards(specs), shards(("brand-new", *specs))
    loads = [sum(weights[spec] for spec in shard) for shard in before]

    assert max(loads) - min(loads) <= 10.0
    assert [shard - {"brand-new"} for shard in after] == before
    assert sum("brand-new" in shard for shard in after) == 1


def test_the_browser_times_come_from_the_jobs_logs() -> None:
    from scripts.shard_weights import browser_weights

    def log(seconds: float) -> str:
        return "\n".join([
            "2026-12-28T00:00:00.0000000Z   start [chromium-desktop] › tests/browser/shell.spec.ts:5 › opens",
            "2026-12-28T00:00:01.0000000Z \x1b[32m  ✓  1 \x1b[39m[chromium-desktop] › tests/browser/shell.spec.ts:5:1"
            f" › opens (twice) \x1b[2m({seconds}s)\x1b[22m",
            "2026-12-28T00:00:02.0000000Z   ✓  2 [chromium-desktop] › tests/browser/shell.spec.ts:9:1 › closes (500ms)",
            "2026-12-28T00:01:02.0000000Z   ✓  3 [chromium-desktop] › tests/browser/learning.spec.ts:9:1 › on (1.5m)",
            "2026-12-28T00:01:02.0000000Z   ✓  4 [chromium-phone] › tests/browser/learning.spec.ts:9:1 › on (20.0s)",
        ])

    # The middle of three runs: one slow runner doesn't count.
    assert browser_weights([log(3), log(4), log(30)]) == {"learning": 90.0, "shell": 4.5}


@pytest.mark.parametrize("engine", ["firefox", "webkit"])
def test_the_weekly_engines_run_every_spec_once_in_their_shards(monkeypatch, engine: str) -> None:
    def specs(spec) -> list[str]:
        return [arg for arg in spec.argv if arg.endswith(r"\.spec\.ts")]

    shards = []
    for shard in ("1/3", "2/3", "3/3"):
        monkeypatch.setenv("ROW_BOT_TEST_SHARD", shard)
        (spec,) = matrix.commands_for_tier(f"browser-{engine}")
        assert f"--project={engine}-desktop" in spec.argv
        shards.append(specs(spec))
    monkeypatch.delenv("ROW_BOT_TEST_SHARD")
    (whole,) = matrix.commands_for_tier(f"browser-{engine}")

    assert sorted(sum(shards, [])) == sorted(specs(whole))
    assert len(set(sum(shards, []))) == len(specs(whole))
    assert all(shards)


def test_a_browser_tier_refuses_a_spec_that_no_set_runs(tmp_path, monkeypatch, capsys) -> None:
    ran: list[str] = []
    monkeypatch.setattr(matrix, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(matrix, "run_commands", lambda commands, **_: ran.extend(spec.name for spec in commands) or 0)
    specs = tmp_path / "frontend/tests/browser"
    specs.mkdir(parents=True)
    for name in ("shell", "compact", "brand-new"):  # in the smoke, in a window of its own, in no set
        (specs / f"{name}.spec.ts").touch()

    assert matrix.main(["browser-smoke"]) != 0 and ran == []
    refusal = capsys.readouterr().err
    assert "brand-new" in refusal and "shell" not in refusal and "compact" not in refusal

    assert matrix.main(["contracts"]) == 0, "other tiers don't run browser specs"
    (specs / "brand-new.spec.ts").unlink()
    assert matrix.main(["browser-smoke"]) == 0 and "browser-smoke" in ran


def test_changed_tier_selects_tests_by_convention(tmp_path) -> None:
    for folder in ("tests/subsystem/providers", "tests/integration/providers"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "tests/subsystem/workflows").mkdir(parents=True)
    (tmp_path / "tests/subsystem/workflows/test_tasks_recovery.py").touch()
    (tmp_path / "tests/test_goal_mode.py").touch()

    paths = matrix.changed_test_paths([
        "src/row_bot/providers/runtime.py", "src/row_bot/tasks.py", "tests/test_goal_mode.py",
        "src/row_bot/unmapped/module.py", "README.md",
    ], root=tmp_path)

    assert paths == ["tests/subsystem/providers", "tests/integration/providers",
                     "tests/subsystem/workflows/test_tasks_recovery.py", "tests/test_goal_mode.py"]


@pytest.mark.parametrize(("changed", "commands", "tests"), [
    ("tests/subsystem/plugins/test_new.py", ["ruff-safety"], ["test_platform_marker.py"]),
    ("tests\\helpers\\fakes.py", ["ruff-safety"], ["test_platform_marker.py"]),
    ("src/row_bot/secret_store.py", ["ruff-safety", "ruff-deserialization", "client-platform-boundaries"],
     ["test_platform_marker.py", "test_backend_text_encoding.py"]),
    ("src/row_bot/api/v1/schemas.py",
     ["ruff-safety", "ruff-deserialization", "client-platform-boundaries", "client-platform-contracts"],
     ["test_platform_marker.py", "test_backend_text_encoding.py"]),
    ("uv.lock", ["lock-check", "requirements-check", "dependency-requirements"], []),
    (".github/workflows/ci.yml", [], ["installers", "test_test_matrix_runner.py"]),
    ("README.md", [], []),
])
def test_changed_tier_runs_the_quick_checks_a_change_can_fail_anywhere(changed, commands, tests) -> None:
    """A test file that newly used the secret store passed `changed`, and only CI said its marker was missing."""
    specs = matrix.commands_for_tier("changed", [changed])
    paths = [arg for spec in specs if spec.name == "changed-tests" for arg in spec.argv]

    assert [spec.name for spec in specs if spec.name != "changed-tests"] == commands
    whole_tree = [Path(test).name for _, group in matrix.WHOLE_TREE_TESTS for test in group]
    assert [Path(path).name for path in paths if Path(path).name in whole_tree] == tests


def _fake_client_checks(tmp_path, monkeypatch, returncode: int):
    """The client checks with every command answered *returncode*, and the calls they make."""
    import scripts.run_client_checks as client

    frontend = tmp_path / "frontend"
    compiler = frontend / "node_modules/typescript/bin/tsc"
    compiler.parent.mkdir(parents=True)
    compiler.touch()
    monkeypatch.setattr(client, "FRONTEND", frontend)
    monkeypatch.setattr(client.shutil, "which", lambda _name: "fixture-node")
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, returncode)

    monkeypatch.setattr(client.subprocess, "run", run)
    return client, calls


def test_the_nightly_runs_the_clients_unit_tests_a_week_and_two_months_ahead(tmp_path, monkeypatch) -> None:
    client, calls = _fake_client_checks(tmp_path, monkeypatch, 0)
    specs = matrix.commands_for_tier("client-ahead")

    assert [client.main(list(spec.argv[2:])) for spec in specs] == [0, 0]
    assert [kwargs["env"]["SHIFT_DAYS"] for _argv, kwargs in calls] == ["60", "7"]
    assert all("node_modules/vitest/vitest.mjs" in argv for argv, _kwargs in calls)  # The unit tests alone.
    # A pull request keeps today's clock.
    assert not any(spec in matrix.commands_for_tier("pr") for spec in specs)


def test_client_checks_never_install_and_fail_fast(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("VITE_ENABLE_FIXTURES", "1")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://invalid.example")
    client, calls = _fake_client_checks(tmp_path, monkeypatch, 7)
    assert client.main([]) == 7
    assert len(calls) == 1
    assert "VITE_ENABLE_FIXTURES" not in calls[0][1]["env"]
    assert not any(key.startswith("OTEL_") for key in calls[0][1]["env"])
    assert not any("install" in argument or "npm" in argument for command in client.check_commands() for argument in command)
    assert len(client.check_commands(True)) < len(client.check_commands())


def test_changed_files_include_committed_worktree_and_untracked_changes(monkeypatch) -> None:
    outputs = {
        ("git", "diff", "--name-only", "origin/main...HEAD"): "committed.py\nshared.py\n",
        ("git", "diff", "--name-only", "HEAD"): "working.py\nshared.py\n",
        ("git", "ls-files", "--others", "--exclude-standard"): "untracked.py\n",
    }

    def fake_run(argv, **_kwargs):
        return subprocess.CompletedProcess(argv, 0, stdout=outputs[tuple(argv)], stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    assert matrix.changed_files_from_git("origin/main") == [
        "committed.py",
        "shared.py",
        "working.py",
        "untracked.py",
    ]


def test_dry_run_main_does_not_execute(monkeypatch, capsys) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *_args, **_kwargs: pytest.fail("dry-run should not execute commands"))

    assert matrix.main(["contracts", "--dry-run"]) == 0
    assert "tests/contracts" in capsys.readouterr().out


def test_run_commands_stops_on_first_failure(monkeypatch) -> None:
    calls = []

    def fake_run(argv, **_kwargs):
        calls.append(tuple(argv))
        return subprocess.CompletedProcess(argv, 7)

    monkeypatch.setattr(subprocess, "run", fake_run)

    code = matrix.run_commands([matrix.COMMANDS["contracts"], matrix.COMMANDS["subsystem"]], continue_on_failure=False)

    assert code == 7
    assert len(calls) == 1
