import { personBehind } from '../../api/behind-page';
import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';
import { neverArrived } from './task-runs';
import type {
  Command,
  CommandReceipt,
  TaskEditableFields,
  TaskSaveResult,
} from '../../api/types';

export type TaskCommandAttempt<T> = {
  authentication: string;
  signature: string;
  command: Command;
  result?: Promise<T>;
};
export type TaskCommandOwner<T> = { pending: TaskCommandAttempt<T> | null };

/**
 * Refusals the server returns before it changes anything (validation and
 * conflicts). They are definite, so the draft stays editable; anything else
 * (network, timeouts, "unconfirmed") keeps the original command for its
 * receipt.
 */
export const DEFINITE_TASK_REFUSALS: ReadonlySet<string> = new Set([
  'action_denied',
  'invalid_task_fields',
  'invalid_task_graph',
  'invalid_task_schedule',
  'invalid_task_settings',
  // Its project was deleted, or archived, meanwhile.
  'not_found',
  'project_archived',
  'task_advanced_edit_required',
  'task_delivery_review_required',
  'task_graph_cycle',
  'task_graph_invalid_reference',
  'task_graph_missing_subtask',
  'task_graph_too_large',
  'task_has_no_steps',
  'task_metadata_too_large',
  'task_not_found',
  'task_review_unsupported_fields',
  'task_revision_conflict',
  'task_schedule_too_often',
  'task_settings_model_unavailable',
  'task_settings_profile_conflict',
  'task_settings_profile_unavailable',
  'task_settings_too_large',
  'task_time_passed',
  'task_trigger_cycle',
  'say_to_run_invalid',
  'say_to_run_too_long',
  'say_to_run_filler',
  'say_to_run_end_voice',
  'say_to_run_answer',
  'say_to_run_run_control',
  'say_to_run_taken',
  'task_trigger_target_unavailable',
]);

/** Shared task mutation receipt boundary; each editor owns its own bounded holder. */
export function taskMutation<T>(
  controller: ClientController,
  owner: TaskCommandOwner<T>,
) {
  const authentication = personBehind(controller.getSnapshot());
  const authorize = () => {
    const state = controller.getSnapshot();
    if (
      !authentication ||
      !state.handshake ||
      personBehind(state) !== authentication
    )
      throw clientError({ code: 'authentication_required' });
    return state.handshake;
  };
  const mutate = (
    type: Command['type'],
    payload: object,
    task: string | undefined,
    read: (id: string, receipt: CommandReceipt, replay: boolean) => Promise<T>,
  ): Promise<T> => {
    let session;
    try {
      session = authorize();
    } catch (cause) {
      return Promise.reject(cause);
    }
    const captured = structuredClone(payload);
    if (owner.pending && owner.pending.authentication !== authentication)
      return Promise.reject(clientError({ code: 'authentication_required' }));
    const signature = JSON.stringify([type, task, captured]);
    if (owner.pending && owner.pending.signature !== signature) {
      // Changed after a save whose answer was lost. One Row-Bot has no record of saved nothing, so what is
      // here now goes; anything else is still found out first.
      const earlier = owner.pending;
      const uncertain = clientError({ code: 'operation_uncertain' });
      if (earlier.result) return Promise.reject(uncertain);
      return neverArrived(controller, earlier.command.command_id).then(
        (free) => {
          if (!free || (owner.pending && owner.pending !== earlier))
            throw uncertain;
          owner.pending = null;
          return mutate(type, captured, task, read);
        },
      );
    }
    if (owner.pending?.result) return owner.pending.result;
    const replay = !!owner.pending;
    const attempt = owner.pending ?? {
      authentication,
      signature,
      command: {
        command_id: crypto.randomUUID(),
        client_session_id: session.client_session_id,
        type,
        expected_revision: '0',
        payload: captured,
      } as Command,
    };
    owner.pending = attempt;
    const perform = async () => {
      let receipt: CommandReceipt | null = null;
      if (replay) {
        try {
          receipt = await controller.receipt(attempt.command.command_id);
        } catch (cause) {
          if (clientError(cause).code !== 'not_found') throw cause;
        }
      }
      // A new connection can have a session of its own; it is still the same save.
      attempt.command.client_session_id = authorize().client_session_id;
      if (receipt?.status !== 'completed' && receipt?.status !== 'rejected') {
        try {
          receipt = replay
            ? await controller.retryCommand(
                null,
                attempt.command,
                attempt.command.command_id,
              )
            : await controller.command(
                null,
                attempt.command,
                attempt.command.command_id,
              );
        } catch (cause) {
          // Only the command's own refusal is definite: it applied nothing,
          // so the corrected draft is a new command, not a retry of this one.
          // A failed receipt or follow-up read proves nothing either way.
          if (
            owner.pending === attempt &&
            DEFINITE_TASK_REFUSALS.has(clientError(cause).code)
          )
            owner.pending = null;
          throw cause;
        }
      }
      authorize();
      if (
        receipt.command_id !== undefined &&
        receipt.command_id !== attempt.command.command_id
      )
        throw clientError({ code: 'operation_uncertain' });
      if (receipt.status === 'rejected') {
        owner.pending = null;
        throw clientError({ code: receipt.code || 'action_denied' });
      }
      if (
        receipt.status !== 'completed' ||
        !receipt.task_saved ||
        !receipt.task_id ||
        (task && receipt.task_id !== task)
      )
        throw clientError({ code: receipt.code || 'operation_uncertain' });
      const current = await read(receipt.task_id, receipt, replay);
      authorize();
      owner.pending = null;
      return current;
    };
    attempt.result = perform().finally(() => {
      attempt.result = undefined;
    });
    return attempt.result;
  };
  return mutate;
}

/** Retain uncertain save identity until its receipt and saved state are read. */
export function taskEdits(
  controller: ClientController,
  owner: TaskCommandOwner<TaskSaveResult> = { pending: null },
) {
  const mutate = taskMutation(controller, owner);
  const edit = (fields: TaskEditableFields, task?: string, revision?: string) =>
    mutate(
      task ? 'task.update' : 'task.create',
      { fields, ...(task ? { task_id: task, task_revision: revision } : {}) },
      task,
      async (id, receipt, replayed) => {
        const saved = await controller.taskEditor(id);
        if (saved.id !== id) throw clientError({ code: 'operation_uncertain' });
        return {
          task: saved,
          created: receipt.task_created ?? false,
          replayed,
        };
      },
    );
  return {
    create: (fields: TaskEditableFields) => edit(fields),
    save: (task: string, revision: string, fields: TaskEditableFields) =>
      edit(fields, task, revision),
  };
}
