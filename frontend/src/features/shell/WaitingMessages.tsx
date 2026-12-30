import { useEffect, useRef, useState } from 'react';
import type {
  ClientQueueItem,
  ClientQueueView,
  ParentSteeringView,
} from '../../api/types';
import { ComposerAttachments } from './ComposerAttachments';
import { useOverlay } from '../../ui/overlays';
import { Button } from '../../ui/primitives';
import { APPROVAL_LABELS, approvalLevel } from './approval-levels';

/**
 * Messages typed while Row-Bot was answering, until they are sent or
 * discarded (B107, B108, U21). The running turn reads them at its next step,
 * as Claude Code does (5.3.1); from then the transcript shows them, as
 * ordinary messages. The list reads the server's waiting messages
 * and never counts events, so it cannot show a message that is not there.
 * Follow-ups for running agents are listed too; they cannot be changed.
 */
export type WaitingMessage = {
  id: string;
  text: string;
  revision: string;
  state: ClientQueueItem['state'];
  editable: boolean;
  /** The files sent with it, read with it. */
  attachments?: ClientQueueItem['attachments'];
  /** What it may write to changed since: why it didn't go (U113). */
  stopped?: ClientQueueItem['stopped'];
  /** Guidance already handed to running agents: listed, never changed. */
  forAgents?: boolean;
};

/** A message that left the list is in the chat a moment later: it stays until
 * then, and no longer than this. */
const LEAVING_MS = 3000;

const WAITING = new Set(['queued', 'paused', 'dispatching']);

export function waitingFrom(
  queue: ClientQueueView | null | undefined,
  steering: ParentSteeringView | null | undefined,
): WaitingMessage[] {
  const messages: WaitingMessage[] = (queue?.items ?? [])
    .filter((item) => WAITING.has(item.state))
    .map((item) => ({
      id: item.submission_id,
      text: item.text,
      revision: item.revision,
      state: item.state,
      editable: item.editable,
      attachments: item.attachments,
      stopped: item.stopped,
    }));
  const agents: WaitingMessage[] = (steering?.items ?? [])
    .filter((item) => item.state === 'queued')
    .map((item) => ({
      id: `steering:${item.id}`,
      text: item.text,
      revision: '0',
      state: 'queued',
      editable: false,
      forAgents: true,
    }));
  return [...messages, ...agents];
}

/**
 * Reads the waiting messages for a conversation whenever `refreshKey`
 * changes (a queue event, a run starting or ending, a new server). Keeps the
 * last list it read while a read is in flight or fails. A message the server
 * no longer lists stays for a moment, until the chat shows it, unless the
 * person discarded it (`forget`).
 */
export function useWaitingMessages({
  conversationId,
  refreshKey,
  steeringGeneration,
  readWaiting,
  readSteering,
}: {
  conversationId: string;
  refreshKey: string;
  /** The running generation whose agents take follow-ups, if any. */
  steeringGeneration: string;
  readWaiting: (
    conversation: string,
    signal: AbortSignal,
  ) => Promise<ClientQueueView>;
  readSteering: (
    conversation: string,
    generation: string,
    signal: AbortSignal,
  ) => Promise<ParentSteeringView>;
}): {
  items: WaitingMessage[];
  reload: () => void;
  forget: (id: string) => void;
} {
  const [loaded, setLoaded] = useState<{
    conversation: string;
    items: WaitingMessage[];
    leaving: WaitingMessage[];
  }>({ conversation: conversationId, items: [], leaving: [] });
  const [reloads, setReloads] = useState(0);
  const readers = useRef({ readWaiting, readSteering });
  useEffect(() => {
    readers.current = { readWaiting, readSteering };
  });
  useEffect(() => {
    if (!conversationId) return;
    const abort = new AbortController();
    const timer = setTimeout(() => {
      const { readWaiting: waiting, readSteering: steering } = readers.current;
      void Promise.all([
        Promise.resolve().then(() => waiting(conversationId, abort.signal)),
        steeringGeneration
          ? Promise.resolve()
              .then(() =>
                steering(conversationId, steeringGeneration, abort.signal),
              )
              .catch(() => null)
          : Promise.resolve(null),
      ]).then(
        ([queue, agents]) => {
          if (abort.signal.aborted || queue.conversation_id !== conversationId)
            return;
          const items = waitingFrom(queue, agents);
          setLoaded((last) => ({
            conversation: conversationId,
            items,
            leaving:
              last.conversation === conversationId
                ? [...last.leaving, ...last.items].filter(
                    (item) => !items.some((value) => value.id === item.id),
                  )
                : [],
          }));
        },
        () => undefined,
      );
    }, 120);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [conversationId, refreshKey, steeringGeneration, reloads]);
  const { leaving } = loaded;
  useEffect(() => {
    if (!leaving.length) return;
    const timer = setTimeout(
      () => setLoaded((last) => ({ ...last, leaving: [] })),
      LEAVING_MS,
    );
    return () => clearTimeout(timer);
  }, [leaving]);
  return {
    items:
      loaded.conversation === conversationId
        ? [...leaving, ...loaded.items]
        : [],
    reload: () => setReloads((value) => value + 1),
    forget: (id) =>
      setLoaded((last) => ({
        ...last,
        items: last.items.filter((item) => item.id !== id),
        leaving: last.leaving.filter((item) => item.id !== id),
      })),
  };
}

export type WaitingAction = 'dispatch' | 'edit' | 'remove';

/** The first waiting message, when nothing is running, can be sent now. Not
 * one whose design or folder is gone, away or no longer trusted. */
export function sendable(items: WaitingMessage[], running: boolean) {
  const first = items.find((item) => !item.forAgents);
  return !running &&
    first &&
    first.editable &&
    (first.state === 'paused' || first.state === 'queued') &&
    (!first.stopped || first.stopped.shown)
    ? first
    : null;
}

type Stopped = NonNullable<WaitingMessage['stopped']>;
type Change = NonNullable<Stopped['changes']>[number];

const PARTS: Record<Change['part'], string> = {
  folder: 'Folder',
  leads_to: 'Leads to',
  repository: 'Repository',
  runs: 'Commands run',
  network: 'Container’s network',
  image: 'Container’s image',
  environment: 'Container gets',
  trusted: 'Folder',
  level: 'Folder’s approval level',
};

function inWords({ part }: Change, value: string): string {
  if (part === 'folder' || part === 'leads_to')
    return value || 'another place with the same name';
  if (part === 'runs')
    return value === 'docker' ? 'in a container' : 'on this computer';
  if (part === 'network')
    return value === 'on' ? 'on' : value === 'ask' ? 'asks first' : 'off';
  if (part === 'trusted') return value === 'yes' ? 'trusted' : 'not trusted';
  if (part === 'level') return APPROVAL_LABELS[approvalLevel(value)];
  return value || 'none';
}

/** What it was; a place that couldn't be found then has none to name. */
const before = (change: Change): string =>
  !change.before && (change.part === 'folder' || change.part === 'leads_to')
    ? 'couldn’t be found'
    : inWords(change, change.before);

function why({ reason, kind }: Stopped, canSend: boolean): string {
  const thing = kind === 'artifact' ? 'design' : 'code folder';
  const keep = 'To keep your words, copy them with Edit.';
  switch (reason) {
    case 'another':
      return `Not sent: its ${thing} is no longer in this chat. ${keep}`;
    case 'deleted':
      return `Not sent: its ${thing} is no longer in Row-Bot. ${keep}`;
    case 'missing':
      return `Not sent: its ${thing} can’t be found right now. You can send it once the folder is back.`;
    case 'untrusted':
      return `Not sent: its ${thing} isn’t trusted.`;
    case 'unknown':
      return `Not sent: its ${thing} changed, and Row-Bot can’t tell how. ${keep}`;
    case 'changed':
      return (
        `Not sent: its ${thing} changed in the meantime.` +
        (canSend ? ' Send now uses it as it is now:' : '')
      );
  }
}

/** Why a message didn't go, with what each part was and is now. */
function WhyStopped({
  stopped,
  canSend,
}: {
  stopped: Stopped;
  canSend: boolean;
}) {
  const changes = stopped.changes ?? [];
  const several = new Set(changes.map(({ folder }) => folder)).size > 1;
  return (
    <div className="waiting-message-why">
      <p>{why(stopped, canSend)}</p>
      {changes.length > 0 && (
        <ul>
          {changes.map((change) => (
            <li key={`${change.folder}:${change.part}`}>
              {several && `${change.folder} · `}
              {PARTS[change.part]}: {before(change)}
              <span aria-hidden> → </span>
              <span className="sr-only">, now </span>
              <strong>{inWords(change, change.now)}</strong>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default function WaitingMessages({
  items,
  running,
  busy,
  onCheck,
  onAction,
}: {
  items: WaitingMessage[];
  /** A run is active: waiting messages go on their own when it finishes. */
  running: boolean;
  busy: boolean;
  /** Reads the list again: whether a folder that was away is back. */
  onCheck: () => void;
  onAction: (
    action: WaitingAction,
    item: WaitingMessage,
    text?: string,
  ) => Promise<void>;
}) {
  const overlay = useOverlay();
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(
    null,
  );
  const [acting, setActing] = useState(false);
  if (!items.length) return null;
  const next = sendable(items, running);
  const disabled = busy || acting;
  async function act(
    action: WaitingAction,
    item: WaitingMessage,
    text?: string,
  ) {
    setActing(true);
    try {
      await onAction(action, item, text);
      if (action === 'edit') setEditing(null);
    } catch {
      // The conversation shows the error and its fix; an edit stays open.
    } finally {
      setActing(false);
    }
  }
  function discard(item: WaitingMessage) {
    overlay.open({
      kind: 'alert',
      title: 'Discard this message?',
      description: 'It was not sent. Row-Bot will not see it.',
      confirmLabel: 'Discard message',
      onConfirm: () => void act('remove', item),
    });
  }
  const count = items.length;
  return (
    <section
      className="waiting-messages"
      aria-label="Waiting messages"
      aria-busy={disabled}
    >
      <p className="waiting-messages-title">
        <strong>
          {count === 1 ? '1 message waiting' : `${count} messages waiting`}
        </strong>
        {running && (
          <span>
            {' · Row-Bot reads '}
            {count === 1 ? 'it' : 'them'} at its next step
          </span>
        )}
      </p>
      <ol className="waiting-message-list">
        {items.map((item) => {
          const edit = editing?.id === item.id ? editing : null;
          return (
            <li key={item.id} className="waiting-message">
              {edit ? (
                <div className="waiting-message-edit">
                  <textarea
                    className="input"
                    aria-label="Edit waiting message"
                    maxLength={16000}
                    value={edit.text}
                    disabled={disabled}
                    rows={2}
                    onChange={(event) =>
                      setEditing({ id: item.id, text: event.target.value })
                    }
                  />
                  <div className="waiting-message-actions">
                    <Button
                      variant="primary"
                      disabled={disabled || !edit.text.trim()}
                      onClick={() => void act('edit', item, edit.text)}
                    >
                      Save
                    </Button>
                    <Button
                      variant="ghost"
                      disabled={disabled}
                      onClick={() => setEditing(null)}
                    >
                      Cancel
                    </Button>
                  </div>
                </div>
              ) : (
                <>
                  <p className="waiting-message-text">
                    {item.text || 'This message could not be read.'}
                  </p>
                  {item.forAgents ? (
                    <span className="waiting-message-note">
                      For the running agents
                    </span>
                  ) : item.state === 'dispatching' ? (
                    <span className="waiting-message-note">Sending…</span>
                  ) : !item.editable ? (
                    <span className="waiting-message-note">
                      Continues when you resume
                    </span>
                  ) : (
                    <div className="waiting-message-actions">
                      {next?.id === item.id && (
                        <Button
                          disabled={disabled}
                          onClick={() => void act('dispatch', item)}
                        >
                          Send now
                        </Button>
                      )}
                      {(item.stopped?.reason === 'missing' ||
                        item.stopped?.reason === 'untrusted') && (
                        <Button disabled={disabled} onClick={onCheck}>
                          Check again
                        </Button>
                      )}
                      <Button
                        variant="ghost"
                        disabled={disabled}
                        onClick={() =>
                          setEditing({ id: item.id, text: item.text })
                        }
                      >
                        Edit
                      </Button>
                      <Button
                        variant="ghost"
                        disabled={disabled}
                        onClick={() => discard(item)}
                      >
                        Discard
                      </Button>
                    </div>
                  )}
                  {item.stopped && (
                    <WhyStopped
                      stopped={item.stopped}
                      canSend={next?.id === item.id}
                    />
                  )}
                </>
              )}
              <ComposerAttachments
                label="Files sent with this message"
                attachments={item.attachments ?? []}
              />
            </li>
          );
        })}
      </ol>
    </section>
  );
}
