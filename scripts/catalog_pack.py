"""Sign, check and describe the app catalog a release ships (row_bot/integrations/pack.py).

    python scripts/catalog_pack.py check                    the directory checks: every part loads, is recent and in budget
    python scripts/catalog_pack.py measure                  what the Registry costs a computer, against the budget
    python scripts/catalog_pack.py sign --key <file>        sign the parts for this version and its candidates (release machine only)
    python scripts/catalog_pack.py verify                   what the release gate runs: whole and recent, and signed once the app ships a key
    python scripts/catalog_pack.py develop                  mark the catalog as a development one, between releases
    python scripts/catalog_pack.py fix-line-endings         an older Windows checkout: the catalog files as releases ship them
    python scripts/catalog_pack.py new-key --out <file>     once: make the release key (docs/RELEASING.md)

The key never enters CI or the repository: ``new-key`` and ``sign`` refuse to run in CI or with a key
file inside a git checkout, and the key file is encrypted with a passphrase typed at the prompt. Only
the public half ships, in ``pack.PUBLIC_KEYS``. While that is empty, as in 5.6, a release ships the catalog
unsigned: it is part of the app and is never fetched by itself. Nothing here contacts a network, and no user
data is read.
"""
from __future__ import annotations

import argparse
import base64
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
import getpass
import hashlib
import json
import lzma
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from packaging.version import InvalidVersion, Version

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
from row_bot.integrations import pack  # noqa: E402
from row_bot.mcp_client.registry_snapshot import MAX_BYTES, MAX_RECORDS  # noqa: E402

MAX_AGE_DAYS = 14  # What is signed was refreshed for this release.
MAX_RELEASE_AGE_DAYS = 30  # What is released: a signature outlasts a run of release candidates, not a season.
MIN_PASSPHRASE = 12
# What the Registry's copy may cost a person's computer, on the release machine. A release over budget isn't signed:
# leave records out, make them cheaper, or raise the number here in a reviewed pull request.
BUDGET = {
    "files_mb": (16, "MB in the installer (the snapshot and its signals)"),
    "index_mb": (120, "MB on disk once Row-Bot has built its search index"),
    "build_seconds": (60, "seconds of processor time to build that index, once per release, in the background"),
    "peak_mb": (160, "MB of memory at the most while building it"),
    # Past these the app refuses to read the snapshot at all.
    "servers": (MAX_RECORDS, "servers"),
    "unpacked_mb": (MAX_BYTES // 1_000_000, "MB of records once unpacked"),
}
#: From this share of a budget on, a check that passes still says so.
WARN = 0.8


class Refused(Exception):
    """A step that would make or accept a catalog a release must not ship."""


def release_version(root: Path = ROOT) -> str:
    text = (root / "src" / "row_bot" / "version.py").read_text(encoding="utf-8")
    found = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not found:
        raise Refused("src/row_bot/version.py has no version")
    return found.group(1)


def base_version(version: str) -> str:
    """The version a pack is signed for: ``5.6.0`` for 5.6.0 and each of its pre-releases."""
    try:
        found = Version(version)
    except InvalidVersion:
        raise Refused(f"{version!r} is not a version") from None
    if found.is_postrelease or found.local:
        raise Refused(f"{version} is neither a release nor one of its candidates")
    return found.base_version


def part_schema(name: str, data: bytes) -> int:
    """The schema a part declares (0 when its format declares none)."""
    if name.endswith(".xz"):  # JSON lines, of which the first is the header.
        value = json.loads(lzma.decompress(data).partition(b"\n")[0])
    else:
        value = json.loads(data)
    return int(value.get("schema_version", 0)) if isinstance(value, dict) else 0


def next_version(now: datetime, previous: str) -> str:
    """Today's pack version, always newer than the one before it."""
    today = now.strftime("%Y.%m.%d")
    if not previous or pack.order(previous) < pack.order(today):
        return today
    if pack.order(previous)[:3] != pack.order(today):
        raise Refused(f"the last pack is {previous}, later than today; check this computer's clock")
    return f"{today}.{(pack.order(previous) + (1,))[3] + 1}"


def windows_line_endings(locate: Callable[[str], Path]) -> list[str]:
    """The text parts with Windows line endings: a checkout made before .gitattributes gave them LF keeps its old copies."""
    return [name for name in pack.PARTS if name.endswith(".json") and locate(name).is_file() and b"\r" in locate(name).read_bytes()]


def _line_endings_problem(names: list[str]) -> str:
    return (f"{', '.join(names)} {'has' if len(names) == 1 else 'have'} Windows line endings, but releases ship LF: run "
            "`uv run python scripts/catalog_pack.py fix-line-endings` (it changes nothing else)")


def fix_line_endings(locate: Callable[[str], Path]) -> list[str]:
    """Give those parts LF, keeping every other byte, so an edit not committed yet is kept too."""
    names = windows_line_endings(locate)
    for name in names:
        locate(name).write_bytes(locate(name).read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n"))
    return names


def build_manifest(locate: Callable[[str], Path], *, version: str, release: str, captured_at: float) -> dict:
    if names := windows_line_endings(locate):
        raise Refused(_line_endings_problem(names))
    parts = {}
    for name, (_folder, expected) in pack.PARTS.items():
        data = locate(name).read_bytes()
        schema = part_schema(name, data)
        if schema != expected:
            raise Refused(f"{name} has schema {schema}, but the app reads {expected} (pack.PARTS)")
        parts[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(), "schema": schema}
    return {"format": pack.FORMAT, "version": version, "release": release, "captured_at": captured_at, "parts": parts}


def public_bytes(private) -> bytes:
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def sign_manifest(manifest: Mapping, private) -> dict:
    return {"manifest": manifest, "key": pack.key_id(public_bytes(private)),
            "signature": base64.b64encode(private.sign(pack.signed_bytes(manifest))).decode("ascii")}


def in_checkout(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in path.parents)


def guard_key_file(path: Path) -> Path:
    """The key file's place, refused in CI and inside any git checkout."""
    if pack.in_ci():
        raise Refused("the catalog key is never used in CI")
    path = path.expanduser().resolve()
    if in_checkout(path):
        raise Refused("the catalog key must be kept outside every git checkout")
    if not path.parent.is_dir():
        raise Refused(f"there is no folder {path.parent}; make it first")
    return path


def new_key(path: Path, passphrase: str) -> bytes:
    """Write a new encrypted private key, never over a file, and return its public half."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import BestAvailableEncryption, Encoding, PrivateFormat
    path = guard_key_file(path)
    if len(passphrase) < MIN_PASSPHRASE:
        raise Refused(f"use a passphrase of at least {MIN_PASSPHRASE} characters")
    private = Ed25519PrivateKey.generate()
    data = private.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, BestAvailableEncryption(passphrase.encode("utf-8")))
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        raise Refused(f"{path} already exists; a key is never overwritten") from None
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(data)
    return public_bytes(private)


def read_key(path: Path, passphrase: str):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    path = guard_key_file(path)
    try:
        private = load_pem_private_key(path.read_bytes(), passphrase.encode("utf-8"))
    except FileNotFoundError:
        raise Refused(f"there is no key file at {path}") from None
    except TypeError:
        raise Refused("the key file is not encrypted; make one with new-key") from None
    except ValueError:
        raise Refused("the passphrase is wrong, or this is not a key file") from None
    if not isinstance(private, Ed25519PrivateKey):
        raise Refused("this is not an Ed25519 key")
    return private


def measure() -> dict[str, float]:
    """What the shipped Registry costs: its index is built as at a first start, in a process and a folder of its own."""
    parts = [pack.part(name) for name in ("registry_snapshot.jsonl.xz", "registry_signals.json.xz")]
    with tempfile.TemporaryDirectory(prefix="row-bot-budget-") as scratch:
        done = subprocess.run([sys.executable, str(Path(__file__).resolve()), "build-index", *map(str, parts)],  # noqa: S603
                              env={**os.environ, "ROW_BOT_DATA_DIR": scratch}, capture_output=True, text=True,
                              encoding="utf-8", check=False, timeout=900)
        if done.returncode:
            raise Refused(f"the search index could not be built from this catalog: {done.stderr.strip()[-500:]}")
        index_bytes = sum(path.stat().st_size for path in Path(scratch).rglob("*") if path.is_file())
    built = json.loads(done.stdout.splitlines()[-1])
    with lzma.open(parts[0], "rb") as stream:
        servers = json.loads(stream.readline())["count"]
        built |= {"servers": servers, "unpacked_mb": sum(len(chunk) for chunk in iter(lambda: stream.read(1 << 20), b"")) / 1e6}
    return {"files_mb": sum(path.stat().st_size for path in parts) / 1e6, "index_mb": index_bytes / 1e6, **built}


def build_index(snapshot: Path, signals: Path) -> dict[str, float]:
    """In ``measure``'s own process: build the index from these files, and say what it took and its peak memory.
    Processor time, not the clock's: another program running on the release machine mustn't refuse a catalog."""
    from row_bot.integrations import index
    from row_bot.mcp_client import registry_signals, registry_snapshot
    registry_snapshot.SHIPPED, registry_signals.SHIPPED = snapshot, signals
    started = time.process_time()
    index.ensure()
    return {"build_seconds": time.process_time() - started, "peak_mb": peak_memory() / 1e6}


def peak_memory() -> int:
    """The most memory this program has held, in bytes: its own, never that of the process that started it.
    Linux's ``ru_maxrss`` keeps the starter's peak through ``exec``, so a build started from a large process would
    look as large; ``VmHWM`` belongs to the new program. macOS gives a new program a task, and so a count, of its own."""
    if sys.platform == "win32":
        import psutil
        return psutil.Process().memory_info().peak_wset
    if sys.platform == "darwin":
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    status = Path("/proc/self/status").read_text(encoding="utf-8")
    return int(re.search(r"^VmHWM:\s*(\d+) kB$", status, re.MULTILINE)[1]) * 1024


def _figure(value: float) -> str:
    return f"{value:,.1f}".removesuffix(".0")


def over_budget(cost: Mapping[str, float]) -> list[str]:
    return [f"the Registry costs {_figure(cost[key])} {what}; the budget is {limit:,} (BUDGET in scripts/catalog_pack.py)"
            for key, (limit, what) in BUDGET.items() if cost[key] > limit]


def near_budget(cost: Mapping[str, float]) -> list[str]:
    return [f"{cost[key] / limit:.0%} of the budget: {_figure(cost[key])} of {limit:,} {what}"
            for key, (limit, what) in BUDGET.items() if WARN * limit <= cost[key] <= limit]


def contents(now: float, max_age_days: int) -> tuple[list[str], bool]:
    """What is wrong with the shipped parts themselves: one that doesn't load, or doesn't belong with the others, or
    is old; and whether the Registry could be read at all."""
    from row_bot.integrations import apps, brokers, icons, sources
    from row_bot.mcp_client import marketplace, registry_signals, registry_snapshot
    problems: list[str] = []
    if names := windows_line_endings(pack.shipped):  # First: a signed catalog's files don't match with them either.
        return [_line_endings_problem(names)], False
    if pack.current().state not in {"development", "signed"}:
        return [f"the signed catalog no longer matches its files ({pack.current().reason}); run "
                "`python scripts/catalog_pack.py develop`"], False
    for label, read in (("apps.json", lambda: apps.catalog()[0]), ("broker_apps.json", brokers.app_names),
                        ("icons.json", icons.marks), ("skills.json", sources.featured_skills),
                        ("recommended_servers.json", lambda: marketplace.CURATED_STARTER_CATALOG)):
        try:
            if not read():
                problems.append(f"{label} is empty")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            problems.append(f"{label} does not load: {exc}")
    try:
        snapshot = registry_snapshot.read_snapshot()
        signals = registry_signals.read_header(pack.part("registry_signals.json.xz"))
    except (OSError, ValueError, EOFError, lzma.LZMAError) as exc:
        return [*problems, f"the Registry snapshot or its signals do not load: {exc}"], False
    if not snapshot["complete"]:
        problems.append("the Registry snapshot is not complete")
    if "left_out" not in snapshot:
        problems.append("the Registry snapshot still has the records a release leaves out (scripts/trim_catalog.py)")
    if signals.get("snapshot_digest") != snapshot["digest"]:
        problems.append("the quality signals were read for another Registry snapshot (scripts/build_catalog_signals.py)")
    for label, captured in (("Registry snapshot is", snapshot["captured_at"]),
                            ("quality signals are", signals.get("captured_at", 0))):
        age = (now - float(captured)) / 86400
        if age > max_age_days:
            problems.append(f"the {label} {age:.0f} days old; a release ships them at most {max_age_days} days old")
    return problems, True


def check(*, now: float | None = None, warn: Callable[[str], None] = lambda line: print("Warning: " + line)) -> list[str]:
    """What stops this catalog from shipping: a part that doesn't load, or one that isn't this release's. A cost near
    its budget is only warned about."""
    now = time.time() if now is None else now
    problems, readable = contents(now, MAX_AGE_DAYS)
    if not readable:
        return problems
    from scripts import catalog_review
    failures, _warnings = catalog_review.problems(catalog_review.directory(), datetime.fromtimestamp(now, timezone.utc).date())
    problems += failures
    try:
        cost = measure()
        for line in near_budget(cost):
            warn(line)
        return problems + over_budget(cost)
    except Refused as exc:
        return [*problems, str(exc)]


def sign(key: Path, passphrase: str, *, now: float | None = None) -> dict:
    """Sign the shipped parts, and publish the manifest only once the app itself accepts it."""
    now = time.time() if now is None else now
    if problems := check(now=now):
        raise Refused("this catalog can't ship yet:\n  - " + "\n  - ".join(problems))
    private = read_key(key, passphrase)
    if pack.key_id(public_bytes(private)) not in pack.PUBLIC_KEYS:
        raise Refused("the app does not ship this key's public half; add it to pack.PUBLIC_KEYS first (docs/RELEASING.md)")
    target = pack.shipped_manifest()
    from row_bot.mcp_client import registry_snapshot
    manifest = build_manifest(pack.shipped, version=next_version(datetime.fromtimestamp(now, timezone.utc),
                                                                 signed_before(target)),
                              release=base_version(release_version()), captured_at=registry_snapshot.read_header()["captured_at"])
    write_manifest(sign_manifest(manifest, private), target)
    return manifest


def signed_before(target: Path) -> str:
    """The version of the last pack signed here, kept by the development marker, or ""."""
    try:
        value = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""
    return str((value.get("manifest") or {}).get("version") or value.get("after") or "")


def develop(target: Path) -> None:
    after = signed_before(target)
    write_manifest({"development": True, **({"after": after} if after else {})}, target)


def write_manifest(envelope: Mapping, target: Path) -> None:
    building = target.with_name(target.name + ".new")
    try:
        building.write_bytes((json.dumps(envelope, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        if not pack.is_development(envelope):
            pack.verify(building, pack.shipped)
        building.replace(target)
    finally:
        building.unlink(missing_ok=True)


def verify_release(version: str, *, now: float | None = None, signed: bool = False) -> dict:
    """The shipped manifest, if it is signed, whole, recent and made for this version or the one it is a candidate for.

    While the app ships no key, nobody could sign one: the catalog's own contents are checked instead, and the result
    is empty. ``signed`` asks for a signature all the same."""
    wanted, now = base_version(version), time.time() if now is None else now
    if not pack.PUBLIC_KEYS and not signed:
        if problems := contents(now, MAX_RELEASE_AGE_DAYS)[0]:
            raise Refused("this catalog can't ship:\n  - " + "\n  - ".join(problems))
        return {}
    try:
        manifest = pack.verify(pack.shipped_manifest(), pack.shipped)
    except pack.PackError as exc:
        raise Refused(f"the app catalog is not a signed, intact pack ({exc}): sign it on the signing machine "
                      "with `scripts/catalog_pack.py sign` (docs/RELEASING.md)") from None
    if manifest.get("release") != wanted:
        raise Refused(f"the app catalog was signed for {manifest.get('release')}, not {wanted}")
    age = (now - float(manifest["captured_at"])) / 86400
    if age > MAX_RELEASE_AGE_DAYS:
        raise Refused(f"the app catalog was read {age:.1f} days ago; a release ships one at most {MAX_RELEASE_AGE_DAYS} days "
                      "old: refresh it and sign it again (docs/RELEASING.md)")
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    commands.add_parser("measure")
    building = commands.add_parser("build-index")  # What ``measure`` starts.
    building.add_argument("snapshot", type=Path)
    building.add_argument("signals", type=Path)
    commands.add_parser("sign").add_argument("--key", type=Path, required=True, help="the encrypted key file")
    verifying = commands.add_parser("verify")
    verifying.add_argument("--version", default="", help="default: src/row_bot/version.py's")
    verifying.add_argument("--signed", action="store_true", help="ask for a signature even while the app ships no key")
    commands.add_parser("develop")
    commands.add_parser("fix-line-endings")
    commands.add_parser("new-key").add_argument("--out", type=Path, required=True, help="where to write the key file")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            if problems := check():
                raise Refused("this catalog can't ship yet:\n  - " + "\n  - ".join(problems))
            print("The app catalog is complete, recent and in budget")
        elif args.command == "measure":
            cost = measure()
            for key, (limit, what) in BUDGET.items():
                print(f"{_figure(cost[key]):>9} of {limit:7,} {what}" + (" (near it)" if WARN * limit <= cost[key] <= limit else ""))
            if problems := over_budget(cost):
                raise Refused("over budget:\n  - " + "\n  - ".join(problems))
        elif args.command == "build-index":
            print(json.dumps(build_index(args.snapshot, args.signals)))
        elif args.command == "sign":
            guard_key_file(args.key)
            manifest = sign(args.key, getpass.getpass("Passphrase of the catalog key: "))
            print(f"Signed catalog {manifest['version']} for Row-Bot {manifest['release']} and its candidates: commit "
                  f"{pack.MANIFEST} with the catalog files")
        elif args.command == "verify":
            manifest = verify_release(args.version or release_version(), signed=args.signed)
            print(f"Catalog {manifest['version']} is signed and intact, for Row-Bot {manifest['release']}" if manifest
                  else "The app catalog is complete and recent; it is not signed, because the app ships no catalog key")
        elif args.command == "fix-line-endings":
            print("Now with LF: " + (", ".join(fix_line_endings(pack.shipped)) or "nothing to change"))
        elif args.command == "develop":
            develop(pack.shipped_manifest())
            print("The app catalog is marked as a development one"
                  + ("; a release needs it signed again" if pack.PUBLIC_KEYS else ""))
        else:
            guard_key_file(args.out)
            passphrase = getpass.getpass("A new passphrase for the catalog key: ")
            if getpass.getpass("The same passphrase again: ") != passphrase:
                raise Refused("the two passphrases differ")
            public = new_key(args.out, passphrase)
            print("The key is made. Add its public half to PUBLIC_KEYS in src/row_bot/integrations/pack.py:")
            print(f'    "{pack.key_id(public)}": "{base64.b64encode(public).decode("ascii")}",')
    except Refused as exc:
        print(f"Refused: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if not os.environ.get("ROW_BOT_DATA_DIR"):  # Never the person's own data, even for an import.
        with tempfile.TemporaryDirectory(prefix="row-bot-catalog-") as scratch:
            os.environ["ROW_BOT_DATA_DIR"] = scratch
            sys.exit(main())
    sys.exit(main())
