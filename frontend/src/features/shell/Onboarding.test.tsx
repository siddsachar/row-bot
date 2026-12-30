import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import type { OnboardingSnapshot } from '../../api/types';
import { OnboardingCenter } from './Onboarding';
import { WorkspaceActionsContext } from './workspace-actions';

const snapshot: OnboardingSnapshot = {
  schema_version: 1,
  revision: 'a'.repeat(64),
  setup_complete: false,
  starter_workflows_missing: 0,
  profile: [],
  completed_steps: [],
  skipped_steps: [],
  dismissed_home_card: false,
  steps: [
    { id: 'models', title: 'Models', description: 'Connect a model.' },
    { id: 'voice', title: 'Voice', description: 'Configure voice.' },
  ],
  intents: [{ id: 'chat', label: 'Chat assistant' }],
};

function show(
  load = vi.fn(async () => snapshot),
  send = vi.fn(async (command) => ({
    schema_version: 1 as const,
    command_id: command.command_id,
    status: 'completed' as const,
    snapshot: {
      ...snapshot,
      setup_complete: true,
      completed_steps: ['models'],
    },
  })),
) {
  render(
    <MemoryRouter>
      <OnboardingCenter owner={{ load, send }} />
    </MemoryRouter>,
  );
  return { load, send };
}

beforeEach(() => sessionStorage.clear());

it('right after the first run, shows no count and no To do chips until goals are picked (P2-4)', async () => {
  const finished: OnboardingSnapshot = {
    ...snapshot,
    setup_complete: true,
    needs_model: false,
    completed_steps: ['models'],
    steps: [
      ...snapshot.steps,
      { id: 'knowledge', title: 'Knowledge', description: 'Memory.' },
    ],
    intents: [
      ...snapshot.intents,
      { id: 'knowledge', label: 'Memory and knowledge' },
    ],
  };
  let current = finished;
  const send = vi.fn(async (command) => {
    current = { ...finished, profile: command.profile };
    return {
      schema_version: 1 as const,
      command_id: command.command_id,
      status: 'completed' as const,
      snapshot: current,
    };
  });
  show(
    vi.fn(async () => current),
    send,
  );
  const list = await screen.findByRole('list');

  expect(screen.queryByRole('progressbar')).toBeNull();
  expect(screen.queryByText(/of 3 done/)).toBeNull();
  expect(screen.getByText(/Every area is optional\./)).toBeVisible();
  const items = within(list).getAllByRole('listitem');
  expect(items.map((item) => item.getAttribute('data-status'))).toEqual([
    'done',
    'todo',
    'todo',
  ]);
  expect(within(list).queryByText('To do')).toBeNull();
  expect(within(items[0]).getByText('Done')).toBeVisible();
  // Every area keeps its way in and its ⋯ actions.
  expect(
    within(items[1]).getByRole('button', { name: 'More actions for Voice' }),
  ).toBeVisible();

  fireEvent.click(screen.getByRole('checkbox', { name: /Chat assistant/ }));

  expect(
    await screen.findByRole('progressbar', { name: '1 of 3 done' }),
  ).toBeInTheDocument();
  expect(screen.getByText(/^1 of 3 done\./)).toBeVisible();
});

it('loads progress passively and shows no first-model step once a model exists', async () => {
  const { send } = show(
    vi.fn(async () => ({
      ...snapshot,
      setup_complete: true,
      needs_model: false,
      completed_steps: ['models'],
      live_done: ['models'],
    })),
  );
  expect(
    await screen.findByRole('region', { name: 'Setup checklist' }),
  ).toBeVisible();
  expect(send).not.toHaveBeenCalled();
  // No preset "Use selected model" step (decision 9): the checklist follows
  // the real state instead.
  expect(screen.queryByText('Connect your first model')).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'Use selected model and continue' }),
  ).toBeNull();
});

it('saves an intent tile directly and uses its receipt revision', async () => {
  const { send } = show();
  fireEvent.click(
    await screen.findByRole('checkbox', { name: 'Chat assistant' }),
  );
  expect(send).toHaveBeenCalledWith(
    expect.objectContaining({ action: 'save_profile', profile: ['chat'] }),
  );
});

it('adds starter workflows only from an explicit click in resumed setup', async () => {
  const resumed: OnboardingSnapshot = {
    ...snapshot,
    setup_complete: true,
    starter_workflows_missing: 5,
    completed_steps: ['models'],
    steps: [
      ...snapshot.steps,
      {
        id: 'workflows',
        title: 'Workflows',
        description: 'Starter workflows.',
      },
    ],
  };
  const send = vi.fn(async (command) => ({
    schema_version: 1 as const,
    command_id: command.command_id,
    status: 'completed' as const,
    snapshot: {
      ...resumed,
      starter_workflows_missing: 0,
      completed_steps: ['models', 'workflows'],
    },
  }));
  show(
    vi.fn(async () => resumed),
    send,
  );
  expect(await screen.findByText('Continue setup')).toBeVisible();
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole('button', { name: 'Add missing starter workflows' }),
  );
  expect(send).toHaveBeenCalledWith(
    expect.objectContaining({
      action: 'add_starters',
      expected_revision: resumed.revision,
    }),
  );
  await waitFor(() =>
    expect(
      screen.queryByRole('button', { name: 'Add missing starter workflows' }),
    ).toBeNull(),
  );
  expect(
    screen.getByRole('link', { name: 'Import from Hermes or OpenClaw' }),
  ).toHaveAttribute('href', '/settings/data#import-everything');
  // The search model is chosen in Models, not Documents (A1).
  expect(
    screen.getByRole('link', { name: 'Set up private knowledge embeddings' }),
  ).toHaveAttribute('href', '/settings/models#search-model');
});

it('retains the original command for recovery after an uncertain response', async () => {
  const send = vi
    .fn()
    .mockRejectedValueOnce(new Error('unconfirmed'))
    .mockImplementationOnce(async (command) => ({
      schema_version: 1,
      command_id: command.command_id,
      status: 'completed',
      snapshot,
    }));
  show(
    vi.fn(async () => snapshot),
    send,
  );
  fireEvent.click(
    await screen.findByRole('checkbox', { name: 'Chat assistant' }),
  );
  expect(
    await screen.findByRole('button', { name: 'Check setup action' }),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Check setup action' }));
  expect(await screen.findByText('Setup choice saved.')).toBeVisible();
  expect(send.mock.calls[0][0].command_id).toBe(
    send.mock.calls[1][0].command_id,
  );
});

it('offers interrupted command recovery after remount without auto-executing', async () => {
  const command = {
    command_id: crypto.randomUUID(),
    expected_revision: snapshot.revision,
    action: 'save_profile',
    profile: ['chat'],
    step: '',
  };
  sessionStorage.setItem(
    'row-bot:onboarding:pending:v1',
    JSON.stringify(command),
  );
  const send = vi.fn(async () => ({
    schema_version: 1 as const,
    command_id: command.command_id,
    status: 'completed' as const,
    snapshot: { ...snapshot, profile: ['chat'] },
  }));
  show(
    vi.fn(async () => snapshot),
    send,
  );
  expect(
    await screen.findByRole('button', { name: 'Check setup action' }),
  ).toBeVisible();
  expect(send).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Check setup action' }));
  expect(await screen.findByText('Setup choice saved.')).toBeVisible();
  expect(send).toHaveBeenCalledWith(command);
});

it('orders recommended areas first with a status chip and one primary action', async () => {
  const resumed: OnboardingSnapshot = {
    ...snapshot,
    setup_complete: true,
    profile: ['designer'],
    completed_steps: ['models'],
    skipped_steps: ['voice'],
    steps: [
      ...snapshot.steps,
      { id: 'knowledge', title: 'Knowledge', description: 'Memory.' },
      { id: 'designer', title: 'Designer', description: 'Designs.' },
    ],
    intents: [
      ...snapshot.intents,
      { id: 'designer', label: 'Designer Studio' },
    ],
  };
  const send = vi.fn(async (command) => ({
    schema_version: 1 as const,
    command_id: command.command_id,
    status: 'completed' as const,
    snapshot: { ...resumed, completed_steps: ['models', 'knowledge'] },
  }));
  const newChat = vi.fn();
  render(
    <MemoryRouter>
      <WorkspaceActionsContext.Provider
        value={{ resetLayout: vi.fn(), newChat }}
      >
        <OnboardingCenter owner={{ load: vi.fn(async () => resumed), send }} />
      </WorkspaceActionsContext.Provider>
    </MemoryRouter>,
  );
  const list = await screen.findByRole('list');
  const titles = within(list)
    .getAllByRole('heading', { level: 3 })
    .map((heading) => heading.textContent);
  expect(titles).toEqual(['Designer', 'Knowledge', 'Models', 'Voice']);
  // Done and skipped are counted apart (U9).
  expect(
    screen.getByRole('progressbar', { name: '1 of 4 done · 1 skipped' }),
  ).toBeInTheDocument();
  const items = within(list).getAllByRole('listitem');
  expect(items.map((item) => item.getAttribute('data-status'))).toEqual([
    'recommended',
    'recommended',
    'done',
    'skipped',
  ]);
  expect(within(items[2]).getByText('Done')).toBeVisible();
  expect(
    within(items[1]).getByRole('link', { name: 'Open Knowledge' }),
  ).toHaveAttribute('href', '/?tab=knowledge');
  fireEvent.click(
    within(items[0]).getByRole('button', { name: 'Start a design' }),
  );
  expect(newChat).toHaveBeenCalledWith('Create a design: ');
  expect(send).not.toHaveBeenCalled();
  const more = within(items[1]).getByRole('button', {
    name: 'More actions for Knowledge',
  });
  await act(async () => fireEvent.keyDown(more, { key: 'Enter' }));
  await act(async () =>
    fireEvent.click(
      screen.getByRole('menuitem', { name: 'Mark Knowledge done' }),
    ),
  );
  expect(send).toHaveBeenCalledWith(
    expect.objectContaining({ action: 'mark_done', step: 'knowledge' }),
  );
});

it('shows live areas as done and never offers to skip them (decision 13)', async () => {
  const live: OnboardingSnapshot = {
    ...snapshot,
    setup_complete: true,
    completed_steps: ['models', 'developer'],
    live_done: ['models', 'developer'],
    skipped_steps: [],
    steps: [
      ...snapshot.steps,
      { id: 'developer', title: 'Developer', description: 'Code.' },
    ],
  };
  show(vi.fn(async () => live));
  const list = await screen.findByRole('list');
  const developer = within(list)
    .getAllByRole('listitem')
    .find((item) => item.textContent?.includes('Developer'))!;
  expect(developer).toHaveAttribute('data-status', 'done');
  await act(async () =>
    fireEvent.keyDown(
      within(developer).getByRole('button', {
        name: 'More actions for Developer',
      }),
      { key: 'Enter' },
    ),
  );
  expect(
    screen.getByRole('menuitem', { name: 'Skip Developer' }),
  ).toHaveAttribute('aria-disabled', 'true');
});

it('a hosted Setup Center adds the phone and a backup, and says where local AI comes from (U4)', async () => {
  const hosted: OnboardingSnapshot = {
    ...snapshot,
    setup_complete: true,
    needs_model: false,
    host_name: 'PikaPods',
    intents: [{ id: 'local', label: 'Local/private AI' }],
    steps: [
      { id: 'models', title: 'Models', description: 'Connect a model.' },
      { id: 'phone', title: 'Add your phone', description: 'Scan a code.' },
      { id: 'backup', title: 'Back up', description: 'Download a backup.' },
    ],
  };
  show(vi.fn(async () => hosted));
  const checklist = await screen.findByRole('region', {
    name: 'Setup checklist',
  });
  expect(
    within(checklist).getByRole('link', { name: 'Connect a phone' }),
  ).toHaveAttribute('href', '/settings/access#connect');
  expect(
    within(checklist).getByRole('link', { name: 'Download a backup' }),
  ).toHaveAttribute('href', '/settings/data#backup');
  const note = screen.getByText(/^Local\/private AI:/).closest('p')!;
  expect(note).toHaveTextContent(
    'Local/private AI: Use your own model server, or Row-Bot on your own computer.',
  );
  expect(
    within(note).getByRole('link', { name: 'Use your own model server' }),
  ).toHaveAttribute('href', 'https://row-bot.ai/docs/guides/own-model-server');
  expect(
    within(note).getByRole('link', { name: 'Row-Bot on your own computer' }),
  ).toHaveAttribute('href', 'https://row-bot.ai/#install');
});

it('says nothing about hosting on a computer', async () => {
  show(
    vi.fn(async () => ({
      ...snapshot,
      intents: [{ id: 'local', label: 'Local/private AI' }],
    })),
  );
  await screen.findByRole('checkbox', { name: 'Local/private AI' });
  expect(screen.queryByText(/Use your own model server/)).toBeNull();
});
