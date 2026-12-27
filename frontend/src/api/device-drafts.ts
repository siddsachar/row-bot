import type { AttachmentView } from './types';

// Text the person wrote and nobody has yet, kept in this browser only: a chat's
// draft until Row-Bot has saved it, a sent message until Row-Bot has it, and
// what waits in Home's box. It survives a reload and Android closing the app.
// Never an incognito chat's; signing this device out removes it all.

/** The connect page removes these too, for a device signed out from elsewhere (`access/setup_page.py`). */
const PREFIX = 'row-bot:unsent:v1:';
const HOME = 'home';
/** Plenty for one person's unsent text; past it the oldest goes. */
const MOST = 32;

export type DraftText = { text: string; attachments: AttachmentView[] };
export type KeptDraft = DraftText & {
  /** The saved draft it was written over, so it can be saved without a conflict. */
  revision: string | null;
  /** A message on its way, by its command: the text comes back only if that never arrived. */
  /** `back`: its text is in the composer again, as Row-Bot didn't know it yet. */
  sending: (DraftText & { commandId: string; back?: boolean }) | null;
  at: number;
};

const keyOf = (instance: string, id: string) =>
  `${PREFIX}${encodeURIComponent(instance)}:${encodeURIComponent(id)}`;
const isDraft = (value: unknown): value is DraftText =>
  Boolean(value) &&
  typeof (value as DraftText).text === 'string' &&
  Array.isArray((value as DraftText).attachments);

/** This browser's own storage; blocked or full, the text is only as safe as the page. */
function stored<T>(work: (storage: Storage) => T, otherwise: T): T {
  try {
    return work(window.localStorage);
  } catch {
    return otherwise;
  }
}
function keys(storage: Storage, prefix = PREFIX): string[] {
  return Array.from(
    { length: storage.length },
    (_, index) => storage.key(index) ?? '',
  ).filter((key) => key.startsWith(prefix));
}
function parse(raw: string | null): KeptDraft | null {
  try {
    const value = JSON.parse(raw ?? 'null') as KeptDraft | null;
    if (!isDraft(value) || !(value.sending === null || isDraft(value.sending)))
      return null;
    return value;
  } catch {
    return null;
  }
}

export const deviceDrafts = {
  read(instance: string, id: string): KeptDraft | null {
    return stored(
      (storage) => parse(storage.getItem(keyOf(instance, id))),
      null,
    );
  },
  /** Nothing written and nothing on its way leaves nothing behind. */
  keep(instance: string, id: string, draft: Omit<KeptDraft, 'at'>): void {
    if (!draft.text && !draft.attachments.length && !draft.sending)
      return this.forget(instance, id);
    stored((storage) => {
      storage.setItem(
        keyOf(instance, id),
        JSON.stringify({ ...draft, at: Date.now() }),
      );
      const kept = keys(storage);
      if (kept.length <= MOST) return;
      const age = (key: string) => parse(storage.getItem(key))?.at ?? 0;
      kept
        .sort((a, b) => age(a) - age(b))
        .slice(0, kept.length - MOST)
        .forEach((key) => storage.removeItem(key));
    }, undefined);
  },
  forget(instance: string, id: string): void {
    stored((storage) => storage.removeItem(keyOf(instance, id)), undefined);
  },
  /** Every chat's kept draft on this Row-Bot; never Home's. */
  chats(instance: string): [string, KeptDraft][] {
    return stored((storage) => {
      const prefix = keyOf(instance, '');
      return keys(storage, prefix).flatMap((key): [string, KeptDraft][] => {
        const id = decodeURIComponent(key.slice(prefix.length));
        const kept = id === HOME ? null : parse(storage.getItem(key));
        return kept ? [[id, kept]] : [];
      });
    }, []);
  },
  readHome(instance: string): string {
    return this.read(instance, HOME)?.text ?? '';
  },
  keepHome(instance: string, text: string): void {
    this.keep(instance, HOME, {
      text,
      attachments: [],
      revision: null,
      sending: null,
    });
  },
  /** This device is signed out: nothing the person wrote stays on it. */
  clear(): void {
    stored(
      (storage) => keys(storage).forEach((key) => storage.removeItem(key)),
      undefined,
    );
  },
};
export type DeviceDrafts = typeof deviceDrafts;
