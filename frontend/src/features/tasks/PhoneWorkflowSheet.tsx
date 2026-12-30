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
import { ProjectPicker } from '../projects/ProjectPicker';
import SayToRunField from '../voice/SayToRunField';
import TaskRun, { type TaskRunProps } from './TaskRun';
import { WorkflowLine, phoneSchedule, ranOnce } from './workflow-status';
import '../../ui/styles/phone-workflows.css';

/** What the sheet runs with: the run drawer's own reads and commands. */
export type WorkflowRunIo = Pick<
  TaskRunProps,
  'loadReview' | 'run' | 'loadHistory' | 'stop' | 'loadRun' | 'openConversation'
> & {
  /** Its Project and Say to run phrases: read and saved with the editor's own reads and commands. */
  phrases?: {
    load: (taskId: string, signal?: AbortSignal) => Promise<TaskEditorSnapshot>;
    save: (
      taskId: string,
      revision: string,
      fields: TaskEditableFields,
    ) => Promise<TaskSaveResult>;
  };
};

/**
 * What a phone edits of one workflow (P11): its Project and its Say to run
 * phrases. One saved copy is read once; each row saves only its own change,
 * through the editor's own save, with its own tick.
 */
function PhoneWorkflowEdits({
  taskId,
  io,
  onSaved,
}: {
  taskId: string;
  io: NonNullable<WorkflowRunIo['phrases']>;
  /** A change was saved: the list re-reads (the sheet names its project). */
  onSaved: () => void;
}) {
  const [saved, setSaved] = useState<TaskEditorSnapshot | null>(null);
  const [error, setError] = useState('');
  const load = io.load;
  useEffect(() => {
    const abort = new AbortController();
    load(taskId, abort.signal).then(setSaved, (reason: unknown) => {
      if (!abort.signal.aborted) setError(clientError(reason).message);
    });
    return () => abort.abort();
  }, [load, taskId]);
  if (!saved) return error ? <p role="alert">{error}</p> : null;
  const save = async (fields: Partial<TaskEditableFields>) => {
    const result = await io.save(taskId, saved.revision, {
      ...saved.fields,
      ...fields,
    });
    setSaved(result.task);
    onSaved();
    return result.task;
  };
  return (
    <>
      {/* A reminder has no conversation, so no project (5.6 P7). */}
      {!saved.fields.notify_only && (
        <PhoneProject saved={saved.fields.chat_project_id ?? ''} save={save} />
      )}
      <PhoneSayToRun saved={saved.fields.say_to_run ?? []} save={save} />
    </>
  );
}

type SaveEdit = (
  fields: Partial<TaskEditableFields>,
) => Promise<TaskEditorSnapshot>;

/** Its Project on a phone: the editor's own picker, saved with a tick. */
function PhoneProject({ saved, save }: { saved: string; save: SaveEdit }) {
  const [draft, setDraft] = useState(saved);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const submit = async () => {
    setBusy(true);
    setError('');
    try {
      const task = await save({ chat_project_id: draft });
      setDraft(task.fields.chat_project_id ?? '');
    } catch (reason) {
      setError(clientError(reason).message);
    } finally {
      setBusy(false);
    }
  };
  // The picker hides itself from someone without projects; the row goes too.
  return (
    <>
      <div className="phone-workflow-project">
        <ProjectPicker
          value={draft}
          onChange={(projectId) => {
            setDraft(projectId);
            setError('');
          }}
          hint="Its runs are chats in the project and follow its instructions"
        />
        {draft !== saved && (
          <IconButton
            label="Save Project"
            variant="primary"
            disabled={busy}
            onClick={() => void submit()}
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
    </>
  );
}

/** Say to run on a phone: saved on its own with a tick. */
function PhoneSayToRun({
  saved,
  save,
}: {
  saved: readonly string[];
  save: SaveEdit;
}) {
  const [draft, setDraft] = useState<string[]>(() => [...saved]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const changed =
    draft.length !== saved.length ||
    draft.some((phrase, index) => phrase !== saved[index]);
  const submit = async () => {
    setBusy(true);
    setError('');
    try {
      const task = await save({ say_to_run: draft });
      setDraft(task.fields.say_to_run ?? []);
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
            onClick={() => void submit()}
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
 * Its Project and Say to run phrases are changed here; the rest of the
 * editing stays on the computer, or is asked for in its chat.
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
            <PhoneWorkflowEdits
              key={taskId}
              taskId={taskId}
              io={io.phrases}
              onSaved={onFinished}
            />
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
