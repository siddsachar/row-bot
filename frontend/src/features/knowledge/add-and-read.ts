import { useEffect, useRef } from 'react';
import {
  SETTINGS_PROCESSING_SCOPE,
  type DocumentProcessingOwner,
} from './DocumentProcessingPanel';
import type { createDocumentQueueSession } from './DocumentQueuePanel';
import { batchTitle } from './document-words';

/** An upload the queue lists, as its review needs it. */
export type ReadableBatch = Parameters<typeof batchTitle>[0] & {
  revision: string;
};

/** Open an upload's processing review; one that is being started keeps its place (it throws). */
export function selectBatch(
  processing: DocumentProcessingOwner,
  batch: ReadableBatch,
) {
  processing.select(
    SETTINGS_PROCESSING_SCOPE,
    batch.id,
    batch.revision,
    batchTitle(batch),
  );
}

/**
 * "Add and read" (C1): the press is the person's go-ahead, so once the check
 * of the upload it named says everything stays on this computer, reading
 * starts without a second press. A cloud model, or any other upload, still
 * waits for Start reading. Set `.current` to the upload's id to arm it once.
 */
export function useStartWhenLocal(
  processing: DocumentProcessingOwner | undefined,
) {
  const armed = useRef('');
  useEffect(() => {
    if (!processing) return;
    const check = () => {
      const snapshot = processing.getSnapshot();
      const review = snapshot.review;
      if (
        !armed.current ||
        !review ||
        review.batch_id !== armed.current ||
        snapshot.busy ||
        snapshot.original
      )
        return;
      armed.current = '';
      if (
        !review.memory_off && // It won't be read, so the person is told first.
        review.chat.execution_location === 'local' &&
        review.embedding.execution_location === 'local'
      )
        void processing.confirm().catch(() => undefined);
    };
    return processing.subscribe(check);
  }, [processing]);
  return armed;
}

/**
 * "Add and read" (F26), in Knowledge and on a project's page: once the queue
 * lists the new upload, `open` its processing review and check it. It goes on
 * when the dialog it was pressed in closes. `mayRead` is what the button said.
 */
export function useAddAndRead(
  queue: { session: QueueSession } | undefined,
  processing: DocumentProcessingOwner | undefined,
  open: (batch: ReadableBatch) => void,
) {
  const startWhenLocal = useStartWhenLocal(processing);
  return (batchId: string, mayRead: boolean) => {
    if (!queue) return;
    // The queue is already being read again for the upload, so wait for that
    // read rather than starting a second one.
    const listed = () =>
      queue.session
        .getSnapshot()
        .batches?.items.find((item) => item.id === batchId);
    let done = false;
    let again: number | undefined;
    let limit = 0;
    let stop = () => {};
    const finish = () => {
      done = true;
      window.clearTimeout(again);
      window.clearTimeout(limit);
      stop();
    };
    const settled = () => {
      if (done) return true;
      const batch = listed();
      if (!batch) return false;
      // A batch still staging gets a new revision when it settles, so its
      // review would be refused as "the documents list changed" (B421). The
      // queue doesn't poll a staging batch, so read it again until it settles.
      if (batch.status === 'staging') {
        again ??= window.setTimeout(() => {
          again = undefined;
          if (!done) void queue.session.load().catch(() => undefined);
        }, 1_000);
        return false;
      }
      finish();
      if (mayRead) startWhenLocal.current = batch.id;
      open(batch);
      return true;
    };
    if (settled()) return;
    stop = queue.session.subscribe(() => void settled());
    void queue.session.load().catch(() => undefined);
    limit = window.setTimeout(finish, 30_000);
  };
}

type QueueSession = ReturnType<typeof createDocumentQueueSession>['session'];
