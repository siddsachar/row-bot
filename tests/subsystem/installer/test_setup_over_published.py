"""scripts/smoke_setup_over_published.py: which release it installs over, and which version it says runs.

The rest of it installs Row-Bot for real, in installer-verify.yml.
"""

from __future__ import annotations

import pytest

from scripts import smoke_setup_over_published as smoke


pytestmark = [pytest.mark.subsystem, pytest.mark.installer]


@pytest.mark.parametrize(("version", "previous"), [
    ("5.6.0", "5.5.2"), ("5.6.0-rc.3", "5.5.2"), ("5.5.2", "5.5.1"), ("5.10.1", "5.10.0"),
])
def test_it_installs_over_the_newest_release_before_this_version(version, previous):
    published = ["v5.5.2", "v5.10.0", "v5.4.1", "v5.6.0", "v5.5.1", "v5.6.0-beta.1", "nightly"]

    assert smoke.previous_release(published, version) == previous


def test_a_first_release_has_nothing_to_install_over():
    with pytest.raises(ValueError, match="no published release is older"):
        smoke.previous_release(["v5.5.2"], "5.5.2")


def test_the_version_that_runs_is_the_folder_its_programs_run_from():
    # The server's copy in versions\\ itself belongs to no version (B365).
    running = {1: "Row-Bot.exe", 2: r"versions\5.5.2\python\python.exe", 3: r"versions\Row-Bot Server.exe"}

    assert smoke.versions_running(running) == {"5.5.2"}


def test_it_never_installs_outside_ci(monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(smoke, "Check", lambda *_: pytest.fail("it began"))

    with pytest.raises(SystemExit):
        smoke.main(["run", "--setup", "a", "--previous", "b", "--unaskable", "c", "--logs", str(tmp_path)])
    assert "only on a CI machine" in capsys.readouterr().err
