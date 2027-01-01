import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import {
  Ban,
  Check,
  ChevronDown,
  CircleAlert,
  ListChecks,
  LoaderCircle,
  RotateCcw,
  X,
} from 'lucide-react';
import type {
  TranscriptTraceGroup,
  TranscriptTraceItem,
} from '../../api/types';
import { useRuntime } from '../../runtime';
import { Button, CopyGlyph, useCopyFeedback } from '../../ui/primitives';
import SafeMarkdown from './chat-parity-markdown';
import { TEACH_ICON, useTeach } from '../learning/chat-learning';
import { AppIcon } from '../apps/parts';
import {
  BrowserStepDone,
  basketOfSteps,
  siteOfSteps,
} from '../browser/BrowserThumbnail';
import {
  activityLabel,
  approvedWithoutYou,
  computerPause,
  formatElapsed,
  isAttention,
  isCorrected,
  keyArgument,
  orderedSteps,
  refusalOf,
  skipReason,
  splitApproval,
  stepElapsed,
  stepIcon,
  stepVerb,
  videoWatchCost,
  summarizeActivity,
} from './tool-activity';

const MAX_RESULT_PAGES = 20;

// Durations are observed by this client while a step runs. Durable rows carry
// no timing, so steps that finished before this page loaded show none. Time a
// step spent waiting for your approval is kept apart from its run (B235).
const timing = new Map<
  string,
  { start: number; end?: number; waitStart?: number; waited?: number }
>();
function observeTiming(steps: TranscriptTraceItem[], now: number) {
  let changed = false;
  for (const step of steps) {
    const known = timing.get(step.call_id);
    if (step.status === 'pending') {
      if (!known) {
        timing.set(step.call_id, { start: now });
        changed = true;
      }
    } else if (known && known.end === undefined) {
      known.end = now;
      changed = true;
    }
  }
  while (timing.size > 512) timing.delete(timing.keys().next().value!);
  return changed;
}
/** An approval holds the turn: the steps still running are waiting on it. */
function observeWaiting(waiting: boolean, now: number) {
  for (const span of timing.values()) {
    if (span.end !== undefined) continue;
    if (waiting) span.waitStart ??= now;
    else if (span.waitStart !== undefined) {
      span.waited = (span.waited ?? 0) + now - span.waitStart;
      span.waitStart = undefined;
    }
  }
}
/** How long after this client saw a step finish its glyph still draws in. */
const FRESH_FINISH_MS = 2500;
/**
 * True when this client watched the step run and saw it finish moments ago.
 * A reload or a later visit never replays the motion: durable rows carry no
 * timing, and old observations are too old.
 */
function finishedMoments(step: TranscriptTraceItem, now: number) {
  const end = timing.get(step.call_id)?.end;
  return end !== undefined && now - end < FRESH_FINISH_MS;
}
function stepDuration(step: TranscriptTraceItem) {
  return stepElapsed(timing.get(step.call_id));
}
/** Row-Bot's question card: answered, never approved (R7). */
function asksPerson(step: TranscriptTraceItem) {
  return step.canonical_name === 'ask_person';
}
/** "Waited 19.8s for approval · ran 0.2s", when this client saw the wait. */
function approvalTiming(step: TranscriptTraceItem) {
  const value = timing.get(step.call_id);
  if (value?.waited === undefined) return { ran: null, text: '' };
  const waited = `Waited ${formatElapsed(value.waited)} for ${asksPerson(step) ? 'your answer' : 'approval'}`;
  if (value.end === undefined || step.status === 'cancelled')
    return { ran: null, text: waited };
  const ran = Math.max(0, value.end - value.start - value.waited);
  return { ran, text: `${waited} · ran ${formatElapsed(ran)}` };
}

// What the person opened stays open when the live row gives way to the stored
// one as the turn ends, or when the row scrolls away and back.
const opened = new Set<string>();
function useKeptOpen(key: string) {
  const details = useRef<HTMLDetailsElement>(null);
  useLayoutEffect(() => {
    if (details.current && opened.has(key)) details.current.open = true;
  }, [key]);
  const keep = (open: boolean) => {
    opened.delete(key);
    if (open) opened.add(key);
    while (opened.size > 512) opened.delete(opened.values().next().value!);
  };
  return [details, keep] as const;
}

/** A finished job's check (5.6): when this client saw it begin and end. */
const checks = new Map<string, { start: number; end?: number }>();
function useCheckTiming(id: string | undefined, running: boolean) {
  const [, setVersion] = useState(0);
  useLayoutEffect(() => {
    if (!id) return;
    const known = checks.get(id);
    if (running && !known) checks.set(id, { start: Date.now() });
    else if (!running && known && known.end === undefined)
      known.end = Date.now();
    else return;
    while (checks.size > 64) checks.delete(checks.keys().next().value!);
    setVersion((value) => value + 1);
  }, [id, running]);
  return id ? checks.get(id) : undefined;
}

function prettyInput(value: string) {
  try {
    const input: unknown = JSON.parse(value);
    if (!input || typeof input !== 'object' || Array.isArray(input))
      return JSON.stringify(input, null, 2);
    // The server's own note for the step's line, never an argument (T29).
    const { scripts_app: note, ...shown } = input as Record<string, unknown>;
    return note && !Object.keys(shown).length
      ? ''
      : JSON.stringify(shown, null, 2);
  } catch {
    return value;
  }
}

function specialization(item: TranscriptTraceItem) {
  const value = item.specialization;
  if (!value) return null;
  if (value.kind === 'skill_load')
    return (
      <p className="trace-specialization">
        Skill · {value.display_name || value.skill_id}
        {value.newly_active ? ' activated' : ' already active'}
      </p>
    );
  // The agents a turn started show as live stubs under the turn (B241).
  if (value.kind === 'delegated_agent') return null;
  // Generated media renders once, inline with the answer (B22); the step
  // only says what it produced.
  const count = (value.media ?? []).length;
  const kind = value.media_kind || 'result';
  return (
    <div className="trace-specialization trace-media">
      {count > 0 && (
        <p>
          Created {count} {kind}
          {count === 1 ? '' : 's'} · shown in the conversation
        </p>
      )}
      {value.error_code ? (
        <p role="alert">The generated media is unavailable.</p>
      ) : null}
    </div>
  );
}

function StepNode({ item }: { item: TranscriptTraceItem }) {
  // A step this client watched finish settles in; history never animates.
  const [fresh, setFresh] = useState(false);
  const previous = useRef(item.status);
  useLayoutEffect(() => {
    const was = previous.current;
    previous.current = item.status;
    if (item.status === 'pending') return;
    if (was === 'pending' || finishedMoments(item, Date.now())) setFresh(true);
  }, [item]);
  if (item.status === 'pending')
    return (
      <span className="activity-node" data-state="running" aria-hidden>
        <LoaderCircle className="activity-spinner" />
      </span>
    );
  // Refused or stopped: it never ran or finished, and it is no failure (B234).
  if (item.status === 'cancelled' || item.status === 'blocked')
    return (
      <span className="activity-node" data-state="skipped" aria-hidden>
        <Ban />
      </span>
    );
  if (isAttention(item.status))
    return (
      <span className="activity-node" data-state="failed" aria-hidden>
        {item.status === 'uncertain' ? <CircleAlert /> : <X />}
      </span>
    );
  const Icon = stepIcon(item.canonical_name);
  return (
    <span className="activity-node" data-state="done" aria-hidden>
      <Icon className={fresh ? 'icon-draw-settle' : undefined} />
    </span>
  );
}

/**
 * A call the model got wrong and was told to send again (U11): one quiet
 * line with nothing to open. The model read the error; the person needn't.
 */
function CorrectedStep() {
  return (
    <li className="activity-step" data-trace-status="corrected">
      <div className="activity-step-quiet">
        <span className="activity-node" data-state="corrected" aria-hidden>
          <RotateCcw />
        </span>
        <span className="activity-step-text">
          <span className="activity-step-verb">
            Row-Bot corrected its request
          </span>
        </span>
      </div>
    </li>
  );
}

function TraceItem({
  conversation,
  item,
}: {
  conversation: string;
  item: TranscriptTraceItem;
}) {
  const { controller, platform } = useRuntime();
  // Teach Row-Bot about a step that failed (Learning preview, when it uses this chat).
  const teach = useTeach();
  const [open, setOpen] = useState(false);
  const [text, setText] = useState(item.safe_summary);
  const [cursor, setCursor] = useState<string | undefined>();
  const [pages, setPages] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [copyStatus, setCopyStatus] = useState('');
  const [resultCopied, setResultCopied] = useCopyFeedback();
  const request = useRef<AbortController | null>(null);
  const generation = useRef(0);
  const attempted = useRef(false);
  const [details, keepOpen] = useKeptOpen(`${conversation}:${item.call_id}`);
  const loadRef = useRef<(nextCursor?: string) => Promise<void>>(
    async () => {},
  );

  useEffect(() => {
    generation.current++;
    request.current?.abort();
    request.current = null;
    attempted.current = false;
    setText(item.safe_summary);
    setCursor(undefined);
    setPages(0);
    setBusy(false);
    setError('');
    setCopyStatus('');
    if (details.current?.open && item.content_ref) void loadRef.current();
    const activeRequest = request;
    const activeGeneration = generation;
    return () => {
      activeGeneration.current++;
      activeRequest.current?.abort();
    };
  }, [
    conversation,
    details,
    item.item_id,
    item.result_message_id,
    item.content_ref,
    item.safe_summary,
  ]);

  async function load(nextCursor?: string) {
    if (!item.content_ref || request.current) return;
    if (!nextCursor) attempted.current = true;
    const abort = new AbortController();
    const current = ++generation.current;
    request.current = abort;
    setBusy(true);
    setError('');
    try {
      const page = await controller.messageText(
        conversation,
        item.content_ref,
        nextCursor,
        abort.signal,
      );
      if (abort.signal.aborted || current !== generation.current) return;
      const value = new TextDecoder().decode(
        Uint8Array.from(atob(page.data), (character) =>
          character.charCodeAt(0),
        ),
      );
      setText((previous) => (nextCursor ? `${previous}${value}` : value));
      setCursor(page.has_more ? (page.next_cursor ?? undefined) : undefined);
      setPages((count) => count + 1);
    } catch {
      if (!abort.signal.aborted && current === generation.current)
        setError(
          'Public result could not be loaded. Showing the available text.',
        );
    } finally {
      if (current === generation.current) {
        request.current = null;
        setBusy(false);
      }
    }
  }
  loadRef.current = load;

  function toggle(isOpen: boolean) {
    setOpen(isOpen);
    keepOpen(isOpen);
    if (isOpen && item.content_ref && !attempted.current && !request.current)
      void load();
    if (!isOpen) {
      attempted.current = false;
      if (request.current) {
        generation.current++;
        request.current.abort();
        request.current = null;
        setBusy(false);
      }
    }
  }

  // The approval line shows on its own, apart from the result (B235).
  const approval = splitApproval(item.safe_summary);
  const body = splitApproval(text).body;
  async function copy() {
    try {
      const ok = (await platform.writeClipboard(body)).status === 'ok';
      setResultCopied(ok);
      setCopyStatus(ok ? 'Result copied.' : 'Copy is unavailable.');
    } catch {
      setCopyStatus('Copy is unavailable.');
    }
  }

  const argument = keyArgument(item.safe_input);
  const input = item.safe_input ? prettyInput(item.safe_input) : '';
  const wait = approvalTiming(item);
  // A step that waited for you shows its run, not the wait.
  const duration = wait.text ? wait.ran : stepDuration(item);
  // Refused by the person, the chat's level or a rule (U69), or stopped.
  const reason = refusalOf(item)?.tag ?? skipReason(item);
  const decidedBy = approvedWithoutYou(approval.approval);
  const paused = computerPause(item.canonical_name, item.safe_summary);
  const cost = videoWatchCost(item.canonical_name, item.safe_summary);
  return (
    <li className="activity-step" data-trace-status={item.status}>
      <details
        ref={details}
        className="activity-step-details"
        data-trace-status={item.status}
        onToggle={(event) => toggle(event.currentTarget.open)}
      >
        <summary
          onClick={(event) =>
            toggle(
              !(event.currentTarget.parentElement as HTMLDetailsElement).open,
            )
          }
        >
          <StepNode item={item} />
          <span className="activity-step-text">
            <span className="activity-step-verb">
              {item.app && (
                <span className="activity-step-app">
                  <AppIcon icon={item.app.icon} size={14} />
                  {item.app.name}
                  {item.app.tool ? (
                    <span aria-hidden> · </span>
                  ) : (
                    <span className="visually-hidden">: </span>
                  )}
                </span>
              )}
              {stepVerb(
                item.canonical_name,
                item.status,
                item.app,
                approval.body,
              )}
              {reason && <span className="activity-step-tag">{reason}</span>}
              {!reason && decidedBy && (
                <span className="activity-step-tag">{decidedBy}</span>
              )}
            </span>
            {argument ? (
              <>
                {/* Read as "Saving a memory · person", never run together. */}
                <span className="visually-hidden"> · </span>
                <span className="activity-step-arg">{argument}</span>
              </>
            ) : (
              !open &&
              !paused &&
              !cost &&
              approval.body && (
                <span className="activity-step-preview">{approval.body}</span>
              )
            )}
            {/* A video watched on the person's key: who watched it and about what it cost (W4, D5). */}
            {cost && (
              <>
                <span className="visually-hidden"> · </span>
                <span className="activity-step-preview">{cost}</span>
              </>
            )}
            {/* The pause in the person's words, then what the step did after it, never hidden (R24). */}
            {paused && (
              <>
                <span className="visually-hidden"> · </span>
                <span className="activity-step-preview">
                  {open || !paused.rest
                    ? paused.said
                    : `${paused.said} · ${paused.rest}`}
                </span>
              </>
            )}
          </span>
          {duration !== null && (
            <span className="activity-step-duration">
              {formatElapsed(duration)}
            </span>
          )}
        </summary>
        <div className="activity-step-body">
          <p className="activity-step-tool">
            <span className="visually-hidden">Tool </span>
            <code>{item.canonical_name}</code>
            <span className="activity-step-status">{item.status}</span>
          </p>
          {(approval.approval || wait.text) && (
            <p className="activity-step-approval">
              <span className="activity-step-label">
                {asksPerson(item) ? 'Answer' : 'Approval'}
              </span>
              {approval.approval && <span>{approval.approval}</span>}
              {wait.text && (
                <span className="activity-step-wait">{wait.text}</span>
              )}
            </p>
          )}
          {specialization(item)}
          {input && (
            <div className="trace-input">
              <span className="activity-step-label">Arguments</span>
              <pre>{input}</pre>
            </div>
          )}
          <div className="trace-result-heading">
            <span className="activity-step-label">Result</span>
            {body && (
              <Button
                variant="ghost"
                className="activity-copy"
                onClick={() => void copy()}
              >
                <CopyGlyph copied={resultCopied} size={14} /> Copy result
              </Button>
            )}
          </div>
          {body && <pre className="trace-output">{body}</pre>}
          {busy && <small role="status">Loading public result…</small>}
          {error && <p role="alert">{error}</p>}
          {error && item.content_ref && (
            <Button disabled={busy} onClick={() => void load(cursor)}>
              Retry public result
            </Button>
          )}
          {copyStatus && <small role="status">{copyStatus}</small>}
          {cursor && pages < MAX_RESULT_PAGES && (
            <Button disabled={busy} onClick={() => void load(cursor)}>
              Load next result page
            </Button>
          )}
          {cursor && pages >= MAX_RESULT_PAGES && (
            <small>Result display limited to {MAX_RESULT_PAGES} pages.</small>
          )}
          {teach && isAttention(item.status) && (
            <Button
              variant="ghost"
              className="activity-copy"
              onClick={() => teach({ toolCallId: item.call_id })}
            >
              <TEACH_ICON size={14} aria-hidden /> Teach Row-Bot
            </Button>
          )}
        </div>
      </details>
    </li>
  );
}

export type LiveActivity = {
  /** The response is still being produced. */
  running: boolean;
  /** The model signalled private reasoning. */
  thinking?: boolean;
  /** A tool call is still being written, e.g. "Writing a page · 12 KB" (B324). */
  writing?: string;
  /** A document is being read in full: "Reading section 12 of 41" (H4). */
  reading?: string;
  /** An approval is holding the run. */
  waiting?: boolean;
  /** What holds it is Row-Bot's question: it waits for an answer, not an approval (R7). */
  asking?: boolean;
  /** The run is paused while the person uses the computer. */
  paused?: boolean;
  /** Stop was requested and the worker is finishing. */
  stopping?: boolean;
  /** When this client saw the run start (Date.now()). */
  startedAt?: number;
  /** Answer text is streaming: it is newer than any tool or reasoning event. */
  answering?: boolean;
  /** The chat's model runs on this computer (or the user's own server). */
  local?: boolean;
  /** What the silent first wait is: the memories, or a local model's own (P1-6c). */
  modelWait?: 'memories' | 'checking' | 'loading' | 'reading';
  /** Its tool waits for the code folder, where another chat works. */
  folderWait?: boolean;
};

/** What holds the turn on screen: an approval, or Row-Bot's question. */
export type HeldTurn = '' | 'approval' | 'question';

/** These steps check a finished job against the request, before its answer. */
export type FinalCheck = {
  /** The message the check began from. */
  id: string;
  /** The answer it had then: shown above the steps, and the answer again if the check is stopped. */
  answer: string;
};

/**
 * A local model's silent first wait (launch P1-6): it may be loading into
 * memory or reading a long prompt. Its server says which for Row-Bot's own
 * llama.cpp and Ollama (P1-6c); for any other, the line says only what is
 * true of both.
 */
const LOCAL_WAIT = {
  text: 'Waiting for the model…',
  said: 'Waiting for the model',
};
const MODEL_WAIT = {
  // Row-Bot's own look-up, before the model is asked.
  memories: {
    text: 'Looking through your memories…',
    said: 'Looking through your memories',
  },
  checking: {
    text: 'Checking the model before its first answer…',
    said: 'Checking the model before its first answer',
  },
  loading: { text: 'Loading the model…', said: 'Loading the model' },
  reading: { text: 'Reading your message…', said: 'Reading your message' },
} as const;

const CHECKING = 'Checking it against your request';

/** A tool of this turn waits its turn in the chat's code folder. */
const CODE_FOLDER_WAIT = 'Waiting for the code folder: it is in use';

/** A command that scripts another Mac app waits this long before its line says why that may be. */
const MAC_PERMISSION_AFTER_MS = 10_000;
const MAC_PERMISSION = "macOS may be asking for permission on the Mac's screen";
/**
 * A command that scripts other Mac apps (osascript) and doesn't return: macOS
 * shows its permission box on the Mac's own screen, and the command waits for
 * the answer. Time spent on Row-Bot's own approval doesn't count.
 */
function mayWaitForMacPermission(step: TranscriptTraceItem) {
  const span = timing.get(step.call_id);
  return (
    /^(?:run_command|shell|developer_run_command)$/.test(step.canonical_name) &&
    // The server never sends a command, only that it scripts an app.
    (step.safe_input ?? '').includes('"scripts_app":true') &&
    span !== undefined &&
    Date.now() - span.start - (span.waited ?? 0) >= MAC_PERMISSION_AFTER_MS
  );
}

function useElapsed(startedAt: number | undefined, active: boolean) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!active || startedAt === undefined) return;
    setNow(Date.now());
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [active, startedAt]);
  return active && startedAt !== undefined ? Math.max(0, now - startedAt) : 0;
}

/**
 * The live line's current thinking stretch (B233): when it began (the run's
 * start for the first), and how long it took once answer text arrived. A
 * tool step takes over the line, so it forgets the time.
 */
function useThinkingPhase(
  thinking: boolean,
  answering: boolean,
  tools: boolean,
  runStart: number | undefined,
) {
  const [phase, setPhase] = useState<{
    thinking: boolean;
    start?: number;
    took?: number;
  }>({ thinking: false });
  useLayoutEffect(() => {
    const now = Date.now();
    setPhase((was) => {
      if (thinking && !was.thinking)
        return {
          thinking: true,
          start: was.start === undefined ? (runStart ?? now) : now,
        };
      if (!thinking && was.thinking)
        return {
          thinking: false,
          start: was.start,
          took: answering && !tools ? now - was.start! : undefined,
        };
      if (tools && was.took !== undefined) return { ...was, took: undefined };
      return was;
    });
  }, [thinking, answering, tools, runStart]);
  return phase;
}

/**
 * One quiet line per turn ("Used 3 tools · 8.4s"). While work runs it reads
 * as live, gently pulsing text; expanded it becomes a step timeline with human
 * verbs, the key argument, duration and status. Step details load on demand.
 */
export default function TranscriptTrace({
  conversation,
  groups,
  live,
  computer = '',
  browser = '',
  offerBrowser = false,
  held = '',
  check,
  children,
}: {
  conversation: string;
  groups: TranscriptTraceGroup[];
  live?: LiveActivity;
  /** A finished turn that used Row-Bot's browser: "Used the browser · site" opens its pane (U16). */
  offerBrowser?: boolean;
  /**
   * What computer use is doing now ("Using Microsoft Edge", "Waiting for your
   * OK"): a computer step in progress says it, as the browser's step names its action.
   */
  computer?: string;
  /** What Row-Bot's browser waits on now ("Waiting for your bank"): the live step line says it. */
  browser?: string;
  /** A saved step that still waits says so: after a reload it's here, not on the live line. */
  held?: HeldTurn;
  check?: FinalCheck;
  /** Always-visible content anchored below the row, such as an approval. */
  children?: ReactNode;
}) {
  const steps = orderedSteps(groups);
  const [disclosure, keepOpen] = useKeptOpen(
    `${conversation}:steps:${check?.id ?? steps[0]?.call_id}`,
  );
  const summary = summarizeActivity(groups);
  // Streaming answer text settles the live line: nothing spins below it.
  const answering = Boolean(live?.answering) && summary.pending === 0;
  const running = (Boolean(live?.running) && !answering) || summary.pending > 0;
  const holding = Boolean(live?.stopping || live?.paused || live?.waiting);
  const thinking = running && !steps.length && !holding && !check;
  const phase = useThinkingPhase(
    thinking,
    answering,
    steps.length > 0,
    live?.startedAt,
  );
  // Like the running seconds, a thought under a second is not worth a line.
  const thought =
    answering && !steps.length && !check && (phase.took ?? 0) >= 1000
      ? phase.took!
      : null;
  const waiting = live
    ? Boolean(live.waiting)
    : Boolean(held) && summary.pending > 0;
  const [, setTimingVersion] = useState(0);
  const signature = steps
    .map((step) => `${step.call_id}:${step.status}`)
    .join();
  useLayoutEffect(() => {
    if (observeTiming(steps, Date.now()))
      setTimingVersion((value) => value + 1);
    // The signature captures every status change that matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signature]);
  // After the steps above are known: one can arrive with its approval already up.
  useLayoutEffect(() => {
    if (live) observeWaiting(waiting, Date.now());
    // Only the live row knows when an approval holds the turn.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [waiting, signature]);
  const checked = useCheckTiming(check?.id, running || waiting);
  const elapsed = useElapsed(
    check ? checked?.start : thinking ? phase.start : live?.startedAt,
    running,
  );
  // Before a local model's first word or thought, say it waits on the model.
  const silent =
    running &&
    Boolean(live?.local || live?.modelWait) &&
    !live?.thinking &&
    !steps.length
      ? live?.modelWait
        ? MODEL_WAIT[live.modelWait]
        : LOCAL_WAIT
      : null;
  const durations = steps.map(stepDuration);
  const measured = check
    ? checked?.end === undefined
      ? null
      : checked.end - checked.start
    : !running && steps.length && durations.every((value) => value !== null)
      ? (() => {
          const spans = steps.map((step) => timing.get(step.call_id)!);
          return (
            Math.max(...spans.map((span) => span.end!)) -
            Math.min(...spans.map((span) => span.start))
          );
        })()
      : null;
  // A step that was refused or stopped is no failure (B234).
  const status = running
    ? 'pending'
    : check
      ? 'succeeded' // A check that finds something wrong has done its work.
      : summary.failed
        ? 'failed'
        : summary.skipped
          ? 'skipped'
          : 'succeeded';
  // The turn's check draws itself when this client watched it finish (the
  // live row and the stored row that replaces it share the step timing).
  const [drawCheck, setDrawCheck] = useState(false);
  useLayoutEffect(() => {
    if (status !== 'succeeded') return;
    const now = Date.now();
    if (steps.some((step) => finishedMoments(step, now))) setDrawCheck(true);
    // The signature captures every status change that matters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status, signature]);
  const current = summary.current;
  // A computer step names no argument: its action or typed text says nothing plain.
  const computing = Boolean(
    current && /^computer(?:[ _]activity)?$/i.test(current.canonical_name),
  );
  // Between its steps, the live row of a turn using the computer still says so.
  const computerLine =
    computing || (live && running && !current) ? computer : '';
  // A question card holds the turn for an answer, never an approval (R7).
  const waitingWords =
    live?.asking ||
    (!live && held === 'question') ||
    (current && asksPerson(current))
      ? 'Waiting for your answer'
      : 'Waiting for your approval';
  const macPermission = current && !waiting && mayWaitForMacPermission(current);
  const text = live?.stopping
    ? 'Stopping…'
    : computerLine
      ? computerLine
      : live?.paused
        ? 'Paused while you use the computer'
        : waiting
          ? waitingWords
          : check
            ? running
              ? live?.folderWait
                ? CODE_FOLDER_WAIT
                : CHECKING
              : 'Checked against your request'
            : browser && running
              ? browser
              : running && live?.folderWait
                ? CODE_FOLDER_WAIT
                : macPermission
                  ? MAC_PERMISSION
                  : current && live?.reading
                    ? `${live.reading}…`
                    : current
                      ? [
                          current.app?.tool
                            ? `${current.app.name} · ${current.app.tool}`
                            : stepVerb(current.canonical_name, 'pending'),
                          computing ? '' : keyArgument(current.safe_input),
                        ]
                          .filter(Boolean)
                          // "Saving a memory · person": the detail apart from the verb.
                          .join(' · ')
                      : running && live?.writing
                        ? `${live.writing}…`
                        : silent
                          ? silent.text
                          : running && (live?.thinking || !steps.length)
                            ? 'Thinking…'
                            : running
                              ? `Working · ${summary.total} ${summary.total === 1 ? 'tool' : 'tools'} so far`
                              : activityLabel(summary);
  // Screen readers hear the state change, never the ticking seconds.
  const announcement = !live
    ? ''
    : live.stopping
      ? 'Stopping'
      : computerLine
        ? computerLine
        : live.paused
          ? 'Paused while you use the computer'
          : live.waiting
            ? waitingWords
            : running && live.folderWait
              ? CODE_FOLDER_WAIT
              : check && running
                ? CHECKING
                : browser && running
                  ? browser
                  : macPermission
                    ? MAC_PERMISSION
                    : current
                      ? current.app?.tool
                        ? `${current.app.name} · ${current.app.tool}`
                        : stepVerb(current.canonical_name, 'pending')
                      : answering
                        ? 'Answering'
                        : silent
                          ? silent.said
                          : running
                            ? live.thinking || !steps.length
                              ? 'Thinking'
                              : 'Working'
                            : '';
  // A finished turn that used Row-Bot's browser offers its pane, as the live step did (U16).
  const usedBrowser =
    offerBrowser &&
    !live &&
    steps.some((step) => step.group_kind === 'browser');
  if (!steps.length && !check && !running && thought === null && !children)
    return null;
  return (
    <div
      className="activity-row"
      data-trace-status={status}
      aria-label={steps.length || check ? 'Tool activity' : 'Activity'}
      role="group"
    >
      {steps.length > 0 || check ? (
        <details
          ref={disclosure}
          className="activity-disclosure"
          onToggle={(event) => {
            // A step's own toggle bubbles here in React.
            if (event.target === event.currentTarget)
              keepOpen(event.currentTarget.open);
          }}
        >
          <summary className="activity-summary">
            <span className="activity-summary-icon" aria-hidden>
              {running ? (
                <LoaderCircle className="activity-spinner" />
              ) : check ? (
                <ListChecks />
              ) : summary.failed ? (
                <CircleAlert />
              ) : summary.skipped ? (
                <Ban />
              ) : (
                <Check className={drawCheck ? 'icon-draw' : undefined} />
              )}
            </span>
            <span
              className="activity-summary-text"
              data-live={running ? 'true' : undefined}
              data-whole={
                text === MAC_PERMISSION || Boolean(check) || undefined
              }
            >
              {text}
            </span>
            {!running && !check && (
              <span className="activity-glyphs" aria-hidden>
                {summary.icons.map((Icon, index) => (
                  <Icon key={index} />
                ))}
              </span>
            )}
            {(running ? elapsed >= 1000 : measured !== null) && (
              <span className="activity-duration">
                {formatElapsed(running ? elapsed : measured!)}
              </span>
            )}
            <ChevronDown className="activity-chevron" aria-hidden />
          </summary>
          <ol className="activity-steps" aria-label="Steps">
            {check && (
              <li className="activity-first-answer">
                <span className="activity-step-verb">
                  {running || waiting
                    ? 'The answer so far'
                    : 'The answer before the check'}
                </span>
                <SafeMarkdown text={check.answer} />
              </li>
            )}
            {steps.map((item) =>
              isCorrected(item) ? (
                <CorrectedStep key={item.item_id} />
              ) : (
                <TraceItem
                  conversation={conversation}
                  item={item}
                  key={item.item_id}
                />
              ),
            )}
          </ol>
        </details>
      ) : running ? (
        <p className="activity-summary activity-summary-static">
          <span className="activity-summary-icon" aria-hidden>
            <LoaderCircle className="activity-spinner" />
          </span>
          <span className="activity-summary-text" data-live="true">
            {text}
          </span>
          {elapsed >= 1000 && (
            <span className="activity-duration">{formatElapsed(elapsed)}</span>
          )}
        </p>
      ) : (
        thought !== null && (
          <p className="activity-summary activity-summary-static">
            <span className="activity-summary-text">
              Thought for {formatElapsed(thought)}
            </span>
          </p>
        )
      )}
      {live && (
        <span className="visually-hidden" role="status">
          {announcement}
        </span>
      )}
      {usedBrowser && (
        <BrowserStepDone
          conversationId={conversation}
          site={siteOfSteps(steps)}
          basket={basketOfSteps(steps)}
        />
      )}
      {children}
    </div>
  );
}
