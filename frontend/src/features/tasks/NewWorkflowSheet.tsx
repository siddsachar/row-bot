import { useRef, useState, useSyncExternalStore } from 'react';
import { Laptop } from 'lucide-react';
import type { TaskSaveResult } from '../../api/types';
import { clientError } from '../../api/errors';
import { ModalTask } from '../../ui/overlays';
import { Button } from '../../ui/primitives';
import { scheduleWords } from '../home/home-format';
import { useProjects } from '../projects/projects-store';
import {
  APPROVAL_LABELS,
  approvalDescriptions,
  approvalLevel,
} from '../shell/approval-levels';
import type { TaskEditEntry } from './task-edit-sessions';
import '../../ui/styles/phone-workflows.css';

export type NewWorkflowDraft = {
  /** The editor's own draft, filled in: Create saves it as the editor's Save would. */
  entry: TaskEditEntry;
  /** The level it is made with. */
  approval: string;
};

/**
 * A filled-in new workflow on a phone, where the editor doesn't open: what it
 * will do in read-only rows, then Create workflow or Cancel. Nothing is made
 * until Create; closing it changes nothing.
 */
export default function NewWorkflowSheet({
  draft,
  description,
  onClose,
  onRefresh,
  onCreated,
}: {
  draft: NewWorkflowDraft;
  description: string;
  onClose: () => void;
  /** Fill it in again from how things are now; null when that failed. */
  onRefresh: () => Promise<TaskEditEntry | null>;
  onCreated: (taskId: string) => void;
}) {
  const { entry, approval } = draft;
  const { session } = entry;
  const meta = useSyncExternalStore(session.subscribe, session.getMeta);
  const { projects } = useProjects();
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  // A second tap before the first one shows on the button.
  const pending = useRef(false);
  const fields = session.seed!;
  const project = projects.find((item) => item.id === fields.chat_project_id);
  const level = approvalLevel(approval);
  const problem = saving
    ? ''
    : meta.uncertain
      ? 'Couldn’t confirm that it was made. Try again: it won’t be made twice.'
      : error;
  const create = async () => {
    if (pending.current) return;
    pending.current = true;
    setSaving(true);
    setError('');
    try {
      // Unconfirmed, it is the same save again, never a second workflow.
      const saved = session.getMeta().uncertain
        ? await session.retryOperation<TaskSaveResult>()
        : await session.run(() => entry.edits.create(fields));
      onCreated(saved.task.id);
    } catch (cause) {
      const refused = clientError(cause);
      let text = refused.message;
      if (['project_archived', 'not_found'].includes(refused.code)) {
        // Its project closed since the sheet opened: nothing was made, and
        // the rows now show what Create would make.
        const now = await onRefresh();
        if (now && !now.session.seed?.chat_project_id)
          text =
            'Its project was archived or deleted. You can still create it, outside a project.';
      }
      pending.current = false;
      setSaving(false);
      setError(text);
    }
  };
  return (
    <ModalTask
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      kind="sheet"
      className="phone-workflow-sheet"
      title="Make this a workflow"
      description={description}
      dismissible={!saving}
    >
      <div className="phone-workflow-sheet-body">
        <dl className="new-workflow-facts">
          <div>
            <dt>Name</dt>
            <dd>{fields.name}</dd>
          </div>
          <div>
            <dt>Sends</dt>
            <dd className="new-workflow-message">{fields.prompts[0]}</dd>
          </div>
          <div>
            <dt>How often</dt>
            <dd>{scheduleWords(fields.schedule, fields.at)}</dd>
          </div>
          {project && (
            <div>
              <dt>Project</dt>
              <dd>{project.name}</dd>
            </div>
          )}
          <div>
            <dt>Approvals</dt>
            <dd>
              {APPROVAL_LABELS[level]}
              <small>{approvalDescriptions(false)[level]}</small>
            </dd>
          </div>
        </dl>
        <p className="phone-workflow-note">
          <Laptop size={16} aria-hidden />
          You can change its messages and schedule on your computer.
        </p>
        {problem && (
          <p className="task-builder-alert" role="alert">
            {problem}
          </p>
        )}
        <div className="phone-workflow-actions">
          <Button disabled={saving} onClick={onClose}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={saving}
            onClick={() => void create()}
          >
            {saving
              ? 'Creating…'
              : meta.uncertain
                ? 'Try again'
                : 'Create workflow'}
          </Button>
        </div>
      </div>
    </ModalTask>
  );
}
