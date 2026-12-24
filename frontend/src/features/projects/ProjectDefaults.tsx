import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { ChevronRight, X } from 'lucide-react';
import type { ProjectView } from '../../api/types';
import { clientError } from '../../api/errors';
import { useClientState, useRuntime } from '../../runtime';
import {
  Button,
  Combobox,
  IconButton,
  Select,
  type ComboboxOption,
} from '../../ui/primitives';
import { APPROVAL_LABELS, approvalLevel } from '../shell/approval-levels';
import { favouritesFirst, modelRefName } from '../shell/model-choices';
import { useProjects } from './projects-store';

type DefaultKey =
  'model_ref' | 'agent_profile_id' | 'approval_mode' | 'workspace_id';

/** The levels a new chat can start at: Hands-off is turned on in each chat. */
const STARTING_LEVELS = ['approve', 'auto', 'block'] as const;

type Draft = Omit<Record<DefaultKey, string>, 'approval_mode'> & {
  approval_mode: '' | (typeof STARTING_LEVELS)[number];
};

type Choice = { id: string; name: string };

const ROWS: readonly { key: DefaultKey; label: string; noun: string }[] = [
  { key: 'model_ref', label: 'Model', noun: 'model' },
  { key: 'agent_profile_id', label: 'Agent', noun: 'agent' },
  { key: 'approval_mode', label: 'Approval', noun: 'approval level' },
  { key: 'workspace_id', label: 'Code folder', noun: 'code folder' },
];

function draftOf(project: ProjectView): Draft {
  const level = approvalLevel(project.defaults.approval_mode);
  return {
    model_ref: project.defaults.model_ref ?? '',
    agent_profile_id: project.defaults.agent_profile_id ?? '',
    approval_mode: project.defaults.approval_mode
      ? level === 'full'
        ? 'auto'
        : level
      : '',
    workspace_id: project.defaults.workspace_id ?? '',
  };
}

/**
 * What a new chat in the project starts with (5.6 P3). Chosen here, with the
 * pickers a chat offers (5.6 P10), or copied from a chat in the project ("Use
 * this chat's settings for new chats" in its menu); each can be cleared here.
 * A setting that has gone since says so, and the chat starts without it.
 */
export function ProjectDefaults({ project }: { project: ProjectView }) {
  const { controller } = useRuntime();
  const state = useClientState('handshake');
  const projects = useProjects();
  const headingId = useId();
  const formId = useId();
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState('');
  const changeButton = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(false);
  // Closing the form puts focus back on Change.
  useEffect(() => {
    if (wasEditing.current && !editing) changeButton.current?.focus();
    wasEditing.current = editing;
  }, [editing]);
  const models = state.handshake?.models ?? [];
  const usable = new Set(
    models.filter((model) => model.available).map((model) => model.model_ref),
  );
  const shown = (key: DefaultKey): string => {
    const value = project.defaults[key] ?? '';
    if (key === 'model_ref') {
      const known = models.find((model) => model.model_ref === value);
      const name = known?.label ?? modelRefName(value);
      // As a chat's own model: one that can't run now says so, once the models are known.
      return models.length > 0 && !usable.has(value)
        ? `${name} (not available)`
        : name;
    }
    if (key === 'approval_mode') {
      const level = approvalLevel(value);
      // A new chat never starts Hands-off: it is turned on in each chat.
      return APPROVAL_LABELS[level === 'full' ? 'auto' : level];
    }
    const name =
      key === 'agent_profile_id'
        ? project.default_names?.agent
        : project.default_names?.folder;
    return name || 'No longer available';
  };
  const set = ROWS.filter((row) => project.defaults[row.key]);
  const save = async (defaults: Draft) => {
    setError('');
    try {
      await controller.updateProject(project.id, {
        expected_revision: project.revision,
        // The server reads the provider from the model.
        defaults: {
          ...defaults,
          provider_id: '',
        } satisfies ProjectView['defaults'],
      });
      await projects.refresh();
      return true;
    } catch (cause) {
      setError(clientError(cause).message);
      return false;
    }
  };
  const clear = (key: DefaultKey) =>
    void save({ ...draftOf(project), [key]: '' });
  return (
    <section className="project-card" aria-labelledby={headingId}>
      <div className="project-section-head">
        <h2 id={headingId}>New chats start with</h2>
      </div>
      {editing ? (
        <DefaultsForm
          id={formId}
          project={project}
          onSave={async (draft) => {
            if (await save(draft)) setEditing(false);
          }}
          onCancel={() => {
            setError('');
            setEditing(false);
          }}
        />
      ) : (
        <>
          {set.length ? (
            <dl className="project-defaults">
              {set.map((row) => (
                <div key={row.key} className="project-default">
                  <dt>{row.label}</dt>
                  <dd>{shown(row.key)}</dd>
                  <IconButton
                    size="sm"
                    label={`Clear the default ${row.noun}`}
                    onClick={() => clear(row.key)}
                  >
                    <X size={14} aria-hidden />
                  </IconButton>
                </div>
              ))}
            </dl>
          ) : (
            <p className="project-empty">Your usual settings</p>
          )}
          <button
            ref={changeButton}
            type="button"
            className="project-text-action"
            onClick={() => {
              setError('');
              setEditing(true);
            }}
          >
            Change
            <ChevronRight size={14} aria-hidden />
          </button>
        </>
      )}
      {error && (
        <p className="project-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}

/** The four starting settings, each picked from what a chat offers. */
function DefaultsForm({
  id,
  project,
  onSave,
  onCancel,
}: {
  id: string;
  project: ProjectView;
  onSave: (draft: Draft) => Promise<void>;
  onCancel: () => void;
}) {
  const { controller } = useRuntime();
  const state = useClientState('handshake');
  const fieldId = useId();
  const form = useRef<HTMLFormElement>(null);
  // Opened, the form starts at its first choice.
  useEffect(() => {
    form.current?.querySelector<HTMLElement>('button, input, select')?.focus();
  }, []);
  const [draft, setDraft] = useState<Draft>(() => draftOf(project));
  const [busy, setBusy] = useState(false);
  const [agents, setAgents] = useState<Choice[] | null>(null);
  const [folders, setFolders] = useState<Choice[] | null>(null);
  // The lists a chat picks from: its agents that are on, your code folders.
  useEffect(() => {
    const abort = new AbortController();
    controller.profiles('', undefined, undefined, abort.signal).then(
      (page) =>
        setAgents(
          page.items
            .filter((profile) => profile.enabled)
            .map((profile) => ({ id: profile.id, name: profile.display_name })),
        ),
      () => {
        if (!abort.signal.aborted) setAgents([]);
      },
    );
    void (async () => {
      const found: Choice[] = [];
      let cursor: string | undefined;
      try {
        do {
          const page = await controller.library(
            'workspace',
            cursor,
            abort.signal,
          );
          found.push(
            ...page.items
              .filter((item) => item.available)
              .map((item) => ({ id: item.resource_id, name: item.name })),
          );
          cursor = page.next_cursor ?? undefined;
        } while (cursor && found.length < 500);
      } catch {
        if (abort.signal.aborted) return;
      }
      if (!abort.signal.aborted) setFolders(found);
    })();
    return () => abort.abort();
  }, [controller]);
  const change = (key: Exclude<DefaultKey, 'approval_mode'>, value: string) =>
    setDraft((previous) => ({ ...previous, [key]: value }));
  const models = favouritesFirst(
    (state.handshake?.models ?? []).filter((model) => model.available),
  );
  const savedModel = project.defaults.model_ref ?? '';
  const modelChoices: ComboboxOption[] = [
    { value: '', label: 'Your usual model' },
    ...models.map((model) => ({ value: model.model_ref, label: model.label })),
    // A saved model that can't run now stays shown, never swapped silently.
    ...(savedModel && !models.some((model) => model.model_ref === savedModel)
      ? [
          {
            value: savedModel,
            label: `${modelRefName(savedModel)} (not available)`,
          },
        ]
      : []),
  ];
  const kept = (list: Choice[] | null, key: DefaultKey, name?: string) => {
    const saved = project.defaults[key] ?? '';
    return saved && list && !list.some((item) => item.id === saved)
      ? [{ id: saved, name: `${name || 'Saved choice'} (not available)` }]
      : [];
  };
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    try {
      await onSave(draft);
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      ref={form}
      id={id}
      className="project-defaults-form"
      aria-label="New chats start with"
      onSubmit={(event) => void submit(event)}
    >
      <div className="field">
        <span className="field-label" aria-hidden>
          Model
        </span>
        <Combobox
          label="Model"
          value={draft.model_ref}
          options={modelChoices}
          onChange={(value) => change('model_ref', value)}
        />
      </div>
      <label className="field" htmlFor={`${fieldId}-agent`}>
        <span className="field-label">Agent</span>
        <Select
          id={`${fieldId}-agent`}
          value={draft.agent_profile_id}
          disabled={agents === null}
          onChange={(event) => change('agent_profile_id', event.target.value)}
        >
          <option value="">No agent</option>
          {[
            ...(agents ?? []),
            ...kept(agents, 'agent_profile_id', project.default_names?.agent),
          ].map((agent) => (
            <option key={agent.id} value={agent.id}>
              {agent.name}
            </option>
          ))}
        </Select>
      </label>
      <div className="field">
        <label className="field-label" htmlFor={`${fieldId}-approval`}>
          Approval
        </label>
        <Select
          id={`${fieldId}-approval`}
          aria-describedby={`${fieldId}-approval-hint`}
          value={draft.approval_mode}
          onChange={(event) =>
            setDraft((previous) => ({
              ...previous,
              approval_mode: event.target.value as Draft['approval_mode'],
            }))
          }
        >
          <option value="">Your usual level</option>
          {STARTING_LEVELS.map((level) => (
            <option key={level} value={level}>
              {APPROVAL_LABELS[level]}
            </option>
          ))}
        </Select>
        <small id={`${fieldId}-approval-hint`}>
          Hands-off is turned on in each chat.
        </small>
      </div>
      <label className="field" htmlFor={`${fieldId}-folder`}>
        <span className="field-label">Code folder</span>
        <Select
          id={`${fieldId}-folder`}
          value={draft.workspace_id}
          disabled={folders === null}
          onChange={(event) => change('workspace_id', event.target.value)}
        >
          <option value="">None</option>
          {[
            ...(folders ?? []),
            ...kept(folders, 'workspace_id', project.default_names?.folder),
          ].map((folder) => (
            <option key={folder.id} value={folder.id}>
              {folder.name}
            </option>
          ))}
        </Select>
      </label>
      <p className="project-hint">
        Chats already in the project keep their own settings. You can also copy
        a chat's: in its ⋯ menu, choose{' '}
        <em>Use this chat's settings for new chats</em>.
      </p>
      <div className="button-row">
        <Button type="button" onClick={onCancel}>
          Cancel
        </Button>
        <Button
          type="submit"
          variant="primary"
          disabled={busy}
          aria-busy={busy || undefined}
        >
          Save
        </Button>
      </div>
    </form>
  );
}
