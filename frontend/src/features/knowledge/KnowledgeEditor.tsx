import { useEffect, useRef, useSyncExternalStore } from 'react';
import { MAY_BE_SAVED } from '../../api/behind-page';
import { clientError } from '../../api/errors';
import { Button, ErrorState, Field, Input, Select } from '../../ui/primitives';
import { humanizeToken } from '../../ui/format';

export type KnowledgeFields = {
  entity_type: string;
  subject: string;
  description: string;
  aliases: string;
  tags: string;
};
export type KnowledgeEntity = {
  id: string;
  revision: string;
  fields: KnowledgeFields;
  status: 'active' | 'archived' | 'needs_review' | 'superseded';
  created_at: string;
  updated_at: string;
  saved_state: 'saved';
  projection_state: 'unknown';
};
export type KnowledgeEditorState = {
  schema_version: 1;
  entity: KnowledgeEntity | null;
  entity_types: string[];
};
export type KnowledgeAction =
  | 'knowledge.create'
  | 'knowledge.edit'
  | 'knowledge.archive'
  | 'knowledge.restore'
  | 'knowledge.resolve'
  | 'knowledge.make_general';
export type KnowledgeReview = {
  review_id: string;
  action: KnowledgeAction;
  entity_id: string | null;
  revision: string;
  fields_digest: string;
  reuse_entity_id: string | null;
};
export type KnowledgeCommand = {
  command_id: string;
  type: KnowledgeAction;
  payload: Record<string, unknown>;
};
export type KnowledgeReceipt = {
  command_id: string;
  status: 'completed' | 'partial' | 'rejected';
  code?: string;
  entity_id?: string;
  revision?: string;
  saved_state?: 'saved';
  projection_state?: 'pending' | 'unknown';
  reused?: boolean;
};
export type KnowledgeTransport = {
  load(entityId: string | null): Promise<KnowledgeEditorState>;
  review(
    action: KnowledgeAction,
    payload: Record<string, unknown>,
  ): Promise<KnowledgeReview>;
  execute(command: KnowledgeCommand): Promise<KnowledgeReceipt>;
  receipt(commandId: string): Promise<KnowledgeReceipt>;
};
const empty: KnowledgeFields = {
  entity_type: 'fact',
  subject: '',
  description: '',
  aliases: '',
  tags: '',
};
const CHANGED_MEANWHILE =
  'This memory changed meanwhile, so nothing was saved. What you typed is still here. To see the memory as it is now, discard it and load again.';
type State = {
  saved: KnowledgeEditorState | null;
  draft: KnowledgeFields;
  review: KnowledgeReview | null;
  receipt: KnowledgeReceipt | null;
  /** What the receipt is for. */
  done: KnowledgeAction | null;
  busy: boolean;
  pending: boolean;
  revoked: boolean;
  dirty: boolean;
  error: string;
};
/** Retain in the authenticated controller lifetime; purge on auth loss and wire pending to beforeunload. */
export function createKnowledgeEditorSession(
  entityId: string | null,
  transport: KnowledgeTransport,
  guard: () => void,
  newId: () => string = () => crypto.randomUUID(),
) {
  let target = entityId;
  let state: State = {
    saved: null,
    draft: { ...empty },
    review: null,
    receipt: null,
    done: null,
    busy: false,
    pending: false,
    revoked: false,
    dirty: false,
    error: '',
  };
  let epoch = 0;
  let operation: Promise<unknown> | null = null;
  // Only the currently visible original is reachable for receipt recovery.
  // A new attempt is admitted only after this one is terminal.
  let attempt: KnowledgeCommand | null = null;
  let reviewedPayload: Record<string, unknown> | null = null;
  const listeners = new Set<() => void>();
  const emit = (patch: Partial<State>) => {
    state = { ...state, ...patch };
    listeners.forEach((notify) => notify());
  };
  const authority = (ticket = epoch) => {
    if (state.revoked || ticket !== epoch)
      throw new Error('authentication_required');
    guard();
  };
  async function read<T>(call: () => Promise<T>) {
    const ticket = epoch;
    authority(ticket);
    const result = await call();
    authority(ticket);
    return result;
  }
  async function run<T>(call: () => Promise<T>) {
    authority();
    if (operation) throw new Error('knowledge_operation_busy');
    const ticket = epoch;
    emit({ busy: true, error: '' });
    const pending = Promise.resolve().then(call);
    operation = pending;
    try {
      return await pending;
    } catch (error) {
      if (ticket === epoch)
        emit({
          error:
            clientError(error).code === 'knowledge_changed'
              ? CHANGED_MEANWHILE
              : "Row-Bot couldn't confirm that. Your draft is kept.",
        });
      throw error;
    } finally {
      if (operation === pending) operation = null;
      if (ticket === epoch) emit({ busy: false });
    }
  }
  function accept(command: KnowledgeCommand, result: KnowledgeReceipt) {
    if (
      result.command_id !== command.command_id ||
      (result.status === 'completed' &&
        (!result.entity_id ||
          !result.revision ||
          result.saved_state !== 'saved' ||
          (target !== null && result.entity_id !== target)))
    )
      throw new Error('knowledge_receipt_changed');
    const { saved, draft } = state;
    if (result.status === 'completed') target = result.entity_id!;
    // Saved: the entry is at the receipt's revision now, so the next change saves too (it was refused as
    // changed elsewhere). Its fields are what was saved; the draft stays as typed. One just added has an
    // entry from here on (U143); one Row-Bot already had may say more, so it is read before a change.
    const entity: KnowledgeEntity | null =
      saved?.entity ??
      (result.reused
        ? null
        : {
            id: result.entity_id ?? '',
            revision: '',
            fields: draft,
            status: 'active',
            created_at: '',
            updated_at: '',
            saved_state: 'saved',
            projection_state: 'unknown',
          });
    emit({
      receipt: result,
      done: command.type,
      pending: result.status === 'partial',
      review: null,
      ...(result.status === 'completed' && saved
        ? {
            saved: {
              ...saved,
              entity: entity && {
                ...entity,
                revision: result.revision!,
                fields: { ...draft },
              },
            },
            dirty: false,
          }
        : {}),
    });
    // Keep draft until an explicit load; an event/read response cannot overwrite it.
  }
  /** "Saved." is said of the last change only: it goes when the next begins (U143). */
  const settled = (): Partial<State> =>
    state.receipt?.status === 'partial' ? {} : { receipt: null };
  const session = {
    getSnapshot: () => state,
    subscribe(notify: () => void) {
      listeners.add(notify);
      return () => {
        listeners.delete(notify);
      };
    },
    getTarget: () => target,
    setField(name: keyof KnowledgeFields, value: string) {
      authority();
      if (operation || state.pending) return;
      reviewedPayload = null;
      emit({
        draft: { ...state.draft, [name]: value },
        dirty: true,
        review: null,
        ...settled(),
      });
    },
    load: (discardDraft = false) =>
      run(async () => {
        if (state.pending || (state.dirty && !discardDraft))
          throw new Error('knowledge_draft_retained');
        emit(settled());
        const value = await read(() => transport.load(target));
        if ((value.entity?.id ?? null) !== target)
          throw new Error('knowledge_target_changed');
        reviewedPayload = null;
        emit({
          saved: value,
          draft: { ...(value.entity?.fields ?? empty) },
          dirty: false,
          review: null,
          receipt: null,
        });
      }),
    review: (action: KnowledgeAction) =>
      run(async () => {
        if (state.pending || !state.saved)
          throw new Error('knowledge_review_unavailable');
        if ((action === 'knowledge.create') !== (target === null))
          throw new Error('knowledge_target_changed');
        emit(settled());
        // A change always names the version it is for: without one, the memory is read first.
        if (target !== null && !state.saved.entity?.revision) {
          const value = await read(() => transport.load(target));
          if (value.entity?.id !== target || !value.entity.revision)
            throw new Error('knowledge_target_changed');
          emit({ saved: value });
        }
        const payload: Record<string, unknown> = {
          entity_id: target,
          revision: state.saved.entity?.revision ?? '',
        };
        if (action === 'knowledge.create' || action === 'knowledge.edit')
          payload.fields = { ...state.draft };
        const review = await read(() =>
          transport.review(action, structuredClone(payload)),
        );
        if (
          review.action !== action ||
          review.entity_id !== target ||
          !review.review_id ||
          !review.revision ||
          !review.fields_digest
        )
          throw new Error('knowledge_review_changed');
        reviewedPayload = { ...payload, revision: review.revision };
        emit({ review });
      }),
    dismissReview() {
      authority();
      if (!operation) {
        reviewedPayload = null;
        emit({ review: null });
      }
    },
    confirm: () =>
      run(async () => {
        const review = state.review;
        if (!review || !reviewedPayload || state.pending)
          throw new Error('knowledge_review_unavailable');
        const command: KnowledgeCommand = {
          command_id: newId(),
          type: review.action,
          payload: {
            ...structuredClone(reviewedPayload),
            review_id: review.review_id,
          },
        };
        attempt = command;
        reviewedPayload = null;
        emit({ review: null, pending: true });
        const result = await read(() =>
          transport.execute(structuredClone(command)),
        );
        accept(command, result);
        return result;
      }),
    async save(action: KnowledgeAction) {
      await this.review(action);
      return this.confirm();
    },
    refresh: () =>
      run(async () => {
        if (!attempt) throw new Error('knowledge_operation_unavailable');
        const command = attempt;
        const result = await read(() => transport.receipt(command.command_id));
        accept(command, result);
        return result;
      }),
    /** The draft stays; a save that waited for its answer is let go of, never sent again by itself. */
    signedOut() {
      epoch++;
      operation = null;
      attempt = null;
      reviewedPayload = null;
      emit({
        review: null,
        receipt: null,
        busy: false,
        pending: false,
        error: state.pending ? MAY_BE_SAVED : '',
      });
    },
    purge() {
      epoch++;
      target = null;
      attempt = null;
      reviewedPayload = null;
      emit({
        saved: null,
        draft: { ...empty },
        review: null,
        receipt: null,
        revoked: true,
        busy: false,
        dirty: false,
        pending: false,
        error: '',
      });
    },
  };
  return session;
}
export type KnowledgeEditorSession = ReturnType<
  typeof createKnowledgeEditorSession
>;
export default function KnowledgeEditor({
  session,
  heading = true,
  summaryOnly = false,
}: {
  session: KnowledgeEditorSession;
  /** False inside a dialog whose title already names the editor. */
  heading?: boolean;
  /** A document's summary: its text alone, in one box (U87). */
  summaryOnly?: boolean;
}) {
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot);
  const perform = (call: () => Promise<unknown>) => {
    void call().catch(() => {});
  };
  // Why nothing was saved is said beside Save: both are scrolled to, the words first if the window is too low.
  const said = useRef<HTMLDivElement>(null);
  const actions = useRef<HTMLDivElement>(null);
  const refused = state.error || state.receipt?.status === 'rejected';
  useEffect(() => {
    if (!refused) return;
    actions.current?.scrollIntoView?.({ block: 'nearest' });
    said.current?.scrollIntoView?.({ block: 'nearest' });
  }, [refused]);
  if (state.revoked) return <p>Sign in again to open knowledge.</p>;
  const locked = state.busy || state.pending;
  const outcome = (state.receipt || state.pending || state.error) && (
    <div className="stack" ref={said}>
      {state.receipt?.status === 'completed' && (
        <p role="status">
          {state.receipt.reused ? 'Row-Bot already had this memory.' : 'Saved.'}{' '}
          {state.receipt.projection_state === 'pending' &&
            'Search and the wiki vault catch up in a moment.'}
        </p>
      )}
      {state.receipt?.status === 'rejected' && (
        <p role="status">{CHANGED_MEANWHILE}</p>
      )}
      {state.pending && (
        <p role="status">
          Row-Bot couldn&apos;t confirm the change. Check again before changing
          anything else.
        </p>
      )}
      {(state.pending || state.receipt) && (
        <Button disabled={state.busy} onClick={() => perform(session.refresh)}>
          Check again
        </Button>
      )}
      {state.error && (
        <ErrorState title="That didn’t work">{state.error}</ErrorState>
      )}
    </div>
  );
  return (
    <section
      className="stack"
      aria-label="Knowledge editor"
      aria-busy={state.busy}
    >
      {heading && <h2>{session.getTarget() ? 'Edit memory' : 'Add memory'}</h2>}
      {!state.saved && (
        <Button disabled={locked} onClick={() => perform(() => session.load())}>
          Open editor
        </Button>
      )}
      {!state.saved && outcome}
      {state.saved && (
        <>
          {!summaryOnly && (
            <>
              <Field label="Subject">
                <Input
                  required
                  maxLength={256}
                  value={state.draft.subject}
                  disabled={locked}
                  onChange={(e) => session.setField('subject', e.target.value)}
                />
              </Field>
              <Field label="Type">
                <Select
                  value={state.draft.entity_type}
                  disabled={locked}
                  onChange={(e) =>
                    session.setField('entity_type', e.target.value)
                  }
                >
                  {state.saved.entity_types.map((type) => (
                    <option key={type} value={type}>
                      {humanizeToken(type)}
                    </option>
                  ))}
                </Select>
              </Field>
            </>
          )}
          <Field label={summaryOnly ? 'Summary' : 'Description'}>
            <textarea
              className="input"
              rows={summaryOnly ? 10 : 5}
              maxLength={32768}
              value={state.draft.description}
              disabled={locked}
              onChange={(e) => session.setField('description', e.target.value)}
            />
          </Field>
          {!summaryOnly && (
            <>
              <Field label="Aliases (comma-separated)">
                <Input
                  maxLength={4096}
                  value={state.draft.aliases}
                  disabled={locked}
                  onChange={(e) => session.setField('aliases', e.target.value)}
                />
              </Field>
              <Field label="Tags (comma-separated)">
                <Input
                  maxLength={4096}
                  value={state.draft.tags}
                  disabled={locked}
                  onChange={(e) => session.setField('tags', e.target.value)}
                />
              </Field>
              {state.saved.entity && (
                <p>Status: {humanizeToken(state.saved.entity.status)}.</p>
              )}
            </>
          )}
          {outcome}
          <div className="button-row" ref={actions}>
            <Button
              variant="primary"
              disabled={locked || !state.draft.subject.trim()}
              onClick={() =>
                perform(() =>
                  session.save(
                    session.getTarget() ? 'knowledge.edit' : 'knowledge.create',
                  ),
                )
              }
            >
              Save
            </Button>
            {state.saved.entity && !summaryOnly && (
              <>
                <Button
                  disabled={locked || state.dirty}
                  onClick={() =>
                    perform(() =>
                      session.save(
                        state.saved!.entity!.status === 'archived'
                          ? 'knowledge.restore'
                          : 'knowledge.archive',
                      ),
                    )
                  }
                >
                  {state.saved.entity.status === 'archived'
                    ? 'Restore'
                    : 'Archive'}
                </Button>
                {state.saved.entity.status === 'needs_review' && (
                  <Button
                    disabled={locked || state.dirty}
                    onClick={() =>
                      perform(() => session.save('knowledge.resolve'))
                    }
                  >
                    Mark as reviewed
                  </Button>
                )}
              </>
            )}
            {session.getTarget() && (
              <Button
                disabled={locked}
                onClick={() => perform(() => session.load(true))}
              >
                {state.dirty ? 'Discard changes and load again' : 'Load again'}
              </Button>
            )}
          </div>
        </>
      )}
    </section>
  );
}
