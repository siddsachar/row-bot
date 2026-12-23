from __future__ import annotations

import pytest

from tests.fixtures.developer import fake_change_set, fake_pending_change, fake_workspace


pytestmark = pytest.mark.subsystem


def test_sandbox_import_requires_approval_before_host_patch(tmp_path, monkeypatch) -> None:
    from row_bot.developer.sandbox import ApprovalDecision
    from row_bot.tools import developer_tool

    workspace = fake_workspace(tmp_path)
    pending = fake_pending_change(workspace.id)
    change_set = fake_change_set(workspace.id)
    calls: list[bool] = []
    marked: list[str] = []

    def fake_apply_patch_to_workspace(*_args, confirmed: bool, **_kwargs):
        calls.append(confirmed)
        return change_set, ApprovalDecision("allow", "confirmed")

    monkeypatch.setattr(developer_tool, "_active_workspace", lambda **_kwargs: (workspace, tmp_path / "workspace"))
    monkeypatch.setattr(developer_tool, "_active_approval_mode", lambda: "approve")
    monkeypatch.setattr(developer_tool, "get_thread_id", lambda: "thread-1")
    monkeypatch.setattr(developer_tool, "get_pending_change", lambda change_id: pending if change_id == pending.id else None)
    monkeypatch.setattr(developer_tool, "list_pending_changes", lambda **_kwargs: [pending])
    monkeypatch.setattr(developer_tool, "mark_pending_change_imported", lambda change_id: marked.append(change_id))
    monkeypatch.setattr(developer_tool, "interrupt", lambda _payload: True)
    monkeypatch.setattr(developer_tool.developer_edits, "apply_patch_to_workspace", fake_apply_patch_to_workspace)

    result = developer_tool._import_sandbox_changes(pending.id, "Import test patch")

    assert calls == [True]
    assert marked == [pending.id]
    assert "Imported container change pending-1 as change set change-1" in result
    assert "- update app.py" in result


def test_sandbox_import_cancel_does_not_apply_or_mark_pending(tmp_path, monkeypatch) -> None:
    from row_bot.developer.sandbox import ApprovalDecision
    from row_bot.tools import developer_tool

    workspace = fake_workspace(tmp_path)
    pending = fake_pending_change(workspace.id)
    calls: list[bool] = []
    marked: list[str] = []

    def fake_apply_patch_to_workspace(*_args, confirmed: bool, **_kwargs):
        calls.append(confirmed)
        return None, ApprovalDecision("ask", "approval required")

    monkeypatch.setattr(developer_tool, "_active_workspace", lambda **_kwargs: (workspace, tmp_path / "workspace"))
    monkeypatch.setattr(developer_tool, "_active_approval_mode", lambda: "approve")
    monkeypatch.setattr(developer_tool, "get_thread_id", lambda: "thread-1")
    monkeypatch.setattr(developer_tool, "get_pending_change", lambda change_id: pending if change_id == pending.id else None)
    monkeypatch.setattr(developer_tool, "list_pending_changes", lambda **_kwargs: [pending])
    monkeypatch.setattr(developer_tool, "mark_pending_change_imported", lambda change_id: marked.append(change_id))
    monkeypatch.setattr(developer_tool, "interrupt", lambda _payload: False)
    monkeypatch.setattr(developer_tool.developer_edits, "apply_patch_to_workspace", fake_apply_patch_to_workspace)

    result = developer_tool._import_sandbox_changes(pending.id, "Import test patch")

    assert result == "Container import cancelled by user."
    assert calls == []
    assert marked == []


def test_sandbox_import_rejects_pending_change_for_other_workspace(tmp_path, monkeypatch) -> None:
    from row_bot.tools import developer_tool

    workspace = fake_workspace(tmp_path)
    pending = fake_pending_change("other-workspace")
    monkeypatch.setattr(developer_tool, "_active_workspace", lambda **_kwargs: (workspace, tmp_path / "workspace"))
    monkeypatch.setattr(developer_tool, "get_pending_change", lambda _change_id: pending)

    with pytest.raises(ValueError, match="not found"):
        developer_tool._import_sandbox_changes(pending.id)


def test_a_sandbox_change_that_no_longer_fits_is_explained_in_words(tmp_path, monkeypatch) -> None:
    """B303: a real conflict reads as what happened, not as git's patch error; B334: it is set aside, not
    left waiting, and the sandbox's copies of its files are put back."""
    from row_bot.tools import developer_tool

    workspace = fake_workspace(tmp_path)
    pending = fake_pending_change(workspace.id)
    aside: list[tuple[str, str]] = []
    restored: list[list[str]] = []

    def conflict(**_kwargs):
        raise ValueError("error: patch failed: app.py:27\nerror: app.py: patch does not apply")

    monkeypatch.setattr(developer_tool, "_active_workspace", lambda **_kwargs: (workspace, tmp_path / "workspace"))
    monkeypatch.setattr(developer_tool, "_active_approval_mode", lambda: "full")
    monkeypatch.setattr(developer_tool, "get_thread_id", lambda: "thread-1")
    monkeypatch.setattr(developer_tool, "get_pending_change", lambda change_id: pending)
    monkeypatch.setattr(developer_tool, "list_pending_changes", lambda **_kwargs: [pending])
    monkeypatch.setattr(developer_tool, "set_pending_change_aside", lambda *args: aside.append(args))
    monkeypatch.setattr(developer_tool, "restore_shadow_files", lambda _workspace, files: restored.append(files))
    monkeypatch.setattr(developer_tool.developer_edits, "apply_patch_to_workspace", conflict)

    result = developer_tool._import_sandbox_changes(pending.id)

    assert result.startswith(f"Set aside, not imported: container change {pending.id} (app.py). Those files changed")
    assert "Make the change again" in result
    assert "patch failed" not in result
    assert aside == [(pending.id, "code_folder_changed")]
    assert restored == [["app.py"]]
