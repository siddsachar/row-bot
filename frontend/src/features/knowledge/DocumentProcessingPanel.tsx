import { useEffect, useRef, useSyncExternalStore, type ReactNode } from 'react';
import { humanizeToken } from '../../ui/format';
import { personBehind, someoneElse } from '../../api/behind-page';
import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';
import { currentPlace, usePlace } from '../../api/place';
import type { ErrorAction } from '../../api/types';
import { Button, ErrorState, Hint } from '../../ui/primitives';
import ErrorFix from '../shell/ErrorFix';
import type { DocumentQueuePage } from './DocumentJobs';
import { finishedBatch } from './document-words';
import {
  whereItReads,
  whoGetsIt,
  whoMakesItSearchable,
  type ReadingModel,
} from './reading-place';

/**
 * The processing scope Knowledge › Documents uses instead of a conversation:
 * the documents model (or the default model) and Ask approvals, so it never
 * depends on which chat was open last. The server owns the same name.
 */
export const SETTINGS_PROCESSING_SCOPE = 'settings_documents';

export type DocumentProcessingReview = {
  schema_version: 1;
  action: 'document.batch.process';
  conversation_id: string;
  batch_id: string;
  revision: string;
  policy_digest: string;
  provider_work: true;
  knowledge_projection_scope: 'saved_knowledge';
  /** "search" only makes the documents searchable: no model reads them. */
  depth?: 'read' | 'search';
  chat: ReadingModel & { model_ref: string };
  embedding: { provider: string; execution_location: string };
  /** Memory is off, so the depth is "search" whatever was asked. */
  memory_off?: boolean;
  /** False when nothing is left to ask: it stays on this computer, or the person already said yes to these models. */
  asks?: boolean;
  review_id: string;
};
export type DocumentProcessingCommand = {
  command_id: string;
  type: 'document.batch.process';
  payload: {
    conversation_id: string;
    batch_id: string;
    revision: string;
    depth: 'read' | 'search';
    review_id: string;
  };
};
export type DocumentProcessingReceipt = {
  command_id: string;
  status: 'completed' | 'partial';
  batch_id?: string;
  processing?: 'admitted';
  code?: string;
};
export type DocumentProcessingController = Pick<
  ClientController,
  'getSnapshot' | 'subscribe'
> & {
  reviewDocumentProcessing(
    conversationId: string,
    batchId: string,
    revision: string,
    depth?: 'read' | 'search',
  ): Promise<DocumentProcessingReview>;
  executeDocumentProcessing(
    conversationId: string,
    original: DocumentProcessingCommand,
  ): Promise<DocumentProcessingReceipt>;
  documentProcessingReceipt(
    conversationId: string,
    commandId: string,
  ): Promise<DocumentProcessingReceipt>;
};
type Selection = {
  conversationId: string;
  batchId: string;
  batchRevision: string;
  /** The batch in words (its files), when the caller knows them. */
  label?: string;
};
type State = {
  selection: Selection | null;
  review: DocumentProcessingReview | null;
  original: DocumentProcessingCommand | null;
  receipt: DocumentProcessingReceipt | null;
  busy: boolean;
  pending: boolean;
  revoked: boolean;
  error: string;
  /** The fix the error names, when there is one. */
  fix: ErrorAction | null;
};
const empty = (): State => ({
  selection: null,
  review: null,
  original: null,
  receipt: null,
  busy: false,
  pending: false,
  revoked: false,
  error: '',
  fix: null,
});

/** Why the check before processing failed, in words, and its fix. */
function reviewFailure(error: unknown): Pick<State, 'error' | 'fix'> {
  // The server's refusals carry a code with their own words; a changed or
  // foreign review is this client's own check.
  const code =
    error && typeof error === 'object'
      ? (error as { code?: unknown }).code
      : undefined;
  if (typeof code !== 'string' || !code)
    return {
      error:
        "Row-Bot couldn't check how these documents would be processed. Try again.",
      fix: null,
    };
  const { message, action } = clientError(error);
  // Trying again is the panel's own button.
  return {
    error: message,
    fix: action?.kind === 'retry' ? null : (action ?? null),
  };
}

/** One exact current attempt, retained by the authenticated editor owner. */
export function createDocumentProcessingSession(
  controller: DocumentProcessingController,
  newId: () => string = () => crypto.randomUUID(),
) {
  let state = empty();
  let disposed = false;
  let notifiedCommand: string | null = null;
  const listeners = new Set<() => void>();
  const identity = () => personBehind(controller.getSnapshot());
  const authentication = identity();
  const emit = (patch: Partial<State>) => {
    state = { ...state, ...patch };
    listeners.forEach((listener) => listener());
  };
  const purge = () => {
    if (disposed) return;
    disposed = true;
    notifiedCommand = null;
    state = { ...empty(), revoked: true };
    listeners.forEach((listener) => listener());
  };
  const guard = () => {
    if (!authentication || disposed || identity() !== authentication) {
      if (
        !authentication ||
        someoneElse(controller.getSnapshot(), authentication)
      )
        purge();
      throw new Error('authentication_required');
    }
  };
  const unsubscribe = controller.subscribe(() => {
    if (someoneElse(controller.getSnapshot(), authentication)) purge();
  });
  async function run(
    operation: () => Promise<void>,
    recovery = false,
    describe?: (error: unknown) => Pick<State, 'error' | 'fix'>,
  ) {
    guard();
    if (state.busy || (state.pending && !recovery))
      throw new Error('document_processing_pending');
    emit({ busy: true, error: '', fix: null });
    try {
      await operation();
    } catch (error) {
      if (!disposed)
        emit(
          describe?.(error) ?? {
            error:
              "Row-Bot couldn't confirm processing started. Check again before starting another batch.",
            fix: null,
          },
        );
      throw error;
    } finally {
      if (!disposed) emit({ busy: false });
    }
  }
  function accept(receipt: DocumentProcessingReceipt) {
    guard();
    if (
      !state.original ||
      receipt.command_id !== state.original.command_id ||
      !['completed', 'partial'].includes(receipt.status) ||
      (receipt.status === 'completed' &&
        (receipt.batch_id !== state.selection?.batchId ||
          receipt.processing !== 'admitted'))
    )
      throw new Error('document_processing_receipt_mismatch');
    emit({
      receipt: structuredClone(receipt),
      pending: receipt.status !== 'completed',
    });
  }
  const owner = {
    getSnapshot: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    hasRetained: () =>
      !disposed && (!!state.selection || state.busy || state.pending),
    select(
      conversationId: string,
      batchId: string,
      batchRevision: string,
      label?: string,
    ) {
      guard();
      if (state.busy || state.pending)
        throw new Error('document_processing_pending');
      if (!conversationId || !batchId.startsWith('client_') || !batchRevision)
        throw new Error('invalid_document_processing');
      if (
        state.selection?.conversationId === conversationId &&
        state.selection.batchId === batchId &&
        state.selection.batchRevision === batchRevision
      )
        return;
      notifiedCommand = null;
      state = {
        ...empty(),
        selection: { conversationId, batchId, batchRevision, label },
      };
      listeners.forEach((listener) => listener());
    },
    /**
     * The queue moved on: a batch that was cancelled, finished or cleared has
     * nothing left to start or to check (U87). One whose start isn't
     * confirmed keeps Check processing.
     */
    settle(queue: Pick<DocumentQueuePage, 'items' | 'next_cursor'>) {
      const selected = state.selection;
      if (!selected || state.busy || state.pending) return;
      if (state.original && state.receipt?.status !== 'completed') return;
      const batch = queue.items.find((item) => item.id === selected.batchId);
      if (batch ? !finishedBatch(batch) : queue.next_cursor) return;
      notifiedCommand = null;
      emit(empty());
    },
    review: (depth: 'read' | 'search' = 'read') =>
      run(
        async () => {
          const selected = state.selection;
          if (!selected) throw new Error('invalid_document_processing');
          if (state.original)
            throw new Error('document_processing_original_retained');
          const value = await controller.reviewDocumentProcessing(
            selected.conversationId,
            selected.batchId,
            selected.batchRevision,
            depth,
          );
          guard();
          if (
            value.schema_version !== 1 ||
            value.action !== 'document.batch.process' ||
            value.conversation_id !== selected.conversationId ||
            value.batch_id !== selected.batchId ||
            !value.revision ||
            !value.review_id ||
            !value.policy_digest ||
            value.provider_work !== true ||
            (value.depth ?? 'read') !== (value.memory_off ? 'search' : depth) ||
            value.knowledge_projection_scope !== 'saved_knowledge'
          )
            throw new Error('document_processing_review_mismatch');
          emit({ review: structuredClone(value), receipt: null });
        },
        false,
        reviewFailure,
      ),
    confirm: () =>
      run(async () => {
        if (!state.review || !state.selection || state.original)
          throw new Error('document_processing_review_required');
        const original: DocumentProcessingCommand = {
          command_id: newId(),
          type: 'document.batch.process',
          payload: {
            conversation_id: state.review.conversation_id,
            batch_id: state.review.batch_id,
            revision: state.review.revision,
            depth: state.review.depth ?? 'read',
            review_id: state.review.review_id,
          },
        };
        const conversationId = state.selection.conversationId;
        emit({ original, pending: true });
        guard();
        const receipt = await controller.executeDocumentProcessing(
          conversationId,
          structuredClone(original),
        );
        guard();
        accept(receipt);
      }),
    async start() {
      await this.review();
      await this.confirm();
    },
    /**
     * Only make them searchable (H2): the press covers the models shown, so
     * if the check with that choice names others, it shows them and waits.
     */
    async startSearchOnly() {
      const shown = state.review;
      if (!shown) throw new Error('document_processing_review_required');
      await this.review('search');
      if (
        JSON.stringify([shown.chat, shown.embedding]) ===
        JSON.stringify([state.review?.chat, state.review?.embedding])
      )
        await this.confirm();
      else await this.review();
    },
    refresh: () =>
      run(async () => {
        if (!state.original || !state.selection)
          throw new Error('document_processing_original_required');
        const receipt = await controller.documentProcessingReceipt(
          state.selection.conversationId,
          state.original.command_id,
        );
        guard();
        accept(receipt);
      }, true),
    notifyAdmitted(callback: () => void) {
      guard();
      if (
        state.receipt?.status === 'completed' &&
        state.receipt.command_id !== notifiedCommand
      ) {
        notifiedCommand = state.receipt.command_id;
        callback();
      }
    },
    dispose() {
      unsubscribe();
      purge();
    },
  };
  return owner;
}
export type DocumentProcessingOwner = ReturnType<
  typeof createDocumentProcessingSession
>;

// Stable ids stay in the review; people read titles, models and places.
function readerWords(chat: DocumentProcessingReview['chat']) {
  const words = [modelName(chat.model_ref)];
  if (chat.execution_location !== 'remote')
    words.push(humanizeToken(chat.provider_id));
  return [...words, whereItReads(chat)].filter(Boolean).join(' · ');
}
/**
 * Who gets the documents before anything is sent, for each way to go on: names,
 * never "the cloud" for the person's own server.
 */
function leavingWords({ chat, embedding, depth }: DocumentProcessingReview) {
  const reader = depth === 'search' ? '' : whoGetsIt(chat);
  const searchable = whoMakesItSearchable(embedding);
  const lines = [];
  if (reader) lines.push(`Reading them sends their content to ${reader}.`);
  if (searchable)
    lines.push(
      `${depth === 'search' ? 'Their' : 'Either way, their'} text goes to ${searchable} to make them searchable.`,
    );
  return lines.length
    ? lines.join(' ')
    : `Everything runs ${currentPlace().on}.`;
}
function searchOnlyWords({ embedding }: DocumentProcessingReview) {
  const searchable = whoMakesItSearchable(embedding);
  return `Any chat can then find passages in them. No model reads them, and there is no summary.${searchable && ` Their text still goes to ${searchable}.`}`;
}
function modelName(ref: string) {
  return ref.replace(/^model:[^:]+:/, '');
}

export function DocumentProcessingPanel({
  owner,
  onAdmitted,
  conversationTitle,
  model,
  modelControl,
}: {
  owner: DocumentProcessingOwner;
  onAdmitted?: () => void;
  /** The conversation's title, when the caller knows it. */
  conversationTitle?: (id: string) => string | undefined;
  /** The saved choice of what reads documents ('' is the default model). */
  model?: string;
  /** Where that choice is made, when there are models to choose from. */
  modelControl?: ReactNode;
}) {
  const state = useSyncExternalStore(owner.subscribe, owner.getSnapshot);
  const place = usePlace();
  useEffect(() => {
    if (onAdmitted && !state.revoked && state.receipt?.status === 'completed')
      owner.notifyAdmitted(onAdmitted);
  }, [owner, onAdmitted, state.receipt, state.revoked]);
  const invoke = (operation: () => Promise<unknown>) => {
    void operation().catch(() => undefined);
  };
  // Check the batch as soon as it is chosen, so the models and where they run
  // show before anything starts. A review starts no provider work.
  const unchecked =
    !!state.selection &&
    !state.review &&
    !state.original &&
    !state.busy &&
    !state.pending &&
    !state.error &&
    !state.revoked;
  useEffect(() => {
    if (unchecked) void owner.review().catch(() => undefined);
  }, [owner, unchecked]);
  // Another model was chosen: check again with it, so what shows is what runs.
  const checkedModel = useRef(model);
  useEffect(() => {
    if (checkedModel.current === model || state.busy) return;
    checkedModel.current = model;
    if (state.selection && !state.original && !state.revoked)
      void owner.review().catch(() => undefined);
  }, [owner, model, state]);
  if (state.revoked)
    return (
      <p role="status" className="settings-divided document-queue-note">
        Authenticate again to process documents.
      </p>
    );
  // Shown once a batch's Process is chosen (B258: no idle hint).
  if (!state.selection) return null;
  const settings = state.selection.conversationId === SETTINGS_PROCESSING_SCOPE;
  const memoryOff = state.review?.memory_off === true;
  return (
    <section
      aria-label="Document processing"
      className="settings-divided document-processing"
    >
      <h3>
        {memoryOff ? 'Make saved documents searchable' : 'Read saved documents'}
      </h3>
      {!settings && (
        <p title={state.selection.conversationId}>
          Conversation:{' '}
          {conversationTitle?.(state.selection.conversationId) ||
            'Selected conversation'}
        </p>
      )}
      <p title={state.selection.batchId}>
        Documents: {state.selection.label || 'Upload'}
      </p>
      <p>
        {memoryOff
          ? 'Memory is off, so Row-Bot only makes them searchable.'
          : settings
            ? 'Row-Bot reads these documents with the model below. Starting is your approval.'
            : "Processing follows this conversation's approvals and profile, and reads documents with the model below."}
      </p>
      {!state.original && !memoryOff && modelControl}
      {state.error && (
        <ErrorState
          title="Processing needs attention"
          action={
            state.fix &&
            !(state.fix.kind === 'choose_model' && modelControl) && (
              <ErrorFix action={state.fix} />
            )
          }
        >
          {state.error}
        </ErrorState>
      )}
      {state.review && (
        <div>
          {state.review.depth !== 'search' && (
            <p title={state.review.chat.model_ref}>
              Chat model: {readerWords(state.review.chat)}
            </p>
          )}
          <p>
            Embeddings: {humanizeToken(state.review.embedding.provider)} ·{' '}
            {state.review.embedding.execution_location === 'local'
              ? place.on
              : 'in the cloud'}
          </p>
          <p>
            {leavingWords(state.review)}
            {state.review.depth !== 'search' &&
              ' Results update your saved knowledge.'}
          </p>
        </div>
      )}
      {!state.original && (state.review || state.error) && (
        <Button
          variant={state.review ? 'primary' : 'secondary'}
          disabled={state.busy}
          onClick={() =>
            invoke(() => (state.review ? owner.confirm() : owner.review()))
          }
        >
          {!state.review
            ? 'Check again'
            : memoryOff
              ? 'Only make searchable'
              : 'Start reading'}
        </Button>
      )}
      {!state.original && state.review && !memoryOff && (
        <Hint label={searchOnlyWords(state.review)}>
          <Button
            disabled={state.busy}
            onClick={() => invoke(() => owner.startSearchOnly())}
          >
            Only make searchable
          </Button>
        </Hint>
      )}
      {state.original && (
        <>
          <Button disabled={state.busy} onClick={() => invoke(owner.refresh)}>
            Check processing
          </Button>
        </>
      )}
      {(state.pending || state.receipt) && (
        <p role="status">
          {state.receipt?.status === 'completed'
            ? 'Processing started. Documents may still be indexing, extracting or finishing; the queue shows progress.'
            : "Row-Bot couldn't confirm processing started. Check again before another action."}
        </p>
      )}
    </section>
  );
}
