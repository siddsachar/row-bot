import {
  useId,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import { useNavigate } from 'react-router-dom';
import { Check, FolderMinus, Plus } from 'lucide-react';
import type { ProjectView } from '../../api/types';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { useDialogFooter } from '../../ui/dialog-footer';
import { usePhone } from '../../ui/on-your-computer';
import { useOverlay } from '../../ui/overlays';
import { Button, Field, Input } from '../../ui/primitives';
import {
  PROJECT_COLOURS,
  PROJECT_ICONS,
  ProjectMark,
  type ProjectColour,
} from './ProjectMark';
import { projectsStore, useProjects } from './projects-store';

/** A chat Move to project can move: its id, its title (for the notice) and where it is now. */
export type MovableChat = {
  id: string;
  title: string;
  project_id?: string | null;
};

const plural = (count: number, one: string) =>
  `${count} ${one}${count === 1 ? '' : 's'}`;

/** Make or edit a project: name, a line about it, an icon and a colour. */
function ProjectEditor({
  project,
  onDone,
}: {
  project?: ProjectView;
  onDone: (project: ProjectView) => void;
}) {
  const { controller } = useRuntime();
  const overlay = useOverlay();
  const footer = useDialogFooter(true);
  const formId = useId();
  const [name, setName] = useState(project?.name ?? '');
  const [description, setDescription] = useState(project?.description ?? '');
  const [icon, setIcon] = useState(project?.icon || 'folder');
  const [colour, setColour] = useState<ProjectColour>(project?.colour ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  // The new project's id, kept while its answer is still out: pressed again, it is still one project.
  const [newId] = useState(() => crypto.randomUUID());
  const save = async (event?: FormEvent) => {
    event?.preventDefault();
    if (!name.trim() || saving) return;
    setSaving(true);
    setError('');
    try {
      const fields = {
        name: name.trim(),
        description: description.trim(),
        icon,
        colour,
      };
      let saved = project
        ? await controller.updateProject(project.id, {
            expected_revision: project.revision,
            ...fields,
          })
        : await controller.createProject({ ...fields, project_id: newId });
      // Made by a press whose answer was lost, and changed here since.
      if (
        !project &&
        (saved.name !== fields.name ||
          saved.description !== fields.description ||
          saved.icon !== fields.icon ||
          saved.colour !== fields.colour)
      )
        saved = await controller.updateProject(saved.id, {
          expected_revision: saved.revision,
          ...fields,
        });
      overlay.close();
      onDone(saved);
    } catch (cause) {
      setError(clientError(cause).message);
      setSaving(false);
    }
  };
  const actions = (
    <>
      <Button type="button" onClick={() => overlay.close()}>
        Cancel
      </Button>
      <Button
        type="submit"
        form={formId}
        variant="primary"
        disabled={!name.trim() || saving}
      >
        {project ? 'Save' : 'Create project'}
      </Button>
    </>
  );
  return (
    <form id={formId} className="project-editor" onSubmit={save}>
      <Field label="Name">
        <Input
          value={name}
          maxLength={80}
          autoFocus
          required
          placeholder="Writing"
          onChange={(event) => setName(event.target.value)}
        />
      </Field>
      <Field label="Description" hint="Optional. Shown on the project's page.">
        <Input
          value={description}
          maxLength={200}
          placeholder="Essays, posts and notes"
          onChange={(event) => setDescription(event.target.value)}
        />
      </Field>
      <ChoiceRow
        legend="Icon"
        value={icon}
        onChange={setIcon}
        options={PROJECT_ICONS.map((item) => ({
          id: item.id,
          label: item.label,
          content: <item.icon size={16} aria-hidden />,
        }))}
      />
      <ChoiceRow
        legend="Colour"
        value={colour}
        onChange={(value) => setColour(value as ProjectColour)}
        options={PROJECT_COLOURS.map((item) => ({
          id: item.id,
          label: item.label,
          content: (
            <span
              className="project-swatch"
              data-colour={item.id || undefined}
              aria-hidden
            />
          ),
        }))}
      />
      {error && (
        <p className="project-error" role="alert">
          {error}
        </p>
      )}
      {footer ? (
        createPortal(actions, footer)
      ) : (
        <div className="button-row">{actions}</div>
      )}
    </form>
  );
}

/** One row of choices (a radio group of small square buttons, arrow keys move). */
function ChoiceRow({
  legend,
  value,
  onChange,
  options,
}: {
  legend: string;
  value: string;
  onChange: (value: string) => void;
  options: { id: string; label: string; content: ReactNode }[];
}) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const index = Math.max(
    0,
    options.findIndex((option) => option.id === value),
  );
  const step = (by: number) => {
    const next = (index + by + options.length) % options.length;
    onChange(options[next].id);
    refs.current[next]?.focus();
  };
  return (
    <fieldset className="project-choices">
      <legend>{legend}</legend>
      <div
        role="radiogroup"
        aria-label={legend}
        className="project-choices"
        onKeyDown={(event) => {
          if (event.key === 'ArrowRight' || event.key === 'ArrowDown') {
            event.preventDefault();
            step(1);
          } else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') {
            event.preventDefault();
            step(-1);
          }
        }}
      >
        {options.map((option, at) => (
          <button
            key={option.id || 'none'}
            ref={(node) => {
              refs.current[at] = node;
            }}
            type="button"
            role="radio"
            className="project-choice"
            aria-checked={at === index}
            aria-label={option.label}
            title={option.label}
            tabIndex={at === index ? 0 : -1}
            onClick={() => onChange(option.id)}
          >
            {option.content}
          </button>
        ))}
      </div>
    </fieldset>
  );
}

/** Where to move chats: a project, out of any, or a new one. */
function MoveToProject({
  chats,
  onChoose,
  onNew,
}: {
  chats: MovableChat[];
  onChoose: (project: ProjectView | null) => void;
  onNew: () => void;
}) {
  // Subscribed: the list may still be on its way when the dialog opens.
  const { projects } = useProjects();
  const [filter, setFilter] = useState('');
  const shown = useMemo(() => {
    const words = filter.trim().toLowerCase();
    return projects.filter(
      (project) => !words || project.name.toLowerCase().includes(words),
    );
  }, [projects, filter]);
  const current = new Set(chats.map((chat) => chat.project_id || ''));
  const only = current.size === 1 ? [...current][0] : null;
  const searching = projects.length > 6;
  // The dialog opens on the first choice (or the search), never on its ×.
  const first = shown.find((project) => project.id !== only)?.id;
  const removable = [...current].some(Boolean);
  // On a phone, each project is a full-width row, as in the phone's other sheets.
  const phone = usePhone();
  return (
    <div className={`project-move${phone ? ' is-phone' : ''}`}>
      {searching && (
        <Input
          aria-label="Find a project"
          placeholder="Find a project"
          value={filter}
          data-initial-focus=""
          onChange={(event) => setFilter(event.target.value)}
        />
      )}
      <ul aria-label="Projects">
        {shown.map((project) => (
          <li key={project.id}>
            <button
              type="button"
              className="project-move-option"
              aria-current={only === project.id ? 'true' : undefined}
              disabled={only === project.id}
              data-initial-focus={
                !searching && project.id === first ? '' : undefined
              }
              onClick={() => onChoose(project)}
            >
              <ProjectMark project={project} />
              <span>{project.name}</span>
              {only === project.id && (
                <span className="project-move-current">
                  <Check size={14} aria-hidden /> Here now
                </span>
              )}
            </button>
          </li>
        ))}
        {removable && (
          <li>
            <button
              type="button"
              className="project-move-option"
              data-initial-focus={!searching && !first ? '' : undefined}
              onClick={() => onChoose(null)}
            >
              <FolderMinus size={15} aria-hidden />
              <span>Remove from project</span>
            </button>
          </li>
        )}
        <li>
          <button
            type="button"
            className="project-move-option"
            data-initial-focus={
              !searching && !first && !removable ? '' : undefined
            }
            onClick={onNew}
          >
            <Plus size={15} aria-hidden />
            <span>New project…</span>
          </button>
        </li>
      </ul>
    </div>
  );
}

/** Delete a project: its chats move out and stay (chosen), or go with it. Undo either way. */
function DeleteProject({
  project,
  onDelete,
}: {
  project: ProjectView;
  /** Says why when nothing was deleted. */
  onDelete: (deleteChats: boolean) => Promise<string>;
}) {
  const overlay = useOverlay();
  const footer = useDialogFooter(true);
  const [deleteChats, setDeleteChats] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const name = useId();
  const single = project.chat_count === 1;
  const chats = single ? 'chat' : plural(project.chat_count, 'chat');
  const run = async () => {
    setBusy(true);
    setError('');
    try {
      const problem = await onDelete(deleteChats);
      if (!problem) return;
      setError(problem);
      setBusy(false);
    } catch (cause) {
      setError(clientError(cause).message);
      setBusy(false);
    }
  };
  const actions = (
    <>
      <Button type="button" onClick={() => overlay.close()}>
        Cancel
      </Button>
      <Button
        type="button"
        variant="danger"
        disabled={busy}
        onClick={() => void run()}
      >
        {busy && deleteChats
          ? 'Stopping its chats and deleting…'
          : 'Delete project'}
      </Button>
    </>
  );
  return (
    <div className="project-editor">
      {project.chat_count > 0 && (
        <fieldset
          className="project-delete-choices"
          aria-label={`What happens to its ${chats}`}
        >
          <label>
            <input
              type="radio"
              name={name}
              checked={!deleteChats}
              onChange={() => setDeleteChats(false)}
            />
            <span>
              {single
                ? 'Move the chat out and keep it'
                : 'Move the chats out and keep them'}
              <small>
                Its {chats} {single ? 'stays' : 'stay'} in your chat list.
              </small>
            </span>
          </label>
          <label>
            <input
              type="radio"
              name={name}
              checked={deleteChats}
              onChange={() => setDeleteChats(true)}
            />
            <span>
              {single ? 'Delete the chat too' : 'Delete the chats too'}
              <small>
                Its {chats} {single ? 'is' : 'are'} deleted with it.
              </small>
            </span>
          </label>
        </fieldset>
      )}
      {error && (
        <p className="project-error" role="alert">
          {error}
        </p>
      )}
      {footer ? (
        createPortal(actions, footer)
      ) : (
        <div className="button-row">{actions}</div>
      )}
    </div>
  );
}

/**
 * What can be done to projects from anywhere in the window: make, edit,
 * archive and delete one, and move chats in and out. Each change is
 * announced with Undo where it can be taken back.
 */
export function useProjectActions() {
  const { controller } = useRuntime();
  const overlay = useOverlay();
  const navigate = useNavigate();
  const store = projectsStore(controller);
  const failed = (cause: unknown) =>
    overlay.notify(clientError(cause).message, 'warning');

  const moveNow = async (
    chats: MovableChat[],
    project: ProjectView | null,
    onMoved?: () => void,
  ) => {
    const target = project?.id ?? '';
    // The server says where each chat was: a row dragged, or a dialog opened,
    // before the lists were read again still shows the project it left.
    let was: Record<string, string>;
    try {
      ({ was } = await controller.moveToProject(
        chats.map((chat) => chat.id),
        target,
      ));
    } catch (cause) {
      failed(cause);
      return;
    }
    void store.refresh();
    onMoved?.();
    const found = chats.filter((chat) => chat.id in was);
    const moved = found.filter((chat) => was[chat.id] !== target);
    const one = (chat: MovableChat) => `'${chat.title}'`;
    if (!found.length) {
      overlay.notify(
        chats.length === 1
          ? `${one(chats[0])} is no longer here.`
          : 'Those chats are no longer here.',
        'warning',
      );
      return;
    }
    if (!moved.length) {
      const which =
        found.length === 1
          ? `${one(found[0])} is`
          : `Those ${plural(found.length, 'chat')} are`;
      overlay.notify(
        project
          ? `${which} already in ${project.name}.`
          : `${which} not in a project.`,
      );
      return;
    }
    const before = new Map<string, string[]>();
    for (const { id } of moved)
      before.set(was[id], [...(before.get(was[id]) ?? []), id]);
    const what =
      moved.length === 1 ? one(moved[0]) : plural(moved.length, 'chat');
    overlay.notify(
      project
        ? `Moved ${what} to ${project.name}.`
        : `Moved ${what} out of ${moved.length === 1 ? 'its' : 'their'} project.`,
      undefined,
      {
        label: 'Undo',
        title: 'Undo the move',
        onAction: () => {
          void store
            .inTurn(() =>
              Promise.all(
                [...before].map(([from, back]) =>
                  controller.moveToProject(back, from),
                ),
              ),
            )
            .then(() => {
              void store.refresh();
              onMoved?.();
            }, failed);
        },
      },
    );
  };
  const moveTo = (
    chats: MovableChat[],
    project: ProjectView | null,
    onMoved?: () => void,
  ) => store.inTurn(() => moveNow(chats, project, onMoved));

  const newProject = (
    opener?: HTMLElement | null,
    then?: (project: ProjectView) => void,
  ) =>
    overlay.open({
      title: 'New project',
      description:
        'A place for related chats. New chats in it start with its settings.',
      kind: 'dialog',
      returnFocusTo: opener,
      content: (
        <ProjectEditor
          onDone={(project) => {
            void store.refresh();
            if (then) then(project);
            else navigate(`/projects/${encodeURIComponent(project.id)}`);
          }}
        />
      ),
    });

  const editProject = (project: ProjectView, opener?: HTMLElement | null) =>
    overlay.open({
      title: 'Edit project',
      description: 'Its name, a line about it, an icon and a colour.',
      kind: 'dialog',
      returnFocusTo: opener,
      content: (
        <ProjectEditor project={project} onDone={() => void store.refresh()} />
      ),
    });

  const moveChats = (
    chats: MovableChat[],
    opener?: HTMLElement | null,
    onMoved?: () => void,
  ) => {
    overlay.open({
      title:
        chats.length === 1
          ? `Move '${chats[0].title}' to a project`
          : `Move ${plural(chats.length, 'chat')} to a project`,
      description: 'Chats keep everything when they move.',
      kind: 'dialog',
      footer: false,
      returnFocusTo: opener,
      content: (
        <MoveToProject
          chats={chats}
          onChoose={(project) => {
            overlay.close();
            void moveTo(chats, project, onMoved);
          }}
          onNew={() =>
            newProject(
              opener,
              (project) => void moveTo(chats, project, onMoved),
            )
          }
        />
      ),
    });
  };

  /** Start a chat in a project chosen here (5.6 P10): New chat's ▾ and a phone's Chats ⋯. */
  const newChatIn = (
    start: (projectId: string) => void,
    opener?: HTMLElement | null,
  ) =>
    overlay.open({
      title: 'New chat in a project',
      description:
        "It follows the project's instructions and starts with its settings.",
      kind: 'dialog',
      footer: false,
      returnFocusTo: opener,
      content: (
        <MoveToProject
          chats={[]}
          onChoose={(project) => {
            overlay.close();
            if (project) start(project.id);
          }}
          onNew={() => newProject(opener, (project) => start(project.id))}
        />
      ),
    });

  const setArchived = async (project: ProjectView, archived: boolean) => {
    let saved: ProjectView;
    try {
      saved = await controller.updateProject(project.id, {
        expected_revision: project.revision,
        archived,
      });
    } catch (cause) {
      failed(cause);
      return;
    }
    void store.refresh();
    overlay.notify(
      archived ? `Archived '${project.name}'.` : `Restored '${project.name}'.`,
      undefined,
      archived
        ? {
            label: 'Undo',
            title: 'Undo archiving',
            onAction: () => {
              void controller
                .updateProject(project.id, {
                  expected_revision: saved.revision,
                  archived: false,
                })
                .then(() => void store.refresh(), failed);
            },
          }
        : undefined,
    );
  };

  const deleteProject = (
    project: ProjectView,
    opener?: HTMLElement | null,
    onDeleted?: () => void,
  ) =>
    overlay.open({
      title: `Delete '${project.name}'?`,
      // Its chats are the choice below; this is what happens to the rest.
      description: [
        project.chat_count > 0 ? '' : 'It holds no chats.',
        project.instructions ? 'Its instructions go with it.' : '',
        'Its documents stay in Knowledge, and what Row-Bot learned here becomes general memory.',
      ]
        .filter(Boolean)
        .join(' '),
      kind: 'dialog',
      returnFocusTo: opener,
      content: (
        <DeleteProject
          project={project}
          onDelete={async (deleteChats) => {
            const result = await controller.deleteProject(
              project.id,
              deleteChats,
            );
            if (result.blocked_chats)
              return `Nothing was deleted: ${plural(result.blocked_chats, 'chat')} ${result.blocked_chats === 1 ? 'has' : 'have'} not stopped working. Stop ${result.blocked_chats === 1 ? 'it' : 'them'}, then delete again.`;
            overlay.close();
            void store.refresh();
            onDeleted?.();
            overlay.notify(`Deleted '${project.name}'.`, undefined, {
              label: 'Undo',
              title: 'Undo the delete',
              onAction: () => {
                void controller
                  .restoreProject(project.id)
                  .then(() => void store.refresh(), failed);
              },
            });
            return '';
          }}
        />
      ),
    });

  /** A chat's own model, agent, approval level and code folder become what new chats in its project start with. */
  const adoptChatSettings = async (
    project: ProjectView,
    conversation: string,
  ) => {
    let saved: ProjectView;
    try {
      saved = await controller.updateProject(project.id, {
        expected_revision: project.revision,
        defaults_from_conversation: conversation,
      });
    } catch (cause) {
      failed(cause);
      return;
    }
    void store.refresh();
    overlay.notify(
      `New chats in '${project.name}' start with this chat's settings.`,
      undefined,
      {
        label: 'Undo',
        title: 'Undo the change',
        onAction: () => {
          void controller
            .updateProject(project.id, {
              expected_revision: saved.revision,
              defaults: project.defaults,
            })
            .then(() => void store.refresh(), failed);
        },
      },
    );
  };

  return {
    newProject,
    editProject,
    moveChats,
    moveTo,
    newChatIn,
    adoptChatSettings,
    archiveProject: (project: ProjectView) => setArchived(project, true),
    unarchiveProject: (project: ProjectView) => setArchived(project, false),
    deleteProject,
  };
}
