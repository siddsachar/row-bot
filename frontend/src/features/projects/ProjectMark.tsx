import {
  BookOpen,
  Briefcase,
  Code2,
  FlaskConical,
  Folder,
  GraduationCap,
  Heart,
  Home,
  Music,
  PenLine,
  Plane,
  Sprout,
  type LucideIcon,
} from 'lucide-react';
import type { ProjectView } from '../../api/types';
import './projects.css';

export type ProjectColour = NonNullable<ProjectView['colour']>;

/** The icons a project can show (its `icon`), in the order the editor offers them. */
export const PROJECT_ICONS: { id: string; label: string; icon: LucideIcon }[] =
  [
    { id: 'folder', label: 'Folder', icon: Folder },
    { id: 'pen', label: 'Writing', icon: PenLine },
    { id: 'book', label: 'Reading', icon: BookOpen },
    { id: 'briefcase', label: 'Work', icon: Briefcase },
    { id: 'code', label: 'Code', icon: Code2 },
    { id: 'flask', label: 'Research', icon: FlaskConical },
    { id: 'graduation', label: 'Study', icon: GraduationCap },
    { id: 'home', label: 'Home', icon: Home },
    { id: 'sprout', label: 'Garden', icon: Sprout },
    { id: 'plane', label: 'Travel', icon: Plane },
    { id: 'music', label: 'Music', icon: Music },
    { id: 'heart', label: 'Health', icon: Heart },
  ];

/** The colours a project can have; '' is the plain one. */
export const PROJECT_COLOURS: { id: ProjectColour; label: string }[] = [
  { id: '', label: 'Plain' },
  { id: 'slate', label: 'Slate' },
  { id: 'red', label: 'Red' },
  { id: 'orange', label: 'Orange' },
  { id: 'amber', label: 'Amber' },
  { id: 'green', label: 'Green' },
  { id: 'teal', label: 'Teal' },
  { id: 'blue', label: 'Blue' },
  { id: 'indigo', label: 'Indigo' },
  { id: 'violet', label: 'Violet' },
  { id: 'pink', label: 'Pink' },
];

export function projectIcon(id: string | undefined): LucideIcon {
  return PROJECT_ICONS.find((item) => item.id === id)?.icon ?? Folder;
}

/** A project's icon in its colour (decorative: the name beside it says which). */
export function ProjectMark({
  project,
  size = 15,
}: {
  project: Pick<ProjectView, 'icon' | 'colour'>;
  size?: number;
}) {
  const Icon = projectIcon(project.icon);
  return (
    <span
      className="project-mark"
      data-colour={project.colour || undefined}
      aria-hidden
    >
      <Icon size={size} />
    </span>
  );
}

/** A small dot in the project's colour, for a chat row. */
export function ProjectDot({ colour }: { colour?: string }) {
  return (
    <span
      className="project-dot"
      data-colour={colour || undefined}
      aria-hidden
    />
  );
}
