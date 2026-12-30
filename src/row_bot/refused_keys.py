"""The keys a service refused the last time they were used, so the key's row in Settings can say so.

By fingerprint, in this process only: a search the service answers clears it, and another key never matches it.
"""

from __future__ import annotations

from row_bot.secret_store import fingerprint

_refused: dict[str, str] = {}


def note(name: str, key: str, *, refused: bool) -> None:
    """The service was asked with *key*, saved as *name* (its environment name), and refused it or not."""
    if refused:
        _refused[name] = fingerprint(key)
    else:
        _refused.pop(name, None)


def is_refused(name: str, key_fingerprint: str) -> bool:
    """Whether the key saved as *name*, with this fingerprint, was refused when it was last used."""
    return bool(key_fingerprint) and _refused.get(name) == key_fingerprint
