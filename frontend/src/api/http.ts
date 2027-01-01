import * as wire from '../../../contracts/client-platform/v1/typescript/client';
import type {
  ClientTransport,
  OutputFilter,
  RowBotSandboxCreate,
  VideoBrand,
  VideoProjectChange,
  VideoProjectExport,
} from './types';
import { sha256Hex } from '../platform/crypto';
import { ATTACHMENT_LIMITS } from './limits';

/** Same-origin generated transport; only the in-memory owner holds the CSRF proof. */
export class HttpTransport implements ClientTransport {
  private proof: wire.SessionProof | undefined;
  private resumeSessionId: string | undefined;
  private subscriptionProof: wire.SessionProof | undefined;
  constructor(private readonly base = '') {
    if (base && new URL(base, location.origin).origin !== location.origin)
      throw new Error('Cross-origin transport is unavailable');
  }

  private session(): wire.SessionProof {
    if (!this.proof) throw { code: 'authentication_required', status: 401 };
    return this.proof;
  }

  async connect(signal?: AbortSignal): Promise<wire.HandshakeView> {
    const view = await wire.handshake(
      this.base,
      {
        protocol_major: 1,
        minimum_minor: 0,
        maximum_minor: 0,
        client_build: 'row-bot-client-v2',
        presentation_features: ['panels', 'responsive'],
        ...(this.proof || this.resumeSessionId
          ? {
              client_session_id:
                this.proof?.client_session_id ?? this.resumeSessionId,
            }
          : {}),
      },
      signal,
    );
    signal?.throwIfAborted();
    this.proof = {
      client_session_id: view.client_session_id,
      csrf_token: view.csrf_token,
    };
    return view;
  }
  listConversations(
    cursor?: string,
    signal?: AbortSignal,
    group = 'all',
    limit = 50,
    project = '',
  ) {
    return wire.listConversations(
      this.base,
      this.session(),
      limit,
      cursor,
      signal,
      group,
      project,
    );
  }
  conversationActions(conversation: string, signal?: AbortSignal) {
    return wire.getConversationActions(
      this.base,
      this.session(),
      conversation,
      signal,
    );
  }
  reviewConversationAction(
    conversation: string,
    body: wire.ConversationActionReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewConversationAction(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  conversationActionReceipt(
    conversation: string,
    command: string,
    signal?: AbortSignal,
  ) {
    return wire.getConversationActionReceipt(
      this.base,
      this.session(),
      conversation,
      command,
      signal,
    );
  }
  executeConversationAction(
    conversation: string,
    command: wire.ConversationActionCommand,
    signal?: AbortSignal,
  ) {
    return wire.sendConversationAction(
      this.base,
      this.session(),
      conversation,
      command,
      signal,
    );
  }
  browserPane(conversation: string, signal?: AbortSignal) {
    return wire.getBrowserPane(this.base, this.session(), conversation, signal);
  }
  browserLive(
    conversation: string,
    view: 'pane' | 'thumb',
    size: { width: number; height?: number; scale?: number },
    signal: AbortSignal,
  ) {
    return wire.observeBrowserLive(
      this.base,
      this.session(),
      conversation,
      view,
      size,
      signal,
    );
  }
  browserInput(
    conversation: string,
    body: wire.BrowserInput,
    signal?: AbortSignal,
  ) {
    return wire.sendBrowserInput(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  browserAction(
    conversation: string,
    body: wire.BrowserPaneAction,
    signal?: AbortSignal,
  ) {
    return wire.sendBrowserAction(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  browserDemo(conversation: string, signal?: AbortSignal) {
    return wire.getBrowserDemo(this.base, this.session(), conversation, signal);
  }
  startBrowserDemo(conversation: string, signal?: AbortSignal) {
    return wire.startBrowserDemo(
      this.base,
      this.session(),
      conversation,
      signal,
    );
  }
  controlBrowserDemo(
    conversation: string,
    demo: string,
    action: 'stop' | 'undo' | 'discard',
    signal?: AbortSignal,
  ) {
    return wire.controlBrowserDemo(
      this.base,
      this.session(),
      conversation,
      demo,
      action,
      signal,
    );
  }
  setBrowserDemoAlways(
    conversation: string,
    demo: string,
    step: number,
    always: boolean,
    signal?: AbortSignal,
  ) {
    return wire.setBrowserDemoAlways(
      this.base,
      this.session(),
      conversation,
      demo,
      step,
      { always },
      signal,
    );
  }
  sendBrowserDemoNarration(
    conversation: string,
    demo: string,
    offset: number,
    audio: Blob,
    signal?: AbortSignal,
  ) {
    return wire.sendBrowserDemoNarration(
      this.base,
      this.session(),
      conversation,
      demo,
      offset,
      audio,
      signal,
    );
  }
  draftDemoSkill(
    conversation: string,
    demo: string,
    body: wire.SkillDemoDraftRequest,
    signal?: AbortSignal,
  ) {
    return wire.draftDemoSkill(
      this.base,
      this.session(),
      conversation,
      demo,
      body,
      signal,
    );
  }
  trySkill(name: string, signal?: AbortSignal) {
    return wire.trySkill(this.base, this.session(), name, signal);
  }
  browserSites(signal?: AbortSignal) {
    return wire.getBrowserSites(this.base, this.session(), signal);
  }
  clearBrowserSites(body: wire.BrowserSitesClear, signal?: AbortSignal) {
    return wire.clearBrowserSites(this.base, this.session(), body, signal);
  }
  computerUse(conversation: string, signal?: AbortSignal) {
    return wire.getComputerUse(this.base, this.session(), conversation, signal);
  }
  computerUsePreview(
    conversation: string,
    revision: string,
    signal?: AbortSignal,
  ) {
    return wire.getComputerUsePreview(
      this.base,
      this.session(),
      conversation,
      revision,
      signal,
    );
  }
  sendComputerUse(
    conversation: string,
    command: wire.ComputerUseCommand,
    signal?: AbortSignal,
  ) {
    return wire.sendComputerUseCommand(
      this.base,
      this.session(),
      conversation,
      command,
      signal,
    );
  }
  presenceLive(surface: 'stage' | 'pill', signal: AbortSignal) {
    return wire.observePresence(this.base, this.session(), surface, signal);
  }
  dictationCapability(signal?: AbortSignal) {
    return wire.dictationCapability(this.base, this.session(), signal);
  }
  defaultModel(signal?: AbortSignal) {
    return wire.getDefaultModel(this.base, this.session(), signal);
  }
  knowledgeEditor(entity: string | null, signal?: AbortSignal) {
    return wire.getKnowledgeEditor(this.base, this.session(), entity, signal);
  }
  knowledgeEntityDetail(entity: string, signal?: AbortSignal) {
    return wire.getSavedEntityDetail(this.base, this.session(), entity, signal);
  }
  knowledgeEntityProvenance(entity: string, signal?: AbortSignal) {
    return wire.getSavedEntityProvenance(
      this.base,
      this.session(),
      entity,
      signal,
    );
  }
  knowledgeEarlierText(entity: string, signal?: AbortSignal) {
    return wire.getEarlierMemoryText(this.base, this.session(), entity, signal);
  }
  changeKnowledgeEarlierText(
    entity: string,
    body: wire.KnowledgeEarlierRequest,
    signal?: AbortSignal,
  ) {
    return wire.changeEarlierMemoryText(
      this.base,
      this.session(),
      entity,
      body,
      signal,
    );
  }
  unaskedMemoryChanges(entity: string, signal?: AbortSignal) {
    return wire.getUnaskedMemoryChanges(
      this.base,
      this.session(),
      entity,
      signal,
    );
  }
  putBackMemoryChange(
    entity: string,
    body: wire.KnowledgeUnaskedRequest,
    signal?: AbortSignal,
  ) {
    return wire.putBackMemoryChange(
      this.base,
      this.session(),
      entity,
      body,
      signal,
    );
  }
  knowledgeRecalls(signal?: AbortSignal) {
    return wire.getKnowledgeRecalls(this.base, this.session(), signal);
  }
  knowledgeChangeLog(signal?: AbortSignal) {
    return wire.getKnowledgeChangeLog(this.base, this.session(), signal);
  }
  knowledgeGraph(limit = 250, signal?: AbortSignal, project = '') {
    return wire.getKnowledgeGraph(
      this.base,
      this.session(),
      limit,
      signal,
      project,
    );
  }
  monitorSnapshot(signal?: AbortSignal) {
    return wire.getMonitorSnapshot(this.base, this.session(), signal);
  }
  backgroundProcesses(conversationId?: string, signal?: AbortSignal) {
    return wire.getBackgroundProcesses(
      this.base,
      this.session(),
      conversationId,
      signal,
    );
  }
  backgroundProcess(processId: string, signal?: AbortSignal) {
    return wire.getBackgroundProcess(
      this.base,
      this.session(),
      processId,
      signal,
    );
  }
  backgroundProcessOutput(
    processId: string,
    after = 0,
    limit = 65536,
    signal?: AbortSignal,
  ) {
    return wire.getBackgroundProcessOutput(
      this.base,
      this.session(),
      processId,
      after,
      limit,
      signal,
    );
  }
  stopBackgroundProcess(processId: string, signal?: AbortSignal) {
    return wire.stopBackgroundProcess(
      this.base,
      this.session(),
      processId,
      signal,
    );
  }
  recordings(conversationId?: string, signal?: AbortSignal) {
    return wire.getRecordings(
      this.base,
      this.session(),
      conversationId,
      signal,
    );
  }
  stopRecording(recordingId: string, signal?: AbortSignal) {
    return wire.stopRecording(this.base, this.session(), recordingId, signal);
  }
  saveRecording(recordingId: string, signal?: AbortSignal) {
    return wire.saveRecording(this.base, this.session(), recordingId, signal);
  }
  revealRecording(recordingId: string, signal?: AbortSignal) {
    return wire.revealRecording(this.base, this.session(), recordingId, signal);
  }
  conversationSandbox(conversationId: string, signal?: AbortSignal) {
    return wire.getConversationSandbox(
      this.base,
      this.session(),
      conversationId,
      signal,
    );
  }
  prepareSandbox(conversationId: string, signal?: AbortSignal) {
    return wire.prepareConversationSandbox(
      this.base,
      this.session(),
      conversationId,
      signal,
    );
  }
  pullSandboxImage(conversationId: string, signal?: AbortSignal) {
    return wire.pullConversationSandboxImage(
      this.base,
      this.session(),
      conversationId,
      signal,
    );
  }
  sandboxJob(jobId: string, signal?: AbortSignal) {
    return wire.getSandboxJob(this.base, this.session(), jobId, signal);
  }
  stopSandboxJob(jobId: string, signal?: AbortSignal) {
    return wire.stopSandboxJob(this.base, this.session(), jobId, signal);
  }
  workspaceFolders(path = '', signal?: AbortSignal) {
    return wire.getWorkspaceFolders(this.base, this.session(), path, signal);
  }
  videoEdits(conversationId?: string, signal?: AbortSignal) {
    return wire.getVideoEdits(
      this.base,
      this.session(),
      conversationId,
      signal,
    );
  }
  stopVideoEdit(editId: string, signal?: AbortSignal) {
    return wire.stopVideoEdit(this.base, this.session(), editId, signal);
  }
  delivery(deliveryId: string, signal?: AbortSignal) {
    return wire.getDelivery(this.base, this.session(), deliveryId, signal);
  }
  sendDeliveryToDevices(deliveryId: string, signal?: AbortSignal) {
    return wire.sendDeliveryToDevices(
      this.base,
      this.session(),
      deliveryId,
      signal,
    );
  }
  pages(conversationId?: string, signal?: AbortSignal) {
    return wire.getPages(this.base, this.session(), conversationId, signal);
  }
  page(pageId: string, signal?: AbortSignal) {
    return wire.getPage(this.base, this.session(), pageId, signal);
  }
  linkedChats(conversationId: string, ids: string[], signal?: AbortSignal) {
    return wire.getLinkedChats(
      this.base,
      this.session(),
      conversationId,
      ids,
      signal,
    );
  }
  conversationLinks(conversationId: string, signal?: AbortSignal) {
    return wire.getConversationLinks(
      this.base,
      this.session(),
      conversationId,
      signal,
    );
  }
  answerState(conversationId: string, signal?: AbortSignal) {
    return wire.getAnswerState(
      this.base,
      this.session(),
      conversationId,
      signal,
    );
  }
  listProjects(archived: boolean, signal?: AbortSignal) {
    return wire.listProjects(this.base, this.session(), archived, signal);
  }
  createProject(body: wire.ProjectCreateRequest, signal?: AbortSignal) {
    return wire.createProject(this.base, this.session(), body, signal);
  }
  updateProject(
    project: string,
    body: wire.ProjectUpdateRequest,
    signal?: AbortSignal,
  ) {
    return wire.updateProject(this.base, this.session(), project, body, signal);
  }
  moveToProject(body: wire.ProjectMoveRequest, signal?: AbortSignal) {
    return wire.moveToProject(this.base, this.session(), body, signal);
  }
  deleteProject(
    project: string,
    body: wire.ProjectDeleteRequest,
    signal?: AbortSignal,
  ) {
    return wire.deleteProject(this.base, this.session(), project, body, signal);
  }
  restoreProject(project: string, signal?: AbortSignal) {
    return wire.restoreProject(this.base, this.session(), project, signal);
  }
  conversationDocuments(conversation: string, signal?: AbortSignal) {
    return wire.getConversationDocuments(
      this.base,
      this.session(),
      conversation,
      signal,
    );
  }
  pointConversationAt(
    conversation: string,
    body: wire.ConversationDocumentsRequest,
    signal?: AbortSignal,
  ) {
    return wire.pointConversationAt(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  listProjectDocuments(project: string, signal?: AbortSignal) {
    return wire.listProjectDocuments(
      this.base,
      this.session(),
      project,
      signal,
    );
  }
  addProjectDocuments(
    project: string,
    body: wire.ProjectDocumentsAddRequest,
    signal?: AbortSignal,
  ) {
    return wire.addProjectDocuments(
      this.base,
      this.session(),
      project,
      body,
      signal,
    );
  }
  updateProjectDocument(
    project: string,
    document: string,
    body: wire.ProjectDocumentUpdateRequest,
    signal?: AbortSignal,
  ) {
    return wire.updateProjectDocument(
      this.base,
      this.session(),
      project,
      document,
      body,
      signal,
    );
  }
  removeProjectDocument(
    project: string,
    document: string,
    signal?: AbortSignal,
  ) {
    return wire.removeProjectDocument(
      this.base,
      this.session(),
      project,
      document,
      signal,
    );
  }
  board(signal?: AbortSignal) {
    return wire.getBoard(this.base, this.session(), signal);
  }
  pinToBoard(body: wire.BoardPinRequest, signal?: AbortSignal) {
    return wire.pinToBoard(this.base, this.session(), body, signal);
  }
  unpinFromBoard(pinId: string, signal?: AbortSignal) {
    return wire.unpinFromBoard(this.base, this.session(), pinId, signal);
  }
  surfaceData(
    conversationId: string,
    body: wire.SurfaceDataRequest,
    signal?: AbortSignal,
  ) {
    return wire.getSurfaceData(
      this.base,
      this.session(),
      conversationId,
      body,
      signal,
    );
  }
  product(conversationId: string, productId: string, signal?: AbortSignal) {
    return wire.getProduct(
      this.base,
      this.session(),
      conversationId,
      productId,
      signal,
    );
  }
  productImage(
    conversationId: string,
    productId: string,
    number: number,
    signal?: AbortSignal,
  ) {
    return wire.readProductImage(
      this.base,
      this.session(),
      conversationId,
      productId,
      number,
      signal,
    );
  }
  saveAnswerState(
    conversationId: string,
    change: wire.AnswerStateChange,
    signal?: AbortSignal,
  ) {
    return wire.saveAnswerState(
      this.base,
      this.session(),
      conversationId,
      change,
      signal,
    );
  }
  createVisualFrame(
    conversationId: string,
    request: wire.VisualFrameRequest,
    signal?: AbortSignal,
  ) {
    return wire.createVisualFrame(
      this.base,
      this.session(),
      conversationId,
      request,
      signal,
    );
  }
  createVisualPage(
    conversationId: string,
    request: wire.VisualPageRequest,
    signal?: AbortSignal,
  ) {
    return wire.createVisualPage(
      this.base,
      this.session(),
      conversationId,
      request,
      signal,
    );
  }
  skillOffers(conversationId: string, signal?: AbortSignal) {
    return wire.getSkillOffers(
      this.base,
      this.session(),
      conversationId,
      signal,
    );
  }
  draftSkill(
    conversationId: string,
    body: wire.SkillDraftRequest,
    signal?: AbortSignal,
  ) {
    return wire.draftSkill(
      this.base,
      this.session(),
      conversationId,
      body,
      signal,
    );
  }
  dismissSkillOffer(
    conversationId: string,
    offerId: string,
    signal?: AbortSignal,
  ) {
    return wire.dismissSkillOffer(
      this.base,
      this.session(),
      conversationId,
      offerId,
      signal,
    );
  }
  pageFrame(pageId: string, theme: wire.PageTheme, signal?: AbortSignal) {
    return wire.createPageFrame(
      this.base,
      this.session(),
      pageId,
      { theme },
      signal,
    );
  }
  savePageState(
    pageId: string,
    state: Record<string, unknown>,
    signal?: AbortSignal,
  ) {
    return wire.savePageState(
      this.base,
      this.session(),
      pageId,
      { state },
      signal,
    );
  }
  savePageDecision(
    pageId: string,
    decision: wire.PageDecisionWrite,
    signal?: AbortSignal,
  ) {
    return wire.savePageDecision(
      this.base,
      this.session(),
      pageId,
      decision,
      signal,
    );
  }
  browserLocalAddresses(conversation: string, signal?: AbortSignal) {
    return wire.getBrowserLocalAddresses(
      this.base,
      this.session(),
      conversation,
      signal,
    );
  }
  removeBrowserLocalAddress(
    conversation: string,
    grant: string,
    signal?: AbortSignal,
  ) {
    return wire.removeBrowserLocalAddress(
      this.base,
      this.session(),
      conversation,
      grant,
      signal,
    );
  }
  attention(signal?: AbortSignal) {
    return wire.getAttention(this.base, this.session(), signal);
  }
  dismissMemoryNotice() {
    return wire.dismissMemoryNotice(this.base, this.session());
  }
  dismissWorkflowFailure(taskId: string) {
    return wire.dismissWorkflowFailure(this.base, this.session(), taskId);
  }
  media(filter: { query?: string; kind?: string }, signal?: AbortSignal) {
    return wire.getMedia(this.base, this.session(), filter, signal);
  }
  setMediaTags(ref: string, tags: string[]) {
    return wire.setMediaTags(this.base, this.session(), { ref, tags });
  }
  outputs(filter: OutputFilter, signal?: AbortSignal) {
    return wire.getOutputs(this.base, this.session(), filter, signal);
  }
  videoProject(projectId: string, version?: number, signal?: AbortSignal) {
    return wire.getVideoProject(
      this.base,
      this.session(),
      projectId,
      version,
      signal,
    );
  }
  changeVideoProject(projectId: string, change: VideoProjectChange) {
    return wire.changeVideoProject(
      this.base,
      this.session(),
      projectId,
      change,
    );
  }
  restoreVideoProject(projectId: string, number: number) {
    return wire.restoreVideoProject(this.base, this.session(), projectId, {
      number,
    });
  }
  stopVideoProject(projectId: string, number: number) {
    return wire.stopVideoProject(this.base, this.session(), projectId, {
      number,
    });
  }
  makeVideoProject(projectId: string, choice: wire.VideoProjectMake = {}) {
    return wire.makeVideoProject(this.base, this.session(), projectId, choice);
  }
  approveVideoScenes(projectId: string, approval: wire.VideoSceneApproval) {
    return wire.approveVideoScenes(
      this.base,
      this.session(),
      projectId,
      approval,
    );
  }
  videoSceneFrame(
    projectId: string,
    sceneId: string,
    version?: number,
    signal?: AbortSignal,
  ) {
    return wire.readVideoSceneFrame(
      this.base,
      this.session(),
      projectId,
      sceneId,
      version,
      signal,
    );
  }
  waits(signal?: AbortSignal) {
    return wire.getWaits(this.base, this.session(), signal);
  }
  stopWait(waitId: string, keepalive = false) {
    return wire.stopWait(
      this.base,
      this.session(),
      waitId,
      undefined,
      keepalive,
    );
  }
  controlWatch(waitId: string, body: wire.WatchControl) {
    return wire.controlWatch(this.base, this.session(), waitId, body);
  }
  setWatch(conversationId: string, body: wire.WatchCreate) {
    return wire.setWatch(this.base, this.session(), conversationId, body);
  }
  proactiveMoments(signal?: AbortSignal) {
    return wire.getProactiveMoments(this.base, this.session(), signal);
  }
  proactiveMoment(momentId: string, signal?: AbortSignal) {
    return wire.getProactiveMoment(this.base, this.session(), momentId, signal);
  }
  proactiveFeedback(momentId: string, feedback: wire.ProactiveFeedback) {
    return wire.sendProactiveFeedback(
      this.base,
      this.session(),
      momentId,
      feedback,
    );
  }
  activity(filters: wire.ActivityFilters, signal?: AbortSignal) {
    return wire.getActivity(this.base, this.session(), filters, signal);
  }
  activitySummary(since: number, signal?: AbortSignal) {
    return wire.getActivitySummary(this.base, this.session(), since, signal);
  }
  exportActivity(body: wire.ActivityExportRequest) {
    return wire.exportActivity(this.base, this.session(), body);
  }
  clearActivity() {
    return wire.clearActivity(this.base, this.session());
  }
  approvalRules(signal?: AbortSignal) {
    return wire.getApprovalRules(this.base, this.session(), signal);
  }
  createApprovalRule(body: wire.ApprovalRuleCreate) {
    return wire.createApprovalRule(this.base, this.session(), body);
  }
  updateApprovalRule(ruleId: string, body: wire.ApprovalRuleUpdate) {
    return wire.updateApprovalRule(this.base, this.session(), ruleId, body);
  }
  deleteApprovalRule(ruleId: string) {
    return wire.deleteApprovalRule(this.base, this.session(), ruleId);
  }
  dryRunApprovalRule(
    body: wire.ApprovalRuleDryRunRequest,
    signal?: AbortSignal,
  ) {
    return wire.dryRunApprovalRule(this.base, this.session(), body, signal);
  }
  proactiveActivity(before?: number, limit?: number, signal?: AbortSignal) {
    return wire.getProactiveActivity(
      this.base,
      this.session(),
      before,
      limit,
      signal,
    );
  }
  proactiveSettings(signal?: AbortSignal) {
    return wire.getProactiveSettings(this.base, this.session(), signal);
  }
  changeProactiveSettings(change: wire.ProactiveSettingsChange) {
    return wire.changeProactiveSettings(this.base, this.session(), change);
  }
  addProactiveRule(rule: wire.ProactiveRuleWrite) {
    return wire.addProactiveRule(this.base, this.session(), rule);
  }
  changeProactiveRule(ruleId: string, rule: wire.ProactiveRuleWrite) {
    return wire.changeProactiveRule(this.base, this.session(), ruleId, rule);
  }
  deleteProactiveRule(ruleId: string) {
    return wire.deleteProactiveRule(this.base, this.session(), ruleId);
  }
  proactiveDrafts(signal?: AbortSignal) {
    return wire.getProactiveDrafts(this.base, this.session(), signal);
  }
  proactiveDraft(draftId: string, signal?: AbortSignal) {
    return wire.getProactiveDraft(this.base, this.session(), draftId, signal);
  }
  saveProactiveDraft(draftId: string, edit: wire.ProactiveDraftEdit) {
    return wire.saveProactiveDraft(this.base, this.session(), draftId, edit);
  }
  askToSendProactiveDraft(draftId: string) {
    return wire.askToSendProactiveDraft(this.base, this.session(), draftId);
  }
  answerProactiveDraftSend(
    draftId: string,
    answer: wire.ProactiveDraftSendAnswer,
  ) {
    return wire.answerProactiveDraftSend(
      this.base,
      this.session(),
      draftId,
      answer,
    );
  }
  proactivePreview(signal?: AbortSignal) {
    return wire.getProactivePreview(this.base, this.session(), signal);
  }
  noteProactiveBoundary(boundary: wire.ProactiveBoundary) {
    return wire.noteProactiveBoundary(this.base, this.session(), boundary);
  }
  payments(signal?: AbortSignal) {
    return wire.getPayments(this.base, this.session(), signal);
  }
  changePaymentsSettings(change: wire.PaymentsSettingsChange) {
    return wire.changePaymentsSettings(this.base, this.session(), change);
  }
  pausePayments(paused: boolean) {
    return wire.pausePayments(this.base, this.session(), { paused });
  }
  addPaymentsAllowance(allowance: wire.PaymentsAllowanceWrite) {
    return wire.addPaymentsAllowance(this.base, this.session(), allowance);
  }
  pausePaymentsAllowance(allowanceId: string, paused: boolean) {
    return wire.pausePaymentsAllowance(this.base, this.session(), allowanceId, {
      paused,
    });
  }
  deletePaymentsAllowance(allowanceId: string) {
    return wire.deletePaymentsAllowance(this.base, this.session(), allowanceId);
  }
  startPaymentsLinkSignIn() {
    return wire.startPaymentsLinkSignIn(this.base, this.session());
  }
  signOutPaymentsLink() {
    return wire.signOutPaymentsLink(this.base, this.session());
  }
  downloadsLocation(signal?: AbortSignal) {
    return wire.getDownloadsLocation(this.base, this.session(), signal);
  }
  planDownloadsMove(body: wire.DownloadsMoveRequest, signal?: AbortSignal) {
    return wire.planDownloadsMove(this.base, this.session(), body, signal);
  }
  startDownloadsMove(body: wire.DownloadsMoveRequest) {
    return wire.startDownloadsMove(this.base, this.session(), body);
  }
  cancelDownloadsMove() {
    return wire.cancelDownloadsMove(this.base, this.session());
  }
  storage(signal?: AbortSignal) {
    return wire.getStorage(this.base, this.session(), signal);
  }
  dismissRestoredDamage() {
    return wire.dismissRestoredDamage(this.base, this.session());
  }
  planStorageFreeUp(area: string, signal?: AbortSignal) {
    return wire.planStorageFreeUp(this.base, this.session(), area, signal);
  }
  freeUpStorage(area: string) {
    return wire.freeUpStorage(this.base, this.session(), area);
  }
  putBackStorageHeld(area: string, holdId: string) {
    return wire.putBackStorageHeld(this.base, this.session(), area, {
      hold_id: holdId,
    });
  }
  deleteStorageHeld(area: string) {
    return wire.deleteStorageHeld(this.base, this.session(), area);
  }
  deleteStorageRemoved(area: string, copyId: string | null, lastText = false) {
    return wire.deleteStorageRemoved(this.base, this.session(), area, {
      copy_id: copyId,
      last_text: lastText,
    });
  }
  openStorageFolder(area: string) {
    return wire.openStorageFolder(this.base, this.session(), area);
  }
  removeProjectsPython() {
    return wire.removeProjectsPython(this.base, this.session());
  }
  rowBotSandboxes(signal?: AbortSignal) {
    return wire.getRowBotSandboxes(this.base, this.session(), signal);
  }
  createRowBotSandbox(body: RowBotSandboxCreate) {
    return wire.createRowBotSandbox(this.base, this.session(), body);
  }
  actOnRowBotSandbox(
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
  ) {
    return wire.actOnRowBotSandbox(
      this.base,
      this.session(),
      sandboxId,
      action,
    );
  }
  rowBotSandboxLink(sandboxId: string) {
    return wire.rowBotSandboxLink(this.base, this.session(), sandboxId);
  }
  deleteRowBotSandbox(sandboxId: string) {
    return wire.deleteRowBotSandbox(this.base, this.session(), sandboxId);
  }
  rowBotSandboxDiagnostics(sandboxId: string) {
    return wire.rowBotSandboxDiagnostics(this.base, this.session(), sandboxId);
  }
  rowBotSandboxItems(sandboxId: string, signal?: AbortSignal) {
    return wire.rowBotSandboxItems(
      this.base,
      this.session(),
      sandboxId,
      signal,
    );
  }
  bringIntoRowBotSandbox(sandboxId: string, refs: string[]) {
    return wire.bringIntoRowBotSandbox(this.base, this.session(), sandboxId, {
      refs,
    });
  }
  keepFromRowBotSandbox(sandboxId: string, ref: string, binding = '') {
    return wire.keepFromRowBotSandbox(this.base, this.session(), sandboxId, {
      ref,
      binding,
    });
  }
  videoBrand(signal?: AbortSignal) {
    return wire.getVideoBrand(this.base, this.session(), signal);
  }
  saveVideoBrand(brand: VideoBrand) {
    return wire.saveVideoBrand(this.base, this.session(), brand);
  }
  appearance(signal?: AbortSignal) {
    return wire.getAppearance(this.base, this.session(), signal);
  }
  saveAppearance(choice: wire.AppearancePreference) {
    return wire.saveAppearance(this.base, this.session(), choice);
  }
  exportVideoProject(projectId: string, shape: VideoProjectExport['shape']) {
    return wire.exportVideoProject(this.base, this.session(), projectId, {
      shape,
    });
  }
  pendingApprovals(signal?: AbortSignal) {
    return wire.getPendingApprovals(this.base, this.session(), signal);
  }
  scheduledPosts(signal?: AbortSignal) {
    return wire.getScheduledPosts(this.base, this.session(), signal);
  }
  cancelScheduledPost(id: string) {
    return wire.cancelScheduledPost(this.base, this.session(), id);
  }
  editScheduledPost(id: string, edit: wire.XPostEdit) {
    return wire.editScheduledPost(this.base, this.session(), id, edit);
  }
  retryScheduledPost(id: string, withoutMedia: boolean) {
    return wire.retryScheduledPost(this.base, this.session(), id, {
      without_media: withoutMedia,
    });
  }
  monitorLogs(limit = 200, signal?: AbortSignal) {
    return wire.getMonitorLogs(this.base, this.session(), limit, signal);
  }
  systemDiagnosis(signal?: AbortSignal) {
    return wire.runSystemDiagnosis(this.base, this.session(), signal);
  }
  systemHealth(signal?: AbortSignal) {
    return wire.getSystemDiagnosis(this.base, this.session(), signal);
  }
  setHourlyConnectionChecks(enabled: boolean, signal?: AbortSignal) {
    return wire.saveSystemDiagnosisSettings(
      this.base,
      this.session(),
      { hourly_network_checks: enabled },
      signal,
    );
  }
  diagnosticsCopy(signal?: AbortSignal) {
    return wire.getDiagnosticsCopy(this.base, this.session(), signal);
  }
  installCount(signal?: AbortSignal) {
    return wire.getInstallCount(this.base, this.session(), signal);
  }
  chooseInstallCount(enabled: boolean, signal?: AbortSignal) {
    return wire.chooseInstallCount(
      this.base,
      this.session(),
      { enabled },
      signal,
    );
  }
  deleteCountedData(signal?: AbortSignal) {
    return wire.deleteCountedData(this.base, this.session(), signal);
  }
  updates(signal?: AbortSignal) {
    return wire.getUpdates(this.base, this.session(), signal);
  }
  updateCommand(command: wire.UpdateCommand, signal?: AbortSignal) {
    return wire.sendUpdateCommand(this.base, this.session(), command, signal);
  }
  migrationSources(signal?: AbortSignal) {
    return wire.getMigrationSources(this.base, this.session(), signal);
  }
  scanMigration(request: wire.MigrationScanRequest, signal?: AbortSignal) {
    return wire.scanMigration(this.base, this.session(), request, signal);
  }
  reviewMigration(
    request: wire.MigrationApplyReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewMigration(this.base, this.session(), request, signal);
  }
  applyMigration(command: wire.MigrationApplyCommand, signal?: AbortSignal) {
    return wire.applyMigration(this.base, this.session(), command, signal);
  }
  restoreMigrationKey(
    commandId: string,
    request: wire.MigrationKeyRestoreRequest,
    signal?: AbortSignal,
  ) {
    return wire.restoreMigrationKey(
      this.base,
      this.session(),
      commandId,
      request,
      signal,
    );
  }
  changeKeptKey(request: wire.KeptKeyRequest, signal?: AbortSignal) {
    return wire.changeKeptKey(this.base, this.session(), request, signal);
  }
  migrationReceipt(commandId: string, signal?: AbortSignal) {
    return wire.getMigrationReceipt(
      this.base,
      this.session(),
      commandId,
      signal,
    );
  }
  githubAccess(signal?: AbortSignal) {
    return wire.getGitHubAccess(this.base, this.session(), signal);
  }
  githubAccessCommand(command: wire.GitHubAccessCommand, signal?: AbortSignal) {
    return wire.sendGitHubAccessCommand(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  githubAccessReceipt(commandId: string, signal?: AbortSignal) {
    return wire.getGitHubAccessReceipt(
      this.base,
      this.session(),
      commandId,
      signal,
    );
  }
  accountAuth(
    account: 'google' | 'x' | 'microsoft' | 'github',
    signal?: AbortSignal,
  ) {
    return wire.getAccountAuth(this.base, this.session(), account, signal);
  }
  accountAuthCommand(
    account: 'google' | 'x' | 'microsoft' | 'github',
    command: wire.AccountAuthCommand,
    signal?: AbortSignal,
  ) {
    return wire.sendAccountAuthCommand(
      this.base,
      this.session(),
      account,
      command,
      signal,
    );
  }
  accountAuthReceipt(
    account: 'google' | 'x' | 'microsoft' | 'github',
    commandId: string,
    signal?: AbortSignal,
  ) {
    return wire.getAccountAuthReceipt(
      this.base,
      this.session(),
      account,
      commandId,
      signal,
    );
  }
  cancelAccountAuth(
    account: 'google' | 'x' | 'microsoft' | 'github',
    commandId: string,
    signal?: AbortSignal,
  ) {
    return wire.cancelAccountAuth(
      this.base,
      this.session(),
      account,
      commandId,
      signal,
    );
  }
  finishAccountAuthSignIn(
    account: 'google' | 'x' | 'microsoft' | 'github',
    commandId: string,
    address: string,
    signal?: AbortSignal,
  ) {
    return wire.finishAccountAuthSignIn(
      this.base,
      this.session(),
      account,
      commandId,
      { address },
      signal,
    );
  }
  onboarding(signal?: AbortSignal) {
    return wire.getOnboarding(this.base, this.session(), signal);
  }
  onboardingCommand(command: wire.OnboardingCommand, signal?: AbortSignal) {
    return wire.sendOnboardingCommand(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  localRuntime(signal?: AbortSignal) {
    return wire.getLocalRuntime(this.base, this.session(), signal);
  }
  localServers(signal?: AbortSignal) {
    return wire.getLocalServers(this.base, this.session(), signal);
  }
  connectLocalServer(
    body: wire.LocalServerConnectRequest,
    signal?: AbortSignal,
  ) {
    return wire.connectLocalServer(this.base, this.session(), body, signal);
  }
  localModelRuntime(signal?: AbortSignal) {
    return wire.getLocalModelRuntime(this.base, this.session(), signal);
  }
  installLocalModel(body: wire.LocalModelInstallRequest, signal?: AbortSignal) {
    return wire.installLocalModel(this.base, this.session(), body, signal);
  }
  stopLocalModelRuntime(signal?: AbortSignal) {
    return wire.stopLocalModelRuntime(this.base, this.session(), signal);
  }
  removeLocalModelRuntime(
    body: wire.LocalModelRemoveRequest,
    signal?: AbortSignal,
  ) {
    return wire.removeLocalModelRuntime(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  repairLocalModelRuntime(signal?: AbortSignal) {
    return wire.repairLocalModelRuntime(this.base, this.session(), signal);
  }
  knowledgeAtAGlance(signal?: AbortSignal) {
    return wire.getKnowledgeAtAGlance(this.base, this.session(), signal);
  }
  searchHealth(signal?: AbortSignal) {
    return wire.getSearchHealth(this.base, this.session(), signal);
  }
  settingsDownloads(signal?: AbortSignal) {
    return wire.getSettingsDownloads(this.base, this.session(), signal);
  }
  speechModels(signal?: AbortSignal) {
    return wire.getSpeechModels(this.base, this.session(), signal);
  }
  installSpeechModel(
    body: wire.SpeechModelInstallRequest,
    signal?: AbortSignal,
  ) {
    return wire.installSpeechModel(this.base, this.session(), body, signal);
  }
  stopSpeechModelDownload(signal?: AbortSignal) {
    return wire.stopSpeechModelDownload(this.base, this.session(), signal);
  }
  removeSpeechModel(body: wire.SpeechModelRemoveRequest, signal?: AbortSignal) {
    return wire.removeSpeechModel(this.base, this.session(), body, signal);
  }
  testChosenModel(signal?: AbortSignal) {
    return wire.testChosenModel(this.base, this.session(), signal);
  }
  checkProviderKey(body: wire.ProviderKeyCheckRequest, signal?: AbortSignal) {
    return wire.checkProviderKey(this.base, this.session(), body, signal);
  }
  reviewDreamRun(body: wire.DreamRunRequest, signal?: AbortSignal) {
    return wire.reviewDreamRun(this.base, this.session(), body, signal);
  }
  dreamRunReceipt(command: string, signal?: AbortSignal) {
    return wire.getDreamRunReceipt(this.base, this.session(), command, signal);
  }
  executeDreamRun(command: wire.DreamRunCommand, signal?: AbortSignal) {
    return wire.sendDreamRun(this.base, this.session(), command, signal);
  }
  reviewKnowledgeMaintenance(
    body: wire.KnowledgeMaintenanceRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewKnowledgeMaintenance(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  knowledgeMaintenanceReceipt(command: string, signal?: AbortSignal) {
    return wire.getKnowledgeMaintenanceReceipt(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  executeKnowledgeMaintenance(
    command: wire.KnowledgeMaintenanceCommand,
    signal?: AbortSignal,
  ) {
    return wire.sendKnowledgeMaintenance(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  undoKnowledgeForget(command: string, signal?: AbortSignal) {
    return wire.undoKnowledgeForget(this.base, this.session(), command, signal);
  }
  knowledgeForgetCopies(
    source: wire.KnowledgeForgetSource,
    signal?: AbortSignal,
  ) {
    return wire.getKnowledgeForgetCopies(
      this.base,
      this.session(),
      source,
      signal,
    );
  }
  knowledgeForgetCopy(command: string, signal?: AbortSignal) {
    return wire.getKnowledgeForgetCopy(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  deleteKnowledgeForgetCopy(command: string, signal?: AbortSignal) {
    return wire.deleteKnowledgeForgetCopy(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  knowledgeRelations(entity: string, cursor?: string, signal?: AbortSignal) {
    return wire.getKnowledgeRelations(
      this.base,
      this.session(),
      entity,
      cursor,
      signal,
    );
  }
  reviewKnowledgeRelation(
    body: wire.KnowledgeRelationReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewKnowledgeRelation(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  knowledgeRelationReceipt(command: string, signal?: AbortSignal) {
    return wire.getKnowledgeRelationReceipt(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  executeKnowledgeRelation(command: wire.Command, signal?: AbortSignal) {
    return wire.sendKnowledgeRelation(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  reviewKnowledge(body: wire.KnowledgeReviewRequest, signal?: AbortSignal) {
    return wire.reviewKnowledge(this.base, this.session(), body, signal);
  }
  knowledgeReceipt(command: string, signal?: AbortSignal) {
    return wire.getKnowledgeReceipt(this.base, this.session(), command, signal);
  }
  executeKnowledge(command: wire.Command, signal?: AbortSignal) {
    return wire.sendKnowledge(this.base, this.session(), command, signal);
  }
  wikiStatus(folderGrant?: string, signal?: AbortSignal) {
    return wire.getWikiStatus(this.base, this.session(), folderGrant, signal);
  }
  wikiCopies(signal?: AbortSignal) {
    return wire.getWikiCopies(this.base, this.session(), signal);
  }
  openWikiFolder(signal?: AbortSignal) {
    return wire.openWikiFolder(this.base, this.session(), signal);
  }
  deleteWikiKeptNote(note: string, signal?: AbortSignal) {
    return wire.deleteWikiKeptNote(this.base, this.session(), note, signal);
  }
  wikiArticles(folderGrant: string, cursor?: string, signal?: AbortSignal) {
    return wire.getWikiArticles(
      this.base,
      this.session(),
      folderGrant,
      cursor,
      signal,
    );
  }
  wikiArticle(folderGrant: string, article: string, signal?: AbortSignal) {
    return wire.getWikiArticle(
      this.base,
      this.session(),
      folderGrant,
      article,
      signal,
    );
  }
  reviewWiki(body: wire.WikiReviewRequest, signal?: AbortSignal) {
    return wire.reviewWiki(this.base, this.session(), body, signal);
  }
  wikiReceipt(folderGrant: string, command: string, signal?: AbortSignal) {
    return wire.getWikiReceipt(
      this.base,
      this.session(),
      folderGrant,
      command,
      signal,
    );
  }
  executeWiki(command: wire.Command, signal?: AbortSignal) {
    return wire.sendWiki(this.base, this.session(), command, signal);
  }
  channels(query: string, signal?: AbortSignal) {
    return wire.getChannels(this.base, this.session(), query, signal);
  }
  reviewChannel(body: wire.ChannelActionRequest, signal?: AbortSignal) {
    return wire.reviewChannel(this.base, this.session(), body, signal);
  }
  channelReceipt(channel: string, command: string, signal?: AbortSignal) {
    return wire.getChannelReceipt(
      this.base,
      this.session(),
      channel,
      command,
      signal,
    );
  }
  executeChannel(command: wire.Command, signal?: AbortSignal) {
    return wire.sendChannel(this.base, this.session(), command, signal);
  }
  channelLink(channel: string, signal?: AbortSignal) {
    return wire.getChannelLink(this.base, this.session(), channel, signal);
  }
  plugins(
    query: string,
    source: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getPlugins(
      this.base,
      this.session(),
      query,
      source,
      cursor,
      signal,
    );
  }
  plugin(plugin: string, signal?: AbortSignal) {
    return wire.getPlugin(this.base, this.session(), plugin, signal);
  }
  reviewPlugin(
    plugin: string,
    body: wire.PluginReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewPlugin(this.base, this.session(), plugin, body, signal);
  }
  executePlugin(plugin: string, command: wire.Command, signal?: AbortSignal) {
    return wire.sendPlugin(this.base, this.session(), plugin, command, signal);
  }
  skills(
    query: string,
    source?: string,
    cursor?: string,
    filter?: string,
    sort?: string,
    signal?: AbortSignal,
  ) {
    return wire.getSkills(
      this.base,
      this.session(),
      query,
      source,
      cursor,
      filter,
      sort,
      signal,
    );
  }
  skill(skill: string, signal?: AbortSignal) {
    return wire.getSkill(this.base, this.session(), skill, signal);
  }
  skillProposals(signal?: AbortSignal) {
    return wire.getSkillProposals(this.base, this.session(), signal);
  }
  reviewSkill(body: wire.SkillReviewRequest, signal?: AbortSignal) {
    return wire.reviewSkill(this.base, this.session(), body, signal);
  }
  skillReceipt(command: string, signal?: AbortSignal) {
    return wire.getSkillReceipt(this.base, this.session(), command, signal);
  }
  executeSkill(command: wire.Command, signal?: AbortSignal) {
    return wire.sendSkill(this.base, this.session(), command, signal);
  }
  goals(
    conversation: string,
    query: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getGoals(
      this.base,
      this.session(),
      conversation,
      query,
      cursor,
      signal,
    );
  }
  goal(conversation: string, goal: string, signal?: AbortSignal) {
    return wire.getGoal(this.base, this.session(), conversation, goal, signal);
  }
  reviewGoal(
    conversation: string,
    body: wire.GoalCommandPayload,
    signal?: AbortSignal,
  ) {
    return wire.reviewGoal(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  goalReceipt(conversation: string, command: string, signal?: AbortSignal) {
    return wire.getGoalReceipt(
      this.base,
      this.session(),
      conversation,
      command,
      signal,
    );
  }
  executeGoal(
    conversation: string,
    command: wire.Command,
    signal?: AbortSignal,
  ) {
    return wire.sendGoal(
      this.base,
      this.session(),
      conversation,
      command,
      signal,
    );
  }
  profiles(
    query: string,
    scope?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getProfiles(
      this.base,
      this.session(),
      query,
      scope,
      cursor,
      signal,
    );
  }
  profile(profile: string, signal?: AbortSignal) {
    return wire.getProfile(this.base, this.session(), profile, signal);
  }
  profileInstructions(profile: string, signal?: AbortSignal) {
    return wire.getProfileInstructions(
      this.base,
      this.session(),
      profile,
      signal,
    );
  }
  reviewProfile(body: wire.ProfileCommandPayload, signal?: AbortSignal) {
    return wire.reviewProfile(this.base, this.session(), body, signal);
  }
  profileReceipt(profile: string, command: string, signal?: AbortSignal) {
    return wire.getProfileReceipt(
      this.base,
      this.session(),
      profile,
      command,
      signal,
    );
  }
  executeProfile(command: wire.Command, signal?: AbortSignal) {
    return wire.sendProfile(this.base, this.session(), command, signal);
  }
  subscriptionAccounts(signal?: AbortSignal) {
    return wire.getSubscriptionAccounts(this.base, this.session(), signal);
  }
  mcpPolicy(
    server: string | null,
    query: string,
    cursor?: string,
    signal?: AbortSignal,
    target?: wire.McpTarget,
  ) {
    return wire.getMcpPolicy(
      this.base,
      this.session(),
      server,
      query,
      cursor,
      signal,
      target,
    );
  }
  documentQueue(
    kind: string,
    batch?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getDocumentQueue(
      this.base,
      this.session(),
      kind,
      batch,
      cursor,
      signal,
    );
  }
  reviewDocumentControl(
    body: wire.DocumentControlReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewDocumentControl(this.base, this.session(), body, signal);
  }
  executeDocumentControl(body: wire.Command, signal?: AbortSignal) {
    return wire.executeDocumentControl(this.base, this.session(), body, signal);
  }
  documentControlReceipt(command: string, signal?: AbortSignal) {
    return wire.getDocumentControlReceipt(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  reviewDocumentUpload(
    files: wire.DocumentUploadReviewRequest['files'],
    signal?: AbortSignal,
  ) {
    return wire.reviewDocumentUpload(
      this.base,
      this.session(),
      { files },
      signal,
    );
  }
  uploadDocuments(
    command: wire.Command,
    files: readonly File[],
    signal?: AbortSignal,
  ) {
    return wire.uploadDocuments(
      this.base,
      this.session(),
      command,
      files,
      signal,
    );
  }
  documentUploadReceipt(command: string, signal?: AbortSignal) {
    return wire.getDocumentUploadReceipt(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  reviewDocumentProcessing(
    conversation: string,
    body: wire.DocumentProcessingReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewDocumentProcessing(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  executeDocumentProcessing(
    conversation: string,
    command: wire.Command,
    signal?: AbortSignal,
  ) {
    return wire.executeDocumentProcessing(
      this.base,
      this.session(),
      conversation,
      command,
      signal,
    );
  }
  documentProcessingReceipt(
    conversation: string,
    command: string,
    signal?: AbortSignal,
  ) {
    return wire.getDocumentProcessingReceipt(
      this.base,
      this.session(),
      conversation,
      command,
      signal,
    );
  }
  reviewDocumentKeep(
    conversation: string,
    body: wire.DocumentKeepReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewDocumentKeep(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  executeDocumentKeep(
    conversation: string,
    command: wire.Command,
    signal?: AbortSignal,
  ) {
    return wire.executeDocumentKeep(
      this.base,
      this.session(),
      conversation,
      command,
      signal,
    );
  }
  documentKeepReceipt(
    conversation: string,
    command: string,
    signal?: AbortSignal,
  ) {
    return wire.getDocumentKeepReceipt(
      this.base,
      this.session(),
      conversation,
      command,
      signal,
    );
  }
  runtimeInstallation(runtime: string, signal?: AbortSignal) {
    return wire.getRuntimeInstallation(
      this.base,
      this.session(),
      runtime,
      signal,
    );
  }
  reviewRuntimeInstallation(
    body: wire.RuntimeInstallationReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewRuntimeInstallation(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  executeRuntimeInstallation(body: wire.Command, signal?: AbortSignal) {
    return wire.executeRuntimeInstallation(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  runtimeInstallationReceipt(
    runtime: string,
    command: string,
    signal?: AbortSignal,
  ) {
    return wire.getRuntimeInstallationReceipt(
      this.base,
      this.session(),
      runtime,
      command,
      signal,
    );
  }
  reviewMcpPolicy(body: wire.McpPolicyRequest, signal?: AbortSignal) {
    return wire.reviewMcpPolicy(this.base, this.session(), body, signal);
  }
  mcpChat(signal?: AbortSignal) {
    return wire.getMcpChat(this.base, this.session(), signal);
  }
  reviewMcpChat(body: wire.McpChatReviewRequest, signal?: AbortSignal) {
    return wire.reviewMcpChat(this.base, this.session(), body, signal);
  }
  reviewDocumentRemoval(document: string | null, signal?: AbortSignal) {
    return wire.reviewDocumentRemoval(
      this.base,
      this.session(),
      document,
      signal,
    );
  }
  reviewDocumentRemovalRetry(command: string, signal?: AbortSignal) {
    return wire.reviewDocumentRemovalRetry(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  documentRemovalReceipt(command: string, signal?: AbortSignal) {
    return wire.getDocumentRemovalReceipt(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  executeDocumentRemoval(command: wire.Command, signal?: AbortSignal) {
    return wire.sendDocumentRemoval(this.base, this.session(), command, signal);
  }
  buddy(conversation: string, signal?: AbortSignal) {
    return wire.getBuddy(this.base, this.session(), conversation, signal);
  }
  globalBuddy(signal?: AbortSignal) {
    return wire.getGlobalBuddy(this.base, this.session(), signal);
  }
  globalBuddyPacks(cursor?: string, signal?: AbortSignal) {
    return wire.getGlobalBuddyPacks(this.base, this.session(), cursor, signal);
  }
  globalBuddyPack(pack: string, signal?: AbortSignal) {
    return wire.getGlobalBuddyPack(this.base, this.session(), pack, signal);
  }
  globalBuddyMedia(
    pack: string,
    asset: string,
    revision: string,
    signal?: AbortSignal,
  ) {
    return wire.getGlobalBuddyMedia(
      this.base,
      this.session(),
      pack,
      asset,
      revision,
      signal,
    );
  }
  buddyPacks(conversation: string, cursor?: string, signal?: AbortSignal) {
    return wire.getBuddyPacks(
      this.base,
      this.session(),
      conversation,
      cursor,
      signal,
    );
  }
  buddyPack(conversation: string, pack: string, signal?: AbortSignal) {
    return wire.getBuddyPack(
      this.base,
      this.session(),
      conversation,
      pack,
      signal,
    );
  }
  buddyMedia(
    conversation: string,
    pack: string,
    asset: string,
    revision: string,
    signal?: AbortSignal,
  ) {
    return wire.getBuddyMedia(
      this.base,
      this.session(),
      conversation,
      pack,
      asset,
      revision,
      signal,
    );
  }
  reviewBuddy(
    conversation: string,
    body: wire.BuddyHatchRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewBuddy(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  buddyReceipt(conversation: string, command: string, signal?: AbortSignal) {
    return wire.getBuddyReceipt(
      this.base,
      this.session(),
      conversation,
      command,
      signal,
    );
  }
  executeBuddy(
    conversation: string,
    command: wire.Command,
    signal?: AbortSignal,
  ) {
    return wire.sendBuddy(
      this.base,
      this.session(),
      conversation,
      command,
      signal,
    );
  }
  subscriptionProbes(signal?: AbortSignal) {
    return wire.getSubscriptionProbes(this.base, this.session(), signal);
  }
  reviewSubscriptionProbe(
    body: wire.SubscriptionProbeRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewSubscriptionProbe(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  applySubscriptionProbe(command: wire.Command, signal?: AbortSignal) {
    const proof = this.session();
    this.subscriptionProof = proof;
    return wire.sendSubscriptionProbe(this.base, proof, command, signal);
  }
  subscriptionProbeStatus(command: string, signal?: AbortSignal) {
    return wire.getSubscriptionProbeStatus(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  cancelSubscriptionProbe(command: string, signal?: AbortSignal) {
    return wire.cancelSubscriptionProbe(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  subscriptionProbeReceipt(command: string, signal?: AbortSignal) {
    return wire.getSubscriptionProbeReceipt(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  subscriptionOptions(signal?: AbortSignal) {
    return wire.getSubscriptionOptions(this.base, this.session(), signal);
  }
  reviewSubscriptionOptions(
    body: wire.SubscriptionOptionsRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewSubscriptionOptions(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  subscriptionOptionsReceipt(command: string, signal?: AbortSignal) {
    return wire.getSubscriptionOptionsReceipt(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  applySubscriptionOptions(command: wire.Command, signal?: AbortSignal) {
    return wire.sendSubscriptionOptions(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  startOpenRouterSignIn(signal?: AbortSignal) {
    return wire.startOpenRouterSignIn(this.base, this.session(), signal);
  }
  openRouterSignIn(flow: string, signal?: AbortSignal) {
    return wire.getOpenRouterSignIn(this.base, this.session(), flow, signal);
  }
  cancelOpenRouterSignIn(flow: string, signal?: AbortSignal) {
    return wire.cancelOpenRouterSignIn(this.base, this.session(), flow, signal);
  }
  startTraceEngineSignIn(signal?: AbortSignal) {
    return wire.startTraceEngineSignIn(this.base, this.session(), signal);
  }
  traceEngineSignIn(flow: string, signal?: AbortSignal) {
    return wire.getTraceEngineSignIn(this.base, this.session(), flow, signal);
  }
  cancelTraceEngineSignIn(flow: string, signal?: AbortSignal) {
    return wire.cancelTraceEngineSignIn(
      this.base,
      this.session(),
      flow,
      signal,
    );
  }
  cancelSubscriptionStart(command: string, signal?: AbortSignal) {
    return wire.cancelSubscriptionStart(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  reviewSubscriptionAction(
    body: wire.SubscriptionActionRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewSubscriptionAction(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  subscriptionFlow(flow: string, epoch: string, signal?: AbortSignal) {
    return wire.getSubscriptionFlow(
      this.base,
      this.session(),
      flow,
      epoch,
      signal,
    );
  }
  subscriptionReceipt(provider: string, command: string, signal?: AbortSignal) {
    return wire.getSubscriptionReceipt(
      this.base,
      this.session(),
      provider,
      command,
      signal,
    );
  }
  subscriptionAction(command: wire.Command, signal?: AbortSignal) {
    const proof = this.session();
    if (command.type === 'provider.subscription.start')
      this.subscriptionProof = proof;
    return wire.sendSubscriptionAction(this.base, proof, command, signal);
  }
  revokeSubscriptionFlows(signal?: AbortSignal) {
    return wire.revokeSubscriptionFlows(this.base, this.session(), signal);
  }
  integrationSources(signal?: AbortSignal) {
    return wire.getIntegrationSources(this.base, this.session(), signal);
  }
  updateIntegrationSource(source: string, signal?: AbortSignal) {
    return wire.updateIntegrationSource(
      this.base,
      this.session(),
      source,
      signal,
    );
  }
  workflowTemplates(signal?: AbortSignal) {
    return wire.getWorkflowTemplates(this.base, this.session(), signal);
  }
  useWorkflowTemplate(template: string, signal?: AbortSignal) {
    return wire.useWorkflowTemplate(
      this.base,
      this.session(),
      template,
      signal,
    );
  }
  setIntegrationSourceOptIn(source: string, on: boolean, signal?: AbortSignal) {
    return wire.setIntegrationSourceOptIn(
      this.base,
      this.session(),
      source,
      { on },
      signal,
    );
  }
  catalogSchedule(signal?: AbortSignal) {
    return wire.getCatalogSchedule(this.base, this.session(), signal);
  }
  setCatalogSchedule(body: wire.CatalogSchedule, signal?: AbortSignal) {
    return wire.setCatalogSchedule(this.base, this.session(), body, signal);
  }
  integrationApps(query: string, signal?: AbortSignal) {
    return wire.getApps(this.base, this.session(), { query }, signal);
  }
  integrationIcons(icons: string[], signal?: AbortSignal) {
    return wire.readAppIcons(this.base, this.session(), icons, signal);
  }
  renderAppView(conversation: string, callId: string, signal?: AbortSignal) {
    return wire.renderAppView(
      this.base,
      this.session(),
      conversation,
      { call_id: callId },
      signal,
    );
  }
  callAppViewTool(
    render: string,
    body: import('./types').AppViewToolCall,
    signal?: AbortSignal,
  ) {
    return wire.callAppViewTool(
      this.base,
      this.session(),
      render,
      body,
      signal,
    );
  }
  appViewSettings(signal?: AbortSignal) {
    return wire.getAppViewSettings(this.base, this.session(), signal);
  }
  setAppViewSettings(
    body: import('./types').AppViewSettings,
    signal?: AbortSignal,
  ) {
    return wire.setAppViewSettings(this.base, this.session(), body, signal);
  }
  setAppViewAppSetting(
    body: import('./types').AppViewAppSetting,
    signal?: AbortSignal,
  ) {
    return wire.setAppViewAppSetting(this.base, this.session(), body, signal);
  }
  integrationItems(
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
  ) {
    return wire.getIntegrationItems(this.base, this.session(), options, signal);
  }
  searchIntegrationItems(
    body: wire.IntegrationSearchRequest,
    signal?: AbortSignal,
  ) {
    return wire.searchIntegrationItems(this.base, this.session(), body, signal);
  }
  resolveIntegration(
    body: wire.IntegrationResolveRequest,
    signal?: AbortSignal,
  ) {
    return wire.resolveIntegrationReference(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  settleIntegration(body: wire.IntegrationSettleRequest, signal?: AbortSignal) {
    return wire.settleIntegrationItem(this.base, this.session(), body, signal);
  }
  stopIntegration(body: wire.IntegrationSettleRequest, signal?: AbortSignal) {
    return wire.stopIntegrationItem(this.base, this.session(), body, signal);
  }
  uploadIntegration(file: Blob, name: string, signal?: AbortSignal) {
    return wire.uploadIntegrationFile(
      this.base,
      this.session(),
      file,
      name,
      signal,
    );
  }
  integrationDetail(
    options: { item_id: string; revision?: string },
    signal?: AbortSignal,
  ) {
    return wire.getIntegrationDetail(
      this.base,
      this.session(),
      options,
      signal,
    );
  }
  reviewInstallPlan(body: wire.PlanReviewRequest, signal?: AbortSignal) {
    return wire.reviewInstallPlan(this.base, this.session(), body, signal);
  }
  startInstallPlan(body: wire.PlanStartRequest, signal?: AbortSignal) {
    return wire.startInstallPlan(this.base, this.session(), body, signal);
  }
  installPlan(plan: string, signal?: AbortSignal) {
    return wire.getInstallPlan(this.base, this.session(), plan, signal);
  }
  continueInstallPlan(
    plan: string,
    body: wire.PlanContinueRequest,
    signal?: AbortSignal,
  ) {
    return wire.continueInstallPlan(
      this.base,
      this.session(),
      plan,
      body,
      signal,
    );
  }
  cancelInstallPlan(plan: string, signal?: AbortSignal) {
    return wire.cancelInstallPlan(this.base, this.session(), plan, signal);
  }
  finishInstallPlanSignIn(
    plan: string,
    body: wire.PlanSignInRequest,
    signal?: AbortSignal,
  ) {
    return wire.finishInstallPlanSignIn(
      this.base,
      this.session(),
      plan,
      body,
      signal,
    );
  }
  mcpConfiguration(
    query: string,
    cursor?: string,
    signal?: AbortSignal,
    target?: wire.McpTarget,
  ) {
    return wire.getMcpConfiguration(
      this.base,
      this.session(),
      query,
      cursor,
      signal,
      target,
    );
  }
  reviewMcpConfiguration(
    body: wire.McpConfigurationReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewMcpConfiguration(this.base, this.session(), body, signal);
  }
  reviewDefaultModel(
    body: wire.DefaultModelReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewDefaultModel(this.base, this.session(), body, signal);
  }
  defaultModelReceipt(command: string, signal?: AbortSignal) {
    return wire.getDefaultModelReceipt(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  providerSettings(provider: string, signal?: AbortSignal) {
    return wire.getProviderSettings(
      this.base,
      this.session(),
      provider,
      signal,
    );
  }
  providerConfiguration(query = '', cursor?: string, signal?: AbortSignal) {
    return wire.getProviderConfiguration(
      this.base,
      this.session(),
      query,
      cursor,
      signal,
    );
  }
  reviewProviderConfiguration(
    body: wire.ProviderConfigurationReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewProviderConfiguration(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  providerConfigurationReceipt(command: string, signal?: AbortSignal) {
    return wire.getProviderConfigurationReceipt(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  reviewProviderSettings(
    provider: string,
    body: wire.ProviderSettingsReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewProviderSettings(
      this.base,
      this.session(),
      provider,
      body,
      signal,
    );
  }
  providerSettingsReceipt(
    provider: string,
    command: string,
    signal?: AbortSignal,
  ) {
    return wire.getProviderSettingsReceipt(
      this.base,
      this.session(),
      provider,
      command,
      signal,
    );
  }
  artifactReviewDraft(
    conversation: string,
    binding: string,
    body: wire.ArtifactReviewDraftRequest,
    signal?: AbortSignal,
  ) {
    return wire.getArtifactReviewDraft(
      this.base,
      this.session(),
      conversation,
      binding,
      body,
      signal,
    );
  }
  reviewArtifactPreset(
    conversation: string,
    binding: string,
    body: wire.ArtifactPresetReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewArtifactPreset(
      this.base,
      this.session(),
      conversation,
      binding,
      body,
      signal,
    );
  }
  async stageArtifactUpload(
    conversation: string,
    file: File,
    commandId: string,
    signal?: AbortSignal,
  ) {
    if (file.size < 1 || file.size > ATTACHMENT_LIMITS.fileBytes)
      throw { code: 'payload_too_large' };
    const proof = this.session();
    signal?.throwIfAborted();
    const sha256 = await sha256Hex(await file.arrayBuffer());
    const upload = await wire.beginUpload(
      this.base,
      proof,
      {
        conversation_id: conversation,
        name: file.name,
        size_bytes: file.size,
        sha256,
        batch_id: commandId,
      },
      signal,
    );
    try {
      for (let offset = 0; offset < file.size; offset += 1048576)
        await wire.uploadChunk(
          this.base,
          proof,
          upload.upload_id,
          offset,
          file.slice(offset, offset + 1048576),
          signal,
        );
      signal?.throwIfAborted();
      return { upload_id: upload.upload_id, sha256, size_bytes: file.size };
    } catch (error) {
      await wire
        .cancelUpload(this.base, proof, upload.upload_id)
        .catch(() => undefined);
      throw error;
    }
  }
  startTalk(conversation: string, body: wire.TalkStart, signal?: AbortSignal) {
    return wire.startTalk(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  startRealtime(
    conversation: string,
    body: wire.TalkStart,
    signal?: AbortSignal,
  ) {
    return wire.startRealtime(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  stopTalk(handle: wire.DictationHandle, signal?: AbortSignal) {
    return wire.stopTalk(this.base, this.session(), handle, signal);
  }
  talkTicket(handle: wire.DictationHandle, signal?: AbortSignal) {
    return wire.talkTicket(this.base, this.session(), handle, signal);
  }
  wakeTicket(signal?: AbortSignal) {
    return wire.wakeTicket(this.base, this.session(), signal);
  }
  openVoiceSocket() {
    // Same origin as every other request; the session cookie authenticates it.
    const url = new URL(
      `${this.base}/api/v1/voice/stream`,
      window.location.href,
    );
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    const socket = new WebSocket(url);
    socket.binaryType = 'arraybuffer';
    return socket;
  }
  stopRealtime(handle: wire.DictationHandle, signal?: AbortSignal) {
    return wire.stopRealtime(this.base, this.session(), handle, signal);
  }
  realtimeTicket(handle: wire.DictationHandle, signal?: AbortSignal) {
    return wire.talkTicket(
      this.base,
      this.session(),
      handle,
      signal,
      'realtime',
    );
  }
  openLiveSocket() {
    // Same origin as every other request; the session cookie authenticates it.
    const url = new URL(`${this.base}/api/v1/voice/live`, window.location.href);
    url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
    const socket = new WebSocket(url);
    socket.binaryType = 'arraybuffer';
    return socket;
  }
  speechTest(signal?: AbortSignal) {
    return wire.speechTest(this.base, this.session(), signal);
  }
  readAloud(
    conversationId: string,
    messageId: string,
    part: number,
    signal?: AbortSignal,
  ) {
    return wire.readAloud(
      this.base,
      this.session(),
      conversationId,
      messageId,
      part,
      signal,
    );
  }
  realtimeExchange(
    handle: wire.DictationHandle,
    sdp: string,
    signal?: AbortSignal,
  ) {
    return wire.realtimeExchange(
      this.base,
      this.session(),
      handle,
      sdp,
      signal,
    );
  }
  startDictation(
    conversation: string,
    requestId: string,
    signal?: AbortSignal,
  ) {
    return wire.startDictation(
      this.base,
      this.session(),
      conversation,
      requestId,
      signal,
    );
  }
  transcribeDictation(
    handle: wire.DictationHandle,
    utterance: string,
    audio: Blob,
    signal?: AbortSignal,
  ) {
    return wire.transcribeDictation(
      this.base,
      this.session(),
      handle,
      utterance,
      audio,
      signal,
    );
  }
  stopDictation(handle: wire.DictationHandle, signal?: AbortSignal) {
    return wire.stopDictation(this.base, this.session(), handle, signal);
  }
  messageText(
    conversation: string,
    message: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getMessageText(
      this.base,
      this.session(),
      conversation,
      message,
      cursor,
      signal,
    );
  }
  getConversation(id: string, signal?: AbortSignal) {
    return wire.getConversation(this.base, this.session(), id, signal);
  }
  openConversation(id: string, signal?: AbortSignal) {
    return wire.openConversation(this.base, this.session(), id, signal);
  }
  search(
    text: string,
    conversation?: string,
    cursor?: string,
    project?: string,
    signal?: AbortSignal,
  ) {
    return wire.searchLibrary(
      this.base,
      this.session(),
      text,
      conversation,
      cursor,
      project || undefined,
      signal,
    );
  }
  history(
    conversation: string,
    message?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getHistory(
      this.base,
      this.session(),
      conversation,
      message,
      cursor,
      signal,
    );
  }
  workspace(conversation: string, signal?: AbortSignal) {
    return wire.getWorkspace(this.base, this.session(), conversation, signal);
  }
  composer(
    conversation: string,
    body: wire.ConversationComposerQuery,
    signal?: AbortSignal,
  ) {
    return wire.queryComposer(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  attachmentFit(
    conversation: string,
    body: wire.AttachmentFitRequest,
    signal?: AbortSignal,
  ) {
    return wire.fitAttachments(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  composerCommand(
    conversation: string,
    body: wire.SlashCommandRead,
    signal?: AbortSignal,
  ) {
    return wire.readComposerCommand(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  undoSettingChange(
    conversation: string,
    body: wire.SettingChangeUndoRequest,
    signal?: AbortSignal,
  ) {
    return wire.undoSettingChange(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  usedMemories(conversation: string, message_id: string, signal?: AbortSignal) {
    return wire.getUsedMemories(
      this.base,
      this.session(),
      conversation,
      message_id,
      signal,
    );
  }
  holdUsedMemoryForReview(
    conversation: string,
    body: wire.UsedMemoryHoldRequest,
    signal?: AbortSignal,
  ) {
    return wire.holdUsedMemoryForReview(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  undoHoldUsedMemory(
    conversation: string,
    body: wire.UsedMemoryHoldRequest,
    signal?: AbortSignal,
  ) {
    return wire.undoHoldUsedMemory(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  planChatFileDelete(
    conversation: string,
    body: wire.ChatFileRef,
    signal?: AbortSignal,
  ) {
    return wire.planChatFileDelete(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  deleteChatFile(
    conversation: string,
    body: wire.ChatFileRef,
    signal?: AbortSignal,
  ) {
    return wire.deleteChatFile(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  undoChatFileDelete(
    conversation: string,
    body: wire.ChatFileUndo,
    signal?: AbortSignal,
  ) {
    return wire.undoChatFileDelete(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  deletedFile(hold: string, signal?: AbortSignal) {
    return wire.getDeletedFile(this.base, this.session(), hold, signal);
  }
  forgetSavedMemory(
    conversation: string,
    body: wire.SavedMemoryForgetRequest,
    signal?: AbortSignal,
  ) {
    return wire.forgetSavedMemory(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  restoreSavedMemory(
    conversation: string,
    body: wire.SavedMemoryUndoRequest,
    signal?: AbortSignal,
  ) {
    return wire.restoreSavedMemory(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  guidePage(route: string, signal?: AbortSignal) {
    return wire.getGuidePage(this.base, this.session(), route, signal);
  }
  draft(conversation: string, signal?: AbortSignal) {
    return wire.getDraft(this.base, this.session(), conversation, signal);
  }
  delegatedActivity(
    conversation: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getDelegatedActivity(
      this.base,
      this.session(),
      conversation,
      cursor,
      signal,
    );
  }
  delegatedRun(conversation: string, run: string, signal?: AbortSignal) {
    return wire.getDelegatedRun(
      this.base,
      this.session(),
      conversation,
      run,
      signal,
    );
  }
  queue(
    conversation: string,
    generation?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getQueue(
      this.base,
      this.session(),
      conversation,
      generation,
      cursor,
      signal,
    );
  }
  waitingMessages(conversation: string, signal?: AbortSignal) {
    return wire.getWaitingMessages(
      this.base,
      this.session(),
      conversation,
      signal,
    );
  }
  steering(
    conversation: string,
    generation?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getSteering(
      this.base,
      this.session(),
      conversation,
      generation,
      cursor,
      signal,
    );
  }
  saveDraft(conversation: string, body: wire.DraftSave, signal?: AbortSignal) {
    return wire.saveDraft(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  handOverDraft(
    conversation: string,
    body: wire.DraftHandoverRequest,
    signal?: AbortSignal,
  ) {
    return wire.handOverDraft(
      this.base,
      this.session(),
      conversation,
      body,
      signal,
    );
  }
  library(
    kind: 'artifact' | 'workspace',
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getResourceLibrary(
      this.base,
      this.session(),
      kind,
      cursor,
      signal,
    );
  }
  deckSetup(signal?: AbortSignal) {
    return wire.getDeckSetup(this.base, this.session(), signal);
  }
  providerStatus(signal?: AbortSignal) {
    return wire.getProviderStatus(this.base, this.session(), signal);
  }
  liveProviderStatus(signal?: AbortSignal) {
    return wire.getLiveProviderStatus(this.base, this.session(), signal);
  }
  refreshLiveProvider(provider: string, signal?: AbortSignal) {
    return wire.refreshLiveProvider(
      this.base,
      this.session(),
      provider,
      signal,
    );
  }
  liveProviderRefresh(signal?: AbortSignal) {
    return wire.getLiveProviderRefresh(this.base, this.session(), signal);
  }
  testLiveProviderRuntime(provider: string, signal?: AbortSignal) {
    return wire.testLiveProviderRuntime(
      this.base,
      this.session(),
      provider,
      signal,
    );
  }
  claudeCodeInstall(signal?: AbortSignal) {
    return wire.getClaudeCodeInstall(this.base, this.session(), signal);
  }
  installClaudeCode(update: boolean, signal?: AbortSignal) {
    return wire.installClaudeCode(
      this.base,
      this.session(),
      { update },
      signal,
    );
  }
  openClaudeSignIn(
    cols: number,
    rows: number,
    switchAccount: boolean,
    signal?: AbortSignal,
  ) {
    return wire.openClaudeSignIn(
      this.base,
      this.session(),
      { cols, rows, switch_account: switchAccount },
      signal,
    );
  }
  readClaudeSignIn(signIn: string, cursor: number, signal?: AbortSignal) {
    return wire.readClaudeSignIn(
      this.base,
      this.session(),
      signIn,
      cursor,
      signal,
    );
  }
  writeClaudeSignIn(signIn: string, data: string, signal?: AbortSignal) {
    return wire.writeClaudeSignIn(
      this.base,
      this.session(),
      signIn,
      { data },
      signal,
    );
  }
  resizeClaudeSignIn(
    signIn: string,
    cols: number,
    rows: number,
    signal?: AbortSignal,
  ) {
    return wire.resizeClaudeSignIn(
      this.base,
      this.session(),
      signIn,
      { cols, rows },
      signal,
    );
  }
  closeClaudeSignIn(signIn: string, signal?: AbortSignal) {
    return wire.closeClaudeSignIn(this.base, this.session(), signIn, signal);
  }
  savedEntities(
    query = '',
    entityType?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getSavedEntities(
      this.base,
      this.session(),
      query,
      entityType,
      undefined,
      undefined,
      undefined,
      25,
      cursor,
      signal,
    );
  }
  knowledgeEntities(
    query = '',
    entityType?: string,
    status?: string,
    source?: string,
    tier?: string,
    cursor?: string,
    signal?: AbortSignal,
    project = '',
  ) {
    return wire.getSavedEntities(
      this.base,
      this.session(),
      query,
      entityType,
      status,
      source,
      tier,
      25,
      cursor,
      signal,
      project,
    );
  }
  savedDocuments(
    query = '',
    status?: string,
    cursor?: string,
    signal?: AbortSignal,
    project = '',
  ) {
    return wire.getSavedDocuments(
      this.base,
      this.session(),
      query,
      status,
      cursor,
      signal,
      project,
    );
  }
  documentPassage(
    documentId: string,
    at: { page?: number; part?: number },
    signal?: AbortSignal,
  ) {
    return wire.getDocumentPassage(
      this.base,
      this.session(),
      documentId,
      at,
      signal,
    );
  }
  documentDetail(
    documentId: string,
    sectionsCursor?: string,
    factsCursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getDocumentDetail(
      this.base,
      this.session(),
      documentId,
      sectionsCursor,
      factsCursor,
      signal,
    );
  }
  cachedTools(
    source?: wire.ToolCatalogPage['items'][number]['source'],
    query = '',
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getCachedTools(
      this.base,
      this.session(),
      source,
      query,
      cursor,
      signal,
    );
  }
  settingsSnapshot(signal?: AbortSignal) {
    return wire.getSettingsSnapshot(this.base, this.session(), signal);
  }
  trackerEntries(trackerId: string, signal?: AbortSignal) {
    return wire.getTrackerEntries(this.base, this.session(), trackerId, signal);
  }
  reviewSettingsMutation(
    body: wire.SettingsMutationRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewSettingsMutation(this.base, this.session(), body, signal);
  }
  settingsMutationReceipt(command: string, signal?: AbortSignal) {
    return wire.getSettingsMutationReceipt(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  executeSettingsMutation(
    command: wire.SettingsMutationCommand,
    signal?: AbortSignal,
  ) {
    return wire.sendSettingsMutation(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  savedTasks(
    query = '',
    enabled?: boolean,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getSavedTasks(
      this.base,
      this.session(),
      query,
      enabled,
      cursor,
      signal,
    );
  }
  taskDeliveryDefaults(signal?: AbortSignal) {
    return wire.getTaskDeliveryDefaults(this.base, this.session(), signal);
  }
  taskEditor(task: string, signal?: AbortSignal) {
    return wire.getTaskEditor(this.base, this.session(), task, signal);
  }
  taskSettings(task: string, signal?: AbortSignal) {
    return wire.getTaskSettings(this.base, this.session(), task, signal);
  }
  workspaceProcesses(
    conversation: string,
    binding: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceProcesses(
      this.base,
      this.session(),
      conversation,
      binding,
      signal,
    );
  }
  workspaceProcessRecovery(
    conversation: string,
    binding: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceProcessRecovery(
      this.base,
      this.session(),
      conversation,
      binding,
      cursor,
      signal,
    );
  }
  workspaceProcessOutput(
    conversation: string,
    binding: string,
    process: string,
    cursor: number,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceProcessOutput(
      this.base,
      this.session(),
      conversation,
      binding,
      process,
      cursor,
      signal,
    );
  }
  reviewWorkspaceProcess(
    conversation: string,
    binding: string,
    body: wire.WorkspaceProcessReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewWorkspaceProcess(
      this.base,
      this.session(),
      conversation,
      binding,
      body,
      signal,
    );
  }
  reviewTaskSettings(
    task: string,
    fields: wire.TaskSettingsFields,
    signal?: AbortSignal,
  ) {
    return wire.reviewTaskSettings(
      this.base,
      this.session(),
      task,
      fields,
      signal,
    );
  }
  downloadTaskWebhook(task: string, revision: string, signal?: AbortSignal) {
    return wire.downloadTaskWebhook(
      this.base,
      this.session(),
      task,
      revision,
      signal,
    );
  }
  workspaceImports(
    conversation: string,
    binding: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceImports(
      this.base,
      this.session(),
      conversation,
      binding,
      cursor,
      signal,
    );
  }
  developerRepository(
    conversation: string,
    binding: string,
    signal?: AbortSignal,
  ) {
    return wire.getDeveloperRepository(
      this.base,
      this.session(),
      conversation,
      binding,
      signal,
    );
  }
  customTools(conversation: string, binding: string, signal?: AbortSignal) {
    return wire.getCustomTools(
      this.base,
      this.session(),
      conversation,
      binding,
      signal,
    );
  }
  customToolLibrary(signal?: AbortSignal) {
    return wire.getCustomToolLibrary(this.base, this.session(), signal);
  }
  customToolLibraryReceipt(command: string, signal?: AbortSignal) {
    return wire.getCustomToolLibraryReceipt(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  executeCustomToolLibrary(
    command: wire.CustomToolLibraryCommand,
    signal?: AbortSignal,
  ) {
    return wire.sendCustomToolLibraryCommand(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  dataBackup(signal?: AbortSignal) {
    return wire.getDataBackup(this.base, this.session(), signal);
  }
  executeDataBackup(command: wire.DataBackupCommand, signal?: AbortSignal) {
    return wire.sendDataBackupCommand(
      this.base,
      this.session(),
      command,
      signal,
    );
  }
  downloadDataBackup(name: string, signal?: AbortSignal) {
    return wire.downloadDataBackup(this.base, this.session(), name, signal);
  }
  /** Send an archive to restore from, chunk by chunk; resolves to its upload id. */
  async uploadDataBackup(
    file: File,
    progress?: (sent: number) => void,
    signal?: AbortSignal,
  ) {
    if (file.size < 1) throw { code: 'backup_not_row_bot' };
    const proof = this.session();
    signal?.throwIfAborted();
    const name =
      [...file.name.replace(/[\\/:\p{Cc}]/gu, '_')].slice(0, 200).join('') ||
      'backup.zip';
    const upload = await wire.beginDataBackupUpload(
      this.base,
      proof,
      {
        client_session_id: proof.client_session_id,
        name,
        size_bytes: file.size,
      },
      signal,
    );
    const step = upload.chunk_bytes ?? 1048576;
    let sent = upload.received_bytes;
    let failures = 0;
    try {
      while (sent < file.size) {
        try {
          const view = await wire.uploadDataBackupChunk(
            this.base,
            proof,
            upload.upload_id,
            sent,
            file.slice(sent, sent + step),
            signal,
          );
          sent = view.received_bytes;
          failures = 0;
          progress?.(sent);
        } catch (error) {
          // A dropped connection or a busy server: carry on from what it has.
          const retry =
            error instanceof TypeError ||
            (error as { retryable?: unknown }).retryable === true;
          if (signal?.aborted || !retry || ++failures > 3) throw error;
          await new Promise((resolve) => setTimeout(resolve, 1000 * failures));
          sent = (
            await wire.getDataBackupUpload(
              this.base,
              proof,
              upload.upload_id,
              signal,
            )
          ).received_bytes;
        }
      }
      return upload.upload_id;
    } catch (error) {
      await wire
        .cancelDataBackupUpload(this.base, proof, upload.upload_id)
        .catch(() => undefined);
      throw error;
    }
  }
  cancelDataBackupUpload(upload: string, signal?: AbortSignal) {
    return wire.cancelDataBackupUpload(
      this.base,
      this.session(),
      upload,
      signal,
    );
  }
  memoryImportSources(signal?: AbortSignal) {
    return wire.getMemoryImportSources(this.base, this.session(), signal);
  }
  beginMemoryImport(signal?: AbortSignal) {
    const proof = this.session();
    return wire.beginMemoryImport(
      this.base,
      proof,
      { client_session_id: proof.client_session_id },
      signal,
    );
  }
  memoryImport(batch: string, signal?: AbortSignal) {
    return wire.getMemoryImport(this.base, this.session(), batch, signal);
  }
  discardMemoryImport(batch: string, signal?: AbortSignal) {
    return wire.discardMemoryImport(this.base, this.session(), batch, signal);
  }
  /** Send one export file, chunk by chunk; resolves to its file id. */
  async uploadMemoryImportFile(
    batch: string,
    file: File,
    progress?: (sent: number) => void,
    signal?: AbortSignal,
  ) {
    const proof = this.session();
    signal?.throwIfAborted();
    const name =
      [...file.name.replace(/[\\/:\p{Cc}]/gu, '_')].slice(0, 200).join('') ||
      'export';
    const view = await wire.addMemoryImportFile(
      this.base,
      proof,
      batch,
      {
        client_session_id: proof.client_session_id,
        name,
        size_bytes: file.size,
      },
      signal,
    );
    const step = view.chunk_bytes ?? 1048576;
    let sent = view.received_bytes;
    let failures = 0;
    try {
      while (sent < file.size) {
        try {
          const next = await wire.uploadMemoryImportChunk(
            this.base,
            proof,
            batch,
            view.file_id,
            sent,
            file.slice(sent, sent + step),
            signal,
          );
          sent = next.received_bytes;
          failures = 0;
          progress?.(sent);
        } catch (error) {
          // A dropped connection or a busy server: carry on from what it has.
          const retry =
            error instanceof TypeError ||
            (error as { retryable?: unknown }).retryable === true;
          if (signal?.aborted || !retry || ++failures > 3) throw error;
          await new Promise((resolve) => setTimeout(resolve, 1000 * failures));
          sent = (
            await wire.getMemoryImportFile(
              this.base,
              proof,
              batch,
              view.file_id,
              signal,
            )
          ).received_bytes;
        }
      }
      return view.file_id;
    } catch (error) {
      await wire
        .removeMemoryImportFile(this.base, proof, batch, view.file_id)
        .catch(() => undefined);
      throw error;
    }
  }
  removeMemoryImportFile(batch: string, file: string, signal?: AbortSignal) {
    return wire.removeMemoryImportFile(
      this.base,
      this.session(),
      batch,
      file,
      signal,
    );
  }
  addMemoryImportText(batch: string, text: string, signal?: AbortSignal) {
    const proof = this.session();
    return wire.addMemoryImportText(
      this.base,
      proof,
      batch,
      { client_session_id: proof.client_session_id, text },
      signal,
    );
  }
  memoryImportStep(
    batch: string,
    step: 'scan' | 'conversations' | 'cancel',
    signal?: AbortSignal,
  ) {
    const proof = this.session();
    const body = { client_session_id: proof.client_session_id };
    const send =
      step === 'scan'
        ? wire.scanMemoryImport
        : step === 'conversations'
          ? wire.findMemoryImportConversations
          : wire.cancelMemoryImportStep;
    return send(this.base, proof, batch, body, signal);
  }
  memoryImportCandidates(batch: string, signal?: AbortSignal) {
    return wire.getMemoryImportCandidates(
      this.base,
      this.session(),
      batch,
      signal,
    );
  }
  previewMemoryImport(
    batch: string,
    items: wire.MemoryImportPreviewRequest['items'],
    signal?: AbortSignal,
  ) {
    const proof = this.session();
    return wire.previewMemoryImport(
      this.base,
      proof,
      batch,
      { client_session_id: proof.client_session_id, items },
      signal,
    );
  }
  memoryImportPreview(batch: string, signal?: AbortSignal) {
    return wire.getMemoryImportPreview(
      this.base,
      this.session(),
      batch,
      signal,
    );
  }
  applyMemoryImport(
    batch: string,
    command: Omit<wire.MemoryImportApply, 'client_session_id'>,
    signal?: AbortSignal,
  ) {
    const proof = this.session();
    return wire.applyMemoryImport(
      this.base,
      proof,
      batch,
      { ...command, client_session_id: proof.client_session_id },
      signal,
    );
  }
  undoMemoryImport(batch: string, command: string, signal?: AbortSignal) {
    const proof = this.session();
    return wire.undoMemoryImport(
      this.base,
      proof,
      batch,
      { command_id: command, client_session_id: proof.client_session_id },
      signal,
    );
  }
  memoryReviewOverview(importBatch?: string, signal?: AbortSignal) {
    return wire.getMemoryReviewOverview(
      this.base,
      this.session(),
      importBatch,
      signal,
    );
  }
  beginMemoryReview(importBatch?: string, signal?: AbortSignal) {
    const proof = this.session();
    return wire.beginMemoryReview(
      this.base,
      proof,
      {
        client_session_id: proof.client_session_id,
        ...(importBatch ? { import_batch: importBatch } : {}),
      },
      signal,
    );
  }
  memoryReview(run: string, signal?: AbortSignal) {
    return wire.getMemoryReview(this.base, this.session(), run, signal);
  }
  discardMemoryReview(run: string, signal?: AbortSignal) {
    return wire.discardMemoryReview(this.base, this.session(), run, signal);
  }
  cancelMemoryReview(run: string, signal?: AbortSignal) {
    const proof = this.session();
    return wire.cancelMemoryReview(
      this.base,
      proof,
      run,
      { client_session_id: proof.client_session_id },
      signal,
    );
  }
  memoryReviewProposals(run: string, signal?: AbortSignal) {
    return wire.getMemoryReviewProposals(
      this.base,
      this.session(),
      run,
      signal,
    );
  }
  applyMemoryReview(
    run: string,
    command: Omit<wire.MemoryReviewApply, 'client_session_id'>,
    signal?: AbortSignal,
  ) {
    const proof = this.session();
    return wire.applyMemoryReview(
      this.base,
      proof,
      run,
      { ...command, client_session_id: proof.client_session_id },
      signal,
    );
  }
  undoMemoryReview(run: string, command: string, signal?: AbortSignal) {
    const proof = this.session();
    return wire.undoMemoryReview(
      this.base,
      proof,
      run,
      { command_id: command, client_session_id: proof.client_session_id },
      signal,
    );
  }
  insights(signal?: AbortSignal) {
    return wire.getInsights(this.base, this.session(), signal);
  }
  insightReceipt(command: string, signal?: AbortSignal) {
    return wire.getInsightReceipt(this.base, this.session(), command, signal);
  }
  executeInsight(command: wire.InsightCommand, signal?: AbortSignal) {
    return wire.sendInsightCommand(this.base, this.session(), command, signal);
  }
  learning(signal?: AbortSignal) {
    return wire.getLearning(this.base, this.session(), signal);
  }
  learningTraining(signal?: AbortSignal) {
    return wire.getLearningTraining(this.base, this.session(), signal);
  }
  learningDownload(signal?: AbortSignal) {
    return wire.getLearningDownload(this.base, this.session(), signal);
  }
  learningHardware(refresh = false, signal?: AbortSignal) {
    return wire.getLearningHardware(this.base, this.session(), refresh, signal);
  }
  learningModels(search: string, signal?: AbortSignal) {
    return wire.getLearningModels(this.base, this.session(), search, signal);
  }
  learningConversation(conversation: string, signal?: AbortSignal) {
    return wire.getLearningConversation(
      this.base,
      this.session(),
      conversation,
      signal,
    );
  }
  learningLessons(signal?: AbortSignal) {
    return wire.getLearningLessons(this.base, this.session(), signal);
  }
  learningVersion(version: number, signal?: AbortSignal) {
    return wire.getLearningVersion(this.base, this.session(), version, signal);
  }
  learningReceipt(command: string, signal?: AbortSignal) {
    return wire.getLearningReceipt(this.base, this.session(), command, signal);
  }
  executeLearning(command: wire.LearningCommand, signal?: AbortSignal) {
    return wire.sendLearningCommand(this.base, this.session(), command, signal);
  }
  customToolReceipt(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) {
    return wire.getCustomToolReceipt(
      this.base,
      this.session(),
      conversation,
      binding,
      command,
      signal,
    );
  }
  executeCustomTool(
    conversation: string,
    binding: string,
    command: wire.CustomToolCommand,
    signal?: AbortSignal,
  ) {
    return wire.sendCustomToolCommand(
      this.base,
      this.session(),
      conversation,
      binding,
      command,
      signal,
    );
  }
  reviewDeveloperRepository(
    conversation: string,
    binding: string,
    body: wire.DeveloperRepositoryReviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.reviewDeveloperRepository(
      this.base,
      this.session(),
      conversation,
      binding,
      body,
      signal,
    );
  }
  developerRepositoryReceipt(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) {
    return wire.getDeveloperRepositoryReceipt(
      this.base,
      this.session(),
      conversation,
      binding,
      command,
      signal,
    );
  }
  executeDeveloperRepository(
    conversation: string,
    binding: string,
    command: wire.Command,
    signal?: AbortSignal,
  ) {
    return wire.sendDeveloperRepository(
      this.base,
      this.session(),
      conversation,
      binding,
      command,
      signal,
    );
  }
  workspaceImportPatch(
    conversation: string,
    binding: string,
    pending: string,
    revision: string,
    offset: number,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceImportPatch(
      this.base,
      this.session(),
      conversation,
      binding,
      pending,
      revision,
      offset,
      signal,
    );
  }
  discardWorkspaceImport(
    conversation: string,
    binding: string,
    change: wire.WorkspaceImportDiscardRequest,
    signal?: AbortSignal,
  ) {
    return wire.discardWorkspaceImport(
      this.base,
      this.session(),
      conversation,
      binding,
      change,
      signal,
    );
  }
  reviewWorkspaceImport(
    conversation: string,
    binding: string,
    pending: string,
    signal?: AbortSignal,
  ) {
    return wire.reviewWorkspaceImport(
      this.base,
      this.session(),
      conversation,
      binding,
      pending,
      signal,
    );
  }
  workspaceImportReceipt(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceImportReceipt(
      this.base,
      this.session(),
      conversation,
      binding,
      command,
      signal,
    );
  }
  reviewWorkspaceImportRecovery(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) {
    return wire.reviewWorkspaceImportRecovery(
      this.base,
      this.session(),
      conversation,
      binding,
      command,
      signal,
    );
  }
  executeWorkspaceImport(
    conversation: string,
    binding: string,
    command: wire.Command,
    signal?: AbortSignal,
  ) {
    return wire.sendWorkspaceImport(
      this.base,
      this.session(),
      conversation,
      binding,
      command,
      signal,
    );
  }
  reviewWorkspaceUndo(
    conversation: string,
    binding: string,
    changeSet: string,
    signal?: AbortSignal,
  ) {
    return wire.reviewWorkspaceUndo(
      this.base,
      this.session(),
      conversation,
      binding,
      changeSet,
      signal,
    );
  }
  workspaceUndoReceipt(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceUndoReceipt(
      this.base,
      this.session(),
      conversation,
      binding,
      command,
      signal,
    );
  }
  reviewWorkspaceUndoRecovery(
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) {
    return wire.reviewWorkspaceUndoRecovery(
      this.base,
      this.session(),
      conversation,
      binding,
      command,
      signal,
    );
  }
  executeWorkspaceUndo(
    conversation: string,
    binding: string,
    command: wire.Command,
    signal?: AbortSignal,
  ) {
    return wire.sendWorkspaceUndo(
      this.base,
      this.session(),
      conversation,
      binding,
      command,
      signal,
    );
  }
  workspaceEditableFile(
    conversation: string,
    binding: string,
    path: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceEditableFile(
      this.base,
      this.session(),
      conversation,
      binding,
      path,
      signal,
    );
  }
  taskRunReview(task: string, signal?: AbortSignal) {
    return wire.getTaskRunReview(this.base, this.session(), task, signal);
  }
  taskRuns(task: string, cursor?: string, signal?: AbortSignal) {
    return wire.getTaskRuns(this.base, this.session(), task, cursor, signal);
  }
  taskRun(task: string, run: string, signal?: AbortSignal) {
    return wire.getTaskRun(this.base, this.session(), task, run, signal);
  }
  artifactExport(
    conversation: string,
    binding: string,
    exportId: string,
    signal?: AbortSignal,
  ) {
    return wire.getArtifactExport(
      this.base,
      this.session(),
      conversation,
      binding,
      exportId,
      signal,
    );
  }
  suggestArtifactBrand(
    conversation: string,
    binding: string,
    body: wire.ArtifactBrandSuggestionRequest,
    signal?: AbortSignal,
  ) {
    return wire.suggestArtifactBrand(
      this.base,
      this.session(),
      conversation,
      binding,
      body,
      signal,
    );
  }
  cachedModels(
    providerId?: string,
    query = '',
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getCachedModels(
      this.base,
      this.session(),
      providerId,
      query,
      cursor,
      signal,
    );
  }
  modelsSettings(signal?: AbortSignal) {
    return wire.getModelsSettings(this.base, this.session(), signal);
  }
  updateModelSurface(body: wire.ModelSurfaceMutation, signal?: AbortSignal) {
    return wire.updateModelSurface(this.base, this.session(), body, signal);
  }
  updateModelContext(body: wire.ModelContextMutation, signal?: AbortSignal) {
    return wire.updateModelContext(this.base, this.session(), body, signal);
  }
  localModelSettings(modelRef: string, signal?: AbortSignal) {
    return wire.getLocalModelSettings(
      this.base,
      this.session(),
      modelRef,
      signal,
    );
  }
  saveLocalModelSettings(
    body: wire.LocalModelSettingsMutation,
    signal?: AbortSignal,
  ) {
    return wire.saveLocalModelSettings(this.base, this.session(), body, signal);
  }
  reloadLocalModelInLmStudio(
    body: wire.LocalModelReloadRequest,
    signal?: AbortSignal,
  ) {
    return wire.reloadLocalModelInLmStudio(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  updateModelVisibility(
    body: wire.ModelVisibilityMutation,
    signal?: AbortSignal,
  ) {
    return wire.updateModelVisibility(this.base, this.session(), body, signal);
  }
  checkModel(body: wire.ModelCheckRequest, signal?: AbortSignal) {
    return wire.checkModel(this.base, this.session(), body, signal);
  }
  agentRuntimeSettings(signal?: AbortSignal) {
    return wire.getAgentRuntimeSettings(this.base, this.session(), signal);
  }
  saveAgentRuntimeSettings(
    body: wire.AgentRuntimeSettingsState,
    signal?: AbortSignal,
  ) {
    return wire.saveAgentRuntimeSettings(
      this.base,
      this.session(),
      body,
      signal,
    );
  }
  resetAgentRuntimeSettings(signal?: AbortSignal) {
    return wire.resetAgentRuntimeSettings(this.base, this.session(), signal);
  }
  modelCatalogSummary(surface: string, signal?: AbortSignal) {
    return wire.getModelCatalogSummary(
      this.base,
      this.session(),
      surface,
      signal,
    );
  }
  modelCatalogPage(
    surface: string,
    providerId?: string,
    query = '',
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getModelCatalogPage(
      this.base,
      this.session(),
      surface,
      providerId,
      query,
      cursor,
      signal,
    );
  }
  refreshModelsCatalog(signal?: AbortSignal) {
    return wire.refreshModelsCatalog(this.base, this.session(), signal);
  }
  refreshModelCameras(signal?: AbortSignal) {
    return wire.refreshModelCameras(this.base, this.session(), signal);
  }
  artifactSetup(
    mode: NonNullable<wire.ArtifactSetupOptions['mode']>,
    signal?: AbortSignal,
  ) {
    return wire.getArtifactSetup(this.base, mode, this.session(), signal);
  }
  pickFolder(signal?: AbortSignal) {
    return wire.pickFolder(this.base, this.session(), signal);
  }
  claimFolder(reference: string, signal?: AbortSignal) {
    return wire.claimFolder(this.base, this.session(), { reference }, signal);
  }
  prepareArtifactShare(
    conversation: string,
    binding: string,
    options: wire.ArtifactShareOptions,
    signal?: AbortSignal,
  ) {
    return wire.prepareArtifactShare(
      this.base,
      this.session(),
      conversation,
      binding,
      options,
      signal,
    );
  }
  artifactPublication(
    conversation: string,
    binding: string,
    signal?: AbortSignal,
  ) {
    return wire.getArtifactPublication(
      this.base,
      this.session(),
      conversation,
      binding,
      signal,
    );
  }
  artifactShareChannels(cursor?: string, signal?: AbortSignal) {
    return wire.getArtifactShareChannels(
      this.base,
      this.session(),
      cursor,
      signal,
    );
  }
  artifactPreview(
    conversation: string,
    binding: string,
    pageId?: string,
    knownRevision?: string,
    signal?: AbortSignal,
    authoring?: wire.ArtifactAuthoring,
  ) {
    return wire.getArtifactPreview(
      this.base,
      this.session(),
      conversation,
      binding,
      pageId,
      knownRevision,
      signal,
      authoring,
    );
  }
  artifactLifecycle(
    conversation: string,
    binding: string,
    expectedRevision: string,
    signal?: AbortSignal,
  ) {
    return wire.getArtifactLifecycle(
      this.base,
      this.session(),
      conversation,
      binding,
      expectedRevision,
      signal,
    );
  }
  artifactStaticPreview(
    conversation: string,
    binding: string,
    pageId: string,
    signal?: AbortSignal,
  ) {
    return wire.getArtifactStaticPreview(
      this.base,
      this.session(),
      conversation,
      binding,
      pageId,
      signal,
    );
  }
  designControls(
    conversation: string,
    binding: string,
    options: wire.DesignControlOptions,
    signal?: AbortSignal,
  ) {
    return wire.getDesignControls(
      this.base,
      this.session(),
      conversation,
      binding,
      options,
      signal,
    );
  }
  designAssetThumbnail(
    conversation: string,
    binding: string,
    asset: string,
    signal?: AbortSignal,
  ) {
    return wire.getDesignAssetThumbnail(
      this.base,
      this.session(),
      conversation,
      binding,
      asset,
      signal,
    );
  }
  designReview(
    conversation: string,
    binding: string,
    options: wire.DesignReviewOptions,
    signal?: AbortSignal,
  ) {
    return wire.getDesignReview(
      this.base,
      this.session(),
      conversation,
      binding,
      options,
      signal,
    );
  }
  designPresentation(
    conversation: string,
    binding: string,
    options: wire.DesignPresentationOptions,
    signal?: AbortSignal,
  ) {
    return wire.getDesignPresentation(
      this.base,
      this.session(),
      conversation,
      binding,
      options,
      signal,
    );
  }
  artifactEditing(
    conversation: string,
    binding: string,
    pageId?: string,
    pageCursor?: string,
    elementCursor?: string,
    historyCursor?: string,
    elementId?: string,
    limit = 25,
    signal?: AbortSignal,
  ) {
    return wire.getArtifactEditing(
      this.base,
      this.session(),
      conversation,
      binding,
      pageId,
      pageCursor,
      elementCursor,
      historyCursor,
      elementId,
      limit,
      signal,
    );
  }
  artifactPalette(
    conversation: string,
    binding: string,
    expectedRevision: string,
    query = '',
    signal?: AbortSignal,
  ) {
    return wire.getArtifactPalette(
      this.base,
      this.session(),
      conversation,
      binding,
      expectedRevision,
      query,
      signal,
    );
  }
  artifactDocumentImportPreview(
    conversation: string,
    binding: string,
    body: wire.ArtifactDocumentImportPreviewRequest,
    signal?: AbortSignal,
  ) {
    return wire.previewArtifactDocumentImport(
      this.base,
      this.session(),
      conversation,
      binding,
      body,
      signal,
    );
  }
  inspector(
    conversation: string,
    binding: string,
    refresh = false,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceInspector(
      this.base,
      this.session(),
      conversation,
      binding,
      refresh,
      signal,
    );
  }
  changes(
    conversation: string,
    binding: string,
    revision?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceChanges(
      this.base,
      this.session(),
      conversation,
      binding,
      revision,
      cursor,
      signal,
    );
  }
  directory(
    conversation: string,
    binding: string,
    directory = '',
    cursor?: string,
    revision?: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceDirectory(
      this.base,
      this.session(),
      conversation,
      binding,
      directory,
      cursor,
      revision,
      signal,
    );
  }
  file(
    conversation: string,
    binding: string,
    path: string,
    offset = 0,
    revision?: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceFile(
      this.base,
      this.session(),
      conversation,
      binding,
      path,
      offset,
      revision,
      signal,
    );
  }
  approval(identity: string, signal?: AbortSignal, whole = false) {
    return wire.getApproval(this.base, this.session(), identity, signal, whole);
  }
  diff(
    conversation: string,
    binding: string,
    path: string,
    snapshot: string,
    offset = 0,
    revision?: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceDiff(
      this.base,
      this.session(),
      conversation,
      binding,
      path,
      snapshot,
      offset,
      revision,
      signal,
    );
  }
  changeSets(
    conversation: string,
    binding: string,
    revision: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceChangeSets(
      this.base,
      this.session(),
      conversation,
      binding,
      revision,
      cursor,
      signal,
    );
  }
  changeSetFiles(
    conversation: string,
    binding: string,
    change: string,
    revision: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getWorkspaceChangeSetFiles(
      this.base,
      this.session(),
      conversation,
      binding,
      change,
      revision,
      cursor,
      signal,
    );
  }
  content(
    conversation: string,
    message: string,
    cursor?: string,
    signal?: AbortSignal,
  ) {
    return wire.getLazyContent(
      this.base,
      this.session(),
      conversation,
      message,
      65536,
      cursor,
      signal,
    );
  }
  getTranscript(id: string, cursor?: string, signal?: AbortSignal) {
    return wire.getTranscript(
      this.base,
      this.session(),
      id,
      100,
      cursor,
      signal,
    );
  }
  subscribe(id: string, signal?: AbortSignal) {
    return wire.subscribe(this.base, this.session(), id, signal);
  }
  observe(
    subscription: string,
    cursor: string,
    signal: AbortSignal,
    notices?: wire.NoticePosition,
    live?: boolean,
  ) {
    return wire.observeEvents(
      this.base,
      this.session(),
      subscription,
      cursor,
      signal,
      notices,
      live,
    );
  }
  poll(
    subscription: string,
    cursor: string,
    signal?: AbortSignal,
    notices?: wire.NoticePosition,
  ) {
    return wire.poll(
      this.base,
      this.session(),
      subscription,
      cursor,
      signal,
      notices,
    );
  }
  notices(position?: wire.NoticePosition, signal?: AbortSignal) {
    return wire.getNotices(this.base, this.session(), position, signal);
  }
  observeLive(signal: AbortSignal) {
    return wire.observeLive(this.base, this.session(), signal);
  }
  pollLive(
    position: { after: number; epoch: string } | undefined,
    signal: AbortSignal,
  ) {
    return wire.pollLive(this.base, this.session(), position, signal);
  }
  acknowledge(subscription: string, cursor: string, signal?: AbortSignal) {
    return wire.acknowledge(
      this.base,
      this.session(),
      subscription,
      cursor,
      signal,
    );
  }
  unsubscribe(subscription: string, signal?: AbortSignal, keepalive = false) {
    return wire.unsubscribe(
      this.base,
      this.session(),
      subscription,
      signal,
      keepalive,
    );
  }
  command(
    target: string | null,
    command: wire.Command,
    key: string,
    signal?: AbortSignal,
  ) {
    return wire.sendConversationCommand(
      this.base,
      target,
      command,
      this.session(),
      key,
      signal,
    );
  }
  receipt(id: string, signal?: AbortSignal) {
    return wire.getReceipt(this.base, this.session(), id, signal);
  }
  clearSession(preserveResumeIdentity = false) {
    if (!preserveResumeIdentity && this.subscriptionProof) {
      const proof = this.subscriptionProof;
      this.subscriptionProof = undefined;
      // The captured old proof can only cancel that exact account-flow owner.
      // Provider work remains admitted on the host until cancellation drains.
      void wire.revokeSubscriptionFlows(this.base, proof).catch(() => {});
    }
    this.resumeSessionId = preserveResumeIdentity
      ? (this.proof?.client_session_id ?? this.resumeSessionId)
      : undefined;
    this.proof = undefined;
  }

  async upload(
    conversation: string,
    file: File,
    signal?: AbortSignal,
    progress?: (sent: number) => void,
  ): Promise<wire.AttachmentView> {
    if (file.size < 1 || file.size > ATTACHMENT_LIMITS.fileBytes)
      throw { code: 'payload_too_large' };
    signal?.throwIfAborted();
    const sha256 = await sha256Hex(await file.arrayBuffer());
    const session = await wire.beginUpload(
      this.base,
      this.session(),
      {
        conversation_id: conversation,
        name: file.name,
        size_bytes: file.size,
        sha256,
        batch_id: crypto.randomUUID(),
      },
      signal,
    );
    try {
      for (let offset = 0; offset < file.size; offset += 1048576) {
        await wire.uploadChunk(
          this.base,
          this.session(),
          session.upload_id,
          offset,
          file.slice(offset, offset + 1048576),
          signal,
        );
        progress?.(Math.min(file.size, offset + 1048576));
      }
      return await wire.completeUpload(
        this.base,
        this.session(),
        session.upload_id,
        { command_id: crypto.randomUUID() },
        crypto.randomUUID(),
        signal,
      );
    } catch (error) {
      // Cancel only the staging session created by this call; never replay completion.
      await wire
        .cancelUpload(this.base, this.session(), session.upload_id)
        .catch(() => undefined);
      throw error;
    }
  }
  download(reference: string, signal?: AbortSignal) {
    return wire.readAttachment(this.base, this.session(), reference, signal);
  }
  attachmentDisplay(reference: string, signal?: AbortSignal) {
    return wire.readAttachmentDisplay(
      this.base,
      this.session(),
      reference,
      signal,
    );
  }
  attachmentThumbnail(reference: string, signal?: AbortSignal) {
    return wire.readAttachmentThumbnail(
      this.base,
      this.session(),
      reference,
      signal,
    );
  }
  attachmentMetadata(reference: string, signal?: AbortSignal) {
    return wire.getAttachmentMetadata(
      this.base,
      this.session(),
      reference,
      signal,
    );
  }
  createSaveOffer(body: wire.SaveOfferRequest, signal?: AbortSignal) {
    return wire.createSaveOffer(this.base, this.session(), body, signal);
  }
  attachmentFrame(reference: string, signal?: AbortSignal, webm = false) {
    return wire.createAttachmentFrame(
      this.base,
      this.session(),
      reference,
      signal,
      webm,
    );
  }
  saveAttachmentExport(reference: string, signal?: AbortSignal) {
    return wire.saveAttachmentExport(
      this.base,
      this.session(),
      reference,
      signal,
    );
  }
  revealExport(body: wire.ExportRevealRequest, signal?: AbortSignal) {
    return wire.revealExport(this.base, this.session(), body, signal);
  }
  terminalRead(terminal: string, cursor: number, signal?: AbortSignal) {
    return wire.readNativeTerminal(
      this.base,
      this.session(),
      terminal,
      cursor,
      65536,
      signal,
    );
  }
  terminalInput(terminal: string, data: string, signal?: AbortSignal) {
    return wire.writeNativeTerminal(
      this.base,
      this.session(),
      terminal,
      { data },
      signal,
    );
  }
  terminalResize(
    terminal: string,
    cols: number,
    rows: number,
    signal?: AbortSignal,
  ) {
    return wire.resizeNativeTerminal(
      this.base,
      this.session(),
      terminal,
      { cols, rows },
      signal,
    );
  }
  terminalDisconnect(terminal: string, signal?: AbortSignal) {
    return wire.disconnectNativeTerminal(
      this.base,
      this.session(),
      terminal,
      signal,
    );
  }
}
