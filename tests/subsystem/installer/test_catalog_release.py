"""Signing the app catalog on the release machine: which catalogs may ship, and where the key may be used."""
from __future__ import annotations

import base64
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

import pytest

from row_bot.integrations import apps, brokers, icons, pack, sources
from row_bot.mcp_client import marketplace, registry_signals, registry_snapshot
import scripts.catalog_pack as release
from tests.helpers.catalog_pack import NOW, throwaway_key, use_package, write_parts, write_signed

pytestmark = [pytest.mark.subsystem, pytest.mark.installer, pytest.mark.platform]

PASSPHRASE = "a test's own passphrase"


@pytest.fixture
def outside_ci(monkeypatch):
    for name in ("CI", "GITHUB_ACTIONS"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def key_file(tmp_path, outside_ci, monkeypatch) -> Path:
    # pytest's own folder is inside this checkout; the refusal there has its own test.
    monkeypatch.setattr(release, "in_checkout", lambda path: False)
    path = tmp_path / "keys" / "catalog.pem"
    path.parent.mkdir()
    return path


@pytest.fixture
def machine(monkeypatch, tmp_path, key_file):
    """A release machine whose checkout has a fresh catalog, and whose app trusts the key in ``key_file``."""
    public = release.new_key(key_file, PASSPHRASE)
    package = use_package(monkeypatch, tmp_path, throwaway_key())
    monkeypatch.setattr(pack, "PUBLIC_KEYS", {pack.key_id(public): base64.b64encode(public).decode("ascii")})
    write_parts(package)
    release.develop(pack.shipped_manifest())
    monkeypatch.setattr(pack, "current", pack.resolve)
    monkeypatch.setattr(apps, "_PATH", pack.shipped("apps.json"))
    monkeypatch.setattr(registry_snapshot, "SHIPPED", pack.shipped("registry_snapshot.jsonl.xz"))
    monkeypatch.setattr(registry_signals, "SHIPPED", pack.shipped("registry_signals.json.xz"))
    monkeypatch.setattr(marketplace, "CURATED_STARTER_CATALOG", ["fixture"])
    monkeypatch.setattr(icons, "marks", lambda: {"fixture": {}})
    monkeypatch.setattr(sources, "featured_skills", lambda: {"fixture": {}})
    monkeypatch.setattr(release, "release_version", lambda: "9.8.7")
    monkeypatch.setattr(release, "measure", lambda: dict.fromkeys(release.BUDGET, 1.0))  # Its own test runs it.
    readers = (apps.catalog, apps.digest, brokers.app_names)
    for reader in readers:
        reader.cache_clear()
    yield package
    for reader in readers:
        reader.cache_clear()


def test_a_fresh_catalog_is_signed_for_this_version_and_the_app_accepts_it(machine, key_file):
    assert release.check(now=NOW) == []
    manifest = release.sign(key_file, PASSPHRASE, now=NOW)
    assert manifest["release"] == "9.8.7" and manifest["captured_at"] == NOW
    assert release.verify_release("9.8.7", now=NOW) == manifest
    assert pack.resolve().state == "signed"
    again = release.sign(key_file, PASSPHRASE, now=NOW)
    assert again["version"] == manifest["version"] + ".2"


@pytest.mark.parametrize("cost", release.BUDGET)
def test_a_catalog_over_any_budget_is_not_signed(machine, key_file, monkeypatch, cost):
    limit, what = release.BUDGET[cost]
    before = pack.shipped_manifest().read_bytes()
    monkeypatch.setattr(release, "measure", lambda: {**dict.fromkeys(release.BUDGET, 1.0), cost: limit + 1})
    with pytest.raises(release.Refused) as refusal:
        release.sign(key_file, PASSPHRASE, now=NOW)
    assert f"costs {limit + 1:,} {what}; the budget is {limit:,}" in str(refusal.value)
    assert pack.shipped_manifest().read_bytes() == before
    monkeypatch.setattr(release, "measure", lambda: {key: limit for key, (limit, _what) in release.BUDGET.items()})
    assert release.check(now=NOW) == []  # At the budget is in it.


def test_a_cost_near_its_budget_is_warned_about_and_still_ships(machine, monkeypatch):
    monkeypatch.setattr(release, "measure", lambda: {**dict.fromkeys(release.BUDGET, 1.0), "servers": 200_000})
    warnings = []
    assert release.check(now=NOW, warn=warnings.append) == []
    assert warnings == ["80% of the budget: 200,000 of 250,000 servers"]


def test_a_snapshot_with_the_records_a_release_leaves_out_is_not_signed(machine, key_file):
    snapshot = registry_snapshot.read_snapshot()
    pack.shipped("registry_snapshot.jsonl.xz").write_bytes(registry_snapshot.build_snapshot(
        snapshot["entries"], captured_at=NOW, watermark=snapshot["watermark"]))
    with pytest.raises(release.Refused, match="trim_catalog.py"):
        release.sign(key_file, PASSPHRASE, now=NOW)


@pytest.mark.slow
def test_the_cost_is_measured_on_a_first_build_of_the_shipped_files(tmp_path, monkeypatch, capsys):
    package = use_package(monkeypatch, tmp_path, throwaway_key())
    write_parts(package)
    release.develop(pack.shipped_manifest())
    monkeypatch.setattr(pack, "current", pack.resolve)
    cost = release.measure()
    assert set(cost) == set(release.BUDGET) and not release.over_budget(cost)
    assert 0 < cost["files_mb"] < 0.1 and 0.01 < cost["index_mb"] < 1 and cost["build_seconds"] > 0 and cost["peak_mb"] > 10
    assert not (tmp_path / "data" / "catalogs").exists()  # Nothing of the person's was built.
    pack.shipped("registry_snapshot.jsonl.xz").write_bytes(b"not a snapshot")
    with pytest.raises(release.Refused, match="could not be built"):
        release.measure()


@pytest.mark.slow
def test_a_build_started_from_a_large_process_is_charged_only_its_own_memory():
    """A release run from a big process (a test worker, an editor) was refused for memory the build never used."""
    child = "import scripts.catalog_pack as release; print(release.peak_memory())"
    starter = ("import subprocess, sys; held = b'x' * 400_000_000; "
               f"print(subprocess.run([sys.executable, '-c', {child!r}], capture_output=True, text=True, check=True).stdout)")
    done = subprocess.run([sys.executable, "-c", starter], cwd=release.ROOT, capture_output=True, text=True, check=True, timeout=120)
    assert 5e6 < int(done.stdout) < 200e6


@pytest.mark.parametrize("signed_at", ["9.8.7", "9.8.7-rc.1", "9.8.7-beta.2"])
def test_one_signature_covers_a_version_and_its_candidates(machine, key_file, monkeypatch, signed_at):
    monkeypatch.setattr(release, "release_version", lambda: signed_at)
    manifest = release.sign(key_file, PASSPHRASE, now=NOW)
    assert manifest["release"] == "9.8.7"
    for version in ("9.8.7", "9.8.7-rc.1", "9.8.7-rc3", "9.8.7-rc.12", "9.8.7-beta.2"):
        assert release.verify_release(version, now=NOW) == manifest
    for version in ("9.8.8", "9.8.8-rc.1", "9.8.6", "9.9.0", "9.8.70", "9.8.7.1", "19.8.7"):
        with pytest.raises(release.Refused, match=r"signed for 9\.8\.7, not "):
            release.verify_release(version, now=NOW)
    for version in ("", "latest", "9.8.7-final", "9.8.7.post1", "9.8.7+local"):
        with pytest.raises(release.Refused, match="not a version|neither a release"):
            release.verify_release(version, now=NOW)


def test_a_changed_catalog_needs_a_new_signature_for_the_next_candidate(machine, key_file):
    release.sign(key_file, PASSPHRASE, now=NOW)
    path = pack.shipped("skills.json")
    path.write_bytes(path.read_bytes().replace(b"[]", b"[ ]"))
    with pytest.raises(release.Refused, match="pack_part_changed"):
        release.verify_release("9.8.7-rc.2", now=NOW)
    release.develop(pack.shipped_manifest())
    release.sign(key_file, PASSPHRASE, now=NOW)
    release.verify_release("9.8.7-rc.2", now=NOW)


def test_the_gate_refuses_a_catalog_older_than_thirty_days(machine, key_file):
    """Signed at the most its own check allows, it can still be released up to 30 days after it was read."""
    release.sign(key_file, PASSPHRASE, now=NOW + 14 * 86400)
    release.verify_release("9.8.7", now=NOW + 30 * 86400)
    with pytest.raises(release.Refused, match="at most 30 days old"):
        release.verify_release("9.8.7", now=NOW + 30 * 86400 + 60)


def test_the_gate_refuses_a_development_or_changed_catalog(machine, key_file):
    with pytest.raises(release.Refused, match="not a signed, intact pack"):
        release.verify_release("9.8.7")
    release.sign(key_file, PASSPHRASE, now=NOW)
    path = pack.shipped("skills.json")
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(release.Refused, match="pack_part_changed"):
        release.verify_release("9.8.7")


@pytest.fixture
def no_key(machine, monkeypatch):
    """The same checkout, of an app that ships no catalog key."""
    monkeypatch.setattr(pack, "PUBLIC_KEYS", {})
    return machine


def test_without_a_key_the_gate_takes_a_whole_recent_catalog(no_key, capsys, monkeypatch):
    assert release.verify_release("9.8.7", now=NOW + 30 * 86400) == {}
    with pytest.raises(release.Refused, match="at most 30 days old"):
        release.verify_release("9.8.7", now=NOW + 31 * 86400)
    with pytest.raises(release.Refused, match="not a version"):
        release.verify_release("latest", now=NOW)
    # What a cut asks, to know whether to keep a catalog: there is no signature to keep it for.
    with pytest.raises(release.Refused, match="not a signed, intact pack"):
        release.verify_release("9.8.7", now=NOW, signed=True)
    monkeypatch.setattr(release.time, "time", lambda: NOW)
    assert release.main(["verify", "--version", "9.8.7"]) == 0
    assert "not signed" in capsys.readouterr().out


@pytest.mark.parametrize(("part", "damage", "reason"), [
    ("registry_snapshot.jsonl.xz", lambda data: data[:40], "do not load"),
    ("registry_signals.json.xz", lambda data: registry_signals.encode(
        captured_at=NOW, snapshot_digest="another", repositories={}, records={}), "another Registry snapshot"),
    ("skills.json", lambda data: data.replace(b"\n", b"\r\n") + b"\r\n", "line endings"),
])
def test_without_a_key_the_gate_still_refuses_a_damaged_catalog(no_key, part, damage, reason):
    path = pack.shipped(part)
    path.write_bytes(damage(path.read_bytes()))
    with pytest.raises(release.Refused, match=reason):
        release.verify_release("9.8.7", now=NOW)


def test_without_its_key_a_signed_catalog_is_refused(machine, key_file, monkeypatch):
    release.sign(key_file, PASSPHRASE, now=NOW)
    monkeypatch.setattr(pack, "PUBLIC_KEYS", {})
    with pytest.raises(release.Refused, match="pack_signature_invalid"):
        release.verify_release("9.8.7", now=NOW)


def test_the_gates_command_fails_closed(machine, capsys):
    assert release.main(["verify", "--version", "9.8.7"]) == 1
    assert "Refused" in capsys.readouterr().err


def test_an_old_or_mismatched_catalog_is_never_signed(machine, key_file):
    before = pack.shipped_manifest().read_bytes()
    with pytest.raises(release.Refused, match="Registry snapshot is 15 days old") as refusal:
        release.sign(key_file, PASSPHRASE, now=NOW + 15 * 86400)
    assert "quality signals are 15 days old" in str(refusal.value)
    pack.shipped("registry_signals.json.xz").write_bytes(
        registry_signals.encode(captured_at=NOW, snapshot_digest="another", repositories={}, records={}))
    with pytest.raises(release.Refused, match="another Registry snapshot"):
        release.sign(key_file, PASSPHRASE, now=NOW)
    assert pack.shipped_manifest().read_bytes() == before


def test_windows_line_endings_are_never_signed_and_one_command_fixes_every_file(machine, key_file, capsys):
    old = ("apps.json", "icons.json", "skills.json")
    before = {name: pack.shipped(name).read_bytes().replace(b", ", b",\n") for name in old}
    for name in old:
        pack.shipped(name).write_bytes(before[name].replace(b"\n", b"\r\n"))
    with pytest.raises(release.Refused) as refusal:
        release.sign(key_file, PASSPHRASE, now=NOW)
    said = str(refusal.value)
    assert "apps.json, icons.json, skills.json have Windows line endings" in said and "catalog_pack.py fix-line-endings" in said
    with pytest.raises(release.Refused, match="apps.json, icons.json, skills.json"):
        release.build_manifest(pack.shipped, version="2026.12.11", release="9.8.7", captured_at=NOW)
    assert release.main(["fix-line-endings"]) == 0 and "apps.json, icons.json, skills.json" in capsys.readouterr().out
    assert {name: pack.shipped(name).read_bytes() for name in old} == before
    release.sign(key_file, PASSPHRASE, now=NOW)
    assert release.main(["fix-line-endings"]) == 0 and "nothing to change" in capsys.readouterr().out


def test_a_signed_catalog_with_windows_line_endings_says_so_rather_than_that_it_was_changed(machine, key_file):
    release.sign(key_file, PASSPHRASE, now=NOW)
    path = pack.shipped("icons.json")
    path.write_bytes(path.read_bytes() + b"\r\n")
    problem, = release.check(now=NOW)
    assert "icons.json has Windows line endings" in problem


def test_a_key_the_app_does_not_ship_cannot_sign(machine, key_file, monkeypatch):
    monkeypatch.setattr(pack, "PUBLIC_KEYS", {})
    before = pack.shipped_manifest().read_bytes()
    with pytest.raises(release.Refused, match="public half"):
        release.sign(key_file, PASSPHRASE, now=NOW)
    assert pack.shipped_manifest().read_bytes() == before


def test_the_key_file_is_encrypted_and_never_overwritten(key_file):
    with pytest.raises(release.Refused, match="passphrase"):
        release.new_key(key_file, "short")
    assert not key_file.exists()
    public = release.new_key(key_file, PASSPHRASE)
    data = key_file.read_bytes()
    assert b"ENCRYPTED PRIVATE KEY" in data
    assert release.public_bytes(release.read_key(key_file, PASSPHRASE)) == public
    with pytest.raises(release.Refused, match="passphrase is wrong"):
        release.read_key(key_file, PASSPHRASE + "!")
    with pytest.raises(release.Refused, match="already exists"):
        release.new_key(key_file, PASSPHRASE)
    assert key_file.read_bytes() == data


@pytest.mark.parametrize("name", ["CI", "GITHUB_ACTIONS"])
def test_ci_can_neither_make_nor_use_a_key(key_file, monkeypatch, capsys, name):
    release.new_key(key_file, PASSPHRASE)
    monkeypatch.setenv(name, "true")
    monkeypatch.setattr(release.getpass, "getpass", lambda prompt: pytest.fail("asked for a passphrase in CI"))
    for command in (["sign", "--key", str(key_file)], ["new-key", "--out", str(key_file.with_name("other.pem"))]):
        assert release.main(command) == 1
        assert "never used in CI" in capsys.readouterr().err
    with pytest.raises(release.Refused, match="never used in CI"):
        release.read_key(key_file, PASSPHRASE)
    assert not key_file.with_name("other.pem").exists()


def test_a_missing_folder_is_said_before_a_passphrase_is_asked_for(key_file, monkeypatch, capsys):
    monkeypatch.setattr(release.getpass, "getpass", lambda prompt: pytest.fail("asked for a passphrase"))
    assert release.main(["new-key", "--out", str(key_file.parent / "nowhere" / "catalog.pem")]) == 1
    assert "make it first" in capsys.readouterr().err


def test_a_key_inside_a_checkout_is_refused(tmp_path, outside_ci):
    checkout = tmp_path / "checkout"
    (checkout / "keys").mkdir(parents=True)
    (checkout / ".git").write_text("gitdir: elsewhere", encoding="utf-8")  # A worktree's, as well as a clone's folder.
    with pytest.raises(release.Refused, match="outside every git checkout"):
        release.new_key(checkout / "keys" / "catalog.pem", PASSPHRASE)
    assert not list((checkout / "keys").iterdir())


def test_the_development_marker_remembers_the_last_signed_version(machine):
    write_signed(throwaway_key(), version="2026.12.10.3")
    for _ in range(2):  # Marking it again keeps the version too.
        release.develop(pack.shipped_manifest())
        assert json.loads(pack.shipped_manifest().read_text(encoding="utf-8")) == {"development": True, "after": "2026.12.10.3"}
    assert pack.resolve().state == "development"


def test_pack_versions_only_move_forward():
    day = datetime(2026, 12, 24, tzinfo=timezone.utc)
    assert release.next_version(day, "") == release.next_version(day, "2026.12.23.7") == "2026.12.24"
    assert release.next_version(day, "2026.12.24") == "2026.12.24.2"
    assert release.next_version(day, "2026.12.24.2") == "2026.12.24.3"
    with pytest.raises(release.Refused, match="clock"):
        release.next_version(day, "2026.12.25")
