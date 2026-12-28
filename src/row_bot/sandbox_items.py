"""Bring this Row-Bot's workflows, skills, agents and files into a sandbox, and keep one back (X2).

Both ways copy only what an item says and does: never keys, chats, memory, run history, delivery targets or webhook
secrets, and text with what looks like a key isn't copied at all. Into a sandbox, the host reads the item with its
own functions and makes it there through the sandbox's own commands (``task.create``, ``skill.import``,
``profile.mutate``), as its window would, with the reviews and checks it has there; one the sandbox has already is
updated, never doubled. A workflow arrives paused, so its schedule never runs there by itself, and at its own
approval level; a copy there already keeps the level it has there, and bring says when that isn't the same. A file is
copied into its workspace.

Back out, the host reads the item from the sandbox the same way and works out what would change here, line by line,
in full. What decides what an item may do stays this Row-Bot's own (its approval level, what an agent can do, a
workflow's model, whether it's on and where it delivers): the card says when the sandbox's differs, and never copies
it. The ``sandbox`` tool shows the change on the person's own card, and only their approval writes it, with the
host's own functions, exactly as the card showed it.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import logging
import re
import shutil
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import quote, urlsplit

from row_bot.sandbox_chat import SandboxBusy, SandboxChatError, SandboxClient

logger = logging.getLogger(__name__)

KINDS = ("workflow", "skill", "agent", "mcp", "plugin", "file")
KEPT_KINDS = ("workflow", "skill", "agent")
# The most one card shows in full: a bigger change is made smaller in the sandbox first.
CHANGE_CHARACTERS = 16_000
CHANGE_ROWS = 200
_FILE_BYTES = 50 * 1024 * 1024
_SKILL_BYTES = 64 * 1024  # As a skill import takes.
_LEVELS = {"approve": "Ask", "auto": "Auto", "full": "Hands-off", "block": "Blocked", "inherit": "the chat's level"}
_CAN = {"read_only": "only read", "write_capable": "change files", "orchestrator": "change files and run helpers"}


class SandboxItemError(SandboxChatError):
    """Something the person or Row-Bot should hear, in words."""


@dataclass(frozen=True)
class Change:
    """One row of the card: a field, or one step or line of one, before and after (in full)."""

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
    # The item's fields as written here: the sandbox's, with what stays this Row-Bot's own.
    fields: dict[str, Any] = field(repr=False)
    # Where the host's copy was when the card was made: a change here since then asks again.
    here: str = ""
    # What the card says besides the changes: what isn't copied, and a change here since it was brought in.
    notes: list[str] = field(default_factory=list)

    def binding(self, sandbox_id: str) -> str:
        shown = json.dumps([sandbox_id, self.kind, self.name, self.fields, self.here], sort_keys=True, default=str)
        return hashlib.sha256(shown.encode("utf-8")).hexdigest()


def parse(ref: str) -> tuple[str, str]:
    """``"workflow:Email replies"`` → ("workflow", "Email replies")."""
    kind, _, name = str(ref or "").partition(":")
    kind, name = kind.strip().casefold(), name.strip()
    name = name if kind == "file" else _without_icon(name)
    if kind not in KINDS or not name:
        raise SandboxItemError(f'"{ref}" isn\'t one of: workflow:<name>, skill:<name>, agent:<name>, mcp:<name>, '
                               "file:<path>.")
    return kind, name


def _without_icon(name: str) -> str:
    """A name without the icon a list shows before it: "✉️ Email replies" → "Email replies"."""
    text = str(name).strip()
    while text and (text[0].isspace() or unicodedata.category(text[0])[0] == "S"
                    or unicodedata.category(text[0]) in {"Mn", "Me", "Cf"}):
        text = text[1:]
    return text


def _bare(name: str) -> str:
    return " ".join(_without_icon(name).split()).casefold()


def _same(a: str, b: str) -> bool:
    return _bare(a) == _bare(b)


def _no_keys(kind: str, name: str, *texts: Any, verb: str) -> None:
    """Text with what looks like a key (V17's shapes) never travels: the item isn't copied."""
    from row_bot.pasted_keys import SIGN_IN_CODE, scrub

    for text in texts:
        for value in text if isinstance(text, (list, tuple)) else [text]:
            if any(found != SIGN_IN_CODE for found in scrub(str(value or "")).removed):
                raise SandboxItemError(f'{kind.capitalize()} "{name}" has what looks like a key, so it wasn\'t '
                                       f"{verb}. Tell the person; don't copy it another way.")


def _signed_link(value: str) -> bool:
    """A link with a password in it (``postgres://user:pass@host``), or a name in a web address
    (``https://<token>@github.com``): either can be a key."""
    try:
        link = urlsplit(value.strip())
        return bool(link.password or (link.scheme in {"http", "https"} and link.username))
    except ValueError:
        return False


def _digest(value: Any) -> str:
    return "" if value is None else hashlib.sha256(json.dumps(value, sort_keys=True, default=str)
                                                    .encode("utf-8")).hexdigest()


# ── What was brought, so keep can tell a change here since ──────────────────


def _record_path(sandbox_id: str) -> Path:
    from row_bot import sandboxes

    return sandboxes.files_folder(sandbox_id).parent / sandboxes._BROUGHT


def _brought(sandbox_id: str) -> dict[str, str]:
    try:
        saved = json.loads(_record_path(sandbox_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return saved if isinstance(saved, dict) else {}


def _remember(sandbox_id: str, kind: str, name: str, compared: dict[str, Any], there: dict[str, Any] | None) -> None:
    """What was brought (as it was here) and the sandbox's copy just after (as the sandbox keeps it)."""
    key = f"{kind}:{name.casefold()}"
    record = {**_brought(sandbox_id), key: _digest(compared), f"there:{key}": _digest(there)}
    path = _record_path(sandbox_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")


def _replaced(what: str, sandbox_id: str, kind: str, name: str, there: dict[str, Any],
              here: dict[str, Any]) -> str:
    """Bring's line for a copy the sandbox had already: whether it had changes of its own (since it was last
    brought, or, never brought, against this Row-Bot's) that bring just replaced."""
    brought = _brought(sandbox_id).get(f"there:{kind}:{name.casefold()}")
    if _digest(there) != (brought or _digest(here)):
        return f"{what} was there already, with changes of its own: replaced them with this Row-Bot's copy."
    return f"{what} was there already: updated it to this Row-Bot's copy."


def _changed_since(sandbox_id: str, kind: str, name: str, compared: dict[str, Any] | None) -> list[str]:
    brought = _brought(sandbox_id).get(f"{kind}:{name.casefold()}")
    if compared is None or not brought or brought == _digest(compared):
        return []
    return ["It changed in your Row-Bot since it was brought in: “before” is how it is now."]


# ── Workflows ────────────────────────────────────────────────────────────────

# What a workflow says and when: whether it's on and where it delivers stay this Row-Bot's.
_WORKFLOW_FIELDS = (("description", "Description"), ("icon", "Icon"), ("prompts", "Step"), ("schedule", "Schedule"),
                    ("at", "Runs at"), ("timezone", "Time zone"), ("notify_only", "Reminder only"),
                    ("notify_label", "Reminder"))


def _host_workflow(name: str) -> Any:
    """The host's workflow named so (its editor snapshot), or None."""
    from row_bot import tasks
    from row_bot.application.task_controls import get_task_editor

    found = next((task for task in tasks.list_tasks() if _same(task.get("name", ""), name)), None)
    return get_task_editor(str(found["id"])) if found else None


def _host_workflow_settings(task_id: str) -> Any:
    from row_bot.application.task_settings_controls import get_task_settings

    return get_task_settings(task_id).fields


def _workflow_fields(snapshot_fields: Any) -> dict[str, Any]:
    fields = asdict(snapshot_fields) if not isinstance(snapshot_fields, dict) else dict(snapshot_fields)
    fields["prompts"] = list(fields.get("prompts") or [])
    fields["channels"] = None if fields.get("channels") is None else list(fields["channels"])
    return fields


def _compared(fields: dict[str, Any], labels: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    return {key: fields.get(key) for key, _label in labels}


def _sandbox_workflow_id(client: SandboxClient, name: str) -> str:
    page = client.get(f"/api/v1/tasks?query={quote(name)}&limit=50")
    return next((str(item["id"]) for item in page.get("items") or [] if _same(item.get("name", ""), name)), "")


def _there_workflow(client: SandboxClient, name: str) -> dict[str, Any] | None:
    task_id = _sandbox_workflow_id(client, name)
    return _compared(_workflow_fields(client.get(f"/api/v1/tasks/{quote(task_id)}/editing")["fields"]),
                     _WORKFLOW_FIELDS) if task_id else None


def _set_level(client: SandboxClient, task_id: str, level: str) -> None:
    """A new copy's level: the workflow's own here, but Hands-off arrives as Auto. Only the person turns Hands-off on,
    in each Row-Bot."""
    level = "auto" if level == "full" else level
    path = f"/api/v1/tasks/{quote(task_id)}/settings"
    fields = client.get(path)["fields"]
    if fields.get("approval_mode") == level:
        return
    fields = {**fields, "approval_mode": level}
    try:
        reviewed = client.review(f"{path}-review", fields)
        client.command("/api/v1/tasks/commands", "task.settings.update", {
            "task_id": task_id, "task_revision": reviewed["revision"], "fields": fields,
            "profile_revision": reviewed["profile_revision"]})
    except SandboxChatError:
        logger.warning("The level of a workflow brought into a sandbox couldn't be set", exc_info=True)


def _level_line(client: SandboxClient, task_id: str, level: str) -> str:
    """What bring says when the sandbox's copy runs at another level than the workflow here."""
    from row_bot.approval_policy import approval_label

    there = client.get(f"/api/v1/tasks/{quote(task_id)}/settings")["fields"].get("approval_mode")
    if not there or there == level:
        return ""
    return f" Its approval level in the sandbox: {approval_label(there)} (yours stays at {approval_label(level)})."


def _runs_looser(client: SandboxClient, task_id: str) -> bool:
    """Whether the sandbox's workflow runs at a looser level than the chat that brings a change to it."""
    from row_bot.approval_policy import approval_rank, known_approval_mode
    from row_bot.workflow_levels import chat_level

    here = chat_level()
    if not here:
        return False  # The person's own press.
    there = client.get(f"/api/v1/tasks/{quote(task_id)}/settings")["fields"].get("approval_mode")
    return approval_rank(known_approval_mode(there) or "full") > approval_rank(here)


def _bring_workflow(client: SandboxClient, sandbox_id: str, name: str) -> str:
    snapshot = _host_workflow(name)
    if snapshot is None:
        raise SandboxItemError(f'There\'s no workflow "{name}" here.')
    fields = _workflow_fields(snapshot.fields)
    # Projects are each Row-Bot's own (5.6 P7): the sandbox's copy stays in whichever it is in there.
    fields.pop("chat_project_id", None)
    title = fields["name"]
    _no_keys("workflow", title, fields["prompts"], fields["description"], fields["notify_label"], verb="brought")
    from row_bot import sandbox_outbox, tasks

    level = tasks.get_task_approval_mode({"safety_mode": snapshot.approval_mode})
    there = _sandbox_workflow_id(client, title)
    if there:  # The sandbox's copy becomes this one; it stays as paused, and delivers, as it was there.
        current = client.get(f"/api/v1/tasks/{quote(there)}/editing")
        said = _replaced(f'Workflow "{title}"', sandbox_id, "workflow", title,
                         _compared(_workflow_fields(current["fields"]), _WORKFLOW_FIELDS),
                         _compared(fields, _WORKFLOW_FIELDS))
        fields.update(enabled=current["fields"]["enabled"], channels=current["fields"]["channels"])
        if fields["enabled"] and _runs_looser(client, there):
            fields["enabled"] = False  # Its schedule would run what this chat brought at a looser level.
            said += " It's paused there now, as it runs at a looser approval level than this chat."
        if "chat_project_id" in current["fields"]:
            fields["chat_project_id"] = current["fields"]["chat_project_id"]
        client.command("/api/v1/tasks/commands", "task.update",
                       {"task_id": there, "task_revision": current["revision"], "fields": fields})
    else:
        # Paused, so its schedule never runs there by itself. Where it delivers here becomes the sandbox's
        # matching made-up target (its outbox, X5), never one of this Row-Bot's.
        delivers = tasks.get_effective_task_channel_names({"channels": fields["channels"]})
        client.command("/api/v1/tasks/commands", "task.create", {"fields": {
            **fields, "enabled": False, "channels": sandbox_outbox.made_up_channels(delivers)}})
        said = (f'Brought workflow "{title}" (paused there: to try it, send "switch the {title} workflow on, run it '
                'now, then switch it off again").')
        there = _sandbox_workflow_id(client, title)
        _set_level(client, there, level)
    said += _level_line(client, there, level)
    _remember(sandbox_id, "workflow", title, _compared(_workflow_fields(snapshot.fields), _WORKFLOW_FIELDS),
              _there_workflow(client, title))
    return said


def _keep_workflow(client: SandboxClient, sandbox_id: str, name: str) -> Keep:
    task_id = _sandbox_workflow_id(client, name)
    if not task_id:
        raise SandboxItemError(f'The sandbox has no workflow "{name}".')
    there = _workflow_fields(client.get(f"/api/v1/tasks/{quote(task_id)}/editing")["fields"])
    _no_keys("workflow", there["name"], there["prompts"], there["description"], there["notify_label"], verb="kept")
    here = _host_workflow(there["name"])
    before = _workflow_fields(here.fields) if here else None
    timed = bool(there.get("schedule") or there.get("at"))
    # Whether it runs, and where it delivers, stay as they are here: a new one with a schedule arrives off.
    there.update(enabled=before["enabled"] if before else not timed, channels=before["channels"] if before else None,
                 chat_project_id=before["chat_project_id"] if before else "")
    notes = _changed_since(sandbox_id, "workflow", there["name"], _compared(before, _WORKFLOW_FIELDS)
                           if before else None)
    if before is None and timed:
        notes.append("It arrives turned off: turn it on in Workflows when you want it to run.")
    settings = client.get(f"/api/v1/tasks/{quote(task_id)}/settings")["fields"]
    held = _host_workflow_settings(here.id) if here else None
    level = str(settings.get("approval_mode") or "")
    if level and level != (held.approval_mode if held else "inherit"):
        notes.append(f"Not copied: its approval level in the sandbox ({_LEVELS.get(level, level)}).")
    from row_bot import tasks, workflow_levels

    if here and (saved := tasks.get_task(here.id)):
        notes += workflow_levels.looser_words(saved)
    model = str(settings.get("model_override") or "")
    if model and model != (str(held.model_override or "") if held else ""):
        notes.append(f"Not copied: its model in the sandbox ({model.split(':')[-1]}).")
    return Keep("workflow", there["name"], before is None, _changes(_WORKFLOW_FIELDS, before, there), there,
                here.revision if here else "", notes)


def _write_workflow(keep: Keep) -> None:
    from row_bot import tasks, workflow_levels
    from row_bot.application.task_controls import TaskEditableFields, create_saved_task, update_saved_task

    fields = TaskEditableFields(**{**keep.fields, "prompts": tuple(keep.fields["prompts"]),
                                   "channels": None if keep.fields["channels"] is None
                                   else tuple(keep.fields["channels"])})
    here = _host_workflow(keep.name)
    if keep.new:
        if here is not None:
            raise _changed_here()
        new_id = uuid.uuid4().hex
        # The person said yes to this very workflow, on keep's card.
        with workflow_levels.approved({new_id: workflow_levels.default_level()}):
            create_saved_task(fields, stable_task_id=new_id, validate=lambda: None)
    else:
        if here is None or here.revision != keep.here:
            raise _changed_here()
        with workflow_levels.approved(workflow_levels.levels_with(tasks.get_task(here.id) or {"id": here.id})):
            update_saved_task(here.id, fields, expected_revision=here.revision, validate=lambda: None)


# ── Skills ───────────────────────────────────────────────────────────────────

_SKILL_FIELDS = (("display_name", "Name"), ("icon", "Icon"), ("description", "Description"),
                 ("instructions", "Instructions"), ("tags", "Tags"), ("activation", "Used when"),
                 ("version", "Version"))


def _host_skill(name: str) -> Any:
    from row_bot import skills

    skills.load_skills()
    return next((skill for skill in skills.get_all_skills()
                 if _same(skill.name, name) or _same(skill.display_name, name)), None)


def _skill_fields(skill: Any) -> dict[str, Any]:
    get = skill.get if isinstance(skill, dict) else lambda key: getattr(skill, key)
    return {"display_name": get("display_name"), "icon": get("icon"), "description": get("description"),
            "instructions": get("instructions"), "tags": list(get("tags") or []),
            "activation": dict(get("activation") or {}), "version": str(get("version") or "1.0")}


def _sandbox_skill(client: SandboxClient, name: str) -> dict[str, Any] | None:
    page = client.get(f"/api/v1/settings/skills?query={quote(name)}&limit=50")
    found = next((item for item in page.get("items") or []
                  if _same(item.get("id", ""), name) or _same(item.get("display_name", ""), name)), None)
    if found is None:
        return None
    return {**client.get(f"/api/v1/settings/skills/items/{quote(str(found['id']))}")["skill"],
            "revision": found.get("revision")}


def _proposed_skill(name: str) -> tuple[Any, str, str] | None:
    """A skill proposed here and not applied yet: a new one by its name or the proposal's id, or a change to one of
    the person's own by the proposal's id (its name is the skill's own). The skill as applying it would write it,
    its SKILL.md, and where it came from."""
    from row_bot import evolution, skills

    for proposal in evolution.list_proposals(include_terminal=False):
        kind, payload = proposal.get("proposal_type"), proposal.get("payload") or {}
        names = (proposal.get("id"), *((payload.get("name"), payload.get("display_name"))
                                       if kind == "create_skill" else ()))
        if kind not in {"create_skill", "patch_skill"} or not any(_same(str(given), name) for given in names
                                                                  if given):
            continue
        if kind == "create_skill":
            meta = {"name": evolution.normalize_skill_name(str(payload.get("name") or "")),
                    "display_name": str(payload.get("display_name") or ""),
                    "icon": str(payload.get("icon") or "sparkles"),
                    "description": str(payload.get("description") or ""),
                    "version": str(payload.get("version") or "1.0"), "author": "User", "enabled_by_default": True}
            if payload.get("tags"):
                meta["tags"] = [str(tag) for tag in payload["tags"]]
            instructions = str(payload.get("instructions") or "")
        else:
            own = _host_skill(str(payload.get("target_skill") or payload.get("name") or ""))
            if own is None or own.source != "user":
                continue
            if evolution.learning_draft(proposal):
                from row_bot.learning import changes

                # Learning's edit is a whole text written on what the skill said then (L-c): never over later words.
                if changes.skill_changed_since_test(proposal):
                    raise SandboxItemError(f'Skill edit "{proposal.get("id")}" was written for an older version of '
                                           f'"{own.display_name}": the person tests it again on what the skill says '
                                           "now (Test again) before it can be brought.")
            meta = {"name": own.name, "display_name": own.display_name, "icon": own.icon,
                    "description": own.description, "version": own.version, "author": "User",
                    "enabled_by_default": True, **({"tags": list(own.tags)} if own.tags else {}),
                    **({"activation": dict(own.activation)} if own.activation else {})}
            instructions = evolution._updated_instructions_for_patch(own, payload)  # noqa: SLF001 - as applied
        content = f"---\n{skills._build_ordered_frontmatter(meta)}---\n\n{instructions}\n"  # noqa: SLF001
        skill = skills._parse_skill_text(content, Path(meta["name"]) / "SKILL.md", "user")  # noqa: SLF001
        if skill is not None:
            return skill, content, " (the proposed version, not applied in this Row-Bot)"
    return None


def _workspace_skill(relative: str) -> tuple[Any, str, str] | None:
    """A skill folder (or its SKILL.md) in the workspace: the skill, its SKILL.md and where it came from."""
    from row_bot import skills
    from row_bot.approval_rules import workspace_root

    if not workspace_root():
        return None
    try:
        base, source = _in_workspace(relative)
    except SandboxItemError:
        return None
    path = source / "SKILL.md" if source.is_dir() else source
    if path.name != "SKILL.md" or not path.is_file() or _linked(path):
        return None
    if path.stat().st_size > _SKILL_BYTES:
        raise SandboxItemError(f'"{relative}" is too big for a skill.')
    content = path.read_text(encoding="utf-8-sig")
    skill = skills._parse_skill_text(content, path, "user")  # noqa: SLF001 - as the skills list reads one
    if skill is None:
        raise SandboxItemError(f'"{relative}" isn\'t a skill: its SKILL.md has no name and description.')
    return skill, content, f" (from the workspace's {path.relative_to(base).parent.as_posix()})"


def _skill_to_bring(name: str) -> tuple[Any, str, str]:
    """The skill a bring names: the person's own, else one proposed here and not applied yet, else a skill folder
    in the workspace; with its SKILL.md and where it came from."""
    skill = _host_skill(name)
    if skill is not None and skill.source == "user" and skill.path is not None:
        try:
            return skill, (Path(skill.path) / "SKILL.md").read_text(encoding="utf-8"), ""
        except OSError:
            raise SandboxItemError(f'The skill "{skill.display_name}" couldn\'t be read here.') from None
    found = _proposed_skill(name) or _workspace_skill(name)
    if found is None:
        raise SandboxItemError(f'There\'s no skill "{name}" here: none of the person\'s own, none proposed, and no '
                               "skill folder by that path in the workspace (built-in skills are there already).")
    return found


def _bring_skill(client: SandboxClient, sandbox_id: str, name: str) -> str:
    skill, content, came_from = _skill_to_bring(name)
    fields = _skill_fields(skill)
    _no_keys("skill", skill.display_name, fields["instructions"], fields["description"], verb="brought")
    revision = str(client.get("/api/v1/settings/skills?limit=1")["revision"])
    there = _sandbox_skill(client, skill.name)
    if there is not None:
        if there.get("source") != "user":
            raise SandboxItemError(f'"{skill.display_name}" is a built-in skill there, which a copy can\'t replace.')
        edit = {key: value for key, value in fields.items() if key != "icon" or value}
        said = _replaced(f'Skill "{skill.display_name}"', sandbox_id, "skill", skill.name, _skill_fields(there), fields)
        payload = {"revision": revision, "name": str(there["id"]), "skill_revision": there["revision"],
                   "fields": edit}
        review = client.review("/api/v1/settings/skills/review", {"action": "skill.edit", "payload": payload})
        client.command("/api/v1/settings/skills/commands", "skill.edit", {**payload, "review_id": review["review_id"]})
    else:
        payload = {"revision": revision, "content": content}
        review = client.review("/api/v1/settings/skills/review", {"action": "skill.import", "payload": payload})
        client.command("/api/v1/settings/skills/commands", "skill.import",
                       {**payload, "review_id": review["review_id"]})
        said = f'Brought skill "{skill.display_name}".'
    after = _sandbox_skill(client, skill.name)
    _remember(sandbox_id, "skill", skill.name, fields, _skill_fields(after) if after else None)
    return said[:-1] + came_from + "." if came_from else said


def _keep_skill(client: SandboxClient, sandbox_id: str, name: str) -> Keep:
    there = _sandbox_skill(client, name)
    if there is None:
        raise SandboxItemError(f'The sandbox has no skill "{name}".')
    if there.get("source") != "user":
        raise SandboxItemError(f'"{there.get("display_name")}" is a built-in skill there: nothing to keep.')
    skill_name = str(there["id"])
    fields = _skill_fields(there)
    _no_keys("skill", fields["display_name"], fields["instructions"], fields["description"], verb="kept")
    here = _host_skill(skill_name)
    if here is not None and here.source != "user":
        raise SandboxItemError(f'"{here.display_name}" is a built-in skill here, which a copy can\'t replace.')
    before = _skill_fields(here) if here else None
    notes = _changed_since(sandbox_id, "skill", skill_name, before)
    if _still_proposed(skill_name):
        notes.append("The proposal for it is still waiting here; dismiss it if this replaces it.")
    return Keep("skill", skill_name, before is None, _changes(_SKILL_FIELDS, before, fields),
                {"name": skill_name, **fields}, _digest(before), notes)


def _still_proposed(skill_name: str) -> bool:
    """A skill proposal here not applied yet that makes or changes this skill."""
    from row_bot import evolution

    return any(proposal.get("proposal_type") in {"create_skill", "patch_skill"} and any(
        _same(str(given), skill_name) for given in (payload.get("name"), payload.get("target_skill")) if given)
        for proposal in evolution.list_proposals(include_terminal=False)
        for payload in [proposal.get("payload") or {}])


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

# What an agent says and how it works: what it can do and its approval level stay this Row-Bot's.
_AGENT_FIELDS = (("display_name", "Name"), ("description", "Description"), ("when_to_use", "When to use"),
                 ("instructions", "Instructions"), ("skills", "Skills"), ("context_mode", "Context"),
                 ("workspace_mode", "Workspace"))
_AGENT_KEYS = ("slug", "display_name", "description", "when_to_use", "capability", "skills", "context_mode",
               "workspace_mode", "approval_mode", "enabled")


def _host_agent(name: str) -> dict[str, Any] | None:
    from row_bot import agent_profiles

    return next((profile for profile in agent_profiles.list_agent_profiles(enabled_only=False)
                 if _same(profile.get("slug", ""), name) or _same(profile.get("display_name", ""), name)), None)


def _agent_fields(profile: dict[str, Any]) -> dict[str, Any]:
    """Its fields as the profile commands take them (the public view, with its instructions)."""
    from row_bot.application.client_goal_profile_commands import _profile_public

    public = _profile_public(profile)
    return {**{key: public[key] for key in _AGENT_KEYS}, "instructions": str(profile.get("instructions") or "")}


def _sandbox_agent(client: SandboxClient, name: str) -> dict[str, Any] | None:
    page = client.get(f"/api/v1/settings/profiles?query={quote(name)}&limit=50")
    return next((item for item in page.get("items") or []
                 if _same(item.get("slug", ""), name) or _same(item.get("display_name", ""), name)), None)


def _sandbox_agent_fields(client: SandboxClient, there: dict[str, Any]) -> dict[str, Any]:
    instructions = client.get(f"/api/v1/settings/profiles/items/{quote(str(there['id']))}/instructions")
    return {**{key: there[key] for key in _AGENT_KEYS}, "instructions": str(instructions.get("instructions") or "")}


def _bring_agent(client: SandboxClient, sandbox_id: str, name: str) -> str:
    profile = _host_agent(name)
    if profile is None or profile.get("source") == "builtin":
        raise SandboxItemError(f'There\'s no agent "{name}" of the person\'s own here (built-in agents are there '
                               "already).")
    fields = _agent_fields(profile)
    _no_keys("agent", profile["display_name"], fields["instructions"], fields["description"],
             fields["when_to_use"], verb="brought")
    there = _sandbox_agent(client, str(profile["slug"]))
    if there is not None:
        if there.get("source") == "builtin":
            raise SandboxItemError(f'"{there["display_name"]}" is a built-in agent there, which a copy can\'t '
                                   "replace.")
        payload = {"profile_id": there["id"], "revision": str(there["revision"]), "operation": "edit",
                   "fields": {**fields, "enabled": there["enabled"]}, "target_slug": None, "target_name": None}
        said = _replaced(f'Agent "{profile["display_name"]}"', sandbox_id, "agent", str(profile["slug"]),
                         _compared(_sandbox_agent_fields(client, there), _AGENT_FIELDS),
                         _compared(fields, _AGENT_FIELDS))
    else:
        payload = {"profile_id": None, "revision": "none", "operation": "create", "fields": fields,
                   "target_slug": None, "target_name": None}
        said = f'Brought agent "{profile["display_name"]}".'
    review = client.review("/api/v1/settings/profiles/review", payload)
    client.command("/api/v1/settings/profiles/commands", "profile.mutate", {**payload, "review_id": review["review_id"]})
    after = _sandbox_agent(client, str(profile["slug"]))
    _remember(sandbox_id, "agent", str(profile["slug"]), _compared(fields, _AGENT_FIELDS),
              _compared(_sandbox_agent_fields(client, after), _AGENT_FIELDS) if after else None)
    return said


def _keep_agent(client: SandboxClient, sandbox_id: str, name: str) -> Keep:
    there = _sandbox_agent(client, name)
    if there is None:
        raise SandboxItemError(f'The sandbox has no agent "{name}".')
    if there.get("source") == "builtin":
        raise SandboxItemError(f'"{there.get("display_name")}" is a built-in agent there: nothing to keep.')
    fields = _sandbox_agent_fields(client, there)
    _no_keys("agent", fields["display_name"], fields["instructions"], fields["description"], fields["when_to_use"],
             verb="kept")
    here = _host_agent(str(there["slug"]))
    if here is not None and here.get("source") == "builtin":
        raise SandboxItemError(f'"{here["display_name"]}" is a built-in agent here, which a copy can\'t replace.')
    before = _agent_fields(here) if here else None
    # What it can do, its approval level and whether it's on stay this Row-Bot's; a new one starts read only.
    held = before or {"capability": "read_only", "approval_mode": "inherit", "enabled": True}
    notes = _changed_since(sandbox_id, "agent", str(there["slug"]),
                           _compared(before, _AGENT_FIELDS) if before else None)
    if fields["approval_mode"] != held["approval_mode"]:
        notes.append(f"Not copied: its approval level in the sandbox "
                     f"({_LEVELS.get(fields['approval_mode'], fields['approval_mode'])}).")
    if fields["capability"] != held["capability"]:
        notes.append(f"Not copied: what it can do in the sandbox (it can {_CAN.get(fields['capability'], '')}). "
                     f"Here it can {_CAN.get(held['capability'], '')}.")
    fields.update(capability=held["capability"], approval_mode=held["approval_mode"], enabled=held["enabled"])
    return Keep("agent", str(fields["slug"]), before is None, _changes(_AGENT_FIELDS, before, fields), fields,
                str(here.get("revision") or "") if here else "", notes)


def _write_agent(keep: Keep) -> None:
    from row_bot import agent_profiles
    from row_bot.application.client_goal_profile_commands import _profile_payload

    here = _host_agent(keep.name)
    if (here is None) != keep.new or (here is not None and str(here.get("revision") or "") != keep.here):
        raise _changed_here()
    agent_profiles.save_agent_profile(_profile_payload(here, keep.fields))


# ── MCP servers ──────────────────────────────────────────────────────────────

# What a server is and how it starts. Its keys and sign-in, its input values, its folder, what its tools may do
# without asking, and the package this Row-Bot installed for it stay here: the sandbox adds its own, there.
_MCP_KEYS = ("transport", "command", "args", "url", "env", "headers", "connect_timeout", "tool_timeout",
             "output_limit", "requirements", "inputs", "label")


def _host_mcp(name: str) -> tuple[str, dict[str, Any]] | None:
    from row_bot.mcp_client import config

    return next(((key, cfg) for key, cfg in config.get_servers().items()
                 if _same(key, name) or _same(cfg.get("label") or "", name)), None)


def _mcp_fields(name: str, cfg: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """The server as the sandbox's import takes it, and the names of the keys it left out."""
    from row_bot.data_paths import get_row_bot_data_dir
    from row_bot.integrations import inputs

    source = cfg.get("source") if isinstance(cfg.get("source"), dict) else {}
    if source.get("kind") == "plugin":
        raise SandboxItemError(f'MCP server "{name}" comes with a plugin: it can\'t be brought on its own.')
    if cfg.get("bundle"):
        raise SandboxItemError(f'MCP server "{name}" was added from a bundle file: add it in the sandbox the same '
                               "way.")
    data = str(get_row_bot_data_dir().resolve()).casefold()
    if any(data in str(part).casefold() for part in [cfg.get("command"), *(cfg.get("args") or [])]):
        raise SandboxItemError(f'MCP server "{name}" runs from files this Row-Bot installed: add it in the sandbox '
                               "from Apps & Skills instead.")
    fields = {key: cfg[key] for key in _MCP_KEYS if cfg.get(key) not in (None, "", [], {})}
    left_out = []
    for part in ("env", "headers"):
        values = dict(fields.pop(part, None) or {})
        for key in [key for key in values if inputs.secretish(key)]:
            del values[key]
            left_out.append(key)
        if values:
            fields[part] = values
    said = [fields.get("command"), fields.get("url"), *(fields.get("args") or []),
            *(fields.get("env") or {}).values(), *(fields.get("headers") or {}).values()]
    _no_keys("MCP server", name, said, verb="brought")
    # Each value, and what follows "=" in one ("--db=postgres://…"), as the server will read it.
    parts = [str(part) for value in said if value for part in (value, str(value).partition("=")[2]) if part]
    if any(_signed_link(part) for part in parts):
        raise SandboxItemError(f'MCP server "{name}" has what looks like a key, so it wasn\'t brought. Tell the '
                               "person; don't copy it another way.")
    named = [str(value) for value in [*(fields.get("args") or []), *(fields.get("env") or {}).values()] if value]
    if any(_names_a_folder(part) for value in named for part in (value, value.partition("=")[2]) if part):
        raise SandboxItemError(f'MCP server "{name}" names folders on this computer, which a sandbox mustn\'t '
                               "reach: add it in the sandbox with folders of its own.")
    if cfg.get("auth"):
        left_out.append("its sign-in")
    return fields, left_out


def _sandbox_mcp(client: SandboxClient, name: str) -> tuple[str, str]:
    """The sandbox's MCP settings revision, and its server named so (its id, or "")."""
    page = client.get(f"/api/v1/settings/mcp/configuration?query={quote(name)}&limit=50")
    found = next((str(item["server_id"]) for item in page.get("items") or [] if _same(item.get("name", ""), name)),
                 "")
    return str(page.get("revision") or ""), found


def _bring_mcp(client: SandboxClient, sandbox_id: str, name: str) -> str:
    found = _host_mcp(name)
    if found is None:
        raise SandboxItemError(f'There\'s no MCP server "{name}" here.')
    key, cfg = found
    fields, left_out = _mcp_fields(key, cfg)
    revision, there = _sandbox_mcp(client, key)
    if not revision:
        raise SandboxItemError("Its MCP settings can't be changed right now.")
    if there:  # Its copy becomes this one, keeping its own keys and choices.
        edit = {part: value for part, value in fields.items()
                if part in {"transport", "command", "args", "url", "env", "headers", "connect_timeout",
                            "tool_timeout", "output_limit"}}
        intent = {"operation": "edit", "server_id": there, "fields": {"name": key, **edit}}
        said = f'MCP server "{key}" was there already: updated it to this Row-Bot\'s copy (turned off).'
    else:
        intent = {"operation": "import", "import_json": json.dumps({"mcpServers": {key: fields}})}
        said = f'Brought MCP server "{key}" (turned off there: the person turns it on in its Settings).'
    review = client.review("/api/v1/settings/mcp/configuration/review",
                           {"configuration_revision": revision, "intent": intent})
    client.command("/api/v1/settings/mcp/commands", "mcp.configuration.save",
                   {"configuration_revision": revision, "intent": intent, "nonce": review["nonce"]})
    if left_out:
        said += f" Not copied: {', '.join(left_out)}; the person adds them there if it needs them."
    return said


def _plugin_pointer(name: str) -> str:
    """A plugin isn't brought: adding one downloads it, which the person agrees to in the sandbox itself."""
    from row_bot.plugins import state

    try:
        package = state.get_plugin_package_state("-".join(name.casefold().split()))
    except ValueError:
        package = {}
    if not package or package.get("removed"):
        raise SandboxItemError(f'There\'s no plugin "{name}" here.')
    version = f" version {package['version']}" if package.get("version") else ""
    where = str(package.get("source_identity") or "")
    link = urlsplit(where)
    where = f" from {where}" if link.scheme == "https" and not (
        _signed_link(where) or link.username or link.query or link.fragment) else ""
    return (f'Plugin "{name}" isn\'t brought: the person adds it in the sandbox from Apps & Skills{where}'
            f"{version}.")


# ── Files ────────────────────────────────────────────────────────────────────


def _linked(path: Path) -> bool:
    return path.is_symlink() or bool(getattr(path, "is_junction", lambda: False)())


def _in_workspace(relative: str) -> tuple[Path, Path]:
    """(the workspace, what *relative* names in it), never through a link and never outside it."""
    from row_bot.approval_rules import workspace_root

    root = workspace_root()
    if not root:
        raise SandboxItemError("There's no workspace folder here to bring files from.")
    base = Path(root).resolve()
    asked = base / relative
    source = asked.resolve()
    if (source != base and base not in source.parents) or not source.exists() or any(
            _linked(part) for part in [asked, *asked.parents] if part == base or base in part.parents):
        raise SandboxItemError(f'"{relative}" isn\'t in the workspace here.')
    return base, source


_SWITCH = re.compile(r"/[A-Za-z?]{1,2}(?:[:=].*)?")  # /c, /Q, /v:on: a Windows program's switch


def _names_a_folder(part: str) -> bool:
    """A path from a drive's or the system's root (``C:/data``, a backslash then ``data``, ``/data``, ``~/data``), on
    either system; a switch like ``/c`` isn't one."""
    rooted = (Path(part).expanduser().is_absolute() or bool(PureWindowsPath(part).anchor)
              or PurePosixPath(part).is_absolute())
    return rooted and not _SWITCH.fullmatch(part)


def _bring_file(sandbox_id: str, relative: str) -> str:
    """A file or folder of the workspace, copied into the sandbox's workspace at the same place; never through a
    link, and never anything outside the workspace."""
    from row_bot import sandboxes

    base, source = _in_workspace(relative)
    inside = [item for item in source.rglob("*")] if source.is_dir() else []
    if any(_linked(item) for item in inside):
        raise SandboxItemError(f'"{relative}" has symbolic links or junctions in it, so it wasn\'t brought.')
    size = sum(item.stat().st_size for item in inside if item.is_file()) if source.is_dir() else source.stat().st_size
    if size > _FILE_BYTES:
        raise SandboxItemError(f'"{relative}" is too big to bring (over 50 MB).')
    target = sandboxes.files_folder(sandbox_id) / source.relative_to(base)
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        shutil.copytree(source, target, dirs_exist_ok=True)
    else:
        shutil.copy2(source, target)
    return f'Brought file "{source.relative_to(base).as_posix()}" into its workspace.'


# ── Both ways ────────────────────────────────────────────────────────────────

_BRING: dict[str, Callable[[SandboxClient, str, str], str]] = {
    "workflow": _bring_workflow, "skill": _bring_skill, "agent": _bring_agent, "mcp": _bring_mcp}
_KEEP: dict[str, Callable[[SandboxClient, str, str], Keep]] = {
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
            elif kind == "plugin":
                lines.append(_plugin_pointer(name))
            else:
                lines.append(signed_in(sandbox_id, lambda client, kind=kind, name=name:
                                       _BRING[kind](client, sandbox_id, name)))
        except SandboxBusy:
            lines.append(f"{ref}: it couldn't be brought. Tell the person rather than retrying.")
        except SandboxChatError as error:
            lines.append(f"{ref}: {error}")
        except Exception:
            logger.warning("A sandbox bring failed", exc_info=True)
            lines.append(f"{ref}: it couldn't be brought. Tell the person rather than retrying.")
    return lines


def keep_preview(sandbox_id: str, ref: str, signed_in: Callable[[str, Callable[[SandboxClient], Any]], Any]) -> Keep:
    kind, name = parse(ref)
    if kind not in KEPT_KINDS:
        raise SandboxItemError("Files come out with the workspace file tools' copy, not keep.")
    keep = signed_in(sandbox_id, lambda client: _KEEP[kind](client, sandbox_id, name))
    shown = sum(len(change.before) + len(change.after) for change in keep.changes)
    if len(keep.changes) > CHANGE_ROWS or shown > CHANGE_CHARACTERS:
        raise SandboxItemError("Its changes are too big to show on one card, so nothing was kept: tell the person; "
                               "they can make the change in smaller steps in the sandbox and keep after each.")
    return keep


def write(keep: Keep) -> None:
    """The item here, exactly as its card showed it; refused if it changed here since."""
    _WRITE[keep.kind](keep)


def _changed_here() -> SandboxItemError:
    return SandboxItemError("It changed in this Row-Bot meanwhile, so nothing was kept: keep again to see what "
                            "would change now.")


def _words(value: Any) -> str:
    """A field's value as its card says it, on one line."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, dict):
        value = "; ".join(f"{key}: {', '.join(map(str, items))}" for key, items in value.items() if items)
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(item).strip() for item in value if str(item).strip())
    return " ".join(str(value or "").split())


def _lines(label: str, before: list[str], after: list[str]) -> list[Change]:
    """Steps or lines that changed, one row each: changed, added or removed (unchanged ones aren't listed)."""
    step = label == "Step"
    rows = []
    for operation, old_start, old_end, new_start, new_end in difflib.SequenceMatcher(
            None, before, after, autojunk=False).get_opcodes():
        if operation == "equal":
            continue
        paired = min(old_end - old_start, new_end - new_start)
        for offset in range(paired):
            number = new_start + offset + 1
            rows.append(Change(f"Step {number}" if step else f"{label}, line {number}",
                               before[old_start + offset], after[new_start + offset]))
        for index in range(new_start + paired, new_end):
            rows.append(Change(f"Added step {index + 1}" if step else f"Added to {label.lower()}, line {index + 1}",
                               "", after[index]))
        for index in range(old_start + paired, old_end):
            rows.append(Change(f"Removed step {index + 1}" if step
                               else f"Removed from {label.lower()}, line {index + 1}", before[index], ""))
    return [row for row in rows if row.before.strip() or row.after.strip()]


def _changes(labels: tuple[tuple[str, str], ...], before: dict[str, Any] | None,
             after: dict[str, Any]) -> list[Change]:
    """Each field that differs, in full: steps and multi-line text a line at a time; a new item lists what it has."""
    changes: list[Change] = []
    for key, label in labels:
        old = before.get(key) if before else None
        new = after.get(key)
        if before is not None and old == new:
            continue
        if before is None and new in (None, "", [], {}, False):
            continue
        if key == "prompts" or (isinstance(new, str) and isinstance(old or "", str) and "\n" in f"{old or ''}{new}"):
            split = (lambda value: list(value or [])) if key == "prompts" else \
                (lambda value: str(value or "").splitlines())
            changes.extend(_lines(label, split(old), split(new)))
            continue
        changes.append(Change(label, _words(old) if before is not None else "", _words(new)))
    return changes


@dataclass(frozen=True)
class Offered:
    """One item a picker offers: its ref for ``bring`` or ``keep_preview``, and its name as a list shows it."""

    ref: str
    kind: str
    name: str


def _by_kind(found: list[Offered]) -> list[Offered]:
    order = {kind: index for index, kind in enumerate(KINDS)}
    return sorted(found, key=lambda item: (order[item.kind], item.name.casefold()))


def offered_here() -> list[Offered]:
    """This Row-Bot's own workflows, skills, agents and MCP servers that Bring in offers (X2); never the skills and
    agents every Row-Bot has."""
    from row_bot import agent_profiles, skills, tasks
    from row_bot.mcp_client import config

    skills.load_skills()
    found = [Offered(f"workflow:{task['name']}", "workflow", str(task["name"]))
             for task in tasks.list_tasks() if task.get("name")]
    found += [Offered(f"skill:{skill.name}", "skill", skill.display_name or skill.name)
              for skill in skills.get_all_skills() if skill.source == "user"]
    found += [Offered(f"agent:{profile['slug']}", "agent", str(profile.get("display_name") or profile["slug"]))
              for profile in agent_profiles.list_agent_profiles(enabled_only=False)
              if profile.get("slug") and profile.get("source") != "builtin"]
    found += [Offered(f"mcp:{key}", "mcp", str(cfg.get("label") or key)) for key, cfg in config.get_servers().items()]
    return _by_kind(found)


def _pages(client: SandboxClient, path: str, pages: int = 4) -> list[dict[str, Any]]:
    """Every item of one of the sandbox's lists, a page (50) at a time, up to *pages* pages."""
    items: list[dict[str, Any]] = []
    cursor = ""
    for _page in range(pages):
        page = client.get(path + (f"&cursor={quote(cursor)}" if cursor else ""))
        items += [item for item in page.get("items") or [] if isinstance(item, dict)]
        cursor = str(page.get("next_cursor") or "")
        if not cursor:
            break
    return items


def offered_there(client: SandboxClient) -> list[Offered]:
    """The running sandbox's own workflows, skills and agents that "Use in my Row-Bot" offers (X2)."""
    found = [Offered(f"workflow:{item['name']}", "workflow", str(item["name"]))
             for item in _pages(client, "/api/v1/tasks?limit=50") if item.get("name")]
    found += [Offered(f"skill:{item['id']}", "skill", str(item.get("display_name") or item["id"]))
              for item in _pages(client, "/api/v1/settings/skills?source=user&limit=50") if item.get("id")]
    found += [Offered(f"agent:{item['slug']}", "agent", str(item.get("display_name") or item["slug"]))
              for item in _pages(client, "/api/v1/settings/profiles?limit=50")
              if item.get("slug") and item.get("source") != "builtin"]
    return _by_kind(found)
