import { FolderMinus } from 'lucide-react';
import { useOptionalRuntime } from '../../runtime';
import { Menu, type MenuAction } from '../../ui/primitives';
import { ProjectMark } from './ProjectMark';
import { useProjects } from './projects-store';

/**
 * Which project something belongs to, chosen from the app's projects (a
 * workflow's, 5.6 P7). Hidden while there are no projects and none is chosen,
 * so nobody without projects sees it. An archived project it is already in
 * stays shown and chosen; new choices are the open projects or none.
 */
export function ProjectPicker(props: ProjectPickerProps) {
  // Outside the app (a form rendered on its own) there are no projects to offer.
  return useOptionalRuntime() ? <ProjectMenu {...props} /> : null;
}

type ProjectPickerProps = {
  value: string;
  onChange: (projectId: string) => void;
  label?: string;
  /** What being in a project does here: the trigger's tooltip and description. */
  hint?: string;
};

function ProjectMenu({
  value,
  onChange,
  label = 'Project',
  hint,
}: ProjectPickerProps) {
  const { projects, archived, loaded } = useProjects();
  const current =
    projects.find((project) => project.id === value) ??
    archived.find((project) => project.id === value);
  if (!loaded || (!value && !projects.length)) return null;
  const name = current?.name ?? 'No project';
  const actions: MenuAction[] = [
    ...(current?.archived
      ? [
          {
            label: current.name,
            description: 'Archived',
            icon: <ProjectMark project={current} size={14} />,
            selected: true,
            onSelect: () => undefined,
          },
        ]
      : []),
    ...projects.map((project) => ({
      label: project.name,
      icon: <ProjectMark project={project} size={14} />,
      selected: project.id === value,
      onSelect: () => onChange(project.id),
    })),
    {
      label: 'No project',
      icon: <FolderMinus size={14} />,
      selected: !current,
      separatorBefore: true,
      onSelect: () => onChange(''),
    },
  ];
  return (
    <div className="field project-picker">
      <span className="field-label" aria-hidden>
        {label}
      </span>
      <Menu
        label={`${label}: ${name}`}
        hint={hint}
        className="project-picker-trigger"
        actions={actions}
      >
        {current ? (
          <ProjectMark project={current} size={14} />
        ) : (
          <FolderMinus size={14} aria-hidden />
        )}
        <span className="project-picker-name">{name}</span>
      </Menu>
    </div>
  );
}
