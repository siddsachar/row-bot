"""Prepare Row-Bot release version bumps.

Usage:
    python scripts/cut_release.py 5.0.0

Rewrites every file that carries the release version. The Linux and macOS build
scripts, the generated docs reference pages and the release gate read the
version from src/row_bot/version.py, so they need no edit here. RELEASE_NOTES.md
gets the version's section, ending in a "For Hosts" section, when it has none.

It also refreshes what the release bundles: the app catalog (the MCP Registry snapshot and its
quality signals, then the directory checks), the published docs and the model capabilities.
While the app ships no catalog key, the catalog ships unsigned; --no-catalog keeps the one a release
candidate was tested with. With a key, signing it is the owner's own step afterwards
(scripts/catalog_pack.py), once per version, and a cut keeps a catalog already signed for its version.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VERSION_PATTERN = r"\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)\.\d+)?"

# Every file this script rewrites, relative to the repository root.
VERSION_FILES = (
    "src/row_bot/version.py",
    "installer/row_bot_setup.iss",
    "Start Row-Bot.command",
    ".github/workflows/release.yml",
    "installer/Row-Bot.app/Contents/Info.plist",
    ".github/ISSUE_TEMPLATE/bug_report.yml",
    "docs-site/src/components/Screenshot.tsx",
    "docs-site/docs/index.mdx",
    "RELEASE_NOTES.md",
)

# Every release says what changes for hosts that package the image; they act on it, and their users' pods
# update unattended (docs/RELEASING.md). The draft release's body is the version's section of RELEASE_NOTES.md.
FOR_HOSTS_HEADING = "### For Hosts"
FOR_HOSTS_PROMPT = ("TODO: breaking changes for hosts, a new recommended size or new host settings; "
                    'or "No changes for hosts."')


def _rewrite(path: Path, change: Callable[[str], str]) -> None:
    """Apply ``change`` to the file's text, keeping its line endings."""
    raw = path.read_bytes().decode("utf-8")
    crlf = "\r\n" in raw
    text = change(raw.replace("\r\n", "\n"))
    path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))


def _sub(path: Path, pattern: str, replacement: str, *, exactly_one: bool) -> None:
    def change(text: str) -> str:
        new_text, count = re.subn(pattern, replacement, text, count=1 if exactly_one else 0, flags=re.MULTILINE)
        if count < 1:
            raise SystemExit(f"Expected {'exactly one' if exactly_one else 'at least one'} match in {path}: {pattern}")
        return new_text

    _rewrite(path, change)


def replace_once(path: Path, pattern: str, replacement: str) -> None:
    _sub(path, pattern, replacement, exactly_one=True)


def replace_at_least_once(path: Path, pattern: str, replacement: str) -> None:
    _sub(path, pattern, replacement, exactly_one=False)


def add_release_notes_section(path: Path, version: str) -> None:
    """Give ``version`` a section at the top of RELEASE_NOTES.md, or a For Hosts section at the end of its own."""

    def change(text: str) -> str:
        lines = text.split("\n")
        release = re.compile(r"^##\s+v?\d")
        start = next((i for i, line in enumerate(lines) if re.match(rf"^##\s+v?{re.escape(version)}(\s|$)", line)),
                     None)
        if start is None:
            first = next((i for i, line in enumerate(lines) if release.match(line)), len(lines))
            section = [f"## v{version}", "", FOR_HOSTS_HEADING, "", FOR_HOSTS_PROMPT, "", "---", ""]
            return "\n".join(lines[:first] + section + lines[first:])
        end = next((i for i in range(start + 1, len(lines)) if release.match(lines[i])), len(lines))
        if any(line.strip().lower() == FOR_HOSTS_HEADING.lower() for line in lines[start:end]):
            return text
        while end > start + 1 and lines[end - 1].strip() in {"", "---"}:
            end -= 1
        return "\n".join(lines[:end] + ["", FOR_HOSTS_HEADING, "", FOR_HOSTS_PROMPT] + lines[end:])

    _rewrite(path, change)


def validate_version(version: str) -> None:
    if not re.fullmatch(VERSION_PATTERN, version):
        raise SystemExit("Version must look like 3.19.0 or 3.19.0-beta.1")


def bump(root: Path, version: str) -> None:
    validate_version(version)
    replace_once(root / "src" / "row_bot" / "version.py", r'__version__ = "[^"]+"', f'__version__ = "{version}"')
    replace_once(
        root / "installer" / "row_bot_setup.iss",
        r'#define MyAppVersion\s+"[^"]+"',
        f'#define MyAppVersion   "{version}"',
    )
    replace_once(
        root / "installer" / "row_bot_setup.iss",
        r'; Row-Bot v[^\r\n]+Inno Setup Script',
        f'; Row-Bot v{version} - Inno Setup Script',
    )
    replace_once(
        root / "Start Row-Bot.command",
        rf'^    ROW_BOT_VERSION="{VERSION_PATTERN}"$',
        f'    ROW_BOT_VERSION="{version}"',
    )
    replace_once(
        root / ".github" / "workflows" / "release.yml",
        rf'default: "{VERSION_PATTERN}"',
        f'default: "{version}"',
    )
    replace_at_least_once(
        root / ".github" / "workflows" / "release.yml",
        rf"inputs\.version \|\| '{VERSION_PATTERN}'",
        f"inputs.version || '{version}'",
    )
    for key in ("CFBundleVersion", "CFBundleShortVersionString"):
        replace_once(
            root / "installer" / "Row-Bot.app" / "Contents" / "Info.plist",
            rf"(<key>{key}</key>\s*<string>)[^<]+(</string>)",
            rf"\g<1>{version}\g<2>",
        )
    replace_once(
        root / ".github" / "ISSUE_TEMPLATE" / "bug_report.yml",
        rf'placeholder: v{VERSION_PATTERN}',  # A pre-release's suffix too, or a later cut would keep it.
        f'placeholder: v{version}',
    )
    # The docs site's screenshot URLs carry the release as a cache-busting query.
    replace_once(
        root / "docs-site" / "src" / "components" / "Screenshot.tsx",
        r"const SCREENSHOT_REVISION = '[^']+';",
        f"const SCREENSHOT_REVISION = '{version}';",
    )
    # The docs say which release they describe; the site published with the release says it.
    replace_once(
        root / "docs-site" / "docs" / "index.mdx",
        rf"^These pages describe Row-Bot {VERSION_PATTERN}\.$",
        f"These pages describe Row-Bot {version}.",
    )
    add_release_notes_section(root / "RELEASE_NOTES.md", version)


def github_token() -> str:
    """The token the signals are read with: GITHUB_TOKEN, or the GitHub CLI's. It only reads public repositories."""
    if token := os.environ.get("GITHUB_TOKEN", "").strip():
        return token
    try:
        found = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=False)  # noqa: S603, S607
    except OSError:
        return ""
    return found.stdout.strip() if found.returncode == 0 else ""


def catalog_is_signed(root: Path, version: str) -> bool:
    """Whether the catalog is already signed for this version, whole and recent enough to release."""
    return subprocess.run([sys.executable, str(root / "scripts" / "catalog_pack.py"), "verify", "--signed", "--version", version],  # noqa: S603
                          cwd=root, capture_output=True, check=False).returncode == 0


def refresh_catalog(root: Path, token: str) -> None:
    """The catalog this release ships: today's Registry, the signals for exactly those records, both without what
    Row-Bot leaves out, then the checks."""
    steps = (["build_mcp_registry_snapshot.py", "--sync", "--no-capture"], ["build_catalog_signals.py"],
             ["trim_catalog.py"], ["catalog_pack.py", "develop"], ["catalog_pack.py", "check"])
    for name, *arguments in steps:
        env = {**os.environ, "GITHUB_TOKEN": token} if name == "build_catalog_signals.py" else None
        subprocess.run([sys.executable, str(root / "scripts" / name), *arguments],  # noqa: S603
                       cwd=root, check=True, env=env)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Bump Row-Bot release version files.")
    parser.add_argument("version", help="New version, e.g. 5.0.0")
    parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    parser.add_argument("--no-docs", action="store_true",
                        help="Don't publish the docs site or refresh the bundled model capabilities now (run "
                             "scripts/docs/publish.py and scripts/refresh_model_capabilities.py before the release-prep PR)")
    parser.add_argument("--no-catalog", action="store_true",
                        help="Don't refresh the app catalog now (docs/RELEASING.md has the commands; the release "
                             "refuses one that is incomplete or more than 30 days old)")
    args = parser.parse_args(argv)
    version = args.version
    validate_version(version)
    signed = catalog_is_signed(args.root, version)
    refresh = not signed and not args.no_catalog
    token = github_token() if refresh else ""
    if refresh and not token:  # Before any file changes.
        raise SystemExit("The catalog's quality signals need GITHUB_TOKEN or `gh auth login`. To refresh the catalog "
                         "another way, pass --no-catalog and follow docs/RELEASING.md.")
    bump(args.root, version)
    if refresh:
        refresh_catalog(args.root, token)
    if not args.no_docs:
        # The docs site is published once per release, with the version it documents; the landing page isn't
        # touched (it changes by hand, after the release).
        subprocess.run([sys.executable, str(args.root / "scripts" / "docs" / "publish.py")],  # noqa: S603
                       cwd=args.root, check=True)
        # The release ships the latest models.dev catalogue, for when the live fetch fails.
        subprocess.run([sys.executable, str(args.root / "scripts" / "refresh_model_capabilities.py")],  # noqa: S603
                       cwd=args.root, check=True)

    print(f"Prepared release version {version}")
    print("Next steps (docs/RELEASING.md):")
    print(f"1. Write v{version}'s notes in RELEASE_NOTES.md, with its For Hosts section"
          + ("" if not args.no_docs else ", and run `python scripts/docs/publish.py` to publish the docs and "
                                          "`python scripts/refresh_model_capabilities.py` to refresh the model capabilities"))
    if signed:
        print("2. The app catalog is already signed for this version and is kept: sign it again only if a catalog file changes")
    else:
        print("2. " + ("Bring in this version's refreshed app catalog, or refresh it (docs/RELEASING.md)"
                       if args.no_catalog else "Look at what changed in the app catalog")
              + ". It ships unsigned while the app has no catalog key (docs/RELEASING.md)")
    print("3. Run `uv run python scripts/run_test_matrix.py pr` and open the release-prep PR (with the docs, the "
          "catalog files and src/row_bot/providers/model_capabilities.json)")
    print(f"4. After it merges and CI / ci-ok is green on the merge commit, tag it v{version},")
    print(f"   push the tag and run release.yml with version {version}")


if __name__ == "__main__":
    main()
