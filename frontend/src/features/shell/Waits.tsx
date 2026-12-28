import {
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import { useNavigate } from 'react-router-dom';
import {
  CalendarPlus,
  ChevronDown,
  ChevronUp,
  Eye,
  Hourglass,
  Pause,
  Play,
  RefreshCw,
  Workflow,
  X,
} from 'lucide-react';
import type {
  TaskEditableFields,
  WaitView,
  WatchControl,
} from '../../api/types';
import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';
import type { LiveUpdates } from '../../api/live-updates';
import { useLive } from '../../live';
import { useRuntime } from '../../runtime';
import { absoluteTime, clockTime } from '../../ui/format';
import { usePhone } from '../../ui/on-your-computer';
import { Button, IconButton } from '../../ui/primitives';
import NewWorkflowSheet, {
  type NewWorkflowDraft,
} from '../tasks/NewWorkflowSheet';
import type { TaskEditEntry } from '../tasks/task-edit-sessions';

/** One list for the window: the sidebar, Home and the open chat show the same. */
class WaitStore {
  items: WaitView[] = [];
  /** Waits whose stop failed: still running, their card says so. */
  unstopped = new Set<string>();
  private listeners = new Set<() => void>();
  private reading = false;
  private again = false;
  private known = false;
  private watching = 0;
  private stop: (() => void) | undefined;
  constructor(private controller: ClientController) {}
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };
  show(items: WaitView[]) {
    this.items = items;
    this.listeners.forEach((listener) => listener());
  }
  /** Read once, then whenever the server says waits changed, while anything shows them. */
  watch(live: LiveUpdates | undefined) {
    if (!this.watching++) this.stop = live?.subscribe('waits', this.changed);
    if (!this.known && !this.reading) void this.read();
    return () => {
      if (--this.watching) return;
      this.stop?.();
      this.known = false;
    };
  }
  private changed = () => {
    // A read already under way may be older than the change.
    if (this.reading) this.again = true;
    else void this.read();
  };
  private async read() {
    this.reading = true;
    const page = await this.controller.waits().catch(() => null);
    this.reading = false;
    if (page) {
      this.known = true;
      this.show(page.items);
    }
    if (this.again) {
      this.again = false;
      void this.read();
    }
  }
}
const stores = new WeakMap<ClientController, WaitStore>();
function waitStore(controller: ClientController) {
  let store = stores.get(controller);
  if (!store) stores.set(controller, (store = new WaitStore(controller)));
  return store;
}

/**
 * What conversations wait for (5.3.1): a process to end, a check to show
 * something, a time, another conversation, or a watch (B4). Read again when
 * the server says waits changed (the `waits` topic). `waits` are the live
 * ones; `ended` are watches that ran out or reached their change cap and keep
 * their card until put away.
 */
export function useWaits(): {
  waits: WaitView[];
  ended: WaitView[];
  /** Whether it stopped; one that didn't keeps its card, which says so. */
  stop: (waitId: string, keepalive?: boolean) => Promise<boolean>;
  control: (waitId: string, action: WatchControl['action']) => Promise<string>;
  unstopped: ReadonlySet<string>;
} {
  const { controller } = useRuntime();
  const live = useLive();
  const store = waitStore(controller);
  const items = useSyncExternalStore(store.subscribe, () => store.items);
  useEffect(() => store.watch(live), [live, store]);

  const stop = useCallback(
    async (waitId: string, keepalive = false) => {
      try {
        const page = await controller.stopWait(waitId, keepalive);
        store.unstopped.delete(waitId);
        store.show(
          page
            ? page.items
            : store.items.filter((wait) => wait.wait_id !== waitId),
        );
        return true;
      } catch (cause) {
        // Already gone is stopped. Otherwise it still runs: its card stays,
        // and says so (it disappeared, though the watch went on).
        if (clientError(cause).code.endsWith('not_found')) {
          store.unstopped.delete(waitId);
          store.show(store.items.filter((wait) => wait.wait_id !== waitId));
          return true;
        }
        store.unstopped.add(waitId);
        store.show([...store.items]);
        return false;
      }
    },
    [controller, store],
  );
  /** Pause, Resume, Check now or Extend; the error code ('' when done). */
  const control = useCallback(
    async (waitId: string, action: WatchControl['action']) => {
      try {
        const page = await controller.controlWatch(waitId, { action });
        if (page) store.show(page.items);
        return '';
      } catch (cause) {
        return clientError(cause).code;
      }
    },
    [controller, store],
  );
  return {
    waits: items.filter((wait) => wait.status !== 'ended'),
    ended: items.filter((wait) => wait.status === 'ended'),
    stop,
    control,
    unstopped: store.unstopped,
  };
}

/**
 * How a wait looks: "checks every 5 minutes", "every day", or a time wait's
 * "at 4:25 PM", written in this device's zone and clock style (M5).
 */
export function waitHow(wait: WaitView) {
  return wait.at ? `at ${clockTime(wait.at)}` : wait.how;
}

function tokens(count: number) {
  if (count < 1000) return `${count} tokens`;
  return `${(count / 1000).toFixed(count < 10_000 ? 1 : 0)}k tokens`;
}

/** "Every 10 minutes · 2 of 20 changes · 12k tokens · $0.04". */
function watchMeta(wait: WaitView) {
  const watch = wait.watch!;
  const parts =
    wait.status === 'ended'
      ? []
      : [wait.how.charAt(0).toUpperCase() + wait.how.slice(1)];
  if (watch.changes)
    parts.push(`${watch.changes} of ${watch.max_changes} changes`);
  if (watch.tokens) parts.push(tokens(watch.tokens));
  if (watch.cost_usd != null && watch.cost_usd > 0)
    parts.push(`$${watch.cost_usd.toFixed(2)}`);
  return parts.join(' · ');
}

/** The watch's last check in words: "Checked 14:20: No change". */
function watchResult(wait: WaitView) {
  const watch = wait.watch!;
  if (wait.status === 'ended')
    return `${
      watch.ended === 'capped'
        ? `Stopped after ${watch.max_changes} changes.`
        : 'Its time ran out.'
    } A workflow can keep checking.`;
  if (watch.checking) return 'Checking now…';
  if (!watch.checked_at)
    return wait.status === 'paused' ? 'Not checked yet.' : 'First check soon.';
  return `Checked ${clockTime(watch.checked_at)}: ${watch.result || 'No change'}`;
}

/** What a stop that never arrived left: the watch still runs. */
function stopProblem(wait: WaitView) {
  return `Couldn’t ${wait.status === 'ended' ? 'put this watch away' : 'stop this watch'}. Try again.`;
}

/** A watch's state in a word, for a phone's one-line row. */
function watchWord(wait: WaitView) {
  if (wait.status === 'ended') return 'Stopped';
  if (wait.status === 'paused') return 'Paused';
  if (wait.watch!.checking) return 'Checking…';
  return 'Watching';
}

/** The workflow editor's fields for "Make this a workflow". */
export function workflowFields(wait: WaitView): TaskEditableFields {
  const draft = wait.watch!.workflow;
  const hours = draft.every_minutes / 60;
  return {
    name: draft.name,
    description: '',
    icon: '⚡',
    prompts: [draft.prompt],
    enabled: true,
    // Whole hours open as hours in the editor, not as 1440 minutes.
    schedule: Number.isInteger(hours)
      ? `interval:${hours}`
      : `interval_minutes:${draft.every_minutes}`,
    at: null,
    notify_only: false,
    notify_label: '',
    channels: null,
    chat_project_id: draft.chat_project_id ?? '',
  };
}

export function WatchCard({
  wait,
  stop,
  control,
  stopFailed = false,
  bare = false,
}: {
  wait: WaitView;
  stop: (waitId: string, keepalive?: boolean) => Promise<boolean>;
  /** Its stop failed: it still runs. */
  stopFailed?: boolean;
  control: (waitId: string, action: WatchControl['action']) => Promise<string>;
  /** Under its own line on a phone (CompactWatch): no icon or name again. */
  bare?: boolean;
}) {
  const { controller, taskEditSessions } = useRuntime();
  const navigate = useNavigate();
  const phone = usePhone();
  const watch = wait.watch!;
  const ended = wait.status === 'ended';
  const paused = wait.status === 'paused';
  const [atLimit, setAtLimit] = useState(false);
  const [problem, setProblem] = useState('');
  const act = async (action: WatchControl['action']) => {
    if (action === 'extend' && !watch.can_extend) {
      setAtLimit(true);
      return;
    }
    const code = await control(wait.wait_id, action);
    if (code === 'watch_lifetime_max') setAtLimit(true);
    else setProblem(code ? clientError({ code }).message : '');
  };
  const [draft, setDraft] = useState<NewWorkflowDraft | null>(null);
  const opening = useRef(false);
  // The person reviews it first; nothing is made until they save, and saving
  // stops the watch.
  const openDraft = (from: WaitView) =>
    taskEditSessions?.open('task', '', from.watch!.workflow.name, {
      key: `watch:${from.wait_id}`,
      fields: workflowFields(from),
      // Kept alive: the page may close straight after Save.
      afterCreate: () => stop(from.wait_id, true),
    });
  /** A phone has no editor: the same draft in a sheet, here in the chat. */
  const reviewOnPhone = async (): Promise<TaskEditEntry | null> => {
    opening.current = true;
    setProblem('');
    try {
      // As it is now: the chat's project and the approval level may have
      // changed since this card was read.
      const now = (await controller.waits()).items.find(
        (item) => item.wait_id === wait.wait_id,
      );
      const entry = now?.watch && openDraft(now);
      // Held by the sheet, not by the Workflows page.
      taskEditSessions?.close();
      if (entry) {
        setDraft({ entry, approval: now.watch!.workflow.approval_mode });
        return entry;
      }
      setProblem('Couldn’t open this. Try again.');
    } catch (cause) {
      setProblem(clientError(cause).message);
    } finally {
      opening.current = false;
    }
    return null;
  };
  const makeWorkflow = () => {
    if (phone) {
      // Never disabled meanwhile: that drops its focus, so the sheet would
      // open with a focus ring and closing it would lead nowhere.
      if (!opening.current) void reviewOnPhone();
      return;
    }
    const opened = openDraft(wait);
    // Eight drafts already open: Workflows says so, and which to continue.
    if (opened || taskEditSessions?.getSnapshot().refused === 'full')
      navigate('/?tab=workflows');
    else setProblem('Couldn’t open the workflow editor. Try again.');
  };
  const offerWorkflow = (ended || atLimit) && !!taskEditSessions;
  const note = atLimit
    ? 'A watch lasts at most 7 days. Make it a workflow to keep checking.'
    : problem || (stopFailed ? stopProblem(wait) : '');
  const Card = bare ? 'div' : 'li';
  return (
    <Card
      className={`waits-item watch-card${watch.trouble ? ' is-trouble' : ''}${ended ? ' is-ended' : ''}${bare ? ' is-bare' : ''}`}
    >
      {!bare &&
        (paused ? (
          <Pause size={14} aria-hidden />
        ) : (
          <Eye size={14} aria-hidden />
        ))}
      <span className="watch-body">
        {!bare && (
          <span className="waits-label">
            {ended ? 'Stopped watching ' : paused ? 'Paused: ' : 'Watching '}
            <strong>{wait.label}</strong>
          </span>
        )}
        <span className="watch-meta">{watchMeta(wait)}</span>
        <span className="watch-result" title={watch.result || undefined}>
          {watchResult(wait)}
        </span>
        {note && (
          <span className="watch-note" role="status">
            {note}
          </span>
        )}
      </span>
      <span className="watch-actions">
        {!ended && !paused && (
          <IconButton
            size="sm"
            label="Check now"
            disabled={watch.checking || wait.status === 'due'}
            onClick={() => void act('check_now')}
          >
            <RefreshCw size={14} aria-hidden />
          </IconButton>
        )}
        {!ended && (
          <IconButton
            size="sm"
            label={paused ? 'Resume watching' : 'Pause watching'}
            onClick={() => void act(paused ? 'resume' : 'pause')}
          >
            {paused ? (
              <Play size={14} aria-hidden />
            ) : (
              <Pause size={14} aria-hidden />
            )}
          </IconButton>
        )}
        {!ended && !atLimit && (
          <IconButton
            size="sm"
            label="Watch 24 hours longer"
            onClick={() => void act('extend')}
          >
            <CalendarPlus size={14} aria-hidden />
          </IconButton>
        )}
        {offerWorkflow && (
          <IconButton
            size="sm"
            label="Make this a workflow"
            onClick={makeWorkflow}
          >
            <Workflow size={14} aria-hidden />
          </IconButton>
        )}
        <IconButton
          size="sm"
          label={ended ? 'Dismiss' : 'Stop watching'}
          onClick={() => void stop(wait.wait_id)}
        >
          <X size={14} aria-hidden />
        </IconButton>
      </span>
      {draft && (
        <NewWorkflowSheet
          draft={draft}
          description={`It runs on its own until you turn it off${ended ? '' : ', and this watch ends'}.`}
          onClose={() => setDraft(null)}
          onRefresh={reviewOnPhone}
          onCreated={(taskId) => {
            // Its own sheet, where it can be turned off.
            navigate(`/?tab=workflows&workflow=${encodeURIComponent(taskId)}`);
            void draft.entry.session.afterCreate?.();
          }}
        />
      )}
    </Card>
  );
}

/**
 * Above the composer, one quiet line per wait: "Waiting for CI on PR 590 is
 * green · checks every 2 minutes" with a Stop. Nothing runs while it waits; when
 * it happens the conversation carries on by itself. A watch shows as a card:
 * its last check, its changes and what it used, with Check now, Pause,
 * Extend and Stop, and "Make this a workflow" once it ends.
 */
/**
 * What this chat waits for, in its header (V18): the first wait, how many
 * more, and each with how it waits in the tooltip. A press opens Conversation
 * details, which lists them with Stop. `waits` is the chat's own `useWaits()`,
 * which the strip shares: one read of the waits for both.
 */
export function WaitingChip({
  conversationId,
  waits,
  onOpen,
}: {
  conversationId: string;
  waits: WaitView[];
  onOpen?: () => void;
}) {
  const mine = waits.filter((wait) => wait.conversation_id === conversationId);
  if (!conversationId || mine.length === 0) return null;
  const text = `${mine[0].kind === 'watch' ? 'Watching' : 'Waiting for'} ${mine[0].label}${
    mine.length > 1 ? ` +${mine.length - 1}` : ''
  }`;
  const detail = mine
    .map((wait) => [wait.label, waitHow(wait)].filter(Boolean).join(': '))
    .join('\n');
  const content = (
    <>
      <Hourglass size={12} aria-hidden />
      <span>{text}</span>
    </>
  );
  return onOpen ? (
    <button
      type="button"
      className="conversation-waiting-chip"
      title={detail}
      aria-label={`${text}. Show in Conversation details`}
      onClick={onOpen}
    >
      {content}
    </button>
  ) : (
    <span className="conversation-waiting-chip" title={detail}>
      {content}
    </span>
  );
}

/**
 * A watch on one line, on a phone with more than one wait: its name and its
 * state in a word. A tap opens its card under the line; a problem stays in
 * sight while it's closed.
 */
function CompactWatch({
  wait,
  open,
  onToggle,
  stop,
  control,
  stopFailed,
}: {
  wait: WaitView;
  open: boolean;
  onToggle: () => void;
  stop: (waitId: string, keepalive?: boolean) => Promise<boolean>;
  control: (waitId: string, action: WatchControl['action']) => Promise<string>;
  /** Its stop failed: it still runs. */
  stopFailed: boolean;
}) {
  const watch = wait.watch!;
  const Chevron = open ? ChevronUp : ChevronDown;
  return (
    <li
      className={`waits-item waits-compact${watch.trouble ? ' is-trouble' : ''}`}
    >
      <button
        type="button"
        className="waits-compact-row"
        aria-expanded={open}
        aria-description="Its last check and controls"
        onClick={onToggle}
      >
        {wait.status === 'paused' ? (
          <Pause size={14} aria-hidden />
        ) : (
          <Eye size={14} aria-hidden />
        )}
        <span className="waits-label">
          <strong>{wait.label}</strong>
        </span>
        <span className="waits-how">{watchWord(wait)}</span>
        <Chevron size={14} aria-hidden />
      </button>
      {open ? (
        <WatchCard
          wait={wait}
          stop={stop}
          control={control}
          stopFailed={stopFailed}
          bare
        />
      ) : (
        <>
          {watch.trouble && (
            <span className="waits-compact-problem">{watchResult(wait)}</span>
          )}
          {stopFailed && (
            <span className="waits-compact-problem" role="status">
              {stopProblem(wait)}
            </span>
          )}
        </>
      )}
    </li>
  );
}

/** What opens under a wait's line: its whole name, and when the chat carries on. */
function waitDetail(wait: WaitView) {
  if (wait.at) return 'The chat carries on by itself at that time.';
  return `The chat carries on by itself when it happens. It stops waiting on ${absoluteTime(wait.until)}.`;
}

/** Any other wait on one line, on a phone with more than one: a tap opens the rest. */
function CompactWait({
  wait,
  open,
  onToggle,
  stop,
  stopFailed,
}: {
  wait: WaitView;
  open: boolean;
  onToggle: () => void;
  stop: (waitId: string) => Promise<boolean>;
  /** Its stop failed: it still waits. */
  stopFailed: boolean;
}) {
  const Chevron = open ? ChevronUp : ChevronDown;
  return (
    <li className="waits-item waits-compact">
      <button
        type="button"
        className="waits-compact-row"
        aria-expanded={open}
        aria-description="What it waits for, and Stop"
        onClick={onToggle}
      >
        <Hourglass size={14} aria-hidden />
        <span className="waits-label">
          <strong>{wait.label}</strong>
        </span>
        <span className="waits-how">{waitHow(wait)}</span>
        <Chevron size={14} aria-hidden />
      </button>
      {open && (
        <div className="waits-compact-card">
          <p>
            Waiting for <strong>{wait.label}</strong>. {waitDetail(wait)}
          </p>
          <Button className="small" onClick={() => void stop(wait.wait_id)}>
            Stop waiting
          </Button>
        </div>
      )}
      {stopFailed && (
        <span className="waits-compact-problem" role="status">
          Couldn’t stop waiting. Try again.
        </span>
      )}
    </li>
  );
}

/** The ones with a time first, the soonest on top; the rest as they came. */
function inOrder(waits: WaitView[]) {
  const timed = waits.filter((wait) => wait.at);
  timed.sort((a, b) => Date.parse(a.at!) - Date.parse(b.at!));
  return [...timed, ...waits.filter((wait) => !wait.at)];
}

export function WaitsStrip({
  conversationId,
  waits: { waits, ended, stop, control, unstopped },
  compact = false,
}: {
  conversationId: string;
  waits: ReturnType<typeof useWaits>;
  /** A phone: with more than one wait, each takes one line. */
  compact?: boolean;
}) {
  const [open, setOpen] = useState('');
  const [all, setAll] = useState(false);
  const mine = [...inOrder(waits), ...ended].filter(
    (wait) => wait.conversation_id === conversationId,
  );
  if (!conversationId || mine.length === 0) return null;
  const toggle = (waitId: string) =>
    setOpen((current) => (current === waitId ? '' : waitId));
  const lines = compact && mine.length > 1;
  // More than two: one line says how many, and a problem stays in sight.
  const folded = lines && mine.length > 2 && !all;
  const shown = folded
    ? mine.filter(
        (wait) =>
          wait.watch?.trouble ||
          unstopped.has(wait.wait_id) ||
          wait.wait_id === open,
      )
    : mine;
  return (
    <section
      className="waits-strip"
      aria-label="Waiting"
      data-compact={lines || undefined}
    >
      <ul>
        {lines && mine.length > 2 && (
          <li className="waits-item waits-count">
            <span className="waits-label">{mine.length} waiting</span>
            <button
              type="button"
              className="waits-show"
              aria-expanded={all}
              onClick={() => setAll((value) => !value)}
            >
              {all ? 'Hide' : 'Show'}
            </button>
          </li>
        )}
        {shown.map((wait) =>
          wait.kind === 'watch' && wait.watch ? (
            lines ? (
              <CompactWatch
                key={wait.wait_id}
                wait={wait}
                open={open === wait.wait_id}
                onToggle={() => toggle(wait.wait_id)}
                stop={stop}
                control={control}
                stopFailed={unstopped.has(wait.wait_id)}
              />
            ) : (
              <WatchCard
                key={wait.wait_id}
                wait={wait}
                stop={stop}
                control={control}
                stopFailed={unstopped.has(wait.wait_id)}
              />
            )
          ) : lines ? (
            <CompactWait
              key={wait.wait_id}
              wait={wait}
              open={open === wait.wait_id}
              onToggle={() => toggle(wait.wait_id)}
              stop={stop}
              stopFailed={unstopped.has(wait.wait_id)}
            />
          ) : (
            <li key={wait.wait_id} className="waits-item">
              <Hourglass size={14} aria-hidden />
              <span className="waits-label">
                Waiting for <strong>{wait.label}</strong>
              </span>
              <span className="waits-how">{waitHow(wait)}</span>
              <IconButton
                size="sm"
                label="Stop waiting"
                onClick={() => void stop(wait.wait_id)}
              >
                <X size={14} aria-hidden />
              </IconButton>
            </li>
          ),
        )}
      </ul>
    </section>
  );
}
