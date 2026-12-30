import { useContext, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Circle,
  CircleStop,
  ExternalLink,
  Hourglass,
  MessageSquare,
  MessageSquareShare,
  Play,
  Square,
  Workflow,
  X,
} from 'lucide-react';
import { clientError } from '../../api/errors';
import type { ConversationLinkView, TaskSummary } from '../../api/types';
import { useLiveUpdate } from '../../live';
import { useClientState, useRuntime } from '../../runtime';
import { useOverlay } from '../../ui/overlays';
import { Button, Hint, IconButton } from '../../ui/primitives';
import { When } from '../../ui/When';
import { runStatus, scheduleWords } from '../home/home-format';
import {
  ProcessIoContext,
  processLive,
  processName,
  useBackgroundProcesses,
} from './background-processes';
import {
  RecordingIoContext,
  recordingLive,
  recordingSubject,
  useRecordings,
} from './recordings';
import {
  VideoEditIoContext,
  editLive,
  editStatus,
  editTitle,
  useVideoEdits,
} from './video-edits';
import {
  CHAT_STATE_WORDS,
  FOLDER_WAIT,
  AgentStatus,
  agentLive,
  type AgentState,
} from './agent-status';
import { stepLine } from './DelegatedActivity';
import { useWaits, waitHow, WatchCard } from './Waits';

/** How many ended chats the list shows before "Show all". */
const SHOWN_CHATS = 6;

/**
 * What a conversation has going on beside its turns, in Conversation details
 * (5.3.1): what it waits for, what runs for it, its workflow, and the
 * other chats it runs. Each section shows only when it has
 * something; each line has its one action.
 */
export function ContextLive({ conversationId }: { conversationId: string }) {
  return (
    <>
      <WaitingSection conversationId={conversationId} />
      <RunningSection conversationId={conversationId} />
      <WorkflowSection conversationId={conversationId} />
      <ChatsSection conversationId={conversationId} />
    </>
  );
}

function WaitingSection({ conversationId }: { conversationId: string }) {
  const { waits, ended, stop, control, unstopped } = useWaits();
  const mine = [...waits, ...ended].filter(
    (wait) => wait.conversation_id === conversationId,
  );
  if (!mine.length) return null;
  return (
    <section
      className="context-rail-section context-live"
      aria-labelledby="context-waiting"
    >
      <h3 id="context-waiting">Waiting</h3>
      <ul className="context-live-list">
        {mine.map((wait) =>
          wait.kind === 'watch' && wait.watch ? (
            // A watch keeps its card here too (B4).
            <WatchCard
              key={wait.wait_id}
              wait={wait}
              stop={stop}
              control={control}
              stopFailed={unstopped.has(wait.wait_id)}
            />
          ) : (
            <li key={wait.wait_id} className="context-live-item">
              <Hourglass size={14} aria-hidden />
              <span className="context-live-text">
                <span className="context-live-name">{wait.label}</span>
                <span className="context-live-meta">{waitHow(wait)}</span>
              </span>
              <IconButton
                size="sm"
                label="Stop waiting"
                onClick={() => void stop(wait.wait_id)}
              >
                <X size={14} aria-hidden />
              </IconButton>
            </li>
          ),
        )}
      </ul>
    </section>
  );
}

type Running = {
  id: string;
  name: string;
  meta: string;
  stopLabel: string;
  stop: () => Promise<unknown>;
};

function RunningSection({ conversationId }: { conversationId: string }) {
  const processIo = useContext(ProcessIoContext);
  const recordingIo = useContext(RecordingIoContext);
  const editIo = useContext(VideoEditIoContext);
  const processes = useBackgroundProcesses(processIo, conversationId);
  const recordings = useRecordings(recordingIo, conversationId);
  const edits = useVideoEdits(editIo, conversationId);
  const running: Running[] = [
    ...processes.items.filter(processLive).map((view) => ({
      id: `process:${view.process_id}`,
      name: processName(view),
      meta: view.status === 'stopping' ? 'Stopping' : 'Running',
      stopLabel: `Stop ${processName(view)}`,
      stop: async () => {
        if (processIo) processes.merge(await processIo.stop(view.process_id));
      },
    })),
    ...recordings.items.filter(recordingLive).map((view) => ({
      id: `recording:${view.recording_id}`,
      name: recordingSubject(view),
      meta: view.status === 'saving' ? 'Saving' : 'Recording',
      stopLabel: `Stop the ${recordingSubject(view).toLowerCase()}`,
      stop: async () => {
        if (recordingIo)
          recordings.merge(await recordingIo.stop(view.recording_id));
      },
    })),
    ...edits.items.filter(editLive).map((view) => ({
      id: `edit:${view.edit_id}`,
      name: editTitle(view),
      meta: editStatus(view, null).label,
      stopLabel: `Stop ${editTitle(view)}`,
      stop: async () => {
        if (editIo) edits.merge(await editIo.stop(view.edit_id));
      },
    })),
  ];
  if (!running.length) return null;
  return (
    <section
      className="context-rail-section context-live"
      aria-labelledby="context-running"
    >
      <h3 id="context-running">Running</h3>
      <ul className="context-live-list">
        {running.map((item) => (
          <li key={item.id} className="context-live-item">
            <Circle
              size={10}
              className="context-live-dot"
              aria-hidden
              fill="currentColor"
            />
            <span className="context-live-text">
              <span className="context-live-name">{item.name}</span>
              <span className="context-live-meta">{item.meta}</span>
            </span>
            <IconButton
              size="sm"
              label={item.stopLabel}
              onClick={() => void item.stop().catch(() => undefined)}
            >
              <Square size={13} aria-hidden />
            </IconButton>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The saved workflow whose runs this conversation holds, if any (read page by page). */
function useWorkflowOf(conversationId: string, workflow: boolean) {
  const { controller } = useRuntime();
  const [task, setTask] = useState<TaskSummary | null>(null);
  const [readAt, setReadAt] = useState(0);
  useLiveUpdate(['runs'], () => setReadAt(Date.now()));
  useEffect(() => {
    if (!workflow) {
      setTask(null);
      return;
    }
    const abort = new AbortController();
    void (async () => {
      let cursor: string | undefined;
      for (let page = 0; page < 5; page += 1) {
        const found = await controller
          .savedTasks('', undefined, cursor, abort.signal)
          .catch(() => null);
        if (!found || abort.signal.aborted) return;
        const mine = found.items.find(
          (item) => item.conversation_id === conversationId,
        );
        if (mine || !found.next_cursor) {
          setTask(mine ?? null);
          return;
        }
        cursor = found.next_cursor;
      }
    })();
    return () => abort.abort();
  }, [controller, conversationId, workflow, readAt]);
  return task;
}

function WorkflowSection({ conversationId }: { conversationId: string }) {
  const state = useClientState('conversations');
  const navigate = useNavigate();
  const row = state.conversations.find(({ id }) => id === conversationId);
  const task = useWorkflowOf(conversationId, row?.category === 'workflow');
  if (!task) return null;
  const schedule = scheduleWords(task.schedule, task.at);
  const last = runStatus(task.active_run ? 'running' : task.last_status);
  return (
    <section
      className="context-rail-section context-live"
      aria-labelledby="context-workflow"
    >
      <h3 id="context-workflow">Workflow</h3>
      <div className="context-live-item">
        <Workflow size={14} aria-hidden />
        <span className="context-live-text">
          <span className="context-live-name">{task.name}</span>
          <span className="context-live-meta">
            {schedule || 'Runs when you start it'}
            {task.enabled && task.next_run ? (
              <>
                {' · next '}
                <When value={task.next_run} />
              </>
            ) : !task.enabled && (task.schedule || task.at) ? (
              ' · paused'
            ) : null}
          </span>
          <span className="context-live-meta">
            {task.active_run?.retrying
              ? 'Trying again soon'
              : task.active_run
                ? 'Running now'
                : `Last run: ${last.label}`}
          </span>
        </span>
        <IconButton
          size="sm"
          label="Open its runs"
          onClick={() =>
            navigate(`/?tab=workflows&workflow=${encodeURIComponent(task.id)}`)
          }
        >
          <ExternalLink size={14} aria-hidden />
        </IconButton>
      </div>
    </section>
  );
}

/** "2 results waiting": what came before Row-Bot closed and isn't read yet. */
function waitingWords(results: number, messages: number) {
  const count = results + messages;
  const noun = messages ? 'message' : 'result';
  return count ? `${count} ${noun}${count === 1 ? '' : 's'} waiting` : '';
}

/** What a chat is doing, in one line after its state. */
function chatLine(link: ConversationLinkView) {
  if (link.waiting) return waitingWords(0, link.waiting);
  if (link.folder_wait) return FOLDER_WAIT;
  if (link.state === 'working') return link.step ? stepLine(link.step) : '';
  return link.state === 'waiting' ? link.waits_on : link.last;
}

/** The chats this one runs (started or messaged) and the one that started it, with what each is doing now. */
function ChatsSection({ conversationId }: { conversationId: string }) {
  const { controller } = useRuntime();
  const { notify } = useOverlay();
  const state = useClientState('conversations');
  const navigate = useNavigate();
  const [links, setLinks] = useState<ConversationLinkView[]>([]);
  const [readAt, setReadAt] = useState(0);
  const [all, setAll] = useState(false);
  const [unread, setUnread] = useState('');
  const [busy, setBusy] = useState(false);
  // The chats the person is stopping, until the server says so itself.
  const [stopped, setStopped] = useState<readonly string[]>([]);
  useLiveUpdate(['links', 'conversations', 'approvals'], () =>
    setReadAt(Date.now()),
  );
  useEffect(() => {
    setLinks([]);
    setAll(false);
    setUnread('');
  }, [conversationId]);
  useEffect(() => {
    const abort = new AbortController();
    // A read that fails keeps what is shown; the next change reads again.
    controller.conversationLinks(conversationId, abort.signal).then(
      (page) => {
        if (!page || abort.signal.aborted) return;
        setLinks(page.items);
        setUnread(waitingWords(page.results ?? 0, page.messages ?? 0));
      },
      () => undefined,
    );
    return () => abort.abort();
  }, [controller, conversationId, readAt]);

  const open = (id: string) =>
    navigate(`/conversations/${encodeURIComponent(id)}`);
  const row = state.conversations.find(({ id }) => id === conversationId);
  const from = row?.started_from;
  const chats = links
    .filter(
      (link) =>
        link.conversation_id && Object.hasOwn(CHAT_STATE_WORDS, link.state),
    )
    .map((link) => ({ link, state: link.state as AgentState }))
    .sort((a, b) => Number(agentLive(b.state)) - Number(agentLive(a.state)));
  if (!from && !chats.length && !unread) return null;
  const live = chats.filter((chat) => agentLive(chat.state)).length;
  const shown = all ? chats : chats.slice(0, Math.max(live, SHOWN_CHATS));

  async function stop(link: ConversationLinkView) {
    const id = link.conversation_id!;
    setStopped((ids) => [...ids, id]);
    try {
      await controller.stopOther(id);
      setLinks((items) =>
        items.map((item) =>
          item.conversation_id === id ? { ...item, stopping: true } : item,
        ),
      );
      setReadAt(Date.now());
    } catch (cause) {
      notify(clientError(cause).message, 'warning');
    } finally {
      setStopped((ids) => ids.filter((other) => other !== id));
    }
  }
  async function readWaiting() {
    setBusy(true);
    try {
      await controller.intent(
        conversationId,
        'conversation.link.continue',
        {},
        controller.getSnapshot().conversation?.revision ?? '0',
      );
    } catch (cause) {
      notify(clientError(cause).message, 'warning');
    } finally {
      setBusy(false);
    }
  }
  return (
    <section
      className="context-rail-section context-live"
      aria-labelledby="context-chats"
    >
      <h3 id="context-chats">Chats</h3>
      <ul className="context-live-list">
        {unread && (
          <li className="context-live-item">
            <Hourglass size={14} aria-hidden />
            <span className="context-live-text">
              <span className="context-live-name">{unread}</span>
              <span className="context-live-meta">
                Read with your next message
              </span>
            </span>
            <IconButton
              size="sm"
              label="Continue now"
              disabled={busy}
              onClick={() => void readWaiting()}
            >
              <Play size={14} aria-hidden />
            </IconButton>
          </li>
        )}
        {from && (
          <li className="context-live-item">
            <MessageSquareShare size={14} aria-hidden />
            <button
              type="button"
              className="context-live-link"
              onClick={() => open(from)}
            >
              <span className="context-live-name">
                {state.conversations.find(({ id }) => id === from)?.title ||
                  'The conversation that started this one'}
              </span>
              <span className="context-live-meta">Started this one</span>
            </button>
          </li>
        )}
        {shown.map(({ link, state: now }) => {
          const stopping =
            agentLive(now) &&
            (link.stopping || stopped.includes(link.conversation_id!));
          const line = stopping ? '' : chatLine(link);
          const word = stopping ? 'Stopping…' : CHAT_STATE_WORDS[now];
          return (
            <li
              key={link.link_id}
              className="context-live-item"
              data-state={now}
            >
              <MessageSquare size={14} aria-hidden />
              <Hint label={line ? `${link.title}: ${line}` : link.title}>
                <button
                  type="button"
                  className="context-live-link"
                  data-stop={agentLive(now) || undefined}
                  aria-label={[link.title, word, line]
                    .filter(Boolean)
                    .join(', ')}
                  onClick={() => open(link.conversation_id!)}
                >
                  <span className="context-chat-head">
                    <span className="context-live-name">{link.title}</span>
                    <AgentStatus state={now} label={word} />
                  </span>
                  {line && <span className="context-live-meta">{line}</span>}
                </button>
              </Hint>
              {agentLive(now) && (
                <IconButton
                  size="sm"
                  label={`Stop ${link.title}`}
                  disabled={stopping}
                  onClick={() => void stop(link)}
                >
                  <CircleStop size={15} aria-hidden />
                </IconButton>
              )}
            </li>
          );
        })}
      </ul>
      {shown.length < chats.length && (
        <Button variant="ghost" onClick={() => setAll(true)}>
          Show all {chats.length}
        </Button>
      )}
    </section>
  );
}
