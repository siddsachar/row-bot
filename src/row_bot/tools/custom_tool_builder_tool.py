"""Global Custom Tool builder utility."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from langchain_core.tools import StructuredTool
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from row_bot.developer.sandbox import decide_action
from row_bot.developer.tool_capsules import (
    _active_approval_mode, custom_tool_builder, get_custom_tool_draft, manifest_to_write)
from row_bot.tools import registry
from row_bot.tools.base import BaseTool


class _CustomToolBuilderInput(BaseModel):
    action: Literal[
        "start", "show", "list", "refine", "update", "test", "setup", "create", "enable", "promote", "delete"
    ] = Field(description="The builder step to run.")
    source_path: str = Field(default="", description="Local repo/folder path for action=start.")
    source_url: str = Field(default="", description="Repo URL or label for action=start.")
    draft_id: str = Field(default="", description="Custom Tool draft id for draft actions.")
    instruction: str = Field(default="", description="Natural-language refinement instruction for action=refine.")
    command_name: str = Field(default="", description="Optional draft command name for action=test; defaults to first command.")
    fields: dict = Field(
        default_factory=dict,
        description=(
            "Extra fields. For action=start with a repo URL, pass clone_parent; if the user approves creating a "
            "missing parent, pass create_clone_parent=true. For delete, pass tool_id."
        ),
    )
    enable: bool = Field(default=True, description="Whether action=enable should enable or disable the created tool.")
    overwrite: bool = Field(default=False, description="Overwrite existing Custom Tool config during action=create.")
    delete_files: bool = Field(default=False, description="Also delete managed Custom Tool files when deleting. Usually false.")


def _run_builder(
    action: str,
    source_path: str = "",
    source_url: str = "",
    draft_id: str = "",
    instruction: str = "",
    command_name: str = "",
    fields: dict | None = None,
    enable: bool = True,
    overwrite: bool = False,
    delete_files: bool = False,
) -> str:
    refusal = _approve_running_code(action, draft_id, command_name, enable, overwrite)
    if refusal:
        return refusal
    result = custom_tool_builder(
        action,
        source_path=source_path,
        source_url=source_url,
        draft_id=draft_id,
        instruction=instruction,
        command_name=command_name,
        fields=fields or {},
        enable=enable,
        overwrite=overwrite,
        delete_files=delete_files,
        may_clone=_approve_cloning,
        may_read=_approve_reading,
    )
    return json.dumps(result, indent=2, default=str)


# The folders the person allowed for a Custom Tool, by chat: its next step reads the same folder again.
_allowed: set[tuple[str, str]] = set()


def _allow(folder: Path) -> None:
    from row_bot.developer.tool_context import get_thread_id

    if thread_id := get_thread_id():
        _allowed.add((thread_id, str(folder.resolve())))


def _approve_reading(folder: Path) -> str:
    """Why a local *folder*, its links followed, may not be read for a Custom Tool, or "": the workspace and the
    chat's own code folder may, one elsewhere follows the approval level."""
    from row_bot.data_paths import sandbox_files
    from row_bot.developer.tool_capsules import open_folders
    from row_bot.developer.tool_context import get_thread_id
    from row_bot.refusals import BLOCKED_PREFIX
    from row_bot.tools.approval_gate import approval_check, current_approval_mode

    if any(folder.is_relative_to(open_folder) for open_folder in open_folders()) or sandbox_files(folder):
        return ""
    if (get_thread_id(), str(folder)) in _allowed and current_approval_mode() != "block":
        return ""
    refusal, _line = approval_check(
        {"tool": "custom_tool_builder", "label": "Read a folder outside the workspace",
         "description": f"Row-Bot will read {folder} to make a Custom Tool from it. The names of its files and parts of "
                        "them go to the model.",
         "args": {"folder": str(folder)}, "grant_kind": "custom_tool_builder:read"},
        risks=("reaches files outside the workspace",),
        blocked_message=f"{BLOCKED_PREFIX}{folder} is outside the workspace, and this chat is on Block. Nothing in it was read.",
        cancelled_message=f"The person didn't allow reading {folder}. Nothing in it was read.",
    )
    if not refusal:
        _allow(folder)
    return refusal or ""


def _approve_cloning(source: str, target: Path) -> str:
    """Why a repository may not be cloned to *target*, or "": the rules the file tools save by, and the card names
    both. It is a download too, so it asks in the workspace as well."""
    from row_bot.data_paths import is_private_data_path
    from row_bot.developer.edits import GIT_FOLDER_REFUSAL, in_git_folder
    from row_bot.tools.approval_gate import approval_check
    from row_bot.tools.filesystem_tool import private_path_refusal

    if is_private_data_path(target):
        return private_path_refusal()
    if in_git_folder("", target):
        return GIT_FOLDER_REFUSAL
    refusal, _line = approval_check(
        {"tool": "custom_tool_builder", "label": "Clone a repository",
         "description": f"Row-Bot will download {source} into {target}. Nothing in it runs yet.",
         "args": {"source": source, "folder": str(target)}, "grant_kind": "custom_tool_builder:clone"},
        risks=("downloads a repository into a folder on this computer",),
        blocked_message=f"Cloning {source} needs approval, and this chat is on Block. Nothing was downloaded.",
        cancelled_message=f"The person didn't allow cloning {source}. Nothing was downloaded.",
    )
    if not refusal:
        _allow(target)
    return refusal or ""


_RUNS_CODE = {
    "test": "Test",
    "setup": "Install dependencies for",
    "create": "Create",
    "enable": "Turn on",
    "promote": "Offer in chats",
}


def _approve_running_code(action: str, draft_id: str, command_name: str, enable: bool,
                          overwrite: bool = False) -> str:
    """Testing, setting up, creating, turning on or offering a Custom Tool lets its commands run on this computer,
    so the agent asks first (by the approval mode) and the card shows the exact commands. Creating one also writes a
    file into its folder, which the card names, and says when it replaces one."""
    verb = _RUNS_CODE.get(action.strip().lower())
    if not verb or not draft_id or (action.strip().lower() == "enable" and not enable):
        return ""
    try:
        draft = get_custom_tool_draft(draft_id)
    except KeyError:
        return ""
    decision = decide_action(_active_approval_mode(), "run_command")
    if not decision.allowed and not decision.requires_approval:
        from row_bot.tools.approval_gate import refused_by_check

        return refused_by_check({"tool": "custom_tool_builder", "label": f"{verb} Custom Tool"}, decision.reason)
    commands = [item for item in draft.commands if not command_name or item.get("name") == command_name]
    from row_bot.tools.workspace_delete import split_delete_check

    for item in commands:  # Never asked about: it can never run.
        refused, _unread = split_delete_check(str(item.get("command", "")), draft.installed_path)
        if refused:
            return refused
    if decision.allowed:
        return ""
    listed = "; ".join(str(item.get("command", "")) for item in commands) or "no commands"
    from row_bot.tools.approval_gate import call_binding, request_approval
    from row_bot.tools.file_change_text import mark

    saved, replaces = (manifest_to_write(draft.installed_path, overwrite=overwrite)
                       if action.strip().lower() == "create" else (None, False))
    says = ("" if saved is None else f"Row-Bot will replace {saved} with its settings. " if replaces else
            f"Row-Bot will save its settings as {saved}. ")
    approval = request_approval(
        {
            "tool": "custom_tool_builder",
            "label": f"{verb} Custom Tool",
            "description": f"{verb} {draft.name}. {says}It runs on this computer: {listed}",
            "args": {"tool": draft.name, "action": action,
                     "commands": [item.get("command", "") for item in commands]},
            # A yes to replacing the file is for the one there when it was asked.
            **({"binding": call_binding("custom_tool_builder", [str(saved), mark(saved)])} if replaces else {}),
        },
        approval_mode=_active_approval_mode(),
        risks=("runs a Custom Tool's commands on this computer",
               *(("replaces a file in the tool's folder",) if replaces else ())),
        approval_callback=lambda request: interrupt(request),
    )
    return "" if approval else "Cancelled by user."


class CustomToolBuilderTool(BaseTool):
    @property
    def name(self) -> str:
        return "custom_tool_builder"

    @property
    def display_name(self) -> str:
        return "Custom Tool Builder"

    @property
    def description(self) -> str:
        return (
            "Create reusable Custom Tools from GitHub repos or local folders. "
            "Use this instead of writing shell scripts when the user asks to turn a repo/folder into a tool."
        )

    @property
    def enabled_by_default(self) -> bool:
        return True

    def execute(self, query: str) -> str:
        return _run_builder("list")

    def as_langchain_tools(self) -> list:
        return [
            StructuredTool.from_function(
                func=_run_builder,
                name="custom_tool_builder",
                # The step-by-step flow and its rules live in custom_tool_builder_guide.
                description=(
                    "Turn a GitHub repo or local folder into a Row-Bot Custom Tool and manage it (start, refine, "
                    "test, set up, create, enable, promote, delete), following the Custom Tool Builder Guide. "
                    "Never register or install a Custom Tool by hand in the shell."
                ),
                args_schema=_CustomToolBuilderInput,
            )
        ]


registry.register(CustomToolBuilderTool())
