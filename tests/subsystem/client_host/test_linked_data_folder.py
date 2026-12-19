"""A data folder reached through a link is used by its real path, from the start.

Someone moved ~/.row-bot to a bigger drive and left a link behind, or their home folder is itself behind one: what
Row-Bot writes refuses links on the way, so the tool settings couldn't be read and every tool stayed off.
"""
from __future__ import annotations

import hashlib
import json
import os
import string
import subprocess
import sys
from pathlib import Path

import pytest

from row_bot import container_user, launcher
from row_bot.data_paths import get_row_bot_data_dir, use_real_data_folder

pytestmark = [pytest.mark.subsystem, pytest.mark.platform]


def _link(link: Path, target: Path) -> Path:
    """A junction on Windows, as anyone can make there; a symbolic link elsewhere."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)
    return link


@pytest.fixture
def real(tmp_path) -> Path:
    folder = tmp_path.resolve() / "bigger drive" / "row-bot"
    folder.mkdir(parents=True)
    return folder


@pytest.fixture
def start(monkeypatch):
    """Starts Row-Bot as every host does; gives the data folder it uses and the tools that are on."""
    from row_bot.access import cli

    def started() -> tuple[Path, int]:
        seen: list[tuple[Path, int]] = []

        def dispatch(_args) -> int:
            import row_bot.tools  # noqa: F401 - registers Row-Bot's tools
            from row_bot.tools import registry

            seen.append((get_row_bot_data_dir(create=False), len(registry.get_enabled_tools())))
            return 0

        monkeypatch.setattr(cli, "dispatch_access_command", dispatch)
        with pytest.raises(SystemExit) as stop:
            launcher.main(["access", "list"])
        assert not stop.value.code
        return seen[0]

    return started


def test_the_tools_stay_on_when_the_data_folder_is_a_link(tmp_path, real, start, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(_link(tmp_path / "link", real)))

    folder, tools_on = start()

    assert (str(folder), tools_on > 0) == (str(real), True)


def test_the_tools_stay_on_when_the_link_is_further_up(tmp_path, real, start, monkeypatch):
    """Also for a data folder that isn't there yet."""
    link = _link(tmp_path / "link", real.parent)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(link / "new" / "profile"))

    folder, tools_on = start()

    assert (str(folder), tools_on > 0) == (str(real.parent / "new" / "profile"), True)


def test_the_default_data_folder_is_followed_too(tmp_path, real, start, monkeypatch):
    home = tmp_path.resolve() / "home"
    home.mkdir()
    _link(home / ".row-bot", real)
    monkeypatch.delenv("ROW_BOT_DATA_DIR")
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))

    folder, tools_on = start()

    assert (str(folder), tools_on > 0) == (str(real), True)


def test_the_saved_keys_are_found_under_either_name(tmp_path, real):
    from row_bot.secret_store import service_name_for

    assert service_name_for(_link(tmp_path / "link", real)) == service_name_for(real)


def test_without_a_link_nothing_changes(tmp_path, real, monkeypatch):
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(real))
    use_real_data_folder()
    assert os.environ["ROW_BOT_DATA_DIR"] == str(real)

    monkeypatch.delenv("ROW_BOT_DATA_DIR")
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path.resolve()))
    use_real_data_folder()
    assert "ROW_BOT_DATA_DIR" not in os.environ


@pytest.mark.skipif(sys.platform != "win32", reason="subst is Windows'")
def test_a_mapped_drive_keeps_its_letter(real, monkeypatch):
    for letter in reversed(string.ascii_uppercase):
        drive = f"{letter}:"
        if not os.path.exists(f"{drive}\\") and not subprocess.run(["subst", drive, str(real.parent)]).returncode:
            break
    else:
        pytest.skip("no free drive letter")
    try:
        monkeypatch.setenv("ROW_BOT_DATA_DIR", f"{drive}\\row-bot")
        use_real_data_folder()
        assert os.environ["ROW_BOT_DATA_DIR"] == f"{drive}\\row-bot"
    finally:
        subprocess.run(["subst", drive, "/d"], check=True)


def test_a_link_that_leads_nowhere_makes_no_new_folder(tmp_path, real, monkeypatch):
    """The other drive isn't connected: an empty profile in its place would hide the person's own."""
    link = _link(tmp_path / "link", real)
    real.rmdir()
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(link))

    use_real_data_folder()

    assert os.environ["ROW_BOT_DATA_DIR"] == str(link)
    assert not real.exists()


def test_root_in_a_container_never_follows_a_link(tmp_path, real, start, monkeypatch):
    """Root gives the data folder to Row-Bot's user: a link in the volume must not choose another folder."""
    link = _link(tmp_path / "link", real)
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(link))
    given: list[Path] = []
    monkeypatch.setattr(container_user, "run_as_container_user",
                        lambda: given.append(get_row_bot_data_dir(create=False)))

    start()

    assert given == [link]


def test_a_document_saved_under_the_links_name_is_still_found(tmp_path, real):
    from row_bot.document_jobs import DocumentJobService

    earlier = DocumentJobService(_link(tmp_path / "link", real))
    batch = earlier.create_batch()
    job = earlier.create_staging_job(batch, 0, "garden.txt")
    source = Path(job.staged_path)
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"Water the plants.")
    earlier.complete_staging(job.id, hashlib.sha256(b"Water the plants.").hexdigest(), 17, source)
    earlier.finish_batch_staging(batch)
    earlier.transition_job(job.id, "indexing")
    earlier.mark_searchable(job.id)
    earlier.mark_completed(job.id)

    now = DocumentJobService(real)
    assert now.recover_unfinished()["finalization_incomplete"] == 0
    retired = now.retire_document_source(job.id)

    assert retired is not None and retired.is_relative_to(real)
    assert retired.read_bytes() == b"Water the plants."


def test_a_runtime_installed_under_the_links_name_is_still_row_bots(tmp_path, real, monkeypatch):
    from row_bot.mcp_client import requirements

    link = _link(tmp_path / "link", real)
    installed = real / "runtimes" / "node" / "24.0.0"
    installed.mkdir(parents=True)
    before = link / "runtimes" / "node" / "24.0.0"
    (installed.parent / "manifest.json").write_text(json.dumps(
        {"root": str(before), "bin_dir": str(before), "executable_path": str(before / "node.exe")}), encoding="utf-8")
    monkeypatch.setenv("ROW_BOT_DATA_DIR", str(link))
    use_real_data_folder()

    manifest = requirements.owned_manifest("node")

    assert (manifest["root"], manifest["bin_dir"], manifest["executable_path"]) == (
        str(installed), str(installed), str(installed / "node.exe"))


def test_the_wiki_saved_under_the_links_name_is_still_found(tmp_path, real, reload_for_data_dir):
    link = _link(tmp_path / "link", real)
    (real / "wiki_config.json").write_text(
        json.dumps({"enabled": True, "vault_path": str(link / "vault")}), encoding="utf-8")

    wiki_vault, = reload_for_data_dir(real, "row_bot.wiki_vault")

    assert str(wiki_vault.get_vault_path()) == str(real / "vault")
    assert wiki_vault.read_control_config()[0]["vault_path"] == str(real / "vault")


def test_a_wiki_kept_elsewhere_asks_the_disk_once(tmp_path, real, reload_for_data_dir, monkeypatch):
    """Every look at the wiki's settings passes here, and a drive that isn't connected can take seconds to answer."""
    asked: list[Path] = []
    samefile = os.path.samefile
    monkeypatch.setattr(os.path, "samefile", lambda a, b: asked.append(a) or samefile(a, b))
    wiki_vault, = reload_for_data_dir(real, "row_bot.wiki_vault")

    def looks(vault: str) -> int:
        (real / "wiki_config.json").write_text(json.dumps({"enabled": False, "vault_path": vault}), encoding="utf-8")
        asked.clear()
        for _ in range(5):
            assert wiki_vault.is_enabled() is False
            assert str(wiki_vault.get_vault_path()) == vault
        return len(asked)

    vault = tmp_path / "elsewhere" / "vault"
    assert looks(str(vault)) == len(vault.parents)
    if sys.platform == "win32":
        assert looks(r"\\server\share\notes\vault") == 0, "another computer is never asked"
