/**
 * The chat the first run opens after the model check (U3, P2-2) suggests one first
 * message. The first run marks it for this window; sending it, or any message,
 * ends that.
 */
const KEY = 'row-bot:first-chat:v1';

export function markFirstChat(): void {
  try {
    sessionStorage.setItem(KEY, '1');
  } catch {
    /* Without storage the chat shows its usual suggestions. */
  }
}

export function firstChatPending(): boolean {
  try {
    return sessionStorage.getItem(KEY) === '1';
  } catch {
    return false;
  }
}

export function clearFirstChat(): void {
  try {
    sessionStorage.removeItem(KEY);
  } catch {
    /* Nothing to clear. */
  }
}

/** The first run's last question, "Bring your … data along?", is on screen: a reload finds it again. */
const IMPORT_KEY = 'row-bot:first-run-import:v1';
type ImportSources = { id: string; label: string }[];

export function keepImportWaiting(sources: ImportSources | null): void {
  try {
    if (sources) sessionStorage.setItem(IMPORT_KEY, JSON.stringify(sources));
    else sessionStorage.removeItem(IMPORT_KEY);
  } catch {
    /* Without storage a reload goes on without the question. */
  }
}

export function importWaiting(): ImportSources | null {
  try {
    const sources = JSON.parse(
      sessionStorage.getItem(IMPORT_KEY) ?? 'null',
    ) as ImportSources | null;
    return Array.isArray(sources) && typeof sources[0]?.label === 'string'
      ? sources
      : null;
  } catch {
    return null;
  }
}

/** The chat whose "Set up a model" opened Setup: picking one goes back there (U173). */
const FROM_KEY = 'row-bot:setup-from:v1';

export function openedSetupFrom(conversation: string | null): void {
  try {
    if (conversation) sessionStorage.setItem(FROM_KEY, conversation);
    else sessionStorage.removeItem(FROM_KEY);
  } catch {
    /* Without storage only a chat with unsent words is gone back to. */
  }
}

export function setupOpenedFrom(): string | null {
  try {
    return sessionStorage.getItem(FROM_KEY);
  } catch {
    return null;
  }
}
