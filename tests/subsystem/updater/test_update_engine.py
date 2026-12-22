"""The background update engine end to end against fakes (no network, no pip).

idle → downloading → staging → ready → applying → verified, plus failed with a
reason and retry, persisted across restarts. Staging builds the new version
next to the running one without writing to it, and a failure leaves
``state.json`` untouched.
"""

from __future__ import annotations

import json
import os
import plistlib
import threading
from pathlib import Path

import pytest

from row_bot import install_layout
from row_bot.install_layout import InstallLayout
from row_bot.updates import switcher
from row_bot.updates.downloader import DownloadError
from row_bot.updates.engine import EngineError, UpdateEngine, mac_host_too_old
from row_bot.updates.stager import Stager
from tests.fixtures.updates import (
    FakeRunner,
    FakeTransport,
    make_install,
    make_release,
    serve,
    site_packages,
    tree_fingerprint,
)

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _engine(layout, transport, runner=None, *, activity=None, relaunches=None, **overrides):
    runner = runner or FakeRunner()

    def stager(layout_, **kwargs):
        return Stager(layout_, runner=runner, clone_method="hardlink", **kwargs)

    options = dict(
        transport=transport,
        stager_factory=stager,
        activity=activity or (lambda: []),
        relaunch=lambda: (relaunches.append(True) if relaunches is not None else None) or True,
        environment=lambda: ({}, ["py3-none-any"]),
        python_version=lambda: "3.12.13",
        platform_id=lambda: "linux-x86_64",
        host_too_old=lambda: False,
        background=False,
        sleep=lambda _seconds: None,
    )
    options.update(overrides)
    return UpdateEngine(layout, **options)


def _state_bytes(layout) -> bytes:
    return (layout.root / install_layout.STATE_FILE).read_bytes()


def test_a_release_is_downloaded_staged_and_ready_without_touching_the_running_version(tmp_path):
    layout = make_install(tmp_path)
    before = tree_fingerprint(layout.version_root)
    release = make_release()
    transport = FakeTransport(serve(release))
    runner = FakeRunner()
    engine = _engine(layout, transport, runner)

    assert engine.start(release.files)

    status = engine.status()
    assert status.phase == "ready", status
    assert status.version == "5.2.1"
    staged = layout.versions_dir / "5.2.1"
    assert (staged / "app" / "launcher.py").read_bytes() == b"# launcher 2\n"
    assert (staged / "app" / "static" / "buddy.json").read_bytes() == b'{"buddy": 2}\n'
    site = site_packages(staged)
    names = sorted(path.name for path in site.glob("*.dist-info"))
    assert names == ["added-0.5.dist-info", "alpha-1.1.dist-info", "beta_lib-2.0.dist-info", "pip-26.0.dist-info"]
    metadata = json.loads((staged / "version.json").read_text(encoding="utf-8"))
    assert metadata["source"] == "update" and metadata["runtime"] == "sync"
    assert not (layout.versions_dir / "5.2.1.staging").exists()
    state = install_layout.read_state(layout.root)
    assert state.active == "5.2.0" and state.ready["version"] == "5.2.1"
    assert state.pending_verification is False and state.previous is None
    # Only the changed wheels were fetched, and nothing of the running version changed.
    assert transport.count("files.pythonhosted.org") == 2
    assert tree_fingerprint(layout.version_root) == before
    # pip ran with hashes from local files only, then compile and both self-tests.
    assert runner.labels() == ["pip", "compile", "compile", "dependencies", "server_import"]
    pip = runner.commands[0]
    assert {"--no-index", "--no-deps", "--require-hashes"} <= set(pip)
    # Downloads are gone once the version is ready.
    assert not (layout.root / ".updates" / "5.2.1").exists()


def test_an_update_without_room_is_refused_before_anything_downloads(tmp_path, monkeypatch):
    from row_bot import disk_space

    layout = make_install(tmp_path)
    before = tree_fingerprint(layout.version_root)
    release = make_release()
    transport = FakeTransport(serve(release))
    monkeypatch.setattr(disk_space, "free_bytes", lambda _path: 200_000_000)
    engine = _engine(layout, transport)

    engine.start(release.files)

    status = engine.status()
    assert (status.phase, status.error, status.retryable) == ("failed", "disk", True)
    assert status.message.startswith("There isn't enough free disk space to prepare the update. Needs ")
    assert status.message.endswith("200 MB free on " + disk_space.drive_name(layout.root) + ".")
    assert transport.count("files.pythonhosted.org") == 0, "no package was fetched"
    assert not (layout.versions_dir / "5.2.1").exists() and tree_fingerprint(layout.version_root) == before


def test_unchanged_assets_and_lock_reuse_the_running_versions_files(tmp_path):
    layout = make_install(tmp_path)
    app = layout.version_root / "app"
    release = make_release(
        lock=b"lock-1",
        assets={"static/buddy.json": (app / "static" / "buddy.json").read_bytes(),
                "sounds/ding.wav": (app / "sounds" / "ding.wav").read_bytes()},
    )
    transport = FakeTransport(serve(release))
    runner = FakeRunner()
    engine = _engine(layout, transport, runner)

    engine.start(release.files)

    assert engine.status().phase == "ready"
    assert transport.count("row-bot-assets") == 0
    assert transport.count("row-bot-pylock") == 0
    assert transport.count("pythonhosted") == 0
    assert "pip" not in runner.labels()
    staged = layout.versions_dir / "5.2.1"
    reused = staged / "app" / "static" / "buddy.json"
    assert reused.read_bytes() == (app / "static" / "buddy.json").read_bytes()
    # A copy, not a link: bundled files are read only as single-link files (B366), in either version.
    assert reused.stat().st_ino != (app / "static" / "buddy.json").stat().st_ino
    assert reused.stat().st_nlink == 1 and (app / "static" / "buddy.json").stat().st_nlink == 1
    from row_bot.buddy.assets import read_buddy_asset

    for version_app in (app, staged / "app"):  # Buddy's strict reader loads it in both versions.
        static = version_app / "static"
        assert read_buddy_asset(static / "buddy.json", root=static) == reused.read_bytes()


def test_a_failed_self_test_removes_the_staging_folder_and_leaves_state_untouched(tmp_path):
    layout = make_install(tmp_path)
    state_before = _state_bytes(layout)
    release = make_release()
    engine = _engine(layout, FakeTransport(serve(release)), FakeRunner(fail="server_import"))

    engine.start(release.files)

    status = engine.status()
    assert status.phase == "failed"
    assert status.error == "self_test" and status.retryable
    assert not (layout.versions_dir / "5.2.1.staging").exists()
    assert not (layout.versions_dir / "5.2.1").exists()
    assert _state_bytes(layout) == state_before


def test_an_interrupted_download_resumes_with_a_range_request(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    transport = FakeTransport(serve(release))
    code_url = release.files.files[f"row-bot-code-{release.version}.tar.xz"][0]
    transport.drop_after[code_url] = 100
    engine = _engine(layout, transport)

    engine.start(release.files)

    assert engine.status().phase == "ready"
    ranges = [rng for url, rng in transport.requests if url == code_url]
    assert ranges == [None, "bytes=100-"]


def test_a_download_failure_is_retryable_and_keeps_what_was_downloaded(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    transport = FakeTransport(serve(release))
    pylock_url = release.files.files[f"row-bot-pylock-{release.version}.toml"][0]
    engine = _engine(layout, transport)

    # The lock export is unreachable: every attempt fails with a server error.
    original = transport.open

    def unavailable(url, *, headers, timeout):
        if url == pylock_url:
            raise DownloadError("HTTP 503", retryable=True)
        return original(url, headers=headers, timeout=timeout)

    transport.open = unavailable
    engine.start(release.files)
    status = engine.status()
    assert status.phase == "failed" and status.error == "download" and status.retryable
    work = layout.root / ".updates" / release.version
    assert (work / f"row-bot-code-{release.version}.tar.xz").is_file()

    transport.open = original
    code_requests = transport.count("row-bot-code")
    assert engine.start(release.files)
    assert engine.status().phase == "ready"
    # The code archive was already complete: reused, not fetched again.
    assert transport.count("row-bot-code") == code_requests


def test_a_tampered_part_is_rejected_and_its_download_discarded(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    served = serve(release)
    code_url = release.files.files[f"row-bot-code-{release.version}.tar.xz"][0]
    served[code_url] = b"X" * len(served[code_url])
    engine = _engine(layout, FakeTransport(served))

    engine.start(release.files)

    status = engine.status()
    assert status.phase == "failed" and status.error == "integrity"
    assert not (layout.root / ".updates" / release.version).exists()
    assert install_layout.read_state(layout.root).ready is None


def test_a_new_python_or_a_library_without_wheels_needs_the_full_installer(tmp_path):
    layout = make_install(tmp_path)
    for release in (make_release(python="3.13.2"), make_release(no_wheel=["alpha"])):
        engine = _engine(layout, FakeTransport(serve(release)))
        engine.start(release.files)
        status = engine.status()
        assert status.phase == "failed" and status.error == "full_installer"
        assert status.retryable is False
        assert status.full_installer_url.startswith("https://github.com/")
        assert not (layout.versions_dir / release.version).exists()


def test_under_a_macos_app_older_than_the_minimum_an_update_needs_the_full_installer(tmp_path):
    """A background update leaves the app (its menu-bar item) as it was, so an old one gets the DMG (S13)."""
    layout = make_install(tmp_path)
    release = make_release()
    transport = FakeTransport(serve(release))
    engine = _engine(layout, transport, host_too_old=lambda: True)
    engine.start(release.files)
    status = engine.status()
    assert status.phase == "failed" and status.error == "full_installer" and status.retryable is False
    assert "menu-bar app" in status.message and "Open Row-Bot" in status.message
    assert status.full_installer_url.startswith("https://github.com/")
    assert transport.requests == []
    assert not (layout.versions_dir / release.version).exists()


def _mac_app(tmp_path, version):
    contents = tmp_path / "Row-Bot.app" / "Contents"
    (contents / "MacOS").mkdir(parents=True)
    program = contents / "MacOS" / "Row-Bot"
    program.write_bytes(b"")
    if version is not None:
        (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleShortVersionString": version}))
    return {"ROW_BOT_NATIVE_TRAY_HOST": "1", "ROW_BOT_HOST_EXECUTABLE": str(program)}


@pytest.mark.parametrize(("version", "too_old"), [("5.5.0", True), ("5.2.1", True), ("5.5.1", False), ("5.6.0", False)])
def test_the_macos_apps_own_version_decides_whether_it_is_too_old(tmp_path, version, too_old):
    assert mac_host_too_old(_mac_app(tmp_path, version)) is too_old


def test_an_app_older_than_5_3_is_too_old_and_an_unreadable_one_or_no_app_is_not(tmp_path):
    # Before 5.3 the app didn't name its program; a version it can't read never blocks an update.
    assert mac_host_too_old({"ROW_BOT_NATIVE_TRAY_HOST": "1"}) is True
    assert mac_host_too_old(_mac_app(tmp_path / "none", None)) is False
    broken = _mac_app(tmp_path / "broken", "5.5.0")
    (Path(broken["ROW_BOT_HOST_EXECUTABLE"]).parent.parent / "Info.plist").write_bytes(b"not a plist")
    assert mac_host_too_old(broken) is False
    assert mac_host_too_old({}) is False
    assert mac_host_too_old({"ROW_BOT_HOST_EXECUTABLE": broken["ROW_BOT_HOST_EXECUTABLE"]}) is False


def test_ready_survives_a_restart_and_restart_now_switches_and_relaunches(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    _engine(layout, FakeTransport(serve(release))).start(release.files)

    relaunches: list[bool] = []
    busy = ["An agent is working"]
    engine = _engine(layout, FakeTransport({}), activity=lambda: list(busy), relaunches=relaunches)
    assert engine.status().phase == "ready" and engine.status().version == "5.2.1"

    with pytest.raises(EngineError) as refused:
        engine.apply(when="now")
    assert refused.value.code == "update_restart_busy"
    assert refused.value.detail == busy
    assert install_layout.read_state(layout.root).active == "5.2.0"

    engine.apply(when="now", force=True)
    assert relaunches == [True]
    state = install_layout.read_state(layout.root)
    assert (state.active, state.previous, state.ready) == ("5.2.1", "5.2.0", None)
    assert state.pending_verification is True and state.unverified_launches == 0
    assert engine.status().phase == "applying"

    # The new version starts: the engine there reports it verified.
    new_layout = InstallLayout(layout.kind, layout.root, "5.2.1", layout.versions_dir / "5.2.1")
    after = _engine(new_layout, FakeTransport({}))
    assert after.status().phase == "verified"
    assert after.status().version == "5.2.1"


def test_when_idle_waits_for_running_work(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    _engine(layout, FakeTransport(serve(release))).start(release.files)
    busy = ["A workflow is running"]
    relaunches: list[bool] = []
    engine = _engine(layout, FakeTransport({}), activity=lambda: list(busy), relaunches=relaunches)

    assert engine.apply(when="when_idle").apply_when == "when_idle"
    assert engine.apply_when_idle_once() is True
    assert relaunches == []
    busy.clear()
    assert engine.apply_when_idle_once() is False
    assert relaunches == [True]
    assert install_layout.read_state(layout.root).active == "5.2.1"


def test_quitting_applies_a_ready_update(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    engine = _engine(layout, FakeTransport(serve(release)))
    engine.start(release.files)
    engine.apply(when="on_quit")
    assert install_layout.read_state(layout.root).active == "5.2.0"

    assert switcher.apply_on_quit(layout) == "5.2.1"
    state = install_layout.read_state(layout.root)
    assert (state.active, state.previous, state.pending_verification) == ("5.2.1", "5.2.0", True)
    # Nothing is ready any more: a second quit changes nothing.
    assert switcher.apply_on_quit(layout) is None


def test_a_rolled_back_update_is_reported_after_the_restart(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    engine = _engine(layout, FakeTransport(serve(release)))
    engine.start(release.files)
    engine.apply(when="now", force=True)
    # The native launcher gave up on 5.2.1 after two failed starts.
    _launcher_gives_up(layout)

    again = _engine(layout, FakeTransport({}))
    status = again.status()
    assert status.phase == "failed" and status.error == "rolled_back"


def test_an_interrupted_staging_is_cleaned_up_at_the_next_start(tmp_path):
    layout = make_install(tmp_path)
    work = layout.root / ".updates"
    work.mkdir()
    (work / "engine.json").write_text(json.dumps({"schema": 1, "phase": "staging", "version": "5.2.1"}), encoding="utf-8")
    leftover = layout.versions_dir / "5.2.1.staging"
    (leftover / "python").mkdir(parents=True)

    engine = _engine(layout, FakeTransport({}))

    assert engine.status().phase == "idle"
    assert not leftover.exists()


def test_cancel_stops_between_reads_and_keeps_the_partial_download(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    transport = FakeTransport(serve(release))
    engine = _engine(layout, transport)
    original = transport.open

    def open_and_cancel(url, *, headers, timeout):
        response = original(url, headers=headers, timeout=timeout)
        if "row-bot-code" in url:
            engine.cancel()
        return response

    transport.open = open_and_cancel
    engine.start(release.files)

    assert engine.status().phase == "idle"
    assert install_layout.read_state(layout.root).ready is None
    assert (layout.root / ".updates" / release.version / "update.json").is_file()


def test_after_a_verified_start_old_versions_go_but_previous_stays(tmp_path):
    layout = make_install(tmp_path)
    from tests.fixtures.updates import make_version

    make_version(layout.versions_dir, "5.1.0", dists={"pip": "26.0"})
    make_version(layout.versions_dir, "5.2.1", dists={"pip": "26.0"})
    state = install_layout.read_state(layout.root)
    state.active, state.previous = "5.2.1", "5.2.0"
    install_layout.write_state(layout.root, state)
    running = InstallLayout(layout.kind, layout.root, "5.2.1", layout.versions_dir / "5.2.1")
    (layout.root / ".updates" / "5.1.9").mkdir(parents=True)

    engine = _engine(running, FakeTransport({}))
    assert engine.cleanup_after_verified_start(wait=1, poll=0) == ["5.1.0"]
    assert sorted(path.name for path in layout.versions_dir.iterdir()) == ["5.2.0", "5.2.1"]
    assert not (layout.root / ".updates" / "5.1.9").exists()

    # While the start still waits for verification nothing is deleted.
    make_version(layout.versions_dir, "5.0.0", dists={"pip": "26.0"})
    state.pending_verification = True
    install_layout.write_state(layout.root, state)
    assert engine.cleanup_after_verified_start(wait=0) == []
    assert (layout.versions_dir / "5.0.0").exists()


def test_a_version_folder_name_from_a_release_cannot_escape_the_install(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    bad = release.files.__class__(**{**release.files.__dict__, "version": "../evil"})
    engine = _engine(layout, FakeTransport(serve(release)))
    with pytest.raises(EngineError):
        engine.start(bad)
    assert not (tmp_path / "evil").exists()


@pytest.mark.skipif(os.name == "nt", reason="the Linux current link needs symlinks")
def test_linux_switch_moves_the_current_link(tmp_path):
    from row_bot.install_layout import InstallKind

    layout = make_install(tmp_path, kind=InstallKind.LINUX)
    install_layout.set_linux_current(layout.root, "5.2.0")
    release = make_release()
    engine = _engine(layout, FakeTransport(serve(release)))
    engine.start(release.files)
    engine.apply(when="now", force=True)
    assert install_layout.linux_current_version(layout.root) == "5.2.1"


def _launcher_gives_up(layout) -> None:
    """The launcher's start after the switched-to version failed to start twice.

    ``install_layout begin-launch`` is what the Linux wrapper runs (the Windows
    launcher and the macOS host apply the same rule): back to ``previous``,
    and on Linux the ``current`` link moves back too.
    """
    state = install_layout.load_state(layout.root, layout.kind)
    state.unverified_launches = install_layout.MAX_UNVERIFIED_LAUNCHES
    install_layout.write_state(layout.root, state)
    command = ["begin-launch", "--root", str(layout.root), "--kind", layout.kind.value]
    assert install_layout.main(command) == 0
    after = install_layout.load_state(layout.root, layout.kind)
    assert after.active == layout.version and after.last_rollback["from"] != layout.version


def _saved_phase(layout) -> dict:
    return json.loads((layout.root / ".updates" / "engine.json").read_text(encoding="utf-8"))


def test_a_rollback_after_quitting_into_an_update_is_reported_once_and_held_back(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    engine = _engine(layout, FakeTransport(serve(release)))
    engine.start(release.files)
    engine.apply(when="on_quit")
    # The launcher switches while Row-Bot quits; the engine never sees "applying".
    assert switcher.apply_on_quit(layout) == "5.2.1"
    state = install_layout.read_state(layout.root)
    assert (state.extra["switched_from"], state.extra["switched_to"]) == ("5.2.0", "5.2.1")
    assert state.extra["switched_at"]
    _launcher_gives_up(layout)

    after = _engine(layout, FakeTransport({}))
    status = after.status()
    assert (status.phase, status.version, status.error, status.retryable) == ("failed", "5.2.1", "rolled_back", False)
    assert _saved_phase(layout)["phase"] == "failed"  # reconciled and saved, not only shown
    assert switcher.held_back(layout) == ("5.2.1", "rolled_back")

    # Seen (a new check acknowledges it): not reported again at the next start.
    after.acknowledge()
    assert _engine(layout, FakeTransport({})).status().phase == "idle"
    # An explicit Download may still prepare it again.
    again = _engine(layout, FakeTransport(serve(release)))
    assert again.start(release.files) and again.status().phase == "ready"


def test_after_repair_the_version_left_is_offered_again_without_downloading(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    _engine(layout, FakeTransport(serve(release))).start(release.files)
    _engine(layout, FakeTransport({})).apply(when="now", force=True)
    newer = InstallLayout(layout.kind, layout.root, "5.2.1", layout.versions_dir / "5.2.1")
    _engine(newer, FakeTransport({})).rollback()  # Repair: back to 5.2.0
    assert switcher.held_back(layout) == ("5.2.1", "repair")

    nothing = FakeTransport({})
    engine = _engine(layout, nothing)
    assert engine.start(release.files) is True
    status = engine.status()
    assert (status.phase, status.version) == ("ready", "5.2.1")
    assert "still installed" in (status.message or "")
    assert nothing.requests == []  # not one byte downloaded
    assert install_layout.read_state(layout.root).ready["version"] == "5.2.1"
    engine.apply(when="now", force=True)
    state = install_layout.read_state(layout.root)
    assert (state.active, state.previous) == ("5.2.1", "5.2.0")

    # Switching forward with Repair leaves an older version: nothing to hold back.
    _engine(layout, FakeTransport({})).rollback()
    _engine(newer, FakeTransport({})).rollback()
    state = install_layout.read_state(layout.root)
    assert state.active == "5.2.1" and state.last_rollback["from"] == "5.2.0"
    assert switcher.held_back(newer) is None


@pytest.mark.parametrize("gone", [True, False], ids=["its-files-are-gone", "it-does-not-start"])
def test_going_back_that_fails_is_said_after_the_restart(tmp_path, gone):
    import shutil

    from tests.fixtures.updates import make_version

    layout = make_install(tmp_path, "5.2.1")
    old = make_version(layout.versions_dir, "5.2.0", dists={"pip": "26.0"})
    state = install_layout.read_state(layout.root)
    state.previous = "5.2.0"
    install_layout.write_state(layout.root, state)
    if layout.kind is install_layout.InstallKind.LINUX:
        install_layout.set_linux_current(layout.root, "5.2.1")
    assert _engine(layout, FakeTransport({})).rollback() == "5.2.0"
    if gone:  # As the macOS host does: the version there is starts with a clean state.
        shutil.rmtree(old)
        install_layout.write_state(layout.root, install_layout.new_state("5.2.1"))
        if layout.kind is install_layout.InstallKind.LINUX:
            install_layout.set_linux_current(layout.root, "5.2.1")
    else:
        _launcher_gives_up(layout)

    after = _engine(layout, FakeTransport({}))
    status = after.status()
    assert (status.phase, status.version, status.error) == ("failed", "5.2.0", "not_gone_back")
    assert "still on 5.2.1" in status.message
    after.acknowledge()
    assert _engine(layout, FakeTransport({})).status().phase == "idle"


def test_going_back_that_works_says_nothing_failed(tmp_path):
    from tests.fixtures.updates import make_version

    layout = make_install(tmp_path, "5.2.1")
    make_version(layout.versions_dir, "5.2.0", dists={"pip": "26.0"})
    state = install_layout.read_state(layout.root)
    state.previous = "5.2.0"
    install_layout.write_state(layout.root, state)
    _engine(layout, FakeTransport({})).rollback()

    older = InstallLayout(layout.kind, layout.root, "5.2.0", layout.versions_dir / "5.2.0")
    assert _engine(older, FakeTransport({})).status().phase == "verified"


def test_the_active_version_is_refused_before_anything_is_downloaded(tmp_path):
    layout = make_install(tmp_path)
    state = install_layout.read_state(layout.root)
    state.active = "5.2.1"  # switched by another Row-Bot; this one still runs 5.2.0
    install_layout.write_state(layout.root, state)
    from tests.fixtures.updates import make_version

    make_version(layout.versions_dir, "5.2.1", dists={"pip": "26.0"})
    release = make_release()
    transport = FakeTransport(serve(release))
    engine = _engine(layout, transport)
    assert engine.start(release.files) is False
    assert (engine.status().phase, engine.status().error) == ("failed", "installed")
    assert transport.requests == []


def test_a_stale_applying_state_is_reset_and_saved(tmp_path):
    layout = make_install(tmp_path)
    work = layout.root / ".updates"
    work.mkdir()
    # Applying 5.2.1, but the install neither runs nor starts it (an installer
    # put 5.2.0 back): nothing is being applied any more.
    (work / "engine.json").write_text(
        json.dumps({"schema": 1, "phase": "applying", "version": "5.2.1", "apply_when": "now"}), encoding="utf-8")
    assert _engine(layout, FakeTransport({})).status().phase == "idle"
    assert _saved_phase(layout)["phase"] == "idle"

    # Applying the version that now runs: verified, and saved as such.
    (work / "engine.json").write_text(
        json.dumps({"schema": 1, "phase": "applying", "version": "5.2.0", "apply_when": "now"}), encoding="utf-8")
    assert _engine(layout, FakeTransport({})).status().phase == "verified"
    assert _saved_phase(layout)["phase"] == "verified"
    # Still said at the next start of that version.
    assert _engine(layout, FakeTransport({})).status().message == "Row-Bot is now 5.2.0."


def test_an_update_verified_before_another_version_was_installed_is_history(tmp_path):
    """The last background update ended on 5.1.9; then the full installer put 5.2.0 over it."""
    layout = make_install(tmp_path)
    work = layout.root / ".updates"
    work.mkdir()
    (work / "engine.json").write_text(json.dumps({
        "schema": 1, "phase": "verified", "version": "5.1.9", "message": "Row-Bot is now 5.1.9.",
        "noted_rollback": "2026-12-01T00:00:00Z"}), encoding="utf-8")

    status = _engine(layout, FakeTransport({})).status()

    assert (status.phase, status.version, status.message) == ("idle", None, None)
    saved = _saved_phase(layout)
    assert (saved["phase"], saved["noted_rollback"]) == ("idle", "2026-12-01T00:00:00Z")  # Told once, still.


def _failed_update(layout, version: str):
    work = layout.root / ".updates"
    (work / version / "wheels").mkdir(parents=True)
    (work / version / "wheels" / "pandas-3.1.2-py3-none-any.whl").write_bytes(b"wheel")
    (work / "engine.json").write_text(json.dumps({
        "schema": 1, "phase": "failed", "version": version, "error": "self_test", "retryable": True,
        "message": f"Version {version} could not be prepared.",
    }), encoding="utf-8")
    return work / version


def test_a_failed_update_to_the_version_now_running_is_cleared_with_its_downloads(tmp_path):
    # The update failed, then the person ran the full installer of that version.
    layout = make_install(tmp_path)
    running = tree_fingerprint(layout.version_root)
    downloads = _failed_update(layout, "5.2.0")

    status = _engine(layout, FakeTransport({})).status()

    assert (status.phase, status.error, status.message) == ("idle", None, None)
    assert _saved_phase(layout)["phase"] == "idle"
    assert not downloads.exists()
    assert tree_fingerprint(layout.version_root) == running  # versions/ is never touched


@pytest.mark.parametrize("version", ["..", "", ".", "../versions/5.2.0"])
def test_a_failed_record_with_an_odd_version_removes_nothing(tmp_path, version):
    layout = make_install(tmp_path)
    work = layout.root / ".updates"
    work.mkdir()
    (work / "5.2.0" / "wheels").mkdir(parents=True)
    (work / "engine.json").write_text(json.dumps({
        "schema": 1, "phase": "failed", "version": version, "error": "self_test", "retryable": True,
    }), encoding="utf-8")
    install = tree_fingerprint(layout.root)

    _engine(layout, FakeTransport({})).status()

    assert {name: entry for name, entry in tree_fingerprint(layout.root).items() if not name.startswith(".updates/")} == {
        name: entry for name, entry in install.items() if not name.startswith(".updates/")
    }
    assert (work / "5.2.0" / "wheels").is_dir()


def test_a_failed_update_to_a_newer_version_stays_until_retried(tmp_path):
    layout = make_install(tmp_path)
    downloads = _failed_update(layout, "5.2.1")

    status = _engine(layout, FakeTransport({})).status()

    assert (status.phase, status.version, status.error, status.retryable) == ("failed", "5.2.1", "self_test", True)
    assert (downloads / "wheels" / "pandas-3.1.2-py3-none-any.whl").is_file()


def test_an_interrupted_staging_is_left_alone_while_another_row_bot_holds_the_install(tmp_path):
    layout = make_install(tmp_path)
    work = layout.root / ".updates"
    work.mkdir()
    (work / "engine.json").write_text(json.dumps({"schema": 1, "phase": "staging", "version": "5.2.1"}), encoding="utf-8")
    staging = layout.versions_dir / "5.2.1.staging"
    (staging / "python").mkdir(parents=True)
    other = switcher.InstallLock.for_install(layout.root)
    assert other.acquire()
    try:
        assert _engine(layout, FakeTransport({})).status().phase == "idle"
        assert staging.is_dir()  # the other Row-Bot may be staging it right now
    finally:
        other.release()


def test_nothing_newer_is_prepared_while_an_update_is_ready(tmp_path):
    layout = make_install(tmp_path)
    first = make_release()
    engine = _engine(layout, FakeTransport(serve(first)))
    engine.start(first.files)
    newer = make_release("5.2.2")
    transport = FakeTransport(serve(newer))
    engine = _engine(layout, transport)
    assert engine.start(newer.files) is False
    assert (engine.status().phase, engine.status().version) == ("ready", "5.2.1")
    assert transport.requests == []


def test_restart_now_waits_while_an_update_is_being_prepared(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    transport = FakeTransport(serve(release))
    opened = threading.Event()
    go_on = threading.Event()
    original = transport.open

    def slow_open(url, *, headers, timeout):
        if "row-bot-code" in url:
            opened.set()
            go_on.wait(10)
        return original(url, headers=headers, timeout=timeout)

    transport.open = slow_open
    engine = _engine(layout, transport, background=True)
    assert engine.start(release.files)
    assert opened.wait(10)
    try:
        with pytest.raises(EngineError) as refused:
            engine.apply(when="now", force=True)
        assert refused.value.code == "update_busy"
    finally:
        go_on.set()
        engine.wait(30)
    assert engine.status().phase == "ready"


def test_restart_now_and_repair_mark_the_next_start_as_row_bots_own(tmp_path):
    """Goals carry on by themselves only after a restart Row-Bot made (D4)."""
    layout = make_install(tmp_path)
    release = make_release()
    _engine(layout, FakeTransport(serve(release))).start(release.files)
    _engine(layout, FakeTransport({})).apply(when="now", force=True)
    newer = InstallLayout(layout.kind, layout.root, "5.2.1", layout.versions_dir / "5.2.1")
    assert switcher.consume_restart_reason(newer) == "update"
    assert switcher.consume_restart_reason(newer) is None  # read once
    _engine(newer, FakeTransport({})).rollback()
    assert switcher.consume_restart_reason(layout) == "repair"


def test_a_relaunch_that_does_not_happen_leaves_a_normal_start(tmp_path):
    layout = make_install(tmp_path)
    release = make_release()
    _engine(layout, FakeTransport(serve(release))).start(release.files)
    engine = _engine(layout, FakeTransport({}), relaunch=lambda: False)
    assert engine.apply(when="now", force=True).message == "Restart Row-Bot to finish updating."
    newer = InstallLayout(layout.kind, layout.root, "5.2.1", layout.versions_dir / "5.2.1")
    assert switcher.consume_restart_reason(newer) is None  # the person restarted it
