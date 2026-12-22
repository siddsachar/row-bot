import { Link, useLocation, useNavigate } from 'react-router-dom';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { IconButton } from '../../ui/primitives';
import { ProjectMark } from './ProjectMark';
import { useProjects } from './projects-store';

/** Chats on a phone (5.6): the projects as one row of chips above the list. */
export default function PhoneProjects() {
  const projects = useProjects();
  if (!projects.projects.length && !projects.archived.length) return null;
  return (
    <nav className="phone-projects" aria-label="Projects">
      {projects.projects.map((project) => (
        <Link
          key={project.id}
          className="phone-project-chip"
          to={`/projects/${encodeURIComponent(project.id)}`}
        >
          <ProjectMark project={project} size={14} />
          <span>{project.name}</span>
        </Link>
      ))}
      <Link className="phone-project-chip is-all" to="/projects">
        <span>All projects</span>
        <ChevronRight size={14} aria-hidden />
      </Link>
    </nav>
  );
}

/** A phone's way back from a project's page: where it was opened from, else `to`. */
export function PhoneBack({ to }: { to: string }) {
  const navigate = useNavigate();
  const location = useLocation();
  return (
    <IconButton
      size="sm"
      label="Back"
      className="project-back"
      onClick={() =>
        location.key === 'default'
          ? navigate(to, { replace: true })
          : navigate(-1)
      }
    >
      <ChevronLeft size={20} aria-hidden />
    </IconButton>
  );
}
