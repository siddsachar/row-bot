import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { OnboardingSnapshot } from '../../api/types';
import {
  clearFirstChat,
  firstChatPending,
  keepImportWaiting,
} from './first-chat';
import { OnboardingCenter } from './Onboarding';
import { WorkspaceActionsContext } from './workspace-actions';

const mock = vi.hoisted(() => ({
  test: { resolve: (() => undefined) as (value: unknown) => void },
  controller: {
    localRuntime: vi.fn(async () => ({
      schema_version: 1,
      state: 'running',
      platform: 'windows',
      download_url: 'https://ollama.com/download',
      on_this_computer: true,
      models: [{ model_ref: 'model:ollama:qwen3.8:27b', name: 'qwen3.8:27b' }],
    })),
    liveProviderStatus: vi.fn(async () => ({
      schema_version: 1,
      providers: [],
    })),
    testChosenModel: vi.fn(),
    refreshChoices: vi.fn(async () => undefined),
  },
}));

vi.mock('../../runtime', async () => {
  const { createContext } = await import('react');
  return {
    RuntimeContext: createContext(null),
    useRuntime: () => ({ controller: mock.controller }),
  };
});

const fresh: OnboardingSnapshot = {
  schema_version: 1,
  revision: 'a'.repeat(64),
  setup_complete: false,
  needs_model: true,
  default_model: null,
  live_done: [],
  import_sources: [],
  starter_workflows_missing: 0,
  profile: [],
  completed_steps: [],
  skipped_steps: [],
  dismissed_home_card: false,
  steps: [{ id: 'models', title: 'Models', description: 'Models.' }],
  intents: [],
};

function Location() {
  return (
    <output aria-label="Current location">{useLocation().pathname}</output>
  );
}

it('keeps the first run on screen while the chosen model is tested, then opens Home', async () => {
  mock.controller.testChosenModel.mockImplementation(
    () =>
      new Promise((resolve) => {
        mock.test.resolve = resolve;
      }),
  );
  const send = vi.fn(
    async (command: { command_id: string; action: string }) => ({
      schema_version: 1 as const,
      command_id: command.command_id,
      status: 'completed' as const,
      // Choosing saves the default, so the snapshot no longer needs a model.
      snapshot: {
        ...fresh,
        // Every setup command moves the revision (onboarding version 4).
        revision:
          command.action === 'finish_models' ? 'c'.repeat(64) : 'b'.repeat(64),
        needs_model: false,
        default_model: 'model:ollama:qwen3.8:27b',
        setup_complete:
          command.action === 'finish_models' || fresh.setup_complete,
      },
    }),
  );
  render(
    <MemoryRouter initialEntries={['/setup']}>
      <OnboardingCenter owner={{ load: vi.fn(async () => fresh), send }} />
      <Location />
    </MemoryRouter>,
  );
  fireEvent.click(
    await screen.findByRole('button', { name: /On this computer/ }),
  );
  fireEvent.click(await screen.findByRole('button', { name: /qwen3\.8:27b/ }));
  await waitFor(() =>
    expect(send).toHaveBeenCalledWith(
      expect.objectContaining({
        action: 'choose_model',
        model_ref: 'model:ollama:qwen3.8:27b',
      }),
    ),
  );
  await waitFor(() =>
    expect(mock.controller.testChosenModel).toHaveBeenCalled(),
  );
  // Still the first run (not Setup Center) while the test runs.
  expect(
    screen.getByRole('heading', { name: 'Checking the model' }),
  ).toBeVisible();
  expect(screen.queryByRole('region', { name: 'Setup Center' })).toBeNull();
  mock.test.resolve({
    schema_version: 1,
    ok: true,
    detail: 'qwen3.8:27b answered.',
    elapsed_ms: 900,
  });
  await waitFor(() =>
    expect(screen.getByLabelText('Current location')).toHaveTextContent(/^\/$/),
  );
  // Finishing uses the revision the choice returned, not the first one.
  expect(send).toHaveBeenLastCalledWith(
    expect.objectContaining({
      action: 'finish_models',
      expected_revision: 'b'.repeat(64),
    }),
  );
});

it('a reload at the import question asks it again, and Not now still opens the first chat (U48)', async () => {
  clearFirstChat();
  keepImportWaiting([{ id: 'hermes', label: 'Hermes Agent' }]);
  const newChat = vi.fn();
  // What the server says by then: a model is chosen and setup is complete.
  const done = { ...fresh, needs_model: false, setup_complete: true };
  render(
    <WorkspaceActionsContext.Provider value={{ newChat } as never}>
      <MemoryRouter initialEntries={['/setup']}>
        <OnboardingCenter
          owner={{ load: vi.fn(async () => done), send: vi.fn() }}
        />
      </MemoryRouter>
    </WorkspaceActionsContext.Provider>,
  );
  expect(
    await screen.findByRole('heading', {
      name: 'Bring your Hermes Agent data along?',
    }),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  expect(newChat).toHaveBeenCalledOnce();
  expect(firstChatPending()).toBe(true);
  clearFirstChat();
  keepImportWaiting(null);
});

it('opens the first chat, with its one suggested message, once the chosen model answers (P2-2)', async () => {
  clearFirstChat();
  mock.controller.testChosenModel.mockResolvedValue({
    schema_version: 1,
    ok: true,
    detail: 'qwen3.8:27b answered.',
    elapsed_ms: 900,
  });
  const send = vi.fn(
    async (command: { command_id: string; action: string }) => ({
      schema_version: 1 as const,
      command_id: command.command_id,
      status: 'completed' as const,
      snapshot: {
        ...fresh,
        revision: 'b'.repeat(64),
        needs_model: false,
        default_model: 'model:ollama:qwen3.8:27b',
        setup_complete: command.action === 'finish_models',
      },
    }),
  );
  const newChat = vi.fn();
  render(
    <MemoryRouter initialEntries={['/setup']}>
      <WorkspaceActionsContext.Provider
        value={{ resetLayout: vi.fn(), newChat }}
      >
        <OnboardingCenter owner={{ load: vi.fn(async () => fresh), send }} />
      </WorkspaceActionsContext.Provider>
      <Location />
    </MemoryRouter>,
  );
  fireEvent.click(
    await screen.findByRole('button', { name: /On this computer/ }),
  );
  fireEvent.click(await screen.findByRole('button', { name: /qwen3\.8:27b/ }));

  await waitFor(() => expect(newChat).toHaveBeenCalledOnce());
  expect(newChat).toHaveBeenCalledWith();
  expect(firstChatPending()).toBe(true);
  expect(send).toHaveBeenLastCalledWith(
    expect.objectContaining({ action: 'finish_models' }),
  );
  clearFirstChat();
});

it('leaves the first run for Home when a model is chosen on another device', async () => {
  let snapshot = fresh;
  const load = vi.fn(async () => snapshot);
  render(
    <MemoryRouter initialEntries={['/setup']}>
      <OnboardingCenter owner={{ load, send: vi.fn() }} />
      <Location />
    </MemoryRouter>,
  );
  expect(
    await screen.findByRole('button', { name: /On this computer/ }),
  ).toBeVisible();
  snapshot = {
    ...fresh,
    revision: 'd'.repeat(64),
    needs_model: false,
    default_model: 'model:ollama:qwen3.8:27b',
  };
  // The button can show before the effect that listens for focus has run (the 2 Dec nightly): focus again
  // until the look-again happens.
  await waitFor(() => {
    fireEvent.focus(window);
    expect(screen.getByLabelText('Current location')).toHaveTextContent(/^\/$/);
  });
});
