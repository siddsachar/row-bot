import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { ClientController } from '../../api/controller';
import { FixtureTransport } from '../../api/fixtures';
import type {
  ProjectView,
  TaskEditableFields,
  TaskEditorSnapshot,
} from '../../api/types';
import { createFakePlatform } from '../../platform/fake';
import { RuntimeContext } from '../../runtime';
import TaskEditor from '../tasks/TaskEditor';

// A workflow's project (5.6 P7): the editor's Project menu, against the
// fixture client's projects.

const clients: ClientController[] = [];
afterEach(() => {
  cleanup();
  clients.splice(0).forEach((controller) => controller.dispose());
});

function project(id: string, name: string, archived = false): ProjectView {
  return {
    id,
    name,
    icon: 'pen',
    colour: 'blue',
    description: '',
    instructions: '',
    defaults: {},
    revision: '1',
    created_at: '2026-12-01T09:00:00',
    updated_at: '2026-12-01T09:00:00',
    archived,
    chat_count: 0,
    last_used_at: '2026-12-01T09:00:00',
  };
}

const saved: TaskEditableFields = {
  name: 'Morning notes',
  description: '',
  icon: '',
  prompts: ['Summarise yesterday'],
  enabled: false,
  schedule: null,
  at: null,
  notify_only: false,
  notify_label: '',
  channels: null,
  chat_project_id: '',
};

function snapshot(
  fields: Partial<TaskEditableFields> = {},
): TaskEditorSnapshot {
  return {
    id: 'task-a',
    revision: 'a'.repeat(64),
    fields: { ...saved, ...fields },
    agent_profile_id: '',
    approval_mode: 'block',
    conversation_id: null,
    legacy_delivery: false,
  };
}

async function open(
  projects: ProjectView[],
  fields: Partial<TaskEditableFields> = {},
) {
  const transport = new FixtureTransport({ conversationCount: 1 });
  transport.projectsData = projects;
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  const save = vi.fn(
    async (_id: string, _revision: string, next: TaskEditableFields) => ({
      task: snapshot(next),
      created: false,
      replayed: false,
    }),
  );
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: createFakePlatform() }}
    >
      <TaskEditor
        taskId="task-a"
        load={async () => snapshot(fields)}
        create={vi.fn()}
        save={save}
        onSaved={vi.fn()}
        onCancel={vi.fn()}
      />
    </RuntimeContext.Provider>,
  );
  await screen.findByLabelText('Name');
  return { save };
}

it('puts a workflow in a project, and out of it, from one menu', async () => {
  const user = userEvent.setup();
  const { save } = await open([
    project('p-writing', 'Writing'),
    project('p-garden', 'Garden'),
  ]);

  await user.click(
    await screen.findByRole('button', { name: 'Project: No project' }),
  );
  expect(
    screen.getAllByRole('menuitem').map((item) => item.textContent),
  ).toEqual(['Writing', 'Garden', 'No project']);
  await user.click(screen.getByRole('menuitem', { name: 'Writing' }));
  await user.click(screen.getByRole('button', { name: 'Save workflow' }));

  await waitFor(() => expect(save).toHaveBeenCalledTimes(1));
  expect(save.mock.calls[0][2].chat_project_id).toBe('p-writing');
  await user.click(
    await screen.findByRole('button', { name: 'Project: Writing' }),
  );
  await user.click(screen.getByRole('menuitem', { name: 'No project' }));
  await user.click(screen.getByRole('button', { name: 'Save workflow' }));
  await waitFor(() => expect(save).toHaveBeenCalledTimes(2));
  expect(save.mock.calls[1][2].chat_project_id).toBe('');
});

it('is not shown to someone without projects, or for a reminder', async () => {
  await open([]);
  expect(screen.queryByRole('button', { name: /^Project:/ })).toBeNull();
  cleanup();

  await open([project('p-writing', 'Writing')], {
    notify_only: true,
    notify_label: 'Stretch',
  });
  expect(screen.queryByRole('button', { name: /^Project:/ })).toBeNull();
});

it('keeps an archived project a workflow is in, and offers only open ones', async () => {
  const user = userEvent.setup();
  await open(
    [project('p-old', 'Old notes', true), project('p-writing', 'Writing')],
    { chat_project_id: 'p-old' },
  );

  await user.click(
    await screen.findByRole('button', { name: 'Project: Old notes' }),
  );
  const items = screen.getAllByRole('menuitem');
  expect(items.map((item) => item.textContent)).toEqual([
    'Old notesArchived',
    'Writing',
    'No project',
  ]);
  expect(items[0]).toHaveAttribute('aria-current', 'true');
});
