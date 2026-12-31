import {
  memo,
  useEffect,
  useEffectEvent,
  useId,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { Link } from 'react-router-dom';
import { useTouchFirst } from '../../ui/use-media';
import {
  MessageSquareShare,
  BadgeCheck,
  BookOpen,
  BookmarkCheck,
  BookmarkPlus,
  Braces,
  ChevronDown,
  Copy,
  CornerDownRight,
  Cpu,
  Eye,
  GraduationCap,
  Infinity as KeepGoingIcon,
  KeyRound,
  Pencil,
  RefreshCw,
  Repeat2,
  RotateCcw,
  CircleStop,
  GitBranch,
  LoaderCircle,
  Scissors,
  SendHorizontal,
  TextCursor,
  TriangleAlert,
  Volume2,
  VolumeX,
  LayoutTemplate,
  MousePointerClick,
  MoreHorizontal,
  SquareTerminal,
  X,
  type LucideIcon,
} from 'lucide-react';
import type {
  ClientError,
  TranscriptRow,
  TranscriptTraceGroup,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { UsedMemories } from './UsedMemories';
import {
  Button,
  CopyGlyph,
  IconButton,
  Menu,
  type MenuAction,
} from '../../ui/primitives';
import { useLongPress } from './long-press';
import { AgentStubs } from './AgentStubs';
import ApprovalCard from './ApprovalCard';
import { MediaPreview } from './MediaPreview';
import { madeTitle } from './outputs';
import ErrorFix from './ErrorFix';
import {
  noteReadAloud,
  startReading,
  stopReading,
  useReadAloudReadiness,
  useReading,
} from './read-aloud';
import TranscriptTrace, { type HeldTurn } from './TranscriptTrace';
import { publicBlockText, TranscriptBlocks } from './TranscriptBlocks';
import { chatLinksAsWords } from './chat-links';
import { KEPT_OUT_TARGET } from './chat-parity-markdown';
import {
  TranscriptCards,
  WorkingFilesRow,
  type TranscriptCard,
} from './TranscriptCards';
import type { WorkingFiles } from './transcript-model';
import type { TracedAgent } from './transcript-model';
import { TurnMarker } from './TurnMarker';
import { RECOVERY_LABELS, turnError, type RecoveryAction } from './turn-errors';
import { useTeach } from '../learning/chat-learning';
import { SkillOfferHint, useSkillOffers } from '../skills/skill-offers';
import { copyUnavailableMessage } from '../../platform/clipboard';

const NO_BLOCKS: TranscriptRow['blocks'] = [];
const NO_MEDIA: GeneratedMedia[] = [];
const NO_CARDS: TranscriptCard[] = [];
const NO_AGENTS: TracedAgent[] = [];
const NO_TRACES: TranscriptTraceGroup[] = [];

export type GeneratedMedia = {
  reference: string;
  mime: string;
  /** The generating prompt, when the tool input carried one. */
  caption?: string;
  /** What it is, when it isn't a generated result ("Page screenshot"). */
  label?: string;
  /** What it is to the person (finals first); none in chats from before. */
  role?: 'final' | 'draft' | 'working';
  /** Presented by the agent (`present`): shown large as the reply's final. */
  presented?: boolean;
  /** Shown before and presented since: marked final where it already shows. */
  final?: boolean;
  /** A picture's or video's own size, when the chat knows it. */
  width?: number;
  height?: number;
};

/**
 * V17: in place of a kept-out key the model reads where it goes instead; the
 * person's message shows it short ("[OpenRouter key removed]"), and the line
 * under it says the rest.
 */
const KEPT_OUT_NOTE =
  /\[((?:[^[\]:]{1,80} )?key removed|sign-in code removed): Row-Bot kept it out of this chat[^\]]*\]/g;

function keptOutShort(
  row: TranscriptRow,
  chip = false,
): TranscriptRow['blocks'] {
  if (row.role !== 'user' || !row.kept_out?.length) return row.blocks;
  // Shown, the short note is a chip in the bubble; copied or edited, its words.
  const short = chip ? `[$1](${KEPT_OUT_TARGET})` : '[$1]';
  return row.blocks.map((block) =>
    'text' in block && typeof block.text === 'string'
      ? { ...block, text: block.text.replace(KEPT_OUT_NOTE, short) }
      : block,
  );
}

/**
 * A key or sign-in code Row-Bot kept out of the person's message (V17): it
 * never reached the chat's history, its memory or the model. A key says where
 * it goes instead.
 */
function KeptOutChip({
  item,
}: {
  item: { provider_id?: string; name?: string };
}) {
  const code = item.provider_id === 'sign_in_code';
  const provider = !code && item.provider_id ? item.provider_id : '';
  return (
    <span
      className="turn-chip"
      data-tone="neutral"
      data-kind="kept-out"
      title={
        code
          ? 'Paste it into Claude’s sign-in instead.'
          : 'It never reached this chat’s history, memory or the model.'
      }
    >
      <KeyRound aria-hidden />
      {code
        ? 'Sign-in code kept out of this chat'
        : `${item.name ? `${item.name} key` : 'Key'} kept out of this chat`}
      {provider && (
        <Link to={`/settings/models?provider=${encodeURIComponent(provider)}`}>
          Add it in Settings
        </Link>
      )}
    </span>
  );
}

function downloadName(item: GeneratedMedia) {
  return item.presented
    ? item.label
    : item.label === 'Page screenshot'
      ? 'screenshot.png'
      : item.label === 'Contact sheet'
        ? 'contact-sheet.jpg'
        : undefined;
}

function FinalChip() {
  return (
    <span className="final-chip">
      <BadgeCheck aria-hidden />
      Final
    </span>
  );
}

/**
 * A reply's media (finals first): what it made to show along the way (AI
 * pictures and videos) in a grid, a final presented since marked where it
 * already shows; then what it presents, large, each with its name and
 * caption, where the reply ends.
 */
export function MessageMedia({ media }: { media: GeneratedMedia[] }) {
  if (!media.length) return null;
  const finals = media.filter((item) => item.presented);
  const others = media.filter((item) => !item.presented);
  return (
    <>
      {others.length > 0 && (
        <div className="message-media-grid" data-count={others.length}>
          {others.map((item) => {
            const preview = (
              <MediaPreview
                key={item.reference}
                reference={item.reference}
                mime={item.mime}
                caption={item.caption}
                label={item.label}
                downloadName={downloadName(item)}
                width={item.width}
                height={item.height}
              />
            );
            return item.final ? (
              <div key={item.reference} className="message-media-final">
                <FinalChip />
                {preview}
              </div>
            ) : (
              preview
            );
          })}
        </div>
      )}
      {finals.length > 0 && (
        <div className="message-finals">
          {finals.map((item) => {
            // Its title, as its Outputs tile names it; its file name downloads.
            const title = item.label ? madeTitle(item.label, item.mime) : '';
            return (
              <figure
                key={item.reference}
                className="message-final"
                aria-label={`Final: ${title || 'result'}`}
              >
                <figcaption className="message-final-head">
                  <FinalChip />
                  <strong title={item.label}>{title}</strong>
                </figcaption>
                {item.caption && (
                  <p className="message-final-caption">{item.caption}</p>
                )}
                <MediaPreview
                  reference={item.reference}
                  mime={item.mime}
                  label={title || item.label}
                  downloadName={downloadName(item)}
                  width={item.width}
                  height={item.height}
                />
              </figure>
            );
          })}
        </div>
      )}
    </>
  );
}

// The runtime appends a marker such as "⏹️ *[Stopped]*" or "⏹️ *[Cut off]*" to a reply that ended early;
// "⏹️ *[Taken back]*" stands alone, for a reply Claude took back.
const STOPPED =
  /\s*(?:⏹️?\s*)?\*\[(Stopped|Cut off|Taken back|Browser task stopped|Computer task stopped|Browser automation paused for takeover)\]\*\s*$/;

/** Split a trailing stop marker off the last text block. */
export function stoppedMarker(blocks: TranscriptRow['blocks']): {
  blocks: TranscriptRow['blocks'];
  label: string;
} {
  const last = blocks.at(-1);
  if (!last || (last.type !== 'text' && last.type !== 'markdown'))
    return { blocks, label: '' };
  const match = STOPPED.exec(last.text);
  if (!match) return { blocks, label: '' };
  const text = last.text.slice(0, match.index);
  return {
    blocks: text.trim()
      ? [...blocks.slice(0, -1), { ...last, text }]
      : blocks.slice(0, -1),
    label: match[1],
  };
}

function visibleText(blocks: TranscriptRow['blocks']) {
  return blocks.map(publicBlockText).filter(Boolean).join('\n');
}

/** Why a workflow run didn't finish, without repeating the heading. */
function runFailureDetail(notice: string) {
  return notice.replace(/^The run didn't finish[.:]?\s*/, '');
}

/**
 * A message that isn't the person's, as one line like a turn's activity: who
 * it came from, and the whole message once opened. Never their bubble.
 */
function MessageStub({
  icon: Icon,
  title,
  name,
  note,
  blocks,
  messageId,
  rowId,
}: {
  icon: LucideIcon;
  title: ReactNode;
  /** What the button that opens it is called. */
  name: string;
  note: string;
  blocks: TranscriptRow['blocks'];
  messageId?: string;
  rowId?: string;
}) {
  const { platform } = useRuntime();
  const [open, setOpen] = useState(false);
  const body = useId();
  return (
    <div
      className="activity-row message-stub"
      role="note"
      data-note={note}
      data-message-id={messageId}
      data-row-id={rowId}
    >
      <div className="activity-summary">
        <span className="activity-summary-icon" aria-hidden>
          <Icon />
        </span>
        <span className="activity-summary-text">{title}</span>
        {/* Covers the line, so a press anywhere but the link opens it. */}
        <button
          type="button"
          className="message-stub-toggle"
          aria-label={name}
          aria-expanded={open}
          aria-controls={open ? body : undefined}
          onClick={() => setOpen(!open)}
        >
          <ChevronDown className="activity-chevron" aria-hidden />
        </button>
      </div>
      {open && (
        <div id={body} className="message-stub-body message-text">
          <TranscriptBlocks
            blocks={blocks}
            copyText={async (value) =>
              (await platform.writeClipboard(value)).status === 'ok'
            }
          />
        </div>
      )}
    </div>
  );
}

/** A message or a reply from another chat (5.3.1 C), its name opening it. */
function LinkedNote({
  from,
  kind,
  ...rest
}: {
  from: { id: string; title: string };
  kind: 'message' | 'reply';
  blocks: TranscriptRow['blocks'];
  messageId?: string;
  rowId?: string;
}) {
  const what = kind === 'reply' ? 'Reply' : 'Message';
  return (
    <MessageStub
      {...rest}
      icon={MessageSquareShare}
      note="linked"
      name={`${what} from ${from.title}`}
      title={
        <>
          Received a {what.toLowerCase()} from{' '}
          <Link to={`/conversations/${encodeURIComponent(from.id)}`}>
            {from.title}
          </Link>
        </>
      }
    />
  );
}

/** More than a few lines: it shows as a stub instead of in full. */
function isLong(text: string) {
  return text.length > 280 || text.split('\n').length > 4;
}

/** What a refused fork says under its control (B5). */
function forkFailure(cause: unknown) {
  const error = clientError(cause);
  return error.code === 'generation_active'
    ? "Couldn't fork: the conversation is busy. Try when the reply ends."
    : `Couldn't fork: ${error.message}`;
}

/**
 * Edit and resend (B5): the person's message as an editable field, in place.
 * Send continues in a new conversation with everything before the message;
 * this conversation stays as it is. Enter sends, Escape cancels.
 */
function MessageEditor({
  initial,
  files,
  onSend,
  onCancel,
}: {
  initial: string;
  files: string[];
  onSend: (text: string) => Promise<void>;
  onCancel: () => void;
}) {
  const [text, setText] = useState(initial);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const field = useRef<HTMLTextAreaElement>(null);
  const touchFirst = useTouchFirst();
  useEffect(() => {
    const node = field.current;
    if (!node) return;
    node.focus();
    node.setSelectionRange(node.value.length, node.value.length);
  }, []);
  async function send() {
    if (!text.trim() || sending) return;
    setSending(true);
    setError('');
    try {
      await onSend(text);
    } catch (cause) {
      setError(forkFailure(cause));
      setSending(false);
    }
  }
  return (
    <form
      className="message-edit"
      aria-busy={sending}
      onSubmit={(event) => {
        event.preventDefault();
        void send();
      }}
    >
      <textarea
        ref={field}
        className="input"
        aria-label="Edit your message"
        maxLength={200000}
        rows={Math.min(8, Math.max(2, text.split('\n').length))}
        value={text}
        disabled={sending}
        onChange={(event) => setText(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') {
            event.preventDefault();
            event.stopPropagation();
            onCancel();
          } else if (
            event.key === 'Enter' &&
            !touchFirst &&
            !event.shiftKey &&
            !event.metaKey &&
            !event.ctrlKey &&
            !event.nativeEvent.isComposing
          ) {
            event.preventDefault();
            void send();
          }
        }}
      />
      <div className="message-edit-footer">
        <small className="message-edit-hint">
          {files.length
            ? `Sends in a new conversation, with ${files.join(', ')}. This one stays as it is.`
            : 'Sends in a new conversation. This one stays as it is.'}
        </small>
        <div className="message-edit-actions">
          <IconButton
            size="sm"
            label="Cancel"
            disabled={sending}
            onClick={onCancel}
          >
            <X size={15} aria-hidden />
          </IconButton>
          <IconButton
            size="sm"
            type="submit"
            variant="primary"
            label="Send in a new conversation"
            disabled={sending || !text.trim()}
          >
            {sending ? (
              <LoaderCircle size={15} className="spin" aria-hidden />
            ) : (
              <SendHorizontal size={15} aria-hidden />
            )}
          </IconButton>
        </div>
      </div>
      {error && (
        <p role="alert" className="message-error">
          {error}
        </p>
      )}
    </form>
  );
}

/**
 * One transcript row. User turns are right-aligned bubbles; assistant turns
 * are unlabeled prose with their tool activity, embeds and generated media.
 * Actions (copy, read aloud, retry, edit) sit in a quiet bar under the turn.
 */
export const TranscriptMessage = memo(function TranscriptMessage({
  row,
  conversationId,
  traces,
  embeds = NO_BLOCKS,
  media = NO_MEDIA,
  cards = NO_CARDS,
  working,
  agents = NO_AGENTS,
  turnStart = false,
  latest = false,
  reasonBelow = false,
  computer,
  held,
  offerBrowser = false,
  firstAnswer,
  streaming = false,
  onRetry,
  onEditResend,
  editAsked = false,
  onEditShown,
  onFork,
  onRecover,
  toolbar = true,
  pressOnly = false,
  usedTools = false,
  copyText,
  children,
}: {
  row: TranscriptRow;
  conversationId: string | null;
  /** Tool activity for this turn (its own traces plus folded neighbours). */
  traces?: TranscriptTraceGroup[];
  /** Charts produced by this row's folded tool results (B4). */
  embeds?: TranscriptRow['blocks'];
  /** Generated media, rendered once here (B22). */
  media?: GeneratedMedia[];
  /** A design or code folder the turn created, a connection it needs. */
  cards?: TranscriptCard[];
  /** What the turn made on the way (finals first), folded under its steps. */
  working?: WorkingFiles;
  /** Agents the turn started, shown as live stubs (B241). */
  agents?: TracedAgent[];
  /** This row begins a speaker's turn: it carries their marker (B271). */
  turnStart?: boolean;
  /** The newest assistant turn keeps its actions visible. */
  latest?: boolean;
  /** A card under the chat says why this workflow run stopped. */
  reasonBelow?: boolean;
  /** What computer use is doing now, for a computer step in progress. */
  computer?: string;
  /** What holds this row's turn, for a step of it that still waits. */
  held?: HeldTurn;
  /** This turn used Row-Bot's browser: its last activity row offers the pane (U16). */
  offerBrowser?: boolean;
  /** Its steps check a finished job: the answer from before them. */
  firstAnswer?: string;
  /** Text is still arriving for this row. */
  streaming?: boolean;
  onRetry?: () => void;
  /** Edit and resend (B5): a new conversation from before this message of the person's, sent the new text. */
  onEditResend?: (messageId: string, text: string) => Promise<void>;
  /** A notice under the chat asks for this message's editor, once. */
  editAsked?: boolean;
  onEditShown?: () => void;
  /** Fork from here (B5): a new conversation from the end of this reply's turn. */
  onFork?: (messageId: string) => Promise<void>;
  /** Next steps for a runtime error row (switch model, providers, new chat). */
  onRecover?: (action: RecoveryAction) => void;
  /** Actions show once per turn: on user rows and at an assistant turn's end. */
  toolbar?: boolean;
  /**
   * A phone's older message (D14): no icon row; a long-press, a right-click
   * or the context-menu key opens the same actions as a sheet.
   */
  pressOnly?: boolean;
  /** What Copy copies: the whole assistant turn at its last row. */
  copyText?: string;
  /** This row ends an assistant turn that used tools: it can be saved as a skill (C1). */
  usedTools?: boolean;
  children?: ReactNode;
}) {
  const { controller, platform } = useRuntime();
  // Teach Row-Bot, while Learning (preview) is on and uses this chat.
  const teach = useTeach();
  // Save as a skill (C1), in the person's own chats.
  const skillOffers = useSkillOffers();
  const [expanded, setExpanded] = useState('');
  const [cursor, setCursor] = useState<string | undefined>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState(false);
  const [asJson, setAsJson] = useState(false);
  const [readFailure, setReadFailure] = useState<ClientError | null>(null);
  const [editing, setEditing] = useState(false);
  const [forking, setForking] = useState(false);
  const [previous, setPrevious] = useState<Array<string | undefined>>([]);
  const pageStart = useRef<string | undefined>(undefined);
  const speechOwner = `${conversationId}:${row.id}`;
  // Read aloud speaks with the Voice settings' speech output (Kokoro). It
  // stays visible while that voice isn't installed, and says so (U28).
  const reading = useReading(speechOwner);
  const speaking = reading !== 'idle';
  const readiness = useReadAloudReadiness(controller);
  const voiceMissing = readiness === 'kokoro_model_missing';
  const author =
    row.role === 'user'
      ? 'You'
      : row.role === 'assistant'
        ? 'Row-Bot'
        : 'Tool result';
  const stop = stoppedMarker(keptOutShort(row));
  const shown = stop.blocks;
  const drawn =
    row.role === 'assistant' && shown.some((block) => block.type === 'surface');
  const text = expanded || visibleText(shown);
  const failure =
    row.role === 'assistant' && !expanded ? turnError(text) : null;
  useEffect(() => {
    if (!copied) return;
    const timer = window.setTimeout(() => setCopied(false), 1600);
    return () => window.clearTimeout(timer);
  }, [copied]);
  useEffect(() => () => stopReading(speechOwner), [speechOwner]);
  async function copy() {
    try {
      const result = await platform.writeClipboard(
        chatLinksAsWords(copyText || text, controller, conversationId),
      );
      if (result.status !== 'ok') {
        setCopied(false);
        setError(copyUnavailableMessage());
        return;
      }
      setCopied(true);
      setError('');
    } catch {
      setCopied(false);
      setError('The visible message could not be copied.');
    }
  }
  async function copyCode(value: string) {
    try {
      return (await platform.writeClipboard(value)).status === 'ok';
    } catch {
      return false;
    }
  }
  function readAloud() {
    if (speaking) {
      stopReading(speechOwner);
      return;
    }
    setReadFailure(null);
    const message = row.message_id;
    if (!conversationId || !message) {
      setReadFailure(clientError({ code: 'not_found' }));
      return;
    }
    startReading(speechOwner, (part, signal) =>
      controller.readAloud(conversationId, message, part, signal),
    ).then(
      () => noteReadAloud(controller, 'available'),
      (cause: unknown) => {
        const failure =
          cause instanceof Error && cause.message === 'audio_playback_failed'
            ? {
                code: cause.message,
                message: "This browser couldn't play the reply.",
                recovery: 'retry' as const,
              }
            : clientError(cause);
        if (failure.code === 'kokoro_model_missing')
          noteReadAloud(controller, failure.code);
        setReadFailure(failure);
      },
    );
  }
  async function more() {
    const identity = conversationId;
    if (!identity || !row.content_ref) return;
    setBusy(true);
    try {
      const page = await controller.messageText(
        identity,
        row.content_ref,
        cursor,
      );
      if (controller.getSnapshot().selectedConversationId !== identity) return;
      if (expanded)
        setPrevious((pages) => [...pages, pageStart.current].slice(-100));
      pageStart.current = cursor;
      setExpanded(
        new TextDecoder().decode(
          Uint8Array.from(atob(page.data), (c) => c.charCodeAt(0)),
        ),
      );
      setCursor(page.next_cursor ?? undefined);
      setError('');
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }
  // A step that only used a tool saves empty words: nothing to show for them.
  const hasText =
    Boolean(expanded) ||
    shown.some(
      (block) =>
        (block.type !== 'text' && block.type !== 'markdown') ||
        Boolean(publicBlockText(block).trim()),
    );
  const hasActivity =
    Boolean(traces?.length || firstAnswer) && Boolean(conversationId);
  const actionable =
    toolbar && (hasText || Boolean(copyText)) && !streaming && !editing;
  const messageId = row.message_id ?? '';
  const canEdit = row.role === 'user' && Boolean(onEditResend && messageId);
  const openAskedEditor = useEffectEvent(() => {
    if (canEdit) setEditing(true);
    onEditShown?.();
  });
  useEffect(() => {
    if (editAsked) openAskedEditor();
  }, [editAsked]);
  const canFork = row.role === 'assistant' && Boolean(onFork && messageId);
  const canSaveSkill =
    row.role === 'assistant' &&
    usedTools &&
    Boolean(skillOffers && messageId) &&
    !failure;
  const skillOffer = canSaveSkill ? skillOffers?.offer(messageId) : undefined;
  const savedSkill =
    skillOffer?.status === 'saved' ? skillOffer.skill_id : null;
  const saveSkill = () =>
    savedSkill
      ? skillOffers?.openSkill(savedSkill)
      : skillOffers?.save(messageId);
  const saveSkillLabel = savedSkill
    ? `Saved as a skill: ${skillOffer?.draft?.display_name || skillOffer?.task_name || savedSkill}`
    : skillOffer?.status === 'drafted'
      ? 'Open skill draft'
      : 'Save as skill';
  const files = shown.flatMap((block) =>
    block.type === 'attachment' ? [block.name] : [],
  );
  async function fork() {
    if (!onFork || forking) return;
    setForking(true);
    setError('');
    try {
      await onFork(messageId);
    } catch (cause) {
      setError(forkFailure(cause));
    } finally {
      setForking(false);
    }
  }
  // A finger resting on a message opens its actions as a sheet (D10); its
  // text is selectable again once Select text is chosen.
  const article = useRef<HTMLElement>(null);
  const [pressed, setPressed] = useState(false);
  const [selecting, setSelecting] = useState(false);
  useLongPress(
    article,
    () => {
      setSelecting(false);
      setPressed(true);
    },
    actionable,
  );
  function selectText() {
    setSelecting(true);
    requestAnimationFrame(() => {
      const node = article.current?.querySelector('.message-text');
      const selection = window.getSelection();
      if (!node || !selection) return;
      const range = document.createRange();
      range.selectNodeContents(node);
      selection.removeAllRanges();
      selection.addRange(range);
    });
  }
  // The toolbar's actions with its icons, so the sheet reads the same.
  const pressActions: MenuAction[] = [
    {
      label: 'Copy message',
      icon: <Copy size={16} />,
      onSelect: () => void copy(),
    },
    ...(hasText
      ? [
          {
            label: 'Select text',
            icon: <TextCursor size={16} />,
            onSelect: () => {},
            afterClose: selectText,
          },
        ]
      : []),
    ...(row.role === 'assistant'
      ? [
          {
            label: speaking
              ? 'Stop reading'
              : voiceMissing
                ? 'Read aloud · needs the Kokoro voice'
                : 'Read aloud',
            icon: speaking ? <VolumeX size={16} /> : <Volume2 size={16} />,
            onSelect: readAloud,
          },
        ]
      : []),
    ...(row.role === 'assistant' && onRetry
      ? [{ label: 'Retry', icon: <RotateCcw size={16} />, onSelect: onRetry }]
      : []),
    ...(canFork
      ? [
          {
            label: 'Fork from here',
            icon: <GitBranch size={16} />,
            onSelect: () => void fork(),
          },
        ]
      : []),
    ...(canSaveSkill
      ? [
          {
            label: saveSkillLabel,
            icon: savedSkill ? (
              <BookmarkCheck size={16} />
            ) : (
              <BookmarkPlus size={16} />
            ),
            onSelect: saveSkill,
          },
        ]
      : []),
    ...(row.role === 'assistant' && teach && row.message_id
      ? [
          {
            label: 'Teach Row-Bot',
            icon: <GraduationCap size={16} />,
            onSelect: () => teach({ messageId: row.message_id ?? '' }),
          },
        ]
      : []),
    ...(canEdit
      ? [
          {
            label: 'Edit and resend',
            icon: <Pencil size={16} />,
            onSelect: () => setEditing(true),
          },
        ]
      : []),
  ];
  if (row.note === 'continuation')
    // A server-started step: a goal's next turn, work continuing in a design
    // or code folder the assistant just created, or a workflow run's line,
    // with what other conversations left for that run and, when the run
    // didn't finish, why.
    return (
      <>
        <div
          className="transcript-note"
          role="note"
          data-message-id={row.message_id ?? row.id}
          data-row-id={row.id}
        >
          <Repeat2 aria-hidden />
          <span>{visibleText(shown)}</span>
        </div>
        {row.held?.map((item, index) => (
          <LinkedNote
            key={`${item.id}:${index}`}
            from={item}
            kind="message"
            blocks={[{ id: item.id, type: 'markdown', text: item.text }]}
          />
        ))}
        {row.run_retry ? (
          <div className="transcript-note" role="note" data-note="run_retry">
            <RefreshCw aria-hidden />
            <span>
              <strong>{row.run_retry.split(': ', 1)[0]}</strong>
              {row.run_retry.includes(': ') ? (
                <span className="transcript-note-body">
                  {row.run_retry.slice(row.run_retry.indexOf(': ') + 2)}
                </span>
              ) : null}
            </span>
          </div>
        ) : null}
        {row.run_failure ? (
          <div
            className="transcript-note transcript-note-failure"
            role="note"
            data-note="run_failure"
          >
            <TriangleAlert aria-hidden />
            <span>
              <strong>The run didn't finish</strong>
              {!reasonBelow && runFailureDetail(row.run_failure) ? (
                <span className="transcript-note-body">
                  {runFailureDetail(row.run_failure)}
                </span>
              ) : null}
            </span>
          </div>
        ) : null}
      </>
    );
  if (row.note === 'watch')
    // A watch that ran out (B4): Row-Bot's own quiet line, with no model
    // turn behind it.
    return (
      <div
        className="transcript-note"
        role="note"
        data-note="watch"
        data-message-id={row.message_id ?? row.id}
        data-row-id={row.id}
      >
        <Eye aria-hidden />
        <span>{visibleText(shown)}</span>
      </div>
    );
  if (row.note === 'personal_model_fallback' || row.note === 'backup_model')
    // Learning (preview): the person's personal model got stuck on this turn
    // and their main model finished it; or the backup model took over a turn
    // the main model couldn't answer (#140). A quiet line, like a continuation.
    return (
      <div
        className="transcript-note"
        role="note"
        data-note={row.note}
        data-message-id={row.message_id ?? row.id}
        data-row-id={row.id}
      >
        <Cpu aria-hidden />
        <span>{visibleText(shown)}</span>
      </div>
    );
  if (row.note === 'linked' && row.linked_from)
    return (
      <LinkedNote
        from={row.linked_from}
        kind={row.linked_from.kind ?? 'message'}
        blocks={shown}
        messageId={row.message_id ?? row.id}
        rowId={row.id}
      />
    );
  if (row.note === 'agent_task' || row.note === 'agent_guidance') {
    // A delegated agent's thread: what the parent asked it to do, never its
    // internal handoff prompt as the person's bubble (B167).
    const title =
      row.note === 'agent_task'
        ? 'Task from the parent conversation'
        : 'Message from the parent conversation';
    const words = visibleText(shown);
    if (isLong(words))
      return (
        <MessageStub
          icon={CornerDownRight}
          title={title}
          name={title}
          note={row.note}
          blocks={shown}
          messageId={row.message_id ?? row.id}
          rowId={row.id}
        />
      );
    return (
      <div
        className="transcript-note"
        role="note"
        data-note={row.note}
        data-message-id={row.message_id ?? row.id}
        data-row-id={row.id}
      >
        <CornerDownRight aria-hidden />
        <span>
          <strong>{title}</strong>
          <span className="transcript-note-body">{words}</span>
        </span>
      </div>
    );
  }
  return (
    <article
      ref={article}
      className={`message message-${row.role}`}
      aria-label={`${author} message`}
      data-selecting={selecting ? 'true' : undefined}
      data-message-id={row.message_id ?? row.id}
      data-row-id={row.id}
      data-latest={latest ? 'true' : undefined}
      data-streaming={streaming ? 'true' : undefined}
      data-empty={hasText ? undefined : 'true'}
      tabIndex={-1}
      onContextMenu={
        pressOnly && actionable
          ? (event) => {
              // Text the person selected keeps the browser's own menu.
              if (selecting || window.getSelection()?.toString()) return;
              event.preventDefault();
              setPressed(true);
            }
          : undefined
      }
    >
      {turnStart && row.role !== 'tool' && <TurnMarker role={row.role} />}
      <div className="transcript-content">
        {row.note === 'page' && (
          // The person's Send under a page (N5): their decisions there, in words.
          <small className="message-source">
            <LayoutTemplate size={14} aria-hidden />
            Sent from a page
          </small>
        )}
        {row.note === 'keep_going' && (
          // The person's message with ∞ on: Row-Bot goes on with it until it's done (5.6 K1).
          <small className="message-source">
            <KeepGoingIcon size={14} aria-hidden />
            Keep going
          </small>
        )}
        {row.note === 'surface' && (
          // A press on a button of an interface Row-Bot drew: the button's words and what it sent.
          <small className="message-source">
            <MousePointerClick size={14} aria-hidden />
            Pressed in an interface
          </small>
        )}
        {row.role === 'user' && row.from_editor && (
          // Typed in an editor (row-bot mcp, E4): the person's own words, sent from there.
          <small className="message-source" data-source="editor">
            <SquareTerminal size={14} aria-hidden />
            From {row.from_editor.name}
          </small>
        )}
        {row.content_status && row.content_status !== 'inline' && (
          <small className="message-delivery-state">
            {row.content_status === 'lazy'
              ? 'Paged content'
              : 'Oversized content'}
          </small>
        )}
        {failure && (
          <div className="turn-notice" data-tone="danger">
            <TriangleAlert className="turn-notice-icon" aria-hidden />
            <div className="turn-notice-text">
              <strong>{failure.cause}</strong>
              {failure.detail && <span>{failure.detail}</span>}
            </div>
            {onRecover && (
              <div className="turn-notice-actions">
                {failure.actions
                  .filter((action) => action !== 'retry' || onRetry)
                  .map((action, index) => (
                    <Button
                      key={action}
                      variant={index === 0 ? 'secondary' : 'ghost'}
                      onClick={() =>
                        action === 'retry' ? onRetry?.() : onRecover(action)
                      }
                    >
                      {RECOVERY_LABELS[action]}
                    </Button>
                  ))}
              </div>
            )}
          </div>
        )}
        {editing && onEditResend ? (
          <MessageEditor
            initial={shown
              .filter((block) => block.type !== 'attachment')
              .map(publicBlockText)
              .filter(Boolean)
              .join('\n')}
            files={files}
            onCancel={() => setEditing(false)}
            onSend={async (value) => {
              await onEditResend(messageId, value);
              setEditing(false);
            }}
          />
        ) : null}
        {hasText && !failure && !editing && (
          <div
            className="message-text"
            data-paged={expanded ? 'true' : undefined}
          >
            {/* A page is an arbitrary text/plain slice of a large message: it
                can cut through Markdown, so it is shown exactly as sent. */}
            {expanded || (
              <TranscriptBlocks
                blocks={
                  row.kept_out?.length
                    ? stoppedMarker(keptOutShort(row, true)).blocks
                    : shown
                }
                copyText={copyCode}
                conversationId={conversationId ?? undefined}
                messageId={row.message_id ?? undefined}
                surfacesAsJson={asJson}
              />
            )}
          </div>
        )}
        {hasActivity && (
          <TranscriptTrace
            conversation={conversationId!}
            groups={traces ?? NO_TRACES}
            computer={computer}
            held={held}
            offerBrowser={offerBrowser}
            check={
              firstAnswer
                ? { id: row.message_id ?? row.id, answer: firstAnswer }
                : undefined
            }
          />
        )}
        {working && (
          <WorkingFilesRow working={working} conversation={conversationId} />
        )}
        <AgentStubs agents={agents} />
        {!!embeds.length && (
          <div className="message-embeds">
            <TranscriptBlocks blocks={embeds} copyText={copyCode} />
          </div>
        )}
        <TranscriptCards cards={cards} conversation={conversationId} />
        <MessageMedia media={media} />
        {stop.label && (
          <span className="turn-chip" data-tone="neutral">
            <CircleStop aria-hidden />
            {stop.label}
          </span>
        )}
        {row.answered_by === 'personal_model' && hasText && !failure && (
          // Learning (preview): a quiet line, never a badge on the reply.
          <span
            className="turn-chip"
            data-tone="neutral"
            data-kind="personal-model"
          >
            <Cpu aria-hidden />
            Answered by your personal model
          </span>
        )}
        {row.used_lesson && hasText && !failure && (
          // Learning (preview): its turn recalled a lesson in use; quiet, never a badge.
          <span className="turn-chip" data-tone="neutral" data-kind="lesson">
            <BookOpen aria-hidden />
            Used a lesson
          </span>
        )}
        {!!row.used_memories &&
          hasText &&
          !failure &&
          conversationId &&
          row.message_id && (
            <UsedMemories
              count={row.used_memories}
              all={row.used_memories_all}
              conversation={conversationId}
              messageId={row.message_id}
            />
          )}
        {row.cut_short && (
          // The provider stopped this reply at its output token limit.
          <span
            className="turn-chip"
            data-tone="neutral"
            data-kind="cut-short"
            title="Ask to continue, or for a shorter answer."
          >
            <Scissors aria-hidden />
            Cut short by the output limit
          </span>
        )}
        {row.role === 'user' &&
          row.kept_out?.map((item) => (
            <KeptOutChip key={item.provider_id || 'key'} item={item} />
          ))}
        {children}
        {row.approval_id && (
          // A delegated agent asked its parent for a go-ahead (B162).
          <ApprovalCard id={row.approval_id} notice />
        )}
        {((row.content_status === 'lazy' && (!expanded || cursor)) ||
          previous.length > 0) && (
          <div className="message-actions">
            {row.content_status === 'lazy' && (!expanded || cursor) && (
              <Button
                variant="ghost"
                onClick={() => void more()}
                disabled={busy}
              >
                {cursor ? 'Load next content page' : 'Load message content'}
              </Button>
            )}
            {!!previous.length && (
              <Button
                variant="ghost"
                onClick={() => {
                  const start = previous.at(-1);
                  setPrevious((pages) => pages.slice(0, -1));
                  setExpanded('');
                  setCursor(start);
                  setCopied(false);
                }}
              >
                Previous message portion
              </Button>
            )}
          </div>
        )}
        {actionable && !pressOnly && (
          <div
            className="message-toolbar"
            role="toolbar"
            aria-label={`${author} message actions`}
          >
            <IconButton
              size="sm"
              label={copied ? 'Copied message' : 'Copy message'}
              onClick={() => void copy()}
            >
              <CopyGlyph copied={copied} />
            </IconButton>
            {drawn && (
              // The drawn interface's JSON, on the person's tap rather than a guess from their words (F22).
              <IconButton
                size="sm"
                label={asJson ? 'Show the drawing' : 'Show the JSON'}
                pressed={asJson}
                onClick={() => setAsJson((value) => !value)}
              >
                <Braces size={15} aria-hidden />
              </IconButton>
            )}
            {row.role === 'assistant' && (
              <IconButton
                size="sm"
                label={speaking ? 'Stop reading' : 'Read aloud'}
                title={
                  voiceMissing && !speaking
                    ? 'Read aloud needs the Kokoro voice'
                    : undefined
                }
                pressed={speaking}
                aria-busy={reading === 'loading' || undefined}
                data-unavailable={voiceMissing ? 'true' : undefined}
                onClick={readAloud}
              >
                {speaking ? (
                  <VolumeX size={15} aria-hidden />
                ) : (
                  <Volume2 size={15} aria-hidden />
                )}
              </IconButton>
            )}
            {row.role === 'assistant' && onRetry && (
              <IconButton
                size="sm"
                label="Retry"
                title="Send your previous message again"
                onClick={onRetry}
              >
                <RotateCcw size={15} aria-hidden />
              </IconButton>
            )}
            {canFork && (
              <IconButton
                size="sm"
                label="Fork from here"
                title="Continue from this reply in a new conversation"
                disabled={forking}
                onClick={() => void fork()}
              >
                {forking ? (
                  <LoaderCircle size={15} className="spin" aria-hidden />
                ) : (
                  <GitBranch size={15} aria-hidden />
                )}
              </IconButton>
            )}
            {canSaveSkill && (
              <IconButton
                size="sm"
                label={saveSkillLabel}
                title={
                  savedSkill
                    ? 'Open it in Settings › Skills'
                    : 'Save how Row-Bot did this as a skill it can reuse'
                }
                data-skill-offer={skillOffer?.status}
                onClick={saveSkill}
              >
                {savedSkill ? (
                  <BookmarkCheck size={15} aria-hidden />
                ) : (
                  <BookmarkPlus size={15} aria-hidden />
                )}
              </IconButton>
            )}
            {row.role === 'assistant' && teach && row.message_id && (
              <IconButton
                size="sm"
                label="Teach Row-Bot"
                onClick={() => teach({ messageId: row.message_id ?? '' })}
              >
                <GraduationCap size={15} aria-hidden />
              </IconButton>
            )}
            {canEdit && (
              <IconButton
                size="sm"
                label="Edit and resend"
                title="Edit this message and continue in a new conversation; this one stays as it is"
                onClick={() => setEditing(true)}
              >
                <Pencil size={15} aria-hidden />
              </IconButton>
            )}
          </div>
        )}
        {actionable && latest && skillOffer && (
          <SkillOfferHint offer={skillOffer} />
        )}
        {actionable && (
          // Opened by a long-press on the message (or a right-click on a
          // phone's older one); out of the tab order, since the toolbar's
          // buttons are the same actions.
          <Menu
            label="More for this message"
            iconOnly
            variant="ghost"
            className="message-press-menu"
            tabIndex={-1}
            open={pressed}
            onOpenChange={setPressed}
            actions={pressActions}
          >
            <MoreHorizontal size={15} aria-hidden />
          </Menu>
        )}
        {copied && (
          <small role="status" className="visually-hidden">
            Visible message copied.
          </small>
        )}
        {error && (
          <p role="alert" className="message-error">
            {error}
          </p>
        )}
        {readFailure &&
          (readFailure.code === 'kokoro_model_missing' ? (
            // A voice still to install is a setup step, not an error.
            <p role="status" className="message-fix-line">
              <span className="status-indicator" data-tone="warning">
                <span className="status-indicator-dot" aria-hidden />
                <span>{readFailure.message}</span>
              </span>
              {readFailure.action?.kind === 'open_setting' && (
                <ErrorFix action={readFailure.action} />
              )}
            </p>
          ) : (
            <p role="alert" className="message-error message-fix-line">
              <span>{readFailure.message}</span>
              {readFailure.action?.kind === 'open_setting' && (
                <ErrorFix action={readFailure.action} />
              )}
            </p>
          ))}
      </div>
    </article>
  );
});
