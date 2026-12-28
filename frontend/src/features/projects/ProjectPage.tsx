import {
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import {
  Archive,
  ArchiveRestore,
  ArrowUp,
  ChevronRight,
  CircleStop,
  FolderInput,
  MoreHorizontal,
  Network,
  Pencil,
  Play,
  Search,
  Trash2,
} from 'lucide-react';
import type { ConversationView, ProjectView } from '../../api/types';
import { clientError } from '../../api/errors';
import { useLiveUpdate } from '../../live';
import { useRuntime } from '../../runtime';
import { usePhone } from '../../ui/on-your-computer';
import { useLargeText } from '../../ui/text-size';
import { absoluteTime } from '../../ui/format';
import {
  Button,
  EmptyState,
  IconButton,
  Input,
  ListSkeleton,
  Menu,
  StatusDot,
} from '../../ui/primitives';
import { ConversationGlyph } from '../shell/ConversationGlyph';
import { shortTime } from '../shell/conversation-groups';
import { unusedAndEmpty } from '../shell/new-chat';
import { useOverlay } from '../../ui/overlays';
import {
  AgentStatus,
  CHAT_STATE_WORDS,
  FOLDER_WAIT,
  type AgentState,
} from '../shell/agent-status';
import {
  controlKeepGoing,
  keepGoingState,
  keepGoingUsage,
} from '../shell/KeepGoing';
import { useWorkspaceActions } from '../shell/workspace-actions';
import { ProjectDefaults } from './ProjectDefaults';
import { ProjectDocuments } from './ProjectDocuments';
import { ProjectMark } from './ProjectMark';
import { useProjectActions } from './project-actions';
import { PhonePlace, PhonePlaceActions } from '../shell/PhonePlace';
import { PhoneBack } from './PhoneProjects';
import { useProjects } from './projects-store';

const RUN_FROM_ONE_CHAT =
  'Run from one chat: it plans the work and runs the others';

/**
 * A project's page (5.6): its chats, newest first with its coordinator at the
 * top, what each is doing and Stop (the board, P10), a box that starts a new
 * chat in it, its instructions, its documents (P4) and its memory.
 */
export default function ProjectPage() {
  const { projectId = '' } = useParams();
  const projects = useProjects();
  const project = projects.byId(projectId);
  if (!project)
    return projects.loaded ? (
      <EmptyState
        title="Project not found"
        action={
          <Link className="button" to="/projects">
            All projects
          </Link>
        }
      >
        It may have been deleted.
      </EmptyState>
    ) : (
      <ListSkeleton label="Opening project" rows={4} />
    );
  return <Project key={project.id} project={project} />;
}

function Project({ project }: { project: ProjectView }) {
  const actions = useProjectActions();
  const navigate = useNavigate();
  const workspace = useWorkspaceActions();
  const phone = usePhone();
  const largeText = useLargeText();
  const chats = useProjectChats(project.id);
  const [first, setFirst] = useState('');
  const start = (event: FormEvent) => {
    event.preventDefault();
    workspace?.newProjectChat?.(project.id, first.trim());
  };
  // One chat that plans the work and runs the others (P9).
  const runs =
    project.archived || project.coordinator_id
      ? undefined
      : () =>
          workspace?.newProjectChat?.(project.id, '', { coordinator: true });
  // A phone's header has room for the name: its other buttons are in the menu.
  const menu = (
    <Menu
      label="Project actions"
      iconOnly
      variant="ghost"
      className={phone ? 'icon-action icon-action-sm' : undefined}
      actions={[
        ...(phone
          ? [
              {
                label: 'Edit…',
                icon: <Pencil size={15} aria-hidden />,
                onSelect: (opener: HTMLButtonElement | null) =>
                  actions.editProject(project, opener),
              },
              ...(runs
                ? [
                    {
                      label: 'Run from one chat',
                      description: 'It plans the work and runs the others.',
                      icon: <Network size={15} aria-hidden />,
                      onSelect: runs,
                    },
                  ]
                : []),
            ]
          : []),
        project.archived
          ? {
              label: 'Restore',
              icon: <ArchiveRestore size={15} aria-hidden />,
              onSelect: () => void actions.unarchiveProject(project),
            }
          : {
              label: 'Archive',
              description: 'Hide it from the sidebar; keep everything.',
              icon: <Archive size={15} aria-hidden />,
              onSelect: () => void actions.archiveProject(project),
            },
        {
          label: 'Delete…',
          danger: true,
          separatorBefore: true,
          icon: <Trash2 size={15} aria-hidden />,
          onSelect: (opener) =>
            actions.deleteProject(project, opener, () =>
              navigate('/projects', { replace: true }),
            ),
        },
      ]}
    >
      <MoreHorizontal size={phone ? 20 : 16} aria-hidden />
    </Menu>
  );
  return (
    <div className="project-page">
      {phone ? (
        <>
          <PhonePlace back={<PhoneBack to="/projects" />}>
            <ProjectMark project={project} size={18} />
            <h1>{project.name}</h1>
          </PhonePlace>
          <PhonePlaceActions>{menu}</PhonePlaceActions>
          {project.description && (
            <p className="project-about">{project.description}</p>
          )}
        </>
      ) : (
        <header className="project-header">
          <ProjectMark project={project} size={22} />
          <div className="project-title">
            <h1>{project.name}</h1>
            {project.description && <p>{project.description}</p>}
          </div>
          <div className="project-header-actions">
            {runs && (
              <IconButton label={RUN_FROM_ONE_CHAT} onClick={runs}>
                <Network size={16} aria-hidden />
              </IconButton>
            )}
            <IconButton
              label="Edit project"
              onClick={(event) =>
                actions.editProject(project, event.currentTarget)
              }
            >
              <Pencil size={16} aria-hidden />
            </IconButton>
            {menu}
          </div>
        </header>
      )}
      {project.archived ? (
        <p className="project-archived">
          Archived: it isn't in the sidebar and takes no new chats.
          <Button
            variant="secondary"
            onClick={() => void actions.unarchiveProject(project)}
          >
            Restore
          </Button>
        </p>
      ) : (
        <form className="project-composer" onSubmit={start}>
          <Input
            aria-label={`New chat in ${project.name}`}
            placeholder={largeText ? 'New chat' : `New chat in ${project.name}`}
            value={first}
            maxLength={8000}
            onChange={(event) => setFirst(event.target.value)}
          />
          <IconButton
            type="submit"
            variant="primary"
            label={first.trim() ? 'Start the chat' : 'Start an empty chat'}
          >
            <ArrowUp size={16} aria-hidden />
          </IconButton>
        </form>
      )}
      <div className={phone ? 'project-columns is-phone' : 'project-columns'}>
        <ProjectChats project={project} chats={chats} />
        <aside className="project-cards" aria-label="About this project">
          <Instructions project={project} />
          <ProjectDocuments project={project} />
          <ProjectDefaults project={project} />
          <ProjectMemory project={project} />
        </aside>
      </div>
    </div>
  );
}

/**
 * Memory: what its chats and documents teach Row-Bot stays with the project
 * (P5), and the way to see it, filtered, in Knowledge.
 */
function ProjectMemory({ project }: { project: ProjectView }) {
  const headingId = useId();
  return (
    <section className="project-card" aria-labelledby={headingId}>
      <div className="project-section-head">
        <h2 id={headingId}>Memory</h2>
      </div>
      <p className="project-empty">
        What Row-Bot learns from this project&rsquo;s chats and documents stays
        with this project. Chats outside projects can still recall it.
      </p>
      <Link
        className="project-text-action"
        to={`/?tab=knowledge&project=${encodeURIComponent(project.id)}`}
      >
        See what it learned here
      </Link>
    </section>
  );
}

type ChatList = {
  rows: ConversationView[];
  hasMore: boolean;
  loading: boolean;
  error: string;
  more: () => void;
  reload: () => void;
};

/** A project's chats, read page by page, read again when chats or projects change. */
function useProjectChats(project: string): ChatList {
  const { controller } = useRuntime();
  const [rows, setRows] = useState<ConversationView[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const ticket = useRef(0);
  const read = useCallback(
    (after?: string) => {
      const mine = ++ticket.current;
      setLoading(true);
      Promise.resolve()
        .then(() => controller.projectConversations(project, after))
        .then(
          (page) => {
            if (mine !== ticket.current || !page) return;
            setRows((shown) =>
              after ? [...shown, ...page.items] : page.items,
            );
            setCursor(page.has_more ? (page.next_cursor ?? null) : null);
            setError('');
            setLoading(false);
          },
          (cause) => {
            if (mine !== ticket.current) return;
            setError(clientError(cause).message);
            setLoading(false);
          },
        );
    },
    [controller, project],
  );
  useEffect(() => read(), [read]);
  const reload = useCallback(() => read(), [read]);
  useLiveUpdate(['conversations', 'projects'], reload);
  return {
    rows,
    hasMore: cursor !== null,
    loading,
    error,
    more: () => cursor && read(cursor),
    reload,
  };
}

function ProjectChats({
  project,
  chats,
}: {
  project: ProjectView;
  chats: ChatList;
}) {
  const actions = useProjectActions();
  const workspace = useWorkspaceActions();
  const { controller } = useRuntime();
  const { notify } = useOverlay();
  const navigate = useNavigate();
  const headingId = useId();
  const glyph = usePhone() ? 18 : 14;
  const [filter, setFilter] = useState('');
  const coordinator = project.coordinator_id ?? '';
  // Titles filter here; messages are searched in the Library, kept to this project (5.6 P6).
  const searchMessages = (words: string) =>
    navigate(
      `/library?project=${encodeURIComponent(project.id)}` +
        // Without words the search opens empty, ready to type in.
        `&q=${encodeURIComponent(words)}`,
    );
  // A chat started and never used has nothing to go back to, as in the sidebar.
  const listed = useMemo(
    () =>
      chats.rows.filter(
        (row) => !unusedAndEmpty(row, (id) => controller.getDraft(id)),
      ),
    [chats.rows, controller],
  );
  const shown = useMemo(() => {
    const words = filter.trim().toLowerCase();
    return listed
      .filter((row) => !words || row.title.toLowerCase().includes(words))
      .sort(
        (a, b) => Number(b.id === coordinator) - Number(a.id === coordinator),
      );
  }, [listed, filter, coordinator]);
  const waiting = useWaitingResults(coordinator);
  // While a chat works, the board reads again every few seconds, so it shows
  // each one finishing even if no live update arrives (as the sidebar does).
  const busy = chats.rows.some(
    (row) =>
      boardState(row) !== null ||
      (row.keep_going?.status === 'active' && !row.keep_going.resting),
  );
  const { reload } = chats;
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(reload, 5000);
    return () => clearInterval(timer);
  }, [busy, reload]);
  // Stop on a chat that keeps going ends its run too, as the chat's own Stop does.
  const stop = async (row: ConversationView) => {
    try {
      if (boardState(row) === 'working' || !keepsGoing(row))
        await controller.stopOther(row.id);
      if (keepsGoing(row)) {
        const page = await controller.goals(row.id, '');
        if (page?.current_goal_id)
          await controlKeepGoing(
            { review: controller.reviewGoal, execute: controller.executeGoal },
            row.id,
            page,
            'clear',
            { reason: 'Stopped by you.' },
          );
      }
      chats.reload();
    } catch (cause) {
      notify(clientError(cause).message, 'warning');
    }
  };
  return (
    <section className="project-chats" aria-labelledby={headingId}>
      <div className="project-section-head">
        <h2 id={headingId}>Chats</h2>
        {listed.length > 8 ? (
          <form
            role="search"
            onSubmit={(event) => {
              event.preventDefault();
              if (filter.trim()) searchMessages(filter.trim());
            }}
          >
            <Input
              type="search"
              aria-label={`Find a chat in ${project.name}`}
              placeholder="Find a chat"
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
            />
          </form>
        ) : (
          listed.length > 0 && (
            <IconButton
              size="sm"
              label={`Search ${project.name}'s chats and messages`}
              onClick={() => searchMessages('')}
            >
              <Search size={16} aria-hidden />
            </IconButton>
          )
        )}
      </div>
      {/* With two chats or more, one quiet way in to running them together (P9). */}
      {!coordinator && !project.archived && listed.length >= 2 && (
        <button
          type="button"
          className="project-text-action"
          onClick={() =>
            workspace?.newProjectChat?.(project.id, '', { coordinator: true })
          }
        >
          Run them from one chat
          <ChevronRight size={14} aria-hidden />
        </button>
      )}
      {chats.error ? (
        <p className="project-error" role="alert">
          {chats.error}{' '}
          <Button variant="ghost" onClick={chats.reload}>
            Try again
          </Button>
        </p>
      ) : chats.loading && !chats.rows.length ? (
        <ListSkeleton label="Reading chats" rows={3} />
      ) : !listed.length && !chats.hasMore ? (
        <p className="project-empty">
          No chats yet. Start one above, or move chats here from their menu.
        </p>
      ) : (
        <ul className="project-chat-list">
          {shown.map((row) => {
            const now = boardState(row);
            const leads = row.id === coordinator;
            // A chat that keeps going shows its run's state, time and tokens (5.6 K4).
            const run = row.keep_going;
            const waitsForFolder = now === 'working' && row.folder_wait;
            const runState =
              run && !waitsForFolder
                ? run.status === 'waiting_approval'
                  ? {
                      tone: 'warning' as const,
                      label: CHAT_STATE_WORDS.waiting,
                      pulse: false,
                    }
                  : keepGoingState(run, now === 'working', run.resting)
                : null;
            const usage = run
              ? keepGoingUsage(
                  {
                    status: run.status,
                    tokens_used: run.tokens_used ?? 0,
                    started_at: run.started_at ?? '',
                  },
                  null,
                  new Date(),
                ).join(' · ')
              : '';
            return (
              <li key={row.id} data-coordinator={leads || undefined}>
                <Link
                  className="project-chat"
                  to={`/conversations/${encodeURIComponent(row.id)}`}
                >
                  {leads ? (
                    <Network size={glyph} aria-hidden />
                  ) : (
                    <ConversationGlyph row={row} size={glyph} />
                  )}
                  <span className="project-chat-title">
                    {row.title}
                    {leads ? (
                      <span className="project-chat-meta">
                        {waiting.words || usage || 'Runs the other chats'}
                      </span>
                    ) : (
                      usage && (
                        <span className="project-chat-meta">{usage}</span>
                      )
                    )}
                  </span>
                  {runState ? (
                    <StatusDot
                      className="agent-status"
                      tone={runState.tone}
                      pulse={runState.pulse}
                      label={runState.label}
                      showLabel
                    />
                  ) : now ? (
                    <AgentStatus
                      state={now}
                      label={
                        waitsForFolder ? FOLDER_WAIT : CHAT_STATE_WORDS[now]
                      }
                    />
                  ) : (
                    <>
                      {row.last_turn && (
                        <AgentStatus
                          state={row.last_turn}
                          label={CHAT_STATE_WORDS[row.last_turn]}
                        />
                      )}
                      <time
                        dateTime={row.updated_at}
                        title={absoluteTime(row.updated_at)}
                      >
                        {shortTime(row.updated_at)}
                      </time>
                    </>
                  )}
                </Link>
                {leads && waiting.words && (
                  <IconButton
                    size="sm"
                    className="project-chat-live"
                    label="Continue now"
                    onClick={() => void waiting.go(row)}
                  >
                    <Play size={14} aria-hidden />
                  </IconButton>
                )}
                {(now || keepsGoing(row)) && (
                  <IconButton
                    size="sm"
                    className="project-chat-live"
                    label={`Stop ${row.title}`}
                    onClick={() => void stop(row)}
                  >
                    <CircleStop size={15} aria-hidden />
                  </IconButton>
                )}
                <Menu
                  label={`Actions for ${row.title}`}
                  iconOnly
                  variant="ghost"
                  actions={[
                    {
                      label: 'Move to project…',
                      icon: <FolderInput size={15} aria-hidden />,
                      onSelect: (opener) =>
                        actions.moveChats(
                          [
                            {
                              id: row.id,
                              title: row.title,
                              project_id: project.id,
                            },
                          ],
                          opener,
                          chats.reload,
                        ),
                    },
                  ]}
                >
                  <MoreHorizontal size={16} aria-hidden />
                </Menu>
              </li>
            );
          })}
        </ul>
      )}
      {filter.trim() && (
        <button
          type="button"
          className="project-text-action"
          onClick={() => searchMessages(filter.trim())}
        >
          Search messages for &ldquo;{filter.trim()}&rdquo;
          <ChevronRight size={14} aria-hidden />
        </button>
      )}
      {chats.hasMore && (
        <Button variant="ghost" disabled={chats.loading} onClick={chats.more}>
          Show more
        </Button>
      )}
    </section>
  );
}

/** A chat whose Keep going run is going: working, resting, or waiting for an approval. */
function keepsGoing(row: ConversationView) {
  const status = row.keep_going?.status;
  return status === 'active' || status === 'waiting_approval';
}

/** What a chat on the board is doing: working, waiting for the person, or nothing to show. */
function boardState(row: ConversationView): AgentState | null {
  // A reply being written is in generation_state, as the sidebar reads it;
  // agent work is in activity_state.
  const live = (row.generation_state ?? []).filter((item) => !item.quiesced);
  if (
    live.some((item) => item.status === 'waiting_approval') ||
    row.activity_state === 'attention'
  )
    return 'waiting';
  if (
    live.some(
      (item) => item.status === 'running' || item.status === 'stopping',
    ) ||
    row.activity_state === 'active'
  )
    return 'working';
  return null;
}

/** Results that came back to the coordinator while Row-Bot was closed, and Continue now (P10). */
function useWaitingResults(coordinator: string) {
  const { controller } = useRuntime();
  const { notify } = useOverlay();
  const [count, setCount] = useState({ results: 0, messages: 0 });
  const [readAt, setReadAt] = useState(0);
  useLiveUpdate(['links', 'conversations'], () => setReadAt(Date.now()));
  useEffect(() => {
    if (!coordinator) return;
    const abort = new AbortController();
    controller.conversationLinks(coordinator, abort.signal).then(
      (page) => {
        if (page && !abort.signal.aborted)
          setCount({
            results: page.results ?? 0,
            messages: page.messages ?? 0,
          });
      },
      () => undefined,
    );
    return () => abort.abort();
  }, [controller, coordinator, readAt]);
  const total = coordinator ? count.results + count.messages : 0;
  const noun = count.messages ? 'message' : 'result';
  return {
    words: total ? `${total} ${noun}${total === 1 ? '' : 's'} waiting` : '',
    go: async (row: ConversationView) => {
      try {
        await controller.intent(
          row.id,
          'conversation.link.continue',
          {},
          row.revision,
        );
        setReadAt(Date.now());
      } catch (cause) {
        notify(clientError(cause).message, 'warning');
      }
    },
  };
}

/** The project's instructions: every chat in it follows them. Edited in place. */
function Instructions({ project }: { project: ProjectView }) {
  const { controller } = useRuntime();
  const projects = useProjects();
  const headingId = useId();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(project.instructions ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const save = async () => {
    setSaving(true);
    setError('');
    try {
      await controller.updateProject(project.id, {
        expected_revision: project.revision,
        instructions: text.trim(),
      });
      await projects.refresh();
      setEditing(false);
    } catch (cause) {
      setError(clientError(cause).message);
    }
    setSaving(false);
  };
  return (
    <section className="project-card" aria-labelledby={headingId}>
      <div className="project-section-head">
        <h2 id={headingId}>Instructions</h2>
        {!editing && (
          <IconButton
            size="sm"
            label="Edit instructions"
            onClick={() => {
              setText(project.instructions ?? '');
              setEditing(true);
            }}
          >
            <Pencil size={14} aria-hidden />
          </IconButton>
        )}
      </div>
      {editing ? (
        <form
          className="project-instructions-form"
          onSubmit={(event) => {
            event.preventDefault();
            void save();
          }}
        >
          <textarea
            className="input"
            aria-labelledby={headingId}
            value={text}
            maxLength={8000}
            rows={8}
            autoFocus
            placeholder="Answer in British English. Keep answers short."
            onChange={(event) => setText(event.target.value)}
          />
          <small className="project-count">{text.length} / 8,000</small>
          {error && (
            <p className="project-error" role="alert">
              {error}
            </p>
          )}
          <div className="button-row">
            <Button type="button" onClick={() => setEditing(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={saving}>
              Save
            </Button>
          </div>
        </form>
      ) : project.instructions ? (
        <p className="project-instructions">{project.instructions}</p>
      ) : (
        <>
          <p className="project-empty">
            What every chat in this project should know or follow.
          </p>
          {/* An empty project's one obvious next step, besides the pencil. */}
          <button
            type="button"
            className="project-text-action"
            onClick={() => {
              setText('');
              setEditing(true);
            }}
          >
            Add instructions
          </button>
        </>
      )}
    </section>
  );
}
