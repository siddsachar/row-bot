import type { AttachmentView } from './types';

// Text the person wrote and nobody has yet, kept in this browser only: a chat's
// draft until Row-Bot has saved it, a sent message until Row-Bot has it, and
// what waits in Home's box. It survives a reload and Android closing the app.
// An incognito chat's is kept nowhere else, and only for this window: it
// survives a reload and goes with the window. Signing this device out removes
// it all.

/** The connect page removes these too, for a device signed out from elsewhere (`access/setup_page.py`). */
const PREFIX = 'row-bot:unsent:v1:';
/** Left for the connect page by a device that signed itself out. */
const SIGNED_OUT = 'row-bot:signed-out:v1';
const HOME = 'home';
/** Plenty for one person's unsent text; past it the oldest goes. */
const MOST = 32;

export type DraftText = { text: string; attachments: AttachmentView[] };
export type Handover = DraftText & { claim: string; revision: string };
export type KeptDraft = DraftText & {
  /** The saved draft it was written over, so it can be saved without a conflict. */
  revision: string | null;
  /** A message on its way, by its command: the text comes back only if that never arrived. */
  /** `back`: its text is in the composer again, as Row-Bot didn't know it yet. */
  sending: (DraftText & { commandId: string; back?: boolean }) | null;
  /** Text Row-Bot gave this window and still has too, by the claim that asked for it. */
  handover?: Handover | null;
  at: number;
};

const keyOf = (instance: string, id: string) =>
  `${PREFIX}${encodeURIComponent(instance)}:${encodeURIComponent(id)}`;
const isDraft = (value: unknown): value is DraftText =>
  Boolean(value) &&
  typeof (value as DraftText).text === 'string' &&
  Array.isArray((value as DraftText).attachments);

/** Where unsent text waits: with the browser, or with this window alone (an incognito chat's). */
export type DraftPlace = 'browser' | 'window';
const PLACES = ['browser', 'window'] as const;
/** The browser's own storage; blocked or full, the text is only as safe as the page. */
function stored<T>(
  place: DraftPlace,
  work: (storage: Storage) => T,
  otherwise: T,
): T {
  try {
    return work(
      place === 'browser' ? window.localStorage : window.sessionStorage,
    );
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
    if (value.handover && !isDraft(value.handover)) return null;
    return value;
  } catch {
    return null;
  }
}

export const deviceDrafts = {
  read(instance: string, id: string): KeptDraft | null {
    for (const place of PLACES) {
      const kept = stored(
        place,
        (storage) => parse(storage.getItem(keyOf(instance, id))),
        null,
      );
      if (kept) return kept;
    }
    return null;
  },
  /** In one place only; nothing written and nothing on its way leaves nothing behind. */
  keep(
    instance: string,
    id: string,
    draft: Omit<KeptDraft, 'at'>,
    place: DraftPlace = 'browser',
  ): void {
    if (
      !draft.text &&
      !draft.attachments.length &&
      !draft.sending &&
      !draft.handover
    )
      return this.forget(instance, id);
    stored(
      place === 'browser' ? 'window' : 'browser',
      (storage) => storage.removeItem(keyOf(instance, id)),
      undefined,
    );
    stored(
      place,
      (storage) => {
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
      },
      undefined,
    );
  },
  forget(instance: string, id: string): void {
    for (const place of PLACES)
      stored(
        place,
        (storage) => storage.removeItem(keyOf(instance, id)),
        undefined,
      );
  },
  /** Every chat's kept draft on this Row-Bot, and where it waits; never Home's. */
  chats(instance: string): [string, KeptDraft, DraftPlace][] {
    const prefix = keyOf(instance, '');
    return PLACES.flatMap((place) =>
      stored(
        place,
        (storage) =>
          keys(storage, prefix).flatMap(
            (key): [string, KeptDraft, DraftPlace][] => {
              const id = decodeURIComponent(key.slice(prefix.length));
              const kept = id === HOME ? null : parse(storage.getItem(key));
              return kept ? [[id, kept, place]] : [];
            },
          ),
        [],
      ),
    );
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
  /**
   * This device is signed out: nothing the person wrote stays on it. The page
   * for connecting again reads the note and says so.
   */
  clear(): void {
    const cleared = PLACES.map((place) =>
      stored(
        place,
        (storage) => {
          const kept = keys(storage);
          kept.forEach((key) => storage.removeItem(key));
          return kept.length;
        },
        0,
      ),
    ).some(Boolean);
    stored(
      'window',
      (storage) =>
        storage.setItem(SIGNED_OUT, cleared ? 'cleared' : 'signed-out'),
      undefined,
    );
  },
};
export type DeviceDrafts = typeof deviceDrafts;
