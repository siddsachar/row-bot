"""Bring this Row-Bot's workflows, skills, agents and files into a sandbox, and keep one back (X2).

Both ways copy only what an item is: never keys, chats, memory, run history, delivery targets or webhook secrets.
Into a sandbox, the host reads the item with its own functions and makes it in the sandbox through the sandbox's own
commands (``task.create``, ``skill.import``, ``profile.mutate``), as its window would, with the reviews and checks it
has there; a file is copied into its workspace. A workflow arrives paused, so its schedule never runs there by
itself. Back out, the host reads the item from the sandbox the same way and works out what would change here; the
``sandbox`` tool shows that on the person's own card, and only their approval writes it, with the host's own
functions, exactly as the card showed it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

from row_bot.sandbox_chat import SandboxChatError, SandboxClient

logger = logging.getLogger(__name__)

KINDS = ("workflow", "skill", "agent", "file")
KEPT_KINDS = ("workflow", "skill", "agent")
# The most a card says of one field before and after.
SHOWN = 240
_FILE_BYTES = 50 * 1024 * 1024


class SandboxItemError(SandboxChatError):
    """Something the person or Row-Bot should hear, in words."""


@dataclass(frozen=True)
class Change:
    label: str
    before: str
    after: str


@dataclass(frozen=True)
class Keep:
    """What keeping one item back would change here: shown on the card, and written exactly so."""

    kind: str
    name: str
    new: bool
    changes: list[Change]
    # The item's fields as the sandbox has them, as written here.
    fields: dict[str, Any] = field(repr=False)
    # Where the host's copy was when the card was made: a change here since then asks again.
    here: str = ""

    def binding(self, sandbox_id: str) -> str:
        shown = json.dumps([sandbox_id, self.kind, self.name, self.fields, self.here], sort_keys=True, default=str)
        return hashlib.sha256(shown.encode("utf-8")).hexdigest()


def parse(ref: str) -> tuple[str, str]:
    """``"workflow:Email replies"`` → ("workflow", "Email replies")."""
    kind, _, name = str(ref or "").partition(":")
    kind, name = kind.strip().casefold(), name.strip()
    if kind not in KINDS or not name:
        raise SandboxItemError(f'"{ref}" isn\'t one of: workflow:<name>, skill:<name>, agent:<name>, file:<path>.')
    return kind, name


def _same(a: str, b: str) -> bool:
    return " ".join(str(a).split()).casefold() == " ".join(str(b).split()).casefold()


# ── Workflows ────────────────────────────────────────────────────────────────

_WORKFLOW_FIELDS = (("name", "Name"), ("description", "Description"), ("icon", "Icon"), ("prompts", "Steps"),
                    ("schedule", "Schedule"), ("at", "Runs at"), ("timezone", "Time zone"),
                    ("notify_only", "Reminder only"), ("notify_label", "Reminder"))


def _host_workflow(name: str) -> Any:
    """The host's workflow named so (its editor snapshot), or None."""
    from row_bot import tasks
    from row_bot.application.task_controls import get_task_editor

    found = next((task for task in tasks.list_tasks() if _same(task.get("name", ""), name)), None)
    return get_task_editor(str(found["id"])) if found else None


def _workflow_fields(snapshot_fields: Any) -> dict[str, Any]:
    fields = asdict(snapshot_fields) if not isinstance(snapshot_fields, dict) else dict(snapshot_fields)
    fields["prompts"] = list(fields.get("prompts") or [])
    return fields


def _bring_workflow(client: SandboxClient, name: str) -> str:
    snapshot = _host_workflow(name)
    if snapshot is None:
        raise SandboxItemError(f'There\'s no workflow "{name}" here.')
    if _sandbox_workflow_id(client, snapshot.fields.name):
        return f'Workflow "{snapshot.fields.name}" is there already.'
    fields = _workflow_fields(snapshot.fields)
    # Paused, so its schedule never runs there by itself; no delivery targets of this Row-Bot's.
    fields.update(enabled=False, channels=None)
    client.command("/api/v1/tasks/commands", "task.create", {"fields": fields})
    return f'Brought workflow "{snapshot.fields.name}" (paused there; send "run it now" to try it).'


def _sandbox_workflow_id(client: SandboxClient, name: str) -> str:
    page = client.get(f"/api/v1/tasks?query={quote(name)}&limit=50")
    return next((str(item["id"]) for item in page.get("items") or [] if _same(item.get("name", ""), name)), "")


def _keep_workflow(client: SandboxClient, name: str) -> Keep:
    task_id = _sandbox_workflow_id(client, name)
    if not task_id:
        raise SandboxItemError(f'The sandbox has no workflow "{name}".')
    there = _workflow_fields(client.get(f"/api/v1/tasks/{quote(task_id)}/editing")["fields"])
    here = _host_workflow(name)
    before = _workflow_fields(here.fields) if here else None
    # Whether it runs, and where it delivers, stay as they are here: a new one arrives paused.
    there.update(enabled=before["enabled"] if before else False, channels=before["channels"] if before else None)
    return Keep("workflow", there["name"], before is None, _changes(_WORKFLOW_FIELDS, before, there), there,
                here.revision if here else "")


def _write_workflow(keep: Keep) -> None:
    from row_bot.application.task_controls import TaskEditableFields, create_saved_task, update_saved_task

    fields = TaskEditableFields(**{**keep.fields, "prompts": tuple(keep.fields["prompts"]),
                                   "channels": None if keep.fields["channels"] is None
                                   else tuple(keep.fields["channels"])})
    here = _host_workflow(keep.name)
    if keep.new:
        if here is not None:
            raise _changed_here()
        create_saved_task(fields, stable_task_id=uuid.uuid4().hex, validate=lambda: None)
    else:
        if here is None or here.revision != keep.here:
            raise _changed_here()
        update_saved_task(here.id, fields, expected_revision=here.revision, validate=lambda: None)


# ── Skills ───────────────────────────────────────────────────────────────────

_SKILL_FIELDS = (("display_name", "Name"), ("icon", "Icon"), ("description", "Description"),
                 ("instructions", "Instructions"), ("tags", "Tags"), ("version", "Version"))


def _host_skill(name: str) -> Any:
    from row_bot import skills

    skills.load_skills()
    return next((skill for skill in skills.get_all_skills()
                 if _same(skill.name, name) or _same(skill.display_name, name)), None)


def _bring_skill(client: SandboxClient, name: str) -> str:
    skill = _host_skill(name)
    if skill is None or skill.source != "user" or skill.path is None:
        raise SandboxItemError(f'There\'s no skill "{name}" of the person\'s own here (built-in skills are there '
                               "already).")
    try:
        content = (Path(skill.path) / "SKILL.md").read_text(encoding="utf-8")
    except OSError:
        raise SandboxItemError(f'The skill "{skill.display_name}" couldn\'t be read here.') from None
    if _sandbox_skill(client, skill.name):
        return f'Skill "{skill.display_name}" is there already.'
    revision = str(client.get("/api/v1/settings/skills?limit=1")["revision"])
    payload = {"revision": revision, "content": content}
    review = client.review("/api/v1/settings/skills/review", {"action": "skill.import", "payload": payload})
    client.command("/api/v1/settings/skills/commands", "skill.import",
                   {**payload, "review_id": review["review_id"]})
    return f'Brought skill "{skill.display_name}".'


def _sandbox_skill(client: SandboxClient, name: str) -> dict[str, Any] | None:
    page = client.get(f"/api/v1/settings/skills?query={quote(name)}&limit=50")
    found = next((item for item in page.get("items") or []
                  if _same(item.get("id", ""), name) or _same(item.get("display_name", ""), name)), None)
    if found is None:
        return None
    return client.get(f"/api/v1/settings/skills/items/{quote(str(found['id']))}")["skill"]


def _skill_fields(skill: Any) -> dict[str, Any]:
    get = skill.get if isinstance(skill, dict) else lambda key: getattr(skill, key)
    return {"display_name": get("display_name"), "icon": get("icon"), "description": get("description"),
            "instructions": get("instructions"), "tags": list(get("tags") or []),
            "activation": dict(get("activation") or {}), "version": str(get("version") or "1.0")}


def _keep_skill(client: SandboxClient, name: str) -> Keep:
    there = _sandbox_skill(client, name)
    if there is None:
        raise SandboxItemError(f'The sandbox has no skill "{name}".')
    if there.get("source") != "user":
        raise SandboxItemError(f'"{there.get("display_name")}" is a built-in skill there: nothing to keep.')
    skill_name = str(there["id"])
    here = _host_skill(skill_name)
    if here is not None and here.source != "user":
        raise SandboxItemError(f'"{here.display_name}" is a built-in skill here, which a copy can\'t replace.')
    before = _skill_fields(here) if here else None
    fields = {"name": skill_name, **_skill_fields(there)}
    return Keep("skill", skill_name, before is None, _changes(_SKILL_FIELDS, before, fields), fields,
                _digest(before))


def _write_skill(keep: Keep) -> None:
    from row_bot import skills

    here = _host_skill(keep.name)
    if (here is None) != keep.new or (here is not None and _digest(_skill_fields(here)) != keep.here):
        raise _changed_here()
    fields = {key: value for key, value in keep.fields.items() if key != "name"}
    if keep.new:
        skills.create_skill(keep.name, **fields)
    elif skills.update_skill(keep.name, **{key: value for key, value in fields.items() if key != "version"}) is None:
        raise _changed_here()


# ── Agents ───────────────────────────────────────────────────────────────────

_AGENT_FIELDS = (("display_name", "Name"), ("description", "Description"), ("when_to_use", "When to use"),
                 ("instructions", "Instructions"), ("capability", "Can"), ("skills", "Skills"),
                 ("context_mode", "Context"), ("workspace_mode", "Workspace"), ("approval_mode", "Approval"))


def _host_agent(name: str) -> dict[str, Any] | None:
    from row_bot import agent_profiles

    return next((profile for profile in agent_profiles.list_agent_profiles(enabled_only=False)
                 if _same(profile.get("slug", ""), name) or _same(profile.get("display_name", ""), name)), None)


def _agent_fields(profile: dict[str, Any]) -> dict[str, Any]:
    """Its fields as the profile commands take them (the public view, with its instructions)."""
    from row_bot.application.client_goal_profile_commands import _profile_public

    public = _profile_public(profile)
    return {**{key: public[key] for key in ("slug", "display_name", "description", "when_to_use", "capability",
                                             "skills", "context_mode", "workspace_mode", "approval_mode",
                                             "enabled")},
            "instructions": str(profile.get("instructions") or "")}


def _bring_agent(client: SandboxClient, name: str) -> str:
    profile = _host_agent(name)
    if profile is None or profile.get("source") == "builtin":
        raise SandboxItemError(f'There\'s no agent "{name}" of the person\'s own here (built-in agents are there '
                               "already).")
    if _sandbox_agent(client, str(profile["slug"])):
        return f'Agent "{profile["display_name"]}" is there already.'
    payload = {"profile_id": None, "revision": "none", "operation": "create", "fields": _agent_fields(profile),
               "target_slug": None, "target_name": None}
    review = client.review("/api/v1/settings/profiles/review", payload)
    client.command("/api/v1/settings/profiles/commands", "profile.mutate",
                   {**payload, "review_id": review["review_id"]})
    return f'Brought agent "{profile["display_name"]}".'


def _sandbox_agent(client: SandboxClient, name: str) -> dict[str, Any] | None:
    page = client.get(f"/api/v1/settings/profiles?query={quote(name)}&limit=50")
    return next((item for item in page.get("items") or []
                 if _same(item.get("slug", ""), name) or _same(item.get("display_name", ""), name)), None)


def _keep_agent(client: SandboxClient, name: str) -> Keep:
    there = _sandbox_agent(client, name)
    if there is None:
        raise SandboxItemError(f'The sandbox has no agent "{name}".')
    if there.get("source") == "builtin":
        raise SandboxItemError(f'"{there.get("display_name")}" is a built-in agent there: nothing to keep.')
    instructions = client.get(f"/api/v1/settings/profiles/items/{quote(str(there['id']))}/instructions")
    fields = {key: there[key] for key in ("slug", "display_name", "description", "when_to_use", "capability",
                                          "skills", "context_mode", "workspace_mode", "approval_mode", "enabled")}
    fields["instructions"] = str(instructions.get("instructions") or "")
    here = _host_agent(str(there["slug"]))
    if here is not None and here.get("source") == "builtin":
        raise SandboxItemError(f'"{here["display_name"]}" is a built-in agent here, which a copy can\'t replace.')
    before = _agent_fields(here) if here else None
    if before:  # Whether it's on stays as it is here.
        fields["enabled"] = before["enabled"]
    return Keep("agent", str(fields["slug"]), before is None, _changes(_AGENT_FIELDS, before, fields), fields,
                str(here.get("revision") or "") if here else "")


def _write_agent(keep: Keep) -> None:
    from row_bot import agent_profiles
    from row_bot.application.client_goal_profile_commands import _profile_payload

    here = _host_agent(keep.name)
    if (here is None) != keep.new or (here is not None and str(here.get("revision") or "") != keep.here):
        raise _changed_here()
    agent_profiles.save_agent_profile(_profile_payload(here, keep.fields))


# ── Files ────────────────────────────────────────────────────────────────────


def _bring_file(sandbox_id: str, relative: str) -> str:
    """A file or folder of the workspace, copied into the sandbox's workspace at the same place."""
    from row_bot import sandboxes
    from row_bot.approval_rules import workspace_root

    root = workspace_root()
    if not root:
        raise SandboxItemError("There's no workspace folder here to bring files from.")
    base = Path(root).resolve()
    source = (base / relative).resolve()
    if source != base and base not in source.parents or not source.exists():
        raise SandboxItemError(f'"{relative}" isn\'t in the workspace here.')
    target = sandboxes.files_folder(sandbox_id) / source.relative_to(base)
    size = sum(item.stat().st_size for item in source.rglob("*") if item.is_file()) if source.is_dir() \
        else source.stat().st_size
    if size > _FILE_BYTES:
        raise SandboxItemError(f'"{relative}" is too big to bring (over 50 MB).')
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, target, dirs_exist_ok=True)
    else:
        shutil.copy2(source, target)
    return f'Brought file "{source.relative_to(base).as_posix()}" into its workspace.'


# ── Both ways ────────────────────────────────────────────────────────────────

_BRING: dict[str, Callable[[SandboxClient, str], str]] = {
    "workflow": _bring_workflow, "skill": _bring_skill, "agent": _bring_agent}
_KEEP: dict[str, Callable[[SandboxClient, str], Keep]] = {
    "workflow": _keep_workflow, "skill": _keep_skill, "agent": _keep_agent}
_WRITE: dict[str, Callable[[Keep], None]] = {
    "workflow": _write_workflow, "skill": _write_skill, "agent": _write_agent}


def bring(sandbox_id: str, refs: list[str], signed_in: Callable[[str, Callable[[SandboxClient], Any]], Any]) -> \
        list[str]:
    """Each item into the running sandbox, one line each; one that can't come says why, and the rest still come."""
    lines = []
    for ref in refs:
        try:
            kind, name = parse(ref)
            if kind == "file":
                lines.append(_bring_file(sandbox_id, name))
            else:
                lines.append(signed_in(sandbox_id, lambda client, kind=kind, name=name: _BRING[kind](client, name)))
        except SandboxChatError as error:
            lines.append(f"{ref}: {error}")
        except Exception:
            logger.warning("A sandbox bring failed", exc_info=True)
            lines.append(f"{ref}: it couldn't be brought.")
    return lines


def keep_preview(sandbox_id: str, ref: str, signed_in: Callable[[str, Callable[[SandboxClient], Any]], Any]) -> Keep:
    kind, name = parse(ref)
    if kind not in KEPT_KINDS:
        raise SandboxItemError("Files come out with the workspace file tools' copy, not keep.")
    return signed_in(sandbox_id, lambda client: _KEEP[kind](client, name))


def write(keep: Keep) -> None:
    """The item here, exactly as its card showed it; refused if it changed here since."""
    _WRITE[keep.kind](keep)


def _changed_here() -> SandboxItemError:
    return SandboxItemError("It changed in this Row-Bot meanwhile, so nothing was kept: keep again to see what "
                            "would change now.")


def _digest(value: Any) -> str:
    return "" if value is None else hashlib.sha256(json.dumps(value, sort_keys=True, default=str)
                                                    .encode("utf-8")).hexdigest()


def _words(value: Any) -> str:
    """A field's value as its card says it, on one line and cut to fit."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        value = " / ".join(str(item).strip() for item in value if str(item).strip())
    text = " ".join(str(value or "").split())
    return text if len(text) <= SHOWN else text[:SHOWN - 1].rstrip() + "…"


def _changes(labels: tuple[tuple[str, str], ...], before: dict[str, Any] | None,
             after: dict[str, Any]) -> list[Change]:
    """Each field that differs, in words; a new item lists what it has."""
    changes = []
    for key, label in labels:
        old = before.get(key) if before else None
        new = after.get(key)
        if before is not None and old == new:
            continue
        if before is None and new in (None, "", [], False):
            continue
        changes.append(Change(label, _words(old) if before is not None else "", _words(new)))
    return changes
