import { useEffect, useMemo, useSyncExternalStore } from 'react';
import type { ClientController } from '../../api/controller';
import type { LinkedChatName } from '../../api/types';
import { useOptionalRuntime } from '../../runtime';

/**
 * A link to a chat in a message, `[name](/conversations/<id>)`, as Row-Bot's
 * tools give it (src/row_bot/chat_links.py). Anyone could have written the
 * words around it, so the app shows the chat's own name, asked of Row-Bot for
 * the chat it is read in, and only ever opens that chat.
 */
const CHAT_ID = /^[A-Za-z0-9][A-Za-z0-9:_-]{0,127}$/;
const LINK = /\[([^\]\n]{1,300})\]\((?:\/app-v2)?\/conversations\/([^\s)]*)\)/g;
/** A link to a Home tab, such as a cited document's page; a model leaves the first slash out at times. */
const HOME_LINK = /\[([^\]\n]{1,300})\]\((?:\/app-v2)?\/?\?tab=[^\s)]*\)/g;
/** An address under the chats' own. */
const CHATS = /^(\/app-v2)?\/conversations(?![\w-])/;
/** The most ids one read asks for (MAX_LOOKUPS on the server). */
const PER_READ = 20;
const HERE = 'https://row-bot.invalid';

/**
 * The chat a link's address names. Undefined for any other address; null for
 * one under the chats' own that isn't exactly one chat, such as one with a
 * query or a further path, which is only its words.
 */
export function chatLinkId(target: string): string | null | undefined {
  let url: URL;
  try {
    url = new URL(target, HERE);
  } catch {
    return undefined;
  }
  // As written and as a browser would read it: "/conversations/../settings"
  // is neither a chat nor a way to another page.
  if (
    url.origin !== HERE ||
    ![target, url.pathname].some((path) => CHATS.test(path))
  )
    return undefined;
  const id = /^(?:\/app-v2)?\/conversations\/([^/?#]+)$/.exec(target)?.[1];
  return id && CHAT_ID.test(id) ? id : null;
}

type Known = Pick<LinkedChatName, 'state' | 'name'>;
type Entry = { known?: Known; listed: string };

/** The linked chats' names one client has asked for, by the chat they are read in. */
class LinkedChats {
  private entries = new Map<string, Map<string, Entry>>();
  private waiting = new Map<string, Set<string>>();
  private listeners = new Set<() => void>();
  private stop: (() => void) | null = null;
  private list: unknown;

  constructor(private controller: ClientController) {}

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    if (!this.stop) {
      this.list = this.controller.getSnapshot().conversations;
      this.stop = this.controller.subscribe(this.listChanged);
    }
    return () => {
      this.listeners.delete(listener);
      if (this.listeners.size) return;
      this.stop?.();
      this.stop = null;
    };
  };

  known(viewer: string, id: string) {
    return this.entries.get(viewer)?.get(id)?.known;
  }

  /** Ask for a chat's name; every ask of one moment goes in one read. */
  ask(viewer: string, id: string) {
    let entries = this.entries.get(viewer);
    if (!entries) this.entries.set(viewer, (entries = new Map()));
    entries.set(id, { known: entries.get(id)?.known, listed: this.listed(id) });
    if (!this.waiting.size) queueMicrotask(() => this.read());
    const waiting = this.waiting.get(viewer) ?? new Set();
    this.waiting.set(viewer, waiting.add(id));
  }

  /** What the sidebar's list says of a chat, to tell when to ask again. */
  private listed(id: string) {
    const row = this.controller
      .getSnapshot()
      .conversations.find((item) => item.id === id);
    return row ? `${Boolean(row.incognito)}:${row.title}` : '';
  }

  // A chat renamed, deleted, brought back or made incognito moves the list.
  private listChanged = () => {
    const list = this.controller.getSnapshot().conversations;
    if (list === this.list) return;
    this.list = list;
    for (const [viewer, entries] of this.entries)
      for (const [id, entry] of entries)
        if (entry.listed !== this.listed(id)) this.ask(viewer, id);
  };

  private read() {
    const waiting = [...this.waiting];
    this.waiting.clear();
    for (const [viewer, wanted] of waiting) {
      const ids = [...wanted];
      for (let start = 0; start < ids.length; start += PER_READ)
        this.controller
          .linkedChats(viewer, ids.slice(start, start + PER_READ))
          .then(
            (page) => {
              for (const { id, state, name } of page?.items ?? []) {
                const entry = this.entries.get(viewer)?.get(id);
                if (entry) entry.known = { state, name };
              }
              this.listeners.forEach((listener) => listener());
            },
            // Unread, a link stays its words; it is asked for when shown again.
            () => undefined,
          );
    }
  }
}

const STORES = new WeakMap<ClientController, LinkedChats>();

function linkedChats(controller: ClientController) {
  let store = STORES.get(controller);
  if (!store) STORES.set(controller, (store = new LinkedChats(controller)));
  return store;
}

const nothing = () => () => undefined;

/** What the open chat may know of a chat linked in it; undefined until read, and outside the app. */
export function useLinkedChat(id: string): Known | undefined {
  const controller = useOptionalRuntime()?.controller;
  const viewer = useSyncExternalStore(
    controller?.subscribe ?? nothing,
    () => controller?.getSnapshot?.().selectedConversationId ?? null,
  );
  const store = useMemo(
    () => (controller?.subscribe ? linkedChats(controller) : null),
    [controller],
  );
  // A chat's link to itself would open nothing: it is only its words.
  const asks = store && viewer && viewer !== id ? viewer : null;
  useEffect(() => {
    if (asks) store?.ask(asks, id);
  }, [store, asks, id]);
  return useSyncExternalStore(store?.subscribe ?? nothing, () =>
    asks ? store?.known(asks, id) : undefined,
  );
}

/** Text to copy, each chat link as the chat's name and each link to a Home tab or a cited document as its words:
 * nothing outside Row-Bot opens one. */
export function chatLinksAsWords(
  text: string,
  controller: ClientController,
  viewer: string | null,
) {
  return text
    .replace(LINK, (_link, words: string, id: string) => {
      const known = viewer && STORES.get(controller)?.known(viewer, id);
      return (known && known.state === 'present' && known.name) || words;
    })
    .replace(HOME_LINK, (_link, words: string) => words);
}
