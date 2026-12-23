"""Validate the public docs source before building or publishing."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from scripts.docs.capture_real_ui_screenshots import (  # noqa: E402
    OUTPUT_ROOT,
    SCREENSHOT_POLICY_FIELDS,
    _apply_screenshot_policies,
    _capture_target_problems,
    _validate_image,
)
from scripts.docs.collect_inventory import build_inventory  # noqa: E402
from scripts.docs.generate_mdx import check_pages, render_pages  # noqa: E402
from scripts.docs.schemas import public_route_for_doc  # noqa: E402


DOCS_SITE = ROOT / "docs-site"
DOCS_ROOT = DOCS_SITE / "docs"
METADATA_ROOT = ROOT / "docs-content" / "metadata"
PUBLISHED_SCREENSHOT_ROOT = ROOT / "docs" / "img" / "screenshots" / "real-ui"

SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"ghp_[A-Za-z0-9_]{16,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"BEGIN (?:RSA |OPENSSH |EC |)PRIVATE KEY"),
    re.compile(r"C:\\Users\\"),
    re.compile(r"/Users/[^/\s]+"),
]
# The Linux install lives in the home folder's XDG `.local` (`~/.local/share`,
# `~/.local/bin`, systemd's `%h/.local/bin`); any other `.local/` is the
# checkout's private folder.
HOME_DOT_LOCAL = re.compile(r"(?:~|\$HOME|%h)/\.local/")


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return data


def _split_frontmatter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    data: dict[str, str] = {}
    for line in text[3:end].splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        data[key.strip()] = value.strip().strip('"').strip("'")
    return data, text[end + 4 :]


def _doc_pages() -> list[Path]:
    return sorted(DOCS_ROOT.rglob("*.md")) + sorted(DOCS_ROOT.rglob("*.mdx"))


def _doc_routes() -> dict[str, Path]:
    return {public_route_for_doc(path, DOCS_ROOT): path for path in _doc_pages()}


def _route_exists(route: str, routes: dict[str, Path]) -> bool:
    normalized = str(route or "").strip()
    if not normalized:
        return False
    variants = {normalized, normalized.rstrip("/"), normalized.rstrip("/") + "/"}
    return any(variant in routes for variant in variants)


def _relative(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def _scan_text(path: Path, text: str) -> list[str]:
    errors: list[str] = []
    rel = _relative(path)
    if ".local/" in HOME_DOT_LOCAL.sub("", text.replace("\\", "/")):
        errors.append(f"{rel} references .local")
    lowered = text.lower()
    normalized = text.replace("\\", "/")
    if "/docs-mode/" in lowered or "docs-mode screenshot" in lowered or "docs mode screenshot" in lowered:
        errors.append(f"{rel} references forbidden docs-mode screenshot text")
    if "img/screenshots/generated" in normalized or "screenshots/generated" in normalized:
        errors.append(f"{rel} references the fake generated screenshot directory")
    forbidden_public_phrases = [
        "nicegui",
        "capture mode",
        "docs capture",
        "docs-mode",
        "route metadata",
        "source inventory",
        "fake demo",
        "seeded safe demo",
        "setup_complete",
        "replacement screenshot",
        "captured from the app",
    ]
    if path.is_relative_to(DOCS_ROOT) or path.name in {"llms.txt", "llms-full.txt"}:
        for phrase in forbidden_public_phrases:
            if phrase in lowered:
                errors.append(f"{rel} contains internal public-docs wording: {phrase}")
        if "app shell" in lowered:
            errors.append(f"{rel} uses App Shell terminology")
    for pattern in SECRET_PATTERNS:
        if pattern.search(text):
            errors.append(f"{rel} contains blocked secret/path pattern: {pattern.pattern}")
    return errors


def _scan_files(paths: list[Path]) -> list[str]:
    errors: list[str] = []
    for path in paths:
        if path.exists() and path.is_file():
            errors.extend(_scan_text(path, path.read_text(encoding="utf-8", errors="replace")))
    return errors


def _validate_required_files(errors: list[str]) -> None:
    required_files = [
        DOCS_SITE / "package.json",
        DOCS_SITE / "docusaurus.config.ts",
        DOCS_SITE / "sidebars.ts",
        DOCS_SITE / "static" / "CNAME",
        DOCS_ROOT / "index.mdx",
        METADATA_ROOT / "ui_surfaces.yml",
        METADATA_ROOT / "settings.yml",
        METADATA_ROOT / "home_tabs.yml",
        METADATA_ROOT / "dialogs.yml",
        METADATA_ROOT / "screenshots.yml",
        METADATA_ROOT / "screenshot_policies.yml",
        METADATA_ROOT / "how_to_guides.yml",
    ]
    for path in required_files:
        if not path.exists():
            errors.append(f"Missing required docs file: {_relative(path)}")
    if not _doc_pages():
        errors.append("No docs pages found under docs-site/docs")
    cname = DOCS_SITE / "static" / "CNAME"
    if cname.exists() and cname.read_text(encoding="utf-8").strip() != "row-bot.ai":
        errors.append("docs-site/static/CNAME must contain row-bot.ai")


def _validate_generated_pages(errors: list[str]) -> None:
    # The generated reference pages are refreshed when docs are published (scripts/docs/publish.py, at a
    # release), not in each pull request, so only a publish checks they're current.
    if os.environ.get("ROW_BOT_DOCS_PUBLISH", "").lower() not in {"1", "true"}:
        return
    try:
        inventory = build_inventory()
    except (OSError, ValueError) as exc:
        errors.append(f"Could not collect the docs inventory: {exc}")
        return
    errors.extend(check_pages(render_pages(inventory)))


def _validate_metadata(errors: list[str]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    surfaces = _load_yaml(METADATA_ROOT / "ui_surfaces.yml").get("surfaces", {})
    screenshots = _load_yaml(METADATA_ROOT / "screenshots.yml").get("screenshots", {})
    screenshot_policies = _load_yaml(
        METADATA_ROOT / "screenshot_policies.yml"
    ).get("screenshots", {})
    settings = _load_yaml(METADATA_ROOT / "settings.yml").get("pages", {})
    home_tabs = _load_yaml(METADATA_ROOT / "home_tabs.yml").get("tabs", {})
    guides = _load_yaml(METADATA_ROOT / "how_to_guides.yml").get("guides", {})
    if not isinstance(surfaces, dict):
        errors.append("ui_surfaces.yml surfaces must be a mapping")
        surfaces = {}
    required_surface_fields = {
        "title",
        "app_route",
        "state",
        "scenario",
        "docs_page",
        "capture_type",
        "status",
        "source_files",
    }
    for surface_id, surface in surfaces.items():
        if not isinstance(surface, dict):
            errors.append(f"UI surface {surface_id} must be a mapping")
            continue
        for field in sorted(required_surface_fields - set(surface)):
            errors.append(f"UI surface {surface_id} is missing {field}")
        if surface.get("capture_type") not in {"automated", "manual"}:
            errors.append(f"UI surface {surface_id} capture_type must be automated or manual")
        if surface.get("status") not in {"ready", "missing"}:
            errors.append(f"UI surface {surface_id} status must be ready or missing")
        has_image = bool(surface.get("screenshot_id"))
        has_reason = bool(surface.get("no_image_reason"))
        if has_image == has_reason:
            errors.append(
                f"UI surface {surface_id} must have exactly one screenshot_id or no_image_reason"
            )
    if not isinstance(screenshots, dict):
        errors.append("screenshots.yml screenshots must be a mapping")
        screenshots = {}
    if not isinstance(screenshot_policies, dict):
        errors.append("screenshot_policies.yml screenshots must be a mapping")
        screenshot_policies = {}
    for screenshot_id, policy in screenshot_policies.items():
        if screenshot_id not in screenshots:
            errors.append(
                f"Screenshot policy references unknown screenshot {screenshot_id}"
            )
        if not isinstance(policy, dict):
            errors.append(f"Screenshot policy {screenshot_id} must be a mapping")
            continue
        unknown_fields = sorted(set(policy) - SCREENSHOT_POLICY_FIELDS)
        if unknown_fields:
            errors.append(
                f"Screenshot policy {screenshot_id} has unknown fields: {unknown_fields}"
            )
    screenshots = _apply_screenshot_policies(screenshots, screenshot_policies)
    if not isinstance(settings, dict):
        errors.append("settings.yml pages must be a mapping")
        settings = {}
    if not isinstance(home_tabs, dict):
        errors.append("home_tabs.yml tabs must be a mapping")
        home_tabs = {}
    if not isinstance(guides, dict):
        errors.append("how_to_guides.yml guides must be a mapping")
        guides = {}
    return surfaces, screenshots, settings, home_tabs, guides


def _validate_routes(errors: list[str], settings: dict[str, Any], home_tabs: dict[str, Any], guides: dict[str, Any]) -> None:
    routes = _doc_routes()
    for guide_id, guide in guides.items():
        route = str((guide or {}).get("route") or "")
        if not _route_exists(route, routes):
            errors.append(f"Guide {guide_id} route does not exist: {route}")
    for page, meta in settings.items():
        meta = meta if isinstance(meta, dict) else {}
        route = str(meta.get("docs_route") or "")
        if not _route_exists(route, routes):
            errors.append(f"Settings page {page} docs_route does not exist: {route}")
        if not meta.get("description"):
            errors.append(f"Settings page {page} is missing description")
    for tab, meta in home_tabs.items():
        meta = meta if isinstance(meta, dict) else {}
        route = str(meta.get("docs_route") or "")
        if not _route_exists(route, routes):
            errors.append(f"Home tab {tab} docs_route does not exist: {route}")
        if not meta.get("title"):
            errors.append(f"Home tab {tab} is missing title")
    for path in _doc_pages():
        meta, _body = _split_frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        if not meta.get("title"):
            errors.append(f"{_relative(path)} missing frontmatter title")
        if not meta.get("description"):
            errors.append(f"{_relative(path)} missing frontmatter description")


def _metadata_sources() -> list[tuple[str, str, str]]:
    """(metadata file, owner, repository path) for every source named in metadata."""

    sources: list[tuple[str, str, str]] = []
    listed = [
        ("ui_surfaces.yml", "surfaces", "source_files"),
        ("how_to_guides.yml", "guides", "sources"),
        ("dialogs.yml", "dialogs", "source"),
        ("home_tabs.yml", "tabs", "source"),
    ]
    for filename, section, field in listed:
        entries = _load_yaml(METADATA_ROOT / filename).get(section, {})
        for owner, meta in (entries.items() if isinstance(entries, dict) else []):
            value = meta.get(field) if isinstance(meta, dict) else None
            for source in value if isinstance(value, list) else [value] if value else []:
                sources.append((filename, str(owner), str(source)))
    return sources


def _validate_source_paths(errors: list[str]) -> None:
    for filename, owner, source in _metadata_sources():
        # Strip an anchor or symbol suffix and a trailing directory glob.
        path = source.split("#", 1)[0].removesuffix("/**").rstrip("/")
        if not path or not (ROOT / path).exists():
            errors.append(f"{filename} {owner} names a source that does not exist: {source}")


def _validate_screenshots(errors: list[str], surfaces: dict[str, Any], screenshots: dict[str, Any]) -> None:
    referenced = set()
    for surface_id, surface in surfaces.items():
        screenshot_id = str((surface or {}).get("screenshot_id") or "")
        if screenshot_id:
            referenced.add(screenshot_id)
            if screenshot_id not in screenshots:
                errors.append(f"Surface {surface_id} references unknown screenshot {screenshot_id}")

    docs_text = "\n".join(path.read_text(encoding="utf-8", errors="replace") for path in _doc_pages())
    component_ids = set(re.findall(r"<Screenshot\s+[^>]*id=\"([^\"]+)\"", docs_text, flags=re.DOTALL))

    for screenshot_id, screenshot in screenshots.items():
        if not isinstance(screenshot, dict):
            errors.append(f"Screenshot {screenshot_id} must be a mapping")
            continue
        if not screenshot.get("alt"):
            errors.append(f"Screenshot {screenshot_id} is missing alt text")
        route = str(screenshot.get("route") or "")
        if "/docs-mode/" in route or "/docs_mode/" in route:
            errors.append(f"Screenshot {screenshot_id} uses forbidden fake docs route: {route}")
        if "docs-site/static/img/screenshots/generated" in json.dumps(screenshot):
            errors.append(f"Screenshot {screenshot_id} references fake generated screenshot directory")
        surface = screenshot.get("surface")
        if surface and surface not in surfaces:
            errors.append(f"Screenshot {screenshot_id} references unknown surface {surface}")
        status = str(screenshot.get("status") or "")
        if status not in {"required", "deferred"}:
            errors.append(f"Screenshot {screenshot_id} status must be required or deferred")
        review_status = str(screenshot.get("review_status") or "")
        if review_status not in {"needs-review", "approved", "replace", "crop", "redact"}:
            errors.append(f"Screenshot {screenshot_id} review_status is invalid or missing")
        source = str(screenshot.get("source") or "")
        if source not in {"isolated-demo-data", "isolated-first-launch"}:
            errors.append(f"Screenshot {screenshot_id} source is invalid or missing")
        capture_policy = str(screenshot.get("capture_policy") or "automated")
        if capture_policy not in {"automated", "hand-curated"}:
            errors.append(f"Screenshot {screenshot_id} capture_policy is invalid")
        dimension_policy = str(screenshot.get("dimension_policy") or "viewport")
        if dimension_policy not in {"viewport", "flexible", "cropped"}:
            errors.append(f"Screenshot {screenshot_id} dimension_policy is invalid")
        curated_sha256 = str(screenshot.get("curated_sha256") or "").strip().lower()
        if capture_policy == "hand-curated":
            if dimension_policy != "flexible":
                errors.append(
                    f"Hand-curated screenshot {screenshot_id} must use flexible dimensions"
                )
            if not re.fullmatch(r"[0-9a-f]{64}", curated_sha256):
                errors.append(
                    f"Hand-curated screenshot {screenshot_id} must pin an approved SHA-256"
                )
        elif curated_sha256:
            errors.append(
                f"Automated screenshot {screenshot_id} cannot pin a curated SHA-256"
            )
        if dimension_policy == "flexible" and capture_policy != "hand-curated":
            errors.append(
                f"Flexible dimensions are reserved for hand-curated screenshot {screenshot_id}"
            )
        # A cropped shot is automated and cut to the part of the window its crop_selector names.
        has_crop = bool(str(screenshot.get("crop_selector") or "").strip())
        if dimension_policy == "cropped" and (capture_policy != "automated" or not has_crop):
            errors.append(
                f"Cropped screenshot {screenshot_id} must be automated and name a crop_selector"
            )
        if has_crop and dimension_policy != "cropped":
            errors.append(
                f"Screenshot {screenshot_id} has a crop_selector, so it needs dimension_policy cropped"
            )
        if not isinstance(screenshot.get("public_asset"), bool):
            errors.append(f"Screenshot {screenshot_id} public_asset must be true or false")
        for required_key in ("title", "output", "docs_pages"):
            if not screenshot.get(required_key):
                errors.append(f"Screenshot {screenshot_id} is missing {required_key}")
        errors.extend(
            f"Screenshot {screenshot_id} {problem}"
            for problem in _capture_target_problems(screenshot)
        )
        output = OUTPUT_ROOT / str(screenshot.get("output") or f"{screenshot_id}.png")
        if status == "deferred":
            if not screenshot.get("reason"):
                errors.append(f"Deferred screenshot {screenshot_id} is missing reason")
            if not screenshot.get("follow_up"):
                errors.append(f"Deferred screenshot {screenshot_id} is missing follow_up")
            if screenshot.get("public_asset"):
                errors.append(f"Deferred screenshot {screenshot_id} cannot be marked public_asset")
            if screenshot_id in component_ids:
                errors.append(f"Deferred screenshot {screenshot_id} is referenced by user-facing docs")
            continue
        errors.extend(f"Screenshot {screenshot_id}: {error}" for error in _validate_image(output, {"id": screenshot_id, **screenshot}))
        if capture_policy == "hand-curated":
            published_output = PUBLISHED_SCREENSHOT_ROOT / str(
                screenshot.get("output") or f"{screenshot_id}.png"
            )
            errors.extend(
                f"Published screenshot {screenshot_id}: {error}"
                for error in _validate_image(
                    published_output,
                    {"id": screenshot_id, **screenshot},
                )
            )
        if screenshot_id not in referenced:
            errors.append(f"Screenshot {screenshot_id} is not referenced by any UI surface")
        if not (screenshot.get("docs_pages") or screenshot_id in component_ids):
            errors.append(f"Screenshot {screenshot_id} is not used by docs pages or manifest docs_pages")
    for screenshot_id in component_ids:
        if screenshot_id not in screenshots:
            errors.append(f"Docs page references unknown Screenshot id {screenshot_id}")


def _validate_reference_links(errors: list[str]) -> None:
    reference_index = DOCS_ROOT / "reference" / "index.mdx"
    text = reference_index.read_text(encoding="utf-8", errors="replace") if reference_index.exists() else ""
    expected = [
        "tools",
        "providers",
        "settings",
        "settings-controls",
        "home-tabs",
        "channels",
        "skills",
        "mcp",
        "plugins",
        "data-storage",
        "safety-approvals",
        "environment-and-config",
        "cli",
        "screenshots",
    ]
    for slug in expected:
        if f"/docs/reference/generated/{slug}" not in text:
            errors.append(f"reference/index.mdx does not link generated category {slug}")


def _validate_llms(errors: list[str]) -> None:
    from scripts.docs.generate_llms_txt import generate

    with tempfile.TemporaryDirectory(prefix="row-bot-llms-") as tmp:
        out_dir = Path(tmp)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                generate(DOCS_ROOT, out_dir)
        except Exception as exc:
            errors.append(f"Could not generate LLM docs files: {exc}")
            return

        llms = out_dir / "llms.txt"
        full = out_dir / "llms-full.txt"
        expected = [
            ("docs-site/static/llms.txt", llms),
            ("docs-site/static/llms-full.txt", full),
            ("docs-site/static/docs/llms.txt", out_dir / "docs" / "llms.txt"),
            ("docs-site/static/docs/llms-full.txt", out_dir / "docs" / "llms-full.txt"),
        ]
        for rel, path in expected:
            if not path.exists() or path.stat().st_size < 100:
                errors.append(f"Missing or empty generated LLM docs file: {rel}")
            elif path.name in {"llms.txt", "llms-full.txt"}:
                errors.extend(_scan_text(path, path.read_text(encoding="utf-8", errors="replace")))
        if llms.exists():
            text = llms.read_text(encoding="utf-8", errors="replace")
            for route in _doc_routes():
                if route not in text:
                    errors.append(f"llms.txt missing route {route}")


def _validate_public_guardrails(errors: list[str]) -> None:
    marketing_files = [
        "docs/index.html",
        "docs/features.html",
        "docs/contact.html",
        "docs/architecture.html",
        "docs/research.html",
        "docs/404.html",
    ]
    for rel in marketing_files:
        path = ROOT / rel
        text = path.read_text(encoding="utf-8", errors="replace")
        if not re.search(r'href=["\'](?:/)?docs/?["\'][^>]*>\s*Docs\s*<', text, re.IGNORECASE):
            errors.append(f"{rel} is missing the public Docs navigation link")
        if rel != "docs/contact.html" and re.search(r"<form\b|formspree|fetch\(", text, re.IGNORECASE):
            errors.append(f"{rel} adds an unexpected form or submission endpoint")

    combined = "\n".join((ROOT / rel).read_text(encoding="utf-8") for rel in marketing_files)
    for forbidden_vendor in ("plausible", "segment.com", "mixpanel", "amplitude", "hotjar"):
        if forbidden_vendor in combined.lower():
            errors.append(f"Marketing pages include unapproved analytics vendor: {forbidden_vendor}")

    contact = (ROOT / "docs" / "contact.html").read_text(encoding="utf-8")
    if 'action="https://formspree.io/f/mwvagdzv"' not in contact:
        errors.append("docs/contact.html must retain the approved Formspree endpoint")
    for event_name in (
        "contact_submit",
        "contact_submit_error",
        "contact_discussions",
        "contact_issue",
        "contact_security",
    ):
        if event_name not in contact:
            errors.append(f"docs/contact.html is missing analytics distinction {event_name}")
    readme = ROOT / "README.md"
    if readme.exists():
        readme_text = readme.read_text(encoding="utf-8", errors="replace").lower()
        if "row-bot.ai/docs" not in readme_text:
            errors.append("README.md is missing the public documentation link")


def _validate_workflow(errors: list[str]) -> None:
    workflow = ROOT / ".github" / "workflows" / "docs.yml"
    text = workflow.read_text(encoding="utf-8", errors="replace") if workflow.exists() else ""
    lowered = text.lower()
    blocked = [
        "actions/deploy-pages",
        "peaceiris/actions-gh-pages",
        "github-pages",
        "pages: write",
        "id-token: write",
    ]
    for pattern in blocked:
        if pattern in lowered:
            errors.append(f"docs workflow contains deploy/publish behavior: {pattern}")


def _validate_pagefind(errors: list[str]) -> None:
    build_dir = DOCS_SITE / "build"
    if build_dir.exists() and not (build_dir / "pagefind").exists():
        errors.append("docs-site/build exists but Pagefind output is missing")


def _validate_secret_scans(errors: list[str]) -> None:
    paths = _doc_pages()
    paths.extend(
        [
            METADATA_ROOT / "screenshots.yml",
            METADATA_ROOT / "screenshot_policies.yml",
            ROOT / "docs-content" / "review-status.md",
        ]
    )
    paths.extend([DOCS_SITE / "static" / "llms.txt", DOCS_SITE / "static" / "llms-full.txt"])
    report = ROOT / "docs-build" / "reports" / "docs-real-ui-review.md"
    if report.exists():
        paths.append(report)
    errors.extend(_scan_files(paths))


def validate() -> list[str]:
    errors: list[str] = []
    _validate_required_files(errors)
    if errors:
        return errors

    try:
        surfaces, screenshots, settings, home_tabs, guides = _validate_metadata(errors)
    except Exception as exc:
        errors.append(f"Could not parse docs metadata: {exc}")
        return errors

    # The collector checks that settings.yml and home_tabs.yml cover exactly the
    # pages and tabs the React client defines.
    _validate_generated_pages(errors)
    _validate_routes(errors, settings, home_tabs, guides)
    _validate_source_paths(errors)
    _validate_screenshots(errors, surfaces, screenshots)
    _validate_reference_links(errors)
    _validate_llms(errors)
    _validate_public_guardrails(errors)
    _validate_workflow(errors)
    _validate_pagefind(errors)
    _validate_secret_scans(errors)
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate public docs source")
    parser.parse_args()
    errors = validate()
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print("Public docs validation passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
