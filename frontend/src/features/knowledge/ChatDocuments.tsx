import {
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import { Link } from 'react-router-dom';
import { FileText, LibraryBig, X } from 'lucide-react';
import type {
  ConversationDocuments,
  DocumentSummaryPage,
} from '../../api/types';
import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';
import { useLive, useLiveUpdate } from '../../live';
import { useRuntime } from '../../runtime';
import { useOverlay } from '../../ui/overlays';
import { IconButton } from '../../ui/primitives';
import { KnowledgePicker, linkable } from '../projects/KnowledgePicker';
import type { MentionItem } from '../shell/MentionPalette';
import { besideChat } from '../../api/read-place';

type Source = Pick<
  ClientController,
  'conversationDocuments' | 'pointConversationAt'
>;

/** What each chat is pointed at, shared by its chips, its dialog and "@". */
type Lists = {
  lists: Map<string, ConversationDocuments>;
  watchers: Set<() => void>;
  /**
   * The chats known to be about no documents: not asked again until a chat is
   * pointed somewhere. Holds only while live updates arrive and are heard.
   */
  none: Set<string>;
  /** Moves on with every such change, so an answer from before it isn't kept. */
  change: number;
};
const shared = new WeakMap<object, Lists>();
function store(source: object) {
  let found = shared.get(source);
  if (!found) {
    found = {
      lists: new Map(),
      watchers: new Set(),
      none: new Set(),
      change: 0,
    };
    shared.set(source, found);
  }
  return found;
}
function keep(source: object, list: ConversationDocuments) {
  const { lists, watchers } = store(source);
  lists.set(list.conversation_id, list);
  watchers.forEach((notify) => notify());
}

/** Point a chat at exactly these documents, or at all of them. */
export async function pointChatAt(
  controller: Pick<Source, 'pointConversationAt'>,
  conversation: string,
  ids: string[],
  all = false,
) {
  const list = await controller.pointConversationAt(conversation, ids, all);
  keep(controller, list);
  return list;
}

/** The documents a chat is pointed at (5.6 H3): its search reads only those. */
export function useChatDocuments(conversation: string | null) {
  const { controller } = useRuntime();
  const live = useLive();
  const known = store(controller);
  const { lists, watchers } = known;
  const list = useSyncExternalStore(
    useCallback(
      (notify) => {
        watchers.add(notify);
        return () => {
          watchers.delete(notify);
          // Nobody hears the changes now.
          if (!watchers.size) known.none.clear();
        };
      },
      [known, watchers],
    ),
    () => (conversation ? lists.get(conversation) : undefined),
  );
  // One read at a time: behind another page it waits for its chat to show, so
  // a newer one, another chat and the end of this one each call it off.
  const reading = useRef<AbortController | null>(null);
  const read = useCallback(() => {
    reading.current?.abort();
    if (!conversation) return;
    const abort = new AbortController();
    reading.current = abort;
    const change = known.change;
    const heard = live?.connected;
    Promise.resolve()
      .then(() =>
        controller.conversationDocuments(
          conversation,
          besideChat(conversation, abort.signal),
        ),
      )
      .then(
        (next) => {
          if (!next || abort.signal.aborted) return;
          keep(controller, next);
          if (
            heard &&
            live.connected &&
            change === known.change &&
            !next.all &&
            !next.items.length
          )
            known.none.add(conversation);
        },
        // The chips stay as they were; the server still limits the search.
        () => undefined,
      );
  }, [controller, conversation, known, live]);
  useEffect(() => {
    if (!(conversation && live?.connected && known.none.has(conversation)))
      read();
    return () => reading.current?.abort();
  }, [conversation, known, live, read]);
  // Pointed elsewhere in another window. A topic of its own: chats change all
  // the time, and none of that changes what this one is about.
  useLiveUpdate(['chat_documents'], () => {
    known.none.clear();
    known.change += 1;
    read();
  });
  return list;
}

const limitWords = (count: number) =>
  `A chat can be about up to ${count} documents.`;

const documentAddress = (id: string) =>
  `/?tab=knowledge&view=documents&doc=${encodeURIComponent(id)}`;
const STATE_WORDS = {
  ready: '',
  reading: ' · being read',
  waiting: ' · not read yet',
  failed: " · couldn't be read",
} as const;

/** One chip a document the chat is about, each with ×. */
export function ChatDocumentChips({
  conversation,
  list,
  onError,
}: {
  conversation: string;
  list: ConversationDocuments;
  onError: (message: string) => void;
}) {
  const { controller } = useRuntime();
  const point = (ids: string[]) =>
    void pointChatAt(controller, conversation, ids).catch((cause) =>
      onError(clientError(cause).message),
    );
  if (list.all)
    return (
      <span className="chat-document">
        <LibraryBig size={14} aria-hidden />
        <span className="chat-document-name">All documents</span>
        <IconButton
          size="sm"
          label="Stop asking about all documents"
          onClick={() => point([])}
        >
          <X size={14} aria-hidden />
        </IconButton>
      </span>
    );
  return (
    <>
      {list.items.map((item) => (
        <span className="chat-document" key={item.id}>
          <FileText size={14} aria-hidden />
          <Link
            className="chat-document-name"
            to={documentAddress(item.id)}
            title={item.name}
          >
            {item.name}
            {STATE_WORDS[item.state]}
          </Link>
          <IconButton
            size="sm"
            label={`Stop asking about ${item.name}`}
            onClick={() =>
              point(
                list.items
                  .filter((other) => other.id !== item.id)
                  .map((other) => other.id),
              )
            }
          >
            <X size={14} aria-hidden />
          </IconButton>
        </span>
      ))}
    </>
  );
}

/** Add resource › Document: pick from Knowledge what this chat is about. */
export function ChatDocumentPicker({ conversation }: { conversation: string }) {
  const { controller } = useRuntime();
  const overlay = useOverlay();
  const list = useChatDocuments(conversation);
  const held = list?.items.map((item) => item.id) ?? [];
  return (
    <KnowledgePicker
      held={new Set(held)}
      heldLabel="In this chat"
      empty="Knowledge has no documents yet. Attach a file and choose Keep in Knowledge, or add some in Knowledge › Documents."
      everything={{
        chosen: Boolean(list?.all),
        onChoose: async () => {
          await pointChatAt(controller, conversation, [], true);
          overlay.close();
        },
      }}
      limit={list && { count: list.limit, words: limitWords(list.limit) }}
      onAdd={async (ids) => {
        await pointChatAt(controller, conversation, [...held, ...ids]);
        overlay.close();
      }}
    />
  );
}

type Found = DocumentSummaryPage['items'];
const MENTIONED = 8;

/**
 * "@" in the message box: documents by name, and all of them. Choosing one
 * points the chat at it; choosing it again stops. `query` is what follows
 * the "@", or null while there is none.
 */
export function useDocumentMentions(
  conversation: string | null,
  query: string | null,
  list: ConversationDocuments | undefined,
  onError: (message: string) => void,
): MentionItem[] {
  const { controller } = useRuntime();
  const [found, setFound] = useState<Found>([]);
  const asking = conversation !== null && query !== null;
  useEffect(() => {
    if (!asking) return;
    const abort = new AbortController();
    const timer = setTimeout(
      () => {
        Promise.resolve()
          .then(() =>
            controller.savedDocuments(
              query,
              undefined,
              undefined,
              abort.signal,
            ),
          )
          .then(
            (page) => {
              if (!abort.signal.aborted)
                setFound((page?.items ?? []).filter(linkable));
            },
            // The other mentions stay; the dialog says what went wrong.
            () => undefined,
          );
      },
      query ? 200 : 0,
    );
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [asking, controller, query]);
  if (!asking || !found.length) return [];
  const held = list?.items.map((item) => item.id) ?? [];
  const point = (ids: string[], all = false) =>
    void pointChatAt(controller, conversation, ids, all).catch((cause) =>
      onError(clientError(cause).message),
    );
  return [
    ...found.slice(0, MENTIONED).map((item) => ({
      id: `document:${item.id}`,
      group: 'Documents',
      label: item.name,
      description: 'Ask about this document',
      icon: <FileText size={16} />,
      current: held.includes(item.id),
      onChoose: () => {
        if (held.includes(item.id)) point(held.filter((id) => id !== item.id));
        else if (list && held.length >= list.limit)
          onError(limitWords(list.limit));
        else point([...held, item.id]);
      },
    })),
    {
      id: 'documents:all',
      group: 'Documents',
      label: 'All documents',
      description: 'Ask about everything in Knowledge',
      icon: <LibraryBig size={16} />,
      current: Boolean(list?.all),
      onChoose: () => point([], !list?.all),
    },
  ];
}
