import { useEffect, useId, useState, type DragEvent } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { ChevronDown, ChevronRight, Plus, SquarePen } from 'lucide-react';
import type { ConversationView, ProjectView } from '../../api/types';
import { useBackgroundReady } from '../../shell-settled';
import { Button, IconButton } from '../../ui/primitives';
import { ProjectMark } from './ProjectMark';
import { useProjectActions, type MovableChat } from './project-actions';
import { useProjects } from './projects-store';

const OPEN_KEY = 'row-bot.sidebar-projects.v1';
/** How many rows the section showed last, so it keeps its place while it reads. */
const ROWS_KEY = 'row-bot.sidebar-projects-rows.v1';
const SHOWN = 5;
/** What a chat row carries when dragged onto a project. */
const CHAT_DRAG = 'application/x-row-bot-chat';

function readOpen(): boolean {
  try {
    return localStorage.getItem(OPEN_KEY) !== 'collapsed';
  } catch {
    return true;
  }
}

/** Its rows and whether All projects showed; one row (New project) at first. */
function readShape(): { rows: number; all: boolean } {
  try {
    const shape = /^([1-5])(\+?)$/.exec(localStorage.getItem(ROWS_KEY) ?? '');
    if (shape) return { rows: Number(shape[1]), all: shape[2] === '+' };
  } catch {
    /* Then as a new window. */
  }
  return { rows: 1, all: false };
}

/** Lets a sidebar chat row be dragged onto a project. */
export function chatDragProps(conversation: ConversationView) {
  return {
    draggable: true,
    onDragStart: (event: DragEvent<HTMLElement>) => {
      const chat: MovableChat = {
        id: conversation.id,
        title: conversation.title || 'Untitled conversation',
        project_id: conversation.project_id ?? null,
      };
      event.dataTransfer.setData(CHAT_DRAG, JSON.stringify(chat));
      event.dataTransfer.effectAllowed = 'move';
    },
  };
}

function draggedChat(event: DragEvent): MovableChat | null {
  try {
    const chat = JSON.parse(event.dataTransfer.getData(CHAT_DRAG)) as unknown;
    return chat && typeof chat === 'object' && 'id' in chat
      ? (chat as MovableChat)
      : null;
  } catch {
    return null;
  }
}

/**
 * The sidebar's Projects (5.6): the five used most recently, each a place to
 * drop a chat, then All projects. Folds away like Agents.
 */
export default function NavProjects({
  onOpen,
  onNewChat,
}: {
  /** Called after a project opens (a phone's drawer closes). */
  onOpen?: (path: string) => void;
  /** Start a chat in this project (5.6 P10): each row's New chat. */
  onNewChat?: (projectId: string) => void;
}) {
  const projects = useProjects(useBackgroundReady());
  const actions = useProjectActions();
  const location = useLocation();
  const id = useId();
  const [open, setOpenState] = useState(readOpen);
  const [dropOn, setDropOn] = useState<string | null>(null);
  const toggle = () => {
    setOpenState(!open);
    try {
      localStorage.setItem(OPEN_KEY, open ? 'collapsed' : 'open');
    } catch {
      /* It still folds for this session. */
    }
  };
  const shown = projects.projects.slice(0, SHOWN);
  // All projects is the way to every project, archived ones too, so it shows
  // whenever there is one.
  const more = projects.projects.length + projects.archived.length > 0;
  const shape = `${Math.max(1, shown.length)}${more ? '+' : ''}`;
  useEffect(() => {
    if (!projects.loaded || projects.failed) return;
    try {
      localStorage.setItem(ROWS_KEY, shape);
    } catch {
      /* The next window starts from one row. */
    }
  }, [projects.loaded, projects.failed, shape]);
  if (projects.failed) return null;
  const heading = (
    <Button
      id={`${id}-heading`}
      className="nav-heading"
      variant="ghost"
      aria-expanded={open}
      aria-controls={id}
      onClick={toggle}
    >
      {open ? (
        <ChevronDown size={14} aria-hidden />
      ) : (
        <ChevronRight size={14} aria-hidden />
      )}
      Projects
    </Button>
  );
  // The list reads after the first screen; until then the section holds the
  // rows it showed last, so the chats under it never jump as a hand reaches
  // for one.
  if (!projects.loaded) {
    const last = readShape();
    return (
      <section
        className="nav-projects"
        aria-labelledby={`${id}-heading`}
        aria-busy="true"
      >
        <div className="nav-section-header">{heading}</div>
        <div id={id} className="nav-projects-body" hidden={!open}>
          {open && (
            <div className="nav-projects-pending" aria-hidden>
              {Array.from({ length: last.rows }, (_, row) => (
                <span key={row} className="button ghost nav-row nav-project">
                  <span className="skeleton skeleton-line" />
                </span>
              ))}
              {last.all && (
                <span className="button ghost nav-all-agents nav-all-projects">
                  <span className="skeleton skeleton-line" />
                </span>
              )}
            </div>
          )}
        </div>
      </section>
    );
  }
  const dropProps = (project: ProjectView) => ({
    onDragOver: (event: DragEvent) => {
      if (!event.dataTransfer.types.includes(CHAT_DRAG)) return;
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      setDropOn(project.id);
    },
    onDragLeave: () => setDropOn((on) => (on === project.id ? null : on)),
    onDrop: (event: DragEvent) => {
      event.preventDefault();
      setDropOn(null);
      const chat = draggedChat(event);
      if (chat) void actions.moveTo([chat], project);
    },
  });
  return (
    <section className="nav-projects" aria-labelledby={`${id}-heading`}>
      <div className="nav-section-header">
        {heading}
        {open && shown.length > 0 && (
          <IconButton
            size="sm"
            className="nav-project-new"
            label="New project"
            onClick={(event) => actions.newProject(event.currentTarget)}
          >
            <Plus size={14} aria-hidden />
          </IconButton>
        )}
      </div>
      <div id={id} className="nav-projects-body" hidden={!open}>
        {open && (
          <>
            {shown.length > 0 ? (
              <ul className="nav-project-list" aria-label="Recent projects">
                {shown.map((project) => {
                  const path = `/projects/${encodeURIComponent(project.id)}`;
                  return (
                    <li key={project.id} className="nav-project-item">
                      <Link
                        className="button ghost nav-row nav-project"
                        to={path}
                        data-drop={dropOn === project.id ? 'over' : undefined}
                        aria-current={
                          location.pathname === path ? 'page' : undefined
                        }
                        onClick={() => onOpen?.(path)}
                        {...dropProps(project)}
                      >
                        <ProjectMark project={project} size={15} />
                        <span className="nav-row-label">{project.name}</span>
                      </Link>
                      {onNewChat && (
                        <IconButton
                          size="sm"
                          className="nav-project-new-chat"
                          label={`New chat in ${project.name}`}
                          onClick={() => {
                            onOpen?.('');
                            onNewChat(project.id);
                          }}
                        >
                          <SquarePen size={14} aria-hidden />
                        </IconButton>
                      )}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <Button
                variant="ghost"
                className="nav-row nav-project"
                onClick={(event) => actions.newProject(event.currentTarget)}
              >
                <Plus size={15} aria-hidden />
                <span className="nav-row-label">New project</span>
              </Button>
            )}
            {more && (
              <Link
                className="button ghost nav-all-agents nav-all-projects"
                to="/projects"
                aria-current={
                  location.pathname === '/projects' ? 'page' : undefined
                }
                onClick={() => onOpen?.('/projects')}
              >
                All projects
                <ChevronRight size={14} aria-hidden />
              </Link>
            )}
          </>
        )}
      </div>
    </section>
  );
}
