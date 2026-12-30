import {
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react';
import { Brain, Pencil, Redo2, Undo2 } from 'lucide-react';
import { clientError } from '../../api/errors';
import { useOptionalRuntime } from '../../runtime';
import { useOverlay } from '../../ui/overlays';
import { IconButton } from '../../ui/primitives';
import KnowledgeEditorDialog from '../knowledge/KnowledgeEditorDialog';
import { watchForgotten } from '../knowledge/forget-by-source';
import {
  UnaskedLines,
  unaskedChangesIO,
  useUnaskedChanges,
} from '../knowledge/UnaskedChanges';
import type { KnowledgeSessions } from '../knowledge/knowledge-sessions';

/** What the save did, as its step's result says (G1). */
export type MemorySaveAction = 'added' | 'updated' | 'replaced' | 'unchanged';

/**
 * Remembered: <subject> (G1). The memory a save_memory step saved, re-read by
 * id: Edit opens it here, and Undo forgets a memory the save added, at once
 * and without asking (it is the person's own action), with Redo on its toast
 * and on the chip. A save that merged into or replaced a memory the person
 * already had offers Edit only: Undo would delete more than it saved.
 */
export function MemorySavedCard({
  memoryId,
  subject,
  action,
  messageId,
  conversation,
  onEdited,
  children,
}: {
  memoryId: string;
  subject: string;
  action: MemorySaveAction;
  messageId: string;
  conversation?: string | null;
  onEdited?(): void;
  /** What the step did that the person should see, under the memory's name. */
  children?: ReactNode;
}) {
  const runtime = useOptionalRuntime();
  const { notify } = useOverlay();
  const controller = runtime?.controller;
  const owner = runtime?.knowledgeOwner?.get() ?? null;
  // The memory as it is now: deleted since (here or elsewhere), or renamed.
  const [current, setCurrent] = useState<{
    exists: boolean;
    subject: string;
    revision: string;
  } | null>(null);
  const [state, setState] = useState<'idle' | 'busy' | 'forgotten'>('idle');
  const [note, setNote] = useState('');
  const [editing, setEditing] = useState(false);
  const [reload, setReload] = useState(0);
  // Forgotten or brought back from the chat's menu: say so without a reload (U79).
  useEffect(() => watchForgotten(() => setReload((value) => value + 1)), []);
  useEffect(() => {
    if (!controller) return;
    const abort = new AbortController();
    controller.knowledgeEntityDetail(memoryId, abort.signal).then(
      (detail) => {
        if (abort.signal.aborted || !detail) return;
        if (detail.availability === 'missing')
          setCurrent({ exists: false, subject: '', revision: '' });
        else if (detail.availability === 'available') {
          setCurrent({
            exists: true,
            subject: detail.subject,
            revision: detail.revision,
          });
          setState((value) => (value === 'forgotten' ? 'idle' : value));
        }
      },
      () => undefined,
    );
    return () => abort.abort();
  }, [controller, memoryId, reload]);
  const name = (current?.exists && current.subject) || subject || 'a memory';
  const gone = state === 'forgotten' || current?.exists === false;
  const canUndo =
    action === 'added' &&
    // Undo forgets the memory this chip shows, so it waits until that is read.
    Boolean(controller && conversation && messageId && current?.revision) &&
    !gone;

  async function redo() {
    if (!controller || !conversation) return;
    setState('busy');
    try {
      const result = await controller.restoreSavedMemory(
        conversation,
        messageId,
      );
      if (result?.status === 'restored') {
        setState('idle');
        setNote('');
        setReload((value) => value + 1);
        notify(result.message);
        return;
      }
      // Its copy is gone, so Redo is too; read again what is saved now.
      setState('idle');
      setCurrent({ exists: false, subject: '', revision: '' });
      setReload((value) => value + 1);
      setNote(result?.message ?? '');
    } catch (cause) {
      setState('forgotten');
      notify(clientError(cause).message, 'danger');
    }
  }
  async function undo() {
    if (!controller || !conversation || !current || state === 'busy') return;
    setState('busy');
    setNote('');
    try {
      const result = await controller.forgetSavedMemory(
        conversation,
        messageId,
        current.revision,
      );
      if (result?.status === 'forgotten') {
        setState('forgotten');
        notify(result.message, undefined, {
          label: 'Redo',
          title: `Bring back '${result.subject || name}'`,
          onAction: () => void redo(),
        });
        return;
      }
      setState('idle');
      if (result?.status === 'gone')
        setCurrent({ exists: false, subject: '', revision: '' });
      if (result?.status === 'changed') setReload((value) => value + 1);
      setNote(result?.message ?? "This memory can't be undone.");
    } catch (cause) {
      setState('idle');
      setNote(clientError(cause).message);
    }
  }
  const verb = gone
    ? 'Forgotten'
    : action === 'updated'
      ? 'Updated memory'
      : action === 'unchanged'
        ? 'Already remembered'
        : 'Remembered';
  return (
    <div
      className="transcript-card memory-saved"
      data-kind="memory"
      data-state={gone ? 'forgotten' : 'saved'}
      role="group"
      aria-label={`${verb}: ${name}`}
    >
      <Brain className="transcript-card-icon" aria-hidden />
      <div className="transcript-card-text">
        <span>
          {verb}: <strong>{name}</strong>
        </span>
      </div>
      <div className="transcript-card-actions">
        {!gone && owner && (
          <IconButton
            size="sm"
            label={`Edit '${name}'`}
            onClick={() => {
              try {
                owner.open(memoryId);
                setEditing(true);
              } catch (cause) {
                notify(clientError(cause).message, 'danger');
              }
            }}
          >
            <Pencil size={15} aria-hidden />
          </IconButton>
        )}
        {canUndo && (
          <IconButton
            size="sm"
            label={`Undo: forget '${name}'`}
            disabled={state === 'busy'}
            aria-busy={state === 'busy' || undefined}
            onClick={() => void undo()}
          >
            <Undo2 size={15} aria-hidden />
          </IconButton>
        )}
        {state === 'forgotten' && !note && (
          <IconButton
            size="sm"
            label={`Redo: bring back '${name}'`}
            onClick={() => void redo()}
          >
            <Redo2 size={15} aria-hidden />
          </IconButton>
        )}
      </div>
      {children}
      {note && (
        <p role="status" className="transcript-card-error">
          {note}
        </p>
      )}
      {editing && owner && (
        <MemoryEditor
          owner={owner}
          onClosed={() => setEditing(false)}
          onMutation={() => {
            setReload((value) => value + 1);
            onEdited?.();
          }}
        />
      )}
    </div>
  );
}

/**
 * Updated memory: <subject>, only where the update changed something the
 * person said nothing of (U92), with the words it took and a way to put them
 * back. An ordinary update shows nothing here.
 */
export function MemoryChangedCard({
  memoryId,
  subject,
  callId,
  conversation,
}: {
  memoryId: string;
  subject: string;
  callId: string;
  conversation?: string | null;
}) {
  const controller = useOptionalRuntime()?.controller;
  const service = useMemo(
    () => (controller ? unaskedChangesIO(controller) : null),
    [controller],
  );
  const [reload, setReload] = useState(0);
  useEffect(() => watchForgotten(() => setReload((value) => value + 1)), []);
  const changes = useUnaskedChanges(memoryId, reload, service);
  // A later update of the memory has its own line, at its own step.
  const here =
    changes.view?.call_id === callId &&
    changes.view.conversation_id === conversation &&
    changes.view.changes.length > 0;
  if (!here && !changes.said) return null;
  return (
    <MemorySavedCard
      memoryId={memoryId}
      subject={subject}
      action="updated"
      messageId=""
      conversation={conversation}
      onEdited={() => setReload((value) => value + 1)}
    >
      <UnaskedLines {...changes} view={here ? changes.view : null} />
    </MemorySavedCard>
  );
}

/** The editor a chip or a used memory opened: one dialog, gone again once it closes. */
export function MemoryEditor({
  owner,
  onClosed,
  onMutation,
}: {
  owner: KnowledgeSessions;
  onClosed(): void;
  onMutation(): void;
}) {
  useSyncExternalStore(owner.subscribe, owner.getSnapshot);
  const open = Boolean(owner.selected());
  useEffect(() => {
    if (!open) onClosed();
  }, [open, onClosed]);
  return <KnowledgeEditorDialog owner={owner} onMutation={onMutation} />;
}
