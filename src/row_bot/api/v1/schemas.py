"""Canonical wire DTOs. Generated clients derive from these closed commands."""

from __future__ import annotations

from typing import Annotated, Any, Literal, Union
from uuid import UUID

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    create_model,
    model_validator,
)

from row_bot.application.attachments import MAX_ATTACHMENT_BYTES
from row_bot.application.media_sizes import MAX_MEDIA_PIXELS
from row_bot.application.live_updates import Topic as LiveTopic

OpaqueId = Annotated[
    str, StringConstraints(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9:_-]+$")
]
Reference = Annotated[
    str, StringConstraints(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9:_-]+$")
]
Revision = Annotated[str, StringConstraints(pattern=r"^(0|[1-9][0-9]{0,19})$")]


def _approval_level(value: Any) -> Any:
    """An older client's or stored approval level in today's words: "allow_all" is reviewed "auto".

    Anything that is not a known level is left as it is, so validation refuses it.
    """
    if isinstance(value, str) and value != "inherit":
        from row_bot.approval_policy import known_approval_mode

        return known_approval_mode(value) or value
    return value


# Block, Ask ("approve"), Auto (model-reviewed) and Hands-off.
ApprovalLevel = Annotated[Literal["block", "approve", "auto", "full"], BeforeValidator(_approval_level)]
ProfileApprovalLevel = Annotated[
    Literal["inherit", "block", "approve", "auto", "full"], BeforeValidator(_approval_level)
]
PROTOCOL_VERSION = "1.0"
JSON_LIMIT = 256 * 1024
EVENT_LIMIT = 64 * 1024


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ModelSelection(WireModel):
    provider_id: OpaqueId
    model_ref: Annotated[str, StringConstraints(min_length=1, max_length=256)]


class WriteTarget(WireModel):
    binding_id: OpaqueId
    resource_id: OpaqueId
    kind: Literal["artifact", "workspace"]
    binding_revision: Revision
    resource_revision: str = Field(min_length=1, max_length=128)


class ReasoningSelectionValue(WireModel):
    kind: Literal["provider_default", "effort", "on", "off", "budget"]
    effort: str | None = Field(default=None, min_length=1, max_length=80)
    budget: int | None = Field(default=None, ge=1, le=2147483647)

    @model_validator(mode="after")
    def selection_fields(self) -> ReasoningSelectionValue:
        if (self.kind == "effort") != (self.effort is not None):
            raise ValueError("Only an effort selection requires an effort value.")
        if (self.kind == "budget") != (self.budget is not None):
            raise ValueError("Only a budget selection requires a budget value.")
        return self


class ReasoningControl(WireModel):
    model_ref: str = Field(min_length=1, max_length=256)
    capability_revision: str = Field(min_length=1, max_length=128)
    selection: ReasoningSelectionValue


class ReasoningChoice(WireModel):
    selection: ReasoningSelectionValue
    label: str = Field(max_length=160)


class ReasoningView(WireModel):
    model_ref: str = Field(max_length=256)
    capability_revision: str = Field(max_length=128)
    available: bool
    selection: ReasoningSelectionValue
    choices: list[ReasoningChoice] = Field(max_length=32)
    supports_budget: bool
    budget_min: int = Field(ge=0)
    budget_max: int = Field(ge=0)
    stale: bool


class ConversationControls(WireModel):
    model_selection: ModelSelection | None = None
    runtime_mode: Literal["agent", "chat_only"] = "agent"
    profile_id: str = Field(default="", max_length=128)
    approval_mode: ApprovalLevel = "approve"
    reasoning: ReasoningControl | None = None


class ConversationControlsPayload(ConversationControls):
    """The chat's controls as the person sets them. ``confirm_full_autonomy``: they turned Hands-off on
    in its one-time dialog (needed the first time on this install)."""

    confirm_full_autonomy: bool = False


class ConversationApprovalView(WireModel):
    """What the chat's approval control needs to offer Hands-off."""

    # The person turned Hands-off on once on this install: no dialog again.
    full_autonomy_confirmed: bool
    # False where other people share the conversation (a channel thread): Auto at most.
    full_autonomy_available: bool
    # The level the chat's agent works on at most, whatever the chat's own; None when it follows the chat's.
    agent_level: Literal["block", "approve", "auto", "full"] | None = None


class ConversationAppPayload(WireModel):
    """Switch one ready app on or off for this chat; turns only ever narrow what the profile allows."""
    item_id: str = Field(min_length=1, max_length=512)
    on: bool


class ConversationSkillPayload(WireModel):
    action: Literal["activate", "remove", "reset"]
    composer_revision: str = Field(min_length=1, max_length=128)
    skill_id: str = Field(default="", max_length=256)

    @model_validator(mode="after")
    def valid_skill_action(self) -> ConversationSkillPayload:
        if self.action in {"activate", "remove"} and not self.skill_id:
            raise ValueError("A skill is required for this action")
        if self.action == "reset" and self.skill_id:
            raise ValueError("Reset does not accept a skill")
        return self


class TappedChoice(WireModel):
    """The reply whose button the person tapped, and the button's label (F3)."""
    message_id: str = Field(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9:_.-]+$")
    label: str | None = Field(default=None, min_length=1, max_length=40)


class SurfaceAction(WireModel):
    """The person pressed a button on a surface a reply drew: the reply, the surface, the button's action
    name and its context, resolved from the surface's data. Row-Bot writes the message from the surface
    itself; the action and its context keys must be ones the surface declares."""
    message_id: str = Field(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9:_.-]+$")
    surface_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.:-]{1,64}$")
    source_component_id: str = Field(min_length=1, max_length=64)
    context: dict[str, Any] = Field(default_factory=dict, max_length=32)


class VideoPanelRequest(WireModel):
    """The Video panel's request sent as the person's message (C1): a comment on a storyboard card, a swap of its
    footage, a new take, or making a storyboard whose footage Row-Bot makes first."""
    action: Literal["comment", "swap", "new_take", "make"]


class SubmitPayload(WireModel):
    submission_id: UUID
    text: Annotated[str, StringConstraints(min_length=1, max_length=200000)]
    attachment_refs: list[Reference] = Field(default_factory=list, max_length=32)
    model_selection: ModelSelection
    write_targets: list[WriteTarget] | None = Field(default=None, max_length=2)
    # Retry: the last turn is set aside first when it is this same message, so it runs again in place.
    retry: bool = False
    # Send a page's decisions (N5): the person's click; Row-Bot writes the message from the page itself.
    page_id: str | None = Field(default=None, pattern=r"^page-[0-9a-f]{8}$")
    # A reply button's tap (F3): the reply that offered it. The text is the button's words, the person's own.
    tapped_choice: TappedChoice | None = None
    # A press on a surface's button (generative UI): the agent reads A2UI's action message, never as approval.
    surface_action: SurfaceAction | None = None
    # The Video panel's request (C1): which of its buttons sent the person's words.
    video_panel: VideoPanelRequest | None = None
    # A product card's Buy press (J7): Row-Bot fills the shop's basket and stops before paying.
    buy_press: bool = False
    # The sending device's IANA zone ("Europe/London"): "local time" in this turn means it (M10).
    time_zone: str | None = Field(default=None, max_length=64)
    # The most this turn may run at: the level of the chat it is sent for, from the Row-Bot that made this sandbox.
    # It only ever narrows the conversation's own.
    level_limit: Literal["block", "approve", "auto", "full"] | None = None


class RenamePayload(WireModel):
    title: Annotated[str, StringConstraints(min_length=1, max_length=256)]


class CreatePayload(WireModel):
    title: Annotated[str, StringConstraints(min_length=1, max_length=256)] = (
        "New conversation"
    )
    agent_profile_id: str = Field(default="", max_length=256)
    # Incognito from the start (N11): nothing in it is read for memory.
    incognito: bool = False
    # Started in a project (5.6).
    project_id: str = Field(default="", max_length=128, pattern=r"^[A-Za-z0-9:_-]*$")
    # The project's coordinator (5.6 P9): the one it has already, or this new chat.
    coordinator: bool = False


class PinPayload(WireModel):
    pinned: bool


class IncognitoPayload(WireModel):
    """Turn incognito on or off for a conversation (N11)."""

    incognito: bool


class EmptyPayload(WireModel):
    pass


class DeletePayload(WireModel):
    # Keep it restorable while the client offers Undo (B343).
    undo: bool = False


class ForkPayload(WireModel):
    """A new conversation from an earlier message (B5); the original is never changed.

    "edit" (Edit and resend): *at_message_id* is the person's message, and the new conversation holds what came
    before it; the client then sends the edited text there. "fork" (Fork from here): it is a reply, and the new
    conversation holds everything up to the end of its turn.
    """

    at_message_id: str = Field(min_length=1, max_length=256)
    mode: Literal["edit", "fork"]


ConversationAction = Literal[
    "conversation.rename", "conversation.pin", "conversation.export"
]


class ConversationActionCapability(WireModel):
    available: bool
    code: str | None = Field(max_length=128)


class ConversationActionCapabilities(WireModel):
    rename: ConversationActionCapability
    pin: ConversationActionCapability
    archive: ConversationActionCapability
    export: ConversationActionCapability


class ConversationActionSnapshot(WireModel):
    schema_version: Literal[1]
    conversation_id: OpaqueId
    revision: Revision
    checkpoint_revision: str = Field(max_length=128)
    title: str = Field(max_length=256)
    pinned: bool
    capabilities: ConversationActionCapabilities


class ConversationActionRenameFields(WireModel):
    title: str = Field(min_length=1, max_length=120)


class ConversationActionPinFields(WireModel):
    pinned: bool


class ConversationActionExportFields(WireModel):
    format: Literal["markdown", "pdf"] | None = None


class ConversationActionExportReviewFields(WireModel):
    title: str = Field(max_length=256)
    format: Literal["pdf"] | None = None


CONVERSATION_ACTION_REVIEW_PAYLOADS = {
    "conversation.rename": ConversationActionRenameFields,
    "conversation.pin": ConversationActionPinFields,
    "conversation.export": ConversationActionExportFields,
}


class ConversationActionReviewRequest(WireModel):
    type: ConversationAction
    expected_revision: Revision
    payload: dict

    @model_validator(mode="after")
    def typed_payload(self) -> ConversationActionReviewRequest:
        self.payload = (
            CONVERSATION_ACTION_REVIEW_PAYLOADS[self.type]
            .model_validate(self.payload)
            .model_dump(mode="json")
        )
        return self

    @classmethod
    def model_json_schema(cls, **kwargs: Any) -> dict:
        return _variant_schema(cls, CONVERSATION_ACTION_REVIEW_PAYLOADS, **kwargs)


class ConversationActionReview(WireModel):
    schema_version: Literal[1]
    conversation_id: OpaqueId
    action: ConversationAction
    revision: Revision
    checkpoint_revision: str = Field(max_length=128)
    fields: dict
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    summary: str = Field(max_length=512)
    disclosures: list[str] = Field(max_length=8)
    review_id: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def typed_fields(self) -> ConversationActionReview:
        field_type = (
            ConversationActionExportReviewFields
            if self.action == "conversation.export"
            else ConversationActionRenameFields
            if self.action == "conversation.rename"
            else ConversationActionPinFields
        )
        self.fields = field_type.model_validate(self.fields).model_dump(mode="json")
        return self


class ConversationActionCommandBase(WireModel):
    checkpoint_revision: str = Field(max_length=128)
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    review_id: str = Field(min_length=1, max_length=128)


class ConversationActionRenamePayload(ConversationActionCommandBase):
    title: str = Field(min_length=1, max_length=120)


class ConversationActionPinPayload(ConversationActionCommandBase):
    pinned: bool


class ConversationActionExportPayload(ConversationActionCommandBase):
    export_title: str = Field(max_length=256)
    export_format: Literal["markdown", "pdf"] | None = None


CONVERSATION_ACTION_COMMAND_PAYLOADS = {
    "conversation.rename": ConversationActionRenamePayload,
    "conversation.pin": ConversationActionPinPayload,
    "conversation.export": ConversationActionExportPayload,
}


class ConversationActionCommand(WireModel):
    command_id: UUID
    client_session_id: UUID
    type: ConversationAction
    expected_revision: Revision
    payload: dict

    @model_validator(mode="after")
    def typed_payload(self) -> ConversationActionCommand:
        self.payload = (
            CONVERSATION_ACTION_COMMAND_PAYLOADS[self.type]
            .model_validate(self.payload)
            .model_dump(mode="json")
        )
        return self

    @classmethod
    def model_json_schema(cls, **kwargs: Any) -> dict:
        return _variant_schema(cls, CONVERSATION_ACTION_COMMAND_PAYLOADS, **kwargs)


class ConversationActionConversation(WireModel):
    conversation_id: OpaqueId
    revision: Revision
    title: str = Field(max_length=256)
    pinned: bool


class ConversationActionExport(WireModel):
    attachment_ref: Reference
    file_name: str = Field(max_length=120, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._-]*\.(md|pdf)$")
    size_bytes: int = Field(ge=0, le=8 * 1024 * 1024)
    checkpoint_revision: str = Field(max_length=128)


class ConversationActionReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial", "rejected"]
    code: str | None = Field(default=None, max_length=128)
    action: ConversationAction
    conversation: ConversationActionConversation | None = None
    export: ConversationActionExport | None = None


class BrowserTab(WireModel):
    """One of a conversation's tabs in Row-Bot's browser."""
    id: str = Field(pattern=r"^t[0-9]{1,6}$")
    title: str = Field(max_length=160)
    url: str = Field(max_length=2048)
    active: bool


class BrowserDemoSummary(WireModel):
    """Show Row-Bot how (C3) in the pane's line: whether the person's steps are being recorded."""
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    status: Literal["recording", "stopped"]
    ended: Literal["", "done", "step_limit", "time_limit"]
    steps: int = Field(ge=0, le=200)
    elapsed_seconds: float = Field(ge=0, le=100_000)


class BrowserDemoStep(WireModel):
    """One recorded step: the page, the control and, for typing, an example value (never a secret's)."""
    id: int = Field(ge=1, le=1_000_000)
    at: float = Field(ge=0, le=100_000)
    kind: Literal["open", "click", "type", "key", "back", "forward", "reload", "tab"]
    text: str = Field(max_length=600)
    site: str = Field(max_length=253)
    path: str = Field(max_length=200)
    title: str = Field(max_length=200)
    value: str = Field(max_length=300)
    secret: Literal["", "password", "code", "card", "sensitive", "sign_in", "hidden"]
    secret_text: str = Field(max_length=120)
    always: bool
    input: bool
    unsafe: bool
    narration: str = Field(max_length=2000)


class BrowserDemoView(WireModel):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    status: Literal["recording", "stopped"]
    ended: Literal["", "done", "step_limit", "time_limit"]
    elapsed_seconds: float = Field(ge=0, le=100_000)
    max_steps: int = Field(ge=1, le=1000)
    max_seconds: int = Field(ge=1, le=100_000)
    narrated: bool
    steps: list[BrowserDemoStep] = Field(max_length=200)


class BrowserDemoNarration(WireModel):
    """Whether narration can be transcribed on this computer (a local speech model)."""
    ready: bool
    code: Literal["", "narration_no_model", "narration_unavailable"]


class BrowserDemoPage(WireModel):
    conversation_id: OpaqueId
    demo: BrowserDemoView | None
    narration: BrowserDemoNarration | None = None


class BrowserDemoAlways(WireModel):
    """"Always this": keep one typed value as it is in the skill, instead of making it an input."""
    always: bool


class BrowserPaneState(WireModel):
    """What the Browser pane shows for one conversation: never page content or field values."""
    schema_version: Literal[1]
    conversation_id: OpaqueId
    status: Literal["stopped", "starting", "running", "crashed"]
    # What Row-Bot is doing on the page now ("Clicking button \"Next\""), and what it waits on.
    acting: str = Field(max_length=160)
    # Where that action aims on the page, in CSS pixels (x, y, width, height); the pane rings it.
    target: list[float] | None = Field(default=None, min_length=4, max_length=4)
    waiting: str = Field(max_length=160)
    url: str = Field(max_length=2048)
    title: str = Field(max_length=160)
    site: str = Field(max_length=253)
    loading: bool
    # The page asks for something only the person types: a password, a one-time code or card details.
    sign_in: Literal["", "password", "code", "card"]
    recording: bool
    tabs: list[BrowserTab] = Field(max_length=32)
    revision: int = Field(ge=0)
    demo: BrowserDemoSummary | None = None


class BrowserFrame(WireModel):
    """One live picture of the page (a JPEG) and the page's size in CSS pixels."""
    seq: int = Field(ge=0)
    css_width: float = Field(ge=0, le=100_000)
    css_height: float = Field(ge=0, le=100_000)
    image_base64: str = Field(min_length=1, max_length=8_000_000)


class BrowserInputEvent(WireModel):
    """The person's mouse, wheel or key in the pane, in the page's CSS pixels; ``copy`` reads the selection and
    ``paste`` pastes text as the page's own paste."""
    type: Literal["mouse", "key", "text", "paste", "copy"]
    action: Literal["move", "down", "up", "wheel", ""] = ""
    x: float = Field(default=0, ge=-10_000, le=100_000)
    y: float = Field(default=0, ge=-10_000, le=100_000)
    dx: float = Field(default=0, ge=-100_000, le=100_000)
    dy: float = Field(default=0, ge=-100_000, le=100_000)
    button: Literal["left", "right", "middle"] = "left"
    clicks: int = Field(default=1, ge=1, le=3)
    key: str = Field(default="", max_length=32)
    text: str = Field(default="", max_length=65_536)

    @model_validator(mode="after")
    def complete(self) -> BrowserInputEvent:
        if self.type == "mouse" and self.action not in {"move", "down", "up", "wheel"}:
            raise ValueError("A mouse event moves, presses, releases or turns the wheel.")
        if self.type == "key" and (self.action not in {"down", "up"} or not self.key):
            raise ValueError("A key event presses or releases one named key.")
        if self.type in {"text", "paste"} and not self.text:
            raise ValueError("A text or paste event has text.")
        if any(ord(character) < 32 and character not in "\t\n" for character in self.key + self.text):
            raise ValueError("Control characters aren't keys or text.")
        return self


class BrowserInput(WireModel):
    events: list[BrowserInputEvent] = Field(min_length=1, max_length=64)


class BrowserInputResult(WireModel):
    status: Literal["ok", "no_page"]
    # What a ``copy`` event read from the page (the selection), for the person's clipboard.
    copied: str = Field(default="", max_length=65_536)


class BrowserPaneAction(WireModel):
    """The pane's own controls: the address bar, Back, Forward, Reload, tabs and Restart."""
    action: Literal[
        "navigate", "back", "forward", "reload", "stop_loading", "new_tab", "switch_tab", "close_tab", "restart",
    ]
    url: str = Field(default="", max_length=8192)
    tab: str = Field(default="", pattern=r"^(t[0-9]{1,6})?$")


class BrowserSite(WireModel):
    """A site with saved sign-ins (cookies) in Row-Bot's browser."""
    site: str = Field(min_length=1, max_length=253)
    cookies: int = Field(ge=0)


class BrowserSitePage(WireModel):
    items: list[BrowserSite] = Field(max_length=2000)


class BrowserSitesClear(WireModel):
    """Sign out of one site, or every site (no site)."""
    site: str | None = Field(default=None, min_length=1, max_length=253)


class BrowserSitesCleared(WireModel):
    cleared: int = Field(ge=0)
    items: list[BrowserSite] = Field(max_length=2000)


# A 64-hex revision (computer use's card state).
BrowserRevision = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

ComputerUseAction = Literal["computer_use.stop", "computer_use.show_again"]


class ComputerUseProblem(WireModel):
    """Why computer use couldn't start in this conversation, and how to fix it."""

    message: str = Field(max_length=240)
    fix: str = Field(max_length=240)
    # Setup isn't finished (turning it on, Cua's install, a Mac permission): the step shows the setup steps.
    setup: bool = False


class ComputerUseSnapshot(WireModel):
    """The conversation's computer use step: the app, what Row-Bot is doing, Stop."""

    schema_version: Literal[1]
    conversation_id: OpaqueId
    revision: BrowserRevision
    # A session belongs to this conversation.
    active: bool
    # Paused: the person is using the computer (on their own, or doing a step Row-Bot asked for); Row-Bot goes
    # on by itself once they stop.
    state: Literal["working", "paused", "waiting_approval", "stopped"]
    app: str = Field(max_length=120)
    window: str = Field(max_length=200)
    doing: str = Field(max_length=200)
    has_picture: bool
    problem: ComputerUseProblem | None
    can_stop: bool


class ComputerUsePreview(WireModel):
    """The latest picture, from memory only; never stored or cached."""

    schema_version: Literal[1]
    conversation_id: OpaqueId
    revision: BrowserRevision
    state: Literal["available", "waiting", "hidden", "inactive"]
    mime_type: Literal["image/png", "image/jpeg"] | None = None
    image_base64: str | None = Field(default=None, max_length=2_000_000)


class ComputerUseCommand(WireModel):
    command_id: UUID
    client_session_id: UUID
    type: ComputerUseAction


class ComputerUseReceipt(WireModel):
    schema_version: Literal[1]
    command_id: UUID
    action: ComputerUseAction
    conversation_id: OpaqueId
    status: Literal["completed", "partial", "rejected"]
    code: str | None = Field(max_length=128)
    computer_use: ComputerUseSnapshot | None


PresenceCoordinate = Annotated[float, Field(ge=-1_000_000, le=1_000_000)]


class PresenceEvent(WireModel):
    """Buddy's stage, on this computer only: what Row-Bot is doing and about to do, in screen coordinates.

    ``state`` events carry the pill's words, the app and its window's box (and the point an approval waits
    on); ``point``, ``type`` and ``carry`` come before the input they announce; ``caption``, ``card`` and
    ``annotate`` are what Row-Bot shows beside a window; ``clear`` takes everything but the state away. ``lapse``
    takes teach marks away until the person asks to see them again, and ``replay`` walks them from the first.
    """

    schema_version: Literal[1]
    seq: int = Field(ge=1)
    kind: Literal["state", "point", "type", "carry", "caption", "card", "annotate", "clear", "lapse", "replay"]
    state: Literal["listening", "thinking", "acting", "paused", "waiting", "done"] | None = None
    conversation_id: str = Field(default="", max_length=256)
    label: str = Field(default="", max_length=80)
    app: str = Field(default="", max_length=80)
    why: str = Field(default="", max_length=80)
    text: str = Field(default="", max_length=200)
    title: str = Field(default="", max_length=80)
    body: str = Field(default="", max_length=280)
    shape: Literal["circle", "arrow", "box", "label"] | None = None
    x: PresenceCoordinate | None = None
    y: PresenceCoordinate | None = None
    rect: list[PresenceCoordinate] | None = Field(default=None, min_length=4, max_length=4)
    points: list[list[PresenceCoordinate]] | None = Field(default=None, max_length=16)
    # A point that has landed: what Row-Bot said it was about to do is done.
    done: bool = False
    # A state's window: where it shows something (boxes only), so notes go to empty space first.
    busy: list[list[PresenceCoordinate]] | None = Field(default=None, max_length=160)


class StopPayload(WireModel):
    generation_id: OpaqueId | None = None


class EntitySummary(WireModel):
    id: OpaqueId
    entity_type: str = Field(max_length=64)
    subject: str = Field(max_length=256)
    description: str = Field(max_length=1000)
    updated_at: str = Field(max_length=64)
    truncated: bool
    saved_state: Literal["saved"]
    semantic_state: Literal["unknown"]


class DocumentProject(WireModel):
    id: OpaqueId
    name: str = Field(max_length=256)


class DocumentSummary(WireModel):
    id: OpaqueId
    name: str = Field(max_length=256)
    status: str = Field(max_length=64)
    stage: str = Field(max_length=64)
    record_state: Literal["saved", "job_only", "record_only", "partial", "removed"]
    index_current: int | None = Field(ge=0, le=9007199254740991)
    index_total: int | None = Field(ge=0, le=9007199254740991)
    extraction_current: int | None = Field(ge=0, le=9007199254740991)
    extraction_total: int | None = Field(ge=0, le=9007199254740991)
    updated_at: str = Field(max_length=64)
    truncated: bool
    searchability: Literal["unknown"]
    error_code: str | None = Field(default=None, max_length=64, pattern=r"^[a-z0-9_]+$")
    # The open projects that use it (5.6 Projects P4).
    projects: list[DocumentProject] = Field(default_factory=list, max_length=10000)
    # A reviewed upload waiting, paused, for the person to start reading it (5.6 Projects P4).
    waiting: bool = False
    # The upload it came in, so Knowledge › Documents can read it again from its row (C1).
    batch_id: OpaqueId | None = None


class EntitySummaryPage(WireModel):
    schema_version: Literal[1]
    revision: str = Field(min_length=64, max_length=64)
    items: list[EntitySummary] = Field(max_length=100)
    total: int | None = Field(ge=0)
    next_cursor: str | None = Field(max_length=1024)
    availability: Literal["available", "missing", "unavailable"]


class KnowledgeRelationPreview(WireModel):
    relation_type: str = Field(max_length=64)
    direction: Literal["incoming", "outgoing"]
    peer_id: OpaqueId
    peer_subject: str = Field(max_length=256)


class KnowledgeEntityDetail(WireModel):
    schema_version: Literal[1]
    availability: Literal["available", "missing", "unavailable"]
    id: str = Field(max_length=128)
    revision: str = Field(max_length=64)
    entity_type: str = Field(max_length=64)
    subject: str = Field(max_length=256)
    description: str = Field(max_length=32768)
    status: Literal["active", "needs_review", "superseded", "archived"]
    tier: Literal["core", "semantic", "episodic", "resource"]
    source: str = Field(max_length=4096)
    source_bucket: Literal["manual", "extraction", "document", "wiki", "import", "other"]
    confidence: float | None = Field(ge=0, le=1)
    aliases: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        max_length=12
    )
    alias_count: int = Field(ge=0, le=256)
    tags: list[Annotated[str, StringConstraints(max_length=128)]] = Field(max_length=12)
    tag_count: int = Field(ge=0, le=256)
    created_at: str = Field(max_length=128)
    updated_at: str = Field(max_length=128)
    last_user_modified_at: str = Field(max_length=128)
    last_evolved_at: str = Field(max_length=128)
    last_recalled_at: str = Field(max_length=128)
    recall_count: int | None = Field(ge=0, le=9007199254740991)
    review_reason: str = Field(max_length=1024)
    superseded_by: str = Field(max_length=128)
    supersedes: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        max_length=4
    )
    source_context: list[Annotated[str, StringConstraints(max_length=512)]] = Field(
        max_length=10
    )
    evidence: list[Annotated[str, StringConstraints(max_length=256)]] = Field(
        max_length=3
    )
    evidence_count: int = Field(ge=0, le=9007199254740991)
    relations: list[KnowledgeRelationPreview] = Field(max_length=5)
    relation_count: int = Field(ge=0, le=9007199254740991)
    can_archive: bool
    can_restore: bool
    can_resolve: bool
    # The app an imported memory came from ("ChatGPT"); empty for any other source.
    source_label: str = Field(max_length=128)
    # The projects whose chats or documents taught it; empty for general memory, null while they can't be read.
    project_ids: list[OpaqueId] | None = Field(default_factory=list, max_length=10000)


class KnowledgeRecallCandidate(WireModel):
    subject: str = Field(max_length=256)
    score: float | None = Field(ge=0, le=1)


class KnowledgeRecallDecision(WireModel):
    timestamp: str = Field(max_length=128)
    outcome: Literal["used", "skipped"]
    reason: str = Field(max_length=512)
    candidate_count: int = Field(ge=0, le=2147483647)
    selected_count: int = Field(ge=0, le=2147483647)
    context_characters: int = Field(ge=0, le=2147483647)
    candidates: list[KnowledgeRecallCandidate] = Field(max_length=3)
    rejection_reasons: list[Annotated[str, StringConstraints(max_length=256)]] = Field(
        max_length=3
    )


class KnowledgeMemoryConversation(WireModel):
    # Linked only while it exists and isn't incognito; a deleted chat keeps the name the memory remembers.
    id: str = Field(pattern=r"^[A-Za-z0-9:_.-]{0,128}$")
    name: str = Field(max_length=256)
    state: Literal["present", "deleted", "private", "unknown"]


class KnowledgeMemoryDocument(WireModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{0,128}$")
    name: str = Field(max_length=256)
    state: Literal["present", "removed", "unknown"]


class KnowledgeMemoryUse(WireModel):
    timestamp: str = Field(max_length=128)
    surface: str = Field(max_length=64)
    conversation: KnowledgeMemoryConversation | None


class KnowledgeMemoryProvenance(WireModel):
    schema_version: Literal[1]
    availability: Literal["available", "missing", "unavailable"]
    entity_id: str = Field(pattern=r"^[A-Za-z0-9:_-]{0,128}$")
    revision: str = Field(max_length=64)
    origin: Literal["chat", "document", "import", "manual", "dream_cycle", "review", "wiki", "other"]
    conversation: KnowledgeMemoryConversation | None
    message_index: int | None = Field(ge=0, le=2147483647)
    document: KnowledgeMemoryDocument | None
    app_label: str = Field(max_length=128)
    project_ids: list[OpaqueId] | None = Field(max_length=10000)
    learned_at: str = Field(max_length=128)
    changed_at: str = Field(max_length=128)
    recall_count: int | None = Field(ge=0, le=9007199254740991)
    last_recalled_at: str = Field(max_length=128)
    uses_availability: Literal["available", "missing", "unavailable", "corrupt"]
    uses: list[KnowledgeMemoryUse] = Field(max_length=5)


class KnowledgeEarlierSentence(WireModel):
    sentence_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    text: str = Field(max_length=4000)


class KnowledgeEarlierText(WireModel):
    """What a copy Row-Bot kept says of a memory and the memory doesn't say any more; no sentences: nothing."""

    schema_version: Literal[1]
    entity_id: str = Field(pattern=r"^[A-Za-z0-9:_-]{0,128}$")
    written_at: str = Field(max_length=128)
    sentences: list[KnowledgeEarlierSentence] = Field(max_length=100)


class KnowledgeEarlierRequest(WireModel):
    action: Literal["add", "undo", "hide", "show"]
    sentence_ids: list[Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]] = Field(default_factory=list, max_length=100)


class KnowledgeEarlierResult(WireModel):
    # changed: the memory says something else by now, or the time for Undo is over; nothing was written.
    status: Literal["added", "undone", "hidden", "shown", "gone", "changed"]
    message: str = Field(max_length=512)


class KnowledgeUnaskedChange(WireModel):
    change_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    said: str = Field(max_length=2000)
    now: str = Field(max_length=2000)  # Empty: left out, with nothing in its place.


class KnowledgeUnaskedChanges(WireModel):
    """What a chat's last update of a memory changed though the person said nothing of it; no changes: nothing."""

    schema_version: Literal[1]
    entity_id: str = Field(pattern=r"^[A-Za-z0-9:_-]{0,128}$")
    # The chat and the step that did it.
    conversation_id: str = Field(max_length=256)
    call_id: str = Field(max_length=256)
    changes: list[KnowledgeUnaskedChange] = Field(max_length=20)


class KnowledgeUnaskedRequest(WireModel):
    action: Literal["put_back", "undo"]
    change_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class KnowledgeUnaskedResult(WireModel):
    # changed: the memory says something else by now, or the time for Undo is over; nothing was written.
    status: Literal["put_back", "undone", "gone", "changed"]
    message: str = Field(max_length=512)


class KnowledgeRecallPage(WireModel):
    schema_version: Literal[1]
    availability: Literal["available", "missing", "unavailable", "corrupt"]
    items: list[KnowledgeRecallDecision] = Field(max_length=10)


class KnowledgeMemoryChange(WireModel):
    timestamp: str = Field(max_length=128)
    action: str = Field(max_length=128)
    actor: str = Field(max_length=128)
    old_status: str = Field(max_length=64)
    new_status: str = Field(max_length=64)
    subjects: list[Annotated[str, StringConstraints(max_length=256)]] = Field(
        max_length=3
    )
    additional_subjects: int = Field(ge=0, le=100)
    reason: str = Field(max_length=512)


class KnowledgeMemoryChangePage(WireModel):
    schema_version: Literal[1]
    availability: Literal["available", "missing", "unavailable", "corrupt"]
    items: list[KnowledgeMemoryChange] = Field(max_length=20)


class DocumentSummaryPage(WireModel):
    schema_version: Literal[1]
    revision: str = Field(min_length=64, max_length=64)
    items: list[DocumentSummary] = Field(max_length=100)
    total: int | None = Field(ge=0)
    next_cursor: str | None = Field(max_length=1024)
    availability: Literal["available", "missing", "unavailable"]


class DocumentSection(WireModel):
    index: int = Field(ge=0, le=9007199254740991)
    summary: str = Field(max_length=2000)
    truncated: bool


class DocumentSectionPage(WireModel):
    schema_version: Literal[1]
    revision: str = Field(min_length=64, max_length=64)
    items: list[DocumentSection] = Field(max_length=100)
    total: int | None = Field(ge=0)
    next_cursor: str | None = Field(max_length=1024)
    availability: Literal["available", "missing", "unavailable"]


class DocumentReader(WireModel):
    model_ref: str = Field(min_length=1, max_length=512)
    provider_id: str = Field(min_length=1, max_length=128)
    # "remote" is a server the person connected, named by `connection`; "cloud" only a known cloud provider.
    execution_location: Literal["local", "remote", "cloud", "unknown"]
    connection: str = Field(default="", max_length=128)


class DocumentPassage(WireModel):
    """The words a citation points at (5.6 H5): a PDF page, or a part of another file with those beside it."""

    schema_version: Literal[1]
    page: int | None = Field(ge=1)
    # Empty when the document was read and has no such place; one that can't be read is a 503.
    text: str = Field(max_length=12_000)
    truncated: bool


class DocumentDetail(WireModel):
    """A document's page (5.6 C2): read only, its sections and facts paged."""

    schema_version: Literal[1]
    availability: Literal["available", "missing", "unavailable"]
    # None when the library has no such document.
    document: DocumentSummary | None
    extension: str = Field(max_length=16)
    size_bytes: int | None = Field(ge=0, le=9007199254740991)
    created_at: str = Field(max_length=64)
    completed_at: str = Field(max_length=64)
    # The model that read it, when its reviewed processing recorded one (5.6 and later).
    read_with: DocumentReader | None
    # The hub memory holding the summary Row-Bot wrote; empty when it has none yet.
    summary_id: str = Field(max_length=128, pattern=r"^[A-Za-z0-9:_-]*$")
    summary: str = Field(max_length=20000)
    summary_truncated: bool
    sections: DocumentSectionPage
    facts: EntitySummaryPage


class ToolCatalogRow(WireModel):
    id: str = Field(min_length=1, max_length=256)
    label: str = Field(max_length=256)
    source: Literal["core", "mcp", "plugin", "custom"]
    parent_id: str | None = Field(max_length=256)
    plugin_id: str | None = Field(max_length=256)
    server_name: str | None = Field(max_length=256)
    enabled: bool | None
    configured: bool | None
    destructive: bool | None
    requires_approval: bool | None
    runtime_state: Literal["unknown"]


class ToolCatalogSource(WireModel):
    source: Literal["core", "mcp", "plugin", "custom"]
    state: Literal["cached", "unavailable"]
    total: int | None = Field(ge=0)


class ToolCatalogPage(WireModel):
    schema_version: Literal[1]
    revision: str = Field(min_length=64, max_length=64)
    generated_at: float | None
    freshness: Literal["cached", "unavailable"]
    sources: list[ToolCatalogSource] = Field(max_length=4)
    items: list[ToolCatalogRow] = Field(max_length=100)
    total: int = Field(ge=0)
    next_cursor: str | None = Field(max_length=2048)
    truncated: bool


class SettingsChoice(WireModel):
    value: str = Field(min_length=1, max_length=128)
    label: str = Field(min_length=1, max_length=256)


class SettingsCredentialState(WireModel):
    configured: bool
    source: str = Field(max_length=64)
    fingerprint: str = Field(max_length=128)


class BuddySettingsPack(WireModel):
    pack_id: str = Field(min_length=1, max_length=128)
    name: str = Field(max_length=256)
    version: str = Field(max_length=64)
    runtime: Literal["living", "generated_still", "generated_motion_pack"]
    status: str = Field(max_length=64)
    message: str = Field(max_length=512)
    motion_clip_count: int = Field(ge=0, le=128)
    preview_available: bool
    selected: bool


class BuddySettingsSnapshot(WireModel):
    availability: Literal["available", "unavailable"]
    enabled: bool
    visible: bool
    placement: Literal["docked", "desktop"]
    collapsed: bool
    personality: str = Field(max_length=64)
    personality_description: str = Field(max_length=200)
    bubble_verbosity: Literal["quiet", "normal", "chatty"]
    hatch_prompt: str = Field(max_length=4096)
    pack_id: str = Field(min_length=1, max_length=128)
    personality_options: list[SettingsChoice] = Field(max_length=16)
    bubble_options: list[SettingsChoice] = Field(max_length=8)
    packs: list[BuddySettingsPack] = Field(max_length=128)


class VoiceRuntimeSettingsSnapshot(WireModel):
    talk_provider: str = Field(max_length=64)
    talk_model: str = Field(max_length=128)
    dictation_provider: str = Field(max_length=64)
    dictation_model: str = Field(max_length=128)
    speech_output_provider: str = Field(max_length=64)
    speech_output_model: str = Field(max_length=128)
    # Live voice's OpenAI Realtime: its model and voice.
    realtime_model: str = Field(default="gpt-realtime-2", max_length=128)
    realtime_voice: str = Field(max_length=32)
    captions_enabled: bool
    # Row-Bot Voice: how readily a pause ends the person's turn, and push to talk.
    turn_eagerness: Literal["relaxed", "normal", "eager"] = "normal"
    push_to_talk: bool = False
    # What the person speaks: a language code, or "auto" (detect it).
    speech_language: str = Field(default="auto", min_length=2, max_length=8)
    # "Hey Row-Bot" on the desktop: off until the person turns it on.
    wake_word: bool = False


class VoiceLocalSettingsSnapshot(WireModel):
    whisper_model: Literal["tiny", "base", "small", "medium"]
    whisper_installed: bool = False
    sensevoice_path_configured: bool
    runtime_state: Literal["cached_unknown"]


class KokoroLanguageVoices(WireModel):
    es: str = Field(max_length=32)
    fr: str = Field(max_length=32)
    hi: str = Field(max_length=32)
    it: str = Field(max_length=32)
    pt: str = Field(max_length=32)


class VoiceLanguageVoiceOptions(WireModel):
    language: str = Field(min_length=2, max_length=8)
    label: str = Field(max_length=64)
    options: list[SettingsChoice] = Field(max_length=16)


class VoiceLanguageNotice(WireModel):
    """An engine in use that can't understand the language chosen, or the one it keeps hearing."""

    use: Literal["talk", "dictation"]
    engine: str = Field(max_length=64)
    understands: list[str] = Field(max_length=8)
    language: str = Field(min_length=2, max_length=8)
    language_label: str = Field(max_length=64)
    # True: the language was heard often with Detect automatically; False: it is the one chosen.
    heard: bool
    alternatives: list[str] = Field(max_length=4)
    switch_field: Literal["runtime.talk_model", "runtime.dictation_model"]
    switch_value: str = Field(max_length=128)


class VoiceLanguageSnapshot(WireModel):
    options: list[SettingsChoice] = Field(max_length=64)
    # The languages the chosen voice speaks: Kokoro, or a cloud voice with its key saved.
    spoken: list[str] = Field(max_length=64)
    voice_options: list[VoiceLanguageVoiceOptions] = Field(max_length=16)
    notices: list[VoiceLanguageNotice] = Field(max_length=4)


class VoiceTtsSettingsSnapshot(WireModel):
    """Kokoro, the voice that speaks Read aloud and Talk's replies: its voice and speed."""

    installed: bool
    voice: str = Field(max_length=32)
    speed: float = Field(ge=0.5, le=2.0)
    # The voice for each other language Kokoro speaks (picked, or its preset).
    language_voices: KokoroLanguageVoices


LiveVoiceId = Literal["openai", "gemini", "grok"]
LiveVoiceTransport = Literal["openai_realtime", "gemini_live", "grok_voice"]


class LiveVoiceProvider(WireModel):
    """A Live voice option: who hears the audio, its approximate price, and whether its key is saved."""

    id: LiveVoiceId
    label: str = Field(max_length=64)
    company: str = Field(max_length=64)
    price: str = Field(max_length=64)
    price_checked: str = Field(max_length=32)
    available: bool
    reason: Literal["available", "realtime_key_missing", "host_unavailable"]
    # The front sees what the person shares on camera or screen (and is sent it).
    shares: bool = False


CloudSpeechId = Literal["deepgram", "assemblyai", "openai_transcribe", "gemini_transcribe", "elevenlabs", "cartesia",
                        "gemini_tts"]


class CloudSpeechOption(WireModel):
    """A cloud listening or speaking option for Row-Bot Voice: who gets the audio (listen) or the
    text (speak), its approximate price, and whether its key is saved (never the key)."""

    id: CloudSpeechId
    part: Literal["listen", "speak"]
    label: str = Field(max_length=64)
    company: str = Field(max_length=64)
    price: str = Field(max_length=96)
    price_checked: str = Field(max_length=32)
    key_saved: bool
    # The Voice setting that holds its key ("deepgram.credential"); None when its key is in Providers.
    key_field: str | None = Field(default=None, max_length=64)
    key: SettingsCredentialState | None = None
    # Speaking: its voices and the chosen one; how a voice can be described ("style" or "design").
    voices: list[SettingsChoice] = Field(default_factory=list, max_length=16)
    voice: str = Field(default="", max_length=64)
    describe: Literal["", "style", "design"] = ""
    description: str = Field(default="", max_length=300)
    # ElevenLabs: a voice was made from the description.
    designed: bool = False


class SayToRunPhrase(WireModel):
    """A Say to run phrase the person set on a workflow or skill, and why it does nothing now ("" when it runs)."""

    phrase: str = Field(max_length=256)
    kind: Literal["workflow", "skill"]
    item_id: OpaqueId
    name: str = Field(max_length=256)
    icon: str = Field(max_length=32)
    reason: Literal["", "say_to_run_taken", "say_to_run_end_voice", "say_to_run_answer", "say_to_run_run_control",
                    "say_to_run_filler", "say_to_run_skill_off", "say_to_run_skill_missing"] = ""


class VoiceSettingsSnapshot(WireModel):
    availability: Literal["available", "unavailable"]
    runtime: VoiceRuntimeSettingsSnapshot
    local: VoiceLocalSettingsSnapshot
    tts: VoiceTtsSettingsSnapshot
    live_providers: list[LiveVoiceProvider] = Field(max_length=8)
    cloud_speech: list[CloudSpeechOption] = Field(default_factory=list, max_length=16)
    talk_providers: list[SettingsChoice] = Field(max_length=8)
    dictation_providers: list[SettingsChoice] = Field(max_length=8)
    speech_output_providers: list[SettingsChoice] = Field(max_length=8)
    whisper_options: list[SettingsChoice] = Field(max_length=8)
    realtime_voice_options: list[SettingsChoice] = Field(max_length=16)
    tts_voice_options: list[SettingsChoice] = Field(max_length=32)
    language: VoiceLanguageSnapshot
    # Say to run: every phrase set on a workflow or skill, read-only here (each is edited on its item).
    say_to_run: list[SayToRunPhrase] = Field(default_factory=list, max_length=600)


class SettingsWorkspaceSnapshot(WireModel):
    label: str = Field(max_length=255)
    configured: bool
    exists: bool
    # The folder Row-Bot works in now, by its name ("Documents › Row-Bot" for its own; never a full path).
    in_use: str = Field(max_length=255)


class ToolSettingsResetWorkspace(WireModel):
    # Whether Start from defaults keeps the workspace folder the agent works in, and that folder after it
    # (its name, or "Documents › Row-Bot" for the default; never a full path).
    kept: bool
    folder: str = Field(max_length=512)


class SettingsToggleSnapshot(WireModel):
    available: bool
    enabled: bool | None


class SettingsShellSnapshot(SettingsToggleSnapshot):
    blocked_patterns: str = Field(max_length=4096)
    allow_data_folder: bool


class SettingsRuntimeToggleSnapshot(SettingsToggleSnapshot):
    runtime_state: str = Field(max_length=64)


class SettingsMacPermissions(WireModel):
    """The two macOS permissions computer use needs, as macOS has them now."""

    accessibility: bool
    screen_recording: bool
    # One is on, but this run of Row-Bot, started without it, can't use it: a restart finishes it.
    restart_needed: bool
    # Row-Bot has asked macOS for at least one of them.
    asked: bool
    # The macOS app restarts Row-Bot when asked (a source run can't).
    can_restart: bool
    # Another Row-Bot.app with this one's bundle id, while a grant is still missing after the ask: macOS
    # keeps one grant per bundle id, so turning Row-Bot on in the list may have allowed that copy.
    other_copy: str = ""


class SettingsComputerUseSnapshot(SettingsRuntimeToggleSnapshot):
    # Test and the macOS privacy panes open on this computer's screen: only the
    # desktop app on this computer offers them (a capability, not a permission).
    screen_actions_available: bool
    platform: Literal["windows", "macos", "unsupported"]
    system_binary_configured: bool
    status_message: str = Field(max_length=256)
    remediation: str = Field(max_length=256)
    # The one line next to Install: which Cua Driver, from where, and that its telemetry is off.
    install_note: str = Field(max_length=400)
    # On a Mac whose permissions aren't all in effect: each one, live (CU-MAC-GRANTS).
    mac_permissions: SettingsMacPermissions | None = None


class SettingsFileOperationsSnapshot(SettingsToggleSnapshot):
    selected: list[Annotated[str, StringConstraints(max_length=64)]] = Field(
        max_length=32
    )
    options: list[Annotated[str, StringConstraints(max_length=64)]] = Field(
        max_length=32
    )


class SettingsTunnelSnapshot(WireModel):
    provider: str = Field(max_length=64)
    credential: SettingsCredentialState
    # What this server process is doing now (read locally, no network).
    runtime_state: Literal["active", "failed", "idle", "not_configured", "not_checked"]
    active_count: int | None = Field(ge=0)
    last_error: str | None = Field(default=None, max_length=500)
    main_app_enabled: bool
    main_app_url: str | None = Field(max_length=512)


class SettingsRemoteAccessSnapshot(WireModel):
    listen_mode: Literal["local_only", "local_network"]
    configured_origins: list[Annotated[str, StringConstraints(max_length=256)]] = Field(
        max_length=64
    )
    host_admission_managed_externally: bool
    tailscale_state: Literal["not_checked"]


class SettingsMobileAccessSnapshot(WireModel):
    availability: Literal["available", "missing", "unavailable"]
    active_devices: int = Field(ge=0)
    active_sessions: int = Field(ge=0)


class SettingsLoggingSnapshot(WireModel):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"]
    directory_available: bool


class HostTrial(WireModel):
    """A host's trial server, by its memory (A4): what works there, and the host's page to upgrade."""

    note: str = Field(min_length=1, max_length=512)
    upgrade_url: str = Field(min_length=1, max_length=512)


class SettingsHostSnapshot(WireModel):
    """The company that runs this Row-Bot (H13): a reviewed entry; a link nobody confirmed is null."""

    id: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=64)
    home_url: str = Field(max_length=512)
    support_url: str | None = Field(max_length=512)
    status_url: str | None = Field(max_length=512)
    manage_url: str | None = Field(max_length=512)
    # The host's own words (R1): what runs Row-Bot there ("pod", "service") and what the host runs.
    unit: str = Field(min_length=1, max_length=32)
    runs: str = Field(min_length=1, max_length=128)
    # Whether the host installs each new version by itself, and the Updates page's line about it.
    applies_updates: bool
    updates_help: str = Field(min_length=1, max_length=512)
    # The service's own pages at the host (A2), when the host told it its IDs: its settings (memory,
    # updates) and the workspace's usage. Null otherwise.
    settings_url: str | None = Field(default=None, max_length=512)
    usage_url: str | None = Field(default=None, max_length=512)
    # Data's line about the host's own backups of the server (F3), in the host's words.
    backups_note: str | None = Field(default=None, max_length=256)
    # The host card's one step after the first answer (A3), linking usage_url.
    spending_limit_step: str | None = Field(default=None, max_length=128)
    # Only while the server has a trial's memory (A4).
    trial: HostTrial | None = None


class SettingsServerMemorySnapshot(WireModel):
    """A server's memory limit and the working set now (H12), for the host card (U5)."""

    limit_bytes: int = Field(ge=1)
    used_bytes: int = Field(ge=0)


class SystemSettingsSnapshot(WireModel):
    availability: Literal["available", "unavailable"]
    workspace: SettingsWorkspaceSnapshot
    shell: SettingsShellSnapshot
    browser: SettingsRuntimeToggleSnapshot
    computer_use: SettingsComputerUseSnapshot
    file_operations: SettingsFileOperationsSnapshot
    tunnel: SettingsTunnelSnapshot
    remote_access: SettingsRemoteAccessSnapshot
    mobile_access: SettingsMobileAccessSnapshot
    logging: SettingsLoggingSnapshot
    hosted_by: SettingsHostSnapshot | None = None
    # Null without a memory limit (the desktop), or when the use can't be read.
    memory: SettingsServerMemorySnapshot | None = None


class TrackerSettingsItem(WireModel):
    tracker_id: str = Field(min_length=1, max_length=128)
    name: str = Field(max_length=256)
    kind: str = Field(max_length=64)
    unit: str | None = Field(max_length=64)
    icon: str | None = Field(max_length=64)
    entry_count: int = Field(ge=0)
    last_event_at: str | None = Field(max_length=80)


class TrackerSettingsSnapshot(WireModel):
    availability: Literal["available", "missing", "unavailable"]
    tool_available: bool
    enabled: bool | None
    items: list[TrackerSettingsItem] = Field(max_length=128)
    total_entries: int = Field(ge=0)


class TrackerEntry(WireModel):
    at: str = Field(max_length=80)
    value: str = Field(max_length=256)
    note: str | None = Field(max_length=1024)


class TrackerEntryPage(WireModel):
    """One tracker's newest entries, newest first; `total` counts them all."""

    schema_version: Literal[1]
    tracker_id: str = Field(min_length=1, max_length=128)
    total: int = Field(ge=0)
    items: list[TrackerEntry] = Field(max_length=50)


class KnowledgeTypeCount(WireModel):
    kind: str = Field(max_length=64)
    count: int = Field(ge=0)


class KnowledgeStatusCounts(WireModel):
    active: int = Field(default=0, ge=0)
    needs_review: int = Field(default=0, ge=0)
    superseded: int = Field(default=0, ge=0)
    archived: int = Field(default=0, ge=0)


class KnowledgeSettingsSnapshot(WireModel):
    availability: Literal["available", "missing", "unavailable"]
    memory_available: bool
    memory_enabled: bool | None
    entities: int = Field(ge=0)
    relations: int = Field(ge=0)
    entity_types: list[KnowledgeTypeCount] = Field(max_length=128)
    connected_components: int = Field(ge=0)
    largest_component: int = Field(ge=0)
    isolated_entities: int = Field(ge=0)
    status_counts: KnowledgeStatusCounts = Field(default_factory=KnowledgeStatusCounts)


class WikiTidySummary(WireModel):
    """The vault's one-time naming tidy: readable articles, hashed copies moved."""

    date: str = Field(max_length=32)
    tidied: int = Field(ge=0)
    moved: int = Field(ge=0)
    folder: str = Field(max_length=512)
    review: list[Annotated[str, StringConstraints(max_length=512)]] = Field(default_factory=list, max_length=50)


class WikiOlderCopy(WireModel):
    article: str = Field(max_length=512)
    file: str = Field(max_length=128)


class WikiOlderCopies(WireModel):
    """Copies from before 5.6 with a person's own text that their article no longer has."""

    folder: str = Field(max_length=512)
    count: int = Field(ge=1)
    items: list[WikiOlderCopy] = Field(max_length=50)


class WikiKeptNote(WireModel):
    """A file with a person's own notes from a deleted memory's article. ``whole``: the memory's text is in it too,
    because Row-Bot couldn't tell the two apart."""

    id: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(max_length=256)
    folder: str = Field(max_length=512)
    file: str = Field(max_length=256)
    whole: bool


class WikiKeptNotes(WireModel):
    count: int = Field(ge=1)
    items: list[WikiKeptNote] = Field(max_length=50)


class WikiKeptNoteDeleted(WireModel):
    id: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: Literal["deleted"]


class WikiCopies(WireModel):
    schema_version: Literal[1]
    older: WikiOlderCopies | None = None
    notes: WikiKeptNotes | None = None


class WikiSettingsSnapshot(WireModel):
    availability: Literal["available", "unavailable"]
    enabled: bool
    vault_path: str = Field(max_length=4096)
    path_state: Literal["available", "missing", "not_local", "unavailable"]
    articles: int = Field(ge=0)
    conversations: int = Field(ge=0)
    tidy: WikiTidySummary | None = None


class DocumentEmbeddingSettingsSnapshot(WireModel):
    provider: Literal["local", "cloud"]
    local_model: str = Field(max_length=128)
    cloud_model: str = Field(max_length=128)
    dimension: int | None = Field(ge=1, le=100000)
    auto_unload: bool
    runtime_state: Literal["cached_unknown"]
    local_options: list[SettingsChoice] = Field(max_length=16)
    cloud_options: list[SettingsChoice] = Field(max_length=16)


class DocumentRuntimeStatus(WireModel):
    state: Literal[
        "current",
        "stale",
        "partial",
        "inactive",
        "idle",
        "loading",
        "ready",
        "cached",
        "missing",
        "pending",
        "updating",
        "failed",
        "not_checked",
        "unavailable",
    ]
    detail: str = Field(max_length=512)


class DocumentSettingsSnapshot(WireModel):
    availability: Literal["available", "unavailable"]
    embedding: DocumentEmbeddingSettingsSnapshot
    # The model picked for document processing; "" follows the conversation.
    processing_model: str = Field(default="", max_length=512)
    indexed_documents: int | None = Field(default=None, ge=0)
    active_embedding: str = Field(default="", max_length=256)
    document_vectors: DocumentRuntimeStatus = Field(
        default_factory=lambda: DocumentRuntimeStatus(
            state="unavailable",
            detail="Row-Bot couldn't read the document index.",
        )
    )
    local_runtime: DocumentRuntimeStatus = Field(
        default_factory=lambda: DocumentRuntimeStatus(
            state="unavailable",
            detail="Row-Bot couldn't check the search model.",
        )
    )
    memory_index: DocumentRuntimeStatus = Field(
        default_factory=lambda: DocumentRuntimeStatus(
            state="unavailable",
            detail="Row-Bot couldn't read the memory index.",
        )
    )


class SettingsCredentialField(SettingsCredentialState):
    label: str = Field(max_length=128)
    name: str = Field(max_length=128)
    # The tool works without this key.
    optional: bool = False
    # The service refused this key the last time it was used.
    refused: bool = False


class ToolSettingsItem(WireModel):
    tool_id: str = Field(min_length=1, max_length=256)
    label: str = Field(max_length=256)
    available: bool
    enabled: bool | None
    configured_fields: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        max_length=128
    )
    credentials: list[SettingsCredentialField] = Field(max_length=16)


class ToolSettingsSnapshot(WireModel):
    availability: Literal["available", "unavailable"]
    external_loading_mode: Literal["auto", "eager"]
    items: list[ToolSettingsItem] = Field(max_length=32)


class XAccountSummary(WireModel):
    """One connected X account (N7): its numeric ID, handle and display name, and its sign-in's state.

    The sign-in kept before 5.3, until X names it at the next check, has no ID or handle yet.
    """

    id: str = Field(pattern=r"^[0-9]{0,20}$")
    username: str = Field(pattern=r"^[A-Za-z0-9_]{0,50}$")
    name: str = Field(default="", max_length=80)
    state: Literal["not_authenticated", "connected", "invalid", "saved_unchecked", "expired", "unavailable"]


class AccountSettingsItem(WireModel):
    account_id: Literal[
        "github", "gmail", "calendar", "google_drive", "google_docs", "google_sheets", "google_tasks",
        "x", "outlook_mail", "outlook_calendar",
    ]
    enabled: bool | None
    configured: bool
    authentication_state: Literal[
        "not_configured",
        "not_authenticated",
        "connected",
        "invalid",
        "configured_unchecked",
        "saved_unchecked",
        "expired",
        "unavailable",
    ]
    credential: SettingsCredentialState | None
    operations: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        max_length=128
    )
    read_operations: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        max_length=128
    )
    post_operations: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        max_length=128
    )
    engage_operations: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        max_length=128
    )
    # The address to register with the provider for this device's sign-in,
    # shown with Copy in the account's connect sheet (parity row 45): X's
    # fixed loopback callback, or Row-Bot's public callback for X or a Google
    # Web application client when this device signs in through it.
    callback_url: str | None = Field(default=None, max_length=512)
    # Who is signed in ("you@yourdomain.com"), when the account says (Outlook's).
    address: str | None = Field(default=None, max_length=256)
    # X only (N7): each connected account, first added first. Never a token.
    x_accounts: list[XAccountSummary] = Field(default_factory=list, max_length=17)
    # Google's products only: Google last said this product's server is off in the person's project.
    server_off: bool = False


class AccountSettingsSnapshot(WireModel):
    availability: Literal["available", "unavailable"]
    github: AccountSettingsItem
    gmail: AccountSettingsItem
    calendar: AccountSettingsItem
    # Google's other products (G2), through the same Google sign-in: off until the person chooses them.
    google_drive: AccountSettingsItem
    google_docs: AccountSettingsItem
    google_sheets: AccountSettingsItem
    google_tasks: AccountSettingsItem
    x: AccountSettingsItem
    # Outlook's mail and calendar: one Microsoft sign-in through the person's own app registration.
    outlook_mail: AccountSettingsItem
    outlook_calendar: AccountSettingsItem


class GitHubAccessSnapshot(WireModel):
    schema_version: Literal[1]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    state: Literal[
        "not_configured",
        "configured_unchecked",
        "connected",
        "anonymous",
        "invalid_token",
        "rate_limited",
        "secondary_limited",
        "offline",
    ]
    # ``lent``: in a sandbox, by the Row-Bot that made it.
    credential_source: Literal["none", "environment", "github_sign_in", "keyring", "github_cli", "lent"]
    connected: bool
    anonymous_ok: bool
    cli_installed: bool
    cli_authenticated: bool
    remaining: int | None = Field(default=None, ge=0)
    retry_after_seconds: int | None = Field(default=None, ge=0, le=86400)


class GitHubAccessCommand(WireModel):
    command_id: UUID
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal["check", "cli_login", "cli_refresh", "anonymous"]


class GitHubAccessReceipt(WireModel):
    schema_version: Literal[1]
    command_id: UUID
    action: Literal["check", "cli_login", "cli_refresh", "anonymous"]
    phase: Literal["completed", "started"]
    snapshot: GitHubAccessSnapshot


GoogleProduct = Literal["gmail", "calendar", "google_drive", "google_docs", "google_sheets", "google_tasks"]


class GoogleAccountSummary(WireModel):
    """One connected Google account (EC-G4): the default first, then the others in the order they were added."""

    # Google's lasting ID for the account; "" for a default sign-in from before 5.6, which didn't say.
    id: str = Field(pattern=r"^[0-9A-Za-z_-]{0,128}$")
    address: str | None = Field(default=None, max_length=256)
    default: bool
    state: Literal["not_authenticated", "saved_unchecked", "connected", "invalid", "expired", "unavailable"]
    products: list[GoogleProduct] = Field(default_factory=list, max_length=6)


class AccountAuthSnapshot(WireModel):
    schema_version: Literal[1]
    account: Literal["google", "x", "microsoft", "github"]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    configured: bool
    # From the last check while the token files are as it left them (B263).
    state: Literal[
        "not_configured",
        "not_authenticated",
        "saved_unchecked",
        "partial",
        "connected",
        "invalid",
        "expired",
        "unavailable",
    ]
    token_files: int = Field(ge=0, le=17)
    # How a sign-in started from this device works; it differs by device, so
    # the revision leaves it out. The desktop app on the host signs in through
    # that computer's browser and a loopback address; another device opens the
    # provider's page itself, which returns to Row-Bot's one public HTTPS address.
    # Microsoft signs in from another device with a code entered on its own page.
    sign_in: Literal["this_computer", "link", "paste", "device", "unavailable"]
    sign_in_blocker: (
        Literal["public_address_required", "redirect_not_listed"]
        | None
    ) = None
    # Who is signed in ("you@yourdomain.com", or GitHub's login), when the account says (Microsoft's, GitHub's).
    address: str | None = Field(default=None, max_length=256)
    # Which app the account signs in with: Row-Bot's or the person's own (Microsoft's, O1; GitHub's is Row-Bot's).
    app: Literal["row_bot", "own"] | None = None
    # When Google said its sign-in ends (ISO, UTC): a client in Testing. None when it said nothing.
    sign_in_ends_at: str | None = Field(default=None, max_length=40)
    # The Google products the sign-in allows (Google's only).
    products: list[GoogleProduct] = Field(default_factory=list, max_length=6)
    # Every connected Google account, the default first (Google's only; one entry with one account).
    google_accounts: list[GoogleAccountSummary] = Field(default_factory=list, max_length=8)


class AccountAuthCommand(WireModel):
    command_id: UUID
    account: Literal["google", "x", "microsoft", "github"]
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal["import_credentials", "check", "start", "disconnect", "make_default"]
    confirmed: bool = False
    credentials_json: str = Field(default="", max_length=65536)
    # X's disconnect removes one account (N7): its numeric ID ("" is the sign-in from before 5.3 not yet named).
    x_account: str = Field(default="", pattern=r"^[0-9]{0,20}$")
    # Google's start: the products to sign in for (empty keeps what is allowed now).
    products: list[GoogleProduct] = Field(default_factory=list, max_length=6)
    # Google's disconnect: keep the memories saved from Google's data (A1; they are deleted unless kept).
    keep_memories: bool = False
    # Google's start: add another Google account (Google shows its account chooser) instead of signing in again.
    add_account: bool = False
    # Google's disconnect, check and make_default: the account's ID ("" is the default account).
    google_account: str = Field(default="", pattern=r"^[0-9A-Za-z_-]{0,128}$")


class AccountAuthReceipt(WireModel):
    schema_version: Literal[1]
    command_id: UUID
    account: Literal["google", "x", "microsoft", "github"]
    action: Literal["import_credentials", "check", "start", "disconnect", "make_default"]
    phase: Literal["running", "cancel_requested", "cancelled", "completed", "failed"]
    message: str = Field(max_length=256)
    snapshot: AccountAuthSnapshot
    # The provider's sign-in page for this device's browser, while a sign-in
    # through Row-Bot's public address waits for its callback.
    authorization_url: str | None = Field(default=None, max_length=8192)
    # While a Microsoft sign-in from another device waits: the code to enter on Microsoft's page, and
    # the seconds it still works.
    device_code: PlanDeviceCode | None = None
    expires_in: int | None = Field(default=None, ge=0, le=3600)


class UtilitySettingsItem(WireModel):
    utility_id: str = Field(min_length=1, max_length=128)
    label: str = Field(max_length=256)
    description: str = Field(max_length=2048)
    available: bool
    enabled: bool | None


class UtilitySettingsSnapshot(WireModel):
    availability: Literal["available", "unavailable"]
    items: list[UtilitySettingsItem] = Field(max_length=32)


class SettingsPluginSummaryItem(WireModel):
    plugin_id: OpaqueId
    name: str = Field(max_length=256)
    version: str = Field(max_length=64)
    enabled: bool
    health: str = Field(max_length=64)


class SettingsPluginSummary(WireModel):
    availability: Literal["available", "unavailable"]
    total: int = Field(ge=0)
    installed: int = Field(ge=0)
    enabled: int = Field(ge=0)
    items: list[SettingsPluginSummaryItem] = Field(max_length=50)


class IdentitySettingsSnapshot(WireModel):
    name: str = Field(min_length=1, max_length=128)
    personality: str = Field(max_length=200)
    personality_max_length: Literal[200]
    self_improvement_enabled: bool


class DreamCycleSettingsSnapshot(WireModel):
    enabled: bool
    window_start: int = Field(ge=0, le=23)
    window_end: int = Field(ge=0, le=23)
    last_run: str | None = Field(max_length=80)
    last_summary: str = Field(max_length=2048)


class UpdateSettingsSnapshot(WireModel):
    current_version: str = Field(max_length=64)
    channel: Literal["stable", "beta"]
    last_check: str | None = Field(max_length=80)
    last_success: str | None = Field(max_length=80)
    runtime_state: Literal["cached"]


class MigrationSettingsSnapshot(WireModel):
    available: bool
    sources: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        max_length=16
    )


class PreferenceSettingsSnapshot(WireModel):
    availability: Literal["available", "unavailable"]
    identity: IdentitySettingsSnapshot
    window_mode: Literal["native", "browser"]
    # Desktop notifications and their sounds on the computer running Row-Bot.
    desktop_notifications: bool = True
    # Keep the computer awake while Row-Bot keeps going and it is plugged in (5.6 K3).
    keep_awake: bool = True
    # Go back to the request once and check a larger job before the answer goes out (5.6, ``final_check``).
    check_larger_jobs: bool = True
    dream_cycle: DreamCycleSettingsSnapshot
    updates: UpdateSettingsSnapshot
    migration: MigrationSettingsSnapshot


class LearningSourcesSnapshot(WireModel):
    my_chats: bool
    workflows_and_goals: bool
    past_chats: bool


class LearningSettingsSnapshot(WireModel):
    """Learning's saved settings (Settings › Learning)."""

    availability: Literal["available", "unavailable"]
    enabled: bool
    # On but paused: nothing new is recorded, tested or trained.
    paused: bool
    sources: LearningSourcesSnapshot
    apply_mode: Literal["ask_first", "automatic"]
    # Tokens a month (0: no Learning model calls); null: no limit, its spending still shows.
    monthly_token_limit: int | None = Field(ge=0, le=1_000_000_000)
    # Practice, the quick question and the strategy trials (O195).
    experimental: bool
    train_in_quiet_hours: bool
    train_where: Literal["this_computer", "hugging_face"]
    # Learning data is on this computer (kept after Learning is turned off).
    has_data: bool


SettingsMutationPage = Literal[
    "voice",
    "system",
    "tracker",
    "knowledge",
    "documents",
    "tools",
    "accounts",
    "utilities",
    "preferences",
    "learning",
    # Models › Search model sends the search model's fields (saved with Documents').
    "models",
]
SettingsMutationValue = str | bool | int | float | list[str] | None


class SettingsSnapshot(WireModel):
    schema_version: Literal[1]
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    buddy: BuddySettingsSnapshot
    voice: VoiceSettingsSnapshot
    system: SystemSettingsSnapshot
    tracker: TrackerSettingsSnapshot
    knowledge: KnowledgeSettingsSnapshot
    wiki: WikiSettingsSnapshot
    documents: DocumentSettingsSnapshot
    tools: ToolSettingsSnapshot
    accounts: AccountSettingsSnapshot
    utilities: UtilitySettingsSnapshot
    plugins: SettingsPluginSummary
    preferences: PreferenceSettingsSnapshot
    learning: LearningSettingsSnapshot
    # tools_config.json exists but can't be read: every tool stays off until it is reset or restored.
    tool_settings_unreadable: bool = False
    # While it is unreadable: the workspace folder after Start from defaults.
    tool_settings_reset_workspace: ToolSettingsResetWorkspace | None = None
    # Per page, what each saved field reads on a fresh profile; clients show
    # a "modified" mark and a reset for fields that differ.
    defaults: dict[SettingsMutationPage, dict[str, SettingsMutationValue]] = Field(
        default_factory=dict
    )




class SettingsMutationRequest(WireModel):
    settings_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    page: SettingsMutationPage
    field: str = Field(min_length=1, max_length=128)
    value: SettingsMutationValue


class SettingsMutationReview(WireModel):
    schema_version: Literal[1]
    operation: Literal["settings.update"]
    settings_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    page: SettingsMutationPage
    field: str = Field(min_length=1, max_length=128)
    value_summary: str = Field(max_length=256)
    secret: bool
    action_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    review_id: str = Field(min_length=32, max_length=256)


class SettingsMutationPayload(SettingsMutationRequest):
    action_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    review_id: str = Field(min_length=32, max_length=256)


class SettingsMutationCommand(WireModel):
    command_id: UUID
    client_session_id: UUID
    type: Literal["settings.update"]
    payload: SettingsMutationPayload


class SettingsActionResult(WireModel):
    code: str = Field(max_length=64)
    message: str = Field(max_length=256)
    remediation: str = Field(max_length=256)


class SettingsMutationReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "rejected", "partial"]
    code: str | None = Field(default=None, max_length=128)
    settings_revision: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    snapshot: SettingsSnapshot | None = None
    action_result: SettingsActionResult | None = None


class TaskRunDigest(WireModel):
    status: str = Field(max_length=80)
    started_at: str = Field(max_length=80)


class TaskActiveRun(WireModel):
    id: OpaqueId
    status: str = Field(max_length=80)
    started_at: str = Field(max_length=80)
    steps_done: int = Field(ge=0)
    steps_total: int = Field(ge=0)
    # Its turn failed for a passing reason, and it waits to try again.
    retrying: bool = False


class TaskSummary(WireModel):
    id: OpaqueId
    name: str = Field(max_length=256)
    description: str = Field(max_length=2048)
    icon: str = Field(max_length=32)
    enabled: bool
    notify_only: bool
    step_count: int = Field(ge=0)
    schedule: str | None = Field(max_length=256)
    at: str | None = Field(max_length=80)
    last_run: str | None = Field(max_length=80)
    last_status: str | None = Field(max_length=80)
    conversation_id: OpaqueId | None
    # The profile and approval mode a run starts with (B254).
    agent_profile_id: str = Field(max_length=128)
    approval_mode: str = Field(max_length=64)
    # Saved history (newest first) and the saved schedule's next fire time.
    recent_runs: list[TaskRunDigest] = Field(default_factory=list, max_length=10)
    active_run: TaskActiveRun | None = None
    next_run: str | None = Field(default=None, max_length=80)
    # "failures": Row-Bot switched it off after failed runs in a row (D5).
    disabled_reason: Literal["", "failures"] = ""
    # The project its runs land in (5.6 P7), by name; "" for none.
    project_name: str = Field(default="", max_length=256)


class TaskSummaryPage(WireModel):
    schema_version: Literal[1]
    revision: str = Field(min_length=64, max_length=64)
    items: list[TaskSummary] = Field(max_length=100)
    total: int = Field(ge=0)
    next_cursor: str | None = Field(max_length=1024)


class TaskDeliveryChannel(WireModel):
    id: OpaqueId
    label: str = Field(max_length=256)
    selected: bool


class TaskDeliverySnapshot(WireModel):
    schema_version: Literal[1]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    channels: list[TaskDeliveryChannel] = Field(max_length=32)
    web_app_always_on: Literal[True]


class ProviderStatusRow(WireModel):
    provider_id: str = Field(min_length=1, max_length=160)
    display_name: str = Field(max_length=256)
    group: Literal["local", "subscription", "api", "custom"]
    auth_methods: list[Annotated[str, StringConstraints(max_length=80)]] = Field(
        max_length=16
    )
    catalog_state: Literal["cached", "verified_empty", "unavailable", "error"]
    model_count: int | None = Field(ge=0)
    runtime_state: Literal["unknown"] = "unknown"
    enabled: bool | None = None


class ProviderEndpointFields(WireModel):
    endpoint_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")
    display_name: str = Field(min_length=1, max_length=160)
    base_url: str = Field(min_length=1, max_length=2048)
    profile: str = Field(default="generic_openai", min_length=1, max_length=128)
    execution_location: Literal["local", "remote"] = "local"
    enabled: bool = True
    auth_required: bool = False
    vision_mode: Literal["auto", "on", "off"] = "auto"
    tool_mode: Literal["auto", "on", "off"] = "auto"
    context_window: int | None = Field(default=None, ge=1, le=10000000)
    reasoning_mode: Literal["auto", "on", "off"] = "auto"
    thinking_budget: int | None = Field(default=None, ge=1, le=10000000)
    supports_reasoning_content: bool = False
    supports_reasoning_replay: bool = False
    extra_body_json: str = Field(default="{}", max_length=16384)
    # On a hosted server: the owner allowed this endpoint's address to be private (H16).
    allow_private_address: bool = False
    api_format: Literal["openai", "anthropic"] = "openai"
    # The header a gateway with Anthropic's format reads the key from.
    anthropic_key_header: Literal["x-api-key", "Authorization"] = "x-api-key"
    # Models the person names, for a server that doesn't list its own.
    model_names: list[Annotated[str, StringConstraints(min_length=1, max_length=256)]] = Field(
        default_factory=list, max_length=200
    )


class ProviderEndpointProfile(WireModel):
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=128)


class ProviderProbeComponent(WireModel):
    name: str = Field(max_length=80)
    status: str = Field(max_length=80)


class ProviderEndpointSnapshot(WireModel):
    provider_id: str = Field(min_length=1, max_length=160)
    fields: ProviderEndpointFields
    probe_state: Literal["agent_ready", "chat_only", "unavailable", "unknown"]
    model_count: int | None = Field(ge=0)
    probe_components: list[ProviderProbeComponent] = Field(
        default_factory=list, max_length=20
    )
    transport: str = Field(default="openai_chat", max_length=80)
    runtime_state: Literal["unknown"] = "unknown"


class ProviderConfigurationPage(WireModel):
    schema_version: Literal[1]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    items: list[ProviderEndpointSnapshot] = Field(max_length=20)
    total: int = Field(ge=0)
    next_cursor: str | None = Field(max_length=1024)
    profiles: list[ProviderEndpointProfile] = Field(max_length=32)


ProviderConfigurationOperation = Literal[
    "provider.endpoint.create",
    "provider.endpoint.save",
    "provider.endpoint.delete",
    "provider.endpoint.probe",
    "provider.endpoint.refresh",
]


class ProviderEndpointIdentity(WireModel):
    endpoint_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,63}$")


class ProviderConfigurationReviewRequest(WireModel):
    operation: ProviderConfigurationOperation
    configuration_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    fields: ProviderEndpointFields | ProviderEndpointIdentity


class ProviderConfigurationReview(WireModel):
    operation: ProviderConfigurationOperation
    configuration_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    action_digest: str = Field(min_length=1, max_length=128)
    nonce: str = Field(min_length=1, max_length=128)


class ProviderConfigurationPayload(WireModel):
    configuration_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    fields: ProviderEndpointFields | ProviderEndpointIdentity
    nonce: str = Field(min_length=1, max_length=128)


class ProviderConfigurationReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "rejected", "uncertain"]
    configuration_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class DefaultModelSnapshot(WireModel):
    schema_version: Literal[1] = 1
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    selection_ref: str | None = Field(max_length=647)
    provider_id: str | None = Field(max_length=128)
    model_id: str | None = Field(max_length=512)
    saved_state: Literal["saved", "missing", "unavailable"]
    runtime_state: Literal["unknown"]


class DefaultModelReviewRequest(WireModel):
    settings_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    provider_id: OpaqueId
    model_id: str = Field(min_length=1, max_length=512)


class DefaultModelReview(DefaultModelReviewRequest):
    operation: Literal["provider.default_model.save"]
    action_digest: str = Field(min_length=1, max_length=128)
    nonce: str = Field(min_length=1, max_length=128)
    snapshot: DefaultModelSnapshot


class DefaultModelPayload(DefaultModelReviewRequest):
    nonce: str = Field(min_length=1, max_length=128)


class DefaultModelReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "rejected", "uncertain"]
    published: bool
    selection: DefaultModelSnapshot


SubscriptionProvider = Literal["codex", "chatgpt_siwc", "xai_oauth"]
SubscriptionOperation = Literal["start", "check", "submit", "cancel", "disconnect", "restore", "acknowledge"]


class SubscriptionAccountSnapshot(WireModel):
    provider_id: SubscriptionProvider
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    saved_state: Literal["disconnected", "saved", "metadata_only", "unavailable"]
    credential_storage: Literal["durable", "session", "unknown"]
    has_recovery: bool
    expires_at: str | None = Field(max_length=80)
    runtime_state: Literal["unknown"]
    # What the official ChatGPT route (chatgpt_siwc) tells the person beside its sign-in (C1); None elsewhere.
    # plan_notice: the one-time "You're using your ChatGPT plan", until acknowledged.
    notice: Literal["plan_notice", "plan_usage_off", "not_eligible", "usage_limited",
                    "sign_out_unconfirmed"] | None = None


class SubscriptionAccountsSnapshot(WireModel):
    schema_version: Literal[1]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    # ChatGPT's official route is left out on a managed host (C1): 2 there, 3 elsewhere.
    accounts: list[SubscriptionAccountSnapshot] = Field(min_length=2, max_length=3)


class SubscriptionFlowSnapshot(WireModel):
    flow_id: UUID
    server_epoch: UUID
    provider_id: SubscriptionProvider
    provider_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    state: Literal[
        "starting",
        "waiting",
        "checking",
        "exchanging",
        "publishing",
        "connected",
        "cancelled",
        "expired",
        "uncertain",
        "draining",
    ]
    method: Literal["device_code", "authorization_code", "loopback"]
    authorization_url: str | None = Field(max_length=8192)
    device_code: str | None = Field(max_length=128)
    expires_at: str | None = Field(max_length=80)
    quiescent: bool


class SubscriptionActionReview(WireModel):
    provider_id: SubscriptionProvider
    provider_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation: SubscriptionOperation
    flow_id: UUID | None
    server_epoch: UUID | None
    action_digest: str = Field(min_length=1, max_length=128)
    nonce: str = Field(min_length=1, max_length=128)


class SubscriptionActionRequest(WireModel):
    provider_id: SubscriptionProvider
    provider_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation: SubscriptionOperation
    value: str | None = Field(default=None, min_length=1, max_length=16384)
    flow_id: UUID | None = None
    server_epoch: UUID | None = None


class SubscriptionActionPayload(WireModel):
    provider_id: SubscriptionProvider
    provider_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    value: str | None = Field(default=None, min_length=1, max_length=16384)
    flow_id: UUID | None = None
    server_epoch: UUID | None = None
    nonce: str = Field(min_length=1, max_length=128)


class SubscriptionActionResult(WireModel):
    command_id: UUID
    status: Literal["completed"]
    accounts: SubscriptionAccountsSnapshot
    flow: SubscriptionFlowSnapshot | None = None


class SubscriptionActionReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "rejected", "uncertain"]
    published: bool
    accounts: SubscriptionAccountsSnapshot


class OpenRouterSignIn(WireModel):
    """Try Row-Bot free: an OpenRouter sign-in and where it stands (openrouter_sign_in)."""
    schema_version: Literal[1]
    flow_id: str = Field(min_length=36, max_length=36)
    phase: Literal["waiting", "finishing", "done", "failed", "cancelled", "expired", "unavailable"]
    route: Literal["this_computer", "device"]
    url: str | None = Field(default=None, max_length=4096)
    message: str = Field(max_length=512)


class TraceEngineSignIn(WireModel):
    """Connecting Trace Engine on this computer and where it stands (trace_engine_sign_in)."""
    schema_version: Literal[1]
    flow_id: str = Field(min_length=36, max_length=36)
    phase: Literal["starting", "waiting", "saving", "done", "missing", "denied", "expired", "failed", "cancelled"]
    user_code: str | None = Field(default=None, max_length=32)
    message: str = Field(max_length=512)
    # Once it is done: how many models it listed, and where the person has it run (Edit › Where it runs).
    model_count: int | None = Field(default=None, ge=0)
    execution_location: Literal["local", "remote"] | None = None


class SubscriptionQuiescence(WireModel):
    quiescent: bool


class SubscriptionProbeResult(WireModel):
    provider_id: SubscriptionProvider
    kind: Literal["tokens", "runtime", "vision"]
    model_ref: str | None = Field(max_length=647)
    status: Literal["passed", "failed", "missing", "expired", "unavailable"]
    chat_ok: bool | None
    tool_calling: bool | None
    tool_round_trip: bool | None
    vision_ok: bool | None
    checked_at: str | None = Field(max_length=80)


class SubscriptionProbeSnapshot(WireModel):
    schema_version: Literal[1]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    items: list[SubscriptionProbeResult] = Field(min_length=4, max_length=4)


class SubscriptionProbeRequest(WireModel):
    provider_id: SubscriptionProvider
    provider_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    kind: Literal["tokens", "runtime", "vision"]
    model_ref: str | None = Field(max_length=647)


class SubscriptionProbeReview(SubscriptionProbeRequest):
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    nonce: str = Field(min_length=1, max_length=128)


class SubscriptionProbeState(WireModel):
    command_id: UUID
    provider_id: SubscriptionProvider
    state: Literal["running", "draining", "completed", "cancelled", "uncertain"]
    quiescent: bool
    result: SubscriptionProbeResult | None


class SubscriptionProbePayload(SubscriptionProbeRequest):
    nonce: str = Field(min_length=1, max_length=128)


class SubscriptionProbeCommandResult(WireModel):
    command_id: UUID
    status: Literal["completed"]
    result: SubscriptionProbeResult


class SubscriptionProbeReceipt(WireModel):
    command_id: UUID
    provider_id: SubscriptionProvider
    status: Literal["completed", "rejected", "uncertain"]
    published: bool


class SubscriptionProbeStatus(WireModel):
    operation: SubscriptionProbeState | None


# The list's id for a document from before 4.6.0 is its name's hash.
DocumentTarget = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=128,
        pattern=r"^(?:[A-Za-z0-9_-]+|legacy:[0-9a-f]{64})$",
    ),
]


class DocumentRemovalReviewRequest(WireModel):
    document_id: DocumentTarget | None


class DocumentRemovalReview(WireModel):
    schema_version: Literal[1]
    document_id: DocumentTarget | None
    source_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_count: int = Field(ge=0, le=9007199254740991)
    # How many of them Row-Bot knows only by name (from before 4.6.0): it never deletes their vault copies.
    by_name_count: int = Field(default=0, ge=0, le=9007199254740991)
    retains_copies: Literal[True]
    review_id: str = Field(min_length=1, max_length=128)
    source_command_id: UUID | None = None
    removal_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    status: Literal["complete", "pending", "partial"] | None = None


class DocumentRemovalPayload(DocumentRemovalReviewRequest):
    source_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    review_id: str = Field(min_length=1, max_length=128)


class DocumentRemovalRetryPayload(WireModel):
    source_command_id: UUID
    review_id: str = Field(min_length=1, max_length=128)


class DocumentRemovalStage(WireModel):
    stage: Literal[
        "worker",
        "derived_snapshot",
        "index",
        "source",
        "raw_copy",
        "derived_knowledge",
        "markers",
        "record",
        "legacy_index",
        "bulk_removal",
        "queue",
    ]
    status: Literal["complete", "pending", "partial"]


class DocumentRemovalStageCounts(WireModel):
    complete: int = Field(ge=0, le=9007199254740991)
    pending: int = Field(ge=0, le=9007199254740991)
    partial: int = Field(ge=0, le=9007199254740991)


class DocumentRemovalOutcome(WireModel):
    removal_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    document_id: DocumentTarget | None
    status: Literal["complete", "pending", "partial"]
    removed: bool
    derived_entities_removed: int = Field(ge=0, le=9007199254740991)
    # Its memories that something else is in too, or may be, which stay; the first of them by id.
    derived_entities_kept: int = Field(default=0, ge=0, le=9007199254740991)
    kept_memory_ids: list[Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]] = Field(
        default_factory=list, max_length=20
    )
    retained_copy_count: int = Field(ge=0, le=9007199254740991)
    retained_kinds: list[
        Literal[
            "raw_copy",
            "unverified_raw_copy",
            "shared_raw_copy",
            "document_source",
            "document_index",
            "legacy_index",
            "externally_edited_raw",
            "wiki_external_and_recovery_copies",
            "interrupted_source_copies",
            "legacy_index_created_after_request",
        ]
    ] = Field(max_length=10)
    stages: list[DocumentRemovalStage] = Field(max_length=10)
    stage_counts: DocumentRemovalStageCounts
    failure_codes: list[Annotated[str, StringConstraints(max_length=64)]] = Field(
        max_length=12
    )


class DocumentRemovalReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial", "rejected"]
    code: Literal["document_outcome_uncertain", "document_action_rejected"] | None = (
        None
    )
    removal: DocumentRemovalOutcome | None = None


class SubscriptionOptionsSnapshot(WireModel):
    schema_version: Literal[1]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    xai_client_id_source: Literal["environment", "override", "default", "missing"]
    xai_saved_client_id: str | None = Field(max_length=512)
    xai_default_available: bool
    runtime_state: Literal["unknown"]


class SubscriptionOptionsRequest(WireModel):
    provider_id: SubscriptionProvider
    provider_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation: Literal["client_id_save", "client_id_reset"]
    value: str | None = Field(max_length=512)


class SubscriptionOptionsPayload(WireModel):
    provider_id: SubscriptionProvider
    provider_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    value: str | None = Field(default=None, max_length=512)
    nonce: str = Field(min_length=1, max_length=128)


class SubscriptionOptionsResult(WireModel):
    command_id: UUID
    status: Literal["completed"]
    options: SubscriptionOptionsSnapshot


class SubscriptionOptionsReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "rejected", "uncertain"]
    published: bool
    options: SubscriptionOptionsSnapshot


class SubscriptionOptionsReview(SubscriptionOptionsRequest):
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    nonce: str = Field(min_length=1, max_length=128)


class McpStandaloneTarget(WireModel):
    kind: Literal["standalone"]


class McpPluginTarget(WireModel):
    kind: Literal["plugin"]
    plugin_id: str = Field(pattern=r"^[a-z][a-z0-9-]{1,63}$")
    server_key: str = Field(min_length=1, max_length=256)


McpTarget = McpStandaloneTarget | McpPluginTarget


class IntegrationAttribution(WireModel):
    source: str = Field(max_length=80)
    item_id: str = Field(max_length=512)
    url: str = Field(max_length=2048)
    publisher: str = Field(max_length=160)
    version: str = Field(max_length=128)
    pin: str = Field(max_length=128)


class IntegrationSourceStatus(WireModel):
    source: str = Field(max_length=80)
    status: Literal["live", "cached", "stale", "partial", "pending", "error", "empty", "timeout", "auth_required", "rate_limited", "malformed", "busy", "unavailable"]
    message: str = Field(max_length=512)
    fetched_at: float | None
    kind: Literal["skill", "mcp", "plugin"] | None = None
    access: Literal["local", "snapshot", "public", "unavailable"] = "local"
    eligibility: Literal["eligible", "explicit_only", "auth_required", "contract_unresolved", "unsupported"] = "eligible"
    enabled: bool = True
    snapshot_version: str = Field(default="", max_length=64)
    snapshot_digest: str = Field(default="", max_length=64)
    truncated: bool = False


IntegrationLabel = Literal["official", "reviewed", "built_in", "community"]


class IntegrationSearchRequest(WireModel):
    query: str = Field(default="", max_length=256)
    # Source ids come from GET /integrations/sources; the server validates them.
    sources: list[Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,40}$")]] | None = Field(default=None, max_length=32)
    kind: Literal["all", "app", "skill", "mcp", "plugin"] = "all"
    refresh: bool = False
    # "Show all results": unsupported, placeholder and duplicate records too.
    include_incompatible: bool = False
    cursor: str | None = Field(default=None, max_length=256)
    limit: int = Field(default=50, ge=1, le=96)
    # Filters, applied on the server so counts stay true: who stands behind a result (None: any),
    # where it runs, and only ways that need no account or key.
    labels: list[IntegrationLabel] | None = Field(default=None, max_length=4)
    runs: Literal["anywhere", "hosted", "local"] = "anywhere"
    no_sign_in: bool = False


class McpRequirementSummary(WireModel):
    id: Literal["node", "uv", "playwright-chrome", "docker", "other"]
    label: str = Field(max_length=96)
    available: bool
    managed: bool
    installable: bool
    source: Literal["system", "managed", "environment", "missing", "unknown"]


class McpServerSummary(WireModel):
    server_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(max_length=128)
    transport: Literal["stdio", "streamable_http", "sse", "unknown"]
    enabled: bool | None
    runtime_status: str | None = Field(max_length=64)
    configured_fields: list[
        Literal["command", "args", "cwd", "url", "env", "headers", "input_values"]
    ] = Field(max_length=7)
    tool_count: int | None = Field(ge=0, le=10000)
    connection_present: bool | None
    requirements: list[McpRequirementSummary] = Field(
        default_factory=list, max_length=8
    )


class McpConfigurationPage(WireModel):
    schema_version: Literal[1]
    revision: str | None = Field(pattern=r"^[0-9a-f]{64}$")
    availability: Literal["available", "missing", "unavailable", "recovery_required"]
    enabled: bool | None
    items: list[McpServerSummary] = Field(max_length=50)
    total: int | None = Field(ge=0, le=10000)
    next_cursor: str | None = Field(max_length=2048)


class McpConfigurationFields(WireModel):
    name: str | None = Field(default=None, max_length=128)
    transport: Literal["stdio", "streamable_http", "sse"] | None = None
    command: str | None = Field(default=None, max_length=16384)
    args: list[Annotated[str, StringConstraints(max_length=16384)]] | None = Field(
        default=None, max_length=128
    )
    cwd: str | None = Field(default=None, max_length=16384)
    url: str | None = Field(default=None, max_length=16384)
    env: (
        dict[
            Annotated[str, StringConstraints(min_length=1, max_length=256)],
            Annotated[str, StringConstraints(max_length=16384)],
        ]
        | None
    ) = Field(default=None, max_length=128)
    headers: (
        dict[
            Annotated[str, StringConstraints(min_length=1, max_length=256)],
            Annotated[str, StringConstraints(max_length=16384)],
        ]
        | None
    ) = Field(default=None, max_length=128)
    connect_timeout: float | int | None = Field(default=None, ge=1, le=3600)
    tool_timeout: float | int | None = Field(default=None, ge=1, le=3600)
    output_limit: int | None = Field(default=None, ge=1, le=1000000)


class McpConfigurationIntent(WireModel):
    delete_credentials: bool = False
    operation: Literal["add", "edit", "rename", "import", "delete"]
    server_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    fields: McpConfigurationFields | None = None
    import_json: str | None = Field(default=None, max_length=131072)


class McpConfigurationReviewRequest(WireModel):
    target: McpTarget | None = None
    configuration_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    intent: McpConfigurationIntent


class McpConfigurationPayload(McpConfigurationReviewRequest):
    nonce: str = Field(min_length=1, max_length=128)


class McpConfigurationReview(WireModel):
    configuration_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation: Literal["add", "edit", "rename", "import", "delete"]
    action_digest: str = Field(min_length=1, max_length=128)
    server_ids: list[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]] = (
        Field(max_length=64)
    )
    saved_disabled: Literal[True]
    # Variables an import asked for from Row-Bot's own environment, which it doesn't get: names only.
    asked_for: list[
        Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")]
    ] = Field(default_factory=list, max_length=64)
    nonce: str = Field(min_length=1, max_length=128)


class McpConfigurationOutcome(WireModel):
    schema_version: Literal[1] = 1
    status: Literal["saved", "partial"]
    revision: str | None = Field(pattern=r"^[0-9a-f]{64}$")
    server_ids: list[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]] = (
        Field(max_length=64)
    )
    saved_disabled: Literal[True] | None
    runtime_cleanup: Literal[
        "not_requested", "not_running", "stopped", "cleanup_incomplete"
    ]
    code: Literal["mcp_configuration_unconfirmed", "mcp_cleanup_incomplete"] | None


class KnowledgeGraphNode(WireModel):
    id: OpaqueId
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    subject: str = Field(max_length=256)
    description: str = Field(max_length=1024)
    entity_type: str = Field(max_length=64)
    source: Literal["manual", "extraction", "document", "wiki", "import", "other"]
    updated_at: str = Field(max_length=128)
    relation_count: int = Field(ge=0, le=9007199254740991)
    orphan: bool
    is_user: bool
    status: Literal["active", "needs_review", "superseded", "archived"]
    tier: Literal["core", "semantic", "episodic", "resource"]
    # The app an imported memory came from ("ChatGPT"); empty for any other source.
    source_label: str = Field(max_length=128)
    # The projects whose chats or documents taught it; empty for general memory, null while they can't be read.
    project_ids: list[OpaqueId] | None = Field(default_factory=list, max_length=10000)


class KnowledgeGraphEdge(WireModel):
    id: OpaqueId
    source_id: OpaqueId
    target_id: OpaqueId
    relation_type: str = Field(max_length=64)
    updated_at: str = Field(max_length=128)


class KnowledgeGraphSnapshot(WireModel):
    schema_version: Literal[1]
    availability: Literal["available", "missing", "unavailable", "corrupt"]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    nodes: list[KnowledgeGraphNode] = Field(max_length=5000)
    edges: list[KnowledgeGraphEdge] = Field(max_length=15000)
    total_entities: int = Field(ge=0, le=9007199254740991)
    total_relations: int = Field(ge=0, le=9007199254740991)
    shown_entities: int = Field(ge=0, le=5000)
    shown_relations: int = Field(ge=0, le=15000)
    truncated: bool
    center_id: OpaqueId | None
    entity_types: list[Annotated[str, StringConstraints(max_length=64)]] = Field(
        max_length=64
    )
    sources: list[Literal["manual", "extraction", "document", "wiki", "import", "other"]] = Field(
        max_length=6
    )
    # Every saved memory's status, not only the shown ones (B264).
    status_counts: KnowledgeStatusCounts
    # The scope asked for: '' everything, 'general' or a project's id. The memories, links, totals, types and sources
    # above are its own; the counts below, as the statuses, are of every saved memory.
    project: str = Field(max_length=64)
    saved_entities: int = Field(ge=0, le=9007199254740991)
    project_counts: dict[str, int] = Field(max_length=1000)
    # In no scope, because which projects they belong to can't be read now.
    left_out: int = Field(ge=0, le=9007199254740991)


MonitorAvailability = Literal["available", "missing", "unavailable", "corrupt"]


class MonitorExtractionStatus(WireModel):
    availability: MonitorAvailability
    last_run: str | None = Field(max_length=128)
    interval_hours: int = Field(ge=1, le=168)
    threads_scanned: int = Field(ge=0, le=2147483647)
    entities_saved: int = Field(ge=0, le=2147483647)
    islands_repaired: int = Field(ge=0, le=2147483647)


class MonitorExtractionThread(WireModel):
    label: str = Field(max_length=256)
    extracted: int = Field(ge=0, le=2147483647)
    saved: int = Field(ge=0, le=2147483647)


class MonitorExtractionJournalEntry(WireModel):
    timestamp: str = Field(max_length=128)
    summary: str = Field(max_length=512)
    contradictions_blocked: int = Field(ge=0, le=2147483647)
    low_confidence_skipped: int = Field(ge=0, le=2147483647)
    islands_repaired: int = Field(ge=0, le=2147483647)
    threads: list[MonitorExtractionThread] = Field(max_length=50)
    errors: list[Annotated[str, StringConstraints(max_length=512)]] = Field(
        max_length=20
    )


class MonitorDreamRecent(WireModel):
    timestamp: str = Field(max_length=128)
    summary: str = Field(max_length=512)


class MonitorDreamStatus(WireModel):
    availability: MonitorAvailability
    enabled: bool
    window: str = Field(max_length=64)
    last_run: str | None = Field(max_length=128)
    last_summary: str | None = Field(max_length=512)
    recent: list[MonitorDreamRecent] = Field(max_length=3)


class MonitorDreamMerge(WireModel):
    duplicate_subject: str = Field(max_length=256)
    survivor_subject: str = Field(max_length=256)
    score: float | None = Field(ge=0, le=1)


class MonitorDreamEnrichment(WireModel):
    subject: str = Field(max_length=256)
    old_length: int = Field(ge=0, le=1000000)
    new_length: int = Field(ge=0, le=1000000)
    new_description: str = Field(max_length=512)


class MonitorDreamRelation(WireModel):
    source_subject: str = Field(max_length=256)
    target_subject: str = Field(max_length=256)
    relation_type: str = Field(max_length=64)
    confidence: float | None = Field(ge=0, le=1)
    evidence: str = Field(max_length=512)


class MonitorDreamJournalEntry(WireModel):
    timestamp: str = Field(max_length=128)
    summary: str = Field(max_length=512)
    merges: list[MonitorDreamMerge] = Field(max_length=50)
    enrichments: list[MonitorDreamEnrichment] = Field(max_length=50)
    inferred_relations: list[MonitorDreamRelation] = Field(max_length=50)
    errors: list[Annotated[str, StringConstraints(max_length=512)]] = Field(
        max_length=20
    )
    # What else the run did, counted; an older journal row has none of these.
    replaced: int = Field(default=0, ge=0)
    links_weakened: int = Field(default=0, ge=0)
    links_removed: int = Field(default=0, ge=0)
    insights: int = Field(default=0, ge=0)
    prepared: int = Field(default=0, ge=0)


class MonitorLogEntry(WireModel):
    timestamp: str = Field(max_length=128)
    level: str = Field(max_length=32)
    logger: str = Field(max_length=128)
    message: str = Field(max_length=512)
    exception: str = Field(max_length=1024)


class MonitorLogs(WireModel):
    availability: MonitorAvailability
    authorized: bool
    entries: list[MonitorLogEntry] = Field(max_length=200)
    full_available: bool


class ProblemFix(WireModel):
    """The one fix offered with a problem (Phase 18). The client words it and
    runs it through the owner that does it in Settings: a channel restart or
    an account sign-in reviewed as there, or opening the exact setting."""
    kind: Literal["restart_channel", "reconnect_account", "check_key", "choose_model", "open", "check_again",
                  "choose_folder"]
    # Where it is fixed by hand, an in-app path ("/settings/access#tunnel").
    href: str | None = Field(max_length=160, pattern=r"^/[A-Za-z0-9/?=&#._:-]{0,159}$")
    # restart_channel: the channel's id; reconnect_account: "google" or "x".
    target: str | None = Field(max_length=128)
    # What it acts on, in words ("Telegram", "Google", "Public link").
    name: str = Field(max_length=128)


class SystemDiagnosisCheck(WireModel):
    """One check's last result, kept by the server with its time (B252)."""
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9:-]{0,63}$")
    name: str = Field(max_length=128)
    status: Literal["ok", "warn", "error", "inactive"]
    detail: str = Field(max_length=512)
    checked_at: float
    settings_tab: str = Field(max_length=64)
    # It contacts a provider, an account or the internet.
    network: bool
    # Older than its schedule allows ("checked yesterday · Check again").
    stale: bool
    # A warning or an error carries its one fix (Phase 18).
    fix: ProblemFix | None = None
    # Where its setting is in Settings: its row when known, else its page (None: it has none).
    settings_href: str | None = Field(default=None, max_length=256)


class SystemDiagnosis(WireModel):
    schema_version: Literal[1]
    # "Check connections every hour".
    hourly_network_checks: bool
    checks: list[SystemDiagnosisCheck] = Field(max_length=64)


class SystemDiagnosisSettings(WireModel):
    hourly_network_checks: bool


class DiagnosticsCopy(WireModel):
    """Copy diagnostics (P2-10), for Settings › System › Logs: the exact text the person sees and may copy. Which
    Row-Bot this is, its providers and switches, and its last warnings and errors, with keys, the home folder and
    email addresses taken out. Never a chat, prompt, file or memory; only ever copied, never sent."""
    text: str = Field(max_length=200_000)
    # Warnings and errors from row_bot.log and launcher.log, at most 50 from each.
    log_lines: int = Field(ge=0, le=100)


class InstallCountSnapshot(WireModel):
    """Install stats (N6), for Settings › System › Privacy: never the install ID or its deletion secret."""
    # A collector is set and ROW_BOT_INSTALL_COUNT allows it; false while dormant.
    available: bool
    # ROW_BOT_INSTALL_COUNT=0 turns it off on this installation.
    turned_off_here: bool
    enabled: bool
    # Where the count goes ("row-bot-count.<account>.workers.dev").
    service: str = Field(max_length=256)
    # What a count says besides its random ID.
    version: str = Field(max_length=64)
    os: Literal["windows", "macos", "linux", "docker"]
    # The UTC day of the last count the service accepted.
    last_sent_on: str | None = Field(max_length=10)
    # Something may have been sent: "Delete what was sent…" applies.
    can_delete: bool


class InstallCountChoice(WireModel):
    enabled: bool


class InstallCountDeletion(WireModel):
    # failed: counting is off, but the service couldn't be reached to delete.
    outcome: Literal["deleted", "failed"]
    snapshot: InstallCountSnapshot


class UpdateRelease(WireModel):
    version: str = Field(max_length=64)
    channel: Literal["stable", "beta"]
    published_at: str = Field(max_length=64)
    notes: str = Field(max_length=16000)
    html_url: str = Field(max_length=2048)
    asset_size: int = Field(ge=0, le=1_000_000_000_000)
    verified_manifest: bool


class UpdateEngineView(WireModel):
    """The background updater: preparing, ready, applying, or why it stopped."""
    phase: Literal["idle", "checking", "downloading", "staging", "ready", "applying", "verified", "failed"]
    version: str | None = Field(max_length=64)
    # downloading: manifest, code, libraries; staging: clone, libraries,
    # unpack, compile, self_test, finish.
    step: str | None = Field(max_length=64)
    message: str | None = Field(max_length=512)
    # failed: download, integrity, manifest, full_installer, disk,
    # rolled_back, installed, busy, or the staging step that failed.
    error: str | None = Field(max_length=64)
    retryable: bool
    apply_when: Literal["now", "when_idle", "on_quit"] | None
    # error "full_installer": where to get it (an https GitHub release URL).
    full_installer_url: str | None = Field(max_length=2048)
    downloaded: int = Field(ge=0, le=1_000_000_000_000)
    total: int = Field(ge=0, le=1_000_000_000_000)


class UpdateHostRequest(WireModel):
    action: Literal["check", "update_now", "skip", "pause", "resume"]
    requested_at: str | None = Field(max_length=64)


class UpdateHostView(WireModel):
    """ROW_BOT_UPDATES=external: what the host that applies updates reports."""
    state: Literal["unknown", "idle", "checking", "downloading", "ready", "applying", "failed", "paused"]
    current_version: str | None = Field(max_length=64)
    available_version: str | None = Field(max_length=64)
    message: str | None = Field(max_length=300)
    notes_url: str | None = Field(max_length=2048)
    updated_at: str | None = Field(max_length=64)
    # A request Row-Bot left that the host has not acted on yet.
    request: UpdateHostRequest | None


class UpdateHeldBack(WireModel):
    """The version Row-Bot went back from; it is not prepared again by itself."""
    version: str = Field(max_length=64)
    # rolled_back: it did not start; repair: the person went back with Repair.
    reason: Literal["rolled_back", "repair"]


class UpdateSnapshot(WireModel):
    schema_version: Literal[1]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    channel: Literal["stable", "beta"]
    current_version: str = Field(max_length=64)
    last_check: str | None = Field(max_length=64)
    last_success: str | None = Field(max_length=64)
    # The skip holding back the release on offer, if any (B261).
    skipped_versions: list[Annotated[str, StringConstraints(max_length=64)]] = Field(
        max_length=1
    )
    available: UpdateRelease | None
    dev_install: bool
    # self: this install updates itself; external: its host does (D11);
    # unavailable: a source checkout or an unrecognised folder.
    mode: Literal["self", "external", "unavailable"]
    auto_check: bool
    # Download and prepare a found release in the background (D2).
    auto_download: bool
    engine: UpdateEngineView
    # Repair goes back to this version.
    previous_version: str | None = Field(max_length=64)
    # Windows: the earlier all-users Row-Bot is still installed.
    legacy_install: bool
    host: UpdateHostView | None
    # While an update is ready: what restarting now would interrupt.
    active_work: list[Annotated[str, StringConstraints(max_length=120)]] = Field(max_length=8)
    held_back: UpdateHeldBack | None
    # Testing only: a loopback feed replaces GitHub (ROW_BOT_UPDATE_FEED).
    feed_url: str | None = Field(max_length=256)


class UpdateCommand(WireModel):
    command_id: UUID
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal[
        "check", "skip", "clear_skipped", "download", "cancel", "retry", "apply",
        "rollback", "set_auto_check", "set_auto_download", "remove_legacy", "pause", "resume",
    ]
    version: str = Field(default="", max_length=64)
    # apply: now (refused while work runs unless force), when_idle or on_quit.
    when: Literal["now", "when_idle", "on_quit"] | None = None
    force: bool = False
    # set_auto_check / set_auto_download.
    enabled: bool | None = None


class UpdateReceipt(WireModel):
    schema_version: Literal[1]
    command_id: UUID
    # requested: passed to the host that applies updates.
    status: Literal["completed", "failed", "requested"]
    snapshot: UpdateSnapshot


class MigrationScanRequest(WireModel):
    provider: Literal["hermes", "openclaw"]
    # Empty: the old app's folder found in its usual place.
    source: str = Field(default="", max_length=2048)
    # Or the folder picked with Browse in the desktop app (one use) ...
    source_grant: OpaqueId | None = None
    # ... and, for a rescan with other choices, that preview's folder again.
    same_source_as: UUID | None = None
    target: str = Field(default="", max_length=2048)
    include_secrets: bool = False


class MigrationSource(WireModel):
    provider: Literal["hermes", "openclaw"]
    label: str = Field(max_length=64)
    found: bool
    place: str | None = Field(default=None, max_length=64)


class KeptKey(WireModel):
    """An old key of the person's that an import replaced, still kept as a backup. Never the key itself."""

    kept_as: str = Field(min_length=1, max_length=256)
    name: str = Field(max_length=200)
    kept_at: str = Field(default="", max_length=64)
    # The same key is the one in use now: only its backup can still be deleted.
    in_use: bool = False


class KeptKeys(WireModel):
    kept_keys: list[KeptKey] = Field(default_factory=list, max_length=256)


class KeptKeyRequest(WireModel):
    kept_as: str = Field(min_length=1, max_length=256)
    operation: Literal["restore", "delete"]


class MigrationSources(KeptKeys):
    sources: list[MigrationSource] = Field(max_length=4)


class MigrationPreviewSummary(WireModel):
    total: int = Field(ge=0, le=4096)
    selected: int = Field(ge=0, le=4096)
    ready: int = Field(ge=0, le=4096)
    migrated: int = Field(ge=0, le=4096)
    conflicts: int = Field(ge=0, le=4096)
    sensitive: int = Field(ge=0, le=4096)
    archive_only: int = Field(ge=0, le=4096)
    skipped: int = Field(ge=0, le=4096)
    blocked: int = Field(ge=0, le=4096)
    errors: int = Field(ge=0, le=4096)


class MigrationPreviewItem(WireModel):
    id: str = Field(max_length=128)
    category: str = Field(max_length=32)
    action: str = Field(max_length=32)
    status: str = Field(max_length=32)
    label: str = Field(max_length=256)
    reason: str = Field(max_length=512)
    target: str = Field(max_length=256)
    sensitivity: str = Field(max_length=32)
    selected: bool
    requires_confirmation: bool


class MigrationPreview(WireModel):
    schema_version: Literal[1]
    plan_id: UUID
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    provider: Literal["hermes", "openclaw"]
    source_found: bool
    source_label: str = Field(max_length=128)
    summary: MigrationPreviewSummary
    warnings: list[Annotated[str, StringConstraints(max_length=512)]] = Field(
        max_length=64
    )
    items: list[MigrationPreviewItem] = Field(max_length=4096)


class MigrationApplyReviewRequest(WireModel):
    plan_id: UUID
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected_ids: list[Annotated[str, StringConstraints(max_length=128)]] = Field(
        max_length=4096
    )
    overwrite: bool = False


class MigrationApplyReview(WireModel):
    schema_version: Literal[1]
    plan_id: UUID
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    review_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    selected: int = Field(ge=1, le=4096)
    conflicts: int = Field(ge=0, le=4096)
    sensitive: int = Field(ge=0, le=4096)
    overwrite: bool
    backup_required: bool


class MigrationApplyCommand(MigrationApplyReviewRequest):
    command_id: UUID
    review_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed: bool


class MigrationFailedItem(WireModel):
    id: str = Field(max_length=128)
    status: str = Field(max_length=32)
    reason: str = Field(max_length=512)


class MigrationMemoryReview(WireModel):
    batch_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    found: int = Field(ge=0, le=5000)
    # Past chats in the batch, for the person to look in for memories there (only if they choose).
    conversations: int = Field(default=0, ge=0)


class MigrationReplacedKey(WireModel):
    """A key of the person's the import replaced; its old value is kept as a backup it can be put back from."""

    id: str = Field(max_length=128)
    name: str = Field(max_length=128)
    restored: bool = False
    # Its backup is still in the key store. When it isn't, the old key can't be put back.
    available: bool = True


class MigrationKeyRestoreRequest(WireModel):
    item_id: str = Field(min_length=1, max_length=128)


class MigrationApplyReceipt(WireModel):
    schema_version: Literal[1]
    command_id: UUID
    status: Literal["completed", "partial", "interrupted"]
    summary: MigrationPreviewSummary
    report: str = Field(max_length=256)
    warnings: list[Annotated[str, StringConstraints(max_length=512)]] = Field(
        max_length=64
    )
    failed_items: list[MigrationFailedItem] = Field(max_length=4096)
    # The memories brought over, waiting in Import memories for the person to review.
    memory_review: MigrationMemoryReview | None = None
    replaced_keys: list[MigrationReplacedKey] = Field(default_factory=list, max_length=4096)


class OnboardingStep(WireModel):
    id: str = Field(max_length=32)
    title: str = Field(max_length=64)
    description: str = Field(max_length=256)


class OnboardingIntent(WireModel):
    id: str = Field(max_length=32)
    label: str = Field(max_length=64)


class OnboardingImportSource(WireModel):
    id: Literal["hermes", "openclaw"]
    label: str = Field(max_length=64)


class OnboardingSnapshot(WireModel):
    schema_version: Literal[1]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    setup_complete: bool
    # No default model yet: the client opens Setup until one is chosen.
    needs_model: bool = False
    default_model: str | None = Field(default=None, max_length=1024)
    # Areas whose real state says they are done (a chosen model, Developer tools on).
    live_done: list[Annotated[str, StringConstraints(max_length=32)]] = Field(
        default_factory=list, max_length=13
    )
    import_sources: list[OnboardingImportSource] = Field(default_factory=list, max_length=2)
    starter_workflows_missing: int = Field(ge=0, le=32)
    profile: list[Annotated[str, StringConstraints(max_length=32)]] = Field(
        max_length=7
    )
    completed_steps: list[Annotated[str, StringConstraints(max_length=32)]] = Field(
        max_length=13
    )
    skipped_steps: list[Annotated[str, StringConstraints(max_length=32)]] = Field(
        max_length=13
    )
    dismissed_home_card: bool
    # The "Add Row-Bot to your phone" card (U10), once dismissed, never comes back.
    dismissed_phone_card: bool = False
    # The host card's spending-limit step (A3), once hidden, never comes back.
    dismissed_spending_limit: bool = False
    # The one chat the phone card shows in: the first with an answer.
    phone_card_conversation: str | None = Field(default=None, max_length=128)
    # The company hosting this Row-Bot (H13), when one is known: the hosted first run (U3)
    # and Setup Center (U4) name it and add "Add your phone" and "Back up".
    host_name: str | None = Field(default=None, max_length=64)
    # While the host's server has a trial's memory, the hosted first run says what works (A4).
    host_trial: HostTrial | None = None
    steps: list[OnboardingStep] = Field(max_length=13)
    intents: list[OnboardingIntent] = Field(max_length=7)


class OnboardingCommand(WireModel):
    command_id: UUID
    expected_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal[
        "save_profile", "finish_models", "mark_done", "skip_step", "dismiss_home", "add_starters",
        "choose_model", "choose_suggested", "dismiss_phone_card", "show_phone_card",
        "dismiss_spending_limit",
    ]
    profile: list[Annotated[str, StringConstraints(max_length=32)]] = Field(
        default_factory=list, max_length=7
    )
    step: str = Field(default="", max_length=32)
    model_ref: str = Field(default="", max_length=1024)
    # "choose_suggested": the provider just signed in to, whose own first model becomes the default.
    provider_id: str = Field(default="", max_length=160)
    # "show_phone_card": the chat whose first answer the phone card follows (U10).
    conversation_id: str = Field(default="", max_length=128)


class OnboardingReceipt(WireModel):
    schema_version: Literal[1]
    command_id: UUID
    status: Literal["completed"]
    snapshot: OnboardingSnapshot


class LocalRuntimeModel(WireModel):
    model_ref: str = Field(min_length=1, max_length=1024)
    name: str = Field(max_length=512)
    agent_ready: bool | None = None
    # A star's place in the list (from 1) and Row-Bot's suggested first picks. Absent when not set.
    favourite_rank: int | None = Field(default=None, ge=1, le=256)
    recommended: bool = False


class LocalRuntimeSnapshot(WireModel):
    schema_version: Literal[1]
    state: Literal["running", "installed", "not_installed"]
    platform: Literal["windows", "macos", "linux"]
    download_url: str = Field(max_length=256)
    models: list[LocalRuntimeModel] = Field(max_length=256)
    # False on another device (a phone): a download link would land there.
    on_this_computer: bool
    # The port Ollama answers on (OLLAMA_HOST's, else 11434): what setup names beside it (G20).
    port: int = Field(default=11434, ge=1, le=65535)


LocalModelFit = Literal["gpu", "partial", "cpu", "too_big"]
LocalModelId = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z0-9.-]+$")]


class LocalModelOption(WireModel):
    """One pinned model "Run on this computer" can download, and how it would run here."""

    id: LocalModelId
    name: str = Field(max_length=128)
    model_ref: str = Field(min_length=1, max_length=256)
    size_bytes: int = Field(ge=0)
    fit: LocalModelFit
    # The window it is served at on this computer (tokens): what it reads.
    context_tokens: int = Field(ge=0)
    # Good for everyday chat; long tasks want a larger model or a provider.
    everyday: bool
    # "4-bit", "3-bit", "2-bit": the build of the model that fits.
    quantization: str = Field(max_length=32)
    # A smaller model of the generation before the default, offered where the default doesn't fit.
    older: bool
    installed: bool
    # Downloaded with its vision projector: it reads the pictures added to a chat (5.4.1 V1).
    sees_images: bool = False
    # What pressing Download would fetch now (the build too when it isn't installed, the vision projector when
    # an installed model hasn't got it); 0 when ready.
    download_bytes: int = Field(ge=0)


class LocalModelDownload(WireModel):
    model_id: LocalModelId
    acceleration: str = Field(max_length=32)
    total_bytes: int = Field(ge=0)
    done_bytes: int = Field(ge=0)
    phase: Literal["downloading", "checking", "finished", "stopped", "failed"]
    reason: str | None = Field(default=None, max_length=64)
    facts: dict[str, int] | None = None


class LocalModelFailure(WireModel):
    reason: str = Field(max_length=64)
    needed_bytes: int | None = Field(default=None, ge=0)
    free_bytes: int | None = Field(default=None, ge=0)
    download_bytes: int | None = Field(default=None, ge=0)
    # path_too_long_data / path_too_long_models: how long that folder's path may be for Windows to start the program.
    fits_characters: int | None = Field(default=None, ge=0, le=32767)


class LocalModelRuntimeView(WireModel):
    """Run on this computer (E1): this computer, the pinned models and what is installed."""

    schema_version: Literal[1]
    state: Literal["unavailable", "not_installed", "downloading", "installed", "running", "failed"]
    computer: str = Field(max_length=256)
    acceleration: str = Field(max_length=32)
    acceleration_label: str = Field(max_length=64)
    note: str | None = Field(default=None, max_length=64)
    release: str = Field(max_length=32)
    build_installed: bool
    # The size of the current build when an older one is installed (it keeps working until updated).
    update_bytes: int = Field(ge=0)
    recommended: LocalModelId | None = None
    models: list[LocalModelOption] = Field(max_length=16)
    download: LocalModelDownload | None = None
    failure: LocalModelFailure | None = None
    disk_bytes: int = Field(ge=0)
    free_bytes: int = Field(ge=0)
    # After Remove: the space it gave back.
    freed_bytes: int | None = Field(default=None, ge=0)
    # False on another device (a phone): downloads are a desktop action.
    on_this_computer: bool


LocalServerKind = Literal["ollama", "lmstudio", "vllm", "llama_cpp"]


class LocalServerFound(WireModel):
    """A local model server that answered on its usual loopback port when "On this computer" opened."""

    kind: LocalServerKind
    label: str = Field(max_length=64)
    port: int = Field(ge=1, le=65535)
    base_url: str = Field(max_length=128)
    models: list[str] = Field(max_length=64)
    # The provider its models are under when it is already connected (Ollama always), else None.
    provider_id: str | None = Field(default=None, max_length=160)


class LocalServersSnapshot(WireModel):
    schema_version: Literal[1]
    servers: list[LocalServerFound] = Field(max_length=8)


class LocalServerConnectRequest(WireModel):
    kind: LocalServerKind
    port: int = Field(ge=1, le=65535)
    # The model the person chose, which is checked once connected (as adding the endpoint by hand does).
    model: str | None = Field(default=None, max_length=256)


class LocalServerConnection(WireModel):
    schema_version: Literal[1]
    provider_id: str = Field(max_length=160)
    model_refs: list[str] = Field(max_length=64)


class LocalModelInstallRequest(WireModel):
    model_id: LocalModelId
    # The size the Download button showed; the download starts only while it still holds.
    download_bytes: int = Field(ge=0)


class LocalModelRemoveRequest(WireModel):
    # One model; absent: the runtime and every model.
    model_id: LocalModelId | None = None


SpeechModelId = Annotated[str, StringConstraints(min_length=1, max_length=64, pattern=r"^[a-z0-9-]+$")]


class SpeechModelOption(WireModel):
    """One pinned streaming speech-to-text model Row-Bot Voice can download (VD3)."""

    id: SpeechModelId
    name: str = Field(max_length=128)
    # The saved Talk engine id that chooses it ("Speech model" in Settings › Voice).
    engine_id: str = Field(max_length=128)
    # The download, and the space it takes once unpacked.
    size_bytes: int = Field(ge=0)
    installed_bytes: int = Field(ge=0)
    # What pressing Download would fetch now (a stopped download resumes); 0 when installed.
    download_bytes: int = Field(ge=0)
    installed: bool
    # The model's language (BCP 47), or None when it detects the language itself.
    language: str | None = Field(default=None, max_length=16)
    licence: str = Field(max_length=64)
    source: str = Field(max_length=256)
    runs_best_on: Literal["gpu", "cpu"]


class SpeechModelDownload(WireModel):
    model_id: SpeechModelId
    total_bytes: int = Field(ge=0)
    done_bytes: int = Field(ge=0)
    phase: Literal["downloading", "checking", "finished", "stopped", "failed"]
    reason: str | None = Field(default=None, max_length=64)
    facts: dict[str, int] | None = None


class SpeechModelsView(WireModel):
    """Settings › Voice: the streaming speech models, the one picked for this computer, the download."""

    schema_version: Literal[1]
    # unavailable: the speech runtime (the voice extra) isn't installed.
    state: Literal["unavailable", "not_installed", "downloading", "installed", "failed"]
    computer: str = Field(max_length=256)
    recommended: SpeechModelId
    # Why: "gpu" (an NVIDIA card the runtime uses), "cpu", "mac", or "no_gpu_runtime" (an NVIDIA
    # card, but the installed speech runtime runs on the processor only).
    reason: Literal["gpu", "cpu", "mac", "no_gpu_runtime"]
    models: list[SpeechModelOption] = Field(max_length=8)
    download: SpeechModelDownload | None = None
    failure: LocalModelFailure | None = None
    # The saved Talk engine id now in use.
    talk_engine: str = Field(max_length=128)
    disk_bytes: int = Field(ge=0)
    freed_bytes: int | None = Field(default=None, ge=0)


class SettingsDownload(WireModel):
    """A download one Settings button starts: its size, and how far it is while it runs."""

    field: Literal["tts.install", "whisper.install", "sensevoice.install", "computer_use.install",
                   "browser.install", "local_model.download", "local_model.repair"]
    total_bytes: int = Field(ge=1)
    done_bytes: int = Field(ge=0)
    running: bool
    # The size isn't known to the megabyte: "about 300 MB".
    about: bool = False


class SettingsDownloadsView(WireModel):
    schema_version: Literal[1]
    downloads: list[SettingsDownload] = Field(max_length=8)


class SearchHealthAction(WireModel):
    """The setting that fixes it; a Download there still shows its size and asks."""

    kind: Literal["download", "retry", "rebuild", "add_key", "turn_on"]
    label: str = Field(max_length=32)
    href: str = Field(max_length=128)


class SearchHealthView(WireModel):
    """Whether memories and documents can be searched by meaning: one state, its cause first."""

    schema_version: Literal[1]
    state: Literal["ready", "needs_model", "downloading", "loading", "model_failed", "needs_key", "index_failed",
                   "needs_rebuild", "memory_paused", "catching_up"]
    line: str = Field(max_length=256)
    detail: str = Field(max_length=512)
    # How far the search model's download is; only while it runs.
    percent: int | None = Field(default=None, ge=0, le=100)
    action: SearchHealthAction | None = None


class KnowledgeAtAGlance(WireModel):
    """What a phone's Home says of Knowledge, in one read. A part that can't be read is left out."""

    schema_version: Literal[1]
    memories: int | None = Field(default=None, ge=0)
    documents: int | None = Field(default=None, ge=0)
    search: SearchHealthView | None = None


class SpeechModelInstallRequest(WireModel):
    model_id: SpeechModelId
    # The size the Download button showed; the download starts only while it still holds.
    download_bytes: int = Field(ge=0)


class SpeechModelRemoveRequest(WireModel):
    model_id: SpeechModelId


class ModelTestResult(WireModel):
    schema_version: Literal[1]
    ok: bool
    detail: str = Field(max_length=512)
    elapsed_ms: int = Field(ge=0)


class ProviderKeyCheckRequest(WireModel):
    provider_id: OpaqueId
    value: str = Field(min_length=1, max_length=16384)


class ProviderKeyCheck(WireModel):
    schema_version: Literal[1]
    state: Literal["valid", "invalid", "unchecked", "unreachable"]
    detail: str = Field(max_length=512)


class MonitorVoiceLatency(WireModel):
    """Row-Bot Voice's recent spoken replies: time from the end of speech to the first audio."""

    turns: int = Field(ge=1, le=50)
    first_audio_p50_ms: int = Field(ge=0, le=600000)
    first_audio_p90_ms: int = Field(ge=0, le=600000)


class MonitorSnapshot(WireModel):
    schema_version: Literal[1]
    dream_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    extraction: MonitorExtractionStatus
    extraction_journal: list[MonitorExtractionJournalEntry] = Field(max_length=20)
    extraction_journal_availability: MonitorAvailability
    dream: MonitorDreamStatus
    dream_journal: list[MonitorDreamJournalEntry] = Field(max_length=20)
    dream_journal_availability: MonitorAvailability
    logs: MonitorLogs
    # Only once Row-Bot Voice has spoken a reply since the server started.
    voice: MonitorVoiceLatency | None = None


ActivitySurface = Literal["chat", "workflow", "agent", "goal", "channel", "proactive", "developer"]
ActivityOutcome = Literal[
    "ran", "asked", "approved_by_you", "approved_by_reviewer", "hands_off", "allowed_by_rule",
    "allowed_in_chat", "denied", "changed", "blocked", "failed",
]


class ActivityEntry(WireModel):
    """One tool action in the activity log (D1): what ran, where, its outcome and who decided."""

    entry_id: int = Field(ge=1, le=9007199254740991)
    at: str = Field(max_length=40)
    conversation_id: str = Field(max_length=256)
    conversation_title: str = Field(max_length=160)
    surface: ActivitySurface
    # The workflow (task id) or helper agent run behind it; "" for a chat's own.
    source_id: str = Field(max_length=256)
    tool: str = Field(max_length=180)
    title: str = Field(max_length=160)
    app_id: str = Field(max_length=256)
    app_name: str = Field(max_length=128)
    # The card's words or the reviewed safe arguments, redacted; "In an incognito chat" for one.
    summary: str = Field(max_length=300)
    level: Literal["", "block", "approve", "auto", "full"]
    outcome: ActivityOutcome
    decided_by: Literal["none", "person", "reviewer", "hands_off", "rule", "chat_grant", "block", "policy",
                        "allowance"]
    reason: str = Field(max_length=180)
    risk: Literal["low", "medium", "high", "critical", "unknown", "payment"]
    # Still waiting for the person's answer (an "asked" row that isn't pending was never answered).
    pending: bool
    # The Always allow rule that allowed it ("" when none did).
    rule_id: str = Field(default="", max_length=32)


class ActivityPage(WireModel):
    schema_version: Literal[1]
    items: list[ActivityEntry] = Field(max_length=200)
    # Pass as ``before`` for the next (older) page; null at the end.
    next_before: int | None = Field(ge=1, le=9007199254740991)


class ActivitySummary(WireModel):
    """Monitor's line: actions since the person's midnight, how many asked them, how many they refused."""

    schema_version: Literal[1]
    total: int = Field(ge=0, le=2**31 - 1)
    asked: int = Field(ge=0, le=2**31 - 1)
    denied: int = Field(ge=0, le=2**31 - 1)


class ActivityExportRequest(WireModel):
    """The filters the page shows, for the CSV the person saves."""

    surface: Literal["", "chat", "workflow", "agent", "goal", "channel", "proactive", "developer"] = ""
    outcome: Literal["", "needed", "denied", "blocked", "payments"] = ""
    q: str = Field(default="", max_length=200)


class ActivityCleared(WireModel):
    schema_version: Literal[1]
    removed: int = Field(ge=0, le=2**31 - 1)


ApprovalRuleKind = Literal["app", "command", "move"]
RuleId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]


class ApprovalRuleDraft(WireModel):
    """What one "Always allow" rule covers, in words and in its parts (each shown by name, never a path)."""

    kind: ApprovalRuleKind
    # "Always allow Notion › Create a page", "Always allow `npm test` in row-bot", "Always allow moving and …".
    words: str = Field(max_length=800)
    app_name: str = Field(max_length=128)
    tool_title: str = Field(max_length=96)
    command: str = Field(max_length=500)
    folder_name: str = Field(max_length=260)


class ApprovalRuleView(ApprovalRuleDraft):
    rule_id: RuleId
    enabled: bool
    created_at: str = Field(max_length=40)
    last_used_at: str | None = Field(max_length=40)
    uses: int = Field(ge=0, le=2**31 - 1)


class ApprovalRulePage(WireModel):
    """Settings › System › Activity › Always allow: every rule, newest first."""

    schema_version: Literal[1]
    items: list[ApprovalRuleView] = Field(max_length=100)
    max_rules: int = Field(ge=1, le=100)


class ApprovalRuleCreate(WireModel):
    """Always allow… on a card: only the approval, as the person saw it (its nonce). The server makes the rule
    from the stored approval; the same command id then approves the card."""

    approval_id: OpaqueId
    nonce: Annotated[str, StringConstraints(min_length=32, max_length=256)]
    command_id: UUID


class ApprovalRuleUpdate(WireModel):
    """Switch a rule on or off, or change a command rule's exact command (checked again)."""

    enabled: bool | None = None
    command: str | None = Field(default=None, min_length=1, max_length=500)


class ApprovalRuleDryRunRequest(WireModel):
    """The draft from a card (``approval_id``), or a rule with an edited command (``rule_id``, ``command``)."""

    approval_id: OpaqueId | None = None
    rule_id: RuleId | None = None
    command: str | None = Field(default=None, min_length=1, max_length=500)


class ApprovalRuleCounts(WireModel):
    approved_by_you: int = Field(ge=0, le=2**31 - 1)
    denied: int = Field(ge=0, le=2**31 - 1)
    approved_by_reviewer: int = Field(ge=0, le=2**31 - 1)
    allowed_in_chat: int = Field(ge=0, le=2**31 - 1)
    changed: int = Field(ge=0, le=2**31 - 1)
    asked: int = Field(ge=0, le=2**31 - 1)


class ApprovalRuleExample(WireModel):
    at: str = Field(max_length=40)
    conversation_title: str = Field(max_length=160)
    title: str = Field(max_length=160)
    summary: str = Field(max_length=300)
    outcome: Literal["approved_by_you", "denied", "approved_by_reviewer", "allowed_in_chat", "changed", "asked"]


class ApprovalRuleDryRun(WireModel):
    """Would this have asked? What the draft rule would have allowed in the last 30 days (the activity log)."""

    schema_version: Literal[1]
    rule: ApprovalRuleDraft
    days: int = Field(ge=1, le=90)
    total: int = Field(ge=0, le=2**31 - 1)
    counts: ApprovalRuleCounts
    # Newest first, with any the person said no to first; at most 5.
    examples: list[ApprovalRuleExample] = Field(max_length=5)


class DreamRunRequest(WireModel):
    snapshot_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class DreamRunReview(WireModel):
    schema_version: Literal[1]
    snapshot_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    effects: list[
        Literal["knowledge_entities", "knowledge_relations", "dream_journal"]
    ] = Field(max_length=3)
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    review_id: str = Field(min_length=1, max_length=256)


class DreamRunPayload(WireModel):
    snapshot_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    review_id: str = Field(min_length=1, max_length=256)


class DreamRunCommand(WireModel):
    command_id: UUID
    client_session_id: UUID
    type: Literal["dream.run"]
    payload: DreamRunPayload


class DreamRunReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial", "rejected"]
    code: (
        Literal["dream_outcome_uncertain", "dream_failed", "dream_disabled"] | None
    ) = None
    summary: str = Field(max_length=512)
    merges: int = Field(ge=0, le=2147483647)
    enrichments: int = Field(ge=0, le=2147483647)
    inferred_relations: int = Field(ge=0, le=2147483647)
    errors: int = Field(ge=0, le=2147483647)


KnowledgeAction = Literal[
    "knowledge.create",
    "knowledge.edit",
    "knowledge.archive",
    "knowledge.restore",
    "knowledge.resolve",
    "knowledge.make_general",
]


class KnowledgeFields(WireModel):
    entity_type: Literal[
        "concept",
        "event",
        "fact",
        "media",
        "organisation",
        "person",
        "place",
        "preference",
        "project",
        "self_knowledge",
        "skill",
    ]
    subject: str = Field(max_length=256)
    description: str = Field(max_length=32768)
    aliases: str = Field(max_length=4096)
    tags: str = Field(max_length=4096)


class KnowledgeEntity(WireModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    fields: KnowledgeFields
    status: Literal["active", "archived", "needs_review", "superseded"]
    created_at: str = Field(max_length=128)
    updated_at: str = Field(max_length=128)
    saved_state: Literal["saved"]
    projection_state: Literal["unknown"]


class KnowledgeEditorState(WireModel):
    schema_version: Literal[1]
    entity: KnowledgeEntity | None
    entity_types: list[str] = Field(max_length=11)


class KnowledgeDraftInput(WireModel):
    entity_id: str | None = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    revision: str = Field(pattern=r"^([0-9a-f]{64})?$")
    fields: KnowledgeFields | None = None


class KnowledgeReviewRequest(WireModel):
    action: KnowledgeAction
    payload: KnowledgeDraftInput


class KnowledgeReview(WireModel):
    schema_version: Literal[1]
    action: KnowledgeAction
    entity_id: str | None = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    fields_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    reuse_entity_id: str | None = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    review_id: str = Field(min_length=1, max_length=128)


class KnowledgeLifecyclePayload(WireModel):
    entity_id: str | None = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    review_id: str = Field(min_length=1, max_length=128)


class KnowledgeWritePayload(KnowledgeLifecyclePayload):
    fields: KnowledgeFields


class KnowledgeReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial", "rejected"]
    code: Literal["knowledge_changed", "knowledge_outcome_uncertain"] | None = None
    entity_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    saved_state: Literal["saved"] | None = None
    projection_state: Literal["pending", "unknown"] | None = None
    reused: bool | None = None


KnowledgeMaintenanceAction = Literal[
    "knowledge.delete", "knowledge.delete.bulk", "knowledge.delete_all", "knowledge.forget_source"
]


class KnowledgeForgetSource(WireModel):
    """One chat or one document whose memories are forgotten (5.6 F2)."""
    kind: Literal["chat", "document"]
    id: str = Field(pattern=r"^[A-Za-z0-9:_.-]{1,128}$")


class KnowledgeDeleteTarget(WireModel):
    entity_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class KnowledgeMaintenanceRequest(WireModel):
    action: KnowledgeMaintenanceAction
    catalog_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    targets: list[KnowledgeDeleteTarget] = Field(max_length=100)
    # Only for knowledge.forget_source, whose review returns the selection's own catalog revision.
    source: KnowledgeForgetSource | None = None


class KnowledgeVaultLeaves(WireModel):
    """What of the wiki vault stays when the reviewed memories go, by name: a person's own notes (in ``folder``),
    articles with edits no sync took, those with a copy whose text can't be told apart, and vault folders that
    aren't connected (``away``). ``synced`` names memories with a section a sync may have taken from the vault: it
    goes with them."""
    folder: str = Field(max_length=64)
    notes: list[Annotated[str, StringConstraints(max_length=512)]] = Field(max_length=5)
    unsynced: list[Annotated[str, StringConstraints(max_length=512)]] = Field(max_length=5)
    whole: list[Annotated[str, StringConstraints(max_length=512)]] = Field(max_length=5)
    away: list[Annotated[str, StringConstraints(max_length=512)]] = Field(max_length=5)
    synced: list[Annotated[str, StringConstraints(max_length=512)]] = Field(max_length=5)
    notes_count: int = Field(ge=0, le=9007199254740991)
    unsynced_count: int = Field(ge=0, le=9007199254740991)
    whole_count: int = Field(ge=0, le=9007199254740991)
    away_count: int = Field(ge=0, le=9007199254740991)
    synced_count: int = Field(ge=0, le=9007199254740991)


class KnowledgeForgetKept(WireModel):
    """A memory a forget by source leaves. ``put_back``: what a chat's update changed in it can still be put back,
    until this forget. ``called_before``: its name until a chat gave it another."""
    entity_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    subject: str = Field(max_length=256)
    called_before: str = Field(default="", max_length=256)
    put_back: bool


class KnowledgeMaintenanceReview(WireModel):
    schema_version: Literal[1]
    action: KnowledgeMaintenanceAction
    catalog_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    targets: list[KnowledgeDeleteTarget] = Field(max_length=100)
    entity_count: int = Field(ge=0, le=9007199254740991)
    # Forget by source: the count comes first, with what stays and what can't be told apart.
    source: KnowledgeForgetSource | None = None
    link_count: int = Field(default=0, ge=0, le=9007199254740991)
    kept_elsewhere_count: int = Field(default=0, ge=0, le=9007199254740991)
    kept: list[KnowledgeForgetKept] = Field(default_factory=list, max_length=20)
    # Other memories whose Put it back goes with this forget, since nothing tells whose words those are.
    put_back_elsewhere: list[KnowledgeForgetKept] = Field(default_factory=list, max_length=20)
    # Memories in use again, because only a forgotten one had replaced them.
    returning_count: int = Field(default=0, ge=0, le=9007199254740991)
    returning: list[Annotated[str, StringConstraints(max_length=256)]] = Field(default_factory=list, max_length=5)
    unrecorded_count: int = Field(default=0, ge=0, le=9007199254740991)
    subjects: list[Annotated[str, StringConstraints(max_length=256)]] = Field(default_factory=list, max_length=5)
    vault: KnowledgeVaultLeaves | None = None
    side_effects: list[
        Literal[
            "entities",
            "relations",
            "lexical_index",
            "vector_index",
            "managed_wiki_files",
        ]
    ] = Field(max_length=5)
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    review_id: str = Field(min_length=1, max_length=256)


class KnowledgeMaintenancePayload(WireModel):
    catalog_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    targets: list[KnowledgeDeleteTarget] = Field(max_length=100)
    source: KnowledgeForgetSource | None = None
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    review_id: str = Field(min_length=1, max_length=256)


class KnowledgeMaintenanceCommand(WireModel):
    command_id: UUID
    client_session_id: UUID
    type: KnowledgeMaintenanceAction
    payload: KnowledgeMaintenancePayload


class KnowledgeForgetUndoReceipt(WireModel):
    command_id: UUID
    status: Literal["restored"]
    restored_count: int = Field(ge=0, le=9007199254740991)


class KnowledgeForgetCopy(WireModel):
    """A forget's kept copy that can still be brought back: its counts and times (none while a wrong clock makes
    them nonsense), never what it holds."""
    command_id: UUID
    forgotten_count: int = Field(ge=0, le=9007199254740991)
    link_count: int = Field(ge=0, le=9007199254740991)
    forgotten_at: str | None = Field(max_length=64)
    keep_until: str | None = Field(max_length=64)


class KnowledgeForgetCopies(WireModel):
    schema_version: Literal[1]
    copies: list[KnowledgeForgetCopy] = Field(max_length=50)


class KnowledgeForgetCopyReview(WireModel):
    """What stays in the wiki vault when a forget's kept copy is deleted now; none when nothing does."""
    command_id: UUID
    vault: KnowledgeVaultLeaves | None = None


class KnowledgeForgetCopyDeleted(WireModel):
    """The kept copy is gone; by name, the vault's articles that stay for the person to delete, and the vault folders
    that aren't connected, whose copies go once they are."""
    command_id: UUID
    status: Literal["deleted"]
    stays: list[Annotated[str, StringConstraints(max_length=512)]] = Field(max_length=5)
    away: list[Annotated[str, StringConstraints(max_length=512)]] = Field(max_length=5)
    stays_count: int = Field(ge=0, le=9007199254740991)
    away_count: int = Field(ge=0, le=9007199254740991)


class KnowledgeCleanupResult(WireModel):
    lexical_index: Literal["completed", "skipped", "failed"] | None = None
    vector_index: Literal["completed", "skipped", "failed"] | None = None
    wiki: Literal["completed", "skipped", "failed"] | None = None


class KnowledgeMaintenanceReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial", "rejected"]
    action: KnowledgeMaintenanceAction
    deleted: list[
        Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
    ] = Field(max_length=100)
    stale: list[
        Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
    ] = Field(max_length=100)
    missing: list[
        Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
    ] = Field(max_length=100)
    # The lists name at most 100 entries each; the counts are complete.
    deleted_count: int = Field(default=0, ge=0)
    stale_count: int = Field(default=0, ge=0)
    missing_count: int = Field(default=0, ge=0)
    # Forget by source: the links that went with it, and until when Undo puts it all back.
    links_deleted_count: int = Field(default=0, ge=0)
    undo_until: str | None = Field(default=None, max_length=64)
    cleanup: KnowledgeCleanupResult
    code: (
        Literal[
            "knowledge_changed",
            "knowledge_cleanup_partial",
            "knowledge_outcome_uncertain",
        ]
        | None
    ) = None


KnowledgeId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
KnowledgeRevision = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
KnowledgeRelationAction = Literal[
    "knowledge.relation.add", "knowledge.relation.remove", "knowledge.supersede"
]


class KnowledgeRelation(WireModel):
    id: KnowledgeId
    source_id: KnowledgeId
    target_id: KnowledgeId
    relation_type: str = Field(max_length=64)
    confidence: float = Field(ge=0, le=1)
    revision: KnowledgeRevision
    peer_id: KnowledgeId
    peer_subject: str = Field(max_length=256)
    truncated: bool


class KnowledgeRelationPage(WireModel):
    schema_version: Literal[1]
    revision: str = Field(max_length=128)
    items: list[KnowledgeRelation] = Field(max_length=50)
    total: int | None = Field(ge=0, le=9007199254740991)
    next_cursor: str | None = Field(max_length=2048)
    availability: Literal["available", "missing", "unavailable"]


class KnowledgeRelationAddInput(WireModel):
    source_id: KnowledgeId
    target_id: KnowledgeId
    source_revision: KnowledgeRevision
    target_revision: KnowledgeRevision
    relation_type: str = Field(min_length=1, max_length=64)


class KnowledgeRelationRemoveInput(WireModel):
    relation_id: KnowledgeId
    relation_revision: KnowledgeRevision
    source_revision: KnowledgeRevision
    target_revision: KnowledgeRevision


class KnowledgeSupersedeInput(WireModel):
    old_id: KnowledgeId
    new_id: KnowledgeId
    old_revision: KnowledgeRevision
    new_revision: KnowledgeRevision


class KnowledgeRelationReviewRequest(WireModel):
    action: KnowledgeRelationAction
    payload: (
        KnowledgeRelationAddInput
        | KnowledgeRelationRemoveInput
        | KnowledgeSupersedeInput
    )


class KnowledgeRelationReview(WireModel):
    schema_version: Literal[1]
    action: KnowledgeRelationAction
    entity_ids: list[KnowledgeId] = Field(min_length=2, max_length=2)
    entity_revisions: list[KnowledgeRevision] = Field(min_length=2, max_length=2)
    relation_id: KnowledgeId | None
    relation_revision: KnowledgeRevision
    intent_digest: KnowledgeRevision
    review_id: str = Field(min_length=1, max_length=128)


class KnowledgeRelationAddPayload(KnowledgeRelationAddInput):
    review_id: str = Field(min_length=1, max_length=128)


class KnowledgeRelationRemovePayload(KnowledgeRelationRemoveInput):
    review_id: str = Field(min_length=1, max_length=128)


class KnowledgeSupersedePayload(KnowledgeSupersedeInput):
    review_id: str = Field(min_length=1, max_length=128)


class KnowledgeRelationReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial", "rejected"]
    code: (
        Literal["relation_changed_or_invalid", "knowledge_outcome_uncertain"] | None
    ) = None
    outcome: Literal["saved", "removed", "superseded"] | None = None
    entity_ids: list[KnowledgeId] | None = Field(
        default=None, min_length=2, max_length=2
    )
    relation_id: KnowledgeId | None = None
    projection_state: Literal["pending", "unknown"] | None = None


DocumentControlAction = Literal[
    "document.batch.pause",
    "document.batch.resume",
    "document.batch.cancel",
    "document.job.cancel",
    "document.job.retry",
    "document.jobs.clear_finished",
]


class DocumentProcessingReviewRequest(WireModel):
    batch_id: KnowledgeId
    revision: KnowledgeRevision
    # "search" only makes the documents searchable: no model reads them.
    depth: Literal["read", "search"] = "read"


class DocumentProcessingChat(WireModel):
    provider_id: str = Field(min_length=1, max_length=128)
    model_ref: str = Field(min_length=1, max_length=512)
    # "remote" is a server the person connected, by its name; "cloud" a known cloud provider.
    execution_location: Literal["local", "remote", "cloud", "unknown"]
    connection: str = Field(default="", max_length=128)


class DocumentProcessingEmbedding(WireModel):
    provider: str = Field(min_length=1, max_length=128)
    execution_location: Literal["local", "remote"]


class DocumentProcessingReview(DocumentProcessingReviewRequest):
    schema_version: Literal[1]
    action: Literal["document.batch.process"]
    conversation_id: KnowledgeId
    policy_digest: KnowledgeRevision
    provider_work: Literal[True]
    knowledge_projection_scope: Literal["saved_knowledge"]
    chat: DocumentProcessingChat
    embedding: DocumentProcessingEmbedding
    # Memory is off, so the depth is "search" whatever was asked.
    memory_off: bool = False
    # Whether the person has to be asked first: its text goes to a model that isn't on this computer and they haven't
    # said yes to that for it, or they chose to only make it searchable before.
    asks: bool = True
    review_id: str = Field(min_length=1, max_length=128)


class DocumentProcessingPayload(DocumentProcessingReviewRequest):
    conversation_id: KnowledgeId
    review_id: str = Field(min_length=1, max_length=128)


class DocumentProcessingReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial"]
    code: Literal["document_processing_uncertain"] | None = None
    batch_id: KnowledgeId | None = None
    processing: Literal["admitted"] | None = None


class DocumentKeepReviewRequest(WireModel):
    attachment_ref: str = Field(min_length=1, max_length=256)


class DocumentKeepReview(WireModel):
    """What Keep in Knowledge would do with a chat's file (H2); nothing has happened yet."""

    schema_version: Literal[1]
    action: Literal["document.keep"]
    conversation_id: KnowledgeId
    attachment_ref: str = Field(min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=256)
    size_bytes: int = Field(ge=1, le=256 * 1024**2)
    state: Literal["ready", "in_knowledge", "adding", "no_text", "unreadable"]
    document_id: KnowledgeId | None
    # About how many times the model is called to read all of it.
    reads: int | None = Field(ge=0)
    chat: DocumentProcessingChat | None
    embedding: DocumentProcessingEmbedding | None
    # Memory is off, so it is only made searchable, whatever is asked.
    memory_off: bool = False
    review_id: str | None = Field(max_length=128)


class DocumentKeepPayload(WireModel):
    conversation_id: KnowledgeId
    attachment_ref: str = Field(min_length=1, max_length=256)
    depth: Literal["read", "search"]
    review_id: str = Field(min_length=1, max_length=128)


class DocumentKeepReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial"]
    code: Literal["document_upload_uncertain"] | None = None
    batch_id: KnowledgeId | None = None
    document_id: KnowledgeId | None = None
    # "paused": kept, and waiting in Knowledge for the person to start reading it.
    processing: Literal["admitted", "paused", "duplicate"] | None = None


class DocumentUploadFile(WireModel):
    name: str = Field(min_length=1, max_length=256)
    size_bytes: int = Field(ge=1, le=256 * 1024**2)


class DocumentUploadReviewRequest(WireModel):
    files: list[DocumentUploadFile] = Field(min_length=1, max_length=50)


class DocumentUploadPayload(DocumentUploadReviewRequest):
    review_id: str = Field(min_length=1, max_length=128)


class DocumentUploadReview(DocumentUploadPayload):
    schema_version: Literal[1]
    action: Literal["document.upload"]
    file_count: int = Field(ge=1, le=50)
    total_bytes: int = Field(ge=1, le=50 * 256 * 1024**2)
    intent_digest: KnowledgeRevision
    processing: Literal["paused"]
    provider_work: Literal[False]


class DocumentUploadedFile(DocumentUploadFile):
    id: KnowledgeId
    status: Literal["queued", "skipped_duplicate"]


class DocumentUploadReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial", "rejected"]
    code: Literal["document_upload_uncertain"] | None = None
    batch_id: KnowledgeId | None = None
    processing: Literal["paused"] | None = None
    files: list[DocumentUploadedFile] | None = Field(
        default=None, min_length=1, max_length=50
    )


class DocumentQueueItem(WireModel):
    id: KnowledgeId
    batch_id: KnowledgeId | None
    name: str = Field(max_length=256)
    status: str = Field(min_length=1, max_length=64)
    stage: str | None = Field(max_length=64)
    pause_requested: bool
    cancel_requested: bool
    attempt: int | None = Field(ge=0, le=2**53 - 1)
    index_current: int | None = Field(ge=0, le=2**53 - 1)
    index_total: int | None = Field(ge=0, le=2**53 - 1)
    extraction_current: int | None = Field(ge=0, le=2**53 - 1)
    extraction_total: int | None = Field(ge=0, le=2**53 - 1)
    error_code: str | None = Field(max_length=128)
    revision: KnowledgeRevision
    document_count: int | None = Field(default=None, ge=0, le=2**53 - 1)
    # A batch's failed documents; one failure pauses the rest (B330).
    failed_count: int | None = Field(default=None, ge=0, le=2**53 - 1)
    # Why Row-Bot stopped a batch, or what a queued one waits for.
    reason: Literal["restarted", "changed", "approval", "saving", "asks", "no_model", "other_process"] | None = None
    # Who a waiting upload would be sent to, when that isn't this computer.
    sends_to: str | None = Field(default=None, max_length=256)


class DocumentQueuePage(WireModel):
    schema_version: Literal[1]
    revision: KnowledgeRevision
    items: list[DocumentQueueItem] = Field(max_length=50)
    total: int | None = Field(ge=0, le=2**53 - 1)
    next_cursor: str | None = Field(max_length=2048)
    availability: Literal["available", "missing", "unavailable"]


WikiAction = Literal[
    "wiki.configure", "wiki.publish", "wiki.rebuild", "wiki.import", "wiki.sync"
]


class WikiStatus(WireModel):
    schema_version: Literal[1]
    revision: KnowledgeRevision
    enabled: bool
    availability: Literal["available", "scope_required", "unavailable"]
    scope_id: str | None = Field(max_length=256)
    articles: int | None = Field(ge=0, le=100000)
    edited: int | None = Field(ge=0, le=100000)
    conflicts: int | None = Field(ge=0, le=100000)


class WikiArticleSummary(WireModel):
    article_id: KnowledgeRevision
    entity_id: KnowledgeId | None
    title: str = Field(max_length=256)
    status: Literal[
        "unmanaged", "conflict", "unchanged", "edited", "legacy_review", "missing"
    ]
    vault_hash: KnowledgeRevision | None
    db_revision: KnowledgeRevision | None


class WikiArticlePage(WireModel):
    schema_version: Literal[1]
    revision: KnowledgeRevision
    scope_id: str = Field(min_length=1, max_length=256)
    items: list[WikiArticleSummary] = Field(max_length=50)
    total: int = Field(ge=0, le=100000)
    next_cursor: str | None = Field(max_length=2048)


class WikiArticle(WireModel):
    article_id: KnowledgeRevision
    entity_id: KnowledgeId | None
    title: str = Field(max_length=256)
    vault_text: str = Field(max_length=192 * 1024)
    vault_hash: KnowledgeRevision
    database_text: str | None = Field(max_length=192 * 1024)
    db_revision: KnowledgeRevision | None


class WikiConfigureInput(WireModel):
    revision: KnowledgeRevision
    enabled: bool


class WikiPublishInput(WireModel):
    revision: KnowledgeRevision
    entity_id: KnowledgeId


class WikiRebuildInput(WireModel):
    revision: KnowledgeRevision


class WikiImportInput(WireModel):
    revision: KnowledgeRevision
    article_ids: list[KnowledgeRevision] = Field(min_length=1, max_length=50)


class WikiReviewRequest(WireModel):
    action: WikiAction
    folder_grant: str = Field(min_length=1, max_length=256)
    payload: WikiConfigureInput | WikiPublishInput | WikiRebuildInput | WikiImportInput


class WikiReview(WireModel):
    schema_version: Literal[1]
    action: WikiAction
    scope_id: str = Field(min_length=1, max_length=256)
    revision: KnowledgeRevision
    source_revision: KnowledgeRevision | None
    vault_revision: KnowledgeRevision | None
    articles: list[WikiArticle] = Field(max_length=50)
    enabled: bool | None
    entity_id: KnowledgeId | None = None
    entity_revision: KnowledgeRevision | None = None
    action_digest: KnowledgeRevision
    review_id: str = Field(min_length=1, max_length=128)


class WikiConfigurePayload(WikiConfigureInput):
    review_id: str = Field(min_length=1, max_length=128)
    folder_grant: str = Field(min_length=1, max_length=256)


class WikiPublishPayload(WikiPublishInput):
    review_id: str = Field(min_length=1, max_length=128)
    folder_grant: str = Field(min_length=1, max_length=256)


class WikiRebuildPayload(WikiRebuildInput):
    review_id: str = Field(min_length=1, max_length=128)
    folder_grant: str = Field(min_length=1, max_length=256)


class WikiImportPayload(WikiImportInput):
    review_id: str = Field(min_length=1, max_length=128)
    folder_grant: str = Field(min_length=1, max_length=256)


class WikiArticleLeft(WireModel):
    """An edited article a sync left as it is, and why."""

    title: str = Field(max_length=256)
    reason: Literal[
        "unreadable", "title", "details", "connection", "both_changed", "changed_meanwhile",
        "forgotten", "failed"
    ]


class WikiReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial"]
    action: WikiAction
    count: int = Field(ge=0, le=100000)
    conflicts: int = Field(ge=0, le=100000)
    code: Literal["wiki_conflict", "wiki_outcome_uncertain"] | None
    left: list[WikiArticleLeft] = Field(default_factory=list, max_length=50)


class WikiOpenFolderResult(WireModel):
    status: Literal["opened", "unavailable", "not_found", "denied"]


ChannelOperation = Literal["configure", "start", "stop", "pair", "revoke", "test", "reset"]


class ChannelSource(WireModel):
    kind: Literal["core", "plugin", "unknown"]
    label: str = Field(max_length=160)


class ChannelFieldStatus(WireModel):
    key: OpaqueId
    label: str = Field(max_length=160)
    field_type: Literal["text", "password", "number", "slider", "toggle"]
    storage: Literal["env", "config"]
    help_text: str = Field(max_length=512)
    configured: bool | None
    source: str = Field(max_length=64)
    fingerprint: str = Field(max_length=128)
    # What the service said a saved secret reaches ("@row_bot in Acme"), checked when it was saved (S1).
    checked_as: str | None = Field(default=None, max_length=200)
    checked_link: str | None = Field(default=None, max_length=2000)
    # Values a checked secret offers this field to pick from instead of typing (SMS1: the Twilio account's numbers).
    choices: list[Annotated[str, Field(max_length=64)]] | None = Field(default=None, max_length=50)
    externally_managed: bool
    writable: bool
    # A switch's current value (field_type "toggle" only); other fields never show theirs.
    value: bool | None = None


class PairedChannelIdentity(WireModel):
    identity_id: KnowledgeRevision
    display_name: str = Field(max_length=160)
    hint: str = Field(max_length=32)


class ChannelActivity(WireModel):
    kind: Literal["last_inbound"]
    recency: Literal["recent", "within_hour", "within_day", "older", "none", "unknown"]


class ChannelAvailability(WireModel):
    configuration: Literal["available", "limited"]
    lifecycle: Literal["available", "configuration_required"]
    pairing: Literal["available", "unsupported", "unavailable"]
    monitor: Literal["available", "unavailable"]


class ChannelStatus(WireModel):
    schema_version: Literal[1]
    channel_id: OpaqueId
    display_name: str = Field(max_length=160)
    source: ChannelSource
    revision: KnowledgeRevision
    configured: bool | None
    running: bool | None
    activity: Literal["recent", "within_hour", "within_day", "older", "none", "unknown"]
    activity_history: list[ChannelActivity] = Field(max_length=1)
    fields: list[ChannelFieldStatus] = Field(max_length=64)
    paired_identities: list[PairedChannelIdentity] = Field(max_length=128)
    capabilities: list[str] = Field(max_length=16)
    # The connect sheet (Phase 15): a code-linked channel's state (WhatsApp;
    # the code only through the owner's own read), where a service reaches a
    # channel that needs a public address, why it can't, and whether a test
    # message to the person's own account is possible.
    link_state: Literal["starting", "scan", "linked"] | None = None
    public_address: str | None = Field(default=None, max_length=2048)
    reachability_problem: str | None = Field(default=None, max_length=512)
    can_test: bool = False
    availability: ChannelAvailability


class ChannelLink(WireModel):
    state: Literal["starting", "scan", "linked"] | None
    code: str | None = Field(default=None, max_length=4096)


class ChannelPage(WireModel):
    schema_version: Literal[1]
    total: int = Field(ge=0, le=128)
    items: list[ChannelStatus] = Field(max_length=50)
    truncated: bool


class ChannelActionRequest(WireModel):
    channel_id: OpaqueId
    revision: KnowledgeRevision
    operation: ChannelOperation
    field_key: OpaqueId | None
    value: bool | str | int | float | None
    identity_id: KnowledgeRevision | None


class ChannelActionReview(WireModel):
    channel_id: OpaqueId
    revision: KnowledgeRevision
    operation: ChannelOperation
    field_key: OpaqueId | None
    identity_id: KnowledgeRevision | None
    action_digest: KnowledgeRevision
    review_id: str = Field(min_length=1, max_length=128)


class ChannelActionPayload(ChannelActionRequest):
    review_id: str = Field(min_length=1, max_length=128)


class ChannelReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial", "rejected"]
    operation: ChannelOperation | None = None
    code: str | None = Field(default=None, max_length=128)
    # What a secret being saved reaches ("@row_bot in Acme"), or why the service refused it.
    detail: str | None = Field(default=None, max_length=300)
    pairing_code: str | None = Field(default=None, max_length=32)
    channel: ChannelStatus | None = None


class PluginCapability(WireModel):
    available: bool
    code: str | None = Field(max_length=128)


class PluginCatalogItem(WireModel):
    plugin_id: OpaqueId
    name: str = Field(max_length=256)
    version: str = Field(max_length=64)
    description: str = Field(max_length=2048)
    source: Literal["installed", "marketplace"]
    installed: bool
    enabled: bool
    setup_complete: bool
    health: str = Field(max_length=64)
    update_version: str | None = Field(max_length=64)
    permissions: list[str] = Field(max_length=64)
    provides: dict[str, int]
    manifest_revision: KnowledgeRevision | None
    source_label: str = Field(default="", max_length=256)
    checksum: str = Field(default="", max_length=128)
    verified: bool = False
    capabilities: dict[str, PluginCapability]


class PluginCatalogPage(WireModel):
    schema_version: Literal[1]
    revision: KnowledgeRevision
    availability: Literal["available", "unavailable"]
    items: list[PluginCatalogItem] = Field(max_length=50)
    total: int = Field(ge=0, le=2000)
    next_cursor: str | None = Field(max_length=2048)
    # Over every plugin, whatever the tab or search shows (B120).
    installed_count: int = Field(default=0, ge=0, le=2000)
    attention_count: int = Field(default=0, ge=0, le=2000)


class PluginField(WireModel):
    name: OpaqueId
    label: str = Field(max_length=128)
    type: str = Field(max_length=64)
    required: bool
    options: list[str] = Field(max_length=128)
    configured: bool
    value: Any = None
    minimum: int | float | None = None
    maximum: int | float | None = None


class PluginHealthCheck(WireModel):
    label: str = Field(max_length=128)
    status: str = Field(max_length=64)


class PluginHealth(WireModel):
    status: str = Field(max_length=64)
    checks: list[PluginHealthCheck] = Field(max_length=64)


class PluginSignIn(WireModel):
    label: str = Field(max_length=128)
    kind: str = Field(max_length=64)


class PluginDetail(WireModel):
    schema_version: Literal[1]
    plugin_id: OpaqueId
    revision: KnowledgeRevision
    name: str = Field(max_length=256)
    version: str = Field(max_length=64)
    description: str = Field(max_length=2048)
    enabled: bool
    settings: list[PluginField] = Field(max_length=128)
    secrets: list[PluginField] = Field(max_length=128)
    health: PluginHealth
    permissions: list[str] = Field(max_length=64)
    capabilities: dict[str, PluginCapability]
    # The plugin's connect sheet (parity row 39): its README as setup steps,
    # the sign-ins it declares, and the marketplace changelog link.
    guide: str = Field(default="", max_length=32768)
    sign_in: list[PluginSignIn] = Field(default_factory=list, max_length=16)
    changelog_url: str | None = Field(default=None, max_length=2048)


PluginAction = Literal[
    "plugin.enable",
    "plugin.disable",
    "plugin.configure",
    "plugin.test",
    "plugin.install",
    "plugin.update",
    "plugin.remove",
]


class PluginReviewRequest(WireModel):
    action: PluginAction
    payload: dict[str, Any]


class PluginReview(WireModel):
    schema_version: Literal[1]
    plugin_id: OpaqueId
    action: PluginAction
    revision: KnowledgeRevision
    action_digest: KnowledgeRevision
    changes: dict[str, Any]
    disclosures: list[str] = Field(max_length=8)
    review_id: str = Field(min_length=1, max_length=128)


class PluginTogglePayload(WireModel):
    plugin_id: OpaqueId
    revision: KnowledgeRevision
    action_digest: KnowledgeRevision
    review_id: str = Field(min_length=1, max_length=128)


class PluginConfigurePayload(PluginTogglePayload):
    settings: dict[str, Any]
    secrets: dict[str, Any]


class PluginReceiptItem(WireModel):
    plugin_id: OpaqueId
    action: PluginAction
    enabled: bool | None = None
    revision: KnowledgeRevision | None = None


class PluginReceipt(WireModel):
    command_id: UUID
    status: Literal["accepted", "completed", "partial", "rejected"]
    code: str | None = Field(default=None, max_length=128)
    plugin: PluginReceiptItem | None = None


SkillAction = Literal[
    "skill.preference",
    "skill.create",
    "skill.import",
    "skill.edit",
    "skill.duplicate",
    "skill.delete",
    "skill.proposal.apply",
    "skill.proposal.reject",
    "skill.proposal.edit",
]


class SkillSummary(WireModel):
    id: OpaqueId
    display_name: str = Field(max_length=128)
    icon: str = Field(max_length=32)
    description: str = Field(max_length=1024)
    source: Literal["user", "bundled"]
    public: bool = False
    version: str = Field(max_length=32)
    tags: list[str] = Field(max_length=32)
    activation: dict[str, list[str]]
    available: bool
    pinned: bool
    editable: bool
    tool_guide: bool
    revision: KnowledgeRevision
    instructions_preview: str = Field(max_length=320)
    truncated: bool
    # Say to run: phrases the person set in Settings that, said alone in Talk, use this skill.
    say_to_run: list[str] = Field(default_factory=list, max_length=3)


class SkillPage(WireModel):
    schema_version: Literal[1]
    revision: str = Field(min_length=1, max_length=128)
    availability: Literal["available", "missing", "unavailable"]
    items: list[SkillSummary] = Field(max_length=50)
    total: int | None = Field(ge=0, le=100000)
    next_cursor: str | None = Field(max_length=2048)


class SkillDetailSummary(SkillSummary):
    instructions: str = Field(max_length=48 * 1024)


class SkillDetail(WireModel):
    schema_version: Literal[1]
    library_revision: str = Field(min_length=1, max_length=128)
    skill: SkillDetailSummary


class SkillProposal(WireModel):
    id: str = Field(min_length=1, max_length=128)
    type: Literal["create_skill", "patch_skill", "consolidate_skills"]
    title: str = Field(max_length=256)
    rationale: str = Field(max_length=4096)
    risk: Literal["low", "medium", "high"]
    status: str = Field(max_length=64)
    preview: dict[str, Any]


class SkillProposalPage(WireModel):
    schema_version: Literal[1]
    revision: str = Field(min_length=1, max_length=128)
    items: list[SkillProposal] = Field(max_length=100)
    truncated: bool


class SkillReviewRequest(WireModel):
    action: SkillAction
    payload: dict[str, Any]


class SkillReview(WireModel):
    schema_version: Literal[1]
    action: SkillAction
    revision: str = Field(min_length=1, max_length=128)
    target: str = Field(min_length=1, max_length=128)
    before_revision: KnowledgeRevision | None
    after: dict[str, Any] | None
    action_digest: KnowledgeRevision
    review_id: str = Field(min_length=1, max_length=128)


class SkillPreferencePayload(WireModel):
    revision: str = Field(min_length=1, max_length=128)
    name: OpaqueId
    preference: Literal["availability", "pin_defaults", "say_to_run"]
    # A switch for availability and pin_defaults; up to three phrases for say_to_run.
    value: bool | list[Annotated[str, StringConstraints(max_length=256)]]
    review_id: str = Field(min_length=1, max_length=128)


class SkillCreatePayload(WireModel):
    revision: str = Field(min_length=1, max_length=128)
    name: OpaqueId
    fields: dict[str, Any]
    review_id: str = Field(min_length=1, max_length=128)


class SkillImportPayload(WireModel):
    revision: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=256 * 1024)
    review_id: str = Field(min_length=1, max_length=128)


class SkillEditPayload(WireModel):
    revision: str = Field(min_length=1, max_length=128)
    name: OpaqueId
    skill_revision: KnowledgeRevision
    fields: dict[str, Any]
    review_id: str = Field(min_length=1, max_length=128)


class SkillDuplicatePayload(WireModel):
    revision: str = Field(min_length=1, max_length=128)
    name: OpaqueId
    new_name: OpaqueId
    review_id: str = Field(min_length=1, max_length=128)


class SkillDeletePayload(WireModel):
    revision: str = Field(min_length=1, max_length=128)
    name: OpaqueId
    skill_revision: KnowledgeRevision
    review_id: str = Field(min_length=1, max_length=128)


class SkillProposalPayload(WireModel):
    revision: str = Field(min_length=1, max_length=128)
    proposal_id: str = Field(min_length=1, max_length=128)
    reason: str = Field(max_length=1024)
    review_id: str = Field(min_length=1, max_length=128)


class SkillProposalEditPayload(WireModel):
    """The person's edit of a skill drafted from a chat (C1): its words only; the name stays."""
    revision: str = Field(min_length=1, max_length=128)
    proposal_id: str = Field(min_length=1, max_length=128)
    fields: dict[str, Any]
    review_id: str = Field(min_length=1, max_length=128)


SkillDraftLine = Annotated[str, StringConstraints(max_length=600)]


class SkillDraftOverlap(WireModel):
    name: str = Field(max_length=128)
    display_name: str = Field(max_length=128)
    score: float = Field(ge=0, le=1)


class SkillDraftView(WireModel):
    """A skill drafted from a chat, for the review sheet: its fields and the SKILL.md they make."""
    proposal_id: str = Field(min_length=1, max_length=128)
    proposal_status: str = Field(max_length=64)
    name: str = Field(max_length=64)
    display_name: str = Field(max_length=128)
    icon: str = Field(max_length=32)
    description: str = Field(max_length=1024)
    when_to_use: str = Field(max_length=1200)
    inputs: list[SkillDraftLine] = Field(max_length=12)
    steps: list[SkillDraftLine] = Field(max_length=12)
    checks: list[SkillDraftLine] = Field(max_length=12)
    instructions: str = Field(max_length=16_400)
    why: str = Field(max_length=400)
    source_title: str = Field(max_length=200)
    overlaps: list[SkillDraftOverlap] = Field(max_length=3)
    errors: list[Annotated[str, StringConstraints(max_length=240)]] = Field(max_length=6)
    warnings: list[Annotated[str, StringConstraints(max_length=240)]] = Field(max_length=6)
    # Show Row-Bot how (C3): the steps the person showed, for "What you showed" (empty otherwise).
    shown: list[Annotated[str, StringConstraints(max_length=400)]] = Field(default_factory=list, max_length=200)


class SkillOfferView(WireModel):
    """"Save as a skill" under one reply (C1): offered, drafted, saved, rejected or dismissed."""
    id: OpaqueId
    message_id: str = Field(max_length=256)
    origin: Literal["offered", "manual", "demo"]
    status: Literal["offered", "drafted", "saved", "rejected", "dismissed"]
    task_name: str = Field(max_length=80)
    why: str = Field(max_length=400)
    created_at: str = Field(max_length=64)
    proposal_id: str | None = Field(max_length=128)
    skill_id: str | None = Field(max_length=128)
    draft: SkillDraftView | None


class SkillOfferPage(WireModel):
    conversation_id: OpaqueId
    revision: str = Field(min_length=1, max_length=128)
    items: list[SkillOfferView] = Field(max_length=50)


class SkillDemoDraftRequest(WireModel):
    """Draft a skill from the steps the person showed (C3), with their optional "What is this for?"."""
    purpose: str = Field(default="", max_length=200)


class SkillTryResult(WireModel):
    """Try it: a new chat with the skill pinned and its request in the composer, not sent."""
    conversation_id: OpaqueId
    text: str = Field(max_length=2000)


class SkillDraftRequest(WireModel):
    """Draft a skill from the turn that ends with ``message_id``: an offer taken up, or "Save as skill"."""
    message_id: str = Field(min_length=1, max_length=256)
    offer_id: OpaqueId | None = None


class SkillReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial", "rejected"]
    action: SkillAction
    skill_id: str | None = Field(max_length=128)
    revision: str | None = Field(max_length=128)
    code: str | None = Field(max_length=128)


GoalStatus = Literal[
    "active",
    "paused",
    "waiting_approval",
    "blocked",
    "completed",
    "cleared",
]
GoalOperation = Literal["start", "pause", "resume", "complete", "clear", "edit"]
# A goal's check (B3): '' before the goal looks done, then pending, running, passed, failed or error.
GoalCheckState = Literal["", "pending", "running", "passed", "failed", "error"]


class GoalCheckResult(WireModel):
    exit_code: int | None
    started_at: str = Field(max_length=64)
    finished_at: str = Field(max_length=64)
    duration_seconds: int = Field(ge=0)
    # The last 2,000 characters of its output, redacted.
    output_tail: str = Field(max_length=8193)


class GoalCheck(WireModel):
    command: str = Field(min_length=1, max_length=2049)
    runs_in: str = Field(max_length=257)
    state: GoalCheckState
    result: GoalCheckResult | None


class GoalCheckPlace(WireModel):
    """Where a check set now would run, and the code folder's own commands to suggest."""

    available: bool
    runs_in: str = Field(max_length=257)
    suggestions: list[str] = Field(max_length=4)


class GoalCheckClassification(WireModel):
    shell: Literal["safe", "needs_approval", "private_data", "blocked"]
    action: str = Field(max_length=64)
    read_only: bool


class GoalCheckReview(WireModel):
    """What the person approves with Confirm: this command, in this folder, at this level."""

    command: str = Field(min_length=1, max_length=500)
    workspace_id: str = Field(max_length=128)
    runs_in: str = Field(max_length=300)
    level: Literal["block", "approve", "auto", "full"]
    classification: GoalCheckClassification


class GoalSummary(WireModel):
    id: str = Field(min_length=1, max_length=128)
    scope: Literal["conversation"]
    conversation_id: str = Field(min_length=1, max_length=256)
    objective: str = Field(max_length=4096)
    status: GoalStatus
    revision: str = Field(pattern=r"^(0|[1-9][0-9]{0,19})$")
    turns_used: int = Field(ge=0)
    token_budget: int = Field(ge=0)
    tokens_used: int = Field(ge=0)
    # When it started: Keep going has no turn or time limit (5.6 K1).
    started_at: str = Field(max_length=64)
    # When it was done, for a finished run's Done row; "" while it goes on.
    finished_at: str = Field(default="", max_length=64)
    last_progress: str = Field(max_length=2049)
    last_reason: str = Field(max_length=2049)
    evidence: list[str] = Field(max_length=10)
    blockers: list[str] = Field(max_length=10)
    active_profile_id: str = Field(max_length=256)
    # What done means in the person's words, and the check that must pass (B3).
    done_means: str = Field(max_length=4097)
    check: GoalCheck | None


class GoalSpend(WireModel):
    """What a Keep going run has cost since it started: free on the person's own server, a plan's allowance, or an
    approximate price where the provider or catalog gives one (``None`` when unknown)."""

    billing: Literal["local", "plan", "paid"]
    cost_usd: float | None = Field(default=None, ge=0)
    # "local" only: every call ran on this computer, none on the person's server elsewhere.
    on_this_computer: bool = False


class GoalPage(WireModel):
    schema_version: Literal[1]
    scope: Literal["conversation"]
    conversation_id: str = Field(min_length=1, max_length=256)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    current_goal_id: str | None = Field(max_length=128)
    current_revision: str = Field(max_length=20)
    items: list[GoalSummary] = Field(max_length=50)
    total: int = Field(ge=0, le=500)
    next_cursor: str | None = Field(max_length=80)
    check_place: GoalCheckPlace
    # What the current run has cost so far, for its row (5.6 K1).
    spend: GoalSpend | None = None


class GoalDetail(WireModel):
    schema_version: Literal[1]
    goal: GoalSummary


class GoalCommandPayload(WireModel):
    conversation_id: str = Field(min_length=1, max_length=256)
    goal_id: str | None = Field(max_length=128)
    revision: str = Field(max_length=20)
    operation: GoalOperation
    objective: str | None = Field(max_length=4096)
    reason: str | None = Field(max_length=1024)
    # A start (B3): what done means, and the command that must exit 0 first. An edit changes one of them.
    done_means: str | None = Field(default=None, max_length=1000)
    check_command: str | None = Field(default=None, max_length=500)
    # The files sent with a start: they show with the person's message, and the first step reads them.
    attachment_refs: list[str] = Field(default_factory=list, max_length=32)


class GoalReview(GoalCommandPayload):
    schema_version: Literal[1]
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    disclosures: list[str] = Field(max_length=8)
    check: GoalCheckReview | None = None
    review_id: str = Field(min_length=1, max_length=128)


class GoalCommandWirePayload(GoalCommandPayload):
    review_id: str = Field(min_length=1, max_length=128)


class GoalReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial"]
    operation: GoalOperation | None = None
    goal: GoalSummary | None = None
    code: str | None = Field(default=None, max_length=128)


ProfileScope = Literal["system", "user", "workspace", "plugin", "imported"]
ProfileOperation = Literal["create", "edit", "duplicate", "delete", "enable", "disable"]


class ProfileInstructionEdit(WireModel):
    mode: Literal["replace_only"]
    stored: bool


class ProfileSummary(WireModel):
    id: str = Field(min_length=1, max_length=256)
    slug: str = Field(min_length=1, max_length=64)
    display_name: str = Field(min_length=1, max_length=160)
    description: str = Field(max_length=1024)
    when_to_use: str = Field(max_length=1024)
    scope: ProfileScope
    surface_scope: Literal["global"]
    source: str = Field(max_length=128)
    group: str = Field(default="", max_length=64)
    icon: str = Field(default="", max_length=32)
    enabled: bool
    editable: bool
    revision: str = Field(pattern=r"^[1-9][0-9]{0,19}$")
    capability: Literal["read_only", "write_capable", "orchestrator"]
    skills: list[str] = Field(max_length=100)
    context_mode: Literal["auto", "focused", "recent", "full", "empty", "resume"]
    workspace_mode: Literal["auto", "read_only", "single_writer", "worktree"]
    approval_mode: ProfileApprovalLevel
    instructions_preview: Literal[""]
    instructions_truncated: bool
    instruction_edit: ProfileInstructionEdit | None = None


class ProfilePage(WireModel):
    schema_version: Literal[1]
    scope: Literal["global"]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    items: list[ProfileSummary] = Field(max_length=50)
    total: int = Field(ge=0, le=500)
    next_cursor: str | None = Field(max_length=80)


class ProfileDetail(WireModel):
    schema_version: Literal[1]
    profile: ProfileSummary


class ProfileInstructions(WireModel):
    """A profile's stored instructions, read only when the person asks to see them (F15)."""

    schema_version: Literal[1]
    profile_id: str = Field(min_length=1, max_length=256)
    revision: str = Field(pattern=r"^[1-9][0-9]{0,19}$")
    instructions: str = Field(max_length=49152)
    truncated: bool


class ProfileFields(WireModel):
    slug: str = Field(min_length=2, max_length=64, pattern=r"^[a-z][a-z0-9_-]{1,63}$")
    display_name: str = Field(min_length=1, max_length=160)
    description: str = Field(max_length=2048)
    when_to_use: str = Field(max_length=2048)
    instructions: str | None = Field(max_length=49152)
    capability: Literal["read_only", "write_capable", "orchestrator"]
    skills: list[str] = Field(max_length=100)
    context_mode: Literal["auto", "focused", "recent", "full", "empty", "resume"]
    workspace_mode: Literal["auto", "read_only", "single_writer", "worktree"]
    approval_mode: ProfileApprovalLevel
    enabled: bool


class ProfileCommandPayload(WireModel):
    profile_id: str | None = Field(max_length=256)
    revision: str = Field(max_length=20)
    operation: ProfileOperation
    fields: ProfileFields | None
    target_slug: str | None = Field(max_length=64)
    target_name: str | None = Field(max_length=160)


class ProfileReview(ProfileCommandPayload):
    schema_version: Literal[1]
    changes: dict[str, Any]
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    disclosures: list[str] = Field(max_length=8)
    review_id: str = Field(min_length=1, max_length=128)


class ProfileCommandWirePayload(ProfileCommandPayload):
    review_id: str = Field(min_length=1, max_length=128)


class ProfileReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "partial"]
    operation: ProfileOperation | None = None
    profile: ProfileSummary | None = None
    profile_id: str | None = Field(default=None, max_length=256)
    code: str | None = Field(default=None, max_length=128)


DeveloperRepositoryAction = Literal[
    "developer.repository.branch.create",
    "developer.repository.branch.switch",
    "developer.repository.commit",
    "developer.repository.push",
    "developer.repository.pull_request",
    "developer.repository.worktree.create",
    "developer.repository.worktree.preserve",
    "developer.repository.sandbox.configure",
    "developer.repository.sandbox.rebuild",
    "developer.repository.sandbox.cleanup",
]
DeveloperRepositoryRevision = Annotated[
    str, StringConstraints(pattern=r"^[0-9a-f]{64}$")
]


class DeveloperRepositoryCapability(WireModel):
    available: bool
    code: str | None = Field(max_length=128)


class DeveloperPullRequestText(WireModel):
    title: str = Field(max_length=200)
    body: str = Field(max_length=8000)


class DeveloperOpenPullRequest(WireModel):
    number: int = Field(ge=1, le=999999999)
    title: str = Field(max_length=200)
    url: str = Field(max_length=2048, pattern=r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[0-9]{1,9}$")
    draft: bool
    opened_at: str = Field(max_length=80)


class DeveloperGitState(WireModel):
    state: Literal["ready", "plain_folder"]
    is_git: bool
    is_root: bool
    branch: str = Field(max_length=256)
    detached: bool
    dirty: bool
    remote_configured: bool
    tracking_summary: str = Field(max_length=512)
    branches: list[Annotated[str, StringConstraints(max_length=256)]] = Field(
        default_factory=list, max_length=50
    )
    pull_request: DeveloperPullRequestText | None = None
    open_pull_request: DeveloperOpenPullRequest | None = None


class DeveloperWorktreeState(WireModel):
    worktree_id: str = Field(min_length=1, max_length=128)
    branch: str = Field(max_length=256)
    status: Literal["active", "failed", "preserved", "archived"]
    cleanup_state: Literal["preserve", "requested", "completed", "failed"]
    current: bool
    owned_by_conversation: bool
    source_dirty: bool
    seeded_current_changes: bool
    has_error: bool


class DeveloperSandboxState(WireModel):
    execution_mode: Literal["local", "docker"]
    network: Literal["off", "ask", "on"]
    image: str = Field(max_length=256)
    pending_imports: int = Field(ge=0, le=100)
    owned_processes: int = Field(ge=0, le=256)
    runtime_status: Literal["not_probed"]


class DeveloperRepositorySnapshot(WireModel):
    schema_version: Literal[1]
    resource_id: str = Field(min_length=1, max_length=128)
    conversation_id: str = Field(min_length=1, max_length=256)
    binding_id: str = Field(min_length=1, max_length=128)
    binding_revision: str = Field(min_length=1, max_length=128)
    resource_revision: str = Field(min_length=1, max_length=128)
    revision: DeveloperRepositoryRevision
    workspace_name: str = Field(max_length=256)
    trusted: bool
    repository: DeveloperGitState
    worktrees: list[DeveloperWorktreeState] = Field(max_length=32)
    sandbox: DeveloperSandboxState
    availability: dict[str, DeveloperRepositoryCapability] = Field(max_length=20)


class CustomToolCommandView(WireModel):
    name: str = Field(max_length=128)
    description: str = Field(max_length=1024)
    command: str = Field(max_length=4096)


class CustomToolTestView(WireModel):
    ran: bool
    ok: bool
    returncode: int | None
    stdout: str = Field(max_length=4000)
    stderr: str = Field(max_length=4000)
    setup_hint: str = Field(max_length=1024)


class CustomToolDraftView(WireModel):
    id: str = Field(max_length=128)
    name: str = Field(max_length=256)
    version: str = Field(max_length=128)
    commands: list[CustomToolCommandView] = Field(max_length=32)
    warnings: list[str] = Field(max_length=32)
    test_results: dict[str, CustomToolTestView] = Field(max_length=32)
    python_project: bool
    setup_ok: bool
    status: str = Field(max_length=64)
    created_tool_id: str = Field(max_length=128)


class CustomToolView(WireModel):
    id: str = Field(max_length=128)
    name: str = Field(max_length=256)
    version: str = Field(max_length=128)
    enabled: bool
    available_in_chat: bool
    commands: list[CustomToolCommandView] = Field(max_length=32)


class CustomToolSnapshot(WireModel):
    schema_version: Literal[1]
    resource_id: str = Field(max_length=128)
    conversation_id: str = Field(max_length=256)
    binding_id: str = Field(max_length=128)
    workspace_name: str = Field(max_length=256)
    source_is_repository: bool
    drafts: list[CustomToolDraftView] = Field(max_length=32)
    tools: list[CustomToolView] = Field(max_length=32)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class CustomToolCommand(WireModel):
    command_id: UUID
    client_session_id: UUID
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal["inspect", "refine", "update", "create", "setup", "test", "enable", "promote", "remove"]
    payload: dict[str, Any] = Field(default_factory=dict, max_length=8)


class CustomToolApproval(WireModel):
    """What the standard approval card shows before a test command runs once."""
    command_name: str = Field(max_length=128)
    command: str = Field(max_length=4096)
    label: str = Field(max_length=64)
    reason: str = Field(max_length=1024)
    nonce: str = Field(pattern=r"^[0-9a-f]{64}$")


class CustomToolReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "failed", "uncertain", "approval_required"]
    summary: str = Field(max_length=1024)
    snapshot: CustomToolSnapshot
    approval: CustomToolApproval | None = None


class CustomToolLibraryDraft(CustomToolDraftView):
    folder: str = Field(max_length=256)


class CustomToolLibraryTool(CustomToolView):
    folder: str = Field(max_length=256)
    draft_id: str = Field(max_length=128)


class CustomToolLibrary(WireModel):
    """Settings › Tools › Custom tools: every custom tool and unfinished draft."""
    schema_version: Literal[1]
    tools: list[CustomToolLibraryTool] = Field(max_length=64)
    drafts: list[CustomToolLibraryDraft] = Field(max_length=32)
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class CustomToolLibraryCommand(WireModel):
    command_id: UUID
    client_session_id: UUID
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal["inspect", "refine", "update", "create", "setup", "test", "enable", "promote", "remove"]
    payload: dict[str, Any] = Field(default_factory=dict, max_length=8)
    # "Add from a folder": the desktop folder pick (never a path from the page).
    folder_grant: OpaqueId | None = None


class DataBackupSignIn(WireModel):
    kind: Literal["provider", "account", "channel", "mcp", "webhooks"]
    name: str = Field(max_length=200)


class DataBackupJob(WireModel):
    kind: Literal["backup", "restore"]
    status: Literal["running", "completed", "failed"]
    started_at: str | None = Field(default=None, max_length=40)
    finished_at: str | None = Field(default=None, max_length=40)
    code: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, max_length=260)
    skipped: list[Annotated[str, Field(max_length=260)]] | None = Field(default=None, max_length=20)
    # A finished backup's own manifest: what it leaves out and what to sign in to again (U9).
    left_out: list[Annotated[str, StringConstraints(max_length=200)]] | None = Field(default=None, max_length=10)
    sign_in_again: list[DataBackupSignIn] | None = Field(default=None, max_length=100)


class DataRestorePending(WireModel):
    created_at: str = Field(max_length=40)
    source_name: str = Field(max_length=200)
    sign_in_again: list[DataBackupSignIn] = Field(max_length=100)


class DataRestoreWorkspace(WireModel):
    """The restored settings' workspace folder isn't on this computer (U119)."""
    folder: str = Field(max_length=200)
    # The one Row-Bot works in instead, by its name ("Documents › Row-Bot").
    in_use: str = Field(max_length=255)


class DataRestoreResult(WireModel):
    status: Literal["applied", "failed"]
    applied_at: str | None = Field(default=None, max_length=40)
    source_created_at: str = Field(max_length=40)
    kept_aside: str | None = Field(default=None, max_length=120)
    sign_in_again: list[DataBackupSignIn] = Field(max_length=100)
    # The backed-up Row-Bot had documents in Knowledge, which no backup holds (U120).
    documents_left_out: bool = False
    workspace_missing: DataRestoreWorkspace | None = None


class DataBackupState(WireModel):
    """Settings › Data: backups and restores, from any signed-in device (decision 21)."""
    # Show in folder opens the file manager on this computer's screen.
    reveal_available: bool
    last_backup_at: str | None = Field(default=None, max_length=40)
    last_backup_name: str | None = Field(default=None, max_length=260)
    folder: str | None = Field(default=None, max_length=300)
    job: DataBackupJob | None = None
    pending_restore: DataRestorePending | None = None
    restore_result: DataRestoreResult | None = None


class DownloadsMoveView(WireModel):
    """The running or last move of the models-and-runtimes location (S8)."""
    state: Literal["idle", "copying", "cleaning", "done", "cancelled", "failed"]
    target: str = Field(max_length=4096)
    done_bytes: int = Field(ge=0)
    total_bytes: int = Field(ge=0)
    problem: str = Field(max_length=40)
    leftovers: list[Annotated[str, StringConstraints(max_length=4096)]] = Field(max_length=64)


class ProjectsPythonView(WireModel):
    """The Python Row-Bot installed for the person's code (L3-5): its version and size."""
    version: str = Field(max_length=40)
    size_bytes: int = Field(ge=0)


class DownloadsLocationView(WireModel):
    """Settings › Storage: where Row-Bot keeps the models and runtimes it downloads (SB1, S8)."""
    path: str = Field(max_length=4096)
    drive: str = Field(max_length=300)
    in_data_folder: bool
    # A sandbox uses its host's location and can't move it.
    shared_from_host: bool
    chosen: bool
    size_bytes: int = Field(ge=0)
    free_bytes: int = Field(ge=0)
    move: DownloadsMoveView
    # Choose… opens the desktop app's folder picker on this computer's screen.
    move_available: bool
    projects_python: ProjectsPythonView | None = None


class DownloadsMoveRequest(WireModel):
    """Plan or start a move: the desktop pick of a folder, or None to go back to the data folder."""
    folder_grant: OpaqueId | None = None


class DownloadsMovePlan(WireModel):
    """What a move would take, before it starts; ``problem`` says why it can't, if so."""
    target: str = Field(max_length=4096)
    size_bytes: int = Field(ge=0)
    free_bytes: int = Field(ge=0)
    drive: str = Field(max_length=300)
    problem: Literal["", "sandbox", "same_place", "inside", "not_writable", "not_enough_space", "busy", "downloading"]
    started: bool


StorageAreaId = Literal["chats", "models", "apps", "learning", "sandboxes", "videos", "backups", "logs", "documents",
                        "duplicates"]


class StorageAreaView(WireModel):
    """One area of Settings › Storage (S1); ``size_bytes`` is None until its first sum finishes."""
    area_id: StorageAreaId
    label: str = Field(max_length=80)
    explanation: str = Field(max_length=300)
    action: Literal["free_up", "move", "open", "apps", "learning", "sandboxes"]
    size_bytes: int | None = Field(default=None, ge=0)
    folder: str = Field(max_length=4096)


class StorageRestoredDamage(WireModel):
    """Data an earlier Row-Bot's restore damaged (U108), until it is sound again or the person dismisses it."""
    holds: list[Annotated[str, StringConstraints(max_length=40)]] = Field(min_length=1, max_length=20)
    source_name: str = Field(max_length=200)  # The restored backup's file; "" when that isn't known any more.
    restored_at: str = Field(max_length=40)
    in_the_backup: bool  # A restore that keeps databases whole brought it back: the backup itself has it.


class StorageView(WireModel):
    """Settings › Storage: each area with its size, and the free space on the data folder's disk."""
    areas: list[StorageAreaView] = Field(max_length=20)
    summing: bool
    free_bytes: int = Field(ge=0)
    drive: str = Field(max_length=300)
    # Open folder opens the file manager on this computer's screen.
    open_available: bool
    restored_damage: StorageRestoredDamage | None = None


StorageCopyKind = Literal["finished", "removed", "interrupted", "recovery"]
StorageRemovedCopyId = Annotated[str, StringConstraints(pattern=(
    r"^([a-f0-9]{32}|vector_store\.(retired-[a-f0-9]{32}|(retired|legacy-backup)-\d{8}T\d{6})"
    r"|document_index\.(retired-\d{8}T\d{6}|rebuild-backup-[a-f0-9]{32})"
    r"|jobs\.corrupt-\d{8}T\d{6}(-[a-f0-9]{8})?)$"))]
StorageHoldId = Annotated[str, StringConstraints(
    pattern=r"^\d{8}-(finished|removed|interrupted|recovery)-[A-Za-z0-9_-]{1,200}$")]


class StorageFreeUpItem(WireModel):
    words: str = Field(max_length=200)
    size_bytes: int = Field(ge=0)
    kind: StorageCopyKind | None = None  # The document processing copies (R11).


class StorageHeldItem(WireModel):
    """A document processing copy set aside, until the daily pass deletes it on ``deleted_on``."""
    hold_id: StorageHoldId
    words: str = Field(max_length=200)
    size_bytes: int = Field(ge=0)
    deleted_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class StorageRemovedCopy(WireModel):
    """What Row-Bot keeps of a document the person removed, until ``deleted_on`` ("" while no clock agrees). An
    earlier search index with ``last_text`` may have text that is nowhere else: it stays until the person deletes it."""
    copy_id: StorageRemovedCopyId
    words: str = Field(max_length=200)
    size_bytes: int = Field(ge=0)
    deleted_on: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    last_text: bool = False


class StorageFreeUp(WireModel):
    """What Free up deletes in an area by the clean-up rule: before (what will go) or after (what went).

    The document processing copies are set aside for 30 days instead (``sets_aside``, until ``deleted_on``), and
    what is set aside is listed in ``held``. ``removed`` is what is kept of removed documents, each for 30 days;
    ``outcome`` says how a Put back or a delete went."""
    area_id: StorageAreaId
    goes: list[StorageFreeUpItem] = Field(max_length=20)
    size_bytes: int = Field(ge=0)
    sets_aside: bool = False
    deleted_on: str = Field(default="", pattern=r"^(\d{4}-\d{2}-\d{2})?$")
    held: list[StorageHeldItem] = Field(default_factory=list, max_length=2000)
    held_bytes: int = Field(default=0, ge=0)
    removed: list[StorageRemovedCopy] = Field(default_factory=list, max_length=500)  # The first to go.
    removed_count: int = Field(default=0, ge=0)  # All of them. Those with ``last_text`` are listed first.
    removed_bytes: int = Field(default=0, ge=0)
    removed_before_update: bool = False
    outcome: Literal["", "restored", "taken", "gone", "deleted", "in_use", "vault_away", "last_text"] = ""
    # Copies in the wiki vault the person edited: Delete the copy now leaves them, and says where they are.
    edited_in_vault: list[Annotated[str, StringConstraints(max_length=400)]] = Field(default_factory=list,
                                                                                     max_length=20)


class StorageRemovedRequest(WireModel):
    """Delete the copy now: one removed document's, or all of them without an id. ``last_text``: the person was told
    this earlier search index may have text that is nowhere else."""
    copy_id: StorageRemovedCopyId | None = None
    last_text: bool = False


class StorageHeldRequest(WireModel):
    hold_id: StorageHoldId


class StorageOpenResult(WireModel):
    status: Literal["opened", "unavailable", "not_found"]


class DataRestoreReview(WireModel):
    review_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_name: str = Field(max_length=200)
    created_at: str = Field(max_length=40)
    app_version: str = Field(max_length=40)
    files: int = Field(ge=0)
    bytes: int = Field(ge=0)
    left_out: list[Annotated[str, StringConstraints(max_length=200)]] = Field(max_length=10)
    sign_in_again: list[DataBackupSignIn] = Field(max_length=100)
    # Memory is off now and on in this backup: the review says so before the person confirms.
    turns_memory_on: bool = False


class DataBackupCommand(WireModel):
    command_id: UUID
    client_session_id: UUID
    action: Literal["backup", "inspect_restore", "restore", "cancel_restore", "dismiss_result", "reveal"]
    # inspect_restore: the desktop pick of one archive (never a path),
    file_grant: OpaqueId | None = None
    # or, from any other device, the archive this session uploaded.
    upload_id: UUID | None = None
    # restore: the review of that archive the person confirmed.
    review_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class DataBackupUploadRequest(WireModel):
    """Restore from another device: room for the archive, sent in chunks next.

    The size is checked against the largest backup Row-Bot restores
    (``backup_too_large``), not here, so the answer names the reason.
    """
    client_session_id: UUID
    name: str = Field(min_length=1, max_length=200)
    size_bytes: int = Field(ge=1)


class DataBackupUploadView(WireModel):
    upload_id: UUID
    size_bytes: int = Field(ge=1)
    received_bytes: int = Field(ge=0)
    chunk_bytes: Literal[1048576] = 1048576
    expires_in_seconds: int = Field(ge=0, le=1800)


class DataBackupReceipt(WireModel):
    command_id: UUID
    status: Literal["accepted", "completed"]
    review: DataRestoreReview | None = None
    state: DataBackupState


# Import memory (Knowledge › Import memories): what other assistants know about the person,
# found in their export files or a pasted answer, reviewed, previewed, then saved, with Undo.
MemoryImportCategory = Literal[
    "person", "preference", "fact", "event", "place", "project", "organisation", "concept", "skill", "media",
]
MemoryImportBatchId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
MemoryImportCandidateId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{20}$")]
MemoryImportLine = Annotated[str, StringConstraints(max_length=300)]


class MemoryImportModel(WireModel):
    """The default chat model that finding memories in conversations and the preview use."""
    name: str = Field(max_length=200)
    # Who gets what it is sent: a provider, or a server of the person's by its name ("remote").
    provider: str = Field(max_length=120)
    execution_location: Literal["local", "remote", "cloud", "unknown"]


class MemoryImportSource(WireModel):
    id: str = Field(max_length=40)
    name: str = Field(max_length=80)
    export: Literal["memories", "history", "none"]
    prompt_route: bool
    how_to_get: str = Field(max_length=600)


class MemoryImportReceipt(WireModel):
    batch_id: MemoryImportBatchId
    command_id: UUID
    status: Literal["applied", "undone"]
    applied_at: str = Field(max_length=40)
    undone_at: str | None = Field(default=None, max_length=40)
    undo_until: str = Field(max_length=40)
    sources: list[Annotated[str, StringConstraints(max_length=80)]] = Field(max_length=20)
    added: int = Field(ge=0)
    updated: int = Field(ge=0)
    superseded: int = Field(ge=0)
    skipped: int = Field(ge=0)
    failed: int = Field(ge=0)


class MemoryImportWaiting(WireModel):
    """Memories brought over from another app on this computer (Settings › Data), still to review."""
    batch_id: MemoryImportBatchId
    sources: list[Annotated[str, StringConstraints(max_length=80)]] = Field(max_length=20)
    found: int = Field(ge=0)
    conversations: int = Field(ge=0)
    staged_at: str = Field(max_length=40)
    keep_until: str = Field(max_length=40)


class MemoryImportSources(WireModel):
    sources: list[MemoryImportSource] = Field(max_length=40)
    prompt: str = Field(max_length=8000)
    continue_prompt: str = Field(max_length=2000)
    file_max_bytes: int = Field(ge=1)
    conversation_limit: int = Field(ge=1)
    character_limit: int = Field(ge=1)
    model: MemoryImportModel | None = None
    recent: list[MemoryImportReceipt] = Field(max_length=10)
    waiting: list[MemoryImportWaiting] = Field(max_length=4)


class MemoryImportRequest(WireModel):
    """Begin an import, scan it, look in its conversations, or stop the running step."""
    client_session_id: UUID


class MemoryImportFileRequest(WireModel):
    """Room for one file of an export, sent in chunks next."""
    client_session_id: UUID
    name: str = Field(min_length=1, max_length=200)
    size_bytes: int = Field(ge=1)


class MemoryImportFileView(WireModel):
    file_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
    name: str = Field(max_length=200)
    size_bytes: int = Field(ge=1)
    received_bytes: int = Field(ge=0)
    chunk_bytes: Literal[1048576] = 1048576


class MemoryImportText(WireModel):
    """A pasted answer from the old assistant."""
    client_session_id: UUID
    text: str = Field(min_length=1, max_length=1_000_000)


class MemoryImportJob(WireModel):
    kind: Literal["scan", "conversations", "preview"]
    status: Literal["running", "completed", "failed", "cancelled"]
    done: int = Field(ge=0)
    total: int | None = Field(default=None, ge=0)
    code: str | None = Field(default=None, max_length=64)


class MemoryImportSourceCount(WireModel):
    source: str = Field(max_length=40)
    label: str = Field(max_length=80)
    facts: int = Field(ge=0)
    conversations: int = Field(ge=0)


class MemoryImportSkipped(WireModel):
    name: MemoryImportLine
    reason: MemoryImportLine


class MemoryImportConversations(WireModel):
    """Finding memories in past conversations: how many there are, the bound, and what a run read."""
    available: int = Field(ge=0)
    limit: int = Field(ge=0)
    character_limit: int = Field(ge=1)
    ran: bool
    read: int = Field(ge=0)
    characters: int = Field(ge=0)
    found: int = Field(ge=0)


class MemoryImportBatch(WireModel):
    batch_id: MemoryImportBatchId
    status: Literal["open", "applied"]
    files: list[MemoryImportFileView] = Field(max_length=20)
    texts: int = Field(ge=0)
    job: MemoryImportJob | None = None
    scanned: bool
    found: int = Field(ge=0)
    sources: list[MemoryImportSourceCount] = Field(max_length=20)
    warnings: list[MemoryImportLine] = Field(max_length=50)
    skipped: list[MemoryImportSkipped] = Field(max_length=100)
    skipped_count: int = Field(ge=0)
    conversations: MemoryImportConversations
    model: MemoryImportModel | None = None
    preview_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    receipt: MemoryImportReceipt | None = None


class MemoryImportCandidate(WireModel):
    candidate_id: MemoryImportCandidateId
    text: str = Field(min_length=1, max_length=2000)
    category: MemoryImportCategory
    source: str = Field(max_length=40)
    source_label: str = Field(max_length=200)
    date: str | None = Field(default=None, max_length=10)
    origin: Literal["export", "conversation"]


class MemoryImportCandidatePage(WireModel):
    batch_id: MemoryImportBatchId
    items: list[MemoryImportCandidate] = Field(max_length=5000)


class MemoryImportChoice(WireModel):
    """One memory to preview, with the person's edits."""
    candidate_id: MemoryImportCandidateId
    text: str | None = Field(default=None, min_length=1, max_length=2000)
    category: MemoryImportCategory | None = None


class MemoryImportPreviewRequest(WireModel):
    client_session_id: UUID
    items: list[MemoryImportChoice] = Field(min_length=1, max_length=5000)


class MemoryImportPreviewItem(WireModel):
    candidate_id: MemoryImportCandidateId
    action: Literal["add", "update", "supersede", "skip"]
    text: str = Field(max_length=2000)
    category: MemoryImportCategory
    source_label: str = Field(max_length=200)
    # The subject it is saved under (add, supersede) or the saved memory's (update, skip).
    subject: str = Field(max_length=200)
    saved_subject: str | None = Field(default=None, max_length=200)
    saved_text: str | None = Field(default=None, max_length=2000)
    # update: the saved memory as it will read.
    new_text: str | None = Field(default=None, max_length=4000)


class MemoryImportPreview(WireModel):
    batch_id: MemoryImportBatchId
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    items: list[MemoryImportPreviewItem] = Field(max_length=5000)


class MemoryImportApply(WireModel):
    command_id: UUID
    client_session_id: UUID
    preview_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    # Previewed memories the person unchecked.
    exclude: list[MemoryImportCandidateId] = Field(default_factory=list, max_length=5000)


class MemoryImportUndo(WireModel):
    command_id: UUID
    client_session_id: UUID


# Review memory (Knowledge › Review memory): a clean-up over the whole memory, or one import's memories.
# Every memory gets one proposal with a plain reason; nothing changes before the person approves, memory
# is backed up first, and Undo puts back exactly what was.
MemoryReviewRunId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
MemoryReviewProposalId = Annotated[str, StringConstraints(pattern=r"^(?:memory|split):[^\s]{1,128}$")]
MemoryReviewRevision = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
MemoryReviewReason = Literal[
    "keep", "unchecked", "person_record", "lesson", "long_record", "document", "outdated", "test_data",
    "not_about_the_person", "run_log", "duplicate", "rewrite", "merge", "split",
]


class MemoryReviewReceipt(WireModel):
    run_id: MemoryReviewRunId
    command_id: UUID
    status: Literal["applied", "undone"]
    applied_at: str = Field(max_length=40)
    undone_at: str | None = Field(default=None, max_length=40)
    undo_until: str = Field(max_length=40)
    removed: int = Field(ge=0)
    merged: int = Field(ge=0)
    rewritten: int = Field(ge=0)
    split: int = Field(ge=0)
    added: int = Field(ge=0)
    failed: int = Field(ge=0)
    # The copy of memory.db taken first, by file name.
    backup: str = Field(max_length=120)


class MemoryReviewOverview(WireModel):
    """What a review would read, shown before it runs."""
    memories: int = Field(ge=0)
    model_calls: int = Field(ge=0)
    # More than a few hundred memories: the first step also says how many model calls it takes.
    many: bool
    import_batch: MemoryImportBatchId | None = None
    model: MemoryImportModel | None = None
    recent: list[MemoryReviewReceipt] = Field(max_length=10)


class MemoryReviewRequest(WireModel):
    """Start a review: of every memory, or of one import's memories and the saved ones closest to them."""
    client_session_id: UUID
    import_batch: MemoryImportBatchId | None = None


class MemoryReviewCancel(WireModel):
    client_session_id: UUID


class MemoryReviewJob(WireModel):
    kind: Literal["review"]
    status: Literal["running", "completed", "failed", "cancelled"]
    done: int = Field(ge=0)
    total: int | None = Field(default=None, ge=0)
    code: str | None = Field(default=None, max_length=64)


class MemoryReviewCounts(WireModel):
    remove: int = Field(ge=0)
    merge: int = Field(ge=0)
    rewrite: int = Field(ge=0)
    split: int = Field(ge=0)
    keep: int = Field(ge=0)


class MemoryReviewRun(WireModel):
    run_id: MemoryReviewRunId
    status: Literal["open", "applied"]
    import_batch: MemoryImportBatchId | None = None
    job: MemoryReviewJob | None = None
    counts: MemoryReviewCounts
    revision: MemoryReviewRevision | None = None
    # A memory changed since the review was made: review again.
    stale: bool
    warnings: list[MemoryImportLine] = Field(max_length=20)
    model: MemoryImportModel | None = None
    receipt: MemoryReviewReceipt | None = None


class MemoryReviewTarget(WireModel):
    """The other memory a merge, duplicate or replacement names."""
    memory_id: str = Field(min_length=1, max_length=128)
    subject: str = Field(max_length=200)
    text: str = Field(max_length=2000)


class MemoryReviewSplitMemory(WireModel):
    category: str = Field(max_length=40)
    subject: str = Field(max_length=200)
    text: str = Field(max_length=600)
    # add: a new memory; update: adds to a saved one; skip: already saved.
    action: Literal["add", "update", "skip"]
    saved_subject: str | None = Field(default=None, max_length=200)
    saved_text: str | None = Field(default=None, max_length=2000)
    new_text: str | None = Field(default=None, max_length=1200)


class MemoryReviewSplit(WireModel):
    contacts_kept: int = Field(ge=0)
    memories: list[MemoryReviewSplitMemory] = Field(max_length=2000)


class MemoryReviewProposal(WireModel):
    proposal_id: MemoryReviewProposalId
    memory_id: str = Field(min_length=1, max_length=128)
    action: Literal["keep", "remove", "merge", "rewrite", "split"]
    reason_code: MemoryReviewReason
    reason: str = Field(max_length=300)
    subject: str = Field(max_length=200)
    category: str = Field(max_length=40)
    # The memory as saved (its start, for a long one) and its whole length.
    text: str = Field(max_length=2000)
    length: int = Field(ge=0)
    # rewrite and merge: the text it will read; split: the person's record as it will read.
    proposed_text: str | None = Field(default=None, max_length=4000)
    into: MemoryReviewTarget | None = None
    marks: list[Literal["long_record", "lesson", "person_record"]] = Field(max_length=3)
    # Chosen at first. A long record, a lesson and the person's record never are.
    selected: bool
    # Kept, but the person may remove it themselves, confirming it by name (a long record or a lesson).
    removable: bool
    split: MemoryReviewSplit | None = None


class MemoryReviewProposals(WireModel):
    run_id: MemoryReviewRunId
    revision: MemoryReviewRevision
    items: list[MemoryReviewProposal] = Field(max_length=20000)


class MemoryReviewChoice(WireModel):
    """One approved proposal, with the person's edit of its text."""
    proposal_id: MemoryReviewProposalId
    text: str | None = Field(default=None, min_length=1, max_length=1500)
    # Remove a kept long record or lesson; ``confirm`` repeats its subject.
    remove: bool = False
    confirm: str | None = Field(default=None, max_length=200)


class MemoryReviewApply(WireModel):
    command_id: UUID
    client_session_id: UUID
    revision: MemoryReviewRevision
    choices: list[MemoryReviewChoice] = Field(min_length=1, max_length=20000)


class MemoryReviewUndo(WireModel):
    command_id: UUID
    client_session_id: UUID


class CustomToolLibraryReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "failed", "uncertain", "approval_required"]
    summary: str = Field(max_length=1024)
    snapshot: CustomToolLibrary
    approval: CustomToolApproval | None = None
    test: CustomToolTestView | None = None


class InsightProposalView(WireModel):
    id: str = Field(max_length=128)
    title: str = Field(max_length=256)
    proposal_type: str = Field(max_length=64)
    # Applying can carry it out; review-only kinds offer no Apply (B124).
    executable: bool
    status: str = Field(max_length=64)
    risk: str = Field(max_length=64)
    rationale: str = Field(max_length=2048)
    verification_plan: str = Field(max_length=2048)
    preview: str = Field(max_length=4000)
    open_thread_id: str = Field(max_length=256)
    feedback_body: str = Field(max_length=4000)
    support_url: str = Field(max_length=2048)


class InsightView(WireModel):
    id: str = Field(max_length=128)
    title: str = Field(max_length=256)
    body: str = Field(max_length=4000)
    suggestion: str = Field(max_length=2048)
    category: str = Field(max_length=64)
    severity: str = Field(max_length=32)
    status: str = Field(max_length=32)
    # When it was found (ISO time), and why it may no longer apply, or "" (B124).
    found_at: str = Field(max_length=64)
    out_of_date: str = Field(max_length=160)
    proposals: list[InsightProposalView] = Field(max_length=8)


class CuratorReportView(WireModel):
    created_at: str = Field(max_length=64)
    manual_skill_count: int = Field(ge=0)
    finding_count: int = Field(ge=0)
    proposal_count: int = Field(ge=0)
    findings: list[str] = Field(max_length=32)


class InsightsSnapshot(WireModel):
    schema_version: Literal[1]
    items: list[InsightView] = Field(max_length=100)
    curator_report: CuratorReportView | None
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class InsightCommand(WireModel):
    command_id: UUID
    client_session_id: UUID
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal["pin", "unpin", "dismiss", "restore", "generate", "review_skills", "apply", "reject"]
    insight_id: str = Field(default="", max_length=128)
    proposal_id: str = Field(default="", max_length=128)
    reason: str = Field(default="", max_length=512)


class InsightReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "failed", "uncertain"]
    summary: str = Field(max_length=1024)
    snapshot: InsightsSnapshot


# Learning (preview): in every build, off until the person turns it on (O34).


class LearningSpending(WireModel):
    used_tokens: int = Field(ge=0)
    # null: no limit (used_tokens still counts what Learning used).
    limit_tokens: int | None = Field(ge=0, le=1_000_000_000)
    # The 1st of next month (local date): when the limit starts again.
    resets_on: str = Field(max_length=16)
    # The default chat model's name; Learning's own model calls use it. "" when none is chosen.
    model_name: str = Field(max_length=256)
    # Learning's calls on the default chat model count against no limit (D25).
    model_local: bool = False
    # The person's server such a model runs on, by its name, when it is another computer; else "".
    model_server: str = Field(default="", max_length=128)
    # Tokens of the limit kept for comparing methods (the strategy trials' unused 20% share, O178); 0 with no limit.
    kept_for_comparing: int = Field(default=0, ge=0, le=1_000_000_000)
    # Learning's other work has used all it may: the limit, less what is kept for comparing methods.
    limit_reached: bool


class LearningQuietHours(WireModel):
    # Dream Cycle's hours, shared with Learning (D12).
    window_start: int = Field(ge=0, le=23)
    window_end: int = Field(ge=0, le=23)
    # When Learning next looks for improvements, once something runs then (L3a); null until.
    next_look_at: str | None = Field(default=None, max_length=64)


class LearningPastChats(WireModel):
    state: Literal["none", "reading", "waiting", "stopped", "done", "failed"]
    total: int = Field(ge=0)
    done: int = Field(ge=0)


class LearningStartingModel(WireModel):
    id: str = Field(max_length=64)
    name: str = Field(max_length=128)
    licence: str = Field(max_length=64)
    download_bytes: int = Field(ge=0)


class LearningDownload(WireModel):
    """The personal model's download (L2b): the training engine, then the starting model."""

    # none: nothing to download, or nothing asked; ready: the person said Download before and
    # one tap starts it (O36); downloading; paused (Stop, Learning paused, Row-Bot closed);
    # not_enough_disk; failed (with a reason and Try again).
    state: Literal["none", "ready", "downloading", "paused", "not_enough_disk", "failed"]
    # While downloading: the engine's files, installing it, checking it, the starting model's files.
    phase: Literal["engine", "installing", "checking", "model"] | None = None
    # Bytes on this computer of everything this download needs (a real denominator).
    done_bytes: int = Field(ge=0)
    total_bytes: int = Field(ge=0)
    # Free space the rest needs (the download plus the unpacked engine), and what is free.
    needs_bytes: int | None = Field(default=None, ge=0)
    free_bytes: int | None = Field(default=None, ge=0)
    failure: Literal["network", "mismatch", "install_failed", "check_failed", "no_cuda", "refused"] | None = None


class LearningRuntime(WireModel):
    """Where a personal model can run ("Runs in", D10; Row-Bot's own server, O75)."""

    id: Literal["row_bot", "ollama", "lmstudio", "llama_cpp", "vllm"]
    name: str = Field(max_length=64)
    # Row-Bot registers the model there itself (its own server, Ollama); the others are loaded with one command.
    automated: bool
    # Whether the runtime is installed here (known for Row-Bot's own server and Ollama).
    installed: bool | None = None
    # False where it can't run on this computer (Row-Bot's own server without an NVIDIA card that can train).
    available: bool = True


class LearningExamples(WireModel):
    """How much of the person's work training can use (L2c): "Needs more examples" below ``needed``."""

    examples: int = Field(ge=0)
    needed: int = Field(ge=1)
    # Examples the newest version wasn't trained on.
    new_examples: int = Field(ge=0)
    left_out: int = Field(ge=0)
    # Replies from past chats that count once one chat here has used a tool (O113): their rows are framed like it.
    waiting_for_tools: int = Field(default=0, ge=0)
    # Examples that begin the way most of them do: training waits until they cover several kinds of work (FL13).
    same_start: int = Field(default=0, ge=0)


class LearningVersion(WireModel):
    """The newest personal-model version after training (L2c): being prepared to run, made ready in
    its runtime, ready (it then waits for its comparison), or stuck with the way out."""

    version: int = Field(ge=1)
    phase: Literal["exporting", "export_failed", "making_ready", "ready", "runtime_failed", "waiting_for_you"]
    # While preparing: merging what it learned, converting, compressing.
    # C1: "download" for a version trained on Hugging Face (its GGUF downloads and is checked).
    step: Literal["merge", "convert", "quantize", "download"] | None = None
    failure: Literal[
        "not_enough_disk", "adapter_missing", "engine_missing", "tools_missing", "export_failed", "not_installed",
        "not_running", "not_local", "create_failed", "not_loaded", "probe_failed", "tool_turn_failed",
        "server_missing", "server_unavailable", "server_failed", "load_failed",
    ] | None = None
    runtime: Literal["row_bot", "ollama", "lmstudio", "llama_cpp", "vllm"]
    quantization: Literal["Q8_0", "Q4_K_M"]
    file_name: str | None = Field(default=None, max_length=128)
    file_bytes: int = Field(ge=0)
    # The version's folder on this computer, and the command that loads it where the person starts
    # the runtime themselves.
    folder: str = Field(max_length=1024)
    command: str | None = Field(default=None, max_length=2048)
    needs_bytes: int | None = Field(default=None, ge=0)
    free_bytes: int | None = Field(default=None, ge=0)
    trained_at: str | None = Field(default=None, max_length=64)
    examples: int = Field(ge=0)


LearningKindOfWork = Literal["document_lookups", "structured_transforms", "small_coding", "tool_workflows"]


class LearningVersionUse(WireModel):
    kind: LearningKindOfWork
    state: Literal["trial", "in_use"]


class LearningVersionRow(WireModel):
    """One personal-model version on this computer (newest first)."""

    version: int = Field(ge=1)
    ready: bool
    file_bytes: int = Field(ge=0)
    trained_at: str | None = Field(default=None, max_length=64)
    compared: bool
    uses: list[LearningVersionUse] = Field(default_factory=list, max_length=4)


class LearningComparisonArm(WireModel):
    """One model in a comparison: the new version, its baseline (the version in use or the untouched
    starting model) and the main model."""

    key: str = Field(max_length=32)
    label: str = Field(max_length=128)
    role: Literal["new", "baseline", "main"]
    # Tasks it ran (or whose result was kept from an earlier test, O31) and how many were kept.
    ran: int = Field(ge=0)
    cached: int = Field(ge=0)
    seconds_per_task: float | None = Field(default=None, ge=0)
    cloud_tokens_per_task: int | None = Field(default=None, ge=0)


class LearningComparisonCell(WireModel):
    key: str = Field(max_length=32)
    passed: int = Field(ge=0)
    # The tasks that counted for this model (a provider error is left out, O19).
    counted: int = Field(ge=0)


class LearningComparisonRow(WireModel):
    kind: Literal["document_lookups", "structured_transforms", "small_coding", "tool_workflows", "own_work"]
    label: str = Field(max_length=64)
    total: int = Field(ge=0)
    cells: list[LearningComparisonCell] = Field(max_length=3)
    # The new version against its baseline: better, no clear difference, worse, or too few tasks to tell.
    verdict: Literal["better", "same", "worse", "too_few"]
    # The same against the main model (L-10); null when the main model wasn't compared.
    main_verdict: Literal["better", "same", "worse", "too_few"] | None = None


class LearningTradeOff(WireModel):
    """L-10: the offered kind of work where the main model did clearly better than the new version: both
    scores, and what the new version gives in return, from what the comparison measured or knows."""

    kind: LearningKindOfWork
    total: int = Field(ge=0)
    new_passed: int = Field(ge=0)
    new_counted: int = Field(ge=0)
    main_passed: int = Field(ge=0)
    main_counted: int = Field(ge=0)
    new_seconds_per_task: float | None = Field(default=None, ge=0)
    main_seconds_per_task: float | None = Field(default=None, ge=0)
    # Whether the main model runs on this computer (null: unknown).
    main_local: bool | None = None
    # faster: at least 1.5 times, per task; on_this_computer: the main model is a cloud model.
    gains: list[Literal["faster", "on_this_computer"]] = Field(min_length=1, max_length=2)


class LearningComparison(WireModel):
    """The newest ready version's comparison (UX §5 "Versions"): waiting, running with its real
    denominator, paused or stopped (it runs again), failed, or done with its counts."""

    version: int = Field(ge=1)
    state: Literal["waiting", "running", "paused", "stopped", "failed", "done"]
    done: int = Field(ge=0)
    total: int = Field(ge=0)
    compared_at: str | None = Field(default=None, max_length=64)
    arms: list[LearningComparisonArm] = Field(max_length=3)
    rows: list[LearningComparisonRow] = Field(max_length=5)
    verdict: Literal["better", "mixed", "worse", "no_difference", "unclear"] | None = None
    line: str = Field(max_length=400)
    recommend: LearningKindOfWork | None = None
    # Set when the main model did clearly better at the recommended kind of work (L-10).
    trade_off: LearningTradeOff | None = None
    note: str = Field(max_length=400)
    coding_left_out: bool
    baseline_unavailable: bool
    main_unavailable: Literal["no_main_model", "sign_in_unsupported", "main_failed", "limit"] | None = None
    reviewed: bool


class LearningUseTally(WireModel):
    requests: int = Field(ge=0)
    answered: int = Field(ge=0)
    # Finished by the main model after the personal model got stuck (a cloud finish).
    fallbacks: int = Field(ge=0)
    seconds_per_request: float | None = Field(default=None, ge=0)


class LearningUse(WireModel):
    """A kind of work given to a personal-model version: on trial, or kept (in use)."""

    kind: LearningKindOfWork
    label: str = Field(max_length=64)
    version: int = Field(ge=1)
    state: Literal["trial", "in_use"]
    since: str | None = Field(default=None, max_length=64)
    # Undo goes back to this version (null: the main model).
    previous_version: int | None = Field(default=None, ge=1)
    trial: LearningUseTally
    total: LearningUseTally
    keep_due: bool


class LearningAdvancedValues(WireModel):
    # The starting model isn't an Advanced choice (O124): Settings › Starting model › Change… sets it.
    rank: int = Field(ge=1, le=512)
    learning_rate: float = Field(gt=0, le=1)
    epochs: int = Field(ge=1, le=100)
    context: int = Field(ge=512, le=1_048_576)
    method: Literal["standard"] = "standard"


class LearningAdvancedChoices(WireModel):
    rank: list[int] = Field(max_length=8)
    learning_rate: list[float] = Field(max_length=8)
    epochs: list[int] = Field(max_length=8)
    context: list[int] = Field(max_length=8)
    method: list[Literal["standard"]] = Field(max_length=2)


class LearningDataMixItem(WireModel):
    id: Literal["your_work", "corrections", "practice", "general"]
    label: str = Field(max_length=64)
    share: int = Field(ge=0, le=100)
    # Not available yet: corrections arrive with diagnosis, practice with practice tasks.
    available: bool


class LearningAdvanced(WireModel):
    """Advanced › (D9): the next run's settings, the recommended ones and what may be chosen."""

    values: LearningAdvancedValues
    recommended: LearningAdvancedValues
    changed: bool
    choices: LearningAdvancedChoices
    data_mix: list[LearningDataMixItem] = Field(max_length=4)


class LearningCardRoom(WireModel):
    # O112: training waited for room on the graphics card this many quiet-hours nights; what its run needs
    # free on the card and what the card had; the next smaller model Row-Bot offers (None: none smaller).
    nights: int = Field(ge=0, le=7)
    need_gb: float = Field(ge=0, le=4096)
    free_gb: float = Field(ge=0, le=4096)
    smaller: LearningStartingModel | None = None


class LearningHuggingFaceSignIn(WireModel):
    state: Literal["signed_out", "signing_in", "signed_in", "expired"]
    user: str = Field(max_length=96)
    # While signing in: the code Hugging Face shows, and its page with the code filled in.
    code: str | None = Field(default=None, max_length=32)
    url: str | None = Field(default=None, max_length=512)
    failure: Literal["expired", "denied", "refused"] | None = None


class LearningHuggingFaceModel(WireModel):
    id: str = Field(max_length=128)
    name: str = Field(max_length=128)
    licence: str = Field(max_length=64)
    params_b: float = Field(ge=0)
    certified: bool
    recommended: bool
    # The graphics memory it needs to run on this computer after (O131), and its file's size.
    runs_here_gb: float | None = Field(default=None, ge=0)
    download_bytes: int = Field(ge=0)


class LearningOpenModel(WireModel):
    """A model found on Hugging Face (C1 Part 4): what it is, its licence, and whether Row-Bot can try it."""

    id: str = Field(max_length=200)
    repo: str = Field(max_length=192)
    name: str = Field(max_length=128)
    family: str | None = Field(default=None, max_length=32)
    params_b: float | None = Field(default=None, ge=0)
    licence: str = Field(max_length=96)
    # permissive: just shown; terms: their key terms, the person's OK once; gated: request access on Hugging Face.
    licence_kind: Literal["permissive", "terms", "gated"]
    licence_url: str = Field(max_length=512)
    terms: list[str] = Field(default_factory=list, max_length=6)
    downloads: int = Field(ge=0)
    # Why Row-Bot can't train it, in words (never attempted); None when it can be checked.
    unsupported: str | None = Field(default=None, max_length=300)
    # O131: whether this card could run it afterwards (about this much of its memory).
    runs_here: bool
    runs_here_gb: float | None = Field(default=None, ge=0)


class LearningModelSearch(WireModel):
    query: str = Field(max_length=80)
    models: list[LearningOpenModel] = Field(max_length=20)
    failure: Literal["unreachable", "not_found", "unreadable"] | None = None


class LearningModelCheckItem(WireModel):
    id: Literal["fits", "steps", "export", "tools"]
    state: Literal["waiting", "running", "passed", "failed", "skipped"]
    words: str = Field(max_length=300)


class LearningModelSample(WireModel):
    prompt: str = Field(max_length=300)
    passed: bool


class LearningCheckedModel(WireModel):
    """A model the person chose to check on this computer, and what the check found (C1 Part 4)."""

    id: str = Field(max_length=200)
    repo: str = Field(max_length=192)
    name: str = Field(max_length=128)
    family: str | None = Field(default=None, max_length=32)
    params_b: float | None = Field(default=None, ge=0)
    licence: str = Field(max_length=96)
    licence_kind: Literal["permissive", "terms", "gated"]
    licence_url: str = Field(max_length=512)
    terms: list[str] = Field(default_factory=list, max_length=6)
    licence_agreed: bool
    state: Literal["not_checked", "downloading", "checking", "passed", "failed", "stopped"]
    stage: Literal["download", "fits", "steps", "export", "tools"] | None = None
    failure: str | None = Field(default=None, max_length=64)
    items: list[LearningModelCheckItem] = Field(max_length=4)
    # The tool calls it was asked to make, as the person can read them.
    sample: list[LearningModelSample] = Field(default_factory=list, max_length=6)
    download_bytes: int = Field(ge=0)
    downloaded_bytes: int = Field(ge=0)
    # Where it trains once checked: this computer's card, and/or Hugging Face (its card).
    trains_here: bool | None = None
    hugging_face_flavor: str | None = Field(default=None, max_length=64)


class LearningHuggingFaceGpu(WireModel):
    flavor: str = Field(max_length=64)
    label: str = Field(max_length=128)
    gpu_memory_gb: int | None = Field(default=None, ge=0)
    price_per_hour: float = Field(ge=0)
    seconds: int = Field(ge=0)
    cost_usd: float = Field(ge=0)


class LearningHuggingFaceQuote(WireModel):
    """A run's price before it starts (O133): GPU, time, cost, the most it can cost, what is uploaded and where."""

    model_id: str = Field(max_length=128)
    model_name: str = Field(max_length=128)
    flavor: str = Field(max_length=64)
    flavor_label: str = Field(max_length=128)
    gpu_memory_gb: int | None = Field(default=None, ge=0)
    price_per_hour: float = Field(ge=0)
    seconds: int = Field(ge=0)
    cost_usd: float = Field(ge=0)
    timeout_seconds: int = Field(ge=0)
    max_cost_usd: float = Field(ge=0)
    examples: int = Field(ge=0)
    upload_bytes: int = Field(ge=0)
    download_bytes: int = Field(ge=0)
    dataset_repo: str = Field(max_length=256)
    # Measured on Hugging Face (a certified recipe), else estimated from this computer's runs.
    measured: bool
    month_spent_usd: float = Field(ge=0)
    cap_usd: int = Field(ge=0)
    fits_cap: bool
    # Every card the run may use, each with its own time and price (the quote sheet's choice).
    choices: list[LearningHuggingFaceGpu] = Field(default_factory=list, max_length=4)


class LearningHuggingFaceRunCost(WireModel):
    job_id: str = Field(max_length=128)
    cost_usd: float = Field(ge=0)
    minutes: int = Field(ge=0)
    final: bool


class LearningHuggingFaceLastRun(WireModel):
    version: int | None = Field(default=None, ge=1)
    cost_usd: float = Field(ge=0)
    minutes: int = Field(ge=0)
    outcome: Literal["completed", "error", "canceled", "not_started"] | None = None
    # O133: its uploaded examples and the run's files are deleted from Hugging Face (or couldn't be yet).
    cleaned: bool
    cleanup_failed: bool
    # Training finished (and was paid for) but the run ended before its outputs were downloaded: the model stays
    # in the person's Hugging Face account, at ``model_url``, to download or delete there.
    model_kept: bool = False
    model_url: str | None = Field(default=None, max_length=256)


class LearningHuggingFace(WireModel):
    """Training on Hugging Face (C1): sign-in, the models it can train for this computer, the quote, the cap."""

    # Whether this install can reach the Hub (Row-Bot's full install carries Hugging Face's own library).
    available: bool
    sign_in: LearningHuggingFaceSignIn
    models: list[LearningHuggingFaceModel] = Field(default_factory=list, max_length=8)
    model: str = Field(default="", max_length=128)
    card_gb: int | None = Field(default=None, ge=0)
    # The planned run's quote, else a typical first run's (for the guided start).
    quote: LearningHuggingFaceQuote | None = None
    planned: bool
    cap_usd: int = Field(ge=0)
    cap_choices: list[int] = Field(default_factory=list, max_length=8)
    month_spent_usd: float = Field(ge=0)
    runs_confirmed: bool
    recent_runs: list[LearningHuggingFaceRunCost] = Field(default_factory=list, max_length=6)
    last_run: LearningHuggingFaceLastRun | None = None


class LearningPersonalModel(WireModel):
    train_in_quiet_hours: bool
    train_where: Literal["this_computer", "hugging_face"]
    starting_model: LearningStartingModel
    # The answer to the download ask: "waiting" is Download (it reads as Ready to download when
    # nothing is downloading, O36), "not_now" is Not now.
    download: Literal["not_asked", "waiting", "not_now"]
    # The training engine on this computer: damaged (files missing) and outdated (from an earlier
    # Row-Bot) download again with Repair / Update.
    engine: Literal["not_downloaded", "installed", "damaged", "outdated"]
    # Its size on disk while installed.
    engine_bytes: int = Field(ge=0)
    engine_download_bytes: int = Field(ge=0)
    starting_model_state: Literal["not_downloaded", "downloaded", "damaged"]
    starting_model_bytes: int = Field(ge=0)
    download_state: LearningDownload
    # Where personal models run (the person's choice) and the choices here.
    runtime: Literal["row_bot", "ollama", "lmstudio", "llama_cpp", "vllm"] = "row_bot"
    runtimes: list[LearningRuntime] = Field(default_factory=list, max_length=8)
    # The count of usable examples once the engine is installed; null before.
    examples: LearningExamples | None = None
    version: LearningVersion | None = None
    # L2c2: every version, the newest ready one's comparison, the kinds of work given to versions,
    # Advanced and where Export… offers to save.
    versions: list[LearningVersionRow] = Field(default_factory=list, max_length=20)
    comparison: LearningComparison | None = None
    uses: list[LearningUse] = Field(default_factory=list, max_length=4)
    advanced: LearningAdvanced | None = None
    export_folder: str = Field(default="", max_length=1024)
    # O112: two or more quiet-hours nights without room on the card (else None).
    room: LearningCardRoom | None = None
    # O124: a stronger starting model this card trains than the one in use (what setup would recommend
    # now), offered once in the Personal model view until the person switches or dismisses it (else None).
    stronger_model: LearningStartingModel | None = None
    # C1: training on Hugging Face (None while Learning is off).
    hugging_face: LearningHuggingFace | None = None
    # C1 Part 4: models the person found on Hugging Face and checked (or is checking) on this computer.
    other_models: list[LearningCheckedModel] = Field(default_factory=list, max_length=12)


class LearningNeedsYou(WireModel):
    """One line of Overview's Needs you about the personal model (UX §3, §5)."""

    id: str = Field(max_length=128)
    # compare: "Personal model v1 is ready to compare"; keep: "Keep v1 for document lookups?";
    # retrain: "A deleted chat was used to train v1." (Retrain without it, O6).
    type: Literal["compare", "keep", "retrain"]
    version: int = Field(ge=1)
    kind: LearningKindOfWork | None = None
    title: str = Field(max_length=200)


LearningAnyKind = Literal["document_lookups", "structured_transforms", "small_coding", "tool_workflows", "other"]


class LearningOvernight(WireModel):
    """Last night's look for things to improve (L3a; UX §3 Overnight), in counts the client words."""

    # The quiet-hours night it ran (local date).
    night: str = Field(max_length=16)
    # done/nothing: it looked; stopped: the person came back, it goes on later that night; claude_plan:
    # Learning makes no calls through the person's Claude plan (O99); no_model, limit, unavailable, failed.
    state: Literal["done", "nothing", "stopped", "claude_plan", "no_model", "limit", "unavailable", "failed"]
    found: int = Field(ge=0)
    drafted: int = Field(ge=0)
    # Ideas left out by E9 (they'd have added an address, a link, a password or a permission, or rested on
    # no feedback from the person).
    left_out: int = Field(ge=0)
    needs_examples: int = Field(ge=0)
    looks_like_bug: int = Field(ge=0)
    # L3b: the night's tests ("Tested 3 ideas: 1 ready, 2 not better") and the changes automatic mode put
    # into use by itself (listed with Undo); how the tests ended when they didn't finish.
    tested: int = Field(default=0, ge=0)
    ready: int = Field(default=0, ge=0)
    not_better: int = Field(default=0, ge=0)
    used: int = Field(default=0, ge=0)
    tests_state: Literal["stopped", "limit", "claude_plan", "failed"] | None = None
    # L4a: the night's strategy trial: a new learning method switched in by itself (with Undo), or one tried and
    # not better (the method in use kept); the version in use after it and what the new one changes, in words.
    method: Literal["switched", "kept"] | None = None
    method_version: int | None = Field(default=None, ge=1)
    method_words: str = Field(default="", max_length=200)
    # L4b (while practice is on): the practice tasks it made up and ran ("Practised 12 document tasks it made
    # up: 9 passed"), their kind of work when there was one, and whether coding practice waited for a container.
    practised: int = Field(default=0, ge=0)
    practised_passed: int = Field(default=0, ge=0)
    practice_kind: LearningKindOfWork | None = None
    practice_needs_container: bool = False


class LearningQuickQuestion(WireModel):
    """The quick question (L4b; UX §3): at most one a day, two answers to tap, ✕ never asks it again."""

    id: str = Field(max_length=128)
    question: str = Field(max_length=200)
    answers: list[str] = Field(min_length=2, max_length=2)
    kind: LearningKindOfWork | Literal["other"]


class LearningMethodArm(WireModel):
    """One method's result in a trial: the changes it accepted and how many were better on the trial's new
    problems, what its improvement loop spent, and the ideas kept per 1M tokens."""

    role: Literal["incumbent", "challenger", "control", "generation"]
    version: int = Field(ge=1)
    accepted: int = Field(ge=0)
    better: int = Field(ge=0)
    tokens: int = Field(ge=0)
    per_million: float = Field(ge=0)


class LearningMethodTrial(WireModel):
    """One strategy trial (L4a): every method on the same new problems at the same budget."""

    at: str = Field(max_length=64)
    problems: int = Field(ge=0)
    arm_tokens: int = Field(ge=0)
    arms: list[LearningMethodArm] = Field(max_length=8)
    # switched: a new method won and is in use; kept: the method in use stayed; final: the paper's final set.
    outcome: Literal["switched", "kept", "final"]
    to_version: int | None = Field(default=None, ge=1)


class LearningMethodStep(WireModel):
    """A line of the learning method's history: the first method, a switch, one tried and dropped, an Undo."""

    at: str = Field(max_length=64)
    version: int = Field(ge=1)
    event: Literal["first", "switched", "tried", "undone"]
    # What it changes from the method before, in plain words ("tries a lesson first").
    words: str = Field(default="", max_length=200)
    # Against which version it was tried (a dropped one).
    against: int | None = Field(default=None, ge=1)
    can_undo: bool = False


class LearningNextTrial(WireModel):
    """When the next strategy trial can run: once 30 new hidden problems have built up and the trials' share of
    the month allows it; never while the person's experimental switch is off (O195)."""

    state: Literal["waiting", "ready", "running", "limit", "off"]
    fresh: int = Field(ge=0)
    needed: int = Field(ge=0)


class LearningJobTest(WireModel):
    """A job's latest test (L4c): the same items for the personal version and the main model, each output checked
    the way the job's real output is."""

    at: str = Field(max_length=64)
    version: int = Field(ge=1)
    # Items done by both (drafting: issues; practice: tasks asked), and how many passed for each.
    asked: int = Field(ge=0)
    personal_passed: int = Field(ge=0)
    main_passed: int = Field(ge=0)
    verdict: Literal["qualified", "not_matched", "too_few", "limit", "unavailable"]


class LearningJob(WireModel):
    """Who does one of Learning's own jobs (L4c; designs §6 "Jobs your personal model does")."""

    job: Literal["drafting", "practice"]
    by: Literal["personal", "main"]
    version: int | None = Field(default=None, ge=1)
    # The main model's name ("GPT-6.1 Sol"), whoever does the job now.
    main_model: str = Field(max_length=128)
    since: str | None = Field(default=None, max_length=64)
    # Why it went back to the main model, when it did.
    reason: Literal["", "not_matched", "new_version", "not_served"] = ""
    last: LearningJobTest | None = None
    # This month: the personal model's tokens and graphics-card time for this job.
    tokens: int = Field(default=0, ge=0)
    seconds: float = Field(default=0.0, ge=0)


class LearningMethod(WireModel):
    """How Row-Bot learns (L4a; designs/learning-ux.md §6): the method in use in plain words, its trials with their
    denominators, its history and Undo."""

    version: int = Field(ge=1)
    since: str | None = Field(default=None, max_length=64)
    description: str = Field(max_length=600)
    # This month: ideas tested, kept, and Learning's tokens.
    tried: int = Field(ge=0)
    kept: int = Field(ge=0)
    tokens: int = Field(ge=0)
    trials: list[LearningMethodTrial] = Field(default_factory=list, max_length=20)
    history: list[LearningMethodStep] = Field(default_factory=list, max_length=30)
    can_undo: bool = False
    next_trial: LearningNextTrial
    # L4c (a build with the jobs switch on): who does drafting and making practice tasks.
    jobs: list[LearningJob] = Field(default_factory=list, max_length=4)


class LearningChangeWhy(WireModel):
    """Why a change was drafted, in counts only (never anyone's words, UX §4)."""

    chats: int = Field(ge=0)
    corrections: int = Field(ge=0)
    # How many of the corrections were kept back to test the change (never shown to the drafting, E10).
    held_back: int = Field(default=0, ge=0)
    stops: int = Field(ge=0)
    retries: int = Field(ge=0)
    denials: int = Field(ge=0)
    failures: int = Field(ge=0)
    # How many of them came from past chats Learning read when it was turned on.
    imported: int = Field(ge=0)


class LearningTestRow(WireModel):
    """One row of a change's test (UX §4): tasks of a kind, passed without and with the change."""

    label: str = Field(max_length=120)
    total: int = Field(ge=0)
    without: int = Field(ge=0)
    with_change: int = Field(ge=0)


class LearningChangeTest(WireModel):
    """A change's test result, in counts (aggregates only, E10)."""

    # better: Ready; too_few: too few chats of its kind to tell a gain from chance, so it waits for more ("Too small
    # a test to tell"); the others are why it isn't used ("No clear difference", "Worse on other tasks").
    verdict: Literal["better", "no_difference", "worse", "worse_elsewhere", "too_few"]
    rows: list[LearningTestRow] = Field(max_length=4)
    # "Testing used 85K tokens · Small test, so expect some variation."
    note: str = Field(max_length=300)
    small: bool
    # Too few chats of its own kind of work to tell any difference from chance: "Too small a test to tell".
    too_small: bool = False
    tested_at: str | None = Field(default=None, max_length=64)
    # Experiment details: the mean paired difference on its kind of work, in points, and its 95% interval.
    difference: float | None = None
    low: float | None = None
    high: float | None = None


class LearningChangeView(WireModel):
    """A change Learning drafted (UX §4, §7): waiting to be tested, testing, ready, edited (test again before
    using), in use (with Undo) or not used."""

    id: str = Field(max_length=128)
    change: Literal["lesson", "way_of_working", "skill"]
    title: str = Field(max_length=200)
    kind: LearningAnyKind
    state: Literal["waiting_to_test", "testing", "ready", "edited", "in_use", "not_used"]
    created_at: str = Field(max_length=64)
    # The lesson or way of working in its own words, or what a skill is for.
    text: str = Field(max_length=1200)
    why: LearningChangeWhy
    # It rests only on tool or web content: it never goes into use by itself (E9).
    never_automatic: bool
    # A way of working: what it changes, in plain words ("How Row-Bot uses its tools").
    setting: str = Field(default="", max_length=120)
    # A skill edit: its before/after.
    diff: str = Field(default="", max_length=6000)
    test: LearningChangeTest | None = None
    # In use: who put it there (automatic mode: "Used by itself") and when.
    used_by: Literal["person", "automatic"] | None = None
    used_at: str | None = Field(default=None, max_length=64)
    # Not used: tested and not better, turned down ("Don't suggest this again") or undone.
    not_used: Literal["not_better", "turned_down", "undone"] | None = None
    # Undone, with a test it passed and what it was drafted from still there: Turn on again puts it back.
    can_turn_on: bool = False
    # Ready, and the person said Not now: it isn't asked about in Needs you.
    snoozed: bool = False
    # Its test was too small to tell: how many new chats like it were kept back since (0: Test now waits for more).
    new_chats: int | None = Field(default=None, ge=0)
    # A lesson Row-Bot saved for itself during a chat, being tested.
    agent_saved: bool = False
    # A skill edit: the skill it changes, by the name Skills shows.
    skill: str = Field(default="", max_length=200)
    # A skill edit whose skill changed after it was tested (edited: test it again on what the skill says now), or
    # after it went in (in use: Undo would remove those changes too, so the skill is changed in Skills instead).
    skill_changed: bool = False


class LearningTestingNow(WireModel):
    """The change being tested now ("Testing 'Pick documents by ID' on 24 tasks · 9 done")."""

    change_id: str = Field(max_length=128)
    title: str = Field(max_length=200)
    done: int = Field(ge=0)
    total: int = Field(ge=0)


class LearningKindState(WireModel):
    """Where Learning stands on a kind of work (UX §3 "What Row-Bot is learning"), besides models in use."""

    kind: LearningAnyKind
    state: Literal["testing_change", "needs_examples", "change_ready", "change_in_use"]


class LearningData(WireModel):
    exists: bool
    bytes: int = Field(ge=0)
    # Of ``bytes``: the pictures kept from browser and computer use, and the most they may take (the
    # oldest go first past it).
    picture_bytes: int = Field(ge=0)
    picture_cap_bytes: int = Field(ge=0)


class LearningChannelNote(WireModel):
    channel: str = Field(max_length=64)
    name: str = Field(max_length=64)
    # "Telegram chats are used once your Telegram user ID is set in Settings › Apps › Telegram."
    note: str = Field(max_length=256)


class LearningRunnerStatus(WireModel):
    # What the quiet-hours runner would do now, and why not (the client words each reason).
    state: Literal["off", "paused", "training", "waiting", "scheduled", "held", "failed", "trained", "nothing_to_do"]
    reason: Literal[
        "train_off", "hugging_face", "no_engine", "no_data", "quiet_hours", "after_dream", "now", "in_use", "chat",
        "workflow", "indexing", "dream", "you", "app_closed", "worker_stopped", "out_of_gpu_memory", "out_of_disk",
        "cannot_resume", "data_unreadable", "engine_error", "learning_off", "learning_paused", "extraction",
        "planned", "planning", "up_to_date", "gpu_busy", "memory_busy", "comparing", "narrow_data",
        # The newest version couldn't start: the next one waits for the person's Train now (L-7).
        "couldnt_start",
        # The examples are being counted (L-4): the count is never made on a screen's read.
        "counting",
        "hf_signed_out", "hf_no_model", "hf_unknown", "hf_first_run", "hf_over_cap", "hf_no_credit", "hf_network",
        "hf_busy", "hf_not_confirmed",
    ] | None = None


class LearningRemoteRun(WireModel):
    """A Hugging Face run's own facts (C1): its stage, cost so far, lost contact, cleanup. Never a token."""

    phase: Literal["uploading", "submitting", "running", "downloading", "downloaded", "cleaned"]
    stage: Literal["setting_up", "downloading", "training", "exporting", "uploading", "done"] | None = None
    cost_usd: float = Field(ge=0)
    minutes: int = Field(ge=0)
    # "Checking whether Hugging Face is still training…": no answer since the last check (never "Failed").
    lost: bool
    flavor: str = Field(max_length=32)
    # Hugging Face has no free card of this kind yet: the run waits in its queue, unbilled.
    waiting_for_gpu: bool = False
    gpu_label: str = Field(default="", max_length=64)
    cleaned: bool
    cleanup_failed: bool
    url: str | None = Field(default=None, max_length=256)


class LearningTraining(WireModel):
    """The personal model's current training run (L2a), polled while it runs."""

    # "none": no run planned; the others are the run's state (never a raw machine word on screen).
    state: Literal["none", "planned", "waiting", "preparing", "running", "pausing", "paused", "evaluating", "failed",
                   "unknown_remote"]
    job_id: str | None = Field(default=None, max_length=128)
    # The personal-model version this run trains ("Training v2").
    version: int | None = Field(default=None, ge=1)
    step: int = Field(ge=0)
    steps_total: int | None = Field(default=None, ge=0)
    # The newest saved step: where it continues from.
    checkpoint_step: int | None = Field(default=None, ge=0)
    seconds_left: int | None = Field(default=None, ge=0)
    pause_reason: Literal[
        "in_use", "local_gpu", "learning_paused", "learning_off", "you", "app_closed", "worker_stopped",
    ] | None = None
    # Paused runs: continues by itself (quiet hours, or when Row-Bot is free after Train now), or asks.
    resumes: Literal["quiet_hours", "when_free", "ask"] | None = None
    failure: Literal["out_of_gpu_memory", "out_of_disk", "cannot_resume", "data_unreadable", "engine_error",
                     "upload_failed", "not_started", "remote_error", "no_credit", "signed_out", "model_mismatch",
                     "export_failed"] | None = None
    # The newest saved step couldn't be used: it went back to the one before, or started over.
    recovered: Literal["previous_checkpoint", "start_over"] | None = None
    trigger: Literal["quiet_hours", "train_now"] | None = None
    can_train_now: bool
    runner: LearningRunnerStatus
    # C1: where this run trains, and a Hugging Face run's own facts.
    where: Literal["this_computer", "hugging_face"] = "this_computer"
    remote: LearningRemoteRun | None = None


class LearningSnapshot(WireModel):
    schema_version: Literal[1]
    # Covers the saved choices and the switched-off chats, not progress or spending.
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    state: Literal["off", "on", "paused"]
    # False when the saved settings can't be read (Learning is then off).
    readable: bool
    sources: LearningSourcesSnapshot
    apply_mode: Literal["ask_first", "automatic"]
    spending: LearningSpending
    quiet_hours: LearningQuietHours
    past_chats: LearningPastChats
    personal_model: LearningPersonalModel
    training: LearningTraining
    data: LearningData
    opted_out_conversations: list[Annotated[str, StringConstraints(max_length=256)]] = Field(max_length=2000)
    owner_unset_channels: list[LearningChannelNote] = Field(max_length=8)
    needs_you: list[LearningNeedsYou] = Field(default_factory=list, max_length=20)
    # L3a: last night's look for things to improve, the changes it drafted and where each kind of work stands.
    overnight: LearningOvernight | None = None
    changes: list[LearningChangeView] = Field(default_factory=list, max_length=50)
    kinds_learning: list[LearningKindState] = Field(default_factory=list, max_length=5)
    # L3b: the change being tested now, if any.
    testing_now: LearningTestingNow | None = None
    # L4a: how Row-Bot learns (while Learning is on).
    method: LearningMethod | None = None
    # L4b: the quick question waiting for the person (while it is on).
    quick_question: LearningQuickQuestion | None = None
    # Home's one-time note that Learning is on, until the person closes it or turns Learning on themselves (O195).
    introduce: bool = False


class LearningNamedValue(WireModel):
    name: str = Field(max_length=64)
    value: str = Field(max_length=200)


class LearningLeftOut(WireModel):
    reason: str = Field(max_length=80)
    count: int = Field(ge=0)


class LearningDetailsData(WireModel):
    examples: int = Field(ge=0)
    validation: int = Field(ge=0)
    conversations: int = Field(ge=0)
    first_at: str | None = Field(default=None, max_length=64)
    last_at: str | None = Field(default=None, max_length=64)
    providers: list[Annotated[str, StringConstraints(max_length=80)]] = Field(max_length=16)
    left_out: list[LearningLeftOut] = Field(max_length=32)
    # D7: answers from OpenAI, Anthropic or Google models are in the data.
    terms_note: bool


class LearningDetailsMethod(WireModel):
    name: str = Field(max_length=64)
    title: str = Field(max_length=80)
    rank: int = Field(ge=0)
    learning_rate: float = Field(ge=0)
    epochs: int = Field(ge=0)
    context: int = Field(ge=0)
    quantization: str = Field(max_length=16)


class LearningDetailsRun(WireModel):
    suite: str = Field(max_length=80)
    arm: str = Field(max_length=128)
    passed: int = Field(ge=0)
    total: int = Field(ge=0)


class LearningFile(WireModel):
    name: str = Field(max_length=256)
    bytes: int = Field(ge=0)


class LearningVersionDetails(WireModel):
    """Experiment details of one version (UX §4, §7): data, method, versions, every test run (counts
    only) and its files."""

    version: int = Field(ge=1)
    data: LearningDetailsData
    method: LearningDetailsMethod
    versions: list[LearningNamedValue] = Field(max_length=8)
    runs: list[LearningDetailsRun] = Field(max_length=12)
    files: list[LearningFile] = Field(max_length=16)
    budget_tokens_per_task: int = Field(ge=0)
    comparison_note: str = Field(max_length=400)


class LearningGpu(WireModel):
    name: str = Field(max_length=128)
    memory_gb: int = Field(ge=0, le=4096)
    # "NVIDIA GeForce RTX 5070 Laptop (8 GB)"
    label: str = Field(max_length=160)


class LearningTier(WireModel):
    id: str = Field(max_length=32)
    label: str = Field(max_length=32)
    certified: bool
    summary: str = Field(max_length=256)
    # The computer's memory (RAM and virtual memory) its training needs free here, as measured (O105).
    system_memory_gb: int | None = Field(default=None, ge=1, le=4096)
    # The graphics memory its training needs free on the card (its measured peak with a margin, O112).
    card_need_gb: float | None = Field(default=None, ge=0, le=4096)


class LearningMemory(WireModel):
    # The most RAM and virtual memory can hold (Windows' commit limit; Linux: RAM and swap), and what is
    # free of it now; ``system`` words the advice ("raise virtual memory" or "add swap").
    limit_gb: int = Field(ge=0, le=65536)
    free_gb: int = Field(ge=0, le=65536)
    system: Literal["windows", "linux", "other"]


class LearningHardware(WireModel):
    # old_driver: a card that fits, with an NVIDIA driver older than 570 ("Update your NVIDIA
    # driver to train here"); container: Row-Bot's Docker image, which doesn't train (O46);
    # low_memory: a card that could train, on a computer whose RAM and virtual memory can't hold
    # its smallest tier's training (O105; ``tier`` says what it needs).
    state: Literal["gpu", "old_driver", "small_gpu", "low_memory", "no_gpu", "container", "unknown"]
    gpu: LearningGpu | None
    # The certified recipe tier this computer trains with, and larger ones still being measured.
    tier: LearningTier | None
    larger_tiers: list[LearningTier] = Field(max_length=8)
    # Certified larger tiers the card fits but the computer's memory can't hold (O105).
    memory_short: list[LearningTier] = Field(default_factory=list, max_length=8)
    memory: LearningMemory | None = None
    # O112: what the card had free when checked, and the tier Row-Bot recommends for it (the largest whose
    # need fits; None when the card's free memory couldn't be read).
    card_free_gb: float | None = Field(default=None, ge=0, le=4096)
    recommended: LearningTier | None = None
    starting_models: list[LearningStartingModel] = Field(max_length=8)
    engine_download_bytes: int = Field(ge=0)
    free_bytes: int | None = Field(default=None, ge=0)
    # C1 (O131): a model trained on Hugging Face could run on this computer afterwards (an NVIDIA card big
    # enough for at least one certified model's GGUF), so setup may offer Hugging Face.
    hugging_face: bool = False


class LearningConversation(WireModel):
    conversation_id: str = Field(max_length=256)
    # learning: Teach is offered; opted_out: "Don't learn from this chat" is ticked;
    # not_used: never recorded (`reason` says why); paused / off: nothing is recorded now.
    state: Literal["learning", "opted_out", "not_used", "paused", "off"]
    reason: str = Field(max_length=256)


class LearningLessonView(WireModel):
    # A lesson Learning put into use: its change; one Row-Bot saved for itself: its memory.
    id: str = Field(max_length=128)
    title: str = Field(max_length=200)
    text: str = Field(max_length=600)
    # learning: tested and put into use by Learning (E5); agent_saved: Row-Bot saved it for itself during
    # a chat (Not tested, with Test it).
    origin: Literal["agent_saved", "learning"]
    # removed: in use, but its memory was removed outside Lessons (it shows In use again if that's undone).
    status: Literal["not_tested", "testing", "tested_better", "tested_not_better", "in_use", "off", "removed"]
    kind: LearningAnyKind | None = None
    # How often recall used it this month ("used 12 times this month").
    used: int = Field(default=0, ge=0)
    # The change it is (or its test), for Turn off, Undo and Experiment details.
    change_id: str = Field(default="", max_length=128)
    # Taken back by the person after it passed its test: Turn on again puts it back (yes), or it stays off because
    # what it was drafted from is gone (source_gone).
    turn_on: Literal["yes", "source_gone"] | None = None
    updated_at: str = Field(max_length=64)


class LearningLessonPage(WireModel):
    items: list[LearningLessonView] = Field(max_length=200)
    total: int = Field(ge=0)


class LearningSetupChoices(WireModel):
    """Turn on Learning's choices. The personal model is set up in Personal model, never here (O195)."""

    sources: LearningSourcesSnapshot
    apply_mode: Literal["ask_first", "automatic"]
    # Tokens a month (0: no Learning model calls); null: no limit, its spending still shows.
    monthly_token_limit: int | None = Field(ge=0, le=1_000_000_000)


class LearningCommand(WireModel):
    command_id: UUID
    client_session_id: UUID
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal[
        "turn_on", "turn_off", "pause", "resume", "delete_data", "opt_out", "opt_in", "teach",
        "undo_teach", "answer_download", "train_now", "stop_training", "continue_training",
        "discard_training", "use_recommended", "start_download", "stop_download", "cancel_download",
        "remove_engine", "delete_starting_model", "make_ready", "choose_runtime",
        "compare_version", "stop_compare", "use_version", "keep_version", "keep_not_now", "undo_use",
        "export_version", "delete_version", "save_advanced", "reset_advanced", "retrain_without", "dismiss",
        "review_version", "use_smaller_model", "change_starting_model",
        "test_change", "use_change", "undo_change", "not_now_change", "dont_suggest_change", "edit_change",
        "turn_on_change", "test_lesson", "delete_lesson", "undo_method", "answer_question", "dismiss_question", "close_intro",
        "hf_sign_in", "hf_cancel_sign_in", "hf_sign_out", "hf_choose_model", "hf_choose_flavor", "hf_set_cap",
        "hf_start", "hf_cancel", "check_model", "stop_model_check", "forget_model",
        "hf_check_now",
    ]
    setup: LearningSetupChoices | None = None
    # use_smaller_model (O112): the smaller starting model the Personal model view offered;
    # change_starting_model (O124): the certified starting model the person chose in Settings. Its id is
    # checked against what this computer is offered (C1: models are descriptors, not a fixed list).
    model: str = Field(default="", max_length=128, pattern=r"^$|^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
    # L2c2: the version an action is for, the kind of work, Export…'s folder, Advanced's values and a
    # Needs you line to dismiss.
    version: int | None = Field(default=None, ge=1, le=100_000)
    kind: LearningKindOfWork | None = None
    folder: str = Field(default="", max_length=1024)
    advanced: LearningAdvancedValues | None = None
    item_id: str = Field(default="", max_length=128)
    # choose_runtime: where personal models run.
    runtime: Literal["", "row_bot", "ollama", "lmstudio", "llama_cpp", "vllm"] = ""
    # The training run a training action is for (the one the person saw).
    job_id: str = Field(default="", max_length=128)
    conversation_id: str = Field(default="", max_length=256)
    # Teach: the reply (its message id) or the failed step (its tool call id).
    message_id: str = Field(default="", max_length=256)
    tool_call_id: str = Field(default="", max_length=256)
    category: Literal["wrong_answer", "wrong_tool_or_step", "ignored_instructions", "other"] | None = None
    note: str = Field(default="", max_length=2000)
    # Teach's optional "What should it have done?" (L3b); the quick question's answer tapped (L4b, with its id
    # in ``item_id``).
    answer: str = Field(default="", max_length=2000)
    signal_id: str = Field(default="", max_length=128)
    # L3b: the change an action is for (a lesson's memory for test_lesson and delete_lesson), and an Edit's
    # new words.
    change_id: str = Field(default="", max_length=128)
    text: str = Field(default="", max_length=4000)
    download: Literal["download", "not_now"] | None = None
    # C1: the monthly Hugging Face cap in dollars (hf_set_cap, or chosen with the first run's hf_start), and the
    # quote's cost the person agreed to, in cents (hf_start is refused if the price changed since).
    cap_usd: int | None = Field(default=None, ge=1, le=1000)
    quote_cost_cents: int | None = Field(default=None, ge=0, le=100_000)
    # hf_choose_flavor: the Hugging Face card (one the recipe offers).
    flavor: str = Field(default="", max_length=64, pattern=r"^$|^[a-z0-9][a-z0-9-]{0,63}$")
    # check_model: the person agreed to the model's licence in the same ask (a licence with terms).
    licence_ok: bool | None = None


class LearningReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "failed", "uncertain"]
    summary: str = Field(max_length=1024)
    snapshot: LearningSnapshot
    # The Teach that was saved, for its Undo.
    signal_id: str | None = Field(default=None, max_length=128)


class DeveloperRepositoryRevisionInput(WireModel):
    revision: DeveloperRepositoryRevision


class DeveloperRepositoryBranchInput(DeveloperRepositoryRevisionInput):
    branch: str = Field(min_length=1, max_length=120)


class DeveloperRepositoryCommitInput(DeveloperRepositoryRevisionInput):
    message: str = Field(min_length=1, max_length=512)
    paths: list[str] = Field(max_length=50)


class DeveloperRepositoryPullRequestInput(DeveloperRepositoryRevisionInput):
    title: str = Field(max_length=256)
    body: str = Field(max_length=16384)
    draft: bool


class DeveloperRepositoryWorktreeCreateInput(DeveloperRepositoryRevisionInput):
    objective: str = Field(max_length=512)
    seed_mode: Literal["current_changes"]


class DeveloperRepositoryWorktreePreserveInput(DeveloperRepositoryRevisionInput):
    reason: str = Field(max_length=512)


class DeveloperRepositorySandboxInput(DeveloperRepositoryRevisionInput):
    execution_mode: Literal["local", "docker"]
    sandbox_network: Literal["off", "ask", "on"]
    sandbox_image: str = Field(min_length=1, max_length=256)


DeveloperRepositoryReviewInput = (
    DeveloperRepositoryRevisionInput
    | DeveloperRepositoryBranchInput
    | DeveloperRepositoryCommitInput
    | DeveloperRepositoryPullRequestInput
    | DeveloperRepositoryWorktreeCreateInput
    | DeveloperRepositoryWorktreePreserveInput
    | DeveloperRepositorySandboxInput
)


class DeveloperRepositoryReviewRequest(WireModel):
    action: DeveloperRepositoryAction
    payload: DeveloperRepositoryReviewInput


class DeveloperRepositoryReview(WireModel):
    schema_version: Literal[1]
    action: DeveloperRepositoryAction
    resource_id: str = Field(min_length=1, max_length=128)
    conversation_id: str = Field(min_length=1, max_length=256)
    binding_id: str = Field(min_length=1, max_length=128)
    binding_revision: str = Field(min_length=1, max_length=128)
    resource_revision: str = Field(min_length=1, max_length=128)
    revision: DeveloperRepositoryRevision
    policy_action: str = Field(min_length=1, max_length=128)
    policy_decision: Literal["allow", "ask", "block"]
    approval_required: bool
    disclosures: list[str] = Field(min_length=1, max_length=8)
    action_digest: DeveloperRepositoryRevision
    review_id: str = Field(min_length=1, max_length=128)


class DeveloperRepositoryRevisionPayload(DeveloperRepositoryRevisionInput):
    nonce: str = Field(min_length=1, max_length=128)


class DeveloperRepositoryBranchPayload(DeveloperRepositoryBranchInput):
    nonce: str = Field(min_length=1, max_length=128)


class DeveloperRepositoryCommitPayload(DeveloperRepositoryCommitInput):
    nonce: str = Field(min_length=1, max_length=128)


class DeveloperRepositoryPullRequestPayload(DeveloperRepositoryPullRequestInput):
    nonce: str = Field(min_length=1, max_length=128)


class DeveloperRepositoryWorktreeCreatePayload(DeveloperRepositoryWorktreeCreateInput):
    nonce: str = Field(min_length=1, max_length=128)


class DeveloperRepositoryWorktreePreservePayload(
    DeveloperRepositoryWorktreePreserveInput
):
    nonce: str = Field(min_length=1, max_length=128)


class DeveloperRepositorySandboxPayload(DeveloperRepositorySandboxInput):
    nonce: str = Field(min_length=1, max_length=128)


class DeveloperRepositoryReceipt(WireModel):
    schema_version: Literal[1]
    command_id: UUID
    action: DeveloperRepositoryAction
    resource_id: str = Field(min_length=1, max_length=128)
    conversation_id: str = Field(min_length=1, max_length=256)
    status: Literal["completed", "partial", "rejected"]
    code: str | None = Field(max_length=128)
    revision: DeveloperRepositoryRevision | None
    worktree_id: str | None = Field(max_length=128)
    external_url: str | None = Field(max_length=2048)


class DocumentControlInput(WireModel):
    target_id: KnowledgeId
    revision: KnowledgeRevision


class DocumentControlTarget(WireModel):
    id: KnowledgeId
    revision: KnowledgeRevision


class DocumentClearInput(WireModel):
    targets: list[DocumentControlTarget] = Field(min_length=1, max_length=50)


class DocumentControlReviewRequest(WireModel):
    action: DocumentControlAction
    payload: DocumentControlInput | DocumentClearInput


class DocumentControlReview(WireModel):
    schema_version: Literal[1]
    action: DocumentControlAction
    target_id: KnowledgeId | None
    batch_ids: list[KnowledgeId] = Field(min_length=1, max_length=50)
    revision: KnowledgeRevision
    intent_digest: KnowledgeRevision
    provider_work: bool
    retains_work: bool
    review_id: str = Field(min_length=1, max_length=128)


class DocumentControlPayload(DocumentControlInput):
    review_id: str = Field(min_length=1, max_length=128)


class DocumentClearPayload(DocumentClearInput):
    review_id: str = Field(min_length=1, max_length=128)


class DocumentControlReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "rejected", "partial"]
    code: Literal["document_outcome_uncertain"] | None = None
    outcome: (
        Literal["paused", "resumed", "cancellation_requested", "retried", "cleared"]
        | None
    ) = None
    target_id: KnowledgeId | None = None
    batch_ids: list[KnowledgeId] | None = Field(
        default=None, min_length=1, max_length=50
    )
    saved_status: str | None = Field(default=None, max_length=64)
    count: int | None = Field(default=None, ge=0, le=50)
    retained_work: bool | None = None


class RuntimeArchive(WireModel):
    version: str = Field(min_length=1, max_length=128)
    url: str = Field(min_length=1, max_length=2048)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=1, le=2 * 1024**3)
    system: str = Field(max_length=32)
    arch: str = Field(max_length=32)
    asset_name: str = Field(max_length=256)


class RuntimeInstallationSnapshot(WireModel):
    schema_version: Literal[1]
    runtime_id: Literal["node", "uv"]
    resource_revision: str | None = Field(pattern=r"^[0-9a-f]{64}$")
    availability: Literal["available", "unavailable", "missing", "recovery_required"]
    installed: bool | None
    active_command_id: UUID | None
    quiesced: bool | None
    version: str | None = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
    system_available: bool | None


class RuntimeInstallationReviewRequest(WireModel):
    runtime_id: Literal["node", "uv"]
    operation: Literal["resolve", "install"]
    resource_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_command_id: UUID | None


class RuntimeInstallationReview(RuntimeInstallationReviewRequest):
    schema_version: Literal[1]
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    plan: RuntimeArchive | None
    disclosures: list[str] = Field(max_length=8)
    network_required: Literal[True]
    executes_runtime: Literal[False]
    nonce: str = Field(min_length=1, max_length=128)


class RuntimeInstallationPayload(WireModel):
    runtime_id: Literal["node", "uv"]
    source_command_id: UUID | None
    resource_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    nonce: str = Field(min_length=1, max_length=128)


class RuntimeInstallationCancelPayload(WireModel):
    runtime_id: Literal["node", "uv"]
    source_command_id: UUID


class RuntimeInstallationOutcome(WireModel):
    runtime_id: Literal["node", "uv"]
    operation: Literal["resolve", "install"]
    stage: str = Field(min_length=1, max_length=64)
    cancel_requested: bool
    quiesced: bool | None
    installed: bool | None
    plan: RuntimeArchive | None


class RuntimeInstallationReceipt(WireModel):
    command_id: UUID
    status: Literal["accepted", "completed", "partial", "rejected"]
    code: str | None = Field(default=None, max_length=128)
    installation: RuntimeInstallationOutcome


class ProblemLink(WireModel):
    """A page outside Row-Bot that helps with a problem (U8): how to resize, the host's own page."""

    label: str = Field(min_length=1, max_length=128)
    url: str = Field(max_length=512, pattern=r"^https://")


class AttentionProblem(WireModel):
    id: str = Field(min_length=1, max_length=64)
    title: str = Field(max_length=160)
    detail: str = Field(max_length=512)
    # "health": a Monitor check whose last result is an error (B252); "data": a sandbox without a model (W12), or
    # the workspace folder saved in Settings isn't on this computer (U119);
    # "memory": Row-Bot restarted because the server ran out of memory (U8).
    place: Literal["channels", "plugins", "mcp", "access", "models", "workflows", "health", "data", "memory"]
    fix: ProblemFix | None = None
    links: list[ProblemLink] = Field(default_factory=list, max_length=2)


class MemoryNoticeDismissed(WireModel):
    """The out-of-memory notice is gone until the next such restart (U8); false when there was none."""

    dismissed: bool


class WorkflowFailureDismissed(WireModel):
    """A workflow's failed run left Needs you; false when its newest run didn't need the person."""

    dismissed: bool


class AttentionUpdate(WireModel):
    version: str = Field(min_length=1, max_length=64)
    # Prepared in the background: restarting installs it.
    ready: bool = False


class AttentionSnapshot(WireModel):
    """What needs the person now: the sidebar's one indicator (parity 12, 13)."""
    schema_version: Literal[1]
    problems: list[AttentionProblem] = Field(max_length=20)
    update: AttentionUpdate | None


class PendingApproval(WireModel):
    """One approval waiting for the person: what it is, since when, and the
    ids to answer it (``/approvals/{id}``) or open where it was raised."""
    id: OpaqueId
    source: Literal["workflow", "conversation", "agent"]
    # "question": Row-Bot asks the person to choose (N4), answered on its card rather than approved.
    kind: Literal["approval", "question"] = "approval"
    title: str = Field(max_length=160)
    what: str = Field(max_length=512)
    requested_at: str = Field(max_length=80)
    expires_at: str | None = Field(max_length=80)
    conversation_id: OpaqueId | None
    # A helper's approval: the conversation that started it, which shows it too (B348).
    parent_conversation_id: OpaqueId | None = None
    task_id: OpaqueId | None
    # It sends a post or an email: Home's Review shows it in full (G3).
    goes_out: Literal["post", "email"] | None = None


class PendingApprovalPage(WireModel):
    """Every pending approval, from workflows, conversations and agents (B255)."""
    schema_version: Literal[1]
    items: list[PendingApproval] = Field(max_length=50)
    total: int = Field(ge=0)


ProcessId = Annotated[str, StringConstraints(pattern=r"^proc-[0-9a-f]{8}$")]


class BackgroundProcessView(WireModel):
    """A background process the agent started, or a command that carried on in the background (F1, F6)."""
    process_id: ProcessId
    conversation_id: str = Field(min_length=1, max_length=256)
    # The conversation it belongs to, as the list names it ("" when that conversation has no title).
    conversation_title: str = Field(max_length=200)
    command: str = Field(max_length=4096)
    name: str = Field(max_length=80)
    folder: str = Field(max_length=4096)
    kind: Literal["process", "command"]
    status: Literal["running", "stopping", "finished", "failed", "stopped"]
    exit_code: int | None
    started_at: str = Field(max_length=80)
    ended_at: str | None = Field(max_length=80)
    runtime_seconds: float = Field(ge=0)
    # Local addresses it printed or listens on (http://localhost:5173).
    local_urls: list[str] = Field(max_length=8)
    pid: int | None
    stopped_by: Literal["", "you", "agent", "quit", "restart", "conversation", "limit"]
    env_names: list[str] = Field(max_length=64)
    output_size: int = Field(ge=0)


class BackgroundProcessPage(WireModel):
    """Every background process: running ones first, then finished ones, newest first."""
    items: list[BackgroundProcessView] = Field(max_length=200)
    running: int = Field(ge=0)
    limit_per_conversation: int = Field(ge=1)
    limit_total: int = Field(ge=1)


class BackgroundProcessOutput(WireModel):
    """One page of a process's output, by position from its first byte; older output may be gone."""
    process_id: ProcessId
    text: str = Field(max_length=65536)
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    size: int = Field(ge=0)
    # The page starts later than asked: the output before it is no longer kept.
    earlier_dropped: bool
    running: bool


RecordingId = Annotated[str, StringConstraints(pattern=r"^rec-[0-9a-f]{8}$")]


class RecordingView(WireModel):
    """A recording of Row-Bot's browser or of the screen (F2); its video is saved to its conversation's files."""
    recording_id: RecordingId
    conversation_id: str = Field(min_length=1, max_length=256)
    kind: Literal["browser", "screen"]
    status: Literal["recording", "saving", "saved", "failed"]
    started_at: str = Field(max_length=80)
    ended_at: str | None = Field(max_length=80)
    # How long it has recorded (so far, or in all).
    seconds: float = Field(ge=0)
    # It stops by itself after this long (0: it records until it's stopped).
    max_seconds: int = Field(ge=0)
    # turn_ended: Row-Bot started it and the turn ended first; idle: its page didn't change for a while.
    stopped_by: Literal["", "you", "agent", "limit", "size", "disk", "conversation", "quit", "closed", "error",
                        "turn_ended", "idle"]
    # The saved video, shown with a preview (None until it is saved).
    media_ref: str | None = Field(max_length=512)
    # A long browser recording's later parts, in order, after its first (``media_ref``).
    later_parts: list[str] = Field(max_length=1000)
    mime_type: Literal["video/mp4"] | None
    # Every part together.
    size_bytes: int | None = Field(ge=0)
    # Why there is no video: not saved, too large for the chat, or nothing was recorded.
    # deleted: the person deleted its video.
    problem: Literal["", "not_saved", "too_large", "nothing_recorded", "deleted"]
    # Where a video that couldn't be saved to the chat is kept on Row-Bot's computer ("": there is none).
    kept_in: str = Field(max_length=2048)
    kept_bytes: int = Field(ge=0)


class RecordingPage(WireModel):
    """Recordings: those running now first, then finished ones, newest first."""
    items: list[RecordingView] = Field(max_length=200)
    recording: int = Field(ge=0)
    # Whether this device is Row-Bot's own computer, where a kept video's folder can be opened.
    on_this_computer: bool


VideoEditId = Annotated[str, StringConstraints(pattern=r"^edit-[0-9a-f]{8}$")]


class VideoEditView(WireModel):
    """A video edit (F3): an edited video, or stills from one, saved to its conversation's files."""
    edit_id: VideoEditId
    conversation_id: str = Field(min_length=1, max_length=256)
    kind: Literal["video", "frames"]
    # What it does, in words: "Trimmed, sped up 2× and captioned".
    summary: str = Field(max_length=200)
    status: Literal["getting_ffmpeg", "preparing", "editing", "saving", "saved", "failed", "stopped"]
    # How far it is, 0 to 1, when that is known (downloading ffmpeg, editing a video).
    progress: float | None = Field(ge=0, le=1)
    # While ffmpeg downloads (the first time only): bytes so far and in all.
    download_received: int | None = Field(ge=0)
    download_total: int | None = Field(ge=0)
    started_at: str = Field(max_length=80)
    ended_at: str | None = Field(max_length=80)
    # How long it has run (so far, or in all).
    seconds: float = Field(ge=0)
    # How long the edited video is (None for stills, or before it is known).
    duration_seconds: float | None = Field(ge=0)
    output_name: str = Field(max_length=120)
    # The saved video, or the contact sheet of the stills, shown with a preview (None until saved).
    media_ref: str | None = Field(max_length=512)
    mime_type: Literal["video/mp4", "image/jpeg", "image/png", "image/gif"] | None
    size_bytes: int | None = Field(ge=0)
    # Its size as shown, in pixels; left out when it isn't known.
    width: int | None = Field(default=None, ge=1, le=MAX_MEDIA_PIXELS)
    height: int | None = Field(default=None, ge=1, le=MAX_MEDIA_PIXELS)
    frame_count: int = Field(ge=0, le=64)
    stopped_by: Literal["", "you", "agent", "conversation", "quit"]
    problem: Literal["", "ffmpeg_unavailable", "download_failed", "edit_failed", "too_large", "not_saved"]
    # Why it failed, in plain words.
    detail: str = Field(max_length=400)
    # Which ffmpeg made it: "ffmpeg 7.1 (GPL version 3 or later), downloaded from PyPI".
    ffmpeg: str | None = Field(max_length=200)


class VideoEditPage(WireModel):
    """Video edits: those running now first, then finished ones, newest first."""
    items: list[VideoEditView] = Field(max_length=200)
    running: int = Field(ge=0)


VideoProjectId = Annotated[str, StringConstraints(pattern=r"^vid-[0-9a-f]{8}$")]
VideoSceneId = Annotated[str, StringConstraints(pattern=r"^s[0-9a-f]{6}$")]
VideoFootage = Literal["clip", "picture", "ai", "card", "screen"]
# A scene's shot (V15, ``video_studio.SHOTS``); "" none: the camera follows what was done.
VideoShot = Literal["", "wide", "medium", "close", "pan", "push"]
VideoRecipe = Literal["", "film", "youtube", "vlog", "montage", "explainer", "demo", "short"]
VideoGrade = Literal["natural", "warm", "cinematic", "vivid", "bw"]
VideoTransitions = Literal["cut", "crossfade"]
# How captions look: in a box, clean (a soft shadow), bold, centred, or a short's big words, one lit as it's said.
VideoCaptionStyle = Literal["box", "clean", "bold", "title", "word"]


class VideoChapter(WireModel):
    """Where a chapter of a made video starts, and its title (C7): for a YouTube description."""
    at: float = Field(ge=0)
    title: str = Field(max_length=120)


class VideoScene(WireModel):
    """One scene of a video project (5.3.1 B3): a piece of a video, its speed, zoom, card and line."""
    scene_id: VideoSceneId
    # Its video: a recording (rec-…), an edit (edit-…), a file in the chat or a workspace path; empty for a title
    # card (its card on the brand's colour, end seconds long).
    source: str = Field(max_length=512)
    start: float = Field(ge=0)
    end: float | None = Field(ge=0)
    speed: float = Field(ge=0.25, le=4)
    # [x, y, width, height], each 0 to 1: the region the scene punches in on.
    zoom: list[float] | None = Field(min_length=4, max_length=4)
    shot: VideoShot = ""
    card: str = Field(max_length=120)
    line: str = Field(max_length=300)
    # Its voice says the line as it is now (else it's voiced again when the video is made).
    voiced: bool
    # Where it starts on this version's video and how long it lasts there (None until it's made).
    at: float | None = Field(ge=0)
    length: float | None = Field(ge=0)
    # What the live preview plays: its video and its voice line, by reference (None when there's none to play).
    source_ref: str | None = Field(default=None, max_length=512)
    voice_ref: str | None = Field(default=None, max_length=512)
    # Its storyboard card (C1): its footage type (with no source, footage still to make, unless a card), what it
    # shows, its music cue, whether the person approved it, whether it has a frame to show (its frame route), and
    # how the made video got it: drawn now ("new"), unchanged from before ("reused"), or "" (a card, or not made).
    footage: VideoFootage = "clip"
    shows: str = Field(default="", max_length=200)
    cue: str = Field(default="", max_length=80)
    approved: bool = False
    has_frame: bool = False
    made: Literal["", "new", "reused"] = ""
    # Its sound (C6): who says its line (a character, in its own voice; "" the narrator), and its effects and
    # ambience (built-in names such as "whoosh" or "rain", or sound files in the chat by name).
    speaker: str = Field(default="", max_length=40)
    effects: list[str] = Field(default_factory=list, max_length=4)


class VideoSceneWrite(WireModel):
    """A scene as the Video panel writes it (an empty id is a new scene)."""
    scene_id: str = Field(default="", max_length=16, pattern=r"^(s[0-9a-f]{6})?$")
    source: str = Field(default="", max_length=512)
    start: float = Field(default=0, ge=0)
    end: float | None = Field(default=None, ge=0)
    speed: float = Field(default=1, ge=0.25, le=4)
    zoom: list[float] | None = Field(default=None, min_length=4, max_length=4)
    # Its shot (V15): "" none, the camera follows what was done; left out, a scene keeps its own.
    shot: VideoShot | None = None
    card: str = Field(default="", max_length=120)
    line: str = Field(default="", max_length=300)
    # Its storyboard card: left out, a scene keeps its own.
    footage: VideoFootage | None = None
    shows: str | None = Field(default=None, max_length=200)
    frame: str | None = Field(default=None, max_length=512)
    cue: str | None = Field(default=None, max_length=80)
    speaker: str | None = Field(default=None, max_length=40)
    effects: list[Annotated[str, StringConstraints(max_length=120)]] | None = Field(default=None, max_length=4)


class VideoCastMember(WireModel):
    """A character who speaks in a video, and the voice its lines are said in (C6)."""
    name: str = Field(min_length=1, max_length=40)
    voice: str = Field(max_length=64)


class VideoVersionView(WireModel):
    number: int = Field(ge=1)
    at: str = Field(max_length=80)
    by: Literal["you", "row-bot"]
    # What changed, in a few words.
    note: str = Field(max_length=200)


class VideoExportView(WireModel):
    """The same version in another shape, or as a GIF: the edit that makes it."""
    shape: Literal["16:9", "1:1", "9:16", "4:5", "gif"]
    edit: VideoEditView


class VideoExportProblemView(WireModel):
    """An export that failed before it had an edit to show, and why in plain words."""
    shape: Literal["16:9", "1:1", "9:16", "4:5", "gif"]
    reason: str = Field(max_length=300)


class VideoProjectExport(WireModel):
    shape: Literal["16:9", "1:1", "9:16", "4:5", "gif"]


VideoPlatform = Literal["youtube", "shorts", "tiktok", "reels", "instagram", "facebook", "x", "linkedin"]


class VideoPublishFile(WireModel):
    """A file of a publish kit in the chat's files: a thumbnail in a shape, or the subtitles in a format."""
    name: str = Field(min_length=1, max_length=240)
    ref: str = Field(min_length=1, max_length=512)
    shape: Literal["", "16:9", "1:1", "9:16", "4:5"] = ""
    format: Literal["", "srt", "vtt"] = ""


class VideoPublishKit(WireModel):
    """A made version's publish kit (C10), made when the person named where it's going: the post's title and
    description (YouTube's limits), a YouTube video's chapters, a thumbnail in each platform's shape, and its
    subtitles. Each platform's video is the version's own, or its export in that shape."""
    platforms: list[VideoPlatform] = Field(min_length=1, max_length=8)
    title: str = Field(max_length=100)
    description: str = Field(max_length=5000)
    chapters: list[VideoChapter] = Field(default_factory=list, max_length=200)
    thumbnails: list[VideoPublishFile] = Field(max_length=4)
    subtitles: list[VideoPublishFile] = Field(max_length=2)


class VideoBrand(WireModel):
    """The brand kit (5.3.1 B3): the look every video project uses unless a version turns it off."""
    colour: str = Field(pattern=r"^#[0-9a-fA-F]{6}$")
    captions: VideoCaptionStyle
    # A picture from Library › Media, by its reference; "" for none.
    logo: str = Field(max_length=512)
    logo_corner: Literal["top-left", "top-right", "bottom-left", "bottom-right"]
    intro: str = Field(max_length=120)
    outro: str = Field(max_length=120)
    music_mood: Literal["calm", "upbeat", "focused", "warm"]
    # Footage edge to edge (the default) or inset on the backdrop; a camera that follows what was done (zooming in
    # and ringing it), spotlights it or stays still (C9).
    framing: Literal["framed", "full"] = "full"
    camera: Literal["follow", "spotlight", "still"] = "follow"
    # The voice that says every video's lines ("" the one chosen in Settings) and its speed.
    voice: str = Field(default="", max_length=64)
    voice_speed: float = Field(default=1.0, ge=0.9, le=1.25)
    # Every video's mix is brought to this loudness (LUFS): -14 for social video.
    loudness: float = Field(default=-14.0, ge=-24, le=-10)
    # Every word's typeface, and how titles, lower thirds and the end card look (C5).
    font: Literal["sans", "modern", "serif", "display"] = "sans"
    titles: Literal["studio", "minimal", "bold"] = "studio"


class VideoVoiceAsk(WireModel):
    """What making a video would send to the person's cloud voice (5.6): its panel asks before it does."""
    company: str = Field(min_length=1, max_length=40)
    voice: str = Field(min_length=1, max_length=80)
    characters: int = Field(ge=1)
    scenes: int = Field(ge=1, le=200)
    # The chat asks again after about this many characters.
    covers: int = Field(ge=1)
    # Its characters' lines keep their own voices, on this computer.
    others: bool


class VideoProjectMake(WireModel):
    """Make a version: *voice* "cloud" agrees to *characters* going to the person's cloud voice, "own" uses Row-Bot's
    own voice for the whole film instead; left out, nothing was asked."""
    voice: Literal["", "cloud", "own"] = ""
    characters: int = Field(default=0, ge=0, le=10_000_000)


class VideoProjectView(WireModel):
    """A video project at one version (5.3.1 B3), shared by the Video panel and Row-Bot."""
    project_id: VideoProjectId
    conversation_id: str = Field(min_length=1, max_length=256)
    title: str = Field(min_length=1, max_length=80)
    latest: int = Field(ge=1)
    # Every kept version, newest first.
    versions: list[VideoVersionView] = Field(max_length=50)
    number: int = Field(ge=1)
    # The storyboard's one line: what the video is ("" none).
    logline: str = Field(default="", max_length=160)
    scenes: list[VideoScene] = Field(max_length=200)
    # The scenes this version added or changed against the one before it.
    changed: list[VideoSceneId] = Field(max_length=200)
    # A music file, "fit" (music made to fit the cut, in ``music_mood``: the version's own, else the brand kit's) or
    # "" none; and the cuts on its beat.
    music: str = Field(max_length=200)
    music_volume: float = Field(ge=0, le=1)
    music_mood: Literal["", "calm", "upbeat", "focused", "warm"] = ""
    on_beat: bool = False
    # The voice each character who speaks is said in.
    cast: list[VideoCastMember] = Field(default_factory=list, max_length=200)
    # One voice file said over the whole video ("" none): its scenes' lines then aren't said one by one.
    narration: str = Field(default="", max_length=200)
    captions: bool
    voice_lines: bool
    # Made with no sound at all; its lines, music and effects stay with it.
    silent: bool = False
    # draft (a storyboard: not made yet), voicing, rendering, made, failed or stopped.
    status: Literal["draft", "voicing", "rendering", "made", "failed", "stopped"]
    problem: str = Field(max_length=400)
    # The edit that makes (or made) this version's video.
    edit: VideoEditView | None
    # The review card's checks: sound, black and still stretches.
    checks: list[str] = Field(max_length=12)
    checks_passed: bool | None
    # Its shape ("" keeps its first video's), and its exports in other shapes or as a GIF.
    aspect: Literal["", "16:9", "1:1", "9:16", "4:5"]
    exports: list[VideoExportView] = Field(max_length=5)
    # Exports asked for that have no edit to show yet: being made all the same.
    exports_starting: list[Literal["16:9", "1:1", "9:16", "4:5", "gif"]] = Field(default_factory=list, max_length=5)
    export_problems: list[VideoExportProblemView] = Field(default_factory=list, max_length=5)
    # Made with the brand kit.
    brand: bool
    # Its own voice and speed for its lines ("" and 0: the brand kit's).
    voice: str = Field(default="", max_length=64)
    voice_speed: float = Field(default=0.0, ge=0, le=1.25)
    voice_ask: VideoVoiceAsk | None = None
    # It stopped with lines the cloud voice hasn't said: Row-Bot's own voice can say the film instead.
    own_voice_instead: bool = False
    # Its look as it's made (C5): its kind ("" none), and its grade, grain, letterbox and transitions (its own, else
    # its kind's); its footage's colour is matched to one look first.
    recipe: VideoRecipe = ""
    grade: VideoGrade = "natural"
    grain: bool = False
    letterbox: bool = False
    transitions: VideoTransitions = "cut"
    # How its captions look (its own, else its kind's, else the brand kit's), and a made video's chapters (C7).
    caption_style: VideoCaptionStyle = "box"
    chapters: list[VideoChapter] = Field(default_factory=list, max_length=200)
    # The made video's review sheet in the chat's files: frames of each scene, labelled ("" none yet).
    review_sheet: str = Field(default="", max_length=200)
    # Its publish kit, made when the person named a platform (C10); None none.
    publish: VideoPublishKit | None = None


class VideoProjectChange(WireModel):
    """The person's change in the Video panel, made on version ``base``: a new version, then its video."""
    base: int = Field(ge=1)
    scenes: list[VideoSceneWrite] = Field(min_length=1, max_length=200)
    title: str = Field(default="", max_length=80)
    # Its music (V12): a sound file of the chat by name, "fit" (made to fit the cut) or "" none; left out, unchanged.
    music: str | None = Field(default=None, max_length=200)
    # One of the person's own tracks from any chat (an upload's reference), copied into this one as its music (V15).
    music_from: str | None = Field(default=None, max_length=200)
    music_volume: float | None = Field(default=None, ge=0, le=1)
    captions: bool | None = None
    silent: bool | None = None
    brand: bool | None = None
    voice: str | None = Field(default=None, max_length=64)
    # A voice for a character who speaks (kept with a saved character in Library › Media).
    cast: list[VideoCastMember] | None = Field(default=None, max_length=200)
    # Its look (C5): left out, the version's own (else its kind's).
    grade: VideoGrade | None = None
    grain: bool | None = None
    letterbox: bool | None = None
    transitions: VideoTransitions | None = None
    caption_style: VideoCaptionStyle | None = None
    note: str = Field(default="", max_length=200)


class VideoSceneApproval(WireModel):
    """The person approves storyboard scenes of version ``base`` as they are, or takes that back (C1)."""
    base: int = Field(ge=1)
    scene_ids: list[VideoSceneId] = Field(min_length=1, max_length=200)
    approved: bool


class VideoProjectRestore(WireModel):
    """Back to an earlier version, as a new version."""
    number: int = Field(ge=1)


class VideoProjectStop(WireModel):
    """Stop making a version: its lines still to say, or its edit."""
    number: int = Field(ge=1)


RowBotSandboxId = Annotated[str, StringConstraints(pattern=r"^box-[0-9a-f]{8}$")]
SandboxPack = Literal["empty", "shop", "charity", "paperwork", "code"]


class RowBotSandboxView(WireModel):
    """A sandbox (5.3.1 B4): a second Row-Bot on its own data folder, port and workspace, on made-up data."""
    sandbox_id: RowBotSandboxId
    name: str = Field(min_length=1, max_length=60)
    pack: SandboxPack
    pack_name: str = Field(max_length=80)
    status: Literal["stopped", "starting", "running", "failed"]
    # Its address while it runs (on this computer only).
    url: str = Field(max_length=200)
    problem: str = Field(max_length=300)
    # No chat model chosen in it yet: the person opens it and signs in to a provider once (decision 4).
    needs_model: bool = False
    # The person's sign-ins it may use, by name (SB4): copied into its own keychain entry when it was made.
    sign_ins: list[str] = Field(max_length=64)
    # The person's GitHub sign-in: lent to it (``on``), or not (``off``), which its menu switches at any time; ``none``
    # when this Row-Bot has none to lend.
    github: Literal["on", "off", "none"] = "none"
    # Those lent to it that it can't use now, and why.
    sign_in_problems: list[RowBotSignInProblem] = Field(default_factory=list, max_length=64)
    # When it was saved as its starting point (X3), where Reset goes back to; none: Reset goes back to how it began.
    saved_at: float | None = None
    # When the idle pass will delete it, unused for 30 days (S4); set a week before, and none once it's started.
    deletes_at: float | None = None
    # Whether the person let Row-Bot use it for them in some chat: its menu then offers to stop that.
    row_bot_use: bool = False


class SandboxConnection(WireModel):
    id: str = Field(min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=48)


class SandboxWaiting(WireModel):
    id: str = Field(min_length=1, max_length=256)
    what: str = Field(min_length=1, max_length=160)


class SandboxStanding(WireModel):
    """What a sandbox tells the Row-Bot that made it: what it's connected to, and what it waits on now."""
    connections: list[SandboxConnection] = Field(max_length=200)
    waiting: list[SandboxWaiting] = Field(max_length=50)
    # One of those is a real payment.
    payment: bool
    # The loosest level anything there may run at: new chats, its chats and its workflows.
    level: Literal["block", "approve", "auto", "full"]


class RowBotSignInView(WireModel):
    """One of the person's sign-ins a new sandbox may use (SB4), and how: an API key saved in this Row-Bot,
    ``copied``; a ChatGPT, Grok or GitHub sign-in, ``lent`` while the sandbox runs; or the Claude plan, used through the
    person's own Claude app and its own sign-in (``own_app``), never copied."""
    provider_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=80)
    how: Literal["copied", "lent", "own_app"] = "copied"


class RowBotSignInProblem(WireModel):
    """A sign-in lent to a sandbox that it can't use: it ``ended``, so the person signs in again, or it was ``unread``
    just now, when this computer's secret storage couldn't be read."""
    provider_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=80)
    why: Literal["ended", "unread"]


class RowBotSandboxPage(WireModel):
    items: list[RowBotSandboxView] = Field(max_length=500)
    # The person's sign-ins a new one may use: keys copied, ChatGPT, Grok or GitHub lent, the Claude plan through
    # their own Claude app (no Claude credential is ever read or copied).
    sign_ins: list[RowBotSignInView] = Field(max_length=64)
    # False inside a sandbox: a sandbox starts no sandboxes of its own.
    available: bool
    # After a delete: what stayed of it, and where: files another program holds, keys the keychain wouldn't delete.
    stayed: str = Field(default="", max_length=512)


class WatchWorkflowDraft(WireModel):
    """What "Make this a workflow" fills the workflow editor with (B4); the person reviews it and saves."""

    name: str = Field(min_length=1, max_length=80)
    prompt: str = Field(min_length=1, max_length=4000)
    every_minutes: int = Field(ge=1, le=10080)
    # The project of the watch's chat, or '' outside an open one.
    chat_project_id: str = Field(default="", max_length=128)
    # The approval level a new workflow starts at: a phone shows it before it makes one.
    approval_mode: Literal["block", "approve", "auto", "full"]


class WatchView(WireModel):
    """A watch (B4): it checks a command, a page or a question again and again and speaks up only on a change."""

    mode: Literal["command", "page", "judged"]
    # The command, the page's address or the question.
    target: str = Field(max_length=500)
    checks: int = Field(ge=0)
    changes: int = Field(ge=0)
    max_changes: int = Field(ge=1)
    # The last check's time (ISO 8601 in UTC with its offset), "" before the first.
    checked_at: str = Field(max_length=32)
    # The last check's result in a line: "No change", "Couldn't check: …", or a judged check's own line.
    result: str = Field(max_length=200)
    trouble: bool
    checking: bool
    # What its checks and the turns it started used; the cost only when the provider says it.
    tokens: int = Field(ge=0)
    cost_usd: float | None = Field(default=None, ge=0)
    ended: Literal["", "expired", "capped"] = ""
    can_extend: bool
    workflow: WatchWorkflowDraft


class WaitView(WireModel):
    """Something a conversation waits for (5.3.1): it carries on there when it happens."""

    wait_id: str = Field(pattern=r"^[0-9a-f]{12}$")
    conversation_id: OpaqueId
    conversation_title: str = Field(max_length=160)
    kind: Literal["process", "check", "time", "conversation", "watch", "video"]
    label: str = Field(min_length=1, max_length=120)
    # "checks every 5 minutes" or "watching"; a watch's "every day" or "every 5–60 minutes"; "" for a time wait.
    how: str = Field(max_length=40)
    # When a time wait carries on, "" for the others; and until when any wait waits. ISO 8601 in UTC with its
    # offset: the client writes them in the viewer's own zone (M5, M11).
    at: str = Field(default="", max_length=32)
    until: str = Field(max_length=32)
    # "paused" is only ever a watch; "ended", a watch that ran out or reached its change cap and keeps its card
    # (with "Make this a workflow") until the person puts it away.
    status: Literal["waiting", "due", "paused", "ended"]
    watch: WatchView | None = None


class WaitPage(WireModel):
    schema_version: Literal[1] = 1
    items: list[WaitView] = Field(max_length=500)


class WatchCreate(WireModel):
    """``/watch 10m https://…`` or ``/watch 5m `cmd` `` (B4), set with no model call. A command must only read;
    one that doesn't is refused with ``watch_needs_approval`` and goes to the model, which shows the card."""

    mode: Literal["command", "page"]
    target: str = Field(min_length=1, max_length=500)
    # 0: it paces itself (every 5 minutes, slower while nothing changes, up to an hour).
    every_minutes: float = Field(ge=0, le=1440)


class WatchControl(WireModel):
    """The watch card's Pause, Resume, Check now and Extend (B4)."""

    action: Literal["pause", "resume", "check_now", "extend"]


# --- Proactive Row-Bot (5.3.4) ------------------------------------------------------------------------------

ProactiveKind = Literal["follow_up", "meeting_prep", "brief", "date", "change", "workflow_offer"]
ProactiveSource = Literal["mail", "calendar", "chats", "memory", "workflows", "monitor"]
ProactiveLevel = Literal["off", "quiet", "balanced", "eager"]
ProactiveRuleType = Literal["never_about", "fewer", "not_at_time"]
ProactiveClock = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
ProactiveMomentId = Annotated[str, Field(pattern=r"^[0-9a-f]{16}$")]
ProactiveTime = Annotated[str, Field(max_length=40)]


class ProactiveAction(WireModel):
    """One of a moment's (at most two) actions: the client performs it, then reports it with ``act``."""

    id: str = Field(min_length=1, max_length=40, pattern=r"^[a-z_]+$")
    label: str = Field(min_length=1, max_length=60)


class ProactiveMomentView(WireModel):
    """One thing worth the person's attention (a moment), as For you and Buddy show it."""

    moment_id: ProactiveMomentId
    kind: ProactiveKind
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(max_length=4000)
    urgency: Literal["normal", "urgent"]
    state: Literal["pending", "shown", "acted", "dismissed", "ignored", "expired", "dropped_stale"]
    # Where it went: "" not yet, "brief" carried by the morning brief, or the one surface it fired on.
    surface: Literal["", "for_you", "brief", "buddy", "notice", "desktop", "push", "channel"]
    created_at: ProactiveTime
    due_at: ProactiveTime
    expires_at: ProactiveTime
    shown_at: ProactiveTime
    actions: list[ProactiveAction] = Field(max_length=2)
    # What Row-Bot prepared for it (a brief or a drafted reply), "" when nothing.
    prepared_ref: str = Field(max_length=64)
    evidence_count: int = Field(ge=0, le=20)
    # For you's group, decided on the server from what the moment is about (never from when it was shown).
    group: Literal["now", "later_today", "ready"] = "ready"
    # When the thing it's about happens (a meeting's start, a date's day at noon, a promise's time), "" when it
    # has no time of its own.
    starts_at: ProactiveTime = ""


class ProactiveMomentPage(WireModel):
    """For you: the open moments, urgent first."""

    schema_version: Literal[1]
    items: list[ProactiveMomentView] = Field(max_length=200)


class ProactiveEvidence(WireModel):
    """A source a moment rests on: an event, a message, a memory, a conversation, a workflow run, a check."""

    type: Literal["event", "message", "thread", "memory", "conversation", "workflow_run", "check", "ask"]
    id: str = Field(max_length=300)
    label: str = Field(max_length=300)
    source: str = Field(max_length=300)


class ProactiveActivityEntry(WireModel):
    """One line of the Activity log: a pass (silent ones too), a moment's step, a rule or a kind going quiet."""

    entry_id: int = Field(ge=1, le=9007199254740991)
    at: ProactiveTime
    kind: Literal["pass", "moment", "rule", "quiet"]
    summary: str = Field(max_length=500)
    moment_id: str = Field(max_length=16, pattern=r"^([0-9a-f]{16})?$")


class ProactiveMomentDetail(WireModel):
    """"Why this?": a moment with its evidence, why it got through, and its history."""

    schema_version: Literal[1]
    moment: ProactiveMomentView
    # The chat an ``act`` with ``continue_in_chat`` carried on in (open it); "" otherwise.
    conversation_id: str = Field(max_length=256)
    # The draft workflow an ``act`` with ``make_workflow`` made (open it for review: it is off and
    # unscheduled); "" otherwise.
    workflow_id: str = Field(default="", max_length=64)
    summary: str = Field(max_length=2000)
    evidence: list[ProactiveEvidence] = Field(max_length=20)
    why: list[Annotated[str, Field(max_length=300)]] = Field(max_length=8)
    history: list[ProactiveActivityEntry] = Field(max_length=50)


class ProactiveFeedback(WireModel):
    """What the person did with a moment. ``less_like_this`` names its scope; ``act`` may name the action."""

    action: Literal["act", "dismiss", "not_now", "less_like_this"]
    scope: Literal["", "topic", "kind", "time"] = ""
    action_id: str = Field(default="", max_length=40, pattern=r"^[a-z_]*$")


class ProactiveActivityPage(WireModel):
    schema_version: Literal[1]
    items: list[ProactiveActivityEntry] = Field(max_length=200)
    # Pass as ``before`` for the next (older) page; null at the end.
    next_before: int | None = Field(ge=1, le=9007199254740991)


class ProactiveLevelView(WireModel):
    id: ProactiveLevel
    label: str = Field(max_length=40)
    example: str = Field(max_length=300)


class ProactiveSourceView(WireModel):
    id: ProactiveSource
    label: str = Field(max_length=60)
    on: bool
    privacy: str = Field(max_length=400)
    # One of the person's apps for it is on and signed in (mail, calendar); Row-Bot's own are always.
    connected: bool = True


class ProactiveKindCounts(WireModel):
    """A kind's last 30 days: reached a surface, acted on, dismissed, left alone. Kept on this computer."""

    shown: int = Field(default=0, ge=0, le=1_000_000)
    acted: int = Field(default=0, ge=0, le=1_000_000)
    dismissed: int = Field(default=0, ge=0, le=1_000_000)
    ignored: int = Field(default=0, ge=0, le=1_000_000)


class ProactiveKindView(WireModel):
    id: ProactiveKind
    label: str = Field(max_length=60)
    on: bool
    # May reach a chat app when the person is away.
    urgent: bool
    # Went quiet after being ignored; turning it on again lets it speak.
    quieted: bool
    last_30_days: ProactiveKindCounts = Field(default_factory=ProactiveKindCounts)


class ProactiveRuleView(WireModel):
    rule_id: str = Field(pattern=r"^[0-9a-f]{12}$")
    type: ProactiveRuleType
    kind: Literal["", "follow_up", "meeting_prep", "brief", "date", "change", "workflow_offer"]
    topic: str = Field(max_length=120)
    hour: int = Field(ge=-1, le=23)
    words: str = Field(max_length=200)


class ProactiveSettingsView(WireModel):
    """Settings › Proactive: the person's choices, each source's privacy line, and their rules."""

    schema_version: Literal[1]
    level: ProactiveLevel
    levels: list[ProactiveLevelView] = Field(max_length=4)
    quiet_start: ProactiveClock
    quiet_end: ProactiveClock
    day_end: ProactiveClock
    follow_up_days: int = Field(ge=1, le=30)
    desktop_context: bool
    desktop_context_privacy: str = Field(max_length=400)
    sources: list[ProactiveSourceView] = Field(max_length=6)
    kinds: list[ProactiveKindView] = Field(max_length=6)
    # The chat app urgent kinds may reach when the person is away ("" none).
    channel: str = Field(max_length=64)
    # The end-of-day wrap comes at day_end (off at Quiet, on at Balanced and Eager until the person chooses).
    wrap: bool = False
    # The first-run introduction was answered or dismissed (once per person, on any device).
    introduced: bool = False
    rules: list[ProactiveRuleView] = Field(max_length=200)
    privacy: str = Field(max_length=600)


class ProactiveSettingsChange(WireModel):
    """A change to some of the choices; what is left out stays as it is."""

    level: ProactiveLevel | None = None
    quiet_start: ProactiveClock | None = None
    quiet_end: ProactiveClock | None = None
    day_end: ProactiveClock | None = None
    follow_up_days: int | None = Field(default=None, ge=1, le=30)
    desktop_context: bool | None = None
    sources: dict[ProactiveSource, bool] | None = Field(default=None, max_length=6)
    kinds: dict[ProactiveKind, bool] | None = Field(default=None, max_length=6)
    urgent_kinds: list[ProactiveKind] | None = Field(default=None, max_length=6)
    channel: str | None = Field(default=None, max_length=64)
    # The person's own choice for the end-of-day wrap, whatever the level.
    wrap: bool | None = None
    introduced: bool | None = None


class ProactiveRuleWrite(WireModel):
    type: ProactiveRuleType
    kind: Literal["", "follow_up", "meeting_prep", "brief", "date", "change", "workflow_offer"] = ""
    topic: str = Field(default="", max_length=120)
    hour: int = Field(default=-1, ge=-1, le=23)


class ProactiveDraftSendCard(WireModel):
    """The approval card for sending a reply Row-Bot drafted: always shown, under every approval level."""

    binding: str = Field(max_length=300)
    action: str = Field(max_length=300)
    destination: str = Field(max_length=300)
    account: str = Field(max_length=300)
    subject: str = Field(max_length=300)
    text: str = Field(max_length=20_000)
    reason: str = Field(max_length=300)
    asked_at: ProactiveTime


class ProactiveDraftView(WireModel):
    """Something Row-Bot prepared for a moment (a meeting brief, a drafted reply): saved, never sent."""

    schema_version: Literal[1] = 1
    draft_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    moment_id: ProactiveMomentId
    kind: Literal["brief", "reply"]
    title: str = Field(max_length=200)
    # As the person last saved it (Row-Bot's own words until then).
    body: str = Field(max_length=20_000)
    created_at: ProactiveTime
    # A reply's recipient, subject and the thread it answers ("" for a brief, or when unknown).
    reply_to: str = Field(default="", max_length=320)
    subject: str = Field(default="", max_length=300)
    thread: str = Field(default="", max_length=300)
    # The person's mail app it goes out through: "Gmail", "Outlook" or "".
    app: str = Field(default="", max_length=40)
    updated_at: ProactiveTime = ""
    sent_at: ProactiveTime = ""
    # Why it can't be sent now, in words ("" when it can).
    send_blocked: str = Field(default="", max_length=200)
    # The approval card while sending it waits for the person's answer (null otherwise).
    send: ProactiveDraftSendCard | None = None


class ProactiveDraftPage(WireModel):
    schema_version: Literal[1]
    items: list[ProactiveDraftView] = Field(max_length=100)


class ProactiveDraftEdit(WireModel):
    """The person's edits to a drafted reply; ``to`` and ``subject`` stay as they are when left out."""

    body: str = Field(max_length=20_000)
    to: str | None = Field(default=None, max_length=320)
    subject: str | None = Field(default=None, max_length=300)


class ProactiveDraftSendAnswer(WireModel):
    """The person's answer on the card, carrying the binding of exactly the card they saw."""

    binding: str = Field(min_length=1, max_length=300)
    approved: bool


class ProactiveDraftSendOutcome(WireModel):
    """sent (after approval), denied (nothing sent), changed (the reply changed since the card: look again)
    or failed (the mail app couldn't send it)."""

    schema_version: Literal[1]
    outcome: Literal["sent", "denied", "changed", "failed"]
    words: str = Field(max_length=300)
    draft: ProactiveDraftView


class ProactivePreviewItem(WireModel):
    moment_id: ProactiveMomentId
    kind: ProactiveKind
    title: str = Field(max_length=200)
    # When it would have come up ("" when it stays on Home).
    at: ProactiveTime
    # The surface it went to, or would have: Buddy's bubble, a desktop or in-app notification, the phone, the
    # chosen chat app, or Home only.
    where: Literal["buddy", "notification", "phone", "chat_app", "home"]
    # Carried in the morning brief.
    in_brief: bool


class ProactivePreviewLevel(WireModel):
    level: ProactiveLevel
    items: list[ProactivePreviewItem] = Field(max_length=500)


class ProactivePreview(WireModel):
    """What each level would have brought up today, from today's moments; ``example`` when there were none."""

    schema_version: Literal[1]
    example: bool
    levels: list[ProactivePreviewLevel] = Field(max_length=4)


class ProactiveBoundary(WireModel):
    """The client says the app just opened: a natural break for moments that wait for one."""

    kind: Literal["app_open"]


class ProactiveBoundaryNoted(WireModel):
    schema_version: Literal[1]
    noted: Literal["app_open"]


class RowBotSandboxCreate(WireModel):
    name: str = Field(default="", max_length=60)
    pack: SandboxPack = "empty"
    # The sign-ins the person ticked (provider ids from the page's ``sign_ins``).
    sign_ins: list[str] = Field(default_factory=list, max_length=64)


class RowBotSandboxLink(WireModel):
    """The sandbox's address with a one-time sign-in, for the person's own window or browser."""
    url: str = Field(max_length=600)


SandboxJobId = Annotated[str, StringConstraints(pattern=r"^prep-[0-9a-f]{8}$")]


class SandboxJobView(WireModel):
    """Prepare sandbox, or the sandbox image's download (F18): one job of a conversation's code folder."""
    job_id: SandboxJobId
    conversation_id: str = Field(min_length=1, max_length=256)
    workspace_name: str = Field(max_length=200)
    kind: Literal["prepare", "pull"]
    status: Literal["pulling", "installing", "finishing", "ready", "failed", "stopped"]
    # What it installs, in words: "pytest and the project with its test extra".
    summary: str = Field(max_length=300)
    # The project files it read: "pyproject.toml", "requirements-dev.txt", "package.json".
    sources: list[str] = Field(max_length=16)
    # The commands it runs in the sandbox, one line each.
    commands: list[str] = Field(max_length=4)
    image: str = Field(max_length=256)
    started_at: str = Field(max_length=80)
    ended_at: str | None = Field(max_length=80)
    seconds: float = Field(ge=0)
    # The sandbox network for the install: "on" only while it installs.
    network: Literal["on", "off"]
    network_on_at: str | None = Field(max_length=80)
    network_off_at: str | None = Field(max_length=80)
    # False only when Row-Bot couldn't confirm the install container (and its network) went away.
    network_off_confirmed: bool
    process_id: str | None = Field(max_length=64, pattern=r"^proc-[0-9a-f]{8}$")
    # The install's latest line of output while it runs.
    progress: str = Field(max_length=160)
    by: Literal["you", "agent"]
    stopped_by: Literal["", "you", "agent", "conversation", "quit"]
    problem: Literal["", "pull_failed", "install_failed", "not_finished"]
    detail: str = Field(max_length=400)


class SandboxJobPage(WireModel):
    """Sandbox jobs: those running now first, then finished ones, newest first."""
    items: list[SandboxJobView] = Field(max_length=100)
    running: int = Field(ge=0)


class SandboxPlanView(WireModel):
    """What Prepare sandbox would install, read from the project's own files."""
    summary: str = Field(max_length=300)
    sources: list[str] = Field(max_length=16)
    commands: list[str] = Field(max_length=4)


class SandboxStatusView(WireModel):
    """A conversation's code folder's sandbox: Docker, its image, Prepare, and the latest job (F18)."""
    workspace_name: str = Field(max_length=200)
    execution_mode: Literal["local", "docker"]
    # The sandbox's own network setting (Prepare never changes it).
    network: Literal["off", "ask", "on"]
    image: str = Field(max_length=256)
    # The image's download size in words, when Row-Bot knows it ("about 570 MB").
    image_download: str | None = Field(max_length=40)
    runtime: Literal["ready", "unavailable", "not_checked"]
    runtime_detail: str = Field(max_length=300)
    # None until Docker was asked (Docker mode only).
    image_present: bool | None
    prepare: SandboxPlanView | None
    job: SandboxJobView | None


class SandboxStartPayload(WireModel):
    """The person confirmed it in the app (their approval for this one)."""
    confirmed: Literal[True]


class WorkspaceFolderCrumb(WireModel):
    """One folder on the way from the workspace root to the folder shown."""
    name: str = Field(min_length=1, max_length=260)
    # Its names under the root joined with "/" ("" is the root).
    path: str = Field(max_length=1024)


class WorkspaceFolderEntry(WireModel):
    """A folder inside the folder shown: a code folder to choose, or a folder to open."""
    name: str = Field(min_length=1, max_length=260)
    path: str = Field(min_length=1, max_length=1024)
    # It is a Git repository (it has .git).
    is_git: bool


class WorkspaceFolderPage(WireModel):
    """The folders in one folder of the Developer workspace root (F19): folders only, no host path."""
    path: str = Field(max_length=1024)
    # The folder shown: the root's own name ("Row-Bot") at the root.
    name: str = Field(min_length=1, max_length=4096)
    crumbs: list[WorkspaceFolderCrumb] = Field(min_length=1, max_length=32)
    folders: list[WorkspaceFolderEntry] = Field(max_length=500)
    # More folders are here than are listed.
    truncated: bool
    is_root: bool


DeliveryId = Annotated[str, StringConstraints(pattern=r"^send-[0-9a-f]{8}$")]


class DeliveryFile(WireModel):
    """One file a delivery sent, or tried to (F7): its name and size, never where it came from."""
    index: int = Field(ge=0, le=49)  # A send holds up to file_deliveries.MAX_FILES (50) files.
    name: str = Field(min_length=1, max_length=120)
    size_bytes: int = Field(ge=0)
    mime_type: str = Field(max_length=128)
    sent: bool
    # Sent to the person's devices and not expired: the download works with their session.
    downloadable: bool
    # Sent to the person's devices as the chat's own file: the card plays it inline, after the link expires too.
    media_ref: str | None = Field(default=None, max_length=512)


class DeliveryView(WireModel):
    """Files sent from a conversation to the person's own devices or to a chat app (F7)."""
    delivery_id: DeliveryId
    conversation_id: str = Field(min_length=1, max_length=256)
    target: Literal["devices", "channel"]
    # The chat app (its registry name and how people call it), for a channel delivery.
    channel: str = Field(max_length=64)
    channel_label: str = Field(max_length=80)
    # Where it went, in words: "your Telegram chat", "this Slack thread".
    place: str = Field(max_length=120)
    # Other people share that chat.
    shared: bool
    status: Literal["sent", "partly_sent", "failed", "expired"]
    problem: Literal["", "too_large", "cant_send_files", "not_running", "not_linked", "send_failed", "store_full",
                     "unavailable"]
    # Why it didn't go, in plain words.
    detail: str = Field(max_length=600)
    # The size limit that applied, when the problem is size.
    limit_bytes: int | None = Field(ge=0)
    files: list[DeliveryFile] = Field(max_length=50)
    created_at: str = Field(max_length=80)
    # When the downloads end (devices only).
    expires_at: str | None = Field(max_length=80)
    # Who allowed it: nobody needed to (devices), you, the reviewer (Auto), or Hands-off.
    approval: Literal["", "not_needed", "you", "reviewer", "hands_off"]
    # It didn't go to a chat app, and the person can send it to their devices instead.
    can_send_to_devices: bool
    # The delivery to the person's devices made from this one instead.
    sent_instead: DeliveryId | None


class DeliveryPage(WireModel):
    """A conversation's deliveries, or every one, newest first."""
    items: list[DeliveryView] = Field(max_length=200)


PageId = Annotated[str, StringConstraints(pattern=r"^page-[0-9a-f]{8}$")]
PageColour = Annotated[str, StringConstraints(pattern=r"^#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$")]


class PageDecisionView(WireModel):
    """One decision on a page, as the person made it there; ``sent`` once they sent it to the chat."""
    id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")]
    choice: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=2000)
    label: str = Field(default="", max_length=200)
    sent: bool = False


class PageView(WireModel):
    """A page the agent made in a chat (N5): what its card, panel and the Library show."""
    page_id: PageId
    conversation_id: str = Field(min_length=1, max_length=256)
    conversation_title: str = Field(default="", max_length=256)
    title: str = Field(min_length=1, max_length=120)
    version: int = Field(ge=1)
    libraries: list[Literal["charts", "rowbot-style"]] = Field(default_factory=list, max_length=2)
    created_at: str = Field(max_length=64)
    updated_at: str = Field(max_length=64)
    state_revision: int = Field(ge=0)
    # Decisions not yet sent: the footer's "3 decisions · Send to Row-Bot".
    pending: int = Field(ge=0, le=200)
    decisions: list[PageDecisionView] = Field(default_factory=list, max_length=200)


class PagePage(WireModel):
    """Library › Pages, or one chat's pages: most recently changed first."""
    items: list[PageView] = Field(max_length=500)


MediaTag = Annotated[str, StringConstraints(min_length=1, max_length=40)]


class MediaItem(WireModel):
    """One picture, video or sound in Library › Media (5.3.1 B3), from the chat that keeps it."""
    ref: str = Field(min_length=3, max_length=300)
    name: str = Field(min_length=1, max_length=240)
    kind: Literal["image", "video", "audio"]
    mime_type: str = Field(max_length=64)
    # Every part together, for a long recording saved in several files.
    size: int = Field(ge=1)
    parts: int = Field(default=1, ge=1, le=1001)
    added_at: str = Field(max_length=40)
    conversation_id: str = Field(min_length=1, max_length=256)
    conversation_title: str = Field(default="", max_length=256)
    tags: list[MediaTag] = Field(default_factory=list, max_length=12)


class MediaPage(WireModel):
    """Library › Media: newest first."""
    items: list[MediaItem] = Field(max_length=500)


class MediaTagsWrite(WireModel):
    ref: str = Field(min_length=3, max_length=300)
    tags: list[MediaTag] = Field(max_length=12)


class MediaTags(WireModel):
    ref: str = Field(min_length=3, max_length=300)
    tags: list[MediaTag] = Field(max_length=12)


# What a file is to the person (W1): a final, a draft, a working file made on the way, or a file they added.
OutputRole = Literal["final", "draft", "working", "upload"]


class OutputVersionView(WireModel):
    """One version of an output: a file in its chat."""
    ref: str = Field(min_length=3, max_length=300)
    version: int = Field(ge=1, le=100_000)
    role: OutputRole
    file_name: str = Field(min_length=1, max_length=240)
    mime_type: str = Field(max_length=64)
    size: int = Field(ge=1)
    created_at: str = Field(max_length=40)


class OutputView(OutputVersionView):
    """One thing in a chat's outputs (W3): the version shown (its final, else its latest draft), its versions
    newest first, and how many working files were made for it on the way."""
    id: str = Field(pattern=r"^[0-9a-f]{24}$")
    conversation_id: str = Field(min_length=1, max_length=256)
    conversation_title: str = Field(default="", max_length=256)
    name: str = Field(min_length=1, max_length=240)
    kind: Literal["video", "image", "audio", "document", "file"]
    versions: list[OutputVersionView] = Field(min_length=1, max_length=50)
    version_count: int = Field(ge=1)
    working_count: int = Field(ge=0)
    updated_at: str = Field(max_length=40)
    # A long recording's later parts, in order, after its first (``ref``); ``size`` is every part together.
    later_parts: list[str] = Field(default_factory=list, max_length=1000)
    tags: list[MediaTag] = Field(default_factory=list, max_length=12)


class OutputCounts(WireModel):
    """How many outputs each filter lists in one chat."""
    made: int = Field(ge=0)
    uploads: int = Field(ge=0)
    working: int = Field(ge=0)


ChatFileHoldId = Annotated[str, StringConstraints(pattern=r"^del-[0-9a-f]{12}$")]


class ChatFileRef(WireModel):
    ref: str = Field(min_length=3, max_length=300)


class ChatFileDeletePlan(WireModel):
    """What deleting one tile of a chat's Files takes, or why it can't be deleted now (``why``: what uses it)."""
    title: str = Field(min_length=1, max_length=240)
    parts: int = Field(ge=1)
    versions: int = Field(ge=1)
    size_bytes: int = Field(ge=0)
    why: str = Field(default="", max_length=600)


class DeletedChatFile(WireModel):
    """Something deleted from a chat's Files that Undo can still bring back, for this many more seconds."""
    hold_id: ChatFileHoldId
    conversation_id: str = Field(min_length=1, max_length=256)
    title: str = Field(min_length=1, max_length=240)
    kind: Literal["video", "image", "audio", "document", "file"]
    parts: int = Field(ge=1)
    versions: int = Field(ge=1)
    size_bytes: int = Field(ge=0)
    seconds_left: int = Field(ge=0, le=600)


class ChatFileUndo(WireModel):
    hold_id: ChatFileHoldId


class ChatFileDeleteResult(WireModel):
    """What a delete or its Undo did: the item, or None and why it wasn't done, in words."""
    item: DeletedChatFile | None
    why: str = Field(default="", max_length=600)
    # A deleted file a step's card asks about: Undo brought it back, and it is still there.
    back: bool = False


class OutputPage(WireModel):
    """A chat's outputs, or every chat's (Library › Media, the phone's Files): newest first."""
    items: list[OutputView] = Field(max_length=500)
    # One chat's, with what was made in it: the files the person added, newest first.
    added: list[OutputView] = Field(default_factory=list, max_length=200)
    # One chat's: what was deleted from it and can still be undone, newest first.
    deleted: list[DeletedChatFile] = Field(default_factory=list, max_length=200)
    counts: OutputCounts | None = None
    # The page after this one (pass it as ``before``); None on the last page.
    next: str | None = Field(default=None, max_length=64)


class PageTheme(WireModel):
    """Row-Bot's colours for both themes (token name to colour) and the one in use."""
    mode: Literal["light", "dark"]
    light: dict[str, PageColour] = Field(default_factory=dict, max_length=64)
    dark: dict[str, PageColour] = Field(default_factory=dict, max_length=64)


class PageFrameRequest(WireModel):
    theme: PageTheme


class PageFrame(WireModel):
    """The page's frame address, served once to a frame with ``sandbox="allow-scripts"``."""
    frame_url: Annotated[str, StringConstraints(pattern=r"^/page-frames/[0-9a-f]{32}$")]
    page: PageView


class AttachmentFrame(WireModel):
    """A PDF attachment's preview address, framed only by Row-Bot's own pages (Safari, 5.5.1)."""
    frame_url: Annotated[str, StringConstraints(pattern=r"^/api/v1/attachment-frames/[0-9a-f]{32}$")]


class PageStateWrite(WireModel):
    """The page's whole new state (an object, up to 256 KB), from its bridge."""
    state: dict[str, Any]


class PageDecisionWrite(WireModel):
    """One decision recorded by the page's bridge; a null choice clears it. Nothing is sent."""
    id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")]
    choice: str | None = Field(default=None, min_length=1, max_length=40)
    note: str = Field(default="", max_length=2000)
    label: str = Field(default="", max_length=200)


class LocalAddressGrantView(WireModel):
    """An address on this computer one conversation's browser may open (F4): one origin, for an hour."""
    grant_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
    # As people write it: "localhost:5173".
    address: str = Field(min_length=1, max_length=300)
    origin: str = Field(min_length=1, max_length=300)
    # Who allowed it: the person, the reviewer under Auto, Hands-off, or a server Row-Bot started in the chat.
    source: Literal["you", "reviewer", "hands_off", "row_bot_server"]
    granted_at: str = Field(max_length=80)
    expires_at: str = Field(max_length=80)


class LocalAddressPage(WireModel):
    """The local addresses a conversation's browser may open now, oldest first."""
    conversation_id: str = Field(min_length=1, max_length=256)
    items: list[LocalAddressGrantView] = Field(max_length=64)


class McpChatState(WireModel):
    """Whether connected MCP servers' tools reach the chat ("Enable in chat", B130)."""
    schema_version: Literal[1]
    resource_revision: str | None = Field(pattern=r"^[0-9a-f]{64}$")
    availability: Literal["available", "missing", "registration_unavailable", "recovery_required", "unavailable"]
    saved_enabled: bool | None
    effective_enabled: bool | None
    registered: bool


class McpChatReviewRequest(WireModel):
    resource_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    enabled: bool


class McpChatReview(McpChatReviewRequest):
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    nonce: str = Field(min_length=1, max_length=128)


class McpChatPayload(McpChatReviewRequest):
    nonce: str = Field(min_length=1, max_length=128)


class McpChatOutcome(WireModel):
    schema_version: Literal[1]
    status: Literal["saved", "partial"]
    resource_revision: str | None = Field(pattern=r"^[0-9a-f]{64}$")
    saved_enabled: bool | None
    effective_enabled: bool | None
    code: str | None = Field(max_length=128)


class McpPolicyTool(WireModel):
    tool_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    name: str = Field(max_length=128)
    enabled: bool | None
    requires_approval: bool | None
    approval_locked: bool
    destructive: bool | None


class McpPolicyPage(WireModel):
    schema_version: Literal[1]
    revision: str | None = Field(pattern=r"^[0-9a-f]{64}$")
    server_id: str | None = Field(pattern=r"^[0-9a-f]{64}$")
    availability: Literal[
        "available",
        "missing",
        "unavailable",
        "recovery_required",
        "not_found",
        "partial",
    ]
    global_enabled: bool | None
    server_enabled: bool | None
    resources_enabled: bool | None
    prompts_enabled: bool | None
    items: list[McpPolicyTool] = Field(max_length=50)
    total: int | None = Field(ge=0, le=10000)
    next_cursor: str | None = Field(max_length=2048)


class McpGlobalPolicyIntent(WireModel):
    operation: Literal["global_enabled"]
    enabled: bool


class McpServerPolicyIntent(WireModel):
    operation: Literal["server_enabled"]
    server_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    enabled: bool


class McpToolPolicyIntent(WireModel):
    operation: Literal["tool_enabled", "tool_approval"]
    server_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    tool_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    enabled: bool


class McpUtilityPolicyIntent(WireModel):
    operation: Literal["utility_enabled"]
    server_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    utility: Literal["resources", "prompts"]
    enabled: bool


class McpPolicyRequest(WireModel):
    target: McpTarget | None = None
    configuration_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    intent: (
        McpGlobalPolicyIntent
        | McpServerPolicyIntent
        | McpToolPolicyIntent
        | McpUtilityPolicyIntent
    )


class McpPolicyPayload(McpPolicyRequest):
    nonce: str = Field(min_length=1, max_length=128)


class McpPolicyReview(WireModel):
    configuration_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation: Literal[
        "global_enabled",
        "server_enabled",
        "tool_enabled",
        "tool_approval",
        "utility_enabled",
    ]
    action_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    server_ids: list[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]] = (
        Field(max_length=1)
    )
    saved_disabled: None
    nonce: str = Field(min_length=1, max_length=128)


class McpRuntimeReviewRequest(WireModel):
    target: McpTarget | None = None
    resource_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    server_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation: Literal["connect", "test", "disconnect"]
    expected_runtime_id: UUID | None


class McpRuntimePayload(McpRuntimeReviewRequest):
    nonce: str = Field(min_length=1, max_length=128)


class McpRuntimeReview(WireModel):
    resource_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    server_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation: Literal["connect", "test", "disconnect"]
    runtime_id: UUID | None
    action_digest: str = Field(min_length=1, max_length=128)
    nonce: str = Field(min_length=1, max_length=128)


class McpRuntimeOutcome(WireModel):
    schema_version: Literal[1]
    server_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation: Literal["connect", "test", "disconnect"]
    runtime_id: UUID | None
    state: Literal[
        "not_started",
        "connecting",
        "connected",
        "stopping",
        "stopped",
        "failed",
        "dependency_missing",
        "cleanup_incomplete",
        "unknown",
        "tested",
    ]
    session_quiesced: bool | None
    code: (
        Literal[
            "mcp_cleanup_incomplete", "mcp_runtime_unconfirmed", "mcp_connection_failed"
        ]
        | None
    )


class ProviderCredentialState(WireModel):
    schema_version: Literal[1] = 1
    provider_id: str = Field(min_length=1, max_length=160)
    revision: str = Field(min_length=64, max_length=64)
    configured: bool
    source: Literal[
        "environment",
        "secret_file",
        "conflict",
        "session",
        "keyring",
        "encrypted_file",
        "api_keys",
        "shared",
        "unknown",
    ]
    externally_managed: bool
    storage_unavailable: bool
    recovery_available: bool
    runtime_state: Literal["unknown"] = "unknown"


class ProviderSettingsSnapshot(ProviderCredentialState):
    display_name: str = Field(max_length=256)
    # Older keys of this provider's that an import replaced, each still kept as a backup.
    kept_keys: list[KeptKey] = Field(default_factory=list, max_length=256)


class ProviderSettingsReviewRequest(WireModel):
    provider_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation: Literal["save", "clear", "restore"]
    value: str | None = Field(default=None, max_length=16384)


class ProviderSettingsReview(WireModel):
    provider_id: OpaqueId
    provider_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    operation: Literal["save", "clear", "restore"]
    action_digest: str = Field(min_length=1, max_length=128)
    nonce: str = Field(min_length=1, max_length=128)
    snapshot: ProviderSettingsSnapshot


class ProviderSettingsReceipt(WireModel):
    command_id: UUID
    status: Literal["completed", "rejected", "uncertain"]
    published: bool
    credential: ProviderSettingsSnapshot


class ProviderCredentialPayload(WireModel):
    provider_id: OpaqueId
    provider_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    nonce: str = Field(min_length=1, max_length=128)


class ProviderCredentialSavePayload(ProviderCredentialPayload):
    value: str = Field(min_length=1, max_length=16384)


class ProviderStatusSnapshot(WireModel):
    schema_version: Literal[1] = 1
    revision: str = Field(min_length=1, max_length=128)
    generated_at: float | None = None
    freshness: Literal["fresh", "stale", "unavailable"]
    refresh_running: bool
    providers: list[ProviderStatusRow] = Field(max_length=512)
    total_models: int = Field(ge=0)


class ClaudePlanStatus(WireModel):
    """Claude Code on the computer running Row-Bot: never a credential, a path or an account name."""

    # not_offered: a sandbox made without the person's Claude plan (SB4).
    state: Literal["not_installed", "signed_out", "too_old", "ready", "error", "not_offered"]
    version: str = Field(max_length=40)
    minimum_version: str = Field(max_length=40)
    # The plan Claude Code is signed in with ("Claude Max"), when it says.
    plan: str = Field(max_length=80)
    # Plain words for a signed-out or error state; "" when the state says it all.
    detail: str = Field(max_length=256)
    # The old Claude sign-in had this profile set up: Settings says to set it up again.
    set_up_again: bool
    # Signed out after Claude had worked here: Claude signed the person out (U11).
    signed_in_before: bool = False


class ClaudeCodeInstallRequest(WireModel):
    """Install Claude Code from Anthropic (H14); ``update`` reinstalls the newest over one already there."""

    update: bool = False


class ClaudeCodeInstallState(WireModel):
    """Installing Claude Code: progress and a plain reason, never a path, a URL or the installer's output."""

    state: Literal["idle", "running", "done", "failed"]
    step: Literal["", "download", "check", "install"]
    received: int = Field(ge=0)
    total: int = Field(ge=0)
    version: str = Field(max_length=40)
    reason: Literal["", "no_internet", "download_failed", "checksum_mismatch", "disk_full",
                    "unsupported_platform", "install_failed"]


class ProviderLiveCard(WireModel):
    provider_id: OpaqueId
    display_name: str = Field(max_length=256)
    group: Literal["local", "subscription", "api", "custom"]
    icon: str = Field(max_length=32)
    configured: bool
    source: str = Field(max_length=80)
    runtime_enabled: bool
    model_count: int | None = Field(default=None, ge=0)
    model_count_source: str = Field(max_length=80)
    chat_count: int = Field(ge=0)
    media_count: int = Field(ge=0)
    plan_type: str = Field(max_length=80)
    fingerprint: str = Field(max_length=80)
    account_id_hash: str = Field(max_length=80)
    user_hash: str = Field(max_length=80)
    oauth_client_id_fingerprint: str = Field(max_length=80)
    oauth_client_id_configured: bool
    external_reference_exists: bool
    reconnect_required: bool = False
    # The provider refused the saved API key when its model list was last read.
    key_refused: bool = False
    risk_label: str = Field(max_length=80)
    last_runtime_probe_ok: bool | None = None
    billing: Literal["subscription", "pay_per_use", "credits", "local"] | None = None
    # A server of the person's own on another computer, by its name; "" for one on this computer.
    server_name: str = Field(default="", max_length=128)
    # Claude (your Claude plan) only: what the person's Claude Code says.
    claude_plan: ClaudePlanStatus | None = None


class ProviderLiveSnapshot(WireModel):
    schema_version: Literal[1] = 1
    providers: list[ProviderLiveCard] = Field(max_length=512)


class ProviderCatalogRefresh(WireModel):
    running: bool
    started: bool
    provider_id: str = Field(default="", max_length=80)
    ok: bool | None = None
    model_count: int | None = Field(default=None, ge=0)
    message: str = Field(default="", max_length=256)


class ProviderRuntimeProbe(WireModel):
    provider_id: Literal["xai_oauth"]
    ok: bool
    detail: str = Field(max_length=256)


class CachedReasoning(WireModel):
    supported_efforts: list[Annotated[str, StringConstraints(max_length=80)]] = Field(
        max_length=32
    )
    default_effort: str | None = Field(default=None, max_length=80)
    default_enabled: bool | None = None
    can_disable: bool
    mandatory: bool
    supports_budget: bool
    budget_min: int | None = Field(default=None, ge=0)
    budget_max: int | None = Field(default=None, ge=0)
    thinking_mode: Literal["none", "toggle", "manual"]


class CachedModelRow(WireModel):
    provider_id: str = Field(min_length=1, max_length=160)
    model_id: str = Field(min_length=1, max_length=512)
    selection_ref: str = Field(min_length=1, max_length=647)
    display_name: str = Field(max_length=256)
    provider_display_name: str = Field(max_length=256)
    categories: list[Annotated[str, StringConstraints(max_length=80)]] = Field(
        max_length=32
    )
    input_modalities: list[Annotated[str, StringConstraints(max_length=80)]] = Field(
        max_length=32
    )
    output_modalities: list[Annotated[str, StringConstraints(max_length=80)]] = Field(
        max_length=32
    )
    tool_calling: bool | None = None
    reasoning: CachedReasoning | None = None
    context_window: int | None = Field(default=None, ge=1)
    installed: bool | None = None
    configured: bool
    runtime_ready: bool
    status_reason: str = Field(max_length=256)
    runtime_mode: str = Field(max_length=32)
    source: str = Field(max_length=80)
    runtime_state: Literal["unknown", "ready", "unavailable"] = "unknown"
    offered: bool = False
    favourite_rank: int | None = Field(default=None, ge=1, le=256)
    # It runs on this computer and has its own settings sheet (U1).
    local_settings: bool = False
    # A model of a server the person added, not ready yet: its own check hasn't run, runs now, or failed (U68).
    check: Literal["", "waiting", "running", "failed"] = ""


class ModelCheckRequest(WireModel):
    """Check one model of a server the person added."""

    model_ref: str = Field(min_length=1, max_length=647)


class ModelCheckState(WireModel):
    schema_version: Literal[1] = 1
    model_ref: str = Field(min_length=1, max_length=647)
    check: Literal["running"] = "running"


class CachedModelPage(WireModel):
    schema_version: Literal[1] = 1
    revision: str = Field(min_length=1, max_length=128)
    generated_at: float | None = None
    freshness: Literal["fresh", "stale", "unavailable"]
    items: list[CachedModelRow] = Field(max_length=100)
    total: int = Field(ge=0)
    next_cursor: str | None = Field(default=None, max_length=2048)


class ModelPickerOption(WireModel):
    selection_ref: str = Field(max_length=647)
    provider_id: str = Field(max_length=128)
    label: str = Field(max_length=256)
    source: str = Field(max_length=80)
    available: bool
    unavailable_reason: Literal["configuration_required", "metadata_missing", "unavailable"] | None = None
    context_window: int | None = Field(default=None, ge=1)
    reason: str = Field(default="", max_length=256)
    billing: Literal["subscription", "pay_per_use", "credits", "local"] | None = None
    execution_location: Literal["local", "remote", "cloud", "unknown"] = "unknown"
    favourite_rank: int | None = Field(default=None, ge=1, le=256)
    # It can't use tools, so it chats only (Chat only mode).
    chat_only: bool = False


class ModelPickerSurface(WireModel):
    current_ref: str = Field(max_length=647)
    enabled: bool | None = None
    warning: str = Field(default="", max_length=256)
    options: list[ModelPickerOption] = Field(max_length=4096)


class ModelContextState(WireModel):
    """The Cloud reading limit (U2): how much Row-Bot sends a cloud model at most; ``policy_kind`` is the main
    model's (a local one's window is in its own settings)."""

    policy_kind: Literal["local", "provider"]
    selected_cap: int | None = Field(default=None, ge=16384, le=10000000)
    native_max: int | None = Field(default=None, ge=1)
    effective_cap: int | None = Field(default=None, ge=1)
    warning: str = Field(default="", max_length=512)


class VideoWatchRouteOption(WireModel):
    """One "Watch videos with" choice: what it sends and its approximate price, or the key it still needs; *summary*
    is the Settings row's one short line, the hint the whole of it."""

    value: str = Field(max_length=32)
    label: str = Field(max_length=80)
    hint: str = Field(default="", max_length=256)
    summary: str = Field(default="", max_length=120)
    available: bool
    provider: str | None = Field(default=None, max_length=64)


class VideoWatchState(WireModel):
    """How watch_video watches (5.6 W4): ``frames`` or a native route; no options while none is offered."""

    route: str = Field(default="frames", max_length=32)
    options: list[VideoWatchRouteOption] = Field(default_factory=list, max_length=8)


class ModelsSettingsState(WireModel):
    schema_version: Literal[1] = 1
    brain: ModelPickerSurface
    # Answers when the main model can't (#140): off by default, ready agent models only.
    backup: ModelPickerSurface
    vision: ModelPickerSurface
    image: ModelPickerSurface
    video: ModelPickerSurface
    camera_index: int = Field(ge=0, le=64)
    video_watch: VideoWatchState = Field(default_factory=VideoWatchState)
    context: ModelContextState
    freshness: Literal["fresh", "stale", "unavailable"]
    generated_at: float | None = None
    refresh_running: bool


class ModelSurfaceMutation(WireModel):
    surface: Literal["vision", "image", "video", "backup"]
    action: Literal["default", "enabled", "camera", "watch_route"]
    selection_ref: str | None = Field(default=None, max_length=647)
    enabled: bool | None = None
    camera_index: int | None = Field(default=None, ge=0, le=64)
    route: str | None = Field(default=None, max_length=32)


class ModelContextMutation(WireModel):
    """The Cloud reading limit; None reads as much as each cloud model allows."""

    cap: int | None = Field(default=None, ge=16384, le=10000000)


class LocalModelContextChoice(WireModel):
    tokens: int = Field(ge=1024, le=4194304)
    # What the model and this context take loaded (file, cache, working memory) where Row-Bot runs the model
    # (Run on this computer); None elsewhere.
    memory_bytes: int | None = Field(default=None, ge=0)
    # A first reply on a long chat is slow at this size here (a Mac above 32K).
    slow: bool = False


class LocalModelContextSettings(WireModel):
    # False for a server the person runs: its window is the server's.
    editable: bool
    # The size the person chose; None is Automatic.
    chosen: int | None = Field(default=None, ge=1024, le=4194304)
    # What Automatic gives, with its cache where Row-Bot knows it.
    automatic: int | None = Field(default=None, ge=1, le=4194304)
    automatic_memory_bytes: int | None = Field(default=None, ge=0)
    memory_place: Literal["card", "memory"] | None = None
    # The card's memory, or the computer's where the model runs on the processor or a Mac.
    room_bytes: int | None = Field(default=None, ge=0)
    choices: list[LocalModelContextChoice] = Field(max_length=16)
    # What a chat with it reads now.
    current: int | None = Field(default=None, ge=1)
    # What a server the person runs loaded the model at (None when it didn't say).
    loaded: int | None = Field(default=None, ge=1)
    # Sizes LM Studio can be asked to load it at again.
    reload_choices: list[int] = Field(default_factory=list, max_length=16)


class LocalModelThinkingSettings(WireModel):
    # The model has a Thinking control on this engine.
    available: bool
    value: Literal["auto", "on", "off"]
    # What Automatic gives this model (Row-Bot's default for it); None where the model's template decides.
    automatic: bool | None = None


class LocalModelReplyLimitSettings(WireModel):
    # None is Automatic.
    value: int | None = Field(default=None, ge=1024, le=262144)
    # What Automatic gives (None: the server's own default).
    automatic: int | None = Field(default=None, ge=1)
    choices: list[int] = Field(max_length=16)


class LocalModelSamplingValues(WireModel):
    """Sampling values for a local model's replies; a value left out is the engine's own."""

    temperature: float | None = Field(default=None, ge=0, le=2)
    top_p: float | None = Field(default=None, ge=0, le=1)
    top_k: int | None = Field(default=None, ge=0, le=1000)
    min_p: float | None = Field(default=None, ge=0, le=1)
    presence_penalty: float | None = Field(default=None, ge=-2, le=2)


class LocalModelSamplingCard(WireModel):
    """The model card's values for the model's family, for a reply that thinks and one that doesn't."""

    thinking: LocalModelSamplingValues
    non_thinking: LocalModelSamplingValues


class LocalModelSamplingSettings(WireModel):
    # "auto": the model card's values (none for a family without a card); "engine": the engine's own; "custom".
    value: Literal["auto", "engine", "custom"]
    custom: LocalModelSamplingValues | None = None
    card: LocalModelSamplingCard | None = None
    # Whether a reply thinks unless a chat chooses, so which of the card's values it gets.
    thinks: bool
    # The values this server is sent (LM Studio has no min_p).
    fields: list[Literal["temperature", "top_p", "top_k", "min_p", "presence_penalty"]] = Field(max_length=5)


class LocalModelSettingsView(WireModel):
    """One local model's settings sheet (U1): its window, Thinking, reply limit and sampling."""

    schema_version: Literal[1] = 1
    model_ref: str = Field(min_length=1, max_length=647)
    name: str = Field(max_length=256)
    engine: Literal["ollama", "built_in", "server"]
    engine_name: str = Field(max_length=256)
    # Where it runs: "remote" is the person's server on another computer, called ``server_name``.
    execution_location: Literal["local", "remote", "cloud", "unknown"] = "unknown"
    server_name: str = Field(default="", max_length=128)
    profile: str = Field(max_length=64)
    context: LocalModelContextSettings
    thinking: LocalModelThinkingSettings
    reply_limit: LocalModelReplyLimitSettings
    sampling: LocalModelSamplingSettings
    # Whether it reads the pictures added to a chat: Row-Bot's own models (their vision projector, 5.4.1 V1);
    # None where Row-Bot doesn't know.
    sees_images: bool | None = None
    # Row-Bot's own server after a window change: from its next start, restarted now, or once it is idle.
    applied: Literal["next_start", "restarted", "when_idle"] | None = None
    # LM Studio's answer to a reload, in words.
    notice: str | None = Field(default=None, max_length=256)


class LocalModelSettingsMutation(WireModel):
    model_ref: str = Field(min_length=1, max_length=647)
    # None is Automatic.
    context: int | None = Field(default=None, ge=1024, le=4194304)
    thinking: Literal["auto", "on", "off"] = "auto"
    reply_limit: int | None = Field(default=None, ge=1024, le=262144)
    # Absent: the sampling saved stays.
    sampling: Literal["auto", "engine", "custom"] | None = None
    # The person's values with "custom".
    sampling_values: LocalModelSamplingValues | None = None


class LocalModelReloadRequest(WireModel):
    """Load a model in LM Studio again at another window (the person pressed it)."""

    model_ref: str = Field(min_length=1, max_length=647)
    context: int = Field(ge=16384, le=262144)


class ModelVisibilityMutation(WireModel):
    """Star or unstar one model (by its provider-qualified reference)."""

    action: Literal["favourite", "unfavourite"]
    model_ref: str = Field(min_length=1, max_length=647)


class ModelVisibilityState(WireModel):
    """Your models: the stars, in the order they were added."""

    schema_version: Literal[2] = 2
    favourites: list[str] = Field(max_length=256)


class AgentRuntimeSettingsState(WireModel):
    schema_version: Literal[1] = 1
    max_spawn_depth: int = Field(ge=1, le=1000000)
    max_concurrent_children: int = Field(ge=1, le=1000000)
    max_active_children_global: int = Field(ge=1, le=1000000)
    child_timeout_seconds: int = Field(ge=0, le=1000000)


class ModelCatalogProviderSummary(WireModel):
    provider_id: str = Field(max_length=160)
    display_name: str = Field(max_length=256)
    total: int = Field(ge=0)
    ready: int = Field(ge=0)
    pinned: int = Field(ge=0)


class ModelCatalogSummary(WireModel):
    schema_version: Literal[1] = 1
    revision: str = Field(max_length=128)
    surface: Literal["chat", "vision", "image", "video", "voice"]
    providers: list[ModelCatalogProviderSummary] = Field(max_length=256)


class ModelCameraList(WireModel):
    cameras: list[int] = Field(max_length=65)


class SteerPayload(WireModel):
    steering_id: UUID
    text: Annotated[str, StringConstraints(min_length=1, max_length=16000)]
    attachment_refs: list[Reference] = Field(default_factory=list, max_length=32)


class QueueItemCommand(WireModel):
    submission_id: UUID
    expected_queue_revision: Revision


class QueueDispatchPayload(QueueItemCommand):
    # What the person saw the message may write to now, when that changed since they wrote it (``QueueStopped.shown``).
    shown: str = Field(default="", max_length=64)


class QueueEditPayload(QueueItemCommand):
    text: str = Field(min_length=1, max_length=16000)


class ResumePayload(WireModel):
    model_selection: ModelSelection


class BindPayload(WireModel):
    kind: Literal["workspace", "artifact"]
    resource_id: OpaqueId
    role: Literal["context", "primary", "reference", "output"] = "context"
    expected_resource_revision: str | None = Field(default=None, max_length=128)


class UnbindPayload(WireModel):
    binding_id: OpaqueId


class ResourceDiscardPayload(WireModel):
    """Undo a design or code folder this conversation created."""

    binding_id: OpaqueId


class ResourceRenamePayload(WireModel):
    binding_id: OpaqueId
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)]


class ResourceForgetPayload(WireModel):
    """Remove a saved code folder from Open saved; ``restore`` puts it back.

    Only the list entry changes: files and conversations using it stay.
    """

    kind: Literal["workspace"]
    resource_id: OpaqueId
    expected_resource_revision: str = Field(min_length=1, max_length=128)
    restore: bool = False


class ResourceDeletePayload(WireModel):
    """Delete a bound design for good, as the person confirmed it.

    It leaves every conversation using it, then its pages, versions and files
    go; conversations keep their messages.
    """

    binding_id: OpaqueId
    expected_resource_revision: str = Field(min_length=1, max_length=128)


class AgentStopPayload(WireModel):
    run_id: OpaqueId


class AgentMessagePayload(WireModel):
    run_id: OpaqueId
    message_id: UUID
    text: Annotated[str, StringConstraints(min_length=1, max_length=16000)]


class AgentStartPayload(WireModel):
    """``/agent [profile] <task>`` from the composer."""

    text: Annotated[str, StringConstraints(min_length=1, max_length=16000)]


class ApprovalAnswer(WireModel):
    """The person's answer to one of Row-Bot's questions (N4): the options picked, by position, or their own words."""

    choices: list[Annotated[int, Field(ge=0, le=3)]] = Field(default_factory=list, max_length=4)
    other: str = Field(default="", max_length=500)


class XPostEdit(WireModel):
    """The person's edit of an X post on its card (G2): the new text, and the files kept by their SHA-256 start."""

    text: str = Field(max_length=25000)
    media: list[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{12}$")]] = Field(default_factory=list,
                                                                                       max_length=4)


class ApprovalPayload(WireModel):
    # "edit" changes an X post on its card (G2): never an approval, the post asks again as edited.
    decision: Literal["approve", "reject", "edit"]
    nonce: Annotated[str, StringConstraints(min_length=32, max_length=256)]
    # "turn" also approves later actions of the same kind until the turn ends (F21), "chat" until the
    # conversation ends ("Allow in this chat", 5.3.1 B2); only kinds the view marks repeatable take them,
    # others are approved once.
    scope: Literal["once", "turn", "chat"] = "once"
    # A question card (N4): "approve" answers it with these, one per question; "reject" skips it. An answer is the
    # person's input, never an approval of an action.
    answers: list[ApprovalAnswer] | None = Field(default=None, max_length=4)
    edit: XPostEdit | None = None
    # The most the conversation's turn may go on at, as a message's.
    level_limit: Literal["block", "approve", "auto", "full"] | None = None


class DeckSetupPayload(WireModel):
    template_id: OpaqueId = "blank_deck"
    aspect_ratio: str = Field(default="16:9", max_length=32)
    name: str = Field(default="", max_length=120)
    brief: str = Field(default="", max_length=16000)


ArtifactMode = Literal["deck", "document", "landing", "app_mockup", "storyboard"]


class ArtifactSetupPayload(WireModel):
    mode: ArtifactMode = "deck"
    template_id: str = Field(default="", max_length=128)
    aspect_ratio: str = Field(default="", max_length=32)
    name: str = Field(default="", max_length=120)
    brief: str = Field(default="", max_length=16000)


class EmptyWorkspaceSetupPayload(WireModel):
    folder_name: str = Field(min_length=1, max_length=120)


class CloneWorkspaceSetupPayload(WireModel):
    repo_url: str = Field(min_length=1, max_length=2048)


class ConversationLinkPayload(WireModel):
    link_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class MediaSavePayload(WireModel):
    media_ref: Reference


class ResourceSetupPayload(WireModel):
    kind: Literal["artifact", "workspace"]
    intent: Literal["create", "open", "add", "repair", "new_conversation"]
    resource_id: OpaqueId | None = None
    expected_resource_revision: str | None = Field(default=None, max_length=128)
    expected_origin_id: OpaqueId | None = None
    deck: DeckSetupPayload | None = None
    artifact: ArtifactSetupPayload | None = None
    empty_workspace: EmptyWorkspaceSetupPayload | None = None
    draft_workspace: bool | None = None
    # A new draft's name from the request ("Tiny date app"); the server makes
    # it a free folder name under Drafts.
    draft_name: str | None = Field(default=None, min_length=1, max_length=120)
    clone_workspace: CloneWorkspaceSetupPayload | None = None
    folder_grant: OpaqueId | None = None
    # A folder chosen in the workspace root's folder browser (F19), instead of the desktop
    # picker's grant: its names under the root joined with "/" ("" is the root itself, which
    # can be a parent to create or clone into but never the code folder itself).
    root_folder: str | None = Field(default=None, max_length=1024)
    # The person confirmed a clone's download (it reaches the network): needed under Ask.
    confirm_network: bool | None = None
    # Create a copy of this design (with its revision in expected_resource_revision).
    duplicate_of: OpaqueId | None = None

    @model_validator(mode="after")
    def typed_setup(self) -> ResourceSetupPayload:
        if self.duplicate_of is not None and (
            self.kind != "artifact" or self.intent != "create"
            or self.expected_resource_revision is None or self.resource_id is not None
            or self.folder_grant is not None
            or any(value is not None for value in (
                self.deck, self.artifact, self.empty_workspace, self.draft_workspace, self.clone_workspace
            ))
        ):
            raise ValueError("A duplicate names one design and its current revision.")
        if self.draft_name is not None and self.draft_workspace is not True:
            raise ValueError("Only a new draft workspace takes a draft name.")
        if self.root_folder is not None and (
            self.kind != "workspace" or self.intent != "create" or self.folder_grant is not None
            or self.resource_id is not None or self.draft_workspace is not None or self.duplicate_of is not None
        ):
            raise ValueError("A folder from the workspace root is chosen for a new code folder only.")
        if self.confirm_network is not None and self.clone_workspace is None:
            raise ValueError("Only a clone reaches the network.")
        if self.artifact is not None and (
            self.kind != "artifact"
            or self.intent != "create"
            or self.deck is not None
            or self.folder_grant is not None
            or self.resource_id is not None
            or self.empty_workspace is not None
            or self.draft_workspace is not None
            or self.clone_workspace is not None
        ):
            raise ValueError(
                "Artifact creation has one typed setup and no existing resource."
            )
        if self.empty_workspace is not None and (
            self.kind != "workspace"
            or self.intent != "create"
            or (self.folder_grant is None and self.root_folder is None)
            or self.resource_id is not None
            or self.deck is not None
            or self.artifact is not None
            or self.clone_workspace is not None
            or self.draft_workspace is not None
        ):
            raise ValueError(
                "Empty workspace creation requires an explicit parent grant and name."
            )
        if self.draft_workspace is not None and (
            self.draft_workspace is not True or self.kind != "workspace"
            or self.intent != "create" or self.folder_grant is not None
            or self.resource_id is not None
            or any(value is not None for value in (
                self.deck, self.artifact, self.empty_workspace, self.clone_workspace
            ))
        ):
            raise ValueError("A draft workspace uses the configured local Drafts folder.")
        if self.clone_workspace is not None and (
            self.kind != 'workspace' or self.intent != 'create'
            or (self.folder_grant is None and self.root_folder is None) or self.resource_id is not None
            or any(value is not None for value in (self.deck, self.artifact, self.empty_workspace))
        ):
            raise ValueError('Repository clone requires an explicit parent grant.')
        return self


class SetupContinuePayload(WireModel):
    setup_command_id: UUID
    expected_resource_revision: str | None = Field(
        default=None, min_length=1, max_length=128
    )
    expected_origin_id: OpaqueId | None = None
    folder_grant: OpaqueId | None = None
    # The same parent chosen again in the workspace root's folder browser (F19).
    root_folder: str | None = Field(default=None, max_length=1024)

    @model_validator(mode="after")
    def recovery_target(self) -> SetupContinuePayload:
        if self.folder_grant is not None and self.root_folder is not None:
            raise ValueError("A folder is chosen once: by the picker or in the workspace root.")
        if self.expected_resource_revision is None and self.folder_grant is None and self.root_folder is None:
            raise ValueError(
                "Continuation requires a resource revision or renewed folder grant."
            )
        return self


class ArtifactEditPayload(WireModel):
    target: WriteTarget
    operation: Literal[
        "project_properties", "page_properties", "text", "restore",
        "page_add", "page_delete", "canvas_size",
    ]
    page_id: OpaqueId | None = None
    name: str | None = Field(default=None, max_length=256)
    title: str | None = Field(default=None, max_length=256)
    notes: str | None = Field(default=None, max_length=32768)
    element_id: str | None = Field(default=None, min_length=1, max_length=256)
    text: str | None = Field(default=None, max_length=32768)
    # The text when the person began typing over it. While it still reads that, their edit is saved
    # even if something else in the design was changed meanwhile.
    expected_text: str | None = Field(default=None, max_length=32768)
    snapshot_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=40,
        pattern=r"^[0-9]{1,20}(\.[0-9]{1,12})?$",
    )
    # The Design panel's size menu (re-fits every page); anything else by asking.
    aspect_ratio: Literal["16:9", "4:3", "1:1", "A4", "9:16"] | None = None

    @model_validator(mode="after")
    def artifact_target(self) -> ArtifactEditPayload:
        if self.target.kind != "artifact":
            raise ValueError("Artifact edits require an artifact target.")
        return self


class TaskEditableFields(WireModel):
    name: str = Field(min_length=1, max_length=256)
    description: str = Field(max_length=4096)
    icon: str = Field(max_length=32)
    prompts: list[str] = Field(max_length=100)
    enabled: bool
    schedule: str | None = Field(max_length=256)
    at: str | None = Field(max_length=80)
    notify_only: bool
    notify_label: str = Field(max_length=4096)
    channels: list[OpaqueId] | None = Field(max_length=32)
    # The IANA zone the schedule keeps its times in; None means the computer's.
    timezone: str | None = Field(default=None, max_length=64)
    # Say to run: up to three phrases that, said alone in Talk, start it as Run now does.
    say_to_run: list[Annotated[str, StringConstraints(max_length=256)]] = Field(default_factory=list, max_length=3)
    # The project its runs land in (5.6 P7); "" for none.
    chat_project_id: str = Field(default="", max_length=128)

    @model_validator(mode="after")
    def prompt_budget(self) -> TaskEditableFields:
        if (
            any(not text.strip() or len(text) > 16384 for text in self.prompts)
            or sum(map(len, self.prompts)) > 65536
        ):
            raise ValueError("Task prompts exceed the editing budget.")
        return self


class TaskEditorSnapshot(WireModel):
    id: OpaqueId
    revision: str = Field(min_length=1, max_length=128)
    fields: TaskEditableFields
    agent_profile_id: str = Field(max_length=128)
    approval_mode: str = Field(max_length=64)
    conversation_id: OpaqueId | None
    legacy_delivery: bool
    # "failures": Row-Bot switched it off after failed runs in a row (D5).
    disabled_reason: Literal["", "failures"] = ""


class TaskSaveResult(WireModel):
    task: TaskEditorSnapshot
    created: bool
    replayed: bool


class TaskRunReview(WireModel):
    task_id: OpaqueId
    task_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    policy_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    agent_profile_id: str = Field(max_length=128)
    approval_mode: str = Field(max_length=64)
    notify_only: bool
    steps_total: int = Field(ge=0)
    conversation_id: OpaqueId | None


class TaskRunAction(WireModel):
    title: str = Field(min_length=1, max_length=256)
    result: str = Field(max_length=512)
    link: str | None = Field(default=None, max_length=2048)
    # A file of the run's conversation it made (a sandbox's made-up outbox, X5), opened in the app.
    file: str | None = Field(default=None, max_length=256)


class TaskRunSummary(WireModel):
    id: OpaqueId
    task_id: OpaqueId
    conversation_id: str = Field(max_length=128)
    status: str = Field(max_length=80)
    started_at: str = Field(max_length=80)
    finished_at: str | None = Field(max_length=80)
    steps_total: int = Field(ge=0)
    steps_done: int = Field(ge=0)
    # The code folder the run worked in, by id and by name as it was then.
    workspace_id: str | None = Field(default=None, max_length=128)
    workspace_name: str | None = Field(default=None, max_length=256)
    # The scheduled time it missed while Row-Bot was closed, when it ran once on start instead.
    late_for: str | None = Field(default=None, max_length=80)
    # A plain sentence about how it ended, e.g. "Not approved in time".
    notice: str | None = Field(default=None, max_length=512)
    # The one thing the person can do about it: choose another code folder (it was removed).
    fix: Literal["choose_folder"] | None = None
    # What it did outside Row-Bot, from its tools' results: posts, emails, drafts (F31).
    actions: list[TaskRunAction] = Field(default_factory=list, max_length=16)
    # The approval card a waiting run waits on; the person reviews and answers it there.
    approval_id: OpaqueId | None = None


class TaskRunPage(WireModel):
    task_id: OpaqueId
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    items: list[TaskRunSummary] = Field(max_length=100)
    next_cursor: str | None = Field(max_length=2048)
    total: int = Field(ge=0)


class TaskRunResult(WireModel):
    run: TaskRunSummary
    replayed: bool


class TaskStopResult(WireModel):
    run: TaskRunSummary
    stop_requested: bool
    quiesced: bool


class DesignBrand(WireModel):
    primary_color: str = Field(max_length=128)
    secondary_color: str = Field(max_length=128)
    accent_color: str = Field(max_length=128)
    bg_color: str = Field(max_length=128)
    text_color: str = Field(max_length=128)
    heading_font: str = Field(max_length=128)
    body_font: str = Field(max_length=128)
    logo_asset_id: str = Field(max_length=128)
    logo_mode: Literal["auto", "manual"]
    logo_scope: Literal["all", "first"]
    logo_position: Literal["top_left", "top_right", "bottom_left", "bottom_right"]
    logo_max_height: int = Field(ge=0, le=16384)
    logo_padding: int = Field(ge=0, le=16384)


class DesignElement(WireModel):
    id: str = Field(max_length=256)
    tag: str = Field(max_length=128)
    styles: dict[
        Annotated[str, StringConstraints(max_length=128)],
        Annotated[str, StringConstraints(max_length=256)],
    ] = Field(max_length=32)
    action: str = Field(max_length=256)
    kind: Literal["text", "image", "shape", "layout"]
    text: str = Field(max_length=120)
    alt: str = Field(max_length=512)
    asset_id: str = Field(max_length=128)


class DesignControlItem(WireModel):
    id: str = Field(max_length=256)
    label: str = Field(max_length=256)
    kind: str = Field(max_length=128)
    detail: str = Field(max_length=2048)
    available: bool


class DesignControlsState(WireModel):
    resource_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    mode: ArtifactMode
    page_id: OpaqueId
    brand: DesignBrand
    element: DesignElement | None
    section: Literal["elements", "assets", "fonts", "presets", "interactions", "blocks"]
    items: list[DesignControlItem] = Field(max_length=50)
    item_count: int = Field(ge=0)
    next_cursor: str | None = Field(max_length=2048)


class DesignReviewFinding(WireModel):
    id: str = Field(max_length=256)
    source: str = Field(max_length=128)
    category: str = Field(max_length=128)
    severity: str = Field(max_length=128)
    message: str = Field(max_length=2048)
    suggested_fix: str = Field(max_length=2048)
    page_id: OpaqueId
    auto_fixable: bool


class DesignReviewState(WireModel):
    resource_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    page_id: OpaqueId
    scope: Literal["page", "project"]
    heuristic: bool
    score: int = Field(ge=0, le=100)
    findings: list[DesignReviewFinding] = Field(max_length=50)
    finding_count: int = Field(ge=0)
    next_cursor: str | None = Field(max_length=2048)


class DesignPresentationPage(WireModel):
    id: OpaqueId
    title: str = Field(max_length=256)
    index: int = Field(ge=0)


class ArtifactDesignControlPayload(WireModel):
    target: WriteTarget
    operation: Literal[
        "brand",
        "preset",
        "style",
        "hotspot",
        "image",
        "review_fix",
        "review_fix_all",
        "asset_insert",
        "asset_remove",
        "asset_forget",
        "block_insert",
    ]
    parameters: dict[str, Any]
    page_id: OpaqueId | None = None
    element_id: OpaqueId | None = None


class ArtifactAssetUploadPayload(WireModel):
    target: WriteTarget
    upload_id: UUID
    filename: str = Field(min_length=1, max_length=240, pattern=r"^[^/\\:\x00\r\n]+$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=1, le=MAX_ATTACHMENT_BYTES)


class ArtifactDocumentImportPayload(WireModel):
    target: WriteTarget
    upload_id: UUID
    filename: str = Field(min_length=1, max_length=240, pattern=r"^[^/\\:\x00\r\n]+\.(?:[Pp][Pp][Tt][Xx]|[Dd][Oo][Cc][Xx])$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=1, le=MAX_ATTACHMENT_BYTES)
    replace: bool


class ArtifactDocumentImportPreviewRequest(WireModel):
    expected_revision: str = Field(min_length=1, max_length=128)
    upload_id: UUID
    filename: str = Field(min_length=1, max_length=240, pattern=r"^[^/\\:\x00\r\n]+\.(?:[Pp][Pp][Tt][Xx]|[Dd][Oo][Cc][Xx])$")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(ge=1, le=MAX_ATTACHMENT_BYTES)


class ArtifactDocumentImportPage(WireModel):
    title: str = Field(max_length=200)
    has_notes: bool


class ArtifactDocumentImportPreview(WireModel):
    resource_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    filename: str = Field(max_length=240)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    page_count: int = Field(ge=1, le=100)
    pages: list[ArtifactDocumentImportPage] = Field(max_length=100)
    replacing_page_count: int = Field(ge=0)


class ArtifactNotesGeneratePayload(WireModel):
    target: WriteTarget
    page_id: OpaqueId


class ArtifactPresetIntent(WireModel):
    target: WriteTarget
    action: Literal["save", "delete"]
    name: str | None = Field(default=None, min_length=1, max_length=256)
    preset_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class ArtifactPresetPayload(ArtifactPresetIntent):
    nonce: str = Field(min_length=1, max_length=128)


class ArtifactPresetReviewRequest(ArtifactPresetIntent):
    command_id: UUID


class ArtifactPresetReview(WireModel):
    nonce: str = Field(min_length=1, max_length=128)


class ArtifactReviewDraftRequest(WireModel):
    expected_revision: str = Field(min_length=1, max_length=128)
    page_id: OpaqueId
    finding_id: str = Field(min_length=1, max_length=256)


class ArtifactReviewDraft(WireModel):
    text: str = Field(max_length=8192)


class ArtifactDesignOutcome(WireModel):
    resource_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    operation: str = Field(max_length=64)
    status: Literal["saved", "unchanged", "partial"]
    code: str = Field(max_length=80)
    asset_id: OpaqueId | None = None
    preset_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class DesignPresentationState(WireModel):
    resource_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    page_id: OpaqueId
    title: str = Field(max_length=256)
    notes: str = Field(max_length=32768)
    page_index: int = Field(ge=0)
    page_count: int = Field(ge=0)
    pages: list[DesignPresentationPage] = Field(max_length=50)
    next_cursor: str | None = Field(max_length=2048)


class ArtifactBrandSuggestionRequest(WireModel):
    url: str = Field(min_length=1, max_length=2048)


class ArtifactBrandSuggestion(WireModel):
    """Colours and fonts a website uses; nothing is saved until the panel applies them."""
    found: bool
    site: str = Field(max_length=256)
    primary_color: str | None = Field(default=None, max_length=32)
    secondary_color: str | None = Field(default=None, max_length=32)
    accent_color: str | None = Field(default=None, max_length=32)
    heading_font: str | None = Field(default=None, max_length=128)
    body_font: str | None = Field(default=None, max_length=128)


class ArtifactExportRevealResult(WireModel):
    status: Literal["opened", "not_found", "unavailable"]


class ExportSaved(WireModel):
    """A conversation export written into the workspace's Exports folder (local owner)."""
    file_name: str = Field(min_length=1, max_length=256)
    folder: str = Field(min_length=1, max_length=512)


class SavePageSource(WireModel):
    kind: Literal["page"]
    page_id: str = Field(pattern=r"^page-[0-9a-f]{8}$")
    theme: PageTheme


class SaveDeliverySource(WireModel):
    kind: Literal["delivery"]
    delivery_id: str = Field(pattern=r"^send-[0-9a-f]{8}$")
    index: int = Field(ge=0, le=99)


class SaveDesignExportSource(WireModel):
    kind: Literal["design_export"]
    conversation_id: str = Field(min_length=1, max_length=128)
    binding_id: str = Field(min_length=1, max_length=128)
    export_id: str = Field(min_length=36, max_length=36)


class SaveWorkflowWebhookSource(WireModel):
    kind: Literal["workflow_webhook"]
    task_id: str = Field(min_length=1, max_length=128)
    revision: str = Field(min_length=1, max_length=128)


class SaveMemoryExportSource(WireModel):
    """Memories as a .zip of Markdown files with memories.json and a report (5.6 F3). The scope is Knowledge's:
    empty for every memory, "general" for memories of no project, or one project's id for only its memories."""
    kind: Literal["memory_export"]
    scope: str = Field(default="", pattern=r"^(|general|[A-Za-z0-9_-]{1,128})$")


class SaveContentSource(WireModel):
    """Something the chat shows that only the page holds: a code block's text or a chart's picture."""
    kind: Literal["content"]
    name: str = Field(min_length=1, max_length=120)
    content_base64: str = Field(min_length=1, max_length=12 * 1024 * 1024)


class SaveOfferRequest(WireModel):
    """Ask for one file to save, the one way every Download and Export button saves (5.3.3)."""
    source: Annotated[
        Union[SavePageSource, SaveDeliverySource, SaveDesignExportSource, SaveWorkflowWebhookSource,
              SaveMemoryExportSource, SaveContentSource],
        Field(discriminator="kind"),
    ]


class SaveOffer(WireModel):
    """A short-lived reference to save once: the Save dialog, a download, or Exports while reconnecting."""
    reference: str = Field(pattern=r"^save:[0-9a-f]{32}$")
    file_name: str = Field(min_length=1, max_length=120)


class ExportRevealRequest(WireModel):
    file_name: str = Field(min_length=1, max_length=256)


class ArtifactExport(WireModel):
    export_id: UUID
    resource_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    format: Literal["pdf", "html", "png", "pptx"]
    pptx_mode: Literal["screenshot", "structured"] | None
    page_count: int = Field(ge=1)
    filename: str = Field(min_length=1, max_length=240)
    media_type: str = Field(max_length=128)
    size_bytes: int = Field(ge=1, le=67108864)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["ready"]
    warnings: list[Literal["external_assets_unavailable"]] = Field(max_length=1)
    expires_at: float


class TaskCreatePayload(WireModel):
    fields: TaskEditableFields


class TaskSettingsFields(WireModel):
    trigger_type: Literal["none", "task_complete", "webhook"]
    trigger_task_id: str | None = Field(max_length=128)
    model_override: str | None = Field(max_length=1024)
    agent_profile_id: str = Field(min_length=1, max_length=128)
    approval_mode: ApprovalLevel
    # The workflow's own code folder: every step runs in it. None: the conversation's.
    workspace_id: str | None = Field(default=None, max_length=128)
    # A scheduled time while Row-Bot was closed: skip it, or run once when Row-Bot starts.
    missed_runs: Literal["skip", "run_once"] = "skip"
    # Apps and tools whose actions always wait for the person ("Always ask me").
    always_ask: list[Annotated[str, StringConstraints(min_length=1, max_length=512)]] = Field(
        default_factory=list, max_length=16
    )
    # When its results go to its channels: after every run, only when a run needs the person, or a daily digest.
    send_results: Literal["every_run", "needs_me", "digest"] = "every_run"


class TaskSettingsSnapshot(WireModel):
    task_id: OpaqueId
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    fields: TaskSettingsFields
    profile_revision: str | None = Field(pattern=r"^[a-f0-9]{64}$")
    effective_approval_mode: ApprovalLevel | None
    profile_available: bool
    webhook_configured: bool
    conversation_id: OpaqueId | None
    # The person turned Hands-off on once on this install: choosing it needs no dialog again.
    full_autonomy_confirmed: bool = False
    # The saved folder's name (kept when it is removed) and whether it is still a code folder.
    workspace_name: str | None = Field(default=None, max_length=256)
    workspace_available: bool = True


class TaskSettingsUpdatePayload(WireModel):
    task_id: OpaqueId
    task_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    profile_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    fields: TaskSettingsFields
    # The person turned Hands-off on in its one-time dialog (needed the first time on this install).
    confirm_full_autonomy: bool = False


class TaskWebhookRotatePayload(WireModel):
    task_id: OpaqueId
    task_revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class WorkspaceProcessInfo(WireModel):
    process_id: UUID
    command_id: UUID
    run_id: OpaqueId
    command: str = Field(max_length=4096)
    state: Literal[
        "starting", "running", "stopping", "exited", "failed", "cleanup_incomplete"
    ]
    exit_code: int | None
    quiesced: bool
    code: str = Field(default="", max_length=80)


class WorkspaceProcessSnapshot(WireModel):
    resource_id: OpaqueId
    conversation_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    binding_id: OpaqueId
    binding_revision: Revision
    processes: list[WorkspaceProcessInfo] = Field(max_length=32)
    schema_version: Literal[1] = 1


class WorkspaceProcessRecoveryPage(WireModel):
    items: list[WorkspaceProcessInfo] = Field(max_length=32)
    next_cursor: str | None = Field(max_length=64)


class WorkspaceProcessOutputEntry(WireModel):
    sequence: int = Field(ge=1)
    channel: Literal["stdout", "stderr"]
    text: str = Field(max_length=8192)


class WorkspaceProcessOutput(WireModel):
    process_id: UUID
    entries: list[WorkspaceProcessOutputEntry] = Field(max_length=1024)
    next_cursor: int = Field(ge=0)
    truncated: bool
    quiesced: bool
    schema_version: Literal[1] = 1


class WorkspaceProcessReviewRequest(WireModel):
    command_id: UUID
    command: str = Field(min_length=1, max_length=4096)


class WorkspaceProcessReview(WorkspaceProcessReviewRequest):
    resource_id: OpaqueId
    conversation_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    binding_id: OpaqueId
    binding_revision: Revision
    conversation_revision: Revision
    policy_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    policy_decision: Literal["allow", "ask", "block"]
    approval_required: bool
    action_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    nonce: str = Field(min_length=1, max_length=128)


class WorkspaceProcessStartPayload(WireModel):
    target: WriteTarget
    command: str = Field(min_length=1, max_length=4096)
    policy_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    action_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    nonce: str = Field(min_length=1, max_length=128)

    @model_validator(mode="after")
    def workspace_target(self) -> WorkspaceProcessStartPayload:
        if self.target.kind != "workspace":
            raise ValueError("Invalid workspace process target.")
        return self


class WorkspaceProcessCleanupPayload(WireModel):
    target: WriteTarget
    process_id: UUID

    @model_validator(mode="after")
    def workspace_target(self) -> WorkspaceProcessCleanupPayload:
        if self.target.kind != "workspace":
            raise ValueError("Invalid workspace process target.")
        return self


class WorkspaceImportSummary(WireModel):
    pending_change_id: OpaqueId
    revision: KnowledgeRevision
    # Any number: a command may write more files than one import takes, and the change must still be listed.
    file_count: int = Field(ge=0, le=9007199254740991)
    imported: bool
    created_at: str = Field(max_length=80)
    set_aside: bool = False


class WorkspaceImportPage(WireModel):
    items: list[WorkspaceImportSummary] = Field(max_length=100)
    snapshot_revision: KnowledgeRevision
    next_cursor: str | None = Field(max_length=2048)
    total: int = Field(ge=0, le=9007199254740991)


class WorkspaceImportPatch(WireModel):
    pending_change_id: OpaqueId
    revision: KnowledgeRevision
    text: str = Field(max_length=16384)
    next_offset: int | None = Field(ge=0, le=1048576)


class WorkspaceImportReviewRequest(WireModel):
    pending_change_id: OpaqueId


class WorkspaceImportDiscardRequest(WireModel):
    pending_change_id: OpaqueId
    expected_revision: str = Field(min_length=1, max_length=128)


class WorkspaceImportReviewState(WireModel):
    resource_id: OpaqueId
    conversation_id: OpaqueId
    resource_revision: str = Field(min_length=1, max_length=128)
    binding_id: OpaqueId
    binding_revision: Revision
    pending_change_id: OpaqueId
    pending_revision: KnowledgeRevision
    patch_digest: KnowledgeRevision
    host_revision: KnowledgeRevision
    git_policy_revision: KnowledgeRevision
    policy_revision: KnowledgeRevision
    policy_decision: Literal["allow", "ask", "block"]
    approval_required: bool
    files: list[Annotated[str, StringConstraints(min_length=1, max_length=4096)]] = (
        Field(max_length=100)
    )
    directories: list[
        Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    ] = Field(default_factory=list, max_length=100)
    action_digest: KnowledgeRevision


class WorkspaceImportReview(WorkspaceImportReviewState):
    nonce: str = Field(min_length=1, max_length=128)


class WorkspaceImportPayload(WireModel):
    review: WorkspaceImportReviewState
    nonce: str = Field(min_length=1, max_length=128)


class WorkspaceImportResult(WireModel):
    command_id: UUID
    resource_id: OpaqueId
    conversation_id: OpaqueId
    pending_change_id: OpaqueId
    status: Literal["imported", "partial", "conflict", "denied"]
    files_applied: list[str] = Field(max_length=100)
    change_set_id: OpaqueId | None
    ledger_saved: bool
    imported: bool
    code: str = Field(default="", max_length=128)


class WorkspaceUndoReviewRequest(WireModel):
    change_set_id: OpaqueId


class WorkspaceUndoReviewState(WireModel):
    resource_id: OpaqueId
    conversation_id: OpaqueId
    resource_revision: str = Field(min_length=1, max_length=128)
    binding_id: OpaqueId
    binding_revision: Revision
    change_set_id: OpaqueId
    change_set_revision: KnowledgeRevision
    host_revision: KnowledgeRevision
    policy_revision: KnowledgeRevision
    policy_decision: Literal["allow", "ask", "block"]
    approval_required: bool
    files: list[Annotated[str, StringConstraints(min_length=1, max_length=4096)]] = (
        Field(max_length=100)
    )
    directories_retained: list[
        Annotated[str, StringConstraints(min_length=1, max_length=4096)]
    ] = Field(max_length=100)
    action_digest: KnowledgeRevision


class WorkspaceUndoReview(WorkspaceUndoReviewState):
    nonce: str = Field(min_length=1, max_length=128)


class WorkspaceUndoPayload(WireModel):
    review: WorkspaceUndoReviewState
    nonce: str = Field(min_length=1, max_length=128)


class WorkspaceUndoResult(WireModel):
    command_id: UUID
    resource_id: OpaqueId
    conversation_id: OpaqueId
    change_set_id: OpaqueId
    status: Literal["undone", "partial", "conflict", "denied"]
    files_restored: list[str] = Field(max_length=100)
    ledger_saved: bool
    reverted: bool
    code: str = Field(default="", max_length=128)


class WorkspaceEditableFile(WireModel):
    review_token: str = Field(pattern=r"^([0-9a-f]{64})?$")
    resource_id: OpaqueId
    conversation_id: OpaqueId
    relative_path: str = Field(min_length=1, max_length=4096)
    resource_revision: str = Field(max_length=128)
    binding_id: OpaqueId
    binding_revision: Revision
    target: Literal["workspace", "sandbox_shadow"]
    status: Literal[
        "text", "missing", "binary", "too_large", "denied", "sandbox_unprepared"
    ]
    content: str = Field(default="", max_length=204800)
    digest: str = Field(default="", max_length=64)
    size_bytes: int = Field(default=0, ge=0)
    code: str = Field(default="", max_length=80)
    schema_version: Literal[1] = 1


class WorkspaceEditResult(WireModel):
    resource_id: OpaqueId
    conversation_id: OpaqueId
    relative_path: str = Field(min_length=1, max_length=4096)
    resource_revision: str = Field(max_length=128)
    binding_id: OpaqueId
    binding_revision: Revision
    target: Literal["workspace", "sandbox_shadow"]
    status: Literal[
        "saved", "unchanged", "pending_import", "conflict", "denied", "partial"
    ]
    digest: str = Field(default="", max_length=64)
    change_set_id: OpaqueId | None = None
    pending_change_id: OpaqueId | None = None
    file_saved: bool = False
    ledger_saved: bool = False
    code: str = Field(default="", max_length=80)
    schema_version: Literal[1] = 1


class WorkspaceEditPayload(WireModel):
    review_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    target: WriteTarget
    relative_path: str = Field(min_length=1, max_length=4096)
    content: str = Field(max_length=204800)
    file_digest: str = Field(pattern=r"^(missing|[a-f0-9]{64})$")

    @model_validator(mode="after")
    def workspace_target(self) -> WorkspaceEditPayload:
        if self.target.kind != "workspace":
            raise ValueError("Invalid workspace edit target.")
        return self


class ArtifactExportPayload(WireModel):
    target: WriteTarget
    format: Literal["pdf", "html", "png", "pptx"]
    pages: str = Field(default="all", min_length=1, max_length=256)
    pptx_mode: Literal["screenshot", "structured"] | None = None

    @model_validator(mode="after")
    def export_target(self) -> ArtifactExportPayload:
        if self.target.kind != "artifact" or (
            self.format != "pptx" and self.pptx_mode is not None
        ):
            raise ValueError("Invalid artifact export target or mode.")
        if self.format == "pptx" and self.pptx_mode is None:
            self.pptx_mode = "screenshot"
        return self


class ArtifactShareOptions(WireModel):
    action: Literal["publish", "unpublish", "channel", "x"]
    channel_name: str | None = Field(default=None, max_length=128)
    target: str | None = Field(default=None, max_length=1024)
    delivery: Literal["link", "slides", "pdf", "pptx", "html"] = "link"
    pages: str = Field(default="all", min_length=1, max_length=256)
    text: str = Field(default="", max_length=10000)
    pptx_mode: Literal["screenshot", "structured"] = "screenshot"
    remote: bool = False


class ArtifactShareChannel(WireModel):
    name: str = Field(min_length=1, max_length=128)
    label: str = Field(max_length=256)
    available: bool


class ArtifactShareXAccount(WireModel):
    id: str = Field(pattern=r"^[0-9]{1,20}$")
    username: str = Field(pattern=r"^[A-Za-z0-9_]{1,50}$")
    name: str = Field(default="", max_length=80)


class ArtifactShareChannels(WireModel):
    items: list[ArtifactShareChannel] = Field(max_length=50)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    next_cursor: str | None = Field(max_length=256)
    # The X accounts a post can go out as (N7); with several, the person picks one.
    x_accounts: list[ArtifactShareXAccount] = Field(default_factory=list, max_length=16)


class ArtifactShareReview(WireModel):
    review_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    resource_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    action: Literal["publish", "unpublish", "channel", "x"]
    channel_name: str | None = Field(max_length=128)
    recipient: str | None = Field(max_length=1024)
    delivery: Literal["link", "slides", "pdf", "pptx", "html"]
    pages: str = Field(max_length=256)
    page_count: int = Field(ge=0, le=200)
    remote: bool
    requires_pairing: bool
    nonce: str = Field(max_length=256)


class ArtifactShareOutcome(WireModel):
    status: Literal["published", "unpublished", "submitted", "partial", "uncertain", "denied"]
    code: str | None = Field(max_length=128)
    resource_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    url: str | None = Field(max_length=4096)
    link_kind: Literal["local", "remote_access"] | None
    submitted_count: int = Field(ge=0, le=200)
    total_count: int = Field(ge=0, le=200)


class ArtifactPublication(WireModel):
    """A design's published link, shown with Copy, QR and Unpublish."""
    resource_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    published: bool
    url: str | None = Field(max_length=4096)
    link_kind: Literal["local", "remote_access"] | None
    published_at: str | None = Field(max_length=64)


class ArtifactShareProgress(WireModel):
    stage: Literal[
        "publication_prepared",
        "publish_file_started",
        "publish_file_completed",
        "publish_metadata_completed",
        "tunnel_started",
        "tunnel_completed",
        "tunnel_unavailable",
        "send_started",
        "send_submitted",
        "send_not_started",
        "send_uncertain",
    ]
    index: int = Field(ge=0, le=200)
    count: int = Field(ge=0, le=200)


class ArtifactSharePayload(WireModel):
    target: WriteTarget
    options: ArtifactShareOptions
    review_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    nonce: str = Field(max_length=256)

    @model_validator(mode="after")
    def share_target(self) -> ArtifactSharePayload:
        if self.target.kind != "artifact":
            raise ValueError("Invalid artifact sharing target.")
        return self


class TaskUpdatePayload(TaskCreatePayload):
    task_id: OpaqueId
    task_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class TaskDeletePayload(WireModel):
    task_id: OpaqueId
    task_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class TaskDuplicatePayload(WireModel):
    task_id: OpaqueId
    task_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class TaskDeliveryUpdatePayload(WireModel):
    delivery_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    channels: list[OpaqueId] = Field(max_length=32)


class TaskRunPayload(WireModel):
    task_id: OpaqueId
    task_revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    policy_revision: str = Field(pattern=r"^[0-9a-f]{64}$")


class TaskStopPayload(WireModel):
    task_id: OpaqueId
    run_id: OpaqueId


class BuddyPreferences(WireModel):
    visible: bool
    collapsed: bool
    follow_windows: bool = True
    display_name: str = Field(min_length=1, max_length=128)
    personality: Literal[
        "warm_mystical",
        "calm_focus",
        "playful_helper",
        "quiet_guardian",
        "curious_scholar",
    ]
    personality_description: str = Field(max_length=200)
    bubble_verbosity: Literal["quiet", "normal", "chatty"]
    animation_intensity: Literal["quiet", "normal", "expressive"]
    pack_id: str = Field(min_length=1, max_length=128)


class BuddyPreferenceChanges(WireModel):
    visible: bool | None = None
    collapsed: bool | None = None
    display_name: str | None = Field(default=None, min_length=1, max_length=128)
    personality: (
        Literal[
            "warm_mystical",
            "calm_focus",
            "playful_helper",
            "quiet_guardian",
            "curious_scholar",
        ]
        | None
    ) = None
    personality_description: str | None = Field(default=None, max_length=200)
    bubble_verbosity: Literal["quiet", "normal", "chatty"] | None = None
    animation_intensity: Literal["quiet", "normal", "expressive"] | None = None
    pack_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def nonempty_values(self) -> BuddyPreferenceChanges:
        if not self.model_fields_set or any(
            getattr(self, name) is None for name in self.model_fields_set
        ):
            raise ValueError("Invalid Buddy preferences")
        return self


class BuddyStatus(WireModel):
    mood: str = Field(max_length=80)
    animation: str = Field(max_length=80)
    energy: int = Field(ge=0, le=100)
    focus: int = Field(ge=0, le=100)
    alert: int = Field(ge=0, le=100)
    event_id: int = Field(ge=0)
    label: str = Field(max_length=256)


class BuddySnapshot(WireModel):
    schema_version: Literal[1]
    revision: str = Field(max_length=128)
    preferences: BuddyPreferences
    status: BuddyStatus
    placement: Literal["docked"]
    native_placement_retained: bool
    conversation_id: OpaqueId | None = None
    activity: Literal[
        "idle",
        "thinking",
        "streaming",
        "tool",
        "approval",
        "stopping",
        "completed",
        "stopped",
        "error",
        "disconnected",
    ] = "idle"


class BuddyAsset(WireModel):
    id: str = Field(min_length=1, max_length=128)
    content_type: Literal["image/png", "image/webp", "application/json"]


class BuddyPack(WireModel):
    id: str = Field(min_length=1, max_length=128)
    name: str = Field(max_length=256)
    revision: str = Field(max_length=128)
    runtime: str = Field(max_length=80)
    available: bool
    generated: bool
    assets: list[BuddyAsset] = Field(max_length=16)
    animation_map: dict[str, str]


class BuddyPackPage(WireModel):
    revision: str = Field(max_length=128)
    total: int = Field(ge=0, le=8192)
    packs: list[BuddyPack] = Field(max_length=50)
    next_cursor: str | None = Field(max_length=2048)


class BuddyHatchRequest(WireModel):
    action: Literal["full", "motion", "still", "remove"]
    prompt: str = Field(min_length=1, max_length=4000)
    config_revision: str = Field(min_length=1, max_length=128)
    source_pack_id: str | None = Field(default=None, min_length=1, max_length=128)
    source_pack_revision: str | None = Field(default=None, min_length=1, max_length=128)
    source_command_id: UUID | None = None
    # The body family for a full Hatch; None (auto) picks it from the description.
    family: Literal["floater", "biped", "winged"] | None = None


class BuddyHatchReview(WireModel):
    review_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    action: Literal["full", "motion", "still", "remove"]
    config_revision: str = Field(max_length=128)
    image_model: str | None = Field(max_length=256)
    video_model: str | None = Field(max_length=256)
    provider_calls: int = Field(ge=0, le=16)
    nonce: str = Field(min_length=1, max_length=128)


class BuddyHatchResult(WireModel):
    schema_version: Literal[1]
    command_id: UUID
    job_id: str = Field(max_length=128)
    status: str = Field(max_length=64)
    stage: str = Field(max_length=80)
    pack_id: str | None = Field(max_length=128)
    selected: bool
    # Painted images: a full hatch makes living_hatch.FULL_STEPS (nine since the painted mouths).
    completed_clips: int = Field(ge=0, le=16)
    total_clips: int = Field(ge=0, le=16)
    code: str = Field(max_length=80)
    retained_copy: bool
    has_still: bool


class BuddyRemoval(WireModel):
    status: Literal["removed"]
    pack_id: str = Field(max_length=128)
    retained_copy: Literal[True]
    config_changed: bool


class BuddyReceipt(WireModel):
    command_id: UUID
    status: Literal["admitting", "accepted", "completed", "partial", "rejected"]
    code: str | None = Field(default=None, max_length=80)
    buddy_revision: str | None = Field(default=None, max_length=128)
    hatch: BuddyHatchResult | None = None
    removal: BuddyRemoval | None = None
    cancel_requested: bool | None = None


class BuddyUpdatePayload(WireModel):
    changes: BuddyPreferenceChanges
    config_revision: str = Field(min_length=1, max_length=128)


class BuddyHatchPayload(WireModel):
    request: BuddyHatchRequest
    review_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    nonce: str = Field(min_length=1, max_length=128)


class BuddyCancelPayload(WireModel):
    source_command_id: UUID
    job_id: str = Field(min_length=1, max_length=128)


class Command(WireModel):
    command_id: UUID
    client_session_id: UUID
    type: Literal[
        "conversation.create",
        "conversation.rename",
        "conversation.pin",
        "conversation.incognito",
        "conversation.delete",
        "conversation.restore",
        "conversation.fork",
        "conversation.submit",
        "conversation.stop",
        "conversation.steer",
        "conversation.resume",
        "conversation.bind",
        "conversation.unbind",
        "approval.resolve",
        "conversation.controls",
        "conversation.skills",
        "conversation.apps",
        "resource.setup",
        "resource.continue",
        "resource.discard",
        "resource.rename",
        "resource.forget",
        "resource.delete",
        "agent.stop",
        "agent.message",
        "agent.start",
        "agent.resume",
        "agent.dismiss",
        "media.save",
        "conversation.queue.edit",
        "conversation.queue.remove",
        "conversation.queue.dispatch",
        "conversation.link.start",
        "conversation.link.dismiss",
        "conversation.link.continue",
        "artifact.edit",
        "task.create",
        "task.update",
        "task.delete",
        "task.duplicate",
        "task.delivery.update",
        "task.settings.update",
        "task.webhook.rotate",
        "task.run",
        "task.stop",
        "artifact.export",
        "artifact.share",
        "workspace.edit",
        "workspace.import",
        "workspace.undo",
        "workspace.process.start",
        "workspace.process.stop",
        "workspace.process.recover",
        "provider.credential.save",
        "provider.credential.clear",
        "provider.credential.restore",
        "provider.custom_credential.save",
        "provider.custom_credential.clear",
        "provider.custom_credential.restore",
        "provider.default_model.save",
        "mcp.configuration.save",
        "mcp.runtime.control",
        "mcp.runtime.resolve",
        "mcp.runtime.install",
        "mcp.runtime.install.cancel",
        "document.batch.pause",
        "document.batch.resume",
        "document.batch.cancel",
        "document.job.cancel",
        "document.job.retry",
        "document.jobs.clear_finished",
        "document.upload",
        "document.keep",
        "document.batch.process",
        "wiki.configure",
        "wiki.publish",
        "wiki.rebuild",
        "wiki.import",
        "wiki.sync",
        "channel.control",
        "plugin.enable",
        "plugin.disable",
        "plugin.configure",
        "plugin.test",
        "skill.preference",
        "skill.create",
        "skill.import",
        "skill.edit",
        "skill.duplicate",
        "skill.delete",
        "skill.proposal.apply",
        "skill.proposal.reject",
        "skill.proposal.edit",
        "goal.control",
        "profile.mutate",
        "developer.repository.branch.create",
        "developer.repository.branch.switch",
        "developer.repository.commit",
        "developer.repository.push",
        "developer.repository.pull_request",
        "developer.repository.worktree.create",
        "developer.repository.worktree.preserve",
        "developer.repository.sandbox.configure",
        "developer.repository.sandbox.rebuild",
        "developer.repository.sandbox.cleanup",
        "mcp.facade.control",
        "knowledge.create",
        "knowledge.edit",
        "knowledge.archive",
        "knowledge.restore",
        "knowledge.resolve",
        "knowledge.make_general",
        "knowledge.relation.add",
        "knowledge.relation.remove",
        "knowledge.supersede",
        "provider.subscription.start",
        "provider.subscription.check",
        "provider.subscription.submit",
        "provider.subscription.cancel",
        "provider.subscription.disconnect",
        "provider.subscription.restore",
        "provider.subscription.acknowledge",
        "provider.subscription.import_token",
        "provider.subscription.client_id.save",
        "provider.subscription.client_id.reset",
        "provider.subscription.probe",
        "document.remove",
        "document.removal.retry",
        "buddy.update",
        "buddy.hatch",
        "buddy.remove",
        "buddy.cancel",
        "mcp.configuration.control",
        "provider.endpoint.create",
        "provider.endpoint.save",
        "provider.endpoint.delete",
        "provider.endpoint.probe",
        "provider.endpoint.refresh",
        "artifact.design.control",
        "artifact.asset.upload",
        "artifact.document.import",
        "artifact.notes.generate",
        "artifact.preset.mutate",
    ]
    expected_revision: Revision
    payload: dict

    @model_validator(mode="after")
    def typed_payload(self) -> Command:
        # JSON validation permits UUID wire strings while Python callers remain strict.
        import json

        payload_type = COMMAND_PAYLOADS[self.type]
        supplied = self.payload
        self.payload = payload_type.model_validate_json(
            json.dumps(supplied)
        ).model_dump(mode="json", exclude_unset=self.type == "mcp.configuration.save")
        if self.type == "conversation.submit" and "write_targets" not in supplied:
            self.payload.pop(
                "write_targets", None
            )  # Preserve existing durable v1 command verifiers.
        if self.type == "conversation.submit" and "page_id" not in supplied:
            self.payload.pop("page_id", None)
        if self.type == "conversation.controls" and "reasoning" not in supplied:
            self.payload.pop("reasoning", None)
        if (self.type in {"conversation.controls", "task.settings.update"}
                and "confirm_full_autonomy" not in supplied):
            self.payload.pop("confirm_full_autonomy", None)  # Existing durable verifiers stay as they were.
        if self.type == "resource.setup":
            for field in ("artifact", "empty_workspace", "draft_workspace", "draft_name", "clone_workspace",
                          "root_folder", "confirm_network"):
                if field not in supplied:
                    self.payload.pop(field, None)
        if self.type == "resource.continue":
            for field in ("folder_grant", "root_folder"):
                if field not in supplied:
                    self.payload.pop(field, None)
        return self

    @classmethod
    def model_json_schema(cls, **kwargs: Any) -> dict:
        return _variant_schema(cls, COMMAND_PAYLOADS, **kwargs)


COMMAND_PAYLOADS = {
    "buddy.update": BuddyUpdatePayload,
    "buddy.hatch": BuddyHatchPayload,
    "buddy.remove": BuddyHatchPayload,
    "buddy.cancel": BuddyCancelPayload,
    "conversation.create": CreatePayload,
    "conversation.rename": RenamePayload,
    "conversation.pin": PinPayload,
    "conversation.incognito": IncognitoPayload,
    "conversation.delete": DeletePayload,
    "conversation.restore": EmptyPayload,
    "conversation.fork": ForkPayload,
    "conversation.submit": SubmitPayload,
    "conversation.stop": StopPayload,
    "conversation.steer": SteerPayload,
    "conversation.resume": ResumePayload,
    "conversation.bind": BindPayload,
    "conversation.unbind": UnbindPayload,
    "approval.resolve": ApprovalPayload,
    "conversation.controls": ConversationControlsPayload,
    "conversation.skills": ConversationSkillPayload,
    "conversation.apps": ConversationAppPayload,
    "resource.setup": ResourceSetupPayload,
    "resource.continue": SetupContinuePayload,
    "resource.discard": ResourceDiscardPayload,
    "resource.rename": ResourceRenamePayload,
    "resource.forget": ResourceForgetPayload,
    "resource.delete": ResourceDeletePayload,
    "agent.stop": AgentStopPayload,
    "agent.message": AgentMessagePayload,
    "agent.start": AgentStartPayload,
    # The conversation's interrupted agent work: Resume runs it, Dismiss stops it.
    "agent.resume": EmptyPayload,
    "agent.dismiss": EmptyPayload,
    "conversation.link.start": ConversationLinkPayload,
    "conversation.link.dismiss": ConversationLinkPayload,
    "conversation.link.continue": EmptyPayload,
    "media.save": MediaSavePayload,
    "conversation.queue.edit": QueueEditPayload,
    "conversation.queue.remove": QueueItemCommand,
    "conversation.queue.dispatch": QueueDispatchPayload,
    "artifact.edit": ArtifactEditPayload,
    "artifact.export": ArtifactExportPayload,
    "artifact.share": ArtifactSharePayload,
    "task.create": TaskCreatePayload,
    "task.update": TaskUpdatePayload,
    "task.delete": TaskDeletePayload,
    "task.duplicate": TaskDuplicatePayload,
    "task.delivery.update": TaskDeliveryUpdatePayload,
    "task.settings.update": TaskSettingsUpdatePayload,
    "task.webhook.rotate": TaskWebhookRotatePayload,
    "task.run": TaskRunPayload,
    "task.stop": TaskStopPayload,
    "workspace.edit": WorkspaceEditPayload,
    "workspace.import": WorkspaceImportPayload,
    "workspace.undo": WorkspaceUndoPayload,
    "workspace.process.start": WorkspaceProcessStartPayload,
    "workspace.process.stop": WorkspaceProcessCleanupPayload,
    "workspace.process.recover": WorkspaceProcessCleanupPayload,
    "provider.credential.save": ProviderCredentialSavePayload,
    "provider.credential.clear": ProviderCredentialPayload,
    "provider.credential.restore": ProviderCredentialPayload,
    "provider.custom_credential.save": ProviderCredentialSavePayload,
    "provider.custom_credential.clear": ProviderCredentialPayload,
    "provider.custom_credential.restore": ProviderCredentialPayload,
    "provider.default_model.save": DefaultModelPayload,
    "mcp.configuration.save": McpConfigurationPayload,
    "mcp.configuration.control": McpPolicyPayload,
    "mcp.runtime.control": McpRuntimePayload,
    "mcp.runtime.resolve": RuntimeInstallationPayload,
    "mcp.runtime.install": RuntimeInstallationPayload,
    "mcp.runtime.install.cancel": RuntimeInstallationCancelPayload,
    "document.batch.pause": DocumentControlPayload,
    "document.batch.resume": DocumentControlPayload,
    "document.batch.cancel": DocumentControlPayload,
    "document.job.cancel": DocumentControlPayload,
    "document.job.retry": DocumentControlPayload,
    "document.jobs.clear_finished": DocumentClearPayload,
    "document.upload": DocumentUploadPayload,
    "document.keep": DocumentKeepPayload,
    "document.batch.process": DocumentProcessingPayload,
    "wiki.configure": WikiConfigurePayload,
    "wiki.publish": WikiPublishPayload,
    "wiki.rebuild": WikiRebuildPayload,
    "wiki.import": WikiImportPayload,
    "wiki.sync": WikiImportPayload,
    "channel.control": ChannelActionPayload,
    "plugin.enable": PluginTogglePayload,
    "plugin.disable": PluginTogglePayload,
    "plugin.configure": PluginConfigurePayload,
    "plugin.test": PluginTogglePayload,
    "skill.preference": SkillPreferencePayload,
    "skill.create": SkillCreatePayload,
    "skill.import": SkillImportPayload,
    "skill.edit": SkillEditPayload,
    "skill.duplicate": SkillDuplicatePayload,
    "skill.delete": SkillDeletePayload,
    "skill.proposal.apply": SkillProposalPayload,
    "skill.proposal.reject": SkillProposalPayload,
    "skill.proposal.edit": SkillProposalEditPayload,
    "goal.control": GoalCommandWirePayload,
    "profile.mutate": ProfileCommandWirePayload,
    "developer.repository.branch.create": DeveloperRepositoryBranchPayload,
    "developer.repository.branch.switch": DeveloperRepositoryBranchPayload,
    "developer.repository.commit": DeveloperRepositoryCommitPayload,
    "developer.repository.push": DeveloperRepositoryRevisionPayload,
    "developer.repository.pull_request": DeveloperRepositoryPullRequestPayload,
    "developer.repository.worktree.create": DeveloperRepositoryWorktreeCreatePayload,
    "developer.repository.worktree.preserve": DeveloperRepositoryWorktreePreservePayload,
    "developer.repository.sandbox.configure": DeveloperRepositorySandboxPayload,
    "developer.repository.sandbox.rebuild": DeveloperRepositoryRevisionPayload,
    "developer.repository.sandbox.cleanup": DeveloperRepositoryRevisionPayload,
    "mcp.facade.control": McpChatPayload,
    "knowledge.create": KnowledgeWritePayload,
    "knowledge.edit": KnowledgeWritePayload,
    "knowledge.archive": KnowledgeLifecyclePayload,
    "knowledge.restore": KnowledgeLifecyclePayload,
    "knowledge.resolve": KnowledgeLifecyclePayload,
    "knowledge.make_general": KnowledgeLifecyclePayload,
    "knowledge.relation.add": KnowledgeRelationAddPayload,
    "knowledge.relation.remove": KnowledgeRelationRemovePayload,
    "knowledge.supersede": KnowledgeSupersedePayload,
    "provider.subscription.start": SubscriptionActionPayload,
    "provider.subscription.check": SubscriptionActionPayload,
    "provider.subscription.submit": SubscriptionActionPayload,
    "provider.subscription.cancel": SubscriptionActionPayload,
    "provider.subscription.disconnect": SubscriptionActionPayload,
    "provider.subscription.restore": SubscriptionActionPayload,
    "provider.subscription.acknowledge": SubscriptionActionPayload,
    "provider.subscription.import_token": SubscriptionActionPayload,
    "provider.subscription.probe": SubscriptionProbePayload,
    "document.remove": DocumentRemovalPayload,
    "document.removal.retry": DocumentRemovalRetryPayload,
    "provider.subscription.client_id.save": SubscriptionOptionsPayload,
    "provider.subscription.client_id.reset": SubscriptionOptionsPayload,
    "provider.endpoint.save": ProviderConfigurationPayload,
    "provider.endpoint.create": ProviderConfigurationPayload,
    "provider.endpoint.delete": ProviderConfigurationPayload,
    "provider.endpoint.probe": ProviderConfigurationPayload,
    "provider.endpoint.refresh": ProviderConfigurationPayload,
    "artifact.design.control": ArtifactDesignControlPayload,
    "artifact.asset.upload": ArtifactAssetUploadPayload,
    "artifact.document.import": ArtifactDocumentImportPayload,
    "artifact.notes.generate": ArtifactNotesGeneratePayload,
    "artifact.preset.mutate": ArtifactPresetPayload,
}


class Handshake(WireModel):
    protocol_major: int = Field(default=1, ge=0, le=65535)
    minimum_minor: int = Field(default=0, ge=0, le=65535)
    maximum_minor: int = Field(default=0, ge=0, le=65535)
    client_build: Annotated[str, StringConstraints(max_length=128)] = "unknown"
    client_session_id: UUID | None = None
    client_group_id: UUID | None = None
    presentation_features: list[OpaqueId] = Field(default_factory=list, max_length=32)


class Problem(WireModel):
    type: str
    title: str
    status: int
    code: str
    request_id: UUID
    retryable: bool = False
    current_revision: str | None = Field(default=None, min_length=1, max_length=128)
    recovery: Literal[
        "reload_then_review", "authenticate", "retry", "update_client", "none"
    ] = "none"


class ResourceBinding(WireModel):
    binding_id: OpaqueId
    kind: Literal["workspace", "artifact", "browser_session", "task", "document"]
    resource_id: OpaqueId
    role: Literal["context", "primary", "reference", "output"]
    revision: Revision


class Outcome(WireModel):
    mutation_status: Literal["accepted", "committed", "rejected", "uncertain"]
    projection_status: Literal["pending", "finalizing", "ready", "degraded"]
    external_outcome: Literal[
        "not_applicable", "known_not_sent", "sent", "uncertain"
    ] = "not_applicable"


class GenerationState(WireModel):
    execution_id: OpaqueId
    conversation_id: OpaqueId
    generation_id: OpaqueId
    pass_id: OpaqueId
    segment_id: OpaqueId | None = None
    status: Literal[
        "running", "stopping", "stopped", "waiting_approval", "completed", "interrupted"
    ]
    revision: Revision
    cancel_requested: bool
    quiesced: bool
    cleanup_complete: bool
    external_outcome: Literal["known_not_sent", "sent", "uncertain", "not_applicable"]
    approval_id: OpaqueId | None
    can_stop: bool
    # An interrupted turn's reason, when it is known (the provider's words, secrets taken out).
    failure_reason: str = Field(default="", max_length=400)
    # Claude took the reply back under its usage rules: nothing to resume.
    withdrawn: bool = False


class TranscriptDelta(WireModel):
    pass_id: OpaqueId
    segment_id: OpaqueId
    row_id: OpaqueId
    render_revision: Revision
    public_text_delta: Annotated[str, StringConstraints(max_length=60000)]


class ApprovalFolderChoice(WireModel):
    """A registered code folder a folder card offers (never its path)."""

    resource_id: str = Field(min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=120)
    revision: str = Field(default="", max_length=128)


class ApprovalSetup(WireModel):
    """An approval that sets up something the work needs (a setup card).

    ``tool`` turns a tool on; ``folder`` and ``clone`` pause the turn while
    the person picks a code folder, or where to clone ``repo_url``, through
    Add resource's picker and setup path (B277).
    """

    kind: Literal["tool", "folder", "clone"]
    label: str = Field(min_length=1, max_length=120)
    repo_url: str = Field(default="", max_length=2048)
    folders: list[ApprovalFolderChoice] = Field(default_factory=list, max_length=8)


class SettingAction(WireModel):
    """An action Row-Bot would take (no 'before'): its card asks "{after}?" with this verb, and says these."""

    verb: str = Field(min_length=1, max_length=40)  # The button: "Run", "Restart".
    doing: str = Field(min_length=1, max_length=160)  # Once approved: "Running the Dream Cycle…".
    declined: str = Field(min_length=1, max_length=240)  # Once declined: "The Dream Cycle didn't run."


class SettingChange(WireModel):
    """A change to one of Row-Bot's settings, in words: the row's name, where it is, what it was and becomes."""

    label: str = Field(min_length=1, max_length=120)
    where: str = Field(default="", max_length=200)
    # The row in the app ("/settings/knowledge#dream-cycle"); "" when it has no row (a chat's own model).
    href: str = Field(default="", max_length=200, pattern=r"^(/settings/[A-Za-z0-9/?=&#._:-]{0,189})?$")
    before: str = Field(default="", max_length=1_000_100)
    after: str = Field(min_length=1, max_length=1_000_100)
    # Set for an action (run, open, restart), never guessed: its card reads as that action, not "Change …?".
    action: SettingAction | None = None


class ApprovalPrice(WireModel):
    """What a paid picture or video costs, roughly (D4): "About $0.40", or "Price unknown" when Row-Bot has no price."""

    status: Literal["known", "unknown"]
    # US dollars; a range when the price depends on a choice the provider makes (OpenAI's "auto" quality).
    low_usd: float | None = Field(default=None, ge=0, le=100_000)
    high_usd: float | None = Field(default=None, ge=0, le=100_000)
    # Where the price comes from, in words: "OpenAI's list price, checked 15 Nov 2026".
    basis: str = Field(default="", max_length=160)


class ApprovalPaymentItem(WireModel):
    """One thing a payment pays for, with its price in words."""

    name: str = Field(min_length=1, max_length=120)
    price: str = Field(min_length=1, max_length=64)


class ApprovalPayment(WireModel):
    """The payment card (PAY0): the total in words ("£60.00"), how Row-Bot pays once the person says yes, and a
    warning only when one applies (an earlier payment to the same payee may have gone through)."""

    total: str = Field(min_length=1, max_length=64)
    how: str = Field(default="", max_length=320)
    warning: str = Field(default="", max_length=320)
    items: list[ApprovalPaymentItem] = Field(default_factory=list, max_length=20)


class ApprovalQuestionOption(WireModel):
    """One option of a question card; the recommended one carries its own tag."""

    label: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=160)
    recommended: bool = False


class ApprovalQuestion(WireModel):
    """One of Row-Bot's questions (N4): a header chip, the question and 2 to 4 options; "Other" is always offered."""

    header: str = Field(min_length=1, max_length=12)
    question: str = Field(min_length=1, max_length=300)
    multi_select: bool = False
    options: list[ApprovalQuestionOption] = Field(min_length=2, max_length=4)


TraceRefusal = Literal["block", "policy", "denied", "changed", "nobody"]


class ToolActivity(WireModel):
    state: Literal["tool_call", "tool_done"]
    tool_name: str = Field(default="", max_length=128)
    # The first-party designer step behind "🎨 Designer" (designer_set_pages),
    # so the Design panel can say what a drafting turn is doing. Empty for
    # every other tool.
    runtime_tool: str = Field(default="", max_length=64, pattern=r"^(designer_[a-z_]{1,55})?$")
    tool_call_id: str = Field(default="", max_length=256)
    message_id: str = Field(default="", max_length=256)
    pass_id: OpaqueId | None = None
    segment_id: OpaqueId | None = None
    item_id: str = Field(default="", max_length=256)
    group_id: str = Field(default="", max_length=256)
    group_name: str = Field(default="", max_length=180)
    group_kind: Literal["generic", "browser", "computer"] = "generic"
    status: Literal[
        "pending", "succeeded", "failed", "blocked", "cancelled", "uncertain"
    ] = "pending"
    safe_input: str = Field(default="", max_length=1024)
    safe_summary: str = Field(default="", max_length=512)
    summary_truncated: bool = False
    content_ref: str = Field(default="", max_length=256)
    # Only for results shown as a card (a created design or code folder, a
    # connection the work needs), so the card appears while the turn runs.
    specialization: TraceSpecialization | None = None
    # The app the tool belongs to, shown with its logo; absent for Row-Bot's own tools.
    app: TraceAppRef | None = None
    # Who refused it, so nothing was done: the chat's Block, a policy, the person, a change after their yes, or a run
    # with nobody to ask. Absent for a call that ran.
    refused: TraceRefusal | None = None


class GenerationActivity(WireModel):
    state: Literal["thinking", "writing", "reading"]
    tool: str = Field(default="", max_length=120)
    bytes: int = Field(default=0, ge=0)
    # "reading": the section a full read of a document is on (H4).
    done: int = Field(default=0, ge=0)
    total: int = Field(default=0, ge=0)


class GenerationWait(WireModel):
    """Before a reply's first word: Row-Bot looks through the memories, or a local model is being checked, loading into
    memory, or reading the message (P1-6c, U128). ``model``: the look is over, and its server tells nothing more."""

    phase: Literal["memories", "checking", "loading", "reading", "model"]


class SandboxAsking(WireModel):
    name: str = Field(min_length=1, max_length=80)
    hint: str = Field(default="", max_length=160)
    # The tool one of its approvals asks for, which the card names in the same words as the sandbox's own card.
    action: str = Field(default="", max_length=180)


class SandboxKeepChange(WireModel):
    """One row of a keep card, in full: a field, or one step or line of one."""

    label: str = Field(min_length=1, max_length=60)
    before: str = Field(default="", max_length=16000)
    after: str = Field(default="", max_length=16000)


class SandboxKeep(WireModel):
    """Keeping one of a sandbox's workflows, skills or agents here (X2): what would change, field by field."""

    name: str = Field(min_length=1, max_length=80)
    kind: Literal["workflow", "skill", "agent"]
    item: str = Field(min_length=1, max_length=160)
    new: bool
    changes: list[SandboxKeepChange] = Field(max_length=200)
    # What isn't copied (its approval level there, what it can do there), and a change here since it was brought.
    notes: list[str] = Field(default_factory=list, max_length=8)


class RowBotSandboxDiagnostics(WireModel):
    """Copy diagnostics (X8): its logs and settings without a key, and what that is, for the toast."""
    text: str = Field(max_length=2_000_000)
    copied: list[str] = Field(max_length=4)


class RowBotSandboxItem(WireModel):
    """One workflow, skill, agent or MCP server a sandbox's pickers offer (X2): its ref and its name."""
    ref: str = Field(min_length=3, max_length=300)
    kind: Literal["workflow", "skill", "agent", "mcp"]
    name: str = Field(min_length=1, max_length=200)


class RowBotSandboxItems(WireModel):
    """What Bring in offers (this Row-Bot's own items) and what "Use in my Row-Bot" offers (the running sandbox's)."""
    here: list[RowBotSandboxItem] = Field(max_length=800)
    there: list[RowBotSandboxItem] = Field(max_length=800)


class RowBotSandboxBring(WireModel):
    refs: list[str] = Field(min_length=1, max_length=20)


class RowBotSandboxBrought(WireModel):
    """One line for each item: brought, or why not."""
    lines: list[str] = Field(max_length=20)


class RowBotSandboxKeepRequest(WireModel):
    ref: str = Field(min_length=3, max_length=300)
    # The card the person saw: "Use it" writes only that change.
    binding: str = Field(default="", pattern=r"^([0-9a-f]{64})?$")


class RowBotSandboxKeepView(WireModel):
    """What keeping it here would change (its card), with the binding Use it sends back; or, in words, why it can't
    be kept, or that it was kept."""
    keep: SandboxKeep | None = None
    binding: str = Field(default="", pattern=r"^([0-9a-f]{64})?$")
    said: str = Field(default="", max_length=600)


class ApprovalRequired(WireModel):
    status: Literal["waiting_approval"]
    approval_id: OpaqueId | None = None
    action_label: str = Field(default="Requested action", max_length=180)
    # The start of it: the card reads it in full, and every action it covers, with the approval.
    reason: str = Field(default="", max_length=1024)
    # Asked again because what it asks changed after the person answered.
    changed: bool = False
    # Its reason (or each action) is a file and its difference, line by line: shown as code.
    file_changes: bool = False
    risk_class: Literal["low", "medium", "high", "critical", "unknown"] = "unknown"
    scope: str = Field(default="", max_length=1024)
    safe_argument_summary: str = Field(default="", max_length=1024)
    requesting_trace_id: str = Field(default="", max_length=256)
    setup: ApprovalSetup | None = None
    # The app asking, shown with its logo and name.
    app: TraceAppRef | None = None
    # Under Auto: why the reviewer asked the person rather than approving.
    reviewer_reason: str = Field(default="", max_length=240)
    # The card's question in Row-Bot's own words, when the action has one ("Allow Row-Bot's browser to open
    # localhost:5173 in this chat?"); otherwise the card asks from the action's name.
    question: str = Field(default="", max_length=240)
    # A one-time download's card: its approve button reads this ("Download", "Install"), the other "Not now".
    approve_verb: Literal["", "Download", "Install"] = ""
    # Row-Bot's questions with options (N4): a question card, answered rather than approved.
    questions: list[ApprovalQuestion] = Field(default_factory=list, max_length=4)
    # A memory write in an incognito chat (N11): the exact text to save, Save or Don't save, the person's alone.
    memory_text: str = Field(default="", max_length=4096)
    # The folder a command runs in, by its name only, never its path (U7).
    folder: str = Field(default="", max_length=120)
    # A change to one of Row-Bot's settings: its card shows it in words, with its row.
    setting_change: SettingChange | None = None
    # A paid picture or video: what it costs, roughly (D4).
    price: ApprovalPrice | None = None
    # A payment (PAY0): its card shows the total first.
    payment: ApprovalPayment | None = None
    # What one of the person's sandboxes waits on (SB5): its name and the card's hint line.
    sandbox: SandboxAsking | None = None


class GenerationError(WireModel):
    # reply_withdrawn: Claude stopped the reply and took it back; nothing of it is shown again.
    code: Literal["generation_failed", "sign_in_required", "provider_unavailable", "reply_withdrawn"]
    # sign_in_required: whose sign-in to renew ("ChatGPT").
    provider: str = Field(default="", max_length=64)
    # provider_unavailable: the provider's own words on why and what to do ("Claude is limiting requests…");
    # generation_failed: why the turn failed, when it is known ("Out of credits — add credits…").
    message: str = Field(default="", max_length=400)


class TranscriptCheckpoint(WireModel):
    checkpoint_revision: Annotated[str, StringConstraints(max_length=128)]


class TranscriptSettled(WireModel):
    row_id: OpaqueId
    adoption: Literal["exact", "no_adoption"]


class ResourceChanged(WireModel):
    revision: Revision


class ProjectionReset(WireModel):
    reason: Literal["content_evicted"]


class AgentActivity(WireModel):
    run_id: OpaqueId
    status: Literal[
        "queued",
        "running",
        "waiting_approval",
        "waiting_user",
        "paused",
        "interrupted",
        "completed",
        "completed_delivery_failed",
        "failed",
        "stopped",
        "stopping",
        "blocked",
        "timed_out",
        "cancelled",
    ]
    revision: Revision


class QueueUpdated(WireModel):
    submission_ids: list[OpaqueId] = Field(max_length=256)
    revision: Revision


class SteeringActivity(WireModel):
    generation_id: OpaqueId
    steering_ids: list[OpaqueId] = Field(max_length=256)


class ParentSteeringItem(WireModel):
    id: OpaqueId
    event_id: OpaqueId
    text: str = Field(max_length=16000)
    state: Literal["queued", "consumed"]
    editable: Literal[False] = False


class ParentSteeringView(WireModel):
    conversation_id: OpaqueId
    generation_id: str = Field(max_length=128)
    orchestration_id: str = Field(max_length=128)
    items: list[ParentSteeringItem] = Field(max_length=256)
    next_cursor: str | None = None
    has_more: bool = False


class QueueChange(WireModel):
    folder: str = Field(max_length=256)
    part: Literal["folder", "leads_to", "repository", "runs", "network", "image", "environment", "trusted", "level"]
    # A folder's place comes shortened, never as its whole path.
    before: str = Field(max_length=512)
    now: str = Field(max_length=512)


class QueueStopped(WireModel):
    """Why a waiting message can't go as it was written: what it may write to changed (U113)."""

    reason: Literal["another", "deleted", "missing", "unknown", "untrusted", "changed"]
    kind: Literal["workspace", "artifact"]
    changes: list[QueueChange] = Field(default_factory=list, max_length=64)
    shown: str = Field(default="", max_length=64)


class ClientQueueItem(WireModel):
    id: OpaqueId
    submission_id: OpaqueId
    generation_id: OpaqueId
    text: str = Field(max_length=16000)
    revision: Revision
    state: Literal["queued", "dispatching", "consumed", "cancelled", "paused", "steered"]
    editable: bool
    removable: bool
    attachments: list[AttachmentView] = Field(default_factory=list, max_length=32)
    stopped: QueueStopped | None = None


class ClientQueueView(WireModel):
    conversation_id: OpaqueId
    generation_id: str = Field(max_length=128)
    items: list[ClientQueueItem] = Field(max_length=256)
    next_cursor: str | None = None
    has_more: bool = False


class QueueChanged(WireModel):
    generation_id: OpaqueId
    submission_ids: list[OpaqueId] = Field(max_length=256)


class MediaAvailable(WireModel):
    media_ref: Reference
    mime_type: Literal[
        "image/png",
        "image/jpeg",
        "image/gif",
        "video/mp4",
        "audio/mpeg",
        "audio/ogg",
        "audio/wav",
        "audio/flac",
        "audio/aac",
        "application/pdf",
        "text/markdown",
        "text/plain",
        "application/octet-stream",
    ]
    # The prompt a media tool made it from, on one line (5.3.3): it names the output in the chat's Outputs.
    prompt: str = Field(default="", max_length=1000)
    # What it is to the person (finals first): a final (presented, or AI-made), a draft to look at, or a
    # working file made on the way, which the chat folds away; "" for one from before roles.
    role: Literal["", "final", "draft", "working"] = ""
    # A presented final's name in the chat's files.
    name: str = Field(default="", max_length=240)
    # A picture's or video's size as shown, in pixels; left out when it isn't known.
    width: int | None = Field(default=None, ge=1, le=MAX_MEDIA_PIXELS)
    height: int | None = Field(default=None, ge=1, le=MAX_MEDIA_PIXELS)
    tool_call_id: str = Field(default="", max_length=256)
    message_id: str = Field(default="", max_length=256)


class MediaError(WireModel):
    code: Literal["payload_too_large", "media_unavailable"]
    tool_call_id: str = Field(default="", max_length=256)
    message_id: str = Field(default="", max_length=256)


class ConversationTokenUsage(WireModel):
    """Tokens this conversation's model calls used, from the local ledger."""

    calls: int = Field(ge=0, le=9007199254740991)
    # Every prompt token, including those read from or written to a cache.
    input_tokens: int = Field(ge=0, le=9007199254740991)
    output_tokens: int = Field(ge=0, le=9007199254740991)
    # Share of input read from a prompt cache, where the provider reports it.
    cache_read_percent: int | None = Field(default=None, ge=0, le=100)
    # Only a cost the provider itself returned (OpenRouter); no price table.
    cost_usd: float | None = Field(default=None, ge=0)
    # Share of the newest turn request's input read from a prompt cache, where the provider reports it.
    last_cache_read_percent: int | None = Field(default=None, ge=0, le=100)


class ContextBreakdown(WireModel):
    """What fills the context after the last reply, in estimated tokens: counts only, no names."""

    instructions: int = Field(ge=0, le=2147483647)
    tools: int = Field(ge=0, le=2147483647)
    skills: int = Field(ge=0, le=2147483647)
    memory: int = Field(ge=0, le=2147483647)
    conversation: int = Field(ge=0, le=2147483647)
    tool_count: int = Field(ge=0, le=2147483647)
    project: int = Field(default=0, ge=0, le=2147483647)


class ContextUpdated(WireModel):
    conversation_id: OpaqueId
    state: Literal["unknown", "saved", "live", "stale"]
    freshness: Literal["unknown", "current", "stale"]
    status: Literal["ready", "compacting", "failed", "unavailable"]
    estimated_input_tokens: int | None = Field(default=None, ge=0, le=2147483647)
    usable_input_tokens: int | None = Field(default=None, ge=0, le=2147483647)
    compact_at_tokens: int | None = Field(default=None, ge=0, le=2147483647)
    native_window_tokens: int | None = Field(default=None, ge=0, le=2147483647)
    effective_limit_tokens: int | None = Field(default=None, ge=0, le=2147483647)
    last_confirmed_input_tokens: int | None = Field(default=None, ge=0, le=2147483647)
    model_ref: str | None = Field(default=None, max_length=256)
    scope: Literal["agent", "chat_only", "unknown"] = "unknown"
    capacity_state: str = Field(default="unavailable", max_length=64)
    conversation_usage: ConversationTokenUsage | None = None
    # Only on a settled measurement; a live per-call event carries none.
    breakdown: ContextBreakdown | None = None
    # A summary of older messages is prepared ahead, so reaching the compaction point won't pause (B6).
    summary_ready: bool = False


EVENT_PAYLOADS = {
    "generation.state": GenerationState,
    "transcript.delta": TranscriptDelta,
    "tool.activity": ToolActivity,
    "generation.activity": GenerationActivity,
    "approval.required": ApprovalRequired,
    "generation.error": GenerationError,
    "transcript.checkpoint": TranscriptCheckpoint,
    "transcript.settled": TranscriptSettled,
    "resource.changed": ResourceChanged,
    "agent.activity": AgentActivity,
    "queue.updated": QueueUpdated,
    "media.available": MediaAvailable,
    "context.updated": ContextUpdated,
}
EVENT_PAYLOADS["projection.reset"] = ProjectionReset
EVENT_PAYLOADS["media.error"] = MediaError
EVENT_PAYLOADS["steering.queued"] = SteeringActivity
EVENT_PAYLOADS["steering.consumed"] = SteeringActivity
EVENT_PAYLOADS["queue.changed"] = QueueChanged
EVENT_PAYLOADS["generation.wait"] = GenerationWait


class Event(WireModel):
    protocol_version: Literal["1.0"] = "1.0"
    event_id: OpaqueId
    topic: Annotated[str, StringConstraints(min_length=1, max_length=160)]
    server_epoch: OpaqueId
    conversation_id: OpaqueId
    projection_revision: Revision
    source: Literal["runtime", "checkpoint", "approval", "resource"] = "runtime"
    source_stream_id: OpaqueId
    source_epoch: OpaqueId
    source_sequence_start: Revision
    source_sequence_end: Revision
    type: Literal[
        "generation.state",
        "transcript.delta",
        "tool.activity",
        "generation.activity",
        "approval.required",
        "generation.error",
        "transcript.checkpoint",
        "transcript.settled",
        "resource.changed",
        "agent.activity",
        "queue.updated",
        "media.available",
        "context.updated",
        "projection.reset",
        "media.error",
        "steering.queued",
        "steering.consumed",
        "queue.changed",
        "generation.wait",
    ]
    payload: dict

    @model_validator(mode="after")
    def typed_payload(self) -> Event:
        if int(self.source_sequence_start) > int(self.source_sequence_end):
            raise ValueError("Invalid source sequence range")
        self.payload = (
            EVENT_PAYLOADS[self.type]
            .model_validate(self.payload)
            .model_dump(mode="json", exclude_unset=True)
        )
        return self

    @classmethod
    def model_json_schema(cls, **kwargs: Any) -> dict:
        return _variant_schema(cls, EVENT_PAYLOADS, **kwargs)


def _variant_schema(base: type[BaseModel], payloads: dict, **kwargs) -> dict:
    """Expand the same executable payload registry to a closed tagged wire union."""
    return TypeAdapter(_variant_type(base, payloads)).json_schema(**kwargs)


def _variant_type(base: type[BaseModel], payloads: dict) -> Any:
    variants = []
    for tag, payload in payloads.items():
        name = (
            "".join(word.title() for word in tag.replace(".", "_").split("_"))
            + base.__name__
        )
        fields = {
            key: (
                field.rebuild_annotation(),
                field.default if not field.is_required() else ...,
            )
            for key, field in base.model_fields.items()
            if key not in {"type", "payload"}
        }
        fields["type"] = (Literal[tag], ...)
        fields["payload"] = (payload, ...)
        variants.append(create_model(name, __base__=WireModel, **fields))
    return Annotated[Union[tuple(variants)], Field(discriminator="type")]


class Acknowledgement(WireModel):
    cursor: Annotated[str, StringConstraints(min_length=1, max_length=2048)]


class PreviewContract(WireModel):
    """Phase 3 boundary only; this does not enable generated preview execution."""

    artifact_ref: OpaqueId
    revision: Revision
    sandbox: Literal["allow-scripts"] = "allow-scripts"
    owner_origin_access: Literal[False] = False
    message_limit_bytes: Literal[16384] = 16384
    allowed_messages: tuple[Literal["selection.proposed", "edit.proposed"], ...] = (
        "selection.proposed",
        "edit.proposed",
    )


class CommandReceipt(WireModel):
    configuration_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    artifact_design: ArtifactDesignOutcome | None = None
    credential: ProviderCredentialState | None = None
    selection: DefaultModelSnapshot | None = None
    mcp_configuration: McpConfigurationOutcome | None = None
    mcp_runtime: McpRuntimeOutcome | None = None
    native_mcp: McpChatOutcome | None = None
    removal: DocumentRemovalOutcome | None = None
    accounts: SubscriptionAccountsSnapshot | None = None
    options: SubscriptionOptionsSnapshot | None = None
    result: SubscriptionProbeResult | None = None
    flow: SubscriptionFlowSnapshot | None = None
    share_outcome: ArtifactShareOutcome | None = None
    share_progress: ArtifactShareProgress | None = None
    command_id: UUID
    workspace_edit: WorkspaceEditResult | None = None
    workspace_process: WorkspaceProcessInfo | None = None
    workspace_process_id: UUID | None = None
    workspace_process_run_id: OpaqueId | None = None
    workspace_process_phase: Literal["start_reserved", "cleanup_requested"] | None = (
        None
    )
    binding_revision: Revision | None = None
    export_id: UUID | None = None
    task_id: OpaqueId | None = None
    task_saved: bool = False
    task_created: bool = False
    task_deleted: bool = False
    task_run_id: OpaqueId | None = None
    task_run_reserved: bool = False
    task_stop_requested: bool = False
    task_run_quiesced: bool = False
    task_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    status: Literal[
        "accepted",
        "completed",
        "cancel_requested",
        "DeleteCompleted",
        "DeleteBlocked",
        "DeleteNotFound",
        "AlreadyDeleting",
        "DeleteRejected",
        "admitting",
        "rejected",
        "partial",
    ]
    deletion_warnings: list[str] = Field(default_factory=list, max_length=16)
    retained_developer_work: bool = False
    conversation_id: OpaqueId | None = None
    generation_id: OpaqueId | None = None
    execution_id: OpaqueId | None = None
    pass_id: OpaqueId | None = None
    submission_id: OpaqueId | None = None
    admission_sequence: Revision | None = None
    revision: Revision | None = None
    approval_id: OpaqueId | None = None
    attachment_ref: Reference | None = None
    # media.save: where the file was saved, inside the workspace ("Saved outputs/Birthday montage.mp4").
    saved_name: str | None = Field(default=None, max_length=300)
    # conversation.link.start (5.3.1 C): the conversation the person started from a proposal.
    linked_conversation_id: OpaqueId | None = None
    # conversation.fork (B5): the new conversation, and for "edit" the edited message's files, copied into it.
    forked_conversation_id: OpaqueId | None = None
    draft_attachments: list[AttachmentView] = Field(default_factory=list, max_length=32)
    binding_id: OpaqueId | None = None
    code: str | None = Field(default=None, max_length=80)
    current_revision: str | None = Field(default=None, min_length=1, max_length=128)
    resource_id: OpaqueId | None = None
    resource_kind: Literal["artifact", "workspace"] | None = None
    resource_revision: str | None = Field(default=None, max_length=128)
    confirmed_stages: list[
        Literal["created", "cloned", "conversation", "associated", "bound"]
    ] = Field(default_factory=list, max_length=5)
    setup_command_id: UUID | None = None
    setup_intent: (
        Literal["create", "open", "add", "repair", "new_conversation"] | None
    ) = None
    association_required: bool = False
    folder_reselection_required: bool = False


class AttachmentView(WireModel):
    attachment_ref: Reference
    name: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    mime_type: Literal[
        "image/png",
        "image/jpeg",
        "image/gif",
        "video/mp4",
        "audio/mpeg",
        "audio/ogg",
        "audio/wav",
        "audio/flac",
        "audio/aac",
        "application/pdf",
        "text/markdown",
        "text/plain",
        "application/octet-stream",
    ]
    size_bytes: int = Field(ge=1, le=MAX_ATTACHMENT_BYTES)
    revision: Revision


class AttachmentFitRequest(WireModel):
    """The draft's files, and the model the chat would send them to (H1)."""

    attachment_refs: list[Reference] = Field(max_length=32)
    model_ref: str = Field(default="", max_length=256)


class AttachmentCut(WireModel):
    """A draft file the model would see only part of: the last page, line, paragraph or section it sees."""

    attachment_ref: Reference
    unit: Literal["page", "line", "paragraph", "section"]
    shown: int = Field(ge=0, le=100_000_000)
    total: int = Field(ge=1, le=100_000_000)
    # Only the start of the first one fits.
    partial: bool


class AttachmentFitView(WireModel):
    conversation_id: OpaqueId
    model_ref: str = Field(max_length=256)
    # Only the files that are cut; one that isn't here is seen whole.
    cuts: list[AttachmentCut] = Field(max_length=32)


class SessionProof(WireModel):
    client_session_id: UUID
    csrf_token: Annotated[str, StringConstraints(min_length=32, max_length=256)]


Cursor = Annotated[str, StringConstraints(max_length=2048)]


class ForkOrigin(WireModel):
    id: OpaqueId
    title: str = Field(max_length=256)


class ConversationKeepGoing(WireModel):
    """A conversation's Keep going run that hasn't ended, as lists and the project board show it (5.6 K4)."""

    status: GoalStatus
    # Resting on a wait it set: no model runs until the wait wakes the chat (5.6 K2).
    resting: bool = False
    started_at: str = Field(default="", max_length=64)
    tokens_used: int = Field(default=0, ge=0)


class ConversationView(WireModel):
    id: OpaqueId
    revision: Revision
    title: str = Field(max_length=256)
    pinned: bool
    # Incognito (N11): nothing in it is read for memory, and memory is saved only when the person says so.
    incognito: bool = False
    updated_at: str = Field(default="", max_length=80)
    parent_conversation_id: OpaqueId | None = None
    # A conversation another one started (5.3.1 C): that conversation's id.
    started_from: OpaqueId | None = None
    # A fork (B5): the conversation it was copied from, while that one still exists.
    forked_from: ForkOrigin | None = None
    # The project it is in (5.6).
    project_id: OpaqueId | None = None
    activity_state: Literal["active", "attention", "terminal"] | None = None
    activity_phase: str = Field(default="", max_length=64)
    category: Literal["chat", "designer", "code", "workflow"] = "chat"
    generation_state: list[GenerationState] = Field(default_factory=list, max_length=32)
    resource_bindings: list[ResourceBinding] = Field(
        default_factory=list, max_length=200
    )
    keep_going: ConversationKeepGoing | None = None
    # How its last turn ended, when it was stopped or didn't finish.
    last_turn: Literal["stopped", "failed"] | None = None
    # Its turn waits for its code folder, where another chat or a helper works now.
    folder_wait: bool = False
    # A chat without a message yet holds one that isn't sent.
    unsent: bool = False


class ConversationPage(WireModel):
    items: list[ConversationView] = Field(max_length=200)
    has_more: bool
    next_cursor: Cursor | None = None


class TextBlock(WireModel):
    type: Literal["text"]
    text: str = Field(max_length=2097152)


class MarkdownBlock(WireModel):
    id: OpaqueId
    type: Literal["markdown"]
    text: str = Field(max_length=2097152)


class MermaidBlock(WireModel):
    id: OpaqueId
    type: Literal["mermaid"]
    source: str = Field(max_length=65536)
    text: str = Field(max_length=65600)


class AnswerAction(WireModel):
    """A reply button (F3): tapping it sends ``reply`` as the person's own message, nothing else."""
    label: str = Field(min_length=1, max_length=40)
    reply: str = Field(min_length=1, max_length=500)


class ChartBlock(WireModel):
    id: OpaqueId
    type: Literal["chart"]
    figure_json: str = Field(max_length=131072)
    text: str = Field(max_length=4096)
    actions: list[AnswerAction] = Field(default_factory=list, max_length=4)


class TableColumn(WireModel):
    key: str = Field(min_length=1, max_length=64)
    label: str = Field(min_length=1, max_length=200)
    type: Literal["text", "number", "currency", "percent", "date"]


class TableBlock(WireModel):
    """A rowbot-table component: plain-text cells in column order, sorted in the client."""
    id: OpaqueId
    type: Literal["table"]
    title: str = Field(max_length=200)
    columns: list[TableColumn] = Field(min_length=1, max_length=12)
    rows: list[list[Annotated[str, StringConstraints(max_length=200)]]] = Field(min_length=1, max_length=200)
    note: str = Field(max_length=500)
    actions: list[AnswerAction] = Field(max_length=4)
    text: str = Field(max_length=262144)


class ChecklistItemView(WireModel):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,96}$")
    text: str = Field(min_length=1, max_length=200)
    done: bool


class ChecklistBlock(WireModel):
    id: OpaqueId
    type: Literal["checklist"]
    title: str = Field(max_length=200)
    items: list[ChecklistItemView] = Field(min_length=1, max_length=50)
    actions: list[AnswerAction] = Field(max_length=4)
    text: str = Field(max_length=16384)


class FigureView(WireModel):
    label: str = Field(min_length=1, max_length=60)
    value: float | Annotated[str, StringConstraints(min_length=1, max_length=40)]
    unit: str = Field(max_length=12)
    delta: str = Field(max_length=60)
    tone: Literal["good", "bad", "neutral"]


class FiguresBlock(WireModel):
    id: OpaqueId
    type: Literal["figures"]
    title: str = Field(max_length=200)
    items: list[FigureView] = Field(min_length=1, max_length=6)
    actions: list[AnswerAction] = Field(max_length=4)
    text: str = Field(max_length=4096)


class ProgressItemView(WireModel):
    label: str = Field(min_length=1, max_length=100)
    value: float = Field(ge=0)
    target: float = Field(gt=0)
    unit: str = Field(max_length=12)


class ProgressBlock(WireModel):
    id: OpaqueId
    type: Literal["progress"]
    title: str = Field(max_length=200)
    items: list[ProgressItemView] = Field(min_length=1, max_length=10)
    actions: list[AnswerAction] = Field(max_length=4)
    text: str = Field(max_length=8192)


class VisualBlock(WireModel):
    """A rowbot-visual (F3): HTML/SVG the client draws only in a sandboxed frame with no network."""
    id: OpaqueId
    type: Literal["visual"]
    title: str = Field(max_length=120)
    source: str = Field(min_length=1, max_length=204800)
    text: str = Field(max_length=200)


class VisualFrameRequest(WireModel):
    """A visual's HTML/SVG and the theme shown, for one sandboxed frame."""
    html: str = Field(min_length=1, max_length=204800)
    theme: PageTheme


class VisualFrame(WireModel):
    """The visual's frame address, served once to a frame with ``sandbox="allow-scripts"``, no network."""
    frame_url: Annotated[str, StringConstraints(pattern=r"^/page-frames/[0-9a-f]{32}$")]


class VisualPageRequest(WireModel):
    """The person's "Open as page" on a visual: its title and HTML, made a page in that chat."""
    title: str = Field(max_length=120)
    html: str = Field(min_length=1, max_length=204800)


class ChoicesBlock(WireModel):
    """A rowbot-choices component: 2-6 reply buttons; a tap sends that option's words as the person."""
    id: OpaqueId
    type: Literal["choices"]
    prompt: str = Field(max_length=300)
    options: list[AnswerAction] = Field(min_length=2, max_length=6)
    text: str = Field(max_length=4096)


class SurfaceBlock(WireModel):
    """A rowbot-ui surface (generative UI): an A2UI 1.0 tree of Row-Bot's own components, checked by the
    server (``application/surfaces.py``) and drawn by the client. Data, not code: it loads nothing."""
    id: OpaqueId
    type: Literal["surface"]
    surface_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    title: str = Field(min_length=1, max_length=120)
    surface_json: str = Field(min_length=2, max_length=262144)
    text: str = Field(max_length=16520)
    # Where what the person enters on it is kept: by reply and surface, shared with a pinned copy.
    state_key: str = Field(pattern=r"^block:[0-9a-f]{24}$")


class SurfaceDataRequest(WireModel):
    """The values of a surface's sources (private bindings): read on this computer for the person's client."""
    message_id: str = Field(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9:_.-]+$")
    surface_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    # Read again now, rather than a copy from the last half-minute.
    refresh: bool = False


class SurfaceData(WireModel):
    """Each source's value by its data path, and why any couldn't be read; never part of the conversation."""
    surface_id: str = Field(min_length=1, max_length=64)
    values: dict[str, Any]
    problems: dict[str, Annotated[str, StringConstraints(max_length=200)]]
    read_at: str = Field(max_length=64)


class ProductView(WireModel):
    """A product Row-Bot read in this chat (J3), as its card shows it: the page's own facts, and how many photos
    it has (they load one by one through Row-Bot, never from their address)."""
    id: str = Field(pattern=r"^prod-[0-9a-f]{10}$")
    url: str = Field(max_length=2048)
    name: str = Field(max_length=200)
    brand: str = Field(max_length=200)
    price: str = Field(max_length=32)
    currency: str = Field(max_length=3)
    was_price: str = Field(max_length=32)
    availability: str = Field(max_length=40)
    rating: str = Field(max_length=8)
    rating_count: int = Field(ge=0)
    retailer: str = Field(max_length=200)
    checked: str = Field(max_length=32)
    images: int = Field(ge=0, le=8)


class BoardPinRequest(WireModel):
    """Pin a surface one reply of this chat drew to the Home Board (generative UI)."""
    conversation_id: OpaqueId
    message_id: str = Field(min_length=1, max_length=256, pattern=r"^[A-Za-z0-9:_.-]+$")
    surface_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


class BoardItem(WireModel):
    """A pinned surface: the latest reply in its chat that drew it, or unavailable when that is gone."""
    pin_id: str = Field(pattern=r"^pin-[0-9a-f]{12}$")
    conversation_id: OpaqueId
    conversation_title: str = Field(max_length=160)
    surface_id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=120)
    pinned_at: str = Field(max_length=64)
    available: bool
    message_id: str | None = Field(default=None, max_length=256)
    state_key: str | None = Field(default=None, pattern=r"^block:[0-9a-f]{24}$")
    surface_json: str | None = Field(default=None, max_length=262144)


class BoardView(WireModel):
    """The Home Board: the surfaces the person pinned, newest first."""
    items: list[BoardItem] = Field(max_length=24)


ProjectColour = Literal["", "slate", "red", "orange", "amber", "green", "teal", "blue", "indigo", "violet", "pink"]
ProjectName = Annotated[str, StringConstraints(min_length=1, max_length=80)]


class ProjectDefaults(WireModel):
    """What a new chat in a project starts with; empty means as any new chat does."""
    provider_id: str = Field(default="", max_length=256)
    model_ref: str = Field(default="", max_length=256)
    agent_profile_id: str = Field(default="", max_length=256)
    approval_mode: Literal["", "block", "approve", "auto", "full"] = ""
    workspace_id: str = Field(default="", max_length=256)


class ProjectDefaultNames(WireModel):
    """The names of a project's default agent and code folder, as the person knows them ("" if gone)."""
    agent: str = Field(default="", max_length=120)
    folder: str = Field(default="", max_length=120)


class ProjectView(WireModel):
    """A project (5.6): a named place for related chats, with instructions and new chats' defaults."""
    id: OpaqueId
    name: str = Field(max_length=80)
    icon: str = Field(default="", max_length=32)
    colour: ProjectColour = ""
    description: str = Field(default="", max_length=200)
    instructions: str = Field(default="", max_length=8000)
    defaults: ProjectDefaults
    default_names: ProjectDefaultNames = Field(default_factory=ProjectDefaultNames)
    revision: Revision
    created_at: str = Field(max_length=80)
    updated_at: str = Field(max_length=80)
    archived: bool = False
    chat_count: int = Field(ge=0)
    last_used_at: str = Field(default="", max_length=80)
    # The chat that runs the project's other chats (5.6 P9), if the person made one.
    coordinator_id: OpaqueId | None = None


class ProjectList(WireModel):
    """The projects, most recently used first."""
    items: list[ProjectView] = Field(max_length=1000)


class ProjectCreateRequest(WireModel):
    name: ProjectName
    # Chosen by the page: the same one again, after a lost answer, makes no second project.
    project_id: UUID | None = None
    icon: str = Field(default="", max_length=32)
    colour: ProjectColour = ""
    description: str = Field(default="", max_length=200)
    instructions: str = Field(default="", max_length=8000)
    defaults: ProjectDefaults | None = None


class ProjectUpdateRequest(WireModel):
    """Change what is given; ``expected_revision`` is the project as the person last saw it."""
    expected_revision: Revision
    name: ProjectName | None = None
    icon: str | None = Field(default=None, max_length=32)
    colour: ProjectColour | None = None
    description: str | None = Field(default=None, max_length=200)
    instructions: str | None = Field(default=None, max_length=8000)
    defaults: ProjectDefaults | None = None
    # The defaults become this chat's own model, agent, approval level and code folder (5.6 P3).
    defaults_from_conversation: OpaqueId | None = None
    archived: bool | None = None


class ProjectMoveRequest(WireModel):
    """Move chats into a project, or out of any (an empty ``project_id``)."""
    conversation_ids: list[OpaqueId] = Field(min_length=1, max_length=1000)
    project_id: str = Field(default="", max_length=128, pattern=r"^[A-Za-z0-9:_-]*$")


class ProjectMoveResult(WireModel):
    """How many chats moved, and the project each was in before (empty for none), the ones there already
    included; a chat that is gone isn't in ``was``."""
    moved: int = Field(ge=0)
    was: dict[str, str] = Field(max_length=1000)


class ProjectDeleteRequest(WireModel):
    """Delete a project with Undo on offer; its chats move out, or are deleted too (with Undo)."""
    delete_chats: bool = False


class ProjectDeleteResult(WireModel):
    project_id: OpaqueId
    deleted_chats: int = Field(ge=0)
    # Chats whose work could not be stopped: then nothing was deleted.
    blocked_chats: int = Field(ge=0)


class ProjectRestoreResult(WireModel):
    project_id: OpaqueId
    restored_chats: int = Field(ge=0)


class ProjectDocument(WireModel):
    """A document from Knowledge in a project (5.6 P4): searched by its chats, or sent in full (Always include)."""
    id: OpaqueId
    name: str = Field(max_length=256)
    state: Literal["ready", "reading", "waiting", "failed"]
    always_include: bool
    added_at: str = Field(max_length=64)


class ProjectDocumentList(WireModel):
    schema_version: Literal[1]
    project_id: OpaqueId
    revision: str = Field(min_length=64, max_length=64)
    items: list[ProjectDocument] = Field(max_length=100)
    limit: int = Field(ge=1, le=100)
    # Memory is off: a waiting document is only made searchable, never read.
    memory_off: bool = False


class ProjectDocumentsAddRequest(WireModel):
    """Add documents from Knowledge (or just uploaded) to a project; ones already in it are kept as they are."""
    document_ids: list[OpaqueId] = Field(min_length=1, max_length=100)


class ProjectDocumentUpdateRequest(WireModel):
    always_include: bool


class YouTubeBlock(WireModel):
    id: OpaqueId
    type: Literal["youtube"]
    video_id: str = Field(pattern=r"^[A-Za-z0-9_-]{11}$")
    url: str = Field(max_length=2048)
    title: str = Field(max_length=240)


class AttachmentBlock(WireModel):
    id: OpaqueId
    type: Literal["attachment"]
    attachment_ref: Reference
    name: Annotated[str, StringConstraints(min_length=1, max_length=240)]
    mime_type: str = Field(min_length=1, max_length=128)
    size_bytes: int = Field(ge=1, le=MAX_ATTACHMENT_BYTES)
    revision: Revision
    # A picture's or video's size as shown, in pixels; left out when it isn't known.
    width: int | None = Field(default=None, ge=1, le=MAX_MEDIA_PIXELS)
    height: int | None = Field(default=None, ge=1, le=MAX_MEDIA_PIXELS)


TranscriptBlock = Annotated[
    Union[
        TextBlock,
        MarkdownBlock,
        MermaidBlock,
        ChartBlock,
        TableBlock,
        ChecklistBlock,
        FiguresBlock,
        ProgressBlock,
        ChoicesBlock,
        VisualBlock,
        SurfaceBlock,
        YouTubeBlock,
        AttachmentBlock,
    ],
    Field(discriminator="type"),
]


class TraceAgentReference(WireModel):
    run_id: str = Field(min_length=1, max_length=256)
    display_name: str = Field(max_length=256)
    status: str = Field(max_length=64)
    profile_id: str = Field(default="", max_length=256)


class TraceMediaReference(WireModel):
    media_ref: Reference
    mime_type: str = Field(max_length=128)
    # The prompt a media tool made it from, on one line (5.3.3); empty for older chats and other tools.
    prompt: str = Field(default="", max_length=1000)
    # What it is to the person (finals first): final, draft or working; "" in chats from before roles.
    role: Literal["", "final", "draft", "working"] = ""
    # A presented final's name in the chat's files.
    name: str = Field(default="", max_length=240)
    # A picture's or video's size as shown, in pixels; left out when it isn't known.
    width: int | None = Field(default=None, ge=1, le=MAX_MEDIA_PIXELS)
    height: int | None = Field(default=None, ge=1, le=MAX_MEDIA_PIXELS)


class TraceAppRef(WireModel):
    """An app a Connect card offers, or the app behind a step or approval: its catalog id, name and logo,
    re-read from local data, and for a step the tool's readable title in that app ("Delete page")."""
    item_id: str = Field(min_length=1, max_length=512)
    name: str = Field(max_length=128)
    icon: str = Field(max_length=128)
    tool: str = Field(default="", max_length=128)
    # The step can show its app's view in chat (MCP Apps).
    view: bool = False
    # A Connect card's app offered to allow changes: the work changes something in an app that only looks
    # things up. Any other ready app's card continues the request.
    allow_changes: bool = False
    # A Connect card's app: who publishes it; whether that is just someone (a community server) and the company it is
    # named after that didn't make it; and that company again when it has no app of its own.
    publisher: str = Field(default="", max_length=160)
    community: bool = False
    not_made_by: str = Field(default="", max_length=128)
    no_app_from: str = Field(default="", max_length=128)


class AppViewRenderRequest(WireModel):
    """Show the view of one finished tool step in this chat (MCP Apps)."""
    call_id: str = Field(min_length=1, max_length=256)


class AppViewTool(WireModel):
    """The step's tool as MCP defines one: a view's SDK checks it (an inputSchema is required) before it starts."""
    name: str = Field(max_length=256)
    title: str = Field(max_length=128)
    description: str = Field(default="", max_length=4096)
    inputSchema: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})


class AppViewRender(WireModel):
    """One step's view: the frame address it loads once, what it was called with and its result."""
    render_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
    frame_url: str = Field(max_length=128)
    app: TraceAppRef
    tool: AppViewTool
    input: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] | None = None
    prefers_border: bool = True
    # The https origins the view says it loads from; nothing else is allowed.
    domains: list[str] = Field(default_factory=list, max_length=64)


class AppViewToolCall(WireModel):
    """A tool call from a view: its own app's tool only, under the app's access and the chat's approvals."""
    name: str = Field(min_length=1, max_length=256)
    arguments: dict[str, Any] = Field(default_factory=dict)


class AppViewToolResult(WireModel):
    content: list[dict[str, Any]] = Field(default_factory=list, max_length=256)
    structuredContent: dict[str, Any] | None = None
    isError: bool = False


class AppViewSettings(WireModel):
    """The person's switch for app views in chat, and each app's own (by item id)."""
    enabled: bool = True
    apps: dict[str, bool] = Field(default_factory=dict)


class AppViewAppSetting(WireModel):
    item_id: str = Field(min_length=1, max_length=512)
    enabled: bool


class TraceQuestionAnswer(WireModel):
    """One answered question, as its collapsed card says it ("Beta timing: Beta.1 now")."""

    header: str = Field(min_length=1, max_length=12)
    answer: str = Field(min_length=1, max_length=600)


class TraceSpecialization(WireModel):
    kind: Literal[
        "skill_load", "delegated_agent", "media", "resource_created", "resource_bound", "setup_needed", "connect_apps",
        "background_process", "recording", "video_edit", "delivery", "sandbox_job", "sandbox_unprepared",
        "question_answered", "page",
        # A call the model got wrong and sent again (U11): a quiet line, never its error text.
        "request_corrected",
        # A conversation this one started or proposed (5.3.1 C), followed live by its link id.
        "linked_conversation",
        # A video project a video step made or changed (5.3.1 B3): its card opens the Video panel.
        "video_project",
        # A setting Row-Bot changed: its card shows what changed and offers Undo.
        "setting_change",
        # An interface pinned to Home that board_show named (generative UI): its card shows it, live.
        "pinned_surface",
        # A sandbox a sandbox step made or changed: its card is its row in Settings › Data.
        "row_bot_sandbox",
        # What a sandbox said back to a send or answer: quoted on its own card, under the sandbox's name.
        "sandbox_reply",
        # Computer use's setup steps, each the person's own click: the card asked for when it isn't set up.
        "computer_use_setup",
        # A memory a save_memory step saved (G1): the Remembered chip, with Edit and (for a new one) Undo.
        "memory_saved",
        # A memory an update_memory step rewrote (U92): a line only for what the person said nothing of.
        "memory_updated",
        # Something a media_delete step deleted from a chat's Files: its card offers Undo while it still works.
        "file_deleted",
    ]
    skill_id: str = Field(default="", max_length=180)
    display_name: str = Field(default="", max_length=180)
    source: str = Field(default="", max_length=180)
    newly_active: bool | None = None
    evicted_skill_id: str = Field(default="", max_length=180)
    agent_runs: list[TraceAgentReference] = Field(default_factory=list, max_length=16)
    media_kind: str = Field(default="", max_length=64)
    media: list[TraceMediaReference] = Field(default_factory=list, max_length=8)
    error_code: str = Field(default="", max_length=80)
    # resource_created: the card's Open / Rename / Undo act on this binding;
    # resource_bound (a folder the person had or cloned): Open / Undo.
    resource_kind: Literal["", "design", "code"] = ""
    resource_id: str = Field(default="", max_length=256)
    binding_id: str = Field(default="", max_length=256)
    # setup_needed: a Connect card for an account or channel (chats from before apps joined it).
    setup_target: str = Field(default="", max_length=64)
    settings_page: Literal["", "accounts", "channels", "models"] = ""
    # connect_apps: apps from Row-Bot's catalog the person may connect; nothing is installed by the card.
    apps: list[TraceAppRef] = Field(default_factory=list, max_length=3)
    # background_process: the process the card follows live, re-read by id (F1, F6).
    process_id: str = Field(default="", max_length=64, pattern=r"^(proc-[0-9a-f]{8})?$")
    # recording: the recording the card follows live and then shows, re-read by id (F2).
    recording_id: str = Field(default="", max_length=64, pattern=r"^(rec-[0-9a-f]{8})?$")
    # video_edit: the edit the card follows live and then shows, re-read by id (F3).
    edit_id: str = Field(default="", max_length=64, pattern=r"^(edit-[0-9a-f]{8})?$")
    # delivery: the files a step sent to the person's devices or a chat app, re-read by id (F7).
    delivery_id: str = Field(default="", max_length=64, pattern=r"^(send-[0-9a-f]{8})?$")
    # sandbox_job: Prepare sandbox or the sandbox image's download, followed live by id (F18).
    # sandbox_unprepared (a test run that lacked its tools) says which in error_code:
    # "pytest_missing" or "packages_missing".
    job_id: str = Field(default="", max_length=64, pattern=r"^(prep-[0-9a-f]{8})?$")
    # question_answered (N4): how Row-Bot's question ended and, when answered, what the person chose.
    outcome: Literal["", "answered", "skipped", "timed_out"] = ""
    answers: list[TraceQuestionAnswer] = Field(default_factory=list, max_length=4)
    # page (N5): the page a step made or changed; the card re-reads its title and opens it by id.
    page_id: str = Field(default="", max_length=64, pattern=r"^(page-[0-9a-f]{8})?$")
    # linked_conversation (5.3.1 C): the card reads the link's state by this id (conversation links).
    link_id: str = Field(default="", max_length=32, pattern=r"^([0-9a-f]{32})?$")
    # video_project (5.3.1 B3): the card re-reads the project by this id and opens it in the Video panel.
    project_id: str = Field(default="", max_length=32, pattern=r"^(vid-[0-9a-f]{8})?$")
    # setting_change: what changed, in words, and its row; Undo sends the step's result message id.
    setting_change: SettingChange | None = None
    # pinned_surface: the Board's pin the card shows, re-read by id.
    pin_id: str = Field(default="", max_length=16, pattern=r"^(pin-[0-9a-f]{12})?$")
    # row_bot_sandbox: the card re-reads the sandbox by this id and acts on it as Settings does.
    sandbox_id: str = Field(default="", max_length=32, pattern=r"^(box-[0-9a-f]{8})?$")
    # sandbox_reply: the sandbox's words, quoted under its name (display_name).
    reply: str = Field(default="", max_length=6000)
    # memory_saved: the memory (its subject in display_name), re-read by id, and what the save did. Undo and
    # Redo send the step's result message id; only "added" can be undone.
    memory_id: str = Field(default="", max_length=128, pattern=r"^[A-Za-z0-9_-]{0,128}$")
    memory_action: Literal["", "added", "updated", "replaced", "unchanged"] = ""
    # file_deleted: what was deleted (its title in display_name), re-read by this id until it's gone for good.
    hold_id: str = Field(default="", max_length=16, pattern=r"^(del-[0-9a-f]{12})?$")


class TranscriptTraceItem(WireModel):
    item_id: str = Field(min_length=1, max_length=256)
    group_id: str = Field(min_length=1, max_length=256)
    call_id: str = Field(min_length=1, max_length=256)
    result_message_id: str = Field(default="", max_length=256)
    call_order: int = Field(ge=0, le=255)
    group_order: int = Field(ge=0, le=255)
    canonical_name: str = Field(min_length=1, max_length=180)
    group_name: str = Field(min_length=1, max_length=180)
    group_kind: Literal["generic", "browser", "computer"]
    status: Literal[
        "pending", "succeeded", "failed", "blocked", "cancelled", "uncertain"
    ]
    safe_input: str = Field(default="", max_length=1024)
    safe_summary: str = Field(max_length=512)
    summary_truncated: bool
    content_ref: str = Field(default="", max_length=256)
    specialization: TraceSpecialization | None = None
    # The app the tool belongs to, shown with its logo; absent for Row-Bot's own tools.
    app: TraceAppRef | None = None
    # Who refused it, so nothing was done: the chat's Block, a policy, the person, a change after their yes, or a run
    # with nobody to ask. Absent for a call that ran.
    refused: TraceRefusal | None = None


class TranscriptTraceGroup(WireModel):
    group_id: str = Field(min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=180)
    kind: Literal["generic", "browser", "computer"]
    group_order: int = Field(ge=0, le=255)
    status: Literal[
        "pending", "succeeded", "failed", "blocked", "cancelled", "uncertain"
    ]
    items: list[TranscriptTraceItem] = Field(max_length=256)
    counts: dict[
        Literal["pending", "succeeded", "failed", "blocked", "cancelled", "uncertain"],
        int,
    ]


class LinkedFrom(WireModel):
    id: OpaqueId
    title: str = Field(min_length=1, max_length=160)
    kind: Literal["message", "reply"] = "message"


class FromEditor(WireModel):
    """The editor the person typed a message in (``row-bot mcp``, E4)."""

    id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")
    name: str = Field(min_length=1, max_length=64)


class HeldMessage(WireModel):
    """A message another conversation left for a workflow's next run, shown under that run's line."""

    id: OpaqueId
    title: str = Field(min_length=1, max_length=160)
    text: str = Field(min_length=1, max_length=4_000)


class DelegatedStep(WireModel):
    tool: str = Field(min_length=1, max_length=180)
    detail: str = Field(default="", max_length=240)


class ConversationLinkView(WireModel):
    """A conversation another one started, proposed or messaged, as its card and the Chats list show it."""

    link_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    title: str = Field(min_length=1, max_length=160)
    conversation_id: OpaqueId | None
    state: Literal["proposed", "working", "waiting", "done", "stopped", "failed", "dismissed", "expired"]
    proposed: bool
    # Started by this one; a conversation it only messaged is listed too.
    started: bool
    mode: Literal["fresh", "fork"]
    since: str = Field(default="", max_length=40)
    # The tool it runs now, what it asks the person, and the last thing said there.
    step: DelegatedStep | None = None
    waits_on: str = Field(default="", max_length=240)
    # Told to stop, and its turn hasn't ended yet.
    stopping: bool = False
    # It waits for its code folder, where another chat or a helper works now.
    folder_wait: bool = False
    last: str = Field(default="", max_length=240)
    # Messages it hasn't read since before Row-Bot closed.
    waiting: int = Field(default=0, ge=0)


class LinkedChatName(WireModel):
    """A chat an answer links to, as the chat it is read in may know it."""

    id: OpaqueId
    # "unknown" for an id that is no chat here and for one that chat may not see, an incognito one say: the same answer.
    state: Literal["present", "deleted", "unknown"]
    name: str = Field(max_length=256)


class LinkedChatNames(WireModel):
    items: list[LinkedChatName] = Field(max_length=20)


class ConversationLinkPage(WireModel):
    schema_version: Literal[1] = 1
    items: list[ConversationLinkView] = Field(max_length=50)
    # What waits for this conversation since before Row-Bot closed: it reads it with the person's next message or
    # their Continue.
    results: int = Field(default=0, ge=0)
    messages: int = Field(default=0, ge=0)


class KeptOut(WireModel):
    """A key or sign-in code Row-Bot removed from the person's message (V17): a key's provider and its name ("" for
    a key of no one provider), or ``sign_in_code``."""
    provider_id: str = Field(default="", max_length=80)
    name: str = Field(default="", max_length=80)


class TranscriptRow(WireModel):
    id: str = Field(min_length=1, max_length=1024)
    message_id: str | None = Field(default=None, max_length=256)
    role: Literal["user", "assistant", "tool"]
    blocks: list[TranscriptBlock] = Field(max_length=256)
    tool_call_ids: list[str] = Field(default_factory=list, max_length=256)
    tool_call_id: str = Field(default="", max_length=256)
    tool_calls_ref: str | None = Field(default=None, max_length=256)
    # A saved answer that replaced a live row this session: that row's id, so a client keeps the answer in its
    # place as it settles. Absent on a row read in afresh (and from servers before 5.6).
    live_row_id: str | None = Field(default=None, max_length=1024)
    render_revision: Revision | None = None
    content_status: Literal["inline", "lazy", "oversized"] | None = None
    content_ref: str | None = Field(default=None, max_length=256)
    traces: list[TranscriptTraceGroup] = Field(default_factory=list, max_length=256)
    trace_parent_id: str | None = Field(default=None, max_length=1024)
    # A server-started follow-up (a goal step, work continuing in a resource
    # the assistant created), a delegated agent's task or its parent's
    # messages to it: the row's text is a short public note.
    # Learning (preview): "personal_model_fallback" is the quiet line where the main
    # model finished a turn the personal model got stuck on.
    # "backup_model" is the quiet line where the backup model took over a turn (#140).
    # "watch": Row-Bot's own line that a watch ran out (B4), written without a model turn.
    note: Literal["continuation", "agent_task", "agent_guidance", "page", "surface", "keep_going", "personal_model_fallback",
                  "linked", "backup_model", "watch"] | None = None
    # The person sent it while Row-Bot worked, and that turn read it: it began no turn of its own.
    mid_turn: bool = False
    # A message from another conversation (5.3.1 C, note "linked"): where it came from.
    linked_from: LinkedFrom | None = None
    # The person's message typed in an editor (E4): which one ("From Claude Code").
    from_editor: FromEditor | None = None
    # A workflow run's line (note "continuation"): the messages other conversations left for that run.
    held: list[HeldMessage] = Field(default_factory=list, max_length=10)
    # The person's message had a pasted key or sign-in code removed (V17): the chat says so under it.
    kept_out: list[KeptOut] = Field(default_factory=list, max_length=8)
    # A workflow run's last line, when the run didn't finish: why, in plain words.
    run_failure: str | None = Field(default=None, max_length=512)
    # A workflow run's last line, while the run waits to try a failed turn again: when, and why.
    run_retry: str | None = Field(default=None, max_length=512)
    # A delegated agent's approval announced in its parent conversation: the
    # row is answered in place with the approval card.
    approval_id: str | None = Field(default=None, max_length=128)
    # The provider stopped this reply at its output token limit: the client
    # says so under it. The saved reply itself is the model's own text.
    cut_short: bool = False
    # A finished job's answer from before Row-Bot checked it against the request (``final_check``). It is shown with
    # the check's steps, which are the ones after this row; the row has no words of its own.
    first_answer: str | None = Field(default=None, max_length=32 * 1024)
    # Learning (preview): the reply came from the person's personal model ("Answered
    # by your personal model").
    answered_by: Literal["personal_model"] | None = None
    # Learning (preview): its turn recalled a lesson in use ("Used a lesson").
    used_lesson: bool = False
    # How many saved memories this reply's turn recalled (G2), 0 for none. The list is read on request, by the
    # reply's message id.
    used_memories: int = Field(default=0, ge=0, le=64)
    # Whether those are all it had in view ("Used N memories"); false when an earlier turn recalled some, or when
    # that isn't known ("Recalled N memories this turn").
    used_memories_all: bool = False


class Snapshot(WireModel):
    conversation_id: OpaqueId
    server_epoch: OpaqueId
    projection_revision: Revision
    cursor: Cursor
    checkpoint_revision: str = Field(max_length=128)
    rows: list[TranscriptRow] = Field(max_length=200)
    generation: GenerationState | None


class TranscriptPage(Snapshot):
    has_more: bool
    previous_cursor: Cursor | None
    next_cursor: Cursor | None


class SearchHit(WireModel):
    conversation_id: OpaqueId
    title: str = Field(max_length=256)
    message_id: str | None = Field(default=None, max_length=256)
    row_id: str | None = Field(default=None, max_length=1024)
    excerpt: str = Field(max_length=400)
    checkpoint_revision: str = Field(max_length=128)


class SearchPage(WireModel):
    items: list[SearchHit] = Field(max_length=50)
    has_more: bool
    next_cursor: Cursor | None = None
    scanned_messages: int = Field(ge=0, le=500)
    revision: str = Field(max_length=128)


class SubscriptionView(WireModel):
    subscription_id: UUID
    snapshot: Snapshot
    cursor: Cursor


EventUnion = _variant_type(Event, EVENT_PAYLOADS)


class EventRecord(WireModel):
    cursor: Cursor
    event: EventUnion

    @model_validator(mode="after")
    def valid_sequence(self) -> EventRecord:
        if int(self.event.source_sequence_start) > int(self.event.source_sequence_end):
            raise ValueError("Invalid source sequence range")
        return self


class Notice(WireModel):
    """A background notice (application.app_notices): text for people only."""

    id: int = Field(ge=1, le=9007199254740991)
    level: Literal["info", "warning", "error"]
    title: str = Field(min_length=1, max_length=120)
    message: str = Field(max_length=500)
    source: str = Field(min_length=1, max_length=32)
    requested: bool
    startup: bool
    count: int = Field(ge=1, le=9007199254740991)
    at: str = Field(min_length=1, max_length=64)
    # The conversation it is about, when there is one to open (a file Row-Bot sent to the devices).
    conversation_id: str | None = Field(default=None, min_length=1, max_length=256)
    # The workflow it is about, when there is one to open (a workflow Row-Bot switched off).
    workflow_id: OpaqueId | None = None


class NoticePage(WireModel):
    server_epoch: OpaqueId
    latest: int = Field(ge=0, le=9007199254740991)
    notices: list[Notice] = Field(max_length=64)
    startup_warnings: list[str] = Field(max_length=32)


class NoticeFrame(WireModel):
    """Data of an event-stream `notice` frame."""

    notices_epoch: OpaqueId
    notice: Notice


class LiveBaseline(WireModel):
    """The live revisions as the window signed in, before any of its screens read."""

    revision: int = Field(ge=0, le=9007199254740991)
    topics: dict[LiveTopic, Annotated[int, Field(ge=0, le=9007199254740991)]] = Field(max_length=16)


class LiveFrame(WireModel):
    """Which background state changed (B407): topic names and revisions only, never content.

    Data of an app-wide live stream `live` frame, and a long poll's answer. A
    client reads a topic again through its own API when its revision moves
    on, and every topic when the epoch (the server process) changes.
    `baseline` comes only when asked for (`?baseline=1`), on a stream's first
    frame and a first poll: the topics that moved on since it changed while
    the window's screens were reading.
    """

    epoch: OpaqueId
    revision: int = Field(ge=0, le=9007199254740991)
    topics: dict[LiveTopic, Annotated[int, Field(ge=0, le=9007199254740991)]] = Field(max_length=16)
    baseline: LiveBaseline | None = None


class EventPage(WireModel):
    snapshot_required: bool
    snapshot: Snapshot | None = None
    events: list[EventRecord] = Field(max_length=4096)
    cursor: Cursor
    # Background notices newer than the poll's notices_after (event stream
    # clients receive them as `notice` frames instead).
    notices: list[Notice] = Field(default_factory=list, max_length=64)
    notices_epoch: OpaqueId | None = None


ProviderBilling = Literal["subscription", "pay_per_use", "credits", "local"]


class ModelChoice(WireModel):
    provider_id: OpaqueId
    model_ref: str = Field(min_length=1, max_length=256)
    label: str = Field(max_length=256)
    available: bool
    unavailable_reason: Literal["configuration_required", "metadata_missing", "unavailable"] | None = None
    billing: ProviderBilling | None = None
    execution_location: Literal["local", "remote", "cloud", "unknown"] = "unknown"
    # A star's place (from 1): starred models are your models.
    favourite_rank: int | None = Field(default=None, ge=1, le=256)
    # Learning (preview, D11): one of the person's personal-model versions ("Personal model v1").
    personal: bool = False
    # It can't use tools, so it chats only (Chat only mode).
    chat_only: bool = False


class CapabilityChoice(WireModel):
    id: OpaqueId
    available: bool
    requires_approval: bool
    unavailable_reason: Literal["configuration_required", "unavailable"] | None = None


class Choices(WireModel):
    models: list[ModelChoice] = Field(max_length=4096)
    capabilities: list[CapabilityChoice] = Field(max_length=4096)
    catalog_stale: bool = True


class Place(WireModel):
    """Where Row-Bot runs, from this browser's side (U7): its own computer, a known host, or a server."""

    kind: Literal["this_computer", "hosted", "server"]
    # The known host's name (H13), for "on your Row-Bot server at PikaPods"; only when hosted.
    host_name: str | None = Field(default=None, min_length=1, max_length=64)


class NativeAdapter(WireModel):
    available: bool = False
    proof_required: Literal[True] = True
    instance_id: OpaqueId | None = None
    attestation: str | None = Field(default=None, min_length=32, max_length=256)


class NativeAttestationRequest(WireModel):
    attestation: str = Field(min_length=32, max_length=256)
    instance_id: OpaqueId
    window_id: OpaqueId
    window_epoch: int = Field(ge=0, le=9223372036854775807)


class NativeBootstrapView(WireModel):
    instance_id: OpaqueId


class NativeAttestationView(WireModel):
    session_id: OpaqueId
    policy_revision: Revision
    authority_grant: str = Field(min_length=32, max_length=256)


class NativeGrantRequest(WireModel):
    session_id: OpaqueId
    policy_revision: Revision
    authority_grant: str = Field(min_length=32, max_length=256)
    instance_id: OpaqueId
    window_id: OpaqueId
    window_epoch: int = Field(ge=0, le=9223372036854775807)


class NativeSelectionCompleteRequest(NativeGrantRequest):
    selection_kind: Literal["file", "folder"]
    intent_id: OpaqueId
    intent: OpaqueId
    conversation_id: OpaqueId | None = None
    destination: OpaqueId
    path: str = Field(min_length=1, max_length=4096)


class NativeSelectionView(WireModel):
    reference: Reference
    kind: Literal["file", "folder"]


class NativeTerminalOpenRequest(NativeGrantRequest):
    conversation_id: OpaqueId | None = None


class NativeTerminalExternalRequest(NativeGrantRequest):
    """Open the person's own terminal app; the server picks the folder."""

    conversation_id: OpaqueId | None = None


class NativeTerminalView(WireModel):
    terminal_id: OpaqueId


class NativeTerminalInput(WireModel):
    data: str = Field(min_length=1, max_length=16384)


class NativeTerminalResize(WireModel):
    cols: int = Field(ge=20, le=500)
    rows: int = Field(ge=5, le=200)


class NativeTerminalFrame(WireModel):
    sequence: int = Field(ge=1)
    data: str = Field(max_length=16384)


class NativeTerminalOutput(WireModel):
    cursor: int = Field(ge=0)
    latest: int = Field(ge=0)
    truncated: bool
    frames: list[NativeTerminalFrame] = Field(max_length=16)
    status: Literal["running", "stopped", "restarting"]


class NativeTerminalClosed(WireModel):
    disconnected: Literal[True] = True


class ClaudeSignInOpenRequest(WireModel):
    """Open Claude's own sign-in (H15). It names no program: the server runs only ``claude auth login``.

    ``switch_account`` runs Claude Code's own ``claude auth logout`` first, to sign in to another account.
    """

    cols: int = Field(ge=20, le=500)
    rows: int = Field(ge=5, le=200)
    switch_account: bool = False


class ClaudeSignInView(WireModel):
    sign_in_id: OpaqueId
    # The person is at the computer Claude runs on (the desktop app), so the browser Claude opens is theirs.
    browser_opens: bool


class ClaudeSignInOutput(WireModel):
    """What Claude's sign-in printed since ``cursor``, carried as it is; then how it ended."""

    cursor: int = Field(ge=0)
    latest: int = Field(ge=0)
    truncated: bool
    frames: list[NativeTerminalFrame] = Field(max_length=16)
    status: Literal["running", "ended"]
    ended: Literal["exited", "closed", "idle", "replaced"] | None = None
    # After Claude Code exits: what ``claude auth status`` says now.
    plan: ClaudePlanStatus | None = None


class NativeTerminalChanged(WireModel):
    ok: Literal[True] = True


class NativeRevocationView(WireModel):
    revoked: bool


class Limits(WireModel):
    # Ordinary inbound JSON bodies; individual response DTOs have their own
    # row/content bounds (including the combined conversation-open envelope).
    json_bytes: Literal[262144] = 262144
    event_bytes: Literal[65536] = 65536
    query_rows: Literal[200] = 200
    transcript_rows: Literal[100] = 100
    stream_connections_per_session: Literal[4] = 4
    attachment_bytes: Literal[209715200] = 209715200
    upload_chunk_bytes: Literal[1048576] = 1048576
    upload_batch_bytes: Literal[1073741824] = 1073741824
    upload_chunks_in_flight: Literal[4] = 4
    upload_ttl_seconds: Literal[1800] = 1800


class AppearancePreference(WireModel):
    """The person's appearance (SB2), kept by the server so a new address or browser shows the same look."""
    version: Literal[1]
    appearance: Literal["system", "light", "dark"]
    accent: Literal["blue", "teal", "violet", "amber"]
    density: Literal["comfortable", "compact"]
    reduce_transparency: bool


class HandshakeView(Choices):
    protocol_version: Literal["1.0"]
    minimum_client_version: Literal["1.0"]
    instance_id: OpaqueId
    server_epoch: OpaqueId
    client_session_id: UUID
    client_group_id: UUID
    csrf_token: str = Field(min_length=32, max_length=256)
    authentication_kind: Literal["local_owner", "session"]
    # False for a window or browser on this computer that no person signed in (a program
    # Row-Bot started, or its own browser): it may look, never change anything.
    may_act: bool = True
    client_compatibility: Literal["current", "newer", "unknown"] = "unknown"
    application_capabilities: list[OpaqueId] = Field(
        default_factory=list, max_length=64
    )
    presentation_capabilities: list[OpaqueId] = Field(
        default_factory=list, max_length=32
    )
    policy_revision: Revision
    session_ttl_seconds: int = Field(ge=0, le=43200)
    # The server's current UTC offset: times it sends without an offset are its wall clock (B341).
    server_utc_offset_minutes: int | None = Field(default=None, ge=-1440, le=1440)
    # The computer's IANA zone: a new schedule keeps its times in it unless another is chosen (N9).
    server_timezone: str | None = Field(default=None, max_length=64)
    # A sandbox (5.3.1 B4): a second Row-Bot on made-up data; the client shows its mark.
    sandbox: bool = False
    # Where Row-Bot runs, from this browser's side (U7): the client says "this computer" only when it is.
    place: Place
    # The server's memory limit when it has one (a container's, H12), so Voice and Documents say what
    # fits (U8); null on the desktop.
    memory_limit_bytes: int | None = Field(default=None, ge=1)
    # The appearance saved here (SB2), or null until the person chooses one.
    appearance: AppearancePreference | None = None
    native_adapter: NativeAdapter
    limits: Limits


class XPostMedia(WireModel):
    """A photo or video on an X post's card: its name, size, the start of its SHA-256 and a small picture."""

    name: str = Field(min_length=1, max_length=256)
    size: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{12}$")
    kind: Literal["image", "gif", "video"]
    thumbnail: str = Field(default="", max_length=32768, pattern=r"^(data:image/jpeg;base64,[A-Za-z0-9+/=]+)?$")
    silent: bool = False  # A video with nothing to hear.
    # What opens it to check before it goes, by its post and its place in it (never its path), while the post
    # waits; "" when it can't be opened.
    ref: str = Field(default="", max_length=256, pattern=r"^([A-Za-z0-9_-]+:[0-9a-f-]{36})?$")
    missing: bool = False  # A scheduled post's file that is no longer on this computer.
    mime: str = Field(default="", max_length=100, pattern=r"^([a-z]+/[a-z0-9.+-]+)?$")


class XPostApproval(WireModel):
    """What an X post's approval lets happen (N7); the approval is bound to every field of it."""

    account_id: str = Field(pattern=r"^[0-9]{1,20}$")
    username: str = Field(pattern=r"^[A-Za-z0-9_]{1,50}$")
    name: str = Field(default="", max_length=80)
    action: Literal["post", "reply", "quote", "delete"]
    text: str = Field(default="", max_length=25000)
    target_id: str = Field(default="", pattern=r"^[0-9]{0,20}$")
    target_url: str = Field(default="", max_length=256, pattern=r"^(https://x\.com/[A-Za-z0-9_]+/status/[0-9]+)?$")
    # The text of the post a delete removes, when X said it.
    target_text: str = Field(default="", max_length=25000)
    media: list[XPostMedia] = Field(default_factory=list, max_length=4)
    # How long a post the account may send (280, or 25,000 with an X subscription); 0 when X didn't say.
    limit: int = Field(default=0, ge=0, le=25000)
    # Its time slot (G3), local "YYYY-MM-DDTHH:MM": approving schedules it for then. "" posts at once.
    post_at: str = Field(default="", max_length=16, pattern=r"^(\d{4}-\d\d-\d\dT\d\d:\d\d)?$")


class ScheduledPost(WireModel):
    """A post approved for a time slot, waiting for it (G3); Cancel stops it. One that didn't go out stays, with why,
    until the person tries it again or dismisses it."""

    id: str = Field(pattern=r"^xs-[0-9a-f]{12}$")
    account_id: str = Field(pattern=r"^[0-9]{1,20}$")
    username: str = Field(default="", pattern=r"^[A-Za-z0-9_]{0,50}$")
    name: str = Field(default="", max_length=80)
    # How long a post the account may send, for Edit's count; 0 when X hasn't said.
    limit: int = Field(default=0, ge=0, le=25000)
    action: Literal["post", "reply", "quote"]
    text: str = Field(default="", max_length=25000)
    target_url: str = Field(default="", max_length=256, pattern=r"^(https://x\.com/[A-Za-z0-9_]+/status/[0-9]+)?$")
    post_at: str = Field(pattern=r"^\d{4}-\d\d-\d\dT\d\d:\d\d$")
    media: list[XPostMedia] = Field(default_factory=list, max_length=4)
    # by_hand: X's reply rule stops this reply or quote; it is never tried again, the person posts it on X by hand.
    status: Literal["scheduled", "failed", "missed", "unknown", "by_hand"] = "scheduled"
    # Why it didn't go out, in Row-Bot's words (X's reason included); "" while it waits.
    reason: str = Field(default="", max_length=2000)


class ScheduledPostRetry(WireModel):
    """Try again on a post that didn't go out, now; ``without_media`` posts its text alone."""

    without_media: bool = False


class ScheduledPostRetried(WireModel):
    retried: Literal[True]


class ScheduledPostEdited(WireModel):
    edited: Literal[True]


class ScheduledPostPage(WireModel):
    schema_version: Literal[1]
    items: list[ScheduledPost] = Field(max_length=200)


class ScheduledPostCancelled(WireModel):
    cancelled: Literal[True]


class ApprovalView(WireModel):
    id: OpaqueId
    status: Literal["pending"]
    revision: Revision
    # When it started waiting ("Waiting since 9:00", B255).
    requested_at: str | None = Field(default=None, max_length=80)
    expires_at: str | None = Field(default=None, max_length=80)
    summary: str | None = Field(default=None, max_length=4096)
    action_label: str = Field(default="Requested action", max_length=180)
    # At most 16,000 characters on a card, and all of it with whole=true.
    reason: str = Field(default="", max_length=1_000_100)
    # Every action one yes covers, when several are asked together: the card names each (200, or 5,000 with whole=true).
    actions: list[Annotated[str, StringConstraints(min_length=1, max_length=1_000_100)]] = Field(
        default_factory=list, max_length=5000)
    # Asked again because what it asks changed after the person answered.
    changed: bool = False
    # Its reason (or each action) is a file and its difference, line by line: shown as code.
    file_changes: bool = False
    # Not all that it asks: whole=true gives the rest, and what its files would change. With whole=true, only what
    # Row-Bot itself had shortened. Nothing is approved where it is cut, but where it was read whole.
    cut: bool = False
    # What the files it saves, edits or adds to would become, line by line; with whole=true only, never streamed or
    # stored.
    changes: list[Annotated[str, StringConstraints(max_length=1_100_000)]] = Field(default_factory=list,
                                                                                   max_length=5000)
    risk_class: Literal["low", "medium", "high", "critical", "unknown"] = "unknown"
    scope: str = Field(default="", max_length=1024)
    safe_argument_summary: str = Field(default="", max_length=1024)
    requesting_trace_id: str = Field(default="", max_length=256)
    setup: ApprovalSetup | None = None
    app: TraceAppRef | None = None
    # Whether "Allow in this chat" is offered for this action (F21, 5.3.1 B2).
    repeatable: bool = False
    # What it covers, in words, for a command; only for a page that asks for it (covers=true).
    covers: str = Field(default="", max_length=400)
    # Whether "Always allow…" is offered: one action a standing rule may cover (D1); the server makes the rule.
    rule_eligible: bool = False
    # Under Auto: why the reviewer asked the person rather than approving ("The reviewer asked you: …").
    reviewer_reason: str = Field(default="", max_length=240)
    # The card's question in Row-Bot's own words, when the action has one.
    question: str = Field(default="", max_length=1_000_100)
    # A one-time download's card: its approve button reads this ("Download", "Install"), the other "Not now".
    approve_verb: Literal["", "Download", "Install"] = ""
    # Row-Bot's questions with options (N4): a question card, answered (approval.resolve with answers) or skipped.
    questions: list[ApprovalQuestion] = Field(default_factory=list, max_length=4)
    # A memory write in an incognito chat (N11): the exact text to save, Save or Don't save, the person's alone.
    memory_text: str = Field(default="", max_length=1_000_100)
    # The folder a command runs in, by its name only, never its path (U7).
    folder: str = Field(default="", max_length=120)
    # A post, reply, quote or delete on X (N7): exactly what goes out, and as which account.
    x_post: XPostApproval | None = None
    # A change to one of Row-Bot's settings: its card shows it in words, with its row.
    setting_change: SettingChange | None = None
    # A paid picture or video: what it costs, roughly (D4).
    price: ApprovalPrice | None = None
    # A payment (PAY0): its card shows the total first.
    payment: ApprovalPayment | None = None
    # A real payment, with or without a total to show: only the person approves it, in the app.
    app_only: bool = False
    # What one of the person's sandboxes waits on (SB5): its name and the card's hint line.
    sandbox: SandboxAsking | None = None
    sandbox_keep: SandboxKeep | None = None
    policy_revision: Revision
    # The whole request's own keyed digest, the same on every read until anything in it changes: an answer given
    # elsewhere (a sandbox's, in the person's chat) is bound to it. The nonce is new on every read.
    action_digest: str = Field(default="", max_length=128)
    nonce: str = Field(min_length=32, max_length=256)


class ResourceView(WireModel):
    resource_ref: Reference
    conversation_revision: Revision
    binding: ResourceBinding
    title: str = Field(max_length=256)
    resource_revision: str = Field(max_length=128)
    available: bool
    # Changes when where or how a code folder's work writes does, never with its content or name (U113).
    write_scope: str = Field(default="", max_length=64)


class ActionReadiness(WireModel):
    action: Literal[
        "send", "generate", "create_deck", "bind", "preview", "register_folder"
    ]
    ready: bool
    code: str | None = Field(default=None, max_length=80)


class ProfileChoice(WireModel):
    id: OpaqueId
    label: str = Field(max_length=256)
    # The agent's one-line description, shown under its name in the + menu.
    description: str = Field(default="", max_length=512)


class ContextUsageView(ContextUpdated):
    pass


class ComposerLibrary(WireModel):
    availability: Literal["available", "unavailable"]
    revision: str = Field(max_length=128)


class ComposerSkill(WireModel):
    id: str = Field(min_length=1, max_length=256)
    display_name: str = Field(max_length=256)
    icon: str = Field(max_length=64)
    description: str = Field(max_length=1024)
    library_source: str = Field(max_length=256)
    source: Literal["default", "pinned", "thread", "auto"]
    removable: bool


class SlashCommandSpec(WireModel):
    id: str = Field(min_length=1, max_length=180)
    token: str = Field(min_length=1, max_length=180)
    aliases: list[str] = Field(max_length=16)
    label: str = Field(max_length=256)
    description: str = Field(max_length=1024)
    icon: str = Field(max_length=64)
    category: str = Field(max_length=80)
    argument_mode: Literal["none", "optional", "required", "prefix"]
    argument_hint: str = Field(max_length=256)
    handler_kind: Literal[
        "open_skills",
        "skill_reset",
        "noskill",
        "new_thread",
        "stop_generation",
        "reasoning",
        "profiles",
        "profile",
        "agents",
        "agent",
        "goal",
        "watch",
        "status",
        "tools",
        "export",
        "help",
        "activate_skill",
    ]
    skill_id: str | None = Field(default=None, max_length=256)


class ComposerApp(WireModel):
    """A ready app this chat can use: its switch here, and whether the agent profile allows it. A way
    with no chat tools (``switchable`` false) is listed so the menu matches Your apps, with why."""
    item_id: str = Field(max_length=512)
    app_id: str = Field(max_length=64)
    name: str = Field(max_length=128)
    icon: str = Field(max_length=128)
    on: bool
    available: bool
    switchable: bool = True
    reason: str = Field(default="", max_length=256)


class ConversationComposer(WireModel):
    schema_version: Literal[1]
    conversation_id: OpaqueId
    conversation_revision: Revision
    composer_revision: str = Field(min_length=1, max_length=128)
    library: ComposerLibrary
    smart_skills_off: bool
    active_skills: list[ComposerSkill] = Field(max_length=64)
    # Always empty: a page left open over the update to 5.5.2 still reads it. Remove in 5.6, with ``draft`` below.
    suggestions: list[ComposerSkill] = Field(default_factory=list, max_length=0)
    commands: list[SlashCommandSpec] = Field(max_length=256)
    command_total: int = Field(ge=0, le=4096)
    commands_truncated: bool
    apps: list[ComposerApp] = Field(default_factory=list, max_length=64)


class ConversationComposerQuery(WireModel):
    draft: str = Field(default="", max_length=16000)
    command_query: str = Field(default="", max_length=180)
    command_limit: int = Field(default=50, ge=1, le=256)


class SettingChangeUndoRequest(WireModel):
    """Undo on a setting step: the step's result message, read again by the server."""

    message_id: str = Field(min_length=1, max_length=256)


class SettingChangeUndoResult(WireModel):
    status: Literal["undone", "changed_since", "unavailable"]
    message: str = Field(max_length=512)


class UsedMemory(WireModel):
    memory_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    # As saved now; empty with saved=False when the memory was deleted since.
    subject: str = Field(max_length=256)
    entity_type: str = Field(max_length=64)
    status: Literal["", "active", "needs_review", "superseded", "archived"]
    saved: bool


class UsedMemoriesView(WireModel):
    """The memories Row-Bot recalled for one reply ("Recalled N memories this turn", G2), from the chat's own record."""

    schema_version: Literal[1]
    message_id: str = Field(min_length=1, max_length=256)
    items: list[UsedMemory] = Field(max_length=64)


class UsedMemoryHoldRequest(WireModel):
    """Hold for review (or its Undo) on one memory a reply used: the reply, read again by the server."""

    message_id: str = Field(min_length=1, max_length=256)
    memory_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]{1,128}$")


class UsedMemoryHoldResult(WireModel):
    # held (waits in Review) · already (it was waiting there) · restored (Undo put it back as it was)
    # · gone (deleted since) · unavailable (changed since, or the Undo window ended)
    status: Literal["held", "already", "restored", "gone", "unavailable"]
    subject: str = Field(max_length=256)
    message: str = Field(max_length=512)


class SavedMemoryForgetRequest(WireModel):
    """Undo on the Remembered chip: the save step's result message, and the memory as the chip showed it."""

    message_id: str = Field(min_length=1, max_length=256)
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")


class SavedMemoryUndoRequest(WireModel):
    """Redo on the Remembered chip: the save step's result message, read again by the server."""

    message_id: str = Field(min_length=1, max_length=256)


class SavedMemoryUndoResult(WireModel):
    # forgotten (Undo deleted it) · restored (Redo put it back) · gone (deleted already) · changed (edited since
    # the chip showed it) · unavailable
    status: Literal["forgotten", "restored", "gone", "changed", "unavailable"]
    subject: str = Field(max_length=256)
    message: str = Field(max_length=512)


class GuideSectionRef(WireModel):
    anchor: str = Field(min_length=1, max_length=200)
    heading: str = Field(max_length=200)


class GuidePageView(WireModel):
    """One of Row-Bot's guides, read from the copy this install ships (offline)."""

    schema_version: Literal[1]
    route: str = Field(min_length=1, max_length=256, pattern=r"^/docs/[A-Za-z0-9/_-]{0,250}$")
    title: str = Field(max_length=200)
    description: str = Field(max_length=1024)
    markdown: str = Field(max_length=200_000)
    # The same page on the docs site, opened only when the person asks.
    web_url: str = Field(max_length=300, pattern=r"^https://row-bot\.ai/docs/[A-Za-z0-9/_-]{0,250}$")
    sections: list[GuideSectionRef] = Field(max_length=200)


class SlashCommandRead(WireModel):
    command_id: Literal["status", "tools", "profiles", "agents", "help"]


class SlashCommandResult(WireModel):
    command_id: Literal["status", "tools", "profiles", "agents", "help"]
    title: str = Field(max_length=128)
    text: str = Field(max_length=16384)


class ConversationModelStatus(WireModel):
    """What the composer's model pill says about the conversation's model."""

    # "checking": Row-Bot hasn't checked this server's model yet, or is checking it. A message can be sent: its
    # turn waits for the check.
    state: Literal["ready", "checking", "unavailable", "missing"]
    reason: str = Field(default="", max_length=256)
    fix: Literal["reconnect", "choose"] | None = None
    # A server the person runs (Ollama, or an endpoint they marked Local/private): its models load on demand
    # and have their own settings. It says nothing about where it is or what it costs.
    local: bool = False
    # Where it runs: "remote" is a server the person connected, called ``server_name``; "cloud" a provider's.
    execution_location: Literal["local", "remote", "cloud", "unknown"] = "unknown"
    server_name: str = Field(default="", max_length=128)
    # Whether images attached here can be seen; None when it cannot be known.
    sees_images: bool | None = None
    # With sees_images false: the custom endpoint whose server doesn't say if the model sees images. Turning on its
    # Vision input lets it. "" when Row-Bot knows the model can't, or a Vision model describes images.
    vision_endpoint_id: str = Field(default="", max_length=128)
    # While the model is unavailable: the backup model that answers this chat's turns instead
    # (#140), so a message can still be sent; "" when none would.
    backup_name: str = Field(default="", max_length=256)


class ConversationDocument(WireModel):
    """A document from Knowledge a chat is pointed at (5.6 H3); its ``documents`` search reads only those."""
    id: OpaqueId
    name: str = Field(max_length=256)
    state: Literal["ready", "reading", "waiting", "failed"]


class ConversationDocuments(WireModel):
    schema_version: Literal[1]
    conversation_id: OpaqueId
    # Pointed at every saved document; ``items`` is then empty.
    all: bool
    items: list[ConversationDocument] = Field(max_length=20)
    limit: int = Field(ge=1, le=20)


class ConversationDocumentsRequest(WireModel):
    """Point the chat at exactly these documents, at all of them, or (neither) at none in particular."""
    document_ids: list[OpaqueId] = Field(default_factory=list, max_length=20)
    all: bool = False


class ConversationWorkspace(WireModel):
    conversation_id: OpaqueId
    revision: Revision
    controls: ConversationControls
    model_status: ConversationModelStatus | None = None
    profiles: list[ProfileChoice] = Field(max_length=256)
    resources: list[ResourceView] = Field(max_length=200)
    writer_status: str = Field(default="", max_length=40)
    actions: list[ActionReadiness] = Field(max_length=6)
    context_usage: ContextUsageView | None = None
    reasoning: ReasoningView | None = None
    composer: ConversationComposer | None = None
    approval: ConversationApprovalView | None = None


class DelegatedRun(WireModel):
    run_id: OpaqueId
    parent_conversation_id: OpaqueId
    child_conversation_id: OpaqueId | None = None
    name: str = Field(max_length=256)
    status: str = Field(max_length=80)
    summary: str = Field(max_length=4096)
    profile_id: str = Field(default="", max_length=256)
    # The step a running helper is on: a tool and its redacted key argument (F16).
    activity: DelegatedStep | None = None
    # The model and reasoning it started with (B386); the conversation's level
    # that its model doesn't offer, when it fell back to the model's default.
    model_ref: str | None = Field(default=None, max_length=120)
    reasoning: str | None = Field(default=None, max_length=120)
    reasoning_not_offered: str | None = Field(default=None, max_length=120)


class DelegatedActivityView(WireModel):
    conversation_id: OpaqueId
    parent_conversation_id: OpaqueId | None = None
    parent_title: str | None = Field(default=None, max_length=256)
    own_run: DelegatedRun | None = None
    items: list[DelegatedRun] = Field(max_length=50)
    next_cursor: str | None = Field(default=None, max_length=2048)
    has_more: bool


class DraftView(WireModel):
    conversation_id: OpaqueId
    revision: str = Field(max_length=128)
    text: str = Field(max_length=200000)
    attachments: list[AttachmentView] = Field(max_length=32)
    # An incognito chat's text from before it stayed in its window: one window may take it (``DraftHandover``).
    waiting: bool = False


class DraftHandoverRequest(WireModel):
    claim: UUID
    # The revision this window now holds; empty asks for the text.
    kept: str = Field(default="", max_length=128)


class DraftHandover(WireModel):
    """``yours``: the text, to keep and confirm; ``taken``: it is this window's alone; ``elsewhere``: another's."""
    conversation_id: OpaqueId
    status: Literal["yours", "taken", "elsewhere", "none"]
    revision: str = Field(max_length=128)
    text: str = Field(max_length=200000)
    attachments: list[AttachmentView] = Field(max_length=32)


class ConversationOpenView(WireModel):
    """Combined response bounded to 2 MiB; history keeps its 100-row/256-KiB bound."""

    conversation: ConversationView
    history: TranscriptPage
    workspace: ConversationWorkspace
    draft: DraftView


class DraftSave(WireModel):
    expected_revision: str = Field(min_length=1, max_length=128)
    text: str = Field(max_length=200000)
    attachment_refs: list[Reference] = Field(max_length=32)


AnswerBlockId = Annotated[str, StringConstraints(pattern=r"^block:[0-9a-f]{24}$")]
AnswerItemId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,96}$")]


class AnswerStateView(WireModel):
    """The person's ticks and sent choices on a chat's answer components (F3); never in the transcript."""
    conversation_id: OpaqueId
    revision: str = Field(max_length=128)
    ticks: dict[AnswerBlockId, dict[AnswerItemId, bool]]
    choices: dict[AnswerBlockId, Annotated[str, StringConstraints(min_length=1, max_length=40)]]
    # What the person entered on each surface: its data model as they left it (generative UI).
    surfaces: dict[AnswerBlockId, dict[str, Any]] = Field(default_factory=dict)


class AnswerStateChange(WireModel):
    """One change: a tick (``item_id`` and ``done``) or the choice a reply button sent (``choice``)."""
    expected_revision: str = Field(min_length=1, max_length=128)
    block_id: AnswerBlockId
    item_id: AnswerItemId | None = None
    done: bool | None = None
    choice: Annotated[str, StringConstraints(min_length=1, max_length=40)] | None = None
    surface_data: dict[str, Any] | None = None


class ResourceChoice(WireModel):
    resource_id: OpaqueId
    kind: Literal["artifact", "workspace"]
    name: str = Field(max_length=256)
    revision: str = Field(max_length=128)
    origin_conversation_id: OpaqueId | None = None
    origin_status: Literal["available", "unassociated", "repair_required"]
    available: bool


class ResourceChoicePage(WireModel):
    items: list[ResourceChoice] = Field(max_length=100)
    next_cursor: Cursor | None = None


class FolderGrantClaim(WireModel):
    """A desktop window's one-use folder reference for a setting (B280)."""

    reference: OpaqueId


class FolderGrantView(WireModel):
    status: Literal["selected", "cancelled", "unavailable"]
    grant_id: OpaqueId | None = None
    name: str | None = Field(default=None, max_length=256)


class DeckTemplateChoice(WireModel):
    id: OpaqueId
    label: str = Field(max_length=256)
    # A template's own canvas, which New design switches to when it is picked.
    canvas: str = Field(default="", max_length=32)


class DeckSetupOptions(WireModel):
    mode: Literal["deck"] = "deck"
    templates: list[DeckTemplateChoice] = Field(max_length=100)
    canvases: list[DeckTemplateChoice] = Field(max_length=20)
    default_template: OpaqueId = "blank_deck"
    default_canvas: str = "16:9"
    default_name: str = Field(max_length=256)
    default_brand: str = Field(max_length=256)


class ArtifactSetupOptions(DeckSetupOptions):
    mode: ArtifactMode = "deck"


class ArtifactPage(WireModel):
    id: OpaqueId
    title: str = Field(max_length=256)
    index: int = Field(ge=0)


class ArtifactPreview(WireModel):
    resource_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    preview_revision: str = Field(max_length=128)
    mode: ArtifactMode
    page_id: OpaqueId
    page_index: int = Field(ge=0)
    page_count: int = Field(ge=1)
    page_title: str = Field(max_length=256)
    canvas_width: int = Field(ge=1, le=16384)
    canvas_height: int = Field(ge=1, le=16384)
    pages: list[ArtifactPage] = Field(max_length=200)
    html: str | None = Field(default=None, max_length=2097152)
    unchanged: bool
    scripts_allowed: bool = False
    font_notice: str = Field(default="", max_length=600)


class ArtifactTextElement(WireModel):
    id: str = Field(min_length=1, max_length=256)
    tag: str = Field(max_length=64)
    text: str = Field(max_length=32768)
    editable: bool


class ArtifactHistoryItem(WireModel):
    id: str = Field(
        min_length=1, max_length=40, pattern=r"^[0-9]{1,20}(\.[0-9]{1,12})?$"
    )
    label: str = Field(max_length=256)
    author: str = Field(max_length=256)
    page_count: int = Field(ge=0)
    available: bool


class ArtifactEditingState(WireModel):
    resource_id: OpaqueId
    resource_revision: str = Field(min_length=1, max_length=128)
    mode: ArtifactMode
    name: str = Field(max_length=256)
    canvas_width: int = Field(ge=1, le=16384)
    canvas_height: int = Field(ge=1, le=16384)
    page_id: OpaqueId
    page_title: str = Field(max_length=256)
    page_notes: str = Field(max_length=32768)
    pages: list[ArtifactPage] = Field(max_length=50)
    page_count: int = Field(ge=0)
    page_next_cursor: str | None = Field(default=None, max_length=2048)
    elements: list[ArtifactTextElement] = Field(max_length=50)
    element_count: int = Field(ge=0)
    element_next_cursor: str | None = Field(default=None, max_length=2048)
    history: list[ArtifactHistoryItem] = Field(max_length=50)
    history_count: int = Field(ge=0)
    history_next_cursor: str | None = Field(default=None, max_length=2048)


class DesignerPaletteItem(WireModel):
    category: Literal["tool", "page", "asset"]
    label: str = Field(max_length=256)
    hint: str = Field(max_length=128)
    identity: str = Field(max_length=128)
    prefill: str = Field(max_length=256)


class DesignerPalette(WireModel):
    resource_id: OpaqueId
    resource_revision: str = Field(max_length=128)
    tools_available: bool
    items: list[DesignerPaletteItem] = Field(max_length=60)
    has_more_matches: bool


class ArtifactLifecycleCapability(WireModel):
    id: Literal[
        "presentation",
        "thumbnails",
        "export.html",
        "export.pdf",
        "export.png",
        "export.pptx",
        "publish.local",
        "publish.remote",
        "share.channel",
        "share.x",
    ]
    label: str = Field(min_length=1, max_length=128)
    state: Literal["ready", "check_on_use", "unavailable"]
    detail: str = Field(max_length=512)
    review_required: bool


class ArtifactLifecycleState(WireModel):
    resource_id: OpaqueId
    resource_revision: str = Field(min_length=1, max_length=128)
    mode: ArtifactMode
    page_count: int = Field(ge=1, le=200)
    capabilities: list[ArtifactLifecycleCapability] = Field(
        min_length=10, max_length=10
    )


class WorkspacePolicy(WireModel):
    execution_mode: Literal["local", "docker"]
    approval_mode: ApprovalLevel
    sandbox_network: Literal["off", "ask", "on"]
    read_only: Literal[True] = True


class WorkspaceDiffStats(WireModel):
    files: int = Field(ge=0)
    additions: int = Field(ge=0)
    deletions: int = Field(ge=0)


class WorkspaceCommandStatus(WireModel):
    label: str = Field(max_length=4096)
    kind: str = Field(max_length=128)
    status: Literal["not_run", "passed", "failed"]
    command: str = Field(default="", max_length=4096)


class WorkspaceProcessStatus(WireModel):
    pid: int = Field(ge=1)
    status: Literal["running", "stopped"]


class WorkspaceTodo(WireModel):
    id: str = Field(max_length=256)
    label: str = Field(max_length=4096)
    status: str = Field(max_length=80)


class WorkspaceProjectNote(WireModel):
    path: str = Field(max_length=256)
    state: Literal[
        "used", "cut", "not_used_injection", "not_used_secret", "not_used_outside", "too_large", "unreadable"
    ]
    characters: int = Field(ge=0)
    used_characters: int = Field(ge=0)


class WorkspaceInspector(WireModel):
    resource_id: OpaqueId
    project_workspace_id: OpaqueId
    execution_workspace_id: OpaqueId
    conversation_id: OpaqueId
    name: str = Field(max_length=256)
    policy: WorkspacePolicy
    snapshot_revision: str = Field(max_length=128)
    status: Literal["ready", "stale", "unavailable"]
    is_git: bool
    branch: str = Field(max_length=1024)
    dirty: bool
    changed_total: int = Field(ge=0)
    diff_stats: WorkspaceDiffStats | None
    commands: list[WorkspaceCommandStatus] = Field(max_length=200)
    processes: list[WorkspaceProcessStatus] = Field(max_length=200)
    todos: list[WorkspaceTodo] = Field(max_length=200)
    error: str = Field(default="", max_length=128)
    project_notes: list[WorkspaceProjectNote] = Field(default_factory=list, max_length=8)
    sandbox_network_note: str = Field(default="", max_length=1024)


class WorkspaceChangedFile(WireModel):
    path: str = Field(max_length=4096)
    status: str = Field(max_length=80)
    additions: int = Field(ge=0)
    deletions: int = Field(ge=0)


class WorkspaceChanges(WireModel):
    items: list[WorkspaceChangedFile] = Field(max_length=100)
    next_cursor: Cursor | None
    snapshot_revision: str = Field(max_length=128)
    total: int = Field(ge=0)


class WorkspaceDirectoryEntry(WireModel):
    name: str = Field(max_length=1024)
    relative_path: str = Field(max_length=4096)
    kind: Literal["file", "directory"]
    previewable: bool


class WorkspaceDirectory(WireModel):
    items: list[WorkspaceDirectoryEntry] = Field(max_length=100)
    next_cursor: Cursor | None
    directory_revision: str = Field(max_length=256)
    excluded: list[str] = Field(max_length=10)


class WorkspaceFile(WireModel):
    status: Literal["text", "binary", "missing", "denied", "stale"]
    relative_path: str = Field(max_length=4096)
    text: str = Field(default="", max_length=65536)
    revision: str = Field(default="", max_length=256)
    next_offset: int | None = Field(default=None, ge=0)
    size_bytes: int = Field(default=0, ge=0)


class WorkspaceDiff(WireModel):
    status: Literal["text", "missing", "denied", "stale", "unavailable"]
    text: str = Field(max_length=65536)
    revision: str = Field(max_length=256)
    next_offset: int | None = Field(default=None, ge=0)
    truncated: bool = False


class WorkspaceChangeSet(WireModel):
    id: str = Field(max_length=256)
    summary: str = Field(max_length=4096)
    reviewed: bool
    reverted: bool
    file_count: int = Field(ge=0)
    undoable: bool = False


class WorkspaceChangeSetPage(WireModel):
    items: list[WorkspaceChangeSet] = Field(max_length=100)
    next_cursor: Cursor | None
    snapshot_revision: str = Field(max_length=128)
    total: int = Field(ge=0)


class WorkspaceChangeSetFile(WireModel):
    path: str = Field(max_length=4096)
    action: str = Field(max_length=128)
    patch: str = Field(default="", max_length=70000)


class WorkspaceChangeSetFiles(WireModel):
    items: list[WorkspaceChangeSetFile] = Field(max_length=100)
    next_cursor: Cursor | None
    snapshot_revision: str = Field(max_length=128)
    total: int = Field(ge=0)
    change_set_id: str = Field(max_length=256)


class Acknowledged(WireModel):
    acknowledged: Literal[True]


class Unsubscribed(WireModel):
    unsubscribed: Literal[True]


class UploadRequest(WireModel):
    conversation_id: OpaqueId
    name: str = Field(min_length=1, max_length=240)
    size_bytes: int = Field(ge=1, le=MAX_ATTACHMENT_BYTES)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    batch_id: UUID


class UploadView(WireModel):
    upload_id: UUID
    size_bytes: int = Field(ge=1, le=MAX_ATTACHMENT_BYTES)
    received_bytes: int = Field(ge=0, le=MAX_ATTACHMENT_BYTES)
    chunk_bytes: Literal[1048576] = 1048576
    expires_in_seconds: int = Field(ge=0, le=1800)


class UploadCompletion(WireModel):
    command_id: UUID


class UploadCancelled(WireModel):
    cancelled: Literal[True]


class DictationCapability(WireModel):
    schema_version: Literal[1] = 1
    browser_dictation_available: bool
    native_capture_available: Literal[False] = False
    reason: Literal["available", "host_unavailable"]
    talk_available: bool = False
    realtime_available: bool = False
    talk_reason: str = Field(default="host_unavailable", max_length=128)
    realtime_reason: str = Field(default="host_unavailable", max_length=128)
    # Read aloud on a reply: "available", or the code saying what it needs (kokoro_model_missing).
    read_aloud_reason: str = Field(default="host_unavailable", max_length=128)
    live_providers: list[LiveVoiceProvider] = Field(default_factory=list, max_length=8)
    # "Hey Row-Bot": "available" in the desktop app on this computer, or why not
    # (not_this_computer, wake_model_missing, host_unavailable).
    wake_reason: str = Field(default="host_unavailable", max_length=128)
    # Whether the person has it on, where it can listen.
    wake_on: bool = False


class DictationStart(WireModel):
    request_id: UUID


class DictationIdentity(WireModel):
    voice_session_id: int = Field(ge=1, le=9007199254740991)
    server_epoch: OpaqueId


class DictationHandle(DictationIdentity):
    lease_id: UUID
    conversation_id: OpaqueId


class DictationSnapshot(WireModel):
    schema_version: Literal[1] = 1
    handle: DictationHandle
    state: Literal[
        "capturing", "receiving", "transcribing", "completed", "stopping", "stopped"
    ]
    quiesced: bool
    expires_in_ms: int = Field(ge=0, le=360000)
    max_audio_bytes: Literal[33554432] = 33554432
    max_utterance_ms: Literal[300000] = 300000


class DictationResult(WireModel):
    snapshot: DictationSnapshot
    utterance_id: UUID
    outcome: Literal["transcribed", "no_speech"]
    text: str = Field(max_length=20000)


class TalkStart(WireModel):
    request_id: UUID
    conversation_revision: Revision
    model_selection: ModelSelection
    write_targets: list[WriteTarget] = Field(max_length=2)
    # Live voice only: the front to talk to (Row-Bot Voice ignores it).
    live_provider: LiveVoiceId = "openai"


class TalkSnapshot(WireModel):
    """A Row-Bot Voice lease; its live states travel over the voice socket."""

    schema_version: Literal[2]
    handle: DictationHandle
    state: Literal["starting", "listening", "stopping", "stopped"]
    quiesced: bool
    expires_in_ms: int = Field(ge=0, le=360000)
    transport: Literal["row_bot_voice"]


class TalkStarted(WireModel):
    snapshot: TalkSnapshot
    # Single use, for the first message on /api/v1/voice/stream.
    ticket: str = Field(min_length=20, max_length=128)
    ticket_expires_in_ms: int = Field(ge=0, le=30000)


class VoiceTicket(WireModel):
    ticket: str = Field(min_length=20, max_length=128)
    expires_in_ms: int = Field(ge=0, le=30000)


class ReadAloudRequest(WireModel):
    """Which part of a saved reply to speak; the reply's words are read on the server, never sent."""

    part: int = Field(ge=0, le=9999)


class RealtimeSnapshot(WireModel):
    schema_version: Literal[1]
    handle: DictationHandle
    state: str = Field(max_length=80)
    quiesced: bool
    expires_in_ms: int = Field(ge=0, le=120000)
    run_id: OpaqueId | None
    transport: LiveVoiceTransport


class RealtimeStart(WireModel):
    snapshot: RealtimeSnapshot
    # OpenAI Realtime: the host exchanges the call's SDP with an ephemeral secret it keeps.
    exchange_available: bool = False
    # Single use, for the first message on /api/v1/voice/live (events, and a relayed front's audio).
    ticket: str = Field(min_length=20, max_length=128)
    ticket_expires_in_ms: int = Field(ge=0, le=60000)


class StreamReset(WireModel):
    snapshot_required: Literal[True] = True
    recovery: Literal["resubscribe"] = "resubscribe"


class LazyContent(WireModel):
    conversation_id: OpaqueId
    content_ref: str = Field(min_length=1, max_length=256)
    checkpoint_revision: str = Field(max_length=128)
    encoding: Literal["base64"]
    media_type: Literal["application/json", "text/plain"]
    data: str = Field(max_length=87384)
    has_more: bool
    next_cursor: Cursor | None


# Apps & Skills: one typed model over the existing owners (row_bot.integrations).
IntegrationKind = Literal["skill", "mcp", "plugin", "builtin"]
AccessPresetId = Literal["read_only", "ask", "full"]
NextActionKind = Literal["connect", "add", "install", "set_up", "continue_setup", "sign_in", "add_key", "install_runtime", "open_app",
                         "turn_on", "fix", "retry", "try", "delete_data", "turn_off", "remove", "update", "none"]
PlanIntent = Literal["connect", "add", "turn_on", "fix", "access", "settings", "sign_in", "turn_off", "remove", "update",
                     "switch"]
# ``first``: a change that uses the account's credits, asked the first time in each chat.
ToolState = Literal["use", "ask", "first", "off"]
ToolOverrides = dict[Annotated[str, StringConstraints(min_length=1, max_length=512)], ToolState]


class CatalogUpdate(WireModel):
    """The last explicit (or scheduled) update of a source that can be updated."""
    state: Literal["never", "updating", "done", "failed"]
    updated_at: float | None
    checked_at: float | None
    error: str = Field(max_length=64)
    entries: int | None = Field(ge=0)


class CatalogSchedule(WireModel):
    enabled: bool
    interval_days: Literal[1, 7, 30]
    # The catalogs to update (ids from GET /integrations/sources); null means every updatable one.
    sources: list[Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,40}$")]] | None = Field(default=None, max_length=32)


class WorkflowTemplateApp(WireModel):
    app_id: str = Field(max_length=80)
    name: str = Field(max_length=160)
    icon: str = Field(max_length=200)
    connected: bool


class WorkflowTemplate(WireModel):
    """A workflow, created switched off and scheduled; never a webhook. Its apps, if it uses any."""
    id: str = Field(pattern=r"^[a-z0-9_]{1,64}$")
    name: str = Field(max_length=160)
    description: str = Field(max_length=512)
    icon: str = Field(max_length=16)
    schedule_label: str = Field(max_length=80)
    apps: list[WorkflowTemplateApp] = Field(min_length=0, max_length=4)


class WorkflowTemplateList(WireModel):
    schema_version: Literal[1]
    items: list[WorkflowTemplate] = Field(max_length=32)


class WorkflowTemplateCreated(WireModel):
    task_id: str = Field(max_length=128)
    name: str = Field(max_length=200)


class SourceLink(WireModel):
    label: str = Field(max_length=80)
    url: str = Field(max_length=512, pattern=r"^https://")


class SourceOptIn(WireModel):
    """A catalog the person turns on themselves (a hosted broker): off by default, and what turning it on means."""
    on: bool
    disclosure: str = Field(max_length=1024)
    links: list[SourceLink] = Field(max_length=4)


class SourceOptInChange(WireModel):
    on: bool


class IntegrationSourceView(WireModel):
    id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    kinds: list[IntegrationKind] = Field(min_length=1, max_length=3)
    label: str = Field(max_length=80)
    access: Literal["local", "snapshot", "public", "unavailable"]
    eligibility: Literal["eligible", "explicit_only", "auth_required", "contract_unresolved", "unsupported"]
    network: Literal["none", "explicit"]
    enabled: bool
    message: str = Field(max_length=512)
    catalog: CatalogUpdate | None = None
    opt_in: SourceOptIn | None = None


class IntegrationSourceList(WireModel):
    schema_version: Literal[1]
    items: list[IntegrationSourceView] = Field(max_length=64)


class AccessPresetView(WireModel):
    id: AccessPresetId
    label: str = Field(max_length=64)
    description: str = Field(max_length=256)
    default: bool


IconId = Annotated[str, StringConstraints(pattern=r"^(si:[a-z0-9]{1,64}|letter:[A-Z0-9]|cached:[0-9a-f]{32})$")]
AppCategory = Literal["productivity", "developer", "data", "design", "communication", "finance", "local_tools"]


class AppRef(WireModel):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")
    name: str = Field(max_length=128)
    publisher: str = Field(max_length=128)
    category: AppCategory
    icon: IconId
    # Published by the app's vendor, by rule (Registry namespace or vendor endpoint), never by name.
    verified: bool
    featured_rank: int | None = Field(default=None, ge=1, le=10000)


class IconLicense(WireModel):
    title: str = Field(max_length=128)
    license: str = Field(max_length=64)
    source: str = Field(max_length=512)
    guidelines: str = Field(default="", max_length=512)


class AppView(AppRef):
    summary: str = Field(max_length=256)
    jobs: list[Annotated[str, StringConstraints(max_length=80)]] = Field(max_length=16)
    example_prompts: list[Annotated[str, StringConstraints(max_length=160)]] = Field(max_length=8)
    variants: list[Literal["hosted_mcp", "local_mcp", "package", "account", "channel", "api_key_tool", "broker"]] = Field(max_length=8)
    auth: Literal["", "oauth", "api_key", "none", "account", "mixed"]
    docs_url: str = Field(max_length=512)
    key_url: str = Field(max_length=512)
    icon_license: IconLicense | None
    # What to know before setting it up, and another app it points to for that.
    note: str = Field(default="", max_length=256)
    see_also: str = Field(default="", pattern=r"^([a-z0-9][a-z0-9-]{0,63})?$")


class AppList(WireModel):
    schema_version: Literal[1]
    items: list[AppView] = Field(max_length=512)


# ``GET /integrations/icons?ids=a,b``: a read, so showing a screen never sends a change.
ICON_IDS = TypeAdapter(Annotated[list[IconId], Field(min_length=1, max_length=64)])


class AppIconData(WireModel):
    id: IconId
    data: str = Field(max_length=360000, pattern=r"^data:image/(svg\+xml|png);base64,[A-Za-z0-9+/]+=*$")
    # A dark single-colour mark: the client inverts it in dark mode.
    mono: bool = False


class IconBatch(WireModel):
    schema_version: Literal[1]
    items: list[AppIconData] = Field(max_length=64)


class IntegrationSignals(WireModel):
    downloads: int | None = Field(default=None, ge=0)
    stars: int | None = Field(default=None, ge=0)
    official: bool = False
    # When its repository was last pushed to (or, without one, its listing updated), in seconds.
    last_activity_at: int | None = Field(default=None, ge=0)


class IntegrationLabelCounts(WireModel):
    official: int = Field(default=0, ge=0)
    reviewed: int = Field(default=0, ge=0)
    built_in: int = Field(default=0, ge=0)
    community: int = Field(default=0, ge=0)


class IntegrationBlocker(WireModel):
    code: str = Field(pattern=r"^[a-z_]{1,64}$")
    severity: Literal["blocking", "info"]
    message: str = Field(max_length=512)
    subject: str = Field(max_length=256)


class IntegrationNextAction(WireModel):
    kind: NextActionKind
    label: str = Field(max_length=64)


class IntegrationUpkeep(WireModel):
    """Whether a server is still kept up, from what ships with Row-Bot. Archived, deprecated and moved ones are never
    suggested; ``no_fixes``: its vendor says it gets no more security fixes."""
    state: Literal["archived", "deprecated", "moved", "early_access"]
    note: str = Field(default="", max_length=256)
    since: str = Field(default="", max_length=10)
    no_fixes: bool = False


class IntegrationEntry(WireModel):
    id: str = Field(min_length=1, max_length=512)
    kind: IntegrationKind
    parent_id: str | None = Field(max_length=512)
    name: str = Field(max_length=256)
    description: str = Field(max_length=2048)
    app: AppRef | None
    icon: IconId
    verified: bool = False
    signals: IntegrationSignals | None = None
    source: str = Field(max_length=80)
    # How it connects, for the card: signs in, takes a key, hosted, or runs on this computer ("" for skills).
    method: Literal["hosted_sign_in", "api_key", "hosted", "local", "built_in", ""] = ""
    # Who stands behind it, by rule: its vendor, Row-Bot's review, Row-Bot itself, or anyone else.
    label: IntegrationLabel = "community"
    # Where a search matched it: its name exactly, every word in a name, or only elsewhere (None: not searched).
    match: Literal["exact", "name", "description"] | None = None
    # Forks of it folded into this result (a fork with more stars than its parent stays apart).
    forks: int = Field(default=0, ge=0)
    publisher: str = Field(max_length=160)
    # A community listing named after a vendor it doesn't belong to: that vendor's name ("Not made by Spotify").
    not_made_by: str = Field(default="", max_length=128)
    upkeep: IntegrationUpkeep | None = None
    version: str = Field(max_length=128)
    installed: bool
    enabled: bool
    required: bool = True
    account_label: str = Field(max_length=128)
    account_unchecked: bool = False
    compatibility: Literal["supported", "partial", "unsupported", "not_inspected"]
    evidence: Literal["listed", "inspected"]
    tested_with_row_bot: bool
    lifecycle: Literal["available", "installed", "off", "data_retained"]
    readiness: Literal["ready", "needs_setup", "needs_sign_in", "needs_key", "needs_runtime", "needs_app", "working", "attention"] | None
    blockers: list[IntegrationBlocker] = Field(max_length=64)
    next_action: IntegrationNextAction
    attributions: list[IntegrationAttribution] = Field(max_length=512)
    children: list[IntegrationEntry] = Field(max_length=256)


class IntegrationEntryPage(WireModel):
    schema_version: Literal[1]
    revision: str = Field(pattern=r"^[0-9a-f]{64}$")
    items: list[IntegrationEntry] = Field(max_length=96)
    total: int = Field(ge=0)
    next_cursor: str | None = Field(max_length=256)
    sources: list[IntegrationSourceStatus] = Field(max_length=64)
    # Placeholder, test and duplicate records left out; "Show all results" brings them back.
    hidden: int = Field(default=0, ge=0)
    # The first result, when it is good enough to lead as the best match; and results by label.
    best_match_id: str | None = Field(default=None, max_length=512)
    label_counts: IntegrationLabelCounts = Field(default_factory=IntegrationLabelCounts)


class PlanInput(WireModel):
    key: str = Field(max_length=128)
    label: str = Field(max_length=128)
    secret: bool
    required: bool
    target: Literal["header", "env", "argument", "url_variable"]
    name: str = Field(max_length=128)
    template: str = Field(max_length=256)
    default: str = Field(max_length=1024)
    choices: list[str] = Field(max_length=64)
    # What each choice is called ("EU"), in the same order; empty when the choices read well themselves.
    choice_labels: list[str] = Field(default_factory=list, max_length=64)
    help_url: str = Field(max_length=2048)
    description: str = Field(default="", max_length=512)
    format: Literal["string", "number", "boolean", "filepath"] = "string"
    # A key already in the system keychain: left blank, it is kept. Its value is never sent.
    saved: bool = False


class PlanDeviceCode(WireModel):
    """A code to enter on the service's own page, on any device (RFC 8628)."""

    user_code: str = Field(min_length=1, max_length=64)
    verification_uri: str = Field(min_length=1, max_length=2048)
    # The same page with the code filled in, when the service offers one.
    verification_uri_complete: str = Field(default="", max_length=2048)


class PlanSignIn(WireModel):
    method: Literal["oauth_dcr", "oauth_cimd", "oauth_preregistered", "oauth_client", "api_key"]
    authorization_url: str | None = Field(default=None, max_length=8192)
    # How the sign-in's answer comes back: this computer's browser or Row-Bot's public address return by
    # themselves; "paste" asks for the address another device's browser ends on; "device" shows a code.
    delivery: Literal["this_computer", "public", "paste", "device"] = "this_computer"
    # While it waits: seconds its link or code still works, by Row-Bot's clock.
    expires_in: int | None = Field(default=None, ge=0, le=3600)
    # Its answer came and it is finishing (a pasted address was accepted).
    received: bool = False
    device: PlanDeviceCode | None = None


class PlanRuntime(WireModel):
    id: Literal["node", "uv", "npm_package", "pypi_package", "oci_image", "mcpb", "docker", "playwright-chrome", "other"]
    label: str = Field(max_length=96)


class PlanReviewItem(WireModel):
    name: str = Field(max_length=256)
    version: str = Field(max_length=128)
    integrity: str = Field(max_length=128)


class PlanReview(WireModel):
    """What a step found that nobody could know before it ran (exact packages and their checksums, or
    what a recipe runs): shown in place, and the step continues only with this digest."""
    summary: str = Field(max_length=256)
    lines: list[Annotated[str, StringConstraints(max_length=256)]] = Field(max_length=8)
    items: list[PlanReviewItem] = Field(max_length=200)
    # How many there are, when ITEMS leaves some out.
    total: int | None = Field(default=None, ge=0)
    digest: str = Field(max_length=80)


class PlanLocalApp(WireModel):
    label: str = Field(max_length=256)
    help_url: str = Field(max_length=2048)


class PlanTool(WireModel):
    name: str = Field(max_length=256)
    title: str = Field(max_length=128)
    description: str = Field(default="", max_length=512)
    # ``spends``: it uses the account's credits and does nothing more, so it asks the first time in each chat.
    effect: Literal["read_only", "mutation", "interaction", "unknown", "spends"]
    state: ToolState
    # It uses the account's credits, also when it changes something as well.
    uses_credits: bool = False
    # Its app's sign-in was made to look things up and doesn't cover it: allowing it signs in once more.
    beyond_sign_in: bool = False
    # Destructive, high impact or unknown: it asks every time, whatever the preset.
    always_asks: bool = True
    # It shows an interactive view in chat (MCP Apps); ``view_only``: only that view calls it.
    view: bool = False
    view_only: bool = False


class PlanAccess(WireModel):
    preset: Literal["read_only", "ask", "full", "custom"]
    tools: list[PlanTool] = Field(max_length=256)
    tools_digest: str = Field(max_length=64)
    # One line when Row-Bot has its own tools for the same job; presets apply as for any app.
    note: str = Field(default="", max_length=256)
    # Its sign-in was made to look things up only: allowing changes signs in once more (from its Access).
    limited: bool = False
    # It has its access already and keeps it: what that is, from its tools as they are, and which are new or changed.
    keeps: str = Field(default="", max_length=300)


class PlanStep(WireModel):
    id: str = Field(pattern=r"^[a-z_]{1,32}[0-9]{0,2}$")
    type: Literal["consent", "inputs", "runtime", "local_app_check", "sign_in", "allow_changes", "test", "access", "enable"]
    state: Literal["pending", "running", "waiting", "done", "skipped", "failed", "unsupported"]
    title: str = Field(max_length=256)
    message: str = Field(max_length=512)
    inputs: list[PlanInput] | None = Field(default=None, max_length=32)
    sign_in: PlanSignIn | None = None
    runtime: PlanRuntime | None = None
    local_app: PlanLocalApp | None = None
    access: PlanAccess | None = None
    review: PlanReview | None = None
    # A failed connection: what its program last wrote, secrets masked (F22).
    log: list[str] = Field(default_factory=list, max_length=40)
    # A key typed here goes to a plain http:// address beyond this computer and its network, unencrypted.
    plain_http: bool = False
    # It is under way and can be stopped (its package is installing, or its files are being checked).
    can_stop: bool = False


class PlanPermission(WireModel):
    """One thing an app's sign-in can allow, in the words of its reviewed way."""

    name: str = Field(max_length=256)
    label: str = Field(max_length=128)
    # ``account``: only about signing in (who you are, staying signed in), so it lets the app read nothing.
    kind: Literal["reads", "changes", "spends", "account"]


class AppPermission(WireModel):
    name: str = Field(max_length=256)
    label: str = Field(max_length=128)


class PlanSignedIn(WireModel):
    """A sign-in saved before setup finished: what the service allowed, and whether it only looks things up."""

    allowed: list[AppPermission] = Field(max_length=200)
    limited: bool


class PlanSignedBefore(WireModel):
    """What the person chose for the sign-in that ended: signing in again starts from it, never from less."""

    reads_only: bool
    spends: list[str] = Field(max_length=64)


class PlanConsent(WireModel):
    destinations: list[str] = Field(max_length=16)
    runs_locally: bool
    downloads: list[str] = Field(max_length=16)
    access_preset: AccessPresetId
    turns_on_mcp: bool = False
    turns_on_chats: bool = False  # Also lets chats use apps: half of "Use apps" (B308).
    # Remove only: also delete saved keys and data.
    cleanup: bool = False
    permissions: list[PlanPermission] = Field(default_factory=list, max_length=64)
    # Its reviewed way says its main job is making things: the sheet opens with every use of credits ticked.
    makes: bool = False
    # Signed in already: what to allow was chosen then, so the sheet shows it instead of asking.
    signed_in: PlanSignedIn | None = None
    signed_before: PlanSignedBefore | None = None
    # Adding a server that is no longer kept up: why not to. Its button says "Install anyway".
    warning: str = Field(default="", max_length=256)
    # Switch only: the old connection, removed with its saved key once the new one is connected.
    replaces: str = Field(default="", max_length=256)


class PlanBlockedBy(WireModel):
    """The app whose unfinished setup or sign-in this one has to wait for."""

    item_id: str = Field(max_length=512)
    name: str = Field(max_length=128)


class InstallPlan(WireModel):
    schema_version: Literal[1]
    plan_id: UUID | None
    item_id: str = Field(max_length=512)
    # Once a catalog entry is set up: the id of the installed item it became.
    installed_id: str = Field(default="", max_length=512)
    kind: IntegrationKind
    name: str = Field(max_length=256)
    intent: PlanIntent
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    state: Literal["ready", "running", "paused", "completed", "failed", "cancelled", "uncertain", "expired"]
    pause: Literal["sign_in", "inputs", "access", "digest_changed", "resume"] | None
    current_step: str | None = Field(max_length=32)
    steps: list[PlanStep] = Field(min_length=1, max_length=16)
    consent: PlanConsent
    supported: bool
    unsupported_reason: str = Field(max_length=512)
    message: str = Field(max_length=512)
    blocked_by: PlanBlockedBy | None = None
    next_action: IntegrationNextAction
    consent_token: str = Field(default="", max_length=256)


class IntegrationFile(WireModel):
    path: str = Field(max_length=256)
    size_bytes: int = Field(ge=0)
    executable: bool


class IntegrationRequirement(WireModel):
    label: str = Field(max_length=96)
    available: bool


class IntegrationSuccessor(WireModel):
    """What replaces an ended way: Switch sets it up, or opens the one already set up."""
    id: str = Field(min_length=1, max_length=512)
    name: str = Field(max_length=256)
    method: Literal["hosted_sign_in", "api_key", "hosted", "local", "", "built_in"]
    installed: bool
    ready: bool


class IntegrationWay(WireModel):
    """One way to connect an app (a hosted endpoint, a local package, an account...), from local catalogs."""
    id: str = Field(min_length=1, max_length=512)
    name: str = Field(max_length=256)
    method: Literal["hosted_sign_in", "api_key", "hosted", "local", "", "built_in"]
    verified: bool
    label: IntegrationLabel = "community"
    publisher: str = Field(max_length=160)
    supported: bool
    recommended: bool = False
    upkeep: IntegrationUpkeep | None = None


class AppPermissions(WireModel):
    """What its sign-in was given, and what it asked for and wasn't: scope names and their words, never a token."""
    allowed: list[AppPermission] = Field(max_length=200)
    not_allowed: list[AppPermission] = Field(max_length=200)
    # The access chosen for it needs something that's missing; an app that only looks things up needs no changes.
    needed: bool = True


class AppViewsAbout(WireModel):
    on: bool
    everywhere: bool


class IntegrationAbout(WireModel):
    """What a detail page shows beyond the card. Identifiers appear only under Details."""
    license: str = Field(max_length=256)
    source_url: str = Field(max_length=2048)
    pin: str = Field(max_length=128)
    identifier: str = Field(max_length=512)
    destination: str = Field(max_length=2048)
    runs_locally: bool
    saved_key: bool
    signs_in: bool
    signed_in: bool
    requirements: list[IntegrationRequirement] = Field(max_length=16)
    access: PlanAccess | None
    # None: not signed in, the service named no permissions, or an earlier Row-Bot signed in.
    permissions: AppPermissions | None = None
    package: str = Field(max_length=256)
    files: list[IntegrationFile] = Field(max_length=100)
    profiles: list[Annotated[str, StringConstraints(max_length=80)]] = Field(max_length=32)
    # Changes this item supports, for its menu.
    actions: list[Literal["turn_off", "update", "remove"]] = Field(max_length=3)
    # What replaces it, when it is no longer kept up and Row-Bot can set that up.
    successor: IntegrationSuccessor | None = None
    # Every way to connect its app, recommended first.
    ways: list[IntegrationWay] = Field(default_factory=list, max_length=24)
    # Its declared settings and keys as they are now (a key only as saved or not), changed through a `settings` plan.
    settings: list[PlanInput] = Field(default_factory=list, max_length=32)
    # A key among its settings goes to a plain http:// address beyond this computer and its network, unencrypted.
    plain_http: bool = False
    # An app that shows views in chat (MCP Apps): whether they show for it, and whether views are on at all.
    views: AppViewsAbout | None = None


class IntegrationDetail(WireModel):
    entry: IntegrationEntry
    plan: InstallPlan | None
    about: IntegrationAbout


class IntegrationResolveRequest(WireModel):
    reference: str = Field(min_length=1, max_length=2048)
    kind: Literal["", "mcp", "skill", "plugin"] = ""


class IntegrationSettleRequest(WireModel):
    item_id: str = Field(min_length=1, max_length=512)


class PlanStartRequest(WireModel):
    plan_id: UUID
    item_id: str = Field(min_length=1, max_length=512)
    revision: str = Field(default="", max_length=64)
    intent: PlanIntent | Literal[""] = ""
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    consent_token: str = Field(min_length=1, max_length=256)
    preset: AccessPresetId | Literal[""] = ""
    inputs: dict[Annotated[str, StringConstraints(max_length=128)], Annotated[str, StringConstraints(max_length=16384)]] = Field(
        default_factory=dict, max_length=16)
    tools_digest: str = Field(default="", max_length=64)
    overrides: ToolOverrides = Field(default_factory=dict, max_length=256)
    # Looking things up only: the permissions that use credits the person ticked as well, by name.
    spends: list[Annotated[str, StringConstraints(min_length=1, max_length=256)]] = Field(default_factory=list, max_length=64)
    cleanup: bool = False


class PlanSignInRequest(WireModel):
    """The address another device's browser ended on after signing in, pasted back to finish the sign-in."""

    address: str = Field(min_length=1, max_length=8192)


class PlanContinueRequest(WireModel):
    preset: AccessPresetId | Literal[""] = ""
    inputs: dict[Annotated[str, StringConstraints(max_length=128)], Annotated[str, StringConstraints(max_length=16384)]] = Field(
        default_factory=dict, max_length=16)
    tools_digest: str = Field(default="", max_length=64)
    # The digest of what the person just reviewed in place (a step's review), so a changed review can't continue.
    review_digest: str = Field(default="", max_length=80)
    overrides: ToolOverrides | None = Field(default=None, max_length=256)


class PlanReviewRequest(WireModel):
    item_id: str = Field(min_length=1, max_length=512)
    revision: str = Field(default="", max_length=64)
    intent: PlanIntent | Literal[""] = ""
    cleanup: bool = False


# ── Payments (preview): Settings › Payments ──────────────────────────────────

PaymentStatus = Literal["quoted", "approved", "credential_requested", "submitting", "paid", "failed", "unsure",
                        "blocked", "cancelled"]
PaymentAmount = Annotated[str, StringConstraints(pattern=r"^\d{1,9}(\.\d{1,3})?$")]
PaymentHost = Annotated[str, StringConstraints(min_length=1, max_length=253)]


class PaymentsLinkView(WireModel):
    """Link on this computer: "missing" (no link-cli), "signed_out" or "signed_in"; always test mode in 5.5."""

    state: Literal["missing", "signed_out", "signed_in"]
    words: str = Field(max_length=400)
    install: str = Field(max_length=120)
    regions: str = Field(max_length=120)
    test_mode: str = Field(max_length=200)


class PaymentsAllowanceView(WireModel):
    allowance_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    payee_host: PaymentHost
    per_payment: str = Field(max_length=40)
    per_month: str = Field(max_length=40)
    used_this_month: str = Field(max_length=40)
    ends_at: float
    paused: bool
    ended: bool


class PaymentsRecordView(WireModel):
    """One payment and why it ended; the shop's order number, never a card."""

    payment_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    payee_host: PaymentHost
    total: str = Field(max_length=40)
    status: PaymentStatus
    reason: str = Field(max_length=300)
    way: str = Field(max_length=40)
    reference: str = Field(max_length=120)
    at: float


class PaymentsView(WireModel):
    """Settings › Payments. ``available`` is false in a build without the Payments preview."""

    schema_version: Literal[1]
    available: bool
    enabled: bool
    paused: bool
    # A decimal in ``currency`` ("" until the person sets one).
    monthly_limit: str = Field(max_length=16)
    currency: str = Field(pattern=r"^([A-Z]{3})?$")
    spent_this_month: str = Field(max_length=40)
    # The part of it Row-Bot can't tell went through ("" when none): counted, and said so.
    unconfirmed_this_month: str = Field(max_length=40)
    never_pay: list[PaymentHost] = Field(max_length=100)
    link_on: bool
    link: PaymentsLinkView | None
    allowances: list[PaymentsAllowanceView] = Field(max_length=200)
    recent: list[PaymentsRecordView] = Field(max_length=50)


class PaymentsSettingsChange(WireModel):
    """A change to some of the settings; what is left out stays as it is."""

    enabled: bool | None = None
    monthly_limit: PaymentAmount | None = None
    currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")
    never_pay: list[PaymentHost] | None = Field(default=None, max_length=100)
    link: bool | None = None


class PaymentsPause(WireModel):
    paused: bool


class PaymentsAllowanceWrite(WireModel):
    """An allowance the person makes: one payee, a cap a payment and a month, for some days (a year at most)."""

    payee_host: PaymentHost
    per_payment: PaymentAmount
    per_month: PaymentAmount
    days: int = Field(ge=1, le=366)


class PaymentsLinkSignIn(WireModel):
    """Link's own sign-in page and the phrase to check there, or why it couldn't start."""

    url: str = Field(max_length=500)
    phrase: str = Field(max_length=64)
    problem: str = Field(max_length=300)
