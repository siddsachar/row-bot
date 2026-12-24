import { useEffect, useState } from 'react';
import { Check, Laptop } from 'lucide-react';
import type {
  TaskEditableFields,
  TaskEditorSnapshot,
  TaskSaveResult,
  TaskSummary,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { ModalTask } from '../../ui/overlays';
import { IconButton, Toggle } from '../../ui/primitives';
import { approvalTag } from '../shell/approval-levels';
import SayToRunField from '../voice/SayToRunField';
import TaskRun, { type TaskRunProps } from './TaskRun';
import { WorkflowLine, phoneSchedule, ranOnce } from './workflow-status';
import '../../ui/styles/phone-workflows.css';

/** What the sheet runs with: the run drawer's own reads and commands. */
export type WorkflowRunIo = Pick<
  TaskRunProps,
  'loadReview' | 'run' | 'loadHistory' | 'stop' | 'loadRun' | 'openConversation'
> & {
  /** Its Say to run phrases: read and saved with the editor's own reads and commands. */
  phrases?: {
    load: (taskId: string, signal?: AbortSignal) => Promise<TaskEditorSnapshot>;
    save: (
      taskId: string,
      revision: string,
      fields: TaskEditableFields,
    ) => Promise<TaskSaveResult>;
  };
};

/** Say to run on a phone: the one thing edited here, saved on its own with a tick. */
function PhoneSayToRun({
  taskId,
  io,
}: {
  taskId: string;
  io: NonNullable<WorkflowRunIo['phrases']>;
}) {
  const [saved, setSaved] = useState<TaskEditorSnapshot | null>(null);
  const [draft, setDraft] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const load = io.load;
  useEffect(() => {
    const abort = new AbortController();
    load(taskId, abort.signal).then(
      (snapshot) => {
        setSaved(snapshot);
        setDraft(snapshot.fields.say_to_run ?? []);
      },
      (reason: unknown) => {
        if (!abort.signal.aborted) setError(clientError(reason).message);
      },
    );
    return () => abort.abort();
  }, [load, taskId]);
  if (!saved) return error ? <p role="alert">{error}</p> : null;
  const current = saved.fields.say_to_run ?? [];
  const changed =
    draft.length !== current.length ||
    draft.some((phrase, index) => phrase !== current[index]);
  const save = async () => {
    setBusy(true);
    setError('');
    try {
      const result = await io.save(taskId, saved.revision, {
        ...saved.fields,
        say_to_run: draft,
      });
      setSaved(result.task);
      setDraft(result.task.fields.say_to_run ?? []);
    } catch (reason) {
      setError(clientError(reason).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="phone-workflow-phrases">
      <div className="phone-workflow-phrases-row">
        <SayToRunField
          kind="workflow"
          value={draft}
          disabled={busy}
          onChange={(phrases) => {
            setDraft(phrases);
            setError('');
          }}
        />
        {changed && (
          <IconButton
            label="Save Say to run"
            variant="primary"
            disabled={busy}
            onClick={() => void save()}
          >
            <Check size={18} aria-hidden />
          </IconButton>
        )}
      </div>
      {error && (
        <p className="task-builder-alert" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}

/**
 * One workflow on a phone (C2, D11 A): its state and switch, Run now and
 * Open chat, its recent runs with their answers and what they wait for.
 * Editing stays on the computer, or is asked for in its chat.
 */
export default function PhoneWorkflowSheet({
  taskId,
  task,
  name,
  onClose,
  onToggle,
  toggling,
  io,
  onFinished,
}: {
  /** The open workflow, or null when the sheet is closed. */
  taskId: string | null;
  /** Its row, once the list has read it. */
  task: TaskSummary | null;
  /** Its name while the row is not read yet (a link carries only the id). */
  name: string;
  onClose: () => void;
  onToggle: (task: TaskSummary, enabled: boolean) => void;
  toggling: boolean;
  io: WorkflowRunIo;
  /** A run started or ended: the list re-reads. */
  onFinished: () => void;
}) {
  const title = task?.name || name || 'Workflow';
  return (
    <ModalTask
      open={taskId !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      kind="sheet"
      className="phone-workflow-sheet"
      title={title}
      description={
        task
          ? task.notify_only
            ? `${phoneSchedule(task)} · Reminder`
            : // Where its runs land, so the person knows which project's chats hold them (P7).
              [
                phoneSchedule(task),
                approvalTag(task.approval_mode),
                task.project_name,
              ]
                .filter(Boolean)
                .join(' · ')
          : ''
      }
    >
      {taskId !== null && (
        <div className="phone-workflow-sheet-body">
          {task && (
            <div className="phone-workflow-state">
              <span className="phone-workflow-state-line">
                <WorkflowLine task={task} schedule={false} />
              </span>
              {!ranOnce(task) && (
                <Toggle
                  label={`${task.enabled ? 'Turn off' : 'Turn on'} workflow: ${title}`}
                  checked={task.enabled}
                  disabled={toggling}
                  onChange={(event) => onToggle(task, event.target.checked)}
                />
              )}
            </div>
          )}
          <TaskRun
            key={taskId}
            layout="phone"
            taskId={taskId}
            chatId={task?.conversation_id}
            loadReview={io.loadReview}
            loadHistory={io.loadHistory}
            loadRun={io.loadRun}
            run={io.run}
            stop={io.stop}
            openConversation={io.openConversation}
            onFinished={onFinished}
          />
          {io.phrases && task && (
            <PhoneSayToRun key={taskId} taskId={taskId} io={io.phrases} />
          )}
          <p className="phone-workflow-note">
            <Laptop size={16} aria-hidden />
            Change its messages or schedule on your computer, or ask in its
            chat.
          </p>
        </div>
      )}
    </ModalTask>
  );
}
