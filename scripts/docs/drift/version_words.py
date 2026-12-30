"""C12: what the docs say about versions agrees with ``src/row_bot/version.py`` and What's New.

The docs home's "These pages describe Row-Bot X." names the version in ``version.py`` (``cut_release.py``
stamps it). What's New covers that release or the next one: its title's version is not older than
``version.py``'s (between releases the docs describe what is coming). A link to What's New whose words
name a version names What's New's.
"""

from __future__ import annotations

import re

from scripts.docs.drift.common import DOCS_ROOT, ROOT, Finding, pages

CHECK = "version-words"
WHATS_NEW = DOCS_ROOT / "getting-started" / "whats-new.mdx"
DESCRIBES = re.compile(r"These pages describe Row-Bot (\d+\.\d+(?:\.\d+)?(?:[-.\w]*)?)\.")
LINK = re.compile(r"\[([^\]]*?(\d+\.\d+(?:\.\d+)?)[^\]]*)\]\((/docs/getting-started/whats-new)[^)]*\)", re.I)


def released() -> str:
    text = (ROOT / "src" / "row_bot" / "version.py").read_text(encoding="utf-8")
    return re.search(r"""__version__\s*=\s*["']([^"']+)["']""", text).group(1)


def whats_new_version() -> str:
    text = WHATS_NEW.read_text(encoding="utf-8")
    title = re.search(r"""^title:\s*["']?What's new in (\d+\.\d+(?:\.\d+)?)""", text, re.M | re.I)
    return title.group(1) if title else ""


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version)[:3])


def check() -> list[Finding]:
    version = released()
    news = whats_new_version()
    findings = []
    if not news:
        findings.append(Finding(CHECK, "getting-started/whats-new.mdx", 1, "title", "its title doesn't name a version"))
    elif _key(news)[:2] < _key(version)[:2]:
        findings.append(Finding(CHECK, "getting-started/whats-new.mdx", 1, f"What's new in {news}",
                                f"older than the release, {version}"))
    for page in pages():
        for match in DESCRIBES.finditer(page.raw):
            if match.group(1) != version:
                line = page.raw.count("\n", 0, match.start()) + 1
                findings.append(Finding(CHECK, page.rel, line, match.group(0), f"version.py says {version}"))
        for match in LINK.finditer(page.text):
            if news and _key(match.group(2)) != _key(news):
                findings.append(Finding(CHECK, page.rel, page.line_of(match.start()), match.group(1),
                                        f"What's New is about {news}"))
    return findings
