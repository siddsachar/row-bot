"""The browser smoke also runs the nightly specs whose words a pull request removed from the client."""

from __future__ import annotations

import pytest

import scripts.browser_affected_specs as affected
import scripts.run_test_matrix as matrix
from scripts.browser_affected_specs import Added

pytestmark = [pytest.mark.subsystem, pytest.mark.installer]

# The shape of #1787: Monitor's link renamed, which a nightly-only spec looked for.
RENAME = """\
diff --git a/frontend/src/features/home/MonitorHome.tsx b/frontend/src/features/home/MonitorHome.tsx
index d7fad4f67..bff046587 100644
--- a/frontend/src/features/home/MonitorHome.tsx
+++ b/frontend/src/features/home/MonitorHome.tsx
@@ -1399,7 +1399,7 @@ export default function MonitorHome({
-            <Hint label="Open Settings › Privacy">
+            <Hint label="Open Settings › System › Privacy">
               <Link
-                aria-label="Open Settings › Privacy"
+                aria-label="Open Settings › System › Privacy"
                 to="/settings/system#connection-checks"
"""
CLIENT_NOW = '<Hint label="Open Settings › System › Privacy"><Link aria-label="Open Settings › System › Privacy" />'
SPECS = {
    "settings-routes": "const link = page.getByRole('link', { name: 'Open Settings › Privacy' });",
    "monitor": "await expect(page.getByText('Open Settings › Privacy')).toBeVisible();",
    "unrelated": "await page.getByRole('button', { name: 'Save', exact: true }).click();",
}


def test_a_nightly_spec_that_looks_for_renamed_words_joins_the_smoke() -> None:
    found = affected.affected_specs(RENAME, CLIENT_NOW, SPECS, running={"monitor"})

    # monitor already runs in the smoke; the unrelated spec looks for nothing that went.
    assert found == [Added("settings-routes", "Open Settings › Privacy")]
    assert affected.plan(found) == (
        ("settings-routes",),
        ["browser-smoke: added settings-routes because the change removed 'Open Settings › Privacy'"],
    )


def test_words_the_client_still_has_bring_in_no_spec() -> None:
    # Moved within the change, or still written elsewhere in the client: nothing a spec looks for went.
    moved = RENAME + '+            <Hint label="Open Settings › Privacy">\n'
    assert affected.affected_specs(moved, CLIENT_NOW, SPECS, running=set()) == []
    elsewhere = CLIENT_NOW + '<button aria-label="Open Settings › Privacy" />'
    assert affected.affected_specs(RENAME, elsewhere, SPECS, running=set()) == []


def test_a_change_to_the_client_s_own_tests_brings_in_no_spec() -> None:
    in_a_test = RENAME.replace("MonitorHome.tsx", "MonitorHome.test.tsx")
    assert affected.affected_specs(in_a_test, CLIENT_NOW, SPECS, running=set()) == []


def test_escaped_quotes_match_on_both_sides() -> None:
    diff = """\
diff --git a/frontend/src/a.tsx b/frontend/src/a.tsx
-  title={'Row-Bot\\'s data folder'}
"""
    specs = {"storage": 'page.getByRole("heading", { name: "Row-Bot\'s data folder" })'}
    assert affected.affected_specs(diff, "", specs, running=set()) == [Added("storage", "Row-Bot's data folder")]


def test_renamed_jsx_text_brings_in_the_specs_that_look_for_it() -> None:
    # Visible words between tags: on a line of their own, as Prettier writes them, and inline.
    diff = """\
diff --git a/frontend/src/features/tasks/TaskLibrary.tsx b/frontend/src/features/tasks/TaskLibrary.tsx
-            New workflow
+            Add workflow
           </Button>
-        <h2>Import complete</h2>
+        <h2>Imported</h2>
-          {count} workflows
+          {count} saved workflows
"""
    specs = {
        "workflows": "await page.getByRole('button', { name: 'New workflow', exact: true }).click();",
        "imports": "await expect(page.getByRole('heading', { name: 'Import complete' })).toBeVisible();",
        "counts": "await expect(page.getByText('workflows')).toBeVisible();",
    }
    client = "<Button>Add workflow</Button><h2>Imported</h2>{count} saved workflows"

    assert affected.affected_specs(diff, client, specs, running=set()) == [
        Added("imports", "Import complete"), Added("workflows", "New workflow")]
    # Text the client still shows elsewhere brings in nothing.
    assert affected.affected_specs(diff, client + "<Button>New workflow</Button>", specs, running=set()) == [
        Added("imports", "Import complete")]


def test_over_the_cap_the_specs_are_listed_and_none_run() -> None:
    found = [Added(f"spec-{index}", "Gone words") for index in range(affected.CAP + 1)]

    extras, lines = affected.plan(found)

    assert extras == ()
    assert lines[0].startswith(f"browser-smoke: {affected.CAP + 1} specs look for words this change removed")
    assert lines[1:] == [f"  spec-{index} (it looks for 'Gone words')" for index in range(affected.CAP + 1)]


def test_the_jobs_share_the_added_specs(monkeypatch) -> None:
    """Six of them on one job could add 15 minutes to it."""
    added = ("settings", "settings-routes", "unified-panels")

    def select(base, root, running):
        assert base == "HEAD^1" and not set(added) & set(running)
        return added, [f"browser-smoke: added {spec} because the change removed 'x'" for spec in added]

    monkeypatch.setattr(affected, "select", select)
    # Weights of its own: with the real ones, a long added spec may rightly be alone and two short ones together.
    monkeypatch.setattr(matrix, "browser_spec_weights",
                        lambda: dict.fromkeys(matrix.BROWSER_SMOKE_SPECS, 10.0) | dict.fromkeys(added, 200.0))
    monkeypatch.setenv("ROW_BOT_SMOKE_DIFF_BASE", "HEAD^1")
    runs = []
    for shard in ("1/3", "2/3", "3/3"):
        monkeypatch.setenv("ROW_BOT_TEST_SHARD", shard)
        (spec,) = matrix.commands_for_tier("browser-smoke")
        runs.append([arg for arg in spec.argv if arg in matrix._specs(*added)])

    assert sorted(sum(runs, [])) == sorted(matrix._specs(*added))
    assert max(map(len, runs)) == 1


def test_without_a_base_the_smoke_is_its_own_set(monkeypatch) -> None:
    monkeypatch.setattr(affected, "select", lambda *args: pytest.fail("no base: nothing is compared"))
    monkeypatch.delenv("ROW_BOT_SMOKE_DIFF_BASE", raising=False)
    monkeypatch.delenv("ROW_BOT_TEST_SHARD", raising=False)

    (spec,) = matrix.commands_for_tier("browser-smoke")

    assert spec == matrix._browser_smoke(matrix.BROWSER_SMOKE_SPECS)
