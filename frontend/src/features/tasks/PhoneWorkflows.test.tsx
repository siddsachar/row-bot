import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { ClientController } from '../../api/controller';
import { FixtureTransport } from '../../api/fixtures';
import type {
  ProjectView,
  TaskEditorSnapshot,
  TaskRunPage,
  TaskRunReview,
  TaskSummary,
  TaskSummaryPage,
} from '../../api/types';
import { createFakePlatform } from '../../platform/fake';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import { WorkspaceActionsContext } from '../shell/workspace-actions';
import PhoneWorkflows, { NEW_WORKFLOW_DRAFT } from './PhoneWorkflows';
import type { WorkflowRunIo } from './PhoneWorkflowSheet';

const HOUR = 3_600_000;
const at = (offset: number) => new Date(Date.now() + offset).toISOString();

function workflow(extra: Partial<TaskSummary>): TaskSummary {
  return {
    id: 'wf',
    name: 'Workflow',
    description: '',
    icon: '',
    enabled: true,
    notify_only: false,
    step_count: 1,
    schedule: null,
    at: null,
    last_run: null,
    last_status: null,
    conversation_id: null,
    agent_profile_id: '',
    approval_mode: 'approve',
    ...extra,
  };
}

const WORKFLOWS = [
  workflow({
    id: 'brief',
    name: 'Morning Brief',
    schedule: 'daily:08:00',
    next_run: at(20 * HOUR),
    conversation_id: 'chat-brief',
    project_name: 'Writing',
  }),
  workflow({
    id: 'launch',
    name: 'Launch Summary',
    last_status: 'running',
    active_run: {
      id: 'run-launch',
      status: 'running',
      started_at: at(-2 * 60_000),
      steps_done: 1,
      steps_total: 3,
    },
  }),
  workflow({
    id: 'digest',
    name: 'Research Digest',
    schedule: 'weekly:fri:16:00',
    last_run: at(-2 * HOUR),
    last_status: 'failed',
  }),
  workflow({
    id: 'tidy',
    name: 'Weekly Tidy-up',
    schedule: 'weekly:sun:10:00',
    enabled: false,
  }),
  workflow({ id: 'garden', name: 'Garden Reminder', notify_only: true }),
];

function page(items: TaskSummary[]): TaskSummaryPage {
  return {
    schema_version: 1,
    revision: 'a'.repeat(64),
    items,
    total: items.length,
    next_cursor: null,
  };
}

const clients: ClientController[] = [];
afterEach(() => {
  clients.splice(0).forEach((controller) => controller.dispose());
});

/** The app's client, holding these projects: the Project picker reads them. */
async function withProjects(projects: ProjectView[]) {
  const transport = new FixtureTransport({ conversationCount: 1 });
  transport.projectsData = projects;
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  return controller;
}

function setup(
  items = WORKFLOWS,
  openAt: string | null = null,
  phrases?: WorkflowRunIo['phrases'],
  controller?: ClientController,
) {
  // The saved workflows: a switch saves, and the next read says so.
  const saved = items.map((item) => ({ ...item }));
  const load = vi.fn(async () => page(saved));
  const onToggleEnabled = vi.fn(async (id: string, enabled: boolean) => {
    saved.find((item) => item.id === id)!.enabled = enabled;
  });
  const newChat = vi.fn();
  const review: TaskRunReview = {
    task_id: 'brief',
    task_revision: 'c'.repeat(64),
    policy_revision: 'd'.repeat(64),
    agent_profile_id: '',
    approval_mode: 'approve',
    notify_only: false,
    steps_total: 1,
    conversation_id: 'chat-brief',
  };
  const runs: TaskRunPage = {
    task_id: 'brief',
    revision: 'e'.repeat(64),
    items: [
      {
        id: 'run-1',
        task_id: 'brief',
        conversation_id: 'chat-brief',
        status: 'completed',
        started_at: at(-4 * HOUR),
        finished_at: at(-4 * HOUR + 60_000),
        steps_total: 1,
        steps_done: 1,
        notice: '3 items for today',
      },
    ],
    next_cursor: null,
    total: 1,
  };
  const io = {
    loadReview: vi.fn(async () => review),
    loadHistory: vi.fn(async () => runs),
    loadRun: vi.fn(),
    run: vi.fn(async () => ({
      run: { ...runs.items[0], id: 'run-2', status: 'running' },
      replayed: false,
    })),
    stop: vi.fn(),
    openConversation: vi.fn(),
    phrases,
  };
  function Page() {
    const [slot, setSlot] = useState<HTMLElement | null>(null);
    const [open, setOpen] = useState<{ id: string; name: string } | null>(
      openAt ? { id: openAt, name: '' } : null,
    );
    return (
      <MemoryRouter>
        <OverlayProvider>
          <header ref={setSlot} aria-label="Phone header" />
          <WorkspaceActionsContext.Provider
            value={{ resetLayout: vi.fn(), newChat, phoneHeaderSlot: slot }}
          >
            <PhoneWorkflows
              load={load}
              onToggleEnabled={onToggleEnabled}
              io={io}
              openId={open?.id ?? null}
              openName={open?.name ?? ''}
              onOpen={(id, name) => setOpen({ id, name })}
              onClose={() => setOpen(null)}
            />
          </WorkspaceActionsContext.Provider>
        </OverlayProvider>
      </MemoryRouter>
    );
  }
  render(
    controller ? (
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <Page />
      </RuntimeContext.Provider>
    ) : (
      <Page />
    ),
  );
  return { load, onToggleEnabled, newChat, io };
}

const rows = () =>
  within(screen.getByRole('list', { name: 'Workflows' })).getAllByRole(
    'listitem',
  );

it('lists each workflow with its status line and switch, under chips that count them', async () => {
  setup();
  await screen.findByRole('list', { name: 'Workflows' });
  expect(rows().map((row) => row.textContent)).toEqual([
    expect.stringMatching(/^Morning BriefEvery day at .* · next in 20 hours$/),
    'Launch SummaryRunning · message 2 of 3',
    expect.stringMatching(/^Research DigestFailed 2 hours ago · Every Friday/),
    expect.stringMatching(/^Weekly Tidy-upOff · Every Sunday/),
    'Garden ReminderRun when asked',
  ]);
  expect(
    screen.getByRole('switch', { name: 'Turn on workflow: Weekly Tidy-up' }),
  ).not.toBeChecked();
  const chips = screen.getAllByRole('radio');
  expect(chips.map((chip) => chip.getAttribute('aria-label'))).toEqual([
    'All 5',
    'Running 1',
    'Failed 1',
    'Off 1',
  ]);
  // An icon each; what runs or failed shows its count beside it.
  const counts = () =>
    chips.map((chip) => chip.querySelector('.phone-chip-count')?.textContent);
  expect(chips.every((chip) => chip.querySelector('svg'))).toBe(true);
  expect(counts()).toEqual([undefined, '1', '1', undefined]);
  // The page title is for screen readers; the header names the place.
  expect(
    screen.getByRole('heading', { level: 1, name: 'Workflows' }),
  ).toBeInTheDocument();

  await userEvent.click(screen.getByRole('radio', { name: 'Failed 1' }));
  expect(rows().map((row) => row.textContent)).toEqual([
    expect.stringContaining('Research Digest'),
  ]);
  // The chosen one says its name and count in words, once.
  expect(counts()).toEqual([undefined, '1', undefined, undefined]);
  await userEvent.click(screen.getByRole('radio', { name: 'Off 1' }));
  expect(rows().map((row) => row.textContent)).toEqual([
    expect.stringContaining('Weekly Tidy-up'),
  ]);
  await userEvent.click(screen.getByRole('radio', { name: 'Running 1' }));
  expect(rows().map((row) => row.textContent)).toEqual([
    expect.stringContaining('Launch Summary'),
  ]);
});

it('says what a chip has when it has nothing', async () => {
  setup([WORKFLOWS[0]]);
  await screen.findByRole('list', { name: 'Workflows' });
  await userEvent.click(screen.getByRole('radio', { name: 'Failed 0' }));
  expect(screen.getByText('Nothing has failed')).toBeVisible();
});

it('turns a workflow off from its row through the saved-workflow edit', async () => {
  const { onToggleEnabled } = setup();
  await screen.findByRole('list', { name: 'Workflows' });
  await userEvent.click(
    screen.getByRole('switch', { name: 'Turn off workflow: Morning Brief' }),
  );
  expect(onToggleEnabled).toHaveBeenCalledWith('brief', false);
  expect(
    await screen.findByRole('switch', {
      name: 'Turn on workflow: Morning Brief',
    }),
  ).not.toBeChecked();
  // The switch never opens the sheet.
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('opens a workflow’s sheet from its row: Run now, Open chat and its runs’ answers', async () => {
  const { io } = setup();
  await screen.findByRole('list', { name: 'Workflows' });
  await userEvent.click(screen.getByRole('button', { name: /^Morning Brief/ }));
  const sheet = await screen.findByRole('dialog', { name: 'Morning Brief' });
  // Its line says where its runs land: the project its chats are in.
  expect(sheet).toHaveAccessibleDescription(/Asks before actions · Writing$/);
  const runs = await within(sheet).findByRole('list', { name: 'Recent runs' });
  expect(within(runs).getByText('3 items for today')).toBeVisible();
  expect(
    within(sheet).getByRole('switch', {
      name: 'Turn off workflow: Morning Brief',
    }),
  ).toBeChecked();
  expect(
    within(sheet).getByText(/Change its messages or schedule on your computer/),
  ).toBeVisible();

  await userEvent.click(within(sheet).getByRole('button', { name: 'Run now' }));
  expect(io.run).toHaveBeenCalledTimes(1);
  await userEvent.click(
    within(sheet).getByRole('button', { name: 'Open chat' }),
  );
  expect(io.openConversation).toHaveBeenCalledWith('chat-brief');
});

it('opens the sheet of a workflow a link names', async () => {
  setup(WORKFLOWS, 'digest');
  expect(
    await screen.findByRole('dialog', { name: 'Research Digest' }),
  ).toBeVisible();
});

it('starts a chat that sets one up from + in the header', async () => {
  const { newChat } = setup();
  await screen.findByRole('list', { name: 'Workflows' });
  const header = screen.getByRole('banner', { name: 'Phone header' });
  await userEvent.click(
    within(header).getByRole('button', { name: 'New workflow' }),
  );
  expect(newChat).toHaveBeenCalledWith(NEW_WORKFLOW_DRAFT);
});

it('offers + when there are no workflows yet', async () => {
  setup([]);
  expect(await screen.findByText('No workflows yet')).toBeVisible();
  expect(screen.getByText(/Tap \+ to set one up in a chat/)).toBeVisible();
  await waitFor(() =>
    expect(
      screen.getAllByRole('radio').map((chip) => chip.textContent),
    ).toEqual(['All 0', 'Running 0', 'Failed 0', 'Off 0']),
  );
});

it('gives a workflow a Say to run phrase from its sheet, saved with the tick', async () => {
  const editor: TaskEditorSnapshot = {
    id: 'brief',
    revision: 'f'.repeat(64),
    fields: {
      name: 'Morning Brief',
      description: '',
      icon: '',
      prompts: ['Brief me.'],
      enabled: true,
      schedule: 'daily:08:00',
      at: null,
      notify_only: false,
      notify_label: '',
      channels: null,
      say_to_run: [],
    },
    agent_profile_id: '',
    approval_mode: 'approve',
    conversation_id: 'chat-brief',
    legacy_delivery: false,
  };
  const save = vi
    .fn()
    .mockRejectedValueOnce({ code: 'say_to_run_taken' })
    .mockImplementation(async (_id, _revision, fields) => ({
      task: { ...editor, fields },
      created: false,
      replayed: false,
    }));
  setup(WORKFLOWS, 'brief', { load: vi.fn(async () => editor), save });
  const field = await screen.findByLabelText('Say to run');
  expect(
    screen.queryByRole('button', { name: 'Save Say to run' }),
  ).not.toBeInTheDocument();
  await userEvent.type(field, 'morning brief');
  await userEvent.click(
    screen.getByRole('button', { name: 'Save Say to run' }),
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Another workflow or skill already has that phrase.',
  );
  await userEvent.click(
    screen.getByRole('button', { name: 'Save Say to run' }),
  );
  expect(save).toHaveBeenLastCalledWith('brief', 'f'.repeat(64), {
    ...editor.fields,
    say_to_run: ['morning brief'],
  });
  await waitFor(() =>
    expect(
      screen.queryByRole('button', { name: 'Save Say to run' }),
    ).not.toBeInTheDocument(),
  );
  expect(screen.getByLabelText('Say to run')).toHaveValue('morning brief');
});

function project(id: string, name: string): ProjectView {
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
    archived: false,
    chat_count: 0,
    last_used_at: '2026-12-01T09:00:00',
  };
}

function briefEditor(
  fields: Partial<TaskEditorSnapshot['fields']> = {},
): TaskEditorSnapshot {
  return {
    id: 'brief',
    revision: 'f'.repeat(64),
    fields: {
      name: 'Morning Brief',
      description: '',
      icon: '',
      prompts: ['Brief me.'],
      enabled: true,
      schedule: 'daily:08:00',
      at: null,
      notify_only: false,
      notify_label: '',
      channels: null,
      say_to_run: [],
      chat_project_id: '',
      ...fields,
    },
    agent_profile_id: '',
    approval_mode: 'approve',
    conversation_id: 'chat-brief',
    legacy_delivery: false,
  };
}

it("moves a workflow into a project from its sheet, saved with the tick through the editor's save (P11)", async () => {
  const user = userEvent.setup();
  const controller = await withProjects([
    project('p-writing', 'Writing'),
    project('p-garden', 'Garden'),
  ]);
  const editor = briefEditor();
  // The first save meets a change made elsewhere; then each save is a new revision.
  let revision = 0;
  const save = vi
    .fn()
    .mockRejectedValueOnce({ code: 'task_revision_conflict' })
    .mockImplementation(async (_id, _revision, fields) => ({
      task: {
        ...editor,
        revision: String(++revision).repeat(64),
        fields,
      },
      created: false,
      replayed: false,
    }));
  const { load } = setup(
    WORKFLOWS,
    'brief',
    { load: vi.fn(async () => editor), save },
    controller,
  );
  await user.click(
    await screen.findByRole('button', { name: 'Project: No project' }),
  );
  expect(
    screen.queryByRole('button', { name: 'Save Project' }),
  ).not.toBeInTheDocument();
  await user.click(screen.getByRole('menuitem', { name: 'Writing' }));
  await user.click(screen.getByRole('button', { name: 'Save Project' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'This workflow changed.',
  );
  const reads = load.mock.calls.length;
  await user.click(screen.getByRole('button', { name: 'Save Project' }));
  expect(save).toHaveBeenLastCalledWith('brief', 'f'.repeat(64), {
    ...editor.fields,
    chat_project_id: 'p-writing',
  });
  await waitFor(() =>
    expect(
      screen.queryByRole('button', { name: 'Save Project' }),
    ).not.toBeInTheDocument(),
  );
  expect(
    screen.getByRole('button', { name: 'Project: Writing' }),
  ).toBeVisible();
  // The list reads again, so the sheet names the workflow's new project.
  await waitFor(() => expect(load.mock.calls.length).toBeGreaterThan(reads));

  // Its phrase saves on top of the saved project, at the revision that save made.
  await user.type(screen.getByLabelText('Say to run'), 'morning brief');
  await user.click(screen.getByRole('button', { name: 'Save Say to run' }));
  expect(save).toHaveBeenLastCalledWith('brief', '1'.repeat(64), {
    ...editor.fields,
    chat_project_id: 'p-writing',
    say_to_run: ['morning brief'],
  });
});

it("offers a workflow's Project in its sheet, but none in a reminder's (P11)", async () => {
  const user = userEvent.setup();
  const controller = await withProjects([project('p-writing', 'Writing')]);
  const editors: Record<string, TaskEditorSnapshot> = {
    garden: {
      ...briefEditor({ notify_only: true, notify_label: 'Water the garden' }),
      id: 'garden',
    },
    brief: briefEditor({ chat_project_id: 'p-writing' }),
  };
  setup(
    WORKFLOWS,
    'garden',
    { load: vi.fn(async (id: string) => editors[id]), save: vi.fn() },
    controller,
  );
  expect(await screen.findByLabelText('Say to run')).toBeVisible();
  expect(screen.queryByRole('button', { name: /^Project:/ })).toBeNull();

  await user.keyboard('{Escape}');
  await user.click(
    await screen.findByRole('button', { name: /^Morning Brief/ }),
  );
  expect(
    await screen.findByRole('button', { name: 'Project: Writing' }),
  ).toBeVisible();
});
