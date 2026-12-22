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
  FolderInput,
  MoreHorizontal,
  Pencil,
  Trash2,
} from 'lucide-react';
import type { ConversationView, ProjectView } from '../../api/types';
import { clientError } from '../../api/errors';
import { useLiveUpdate } from '../../live';
import { useRuntime } from '../../runtime';
import { usePhone } from '../../ui/on-your-computer';
import { absoluteTime } from '../../ui/format';
import {
  Button,
  EmptyState,
  IconButton,
  Input,
  ListSkeleton,
  Menu,
} from '../../ui/primitives';
import { ConversationGlyph } from '../shell/ConversationGlyph';
import { shortTime } from '../shell/conversation-groups';
import { useWorkspaceActions } from '../shell/workspace-actions';
import { ProjectDefaults } from './ProjectDefaults';
import { ProjectMark } from './ProjectMark';
import { useProjectActions } from './project-actions';
import { PhoneBack } from './PhoneProjects';
import { useProjects } from './projects-store';

/**
 * A project's page (5.6): its chats, newest first, a box that starts a new
 * chat in it, and its instructions. Documents and memory join it later.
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
  const chats = useProjectChats(project.id);
  const [first, setFirst] = useState('');
  const start = (event: FormEvent) => {
    event.preventDefault();
    workspace?.newProjectChat?.(project.id, first.trim());
  };
  return (
    <div className="project-page">
      <header className="project-header">
        {phone && <PhoneBack to="/projects" />}
        <ProjectMark project={project} size={22} />
        <div className="project-title">
          <h1>{project.name}</h1>
          {project.description && <p>{project.description}</p>}
        </div>
        <div className="project-header-actions">
          <IconButton
            label="Edit project"
            onClick={(event) =>
              actions.editProject(project, event.currentTarget)
            }
          >
            <Pencil size={16} aria-hidden />
          </IconButton>
          <Menu
            label="Project actions"
            iconOnly
            variant="ghost"
            actions={[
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
            <MoreHorizontal size={16} aria-hidden />
          </Menu>
        </div>
      </header>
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
            placeholder={`New chat in ${project.name}`}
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
          <ProjectDefaults project={project} />
        </aside>
      </div>
    </div>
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
  const headingId = useId();
  const [filter, setFilter] = useState('');
  const shown = useMemo(() => {
    const words = filter.trim().toLowerCase();
    return chats.rows.filter(
      (row) => !words || row.title.toLowerCase().includes(words),
    );
  }, [chats.rows, filter]);
  return (
    <section className="project-chats" aria-labelledby={headingId}>
      <div className="project-section-head">
        <h2 id={headingId}>Chats</h2>
        {chats.rows.length > 8 && (
          <Input
            aria-label={`Find a chat in ${project.name}`}
            placeholder="Find a chat"
            value={filter}
            onChange={(event) => setFilter(event.target.value)}
          />
        )}
      </div>
      {chats.error ? (
        <p className="project-error" role="alert">
          {chats.error}{' '}
          <Button variant="ghost" onClick={chats.reload}>
            Try again
          </Button>
        </p>
      ) : chats.loading && !chats.rows.length ? (
        <ListSkeleton label="Reading chats" rows={3} />
      ) : !chats.rows.length ? (
        <p className="project-empty">
          No chats yet. Start one above, or move chats here from their menu.
        </p>
      ) : (
        <ul className="project-chat-list">
          {shown.map((row) => (
            <li key={row.id}>
              <Link
                className="project-chat"
                to={`/conversations/${encodeURIComponent(row.id)}`}
              >
                <ConversationGlyph row={row} size={14} />
                <span className="project-chat-title">{row.title}</span>
                <time
                  dateTime={row.updated_at}
                  title={absoluteTime(row.updated_at)}
                >
                  {shortTime(row.updated_at)}
                </time>
              </Link>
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
          ))}
        </ul>
      )}
      {chats.hasMore && (
        <Button variant="ghost" disabled={chats.loading} onClick={chats.more}>
          Show more
        </Button>
      )}
    </section>
  );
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
