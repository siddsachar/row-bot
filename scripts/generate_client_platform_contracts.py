"""Generate v1 schemas and TypeScript from Python DTOs, without dependencies.

Run with the already locked Python environment. --check never writes output.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from row_bot.api.v1 import schemas  # noqa: E402 -- load checkout source after path bootstrap

MODELS = {name: getattr(schemas, name) for name in (
    "WorkflowTemplateApp", "WorkflowTemplate", "WorkflowTemplateList", "WorkflowTemplateCreated",
    "SourceLink", "SourceOptIn", "SourceOptInChange", "IntegrationSourceView", "IntegrationSourceList", "CatalogUpdate", "CatalogSchedule", "AccessPresetView",
    "AppRef", "AppView", "AppList", "AppViewRenderRequest", "AppViewTool", "AppViewRender", "AppViewToolCall",
    "AppViewToolResult", "AppViewSettings", "AppViewAppSetting", "AppIconData", "IconBatch", "IconLicense", "IntegrationSignals", "IntegrationLabelCounts", "IntegrationBlocker",
    "IntegrationNextAction", "IntegrationEntry", "IntegrationEntryPage", "PlanInput", "PlanDeviceCode", "PlanSignIn", "PlanRuntime", "PlanReviewItem",
    "PlanReview", "PlanLocalApp",
    "PlanTool", "PlanAccess", "PlanStep", "PlanConsent", "InstallPlan", "IntegrationDetail", "PlanReviewRequest",
    "PlanStartRequest", "PlanContinueRequest", "PlanSignInRequest", "IntegrationAbout", "IntegrationFile", "IntegrationRequirement", "IntegrationWay",
    "IntegrationResolveRequest", "IntegrationSettleRequest",
    "IntegrationAttribution", "IntegrationSourceStatus", "IntegrationSearchRequest",
    "Command", "Event", "Handshake", "Problem", "Outcome", "ResourceBinding",
    "PreviewContract", "CommandReceipt", "AttachmentView", "AttachmentFitRequest", "AttachmentCut", "AttachmentFitView", "SessionProof",
    "ConversationView", "ConversationPage", "ConversationActionSnapshot", "ConversationActionReviewRequest",
    "ConversationActionReview", "ConversationActionCommand", "ConversationActionReceipt",
    "BrowserTab", "BrowserPaneState", "BrowserFrame", "BrowserInputEvent", "BrowserInput", "BrowserInputResult",
    "BrowserPaneAction", "BrowserSite", "BrowserSitePage", "BrowserSitesClear", "BrowserSitesCleared",
    "BrowserDemoSummary", "BrowserDemoStep", "BrowserDemoView", "BrowserDemoNarration", "BrowserDemoPage",
    "BrowserDemoAlways",
    "ComputerUseSnapshot", "ComputerUsePreview", "ComputerUseCommand", "ComputerUseReceipt", "PresenceEvent",
    "Snapshot", "TranscriptPage", "SubscriptionView",
    "EventPage", "Choices", "HandshakeView", "ApprovalView", "ResourceView", "Acknowledgement",
    "Acknowledged", "Unsubscribed", "UploadRequest", "UploadView", "UploadCompletion", "UploadCancelled",
    "NativeBootstrapView", "NativeAttestationRequest", "NativeAttestationView",
    "NativeGrantRequest", "NativeRevocationView", "NativeSelectionCompleteRequest", "NativeSelectionView",
    "NativeTerminalOpenRequest", "NativeTerminalExternalRequest", "NativeTerminalView", "NativeTerminalInput",
    "NativeTerminalResize",
    "NativeTerminalFrame", "NativeTerminalOutput", "NativeTerminalChanged", "NativeTerminalClosed",
    "StreamReset", "LazyContent", "SearchPage", "ConversationWorkspace", "ConversationComposer", "ConversationComposerQuery", "SlashCommandRead", "SlashCommandResult", "SettingChangeUndoRequest", "SettingChangeUndoResult", "SavedMemoryForgetRequest", "SavedMemoryUndoRequest", "SavedMemoryUndoResult", "UsedMemory", "UsedMemoriesView", "UsedMemoryHoldRequest", "UsedMemoryHoldResult", "GuidePageView", "ResourceChoicePage",
    "DelegatedRun", "DelegatedActivityView",
    "ContextUsageView", "ConversationOpenView", "ProviderStatusSnapshot", "ProviderLiveSnapshot", "ProviderCatalogRefresh", "ProviderRuntimeProbe", "ClaudeCodeInstallRequest", "ClaudeCodeInstallState", "ClaudeSignInOpenRequest", "ClaudeSignInView", "ClaudeSignInOutput", "CachedModelPage", "ModelsSettingsState", "ModelSurfaceMutation", "ModelContextMutation", "LocalModelContextChoice", "LocalModelContextSettings", "LocalModelThinkingSettings", "LocalModelReplyLimitSettings", "LocalModelSamplingValues", "LocalModelSamplingCard", "LocalModelSamplingSettings", "LocalModelSettingsView", "LocalModelSettingsMutation", "LocalModelReloadRequest", "ModelVisibilityMutation", "ModelVisibilityState", "ModelCheckRequest", "ModelCheckState", "AgentRuntimeSettingsState", "ModelCatalogSummary", "ModelCameraList", "TaskSummaryPage", "TaskDeliverySnapshot", "ToolCatalogPage",
    "SettingsSnapshot", "SettingsMutationRequest", "SettingsMutationReview", "SettingsMutationCommand", "SettingsMutationReceipt", "TrackerEntryPage", "GitHubAccessSnapshot", "GitHubAccessCommand", "GitHubAccessReceipt", "AccountAuthSnapshot", "AccountAuthCommand", "AccountAuthReceipt",
    "EntitySummaryPage", "KnowledgeEntityDetail", "KnowledgeMemoryProvenance", "KnowledgeEarlierText", "KnowledgeEarlierRequest", "KnowledgeEarlierResult", "KnowledgeUnaskedChanges", "KnowledgeUnaskedRequest", "KnowledgeUnaskedResult", "KnowledgeRecallPage", "KnowledgeMemoryChangePage", "DocumentSummaryPage", "DocumentDetail", "DocumentPassage", "TaskEditableFields", "TaskEditorSnapshot", "TaskSaveResult",
    "TaskSettingsFields", "TaskSettingsSnapshot", "ProviderSettingsSnapshot",
    "ProviderCredentialState", "ProviderSettingsReviewRequest", "ProviderSettingsReview", "ProviderSettingsReceipt",
    "ProviderEndpointFields", "ProviderEndpointSnapshot", "ProviderConfigurationPage",
    "ProviderConfigurationReviewRequest", "ProviderConfigurationReview", "ProviderConfigurationReceipt",
    "DefaultModelReviewRequest", "DefaultModelReview", "DefaultModelReceipt",
    "McpConfigurationPage", "McpConfigurationReviewRequest", "McpConfigurationReview", "McpConfigurationOutcome",
    "McpRuntimeReviewRequest", "McpRuntimeReview", "McpRuntimeOutcome",
    "McpPolicyPage", "McpPolicyRequest", "McpPolicyReview",
    "McpChatState", "McpChatReviewRequest", "McpChatReview", "McpChatOutcome",
    "ProblemLink", "AttentionProblem", "AttentionUpdate", "AttentionSnapshot", "MemoryNoticeDismissed", "WorkflowFailureDismissed", "PendingApproval", "PendingApprovalPage",
    "ScheduledPost", "ScheduledPostPage", "ScheduledPostCancelled", "ScheduledPostRetry", "ScheduledPostRetried",
    "ScheduledPostEdited", "XPostEdit",
    "RuntimeInstallationSnapshot", "RuntimeInstallationReviewRequest", "RuntimeInstallationReview", "RuntimeInstallationReceipt",
    "DocumentQueuePage", "DocumentControlReviewRequest", "DocumentControlReview", "DocumentControlReceipt",
    "DocumentUploadReviewRequest", "DocumentUploadReview", "DocumentUploadReceipt",
    "DocumentProcessingReviewRequest", "DocumentProcessingReview", "DocumentProcessingReceipt",
    "DocumentKeepReviewRequest", "DocumentKeepReview", "DocumentKeepReceipt",
    "WikiStatus", "WikiArticlePage", "WikiArticle", "WikiReviewRequest", "WikiReview", "WikiReceipt", "WikiOpenFolderResult", "WikiCopies",
    "WikiKeptNoteDeleted",
    "ChannelPage", "ChannelActionRequest", "ChannelActionReview", "ChannelReceipt", "ChannelLink",
    "PluginCatalogPage", "PluginDetail", "PluginReviewRequest", "PluginReview", "PluginReceipt",
    "SkillPage", "SkillDetail", "SkillProposalPage", "SkillReviewRequest", "SkillReview", "SkillReceipt",
    "GoalPage", "GoalDetail", "GoalCommandPayload", "GoalReview", "GoalReceipt",
    "ProfilePage", "ProfileDetail", "ProfileInstructions", "ProfileCommandPayload", "ProfileReview", "ProfileReceipt",
    "DeveloperRepositorySnapshot", "DeveloperRepositoryReviewRequest", "DeveloperRepositoryReview", "DeveloperRepositoryReceipt",
    "CustomToolSnapshot", "CustomToolCommand", "CustomToolReceipt",
    "CustomToolLibrary", "CustomToolLibraryCommand", "CustomToolLibraryReceipt",
    "DataBackupState", "DataBackupCommand", "DataBackupReceipt", "DataRestoreReview",
    "DataBackupUploadRequest", "DataBackupUploadView",
    "DownloadsMoveView", "ProjectsPythonView", "DownloadsLocationView", "DownloadsMoveRequest", "DownloadsMovePlan",
    "StorageAreaView", "StorageRestoredDamage", "StorageView", "StorageFreeUpItem", "StorageHeldItem", "StorageRemovedCopy", "StorageFreeUp",
    "StorageRemovedRequest",
    "StorageHeldRequest", "StorageOpenResult",
    "MemoryImportModel", "MemoryImportSource", "MemoryImportReceipt", "MemoryImportWaiting", "MemoryImportSources",
    "MemoryImportRequest",
    "MemoryImportFileRequest", "MemoryImportFileView", "MemoryImportText", "MemoryImportJob", "MemoryImportBatch",
    "MemoryImportCandidatePage", "MemoryImportPreviewRequest", "MemoryImportPreview", "MemoryImportApply",
    "MemoryImportUndo",
    "MemoryReviewReceipt", "MemoryReviewOverview", "MemoryReviewRequest", "MemoryReviewCancel", "MemoryReviewRun",
    "MemoryReviewProposals", "MemoryReviewApply", "MemoryReviewUndo",
    "InsightsSnapshot", "InsightCommand", "InsightReceipt",
    "LearningSnapshot", "LearningTraining", "LearningDownload", "LearningHardware", "LearningModelSearch", "LearningConversation", "LearningLessonPage", "LearningCommand", "LearningReceipt", "LearningVersionDetails",
    "KnowledgeEditorState", "KnowledgeReviewRequest", "KnowledgeReview", "KnowledgeReceipt",
    "KnowledgeGraphSnapshot", "BackgroundProcessView", "BackgroundProcessPage", "BackgroundProcessOutput", "RecordingView", "RecordingPage", "VideoEditView", "VideoEditPage", "VideoScene", "VideoSceneWrite", "VideoVersionView", "VideoBrand", "AppearancePreference", "VideoExportView", "RowBotSandboxView", "RowBotSandboxPage", "WatchWorkflowDraft", "WatchView", "WaitView", "WaitPage", "WatchCreate", "WatchControl", "ProactiveAction", "ProactiveMomentView", "ProactiveMomentPage", "ProactiveEvidence", "ProactiveActivityEntry", "ProactiveMomentDetail", "ProactiveFeedback", "ProactiveActivityPage", "ProactiveLevelView", "ProactiveSourceView", "ProactiveKindView", "ProactiveRuleView", "ProactiveSettingsView", "ProactiveSettingsChange", "ProactiveRuleWrite", "ProactiveDraftView", "ProactiveDraftPage", "ProactiveBoundary", "ProactiveBoundaryNoted", "ProactiveKindCounts", "ProactiveDraftSendCard", "ProactiveDraftEdit", "ProactiveDraftSendAnswer", "ProactiveDraftSendOutcome", "ProactivePreviewItem", "ProactivePreviewLevel", "ProactivePreview", "RowBotSandboxCreate", "RowBotSandboxLink", "RowBotSandboxDiagnostics", "RowBotSandboxItem", "RowBotSandboxItems", "RowBotSandboxBring", "RowBotSandboxBrought", "RowBotSandboxKeepRequest", "RowBotSandboxKeepView", "VideoProjectExport", "VideoProjectView", "VideoProjectChange", "VideoProjectRestore", "VideoProjectStop", "VideoProjectMake", "VideoSceneApproval", "DeliveryView", "DeliveryPage", "PageDecisionView", "PageView", "PagePage", "MediaItem", "MediaPage", "MediaTagsWrite", "MediaTags", "OutputVersionView", "OutputView", "OutputCounts", "OutputPage", "ChatFileRef", "ChatFileDeletePlan", "DeletedChatFile", "ChatFileUndo", "ChatFileDeleteResult", "PageTheme", "PageFrameRequest", "PageFrame", "AttachmentFrame", "PageStateWrite", "PageDecisionWrite", "WorkspaceFolderPage", "SandboxJobView", "SandboxJobPage", "SandboxStatusView", "SandboxStartPayload", "LocalAddressGrantView", "LocalAddressPage", "MonitorSnapshot", "MonitorLogs", "SystemDiagnosis", "SystemDiagnosisSettings", "DiagnosticsCopy", "InstallCountSnapshot", "InstallCountChoice", "InstallCountDeletion", "UpdateRelease", "UpdateEngineView", "UpdateHostRequest", "UpdateHostView", "UpdateHeldBack", "UpdateSnapshot", "UpdateCommand", "UpdateReceipt", "MigrationScanRequest", "MigrationSource", "KeptKey", "KeptKeys", "KeptKeyRequest", "MigrationSources", "MigrationPreviewSummary", "MigrationPreviewItem", "MigrationPreview", "MigrationApplyReviewRequest", "MigrationApplyReview", "MigrationApplyCommand", "MigrationFailedItem", "MigrationReplacedKey", "MigrationKeyRestoreRequest", "MigrationApplyReceipt", "OnboardingSnapshot", "OnboardingCommand", "OnboardingReceipt", "LocalRuntimeSnapshot", "LocalModelRuntimeView", "LocalModelInstallRequest", "LocalModelRemoveRequest", "SettingsDownloadsView", "SearchHealthView", "KnowledgeAtAGlance", "SpeechModelsView", "SpeechModelInstallRequest", "SpeechModelRemoveRequest", "LocalServersSnapshot", "LocalServerConnectRequest", "LocalServerConnection", "ModelTestResult", "ProviderKeyCheckRequest", "ProviderKeyCheck", "DreamRunRequest", "DreamRunReview", "DreamRunCommand", "DreamRunReceipt", "PaymentsLinkView", "PaymentsAllowanceView", "PaymentsRecordView", "PaymentsView", "PaymentsSettingsChange", "PaymentsPause", "PaymentsAllowanceWrite", "PaymentsLinkSignIn",
    "KnowledgeMaintenanceRequest", "KnowledgeMaintenanceReview", "KnowledgeMaintenanceCommand", "KnowledgeMaintenanceReceipt", "KnowledgeForgetUndoReceipt", "KnowledgeForgetCopies", "KnowledgeForgetCopyReview", "KnowledgeForgetCopyDeleted",
    "KnowledgeRelationPage", "KnowledgeRelationReviewRequest", "KnowledgeRelationReview", "KnowledgeRelationReceipt",
    "SubscriptionAccountsSnapshot", "SubscriptionFlowSnapshot", "SubscriptionActionReview",
    "SubscriptionActionRequest", "SubscriptionActionResult", "SubscriptionActionReceipt", "SubscriptionQuiescence", "OpenRouterSignIn", "TraceEngineSignIn",
    "SubscriptionOptionsSnapshot", "SubscriptionOptionsReview",
    "SubscriptionOptionsRequest", "SubscriptionOptionsResult", "SubscriptionOptionsReceipt",
    "SubscriptionProbeResult", "SubscriptionProbeSnapshot", "SubscriptionProbeRequest", "SubscriptionProbeReview", "SubscriptionProbeState",
    "BuddySnapshot", "BuddyPack", "BuddyPackPage", "BuddyHatchRequest", "BuddyHatchReview", "BuddyReceipt",
    "SubscriptionProbeCommandResult", "SubscriptionProbeReceipt", "SubscriptionProbeStatus",
    "DocumentRemovalReviewRequest", "DocumentRemovalReview", "DocumentRemovalOutcome", "DocumentRemovalReceipt",
    "WorkspaceProcessInfo", "WorkspaceProcessSnapshot", "WorkspaceProcessRecoveryPage",
    "WorkspaceProcessOutput", "WorkspaceProcessReviewRequest", "WorkspaceProcessReview",
    "DesignBrand", "DesignControlsState", "DesignReviewState", "DesignPresentationState", "DesignerPalette",
    "ArtifactDocumentImportPayload", "ArtifactDocumentImportPreviewRequest", "ArtifactDocumentImportPage", "ArtifactDocumentImportPreview", "ArtifactNotesGeneratePayload",
    "ArtifactDesignOutcome", "ArtifactPresetReviewRequest", "ArtifactPresetReview", "ArtifactReviewDraftRequest", "ArtifactReviewDraft",
    "ArtifactShareOptions", "ArtifactShareReview", "ArtifactShareOutcome",
    "ArtifactShareChannels", "ArtifactPublication",
    "TaskRunReview", "TaskRunAction", "TaskRunSummary", "TaskRunPage", "TaskRunResult", "TaskStopResult",
    "ArtifactExport",
    "ArtifactExportRevealResult",
    "ExportSaved", "ExportRevealRequest", "SaveOfferRequest", "SaveOffer",
    "ActivityEntry", "ActivityPage", "ActivitySummary", "ActivityExportRequest", "ActivityCleared",
    "ApprovalRuleDraft", "ApprovalRuleView", "ApprovalRulePage", "ApprovalRuleCreate", "ApprovalRuleUpdate",
    "ApprovalRuleDryRunRequest", "ApprovalRuleCounts", "ApprovalRuleExample", "ApprovalRuleDryRun",
    "ArtifactBrandSuggestionRequest", "ArtifactBrandSuggestion", "WorkspaceEditableFile", "WorkspaceEditResult",
    "WorkspaceImportPage", "WorkspaceImportPatch", "WorkspaceImportReviewRequest", "WorkspaceImportDiscardRequest", "WorkspaceImportReview", "WorkspaceImportResult",
    "WorkspaceUndoReviewRequest", "WorkspaceUndoReview", "WorkspaceUndoResult",
    "DictationCapability", "DictationStart", "DictationIdentity", "DictationHandle", "DictationSnapshot", "DictationResult",
    "TalkStart", "TalkSnapshot", "TalkStarted", "VoiceTicket", "ReadAloudRequest", "RealtimeSnapshot", "RealtimeStart", "DefaultModelSnapshot",
    "FolderGrantClaim", "FolderGrantView", "DeckSetupOptions", "ArtifactSetupOptions", "ArtifactPreview", "ArtifactEditingState", "ArtifactLifecycleState", "WorkspaceInspector", "WorkspaceChanges",
    "WorkspaceDirectory", "WorkspaceFile", "WorkspaceDiff", "WorkspaceChangeSetPage", "WorkspaceChangeSetFiles", "DraftView", "DraftHandoverRequest", "DraftHandover", "DraftSave", "AnswerStateView", "AnswerStateChange", "SkillOfferPage", "SkillDraftRequest", "SkillDemoDraftRequest", "SkillTryResult", "VisualPageRequest", "VisualFrameRequest", "VisualFrame", "SurfaceDataRequest", "SurfaceData", "ProductView", "BoardPinRequest", "BoardView", "ProjectDefaults", "ProjectView", "ProjectList", "ProjectCreateRequest", "ProjectUpdateRequest", "ProjectMoveRequest", "ProjectMoveResult", "ProjectDeleteRequest", "ProjectDeleteResult", "ProjectRestoreResult", "ProjectDocument", "ProjectDocumentList", "ProjectDocumentsAddRequest", "ProjectDocumentUpdateRequest", "ConversationDocument", "ConversationDocuments", "ConversationDocumentsRequest", "ParentSteeringView", "ClientQueueView",
    "ConversationLinkPage", "LinkedChatNames", "Notice", "NoticePage", "NoticeFrame", "LiveFrame")}

# The protocol's WebSockets: path and what it carries. OpenAPI has no WebSocket
# operation, so they are listed under its ``x-websockets`` extension; the contract
# tests check this table against the router's WebSocket routes as OPERATIONS is
# checked against its HTTP routes. Each one is authenticated and origin-checked by
# the access middleware and bound by a ticket from an authenticated POST.
WEBSOCKETS = (
    ("/voice/stream", "Row-Bot Voice: the ticket first, then 16 kHz PCM up; events and 24 kHz speech down. "
     "In its wake mode (desktop only), 16 kHz PCM up and wake events down."),
    ("/voice/live", "Live voice: the ticket first, then the session's events both ways and a relayed front's audio."),
)

# Method, path, request DTO (binary uses bytes), response DTO. This table also
# drives OpenAPI and is checked against the actual router in the contract tests.
OPERATIONS = (
    ('get', '/integrations/sources', None, 'IntegrationSourceList'),
    ('post', '/integrations/sources/{source_id}/update', None, 'IntegrationSourceView'),
    ('put', '/integrations/sources/{source_id}/opt-in', 'SourceOptInChange', 'IntegrationSourceView'),
    ('get', '/integrations/workflow-templates', None, 'WorkflowTemplateList'),
    ('post', '/integrations/workflow-templates/{template_id}/use', None, 'WorkflowTemplateCreated'),
    ('get', '/integrations/catalog-schedule', None, 'CatalogSchedule'),
    ('put', '/integrations/catalog-schedule', 'CatalogSchedule', 'CatalogSchedule'),
    ('get', '/integrations/apps', None, 'AppList'),
    ('get', '/integrations/icons', None, 'IconBatch'),
    ('post', '/conversations/{conversation_id}/views', 'AppViewRenderRequest', 'AppViewRender'),
    ('post', '/views/{render_id}/tools/call', 'AppViewToolCall', 'AppViewToolResult'),
    ('get', '/integrations/views', None, 'AppViewSettings'),
    ('put', '/integrations/views', 'AppViewSettings', 'AppViewSettings'),
    ('put', '/integrations/views/apps', 'AppViewAppSetting', 'AppViewSettings'),
    ('get', '/integrations/items', None, 'IntegrationEntryPage'),
    ('post', '/integrations/items/search', 'IntegrationSearchRequest', 'IntegrationEntryPage'),
    ('get', '/integrations/detail', None, 'IntegrationDetail'),
    ('post', '/integrations/plans/review', 'PlanReviewRequest', 'InstallPlan'),
    ('post', '/integrations/plans', 'PlanStartRequest', 'InstallPlan'),
    ('get', '/integrations/plans/{plan_id}', None, 'InstallPlan'),
    ('post', '/integrations/plans/{plan_id}/continue', 'PlanContinueRequest', 'InstallPlan'),
    ('post', '/integrations/plans/{plan_id}/cancel', None, 'InstallPlan'),
    ('post', '/integrations/plans/{plan_id}/sign-in', 'PlanSignInRequest', 'InstallPlan'),
    ('post', '/integrations/items/resolve', 'IntegrationResolveRequest', 'IntegrationEntryPage'),
    ('post', '/integrations/items/settle', 'IntegrationSettleRequest', 'IntegrationDetail'),
    ('post', '/integrations/items/stop', 'IntegrationSettleRequest', 'IntegrationDetail'),
    ('post', '/integrations/uploads', 'bytes', 'IntegrationEntryPage'),
    ('get', '/settings/mcp/auth/callback', None, 'bytes'),

    ("post", "/handshake", "Handshake", "HandshakeView"),
    ("get", "/conversations", None, "ConversationPage"),
    ("get", "/conversations/{conversation_id}", None, "ConversationView"),
    ("get", "/conversations/{conversation_id}/actions", None, "ConversationActionSnapshot"),
    ("post", "/conversations/{conversation_id}/actions/review", "ConversationActionReviewRequest", "ConversationActionReview"),
    ("get", "/conversations/{conversation_id}/actions/commands/{command_id}", None, "ConversationActionReceipt"),
    ("post", "/conversations/{conversation_id}/actions/commands", "ConversationActionCommand", "ConversationActionReceipt"),
    ("get", "/conversations/{conversation_id}/browser", None, "BrowserPaneState"),
    ("get", "/conversations/{conversation_id}/browser/live", None, "BrowserPaneState"),
    ("post", "/conversations/{conversation_id}/browser/input", "BrowserInput", "BrowserInputResult"),
    ("post", "/conversations/{conversation_id}/browser/actions", "BrowserPaneAction", "BrowserPaneState"),
    ("get", "/conversations/{conversation_id}/browser/demo", None, "BrowserDemoPage"),
    ("post", "/conversations/{conversation_id}/browser/demo", None, "BrowserDemoPage"),
    ("post", "/conversations/{conversation_id}/browser/demo/{demo_id}/stop", None, "BrowserDemoPage"),
    ("post", "/conversations/{conversation_id}/browser/demo/{demo_id}/undo", None, "BrowserDemoPage"),
    ("post", "/conversations/{conversation_id}/browser/demo/{demo_id}/discard", None, "BrowserDemoPage"),
    ("post", "/conversations/{conversation_id}/browser/demo/{demo_id}/narration", "bytes", "BrowserDemoPage"),
    ("post", "/conversations/{conversation_id}/browser/demo/{demo_id}/steps/{step_id}/always", "BrowserDemoAlways",
     "BrowserDemoPage"),
    ("get", "/browser/sites", None, "BrowserSitePage"),
    ("post", "/browser/sites/clear", "BrowserSitesClear", "BrowserSitesCleared"),
    ("get", "/conversations/{conversation_id}/browser/local-addresses", None, "LocalAddressPage"),
    ("post", "/conversations/{conversation_id}/browser/local-addresses/{grant_id}/remove", None, "LocalAddressPage"),
    ("get", "/conversations/{conversation_id}/computer", None, "ComputerUseSnapshot"),
    ("get", "/conversations/{conversation_id}/computer/preview", None, "ComputerUsePreview"),
    ("post", "/conversations/{conversation_id}/computer/commands", "ComputerUseCommand", "ComputerUseReceipt"),
    ("get", "/presence/live", None, "PresenceEvent"),
    ("get", "/conversations/{conversation_id}/transcript", None, "TranscriptPage"),
    ("get", "/conversations/{conversation_id}/content/{message_id}", None, "LazyContent"),
    ("get", "/conversations/{conversation_id}/text/{message_id}", None, "LazyContent"),
    ("post", "/conversations/commands", "Command", "CommandReceipt"),
    ("post", "/conversations/{conversation_id}/commands", "Command", "CommandReceipt"),
    ("get", "/commands/{command_id}", None, "CommandReceipt"),
    ("get", "/approvals/{approval_id}", None, "ApprovalView"),
    ("post", "/approvals/{approval_id}/commands", "Command", "CommandReceipt"),
    ("post", "/conversations/{conversation_id}/subscriptions", None, "SubscriptionView"),
    ("get", "/events/poll", None, "EventPage"),
    ("get", "/notices", None, "NoticePage"),
    ("get", "/events", None, "Event"),
    ("get", "/live", None, "LiveFrame"),
    ("get", "/live/poll", None, "LiveFrame"),
    ("put", "/subscriptions/{subscription_id}/ack", "Acknowledgement", "Acknowledged"),
    ("delete", "/subscriptions/{subscription_id}", None, "Unsubscribed"),
    ("get", "/choices", None, "Choices"),
    ("get", "/voice/dictation/capability", None, "DictationCapability"),
    ("post", "/voice/wake", None, "VoiceTicket"),
    ("post", "/conversations/{conversation_id}/voice/dictation", "DictationStart", "DictationSnapshot"),
    ("get", "/conversations/{conversation_id}/voice/dictation/{lease_id}", None, "DictationSnapshot"),
    ("post", "/conversations/{conversation_id}/voice/dictation/{lease_id}/transcribe", "bytes", "DictationResult"),
    ("post", "/conversations/{conversation_id}/voice/dictation/{lease_id}/stop", "DictationIdentity", "DictationSnapshot"),
    ("post", "/conversations/{conversation_id}/voice/talk", "TalkStart", "TalkStarted"),
    ("post", "/conversations/{conversation_id}/voice/talk/{lease_id}/stop", "DictationIdentity", "TalkSnapshot"),
    ("post", "/conversations/{conversation_id}/voice/talk/{lease_id}/ticket", "DictationIdentity", "VoiceTicket"),
    ("post", "/conversations/{conversation_id}/voice/realtime", "TalkStart", "RealtimeStart"),
    ("get", "/conversations/{conversation_id}/voice/realtime/{lease_id}", None, "RealtimeSnapshot"),
    ("post", "/conversations/{conversation_id}/voice/realtime/{lease_id}/stop", "DictationIdentity", "RealtimeSnapshot"),
    ("post", "/conversations/{conversation_id}/voice/realtime/{lease_id}/ticket", "DictationIdentity", "VoiceTicket"),
    ("post", "/conversations/{conversation_id}/voice/realtime/{lease_id}/exchange", "bytes", "bytes"),
    ("post", "/settings/voice/speech-test", None, "bytes"),
    ("post", "/conversations/{conversation_id}/read-aloud/{message_id}", "ReadAloudRequest", "bytes"),
    ("get", "/settings/providers", None, "ProviderStatusSnapshot"),
    ("get", "/settings/providers/live", None, "ProviderLiveSnapshot"),
    ("post", "/settings/providers/live/{provider_id}/refresh", None, "ProviderCatalogRefresh"),
    ("get", "/settings/providers/live/refresh", None, "ProviderCatalogRefresh"),
    ("post", "/settings/providers/live/{provider_id}/runtime-test", None, "ProviderRuntimeProbe"),
    ("get", "/settings/providers/claude-plan/install", None, "ClaudeCodeInstallState"),
    ("post", "/settings/providers/claude-plan/install", "ClaudeCodeInstallRequest", "ClaudeCodeInstallState"),
    ("post", "/settings/providers/claude-plan/sign-in", "ClaudeSignInOpenRequest", "ClaudeSignInView"),
    ("get", "/settings/providers/claude-plan/sign-in/{sign_in_id}", None, "ClaudeSignInOutput"),
    ("post", "/settings/providers/claude-plan/sign-in/{sign_in_id}/input", "NativeTerminalInput", "NativeTerminalChanged"),
    ("post", "/settings/providers/claude-plan/sign-in/{sign_in_id}/resize", "NativeTerminalResize", "NativeTerminalChanged"),
    ("delete", "/settings/providers/claude-plan/sign-in/{sign_in_id}", None, "NativeTerminalClosed"),
    ("post", "/settings/providers/commands", "Command", "CommandReceipt"),
    ("post", "/settings/mcp/commands", "Command", "CommandReceipt"),
    ("get", "/settings/mcp/configuration", None, "McpConfigurationPage"),
    ("get", "/settings/mcp/policy", None, "McpPolicyPage"),
    ("get", "/knowledge/entities/editor", None, "KnowledgeEditorState"),
    ("get", "/knowledge/graph", None, "KnowledgeGraphSnapshot"),
    ("get", "/monitor", None, "MonitorSnapshot"),
    ("get", "/processes", None, "BackgroundProcessPage"),
    ("get", "/processes/{process_id}", None, "BackgroundProcessView"),
    ("get", "/processes/{process_id}/output", None, "BackgroundProcessOutput"),
    ("post", "/processes/{process_id}/stop", None, "BackgroundProcessView"),
    ("get", "/recordings", None, "RecordingPage"),
    ("get", "/recordings/{recording_id}", None, "RecordingView"),
    ("post", "/recordings/{recording_id}/stop", None, "RecordingView"),
    ("post", "/recordings/{recording_id}/save", None, "RecordingView"),
    ("post", "/recordings/{recording_id}/reveal", None, "ArtifactExportRevealResult"),
    ("get", "/workspace-folders", None, "WorkspaceFolderPage"),
    ("get", "/conversations/{conversation_id}/sandbox", None, "SandboxStatusView"),
    ("post", "/conversations/{conversation_id}/sandbox/prepare", "SandboxStartPayload", "SandboxJobView"),
    ("post", "/conversations/{conversation_id}/sandbox/pull", "SandboxStartPayload", "SandboxJobView"),
    ("get", "/sandbox-jobs", None, "SandboxJobPage"),
    ("get", "/sandbox-jobs/{job_id}", None, "SandboxJobView"),
    ("post", "/sandbox-jobs/{job_id}/stop", None, "SandboxJobView"),
    ("get", "/video-edits", None, "VideoEditPage"),
    ("get", "/video-edits/{edit_id}", None, "VideoEditView"),
    ("post", "/video-edits/{edit_id}/stop", None, "VideoEditView"),
    ("get", "/video-projects/{project_id}", None, "VideoProjectView"),
    ("put", "/video-projects/{project_id}", "VideoProjectChange", "VideoProjectView"),
    ("post", "/video-projects/{project_id}/restore", "VideoProjectRestore", "VideoProjectView"),
    ("post", "/video-projects/{project_id}/stop", "VideoProjectStop", "VideoProjectView"),
    ("post", "/video-projects/{project_id}/make", "VideoProjectMake", "VideoProjectView"),
    ("post", "/video-projects/{project_id}/export", "VideoProjectExport", "VideoProjectView"),
    ("post", "/video-projects/{project_id}/approve", "VideoSceneApproval", "VideoProjectView"),
    ("get", "/video-projects/{project_id}/scenes/{scene_id}/frame", None, "bytes"),
    ("get", "/video-brand", None, "VideoBrand"),
    ("get", "/waits", None, "WaitPage"),
    ("get", "/activity", None, "ActivityPage"),
    ("get", "/activity/summary", None, "ActivitySummary"),
    ("post", "/activity/export", "ActivityExportRequest", "SaveOffer"),
    ("delete", "/activity", None, "ActivityCleared"),
    ("get", "/approval-rules", None, "ApprovalRulePage"),
    ("post", "/approval-rules", "ApprovalRuleCreate", "ApprovalRuleView"),
    ("put", "/approval-rules/{rule_id}", "ApprovalRuleUpdate", "ApprovalRuleView"),
    ("delete", "/approval-rules/{rule_id}", None, "ApprovalRulePage"),
    ("post", "/approval-rules/dry-run", "ApprovalRuleDryRunRequest", "ApprovalRuleDryRun"),
    ("post", "/waits/{wait_id}/stop", None, "WaitPage"),
    ("post", "/waits/{wait_id}/control", "WatchControl", "WaitPage"),
    ("post", "/conversations/{conversation_id}/watches", "WatchCreate", "WaitPage"),
    ("get", "/proactive/moments", None, "ProactiveMomentPage"),
    ("get", "/proactive/moments/{moment_id}", None, "ProactiveMomentDetail"),
    ("post", "/proactive/moments/{moment_id}/feedback", "ProactiveFeedback", "ProactiveMomentDetail"),
    ("get", "/proactive/activity", None, "ProactiveActivityPage"),
    ("get", "/proactive/settings", None, "ProactiveSettingsView"),
    ("put", "/proactive/settings", "ProactiveSettingsChange", "ProactiveSettingsView"),
    ("post", "/proactive/rules", "ProactiveRuleWrite", "ProactiveSettingsView"),
    ("put", "/proactive/rules/{rule_id}", "ProactiveRuleWrite", "ProactiveSettingsView"),
    ("delete", "/proactive/rules/{rule_id}", None, "ProactiveSettingsView"),
    ("get", "/proactive/drafts", None, "ProactiveDraftPage"),
    ("get", "/proactive/drafts/{draft_id}", None, "ProactiveDraftView"),
    ("put", "/proactive/drafts/{draft_id}", "ProactiveDraftEdit", "ProactiveDraftView"),
    ("post", "/proactive/drafts/{draft_id}/send", None, "ProactiveDraftView"),
    ("post", "/proactive/drafts/{draft_id}/send/answer", "ProactiveDraftSendAnswer", "ProactiveDraftSendOutcome"),
    ("get", "/proactive/preview", None, "ProactivePreview"),
    ("post", "/proactive/boundaries", "ProactiveBoundary", "ProactiveBoundaryNoted"),
    ("get", "/payments", None, "PaymentsView"),
    ("put", "/payments/settings", "PaymentsSettingsChange", "PaymentsView"),
    ("post", "/payments/pause", "PaymentsPause", "PaymentsView"),
    ("post", "/payments/allowances", "PaymentsAllowanceWrite", "PaymentsView"),
    ("post", "/payments/allowances/{allowance_id}/pause", "PaymentsPause", "PaymentsView"),
    ("delete", "/payments/allowances/{allowance_id}", None, "PaymentsView"),
    ("post", "/payments/link/sign-in", None, "PaymentsLinkSignIn"),
    ("post", "/payments/link/sign-out", None, "PaymentsView"),
    ("get", "/row-bot-sandboxes", None, "RowBotSandboxPage"),
    ("post", "/row-bot-sandboxes", "RowBotSandboxCreate", "RowBotSandboxView"),
    ("post", "/row-bot-sandboxes/{sandbox_id}/link", None, "RowBotSandboxLink"),
    ("get", "/row-bot-sandboxes/{sandbox_id}/diagnostics", None, "RowBotSandboxDiagnostics"),
    ("get", "/sandbox-standing", None, "SandboxStanding"),
    ("get", "/row-bot-sandboxes/{sandbox_id}/items", None, "RowBotSandboxItems"),
    ("post", "/row-bot-sandboxes/{sandbox_id}/bring", "RowBotSandboxBring", "RowBotSandboxBrought"),
    ("post", "/row-bot-sandboxes/{sandbox_id}/keep", "RowBotSandboxKeepRequest", "RowBotSandboxKeepView"),
    ("post", "/row-bot-sandboxes/{sandbox_id}/{action}", None, "RowBotSandboxView"),
    ("delete", "/row-bot-sandboxes/{sandbox_id}", None, "RowBotSandboxPage"),
    ("put", "/video-brand", "VideoBrand", "VideoBrand"),
    ("get", "/appearance", None, "AppearancePreference"),
    ("put", "/appearance", "AppearancePreference", "AppearancePreference"),
    ("get", "/deliveries", None, "DeliveryPage"),
    ("get", "/deliveries/{delivery_id}", None, "DeliveryView"),
    ("post", "/deliveries/{delivery_id}/to-devices", None, "DeliveryView"),
    ("get", "/pages", None, "PagePage"),
    ("get", "/media", None, "MediaPage"),
    ("put", "/media/tags", "MediaTagsWrite", "MediaTags"),
    ("get", "/outputs", None, "OutputPage"),
    ("post", "/conversations/{conversation_id}/files/delete-plan", "ChatFileRef", "ChatFileDeletePlan"),
    ("post", "/conversations/{conversation_id}/files/delete", "ChatFileRef", "ChatFileDeleteResult"),
    ("post", "/conversations/{conversation_id}/files/undo-delete", "ChatFileUndo", "ChatFileDeleteResult"),
    ("get", "/deleted-files/{hold_id}", None, "ChatFileDeleteResult"),
    ("get", "/pages/{page_id}", None, "PageView"),
    ("post", "/pages/{page_id}/frame", "PageFrameRequest", "PageFrame"),
    ("put", "/pages/{page_id}/state", "PageStateWrite", "PageView"),
    ("post", "/pages/{page_id}/decisions", "PageDecisionWrite", "PageView"),
    ("get", "/monitor/attention", None, "AttentionSnapshot"),
    ("delete", "/monitor/memory-notice", None, "MemoryNoticeDismissed"),
    ("delete", "/monitor/workflow-failures/{task_id}", None, "WorkflowFailureDismissed"),
    ("get", "/monitor/approvals", None, "PendingApprovalPage"),
    ("get", "/monitor/scheduled-posts", None, "ScheduledPostPage"),
    ("delete", "/monitor/scheduled-posts/{post_id}", None, "ScheduledPostCancelled"),
    ("post", "/monitor/scheduled-posts/{post_id}/retry", "ScheduledPostRetry", "ScheduledPostRetried"),
    ("post", "/monitor/scheduled-posts/{post_id}/edit", "XPostEdit", "ScheduledPostEdited"),
    ("get", "/monitor/logs", None, "MonitorLogs"),
    ("post", "/monitor/diagnosis", None, "SystemDiagnosis"),
    ("get", "/monitor/diagnosis", None, "SystemDiagnosis"),
    ("post", "/monitor/diagnosis/settings", "SystemDiagnosisSettings", "SystemDiagnosis"),
    ("get", "/system/diagnostics", None, "DiagnosticsCopy"),
    ("get", "/system/install-count", None, "InstallCountSnapshot"),
    ("put", "/system/install-count", "InstallCountChoice", "InstallCountSnapshot"),
    ("post", "/system/install-count/delete", None, "InstallCountDeletion"),
    ("get", "/system/updates", None, "UpdateSnapshot"),
    ("post", "/system/updates/commands", "UpdateCommand", "UpdateReceipt"),
    ("get", "/system/migration/sources", None, "MigrationSources"),
    ("post", "/system/migration/scan", "MigrationScanRequest", "MigrationPreview"),
    ("get", "/accounts/github/access", None, "GitHubAccessSnapshot"),
    ("post", "/accounts/github/access/commands", "GitHubAccessCommand", "GitHubAccessReceipt"),
    ("get", "/accounts/github/access/commands/{command_id}", None, "GitHubAccessReceipt"),
    ("get", "/accounts/{account}/auth", None, "AccountAuthSnapshot"),
    ("get", "/accounts/{account}/auth/callback", None, "bytes"),
    ("post", "/accounts/{account}/auth/commands", "AccountAuthCommand", "AccountAuthReceipt"),
    ("get", "/accounts/{account}/auth/commands/{command_id}", None, "AccountAuthReceipt"),
    ("post", "/accounts/{account}/auth/commands/{command_id}/cancel", None, "AccountAuthReceipt"),
    ("post", "/accounts/{account}/auth/commands/{command_id}/address", "PlanSignInRequest", "AccountAuthReceipt"),
    ("post", "/system/migration/review", "MigrationApplyReviewRequest", "MigrationApplyReview"),
    ("post", "/system/migration/apply", "MigrationApplyCommand", "MigrationApplyReceipt"),
    ("get", "/system/migration/apply/{command_id}", None, "MigrationApplyReceipt"),
    ("post", "/system/migration/apply/{command_id}/restore-key", "MigrationKeyRestoreRequest", "MigrationApplyReceipt"),
    ("post", "/system/migration/kept-keys", "KeptKeyRequest", "KeptKeys"),
    ("get", "/setup/onboarding", None, "OnboardingSnapshot"),
    ("post", "/setup/onboarding/commands", "OnboardingCommand", "OnboardingReceipt"),
    ("get", "/setup/local-runtime", None, "LocalRuntimeSnapshot"),
    ("get", "/setup/local-servers", None, "LocalServersSnapshot"),
    ("post", "/setup/local-servers/connect", "LocalServerConnectRequest", "LocalServerConnection"),
    ("get", "/local-runtime", None, "LocalModelRuntimeView"),
    ("post", "/local-runtime/install", "LocalModelInstallRequest", "LocalModelRuntimeView"),
    ("post", "/local-runtime/stop", None, "LocalModelRuntimeView"),
    ("post", "/local-runtime/remove", "LocalModelRemoveRequest", "LocalModelRuntimeView"),
    ("post", "/local-runtime/repair", None, "LocalModelRuntimeView"),
    ("get", "/settings/downloads", None, "SettingsDownloadsView"),
    ("get", "/knowledge/search-health", None, "SearchHealthView"),
    ("get", "/knowledge/at-a-glance", None, "KnowledgeAtAGlance"),
    ("get", "/voice/speech-models", None, "SpeechModelsView"),
    ("post", "/voice/speech-models/install", "SpeechModelInstallRequest", "SpeechModelsView"),
    ("post", "/voice/speech-models/stop", None, "SpeechModelsView"),
    ("post", "/voice/speech-models/remove", "SpeechModelRemoveRequest", "SpeechModelsView"),
    ("post", "/setup/model-test", None, "ModelTestResult"),
    ("post", "/setup/provider-key/check", "ProviderKeyCheckRequest", "ProviderKeyCheck"),
    ("post", "/monitor/dream/review", "DreamRunRequest", "DreamRunReview"),
    ("get", "/monitor/dream/commands/{command_id}", None, "DreamRunReceipt"),
    ("post", "/monitor/dream/commands", "DreamRunCommand", "DreamRunReceipt"),
    ("post", "/knowledge/entities/review", "KnowledgeReviewRequest", "KnowledgeReview"),
    ("get", "/knowledge/entities/commands/{command_id}", None, "KnowledgeReceipt"),
    ("post", "/knowledge/entities/commands", "Command", "KnowledgeReceipt"),
    ("post", "/knowledge/maintenance/review", "KnowledgeMaintenanceRequest", "KnowledgeMaintenanceReview"),
    ("get", "/knowledge/maintenance/commands/{command_id}", None, "KnowledgeMaintenanceReceipt"),
    ("post", "/knowledge/maintenance/commands", "KnowledgeMaintenanceCommand", "KnowledgeMaintenanceReceipt"),
    ("post", "/knowledge/maintenance/commands/{command_id}/undo", None, "KnowledgeForgetUndoReceipt"),
    ("get", "/knowledge/forget-copies", None, "KnowledgeForgetCopies"),
    ("get", "/knowledge/maintenance/commands/{command_id}/copy", None, "KnowledgeForgetCopyReview"),
    ("delete", "/knowledge/maintenance/commands/{command_id}/copy", None, "KnowledgeForgetCopyDeleted"),
    ("get", "/knowledge/relations", None, "KnowledgeRelationPage"),
    ("post", "/knowledge/relations/review", "KnowledgeRelationReviewRequest", "KnowledgeRelationReview"),
    ("get", "/knowledge/relations/commands/{command_id}", None, "KnowledgeRelationReceipt"),
    ("post", "/knowledge/relations/commands", "Command", "KnowledgeRelationReceipt"),
    ("get", "/settings/mcp/installations/{runtime_id}", None, "RuntimeInstallationSnapshot"),
    ("post", "/settings/mcp/installations/review", "RuntimeInstallationReviewRequest", "RuntimeInstallationReview"),
    ("get", "/settings/mcp/installations/{runtime_id}/commands/{command_id}", None, "RuntimeInstallationReceipt"),
    ("post", "/settings/mcp/installations/commands", "Command", "RuntimeInstallationReceipt"),
    ("get", "/documents/queue", None, "DocumentQueuePage"),
    ("post", "/documents/queue/review", "DocumentControlReviewRequest", "DocumentControlReview"),
    ("get", "/documents/queue/commands/{command_id}", None, "DocumentControlReceipt"),
    ("post", "/documents/queue/commands", "Command", "DocumentControlReceipt"),
    ("post", "/documents/uploads/review", "DocumentUploadReviewRequest", "DocumentUploadReview"),
    ("get", "/documents/uploads/commands/{command_id}", None, "DocumentUploadReceipt"),
    ("post", "/documents/uploads/commands", "bytes", "DocumentUploadReceipt"),
    ("post", "/conversations/{conversation_id}/documents/processing/review", "DocumentProcessingReviewRequest", "DocumentProcessingReview"),
    ("post", "/conversations/{conversation_id}/documents/keep/review", "DocumentKeepReviewRequest", "DocumentKeepReview"),
    ("get", "/conversations/{conversation_id}/documents/keep/commands/{command_id}", None, "DocumentKeepReceipt"),
    ("post", "/conversations/{conversation_id}/documents/keep/commands", "Command", "DocumentKeepReceipt"),
    ("get", "/conversations/{conversation_id}/documents/processing/commands/{command_id}", None, "DocumentProcessingReceipt"),
    ("post", "/conversations/{conversation_id}/documents/processing/commands", "Command", "DocumentProcessingReceipt"),
    ("get", "/settings/wiki", None, "WikiStatus"),
    ("get", "/settings/wiki/copies", None, "WikiCopies"),
    ("post", "/settings/wiki/open-folder", None, "WikiOpenFolderResult"),
    ("delete", "/settings/wiki/kept-notes/{note_id}", None, "WikiKeptNoteDeleted"),
    ("get", "/settings/wiki/articles", None, "WikiArticlePage"),
    ("get", "/settings/wiki/articles/{article_id}", None, "WikiArticle"),
    ("post", "/settings/wiki/review", "WikiReviewRequest", "WikiReview"),
    ("get", "/settings/wiki/commands/{command_id}", None, "WikiReceipt"),
    ("post", "/settings/wiki/commands", "Command", "WikiReceipt"),
    ("get", "/settings/channels", None, "ChannelPage"),
    ("post", "/settings/channels/review", "ChannelActionRequest", "ChannelActionReview"),
    ("get", "/settings/channels/{channel_id}/commands/{command_id}", None, "ChannelReceipt"),
    ("get", "/settings/channels/{channel_id}/link", None, "ChannelLink"),
    ("post", "/settings/channels/commands", "Command", "ChannelReceipt"),
    ("get", "/settings/plugins", None, "PluginCatalogPage"),
    ("get", "/settings/plugins/{plugin_id}", None, "PluginDetail"),
    ("post", "/settings/plugins/{plugin_id}/review", "PluginReviewRequest", "PluginReview"),
    ("post", "/settings/plugins/{plugin_id}/commands", "Command", "PluginReceipt"),
    ("get", "/settings/skills", None, "SkillPage"),
    ("get", "/settings/skills/items/{skill_id}", None, "SkillDetail"),
    ("get", "/settings/skill-proposals", None, "SkillProposalPage"),
    ("post", "/settings/skills/review", "SkillReviewRequest", "SkillReview"),
    ("get", "/settings/skills/commands/{command_id}", None, "SkillReceipt"),
    ("post", "/settings/skills/commands", "Command", "SkillReceipt"),
    ("get", "/conversations/{conversation_id}/goals", None, "GoalPage"),
    ("get", "/conversations/{conversation_id}/goals/items/{goal_id}", None, "GoalDetail"),
    ("post", "/conversations/{conversation_id}/goals/review", "GoalCommandPayload", "GoalReview"),
    ("get", "/conversations/{conversation_id}/goals/commands/{command_id}", None, "GoalReceipt"),
    ("post", "/conversations/{conversation_id}/goals/commands", "Command", "GoalReceipt"),
    ("get", "/settings/profiles", None, "ProfilePage"),
    ("get", "/settings/profiles/items/{profile_id}", None, "ProfileDetail"),
    ("get", "/settings/profiles/items/{profile_id}/instructions", None, "ProfileInstructions"),
    ("post", "/settings/profiles/review", "ProfileCommandPayload", "ProfileReview"),
    ("get", "/settings/profiles/{profile_ref}/receipts/{command_id}", None, "ProfileReceipt"),
    ("post", "/settings/profiles/commands", "Command", "ProfileReceipt"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/repository", None, "DeveloperRepositorySnapshot"),
    ("post", "/conversations/{conversation_id}/workspaces/{binding_id}/repository/review", "DeveloperRepositoryReviewRequest", "DeveloperRepositoryReview"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/repository/commands/{command_id}", None, "DeveloperRepositoryReceipt"),
    ("post", "/conversations/{conversation_id}/workspaces/{binding_id}/repository/commands", "Command", "DeveloperRepositoryReceipt"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/custom-tools", None, "CustomToolSnapshot"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/custom-tools/commands/{command_id}", None, "CustomToolReceipt"),
    ("post", "/conversations/{conversation_id}/workspaces/{binding_id}/custom-tools/commands", "CustomToolCommand", "CustomToolReceipt"),
    ("get", "/custom-tools", None, "CustomToolLibrary"),
    ("get", "/custom-tools/commands/{command_id}", None, "CustomToolLibraryReceipt"),
    ("post", "/custom-tools/commands", "CustomToolLibraryCommand", "CustomToolLibraryReceipt"),
    ("get", "/data/backup", None, "DataBackupState"),
    ("post", "/data/backup/commands", "DataBackupCommand", "DataBackupReceipt"),
    ("get", "/data/backup/download", None, "bytes"),
    ("post", "/data/backup/uploads", "DataBackupUploadRequest", "DataBackupUploadView"),
    ("get", "/data/backup/uploads/{upload_id}", None, "DataBackupUploadView"),
    ("put", "/data/backup/uploads/{upload_id}/chunks", "bytes", "DataBackupUploadView"),
    ("delete", "/data/backup/uploads/{upload_id}", None, "UploadCancelled"),
    ("get", "/storage/downloads", None, "DownloadsLocationView"),
    ("post", "/storage/downloads/plan", "DownloadsMoveRequest", "DownloadsMovePlan"),
    ("post", "/storage/downloads/move", "DownloadsMoveRequest", "DownloadsMovePlan"),
    ("post", "/storage/downloads/move/cancel", None, "DownloadsLocationView"),
    ("get", "/storage", None, "StorageView"),
    ("delete", "/storage/restored-damage", None, "StorageView"),
    ("get", "/storage/areas/{area_id}/free-up", None, "StorageFreeUp"),
    ("post", "/storage/areas/{area_id}/free-up", None, "StorageFreeUp"),
    ("post", "/storage/areas/{area_id}/held/put-back", "StorageHeldRequest", "StorageFreeUp"),
    ("post", "/storage/areas/{area_id}/held/delete", None, "StorageFreeUp"),
    ("post", "/storage/areas/{area_id}/removed/delete", "StorageRemovedRequest", "StorageFreeUp"),
    ("post", "/storage/areas/{area_id}/open", None, "StorageOpenResult"),
    ("post", "/storage/downloads/python/remove", None, "DownloadsLocationView"),
    ("get", "/knowledge/import/sources", None, "MemoryImportSources"),
    ("post", "/knowledge/import/batches", "MemoryImportRequest", "MemoryImportBatch"),
    ("get", "/knowledge/import/batches/{batch_id}", None, "MemoryImportBatch"),
    ("delete", "/knowledge/import/batches/{batch_id}", None, "UploadCancelled"),
    ("post", "/knowledge/import/batches/{batch_id}/files", "MemoryImportFileRequest", "MemoryImportFileView"),
    ("get", "/knowledge/import/batches/{batch_id}/files/{file_id}", None, "MemoryImportFileView"),
    ("put", "/knowledge/import/batches/{batch_id}/files/{file_id}/chunks", "bytes", "MemoryImportFileView"),
    ("delete", "/knowledge/import/batches/{batch_id}/files/{file_id}", None, "UploadCancelled"),
    ("post", "/knowledge/import/batches/{batch_id}/text", "MemoryImportText", "MemoryImportBatch"),
    ("post", "/knowledge/import/batches/{batch_id}/scan", "MemoryImportRequest", "MemoryImportBatch"),
    ("post", "/knowledge/import/batches/{batch_id}/conversations", "MemoryImportRequest", "MemoryImportBatch"),
    ("post", "/knowledge/import/batches/{batch_id}/cancel", "MemoryImportRequest", "MemoryImportBatch"),
    ("get", "/knowledge/import/batches/{batch_id}/candidates", None, "MemoryImportCandidatePage"),
    ("post", "/knowledge/import/batches/{batch_id}/preview", "MemoryImportPreviewRequest", "MemoryImportBatch"),
    ("get", "/knowledge/import/batches/{batch_id}/preview", None, "MemoryImportPreview"),
    ("post", "/knowledge/import/batches/{batch_id}/apply", "MemoryImportApply", "MemoryImportReceipt"),
    ("post", "/knowledge/import/batches/{batch_id}/undo", "MemoryImportUndo", "MemoryImportReceipt"),
    ("get", "/knowledge/review/overview", None, "MemoryReviewOverview"),
    ("post", "/knowledge/review/runs", "MemoryReviewRequest", "MemoryReviewRun"),
    ("get", "/knowledge/review/runs/{run_id}", None, "MemoryReviewRun"),
    ("delete", "/knowledge/review/runs/{run_id}", None, "UploadCancelled"),
    ("post", "/knowledge/review/runs/{run_id}/cancel", "MemoryReviewCancel", "MemoryReviewRun"),
    ("get", "/knowledge/review/runs/{run_id}/proposals", None, "MemoryReviewProposals"),
    ("post", "/knowledge/review/runs/{run_id}/apply", "MemoryReviewApply", "MemoryReviewReceipt"),
    ("post", "/knowledge/review/runs/{run_id}/undo", "MemoryReviewUndo", "MemoryReviewReceipt"),
    ("get", "/insights", None, "InsightsSnapshot"),
    ("get", "/insights/commands/{command_id}", None, "InsightReceipt"),
    ("post", "/insights/commands", "InsightCommand", "InsightReceipt"),
    ("get", "/learning", None, "LearningSnapshot"),
    ("get", "/learning/training", None, "LearningTraining"),
    ("get", "/learning/download", None, "LearningDownload"),
    ("get", "/learning/hardware", None, "LearningHardware"),
    ("get", "/learning/models", None, "LearningModelSearch"),
    ("get", "/learning/conversations/{conversation_id}", None, "LearningConversation"),
    ("get", "/learning/lessons", None, "LearningLessonPage"),
    ("get", "/learning/versions/{version}", None, "LearningVersionDetails"),
    ("get", "/learning/commands/{command_id}", None, "LearningReceipt"),
    ("post", "/learning/commands", "LearningCommand", "LearningReceipt"),
    ("post", "/settings/mcp/policy/review", "McpPolicyRequest", "McpPolicyReview"),
    ("get", "/settings/mcp/chat", None, "McpChatState"),
    ("post", "/settings/mcp/chat/review", "McpChatReviewRequest", "McpChatReview"),
    ("post", "/settings/mcp/runtime/review", "McpRuntimeReviewRequest", "McpRuntimeReview"),
    ("post", "/settings/mcp/configuration/review", "McpConfigurationReviewRequest", "McpConfigurationReview"),
    ("get", "/settings/providers/{provider_id}/credential", None, "ProviderSettingsSnapshot"),
    ("post", "/settings/providers/{provider_id}/credential-review", "ProviderSettingsReviewRequest", "ProviderSettingsReview"),
    ("get", "/settings/providers/{provider_id}/receipts/{command_id}", None, "ProviderSettingsReceipt"),
    ("get", "/settings/providers/configuration", None, "ProviderConfigurationPage"),
    ("post", "/settings/providers/configuration/review", "ProviderConfigurationReviewRequest", "ProviderConfigurationReview"),
    ("get", "/settings/providers/configuration/receipts/{command_id}", None, "ProviderConfigurationReceipt"),
    ("get", "/settings/providers/default-model", None, "DefaultModelSnapshot"),
    ("get", "/settings/providers/subscriptions", None, "SubscriptionAccountsSnapshot"),
    ("get", "/settings/providers/subscriptions/options", None, "SubscriptionOptionsSnapshot"),
    ("get", "/conversations/{conversation_id}/buddy", None, "BuddySnapshot"),
    ("get", "/buddy", None, "BuddySnapshot"),
    ("get", "/buddy/packs", None, "BuddyPackPage"),
    ("get", "/buddy/packs/{pack_id}", None, "BuddyPack"),
    ("get", "/buddy/packs/{pack_id}/media/{asset_id}", None, "bytes"),
    ("get", "/conversations/{conversation_id}/buddy/packs", None, "BuddyPackPage"),
    ("get", "/conversations/{conversation_id}/buddy/packs/{pack_id}", None, "BuddyPack"),
    ("get", "/conversations/{conversation_id}/buddy/packs/{pack_id}/media/{asset_id}", None, "bytes"),
    ("post", "/conversations/{conversation_id}/buddy/review", "BuddyHatchRequest", "BuddyHatchReview"),
    ("get", "/conversations/{conversation_id}/buddy/commands/{command_id}", None, "BuddyReceipt"),
    ("post", "/conversations/{conversation_id}/buddy/commands", "Command", "BuddyReceipt"),
    ("get", "/settings/providers/subscriptions/probes", None, "SubscriptionProbeSnapshot"),
    ("post", "/settings/providers/subscriptions/probes/review", "SubscriptionProbeRequest", "SubscriptionProbeReview"),
    ("get", "/settings/providers/subscriptions/probes/{command_id}/status", None, "SubscriptionProbeStatus"),
    ("post", "/settings/providers/subscriptions/probes/{command_id}/cancel", "EmptyPayload", "SubscriptionProbeState"),
    ("get", "/settings/providers/subscriptions/probes/{command_id}/receipt", None, "SubscriptionProbeReceipt"),
    ("post", "/knowledge/documents/removal-review", "DocumentRemovalReviewRequest", "DocumentRemovalReview"),
    ("post", "/knowledge/documents/removals/{command_id}/retry-review", "EmptyPayload", "DocumentRemovalReview"),
    ("get", "/knowledge/documents/removals/{command_id}", None, "DocumentRemovalReceipt"),
    ("post", "/knowledge/documents/commands", "Command", "DocumentRemovalReceipt"),
    ("post", "/settings/providers/subscriptions/options/review", "SubscriptionOptionsRequest", "SubscriptionOptionsReview"),
    ("get", "/settings/providers/subscriptions/options/receipts/{command_id}", None, "SubscriptionOptionsReceipt"),
    ("post", "/settings/providers/subscriptions/review", "SubscriptionActionRequest", "SubscriptionActionReview"),
    ("get", "/settings/providers/subscriptions/flows/{flow_id}", None, "SubscriptionFlowSnapshot"),
    ("delete", "/settings/providers/subscriptions/flows", None, "SubscriptionQuiescence"),
    ("post", "/settings/providers/openrouter/sign-in", "EmptyPayload", "OpenRouterSignIn"),
    ("get", "/settings/providers/openrouter/sign-in/{flow_id}", None, "OpenRouterSignIn"),
    ("post", "/settings/providers/openrouter/sign-in/{flow_id}/cancel", "EmptyPayload", "OpenRouterSignIn"),
    ("get", "/settings/providers/openrouter/sign-in/callback", None, "bytes"),
    ("post", "/settings/providers/trace-engine/sign-in", "EmptyPayload", "TraceEngineSignIn"),
    ("get", "/settings/providers/trace-engine/sign-in/{flow_id}", None, "TraceEngineSignIn"),
    ("post", "/settings/providers/trace-engine/sign-in/{flow_id}/cancel", "EmptyPayload", "TraceEngineSignIn"),
    ("post", "/settings/providers/subscriptions/starts/{command_id}/cancel", "EmptyPayload", "SubscriptionFlowSnapshot"),
    ("get", "/settings/providers/subscriptions/{provider_id}/receipts/{command_id}", None, "SubscriptionActionReceipt"),
    ("post", "/settings/providers/default-model/review", "DefaultModelReviewRequest", "DefaultModelReview"),
    ("get", "/settings/providers/default-model/receipts/{command_id}", None, "DefaultModelReceipt"),
    ("get", "/conversations/{conversation_id}/artifacts/{binding_id}/editing", None, "ArtifactEditingState"),
    ("get", "/conversations/{conversation_id}/artifacts/{binding_id}/palette", None, "DesignerPalette"),
    ("post", "/conversations/{conversation_id}/artifacts/{binding_id}/document-import-preview", "ArtifactDocumentImportPreviewRequest", "ArtifactDocumentImportPreview"),
    ("get", "/conversations/{conversation_id}/artifacts/{binding_id}/lifecycle", None, "ArtifactLifecycleState"),
    ("get", "/conversations/{conversation_id}/artifacts/{binding_id}/design-controls", None, "DesignControlsState"),
    ("get", "/conversations/{conversation_id}/artifacts/{binding_id}/assets/{asset_id}/thumbnail", None, "bytes"),
    ("get", "/conversations/{conversation_id}/products/{product_id}/images/{number}", None, "bytes"),
    ("get", "/conversations/{conversation_id}/artifacts/{binding_id}/design-review", None, "DesignReviewState"),
    ("get", "/conversations/{conversation_id}/artifacts/{binding_id}/presentation", None, "DesignPresentationState"),
    ("post", "/conversations/{conversation_id}/artifacts/{binding_id}/preset-review", "ArtifactPresetReviewRequest", "ArtifactPresetReview"),
    ("post", "/conversations/{conversation_id}/artifacts/{binding_id}/review-draft", "ArtifactReviewDraftRequest", "ArtifactReviewDraft"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/editing", None, "WorkspaceEditableFile"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/imports", None, "WorkspaceImportPage"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/imports/patch", None, "WorkspaceImportPatch"),
    ("post", "/conversations/{conversation_id}/workspaces/{binding_id}/imports/discard", "WorkspaceImportDiscardRequest", "WorkspaceImportPage"),
    ("post", "/conversations/{conversation_id}/workspaces/{binding_id}/imports/review", "WorkspaceImportReviewRequest", "WorkspaceImportReview"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/imports/commands/{command_id}", None, "WorkspaceImportResult"),
    ("post", "/conversations/{conversation_id}/workspaces/{binding_id}/imports/commands/{command_id}/review", "EmptyPayload", "WorkspaceImportReview"),
    ("post", "/conversations/{conversation_id}/workspaces/{binding_id}/imports/commands", "Command", "WorkspaceImportResult"),
    ("post", "/conversations/{conversation_id}/workspaces/{binding_id}/undo/review", "WorkspaceUndoReviewRequest", "WorkspaceUndoReview"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/undo/commands/{command_id}", None, "WorkspaceUndoResult"),
    ("post", "/conversations/{conversation_id}/workspaces/{binding_id}/undo/commands/{command_id}/review", "EmptyPayload", "WorkspaceUndoReview"),
    ("post", "/conversations/{conversation_id}/workspaces/{binding_id}/undo/commands", "Command", "WorkspaceUndoResult"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/processes", None, "WorkspaceProcessSnapshot"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/processes/recovery", None, "WorkspaceProcessRecoveryPage"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/processes/{process_id}/output", None, "WorkspaceProcessOutput"),
    ("post", "/conversations/{conversation_id}/workspaces/{binding_id}/processes/review", "WorkspaceProcessReviewRequest", "WorkspaceProcessReview"),
    ("get", "/tasks", None, "TaskSummaryPage"),
    ("get", "/tasks/delivery-defaults", None, "TaskDeliverySnapshot"),
    ("get", "/tasks/{task_id}/editing", None, "TaskEditorSnapshot"),
    ("get", "/tasks/{task_id}/settings", None, "TaskSettingsSnapshot"),
    ("get", "/tasks/{task_id}/webhook-configuration", None, "bytes"),
    ("post", "/tasks/{task_id}/settings-review", "TaskSettingsFields", "TaskSettingsSnapshot"),
    ("post", "/conversations/{conversation_id}/artifacts/{binding_id}/sharing-review", "ArtifactShareOptions", "ArtifactShareReview"),
    ("get", "/sharing/channels", None, "ArtifactShareChannels"),
    ("get", "/conversations/{conversation_id}/artifacts/{binding_id}/publication", None, "ArtifactPublication"),
    ("get", "/tasks/{task_id}/run-review", None, "TaskRunReview"),
    ("get", "/tasks/{task_id}/runs", None, "TaskRunPage"),
    ("get", "/tasks/{task_id}/runs/{run_id}", None, "TaskRunSummary"),
    ("get", "/conversations/{conversation_id}/artifacts/{binding_id}/exports/{export_id}", None, "ArtifactExport"),
    ("post", "/conversations/{conversation_id}/artifacts/{binding_id}/brand-suggestion", "ArtifactBrandSuggestionRequest", "ArtifactBrandSuggestion"),
    ("post", "/tasks/commands", "Command", "CommandReceipt"),
    ("get", "/knowledge/entities", None, "EntitySummaryPage"),
    ("get", "/knowledge/entities/{entity_id}", None, "KnowledgeEntityDetail"),
    ("get", "/knowledge/entities/{entity_id}/provenance", None, "KnowledgeMemoryProvenance"),
    ("get", "/knowledge/entities/{entity_id}/earlier", None, "KnowledgeEarlierText"),
    ("post", "/knowledge/entities/{entity_id}/earlier", "KnowledgeEarlierRequest", "KnowledgeEarlierResult"),
    ("get", "/knowledge/entities/{entity_id}/unasked", None, "KnowledgeUnaskedChanges"),
    ("post", "/knowledge/entities/{entity_id}/unasked", "KnowledgeUnaskedRequest", "KnowledgeUnaskedResult"),
    ("get", "/knowledge/recalls", None, "KnowledgeRecallPage"),
    ("get", "/knowledge/change-log", None, "KnowledgeMemoryChangePage"),
    ("get", "/knowledge/documents", None, "DocumentSummaryPage"),
    ("get", "/knowledge/documents/{document_id}", None, "DocumentDetail"),
    ("get", "/knowledge/documents/{document_id}/passage", None, "DocumentPassage"),
    ("get", "/settings/tools", None, "ToolCatalogPage"),
    ("get", "/settings/snapshot", None, "SettingsSnapshot"),
    ("post", "/settings/snapshot/review", "SettingsMutationRequest", "SettingsMutationReview"),
    ("get", "/settings/snapshot/commands/{command_id}", None, "SettingsMutationReceipt"),
    ("post", "/settings/snapshot/commands", "SettingsMutationCommand", "SettingsMutationReceipt"),
    ("get", "/settings/tracker/{tracker_id}/entries", None, "TrackerEntryPage"),
    ("get", "/settings/models", None, "CachedModelPage"),
    ("get", "/settings/models/state", None, "ModelsSettingsState"),
    ("post", "/settings/models/surface", "ModelSurfaceMutation", "ModelsSettingsState"),
    ("post", "/settings/models/context", "ModelContextMutation", "ModelsSettingsState"),
    ("get", "/settings/models/local-model", None, "LocalModelSettingsView"),
    ("post", "/settings/models/local-model", "LocalModelSettingsMutation", "LocalModelSettingsView"),
    ("post", "/settings/models/local-model/reload", "LocalModelReloadRequest", "LocalModelSettingsView"),
    ("post", "/settings/models/visibility", "ModelVisibilityMutation", "ModelVisibilityState"),
    ("post", "/settings/models/check", "ModelCheckRequest", "ModelCheckState"),
    ("get", "/settings/models/agents", None, "AgentRuntimeSettingsState"),
    ("post", "/settings/models/agents", "AgentRuntimeSettingsState", "AgentRuntimeSettingsState"),
    ("post", "/settings/models/agents/reset", None, "AgentRuntimeSettingsState"),
    ("get", "/settings/models/catalog-summary", None, "ModelCatalogSummary"),
    ("get", "/settings/models/catalog", None, "CachedModelPage"),
    ("post", "/settings/models/refresh", None, "ProviderCatalogRefresh"),
    ("post", "/settings/models/cameras/refresh", None, "ModelCameraList"),
    ("get", "/resources/{reference}", None, "ResourceView"),
    ("post", "/uploads", "bytes", "AttachmentView"),
    ("post", "/uploads/sessions", "UploadRequest", "UploadView"),
    ("get", "/uploads/{upload_id}", None, "UploadView"),
    ("put", "/uploads/{upload_id}/chunks", "bytes", "UploadView"),
    ("post", "/uploads/{upload_id}/complete", "UploadCompletion", "AttachmentView"),
    ("delete", "/uploads/{upload_id}", None, "UploadCancelled"),
    ("get", "/attachments/{reference}/metadata", None, "AttachmentView"),
    ("get", "/attachments/{reference}/thumbnail", None, "bytes"),
    ("get", "/attachments/{reference}/display", None, "bytes"),
    ("get", "/attachments/{reference}", None, "bytes"),
    ("post", "/attachments/{reference}/save", None, "ExportSaved"),
    ("post", "/attachments/{reference}/frame", None, "AttachmentFrame"),
    ("get", "/attachment-frames/{token}", None, "bytes"),
    ("post", "/saves", "SaveOfferRequest", "SaveOffer"),
    ("post", "/exports/reveal", "ExportRevealRequest", "ArtifactExportRevealResult"),
    ("get", "/native/bootstrap", None, "NativeBootstrapView"),
    ("post", "/native/attest", "NativeAttestationRequest", "NativeAttestationView"),
    ("post", "/native/authorize", "NativeGrantRequest", "NativeTerminalChanged"),
    ("post", "/native/revoke", "NativeGrantRequest", "NativeRevocationView"),
    ("post", "/native/selections/complete", "NativeSelectionCompleteRequest", "NativeSelectionView"),
    ("post", "/native/terminal/open", "NativeTerminalOpenRequest", "NativeTerminalView"),
    ("post", "/native/terminal/external", "NativeTerminalExternalRequest", "NativeTerminalChanged"),
    ("post", "/native/attachments/{reference}", "NativeGrantRequest", "bytes"),
    ("get", "/native/terminals/{terminal_id}", None, "NativeTerminalOutput"),
    ("post", "/native/terminals/{terminal_id}/input", "NativeTerminalInput", "NativeTerminalChanged"),
    ("post", "/native/terminals/{terminal_id}/resize", "NativeTerminalResize", "NativeTerminalChanged"),
    ("delete", "/native/terminals/{terminal_id}", None, "NativeTerminalClosed"),
    ("get", "/search", None, "SearchPage"),
    ("get", "/conversations/{conversation_id}/history", None, "TranscriptPage"),
    ("get", "/conversations/{conversation_id}/workspace", None, "ConversationWorkspace"),
    ("post", "/conversations/{conversation_id}/composer/query", "ConversationComposerQuery", "ConversationComposer"),
    ("post", "/conversations/{conversation_id}/attachments/fit", "AttachmentFitRequest", "AttachmentFitView"),
    ("post", "/conversations/{conversation_id}/composer/command", "SlashCommandRead", "SlashCommandResult"),
    ("post", "/conversations/{conversation_id}/setting-changes/undo", "SettingChangeUndoRequest", "SettingChangeUndoResult"),
    ("get", "/conversations/{conversation_id}/used-memories", None, "UsedMemoriesView"),
    ("post", "/conversations/{conversation_id}/used-memories/hold", "UsedMemoryHoldRequest", "UsedMemoryHoldResult"),
    ("post", "/conversations/{conversation_id}/used-memories/hold/undo", "UsedMemoryHoldRequest", "UsedMemoryHoldResult"),
    ("post", "/conversations/{conversation_id}/saved-memories/undo", "SavedMemoryForgetRequest", "SavedMemoryUndoResult"),
    ("post", "/conversations/{conversation_id}/saved-memories/redo", "SavedMemoryUndoRequest", "SavedMemoryUndoResult"),
    ("get", "/guides/page", None, "GuidePageView"),
    ("get", "/conversations/{conversation_id}/open", None, "ConversationOpenView"),
    ("get", "/conversations/{conversation_id}/delegated", None, "DelegatedActivityView"),
    ("get", "/conversations/{conversation_id}/delegated/{run_id}", None, "DelegatedRun"),
    ("get", "/conversations/{conversation_id}/draft", None, "DraftView"),
    ("get", "/conversations/{conversation_id}/steering", None, "ParentSteeringView"),
    ("get", "/conversations/{conversation_id}/queue", None, "ClientQueueView"),
    ("get", "/conversations/{conversation_id}/links", None, "ConversationLinkPage"),
    ("get", "/conversations/{conversation_id}/linked-chats", None, "LinkedChatNames"),
    ("put", "/conversations/{conversation_id}/draft", "DraftSave", "DraftView"),
    ("post", "/conversations/{conversation_id}/draft/handover", "DraftHandoverRequest", "DraftHandover"),
    ("get", "/conversations/{conversation_id}/answer-state", None, "AnswerStateView"),
    ("put", "/conversations/{conversation_id}/answer-state", "AnswerStateChange", "AnswerStateView"),
    ("get", "/conversations/{conversation_id}/skill-offers", None, "SkillOfferPage"),
    ("post", "/conversations/{conversation_id}/skill-offers/draft", "SkillDraftRequest", "SkillOfferPage"),
    ("post", "/conversations/{conversation_id}/skill-offers/{offer_id}/dismiss", None, "SkillOfferPage"),
    ("post", "/conversations/{conversation_id}/browser/demo/{demo_id}/draft", "SkillDemoDraftRequest", "SkillOfferPage"),
    ("post", "/skills/{name}/try", None, "SkillTryResult"),
    ("post", "/conversations/{conversation_id}/visual-page", "VisualPageRequest", "PageView"),
    ("post", "/conversations/{conversation_id}/surface-data", "SurfaceDataRequest", "SurfaceData"),
    ("get", "/conversations/{conversation_id}/products/{product_id}", None, "ProductView"),
    ("get", "/boards", None, "BoardView"),
    ("post", "/boards/pins", "BoardPinRequest", "BoardView"),
    ("delete", "/boards/pins/{pin_id}", None, "BoardView"),
    ("get", "/projects", None, "ProjectList"),
    ("post", "/projects", "ProjectCreateRequest", "ProjectView"),
    ("post", "/projects/moves", "ProjectMoveRequest", "ProjectMoveResult"),
    ("post", "/projects/{project_id}", "ProjectUpdateRequest", "ProjectView"),
    ("post", "/projects/{project_id}/delete", "ProjectDeleteRequest", "ProjectDeleteResult"),
    ("post", "/projects/{project_id}/restore", None, "ProjectRestoreResult"),
    ("get", "/conversations/{conversation_id}/documents", None, "ConversationDocuments"),
    ("post", "/conversations/{conversation_id}/documents", "ConversationDocumentsRequest", "ConversationDocuments"),
    ("get", "/projects/{project_id}/documents", None, "ProjectDocumentList"),
    ("post", "/projects/{project_id}/documents", "ProjectDocumentsAddRequest", "ProjectDocumentList"),
    ("post", "/projects/{project_id}/documents/{document_id}", "ProjectDocumentUpdateRequest", "ProjectDocumentList"),
    ("delete", "/projects/{project_id}/documents/{document_id}", None, "ProjectDocumentList"),
    ("post", "/conversations/{conversation_id}/visual-frame", "VisualFrameRequest", "VisualFrame"),
    ("post", "/resources/commands", "Command", "CommandReceipt"),
    ("post", "/resources/folder-selection", None, "FolderGrantView"),
    ("post", "/resources/folder-selection/claim", "FolderGrantClaim", "FolderGrantView"),
    ("get", "/resources/setup/deck", None, "DeckSetupOptions"),
    ("get", "/resources/setup/artifact/{mode}", None, "ArtifactSetupOptions"),
    ("get", "/resources/library/{kind}", None, "ResourceChoicePage"),
    ("get", "/conversations/{conversation_id}/artifacts/{binding_id}/preview", None, "ArtifactPreview"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/inspector", None, "WorkspaceInspector"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/changes", None, "WorkspaceChanges"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/directory", None, "WorkspaceDirectory"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/file", None, "WorkspaceFile"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/diff", None, "WorkspaceDiff"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/change-sets", None, "WorkspaceChangeSetPage"),
    ("get", "/conversations/{conversation_id}/workspaces/{binding_id}/change-sets/{change_set_id}", None, "WorkspaceChangeSetFiles"),
)
# The reads the server counts as views: what the person is looking at (a card, a panel, a screen, or what their
# click opened), read as it shows, so it never waits behind background reads. pace() paces them as views and
# every other read as a query. The two sides must count alike: a view paced as a query is sent on top of the
# page's whole view budget, and the server then refuses (429) a read the page thought it had room for.
# tests/subsystem/client_protocol/test_paced_lanes.py asks the server for the lane of each route.
VIEW_READS = (
    # A chat, its cards and its panels.
    "/conversations/{conversation_id}",
    "/conversations/{conversation_id}/open",
    "/conversations/{conversation_id}/workspace",
    "/conversations/{conversation_id}/delegated",
    "/conversations/{conversation_id}/answer-state",
    "/conversations/{conversation_id}/links",
    "/conversations/{conversation_id}/documents",
    "/conversations/{conversation_id}/used-memories",
    "/conversations/{conversation_id}/text/{message_id}",
    "/conversations/{conversation_id}/products/{product_id}",
    "/conversations/{conversation_id}/goals",
    "/conversations/{conversation_id}/goals/items/{goal_id}",
    "/conversations/{conversation_id}/goals/commands/{command_id}",
    "/conversations/{conversation_id}/actions",
    "/conversations/{conversation_id}/actions/commands/{command_id}",
    "/conversations/{conversation_id}/browser",
    "/conversations/{conversation_id}/browser/demo",
    "/conversations/{conversation_id}/browser/local-addresses",
    "/browser/sites",
    "/approvals/{approval_id}",
    "/deliveries/{delivery_id}",
    "/deleted-files/{hold_id}",
    "/guides/page",
    "/pages/{page_id}",
    "/waits",
    "/outputs",
    # A video card reads its project or edit again and again while it is made.
    "/video-edits",
    "/video-edits/{edit_id}",
    "/video-projects/{project_id}",
    # A design's panel.
    "/conversations/{conversation_id}/artifacts/{binding_id}/preview",
    "/conversations/{conversation_id}/artifacts/{binding_id}/editing",
    "/conversations/{conversation_id}/artifacts/{binding_id}/palette",
    "/conversations/{conversation_id}/artifacts/{binding_id}/lifecycle",
    "/conversations/{conversation_id}/artifacts/{binding_id}/design-controls",
    "/conversations/{conversation_id}/artifacts/{binding_id}/design-review",
    "/conversations/{conversation_id}/artifacts/{binding_id}/presentation",
    "/conversations/{conversation_id}/artifacts/{binding_id}/publication",
    "/conversations/{conversation_id}/artifacts/{binding_id}/exports/{export_id}",
    "/sharing/channels",
    # A folder's panel.
    "/conversations/{conversation_id}/workspaces/{binding_id}/directory",
    "/conversations/{conversation_id}/workspaces/{binding_id}/file",
    "/conversations/{conversation_id}/workspaces/{binding_id}/diff",
    "/conversations/{conversation_id}/workspaces/{binding_id}/change-sets/{change_set_id}",
    "/conversations/{conversation_id}/workspaces/{binding_id}/processes",
    "/conversations/{conversation_id}/workspaces/{binding_id}/processes/recovery",
    "/conversations/{conversation_id}/workspaces/{binding_id}/processes/{process_id}/output",
    "/workspace-folders",
    # Home, Buddy, Workflows, Knowledge and Apps & Skills.
    "/boards",
    "/monitor/scheduled-posts",
    "/proactive/moments/{moment_id}",
    "/buddy",
    "/buddy/packs",
    "/buddy/packs/{pack_id}",
    "/conversations/{conversation_id}/buddy",
    "/conversations/{conversation_id}/buddy/packs",
    "/conversations/{conversation_id}/buddy/packs/{pack_id}",
    "/tasks/{task_id}/run-review",
    "/tasks/{task_id}/runs",
    "/tasks/{task_id}/editing",
    "/tasks/{task_id}/settings",
    "/tasks/{task_id}/webhook-configuration",
    "/knowledge/entities/{entity_id}",
    "/knowledge/entities/{entity_id}/provenance",
    "/knowledge/entities/{entity_id}/earlier",
    "/knowledge/entities/{entity_id}/unasked",
    "/knowledge/entities/editor",
    "/knowledge/at-a-glance",
    "/knowledge/relations",
    "/knowledge/review/overview",
    "/knowledge/import/sources",
    "/knowledge/documents/{document_id}",
    "/knowledge/documents/{document_id}/passage",
    "/knowledge/forget-copies",
    "/knowledge/maintenance/commands/{command_id}/copy",
    "/integrations/detail",
    "/integrations/icons",
    # Settings and the screens that open on it.
    "/settings/snapshot",
    "/settings/models/local-model",
    "/settings/profiles",
    "/settings/profiles/items/{profile_id}",
    "/settings/profiles/items/{profile_id}/instructions",
    "/settings/profiles/{profile_ref}/receipts/{command_id}",
    "/storage/areas/{area_id}/free-up",
    "/row-bot-sandboxes",
    "/row-bot-sandboxes/{sandbox_id}/items",
    "/sandbox-standing",
)
# Reads sent as a POST, because what they ask about is too long or too private for an address. They change
# nothing, so the server counts them as reads and pace() never spends the budget for changes on them.
VIEW_POSTS = (
    "/conversations/{conversation_id}/surface-data",
    "/conversations/{conversation_id}/composer/query",
    "/conversations/{conversation_id}/composer/command",
    "/conversations/{conversation_id}/attachments/fit",
    "/conversations/{conversation_id}/files/delete-plan",
    "/conversations/{conversation_id}/artifacts/{binding_id}/document-import-preview",
    "/conversations/{conversation_id}/artifacts/{binding_id}/review-draft",
    "/conversations/{conversation_id}/artifacts/{binding_id}/preset-review",
    "/conversations/{conversation_id}/artifacts/{binding_id}/sharing-review",
    "/conversations/{conversation_id}/workspaces/{binding_id}/processes/review",
    "/conversations/{conversation_id}/workspaces/{binding_id}/imports/review",
    "/conversations/{conversation_id}/workspaces/{binding_id}/imports/commands/{command_id}/review",
    "/conversations/{conversation_id}/workspaces/{binding_id}/undo/review",
    "/conversations/{conversation_id}/workspaces/{binding_id}/undo/commands/{command_id}/review",
)
QUERY_POSTS = (
    "/approval-rules/dry-run",
    "/storage/downloads/plan",
    "/tasks/{task_id}/settings-review",
)


def paths_pattern(listed: tuple[str, ...]) -> str:
    """One regular expression for these routes, matching a path with or without its query."""
    paths = [re.sub(r"\\\{[a-z_]+\\\}", "[^/?]+", re.escape(path)).replace("/", "\\/") for path in listed]
    return "/^(?:" + "|".join(paths) + ")(?:\\?|$)/"


# Byte responses that carry synthesized speech for the browser to play.
SPEECH_OUTPUTS = ("/settings/voice/speech-test", "/read-aloud/{message_id}")


def schema_bundle() -> dict:
    """Return deterministic JSON schemas, with no environment or runtime reads."""
    return {name: model.model_json_schema() for name, model in MODELS.items()}


def ts_type(schema: dict) -> str:
    """Translate the closed DTO subset of JSON Schema to TypeScript."""
    if "$ref" in schema:
        return schema["$ref"].split("/")[-1]
    if "const" in schema:
        return json.dumps(schema["const"])
    if "enum" in schema:
        return " | ".join(json.dumps(value) for value in schema["enum"])
    if "oneOf" in schema or "anyOf" in schema:
        return " | ".join(ts_type(value) for value in schema.get("oneOf", schema.get("anyOf")))
    kind = schema.get("type")
    if kind == "array":
        return f"Array<{ts_type(schema.get('items', {}))}>"
    if kind == "object" or "properties" in schema:
        required = schema.get("required", [])
        fields = [f"{json.dumps(name)}{'' if name in required else '?'}: {ts_type(value)}"
                  for name, value in schema.get("properties", {}).items()]
        if schema.get("additionalProperties") is not False:
            fields.append("[key: string]: " + (ts_type(schema["additionalProperties"]) if isinstance(schema.get("additionalProperties"), dict) else "unknown"))
        return "{ " + "; ".join(fields) + " }"
    return {"string": "string", "boolean": "boolean", "number": "number", "integer": "number", "null": "null"}.get(kind, "unknown")


# Lists whose order the validator ignores: kept sorted, so two changes add to different lines.
UNORDERED = {"anyOf", "enum", "oneOf", "required"}


def _settled(schema):
    """The schema with its unordered lists sorted, for a stable, line-by-line diffable layout."""
    if isinstance(schema, dict):
        return {key: (sorted((_settled(item) for item in value), key=lambda item: json.dumps(item, sort_keys=True))
                      if key in UNORDERED and isinstance(value, list) else _settled(value))
                for key, value in schema.items()}
    if isinstance(schema, list):
        return [_settled(item) for item in schema]
    return schema


def _ts_declaration(name: str, schema: dict) -> str:
    """One type, one field (or union member) per line in name order: two changes rarely share a line."""
    if "$ref" not in schema and (schema.get("type") == "object" or "properties" in schema):
        required = schema.get("required", [])
        fields = [f"  {json.dumps(field)}{'' if field in required else '?'}: {ts_type(value)};"
                  for field, value in sorted(schema.get("properties", {}).items())]
        if schema.get("additionalProperties") is not False:
            extra = schema.get("additionalProperties")
            fields.append(f"  [key: string]: {ts_type(extra) if isinstance(extra, dict) else 'unknown'};")
        return "\n".join([f"export type {name} = {{", *fields, "};"])
    members = schema.get("oneOf", schema.get("anyOf")) if "$ref" not in schema else None
    if members:
        return "\n".join([f"export type {name} =", *sorted(f"  | {ts_type(member)}" for member in members)]) + ";"
    return f"export type {name} = {ts_type(schema)};"


def _compact(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _wire_map(name: str, schemas: dict) -> str:
    """A sorted map, one schema per block: each property and each union member on its own line."""
    lines = [f"const {name}: Record<string, any> = {{"]
    for schema_name, schema in sorted(_settled(schemas).items()):
        lines.append(f"{json.dumps(schema_name)}: {{")
        for key, value in sorted(schema.items()):
            if key == "properties" and isinstance(value, dict):
                lines.append('"properties": {')
                lines.extend(f"{json.dumps(field)}: {_compact(item)}," for field, item in sorted(value.items()))
                lines.append("},")
            elif key == "discriminator" and isinstance(value, dict):
                lines.append('"discriminator": {')
                for part, item in sorted(value.items()):
                    if part == "mapping" and isinstance(item, dict):
                        lines.append('"mapping": {')
                        lines.extend(f"{json.dumps(tag)}: {_compact(target)}," for tag, target in sorted(item.items()))
                        lines.append("},")
                    else:
                        lines.append(f"{json.dumps(part)}: {_compact(item)},")
                lines.append("},")
            elif key in {"oneOf", "anyOf"} and isinstance(value, list):
                lines.append(f"{json.dumps(key)}: [")
                lines.extend(f"{_compact(item)}," for item in value)
                lines.append("],")
            else:
                lines.append(f"{json.dumps(key)}: {_compact(value)},")
        lines.append("},")
    lines.append("};")
    return "\n".join(lines)


def typescript(bundle: dict) -> str:
    definitions = {}
    for schema in bundle.values():
        for name, value in schema.get("$defs", {}).items():
            if name in definitions and definitions[name] != value:
                raise ValueError(f"Conflicting schema definition: {name}")
            definitions[name] = value
    lines = ["// Generated by scripts/generate_client_platform_contracts.py. Do not edit.",
             "// A conflict in this file: take main's version and run the generator again."]
    for name, value in sorted(definitions.items()):
        lines.append(_ts_declaration(name, value))
    for name, schema in sorted(bundle.items()):
        if name not in definitions:
            lines.append(_ts_declaration(name, schema))
    # Each model once, shared by every message that uses it (the generator refuses two that differ).
    lines.append(_wire_map("wireDefs", definitions))
    messages = {}
    for name, schema in bundle.items():
        body = {key: value for key, value in schema.items() if key != "$defs"}
        # A message that is also a shared model points at it rather than repeating it.
        messages[name] = {"$ref": f"#/$defs/{name}"} if definitions.get(name) == body else body
    lines.append(_wire_map("wireSchemas", messages))
    lines.append(r'''
const wireRoot = {$defs: wireDefs};
function matches(schema: any, value: unknown, root: any): boolean {
  if (schema.$ref) return matches(root.$defs[schema.$ref.split('/').pop()], value, root);
  if (schema.const !== undefined && value !== schema.const) return false;
  if (schema.enum && !schema.enum.includes(value)) return false;
  if (schema.oneOf && schema.oneOf.filter((s: any) => matches(s, value, root)).length !== 1) return false;
  if (schema.anyOf && !schema.anyOf.some((s: any) => matches(s, value, root))) return false;
  if (schema.type === 'null') return value === null;
  if (schema.type === 'string') {
    if (typeof value !== 'string') return false;
    if (schema.minLength && [...value].length < schema.minLength) return false;
    if (schema.maxLength && [...value].length > schema.maxLength) return false;
    if (schema.pattern && !new RegExp(schema.pattern).test(value)) return false;
    if (schema.format === 'uuid' && !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value)) return false;
  }
  if (schema.type === 'boolean' && typeof value !== 'boolean') return false;
  if (schema.type === 'integer' || schema.type === 'number') {
    if (typeof value !== 'number' || !Number.isFinite(value)) return false;
    if (schema.type === 'integer' && !Number.isInteger(value)) return false;
    if (schema.minimum !== undefined && value < schema.minimum) return false;
    if (schema.maximum !== undefined && value > schema.maximum) return false;
  }
  if (schema.type === 'array') {
    if (!Array.isArray(value) || (schema.maxItems !== undefined && value.length > schema.maxItems)) return false;
    if (!value.every(v => matches(schema.items || {}, v, root))) return false;
  }
  if (schema.type === 'object') {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
    const object = value as Record<string, unknown>;
    if ((schema.required || []).some((key: string) => !(key in object))) return false;
    for (const [key, item] of Object.entries(object)) {
      const child = (schema.properties || {})[key];
      if (!child && schema.additionalProperties === false) return false;
      if (!child && typeof schema.additionalProperties === 'object' && !matches(schema.additionalProperties, item, root)) return false;
      if (child && !matches(child, item, root)) return false;
    }
  }
  return true;
}
export function isEvent(value: unknown): value is Event {
  if (!matches(wireSchemas.Event, value, wireRoot)) return false;
  const event = value as Event;
  return BigInt(event.source_sequence_start) <= BigInt(event.source_sequence_end);
}
export function isCommand(value: unknown): value is Command {
  return matches(wireSchemas.Command, value, wireRoot);
}
export function validateWire<T>(name: string, value: unknown): T {
  if (!wireSchemas[name] || !matches(wireSchemas[name], value, wireRoot))
    throw new Error('protocol_incompatible');
  if (name === 'Event' && !isEvent(value)) throw new Error('protocol_incompatible');
  if (name === 'EventPage' && !(value as EventPage).events.every(record => isEvent(record.event)))
    throw new Error('protocol_incompatible');
  return value as T;
}
function proofHeaders(proof?: SessionProof): Record<string, string> {
  return proof ? {'X-Client-Session': proof.client_session_id, 'X-CSRF-Token': proof.csrf_token} : {};
}
// Client pacing leaves headroom under the server's independently enforced
// budgets. Pending work is bounded and abortable; no mutation is replayed.
// Kept by session, not by proof: a page that reconnects resumes its session with a new proof, and the server
// goes on counting where it was.
/**
 * Where a waiting read stands. `first`: the screen on show can't draw without it. `turn`: first come, first
 * served. `later`: only a screen that isn't on show wants it; it is not sent, uses no allowance and holds nobody
 * up until a screen that wants it shows again. Only reads step aside: a write always keeps its turn.
 */
export type ReadPlace = 'first' | 'turn' | 'later';
const places = new WeakMap<AbortSignal, () => ReadPlace>();
const waitingReads = new Set<() => void>();
/** Say where the read made with this signal stands; asked again each time the line moves. */
export function placeRead(signal: AbortSignal, place: () => ReadPlace): void { places.set(signal, place); }
/** A screen showed or was left: every waiting read looks at its place again. */
export function readPlacesChanged(): void { [...waitingReads].forEach(look => look()); }
type Turn = {place: () => ReadPlace};
type Bucket = {tokens:number; at:number; waiting:number; queue:Turn[]};
const budgets = new Map<string, Map<string, Bucket>>();
function refilled(session: string, lane: string): {rate:number; bucket:Bucket} {
  let lanes = budgets.get(session);
  if (!lanes) { lanes = new Map(); budgets.set(session, lanes); }
  const [capacity, rate] = lane === 'terminal' ? [200, 100] : lane === 'query' ? [20, 2] : lane === 'view' ? [50, 4] : lane === 'media' ? [100, 20] : lane === 'observation' ? [100, 10] : [8, 1];
  const now = performance.now();
  let bucket = lanes.get(lane);
  if (!bucket) { bucket = {tokens:capacity,at:now,waiting:0,queue:[]}; lanes.set(lane,bucket); }
  bucket.tokens = Math.min(capacity, bucket.tokens + Math.max(0, now - bucket.at) * rate / 1000);
  bucket.at = now;
  return {rate, bucket};
}
async function pace(proof: SessionProof | undefined, path: string, method: string, signal?: AbortSignal, body?: unknown): Promise<void> {
  if (!proof) return;
  // What the person is looking at never waits behind background reads. The server counts exactly these as
  // views too (VIEW_READS and VIEW_POSTS in the generator).
  const view = method === 'GET' && __VIEW_READS__.test(path)
    || method === 'POST' && __VIEW_POSTS__.test(path);
  const read = method === 'GET' || method === 'POST' && __QUERY_POSTS__.test(path);
  // Following a computer-use session (about once a second) is observation.
  const observation = path.startsWith('/events') || path.startsWith('/live') || /^\/conversations\/[^/]+\/subscriptions$/.test(path) || /^\/subscriptions\/[^/]+$/.test(path)
    || method === 'GET' && /^\/conversations\/[^/]+\/computer(?:\/preview)?(?:\?|$)/.test(path);
  const type = body && typeof body === 'object' && 'type' in body ? body.type : undefined;
  const intent = body && typeof body === 'object' && 'payload' in body ? body.payload : body;
  const operation = intent && typeof intent === 'object' && 'operation' in intent ? intent.operation : undefined;
  const mcpCleanup = operation === 'disconnect' && (type === 'mcp.runtime.control' || path === '/settings/mcp/runtime/review');
  const control = method === 'POST' && path.endsWith('/commands') && ['conversation.stop', 'agent.stop', 'approval.resolve', 'mcp.runtime.install.cancel', 'document.batch.pause', 'document.batch.cancel', 'document.job.cancel'].includes(String(type))
    || method === 'POST' && /^\/conversations\/[^/]+\/computer\/commands$/.test(path)
    || method === 'DELETE' && /^\/uploads\/[^/]+$/.test(path);
  // Draft autosaves, uploads and ordinary commands consume one server bucket.
  // Stop/approval/cancel and ACK retain their independent admission paths.
  if (control || mcpCleanup || type === 'provider.subscription.cancel' || type === 'buddy.cancel' || /\/settings\/providers\/subscriptions\/(?:starts|probes)\/[^/]+\/cancel$/.test(path) || method === 'DELETE' && path === '/settings/providers/subscriptions/flows' || /^\/subscriptions\/[^/]+\/ack$/.test(path) || /\/voice\/(?:talk|realtime)\/[^/]+\/stop$/.test(path)) return;
  // The desktop terminal sends each typed key and reads its echo (B248), and so does Claude's sign-in; the
  // Browser pane sends the person's keys.
  const terminal = method !== 'DELETE' && /^\/(?:native\/terminals|settings\/providers\/claude-plan\/sign-in)\/[^/?]+(?:\/(?:input|resize))?(?:\?|$)/.test(path)
    || method === 'POST' && /^\/conversations\/[^/]+\/browser\/input$/.test(path);
  // Pictures and media a screen shows (a storyboard's frames, a chat's thumbnails, a product's photos): many at
  // once as a page opens, so they have their own lane and never hold up a card's read. The server counts
  // them in the same lane, so what the client lets through it also answers.
  const media = method === 'GET' && /^(?:\/attachments\/[^/?]+(?:\/(?:thumbnail|display))?|\/video-projects\/[^/?]+\/scenes\/[^/?]+\/frame|\/conversations\/[^/?]+\/(?:products\/[^/?]+\/images\/\d+|artifacts\/[^/?]+\/assets\/[^/?]+\/thumbnail)|(?:\/conversations\/[^/?]+)?\/buddy\/packs\/[^/?]+\/media\/[^/?]+)(?:\?|$)/.test(path)
    || method === 'POST' && /^\/attachments\/[^/?]+\/frame(?:\?|$)/.test(path);
  const lane = terminal ? 'terminal' : observation ? 'observation' : media ? 'media' : view ? 'view' : read ? 'query' : 'mutation';
  const {rate, bucket} = refilled(proof.client_session_id, lane);
  if (bucket.waiting >= 128) throw {code:'rate_limited'};
  // The chat the person is opening is what they wait for: it goes before the reads its panels and cards
  // make, and may use a little of the headroom left under the server's view budget (50 of its 60), so
  // flicking between chats never leaves the chat queued behind its own side reads.
  const opening = method === 'GET' && /^\/conversations\/[^/?]+\/open(?:\?|$)/.test(path);
  // So does what the screen on show can't draw without (`placeRead`), such as the chat list or Home: in the
  // query lane too, a little of the headroom under the server's budget (20 of its 30).
  // Otherwise first come, first served: a request that is waiting is never overtaken by
  // a newer one, so a card read can't starve behind a stream of fresh reads.
  const said = method === 'GET' && signal ? places.get(signal) : undefined;
  const turn: Turn = {place: () => opening ? 'first' : said?.() ?? 'turn'};
  if (opening) bucket.queue.unshift(turn); else bucket.queue.push(turn);
  bucket.waiting++;
  try {
    while (true) {
      signal?.throwIfAborted();
      refilled(proof.client_session_id, lane);
      const place = turn.place();
      const floor = place === 'first' ? -4 : 1;
      const index = bucket.queue.indexOf(turn);
      const ahead = bucket.queue.filter((other, at) => {
        const its = other.place();
        return its !== 'later' && (its === place ? at < index : its === 'first');
      }).length;
      if (place !== 'later' && ahead === 0 && bucket.tokens >= floor) { bucket.tokens--; return; }
      await new Promise<void>((resolve,reject) => {
        const done = () => { clearTimeout(timer); waitingReads.delete(look); signal?.removeEventListener('abort',abort); };
        const abort = () => { done(); reject(new DOMException('Cancelled','AbortError')); };
        const look = () => { done(); resolve(); };
        // One whose screen was left waits for `readPlacesChanged`, not for a turn.
        const timer = place === 'later' ? undefined : setTimeout(look, Math.max(1, Math.ceil((ahead+floor-bucket.tokens)*1000/rate)));
        waitingReads.add(look);
        signal?.addEventListener('abort',abort,{once:true});
      });
    }
  } finally {
    bucket.waiting--; bucket.queue.splice(bucket.queue.indexOf(turn), 1);
    // One called off gives its place to those behind it now, not when their old wait ends.
    if (signal?.aborted) readPlacesChanged();
  }
}
async function jsonRequest<T>(baseUrl: string, path: string, schema: string,
  proof?: SessionProof, method = 'GET', body?: unknown, key?: string, signal?: AbortSignal, keepalive = false): Promise<T> {
  const encoded = body === undefined ? undefined : JSON.stringify(body);
  await pace(proof,path,method,signal,body);
  signal?.throwIfAborted();
  const response = await fetch(`${baseUrl}/api/v1${path}`, {
    method, credentials: 'same-origin', cache: 'no-store', signal, ...(keepalive ? {keepalive: true} : {}),
    headers: {...proofHeaders(proof), ...(body === undefined ? {} : {'Content-Type': 'application/json'}),
      ...(key ? {'Idempotency-Key': key} : {})},
    body: encoded,
  });
  const value: unknown = await response.json();
  if (!response.ok) throw validateWire<Problem>('Problem', value);
  return validateWire<T>(schema, value);
}
const id = encodeURIComponent;
const query = (values: Record<string, string | number | undefined>) => '?' + new URLSearchParams(
  Object.entries(values).filter(([,v]) => v !== undefined).map(([k,v]) => [k, String(v)]));

export async function handshake(baseUrl: string, body: Handshake, signal?: AbortSignal): Promise<HandshakeView> {
  validateWire<Handshake>('Handshake', body);
  const view = await jsonRequest<HandshakeView>(baseUrl, '/handshake', 'HandshakeView', undefined, 'POST', body, undefined, signal);
  // The server counts a sign-in as one of the session's reads. It never waits here, but the next reads make room.
  refilled(view.client_session_id, 'query').bucket.tokens--;
  return view;
}
export const listConversations = (base: string, proof: SessionProof, limit = 50, cursor?: string, signal?: AbortSignal, group = 'all', project = ''): Promise<ConversationPage> =>
  jsonRequest(base, '/conversations' + query({limit,cursor,group:group === 'all' ? undefined : group,project:project || undefined}), 'ConversationPage', proof, 'GET', undefined, undefined, signal);
export const getConversation = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<ConversationView> =>
  jsonRequest(base, `/conversations/${id(conversation)}`, 'ConversationView', proof, 'GET', undefined, undefined, signal);
export const getTranscript = (base: string, proof: SessionProof, conversation: string, limit = 100, cursor?: string, signal?: AbortSignal): Promise<TranscriptPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/transcript` + query({limit,cursor}), 'TranscriptPage', proof, 'GET', undefined, undefined, signal);
export const getMessageText = (base: string, proof: SessionProof, conversation: string, message: string, cursor?: string, signal?: AbortSignal): Promise<LazyContent> =>
  jsonRequest(base, `/conversations/${id(conversation)}/text/${id(message)}` + query({cursor}), 'LazyContent', proof, 'GET', undefined, undefined, signal);
export const getChoices = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<Choices> =>
  jsonRequest(base, '/choices', 'Choices', proof, 'GET', undefined, undefined, signal);
export const searchLibrary = (base: string, proof: SessionProof, text: string, conversation_id?: string, cursor?: string, project?: string, signal?: AbortSignal): Promise<SearchPage> =>
  jsonRequest(base, '/search' + query({query:text,conversation_id,cursor,project}), 'SearchPage', proof, 'GET', undefined, undefined, signal);
export const getHistory = (base: string, proof: SessionProof, conversation: string, message_id?: string, cursor?: string, signal?: AbortSignal): Promise<TranscriptPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/history` + query({message_id,cursor}), 'TranscriptPage', proof, 'GET', undefined, undefined, signal);
export const getWorkspace = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<ConversationWorkspace> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspace`, 'ConversationWorkspace', proof, 'GET', undefined, undefined, signal);
export const queryComposer = (base: string, proof: SessionProof, conversation: string, body: ConversationComposerQuery, signal?: AbortSignal): Promise<ConversationComposer> =>
  jsonRequest(base, `/conversations/${id(conversation)}/composer/query`, 'ConversationComposer', proof, 'POST', body, undefined, signal);
/** How much of each draft file the chat's model would see (H1): read only, nothing is sent. */
export const fitAttachments = (base: string, proof: SessionProof, conversation: string, body: AttachmentFitRequest, signal?: AbortSignal): Promise<AttachmentFitView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/attachments/fit`, 'AttachmentFitView', proof, 'POST', body, undefined, signal);
export const readComposerCommand = (base: string, proof: SessionProof, conversation: string, body: SlashCommandRead, signal?: AbortSignal): Promise<SlashCommandResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/composer/command`, 'SlashCommandResult', proof, 'POST', body, undefined, signal);
export const undoSettingChange = (base: string, proof: SessionProof, conversation: string, body: SettingChangeUndoRequest, signal?: AbortSignal): Promise<SettingChangeUndoResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/setting-changes/undo`, 'SettingChangeUndoResult', proof, 'POST', validateWire<SettingChangeUndoRequest>('SettingChangeUndoRequest', body), undefined, signal);
export const getUsedMemories = (base: string, proof: SessionProof, conversation: string, message_id: string, signal?: AbortSignal): Promise<UsedMemoriesView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/used-memories` + query({message_id}), 'UsedMemoriesView', proof, 'GET', undefined, undefined, signal);
export const holdUsedMemoryForReview = (base: string, proof: SessionProof, conversation: string, body: UsedMemoryHoldRequest, signal?: AbortSignal): Promise<UsedMemoryHoldResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/used-memories/hold`, 'UsedMemoryHoldResult', proof, 'POST', validateWire<UsedMemoryHoldRequest>('UsedMemoryHoldRequest', body), undefined, signal);
export const undoHoldUsedMemory = (base: string, proof: SessionProof, conversation: string, body: UsedMemoryHoldRequest, signal?: AbortSignal): Promise<UsedMemoryHoldResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/used-memories/hold/undo`, 'UsedMemoryHoldResult', proof, 'POST', validateWire<UsedMemoryHoldRequest>('UsedMemoryHoldRequest', body), undefined, signal);
export const forgetSavedMemory = (base: string, proof: SessionProof, conversation: string, body: SavedMemoryForgetRequest, signal?: AbortSignal): Promise<SavedMemoryUndoResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/saved-memories/undo`, 'SavedMemoryUndoResult', proof, 'POST', validateWire<SavedMemoryForgetRequest>('SavedMemoryForgetRequest', body), undefined, signal);
export const restoreSavedMemory = (base: string, proof: SessionProof, conversation: string, body: SavedMemoryUndoRequest, signal?: AbortSignal): Promise<SavedMemoryUndoResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/saved-memories/redo`, 'SavedMemoryUndoResult', proof, 'POST', validateWire<SavedMemoryUndoRequest>('SavedMemoryUndoRequest', body), undefined, signal);
export const getGuidePage = (base: string, proof: SessionProof, route: string, signal?: AbortSignal): Promise<GuidePageView> =>
  jsonRequest(base, '/guides/page' + query({route}), 'GuidePageView', proof, 'GET', undefined, undefined, signal);
export const openConversation = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<ConversationOpenView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/open`, 'ConversationOpenView', proof, 'GET', undefined, undefined, signal);
export const getDraft = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<DraftView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/draft`, 'DraftView', proof, 'GET', undefined, undefined, signal);
export const getDelegatedActivity = (base: string, proof: SessionProof, conversation: string, cursor?: string, signal?: AbortSignal): Promise<DelegatedActivityView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/delegated` + query({cursor}), 'DelegatedActivityView', proof, 'GET', undefined, undefined, signal);
export const getDelegatedRun = (base: string, proof: SessionProof, conversation: string, run: string, signal?: AbortSignal): Promise<DelegatedRun> =>
  jsonRequest(base, `/conversations/${id(conversation)}/delegated/${id(run)}`, 'DelegatedRun', proof, 'GET', undefined, undefined, signal);
export const getQueue = (base: string, proof: SessionProof, conversation: string, generation_id?: string, cursor?: string, signal?: AbortSignal): Promise<ClientQueueView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/queue` + query({generation_id,cursor}), 'ClientQueueView', proof, 'GET', undefined, undefined, signal);
/** The conversations this one started or proposed, with their state (5.3.1 C). */
export const getConversationLinks = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<ConversationLinkPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/links`, 'ConversationLinkPage', proof, 'GET', undefined, undefined, signal);
/** The names of the chats an answer in this one links to. */
export const getLinkedChats = (base: string, proof: SessionProof, conversation: string, ids: string[], signal?: AbortSignal): Promise<LinkedChatNames> =>
  jsonRequest(base, `/conversations/${id(conversation)}/linked-chats` + query({ids: ids.join(',')}), 'LinkedChatNames', proof, 'GET', undefined, undefined, signal);
/** Messages that have not been sent or discarded yet, oldest first, in one page. */
export const getWaitingMessages = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<ClientQueueView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/queue` + query({waiting:'true',limit:256}), 'ClientQueueView', proof, 'GET', undefined, undefined, signal);
export const getSteering = (base: string, proof: SessionProof, conversation: string, generation_id?: string, cursor?: string, signal?: AbortSignal): Promise<ParentSteeringView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/steering` + query({generation_id,cursor}), 'ParentSteeringView', proof, 'GET', undefined, undefined, signal);
export const saveDraft = (base: string, proof: SessionProof, conversation: string, body: DraftSave, signal?: AbortSignal): Promise<DraftView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/draft`, 'DraftView', proof, 'PUT', body, undefined, signal);
/** An incognito chat's text from before it stayed in its window: one window takes it, once. */
export const handOverDraft = (base: string, proof: SessionProof, conversation: string, body: DraftHandoverRequest, signal?: AbortSignal): Promise<DraftHandover> =>
  jsonRequest(base, `/conversations/${id(conversation)}/draft/handover`, 'DraftHandover', proof, 'POST', body, undefined, signal);
/** The person's ticks and sent choices on a chat's answer components (F3). */
export const getAnswerState = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<AnswerStateView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/answer-state`, 'AnswerStateView', proof, 'GET', undefined, undefined, signal);
export const saveAnswerState = (base: string, proof: SessionProof, conversation: string, body: AnswerStateChange, signal?: AbortSignal): Promise<AnswerStateView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/answer-state`, 'AnswerStateView', proof, 'PUT', body, undefined, signal);
/** "Save as a skill" (C1): a chat's offers and drafts; drafting one; "Not now". */
export const getSkillOffers = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<SkillOfferPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/skill-offers`, 'SkillOfferPage', proof, 'GET', undefined, undefined, signal);
export const draftSkill = (base: string, proof: SessionProof, conversation: string, body: SkillDraftRequest, signal?: AbortSignal): Promise<SkillOfferPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/skill-offers/draft`, 'SkillOfferPage', proof, 'POST', body, undefined, signal);
export const dismissSkillOffer = (base: string, proof: SessionProof, conversation: string, offer: string, signal?: AbortSignal): Promise<SkillOfferPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/skill-offers/${id(offer)}/dismiss`, 'SkillOfferPage', proof, 'POST', undefined, undefined, signal);
/** Show Row-Bot how (C3): draft a skill from the steps the person showed; Try it opens a chat with it pinned. */
export const draftDemoSkill = (base: string, proof: SessionProof, conversation: string, demo: string, body: SkillDemoDraftRequest, signal?: AbortSignal): Promise<SkillOfferPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/browser/demo/${id(demo)}/draft`, 'SkillOfferPage', proof, 'POST', validateWire('SkillDemoDraftRequest', body), undefined, signal);
export const trySkill = (base: string, proof: SessionProof, name: string, signal?: AbortSignal): Promise<SkillTryResult> =>
  jsonRequest(base, `/skills/${id(name)}/try`, 'SkillTryResult', proof, 'POST', undefined, undefined, signal);
/** The values of a surface's sources, read on this computer for this client only (generative UI). */
export const getSurfaceData = (base: string, proof: SessionProof, conversation: string, body: SurfaceDataRequest, signal?: AbortSignal): Promise<SurfaceData> =>
  jsonRequest(base, `/conversations/${id(conversation)}/surface-data`, 'SurfaceData', proof, 'POST', body, undefined, signal);
/** The Home Board (generative UI): pinned surfaces; pin one; unpin one. */
export const getBoard = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<BoardView> =>
  jsonRequest(base, `/boards`, 'BoardView', proof, 'GET', undefined, undefined, signal);
export const pinToBoard = (base: string, proof: SessionProof, body: BoardPinRequest, signal?: AbortSignal): Promise<BoardView> =>
  jsonRequest(base, `/boards/pins`, 'BoardView', proof, 'POST', body, undefined, signal);
export const unpinFromBoard = (base: string, proof: SessionProof, pin: string, signal?: AbortSignal): Promise<BoardView> =>
  jsonRequest(base, `/boards/pins/${id(pin)}`, 'BoardView', proof, 'DELETE', undefined, undefined, signal);
/** Projects (5.6): list, make, edit (or archive), move chats in and out, delete with Undo, and Undo. */
export const listProjects = (base: string, proof: SessionProof, archived = false, signal?: AbortSignal): Promise<ProjectList> =>
  jsonRequest(base, '/projects' + (archived ? '?archived=true' : ''), 'ProjectList', proof, 'GET', undefined, undefined, signal);
export const createProject = (base: string, proof: SessionProof, body: ProjectCreateRequest, signal?: AbortSignal): Promise<ProjectView> =>
  jsonRequest(base, '/projects', 'ProjectView', proof, 'POST', body, undefined, signal);
export const moveToProject = (base: string, proof: SessionProof, body: ProjectMoveRequest, signal?: AbortSignal): Promise<ProjectMoveResult> =>
  jsonRequest(base, '/projects/moves', 'ProjectMoveResult', proof, 'POST', body, undefined, signal);
export const updateProject = (base: string, proof: SessionProof, project: string, body: ProjectUpdateRequest, signal?: AbortSignal): Promise<ProjectView> =>
  jsonRequest(base, `/projects/${id(project)}`, 'ProjectView', proof, 'POST', body, undefined, signal);
export const deleteProject = (base: string, proof: SessionProof, project: string, body: ProjectDeleteRequest, signal?: AbortSignal): Promise<ProjectDeleteResult> =>
  jsonRequest(base, `/projects/${id(project)}/delete`, 'ProjectDeleteResult', proof, 'POST', body, undefined, signal);
export const restoreProject = (base: string, proof: SessionProof, project: string, signal?: AbortSignal): Promise<ProjectRestoreResult> =>
  jsonRequest(base, `/projects/${id(project)}/restore`, 'ProjectRestoreResult', proof, 'POST', undefined, undefined, signal);
/** A project's documents (5.6 P4): list, add from Knowledge, Always include on or off, take one out. */
export const getConversationDocuments = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<ConversationDocuments> =>
  jsonRequest(base, `/conversations/${id(conversation)}/documents`, 'ConversationDocuments', proof, 'GET', undefined, undefined, signal);
export const pointConversationAt = (base: string, proof: SessionProof, conversation: string, body: ConversationDocumentsRequest, signal?: AbortSignal): Promise<ConversationDocuments> =>
  jsonRequest(base, `/conversations/${id(conversation)}/documents`, 'ConversationDocuments', proof, 'POST', body, undefined, signal);
export const listProjectDocuments = (base: string, proof: SessionProof, project: string, signal?: AbortSignal): Promise<ProjectDocumentList> =>
  jsonRequest(base, `/projects/${id(project)}/documents`, 'ProjectDocumentList', proof, 'GET', undefined, undefined, signal);
export const addProjectDocuments = (base: string, proof: SessionProof, project: string, body: ProjectDocumentsAddRequest, signal?: AbortSignal): Promise<ProjectDocumentList> =>
  jsonRequest(base, `/projects/${id(project)}/documents`, 'ProjectDocumentList', proof, 'POST', body, undefined, signal);
export const updateProjectDocument = (base: string, proof: SessionProof, project: string, document: string, body: ProjectDocumentUpdateRequest, signal?: AbortSignal): Promise<ProjectDocumentList> =>
  jsonRequest(base, `/projects/${id(project)}/documents/${id(document)}`, 'ProjectDocumentList', proof, 'POST', body, undefined, signal);
export const removeProjectDocument = (base: string, proof: SessionProof, project: string, document: string, signal?: AbortSignal): Promise<ProjectDocumentList> =>
  jsonRequest(base, `/projects/${id(project)}/documents/${id(document)}`, 'ProjectDocumentList', proof, 'DELETE', undefined, undefined, signal);
/** One frame address for a visual in a reply (F3): served once, sandboxed, no network. */
export const createVisualFrame = (base: string, proof: SessionProof, conversation: string, body: VisualFrameRequest, signal?: AbortSignal): Promise<VisualFrame> =>
  jsonRequest(base, `/conversations/${id(conversation)}/visual-frame`, 'VisualFrame', proof, 'POST', body, undefined, signal);
/** The person's "Open as page" on a visual in a reply (F3). */
export const createVisualPage = (base: string, proof: SessionProof, conversation: string, body: VisualPageRequest, signal?: AbortSignal): Promise<PageView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/visual-page`, 'PageView', proof, 'POST', body, undefined, signal);
export const getResourceLibrary = (base: string, proof: SessionProof, kind: 'artifact'|'workspace', cursor?: string, signal?: AbortSignal): Promise<ResourceChoicePage> =>
  jsonRequest(base, `/resources/library/${kind}` + query({cursor}), 'ResourceChoicePage', proof, 'GET', undefined, undefined, signal);
export const getDeckSetup = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<DeckSetupOptions> =>
  jsonRequest(base, '/resources/setup/deck', 'DeckSetupOptions', proof, 'GET', undefined, undefined, signal);
export const getArtifactSetup = (base: string, mode: ArtifactSetupOptions['mode'], proof: SessionProof, signal?: AbortSignal): Promise<ArtifactSetupOptions> =>
  jsonRequest(base, '/resources/setup/artifact/' + id(mode ?? 'deck'), 'ArtifactSetupOptions', proof, 'GET', undefined, undefined, signal);
export const getProviderStatus = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ProviderStatusSnapshot> =>
  jsonRequest(base, '/settings/providers', 'ProviderStatusSnapshot', proof, 'GET', undefined, undefined, signal);
export const getLiveProviderStatus = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ProviderLiveSnapshot> =>
  jsonRequest(base, '/settings/providers/live', 'ProviderLiveSnapshot', proof, 'GET', undefined, undefined, signal);
export const refreshLiveProvider = (base: string, proof: SessionProof, provider: string, signal?: AbortSignal): Promise<ProviderCatalogRefresh> =>
  jsonRequest(base, `/settings/providers/live/${id(provider)}/refresh`, 'ProviderCatalogRefresh', proof, 'POST', undefined, undefined, signal);
export const getLiveProviderRefresh = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ProviderCatalogRefresh> =>
  jsonRequest(base, '/settings/providers/live/refresh', 'ProviderCatalogRefresh', proof, 'GET', undefined, undefined, signal);
export const testLiveProviderRuntime = (base: string, proof: SessionProof, provider: string, signal?: AbortSignal): Promise<ProviderRuntimeProbe> =>
  jsonRequest(base, `/settings/providers/live/${id(provider)}/runtime-test`, 'ProviderRuntimeProbe', proof, 'POST', undefined, undefined, signal);
export const getClaudeCodeInstall = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ClaudeCodeInstallState> =>
  jsonRequest(base, '/settings/providers/claude-plan/install', 'ClaudeCodeInstallState', proof, 'GET', undefined, undefined, signal);
export const installClaudeCode = (base: string, proof: SessionProof, body: ClaudeCodeInstallRequest, signal?: AbortSignal): Promise<ClaudeCodeInstallState> =>
  jsonRequest(base, '/settings/providers/claude-plan/install', 'ClaudeCodeInstallState', proof, 'POST', body, undefined, signal);
export const openClaudeSignIn = (base: string, proof: SessionProof, body: ClaudeSignInOpenRequest, signal?: AbortSignal): Promise<ClaudeSignInView> =>
  jsonRequest(base, '/settings/providers/claude-plan/sign-in', 'ClaudeSignInView', proof, 'POST', body, undefined, signal);
export const readClaudeSignIn = (base: string, proof: SessionProof, signIn: string, cursor = 0, signal?: AbortSignal): Promise<ClaudeSignInOutput> =>
  jsonRequest(base, `/settings/providers/claude-plan/sign-in/${id(signIn)}` + query({cursor}), 'ClaudeSignInOutput', proof, 'GET', undefined, undefined, signal);
export const writeClaudeSignIn = (base: string, proof: SessionProof, signIn: string, body: NativeTerminalInput, signal?: AbortSignal): Promise<NativeTerminalChanged> =>
  jsonRequest(base, `/settings/providers/claude-plan/sign-in/${id(signIn)}/input`, 'NativeTerminalChanged', proof, 'POST', body, undefined, signal);
export const resizeClaudeSignIn = (base: string, proof: SessionProof, signIn: string, body: NativeTerminalResize, signal?: AbortSignal): Promise<NativeTerminalChanged> =>
  jsonRequest(base, `/settings/providers/claude-plan/sign-in/${id(signIn)}/resize`, 'NativeTerminalChanged', proof, 'POST', body, undefined, signal);
export const closeClaudeSignIn = (base: string, proof: SessionProof, signIn: string, signal?: AbortSignal): Promise<NativeTerminalClosed> =>
  jsonRequest(base, `/settings/providers/claude-plan/sign-in/${id(signIn)}`, 'NativeTerminalClosed', proof, 'DELETE', undefined, undefined, signal);
export const getSavedEntities = (base: string, proof: SessionProof, search = '', entity_type?: string, status?: string, source?: string, tier?: string, limit = 25, cursor?: string, signal?: AbortSignal, project = ''): Promise<EntitySummaryPage> =>
  jsonRequest(base, '/knowledge/entities' + query({query:search, entity_type, status, source, tier, limit, cursor, project: project || undefined}), 'EntitySummaryPage', proof, 'GET', undefined, undefined, signal);
export const getKnowledgeGraph = (base: string, proof: SessionProof, limit = 250, signal?: AbortSignal, project = ''): Promise<KnowledgeGraphSnapshot> =>
  jsonRequest(base, '/knowledge/graph' + query({limit, project: project || undefined}), 'KnowledgeGraphSnapshot', proof, 'GET', undefined, undefined, signal);
export const getMonitorSnapshot = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<MonitorSnapshot> =>
  jsonRequest(base, '/monitor', 'MonitorSnapshot', proof, 'GET', undefined, undefined, signal);
/** Every background process (F1, F6), or one conversation's: running ones first. */
export const getBackgroundProcesses = (base: string, proof: SessionProof, conversation_id?: string, signal?: AbortSignal): Promise<BackgroundProcessPage> =>
  jsonRequest(base, '/processes' + query({conversation_id}), 'BackgroundProcessPage', proof, 'GET', undefined, undefined, signal);
export const getBackgroundProcess = (base: string, proof: SessionProof, process: string, signal?: AbortSignal): Promise<BackgroundProcessView> =>
  jsonRequest(base, `/processes/${id(process)}`, 'BackgroundProcessView', proof, 'GET', undefined, undefined, signal);
export const getBackgroundProcessOutput = (base: string, proof: SessionProof, process: string, after = 0, limit = 65536, signal?: AbortSignal): Promise<BackgroundProcessOutput> =>
  jsonRequest(base, `/processes/${id(process)}/output` + query({after,limit}), 'BackgroundProcessOutput', proof, 'GET', undefined, undefined, signal);
/** Stop a background process and everything it started; it needs no approval. */
export const stopBackgroundProcess = (base: string, proof: SessionProof, process: string, signal?: AbortSignal): Promise<BackgroundProcessView> =>
  jsonRequest(base, `/processes/${id(process)}/stop`, 'BackgroundProcessView', proof, 'POST', undefined, undefined, signal);
/** Every recording (F2), or one conversation's: running ones first. */
export const getRecordings = (base: string, proof: SessionProof, conversation_id?: string, signal?: AbortSignal): Promise<RecordingPage> =>
  jsonRequest(base, '/recordings' + query({conversation_id}), 'RecordingPage', proof, 'GET', undefined, undefined, signal);
export const getRecording = (base: string, proof: SessionProof, recording: string, signal?: AbortSignal): Promise<RecordingView> =>
  jsonRequest(base, `/recordings/${id(recording)}`, 'RecordingView', proof, 'GET', undefined, undefined, signal);
/** Stop a recording; its video is saved to its conversation's files. It needs no approval. */
export const stopRecording = (base: string, proof: SessionProof, recording: string, signal?: AbortSignal): Promise<RecordingView> =>
  jsonRequest(base, `/recordings/${id(recording)}/stop`, 'RecordingView', proof, 'POST', undefined, undefined, signal);
/** Try again to save a recording whose video couldn't be saved to its chat and was kept. */
export const saveRecording = (base: string, proof: SessionProof, recording: string, signal?: AbortSignal): Promise<RecordingView> =>
  jsonRequest(base, `/recordings/${id(recording)}/save`, 'RecordingView', proof, 'POST', undefined, undefined, signal);
/** Show a kept recording in its folder, on Row-Bot's own computer only. */
export const revealRecording = (base: string, proof: SessionProof, recording: string, signal?: AbortSignal): Promise<ArtifactExportRevealResult> =>
  jsonRequest(base, `/recordings/${id(recording)}/reveal`, 'ArtifactExportRevealResult', proof, 'POST', undefined, undefined, signal);
/** The folders in one folder of the Developer workspace root (F19): folders only, checked against the root. */
export const getWorkspaceFolders = (base: string, proof: SessionProof, path = '', signal?: AbortSignal): Promise<WorkspaceFolderPage> =>
  jsonRequest(base, '/workspace-folders' + query({path: path || undefined}), 'WorkspaceFolderPage', proof, 'GET', undefined, undefined, signal);
/** A conversation's code folder's sandbox (F18): Docker, its image, what Prepare would install, the latest job. */
export const getConversationSandbox = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<SandboxStatusView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/sandbox`, 'SandboxStatusView', proof, 'GET', undefined, undefined, signal);
/** Prepare sandbox, confirmed by the person: the network is on for the install only. Block refuses it. */
export const prepareConversationSandbox = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<SandboxJobView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/sandbox/prepare`, 'SandboxJobView', proof, 'POST', {confirmed: true}, undefined, signal);
/** Download the sandbox image, confirmed by the person. */
export const pullConversationSandboxImage = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<SandboxJobView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/sandbox/pull`, 'SandboxJobView', proof, 'POST', {confirmed: true}, undefined, signal);
/** Every sandbox job (F18), or one conversation's: running ones first. */
export const getSandboxJobs = (base: string, proof: SessionProof, conversation_id?: string, signal?: AbortSignal): Promise<SandboxJobPage> =>
  jsonRequest(base, '/sandbox-jobs' + query({conversation_id}), 'SandboxJobPage', proof, 'GET', undefined, undefined, signal);
export const getSandboxJob = (base: string, proof: SessionProof, job: string, signal?: AbortSignal): Promise<SandboxJobView> =>
  jsonRequest(base, `/sandbox-jobs/${id(job)}`, 'SandboxJobView', proof, 'GET', undefined, undefined, signal);
/** Stop a sandbox job; the network goes off again. It needs no approval. */
export const stopSandboxJob = (base: string, proof: SessionProof, job: string, signal?: AbortSignal): Promise<SandboxJobView> =>
  jsonRequest(base, `/sandbox-jobs/${id(job)}/stop`, 'SandboxJobView', proof, 'POST', undefined, undefined, signal);
/** Every video edit (F3), or one conversation's: running ones first. */
export const getVideoEdits = (base: string, proof: SessionProof, conversation_id?: string, signal?: AbortSignal): Promise<VideoEditPage> =>
  jsonRequest(base, '/video-edits' + query({conversation_id}), 'VideoEditPage', proof, 'GET', undefined, undefined, signal);
export const getVideoEdit = (base: string, proof: SessionProof, edit: string, signal?: AbortSignal): Promise<VideoEditView> =>
  jsonRequest(base, `/video-edits/${id(edit)}`, 'VideoEditView', proof, 'GET', undefined, undefined, signal);
/** Stop a video edit; nothing is saved. It needs no approval. */
export const stopVideoEdit = (base: string, proof: SessionProof, edit: string, signal?: AbortSignal): Promise<VideoEditView> =>
  jsonRequest(base, `/video-edits/${id(edit)}/stop`, 'VideoEditView', proof, 'POST', undefined, undefined, signal);
/** A video project (5.3.1 B3) at one version (the latest by default). */
export const getVideoProject = (base: string, proof: SessionProof, project: string, version?: number, signal?: AbortSignal): Promise<VideoProjectView> =>
  jsonRequest(base, `/video-projects/${id(project)}` + query({version: version === undefined ? undefined : String(version)}), 'VideoProjectView', proof, 'GET', undefined, undefined, signal);
/** The person's change: a new version made on ``base``, then its video. */
export const changeVideoProject = (base: string, proof: SessionProof, project: string, body: VideoProjectChange, signal?: AbortSignal): Promise<VideoProjectView> =>
  jsonRequest(base, `/video-projects/${id(project)}`, 'VideoProjectView', proof, 'PUT', validateWire('VideoProjectChange', body), undefined, signal);
/** Back to an earlier version, as a new version. */
export const restoreVideoProject = (base: string, proof: SessionProof, project: string, body: VideoProjectRestore, signal?: AbortSignal): Promise<VideoProjectView> =>
  jsonRequest(base, `/video-projects/${id(project)}/restore`, 'VideoProjectView', proof, 'POST', validateWire('VideoProjectRestore', body), undefined, signal);
export const stopVideoProject = (base: string, proof: SessionProof, project: string, body: VideoProjectStop, signal?: AbortSignal): Promise<VideoProjectView> =>
  jsonRequest(base, `/video-projects/${id(project)}/stop`, 'VideoProjectView', proof, 'POST', validateWire('VideoProjectStop', body), undefined, signal);
/** What conversations wait for (5.3.1); a stopped one starts nothing. */
export const getWaits = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<WaitPage> =>
  jsonRequest(base, '/waits', 'WaitPage', proof, 'GET', undefined, undefined, signal);
/** *keepalive*: it still reaches the server when the page goes away (a watch put away as its workflow is saved). */
export const stopWait = (base: string, proof: SessionProof, wait: string, signal?: AbortSignal, keepalive = false): Promise<WaitPage> =>
  jsonRequest(base, `/waits/${id(wait)}/stop`, 'WaitPage', proof, 'POST', undefined, undefined, signal, keepalive);
/** The watch card's Pause, Resume, Check now and Extend; /watch with no model call (B4). */
export const controlWatch = (base: string, proof: SessionProof, wait: string, body: WatchControl, signal?: AbortSignal): Promise<WaitPage> =>
  jsonRequest(base, `/waits/${id(wait)}/control`, 'WaitPage', proof, 'POST', validateWire('WatchControl', body), undefined, signal);
export const setWatch = (base: string, proof: SessionProof, conversation: string, body: WatchCreate, signal?: AbortSignal): Promise<WaitPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/watches`, 'WaitPage', proof, 'POST', validateWire('WatchCreate', body), undefined, signal);
/** The activity log (D1): every tool action, its outcome and who decided; its CSV and the person's Clear. */
export type ActivityFilters = {before?: number; limit?: number; surface?: ActivityExportRequest['surface']; outcome?: ActivityExportRequest['outcome']; conversation?: string; q?: string};
export const getActivity = (base: string, proof: SessionProof, filters: ActivityFilters = {}, signal?: AbortSignal): Promise<ActivityPage> =>
  jsonRequest(base, '/activity' + query({before: filters.before, limit: filters.limit, surface: filters.surface || undefined, outcome: filters.outcome || undefined, conversation: filters.conversation || undefined, q: filters.q || undefined}), 'ActivityPage', proof, 'GET', undefined, undefined, signal);
export const getActivitySummary = (base: string, proof: SessionProof, since: number, signal?: AbortSignal): Promise<ActivitySummary> =>
  jsonRequest(base, '/activity/summary' + query({since}), 'ActivitySummary', proof, 'GET', undefined, undefined, signal);
export const exportActivity = (base: string, proof: SessionProof, body: ActivityExportRequest, signal?: AbortSignal): Promise<SaveOffer> =>
  jsonRequest(base, '/activity/export', 'SaveOffer', proof, 'POST', validateWire('ActivityExportRequest', body), undefined, signal);
export const clearActivity = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ActivityCleared> =>
  jsonRequest(base, '/activity', 'ActivityCleared', proof, 'DELETE', undefined, undefined, signal);
/** Always allow (D1): the person's standing rules, made only from a real card; "Would this have asked?". */
export const getApprovalRules = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ApprovalRulePage> =>
  jsonRequest(base, '/approval-rules', 'ApprovalRulePage', proof, 'GET', undefined, undefined, signal);
export const createApprovalRule = (base: string, proof: SessionProof, body: ApprovalRuleCreate, signal?: AbortSignal): Promise<ApprovalRuleView> =>
  jsonRequest(base, '/approval-rules', 'ApprovalRuleView', proof, 'POST', validateWire('ApprovalRuleCreate', body), undefined, signal);
export const updateApprovalRule = (base: string, proof: SessionProof, rule: string, body: ApprovalRuleUpdate, signal?: AbortSignal): Promise<ApprovalRuleView> =>
  jsonRequest(base, `/approval-rules/${id(rule)}`, 'ApprovalRuleView', proof, 'PUT', validateWire('ApprovalRuleUpdate', body), undefined, signal);
export const deleteApprovalRule = (base: string, proof: SessionProof, rule: string, signal?: AbortSignal): Promise<ApprovalRulePage> =>
  jsonRequest(base, `/approval-rules/${id(rule)}`, 'ApprovalRulePage', proof, 'DELETE', undefined, undefined, signal);
export const dryRunApprovalRule = (base: string, proof: SessionProof, body: ApprovalRuleDryRunRequest, signal?: AbortSignal): Promise<ApprovalRuleDryRun> =>
  jsonRequest(base, '/approval-rules/dry-run', 'ApprovalRuleDryRun', proof, 'POST', validateWire('ApprovalRuleDryRunRequest', body), undefined, signal);
/** Proactive Row-Bot: For you, "Why this?", feedback, the Activity log, settings, rules and drafts. */
export const getProactiveMoments = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ProactiveMomentPage> =>
  jsonRequest(base, '/proactive/moments', 'ProactiveMomentPage', proof, 'GET', undefined, undefined, signal);
export const getProactiveMoment = (base: string, proof: SessionProof, moment: string, signal?: AbortSignal): Promise<ProactiveMomentDetail> =>
  jsonRequest(base, `/proactive/moments/${id(moment)}`, 'ProactiveMomentDetail', proof, 'GET', undefined, undefined, signal);
export const sendProactiveFeedback = (base: string, proof: SessionProof, moment: string, body: ProactiveFeedback, signal?: AbortSignal): Promise<ProactiveMomentDetail> =>
  jsonRequest(base, `/proactive/moments/${id(moment)}/feedback`, 'ProactiveMomentDetail', proof, 'POST', validateWire('ProactiveFeedback', body), undefined, signal);
export const getProactiveActivity = (base: string, proof: SessionProof, before?: number, limit?: number, signal?: AbortSignal): Promise<ProactiveActivityPage> =>
  jsonRequest(base, '/proactive/activity' + query({before, limit}), 'ProactiveActivityPage', proof, 'GET', undefined, undefined, signal);
export const getProactiveSettings = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ProactiveSettingsView> =>
  jsonRequest(base, '/proactive/settings', 'ProactiveSettingsView', proof, 'GET', undefined, undefined, signal);
export const changeProactiveSettings = (base: string, proof: SessionProof, body: ProactiveSettingsChange, signal?: AbortSignal): Promise<ProactiveSettingsView> =>
  jsonRequest(base, '/proactive/settings', 'ProactiveSettingsView', proof, 'PUT', validateWire('ProactiveSettingsChange', body), undefined, signal);
export const addProactiveRule = (base: string, proof: SessionProof, body: ProactiveRuleWrite, signal?: AbortSignal): Promise<ProactiveSettingsView> =>
  jsonRequest(base, '/proactive/rules', 'ProactiveSettingsView', proof, 'POST', validateWire('ProactiveRuleWrite', body), undefined, signal);
export const changeProactiveRule = (base: string, proof: SessionProof, rule: string, body: ProactiveRuleWrite, signal?: AbortSignal): Promise<ProactiveSettingsView> =>
  jsonRequest(base, `/proactive/rules/${id(rule)}`, 'ProactiveSettingsView', proof, 'PUT', validateWire('ProactiveRuleWrite', body), undefined, signal);
export const deleteProactiveRule = (base: string, proof: SessionProof, rule: string, signal?: AbortSignal): Promise<ProactiveSettingsView> =>
  jsonRequest(base, `/proactive/rules/${id(rule)}`, 'ProactiveSettingsView', proof, 'DELETE', undefined, undefined, signal);
export const getProactiveDrafts = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ProactiveDraftPage> =>
  jsonRequest(base, '/proactive/drafts', 'ProactiveDraftPage', proof, 'GET', undefined, undefined, signal);
export const getProactiveDraft = (base: string, proof: SessionProof, draft: string, signal?: AbortSignal): Promise<ProactiveDraftView> =>
  jsonRequest(base, `/proactive/drafts/${id(draft)}`, 'ProactiveDraftView', proof, 'GET', undefined, undefined, signal);
export const saveProactiveDraft = (base: string, proof: SessionProof, draft: string, body: ProactiveDraftEdit, signal?: AbortSignal): Promise<ProactiveDraftView> =>
  jsonRequest(base, `/proactive/drafts/${id(draft)}`, 'ProactiveDraftView', proof, 'PUT', validateWire('ProactiveDraftEdit', body), undefined, signal);
/** Sending a drafted reply: the first call shows its approval card (always); only the answer can send it. */
export const askToSendProactiveDraft = (base: string, proof: SessionProof, draft: string, signal?: AbortSignal): Promise<ProactiveDraftView> =>
  jsonRequest(base, `/proactive/drafts/${id(draft)}/send`, 'ProactiveDraftView', proof, 'POST', undefined, undefined, signal);
export const answerProactiveDraftSend = (base: string, proof: SessionProof, draft: string, body: ProactiveDraftSendAnswer, signal?: AbortSignal): Promise<ProactiveDraftSendOutcome> =>
  jsonRequest(base, `/proactive/drafts/${id(draft)}/send/answer`, 'ProactiveDraftSendOutcome', proof, 'POST', validateWire('ProactiveDraftSendAnswer', body), undefined, signal);
export const getProactivePreview = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ProactivePreview> =>
  jsonRequest(base, '/proactive/preview', 'ProactivePreview', proof, 'GET', undefined, undefined, signal);
export const getPayments = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<PaymentsView> =>
  jsonRequest(base, '/payments', 'PaymentsView', proof, 'GET', undefined, undefined, signal);
export const changePaymentsSettings = (base: string, proof: SessionProof, body: PaymentsSettingsChange, signal?: AbortSignal): Promise<PaymentsView> =>
  jsonRequest(base, '/payments/settings', 'PaymentsView', proof, 'PUT', validateWire('PaymentsSettingsChange', body), undefined, signal);
export const pausePayments = (base: string, proof: SessionProof, body: PaymentsPause, signal?: AbortSignal): Promise<PaymentsView> =>
  jsonRequest(base, '/payments/pause', 'PaymentsView', proof, 'POST', validateWire('PaymentsPause', body), undefined, signal);
export const addPaymentsAllowance = (base: string, proof: SessionProof, body: PaymentsAllowanceWrite, signal?: AbortSignal): Promise<PaymentsView> =>
  jsonRequest(base, '/payments/allowances', 'PaymentsView', proof, 'POST', validateWire('PaymentsAllowanceWrite', body), undefined, signal);
export const pausePaymentsAllowance = (base: string, proof: SessionProof, allowance: string, body: PaymentsPause, signal?: AbortSignal): Promise<PaymentsView> =>
  jsonRequest(base, `/payments/allowances/${id(allowance)}/pause`, 'PaymentsView', proof, 'POST', validateWire('PaymentsPause', body), undefined, signal);
export const deletePaymentsAllowance = (base: string, proof: SessionProof, allowance: string, signal?: AbortSignal): Promise<PaymentsView> =>
  jsonRequest(base, `/payments/allowances/${id(allowance)}`, 'PaymentsView', proof, 'DELETE', undefined, undefined, signal);
export const startPaymentsLinkSignIn = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<PaymentsLinkSignIn> =>
  jsonRequest(base, '/payments/link/sign-in', 'PaymentsLinkSignIn', proof, 'POST', undefined, undefined, signal);
export const signOutPaymentsLink = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<PaymentsView> =>
  jsonRequest(base, '/payments/link/sign-out', 'PaymentsView', proof, 'POST', undefined, undefined, signal);
export const noteProactiveBoundary = (base: string, proof: SessionProof, body: ProactiveBoundary, signal?: AbortSignal): Promise<ProactiveBoundaryNoted> =>
  jsonRequest(base, '/proactive/boundaries', 'ProactiveBoundaryNoted', proof, 'POST', validateWire('ProactiveBoundary', body), undefined, signal);
/** Sandboxes (5.3.1 B4): second Row-Bots on made-up data. */
export const getRowBotSandboxes = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<RowBotSandboxPage> =>
  jsonRequest(base, '/row-bot-sandboxes', 'RowBotSandboxPage', proof, 'GET', undefined, undefined, signal);
export const createRowBotSandbox = (base: string, proof: SessionProof, body: RowBotSandboxCreate, signal?: AbortSignal): Promise<RowBotSandboxView> =>
  jsonRequest(base, '/row-bot-sandboxes', 'RowBotSandboxView', proof, 'POST', validateWire('RowBotSandboxCreate', body), undefined, signal);
/** Start, stop, reset (to its saved starting point, else its pack), back to its pack, or save its starting point. */
export const actOnRowBotSandbox = (base: string, proof: SessionProof, sandbox: string, action: 'start' | 'stop' | 'reset' | 'reset-to-pack' | 'save' | 'save-restart' | 'stop-use' | 'lend-github' | 'stop-github', signal?: AbortSignal): Promise<RowBotSandboxView> =>
  jsonRequest(base, `/row-bot-sandboxes/${id(sandbox)}/${action}`, 'RowBotSandboxView', proof, 'POST', undefined, undefined, signal);
/** Copy diagnostics (X8): its logs and settings without a key, and what that is. */
export const rowBotSandboxDiagnostics = (base: string, proof: SessionProof, sandbox: string, signal?: AbortSignal): Promise<RowBotSandboxDiagnostics> =>
  jsonRequest(base, `/row-bot-sandboxes/${id(sandbox)}/diagnostics`, 'RowBotSandboxDiagnostics', proof, 'GET', undefined, undefined, signal);
/** What Bring in offers from this Row-Bot, and what "Use in my Row-Bot" offers from the running sandbox (X2). */
export const rowBotSandboxItems = (base: string, proof: SessionProof, sandbox: string, signal?: AbortSignal): Promise<RowBotSandboxItems> =>
  jsonRequest(base, `/row-bot-sandboxes/${id(sandbox)}/items`, 'RowBotSandboxItems', proof, 'GET', undefined, undefined, signal);
export const bringIntoRowBotSandbox = (base: string, proof: SessionProof, sandbox: string, body: RowBotSandboxBring, signal?: AbortSignal): Promise<RowBotSandboxBrought> =>
  jsonRequest(base, `/row-bot-sandboxes/${id(sandbox)}/bring`, 'RowBotSandboxBrought', proof, 'POST', validateWire('RowBotSandboxBring', body), undefined, signal);
/** Without a binding, what keeping it here would change; with the shown card's binding, keep it. */
export const keepFromRowBotSandbox = (base: string, proof: SessionProof, sandbox: string, body: RowBotSandboxKeepRequest, signal?: AbortSignal): Promise<RowBotSandboxKeepView> =>
  jsonRequest(base, `/row-bot-sandboxes/${id(sandbox)}/keep`, 'RowBotSandboxKeepView', proof, 'POST', validateWire('RowBotSandboxKeepRequest', body), undefined, signal);
/** Its address with a one-time sign-in, for the person's own window or browser. */
export const rowBotSandboxLink = (base: string, proof: SessionProof, sandbox: string, signal?: AbortSignal): Promise<RowBotSandboxLink> =>
  jsonRequest(base, `/row-bot-sandboxes/${id(sandbox)}/link`, 'RowBotSandboxLink', proof, 'POST', undefined, undefined, signal);
export const deleteRowBotSandbox = (base: string, proof: SessionProof, sandbox: string, signal?: AbortSignal): Promise<RowBotSandboxPage> =>
  jsonRequest(base, `/row-bot-sandboxes/${id(sandbox)}`, 'RowBotSandboxPage', proof, 'DELETE', undefined, undefined, signal);
/** The brand kit every video uses unless a version turns it off. */
export const getVideoBrand = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<VideoBrand> =>
  jsonRequest(base, '/video-brand', 'VideoBrand', proof, 'GET', undefined, undefined, signal);
export const saveVideoBrand = (base: string, proof: SessionProof, body: VideoBrand, signal?: AbortSignal): Promise<VideoBrand> =>
  jsonRequest(base, '/video-brand', 'VideoBrand', proof, 'PUT', validateWire('VideoBrand', body), undefined, signal);
/** The saved appearance: read again when another window or Row-Bot changes it. */
export const getAppearance = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<AppearancePreference> =>
  jsonRequest(base, '/appearance', 'AppearancePreference', proof, 'GET', undefined, undefined, signal);
/** The person's appearance, kept by the server so every address and browser shows it. */
export const saveAppearance = (base: string, proof: SessionProof, body: AppearancePreference, signal?: AbortSignal): Promise<AppearancePreference> =>
  jsonRequest(base, '/appearance', 'AppearancePreference', proof, 'PUT', validateWire('AppearancePreference', body), undefined, signal);
/** The latest version in another shape, or as a GIF. */
export const exportVideoProject = (base: string, proof: SessionProof, project: string, body: VideoProjectExport, signal?: AbortSignal): Promise<VideoProjectView> =>
  jsonRequest(base, `/video-projects/${id(project)}/export`, 'VideoProjectView', proof, 'POST', validateWire('VideoProjectExport', body), undefined, signal);
/** Make the latest version's video again. */
export const makeVideoProject = (base: string, proof: SessionProof, project: string, body: VideoProjectMake, signal?: AbortSignal): Promise<VideoProjectView> =>
  jsonRequest(base, `/video-projects/${id(project)}/make`, 'VideoProjectView', proof, 'POST', validateWire('VideoProjectMake', body), undefined, signal);
export const approveVideoScenes = (base: string, proof: SessionProof, project: string, body: VideoSceneApproval, signal?: AbortSignal): Promise<VideoProjectView> =>
  jsonRequest(base, `/video-projects/${id(project)}/approve`, 'VideoProjectView', proof, 'POST', validateWire('VideoSceneApproval', body), undefined, signal);
/** A product Row-Bot read in this chat (J3), for its card. */
export const getProduct = (base: string, proof: SessionProof, conversation: string, product: string, signal?: AbortSignal): Promise<ProductView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/products/${id(product)}`, 'ProductView', proof, 'GET', undefined, undefined, signal);
/** A product's photo n (from 1), fetched by Row-Bot for this chat only: PNG, JPEG, WebP or GIF. */
export async function readProductImage(base: string, proof: SessionProof, conversation: string, product: string, number: number, signal?: AbortSignal): Promise<Blob> {
  const path = `/conversations/${id(conversation)}/products/${id(product)}/images/${number}`;
  await pace(proof, path, 'GET', signal);
  const response = await fetch(`${base}/api/v1${path}`, {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  const data = await response.blob();
  if (data.size > 5242880) throw new Error('protocol_incompatible');
  return data;
}
/** A storyboard card's frame (C1): a small JPEG, loaded as the card shows. */
export async function readVideoSceneFrame(base: string, proof: SessionProof, project: string, scene: string, version?: number, signal?: AbortSignal): Promise<Blob> {
  const path = `/video-projects/${id(project)}/scenes/${id(scene)}/frame` + query({version: version === undefined ? undefined : String(version)});
  await pace(proof, path, 'GET', signal);
  const response = await fetch(`${base}/api/v1${path}`, {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  const data = await response.blob();
  if (data.size > 1048576) throw new Error('protocol_incompatible');
  return data;
}
/** Files sent to the person's devices or a chat app (F7), or one conversation's: newest first. */
export const getDeliveries = (base: string, proof: SessionProof, conversation_id?: string, signal?: AbortSignal): Promise<DeliveryPage> =>
  jsonRequest(base, '/deliveries' + query({conversation_id}), 'DeliveryPage', proof, 'GET', undefined, undefined, signal);
export const getDelivery = (base: string, proof: SessionProof, delivery: string, signal?: AbortSignal): Promise<DeliveryView> =>
  jsonRequest(base, `/deliveries/${id(delivery)}`, 'DeliveryView', proof, 'GET', undefined, undefined, signal);
/** The person's "Send to your devices instead" for files that didn't go to a chat app. No approval. */
export const sendDeliveryToDevices = (base: string, proof: SessionProof, delivery: string, signal?: AbortSignal): Promise<DeliveryView> =>
  jsonRequest(base, `/deliveries/${id(delivery)}/to-devices`, 'DeliveryView', proof, 'POST', {}, undefined, signal);
/** Library › Media (5.3.1 B3): every picture, video and sound in the chats, newest first. */
export const getMedia = (base: string, proof: SessionProof, filter: {query?: string; kind?: string} = {}, signal?: AbortSignal): Promise<MediaPage> =>
  jsonRequest(base, '/media' + query(filter), 'MediaPage', proof, 'GET', undefined, undefined, signal);
export const setMediaTags = (base: string, proof: SessionProof, body: MediaTagsWrite, signal?: AbortSignal): Promise<MediaTags> =>
  jsonRequest(base, '/media/tags', 'MediaTags', proof, 'PUT', validateWire('MediaTagsWrite', body), undefined, signal);
/** The outputs list (W3): one chat's (its Outputs pane) or every chat's (Library › Media, the phone's Files), newest first. */
export const getOutputs = (base: string, proof: SessionProof, filter: {conversation_id?: string; show?: 'made' | 'uploads' | 'working'; query?: string; kind?: string; before?: string} = {}, signal?: AbortSignal): Promise<OutputPage> =>
  jsonRequest(base, '/outputs' + query(filter), 'OutputPage', proof, 'GET', undefined, undefined, signal);
/** What Delete on one tile of a chat's Files takes, or what uses it. */
export const planChatFileDelete = (base: string, proof: SessionProof, conversation: string, body: ChatFileRef, signal?: AbortSignal): Promise<ChatFileDeletePlan> =>
  jsonRequest(base, `/conversations/${id(conversation)}/files/delete-plan`, 'ChatFileDeletePlan', proof, 'POST', validateWire<ChatFileRef>('ChatFileRef', body), undefined, signal);
/** Delete it: gone in ten minutes, Undo until then. */
export const deleteChatFile = (base: string, proof: SessionProof, conversation: string, body: ChatFileRef, signal?: AbortSignal): Promise<ChatFileDeleteResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/files/delete`, 'ChatFileDeleteResult', proof, 'POST', validateWire<ChatFileRef>('ChatFileRef', body), undefined, signal);
export const undoChatFileDelete = (base: string, proof: SessionProof, conversation: string, body: ChatFileUndo, signal?: AbortSignal): Promise<ChatFileDeleteResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/files/undo-delete`, 'ChatFileDeleteResult', proof, 'POST', validateWire<ChatFileUndo>('ChatFileUndo', body), undefined, signal);
/** What a step deleted, for its card: no item once Undo is over. */
export const getDeletedFile = (base: string, proof: SessionProof, hold: string, signal?: AbortSignal): Promise<ChatFileDeleteResult> =>
  jsonRequest(base, `/deleted-files/${id(hold)}`, 'ChatFileDeleteResult', proof, 'GET', undefined, undefined, signal);
/** Pages the agent made (N5), or one conversation's: most recently changed first. */
export const getPages = (base: string, proof: SessionProof, conversation_id?: string, signal?: AbortSignal): Promise<PagePage> =>
  jsonRequest(base, '/pages' + query({conversation_id}), 'PagePage', proof, 'GET', undefined, undefined, signal);
export const getPage = (base: string, proof: SessionProof, page: string, signal?: AbortSignal): Promise<PageView> =>
  jsonRequest(base, `/pages/${id(page)}`, 'PageView', proof, 'GET', undefined, undefined, signal);
/** One frame address for a page in this theme, served once to a frame with sandbox="allow-scripts" only. */
export const createPageFrame = (base: string, proof: SessionProof, page: string, body: PageFrameRequest, signal?: AbortSignal): Promise<PageFrame> =>
  jsonRequest(base, `/pages/${id(page)}/frame`, 'PageFrame', proof, 'POST', validateWire('PageFrameRequest', body), undefined, signal);
/** A page's own state, from its bridge (an object, up to 256 KB). */
export const savePageState = (base: string, proof: SessionProof, page: string, body: PageStateWrite, signal?: AbortSignal): Promise<PageView> =>
  jsonRequest(base, `/pages/${id(page)}/state`, 'PageView', proof, 'PUT', validateWire('PageStateWrite', body), undefined, signal);
/** One decision from a page's bridge; it only gathers until the person sends them. */
export const savePageDecision = (base: string, proof: SessionProof, page: string, body: PageDecisionWrite, signal?: AbortSignal): Promise<PageView> =>
  jsonRequest(base, `/pages/${id(page)}/decisions`, 'PageView', proof, 'POST', validateWire('PageDecisionWrite', body), undefined, signal);
export const getAttention = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<AttentionSnapshot> =>
  jsonRequest(base, '/monitor/attention', 'AttentionSnapshot', proof, 'GET', undefined, undefined, signal);
/** The person read the out-of-memory notice (U8): it stays away until the next such restart. */
export const dismissMemoryNotice = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<MemoryNoticeDismissed> =>
  jsonRequest(base, '/monitor/memory-notice', 'MemoryNoticeDismissed', proof, 'DELETE', undefined, undefined, signal);
/** The person dismissed a workflow's failed run from Needs you: it comes back only when a newer run needs them. */
export const dismissWorkflowFailure = (base: string, proof: SessionProof, task: string, signal?: AbortSignal): Promise<WorkflowFailureDismissed> =>
  jsonRequest(base, `/monitor/workflow-failures/${id(task)}`, 'WorkflowFailureDismissed', proof, 'DELETE', undefined, undefined, signal);
export const getPendingApprovals = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<PendingApprovalPage> =>
  jsonRequest(base, '/monitor/approvals', 'PendingApprovalPage', proof, 'GET', undefined, undefined, signal);
export const getScheduledPosts = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ScheduledPostPage> =>
  jsonRequest(base, '/monitor/scheduled-posts', 'ScheduledPostPage', proof, 'GET', undefined, undefined, signal);
export const cancelScheduledPost = (base: string, proof: SessionProof, post: string, signal?: AbortSignal): Promise<ScheduledPostCancelled> =>
  jsonRequest(base, `/monitor/scheduled-posts/${id(post)}`, 'ScheduledPostCancelled', proof, 'DELETE', undefined, undefined, signal);
export const editScheduledPost = (base: string, proof: SessionProof, post: string, body: XPostEdit, signal?: AbortSignal): Promise<ScheduledPostEdited> =>
  jsonRequest(base, `/monitor/scheduled-posts/${id(post)}/edit`, 'ScheduledPostEdited', proof, 'POST', validateWire<XPostEdit>('XPostEdit', body), undefined, signal);
export const retryScheduledPost = (base: string, proof: SessionProof, post: string, body: ScheduledPostRetry, signal?: AbortSignal): Promise<ScheduledPostRetried> =>
  jsonRequest(base, `/monitor/scheduled-posts/${id(post)}/retry`, 'ScheduledPostRetried', proof, 'POST', validateWire<ScheduledPostRetry>('ScheduledPostRetry', body), undefined, signal);
export const getMonitorLogs = (base: string, proof: SessionProof, limit = 200, signal?: AbortSignal): Promise<MonitorLogs> =>
  jsonRequest(base, '/monitor/logs' + query({limit}), 'MonitorLogs', proof, 'GET', undefined, undefined, signal);
export const runSystemDiagnosis = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SystemDiagnosis> =>
  jsonRequest(base, '/monitor/diagnosis', 'SystemDiagnosis', proof, 'POST', undefined, undefined, signal);
export const getSystemDiagnosis = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SystemDiagnosis> =>
  jsonRequest(base, '/monitor/diagnosis', 'SystemDiagnosis', proof, 'GET', undefined, undefined, signal);
export const saveSystemDiagnosisSettings = (base: string, proof: SessionProof, body: SystemDiagnosisSettings, signal?: AbortSignal): Promise<SystemDiagnosis> =>
  jsonRequest(base, '/monitor/diagnosis/settings', 'SystemDiagnosis', proof, 'POST', validateWire('SystemDiagnosisSettings', body), undefined, signal);
export const getDiagnosticsCopy = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<DiagnosticsCopy> =>
  jsonRequest(base, '/system/diagnostics', 'DiagnosticsCopy', proof, 'GET', undefined, undefined, signal);
export const getInstallCount = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<InstallCountSnapshot> =>
  jsonRequest(base, '/system/install-count', 'InstallCountSnapshot', proof, 'GET', undefined, undefined, signal);
export const chooseInstallCount = (base: string, proof: SessionProof, body: InstallCountChoice, signal?: AbortSignal): Promise<InstallCountSnapshot> =>
  jsonRequest(base, '/system/install-count', 'InstallCountSnapshot', proof, 'PUT', validateWire('InstallCountChoice', body), undefined, signal);
export const deleteCountedData = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<InstallCountDeletion> =>
  jsonRequest(base, '/system/install-count/delete', 'InstallCountDeletion', proof, 'POST', undefined, undefined, signal);
export const getUpdates = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<UpdateSnapshot> =>
  jsonRequest(base, '/system/updates', 'UpdateSnapshot', proof, 'GET', undefined, undefined, signal);
export const sendUpdateCommand = (base: string, proof: SessionProof, command: UpdateCommand, signal?: AbortSignal): Promise<UpdateReceipt> =>
  jsonRequest(base, '/system/updates/commands', 'UpdateReceipt', proof, 'POST', validateWire('UpdateCommand', command), command.command_id, signal);
export const scanMigration = (base: string, proof: SessionProof, body: MigrationScanRequest, signal?: AbortSignal): Promise<MigrationPreview> =>
  jsonRequest(base, '/system/migration/scan', 'MigrationPreview', proof, 'POST', validateWire('MigrationScanRequest', body), undefined, signal);
export const getMigrationSources = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<MigrationSources> =>
  jsonRequest(base, '/system/migration/sources', 'MigrationSources', proof, 'GET', undefined, undefined, signal);
export const getGitHubAccess = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<GitHubAccessSnapshot> =>
  jsonRequest(base, '/accounts/github/access', 'GitHubAccessSnapshot', proof, 'GET', undefined, undefined, signal);
export const sendGitHubAccessCommand = (base: string, proof: SessionProof, body: GitHubAccessCommand, signal?: AbortSignal): Promise<GitHubAccessReceipt> =>
  jsonRequest(base, '/accounts/github/access/commands', 'GitHubAccessReceipt', proof, 'POST', validateWire('GitHubAccessCommand', body), body.command_id, signal);
export const getGitHubAccessReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<GitHubAccessReceipt> =>
  jsonRequest(base, `/accounts/github/access/commands/${id(command)}`, 'GitHubAccessReceipt', proof, 'GET', undefined, undefined, signal);
export const getAccountAuth = (base: string, proof: SessionProof, account: string, signal?: AbortSignal): Promise<AccountAuthSnapshot> =>
  jsonRequest(base, `/accounts/${id(account)}/auth`, 'AccountAuthSnapshot', proof, 'GET', undefined, undefined, signal);
export const sendAccountAuthCommand = (base: string, proof: SessionProof, account: string, body: AccountAuthCommand, signal?: AbortSignal): Promise<AccountAuthReceipt> =>
  jsonRequest(base, `/accounts/${id(account)}/auth/commands`, 'AccountAuthReceipt', proof, 'POST', validateWire('AccountAuthCommand', body), body.command_id, signal);
export const getAccountAuthReceipt = (base: string, proof: SessionProof, account: string, command: string, signal?: AbortSignal): Promise<AccountAuthReceipt> =>
  jsonRequest(base, `/accounts/${id(account)}/auth/commands/${id(command)}`, 'AccountAuthReceipt', proof, 'GET', undefined, undefined, signal);
export const cancelAccountAuth = (base: string, proof: SessionProof, account: string, command: string, signal?: AbortSignal): Promise<AccountAuthReceipt> =>
  jsonRequest(base, `/accounts/${id(account)}/auth/commands/${id(command)}/cancel`, 'AccountAuthReceipt', proof, 'POST', undefined, undefined, signal);
export const finishAccountAuthSignIn = (base: string, proof: SessionProof, account: string, command: string, body: PlanSignInRequest, signal?: AbortSignal): Promise<AccountAuthReceipt> =>
  jsonRequest(base, `/accounts/${id(account)}/auth/commands/${id(command)}/address`, 'AccountAuthReceipt', proof, 'POST', validateWire('PlanSignInRequest', body), undefined, signal);
export const reviewMigration = (base: string, proof: SessionProof, body: MigrationApplyReviewRequest, signal?: AbortSignal): Promise<MigrationApplyReview> =>
  jsonRequest(base, '/system/migration/review', 'MigrationApplyReview', proof, 'POST', validateWire('MigrationApplyReviewRequest', body), undefined, signal);
export const applyMigration = (base: string, proof: SessionProof, body: MigrationApplyCommand, signal?: AbortSignal): Promise<MigrationApplyReceipt> =>
  jsonRequest(base, '/system/migration/apply', 'MigrationApplyReceipt', proof, 'POST', validateWire('MigrationApplyCommand', body), body.command_id, signal);
export const getMigrationReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<MigrationApplyReceipt> =>
  jsonRequest(base, `/system/migration/apply/${id(command)}`, 'MigrationApplyReceipt', proof, 'GET', undefined, undefined, signal);
export const restoreMigrationKey = (base: string, proof: SessionProof, command: string, body: MigrationKeyRestoreRequest, signal?: AbortSignal): Promise<MigrationApplyReceipt> =>
  jsonRequest(base, `/system/migration/apply/${id(command)}/restore-key`, 'MigrationApplyReceipt', proof, 'POST', validateWire('MigrationKeyRestoreRequest', body), undefined, signal);
export const changeKeptKey = (base: string, proof: SessionProof, body: KeptKeyRequest, signal?: AbortSignal): Promise<KeptKeys> =>
  jsonRequest(base, '/system/migration/kept-keys', 'KeptKeys', proof, 'POST', validateWire('KeptKeyRequest', body), undefined, signal);
export const getOnboarding = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<OnboardingSnapshot> =>
  jsonRequest(base, '/setup/onboarding', 'OnboardingSnapshot', proof, 'GET', undefined, undefined, signal);
export const sendOnboardingCommand = (base: string, proof: SessionProof, command: OnboardingCommand, signal?: AbortSignal): Promise<OnboardingReceipt> =>
  jsonRequest(base, '/setup/onboarding/commands', 'OnboardingReceipt', proof, 'POST', validateWire('OnboardingCommand', command), command.command_id, signal);
export const getLocalRuntime = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<LocalRuntimeSnapshot> =>
  jsonRequest(base, '/setup/local-runtime', 'LocalRuntimeSnapshot', proof, 'GET', undefined, undefined, signal);
export const getLocalServers = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<LocalServersSnapshot> =>
  jsonRequest(base, '/setup/local-servers', 'LocalServersSnapshot', proof, 'GET', undefined, undefined, signal);
export const connectLocalServer = (base: string, proof: SessionProof, body: LocalServerConnectRequest, signal?: AbortSignal): Promise<LocalServerConnection> =>
  jsonRequest(base, '/setup/local-servers/connect', 'LocalServerConnection', proof, 'POST', validateWire('LocalServerConnectRequest', body), undefined, signal);
export const getLocalModelRuntime = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<LocalModelRuntimeView> =>
  jsonRequest(base, '/local-runtime', 'LocalModelRuntimeView', proof, 'GET', undefined, undefined, signal);
export const installLocalModel = (base: string, proof: SessionProof, body: LocalModelInstallRequest, signal?: AbortSignal): Promise<LocalModelRuntimeView> =>
  jsonRequest(base, '/local-runtime/install', 'LocalModelRuntimeView', proof, 'POST', validateWire('LocalModelInstallRequest', body), undefined, signal);
export const stopLocalModelRuntime = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<LocalModelRuntimeView> =>
  jsonRequest(base, '/local-runtime/stop', 'LocalModelRuntimeView', proof, 'POST', undefined, undefined, signal);
export const removeLocalModelRuntime = (base: string, proof: SessionProof, body: LocalModelRemoveRequest, signal?: AbortSignal): Promise<LocalModelRuntimeView> =>
  jsonRequest(base, '/local-runtime/remove', 'LocalModelRuntimeView', proof, 'POST', validateWire('LocalModelRemoveRequest', body), undefined, signal);
export const repairLocalModelRuntime = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<LocalModelRuntimeView> =>
  jsonRequest(base, '/local-runtime/repair', 'LocalModelRuntimeView', proof, 'POST', undefined, undefined, signal);
/** How much Knowledge holds and whether its search needs the person, in one read (a phone's Home). */
export const getKnowledgeAtAGlance = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<KnowledgeAtAGlance> =>
  jsonRequest(base, '/knowledge/at-a-glance', 'KnowledgeAtAGlance', proof, 'GET', undefined, undefined, signal);
export const getSearchHealth = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SearchHealthView> =>
  jsonRequest(base, '/knowledge/search-health', 'SearchHealthView', proof, 'GET', undefined, undefined, signal);
export const getSettingsDownloads = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SettingsDownloadsView> =>
  jsonRequest(base, '/settings/downloads', 'SettingsDownloadsView', proof, 'GET', undefined, undefined, signal);
export const getSpeechModels = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SpeechModelsView> =>
  jsonRequest(base, '/voice/speech-models', 'SpeechModelsView', proof, 'GET', undefined, undefined, signal);
export const installSpeechModel = (base: string, proof: SessionProof, body: SpeechModelInstallRequest, signal?: AbortSignal): Promise<SpeechModelsView> =>
  jsonRequest(base, '/voice/speech-models/install', 'SpeechModelsView', proof, 'POST', validateWire('SpeechModelInstallRequest', body), undefined, signal);
export const stopSpeechModelDownload = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SpeechModelsView> =>
  jsonRequest(base, '/voice/speech-models/stop', 'SpeechModelsView', proof, 'POST', undefined, undefined, signal);
export const removeSpeechModel = (base: string, proof: SessionProof, body: SpeechModelRemoveRequest, signal?: AbortSignal): Promise<SpeechModelsView> =>
  jsonRequest(base, '/voice/speech-models/remove', 'SpeechModelsView', proof, 'POST', validateWire('SpeechModelRemoveRequest', body), undefined, signal);
export const testChosenModel = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ModelTestResult> =>
  jsonRequest(base, '/setup/model-test', 'ModelTestResult', proof, 'POST', undefined, undefined, signal);
export const checkProviderKey = (base: string, proof: SessionProof, body: ProviderKeyCheckRequest, signal?: AbortSignal): Promise<ProviderKeyCheck> =>
  jsonRequest(base, '/setup/provider-key/check', 'ProviderKeyCheck', proof, 'POST', validateWire('ProviderKeyCheckRequest', body), undefined, signal);
export const reviewDreamRun = (base: string, proof: SessionProof, body: DreamRunRequest, signal?: AbortSignal): Promise<DreamRunReview> =>
  jsonRequest(base, '/monitor/dream/review', 'DreamRunReview', proof, 'POST', validateWire('DreamRunRequest', body), undefined, signal);
export const getDreamRunReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<DreamRunReceipt> =>
  jsonRequest(base, `/monitor/dream/commands/${id(command)}`, 'DreamRunReceipt', proof, 'GET', undefined, undefined, signal);
export const sendDreamRun = (base: string, proof: SessionProof, command: DreamRunCommand, signal?: AbortSignal): Promise<DreamRunReceipt> =>
  jsonRequest(base, '/monitor/dream/commands', 'DreamRunReceipt', proof, 'POST', validateWire('DreamRunCommand', command), command.command_id, signal);
export const getSavedEntityDetail = (base: string, proof: SessionProof, entity: string, signal?: AbortSignal): Promise<KnowledgeEntityDetail> =>
  jsonRequest(base, `/knowledge/entities/${id(entity)}`, 'KnowledgeEntityDetail', proof, 'GET', undefined, undefined, signal);
export const getSavedEntityProvenance = (base: string, proof: SessionProof, entity: string, signal?: AbortSignal): Promise<KnowledgeMemoryProvenance> =>
  jsonRequest(base, `/knowledge/entities/${id(entity)}/provenance`, 'KnowledgeMemoryProvenance', proof, 'GET', undefined, undefined, signal);
export const getEarlierMemoryText = (base: string, proof: SessionProof, entity: string, signal?: AbortSignal): Promise<KnowledgeEarlierText> =>
  jsonRequest(base, `/knowledge/entities/${id(entity)}/earlier`, 'KnowledgeEarlierText', proof, 'GET', undefined, undefined, signal);
export const changeEarlierMemoryText = (base: string, proof: SessionProof, entity: string, body: KnowledgeEarlierRequest, signal?: AbortSignal): Promise<KnowledgeEarlierResult> =>
  jsonRequest(base, `/knowledge/entities/${id(entity)}/earlier`, 'KnowledgeEarlierResult', proof, 'POST', validateWire<KnowledgeEarlierRequest>('KnowledgeEarlierRequest', body), undefined, signal);
export const getUnaskedMemoryChanges = (base: string, proof: SessionProof, entity: string, signal?: AbortSignal): Promise<KnowledgeUnaskedChanges> =>
  jsonRequest(base, `/knowledge/entities/${id(entity)}/unasked`, 'KnowledgeUnaskedChanges', proof, 'GET', undefined, undefined, signal);
export const putBackMemoryChange = (base: string, proof: SessionProof, entity: string, body: KnowledgeUnaskedRequest, signal?: AbortSignal): Promise<KnowledgeUnaskedResult> =>
  jsonRequest(base, `/knowledge/entities/${id(entity)}/unasked`, 'KnowledgeUnaskedResult', proof, 'POST', validateWire<KnowledgeUnaskedRequest>('KnowledgeUnaskedRequest', body), undefined, signal);
export const getKnowledgeRecalls = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<KnowledgeRecallPage> =>
  jsonRequest(base, '/knowledge/recalls', 'KnowledgeRecallPage', proof, 'GET', undefined, undefined, signal);
export const getKnowledgeChangeLog = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<KnowledgeMemoryChangePage> =>
  jsonRequest(base, '/knowledge/change-log', 'KnowledgeMemoryChangePage', proof, 'GET', undefined, undefined, signal);
export const getSavedDocuments = (base: string, proof: SessionProof, search = '', status?: string, cursor?: string, signal?: AbortSignal, project = ''): Promise<DocumentSummaryPage> =>
  jsonRequest(base, '/knowledge/documents' + query({query:search, status, cursor, project: project || undefined}), 'DocumentSummaryPage', proof, 'GET', undefined, undefined, signal);
export const getDocumentDetail = (base: string, proof: SessionProof, document: string, sectionsCursor?: string, factsCursor?: string, signal?: AbortSignal): Promise<DocumentDetail> =>
  jsonRequest(base, `/knowledge/documents/${id(document)}` + query({sections_cursor:sectionsCursor, facts_cursor:factsCursor}), 'DocumentDetail', proof, 'GET', undefined, undefined, signal);
export const getDocumentPassage = (base: string, proof: SessionProof, document: string, at: {page?: number; part?: number}, signal?: AbortSignal): Promise<DocumentPassage> =>
  jsonRequest(base, `/knowledge/documents/${id(document)}/passage` + query({page:at.page?.toString(), part:at.part?.toString()}), 'DocumentPassage', proof, 'GET', undefined, undefined, signal);
export const getCachedTools = (base: string, proof: SessionProof, source?: 'core' | 'mcp' | 'plugin' | 'custom', search = '', cursor?: string, signal?: AbortSignal): Promise<ToolCatalogPage> =>
  jsonRequest(base, '/settings/tools' + query({source, query:search, cursor}), 'ToolCatalogPage', proof, 'GET', undefined, undefined, signal);
export const getSettingsSnapshot = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SettingsSnapshot> =>
  jsonRequest(base, '/settings/snapshot', 'SettingsSnapshot', proof, 'GET', undefined, undefined, signal);
export const reviewSettingsMutation = (base: string, proof: SessionProof, body: SettingsMutationRequest, signal?: AbortSignal): Promise<SettingsMutationReview> =>
  jsonRequest(base, '/settings/snapshot/review', 'SettingsMutationReview', proof, 'POST', body, undefined, signal);
export const getSettingsMutationReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<SettingsMutationReceipt> =>
  jsonRequest(base, `/settings/snapshot/commands/${id(command)}`, 'SettingsMutationReceipt', proof, 'GET', undefined, undefined, signal);
export const sendSettingsMutation = (base: string, proof: SessionProof, command: SettingsMutationCommand, signal?: AbortSignal): Promise<SettingsMutationReceipt> =>
  jsonRequest(base, '/settings/snapshot/commands', 'SettingsMutationReceipt', proof, 'POST', command, command.command_id, signal);
export const getTrackerEntries = (base: string, proof: SessionProof, tracker: string, signal?: AbortSignal): Promise<TrackerEntryPage> =>
  jsonRequest(base, `/settings/tracker/${id(tracker)}/entries`, 'TrackerEntryPage', proof, 'GET', undefined, undefined, signal);
export const getSavedTasks = (base: string, proof: SessionProof, search = '', enabled?: boolean, cursor?: string, signal?: AbortSignal): Promise<TaskSummaryPage> =>
  jsonRequest(base, '/tasks' + query({query:search, enabled: enabled === undefined ? undefined : String(enabled), cursor}), 'TaskSummaryPage', proof, 'GET', undefined, undefined, signal);
export const getTaskDeliveryDefaults = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<TaskDeliverySnapshot> =>
  jsonRequest(base, '/tasks/delivery-defaults', 'TaskDeliverySnapshot', proof, 'GET', undefined, undefined, signal);
export const getTaskEditor = (base: string, proof: SessionProof, task: string, signal?: AbortSignal): Promise<TaskEditorSnapshot> =>
  jsonRequest(base, `/tasks/${id(task)}/editing`, 'TaskEditorSnapshot', proof, 'GET', undefined, undefined, signal);
export const getTaskSettings = (base: string, proof: SessionProof, task: string, signal?: AbortSignal): Promise<TaskSettingsSnapshot> =>
  jsonRequest(base, `/tasks/${id(task)}/settings`, 'TaskSettingsSnapshot', proof, 'GET', undefined, undefined, signal);
export const reviewTaskSettings = (base: string, proof: SessionProof, task: string, fields: TaskSettingsFields, signal?: AbortSignal): Promise<TaskSettingsSnapshot> =>
  jsonRequest(base, `/tasks/${id(task)}/settings-review`, 'TaskSettingsSnapshot', proof, 'POST', fields, undefined, signal);
export async function downloadTaskWebhook(base: string, proof: SessionProof, task: string, revision: string, signal?: AbortSignal): Promise<Blob> {
  if (!/^[a-f0-9]{64}$/.test(revision)) throw new Error('protocol_incompatible');
  const response = await fetch(`${base}/api/v1/tasks/${id(task)}/webhook-configuration` + query({revision}), {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  if (!response.body || response.headers.get('Content-Type')?.split(';')[0] !== 'application/octet-stream' ||
      response.headers.get('Cache-Control') !== 'no-store') {
    try { await response.body?.cancel(); } catch { /* Closed response. */ }
    throw new Error('protocol_incompatible');
  }
  const reader = response.body.getReader();
  const parts: Uint8Array<ArrayBuffer>[] = [];
  let size = 0;
  try {
    while (true) {
      const part = await reader.read();
      if (part.done) break;
      size += part.value.byteLength;
      if (size > 65536) throw new Error('protocol_incompatible');
      parts.push(part.value);
    }
  } finally {
    try { await reader.cancel(); } catch { /* Closed response. */ }
    reader.releaseLock();
  }
  if (!size) throw new Error('protocol_incompatible');
  return new Blob(parts, {type: 'application/json'});
}
export const prepareArtifactShare = (base: string, proof: SessionProof, conversation: string, binding: string, options: ArtifactShareOptions, signal?: AbortSignal): Promise<ArtifactShareReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/sharing-review`, 'ArtifactShareReview', proof, 'POST', options, undefined, signal);
export const getArtifactPublication = (base: string, proof: SessionProof, conversation: string, binding: string, signal?: AbortSignal): Promise<ArtifactPublication> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/publication`, 'ArtifactPublication', proof, 'GET', undefined, undefined, signal);
export const getArtifactShareChannels = (base: string, proof: SessionProof, cursor?: string, signal?: AbortSignal): Promise<ArtifactShareChannels> =>
  jsonRequest(base, `/sharing/channels${cursor ? '?cursor=' + encodeURIComponent(cursor) : ''}`, 'ArtifactShareChannels', proof, 'GET', undefined, undefined, signal);
export const getTaskRunReview = (base: string, proof: SessionProof, task: string, signal?: AbortSignal): Promise<TaskRunReview> =>
  jsonRequest(base, `/tasks/${id(task)}/run-review`, 'TaskRunReview', proof, 'GET', undefined, undefined, signal);
export const getWorkspaceEditableFile = (base: string, proof: SessionProof, conversation: string, binding: string, path: string, signal?: AbortSignal): Promise<WorkspaceEditableFile> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/editing` + query({path}), 'WorkspaceEditableFile', proof, 'GET', undefined, undefined, signal);
export const getWorkspaceImports = (base: string, proof: SessionProof, conversation: string, binding: string, cursor?: string, signal?: AbortSignal): Promise<WorkspaceImportPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/imports` + query({cursor}), 'WorkspaceImportPage', proof, 'GET', undefined, undefined, signal);
export const getWorkspaceImportPatch = (base: string, proof: SessionProof, conversation: string, binding: string, pending: string, revision: string, offset: number, signal?: AbortSignal): Promise<WorkspaceImportPatch> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/imports/patch` + query({pending_change_id:pending, revision, offset}), 'WorkspaceImportPatch', proof, 'GET', undefined, undefined, signal);
export const discardWorkspaceImport = (base: string, proof: SessionProof, conversation: string, binding: string, change: WorkspaceImportDiscardRequest, signal?: AbortSignal): Promise<WorkspaceImportPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/imports/discard`, 'WorkspaceImportPage', proof, 'POST', change, undefined, signal);
export const reviewWorkspaceImport = (base: string, proof: SessionProof, conversation: string, binding: string, pending: string, signal?: AbortSignal): Promise<WorkspaceImportReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/imports/review`, 'WorkspaceImportReview', proof, 'POST', {pending_change_id:pending}, undefined, signal);
export const getWorkspaceImportReceipt = (base: string, proof: SessionProof, conversation: string, binding: string, command: string, signal?: AbortSignal): Promise<WorkspaceImportResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/imports/commands/${id(command)}`, 'WorkspaceImportResult', proof, 'GET', undefined, undefined, signal);
export const reviewWorkspaceImportRecovery = (base: string, proof: SessionProof, conversation: string, binding: string, command: string, signal?: AbortSignal): Promise<WorkspaceImportReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/imports/commands/${id(command)}/review`, 'WorkspaceImportReview', proof, 'POST', {}, undefined, signal);
export const sendWorkspaceImport = (base: string, proof: SessionProof, conversation: string, binding: string, command: Command, signal?: AbortSignal): Promise<WorkspaceImportResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/imports/commands`, 'WorkspaceImportResult', proof, 'POST', command, command.command_id, signal);
export const reviewWorkspaceUndo = (base: string, proof: SessionProof, conversation: string, binding: string, changeSet: string, signal?: AbortSignal): Promise<WorkspaceUndoReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/undo/review`, 'WorkspaceUndoReview', proof, 'POST', {change_set_id:changeSet}, undefined, signal);
export const getWorkspaceUndoReceipt = (base: string, proof: SessionProof, conversation: string, binding: string, command: string, signal?: AbortSignal): Promise<WorkspaceUndoResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/undo/commands/${id(command)}`, 'WorkspaceUndoResult', proof, 'GET', undefined, undefined, signal);
export const reviewWorkspaceUndoRecovery = (base: string, proof: SessionProof, conversation: string, binding: string, command: string, signal?: AbortSignal): Promise<WorkspaceUndoReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/undo/commands/${id(command)}/review`, 'WorkspaceUndoReview', proof, 'POST', {}, undefined, signal);
export const sendWorkspaceUndo = (base: string, proof: SessionProof, conversation: string, binding: string, command: Command, signal?: AbortSignal): Promise<WorkspaceUndoResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/undo/commands`, 'WorkspaceUndoResult', proof, 'POST', command, command.command_id, signal);
export const getWorkspaceProcesses = (base: string, proof: SessionProof, conversation: string, binding: string, signal?: AbortSignal): Promise<WorkspaceProcessSnapshot> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/processes`, 'WorkspaceProcessSnapshot', proof, 'GET', undefined, undefined, signal);
export const getWorkspaceProcessRecovery = (base: string, proof: SessionProof, conversation: string, binding: string, cursor?: string, signal?: AbortSignal): Promise<WorkspaceProcessRecoveryPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/processes/recovery` + query({cursor}), 'WorkspaceProcessRecoveryPage', proof, 'GET', undefined, undefined, signal);
export const getWorkspaceProcessOutput = (base: string, proof: SessionProof, conversation: string, binding: string, process: string, cursor = 0, signal?: AbortSignal): Promise<WorkspaceProcessOutput> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/processes/${id(process)}/output` + query({cursor}), 'WorkspaceProcessOutput', proof, 'GET', undefined, undefined, signal);
export const reviewWorkspaceProcess = (base: string, proof: SessionProof, conversation: string, binding: string, body: WorkspaceProcessReviewRequest, signal?: AbortSignal): Promise<WorkspaceProcessReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/processes/review`, 'WorkspaceProcessReview', proof, 'POST', body, undefined, signal);
export const getTaskRuns = (base: string, proof: SessionProof, task: string, cursor?: string, signal?: AbortSignal): Promise<TaskRunPage> =>
  jsonRequest(base, `/tasks/${id(task)}/runs` + query({cursor}), 'TaskRunPage', proof, 'GET', undefined, undefined, signal);
export const getTaskRun = (base: string, proof: SessionProof, task: string, run: string, signal?: AbortSignal): Promise<TaskRunSummary> =>
  jsonRequest(base, `/tasks/${id(task)}/runs/${id(run)}`, 'TaskRunSummary', proof, 'GET', undefined, undefined, signal);
export const getCachedModels = (base: string, proof: SessionProof, provider_id?: string, search = '', cursor?: string, signal?: AbortSignal): Promise<CachedModelPage> =>
  jsonRequest(base, '/settings/models' + query({provider_id, query:search, cursor}), 'CachedModelPage', proof, 'GET', undefined, undefined, signal);
export const getModelsSettings = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ModelsSettingsState> =>
  jsonRequest(base, '/settings/models/state', 'ModelsSettingsState', proof, 'GET', undefined, undefined, signal);
export const updateModelSurface = (base: string, proof: SessionProof, body: ModelSurfaceMutation, signal?: AbortSignal): Promise<ModelsSettingsState> =>
  jsonRequest(base, '/settings/models/surface', 'ModelsSettingsState', proof, 'POST', body, undefined, signal);
export const updateModelContext = (base: string, proof: SessionProof, body: ModelContextMutation, signal?: AbortSignal): Promise<ModelsSettingsState> =>
  jsonRequest(base, '/settings/models/context', 'ModelsSettingsState', proof, 'POST', body, undefined, signal);
export const getLocalModelSettings = (base: string, proof: SessionProof, model_ref: string, signal?: AbortSignal): Promise<LocalModelSettingsView> =>
  jsonRequest(base, '/settings/models/local-model' + query({model_ref}), 'LocalModelSettingsView', proof, 'GET', undefined, undefined, signal);
export const saveLocalModelSettings = (base: string, proof: SessionProof, body: LocalModelSettingsMutation, signal?: AbortSignal): Promise<LocalModelSettingsView> =>
  jsonRequest(base, '/settings/models/local-model', 'LocalModelSettingsView', proof, 'POST', body, undefined, signal);
export const reloadLocalModelInLmStudio = (base: string, proof: SessionProof, body: LocalModelReloadRequest, signal?: AbortSignal): Promise<LocalModelSettingsView> =>
  jsonRequest(base, '/settings/models/local-model/reload', 'LocalModelSettingsView', proof, 'POST', body, undefined, signal);
export const updateModelVisibility = (base: string, proof: SessionProof, body: ModelVisibilityMutation, signal?: AbortSignal): Promise<ModelVisibilityState> =>
  jsonRequest(base, '/settings/models/visibility', 'ModelVisibilityState', proof, 'POST', body, undefined, signal);
export const checkModel = (base: string, proof: SessionProof, body: ModelCheckRequest, signal?: AbortSignal): Promise<ModelCheckState> =>
  jsonRequest(base, '/settings/models/check', 'ModelCheckState', proof, 'POST', body, undefined, signal);
export const getAgentRuntimeSettings = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<AgentRuntimeSettingsState> =>
  jsonRequest(base, '/settings/models/agents', 'AgentRuntimeSettingsState', proof, 'GET', undefined, undefined, signal);
export const saveAgentRuntimeSettings = (base: string, proof: SessionProof, body: AgentRuntimeSettingsState, signal?: AbortSignal): Promise<AgentRuntimeSettingsState> =>
  jsonRequest(base, '/settings/models/agents', 'AgentRuntimeSettingsState', proof, 'POST', body, undefined, signal);
export const resetAgentRuntimeSettings = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<AgentRuntimeSettingsState> =>
  jsonRequest(base, '/settings/models/agents/reset', 'AgentRuntimeSettingsState', proof, 'POST', undefined, undefined, signal);
export const getModelCatalogSummary = (base: string, proof: SessionProof, surface: string, signal?: AbortSignal): Promise<ModelCatalogSummary> =>
  jsonRequest(base, '/settings/models/catalog-summary' + query({surface}), 'ModelCatalogSummary', proof, 'GET', undefined, undefined, signal);
export const getModelCatalogPage = (base: string, proof: SessionProof, surface: string, provider_id?: string, search = '', cursor?: string, signal?: AbortSignal): Promise<CachedModelPage> =>
  jsonRequest(base, '/settings/models/catalog' + query({surface, provider_id, query:search, cursor}), 'CachedModelPage', proof, 'GET', undefined, undefined, signal);
export const refreshModelsCatalog = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ProviderCatalogRefresh> =>
  jsonRequest(base, '/settings/models/refresh', 'ProviderCatalogRefresh', proof, 'POST', undefined, undefined, signal);
export const refreshModelCameras = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<ModelCameraList> =>
  jsonRequest(base, '/settings/models/cameras/refresh', 'ModelCameraList', proof, 'POST', undefined, undefined, signal);
export const pickFolder = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<FolderGrantView> =>
  jsonRequest(base, '/resources/folder-selection', 'FolderGrantView', proof, 'POST', undefined, undefined, signal);
export const claimFolder = (base: string, proof: SessionProof, body: FolderGrantClaim, signal?: AbortSignal): Promise<FolderGrantView> =>
  jsonRequest(base, '/resources/folder-selection/claim', 'FolderGrantView', proof, 'POST', validateWire('FolderGrantClaim', body), undefined, signal);
export const getWikiStatus = (base: string, proof: SessionProof, folder_grant?: string, signal?: AbortSignal): Promise<WikiStatus> =>
  jsonRequest(base, '/settings/wiki' + query({folder_grant}), 'WikiStatus', proof, 'GET', undefined, undefined, signal);
export const getWikiCopies = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<WikiCopies> =>
  jsonRequest(base, '/settings/wiki/copies', 'WikiCopies', proof, 'GET', undefined, undefined, signal);
export const openWikiFolder = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<WikiOpenFolderResult> =>
  jsonRequest(base, '/settings/wiki/open-folder', 'WikiOpenFolderResult', proof, 'POST', undefined, undefined, signal);
export const deleteWikiKeptNote = (base: string, proof: SessionProof, note: string, signal?: AbortSignal): Promise<WikiKeptNoteDeleted> =>
  jsonRequest(base, `/settings/wiki/kept-notes/${id(note)}`, 'WikiKeptNoteDeleted', proof, 'DELETE', undefined, undefined, signal);
export const getWikiArticles = (base: string, proof: SessionProof, folder_grant: string, cursor?: string, signal?: AbortSignal): Promise<WikiArticlePage> =>
  jsonRequest(base, '/settings/wiki/articles' + query({folder_grant,cursor}), 'WikiArticlePage', proof, 'GET', undefined, undefined, signal);
export const getWikiArticle = (base: string, proof: SessionProof, folder_grant: string, article: string, signal?: AbortSignal): Promise<WikiArticle> =>
  jsonRequest(base, `/settings/wiki/articles/${id(article)}` + query({folder_grant}), 'WikiArticle', proof, 'GET', undefined, undefined, signal);
export const reviewWiki = (base: string, proof: SessionProof, body: WikiReviewRequest, signal?: AbortSignal): Promise<WikiReview> =>
  jsonRequest(base, '/settings/wiki/review', 'WikiReview', proof, 'POST', validateWire('WikiReviewRequest', body), undefined, signal);
export const getWikiReceipt = (base: string, proof: SessionProof, folder_grant: string, command: string, signal?: AbortSignal): Promise<WikiReceipt> =>
  jsonRequest(base, `/settings/wiki/commands/${id(command)}` + query({folder_grant}), 'WikiReceipt', proof, 'GET', undefined, undefined, signal);
export const sendWiki = (base: string, proof: SessionProof, command: Command, signal?: AbortSignal): Promise<WikiReceipt> =>
  jsonRequest(base, '/settings/wiki/commands', 'WikiReceipt', proof, 'POST', validateWire('Command', command), command.command_id, signal);
export const getChannels = (base: string, proof: SessionProof, search = '', signal?: AbortSignal): Promise<ChannelPage> =>
  jsonRequest(base, '/settings/channels' + query({query:search}), 'ChannelPage', proof, 'GET', undefined, undefined, signal);
export const reviewChannel = (base: string, proof: SessionProof, body: ChannelActionRequest, signal?: AbortSignal): Promise<ChannelActionReview> =>
  jsonRequest(base, '/settings/channels/review', 'ChannelActionReview', proof, 'POST', validateWire('ChannelActionRequest', body), undefined, signal);
export const getChannelReceipt = (base: string, proof: SessionProof, channel: string, command: string, signal?: AbortSignal): Promise<ChannelReceipt> =>
  jsonRequest(base, `/settings/channels/${id(channel)}/commands/${id(command)}`, 'ChannelReceipt', proof, 'GET', undefined, undefined, signal);
export const sendChannel = (base: string, proof: SessionProof, command: Command, signal?: AbortSignal): Promise<ChannelReceipt> =>
  jsonRequest(base, '/settings/channels/commands', 'ChannelReceipt', proof, 'POST', validateWire('Command', command), command.command_id, signal);
export const getChannelLink = (base: string, proof: SessionProof, channel: string, signal?: AbortSignal): Promise<ChannelLink> =>
  jsonRequest(base, `/settings/channels/${id(channel)}/link`, 'ChannelLink', proof, 'GET', undefined, undefined, signal);
export const getPlugins = (base: string, proof: SessionProof, search = '', source = 'all', cursor?: string, signal?: AbortSignal): Promise<PluginCatalogPage> =>
  jsonRequest(base, '/settings/plugins' + query({query:search,source,cursor}), 'PluginCatalogPage', proof, 'GET', undefined, undefined, signal);
export const getPlugin = (base: string, proof: SessionProof, plugin: string, signal?: AbortSignal): Promise<PluginDetail> =>
  jsonRequest(base, `/settings/plugins/${id(plugin)}`, 'PluginDetail', proof, 'GET', undefined, undefined, signal);
export const reviewPlugin = (base: string, proof: SessionProof, plugin: string, body: PluginReviewRequest, signal?: AbortSignal): Promise<PluginReview> =>
  jsonRequest(base, `/settings/plugins/${id(plugin)}/review`, 'PluginReview', proof, 'POST', validateWire('PluginReviewRequest', body), undefined, signal);
export const sendPlugin = (base: string, proof: SessionProof, plugin: string, command: Command, signal?: AbortSignal): Promise<PluginReceipt> =>
  jsonRequest(base, `/settings/plugins/${id(plugin)}/commands`, 'PluginReceipt', proof, 'POST', validateWire('Command', command), command.command_id, signal);
export const getSkills = (base: string, proof: SessionProof, search = '', source?: string, cursor?: string, filter?: string, sort?: string, signal?: AbortSignal): Promise<SkillPage> =>
  jsonRequest(base, '/settings/skills' + query({query:search,source,cursor,filter,sort}), 'SkillPage', proof, 'GET', undefined, undefined, signal);
export const getSkill = (base: string, proof: SessionProof, skill: string, signal?: AbortSignal): Promise<SkillDetail> =>
  jsonRequest(base, `/settings/skills/items/${id(skill)}`, 'SkillDetail', proof, 'GET', undefined, undefined, signal);
export const getSkillProposals = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SkillProposalPage> =>
  jsonRequest(base, '/settings/skill-proposals', 'SkillProposalPage', proof, 'GET', undefined, undefined, signal);
export const reviewSkill = (base: string, proof: SessionProof, body: SkillReviewRequest, signal?: AbortSignal): Promise<SkillReview> =>
  jsonRequest(base, '/settings/skills/review', 'SkillReview', proof, 'POST', validateWire('SkillReviewRequest', body), undefined, signal);
export const getSkillReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<SkillReceipt> =>
  jsonRequest(base, `/settings/skills/commands/${id(command)}`, 'SkillReceipt', proof, 'GET', undefined, undefined, signal);
export const sendSkill = (base: string, proof: SessionProof, command: Command, signal?: AbortSignal): Promise<SkillReceipt> =>
  jsonRequest(base, '/settings/skills/commands', 'SkillReceipt', proof, 'POST', validateWire('Command', command), command.command_id, signal);
export const getGoals = (base: string, proof: SessionProof, conversation: string, search = '', cursor?: string, signal?: AbortSignal): Promise<GoalPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/goals` + query({query:search,cursor}), 'GoalPage', proof, 'GET', undefined, undefined, signal);
export const getGoal = (base: string, proof: SessionProof, conversation: string, goal: string, signal?: AbortSignal): Promise<GoalDetail> =>
  jsonRequest(base, `/conversations/${id(conversation)}/goals/items/${id(goal)}`, 'GoalDetail', proof, 'GET', undefined, undefined, signal);
export const reviewGoal = (base: string, proof: SessionProof, conversation: string, body: GoalCommandPayload, signal?: AbortSignal): Promise<GoalReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/goals/review`, 'GoalReview', proof, 'POST', validateWire('GoalCommandPayload', body), undefined, signal);
export const getGoalReceipt = (base: string, proof: SessionProof, conversation: string, command: string, signal?: AbortSignal): Promise<GoalReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/goals/commands/${id(command)}`, 'GoalReceipt', proof, 'GET', undefined, undefined, signal);
export const sendGoal = (base: string, proof: SessionProof, conversation: string, command: Command, signal?: AbortSignal): Promise<GoalReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/goals/commands`, 'GoalReceipt', proof, 'POST', validateWire('Command', command), command.command_id, signal);
export const getProfiles = (base: string, proof: SessionProof, search = '', scope?: string, cursor?: string, signal?: AbortSignal): Promise<ProfilePage> =>
  jsonRequest(base, '/settings/profiles' + query({query:search,scope,cursor}), 'ProfilePage', proof, 'GET', undefined, undefined, signal);
export const getProfile = (base: string, proof: SessionProof, profile: string, signal?: AbortSignal): Promise<ProfileDetail> =>
  jsonRequest(base, `/settings/profiles/items/${id(profile)}`, 'ProfileDetail', proof, 'GET', undefined, undefined, signal);
export const getProfileInstructions = (base: string, proof: SessionProof, profile: string, signal?: AbortSignal): Promise<ProfileInstructions> =>
  jsonRequest(base, `/settings/profiles/items/${id(profile)}/instructions`, 'ProfileInstructions', proof, 'GET', undefined, undefined, signal);
export const reviewProfile = (base: string, proof: SessionProof, body: ProfileCommandPayload, signal?: AbortSignal): Promise<ProfileReview> =>
  jsonRequest(base, '/settings/profiles/review', 'ProfileReview', proof, 'POST', validateWire('ProfileCommandPayload', body), undefined, signal);
export const getProfileReceipt = (base: string, proof: SessionProof, profile: string, command: string, signal?: AbortSignal): Promise<ProfileReceipt> =>
  jsonRequest(base, `/settings/profiles/${id(profile)}/receipts/${id(command)}`, 'ProfileReceipt', proof, 'GET', undefined, undefined, signal);
export const sendProfile = (base: string, proof: SessionProof, command: Command, signal?: AbortSignal): Promise<ProfileReceipt> =>
  jsonRequest(base, '/settings/profiles/commands', 'ProfileReceipt', proof, 'POST', validateWire('Command', command), command.command_id, signal);
export const getDeveloperRepository = (base: string, proof: SessionProof, conversation: string, binding: string, signal?: AbortSignal): Promise<DeveloperRepositorySnapshot> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/repository`, 'DeveloperRepositorySnapshot', proof, 'GET', undefined, undefined, signal);
export const reviewDeveloperRepository = (base: string, proof: SessionProof, conversation: string, binding: string, body: DeveloperRepositoryReviewRequest, signal?: AbortSignal): Promise<DeveloperRepositoryReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/repository/review`, 'DeveloperRepositoryReview', proof, 'POST', validateWire('DeveloperRepositoryReviewRequest', body), undefined, signal);
export const getDeveloperRepositoryReceipt = (base: string, proof: SessionProof, conversation: string, binding: string, command: string, signal?: AbortSignal): Promise<DeveloperRepositoryReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/repository/commands/${id(command)}`, 'DeveloperRepositoryReceipt', proof, 'GET', undefined, undefined, signal);
export const sendDeveloperRepository = (base: string, proof: SessionProof, conversation: string, binding: string, command: Command, signal?: AbortSignal): Promise<DeveloperRepositoryReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/repository/commands`, 'DeveloperRepositoryReceipt', proof, 'POST', validateWire('Command', command), command.command_id, signal);
export const getCustomTools = (base: string, proof: SessionProof, conversation: string, binding: string, signal?: AbortSignal): Promise<CustomToolSnapshot> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/custom-tools`, 'CustomToolSnapshot', proof, 'GET', undefined, undefined, signal);
export const getCustomToolReceipt = (base: string, proof: SessionProof, conversation: string, binding: string, command: string, signal?: AbortSignal): Promise<CustomToolReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/custom-tools/commands/${id(command)}`, 'CustomToolReceipt', proof, 'GET', undefined, undefined, signal);
export const sendCustomToolCommand = (base: string, proof: SessionProof, conversation: string, binding: string, command: CustomToolCommand, signal?: AbortSignal): Promise<CustomToolReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/custom-tools/commands`, 'CustomToolReceipt', proof, 'POST', validateWire('CustomToolCommand', command), command.command_id, signal);
export const getCustomToolLibrary = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<CustomToolLibrary> =>
  jsonRequest(base, '/custom-tools', 'CustomToolLibrary', proof, 'GET', undefined, undefined, signal);
export const getCustomToolLibraryReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<CustomToolLibraryReceipt> =>
  jsonRequest(base, `/custom-tools/commands/${id(command)}`, 'CustomToolLibraryReceipt', proof, 'GET', undefined, undefined, signal);
export const sendCustomToolLibraryCommand = (base: string, proof: SessionProof, command: CustomToolLibraryCommand, signal?: AbortSignal): Promise<CustomToolLibraryReceipt> =>
  jsonRequest(base, '/custom-tools/commands', 'CustomToolLibraryReceipt', proof, 'POST', validateWire('CustomToolLibraryCommand', command), command.command_id, signal);
export const getDownloadsLocation = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<DownloadsLocationView> =>
  jsonRequest(base, '/storage/downloads', 'DownloadsLocationView', proof, 'GET', undefined, undefined, signal);
export const planDownloadsMove = (base: string, proof: SessionProof, body: DownloadsMoveRequest, signal?: AbortSignal): Promise<DownloadsMovePlan> =>
  jsonRequest(base, '/storage/downloads/plan', 'DownloadsMovePlan', proof, 'POST', validateWire('DownloadsMoveRequest', body), undefined, signal);
export const startDownloadsMove = (base: string, proof: SessionProof, body: DownloadsMoveRequest, signal?: AbortSignal): Promise<DownloadsMovePlan> =>
  jsonRequest(base, '/storage/downloads/move', 'DownloadsMovePlan', proof, 'POST', validateWire('DownloadsMoveRequest', body), undefined, signal);
export const cancelDownloadsMove = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<DownloadsLocationView> =>
  jsonRequest(base, '/storage/downloads/move/cancel', 'DownloadsLocationView', proof, 'POST', undefined, undefined, signal);
export const getStorage = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<StorageView> =>
  jsonRequest(base, '/storage', 'StorageView', proof, 'GET', undefined, undefined, signal);
/** The person read what an earlier restore damaged (U108): it stays away until another restore does. */
export const dismissRestoredDamage = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<StorageView> =>
  jsonRequest(base, '/storage/restored-damage', 'StorageView', proof, 'DELETE', undefined, undefined, signal);
export const planStorageFreeUp = (base: string, proof: SessionProof, area: string, signal?: AbortSignal): Promise<StorageFreeUp> =>
  jsonRequest(base, `/storage/areas/${id(area)}/free-up`, 'StorageFreeUp', proof, 'GET', undefined, undefined, signal);
export const freeUpStorage = (base: string, proof: SessionProof, area: string, signal?: AbortSignal): Promise<StorageFreeUp> =>
  jsonRequest(base, `/storage/areas/${id(area)}/free-up`, 'StorageFreeUp', proof, 'POST', undefined, undefined, signal);
export const putBackStorageHeld = (base: string, proof: SessionProof, area: string, body: StorageHeldRequest, signal?: AbortSignal): Promise<StorageFreeUp> =>
  jsonRequest(base, `/storage/areas/${id(area)}/held/put-back`, 'StorageFreeUp', proof, 'POST', validateWire('StorageHeldRequest', body), undefined, signal);
export const deleteStorageHeld = (base: string, proof: SessionProof, area: string, signal?: AbortSignal): Promise<StorageFreeUp> =>
  jsonRequest(base, `/storage/areas/${id(area)}/held/delete`, 'StorageFreeUp', proof, 'POST', undefined, undefined, signal);
export const deleteStorageRemoved = (base: string, proof: SessionProof, area: string, body: StorageRemovedRequest, signal?: AbortSignal): Promise<StorageFreeUp> =>
  jsonRequest(base, `/storage/areas/${id(area)}/removed/delete`, 'StorageFreeUp', proof, 'POST', validateWire('StorageRemovedRequest', body), undefined, signal);
export const openStorageFolder = (base: string, proof: SessionProof, area: string, signal?: AbortSignal): Promise<StorageOpenResult> =>
  jsonRequest(base, `/storage/areas/${id(area)}/open`, 'StorageOpenResult', proof, 'POST', undefined, undefined, signal);
export const removeProjectsPython = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<DownloadsLocationView> =>
  jsonRequest(base, '/storage/downloads/python/remove', 'DownloadsLocationView', proof, 'POST', undefined, undefined, signal);
export const getDataBackup = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<DataBackupState> =>
  jsonRequest(base, '/data/backup', 'DataBackupState', proof, 'GET', undefined, undefined, signal);
export const sendDataBackupCommand = (base: string, proof: SessionProof, command: DataBackupCommand, signal?: AbortSignal): Promise<DataBackupReceipt> =>
  jsonRequest(base, '/data/backup/commands', 'DataBackupReceipt', proof, 'POST', validateWire('DataBackupCommand', command), command.command_id, signal);
/** The last backup, for a device that can't open the Backups folder; ``name`` is the one on screen. */
export async function downloadDataBackup(base: string, proof: SessionProof, name: string, signal?: AbortSignal): Promise<Blob> {
  const response = await fetch(`${base}/api/v1/data/backup/download` + query({name}), {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  const encoding = response.headers.get('Content-Encoding')?.trim().toLowerCase();
  const length = response.headers.get('Content-Length');
  const data = await response.blob();
  // The server stops sending when the device is signed out: a short archive is never saved.
  if ((!encoding || encoding === 'identity') && length !== null && Number(length) !== data.size)
    throw new Error('protocol_incompatible');
  return data;
}
export const beginDataBackupUpload = (base: string, proof: SessionProof, body: DataBackupUploadRequest, signal?: AbortSignal): Promise<DataBackupUploadView> =>
  jsonRequest(base, '/data/backup/uploads', 'DataBackupUploadView', proof, 'POST', validateWire('DataBackupUploadRequest', body), undefined, signal);
export const getDataBackupUpload = (base: string, proof: SessionProof, upload: string, signal?: AbortSignal): Promise<DataBackupUploadView> =>
  jsonRequest(base, `/data/backup/uploads/${id(upload)}`, 'DataBackupUploadView', proof, 'GET', undefined, undefined, signal);
export const cancelDataBackupUpload = (base: string, proof: SessionProof, upload: string, signal?: AbortSignal): Promise<UploadCancelled> =>
  jsonRequest(base, `/data/backup/uploads/${id(upload)}`, 'UploadCancelled', proof, 'DELETE', undefined, undefined, signal);
export async function uploadDataBackupChunk(base: string, proof: SessionProof, upload: string, offset: number, data: Blob, signal?: AbortSignal): Promise<DataBackupUploadView> {
  if (data.size > 1048576) throw new Error('payload_too_large');
  const response = await fetch(`${base}/api/v1/data/backup/uploads/${id(upload)}/chunks` + query({offset}), {
    method: 'PUT', credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), body: data, signal,
  });
  const value = await response.json();
  if (!response.ok) throw validateWire<Problem>('Problem', value);
  return validateWire<DataBackupUploadView>('DataBackupUploadView', value);
}
export const getMemoryImportSources = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<MemoryImportSources> =>
  jsonRequest(base, '/knowledge/import/sources', 'MemoryImportSources', proof, 'GET', undefined, undefined, signal);
export const beginMemoryImport = (base: string, proof: SessionProof, body: MemoryImportRequest, signal?: AbortSignal): Promise<MemoryImportBatch> =>
  jsonRequest(base, '/knowledge/import/batches', 'MemoryImportBatch', proof, 'POST', validateWire('MemoryImportRequest', body), undefined, signal);
export const getMemoryImport = (base: string, proof: SessionProof, batch: string, signal?: AbortSignal): Promise<MemoryImportBatch> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}`, 'MemoryImportBatch', proof, 'GET', undefined, undefined, signal);
export const discardMemoryImport = (base: string, proof: SessionProof, batch: string, signal?: AbortSignal): Promise<UploadCancelled> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}`, 'UploadCancelled', proof, 'DELETE', undefined, undefined, signal);
export const addMemoryImportFile = (base: string, proof: SessionProof, batch: string, body: MemoryImportFileRequest, signal?: AbortSignal): Promise<MemoryImportFileView> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/files`, 'MemoryImportFileView', proof, 'POST', validateWire('MemoryImportFileRequest', body), undefined, signal);
export const getMemoryImportFile = (base: string, proof: SessionProof, batch: string, file: string, signal?: AbortSignal): Promise<MemoryImportFileView> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/files/${id(file)}`, 'MemoryImportFileView', proof, 'GET', undefined, undefined, signal);
export const removeMemoryImportFile = (base: string, proof: SessionProof, batch: string, file: string, signal?: AbortSignal): Promise<UploadCancelled> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/files/${id(file)}`, 'UploadCancelled', proof, 'DELETE', undefined, undefined, signal);
export async function uploadMemoryImportChunk(base: string, proof: SessionProof, batch: string, file: string, offset: number, data: Blob, signal?: AbortSignal): Promise<MemoryImportFileView> {
  if (data.size > 1048576) throw new Error('payload_too_large');
  const response = await fetch(`${base}/api/v1/knowledge/import/batches/${id(batch)}/files/${id(file)}/chunks` + query({offset}), {
    method: 'PUT', credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), body: data, signal,
  });
  const value = await response.json();
  if (!response.ok) throw validateWire<Problem>('Problem', value);
  return validateWire<MemoryImportFileView>('MemoryImportFileView', value);
}
export const addMemoryImportText = (base: string, proof: SessionProof, batch: string, body: MemoryImportText, signal?: AbortSignal): Promise<MemoryImportBatch> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/text`, 'MemoryImportBatch', proof, 'POST', validateWire('MemoryImportText', body), undefined, signal);
export const scanMemoryImport = (base: string, proof: SessionProof, batch: string, body: MemoryImportRequest, signal?: AbortSignal): Promise<MemoryImportBatch> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/scan`, 'MemoryImportBatch', proof, 'POST', validateWire('MemoryImportRequest', body), undefined, signal);
export const findMemoryImportConversations = (base: string, proof: SessionProof, batch: string, body: MemoryImportRequest, signal?: AbortSignal): Promise<MemoryImportBatch> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/conversations`, 'MemoryImportBatch', proof, 'POST', validateWire('MemoryImportRequest', body), undefined, signal);
export const cancelMemoryImportStep = (base: string, proof: SessionProof, batch: string, body: MemoryImportRequest, signal?: AbortSignal): Promise<MemoryImportBatch> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/cancel`, 'MemoryImportBatch', proof, 'POST', validateWire('MemoryImportRequest', body), undefined, signal);
export const getMemoryImportCandidates = (base: string, proof: SessionProof, batch: string, signal?: AbortSignal): Promise<MemoryImportCandidatePage> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/candidates`, 'MemoryImportCandidatePage', proof, 'GET', undefined, undefined, signal);
export const previewMemoryImport = (base: string, proof: SessionProof, batch: string, body: MemoryImportPreviewRequest, signal?: AbortSignal): Promise<MemoryImportBatch> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/preview`, 'MemoryImportBatch', proof, 'POST', validateWire('MemoryImportPreviewRequest', body), undefined, signal);
export const getMemoryImportPreview = (base: string, proof: SessionProof, batch: string, signal?: AbortSignal): Promise<MemoryImportPreview> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/preview`, 'MemoryImportPreview', proof, 'GET', undefined, undefined, signal);
export const applyMemoryImport = (base: string, proof: SessionProof, batch: string, command: MemoryImportApply, signal?: AbortSignal): Promise<MemoryImportReceipt> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/apply`, 'MemoryImportReceipt', proof, 'POST', validateWire('MemoryImportApply', command), command.command_id, signal);
export const undoMemoryImport = (base: string, proof: SessionProof, batch: string, command: MemoryImportUndo, signal?: AbortSignal): Promise<MemoryImportReceipt> =>
  jsonRequest(base, `/knowledge/import/batches/${id(batch)}/undo`, 'MemoryImportReceipt', proof, 'POST', validateWire('MemoryImportUndo', command), command.command_id, signal);
export const getMemoryReviewOverview = (base: string, proof: SessionProof, import_batch?: string, signal?: AbortSignal): Promise<MemoryReviewOverview> =>
  jsonRequest(base, '/knowledge/review/overview' + query({import_batch}), 'MemoryReviewOverview', proof, 'GET', undefined, undefined, signal);
export const beginMemoryReview = (base: string, proof: SessionProof, body: MemoryReviewRequest, signal?: AbortSignal): Promise<MemoryReviewRun> =>
  jsonRequest(base, '/knowledge/review/runs', 'MemoryReviewRun', proof, 'POST', validateWire('MemoryReviewRequest', body), undefined, signal);
export const getMemoryReview = (base: string, proof: SessionProof, run: string, signal?: AbortSignal): Promise<MemoryReviewRun> =>
  jsonRequest(base, `/knowledge/review/runs/${id(run)}`, 'MemoryReviewRun', proof, 'GET', undefined, undefined, signal);
export const discardMemoryReview = (base: string, proof: SessionProof, run: string, signal?: AbortSignal): Promise<UploadCancelled> =>
  jsonRequest(base, `/knowledge/review/runs/${id(run)}`, 'UploadCancelled', proof, 'DELETE', undefined, undefined, signal);
export const cancelMemoryReview = (base: string, proof: SessionProof, run: string, body: MemoryReviewCancel, signal?: AbortSignal): Promise<MemoryReviewRun> =>
  jsonRequest(base, `/knowledge/review/runs/${id(run)}/cancel`, 'MemoryReviewRun', proof, 'POST', validateWire('MemoryReviewCancel', body), undefined, signal);
export const getMemoryReviewProposals = (base: string, proof: SessionProof, run: string, signal?: AbortSignal): Promise<MemoryReviewProposals> =>
  jsonRequest(base, `/knowledge/review/runs/${id(run)}/proposals`, 'MemoryReviewProposals', proof, 'GET', undefined, undefined, signal);
export const applyMemoryReview = (base: string, proof: SessionProof, run: string, command: MemoryReviewApply, signal?: AbortSignal): Promise<MemoryReviewReceipt> =>
  jsonRequest(base, `/knowledge/review/runs/${id(run)}/apply`, 'MemoryReviewReceipt', proof, 'POST', validateWire('MemoryReviewApply', command), command.command_id, signal);
export const undoMemoryReview = (base: string, proof: SessionProof, run: string, command: MemoryReviewUndo, signal?: AbortSignal): Promise<MemoryReviewReceipt> =>
  jsonRequest(base, `/knowledge/review/runs/${id(run)}/undo`, 'MemoryReviewReceipt', proof, 'POST', validateWire('MemoryReviewUndo', command), command.command_id, signal);
export const getInsights = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<InsightsSnapshot> =>
  jsonRequest(base, '/insights', 'InsightsSnapshot', proof, 'GET', undefined, undefined, signal);
export const getInsightReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<InsightReceipt> =>
  jsonRequest(base, `/insights/commands/${id(command)}`, 'InsightReceipt', proof, 'GET', undefined, undefined, signal);
export const sendInsightCommand = (base: string, proof: SessionProof, command: InsightCommand, signal?: AbortSignal): Promise<InsightReceipt> =>
  jsonRequest(base, '/insights/commands', 'InsightReceipt', proof, 'POST', validateWire('InsightCommand', command), command.command_id, signal);
export const getLearning = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<LearningSnapshot> =>
  jsonRequest(base, '/learning', 'LearningSnapshot', proof, 'GET', undefined, undefined, signal);
export const getLearningTraining = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<LearningTraining> =>
  jsonRequest(base, '/learning/training', 'LearningTraining', proof, 'GET', undefined, undefined, signal);
export const getLearningDownload = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<LearningDownload> =>
  jsonRequest(base, '/learning/download', 'LearningDownload', proof, 'GET', undefined, undefined, signal);
export const getLearningHardware = (base: string, proof: SessionProof, refresh = false, signal?: AbortSignal): Promise<LearningHardware> =>
  jsonRequest(base, '/learning/hardware' + query({refresh: refresh ? 'true' : undefined}), 'LearningHardware', proof, 'GET', undefined, undefined, signal);
export const getLearningModels = (base: string, proof: SessionProof, search: string, signal?: AbortSignal): Promise<LearningModelSearch> =>
  jsonRequest(base, '/learning/models' + query({query: search}), 'LearningModelSearch', proof, 'GET', undefined, undefined, signal);
export const getLearningConversation = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<LearningConversation> =>
  jsonRequest(base, `/learning/conversations/${id(conversation)}`, 'LearningConversation', proof, 'GET', undefined, undefined, signal);
export const getLearningLessons = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<LearningLessonPage> =>
  jsonRequest(base, '/learning/lessons', 'LearningLessonPage', proof, 'GET', undefined, undefined, signal);
export const getLearningVersion = (base: string, proof: SessionProof, version: number, signal?: AbortSignal): Promise<LearningVersionDetails> =>
  jsonRequest(base, `/learning/versions/${Math.trunc(version)}`, 'LearningVersionDetails', proof, 'GET', undefined, undefined, signal);
export const getLearningReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<LearningReceipt> =>
  jsonRequest(base, `/learning/commands/${id(command)}`, 'LearningReceipt', proof, 'GET', undefined, undefined, signal);
export const sendLearningCommand = (base: string, proof: SessionProof, command: LearningCommand, signal?: AbortSignal): Promise<LearningReceipt> =>
  jsonRequest(base, '/learning/commands', 'LearningReceipt', proof, 'POST', validateWire('LearningCommand', command), command.command_id, signal);
export const getConversationActions = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<ConversationActionSnapshot> =>
  jsonRequest(base, `/conversations/${id(conversation)}/actions`, 'ConversationActionSnapshot', proof, 'GET', undefined, undefined, signal);
export const reviewConversationAction = (base: string, proof: SessionProof, conversation: string, body: ConversationActionReviewRequest, signal?: AbortSignal): Promise<ConversationActionReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/actions/review`, 'ConversationActionReview', proof, 'POST', validateWire('ConversationActionReviewRequest', body), undefined, signal);
export const getConversationActionReceipt = (base: string, proof: SessionProof, conversation: string, command: string, signal?: AbortSignal): Promise<ConversationActionReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/actions/commands/${id(command)}`, 'ConversationActionReceipt', proof, 'GET', undefined, undefined, signal);
export const sendConversationAction = (base: string, proof: SessionProof, conversation: string, command: ConversationActionCommand, signal?: AbortSignal): Promise<ConversationActionReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/actions/commands`, 'ConversationActionReceipt', proof, 'POST', validateWire('ConversationActionCommand', command), command.command_id, signal);
/** What the Browser pane shows for a conversation (never starts the browser). */
export const getBrowserPane = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<BrowserPaneState> =>
  jsonRequest(base, `/conversations/${id(conversation)}/browser`, 'BrowserPaneState', proof, 'GET', undefined, undefined, signal);
/** The person's mouse, wheel and keys in the pane, played on the page. */
export const sendBrowserInput = (base: string, proof: SessionProof, conversation: string, body: BrowserInput, signal?: AbortSignal): Promise<BrowserInputResult> =>
  jsonRequest(base, `/conversations/${id(conversation)}/browser/input`, 'BrowserInputResult', proof, 'POST', validateWire('BrowserInput', body), undefined, signal);
/** The pane's controls: address bar, Back, Forward, Reload, tabs, Take control / Give back, Restart. */
export const sendBrowserAction = (base: string, proof: SessionProof, conversation: string, body: BrowserPaneAction, signal?: AbortSignal): Promise<BrowserPaneState> =>
  jsonRequest(base, `/conversations/${id(conversation)}/browser/actions`, 'BrowserPaneState', proof, 'POST', validateWire('BrowserPaneAction', body), undefined, signal);
/** Show Row-Bot how (C3): the person's steps in the pane, recorded in memory; Done, Undo, Discard, "always this". */
export const getBrowserDemo = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<BrowserDemoPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/browser/demo`, 'BrowserDemoPage', proof, 'GET', undefined, undefined, signal);
export const startBrowserDemo = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<BrowserDemoPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/browser/demo`, 'BrowserDemoPage', proof, 'POST', undefined, undefined, signal);
export const controlBrowserDemo = (base: string, proof: SessionProof, conversation: string, demo: string, action: 'stop' | 'undo' | 'discard', signal?: AbortSignal): Promise<BrowserDemoPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/browser/demo/${id(demo)}/${action}`, 'BrowserDemoPage', proof, 'POST', undefined, undefined, signal);
/** One narration clip for a demo (audio, and when it started in the demo), transcribed on this computer only. */
export async function sendBrowserDemoNarration(base: string, proof: SessionProof, conversation: string, demo: string, offset: number, audio: Blob, signal?: AbortSignal): Promise<BrowserDemoPage> {
  if (!audio.size || audio.size > 67108864) throw new Error(audio.size ? 'payload_too_large' : 'empty_audio');
  const response = await fetch(`${base}/api/v1/conversations/${id(conversation)}/browser/demo/${id(demo)}/narration` + query({offset: Math.max(0, Math.round(offset * 10) / 10)}), {
    method: 'POST', credentials: 'same-origin', cache: 'no-store', signal, body: audio,
    headers: {...proofHeaders(proof), 'Content-Type': audio.type},
  });
  const value = await response.json();
  if (!response.ok) throw validateWire<Problem>('Problem', value);
  return validateWire<BrowserDemoPage>('BrowserDemoPage', value);
}
export const setBrowserDemoAlways =(base: string, proof: SessionProof, conversation: string, demo: string, step: number, body: BrowserDemoAlways, signal?: AbortSignal): Promise<BrowserDemoPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/browser/demo/${id(demo)}/steps/${step}/always`, 'BrowserDemoPage', proof, 'POST', validateWire('BrowserDemoAlways', body), undefined, signal);
/** Sites with saved sign-ins in Row-Bot's browser. */
export const getBrowserSites =(base: string, proof: SessionProof, signal?: AbortSignal): Promise<BrowserSitePage> =>
  jsonRequest(base, '/browser/sites', 'BrowserSitePage', proof, 'GET', undefined, undefined, signal);
/** Sign out of one site, or every site. */
export const clearBrowserSites = (base: string, proof: SessionProof, body: BrowserSitesClear, signal?: AbortSignal): Promise<BrowserSitesCleared> =>
  jsonRequest(base, '/browser/sites/clear', 'BrowserSitesCleared', proof, 'POST', validateWire('BrowserSitesClear', body), undefined, signal);
/** The pane's state and live picture while it watches: state frames and JPEG frames, latest only. */
export async function* observeBrowserLive(base: string, proof: SessionProof, conversation: string,
  view: 'pane' | 'thumb', size: {width: number; height?: number; scale?: number}, signal?: AbortSignal): AsyncGenerator<{state: BrowserPaneState} | {frame: BrowserFrame}> {
  signal?.throwIfAborted();
  const fit = view === 'pane' && size.height ? {height:Math.round(size.height), scale:Math.min(4, Math.max(1, Math.round((size.scale ?? 1) * 100) / 100))} : {};
  const response = await fetch(`${base}/api/v1/conversations/${id(conversation)}/browser/live` + query({view,width:Math.round(size.width),...fit}), {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  if (!response.body) throw new Error('protocol_incompatible');
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', {fatal: true});
  let buffer = '';
  try {
    while (true) {
      const part = await reader.read();
      buffer += decoder.decode(part.value, {stream: !part.done});
      let cut: number;
      while ((cut = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0,cut); buffer = buffer.slice(cut+2);
        if (frame.length > 12000000) throw new Error('protocol_incompatible');
        const fields = Object.fromEntries(frame.split('\n').filter(l => l && !l.startsWith(':')).map(l => {
          const at = l.indexOf(':'); return [l.slice(0,at),l.slice(at+1).trimStart()];
        }));
        if (fields.event === 'state') yield {state: validateWire<BrowserPaneState>('BrowserPaneState', JSON.parse(fields.data))};
        else if (fields.event === 'frame') yield {frame: validateWire<BrowserFrame>('BrowserFrame', JSON.parse(fields.data))};
        else if (fields.event) throw new Error('protocol_incompatible');
      }
      if (buffer.length > 12000000) throw new Error('protocol_incompatible');
      if (part.done) return;
    }
  } finally {
    try { await reader.cancel(); } catch { /* The stream is already retired. */ }
    finally { reader.releaseLock(); }
  }
}
/** Buddy's stage (this computer's desktop app only): the scene, then each presence event in order. */
export async function* observePresence(base: string, proof: SessionProof, surface: 'stage' | 'pill',
  signal?: AbortSignal): AsyncGenerator<PresenceEvent> {
  signal?.throwIfAborted();
  const response = await fetch(`${base}/api/v1/presence/live` + query({surface}), {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  if (!response.body) throw new Error('protocol_incompatible');
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', {fatal: true});
  let buffer = '';
  try {
    while (true) {
      const part = await reader.read();
      buffer += decoder.decode(part.value, {stream: !part.done});
      let cut: number;
      while ((cut = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0,cut); buffer = buffer.slice(cut+2);
        if (frame.length > 65536) throw new Error('protocol_incompatible');
        const fields = Object.fromEntries(frame.split('\n').filter(l => l && !l.startsWith(':')).map(l => {
          const at = l.indexOf(':'); return [l.slice(0,at),l.slice(at+1).trimStart()];
        }));
        if (fields.event === 'presence') yield validateWire<PresenceEvent>('PresenceEvent', JSON.parse(fields.data));
        else if (fields.event) throw new Error('protocol_incompatible');
      }
      if (buffer.length > 65536) throw new Error('protocol_incompatible');
      if (part.done) return;
    }
  } finally {
    try { await reader.cancel(); } catch { /* The stream is already retired. */ }
    finally { reader.releaseLock(); }
  }
}
/** The addresses on this computer a conversation's browser may open now (F4). */
export const getBrowserLocalAddresses = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<LocalAddressPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/browser/local-addresses`, 'LocalAddressPage', proof, 'GET', undefined, undefined, signal);
/** Remove one local address from a conversation; its browser can't open it until it's allowed again. */
export const removeBrowserLocalAddress = (base: string, proof: SessionProof, conversation: string, grant: string, signal?: AbortSignal): Promise<LocalAddressPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/browser/local-addresses/${id(grant)}/remove`, 'LocalAddressPage', proof, 'POST', undefined, undefined, signal);
export const getComputerUse = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<ComputerUseSnapshot> =>
  jsonRequest(base, `/conversations/${id(conversation)}/computer`, 'ComputerUseSnapshot', proof, 'GET', undefined, undefined, signal);
export const getComputerUsePreview = (base: string, proof: SessionProof, conversation: string, revision: string, signal?: AbortSignal): Promise<ComputerUsePreview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/computer/preview` + query({revision}), 'ComputerUsePreview', proof, 'GET', undefined, undefined, signal);
export const sendComputerUseCommand = (base: string, proof: SessionProof, conversation: string, command: ComputerUseCommand, signal?: AbortSignal): Promise<ComputerUseReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/computer/commands`, 'ComputerUseReceipt', proof, 'POST', validateWire('ComputerUseCommand', command), command.command_id, signal);
export type ArtifactAuthoring = { previewId: string; capability: string };
export const getArtifactPreview = (base: string, proof: SessionProof, conversation: string, binding: string, page_id?: string, known_revision?: string, signal?: AbortSignal, authoring?: ArtifactAuthoring): Promise<ArtifactPreview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/preview` + query({page_id,known_revision,...(authoring ? {authoring:'true',preview_id:authoring.previewId,capability:authoring.capability} : {})}), 'ArtifactPreview', proof, 'GET', undefined, undefined, signal);
export const getArtifactEditing = (base: string, proof: SessionProof, conversation: string, binding: string, page_id?: string, page_cursor?: string, element_cursor?: string, history_cursor?: string, element_id?: string, limit = 25, signal?: AbortSignal): Promise<ArtifactEditingState> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/editing` + query({page_id,page_cursor,element_cursor,history_cursor,element_id,limit}), 'ArtifactEditingState', proof, 'GET', undefined, undefined, signal);
export const getArtifactPalette = (base: string, proof: SessionProof, conversation: string, binding: string, expected_revision: string, search = '', signal?: AbortSignal): Promise<DesignerPalette> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/palette` + query({expected_revision,query:search}), 'DesignerPalette', proof, 'GET', undefined, undefined, signal);
export const previewArtifactDocumentImport = (base: string, proof: SessionProof, conversation: string, binding: string, body: ArtifactDocumentImportPreviewRequest, signal?: AbortSignal): Promise<ArtifactDocumentImportPreview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/document-import-preview`, 'ArtifactDocumentImportPreview', proof, 'POST', validateWire('ArtifactDocumentImportPreviewRequest', body), undefined, signal);
export const getArtifactLifecycle = (base: string, proof: SessionProof, conversation: string, binding: string, expected_revision: string, signal?: AbortSignal): Promise<ArtifactLifecycleState> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/lifecycle` + query({expected_revision}), 'ArtifactLifecycleState', proof, 'GET', undefined, undefined, signal);
export const getArtifactStaticPreview = (base: string, proof: SessionProof, conversation: string, binding: string, page_id: string, signal?: AbortSignal): Promise<ArtifactPreview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/preview` + query({page_id,static_page:'true'}), 'ArtifactPreview', proof, 'GET', undefined, undefined, signal);
export type DesignControlOptions = {page_id?: string; element_id?: string; section?: DesignControlsState['section']; cursor?: string; limit?: number};
export const getDesignControls = (base: string, proof: SessionProof, conversation: string, binding: string, options: DesignControlOptions, signal?: AbortSignal): Promise<DesignControlsState> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/design-controls` + query(options), 'DesignControlsState', proof, 'GET', undefined, undefined, signal);
export async function getDesignAssetThumbnail(base: string, proof: SessionProof, conversation: string, binding: string, asset: string, signal?: AbortSignal): Promise<Blob> {
  const path = `/conversations/${id(conversation)}/artifacts/${id(binding)}/assets/${id(asset)}/thumbnail`;
  await pace(proof, path, 'GET', signal);
  const response = await fetch(`${base}/api/v1${path}`, {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  const data = await response.blob();
  if (data.size > 2097152) throw new Error('protocol_incompatible');
  return data;
}
export type DesignReviewOptions = {page_id?: string; scope?: DesignReviewState['scope']; cursor?: string; limit?: number};
export const getDesignReview = (base: string, proof: SessionProof, conversation: string, binding: string, options: DesignReviewOptions, signal?: AbortSignal): Promise<DesignReviewState> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/design-review` + query(options), 'DesignReviewState', proof, 'GET', undefined, undefined, signal);
export type DesignPresentationOptions = {page_index?: number; cursor?: string; limit?: number};
export const getDesignPresentation = (base: string, proof: SessionProof, conversation: string, binding: string, options: DesignPresentationOptions, signal?: AbortSignal): Promise<DesignPresentationState> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/presentation` + query(options), 'DesignPresentationState', proof, 'GET', undefined, undefined, signal);
export const getArtifactReviewDraft = (base: string, proof: SessionProof, conversation: string, binding: string, body: ArtifactReviewDraftRequest, signal?: AbortSignal): Promise<ArtifactReviewDraft> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/review-draft`, 'ArtifactReviewDraft', proof, 'POST', body, undefined, signal);
export const reviewArtifactPreset = (base: string, proof: SessionProof, conversation: string, binding: string, body: ArtifactPresetReviewRequest, signal?: AbortSignal): Promise<ArtifactPresetReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/preset-review`, 'ArtifactPresetReview', proof, 'POST', body, undefined, signal);
export const getWorkspaceInspector = (base: string, proof: SessionProof, conversation: string, binding: string, refresh = false, signal?: AbortSignal): Promise<WorkspaceInspector> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/inspector` + query({refresh:refresh?'true':'false'}), 'WorkspaceInspector', proof, 'GET', undefined, undefined, signal);
export const getWorkspaceChanges = (base: string, proof: SessionProof, conversation: string, binding: string, revision?: string, cursor?: string, signal?: AbortSignal): Promise<WorkspaceChanges> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/changes` + query({revision,cursor}), 'WorkspaceChanges', proof, 'GET', undefined, undefined, signal);
export const getWorkspaceDirectory = (base: string, proof: SessionProof, conversation: string, binding: string, directory = '', cursor?: string, revision?: string, signal?: AbortSignal): Promise<WorkspaceDirectory> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/directory` + query({directory,cursor,revision}), 'WorkspaceDirectory', proof, 'GET', undefined, undefined, signal);
export const getWorkspaceFile = (base: string, proof: SessionProof, conversation: string, binding: string, path: string, offset = 0, revision?: string, signal?: AbortSignal): Promise<WorkspaceFile> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/file` + query({path,offset,revision}), 'WorkspaceFile', proof, 'GET', undefined, undefined, signal);
export const getWorkspaceDiff = (base: string, proof: SessionProof, conversation: string, binding: string, path: string, snapshot_revision: string, offset = 0, revision?: string, signal?: AbortSignal): Promise<WorkspaceDiff> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/diff` + query({path,snapshot_revision,offset,revision}), 'WorkspaceDiff', proof, 'GET', undefined, undefined, signal);
export const getWorkspaceChangeSets = (base: string, proof: SessionProof, conversation: string, binding: string, revision: string, cursor?: string, signal?: AbortSignal): Promise<WorkspaceChangeSetPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/change-sets` + query({revision,cursor}), 'WorkspaceChangeSetPage', proof, 'GET', undefined, undefined, signal);
export const getWorkspaceChangeSetFiles = (base: string, proof: SessionProof, conversation: string, binding: string, change: string, revision: string, cursor?: string, signal?: AbortSignal): Promise<WorkspaceChangeSetFiles> =>
  jsonRequest(base, `/conversations/${id(conversation)}/workspaces/${id(binding)}/change-sets/${id(change)}` + query({revision,cursor}), 'WorkspaceChangeSetFiles', proof, 'GET', undefined, undefined, signal);
export const getLazyContent = (base: string, proof: SessionProof, conversation: string, message: string,
  limit_bytes = 65536, cursor?: string, signal?: AbortSignal): Promise<LazyContent> =>
  jsonRequest(base, `/conversations/${id(conversation)}/content/${id(message)}` + query({limit_bytes,cursor}), 'LazyContent', proof, 'GET', undefined, undefined, signal);
export const getReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<CommandReceipt> =>
  jsonRequest(base, `/commands/${id(command)}`, 'CommandReceipt', proof, 'GET', undefined, undefined, signal);
export const getProviderSettings = (base: string, proof: SessionProof, provider: string, signal?: AbortSignal): Promise<ProviderSettingsSnapshot> =>
  jsonRequest(base, `/settings/providers/${id(provider)}/credential`, 'ProviderSettingsSnapshot', proof, 'GET', undefined, undefined, signal);
export const getKnowledgeEditor = (base: string, proof: SessionProof, entity: string | null, signal?: AbortSignal): Promise<KnowledgeEditorState> =>
  jsonRequest(base, '/knowledge/entities/editor' + query({entity_id:entity ?? undefined}), 'KnowledgeEditorState', proof, 'GET', undefined, undefined, signal);
export const reviewKnowledge = (base: string, proof: SessionProof, body: KnowledgeReviewRequest, signal?: AbortSignal): Promise<KnowledgeReview> =>
  jsonRequest(base, '/knowledge/entities/review', 'KnowledgeReview', proof, 'POST', validateWire('KnowledgeReviewRequest', body), undefined, signal);
export const getKnowledgeReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<KnowledgeReceipt> =>
  jsonRequest(base, `/knowledge/entities/commands/${id(command)}`, 'KnowledgeReceipt', proof, 'GET', undefined, undefined, signal);
export const sendKnowledge = (base: string, proof: SessionProof, command: Command, signal?: AbortSignal): Promise<KnowledgeReceipt> =>
  jsonRequest(base, '/knowledge/entities/commands', 'KnowledgeReceipt', proof, 'POST', command, command.command_id, signal);
export const reviewKnowledgeMaintenance = (base: string, proof: SessionProof, body: KnowledgeMaintenanceRequest, signal?: AbortSignal): Promise<KnowledgeMaintenanceReview> =>
  jsonRequest(base, '/knowledge/maintenance/review', 'KnowledgeMaintenanceReview', proof, 'POST', validateWire('KnowledgeMaintenanceRequest', body), undefined, signal);
export const getKnowledgeMaintenanceReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<KnowledgeMaintenanceReceipt> =>
  jsonRequest(base, `/knowledge/maintenance/commands/${id(command)}`, 'KnowledgeMaintenanceReceipt', proof, 'GET', undefined, undefined, signal);
export const sendKnowledgeMaintenance = (base: string, proof: SessionProof, command: KnowledgeMaintenanceCommand, signal?: AbortSignal): Promise<KnowledgeMaintenanceReceipt> =>
  jsonRequest(base, '/knowledge/maintenance/commands', 'KnowledgeMaintenanceReceipt', proof, 'POST', validateWire('KnowledgeMaintenanceCommand', command), command.command_id, signal);
export const undoKnowledgeForget = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<KnowledgeForgetUndoReceipt> =>
  jsonRequest(base, `/knowledge/maintenance/commands/${id(command)}/undo`, 'KnowledgeForgetUndoReceipt', proof, 'POST', undefined, undefined, signal);
export const getKnowledgeForgetCopies = (base: string, proof: SessionProof, source: KnowledgeForgetSource, signal?: AbortSignal): Promise<KnowledgeForgetCopies> =>
  jsonRequest(base, '/knowledge/forget-copies' + query({kind: source.kind, source_id: source.id}), 'KnowledgeForgetCopies', proof, 'GET', undefined, undefined, signal);
export const getKnowledgeForgetCopy = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<KnowledgeForgetCopyReview> =>
  jsonRequest(base, `/knowledge/maintenance/commands/${id(command)}/copy`, 'KnowledgeForgetCopyReview', proof, 'GET', undefined, undefined, signal);
export const deleteKnowledgeForgetCopy = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<KnowledgeForgetCopyDeleted> =>
  jsonRequest(base, `/knowledge/maintenance/commands/${id(command)}/copy`, 'KnowledgeForgetCopyDeleted', proof, 'DELETE', undefined, undefined, signal);
export const getKnowledgeRelations = (base: string, proof: SessionProof, entity: string, cursor?: string, signal?: AbortSignal): Promise<KnowledgeRelationPage> =>
  jsonRequest(base, '/knowledge/relations' + query({entity_id:entity, cursor}), 'KnowledgeRelationPage', proof, 'GET', undefined, undefined, signal);
export const reviewKnowledgeRelation = (base: string, proof: SessionProof, body: KnowledgeRelationReviewRequest, signal?: AbortSignal): Promise<KnowledgeRelationReview> =>
  jsonRequest(base, '/knowledge/relations/review', 'KnowledgeRelationReview', proof, 'POST', validateWire('KnowledgeRelationReviewRequest', body), undefined, signal);
export const getKnowledgeRelationReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<KnowledgeRelationReceipt> =>
  jsonRequest(base, `/knowledge/relations/commands/${id(command)}`, 'KnowledgeRelationReceipt', proof, 'GET', undefined, undefined, signal);
export const sendKnowledgeRelation = (base: string, proof: SessionProof, command: Command, signal?: AbortSignal): Promise<KnowledgeRelationReceipt> =>
  jsonRequest(base, '/knowledge/relations/commands', 'KnowledgeRelationReceipt', proof, 'POST', command, command.command_id, signal);
export const getRuntimeInstallation = (base: string, proof: SessionProof, runtime: string, signal?: AbortSignal): Promise<RuntimeInstallationSnapshot> =>
  jsonRequest(base, `/settings/mcp/installations/${encodeURIComponent(runtime)}`, 'RuntimeInstallationSnapshot', proof, 'GET', undefined, undefined, signal);
export const getDocumentQueue = (base: string, proof: SessionProof, kind: string, batch_id?: string, cursor?: string, signal?: AbortSignal): Promise<DocumentQueuePage> =>
  jsonRequest(base, '/documents/queue' + query({kind,batch_id,cursor}), 'DocumentQueuePage', proof, 'GET', undefined, undefined, signal);
export const reviewDocumentUpload = (base: string, proof: SessionProof, body: DocumentUploadReviewRequest, signal?: AbortSignal): Promise<DocumentUploadReview> =>
  jsonRequest(base, '/documents/uploads/review', 'DocumentUploadReview', proof, 'POST', validateWire('DocumentUploadReviewRequest', body), undefined, signal);
export const getDocumentUploadReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<DocumentUploadReceipt> =>
  jsonRequest(base, `/documents/uploads/commands/${encodeURIComponent(command)}`, 'DocumentUploadReceipt', proof, 'GET', undefined, undefined, signal);
export const reviewDocumentProcessing = (base: string, proof: SessionProof, conversation: string, body: DocumentProcessingReviewRequest, signal?: AbortSignal): Promise<DocumentProcessingReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/documents/processing/review`, 'DocumentProcessingReview', proof, 'POST', validateWire('DocumentProcessingReviewRequest', body), undefined, signal);
export const executeDocumentProcessing = (base: string, proof: SessionProof, conversation: string, body: Command, signal?: AbortSignal): Promise<DocumentProcessingReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/documents/processing/commands`, 'DocumentProcessingReceipt', proof, 'POST', validateWire('Command', body), body.command_id, signal);
export const getDocumentProcessingReceipt = (base: string, proof: SessionProof, conversation: string, command: string, signal?: AbortSignal): Promise<DocumentProcessingReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/documents/processing/commands/${id(command)}`, 'DocumentProcessingReceipt', proof, 'GET', undefined, undefined, signal);
export const reviewDocumentKeep = (base: string, proof: SessionProof, conversation: string, body: DocumentKeepReviewRequest, signal?: AbortSignal): Promise<DocumentKeepReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/documents/keep/review`, 'DocumentKeepReview', proof, 'POST', validateWire('DocumentKeepReviewRequest', body), undefined, signal);
export const executeDocumentKeep = (base: string, proof: SessionProof, conversation: string, body: Command, signal?: AbortSignal): Promise<DocumentKeepReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/documents/keep/commands`, 'DocumentKeepReceipt', proof, 'POST', validateWire('Command', body), body.command_id, signal);
export const getDocumentKeepReceipt = (base: string, proof: SessionProof, conversation: string, command: string, signal?: AbortSignal): Promise<DocumentKeepReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/documents/keep/commands/${id(command)}`, 'DocumentKeepReceipt', proof, 'GET', undefined, undefined, signal);
export async function uploadDocuments(base: string, proof: SessionProof, command: Command, files: readonly File[], signal?: AbortSignal): Promise<DocumentUploadReceipt> {
  validateWire('Command', command);
  if (command.type !== 'document.upload') throw new Error('invalid_command');
  const metadata = command.payload.files as {name:string;size_bytes:number}[];
  if (files.length !== metadata.length || files.some((file, index) => file.name !== metadata[index].name || file.size !== metadata[index].size_bytes)) throw new Error('invalid_document_upload');
  const encoded = new TextEncoder().encode(JSON.stringify(command));
  if (encoded.byteLength > 16384) throw new Error('payload_too_large');
  const prefix = new ArrayBuffer(4);
  new DataView(prefix).setUint32(0, encoded.byteLength, false);
  await pace(proof, '/documents/uploads/commands', 'POST', signal, command);
  signal?.throwIfAborted();
  const response = await fetch(`${base}/api/v1/documents/uploads/commands`, {method:'POST', credentials:'same-origin', cache:'no-store', signal,
    headers:{...proofHeaders(proof), 'Content-Type':'application/vnd.row-bot.document-upload-v1', 'Idempotency-Key':command.command_id},
    body:new Blob([prefix, encoded, ...files])});
  const value: unknown = await response.json();
  if (!response.ok) throw validateWire<Problem>('Problem', value);
  return validateWire<DocumentUploadReceipt>('DocumentUploadReceipt', value);
}
export const reviewDocumentControl = (base: string, proof: SessionProof, body: DocumentControlReviewRequest, signal?: AbortSignal): Promise<DocumentControlReview> =>
  jsonRequest(base, '/documents/queue/review', 'DocumentControlReview', proof, 'POST', validateWire('DocumentControlReviewRequest', body), undefined, signal);
export const executeDocumentControl = (base: string, proof: SessionProof, body: Command, signal?: AbortSignal): Promise<DocumentControlReceipt> =>
  jsonRequest(base, '/documents/queue/commands', 'DocumentControlReceipt', proof, 'POST', validateWire('Command', body), body.command_id, signal);
export const getDocumentControlReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<DocumentControlReceipt> =>
  jsonRequest(base, `/documents/queue/commands/${encodeURIComponent(command)}`, 'DocumentControlReceipt', proof, 'GET', undefined, undefined, signal);
export const reviewRuntimeInstallation = (base: string, proof: SessionProof, body: RuntimeInstallationReviewRequest, signal?: AbortSignal): Promise<RuntimeInstallationReview> =>
  jsonRequest(base, '/settings/mcp/installations/review', 'RuntimeInstallationReview', proof, 'POST', validateWire('RuntimeInstallationReviewRequest', body), undefined, signal);
export const executeRuntimeInstallation = (base: string, proof: SessionProof, body: Command, signal?: AbortSignal): Promise<RuntimeInstallationReceipt> =>
  jsonRequest(base, '/settings/mcp/installations/commands', 'RuntimeInstallationReceipt', proof, 'POST', validateWire('Command', body), body.command_id, signal);
export const getRuntimeInstallationReceipt = (base: string, proof: SessionProof, runtime: string, command: string, signal?: AbortSignal): Promise<RuntimeInstallationReceipt> =>
  jsonRequest(base, `/settings/mcp/installations/${encodeURIComponent(runtime)}/commands/${encodeURIComponent(command)}`, 'RuntimeInstallationReceipt', proof, 'GET', undefined, undefined, signal);
export const getMcpPolicy = (base: string, proof: SessionProof, server: string | null, search: string, cursor?: string, signal?: AbortSignal, target?: McpTarget): Promise<McpPolicyPage> =>
  jsonRequest(base, '/settings/mcp/policy' + query({...targetQuery(target),server_id:server ?? undefined,query:search,cursor}), 'McpPolicyPage', proof, 'GET', undefined, undefined, signal);
export const reviewMcpPolicy = (base: string, proof: SessionProof, body: McpPolicyRequest, signal?: AbortSignal): Promise<McpPolicyReview> =>
  jsonRequest(base, '/settings/mcp/policy/review', 'McpPolicyReview', proof, 'POST', validateWire('McpPolicyRequest', body), undefined, signal);
export const getMcpChat = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<McpChatState> =>
  jsonRequest(base, '/settings/mcp/chat', 'McpChatState', proof, 'GET', undefined, undefined, signal);
export const reviewMcpChat = (base: string, proof: SessionProof, body: McpChatReviewRequest, signal?: AbortSignal): Promise<McpChatReview> =>
  jsonRequest(base, '/settings/mcp/chat/review', 'McpChatReview', proof, 'POST', validateWire('McpChatReviewRequest', body), undefined, signal);
export const reviewMcpRuntime = (base: string, proof: SessionProof, body: McpRuntimeReviewRequest, signal?: AbortSignal): Promise<McpRuntimeReview> =>
  jsonRequest(base, '/settings/mcp/runtime/review', 'McpRuntimeReview', proof, 'POST', validateWire('McpRuntimeReviewRequest', body), undefined, signal);
export type McpTarget = McpStandaloneTarget | McpPluginTarget | null;
const targetQuery = (target?: McpTarget) => target?.kind === 'plugin' ? {plugin_id:target.plugin_id,server_key:target.server_key} : {};
export const getIntegrationSources = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<IntegrationSourceList> =>
  jsonRequest(base, '/integrations/sources', 'IntegrationSourceList', proof, 'GET', undefined, undefined, signal);
export const updateIntegrationSource = (base: string, proof: SessionProof, source: string, signal?: AbortSignal): Promise<IntegrationSourceView> =>
  jsonRequest(base, `/integrations/sources/${id(source)}/update`, 'IntegrationSourceView', proof, 'POST', undefined, undefined, signal);
export const getWorkflowTemplates = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<WorkflowTemplateList> =>
  jsonRequest(base, '/integrations/workflow-templates', 'WorkflowTemplateList', proof, 'GET', undefined, undefined, signal);
export const useWorkflowTemplate = (base: string, proof: SessionProof, template: string, signal?: AbortSignal): Promise<WorkflowTemplateCreated> =>
  jsonRequest(base, `/integrations/workflow-templates/${id(template)}/use`, 'WorkflowTemplateCreated', proof, 'POST', undefined, undefined, signal);
export const setIntegrationSourceOptIn = (base: string, proof: SessionProof, source: string, body: SourceOptInChange, signal?: AbortSignal): Promise<IntegrationSourceView> =>
  jsonRequest(base, `/integrations/sources/${id(source)}/opt-in`, 'IntegrationSourceView', proof, 'PUT', validateWire('SourceOptInChange', body), undefined, signal);
export const getCatalogSchedule = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<CatalogSchedule> =>
  jsonRequest(base, '/integrations/catalog-schedule', 'CatalogSchedule', proof, 'GET', undefined, undefined, signal);
export const setCatalogSchedule = (base: string, proof: SessionProof, body: CatalogSchedule, signal?: AbortSignal): Promise<CatalogSchedule> =>
  jsonRequest(base, '/integrations/catalog-schedule', 'CatalogSchedule', proof, 'PUT', validateWire('CatalogSchedule', body), undefined, signal);
export const getApps = (base: string, proof: SessionProof, options: {query?: string} = {}, signal?: AbortSignal): Promise<AppList> =>
  jsonRequest(base, '/integrations/apps' + query(options), 'AppList', proof, 'GET', undefined, undefined, signal);
export const readAppIcons = (base: string, proof: SessionProof, ids: string[], signal?: AbortSignal): Promise<IconBatch> =>
  jsonRequest(base, '/integrations/icons' + query({ids: ids.join(',')}), 'IconBatch', proof, 'GET', undefined, undefined, signal);
export const renderAppView = (base: string, proof: SessionProof, conversation: string, body: AppViewRenderRequest, signal?: AbortSignal): Promise<AppViewRender> =>
  jsonRequest(base, `/conversations/${id(conversation)}/views`, 'AppViewRender', proof, 'POST', validateWire('AppViewRenderRequest', body), undefined, signal);
export const callAppViewTool = (base: string, proof: SessionProof, render: string, body: AppViewToolCall, signal?: AbortSignal): Promise<AppViewToolResult> =>
  jsonRequest(base, `/views/${id(render)}/tools/call`, 'AppViewToolResult', proof, 'POST', validateWire('AppViewToolCall', body), undefined, signal);
export const getAppViewSettings = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<AppViewSettings> =>
  jsonRequest(base, '/integrations/views', 'AppViewSettings', proof, 'GET', undefined, undefined, signal);
export const setAppViewSettings = (base: string, proof: SessionProof, body: AppViewSettings, signal?: AbortSignal): Promise<AppViewSettings> =>
  jsonRequest(base, '/integrations/views', 'AppViewSettings', proof, 'PUT', validateWire('AppViewSettings', body), undefined, signal);
export const setAppViewAppSetting = (base: string, proof: SessionProof, body: AppViewAppSetting, signal?: AbortSignal): Promise<AppViewSettings> =>
  jsonRequest(base, '/integrations/views/apps', 'AppViewSettings', proof, 'PUT', validateWire('AppViewAppSetting', body), undefined, signal);
export const getIntegrationItems = (base: string, proof: SessionProof, options: {query?:string;kind?:string;scope?:'installed'|'catalog';cursor?:string;all?:'true';labels?:string;runs?:'anywhere'|'hosted'|'local';no_sign_in?:'true'}, signal?: AbortSignal): Promise<IntegrationEntryPage> =>
  jsonRequest(base, '/integrations/items' + query(options), 'IntegrationEntryPage', proof, 'GET', undefined, undefined, signal);
export const searchIntegrationItems = (base: string, proof: SessionProof, body: IntegrationSearchRequest, signal?: AbortSignal): Promise<IntegrationEntryPage> =>
  jsonRequest(base, '/integrations/items/search', 'IntegrationEntryPage', proof, 'POST', validateWire('IntegrationSearchRequest', body), undefined, signal);
export const resolveIntegrationReference = (base: string, proof: SessionProof, body: IntegrationResolveRequest, signal?: AbortSignal): Promise<IntegrationEntryPage> =>
  jsonRequest(base, '/integrations/items/resolve', 'IntegrationEntryPage', proof, 'POST', validateWire('IntegrationResolveRequest', body), undefined, signal);
export const settleIntegrationItem = (base: string, proof: SessionProof, body: IntegrationSettleRequest, signal?: AbortSignal): Promise<IntegrationDetail> =>
  jsonRequest(base, '/integrations/items/settle', 'IntegrationDetail', proof, 'POST', validateWire('IntegrationSettleRequest', body), undefined, signal);
export const stopIntegrationItem = (base: string, proof: SessionProof, body: IntegrationSettleRequest, signal?: AbortSignal): Promise<IntegrationDetail> =>
  jsonRequest(base, '/integrations/items/stop', 'IntegrationDetail', proof, 'POST', validateWire('IntegrationSettleRequest', body), undefined, signal);
export async function uploadIntegrationFile(base: string, proof: SessionProof, file: Blob, name: string, signal?: AbortSignal): Promise<IntegrationEntryPage> {
  const response = await fetch(`${base}/api/v1/integrations/uploads`, {
    method: 'POST', credentials: 'same-origin', cache: 'no-store', signal, body: file,
    headers: {...proofHeaders(proof), 'content-type': 'application/octet-stream', 'x-file-name': encodeURIComponent(name).slice(0, 256)},
  });
  const value = await response.json();
  if (!response.ok) throw validateWire<Problem>('Problem', value);
  return validateWire<IntegrationEntryPage>('IntegrationEntryPage', value);
}
export const getIntegrationDetail = (base: string, proof: SessionProof, options: {item_id:string;revision?:string}, signal?: AbortSignal): Promise<IntegrationDetail> =>
  jsonRequest(base, '/integrations/detail' + query(options), 'IntegrationDetail', proof, 'GET', undefined, undefined, signal);
export const reviewInstallPlan = (base: string, proof: SessionProof, body: PlanReviewRequest, signal?: AbortSignal): Promise<InstallPlan> =>
  jsonRequest(base, '/integrations/plans/review', 'InstallPlan', proof, 'POST', validateWire('PlanReviewRequest', body), undefined, signal);
export const startInstallPlan = (base: string, proof: SessionProof, body: PlanStartRequest, signal?: AbortSignal): Promise<InstallPlan> =>
  jsonRequest(base, '/integrations/plans', 'InstallPlan', proof, 'POST', validateWire('PlanStartRequest', body), body.plan_id, signal);
export const getInstallPlan = (base: string, proof: SessionProof, plan: string, signal?: AbortSignal): Promise<InstallPlan> =>
  jsonRequest(base, `/integrations/plans/${id(plan)}`, 'InstallPlan', proof, 'GET', undefined, undefined, signal);
export const continueInstallPlan = (base: string, proof: SessionProof, plan: string, body: PlanContinueRequest, signal?: AbortSignal): Promise<InstallPlan> =>
  jsonRequest(base, `/integrations/plans/${id(plan)}/continue`, 'InstallPlan', proof, 'POST', validateWire('PlanContinueRequest', body), undefined, signal);
export const finishInstallPlanSignIn = (base: string, proof: SessionProof, plan: string, body: PlanSignInRequest, signal?: AbortSignal): Promise<InstallPlan> =>
  jsonRequest(base, `/integrations/plans/${id(plan)}/sign-in`, 'InstallPlan', proof, 'POST', validateWire('PlanSignInRequest', body), undefined, signal);
export const cancelInstallPlan = (base: string, proof: SessionProof, plan: string, signal?: AbortSignal): Promise<InstallPlan> =>
  jsonRequest(base, `/integrations/plans/${id(plan)}/cancel`, 'InstallPlan', proof, 'POST', undefined, undefined, signal);
export const getMcpConfiguration = (base: string, proof: SessionProof, search: string, cursor?: string, signal?: AbortSignal, target?: McpTarget): Promise<McpConfigurationPage> =>
  jsonRequest(base, '/settings/mcp/configuration' + query({...targetQuery(target),query:search,cursor}), 'McpConfigurationPage', proof, 'GET', undefined, undefined, signal);
export const reviewMcpConfiguration = (base: string, proof: SessionProof, body: McpConfigurationReviewRequest, signal?: AbortSignal): Promise<McpConfigurationReview> =>
  jsonRequest(base, '/settings/mcp/configuration/review', 'McpConfigurationReview', proof, 'POST', validateWire('McpConfigurationReviewRequest',body), undefined, signal);
export const cancelSubscriptionStart = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<SubscriptionFlowSnapshot> =>
  jsonRequest(base, `/settings/providers/subscriptions/starts/${id(command)}/cancel`, 'SubscriptionFlowSnapshot', proof, 'POST', {}, undefined, signal);
export const reviewDocumentRemoval = (base: string, proof: SessionProof, document_id: string | null, signal?: AbortSignal): Promise<DocumentRemovalReview> =>
  jsonRequest(base, '/knowledge/documents/removal-review', 'DocumentRemovalReview', proof, 'POST', validateWire('DocumentRemovalReviewRequest', {document_id}), undefined, signal);
export const reviewDocumentRemovalRetry = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<DocumentRemovalReview> =>
  jsonRequest(base, `/knowledge/documents/removals/${id(command)}/retry-review`, 'DocumentRemovalReview', proof, 'POST', {}, undefined, signal);
export const getDocumentRemovalReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<DocumentRemovalReceipt> =>
  jsonRequest(base, `/knowledge/documents/removals/${id(command)}`, 'DocumentRemovalReceipt', proof, 'GET', undefined, undefined, signal);
export const sendDocumentRemoval = (base: string, proof: SessionProof, command: Command, signal?: AbortSignal): Promise<DocumentRemovalReceipt> =>
  jsonRequest(base, '/knowledge/documents/commands', 'DocumentRemovalReceipt', proof, 'POST', command, command.command_id, signal);
export const getBuddy = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<BuddySnapshot> =>
  jsonRequest(base, `/conversations/${id(conversation)}/buddy`, 'BuddySnapshot', proof, 'GET', undefined, undefined, signal);
export const getGlobalBuddy = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<BuddySnapshot> =>
  jsonRequest(base, '/buddy', 'BuddySnapshot', proof, 'GET', undefined, undefined, signal);
export const getGlobalBuddyPacks = (base: string, proof: SessionProof, cursor?: string, signal?: AbortSignal): Promise<BuddyPackPage> =>
  jsonRequest(base, `/buddy/packs${query({cursor})}`, 'BuddyPackPage', proof, 'GET', undefined, undefined, signal);
export const getGlobalBuddyPack = (base: string, proof: SessionProof, pack: string, signal?: AbortSignal): Promise<BuddyPack> =>
  jsonRequest(base, `/buddy/packs/${id(pack)}`, 'BuddyPack', proof, 'GET', undefined, undefined, signal);
export const getBuddyPacks = (base: string, proof: SessionProof, conversation: string, cursor?: string, signal?: AbortSignal): Promise<BuddyPackPage> =>
  jsonRequest(base, `/conversations/${id(conversation)}/buddy/packs${query({cursor})}`, 'BuddyPackPage', proof, 'GET', undefined, undefined, signal);
export const getBuddyPack = (base: string, proof: SessionProof, conversation: string, pack: string, signal?: AbortSignal): Promise<BuddyPack> =>
  jsonRequest(base, `/conversations/${id(conversation)}/buddy/packs/${id(pack)}`, 'BuddyPack', proof, 'GET', undefined, undefined, signal);
export const reviewBuddy = (base: string, proof: SessionProof, conversation: string, body: BuddyHatchRequest, signal?: AbortSignal): Promise<BuddyHatchReview> =>
  jsonRequest(base, `/conversations/${id(conversation)}/buddy/review`, 'BuddyHatchReview', proof, 'POST', body, undefined, signal);
export const getBuddyReceipt = (base: string, proof: SessionProof, conversation: string, command: string, signal?: AbortSignal): Promise<BuddyReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/buddy/commands/${id(command)}`, 'BuddyReceipt', proof, 'GET', undefined, undefined, signal);
export const sendBuddy = (base: string, proof: SessionProof, conversation: string, command: Command, signal?: AbortSignal): Promise<BuddyReceipt> =>
  jsonRequest(base, `/conversations/${id(conversation)}/buddy/commands`, 'BuddyReceipt', proof, 'POST', command, command.command_id, signal);
export async function getBuddyMedia(base: string, proof: SessionProof, conversation: string, pack: string, asset: string, revision: string, signal?: AbortSignal): Promise<Blob> {
  const path = `/conversations/${id(conversation)}/buddy/packs/${id(pack)}/media/${id(asset)}${query({revision})}`;
  await pace(proof, path, 'GET', signal);
  const response = await fetch(`${base}/api/v1${path}`, {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  const reader = response.body?.getReader();
  if (!reader) throw new Error('protocol_incompatible');
  const chunks: Uint8Array<ArrayBuffer>[] = [];
  let size = 0;
  try {
    for (;;) {
      const {done, value} = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 67108864) throw new Error('payload_too_large');
      chunks.push(new Uint8Array(value));
    }
  } finally { await reader.cancel(); reader.releaseLock(); }
  return new Blob(chunks, {type: response.headers.get('content-type') ?? 'application/octet-stream'});
}
export async function getGlobalBuddyMedia(base: string, proof: SessionProof, pack: string, asset: string, revision: string, signal?: AbortSignal): Promise<Blob> {
  const path = `/buddy/packs/${id(pack)}/media/${id(asset)}${query({revision})}`;
  await pace(proof, path, 'GET', signal);
  const response = await fetch(`${base}/api/v1${path}`, {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  const reader = response.body?.getReader();
  if (!reader) throw new Error('protocol_incompatible');
  const chunks: Uint8Array<ArrayBuffer>[] = [];
  let size = 0;
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 67108864) throw new Error('response_too_large');
      chunks.push(value);
    }
  } finally { reader.releaseLock(); }
  return new Blob(chunks, {type: response.headers.get('content-type') || 'application/octet-stream'});
}
export const getSubscriptionProbes = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SubscriptionProbeSnapshot> =>
  jsonRequest(base, '/settings/providers/subscriptions/probes', 'SubscriptionProbeSnapshot', proof, 'GET', undefined, undefined, signal);
export const reviewSubscriptionProbe = (base: string, proof: SessionProof, body: SubscriptionProbeRequest, signal?: AbortSignal): Promise<SubscriptionProbeReview> =>
  jsonRequest(base, '/settings/providers/subscriptions/probes/review', 'SubscriptionProbeReview', proof, 'POST', validateWire('SubscriptionProbeRequest',body), undefined, signal);
export const getSubscriptionProbeStatus = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<SubscriptionProbeStatus> =>
  jsonRequest(base, `/settings/providers/subscriptions/probes/${id(command)}/status`, 'SubscriptionProbeStatus', proof, 'GET', undefined, undefined, signal);
export const cancelSubscriptionProbe = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<SubscriptionProbeState> =>
  jsonRequest(base, `/settings/providers/subscriptions/probes/${id(command)}/cancel`, 'SubscriptionProbeState', proof, 'POST', {}, undefined, signal);
export const getSubscriptionProbeReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<SubscriptionProbeReceipt> =>
  jsonRequest(base, `/settings/providers/subscriptions/probes/${id(command)}/receipt`, 'SubscriptionProbeReceipt', proof, 'GET', undefined, undefined, signal);
export const sendSubscriptionProbe = (base: string, proof: SessionProof, command: Command, signal?: AbortSignal): Promise<SubscriptionProbeCommandResult> =>
  jsonRequest(base, '/settings/providers/commands', 'SubscriptionProbeCommandResult', proof, 'POST', command, command.command_id, signal);
export const getSubscriptionOptions = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SubscriptionOptionsSnapshot> =>
  jsonRequest(base, '/settings/providers/subscriptions/options', 'SubscriptionOptionsSnapshot', proof, 'GET', undefined, undefined, signal);
export const reviewSubscriptionOptions = (base: string, proof: SessionProof, body: SubscriptionOptionsRequest, signal?: AbortSignal): Promise<SubscriptionOptionsReview> =>
  jsonRequest(base, '/settings/providers/subscriptions/options/review', 'SubscriptionOptionsReview', proof, 'POST', validateWire('SubscriptionOptionsRequest', body), undefined, signal);
export const getSubscriptionOptionsReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<SubscriptionOptionsReceipt> =>
  jsonRequest(base, `/settings/providers/subscriptions/options/receipts/${id(command)}`, 'SubscriptionOptionsReceipt', proof, 'GET', undefined, undefined, signal);
export const sendSubscriptionOptions = (base: string, proof: SessionProof, command: Command, signal?: AbortSignal): Promise<SubscriptionOptionsResult> =>
  jsonRequest(base, '/settings/providers/commands', 'SubscriptionOptionsResult', proof, 'POST', command, command.command_id, signal);
export const getSubscriptionAccounts = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SubscriptionAccountsSnapshot> =>
  jsonRequest(base, '/settings/providers/subscriptions', 'SubscriptionAccountsSnapshot', proof, 'GET', undefined, undefined, signal);
export const reviewSubscriptionAction = (base: string, proof: SessionProof, body: SubscriptionActionRequest, signal?: AbortSignal): Promise<SubscriptionActionReview> =>
  jsonRequest(base, '/settings/providers/subscriptions/review', 'SubscriptionActionReview', proof, 'POST', validateWire('SubscriptionActionRequest',body), undefined, signal);
export const getSubscriptionFlow = (base: string, proof: SessionProof, flow: string, epoch: string, signal?: AbortSignal): Promise<SubscriptionFlowSnapshot> =>
  jsonRequest(base, `/settings/providers/subscriptions/flows/${id(flow)}` + query({server_epoch:epoch}), 'SubscriptionFlowSnapshot', proof, 'GET', undefined, undefined, signal);
export const getSubscriptionReceipt = (base: string, proof: SessionProof, provider: string, command: string, signal?: AbortSignal): Promise<SubscriptionActionReceipt> =>
  jsonRequest(base, `/settings/providers/subscriptions/${id(provider)}/receipts/${id(command)}`, 'SubscriptionActionReceipt', proof, 'GET', undefined, undefined, signal);
export const sendSubscriptionAction = (base: string, proof: SessionProof, command: Command, signal?: AbortSignal): Promise<SubscriptionActionResult> =>
  jsonRequest(base, '/settings/providers/commands', 'SubscriptionActionResult', proof, 'POST', command, command.command_id, signal);
export const startOpenRouterSignIn = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<OpenRouterSignIn> =>
  jsonRequest(base, '/settings/providers/openrouter/sign-in', 'OpenRouterSignIn', proof, 'POST', {}, undefined, signal);
export const getOpenRouterSignIn = (base: string, proof: SessionProof, flow: string, signal?: AbortSignal): Promise<OpenRouterSignIn> =>
  jsonRequest(base, `/settings/providers/openrouter/sign-in/${id(flow)}`, 'OpenRouterSignIn', proof, 'GET', undefined, undefined, signal);
export const cancelOpenRouterSignIn = (base: string, proof: SessionProof, flow: string, signal?: AbortSignal): Promise<OpenRouterSignIn> =>
  jsonRequest(base, `/settings/providers/openrouter/sign-in/${id(flow)}/cancel`, 'OpenRouterSignIn', proof, 'POST', {}, undefined, signal);
export const startTraceEngineSignIn = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<TraceEngineSignIn> =>
  jsonRequest(base, '/settings/providers/trace-engine/sign-in', 'TraceEngineSignIn', proof, 'POST', {}, undefined, signal);
export const getTraceEngineSignIn = (base: string, proof: SessionProof, flow: string, signal?: AbortSignal): Promise<TraceEngineSignIn> =>
  jsonRequest(base, `/settings/providers/trace-engine/sign-in/${id(flow)}`, 'TraceEngineSignIn', proof, 'GET', undefined, undefined, signal);
export const cancelTraceEngineSignIn = (base: string, proof: SessionProof, flow: string, signal?: AbortSignal): Promise<TraceEngineSignIn> =>
  jsonRequest(base, `/settings/providers/trace-engine/sign-in/${id(flow)}/cancel`, 'TraceEngineSignIn', proof, 'POST', {}, undefined, signal);
export const revokeSubscriptionFlows = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<SubscriptionQuiescence> =>
  jsonRequest(base, '/settings/providers/subscriptions/flows', 'SubscriptionQuiescence', proof, 'DELETE', undefined, undefined, signal, true);
export const getDefaultModel = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<DefaultModelSnapshot> =>
  jsonRequest(base, '/settings/providers/default-model', 'DefaultModelSnapshot', proof, 'GET', undefined, undefined, signal);
export const reviewDefaultModel = (base: string, proof: SessionProof, body: DefaultModelReviewRequest, signal?: AbortSignal): Promise<DefaultModelReview> =>
  jsonRequest(base, '/settings/providers/default-model/review', 'DefaultModelReview', proof, 'POST', validateWire('DefaultModelReviewRequest',body), undefined, signal);
export const getDefaultModelReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<DefaultModelReceipt> =>
  jsonRequest(base, `/settings/providers/default-model/receipts/${id(command)}`, 'DefaultModelReceipt', proof, 'GET', undefined, undefined, signal);
export const getProviderConfiguration = (base: string, proof: SessionProof, search: string, cursor?: string, signal?: AbortSignal): Promise<ProviderConfigurationPage> =>
  jsonRequest(base, '/settings/providers/configuration' + query({query:search,cursor}), 'ProviderConfigurationPage', proof, 'GET', undefined, undefined, signal);
export const reviewProviderConfiguration = (base: string, proof: SessionProof, body: ProviderConfigurationReviewRequest, signal?: AbortSignal): Promise<ProviderConfigurationReview> =>
  jsonRequest(base, '/settings/providers/configuration/review', 'ProviderConfigurationReview', proof, 'POST', body, undefined, signal);
export const getProviderConfigurationReceipt = (base: string, proof: SessionProof, command: string, signal?: AbortSignal): Promise<ProviderConfigurationReceipt> =>
  jsonRequest(base, `/settings/providers/configuration/receipts/${id(command)}`, 'ProviderConfigurationReceipt', proof, 'GET', undefined, undefined, signal);
export const reviewProviderSettings = (base: string, proof: SessionProof, provider: string, body: ProviderSettingsReviewRequest, signal?: AbortSignal): Promise<ProviderSettingsReview> =>
  jsonRequest(base, `/settings/providers/${id(provider)}/credential-review`, 'ProviderSettingsReview', proof, 'POST', body, undefined, signal);
export const getProviderSettingsReceipt = (base: string, proof: SessionProof, provider: string, command: string, signal?: AbortSignal): Promise<ProviderSettingsReceipt> =>
  jsonRequest(base, `/settings/providers/${id(provider)}/receipts/${id(command)}`, 'ProviderSettingsReceipt', proof, 'GET', undefined, undefined, signal);
export const getApproval = (base: string, proof: SessionProof, approval: string, signal?: AbortSignal, whole = false): Promise<ApprovalView> =>
  jsonRequest(base, `/approvals/${id(approval)}?include_summary=true&covers=true${whole ? '&whole=true' : ''}`, 'ApprovalView', proof, 'GET', undefined, undefined, signal);
export const getResource = (base: string, proof: SessionProof, reference: string, signal?: AbortSignal): Promise<ResourceView> =>
  jsonRequest(base, `/resources/${id(reference)}`, 'ResourceView', proof, 'GET', undefined, undefined, signal);
export const subscribe = (base: string, proof: SessionProof, conversation: string, signal?: AbortSignal): Promise<SubscriptionView> =>
  jsonRequest(base, `/conversations/${id(conversation)}/subscriptions`, 'SubscriptionView', proof, 'POST', undefined, undefined, signal);
export type NoticePosition = {after: number; epoch: string};
export const poll = (base: string, proof: SessionProof, subscription_id: string, cursor: string, signal?: AbortSignal, notices?: NoticePosition): Promise<EventPage> =>
  jsonRequest(base, '/events/poll' + query({subscription_id,cursor,notices_after:notices?.after,notices_epoch:notices?.epoch}), 'EventPage', proof, 'GET', undefined, undefined, signal);
export const getNotices = (base: string, proof: SessionProof, notices?: NoticePosition, signal?: AbortSignal): Promise<NoticePage> =>
  jsonRequest(base, '/notices' + query({after:notices?.after,epoch:notices?.epoch}), 'NoticePage', proof, 'GET', undefined, undefined, signal);
/** App-wide live updates (B407), long-polled: the frame once its revision passes `after` (or after 25 s). A first poll asks for the baseline. */
export const pollLive = (base: string, proof: SessionProof, position?: {after: number; epoch: string}, signal?: AbortSignal): Promise<LiveFrame> =>
  jsonRequest(base, '/live/poll' + query({after:position?.after,epoch:position?.epoch,baseline:position ? undefined : 1}), 'LiveFrame', proof, 'GET', undefined, undefined, signal);
export const acknowledge = (base: string, proof: SessionProof, subscription: string, cursor: string, signal?: AbortSignal): Promise<Acknowledged> =>
  jsonRequest(base, `/subscriptions/${id(subscription)}/ack`, 'Acknowledged', proof, 'PUT', {cursor}, undefined, signal);
export const unsubscribe = (base: string, proof: SessionProof, subscription: string, signal?: AbortSignal, keepalive = false): Promise<Unsubscribed> =>
  jsonRequest(base, `/subscriptions/${id(subscription)}`, 'Unsubscribed', proof, 'DELETE', undefined, undefined, signal, keepalive);
export const beginUpload = (base: string, proof: SessionProof, body: UploadRequest, signal?: AbortSignal): Promise<UploadView> => {
  validateWire<UploadRequest>('UploadRequest', body);
  return jsonRequest(base, '/uploads/sessions', 'UploadView', proof, 'POST', body, undefined, signal);
};
export const uploadStatus = (base: string, proof: SessionProof, upload: string, signal?: AbortSignal): Promise<UploadView> =>
  jsonRequest(base, `/uploads/${id(upload)}`, 'UploadView', proof, 'GET', undefined, undefined, signal);
export const cancelUpload = (base: string, proof: SessionProof, upload: string, signal?: AbortSignal): Promise<UploadCancelled> =>
  jsonRequest(base, `/uploads/${id(upload)}`, 'UploadCancelled', proof, 'DELETE', undefined, undefined, signal);
export const completeUpload = (base: string, proof: SessionProof, upload: string, body: UploadCompletion, key: string, signal?: AbortSignal): Promise<AttachmentView> => {
  validateWire<UploadCompletion>('UploadCompletion', body);
  return jsonRequest(base, `/uploads/${id(upload)}/complete`, 'AttachmentView', proof, 'POST', body, key, signal);
};
export async function uploadChunk(base: string, proof: SessionProof, upload: string, offset: number, data: Blob, signal?: AbortSignal): Promise<UploadView> {
  if (data.size > 1048576) throw new Error('payload_too_large');
  const response = await fetch(`${base}/api/v1/uploads/${id(upload)}/chunks` + query({offset}), {
    method: 'PUT', credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), body: data, signal,
  });
  const value = await response.json();
  if (!response.ok) throw validateWire<Problem>('Problem', value);
  return validateWire<UploadView>('UploadView', value);
}
export async function readAttachment(base: string, proof: SessionProof, reference: string, signal?: AbortSignal): Promise<Blob> {
  const path = `/attachments/${id(reference)}`;
  await pace(proof, path, 'GET', signal);
  const response = await fetch(`${base}/api/v1${path}`, {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  const data = await response.blob();
  if (data.size > 209715200) throw new Error('protocol_incompatible');
  return data;
}
export async function readAttachmentThumbnail(base: string, proof: SessionProof, reference: string, signal?: AbortSignal): Promise<Blob> {
  const path = `/attachments/${id(reference)}/thumbnail`;
  await pace(proof, path, 'GET', signal);
  // The browser keeps the picture as the server allows (privately, for a day): a list shown again asks for nothing.
  const response = await fetch(`${base}/api/v1${path}`, {
    credentials: 'same-origin', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  const data = await response.blob();
  if (data.size > 262144) throw new Error('protocol_incompatible');
  return data;
}
/** A picture as a chat shows it: at most 1,600 px, or the file itself where a copy has nothing to give. */
export async function readAttachmentDisplay(base: string, proof: SessionProof, reference: string, signal?: AbortSignal): Promise<Blob> {
  const path = `/attachments/${id(reference)}/display`;
  await pace(proof, path, 'GET', signal);
  const response = await fetch(`${base}/api/v1${path}`, {
    credentials: 'same-origin', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  const data = await response.blob();
  if (data.size > 209715200) throw new Error('protocol_incompatible');
  return data;
}
export const getAttachmentMetadata = (base: string, proof: SessionProof, reference: string, signal?: AbortSignal): Promise<AttachmentView> =>
  jsonRequest(base, `/attachments/${id(reference)}/metadata`, 'AttachmentView', proof, 'GET', undefined, undefined, signal);
/** An attachment's own address: a PDF's for a frame (Safari blanks a blob: frame under the page's policy), a video's or
 *  sound's for a player, which reads only the parts it plays. `webm`: the video's WebM copy (G1). */
export const createAttachmentFrame = (base: string, proof: SessionProof, reference: string, signal?: AbortSignal, webm = false): Promise<AttachmentFrame> =>
  jsonRequest(base, `/attachments/${id(reference)}/frame${webm ? '?as=webm' : ''}`, 'AttachmentFrame', proof, 'POST', {}, undefined, signal);
export const saveAttachmentExport = (base: string, proof: SessionProof, reference: string, signal?: AbortSignal): Promise<ExportSaved> =>
  jsonRequest(base, `/attachments/${id(reference)}/save`, 'ExportSaved', proof, 'POST', {}, undefined, signal);
/** One file to save (5.3.3): its reference goes to the Save dialog, a download, or Exports while reconnecting. */
export const createSaveOffer = (base: string, proof: SessionProof, body: SaveOfferRequest, signal?: AbortSignal): Promise<SaveOffer> =>
  jsonRequest(base, '/saves', 'SaveOffer', proof, 'POST', validateWire('SaveOfferRequest', body), undefined, signal);
export const revealExport = (base: string, proof: SessionProof, body: ExportRevealRequest, signal?: AbortSignal): Promise<ArtifactExportRevealResult> =>
  jsonRequest(base, `/exports/reveal`, 'ArtifactExportRevealResult', proof, 'POST', body, undefined, signal);
export const readNativeTerminal = (base: string, proof: SessionProof, terminal: string, cursor = 0, maxBytes = 65536, signal?: AbortSignal): Promise<NativeTerminalOutput> =>
  jsonRequest(base, `/native/terminals/${id(terminal)}` + query({cursor,max_bytes:maxBytes}), 'NativeTerminalOutput', proof, 'GET', undefined, undefined, signal);
export const writeNativeTerminal = (base: string, proof: SessionProof, terminal: string, body: NativeTerminalInput, signal?: AbortSignal): Promise<NativeTerminalChanged> =>
  jsonRequest(base, `/native/terminals/${id(terminal)}/input`, 'NativeTerminalChanged', proof, 'POST', body, undefined, signal);
export const resizeNativeTerminal = (base: string, proof: SessionProof, terminal: string, body: NativeTerminalResize, signal?: AbortSignal): Promise<NativeTerminalChanged> =>
  jsonRequest(base, `/native/terminals/${id(terminal)}/resize`, 'NativeTerminalChanged', proof, 'POST', body, undefined, signal);
export const disconnectNativeTerminal = (base: string, proof: SessionProof, terminal: string, signal?: AbortSignal): Promise<NativeTerminalClosed> =>
  jsonRequest(base, `/native/terminals/${id(terminal)}`, 'NativeTerminalClosed', proof, 'DELETE', undefined, undefined, signal);
export const getArtifactExport = (base: string, proof: SessionProof, conversation: string, binding: string, exportId: string, signal?: AbortSignal): Promise<ArtifactExport> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/exports/${id(exportId)}`, 'ArtifactExport', proof, 'GET', undefined, undefined, signal);
export const suggestArtifactBrand = (base: string, proof: SessionProof, conversation: string, binding: string, body: ArtifactBrandSuggestionRequest, signal?: AbortSignal): Promise<ArtifactBrandSuggestion> =>
  jsonRequest(base, `/conversations/${id(conversation)}/artifacts/${id(binding)}/brand-suggestion`, 'ArtifactBrandSuggestion', proof, 'POST', body, undefined, signal);
export async function* observeEvents(base: string, proof: SessionProof, subscription_id: string,
  cursor: string, signal?: AbortSignal, notices?: NoticePosition, live = false): AsyncGenerator<EventRecord | StreamReset | {notice: NoticeFrame} | {live: LiveFrame}> {
  signal?.throwIfAborted();
  const response = await fetch(`${base}/api/v1/events` + query({subscription_id,cursor,notices_after:notices?.after,notices_epoch:notices?.epoch,live:live ? 1 : undefined}), {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  if (!response.body) throw new Error('protocol_incompatible');
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', {fatal: true});
  let buffer = '';
  try {
    while (true) {
      const part = await reader.read();
      buffer += decoder.decode(part.value, {stream: !part.done});
      let cut: number;
      while ((cut = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0,cut); buffer = buffer.slice(cut+2);
        if (new TextEncoder().encode(frame).length > 69632) throw new Error('protocol_incompatible');
        const fields = Object.fromEntries(frame.split('\n').filter(l => l && !l.startsWith(':')).map(l => {
          const at = l.indexOf(':'); return [l.slice(0,at),l.slice(at+1).trimStart()];
        }));
        if (!fields.event) continue;
        if (fields.event === 'snapshot_required') {
          yield validateWire<StreamReset>('StreamReset', JSON.parse(fields.data)); return;
        }
        if (fields.event === 'notice') {
          yield {notice: validateWire<NoticeFrame>('NoticeFrame', JSON.parse(fields.data))}; continue;
        }
        if (fields.event === 'live') {
          yield {live: validateWire<LiveFrame>('LiveFrame', JSON.parse(fields.data))}; continue;
        }
        if (fields.event !== 'domain') throw new Error('protocol_incompatible');
        const event = JSON.parse(fields.data);
        if (!isEvent(event) || !fields.id) throw new Error('protocol_incompatible');
        yield {event, cursor: fields.id};
      }
      if (new TextEncoder().encode(buffer).length > 69632) throw new Error('protocol_incompatible');
      if (part.done) return;
    }
  } finally {
    // Cancellation is cleanup; a failed transport must not mask the read or
    // protocol error, prevent lock release, or reject a consumer's return.
    try { await reader.cancel(); } catch { /* The stream is already retired. */ }
    finally { reader.releaseLock(); }
  }
}
/** App-wide live updates (B407): which background state changed, as topic revisions only. */
export async function* observeLive(base: string, proof: SessionProof, signal?: AbortSignal): AsyncGenerator<LiveFrame> {
  signal?.throwIfAborted();
  const response = await fetch(`${base}/api/v1/live?baseline=1`, {
    credentials: 'same-origin', cache: 'no-store', headers: proofHeaders(proof), signal,
  });
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  if (!response.body) throw new Error('protocol_incompatible');
  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8', {fatal: true});
  let buffer = '';
  try {
    while (true) {
      const part = await reader.read();
      buffer += decoder.decode(part.value, {stream: !part.done});
      let cut: number;
      while ((cut = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0,cut); buffer = buffer.slice(cut+2);
        if (frame.length > 4096) throw new Error('protocol_incompatible');
        const fields = Object.fromEntries(frame.split('\n').filter(l => l && !l.startsWith(':')).map(l => {
          const at = l.indexOf(':'); return [l.slice(0,at),l.slice(at+1).trimStart()];
        }));
        if (fields.event === 'live') yield validateWire<LiveFrame>('LiveFrame', JSON.parse(fields.data));
        else if (fields.event) throw new Error('protocol_incompatible');
      }
      if (buffer.length > 4096) throw new Error('protocol_incompatible');
      if (part.done) return;
    }
  } finally {
    try { await reader.cancel(); } catch { /* The stream is already retired. */ }
    finally { reader.releaseLock(); }
  }
}
export async function sendConversationCommand(baseUrl: string, conversationId: string | null,
  command: Command, proof: SessionProof, idempotencyKey: string, signal?: AbortSignal): Promise<CommandReceipt> {
  if (!isCommand(command)) throw new Error('invalid_command');
  const suffix = command.type === 'approval.resolve' ? `/approvals/${id(conversationId || '')}/commands`
    : command.type.startsWith('provider.') ? '/settings/providers/commands'
    : command.type.startsWith('mcp.') ? '/settings/mcp/commands'
    : command.type.startsWith('task.') ? '/tasks/commands'
    : conversationId === null && (command.type === 'resource.setup' || command.type === 'resource.continue' || command.type === 'resource.forget') ? '/resources/commands'
    : conversationId === null ? '/conversations/commands'
    : `/conversations/${encodeURIComponent(conversationId)}/commands`;
  return jsonRequest(baseUrl, suffix, 'CommandReceipt', proof, 'POST', command, idempotencyKey, signal);
}
export const dictationCapability = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<DictationCapability> =>
  jsonRequest(base, '/voice/dictation/capability', 'DictationCapability', proof, 'GET', undefined, undefined, signal);
export const startDictation = (base: string, proof: SessionProof, conversation: string, request_id: string, signal?: AbortSignal): Promise<DictationSnapshot> =>
  jsonRequest(base, `/conversations/${id(conversation)}/voice/dictation`, 'DictationSnapshot', proof, 'POST', validateWire<DictationStart>('DictationStart', {request_id}), undefined, signal);
export async function getDictation(base: string, proof: SessionProof, handle: DictationHandle, signal?: AbortSignal): Promise<DictationSnapshot> {
  validateWire<DictationHandle>('DictationHandle', handle);
  const response = await fetch(`${base}/api/v1/conversations/${id(handle.conversation_id)}/voice/dictation/${id(handle.lease_id)}`, {
    credentials: 'same-origin', cache: 'no-store', signal,
    headers: {...proofHeaders(proof), 'X-Voice-Session-Id': String(handle.voice_session_id), 'X-Server-Epoch': handle.server_epoch},
  });
  const value = await response.json();
  if (!response.ok) throw validateWire<Problem>('Problem', value);
  return validateWire<DictationSnapshot>('DictationSnapshot', value);
}
export const stopDictation = (base: string, proof: SessionProof, handle: DictationHandle, signal?: AbortSignal): Promise<DictationSnapshot> => {
  validateWire<DictationHandle>('DictationHandle', handle);
  return jsonRequest(base, `/conversations/${id(handle.conversation_id)}/voice/dictation/${id(handle.lease_id)}/stop`, 'DictationSnapshot', proof, 'POST',
    {voice_session_id: handle.voice_session_id, server_epoch: handle.server_epoch}, undefined, signal);
};
export async function transcribeDictation(base: string, proof: SessionProof, handle: DictationHandle, utterance: string, audio: Blob, signal?: AbortSignal): Promise<DictationResult> {
  validateWire<DictationHandle>('DictationHandle', handle);
  validateWire<DictationStart>('DictationStart', {request_id: utterance});
  if (!audio.size || audio.size > 8388608) throw new Error(audio.size ? 'payload_too_large' : 'empty_audio');
  const response = await fetch(`${base}/api/v1/conversations/${id(handle.conversation_id)}/voice/dictation/${id(handle.lease_id)}/transcribe`, {
    method: 'POST', credentials: 'same-origin', cache: 'no-store', signal, body: audio,
    headers: {...proofHeaders(proof), 'Content-Type': audio.type,
      'X-Voice-Session-Id': String(handle.voice_session_id), 'X-Server-Epoch': handle.server_epoch,
      'X-Dictation-Utterance': utterance},
  });
  const value = await response.json();
  if (!response.ok) throw validateWire<Problem>('Problem', value);
  return validateWire<DictationResult>('DictationResult', value);
}
export const wakeTicket = (base: string, proof: SessionProof, signal?: AbortSignal): Promise<VoiceTicket> =>
  jsonRequest(base, '/voice/wake', 'VoiceTicket', proof, 'POST', {}, undefined, signal);
export const startTalk = (base: string, proof: SessionProof, conversation: string, body: TalkStart, signal?: AbortSignal): Promise<TalkStarted> =>
  jsonRequest(base, `/conversations/${id(conversation)}/voice/talk`, 'TalkStarted', proof, 'POST', validateWire('TalkStart', body), undefined, signal);
export const stopTalk = (base: string, proof: SessionProof, handle: DictationHandle, signal?: AbortSignal): Promise<TalkSnapshot> => {
  validateWire('DictationHandle', handle);
  return jsonRequest(base, `/conversations/${id(handle.conversation_id)}/voice/talk/${id(handle.lease_id)}/stop`, 'TalkSnapshot', proof, 'POST',
    {voice_session_id: handle.voice_session_id, server_epoch: handle.server_epoch}, undefined, signal);
};
export const talkTicket = (base: string, proof: SessionProof, handle: DictationHandle, signal?: AbortSignal, mode: 'talk' | 'realtime' = 'talk'): Promise<VoiceTicket> => {
  validateWire('DictationHandle', handle);
  if (mode !== 'talk' && mode !== 'realtime') throw new Error('invalid_command');
  return jsonRequest(base, `/conversations/${id(handle.conversation_id)}/voice/${mode}/${id(handle.lease_id)}/ticket`, 'VoiceTicket', proof, 'POST',
    {voice_session_id: handle.voice_session_id, server_epoch: handle.server_epoch}, undefined, signal);
};
export const startRealtime = (base: string, proof: SessionProof, conversation: string, body: TalkStart, signal?: AbortSignal): Promise<RealtimeStart> =>
  jsonRequest(base, `/conversations/${id(conversation)}/voice/realtime`, 'RealtimeStart', proof, 'POST', validateWire('TalkStart', body), undefined, signal);
export function stopRealtime(base: string, proof: SessionProof, handle: DictationHandle, signal?: AbortSignal): Promise<RealtimeSnapshot> {
  validateWire('DictationHandle', handle);
  return jsonRequest(base, `/conversations/${id(handle.conversation_id)}/voice/realtime/${id(handle.lease_id)}/stop`,
    'RealtimeSnapshot', proof, 'POST',
    {voice_session_id: handle.voice_session_id, server_epoch: handle.server_epoch}, undefined, signal);
}
export async function realtimeExchange(base: string, proof: SessionProof, handle: DictationHandle, sdp: string, signal?: AbortSignal): Promise<string> {
  validateWire('DictationHandle', handle);
  const bytes = new TextEncoder().encode(sdp);
  if (!bytes.byteLength || bytes.byteLength > 1048576) throw new Error('invalid_realtime_exchange');
  const response = await fetch(`${base}/api/v1/conversations/${id(handle.conversation_id)}/voice/realtime/${id(handle.lease_id)}/exchange`, {
    method:'POST', credentials:'same-origin', redirect:'error', cache:'no-store', signal, body:bytes,
    headers:{...proofHeaders(proof), 'Content-Type':'application/sdp', 'X-Voice-Session-Id':String(handle.voice_session_id), 'X-Server-Epoch':handle.server_epoch}});
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  if (response.headers.get('Content-Type')?.split(';')[0] !== 'application/sdp') throw new Error('protocol_incompatible');
  const reader = response.body?.getReader();
  if (!reader) throw new Error('realtime_connection_failed');
  let size = 0, text = '';
  const decoder = new TextDecoder('utf-8', {fatal:true});
  try {
    while (true) {
      const next = await reader.read();
      if (next.done) break;
      size += next.value.byteLength;
      if (size > 1048576) throw new Error('payload_too_large');
      text += decoder.decode(next.value, {stream:true});
    }
    if (!size) throw new Error('realtime_connection_failed');
    return text + decoder.decode();
  } finally { await reader.cancel(); reader.releaseLock(); }
}
export async function speechTest(base: string, proof: SessionProof, signal?: AbortSignal): Promise<Blob> {
  const response = await fetch(`${base}/api/v1/settings/voice/speech-test`, {
    method:'POST', credentials:'same-origin', cache:'no-store', signal, headers:proofHeaders(proof)});
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  return speechAudio(response);
}
export type ReadAloudSpeech = { audio: Blob; part: number; parts: number };
export async function readAloud(base: string, proof: SessionProof, conversation_id: string, message_id: string, part: number, signal?: AbortSignal): Promise<ReadAloudSpeech> {
  const body = validateWire('ReadAloudRequest', {part});
  const response = await fetch(`${base}/api/v1/conversations/${id(conversation_id)}/read-aloud/${id(message_id)}`, {
    method:'POST', credentials:'same-origin', cache:'no-store', signal, body:JSON.stringify(body), headers:{...proofHeaders(proof),'Content-Type':'application/json'}});
  if (!response.ok) throw validateWire<Problem>('Problem', await response.json());
  const parts = Number(response.headers.get('X-Read-Aloud-Parts'));
  if (Number(response.headers.get('X-Read-Aloud-Part')) !== part || !Number.isInteger(parts) || parts <= part) throw new Error('protocol_incompatible');
  return {audio: await speechAudio(response), part, parts};
}
async function speechAudio(response: Response): Promise<Blob> {
  if (response.headers.get('Content-Type')?.split(';')[0] !== 'audio/wav') throw new Error('protocol_incompatible');
  const reader = response.body?.getReader();
  if (!reader) throw new Error('voice_output_unavailable');
  const chunks: Uint8Array<ArrayBuffer>[] = [];
  let size = 0;
  try {
    while (true) {
      const next = await reader.read();
      if (next.done) break;
      size += next.value.byteLength;
      if (size > 8388608) throw new Error('payload_too_large');
      chunks.push(new Uint8Array(next.value));
    }
    if (!size) throw new Error('voice_output_unavailable');
    return new Blob(chunks, {type:'audio/wav'});
  } finally { await reader.cancel(); reader.releaseLock(); }
}
export async function sendApprovalCommand(base: string, approval: string, command: Command,
  proof: SessionProof, key: string, signal?: AbortSignal): Promise<CommandReceipt> {
  if (!isCommand(command) || command.type !== 'approval.resolve') throw new Error('invalid_command');
  return jsonRequest(base, `/approvals/${id(approval)}/commands`, 'CommandReceipt', proof, 'POST', command, key, signal);
}
'''.strip().replace("__VIEW_READS__", paths_pattern(VIEW_READS))
          .replace("__VIEW_POSTS__", paths_pattern(VIEW_POSTS))
          .replace("__QUERY_POSTS__", paths_pattern(QUERY_POSTS)))
    return "\n".join(lines) + "\n"


def outputs() -> dict[Path, str]:
    """Return all generated artifacts for check mode and deterministic tests."""
    bundle = schema_bundle()
    destination = ROOT / "contracts/client-platform/v1"
    result = {destination / "schema" / f"{name}.schema.json": json.dumps(value, indent=2, sort_keys=True) + "\n"
              for name, value in bundle.items()}
    result[destination / "typescript/client.ts"] = typescript(bundle)
    paths = {}
    for method, suffix, request, response in OPERATIONS:
        parameters = [{"name": name, "in": "path", "required": True,
                       "schema": {"type": "string", "minLength": 1, "maxLength": 256}}
                      for name in re.findall(r"\{([^}]+)\}", suffix)]
        if suffix not in {
            "/handshake",
            "/native/bootstrap",
            "/native/attest",
            "/native/authorize",
            "/native/revoke",
            "/settings/mcp/auth/callback",
            "/accounts/{account}/auth/callback",
            "/settings/providers/openrouter/sign-in/callback",
            "/native/selections/complete",
            "/native/terminal/open",
            "/native/attachments/{reference}",
            "/attachment-frames/{token}",
        }:
            parameters += [{"name": name, "in": "header", "required": True,
                            "schema": {"type": "string", "maxLength": 256}}
                           for name in ("X-Client-Session", "X-CSRF-Token")]
        query_parameters = []
        if suffix == "/conversations" or suffix.endswith("/transcript"):
            query_parameters = [("limit", False, {"type": "integer", "minimum": 1,
                                 "maximum": 100 if suffix.endswith("/transcript") else 200}),
                                ("cursor", False, {"type": "string", "maxLength": 2048})]
        elif suffix == "/settings/providers/subscriptions/flows/{flow_id}":
            query_parameters = [("server_epoch", True, {"type": "string", "format": "uuid"})]
        elif suffix == "/integrations/items":
            query_parameters = [(name, False, {"type": "string", "maxLength": 2048 if name == "cursor" else 256})
                for name in ("query", "kind", "scope", "cursor")]
            query_parameters.append(("limit", False, {"type": "integer", "minimum": 1, "maximum": 50}))
        elif suffix == "/integrations/detail":
            query_parameters = [("item_id", True, {"type": "string", "minLength": 1, "maxLength": 512}),
                                ("revision", False, {"type": "string", "maxLength": 64})]
        elif suffix in {"/settings/mcp/auth/callback", "/accounts/{account}/auth/callback"}:
            query_parameters = [(name, False, {"type": "string", "maxLength": 4096}) for name in ("state", "code", "error")]
        elif suffix == "/settings/providers/openrouter/sign-in/callback":
            query_parameters = [(name, False, {"type": "string", "maxLength": 4096}) for name in ("state", "code")]
        elif suffix == "/settings/mcp/configuration":
            query_parameters = [("query", False, {"type": "string", "maxLength": 128}),
                                ("limit", False, {"type": "integer", "minimum": 1, "maximum": 50}),
                                ("cursor", False, {"type": "string", "maxLength": 2048})]
        elif suffix in {"/tasks", "/settings/models", "/settings/tools"}:
            query_parameters = [("query", False, {"type": "string", "maxLength": 256}),
                                ("limit", False, {"type": "integer", "minimum": 1, "maximum": 100}),
                                ("cursor", False, {"type": "string", "maxLength": 1024 if suffix == "/tasks" else 2048})]
            query_parameters.append(("enabled", False, {"type": "boolean"}) if suffix == "/tasks"
                                    else ("source", False, {"type": "string", "enum": ["core", "mcp", "plugin", "custom"]})
                                    if suffix == "/settings/tools"
                                    else ("provider_id", False, {"type": "string", "maxLength": 160}))
        elif suffix in {"/knowledge/entities", "/knowledge/documents"}:
            query_parameters = [("query", False, {"type": "string", "maxLength": 256}),
                                ("limit", False, {"type": "integer", "minimum": 1, "maximum": 100}),
                                ("cursor", False, {"type": "string", "maxLength": 1024}),
                                ("entity_type" if suffix.endswith("/entities") else "status", False,
                                 {"type": "string", "minLength": 1, "maxLength": 64})]
            if suffix.endswith("/entities"):
                query_parameters += [
                    ("status", False, {"type": "string", "enum": ["active", "needs_review", "superseded", "archived"]}),
                    ("source", False, {"type": "string", "enum": ["manual", "extraction", "document", "wiki", "import", "other"]}),
                    ("tier", False, {"type": "string", "enum": ["core", "semantic", "episodic", "resource"]}),
                    ("project", False, {"type": "string", "maxLength": 64}),
                ]
        elif suffix == "/knowledge/review/overview":
            query_parameters = [("import_batch", False, {"type": "string", "pattern": "^[0-9a-f]{32}$"})]
        elif suffix == "/knowledge/graph":
            query_parameters = [("limit", False, {"type": "integer", "minimum": 1, "maximum": 5000}),
                                ("project", False, {"type": "string", "maxLength": 64})]
        elif suffix == "/monitor/logs":
            query_parameters = [("limit", False, {"type": "integer", "minimum": 1, "maximum": 200})]
        elif suffix.endswith("/linked-chats"):
            query_parameters = [("ids", True, {"type": "string", "minLength": 1, "maxLength": 2579})]
        elif suffix == "/guides/page":
            query_parameters = [("route", True, {"type": "string", "minLength": 1, "maxLength": 256})]
        elif "/content/" in suffix:
            query_parameters = [("limit_bytes", False, {"type": "integer", "minimum": 1, "maximum": 65536}),
                                ("cursor", False, {"type": "string", "maxLength": 2048})]
        elif suffix in {"/events", "/events/poll"}:
            query_parameters = [(name, True, {"type": "string", "maxLength": 2048})
                                for name in ("subscription_id", "cursor")]
            query_parameters += [("notices_after", False, {"type": "integer", "minimum": 0}),
                                 ("notices_epoch", False, {"type": "string", "maxLength": 128})]
        elif suffix in {"/notices", "/live/poll"}:
            query_parameters = [("after", False, {"type": "integer", "minimum": 0}),
                                ("epoch", False, {"type": "string", "maxLength": 128})]
            if suffix == "/live/poll":
                query_parameters.append(("baseline", False, {"type": "boolean"}))
        elif suffix == "/live":
            query_parameters = [("baseline", False, {"type": "boolean"})]
        elif suffix == "/presence/live":
            query_parameters = [("surface", False, {"type": "string", "enum": ["stage", "pill"]})]
        elif suffix.endswith("/chunks"):
            query_parameters = [("offset", True, {"type": "integer", "minimum": 0, "maximum": 26214400})]
        elif suffix == "/uploads":
            query_parameters = [(name, True, {"type": "string", "maxLength": 240})
                                for name in ("conversation_id", "name")]
            parameters.append({"name": "X-Command-Id", "in": "header", "required": True,
                               "schema": {"type": "string", "format": "uuid"}})
        if suffix in {"/settings/mcp/configuration", "/settings/mcp/policy"}:
            query_parameters += [(name, False, {"type": "string", "maxLength": 256}) for name in ("plugin_id", "server_key")]
        parameters += [{"name": name, "in": "query", "required": required, "schema": schema}
                       for name, required, schema in query_parameters]
        if "/voice/" in suffix and "{lease_id}" in suffix and (method == "get" or suffix.endswith(("/transcribe", "/exchange"))):
            parameters += [{"name": "X-Voice-Session-Id", "in": "header", "required": True,
                            "schema": {"type": "integer", "minimum": 1, "maximum": 9007199254740991}},
                           {"name": "X-Server-Epoch", "in": "header", "required": True,
                            "schema": {"type": "string", "minLength": 1, "maxLength": 128}}]
            if suffix.endswith("/transcribe"):
                parameters.append({"name": "X-Dictation-Utterance", "in": "header", "required": True,
                                   "schema": {"type": "string", "format": "uuid"}})
        if request in {"Command", "DreamRunCommand", "UploadCompletion", "ComputerUseCommand", "PlanStartRequest"} or suffix == "/uploads":
            parameters.append({"name": "Idempotency-Key", "in": "header", "required": True,
                               "schema": {"type": "string", "format": "uuid"}})
        response_schema = ({"type": "string", "format": "binary", "maxLength":
                            209715200 if suffix.endswith("/attachments/{reference}") else
                            65536 if suffix.endswith("/webhook-configuration") else
                            8388608 if suffix.endswith(SPEECH_OUTPUTS) else
                            1048576 if suffix.endswith("/voice/realtime/{lease_id}/exchange") else 26214400} if response == "bytes"
                           else {"$ref": f"./{response}.schema.json"})
        mime = "text/event-stream" if suffix in {"/events", "/live", "/presence/live", "/conversations/{conversation_id}/browser/live"} else "application/sdp" if suffix.endswith("/voice/realtime/{lease_id}/exchange") else "audio/wav" if suffix.endswith(SPEECH_OUTPUTS) else "application/octet-stream" if response == "bytes" else "application/json"
        operation = {"parameters": parameters, "responses": {
            "200": {"description": "Authenticated result", "content": {mime: {"schema": response_schema}}},
            "default": {"description": "Safe problem", "content": {"application/problem+json": {
                "schema": {"$ref": "./Problem.schema.json"}}}}}}
        if response == "CommandReceipt":
            operation["responses"]["202"] = {"description": "Durable acceptance", "content": {
                "application/json": {"schema": response_schema}}}
        if request:
            request_schema = ({"type": "string", "format": "binary",
                               "maxLength": 1048576}
                              if request == "bytes" else {"$ref": f"./{request}.schema.json"})
            operation["requestBody"] = {"required": True, "content": {
                "application/sdp" if suffix.endswith("/voice/realtime/{lease_id}/exchange") else "application/octet-stream" if request == "bytes" else "application/json": {"schema": request_schema}}}
        if suffix == "/conversations/{conversation_id}/browser/live":
            operation["description"] = ("SSE state data validates BrowserPaneState; frame data validates BrowserFrame "
                                        "(the latest JPEG only; frames are dropped, never queued).")
        if suffix == "/presence/live":
            operation["description"] = ("This computer's desktop app only. SSE presence data validates PresenceEvent: "
                                        "the scene since the latest state first, then each event in order; an "
                                        "intent comes before the input it announces.")
        if suffix == "/events":
            operation["description"] = "SSE domain data validates Event; snapshot_required data validates StreamReset; notice data validates NoticeFrame. IDs are signed cursors; notice frames carry none."
        if suffix == "/live":
            operation["description"] = ("SSE live data validates LiveFrame: topic names and revisions only, never content. "
                                        "The first frame is sent at once; later frames when a revision moves on (bursts coalesce). "
                                        "With `baseline`, the first frame also carries the revisions as the window signed in.")
        if suffix == "/live/poll":
            operation["description"] = ("Long poll: answers with the LiveFrame once its revision passes `after` (at once for "
                                        "another epoch), or after 25 seconds. With `baseline`, it also carries the "
                                        "revisions as the window signed in.")
        if suffix == "/documents/uploads/commands":
            operation["requestBody"] = {"required": True, "content": {
                "application/vnd.row-bot.document-upload-v1": {"schema": {"type": "string", "format": "binary",
                    "maxLength": 4 + 16384 + 50 * 256 * 1024**2}}}}
            operation["description"] = "Four-byte big-endian JSON byte count (1..16384), closed Command JSON, then ordered file bytes of exactly the reviewed sizes. Up to50 files,256MiB each;1MiB receive/read chunks,300s whole receive and30s per receive. Authentication and review precede staging; files remain paused. Original command replay reads no file bodies."
        if "/voice/" in suffix and suffix.endswith("/transcribe"):
            operation["requestBody"] = {"required": True, "content": {
                mime: {"schema": {"type": "string", "format": "binary", "minLength": 1, "maxLength": 8388608}}
                for mime in ("audio/webm", "audio/ogg", "audio/wav", "audio/x-wav", "audio/mp4", "audio/mpeg")}}
            operation["description"] = "One admitted utterance per lease; receive deadline at most30 seconds and remaining lease lifetime. No audio is persisted. Stop retains admission until actual worker quiescence."
        paths.setdefault("/api/v1" + suffix, {})[method] = operation
    openapi = {"openapi": "3.1.0", "info": {"title": "Row-Bot client protocol", "version": "1.0"},
               "paths": paths,
               "x-websockets": [{"path": "/api/v1" + path, "summary": summary} for path, summary in WEBSOCKETS]}
    result[destination / "schema/openapi.json"] = json.dumps(openapi, indent=2, sort_keys=True) + "\n"
    from row_bot.api.v1.routes import public_problem_codes

    # Every code a Problem can carry, with its default HTTP status. The client
    # error catalog test enumerates this list, so a new server code without a
    # sentence and a fix fails the client check.
    result[destination / "error-codes.json"] = json.dumps(
        {"codes": public_problem_codes()}, indent=2, sort_keys=True) + "\n"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    changed = []
    for path, content in outputs().items():
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                changed.append(path.relative_to(ROOT).as_posix())
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Preserve clean checkout line endings and timestamps on unchanged files.
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                path.write_text(content, encoding="utf-8", newline="\n")
    if changed:
        print("Generated contract mismatch: " + ", ".join(changed))
        return 1
    print("Client platform contracts " + ("verified" if args.check else "generated"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
