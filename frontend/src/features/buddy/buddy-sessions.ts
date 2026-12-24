import type { ClientController } from '../../api/controller';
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
  const identity = () => {
    const h = controller.getSnapshot().handshake;
    return h
      ? JSON.stringify([h.instance_id, h.server_epoch, h.client_session_id])
      : '';
  };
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
  const stopFollowing = controller.subscribe(() => {
    follow();
    const current = controller.getSnapshot();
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
        settled[1].purge();
        entries.delete(settled[0]);
      }
      const session = createBuddyPanelSession(
        {
          snapshot: (signal) => controller.buddy(conversation, signal),
          packs: (cursor) => controller.buddyPacks(conversation, cursor),
          pack: (id) => controller.buddyPack(conversation, id),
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
    dispose() {
      disposed = true;
      stopFollowing();
      entries.forEach((session) => session.purge());
      entries.clear();
    },
  };
}
