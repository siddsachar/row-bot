import { useEffect, useSyncExternalStore } from 'react';
import { deviceDrafts } from '../../api/device-drafts';
import type { ConversationView } from '../../api/types';

// What is written in Home's box. It stays there, also over a reload, until a chat has it: this browser
// alone keeps it. A New chat that opens while Home shows (a slow one, over a remote link) takes it into
// the new chat's composer, so nothing typed is lost (M12).
const home = { instance: '', text: '', showing: false };
const homeListeners = new Set<() => void>();

export function setHomeDraft(text: string): void {
  home.text = text;
  if (home.instance) deviceDrafts.keepHome(home.instance, text);
  homeListeners.forEach((listener) => listener());
}

/** Home's text, once, if its box is on screen: the chat that opens now has it. */
export function takeHomeDraft(): string {
  if (!home.showing) return '';
  const text = home.text;
  setHomeDraft('');
  return text;
}

/** What is written in Home's box now. */
export const homeDraft = (): string => home.text;

/** A chat has this message from Home's box; anything written after it stays. */
export function leaveHome(message: string): void {
  if (home.text.trimStart().startsWith(message))
    setHomeDraft(home.text.trimStart().slice(message.length).trimStart());
}

/** Which Row-Bot this is: Home's box has what this browser kept for it. */
export function openHomeDraft(instance: string): void {
  if (!instance || home.instance === instance) return;
  const typed = home.instance ? '' : home.text;
  home.instance = instance;
  setHomeDraft(typed || deviceDrafts.readHome(instance));
}

/** The text in Home's box, while it shows. */
export function useHomeDraft(): string {
  useEffect(() => {
    home.showing = true;
    return () => {
      home.showing = false;
    };
  }, []);
  return useSyncExternalStore((listener) => {
    homeListeners.add(listener);
    return () => homeListeners.delete(listener);
  }, homeDraft);
}

/** How voice starts in a chat opened from Home's mic or Talk (D3). */
export type HomeVoice = 'dictate' | 'talk';

// Home's mic or Talk opened this chat: its composer starts that voice once, when it can.
let voiceOnOpen: { conversationId: string; voice: HomeVoice } | null = null;

export function startVoiceOnOpen(conversationId: string, voice: HomeVoice) {
  voiceOnOpen = { conversationId, voice };
}

/** Whether this chat should start this voice now; true once. */
export function takeVoiceOnOpen(
  conversationId: string,
  voice: HomeVoice,
): boolean {
  if (
    voiceOnOpen?.conversationId !== conversationId ||
    voiceOnOpen.voice !== voice
  )
    return false;
  voiceOnOpen = null;
  return true;
}

/** The name the server gives a new chat; its first message renames it (B230). */
const NEW_CHAT_TITLE = 'New conversation';

/**
 * A chat that was started and never used: it still has the new-chat name,
 * nothing runs or waits in it, and no folder, design or agent belongs to it.
 */
export function neverUsed(row: ConversationView): boolean {
  return (
    row.title === NEW_CHAT_TITLE &&
    !row.parent_conversation_id &&
    !row.activity_state &&
    !row.generation_state?.length &&
    !row.resource_bindings?.length &&
    (row.category ?? 'chat') === 'chat'
  );
}

type DraftOf = (id: string) => {
  text: string;
  attachments: readonly unknown[];
};

/** Never used, and nothing written in its box either: there is nothing to go back to. */
export function unusedAndEmpty(row: ConversationView, draftOf: DraftOf) {
  if (!neverUsed(row) || row.unsent) return false;
  const draft = draftOf(row.id);
  return !draft.text.trim() && !draft.attachments.length;
}

/**
 * The most recent never-used chat without a draft, which New chat opens
 * instead of making another empty one.
 */
export function unusedChat(
  rows: readonly ConversationView[],
  draftOf: DraftOf,
): string | null {
  const candidates = rows.filter((row) => unusedAndEmpty(row, draftOf));
  candidates.sort((a, b) =>
    (b.updated_at ?? '').localeCompare(a.updated_at ?? ''),
  );
  return candidates[0]?.id ?? null;
}
