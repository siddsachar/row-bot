import { createContext, useContext, useEffect, useRef, useState } from 'react';
import {
  FolderCode,
  Layers,
  Link2,
  MessageCircleQuestion,
  MonitorCog,
  Palette,
  Settings2,
  SquareArrowOutUpRight,
  Undo2,
  X,
} from 'lucide-react';
import type {
  EventRecord,
  ResourceView,
  SettingChange,
  TraceAppRef,
  TraceQuestionAnswer,
  TranscriptTraceGroup,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { useOverlay } from '../../ui/overlays';
import { AppLink } from '../../ui/app-link';
import {
  Button,
  Disclosure,
  Hint,
  IconButton,
  Input,
} from '../../ui/primitives';
import { useOptionalRuntime } from '../../runtime';
import ChatConnect from '../apps/ChatConnect';
import { ComputerUseSetupCard } from '../settings/ComputerUseSetupLater';
import AppViewFrame from '../apps/AppViewFrame';
import { ProcessCard } from './BackgroundProcess';
import { DeletedFileCard } from './DeletedFile';
import { RecordingCard } from './RecordingCard';
import {
  RecordingIoContext,
  recordingKept,
  recordingLive,
  useRecordings,
} from './recordings';
import { VideoEditIoContext, editLive, useVideoEdits } from './video-edits';
import { VideoEditCard } from './VideoEditCard';
import { DeliveryCard } from './DeliveryCard';
import { SandboxCard, SandboxReplyCard } from './SandboxCard';
import { SandboxJobCard } from './SandboxJobCard';
import { SandboxPrepareOffer } from './SandboxPrepare';
import { PageCard } from '../pages/PageCard';
import { PinnedSurfaceCard } from './surfaces/HomeBoard';
import { VideoProjectCard } from '../video/VideoProjectCard';
import { LinkedConversationCard } from './LinkedConversationCard';
import {
  MemoryChangedCard,
  MemorySavedCard,
  type MemorySaveAction,
} from './MemorySavedCard';
import { MediaPreview } from './MediaPreview';
import type { GeneratedMedia } from './TranscriptMessage';

/**
 * Cards the assistant leaves in a turn (decision 12): a design or code folder
 * it created, with Open · Rename · Undo, a code folder the person had or
 * cloned (B277), with Open · Undo (it only leaves this conversation), a
 * Connect card for apps from Row-Bot's catalog the work needs (or, in chats
 * from before apps, an account or channel), and a background process a step
 * started, followed live (F1, F6). Each comes from its tool's reviewed
 * specialization, live from `tool.activity` and settled from the turn's
 * traces.
 */
export type TranscriptCard =
  | {
      kind: 'resource';
      resourceKind: 'design' | 'code';
      name: string;
      bindingId: string;
      resourceId: string;
      /** Brought in rather than created: Undo removes it from the chat. */
      bound?: boolean;
    }
  | {
      kind: 'connect';
      target: string;
      label: string;
      /** A model provider (`models`) opens its sheet in Settings › Models. */
      page: 'accounts' | 'channels' | 'models';
    }
  | { kind: 'apps'; apps: TraceAppRef[] }
  /** Computer use's setup steps, asked for when it isn't set up: each is the person's own click. */
  | { kind: 'computer_use'; callId: string }
  /** A finished step whose app shows a view (MCP Apps). */
  | { kind: 'view'; callId: string; app: TraceAppRef }
  /** A server, watcher or long command a step left running in the background. */
  | { kind: 'process'; processId: string }
  /** A recording of Row-Bot's browser or the screen a step started or stopped (F2). */
  | { kind: 'recording'; recordingId: string }
  /** A video edit a step started, followed or stopped (F3). */
  | {
      kind: 'video_edit';
      editId: string;
      /** Stills, not a version of a video. */ frames?: boolean;
    }
  /** Files a step sent to the person's devices or a chat app (F7). */
  | { kind: 'delivery'; deliveryId: string }
  /** Prepare sandbox, or the sandbox image's download, a step started (F18). */
  | { kind: 'sandbox_job'; jobId: string }
  /** A sandbox test run that couldn't start for want of its tools: Prepare sandbox (F18). */
  | { kind: 'sandbox_offer'; reason: string }
  /** A sandbox (a second Row-Bot, kept apart) a step made or changed: its Settings row (§5). */
  | { kind: 'row_bot_sandbox'; sandboxId: string }
  /** What a sandbox said back to a send or answer, quoted under its name (§5). */
  | { kind: 'sandbox_reply'; callId: string; name: string; reply: string }
  /** A chat's file a step deleted, with Undo for ten minutes (5.6). */
  | { kind: 'deleted_file'; holdId: string; title: string }
  /** A page a step made or changed, with Open (N5). */
  | { kind: 'page'; pageId: string }
  /** An interface pinned to Home that board_show named: shown live, as on Home (generative UI). */
  | { kind: 'pinned_surface'; pinId: string }
  /**
   * A video project a step made or changed, with Open (5.3.1 B3). Beside its
   * final (R13) the reply already plays the video: the card is the way back
   * into the storyboard, without a second player.
   */
  | { kind: 'video_project'; projectId: string; besideFinal?: true }
  /** A conversation this one started or proposed, followed by its link (5.3.1 C). */
  | { kind: 'linked'; linkId: string; title: string }
  /** A setting Row-Bot changed, with Undo (its result message) and its row. */
  | {
      kind: 'setting';
      callId: string;
      messageId: string;
      change: SettingChange;
    }
  /** A memory a save step saved: Remembered, with Edit and (for a new one) Undo (G1). */
  | {
      kind: 'memory';
      callId: string;
      messageId: string;
      memoryId: string;
      subject: string;
      action: MemorySaveAction;
    }
  /** A memory an update step rewrote: only what it changed unasked, if anything (U92). */
  | { kind: 'memory_change'; callId: string; memoryId: string; subject: string }
  /** Row-Bot's question, answered (or skipped), collapsed to what was chosen (N4). */
  | {
      kind: 'answer';
      callId: string;
      outcome: 'answered' | 'skipped' | 'timed_out';
      answers: TraceQuestionAnswer[];
    };

type Specialization = NonNullable<
  TranscriptTraceGroup['items'][number]['specialization']
>;

export function cardOf(
  value: Specialization | null | undefined,
  callId = '',
  messageId = '',
) {
  if (!value) return null;
  if (value.kind === 'memory_saved' && value.memory_id && value.memory_action)
    return {
      kind: 'memory',
      callId,
      messageId,
      memoryId: value.memory_id,
      subject: value.display_name ?? '',
      action: value.memory_action,
    } satisfies TranscriptCard;
  if (value.kind === 'memory_updated' && value.memory_id)
    return {
      kind: 'memory_change',
      callId,
      memoryId: value.memory_id,
      subject: value.display_name ?? '',
    } satisfies TranscriptCard;
  if (value.kind === 'setting_change' && value.setting_change)
    return {
      kind: 'setting',
      callId,
      messageId,
      change: value.setting_change,
    } satisfies TranscriptCard;
  if (
    value.kind === 'question_answered' &&
    (value.outcome === 'answered' ||
      value.outcome === 'skipped' ||
      value.outcome === 'timed_out')
  )
    return {
      kind: 'answer',
      callId,
      outcome: value.outcome,
      answers: value.answers ?? [],
    } satisfies TranscriptCard;
  if (
    (value.kind === 'resource_created' || value.kind === 'resource_bound') &&
    (value.resource_kind === 'design' || value.resource_kind === 'code') &&
    value.binding_id
  )
    return {
      kind: 'resource',
      resourceKind: value.resource_kind,
      name: value.display_name ?? '',
      bindingId: value.binding_id,
      resourceId: value.resource_id ?? '',
      ...(value.kind === 'resource_bound' ? { bound: true } : {}),
    } satisfies TranscriptCard;
  if (value.kind === 'connect_apps' && value.apps?.length)
    return { kind: 'apps', apps: value.apps } satisfies TranscriptCard;
  if (value.kind === 'computer_use_setup')
    return { kind: 'computer_use', callId } satisfies TranscriptCard;
  if (value.kind === 'background_process' && value.process_id)
    return {
      kind: 'process',
      processId: value.process_id,
    } satisfies TranscriptCard;
  if (value.kind === 'file_deleted' && value.hold_id)
    return {
      kind: 'deleted_file',
      holdId: value.hold_id,
      title: value.display_name ?? '',
    } satisfies TranscriptCard;
  if (value.kind === 'recording' && value.recording_id)
    return {
      kind: 'recording',
      recordingId: value.recording_id,
    } satisfies TranscriptCard;
  if (value.kind === 'delivery' && value.delivery_id)
    return {
      kind: 'delivery',
      deliveryId: value.delivery_id,
    } satisfies TranscriptCard;
  if (value.kind === 'sandbox_job' && value.job_id)
    return {
      kind: 'sandbox_job',
      jobId: value.job_id,
    } satisfies TranscriptCard;
  if (value.kind === 'sandbox_unprepared')
    return {
      kind: 'sandbox_offer',
      reason: value.error_code ?? '',
    } satisfies TranscriptCard;
  if (value.kind === 'page' && value.page_id)
    return { kind: 'page', pageId: value.page_id } satisfies TranscriptCard;
  if (value.kind === 'pinned_surface' && value.pin_id)
    return {
      kind: 'pinned_surface',
      pinId: value.pin_id,
    } satisfies TranscriptCard;
  if (value.kind === 'sandbox_reply' && value.display_name && value.reply)
    return {
      kind: 'sandbox_reply',
      callId,
      name: value.display_name,
      reply: value.reply,
    } satisfies TranscriptCard;
  if (value.kind === 'row_bot_sandbox' && value.sandbox_id)
    return {
      kind: 'row_bot_sandbox',
      sandboxId: value.sandbox_id,
    } satisfies TranscriptCard;
  if (value.kind === 'video_project' && value.project_id)
    return {
      kind: 'video_project',
      projectId: value.project_id,
    } satisfies TranscriptCard;
  if (value.kind === 'linked_conversation' && value.link_id)
    return {
      kind: 'linked',
      linkId: value.link_id,
      title: value.display_name ?? '',
    } satisfies TranscriptCard;
  if (value.kind === 'video_edit' && value.edit_id)
    return {
      kind: 'video_edit',
      editId: value.edit_id,
      ...(value.media_kind === 'frames' ? { frames: true } : {}),
    } satisfies TranscriptCard;
  if (
    value.kind === 'setup_needed' &&
    (value.settings_page === 'accounts' ||
      value.settings_page === 'channels' ||
      value.settings_page === 'models')
  )
    return {
      kind: 'connect',
      target: value.setup_target ?? '',
      label: value.display_name ?? '',
      page: value.settings_page,
    } satisfies TranscriptCard;
  return null;
}

export function cardKey(card: TranscriptCard) {
  if (card.kind === 'setting') return `setting:${card.callId}`;
  if (card.kind === 'memory') return `memory:${card.callId}`;
  if (card.kind === 'memory_change') return `memory_change:${card.callId}`;
  if (card.kind === 'deleted_file') return `deleted_file:${card.holdId}`;
  if (card.kind === 'computer_use') return `computer_use:${card.callId}`;
  return card.kind === 'resource'
    ? `resource:${card.bindingId}`
    : card.kind === 'apps'
      ? `apps:${card.apps.map((app) => app.item_id).join(',')}`
      : card.kind === 'view'
        ? `view:${card.callId}`
        : card.kind === 'process'
          ? `process:${card.processId}`
          : card.kind === 'recording'
            ? `recording:${card.recordingId}`
            : card.kind === 'video_edit'
              ? `video_edit:${card.editId}`
              : card.kind === 'delivery'
                ? `delivery:${card.deliveryId}`
                : card.kind === 'answer'
                  ? `answer:${card.callId}`
                  : card.kind === 'page'
                    ? `page:${card.pageId}`
                    : card.kind === 'pinned_surface'
                      ? `pinned_surface:${card.pinId}`
                      : card.kind === 'video_project'
                        ? `video_project:${card.projectId}`
                        : card.kind === 'linked'
                          ? `linked:${card.linkId}`
                          : card.kind === 'sandbox_job'
                            ? `sandbox_job:${card.jobId}`
                            : card.kind === 'sandbox_offer'
                              ? 'sandbox_offer'
                              : card.kind === 'row_bot_sandbox'
                                ? `row_bot_sandbox:${card.sandboxId}`
                                : card.kind === 'sandbox_reply'
                                  ? `sandbox_reply:${card.callId}`
                                  : `connect:${card.target}`;
}

export function tracedCards(groups: TranscriptTraceGroup[]): TranscriptCard[] {
  const seen = new Set<string>();
  const cards: TranscriptCard[] = [];
  for (const group of groups)
    for (const item of group.items) {
      const card: TranscriptCard | null =
        item.app?.view && item.status === 'succeeded'
          ? { kind: 'view', callId: item.call_id, app: item.app }
          : cardOf(item.specialization, item.call_id, item.result_message_id);
      if (!card || seen.has(cardKey(card))) continue;
      seen.add(cardKey(card));
      cards.push(card);
    }
  // A step that went on to prepare the sandbox needs no offer to (F18).
  return cards.some((card) => card.kind === 'sandbox_job')
    ? cards.filter((card) => card.kind !== 'sandbox_offer')
    : cards;
}

/** Cards announced live that no settled row shows yet. */
export function liveCards(
  activity: readonly EventRecord[],
  settled: ReadonlySet<string>,
): TranscriptCard[] {
  const seen = new Set<string>();
  const cards: TranscriptCard[] = [];
  for (const record of activity) {
    if (record.event.type !== 'tool.activity') continue;
    const card = cardOf(
      record.event.payload.specialization,
      record.event.payload.tool_call_id,
      // A finished step names its result message: Undo on a memory it saved reads it again (G1).
      record.event.payload.state === 'tool_done'
        ? record.event.payload.message_id
        : '',
    );
    if (!card) continue;
    const key = cardKey(card);
    if (settled.has(key) || seen.has(key)) continue;
    seen.add(key);
    cards.push(card);
  }
  return cards;
}

export type CardActions = {
  resource: (bindingId: string) => ResourceView | undefined;
  open: (resource: ResourceView) => void;
  rename: (bindingId: string, name: string) => Promise<void>;
  undo: (bindingId: string) => Promise<void>;
  /** Takes a folder the person had out of this conversation; files stay. */
  remove: (bindingId: string) => Promise<void>;
  /** Opens that connection's app page (cards from chats before apps). */
  connect: (page: 'accounts' | 'channels' | 'models', target: string) => void;
  /** Sends the request on in this chat once a suggested app is ready. */
  continueWith: () => void;
  /** The person's "Not now" to a provider Row-Bot asked them to connect: it carries on without it. */
  notNow: () => void;
  /** Sends the request on once the person has set computer use up from its card. */
  computerUseReady: () => void;
  /** This chat: after a restart for a Mac permission, it carries on by itself. */
  conversationId?: string;
};

export const CardActionsContext = createContext<CardActions | null>(null);

const NOUN = { design: 'design', code: 'code folder' } as const;

function ResourceCard({
  card,
  live,
}: {
  card: Extract<TranscriptCard, { kind: 'resource' }>;
  live: boolean;
}) {
  const actions = useContext(CardActionsContext);
  const overlay = useOverlay();
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const committed = useRef(false);
  const resource = actions?.resource(card.bindingId);
  const title = resource?.title || card.name;
  // A removed card keeps the last name the person saw (after a Rename too).
  const lastTitle = useRef(card.name);
  if (resource?.title) lastTitle.current = resource.title;
  const noun = NOUN[card.resourceKind];
  const Icon = card.resourceKind === 'design' ? Palette : FolderCode;
  const [verb, gone] = card.bound
    ? ['Using', 'No longer using']
    : ['Created', 'Removed'];
  async function run(work: () => Promise<void>) {
    setBusy(true);
    try {
      await work();
      setError('');
    } catch (cause) {
      setError(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }
  function commitRename() {
    if (committed.current) return;
    committed.current = true;
    const next = name.trim();
    setRenaming(false);
    if (!next || next === title || !actions) return;
    void run(() => actions.rename(card.bindingId, next));
  }
  // A live card can arrive before the conversation's resources are read
  // again; a settled one without its binding was undone or removed.
  if (!resource && !live)
    return (
      <div
        className="transcript-card"
        data-kind="resource"
        data-state="removed"
        role="group"
        aria-label={`${gone} ${noun} ${lastTitle.current}`}
      >
        <Icon className="transcript-card-icon" aria-hidden />
        <div className="transcript-card-text">
          <span>
            {gone} {noun} <strong>{lastTitle.current}</strong>
          </span>
        </div>
      </div>
    );
  return (
    <div
      className="transcript-card"
      data-kind="resource"
      role="group"
      aria-label={`${verb} ${noun} ${title}`}
    >
      <Icon className="transcript-card-icon" aria-hidden />
      <div className="transcript-card-text">
        {renaming ? (
          <Input
            autoFocus
            aria-label={`Name of the ${noun}`}
            maxLength={120}
            value={name}
            onChange={(event) => setName(event.target.value)}
            onBlur={commitRename}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                event.preventDefault();
                commitRename();
              } else if (event.key === 'Escape') {
                event.preventDefault();
                committed.current = true;
                setRenaming(false);
              }
            }}
          />
        ) : (
          <span>
            {verb} {noun} <strong>{title}</strong>
          </span>
        )}
      </div>
      <div className="transcript-card-actions">
        <Button
          disabled={busy || !resource?.available}
          onClick={() => resource && actions?.open(resource)}
        >
          Open
        </Button>
        {!card.bound && (
          <Button
            variant="ghost"
            disabled={busy || renaming || !resource}
            onClick={() => {
              committed.current = false;
              setName(title);
              setRenaming(true);
            }}
          >
            Rename
          </Button>
        )}
        <Button
          variant="ghost"
          disabled={busy || !resource}
          title={
            card.bound
              ? 'Stop using this folder in this conversation; its files stay'
              : card.resourceKind === 'design'
                ? 'Delete this design'
                : 'Delete this code folder while it is still empty; files added to it are never deleted'
          }
          onClick={(event) => {
            if (!actions) return;
            const undo = () =>
              void run(() =>
                (card.bound ? actions.remove : actions.undo)(card.bindingId),
              );
            // Undo deletes a design with whatever was made in it since, so it
            // asks first, as Delete design does.
            if (card.bound || card.resourceKind !== 'design') undo();
            else
              overlay.open({
                kind: 'alert',
                returnFocusTo: event.currentTarget,
                title: 'Delete design?',
                description: `“${title}” will be deleted for good, with its pages, saved versions and files, including changes made since it was created.`,
                confirmLabel: 'Delete design',
                onConfirm: undo,
              });
          }}
        >
          Undo
        </Button>
      </div>
      {error && (
        <p role="alert" className="transcript-card-error">
          {error}
        </p>
      )}
    </div>
  );
}

type UndoState = 'idle' | 'busy' | 'undone' | 'changed_since' | 'unavailable';

/**
 * A setting Row-Bot changed: what it is now, Undo (the person's own action:
 * nothing is asked, and it refuses if the setting changed since), and its row
 * in Settings.
 */
function SettingCard({
  card,
  conversation,
}: {
  card: Extract<TranscriptCard, { kind: 'setting' }>;
  conversation?: string | null;
}) {
  const runtime = useOptionalRuntime();
  const [state, setState] = useState<UndoState>('idle');
  const [note, setNote] = useState('');
  const { label, before, after, href, action } = card.change;
  const turnedOn = before === 'Off' && after === 'On';
  async function undo() {
    if (!runtime || !conversation || !card.messageId || state === 'busy')
      return;
    setState('busy');
    setNote('');
    try {
      const result = await runtime.controller.undoSettingChange(
        conversation,
        card.messageId,
      );
      setState(result?.status ?? 'unavailable');
      if (result && result.status !== 'undone') setNote(result.message);
    } catch (cause) {
      setState('idle');
      setNote(clientError(cause).message);
    }
  }
  const canUndo =
    Boolean(before && card.messageId && conversation && runtime) &&
    state !== 'undone';
  return (
    <div
      className="transcript-card"
      data-kind="setting"
      role="group"
      aria-label={
        state === 'undone'
          ? `Undone: ${action ? before : label}`
          : action
            ? after
            : `Changed ${label}`
      }
    >
      <Settings2 className="transcript-card-icon" aria-hidden />
      <div className="transcript-card-text">
        <span>
          {action ? (
            // An action says what it did, and what undoing it did.
            state === 'undone' ? (
              `Undone: ${before}`
            ) : (
              after
            )
          ) : state === 'undone' ? (
            <>
              Undone: <strong>{label}</strong> is back to {before}
            </>
          ) : turnedOn ? (
            <>
              Turned on <strong>{label}</strong>
            </>
          ) : (
            <>
              Changed <strong>{label}</strong> to {after}
            </>
          )}
        </span>
      </div>
      <div className="transcript-card-actions">
        {canUndo && (
          <IconButton
            size="sm"
            label={
              state === 'changed_since'
                ? 'Changed since: open Settings to change it'
                : turnedOn
                  ? 'Turn it off again'
                  : action
                    ? 'Undo'
                    : `Undo: back to ${before}`
            }
            disabled={
              state === 'busy' ||
              state === 'changed_since' ||
              state === 'unavailable'
            }
            aria-busy={state === 'busy' || undefined}
            onClick={() => void undo()}
          >
            <Undo2 size={15} aria-hidden />
          </IconButton>
        )}
        {href && (
          <Hint label="Show in Settings">
            <AppLink
              className="button ghost icon-button icon-action icon-action-sm"
              to={href}
              aria-label="Show in Settings"
            >
              <SquareArrowOutUpRight size={15} aria-hidden />
            </AppLink>
          </Hint>
        )}
      </div>
      {note && (
        <p role="status" className="transcript-card-error">
          {note}
        </p>
      )}
    </div>
  );
}

function ConnectCard({
  card,
}: {
  card: Extract<TranscriptCard, { kind: 'connect' }>;
}) {
  const actions = useContext(CardActionsContext);
  return (
    <div
      className="transcript-card"
      data-kind="connect"
      role="group"
      aria-label={`Connect ${card.label}`}
    >
      <Link2 className="transcript-card-icon" aria-hidden />
      <div className="transcript-card-text">
        {card.page === 'models' ? (
          <>
            <span>
              Connect <strong>{card.label}</strong>
            </span>
            <small>
              Add the key or sign in, in Settings. Your key never appears in
              this chat.
            </small>
          </>
        ) : (
          <span>
            Row-Bot needs <strong>{card.label}</strong> for this.
          </span>
        )}
      </div>
      <div className="transcript-card-actions">
        <Button
          variant="primary"
          onClick={() => actions?.connect(card.page, card.target)}
        >
          Connect {card.label}
        </Button>
        {card.page === 'models' && (
          <IconButton
            size="sm"
            label="Not now"
            onClick={() => actions?.notNow()}
          >
            <X size={15} aria-hidden />
          </IconButton>
        )}
      </div>
    </div>
  );
}

/**
 * Computer use's setup in the chat: Settings' own steps (turn on and install,
 * check), each the person's click on the reviewed action. Once
 * they finish it here, the chat carries on; a card already set up when it
 * opens sends nothing.
 */
function ComputerUseCard() {
  const actions = useContext(CardActionsContext);
  const runtime = useOptionalRuntime();
  return (
    <section
      className="transcript-card"
      data-kind="computer_use"
      aria-label="Set up computer use"
    >
      <MonitorCog className="transcript-card-icon" aria-hidden />
      <div className="transcript-card-text">
        <span>
          Set up <strong>computer use</strong>
        </span>
        <small>
          Only you can do these steps, here or in Settings › System.
        </small>
      </div>
      {runtime && (
        <div className="transcript-card-body">
          <ComputerUseSetupCard
            onDone={() => actions?.computerUseReady()}
            conversationId={actions?.conversationId}
          />
        </div>
      )}
    </section>
  );
}

function AppsCard({
  card,
}: {
  card: Extract<TranscriptCard, { kind: 'apps' }>;
}) {
  const actions = useContext(CardActionsContext);
  return (
    <ChatConnect apps={card.apps} onContinue={() => actions?.continueWith()} />
  );
}

/**
 * Row-Bot's question once answered: "You chose: Beta.1 now", plain and
 * quiet, or that it was skipped or had no answer in time (N4).
 */
function AnsweredCard({
  card,
}: {
  card: Extract<TranscriptCard, { kind: 'answer' }>;
}) {
  const single = card.answers.length === 1;
  const words =
    card.outcome === 'skipped'
      ? 'You skipped the question'
      : card.outcome === 'timed_out'
        ? 'No answer in time'
        : `You chose: ${card.answers
            .map((item) =>
              single ? item.answer : `${item.header}: ${item.answer}`,
            )
            .join(' · ')}`;
  return (
    <div
      className="transcript-card question-answered"
      data-outcome={card.outcome}
      role="group"
      aria-label={words}
    >
      <MessageCircleQuestion className="transcript-card-icon" aria-hidden />
      <div className="transcript-card-text">
        {card.outcome !== 'answered' ? (
          <span>{words}</span>
        ) : (
          <span>
            You chose:{' '}
            {card.answers.map((item, index) => (
              <span
                key={`${index}:${item.header}`}
                className="question-answered-item"
              >
                {index > 0 && ' · '}
                {!single && <>{item.header}: </>}
                <strong>{item.answer}</strong>
              </span>
            ))}
          </span>
        )}
      </div>
    </div>
  );
}

export function TranscriptCards({
  cards,
  live = false,
  conversation,
}: {
  cards: TranscriptCard[];
  live?: boolean;
  /** The chat a view belongs to; views show only where it is known. */
  conversation?: string | null;
}) {
  if (!cards.length) return null;
  return (
    <div className="transcript-cards">
      {cards.map((card) => (
        <CardView
          key={cardKey(card)}
          card={card}
          live={live}
          conversation={conversation}
        />
      ))}
    </div>
  );
}

/**
 * The working-file rows a person opened, by chat and first file. A finished
 * turn's saved reply takes over from the live one, so the row is drawn again:
 * it stays open.
 */
const openWorking = new Set<string>();

function workingKey(
  working: { media: GeneratedMedia[]; cards: TranscriptCard[] },
  conversation?: string | null,
) {
  const first =
    working.media[0]?.reference ??
    (working.cards[0] ? cardKey(working.cards[0]) : '');
  return first ? `${conversation ?? ''}|${first}` : '';
}

const UNLISTED_AFTER_SECONDS = 5;

/**
 * A chat's recordings still running, or whose video couldn't be saved and is
 * kept, that no card in the transcript shows
 * (the reply that started one isn't loaded, or left no step to show it
 * under), each with Stop: a recording is never running out of sight in its
 * chat. `shown` holds the cards the transcript has (`recording:rec-…`).
 *
 * With no card to ask for it, a recording that starts after the chat's list
 * was read would never show: the list is read again when a turn starts or
 * ends, and every few seconds while one runs (only a turn starts one).
 */
export function UnlistedRecordings({
  conversation,
  shown,
  turn,
  running = false,
}: {
  conversation?: string | null;
  shown: ReadonlySet<string>;
  /** The chat's latest turn, and whether it still runs. */
  turn?: string;
  running?: boolean;
}) {
  const io = useContext(RecordingIoContext);
  // Only a chat's own: never every chat's.
  const recordings = useRecordings(
    conversation ? io : null,
    conversation ?? undefined,
  );
  const { refresh } = recordings;
  useEffect(() => {
    refresh();
    if (!running) return;
    const timer = setInterval(refresh, UNLISTED_AFTER_SECONDS * 1000);
    return () => clearInterval(timer);
  }, [refresh, turn, running]);
  const live = recordings.items.filter(
    (view) =>
      !shown.has(`recording:${view.recording_id}`) &&
      (recordingLive(view)
        ? // One just started is on its way into the transcript with its step.
          view.seconds >= UNLISTED_AFTER_SECONDS
        : recordingKept(view) && !running),
  );
  if (!conversation || !live.length) return null;
  return (
    <div className="transcript-cards" data-kind="unlisted-recordings">
      {live.map((view) => (
        <RecordingCard
          key={view.recording_id}
          recordingId={view.recording_id}
          conversationId={conversation}
        />
      ))}
    </div>
  );
}

/**
 * What a reply made on the way (finals first): recordings, edits, frames,
 * contact sheets and screenshots, as one quiet row under its steps,
 * "12 working files". They load only when it is opened. A recording or an
 * edit still running shows above it, with Stop, until it ends; so does a
 * recording whose video couldn't be saved, until it is.
 */
export function WorkingFilesRow({
  working,
  conversation,
}: {
  working: { media: GeneratedMedia[]; cards: TranscriptCard[] };
  conversation?: string | null;
}) {
  const key = workingKey(working, conversation);
  const [open, setOpen] = useState(() => openWorking.has(key));
  const toggle = (next: boolean) => {
    setOpen(next);
    if (!key) return;
    if (next) openWorking.add(key);
    else openWorking.delete(key);
  };
  const chat = conversation ?? undefined;
  const recordings = useRecordings(useContext(RecordingIoContext), chat);
  const edits = useVideoEdits(useContext(VideoEditIoContext), chat);
  const { want: wantRecording } = recordings;
  const { want: wantEdit } = edits;
  const wanted = working.cards.map(cardKey).join();
  useEffect(() => {
    for (const key of wanted ? wanted.split(',') : []) {
      const [kind, id] = key.split(':');
      if (kind === 'recording') wantRecording(id);
      else if (kind === 'video_edit') wantEdit(id);
    }
  }, [wantRecording, wantEdit, wanted]);
  const running = new Set([
    ...recordings.items
      .filter((view) => recordingLive(view) || recordingKept(view))
      .map((view) => `recording:${view.recording_id}`),
    ...edits.items.filter(editLive).map((view) => `video_edit:${view.edit_id}`),
  ]);
  const live = working.cards.filter((card) => running.has(cardKey(card)));
  const cards = working.cards.filter((card) => !running.has(cardKey(card)));
  const count = working.media.length + cards.length;
  const show = (card: TranscriptCard) => (
    <CardView
      key={cardKey(card)}
      card={card}
      live={false}
      conversation={conversation}
    />
  );
  return (
    <>
      {live.length > 0 && (
        <div className="transcript-cards">{live.map(show)}</div>
      )}
      {count > 0 && (
        <Disclosure
          className="transcript-working-files"
          open={open}
          onOpenChange={toggle}
          summary={
            <span className="transcript-working-summary">
              <Layers size={14} aria-hidden />
              {count === 1 ? '1 working file' : `${count} working files`}
            </span>
          }
        >
          {open && (
            <>
              {cards.length > 0 && (
                <div className="transcript-cards">{cards.map(show)}</div>
              )}
              {working.media.length > 0 && (
                <div
                  className="message-media-grid working-media-grid"
                  data-count={working.media.length}
                >
                  {working.media.map((item) => (
                    <MediaPreview
                      key={item.reference}
                      reference={item.reference}
                      mime={item.mime}
                      caption={item.caption}
                      label={item.label}
                      width={item.width}
                      height={item.height}
                    />
                  ))}
                </div>
              )}
            </>
          )}
        </Disclosure>
      )}
    </>
  );
}

function CardView({
  card,
  live,
  conversation,
}: {
  card: TranscriptCard;
  live: boolean;
  conversation?: string | null;
}) {
  return card.kind === 'resource' ? (
    <ResourceCard card={card} live={live} />
  ) : card.kind === 'apps' ? (
    <AppsCard card={card} />
  ) : card.kind === 'computer_use' ? (
    <ComputerUseCard />
  ) : card.kind === 'process' ? (
    <ProcessCard processId={card.processId} conversationId={conversation} />
  ) : card.kind === 'recording' ? (
    <RecordingCard
      recordingId={card.recordingId}
      conversationId={conversation}
    />
  ) : card.kind === 'deleted_file' ? (
    <DeletedFileCard holdId={card.holdId} title={card.title} live={live} />
  ) : card.kind === 'delivery' ? (
    <DeliveryCard deliveryId={card.deliveryId} />
  ) : card.kind === 'sandbox_job' ? (
    <SandboxJobCard jobId={card.jobId} />
  ) : card.kind === 'sandbox_offer' ? (
    <SandboxPrepareOffer conversationId={conversation} reason={card.reason} />
  ) : card.kind === 'row_bot_sandbox' ? (
    <SandboxCard sandboxId={card.sandboxId} />
  ) : card.kind === 'sandbox_reply' ? (
    <SandboxReplyCard name={card.name} reply={card.reply} />
  ) : card.kind === 'answer' ? (
    <AnsweredCard card={card} />
  ) : card.kind === 'setting' ? (
    <SettingCard card={card} conversation={conversation} />
  ) : card.kind === 'memory' ? (
    <MemorySavedCard
      memoryId={card.memoryId}
      subject={card.subject}
      action={card.action}
      messageId={card.messageId}
      conversation={conversation}
    />
  ) : card.kind === 'memory_change' ? (
    <MemoryChangedCard
      memoryId={card.memoryId}
      subject={card.subject}
      callId={card.callId}
      conversation={conversation}
    />
  ) : card.kind === 'page' ? (
    <PageCard pageId={card.pageId} conversationId={conversation} />
  ) : card.kind === 'pinned_surface' ? (
    <PinnedSurfaceCard pinId={card.pinId} />
  ) : card.kind === 'video_project' ? (
    <VideoProjectCard
      projectId={card.projectId}
      conversationId={conversation}
      besideFinal={card.besideFinal}
    />
  ) : card.kind === 'linked' ? (
    <LinkedConversationCard
      linkId={card.linkId}
      title={card.title}
      conversationId={conversation}
    />
  ) : card.kind === 'video_edit' ? (
    <VideoEditCard editId={card.editId} conversationId={conversation} />
  ) : card.kind === 'view' ? (
    conversation ? (
      <AppViewFrame
        conversation={conversation}
        callId={card.callId}
        app={card.app}
      />
    ) : null
  ) : (
    <ConnectCard card={card} />
  );
}
