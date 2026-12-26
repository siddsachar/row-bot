"""The docs' promises to the person about safety, privacy and their data.

These sentences are user-facing safety contracts, so their words are held here. Everything else the docs
say about the app (Settings paths, labels, commands, options, variables, screenshot targets) is checked
against the code by the docs drift checks (``scripts/docs/drift``), not by pinning the pages' wording.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs-site" / "docs"

PROMISES = {
    # Remote access never reaches into the person's network setup by itself, and says what is exposed.
    ROOT / "README.md": [
        "never installs Tailscale, signs in, enables Funnel",
        "Plain HTTP is unencrypted",
        "Back up the complete active `ROW_BOT_DATA_DIR`",
    ],
    ROOT / "installer" / "README.md": ["does not bundle or install Tailscale"],
    DOCS / "operations" / "remote-access.mdx": [
        "does not install Tailscale",
        "only loopback connections from the local Tailscale proxy are trusted",
        "Do not fix this by trusting a broad network.",
        "expires after 10 minutes",
    ],
    # A container keeps its data and keys only as the person is told, and fails closed.
    DOCS / "operations" / "docker.mdx": [
        "not recoverable unless you have a tested backup",
        "matching pre-upgrade data backup",
        "invalid or changed key fails closed",
        "do not expose 8080",
        "neither contains nor controls the host Tailscale CLI",
        "Developer Studio's container mode is unavailable and fails closed",
        "must not mount the host Docker socket",
        "not a silent fallback from a requested Docker workspace",
    ],
    # Documents and memories stay on the computer unless the person chooses otherwise.
    DOCS / "settings" / "documents.mdx": ["cloud embedding provider is opt-in"],
}

# Things Row-Bot doesn't do, which the self-hosting guide must never claim.
UNMADE_CLAIMS = (
    "supports multiple users",
    "highly available",
    "automatically backs up",
    "automatically updates",
    "signed container image",
    "includes an sbom",
    "slsa provenance",
    "certified vulnerability-free",
)


@pytest.mark.parametrize(
    ("page", "promise"),
    [(page, promise) for page, promises in PROMISES.items() for promise in promises],
    ids=lambda value: value.name if isinstance(value, Path) else value[:40],
)
def test_the_docs_keep_their_safety_and_privacy_promises(page: Path, promise: str) -> None:
    assert promise in page.read_text(encoding="utf-8")


def test_the_self_hosting_guide_claims_nothing_row_bot_does_not_do() -> None:
    guide = (DOCS / "operations" / "docker.mdx").read_text(encoding="utf-8").lower()

    assert [claim for claim in UNMADE_CLAIMS if claim in guide] == []


DOCKER = DOCS / "operations" / "docker.mdx"
OPEN_TO_ALL = ("0.0.0.0/0", "::/0")


def _section(page: Path, heading: str) -> str:
    text = page.read_text(encoding="utf-8")
    start = text.index(f"\n## {heading}\n")
    end = text.find("\n## ", start + 1)
    return text[start:] if end < 0 else text[start:end]


def _commands(text: str) -> list[list[str]]:
    """The shell commands in a page's bash blocks, a continued line joined, each split as the shell would."""

    commands = []
    for block in re.findall(r"```bash\n(.*?)```", text, re.S):
        for line in block.replace("\\\n", " ").splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                commands.append(shlex.split(line))
    return commands


def _tar_steps(command: list[str]) -> list[list[str]]:
    """The tar commands a helper container's `sh -c` script runs."""

    script = command[command.index("-c") + 1] if "-c" in command else ""
    return [shlex.split(step) for step in script.split(";") if step.strip().startswith("tar ")]


def _helpers(text: str) -> list[list[str]]:
    return [command for command in _commands(text) if command[:2] == ["docker", "run"]]


def _volumes_from(command: list[str]) -> str:
    return command[command.index("--volumes-from") + 1]


def test_the_docker_backup_archives_the_data_and_its_key_from_the_stopped_volumes_read_only() -> None:
    backup = _section(DOCKER, "Consistent Offline Backup").split("Test a restore")[0]
    commands = _commands(backup)
    (helper,) = _helpers(backup)
    steps = {tuple(step[1:3]): step for step in _tar_steps(helper)}

    # Both archives: the data, and the key that unlocks its saved secrets.
    assert steps[("-C", "/data")][3:] == ["-czf", "/backup/data.tar.gz", "."]
    assert steps[("-C", "/run/secrets")][3:] == ["-czf", "/backup/secrets.tar.gz", "ROW_BOT_SECRET_STORE_KEY"]
    # From the service's own volumes, read-only, with no network, while it is stopped.
    assert _volumes_from(helper).endswith(":ro")
    assert helper[helper.index("--network") + 1] == "none"
    stop = commands.index(["docker", "compose", "-f", "compose.yaml", "stop", "row-bot"])
    start = commands.index(["docker", "compose", "-f", "compose.yaml", "start", "row-bot"])
    assert stop < commands.index(helper) < start


def test_the_docker_restore_puts_each_archive_back_in_its_place_in_a_separate_project() -> None:
    restore = "Test a restore" + _section(DOCKER, "Consistent Offline Backup").split("Test a restore")[1]
    helpers = _helpers(restore)
    extracted = {
        (_volumes_from(helper), tuple(step[1:5])) for helper in helpers for step in _tar_steps(helper)
    }

    assert extracted == {
        ("${restore_app_container}", ("-C", "/data", "-xzf", "/backup/data.tar.gz")),
        ("${restore_init_container}", ("-C", "/run/secrets", "-xzf", "/backup/secrets.tar.gz")),
    }
    # The backup is only read, and every Compose command works on the restore project, never the live one.
    assert all("readonly" in helper[helper.index("--mount") + 1].split(",") for helper in helpers)
    compose = [line for line in re.findall(r"```bash\n(.*?)```", restore, re.S)[0].splitlines() if "docker compose" in line]
    assert compose and all("--project-name row-bot-restore" in line for line in compose)
    for name in ("restore_app_container", "restore_init_container"):
        assert re.search(rf'{name}="\$\(docker compose --project-name row-bot-restore ', restore)


def test_the_docker_guide_never_copies_the_data_volume_with_compose_cp_and_says_why() -> None:
    guide = DOCKER.read_text(encoding="utf-8")

    assert "do not use `docker compose cp` for the complete `/data` tree because" in guide
    copies = [command for command in _commands(guide) if "cp" in command and "compose" in command]
    assert not [command for command in copies if any("/data" in part for part in command)]


def test_the_trusted_proxy_setting_is_loopback_where_the_guides_set_it_and_never_open_to_all() -> None:
    assignments = {
        page.relative_to(DOCS).as_posix(): re.findall(r"ROW_BOT_TRUSTED_PROXY_CIDRS='?\"?([^\s`'\"]+)", page.read_text(encoding="utf-8"))
        for page in DOCS.rglob("*.mdx")
    }

    for guide in ("operations/docker.mdx", "operations/remote-access.mdx"):
        assert "127.0.0.1/32" in assignments[guide]
    assert {
        page: values for page, values in assignments.items()
        if any(wide in value for value in values for wide in OPEN_TO_ALL)
    } == {}
