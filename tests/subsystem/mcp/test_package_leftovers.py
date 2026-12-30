"""What an install that was cut short left on disk goes, and nothing else does."""
# ruff: noqa: F811 -- shared isolated fixtures
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from row_bot.mcp_client import config, kept_settings, package_leftovers, packages
from row_bot.plugins import state
from row_bot.runtime import admissions
from tests.subsystem.mcp.test_capability_catalog_controls import owner  # noqa: F401
from tests.subsystem.mcp.test_integration_packages import NPM, Tools, self_contained

pytestmark = [pytest.mark.platform, pytest.mark.mcp_transport]

DAY = 24 * 60 * 60
STAGING, PACKAGE, OLD_PACKAGE = ".r0123456789", "0123456789ab", "0123456789abcdef0123456789abcdef"


@pytest.fixture
def data(owner, tmp_path, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(state, "_STATE_PATH", tmp_path / "plugin_state.json")
    save({})
    (tmp_path / "mcp_packages").mkdir(exist_ok=True)
    return tmp_path


def save(servers):
    config.CONFIG_PATH.write_text(json.dumps({"version": 1, "enabled": True, "servers": servers}))


def app(package):
    return {**NPM, "enabled": False, "managed_launch": {"id": package}}


def age(path, days):
    when = time.time() - days * DAY
    os.utime(path, (when, when))


def folder(data, name, *, days=2.0):
    """A folder in mcp_packages with 1,000 bytes in it, last changed DAYS ago."""
    made = data / "mcp_packages" / name
    (made / "node_modules").mkdir(parents=True)
    (made / "node_modules" / "index.js").write_text("x" * 600)
    (made / "main.js").write_text("x" * 400)
    for path in (made / "node_modules", made / "main.js", made):
        age(path, days)
    return made


def left(data):
    return sorted(path.name for path in (data / "mcp_packages").iterdir())


def link(path, target):
    """A link to a folder: a junction on Windows, as anyone can make there; a symbolic link elsewhere."""
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(path), str(target)], check=True, capture_output=True)
    else:
        path.symlink_to(target, target_is_directory=True)


def test_what_a_cut_short_install_left_goes_after_a_day_and_the_log_says_only_how_much(data, caplog):
    for name in (STAGING, PACKAGE, OLD_PACKAGE):
        folder(data, name)
    with caplog.at_level(logging.INFO, logger=package_leftovers.logger.name):
        assert package_leftovers.clear() == (3, 3000)
    assert left(data) == []
    assert [record.getMessage() for record in caplog.records] == ["Removed 3 leftover app install folders (0.0 MB)"]
    assert package_leftovers.clear() == (0, 0)


def test_an_install_that_ended_in_the_middle_is_cleared_the_next_day(data, monkeypatch):
    """Row-Bot's end, not an error: nothing of the install's own clean-up runs."""
    Tools(monkeypatch, data)
    self_contained(monkeypatch)
    lock = packages.resolve(NPM)
    with monkeypatch.context() as ended:
        ended.setattr(packages.shutil, "rmtree", lambda *args, **kwargs: None)
        ended.setattr(packages, "_unpack", lambda *args: (_ for _ in ()).throw(SystemExit))
        with pytest.raises(SystemExit):
            packages.inspect("owner", NPM, lock)
    names = left(data)
    assert any(name.startswith(".r") for name in names) and any(packages._PACKAGE_ID.fullmatch(name) for name in names)
    assert package_leftovers.clear() == (0, 0) and left(data) == names  # It could still be running.
    assert package_leftovers.clear(now=time.time() + 1.1 * DAY)[0] == len(names) and left(data) == []


@pytest.mark.parametrize("name", ["notes", ".r012345678", ".r0123456789a", ".R0123456789", "0123456789a", "0123456789abc",
                                  "0123456789AB", "0123456789ab.old", ".rowbot-copy"])
def test_a_folder_with_any_other_name_stays(data, name):
    folder(data, name)
    assert package_leftovers.clear() == (0, 0) and left(data) == [name]


def test_a_file_with_such_a_name_stays(data):
    for name in (STAGING, PACKAGE):
        (data / "mcp_packages" / name).write_text("kept")
        age(data / "mcp_packages" / name, 2)
    assert package_leftovers.clear() == (0, 0) and left(data) == [STAGING, PACKAGE]


def test_a_link_is_left_alone_and_what_it_points_to_too(data, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "photo.txt").write_text("the person's own")
    age(outside / "photo.txt", 9)
    for name in (STAGING, PACKAGE):
        link(data / "mcp_packages" / name, outside)
    age(outside, 9)
    assert package_leftovers.clear() == (0, 0) and left(data) == [STAGING, PACKAGE]
    # One inside a leftover goes with it, never what it points to; its size isn't counted either.
    made = folder(data, OLD_PACKAGE)
    link(made / "node_modules" / "elsewhere", outside)
    age(made / "node_modules", 2)
    assert package_leftovers.clear() == (1, 1000)
    assert (outside / "photo.txt").read_text() == "the person's own"


def test_nothing_is_looked_at_when_the_packages_folder_is_itself_a_link(data, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    folder(data, PACKAGE).rename(outside / PACKAGE)
    (data / "mcp_packages").rmdir()
    link(data / "mcp_packages", outside)
    assert package_leftovers.clear() == (0, 0) and (outside / PACKAGE / "main.js").exists()


@pytest.mark.parametrize("name", [STAGING, PACKAGE])
def test_the_newest_thing_directly_in_a_folder_says_how_old_it_is(data, name):
    made = folder(data, name)
    age(made / "main.js", 0.9)
    assert package_leftovers.clear() == (0, 0)
    age(made / "main.js", 1.1)
    age(made, 0.9)
    assert package_leftovers.clear() == (0, 0)
    age(made, 1.1)
    assert package_leftovers.clear() == (1, 1000)


def test_an_app_keeps_its_package_even_while_it_is_off(data):
    for name in (PACKAGE, OLD_PACKAGE, STAGING):
        folder(data, name)
    save({"Notes": app(PACKAGE)})
    assert package_leftovers.clear() == (2, 2000) and left(data) == [PACKAGE]


def test_a_plugins_app_keeps_its_package_even_while_the_plugin_is_off(data):
    folder(data, PACKAGE)
    (data / "plugin_state.json").write_text(json.dumps(
        {"demo": {"enabled": False, "mcp": {"server": {"managed_launch": {"id": PACKAGE}}}}}))
    assert package_leftovers.clear() == (0, 0) and left(data) == [PACKAGE]


@pytest.mark.parametrize("copy", [".row-bot-edit-recovery/{id}/previous", "migration-backups/20261201/mcp_servers.json",
                                  "before-restore-20261201/mcp_servers.json", "before-restore-20261201/plugin_state.json",
                                  "before-restore-20261201/.row-bot-edit-recovery/{id}/candidate",
                                  ".row-bot-edit-recovery/{id}/deeper/still/previous",
                                  ".restore-pending/files/mcp_servers.json", "mcp_servers.json.bak", "plugin_state-old.json"])
def test_a_package_named_in_anything_the_person_can_go_back_to_stays(data, copy):
    folder(data, PACKAGE)
    kept = data / copy.format(id=uuid4())
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text(json.dumps({"version": 1, "servers": {"Notes": app(PACKAGE)}}))
    assert package_leftovers.clear() == (0, 0) and left(data) == [PACKAGE]
    kept.unlink()
    assert package_leftovers.clear() == (1, 1000)


@pytest.mark.parametrize("target", ["integrations:plan:owner:item", "settings:anything", "something else"])
def test_a_package_an_unfinished_command_names_stays_until_the_command_ends(data, target):
    folder(data, PACKAGE)
    plan = str(uuid4())
    record = {"_commands": {"runtime:package": {"preview_id": PACKAGE}}, "_locks": "x" * 300_000}  # A big app's lock.
    admissions.claim_command("owner", plan, {"command_id": plan, "type": "integrations.plan"}, target)
    admissions.command_progress("owner", plan, {"plan": record})
    assert package_leftovers.clear() == (0, 0) and left(data) == [PACKAGE]
    admissions.complete_command("owner", plan, {"command_id": plan, "status": "completed"})
    assert package_leftovers.clear() == (1, 1000)


def unreadable_settings(data, monkeypatch):
    config.CONFIG_PATH.write_text('{"version": 1, "servers": {"Notes"')


def missing_settings(data, monkeypatch):
    config.CONFIG_PATH.unlink()


def unreadable_plugins(data, monkeypatch):
    (data / "plugin_state.json").write_text("{")


def a_copy_behind_a_link(data, monkeypatch):
    (data / ".row-bot-edit-recovery").mkdir()
    (data / "elsewhere").mkdir()
    link(data / ".row-bot-edit-recovery" / str(uuid4()), data / "elsewhere")


def a_link_that_leads_nowhere(data, monkeypatch):
    a_copy_behind_a_link(data, monkeypatch)
    (data / "elsewhere").rmdir()


def a_restores_profile_that_is_gone(data, monkeypatch):
    (data / "elsewhere").mkdir()
    link(data / "before-restore-20261201", data / "elsewhere")
    (data / "elsewhere").rmdir()


def set_aside(data):
    aside = data / "before-restore-20261201"
    aside.mkdir()
    (aside / "mcp_servers.json").write_text("{}")


def a_copy_that_is_refused(data, monkeypatch, method="read_bytes"):
    set_aside(data)
    real = getattr(Path, method)

    def refused(path):
        if "before-restore" in str(path):
            raise PermissionError("synthetic")
        return real(path)
    monkeypatch.setattr(Path, method, refused)


def a_folder_that_is_refused(data, monkeypatch):
    a_copy_that_is_refused(data, monkeypatch, "iterdir")


def a_copy_that_is_far_too_big(data, monkeypatch):
    set_aside(data)
    monkeypatch.setattr(kept_settings, "_COPY_BYTES", 1)


def recovering_settings(data, monkeypatch):
    change = str(uuid4())
    admissions.claim_command("owner", change, {"command_id": change, "type": "mcp.configuration.save"}, "settings:mcp")


def unreadable_setups(data, monkeypatch):
    from row_bot import tasks
    Path(tasks._DB_PATH).write_bytes(b"not a database" * 200)


@pytest.mark.parametrize("trouble", [unreadable_settings, missing_settings, unreadable_plugins, recovering_settings,
                                     unreadable_setups, a_copy_behind_a_link, a_link_that_leads_nowhere,
                                     a_restores_profile_that_is_gone, a_copy_that_is_refused, a_folder_that_is_refused,
                                     a_copy_that_is_far_too_big])
def test_no_package_goes_while_something_that_may_name_it_cannot_be_read(data, monkeypatch, trouble, caplog):
    folder(data, PACKAGE)
    folder(data, STAGING)
    trouble(data, monkeypatch)
    with caplog.at_level(logging.INFO, logger=package_leftovers.logger.name):
        assert package_leftovers.clear() == (1, 1000) and left(data) == [PACKAGE]  # Nothing ever names the other.
    assert str(data) not in caplog.text and PACKAGE not in caplog.text


def test_a_folder_in_use_stays_whole_and_the_others_still_go(data, monkeypatch):
    busy, _ = folder(data, PACKAGE), folder(data, STAGING)
    if sys.platform == "win32":
        with open(busy / "main.js"):  # Windows holds the folder of an open file.
            assert package_leftovers.clear() == (1, 1000)
    else:
        rename = Path.rename

        def held(self, target):
            if self == busy:
                raise PermissionError(13, "in use")
            return rename(self, target)
        monkeypatch.setattr(Path, "rename", held)
        assert package_leftovers.clear() == (1, 1000)
        monkeypatch.undo()
    assert left(data) == [PACKAGE] and (busy / "main.js").read_text() == "x" * 400
    assert (busy / "node_modules" / "index.js").exists()


def test_two_starts_at_once_take_each_folder_once(data, monkeypatch):
    for number in range(20):
        folder(data, f"{number:012x}")
    remove, second = package_leftovers._remove, []
    with ThreadPoolExecutor(1) as other:
        def during(path):
            second.append(other.submit(package_leftovers.clear).result(30))  # The other start, at that very moment.
            return remove(path)
        monkeypatch.setattr(package_leftovers, "_remove", during)
        assert package_leftovers.clear() == (20, 20_000)
    assert second == [(0, 0)] * 20 and left(data) == []


def test_two_starts_that_race_take_every_folder_between_them(data):
    for number in range(20):
        folder(data, f"{number:012x}")
    both = threading.Barrier(2)

    def start():
        both.wait(10)
        return package_leftovers.clear()
    with ThreadPoolExecutor(2) as starts:
        found = [run.result(30) for run in [starts.submit(start) for _ in range(2)]]
    assert sum(count for count, _ in found) == 20 and left(data) == []


def test_a_set_up_during_the_clean_up_gets_a_folder_of_its_own(data, monkeypatch):
    """A package's folder has a new random name every time, never one that is there already."""
    Tools(monkeypatch, data)
    self_contained(monkeypatch)
    lock, made, remove = packages.resolve(NPM), [], package_leftovers._remove
    leftovers = [f"{number:012x}" for number in range(5)]
    for name in leftovers:
        folder(data, name)

    def during(path):
        made.append(packages.inspect("owner", NPM, lock)["preview_id"])
        return remove(path)
    monkeypatch.setattr(package_leftovers, "_remove", during)
    assert package_leftovers.clear() == (5, 5000)
    assert len(set(made)) == 5 and not set(made) & set(leftovers) and left(data) == sorted(made)
    assert all((data / "mcp_packages" / name / "main.js").exists() for name in made)


@pytest.mark.parametrize("name", [STAGING, PACKAGE])
def test_even_the_same_name_by_chance_never_reuses_a_folder(data, monkeypatch, name):
    Tools(monkeypatch, data)
    self_contained(monkeypatch)
    lock = packages.resolve(NPM)
    folder(data, name)
    names = iter(["f" * 32, "0123456789" * 3] if name == STAGING else ["0123456789ab" * 3])
    monkeypatch.setattr(packages, "uuid4", lambda: SimpleNamespace(hex=next(names)))
    with pytest.raises(FileExistsError):
        packages.inspect("owner", NPM, lock)
    assert left(data) == [name] and (data / "mcp_packages" / name / "main.js").read_text() == "x" * 400


def test_start_up_never_waits_for_it_and_its_errors_never_show(data, monkeypatch, caplog):
    looking, go = threading.Event(), threading.Event()

    def clear():
        looking.set()
        go.wait(10)
        raise RuntimeError("secret place")
    monkeypatch.setattr(package_leftovers, "clear", clear)
    timer = package_leftovers.start(delay=0)
    assert looking.wait(10) and timer.is_alive() and timer.daemon
    go.set()
    timer.join(10)
    assert "RuntimeError" in caplog.text and "secret place" not in caplog.text
    later = package_leftovers.start()
    assert not later.finished.is_set()
    later.cancel()


@pytest.fixture
def caches(data):
    """What npm and uv kept of what they fetched, and a folder of the person's own beside them."""
    for name in (".npm-cache", ".uv-cache", "notes"):
        folder(data, name, days=0)
    return data


UVX = {"transport": "stdio", "command": "uvx", "args": ["fixture-mcp@1.0.0"], "environment_mode": "minimal", "enabled": False}


@pytest.mark.parametrize(("servers", "stay"), [
    ({}, []), ({"Notes": NPM}, [".npm-cache"]), ({"Notes": app(PACKAGE)}, [".npm-cache"]), ({"Notes": UVX}, [".uv-cache"]),
    ({"Notes": NPM, "Git": UVX}, [".npm-cache", ".uv-cache"]),
    ({"Hosted": {"transport": "streamable_http", "url": "https://example.test/mcp"}}, [])])
def test_a_package_cache_goes_once_no_app_of_its_kind_is_left(caches, servers, stay):
    """U72: 200 MB stayed for good after the last app was removed."""
    save(servers)
    package_leftovers.clear_caches()
    assert left(caches) == sorted([*stay, "notes"])


def test_a_package_cache_stays_while_an_app_is_being_set_up(caches, monkeypatch):
    Tools(monkeypatch, caches)
    self_contained(monkeypatch)
    lock, install = packages.resolve(NPM), packages._install_npm

    def during(*args):
        package_leftovers.clear_caches()
        assert ".npm-cache" in left(caches)
        return install(*args)
    monkeypatch.setattr(packages, "_install_npm", during)
    made = packages.inspect("owner", NPM, lock)["preview_id"]
    package_leftovers.clear_caches()
    assert left(caches) == sorted([made, "notes"])


@pytest.mark.parametrize("trouble", [unreadable_settings, unreadable_plugins, recovering_settings])
def test_a_package_cache_stays_while_the_settings_cannot_be_read(caches, monkeypatch, trouble):
    trouble(caches, monkeypatch)
    package_leftovers.clear_caches()
    assert left(caches) == [".npm-cache", ".uv-cache", "notes"]


def test_a_package_cache_that_leads_elsewhere_is_never_followed(data, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "photo.txt").write_text("the person's own")
    link(data / "mcp_packages" / ".npm-cache", outside)
    package_leftovers.clear_caches()
    assert left(data) == [".npm-cache"] and (outside / "photo.txt").exists()
    (data / "mcp_packages" / ".npm-cache").rmdir() if sys.platform == "win32" else (data / "mcp_packages" / ".npm-cache").unlink()
    (data / "mcp_packages").rmdir()
    (outside / ".npm-cache").mkdir()
    link(data / "mcp_packages", outside)  # Row-Bot's own folder for packages leads out of its data folder.
    package_leftovers.clear_caches()
    assert (outside / ".npm-cache").is_dir()


def test_the_start_up_clean_up_takes_a_cache_left_by_an_earlier_version(caches):
    package_leftovers.start(delay=0).join(30)
    assert left(caches) == ["notes"]
