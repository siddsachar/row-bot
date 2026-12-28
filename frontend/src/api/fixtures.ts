import * as wire from '../../../contracts/client-platform/v1/typescript/client';
import f01 from '../../../contracts/client-platform/v1/fixtures/F-P01.json';
import f02 from '../../../contracts/client-platform/v1/fixtures/F-P02.json';
import f03 from '../../../contracts/client-platform/v1/fixtures/F-P03.json';
import f04 from '../../../contracts/client-platform/v1/fixtures/F-P04.json';
import f05 from '../../../contracts/client-platform/v1/fixtures/F-P05.json';
import f06 from '../../../contracts/client-platform/v1/fixtures/F-P06.json';
import f07 from '../../../contracts/client-platform/v1/fixtures/F-P07.json';
import f08 from '../../../contracts/client-platform/v1/fixtures/F-P08.json';
import f09 from '../../../contracts/client-platform/v1/fixtures/F-P09.json';
import f10 from '../../../contracts/client-platform/v1/fixtures/F-P10.json';
import type { ClientTransport, ConversationListGroup } from './types';
import { ATTACHMENT_LIMITS } from './limits';

/** The server's listing groups (`client_platform._LIST_GROUPS`) over a row. */
function inGroup(
  row: wire.ConversationView,
  group: ConversationListGroup,
): boolean {
  const kinds = new Set((row.resource_bindings ?? []).map(({ kind }) => kind));
  const design = row.category === 'designer' || kinds.has('artifact');
  const code = row.category === 'code' || kinds.has('workspace');
  const workflow = row.category === 'workflow';
  return {
    all: true,
    pinned: row.pinned,
    artifact: design,
    workspace: code,
    workflow,
    chat: !design && !code && !workflow,
  }[group];
}

export type Recording = {
  fixture_id: string;
  records: { schema: string; value: unknown }[];
  delivery_order: number[];
  expected_final_snapshot: unknown;
};
export const recordings: readonly Recording[] = [
  f01,
  f02,
  f03,
  f04,
  f05,
  f06,
  f07,
  f08,
  f09,
  f10,
];
export function recorded<T>(id: string, schema: string): T[] {
  return recordings
    .find((item) => item.fixture_id === id)!
    .records.filter((item) => item.schema === schema)
    .map((item) => wire.validateWire<T>(schema, structuredClone(item.value)));
}

/** A fake monotonic clock retains the accepted Windows fixture-clock correction. */
const BUDDY_PACK = 'fixture';

function buddyAtRest(conversation: string | null): wire.BuddySnapshot {
  return {
    schema_version: 1,
    revision: 'fixture-buddy',
    placement: 'docked',
    native_placement_retained: true,
    conversation_id: conversation,
    activity: 'idle',
    preferences: {
      visible: true,
      collapsed: false,
      display_name: 'Buddy',
      personality: 'warm_mystical',
      personality_description: 'Warm and curious',
      bubble_verbosity: 'normal',
      animation_intensity: 'normal',
      pack_id: BUDDY_PACK,
    },
    status: {
      mood: 'calm',
      animation: 'idle',
      energy: 60,
      focus: 40,
      alert: 0,
      event_id: 0,
      label: 'Ready',
    },
  };
}

function buddyPack(id: string): wire.BuddyPack {
  return {
    id,
    name: 'Fixture',
    revision: 'fixture-pack',
    runtime: 'generated_still',
    available: true,
    generated: false,
    assets: [],
    animation_map: {},
  };
}

export class FixtureClock {
  private ticks = 1000;
  now = (): number => this.ticks;
  advance(milliseconds: number): void {
    if (!Number.isFinite(milliseconds) || milliseconds < 0)
      throw new Error('Clock cannot move backwards');
    this.ticks += milliseconds;
  }
}

export type FixtureScenario =
  'normal' | 'incompatible' | 'unauthorized' | 'disconnected';
export class FixtureTransport implements ClientTransport {
  scenario: FixtureScenario;
  readonly clock = new FixtureClock();
  readonly counters = {
    connects: 0,
    subscribes: 0,
    unsubscribes: 0,
    active: 0,
    streams: 0,
    maxStreams: 0,
    polls: 0,
    commands: 0,
    acks: [] as string[],
    listeners: 0,
    transcriptPages: 0,
    transcriptRowsDelivered: 0,
  };
  private subscriptions = new Map<string, string>();
  /** Projects (5.6), as the server keeps them; a deleted one is held for Undo. */
  projectsData: wire.ProjectView[] = [];
  /** Knowledge's saved documents, as Knowledge › Documents lists them. */
  knowledgeDocuments: wire.DocumentSummary[] = [
    'Field notes.md',
    'Budget 2027.pdf',
    'Reading list.txt',
  ].map((name, index) => ({
    id: `document-${index + 1}`,
    name,
    status: 'completed',
    stage: 'completed',
    record_state: 'saved',
    searchability: 'unknown',
    truncated: false,
    error_code: null,
    extraction_current: null,
    extraction_total: null,
    index_current: null,
    index_total: null,
    updated_at: '2026-12-01T09:00:00',
  }));
  /** Each project's documents (5.6 P4): links to Knowledge's, in the order added. */
  projectDocumentLinks = new Map<
    string,
    { id: string; always_include: boolean; added_at: string }[]
  >();
  private heldProjects = new Map<
    string,
    {
      project: wire.ProjectView;
      deletedChats: wire.ConversationView[];
      keptChats: string[];
    }
  >();
  private queues = new Map<string, (wire.EventRecord | wire.StreamReset)[]>();
  private wakes = new Map<string, () => void>();
  private snapshots = new Map<string, wire.Snapshot>();
  private receipts = new Map<string, wire.CommandReceipt>();
  /** Deleted with Undo on offer: restorable, like the server's hold. */
  private heldDeletes = new Map<
    string,
    { row: wire.ConversationView; index: number }
  >();
  private profileReceipts = new Map<string, wire.ProfileReceipt>();
  readonly profilesData: wire.ProfileSummary[] = [
    {
      id: 'builtin:general',
      slug: 'general',
      display_name: 'General Assistant',
      description: 'A safe default for everyday work.',
      when_to_use: 'General requests.',
      scope: 'system',
      surface_scope: 'global',
      source: 'builtin',
      group: 'Everyday',
      icon: 'auto_awesome',
      enabled: true,
      editable: false,
      revision: '1',
      capability: 'read_only',
      skills: [],
      context_mode: 'auto',
      workspace_mode: 'auto',
      approval_mode: 'inherit',
      instructions_preview: '',
      instructions_truncated: true,
    },
  ];
  private transcriptSizes = new Map<string, 1000 | 10000>();
  private expireReplay = false;
  private readonly transcriptTemplate = wire.validateWire<wire.TranscriptPage>(
    'TranscriptPage',
    structuredClone(
      f05.records.find((record) => record.schema === 'TranscriptPage')!.value,
    ),
  );
  fixtureTranscriptRowCount: 1000 | 10000 | null = null;
  readonly conversations: wire.ConversationView[];

  constructor(
    options: { scenario?: FixtureScenario; conversationCount?: number } = {},
  ) {
    this.scenario = options.scenario ?? 'normal';
    const base = recorded<wire.ConversationView>(
      'F-P08',
      'ConversationView',
    )[0];
    this.conversations = Array.from(
      { length: options.conversationCount ?? 3 },
      (_, index) => ({
        ...base,
        id: index === 0 ? 'conversation-a' : `conversation-${index + 1}`,
        title:
          index === 0
            ? 'A place for your ideas'
            : `Sample conversation ${index + 1}`,
        resource_bindings: [],
      }),
    );
    const snapshot = wire.validateWire<wire.Snapshot>(
      'Snapshot',
      structuredClone(f01.expected_final_snapshot),
    );
    this.conversations.forEach((row) =>
      this.snapshots.set(row.id, {
        ...structuredClone(snapshot),
        conversation_id: row.id,
        generation: null,
      }),
    );
  }
  private available(signal?: AbortSignal): void {
    signal?.throwIfAborted();
    if (this.scenario === 'unauthorized')
      throw { status: 401, code: 'session_expired' };
    if (this.scenario === 'disconnected')
      throw new TypeError('Fixture offline');
    if (this.scenario === 'incompatible')
      throw recorded<wire.Problem>('F-P06', 'Problem')[0];
  }
  private projectView(project: wire.ProjectView): wire.ProjectView {
    const chats = this.conversations.filter(
      (row) => row.project_id === project.id,
    );
    return { ...structuredClone(project), chat_count: chats.length };
  }
  async listProjects(
    archived: boolean,
    signal?: AbortSignal,
  ): Promise<wire.ProjectList> {
    this.available(signal);
    return {
      items: this.projectsData
        .filter((project) => archived || !project.archived)
        .map((project) => this.projectView(project)),
    };
  }
  async createProject(
    body: wire.ProjectCreateRequest,
    signal?: AbortSignal,
  ): Promise<wire.ProjectView> {
    this.available(signal);
    // Asked again under the id its page chose, it is the one made before.
    const made = this.projectIds.get(body.project_id ?? '');
    const before = this.projectsData.find((item) => item.id === made);
    if (before) return this.projectView(before);
    const now = new Date(this.clock.now()).toISOString();
    const project: wire.ProjectView = {
      id: `project-${this.projectsData.length + this.heldProjects.size + 1}`,
      name: body.name.trim(),
      icon: body.icon ?? '',
      colour: body.colour ?? '',
      description: body.description ?? '',
      instructions: body.instructions ?? '',
      defaults: body.defaults ?? {},
      revision: '1',
      created_at: now,
      updated_at: now,
      archived: false,
      chat_count: 0,
      last_used_at: now,
    };
    this.projectsData.unshift(project);
    if (body.project_id) this.projectIds.set(body.project_id, project.id);
    return this.projectView(project);
  }
  private readonly projectIds = new Map<string, string>();
  async updateProject(
    id: string,
    body: wire.ProjectUpdateRequest,
    signal?: AbortSignal,
  ): Promise<wire.ProjectView> {
    this.available(signal);
    const project = this.projectsData.find((item) => item.id === id);
    if (!project) throw { code: 'not_found', status: 404 };
    if (project.revision !== body.expected_revision)
      throw { code: 'project_revision_conflict', status: 409 };
    const source = body.defaults_from_conversation;
    if (source && !this.conversations.some((row) => row.id === source))
      throw { code: 'not_found', status: 404 };
    Object.assign(
      project,
      Object.fromEntries(
        Object.entries(body).filter(
          ([key, value]) =>
            key !== 'expected_revision' &&
            key !== 'defaults_from_conversation' &&
            value != null,
        ),
      ),
    );
    // A fixture chat's own settings: Ask on the fixture model.
    if (source)
      project.defaults = {
        provider_id: 'fixture',
        model_ref: 'model:fixture:fixture-model',
        approval_mode: 'approve',
      };
    project.revision = String(Number(project.revision) + 1);
    return this.projectView(project);
  }
  async moveToProject(
    body: wire.ProjectMoveRequest,
    signal?: AbortSignal,
  ): Promise<wire.ProjectMoveResult> {
    this.available(signal);
    const target = body.project_id ?? '';
    const project = this.projectsData.find((item) => item.id === target);
    if (target && !project) throw { code: 'not_found', status: 404 };
    if (project?.archived) throw { code: 'project_archived', status: 409 };
    let moved = 0;
    const was: Record<string, string> = {};
    for (const row of this.conversations) {
      if (!body.conversation_ids.includes(row.id)) continue;
      was[row.id] = row.project_id ?? '';
      if ((row.project_id ?? '') === target) continue;
      row.project_id = target || null;
      row.revision = String(Number(row.revision) + 1);
      moved += 1;
    }
    return { moved, was };
  }
  async deleteProject(
    id: string,
    body: wire.ProjectDeleteRequest,
    signal?: AbortSignal,
  ): Promise<wire.ProjectDeleteResult> {
    this.available(signal);
    const index = this.projectsData.findIndex((item) => item.id === id);
    if (index < 0) throw { code: 'not_found', status: 404 };
    const [project] = this.projectsData.splice(index, 1);
    const chats = this.conversations.filter((row) => row.project_id === id);
    const deletedChats = body.delete_chats ? chats : [];
    for (const row of deletedChats)
      this.conversations.splice(this.conversations.indexOf(row), 1);
    for (const row of chats) row.project_id = null;
    const keptChats = body.delete_chats ? [] : chats.map((row) => row.id);
    this.heldProjects.set(id, { project, deletedChats, keptChats });
    return {
      project_id: id,
      deleted_chats: deletedChats.length,
      blocked_chats: 0,
    };
  }
  async restoreProject(
    id: string,
    signal?: AbortSignal,
  ): Promise<wire.ProjectRestoreResult> {
    this.available(signal);
    const held = this.heldProjects.get(id);
    if (!held) throw { code: 'restore_expired', status: 409 };
    this.heldProjects.delete(id);
    this.projectsData.unshift(held.project);
    this.conversations.unshift(...held.deletedChats);
    for (const row of this.conversations)
      if (held.deletedChats.includes(row) || held.keptChats.includes(row.id))
        row.project_id = id;
    return { project_id: id, restored_chats: held.deletedChats.length };
  }
  async savedDocuments(
    query = '',
    status?: string,
    _cursor?: string,
    signal?: AbortSignal,
    project = '',
  ): Promise<wire.DocumentSummaryPage> {
    this.available(signal);
    const words = query.trim().toLowerCase();
    const linked = (id: string) =>
      this.projectsData.some(
        (each) =>
          !each.archived &&
          (project === 'general' || each.id === project) &&
          this.projectDocumentLinks
            .get(each.id)
            ?.some((link) => link.id === id),
      );
    const items = this.knowledgeDocuments.filter(
      (item) =>
        (!words || item.name.toLowerCase().includes(words)) &&
        (!status || item.status === status) &&
        (!project || linked(item.id) === (project !== 'general')),
    );
    return {
      schema_version: 1,
      availability: 'available',
      revision: String(this.knowledgeDocuments.length),
      // Each names the open projects using it (5.6 P4), as the server does.
      items: items.map((item) => {
        const projects = this.projectsData
          .filter(
            (project) =>
              !project.archived &&
              this.projectDocumentLinks
                .get(project.id)
                ?.some((link) => link.id === item.id),
          )
          .slice(0, 20)
          .map((project) => ({ id: project.id, name: project.name }));
        return {
          ...structuredClone(item),
          ...(projects.length ? { projects } : {}),
        };
      }),
      next_cursor: null,
      total: items.length,
    };
  }
  private projectDocumentList(project: string): wire.ProjectDocumentList {
    const links = this.projectDocumentLinks.get(project) ?? [];
    const items = links.flatMap((link) => {
      const found = this.knowledgeDocuments.find(
        (item) => item.id === link.id && item.record_state !== 'removed',
      );
      if (!found) return [];
      const state: wire.ProjectDocument['state'] =
        found.status === 'failed' || found.status === 'cancelled'
          ? 'failed'
          : found.status === 'completed'
            ? 'ready'
            : // A reviewed upload waits, paused, until it is processed.
              found.stage === 'paused'
              ? 'waiting'
              : 'reading';
      return [{ ...link, name: found.name, state }];
    });
    return {
      schema_version: 1,
      project_id: project,
      revision: JSON.stringify(
        items.map((item) => [item.id, item.state, item.always_include]),
      ),
      items,
      limit: 100,
    };
  }
  private documentProject(project: string, open: boolean) {
    const found = this.projectsData.find((item) => item.id === project);
    if (!found) throw { code: 'not_found', status: 404 };
    if (open && found.archived) throw { code: 'project_archived', status: 409 };
    return found;
  }
  async listProjectDocuments(
    project: string,
    signal?: AbortSignal,
  ): Promise<wire.ProjectDocumentList> {
    this.available(signal);
    this.documentProject(project, false);
    return this.projectDocumentList(project);
  }
  async addProjectDocuments(
    project: string,
    body: wire.ProjectDocumentsAddRequest,
    signal?: AbortSignal,
  ): Promise<wire.ProjectDocumentList> {
    this.available(signal);
    this.documentProject(project, true);
    const known = body.document_ids.filter((id) =>
      this.knowledgeDocuments.some((item) => item.id === id),
    );
    if (!known.length) throw { code: 'not_found', status: 404 };
    const links = this.projectDocumentLinks.get(project) ?? [];
    const fresh = [...new Set(known)].filter(
      (id) => !links.some((link) => link.id === id),
    );
    if (links.length + fresh.length > 100)
      throw { code: 'project_documents_full', status: 409 };
    const now = new Date(this.clock.now()).toISOString();
    this.projectDocumentLinks.set(project, [
      ...links,
      ...fresh.map((id) => ({ id, always_include: false, added_at: now })),
    ]);
    return this.projectDocumentList(project);
  }
  async updateProjectDocument(
    project: string,
    document: string,
    body: wire.ProjectDocumentUpdateRequest,
    signal?: AbortSignal,
  ): Promise<wire.ProjectDocumentList> {
    this.available(signal);
    this.documentProject(project, true);
    const link = this.projectDocumentLinks
      .get(project)
      ?.find((item) => item.id === document);
    if (!link) throw { code: 'not_found', status: 404 };
    link.always_include = body.always_include;
    return this.projectDocumentList(project);
  }
  async removeProjectDocument(
    project: string,
    document: string,
    signal?: AbortSignal,
  ): Promise<wire.ProjectDocumentList> {
    this.available(signal);
    this.documentProject(project, false);
    const links = this.projectDocumentLinks.get(project) ?? [];
    this.projectDocumentLinks.set(
      project,
      links.filter((link) => link.id !== document),
    );
    return this.projectDocumentList(project);
  }
  async connect(signal?: AbortSignal): Promise<wire.HandshakeView> {
    this.counters.connects += 1;
    this.available(signal);
    return recorded<wire.HandshakeView>('F-P06', 'HandshakeView')[0];
  }
  async listConversations(
    cursor?: string,
    signal?: AbortSignal,
    group: ConversationListGroup = 'all',
    limit = 50,
    project = '',
  ): Promise<wire.ConversationPage> {
    this.available(signal);
    const listed = this.conversations.filter(
      (row) =>
        inGroup(row, group) &&
        (!project ||
          (project === 'none' ? !row.project_id : row.project_id === project)),
    );
    const start = cursor ? Number(cursor) : 0;
    const items = listed.slice(start, start + limit);
    const has_more = start + items.length < listed.length;
    return {
      items,
      has_more,
      next_cursor: has_more ? String(start + items.length) : null,
    };
  }
  async getConversation(
    id: string,
    signal?: AbortSignal,
  ): Promise<wire.ConversationView> {
    this.available(signal);
    const row = this.conversations.find((value) => value.id === id);
    if (!row) throw { code: 'not_found', status: 404 };
    return structuredClone(row);
  }
  async getTranscript(
    id: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<wire.TranscriptPage> {
    this.available(signal);
    if (this.transcriptSizes.has(id)) {
      const start = cursor ? Number(cursor.replace('fixture-history-', '')) : 0;
      if (
        !Number.isSafeInteger(start) ||
        start < 0 ||
        start >= this.transcriptSizes.get(id)!
      )
        throw { code: 'cursor_expired' };
      const page = this.transcriptPage(id, start);
      this.counters.transcriptPages += 1;
      this.counters.transcriptRowsDelivered += page.rows.length;
      return page;
    }
    if (id === 'history-fixture') {
      const pages = recorded<wire.TranscriptPage>('F-P05', 'TranscriptPage');
      const index = cursor
        ? pages.findIndex((page) => page.next_cursor === cursor) + 1
        : 0;
      const page = pages[Math.max(0, index)];
      return { ...page, conversation_id: id };
    }
    const snapshot = this.snapshots.get(id);
    if (!snapshot) throw { code: 'not_found', status: 404 };
    return {
      ...structuredClone(snapshot),
      has_more: false,
      next_cursor: null,
      previous_cursor: null,
    };
  }
  setSnapshot(snapshot: wire.Snapshot): void {
    this.snapshots.set(snapshot.conversation_id, structuredClone(snapshot));
  }
  /** Foundation calibration only: materialize each accepted-shape page on demand. */
  setTranscriptSize(count: 1000 | 10000, id = 'conversation-a'): void {
    if (![1000, 10000].includes(count) || !this.snapshots.has(id))
      throw new Error('Invalid fixture workload');
    this.transcriptSizes.set(id, count);
    this.fixtureTranscriptRowCount = count;
    this.counters.transcriptPages = 0;
    this.counters.transcriptRowsDelivered = 0;
    const page = this.transcriptPage(id, 0);
    this.snapshots.set(id, {
      conversation_id: id,
      server_epoch: page.server_epoch,
      projection_revision: page.projection_revision,
      cursor: page.cursor,
      checkpoint_revision: page.checkpoint_revision,
      rows: page.rows,
      generation: null,
    });
  }
  private transcriptPage(id: string, start: number): wire.TranscriptPage {
    const count = this.transcriptSizes.get(id)!;
    const end = Math.min(start + 100, count);
    const template = this.transcriptTemplate;
    return wire.validateWire<wire.TranscriptPage>('TranscriptPage', {
      ...template,
      conversation_id: id,
      rows: Array.from({ length: end - start }, (_, offset) => {
        const index = start + offset;
        return {
          ...template.rows[0],
          id: `fixture-history-row-${index}`,
          message_id: `00000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`,
          blocks: [
            {
              type: 'text',
              text: `Synthetic calibration row ${index}. ${'Bounded fixture text. '.repeat(8)}`,
            },
          ],
        };
      }),
      has_more: end < count,
      next_cursor: end < count ? `fixture-history-${end}` : null,
      previous_cursor: start
        ? `fixture-history-${Math.max(0, start - 100)}`
        : null,
    });
  }
  /** One canonical expired-replay reset on the next streaming observation. */
  expireNextReplay(): void {
    this.expireReplay = true;
  }
  /** Valid accepted delta shape with monotonic fixture revision/sequence and current epoch. */
  emitTextDelta(text = 'x', id = 'conversation-a'): wire.EventRecord {
    const snapshot = this.snapshots.get(id);
    if (!snapshot || text.length > 4096)
      throw new Error('Invalid fixture delta');
    const template = recorded<wire.Event>('F-P01', 'Event').find(
      (event) => event.type === 'transcript.delta',
    )!;
    if (template.type !== 'transcript.delta')
      throw new Error('Invalid fixture template');
    const revision = String(BigInt(snapshot.projection_revision) + 1n);
    const rowId = 'fixture-live-row';
    const existing = snapshot.rows.find((row) => row.id === rowId);
    const content =
      (existing?.blocks
        .map((block) => ('text' in block ? block.text : ''))
        .join('') ?? '') + text;
    if (content.length > 262144) throw new Error('Fixture text limit reached');
    const record: wire.EventRecord = {
      cursor: `fixture-event-${revision}`,
      event: wire.validateWire<wire.Event>('Event', {
        ...template,
        event_id: `fixture-delta-${id}-${revision}`,
        topic: `conversation.${id}`,
        conversation_id: id,
        server_epoch: snapshot.server_epoch,
        projection_revision: revision,
        source_stream_id: id,
        source_epoch: snapshot.server_epoch,
        source_sequence_start: revision,
        source_sequence_end: revision,
        payload: {
          ...template.payload,
          row_id: rowId,
          render_revision: revision,
          public_text_delta: text,
        },
      }),
    };
    const row: wire.TranscriptRow = {
      id: rowId,
      role: 'assistant',
      render_revision: revision,
      blocks: [{ type: 'text', text: content }],
    };
    this.snapshots.set(id, {
      ...snapshot,
      projection_revision: revision,
      cursor: record.cursor,
      rows: [...snapshot.rows.filter((value) => value.id !== rowId), row].slice(
        -200,
      ),
    });
    this.emit(record);
    return record;
  }
  async subscribe(
    id: string,
    signal?: AbortSignal,
  ): Promise<wire.SubscriptionView> {
    this.available(signal);
    const snapshot = this.snapshots.get(id);
    if (!snapshot) throw { code: 'not_found', status: 404 };
    const subscription_id = `00000000-0000-4000-8000-${String(++this.counters.subscribes).padStart(12, '0')}`;
    this.subscriptions.set(subscription_id, id);
    this.queues.set(subscription_id, []);
    this.counters.active = this.subscriptions.size;
    return {
      subscription_id,
      snapshot: structuredClone(snapshot),
      cursor: snapshot.cursor,
    };
  }
  async *observe(
    subscription: string,
    _cursor: string,
    signal: AbortSignal,
    _notices?: wire.NoticePosition,
  ): AsyncGenerator<
    wire.EventRecord | wire.StreamReset | { notice: wire.NoticeFrame }
  > {
    this.available(signal);
    this.counters.streams += 1;
    this.counters.maxStreams = Math.max(
      this.counters.maxStreams,
      this.counters.streams,
    );
    try {
      if (this.expireReplay) {
        this.expireReplay = false;
        yield { snapshot_required: true, recovery: 'resubscribe' };
        return;
      }
      while (!signal.aborted && this.subscriptions.has(subscription)) {
        this.available(signal);
        const item = this.queues.get(subscription)?.shift();
        if (item) {
          yield item;
          continue;
        }
        await new Promise<void>((resolve) => {
          const wake = () => {
            signal.removeEventListener('abort', wake);
            this.wakes.delete(subscription);
            this.counters.listeners -= 1;
            resolve();
          };
          this.counters.listeners += 1;
          this.wakes.set(subscription, wake);
          signal.addEventListener('abort', wake, { once: true });
        });
      }
    } finally {
      this.counters.streams -= 1;
    }
  }
  emit(record: wire.EventRecord | wire.StreamReset): void {
    this.clock.advance(1);
    for (const [subscription, id] of this.subscriptions) {
      if ('event' in record && record.event.conversation_id !== id) continue;
      const queue = this.queues.get(subscription)!;
      // Slow fixtures reset rather than allowing an unbounded pending queue.
      if (queue.length >= 256)
        queue.splice(0, queue.length, {
          snapshot_required: true,
          recovery: 'resubscribe',
        });
      else queue.push(structuredClone(record));
      this.wakes.get(subscription)?.();
    }
  }
  disconnect(): void {
    this.scenario = 'disconnected';
    [...this.wakes.values()].forEach((wake) => wake());
  }
  /** Deletes a conversation as another window would: it and its subscriptions go, and open streams end. */
  deleteElsewhere(id: string): string[] {
    this.snapshots.delete(id);
    const ended = [...this.subscriptions]
      .filter(([, conversation]) => conversation === id)
      .map(([subscription]) => subscription);
    ended.forEach((subscription) => this.subscriptions.delete(subscription));
    ended.forEach((subscription) => this.wakes.get(subscription)?.());
    return ended;
  }
  async poll(
    subscription: string,
    cursor: string,
    signal?: AbortSignal,
  ): Promise<wire.EventPage> {
    this.available(signal);
    this.counters.polls += 1;
    const records = this.queues.get(subscription) ?? [];
    const snapshot_required = records.some((record) => !('event' in record));
    const events = records
      .splice(0, 256)
      .filter((record): record is wire.EventRecord => 'event' in record);
    const snapshot = snapshot_required
      ? this.snapshots.get(this.subscriptions.get(subscription)!)
      : undefined;
    return {
      snapshot_required,
      ...(snapshot ? { snapshot: structuredClone(snapshot) } : {}),
      events,
      cursor: events.at(-1)?.cursor ?? cursor,
    };
  }
  async acknowledge(
    _subscription: string,
    cursor: string,
    signal?: AbortSignal,
  ): Promise<wire.Acknowledged> {
    this.available(signal);
    this.counters.acks.push(cursor);
    return { acknowledged: true };
  }
  async unsubscribe(
    subscription: string,
    signal?: AbortSignal,
  ): Promise<wire.Unsubscribed> {
    signal?.throwIfAborted();
    if (this.subscriptions.delete(subscription))
      this.counters.unsubscribes += 1;
    this.queues.delete(subscription);
    this.wakes.get(subscription)?.();
    this.counters.active = this.subscriptions.size;
    return { unsubscribed: true };
  }
  async command(
    target: string | null,
    command: wire.Command,
    _key: string,
    signal?: AbortSignal,
  ): Promise<wire.CommandReceipt> {
    this.available(signal);
    this.counters.commands += 1;
    if (command.type === 'conversation.create') {
      const existing = this.receipts.get(command.command_id);
      if (existing) return existing;
      const payload = command.payload as wire.CreatePayload;
      const selected = payload.agent_profile_id
        ? this.profilesData.find(
            (profile) =>
              profile.id === payload.agent_profile_id && profile.enabled,
          )
        : null;
      if (payload.agent_profile_id && !selected)
        throw { code: 'invalid_command', status: 400 };
      const id = `fixture-${command.command_id}`;
      const base = this.conversations[0];
      if (
        payload.project_id &&
        !this.projectsData.some((item) => item.id === payload.project_id)
      )
        throw { code: 'not_found', status: 404 };
      // The project's coordinator (P9): the one it has, or this new chat.
      const leads = payload.coordinator
        ? this.projectsData.find((item) => item.id === payload.project_id)
        : undefined;
      if (payload.coordinator && !leads)
        throw { code: 'invalid_command', status: 422 };
      if (leads?.coordinator_id)
        return {
          command_id: command.command_id,
          conversation_id: leads.coordinator_id,
          status: 'completed',
        };
      if (leads) leads.coordinator_id = id;
      this.conversations.unshift({
        ...base,
        id,
        title: leads
          ? `${leads.name} coordinator`
          : (payload.title ?? 'New conversation'),
        incognito: Boolean(payload.incognito),
        project_id: payload.project_id || null,
      });
      this.snapshots.set(id, {
        ...structuredClone(this.snapshots.get(base.id)!),
        conversation_id: id,
        rows: [],
      });
      const created: wire.CommandReceipt = {
        command_id: command.command_id,
        conversation_id: id,
        status: 'completed',
      };
      this.receipts.set(command.command_id, created);
      return created;
    }
    if (command.type === 'conversation.delete') {
      const index = this.conversations.findIndex((row) => row.id === target);
      if (index < 0) throw { code: 'not_found', status: 404 };
      if (this.conversations[index].revision !== command.expected_revision)
        throw { code: 'revision_conflict', status: 409 };
      const [removed] = this.conversations.splice(index, 1);
      if ((command.payload as { undo?: boolean }).undo)
        this.heldDeletes.set(removed.id, { row: removed, index });
      const deleted: wire.CommandReceipt = {
        command_id: command.command_id,
        conversation_id: target,
        status: 'DeleteCompleted',
      };
      this.receipts.set(command.command_id, deleted);
      return deleted;
    }
    if (command.type === 'conversation.incognito') {
      const row = this.conversations.find((item) => item.id === target);
      if (!row) throw { code: 'not_found', status: 404 };
      if (row.revision !== command.expected_revision)
        throw { code: 'revision_conflict', status: 409 };
      row.incognito = (command.payload as wire.IncognitoPayload).incognito;
      row.revision = String(Number(row.revision) + 1);
    }
    if (command.type === 'conversation.restore') {
      const held = target ? this.heldDeletes.get(target) : undefined;
      if (!held) throw { code: 'restore_expired', status: 409 };
      this.heldDeletes.delete(held.row.id);
      this.conversations.splice(held.index, 0, held.row);
    }
    const receipt: wire.CommandReceipt = {
      command_id: command.command_id,
      conversation_id: target,
      status: 'completed',
    };
    this.receipts.set(command.command_id, receipt);
    return receipt;
  }
  async receipt(
    id: string,
    signal?: AbortSignal,
  ): Promise<wire.CommandReceipt> {
    this.available(signal);
    const result = this.receipts.get(id);
    if (!result) throw { code: 'not_found', status: 404 };
    return result;
  }
  async profiles(
    query: string,
    scope?: string,
    cursor?: string,
    signal?: AbortSignal,
  ): Promise<wire.ProfilePage> {
    this.available(signal);
    const matching = this.profilesData.filter(
      (profile) =>
        (!scope || profile.scope === scope) &&
        `${profile.display_name} ${profile.slug} ${profile.description}`
          .toLowerCase()
          .includes(query.toLowerCase()),
    );
    const offset = cursor ? Number(cursor) : 0;
    return {
      schema_version: 1,
      scope: 'global',
      revision: 'a'.repeat(64),
      items: matching.slice(offset, offset + 50),
      total: matching.length,
      next_cursor: offset + 50 < matching.length ? String(offset + 50) : null,
    };
  }
  async profile(id: string, signal?: AbortSignal): Promise<wire.ProfileDetail> {
    this.available(signal);
    const profile = this.profilesData.find((item) => item.id === id);
    if (!profile) throw { code: 'not_found', status: 404 };
    return {
      schema_version: 1,
      profile: {
        ...profile,
        instruction_edit: {
          mode: 'replace_only',
          stored: profile.instructions_truncated,
        },
      },
    };
  }
  async profileInstructions(
    id: string,
    signal?: AbortSignal,
  ): Promise<wire.ProfileInstructions> {
    this.available(signal);
    const profile = this.profilesData.find((item) => item.id === id);
    if (!profile) throw { code: 'not_found', status: 404 };
    return {
      schema_version: 1,
      profile_id: id,
      revision: profile.revision,
      instructions: profile.instructions_truncated
        ? `Instructions for ${profile.display_name}.`
        : '',
      truncated: false,
    };
  }
  async reviewProfile(
    body: wire.ProfileCommandPayload,
    signal?: AbortSignal,
  ): Promise<wire.ProfileReview> {
    this.available(signal);
    return {
      ...body,
      schema_version: 1,
      changes: {},
      action_digest: 'b'.repeat(64),
      disclosures:
        body.operation === 'delete' ? ['This removes the profile.'] : [],
      review_id: 'c'.repeat(64),
    };
  }
  async executeProfile(
    command: wire.Command,
    signal?: AbortSignal,
  ): Promise<wire.ProfileReceipt> {
    this.available(signal);
    const previous = this.profileReceipts.get(command.command_id);
    if (previous) return previous;
    if (command.type !== 'profile.mutate')
      throw { code: 'invalid_command', status: 400 };
    const payload = command.payload as wire.ProfileCommandWirePayload;
    const index = this.profilesData.findIndex(
      (item) => item.id === payload.profile_id,
    );
    const original = this.profilesData[index];
    if (
      payload.operation !== 'create' &&
      (!original || (payload.operation !== 'duplicate' && !original.editable))
    )
      throw { code: 'invalid_command', status: 400 };
    let result: wire.ProfileSummary | null = null;
    if (payload.operation === 'create' && payload.fields) {
      const fields = payload.fields;
      result = {
        id: `fixture:${fields.slug}`,
        slug: fields.slug,
        display_name: fields.display_name,
        description: fields.description,
        when_to_use: fields.when_to_use,
        scope: 'user',
        surface_scope: 'global',
        source: 'user_created',
        group: '',
        icon: '',
        enabled: fields.enabled,
        editable: true,
        revision: '1',
        capability: fields.capability,
        skills: fields.skills,
        context_mode: fields.context_mode,
        workspace_mode: fields.workspace_mode,
        approval_mode: fields.approval_mode,
        instructions_preview: '',
        instructions_truncated: Boolean(fields.instructions),
      };
      this.profilesData.push(result);
    } else if (payload.operation === 'duplicate' && original) {
      result = {
        ...original,
        id: `fixture:${payload.target_slug}`,
        slug: payload.target_slug!,
        display_name: payload.target_name!,
        source: 'user_created',
        scope: 'user',
        group: '',
        icon: '',
        editable: true,
        revision: '1',
      };
      this.profilesData.push(result);
    } else if (payload.operation === 'delete')
      this.profilesData.splice(index, 1);
    else if (original) {
      result = {
        ...original,
        enabled:
          payload.operation === 'enable'
            ? true
            : payload.operation === 'disable'
              ? false
              : original.enabled,
        ...(payload.operation === 'edit' && payload.fields
          ? {
              ...payload.fields,
              instructions_preview: '' as const,
              instructions_truncated:
                payload.fields.instructions === null
                  ? original.instructions_truncated
                  : Boolean(payload.fields.instructions),
            }
          : {}),
        revision: String(Number(original.revision) + 1),
      };
      this.profilesData[index] = result;
    }
    const receipt: wire.ProfileReceipt = {
      command_id: command.command_id,
      status: 'completed',
      operation: payload.operation,
      profile: result,
      profile_id: result?.id ?? payload.profile_id,
    };
    this.profileReceipts.set(command.command_id, receipt);
    return receipt;
  }
  async upload(
    _conversation: string,
    file: File,
    signal?: AbortSignal,
  ): Promise<wire.AttachmentView> {
    this.available(signal);
    if (file.size > ATTACHMENT_LIMITS.fileBytes)
      throw { code: 'payload_too_large' };
    return {
      ...recorded<wire.AttachmentView>('F-P07', 'AttachmentView')[0],
      name: file.name,
      size_bytes: file.size,
    };
  }
  async download(_reference: string, signal?: AbortSignal): Promise<Blob> {
    this.available(signal);
    return new Blob(['Synthetic fixture download']);
  }
  async attachmentMetadata(
    reference: string,
    signal?: AbortSignal,
  ): Promise<wire.AttachmentView> {
    this.available(signal);
    return {
      ...recorded<wire.AttachmentView>('F-P07', 'AttachmentView')[0],
      attachment_ref: reference,
    };
  }
  async terminalRead(
    _terminal: string,
    cursor: number,
    signal?: AbortSignal,
  ): Promise<wire.NativeTerminalOutput> {
    this.available(signal);
    return {
      cursor,
      latest: cursor,
      truncated: false,
      frames: [],
      status: 'running',
    };
  }
  async terminalInput(
    _terminal: string,
    _data: string,
    signal?: AbortSignal,
  ): Promise<wire.NativeTerminalChanged> {
    this.available(signal);
    return { ok: true };
  }
  async terminalResize(
    _terminal: string,
    _cols: number,
    _rows: number,
    signal?: AbortSignal,
  ): Promise<wire.NativeTerminalChanged> {
    this.available(signal);
    return { ok: true };
  }
  async terminalDisconnect(
    _terminal: string,
    signal?: AbortSignal,
  ): Promise<wire.NativeTerminalClosed> {
    this.available(signal);
    return { disconnected: true };
  }
  /** Buddy at rest: its pack has no pictures here, so it shows its glyph and "Ready". */
  async buddy(
    conversation: string,
    signal?: AbortSignal,
  ): Promise<wire.BuddySnapshot> {
    this.available(signal);
    return buddyAtRest(conversation);
  }
  async globalBuddy(signal?: AbortSignal): Promise<wire.BuddySnapshot> {
    this.available(signal);
    return buddyAtRest(null);
  }
  async buddyPacks(
    _conversation: string,
    _cursor?: string,
    signal?: AbortSignal,
  ): Promise<wire.BuddyPackPage> {
    this.available(signal);
    return {
      revision: 'fixture-packs',
      total: 1,
      packs: [buddyPack(BUDDY_PACK)],
      next_cursor: null,
    };
  }
  async buddyPack(
    _conversation: string,
    pack: string,
    signal?: AbortSignal,
  ): Promise<wire.BuddyPack> {
    this.available(signal);
    return buddyPack(pack);
  }
  async globalBuddyPack(
    pack: string,
    signal?: AbortSignal,
  ): Promise<wire.BuddyPack> {
    this.available(signal);
    return buddyPack(pack);
  }
  clearSession(_preserveResumeIdentity = false): void {
    /* No credential or durable data is retained by fixtures. */
  }
}
