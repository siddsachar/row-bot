import { useSyncExternalStore } from 'react';
import type { ClientController } from '../../api/controller';
import type { ConversationView } from '../../api/types';
import type { NoticeAction, NoticeTone } from '../../ui/overlays';
import { clientError } from '../../api/errors';
import {
  deleteOneConversation,
  restoreConversation,
} from './ConversationLibrary';

/** What deleting one conversation does, said before it happens. */
export const DELETE_WORDS =
  'This deletes its messages and attachments, and stops anything still running in it. Designs and code folders it used stay.';

/** Most work stops at once; only a longer stop is said. The server waits for it, up to ten seconds. */
const SAY_STOPPING_MS = 1_000;

type Notify = (
  message: string,
  tone?: NoticeTone,
  action?: NoticeAction,
) => void;

// Conversations confirmed for deletion while their Undo notice shows. The
// sidebar leaves them out, so a list refresh cannot bring one back early.
let waiting: ReadonlySet<string> = new Set();
const listeners = new Set<() => void>();
function setWaiting(next: ReadonlySet<string>) {
  waiting = next;
  listeners.forEach((listener) => listener());
}
function release(id: string) {
  const next = new Set(waiting);
  next.delete(id);
  setWaiting(next);
}
function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
const read = () => waiting;

/** Conversations deleted with Undo still on offer; lists leave them out. */
export function useDeletingConversations(): ReadonlySet<string> {
  return useSyncExternalStore(subscribe, read, read);
}

/**
 * Delete one conversation after the person confirmed it, with Undo. It
 * leaves the lists at once (the caller first leaves it if it is open) and the
 * delete is sent at once: the server hides it and removes it for good once its
 * Undo window ends, so a page that closes first can't bring it back (B343).
 * "Deleted '…'." then offers Undo, which asks the server to restore it.
 */
export function deleteWithUndo(
  controller: Pick<
    ClientController,
    | 'getSnapshot'
    | 'command'
    | 'receipt'
    | 'forgetConversation'
    | 'loadMoreConversations'
  >,
  notify: Notify,
  conversation: Pick<ConversationView, 'id' | 'revision' | 'title'>,
): void {
  const { id } = conversation;
  if (waiting.has(id)) return;
  const title = conversation.title || 'this conversation';
  setWaiting(new Set(waiting).add(id));
  controller.forgetConversation(id);
  const settle = () => {
    release(id);
    void controller.loadMoreConversations(true);
  };
  const stopping = setTimeout(
    () => notify(`Stopping the work in '${title}' before deleting it…`),
    SAY_STOPPING_MS,
  );
  // The id and revision confirmed: a conversation changed since is refused by
  // the server, never something else deleted.
  void deleteOneConversation(controller, conversation)
    .finally(() => clearTimeout(stopping))
    .then((outcome) => {
      if (outcome.status !== 'deleted') {
        notify(
          outcome.status === 'failed'
            ? `'${title}' wasn't deleted. ${outcome.message}`
            : outcome.message,
        );
        settle();
        return;
      }
      notify(`Deleted '${title}'.`, undefined, {
        label: 'Undo',
        onAction: () => {
          void restoreConversation(controller, conversation)
            .catch((cause) => notify(clientError(cause).message))
            .finally(settle);
        },
        onEnd: settle,
      });
    })
    .catch(() => {
      notify(`Couldn't delete '${title}'. Try again.`);
      settle();
    });
}
