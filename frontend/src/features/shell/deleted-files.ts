import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';
import type {
  ChatFileDeletePlan,
  DeletedChatFile,
  OutputView,
} from '../../api/types';
import { useRuntime } from '../../runtime';
import { useOverlay } from '../../ui/overlays';
import { formatBytes } from './format-bytes';

/*
 * Deleting one of a chat's files (5.6): what one tile shows goes, every
 * version and every part of a long recording, and can be undone for ten
 * minutes. The server holds the files and its time; this only asks, says what
 * happened and tells what shows files to read again.
 */

// The files deleted here (what plays or shows one says so at once), and a
// count that moves with every delete and Undo, for the lists to read again.
let gone: ReadonlySet<string> = new Set();
let changes = 0;
const listeners = new Set<() => void>();
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
function changed(refs: readonly string[], deleted: boolean) {
  const next = new Set(gone);
  for (const ref of refs) {
    if (deleted) next.add(ref);
    else next.delete(ref);
  }
  gone = next;
  changes += 1;
  listeners.forEach((listener) => listener());
}
const readChanges = () => changes;

/** Moves each time a chat's file is deleted or brought back. */
export function useFileChanges() {
  return useSyncExternalStore(subscribe, readChanges, readChanges);
}
/** Whether this file was deleted here, and not brought back. */
export function useFileDeleted(reference: string) {
  const read = () => gone.has(reference);
  return useSyncExternalStore(subscribe, read, read);
}
/** Row-Bot deleted a file in a chat (its step's card came in live): what shows files reads again. */
export function filesChanged() {
  changed([], true);
}

/** Every file one tile stands for: its versions, and a long recording's later parts. */
export function filesOf(
  output: Pick<OutputView, 'ref' | 'versions' | 'later_parts'>,
) {
  return [
    ...new Set([
      output.ref,
      ...output.versions.map((version) => version.ref),
      ...(output.later_parts ?? []),
    ]),
  ];
}

/** "22 parts, 4.3 GB", "3 versions, 12.0 MB": how much one delete takes. */
export function amountWords(
  file: Pick<ChatFileDeletePlan, 'parts' | 'versions' | 'size_bytes'>,
) {
  return [
    file.parts > 1 ? `${file.parts} parts` : '',
    file.versions > 1 ? `${file.versions} versions` : '',
    formatBytes(file.size_bytes),
  ]
    .filter(Boolean)
    .join(', ');
}

/** "This frees 4.3 GB in 10 minutes." */
export function freesWords(file: DeletedChatFile) {
  const minutes = Math.max(1, Math.ceil(file.seconds_left / 60));
  return `This frees ${formatBytes(file.size_bytes)} in ${minutes} minute${minutes === 1 ? '' : 's'}.`;
}

type Undo = Pick<ClientController, 'undoChatFileDelete'>;
/** Bring a deleted file back: "" once it is, else why it couldn't be. */
export async function undoFileDelete(
  controller: Undo,
  file: Pick<DeletedChatFile, 'hold_id' | 'conversation_id'>,
  refs: readonly string[] = [],
) {
  try {
    const result = await controller.undoChatFileDelete(
      file.conversation_id,
      file.hold_id,
    );
    const why = result
      ? (result.why ?? '')
      : 'It couldn’t be brought back. Try again.';
    changed(why ? [] : refs, false);
    return why;
  } catch (cause) {
    return clientError(cause).message;
  }
}

/**
 * Delete… on a tile or a row: asks with what goes, deletes it, and offers
 * Undo in the notice. What is in use says why and offers nothing to press.
 */
export function useDeleteFile() {
  const { controller } = useRuntime();
  const { open, notify } = useOverlay();
  return useCallback(
    async (
      output: Pick<
        OutputView,
        'ref' | 'versions' | 'later_parts' | 'conversation_id'
      >,
      title: string,
      {
        returnFocusTo,
        onDeleted,
        onBack,
      }: {
        returnFocusTo?: HTMLElement | null;
        onDeleted?: () => void;
        onBack?: () => void;
      } = {},
    ) => {
      const chat = output.conversation_id;
      const refs = filesOf(output);
      async function remove() {
        try {
          const result = await controller.deleteChatFile(chat, output.ref);
          const file = result?.item;
          if (!file) {
            notify(
              result?.why || `“${title}” couldn’t be deleted. Try again.`,
              'warning',
            );
            return;
          }
          changed(refs, true);
          onDeleted?.();
          notify(`Deleted “${title}”. ${freesWords(file)}`, undefined, {
            label: 'Undo',
            title: `Undo: bring back “${title}”`,
            onAction: () =>
              void undoFileDelete(controller, file, refs).then((why) => {
                if (why) notify(why, 'warning');
                else onBack?.();
              }),
          });
        } catch (cause) {
          notify(clientError(cause).message, 'danger');
        }
      }
      try {
        const plan = await controller.planChatFileDelete(chat, output.ref);
        if (!plan) return;
        if (plan.why)
          open({
            title: `“${title}” can’t be deleted now`,
            description: plan.why,
            returnFocusTo,
          });
        else
          open({
            kind: 'alert',
            title: `Delete “${title}”?`,
            description: `${amountWords(plan)}. You can undo this for 10 minutes.`,
            confirmLabel: 'Delete',
            onConfirm: () => void remove(),
            returnFocusTo,
          });
      } catch (cause) {
        notify(clientError(cause).message, 'danger');
      }
    },
    [controller, notify, open],
  );
}

/** A held file as the clock moves: its seconds left, or null once its ten minutes are over. */
export function useHeldFile(file: DeletedChatFile | null) {
  const [read, setRead] = useState({ file, at: performance.now(), now: 0 });
  useEffect(() => {
    const at = performance.now();
    setRead({ file, at, now: at });
    if (!file) return;
    const timer = window.setInterval(() => {
      const now = performance.now();
      setRead({ file, at, now });
      if (now - at >= file.seconds_left * 1000) window.clearInterval(timer);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [file]);
  if (!file) return null;
  const passed =
    read.file === file ? Math.max(0, (read.now - read.at) / 1000) : 0;
  const left = file.seconds_left - passed;
  return left > 0 ? { ...file, seconds_left: Math.ceil(left) } : null;
}
