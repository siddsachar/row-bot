"""Who a message goes to, read from the fields of the window it is sent from: To, Cc and Bcc by name, and
whether there are more people than Row-Bot can read (5.6).

A mail app shows a person as text in the field, or as an item of their own: inside the field's box (Outlook), or
beside and above the box you type in (Gmail). It may fold a long list up ("+3 more"). Whoever says yes to a send has
to know of every person it reaches, so anything that shows someone Row-Bot has no name for sets ``more``, and a field
with nobody in it is named: Cua gives an empty field and one it can't read alike.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable

from row_bot.computer_use.policy import _FIELD_ROLES, _words, role_of, secret_field

TO, CC, BCC = "to", "cc", "bcc"
_FIELDS = (
    (TO, re.compile(r"^(?:to(?!\W?do(?:s|ne)?\b)|recipients?|add recipients|send to)(?:\W|$)", re.IGNORECASE)),
    (CC, re.compile(r"^(?:cc|carbon copy)(?:\W|$)", re.IGNORECASE)),
    (BCC, re.compile(r"^(?:bcc|blind carbon copy)(?:\W|$)", re.IGNORECASE)),
)
# A folded line that names its people itself: "To: Pat Example; Sam Example; +3 others".
_LINE = re.compile(r"^(?P<name>to|cc|bcc):\s*(?P<people>\S.*)$", re.IGNORECASE | re.DOTALL)
# People counted and not named: "+3", "+3 more", "3 others", "and 3 more recipients". Never a phone number or an
# address with a plus sign in it.
_COUNTED = r"(?:\+\s?\d{1,4}|(?:\+\s?|and\s+|&\s*)?\d{1,4}\s+(?:more|others?)(?:\s+(?:recipients?|people|contacts?))?)"
_MORE = re.compile(rf"^{_COUNTED}\W*$", re.IGNORECASE)
_MORE_AT_END = re.compile(rf"(?:^|[;,\s]){_COUNTED}[\s;,.…]*$", re.IGNORECASE)
_OBJECT = "\ufffc"  # What a text field's value holds in the place of an item drawn in it.
_ITEMS = frozenset({"listitem", "option"})
_TYPED_IN = frozenset({"edit", "textfield", "textarea", "document"})
_BUTTONS = frozenset({"button", "splitbutton", "menubutton", "popupbutton", "hyperlink", "link"})
# A field's own buttons, which are nobody's name.
_FIELD_BUTTON = re.compile(
    r"^(?:(?:add |show |hide )?(?:to|cc|bcc|cc\W{1,3}bcc)(?: recipients)?\W*(?:\([^)]*\))?|"
    r"(?:remove|expand|collapse)\b.*|clear|close|add|more|show more)$", re.IGNORECASE)


@dataclass(frozen=True)
class Recipients:
    to: str = ""
    cc: str = ""
    bcc: str = ""
    # There are people in these fields that Row-Bot has no name for.
    more: bool = False
    # The fields that show nobody ("Cc"); To only when another field names someone.
    nobody: tuple[str, ...] = ()
    # Whether the window has any of these fields at all: a message that names who it goes to.
    found: bool = False


def _inside(outer: Any, inner: Any) -> bool:
    ox, oy, ow, oh = outer.bounds
    ix, iy, iw, ih = inner.bounds
    return inner is not outer and ox <= ix and oy <= iy and ix + iw <= ox + ow and iy + ih <= oy + oh


def _outermost(elements: list[Any]) -> list[Any]:
    """*elements* less those inside another of them; of two with the same box, the first."""

    return [element for at, element in enumerate(elements)
            if not any(_inside(other, element) and (other.bounds != element.bounds or before < at)
                       for before, other in enumerate(elements))]


def _middle(element: Any) -> float:
    return element.bounds[1] + element.bounds[3] / 2


def kind(label: str) -> str:
    """``to``, ``cc`` or ``bcc`` for the label of a field that holds recipients, else empty."""

    return next((name for name, pattern in _FIELDS if pattern.match(label)), "")


def _beside(elements: list[Any], position: int, top: float) -> list[Any]:
    """The items just before a field in the window's own order, in its row or the rows above it down to *top*, and
    just after it in its row: Gmail lists people there, each with a remove button in it. Anything else in between
    (a toolbar, the To button) ends them, so a list of mails beside the message is never read as people."""

    field = elements[position]
    found: list[Any] = []
    parts: list[Any] = []  # What an item holds comes after it.
    low = field.bounds[1] + field.bounds[3]
    for element in reversed(elements[:position]):
        if role_of(element.role) not in _ITEMS:
            parts.append(element)
            continue
        height = max(element.bounds[3], field.bounds[3])
        if (not top < _middle(element) < low or _middle(element) < low - 2.5 * height
                or not all(_inside(element, part) for part in parts)):
            break
        found.append(element)
        parts, low = [], min(low, element.bounds[1] + element.bounds[3] + 1)
    found.reverse()
    for element in elements[position + 1:]:
        if role_of(element.role) not in _ITEMS:
            if any(_inside(item, element) for item in found):
                continue
            break
        if abs(_middle(element) - _middle(field)) >= field.bounds[3] / 2:
            break
        found.append(element)
    return found


def _people(elements: list[Any], field: Any) -> list[Any]:
    """What a field's box holds that may be a person: not the box typed in, nor the field's own buttons."""

    return [item for item in elements if _inside(field, item)
            and (role_of(item.role) in _ITEMS or _words(item.label))
            and role_of(item.role) not in _FIELD_ROLES - {"text"}
            and not (role_of(item.role) in _BUTTONS and _FIELD_BUTTON.match(_words(item.label)))]


def _split(name: str) -> tuple[str, str]:
    """A person's name and address, for comparing: ("pat example", "pat@example.test")."""

    found = re.search(r"[^\s<>()\[\];,]+@[^\s<>()\[\];,]+", name)
    address = found[0].casefold() if found else ""
    return name.casefold().replace(address, "").strip(" <>()[]\"',;"), address


def _same(one: str, other: str) -> bool:
    """The same person, written twice: by address when both have one, else by name."""

    (name, address), (other_name, other_address) = _split(one), _split(other)
    return address == other_address if address and other_address else bool(name) and name == other_name


def _named(text: str) -> tuple[list[str], bool]:
    """The people a field's text or a folded line names, and whether it counts more without naming them."""

    text = _words(text.replace(_OBJECT, ";")).strip(" ;,")
    more = False
    if counted := _MORE_AT_END.search(text):
        more, text = True, text[:counted.start()]
    names = [name for part in text.split(";") if re.search(r"\w", name := part.strip(" ,"))]
    return names, more or text.rstrip().endswith(("…", "..."))


def read(elements: Iterable[Any], texts: Iterable[tuple[int, str]] = ()) -> Recipients:
    """Who the message in a window goes to. *elements* in the window's own order, with ``index``, ``role``,
    ``label``, ``value`` and ``bounds``; *texts*: plain words between them, which nothing acts on, each with the
    index of the element before it. A password, code or card field is never read."""

    elements = [element for element in elements if not secret_field(element.role, element.label)]
    kind_of = {id(element): kind(_words(element.label)) for element in elements
               if role_of(element.role) in _FIELD_ROLES
               and not (role_of(element.role) == "text" and _LINE.match(_words(element.label)))}
    # A field in a field of the same kind is one field: the box typed in, in the one that holds its people.
    fields = [field for name in (TO, CC, BCC)
              for field in _outermost([element for element in elements if kind_of.get(id(element)) == name])]
    names: dict[str, list[str]] = {TO: [], CC: [], BCC: []}
    more = False
    read_already: set[int] = set()
    bottom = float("-inf")
    for field in sorted(fields, key=_middle):
        value = str(field.value or "")
        for box in elements:  # The box in it: what is typed there and isn't an item yet is sent to as well.
            if (role_of(box.role) in _FIELD_ROLES - {"text"} and _inside(field, box) and box.value
                    and str(box.value) not in value):
                value = f"{value}; {box.value}"
        items = _people(elements, field)
        items += [item for item in _beside(elements, elements.index(field), bottom) if item not in items]
        # An item with no name of its own is named by what it holds.
        items = [item for item in items if id(item) not in read_already and (
            _words(item.label) or not any(_words(part.label) and _inside(item, part) for part in items))]
        items = _outermost(items)
        read_already.update(id(item) for item in items)
        bottom = max(bottom, field.bounds[1] + field.bounds[3])
        people = [_words(item.label) for item in items
                  if _words(item.label) and not _MORE.match(_words(item.label))]
        typed, counted = _named(value)
        more = more or counted or len(people) < len(items) or len(people) < value.count(_OBJECT)
        names[kind_of[id(field)]] += people + [name for name in typed
                                               if not any(_same(name, person) for person in people)]
    kinds = {kind_of[id(field)] for field in fields}
    for element in elements:  # Folded up: a button or a line that names them.
        line = _LINE.match(_words(element.label))
        if line is not None and id(element) not in kind_of and (folded_kind := line["name"].casefold()) not in kinds:
            folded, counted = _named(line["people"])
            names[folded_kind] += folded
            more = more or counted
    if fields:
        # Plain words from just before the first field and its people to the subject or the message: "+3 more" by
        # itself, or a line that names them.
        ours = [at for at, element in enumerate(elements) if id(element) in read_already or element in fields]
        start = elements[max(0, min(ours) - 1)].index
        end = next((element.index for element in elements[max(ours) + 1:] if role_of(element.role) in _TYPED_IN
                    and not any(_inside(field, element) for field in fields)), None)
        for index, words in [(element.index, element.label) for element in elements] + list(texts):
            if start <= index and (end is None or index < end) and _MORE.match(_words(words)):
                more = True
        for index, words in texts:
            line = _LINE.match(_words(words))
            if line and start <= index and (end is None or index < end) and line["name"].casefold() not in kinds:
                folded, counted = _named(line["people"])
                names[line["name"].casefold()] += folded
                more = more or counted
    return Recipients(
        *("; ".join(names[name]) for name in (TO, CC, BCC)), more=more,
        nobody=tuple(name.capitalize() for name in (TO, CC, BCC)
                     if name in kinds and not names[name] and (name != TO or any(names.values()))),
        found=bool(fields) or any(names.values()))
