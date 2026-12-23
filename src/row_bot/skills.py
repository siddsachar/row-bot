"""Skills engine — load, cache, and build prompt text for user-configured skills.

Skills are SKILL.md files with YAML frontmatter that teach the agent
step-by-step workflows using existing tools.  They are injected into the
system prompt via the pre-model hook and carry zero runtime cost beyond
the additional tokens.

Storage layout
--------------
Bundled (read-only):  <app_root>/bundled_skills/<name>/SKILL.md
User (read-write):    ~/.row-bot/skills/<name>/SKILL.md

User skills with the same ``name`` override bundled skills.
"""

import json
import logging
import os
import pathlib
import re
import hashlib
import copy
import itertools
import threading
from functools import wraps
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Optional

import yaml

from row_bot.data_paths import get_row_bot_data_dir
from row_bot.runtime_paths import bundled_skills_dir, tool_guides_dir

logger = logging.getLogger(__name__)

_skills_lock = threading.RLock()


def _serialized(function):
    @wraps(function)
    def call(*args, **kwargs):
        with _skills_lock:
            return function(*args, **kwargs)
    return call

# ── Paths ────────────────────────────────────────────────────────────────────

DATA_DIR = get_row_bot_data_dir(create=False)

USER_SKILLS_DIR = DATA_DIR / "skills"

BUNDLED_SKILLS_DIR = bundled_skills_dir()
TOOL_GUIDES_DIR = tool_guides_dir()

CONFIG_PATH = DATA_DIR / "skills_config.json"
BUNDLED_MANUAL_DEFAULTS_CONFIG_KEY = "bundled_manual_defaults_v2_applied"
SKILL_PINS_CONFIG_KEY = "skill_pins_v1_applied"
# 5.3.4: nothing is pinned by default. "Check-ins" (proactive_agent, pinned since 5.0) made Row-Bot stop to
# check in, ask scoping questions and re-confirm sends, against "end only when done" and the person's
# approval level; it was unpinned once everywhere it was pinned and stays available to pin.
CHECK_INS_UNPINNED_CONFIG_KEY = "check_ins_unpinned_v1"
CHECK_INS_SKILL_NAME = "proactive_agent"

# ── Data Model ───────────────────────────────────────────────────────────────


@dataclass
class Skill:
    """Parsed representation of a single SKILL.md file."""

    name: str  # unique identifier (snake_case)
    display_name: str  # shown in UI
    icon: str  # emoji
    description: str  # one-line
    instructions: str  # body text injected into prompt
    tools: list[str] = field(default_factory=list)
    version: str = "1.0"
    tags: list[str] = field(default_factory=list)
    activation: dict[str, list[str]] = field(default_factory=dict)
    author: str = "User"
    enabled_by_default: bool = False
    source: str = "user"  # "bundled" or "user"
    path: Optional[pathlib.Path] = None  # folder containing SKILL.md
    # Linked to tools but marked ``enabled_by_default: false``: a workflow loaded with skill_load
    # while its tools are bound, never injected into every prompt as a tool guide (F34).
    on_demand: bool = False
    # A tool guide whose rules must be read before its tools act (``inline: true``, such as never
    # typing a password): sent in full where every other guide is a line of the index.
    inline: bool = False


# ── Parser ───────────────────────────────────────────────────────────────────

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _parse_skill_md(filepath: pathlib.Path, source: str = "user") -> Optional[Skill]:
    """Parse a SKILL.md file into a Skill dataclass.  Returns None on error."""
    try:
        text = filepath.read_text(encoding="utf-8-sig")
    except OSError:
        logger.warning("Cannot read skill file %s", filepath, exc_info=True)
        return None

    return _parse_skill_text(text, filepath, source)


def _parse_skill_text(text: str, filepath: pathlib.Path, source: str = "user") -> Optional[Skill]:
    """Parse already captured bytes with the canonical Skill semantics."""

    match = _FRONTMATTER_RE.match(text)
    if not match:
        logger.warning("No YAML frontmatter found in %s", filepath)
        return None

    try:
        meta = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        logger.warning("Invalid YAML frontmatter in %s", filepath, exc_info=True)
        return None

    if not isinstance(meta, dict):
        logger.warning("Frontmatter is not a mapping in %s", filepath)
        return None

    name = meta.get("name")
    if not name:
        logger.warning("Skill missing 'name' in %s", filepath)
        return None

    instructions = text[match.end():].strip()
    if not instructions:
        logger.warning("Skill '%s' has empty instructions body in %s", name, filepath)
        return None

    # Parse tools — accept YAML list or comma-separated string
    raw_tools = meta.get("tools", [])
    if isinstance(raw_tools, str):
        raw_tools = [t.strip() for t in raw_tools.split(",") if t.strip()]

    # Parse tags — accept YAML list or comma-separated string
    raw_tags = meta.get("tags", [])
    if isinstance(raw_tags, str):
        raw_tags = [t.strip() for t in raw_tags.split(",") if t.strip()]

    raw_activation = _normalize_activation_metadata(meta.get("activation", {}))

    explicit_enabled_default = "enabled_by_default" in meta
    enabled_by_default = (
        bool(meta.get("enabled_by_default"))
        if explicit_enabled_default
        else source == "bundled" and not raw_tools
    )

    return Skill(
        name=str(name),
        display_name=str(meta.get("display_name", name.replace("_", " ").title())),
        icon=str(meta.get("icon", "✨")),
        description=str(meta.get("description", "")),
        instructions=instructions,
        tools=raw_tools,
        version=str(meta.get("version", "1.0")),
        tags=raw_tags,
        activation=raw_activation,
        author=str(meta.get("author", "Row-Bot" if source == "bundled" else "User")),
        enabled_by_default=enabled_by_default,
        source=source,
        path=filepath.parent,
        on_demand=bool(raw_tools) and explicit_enabled_default and not enabled_by_default,
        inline=bool(meta.get("inline")),
    )


# Where a folder keeps its own skills, in the open Agent Skills layout (``<folder>/<name>/SKILL.md``) (F4).
WORKSPACE_SKILL_FOLDERS = ("skills", ".agents/skills", ".claude/skills")
_WORKSPACE_SKILLS_SHOWN = 20
_WORKSPACE_SKILL_BYTES = 256 * 1024


def workspace_skills(root: pathlib.Path) -> list[tuple[str, str, str, str]]:
    """The skills *root* keeps in ``WORKSPACE_SKILL_FOLDERS``: each one's name, description, SKILL.md path
    relative to *root* and its text after the frontmatter, at most ``_WORKSPACE_SKILLS_SHOWN``. A linked,
    oversized or unreadable file, or one without a name in its frontmatter, is left out."""
    found: list[tuple[str, str, str, str]] = []
    for folder in WORKSPACE_SKILL_FOLDERS:
        base = root / folder
        if not base.is_dir() or base.is_symlink():
            continue
        for path in sorted(base.glob("*/SKILL.md")):
            try:
                if path.is_symlink() or not path.is_file() or path.stat().st_size > _WORKSPACE_SKILL_BYTES:
                    continue
                text = path.read_text(encoding="utf-8-sig")
                match = _FRONTMATTER_RE.match(text)
                meta = yaml.safe_load(match.group(1)) if match else None
            except (OSError, UnicodeDecodeError, yaml.YAMLError):
                continue
            if not isinstance(meta, dict) or not meta.get("name"):
                continue
            description = " ".join(str(meta.get("description") or "").split())
            found.append((str(meta["name"]), description, path.relative_to(root).as_posix(),
                          text[match.end():].strip()))
            if len(found) >= _WORKSPACE_SKILLS_SHOWN:
                return found
    return found


def _string_list(value, *, limit: int) -> list[str]:
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list):
        items = value
    else:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
        if len(result) >= limit:
            break
    return result


def _normalize_activation_metadata(value) -> dict[str, list[str]]:
    """Return bounded local-only activation metadata for suggestions."""
    if not isinstance(value, dict):
        return {}
    normalized: dict[str, list[str]] = {}
    limits = {
        "phrases": 8,
        "keywords": 12,
        "negative_phrases": 5,
        "examples": 3,
    }
    for key, limit in limits.items():
        items = _string_list(value.get(key), limit=limit)
        if items:
            normalized[key] = items
    return normalized


# ── Config (enable/disable state) ───────────────────────────────────────────

_enabled: dict[str, bool] = {}  # name → enabled
_pinned: list[str] = []  # ordered manual skill names pinned for new work


def _load_config() -> dict:
    """Load persisted skills config from disk."""
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            logger.warning(
                "Failed to load skills config from %s", CONFIG_PATH, exc_info=True
            )
            return {}
    return {}


@_serialized
def _save_config(metadata: dict | None = None):
    """Persist the current enabled state to disk."""
    data = _load_config()
    data["skills"] = _enabled
    data["pinned"] = _pinned
    if metadata:
        data.update(metadata)
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


# ── In-Memory Cache ─────────────────────────────────────────────────────────

_skills_cache: dict[str, Skill] = {}  # name → Skill
# The user skills folder as last loaded: each SKILL.md's folder, change time and size (#630).
_user_skills_seen: tuple[tuple[str, int, int], ...] | None = None


def _discover_skills() -> dict[str, Skill]:
    """Scan bundled + tool-guide + user skill folders.  User skills override bundled."""
    found: dict[str, Skill] = {}

    # 1. Bundled skills (lowest precedence)
    for base_dir in (BUNDLED_SKILLS_DIR, TOOL_GUIDES_DIR):
        if base_dir.is_dir():
            for child in sorted(base_dir.iterdir()):
                md = child / "SKILL.md" if child.is_dir() else None
                if md and md.exists():
                    skill = _parse_skill_md(md, source="bundled")
                    if skill:
                        found[skill.name] = skill

    # 2. User skills (highest precedence — override bundled by name)
    if USER_SKILLS_DIR.is_dir():
        for child in sorted(USER_SKILLS_DIR.iterdir()):
            md = child / "SKILL.md" if child.is_dir() else None
            if md and md.exists():
                skill = _parse_skill_md(md, source="user")
                if skill:
                    found[skill.name] = skill

    return found


def _is_bundled_manual_skill(skill: Skill) -> bool:
    """Return true for bundled runtime skills, excluding tool guides and user overrides."""

    if skill.source != "bundled" or is_tool_guide(skill) or not skill.path:
        return False
    try:
        skill.path.resolve().relative_to(BUNDLED_SKILLS_DIR.resolve())
        return True
    except ValueError:
        return False


def _ordered_unique(names: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for raw in names:
        name = str(raw or "").strip()
        if name and name not in seen:
            seen.add(name)
            result.append(name)
    return result


def _user_skills_state() -> tuple[tuple[str, int, int], ...]:
    """What the user skills folder holds now: one directory listing and a stat per skill."""
    found = []
    try:
        children = list(USER_SKILLS_DIR.iterdir())
    except OSError:
        return ()
    for child in children:
        try:
            info = (child / "SKILL.md").stat()
        except OSError:
            continue
        found.append((child.name, info.st_mtime_ns, info.st_size))
    return tuple(sorted(found))


@_serialized
def load_skills():
    """Discover all skills, apply persisted enable/disable state, populate cache."""
    global _skills_cache, _enabled, _pinned, _user_skills_seen

    from row_bot.docs_capture import is_docs_real_data_capture

    if not is_docs_real_data_capture():
        USER_SKILLS_DIR.mkdir(parents=True, exist_ok=True)

    _user_skills_seen = _user_skills_state()  # Before the scan: a change during it is seen next time.
    _skills_cache = _discover_skills()

    config = _load_config()
    saved = config.get("skills", {})
    if not isinstance(saved, dict):
        saved = {}
    saved_pinned = config.get("pinned", [])
    if not isinstance(saved_pinned, list):
        saved_pinned = []
    migrate_bundled_manual_defaults = not bool(config.get(BUNDLED_MANUAL_DEFAULTS_CONFIG_KEY))
    unpin_check_ins = not bool(config.get(CHECK_INS_UNPINNED_CONFIG_KEY))

    # Merge saved state with discovered skills
    new_enabled: dict[str, bool] = {}
    for name, skill in _skills_cache.items():
        if is_tool_guide(skill):
            new_enabled[name] = False
        elif migrate_bundled_manual_defaults and _is_bundled_manual_skill(skill):
            new_enabled[name] = True
        elif name in saved:
            new_enabled[name] = bool(saved[name])
        else:
            new_enabled[name] = skill.enabled_by_default

    _enabled = new_enabled
    manual_names = {
        name for name, skill in _skills_cache.items()
        if not is_tool_guide(skill)
    }
    new_pinned = [
        name for name in _ordered_unique(saved_pinned)
        if name in manual_names and not (unpin_check_ins and name == CHECK_INS_SKILL_NAME)
    ]
    if unpin_check_ins and not is_docs_real_data_capture():
        from row_bot.skills_activation import retire_default_seeded_skill

        retire_default_seeded_skill(CHECK_INS_SKILL_NAME)

    for name in new_pinned:
        _enabled[name] = True

    _pinned = [
        name for name in _ordered_unique(new_pinned)
        if name in manual_names and _enabled.get(name, False)
    ]

    if not is_docs_real_data_capture():
        _save_config({
            BUNDLED_MANUAL_DEFAULTS_CONFIG_KEY: True,
            SKILL_PINS_CONFIG_KEY: True,
            CHECK_INS_UNPINNED_CONFIG_KEY: True,
        })

    manual_count = sum(1 for skill in _skills_cache.values() if not skill.tools)
    manual_enabled = sum(
        1 for name, skill in _skills_cache.items()
        if not skill.tools and _enabled.get(name, False)
    )
    tool_guide_count = sum(1 for skill in _skills_cache.values() if skill.tools)
    active_tool_guides = sum(
        1 for skill in _skills_cache.values()
        if skill.tools and _is_tool_guide_active(skill)
    )

    logger.info(
        "Loaded %d skills (%d manual, %d manual enabled, %d tool guides, %d active tool guides)",
        len(_skills_cache),
        manual_count,
        manual_enabled,
        tool_guide_count,
        active_tool_guides,
    )


# ── Public API ───────────────────────────────────────────────────────────────


def get_all_skills() -> list[Skill]:
    """Return all discovered skills sorted by display_name."""
    return sorted(_skills_cache.values(), key=lambda s: s.display_name)


def skills_loaded() -> bool:
    """Return whether the in-memory skill cache has been populated."""
    return bool(_skills_cache)


def get_skill(name: str) -> Optional[Skill]:
    """Return a skill by name, or None."""
    return _skills_cache.get(name)


def is_tool_guide(skill: Skill) -> bool:
    """True if the skill is a tool guide (has non-empty tools list)."""
    return bool(skill.tools)


def _is_tool_guide_active(skill: Skill, active_tool_names: Iterable[str] | None = None) -> bool:
    """True if a tool guide's linked tools are enabled in the tool registry."""
    if not skill.tools:
        return False
    if active_tool_names is not None:
        active = set(active_tool_names)
        return any(t in active for t in skill.tools)
    try:
        from row_bot.tools import registry
        return any(registry.is_enabled(t) for t in skill.tools)
    except Exception:
        return False


def is_enabled(name: str) -> bool:
    """Check if a skill is enabled."""
    return _enabled.get(name, False)


def _require_activation_allowed(name: str) -> None:
    from row_bot.skills_hub.provenance import get_record

    record = get_record(name)
    if record is not None and record.metadata.get("source_blocked"):
        raise ValueError("skill_unavailable")


@_serialized
def set_enabled(name: str, value: bool):
    """Enable or disable a skill and persist."""
    global _pinned
    if value:
        _require_activation_allowed(name)
    _enabled[name] = value
    if not value:
        _pinned = [pinned_name for pinned_name in _pinned if pinned_name != name]
    _save_config()
    logger.info("Skill '%s' %s", name, "enabled" if value else "disabled")


def is_pinned(name: str) -> bool:
    """Return whether a manual skill is pinned for new chats and tasks."""
    _ensure_skills_loaded()
    return str(name or "") in _pinned


@_serialized
def set_pinned(name: str, value: bool) -> None:
    """Pin or unpin a manual skill for new chats and tasks.

    Pinning a skill also makes it available. Tool guides cannot be pinned.
    """
    global _pinned
    _ensure_skills_loaded()
    skill_name = str(name or "").strip()
    skill = _skills_cache.get(skill_name)
    if not skill:
        raise ValueError(f"Skill not found: {skill_name}")
    if is_tool_guide(skill):
        raise ValueError(f"Tool guides cannot be pinned: {skill_name}")
    if value:
        _require_activation_allowed(skill_name)
        _enabled[skill_name] = True
        _pinned = _ordered_unique([*_pinned, skill_name])
    else:
        _pinned = [pinned_name for pinned_name in _pinned if pinned_name != skill_name]
    _save_config()
    logger.info("Skill '%s' %s", skill_name, "pinned" if value else "unpinned")


def get_pinned_skill_names() -> list[str]:
    """Return enabled manual skill names pinned for new chats and tasks."""
    _ensure_skills_loaded()
    return [
        name for name in _pinned
        if name in _skills_cache
        and not is_tool_guide(_skills_cache[name])
        and _enabled.get(name, False)
    ]


def _append_default_skill(names: list[str], skill_name: str) -> None:
    skill = _skills_cache.get(skill_name)
    if (
        skill
        and not is_tool_guide(skill)
        and _enabled.get(skill.name, False)
        and skill.name not in names
    ):
        names.append(skill.name)


def get_default_active_skill_names(surface: str = "chat") -> list[str]:
    """Return the manual skill snapshot to use for newly-created work."""
    _ensure_skills_loaded()
    surface_name = str(surface or "chat").strip().lower()
    names = get_pinned_skill_names()
    if surface_name == "designer":
        _append_default_skill(names, "design_creator")
    return names


def get_enabled_skills() -> list[Skill]:
    """Return manually-enabled skills + auto-activated tool guides."""
    result = []
    for s in get_all_skills():
        if is_tool_guide(s):
            if _is_tool_guide_active(s):
                result.append(s)
        else:
            if _enabled.get(s.name, False):
                result.append(s)
    return result


def get_manual_skills() -> list[Skill]:
    """Return only non-tool-guide skills (for the UI Skills tab)."""
    return [s for s in get_all_skills() if not is_tool_guide(s)]


def _ensure_skills_loaded():
    """Populate the in-memory cache on first read, and again when the user skills folder changed outside
    Row-Bot (a skill dropped in by an admin tool or a sync, #630): no restart needed."""
    if not _skills_cache or _user_skills_state() != _user_skills_seen:
        load_skills()


def get_manual_skill_statuses() -> list[tuple[Skill, bool]]:
    """Return non-tool-guide skills with their persisted enabled state."""
    _ensure_skills_loaded()
    return [(skill, _enabled.get(skill.name, False)) for skill in get_manual_skills()]


def get_enabled_manual_skills() -> list[Skill]:
    """Return only enabled non-tool-guide skills."""
    return [skill for skill, enabled in get_manual_skill_statuses() if enabled]


def get_enabled_manual_skills_snapshot() -> list[Skill]:
    """Return enabled manual skills from the current cache without discovery."""
    return [
        skill
        for skill in get_manual_skills()
        if _enabled.get(skill.name, False)
    ]


def get_skills_prompt(
    skill_names: Optional[list[str]] = None,
    *,
    active_tool_names: Iterable[str] | None = None,
    extra_skill_names: Iterable[str] | None = None,
) -> str:
    """Build the skills SystemMessage text for injection.

    Parameters
    ----------
    skill_names
        Specific skill names to include.  ``None`` means all globally-enabled
        skills.  An empty list means no skills.

    Returns an empty string when there are no skills to inject.
    """
    # Tool guides are ALWAYS injected based on which tools are enabled —
    # they cannot be toggled off via skill overrides. A tool-linked skill that is off by
    # default is a workflow loaded on request instead (see get_on_demand_tool_skills).
    guides = active_tool_guides(active_tool_names)

    if skill_names is not None:
        manual = [_skills_cache[n] for n in skill_names
                  if n in _skills_cache and not is_tool_guide(_skills_cache[n])]
    else:
        manual = [s for s in get_enabled_skills() if not is_tool_guide(s)]

    if extra_skill_names:
        existing = {skill.name for skill in manual}
        for name in extra_skill_names:
            skill = _skills_cache.get(name)
            if skill and not is_tool_guide(skill) and skill.name not in existing:
                manual.append(skill)
                existing.add(skill.name)

    if not guides and not manual:
        return ""

    parts: list[str] = []

    # Tool guides are injected as plain tool guidance (no "Skills" header)
    if guides:
        for skill in guides:
            parts.append(f"{skill.instructions}\n")

    # Manual skills get the existing Skills header
    if manual:
        parts.append(
            "## Skills\n\n"
            "The following skills are user-configured workflows. When a user's "
            "request closely matches a skill's trigger, follow the skill's "
            "step-by-step instructions. For all other requests, use your standard "
            "judgment and the guidelines above.\n"
        )
        for skill in manual:
            parts.append(f"\n### {skill.icon} {skill.display_name}\n{skill.instructions}\n")

    return "\n".join(parts)


def active_tool_guides(active_tool_names: Iterable[str] | None = None) -> list[Skill]:
    """The tool guides injected for these tools (never the on-demand tool skills)."""
    return [
        s for s in get_all_skills()
        if is_tool_guide(s) and not s.on_demand and _is_tool_guide_active(s, active_tool_names)
    ]


def get_on_demand_tool_skills(active_tool_names: Iterable[str]) -> list[Skill]:
    """Tool-linked skills that are off by default, for tools that are bound: loaded with skill_load."""
    active = set(active_tool_names or ())
    return [s for s in get_all_skills() if s.on_demand and any(t in active for t in s.tools)]


def get_tool_guide_index(
    active_tool_names: Iterable[str] | None = None,
    *,
    loadable: bool = False,
    skip_inline: bool = False,
) -> str:
    """One line per tool guide for these tools, read in full with skill_load (WP A5, A6).

    *loadable*: the guides can be read in full with skill_load, so the header says so.
    *skip_inline*: leave out the guides sent in full (``inline``).
    """
    guides = [s for s in active_tool_guides(active_tool_names) if not (skip_inline and s.inline)]
    if not guides:
        return ""
    header = "TOOL GUIDES (index): each guide explains how to use its tools well."
    if loadable:
        header += " Before relying on a tool you have not used yet, read its guide with skill_load(name)."
    lines = [header]
    for skill in guides:
        description = " ".join(str(skill.description or "").split())[:160]
        lines.append(f"- {skill.name} ({', '.join(skill.tools)}): {description}" if description
                     else f"- {skill.name} ({', '.join(skill.tools)})")
    return "\n".join(lines)


def get_tool_guides_prompt(active_tool_names: Iterable[str] | None = None, *, loadable: bool = True) -> str:
    """The tool guides of a conversation: the ``inline`` guides in full, the rest as an index (WP A6).

    Full guides went with every call (about 9K tokens on a large window); a guide is now read with
    skill_load before its tools are relied on, as on a small window.
    """
    guides = active_tool_guides(active_tool_names)
    parts = [f"{skill.instructions}\n" for skill in guides if skill.inline]
    index = get_tool_guide_index(active_tool_names, loadable=loadable, skip_inline=True)
    if index:
        parts.append(index)
    return "\n".join(parts)


def estimate_tokens(skill_names: Optional[list[str]] = None) -> int:
    """Rough token estimate for the skills prompt (~4 chars per token)."""
    text = get_skills_prompt(skill_names)
    return len(text) // 4 if text else 0


def estimate_text_tokens(text: str) -> int:
    """Rough token estimate for arbitrary skill text (~4 chars per token)."""
    return len(text or "") // 4


# ── Skill CRUD ───────────────────────────────────────────────────────────────


def _yaml_scalar(value: object) -> object:
    """Return *value* as YAML that reads back unchanged.

    Plain strings stay plain. Anything YAML would read differently
    ("[draft] name", "#tag", "a #b", "yes", "null", "{x}", a colon, a
    newline, surrounding spaces) is written double-quoted; JSON string
    escapes are valid inside YAML double quotes.
    """
    if not isinstance(value, str):
        return value
    try:
        if yaml.safe_load(f"k: {value}") == {"k": value}:
            return value
    except yaml.YAMLError:
        pass
    return json.dumps(value, ensure_ascii=False)


def _build_ordered_frontmatter(meta: dict) -> str:
    """Serialize skill metadata as YAML with canonical field order."""
    _FIELD_ORDER = [
        "name", "display_name", "icon", "description",
        "enabled_by_default", "version", "tools", "tags", "activation", "author",
    ]
    lines: list[str] = []
    for key in _FIELD_ORDER:
        if key not in meta:
            continue
        val = meta[key]
        if isinstance(val, list):
            lines.append(f"{key}:")
            for item in val:
                lines.append(f"  - {_yaml_scalar(item)}")
        elif isinstance(val, dict):
            lines.append(f"{key}:")
            for subkey, subval in val.items():
                if isinstance(subval, list):
                    lines.append(f"  {subkey}:")
                    for item in subval:
                        lines.append(f"    - {_yaml_scalar(item)}")
                else:
                    lines.append(f"  {subkey}: {_yaml_scalar(subval)}")
        elif isinstance(val, bool):
            lines.append(f"{key}: {'true' if val else 'false'}")
        else:
            lines.append(f"{key}: {_yaml_scalar(val)}")
    # Include any extra keys not in _FIELD_ORDER
    for key in meta:
        if key not in _FIELD_ORDER:
            val = meta[key]
            lines.append(f"{key}: {_yaml_scalar(val)}")
    return "\n".join(lines) + "\n"


@_serialized
def create_skill(
    name: str,
    display_name: str,
    icon: str,
    description: str,
    instructions: str,
    tools: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
    activation: Optional[dict[str, list[str]]] = None,
    enabled: bool = True,
    version: str = "1.0",
    allow_tool_guide: bool = False,
    allow_override_existing_bundled: bool = False,
) -> Skill:
    """Create a new user skill on disk and register it in the cache."""
    skill_dir = USER_SKILLS_DIR / name.replace(" ", "-").lower()
    md_path = skill_dir / "SKILL.md"

    existing = get_skill(name)
    if existing is not None:
        if not (
            allow_override_existing_bundled
            and existing.source == "bundled"
            and not is_tool_guide(existing)
        ):
            raise ValueError(f"Skill already exists: {name}")
    if md_path.exists():
        raise ValueError(f"Skill directory already contains SKILL.md: {skill_dir.name}")

    skill_dir.mkdir(parents=True, exist_ok=True)

    # Build SKILL.md content
    meta = {
        "name": name,
        "display_name": display_name,
        "icon": icon,
        "description": description,
        "version": version,
        "author": "User",
        "enabled_by_default": enabled,
    }
    if tools and allow_tool_guide:
        meta["tools"] = tools
    elif tools:
        logger.info("Ignoring tools metadata for manual skill '%s'", name)
    if tags:
        meta["tags"] = tags
    normalized_activation = _normalize_activation_metadata(activation or {})
    if normalized_activation:
        meta["activation"] = normalized_activation

    frontmatter = _build_ordered_frontmatter(meta)
    content = f"---\n{frontmatter}---\n\n{instructions}\n"

    md_path.write_text(content, encoding="utf-8")

    # Re-parse to get a clean Skill object
    skill = _parse_skill_md(md_path, source="user")
    if skill:
        _skills_cache[skill.name] = skill
        _enabled[skill.name] = enabled
        _save_config()
        logger.info("Created skill '%s' at %s", name, skill_dir)

    return skill


@_serialized
def update_skill(
    name: str,
    display_name: Optional[str] = None,
    icon: Optional[str] = None,
    description: Optional[str] = None,
    instructions: Optional[str] = None,
    tools: Optional[list[str]] = None,
    tags: Optional[list[str]] = None,
    activation: Optional[dict[str, list[str]]] = None,
    allow_tool_guide: bool = False,
) -> Optional[Skill]:
    """Update an existing user skill.  Returns the updated Skill or None."""
    skill = _skills_cache.get(name)
    if not skill or not skill.path:
        logger.warning("Cannot update skill '%s': not found", name)
        return None

    # Build updated metadata
    meta = {
        "name": skill.name,
        "display_name": display_name if display_name is not None else skill.display_name,
        "icon": icon if icon is not None else skill.icon,
        "description": description if description is not None else skill.description,
        "version": skill.version,
        "author": skill.author,
        "enabled_by_default": skill.enabled_by_default,
    }
    is_internal_tool_guide = bool(
        skill.path and TOOL_GUIDES_DIR in skill.path.resolve().parents
    )
    new_tools = tools if tools is not None else skill.tools
    if not (allow_tool_guide or is_internal_tool_guide):
        if new_tools:
            logger.info("Dropping tools metadata while updating manual skill '%s'", name)
        new_tools = []
    if new_tools:
        meta["tools"] = new_tools
    new_tags = tags if tags is not None else skill.tags
    if new_tags:
        meta["tags"] = new_tags
    new_activation = (
        _normalize_activation_metadata(activation)
        if activation is not None
        else dict(skill.activation)
    )
    if new_activation:
        meta["activation"] = new_activation

    new_instructions = instructions if instructions is not None else skill.instructions

    frontmatter = _build_ordered_frontmatter(meta)
    content = f"---\n{frontmatter}---\n\n{new_instructions}\n"

    md_path = skill.path / "SKILL.md"
    md_path.write_text(content, encoding="utf-8")

    # Re-parse to refresh cache
    updated = _parse_skill_md(md_path, source=skill.source)
    if updated:
        _skills_cache[updated.name] = updated
        logger.info("Updated skill '%s'", name)
    return updated


def _client_file(path: pathlib.Path, *, maximum: int = 65536):
    from row_bot.file_ownership import guard_directory, directory_identity
    from row_bot.file_publication import read_bytes
    if not path.parent.exists():
        return None, 'missing', '', 0, ''
    with guard_directory(path.parent.absolute(), directory_identity(path.parent, parent=True)) as directory:
        # Bundled skills in a downloaded Mac app carry com.apple.quarantine (B380).
        return read_bytes(directory, path.parent, path.name, max_bytes=maximum,
                          unavailable_code='skill_unavailable', unknown_metadata_ok=True)


_client_snapshot_cache: tuple[tuple, dict] | None = None


def _stat_identity(path: pathlib.Path) -> tuple:
    try:
        value = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:
        return (str(path), None)
    return (str(path), value.st_mode, value.st_dev, value.st_ino, value.st_nlink, value.st_size,
            value.st_mtime_ns, value.st_ctime_ns, getattr(value, 'st_file_attributes', 0))


def _client_library_fingerprint() -> tuple:
    """Cheap lstat identity of the config, each library root, entry and SKILL.md."""
    parts = [_stat_identity(CONFIG_PATH)]
    for base in (BUNDLED_SKILLS_DIR, TOOL_GUIDES_DIR, USER_SKILLS_DIR):
        parts.append(_stat_identity(base))
        if not base.exists():
            continue
        with os.scandir(base) as stream:
            names = sorted(entry.name for entry in itertools.islice(stream, 4097))
        for name in names:
            parts.append(_stat_identity(base / name))
            parts.append(_stat_identity(base / name / 'SKILL.md'))
    return tuple(parts)


@_serialized
def read_client_skills() -> dict:
    """Bounded passive snapshot of the canonical library/config; no migrations."""
    global _client_snapshot_cache
    fingerprint = _client_library_fingerprint()
    if _client_snapshot_cache is not None and _client_snapshot_cache[0] == fingerprint:
        return copy.deepcopy(_client_snapshot_cache[1])
    result = _read_client_skills_uncached()
    if _client_library_fingerprint() == fingerprint:
        _client_snapshot_cache = (fingerprint, copy.deepcopy(result))
    return result


def _read_client_skills_uncached() -> dict:
    config_file = _client_file(CONFIG_PATH, maximum=1024 * 1024)
    config = json.loads(config_file[0]) if config_file[0] is not None else {}
    if (not isinstance(config, dict) or not isinstance(config.get('skills', {}), dict)
            or not isinstance(config.get('pinned', []), list)
            or any(type(value) is not bool for value in config.get('skills', {}).values())
            or any(not isinstance(value, str) for value in config.get('pinned', []))):
        raise ValueError('skill_configuration_unavailable')
    found, proofs, total = {}, [], 0
    for base, source in ((BUNDLED_SKILLS_DIR, 'bundled'), (TOOL_GUIDES_DIR, 'bundled'), (USER_SKILLS_DIR, 'user')):
        if not base.exists():
            continue
        from row_bot.file_ownership import guard_directory, directory_identity
        with guard_directory(base.absolute(), directory_identity(base, parent=True)) as directory:
            with os.scandir(directory if directory is not None else base) as stream:
                children = list(itertools.islice(stream, 4097))
            if len(children) > 4096:
                raise ValueError('skill_library_too_large')
            for child in sorted(children, key=lambda item: item.name):
                if child.name.startswith('.'):
                    continue
                if child.is_symlink() or not child.is_dir(follow_symlinks=False):
                    raise ValueError('skill_path_denied')
                path = base / child.name / 'SKILL.md'
                raw, digest, identity, _mode, metadata = _client_file(path)
                if raw is None:
                    continue
                total += len(raw)
                if total > 8 * 1024 * 1024:
                    raise ValueError('skill_library_too_large')
                text = raw.decode('utf-8-sig')
                match = _FRONTMATTER_RE.match(text)
                if not match:
                    raise ValueError('skill_unavailable')
                # Reject alias graphs before safe_load can allocate nested
                # structures; the canonical parser still owns field semantics.
                for index, token in enumerate(yaml.scan(match.group(1))):
                    if index > 10000 or isinstance(token, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken)):
                        raise ValueError('skill_metadata_unavailable')
                skill = _parse_skill_text(text, path, source)
                if (skill is None or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', skill.name)
                        or any(not isinstance(value, str) for value in skill.tags + skill.tools)
                        or len(skill.display_name) > 128 or len(skill.description) > 1024
                        or len(skill.icon) > 32 or len(skill.version) > 32
                        or any(len(value) > 128 for value in skill.tags)):
                    raise ValueError('skill_metadata_unavailable')
                found[skill.name] = {'skill': skill, 'revision': digest, 'identity': identity, 'metadata': metadata}
                proofs.append((str(path), digest, identity, metadata))
    enabled = {}
    saved = config.get('skills', {})
    for name, item in found.items():
        skill = item['skill']
        enabled[name] = False if is_tool_guide(skill) else (
            True if not config.get(BUNDLED_MANUAL_DEFAULTS_CONFIG_KEY) and _is_bundled_manual_skill(skill)
            else saved.get(name, skill.enabled_by_default))
    pinned = [name for name in _ordered_unique(config.get('pinned', [])) if name in found and not is_tool_guide(found[name]['skill'])]
    if not config.get(CHECK_INS_UNPINNED_CONFIG_KEY):  # Read as load_skills will write it (5.3.4).
        pinned = [name for name in pinned if name != CHECK_INS_SKILL_NAME]
    for name in pinned:
        enabled[name] = True
    revision = hashlib.sha256(json.dumps([config_file[1:3], proofs], sort_keys=True).encode()).hexdigest()
    return {'revision': revision, 'items': found, 'config': config, 'config_revision': config_file[1],
            'enabled': enabled, 'pinned': pinned}


@_serialized
def update_client_skill_preference(name: str, action: str, value: bool, *, expected_revision: str,
                                   command_id: str, validate, checkpoint) -> str:
    """Publish reviewed global availability/pins through the canonical config."""
    global _skills_cache, _enabled, _pinned
    from row_bot.file_publication import publish_bytes
    validate()
    snapshot = read_client_skills()
    if snapshot['revision'] != expected_revision:
        raise ValueError('skill_revision_conflict')
    item = snapshot['items'].get(name)
    phrases = action == 'say_to_run'
    if (not item or is_tool_guide(item['skill']) or action not in {'availability', 'pin_defaults', 'say_to_run'}
            or (not phrases and type(value) is not bool)
            or (phrases and (not isinstance(value, list) or any(not isinstance(text, str) for text in value)))):
        raise ValueError('invalid_skill_action')
    if value is True:
        _require_activation_allowed(name)
    enabled, pinned = dict(snapshot['enabled']), list(snapshot['pinned'])
    # Say to run (5.6): the person's phrases for a skill live here, beside its switch, never in its SKILL.md.
    saved = snapshot['config'].get('say_to_run')
    said = dict(saved) if isinstance(saved, dict) else {}
    if phrases:
        said[name] = list(value)
        said = {key: texts for key, texts in said.items() if isinstance(texts, list) and texts}
    elif action == 'availability':
        enabled[name] = value
        if not value:
            pinned = [item for item in pinned if item != name]
    elif value:
        enabled[name] = True
        pinned = _ordered_unique([*pinned, name])
    else:
        pinned = [item for item in pinned if item != name]
    config = {**snapshot['config'], 'skills': enabled, 'pinned': pinned,
              BUNDLED_MANUAL_DEFAULTS_CONFIG_KEY: True, SKILL_PINS_CONFIG_KEY: True}
    config.pop('say_to_run', None)
    if said:
        config['say_to_run'] = said
    data = json.dumps(config, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    def authority():
        validate()
        if value is True:
            _require_activation_allowed(name)
        # File publication owns the config CAS; skill source identity must
        # remain current before retiring that config name.
        current = read_client_skills()
        def sources(value):
            return {name: (item['revision'], item['identity'], item['metadata'], str(item['skill'].path))
                    for name, item in value['items'].items()}
        if sources(current) != sources(snapshot):
            raise ValueError('skill_revision_conflict')
    revision = publish_bytes(CONFIG_PATH.parent.absolute(), CONFIG_PATH.name, data,
        expected_revision=snapshot['config_revision'], command_id=command_id, validate=authority,
        checkpoint=checkpoint, max_bytes=1024 * 1024, unavailable_code='skill_configuration_unavailable')
    _skills_cache = {name: value['skill'] for name, value in snapshot['items'].items()}
    _enabled, _pinned = enabled, pinned
    return revision
