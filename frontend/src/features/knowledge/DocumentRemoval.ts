import { clientError } from '../../api/errors';

export type DocumentRemovalOutcome = {
  removal_id: string;
  document_id: string | null;
  status: 'complete' | 'pending' | 'partial';
  removed: boolean;
  derived_entities_removed: number;
  /** Its memories that something else is in too, or may be, which stay; the first of them by id. */
  derived_entities_kept?: number;
  kept_memory_ids?: string[];
  retained_copy_count: number;
  retained_kinds: string[];
  stages: { stage: string; status: string }[];
  stage_counts: { complete: number; pending: number; partial: number };
  failure_codes: string[];
};
export type DocumentRemovalReview = {
  review_id: string;
  document_id: string | null;
  source_revision: string;
  source_count: number;
  /** How many of them are from before 4.6.0: their vault copies stay until the person deletes them. */
  by_name_count?: number;
  retains_copies: true;
  source_command_id?: string;
  removal_id?: string;
};
export type DocumentRemovalCommand = {
  command_id: string;
  type: 'document.remove' | 'document.removal.retry';
  payload: Record<string, unknown>;
};
export type DocumentRemovalReceipt = {
  command_id: string;
  status: 'completed' | 'partial' | 'rejected';
  code?: string;
  removal?: DocumentRemovalOutcome;
};
export type DocumentRemovalTransport = {
  review(documentId: string | null): Promise<DocumentRemovalReview>;
  reviewRetry(sourceCommandId: string): Promise<DocumentRemovalReview>;
  execute(command: DocumentRemovalCommand): Promise<DocumentRemovalReceipt>;
  receipt(commandId: string): Promise<DocumentRemovalReceipt>;
};
type Attempt = {
  command: DocumentRemovalCommand;
  removalId: string;
  receipt: DocumentRemovalReceipt | null;
};
/** The server's code for a refused request; none when its answer was lost. */
export const refusal = (error: unknown) =>
  error && typeof error === 'object'
    ? (error as { code?: string }).code
    : undefined;

type State = {
  receipt: DocumentRemovalReceipt | null;
  busy: boolean;
  pending: boolean;
  revoked: boolean;
  error: string;
};

/** Root retains this per-target session for the authenticated controller lifetime.
 * Connect pending to the existing beforeunload guard; purge on auth loss.
 * The original command is never browser-persisted.
 */
export function createDocumentRemovalSession(
  documentId: string | null,
  transport: DocumentRemovalTransport,
  guard: () => void,
  newId: () => string = () => crypto.randomUUID(),
) {
  let state: State = {
    receipt: null,
    busy: false,
    pending: false,
    revoked: false,
    error: '',
  };
  let epoch = 0;
  let operation: Promise<unknown> | null = null;
  let attempt: Attempt | null = null;
  const listeners = new Set<() => void>();
  const emit = (patch: Partial<State>) => {
    state = { ...state, ...patch };
    listeners.forEach((notify) => notify());
  };
  const authority = (captured = epoch) => {
    if (state.revoked || captured !== epoch)
      throw new Error('authentication_required');
    guard();
  };
  async function read<T>(call: () => Promise<T>) {
    const captured = epoch;
    authority(captured);
    const value = await call();
    authority(captured);
    return value;
  }
  function accept(current: Attempt, value: DocumentRemovalReceipt) {
    if (
      value.command_id !== current.command.command_id ||
      (value.removal &&
        (value.removal.removal_id !== current.removalId ||
          value.removal.document_id !== documentId))
    )
      throw new Error('document_receipt_changed');
    if (value.status === 'completed' && value.removal?.status !== 'complete')
      throw new Error('document_receipt_changed');
    current.receipt = value;
    emit({
      receipt: value,
      pending: value.status !== 'rejected' && !value.removal,
      error: '',
    });
  }
  async function run<T>(call: () => Promise<T>) {
    authority();
    if (operation) throw new Error('document_operation_busy');
    const captured = epoch;
    emit({ busy: true, error: '' });
    const pending = Promise.resolve().then(call);
    operation = pending;
    try {
      return await pending;
    } catch (error) {
      // An unconfirmed removal says so itself; anything else gives its reason.
      if (captured === epoch && !state.pending)
        emit({ error: clientError(error).message });
      throw error;
    } finally {
      if (operation === pending) operation = null;
      if (captured === epoch) emit({ busy: false });
    }
  }
  /** Send the checked removal once. A lost answer stays unconfirmed. */
  async function send(review: DocumentRemovalReview) {
    const command: DocumentRemovalCommand = {
      command_id: newId(),
      type: review.source_command_id
        ? 'document.removal.retry'
        : 'document.remove',
      payload: review.source_command_id
        ? {
            source_command_id: review.source_command_id,
            review_id: review.review_id,
          }
        : {
            document_id: documentId,
            source_revision: review.source_revision,
            review_id: review.review_id,
          },
    };
    const current: Attempt = {
      command,
      removalId: review.removal_id ?? command.command_id.replaceAll('-', ''),
      receipt: null,
    };
    const prior = attempt;
    attempt = current;
    emit({ receipt: null, pending: true });
    let receipt: DocumentRemovalReceipt;
    try {
      receipt = await read(() => transport.execute(structuredClone(command)));
    } catch (error) {
      // Refused, not lost: the server knows whether it took the command.
      if (!refusal(error)) throw error;
      try {
        receipt = await read(() => transport.receipt(command.command_id));
      } catch (missing) {
        if (refusal(missing) === 'document_operation_unavailable') {
          attempt = prior;
          emit({ pending: false, receipt: prior?.receipt ?? null });
        }
        throw error;
      }
    }
    accept(current, receipt);
  }
  return {
    getSnapshot: () => state,
    subscribe(notify: () => void) {
      listeners.add(notify);
      return () => {
        listeners.delete(notify);
      };
    },
    /** The person confirmed removing it (that many, for every document): check its state now, then remove exactly that. */
    remove: (count?: number) =>
      run(async () => {
        if (state.pending) throw new Error('document_outcome_uncertain');
        if (
          state.receipt?.removal &&
          state.receipt.removal.status !== 'complete'
        )
          throw new Error('document_retry_required');
        const review = await read(() => transport.review(documentId));
        if (
          review.document_id !== documentId ||
          review.source_command_id ||
          !review.review_id ||
          !review.source_revision
        )
          throw new Error('document_review_changed');
        if (count !== undefined && review.source_count !== count)
          throw Object.assign(new Error('document_review_changed'), {
            code: 'document_review_changed',
          });
        await send(review);
      }),
    /** Carry on a removal that stopped part way, as the same removal. */
    finish: () =>
      run(async () => {
        const prior = attempt;
        if (
          !prior?.receipt?.removal ||
          prior.receipt.removal.status === 'complete' ||
          state.pending
        )
          throw new Error('document_operation_unavailable');
        const review = await read(() =>
          transport.reviewRetry(prior.command.command_id),
        );
        if (
          review.document_id !== documentId ||
          review.removal_id !== prior.removalId ||
          review.source_command_id !== prior.command.command_id ||
          !review.review_id
        )
          throw new Error('document_review_changed');
        await send(review);
      }),
    /** Ask what became of the last command, without sending anything again. */
    refresh: () =>
      run(async () => {
        const current = attempt;
        if (!current) throw new Error('document_operation_unavailable');
        const receipt = await read(() =>
          transport.receipt(current.command.command_id),
        );
        accept(current, receipt);
      }),
    purge() {
      epoch += 1;
      attempt = null;
      emit({
        receipt: null,
        busy: false,
        pending: false,
        revoked: true,
        error: '',
      });
    },
  };
}
export type DocumentRemovalSession = ReturnType<
  typeof createDocumentRemovalSession
>;
