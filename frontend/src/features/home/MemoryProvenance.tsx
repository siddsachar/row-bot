import { useEffect, useState, type ReactNode } from 'react';
import { MessageSquare } from 'lucide-react';
import type {
  KnowledgeMemoryConversation,
  KnowledgeMemoryProvenance,
  KnowledgeMemoryUse,
} from '../../api/types';
import { AppLink } from '../../ui/app-link';
import { sourceWords } from './KnowledgeList';
import { When } from './home-format';
import './memory-provenance.css';

/** Reads where one memory came from and its last recalls (5.6 F1). */
export type LoadMemoryProvenance = (
  id: string,
  signal?: AbortSignal,
) => Promise<KnowledgeMemoryProvenance>;

type Read =
  | { key: string; state: 'loading' }
  | { key: string; state: 'ready'; value: KnowledgeMemoryProvenance }
  | { key: string; state: 'error' };

/** What a recall was part of, when it names no chat. */
const SURFACE_WORDS: Record<string, string> = {
  normal_chat: 'A chat',
  remote_client: 'A chat',
  live_voice: 'A voice chat',
  channel: 'A message from a channel',
  designer: 'Designer',
  developer: 'Developer Studio',
  goal: 'Keep going',
  agent: 'An agent’s work',
  agent_child: 'An agent’s work',
  workflow: 'A workflow',
};

function surfaceWords(surface: string) {
  return SURFACE_WORDS[surface] ?? 'Row-Bot';
}

function OpenChat({
  conversation,
  onOpenConversation,
}: {
  conversation: KnowledgeMemoryConversation;
  onOpenConversation?: (id: string) => void;
}) {
  const name = conversation.name || 'Untitled chat';
  if (
    conversation.state !== 'present' ||
    !conversation.id ||
    !onOpenConversation
  )
    return <>“{name}”</>;
  return (
    // A link, not a button: a long name breaks across lines like the words around it.
    <AppLink
      className="knowledge-caption-action"
      to={`/conversations/${encodeURIComponent(conversation.id)}`}
      aria-label={`Open the chat “${name}”`}
      onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey) return;
        event.preventDefault();
        onOpenConversation(conversation.id);
      }}
    >
      “{name}”
    </AppLink>
  );
}

/** Where the memory came from, links included; the caller ends the sentence. */
function originLine(
  value: KnowledgeMemoryProvenance,
  onOpenConversation?: (id: string) => void,
): ReactNode {
  const chat = value.conversation;
  const inChat = (lead: string) => {
    if (!chat || chat.state === 'unknown') return `${lead} a chat`;
    if (chat.state === 'private') return `${lead} an incognito chat`;
    if (chat.state === 'deleted')
      return (
        <>
          {lead} “{chat.name || 'Untitled chat'}”, a chat since deleted
        </>
      );
    return (
      <>
        {lead}{' '}
        <OpenChat conversation={chat} onOpenConversation={onOpenConversation} />
      </>
    );
  };
  const document = value.document;
  switch (value.origin) {
    case 'chat':
      return inChat('Learned in');
    case 'manual':
      return chat ? inChat('Saved in') : sourceWords('manual');
    case 'document':
      if (!document || document.state === 'unknown' || !document.name)
        return 'Learned from a document';
      return document.state === 'removed'
        ? `Learned from “${document.name}”, since removed from your documents`
        : `Learned from the document “${document.name}”`;
    case 'import':
      return value.app_label
        ? `Imported from ${value.app_label}`
        : 'Imported from another assistant';
    case 'dream_cycle':
      return 'Made by Dream Cycle from other memories';
    case 'review':
      return 'Added in a memory review';
    case 'wiki':
      return 'From your wiki vault';
    default:
      return chat ? inChat('Learned in') : null;
  }
}

function Use({
  use,
  onOpenConversation,
}: {
  use: KnowledgeMemoryUse;
  onOpenConversation?: (id: string) => void;
}) {
  const chat = use.conversation;
  return (
    <li>
      <MessageSquare size={12} aria-hidden />
      {/* A narrow sheet cuts a long chat name short; its title keeps it whole. */}
      <span
        title={
          chat && chat.state !== 'private' && chat.state !== 'unknown'
            ? chat.name || 'Untitled chat'
            : undefined
        }
      >
        {chat && chat.state === 'private' ? (
          'An incognito chat'
        ) : chat && chat.state !== 'unknown' ? (
          <OpenChat
            conversation={chat}
            onOpenConversation={onOpenConversation}
          />
        ) : (
          surfaceWords(use.surface)
        )}
      </span>
      <When value={use.timestamp} />
    </li>
  );
}

/**
 * Where a memory came from, with a link to the chat, and where Row-Bot used
 * it: when it last did, then its last five recalls. It reads again when the memory
 * changes; a read that fails says so and leaves the rest of the panel be.
 */
export default function MemoryProvenance({
  id,
  revision,
  load,
  onOpenConversation,
  onOrigin,
  fallback,
}: {
  id: string;
  /** The detail's revision: a changed memory is read again. */
  revision: string;
  load: LoadMemoryProvenance;
  onOpenConversation?: (id: string) => void;
  /** Told, once it is read, whether "Where it came from" says anything. */
  onOrigin?: (id: string, known: boolean) => void;
  /** Shown under "can't be read right now": what is known without the read. */
  fallback?: ReactNode;
}) {
  const key = `${id}:${revision}`;
  const [read, setRead] = useState<Read>({ key, state: 'loading' });
  useEffect(() => {
    const controller = new AbortController();
    load(id, controller.signal).then(
      (value) => {
        if (!controller.signal.aborted) setRead({ key, state: 'ready', value });
      },
      () => {
        if (!controller.signal.aborted) setRead({ key, state: 'error' });
      },
    );
    return () => controller.abort();
  }, [id, key, load]);
  const current: Read = read.key === key ? read : { key, state: 'loading' };
  const readable =
    current.state === 'ready' && current.value.availability === 'available';
  const known =
    current.state === 'loading'
      ? null
      : readable && originLine(current.value) !== null;
  useEffect(() => {
    if (known !== null) onOrigin?.(id, known);
  }, [id, known, onOrigin]);
  if (current.state === 'loading')
    return (
      <p className="home-caption" role="status">
        Reading where this memory came from…
      </p>
    );
  if (!readable)
    return (
      <>
        <p className="home-caption">
          Where this memory came from can’t be read right now.
        </p>
        {fallback}
      </>
    );
  const value = current.value;
  const origin = originLine(value, onOpenConversation);
  const usesReadable =
    value.uses_availability === 'available' ||
    value.uses_availability === 'missing';
  // No recall is counted: each stamps its time and joins a log of recent uses.
  const last = value.last_recalled_at || value.uses[0]?.timestamp;
  return (
    <>
      {origin && (
        <section
          className="knowledge-provenance"
          aria-label="Where it came from"
        >
          <h3>Where it came from</h3>
          <p>
            {origin}
            {value.learned_at && (
              <>
                , <When value={value.learned_at} />
              </>
            )}
            .
          </p>
        </section>
      )}
      <section className="knowledge-provenance" aria-label="Where it was used">
        <h3>Where it was used</h3>
        {last ? (
          <p className="home-caption">
            Last recalled <When value={last} />.
          </p>
        ) : usesReadable ? (
          <p className="home-caption">Not recalled yet.</p>
        ) : null}
        {!usesReadable ? (
          <p className="home-caption">
            Its recent uses can’t be read right now.
          </p>
        ) : value.uses.length > 0 ? (
          <ul aria-label="Recent uses">
            {value.uses.map((use, index) => (
              <Use
                key={`${use.timestamp}-${index}`}
                use={use}
                onOpenConversation={onOpenConversation}
              />
            ))}
          </ul>
        ) : last ? (
          <p className="home-caption">None of its recent uses were kept.</p>
        ) : null}
      </section>
    </>
  );
}
