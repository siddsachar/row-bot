import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
  type SyntheticEvent,
} from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowUp,
  ArrowUpRight,
  AudioLines,
  Bot,
  Brain,
  CalendarClock,
  Check,
  ChevronDown,
  ChevronRight,
  Code2,
  Copy,
  ExternalLink,
  FileX,
  HeartPulse,
  Hourglass,
  ImageOff,
  MemoryStick,
  MessageSquare,
  Mic,
  Palette,
  Paperclip,
  Pencil,
  Plus,
  RotateCw,
  Send,
  ShieldAlert,
  VolumeX,
  Workflow,
  X,
} from 'lucide-react';
import type {
  AttentionProblem,
  AttentionSnapshot,
  ConversationView,
  MonitorSnapshot,
  OnboardingSnapshot,
  PendingApproval,
  PendingApprovalPage,
  ScheduledPost,
  ScheduledPostPage,
  SystemDiagnosis,
  TaskSummary,
  TaskSummaryPage,
  XPostEdit,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { writeClipboardText } from '../../platform/clipboard';
import { useRuntime } from '../../runtime';
import { Hint, IconButton } from '../../ui/primitives';
import { usePhone } from '../../ui/on-your-computer';
import { useLargeText } from '../../ui/text-size';
import { noticesAbove } from '../../ui/notice-clearance';
import { useRootMark } from '../../ui/root-mark';
import { fitField, useTouchFirst } from '../../ui/use-media';
import { updateReminderPending, UpdateLink } from '../shell/AttentionIndicator';
import ApprovalCard from '../shell/ApprovalCard';
import { openMediaViewer } from '../shell/MediaPreview';
import { MediaTile, XPostEditor } from '../shell/XPostDetails';
import { useOverlay } from '../../ui/overlays';
import { fallbackDue } from '../../api/live-updates';
import { useLive, useLiveUpdate } from '../../live';
import { useLocalModelRuntime } from '../local-runtime/useLocalModelRuntime';
import { downloadProgressWords } from '../local-runtime/words';
import { parseTimestamp, relativeTime } from '../../ui/format';
import { useReducedMotion } from '../buddy/BuddyAvatar';
import { ConversationGlyph } from '../shell/ConversationGlyph';
import { conversationKinds } from '../shell/conversation-groups';
import {
  InterruptedWorkControls,
  interruptedWork,
} from '../shell/DelegatedActivity';
import { ApprovalDecision, WaitingSince } from '../shell/InPlaceApproval';
import {
  conversationsWaiting,
  needsCount,
  useAttention,
  waitingOnYou,
} from '../shell/needs';
import { usePendingApprovals } from '../shell/pending-approvals';
import FixAction, { RunAgain } from './FixAction';
import MemoryNoticeActions from './MemoryNotice';
import { setHomeDraft, useHomeDraft, type HomeVoice } from '../shell/new-chat';
import type { ProcessIo } from '../shell/background-processes';
import PhoneApprovalCard from './PhoneApprovalCard';
import { usePhoneNow, working } from './PhoneNow';
import '../../ui/styles/phone-home.css';
import { useWaits, waitHow } from '../shell/Waits';
import { When, greeting, plural } from './home-format';
import { FOR_YOU_PATH } from '../proactive/moment-actions';
import { useProactive, useProactiveOn } from '../proactive/proactive-state';
import { daysAhead, forYouLead } from '../proactive/words';
import { pressEarly } from '../shell/typed-ahead';
import { voiceReasons } from '../shell/voice-reasons';

/** How much Knowledge holds; a number not read (yet) is left out. */
export type KnowledgeCounts = {
  memories?: number;
  documents?: number;
  /** Search needs the person: what it says, in a line. */
  search?: string;
};

export type OverviewHomeProps = {
  conversations: readonly ConversationView[];
  /** Row-Bot isn't answering: Buddy's dot says so with the banner (R12). */
  reconnecting?: boolean;
  setup: OnboardingSnapshot | null;
  monitor: MonitorSnapshot | null;
  /** Absent until the workspace is connected. */
  loadTasks?: (signal: AbortSignal) => Promise<TaskSummaryPage>;
  /** Monitor's kept check results (B252): a warning shows under Today. */
  loadHealth?: (signal: AbortSignal) => Promise<SystemDiagnosis>;
  /** Run every check now: a red check's "Check again". */
  onRunDiagnosis?: () => Promise<SystemDiagnosis>;
  /** Every approval waiting for the person, the shell's shared read (B255). */
  loadApprovals?: (signal?: AbortSignal) => Promise<PendingApprovalPage>;
  /** What needs the person, the sidebar indicator's shared read (B383). */
  loadAttention?: (signal?: AbortSignal) => Promise<AttentionSnapshot>;
  /** Posts approved for a time slot, waiting for it: Review lists them (G3). */
  loadScheduledPosts?: (signal?: AbortSignal) => Promise<ScheduledPostPage>;
  onCancelScheduledPost?: (id: string) => Promise<unknown>;
  /** Try again on a post that didn't go out: it goes now, or without its media. */
  onRetryScheduledPost?: (
    id: string,
    withoutMedia: boolean,
  ) => Promise<unknown>;
  /** The person's edit of a post waiting for its time: its text and which files go. */
  onEditScheduledPost?: (id: string, edit: XPostEdit) => Promise<unknown>;
  /** Buddy's live avatar beside the greeting. */
  buddy?: ReactNode;
  /** The Board (generative UI): interfaces pinned from chats, kept current on this computer. */
  board?: ReactNode;
  /**
   * A phone's one-time notifications offer (D13), given how many things need
   * the person now: it comes once something has waited for them.
   */
  notificationsOffer?: (waiting: number) => ReactNode;
  /** Background processes, for the phone's Now (Monitor's own read). */
  processes?: ProcessIo;
  /** Whether this host can dictate and Talk: the phone's Ask box offers them. */
  voice?: { dictate: boolean; talk: boolean };
  /** Learning's one-time note that it is on (O195): under the greeting, after Recent on a phone. */
  learningIntro?: ReactNode;
  /**
   * Proactive's For you, in place of Today while Proactive is on: it gets
   * Today's fact rows (for Later today), those on a later day (`ahead`, under
   * that day's heading) and its memories line (its footer), and renders its
   * own section. Off, Today shows as it always has. `settled` once what stands
   * above it (Needs you) is read.
   */
  forYou?: (today: {
    settled: boolean;
    rows: ReactNode[];
    ahead: { at: Date; row: ReactNode }[];
    footer?: string;
  }) => ReactNode;
  /**
   * Start a new chat with this text as its first message, or only waiting in
   * its composer (`send: false`) to add files and more there, or with
   * dictation or Talk starting in it (`voice`, the phone's Ask box).
   */
  onAsk?: (text: string, options?: { send: false; voice?: HomeVoice }) => void;
  /** A new chat is being made: the Ask box waits. */
  asking?: boolean;
  /** That chat gets what is written here meanwhile, and a press on Send with it. */
  takesTyped?: boolean;
  /** Set up a new design or code folder in a new chat. */
  onNewResource?: (kind: 'artifact' | 'workspace') => void;
  onNewWorkflow?: () => void;
  onOpenConversation: (id: string) => void;
  /** Workflows tab, optionally with one workflow's runs open. */
  onOpenWorkflows: (taskId?: string) => void;
  onOpenTab: (tab: 'knowledge' | 'monitor') => void;
  /** What the phone's Knowledge row counts. */
  knowledge?: KnowledgeCounts;
  onHideSetup?: () => void;
  setupError?: string;
  /** Re-read one listed conversation (approvals and runs change live). */
  refreshConversation?: (id: string, signal: AbortSignal) => Promise<void>;
  /** Run a conversation's interrupted agent work again (B220). */
  onResumeAgentWork?: (row: ConversationView) => Promise<void>;
  /** Close a conversation's interrupted agent work without running it. */
  onDismissAgentWork?: (row: ConversationView) => Promise<void>;
  now?: Date;
  /** Re-read workflows when this changes (e.g. after reconnecting). */
  refreshKey?: string | number;
};

/** Tinted icon tiles: one recipe, a tone per type (chart series 1–6). */
type TileTone =
  'accent' | '2' | '3' | '4' | '5' | 'success' | 'warning' | 'danger';

type Item = {
  key: string;
  icon: ReactNode;
  tone: TileTone;
  title: string;
  meta?: ReactNode;
  time?: ReactNode;
  label: string;
  onOpen: () => void;
  /** Icon actions beside the row (never inside its button). */
  actions?: ReactNode;
};

/** Needs you shows three at first, then "+N more waiting". */
const NEEDS_SHOWN = 3;
const RECENT_COUNT = 3;
const WEEK_MS = 7 * 24 * 60 * 60 * 1000;

const KIND_TONES = { designer: '5', code: '2', workflow: '4' } as const;
const SOURCE_TILES: Record<
  PendingApproval['source'],
  { tone: TileTone; icon: ReactNode }
> = {
  workflow: { tone: '4', icon: <Workflow size={16} /> },
  conversation: { tone: 'accent', icon: <MessageSquare size={16} /> },
  agent: { tone: '3', icon: <Bot size={16} /> },
};

const titleOf = (row: ConversationView) => row.title || 'Untitled conversation';

/** "Today, 1:00 PM" or "Thu 30 Oct, 9:30 AM": when a scheduled post goes out. */
function slotWords(at: string, now: Date) {
  const when = parseTimestamp(at) ?? new Date(Number.NaN);
  const time = when.toLocaleTimeString(undefined, {
    hour: 'numeric',
    minute: '2-digit',
  });
  return when.toDateString() === now.toDateString()
    ? `Today, ${time}`
    : `${when.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' })}, ${time}`;
}

/** "240 memories · 3 documents", then what search needs; what Knowledge is until they are counted. */
function knowledgeWords({ memories, documents, search }: KnowledgeCounts) {
  return (
    [
      memories === undefined ? '' : plural(memories, 'memory', 'memories'),
      documents ? plural(documents, 'document') : '',
      // Its first sentence; Knowledge says the rest and has the fix.
      search ? search.split('. ')[0].replace(/\.$/, '') : '',
    ]
      .filter(Boolean)
      .join(' · ') || 'What Row-Bot remembers'
  );
}

/** "A", "A and B", "A, B and C". */
function listWords(items: readonly string[]) {
  if (items.length <= 2) return items.join(' and ');
  return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}

function Tile({ tone, children }: { tone: TileTone; children: ReactNode }) {
  return (
    <span className="overview-tile" data-tone={tone} aria-hidden>
      {children}
    </span>
  );
}

/** One plain row: a tile, a title and a line, opening its place. */
function Row({ item }: { item: Item }) {
  return (
    <li className="overview-row">
      <button
        type="button"
        className="overview-row-button"
        aria-label={item.label}
        onClick={item.onOpen}
      >
        <Tile tone={item.tone}>{item.icon}</Tile>
        <span className="overview-row-text">
          <span className="overview-row-title">{item.title}</span>
          {item.meta && <span className="overview-row-meta">{item.meta}</span>}
        </span>
        {item.time && <span className="overview-row-time">{item.time}</span>}
        <ChevronRight className="overview-row-chevron" size={15} aria-hidden />
      </button>
      {item.actions && (
        <div className="overview-row-actions">{item.actions}</div>
      )}
    </li>
  );
}

/** A waiting approval, answered in place with the approval card's command. */
function ApprovalRow({
  item,
  onChanged,
}: {
  item: PendingApproval;
  onChanged: () => void;
}) {
  const to = item.task_id
    ? `/?tab=workflows&workflow=${encodeURIComponent(item.task_id)}`
    : item.conversation_id
      ? `/conversations/${encodeURIComponent(item.conversation_id)}`
      : '';
  const where = item.task_id ? 'Open the workflow' : 'Open the conversation';
  const tile = SOURCE_TILES[item.source];
  return (
    <li className="overview-row overview-row-approval">
      <div className="overview-row-body">
        <Tile tone={tile.tone}>{tile.icon}</Tile>
        <span className="overview-row-text">
          <strong className="overview-row-title">{item.title}</strong>
          <span className="overview-row-meta">
            {item.what && <>{item.what} · </>}
            <WaitingSince value={item.requested_at} />
          </span>
        </span>
      </div>
      <div className="overview-row-actions">
        {to && (
          <Hint label={where}>
            <Link
              className="button ghost icon-button icon-action icon-action-sm"
              to={to}
              aria-label={where}
            >
              <ArrowUpRight size={16} aria-hidden />
            </Link>
          </Hint>
        )}
        <ApprovalDecision
          approvalId={item.id}
          subject={item.title}
          kind={item.kind}
          onResolved={onChanged}
        />
      </div>
    </li>
  );
}

/** Home's Ask box; the phone docks it above the tab bar with + · mic · Talk (D3). */
function AskBox({
  onAsk,
  asking,
  takesTyped,
  docked = false,
  voice,
}: {
  onAsk: NonNullable<OverviewHomeProps['onAsk']>;
  asking: boolean;
  takesTyped: boolean;
  docked?: boolean;
  voice?: OverviewHomeProps['voice'];
}) {
  const text = useHomeDraft();
  const touchFirst = useTouchFirst();
  const largeText = useLargeText();
  const [focused, setFocused] = useState(false);
  useRootMark('phone-asking', Boolean(docked) && focused);
  const fieldRef = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(
    () => fitField(fieldRef.current, docked ? 44 : 36, 180),
    [docked, text],
  );
  function submit(event: SyntheticEvent) {
    event.preventDefault();
    const value = text.trim();
    if (!value) return;
    // The new chat on its way gets the text, and sends it once it has opened (U170).
    if (takesTyped) pressEarly({ text, at: Date.now() });
    else if (!asking) onAsk(value);
  }
  // As in a chat: on a phone Return adds a line and the button sends.
  const field = (
    <textarea
      ref={fieldRef}
      className={docked ? 'phone-ask-input' : 'overview-ask-input'}
      rows={1}
      aria-label="Ask Row-Bot"
      placeholder={
        largeText
          ? 'Ask'
          : docked
            ? 'Ask Row-Bot anything'
            : 'Ask Row-Bot anything…'
      }
      enterKeyHint={touchFirst ? 'enter' : 'send'}
      autoComplete="off"
      value={text}
      onFocus={() => setFocused(true)}
      onBlur={() => setFocused(false)}
      onChange={(event) => setHomeDraft(event.target.value)}
      onKeyDown={(event) => {
        if (
          event.key !== 'Enter' ||
          event.shiftKey ||
          event.nativeEvent.isComposing ||
          (touchFirst && !event.ctrlKey && !event.metaKey)
        )
          return;
        submit(event);
      }}
    />
  );
  if (docked)
    return (
      // One line until there are words, which then get the whole width.
      <form
        className="phone-ask"
        data-draft={text ? 'text' : 'empty'}
        onSubmit={submit}
      >
        {field}
        <IconButton
          label="Add photos or files in a new chat"
          className="phone-ask-plus"
          disabled={asking}
          onClick={() => onAsk(text, { send: false })}
        >
          <Plus size={20} aria-hidden />
        </IconButton>
        <div className="phone-ask-actions">
          {text.trim() ? (
            <IconButton
              label="Start chat"
              type="submit"
              variant="primary"
              className="phone-ask-voice"
              disabled={asking && !takesTyped}
            >
              <ArrowUp size={20} aria-hidden />
            </IconButton>
          ) : (
            <>
              <IconButton
                label={
                  voice?.dictate
                    ? 'Dictate in a new chat'
                    : voiceReasons.dictateOff
                }
                disabled={asking || !voice?.dictate}
                onClick={() => onAsk(text, { send: false, voice: 'dictate' })}
              >
                <Mic size={20} aria-hidden />
              </IconButton>
              <IconButton
                label={voice?.talk ? 'Talk' : voiceReasons.talkOff}
                variant="primary"
                className="phone-ask-voice"
                disabled={asking || !voice?.talk}
                onClick={() => onAsk(text, { send: false, voice: 'talk' })}
              >
                <AudioLines size={20} aria-hidden />
              </IconButton>
            </>
          )}
        </div>
      </form>
    );
  return (
    <form className="overview-ask" onSubmit={submit}>
      {field}
      <IconButton
        label="Add files in a new chat"
        disabled={asking}
        onClick={() => onAsk(text, { send: false })}
      >
        <Paperclip size={17} aria-hidden />
      </IconButton>
      {voice && !text.trim() ? (
        // Nothing typed: dictate or talk in a new chat, as the phone's Ask box does.
        <>
          {voice.dictate && (
            <IconButton
              label="Dictate in a new chat"
              disabled={asking}
              onClick={() => onAsk(text, { send: false, voice: 'dictate' })}
            >
              <Mic size={17} aria-hidden />
            </IconButton>
          )}
          <IconButton
            label={voice.talk ? 'Talk in a new chat' : voiceReasons.talkOff}
            variant="primary"
            className="overview-ask-send"
            disabled={asking || !voice.talk}
            onClick={() => onAsk(text, { send: false, voice: 'talk' })}
          >
            <AudioLines size={18} aria-hidden />
          </IconButton>
        </>
      ) : (
        <IconButton
          label="Start chat"
          type="submit"
          variant="primary"
          className="overview-ask-send"
          disabled={(asking && !takesTyped) || !text.trim()}
        >
          <ArrowUp size={18} aria-hidden />
        </IconButton>
      )}
    </form>
  );
}

/** One section of the column: a heading, an optional link, its rows. */
function Section({
  id,
  title,
  action,
  className = '',
  order,
  children,
}: {
  id: string;
  title: ReactNode;
  action?: ReactNode;
  className?: string;
  order: number;
  children: ReactNode;
}) {
  return (
    <section
      className={`overview-section overview-cell ${className}`}
      style={{ '--overview-order': order } as CSSProperties}
      aria-labelledby={id}
    >
      <header className="overview-section-title">
        <h3 id={id}>{title}</h3>
        {action}
      </header>
      {children}
    </section>
  );
}

/** Memories saved this week, from Monitor's extraction journal. */
function savedThisWeek(monitor: MonitorSnapshot | null, from: Date, to: Date) {
  return (monitor?.extraction_journal ?? []).reduce((sum, entry) => {
    const date = parseTimestamp(entry.timestamp);
    if (!date || date < from || date > to) return sum;
    return (
      sum + entry.threads.reduce((total, thread) => total + thread.saved, 0)
    );
  }, 0);
}

/** A reply or quote X takes only from its own app or website (its reply rule):
 * the draft to copy and the post to open, to post it there by hand. */
function PostByHand({ post }: { post: ScheduledPost }) {
  const { platform } = useRuntime();
  const [copied, setCopied] = useState(false);
  const target = post.target_url ?? '';
  return (
    <>
      <IconButton
        size="sm"
        label={copied ? 'Copied' : 'Copy the draft'}
        onClick={() =>
          void writeClipboardText(
            post.text ?? '',
            platform.writeClipboard,
          ).then(setCopied)
        }
      >
        {copied ? (
          <Check size={15} aria-hidden />
        ) : (
          <Copy size={15} aria-hidden />
        )}
      </IconButton>
      {target && (
        <IconButton
          size="sm"
          label="Open the post on X"
          onClick={() => void platform.openExternal(target)}
        >
          <ExternalLink size={15} aria-hidden />
        </IconButton>
      )}
    </>
  );
}

/** A scheduled post's pictures and videos, each opening full size to check
 * before it goes; a video with nothing to hear says so (it plays silent on X
 * too). */
function ScheduledMedia({
  media,
}: {
  media: NonNullable<ScheduledPost['media']>;
}) {
  const overlay = useOverlay();
  if (!media.length) return null;
  return (
    <span className="overview-scheduled-media">
      {media.map((file) => (
        <MediaTile
          key={`${file.name}-${file.sha256}`}
          item={file}
          onOpen={
            file.ref && file.mime
              ? () =>
                  openMediaViewer(overlay, {
                    reference: file.ref ?? '',
                    mime: file.mime ?? '',
                    name: file.name,
                    size: file.size,
                  })
              : undefined
          }
        />
      ))}
      {media.some((file) => file.silent) && (
        <span className="overview-row-meta x-post-media-silent">
          <VolumeX size={14} aria-hidden />
          Its video has no sound
        </span>
      )}
      {media.some((file) => file.missing) && (
        <span className="overview-row-meta x-post-media-silent">
          <FileX size={14} aria-hidden />
          File no longer on this computer
        </span>
      )}
    </span>
  );
}

/** Under "Choose how Row-Bot thinks": the model Row-Bot downloads meanwhile, as it goes. */
function ModelStepWords() {
  const { view } = useLocalModelRuntime(true);
  const progress = downloadProgressWords(view);
  if (!progress)
    return 'Row-Bot needs a model before it can answer. It takes a minute.';
  return view?.state === 'downloading'
    ? `${progress}. Choose it once it’s there, or another one now.`
    : `${progress}. Choose it to start.`;
}

export default function OverviewHome({
  conversations,
  reconnecting = false,
  setup,
  monitor,
  loadTasks,
  loadHealth,
  onRunDiagnosis,
  loadApprovals,
  loadAttention,
  buddy,
  board,
  notificationsOffer,
  processes,
  voice,
  learningIntro,
  forYou,
  onAsk,
  asking = false,
  takesTyped = false,
  onNewResource,
  onNewWorkflow,
  onOpenConversation,
  onOpenWorkflows,
  onOpenTab,
  knowledge = {},
  onHideSetup,
  setupError = '',
  refreshConversation,
  onResumeAgentWork,
  onDismissAgentWork,
  now: suppliedNow,
  refreshKey,
  loadScheduledPosts,
  onCancelScheduledPost,
  onRetryScheduledPost,
  onEditScheduledPost,
}: OverviewHomeProps) {
  const navigate = useNavigate();
  // The phone's Home (D2): Needs you, Now and Recent over a docked Ask box.
  const phone = usePhone();
  const [tasks, setTasks] = useState<readonly TaskSummary[] | null>(null);
  const [tasksFailed, setTasksFailed] = useState(false);
  const [health, setHealth] = useState<SystemDiagnosis | null>(null);
  const [healthFailed, setHealthFailed] = useState(false);
  const [needsOpen, setNeedsOpen] = useState(false);
  // A fix changed something: read workflows and checks again.
  const [fixed, setFixed] = useState(0);
  // Ticks once a minute; times are read at each render, so a run starting
  // or a chat saved since the last tick is never words from the past minute.
  const [, setClock] = useState(0);
  const now = suppliedNow ?? new Date();
  const reduced = useReducedMotion();
  const approvalsFeed = usePendingApprovals(loadApprovals);
  const attentionFeed = useAttention(loadAttention);
  // Review (G3): each post or email waiting to go out, in full, and the posts scheduled for later.
  const [later, setLater] = useState<ReadonlySet<string>>(() => new Set());
  const [scheduled, setScheduled] = useState<readonly ScheduledPost[]>([]);
  const [scheduleError, setScheduleError] = useState('');
  // The post being edited in place (its id), and whether its edit is being saved.
  const [editingPost, setEditingPost] = useState('');
  const [savingEdit, setSavingEdit] = useState(false);
  const reviewKey = (approvalsFeed.page?.items ?? [])
    .filter((item) => item.goes_out)
    .map((item) => item.id)
    .join('|');
  // A post approved for later is kept by its chat's turn, which carries on after
  // the approval has gone: read again as chats wait, work and finish too.
  const busyKey = conversations
    .filter((row) => waitingOnYou(row) || working(row))
    .map((row) => `${row.id}:${row.activity_state ?? ''}`)
    .join('|');
  useEffect(() => {
    if (!loadScheduledPosts) return;
    const abort = new AbortController();
    loadScheduledPosts(abort.signal).then(
      (page) => {
        if (!abort.signal.aborted) setScheduled(page.items);
      },
      () => undefined,
    );
    return () => abort.abort();
  }, [loadScheduledPosts, reviewKey, busyKey, refreshKey]);
  async function cancelScheduled(post: ScheduledPost) {
    if (!onCancelScheduledPost) return;
    setScheduleError('');
    try {
      await onCancelScheduledPost(post.id);
      setScheduled((items) => items.filter((item) => item.id !== post.id));
    } catch (cause) {
      setScheduleError(clientError(cause).message);
    }
  }
  async function editScheduled(post: ScheduledPost, change: XPostEdit) {
    if (!onEditScheduledPost) return;
    setScheduleError('');
    setSavingEdit(true);
    try {
      await onEditScheduledPost(post.id, change);
      const kept = new Set(change.media ?? []);
      setScheduled((items) =>
        items.map((item) =>
          item.id === post.id
            ? {
                ...item,
                text: change.text,
                media: (item.media ?? []).filter((file) =>
                  kept.has(file.sha256),
                ),
              }
            : item,
        ),
      );
      setEditingPost('');
    } catch (cause) {
      setScheduleError(clientError(cause).message);
    } finally {
      setSavingEdit(false);
    }
  }
  async function retryScheduled(post: ScheduledPost, withoutMedia: boolean) {
    if (!onRetryScheduledPost) return;
    setScheduleError('');
    try {
      await onRetryScheduledPost(post.id, withoutMedia);
      // It goes now; the list reads again once X has answered.
      setScheduled((items) => items.filter((item) => item.id !== post.id));
    } catch (cause) {
      setScheduleError(clientError(cause).message);
    }
  }
  const notSent = scheduled.filter(
    (post) => post.status && post.status !== 'scheduled',
  );
  const upcoming = scheduled.filter(
    (post) => !post.status || post.status === 'scheduled',
  );
  const refixed = () => {
    setFixed((value) => value + 1);
    attentionFeed.refresh();
  };

  // A workflow run started, finished or waits (B407): Today shows it at once.
  const [runsChanged, setRunsChanged] = useState(0);
  useLiveUpdate(['runs'], () => setRunsChanged((value) => value + 1));
  // The Workflows check counts runs and their approvals (B414): an answered
  // approval clears its warning at once.
  const [workflowsChanged, setWorkflowsChanged] = useState(0);
  useLiveUpdate(['runs', 'approvals'], () =>
    setWorkflowsChanged((value) => value + 1),
  );

  useEffect(() => {
    if (!loadHealth) return;
    const abort = new AbortController();
    setHealthFailed(false);
    loadHealth(abort.signal).then(
      (value) => {
        if (!abort.signal.aborted) setHealth(value);
      },
      () => {
        if (!abort.signal.aborted) setHealthFailed(true);
      },
    );
    return () => abort.abort();
  }, [fixed, loadHealth, refreshKey, workflowsChanged]);

  useEffect(() => {
    if (!loadTasks) return;
    const abort = new AbortController();
    setTasksFailed(false);
    loadTasks(abort.signal).then(
      (page) => {
        if (!abort.signal.aborted) setTasks(page.items);
      },
      () => {
        if (!abort.signal.aborted) setTasksFailed(true);
      },
    );
    return () => abort.abort();
  }, [fixed, loadTasks, refreshKey, runsChanged]);

  // Listed rows are read when the list loads; approvals and runs change after
  // that. Re-read the live ones on open and while Overview stays open.
  const live = useLive();
  const liveIds = conversations
    .filter((row) => waitingOnYou(row) || working(row))
    .slice(0, 12)
    .map((row) => row.id)
    .join('|');
  useEffect(() => {
    if (!liveIds || !refreshConversation) return;
    const abort = new AbortController();
    const read = () =>
      void Promise.allSettled(
        liveIds.split('|').map((id) => refreshConversation(id, abort.signal)),
      );
    read();
    // Rows follow live updates (B407); this is the fallback while the
    // live stream is down.
    let readAt = Date.now();
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'visible' || !fallbackDue(live, readAt))
        return;
      readAt = Date.now();
      read();
    }, 15_000);
    return () => {
      abort.abort();
      window.clearInterval(timer);
    };
  }, [liveIds, live, refreshConversation]);

  // Keep "in 2 hours" and "3 minutes ago" honest while the tab stays open.
  useEffect(() => {
    if (suppliedNow) return;
    const timer = window.setInterval(
      () => setClock((tick) => tick + 1),
      60_000,
    );
    return () => window.clearInterval(timer);
  }, [suppliedNow]);

  const needsModel = Boolean(setup?.needs_model);
  const setupDone = setup ? new Set(setup.completed_steps).size : 0;
  const setupSkipped = setup
    ? setup.skipped_steps.filter(
        (step) => !setup.completed_steps.includes(step),
      ).length
    : 0;
  const showSetup =
    setup &&
    !needsModel &&
    !setup.dismissed_home_card &&
    setupDone + setupSkipped < setup.steps.length;

  // Needs you: the same items, and the same number, as the sidebar (B383).
  // What goes out (a post, an email) shows in full under Review, with one row here.
  const waiting = approvalsFeed.page?.items ?? [];
  const review = waiting.filter((item) => item.goes_out);
  const reviewShown = review.filter((item) => !later.has(item.id));
  const reviewAside = review.length - reviewShown.length;
  const reviewWords = listWords(
    [
      ['post', review.filter((item) => item.goes_out === 'post').length],
      ['email', review.filter((item) => item.goes_out === 'email').length],
    ]
      .filter(([, count]) => count)
      .map(([word, count]) => plural(count as number, word as string)),
  );
  const problems = attentionFeed.value?.problems ?? [];
  const attention = needsCount({
    approvals: approvalsFeed.page,
    problems,
    conversations,
  });
  // While Row-Bot isn't answering, Buddy's dot says so with the banner,
  // never a green "all calm" (R12).
  const buddyState = reconnecting
    ? 'reconnecting'
    : attention
      ? 'waiting'
      : 'calm';
  const conversationNeeds = conversationsWaiting(conversations, waiting).map(
    (row): Item => {
      const title = titleOf(row);
      const work = interruptedWork(row);
      const goal = row.activity_phase === 'goal_needs_you';
      return {
        key: `conversation:${row.id}`,
        icon: work ? <AlertTriangle size={16} /> : <ShieldAlert size={16} />,
        tone: 'warning',
        title,
        meta: work
          ? 'Agent work was interrupted'
          : goal
            ? 'Keep going is waiting for your answer'
            : row.activity_state === 'attention' &&
                row.activity_phase !== 'waiting_approval'
              ? 'Agent work needs your attention'
              : 'Waiting for your approval',
        time: <When value={row.updated_at} now={now} />,
        label: work
          ? `Review agent work in ${title}`
          : goal
            ? `Answer Keep going in ${title}`
            : `Review approval in ${title}`,
        onOpen: () => onOpenConversation(row.id),
        actions: work && (
          <InterruptedWorkControls
            resumable={work.resumable}
            resumeWork={onResumeAgentWork && (() => onResumeAgentWork(row))}
            dismissWork={onDismissAgentWork && (() => onDismissAgentWork(row))}
          />
        ),
      };
    },
  );
  const problemNeeds = problems.map((problem: AttentionProblem): Item => {
    // Row-Bot restarted for lack of memory (U8): its own actions; Monitor has the whole notice.
    if (problem.place === 'memory')
      return {
        key: `problem:${problem.id}`,
        icon: <MemoryStick size={16} />,
        tone: 'warning',
        title: problem.title,
        meta: problem.detail,
        label: `Open ${problem.title}`,
        onOpen: () => onOpenTab('monitor'),
        actions: (
          <MemoryNoticeActions
            problem={problem}
            look="icon"
            onDismissed={refixed}
          />
        ),
      };
    // A workflow its removed code folder stopped (N9): running it again can't help;
    // its fix is choosing a folder, as on the run itself.
    const folder =
      problem.fix?.kind === 'choose_folder' && problem.fix.href
        ? problem.fix
        : null;
    const taskId =
      problem.place === 'workflows' && !folder
        ? problem.id.replace(/^workflow:/, '')
        : '';
    const open = folder
      ? () => navigate(folder.href!)
      : taskId
        ? () => onOpenWorkflows(taskId)
        : problem.place === 'health' || !problem.fix?.href
          ? () => onOpenTab('monitor')
          : () => navigate(problem.fix!.href!);
    return {
      key: `problem:${problem.id}`,
      icon:
        taskId || folder ? <Workflow size={16} /> : <AlertTriangle size={16} />,
      tone: taskId || problem.place === 'health' ? 'danger' : 'warning',
      title: problem.title,
      meta: problem.detail,
      label: `Open ${problem.title}`,
      onOpen: open,
      actions: taskId ? (
        <RunAgain
          taskId={taskId}
          name={problem.fix?.name ?? problem.title}
          onStarted={refixed}
        />
      ) : (
        problem.fix && (
          <FixAction
            look="icon"
            fix={problem.fix}
            onCheckAgain={
              onRunDiagnosis &&
              (() => void onRunDiagnosis().then(refixed, refixed))
            }
            onFixed={refixed}
          />
        )
      ),
    };
  });
  const needRows = [
    ...(review.length
      ? [
          {
            key: 'review',
            item: {
              key: 'review',
              icon: <Send size={16} />,
              tone: 'warning' as const,
              title: `${reviewWords} to review`,
              meta: 'Shown in full under Review',
              label: 'Go to Review',
              onOpen: () =>
                document
                  .getElementById('overview-review')
                  ?.closest('section')
                  ?.scrollIntoView({
                    behavior: reduced ? 'auto' : 'smooth',
                    block: 'start',
                  }),
            },
          },
        ]
      : []),
    ...waiting
      .filter((approval) => !approval.goes_out)
      .map((approval) => ({
        key: `approval:${approval.id}`,
        approval,
      })),
    ...conversationNeeds.map((item) => ({ key: item.key, item })),
    ...problemNeeds.map((item) => ({ key: item.key, item })),
  ];
  const readingNeeds =
    (loadApprovals && !approvalsFeed.page) ||
    (loadAttention && !attentionFeed.value);

  // Today: up to four rows, only facts that exist, each opening its tab.
  const running = conversations.filter(
    (row) => !waitingOnYou(row) && working(row),
  );
  const next = (tasks ?? [])
    .filter((task) => task.enabled && parseTimestamp(task.next_run))
    .map((task) => ({ task, at: parseTimestamp(task.next_run)! }))
    .filter(({ at }) => at > now)
    .sort((left, right) => left.at.getTime() - right.at.getTime())[0]?.task;
  // A kept warning that is current; a stale one may be from before a
  // channel was turned off or Row-Bot updated (B384). Red checks are needs.
  // A sign-in whose account is already in Needs you is said there, once (H1).
  const inNeeds = new Set(problems.map((problem) => problem.id));
  const warnings = (health?.checks ?? []).filter(
    (check) =>
      check.status === 'warn' &&
      !check.stale &&
      !(
        check.fix?.kind === 'reconnect_account' &&
        inNeeds.has(`app:builtin:account:${check.fix.target}`)
      ),
  );
  const saved = savedThisWeek(monitor, new Date(now.getTime() - WEEK_MS), now);
  const today: Item[] = [];
  if (running.length)
    today.push({
      key: 'running',
      icon: <Bot size={16} />,
      tone: '3',
      title:
        running.length === 1
          ? `${titleOf(running[0])} is working`
          : `${plural(running.length, 'agent')} are working`,
      // One is named, so it opens; several are counted, and Monitor lists them.
      label:
        running.length === 1
          ? `Open ${titleOf(running[0])}`
          : 'Open Monitor: agents at work',
      onOpen: () =>
        running.length === 1
          ? onOpenConversation(running[0].id)
          : onOpenTab('monitor'),
    });
  if (next)
    today.push({
      key: 'next',
      icon: <CalendarClock size={16} />,
      tone: '4',
      title: `${next.name} runs ${relativeTime(next.next_run, now)}`,
      label: `Open Workflows: ${next.name}`,
      onOpen: () => onOpenWorkflows(next.id),
    });
  if (warnings.length) {
    const first = warnings[0];
    today.push({
      key: 'health',
      icon: <HeartPulse size={16} />,
      tone: 'warning',
      title: `${first.name}: ${first.detail}`,
      meta:
        warnings.length > 1
          ? `And ${plural(warnings.length - 1, 'more warning')}`
          : undefined,
      label: `Open Monitor: ${first.name}`,
      onOpen: () => onOpenTab('monitor'),
      actions: first.fix && (
        <FixAction
          look="icon"
          fix={first.fix}
          onCheckAgain={
            onRunDiagnosis &&
            (() => void onRunDiagnosis().then(setHealth, refixed))
          }
          onFixed={refixed}
        />
      ),
    });
  }
  if (saved)
    today.push({
      key: 'memory',
      icon: <Brain size={16} />,
      tone: '2',
      title: `${plural(saved, 'memory', 'memories')} saved this week`,
      label: 'Open Knowledge',
      onOpen: () => onOpenTab('knowledge'),
    });
  // For you groups by the real day (W23): a next run on a later day goes under
  // that day's heading ("Tomorrow"), at its time, not under Later today.
  const nextAt = next ? parseTimestamp(next.next_run) : null;
  const nextItem = today.find((item) => item.key === 'next');
  const nextDay =
    next && nextAt && nextItem && daysAhead(nextAt, now) > 0
      ? {
          at: nextAt,
          row: (
            <Row
              key="next"
              item={{
                ...nextItem,
                title: `${next.name} runs at ${nextAt.toLocaleTimeString(
                  undefined,
                  { hour: 'numeric', minute: '2-digit' },
                )}`,
              }}
            />
          ),
        }
      : null;
  // Proactive on: For you takes Today's place (and its rows).
  const proactiveOn = useProactiveOn();
  const { view: proactive } = useProactive();
  // What waits For you leads Home's sentence when nothing needs the person.
  const forYouLine =
    proactiveOn && proactive.moments
      ? forYouLead(proactive.moments, now, relativeTime)
      : '';
  const unread = [
    tasksFailed && 'workflows',
    healthFailed && 'health checks',
  ].filter((name): name is string => Boolean(name));

  // The phone's Now (D2): what runs, each opening its chat or workflow. Home's sentence counts
  // it on every screen.
  const nowItems = usePhoneNow({
    conversations,
    tasks,
    processes: phone ? (processes ?? null) : null,
    onOpenConversation,
    onOpenWorkflows,
    now,
  });
  // The phone has no sidebar: an update shows on Home, as the sidebar shows it.
  const available = attentionFeed.value?.update;
  const update =
    phone && available && !updateReminderPending(available.version)
      ? available
      : null;

  // What conversations wait for (5.3.1): nothing needs the person; they carry on by themselves.
  const { waits, stop: stopWait } = useWaits();
  const waitRows = waits.map((wait): Item => ({
    key: wait.wait_id,
    icon: <Hourglass size={15} aria-hidden />,
    tone: '3',
    title: wait.label,
    meta: `${wait.conversation_title || 'A conversation'} · ${waitHow(wait)}`,
    label: `Open ${wait.conversation_title || 'the conversation'}`,
    onOpen: () => onOpenConversation(wait.conversation_id),
    actions: (
      <IconButton
        size="sm"
        label="Stop waiting"
        onClick={() => void stopWait(wait.wait_id)}
      >
        <X size={15} aria-hidden />
      </IconButton>
    ),
  }));

  // A chat stands on Home once: one named under Needs you, Now or Today is
  // left out of Recent, which shows the next ones.
  const named = new Set(
    [
      ...conversationsWaiting(conversations, waiting),
      ...(phone || running.length === 1 ? running : []),
    ].map((row) => row.id),
  );
  const recent = conversations
    .filter((row) => !row.parent_conversation_id && !named.has(row.id))
    .map((row) => ({ row, at: parseTimestamp(row.updated_at)?.getTime() ?? 0 }))
    .sort((left, right) => right.at - left.at)
    .slice(0, RECENT_COUNT)
    .map(({ row }): Item => {
      const kinds = conversationKinds(row);
      return {
        key: row.id,
        icon: <ConversationGlyph row={row} size={15} />,
        tone: kinds.length ? KIND_TONES[kinds[0]] : 'accent',
        title: titleOf(row),
        time: <When value={row.updated_at} now={now} fallback="" />,
        label: `Open ${titleOf(row)}`,
        onOpen: () => onOpenConversation(row.id),
      };
    });

  // One sentence: the most important thing.
  const lead = attention
    ? `${plural(attention, 'thing')} ${attention === 1 ? 'needs' : 'need'} you.`
    : forYouLine
      ? forYouLine
      : readingNeeds || (loadTasks && tasks === null && !tasksFailed)
        ? ''
        : next
          ? `Next: ${next.name} ${relativeTime(next.next_run, now)}.`
          : waits.length
            ? `Waiting for ${plural(waits.length, 'thing')}.`
            : !nowItems.length
              ? 'All quiet.'
              : nowItems.every((item) => item.key.startsWith('chat:'))
                ? `Working in ${plural(nowItems.length, 'chat')}.`
                : `${plural(nowItems.length, 'thing')} running.`;

  const quickStarts = [
    onNewResource && (
      <IconButton
        key="design"
        label="New design"
        className="overview-quick-start"
        data-tone="5"
        data-short="Design"
        onClick={() => onNewResource('artifact')}
      >
        <Palette size={17} aria-hidden />
      </IconButton>
    ),
    onNewResource && (
      <IconButton
        key="code"
        label="New code folder"
        className="overview-quick-start"
        data-tone="2"
        data-short="Code"
        onClick={() => onNewResource('workspace')}
      >
        <Code2 size={17} aria-hidden />
      </IconButton>
    ),
    onNewWorkflow && (
      <IconButton
        key="workflow"
        label="New workflow"
        className="overview-quick-start"
        data-tone="4"
        data-short="Workflow"
        onClick={onNewWorkflow}
      >
        <Workflow size={17} aria-hidden />
      </IconButton>
    ),
  ].filter(Boolean);

  return (
    <section
      className="overview-home"
      aria-labelledby="overview-title"
      data-entrance={reduced ? undefined : 'stagger'}
      data-layout={phone ? 'phone' : undefined}
    >
      <header
        className="overview-hero overview-card overview-cell"
        style={{ '--overview-order': 0 } as CSSProperties}
      >
        <div className="overview-greet">
          {buddy &&
            (phone ? (
              // The phone has no sidebar card: Buddy here opens its settings.
              <Link
                className="overview-buddy"
                to="/settings/buddy"
                aria-label="Buddy settings"
                data-state={buddyState}
              >
                {buddy}
              </Link>
            ) : (
              <span className="overview-buddy" data-state={buddyState}>
                {buddy}
              </span>
            ))}
          <div className="overview-greet-text">
            <h2 id="overview-title">{greeting(now)}</h2>
            {!needsModel && lead && (
              <p className="overview-summary">
                {phone && lead === forYouLine ? (
                  <Link className="phone-home-for-you" to={FOR_YOU_PATH}>
                    {lead}
                    <ChevronRight size={13} aria-hidden />
                  </Link>
                ) : (
                  lead
                )}
              </p>
            )}
          </div>
        </div>
        {needsModel ? (
          <div
            className="overview-setup overview-setup-first"
            role="region"
            aria-label="Continue setup"
          >
            <span className="overview-row-text">
              <strong className="overview-row-title">
                Choose how Row-Bot thinks
              </strong>
              <span className="overview-row-meta">
                <ModelStepWords />
              </span>
            </span>
            <Link className="button primary small" to="/setup">
              Choose a model
            </Link>
          </div>
        ) : (
          <>
            {onAsk && !phone && (
              <AskBox
                onAsk={onAsk}
                asking={asking}
                takesTyped={takesTyped}
                voice={voice}
              />
            )}
            {quickStarts.length > 0 && !phone && (
              <div
                className="overview-quick"
                role="group"
                aria-label="Quick starts"
              >
                {quickStarts}
              </div>
            )}
          </>
        )}
      </header>

      {update && (
        <div className="phone-home-notices">
          <UpdateLink update={update} compact={false} />
        </div>
      )}

      {!needsModel && !phone && notificationsOffer?.(attention)}

      {/* Learning's one-time note: under the greeting on a computer; on a phone after what needs you
          and what's at work (below), so it never pushes them below the fold. */}
      {!needsModel && !phone && learningIntro}

      {!needsModel && needRows.length > 0 && (
        <Section
          id="overview-needs"
          className="overview-card overview-needs"
          order={1}
          title={
            <>
              Needs you
              {attention ? (
                <span className="overview-count">{attention}</span>
              ) : null}
            </>
          }
        >
          {needRows.length > 0 && (
            <ul
              id="overview-needs-list"
              className="overview-rows"
              aria-label="Needs you"
            >
              {(needsOpen ? needRows : needRows.slice(0, NEEDS_SHOWN)).map(
                (need) =>
                  'approval' in need ? (
                    phone ? (
                      <PhoneApprovalCard
                        key={need.key}
                        item={need.approval}
                        onChanged={approvalsFeed.refresh}
                      />
                    ) : (
                      <ApprovalRow
                        key={need.key}
                        item={need.approval}
                        onChanged={approvalsFeed.refresh}
                      />
                    )
                  ) : (
                    <Row key={need.key} item={need.item} />
                  ),
              )}
            </ul>
          )}
          {needRows.length > NEEDS_SHOWN && (
            <button
              type="button"
              className="overview-needs-more"
              aria-expanded={needsOpen}
              aria-controls="overview-needs-list"
              onClick={() => setNeedsOpen((value) => !value)}
            >
              {needsOpen
                ? 'Show fewer'
                : `+${needRows.length - NEEDS_SHOWN} more waiting`}
              {needsOpen ? (
                <ChevronDown size={13} aria-hidden />
              ) : (
                <ChevronRight size={13} aria-hidden />
              )}
            </button>
          )}
        </Section>
      )}

      {!needsModel && phone && notificationsOffer?.(attention)}

      {!needsModel && phone && nowItems.length > 0 && (
        <Section id="overview-now" title="Now" order={1}>
          <ul className="overview-rows" aria-label="Now">
            {nowItems.map((item) => (
              <Row key={item.key} item={item} />
            ))}
          </ul>
        </Section>
      )}

      {!needsModel && board}

      {!needsModel && (review.length > 0 || scheduled.length > 0) && (
        <Section
          id="overview-review"
          className="overview-review"
          order={1}
          title={
            <>
              Review
              {review.length ? (
                <span className="overview-count">{review.length}</span>
              ) : null}
            </>
          }
        >
          {reviewShown.length > 0 && (
            <ul
              className="overview-review-cards"
              aria-label="Waiting to go out"
            >
              {reviewShown.map((item) => (
                <li key={item.id}>
                  <ApprovalCard
                    id={item.id}
                    conversationId={item.conversation_id ?? undefined}
                    shortcut={false}
                    onLater={() => setLater((ids) => new Set(ids).add(item.id))}
                    onResolved={approvalsFeed.refresh}
                  />
                </li>
              ))}
            </ul>
          )}
          {reviewAside > 0 && (
            <button
              type="button"
              className="overview-needs-more"
              onClick={() => setLater(new Set())}
            >
              {reviewAside} set aside · Show
              <ChevronRight size={13} aria-hidden />
            </button>
          )}
          {notSent.length > 0 && (
            <>
              <h4 className="overview-review-heading">Didn't go out</h4>
              <ul
                className="overview-rows"
                aria-label="Posts that didn't go out"
              >
                {notSent.map((post) => (
                  <li
                    key={post.id}
                    className="overview-row overview-row-approval"
                  >
                    <div className="overview-row-body">
                      <Tile tone="warning">
                        <AlertTriangle size={16} />
                      </Tile>
                      <span className="overview-row-text">
                        <strong className="overview-row-title">
                          {slotWords(post.post_at, now)}
                          {post.username && ` · @${post.username}`}
                        </strong>
                        <span className="overview-row-meta overview-review-text">
                          {post.text}
                        </span>
                        <ScheduledMedia media={post.media ?? []} />
                        <span className="overview-row-meta overview-not-sent-reason">
                          {post.reason}
                        </span>
                      </span>
                    </div>
                    <div className="overview-row-actions">
                      {post.status === 'by_hand' ? (
                        <PostByHand post={post} />
                      ) : (
                        <IconButton
                          size="sm"
                          label="Try again now"
                          onClick={() => void retryScheduled(post, false)}
                        >
                          <RotateCw size={15} aria-hidden />
                        </IconButton>
                      )}
                      {post.status !== 'by_hand' &&
                        (post.media?.length ?? 0) > 0 && (
                          <IconButton
                            size="sm"
                            label="Post it now without the picture"
                            onClick={() => void retryScheduled(post, true)}
                          >
                            <ImageOff size={15} aria-hidden />
                          </IconButton>
                        )}
                      <IconButton
                        size="sm"
                        label="Dismiss"
                        onClick={() => void cancelScheduled(post)}
                      >
                        <X size={15} aria-hidden />
                      </IconButton>
                    </div>
                  </li>
                ))}
              </ul>
            </>
          )}
          {upcoming.length > 0 && (
            <>
              <h4 className="overview-review-heading">Scheduled</h4>
              <ul className="overview-rows" aria-label="Scheduled posts">
                {upcoming.map((post) =>
                  editingPost === post.id ? (
                    <li key={post.id} className="overview-row-edit">
                      <XPostEditor
                        post={{
                          ...post,
                          username: post.username ?? '',
                        }}
                        busy={savingEdit}
                        onSave={(change) => void editScheduled(post, change)}
                        onCancel={() => setEditingPost('')}
                      />
                    </li>
                  ) : (
                    <li
                      key={post.id}
                      className="overview-row overview-row-approval"
                    >
                      <div className="overview-row-body">
                        <Tile tone="4">
                          <CalendarClock size={16} />
                        </Tile>
                        <span className="overview-row-text">
                          <strong className="overview-row-title">
                            {slotWords(post.post_at, now)}
                            {post.username && ` · @${post.username}`}
                          </strong>
                          <span className="overview-row-meta overview-review-text">
                            {post.text}
                          </span>
                          <ScheduledMedia media={post.media ?? []} />
                        </span>
                      </div>
                      <div className="overview-row-actions">
                        {onEditScheduledPost && (
                          <IconButton
                            size="sm"
                            label="Edit this post"
                            onClick={() => {
                              setScheduleError('');
                              setEditingPost(post.id);
                            }}
                          >
                            <Pencil size={15} aria-hidden />
                          </IconButton>
                        )}
                        <IconButton
                          size="sm"
                          label="Cancel this post"
                          onClick={() => void cancelScheduled(post)}
                        >
                          <X size={15} aria-hidden />
                        </IconButton>
                      </div>
                    </li>
                  ),
                )}
              </ul>
            </>
          )}
          {scheduleError && (
            <p role="alert" className="overview-setup-error">
              {scheduleError}
            </p>
          )}
        </Section>
      )}

      {/* A phone's lists only what waits, and opens a draft or Why this? its address names
          whether anything still waits or not. */}
      {!needsModel &&
        (proactiveOn || phone) &&
        forYou?.({
          settled: !readingNeeds,
          rows: today
            .filter(
              (item) =>
                item.key !== 'memory' && !(item.key === 'next' && nextDay),
            )
            .map((item) => <Row key={item.key} item={item} />),
          ahead: nextDay ? [nextDay] : [],
          footer: today.find((item) => item.key === 'memory')?.title,
        })}

      {!needsModel && waitRows.length > 0 && (
        <Section id="overview-waiting" title="Waiting" order={2}>
          <ul className="overview-rows" aria-label="Waiting">
            {waitRows.map((item) => (
              <Row key={item.key} item={item} />
            ))}
          </ul>
        </Section>
      )}

      {!needsModel && recent.length > 0 && (
        <Section
          id="overview-recent"
          title="Recent"
          order={2}
          action={
            <Link className="overview-section-link" to="/library">
              All
              <ChevronRight size={13} aria-hidden />
            </Link>
          }
        >
          <ul className="overview-rows" aria-label="Recent">
            {recent.map((item) => (
              <Row key={item.key} item={item} />
            ))}
          </ul>
        </Section>
      )}

      {/* The phone has no Home tabs: Knowledge is one tap from here. */}
      {!needsModel && phone && (
        <ul className="overview-rows phone-home-knowledge">
          <Row
            item={{
              key: 'knowledge',
              icon: <Brain size={16} />,
              tone: '3',
              title: 'Knowledge',
              meta: knowledgeWords(knowledge),
              label: `Open Knowledge: ${knowledgeWords(knowledge)}`,
              onOpen: () => onOpenTab('knowledge'),
            }}
          />
        </ul>
      )}

      {!needsModel && phone && learningIntro}

      {/* Once a model works Row-Bot is set up; the rest is optional, never
          a "needs you" item or a count of what's left (U1, U2). */}
      {showSetup && !phone && (
        <Section id="overview-explore" title="Explore" order={4}>
          {showSetup && (
            <div
              className="overview-setup"
              role="region"
              aria-label="More you can set up"
            >
              <span className="overview-row-text">
                <strong className="overview-row-title">
                  More you can set up
                </strong>
                <span className="overview-row-meta">
                  Optional: voice, your phone, apps and more, whenever you like.
                </span>
              </span>
              <Link className="button small" to="/setup">
                Explore
              </Link>
              {onHideSetup && (
                <IconButton
                  size="sm"
                  label="Hide setup reminder"
                  onClick={onHideSetup}
                >
                  <X size={15} aria-hidden />
                </IconButton>
              )}
              {setupError && (
                <p role="status" className="overview-setup-error">
                  {setupError}
                </p>
              )}
            </div>
          )}
        </Section>
      )}

      {!needsModel &&
        !phone &&
        (unread.length > 0 ||
          (today.length > 0 && !(proactiveOn && forYou))) && (
          <Section id="overview-today" title="Today" order={3}>
            {today.length > 0 && !(proactiveOn && forYou) && (
              <ul className="overview-rows" aria-label="Today">
                {today.map((item) => (
                  <Row key={item.key} item={item} />
                ))}
              </ul>
            )}
            {unread.length > 0 && (
              <p className="overview-error" role="status">
                Couldn’t read {listWords(unread)} just now. Their tabs may say
                more.
              </p>
            )}
          </Section>
        )}

      {phone && !needsModel && onAsk && (
        <div ref={noticesAbove} className="phone-home-dock">
          <AskBox
            onAsk={onAsk}
            asking={asking}
            takesTyped={takesTyped}
            docked
            voice={voice}
          />
        </div>
      )}
    </section>
  );
}
