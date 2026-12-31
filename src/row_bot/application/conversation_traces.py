"""Pure, bounded semantics for public conversation tool traces.

This module intentionally has no UI, checkpoint, provider, or transport
dependency.  Callers supply durable identities and ordering; the helpers only
classify and reduce already-public result values into bounded display metadata.
Arbitrary persisted objects are never deserialized here.  The only structured
string format accepted is size-limited JSON.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Literal, Mapping


TraceStatus = Literal[
    "pending",
    "succeeded",
    "failed",
    "blocked",
    "cancelled",
    "uncertain",
]
TraceGroupKind = Literal["generic", "browser", "computer"]
TraceSpecializationKind = Literal[
    "skill_load", "delegated_agent", "media", "resource_created", "resource_bound", "setup_needed", "connect_apps",
    "background_process", "recording", "video_edit", "delivery", "sandbox_job", "sandbox_unprepared",
    "question_answered", "page", "request_corrected", "linked_conversation", "video_project", "setting_change",
    "row_bot_sandbox", "sandbox_reply", "memory_saved", "memory_updated", "file_deleted",
]
CARD_SPECIALIZATIONS = frozenset({
    "resource_created", "resource_bound", "setup_needed", "connect_apps", "background_process", "recording",
    "video_edit", "delivery", "sandbox_job", "sandbox_unprepared", "question_answered", "page",
    "linked_conversation", "video_project", "setting_change", "row_bot_sandbox", "sandbox_reply", "memory_saved",
    "memory_updated", "file_deleted",
})
# A recording of Row-Bot's browser or of the screen a step started or stopped (F2): the result's
# first line after its approval line names it, and the card follows it by that id.
# browser_record, computer_record (and computer_use in conversations from before 5.3).
_RECORDING_TOOLS = frozenset({"Browser Record", "Screen Record", "Computer activity"})
_RECORDING_LINE = re.compile(r"Recording (rec-[0-9a-f]{8}): ")
# A video edit a step started or followed (F3): the result's first line after its approval line names it.
_VIDEO_EDIT_LINE = re.compile(r"Video edit (edit-[0-9a-f]{8}): ")
_VIDEO_EDIT_FRAMES = re.compile(r"saved \d+ frames |taking the frames\.")
# Files a send_file step sent, or couldn't (F7): the result's first line after its approval line names them.
_DELIVERY_LINE = re.compile(r"Delivery (send-[0-9a-f]{8}): ")
# A page a step made or changed (N5): the result's first line names it, and the card opens it by that id.
_PAGE_TOOLS = frozenset({"page_create", "page_update"})
# board_show's handle line (generative UI, G6): the chat shows that pinned interface itself.
_PINNED_LINE = re.compile(r"^Pinned interface \((pin-[0-9a-f]{12})\): ")
_PAGE_LINE = re.compile(r"Page (page-[0-9a-f]{8}): ")
_VIDEO_PROJECT_LINE = re.compile(r"Video project (vid-[0-9a-f]{8}): ")
# What a media_delete step deleted (5.6): its card offers Undo, by this id, while it still works.
_FILE_DELETED_LINE = re.compile(r"Deleted file \((del-[0-9a-f]{12})\): “(.{1,240}?)” \(")
# A look at a video or pictures that no model could take: nothing was seen, so its step never reads as done.
_COULD_NOT_SEE = ("couldn't watch the video: ", "couldn't look at the images: ")
# A call the model got wrong and is told to send again (U11): arguments that didn't fit the tool, a tool
# that doesn't exist, a question it worded wrongly, or a memory it hadn't read whole. The model reads the whole
# error; a person sees a quiet line instead, never the arguments or Python.
_REQUEST_TO_FIX = re.compile(r"Error invoking tool '[^'\n]{1,180}' with kwargs |Error: \S{1,180} is not a valid tool, try one of \[|"
                             r"There is no tool named \S{1,180}, and nothing ran\.|Memory not changed yet: ")
# Prepare container (F18): the job a developer_prepare_sandbox step started or followed, by its handle line;
# and a container test run that failed for want of its tools, which the chat offers to prepare. Results
# from before X9 said "Sandbox" for the container, so both words still match.
_SANDBOX_JOB_LINE = re.compile(r"(?:Container|Sandbox) job (prep-[0-9a-f]{8}): ")
# A sandbox (a second Row-Bot on made-up data) a sandbox step made, started, stopped or reset: its card.
_ROW_BOT_SANDBOX_LINE = re.compile(r"Sandbox (box-[0-9a-f]{8}): ")
# A sandbox's reply, the last line of a send or answer: its name, then its words on one line.
_SANDBOX_REPLY_LINE = re.compile(r'^"(.{1,80})" sandbox replied: «(.+)»$')
MAX_SANDBOX_REPLY_CHARS = 6000
_SANDBOX_RUN_TOOLS = frozenset({"developer_run_detected_test", "developer_run_command"})
_UNPREPARED_LINE = re.compile(r"^(?:Container|Sandbox) not ready for tests: (pytest)?", re.MULTILINE)
# A background process a step started (F1) or a command that carried on in the background (F6):
# the result's first line after its approval line names it; command output only ever follows.
_PROCESS_TOOLS = frozenset({"run_command", "start_process"})
_PROCESS_LINE = re.compile(r"Background process (proc-[0-9a-f]{8}): ")
# A design or code folder a turn created, or a folder it brought in (B277).
_RESOURCE_CARDS: dict[tuple[str, str], TraceSpecializationKind] = {
    ("create_design", "resource_created"): "resource_created",
    ("create_code_folder", "resource_created"): "resource_created",
    ("use_code_folder", "resource_bound"): "resource_bound",
    ("clone_repository", "resource_bound"): "resource_bound",
    ("code_folder", "resource_created"): "resource_created",  # the three above as one tool (tools audit WP3)
    ("code_folder", "resource_bound"): "resource_bound",
}
_CONNECTION_PAGES = {
    "google": "accounts", "github": "accounts", "x": "accounts",
    "telegram": "channels", "slack": "channels", "discord": "channels",
    "sms": "channels", "whatsapp": "channels", "email": "channels",
}

TRACE_STATUSES: frozenset[str] = frozenset(
    {"pending", "succeeded", "failed", "blocked", "cancelled", "uncertain"}
)
MAX_TOOL_NAME_CHARS = 180
MAX_IDENTIFIER_CHARS = 256
MAX_SUMMARY_CHARS = 512
MAX_STRUCTURED_PAYLOAD_CHARS = 32 * 1024
MAX_STRUCTURED_NODES = 512
MAX_STRUCTURED_DEPTH = 8
MAX_AGENT_REFERENCES = 16
MAX_MEDIA_REFERENCES = 8
MAX_MEDIA_PROMPT_CHARS = 1000
# The tools that make a picture or video from a prompt: that prompt names their output in the chat's
# Outputs (5.3.3). Only it is read, never their other arguments.
MEDIA_PROMPT_TOOLS: frozenset[str] = frozenset({"generate_image", "edit_image", "generate_video", "animate_image"})
# A presented final's caption is carried with its media, as a media tool's prompt is.
_CAPTION_TOOLS = MEDIA_PROMPT_TOOLS | {"present"}
SAFE_TOOL_CALL_ARG_KEYS: frozenset[str] = frozenset(
    {
        "category",
        "display_name",
        "include_events",
        "limit",
        "model",
        "name",
        "parent_message_id",
        "parent_run_id",
        "parent_thread_id",
        "profile",
        "run_id",
        "setting",
        "statuses",
        "timeout_seconds",
        "wait",
    }
)

AGENT_TOOL_NAMES = {
    "agents",
    "delegate_work",
    "agent_status",
    "agent_wait",
    "agent_stop",
    "agent_message",
    "agent_retry",
}


@dataclass(frozen=True)
class DelegatedAgentReference:
    """The public identity/state needed to link one delegated Agent card."""

    run_id: str
    display_name: str
    status: str
    # The agent's profile, when it has one: its icon follows it (B240).
    profile_id: str = ""


@dataclass(frozen=True)
class MediaReference:
    """A reviewed resource reference, never inline media or marker payload."""

    media_ref: str
    mime_type: str
    prompt: str = ""
    # What it is to the person (finals first): final, draft or working; "" in chats from before.
    role: str = ""
    # A presented final's name in the chat's files.
    name: str = ""


@dataclass(frozen=True)
class TraceSpecialization:
    """Closed specialized presentation metadata without the raw result body."""

    kind: TraceSpecializationKind
    skill_id: str = ""
    display_name: str = ""
    source: str = ""
    newly_active: bool | None = None
    evicted_skill_id: str = ""
    agent_runs: tuple[DelegatedAgentReference, ...] = ()
    media_kind: str = ""
    media: tuple[MediaReference, ...] = ()
    error_code: str = ""
    resource_kind: str = ""
    resource_id: str = ""
    binding_id: str = ""
    setup_target: str = ""
    settings_page: str = ""
    # connect_apps: catalog apps the person may connect, re-read by id (never the model's words).
    apps: tuple[dict, ...] = ()
    # background_process: the process the card follows live (its status is re-read by id).
    process_id: str = ""
    # recording: the recording the card follows live, then shows (re-read by id).
    recording_id: str = ""
    # video_edit: the edit the card follows live, then shows (re-read by id).
    edit_id: str = ""
    # delivery: the files a send_file step sent to the devices or a chat app (re-read by id).
    delivery_id: str = ""
    # sandbox_job: Prepare sandbox, or the sandbox image's download, the card follows (re-read by id).
    job_id: str = ""
    # question_answered (N4): how Row-Bot's question ended, and each answer ({header, answer}) when answered.
    outcome: str = ""
    answers: tuple[dict, ...] = ()
    # page: the page a step made or changed (N5), opened by id (its title and decisions are re-read).
    page_id: str = ""
    # linked_conversation (5.3.1 C): the link a card reads the conversation's state by.
    link_id: str = ""
    # video_project (5.3.1 B3): the project its card re-reads and opens in the Video panel.
    project_id: str = ""
    # setting_change (self system): {label, where, href, before, after}, from the result's own Undo line.
    setting_change: dict | None = None
    # pinned_surface (generative UI): the Board's pin a board_show step named; its card shows it live.
    pin_id: str = ""
    # row_bot_sandbox: the sandbox its card re-reads by id and acts on, as its row in Settings does.
    sandbox_id: str = ""
    # sandbox_reply: what the sandbox said, quoted on its card under its name (display_name).
    reply: str = ""
    # memory_saved (G1): the memory a save_memory step saved (re-read by id) and what the save did.
    # memory_updated (U92): the memory an update_memory step rewrote.
    memory_id: str = ""
    memory_action: str = ""
    # file_deleted (5.6): what was deleted (its title in display_name), which Undo brings back by this id.
    hold_id: str = ""


@dataclass(frozen=True)
class TraceItem:
    """One identity-stable call/result projection supplied by its caller."""

    item_id: str
    group_id: str
    call_id: str
    result_message_id: str
    call_order: int
    group_order: int
    canonical_name: str
    group_name: str
    group_kind: TraceGroupKind
    status: TraceStatus
    safe_input: str
    safe_summary: str
    summary_truncated: bool
    content_ref: str
    specialization: TraceSpecialization | None
    # The app the tool belongs to ({item_id, name, icon}), or None for Row-Bot's own tools.
    app: dict | None = None
    # Who refused the call, so nothing was done ("" when it ran): a key of REFUSED_STATUS.
    refused: str = ""


@dataclass(frozen=True)
class TraceGroup:
    """A caller-scoped group with explicit group and call order."""

    group_id: str
    name: str
    kind: TraceGroupKind
    group_order: int
    status: TraceStatus
    items: tuple[TraceItem, ...]

    @property
    def counts(self) -> dict[TraceStatus, int]:
        return {
            status: sum(item.status == status for item in self.items)
            for status in (
                "pending",
                "succeeded",
                "failed",
                "blocked",
                "cancelled",
                "uncertain",
            )
        }


def _clean_text(value: Any, maximum: int, *, fallback: str = "") -> str:
    text = str(value or "").strip()[:maximum]
    text = "".join(
        character
        for character in text
        if character in "\n\t" or ord(character) >= 32
    )
    return (text or fallback) if maximum > 0 else ""


def scripts_mac_app(command: Any) -> bool:
    """Whether a command scripts another Mac app (``osascript``), read from its first 1 KiB."""

    return re.search(r"\bosascript\b", str(command or "")[:1024]) is not None


def safe_tool_call_args(args: Any) -> dict[str, Any]:
    """Project only the reviewed low-risk argument vocabulary for display.

    A command stays out; that it scripts another Mac app is said (``scripts_app``), because macOS may then stop it to
    ask the person. The result can go through here again."""

    if not isinstance(args, dict):
        return {}
    safe: dict[str, Any] = {}
    for key, value in args.items():
        clean_key = str(key or "").strip()
        if clean_key not in SAFE_TOOL_CALL_ARG_KEYS:
            continue
        if isinstance(value, bool) or value is None:
            safe[clean_key] = value
        elif isinstance(value, (int, float)):
            safe[clean_key] = value
        elif isinstance(value, str):
            safe[clean_key] = _clean_text(value, 180)
        elif isinstance(value, list):
            safe[clean_key] = [
                _clean_text(item, 120)
                for item in value[:8]
                if isinstance(item, (str, int, float, bool))
            ]
    if args.get("scripts_app") is True or scripts_mac_app(args.get("command")):
        safe["scripts_app"] = True
    return safe


def media_prompt(name: Any, prompt: Any) -> str:
    """The prompt a media tool made its picture or video from, on one bounded line; empty for any other tool."""

    if str(name or "") not in _CAPTION_TOOLS or not isinstance(prompt, str):
        return ""
    return " ".join(_clean_text(prompt, MAX_MEDIA_PROMPT_CHARS).split())


def media_words(args: Any) -> Any:
    """What names a media tool's output: the short ``title`` its call gave (F8), else its ``prompt``."""

    if not isinstance(args, dict):
        return None
    title = args.get("title")
    return title if isinstance(title, str) and title.strip() else args.get("prompt")


def safe_tool_input(args: Any) -> str:
    """Serialize reviewed tool arguments deterministically under the wire bound."""

    safe = safe_tool_call_args(args)
    if not safe:
        return ""
    return _clean_text(
        json.dumps(safe, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        1024,
    )


def _identifier(
    value: Any,
    name: str,
    *,
    required: bool = True,
    maximum: int = MAX_IDENTIFIER_CHARS,
) -> str:
    clean = _clean_text(value, maximum)
    if required and not clean:
        raise ValueError(f"{name}_required")
    if clean != str(value or "").strip():
        raise ValueError(f"{name}_invalid")
    return clean


# A web_search of one source reads as that source's search did ("Searched Wikipedia"), and row_bot_status 'docs'
# as the guides tool it replaced ("Read the guides"), and code_folder by its action ("Cloned a repository",
# tools audit WP3).
_SEARCH_SOURCES = {"wikipedia": "wikipedia", "arxiv": "arxiv", "youtube": "youtube_search"}
_CODE_FOLDER_ACTIONS = {"create": "create_code_folder", "use": "use_code_folder", "clone": "clone_repository"}
_PROPOSAL_ACTIONS = {"apply": "row_bot_apply_proposal", "reject": "row_bot_reject_proposal",
                     "verify": "row_bot_verify_proposal"}


def canonical_tool_name(name: Any, args: Any = None) -> str:
    """Return the bounded canonical display name shared by both clients."""

    clean = _clean_text(name, MAX_TOOL_NAME_CHARS, fallback="tool")
    if clean == "web_search" and isinstance(args, Mapping):
        return _SEARCH_SOURCES.get(str(args.get("source") or ""), clean)
    if clean == "row_bot_status" and isinstance(args, Mapping) and args.get("category") == "docs":
        return "row_bot_docs"
    if clean == "code_folder" and isinstance(args, Mapping):
        return _CODE_FOLDER_ACTIONS.get(str(args.get("action") or ""), clean)
    # Each merged tool reads as the step it replaced (tools audit WP3): a forecast, a listing, an applied proposal.
    if clean == "weather" and isinstance(args, Mapping):
        try:
            days = int(args.get("days") or 0)
        except (TypeError, ValueError):
            days = 0
        return "get_weather_forecast" if days > 0 else "get_current_weather"
    if clean == "search_conversations" and isinstance(args, Mapping) and not str(args.get("query") or "").strip():
        return "list_conversations"
    if clean == "row_bot_proposal" and isinstance(args, Mapping):
        return _PROPOSAL_ACTIONS.get(str(args.get("action") or ""), clean)
    if clean == "developer_apply_patch" and isinstance(args, Mapping) and args.get("dry_run") is True:
        return "developer_preview_patch"  # A check that wrote nothing, not an edit (tools audit WP7).
    if clean.startswith("browser_"):
        return clean.replace("browser_", "Browser ").replace("_", " ").title()
    if clean in {"computer", "computer_use"}:  # computer_use: the tool's name before 5.3
        return "Computer activity"
    if clean == "computer_record":
        return "Screen Record"
    return clean


def is_browser_tool_name(name: Any) -> bool:
    clean = str(name or "").strip().lower()
    return clean.startswith("browser_") or clean.startswith("browser ")


def is_computer_tool_name(name: Any) -> bool:
    clean = str(name or "").strip().lower()
    return clean in {"computer", "computer_use", "computer activity"} or clean.startswith(
        "computer ·"
    )


def canonical_group(name: Any) -> tuple[str, TraceGroupKind]:
    """Return the canonical grouping label/family without inventing identity."""

    canonical = canonical_tool_name(name)
    if is_browser_tool_name(canonical):
        return "Browser activity", "browser"
    if is_computer_tool_name(canonical):
        return "Computer activity", "computer"
    return canonical, "generic"


def _bounded_json_object(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        payload = value
    elif isinstance(value, str):
        text = value.strip()
        if (
            not text.startswith("{")
            or not text.endswith("}")
            or len(text) > MAX_STRUCTURED_PAYLOAD_CHARS
        ):
            return None
        try:
            payload = json.loads(text)
        except (TypeError, ValueError, json.JSONDecodeError):
            return None
    else:
        return None
    if not isinstance(payload, dict):
        return None

    nodes = 0

    def bounded(item: Any, depth: int) -> bool:
        nonlocal nodes
        nodes += 1
        if nodes > MAX_STRUCTURED_NODES or depth > MAX_STRUCTURED_DEPTH:
            return False
        if isinstance(item, dict):
            return all(
                isinstance(key, str)
                and len(key) <= 128
                and bounded(child, depth + 1)
                for key, child in item.items()
            )
        if isinstance(item, list):
            return len(item) <= 128 and all(
                bounded(child, depth + 1) for child in item
            )
        return not isinstance(item, str) or len(item) <= MAX_STRUCTURED_PAYLOAD_CHARS

    return payload if bounded(payload, 0) else None


def _content(value: Any) -> Any:
    if isinstance(value, dict) and "content" in value:
        return value.get("content")
    return value


# Refusals a tool returns when a person denies its approval (the approval gate,
# the agent's tool wrapper and the shell tool). A denied action did not run.
_DENIED_RESULTS = frozenset(
    {
        "action cancelled by user.",
        "command cancelled by user.",
        "install cancelled.",
    }
)


# How a refused call's step stands, by who refused it (``approval_gate.refused_by``): the chat's Block, a policy, the
# person's no, a change after their yes, or a run with nobody to ask. Nothing was done, whatever its result says.
REFUSED_STATUS: dict[str, TraceStatus] = {
    "block": "blocked", "policy": "blocked", "denied": "cancelled", "changed": "cancelled", "nobody": "cancelled",
}


def classify_tool_result(
    result_or_content: Any,
    *,
    pending: bool = False,
    external_outcome: str = "",
) -> TraceStatus:
    """Classify one result into the closed public trace state set."""

    if pending:
        return "pending"
    if str(external_outcome or "").strip().casefold() == "uncertain":
        return "uncertain"

    wrapper = result_or_content if isinstance(result_or_content, dict) else {}
    content = _content(result_or_content)
    payload = _bounded_json_object(content)
    candidates = [wrapper]
    if payload is not None and payload is not wrapper:
        candidates.append(payload)

    aliases: dict[str, TraceStatus] = {
        "pending": "pending",
        "running": "pending",
        "success": "succeeded",
        "succeeded": "succeeded",
        "complete": "succeeded",
        "completed": "succeeded",
        "done": "succeeded",
        "error": "failed",
        "failed": "failed",
        "blocked": "blocked",
        "cancelled": "cancelled",
        "canceled": "cancelled",
        "uncertain": "uncertain",
        "unknown": "uncertain",
    }
    for candidate in candidates:
        if candidate.get("uncertain") is True:
            return "uncertain"
        if candidate.get("blocked") is True:
            return "blocked"
        if candidate.get("cancelled") is True or candidate.get("canceled") is True:
            return "cancelled"
        status = str(candidate.get("status") or "").strip().casefold()
        if status in aliases:
            return aliases[status]
        if candidate.get("error") is True or candidate.get("ok") is False:
            return "failed"

    text = str(content or "").strip().casefold()
    if text.startswith("approval: "):
        # An approval-gated result leads with its approval line (B235).
        approval, _, text = text.partition("\n")
        if approval.startswith("approval: asked; denied"):
            return "cancelled"
        text = text.strip()
    if text in _DENIED_RESULTS:
        return "cancelled"
    if text.startswith(("uncertain:", "outcome uncertain:")):
        return "uncertain"
    if text.startswith(("blocked:", "tool blocked:")):
        return "blocked"
    if text.startswith(("cancelled:", "canceled:", "tool cancelled:", "[stopped:")):
        # "[Stopped: too many browser actions in one turn]": a step the turn stopped before it ran.
        return "cancelled"
    if text.startswith(_COULD_NOT_SEE):
        return "failed"
    if text.startswith(("tool error:", "error:")) or (
        "traceback (most recent call last)" in text
    ):
        return "failed"
    return "succeeded"


def _summary_text(result_or_content: Any) -> str:
    content = _content(result_or_content)
    payload = _bounded_json_object(content)
    if payload is not None:
        if payload.get("display_summary"):
            return str(payload.get("display_summary") or "")
        # Structured result bodies can contain private fields.  The expanded
        # public body remains available through its separately authorized page.
        return ""
    if isinstance(content, str):
        stripped = content.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            # Invalid or over-bound structured data is never downgraded into a
            # raw preview, which could expose fields the safe parser rejected.
            return ""
        if content.startswith("__IMAGE__:"):
            return "Image generated"
        if content.startswith("__CHART__:"):
            return "Chart created"
        if content.startswith("__HTML__:"):
            return "Interactive result available"
        return content
    if isinstance(content, list):
        parts: list[str] = []
        size = 0
        for part in content[:64]:
            text = (
                str(part.get("text") or "")
                if isinstance(part, dict) and part.get("type") == "text"
                else ""
            )
            if not text:
                continue
            parts.append(text)
            size += len(text)
            if size > MAX_SUMMARY_CHARS:
                break
        return " ".join(parts)
    return ""


_COMPUTER_APPROVAL = re.compile(r"^Approval: [^\n]*\n?")
_COMPUTER_PAUSED = re.compile(r"^Paused \d+ s while the person used the computer\.\s*")
_COMPUTER_POINTS = re.compile(r" (?:at|from|to) -?\d+,-?\d+")
_COMPUTER_LABEL = re.compile(r" \(([^()]+)\)$")


def computer_step_line(text: str) -> str:
    """A computer step in one friendly line: what Row-Bot did and in which app ("Clicked "Edit" in Notepad").

    Never what the tool read off the screen for the model (the person's open windows, a window's
    controls) and never its instructions to the model: Buddy's bubble and the chat's trace show it.
    The approval line and the pause the chat words for the person (R24) stay as they were.
    """

    raw = str(text or "").strip()
    approval = _COMPUTER_APPROVAL.match(raw)
    body = raw[approval.end():] if approval else raw
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    first = lines[0] if lines else ""
    paused = _COMPUTER_PAUSED.match(first)
    lead = first[paused.end():] if paused else first
    if lead.startswith("Nothing was done for this call;"):
        lead = "Nothing was done for this call;"  # looked again after the pause: the chat leaves it out
    elif lead.startswith("Open windows:"):
        lead = "Looked at the open apps"
    elif lead:
        lead = re.split(r"(?<=\.)\s", lead, maxsplit=1)[0].rstrip(".")
        lead = _COMPUTER_LABEL.sub(r' "\1"', _COMPUTER_POINTS.sub("", lead))
        window = lines[1].split(" · ", 1)[0] if len(lines) > 1 and " · " in lines[1] else ""
        app = re.sub(r"\.(?:exe|app)$", "", window, flags=re.IGNORECASE).strip()
        if app and app.casefold() not in lead.casefold():
            lead = f"{lead} in {app}"
    step = " ".join(part for part in ((paused.group(0).strip() if paused else ""), lead) if part)
    return _clean_text("\n".join(part for part in ((approval.group(0).strip() if approval else ""), step) if part),
                       MAX_SUMMARY_CHARS)


def bounded_safe_summary(
    result_or_content: Any, *, maximum: int = MAX_SUMMARY_CHARS
) -> tuple[str, bool]:
    """Return escaped-at-render-time public text under an explicit char bound."""

    maximum = min(MAX_SUMMARY_CHARS, max(0, int(maximum)))
    raw = _summary_text(result_or_content)
    clean = _clean_text(raw, maximum + 1)
    truncated = len(clean) > maximum
    return clean[:maximum], truncated


def _skill_specialization(name: str, payload: dict[str, Any] | None) -> TraceSpecialization | None:
    if name != "skill_load" or not payload:
        return None
    if payload.get("ok") is not True or payload.get("kind") != "skill_loaded":
        return None
    newly_active = payload.get("newly_active")
    if not isinstance(newly_active, bool):
        return None
    skill_id = _clean_text(payload.get("skill_id"), 180)
    display_name = _clean_text(payload.get("display_name"), 180)
    source = _clean_text(payload.get("source"), 180)
    evicted = _clean_text(payload.get("evicted_skill_id"), 180)
    if not skill_id or not display_name:
        return None
    return TraceSpecialization(
        kind="skill_load",
        skill_id=skill_id,
        display_name=display_name,
        source=source,
        newly_active=newly_active,
        evicted_skill_id=evicted,
    )


def _agent_specialization(name: str, payload: dict[str, Any] | None) -> TraceSpecialization | None:
    if not payload or (
        name.casefold() not in AGENT_TOOL_NAMES
        and not (
            isinstance(payload.get("run"), dict)
            or isinstance(payload.get("runs"), list)
        )
    ):
        return None
    raw_runs: list[Any] = []
    if isinstance(payload.get("run"), dict):
        raw_runs.append(payload["run"])
    if isinstance(payload.get("runs"), list):
        raw_runs.extend(payload["runs"])
    runs: list[DelegatedAgentReference] = []
    seen: set[str] = set()
    for raw in raw_runs[:MAX_STRUCTURED_NODES]:
        if len(runs) >= MAX_AGENT_REFERENCES:
            break
        if not isinstance(raw, dict):
            continue
        run_id = _clean_text(raw.get("id"), 256)
        if not run_id or run_id in seen:
            continue
        seen.add(run_id)
        profile = raw.get("profile")
        runs.append(
            DelegatedAgentReference(
                run_id=run_id,
                display_name=_clean_text(raw.get("display_name"), 256, fallback="Delegated task"),
                status=_clean_text(raw.get("status"), 64, fallback="unknown"),
                profile_id=_clean_text(profile.get("id") if isinstance(profile, dict) else "", 256),
            )
        )
    return (
        TraceSpecialization(kind="delegated_agent", agent_runs=tuple(runs))
        if runs
        else None
    )


def _media_specialization(result: Any, prompt: str) -> TraceSpecialization | None:
    wrapper = result if isinstance(result, dict) else {}
    content = _content(result)
    kind = ""
    if isinstance(content, str):
        marker = re.match(r"^__(IMAGE|CHART|HTML)__:", content)
        if marker:
            kind = marker.group(1).casefold()
    references: list[MediaReference] = []
    raw_media = wrapper.get("media")
    if isinstance(raw_media, list):
        for raw in raw_media[:MAX_MEDIA_REFERENCES]:
            if not isinstance(raw, dict):
                continue
            payload = raw.get("payload") if isinstance(raw.get("payload"), dict) else raw
            media_ref = _clean_text(payload.get("media_ref"), 256)
            mime_type = _clean_text(payload.get("mime_type"), 128)
            role = _clean_text(payload.get("role"), 16)
            if media_ref and mime_type:
                references.append(MediaReference(
                    media_ref=media_ref, mime_type=mime_type,
                    prompt=media_prompt("present", payload.get("prompt")) or prompt,
                    role=role if role in {"final", "draft", "working"} else "",
                    name=_clean_text(payload.get("name"), 240)))
    if references and not kind:
        kind = "attachment"
    error_code = _clean_text(wrapper.get("media_error"), 80)
    if error_code and not kind:
        kind = "unavailable"
    return (
        TraceSpecialization(
            kind="media",
            media_kind=kind,
            media=tuple(references),
            error_code=error_code,
        )
        if kind
        else None
    )


def _card_specialization(name: str, payload: dict[str, Any] | None) -> TraceSpecialization | None:
    """A created (or brought-in) design or code folder, or a connection the work needs."""
    if not payload or payload.get("ok") is not True:
        return None
    card = _RESOURCE_CARDS.get((name, str(payload.get("kind"))))
    if card:
        kind = str(payload.get("resource_kind") or "")
        binding = _clean_text(payload.get("binding_id"), MAX_IDENTIFIER_CHARS)
        resource = _clean_text(payload.get("resource_id"), MAX_IDENTIFIER_CHARS)
        display = _clean_text(payload.get("name"), 180)
        if kind not in {"design", "code"} or not binding or not resource or not display:
            return None
        return TraceSpecialization(kind=card, display_name=display, resource_kind=kind,
                                   resource_id=resource, binding_id=binding)
    if name == "suggest_apps" and payload.get("kind") == "connect_apps" and isinstance(payload.get("apps"), list):
        from row_bot.integrations.scope import MAX_SUGGESTIONS, app_card
        allow = payload.get("allow") if isinstance(payload.get("allow"), list) else []
        apps = tuple({**card, "allow_changes": True} if item in allow else card
                     for item in payload["apps"][:MAX_SUGGESTIONS] if (card := app_card(item)) is not None)
        return TraceSpecialization(kind="connect_apps", apps=apps) if apps else None
    if name == "conversation_start" and payload.get("kind") == "linked_conversation":
        # A conversation this one started or proposed (5.3.1 C): the card follows it by its link id.
        link_id = _clean_text(payload.get("link_id"), 32)
        title = _clean_text(payload.get("title"), 160)
        if not re.fullmatch(r"[0-9a-f]{32}", link_id) or not title:
            return None
        return TraceSpecialization(kind="linked_conversation", display_name=title, link_id=link_id)
    if name == "row_bot_update_setting" and payload.get("kind") == "connect_provider":
        # Connect a model provider: the card opens its sheet in Settings › Models.
        from row_bot.providers.catalog import get_provider_definition

        target = _clean_text(payload.get("provider"), 64)
        definition = get_provider_definition(target)
        if definition is None:
            return None
        return TraceSpecialization(kind="setup_needed", display_name=definition.display_name, setup_target=target,
                                   settings_page="models")
    if name == "row_bot_update_setting" and payload.get("kind") == "computer_use_setup":
        return TraceSpecialization(kind="computer_use_setup")
    if name == "request_connection" and payload.get("kind") == "setup_needed":  # Chats from before Phase 5.
        target = _clean_text(payload.get("target"), 64)
        page = _CONNECTION_PAGES.get(target, "")
        display = _clean_text(payload.get("label"), 180)
        if not page or not display:
            return None
        return TraceSpecialization(kind="setup_needed", display_name=display, setup_target=target,
                                   settings_page=page)
    return None


def _question_specialization(name: str, payload: dict[str, Any] | None) -> TraceSpecialization | None:
    """Row-Bot's answered (or skipped) question, collapsed to what the person chose (N4)."""
    if name != "ask_person" or not payload or payload.get("ok") is not True or payload.get("kind") != "question_answered":
        return None
    outcome = str(payload.get("outcome") or "")
    if outcome not in {"answered", "skipped", "timed_out"}:
        return None
    raw = payload.get("answers") if isinstance(payload.get("answers"), list) else []
    answers = []
    for entry in raw[:4]:
        if not isinstance(entry, dict):
            continue
        header, answer = _clean_text(entry.get("header"), 12), _clean_text(entry.get("answer"), 600)
        if header and answer:
            answers.append({"header": header, "answer": answer})
    if outcome == "answered" and not answers:
        return None
    return TraceSpecialization(kind="question_answered", outcome=outcome, answers=tuple(answers))


def _process_specialization(name: str, content: Any) -> TraceSpecialization | None:
    """The background process a run_command or start_process step left running, by its handle line."""
    if name not in _PROCESS_TOOLS or not isinstance(content, str):
        return None
    first, _newline, rest = content.partition("\n")
    if first.startswith("Approval: "):
        first = rest.partition("\n")[0]
    match = _PROCESS_LINE.match(first)
    return TraceSpecialization(kind="background_process", process_id=match.group(1)) if match else None


def _recording_specialization(name: str, content: Any) -> TraceSpecialization | None:
    """The recording a browser_record or computer_record step started or stopped, by its handle line."""
    if canonical_tool_name(name) not in _RECORDING_TOOLS or not isinstance(content, str):
        return None
    first, _newline, rest = content.partition("\n")
    if first.startswith("Approval: "):
        first = rest.partition("\n")[0]
    match = _RECORDING_LINE.match(first)
    return TraceSpecialization(kind="recording", recording_id=match.group(1)) if match else None


def _video_edit_specialization(name: str, content: Any) -> TraceSpecialization | None:
    """The video edit an edit_video step started, followed or stopped, by its handle line."""
    if name != "edit_video" or not isinstance(content, str):
        return None
    first, _newline, rest = content.partition("\n")
    if first.startswith("Approval: "):
        first = rest.partition("\n")[0]
    match = _VIDEO_EDIT_LINE.match(first)
    if not match:
        return None
    # Stills taken from a video are no version of it: the chat never folds a video under them.
    frames = _VIDEO_EDIT_FRAMES.match(first, match.end())
    return TraceSpecialization(kind="video_edit", edit_id=match.group(1), media_kind="frames" if frames else "")


def _delivery_specialization(name: str, content: Any) -> TraceSpecialization | None:
    """The files a send_file step sent (or couldn't), by its handle line."""
    if name != "send_file" or not isinstance(content, str):
        return None
    first, _newline, rest = content.partition("\n")
    if first.startswith("Approval: "):
        first = rest.partition("\n")[0]
    match = _DELIVERY_LINE.match(first)
    return TraceSpecialization(kind="delivery", delivery_id=match.group(1)) if match else None


def _page_specialization(name: str, content: Any) -> TraceSpecialization | None:
    """The page a page_create or page_update step made or changed, by its handle line."""
    if name not in _PAGE_TOOLS or not isinstance(content, str):
        return None
    match = _PAGE_LINE.match(content.partition("\n")[0])
    return TraceSpecialization(kind="page", page_id=match.group(1)) if match else None


def _pinned_specialization(name: str, content: Any) -> TraceSpecialization | None:
    """The pinned interface a board_show step named: its card shows it as it is on Home."""
    if name != "board_show" or not isinstance(content, str):
        return None
    match = _PINNED_LINE.match(content.partition("\n")[0])
    return TraceSpecialization(kind="pinned_surface", pin_id=match.group(1)) if match else None


def _setting_change_specialization(name: str, content: Any) -> TraceSpecialization | None:
    """A setting Row-Bot changed: what its result's Undo line says, in words, with the row."""
    if name != "row_bot_update_setting" or not isinstance(content, str):
        return None
    from row_bot.self_settings import parse_undo, undo_action

    found = parse_undo(content)
    if found is None or not found.get("label") or not found.get("after"):
        return None
    href = found.get("href", "")
    change = {"label": _clean_text(found["label"], 120), "where": _clean_text(found.get("where"), 200),
              "href": href if re.fullmatch(r"/settings/[A-Za-z0-9/?=&#._:-]{0,189}", href) else "",
              "before": _clean_text(found.get("before"), 240), "after": _clean_text(found["after"], 240)}
    action = undo_action(content)  # An action's card says what it did ("Backed up to …"), not "Changed … to …".
    if action is not None:
        change["action"] = {name: _clean_text(words, limit) for (name, words), limit in zip(action.items(), (40, 160, 240))}
    return TraceSpecialization(kind="setting_change", display_name=change["label"], setting_change=change)


def _memory_saved_specialization(name: str, content: Any) -> TraceSpecialization | None:
    """The memory a save_memory step saved (G1): the Remembered chip, by the id and subject its result names."""
    if name != "save_memory" or not isinstance(content, str):
        return None
    from row_bot.application.saved_memory_undo import read_saved_memory

    saved = read_saved_memory(content)
    if saved is None:
        return None
    return TraceSpecialization(kind="memory_saved", display_name=_clean_text(saved.subject, 180),
                               memory_id=saved.memory_id, memory_action=saved.action)


def _memory_updated_specialization(name: str, content: Any) -> TraceSpecialization | None:
    """The memory an update_memory step rewrote (U92): its card shows only what the person said nothing of, if anything."""
    if name != "update_memory" or not isinstance(content, str):
        return None
    from row_bot.application.saved_memory_undo import read_updated_memory

    updated = read_updated_memory(content)
    if updated is None:
        return None
    return TraceSpecialization(kind="memory_updated", display_name=_clean_text(updated.subject, 180),
                               memory_id=updated.memory_id)


def _file_deleted_specialization(name: str, content: Any) -> TraceSpecialization | None:
    if name != "media_delete" or not isinstance(content, str):
        return None
    first, _newline, rest = content.partition("\n")
    if first.startswith("Approval: "):
        first = rest.partition("\n")[0]
    match = _FILE_DELETED_LINE.match(first)
    return TraceSpecialization(kind="file_deleted", hold_id=match.group(1),
                               display_name=_clean_text(match.group(2), 180)) if match else None


def _video_project_specialization(name: str, content: Any) -> TraceSpecialization | None:
    """The video project a video step made or changed (5.3.1 B3): its card opens the Video panel."""
    if name != "video" or not isinstance(content, str):
        return None
    first, _newline, rest = content.partition("\n")
    if first.startswith("Approval: "):
        first = rest.partition("\n")[0]
    match = _VIDEO_PROJECT_LINE.match(first)
    return TraceSpecialization(kind="video_project", project_id=match.group(1)) if match else None


def _sandbox_specialization(name: str, content: Any) -> TraceSpecialization | None:
    """Prepare sandbox's job by its handle line, or the offer under a test run that lacked its tools; or the
    sandbox (a second Row-Bot) a sandbox step made or changed, by its line (one sandbox, not a list)."""
    if not isinstance(content, str):
        return None
    if name == "sandbox":
        match = _ROW_BOT_SANDBOX_LINE.match(content)
        if match:
            return TraceSpecialization(kind="row_bot_sandbox", sandbox_id=match.group(1)) \
                if not _ROW_BOT_SANDBOX_LINE.search(content, match.end()) else None
        reply = _SANDBOX_REPLY_LINE.match(content.rstrip().rpartition("\n")[2])
        return TraceSpecialization(kind="sandbox_reply", display_name=reply.group(1),
                                   reply=reply.group(2)[:MAX_SANDBOX_REPLY_CHARS]) if reply else None
    if name == "developer_prepare_sandbox":
        first, _newline, rest = content.partition("\n")
        if first.startswith("Approval: "):
            first = rest.partition("\n")[0]
        match = _SANDBOX_JOB_LINE.match(first)
        return TraceSpecialization(kind="sandbox_job", job_id=match.group(1)) if match else None
    if name in _SANDBOX_RUN_TOOLS:
        match = _UNPREPARED_LINE.search(content[:64_000])
        if match:
            return TraceSpecialization(kind="sandbox_unprepared",
                                       error_code="pytest_missing" if match.group(1) else "packages_missing")
    return None


def request_to_fix(result: Any) -> bool:
    """Whether a result tells the model to send its call again (U11), so the step is no failure to show."""

    wrapper = result if isinstance(result, dict) else {}
    content = _content(result)
    if isinstance(content, str) and _REQUEST_TO_FIX.match(content.lstrip()):
        return True
    payload = _bounded_json_object(content)
    # ask_person answers a wrongly worded question this way, before anything is asked.
    return wrapper.get("name") == "ask_person" and payload is not None and payload.get("ok") is False


def specialize_tool_result(result: Any, media_prompt: str = "") -> TraceSpecialization | None:
    """Return only reviewed specialization metadata, never the raw payload."""

    wrapper = result if isinstance(result, dict) else {}
    name = _clean_text(wrapper.get("name"), MAX_TOOL_NAME_CHARS)
    payload = _bounded_json_object(_content(result))
    if request_to_fix(result):
        return TraceSpecialization(kind="request_corrected")
    return (
        _process_specialization(name, _content(result))
        or _recording_specialization(name, _content(result))
        or _video_edit_specialization(name, _content(result))
        or _delivery_specialization(name, _content(result))
        or _page_specialization(name, _content(result))
        or _pinned_specialization(name, _content(result))
        or _video_project_specialization(name, _content(result))
        or _setting_change_specialization(name, _content(result))
        or _sandbox_specialization(name, _content(result))
        or _memory_saved_specialization(name, _content(result))
        or _memory_updated_specialization(name, _content(result))
        or _file_deleted_specialization(name, _content(result))
        or _skill_specialization(name, payload)
        or _agent_specialization(name, payload)
        or _card_specialization(name, payload)
        or _question_specialization(name, payload)
        or _media_specialization(result, media_prompt)
    )


def build_trace_item(
    *,
    item_id: str,
    group_id: str,
    call_id: str,
    call_order: int,
    group_order: int,
    tool_name: str,
    result: Any = None,
    result_message_id: str = "",
    pending: bool = False,
    external_outcome: str = "",
    content_ref: str = "",
    safe_input: str = "",
    app: dict | None = None,
    media_prompt: str = "",
    args: Any = None,
    refused: str = "",
) -> TraceItem:
    """Build one bounded item while retaining caller-owned identity/order."""

    if type(call_order) is not int or call_order < 0:
        raise ValueError("call_order_invalid")
    if type(group_order) is not int or group_order < 0:
        raise ValueError("group_order_invalid")
    canonical = canonical_tool_name(tool_name, args)
    group_name, group_kind = canonical_group(canonical)
    specialization = None if pending else specialize_tool_result(result, media_prompt)
    corrected = specialization is not None and specialization.kind == "request_corrected"
    # A call sent again is one quiet line: neither its error text nor its result body is public.
    summary, truncated = ("", False) if corrected else bounded_safe_summary(result)
    if is_computer_tool_name(tool_name) and not corrected:
        summary, truncated = computer_step_line(_summary_text(result)), False
    return TraceItem(
        item_id=_identifier(item_id, "item_id"),
        group_id=_identifier(group_id, "group_id"),
        call_id=_identifier(call_id, "call_id"),
        result_message_id=_identifier(
            result_message_id, "result_message_id", required=False
        ),
        call_order=call_order,
        group_order=group_order,
        canonical_name=canonical,
        group_name=group_name,
        group_kind=group_kind,
        status="failed" if corrected else REFUSED_STATUS.get(refused) or classify_tool_result(
            result, pending=pending, external_outcome=external_outcome
        ),
        safe_input=_clean_text(safe_input, 1024),
        safe_summary=summary,
        summary_truncated=truncated,
        content_ref="" if corrected else _identifier(content_ref, "content_ref", required=False),
        specialization=specialization,
        app=app,
        refused=refused if refused in REFUSED_STATUS else "",
    )


def app_of_tool(name: Any, args: Any = None, known: dict[str, dict | None] | None = None, *,
                words: bool = False) -> dict | None:
    """The app behind a tool call, by its runtime name (a discovered tool's own name); never fails a read.
    ``known`` remembers answers across one read, so a transcript looks each tool up once. ``words``: for
    what a person reads only (a step row, an approval card), a name this runtime didn't issue may name the
    one set-up app it can come from (B388, B391); never for the reviewer or for scoping."""
    runtime = str(name or "")
    if runtime == "tool_invoke" and isinstance(args, dict):
        runtime = str(args.get("name") or "")
    if not runtime:
        return None
    if known is not None and runtime in known:
        return known[runtime]
    try:
        from row_bot.integrations.scope import app_for_tool, app_named_by_tool
        found = app_for_tool(runtime)
        if found is None and words:
            found = app_named_by_tool(runtime)
    except Exception:
        found = None
    if known is not None:
        known[runtime] = found
    return found


def _aggregate_status(items: tuple[TraceItem, ...]) -> TraceStatus:
    statuses = {item.status for item in items}
    for status in ("uncertain", "blocked", "failed", "cancelled", "pending"):
        if status in statuses:
            return status  # type: ignore[return-value]
    return "succeeded"


def group_trace_items(items: list[TraceItem] | tuple[TraceItem, ...]) -> list[TraceGroup]:
    """Validate and order caller-scoped groups without grouping by display text."""

    item_ids: set[str] = set()
    call_ids: set[str] = set()
    grouped: dict[str, list[TraceItem]] = {}
    for item in items:
        if item.item_id in item_ids:
            raise ValueError("duplicate_trace_item_id")
        if item.call_id in call_ids:
            raise ValueError("duplicate_trace_call_id")
        item_ids.add(item.item_id)
        call_ids.add(item.call_id)
        grouped.setdefault(item.group_id, []).append(item)

    projected: list[TraceGroup] = []
    for group_id, members in grouped.items():
        first = members[0]
        if any(
            item.group_name != first.group_name
            or item.group_kind != first.group_kind
            or item.group_order != first.group_order
            for item in members[1:]
        ):
            raise ValueError("trace_group_conflict")
        ordered = tuple(sorted(members, key=lambda item: item.call_order))
        if len({item.call_order for item in ordered}) != len(ordered):
            raise ValueError("duplicate_trace_call_order")
        projected.append(
            TraceGroup(
                group_id=group_id,
                name=first.group_name,
                kind=first.group_kind,
                group_order=first.group_order,
                status=_aggregate_status(ordered),
                items=ordered,
            )
        )
    if len({group.group_order for group in projected}) != len(projected):
        raise ValueError("duplicate_trace_group_order")
    return sorted(projected, key=lambda group: group.group_order)


def _public_specialization(
    specialization: TraceSpecialization | None,
) -> dict[str, Any] | None:
    if specialization is None:
        return None
    card = (
        {
            "resource_kind": specialization.resource_kind,
            "resource_id": specialization.resource_id,
            "binding_id": specialization.binding_id,
            "setup_target": specialization.setup_target,
            "settings_page": specialization.settings_page,
            "apps": [dict(app) for app in specialization.apps],
            **({"process_id": specialization.process_id} if specialization.process_id else {}),
            **({"recording_id": specialization.recording_id} if specialization.recording_id else {}),
            **({"edit_id": specialization.edit_id} if specialization.edit_id else {}),
            **({"delivery_id": specialization.delivery_id} if specialization.delivery_id else {}),
            **({"job_id": specialization.job_id} if specialization.job_id else {}),
            **({"page_id": specialization.page_id} if specialization.page_id else {}),
            **({"link_id": specialization.link_id} if specialization.link_id else {}),
            **({"project_id": specialization.project_id} if specialization.project_id else {}),
            **({"pin_id": specialization.pin_id} if specialization.pin_id else {}),
            **({"sandbox_id": specialization.sandbox_id} if specialization.sandbox_id else {}),
            **({"hold_id": specialization.hold_id} if specialization.hold_id else {}),
            **({"reply": specialization.reply} if specialization.reply else {}),
            **({"memory_id": specialization.memory_id} if specialization.memory_id else {}),
            **({"memory_action": specialization.memory_action} if specialization.memory_action else {}),
            **({"setting_change": dict(specialization.setting_change)} if specialization.setting_change else {}),
            **({"outcome": specialization.outcome,
                "answers": [dict(answer) for answer in specialization.answers]}
               if specialization.kind == "question_answered" else {}),
        }
        if specialization.kind in CARD_SPECIALIZATIONS
        else {}
    )
    return {
        **card,
        "kind": specialization.kind,
        "skill_id": specialization.skill_id,
        "display_name": specialization.display_name,
        "source": specialization.source,
        "newly_active": specialization.newly_active,
        "evicted_skill_id": specialization.evicted_skill_id,
        "agent_runs": [
            {
                "run_id": run.run_id,
                "display_name": run.display_name,
                "status": run.status,
                "profile_id": run.profile_id,
            }
            for run in specialization.agent_runs
        ],
        "media_kind": specialization.media_kind,
        "media": [
            {"media_ref": item.media_ref, "mime_type": item.mime_type,
             **({"prompt": item.prompt} if item.prompt else {}),
             **({"role": item.role} if item.role else {}),
             **({"name": item.name} if item.name else {})}
            for item in specialization.media
        ],
        "error_code": specialization.error_code,
    }


def public_trace_group(group: TraceGroup) -> dict[str, Any]:
    """Serialize one trace group into JSON-compatible bounded public data."""

    return {
        "group_id": group.group_id,
        "name": group.name,
        "kind": group.kind,
        "group_order": group.group_order,
        "status": group.status,
        "counts": dict(group.counts),
        "items": [
            {
                "item_id": item.item_id,
                "group_id": item.group_id,
                "call_id": item.call_id,
                "result_message_id": item.result_message_id,
                "call_order": item.call_order,
                "group_order": item.group_order,
                "canonical_name": item.canonical_name,
                "group_name": item.group_name,
                "group_kind": item.group_kind,
                "status": item.status,
                "safe_input": item.safe_input,
                "safe_summary": item.safe_summary,
                "summary_truncated": item.summary_truncated,
                "content_ref": item.content_ref,
                "specialization": _public_specialization(item.specialization),
                **({"app": dict(item.app)} if item.app else {}),
                **({"refused": item.refused} if item.refused else {}),
            }
            for item in group.items
        ],
    }


def _row_text(row: dict[str, Any]) -> str:
    blocks = row.get("blocks")
    if not isinstance(blocks, list):
        return ""
    parts: list[str] = []
    retained = 0
    for block in blocks[:256]:
        if not isinstance(block, dict) or block.get("type") not in {"text", "markdown", "mermaid"}:
            continue
        text = str(block.get("text") or "")
        if retained >= MAX_STRUCTURED_PAYLOAD_CHARS:
            break
        take = text[: MAX_STRUCTURED_PAYLOAD_CHARS - retained]
        parts.append(take)
        retained += len(take)
    return "\n".join(parts)


def project_assistant_row_traces(
    records: list[dict[str, Any]] | tuple[dict[str, Any], ...],
) -> list[dict[str, Any]]:
    """Attach bounded traces to already-public ordered transcript rows.

    Input records have the shape ``{"row": <public row>, "tool_calls":
    [{"id": ..., "name": ...}]}``.  ``tool_calls`` is used only for an
    assistant row.  A later tool row identifies its call with
    ``row["tool_call_id"]``.  The returned list contains copied public rows:
    initiating assistant rows gain ``traces`` and matched tool rows gain
    ``trace_parent_id``.  Calls without a result remain pending while nothing
    but tool rows follows them; a call the conversation moved past (a later
    user or assistant row) never ran and is cancelled, as histories recorded
    before B234 left denied calls.  Orphan result rows stay untouched.

    Caller-supplied call IDs are the stable item identities.  An older chat may
    have used one twice, or left one out: such a call gets an identity from its
    place, and a result belongs to the nearest call before it.  A canonical
    group uses the first matching call ID as its stable group identity unless
    that call supplies ``group_id`` explicitly.  Numeric call/group order is
    derived from the supplied list order and emitted explicitly.
    """

    output: list[dict[str, Any]] = []
    calls: dict[str, list[dict[str, Any]]] = {}
    parent_calls: dict[str, list[dict[str, Any]]] = {}
    known_apps: dict[str, dict | None] = {}

    for record_index, record in enumerate(records):
        if not isinstance(record, dict) or not isinstance(record.get("row"), dict):
            raise ValueError("trace_record_invalid")
        row = dict(record["row"])
        output.append(row)
        if str(row.get("role") or "") != "assistant":
            continue
        parent_id = _identifier(
            row.get("id"), "trace_parent_id", maximum=1024
        )
        raw_calls = record.get("tool_calls") or []
        if not isinstance(raw_calls, list) or len(raw_calls) > 256:
            raise ValueError("trace_tool_calls_invalid")
        grouped_ids: dict[tuple[str, TraceGroupKind], str] = {}
        grouped_orders: dict[tuple[str, TraceGroupKind], int] = {}
        call_order = 0
        for raw_call in raw_calls:
            if not isinstance(raw_call, dict):
                raise ValueError("trace_tool_call_invalid")
            saved_id = _identifier(raw_call.get("id"), "call_id", required=False)
            call_id = saved_id if saved_id and saved_id not in calls else "call-" + hashlib.sha256(
                f"{parent_id}\0{call_order}".encode()).hexdigest()[:24]
            # A discovered tool runs through tool_invoke: its step is the tool it ran, as it was live, so
            # its card (a video edit, a video project) still shows after a reload.
            raw_name, args = raw_call.get("name"), raw_call.get("args")
            if raw_name == "tool_invoke" and isinstance(args, dict) and args.get("name"):
                raw_name = args["name"]
            name = canonical_tool_name(raw_name)
            group_name, group_kind = canonical_group(name)
            group_key = (group_name, group_kind)
            supplied_group = _identifier(
                raw_call.get("group_id"), "group_id", required=False
            )
            if group_key not in grouped_ids:
                grouped_ids[group_key] = supplied_group or call_id
                grouped_orders[group_key] = len(grouped_orders)
            elif supplied_group and supplied_group != grouped_ids[group_key]:
                raise ValueError("trace_group_conflict")
            projected = {
                "call_id": call_id,
                "item_id": _identifier(
                    raw_call.get("item_id"), "item_id", required=False
                )
                or call_id,
                "group_id": grouped_ids[group_key],
                "call_order": call_order,
                "group_order": grouped_orders[group_key],
                "tool_name": name,
                "app": app_of_tool(raw_call.get("name"), raw_call.get("args"), known_apps, words=True),
                "safe_input": safe_tool_input(raw_call.get("args")),
                "args": raw_call.get("args"),
                "media_prompt": media_prompt(raw_name, raw_call.get("media_prompt")),
                "parent_id": parent_id,
                "parent_output_index": len(output) - 1,
                "record_index": record_index,
                "result": None,
                "result_row": None,
            }
            calls.setdefault(saved_id, []).append(projected)
            parent_calls.setdefault(parent_id, []).append(projected)
            call_order += 1

    for record_index, (record, row) in enumerate(zip(records, output)):
        if str(row.get("role") or "") != "tool":
            continue
        # These fields are checkpoint-reader inputs to the reviewed trace
        # projection, not members of the public TranscriptRow. Consume them
        # from every tool row, including one whose call is older than this
        # window, so the closed wire record never fails validation on reload.
        carried = {field_name: row.pop(field_name)
                   for field_name in ("status", "error", "ok", "media", "media_error") if field_name in row}
        refused = str(row.pop("refused", "") or "")
        call_id = str(row.get("tool_call_id") or "").strip()
        before = [call for call in calls.get(call_id, []) if int(call["record_index"]) < record_index]
        call = next((call for call in before if call["record_index"] == before[-1]["record_index"]
                     and call["result"] is None), None)
        if call is None:
            continue
        row["trace_parent_id"] = call["parent_id"]
        result: dict[str, Any] = {
            "name": call["tool_name"],
            "content": _row_text(row),
            **carried,
        }
        call["result"] = result
        call["result_row"] = row
        call["refused"] = refused

    later_turns = [
        index for index, row in enumerate(output)
        if str(row.get("role") or "") in {"user", "assistant"}
    ]
    for parent_id, projected_calls in parent_calls.items():
        items: list[TraceItem] = []
        for call in projected_calls:
            if call["result"] is None and any(index > call["record_index"] for index in later_turns):
                call["result"] = {"name": call["tool_name"], "content": "", "status": "cancelled"}
            result_row = call["result_row"] or {}
            result_message_id = str(result_row.get("message_id") or "").strip()
            content_ref = str(result_row.get("content_ref") or result_message_id).strip()
            items.append(
                build_trace_item(
                    item_id=call["item_id"],
                    group_id=call["group_id"],
                    call_id=call["call_id"],
                    call_order=call["call_order"],
                    group_order=call["group_order"],
                    tool_name=call["tool_name"],
                    result=call["result"],
                    result_message_id=result_message_id,
                    pending=call["result"] is None,
                    external_outcome=str(result_row.get("external_outcome") or ""),
                    content_ref=content_ref,
                    safe_input=call["safe_input"],
                    app=call["app"],
                    media_prompt=call["media_prompt"],
                    args=call["args"],
                    refused=call.get("refused", ""),
                )
            )
        parent_index = int(projected_calls[0]["parent_output_index"])
        if output[parent_index].get("id") != parent_id:
            raise ValueError("trace_parent_conflict")
        output[parent_index]["traces"] = [
            public_trace_group(group) for group in group_trace_items(items)
        ]
    return output
