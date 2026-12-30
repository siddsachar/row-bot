import { useState } from 'react';
import { Brain, SquareArrowOutUpRight, CirclePause } from 'lucide-react';
import type { UsedMemory } from '../../api/types';
import { clientError } from '../../api/errors';
import { useOptionalRuntime } from '../../runtime';
import { humanizeToken } from '../../ui/format';
import { useOverlay } from '../../ui/overlays';
import { Disclosure, IconButton } from '../../ui/primitives';
import { plural } from '../home/home-format';
import { MemoryEditor } from './MemorySavedCard';

/**
 * Used N memories, or Recalled N memories this turn (G2): the saved memories the reply's turn
 * newly recalled, read when the person opens the line, each as it is saved
 * now. One recalled in an earlier turn and still in view isn't listed, so the
 * line says "used" only when no earlier turn recalled any. Hold for review sends a memory to Knowledge's Review:
 * no chat recalls it until the person decides there. The toast offers Undo.
 */
export function UsedMemories({
  count,
  all = false,
  conversation,
  messageId,
}: {
  count: number;
  /** Whether these are all the memories the reply had in view. */
  all?: boolean;
  conversation: string;
  messageId: string;
}) {
  const runtime = useOptionalRuntime();
  const { notify } = useOverlay();
  const controller = runtime?.controller;
  const owner = runtime?.knowledgeOwner?.get() ?? null;
  const [items, setItems] = useState<UsedMemory[] | null>(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState('');
  async function load() {
    if (!controller) return;
    setError('');
    try {
      const view = await controller.usedMemories(conversation, messageId);
      setItems(view?.items ?? []);
    } catch (cause) {
      setError(clientError(cause).message);
    }
  }
  async function undoHold(item: UsedMemory) {
    if (!controller) return;
    try {
      const result = await controller.undoHoldUsedMemory(
        conversation,
        messageId,
        item.memory_id,
      );
      if (result) notify(result.message);
      void load();
    } catch (cause) {
      notify(clientError(cause).message, 'danger');
    }
  }
  async function holdForReview(item: UsedMemory) {
    if (!controller || busy) return;
    setBusy(item.memory_id);
    try {
      const result = await controller.holdUsedMemoryForReview(
        conversation,
        messageId,
        item.memory_id,
      );
      if (result?.status === 'held') {
        notify(result.message, undefined, {
          label: 'Undo',
          title: `Undo: keep '${result.subject || item.subject}' as it was`,
          onAction: () => void undoHold(item),
        });
      } else if (result) {
        notify(result.message);
      }
      await load();
    } catch (cause) {
      notify(clientError(cause).message, 'danger');
    } finally {
      setBusy('');
    }
  }
  const shown = items?.length ?? count;
  return (
    <Disclosure
      className="used-memories"
      summary={
        <span className="used-memories-summary">
          <Brain size={14} aria-hidden />
          {`${all ? 'Used' : 'Recalled'} ${plural(shown, 'memory', 'memories')}${all ? '' : ' this turn'}`}
        </span>
      }
      onOpenChange={(open) => {
        if (open) void load();
      }}
    >
      {error ? (
        <p role="status" className="transcript-card-error">
          {error}
        </p>
      ) : items === null ? (
        <p className="used-memories-note" aria-busy="true">
          Reading the memories…
        </p>
      ) : items.length === 0 ? (
        <p className="used-memories-note">None to show.</p>
      ) : (
        <ul
          className="used-memories-list"
          aria-label="Memories recalled this turn"
        >
          {items.map((item) =>
            item.saved ? (
              <li key={item.memory_id}>
                <span className="used-memories-subject">{item.subject}</span>
                {item.status === 'needs_review' ? (
                  <small>In Review</small>
                ) : (
                  item.entity_type && (
                    <small>{humanizeToken(item.entity_type)}</small>
                  )
                )}
                {item.status !== 'needs_review' && (
                  <IconButton
                    size="sm"
                    label={`Hold '${item.subject}' for review`}
                    title="Hold for review: stop recalling this until you check it in Review"
                    disabled={busy !== ''}
                    onClick={() => void holdForReview(item)}
                  >
                    <CirclePause size={14} aria-hidden />
                  </IconButton>
                )}
                {owner && (
                  <IconButton
                    size="sm"
                    label={`Open '${item.subject}'`}
                    onClick={() => {
                      try {
                        owner.open(item.memory_id);
                        setEditing(true);
                      } catch (cause) {
                        notify(clientError(cause).message, 'danger');
                      }
                    }}
                  >
                    <SquareArrowOutUpRight size={14} aria-hidden />
                  </IconButton>
                )}
              </li>
            ) : (
              <li key={item.memory_id} data-state="deleted">
                <span className="used-memories-subject">
                  A memory deleted since
                </span>
              </li>
            ),
          )}
        </ul>
      )}
      {editing && owner && (
        <MemoryEditor
          owner={owner}
          onClosed={() => setEditing(false)}
          onMutation={() => void load()}
        />
      )}
    </Disclosure>
  );
}
