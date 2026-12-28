import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import * as Popover from '@radix-ui/react-popover';
import {
  Check,
  CircleAlert,
  CircleCheck,
  CircleSlash,
  CircleStop,
  Info,
  Infinity as KeepGoingIcon,
  LoaderCircle,
  Pencil,
  Play,
  ShieldCheck,
  X,
  type LucideIcon,
} from 'lucide-react';
import type {
  GoalCommandPayload,
  GoalPage,
  GoalReceipt,
  GoalReview,
  GoalSpend,
  GoalSummary,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { useLiveUpdate } from '../../live';
import { writeClipboardText } from '../../platform/clipboard';
import { useDialogFooter } from '../../ui/dialog-footer';
import { clockTime, parseTimestamp } from '../../ui/format';
import { useOverlay } from '../../ui/overlays';
import {
  Button,
  CopyGlyph,
  IconButton,
  Input,
  StatusDot,
  useCopyFeedback,
  type Tone,
} from '../../ui/primitives';

export type KeepGoingIO = {
  load: (conversation: string, signal?: AbortSignal) => Promise<GoalPage>;
  review: (
    conversation: string,
    payload: GoalCommandPayload,
    signal?: AbortSignal,
  ) => Promise<GoalReview>;
  execute: (
    conversation: string,
    command: {
      command_id: string;
      type: 'goal.control';
      payload: Record<string, unknown>;
    },
  ) => Promise<GoalReceipt>;
};

/** A run that has not finished: its row shows. */
const UNFINISHED = new Set(['active', 'waiting_approval', 'paused', 'blocked']);

/** A finished run's Done row shows this long after it was done. */
const DONE_SHOWN_MS = 3 * 24 * 60 * 60_000;

function recentlyDone(goal: GoalSummary, now: Date) {
  const finished = parseTimestamp(goal.finished_at ?? '');
  return (
    Boolean(finished) && now.getTime() - finished!.getTime() < DONE_SHOWN_MS
  );
}

/** Finished runs whose Done row the person closed, on this device. */
const DISMISSED_KEY = 'row-bot:keep-going-dismissed:v1';

function dismissedRuns(): string[] {
  try {
    const value: unknown = JSON.parse(
      window.localStorage.getItem(DISMISSED_KEY) ?? '[]',
    );
    return Array.isArray(value)
      ? value.filter((item): item is string => typeof item === 'string')
      : [];
  } catch {
    return [];
  }
}

function dismissRun(id: string) {
  try {
    window.localStorage.setItem(
      DISMISSED_KEY,
      JSON.stringify(
        [...dismissedRuns().filter((item) => item !== id), id].slice(-100),
      ),
    );
  } catch {
    // Private mode: the Done row may show again next time, nothing worse.
  }
}

/**
 * The run's state in words. "Keeping going" pulses only while a turn of this
 * conversation actually runs (B123); between turns it is about to go on, or
 * it rests while the chat waits for something it set (5.6 K2).
 */
export function keepGoingState(
  goal: Pick<GoalSummary, 'status'>,
  running: boolean,
  resting = false,
): { label: string; tone: Tone; pulse?: boolean } {
  switch (goal.status) {
    case 'active':
      if (running)
        return { label: 'Keeping going', tone: 'accent', pulse: true };
      return resting
        ? { label: 'Resting', tone: 'neutral' }
        : { label: 'Keeping going', tone: 'accent' };
    case 'waiting_approval':
      return { label: 'Waiting for your approval', tone: 'warning' };
    case 'blocked':
      return { label: 'Needs you', tone: 'warning' };
    case 'paused':
      return { label: 'Handed back', tone: 'neutral' };
    case 'completed':
      return { label: 'Done', tone: 'success' };
    default:
      return { label: 'Stopped', tone: 'neutral' };
  }
}

/** "2 h 10 min", "45 min", "under a minute". */
function span(minutes: number) {
  if (minutes < 1) return 'under a minute';
  const hours = Math.floor(minutes / 60);
  const rest = Math.floor(minutes % 60);
  if (!hours) return `${rest} min`;
  return rest ? `${hours} h ${rest} min` : `${hours} h`;
}

/** "12.4K tokens", "950 tokens". */
function tokenWords(tokens: number) {
  if (tokens < 1000) return `${tokens} ${tokens === 1 ? 'token' : 'tokens'}`;
  const thousands = tokens / 1000;
  return `${thousands < 100 ? thousands.toFixed(1).replace(/\.0$/, '') : Math.round(thousands)}K tokens`;
}

/** "On this computer · free", "free" on a server elsewhere, "uses your plan's allowance", "about $1.20". */
function spendWords(spend: GoalSpend | null | undefined) {
  if (!spend) return [];
  if (spend.billing === 'local')
    return [spend.on_this_computer ? 'On this computer · free' : 'free'];
  if (spend.billing === 'plan') return ["uses your plan's allowance"];
  if (spend.cost_usd === null || spend.cost_usd === undefined) return [];
  return [
    spend.cost_usd < 0.01
      ? 'under $0.01'
      : `about $${spend.cost_usd.toFixed(2)}`,
  ];
}

/**
 * What the run has used (5.6 K1): time since it started while it works, its
 * tokens, and its cost where known. No limit: it runs until it is done.
 */
export function keepGoingUsage(
  goal: Pick<GoalSummary, 'status' | 'tokens_used' | 'started_at'>,
  spend: GoalSpend | null | undefined,
  now: Date,
) {
  const parts: string[] = [];
  // A server time, read in the server's offset when it has none (M11).
  const began = parseTimestamp(goal.started_at);
  if (UNFINISHED.has(goal.status) && began)
    parts.push(span(Math.max(0, (now.getTime() - began.getTime()) / 60_000)));
  if (goal.tokens_used > 0) parts.push(tokenWords(goal.tokens_used));
  return [...parts, ...spendWords(spend)];
}

/** "Done when every test passes", whether or not the draft says "Done when". */
export function doneWhen(text: string) {
  const line = text.trim();
  if (!line) return '';
  return /^done when\b/i.test(line) ? line : `Done when: ${line}`;
}

/** Text with `code` spans, as the server writes commands ("runs `npm test`"). */
export function WithCode({ text }: { text: string }) {
  return (
    <>
      {text
        .split('`')
        .map((part, index) =>
          index % 2 ? <code key={index}>{part}</code> : part,
        )}
    </>
  );
}

/**
 * The run's check in one line (B3): what it checks with, that it is
 * checking, "Verified by `npm test` · 14:05", that it failed and Row-Bot is
 * fixing it, or that it couldn't run.
 */
export function goalCheckLine(
  goal: Pick<GoalSummary, 'status' | 'check'>,
): { icon: LucideIcon; tone: Tone; text: string; busy?: boolean } | null {
  const check = goal.check;
  if (!check) return null;
  const command = `\`${check.command}\``;
  switch (check.state) {
    case 'pending':
    case 'running':
      return {
        icon: LoaderCircle,
        tone: 'accent',
        text: `Checking with ${command}…`,
        busy: true,
      };
    case 'passed': {
      const at = check.result ? clockTime(check.result.finished_at) : '';
      return {
        icon: CircleCheck,
        tone: 'success',
        text: `Verified by ${command}${at ? ` · ${at}` : ''}`,
      };
    }
    case 'failed':
      return {
        icon: CircleAlert,
        tone: 'warning',
        text:
          goal.status === 'active'
            ? `${command} failed · Row-Bot is fixing it`
            : `${command} failed`,
      };
    case 'error':
      return {
        icon: CircleSlash,
        tone: 'danger',
        text: `Couldn't run ${command}`,
      };
    default:
      return {
        icon: ShieldCheck,
        tone: 'neutral',
        text: `Checks with ${command}`,
      };
  }
}

/** The check's last output in a popover (a sheet on a phone), with Copy. */
function CheckOutput({ goal }: { goal: GoalSummary }) {
  const [copied, setCopied] = useCopyFeedback();
  const result = goal.check?.result;
  if (!goal.check || !result) return null;
  const output = result.output_tail.trim();
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <IconButton label="Show the check's output" size="sm">
          <Info size={14} aria-hidden />
        </IconButton>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          className="popover surface-effect keep-going-output"
          aria-label="The check's output"
          side="top"
          align="end"
          sideOffset={6}
          collisionPadding={12}
        >
          <header className="keep-going-output-head">
            <span>
              <WithCode text={`\`${goal.check.command}\``} />
              {result.exit_code !== null && ` · exit ${result.exit_code}`}
            </span>
            {output && (
              <IconButton
                label={copied ? 'Copied' : 'Copy the output'}
                size="sm"
                onClick={() =>
                  void writeClipboardText(output).then((ok) => setCopied(ok))
                }
              >
                <CopyGlyph copied={copied} size={14} />
              </IconButton>
            )}
          </header>
          {output ? (
            <pre className="keep-going-output-text" tabIndex={0}>
              {output}
            </pre>
          ) : (
            <p className="keep-going-muted">It printed nothing.</p>
          )}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

/**
 * The review of a run with a check, before it starts (B3): where the check
 * runs and that only exit 0 counts. Keep going is the person's approval of
 * that command; its actions sit in the dialog's footer.
 */
export function GoalCheckConfirm({
  review,
  adding = false,
  onStart,
  onCancel,
}: {
  review: Pick<GoalReview, 'disclosures'>;
  /** The run goes on already: this adds the check to it. */
  adding?: boolean;
  onStart: () => void;
  onCancel: () => void;
}) {
  const footer = useDialogFooter(true);
  const actions = (
    <>
      <Button onClick={onCancel}>Cancel</Button>
      <Button variant="primary" onClick={onStart}>
        {adding ? (
          'Add check'
        ) : (
          <>
            <KeepGoingIcon size={14} aria-hidden /> Keep going
          </>
        )}
      </Button>
    </>
  );
  return (
    <div className="keep-going-review">
      {review.disclosures.map((line) => (
        <p key={line}>
          <WithCode text={line} />
        </p>
      ))}
      {footer ? (
        createPortal(actions, footer)
      ) : (
        <div className="button-row">{actions}</div>
      )}
    </div>
  );
}

/** Pages read per conversation, reused across remounts in a session. */
const pages = new Map<string, GoalPage>();

type RunSeen = Pick<GoalPage, 'current_goal_id' | 'current_revision'>;

/** What a command on a chat's run would do, as the server reviews it. */
async function reviewKeepGoing(
  io: Pick<KeepGoingIO, 'review'>,
  conversationId: string,
  page: RunSeen,
  operation: GoalCommandPayload['operation'],
  extra: Partial<GoalCommandPayload>,
) {
  const payload: GoalCommandPayload = {
    conversation_id: conversationId,
    goal_id: page.current_goal_id,
    revision: page.current_revision,
    operation,
    objective: null,
    reason: operation === 'edit' ? null : '',
    ...extra,
  };
  const review = await io.review(conversationId, payload);
  if (
    review.conversation_id !== conversationId ||
    review.operation !== operation
  )
    throw { code: 'protocol_incompatible' };
  return { payload, review };
}

/**
 * One reviewed goal command on a chat's run (resume, clear, edit), as the row
 * and the project board send it. Resolves whether the server confirmed it.
 * `agreed` is what the person read before they said yes: when the review says
 * something else by now, nothing changes.
 */
export async function controlKeepGoing(
  io: Pick<KeepGoingIO, 'review' | 'execute'>,
  conversationId: string,
  page: RunSeen,
  operation: GoalCommandPayload['operation'],
  extra: Partial<GoalCommandPayload> = {},
  agreed?: string[],
) {
  const { payload, review } = await reviewKeepGoing(
    io,
    conversationId,
    page,
    operation,
    extra,
  );
  if (agreed && agreed.join('\n') !== review.disclosures.join('\n'))
    throw { code: 'goal_review_stale' };
  const receipt = await io.execute(conversationId, {
    command_id: crypto.randomUUID(),
    type: 'goal.control',
    payload: { ...payload, review_id: review.review_id },
  });
  pages.delete(conversationId);
  return receipt.status === 'completed';
}

/** Forget a conversation's page: a command elsewhere (/keepgoing) changed it. */
export function resetKeepGoing(conversationId: string) {
  pages.delete(conversationId);
}

/**
 * A stored reason may end by saying to Resume, as 5.5 called it and /goal in a
 * channel still does (U53). Beside this button it says Keep going; what is
 * stored stays as it is.
 */
const inTheButtonsWords = (reason: string) =>
  reason.replace(
    /(^|\. )Resume(?: it)? (to try again|to keep going|to continue|once the limit resets)\.$/,
    (_all, before: string, then: string) =>
      `${before}Press Keep going ${then === 'to keep going' ? 'to go on' : then}.`,
  );

/**
 * Keep going's one row above the composer (5.6 K1): "Keeping going · 42 min ·
 * 180K tokens · about $1.20" and Stop. Opened, it shows Done when (which the
 * person can change) and the check. Handed back, it says why, with Keep going.
 * It re-reads whenever a turn of this conversation starts or ends.
 */
export default function KeepGoingRow({
  conversationId,
  activity,
  running,
  ready,
  io,
  onStopTurn,
  onLive,
  resting = false,
  now: suppliedNow,
}: {
  conversationId: string;
  /** Changes when a turn of this conversation starts or ends. */
  activity: string;
  /** A turn of this conversation is running now. */
  running: boolean;
  ready: boolean;
  io: KeepGoingIO;
  /** Stop the running turn (Stop ends the run and what it is doing). */
  onStopTurn?: () => void;
  /** Whether a run is going on in this conversation, for the composer. */
  onLive?: (live: boolean) => void;
  /** This chat waits for something it set: the run rests until it happens,
   * at no cost, and the chat's waiting chip says what (5.6 K2). */
  resting?: boolean;
  /** The clock for "time running"; it advances by itself when not given. */
  now?: Date;
}) {
  const [page, setPage] = useState<GoalPage | null>(
    () => pages.get(conversationId) ?? null,
  );
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [ticking, setTicking] = useState(() => new Date());
  const now = suppliedNow ?? ticking;
  const overlay = useOverlay();
  const ioRef = useRef(io);
  ioRef.current = io;

  const read = async (signal?: AbortSignal) => {
    const next = await ioRef.current.load(conversationId, signal);
    if (signal?.aborted || next.conversation_id !== conversationId) return;
    pages.set(conversationId, next);
    setPage(next);
  };

  const seen = useRef(activity);
  useEffect(() => {
    setPage(pages.get(conversationId) ?? null);
    setMessage('');
    setOpen(false);
    setEditing(null);
    if (!ready || pages.has(conversationId)) return;
    // This read holds whatever the turn did until now.
    seen.current = activity;
    const abort = new AbortController();
    read(abort.signal).catch(() => undefined);
    return () => abort.abort();
    // read is stable for a conversation.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [conversationId, ready]);

  const current =
    page?.items.find((goal) => goal.id === page.current_goal_id) ?? null;
  const [closed, setClosed] = useState(dismissedRuns);
  // A run going on, or one that just finished until the person closes it.
  const shown =
    current &&
    (UNFINISHED.has(current.status) ||
      (current.status === 'completed' &&
        recentlyDone(current, now) &&
        !closed.includes(current.id)))
      ? current
      : null;
  // Each turn start and end moves a run (tokens, reason, status); a command
  // elsewhere (/keepgoing in the composer) starts a turn too.
  useEffect(() => {
    if (!ready || seen.current === activity) return;
    seen.current = activity;
    const abort = new AbortController();
    const timer = window.setTimeout(() => {
      read(abort.signal).catch(() => undefined);
    }, 300);
    return () => {
      window.clearTimeout(timer);
      abort.abort();
    };
    // read is stable for a conversation.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activity, ready]);

  const live = Boolean(shown && UNFINISHED.has(shown.status));
  useEffect(() => {
    onLive?.(live);
  }, [live, onLive]);

  // Keep "42 min" honest while it works.
  const working =
    shown?.status === 'active' || shown?.status === 'waiting_approval';
  useEffect(() => {
    if (suppliedNow || !working) return;
    const timer = window.setInterval(() => setTicking(new Date()), 60_000);
    return () => window.clearInterval(timer);
  }, [suppliedNow, working]);

  // A check runs between turns: the row follows it as the server moves on.
  const checking =
    shown?.check?.state === 'pending' || shown?.check?.state === 'running';
  useLiveUpdate(checking ? ['conversations'] : [], () => {
    read().catch(() => undefined);
  });

  /** The run on the row as it is now: each step moves it on while it works. */
  async function seenNow(goalId: string): Promise<RunSeen> {
    const { current_revision } = await io.load(conversationId);
    return { current_goal_id: goalId, current_revision };
  }

  async function run(
    operation: GoalCommandPayload['operation'],
    extra: Partial<GoalCommandPayload> = {},
    agreed?: string[],
  ) {
    if (!page || !shown || busy) return false;
    setBusy(true);
    setMessage('');
    try {
      if (
        !(await controlKeepGoing(
          io,
          conversationId,
          // Stop holds however far the run got: nothing to read first.
          operation === 'clear' ? page : await seenNow(shown.id),
          operation,
          extra,
          agreed,
        ))
      ) {
        setMessage("That change wasn't confirmed. Try again.");
        return false;
      }
      await read();
      return true;
    } catch (cause) {
      setMessage(clientError(cause).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  function stop() {
    if (running) onStopTurn?.();
    void run('clear', { reason: 'Stopped by you.' });
  }

  async function saveDoneWhen() {
    const text = (editing ?? '').trim();
    if (!text) return;
    if (await run('edit', { done_means: text })) setEditing(null);
  }

  /** Say where a check would run, and add it once the person agrees. */
  async function offerCheck(command: string, opener: HTMLElement) {
    if (!shown || busy) return;
    setBusy(true);
    setMessage('');
    try {
      const { review } = await reviewKeepGoing(
        io,
        conversationId,
        await seenNow(shown.id),
        'edit',
        { check_command: command },
      );
      overlay.open({
        title: 'Add this check?',
        description: shown.objective,
        returnFocusTo: opener,
        content: (
          <GoalCheckConfirm
            adding
            review={review}
            onCancel={() => overlay.close()}
            onStart={() => {
              overlay.close();
              void run('edit', { check_command: command }, review.disclosures);
            }}
          />
        ),
      });
    } catch (cause) {
      setMessage(clientError(cause).message);
    } finally {
      setBusy(false);
    }
  }

  if (!shown)
    return message ? (
      <p className="keep-going-message" role="alert">
        {message}
      </p>
    ) : null;
  const state = keepGoingState(shown, running, resting);
  const usage = keepGoingUsage(shown, page?.spend, now);
  const handedBack = shown.status === 'paused' || shown.status === 'blocked';
  // Done with a check that passed: the check line says so, so the row says
  // what Row-Bot did instead. Resting names no wait: the chat's waiting chip
  // already does.
  const reason = handedBack
    ? inTheButtonsWords(shown.last_reason) || shown.last_progress
    : shown.status === 'completed'
      ? shown.check?.state === 'passed'
        ? shown.last_progress
        : shown.last_reason || shown.last_progress
      : '';
  const checkLine = goalCheckLine(shown);
  // The code folder's own test command, offered while nothing checks the work
  // (or its check couldn't run). Only the person adds it.
  const offered =
    shown.status !== 'completed' &&
    (!shown.check || shown.check.state === 'error')
      ? page?.check_place.suggestions[0]
      : undefined;
  const done = doneWhen(shown.done_means);
  return (
    <section
      className="keep-going"
      aria-label="Keep going"
      data-state={shown.status}
    >
      <div className="keep-going-row">
        <button
          type="button"
          className="keep-going-summary"
          aria-expanded={open}
          aria-controls={`keep-going-${conversationId}`}
          title={open ? 'Hide details' : 'Show Done when and the check'}
          onClick={() => setOpen((value) => !value)}
        >
          <KeepGoingIcon size={15} aria-hidden className="keep-going-mark" />
          <StatusDot
            tone={state.tone}
            pulse={state.pulse}
            label={state.label}
            showLabel
          />
          {usage.length > 0 && (
            <span className="keep-going-meta">{usage.join(' · ')}</span>
          )}
        </button>
        {handedBack && (
          <Button
            variant="ghost"
            className="keep-going-resume"
            disabled={busy}
            onClick={() => void run('resume')}
          >
            <Play size={14} aria-hidden /> Keep going
          </Button>
        )}
        {shown.status === 'completed' ? (
          <IconButton
            label="Close"
            size="sm"
            onClick={() => {
              dismissRun(shown.id);
              setClosed(dismissedRuns());
            }}
          >
            <X size={15} aria-hidden />
          </IconButton>
        ) : (
          <IconButton
            label="Stop"
            hint="Stop keeping going"
            size="sm"
            disabled={busy}
            onClick={stop}
          >
            <CircleStop size={15} aria-hidden />
          </IconButton>
        )}
      </div>
      {reason && (
        <p className="keep-going-reason">
          <WithCode text={reason} />
        </p>
      )}
      {message && (
        <p className="keep-going-message" role="alert">
          {message}
        </p>
      )}
      {open && (
        <div className="keep-going-details" id={`keep-going-${conversationId}`}>
          {editing === null ? (
            <div className="keep-going-line">
              <span className={done ? undefined : 'keep-going-muted'}>
                {done ? (
                  <WithCode text={done} />
                ) : (
                  'Row-Bot says what done looks like in its first step.'
                )}
              </span>
              {shown.status !== 'completed' && (
                <IconButton
                  label="Change Done when"
                  size="sm"
                  disabled={busy}
                  onClick={() => setEditing(shown.done_means)}
                >
                  <Pencil size={14} aria-hidden />
                </IconButton>
              )}
            </div>
          ) : (
            // Inside the composer's form: Enter saves here and never sends.
            <div
              className="keep-going-line"
              role="group"
              aria-label="Done when"
            >
              <Input
                aria-label="Done when"
                value={editing}
                maxLength={1000}
                placeholder="Every test in tests/ passes"
                autoFocus
                onChange={(event) => setEditing(event.currentTarget.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault();
                    void saveDoneWhen();
                  } else if (event.key === 'Escape') {
                    event.preventDefault();
                    event.stopPropagation();
                    setEditing(null);
                  }
                }}
              />
              <IconButton
                label="Save"
                size="sm"
                disabled={busy || !editing.trim()}
                onClick={() => void saveDoneWhen()}
              >
                <Check size={14} aria-hidden />
              </IconButton>
              <IconButton
                label="Cancel"
                size="sm"
                onClick={() => setEditing(null)}
              >
                <X size={14} aria-hidden />
              </IconButton>
            </div>
          )}
          {checkLine && (
            <div
              className="keep-going-line keep-going-check"
              data-tone={checkLine.tone}
              role="status"
            >
              <checkLine.icon
                size={14}
                aria-hidden
                className={checkLine.busy ? 'keep-going-spin' : undefined}
              />
              <span>
                <WithCode text={checkLine.text} />
              </span>
              {!checkLine.busy && <CheckOutput goal={shown} />}
            </div>
          )}
          {offered && (
            <Button
              variant="ghost"
              className="keep-going-offer"
              disabled={busy}
              onClick={(event) => void offerCheck(offered, event.currentTarget)}
            >
              <ShieldCheck size={14} aria-hidden />
              <span>
                <WithCode text={`Check with \`${offered}\``} />
              </span>
            </Button>
          )}
        </div>
      )}
    </section>
  );
}
