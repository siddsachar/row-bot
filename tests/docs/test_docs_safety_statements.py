"""The docs' promises to the person about safety, privacy and their data.

These sentences are user-facing safety contracts, so their words are held here. Everything else the docs
say about the app (Settings paths, labels, commands, options, variables, screenshot targets) is checked
against the code by the docs drift checks (``scripts/docs/drift``), not by pinning the pages' wording.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs-site" / "docs"

PROMISES = {
    # Remote access never reaches into the person's network setup by itself, and says what is exposed.
    ROOT / "README.md": [
        "never installs Tailscale, signs in, enables Funnel",
        "Plain HTTP is unencrypted",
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
