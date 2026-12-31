import { useEffect, useRef, useSyncExternalStore } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { X } from 'lucide-react';
import { DialogHeading, useNotify } from '../../ui/overlays';
import { Button } from '../../ui/primitives';
import KnowledgeEditor, {
  type KnowledgeAction,
  type KnowledgeEditorSession,
} from './KnowledgeEditor';
import KnowledgeRelations from './KnowledgeRelations';
import type { KnowledgeSessions } from './knowledge-sessions';

/** What a finished change did, as the memory lists say it. */
const doneWords: Record<KnowledgeAction, string> = {
  'knowledge.create': 'saved',
  'knowledge.edit': 'saved',
  'knowledge.archive': 'archived',
  'knowledge.restore': 'restored',
  'knowledge.resolve': 'marked as reviewed',
  'knowledge.make_general': 'moved to general memory',
};

const never = () => () => {};

function EditorDialogBody({
  owner,
  session,
  summaryOnly,
  onMutation,
}: {
  owner: KnowledgeSessions;
  session: KnowledgeEditorSession;
  summaryOnly: boolean;
  onMutation?(): void;
}) {
  const state = useSyncExternalStore(session.subscribe, session.getSnapshot);
  const notify = useNotify();
  const relations = owner.relations();
  const priorRevision = useRef<string | null>(null);
  const revision = state.saved?.entity?.revision ?? null;
  const savedHere = state.receipt?.revision;
  useEffect(() => {
    // Changed by a reload (elsewhere); a save made here is told once, by its receipt below.
    if (
      priorRevision.current &&
      revision &&
      priorRevision.current !== revision &&
      revision !== savedHere
    )
      onMutation?.();
    priorRevision.current = revision;
  }, [revision, savedHere, onMutation]);
  // A completed save changed the memory even before the saved entry is
  // reloaded: what shows it elsewhere reads it again.
  const receipt = state.receipt;
  const seenReceipt = useRef(receipt);
  // Done once it is saved: the dialog closes, and a notice says so (U79).
  useEffect(() => {
    if (receipt === seenReceipt.current) return;
    seenReceipt.current = receipt;
    if (receipt?.status !== 'completed') return;
    onMutation?.();
    const { done, draft } = session.getSnapshot();
    notify(
      summaryOnly
        ? 'Summary saved.'
        : receipt.reused
          ? 'Row-Bot already had this memory.'
          : `${draft.subject.trim()} ${doneWords[done ?? 'knowledge.edit']}.`,
    );
    owner.close();
  }, [receipt, onMutation, owner, session, summaryOnly, notify]);
  // Linked or replaced here: the memory above is read again, so it can be changed at once.
  const linked = useSyncExternalStore(
    relations?.subscribe ?? never,
    () => relations?.getSnapshot().receipt ?? null,
  );
  const seenLinked = useRef(linked);
  useEffect(() => {
    if (linked === seenLinked.current) return;
    seenLinked.current = linked;
    if (linked?.status !== 'completed') return;
    onMutation?.();
    if (!session.getSnapshot().dirty) void session.load().catch(() => {});
  }, [linked, onMutation, session]);
  return (
    <div className="stack">
      <KnowledgeEditor
        session={session}
        heading={false}
        summaryOnly={summaryOnly}
      />
      {state.saved?.entity && !relations && !summaryOnly && (
        <Button onClick={() => owner.openRelations()}>
          Relations and replacement
        </Button>
      )}
      {relations && !summaryOnly && <KnowledgeRelations session={relations} />}
    </div>
  );
}

/** Route-independent, single-instance editor overlay backed by the auth-owned session. */
export default function KnowledgeEditorDialog({
  owner,
  onMutation,
}: {
  owner: KnowledgeSessions;
  onMutation?(): void;
}) {
  const state = useSyncExternalStore(owner.subscribe, owner.getSnapshot);
  const selected = owner.selected();
  const creating = Boolean(selected && !selected.getTarget());
  const returnFocus = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (selected || typeof document === 'undefined') return;
    const remember = (event: FocusEvent) => {
      if (event.target instanceof HTMLElement)
        returnFocus.current = event.target;
    };
    if (document.activeElement instanceof HTMLElement)
      returnFocus.current = document.activeElement;
    document.addEventListener('focusin', remember);
    return () => document.removeEventListener('focusin', remember);
  }, [selected]);
  if (!state.active) return null;
  return (
    <Dialog.Root
      open={Boolean(selected)}
      onOpenChange={(open) => {
        if (!open) {
          const target = returnFocus.current;
          owner.close();
          queueMicrotask(() => target?.focus());
        }
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="overlay-backdrop" />
        <Dialog.Content
          className="dialog knowledge-editor-dialog"
          aria-describedby="knowledge-editor-description"
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            returnFocus.current?.focus();
            returnFocus.current = null;
          }}
        >
          <header className="dialog-header">
            <DialogHeading
              title={
                state.summaryOf
                  ? 'Edit summary'
                  : creating
                    ? 'Add memory'
                    : 'Edit memory'
              }
              description={
                state.summaryOf
                  ? `What Row-Bot remembers ${state.summaryOf} is about. If you close this without saving, what you typed is still here next time.`
                  : creating
                    ? 'Something Row-Bot should remember. If you close this without saving, what you typed is still here next time.'
                    : 'Change what Row-Bot remembers. If you close this without saving, what you typed is still here next time.'
              }
              descriptionId="knowledge-editor-description"
            />
            <Dialog.Close asChild>
              <Button
                iconOnly
                variant="ghost"
                aria-label="Close knowledge editor"
              >
                <X size={20} aria-hidden />
              </Button>
            </Dialog.Close>
          </header>
          <div className="dialog-body">
            {state.error && <p role="status">{state.error}</p>}
            {selected && (
              <EditorDialogBody
                owner={owner}
                session={selected}
                summaryOnly={Boolean(state.summaryOf)}
                onMutation={onMutation}
              />
            )}
          </div>
          <footer className="dialog-footer">
            <Dialog.Close asChild>
              <Button>Close</Button>
            </Dialog.Close>
          </footer>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
