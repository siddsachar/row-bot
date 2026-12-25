import { useEffect, useRef, useState } from 'react';
import { Trash2 } from 'lucide-react';
import type { DeletedChatFile } from '../../api/types';
import { useOptionalRuntime, useRuntime } from '../../runtime';
import { Button } from '../../ui/primitives';
import {
  filesChanged,
  freesWords,
  undoFileDelete,
  useFileChanges,
  useHeldFile,
} from './deleted-files';

/** A file deleted from this chat, in its Files while it can still be brought back: what it was, and Undo. */
export function DeletedFileRow({ file }: { file: DeletedChatFile }) {
  const { controller } = useRuntime();
  const held = useHeldFile(file);
  const [busy, setBusy] = useState(false);
  const [why, setWhy] = useState('');
  if (!held) return null;
  async function undo() {
    setBusy(true);
    setWhy(await undoFileDelete(controller, file));
    setBusy(false);
  }
  return (
    <li className="context-output-deleted">
      <Trash2 size={16} aria-hidden />
      <span className="context-output-deleted-text">
        <span className="context-output-deleted-title">
          Deleted “{held.title}”
        </span>
        <span>{why || freesWords(held)}</span>
      </span>
      <Button
        variant="ghost"
        aria-label={`Undo: bring back “${held.title}”`}
        disabled={busy}
        onClick={() => void undo()}
      >
        Undo
      </Button>
    </li>
  );
}

/**
 * The step in which Row-Bot deleted a file: "Deleted “Recording 61”", what it
 * frees and Undo while it can be brought back, and only that it was deleted
 * once it can't.
 */
export function DeletedFileCard({
  holdId,
  title,
  live,
}: {
  holdId: string;
  title: string;
  live: boolean;
}) {
  const controller = useOptionalRuntime()?.controller;
  const changes = useFileChanges();
  const [file, setFile] = useState<DeletedChatFile | null>(null);
  const [back, setBack] = useState(false);
  const [busy, setBusy] = useState(false);
  const [why, setWhy] = useState('');
  const announced = useRef(false);
  const held = useHeldFile(file);
  useEffect(() => {
    if (!controller) return;
    const abort = new AbortController();
    controller.deletedFile(holdId, abort.signal).then(
      (result) => {
        if (abort.signal.aborted) return;
        const item = result?.item ?? null;
        setBack(Boolean(result?.back));
        setFile((last) =>
          last && item && last.hold_id === item.hold_id ? last : item,
        );
        // Deleted just now, by Row-Bot: the chat's Files read it.
        if (item && live && !announced.current) {
          announced.current = true;
          filesChanged();
        }
      },
      () => undefined,
    );
    return () => abort.abort();
  }, [controller, holdId, live, changes]);
  async function undo() {
    if (!controller || !file || busy) return;
    setBusy(true);
    const reason = await undoFileDelete(controller, file);
    setBusy(false);
    setWhy(reason);
    if (!reason) setBack(true);
  }
  const words = back ? `Brought back “${title}”` : `Deleted “${title}”`;
  return (
    <div
      className="transcript-card deleted-file"
      data-kind="deleted-file"
      data-state={back ? 'back' : held ? 'held' : 'gone'}
      role="group"
      aria-label={words}
    >
      <Trash2 className="transcript-card-icon" aria-hidden />
      <div className="transcript-card-text">
        <span>
          {back ? 'Brought back' : 'Deleted'} <strong>“{title}”</strong>
        </span>
        {held && !back && <small>{freesWords(held)}</small>}
      </div>
      {held && !back && (
        <div className="transcript-card-actions">
          <Button
            variant="ghost"
            aria-label={`Undo: bring back “${title}”`}
            disabled={busy}
            onClick={() => void undo()}
          >
            Undo
          </Button>
        </div>
      )}
      {why && (
        <p role="alert" className="transcript-card-error">
          {why}
        </p>
      )}
    </div>
  );
}
