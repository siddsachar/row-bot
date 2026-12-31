import { personBehind } from '../../api/behind-page';
import type { ClientController } from '../../api/controller';
import { besideChatOr, readWantedChanged } from '../../api/read-place';
import type { BuddyReceipt as WireReceipt } from '../../api/types';
import {
  createBuddyPanelSession,
  type BuddyPanelSession,
  type BuddyReceipt,
} from './BuddyPanel';

function receipt(value: WireReceipt): BuddyReceipt {
  return {
    command_id: value.command_id,
    status: value.status,
    ...(value.code ? { code: value.code } : {}),
    ...(value.buddy_revision ? { buddy_revision: value.buddy_revision } : {}),
    ...(value.hatch ? { hatch: value.hatch } : {}),
    ...(value.removal ? { removal: value.removal } : {}),
    ...(value.cancel_requested !== null && value.cancel_requested !== undefined
      ? { cancel_requested: value.cancel_requested }
      : {}),
  };
}

/** Bounded private conversation sessions inside the existing authenticated owner. */
export function createBuddySessions(controller: ClientController) {
  const entries = new Map<string, BuddyPanelSession>();
  // Reads of a session that ended; a waiting one is forgotten with it.
  const reads = new Map<string, AbortController>();
  const end = (conversation: string) => {
    entries.get(conversation)?.purge();
    entries.delete(conversation);
    reads.get(conversation)?.abort();
    reads.delete(conversation);
  };
  const identity = () => personBehind(controller.getSnapshot());
  const authentication = identity();
  let disposed = false;
  const guard = () => {
    if (disposed || !authentication || identity() !== authentication)
      throw new Error('authentication_required');
  };
  // New activity in the open chat (a tool, an approval), and its turn starting
  // or ending, is when Buddy's status moves, so its saved view is read soon (F19).
  const turn = () => {
    const generation = controller.getSnapshot().projection?.generation;
    return generation && `${generation.generation_id}:${generation.status}`;
  };
  // While it runs, Buddy's status is read at the fast pace throughout.
  const running = () => {
    const current = controller.getSnapshot();
    const status = current.projection?.generation?.status;
    return status === 'running' || status === 'stopping'
      ? (current.selectedConversationId ?? null)
      : null;
  };
  let activity = controller.getSnapshot().activity;
  let generation = turn();
  let holding: string | null = running();
  const follow = () => {
    const now = running();
    if (now === holding) return;
    if (holding) entries.get(holding)?.hold(false);
    holding = now;
    if (holding) entries.get(holding)?.hold(true);
  };
  let connected = controller.getSnapshot().status === 'ready';
  const stopFollowing = controller.subscribe(() => {
    follow();
    const current = controller.getSnapshot();
    const answers = current.status === 'ready';
    if (answers && !connected)
      for (const [id, session] of entries)
        if (session.isObserved() || id === current.selectedConversationId)
          session.again();
    connected = answers;
    const now = turn();
    if (current.activity === activity && now === generation) return;
    activity = current.activity;
    generation = now;
    if (current.selectedConversationId)
      entries.get(current.selectedConversationId)?.nudge();
  });
  return {
    get(conversation: string) {
      guard();
      const prior = entries.get(conversation);
      if (prior) return prior;
      if (entries.size >= 8) {
        const settled = [...entries].find(
          ([, session]) => !session.hasRetained(),
        );
        if (!settled) throw new Error('buddy_session_full');
        end(settled[0]);
      }
      // Someone passing through a chat leaves before its Buddy is known: the
      // rest is asked for only where that Buddy shows (its chat, Home, the
      // sidebar or Settings), never behind Chats or another chat.
      const abort = new AbortController();
      reads.set(conversation, abort);
      const signal = besideChatOr(
        conversation,
        () => session.isObserved(),
        abort.signal,
      );
      const session: BuddyPanelSession = createBuddyPanelSession(
        {
          snapshot: (own) => controller.buddy(conversation, own ?? signal),
          packs: (cursor) =>
            controller.buddyPacks(conversation, cursor, signal),
          pack: (id) => controller.buddyPack(conversation, id, signal),
          observed: readWantedChanged,
          review: (request) => controller.reviewBuddy(conversation, request),
          execute: async (command) =>
            receipt(await controller.executeBuddy(conversation, command)),
          receipt: async (command) =>
            receipt(await controller.buddyReceipt(conversation, command)),
        },
        guard,
      );
      entries.set(conversation, session);
      if (conversation === holding) session.hold(true);
      return session;
    },
    hasRetained: () =>
      !disposed &&
      [...entries.values()].some((session) => session.hasRetained()),
    signedOut() {
      entries.forEach((session) => session.signedOut());
    },
    dispose() {
      disposed = true;
      stopFollowing();
      [...entries.keys()].forEach(end);
    },
  };
}
