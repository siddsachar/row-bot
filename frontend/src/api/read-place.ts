import {
  placeRead,
  readPlacesChanged,
} from '../../../contracts/client-platform/v1/typescript/client';

/** The chat on show, `null` behind Home, Chats or another page; not said yet: undefined. */
let shown: string | null | undefined;
const watchers = new Set<() => void>();

/** A chat on show this long is being read, not only passed through: what its closed menu says is asked then. */
export const CHAT_SETTLED_MS = 1500;

/** Which chat this window shows now, if any. A panel over a chat still shows that chat. */
export function showChat(conversation: string | null | undefined): void {
  if (shown === conversation) return;
  shown = conversation;
  readPlacesChanged();
  watchers.forEach((notify) => notify());
}

/** Whether this chat is on show; a component outside the app always is. */
export function chatShown(conversation: string | null | undefined): boolean {
  return shown === undefined || shown === conversation;
}
/** Whether another page is on show in place of any chat. */
export const noChatShown = (): boolean => shown === null;
/** Hear that another chat, or none, is on show; returns the unsubscribe. */
export function watchChatShown(notify: () => void): () => void {
  watchers.add(notify);
  return () => watchers.delete(notify);
}

/**
 * A read only the chat's own screen shows, beside its messages. Behind another
 * page it steps out of the line, so it never holds up the page the person went
 * to, and goes when its chat shows again. Another screen that reads the same
 * thing doesn't use this: its read keeps its turn.
 */
export function besideChat(
  conversation: string | undefined,
  signal: AbortSignal = new AbortController().signal,
): AbortSignal {
  placeRead(signal, () => (chatShown(conversation) ? 'turn' : 'later'));
  return signal;
}

/**
 * A read that a chat's screen and other screens show too, each only while it
 * is on show (Buddy, which Home and Settings also draw): `wanted` says whether
 * one of those shows it now. When that changes, tell `readWantedChanged`.
 */
export function besideChatOr(
  conversation: string,
  wanted: () => boolean,
  signal: AbortSignal,
): AbortSignal {
  placeRead(signal, () =>
    chatShown(conversation) || wanted() ? 'turn' : 'later',
  );
  return signal;
}
export { readPlacesChanged as readWantedChanged };

/** The screen on show can't draw without this read: it goes before the waiting ones. */
export function readFirst(signal: AbortSignal): AbortSignal {
  placeRead(signal, () => 'first');
  return signal;
}
