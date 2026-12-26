"""C2: a control a how-to tells you to use is one the app shows.

The labels checked are the **bold** words right after an instruction ("choose **Connect**", "turn on
**Hands-off**") and every part of a bold path ("**Home › Monitor**"). Each must be text the app has: a
string in the client or the server (catalogs, messages), or the pieces around a `_placeholder_` or a
template such as ``Connect ${name}``. Settings paths are C1's, and a quoted message isn't a control.
Other products' buttons (Railway, Slack) are allowed by name in ``drift.yml``.
"""

from __future__ import annotations

import re

from scripts.docs.drift.common import Finding, app_shows, normalise, pages

CHECK = "ui-labels"
BOLD = re.compile(r"\*\*(?=\S)([^*\n]+?)\*\*")
INSTRUCTION = re.compile(
    r"\b(?:press|click|tap|choose|select|pick|open|turn on|turn off|switch on|switch off|toggle|tick|untick|"
    r"clear|go to|expand|hover over|type|enter)\s+(?:the\s+|its\s+|a\s+|an\s+)?$",
    re.I,
)
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
# Icons a page writes as a character: the + and ⋯ menus, ∞ (Keep going).
GAPS = {"", "+", "⋯", "…", "...", "⋮", "∞"}


def labels_in(text: str) -> list[tuple[int, str]]:
    """The bold labels a page's prose tells you to use, with their offsets."""

    found = []
    for match in BOLD.finditer(text):
        label = LINK.sub(r"\1", match.group(1)).strip()
        if "›" in label or INSTRUCTION.search(text[max(0, match.start() - 30):match.start()]):
            found.append((match.start(), label))
    return found


def missing(label: str) -> list[str]:
    """The parts of a label (split at ›) the app doesn't show."""

    if re.match(r"Settings\s*(›|->|→)|[\"']", normalise(label)):
        return []
    parts = [part.strip().rstrip(".:,;").strip() for part in normalise(label).split("›")]
    return [part for part in parts if part not in GAPS and not app_shows(part)]


def check() -> list[Finding]:
    findings = []
    for page in pages():
        for offset, label in labels_in(page.text):
            gone = missing(label)
            if gone:
                findings.append(Finding(CHECK, page.rel, page.line_of(offset), " › ".join(gone)))
    return findings
