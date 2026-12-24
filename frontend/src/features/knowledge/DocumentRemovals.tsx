import { useEffect, useEffectEvent, useRef, useSyncExternalStore } from 'react';
import { X } from 'lucide-react';
import { Button, IconButton } from '../../ui/primitives';
import {
  createDocumentRemovalSession,
  refusal,
  type DocumentRemovalOutcome,
  type DocumentRemovalSession,
  type DocumentRemovalTransport,
} from './DocumentRemoval';

/** A removal that ended: what it did, for the page to say and to read again. */
export type DocumentRemoved = {
  label: string;
  outcome: DocumentRemovalOutcome;
};

/**
 * The removals in progress, one per document (`null`: every document). A
 * finished one leaves at once; one that failed, stopped part way or could
 * not be confirmed stays until the person settles it.
 */
export function createDocumentRemovals(transport: DocumentRemovalTransport) {
  const sessions = new Map<
    string,
    { label: string; session: DocumentRemovalSession }
  >();
  const listeners = new Set<() => void>();
  let state: { revision: number; removed: DocumentRemoved | null } = {
      revision: 0,
      removed: null,
    },
    disposed = false;
  const emit = (patch: Partial<typeof state> = {}) => {
    state = { ...state, ...patch, revision: state.revision + 1 };
    listeners.forEach((notify) => notify());
  };
  /** On its way, not confirmed or stopped part way: to settle, not to start again. */
  const unsettled = ({ session }: { session: DocumentRemovalSession }) => {
    const { busy, pending, receipt } = session.getSnapshot();
    return busy || pending || !!receipt?.removal;
  };
  return {
    getSnapshot: () => state,
    subscribe(notify: () => void) {
      listeners.add(notify);
      return () => {
        listeners.delete(notify);
      };
    },
    entries: () => [...sessions.entries()],
    /** Removing every document has started and isn't settled. */
    removingAll: () => {
      const all = sessions.get('*');
      return !!all && unsettled(all);
    },
    /** How many documents removing every one would take, and how many of them are from before 4.6.0. */
    async count() {
      const { source_count, by_name_count = 0 } = await transport.review(null);
      if (disposed) throw new Error('authentication_required');
      return { count: source_count, old: by_name_count };
    },
    /**
     * Remove what the person just confirmed, or carry on where it stopped.
     * True when the documents changed since, so nothing was removed: ask again.
     */
    async remove(id: string | null, label: string, count?: number) {
      if (disposed) return false;
      const key = id ?? '*';
      let row = sessions.get(key);
      if (!row) {
        const session = createDocumentRemovalSession(id, transport, () => {
          if (disposed) throw new Error('authentication_required');
        });
        session.subscribe(() => {
          if (!disposed) emit();
        });
        row = { label, session };
        sessions.set(key, row);
      }
      row.label = label;
      const { session } = row;
      const before = session.getSnapshot();
      if (before.busy) return false;
      try {
        if (before.pending) await session.refresh();
        else if (before.receipt?.removal) await session.finish();
        else await session.remove(count);
      } catch (error) {
        // The session says what is left to do; its row shows it.
        return !disposed && refusal(error) === 'document_review_changed';
      }
      const outcome = session.getSnapshot().receipt?.removal;
      if (disposed || outcome?.status !== 'complete') return false;
      sessions.delete(key);
      emit({ removed: { label, outcome } });
      return false;
    },
    /** Stop showing a removal that changed nothing. */
    dismiss(key: string) {
      if (sessions.delete(key)) emit();
    },
    hasRetained: () => !disposed && [...sessions.values()].some(unsettled),
    dispose() {
      if (disposed) return;
      disposed = true;
      sessions.forEach((row) => row.session.purge());
      sessions.clear();
      emit({ removed: null });
      listeners.clear();
    },
  };
}
export type DocumentRemovals = ReturnType<typeof createDocumentRemovals>;

/** One removal that isn't finished: where it stands and its one next step. */
function UnfinishedRemoval({
  label,
  session,
  onContinue,
  onDismiss,
}: {
  label: string;
  session: DocumentRemovalSession;
  onContinue: () => void;
  onDismiss: () => void;
}) {
  const { busy, pending, receipt, error } = useSyncExternalStore(
    session.subscribe,
    session.getSnapshot,
  );
  if (busy)
    return (
      <p role="status" className="settings-divided document-queue-note">
        Removing {label}…
      </p>
    );
  const started = receipt?.removal;
  const [words, action] = pending
    ? [`Row-Bot couldn't confirm the removal of ${label}.`, 'Check again']
    : started
      ? [
          started.status === 'pending'
            ? `${label}: Row-Bot is still reading. Finish removing once that stops.`
            : `Removing ${label} didn't finish.`,
          'Finish removing',
        ]
      : [`Row-Bot didn't remove ${label}.`, 'Try again'];
  return (
    <div
      role="alert"
      className="settings-divided document-queue-note document-removal-note"
    >
      <span>
        {words} {error}
      </span>
      <Button
        variant="ghost"
        className="settings-link"
        aria-label={`${action}: ${label}`}
        onClick={onContinue}
      >
        {action}
      </Button>
      {!pending && !started && (
        <IconButton size="sm" label={`Dismiss ${label}`} onClick={onDismiss}>
          <X size={14} aria-hidden />
        </IconButton>
      )}
    </div>
  );
}

/** Removals that aren't finished, above the documents they are about. */
export default function UnfinishedRemovals({
  owner,
  onRemoveAll,
  onRemoved,
}: {
  owner: DocumentRemovals;
  /** Removing every document again asks again: there may be more of them now. */
  onRemoveAll: () => void;
  /** A removal finished while this page is open. */
  onRemoved: (removed: DocumentRemoved) => void;
}) {
  const { removed } = useSyncExternalStore(owner.subscribe, owner.getSnapshot);
  const seen = useRef(removed);
  const announce = useEffectEvent(onRemoved);
  useEffect(() => {
    if (!removed || removed === seen.current) return;
    seen.current = removed;
    announce(removed);
  }, [removed]);
  return owner.entries().map(([key, { label, session }]) => (
    <UnfinishedRemoval
      key={key}
      label={label}
      session={session}
      onContinue={() => {
        if (key === '*' && !owner.removingAll()) onRemoveAll();
        else void owner.remove(key === '*' ? null : key, label);
      }}
      onDismiss={() => owner.dismiss(key)}
    />
  ));
}
