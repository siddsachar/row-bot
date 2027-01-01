import {
  isCommand,
  isEvent,
  validateWire,
  type AppearancePreference,
  type ProjectCreateRequest,
  type ProjectUpdateRequest,
} from '../../../contracts/client-platform/v1/typescript/client';
import {
  aborted,
  ChangeNotSavedError,
  clientError,
  failureStatus,
  notSent,
} from './errors';
import { LiveUpdates } from './live-updates';
import {
  isNetworkFailure,
  networkFailure,
  reportNetworkFailures,
} from './network-failure';
import { Acknowledgements } from './acknowledgements';
import type { DeviceDrafts, Handover, KeptDraft } from './device-drafts';
import { projectionBytes } from './projection-size';
import { noChatShown } from './read-place';
import {
  applyVisibility,
  markModels,
  restoreVisibility,
} from './model-visibility';
import { isPanelDescriptor } from './types';
import { sha256Hex } from '../platform/crypto';
import type {
  AnswerStateChange,
  ClientState,
  WriteTarget,
  OutputFilter,
  PageDecisionWrite,
  PageTheme,
  RowBotSandboxCreate,
  VideoBrand,
  VideoProjectChange,
  VideoProjectMake,
  VideoSceneApproval,
  VideoProjectExport,
  DictationScope,
  DictationHandle,
  DictationResult,
  ArtifactSetupOptions,
  ClientPanelSuggestion,
  ClientTransport,
  Command,
  CommandReceipt,
  EventRecord,
  Snapshot,
  SubscriptionView,
  TranscriptPage,
  OnboardingCommand,
  UpdateCommand,
  MigrationScanRequest,
  MigrationApplyReviewRequest,
  MigrationApplyCommand,
  GitHubAccessCommand,
  AccountAuthCommand,
  XPostEdit,
  SaveOfferRequest,
  ContextUsageView,
} from './types';

/** When Row-Bot is asked again about a message a page closed on. */
const SENDING_CHECKS_MS = [1_000, 4_000, 15_000];

const INITIAL: ClientState = {
  status: 'loading',
  error: null,
  connection: 'none',
  handshake: null,
  conversations: [],
  typedConversations: null,
  hasMoreConversations: false,
  loadingConversations: false,
  conversationListError: null,
  selectedConversationId: null,
  conversation: null,
  projection: null,
  workspace: null,
  activity: [],
  history: null,
  historyFocus: null,
  earlier: [],
  earlierAvailable: false,
  loadingEarlier: false,
  search: null,
  searching: false,
  draftStatus: 'saved',
  hasMoreTranscript: false,
  loadingConversation: false,
  suggestions: [],
  revision: 0,
};
/**
 * A lost conversation stream tries again after these, then every 30 s, and
 * never gives up while the window is open (SB9): it used to stop after about
 * 21 s and wait for the person to press Reconnect.
 */
const DELAYS = [1000, 2000, 5000, 10_000];
export const RECONNECT_CEILING_MS = 30_000;
/** The wait before the stream's `failures`-th retry: jittered, never over the ceiling. */
export function reconnectDelay(failures: number, random: number): number {
  const base =
    failures >= 1 && failures <= DELAYS.length
      ? DELAYS[failures - 1]
      : RECONNECT_CEILING_MS;
  const jitter = 0.8 + Math.max(0, Math.min(1, random || 0)) * 0.2;
  return Math.min(RECONNECT_CEILING_MS, base * jitter);
}
/**
 * After a server restart or an expired session the client handshakes again
 * by itself (B110): a lost session gets a few quick tries, and an
 * unreachable server is probed every few seconds while the window is visible.
 */
const RECOVERY_DELAYS = [500, 1500, 3000, 5000];
const SESSION_RECOVERY_ATTEMPTS = 3;
/**
 * How long each handshake waits for its answer before it is given up and
 * asked again (U138): one a restart or a change of network swallowed never
 * answers. The last goes on. They grow, so a slow start gets its answer in, and
 * a Mac waiting for its Keychain question isn't asked over and over.
 */
export const HANDSHAKE_LIMITS_MS = [12000, 20000, 30000, 60000];
/** The page opens with what has arrived this long after the handshake; the rest shows when it comes. */
export const FIRST_READS_LIMIT_MS = 10000;
/**
 * A read of the sidebar's list without an answer for this long counts as lost,
 * and goes again. Each try waits longer, so a slow computer's list gets in.
 */
export const LIST_LIMITS_MS = [30000, 60000, 120000, 300000];
/** The server's largest conversation page (`GET /conversations?limit=`). */
const LIBRARY_PAGE = 200;
/** With no conversation stream open, background notices are read this often. */
const NOTICE_READ_MS = 30000;
/**
 * A burst of `conversations` signals (a turn starting: its name, its state,
 * the chat moving up) reads the sidebar's list once. The first signal opens
 * this window, later ones join it, and the list is read at its end: at most
 * one read a second, and never more than a second late.
 */
export const LIST_SIGNAL_WINDOW_MS = 1000;
/** A read of the sidebar's list that the line lost goes again after this, until one arrives. */
export const LIST_AGAIN_MS = 4000;
/** One check, or one provider connected, tells of itself more than once: read once. */
export const MODELS_SIGNAL_WINDOW_MS = 300;
/**
 * Reads the first screen doesn't show (Monitor's counts, Buddy, Proactive,
 * voice, profiles) start this long after it is up: the list is read and the
 * open conversation, if any, is connected (`afterFirstScreen`). By then the
 * open conversation's own reads have gone.
 */
export const FIRST_SCREEN_SETTLE_MS = 300;
/** And at most this long after the handshake, so a slow open never holds them. */
export const FIRST_SCREEN_LONGEST_MS = 3000;
const NOTICE_POSITION_KEY = 'row-bot.notices.v1';

/** A message of the person's: refused only over a version, it goes once more by itself. */
const MESSAGES = new Set<Command['type']>([
  'conversation.submit',
  'conversation.steer',
]);

/** The person's changes to how a chat works: when one fails, a message sent after it doesn't go without it. */
const COUNTS = new Set<Command['type']>([
  'conversation.controls',
  'conversation.incognito',
  'conversation.apps',
  'conversation.skills',
  'conversation.bind',
  'conversation.unbind',
  'resource.setup',
  'resource.continue',
  'resource.delete',
]);
/** Their other changes to a chat: a message waits for them, whether or not they work out. */
const WAITED_FOR = new Set<Command['type']>([
  'conversation.rename',
  'resource.rename',
  'resource.discard',
]);

/** What the person saw as they pressed Send; a message never goes under anything else. */
export interface SeenChat {
  approval_mode?: string;
  incognito?: boolean;
}
interface IntentOptions {
  onReceipt?: (receipt: CommandReceipt) => void;
  /** For a message: what `controlsSettled` answered. */
  seen?: SeenChat;
}
/** A change of the person's own to a chat, while it is being saved. */
interface OwnChange {
  /** What went wrong with it (undefined when nothing did), and the revision it made. */
  done: Promise<{ failed?: unknown; revision?: string | null }>;
  chosen: ChosenInChat;
  /** A control that saves it itself, trying again when it has to. */
  control?: Command['type'];
}
/** What the person chose; another agent can bring a stricter approval level of its own. */
interface ChosenInChat extends SeenChat {
  agent?: boolean;
}
/** The approval levels, the strictest first. */
const LEVELS = ['block', 'approve', 'auto', 'full'];

/** Whether a chat's revision is a later one than another of the same chat. */
function newerRevision(value: string, than: string): boolean {
  return (
    /^\d+$/.test(value) && /^\d+$/.test(than) && BigInt(value) > BigInt(than)
  );
}

function olderRevision(one: string, other: string): string {
  return newerRevision(one, other) ? other : one;
}

/**
 * The last notice this device showed, per start of the server (its epoch).
 * Kept per device, not per window: a start-up warning (a plugin that did not
 * load) shows once after each start, not in every window opened since;
 * Monitor › Start-up keeps listing it.
 */
function readNoticePosition(): { after: number; epoch: string } {
  try {
    const value = JSON.parse(
      window.localStorage.getItem(NOTICE_POSITION_KEY) ?? 'null',
    ) as { after?: unknown; epoch?: unknown } | null;
    if (
      value &&
      typeof value.epoch === 'string' &&
      value.epoch.length <= 128 &&
      Number.isSafeInteger(value.after) &&
      (value.after as number) >= 0
    )
      return { after: value.after as number, epoch: value.epoch };
  } catch {
    // No storage: this window shows each notice once while it stays open.
  }
  return { after: 0, epoch: '' };
}

/**
 * A live per-call context count carries no breakdown (B7): the one from the
 * last settled reply stays while the conversation, model and mode are the same.
 */
function withKeptBreakdown(
  previous: ContextUsageView | null | undefined,
  next: ContextUsageView,
): ContextUsageView {
  if (
    next.breakdown ||
    !previous?.breakdown ||
    next.state === 'unknown' ||
    previous.conversation_id !== next.conversation_id ||
    previous.model_ref !== next.model_ref ||
    previous.scope !== next.scope
  )
    return next;
  return { ...next, breakdown: previous.breakdown };
}

/** This device's IANA zone ("Europe/London"), or undefined when the browser won't say. */
function deviceTimeZone(): string | undefined {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
}

function wait(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const cancel = () => {
      clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    };
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', cancel);
      resolve();
    }, ms);
    signal.addEventListener('abort', cancel, { once: true });
  });
}

function intentVerifier(
  target: string | null,
  command: Command,
): Promise<string> {
  // As Row-Bot compares them: not by the session, which can change while the line is down.
  const canonical = JSON.stringify(
    [target, { ...command, client_session_id: '' }],
    (_key, value: unknown) => {
      if (value && typeof value === 'object' && !Array.isArray(value)) {
        return Object.fromEntries(
          Object.entries(value).sort(([a], [b]) => a.localeCompare(b)),
        );
      }
      return value;
    },
  );
  return sha256Hex(new TextEncoder().encode(canonical));
}

/** A BroadcastChannel (or a test double) shared by same-origin windows. */
export type DraftChannel = Pick<
  BroadcastChannel,
  'postMessage' | 'addEventListener' | 'removeEventListener' | 'close'
>;

/** Rows kept above the live window as it moves on; older ones load by scrolling up. */
const MAX_EARLIER_ROWS = 400;

/**
 * Live steps and what they made belong to their own turn: once another begins
 * they are saved, and the newest rows may no longer hold them to say so.
 */
function turnActivity(
  activity: ClientState['activity'],
  before: Snapshot | null,
  after: Snapshot,
): ClientState['activity'] {
  const ended = before?.generation;
  if (
    !ended ||
    !after.generation ||
    ended.generation_id === after.generation.generation_id ||
    // An approval's answer carries the same turn on under a new generation.
    ended.status === 'waiting_approval'
  )
    return activity;
  // A wait for the model (P1-6c) is only ever its own turn's.
  return activity.filter(
    ({ event }) =>
      event.type !== 'tool.activity' &&
      event.type !== 'media.available' &&
      event.type !== 'generation.wait',
  );
}

/** Ctrl+K's message search stops at this many hits, or after this many pages (800 chats). */
const SEARCH_HITS = 20;
const SEARCH_PAGES = 25;

/** A chat asked for ahead of its page is asked for again when its page takes longer than this. */
const ASKED_AHEAD_MS = 10_000;

/** One authenticated connection owner. Presentation stores never receive session proofs. */
export class ClientController {
  private state: ClientState = { ...INITIAL };
  private listeners = new Set<() => void>();
  private lifetime = new AbortController();
  private selection = new AbortController();
  /** A chat already asked for, until its page picks it. */
  private ahead: {
    id: string;
    at: number;
    lifetime: AbortController;
    abort: AbortController;
    draft: string | undefined;
    answer: Promise<import('./types').ConversationOpenView>;
  } | null = null;
  private observer: AbortController | null = null;
  private activeSubscription: string | null = null;
  private startPromise: Promise<void> | null = null;
  private reconnectPromise: Promise<void> | null = null;
  private authenticationNumber = 0;
  private visible = true;
  private recoveryAttempts = 0;
  // Re-handshakes refused as unauthorized. Kept apart from outage probes so a
  // long outage does not use up the tries a restarted server needs (B110).
  private sessionRecoveries = 0;
  private noticePosition = readNoticePosition();
  private noticeListeners = new Set<
    (notice: import('./types').Notice) => void
  >();
  // Notices read before the window listens (the first read happens while
  // the app is still mounting), handed to the first listener.
  private heldNotices: import('./types').Notice[] = [];
  private noticeTimer: ReturnType<typeof setInterval> | null = null;
  /** The conversation to reopen once a lost session is replaced. */
  private recoverySelection: string | null = null;
  /** Unsaved drafts kept aside while there is no session. */
  private unsavedDrafts = new Map<
    string,
    { text: string; attachments: import('./types').AttachmentView[] }
  >();
  private recoveryTimer: ReturnType<typeof setTimeout> | null = null;
  private online = true;
  private disposed = false;
  /** A frame that will show the streamed text applied since the last notice (A5). */
  private streamFrame: number | null = null;
  private retiredSubscriptions = new Set<string>();
  private selectionNumber = 0;
  private dictationStartNumber = 0;
  private dictationLease: string | null = null;
  private appliedDictation: string | null = null;
  private conversationCursor: string | undefined;
  private conversationListNumber = 0;
  private typedCursor: string | undefined;
  private typedListNumber = 0;
  private transcriptCursor: string | undefined;
  /** Where the server last saw the oldest row shown. */
  private earlierCursor: string | undefined;
  private transcriptRequest = false;
  private searchNumber = 0;
  private historyNumber = 0;
  private drafts = new Map<
    string,
    { text: string; attachments: import('./types').AttachmentView[] }
  >();
  private draftRevisions = new Map<string, string>();
  private draftWrites = new Set<string>();
  private dirtyDrafts = new Set<string>();
  /** Edits made here, per chat: a draft read back from the server is none. */
  private draftEditCounts = new Map<string, number>();
  private draftStates = new Map<string, ClientState['draftStatus']>();
  /** Keeps unsent text in this browser until Row-Bot has it. */
  private device: DeviceDrafts | null = null;
  /** The Row-Bot whose drafts this page has read back from this browser. */
  private deviceRead = '';
  /** The saved draft a draft read back from this browser was written over. */
  private keptOver = new Map<string, string | null>();
  /** Messages on their way: their text stays in this browser until they arrive. */
  private sending = new Map<string, NonNullable<KeptDraft['sending']>>();
  /** What each save on its way to Row-Bot carries: found there later, it is no one else's. */
  private saving = new Map<string, { text: string; refs: string[] }>();
  /** Whether a chat made or switched here is incognito, which the list may not show yet. */
  private madeIncognito = new Map<string, boolean>();
  /** Chats whose unsent text was written while they were incognito: Row-Bot never gets it as a draft. */
  private windowDrafts = new Set<string>();
  /** Text Row-Bot gave this window, kept here but not shown until Row-Bot has deleted its own copy. */
  private handovers = new Map<string, Handover>();
  private handingOver = new Set<string>();
  private seen = new Set<string>();
  private sequences = new Map<string, bigint>();
  private commandClaims = new Map<
    string,
    {
      verifier: Promise<string>;
      result: Promise<CommandReceipt>;
      failed: boolean;
      settled: boolean;
    }
  >();
  readonly metrics = {
    appliedEvents: 0,
    duplicateEvents: 0,
    resets: 0,
    reconnects: 0,
    polls: 0,
    acknowledgements: 0,
    notifications: 0,
    maxBatch: 0,
  };

  private readonly transport: ClientTransport;
  /**
   * App-wide live updates (B407): `live.subscribe(topic, onChange)` hears
   * when background state changes on the server. See `live-updates.ts`.
   */
  readonly live: LiveUpdates;
  private liveUpdates = true;
  /**
   * Told when an answer isn't one this page understands: Row-Bot was updated
   * while the page stayed open, and its new build does.
   */
  onRefusedAnswer: () => void = () => undefined;
  /**
   * A window that never shows app-wide state (Buddy's stage and pill) opens
   * no live-updates stream: the app's windows share six connections to the
   * server. Call before `start`.
   */
  withoutLiveUpdates(): void {
    this.liveUpdates = false;
    this.live.stop();
  }
  constructor(
    transport: ClientTransport,
    private readonly random: () => number = Math.random,
  ) {
    this.transport = reportNetworkFailures(transport);
    this.live = new LiveUpdates(this.transport, undefined, random);
    this.live.onDrop = (error) => this.liveDropped(error);
    // A run started in the background, a conversation named, pinned or
    // deleted elsewhere: the sidebar shows it within a second.
    this.live.subscribe('conversations', () => this.conversationsChanged());
    // A model's check ended, or a provider or server was added: the pickers
    // and the open chat know its model can answer without a reload.
    this.live.subscribe('models', () => this.modelsChanged());
    // "Row-Bot sent you …" shows at once where no conversation stream carries it.
    this.live.subscribe('notices', () => void this.readNotices());
  }
  getSnapshot = (): ClientState => this.state;
  getSelectionVersion = (): number => this.selectionNumber;
  dictationScope(): DictationScope | null {
    return this.state.loadingConversation ? null : this.voiceControlsScope();
  }
  /**
   * The scope a chat's Dictate and Talk are drawn for: also while the chat
   * opens, so they hold their place in the composer from its first frame
   * (drawn later, they pushed its actions aside). They act only once
   * dictationScope() gives the same scope: every voice call checks it.
   */
  voiceControlsScope(): DictationScope | null {
    const { handshake, selectedConversationId, status } = this.state;
    if (
      !handshake ||
      !selectedConversationId ||
      status !== 'ready' ||
      this.disposed
    )
      return null;
    return {
      conversationId: selectedConversationId,
      clientSessionId: handshake.client_session_id,
      serverEpoch: handshake.server_epoch,
      selectionKey: String(this.selectionNumber),
    };
  }
  private sameDictationScope(scope: DictationScope): boolean {
    const current = this.dictationScope();
    return Boolean(
      current &&
      Object.keys(current).every(
        (key) =>
          current[key as keyof DictationScope] ===
          scope[key as keyof DictationScope],
      ),
    );
  }
  private asked = new Map<
    string,
    { session: string | undefined; at: number; value: Promise<unknown> }
  >();
  /** Reads, unless the same was asked within the last `recent` milliseconds: then that answer serves. */
  private async readOrRecent<T>(
    what: string,
    read: () => Promise<T>,
    recent: number,
    signal?: AbortSignal,
  ): Promise<T> {
    const session = this.state.handshake?.client_session_id;
    const last = this.asked.get(what);
    if (last && last.session === session && Date.now() - last.at < recent) {
      const value = await last.value.catch(() => null);
      signal?.throwIfAborted();
      if (value) return value as T;
    }
    const value = read();
    this.asked.set(what, { session, at: Date.now(), value });
    return value;
  }
  /** What voice can do here: several parts of the screen ask as it opens. */
  dictationCapability(signal?: AbortSignal, recent = false) {
    return this.readOrRecent(
      'voice',
      () => this.readDictationCapability(signal),
      recent ? 10_000 : 0,
      signal,
    );
  }
  private async readDictationCapability(signal?: AbortSignal) {
    return (
      this.transport.dictationCapability?.(signal) ?? {
        schema_version: 1 as const,
        browser_dictation_available: false,
        native_capture_available: false as const,
        reason: 'host_unavailable' as const,
        talk_available: false,
        realtime_available: false,
        talk_reason: 'host_unavailable',
        realtime_reason: 'host_unavailable',
        read_aloud_reason: 'host_unavailable',
        live_providers: [],
        wake_reason: 'host_unavailable',
        wake_on: false,
      }
    );
  }
  private voiceHandle(
    scope: DictationScope,
    handle: DictationHandle,
    cleanup = false,
  ) {
    const h = this.state.handshake;
    if (
      !h ||
      h.client_session_id !== scope.clientSessionId ||
      h.server_epoch !== scope.serverEpoch ||
      handle.conversation_id !== scope.conversationId ||
      handle.server_epoch !== scope.serverEpoch ||
      (!cleanup && !this.sameDictationScope(scope))
    )
      throw { code: 'voice_session_expired' };
  }
  /**
   * A stop the network lost is sent once the page is back: until the server
   * hears it, voice stays held for a page that runs none. Sent late, it names
   * a session that is over and changes nothing.
   */
  private async stopVoice<T>(stop: () => Promise<T>): Promise<T> {
    try {
      return await stop();
    } catch (error) {
      if (isNetworkFailure(error) || !this.state.handshake) {
        let away = this.state.status !== 'ready';
        const unsubscribe = this.subscribe(() => {
          if (this.state.status !== 'ready') away = true;
          else if (away) {
            unsubscribe();
            void this.stopVoice(stop).catch(() => undefined);
          }
        });
      }
      throw error;
    }
  }
  async startTalk(
    scope: DictationScope,
    body: import('./types').TalkStart,
    signal: AbortSignal,
  ) {
    if (!this.sameDictationScope(scope) || !this.transport.startTalk)
      throw { code: 'voice_session_expired' };
    const result = await this.transport.startTalk(
      scope.conversationId,
      body,
      signal,
    );
    validateWire('TalkStarted', result);
    if (
      result.snapshot.handle.conversation_id !== scope.conversationId ||
      result.snapshot.handle.server_epoch !== scope.serverEpoch
    )
      throw { code: 'protocol_incompatible' };
    return result;
  }
  stopTalk(
    scope: DictationScope,
    handle: DictationHandle,
    signal?: AbortSignal,
  ) {
    return this.stopVoice(async () => {
      this.voiceHandle(scope, handle, true);
      if (!this.transport.stopTalk) throw { code: 'capability_unavailable' };
      const result = await this.transport.stopTalk(handle, signal);
      validateWire('TalkSnapshot', result);
      return result;
    });
  }
  async talkTicket(
    scope: DictationScope,
    handle: DictationHandle,
    signal?: AbortSignal,
  ) {
    this.voiceHandle(scope, handle);
    if (!this.transport.talkTicket) throw { code: 'capability_unavailable' };
    const result = await this.transport.talkTicket(handle, signal);
    validateWire('VoiceTicket', result);
    return result;
  }
  openVoiceSocket(scope: DictationScope) {
    if (!this.sameDictationScope(scope) || !this.transport.openVoiceSocket)
      throw { code: 'capability_unavailable' };
    return this.transport.openVoiceSocket();
  }
  /** "Hey Row-Bot": a ticket for the voice socket's wake mode, and the socket. */
  async wakeTicket(signal?: AbortSignal) {
    if (!this.transport.wakeTicket || !this.transport.openVoiceSocket)
      throw { code: 'capability_unavailable' };
    const result = await this.transport.wakeTicket(signal);
    validateWire('VoiceTicket', result);
    return result;
  }
  openWakeSocket() {
    if (!this.transport.openVoiceSocket)
      throw { code: 'capability_unavailable' };
    return this.transport.openVoiceSocket();
  }
  async startRealtime(
    scope: DictationScope,
    body: import('./types').TalkStart,
    signal: AbortSignal,
  ) {
    if (!this.sameDictationScope(scope) || !this.transport.startRealtime)
      throw { code: 'voice_session_expired' };
    const result = await this.transport.startRealtime(
      scope.conversationId,
      body,
      signal,
    );
    validateWire('RealtimeStart', result);
    if (
      result.snapshot.handle.conversation_id !== scope.conversationId ||
      result.snapshot.handle.server_epoch !== scope.serverEpoch
    )
      throw { code: 'protocol_incompatible' };
    return result;
  }
  stopRealtime(
    scope: DictationScope,
    handle: DictationHandle,
    signal?: AbortSignal,
  ) {
    return this.stopVoice(async () => {
      this.voiceHandle(scope, handle, true);
      if (!this.transport.stopRealtime)
        throw { code: 'capability_unavailable' };
      const result = await this.transport.stopRealtime(handle, signal);
      validateWire('RealtimeSnapshot', result);
      if (
        Object.keys(handle).some(
          (key) =>
            result.handle[key as keyof DictationHandle] !==
            handle[key as keyof DictationHandle],
        )
      )
        throw { code: 'protocol_incompatible' };
      return result;
    });
  }
  async realtimeTicket(
    scope: DictationScope,
    handle: DictationHandle,
    signal?: AbortSignal,
  ) {
    this.voiceHandle(scope, handle);
    if (!this.transport.realtimeTicket)
      throw { code: 'capability_unavailable' };
    const result = await this.transport.realtimeTicket(handle, signal);
    validateWire('VoiceTicket', result);
    return result;
  }
  openLiveSocket(scope: DictationScope) {
    if (!this.sameDictationScope(scope) || !this.transport.openLiveSocket)
      throw { code: 'capability_unavailable' };
    return this.transport.openLiveSocket();
  }
  async speechTest(signal: AbortSignal) {
    if (!this.transport.speechTest) throw { code: 'capability_unavailable' };
    return this.transport.speechTest(signal);
  }
  async readAloud(
    conversationId: string,
    messageId: string,
    part: number,
    signal: AbortSignal,
  ) {
    if (!this.transport.readAloud) throw { code: 'capability_unavailable' };
    return this.transport.readAloud(conversationId, messageId, part, signal);
  }
  async realtimeExchange(
    scope: DictationScope,
    handle: DictationHandle,
    sdp: string,
    signal: AbortSignal,
  ) {
    this.voiceHandle(scope, handle);
    if (!this.transport.realtimeExchange)
      throw { code: 'capability_unavailable' };
    const result = await this.transport.realtimeExchange(handle, sdp, signal);
    this.voiceHandle(scope, handle);
    return result;
  }
  async startDictation(
    scope: DictationScope,
    requestId: string,
    signal: AbortSignal,
  ) {
    if (!this.sameDictationScope(scope) || !this.transport.startDictation)
      throw { code: 'voice_session_expired' };
    const ticket = ++this.dictationStartNumber;
    const result = await this.transport.startDictation(
      scope.conversationId,
      requestId,
      signal,
    );
    validateWire('DictationSnapshot', result);
    if (
      this.sameDictationScope(scope) &&
      ticket === this.dictationStartNumber &&
      !signal.aborted
    ) {
      if (
        result.handle.conversation_id !== scope.conversationId ||
        result.handle.server_epoch !== scope.serverEpoch
      )
        throw { code: 'protocol_incompatible' };
      if (this.dictationLease !== result.handle.lease_id) {
        this.dictationLease = result.handle.lease_id;
        this.appliedDictation = null;
      }
    }
    // Return a late handle so the captured component can stop that exact lease.
    return result;
  }
  async transcribeDictation(
    scope: DictationScope,
    handle: DictationHandle,
    utterance: string,
    audio: Blob,
    signal: AbortSignal,
  ) {
    if (
      !this.sameDictationScope(scope) ||
      handle.conversation_id !== scope.conversationId ||
      handle.server_epoch !== scope.serverEpoch ||
      !this.transport.transcribeDictation
    )
      throw { code: 'voice_session_expired' };
    const result = await this.transport.transcribeDictation(
      handle,
      utterance,
      audio,
      signal,
    );
    validateWire('DictationResult', result);
    if (
      result.utterance_id !== utterance ||
      (Object.keys(handle) as Array<keyof DictationHandle>).some(
        (key) => result.snapshot.handle[key] !== handle[key],
      )
    )
      throw { code: 'protocol_incompatible' };
    return result;
  }
  stopDictation(
    scope: DictationScope,
    handle: DictationHandle,
    signal?: AbortSignal,
  ) {
    return this.stopVoice(async () => {
      const current = this.state.handshake;
      if (
        !current ||
        current.client_session_id !== scope.clientSessionId ||
        current.server_epoch !== scope.serverEpoch ||
        handle.conversation_id !== scope.conversationId ||
        handle.server_epoch !== scope.serverEpoch ||
        !this.transport.stopDictation
      )
        throw { code: 'voice_session_expired' };
      const result = await this.transport.stopDictation(handle, signal);
      validateWire('DictationSnapshot', result);
      if (
        (Object.keys(handle) as Array<keyof DictationHandle>).some(
          (key) => result.handle[key] !== handle[key],
        )
      )
        throw { code: 'protocol_incompatible' };
      return result;
    });
  }
  applyDictation(
    scope: DictationScope,
    result: DictationResult,
  ): 'applied' | 'stale' | 'draft_full' {
    if (result.snapshot.state !== 'completed' || !result.snapshot.quiesced)
      return 'stale';
    if (
      !this.sameDictationScope(scope) ||
      result.snapshot.handle.lease_id !== this.dictationLease ||
      result.snapshot.handle.conversation_id !== scope.conversationId ||
      result.snapshot.handle.server_epoch !== scope.serverEpoch
    )
      return 'stale';
    const identity = `${result.snapshot.handle.lease_id}:${result.utterance_id}`;
    if (identity === this.appliedDictation) return 'applied';
    const draft = this.getDraft(scope.conversationId);
    const addition = result.text.trim();
    const text = addition
      ? `${draft.text}${draft.text && !/\s$/.test(draft.text) ? ' ' : ''}${addition}`
      : draft.text;
    if (text.length > 200000) return 'draft_full';
    this.appliedDictation = identity;
    if (addition) this.setDraft(scope.conversationId, { ...draft, text });
    return 'applied';
  }
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };
  private update(patch: Partial<ClientState>, streamed = false): void {
    if (this.disposed) return;
    if (
      patch.projection &&
      (patch.projection.rows.length > 200 ||
        projectionBytes(patch.projection) > 2 * 1024 * 1024)
    ) {
      throw new Error('protocol_incompatible');
    }
    this.state = { ...this.state, ...patch, revision: this.state.revision + 1 };
    // A long reply streams in thousands of pieces. Each re-rendered and laid
    // out the whole chat, so it showed slower and slower (A5): its text is
    // shown once a frame instead. Anything else shows at once, with it.
    if (streamed) {
      this.streamFrame ??= requestAnimationFrame(() => {
        this.streamFrame = null;
        this.notify();
      });
      return;
    }
    if (this.streamFrame !== null) cancelAnimationFrame(this.streamFrame);
    this.streamFrame = null;
    this.notify();
  }
  private notify(): void {
    if (this.disposed) return;
    this.metrics.notifications += 1;
    this.noteFirstScreen();
    this.listeners.forEach((listener) => listener());
  }
  private failed(error: unknown): void {
    if (aborted(error) || this.disposed) return;
    const safe = clientError(error);
    // Row-Bot not answering while this device is online is an outage that
    // mends itself (SB9): reconnecting, not the red banner kept for an
    // offline device (R12).
    const failure = failureStatus(safe);
    if (failure === 'incompatible') this.onRefusedAnswer();
    const status =
      failure === 'disconnected' && this.online ? 'reconnecting' : failure;
    if (status === 'unauthorized' || status === 'incompatible') {
      this.recoverySelection =
        this.state.selectedConversationId ?? this.recoverySelection;
      this.authenticationNumber += 1;
      this.selectionNumber += 1;
      this.lifetime.abort();
      this.lifetime = new AbortController();
      this.selection.abort();
      this.stopObservation();
      this.live.stop();
      this.transport.clearSession();
      this.keptLibrary = null;
      this.sidebarRead = false;
      // Nothing private stays visible without a session. What the person
      // typed and had not saved yet is kept aside and comes back only when
      // a new session opens (a restart, an expired session), never for a
      // device that cannot sign in again.
      for (const id of this.dirtyDrafts) {
        const draft = this.drafts.get(id);
        if (draft) this.unsavedDrafts.set(id, draft);
        const over = this.draftRevisions.get(id);
        if (over) this.keptOver.set(id, over);
      }
      this.drafts.clear();
      this.draftRevisions.clear();
      this.update({
        handshake: null,
        lastHandshake: null,
        conversations: [],
        typedConversations: this.state.typedConversations && {
          ...this.state.typedConversations,
          rows: [],
          hasMore: true,
          loading: false,
          error: null,
        },
        conversationListError: null,
        conversation: null,
        projection: null,
        workspace: null,
        activity: [],
        history: null,
        earlier: [],
        earlierAvailable: false,
        loadingEarlier: false,
        search: null,
        selectedConversationId: null,
        suggestions: [],
        hasMoreConversations: false,
        hasMoreTranscript: false,
      });
    }
    this.update({
      status,
      error: safe,
      connection: 'none',
      loadingConversation: false,
      loadingConversations: false,
    });
    this.scheduleRecovery();
  }
  /**
   * The window's own stream failed, as on Home with no conversation open
   * (R12): Row-Bot not answering shows the calm Reconnecting notice there
   * too, not "Connected". Only a failure to reach Row-Bot counts, never a
   * stream that merely ended, and only while all was well.
   */
  private liveDropped(error: unknown): void {
    if (this.disposed || !this.online || this.state.status !== 'ready') return;
    if (aborted(error)) return;
    if (failureStatus(clientError(error)) !== 'disconnected') return;
    this.failed(error);
  }
  /**
   * A read of the open conversation failed. One deleted meanwhile (here or
   * on another client) closes like a deleted stream does; anything else is
   * a failure of the connection.
   */
  private conversationFailed(id: string, error: unknown): void {
    const code = aborted(error) ? '' : clientError(error).code;
    if (code === 'not_found' || code === 'conversation_deleting')
      this.forgetConversation(id);
    else this.failed(error);
  }
  private scheduleRecovery(): void {
    const status = this.state.status;
    if (
      this.disposed ||
      !this.online ||
      this.recoveryTimer ||
      (status !== 'unauthorized' && status !== 'reconnecting') ||
      (status === 'unauthorized' &&
        this.sessionRecoveries >= SESSION_RECOVERY_ATTEMPTS)
    )
      return;
    const attempt =
      status === 'unauthorized'
        ? this.sessionRecoveries
        : this.recoveryAttempts;
    const delay =
      RECOVERY_DELAYS[Math.min(attempt, RECOVERY_DELAYS.length - 1)];
    if (status === 'unauthorized') this.sessionRecoveries += 1;
    else this.recoveryAttempts += 1;
    this.recoveryTimer = setTimeout(() => {
      this.recoveryTimer = null;
      const current = this.state.status;
      // A hidden window resumes probing when it is shown again.
      if (
        this.disposed ||
        !this.online ||
        !this.visible ||
        (current !== 'unauthorized' && current !== 'reconnecting')
      )
        return;
      void this.reconnect();
    }, delay);
  }
  /** Background notices, each once per window (see `application/app_notices`). */
  onNotice = (
    listener: (notice: import('./types').Notice) => void,
  ): (() => void) => {
    this.noticeListeners.add(listener);
    const held = this.heldNotices;
    this.heldNotices = [];
    for (const notice of held) listener(notice);
    if (held.length) this.rememberShownNotices();
    return () => {
      this.noticeListeners.delete(listener);
    };
  };
  private receiveNotices(
    epoch: string,
    notices: readonly import('./types').Notice[],
  ): void {
    if (!epoch || this.disposed) return;
    if (epoch !== this.noticePosition.epoch)
      this.noticePosition = { after: 0, epoch };
    const fresh = notices
      .filter((notice) => notice.id > this.noticePosition.after)
      .sort((a, b) => a.id - b.id);
    if (!fresh.length) return;
    this.noticePosition = { epoch, after: fresh.at(-1)!.id };
    if (!this.noticeListeners.size) {
      this.heldNotices = [...this.heldNotices, ...fresh].slice(-20);
      return;
    }
    for (const notice of fresh)
      this.noticeListeners.forEach((listener) => listener(notice));
    this.rememberShownNotices();
  }
  /**
   * Only notices a window showed count as seen on this device, so a window
   * that never shows them (the desktop Buddy) cannot swallow them.
   */
  private rememberShownNotices(): void {
    try {
      window.localStorage.setItem(
        NOTICE_POSITION_KEY,
        JSON.stringify(this.noticePosition),
      );
    } catch {
      // Kept in memory for this window.
    }
  }
  /** Read notices while no conversation stream carries them (Home, Settings). */
  private async readNotices(): Promise<void> {
    if (
      this.disposed ||
      !this.online ||
      !this.visible ||
      !this.state.handshake ||
      this.activeSubscription ||
      !this.transport.notices
    )
      return;
    try {
      const page = await this.transport.notices(
        this.noticePosition,
        this.lifetime.signal,
      );
      this.receiveNotices(page.server_epoch, page.notices);
    } catch {
      // The next read, or the next conversation stream, delivers them.
    }
  }
  private startNoticeReads(): void {
    if (this.noticeTimer || this.disposed || !this.transport.notices) return;
    this.noticeTimer = setInterval(
      () => void this.readNotices(),
      NOTICE_READ_MS,
    );
  }
  /** Background notices and start-up warnings, for Monitor. */
  notices = (signal?: AbortSignal) =>
    this.query(() => this.transport.notices?.(undefined, signal));
  private cancelRecovery(): void {
    if (this.recoveryTimer) clearTimeout(this.recoveryTimer);
    this.recoveryTimer = null;
  }
  /**
   * A fresh native attestation for this session. Handshaking again on the
   * same session issues one to a local owner; the native bridge exchanges it
   * to renew a long-lived window's lease (B99). Null when unavailable.
   */
  async nativeAttestation(signal?: AbortSignal): Promise<string | null> {
    const current = this.state.handshake;
    if (this.disposed || !current) return null;
    const view = validateWire<import('./types').HandshakeView>(
      'HandshakeView',
      await this.transport.connect(signal ?? this.lifetime.signal),
    );
    if (
      view.client_session_id !== current.client_session_id ||
      view.instance_id !== current.instance_id ||
      !view.native_adapter?.available
    )
      return null;
    return view.native_adapter.attestation ?? null;
  }
  start(): Promise<void> {
    if (this.disposed || !this.online) return Promise.resolve();
    if (this.startPromise) return this.startPromise;
    this.startPromise = this.bootstrap();
    return this.startPromise;
  }
  private firstScreenTimer: ReturnType<typeof setTimeout> | null = null;
  private firstScreenAt = Infinity;
  private firstScreenWaiters: (() => void)[] = [];
  private listRead = false;
  /** Whether the first screen is up (see `afterFirstScreen`). */
  firstScreenSettled = false;
  /**
   * Resolves once the window's first screen is up: the conversation list is
   * read, the open conversation (if any) is connected, and
   * `FIRST_SCREEN_SETTLE_MS` have passed; or `FIRST_SCREEN_LONGEST_MS` after
   * the handshake, whichever comes first. Reads the first screen doesn't show
   * wait for it, so they never spend the request budget before it; a screen
   * of their own reads at once.
   */
  afterFirstScreen(): Promise<void> {
    if (this.firstScreenSettled) return Promise.resolve();
    return new Promise((resolve) => this.firstScreenWaiters.push(resolve));
  }
  /** The list is read and the open conversation, if any, is connected. */
  private noteFirstScreen(): void {
    if (this.firstScreenSettled || !this.listRead) return;
    const { status, selectedConversationId, connection } = this.state;
    if (
      status === 'ready' &&
      (!selectedConversationId || connection !== 'none')
    )
      this.firstScreenIn(FIRST_SCREEN_SETTLE_MS);
  }
  /** The first screen is up `ms` from now, unless an earlier time is set. */
  private firstScreenIn(ms: number): void {
    const at = Date.now() + ms;
    if (this.firstScreenSettled || this.disposed || at >= this.firstScreenAt)
      return;
    this.firstScreenAt = at;
    if (this.firstScreenTimer) clearTimeout(this.firstScreenTimer);
    this.firstScreenTimer = setTimeout(() => {
      this.firstScreenTimer = null;
      this.firstScreenSettled = true;
      this.firstScreenWaiters.splice(0).forEach((resolve) => resolve());
    }, ms);
  }
  /** Give up the handshake under way when it has waited over its time (a device that slept). */
  private askAgainIfLate: (() => void) | null = null;
  /** The handshake's answer, asked for again when none comes: one request at a time. */
  private async connected(
    signal: AbortSignal,
  ): Promise<import('./types').HandshakeView> {
    for (let attempt = 0; ; attempt += 1) {
      const limit =
        HANDSHAKE_LIMITS_MS[Math.min(attempt, HANDSHAKE_LIMITS_MS.length - 1)];
      const asked = Date.now();
      const request = new AbortController();
      const stop = () => request.abort();
      const late = () => {
        if (Date.now() - asked >= limit) stop();
      };
      const timer = setTimeout(stop, limit);
      this.askAgainIfLate = late;
      signal.addEventListener('abort', stop);
      try {
        signal.throwIfAborted();
        return await this.transport.connect(request.signal);
      } catch (error) {
        if (signal.aborted || !request.signal.aborted) throw error;
      } finally {
        clearTimeout(timer);
        signal.removeEventListener('abort', stop);
        if (this.askAgainIfLate === late) this.askAgainIfLate = null;
      }
    }
  }
  private async bootstrap(): Promise<void> {
    const authentication = ++this.authenticationNumber;
    const signal = this.lifetime.signal;
    try {
      this.update({
        status: 'loading',
        error: null,
        handshake: null,
        loadingConversations: false,
      });
      const result = validateWire<import('./types').HandshakeView>(
        'HandshakeView',
        await this.connected(signal),
      );
      if (this.disposed || authentication !== this.authenticationNumber) return;
      const handshake: NonNullable<ClientState['handshake']> = {
        models: result.models,
        capabilities: result.capabilities,
        catalog_stale: result.catalog_stale,
        protocol_version: result.protocol_version,
        minimum_client_version: result.minimum_client_version,
        instance_id: result.instance_id,
        server_epoch: result.server_epoch,
        client_session_id: result.client_session_id,
        client_group_id: result.client_group_id,
        authentication_kind: result.authentication_kind,
        may_act: result.may_act ?? true,
        client_compatibility: result.client_compatibility ?? 'unknown',
        application_capabilities: result.application_capabilities ?? [],
        presentation_capabilities: result.presentation_capabilities ?? [],
        policy_revision: result.policy_revision,
        session_ttl_seconds: result.session_ttl_seconds,
        server_utc_offset_minutes: result.server_utc_offset_minutes ?? null,
        server_timezone: result.server_timezone ?? null,
        sandbox: result.sandbox ?? false,
        place: result.place,
        memory_limit_bytes: result.memory_limit_bytes ?? null,
        // The look the server keeps (SB2): with it, a browser follows it rather than handing its own over.
        appearance: result.appearance ?? null,
        native_adapter: result.native_adapter,
        limits: result.limits,
      };
      // Publishing readiness can synchronously start route selection. Resume a
      // pre-handshake intent only if no authenticated selection started since.
      const selection = this.selectionNumber;
      this.recoveryAttempts = 0;
      this.sessionRecoveries = 0;
      this.cancelRecovery();
      for (const [id, draft] of this.unsavedDrafts) {
        this.drafts.set(id, draft);
        this.dirtyDrafts.add(id);
      }
      this.unsavedDrafts.clear();
      const onTheirWay = this.readDeviceDrafts(handshake.instance_id);
      this.update({ handshake, lastHandshake: handshake, status: 'ready' });
      this.firstScreenIn(FIRST_SCREEN_LONGEST_MS);
      this.startLive();
      await this.drainRetiredSubscriptions(authentication, signal);
      if (this.disposed || authentication !== this.authenticationNumber) return;
      // Library and selected history are independent authenticated reads. A
      // slow sidebar refresh must not delay recovery of the active conversation.
      const library = this.loadMoreConversations(true).finally(() => {
        this.listRead = true;
        this.noteFirstScreen();
        for (const [id, message] of onTheirWay)
          void this.settleSending(id, message);
      });
      let opening: Promise<void> | undefined;
      const reopen =
        this.state.selectedConversationId ?? this.recoverySelection;
      this.recoverySelection = null;
      if (
        authentication === this.authenticationNumber &&
        selection === this.selectionNumber &&
        this.state.handshake &&
        reopen
      ) {
        opening = this.selectConversation(reopen);
      }
      this.startNoticeReads();
      if (!opening) void this.readNotices();
      let waited: ReturnType<typeof setTimeout> | undefined;
      await Promise.race([
        Promise.all([library, opening]),
        new Promise((resolve) => {
          waited = setTimeout(resolve, FIRST_READS_LIMIT_MS);
        }),
      ]).finally(() => clearTimeout(waited));
    } catch (error) {
      if (authentication === this.authenticationNumber) this.failed(error);
      // What the open screens ask for meanwhile is lost: they read again.
      this.live.away();
      // Nothing waits for a screen that didn't open; its reads say so themselves.
      this.firstScreenIn(FIRST_SCREEN_SETTLE_MS);
    }
  }

  /** A refresh (`reset`) re-reads the sidebar's type listing too (B239). */
  async loadMoreConversations(reset = false): Promise<void> {
    if (!reset) return this.readConversations(false);
    await Promise.all([
      this.readConversations(true),
      this.loadMoreTypedConversations(true),
    ]);
  }
  /** The list reads given up in a row, by listing. */
  private unansweredLists = new Map<string, number>();
  /** One listing page, whose cursor must move while more remain. */
  private async conversationPage(
    group: import('./types').ConversationListGroup,
    cursor: string | undefined,
  ): Promise<import('./types').ConversationPage> {
    const request = new AbortController();
    const stop = () => request.abort();
    const { signal } = this.lifetime;
    const tries = this.unansweredLists.get(group) ?? 0;
    const timer = setTimeout(
      stop,
      LIST_LIMITS_MS[Math.min(tries, LIST_LIMITS_MS.length - 1)],
    );
    signal.addEventListener('abort', stop);
    let answer: unknown;
    try {
      signal.throwIfAborted();
      answer = await this.transport.listConversations(
        cursor,
        request.signal,
        group,
      );
    } catch (error) {
      if (signal.aborted || !request.signal.aborted) throw error;
      this.unansweredLists.set(group, tries + 1);
      throw networkFailure();
    } finally {
      clearTimeout(timer);
      signal.removeEventListener('abort', stop);
    }
    this.unansweredLists.delete(group);
    const page = validateWire<import('./types').ConversationPage>(
      'ConversationPage',
      answer,
    );
    if (page.has_more && (!page.next_cursor || page.next_cursor === cursor))
      throw new Error('protocol_incompatible');
    return page;
  }
  private async readConversations(reset: boolean): Promise<void> {
    const authentication = this.authenticationNumber;
    if (
      !this.online ||
      this.disposed ||
      !this.state.handshake ||
      (!reset && this.state.loadingConversations) ||
      (!reset && !this.state.hasMoreConversations)
    )
      return;
    const ticket = ++this.conversationListNumber;
    this.update({ loadingConversations: true, conversationListError: null });
    try {
      const page = await this.conversationPage(
        'all',
        reset ? undefined : this.conversationCursor,
      );
      if (
        this.disposed ||
        authentication !== this.authenticationNumber ||
        ticket !== this.conversationListNumber
      )
        return;
      this.conversationCursor = page.next_cursor ?? undefined;
      const rows = new Map(
        (reset ? [] : this.state.conversations).map((row) => [row.id, row]),
      );
      page.items.forEach((row) => rows.set(row.id, row));
      this.sidebarRead = true;
      this.update({
        conversations: [...rows.values()].slice(-1000),
        hasMoreConversations: page.has_more,
        loadingConversations: false,
      });
      this.followOpenChat(page.items);
    } catch (error) {
      if (
        authentication === this.authenticationNumber &&
        ticket === this.conversationListNumber
      ) {
        if (aborted(error) || this.disposed) return;
        const safe = clientError(error);
        if (safe.recovery === 'authenticate' || safe.recovery === 'update')
          this.failed(error);
        else
          this.update({
            conversationListError: this.lostListRead(
              safe,
              reset && this.state.conversations.length > 0,
            ),
            loadingConversations: false,
          });
      }
    }
  }
  private listAgain: ReturnType<typeof setTimeout> | null = null;
  /**
   * A list read that didn't arrive, and what the sidebar says of it. One the
   * line lost goes again by itself, so "Disconnected" never stays there once
   * the line is back; while the chats are still listed (`listed`) a refresh
   * that was lost says nothing, as the person asked for none (U59).
   */
  private lostListRead(
    error: import('./types').ClientError,
    listed: boolean,
  ): import('./types').ClientError | null {
    if (error.code !== 'network_unavailable') return error;
    if (!this.listAgain && !this.disposed)
      this.listAgain = setTimeout(() => {
        this.listAgain = null;
        void this.refreshConversationList();
      }, LIST_AGAIN_MS);
    return listed ? null : error;
  }
  private listSignal: ReturnType<typeof setTimeout> | null = null;
  /** A `conversations` signal: read the list at the end of its window. */
  private conversationsChanged(): void {
    if (this.listSignal || this.disposed) return;
    this.listSignal = setTimeout(() => {
      this.listSignal = null;
      void this.refreshConversationList();
    }, LIST_SIGNAL_WINDOW_MS);
  }
  private modelsSignal: ReturnType<typeof setTimeout> | null = null;
  private modelsAt = '';
  private modelsChanged(): void {
    // A reconnect tells every topic: read again only when the models moved on
    // since they were read, which signing in did too.
    const at = this.live.at('models');
    if (
      at === this.modelsAt ||
      at === this.live.signedInAt('models') ||
      this.modelsSignal ||
      this.disposed
    )
      return;
    this.modelsSignal = setTimeout(() => {
      this.modelsSignal = null;
      this.modelsAt = this.live.at('models');
      void this.refreshChoices().catch(() => undefined);
      void this.refreshWorkspace();
    }, MODELS_SIGNAL_WINDOW_MS);
  }
  private listRefresh: Promise<void> | null = null;
  private listRefreshAgain = false;
  /**
   * The conversation list changed on the server (B407): read its first page
   * again without the loading state. Rows already listed below it stay until
   * the person loads more; when the first page is the whole list, a row it
   * no longer holds was deleted. Changes meanwhile read once more after.
   */
  private refreshConversationList(): Promise<void> {
    if (this.listRefresh) {
      this.listRefreshAgain = true;
      return this.listRefresh;
    }
    const run = (async () => {
      do {
        this.listRefreshAgain = false;
        const authentication = this.authenticationNumber;
        if (
          this.disposed ||
          !this.online ||
          !this.state.handshake ||
          this.state.status !== 'ready'
        )
          return;
        const ticket = ++this.conversationListNumber;
        try {
          const page = await this.conversationPage('all', undefined);
          if (
            this.disposed ||
            authentication !== this.authenticationNumber ||
            ticket !== this.conversationListNumber
          )
            continue;
          const listed = new Set(page.items.map((row) => row.id));
          const open = this.state.selectedConversationId;
          const openWasListed =
            !!open && this.state.conversations.some((row) => row.id === open);
          const below = page.has_more
            ? this.state.conversations.filter((row) => !listed.has(row.id))
            : [];
          this.conversationCursor = page.next_cursor ?? undefined;
          this.sidebarRead = true;
          this.update({
            conversations: [...page.items, ...below].slice(0, 1000),
            hasMoreConversations: page.has_more,
            loadingConversations: false,
            conversationListError: null,
          });
          this.followOpenChat(page.items);
          // The open chat left the list's first page: deleted in another
          // window, maybe. Ask the server, so this window goes Home at once
          // instead of keeping a chat that is gone (G37).
          if (open && openWasListed && !listed.has(open))
            void this.confirmOpenConversation(open);
        } catch (error) {
          // Lost on the way, it goes again by itself; anything else waits for
          // the next change, or the sidebar's own read.
          this.lostListRead(clientError(error), true);
        }
        if (this.state.typedConversations)
          await this.loadMoreTypedConversations(true).catch(() => undefined);
      } while (this.listRefreshAgain);
    })().finally(() => {
      this.listRefresh = null;
    });
    this.listRefresh = run;
    return run;
  }
  /**
   * The open chat as it was just listed: a newer one was pinned, renamed or
   * moved since it was read, here or in another window. It is read again with
   * its controls, so its next message carries what the person now sees (U21).
   */
  private followOpenChat(
    rows: readonly import('./types').ConversationView[],
  ): void {
    const open = this.state.conversation;
    if (!open || open.id !== this.state.selectedConversationId) return;
    const row = rows.find((item) => item.id === open.id);
    if (row && newerRevision(row.revision, open.revision))
      void this.refreshWorkspace();
  }
  /** The open conversation, read once: one the server no longer has closes. */
  private async confirmOpenConversation(id: string): Promise<void> {
    const ticket = this.selectionNumber;
    try {
      this.followOpenChat([
        await this.transport.getConversation(id, this.selection.signal),
      ]);
    } catch (error) {
      if (aborted(error) || ticket !== this.selectionNumber) return;
      const code = clientError(error).code;
      if (code === 'not_found' || code === 'conversation_deleting')
        this.forgetConversation(id);
    }
  }
  /** Recheck one visible active row without resetting the sidebar cursor or page. */
  async refreshListedConversation(
    id: string,
    signal?: AbortSignal,
  ): Promise<void> {
    const listTicket = this.conversationListNumber;
    const typedTicket = this.typedListNumber;
    const listed = () =>
      this.state.conversations.find((row) => row.id === id) ??
      this.state.typedConversations?.rows.find((row) => row.id === id);
    const original = listed();
    if (!original) return;
    const view = validateWire<import('./types').ConversationView>(
      'ConversationView',
      await this.query(() => this.transport.getConversation(id, signal)),
    );
    if (signal?.aborted || view.id !== id)
      throw Error('activity_refresh_stale');
    // The open conversation still shows a reply being written that the server
    // says has ended (its end never reached this page): read it again (B396).
    const open = this.state.projection;
    const writing = (state: { status: string; quiesced: boolean } | null) =>
      Boolean(
        state &&
        !state.quiesced &&
        (state.status === 'running' || state.status === 'stopping'),
      );
    if (
      id === this.state.selectedConversationId &&
      open?.conversation_id === id &&
      writing(open.generation) &&
      !(view.generation_state ?? []).some(writing) &&
      this.visible
    )
      this.beginObservation(id, this.selectionNumber);
    const current = listed();
    if (
      listTicket !== this.conversationListNumber ||
      typedTicket !== this.typedListNumber ||
      !current ||
      current.revision !== original.revision
    )
      return;
    const replace = (row: import('./types').ConversationView) =>
      row.id === id ? view : row;
    const typed = this.state.typedConversations;
    this.update({
      conversations: this.state.conversations.map(replace),
      typedConversations: typed && { ...typed, rows: typed.rows.map(replace) },
    });
  }
  /**
   * An explicit library review reads every page without the sidebar's
   * 1,000-row cache cap, in the server's largest pages: each read waits its
   * turn in the paced query lane, so 426 chats are three reads, not nine.
   * `onPage` gets the chats read so far while more are still to come.
   */
  async readConversationLibrary(
    signal?: AbortSignal,
    onPage?: (rows: import('./types').ConversationView[]) => void,
  ): Promise<import('./types').ConversationView[]> {
    if (
      this.disposed ||
      !this.online ||
      !this.state.handshake ||
      this.state.status !== 'ready'
    )
      throw clientError({ code: 'authentication_required' });
    const authentication = this.authenticationNumber;
    const rows: import('./types').ConversationView[] = [];
    const seen = new Set<string>();
    let cursor: string | undefined;
    do {
      signal?.throwIfAborted();
      const page = validateWire<import('./types').ConversationPage>(
        'ConversationPage',
        await this.transport.listConversations(
          cursor,
          signal,
          'all',
          LIBRARY_PAGE,
        ),
      );
      if (
        this.disposed ||
        authentication !== this.authenticationNumber ||
        !this.online
      )
        throw clientError({ code: 'operation_uncertain' });
      for (const row of page.items) {
        if (seen.has(row.id)) throw clientError({ code: 'cursor_expired' });
        seen.add(row.id);
        rows.push(row);
      }
      if (page.has_more && (!page.next_cursor || page.next_cursor === cursor))
        throw clientError({ code: 'cursor_expired' });
      cursor = page.has_more ? (page.next_cursor ?? undefined) : undefined;
      if (cursor) onPage?.([...rows]);
    } while (cursor);
    this.keptLibrary = rows;
    return rows;
  }
  /** The last whole library read, until this device's sign-in ends. */
  private keptLibrary: import('./types').ConversationView[] | null = null;
  /** Whether the sidebar's list was read: before that, an empty one says nothing. */
  private sidebarRead = false;
  /**
   * The chats this window already knows, for a screen to show at once while it
   * reads them again: the sidebar's rows, which follow every change, then the
   * last library's. `whole` says whether every chat was ever read. A kept
   * row says nothing about work or approvals, which may have ended since.
   */
  listedLibrary(): {
    rows: import('./types').ConversationView[];
    whole: boolean;
  } {
    const listed = this.state.conversations;
    const ids = new Set(listed.map((row) => row.id));
    // The sidebar holds every chat newer than its last one: a kept one it lacks is gone.
    // Compared as text, as the server orders them.
    const oldest = this.state.hasMoreConversations
      ? listed
          .filter((row) => !row.pinned)
          .map((row) => row.updated_at ?? '')
          .sort()[0]
      : null;
    const below = (this.keptLibrary ?? [])
      .filter(
        (row) =>
          !ids.has(row.id) &&
          (oldest === undefined ||
            (oldest !== null && (row.updated_at ?? '') <= oldest)),
      )
      .map((row) => ({
        ...row,
        generation_state: [],
        activity_state: null,
        activity_phase: '',
      }));
    return {
      rows: [...listed, ...below],
      whole:
        this.keptLibrary !== null ||
        (this.sidebarRead && !this.state.hasMoreConversations),
    };
  }
  /**
   * The sidebar's type filter (B239): list that type from the server with
   * its own cursor, so older matches page in; `null` stops listing one.
   */
  async setTypedConversations(
    group: import('./types').TypedConversationList['group'] | null,
  ): Promise<void> {
    if ((this.state.typedConversations?.group ?? null) === group) return;
    this.typedCursor = undefined;
    this.typedListNumber += 1;
    this.update({
      typedConversations: group && {
        group,
        rows: [],
        hasMore: true,
        loading: false,
        error: null,
      },
    });
    await this.loadMoreTypedConversations(true);
  }
  async loadMoreTypedConversations(reset = false): Promise<void> {
    const typed = this.state.typedConversations;
    const authentication = this.authenticationNumber;
    if (
      !typed ||
      !this.online ||
      this.disposed ||
      !this.state.handshake ||
      (!reset && (typed.loading || !typed.hasMore))
    )
      return;
    const ticket = ++this.typedListNumber;
    const patch = (value: Partial<import('./types').TypedConversationList>) =>
      this.update({
        typedConversations: { ...this.state.typedConversations!, ...value },
      });
    patch({ loading: true, error: null });
    try {
      const page = await this.conversationPage(
        typed.group,
        reset ? undefined : this.typedCursor,
      );
      if (
        this.disposed ||
        authentication !== this.authenticationNumber ||
        ticket !== this.typedListNumber
      )
        return;
      this.typedCursor = page.next_cursor ?? undefined;
      const rows = new Map(
        (reset ? [] : this.state.typedConversations!.rows).map((row) => [
          row.id,
          row,
        ]),
      );
      page.items.forEach((row) => rows.set(row.id, row));
      patch({
        rows: [...rows.values()].slice(-1000),
        hasMore: page.has_more,
        loading: false,
      });
    } catch (error) {
      if (
        authentication !== this.authenticationNumber ||
        ticket !== this.typedListNumber ||
        aborted(error) ||
        this.disposed
      )
        return;
      const safe = clientError(error);
      if (safe.recovery === 'authenticate' || safe.recovery === 'update')
        this.failed(error);
      else
        patch({
          error: this.lostListRead(
            safe,
            reset && this.state.typedConversations!.rows.length > 0,
          ),
          loading: false,
        });
    }
  }

  /**
   * A conversation was deleted (here or on another client). Drop it from
   * the list and, when it is the open one, stop observing it and close it
   * without treating its closed stream as a lost connection.
   */
  forgetConversation(id: string): void {
    if (this.disposed) return;
    this.forgetOnDevice(id);
    if (this.ahead?.id === id) {
      this.ahead.abort.abort();
      this.ahead = null;
    }
    this.keptLibrary = this.keptLibrary?.filter((row) => row.id !== id) ?? null;
    const conversations = this.state.conversations.filter(
      (row) => row.id !== id,
    );
    const typed = this.state.typedConversations;
    const typedConversations = typed && {
      ...typed,
      rows: typed.rows.filter((row) => row.id !== id),
    };
    if (this.state.selectedConversationId !== id) {
      if (
        conversations.length !== this.state.conversations.length ||
        typedConversations?.rows.length !== typed?.rows.length
      )
        this.update({ conversations, typedConversations });
      return;
    }
    this.selectionNumber += 1;
    this.historyNumber += 1;
    this.selection.abort();
    this.selection = new AbortController();
    this.stopObservation(true);
    this.transcriptCursor = undefined;
    this.earlierCursor = undefined;
    this.transcriptRequest = false;
    this.drafts.delete(id);
    this.draftRevisions.delete(id);
    this.draftStates.delete(id);
    this.dirtyDrafts.delete(id);
    this.windowDrafts.delete(id);
    this.madeIncognito.delete(id);
    this.handovers.delete(id);
    this.update({
      conversations,
      typedConversations,
      selectedConversationId: null,
      deletedConversationId: id,
      conversation: null,
      projection: null,
      workspace: null,
      activity: [],
      history: null,
      historyFocus: null,
      earlier: [],
      earlierAvailable: false,
      loadingEarlier: false,
      loadingConversation: false,
      hasMoreTranscript: false,
      ...(this.state.handshake
        ? { status: 'ready' as const, error: null }
        : {}),
    });
  }
  /** Opens a chat picked from a list. The chat still open stays as it was,
   * where its reader left it and with the earlier messages already read, as
   * the browser's Back leaves it; any other chat is opened anew. */
  showConversation(id: string): Promise<void> {
    const { selectedConversationId, conversation, loadingConversation } =
      this.state;
    if (
      selectedConversationId === id &&
      (conversation?.id === id || loadingConversation) &&
      !this.state.history
    )
      return Promise.resolve();
    return this.selectConversation(id);
  }
  /** Asks for a chat on the press that goes to it; its page picks it, with
   * this answer, once it is there. The screens aren't told: a change to them
   * makes React start over the page it is about to show. With a chat on show
   * the new one is picked at once: what is typed next must not land in the old. */
  askForConversation(id: string): Promise<void> {
    if (this.state.selectedConversationId === id || !noChatShown())
      return this.showConversation(id);
    if (this.ahead?.id !== id || !this.askedFor(id)) this.ask(id);
    return Promise.resolve();
  }
  private ask(id: string) {
    this.ahead?.abort.abort();
    this.ahead = null;
    if (
      this.disposed ||
      !this.online ||
      !this.state.handshake ||
      !this.transport.openConversation
    )
      return null;
    const { lifetime } = this;
    const abort = new AbortController();
    lifetime.signal.addEventListener('abort', () => abort.abort(), {
      once: true,
      signal: abort.signal,
    });
    const answer = (async () =>
      this.transport.openConversation!(id, abort.signal))();
    // Its page says what went wrong, if it still comes to it.
    answer.catch(() => undefined);
    this.ahead = {
      id,
      at: Date.now(),
      lifetime,
      abort,
      draft: this.draftRevisions.get(id),
      answer,
    };
    return this.ahead;
  }
  /** The answer on its way for this chat, unless it belongs to an earlier connection or is old. */
  private askedFor(id: string) {
    const { ahead } = this;
    return ahead?.id === id &&
      ahead.lifetime === this.lifetime &&
      Date.now() - ahead.at < ASKED_AHEAD_MS
      ? ahead
      : null;
  }
  async selectConversation(id: string): Promise<void> {
    if (this.disposed) return;
    if (!this.online) {
      if (id !== this.state.selectedConversationId) {
        this.transcriptCursor = undefined;
        this.earlierCursor = undefined;
        this.update({
          selectedConversationId: id,
          deletedConversationId: null,
          conversation: null,
          projection: null,
          earlier: [],
          earlierAvailable: false,
          hasMoreTranscript: false,
          loadingConversation: false,
        });
      }
      return;
    }
    if (!this.state.handshake && this.state.status !== 'loading') return;
    const ticket = ++this.selectionNumber;
    this.historyNumber += 1;
    this.selection.abort();
    // Asked before the screens hear of it: drawing the change took longer than
    // sending this, and the answer is what the person waits for.
    const opening = this.askedFor(id) ?? this.ask(id);
    this.ahead = null;
    this.selection = opening?.abort ?? new AbortController();
    this.stopObservation();
    this.transcriptCursor = undefined;
    this.earlierCursor = undefined;
    this.transcriptRequest = false;
    this.update({
      selectedConversationId: id,
      deletedConversationId: null,
      conversation: null,
      projection: null,
      workspace: null,
      activity: [],
      history: null,
      historyFocus: null,
      earlier: [],
      earlierAvailable: false,
      loadingEarlier: false,
      loadingConversation: true,
      hasMoreTranscript: false,
      connection: 'none',
    });
    // Selection is local intent even while an authenticated bootstrap is pending.
    if (!this.state.handshake) return;
    // What was typed and saved while the chat opens is newer than the draft read here.
    const draftBefore = opening ? opening.draft : this.draftRevisions.get(id);
    try {
      const opened = opening
        ? validateWire<import('./types').ConversationOpenView>(
            'ConversationOpenView',
            await opening.answer,
          )
        : null;
      const [conversation, page, workspace, draft] = opened
        ? [opened.conversation, opened.history, opened.workspace, opened.draft]
        : await Promise.all([
            this.transport.getConversation(id, this.selection.signal),
            this.transport.history
              ? this.transport.history(
                  id,
                  undefined,
                  undefined,
                  this.selection.signal,
                )
              : this.transport.getTranscript(
                  id,
                  undefined,
                  this.selection.signal,
                ),
            this.transport.workspace?.(id, this.selection.signal) ??
              Promise.resolve(null),
            this.transport.draft?.(id, this.selection.signal) ??
              Promise.resolve(null),
          ]);
      if (ticket !== this.selectionNumber || this.disposed) return;
      validateWire('ConversationView', conversation);
      validateWire('TranscriptPage', page);
      if (
        conversation.id !== id ||
        page.conversation_id !== id ||
        (draft && draft.conversation_id !== id) ||
        (workspace && workspace.conversation_id !== id)
      )
        throw new Error('protocol_incompatible');
      this.madeIncognito.set(id, Boolean(conversation.incognito));
      if (draft && conversation.incognito) {
        // What was written here stays here. Text Row-Bot had saved goes to one window only: below.
        this.draftRevisions.set(id, draft.revision);
        if (!this.dirtyDrafts.has(id)) this.drafts.delete(id);
        this.keepInWindow(id);
      } else if (draft && !this.dirtyDrafts.has(id)) {
        if (this.draftRevisions.get(id) === draftBefore) {
          this.adoptSavedDraft(id, draft);
          this.draftRevisions.set(id, draft.revision);
        }
        this.draftStates.set(id, 'saved');
      } else if (draft && !this.draftRevisions.has(id)) {
        this.draftRevisions.set(id, draft.revision);
        const local = this.drafts.get(id);
        // Typing while the initial read is pending must not strand an unsaved
        // draft. A pre-existing saved draft needs review before replacement,
        // unless it already holds exactly what was typed, or is this page's
        // own: the one the text was written over, or an earlier part of it.
        if (
          local &&
          local.text === draft.text &&
          JSON.stringify(local.attachments) ===
            JSON.stringify(draft.attachments)
        ) {
          this.dirtyDrafts.delete(id);
          this.draftStates.set(id, 'saved');
        } else if (
          (draft.text || draft.attachments.length) &&
          this.keptOver.get(id) !== draft.revision &&
          !this.ownSave(id, draft)
        ) {
          this.draftStates.set(id, 'conflict');
        } else {
          void this.saveDraft(id);
        }
      } else if (this.draftStates.get(id) === 'failed') {
        // Row-Bot is back.
        void this.saveDraft(id);
      }
      this.trimCleanDrafts();
      this.transcriptCursor = page.next_cursor ?? undefined;
      this.earlierCursor = page.previous_cursor ?? undefined;
      this.update({
        conversation,
        workspace,
        draftStatus: this.draftStates.get(id) ?? 'saved',
        projection: this.pageSnapshot(page),
        hasMoreTranscript: page.has_more,
        earlierAvailable: Boolean(page.previous_cursor),
        loadingConversation: false,
        status: 'ready',
        error: null,
      });
      this.madeIncognito.delete(id);
      this.keptOver.delete(id);
      this.keepOnDevice(id);
      // It changed between the reads: its controls are the ones before.
      if (workspace && newerRevision(conversation.revision, workspace.revision))
        void this.refreshWorkspace();
      if (draft?.waiting || this.handovers.has(id)) void this.takeWaiting(id);
      if (this.visible) this.beginObservation(id, ticket, true);
    } catch (error) {
      if (ticket === this.selectionNumber) this.conversationFailed(id, error);
    }
  }
  private pageSnapshot(page: TranscriptPage): Snapshot {
    return {
      conversation_id: page.conversation_id,
      server_epoch: page.server_epoch,
      projection_revision: page.projection_revision,
      cursor: page.cursor,
      checkpoint_revision: page.checkpoint_revision,
      rows: page.rows,
      generation: page.generation,
    };
  }
  async loadMoreTranscript(): Promise<void> {
    const id = this.state.selectedConversationId;
    if (
      !this.online ||
      this.disposed ||
      !this.state.handshake ||
      !id ||
      !this.transcriptCursor ||
      this.transcriptRequest ||
      !this.state.hasMoreTranscript
    )
      return;
    const ticket = this.selectionNumber;
    const cursor = this.transcriptCursor;
    this.transcriptRequest = true;
    try {
      const page = await this.transport.getTranscript(
        id,
        cursor,
        this.selection.signal,
      );
      if (ticket !== this.selectionNumber || this.disposed) return;
      const current = this.state.projection;
      if (
        !current ||
        page.conversation_id !== id ||
        page.checkpoint_revision !== current.checkpoint_revision
      ) {
        await this.selectConversation(id);
        return;
      }
      if (page.has_more && (!page.next_cursor || page.next_cursor === cursor))
        throw new Error('protocol_incompatible');
      const rows = new Map(current.rows.map((row) => [row.id, row]));
      page.rows.forEach((row) => rows.set(row.id, row));
      this.transcriptCursor = page.next_cursor ?? undefined;
      this.update({
        projection: { ...current, rows: [...rows.values()].slice(-200) },
        hasMoreTranscript: page.has_more,
      });
    } catch (error) {
      if (ticket === this.selectionNumber) this.conversationFailed(id, error);
    } finally {
      if (ticket === this.selectionNumber) this.transcriptRequest = false;
    }
  }

  /** Hear app-wide updates on a stream of their own, unless the open conversation's brings them (a moment's grace). */
  private startLive(): void {
    if (
      this.visible &&
      this.online &&
      this.liveUpdates &&
      !this.disposed &&
      this.state.handshake
    )
      this.live.start(this.state.selectedConversationId ? 1000 : 0);
  }
  private stopObservation(terminal = false): void {
    this.observer?.abort();
    this.observer = null;
    const subscription = this.activeSubscription;
    this.activeSubscription = null;
    if (subscription) void this.retireSubscription(subscription, terminal);
  }
  private queueRetiredSubscription(subscription: string): void {
    if (this.disposed) return;
    if (
      this.retiredSubscriptions.size >= 256 &&
      !this.retiredSubscriptions.has(subscription)
    ) {
      this.failed(new Error('protocol_incompatible'));
      return;
    }
    this.retiredSubscriptions.add(subscription);
  }
  private async retireSubscription(
    subscription: string,
    terminal = false,
  ): Promise<void> {
    if (!this.online || !this.state.handshake) {
      this.queueRetiredSubscription(subscription);
      return;
    }
    const authentication = this.authenticationNumber;
    try {
      await this.transport.unsubscribe(
        subscription,
        terminal ? undefined : this.lifetime.signal,
        terminal,
      );
      this.retiredSubscriptions.delete(subscription);
    } catch (error) {
      if (clientError(error).code === 'not_found') {
        this.retiredSubscriptions.delete(subscription);
      } else if (
        authentication !== this.authenticationNumber &&
        this.online &&
        this.state.handshake &&
        !this.disposed
      ) {
        await this.retireSubscription(subscription);
      } else this.queueRetiredSubscription(subscription);
    }
  }
  private async drainRetiredSubscriptions(
    authentication: number,
    signal: AbortSignal,
  ): Promise<void> {
    for (const subscription of [...this.retiredSubscriptions]) {
      signal.throwIfAborted();
      if (authentication !== this.authenticationNumber || !this.online) return;
      try {
        await this.transport.unsubscribe(subscription, signal);
      } catch (error) {
        if (clientError(error).code !== 'not_found') throw error;
      }
      signal.throwIfAborted();
      if (authentication !== this.authenticationNumber || !this.online) return;
      this.retiredSubscriptions.delete(subscription);
    }
  }
  private beginObservation(
    id: string,
    ticket: number,
    freshlyOpened = false,
  ): void {
    if (!this.online || this.disposed || !this.state.handshake) return;
    this.stopObservation();
    const abort = new AbortController();
    this.observer = abort;
    void this.observe(id, ticket, abort.signal, freshlyOpened);
  }
  private install(snapshot: Snapshot, cursor: string, refresh = true): void {
    if (
      snapshot.conversation_id !== this.state.selectedConversationId ||
      snapshot.cursor !== cursor
    )
      throw new Error('protocol_incompatible');
    this.seen.clear();
    this.sequences.clear();
    this.metrics.resets += 1;
    // The snapshot and its cursor are one immutable cut, installed in one notification.
    this.update({
      projection: snapshot,
      activity: turnActivity(
        this.state.activity,
        this.state.projection,
        snapshot,
      ),
      ...this.slidRows(snapshot),
      status: 'ready',
      error: null,
    });
    if (refresh) void this.refreshWorkspace();
  }
  /**
   * The live window holds only the newest rows: the ones a new snapshot leaves
   * out stay above it, as rows scrolled up to do, so a long chat keeps its
   * start while it is open.
   */
  private slidRows(
    snapshot: Snapshot,
  ): Partial<Pick<ClientState, 'earlier' | 'earlierAvailable'>> {
    const shown = this.state.projection?.rows ?? [];
    const kept = new Set(snapshot.rows.map((row) => row.id));
    const from = shown.findIndex((row) => kept.has(row.id));
    // Moved back, as when messages are taken out of the chat: what the window
    // holds again isn't above it too.
    const above = this.state.earlier.filter((row) => !kept.has(row.id));
    if (from === 0 || !shown.some((row) => row.message_id))
      return above.length < this.state.earlier.length ? { earlier: above } : {};
    // Nothing in common: what lies between isn't known, so scrolling up reads it.
    if (from < 0)
      return snapshot.rows.length
        ? { earlier: [], earlierAvailable: true }
        : {};
    const rows = [
      ...above,
      ...shown.slice(0, from).filter((row) => row.message_id),
    ];
    return {
      earlier: rows.slice(-MAX_EARLIER_ROWS),
      earlierAvailable:
        this.state.earlierAvailable || rows.length > MAX_EARLIER_ROWS,
    };
  }
  private apply(record: EventRecord): 'applied' | 'duplicate' | 'reset' {
    const event = record.event;
    const current = this.state.projection;
    if (
      !isEvent(event) ||
      !current ||
      event.conversation_id !== current.conversation_id
    )
      throw new Error('protocol_incompatible');
    if (
      event.server_epoch !== current.server_epoch ||
      event.type === 'projection.reset'
    )
      return 'reset';
    if (
      this.seen.has(event.event_id) ||
      BigInt(event.projection_revision) <= BigInt(current.projection_revision)
    ) {
      this.metrics.duplicateEvents += 1;
      return 'duplicate';
    }
    const key = `${event.source ?? 'runtime'}:${event.source_stream_id}:${event.source_epoch}`;
    const previous = this.sequences.get(key);
    const start = BigInt(event.source_sequence_start),
      end = BigInt(event.source_sequence_end);
    if (previous !== undefined && start !== previous + 1n) return 'reset';
    if (previous === undefined && this.sequences.size >= 256) return 'reset';
    if (
      BigInt(event.projection_revision) !==
      BigInt(current.projection_revision) + 1n
    )
      return 'reset';
    // Exact checkpoint adoption and resource replacement remain server-owned.
    if (
      event.type === 'transcript.checkpoint' ||
      event.type === 'transcript.settled' ||
      event.type === 'resource.changed'
    )
      return 'reset';
    this.sequences.set(key, end);
    this.seen.add(event.event_id);
    if (this.seen.size > 4096)
      this.seen.delete(this.seen.values().next().value!);
    const next: Snapshot = {
      ...current,
      projection_revision: event.projection_revision,
      cursor: record.cursor,
    };
    if (event.type === 'generation.state') next.generation = event.payload;
    if (event.type === 'transcript.delta') {
      const delta = event.payload;
      const index = current.rows.findIndex((row) => row.id === delta.row_id);
      const row =
        index < 0
          ? { id: delta.row_id, role: 'assistant' as const, blocks: [] }
          : current.rows[index];
      const text =
        row.blocks
          .map((block) => ('text' in block ? block.text : ''))
          .join('') + delta.public_text_delta;
      if (text.length > 262144 || (index < 0 && current.rows.length >= 200))
        return 'reset';
      const changed = {
        ...row,
        render_revision: delta.render_revision,
        blocks: [{ type: 'text' as const, text }],
      };
      next.rows =
        index < 0
          ? [...current.rows, changed]
          : current.rows.map((value, i) => (i === index ? changed : value));
    }
    this.metrics.appliedEvents += 1;
    this.metrics.maxBatch = Math.max(this.metrics.maxBatch, 1);
    const activity = [
      'tool.activity',
      'generation.activity',
      'generation.wait',
      'agent.activity',
      'queue.updated',
      'queue.changed',
      'media.available',
      'media.error',
      'approval.required',
      'generation.error',
      'steering.queued',
      'steering.consumed',
    ].includes(event.type)
      ? [...this.state.activity, record].slice(-200)
      : turnActivity(this.state.activity, current, next);
    const workspace =
      event.type === 'context.updated' &&
      this.state.workspace?.conversation_id === event.conversation_id
        ? {
            ...this.state.workspace,
            context_usage: withKeptBreakdown(
              this.state.workspace.context_usage,
              event.payload,
            ),
          }
        : this.state.workspace;
    this.update(
      { projection: next, activity, workspace },
      event.type === 'transcript.delta',
    );
    if (
      event.type === 'tool.activity' &&
      [
        'browser_navigate',
        'browser_click',
        'browser_type',
        'browser_select',
        'browser_press',
        'browser_scroll',
        'browser_wait_for',
        'browser_tabs',
        'browser_upload',
        'browser_download',
      ].includes(event.payload.tool_name ?? '') &&
      this.state.conversation?.id === event.conversation_id
    )
      this.suggestPanel({
        type: 'panel.suggested',
        conversation_id: event.conversation_id,
        conversation_revision: this.state.conversation.revision,
        descriptor: {
          panel_kind: 'browser.live',
          title: 'Browser',
          required_capabilities: ['browser_navigate'],
        },
      });
    if (event.type === 'generation.state' && event.payload.quiesced)
      void this.refreshWorkspace();
    return 'applied';
  }
  private async observe(
    id: string,
    ticket: number,
    signal: AbortSignal,
    freshlyOpened = false,
  ): Promise<void> {
    let subscription: SubscriptionView | null = null;
    let firstSubscription = freshlyOpened;
    let cursor = '';
    let failures = 0;
    let streamFailures = 0;
    let resetsWithoutProgress = 0;
    // A reset the server asks for (a model switch's resource.changed, the
    // admission checkpoint) arrives with a newer snapshot. Only resets that
    // leave the projection where it was are a loop (B109).
    let installedCut: { epoch: string; revision: bigint } | null = null;
    const noteSnapshot = (snapshot: Snapshot) => {
      const revision = BigInt(snapshot.projection_revision);
      if (
        installedCut &&
        (snapshot.server_epoch !== installedCut.epoch ||
          revision > installedCut.revision)
      )
        resetsWithoutProgress = 0;
      installedCut = { epoch: snapshot.server_epoch, revision };
    };
    let idle = 2000;
    let acknowledgements: Acknowledgements | null = null;
    const retireObserved = async (subscriptionId: string) => {
      const previous = acknowledgements;
      acknowledgements = null;
      // Cancel trailing cuts and drain the issued ACK within its bounded grace
      // before retiring. A cancelled observer aborts that ACK immediately.
      await previous?.close();
      // The replacement subscription does not depend on this DELETE; a failed
      // retirement is queued and drained after the next authentication.
      void this.retireSubscription(subscriptionId);
    };
    const alive = () =>
      !signal.aborted && !this.disposed && ticket === this.selectionNumber;
    // Until this conversation's stream brings the app-wide updates.
    this.startLive();
    try {
      while (alive()) {
        try {
          if (!subscription) {
            subscription = validateWire<SubscriptionView>(
              'SubscriptionView',
              await this.transport.subscribe(id, signal),
            );
            if (!alive()) {
              await this.retireSubscription(subscription.subscription_id);
              return;
            }
            this.activeSubscription = subscription.subscription_id;
            acknowledgements?.close();
            const subscriptionId = subscription.subscription_id;
            acknowledgements = new Acknowledgements(
              async (cut, acknowledgementSignal) => {
                if (!alive()) return;
                await this.transport.acknowledge(
                  subscriptionId,
                  cut,
                  acknowledgementSignal,
                );
                if (alive() && !acknowledgementSignal.aborted)
                  this.metrics.acknowledgements += 1;
              },
              (error) => {
                if (alive()) this.failed(error);
              },
              undefined,
              signal,
            );
            cursor = subscription.cursor;
            noteSnapshot(subscription.snapshot);
            const openedCut = this.state.projection;
            const unchangedOpen =
              firstSubscription &&
              openedCut &&
              openedCut.server_epoch === subscription.snapshot.server_epoch &&
              openedCut.projection_revision ===
                subscription.snapshot.projection_revision;
            this.install(subscription.snapshot, cursor, !unchangedOpen);
            firstSubscription = false;
            acknowledgements.opened();
            await this.transport.acknowledge(
              subscription.subscription_id,
              cursor,
              signal,
            );
            if (!alive()) return;
            this.metrics.acknowledgements += 1;
          }
          if (streamFailures < 2) {
            this.update({ connection: 'sse', status: 'ready', error: null });
            for await (const record of this.transport.observe(
              subscription.subscription_id,
              cursor,
              signal,
              this.noticePosition,
              this.liveUpdates,
            )) {
              if (!alive()) return;
              if ('live' in record) {
                this.live.carry(record.live);
                continue;
              }
              if ('notice' in record) {
                this.receiveNotices(record.notice.notices_epoch, [
                  record.notice.notice,
                ]);
                continue;
              }
              const disposition =
                'event' in record ? this.apply(record) : 'reset';
              if (disposition === 'reset') {
                if (++resetsWithoutProgress > 3)
                  throw new Error('protocol_incompatible');
                const previous = subscription.subscription_id;
                subscription = null;
                if (this.activeSubscription === previous)
                  this.activeSubscription = null;
                await retireObserved(previous);
                break;
              }
              if (disposition === 'applied') resetsWithoutProgress = 0;
              // Never move a cursor backwards on duplicate/reordered delivery.
              cursor = this.state.projection!.cursor;
              acknowledgements?.offer(cursor);
              failures = 0;
            }
            if (!alive()) return;
            if (subscription) throw networkFailure('stream disconnected');
            this.startLive();
          } else {
            this.update({ connection: 'poll', status: 'ready', error: null });
            const page = validateWire<import('./types').EventPage>(
              'EventPage',
              await this.transport.poll(
                subscription.subscription_id,
                cursor,
                signal,
                this.noticePosition,
              ),
            );
            if (!alive()) return;
            if (page.notices_epoch)
              this.receiveNotices(page.notices_epoch, page.notices ?? []);
            this.metrics.polls += 1;
            if (page.snapshot_required) {
              if (!page.snapshot) {
                if (++resetsWithoutProgress > 3)
                  throw new Error('protocol_incompatible');
                const previous = subscription.subscription_id;
                subscription = null;
                if (this.activeSubscription === previous)
                  this.activeSubscription = null;
                await retireObserved(previous);
                continue;
              }
              noteSnapshot(page.snapshot);
              this.install(page.snapshot, page.snapshot.cursor);
            }
            let reset = false;
            this.metrics.maxBatch = Math.max(
              this.metrics.maxBatch,
              Math.min(256, page.events.length),
            );
            for (let index = 0; index < page.events.length; index++) {
              if (index && index % 256 === 0) await wait(0, signal);
              if (!alive()) return;
              if (this.apply(page.events[index]) === 'reset') {
                reset = true;
                break;
              }
            }
            if (reset) {
              if (++resetsWithoutProgress > 3)
                throw new Error('protocol_incompatible');
              const previous = subscription.subscription_id;
              subscription = null;
              if (this.activeSubscription === previous)
                this.activeSubscription = null;
              await retireObserved(previous);
              continue;
            }
            if (page.events.length) resetsWithoutProgress = 0;
            cursor = this.state.projection!.cursor;
            await this.transport.acknowledge(
              subscription.subscription_id,
              cursor,
              signal,
            );
            this.metrics.acknowledgements += 1;
            failures = 0;
            idle = page.events.length ? 2000 : Math.min(idle * 2, 30000);
            await wait(idle, signal);
          }
        } catch (error) {
          if (!alive() || aborted(error)) return;
          this.live.lost();
          this.startLive();
          const safe = clientError(error);
          if (safe.recovery === 'authenticate' || safe.recovery === 'update') {
            this.failed(error);
            return;
          }
          // The open conversation was deleted: close it, stay connected.
          if (
            !subscription &&
            (safe.code === 'not_found' || safe.code === 'conversation_deleting')
          ) {
            this.forgetConversation(id);
            return;
          }
          // Its subscription is gone (deleted in another window, or the server let it go): subscribe
          // again at once, which says which, instead of asking a dead one until "Disconnected".
          if (subscription && safe.code === 'not_found') {
            if (++resetsWithoutProgress > 3)
              throw new Error('protocol_incompatible', { cause: error });
            if (this.activeSubscription === subscription.subscription_id)
              this.activeSubscription = null;
            subscription = null;
            continue;
          }
          failures += 1;
          streamFailures += 1;
          // Keeps trying (SB9): a server that is back after a restart or a sleep is picked up without a press.
          this.metrics.reconnects += 1;
          this.update({
            status: 'reconnecting',
            connection: 'none',
            error: safe,
          });
          await wait(reconnectDelay(failures, this.random()), signal);
        }
      }
    } catch (error) {
      if (alive()) this.failed(error);
    } finally {
      // Another conversation's stream may have taken over by now.
      if (!this.observer || this.observer.signal === signal) this.startLive();
      acknowledgements?.close();
      if (
        subscription &&
        this.activeSubscription === subscription.subscription_id
      ) {
        this.activeSubscription = null;
        await this.retireSubscription(subscription.subscription_id);
      }
    }
  }

  getDraft(id: string) {
    return this.drafts.get(id) ?? { text: '', attachments: [] };
  }
  /**
   * How many times this window changed the chat's draft. A draft read back
   * from the server or adopted from another window never counts, so a change
   * in it says the person (or this app for them) wrote something here.
   */
  draftEdits(id: string): number {
    return this.draftEditCounts.get(id) ?? 0;
  }
  private trimCleanDrafts(): void {
    // The retained server draft remains authoritative. Keep the selected draft
    // and at most 31 other clean drafts; never evict unsaved or active work.
    const candidates = new Set([
      ...this.drafts.keys(),
      ...this.draftRevisions.keys(),
      ...this.draftStates.keys(),
    ]);
    const clean = [...candidates].filter(
      (id) =>
        id !== this.state.selectedConversationId &&
        !this.dirtyDrafts.has(id) &&
        !this.draftWrites.has(id) &&
        this.draftStates.get(id) !== 'conflict',
    );
    for (const id of clean.slice(0, Math.max(0, clean.length - 31))) {
      this.drafts.delete(id);
      this.draftRevisions.delete(id);
      this.draftStates.delete(id);
    }
  }
  setDraft(
    id: string,
    draft: { text: string; attachments: import('./types').AttachmentView[] },
  ): void {
    if (draft.text.length > 200000 || draft.attachments.length > 32) return;
    this.drafts.set(id, draft);
    this.draftEditCounts.set(id, this.draftEdits(id) + 1);
    this.dirtyDrafts.add(id);
    if (this.isIncognito(id)) return this.keepInWindow(id);
    this.windowDrafts.delete(id);
    this.keepOnDevice(id);
    this.setDraftStatus(id, 'saving');
    void this.saveDraft(id);
  }
  /** Undefined for a chat this window doesn't know yet. */
  private isIncognito(id: string): boolean | undefined {
    const chat =
      this.state.conversation?.id === id
        ? this.state.conversation
        : (this.state.conversations.find((row) => row.id === id) ??
          this.state.typedConversations?.rows.find((row) => row.id === id));
    return this.madeIncognito.get(id) ?? chat?.incognito;
  }
  /**
   * An incognito chat's unsent text stays in this window: no draft is saved,
   * so no other device or window gets it. It stays so after the chat stops
   * being incognito, until the person writes in it again.
   */
  private keepInWindow(id: string): void {
    const { text, attachments } = this.getDraft(id);
    if (text || attachments.length) {
      this.windowDrafts.add(id);
      this.dirtyDrafts.add(id);
    } else {
      this.windowDrafts.delete(id);
      this.dirtyDrafts.delete(id);
    }
    this.keepOnDevice(id);
    this.setDraftStatus(id, 'saved');
  }
  /**
   * Takes over the unsent text Row-Bot still has of an incognito chat: from
   * before 5.6, or from before the chat turned incognito. This window keeps it
   * first, then Row-Bot deletes its copy, and only then does it show: cut short
   * anywhere, the text is still in one of the two, and no other device gets it.
   * `over`: the saved draft that what is written here already replaces.
   */
  private async takeWaiting(id: string, over?: string): Promise<void> {
    const ask = this.transport.handOverDraft?.bind(this.transport);
    const instance = this.state.handshake?.instance_id;
    if (!ask || !this.device || !instance || this.handingOver.has(id)) return;
    this.handingOver.add(id);
    const authentication = this.authenticationNumber;
    const gone = () =>
      this.disposed || authentication !== this.authenticationNumber;
    try {
      let given = this.handovers.get(id);
      if (!given) {
        const claim = crypto.randomUUID();
        const answer = await ask(id, { claim }, this.lifetime.signal);
        if (gone() || answer.status !== 'yours') return;
        const { revision, text, attachments } = answer;
        given = { claim, revision, text, attachments };
        this.handovers.set(id, given);
        this.keepOnDevice(id);
        if (this.device.read(instance, id)?.handover?.claim !== claim) {
          this.handovers.delete(id); // This browser can't hold it: it waits on for one that can.
          return;
        }
      }
      const { claim, revision } = given;
      const { status } = await ask(
        id,
        { claim, kept: revision },
        this.lifetime.signal,
      );
      if (gone() || this.handovers.get(id) !== given) return;
      this.handovers.delete(id);
      const here = this.getDraft(id);
      if (
        status !== 'taken' ||
        revision === over ||
        ((here.text || here.attachments.length) && this.ownSave(id, given))
      )
        return this.keepOnDevice(id);
      this.drafts.set(id, {
        text: [given.text, here.text].filter(Boolean).join('\n\n'),
        attachments: [...given.attachments, ...here.attachments],
      });
      this.keepInWindow(id);
    } catch {
      /* What this window holds is confirmed when the chat opens again. */
    } finally {
      this.handingOver.delete(id);
    }
  }
  /**
   * Keeps what the person writes in this browser until Row-Bot has it, so a
   * reload, or a phone closing the app, loses nothing. Call it before `start`.
   */
  keepDraftsOnDevice(store: DeviceDrafts): void {
    this.device = store;
  }
  /** The chat's unsent text as it is now; nothing left to keep is forgotten. */
  private keepOnDevice(id: string): void {
    const instance = this.state.handshake?.instance_id;
    if (!this.device || !instance) return;
    const sending = this.sending.get(id) ?? null;
    // Text back from a message still in doubt is kept with it, saved or not: it leaves together with it.
    const draft =
      this.dirtyDrafts.has(id) || sending?.back ? this.getDraft(id) : null;
    const handover = this.handovers.get(id) ?? null;
    if (!draft && !sending && !handover)
      return this.device.forget(instance, id);
    const incognito =
      handover || this.windowDrafts.has(id) || this.isIncognito(id);
    this.device.keep(
      instance,
      id,
      {
        text: draft?.text ?? '',
        attachments: draft?.attachments ?? [],
        revision: this.draftRevisions.get(id) ?? this.keptOver.get(id) ?? null,
        sending,
        ...(handover && { handover }),
      },
      // Not known to be an everyday chat yet: this window alone, for now.
      incognito === false ? 'browser' : 'window',
    );
  }
  private forgetOnDevice(id: string): void {
    this.sending.delete(id);
    const instance = this.state.handshake?.instance_id;
    if (instance) this.device?.forget(instance, id);
  }
  /** Once per page and Row-Bot: unsent text comes back; messages that were on their way are returned. */
  private readDeviceDrafts(
    instance: string,
  ): [string, NonNullable<KeptDraft['sending']>][] {
    if (!this.device || this.deviceRead === instance) return [];
    this.deviceRead = instance;
    const onTheirWay: [string, NonNullable<KeptDraft['sending']>][] = [];
    for (const [id, kept, place] of this.device.chats(instance)) {
      if ((kept.text || kept.attachments.length) && !this.drafts.has(id)) {
        this.drafts.set(id, { text: kept.text, attachments: kept.attachments });
        this.dirtyDrafts.add(id);
        this.keptOver.set(id, kept.revision);
        if (place === 'window') this.windowDrafts.add(id);
      }
      if (kept.handover) this.handovers.set(id, kept.handover);
      if (kept.sending && !this.sending.has(id)) {
        this.sending.set(id, kept.sending);
        onTheirWay.push([id, kept.sending]);
      }
    }
    return onTheirWay;
  }
  /**
   * A message this page closed on: Row-Bot has it, or its text goes back in the
   * chat's composer. Closed right after Send, Row-Bot can still be taking it in
   * and not know it yet: it is asked again, and the text leaves the composer
   * once the message is there after all, not to be sent a second time.
   */
  private async settleSending(
    id: string,
    message: NonNullable<KeptDraft['sending']>,
    tried = 0,
  ): Promise<void> {
    const status = await this.messageStatus(message);
    if (this.disposed || this.sending.get(id) !== message) return;
    if (status === 'accepted' || status === 'completed')
      return this.messageArrived(id, message.commandId);
    const again = status !== 'rejected' && tried < SENDING_CHECKS_MS.length;
    if (!message.back && (status === 'rejected' || status === 'not_found')) {
      const now = this.getDraft(id);
      message.back = true;
      this.setDraft(id, {
        text: [message.text, now.text].filter(Boolean).join('\n\n'),
        attachments: [...message.attachments, ...now.attachments],
      });
    }
    if (again)
      setTimeout(
        () => void this.settleSending(id, message, tried + 1),
        SENDING_CHECKS_MS[tried],
      );
    // Not known yet: the text stays kept.
    else if (message.back) this.releaseSending(id, message.commandId);
  }
  private messageStatus = (message: { commandId: string }): Promise<string> =>
    this.receipt(message.commandId).then(
      (receipt) => receipt.status,
      (error) =>
        clientError(error).code === 'not_found' ? 'not_found' : 'uncertain',
    );
  /** Row-Bot has this message after all: its text, back in the composer meanwhile, leaves it. */
  messageArrived(id: string, commandId: string): void {
    const message = this.sending.get(id);
    if (message?.commandId !== commandId) return;
    const now = this.getDraft(id);
    if (message.back && now.text.startsWith(message.text)) {
      const sent = new Set(message.attachments.map((a) => a.attachment_ref));
      this.setDraft(id, {
        text: now.text.slice(message.text.length).trimStart(),
        attachments: now.attachments.filter((a) => !sent.has(a.attachment_ref)),
      });
    }
    this.releaseSending(id, commandId);
  }
  /** Before the composer's text is sent: whether it is a message back from a closed page that has arrived meanwhile. */
  async arrivedMeanwhile(id: string): Promise<boolean> {
    const message = this.sending.get(id);
    if (!message?.back || !this.getDraft(id).text.startsWith(message.text))
      return false;
    const status = await this.messageStatus(message);
    if (status !== 'accepted' && status !== 'completed') return false;
    this.messageArrived(id, message.commandId);
    return true;
  }
  /** This text is leaving the composer: this browser keeps it until Row-Bot has the message. */
  holdSending(
    id: string,
    commandId: string,
    draft: { text: string; attachments: import('./types').AttachmentView[] },
  ): void {
    this.sending.set(id, { commandId, ...draft });
    this.keepOnDevice(id);
  }
  /** Its text is in the composer again, but nobody can say yet whether Row-Bot has the message. */
  sendingBack(id: string, commandId: string): void {
    const message = this.sending.get(id);
    if (message?.commandId !== commandId) return;
    this.sending.set(id, { ...message, back: true });
    this.keepOnDevice(id);
  }
  /** Row-Bot has the message, or never will. */
  releaseSending(id: string, commandId: string): void {
    if (this.sending.get(id)?.commandId !== commandId) return;
    this.sending.delete(id);
    this.keepOnDevice(id);
  }
  /** Reads a chat as opening it would, without opening it. */
  readConversation = (id: string, signal?: AbortSignal) =>
    this.query(() => this.transport.openConversation?.(id, signal));
  /**
   * Whether the draft Row-Bot has is this page's own: a save whose answer was
   * lost, or text the draft here still begins with. Then nothing is lost by
   * saving over it, and nobody else wrote it.
   */
  private ownSave(
    id: string,
    saved: { text: string; attachments: import('./types').AttachmentView[] },
  ): boolean {
    const refs = saved.attachments.map((item) => item.attachment_ref);
    const sent = this.saving.get(id);
    if (sent?.text === saved.text && String(sent.refs) === String(refs))
      return true;
    const here = this.getDraft(id);
    return (
      here.text.startsWith(saved.text) &&
      refs.every((ref) =>
        here.attachments.some((item) => item.attachment_ref === ref),
      )
    );
  }
  private async saveDraft(id: string): Promise<void> {
    if (
      this.windowDrafts.has(id) ||
      !this.transport.saveDraft ||
      !this.draftRevisions.has(id) ||
      this.draftWrites.has(id) ||
      !this.state.handshake
    )
      return;
    this.draftWrites.add(id);
    const authentication = this.authenticationNumber;
    let read = false;
    try {
      while (authentication === this.authenticationNumber && !this.disposed) {
        const draft = this.drafts.get(id);
        if (!draft || this.windowDrafts.has(id)) break;
        this.setDraftStatus(id, 'saving');
        const refs = draft.attachments.map((a) => a.attachment_ref);
        let result: import('./types').DraftView;
        try {
          result = await this.transport.saveDraft(
            id,
            {
              expected_revision: this.draftRevisions.get(id)!,
              text: draft.text,
              attachment_refs: refs,
            },
            this.lifetime.signal,
          );
        } catch (error) {
          if (
            read ||
            authentication !== this.authenticationNumber ||
            (error as { code?: string }).code !== 'draft_revision_conflict'
          ) {
            // Whether it arrived isn't known: what Row-Bot has later may be this.
            this.saving.set(id, { text: draft.text, refs });
            throw error;
          }
          read = true;
          const saved = await this.savedDraft(id, this.lifetime.signal);
          if (!this.ownSave(id, saved)) throw error;
          this.draftRevisions.set(id, saved.revision);
          continue;
        }
        if (authentication !== this.authenticationNumber) break;
        this.saving.delete(id);
        if (this.windowDrafts.has(id)) break; // It turned incognito meanwhile.
        this.draftRevisions.set(id, result.revision);
        this.announceDraft(id, result.revision);
        if (this.drafts.get(id) === draft) {
          this.dirtyDrafts.delete(id);
          this.keepOnDevice(id);
          this.setDraftStatus(id, 'saved');
          break;
        }
      }
    } catch (error) {
      const { code } = error as { code?: string };
      if (authentication !== this.authenticationNumber) return;
      if (code === 'draft_incognito') {
        // Turned incognito in another window.
        this.madeIncognito.set(id, true);
        this.keepInWindow(id);
      } else
        this.setDraftStatus(
          id,
          code === 'draft_revision_conflict' ? 'conflict' : 'failed',
        );
    } finally {
      this.draftWrites.delete(id);
      this.trimCleanDrafts();
    }
  }
  async refreshWorkspace(again = 2): Promise<void> {
    const id = this.state.selectedConversationId,
      ticket = this.selectionNumber;
    if (!id || !this.transport.workspace || !this.state.handshake) return;
    try {
      const [read, conversation] = await Promise.all([
        this.transport.workspace(id, this.selection.signal),
        this.transport.getConversation(id, this.selection.signal),
      ]);
      if (ticket === this.selectionNumber && !this.selection.signal.aborted) {
        // A read that began before the chat last changed can come back last.
        const { conversation: shown, workspace: controls } = this.state;
        if (
          shown?.id === conversation.id &&
          newerRevision(shown.revision, conversation.revision)
        )
          return;
        // Its controls too: the approval level shown is never put back to an older one (U131).
        const workspace =
          controls?.conversation_id === id &&
          newerRevision(controls.revision, read.revision)
            ? controls
            : read;
        const replace = (row: import('./types').ConversationView) =>
          row.id === conversation.id ? conversation : row;
        const typed = this.state.typedConversations;
        this.madeIncognito.delete(id);
        this.update({
          workspace,
          conversation,
          // The sidebar and header read the listed row, so a name the server
          // gave the conversation meanwhile shows there too (B230).
          conversations: this.state.conversations.map(replace),
          typedConversations: typed && {
            ...typed,
            rows: typed.rows.map(replace),
          },
        });
        // The chat changed between the two reads: its controls are the ones before.
        if (again && newerRevision(conversation.revision, workspace.revision))
          await this.refreshWorkspace(again - 1);
      }
    } catch (error) {
      if (!aborted(error) && ticket === this.selectionNumber)
        this.conversationFailed(id, error);
    }
  }
  /** A chat's controls as Row-Bot has them now, open or not; null when it can't be asked. */
  async controlsNow(
    id: string,
  ): Promise<import('./types').ConversationWorkspace | null> {
    await this.reconnectPromise?.catch(() => undefined);
    if (this.state.status !== 'ready' || !this.transport.workspace) return null;
    try {
      const workspace = await this.workspaceFor(id);
      const shown = this.state.workspace;
      if (
        shown?.conversation_id === id &&
        shown.revision !== workspace.revision
      )
        await this.refreshWorkspace();
      return workspace;
    } catch {
      return null;
    }
  }
  composer = (
    conversation: string,
    body: import('./types').ConversationComposerQuery,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.composer?.(conversation, body, signal));
  /** How much of each draft file the chat's model would see if sent now (H1): read only. */
  attachmentFit = (
    conversation: string,
    body: import('./types').AttachmentFitRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.attachmentFit?.(conversation, body, signal),
    );
  composerCommand = (
    conversation: string,
    command_id: import('./types').SlashCommandRead['command_id'],
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.composerCommand?.(conversation, { command_id }, signal),
    );
  /** The person's Undo on a setting Row-Bot changed (its step's result message). */
  undoSettingChange = (
    conversation: string,
    message_id: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.undoSettingChange?.(conversation, { message_id }, signal),
    );
  /** The memories one reply used ("Recalled N memories this turn", G2). */
  usedMemories = (
    conversation: string,
    message_id: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.usedMemories?.(conversation, message_id, signal),
    );
  /** Hold for review on a memory a reply used: it waits in Knowledge's Review (G2). */
  holdUsedMemoryForReview = (
    conversation: string,
    message_id: string,
    memory_id: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.holdUsedMemoryForReview?.(
        conversation,
        { message_id, memory_id },
        signal,
      ),
    );
  /** Undo Hold for review: the memory comes back as it was, unless changed since. */
  undoHoldUsedMemory = (
    conversation: string,
    message_id: string,
    memory_id: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.undoHoldUsedMemory?.(
        conversation,
        { message_id, memory_id },
        signal,
      ),
    );
  /** What deleting a chat's file would take, or why it can't go (5.6). */
  planChatFileDelete = (
    conversation: string,
    ref: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.planChatFileDelete?.(conversation, { ref }, signal),
    );
  /** Delete it: every version and part, held for ten minutes. */
  deleteChatFile = (conversation: string, ref: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.deleteChatFile?.(conversation, { ref }, signal),
    );
  undoChatFileDelete = (
    conversation: string,
    hold_id: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.undoChatFileDelete?.(conversation, { hold_id }, signal),
    );
  /** A file deleted in the last ten minutes, while it can be brought back. */
  deletedFile = (hold_id: string, signal?: AbortSignal) =>
    this.query(() => this.transport.deletedFile?.(hold_id, signal));
  /** Undo on the Remembered chip: forget the memory its save step added (G1). */
  forgetSavedMemory = (
    conversation: string,
    message_id: string,
    revision: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.forgetSavedMemory?.(
        conversation,
        { message_id, revision },
        signal,
      ),
    );
  /** Redo after that Undo: the memory comes back exactly as it was. */
  restoreSavedMemory = (
    conversation: string,
    message_id: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.restoreSavedMemory?.(conversation, { message_id }, signal),
    );
  /** One of Row-Bot's guides, from the copy this install ships. */
  guidePage = (route: string, signal?: AbortSignal) =>
    this.query(() => this.transport.guidePage?.(route, signal));
  private setDraftStatus(id: string, status: ClientState['draftStatus']): void {
    this.draftStates.set(id, status);
    if (this.state.selectedConversationId === id)
      this.update({ draftStatus: status });
  }
  savedDraft = (id: string, signal?: AbortSignal) =>
    this.query(() => this.transport.draft?.(id, signal));
  async resolveDraft(
    id: string,
    revision: string,
    keepLocal: boolean,
  ): Promise<void> {
    const saved = await this.savedDraft(id);
    if (saved.revision !== revision) throw { code: 'draft_revision_conflict' };
    if (this.draftWrites.has(id)) throw { code: 'operation_uncertain' };
    this.draftRevisions.set(id, saved.revision);
    this.windowDrafts.delete(id);
    if (keepLocal) {
      await this.saveDraft(id);
      if (this.dirtyDrafts.has(id))
        throw {
          code:
            this.draftStates.get(id) === 'conflict'
              ? 'draft_revision_conflict'
              : 'draft_save_failed',
        };
    } else {
      this.drafts.set(id, { text: saved.text, attachments: saved.attachments });
      this.dirtyDrafts.delete(id);
      this.keepOnDevice(id);
      this.setDraftStatus(id, 'saved');
      this.trimCleanDrafts();
    }
  }
  retryDraft(id: string): Promise<void> {
    return this.saveDraft(id);
  }
  /**
   * Another window of this app (the desktop Buddy, a second tab) saved a
   * draft. Adopt the server copy unless this window has unsaved work or an
   * unresolved conflict of its own; the server revision stays authoritative.
   */
  async refreshDraft(id: string): Promise<boolean> {
    const settled = () =>
      !this.dirtyDrafts.has(id) &&
      !this.draftWrites.has(id) &&
      this.draftStates.get(id) !== 'conflict';
    if (
      this.disposed ||
      !this.state.handshake ||
      !this.draftRevisions.has(id) ||
      !settled()
    )
      return false;
    const authentication = this.authenticationNumber;
    const known = this.draftRevisions.get(id);
    let saved: import('./types').DraftView | null | undefined;
    try {
      saved = await this.savedDraft(id, this.lifetime.signal);
    } catch {
      return false;
    }
    if (
      !saved ||
      saved.conversation_id !== id ||
      this.disposed ||
      authentication !== this.authenticationNumber ||
      saved.revision === known ||
      // Typing may have started, or been saved, while the read was in flight.
      this.draftRevisions.get(id) !== known ||
      !settled()
    )
      return false;
    this.adoptSavedDraft(id, saved);
    this.draftRevisions.set(id, saved.revision);
    this.draftStates.set(id, 'saved');
    if (this.state.selectedConversationId === id)
      this.update({ draftStatus: 'saved' });
    return true;
  }
  /**
   * Take the server copy, keeping the current draft object when its content
   * is the same: composers clear after Send only if the draft is still the
   * one they sent, and a re-read of that same text (another window's hint,
   * a reload) is not a change (B103).
   */
  private adoptSavedDraft(
    id: string,
    saved: { text: string; attachments: import('./types').AttachmentView[] },
  ): void {
    const current = this.drafts.get(id);
    if (
      current &&
      current.text === saved.text &&
      current.attachments.length === saved.attachments.length &&
      current.attachments.every(
        (attachment, index) =>
          attachment.attachment_ref === saved.attachments[index].attachment_ref,
      )
    )
      return;
    this.drafts.set(id, { text: saved.text, attachments: saved.attachments });
  }
  /**
   * Same-origin windows tell each other which draft changed (ids only, never
   * text) so each re-reads the server copy. Returns the unbind function.
   */
  bindDraftChannel(channel: DraftChannel): () => void {
    this.draftChannel?.close();
    this.draftChannel = channel;
    const listener = (event: MessageEvent) => {
      const data: unknown = event.data;
      if (
        !data ||
        typeof data !== 'object' ||
        (data as { type?: unknown }).type !== 'draft'
      )
        return;
      const { conversationId, instance } = data as {
        conversationId?: unknown;
        instance?: unknown;
      };
      if (
        typeof conversationId === 'string' &&
        conversationId.length <= 256 &&
        instance === this.state.handshake?.instance_id
      )
        void this.refreshDraft(conversationId);
    };
    channel.addEventListener('message', listener);
    return () => {
      channel.removeEventListener('message', listener);
      if (this.draftChannel === channel) {
        this.draftChannel = null;
        channel.close();
      }
    };
  }
  private draftChannel: DraftChannel | null = null;
  private announceDraft(id: string, revision: string): void {
    const instance = this.state.handshake?.instance_id;
    if (!instance) return;
    try {
      this.draftChannel?.postMessage({
        type: 'draft',
        conversationId: id,
        revision,
        instance,
      });
    } catch {
      /* A closed channel only costs the other window a focus re-read. */
    }
  }
  /** Text a reload would lose or that Row-Bot is still to get; what this window keeps across one isn't. */
  hasUnsavedDraft(): boolean {
    const instance = this.state.handshake?.instance_id;
    return [...this.dirtyDrafts].some(
      (id) =>
        !this.windowDrafts.has(id) ||
        !instance ||
        !this.device?.read(instance, id),
    );
  }
  async searchLibrary(
    query: string,
    conversation?: string,
    cursor?: string,
    project?: string,
  ): Promise<void> {
    const ticket = ++this.searchNumber,
      authentication = this.authenticationNumber;
    if (!query.trim()) {
      this.update({ search: null, searching: false });
      return;
    }
    this.update({ searching: true });
    try {
      const page = await this.query(() =>
        this.transport.search?.(
          query,
          conversation,
          cursor,
          project,
          this.lifetime.signal,
        ),
      );
      if (
        ticket === this.searchNumber &&
        authentication === this.authenticationNumber
      )
        this.update({ search: page, searching: false });
    } catch (error) {
      if (ticket === this.searchNumber) {
        this.update({ searching: false });
        throw error;
      }
    }
  }
  /**
   * Search on from the newest chats to the older ones, showing hits as they
   * come, until there are enough of them or every chat was read. A page reads
   * only so many chats, so the first one alone can miss a message that exists.
   */
  async searchAllChats(query: string): Promise<void> {
    const first = this.searchLibrary(query),
      ticket = this.searchNumber;
    await first;
    for (let pages = 1; pages < SEARCH_PAGES; pages += 1) {
      const found = this.state.search;
      if (
        ticket !== this.searchNumber ||
        !found?.next_cursor ||
        found.items.length >= SEARCH_HITS
      )
        return;
      this.update({ searching: true });
      try {
        const page = await this.query(() =>
          this.transport.search?.(
            query,
            undefined,
            found.next_cursor!,
            undefined,
            this.lifetime.signal,
          ),
        );
        if (ticket !== this.searchNumber) return;
        this.update({
          search: page && { ...page, items: [...found.items, ...page.items] },
          searching: false,
        });
      } catch {
        // A chat changed meanwhile: what was found stays, and so does that there is more to read.
        if (ticket === this.searchNumber) this.update({ searching: false });
        return;
      }
    }
  }
  async showHistory(message?: string, cursor?: string): Promise<void> {
    const id = this.state.selectedConversationId,
      selection = this.selectionNumber,
      ticket = ++this.historyNumber;
    if (
      !id ||
      this.state.loadingConversation ||
      this.state.conversation?.id !== id
    )
      return;
    try {
      const page = await this.query(() =>
        this.transport.history?.(id, message, cursor, this.selection.signal),
      );
      if (selection === this.selectionNumber && ticket === this.historyNumber)
        this.update({ history: page, historyFocus: message ?? null });
    } catch (error) {
      if (
        aborted(error) ||
        selection !== this.selectionNumber ||
        ticket !== this.historyNumber
      )
        return;
      throw error;
    }
  }
  showLatest(): void {
    this.historyNumber += 1;
    const trimmed = this.state.earlier.length > 0;
    this.update({
      history: null,
      historyFocus: null,
      earlier: [],
      loadingEarlier: false,
      // Trimmed rows can be loaded again by scrolling up.
      earlierAvailable: this.state.earlierAvailable || trimmed,
    });
  }
  /**
   * Load the rows before the first loaded row and keep them above the live
   * window. Each read anchors on the stable message ID of the oldest row
   * already shown, which still holds when the chat has changed; the last
   * page's cursor only tells the server where to look for it first.
   */
  async loadEarlier(): Promise<void> {
    const id = this.state.selectedConversationId,
      selection = this.selectionNumber,
      ticket = this.historyNumber;
    const loaded = [
      ...this.state.earlier,
      ...(this.state.projection?.rows ?? []),
    ];
    const anchor = loaded.find((row) => row.message_id)?.message_id;
    if (
      !id ||
      !anchor ||
      this.state.history ||
      this.state.loadingEarlier ||
      !this.state.earlierAvailable ||
      this.state.loadingConversation ||
      this.state.conversation?.id !== id
    )
      return;
    this.update({ loadingEarlier: true });
    try {
      const page = await this.query(() =>
        this.transport.history?.(
          id,
          anchor,
          this.earlierCursor,
          this.selection.signal,
        ),
      );
      if (selection !== this.selectionNumber || ticket !== this.historyNumber)
        return;
      if (page.conversation_id !== id) throw new Error('protocol_incompatible');
      this.earlierCursor = page.previous_cursor ?? undefined;
      const at = page.rows.findIndex((row) => row.message_id === anchor);
      const known = new Set(
        [...this.state.earlier, ...(this.state.projection?.rows ?? [])].map(
          (row) => row.id,
        ),
      );
      const older = (at < 0 ? [] : page.rows.slice(0, at)).filter(
        (row) => !known.has(row.id),
      );
      this.update({
        earlier: [...older, ...this.state.earlier],
        earlierAvailable: at > 0 && Boolean(page.previous_cursor),
        loadingEarlier: false,
      });
    } catch (error) {
      if (selection !== this.selectionNumber || ticket !== this.historyNumber)
        return;
      this.update({ loadingEarlier: false });
      if (aborted(error)) return;
      throw error;
    }
  }
  private async query<T>(operation: () => Promise<T> | undefined): Promise<T> {
    const authentication = this.authenticationNumber;
    if (!this.state.handshake || !this.online || this.disposed)
      throw clientError({ code: 'authentication_required' });
    const promise = operation();
    if (!promise) throw clientError({ code: 'capability_unavailable' });
    try {
      const value = await promise;
      if (
        authentication !== this.authenticationNumber ||
        !this.state.handshake ||
        this.disposed
      )
        throw clientError({ code: 'capability_revoked' });
      return value;
    } catch (error) {
      if (
        authentication === this.authenticationNumber &&
        clientError(error).recovery === 'authenticate'
      )
        this.failed(error);
      if (failureStatus(clientError(error)) === 'incompatible')
        this.onRefusedAnswer();
      throw error;
    }
  }
  recentConversations = (signal?: AbortSignal) =>
    this.query(() =>
      this.transport.listConversations(undefined, signal, 'all'),
    );
  /** The newest conversations of one listing group, one page of `limit`. */
  conversationsOfGroup = (
    group: import('./types').ConversationListGroup,
    limit: number,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.listConversations(undefined, signal, group, limit),
    );
  library = (
    kind: 'artifact' | 'workspace',
    cursor?: string,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.library?.(kind, cursor, signal));
  messageText = (
    conversation: string,
    message: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.messageText?.(conversation, message, cursor, signal),
    );
  delegatedActivity = (
    conversation: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.authenticatedResult(async (combined) => {
      if (!this.transport.delegatedActivity)
        throw { code: 'capability_unavailable' };
      return this.transport.delegatedActivity(conversation, cursor, combined);
    }, signal);
  delegatedRun = (conversation: string, run: string, signal?: AbortSignal) =>
    this.authenticatedResult(async (combined) => {
      if (!this.transport.delegatedRun)
        throw { code: 'capability_unavailable' };
      return this.transport.delegatedRun(conversation, run, combined);
    }, signal);
  queue = (
    conversation: string,
    generation?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.queue?.(conversation, generation, cursor, signal),
    );
  waitingMessages = (conversation: string, signal?: AbortSignal) =>
    this.query(() => this.transport.waitingMessages?.(conversation, signal));
  workspaceFor = (conversation: string, signal?: AbortSignal) =>
    this.query(() => this.transport.workspace?.(conversation, signal));
  steering = (
    conversation: string,
    generation?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.steering?.(conversation, generation, cursor, signal),
    );
  deckSetup = (signal?: AbortSignal) =>
    this.query(() => this.transport.deckSetup?.(signal));
  providerStatus = (signal?: AbortSignal) =>
    this.query(() => this.transport.providerStatus?.(signal));
  liveProviderStatus = (signal?: AbortSignal, recent = false) =>
    this.readOrRecent(
      'providers',
      () => this.query(() => this.transport.liveProviderStatus?.(signal)),
      recent ? 1000 : 0,
      signal,
    );
  refreshLiveProvider = (provider: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.refreshLiveProvider)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.refreshLiveProvider(provider, signal);
    });
  liveProviderRefresh = (signal?: AbortSignal) =>
    this.query(() => this.transport.liveProviderRefresh?.(signal));
  testLiveProviderRuntime = (provider: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.testLiveProviderRuntime)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.testLiveProviderRuntime(provider, signal);
    });
  /** Claude Code's install from Anthropic (H14): its progress. */
  claudeCodeInstall = (signal?: AbortSignal) =>
    this.authenticatedResult((current) => {
      if (!this.transport.claudeCodeInstall)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.claudeCodeInstall(current);
    }, signal);
  /** Install (or, with `update`, reinstall) the newest Claude Code. */
  installClaudeCode = (update: boolean) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.installClaudeCode)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.installClaudeCode(update, signal);
    });
  /** Claude's own sign-in (H15); `switchAccount` signs Claude Code out first. */
  openClaudeSignIn = (cols: number, rows: number, switchAccount = false) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.openClaudeSignIn)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.openClaudeSignIn(cols, rows, switchAccount, signal);
    });
  readClaudeSignIn = (signIn: string, cursor: number, signal?: AbortSignal) =>
    this.authenticatedResult((current) => {
      if (!this.transport.readClaudeSignIn)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.readClaudeSignIn(signIn, cursor, current);
    }, signal);
  writeClaudeSignIn = (signIn: string, data: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.writeClaudeSignIn)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.writeClaudeSignIn(signIn, data, signal);
    });
  resizeClaudeSignIn = (signIn: string, cols: number, rows: number) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.resizeClaudeSignIn)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.resizeClaudeSignIn(signIn, cols, rows, signal);
    });
  closeClaudeSignIn = (signIn: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.closeClaudeSignIn)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.closeClaudeSignIn(signIn, signal);
    });
  integrationSources = (signal?: AbortSignal) =>
    this.query(() => this.transport.integrationSources?.(signal));
  updateIntegrationSource = (source: string, signal?: AbortSignal) =>
    this.query(() => this.transport.updateIntegrationSource?.(source, signal));
  workflowTemplates = (signal?: AbortSignal) =>
    this.query(() => this.transport.workflowTemplates?.(signal));
  createFromWorkflowTemplate = (template: string, signal?: AbortSignal) =>
    this.query(() => this.transport.useWorkflowTemplate?.(template, signal));
  setIntegrationSourceOptIn = (
    source: string,
    on: boolean,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.setIntegrationSourceOptIn?.(source, on, signal),
    );
  catalogSchedule = (signal?: AbortSignal) =>
    this.query(() => this.transport.catalogSchedule?.(signal));
  setCatalogSchedule = (
    body: import('./types').CatalogSchedule,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.setCatalogSchedule?.(body, signal));
  integrationApps = (query = '', signal?: AbortSignal) =>
    this.query(() => this.transport.integrationApps?.(query, signal));
  integrationIcons = (icons: string[], signal?: AbortSignal) =>
    this.query(() => this.transport.integrationIcons?.(icons, signal));
  /** One finished step's app view (MCP Apps): its frame address and what to send it. */
  renderAppView = (
    conversation: string,
    callId: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.renderAppView?.(conversation, callId, signal),
    );
  /** A view calling its own app: Row-Bot applies the app's access and the chat's approvals. */
  callAppViewTool = (
    render: string,
    body: import('./types').AppViewToolCall,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.callAppViewTool?.(render, body, signal));
  appViewSettings = (signal?: AbortSignal) =>
    this.query(() => this.transport.appViewSettings?.(signal));
  setAppViewSettings = (
    body: import('./types').AppViewSettings,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.setAppViewSettings?.(body, signal));
  setAppViewAppSetting = (
    body: import('./types').AppViewAppSetting,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.setAppViewAppSetting?.(body, signal));
  integrationItems = (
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
  ) => this.query(() => this.transport.integrationItems?.(options, signal));
  searchIntegrationItems = (
    body: import('./types').IntegrationSearchRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.searchIntegrationItems?.(body, signal));
  resolveIntegration = (
    body: import('./types').IntegrationResolveRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.resolveIntegration?.(body, signal));
  /** Retry on an unfinished change; it is checked again, never sent again. */
  settleIntegration = (
    body: import('./types').IntegrationSettleRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.settleIntegration?.(body, signal));
  /** Stop an app that is still starting (its files are being checked). */
  stopIntegration = (
    body: import('./types').IntegrationSettleRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.stopIntegration?.(body, signal));
  uploadIntegration = (file: Blob, name: string, signal?: AbortSignal) =>
    this.query(() => this.transport.uploadIntegration?.(file, name, signal));
  integrationDetail = (
    options: { item_id: string; revision?: string },
    signal?: AbortSignal,
  ) => this.query(() => this.transport.integrationDetail?.(options, signal));
  reviewInstallPlan = (
    body: import('./types').PlanReviewRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.reviewInstallPlan?.(body, signal));
  startInstallPlan = (
    body: import('./types').PlanStartRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.startInstallPlan?.(body, signal));
  installPlan = (plan: string, signal?: AbortSignal) =>
    this.query(() => this.transport.installPlan?.(plan, signal));
  continueInstallPlan = (
    plan: string,
    body: import('./types').PlanContinueRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() => this.transport.continueInstallPlan?.(plan, body, signal));
  cancelInstallPlan = (plan: string, signal?: AbortSignal) =>
    this.query(() => this.transport.cancelInstallPlan?.(plan, signal));
  finishInstallPlanSignIn = (
    plan: string,
    body: import('./types').PlanSignInRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.finishInstallPlanSignIn?.(plan, body, signal),
    );
  mcpConfiguration = (
    query: string,
    cursor?: string,
    signal?: AbortSignal,
    target?: import('./types').McpTarget,
  ) =>
    this.query(() =>
      this.transport.mcpConfiguration?.(query, cursor, signal, target),
    );
  mcpPolicy = (
    query: { server_id: string | null; query: string; cursor?: string },
    signal?: AbortSignal,
    target?: import('./types').McpTarget,
  ) =>
    this.query(() =>
      this.transport.mcpPolicy?.(
        query.server_id,
        query.query,
        query.cursor,
        signal,
        target,
      ),
    );
  /** "Enable in chat" for external MCP tools (B130). */
  mcpChat = (signal?: AbortSignal) =>
    this.query(() => this.transport.mcpChat?.(signal));
  reviewMcpChat = (
    body: import('./types').McpChatReviewRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.reviewMcpChat?.(body, signal));
  executeMcpChat = async (
    original: {
      command_id: string;
      type: 'mcp.facade.control';
      payload: { resource_revision: string; enabled: boolean };
    },
    review: { nonce?: string },
  ) => {
    const handshake = this.state.handshake;
    if (!handshake || !review.nonce)
      throw clientError({ code: 'approval_expired' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
      payload: { ...original.payload, nonce: review.nonce },
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) =>
      this.transport.command(null, command, original.command_id, signal),
    );
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return {
      command_id: result.command_id,
      status: result.status,
      native_mcp: result.native_mcp ?? undefined,
    };
  };
  reviewMcpPolicy = (body: unknown, signal?: AbortSignal) => {
    const input = validateWire<import('./types').McpPolicyRequest>(
      'McpPolicyRequest',
      body,
    );
    return this.query(() => this.transport.reviewMcpPolicy?.(input, signal));
  };
  reviewMcpConfiguration = (body: unknown, signal?: AbortSignal) => {
    const input = validateWire<import('./types').McpConfigurationReviewRequest>(
      'McpConfigurationReviewRequest',
      body,
    );
    return this.query(() =>
      this.transport.reviewMcpConfiguration?.(input, signal),
    );
  };
  executeMcpConfiguration = async (
    original: {
      command_id: string;
      type: 'mcp.configuration.save' | 'mcp.configuration.control';
      payload: {
        configuration_revision: string;
        intent: unknown;
        target?: import('./types').McpTarget;
      };
    },
    review: { nonce?: string },
  ) => {
    const handshake = this.state.handshake;
    if (!handshake || !review.nonce)
      throw clientError({ code: 'approval_expired' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
      payload: { ...original.payload, nonce: review.nonce },
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) =>
      this.transport.command(null, command, original.command_id, signal),
    );
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return {
      command_id: result.command_id,
      status: result.status,
      mcp_configuration: result.mcp_configuration ?? undefined,
    };
  };
  defaultModel = (signal?: AbortSignal) =>
    this.query(() => this.transport.defaultModel?.(signal));
  knowledgeEditor = (entity: string | null, signal?: AbortSignal) =>
    this.query(() => this.transport.knowledgeEditor?.(entity, signal));
  knowledgeEntityDetail = (entity: string, signal?: AbortSignal) =>
    this.query(() => this.transport.knowledgeEntityDetail?.(entity, signal));
  knowledgeEntityProvenance = (entity: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.knowledgeEntityProvenance?.(entity, signal),
    );
  knowledgeEarlierText = (entity: string, signal?: AbortSignal) =>
    this.query(() => this.transport.knowledgeEarlierText?.(entity, signal));
  changeKnowledgeEarlierText = (
    entity: string,
    body: import('./types').KnowledgeEarlierRequest,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.changeKnowledgeEarlierText)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.changeKnowledgeEarlierText(entity, body, signal);
    });
  unaskedMemoryChanges = (entity: string, signal?: AbortSignal) =>
    this.query(() => this.transport.unaskedMemoryChanges?.(entity, signal));
  putBackMemoryChange = (
    entity: string,
    body: import('./types').KnowledgeUnaskedRequest,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.putBackMemoryChange)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.putBackMemoryChange(entity, body, signal);
    });
  knowledgeRecalls = (signal?: AbortSignal) =>
    this.query(() => this.transport.knowledgeRecalls?.(signal));
  knowledgeChangeLog = (signal?: AbortSignal) =>
    this.query(() => this.transport.knowledgeChangeLog?.(signal));
  knowledgeGraph = (limit = 250, signal?: AbortSignal, project = '') =>
    this.query(() => this.transport.knowledgeGraph?.(limit, signal, project));
  monitorSnapshot = (signal?: AbortSignal) =>
    this.query(() => this.transport.monitorSnapshot?.(signal));
  /** Background processes (F1, F6): every one, or one conversation's, running ones first. */
  backgroundProcesses = (conversationId?: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.backgroundProcesses?.(conversationId, signal),
    );
  backgroundProcess = (processId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.backgroundProcess?.(processId, signal));
  backgroundProcessOutput = (
    processId: string,
    after = 0,
    limit = 65536,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.backgroundProcessOutput?.(processId, after, limit, signal),
    );
  /** Stop a background process and everything it started; no approval. */
  stopBackgroundProcess = (processId: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.stopBackgroundProcess)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.stopBackgroundProcess(processId, signal);
    });
  /** Recordings (F2): every one, or one conversation's, running ones first. */
  recordings = (conversationId?: string, signal?: AbortSignal) =>
    this.query(() => this.transport.recordings?.(conversationId, signal));
  /** Stop a recording; its video is saved to the conversation's files. No approval. */
  stopRecording = (recordingId: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.stopRecording)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.stopRecording(recordingId, signal);
    });
  /** Try again to save a recording whose video couldn't be saved to its chat and was kept. */
  saveRecording = (recordingId: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.saveRecording)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.saveRecording(recordingId, signal);
    });
  revealRecording = (recordingId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.revealRecording?.(recordingId, signal));
  /** A conversation's code folder's sandbox (F18): Docker, its image, what Prepare would install. */
  conversationSandbox = (conversationId: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.conversationSandbox?.(conversationId, signal),
    );
  /** One Prepare sandbox (or image download) job, read live. */
  sandboxJob = (jobId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.sandboxJob?.(jobId, signal));
  /** Prepare sandbox, after the person confirmed it: the network is on for the install only. */
  prepareSandbox = (conversationId: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.prepareSandbox)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.prepareSandbox(conversationId, signal);
    });
  /** Download the sandbox image, after the person confirmed it. */
  pullSandboxImage = (conversationId: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.pullSandboxImage)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.pullSandboxImage(conversationId, signal);
    });
  /** Stop a sandbox job; the network goes off again. No approval. */
  stopSandboxJob = (jobId: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.stopSandboxJob)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.stopSandboxJob(jobId, signal);
    });
  /**
   * The folders in one folder of the Developer workspace root (F19): how a
   * device with no folder picker chooses a code folder. The server checks
   * every path against the root.
   */
  workspaceFolders = (path = '', signal?: AbortSignal) =>
    this.query(() => this.transport.workspaceFolders?.(path, signal));
  /** Video edits (F3): every one, or one conversation's, running ones first. */
  videoEdits = (conversationId?: string, signal?: AbortSignal) =>
    this.query(() => this.transport.videoEdits?.(conversationId, signal));
  /** Stop a video edit; nothing is saved. No approval. */
  stopVideoEdit = (editId: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.stopVideoEdit)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.stopVideoEdit(editId, signal);
    });
  /** Files sent to the person's devices or a chat app (F7). */
  delivery = (deliveryId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.delivery?.(deliveryId, signal));
  /** "Send to your devices instead" for files that didn't go to a chat app. */
  sendDeliveryToDevices = (deliveryId: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.sendDeliveryToDevices)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.sendDeliveryToDevices(deliveryId, signal);
    });
  /** Pages the agent made (N5): every one (Library › Pages), or one chat's. */
  pages = (conversationId?: string, signal?: AbortSignal) =>
    this.query(() => this.transport.pages?.(conversationId, signal));
  page = (pageId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.page?.(pageId, signal));
  /** The conversations one started, proposed or messaged, with what each is doing. */
  conversationLinks = (conversationId: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.conversationLinks?.(conversationId, signal),
    );
  /** The names of the chats an answer in this one links to. */
  linkedChats = (conversationId: string, ids: string[], signal?: AbortSignal) =>
    this.query(() => this.transport.linkedChats?.(conversationId, ids, signal));
  /** Stop a chat that isn't the open one: read first, as its revision moves while it works. */
  stopOther = async (conversationId: string) => {
    const { revision } = await this.query(() =>
      this.transport.getConversation(conversationId),
    );
    return this.intent(conversationId, 'conversation.stop', {}, revision);
  };
  /** The person's ticks and sent choices on this chat's answer components (F3). */
  answerState = (conversationId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.answerState?.(conversationId, signal));
  /** One tick or sent choice, checked against the revision last read. */
  saveAnswerState = (conversationId: string, change: AnswerStateChange) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.saveAnswerState)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.saveAnswerState(conversationId, change, signal);
    });
  /** The values of a surface's sources, read on this computer (generative UI, private bindings). */
  surfaceData = (
    conversationId: string,
    body: { message_id: string; surface_id: string; refresh?: boolean },
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.surfaceData?.(
        conversationId,
        { refresh: false, ...body },
        signal,
      ),
    );
  /** A product Row-Bot read in this chat (J3), for its card, and its photos. */
  product = (conversationId: string, productId: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.product?.(conversationId, productId, signal),
    );
  productImage = (
    conversationId: string,
    productId: string,
    number: number,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.productImage?.(conversationId, productId, number, signal),
    );
  /** Projects (5.6): every one, most recently used first (archived too when asked). */
  projects = (archived = false, signal?: AbortSignal) =>
    this.query(() => this.transport.listProjects?.(archived, signal));
  /** A page of one project's chats (`none`: chats in no project). */
  projectConversations = (
    project: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.listConversations(cursor, signal, 'all', 50, project),
    );
  createProject = (body: ProjectCreateRequest) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.createProject)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.createProject(body, signal);
    });
  updateProject = (project: string, body: ProjectUpdateRequest) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.updateProject)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.updateProject(project, body, signal);
    });
  /** Move chats into a project, or out of any (`''`); the lists read again. */
  moveToProject = async (conversationIds: string[], project: string) => {
    const result = await this.changingOpenChat(conversationIds, () =>
      this.authenticatedResult((signal) => {
        if (!this.transport.moveToProject)
          throw clientError({ code: 'capability_unavailable' });
        return this.transport.moveToProject(
          { conversation_ids: conversationIds, project_id: project },
          signal,
        );
      }),
    );
    // The rows say so at once: until the lists are read again they would
    // still show, and carry when dragged, the project each chat left.
    const moved = new Set(conversationIds);
    const place = (row: import('./types').ConversationView) =>
      moved.has(row.id) ? { ...row, project_id: project || null } : row;
    const typed = this.state.typedConversations;
    this.update({
      conversations: this.state.conversations.map(place),
      typedConversations: typed && { ...typed, rows: typed.rows.map(place) },
    });
    void this.loadMoreConversations(true);
    return result;
  };
  deleteProject = async (project: string, deleteChats: boolean) => {
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.deleteProject)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.deleteProject(
        project,
        { delete_chats: deleteChats },
        signal,
      );
    });
    void this.loadMoreConversations(true);
    return result;
  };
  restoreProject = async (project: string) => {
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.restoreProject)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.restoreProject(project, signal);
    });
    void this.loadMoreConversations(true);
    return result;
  };
  /** A project's documents (5.6 P4), in the order they were added. */
  projectDocuments = (project: string, signal?: AbortSignal) =>
    this.query(() => this.transport.listProjectDocuments?.(project, signal));
  /** Add documents from Knowledge to a project; the list comes back. */
  addProjectDocuments = (project: string, documentIds: string[]) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.addProjectDocuments)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.addProjectDocuments(
        project,
        { document_ids: documentIds },
        signal,
      );
    });
  /** Always include a project document in full with every message, or only search it. */
  updateProjectDocument = (
    project: string,
    document: string,
    alwaysInclude: boolean,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.updateProjectDocument)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.updateProjectDocument(
        project,
        document,
        { always_include: alwaysInclude },
        signal,
      );
    });
  /** The documents a chat is pointed at (H3): it searches only those. */
  conversationDocuments = (conversation: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.conversationDocuments?.(conversation, signal),
    );
  pointConversationAt = (
    conversation: string,
    documentIds: string[],
    all = false,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.pointConversationAt)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.pointConversationAt(
        conversation,
        { document_ids: documentIds, all },
        signal,
      );
    });
  /** Take a document out of a project; it stays in Knowledge. */
  removeProjectDocument = (project: string, document: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.removeProjectDocument)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.removeProjectDocument(project, document, signal);
    });
  /** The Home Board (generative UI): the surfaces the person pinned. */
  board = (signal?: AbortSignal) =>
    this.query(() => this.transport.board?.(signal));
  pinToBoard = (body: {
    conversation_id: string;
    message_id: string;
    surface_id: string;
  }) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.pinToBoard)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.pinToBoard(body, signal);
    });
  unpinFromBoard = (pinId: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.unpinFromBoard)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.unpinFromBoard(pinId, signal);
    });
  /** One frame address for a visual in a reply (F3): served once, sandboxed, no network. */
  visualFrame = (
    conversationId: string,
    html: string,
    theme: PageTheme,
    signal?: AbortSignal,
  ) =>
    this.authenticatedResult((current) => {
      if (!this.transport.createVisualFrame)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.createVisualFrame(
        conversationId,
        { html, theme },
        current,
      );
    }, signal);
  /** A visual in a reply as a page beside its chat: the person's "Open as page" (F3). */
  createVisualPage = (conversationId: string, title: string, html: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.createVisualPage)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.createVisualPage(
        conversationId,
        { title, html },
        signal,
      );
    });
  /** "Save as a skill" (C1): this chat's offers and drafts. */
  skillOffers = (conversationId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.skillOffers?.(conversationId, signal));
  /** Draft a skill from the turn that ends with this reply (an offer, or "Save as skill"). */
  draftSkill = (
    conversationId: string,
    messageId: string,
    offerId?: string,
    cancel?: AbortSignal,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.draftSkill)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.draftSkill(
        conversationId,
        offerId
          ? { message_id: messageId, offer_id: offerId }
          : { message_id: messageId },
        signal,
      );
    }, cancel);
  /** "Not now": the offer closes and its task isn't offered again for a while. */
  dismissSkillOffer = (conversationId: string, offerId: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.dismissSkillOffer)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.dismissSkillOffer(conversationId, offerId, signal);
    });
  /** One frame address for a page, served once to its sandboxed frame. */
  pageFrame = (pageId: string, theme: PageTheme, signal?: AbortSignal) =>
    this.authenticatedResult((current) => {
      if (!this.transport.pageFrame)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.pageFrame(pageId, theme, current);
    }, signal);
  /** A page's state from its bridge (checked again by Row-Bot). */
  savePageState = (pageId: string, state: Record<string, unknown>) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.savePageState)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.savePageState(pageId, state, signal);
    });
  /** One decision from a page's bridge; only the person's Send posts them. */
  savePageDecision = (pageId: string, decision: PageDecisionWrite) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.savePageDecision)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.savePageDecision(pageId, decision, signal);
    });
  /** The local addresses a conversation's browser may open now (F4). */
  browserLocalAddresses = (conversation: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.browserLocalAddresses?.(conversation, signal),
    );
  /** Remove one local address from a conversation; no approval. */
  removeBrowserLocalAddress = (conversation: string, grant: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.removeBrowserLocalAddress)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.removeBrowserLocalAddress(
        conversation,
        grant,
        signal,
      );
    });
  /** The sidebar's one indicator: problems and an update (rows 12, 13). */
  attention = (signal?: AbortSignal) =>
    this.query(() => this.transport.attention?.(signal));
  /** The out-of-memory notice is read (U8): gone until the next such restart. */
  dismissMemoryNotice = () =>
    this.query(() => this.transport.dismissMemoryNotice?.());
  /** A workflow's failed run leaves Needs you until a newer run needs the person. */
  dismissWorkflowFailure = (taskId: string) =>
    this.query(() => this.transport.dismissWorkflowFailure?.(taskId));
  /** Library › Media (5.3.1 B3). */
  media = (filter: { query?: string; kind?: string }, signal?: AbortSignal) =>
    this.query(() => this.transport.media?.(filter, signal));
  setMediaTags = (ref: string, tags: string[]) =>
    this.query(() => this.transport.setMediaTags?.(ref, tags));
  /** The outputs list (W3): a chat's Outputs pane, Library › Media, the phone's Files. */
  outputs = (filter: OutputFilter, signal?: AbortSignal) =>
    this.query(() => this.transport.outputs?.(filter, signal));
  /** A video project (5.3.1 B3): read, change, go back, make again. */
  videoProject = (projectId: string, version?: number, signal?: AbortSignal) =>
    this.query(() => this.transport.videoProject?.(projectId, version, signal));
  changeVideoProject = (projectId: string, change: VideoProjectChange) =>
    this.query(() => this.transport.changeVideoProject?.(projectId, change));
  restoreVideoProject = (projectId: string, number: number) =>
    this.query(() => this.transport.restoreVideoProject?.(projectId, number));
  stopVideoProject = (projectId: string, number: number) =>
    this.query(() => this.transport.stopVideoProject?.(projectId, number));
  makeVideoProject = (projectId: string, choice?: VideoProjectMake) =>
    this.query(() => this.transport.makeVideoProject?.(projectId, choice));
  approveVideoScenes = (projectId: string, approval: VideoSceneApproval) =>
    this.query(() => this.transport.approveVideoScenes?.(projectId, approval));
  videoSceneFrame = (
    projectId: string,
    sceneId: string,
    version?: number,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.videoSceneFrame?.(projectId, sceneId, version, signal),
    );
  /** What conversations wait for (5.3.1); a stopped one starts nothing. */
  waits = (signal?: AbortSignal) =>
    this.query(() => this.transport.waits?.(signal));
  /** *keepalive*: it still reaches the server if the page goes away meanwhile. */
  stopWait = (waitId: string, keepalive = false) =>
    this.query(() => this.transport.stopWait?.(waitId, keepalive));
  /** A watch's Pause, Resume, Check now and Extend; /watch with no model call (B4). */
  controlWatch = (waitId: string, body: import('./types').WatchControl) =>
    this.query(() => this.transport.controlWatch?.(waitId, body));
  setWatch = (conversationId: string, body: import('./types').WatchCreate) =>
    this.query(() => this.transport.setWatch?.(conversationId, body));
  /** The activity log (D1): every tool action, its outcome and who decided. */
  activity = (
    filters: import('./types').ActivityFilters,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.activity?.(filters, signal));
  activitySummary = (since: number, signal?: AbortSignal) =>
    this.query(() => this.transport.activitySummary?.(since, signal));
  exportActivity = (body: import('./types').ActivityExportRequest) =>
    this.query(() => this.transport.exportActivity?.(body));
  clearActivity = () => this.query(() => this.transport.clearActivity?.());
  /** Always allow (D1): the person's standing rules; a rule is made only from a card. */
  approvalRules = (signal?: AbortSignal) =>
    this.query(() => this.transport.approvalRules?.(signal));
  createApprovalRule = (body: import('./types').ApprovalRuleCreate) =>
    this.query(() => this.transport.createApprovalRule?.(body));
  updateApprovalRule = (
    ruleId: string,
    body: import('./types').ApprovalRuleUpdate,
  ) => this.query(() => this.transport.updateApprovalRule?.(ruleId, body));
  deleteApprovalRule = (ruleId: string) =>
    this.query(() => this.transport.deleteApprovalRule?.(ruleId));
  dryRunApprovalRule = (
    body: import('./types').ApprovalRuleDryRunRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.dryRunApprovalRule?.(body, signal));
  /** Proactive Row-Bot (see `features/proactive/proactive-state.ts`). */
  proactiveMoments = (signal?: AbortSignal) =>
    this.query(() => this.transport.proactiveMoments?.(signal));
  proactiveMoment = (momentId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.proactiveMoment?.(momentId, signal));
  proactiveFeedback = (
    momentId: string,
    feedback: import('./types').ProactiveFeedback,
  ) => this.query(() => this.transport.proactiveFeedback?.(momentId, feedback));
  proactiveActivity = (before?: number, limit?: number, signal?: AbortSignal) =>
    this.query(() => this.transport.proactiveActivity?.(before, limit, signal));
  proactiveSettings = (signal?: AbortSignal) =>
    this.query(() => this.transport.proactiveSettings?.(signal));
  changeProactiveSettings = (
    change: import('./types').ProactiveSettingsChange,
  ) => this.query(() => this.transport.changeProactiveSettings?.(change));
  addProactiveRule = (rule: import('./types').ProactiveRuleWrite) =>
    this.query(() => this.transport.addProactiveRule?.(rule));
  changeProactiveRule = (
    ruleId: string,
    rule: import('./types').ProactiveRuleWrite,
  ) => this.query(() => this.transport.changeProactiveRule?.(ruleId, rule));
  deleteProactiveRule = (ruleId: string) =>
    this.query(() => this.transport.deleteProactiveRule?.(ruleId));
  proactiveDrafts = (signal?: AbortSignal) =>
    this.query(() => this.transport.proactiveDrafts?.(signal));
  proactiveDraft = (draftId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.proactiveDraft?.(draftId, signal));
  saveProactiveDraft = (
    draftId: string,
    edit: import('./types').ProactiveDraftEdit,
  ) => this.query(() => this.transport.saveProactiveDraft?.(draftId, edit));
  askToSendProactiveDraft = (draftId: string) =>
    this.query(() => this.transport.askToSendProactiveDraft?.(draftId));
  answerProactiveDraftSend = (
    draftId: string,
    answer: import('./types').ProactiveDraftSendAnswer,
  ) =>
    this.query(() =>
      this.transport.answerProactiveDraftSend?.(draftId, answer),
    );
  proactivePreview = (signal?: AbortSignal) =>
    this.query(() => this.transport.proactivePreview?.(signal));
  noteProactiveBoundary = (boundary: import('./types').ProactiveBoundary) =>
    this.query(() => this.transport.noteProactiveBoundary?.(boundary));
  /** Settings › Payments (preview). */
  payments = (signal?: AbortSignal) =>
    this.query(() => this.transport.payments?.(signal));
  changePaymentsSettings = (change: import('./types').PaymentsSettingsChange) =>
    this.query(() => this.transport.changePaymentsSettings?.(change));
  pausePayments = (paused: boolean) =>
    this.query(() => this.transport.pausePayments?.(paused));
  addPaymentsAllowance = (
    allowance: import('./types').PaymentsAllowanceWrite,
  ) => this.query(() => this.transport.addPaymentsAllowance?.(allowance));
  pausePaymentsAllowance = (allowanceId: string, paused: boolean) =>
    this.query(() =>
      this.transport.pausePaymentsAllowance?.(allowanceId, paused),
    );
  deletePaymentsAllowance = (allowanceId: string) =>
    this.query(() => this.transport.deletePaymentsAllowance?.(allowanceId));
  startPaymentsLinkSignIn = () =>
    this.query(() => this.transport.startPaymentsLinkSignIn?.());
  signOutPaymentsLink = () =>
    this.query(() => this.transport.signOutPaymentsLink?.());
  /** Settings › Storage: the models-and-runtimes location (SB1, S8). */
  downloadsLocation = (signal?: AbortSignal) =>
    this.query(() => this.transport.downloadsLocation?.(signal));
  planDownloadsMove = (folderGrant: string | null, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.planDownloadsMove?.({ folder_grant: folderGrant }, signal),
    );
  startDownloadsMove = (folderGrant: string | null) =>
    this.query(() =>
      this.transport.startDownloadsMove?.({ folder_grant: folderGrant }),
    );
  cancelDownloadsMove = () =>
    this.query(() => this.transport.cancelDownloadsMove?.());
  /** Settings › Storage (S1): each area with its size, Free up and Open folder. */
  storage = (signal?: AbortSignal) =>
    this.query(() => this.transport.storage?.(signal));
  /** What an earlier restore damaged is read (U108): gone until another restore. */
  dismissRestoredDamage = () =>
    this.query(() => this.transport.dismissRestoredDamage?.());
  planStorageFreeUp = (area: string, signal?: AbortSignal) =>
    this.query(() => this.transport.planStorageFreeUp?.(area, signal));
  freeUpStorage = (area: string) =>
    this.query(() => this.transport.freeUpStorage?.(area));
  putBackStorageHeld = (area: string, holdId: string) =>
    this.query(() => this.transport.putBackStorageHeld?.(area, holdId));
  deleteStorageHeld = (area: string) =>
    this.query(() => this.transport.deleteStorageHeld?.(area));
  deleteStorageRemoved = (
    area: string,
    copyId: string | null,
    lastText = false,
  ) =>
    this.query(() =>
      this.transport.deleteStorageRemoved?.(area, copyId, lastText),
    );
  openStorageFolder = (area: string) =>
    this.query(() => this.transport.openStorageFolder?.(area));
  /** The Python installed for the person's code (L3-5). */
  removeProjectsPython = () =>
    this.query(() => this.transport.removeProjectsPython?.());
  /** Sandboxes (5.3.1 B4): second Row-Bots, kept apart from this one. */
  rowBotSandboxes = (signal?: AbortSignal) =>
    this.query(() => this.transport.rowBotSandboxes?.(signal));
  createRowBotSandbox = (body: RowBotSandboxCreate) =>
    this.query(() => this.transport.createRowBotSandbox?.(body));
  actOnRowBotSandbox = (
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
  ) => this.query(() => this.transport.actOnRowBotSandbox?.(sandboxId, action));
  rowBotSandboxLink = (sandboxId: string) =>
    this.query(() => this.transport.rowBotSandboxLink?.(sandboxId));
  deleteRowBotSandbox = (sandboxId: string) =>
    this.query(() => this.transport.deleteRowBotSandbox?.(sandboxId));
  /** Copy diagnostics (X8): its logs and settings, never a key. */
  rowBotSandboxDiagnostics = (sandboxId: string) =>
    this.query(() => this.transport.rowBotSandboxDiagnostics?.(sandboxId));
  /** What Bring in and "Use in my Row-Bot" offer (X2). */
  rowBotSandboxItems = (sandboxId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.rowBotSandboxItems?.(sandboxId, signal));
  bringIntoRowBotSandbox = (sandboxId: string, refs: string[]) =>
    this.query(() => this.transport.bringIntoRowBotSandbox?.(sandboxId, refs));
  /** Without a binding, the card; with the shown card's binding, keep it. */
  keepFromRowBotSandbox = (sandboxId: string, ref: string, binding = '') =>
    this.query(() =>
      this.transport.keepFromRowBotSandbox?.(sandboxId, ref, binding),
    );
  /** The brand kit (5.3.1 B3). */
  videoBrand = (signal?: AbortSignal) =>
    this.query(() => this.transport.videoBrand?.(signal));
  saveVideoBrand = (brand: VideoBrand) =>
    this.query(() => this.transport.saveVideoBrand?.(brand));
  /** The person's appearance, kept by the server (SB2). */
  appearance = (signal?: AbortSignal) =>
    this.query(() => this.transport.appearance?.(signal));
  saveAppearance = (choice: AppearancePreference) =>
    this.query(() => this.transport.saveAppearance?.(choice));
  exportVideoProject = (
    projectId: string,
    shape: VideoProjectExport['shape'],
  ) => this.query(() => this.transport.exportVideoProject?.(projectId, shape));
  /** Every approval waiting for the person, wherever it was raised (B255). */
  pendingApprovals = (signal?: AbortSignal) =>
    this.query(() => this.transport.pendingApprovals?.(signal));
  /** Posts approved for a time slot, waiting for it (G3). */
  scheduledPosts = (signal?: AbortSignal) =>
    this.query(() => this.transport.scheduledPosts?.(signal));
  cancelScheduledPost = (id: string) =>
    this.query(() => this.transport.cancelScheduledPost?.(id));
  /** The person's edit of a post waiting for its time: its text and which files go; it keeps its time. */
  editScheduledPost = (id: string, edit: XPostEdit) =>
    this.query(() => this.transport.editScheduledPost?.(id, edit));
  /** Try again on a scheduled post that didn't go out: it goes now (without its media, when asked). */
  retryScheduledPost = (id: string, withoutMedia = false) =>
    this.query(() => this.transport.retryScheduledPost?.(id, withoutMedia));
  monitorLogs = (limit = 200, signal?: AbortSignal) =>
    this.query(() => this.transport.monitorLogs?.(limit, signal));
  systemDiagnosis = (signal?: AbortSignal) =>
    this.query(() => this.transport.systemDiagnosis?.(signal));
  /** The last result of every Monitor check, kept by the server (B252). */
  systemHealth = (signal?: AbortSignal) =>
    this.query(() => this.transport.systemHealth?.(signal));
  setHourlyConnectionChecks = (enabled: boolean) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.setHourlyConnectionChecks)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.setHourlyConnectionChecks(enabled, signal);
    });
  /** Install stats (N6): Settings › System › Privacy, the only place they show. */
  /** Copy diagnostics (P2-10): shown first, then only ever copied. */
  diagnosticsCopy = (signal?: AbortSignal) =>
    this.query(() => this.transport.diagnosticsCopy?.(signal));
  installCount = (signal?: AbortSignal) =>
    this.query(() => this.transport.installCount?.(signal));
  chooseInstallCount = (enabled: boolean) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.chooseInstallCount)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.chooseInstallCount(enabled, signal);
    });
  deleteCountedData = () =>
    this.authenticatedResult((signal) => {
      if (!this.transport.deleteCountedData)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.deleteCountedData(signal);
    });
  updates = (signal?: AbortSignal) =>
    this.query(() => this.transport.updates?.(signal));
  updateCommand = (command: UpdateCommand, signal?: AbortSignal) =>
    this.query(() => this.transport.updateCommand?.(command, signal));
  migrationSources = (signal?: AbortSignal) =>
    this.query(() => this.transport.migrationSources?.(signal));
  scanMigration = (request: MigrationScanRequest, signal?: AbortSignal) =>
    this.query(() => this.transport.scanMigration?.(request, signal));
  reviewMigration = (
    request: MigrationApplyReviewRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.reviewMigration?.(request, signal));
  applyMigration = (command: MigrationApplyCommand, signal?: AbortSignal) =>
    this.query(() => this.transport.applyMigration?.(command, signal));
  migrationReceipt = (commandId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.migrationReceipt?.(commandId, signal));
  restoreMigrationKey = (
    commandId: string,
    itemId: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.restoreMigrationKey?.(
        commandId,
        { item_id: itemId },
        signal,
      ),
    );
  /** Put an old key back from the backup an import kept, or delete that backup. */
  changeKeptKey = (keptAs: string, operation: 'restore' | 'delete') =>
    this.query(() =>
      this.transport.changeKeptKey?.({ kept_as: keptAs, operation }),
    );
  githubAccess = (signal?: AbortSignal) =>
    this.query(() => this.transport.githubAccess?.(signal));
  githubAccessCommand = (command: GitHubAccessCommand, signal?: AbortSignal) =>
    this.query(() => this.transport.githubAccessCommand?.(command, signal));
  githubAccessReceipt = (commandId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.githubAccessReceipt?.(commandId, signal));
  accountAuth = (
    account: 'google' | 'x' | 'microsoft' | 'github',
    signal?: AbortSignal,
  ) => this.query(() => this.transport.accountAuth?.(account, signal));
  accountAuthCommand = (
    account: 'google' | 'x' | 'microsoft' | 'github',
    command: AccountAuthCommand,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.accountAuthCommand?.(account, command, signal),
    );
  accountAuthReceipt = (
    account: 'google' | 'x' | 'microsoft' | 'github',
    commandId: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.accountAuthReceipt?.(account, commandId, signal),
    );
  cancelAccountAuth = (
    account: 'google' | 'x' | 'microsoft' | 'github',
    commandId: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.cancelAccountAuth?.(account, commandId, signal),
    );
  finishAccountAuthSignIn = (
    account: 'google' | 'x' | 'microsoft' | 'github',
    commandId: string,
    address: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.finishAccountAuthSignIn?.(
        account,
        commandId,
        address,
        signal,
      ),
    );
  onboarding = (signal?: AbortSignal) =>
    this.query(() => this.transport.onboarding?.(signal));
  onboardingCommand = (command: OnboardingCommand, signal?: AbortSignal) =>
    this.query(() => this.transport.onboardingCommand?.(command, signal));
  /** Ollama on this computer: running with models, installed, or not installed. */
  localRuntime = (signal?: AbortSignal) =>
    this.query(() => this.transport.localRuntime?.(signal));
  /** Local model servers answering on their usual loopback ports, asked once when called. */
  localServers = (signal?: AbortSignal) =>
    this.query(() => this.transport.localServers?.(signal));
  /** Use on a found local server: connect it and list its models as refs; the chosen model is then checked. */
  connectLocalServer = (
    kind: 'ollama' | 'lmstudio' | 'vllm' | 'llama_cpp',
    port: number,
    model?: string,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.connectLocalServer)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.connectLocalServer({ kind, port, model }, signal);
    });
  /** Run on this computer (E1): this computer, the pinned models and what is installed. */
  localModelRuntime = (signal?: AbortSignal) =>
    this.query(() => this.transport.localModelRuntime?.(signal));
  /** The person pressed Download; `downloadBytes` is the size the button showed. */
  installLocalModel = (modelId: string, downloadBytes: number) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.installLocalModel)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.installLocalModel(
        { model_id: modelId, download_bytes: downloadBytes },
        signal,
      );
    });
  /** Stop a download (it resumes later) and the model server. */
  stopLocalModelRuntime = () =>
    this.authenticatedResult((signal) => {
      if (!this.transport.stopLocalModelRuntime)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.stopLocalModelRuntime(signal);
    });
  /** Remove one model, or (no id) the runtime and every model. */
  removeLocalModelRuntime = (modelId?: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.removeLocalModelRuntime)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.removeLocalModelRuntime(
        modelId ? { model_id: modelId } : {},
        signal,
      );
    });
  /** Read this computer's graphics card and memory again. */
  repairLocalModelRuntime = () =>
    this.authenticatedResult((signal) => {
      if (!this.transport.repairLocalModelRuntime)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.repairLocalModelRuntime(signal);
    });
  /** How much Knowledge holds and whether its search needs the person, in one read. */
  knowledgeAtAGlance = (signal?: AbortSignal) =>
    this.query(() => this.transport.knowledgeAtAGlance?.(signal));
  /** Whether memories and documents can be searched by meaning: one state, its cause first. */
  searchHealth = (signal?: AbortSignal) =>
    this.query(() => this.transport.searchHealth?.(signal));
  /** The downloads Settings' Install buttons start: how big each is, and how far. */
  settingsDownloads = (signal?: AbortSignal) =>
    this.query(() => this.transport.settingsDownloads?.(signal));
  /** Row-Bot Voice's streaming speech models: the pick for this computer and what is installed. */
  speechModels = (signal?: AbortSignal) =>
    this.query(() => this.transport.speechModels?.(signal));
  /** The person pressed Download; `downloadBytes` is the size the button showed. */
  installSpeechModel = (modelId: string, downloadBytes: number) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.installSpeechModel)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.installSpeechModel(
        { model_id: modelId, download_bytes: downloadBytes },
        signal,
      );
    });
  /** Stop a speech-model download (it resumes on the next Download). */
  stopSpeechModelDownload = () =>
    this.authenticatedResult((signal) => {
      if (!this.transport.stopSpeechModelDownload)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.stopSpeechModelDownload(signal);
    });
  /** Delete a downloaded speech model (Talk goes back to Whisper if it used it). */
  removeSpeechModel = (modelId: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.removeSpeechModel)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.removeSpeechModel({ model_id: modelId }, signal);
    });
  /** One short message to the model just chosen; the result is in words. */
  testChosenModel = () =>
    this.authenticatedResult((signal) => {
      if (!this.transport.testChosenModel)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.testChosenModel(signal);
    });
  /** Asks the provider whether a key works; nothing is saved. */
  checkProviderKey = (providerId: string, value: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.checkProviderKey)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.checkProviderKey(
        { provider_id: providerId, value },
        signal,
      );
    });
  /**
   * Re-read the model list (and capabilities) on this session: a first model,
   * a new default or a connected provider changes what the pickers offer.
   */
  refreshChoices = async (signal?: AbortSignal): Promise<void> => {
    const current = this.state.handshake;
    if (this.disposed || !current) return;
    const view = validateWire<import('./types').HandshakeView>(
      'HandshakeView',
      await this.transport.connect(signal ?? this.lifetime.signal),
    );
    const latest = this.state.handshake;
    if (
      !latest ||
      view.client_session_id !== latest.client_session_id ||
      view.instance_id !== latest.instance_id
    )
      return;
    this.update({
      handshake: {
        ...latest,
        models: view.models,
        capabilities: view.capabilities,
        catalog_stale: view.catalog_stale,
      },
    });
  };
  reviewDreamRun = (
    body: import('./types').DreamRunRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.reviewDreamRun?.(body, signal));
  dreamRunReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() => this.transport.dreamRunReceipt?.(command, signal));
  executeDreamRun = async (
    command: import('./types').DreamRunCommand,
    signal?: AbortSignal,
  ) => {
    const result = await this.query(() =>
      this.transport.executeDreamRun?.(command, signal),
    );
    if (result.command_id !== command.command_id)
      throw clientError({ code: 'operation_uncertain' });
    return result;
  };
  reviewKnowledgeMaintenance = (
    body: import('./types').KnowledgeMaintenanceRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() => this.transport.reviewKnowledgeMaintenance?.(body, signal));
  knowledgeMaintenanceReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.knowledgeMaintenanceReceipt?.(command, signal),
    );
  executeKnowledgeMaintenance = async (
    original: Omit<
      import('./types').KnowledgeMaintenanceCommand,
      'client_session_id'
    >,
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = validateWire<import('./types').KnowledgeMaintenanceCommand>(
      'KnowledgeMaintenanceCommand',
      { ...original, client_session_id: handshake.client_session_id },
    );
    return this.authenticatedResult((signal) => {
      if (!this.transport.executeKnowledgeMaintenance)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeKnowledgeMaintenance(command, signal);
    });
  };
  undoKnowledgeForget = (command: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.undoKnowledgeForget)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.undoKnowledgeForget(command, signal);
    });
  knowledgeForgetCopies = (source: import('./types').KnowledgeForgetSource) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.knowledgeForgetCopies)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.knowledgeForgetCopies(source, signal);
    });
  knowledgeForgetCopy = (command: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.knowledgeForgetCopy)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.knowledgeForgetCopy(command, signal);
    });
  deleteKnowledgeForgetCopy = (command: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.deleteKnowledgeForgetCopy)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.deleteKnowledgeForgetCopy(command, signal);
    });
  knowledgeRelations = (
    entity: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.knowledgeRelations?.(entity, cursor, signal),
    );
  reviewKnowledgeRelation = (
    action: import('./types').KnowledgeRelationReviewRequest['action'],
    payload: Record<string, unknown>,
    signal?: AbortSignal,
  ) => {
    const input = validateWire<
      import('./types').KnowledgeRelationReviewRequest
    >('KnowledgeRelationReviewRequest', { action, payload });
    return this.query(() =>
      this.transport.reviewKnowledgeRelation?.(input, signal),
    );
  };
  knowledgeRelationReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.knowledgeRelationReceipt?.(command, signal),
    );
  executeKnowledgeRelation = async (original: {
    command_id: string;
    type: import('./types').KnowledgeRelationReviewRequest['action'];
    payload: Record<string, unknown>;
  }) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeKnowledgeRelation)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeKnowledgeRelation(command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  reviewKnowledge = (
    action: import('./types').KnowledgeReviewRequest['action'],
    payload: Record<string, unknown>,
    signal?: AbortSignal,
  ) => {
    const input = validateWire<import('./types').KnowledgeReviewRequest>(
      'KnowledgeReviewRequest',
      { action, payload },
    );
    return this.query(() => this.transport.reviewKnowledge?.(input, signal));
  };
  knowledgeReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() => this.transport.knowledgeReceipt?.(command, signal));
  executeKnowledge = async (original: {
    command_id: string;
    type: import('./types').KnowledgeReviewRequest['action'];
    payload: Record<string, unknown>;
  }) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeKnowledge)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeKnowledge(command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  wikiStatus = (folderGrant?: string, signal?: AbortSignal) =>
    this.query(() => this.transport.wikiStatus?.(folderGrant, signal));
  wikiCopies = (signal?: AbortSignal) =>
    this.query(() => this.transport.wikiCopies?.(signal));
  openWikiFolder = (signal?: AbortSignal) =>
    this.query(() => this.transport.openWikiFolder?.(signal));
  deleteWikiKeptNote = (note: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.deleteWikiKeptNote)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.deleteWikiKeptNote(note, signal);
    });
  wikiArticles = (folderGrant: string, cursor?: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.wikiArticles?.(folderGrant, cursor, signal),
    );
  wikiArticle = (folderGrant: string, article: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.wikiArticle?.(folderGrant, article, signal),
    );
  reviewWiki = (
    action: import('./types').WikiReviewRequest['action'],
    folderGrant: string,
    payload: Record<string, unknown>,
    signal?: AbortSignal,
  ) => {
    const input = validateWire<import('./types').WikiReviewRequest>(
      'WikiReviewRequest',
      { action, folder_grant: folderGrant, payload },
    );
    return this.query(() => this.transport.reviewWiki?.(input, signal));
  };
  wikiReceipt = (folderGrant: string, command: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.wikiReceipt?.(folderGrant, command, signal),
    );
  executeWiki = async (original: {
    command_id: string;
    type: import('./types').WikiReviewRequest['action'];
    payload: Record<string, unknown>;
  }) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeWiki)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeWiki(command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  channels = (query: string, signal?: AbortSignal) =>
    this.query(() => this.transport.channels?.(query, signal));
  reviewChannel = (
    body: import('./types').ChannelActionRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.reviewChannel?.(body, signal));
  channelReceipt = (channel: string, command: string, signal?: AbortSignal) =>
    this.query(() => this.transport.channelReceipt?.(channel, command, signal));
  /** WhatsApp's link code (B139), shown on any signed-in device to scan. */
  channelLink = (channel: string, signal?: AbortSignal) =>
    this.query(() => this.transport.channelLink?.(channel, signal));
  executeChannel = async (original: {
    command_id: string;
    type: string;
    payload: Record<string, unknown>;
  }) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeChannel)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeChannel(command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  plugins = (
    query: string,
    source: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() => this.transport.plugins?.(query, source, cursor, signal));
  plugin = (plugin: string, signal?: AbortSignal) =>
    this.query(() => this.transport.plugin?.(plugin, signal));
  reviewPlugin = (
    plugin: string,
    action: import('./types').PluginReviewRequest['action'],
    payload: Record<string, unknown>,
    signal?: AbortSignal,
  ) => {
    const body = validateWire<import('./types').PluginReviewRequest>(
      'PluginReviewRequest',
      { action, payload },
    );
    return this.query(() =>
      this.transport.reviewPlugin?.(plugin, body, signal),
    );
  };
  executePlugin = async (
    plugin: string,
    original: {
      command_id: string;
      type: string;
      payload: Record<string, unknown>;
    },
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executePlugin)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executePlugin(plugin, command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  skills = (
    query: string,
    source?: string,
    cursor?: string,
    filter?: string,
    sort?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.skills?.(query, source, cursor, filter, sort, signal),
    );
  skill = (skill: string, signal?: AbortSignal) =>
    this.query(() => this.transport.skill?.(skill, signal));
  skillProposals = (signal?: AbortSignal) =>
    this.query(() => this.transport.skillProposals?.(signal));
  reviewSkill = (
    action: import('./types').SkillReviewRequest['action'],
    payload: Record<string, unknown>,
    signal?: AbortSignal,
  ) => {
    const body = validateWire<import('./types').SkillReviewRequest>(
      'SkillReviewRequest',
      { action, payload },
    );
    return this.query(() => this.transport.reviewSkill?.(body, signal));
  };
  skillReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() => this.transport.skillReceipt?.(command, signal));
  executeSkill = async (original: {
    command_id: string;
    type: string;
    payload: Record<string, unknown>;
  }) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeSkill)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeSkill(command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  conversationActions = (conversation: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.conversationActions?.(conversation, signal),
    );
  reviewConversationAction = (
    conversation: string,
    action:
      | 'conversation.rename'
      | 'conversation.pin'
      | 'conversation.archive'
      | 'conversation.export',
    revision: string,
    fields: Record<string, unknown>,
    signal?: AbortSignal,
  ) => {
    const body = validateWire<
      import('./types').ConversationActionReviewRequest
    >('ConversationActionReviewRequest', {
      type: action,
      expected_revision: revision,
      payload: fields,
    });
    return this.query(() =>
      this.transport.reviewConversationAction?.(conversation, body, signal),
    );
  };
  conversationActionReceipt = (
    conversation: string,
    command: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.conversationActionReceipt?.(conversation, command, signal),
    );
  executeConversationAction = async (
    conversation: string,
    original: {
      command_id: string;
      type:
        | 'conversation.rename'
        | 'conversation.pin'
        | 'conversation.archive'
        | 'conversation.export';
      expected_revision: string;
      payload: Record<string, unknown> & {
        checkpoint_revision: string;
        action_digest: string;
      };
    },
    review: {
      conversation_id: string;
      action: string;
      revision: string;
      checkpoint_revision: string;
      action_digest: string;
      review_id?: string;
    },
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    if (
      !review.review_id ||
      review.conversation_id !== conversation ||
      review.action !== original.type ||
      review.revision !== original.expected_revision ||
      review.checkpoint_revision !== original.payload.checkpoint_revision ||
      review.action_digest !== original.payload.action_digest
    )
      throw clientError({ code: 'conversation_review_changed' });
    const command = validateWire<import('./types').ConversationActionCommand>(
      'ConversationActionCommand',
      {
        ...original,
        client_session_id: handshake.client_session_id,
        payload: { ...original.payload, review_id: review.review_id },
      },
    );
    const act = () =>
      this.authenticatedResult((signal) => {
        if (!this.transport.executeConversationAction)
          throw clientError({ code: 'unsupported_command' });
        return this.transport.executeConversationAction(
          conversation,
          command,
          signal,
        );
      });
    // An export changes nothing in the chat.
    const result = await (original.type === 'conversation.export'
      ? act()
      : this.changingOpenChat([conversation], act));
    if (
      result.command_id !== original.command_id ||
      result.action !== original.type
    )
      throw clientError({ code: 'protocol_incompatible' });
    return {
      ...result,
      code: result.code ?? undefined,
      conversation: result.conversation ?? undefined,
      export: result.export ?? undefined,
    };
  };
  /** What the Browser pane shows (never starts the browser). */
  browserPane = (conversation: string, signal?: AbortSignal) =>
    this.query(() => this.transport.browserPane?.(conversation, signal));
  /**
   * The pane's state and live picture while it watches (N12-A): yields each
   * state and the latest frame; ends when the signal aborts or the stream
   * closes. The caller reconnects (a hidden pane doesn't watch at all).
   */
  browserLive = (
    conversation: string,
    view: 'pane' | 'thumb',
    size: import('./types').BrowserLiveSize,
    signal: AbortSignal,
  ) => {
    if (!this.state.handshake || !this.online || this.disposed)
      throw clientError({ code: 'authentication_required' });
    const stream = this.transport.browserLive?.(
      conversation,
      view,
      size,
      signal,
    );
    if (!stream) throw clientError({ code: 'capability_unavailable' });
    return stream;
  };
  /** The person's mouse, wheel and keys in the pane, in the page's CSS pixels. */
  browserInput = (
    conversation: string,
    events: import('./types').BrowserInputEvent[],
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.browserInput?.(conversation, { events }, signal),
    );
  /** The pane's controls: address bar, Back, Forward, Reload, tabs, control and Restart. */
  browserAction = (
    conversation: string,
    action: import('./types').BrowserPaneAction,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.browserAction?.(conversation, action, signal),
    );
  /** Show Row-Bot how (C3): the demo in this chat's pane, its controls and its narration. */
  browserDemo = (conversation: string, signal?: AbortSignal) =>
    this.query(() => this.transport.browserDemo?.(conversation, signal));
  startBrowserDemo = (conversation: string) =>
    this.query(() => this.transport.startBrowserDemo?.(conversation));
  controlBrowserDemo = (
    conversation: string,
    demo: string,
    action: 'stop' | 'undo' | 'discard',
  ) =>
    this.query(() =>
      this.transport.controlBrowserDemo?.(conversation, demo, action),
    );
  setBrowserDemoAlways = (
    conversation: string,
    demo: string,
    step: number,
    always: boolean,
  ) =>
    this.query(() =>
      this.transport.setBrowserDemoAlways?.(conversation, demo, step, always),
    );
  sendBrowserDemoNarration = (
    conversation: string,
    demo: string,
    offset: number,
    audio: Blob,
  ) =>
    this.query(() =>
      this.transport.sendBrowserDemoNarration?.(
        conversation,
        demo,
        offset,
        audio,
      ),
    );
  /** Draft a skill from the steps the person showed. */
  draftDemoSkill = (
    conversation: string,
    demo: string,
    purpose: string,
    cancel?: AbortSignal,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.draftDemoSkill)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.draftDemoSkill(
        conversation,
        demo,
        { purpose },
        signal,
      );
    }, cancel);
  /** Try it: a new chat with the skill pinned and its request in the composer, unsent. */
  trySkill = (name: string) =>
    this.query(() => this.transport.trySkill?.(name));
  browserSites = (signal?: AbortSignal) =>
    this.query(() => this.transport.browserSites?.(signal));
  clearBrowserSites = (site: string | null, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.clearBrowserSites?.(site ? { site } : {}, signal),
    );
  /** The conversation's computer use step: this computer's own screen, so the desktop app here only. */
  computerUse = (conversation: string, signal?: AbortSignal) =>
    this.query(() => this.transport.computerUse?.(conversation, signal));
  computerUsePreview = (
    conversation: string,
    revision: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.computerUsePreview?.(conversation, revision, signal),
    );
  /**
   * Buddy's stage (WP1): the scene, then each presence event in order, while
   * the stage or pill page shows them. The caller reconnects when it ends.
   */
  presenceLive = (surface: 'stage' | 'pill', signal: AbortSignal) => {
    if (!this.state.handshake || !this.online || this.disposed)
      throw clientError({ code: 'authentication_required' });
    const stream = this.transport.presenceLive?.(surface, signal);
    if (!stream) throw clientError({ code: 'capability_unavailable' });
    return stream;
  };
  /** Stop. Sending the same command id again only reads what the first one did. */
  computerUseCommand = async (
    conversation: string,
    type: import('./types').ComputerUseCommand['type'],
    commandId: string = crypto.randomUUID(),
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = validateWire<import('./types').ComputerUseCommand>(
      'ComputerUseCommand',
      {
        command_id: commandId,
        client_session_id: handshake.client_session_id,
        type,
      },
    );
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.sendComputerUse)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.sendComputerUse(conversation, command, signal);
    });
    if (
      result.command_id !== commandId ||
      result.action !== type ||
      result.conversation_id !== conversation
    )
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  goals = (
    conversation: string,
    query: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.goals?.(conversation, query, cursor, signal),
    );
  goal = (conversation: string, goal: string, signal?: AbortSignal) =>
    this.query(() => this.transport.goal?.(conversation, goal, signal));
  reviewGoal = (
    conversation: string,
    body: import('./types').GoalCommandPayload,
    signal?: AbortSignal,
  ) =>
    this.query(() => this.transport.reviewGoal?.(conversation, body, signal));
  goalReceipt = (conversation: string, command: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.goalReceipt?.(conversation, command, signal),
    );
  executeGoal = async (
    conversation: string,
    original: {
      command_id: string;
      type: 'goal.control';
      payload: Record<string, unknown>;
    },
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeGoal)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeGoal(conversation, command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  profiles = (
    query: string,
    scope?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() => this.transport.profiles?.(query, scope, cursor, signal));
  profile = (profile: string, signal?: AbortSignal) =>
    this.query(() => this.transport.profile?.(profile, signal));
  profileInstructions = (profile: string, signal?: AbortSignal) =>
    this.query(() => this.transport.profileInstructions?.(profile, signal));
  reviewProfile = (
    body: import('./types').ProfileCommandPayload,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.reviewProfile?.(body, signal));
  profileReceipt = (profile: string, command: string, signal?: AbortSignal) =>
    this.query(() => this.transport.profileReceipt?.(profile, command, signal));
  executeProfile = async (original: {
    command_id: string;
    type: 'profile.mutate';
    payload: Record<string, unknown>;
  }) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeProfile)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeProfile(command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  reviewDocumentUpload = (
    files: import('./types').DocumentUploadReviewRequest['files'],
  ) => {
    const input = validateWire<import('./types').DocumentUploadReviewRequest>(
      'DocumentUploadReviewRequest',
      { files },
    );
    return this.query(() => this.transport.reviewDocumentUpload?.(input.files));
  };
  private documentUploadResult(
    value: import('./types').DocumentUploadReceipt,
    command: string,
  ) {
    if (value.command_id !== command)
      throw clientError({ code: 'protocol_incompatible' });
    return {
      ...value,
      code: value.code ?? undefined,
      batch_id: value.batch_id ?? undefined,
      processing: value.processing ?? undefined,
      files: value.files ?? undefined,
    };
  }
  documentUploadReceipt = async (command: string) =>
    this.documentUploadResult(
      await this.query(() => this.transport.documentUploadReceipt?.(command)),
      command,
    );
  uploadDocuments = async (
    original: {
      command_id: string;
      type: 'document.upload';
      payload: {
        files: import('./types').DocumentUploadReviewRequest['files'];
        review_id: string;
      };
    },
    files: readonly File[],
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.uploadDocuments)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.uploadDocuments(command, files, signal);
    });
    return this.documentUploadResult(result, original.command_id);
  };
  reviewDocumentProcessing = async (
    conversation: string,
    batch: string,
    revision: string,
    depth: 'read' | 'search' = 'read',
  ) => {
    const input = validateWire<
      import('./types').DocumentProcessingReviewRequest
    >('DocumentProcessingReviewRequest', { batch_id: batch, revision, depth });
    const result = await this.query(() =>
      this.transport.reviewDocumentProcessing?.(conversation, input),
    );
    if (result.conversation_id !== conversation || result.batch_id !== batch)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  private documentProcessingResult(
    value: import('./types').DocumentProcessingReceipt,
    command: string,
  ) {
    if (value.command_id !== command)
      throw clientError({ code: 'protocol_incompatible' });
    return {
      ...value,
      code: value.code ?? undefined,
      batch_id: value.batch_id ?? undefined,
      processing: value.processing ?? undefined,
    };
  }
  documentProcessingReceipt = async (conversation: string, command: string) =>
    this.documentProcessingResult(
      await this.query(() =>
        this.transport.documentProcessingReceipt?.(conversation, command),
      ),
      command,
    );
  executeDocumentProcessing = async (
    conversation: string,
    original: {
      command_id: string;
      type: 'document.batch.process';
      payload: {
        conversation_id: string;
        batch_id: string;
        revision: string;
        depth?: 'read' | 'search';
        review_id: string;
      };
    },
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (
      !isCommand(command) ||
      original.payload.conversation_id !== conversation
    )
      throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeDocumentProcessing)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeDocumentProcessing(
        conversation,
        command,
        signal,
      );
    });
    return this.documentProcessingResult(result, original.command_id);
  };
  /** What keeping a chat's file in Knowledge would do (H2): changes nothing. */
  reviewDocumentKeep = async (
    conversation: string,
    reference: string,
    signal?: AbortSignal,
  ) => {
    const input = validateWire<import('./types').DocumentKeepReviewRequest>(
      'DocumentKeepReviewRequest',
      { attachment_ref: reference },
    );
    const result = await this.query(() =>
      this.transport.reviewDocumentKeep?.(conversation, input, signal),
    );
    if (
      result.conversation_id !== conversation ||
      result.attachment_ref !== reference
    )
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  documentKeepReceipt = async (conversation: string, command: string) => {
    const result = await this.query(() =>
      this.transport.documentKeepReceipt?.(conversation, command),
    );
    if (result.command_id !== command)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  executeDocumentKeep = async (original: {
    command_id: string;
    type: 'document.keep';
    payload: import('./types').DocumentKeepPayload;
  }) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeDocumentKeep)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeDocumentKeep(
        original.payload.conversation_id,
        command,
        signal,
      );
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  documentQueue = (
    options: { kind: 'batches' | 'jobs'; batch_id?: string; cursor?: string },
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.documentQueue?.(
        options.kind,
        options.batch_id,
        options.cursor,
        signal,
      ),
    );
  reviewDocumentControl = (
    action: import('./types').DocumentControlReviewRequest['action'],
    payload: Record<string, unknown>,
  ) => {
    const input = validateWire<import('./types').DocumentControlReviewRequest>(
      'DocumentControlReviewRequest',
      { action, payload },
    );
    return this.query(() => this.transport.reviewDocumentControl?.(input));
  };
  private documentControlResult(
    value: import('./types').DocumentControlReceipt,
    command: string,
  ) {
    if (value.command_id !== command)
      throw clientError({ code: 'protocol_incompatible' });
    return {
      ...value,
      code: value.code ?? undefined,
      outcome: value.outcome ?? undefined,
      batch_ids: value.batch_ids ?? undefined,
      count: value.count ?? undefined,
      retained_work: value.retained_work ?? undefined,
    };
  }
  documentControlReceipt = async (command: string) =>
    this.documentControlResult(
      await this.query(() => this.transport.documentControlReceipt?.(command)),
      command,
    );
  executeDocumentControl = async (original: {
    command_id: string;
    type: import('./types').DocumentControlReviewRequest['action'];
    payload: Record<string, unknown>;
  }) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeDocumentControl)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeDocumentControl(command, signal);
    });
    return this.documentControlResult(result, original.command_id);
  };
  runtimeInstallation = async (runtime: string, signal?: AbortSignal) => {
    const result = await this.query(() =>
      this.transport.runtimeInstallation?.(runtime, signal),
    );
    if (result.runtime_id !== runtime)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  reviewRuntimeInstallation = (body: unknown, signal?: AbortSignal) => {
    const input = validateWire<
      import('./types').RuntimeInstallationReviewRequest
    >('RuntimeInstallationReviewRequest', body);
    return this.query(() =>
      this.transport.reviewRuntimeInstallation?.(input, signal),
    );
  };
  runtimeInstallationReceipt = async (
    runtime: string,
    command: string,
    signal?: AbortSignal,
  ) => {
    const result = await this.query(() =>
      this.transport.runtimeInstallationReceipt?.(runtime, command, signal),
    );
    if (
      result.command_id !== command ||
      result.installation.runtime_id !== runtime
    )
      throw clientError({ code: 'protocol_incompatible' });
    return { ...result, code: result.code ?? undefined };
  };
  executeRuntimeInstallation = async (
    original: {
      command_id: string;
      type: string;
      payload: Record<string, unknown>;
    },
    review: { nonce?: string } | null,
    signal?: AbortSignal,
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
      payload: {
        ...original.payload,
        ...(review ? { nonce: review.nonce } : {}),
      },
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((owned) => {
      if (!this.transport.executeRuntimeInstallation)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeRuntimeInstallation(
        command,
        signal ? AbortSignal.any([signal, owned]) : owned,
      );
    });
    if (
      result.command_id !== original.command_id ||
      result.installation.runtime_id !== original.payload.runtime_id
    )
      throw clientError({ code: 'protocol_incompatible' });
    return { ...result, code: result.code ?? undefined };
  };
  subscriptionAccounts = (signal?: AbortSignal) =>
    this.query(() => this.transport.subscriptionAccounts?.(signal));
  reviewDocumentRemoval = async (document: string | null) => {
    const result = await this.query(() =>
      this.transport.reviewDocumentRemoval?.(document),
    );
    return {
      ...result,
      source_command_id: result.source_command_id ?? undefined,
      removal_id: result.removal_id ?? undefined,
    };
  };
  reviewDocumentRemovalRetry = async (command: string) => {
    const result = await this.query(() =>
      this.transport.reviewDocumentRemovalRetry?.(command),
    );
    return {
      ...result,
      source_command_id: result.source_command_id ?? undefined,
      removal_id: result.removal_id ?? undefined,
    };
  };
  documentRemovalReceipt = async (command: string) => {
    const result = await this.query(() =>
      this.transport.documentRemovalReceipt?.(command),
    );
    return {
      ...result,
      code: result.code ?? undefined,
      removal: result.removal ?? undefined,
    };
  };
  executeDocumentRemoval = async (original: {
    command_id: string;
    type: 'document.remove' | 'document.removal.retry';
    payload: Record<string, unknown>;
  }) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'session_expired' });
    const command = structuredClone({
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    });
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeDocumentRemoval)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.executeDocumentRemoval(command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return {
      ...result,
      code: result.code ?? undefined,
      removal: result.removal ?? undefined,
    };
  };
  buddy = (conversation: string, signal?: AbortSignal) =>
    this.query(() => this.transport.buddy?.(conversation, signal));
  globalBuddy = (signal?: AbortSignal, recent = false) =>
    this.readOrRecent(
      'buddy',
      () => this.query(() => this.transport.globalBuddy?.(signal)),
      recent ? 1000 : 0,
      signal,
    );
  globalBuddyPacks = (cursor?: string, signal?: AbortSignal) =>
    this.query(() => this.transport.globalBuddyPacks?.(cursor, signal));
  globalBuddyPack = (pack: string, signal?: AbortSignal, recent = false) =>
    this.readOrRecent(
      `buddy:${pack}`,
      () => this.query(() => this.transport.globalBuddyPack?.(pack, signal)),
      recent ? 1000 : 0,
      signal,
    );
  globalBuddyMedia = (
    pack: string,
    asset: string,
    revision: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.globalBuddyMedia?.(pack, asset, revision, signal),
    );
  buddyPacks = (conversation: string, cursor?: string, signal?: AbortSignal) =>
    this.query(() => this.transport.buddyPacks?.(conversation, cursor, signal));
  buddyPack = (conversation: string, pack: string, signal?: AbortSignal) =>
    this.query(() => this.transport.buddyPack?.(conversation, pack, signal));
  buddyMedia = (
    conversation: string,
    pack: string,
    asset: string,
    revision: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.buddyMedia?.(conversation, pack, asset, revision, signal),
    );
  reviewBuddy = (
    conversation: string,
    body: import('./types').BuddyHatchRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() => this.transport.reviewBuddy?.(conversation, body, signal));
  buddyReceipt = (
    conversation: string,
    command: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.buddyReceipt?.(conversation, command, signal),
    );
  executeBuddy = async (
    conversation: string,
    original: {
      command_id: string;
      type: string;
      payload: Record<string, unknown>;
    },
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'session_expired' });
    const command = structuredClone({
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    });
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeBuddy)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.executeBuddy(conversation, command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  subscriptionProbes = (signal?: AbortSignal) =>
    this.query(() => this.transport.subscriptionProbes?.(signal));
  reviewSubscriptionProbe = (
    body: import('./types').SubscriptionProbeRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.reviewSubscriptionProbe?.(body, signal));
  subscriptionProbeReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.subscriptionProbeReceipt?.(command, signal),
    );
  subscriptionProbeStatus = async (command: string, signal?: AbortSignal) => {
    const value = await this.query(() =>
      this.transport.subscriptionProbeStatus?.(command, signal),
    );
    if (value.operation && value.operation.command_id !== command)
      throw clientError({ code: 'protocol_incompatible' });
    return value.operation;
  };
  cancelSubscriptionProbe = async (command: string) => {
    const value = await this.authenticatedResult((signal) => {
      if (!this.transport.cancelSubscriptionProbe)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.cancelSubscriptionProbe(command, signal);
    });
    if (value.command_id !== command)
      throw clientError({ code: 'protocol_incompatible' });
    return value;
  };
  applySubscriptionProbe = async (
    review: import('./types').SubscriptionProbeReview,
    commandId: string,
  ) => {
    const captured = validateWire<import('./types').SubscriptionProbeReview>(
      'SubscriptionProbeReview',
      review,
    );
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'session_expired' });
    const command = {
      command_id: commandId,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
      type: 'provider.subscription.probe',
      payload: {
        provider_id: captured.provider_id,
        provider_revision: captured.provider_revision,
        kind: captured.kind,
        model_ref: captured.model_ref,
        nonce: captured.nonce,
      },
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const value = await this.authenticatedResult((signal) => {
      if (!this.transport.applySubscriptionProbe)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.applySubscriptionProbe(command, signal);
    });
    if (
      value.command_id !== commandId ||
      value.result.provider_id !== captured.provider_id ||
      value.result.kind !== captured.kind ||
      value.result.model_ref !== captured.model_ref
    )
      throw clientError({ code: 'protocol_incompatible' });
    return value.result;
  };
  subscriptionOptions = (signal?: AbortSignal) =>
    this.query(() => this.transport.subscriptionOptions?.(signal));
  reviewSubscriptionOptions = (
    body: import('./types').SubscriptionOptionsRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() => this.transport.reviewSubscriptionOptions?.(body, signal));
  subscriptionOptionsReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.subscriptionOptionsReceipt?.(command, signal),
    );
  applySubscriptionOptions = async (
    review: import('./types').SubscriptionOptionsReview,
    commandId: string,
  ) => {
    const captured = validateWire<import('./types').SubscriptionOptionsReview>(
      'SubscriptionOptionsReview',
      review,
    );
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'session_expired' });
    const kinds = {
      client_id_save: 'provider.subscription.client_id.save',
      client_id_reset: 'provider.subscription.client_id.reset',
    } as const;
    const command = {
      command_id: commandId,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
      type: kinds[captured.operation],
      payload: {
        provider_id: captured.provider_id,
        provider_revision: captured.provider_revision,
        value: captured.value,
        nonce: captured.nonce,
      },
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.applySubscriptionOptions)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.applySubscriptionOptions(command, signal);
    });
    if (result.command_id !== commandId)
      throw clientError({ code: 'protocol_incompatible' });
    return result.options;
  };
  startOpenRouterSignIn = () =>
    this.authenticatedResult((signal) => {
      if (!this.transport.startOpenRouterSignIn)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.startOpenRouterSignIn(signal);
    });
  openRouterSignIn = (flow: string, signal?: AbortSignal) =>
    this.query(() => this.transport.openRouterSignIn?.(flow, signal));
  cancelOpenRouterSignIn = (flow: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.cancelOpenRouterSignIn)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.cancelOpenRouterSignIn(flow, signal);
    });
  startTraceEngineSignIn = () =>
    this.authenticatedResult((signal) => {
      if (!this.transport.startTraceEngineSignIn)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.startTraceEngineSignIn(signal);
    });
  traceEngineSignIn = (flow: string, signal?: AbortSignal) =>
    this.query(() => this.transport.traceEngineSignIn?.(flow, signal));
  cancelTraceEngineSignIn = (flow: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.cancelTraceEngineSignIn)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.cancelTraceEngineSignIn(flow, signal);
    });
  cancelSubscriptionStart = (command: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.cancelSubscriptionStart)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.cancelSubscriptionStart(command, signal);
    });
  reviewSubscriptionAction = (body: unknown, signal?: AbortSignal) => {
    const request = validateWire<import('./types').SubscriptionActionRequest>(
      'SubscriptionActionRequest',
      body,
    );
    return this.query(() =>
      this.transport.reviewSubscriptionAction?.(request, signal),
    );
  };
  subscriptionFlow = (
    identity: { flow_id: string; server_epoch: string },
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.subscriptionFlow?.(
        identity.flow_id,
        identity.server_epoch,
        signal,
      ),
    );
  subscriptionReceipt = (
    provider: string,
    command: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.subscriptionReceipt?.(provider, command, signal),
    );
  applySubscriptionAction = async (
    intent: unknown,
    review: import('./types').SubscriptionActionReview,
    commandId: string,
  ) => {
    const request = validateWire<import('./types').SubscriptionActionRequest>(
      'SubscriptionActionRequest',
      intent,
    );
    const handshake = this.state.handshake;
    if (!handshake || !review.nonce)
      throw clientError({ code: 'approval_expired' });
    if (
      request.provider_id !== review.provider_id ||
      request.provider_revision !== review.provider_revision ||
      request.operation !== review.operation ||
      (request.flow_id ?? null) !== review.flow_id ||
      (request.server_epoch ?? null) !== review.server_epoch
    )
      throw clientError({ code: 'approval_expired' });
    const { operation, ...payload } = request;
    const command = {
      command_id: commandId,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
      type: `provider.subscription.${operation}`,
      payload: { ...payload, nonce: review.nonce },
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.subscriptionAction)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.subscriptionAction(command, signal);
    });
    if (result.command_id !== commandId)
      throw clientError({ code: 'protocol_incompatible' });
    return { ...result, flow: result.flow ?? undefined };
  };
  cancelSubscriptionFlow = async (
    identity: import('./types').SubscriptionFlowSnapshot,
    commandId: string,
  ) => {
    const accounts = await this.subscriptionAccounts();
    const intent = {
      provider_id: identity.provider_id,
      provider_revision: accounts.revision,
      operation: 'cancel',
      flow_id: identity.flow_id,
      server_epoch: identity.server_epoch,
    };
    const review = await this.reviewSubscriptionAction(intent);
    return this.applySubscriptionAction(intent, review, commandId);
  };
  reviewDefaultModel = (
    body: import('./types').DefaultModelReviewRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.reviewDefaultModel?.(body, signal));
  defaultModelReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() => this.transport.defaultModelReceipt?.(command, signal));
  executeDefaultModel = async (
    review: import('./types').DefaultModelReviewRequest & { nonce?: string },
    commandId: string,
  ) => {
    const handshake = this.state.handshake;
    if (!handshake || !review.nonce)
      throw clientError({ code: 'approval_expired' });
    const command = {
      command_id: commandId,
      client_session_id: handshake.client_session_id,
      type: 'provider.default_model.save',
      expected_revision: '0',
      payload: {
        settings_revision: review.settings_revision,
        provider_id: review.provider_id,
        model_id: review.model_id,
        nonce: review.nonce,
      },
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) =>
      this.transport.command(null, command, commandId, signal),
    );
    if (
      result.status !== 'completed' ||
      result.command_id !== commandId ||
      !result.selection
    )
      throw clientError({ code: 'operation_uncertain' });
    return result.selection;
  };
  providerSettings = (provider: string, signal?: AbortSignal) =>
    this.query(() => this.transport.providerSettings?.(provider, signal));
  reviewProviderSettings = (
    provider: string,
    body: import('./types').ProviderSettingsReviewRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.reviewProviderSettings?.(provider, body, signal),
    );
  providerSettingsReceipt = (
    provider: string,
    command: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.providerSettingsReceipt?.(provider, command, signal),
    );
  artifactReviewDraft = (
    conversation: string,
    binding: string,
    body: import('./types').ArtifactReviewDraftRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.artifactReviewDraft?.(conversation, binding, body, signal),
    );
  reviewArtifactPreset = (
    conversation: string,
    binding: string,
    body: import('./types').ArtifactPresetReviewRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.reviewArtifactPreset?.(
        conversation,
        binding,
        body,
        signal,
      ),
    );
  stageArtifactUpload = (
    conversation: string,
    file: File,
    commandId: string,
    signal?: AbortSignal,
  ) =>
    this.authenticatedResult((current) => {
      if (!this.transport.stageArtifactUpload)
        return Promise.reject({ code: 'capability_unavailable' });
      return this.transport.stageArtifactUpload(
        conversation,
        file,
        commandId,
        current,
      );
    }, signal);
  executeArtifactDesign = (
    conversation: string,
    commandId: string,
    type:
      | 'artifact.design.control'
      | 'artifact.asset.upload'
      | 'artifact.document.import'
      | 'artifact.notes.generate'
      | 'artifact.preset.mutate',
    payload: Record<string, unknown>,
    expectedRevision: string,
  ) => {
    const command = {
      command_id: commandId,
      client_session_id: this.state.handshake?.client_session_id,
      type,
      expected_revision: expectedRevision,
      payload,
    };
    if (!isCommand(command))
      return Promise.reject(clientError({ code: 'invalid_command' }));
    const saved = this.authenticatedResult(async (signal) => {
      const result = await this.transport.command(
        conversation,
        command,
        commandId,
        signal,
      );
      if (
        result.status === 'completed' &&
        this.state.selectedConversationId === conversation
      )
        await this.refreshWorkspace();
      return result;
    });
    // Not for one a model or an import takes its time over: a message doesn't wait for those.
    if (type === 'artifact.design.control' || type === 'artifact.preset.mutate')
      this.holdSends(conversation, saved);
    return saved;
  };
  providerConfiguration = (query = '', cursor?: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.providerConfiguration?.(query, cursor, signal),
    );
  reviewProviderConfiguration = (
    body: import('./types').ProviderConfigurationReviewRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.reviewProviderConfiguration?.(body, signal),
    );
  providerConfigurationReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.providerConfigurationReceipt?.(command, signal),
    );
  executeProviderConfiguration = async (
    type: import('./types').ProviderConfigurationReviewRequest['operation'],
    configuration_revision: string,
    fields: import('./types').ProviderConfigurationReviewRequest['fields'],
    commandId: string,
    nonce: string,
  ) => {
    const command = {
      command_id: commandId,
      client_session_id: this.state.handshake?.client_session_id,
      type,
      expected_revision: '0',
      payload: { configuration_revision, fields, nonce },
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) =>
      this.transport.command(null, command, commandId, signal),
    );
    if (
      result.command_id !== commandId ||
      result.status !== 'completed' ||
      !result.configuration_revision
    )
      throw clientError({ code: 'operation_uncertain' });
    return { configuration_revision: result.configuration_revision };
  };
  executeProviderCredential = async (
    provider: string,
    revision: string,
    operation: 'save' | 'clear' | 'restore',
    value: string | undefined,
    commandId: string,
    nonce: string,
  ): Promise<import('./types').ProviderSettingsSnapshot> => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      command_id: commandId,
      client_session_id: handshake.client_session_id,
      type: `${provider.startsWith('custom_openai_') ? 'provider.custom_credential' : 'provider.credential'}.${operation}`,
      expected_revision: '0',
      payload: {
        provider_id: provider,
        provider_revision: revision,
        nonce,
        ...(operation === 'save' ? { value } : {}),
      },
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    // The bounded credential session owns the private intent. Do not add
    // write-only secrets to the general conversation command retention map.
    const result = await this.authenticatedResult((signal) =>
      this.transport.command(null, command, commandId, signal),
    );
    if (
      result.status !== 'completed' ||
      result.command_id !== commandId ||
      result.credential?.provider_id !== provider
    )
      throw clientError({ code: 'provider_credential_unconfirmed' });
    // The result carries no name: the editor keeps the one it shows (I1).
    return { ...result.credential, display_name: provider };
  };
  savedEntities = (
    query = '',
    entityType?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.savedEntities?.(query, entityType, cursor, signal),
    );
  knowledgeEntities = (
    query = '',
    entityType?: string,
    status?: string,
    source?: string,
    tier?: string,
    cursor?: string,
    signal?: AbortSignal,
    project = '',
  ) =>
    this.query(() =>
      this.transport.knowledgeEntities?.(
        query,
        entityType,
        status,
        source,
        tier,
        cursor,
        signal,
        project,
      ),
    );
  savedDocuments = (
    query = '',
    status?: string,
    cursor?: string,
    signal?: AbortSignal,
    project = '',
  ) =>
    this.query(() =>
      this.transport.savedDocuments?.(query, status, cursor, signal, project),
    );
  documentPassage = (
    documentId: string,
    at: { page?: number; part?: number },
    signal?: AbortSignal,
  ) =>
    this.query(() => this.transport.documentPassage?.(documentId, at, signal));
  documentDetail = (
    documentId: string,
    sectionsCursor?: string,
    factsCursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.documentDetail?.(
        documentId,
        sectionsCursor,
        factsCursor,
        signal,
      ),
    );
  cachedTools = (
    source?: import('./types').ToolCatalogPage['items'][number]['source'],
    query = '',
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.cachedTools?.(source, query, cursor, signal),
    );
  savedTasks = (
    query = '',
    enabled?: boolean,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.savedTasks?.(query, enabled, cursor, signal),
    );
  taskDeliveryDefaults = (signal?: AbortSignal) =>
    this.query(() => this.transport.taskDeliveryDefaults?.(signal));
  taskEditor = (task: string, signal?: AbortSignal) =>
    this.query(() => this.transport.taskEditor?.(task, signal));
  taskSettings = (task: string, signal?: AbortSignal) =>
    this.query(() => this.transport.taskSettings?.(task, signal));
  workspaceProcesses = (
    conversation: string,
    binding: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.workspaceProcesses?.(conversation, binding, signal),
    );
  workspaceProcessRecovery = (
    conversation: string,
    binding: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.workspaceProcessRecovery?.(
        conversation,
        binding,
        cursor,
        signal,
      ),
    );
  workspaceProcessOutput = (
    conversation: string,
    binding: string,
    process: string,
    cursor: number,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.workspaceProcessOutput?.(
        conversation,
        binding,
        process,
        cursor,
        signal,
      ),
    );
  reviewWorkspaceProcess = (
    conversation: string,
    binding: string,
    body: import('./types').WorkspaceProcessReviewRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.reviewWorkspaceProcess?.(
        conversation,
        binding,
        body,
        signal,
      ),
    );
  reviewTaskSettings = (
    task: string,
    fields: import('./types').TaskSettingsFields,
    signal?: AbortSignal,
  ) =>
    this.query(() => this.transport.reviewTaskSettings?.(task, fields, signal));
  downloadTaskWebhook = (
    task: string,
    revision: string,
    signal?: AbortSignal,
  ) =>
    this.authenticatedResult((current) => {
      if (!this.transport.downloadTaskWebhook)
        throw clientError({ code: 'dependency_unavailable' });
      return this.transport.downloadTaskWebhook(task, revision, current);
    }, signal);
  prepareArtifactShare = (
    conversation: string,
    binding: string,
    options: import('./types').ArtifactShareOptions,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.prepareArtifactShare?.(
        conversation,
        binding,
        options,
        signal,
      ),
    );
  artifactPublication = (
    conversation: string,
    binding: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.artifactPublication?.(conversation, binding, signal),
    );
  artifactShareChannels = (cursor?: string, signal?: AbortSignal) =>
    this.query(() => this.transport.artifactShareChannels?.(cursor, signal));
  workspaceImports = (
    conversation: string,
    binding: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.workspaceImports?.(conversation, binding, cursor, signal),
    );
  developerRepository = (
    conversation: string,
    binding: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.developerRepository?.(conversation, binding, signal),
    );
  customTools = (conversation: string, binding: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.customTools?.(conversation, binding, signal),
    );
  customToolLibrary = (signal?: AbortSignal) =>
    this.query(() => this.transport.customToolLibrary?.(signal));
  customToolLibraryReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.customToolLibraryReceipt?.(command, signal),
    );
  executeCustomToolLibrary = async (
    original: Omit<
      import('./types').CustomToolLibraryCommand,
      'client_session_id'
    >,
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = validateWire<import('./types').CustomToolLibraryCommand>(
      'CustomToolLibraryCommand',
      { ...original, client_session_id: handshake.client_session_id },
    );
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeCustomToolLibrary)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeCustomToolLibrary(command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  dataBackup = (signal?: AbortSignal) =>
    this.query(() => this.transport.dataBackup?.(signal));
  executeDataBackup = async (
    original: Omit<import('./types').DataBackupCommand, 'client_session_id'>,
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = validateWire<import('./types').DataBackupCommand>(
      'DataBackupCommand',
      { ...original, client_session_id: handshake.client_session_id },
    );
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeDataBackup)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeDataBackup(command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  downloadDataBackup = (name: string, signal?: AbortSignal) =>
    this.query(() => this.transport.downloadDataBackup?.(name, signal));
  uploadDataBackup = (
    file: File,
    progress?: (sent: number) => void,
    signal?: AbortSignal,
  ) =>
    this.authenticatedResult((current) => {
      if (!this.transport.uploadDataBackup)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.uploadDataBackup(file, progress, current);
    }, signal);
  cancelDataBackupUpload = (upload: string) =>
    this.query(() => this.transport.cancelDataBackupUpload?.(upload));
  memoryImportSources = (signal?: AbortSignal) =>
    this.query(() => this.transport.memoryImportSources?.(signal));
  beginMemoryImport = (signal?: AbortSignal) =>
    this.query(() => this.transport.beginMemoryImport?.(signal));
  memoryImport = (batch: string, signal?: AbortSignal) =>
    this.query(() => this.transport.memoryImport?.(batch, signal));
  discardMemoryImport = (batch: string) =>
    this.query(() => this.transport.discardMemoryImport?.(batch));
  uploadMemoryImportFile = (
    batch: string,
    file: File,
    progress?: (sent: number) => void,
    signal?: AbortSignal,
  ) =>
    this.authenticatedResult((current) => {
      if (!this.transport.uploadMemoryImportFile)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.uploadMemoryImportFile(
        batch,
        file,
        progress,
        current,
      );
    }, signal);
  removeMemoryImportFile = (batch: string, file: string) =>
    this.query(() => this.transport.removeMemoryImportFile?.(batch, file));
  addMemoryImportText = (batch: string, text: string, signal?: AbortSignal) =>
    this.query(() => this.transport.addMemoryImportText?.(batch, text, signal));
  memoryImportStep = (
    batch: string,
    step: 'scan' | 'conversations' | 'cancel',
    signal?: AbortSignal,
  ) => this.query(() => this.transport.memoryImportStep?.(batch, step, signal));
  memoryImportCandidates = (batch: string, signal?: AbortSignal) =>
    this.query(() => this.transport.memoryImportCandidates?.(batch, signal));
  previewMemoryImport = (
    batch: string,
    items: import('./types').MemoryImportPreviewRequest['items'],
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.previewMemoryImport?.(batch, items, signal),
    );
  memoryImportPreview = (batch: string, signal?: AbortSignal) =>
    this.query(() => this.transport.memoryImportPreview?.(batch, signal));
  applyMemoryImport = (
    batch: string,
    command: Omit<import('./types').MemoryImportApply, 'client_session_id'>,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.applyMemoryImport)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.applyMemoryImport(batch, command, signal);
    });
  undoMemoryImport = (batch: string, command: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.undoMemoryImport)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.undoMemoryImport(batch, command, signal);
    });
  memoryReviewOverview = (importBatch?: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.memoryReviewOverview?.(importBatch, signal),
    );
  beginMemoryReview = (importBatch?: string) =>
    this.query(() => this.transport.beginMemoryReview?.(importBatch));
  memoryReview = (run: string, signal?: AbortSignal) =>
    this.query(() => this.transport.memoryReview?.(run, signal));
  discardMemoryReview = (run: string) =>
    this.query(() => this.transport.discardMemoryReview?.(run));
  cancelMemoryReview = (run: string) =>
    this.query(() => this.transport.cancelMemoryReview?.(run));
  memoryReviewProposals = (run: string, signal?: AbortSignal) =>
    this.query(() => this.transport.memoryReviewProposals?.(run, signal));
  applyMemoryReview = (
    run: string,
    command: Omit<import('./types').MemoryReviewApply, 'client_session_id'>,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.applyMemoryReview)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.applyMemoryReview(run, command, signal);
    });
  undoMemoryReview = (run: string, command: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.undoMemoryReview)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.undoMemoryReview(run, command, signal);
    });
  insights = (signal?: AbortSignal) =>
    this.query(() => this.transport.insights?.(signal));
  insightReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() => this.transport.insightReceipt?.(command, signal));
  executeInsight = async (
    original: Omit<import('./types').InsightCommand, 'client_session_id'>,
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = validateWire<import('./types').InsightCommand>(
      'InsightCommand',
      { ...original, client_session_id: handshake.client_session_id },
    );
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeInsight)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeInsight(command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  /** Learning (preview). */
  learning = (signal?: AbortSignal) =>
    this.query(() => this.transport.learning?.(signal));
  learningTraining = (signal?: AbortSignal) =>
    this.query(() => this.transport.learningTraining?.(signal));
  learningDownload = (signal?: AbortSignal) =>
    this.query(() => this.transport.learningDownload?.(signal));
  learningHardware = (refresh = false, signal?: AbortSignal) =>
    this.query(() => this.transport.learningHardware?.(refresh, signal));
  learningModels = (search: string, signal?: AbortSignal) =>
    this.query(() => this.transport.learningModels?.(search, signal));
  learningConversation = (conversation: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.learningConversation?.(conversation, signal),
    );
  learningLessons = (signal?: AbortSignal) =>
    this.query(() => this.transport.learningLessons?.(signal));
  learningVersion = (version: number, signal?: AbortSignal) =>
    this.query(() => this.transport.learningVersion?.(version, signal));
  learningReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() => this.transport.learningReceipt?.(command, signal));
  executeLearning = async (
    original: Omit<import('./types').LearningCommand, 'client_session_id'>,
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = validateWire<import('./types').LearningCommand>(
      'LearningCommand',
      { ...original, client_session_id: handshake.client_session_id },
    );
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeLearning)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeLearning(command, signal);
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  customToolReceipt = (
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.customToolReceipt?.(
        conversation,
        binding,
        command,
        signal,
      ),
    );
  executeCustomTool = async (
    conversation: string,
    binding: string,
    original: Omit<import('./types').CustomToolCommand, 'client_session_id'>,
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = validateWire<import('./types').CustomToolCommand>(
      'CustomToolCommand',
      { ...original, client_session_id: handshake.client_session_id },
    );
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeCustomTool)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeCustomTool(
        conversation,
        binding,
        command,
        signal,
      );
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  reviewDeveloperRepository = (
    conversation: string,
    binding: string,
    action: import('./types').DeveloperRepositoryReview['action'],
    payload: import('./types').DeveloperRepositoryReviewRequest['payload'],
    signal?: AbortSignal,
  ) => {
    const body = validateWire<
      import('./types').DeveloperRepositoryReviewRequest
    >('DeveloperRepositoryReviewRequest', { action, payload });
    return this.query(() =>
      this.transport.reviewDeveloperRepository?.(
        conversation,
        binding,
        body,
        signal,
      ),
    );
  };
  developerRepositoryReceipt = (
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.developerRepositoryReceipt?.(
        conversation,
        binding,
        command,
        signal,
      ),
    );
  executeDeveloperRepository = async (
    conversation: string,
    binding: string,
    original: {
      command_id: string;
      type: import('./types').DeveloperRepositoryReview['action'];
      payload: Record<string, unknown>;
    },
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const command = {
      ...original,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeDeveloperRepository)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeDeveloperRepository(
        conversation,
        binding,
        command,
        signal,
      );
    });
    if (result.command_id !== original.command_id)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  workspaceImportPatch = (
    conversation: string,
    binding: string,
    pending: string,
    revision: string,
    offset: number,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.workspaceImportPatch?.(
        conversation,
        binding,
        pending,
        revision,
        offset,
        signal,
      ),
    );
  reviewWorkspaceUndo = (
    conversation: string,
    binding: string,
    changeSet: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.reviewWorkspaceUndo?.(
        conversation,
        binding,
        changeSet,
        signal,
      ),
    );
  workspaceUndoReceipt = (
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.workspaceUndoReceipt?.(
        conversation,
        binding,
        command,
        signal,
      ),
    );
  reviewWorkspaceUndoRecovery = (
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.reviewWorkspaceUndoRecovery?.(
        conversation,
        binding,
        command,
        signal,
      ),
    );
  executeWorkspaceUndo = async (
    conversation: string,
    binding: string,
    review: import('./types').WorkspaceUndoReview,
    commandId: string,
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    if (
      review.conversation_id !== conversation ||
      review.binding_id !== binding
    )
      throw clientError({ code: 'resource_binding_revoked' });
    const { nonce, ...reviewed } = review;
    const command = {
      command_id: commandId,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
      type: 'workspace.undo',
      payload: { review: reviewed, nonce },
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeWorkspaceUndo)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeWorkspaceUndo(
        conversation,
        binding,
        command,
        signal,
      );
    });
    if (
      result.command_id !== commandId ||
      result.conversation_id !== conversation ||
      result.resource_id !== review.resource_id ||
      result.change_set_id !== review.change_set_id
    )
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  discardWorkspaceImport = (
    conversation: string,
    binding: string,
    change: import('./types').WorkspaceImportDiscardRequest,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.discardWorkspaceImport)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.discardWorkspaceImport(
        conversation,
        binding,
        change,
        signal,
      );
    });
  reviewWorkspaceImport = (
    conversation: string,
    binding: string,
    pending: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.reviewWorkspaceImport?.(
        conversation,
        binding,
        pending,
        signal,
      ),
    );
  workspaceImportReceipt = (
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.workspaceImportReceipt?.(
        conversation,
        binding,
        command,
        signal,
      ),
    );
  reviewWorkspaceImportRecovery = (
    conversation: string,
    binding: string,
    command: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.reviewWorkspaceImportRecovery?.(
        conversation,
        binding,
        command,
        signal,
      ),
    );
  executeWorkspaceImport = async (
    conversation: string,
    binding: string,
    review: import('./types').WorkspaceImportReview,
    commandId: string,
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    const { nonce, ...reviewed } = review;
    const command = {
      command_id: commandId,
      client_session_id: handshake.client_session_id,
      expected_revision: '0',
      type: 'workspace.import',
      payload: { review: reviewed, nonce },
    };
    if (!isCommand(command)) throw clientError({ code: 'invalid_command' });
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeWorkspaceImport)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeWorkspaceImport(
        conversation,
        binding,
        command,
        signal,
      );
    });
    if (
      result.command_id !== commandId ||
      result.conversation_id !== conversation ||
      result.resource_id !== review.resource_id
    )
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  workspaceEditableFile = (
    conversation: string,
    binding: string,
    path: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.workspaceEditableFile?.(
        conversation,
        binding,
        path,
        signal,
      ),
    );
  taskRunReview = (task: string, signal?: AbortSignal) =>
    this.query(() => this.transport.taskRunReview?.(task, signal));
  taskRuns = (task: string, cursor?: string, signal?: AbortSignal) =>
    this.query(() => this.transport.taskRuns?.(task, cursor, signal));
  taskRun = (task: string, run: string, signal?: AbortSignal) =>
    this.query(() => this.transport.taskRun?.(task, run, signal));
  artifactExport = (
    conversation: string,
    binding: string,
    exportId: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.artifactExport?.(conversation, binding, exportId, signal),
    );
  suggestArtifactBrand = (
    conversation: string,
    binding: string,
    body: import('./types').ArtifactBrandSuggestionRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.suggestArtifactBrand?.(
        conversation,
        binding,
        body,
        signal,
      ),
    );
  cachedModels = (
    providerId?: string,
    query = '',
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.cachedModels?.(providerId, query, cursor, signal),
    );
  modelsSettings = (signal?: AbortSignal) =>
    this.query(() => this.transport.modelsSettings?.(signal));
  updateModelSurface = (body: import('./types').ModelSurfaceMutation) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.updateModelSurface)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.updateModelSurface(body, signal);
    });
  updateModelContext = (body: import('./types').ModelContextMutation) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.updateModelContext)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.updateModelContext(body, signal);
    });
  /** One local model's settings sheet (U1): its window, Thinking and reply length. */
  localModelSettings = (modelRef: string, signal?: AbortSignal) =>
    this.query(() => this.transport.localModelSettings?.(modelRef, signal));
  saveLocalModelSettings = (
    body: import('./types').LocalModelSettingsMutation,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.saveLocalModelSettings)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.saveLocalModelSettings(body, signal);
    });
  /** The person pressed "Reload in LM Studio at N". */
  reloadLocalModelInLmStudio = (
    body: import('./types').LocalModelReloadRequest,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.reloadLocalModelInLmStudio)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.reloadLocalModelInLmStudio(body, signal);
    });
  /** Check one model of a server you added. It runs on; the models topic says when it ended. */
  checkModel = (modelRef: string) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.checkModel)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.checkModel({ model_ref: modelRef }, signal);
    });
  /**
   * Star or unstar a model. The composer's list changes at once and settles on
   * what the server saved; a failed save puts it back.
   */
  updateModelVisibility = async (
    body: import('./types').ModelVisibilityMutation,
  ): Promise<import('./types').ModelVisibilityState> => {
    const before = this.state.handshake?.models;
    const mark = (
      change: (
        models: readonly import('./types').ModelChoice[],
      ) => import('./types').ModelChoice[],
    ) => {
      const current = this.state.handshake;
      if (current && !this.disposed)
        this.update({
          handshake: { ...current, models: change(current.models) },
        });
    };
    mark((models) => markModels(models, applyVisibility(models, body)));
    try {
      const saved = await this.authenticatedResult((signal) => {
        if (!this.transport.updateModelVisibility)
          throw clientError({ code: 'capability_unavailable' });
        return this.transport.updateModelVisibility(body, signal);
      });
      // Only the stars change here: an open picker keeps its rows, so several
      // models can be starred in a row. A provider's first star narrows its list
      // to the starred models; the picker shows that the next time it reads it.
      mark((models) => markModels(models, saved));
      return saved;
    } catch (cause) {
      if (before) mark((models) => restoreVisibility(models, before));
      throw cause;
    }
  };
  agentRuntimeSettings = (signal?: AbortSignal) =>
    this.query(() => this.transport.agentRuntimeSettings?.(signal));
  saveAgentRuntimeSettings = (
    body: import('./types').AgentRuntimeSettingsState,
  ) =>
    this.authenticatedResult((signal) => {
      if (!this.transport.saveAgentRuntimeSettings)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.saveAgentRuntimeSettings(body, signal);
    });
  resetAgentRuntimeSettings = () =>
    this.authenticatedResult((signal) => {
      if (!this.transport.resetAgentRuntimeSettings)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.resetAgentRuntimeSettings(signal);
    });
  modelCatalogSummary = (surface: string, signal?: AbortSignal) =>
    this.query(() => this.transport.modelCatalogSummary?.(surface, signal));
  modelCatalogPage = (
    surface: string,
    providerId?: string,
    query = '',
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.modelCatalogPage?.(
        surface,
        providerId,
        query,
        cursor,
        signal,
      ),
    );
  refreshModelsCatalog = () =>
    this.authenticatedResult((signal) => {
      if (!this.transport.refreshModelsCatalog)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.refreshModelsCatalog(signal);
    });
  refreshModelCameras = () =>
    this.authenticatedResult((signal) => {
      if (!this.transport.refreshModelCameras)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.refreshModelCameras(signal);
    });
  settingsSnapshot = (signal?: AbortSignal) =>
    this.query(() => this.transport.settingsSnapshot?.(signal));
  /** One tracker's newest entries (Settings › Tracker), read-only. */
  trackerEntries = (trackerId: string, signal?: AbortSignal) =>
    this.query(() => this.transport.trackerEntries?.(trackerId, signal));
  reviewSettingsMutation = (
    body: import('./types').SettingsMutationRequest,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.reviewSettingsMutation?.(body, signal));
  settingsMutationReceipt = (command: string, signal?: AbortSignal) =>
    this.query(() => this.transport.settingsMutationReceipt?.(command, signal));
  executeSettingsMutation = async (
    request: import('./types').SettingsMutationRequest,
    review: import('./types').SettingsMutationReview,
    commandId: string,
  ) => {
    const handshake = this.state.handshake;
    if (!handshake) throw clientError({ code: 'authentication_required' });
    if (
      request.settings_revision !== review.settings_revision ||
      request.page !== review.page ||
      request.field !== review.field
    )
      throw clientError({ code: 'invalid_command' });
    const command = {
      command_id: commandId,
      client_session_id: handshake.client_session_id,
      type: 'settings.update' as const,
      payload: {
        ...request,
        action_digest: review.action_digest,
        review_id: review.review_id,
      },
    };
    validateWire('SettingsMutationCommand', command);
    const result = await this.authenticatedResult((signal) => {
      if (!this.transport.executeSettingsMutation)
        throw clientError({ code: 'unsupported_command' });
      return this.transport.executeSettingsMutation(command, signal);
    });
    if (result.command_id !== commandId)
      throw clientError({ code: 'protocol_incompatible' });
    return result;
  };
  artifactSetup = (
    mode: NonNullable<ArtifactSetupOptions['mode']>,
    signal?: AbortSignal,
  ) => this.query(() => this.transport.artifactSetup?.(mode, signal));
  pickFolder = (signal?: AbortSignal) =>
    this.query(() => this.transport.pickFolder?.(signal));
  /** A setting's folder picked in the desktop window, as a session grant (B280). */
  claimFolder = (reference: string, signal?: AbortSignal) =>
    this.query(() => this.transport.claimFolder?.(reference, signal));
  artifactPreview = (
    conversation: string,
    binding: string,
    page?: string,
    revision?: string,
    signal?: AbortSignal,
    authoring?: import('./types').ArtifactAuthoring,
  ) =>
    this.query(() =>
      this.transport.artifactPreview?.(
        conversation,
        binding,
        page,
        revision,
        signal,
        authoring,
      ),
    );
  artifactLifecycle = (
    conversation: string,
    binding: string,
    expectedRevision: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.artifactLifecycle?.(
        conversation,
        binding,
        expectedRevision,
        signal,
      ),
    );
  artifactStaticPreview = (
    conversation: string,
    binding: string,
    pageId: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.artifactStaticPreview?.(
        conversation,
        binding,
        pageId,
        signal,
      ),
    );
  designControls = (
    conversation: string,
    binding: string,
    options: import('./types').DesignControlOptions,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.designControls?.(conversation, binding, options, signal),
    );
  designAssetThumbnail = (
    conversation: string,
    binding: string,
    asset: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.designAssetThumbnail?.(
        conversation,
        binding,
        asset,
        signal,
      ),
    );
  designReview = (
    conversation: string,
    binding: string,
    options: import('./types').DesignReviewOptions,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.designReview?.(conversation, binding, options, signal),
    );
  designPresentation = (
    conversation: string,
    binding: string,
    options: import('./types').DesignPresentationOptions,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.designPresentation?.(
        conversation,
        binding,
        options,
        signal,
      ),
    );
  artifactEditing = (
    conversation: string,
    binding: string,
    pageId?: string,
    pageCursor?: string,
    elementCursor?: string,
    historyCursor?: string,
    elementId?: string,
    limit = 25,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.artifactEditing?.(
        conversation,
        binding,
        pageId,
        pageCursor,
        elementCursor,
        historyCursor,
        elementId,
        limit,
        signal,
      ),
    );
  artifactPalette = (
    conversation: string,
    binding: string,
    expectedRevision: string,
    query = '',
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.artifactPalette?.(
        conversation,
        binding,
        expectedRevision,
        query,
        signal,
      ),
    );
  artifactDocumentImportPreview = (
    conversation: string,
    binding: string,
    body: import('./types').ArtifactDocumentImportPreviewRequest,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.artifactDocumentImportPreview?.(
        conversation,
        binding,
        body,
        signal,
      ),
    );
  inspector = (
    conversation: string,
    binding: string,
    refresh?: boolean,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.inspector?.(conversation, binding, refresh, signal),
    );
  changes = (
    conversation: string,
    binding: string,
    revision?: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.changes?.(conversation, binding, revision, cursor, signal),
    );
  directory = (
    conversation: string,
    binding: string,
    path?: string,
    cursor?: string,
    revision?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.directory?.(
        conversation,
        binding,
        path,
        cursor,
        revision,
        signal,
      ),
    );
  file = (
    conversation: string,
    binding: string,
    path: string,
    offset?: number,
    revision?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.file?.(
        conversation,
        binding,
        path,
        offset,
        revision,
        signal,
      ),
    );
  approval = (id: string, signal?: AbortSignal, whole?: boolean) =>
    this.query(() => this.transport.approval?.(id, signal, whole));
  diff = (
    conversation: string,
    binding: string,
    path: string,
    snapshot: string,
    offset?: number,
    revision?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.diff?.(
        conversation,
        binding,
        path,
        snapshot,
        offset,
        revision,
        signal,
      ),
    );
  changeSets = (
    conversation: string,
    binding: string,
    revision: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.changeSets?.(
        conversation,
        binding,
        revision,
        cursor,
        signal,
      ),
    );
  changeSetFiles = (
    conversation: string,
    binding: string,
    change: string,
    revision: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.changeSetFiles?.(
        conversation,
        binding,
        change,
        revision,
        cursor,
        signal,
      ),
    );
  content = (
    conversation: string,
    message: string,
    cursor?: string,
    signal?: AbortSignal,
  ) =>
    this.query(() =>
      this.transport.content?.(conversation, message, cursor, signal),
    );
  /**
   * Sends one command. The promise settles once the conversation and the list
   * are refreshed after it; `onReceipt` hears Row-Bot's answer as soon as it
   * comes, for what can't wait for those (a sent message leaving the composer
   * before an instant reply shows).
   */
  intent(
    target: string | null,
    type: Command['type'],
    payload: object,
    revision: string,
    identity: string = crypto.randomUUID(),
    options: IntentOptions = {},
  ): Promise<CommandReceipt> {
    const run = this.runIntent(
      target,
      type,
      payload,
      revision,
      identity,
      options,
    );
    // Not for a repository being cloned: that takes its time.
    const cloning = 'clone_workspace' in payload;
    if (target && !cloning && COUNTS.has(type)) {
      const { approval_mode, incognito, profile_id } = payload as SeenChat & {
        profile_id?: string;
      };
      const { workspace } = this.state;
      if (this.savedByControl(target, type)) this.holdSends(target, run);
      else
        this.holding(target, run, {
          approval_mode,
          incognito,
          agent:
            type === 'conversation.controls' &&
            profile_id !== workspace?.controls?.profile_id,
        });
    } else if (target && WAITED_FOR.has(type)) this.holdSends(target, run);
    return run;
  }
  /** What a send waits for: this change, whether or not it works out. */
  holdSends(conversation: string, change: Promise<unknown>): void {
    this.holding(
      conversation,
      change.catch(() => undefined),
    );
  }
  /**
   * The person's own change to how a chat works, from the moment a control
   * shows it until it is saved, tries and all. A message sent meanwhile waits,
   * then goes with it; when it fails the message doesn't go without it (U131).
   */
  changing(
    conversation: string,
    control: Command['type'],
    change: Promise<unknown>,
    chosen: ChosenInChat,
  ): void {
    this.holding(conversation, change, chosen, control);
  }
  /** The changes a control is saving to a chat now: the next one follows them, also from a page opened since. */
  async controlsSaved(conversation: string): Promise<void> {
    await Promise.all(
      [...(this.ownChanges.get(conversation) ?? [])]
        .filter(({ control }) => control)
        .map(({ done }) => done),
    );
  }
  private savedByControl(conversation: string, type: Command['type']): boolean {
    return [...(this.ownChanges.get(conversation) ?? [])].some(
      ({ control }) => control === type,
    );
  }
  private holding(
    conversation: string,
    saved: Promise<unknown>,
    chosen: ChosenInChat = {},
    control?: Command['type'],
  ): void {
    const change: OwnChange = {
      control,
      chosen,
      done: saved.then(
        (receipt) => {
          const { status, code, revision } = (receipt ??
            {}) as Partial<CommandReceipt>;
          return status === 'rejected' ? { failed: { code } } : { revision };
        },
        (error: unknown) => ({ failed: error ?? {} }),
      ),
    };
    const all = this.ownChanges.get(conversation) ?? new Set<OwnChange>();
    this.ownChanges.set(conversation, all.add(change));
    void change.done.then(() => {
      all.delete(change);
      if (!all.size && this.ownChanges.get(conversation) === all)
        this.ownChanges.delete(conversation);
    });
  }
  /**
   * The person's own change to chats, sent outside `intent` (pin, rename, move
   * to a project). When the open chat is one of them it is read again after,
   * and a message sent meanwhile waits for that: their own change is never
   * refused as one made somewhere else (U21).
   */
  private changingOpenChat<T>(
    conversations: string[],
    change: () => Promise<T>,
  ): Promise<T> {
    const open = this.state.selectedConversationId;
    const run = change();
    if (open && conversations.includes(open))
      this.holdSends(
        open,
        run.then(() =>
          this.state.selectedConversationId === open
            ? this.refreshWorkspace()
            : undefined,
        ),
      );
    return run;
  }
  /**
   * A message refused only because the chat, its design or its code folder had
   * moved on, at the versions they have now (U113). Throws why it stays unsent
   * when what moved matters to it: what it works on is gone or writes to
   * another place or with other permissions, or the chat's approval level or
   * incognito isn't what the person saw when they sent it.
   */
  private async asItIsNow(
    target: string,
    command: Command,
    shown: ClientState,
    refused: unknown,
    seen: SeenChat,
  ): Promise<Command> {
    const why = notSent(refused);
    const { code } = clientError(refused);
    if (code !== 'revision_conflict' && code !== 'resource_revision_conflict')
      throw why;
    if (
      shown.workspace?.conversation_id !== target ||
      shown.conversation?.id !== target
    )
      throw why;
    const [workspace, conversation] = await Promise.all([
      this.workspaceFor(target),
      this.authenticatedResult((signal) =>
        this.transport.getConversation(target, signal),
      ),
    ]).catch(() => {
      throw why;
    });
    if (
      workspace.controls?.approval_mode !== seen.approval_mode ||
      Boolean(conversation.incognito) !== Boolean(seen.incognito)
    )
      throw clientError({ code: 'message_chat_changed' });
    const { write_targets: targets, ...payload } = command.payload as {
      write_targets?: WriteTarget[];
    };
    const now = targets?.map((sent) => {
      const found = workspace.resources.find(
        ({ binding }) =>
          binding.binding_id === sent.binding_id &&
          binding.resource_id === sent.resource_id &&
          binding.revision === sent.binding_revision,
      );
      if (!found?.available)
        throw clientError({ code: 'message_resource_gone' });
      // Its content may move on, never where or how the message writes.
      const seen = shown.workspace!.resources.find(
        ({ binding }) => binding.binding_id === sent.binding_id,
      );
      if (!seen || seen.write_scope !== found.write_scope)
        throw clientError({ code: 'resource_target_changed' });
      return { ...sent, resource_revision: found.resource_revision };
    });
    return {
      ...command,
      // The older of the two reads: what was compared above is no newer.
      expected_revision: olderRevision(
        workspace.revision,
        conversation.revision,
      ),
      payload: now ? { ...payload, write_targets: now } : payload,
    } as Command;
  }
  private async runIntent(
    target: string | null,
    type: Command['type'],
    payload: object,
    revision: string,
    identity: string,
    { onReceipt, seen }: IntentOptions,
  ): Promise<CommandReceipt> {
    const session = this.state.handshake?.client_session_id;
    if (!session) throw clientError({ code: 'authentication_required' });
    const message = target && MESSAGES.has(type) ? target : null;
    // How the chat was shown when the message was written.
    const shown = this.state;
    const sentUnder = seen ?? (message ? this.chatAsShown(message) : {});
    if (
      message &&
      shown.workspace?.conversation_id === message &&
      revision === shown.conversation?.revision
    )
      // Never at a version whose approval level this page hasn't read.
      revision = olderRevision(revision, shown.workspace.revision);
    const command = {
      command_id: identity,
      client_session_id: session,
      type,
      // A message says which zone its device is in: "local time" means this device's (M10).
      payload:
        type === 'conversation.submit'
          ? { ...payload, time_zone: deviceTimeZone() }
          : payload,
      expected_revision: revision,
    } as Command;
    let receipt: CommandReceipt;
    try {
      if (message && seen) this.stillAsSeen(message, seen);
      receipt = await this.command(target, command, identity).catch(
        async (error) => {
          if (!message) throw error;
          const again = await this.asItIsNow(
            message,
            command,
            shown,
            error,
            sentUnder,
          );
          // Refused, it never ran: the same message under the same id, once.
          this.commandClaims.delete(identity);
          return this.command(target, again, identity).catch((refused) => {
            throw notSent(refused);
          });
        },
      );
    } catch (error) {
      // It did change somewhere else: nothing was done. The chat is read
      // again, so the person sees how it is now and can press once more.
      const { code } = clientError(error);
      if (
        target === this.state.selectedConversationId &&
        (code === 'revision_conflict' ||
          code === 'resource_target_changed' ||
          code.startsWith('message_'))
      )
        void this.refreshWorkspace();
      throw error;
    }
    onReceipt?.(receipt);
    const incognito = Boolean((payload as { incognito?: boolean }).incognito);
    if (type === 'conversation.create' && receipt.conversation_id)
      this.madeIncognito.set(receipt.conversation_id, incognito);
    if (target && type === 'conversation.incognito') {
      this.madeIncognito.set(target, incognito);
      if (incognito) {
        const over = this.draftRevisions.get(target);
        this.keepInWindow(target);
        void this.takeWaiting(target, over);
      }
    }
    // A fork opens the new conversation; the original's reads follow, as they
    // wait their turn behind the chat's live reads (a fork waited past 10 s).
    const forked = type === 'conversation.fork';
    if (target === this.state.selectedConversationId) {
      const refreshed = this.refreshWorkspace();
      if (!forked) await refreshed;
    }
    // A message held the composer ("Checking whether your last message went
    // through") until the sidebar's list came back, and that background read
    // waits its turn behind the chat's live reads: Send stayed off up to 4 s
    // after a short reply had finished. The message is in; the list follows.
    const listed = this.loadMoreConversations(true);
    if (type === 'conversation.submit' || forked)
      void listed.catch(() => undefined);
    else await listed;
    return receipt;
  }
  /** The person's changes that are still saving, per chat, the first one first. */
  private ownChanges = new Map<string, Set<OwnChange>>();
  /** The approval level and incognito the person sees: what they chose last, saved or not. */
  chatAsShown(conversation: string): SeenChat {
    const { workspace, conversation: open } = this.state;
    const seen: SeenChat = {
      approval_mode:
        workspace?.conversation_id === conversation
          ? workspace.controls?.approval_mode
          : undefined,
      incognito:
        open?.id === conversation ? Boolean(open.incognito) : undefined,
    };
    for (const { chosen } of this.ownChanges.get(conversation) ?? []) {
      seen.approval_mode = chosen.approval_mode ?? seen.approval_mode;
      seen.incognito = chosen.incognito ?? seen.incognito;
    }
    return seen;
  }
  /** Throws when the person sees the chat under another approval level now than `seen`, saved or not. */
  stillAsShown(conversation: string, seen: SeenChat): void {
    const now = this.chatAsShown(conversation);
    const differs = <T>(before: T | undefined, after: T | undefined) =>
      before !== undefined && after !== undefined && before !== after;
    if (
      differs(seen.approval_mode, now.approval_mode) ||
      differs(seen.incognito, now.incognito)
    )
      throw clientError({ code: 'message_chat_changed' });
  }
  /** Throws when the chat, as this page has read it, isn't what the person saw as they pressed Send. */
  stillAsSeen(conversation: string, seen: SeenChat): void {
    const { workspace, conversation: open } = this.state;
    if (
      (seen.approval_mode !== undefined &&
        workspace?.conversation_id === conversation &&
        workspace.controls?.approval_mode !== seen.approval_mode) ||
      (seen.incognito !== undefined &&
        open?.id === conversation &&
        Boolean(open.incognito) !== seen.incognito)
    )
      throw clientError({ code: 'message_chat_changed' });
  }
  /**
   * What a message waits for as the person presses Send: their own changes to
   * the chat, so that it carries them and the revision they made instead of
   * being refused as out of date (B109, U131). Answers what the message may go
   * under; throws `ChangeNotSavedError` when one failed. A change made after
   * the press isn't waited for: the message goes as it was sent.
   */
  async controlsSettled(conversation: string): Promise<SeenChat> {
    const seen = this.chatAsShown(conversation);
    const changes = [...(this.ownChanges.get(conversation) ?? [])];
    if (!changes.length) return seen;
    const results = await Promise.all(changes.map(({ done }) => done));
    const failed = results.find((result) => result.failed);
    if (failed) throw new ChangeNotSavedError(failed.failed);
    // Saved, but the read after it got lost: once more, or the message would carry what was before.
    const behind = () => {
      const { workspace } = this.state;
      return (
        workspace?.conversation_id === conversation &&
        results.some(
          ({ revision }) =>
            revision && newerRevision(revision, workspace.revision),
        )
      );
    };
    if (behind()) await this.refreshWorkspace();
    if (behind()) throw clientError({ code: 'message_behind_chat' });
    const { workspace } = this.state;
    const now =
      workspace?.conversation_id === conversation
        ? workspace.controls?.approval_mode
        : undefined;
    // The agent they chose is stricter than the chat was: its level counts. Never a looser one.
    if (
      now &&
      seen.approval_mode &&
      changes.some(({ chosen }) => chosen.agent) &&
      LEVELS.indexOf(now) < LEVELS.indexOf(seen.approval_mode)
    )
      return { ...seen, approval_mode: now };
    return seen;
  }

  setVisible(visible: boolean): void {
    if (visible === this.visible || this.disposed) return;
    this.visible = visible;
    if (visible) this.scheduleRecovery();
    if (visible) this.askAgainIfLate?.();
    // A window shown again reads every topic it missed meanwhile.
    if (!visible) this.live.stop();
    else this.startLive();
    if (!visible) {
      this.stopObservation();
      this.update({ connection: 'none' });
    } else if (
      this.online &&
      this.state.selectedConversationId &&
      this.state.handshake
    )
      this.beginObservation(
        this.state.selectedConversationId,
        this.selectionNumber,
      );
  }
  /** Suspend network work without stopping backend execution or replaying commands. */
  setOnline(online: boolean): Promise<void> {
    if (this.disposed) return Promise.resolve();
    if (online === this.online)
      return this.reconnectPromise ?? Promise.resolve();
    this.online = online;
    if (online) return this.reconnect();
    this.authenticationNumber += 1;
    this.selectionNumber += 1;
    this.lifetime.abort();
    this.lifetime = new AbortController();
    this.selection.abort();
    this.transcriptRequest = false;
    this.stopObservation();
    this.live.stop();
    this.startPromise = null;
    this.reconnectPromise = null;
    this.transport.clearSession(true);
    this.update({
      status: 'disconnected',
      error: clientError(networkFailure('Offline')),
      connection: 'none',
      handshake: null,
      loadingConversation: false,
      loadingConversations: false,
    });
    return Promise.resolve();
  }
  /** Advisory presentation only. The wire decoder still rejects unsupported v1 events. */
  suggestPanel(suggestion: ClientPanelSuggestion): void {
    if (
      !this.state.handshake ||
      suggestion.type !== 'panel.suggested' ||
      !isPanelDescriptor(suggestion.descriptor) ||
      !/^(0|[1-9][0-9]{0,19})$/.test(suggestion.conversation_revision)
    )
      return;
    const conversation =
      this.state.conversation?.id === suggestion.conversation_id
        ? this.state.conversation
        : this.state.conversations.find(
            (row) => row.id === suggestion.conversation_id,
          );
    if (
      !conversation ||
      BigInt(suggestion.conversation_revision) < BigInt(conversation.revision)
    )
      return;
    const key = this.suggestionKey(suggestion);
    if (
      this.state.suggestions.some((value) => this.suggestionKey(value) === key)
    )
      return;
    this.update({
      suggestions: [
        ...this.state.suggestions,
        structuredClone(suggestion),
      ].slice(-20),
    });
  }
  dismissSuggestion(suggestion: ClientPanelSuggestion): void {
    const key = this.suggestionKey(suggestion);
    this.update({
      suggestions: this.state.suggestions.filter(
        (value) => this.suggestionKey(value) !== key,
      ),
    });
  }
  private suggestionKey(suggestion: ClientPanelSuggestion): string {
    const descriptor = suggestion.descriptor;
    return JSON.stringify([
      suggestion.conversation_id,
      descriptor.panel_kind,
      descriptor.resource_ref ?? '',
      descriptor.subresource_key ?? '',
    ]);
  }
  async reconnect(): Promise<void> {
    if (this.disposed || !this.online) return;
    if (this.reconnectPromise) return this.reconnectPromise;
    const operation = (async () => {
      this.stopObservation();
      this.selection.abort();
      this.selectionNumber += 1;
      this.lifetime.abort();
      this.lifetime = new AbortController();
      this.startPromise = null;
      await this.start();
    })();
    this.reconnectPromise = operation;
    try {
      await operation;
    } finally {
      if (this.reconnectPromise === operation) this.reconnectPromise = null;
    }
  }

  /**
   * Caller supplies stable command/key identities. No queued or automatic mutation replay: the same call
   * while one is on its way shares its answer. After one that failed it goes to Row-Bot again, which runs an
   * identity once; the page's own memory of the failure kept every later press from arriving (U37).
   */
  command(
    target: string | null,
    command: Command,
    key: string,
  ): Promise<CommandReceipt> {
    if (this.disposed)
      return Promise.reject(new DOMException('Cancelled', 'AbortError'));
    if (!this.online)
      return Promise.reject(clientError(networkFailure('Offline')));
    if (command.client_session_id !== this.state.handshake?.client_session_id)
      return Promise.reject(clientError({ code: 'authentication_required' }));
    if (!isCommand(command))
      return Promise.reject(clientError({ code: 'invalid_command' }));
    if (this.state.status !== 'ready')
      return Promise.reject(clientError({ code: 'operation_uncertain' }));
    const authentication = this.authenticationNumber;
    const signal = this.lifetime.signal;
    const submitted = structuredClone(command);
    const verifier = intentVerifier(target, submitted);
    const previous = this.commandClaims.get(key);
    if (previous)
      return Promise.all([previous.verifier, verifier]).then(
        ([expected, actual]) => {
          if (expected !== actual)
            throw clientError({ code: 'idempotency_mismatch' });
          if (!previous.failed) return previous.result;
          if (this.commandClaims.get(key) === previous)
            this.commandClaims.delete(key);
          return this.command(target, command, key);
        },
      );
    if (this.commandClaims.size >= 256) {
      for (const [oldKey, claim] of this.commandClaims) {
        if (claim.settled && !claim.failed) {
          this.commandClaims.delete(oldKey);
          break;
        }
      }
    }
    if (this.commandClaims.size >= 256)
      return Promise.reject(clientError({ code: 'operation_uncertain' }));
    let dispatched = false;
    const current = () => {
      if (
        signal.aborted ||
        authentication !== this.authenticationNumber ||
        this.disposed
      )
        throw dispatched
          ? clientError({ code: 'operation_uncertain' })
          : new DOMException('Cancelled', 'AbortError');
    };
    const result = verifier
      .then(() => {
        current();
        dispatched = true;
        return this.transport.command(target, submitted, key, signal);
      })
      .then((receipt) => {
        current();
        const claim = this.commandClaims.get(key);
        if (claim) claim.settled = true;
        return receipt;
      })
      .catch((error) => {
        const claim = this.commandClaims.get(key);
        if (claim) claim.failed = true;
        current();
        if (aborted(error)) throw error;
        if (clientError(error).recovery === 'authenticate') this.failed(error);
        throw clientError(error);
      });
    this.commandClaims.set(key, {
      verifier,
      result,
      failed: false,
      settled: false,
    });
    return result;
  }
  /** Explicit user retry only. The identical key/body remains bound at the server. */
  async retryCommand(
    target: string | null,
    command: Command,
    key: string,
  ): Promise<CommandReceipt> {
    const previous = this.commandClaims.get(key);
    if (
      !previous ||
      (await previous.verifier) !== (await intentVerifier(target, command))
    )
      return Promise.reject(clientError({ code: 'idempotency_mismatch' }));
    if (!previous.failed) {
      const receipt = await previous.result;
      const savedTaskRecovery =
        [
          'task.create',
          'task.update',
          'task.graph.update',
          'task.settings.update',
          'task.webhook.rotate',
        ].includes(command.type) &&
        receipt.status === 'partial' &&
        receipt.task_saved === true;
      const savedWorkspaceRecovery =
        command.type === 'workspace.edit' &&
        receipt.status === 'partial' &&
        receipt.workspace_edit?.status === 'partial';
      if (!savedTaskRecovery && !savedWorkspaceRecovery) return receipt;
    }
    this.commandClaims.delete(key);
    return this.command(target, command, key);
  }
  private async authenticatedResult<T>(
    operation: (signal: AbortSignal) => Promise<T>,
    signal?: AbortSignal,
  ): Promise<T> {
    if (this.disposed) throw new DOMException('Cancelled', 'AbortError');
    if (!this.online) throw clientError(networkFailure('Offline'));
    if (!this.state.handshake)
      throw clientError({ code: 'authentication_required' });
    const authentication = this.authenticationNumber;
    const combined = signal
      ? AbortSignal.any([this.lifetime.signal, signal])
      : this.lifetime.signal;
    try {
      combined.throwIfAborted();
      const result = await operation(combined);
      combined.throwIfAborted();
      if (authentication !== this.authenticationNumber || this.disposed)
        throw new DOMException('Cancelled', 'AbortError');
      return result;
    } catch (error) {
      if (
        aborted(error) ||
        combined.aborted ||
        authentication !== this.authenticationNumber
      )
        throw new DOMException('Cancelled', 'AbortError');
      const safe = clientError(error);
      if (safe.recovery === 'authenticate' || safe.recovery === 'update')
        this.failed(error);
      throw safe;
    }
  }
  receipt(id: string, signal?: AbortSignal) {
    return this.authenticatedResult(
      (current) => this.transport.receipt(id, current),
      signal,
    );
  }
  upload(
    conversation: string,
    file: File,
    signal?: AbortSignal,
    progress?: (sent: number) => void,
  ) {
    return this.authenticatedResult(
      (current) => this.transport.upload(conversation, file, current, progress),
      signal,
    );
  }
  attachmentMetadata(reference: string, signal?: AbortSignal) {
    return this.authenticatedResult(
      (current) => this.transport.attachmentMetadata(reference, current),
      signal,
    );
  }
  /** A picture as a chat shows it, never to open, save or share: those use `download`. */
  attachmentDisplay(reference: string, signal?: AbortSignal) {
    return this.query(() =>
      this.transport.attachmentDisplay?.(reference, signal),
    );
  }
  /** The composer's tile picture of an image attachment (B232). */
  attachmentThumbnail(reference: string, signal?: AbortSignal) {
    return this.query(() =>
      this.transport.attachmentThumbnail?.(reference, signal),
    );
  }
  terminalRead(terminal: string, cursor: number, signal?: AbortSignal) {
    return this.authenticatedResult(
      (current) => this.transport.terminalRead(terminal, cursor, current),
      signal,
    );
  }
  terminalInput(terminal: string, data: string, signal?: AbortSignal) {
    return this.authenticatedResult(
      (current) => this.transport.terminalInput(terminal, data, current),
      signal,
    );
  }
  terminalResize(
    terminal: string,
    cols: number,
    rows: number,
    signal?: AbortSignal,
  ) {
    return this.authenticatedResult(
      (current) => this.transport.terminalResize(terminal, cols, rows, current),
      signal,
    );
  }
  terminalDisconnect(terminal: string, signal?: AbortSignal) {
    return this.authenticatedResult(
      (current) => this.transport.terminalDisconnect(terminal, current),
      signal,
    );
  }
  download(reference: string, signal?: AbortSignal) {
    return this.authenticatedResult(
      (current) => this.transport.download(reference, current),
      signal,
    );
  }
  /**
   * A PDF attachment's preview address. A blob: frame inherits this page's
   * frame-ancestors 'none', which Safari applies, so a PDF is framed from here.
   */
  attachmentFrame = (reference: string, signal?: AbortSignal) =>
    this.authenticatedResult((current) => {
      if (!this.transport.attachmentFrame)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.attachmentFrame(reference, current);
    }, signal);
  /**
   * A video's or sound's address for a player, which reads only the parts it
   * plays; `webm` is the video's WebM copy, for one that can't play its H.264 (G1).
   */
  mediaAddress = (reference: string, signal?: AbortSignal, webm = false) =>
    this.authenticatedResult(async (current) => {
      if (!this.transport.attachmentFrame)
        throw clientError({ code: 'capability_unavailable' });
      return (await this.transport.attachmentFrame(reference, current, webm))
        .frame_url;
    }, signal);
  /** One file to save, offered by the server for the one save path (5.3.3). */
  saveOffer = (source: SaveOfferRequest['source'], signal?: AbortSignal) =>
    this.query(() => {
      if (!this.transport.createSaveOffer)
        throw clientError({ code: 'capability_unavailable' });
      return this.transport.createSaveOffer({ source }, signal);
    });
  /** Desktop app: a conversation export saved into Exports by the server (B238). */
  saveToExports = (reference: string, signal?: AbortSignal) =>
    this.query(() => this.transport.saveAttachmentExport?.(reference, signal));
  revealExport = (fileName: string, signal?: AbortSignal) =>
    this.query(() =>
      this.transport.revealExport?.({ file_name: fileName }, signal),
    );
  dispose(): void {
    this.stopObservation(true);
    this.live.stop();
    this.disposed = true;
    if (this.streamFrame !== null) cancelAnimationFrame(this.streamFrame);
    this.streamFrame = null;
    this.cancelRecovery();
    this.unsavedDrafts.clear();
    if (this.noticeTimer) clearInterval(this.noticeTimer);
    this.noticeTimer = null;
    if (this.listSignal) clearTimeout(this.listSignal);
    this.listSignal = null;
    if (this.listAgain) clearTimeout(this.listAgain);
    this.listAgain = null;
    if (this.modelsSignal) clearTimeout(this.modelsSignal);
    this.modelsSignal = null;
    if (this.firstScreenTimer) clearTimeout(this.firstScreenTimer);
    this.firstScreenTimer = null;
    this.noticeListeners.clear();
    this.lifetime.abort();
    this.selection.abort();
    // Leaving the page (it closed, or a sign-in page took over its tab) keeps a sign-in it started going on
    // the server, which finishes it whether or not a page is open (B342, R22). Only an ended session cancels it.
    this.transport.clearSession(true);
    this.listeners.clear();
    this.commandClaims.clear();
    this.seen.clear();
    this.sequences.clear();
    this.retiredSubscriptions.clear();
    this.draftChannel?.close();
    this.draftChannel = null;
  }
}
