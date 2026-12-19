"""The page as the agent reads it: a short accessibility outline with stable refs.

Chromium's accessibility tree comes from Playwright's AI snapshot
(``aria_snapshot(mode="ai")``), whose refs (``e12``, ``f1e3`` in a frame)
belong to DOM nodes: a re-render or a new page renumbers them. Row-Bot gives
the agent its own refs instead, keyed by what a control is (its role, name
and which of the same it is), so a ref stays the same while the control
does, across re-renders and snapshots, and is resolved to the page's current
node at the moment of the action.

The outline drops unnamed layout containers and refs on things that can't be
acted on, and is cut at a size the model can afford: a longer page keeps the
part in view first (a dialog or a banner drawn over it before the rest), then
what follows it, so scrolling brings the rest.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Iterable

# Roles the agent acts on; other nodes keep their words but not a ref.
ACTIONABLE_ROLES = frozenset({
    "button", "link", "textbox", "searchbox", "combobox", "listbox", "option", "checkbox", "radio",
    "switch", "slider", "spinbutton", "tab", "menuitem", "menuitemcheckbox", "menuitemradio",
    "treeitem", "gridcell", "row", "cell", "columnheader", "img", "summary",
})
MAX_CHARS = 12_000
_DIALOG_ROLES = frozenset({"dialog", "alertdialog"})
_Box = tuple[float, float, float, float]  # left, top, width, height in the page's view
_LINE = re.compile(r"^(?P<indent>\s*)- (?P<body>.*)$")
_HEAD = re.compile(r'^(?P<role>[A-Za-z][\w-]*)(?: "(?P<name>(?:[^"\\]|\\.)*)")?(?P<rest>.*)$')
# A node whose name holds a colon ("Approvals: Ask") or another mark YAML reads: its whole head in single quotes.
_QUOTED = re.compile(r"^'(?P<head>(?:[^']|'')*)'(?P<after>:.*)?$")
_REF = re.compile(r" \[ref=(?P<ref>(?:f\d+)?e\d+)\]")
_POINTER = " [cursor=pointer]"
_BOX = re.compile(r" \[box=(?P<box>[-\d.,]+)\]")
# A card field's value never reaches the model: a filled one-time card (Link) or the person's own typing.
_CARD_FIELD = re.compile(r"card|cvc|cvv|csc|security code|expir|mm ?/ ?yy", re.IGNORECASE)
_DIGIT_RUN = re.compile(r"\d(?:[ -]?\d){12,18}")
HIDDEN = "[hidden]"


def _luhn(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def hide_card_numbers(text: str) -> str:
    """Every run of 13-19 digits that passes the card checksum, hidden."""

    return _DIGIT_RUN.sub(lambda run: HIDDEN if _luhn(re.sub(r"\D", "", run[0])) else run[0], text)


@dataclass(frozen=True)
class Node:
    """One node of the outline that has a page ref."""

    page_ref: str
    role: str
    name: str
    frame: str


@dataclass
class RefMap:
    """Row-Bot's refs for one tab, stable while the controls they name stay."""

    _by_key: dict[tuple[str, str, str, int], str] = field(default_factory=dict)
    _targets: dict[str, tuple[tuple[str, str, str, int], str | None]] = field(default_factory=dict)
    _next: int = 0

    def reset(self) -> None:
        self._by_key.clear()
        self._targets.clear()

    def assign(self, nodes: Iterable[Node]) -> dict[str, str]:
        """Our ref for each page ref in this snapshot; refs not seen now stay known but unresolved."""

        seen: dict[tuple[str, str, str], int] = {}
        current: dict[str, str] = {}
        for ref in self._targets:
            key, _ = self._targets[ref]
            self._targets[ref] = (key, None)
        for node in nodes:
            base = (node.frame, node.role, node.name)
            index = seen.get(base, 0)
            seen[base] = index + 1
            key = (*base, index)
            ours = self._by_key.get(key)
            if ours is None:
                self._next += 1
                ours = f"e{self._next}"
                self._by_key[key] = ours
            self._targets[ours] = (key, node.page_ref)
            current[node.page_ref] = ours
        return current

    def page_ref(self, ref: str) -> str | None:
        """The page's current ref for one of ours (None: not on the page in the last snapshot)."""

        entry = self._targets.get(str(ref or "").strip())
        return entry[1] if entry else None

    def describe(self, ref: str) -> tuple[str, str] | None:
        """(role, name) a ref was given for, even when it's gone from the page."""

        entry = self._targets.get(str(ref or "").strip())
        return (entry[0][1], entry[0][2]) if entry else None


def _unquote(name: str | None) -> str:
    return (name or "").replace('\\"', '"').replace("\\\\", "\\")


def _quote(name: str) -> str:
    return name.replace("\\", "\\\\").replace('"', '\\"')


def _split_suffix(rest: str) -> tuple[str, str]:
    """`` [level=1]: text`` → (`` [level=1]``, ``: text``): the colon outside brackets starts the suffix."""

    depth = 0
    for index, char in enumerate(rest):
        if char == "[":
            depth += 1
        elif char == "]":
            depth = max(0, depth - 1)
        elif char == ":" and depth == 0:
            return rest[:index].rstrip(), rest[index:]
    return rest.rstrip(), ""


def compact(raw: str, refs: RefMap, *, max_chars: int = MAX_CHARS,
            view: tuple[float, float] | None = None) -> tuple[str, int]:
    """(the outline with Row-Bot's refs, how many controls it names) for one AI snapshot. *view*: the width and
    height of the page in view, for a snapshot with boxes."""

    lines = str(raw or "").splitlines()
    parsed: list[tuple[int, str, str, str, str, str | None, bool]] = []  # indent, role, name, head, tail, page ref, in view
    nodes: list[Node] = []
    inside = _InView(view)
    places: list[tuple[int, str, _Box | None]] = []  # for each parsed line: indent, role, its box when in view
    for line in lines:
        match = _LINE.match(line)
        if not match:
            continue
        indent = len(match["indent"])
        body = match["body"]
        if quoted_head := _QUOTED.match(body):
            body = quoted_head["head"].replace("''", "'") + (quoted_head["after"] or "")
        head_match = _HEAD.match(body)
        if not head_match or body.startswith(("text:", "/")):
            parsed.append((indent, "", "", body, "", None, inside.line(indent, "", None)[0]))
            places.append((indent, "", None))
            continue
        role = head_match["role"]
        name = _unquote(head_match["name"])
        rest = head_match["rest"]
        box = _BOX.search(rest)
        rest = _BOX.sub("", rest)
        seen, place = inside.line(indent, role, box["box"] if box else None)
        places.append((indent, role, place if seen else None))
        ref_match = _REF.search(rest)
        page_ref = ref_match["ref"] if ref_match else None
        pointer = _POINTER in rest
        rest = _REF.sub("", rest).replace(_POINTER, "")
        keep_ref = page_ref is not None and (role in ACTIONABLE_ROLES or pointer)
        if keep_ref:
            # Not the page's frame prefix: a new document renumbers frames (f1e4), so a ref is keyed by
            # what the control is and where it comes in the page, whatever frame it's in.
            nodes.append(Node(page_ref, role, name, ""))
        parsed.append((indent, role, name, body, rest, page_ref if keep_ref else None, seen))
    ours = refs.assign(nodes)

    over = _drawn_over(places, view[1]) if view and len(raw) > max_chars else [0] * len(parsed)
    out: list[tuple[str, bool, int]] = []  # a line, whether it is in view, and what drawn over the page it is in
    dropped: list[int] = []  # indents of dropped containers, to pull their children up
    for (indent, role, name, body, rest, page_ref, seen), layer in zip(parsed, over, strict=True):
        while dropped and indent <= dropped[-1]:
            dropped.pop()
        depth = max(0, indent - 2 * len(dropped))
        if role in {"generic", "document", "none", "presentation", "group"} and not name and page_ref is None:
            if rest.rstrip().endswith(":"):
                dropped.append(indent)
                continue
            if not rest.strip():
                continue
        if not role:
            out.append((f"{' ' * depth}- {body}", seen, layer))
            continue
        quoted = f' "{_quote(name)}"' if name else ""
        ref = f" [ref={ours[page_ref]}]" if page_ref else ""
        attributes, suffix = _split_suffix(rest)
        if role in {"textbox", "spinbutton", "combobox"} and _CARD_FIELD.search(name) and suffix.strip(": "):
            suffix = f": {HIDDEN}"
        out.append((f"{' ' * depth}- {role}{quoted}{attributes}{ref}{suffix}", seen, layer))
    kept = [(hide_card_numbers(line), seen, layer) for line, seen, layer in _strip_empty_containers(out)]
    return _fit(kept, max_chars), len(nodes)


class _InView:
    """Which lines of a snapshot with boxes are in the part of the page in view, read in page order."""

    def __init__(self, view: tuple[float, float] | None) -> None:
        self._view = view
        # The containers around the line being read: indent, where a frame's own boxes start, and whether the
        # words straight in it are in view with it.
        self._around: list[tuple[int, float, float, bool]] = []

    def line(self, indent: int, role: str, box: str | None) -> tuple[bool, _Box | None]:
        if self._view is None:
            return False, None
        while self._around and indent <= self._around[-1][0]:
            self._around.pop()
        _indent, left, top, words = self._around[-1] if self._around else (-1, 0.0, 0.0, False)
        try:
            x, y, width, height = (float(part) for part in (box or "").split(","))
        except ValueError:
            return words, None  # Plain words have no box: they are where what holds them is.
        x, y = x + left, y + top
        seen = width > 0 and height > 0 and x < self._view[0] and y < self._view[1] and x + width > 0 and y + height > 0
        # What holds the whole page is in view with any part of it; its own words may not be.
        self._around.append((indent, *((x, y) if role == "iframe" else (left, top)),
                             seen and height <= 1.5 * self._view[1]))
        return seen, (x, y, width, height)


def _drawn_over(places: list[tuple[int, str, _Box | None]], height: float) -> list[int]:
    """For each line, 0, or a number for the dialog, banner or bar it is in that is drawn over the page: higher the
    later it is drawn. A dialog says what it is; the rest cover controls that come before them in the page."""

    layers: list[int] = []
    covered: list[tuple[float, float]] = []  # the middles of what earlier lines show
    around: list[list] = []  # what holds the line: indent, box, whether it holds another box, its layer
    for number, (indent, role, box) in enumerate(places, 1):
        while around and indent <= around[-1][0]:
            _indent, done, holds, _layer = around.pop()
            if not holds:
                covered.append((done[0] + done[2] / 2, done[1] + done[3] / 2))
        layer = around[-1][3] if around else 0
        if box is not None:
            left, top, wide, high = box
            if around:
                around[-1][2] = True
            if role in _DIALOG_ROLES:
                layer = len(places) + number
            elif high <= 1.5 * height and any(left < x < left + wide and top < y < top + high for x, y in covered):
                layer = number + (len(places) if layer > len(places) else 0)
            around.append([indent, box, False, layer])
        layers.append(layer)
    return layers


def _fit(lines: list[tuple[str, bool, int]], max_chars: int) -> str:
    """The outline within *max_chars*: what is in view first (in what holds it, and what is drawn over the page
    before the rest), then what comes after it, then what comes before, always in page order."""

    if sum(len(line) + 1 for line, *_ in lines) - 1 <= max_chars:
        return "\n".join(line for line, *_ in lines)
    holder: list[int] = []  # the line each line is in (-1: none)
    around: list[int] = []
    depths = [len(line) - len(line.lstrip()) for line, *_ in lines]
    for index, depth in enumerate(depths):
        while around and depths[around[-1]] >= depth:
            around.pop()
        holder.append(around[-1] if around else -1)
        around.append(index)
    in_view = sorted((index for index, (_line, seen, _layer) in enumerate(lines) if seen),
                     key=lambda index: (-lines[index][2], index))
    # Where the page itself is: its longest piece in view, not a header that stays at the top.
    first = longest = run = 0
    for index, (_line, seen, layer) in enumerate(lines):
        run = run + 1 if seen and not layer else 0
        if run > longest:
            first, longest = index + 1 - run, run
    order = [*in_view, *range(first, len(lines)), *range(first - 1, -1, -1)]
    kept: set[int] = set()
    used = 0
    for index in order:
        wanted = []
        while index >= 0 and index not in kept:
            wanted.append(index)
            index = holder[index]
        size = sum(len(lines[item][0]) + 1 for item in wanted)
        if used + size > max_chars:
            break
        kept.update(wanted)
        used += size
    out: list[str] = []
    for index in sorted(kept):
        if index and index - 1 not in kept:
            out.append("…")
        out.append(lines[index][0])
    return "\n".join(out) + (f"\n… {len(lines) - len(kept)} more lines not shown: scroll, or use browser_extract "
                             "for the page's text.")


def _strip_empty_containers(lines: list[tuple[str, bool, int]]) -> list[tuple[str, bool, int]]:
    """Drop ``- list:``-style lines left with no children after compaction."""

    kept: list[tuple[str, bool, int]] = []
    for index, (line, seen, layer) in enumerate(lines):
        if line.rstrip().endswith(":") and "[ref=" not in line:
            depth = len(line) - len(line.lstrip())
            following = lines[index + 1][0] if index + 1 < len(lines) else ""
            if not following or len(following) - len(following.lstrip()) <= depth:
                continue
        kept.append((line, seen, layer))
    return kept
