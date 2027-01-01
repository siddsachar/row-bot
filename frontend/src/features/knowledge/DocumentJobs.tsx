import { useEffect, useState, useSyncExternalStore } from 'react';
import { CircleX, Eye, Files, RefreshCw } from 'lucide-react';
import { Button, IconButton } from '../../ui/primitives';
import { clientError } from '../../api/errors';
import {
  batchTitle,
  documentFailure,
  jobStatus,
  terminalBatch as terminal,
} from './document-words';

export type DocumentQueueItem = {
  id: string;
  batch_id: string | null;
  name: string;
  status: string;
  stage: string | null;
  pause_requested: boolean;
  cancel_requested: boolean;
  attempt: number | null;
  index_current: number | null;
  index_total: number | null;
  extraction_current: number | null;
  extraction_total: number | null;
  error_code: string | null;
  revision: string;
  /** A batch's document count; its name is its first document's. */
  document_count?: number | null;
  /** A batch's failed documents; one failure pauses the rest (B330). */
  failed_count?: number | null;
  /** Why Row-Bot stopped a batch, or what a queued one waits for. */
  reason?:
    | 'restarted'
    | 'changed'
    | 'approval'
    | 'saving'
    | 'asks'
    | 'no_model'
    | 'other_process'
    | null;
  /** Who a waiting batch would be sent to, when that isn't this computer. */
  sends_to?: string | null;
};
/** Whether a batch waits for the person's go-ahead, although they already started or retried it. */
export const waitsForYou = (item: DocumentQueueItem) =>
  item.status === 'paused' && !!item.reason && !item.cancel_requested;
/** How often the queue reads itself again while documents are being added. */
export const QUEUE_POLL_MS = 3000;
const BATCH_STATUS: Record<string, string> = {
  staging: 'Upload not finished',
  queued: 'Queued',
  running: 'Processing',
  paused: 'Paused',
  completed: 'Completed',
  completed_with_errors: 'Completed with errors',
  cancelled: 'Cancelled',
};
const STOPPED: Record<string, string> = {
  restarted: 'Stopped when Row-Bot closed',
  changed: 'Stopped · the model or a setting changed since you started it',
  approval: 'Stopped · Row-Bot needs your go-ahead again',
  saving: 'Read, but search over what it learned isn’t ready',
};
function batchStatus(
  item: DocumentQueueItem,
  memoryOff: boolean,
  behind = false,
) {
  const status = BATCH_STATUS[item.status] ?? item.status;
  if (item.cancel_requested && !terminal.has(item.status))
    return `${status} · cancelling`;
  // A failed document pauses the rest of its batch for the person to decide (B330).
  // The words name the button beside them, and one document has no rest (U102).
  const next = !item.id.startsWith('client_')
    ? 'Resume'
    : memoryOff
      ? 'Make searchable'
      : 'Start reading';
  const them = (item.document_count ?? 1) > 1 ? 'them' : 'it';
  if (item.status === 'paused' && item.reason === 'asks') {
    if (!item.sends_to) return `Waits for you. ${next} continues it.`;
    return memoryOff
      ? `Waits for you: making ${them} searchable sends ${them} to ${item.sends_to}`
      : `Waits for you: reading sends ${them} to ${item.sends_to}`;
  }
  if (item.status === 'paused' && item.reason === 'no_model')
    return `Waits for you: ${memoryOff ? `making ${them} searchable` : 'reading'} needs a model. Choose one first.`;
  if (item.status === 'paused' && item.failed_count) {
    const failed = `${status} · ${item.failed_count} failed`;
    if (item.failed_count >= (item.document_count ?? Infinity)) return failed;
    // With memory off no button reads anything, Resume included.
    if (!memoryOff) return `${failed} · ${next} reads the rest`;
    return next === 'Resume'
      ? `${failed} · Resume makes the rest searchable`
      : `${failed} · ${next} takes the rest`;
  }
  if (item.status === 'paused' && item.reason && STOPPED[item.reason])
    return `${STOPPED[item.reason]}. ${next} ${item.sends_to ? `sends ${them} to ${item.sends_to}` : 'continues it'}.`;
  if (item.status === 'queued' && item.reason === 'other_process')
    return `${status} · waits for another Row-Bot that is still closing`;
  if (item.status === 'queued' && behind)
    return `${status} · after the one being read now`;
  // A reviewed upload waits, paused, until the person starts reading it (5.6 P4):
  // the same words as its documents and the project card.
  if (item.status === 'paused' && item.id.startsWith('client_'))
    return 'Not read yet';
  return status;
}

export type DocumentQueuePage = {
  revision: string;
  items: DocumentQueueItem[];
  total: number | null;
  next_cursor: string | null;
  availability: 'available' | 'missing' | 'unavailable';
};
export type DocumentJobAction =
  | 'document.batch.pause'
  | 'document.batch.resume'
  | 'document.batch.cancel'
  | 'document.job.cancel'
  | 'document.job.retry'
  | 'document.jobs.clear_finished';
export type DocumentControlReview = {
  review_id: string;
  action: DocumentJobAction;
  target_id: string | null;
  batch_ids: string[];
  revision: string;
  intent_digest: string;
  provider_work: boolean;
  retains_work: boolean;
};
export type DocumentControlCommand = {
  command_id: string;
  type: DocumentJobAction;
  payload: Record<string, unknown>;
};
export type DocumentControlReceipt = {
  command_id: string;
  status: 'completed' | 'rejected' | 'partial';
  code?: string;
  outcome?:
    'paused' | 'resumed' | 'cancellation_requested' | 'retried' | 'cleared';
  target_id?: string | null;
  batch_ids?: string[];
  saved_status?: string | null;
  count?: number;
  retained_work?: boolean;
};
export type DocumentJobsTransport = {
  batches(cursor?: string): Promise<DocumentQueuePage>;
  jobs(batchId: string, cursor?: string): Promise<DocumentQueuePage>;
  review(
    action: DocumentJobAction,
    payload: Record<string, unknown>,
  ): Promise<DocumentControlReview>;
  execute(command: DocumentControlCommand): Promise<DocumentControlReceipt>;
  receipt(commandId: string): Promise<DocumentControlReceipt>;
};
type State = {
  batches: DocumentQueuePage | null;
  jobs: DocumentQueuePage | null;
  batchId: string | null;
  selected: string[];
  review: DocumentControlReview | null;
  receipt: DocumentControlReceipt | null;
  busy: boolean;
  pending: boolean;
  revoked: boolean;
  error: string;
};
const outcomes: Record<DocumentJobAction, DocumentControlReceipt['outcome']> = {
  'document.batch.pause': 'paused',
  'document.batch.resume': 'resumed',
  'document.batch.cancel': 'cancellation_requested',
  'document.job.cancel': 'cancellation_requested',
  'document.job.retry': 'retried',
  'document.jobs.clear_finished': 'cleared',
};

/** A confirmed action's outcome, in words. */
function outcomeWords(receipt: DocumentControlReceipt) {
  switch (receipt.outcome) {
    case 'paused':
      return 'Paused.';
    case 'resumed':
      return 'Resumed.';
    case 'cancellation_requested':
      return receipt.saved_status === 'cancelled'
        ? 'Cancelled.'
        : 'Cancelling. Row-Bot stops after the step it is on.';
    case 'retried':
      return 'Trying again.';
    case 'cleared':
      return receipt.count === 1
        ? 'Cleared 1 finished upload from the list.'
        : `Cleared ${receipt.count ?? 0} finished uploads from the list.`;
    default:
      return 'Done.';
  }
}

/** What "Resume all" did: how many uploads go on, and how many still wait for the person. */
function resumedWords(goOn: number, wait: number) {
  if (!wait) return 'Resumed.';
  const uploads = (count: number) => `${count} upload${count === 1 ? '' : 's'}`;
  const waits = wait === 1 ? 'waits for you.' : 'wait for you.';
  return goOn
    ? `${uploads(goOn)} ${goOn === 1 ? 'goes' : 'go'} on, ${wait} ${waits}`
    : `${uploads(wait)} ${waits}`;
}

/** What the actions that can't be taken back ask first; the others just run. */
const CONFIRM: Partial<
  Record<DocumentJobAction, { question: string; note: string; confirm: string }>
> = {
  'document.batch.cancel': {
    question: 'Cancel the rest of this batch?',
    note: 'What Row-Bot already added stays.',
    confirm: 'Cancel the rest',
  },
  'document.job.cancel': {
    question: 'Cancel this document?',
    note: 'The other files in this upload go on.',
    confirm: 'Cancel this document',
  },
  'document.jobs.clear_finished': {
    question: 'Clear the selected finished batches?',
    note: 'They only leave this list. Your documents stay.',
    confirm: 'Confirm clear selected',
  },
};

/** Root retains this session for the authenticated lifetime, never browser storage. */
export function createDocumentJobsSession(
  transport: DocumentJobsTransport,
  guard: () => void,
  newId: () => string = () => crypto.randomUUID(),
) {
  let state: State = {
    batches: null,
    jobs: null,
    batchId: null,
    selected: [],
    review: null,
    receipt: null,
    busy: false,
    pending: false,
    revoked: false,
    error: '',
  };
  let epoch = 0;
  let operation: Promise<unknown> | null = null;
  // The operation under way only reads the queue: what is asked meanwhile waits for it.
  let reading = false;
  let payload: Record<string, unknown> | null = null;
  type Attempt = {
    command: DocumentControlCommand;
    review: DocumentControlReview;
  };
  // Retain the current exact original; settled history lives in server receipts.
  // Never keep unreachable historical payloads or File references here.
  let attempt: Attempt | null = null;
  const listeners = new Set<() => void>();
  const emit = (patch: Partial<State>) => {
    state = { ...state, ...patch };
    listeners.forEach((listener) => listener());
  };
  function authority(ticket = epoch) {
    if (ticket !== epoch || state.revoked)
      throw new Error('authentication_required');
    guard();
  }
  async function read<T>(call: () => Promise<T>) {
    const ticket = epoch;
    authority(ticket);
    const value = await call();
    authority(ticket);
    return value;
  }
  async function run<T>(
    call: () => Promise<T>,
    recovery = false,
    reads = false,
  ) {
    authority();
    if (operation || (state.pending && !recovery))
      throw new Error('document_control_pending');
    const ticket = epoch;
    emit({ busy: true, error: '' });
    const promise = Promise.resolve().then(call);
    operation = promise;
    reading = reads;
    try {
      return await promise;
    } catch (error) {
      if (ticket === epoch)
        emit({
          error: state.pending
            ? "Row-Bot couldn't confirm that. Check again before doing anything else."
            : clientError(error).message,
        });
      throw error;
    } finally {
      if (operation === promise) operation = null;
      if (ticket === epoch) emit({ busy: false });
    }
  }
  // Presses waiting or running, so one pressed twice still runs once.
  const pressed = new Map<string, Promise<void>>();
  /** Run a press once the queue is free: a read under way never loses it. */
  function press(key: string, call: () => Promise<void>) {
    let running = pressed.get(key);
    if (!running) {
      running = (async () => {
        while (operation) await operation.catch(() => undefined);
        await run(call);
      })().finally(() => pressed.delete(key));
      pressed.set(key, running);
    }
    return running;
  }
  function page(value: DocumentQueuePage) {
    if (value.availability === 'unavailable')
      throw Object.assign(new Error('document_queue_unavailable'), {
        code: 'document_queue_unavailable',
      });
    return value;
  }
  function accept(value: DocumentControlReceipt) {
    if (!attempt || value.command_id !== attempt.command.command_id)
      throw new Error('document_receipt_mismatch');
    if (
      value.status === 'completed' &&
      (value.outcome !== outcomes[attempt.command.type] ||
        value.target_id !== attempt.review.target_id ||
        JSON.stringify(value.batch_ids) !==
          JSON.stringify(attempt.review.batch_ids))
    )
      throw new Error('document_receipt_mismatch');
    if (!['completed', 'rejected', 'partial'].includes(value.status))
      throw new Error('document_receipt_mismatch');
    emit({
      receipt: value,
      pending: value.status === 'partial',
      review: value.status === 'partial' ? state.review : null,
    });
  }
  // A completed action changed the queue: read it again so the rows show
  // the new state (cancelled, paused, cleared) without a manual refresh.
  // Receipt recovery stays receipt-only.
  async function showCompleted() {
    if (state.receipt?.status !== 'completed') return;
    const batches = page(await read(() => transport.batches()));
    const batchId =
      state.batchId && batches.items.some((item) => item.id === state.batchId)
        ? state.batchId
        : null;
    const jobs = batchId
      ? page(await read(() => transport.jobs(batchId)))
      : null;
    emit({ batches, batchId, jobs, selected: [] });
  }
  async function readBatches() {
    const batches = page(await read(() => transport.batches()));
    payload = null;
    emit({ batches, jobs: null, batchId: null, selected: [], review: null });
  }
  async function readJobs(id: string) {
    if (!state.batches?.items.some((item) => item.id === id))
      throw new Error('invalid_document_target');
    const jobs = page(await read(() => transport.jobs(id)));
    payload = null;
    emit({ jobs, batchId: id, review: null });
  }
  async function readReview(action: DocumentJobAction, id?: string) {
    let draft: Record<string, unknown>;
    let target: string | null = null;
    let batches: string[];
    if (action === 'document.jobs.clear_finished') {
      const items =
        state.batches?.items.filter((item) =>
          state.selected.includes(item.id),
        ) ?? [];
      if (!items.length || items.some((item) => !terminal.has(item.status)))
        throw new Error('invalid_document_target');
      draft = {
        targets: items.map((item) => ({
          id: item.id,
          revision: item.revision,
        })),
      };
      batches = items.map((item) => item.id);
    } else {
      const job = action.startsWith('document.job.');
      const item = (job ? state.jobs : state.batches)?.items.find(
        (item) => item.id === id,
      );
      if (!item || (job && item.batch_id !== state.batchId))
        throw new Error('invalid_document_target');
      target = item.id;
      batches = [item.batch_id ?? item.id];
      draft = { target_id: item.id, revision: item.revision };
    }
    const review = await read(() =>
      transport.review(action, structuredClone(draft)),
    );
    if (
      review.action !== action ||
      !review.review_id ||
      review.target_id !== target ||
      JSON.stringify(review.batch_ids) !== JSON.stringify(batches)
    )
      throw new Error('document_review_mismatch');
    payload = draft;
    emit({ review: structuredClone(review), receipt: null });
  }
  async function execute() {
    if (!state.review || !payload) throw new Error('document_review_required');
    const command: DocumentControlCommand = {
      command_id: newId(),
      type: state.review.action,
      payload: {
        ...structuredClone(payload),
        review_id: state.review.review_id,
      },
    };
    attempt = { command, review: structuredClone(state.review) };
    emit({ pending: true });
    accept(await read(() => transport.execute(structuredClone(command))));
    await showCompleted();
  }
  const session = {
    getSnapshot: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    isPending: () => state.pending || state.busy,
    /**
     * Read the queue again while documents are being added, so its states
     * move on by themselves. Never while you are choosing or confirming.
     */
    async poll() {
      const idle = () =>
        !operation &&
        !state.pending &&
        !state.review &&
        !state.revoked &&
        state.selected.length === 0;
      if (!state.batches || !idle()) return;
      const ticket = epoch;
      const batches = page(await read(() => transport.batches()));
      const batchId =
        state.batchId && batches.items.some((item) => item.id === state.batchId)
          ? state.batchId
          : null;
      const jobs = batchId
        ? page(await read(() => transport.jobs(batchId)))
        : null;
      if (ticket !== epoch || !idle()) return;
      emit({ batches, batchId, jobs });
    },
    async load() {
      while (operation && reading) await operation.catch(() => undefined);
      return run(readBatches, false, true);
    },
    nextBatches: () =>
      run(
        async () => {
          const cursor = state.batches?.next_cursor;
          if (!cursor) return;
          const previous = state.batches?.revision;
          const batches = page(await read(() => transport.batches(cursor)));
          if (batches.revision !== previous)
            throw new Error('document_queue_changed');
          payload = null;
          emit({
            batches,
            jobs: null,
            batchId: null,
            selected: [],
            review: null,
          });
        },
        false,
        true,
      ),
    openBatch: (id: string) => run(() => readJobs(id), false, true),
    nextJobs: () =>
      run(
        async () => {
          const id = state.batchId,
            cursor = state.jobs?.next_cursor;
          if (!id || !cursor) return;
          const previous = state.jobs?.revision;
          const jobs = page(await read(() => transport.jobs(id, cursor)));
          if (jobs.revision !== previous)
            throw new Error('document_queue_changed');
          payload = null;
          emit({ jobs, review: null });
        },
        false,
        true,
      ),
    selectFinished(id: string, selected: boolean) {
      authority();
      if (operation || state.pending)
        throw new Error('document_control_pending');
      const item = state.batches?.items.find((item) => item.id === id);
      if (!item || !terminal.has(item.status))
        throw new Error('invalid_document_target');
      payload = null;
      emit({
        selected: selected
          ? [...new Set([...state.selected, id])]
          : state.selected.filter((value) => value !== id),
        review: null,
      });
    },
    review: (action: DocumentJobAction, id?: string) =>
      run(() => readReview(action, id)),
    dismissReview() {
      authority();
      if (operation || state.pending) return;
      payload = null;
      emit({ review: null });
    },
    confirm: () => run(execute),
    /** Pressed: its review and its command go together, once whatever the queue is doing is done. */
    start: (action: DocumentJobAction, id?: string) =>
      press(`${action}:${id ?? ''}`, async () => {
        await readReview(action, id);
        await execute();
      }),
    /**
     * Read a document again: its upload's files are opened in the queue, where
     * its progress shows, and its reviewed retry runs. The upload's own row
     * says what happened.
     */
    retry: (id: string, batchId?: string | null) =>
      press(`document.job.retry:${id}`, async () => {
        // Pressed in Review, the queue may not have been read, or not since.
        if (!state.batches?.items.some((item) => item.id === batchId))
          await readBatches();
        if (batchId) await readJobs(batchId);
        await readReview('document.job.retry', id);
        await execute();
      }),
    refresh: () =>
      run(async () => {
        if (!attempt) throw new Error('document_command_required');
        accept(
          await read(() => transport.receipt(attempt!.command.command_id)),
        );
      }, true),
    purge() {
      epoch += 1;
      attempt = null;
      payload = null;
      emit({
        batches: null,
        jobs: null,
        batchId: null,
        selected: [],
        review: null,
        receipt: null,
        pending: false,
        busy: false,
        revoked: true,
        error: '',
      });
    },
  };
  return session;
}
export type DocumentJobsSession = ReturnType<typeof createDocumentJobsSession>;

/** The uploads "Resume all" was pressed for: its last receipt and how many of them wait, once it is done. */
type Resumed = {
  ids: string[];
  receipt: DocumentControlReceipt | null;
  wait: number;
};

/** A batch's dot: working, waiting for you, or finished. */
function batchTone(item: DocumentQueueItem) {
  if (item.status === 'running') return 'info' as const;
  if (item.status === 'paused' || item.pause_requested)
    return 'warning' as const;
  if (item.status === 'completed') return 'success' as const;
  if (item.status === 'completed_with_errors') return 'danger' as const;
  return undefined;
}

const nothing = () => () => {};

/** The uploads waiting to be read or being read: the queue is read again by itself until they finish. */
export function useUploadsUnderWay(
  session: DocumentJobsSession | undefined,
): string[] {
  const state = useSyncExternalStore(session?.subscribe ?? nothing, () =>
    session?.getSnapshot(),
  );
  const underWay = (
    !state?.revoked && state?.batches?.items ? state.batches.items : []
  )
    .filter(
      (item) =>
        item.status === 'queued' ||
        item.status === 'running' ||
        (item.cancel_requested && !terminal.has(item.status)),
    )
    .map((item) => item.id);
  const active = underWay.length > 0;
  useEffect(() => {
    if (!active) return;
    const timer = setInterval(
      () => void session?.poll().catch(() => undefined),
      QUEUE_POLL_MS,
    );
    return () => clearInterval(timer);
  }, [active, session]);
  return underWay;
}

/**
 * The documents being added, as rows at the top of "Your documents" (B258):
 * each batch shows its state and its next step (Process, Resume or Pause)
 * in the row, with Inspect and Cancel as icons; several paused batches get
 * "Resume all". Every action keeps its reviewed command.
 */
export function DocumentJobs({
  session,
  onProcess,
  memoryOff = false,
}: {
  session: DocumentJobsSession;
  onProcess?: (batch: DocumentQueueItem) => void;
  /** Nothing is read then: a waiting document is offered to be made searchable. */
  memoryOff?: boolean;
}) {
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot);
  // A paused batch from Settings that hasn't been processed yet.
  const canProcess = (item: DocumentQueueItem) =>
    Boolean(onProcess) &&
    item.id.startsWith('client_') &&
    item.status === 'paused' &&
    !item.cancel_requested;
  const disabled = state.busy || state.pending || state.revoked;
  const invoke = (call: () => Promise<unknown>) => {
    void call().catch(() => undefined);
  };
  const items = state.batches?.items ?? [];
  const paused = items.filter(
    (item) =>
      item.pause_requested &&
      !terminal.has(item.status) &&
      !item.cancel_requested,
  );
  // What still waits for the person after they asked for it gets its question at once.
  const askIfWaiting = (ids: string[]) => {
    const waiting = session
      .getSnapshot()
      .batches?.items.find(
        (item) => ids.includes(item.id) && waitsForYou(item),
      );
    if (waiting) onProcess?.(waiting);
  };
  // Counted once all of them are done: until then nothing is said.
  const [resumed, setResumed] = useState<Resumed | null>(null);
  const waitingOf = (ids: string[], rows: DocumentQueueItem[]) =>
    rows.filter((item) => ids.includes(item.id) && waitsForYou(item)).length;
  const resumeAll = async () => {
    const ids = paused.map((item) => item.id);
    setResumed({ ids, receipt: null, wait: 0 });
    try {
      for (const id of ids) {
        await session.start('document.batch.resume', id);
        // One that wasn't done, or isn't sure: that is what to say.
        if (session.getSnapshot().receipt?.status !== 'completed')
          return setResumed(null);
      }
    } catch (error) {
      setResumed(null);
      throw error;
    }
    const { batches, receipt } = session.getSnapshot();
    setResumed({ ids, receipt, wait: waitingOf(ids, batches?.items ?? []) });
    askIfWaiting(ids);
  };
  const retry = async (item: DocumentQueueItem) => {
    await session.start('document.job.retry', item.id);
    askIfWaiting([item.batch_id ?? '']);
  };
  useUploadsUnderWay(session);
  const ask = state.review && CONFIRM[state.review.action];
  // Tried again or resumed, but it waits for the person: its row says so, not "Trying again."
  const receiptWaits =
    ['retried', 'resumed'].includes(state.receipt?.outcome ?? '') &&
    items.some(
      (item) =>
        state.receipt?.batch_ids?.includes(item.id) && waitsForYou(item),
    );
  let said =
    state.receipt?.status === 'completed'
      ? outcomeWords(state.receipt)
      : state.receipt?.status === 'partial'
        ? "Row-Bot couldn't confirm that yet."
        : "That wasn't done. Try again.";
  let silent = !state.receipt || receiptWaits;
  if (resumed && (!resumed.receipt || resumed.receipt === state.receipt)) {
    said = resumedWords(resumed.ids.length - resumed.wait, resumed.wait);
    // Under way, or one of those that waited was started since.
    silent = !resumed.receipt || waitingOf(resumed.ids, items) !== resumed.wait;
  }
  // An empty queue says nothing: the documents list below already does (U39).
  // Neither does one that hasn't loaded yet, so nothing moves the list down.
  if (!items.length && !state.error) return null;
  // Finished uploads fold away under their own line: "Being added" counts only
  // what is still being added, and a finished one can still be cleared (C1).
  const working = items.filter((item) => !terminal.has(item.status));
  const finished = items.filter((item) => terminal.has(item.status));
  // Documents are read one upload at a time.
  const reading = working.some((item) => item.status === 'running');
  const row = (item: DocumentQueueItem) => (
    <div key={item.id} className="settings-divided document-batch-row">
      <span className="settings-row-icon" data-tone="5" aria-hidden>
        <Files size={16} aria-hidden />
      </span>
      <div className="document-batch-summary">
        <strong>{batchTitle(item)}</strong>
        <small className="status-indicator" data-tone={batchTone(item)}>
          <span
            className="status-indicator-dot"
            data-pulse={item.status === 'running' ? 'true' : undefined}
            aria-hidden
          />
          <span>{batchStatus(item, memoryOff, reading)}</span>
        </small>
      </div>
      <div className="document-batch-actions">
        {canProcess(item) && (
          <Button
            variant="ghost"
            className="settings-link"
            disabled={disabled}
            aria-label={
              memoryOff
                ? `Make ${batchTitle(item)} searchable`
                : `Start reading ${batchTitle(item)}`
            }
            onClick={() => onProcess?.(item)}
          >
            {memoryOff ? 'Make searchable' : 'Start reading'}
          </Button>
        )}
        {/* A batch waiting to be read offers Start reading only, not Resume as well (F26). */}
        {!terminal.has(item.status) && !canProcess(item) && (
          <Button
            variant="ghost"
            className="settings-link"
            disabled={disabled}
            onClick={() =>
              invoke(() =>
                session.start(
                  item.pause_requested
                    ? 'document.batch.resume'
                    : 'document.batch.pause',
                  item.id,
                ),
              )
            }
          >
            {item.pause_requested ? 'Resume' : 'Pause'}
          </Button>
        )}
        <IconButton
          size="sm"
          label={`Show files in ${batchTitle(item)}`}
          disabled={disabled}
          onClick={() => invoke(() => session.openBatch(item.id))}
        >
          <Eye size={15} aria-hidden />
        </IconButton>
        {terminal.has(item.status) ? (
          <label className="document-batch-select">
            <input
              type="checkbox"
              aria-label={`Select ${batchTitle(item)}`}
              checked={state.selected.includes(item.id)}
              disabled={disabled}
              onChange={(event) =>
                session.selectFinished(item.id, event.target.checked)
              }
            />
            Select
          </label>
        ) : (
          <IconButton
            size="sm"
            label="Cancel remaining"
            disabled={disabled}
            onClick={() =>
              invoke(() => session.review('document.batch.cancel', item.id))
            }
          >
            <CircleX size={15} aria-hidden />
          </IconButton>
        )}
      </div>
    </div>
  );
  const refresh = (
    <IconButton
      size="sm"
      label="Refresh queue"
      disabled={disabled}
      onClick={() => invoke(session.load)}
    >
      <RefreshCw size={14} aria-hidden />
    </IconButton>
  );
  // Only finished uploads left: their own line is enough.
  const heading = working.length > 0 || Boolean(state.error);
  return (
    <section aria-label="Document ingestion queue" className="document-queue">
      {heading && (
        <div className="settings-divided document-queue-head">
          <span>
            {working.length ? `Being added · ${working.length}` : 'Uploads'}
          </span>
          {paused.length > 1 && (
            <Button
              variant="ghost"
              className="settings-link"
              disabled={disabled}
              onClick={() => invoke(resumeAll)}
            >
              Resume all
            </Button>
          )}
          {refresh}
        </div>
      )}
      {state.error && (
        <p role="alert" className="settings-divided document-queue-note">
          {state.error}
        </p>
      )}
      {working.map(row)}
      {finished.length > 0 && (
        <div className="settings-divided document-queue-finished">
          <details>
            <summary>Finished · {finished.length}</summary>
            {finished.map(row)}
          </details>
          {!heading && refresh}
        </div>
      )}
      {(state.batches?.next_cursor || state.selected.length > 0) && (
        <div className="settings-divided document-queue-foot">
          {state.batches?.next_cursor && (
            <Button
              variant="ghost"
              disabled={disabled}
              onClick={() => invoke(session.nextBatches)}
            >
              More uploads
            </Button>
          )}
          {state.selected.length > 0 && (
            <Button
              disabled={disabled}
              onClick={() =>
                invoke(() => session.review('document.jobs.clear_finished'))
              }
            >
              Clear selected finished
            </Button>
          )}
        </div>
      )}
      {state.jobs && (
        <div className="settings-divided document-jobs">
          <p className="document-queue-note">
            {state.jobs.total === 1
              ? '1 file in this upload'
              : `${state.jobs.total ?? 'Some'} files in this upload`}
          </p>
          {state.jobs.items.map((item) => (
            <div key={item.id} className="document-job-row">
              <div className="document-batch-summary">
                <strong>{item.name}</strong>
                <small>
                  {jobStatus(item.status)}
                  {item.index_total !== null && item.index_total > 0 && (
                    <>
                      {' · '}Read {item.index_current ?? 0} of{' '}
                      {item.index_total}
                    </>
                  )}
                  {item.extraction_total !== null &&
                    item.extraction_total > 0 && (
                      <>
                        {' · '}Knowledge {item.extraction_current ?? 0} of{' '}
                        {item.extraction_total}
                      </>
                    )}
                </small>
                {item.cancel_requested && !terminal.has(item.status) && (
                  <small>Cancelling after the step it is on.</small>
                )}
                {documentFailure(item.status, item.error_code) && (
                  <small>{documentFailure(item.status, item.error_code)}</small>
                )}
              </div>
              {item.status === 'failed' ? (
                <Button
                  variant="ghost"
                  disabled={disabled}
                  onClick={() => invoke(() => retry(item))}
                >
                  Retry {item.name}
                </Button>
              ) : (
                !['completed', 'cancelled', 'skipped_duplicate'].includes(
                  item.status,
                ) && (
                  <Button
                    variant="ghost"
                    disabled={disabled}
                    onClick={() =>
                      invoke(() =>
                        session.review('document.job.cancel', item.id),
                      )
                    }
                  >
                    Cancel {item.name}
                  </Button>
                )
              )}
            </div>
          ))}
          {state.jobs.next_cursor && (
            <Button
              variant="ghost"
              disabled={disabled}
              onClick={() => invoke(session.nextJobs)}
            >
              More files
            </Button>
          )}
        </div>
      )}
      {ask && (
        <div
          role="group"
          aria-label="Confirm document queue action"
          className="settings-divided settings-confirm-change document-queue-confirm"
        >
          <p>
            <strong>{ask.question}</strong>
          </p>
          <p>{ask.note}</p>
          <div className="action-cluster">
            <Button
              variant="primary"
              disabled={disabled}
              onClick={() => invoke(session.confirm)}
            >
              {ask.confirm}
            </Button>
            <Button
              variant="ghost"
              disabled={disabled}
              onClick={session.dismissReview}
            >
              Not now
            </Button>
          </div>
        </div>
      )}
      {state.pending && (
        <div className="settings-divided document-queue-foot">
          <Button
            disabled={state.busy || state.revoked}
            onClick={() => invoke(session.refresh)}
          >
            Check again
          </Button>
        </div>
      )}
      {!silent && (
        <p role="status" className="settings-divided document-queue-note">
          {said}
        </p>
      )}
    </section>
  );
}
