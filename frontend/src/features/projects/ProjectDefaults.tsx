import { useId, useState } from 'react';
import { ChevronRight, X } from 'lucide-react';
import type { ProjectView } from '../../api/types';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { IconButton } from '../../ui/primitives';
import { APPROVAL_LABELS, approvalLevel } from '../shell/approval-levels';
import { modelRefName } from '../shell/model-choices';
import { useProjects } from './projects-store';

type DefaultKey =
  'model_ref' | 'agent_profile_id' | 'approval_mode' | 'workspace_id';

const ROWS: readonly { key: DefaultKey; label: string; noun: string }[] = [
  { key: 'model_ref', label: 'Model', noun: 'model' },
  { key: 'agent_profile_id', label: 'Agent', noun: 'agent' },
  { key: 'approval_mode', label: 'Approval', noun: 'approval level' },
  { key: 'workspace_id', label: 'Code folder', noun: 'code folder' },
];

function shown(project: ProjectView, key: DefaultKey): string {
  const value = project.defaults[key] ?? '';
  if (key === 'model_ref') return modelRefName(value);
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
}

/**
 * What a new chat in the project starts with (5.6 P3). Set from a chat in the
 * project ("Use this chat's settings for new chats" in its menu), so the
 * settings are chosen where they're tried; each can be cleared here. Change ›
 * says how in one quiet line, shown on request (5.6 P9 review).
 */
export function ProjectDefaults({ project }: { project: ProjectView }) {
  const { controller } = useRuntime();
  const projects = useProjects();
  const headingId = useId();
  const hintId = useId();
  const [howOpen, setHowOpen] = useState(false);
  const [error, setError] = useState('');
  const set = ROWS.filter((row) => project.defaults[row.key]);
  const clear = async (key: DefaultKey) => {
    setError('');
    const defaults = { ...project.defaults, [key]: '' };
    if (key === 'model_ref') defaults.provider_id = '';
    try {
      await controller.updateProject(project.id, {
        expected_revision: project.revision,
        defaults,
      });
      await projects.refresh();
    } catch (cause) {
      setError(clientError(cause).message);
    }
  };
  return (
    <section className="project-card" aria-labelledby={headingId}>
      <div className="project-section-head">
        <h2 id={headingId}>New chats start with</h2>
      </div>
      {set.length ? (
        <dl className="project-defaults">
          {set.map((row) => (
            <div key={row.key} className="project-default">
              <dt>{row.label}</dt>
              <dd>{shown(project, row.key)}</dd>
              <IconButton
                size="sm"
                label={`Clear the default ${row.noun}`}
                onClick={() => void clear(row.key)}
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
        type="button"
        className="project-text-action"
        aria-expanded={howOpen}
        aria-controls={hintId}
        onClick={() => setHowOpen((open) => !open)}
      >
        Change
        <ChevronRight size={14} aria-hidden />
      </button>
      <p id={hintId} className="project-hint" hidden={!howOpen}>
        In a chat in this project, choose ⋯ ›{' '}
        <em>Use this chat's settings for new chats</em>.
      </p>
      {error && (
        <p className="project-error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
