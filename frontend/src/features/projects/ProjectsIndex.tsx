import { Link } from 'react-router-dom';
import {
  ArchiveRestore,
  MoreHorizontal,
  Pencil,
  Plus,
  Trash2,
} from 'lucide-react';
import type { ProjectView } from '../../api/types';
import {
  Button,
  Disclosure,
  EmptyState,
  IconButton,
  ListSkeleton,
  Menu,
} from '../../ui/primitives';
import { usePhone } from '../../ui/on-your-computer';
import { PhonePlace, PhonePlaceActions } from '../shell/PhonePlace';
import { PhoneBack } from './PhoneProjects';
import { ProjectMark } from './ProjectMark';
import { useProjectActions } from './project-actions';
import { useProjects } from './projects-store';
import { shortTime } from '../shell/conversation-groups';

const chats = (count: number) =>
  count ? `${count} chat${count === 1 ? '' : 's'}` : 'No chats';

/** Every project, most recently used first; archived ones folded away below. */
export default function ProjectsIndex() {
  const phone = usePhone();
  const projects = useProjects();
  const actions = useProjectActions();
  const create = (
    <Button
      variant="primary"
      onClick={(event) => actions.newProject(event.currentTarget)}
    >
      <Plus size={15} aria-hidden /> New project
    </Button>
  );
  return (
    <div className="library-page projects-index">
      {phone ? (
        <>
          <PhonePlace back={<PhoneBack to="/library" />}>
            <h1>Projects</h1>
          </PhonePlace>
          {projects.projects.length > 0 && (
            <PhonePlaceActions>
              <IconButton
                size="sm"
                label="New project"
                onClick={(event) => actions.newProject(event.currentTarget)}
              >
                <Plus size={20} aria-hidden />
              </IconButton>
            </PhonePlaceActions>
          )}
        </>
      ) : (
        <header className="library-header">
          <h1>Projects</h1>
          {projects.projects.length > 0 && create}
        </header>
      )}
      {!projects.loaded ? (
        <ListSkeleton label="Reading projects" rows={4} />
      ) : !projects.projects.length && !projects.archived.length ? (
        <EmptyState title="No projects yet" action={create}>
          A project keeps related chats together, with instructions every chat
          in it follows.
        </EmptyState>
      ) : (
        <>
          {projects.projects.length > 0 ? (
            <ProjectRows label="Projects" items={projects.projects} />
          ) : (
            <p className="project-empty">Every project is archived.</p>
          )}
          {projects.archived.length > 0 && (
            <Disclosure
              className="projects-archived"
              summary="Archived"
              meta={String(projects.archived.length)}
            >
              <ProjectRows
                label="Archived projects"
                items={projects.archived}
                archived
              />
            </Disclosure>
          )}
        </>
      )}
    </div>
  );
}

function ProjectRows({
  label,
  items,
  archived = false,
}: {
  label: string;
  items: ProjectView[];
  archived?: boolean;
}) {
  const phone = usePhone();
  const actions = useProjectActions();
  return (
    <ul className="project-chat-list projects-list" aria-label={label}>
      {items.map((project) => (
        <li key={project.id}>
          <Link
            className="project-chat"
            to={`/projects/${encodeURIComponent(project.id)}`}
          >
            <ProjectMark project={project} size={phone ? 18 : 17} />
            <span className="project-row-text">
              <span className="project-chat-title">{project.name}</span>
              {project.description && (
                <span className="project-row-description">
                  {project.description}
                </span>
              )}
            </span>
            <span className="project-row-meta">
              {chats(project.chat_count)}
              {project.last_used_at && (
                <>
                  {' · '}
                  <time dateTime={project.last_used_at}>
                    {shortTime(project.last_used_at)}
                  </time>
                </>
              )}
            </span>
          </Link>
          <Menu
            label={`Actions for ${project.name}`}
            iconOnly
            variant="ghost"
            actions={[
              {
                label: 'Edit…',
                icon: <Pencil size={15} aria-hidden />,
                onSelect: (opener) => actions.editProject(project, opener),
              },
              ...(archived
                ? [
                    {
                      label: 'Restore',
                      icon: <ArchiveRestore size={15} aria-hidden />,
                      onSelect: () => void actions.unarchiveProject(project),
                    },
                  ]
                : []),
              {
                label: 'Delete…',
                danger: true,
                icon: <Trash2 size={15} aria-hidden />,
                onSelect: (opener) => actions.deleteProject(project, opener),
              },
            ]}
          >
            <MoreHorizontal size={16} aria-hidden />
          </Menu>
        </li>
      ))}
    </ul>
  );
}
