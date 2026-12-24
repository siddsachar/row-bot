"""The catalog pack: every catalog file a release ships, under one version and one signature.

``catalog_pack.json`` names each part's size and SHA-256 and carries an Ed25519 signature made on
the release machine, never in CI (``scripts/catalog_pack.py``). Each process checks the pack once,
before it reads any part:

* ``signed``: the shipped pack is intact, and start-up keeps a copy of it in the data folder.
* ``last_good``: the shipped pack is unsigned, changed or damaged, so it is refused and the newest
  kept copy that still verifies is used instead.
* ``refused``: there is no such copy. The catalogs are empty; the person's apps are untouched.
* ``development``: a build that is not a release says so in place of a manifest. The release gate
  refuses it, and it never counts outside the application folder. An installed build accepts it:
  dry runs, nightly packages and branch images are installed unsigned, and nothing in them tells
  them from a release. It gives nothing away: whoever can write the marker into the application
  folder can as well change this module or its keys there.

Nothing here contacts a network.
"""
from __future__ import annotations

import base64
import binascii
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import threading
from typing import Any
from uuid import uuid4

logger = logging.getLogger(__name__)

FORMAT = 1
MANIFEST = "catalog_pack.json"
# The public halves of the keys that may sign a pack: key id -> base64 of the 32 raw bytes. Rotating
# means adding the new key beside the old one before the first pack it signs (docs/RELEASING.md).
PUBLIC_KEYS: dict[str, str] = {}
# Each part: its folder beside this package, and the schema this app reads (0: the file declares none).
# A pack with other parts or schemas was made for another version of Row-Bot, and is refused.
PARTS: dict[str, tuple[str, int]] = {
    "apps.json": ("integrations", 2),
    "broker_apps.json": ("integrations", 1),
    "icons.json": ("integrations", 1),
    "skills.json": ("integrations", 1),
    "recommended_servers.json": ("mcp_client", 0),
    "registry_snapshot.jsonl.xz": ("mcp_client", 4),
    "registry_signals.json.xz": ("mcp_client", 1),
}
MAX_MANIFEST = 64 * 1024
MAX_PART = 64 * 1024 * 1024
_CONTEXT = b"row-bot catalog pack v1\n"  # What the key signs is only ever a catalog pack.
_VERSION = re.compile(r"\d{4}\.\d{2}\.\d{2}(\.[1-9]\d{0,3})?")
_KEPT = re.compile(r"pack-[0-9a-f]{16}")
_PACKAGE = Path(__file__).resolve().parents[1]
_LOCK = threading.Lock()


class PackError(ValueError):
    """Why a pack was refused; the message is a fixed code."""


@dataclass(frozen=True)
class Pack:
    state: str
    locate: Callable[[str], Path] = field(repr=False)
    manifest: dict = field(default_factory=dict, repr=False)
    reason: str = ""  # Why the shipped pack was refused, when it was.

    @property
    def version(self) -> str:
        return str(self.manifest.get("version", ""))


def shipped(name: str) -> Path:
    """Where a part is packaged, whether or not the pack verifies (release preparation writes here)."""
    return _PACKAGE / PARTS[name][0] / name


def shipped_manifest() -> Path:
    return _PACKAGE / "integrations" / MANIFEST


def store() -> Path:
    from row_bot.data_paths import get_row_bot_data_dir
    return get_row_bot_data_dir(create=False) / "catalogs" / "pack"


def key_id(public: bytes) -> str:
    """A key's short name in a manifest."""
    return hashlib.sha256(public).hexdigest()[:16]


def order(version: str) -> tuple[int, ...]:
    """A pack version (``2026.12.24``, or ``2026.12.24.2`` for that day's second) as something that sorts."""
    if not _VERSION.fullmatch(version):
        raise PackError("invalid_pack_version")
    return tuple(int(number) for number in version.split("."))


def signed_bytes(manifest: Mapping[str, Any]) -> bytes:
    """Exactly what the signature covers: one canonical form of the whole manifest."""
    return _CONTEXT + json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def _read(path: Path, limit: int) -> bytes:
    """A regular file's bytes; never through a link, never more than expected."""
    if path.is_symlink() or not path.is_file():
        raise PackError("pack_part_missing")
    with open(path, "rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise PackError("pack_part_changed")
    return data


def is_development(envelope: Mapping[str, Any]) -> bool:
    """A build between releases: the marker, and at most the version of the pack signed before it."""
    return envelope.get("development") is True and set(envelope) <= {"development", "after"}


def _envelope(path: Path) -> dict:
    try:
        value = json.loads(_read(path, MAX_MANIFEST))
    except PackError:
        raise PackError("pack_unsigned") from None
    except (OSError, ValueError, RecursionError):
        raise PackError("invalid_pack_manifest") from None
    if not isinstance(value, dict):
        raise PackError("invalid_pack_manifest")
    return value


def _signature_verifies(envelope: Mapping[str, Any], keys: Mapping[str, str]) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        signature = base64.b64decode(envelope["signature"], validate=True)
        public = base64.b64decode(keys[envelope["key"]], validate=True)
        Ed25519PublicKey.from_public_bytes(public).verify(signature, signed_bytes(envelope["manifest"]))
    except (InvalidSignature, KeyError, TypeError, ValueError, binascii.Error):
        return False
    return True


def verify(manifest: Path, locate: Callable[[str], Path], keys: Mapping[str, str] | None = None) -> dict:
    """The manifest of a pack whose signature and every part check out; anything else raises ``PackError``.

    The signature is checked before any field is read, and the parts must be exactly this app's."""
    envelope = _envelope(manifest)
    if set(envelope) != {"manifest", "key", "signature"} or not isinstance(envelope["manifest"], dict):
        raise PackError("pack_unsigned")
    if not _signature_verifies(envelope, PUBLIC_KEYS if keys is None else keys):
        raise PackError("pack_signature_invalid")
    value = envelope["manifest"]
    order(str(value.get("version", "")))
    parts = value.get("parts")
    if value.get("format") != FORMAT or not isinstance(parts, dict) or set(parts) != set(PARTS):
        raise PackError("pack_for_another_version")
    for name, (_folder, schema) in PARTS.items():
        row = parts[name]
        if not isinstance(row, dict) or row.get("schema") != schema:
            raise PackError("pack_for_another_version")
        size = row.get("bytes")
        if type(size) is not int or not 0 < size <= MAX_PART:
            raise PackError("invalid_pack_manifest")
        try:
            data = _read(locate(name), size)
        except OSError:
            raise PackError("pack_part_missing") from None
        if len(data) != size or hashlib.sha256(data).hexdigest() != row.get("sha256"):
            raise PackError("pack_part_changed")
    return value


def _kept(folder: Path) -> list[Path]:
    """The copies kept in the data folder, never through a link."""
    try:
        return [path for path in folder.iterdir() if _KEPT.fullmatch(path.name) and path.is_dir() and not path.is_symlink()]
    except OSError:
        return []


def resolve(*, manifest: Path | None = None, locate: Callable[[str], Path] | None = None, folder: Path | None = None,
            keys: Mapping[str, str] | None = None) -> Pack:
    """The pack to read from: the shipped one if it verifies, or else the newest kept one that does."""
    manifest, locate = manifest or shipped_manifest(), locate or shipped
    try:
        if is_development(_envelope(manifest)):
            return Pack("development", locate)
        return Pack("signed", locate, verify(manifest, locate, keys))
    except PackError as exc:
        reason = str(exc)
    best: Pack | None = None
    for path in _kept(folder or store()):
        try:
            found = Pack("last_good", path.joinpath, verify(path / MANIFEST, path.joinpath, keys), reason)
        except PackError as exc:
            logger.warning("A kept catalog pack was refused: %s", exc)
            continue
        if best is None or order(found.version) > order(best.version):
            best = found
    if best:
        logger.warning("The shipped catalog pack was refused (%s); using the last good one, %s", reason, best.version)
        return best
    logger.error("The shipped catalog pack was refused (%s) and none is kept; the app catalogs are empty", reason)
    # A place where nothing is, so that a reader finds no file rather than a refused one.
    return Pack("refused", (_PACKAGE / "integrations" / "refused-catalog-pack").joinpath, reason=reason)


@cache
def current() -> Pack:
    """This process's pack, checked once: a file changed later is not picked up half way."""
    return resolve()


def part(name: str) -> Path:
    """The verified file to read a part from. It does not exist when the pack was refused."""
    return current().locate(name)


def load(name: str, empty: Any) -> Any:
    """A JSON part, or ``empty`` when the pack was refused and nothing good is kept."""
    if current().state == "refused":
        return empty
    return json.loads(part(name).read_text(encoding="utf-8"))


def keep(pack: Pack | None = None, *, folder: Path | None = None, manifest: Path | None = None,
         keys: Mapping[str, str] | None = None) -> bool:
    """Keep a copy of a signed pack as the last good one. The copy is checked before it replaces the
    one before it, so an interrupted copy never leaves the folder without a good pack."""
    pack = pack or current()
    if pack.state != "signed":
        return False
    from row_bot import file_replace
    from row_bot.integrations.safe import write_atomic
    folder, manifest = folder or store(), manifest or shipped_manifest()
    target = folder / ("pack-" + hashlib.sha256(signed_bytes(pack.manifest)).hexdigest()[:16])
    with _LOCK:
        try:
            verify(target / MANIFEST, target.joinpath, keys)
        except PackError:
            building = folder / f"building-{uuid4().hex}"
            try:
                for name in PARTS:
                    write_atomic(building / name, _read(pack.locate(name), MAX_PART))
                write_atomic(building / MANIFEST, _read(manifest, MAX_MANIFEST))
                verify(building / MANIFEST, building.joinpath, keys)
                if target.exists():  # Damaged since it was kept.
                    file_replace.rename(target, folder / f"building-{uuid4().hex}")
                file_replace.rename(building, target)
            finally:
                shutil.rmtree(building, ignore_errors=True)
        for path in [*_kept(folder), *folder.glob("building-" + "[0-9a-f]" * 32)]:
            if path.name != target.name and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True)
    return True


def message() -> str:
    """What a catalog says when its files were refused, or "" when it can be read."""
    if current().state != "refused":
        return ""
    return ("Row-Bot couldn't check the app catalog it came with, so it isn't showing it. Update or reinstall Row-Bot "
            "to get it back. The apps you connected still work.")


def in_ci(environ: Mapping[str, str] = os.environ) -> bool:
    """Whether this runs in CI, where a catalog key must never be."""
    return any(environ.get(name, "").lower() not in {"", "0", "false"} for name in ("CI", "GITHUB_ACTIONS"))
