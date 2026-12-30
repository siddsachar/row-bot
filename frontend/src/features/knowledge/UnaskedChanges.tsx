import { useEffect, useRef, useState } from 'react';
import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';
import type {
  KnowledgeUnaskedChanges,
  KnowledgeUnaskedRequest,
  KnowledgeUnaskedResult,
} from '../../api/types';
import { useSaid } from './said';

/** What a chat's update of a memory changed though the person said nothing of it (U92). */
export type UnaskedChangesService = {
  read: (id: string, signal?: AbortSignal) => Promise<KnowledgeUnaskedChanges>;
  change: (
    id: string,
    body: KnowledgeUnaskedRequest,
  ) => Promise<KnowledgeUnaskedResult>;
};

export function unaskedChangesIO(
  controller: ClientController,
): UnaskedChangesService {
  return {
    read: controller.unaskedMemoryChanges,
    change: controller.putBackMemoryChange,
  };
}

const SHOWN = 4;

/**
 * The lines, and what the person's last press did. `revision` is read again
 * whenever it changes, and nothing is read while it is undefined.
 */
export function useUnaskedChanges(
  id: string,
  revision: string | number | undefined,
  service: UnaskedChangesService | null,
  onChanged?: (id: string) => void | Promise<void>,
) {
  const [read, setRead] = useState<KnowledgeUnaskedChanges | null>(null);
  const [asked, setAsked] = useState(0);
  const [busy, setBusy] = useState(false);
  const { said, setSaid, ours } = useSaid(revision);
  useEffect(() => {
    if (revision === undefined || !service) return;
    const controller = new AbortController();
    service.read(id, controller.signal).then(
      (value) => {
        if (!controller.signal.aborted) setRead(value ?? null);
      },
      () => {
        if (!controller.signal.aborted) setRead(null);
      },
    );
    return () => controller.abort();
  }, [id, revision, asked, service]);

  /** What happened is said here: on a phone a notice waits for the sheet. */
  async function press(action: 'put_back' | 'undo', changeId: string) {
    if (!service || busy) return;
    setBusy(true);
    try {
      const pressed = read?.changes.find(
        (change) => change.change_id === changeId,
      );
      const result = await service.change(id, { action, change_id: changeId });
      ours();
      setSaid({
        text:
          result.status === 'put_back' && pressed
            ? `${pressed.now ? 'Put back' : 'Kept'}: ${pressed.said}.`
            : result.message,
        undo: result.status === 'put_back' ? changeId : undefined,
      });
      if (result.status === 'put_back')
        setRead(
          (current) =>
            current && {
              ...current,
              changes: current.changes.filter(
                (change) => change.change_id !== changeId,
              ),
            },
        );
      // Read again, also after a refusal: the memory changed since.
      setAsked((count) => count + 1);
      await onChanged?.(id);
    } catch (cause) {
      setSaid({ text: clientError(cause).message });
    } finally {
      setBusy(false);
    }
  }
  return { view: read?.entity_id === id ? read : null, said, busy, press };
}

/**
 * One line for each: "Changed: Lives in Leeds, now Lives in London" with Put
 * it back, or "Left out: Is allergic to penicillin" with Keep it too.
 */
export function UnaskedLines({
  view,
  said,
  busy,
  press,
}: ReturnType<typeof useUnaskedChanges>) {
  const [all, setAll] = useState(false);
  // The pressed button is gone: focus goes to what was said.
  const saidRef = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (said) saidRef.current?.focus({ preventScroll: true });
  }, [said]);
  const changes = view?.changes ?? [];
  if (!changes.length && !said) return null;
  const more = all ? 0 : changes.length - SHOWN;
  return (
    <div className="unasked-changes">
      {(more > 0 ? changes.slice(0, SHOWN) : changes).map((change) => {
        const does = change.now ? 'Put it back' : 'Keep it too';
        return (
          <p key={change.change_id}>
            {change.now ? (
              <span>
                Changed: <q>{change.said}</q>, now <q>{change.now}</q>
              </span>
            ) : (
              <span>
                Left out: <q>{change.said}</q>
              </span>
            )}{' '}
            <button
              type="button"
              className="knowledge-caption-action"
              aria-label={`${does}: ${change.said}`}
              disabled={busy}
              onClick={() => void press('put_back', change.change_id)}
            >
              {does}
            </button>
          </p>
        );
      })}
      {more > 0 && (
        <button
          type="button"
          className="knowledge-caption-action"
          onClick={() => setAll(true)}
        >
          Show {more} more
        </button>
      )}
      {said && (
        <p ref={saidRef} tabIndex={-1} className="unasked-changes-said">
          {said.text}{' '}
          {said.undo && (
            <button
              type="button"
              className="knowledge-caption-action"
              disabled={busy}
              onClick={() => void press('undo', said.undo!)}
            >
              Undo
            </button>
          )}
        </p>
      )}
    </div>
  );
}

/** The lines on the memory itself, in Knowledge. */
export default function UnaskedChanges({
  id,
  revision,
  service,
  onChanged,
}: {
  id: string;
  /** The detail's revision, once read: a changed memory is looked at again. */
  revision: string | undefined;
  service: UnaskedChangesService;
  onChanged: (id: string) => void | Promise<void>;
}) {
  const changes = useUnaskedChanges(id, revision, service, onChanged);
  if (!changes.view?.changes.length && !changes.said) return null;
  return (
    <section aria-label="Changed in a chat">
      <UnaskedLines {...changes} />
    </section>
  );
}
