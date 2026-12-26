"""Exact words in document search (5.6 H5): BM25 over the chunks a search already loads, fused with the vectors'.

Vectors find what a passage means; an invoice number, a clause or a name is found by its letters. The search reads
every chunk of the documents it covers anyway, so the words are counted there: nothing is stored or rebuilt.
"""

from __future__ import annotations

import math
import re
from collections.abc import Hashable, Iterable
from typing import Any

MAX_TERMS = 24
# The best chunks kept per segment: many more than a search returns.
KEPT_PER_SEGMENT = 32
_K1, _B = 1.5, 0.75
_RRF = 60
_TOKEN = re.compile(r"\w+(?:[-./]\w+)*")
_COMMON = frozenset("""a about all also an and any are as at be been but by can did do does find for from had has have
how i if in into is it its list me my no not of on or our out say says show so tell than that the their them then there
these they this those to us was we were what when where which who why will with would you your""".split())


def _spaceless(text: str) -> bool:
    """Written without spaces between words (Chinese, Japanese, Thai): its pieces are matched inside other text."""
    return any("\u0e00" <= char <= "\u0eff" or "\u3040" <= char <= "\u30ff" or "\u3400" <= char <= "\u9fff"
               for char in text)


def terms(query: str) -> tuple[str, ...]:
    """The words worth matching letter for letter, in the query's order."""
    found: dict[str, None] = {}
    for token in _TOKEN.findall(str(query or "").casefold()):
        pieces = [token, *re.split(r"[-./]", token)] if re.search(r"[-./]", token) else [token]
        for piece in pieces:
            if _spaceless(piece) and len(piece) > 2:
                found.update(dict.fromkeys(piece[at:at + 2] for at in range(len(piece) - 1)))
            elif piece not in _COMMON and (len(piece) > 1 or piece.isdigit()):
                found[piece] = None
    return tuple(found)[:MAX_TERMS]


class Keywords:
    """Counts a query's words over every chunk seen, then ranks the chunks that hold them."""

    def __init__(self, query: str) -> None:
        self.terms = terms(query)
        self._patterns = [re.compile(re.escape(term) if _spaceless(term) else rf"(?<!\w){re.escape(term)}(?!\w)")
                          for term in self.terms]
        self._chunks = 0
        self._characters = 0
        self._holding = [0] * len(self.terms)
        self._kept: list[tuple[tuple[int, ...], int, Any]] = []

    def add(self, chunks: Iterable[tuple[Any, str]]) -> None:
        """Count one segment's chunks, each an item to rank and its text."""
        if not self.terms:
            return
        matched: list[tuple[tuple[int, ...], int, Any]] = []
        for item, text in chunks:
            self._chunks += 1
            self._characters += len(text)
            lowered = text.casefold()
            counts = tuple(len(pattern.findall(lowered)) if term in lowered else 0
                           for term, pattern in zip(self.terms, self._patterns))
            if any(counts):
                for at, count in enumerate(counts):
                    self._holding[at] += count > 0
                matched.append((counts, len(text), item))
        # Ranked by the counts so far: only the best of a segment stay in memory.
        matched.sort(key=lambda found: -self._score(found[0], found[1]))
        self._kept.extend(matched[:KEPT_PER_SEGMENT])

    def _score(self, counts: tuple[int, ...], length: int) -> float:
        average = self._characters / max(1, self._chunks) or 1.0
        weight = _K1 * (1 - _B + _B * length / average)
        return sum(math.log(1 + (self._chunks - holding + 0.5) / (holding + 0.5)) * count * (_K1 + 1)
                   / (count + weight) for count, holding in zip(counts, self._holding) if count)

    def best(self, limit: int) -> list[Any]:
        """The items that hold the words, best first; equal ones in the order they were read."""
        return [item for _counts, _length, item in
                sorted(self._kept, key=lambda found: -self._score(found[0], found[1]))[:limit]]


def fuse(*rankings: list[Hashable]) -> list[Hashable]:
    """Reciprocal rank fusion: an item high in either ranking, or in both, comes first. Ties keep the first order."""
    scores: dict[Hashable, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, 1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (_RRF + rank)
    return sorted(scores, key=lambda item: -scores[item])


__all__ = ["Keywords", "fuse", "terms"]
