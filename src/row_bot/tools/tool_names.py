"""The reply to a call of a tool that isn't there (tools audit WP1).

A local model sometimes calls a tool by a name it made up from the real ones (``workspace_file_find`` for
``workspace_find``, ``shell`` for ``run_command``). Such a call runs nothing; its reply names the nearest tool this
conversation offers, with that tool's arguments, so the next call can be right. It only suggests: the model still
makes the call, which goes through the tool's own approvals and limits.
"""
from __future__ import annotations

import difflib
import re
from typing import Iterable, Mapping

# Words a made-up name uses for what Row-Bot's names say another way.
_SAME = {
    "shell": "command", "bash": "command", "terminal": "command", "powershell": "command", "cmd": "command",
    "exec": "run", "execute": "run",
    "list": "find", "search": "find", "grep": "find", "glob": "find", "ls": "find",
    "get": "read", "open": "read", "view": "read", "cat": "read",
    "remove": "delete", "rm": "delete", "del": "delete",
    "files": "file", "dir": "folder", "directory": "folder",
}
_CLOSE_ENOUGH = 0.5
# Old names still accepted: each runs the tool under its new name, with the arguments PRESET gives it (a merged
# tool's old name says which part it was: wikipedia is web_search with source="wikipedia", tools audit WP3).
RENAMED = {"workspace_file_delete": "workspace_delete_file",
           "duckduckgo": "web_search", "youcom_search": "web_search", "wikipedia": "web_search", "arxiv": "web_search",
           "youtube_search": "web_search", "searchapi_search": "web_search",
           "row_bot_docs": "row_bot_status", "create_code_folder": "code_folder", "use_code_folder": "code_folder",
           "clone_repository": "code_folder", "youtube_transcript": "read_url",
           "get_current_weather": "weather", "get_weather_forecast": "weather",
           "row_bot_apply_proposal": "row_bot_proposal", "row_bot_reject_proposal": "row_bot_proposal",
           "row_bot_verify_proposal": "row_bot_proposal", "list_conversations": "search_conversations",
           "developer_preview_patch": "developer_apply_patch", "developer_git_status": "developer_workspace_info"}
PRESET = {"duckduckgo": {"source": "web"}, "youcom_search": {"source": "web"}, "wikipedia": {"source": "wikipedia"},
          "searchapi_search": {"source": "web"},
          "arxiv": {"source": "arxiv"}, "youtube_search": {"source": "youtube"}, "row_bot_docs": {"category": "docs"},
          "create_code_folder": {"action": "create"}, "use_code_folder": {"action": "use"},
          "clone_repository": {"action": "clone"}, "get_weather_forecast": {"days": 3},
          "row_bot_apply_proposal": {"action": "apply"}, "row_bot_reject_proposal": {"action": "reject"},
          "row_bot_verify_proposal": {"action": "verify"}, "developer_preview_patch": {"dry_run": True}}


def _words(name: str) -> set[str]:
    return {_SAME.get(word, word) for word in re.split(r"[^a-z0-9]+", name.lower()) if word}


def _likeness(asked: str, offered: str) -> float:
    asked_words, offered_words = _words(asked), _words(offered)
    shared = len(asked_words & offered_words) / len(asked_words | offered_words) if asked_words | offered_words else 0
    spelled = difflib.SequenceMatcher(None, asked.lower(), offered.lower()).ratio()
    # Half the words in common, or nearly the same spelling (a typo).
    return max(shared, 1.0 if spelled >= 0.9 else 0.0)


def nearest(asked: str, offered: Iterable[str]) -> str | None:
    """The offered name closest to *asked*, or None when none is close enough."""
    scored = sorted(((_likeness(asked, name), name) for name in set(offered) if name), reverse=True)
    if not scored or scored[0][0] < _CLOSE_ENOUGH:
        return None
    return scored[0][1]


def unknown_tool_reply(asked: str, offered: Mapping[str, Mapping]) -> str:
    """What the call of *asked* returns; *offered* maps each tool name to its JSON-schema parameters."""
    name = nearest(asked, offered)
    if name is None:
        return (f"There is no tool named {asked}, and nothing ran. Use one of your tools, or tool_search to find "
                "one.")
    parameters = offered.get(name) or {}
    fields = list((parameters.get("properties") or {}))
    required = [field for field in fields if field in set(parameters.get("required") or ())]
    shown = ", ".join(f"{field}{'' if field in required else '?'}" for field in fields) or "no arguments"
    return f"There is no tool named {asked}, and nothing ran. Did you mean {name}({shown})?"
