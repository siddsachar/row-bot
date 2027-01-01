import type * as Wire from '../../../contracts/client-platform/v1/typescript/client';
import { validateWire } from '../../../contracts/client-platform/v1/typescript/client';

export function isCommandReceipt(value: unknown): value is Wire.CommandReceipt {
  try {
    validateWire('CommandReceipt', value);
    return true;
  } catch {
    return false;
  }
}

export type * from '../../../contracts/client-platform/v1/typescript/client';
/** Row-Bot Voice's socket, opened only by the transport. */
export type VoiceSocket = WebSocket;

/**
 * What a live picture is for: a pane gives its page area in CSS pixels and
 * the screen's pixel ratio (the page lays out at that size); a thumbnail
 * gives only the width it shows at.
 */
export type BrowserLiveSize = {
  width: number;
  height?: number;
  scale?: number;
};

/** The one thing a person can do about an error (see `api/errors.ts`). */
export type ErrorAction =
  | { kind: 'retry' }
  | { kind: 'reconnect' }
  | { kind: 'choose_model' }
  | { kind: 'send_now' }
  | { kind: 'open_setting'; href: string; label: string };
export type ClientError = {
  code: string;
  message: string;
  recovery: 'authenticate' | 'update' | 'retry' | 'review' | 'none';
  /** Absent when the sentence already says what to change. */
  action?: ErrorAction;
};
/** One part of a saved reply, spoken by Read aloud, and how many parts it has. */
export type ReadAloudSpeech = Wire.ReadAloudSpeech;
export type DownloadsLocationView = Wire.DownloadsLocationView;
export type DownloadsMovePlan = Wire.DownloadsMovePlan;
export type StorageView = Wire.StorageView;
/** A project (5.6): related chats with shared instructions and settings. */
export type ProjectView = Wire.ProjectView;
export type ProjectDocument = Wire.ProjectDocument;
export type ProjectDocumentList = Wire.ProjectDocumentList;
export type ConversationDocuments = Wire.ConversationDocuments;
export type StorageAreaView = Wire.StorageAreaView;
export type StorageRestoredDamage = Wire.StorageRestoredDamage;
export type StorageFreeUp = Wire.StorageFreeUp;
/** What the outputs list shows (W3): one chat's or every chat's, made, uploads or working files. */
export type OutputFilter = {
  conversation_id?: string;
  show?: 'made' | 'uploads' | 'working';
  query?: string;
  kind?: Wire.OutputView['kind'];
  /** The page after one read before (its `next`). */
  before?: string;
};
export type DictationScope = Readonly<{
  conversationId: string;
  clientSessionId: string;
  serverEpoch: string;
  selectionKey: string;
}>;
export type ClientStatus =
  | 'loading'
  | 'ready'
  | 'disconnected'
  | 'reconnecting'
  | 'incompatible'
  | 'unauthorized'
  | 'fatal';
/** Client presentation metadata only; this is not an accepted v1 wire event. */
export type PanelDescriptor = {
  panel_kind: string;
  title: string;
  resource_ref?: string;
  resource_kind?: Wire.ResourceBinding['kind'];
  resource_revision?: string;
  subresource_key?: string;
  required_capabilities?: string[];
};
export type ClientPanelSuggestion = {
  type: 'panel.suggested';
  conversation_id: string;
  conversation_revision: string;
  descriptor: PanelDescriptor;
};
/** A server conversation listing (`GET /conversations?group=`). */
export type ConversationListGroup =
  'all' | 'pinned' | 'artifact' | 'workspace' | 'chat' | 'workflow';
/**
 * The sidebar's type filter reads its type's own server listing and cursor
 * (B239), beside the unfiltered list the rest of the app shares.
 */
export type TypedConversationList = {
  group: Exclude<ConversationListGroup, 'all' | 'pinned'>;
  rows: Wire.ConversationView[];
  hasMore: boolean;
  loading: boolean;
  error: ClientError | null;
};
export type ClientState = {
  status: ClientStatus;
  error: ClientError | null;
  connection: 'none' | 'sse' | 'poll';
  handshake: Omit<Wire.HandshakeView, 'csrf_token'> | null;
  /** The handshake before the line went down; none once Row-Bot refused this page (`behind-page.ts`). */
  lastHandshake?: Omit<Wire.HandshakeView, 'csrf_token'> | null;
  conversations: Wire.ConversationView[];
  typedConversations: TypedConversationList | null;
  hasMoreConversations: boolean;
  loadingConversations: boolean;
  conversationListError: ClientError | null;
  selectedConversationId: string | null;
  /** The open conversation the server reported deleted (here or in another window), until another opens. */
  deletedConversationId?: string | null;
  conversation: Wire.ConversationView | null;
  projection: Wire.Snapshot | null;
  workspace: Wire.ConversationWorkspace | null;
  activity: Wire.EventRecord[];
  history: Wire.TranscriptPage | null;
  historyFocus: string | null;
  /** Older rows loaded above the live window by scrolling up (newest last). */
  earlier: Wire.TranscriptRow[];
  /** Whether history exists before the first loaded row. */
  earlierAvailable: boolean;
  loadingEarlier: boolean;
  search: Wire.SearchPage | null;
  searching: boolean;
  draftStatus: 'saved' | 'saving' | 'conflict' | 'failed';
  hasMoreTranscript: boolean;
  loadingConversation: boolean;
  suggestions: ClientPanelSuggestion[];
  revision: number;
};

export function isPanelDescriptor(value: unknown): value is PanelDescriptor {
  if (!value || typeof value !== 'object') return false;
  const row = value as Partial<PanelDescriptor>;
  return (
    typeof row.panel_kind === 'string' &&
    /^[a-z][a-z0-9.:-]{0,80}$/.test(row.panel_kind) &&
    typeof row.title === 'string' &&
    row.title.length <= 160 &&
    (row.resource_ref === undefined ||
      (typeof row.resource_ref === 'string' &&
        /^[a-zA-Z0-9:_-]{1,256}$/.test(row.resource_ref))) &&
    (row.resource_kind === undefined ||
      ['workspace', 'artifact', 'browser_session', 'task', 'document'].includes(
        row.resource_kind,
      )) &&
    (row.resource_revision === undefined ||
      (typeof row.resource_revision === 'string' &&
        row.resource_revision.length <= 128)) &&
    (row.subresource_key === undefined ||
      (typeof row.subresource_key === 'string' &&
        row.subresource_key.length <= 160)) &&
    (row.required_capabilities === undefined ||
      (Array.isArray(row.required_capabilities) &&
        row.required_capabilities.length <= 20 &&
        row.required_capabilities.every(
          (item) => typeof item === 'string' && item.length <= 128,
        )))
  );
}

/** The sole network boundary. Fixtures implement this same interface. */
export interface ClientTransport {
  integrationSources?(
    signal?: AbortSignal,
  ): Promise<Wire.IntegrationSourceList>;
  updateIntegrationSource?(
    source: string,
    signal?: AbortSignal,
  ): Promise<Wire.IntegrationSourceView>;
  workflowTemplates?(signal?: AbortSignal): Promise<Wire.WorkflowTemplateList>;
  useWorkflowTemplate?(
    template: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkflowTemplateCreated>;
  setIntegrationSourceOptIn?(
    source: string,
    on: boolean,
    signal?: AbortSignal,
  ): Promise<Wire.IntegrationSourceView>;
  catalogSchedule?(signal?: AbortSignal): Promise<Wire.CatalogSchedule>;
  setCatalogSchedule?(
    body: Wire.CatalogSchedule,
    signal?: AbortSignal,
  ): Promise<Wire.CatalogSchedule>;
  integrationApps?(query: string, signal?: AbortSignal): Promise<Wire.AppList>;
  integrationIcons?(
    icons: string[],
    signal?: AbortSignal,
  ): Promise<Wire.IconBatch>;
  renderAppView?(
    conversation: string,
    callId: string,
    signal?: AbortSignal,
  ): Promise<Wire.AppViewRender>;
  callAppViewTool?(
    render: string,
    body: Wire.AppViewToolCall,
    signal?: AbortSignal,
  ): Promise<Wire.AppViewToolResult>;
  appViewSettings?(signal?: AbortSignal): Promise<Wire.AppViewSettings>;
  setAppViewSettings?(
    body: Wire.AppViewSettings,
    signal?: AbortSignal,
  ): Promise<Wire.AppViewSettings>;
  setAppViewAppSetting?(
    body: Wire.AppViewAppSetting,
    signal?: AbortSignal,
  ): Promise<Wire.AppViewSettings>;
  integrationItems?(
    options: {
      query?: string;
      kind?: string;
      scope?: 'installed' | 'catalog';
      cursor?: string;
      all?: 'true';
      labels?: string;
      runs?: 'anywhere' | 'hosted' | 'local';
      no_sign_in?: 'true';
    },
    signal?: AbortSignal,
  ): Promise<Wire.IntegrationEntryPage>;
  searchIntegrationItems?(
    body: Wire.IntegrationSearchRequest,
    signal?: AbortSignal,
  ): Promise<Wire.IntegrationEntryPage>;
  resolveIntegration?(
    body: Wire.IntegrationResolveRequest,
    signal?: AbortSignal,
  ): Promise<Wire.IntegrationEntryPage>;
  settleIntegration?(
    body: Wire.IntegrationSettleRequest,
    signal?: AbortSignal,
  ): Promise<Wire.IntegrationDetail>;
  stopIntegration?(
    body: Wire.IntegrationSettleRequest,
    signal?: AbortSignal,
  ): Promise<Wire.IntegrationDetail>;
  uploadIntegration?(
    file: Blob,
    name: string,
    signal?: AbortSignal,
  ): Promise<Wire.IntegrationEntryPage>;
  integrationDetail?(
    options: { item_id: string; revision?: string },
    signal?: AbortSignal,
  ): Promise<Wire.IntegrationDetail>;
  reviewInstallPlan?(
    body: Wire.PlanReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.InstallPlan>;
  startInstallPlan?(
    body: Wire.PlanStartRequest,
    signal?: AbortSignal,
  ): Promise<Wire.InstallPlan>;
  installPlan?(plan: string, signal?: AbortSignal): Promise<Wire.InstallPlan>;
  continueInstallPlan?(
    plan: string,
    body: Wire.PlanContinueRequest,
    signal?: AbortSignal,
  ): Promise<Wire.InstallPlan>;
  cancelInstallPlan?(
    plan: string,
    signal?: AbortSignal,
  ): Promise<Wire.InstallPlan>;
  /** The address another device's browser ended on after signing in (F27). */
  finishInstallPlanSignIn?(
    plan: string,
    body: Wire.PlanSignInRequest,
    signal?: AbortSignal,
  ): Promise<Wire.InstallPlan>;

  conversationActions?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.ConversationActionSnapshot>;
  reviewConversationAction?(
    conversation: string,
    body: Wire.ConversationActionReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ConversationActionReview>;
  conversationActionReceipt?(
    conversation: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.ConversationActionReceipt>;
  executeConversationAction?(
    conversation: string,
    command: Wire.ConversationActionCommand,
    signal?: AbortSignal,
  ): Promise<Wire.ConversationActionReceipt>;
  /** What the Browser pane shows for a conversation (never starts the browser). */
  browserPane?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.BrowserPaneState>;
  /** The pane's state and live picture while it watches; a pane's size is the page's size. */
  browserLive?(
    conversation: string,
    view: 'pane' | 'thumb',
    size: BrowserLiveSize,
    signal: AbortSignal,
  ): AsyncGenerator<
    { state: Wire.BrowserPaneState } | { frame: Wire.BrowserFrame }
  >;
  browserInput?(
    conversation: string,
    body: Wire.BrowserInput,
    signal?: AbortSignal,
  ): Promise<Wire.BrowserInputResult>;
  browserAction?(
    conversation: string,
    body: Wire.BrowserPaneAction,
    signal?: AbortSignal,
  ): Promise<Wire.BrowserPaneState>;
  /** Show Row-Bot how (C3): the person's steps in the pane, recorded in memory. */
  browserDemo?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.BrowserDemoPage>;
  startBrowserDemo?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.BrowserDemoPage>;
  controlBrowserDemo?(
    conversation: string,
    demo: string,
    action: 'stop' | 'undo' | 'discard',
    signal?: AbortSignal,
  ): Promise<Wire.BrowserDemoPage>;
  setBrowserDemoAlways?(
    conversation: string,
    demo: string,
    step: number,
    always: boolean,
    signal?: AbortSignal,
  ): Promise<Wire.BrowserDemoPage>;
  /** One narration clip, transcribed on this computer only. */
  sendBrowserDemoNarration?(
    conversation: string,
    demo: string,
    offset: number,
    audio: Blob,
    signal?: AbortSignal,
  ): Promise<Wire.BrowserDemoPage>;
  /** Draft a skill from a stopped demo, for review in the skill sheet. */
  draftDemoSkill?(
    conversation: string,
    demo: string,
    body: Wire.SkillDemoDraftRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SkillOfferPage>;
  /** Try it: a new chat with a saved skill pinned and its request in the composer. */
  trySkill?(name: string, signal?: AbortSignal): Promise<Wire.SkillTryResult>;
  /** Sites with saved sign-ins in Row-Bot's browser (Settings › Browser). */
  browserSites?(signal?: AbortSignal): Promise<Wire.BrowserSitePage>;
  clearBrowserSites?(
    body: Wire.BrowserSitesClear,
    signal?: AbortSignal,
  ): Promise<Wire.BrowserSitesCleared>;
  /** The addresses on this computer a conversation's browser may open (F4). */
  browserLocalAddresses?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.LocalAddressPage>;
  removeBrowserLocalAddress?(
    conversation: string,
    grant: string,
    signal?: AbortSignal,
  ): Promise<Wire.LocalAddressPage>;
  computerUse?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.ComputerUseSnapshot>;
  computerUsePreview?(
    conversation: string,
    revision: string,
    signal?: AbortSignal,
  ): Promise<Wire.ComputerUsePreview>;
  sendComputerUse?(
    conversation: string,
    command: Wire.ComputerUseCommand,
    signal?: AbortSignal,
  ): Promise<Wire.ComputerUseReceipt>;
  /** Buddy's stage: the scene, then each presence event (this computer's desktop app only). */
  presenceLive?(
    surface: 'stage' | 'pill',
    signal: AbortSignal,
  ): AsyncGenerator<Wire.PresenceEvent>;
  artifactExport?(
    conversation: string,
    binding: string,
    exportId: string,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactExport>;
  suggestArtifactBrand?(
    conversation: string,
    binding: string,
    body: Wire.ArtifactBrandSuggestionRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactBrandSuggestion>;
  /** One file to save (5.3.3): a reference the Save dialog, a download or Exports reads once. */
  createSaveOffer?(
    body: Wire.SaveOfferRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SaveOffer>;
  /** An attachment's own address: a PDF's for a frame, a video's (or its WebM copy's) or sound's for a player. */
  attachmentFrame?(
    reference: string,
    signal?: AbortSignal,
    webm?: boolean,
  ): Promise<Wire.AttachmentFrame>;
  /** Write a conversation export into Exports when the desktop app can't show its Save dialog (B238). */
  saveAttachmentExport?(
    reference: string,
    signal?: AbortSignal,
  ): Promise<Wire.ExportSaved>;
  revealExport?(
    body: Wire.ExportRevealRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactExportRevealResult>;
  taskSettings?(
    task: string,
    signal?: AbortSignal,
  ): Promise<Wire.TaskSettingsSnapshot>;
  reviewTaskSettings?(
    task: string,
    fields: Wire.TaskSettingsFields,
    signal?: AbortSignal,
  ): Promise<Wire.TaskSettingsSnapshot>;
  downloadTaskWebhook?(
    task: string,
    revision: string,
    signal?: AbortSignal,
  ): Promise<Blob>;
  taskEditor?(
    task: string,
    signal?: AbortSignal,
  ): Promise<Wire.TaskEditorSnapshot>;
  workspaceImports?(
    conversation: string,
    binding: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceImportPage>;
  developerRepository?(
    conversation: string,
    binding: string,
    signal?: AbortSignal,
  ): Promise<Wire.DeveloperRepositorySnapshot>;
  customTools?(
    conversation: string,
    binding: string,
    signal?: AbortSignal,
  ): Promise<Wire.CustomToolSnapshot>;
  customToolLibrary?(signal?: AbortSignal): Promise<Wire.CustomToolLibrary>;
  customToolLibraryReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.CustomToolLibraryReceipt>;
  executeCustomToolLibrary?(
    command: Wire.CustomToolLibraryCommand,
    signal?: AbortSignal,
  ): Promise<Wire.CustomToolLibraryReceipt>;
  dataBackup?(signal?: AbortSignal): Promise<Wire.DataBackupState>;
  executeDataBackup?(
    command: Wire.DataBackupCommand,
    signal?: AbortSignal,
  ): Promise<Wire.DataBackupReceipt>;
  /** The last backup, by the name on screen, for a device without its folder. */
  downloadDataBackup?(name: string, signal?: AbortSignal): Promise<Blob>;
  /** Send an archive to restore from; resolves to its upload id. */
  uploadDataBackup?(
    file: File,
    progress?: (sent: number) => void,
    signal?: AbortSignal,
  ): Promise<string>;
  cancelDataBackupUpload?(
    upload: string,
    signal?: AbortSignal,
  ): Promise<Wire.UploadCancelled>;
  /** Knowledge › Import memories: one batch of files or pasted answers. */
  memoryImportSources?(signal?: AbortSignal): Promise<Wire.MemoryImportSources>;
  beginMemoryImport?(signal?: AbortSignal): Promise<Wire.MemoryImportBatch>;
  memoryImport?(
    batch: string,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryImportBatch>;
  discardMemoryImport?(
    batch: string,
    signal?: AbortSignal,
  ): Promise<Wire.UploadCancelled>;
  /** Send one export file in chunks; resolves to its file id. */
  uploadMemoryImportFile?(
    batch: string,
    file: File,
    progress?: (sent: number) => void,
    signal?: AbortSignal,
  ): Promise<string>;
  removeMemoryImportFile?(
    batch: string,
    file: string,
    signal?: AbortSignal,
  ): Promise<Wire.UploadCancelled>;
  addMemoryImportText?(
    batch: string,
    text: string,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryImportBatch>;
  memoryImportStep?(
    batch: string,
    step: 'scan' | 'conversations' | 'cancel',
    signal?: AbortSignal,
  ): Promise<Wire.MemoryImportBatch>;
  memoryImportCandidates?(
    batch: string,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryImportCandidatePage>;
  previewMemoryImport?(
    batch: string,
    items: Wire.MemoryImportPreviewRequest['items'],
    signal?: AbortSignal,
  ): Promise<Wire.MemoryImportBatch>;
  memoryImportPreview?(
    batch: string,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryImportPreview>;
  applyMemoryImport?(
    batch: string,
    command: Omit<Wire.MemoryImportApply, 'client_session_id'>,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryImportReceipt>;
  undoMemoryImport?(
    batch: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryImportReceipt>;
  /** Knowledge › Review memory: one run over every memory, or one import's. */
  memoryReviewOverview?(
    importBatch?: string,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryReviewOverview>;
  beginMemoryReview?(
    importBatch?: string,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryReviewRun>;
  memoryReview?(
    run: string,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryReviewRun>;
  discardMemoryReview?(
    run: string,
    signal?: AbortSignal,
  ): Promise<Wire.UploadCancelled>;
  cancelMemoryReview?(
    run: string,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryReviewRun>;
  memoryReviewProposals?(
    run: string,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryReviewProposals>;
  applyMemoryReview?(
    run: string,
    command: Omit<Wire.MemoryReviewApply, 'client_session_id'>,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryReviewReceipt>;
  undoMemoryReview?(
    run: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.MemoryReviewReceipt>;
  insights?(signal?: AbortSignal): Promise<Wire.InsightsSnapshot>;
  insightReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.InsightReceipt>;
  executeInsight?(
    command: Wire.InsightCommand,
    signal?: AbortSignal,
  ): Promise<Wire.InsightReceipt>;
  learning?(signal?: AbortSignal): Promise<Wire.LearningSnapshot>;
  learningTraining?(signal?: AbortSignal): Promise<Wire.LearningTraining>;
  learningDownload?(signal?: AbortSignal): Promise<Wire.LearningDownload>;
  learningHardware?(
    refresh?: boolean,
    signal?: AbortSignal,
  ): Promise<Wire.LearningHardware>;
  learningModels?(
    search: string,
    signal?: AbortSignal,
  ): Promise<Wire.LearningModelSearch>;
  learningConversation?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.LearningConversation>;
  learningLessons?(signal?: AbortSignal): Promise<Wire.LearningLessonPage>;
  learningVersion?(
    version: number,
    signal?: AbortSignal,
  ): Promise<Wire.LearningVersionDetails>;
  learningReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.LearningReceipt>;
  executeLearning?(
    command: Wire.LearningCommand,
    signal?: AbortSignal,
  ): Promise<Wire.LearningReceipt>;
  customToolReceipt?(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.CustomToolReceipt>;
  executeCustomTool?(
    conversation: string,
    binding: string,
    command: Wire.CustomToolCommand,
    signal?: AbortSignal,
  ): Promise<Wire.CustomToolReceipt>;
  reviewDeveloperRepository?(
    conversation: string,
    binding: string,
    body: Wire.DeveloperRepositoryReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.DeveloperRepositoryReview>;
  developerRepositoryReceipt?(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.DeveloperRepositoryReceipt>;
  executeDeveloperRepository?(
    conversation: string,
    binding: string,
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.DeveloperRepositoryReceipt>;
  workspaceImportPatch?(
    conversation: string,
    binding: string,
    pending: string,
    revision: string,
    offset: number,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceImportPatch>;
  discardWorkspaceImport?(
    conversation: string,
    binding: string,
    change: Wire.WorkspaceImportDiscardRequest,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceImportPage>;
  reviewWorkspaceImport?(
    conversation: string,
    binding: string,
    pending: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceImportReview>;
  workspaceImportReceipt?(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceImportResult>;
  reviewWorkspaceImportRecovery?(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceImportReview>;
  executeWorkspaceImport?(
    conversation: string,
    binding: string,
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceImportResult>;
  reviewWorkspaceUndo?(
    conversation: string,
    binding: string,
    changeSet: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceUndoReview>;
  workspaceUndoReceipt?(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceUndoResult>;
  reviewWorkspaceUndoRecovery?(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceUndoReview>;
  executeWorkspaceUndo?(
    conversation: string,
    binding: string,
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceUndoResult>;
  workspaceEditableFile?(
    conversation: string,
    binding: string,
    path: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceEditableFile>;
  workspaceProcesses?(
    conversation: string,
    binding: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceProcessSnapshot>;
  workspaceProcessRecovery?(
    conversation: string,
    binding: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceProcessRecoveryPage>;
  workspaceProcessOutput?(
    conversation: string,
    binding: string,
    process: string,
    cursor: number,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceProcessOutput>;
  reviewWorkspaceProcess?(
    conversation: string,
    binding: string,
    body: Wire.WorkspaceProcessReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceProcessReview>;
  taskRunReview?(
    task: string,
    signal?: AbortSignal,
  ): Promise<Wire.TaskRunReview>;
  taskRuns?(
    task: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.TaskRunPage>;
  taskRun?(
    task: string,
    run: string,
    signal?: AbortSignal,
  ): Promise<Wire.TaskRunSummary>;
  dictationCapability?(signal?: AbortSignal): Promise<Wire.DictationCapability>;
  startTalk?(
    conversation: string,
    body: Wire.TalkStart,
    signal?: AbortSignal,
  ): Promise<Wire.TalkStarted>;
  stopTalk?(
    handle: Wire.DictationHandle,
    signal?: AbortSignal,
  ): Promise<Wire.TalkSnapshot>;
  /** A fresh single-use ticket for the Row-Bot Voice socket. */
  talkTicket?(
    handle: Wire.DictationHandle,
    signal?: AbortSignal,
  ): Promise<Wire.VoiceTicket>;
  /** The Row-Bot Voice socket on this server's own origin. */
  openVoiceSocket?(): WebSocket;
  /** A single-use ticket for the voice socket's wake mode (desktop only). */
  wakeTicket?(signal?: AbortSignal): Promise<Wire.VoiceTicket>;
  startRealtime?(
    conversation: string,
    body: Wire.TalkStart,
    signal?: AbortSignal,
  ): Promise<Wire.RealtimeStart>;
  stopRealtime?(
    handle: Wire.DictationHandle,
    signal?: AbortSignal,
  ): Promise<Wire.RealtimeSnapshot>;
  /** A fresh single-use ticket for the Live voice socket. */
  realtimeTicket?(
    handle: Wire.DictationHandle,
    signal?: AbortSignal,
  ): Promise<Wire.VoiceTicket>;
  /** The Live voice socket on this server's own origin. */
  openLiveSocket?(): WebSocket;
  /** The Voice settings test phrase, spoken by the selected output provider. */
  speechTest?(signal?: AbortSignal): Promise<Blob>;
  /** Part *part* of a saved reply, spoken by the selected output provider. */
  readAloud?(
    conversationId: string,
    messageId: string,
    part: number,
    signal?: AbortSignal,
  ): Promise<Wire.ReadAloudSpeech>;
  realtimeExchange?(
    handle: Wire.DictationHandle,
    sdp: string,
    signal?: AbortSignal,
  ): Promise<string>;
  startDictation?(
    conversation: string,
    requestId: string,
    signal?: AbortSignal,
  ): Promise<Wire.DictationSnapshot>;
  transcribeDictation?(
    handle: Wire.DictationHandle,
    utterance: string,
    audio: Blob,
    signal?: AbortSignal,
  ): Promise<Wire.DictationResult>;
  stopDictation?(
    handle: Wire.DictationHandle,
    signal?: AbortSignal,
  ): Promise<Wire.DictationSnapshot>;
  delegatedActivity?(
    conversation: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.DelegatedActivityView>;
  delegatedRun?(
    conversation: string,
    run: string,
    signal?: AbortSignal,
  ): Promise<Wire.DelegatedRun>;
  queue?(
    conversation: string,
    generation?: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.ClientQueueView>;
  /** Messages not yet sent or discarded, oldest first, in one page. */
  waitingMessages?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.ClientQueueView>;
  messageText?(
    conversation: string,
    message: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.LazyContent>;
  steering?(
    conversation: string,
    generation?: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.ParentSteeringView>;
  draft?(conversation: string, signal?: AbortSignal): Promise<Wire.DraftView>;
  saveDraft?(
    conversation: string,
    body: Wire.DraftSave,
    signal?: AbortSignal,
  ): Promise<Wire.DraftView>;
  /** An incognito chat's text from before it stayed in its window: one window takes it, once. */
  handOverDraft?(
    conversation: string,
    body: Wire.DraftHandoverRequest,
    signal?: AbortSignal,
  ): Promise<Wire.DraftHandover>;
  search?(
    query: string,
    conversation?: string,
    cursor?: string,
    /** One project's chats; `none`: chats in no project (5.6 P6). */
    project?: string,
    signal?: AbortSignal,
  ): Promise<Wire.SearchPage>;
  openConversation?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.ConversationOpenView>;
  history?(
    conversation: string,
    messageId?: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.TranscriptPage>;
  workspace?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.ConversationWorkspace>;
  composer?(
    conversation: string,
    body: Wire.ConversationComposerQuery,
    signal?: AbortSignal,
  ): Promise<Wire.ConversationComposer>;
  /** How much of each draft file the chat's model would see (H1). */
  attachmentFit?(
    conversation: string,
    body: Wire.AttachmentFitRequest,
    signal?: AbortSignal,
  ): Promise<Wire.AttachmentFitView>;
  composerCommand?(
    conversation: string,
    body: Wire.SlashCommandRead,
    signal?: AbortSignal,
  ): Promise<Wire.SlashCommandResult>;
  undoSettingChange?(
    conversation: string,
    body: Wire.SettingChangeUndoRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SettingChangeUndoResult>;
  usedMemories?(
    conversation: string,
    message_id: string,
    signal?: AbortSignal,
  ): Promise<Wire.UsedMemoriesView>;
  holdUsedMemoryForReview?(
    conversation: string,
    body: Wire.UsedMemoryHoldRequest,
    signal?: AbortSignal,
  ): Promise<Wire.UsedMemoryHoldResult>;
  undoHoldUsedMemory?(
    conversation: string,
    body: Wire.UsedMemoryHoldRequest,
    signal?: AbortSignal,
  ): Promise<Wire.UsedMemoryHoldResult>;
  planChatFileDelete?(
    conversation: string,
    body: Wire.ChatFileRef,
    signal?: AbortSignal,
  ): Promise<Wire.ChatFileDeletePlan>;
  deleteChatFile?(
    conversation: string,
    body: Wire.ChatFileRef,
    signal?: AbortSignal,
  ): Promise<Wire.ChatFileDeleteResult>;
  undoChatFileDelete?(
    conversation: string,
    body: Wire.ChatFileUndo,
    signal?: AbortSignal,
  ): Promise<Wire.ChatFileDeleteResult>;
  deletedFile?(
    hold: string,
    signal?: AbortSignal,
  ): Promise<Wire.ChatFileDeleteResult>;
  forgetSavedMemory?(
    conversation: string,
    body: Wire.SavedMemoryForgetRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SavedMemoryUndoResult>;
  restoreSavedMemory?(
    conversation: string,
    body: Wire.SavedMemoryUndoRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SavedMemoryUndoResult>;
  guidePage?(route: string, signal?: AbortSignal): Promise<Wire.GuidePageView>;
  library?(
    kind: 'artifact' | 'workspace',
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.ResourceChoicePage>;
  deckSetup?(signal?: AbortSignal): Promise<Wire.DeckSetupOptions>;
  providerStatus?(signal?: AbortSignal): Promise<Wire.ProviderStatusSnapshot>;
  liveProviderStatus?(signal?: AbortSignal): Promise<Wire.ProviderLiveSnapshot>;
  refreshLiveProvider?(
    provider: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProviderCatalogRefresh>;
  liveProviderRefresh?(
    signal?: AbortSignal,
  ): Promise<Wire.ProviderCatalogRefresh>;
  testLiveProviderRuntime?(
    provider: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProviderRuntimeProbe>;
  /** The Claude plan (H14): installing Claude Code from Anthropic, on request. */
  claudeCodeInstall?(
    signal?: AbortSignal,
  ): Promise<Wire.ClaudeCodeInstallState>;
  installClaudeCode?(
    update: boolean,
    signal?: AbortSignal,
  ): Promise<Wire.ClaudeCodeInstallState>;
  /**
   * Claude's own sign-in (H15): `claude auth login` in a small terminal.
   * `switchAccount` signs Claude Code out first (`claude auth logout`).
   */
  openClaudeSignIn?(
    cols: number,
    rows: number,
    switchAccount: boolean,
    signal?: AbortSignal,
  ): Promise<Wire.ClaudeSignInView>;
  readClaudeSignIn?(
    signIn: string,
    cursor: number,
    signal?: AbortSignal,
  ): Promise<Wire.ClaudeSignInOutput>;
  writeClaudeSignIn?(
    signIn: string,
    data: string,
    signal?: AbortSignal,
  ): Promise<Wire.NativeTerminalChanged>;
  resizeClaudeSignIn?(
    signIn: string,
    cols: number,
    rows: number,
    signal?: AbortSignal,
  ): Promise<Wire.NativeTerminalChanged>;
  closeClaudeSignIn?(
    signIn: string,
    signal?: AbortSignal,
  ): Promise<Wire.NativeTerminalClosed>;
  reviewDocumentProcessing?(
    conversation: string,
    body: Wire.DocumentProcessingReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentProcessingReview>;
  executeDocumentProcessing?(
    conversation: string,
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentProcessingReceipt>;
  documentProcessingReceipt?(
    conversation: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentProcessingReceipt>;
  reviewDocumentKeep?(
    conversation: string,
    body: Wire.DocumentKeepReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentKeepReview>;
  executeDocumentKeep?(
    conversation: string,
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentKeepReceipt>;
  documentKeepReceipt?(
    conversation: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentKeepReceipt>;
  reviewDocumentUpload?(
    files: Wire.DocumentUploadReviewRequest['files'],
    signal?: AbortSignal,
  ): Promise<Wire.DocumentUploadReview>;
  uploadDocuments?(
    command: Wire.Command,
    files: readonly File[],
    signal?: AbortSignal,
  ): Promise<Wire.DocumentUploadReceipt>;
  documentUploadReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentUploadReceipt>;
  documentQueue?(
    kind: string,
    batch?: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentQueuePage>;
  reviewDocumentControl?(
    body: Wire.DocumentControlReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentControlReview>;
  executeDocumentControl?(
    body: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentControlReceipt>;
  documentControlReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentControlReceipt>;
  runtimeInstallation?(
    runtime: string,
    signal?: AbortSignal,
  ): Promise<Wire.RuntimeInstallationSnapshot>;
  reviewRuntimeInstallation?(
    body: Wire.RuntimeInstallationReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.RuntimeInstallationReview>;
  executeRuntimeInstallation?(
    body: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.RuntimeInstallationReceipt>;
  runtimeInstallationReceipt?(
    runtime: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.RuntimeInstallationReceipt>;
  providerConfiguration?(
    query: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProviderConfigurationPage>;
  reviewProviderConfiguration?(
    body: Wire.ProviderConfigurationReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ProviderConfigurationReview>;
  providerConfigurationReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProviderConfigurationReceipt>;
  defaultModel?(signal?: AbortSignal): Promise<Wire.DefaultModelSnapshot>;
  knowledgeEditor?(
    entity: string | null,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeEditorState>;
  knowledgeEntityDetail?(
    entity: string,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeEntityDetail>;
  knowledgeEntityProvenance?(
    entity: string,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeMemoryProvenance>;
  /** What a copy Row-Bot kept says of a memory and the memory doesn't say any more. */
  knowledgeEarlierText?(
    entity: string,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeEarlierText>;
  changeKnowledgeEarlierText?(
    entity: string,
    body: Wire.KnowledgeEarlierRequest,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeEarlierResult>;
  unaskedMemoryChanges?(
    entity: string,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeUnaskedChanges>;
  putBackMemoryChange?(
    entity: string,
    body: Wire.KnowledgeUnaskedRequest,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeUnaskedResult>;
  knowledgeRecalls?(signal?: AbortSignal): Promise<Wire.KnowledgeRecallPage>;
  knowledgeChangeLog?(
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeMemoryChangePage>;
  /** `project`: one project's memories, 'general' for those in none, or '' for all. */
  knowledgeGraph?(
    limit?: number,
    signal?: AbortSignal,
    project?: string,
  ): Promise<Wire.KnowledgeGraphSnapshot>;
  monitorSnapshot?(signal?: AbortSignal): Promise<Wire.MonitorSnapshot>;
  /** Background processes (F1, F6): every one, or one conversation's. */
  backgroundProcesses?(
    conversationId?: string,
    signal?: AbortSignal,
  ): Promise<Wire.BackgroundProcessPage>;
  backgroundProcess?(
    processId: string,
    signal?: AbortSignal,
  ): Promise<Wire.BackgroundProcessView>;
  backgroundProcessOutput?(
    processId: string,
    after?: number,
    limit?: number,
    signal?: AbortSignal,
  ): Promise<Wire.BackgroundProcessOutput>;
  stopBackgroundProcess?(
    processId: string,
    signal?: AbortSignal,
  ): Promise<Wire.BackgroundProcessView>;
  /** Recordings of Row-Bot's browser or the screen (F2): every one, or one conversation's. */
  recordings?(
    conversationId?: string,
    signal?: AbortSignal,
  ): Promise<Wire.RecordingPage>;
  stopRecording?(
    recordingId: string,
    signal?: AbortSignal,
  ): Promise<Wire.RecordingView>;
  /** Save a kept video to its chat again; show it in its folder (Row-Bot's own computer). */
  saveRecording?(
    recordingId: string,
    signal?: AbortSignal,
  ): Promise<Wire.RecordingView>;
  revealRecording?(
    recordingId: string,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactExportRevealResult>;
  /** A conversation's code folder's sandbox (F18): Docker, its image, Prepare, the latest job. */
  conversationSandbox?(
    conversationId: string,
    signal?: AbortSignal,
  ): Promise<Wire.SandboxStatusView>;
  /** Prepare sandbox, confirmed by the person in the app. */
  prepareSandbox?(
    conversationId: string,
    signal?: AbortSignal,
  ): Promise<Wire.SandboxJobView>;
  /** Download the sandbox image, confirmed by the person in the app. */
  pullSandboxImage?(
    conversationId: string,
    signal?: AbortSignal,
  ): Promise<Wire.SandboxJobView>;
  sandboxJob?(
    jobId: string,
    signal?: AbortSignal,
  ): Promise<Wire.SandboxJobView>;
  stopSandboxJob?(
    jobId: string,
    signal?: AbortSignal,
  ): Promise<Wire.SandboxJobView>;
  /** The folders in one folder of the Developer workspace root (F19). */
  workspaceFolders?(
    path?: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceFolderPage>;
  /** Video edits (F3): every one, or one conversation's. */
  videoEdits?(
    conversationId?: string,
    signal?: AbortSignal,
  ): Promise<Wire.VideoEditPage>;
  stopVideoEdit?(
    editId: string,
    signal?: AbortSignal,
  ): Promise<Wire.VideoEditView>;
  /** Files sent to the person's devices or a chat app (F7). */
  delivery?(
    deliveryId: string,
    signal?: AbortSignal,
  ): Promise<Wire.DeliveryView>;
  /** The person's "Send to your devices instead". No approval. */
  sendDeliveryToDevices?(
    deliveryId: string,
    signal?: AbortSignal,
  ): Promise<Wire.DeliveryView>;
  /** Pages the agent made (N5): every one, or one conversation's. */
  pages?(conversationId?: string, signal?: AbortSignal): Promise<Wire.PagePage>;
  page?(pageId: string, signal?: AbortSignal): Promise<Wire.PageView>;
  /** The conversations one started or proposed, with their state (5.3.1 C). */
  conversationLinks?(
    conversationId: string,
    signal?: AbortSignal,
  ): Promise<Wire.ConversationLinkPage>;
  /** The names of the chats an answer in this one links to. */
  linkedChats?(
    conversationId: string,
    ids: string[],
    signal?: AbortSignal,
  ): Promise<Wire.LinkedChatNames>;
  /** The person's ticks and sent choices on a chat's answer components (F3). */
  answerState?(
    conversationId: string,
    signal?: AbortSignal,
  ): Promise<Wire.AnswerStateView>;
  saveAnswerState?(
    conversationId: string,
    change: Wire.AnswerStateChange,
    signal?: AbortSignal,
  ): Promise<Wire.AnswerStateView>;
  /** The values of a surface's sources, read on this computer for this client only (generative UI). */
  surfaceData?(
    conversationId: string,
    body: Wire.SurfaceDataRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SurfaceData>;
  /** A product Row-Bot read in this chat (J3) and its photos, for product cards. */
  product?(
    conversationId: string,
    productId: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProductView>;
  productImage?(
    conversationId: string,
    productId: string,
    number: number,
    signal?: AbortSignal,
  ): Promise<Blob>;
  /** Projects (5.6): list, make, edit or archive, move chats, delete with Undo, Undo. */
  listProjects?(
    archived: boolean,
    signal?: AbortSignal,
  ): Promise<Wire.ProjectList>;
  createProject?(
    body: Wire.ProjectCreateRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ProjectView>;
  updateProject?(
    project: string,
    body: Wire.ProjectUpdateRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ProjectView>;
  moveToProject?(
    body: Wire.ProjectMoveRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ProjectMoveResult>;
  deleteProject?(
    project: string,
    body: Wire.ProjectDeleteRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ProjectDeleteResult>;
  restoreProject?(
    project: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProjectRestoreResult>;
  /** A project's documents (5.6 P4): documents from Knowledge its chats search. */
  /** The documents a chat is pointed at (H3), and pointing it at others. */
  conversationDocuments?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.ConversationDocuments>;
  pointConversationAt?(
    conversation: string,
    body: Wire.ConversationDocumentsRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ConversationDocuments>;
  listProjectDocuments?(
    project: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProjectDocumentList>;
  addProjectDocuments?(
    project: string,
    body: Wire.ProjectDocumentsAddRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ProjectDocumentList>;
  updateProjectDocument?(
    project: string,
    document: string,
    body: Wire.ProjectDocumentUpdateRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ProjectDocumentList>;
  removeProjectDocument?(
    project: string,
    document: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProjectDocumentList>;
  /** The Home Board (generative UI): pinned surfaces; pin one; unpin one. */
  board?(signal?: AbortSignal): Promise<Wire.BoardView>;
  pinToBoard?(
    body: Wire.BoardPinRequest,
    signal?: AbortSignal,
  ): Promise<Wire.BoardView>;
  unpinFromBoard?(pinId: string, signal?: AbortSignal): Promise<Wire.BoardView>;
  /** "Save as a skill" (C1): a chat's offers and drafts. */
  skillOffers?(
    conversationId: string,
    signal?: AbortSignal,
  ): Promise<Wire.SkillOfferPage>;
  /** Draft a skill from one reply's turn, on the chat's own model. */
  draftSkill?(
    conversationId: string,
    body: Wire.SkillDraftRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SkillOfferPage>;
  /** "Not now" on an offer. */
  dismissSkillOffer?(
    conversationId: string,
    offerId: string,
    signal?: AbortSignal,
  ): Promise<Wire.SkillOfferPage>;
  /** One frame address for a visual in a reply (F3), served once, no network. */
  createVisualFrame?(
    conversationId: string,
    request: Wire.VisualFrameRequest,
    signal?: AbortSignal,
  ): Promise<Wire.VisualFrame>;
  /** The person's "Open as page" on a visual in a reply (F3). */
  createVisualPage?(
    conversationId: string,
    request: Wire.VisualPageRequest,
    signal?: AbortSignal,
  ): Promise<Wire.PageView>;
  /** One frame address for a page in this theme, loaded once in a sandbox. */
  pageFrame?(
    pageId: string,
    theme: Wire.PageTheme,
    signal?: AbortSignal,
  ): Promise<Wire.PageFrame>;
  /** A page's own state, from its bridge. */
  savePageState?(
    pageId: string,
    state: Record<string, unknown>,
    signal?: AbortSignal,
  ): Promise<Wire.PageView>;
  /** One decision from a page's bridge; nothing is sent. */
  savePageDecision?(
    pageId: string,
    decision: Wire.PageDecisionWrite,
    signal?: AbortSignal,
  ): Promise<Wire.PageView>;
  attention?(signal?: AbortSignal): Promise<Wire.AttentionSnapshot>;
  dismissMemoryNotice?(): Promise<Wire.MemoryNoticeDismissed>;
  dismissWorkflowFailure?(
    taskId: string,
  ): Promise<Wire.WorkflowFailureDismissed>;
  pendingApprovals?(signal?: AbortSignal): Promise<Wire.PendingApprovalPage>;
  media?(
    filter: { query?: string; kind?: string },
    signal?: AbortSignal,
  ): Promise<Wire.MediaPage>;
  setMediaTags?(ref: string, tags: string[]): Promise<Wire.MediaTags>;
  /** The outputs list (W3): a chat's, or every chat's. */
  outputs?(
    filter: OutputFilter,
    signal?: AbortSignal,
  ): Promise<Wire.OutputPage>;
  /** A video project (5.3.1 B3) at one version, the latest by default. */
  videoProject?(
    projectId: string,
    version?: number,
    signal?: AbortSignal,
  ): Promise<Wire.VideoProjectView>;
  changeVideoProject?(
    projectId: string,
    change: Wire.VideoProjectChange,
  ): Promise<Wire.VideoProjectView>;
  restoreVideoProject?(
    projectId: string,
    number: number,
  ): Promise<Wire.VideoProjectView>;
  /** Stop making a version: its lines still to say, or its edit. */
  stopVideoProject?(
    projectId: string,
    number: number,
  ): Promise<Wire.VideoProjectView>;
  makeVideoProject?(
    projectId: string,
    choice?: Wire.VideoProjectMake,
  ): Promise<Wire.VideoProjectView>;
  /** Approve storyboard scenes as they are, or take that back (C1). */
  approveVideoScenes?(
    projectId: string,
    approval: Wire.VideoSceneApproval,
  ): Promise<Wire.VideoProjectView>;
  /** A storyboard card's frame, a small JPEG (C1). */
  videoSceneFrame?(
    projectId: string,
    sceneId: string,
    version?: number,
    signal?: AbortSignal,
  ): Promise<Blob>;
  videoBrand?(signal?: AbortSignal): Promise<Wire.VideoBrand>;
  /** What conversations wait for (5.3.1); a stopped one starts nothing. */
  waits?(signal?: AbortSignal): Promise<Wire.WaitPage>;
  stopWait?(waitId: string, keepalive?: boolean): Promise<Wire.WaitPage>;
  controlWatch?(
    waitId: string,
    body: Wire.WatchControl,
  ): Promise<Wire.WaitPage>;
  setWatch?(
    conversationId: string,
    body: Wire.WatchCreate,
  ): Promise<Wire.WaitPage>;
  /** Proactive Row-Bot: moments, "Why this?", feedback, Activity, settings, rules, drafts. */
  proactiveMoments?(signal?: AbortSignal): Promise<Wire.ProactiveMomentPage>;
  proactiveMoment?(
    momentId: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProactiveMomentDetail>;
  proactiveFeedback?(
    momentId: string,
    feedback: Wire.ProactiveFeedback,
  ): Promise<Wire.ProactiveMomentDetail>;
  proactiveActivity?(
    before?: number,
    limit?: number,
    signal?: AbortSignal,
  ): Promise<Wire.ProactiveActivityPage>;
  /** The activity log (D1): Settings › System › Activity and Monitor's line. */
  activity?(
    filters: Wire.ActivityFilters,
    signal?: AbortSignal,
  ): Promise<Wire.ActivityPage>;
  activitySummary?(
    since: number,
    signal?: AbortSignal,
  ): Promise<Wire.ActivitySummary>;
  exportActivity?(body: Wire.ActivityExportRequest): Promise<Wire.SaveOffer>;
  clearActivity?(): Promise<Wire.ActivityCleared>;
  /** Always allow (D1): standing rules, made only from a card; "Would this have asked?". */
  approvalRules?(signal?: AbortSignal): Promise<Wire.ApprovalRulePage>;
  createApprovalRule?(
    body: Wire.ApprovalRuleCreate,
  ): Promise<Wire.ApprovalRuleView>;
  updateApprovalRule?(
    ruleId: string,
    body: Wire.ApprovalRuleUpdate,
  ): Promise<Wire.ApprovalRuleView>;
  deleteApprovalRule?(ruleId: string): Promise<Wire.ApprovalRulePage>;
  dryRunApprovalRule?(
    body: Wire.ApprovalRuleDryRunRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ApprovalRuleDryRun>;
  proactiveSettings?(signal?: AbortSignal): Promise<Wire.ProactiveSettingsView>;
  changeProactiveSettings?(
    change: Wire.ProactiveSettingsChange,
  ): Promise<Wire.ProactiveSettingsView>;
  addProactiveRule?(
    rule: Wire.ProactiveRuleWrite,
  ): Promise<Wire.ProactiveSettingsView>;
  changeProactiveRule?(
    ruleId: string,
    rule: Wire.ProactiveRuleWrite,
  ): Promise<Wire.ProactiveSettingsView>;
  deleteProactiveRule?(ruleId: string): Promise<Wire.ProactiveSettingsView>;
  payments?(signal?: AbortSignal): Promise<Wire.PaymentsView>;
  changePaymentsSettings?(
    change: Wire.PaymentsSettingsChange,
  ): Promise<Wire.PaymentsView>;
  pausePayments?(paused: boolean): Promise<Wire.PaymentsView>;
  addPaymentsAllowance?(
    allowance: Wire.PaymentsAllowanceWrite,
  ): Promise<Wire.PaymentsView>;
  pausePaymentsAllowance?(
    allowanceId: string,
    paused: boolean,
  ): Promise<Wire.PaymentsView>;
  deletePaymentsAllowance?(allowanceId: string): Promise<Wire.PaymentsView>;
  startPaymentsLinkSignIn?(): Promise<Wire.PaymentsLinkSignIn>;
  signOutPaymentsLink?(): Promise<Wire.PaymentsView>;
  proactiveDrafts?(signal?: AbortSignal): Promise<Wire.ProactiveDraftPage>;
  proactiveDraft?(
    draftId: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProactiveDraftView>;
  saveProactiveDraft?(
    draftId: string,
    edit: Wire.ProactiveDraftEdit,
  ): Promise<Wire.ProactiveDraftView>;
  /** Shows the draft's approval card (always); nothing is sent. */
  askToSendProactiveDraft?(draftId: string): Promise<Wire.ProactiveDraftView>;
  answerProactiveDraftSend?(
    draftId: string,
    answer: Wire.ProactiveDraftSendAnswer,
  ): Promise<Wire.ProactiveDraftSendOutcome>;
  proactivePreview?(signal?: AbortSignal): Promise<Wire.ProactivePreview>;
  noteProactiveBoundary?(
    boundary: Wire.ProactiveBoundary,
  ): Promise<Wire.ProactiveBoundaryNoted>;
  /** Sandboxes (5.3.1 B4): second Row-Bots, kept apart from this one. */
  /** Settings › Storage: the models-and-runtimes location and moving it (SB1, S8). */
  downloadsLocation?(signal?: AbortSignal): Promise<Wire.DownloadsLocationView>;
  planDownloadsMove?(
    body: Wire.DownloadsMoveRequest,
    signal?: AbortSignal,
  ): Promise<Wire.DownloadsMovePlan>;
  startDownloadsMove?(
    body: Wire.DownloadsMoveRequest,
  ): Promise<Wire.DownloadsMovePlan>;
  cancelDownloadsMove?(): Promise<Wire.DownloadsLocationView>;
  /** Settings › Storage (S1): each area with its size, Free up and Open folder. */
  storage?(signal?: AbortSignal): Promise<Wire.StorageView>;
  dismissRestoredDamage?(): Promise<Wire.StorageView>;
  planStorageFreeUp?(
    area: string,
    signal?: AbortSignal,
  ): Promise<Wire.StorageFreeUp>;
  freeUpStorage?(area: string): Promise<Wire.StorageFreeUp>;
  /** R11: a document processing copy set aside, put back; or all of them deleted now. */
  putBackStorageHeld?(
    area: string,
    holdId: string,
  ): Promise<Wire.StorageFreeUp>;
  deleteStorageHeld?(area: string): Promise<Wire.StorageFreeUp>;
  /** Delete the copy now: what is kept of one removed document, or of all of them. */
  deleteStorageRemoved?(
    area: string,
    copyId: string | null,
    lastText?: boolean,
  ): Promise<Wire.StorageFreeUp>;
  openStorageFolder?(area: string): Promise<Wire.StorageOpenResult>;
  removeProjectsPython?(): Promise<Wire.DownloadsLocationView>;
  rowBotSandboxes?(signal?: AbortSignal): Promise<Wire.RowBotSandboxPage>;
  createRowBotSandbox?(
    body: Wire.RowBotSandboxCreate,
  ): Promise<Wire.RowBotSandboxView>;
  actOnRowBotSandbox?(
    sandboxId: string,
    action:
      | 'start'
      | 'stop'
      | 'reset'
      | 'reset-to-pack'
      | 'save'
      | 'save-restart'
      | 'stop-use'
      | 'lend-github'
      | 'stop-github',
  ): Promise<Wire.RowBotSandboxView>;
  rowBotSandboxLink?(sandboxId: string): Promise<Wire.RowBotSandboxLink>;
  deleteRowBotSandbox?(sandboxId: string): Promise<Wire.RowBotSandboxPage>;
  rowBotSandboxDiagnostics?(
    sandboxId: string,
  ): Promise<Wire.RowBotSandboxDiagnostics>;
  rowBotSandboxItems?(
    sandboxId: string,
    signal?: AbortSignal,
  ): Promise<Wire.RowBotSandboxItems>;
  bringIntoRowBotSandbox?(
    sandboxId: string,
    refs: string[],
  ): Promise<Wire.RowBotSandboxBrought>;
  keepFromRowBotSandbox?(
    sandboxId: string,
    ref: string,
    binding?: string,
  ): Promise<Wire.RowBotSandboxKeepView>;
  saveVideoBrand?(brand: Wire.VideoBrand): Promise<Wire.VideoBrand>;
  appearance?(signal?: AbortSignal): Promise<Wire.AppearancePreference>;
  saveAppearance?(
    choice: Wire.AppearancePreference,
  ): Promise<Wire.AppearancePreference>;
  exportVideoProject?(
    projectId: string,
    shape: Wire.VideoProjectExport['shape'],
  ): Promise<Wire.VideoProjectView>;
  scheduledPosts?(signal?: AbortSignal): Promise<Wire.ScheduledPostPage>;
  cancelScheduledPost?(id: string): Promise<Wire.ScheduledPostCancelled>;
  editScheduledPost?(
    id: string,
    edit: Wire.XPostEdit,
  ): Promise<Wire.ScheduledPostEdited>;
  retryScheduledPost?(
    id: string,
    withoutMedia: boolean,
  ): Promise<Wire.ScheduledPostRetried>;
  monitorLogs?(limit?: number, signal?: AbortSignal): Promise<Wire.MonitorLogs>;
  systemDiagnosis?(signal?: AbortSignal): Promise<Wire.SystemDiagnosis>;
  systemHealth?(signal?: AbortSignal): Promise<Wire.SystemDiagnosis>;
  setHourlyConnectionChecks?(
    enabled: boolean,
    signal?: AbortSignal,
  ): Promise<Wire.SystemDiagnosis>;
  /** Copy diagnostics (P2-10): the text shown before it is copied. */
  diagnosticsCopy?(signal?: AbortSignal): Promise<Wire.DiagnosticsCopy>;
  installCount?(signal?: AbortSignal): Promise<Wire.InstallCountSnapshot>;
  chooseInstallCount?(
    enabled: boolean,
    signal?: AbortSignal,
  ): Promise<Wire.InstallCountSnapshot>;
  deleteCountedData?(signal?: AbortSignal): Promise<Wire.InstallCountDeletion>;
  updates?(signal?: AbortSignal): Promise<Wire.UpdateSnapshot>;
  updateCommand?(
    command: Wire.UpdateCommand,
    signal?: AbortSignal,
  ): Promise<Wire.UpdateReceipt>;
  migrationSources?(signal?: AbortSignal): Promise<Wire.MigrationSources>;
  scanMigration?(
    request: Wire.MigrationScanRequest,
    signal?: AbortSignal,
  ): Promise<Wire.MigrationPreview>;
  reviewMigration?(
    request: Wire.MigrationApplyReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.MigrationApplyReview>;
  applyMigration?(
    command: Wire.MigrationApplyCommand,
    signal?: AbortSignal,
  ): Promise<Wire.MigrationApplyReceipt>;
  migrationReceipt?(
    commandId: string,
    signal?: AbortSignal,
  ): Promise<Wire.MigrationApplyReceipt>;
  restoreMigrationKey?(
    commandId: string,
    request: Wire.MigrationKeyRestoreRequest,
    signal?: AbortSignal,
  ): Promise<Wire.MigrationApplyReceipt>;
  changeKeptKey?(
    request: Wire.KeptKeyRequest,
    signal?: AbortSignal,
  ): Promise<Wire.KeptKeys>;
  githubAccess?(signal?: AbortSignal): Promise<Wire.GitHubAccessSnapshot>;
  githubAccessCommand?(
    command: Wire.GitHubAccessCommand,
    signal?: AbortSignal,
  ): Promise<Wire.GitHubAccessReceipt>;
  githubAccessReceipt?(
    commandId: string,
    signal?: AbortSignal,
  ): Promise<Wire.GitHubAccessReceipt>;
  accountAuth?(
    account: 'google' | 'x' | 'microsoft' | 'github',
    signal?: AbortSignal,
  ): Promise<Wire.AccountAuthSnapshot>;
  accountAuthCommand?(
    account: 'google' | 'x' | 'microsoft' | 'github',
    command: Wire.AccountAuthCommand,
    signal?: AbortSignal,
  ): Promise<Wire.AccountAuthReceipt>;
  accountAuthReceipt?(
    account: 'google' | 'x' | 'microsoft' | 'github',
    commandId: string,
    signal?: AbortSignal,
  ): Promise<Wire.AccountAuthReceipt>;
  cancelAccountAuth?(
    account: 'google' | 'x' | 'microsoft' | 'github',
    commandId: string,
    signal?: AbortSignal,
  ): Promise<Wire.AccountAuthReceipt>;
  finishAccountAuthSignIn?(
    account: 'google' | 'x' | 'microsoft' | 'github',
    commandId: string,
    address: string,
    signal?: AbortSignal,
  ): Promise<Wire.AccountAuthReceipt>;
  onboarding?(signal?: AbortSignal): Promise<Wire.OnboardingSnapshot>;
  onboardingCommand?(
    command: Wire.OnboardingCommand,
    signal?: AbortSignal,
  ): Promise<Wire.OnboardingReceipt>;
  localRuntime?(signal?: AbortSignal): Promise<Wire.LocalRuntimeSnapshot>;
  localServers?(signal?: AbortSignal): Promise<Wire.LocalServersSnapshot>;
  connectLocalServer?(
    body: Wire.LocalServerConnectRequest,
    signal?: AbortSignal,
  ): Promise<Wire.LocalServerConnection>;
  localModelRuntime?(signal?: AbortSignal): Promise<Wire.LocalModelRuntimeView>;
  installLocalModel?(
    body: Wire.LocalModelInstallRequest,
    signal?: AbortSignal,
  ): Promise<Wire.LocalModelRuntimeView>;
  stopLocalModelRuntime?(
    signal?: AbortSignal,
  ): Promise<Wire.LocalModelRuntimeView>;
  removeLocalModelRuntime?(
    body: Wire.LocalModelRemoveRequest,
    signal?: AbortSignal,
  ): Promise<Wire.LocalModelRuntimeView>;
  repairLocalModelRuntime?(
    signal?: AbortSignal,
  ): Promise<Wire.LocalModelRuntimeView>;
  settingsDownloads?(signal?: AbortSignal): Promise<Wire.SettingsDownloadsView>;
  knowledgeAtAGlance?(signal?: AbortSignal): Promise<Wire.KnowledgeAtAGlance>;
  searchHealth?(signal?: AbortSignal): Promise<Wire.SearchHealthView>;
  speechModels?(signal?: AbortSignal): Promise<Wire.SpeechModelsView>;
  installSpeechModel?(
    body: Wire.SpeechModelInstallRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SpeechModelsView>;
  stopSpeechModelDownload?(
    signal?: AbortSignal,
  ): Promise<Wire.SpeechModelsView>;
  removeSpeechModel?(
    body: Wire.SpeechModelRemoveRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SpeechModelsView>;
  testChosenModel?(signal?: AbortSignal): Promise<Wire.ModelTestResult>;
  checkProviderKey?(
    body: Wire.ProviderKeyCheckRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ProviderKeyCheck>;
  reviewDreamRun?(
    body: Wire.DreamRunRequest,
    signal?: AbortSignal,
  ): Promise<Wire.DreamRunReview>;
  dreamRunReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.DreamRunReceipt>;
  executeDreamRun?(
    command: Wire.DreamRunCommand,
    signal?: AbortSignal,
  ): Promise<Wire.DreamRunReceipt>;
  reviewKnowledgeMaintenance?(
    body: Wire.KnowledgeMaintenanceRequest,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeMaintenanceReview>;
  knowledgeMaintenanceReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeMaintenanceReceipt>;
  executeKnowledgeMaintenance?(
    command: Wire.KnowledgeMaintenanceCommand,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeMaintenanceReceipt>;
  undoKnowledgeForget?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeForgetUndoReceipt>;
  knowledgeForgetCopies?(
    source: Wire.KnowledgeForgetSource,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeForgetCopies>;
  knowledgeForgetCopy?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeForgetCopyReview>;
  deleteKnowledgeForgetCopy?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeForgetCopyDeleted>;
  knowledgeRelations?(
    entity: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeRelationPage>;
  reviewKnowledgeRelation?(
    body: Wire.KnowledgeRelationReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeRelationReview>;
  knowledgeRelationReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeRelationReceipt>;
  executeKnowledgeRelation?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeRelationReceipt>;
  reviewKnowledge?(
    body: Wire.KnowledgeReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeReview>;
  knowledgeReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeReceipt>;
  executeKnowledge?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.KnowledgeReceipt>;
  wikiStatus?(
    folderGrant?: string,
    signal?: AbortSignal,
  ): Promise<Wire.WikiStatus>;
  wikiCopies?(signal?: AbortSignal): Promise<Wire.WikiCopies>;
  openWikiFolder?(signal?: AbortSignal): Promise<Wire.WikiOpenFolderResult>;
  deleteWikiKeptNote?(
    note: string,
    signal?: AbortSignal,
  ): Promise<Wire.WikiKeptNoteDeleted>;
  wikiArticles?(
    folderGrant: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.WikiArticlePage>;
  wikiArticle?(
    folderGrant: string,
    article: string,
    signal?: AbortSignal,
  ): Promise<Wire.WikiArticle>;
  reviewWiki?(
    body: Wire.WikiReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.WikiReview>;
  wikiReceipt?(
    folderGrant: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.WikiReceipt>;
  executeWiki?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.WikiReceipt>;
  channels?(query: string, signal?: AbortSignal): Promise<Wire.ChannelPage>;
  channelLink?(
    channel: string,
    signal?: AbortSignal,
  ): Promise<Wire.ChannelLink>;
  reviewChannel?(
    body: Wire.ChannelActionRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ChannelActionReview>;
  channelReceipt?(
    channel: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.ChannelReceipt>;
  executeChannel?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.ChannelReceipt>;
  plugins?(
    query: string,
    source: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.PluginCatalogPage>;
  plugin?(plugin: string, signal?: AbortSignal): Promise<Wire.PluginDetail>;
  reviewPlugin?(
    plugin: string,
    body: Wire.PluginReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.PluginReview>;
  executePlugin?(
    plugin: string,
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.PluginReceipt>;
  skills?(
    query: string,
    source?: string,
    cursor?: string,
    filter?: string,
    sort?: string,
    signal?: AbortSignal,
  ): Promise<Wire.SkillPage>;
  skill?(skill: string, signal?: AbortSignal): Promise<Wire.SkillDetail>;
  skillProposals?(signal?: AbortSignal): Promise<Wire.SkillProposalPage>;
  reviewSkill?(
    body: Wire.SkillReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SkillReview>;
  skillReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.SkillReceipt>;
  executeSkill?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.SkillReceipt>;
  goals?(
    conversation: string,
    query: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.GoalPage>;
  goal?(
    conversation: string,
    goal: string,
    signal?: AbortSignal,
  ): Promise<Wire.GoalDetail>;
  reviewGoal?(
    conversation: string,
    body: Wire.GoalCommandPayload,
    signal?: AbortSignal,
  ): Promise<Wire.GoalReview>;
  goalReceipt?(
    conversation: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.GoalReceipt>;
  executeGoal?(
    conversation: string,
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.GoalReceipt>;
  profiles?(
    query: string,
    scope?: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProfilePage>;
  profile?(profile: string, signal?: AbortSignal): Promise<Wire.ProfileDetail>;
  profileInstructions?(
    profile: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProfileInstructions>;
  reviewProfile?(
    body: Wire.ProfileCommandPayload,
    signal?: AbortSignal,
  ): Promise<Wire.ProfileReview>;
  profileReceipt?(
    profile: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProfileReceipt>;
  executeProfile?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.ProfileReceipt>;
  channels?(query: string, signal?: AbortSignal): Promise<Wire.ChannelPage>;
  channelLink?(
    channel: string,
    signal?: AbortSignal,
  ): Promise<Wire.ChannelLink>;
  reviewChannel?(
    body: Wire.ChannelActionRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ChannelActionReview>;
  channelReceipt?(
    channel: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.ChannelReceipt>;
  executeChannel?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.ChannelReceipt>;
  plugins?(
    query: string,
    source: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.PluginCatalogPage>;
  plugin?(plugin: string, signal?: AbortSignal): Promise<Wire.PluginDetail>;
  reviewPlugin?(
    plugin: string,
    body: Wire.PluginReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.PluginReview>;
  executePlugin?(
    plugin: string,
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.PluginReceipt>;
  skills?(
    query: string,
    source?: string,
    cursor?: string,
    filter?: string,
    sort?: string,
    signal?: AbortSignal,
  ): Promise<Wire.SkillPage>;
  skill?(skill: string, signal?: AbortSignal): Promise<Wire.SkillDetail>;
  skillProposals?(signal?: AbortSignal): Promise<Wire.SkillProposalPage>;
  reviewSkill?(
    body: Wire.SkillReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SkillReview>;
  skillReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.SkillReceipt>;
  executeSkill?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.SkillReceipt>;
  mcpPolicy?(
    server: string | null,
    query: string,
    cursor?: string,
    signal?: AbortSignal,
    target?: Wire.McpTarget,
  ): Promise<Wire.McpPolicyPage>;
  reviewMcpPolicy?(
    body: Wire.McpPolicyRequest,
    signal?: AbortSignal,
  ): Promise<Wire.McpPolicyReview>;
  mcpChat?(signal?: AbortSignal): Promise<Wire.McpChatState>;
  reviewMcpChat?(
    body: Wire.McpChatReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.McpChatReview>;
  subscriptionAccounts?(
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionAccountsSnapshot>;
  reviewDocumentRemoval?(
    document: string | null,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentRemovalReview>;
  reviewDocumentRemovalRetry?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentRemovalReview>;
  documentRemovalReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentRemovalReceipt>;
  executeDocumentRemoval?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentRemovalReceipt>;
  buddy?(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<Wire.BuddySnapshot>;
  globalBuddy?(signal?: AbortSignal): Promise<Wire.BuddySnapshot>;
  globalBuddyPacks?(
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.BuddyPackPage>;
  globalBuddyPack?(pack: string, signal?: AbortSignal): Promise<Wire.BuddyPack>;
  globalBuddyMedia?(
    pack: string,
    asset: string,
    revision: string,
    signal?: AbortSignal,
  ): Promise<Blob>;
  buddyPacks?(
    conversation: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.BuddyPackPage>;
  buddyPack?(
    conversation: string,
    pack: string,
    signal?: AbortSignal,
  ): Promise<Wire.BuddyPack>;
  buddyMedia?(
    conversation: string,
    pack: string,
    asset: string,
    revision: string,
    signal?: AbortSignal,
  ): Promise<Blob>;
  reviewBuddy?(
    conversation: string,
    body: Wire.BuddyHatchRequest,
    signal?: AbortSignal,
  ): Promise<Wire.BuddyHatchReview>;
  buddyReceipt?(
    conversation: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.BuddyReceipt>;
  executeBuddy?(
    conversation: string,
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.BuddyReceipt>;
  subscriptionProbes?(
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionProbeSnapshot>;
  reviewSubscriptionProbe?(
    body: Wire.SubscriptionProbeRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionProbeReview>;
  applySubscriptionProbe?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionProbeCommandResult>;
  subscriptionProbeStatus?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionProbeStatus>;
  cancelSubscriptionProbe?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionProbeState>;
  subscriptionProbeReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionProbeReceipt>;
  subscriptionOptions?(
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionOptionsSnapshot>;
  reviewSubscriptionOptions?(
    body: Wire.SubscriptionOptionsRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionOptionsReview>;
  subscriptionOptionsReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionOptionsReceipt>;
  applySubscriptionOptions?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionOptionsResult>;
  cancelSubscriptionStart?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionFlowSnapshot>;
  /** Try Row-Bot free: an OpenRouter sign-in. */
  startOpenRouterSignIn?(signal?: AbortSignal): Promise<Wire.OpenRouterSignIn>;
  openRouterSignIn?(
    flow: string,
    signal?: AbortSignal,
  ): Promise<Wire.OpenRouterSignIn>;
  cancelOpenRouterSignIn?(
    flow: string,
    signal?: AbortSignal,
  ): Promise<Wire.OpenRouterSignIn>;
  /** Trace Engine on this computer: connect it, and where that stands. */
  startTraceEngineSignIn?(
    signal?: AbortSignal,
  ): Promise<Wire.TraceEngineSignIn>;
  traceEngineSignIn?(
    flow: string,
    signal?: AbortSignal,
  ): Promise<Wire.TraceEngineSignIn>;
  cancelTraceEngineSignIn?(
    flow: string,
    signal?: AbortSignal,
  ): Promise<Wire.TraceEngineSignIn>;
  reviewSubscriptionAction?(
    body: Wire.SubscriptionActionRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionActionReview>;
  subscriptionFlow?(
    flow: string,
    epoch: string,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionFlowSnapshot>;
  subscriptionReceipt?(
    provider: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionActionReceipt>;
  subscriptionAction?(
    command: Wire.Command,
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionActionResult>;
  revokeSubscriptionFlows?(
    signal?: AbortSignal,
  ): Promise<Wire.SubscriptionQuiescence>;
  mcpConfiguration?(
    query: string,
    cursor?: string,
    signal?: AbortSignal,
    target?: Wire.McpTarget,
  ): Promise<Wire.McpConfigurationPage>;
  reviewMcpConfiguration?(
    body: Wire.McpConfigurationReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.McpConfigurationReview>;
  reviewDefaultModel?(
    body: Wire.DefaultModelReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.DefaultModelReview>;
  defaultModelReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.DefaultModelReceipt>;
  providerSettings?(
    provider: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProviderSettingsSnapshot>;
  reviewProviderSettings?(
    provider: string,
    body: Wire.ProviderSettingsReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ProviderSettingsReview>;
  providerSettingsReceipt?(
    provider: string,
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.ProviderSettingsReceipt>;
  artifactReviewDraft?(
    conversation: string,
    binding: string,
    body: Wire.ArtifactReviewDraftRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactReviewDraft>;
  reviewArtifactPreset?(
    conversation: string,
    binding: string,
    body: Wire.ArtifactPresetReviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactPresetReview>;
  stageArtifactUpload?(
    conversation: string,
    file: File,
    commandId: string,
    signal?: AbortSignal,
  ): Promise<{ upload_id: string; sha256: string; size_bytes: number }>;
  savedEntities?(
    query?: string,
    entityType?: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.EntitySummaryPage>;
  knowledgeEntities?(
    query?: string,
    entityType?: string,
    status?: string,
    source?: string,
    tier?: string,
    cursor?: string,
    signal?: AbortSignal,
    project?: string,
  ): Promise<Wire.EntitySummaryPage>;
  /** `project`: one project's documents, 'general' for those in none, or '' for all. */
  savedDocuments?(
    query?: string,
    status?: string,
    cursor?: string,
    signal?: AbortSignal,
    project?: string,
  ): Promise<Wire.DocumentSummaryPage>;
  documentDetail?(
    documentId: string,
    sectionsCursor?: string,
    factsCursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.DocumentDetail>;
  documentPassage?(
    documentId: string,
    at: { page?: number; part?: number },
    signal?: AbortSignal,
  ): Promise<Wire.DocumentPassage>;
  cachedTools?(
    source?: Wire.ToolCatalogPage['items'][number]['source'],
    query?: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.ToolCatalogPage>;
  settingsSnapshot?(signal?: AbortSignal): Promise<Wire.SettingsSnapshot>;
  trackerEntries?(
    trackerId: string,
    signal?: AbortSignal,
  ): Promise<Wire.TrackerEntryPage>;
  reviewSettingsMutation?(
    body: Wire.SettingsMutationRequest,
    signal?: AbortSignal,
  ): Promise<Wire.SettingsMutationReview>;
  settingsMutationReceipt?(
    command: string,
    signal?: AbortSignal,
  ): Promise<Wire.SettingsMutationReceipt>;
  executeSettingsMutation?(
    command: Wire.SettingsMutationCommand,
    signal?: AbortSignal,
  ): Promise<Wire.SettingsMutationReceipt>;
  savedTasks?(
    query?: string,
    enabled?: boolean,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.TaskSummaryPage>;
  taskDeliveryDefaults?(
    signal?: AbortSignal,
  ): Promise<Wire.TaskDeliverySnapshot>;
  cachedModels?(
    providerId?: string,
    query?: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.CachedModelPage>;
  modelsSettings?(signal?: AbortSignal): Promise<Wire.ModelsSettingsState>;
  updateModelSurface?(
    body: Wire.ModelSurfaceMutation,
    signal?: AbortSignal,
  ): Promise<Wire.ModelsSettingsState>;
  updateModelContext?(
    body: Wire.ModelContextMutation,
    signal?: AbortSignal,
  ): Promise<Wire.ModelsSettingsState>;
  localModelSettings?(
    modelRef: string,
    signal?: AbortSignal,
  ): Promise<Wire.LocalModelSettingsView>;
  saveLocalModelSettings?(
    body: Wire.LocalModelSettingsMutation,
    signal?: AbortSignal,
  ): Promise<Wire.LocalModelSettingsView>;
  reloadLocalModelInLmStudio?(
    body: Wire.LocalModelReloadRequest,
    signal?: AbortSignal,
  ): Promise<Wire.LocalModelSettingsView>;
  updateModelVisibility?(
    body: Wire.ModelVisibilityMutation,
    signal?: AbortSignal,
  ): Promise<Wire.ModelVisibilityState>;
  checkModel?(
    body: Wire.ModelCheckRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ModelCheckState>;
  agentRuntimeSettings?(
    signal?: AbortSignal,
  ): Promise<Wire.AgentRuntimeSettingsState>;
  saveAgentRuntimeSettings?(
    body: Wire.AgentRuntimeSettingsState,
    signal?: AbortSignal,
  ): Promise<Wire.AgentRuntimeSettingsState>;
  resetAgentRuntimeSettings?(
    signal?: AbortSignal,
  ): Promise<Wire.AgentRuntimeSettingsState>;
  modelCatalogSummary?(
    surface: string,
    signal?: AbortSignal,
  ): Promise<Wire.ModelCatalogSummary>;
  modelCatalogPage?(
    surface: string,
    providerId?: string,
    query?: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.CachedModelPage>;
  refreshModelsCatalog?(
    signal?: AbortSignal,
  ): Promise<Wire.ProviderCatalogRefresh>;
  refreshModelCameras?(signal?: AbortSignal): Promise<Wire.ModelCameraList>;
  artifactSetup?(
    mode: NonNullable<Wire.ArtifactSetupOptions['mode']>,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactSetupOptions>;
  pickFolder?(signal?: AbortSignal): Promise<Wire.FolderGrantView>;
  claimFolder?(
    reference: string,
    signal?: AbortSignal,
  ): Promise<Wire.FolderGrantView>;
  artifactShareChannels?(
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactShareChannels>;
  artifactPublication?(
    conversation: string,
    binding: string,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactPublication>;
  prepareArtifactShare?(
    conversation: string,
    binding: string,
    options: Wire.ArtifactShareOptions,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactShareReview>;
  artifactPreview?(
    conversation: string,
    binding: string,
    pageId?: string,
    knownRevision?: string,
    signal?: AbortSignal,
    authoring?: Wire.ArtifactAuthoring,
  ): Promise<Wire.ArtifactPreview>;
  artifactLifecycle?(
    conversation: string,
    binding: string,
    expectedRevision: string,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactLifecycleState>;
  artifactPalette?(
    conversation: string,
    binding: string,
    expectedRevision: string,
    query?: string,
    signal?: AbortSignal,
  ): Promise<Wire.DesignerPalette>;
  artifactDocumentImportPreview?(
    conversation: string,
    binding: string,
    body: Wire.ArtifactDocumentImportPreviewRequest,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactDocumentImportPreview>;
  artifactStaticPreview?(
    conversation: string,
    binding: string,
    pageId: string,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactPreview>;
  designControls?(
    conversation: string,
    binding: string,
    options: Wire.DesignControlOptions,
    signal?: AbortSignal,
  ): Promise<Wire.DesignControlsState>;
  designAssetThumbnail?(
    conversation: string,
    binding: string,
    asset: string,
    signal?: AbortSignal,
  ): Promise<Blob>;
  designReview?(
    conversation: string,
    binding: string,
    options: Wire.DesignReviewOptions,
    signal?: AbortSignal,
  ): Promise<Wire.DesignReviewState>;
  designPresentation?(
    conversation: string,
    binding: string,
    options: Wire.DesignPresentationOptions,
    signal?: AbortSignal,
  ): Promise<Wire.DesignPresentationState>;
  artifactEditing?(
    conversation: string,
    binding: string,
    pageId?: string,
    pageCursor?: string,
    elementCursor?: string,
    historyCursor?: string,
    elementId?: string,
    limit?: number,
    signal?: AbortSignal,
  ): Promise<Wire.ArtifactEditingState>;
  inspector?(
    conversation: string,
    binding: string,
    refresh?: boolean,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceInspector>;
  changes?(
    conversation: string,
    binding: string,
    revision?: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceChanges>;
  directory?(
    conversation: string,
    binding: string,
    directory?: string,
    cursor?: string,
    revision?: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceDirectory>;
  file?(
    conversation: string,
    binding: string,
    path: string,
    offset?: number,
    revision?: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceFile>;
  diff?(
    conversation: string,
    binding: string,
    path: string,
    snapshot: string,
    offset?: number,
    revision?: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceDiff>;
  changeSets?(
    conversation: string,
    binding: string,
    revision: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceChangeSetPage>;
  changeSetFiles?(
    conversation: string,
    binding: string,
    change: string,
    revision: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.WorkspaceChangeSetFiles>;
  /** `whole`: every word of what it asks, and what its files would change. */
  approval?(
    identity: string,
    signal?: AbortSignal,
    whole?: boolean,
  ): Promise<Wire.ApprovalView>;
  content?(
    conversation: string,
    message: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.LazyContent>;
  connect(signal?: AbortSignal): Promise<Wire.HandshakeView>;
  listConversations(
    cursor?: string,
    signal?: AbortSignal,
    group?: ConversationListGroup,
    limit?: number,
    /** One project's chats (`none`: chats in no project). */
    project?: string,
  ): Promise<Wire.ConversationPage>;
  getConversation(
    id: string,
    signal?: AbortSignal,
  ): Promise<Wire.ConversationView>;
  getTranscript(
    id: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<Wire.TranscriptPage>;
  subscribe(id: string, signal?: AbortSignal): Promise<Wire.SubscriptionView>;
  observe(
    subscription: string,
    cursor: string,
    signal: AbortSignal,
    notices?: Wire.NoticePosition,
    /** Carry the app-wide live updates too, so the window needs no second stream. */
    live?: boolean,
  ): AsyncIterable<
    | Wire.EventRecord
    | Wire.StreamReset
    | { notice: Wire.NoticeFrame }
    | { live: Wire.LiveFrame }
  >;
  poll(
    subscription: string,
    cursor: string,
    signal?: AbortSignal,
    notices?: Wire.NoticePosition,
  ): Promise<Wire.EventPage>;
  /** App-wide live updates (B407): topic revisions only. */
  observeLive?(signal: AbortSignal): AsyncIterable<Wire.LiveFrame>;
  /** The same, long-polled where a proxy holds the stream back. */
  pollLive?(
    position: { after: number; epoch: string } | undefined,
    signal: AbortSignal,
  ): Promise<Wire.LiveFrame>;
  /** Background notices and start-up warnings (no conversation stream). */
  notices?(
    position?: Wire.NoticePosition,
    signal?: AbortSignal,
  ): Promise<Wire.NoticePage>;
  acknowledge(
    subscription: string,
    cursor: string,
    signal?: AbortSignal,
  ): Promise<Wire.Acknowledged>;
  unsubscribe(
    subscription: string,
    signal?: AbortSignal,
    keepalive?: boolean,
  ): Promise<Wire.Unsubscribed>;
  command(
    target: string | null,
    command: Wire.Command,
    key: string,
    signal?: AbortSignal,
  ): Promise<Wire.CommandReceipt>;
  receipt(id: string, signal?: AbortSignal): Promise<Wire.CommandReceipt>;
  upload(
    conversation: string,
    file: File,
    signal?: AbortSignal,
    /** Called with the bytes sent so far after each chunk. */
    progress?: (sent: number) => void,
  ): Promise<Wire.AttachmentView>;
  attachmentMetadata(
    reference: string,
    signal?: AbortSignal,
  ): Promise<Wire.AttachmentView>;
  /** A PNG of at most 160 px of an image attachment (B232). */
  attachmentThumbnail?(reference: string, signal?: AbortSignal): Promise<Blob>;
  /** A picture attachment at the size a chat shows it: at most 1,600 px. */
  attachmentDisplay?(reference: string, signal?: AbortSignal): Promise<Blob>;
  terminalRead(
    terminal: string,
    cursor: number,
    signal?: AbortSignal,
  ): Promise<Wire.NativeTerminalOutput>;
  terminalInput(
    terminal: string,
    data: string,
    signal?: AbortSignal,
  ): Promise<Wire.NativeTerminalChanged>;
  terminalResize(
    terminal: string,
    cols: number,
    rows: number,
    signal?: AbortSignal,
  ): Promise<Wire.NativeTerminalChanged>;
  terminalDisconnect(
    terminal: string,
    signal?: AbortSignal,
  ): Promise<Wire.NativeTerminalClosed>;
  download(reference: string, signal?: AbortSignal): Promise<Blob>;
  clearSession(preserveResumeIdentity?: boolean): void;
}
