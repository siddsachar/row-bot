import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { OnboardingSnapshot } from '../../api/types';
import { setPlace } from '../../api/place';
import { importWaiting, openedSetupFrom } from './first-chat';
import FirstRun from './FirstRun';
import { SETUP_LATER_KEY } from './setup-later';
import { WorkspaceActionsContext } from './workspace-actions';

const mock = vi.hoisted(() => ({
  controller: {
    localRuntime: vi.fn(),
    localModelRuntime: vi.fn(),
    localServers: vi.fn(),
    connectLocalServer: vi.fn(),
    liveProviderStatus: vi.fn(),
    testChosenModel: vi.fn(),
    refreshChoices: vi.fn(),
    modelCatalogPage: vi.fn(),
    refreshLiveProvider: vi.fn(),
    liveProviderRefresh: vi.fn(),
    updates: vi.fn(),
    startOpenRouterSignIn: vi.fn(),
    openRouterSignIn: vi.fn(),
    cancelOpenRouterSignIn: vi.fn(),
    // The client state: only the handshake is read here.
    getSnapshot: vi.fn(),
    subscribe: vi.fn(),
    getDraft: vi.fn(),
    refreshWorkspace: vi.fn(),
  },
  platform: { openExternal: vi.fn(async () => null) },
}));

/** The parts of /system/updates the first run reads. */
const updates = (
  mode: 'self' | 'external' | 'unavailable',
  autoDownload = true,
) => ({
  mode,
  auto_download: autoDownload,
});

vi.mock('../../runtime', async () => {
  const { createContext } = await import('react');
  return {
    RuntimeContext: createContext(null),
    useRuntime: () => ({
      controller: mock.controller,
      platform: mock.platform,
    }),
  };
});

const snapshot: OnboardingSnapshot = {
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
  steps: [],
  intents: [],
};

const runtime = (
  state: 'running' | 'installed' | 'not_installed',
  models: string[] = [],
) => ({
  schema_version: 1 as const,
  state,
  platform: 'windows' as const,
  download_url: 'https://ollama.com/download',
  on_this_computer: true,
  models: models.map((name) => ({
    model_ref: `model:ollama:${name}`,
    name,
    agent_ready: name !== 'tiny-chat',
  })),
});

function Location() {
  const location = useLocation();
  return (
    <output aria-label="Current location">
      {location.pathname + location.hash}
    </output>
  );
}

function show(extra: Partial<OnboardingSnapshot> = {}, newChat?: () => void) {
  const actions = {
    choose: vi.fn(async () => ({ ...snapshot, needs_model: false })),
    finish: vi.fn(async () => ({
      ...snapshot,
      needs_model: false,
      setup_complete: true,
    })),
  };
  render(
    <MemoryRouter initialEntries={['/setup']}>
      <WorkspaceActionsContext.Provider
        value={newChat ? { resetLayout: vi.fn(), newChat } : null}
      >
        <FirstRun snapshot={{ ...snapshot, ...extra }} actions={actions} />
      </WorkspaceActionsContext.Provider>
      <Location />
    </MemoryRouter>,
  );
  return actions;
}

const location = () =>
  screen.getByLabelText('Current location').textContent ?? '';

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  for (const fn of Object.values(mock.controller)) fn.mockReset();
  mock.controller.localRuntime.mockResolvedValue(runtime('not_installed'));
  mock.controller.liveProviderStatus.mockResolvedValue({
    schema_version: 1,
    providers: [],
  });
  mock.controller.testChosenModel.mockResolvedValue({
    schema_version: 1,
    ok: true,
    detail: 'qwen3.8:27b answered.',
    elapsed_ms: 900,
  });
  mock.controller.refreshChoices.mockResolvedValue(undefined);
  mock.controller.updates.mockResolvedValue(updates('unavailable'));
  sessionStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  setPlace(null);
});

it('a window that can only look says so before the choices, with the step for this computer (P1-5)', async () => {
  mock.controller.getSnapshot.mockReturnValue({
    handshake: { may_act: false },
  });
  show();
  const note = await screen.findByRole('note');
  // Before the person clicks through, not at Download.
  expect(
    note.compareDocumentPosition(
      screen.getByRole('group', { name: 'How should Row-Bot think?' }),
    ) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  await waitFor(() =>
    expect(note).toHaveTextContent(
      'This window can only look. To download a model or sign in, open Row-Bot from the Start menu, or choose Open in Browser from its tray icon.',
    ),
  );
});

it('says the Mac and Linux steps on those computers, and nothing in a signed-in window (P1-5)', async () => {
  mock.controller.getSnapshot.mockReturnValue({
    handshake: { may_act: false },
  });
  mock.controller.localRuntime.mockResolvedValue({
    ...runtime('not_installed'),
    platform: 'macos',
  });
  const { unmount } = render(
    <MemoryRouter>
      <FirstRun
        snapshot={snapshot}
        actions={{ choose: vi.fn(), finish: vi.fn() }}
      />
    </MemoryRouter>,
  );
  await waitFor(() =>
    expect(screen.getByRole('note')).toHaveTextContent(
      'open Row-Bot from Applications, or choose Open in Browser from its menu-bar icon.',
    ),
  );
  unmount();

  mock.controller.localRuntime.mockResolvedValue({
    ...runtime('not_installed'),
    platform: 'linux',
  });
  const linux = render(
    <MemoryRouter>
      <FirstRun
        snapshot={snapshot}
        actions={{ choose: vi.fn(), finish: vi.fn() }}
      />
    </MemoryRouter>,
  );
  await waitFor(() =>
    expect(screen.getByRole('note')).toHaveTextContent(
      'run row-bot in a terminal, or choose Open in Browser from its tray icon.',
    ),
  );
  linux.unmount();

  mock.controller.getSnapshot.mockReturnValue({
    handshake: { may_act: true },
  });
  show();
  await screen.findByRole('group', { name: 'How should Row-Bot think?' });
  expect(screen.queryByText(/This window can only look/)).toBeNull();
});

it('on a phone reaching Row-Bot, local models are on the computer Row-Bot runs on (U7)', async () => {
  setPlace({ kind: 'server' });
  show();
  const choices = screen.getByRole('group', {
    name: 'How should Row-Bot think?',
  });
  expect(
    within(choices)
      .getAllByRole('button')
      .map((button) => button.querySelector('strong')?.textContent),
  ).toEqual([
    'On your Row-Bot server',
    'With my subscription',
    'With an API key',
    'Try it free',
  ]);
  // Row-Bot runs models itself (E1): a missing Ollama is not named on the card.
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(within(choices).queryByText(/Ollama/)).toBeNull();
  fireEvent.click(
    within(choices).getByRole('button', { name: /On your Row-Bot server/ }),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Set up Ollama' }));
  expect(
    screen.getByText(/^Ollama runs models on the computer Row-Bot runs on:/),
  ).toBeVisible();
  expect(screen.queryByText(/this computer/)).toBeNull();
  mock.controller.localRuntime.mockResolvedValue(
    runtime('running', ['qwen3.8:27b']),
  );
  await act(async () => {
    await vi.advanceTimersByTimeAsync(3100);
  });
  expect(
    await screen.findByRole('list', { name: 'Models on your Row-Bot server' }),
  ).toBeVisible();
});

it('from a phone, says to install Ollama on the computer Row-Bot runs on instead of offering a download', async () => {
  mock.controller.localRuntime.mockResolvedValue({
    ...runtime('not_installed'),
    on_this_computer: false,
  });
  show();
  const choices = screen.getByRole('group', {
    name: 'How should Row-Bot think?',
  });
  fireEvent.click(
    await within(choices).findByRole('button', { name: /On this computer/ }),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Set up Ollama' }));
  expect(screen.getByRole('heading', { name: 'Install Ollama' })).toBeVisible();
  expect(
    screen.getByText('Install it on that computer, not on this device.'),
  ).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Download Ollama' })).toBeNull();
});

it('asks one question and detects Ollama without a refresh button', async () => {
  show();
  expect(
    screen.getByRole('heading', { name: 'How should Row-Bot think?' }),
  ).toBeVisible();
  const choices = screen.getByRole('group', {
    name: 'How should Row-Bot think?',
  });
  expect(
    within(choices)
      .getAllByRole('button')
      .map((button) => button.querySelector('strong')?.textContent),
  ).toEqual([
    'On this computer',
    'With my subscription',
    'With an API key',
    'Try it free',
  ]);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(within(choices).queryByText(/Ollama/)).toBeNull();
  fireEvent.click(
    within(choices).getByRole('button', { name: /On this computer/ }),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Set up Ollama' }));
  expect(screen.getByRole('heading', { name: 'Install Ollama' })).toBeVisible();
  expect(screen.getByRole('link', { name: 'Download Ollama' })).toHaveAttribute(
    'href',
    'https://ollama.com/download',
  );
  expect(screen.queryByRole('button', { name: /refresh/i })).toBeNull();

  // Ollama appears: the next automatic read lists its models.
  mock.controller.localRuntime.mockResolvedValue(
    runtime('running', ['qwen3.8:27b', 'tiny-chat']),
  );
  await act(async () => {
    await vi.advanceTimersByTimeAsync(3100);
  });
  const list = await screen.findByRole('list', {
    name: 'Models on this computer',
  });
  expect(within(list).getAllByRole('button')).toHaveLength(2);
  expect(within(list).getByText('Chat only')).toBeVisible();
  expect(
    within(choices).getByText('Ollama is running · 2 models'),
  ).toBeVisible();
});

it('saves the pick as the default, tests it, then opens Home', async () => {
  mock.controller.localRuntime.mockResolvedValue(
    runtime('running', ['qwen3.8:27b']),
  );
  const actions = show();
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));
  fireEvent.click(await screen.findByRole('button', { name: /qwen3\.8:27b/ }));
  await vi.waitFor(() => expect(location()).toBe('/'));
  expect(actions.choose).toHaveBeenCalledWith('model:ollama:qwen3.8:27b');
  expect(mock.controller.testChosenModel).toHaveBeenCalledTimes(1);
  expect(actions.finish).toHaveBeenCalledTimes(1);
  expect(mock.controller.refreshChoices).toHaveBeenCalled();
});

describe('after Use, with a chat open behind Setup (U173)', () => {
  async function use(open: string | null, draft = '') {
    mock.controller.localRuntime.mockResolvedValue(
      runtime('running', ['qwen3.8:27b']),
    );
    mock.controller.getSnapshot.mockReturnValue({
      selectedConversationId: open,
    });
    mock.controller.getDraft.mockReturnValue({ text: draft, attachments: [] });
    const newChat = vi.fn();
    show({}, newChat);
    fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));
    fireEvent.click(
      await screen.findByRole('button', { name: /qwen3\.8:27b/ }),
    );
    return newChat;
  }

  it('goes back to the chat where the message waits, on the new model', async () => {
    const newChat = await use('chat-a', 'Hello, who are you?');
    await vi.waitFor(() => expect(location()).toBe('/conversations/chat-a'));
    expect(newChat).not.toHaveBeenCalled();
    expect(mock.controller.getDraft).toHaveBeenCalledWith('chat-a');
    // It is still open there, so nothing else reads its model again.
    expect(mock.controller.refreshWorkspace).toHaveBeenCalled();
  });

  it('goes back to the chat Setup was opened from, with nothing typed in it', async () => {
    openedSetupFrom('chat-a');
    const newChat = await use('chat-a');
    await vi.waitFor(() => expect(location()).toBe('/conversations/chat-a'));
    expect(newChat).not.toHaveBeenCalled();
  });

  it.each([
    ['no chat is open', null],
    ['the open chat is another one, with nothing typed', 'chat-b'],
  ])('opens the first chat when %s', async (_when, open) => {
    // The one Setup was opened from was deleted, or left for another.
    openedSetupFrom('chat-a');
    const newChat = await use(open);
    await vi.waitFor(() => expect(newChat).toHaveBeenCalledOnce());
    expect(location()).toBe('/setup');
  });
});

it('keeps the person in Setup with the reason when the quick test fails', async () => {
  mock.controller.localRuntime.mockResolvedValue(
    runtime('running', ['qwen3.8:27b']),
  );
  mock.controller.testChosenModel.mockResolvedValueOnce({
    schema_version: 1,
    ok: false,
    detail: "qwen3.8:27b via Ollama Local didn't answer: model not found",
    elapsed_ms: 20,
  });
  const actions = show();
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));
  fireEvent.click(await screen.findByRole('button', { name: /qwen3\.8:27b/ }));
  expect(
    await screen.findByRole('heading', { name: 'That model didn’t answer' }),
  ).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent('model not found');
  expect(actions.finish).not.toHaveBeenCalled();
  expect(location()).toBe('/setup');
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  await vi.waitFor(() => expect(location()).toBe('/'));
  expect(actions.finish).toHaveBeenCalledTimes(1);
});

it('says a window that is not signed in can only look, not that the model failed', async () => {
  mock.controller.localRuntime.mockResolvedValue(
    runtime('running', ['qwen3.8:27b']),
  );
  mock.controller.testChosenModel.mockRejectedValueOnce({
    code: 'sign_in_required',
    status: 403,
  });
  show();
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));
  fireEvent.click(await screen.findByRole('button', { name: /qwen3\.8:27b/ }));
  expect(
    await screen.findByRole('heading', { name: 'This window can only look' }),
  ).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent(
    "This window isn't signed in",
  );
  expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
  expect(location()).toBe('/setup');
});

it('offers an import only when another assistant was found', async () => {
  mock.controller.localRuntime.mockResolvedValue(
    runtime('running', ['qwen3.8:27b']),
  );
  show({ import_sources: [{ id: 'hermes', label: 'Hermes Agent' }] });
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));
  fireEvent.click(await screen.findByRole('button', { name: /qwen3\.8:27b/ }));
  expect(
    await screen.findByRole('heading', {
      name: 'Bring your Hermes Agent data along?',
    }),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
  expect(location()).toBe('/');
  expect(importWaiting()).toBeNull();
});

it('leads to the open import from the assistant it found (U137)', async () => {
  mock.controller.localRuntime.mockResolvedValue(
    runtime('running', ['qwen3.8:27b']),
  );
  show({ import_sources: [{ id: 'hermes', label: 'Hermes Agent' }] });
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));
  fireEvent.click(await screen.findByRole('button', { name: /qwen3\.8:27b/ }));
  fireEvent.click(
    await screen.findByRole('button', { name: 'Import from Hermes Agent' }),
  );
  expect(location()).toBe('/settings/data#import-everything');
});

it('keeps the import question answered when it is pressed the moment it appears', async () => {
  mock.controller.localRuntime.mockResolvedValue(
    runtime('running', ['qwen3.8:27b']),
  );
  show({ import_sources: [{ id: 'hermes', label: 'Hermes Agent' }] });
  // Told of the button as soon as it is on the page, before anything React
  // does once the page is drawn.
  const pressed = new Promise<void>((resolve) => {
    const observer = new MutationObserver(() => {
      const button = screen.queryByRole('button', { name: 'Not now' });
      if (!button) return;
      observer.disconnect();
      fireEvent.click(button);
      resolve();
    });
    observer.observe(document.body, { childList: true, subtree: true });
  });
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));
  fireEvent.click(await screen.findByRole('button', { name: /qwen3\.8:27b/ }));
  await pressed;
  await vi.waitFor(() => expect(location()).toBe('/'));
  expect(importWaiting()).toBeNull();
});

it('Tab goes on from the step on screen, not from the top of the page (U48)', async () => {
  mock.controller.localRuntime.mockResolvedValue(
    runtime('running', ['qwen3.8:27b']),
  );
  show({ import_sources: [{ id: 'hermes', label: 'Hermes Agent' }] });
  expect(
    screen.getByRole('heading', { name: 'How should Row-Bot think?' }),
  ).toHaveFocus();
  const local = screen.getByRole('button', { name: /On this computer/ });
  local.focus();
  fireEvent.click(local);
  expect(local).toHaveFocus();
  const model = await screen.findByRole('button', { name: /qwen3\.8:27b/ });
  model.focus();
  fireEvent.click(model);
  const question = await screen.findByRole('heading', {
    name: 'Bring your Hermes Agent data along?',
  });
  expect(question).toHaveFocus();
});

it('explains a stopped Ollama and keeps watching', async () => {
  mock.controller.localRuntime.mockResolvedValue(runtime('installed'));
  show();
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));
  fireEvent.click(screen.getByRole('button', { name: 'Set up Ollama' }));
  expect(
    await screen.findByRole('heading', { name: 'Start Ollama' }),
  ).toBeVisible();
  expect(screen.getByText(/Open Ollama from the Start menu/)).toBeVisible();
  expect(screen.getByText(/notices by itself/)).toBeVisible();
});

it('lists recommended key providers first, the rest under More providers', async () => {
  show();
  fireEvent.click(screen.getByRole('button', { name: /With an API key/ }));
  const providers = screen.getByRole('list', { name: 'Providers' });
  expect(
    within(providers)
      .getAllByRole('button')
      .map((button) => button.querySelector('span')?.textContent),
  ).toEqual(['OpenAI', 'Anthropic', 'Google Gemini', 'OpenRouter']);
  expect(within(providers).getAllByText('Pay per use')).toHaveLength(4);
  expect(screen.getByText('More providers')).toBeVisible();
});

it('lists every other API-key provider Row-Bot knows under More providers, as Settings does', async () => {
  const api = (provider_id: string, display_name: string) => ({
    provider_id,
    display_name,
    group: 'api',
    configured: false,
    billing: 'pay_per_use',
  });
  mock.controller.liveProviderStatus.mockResolvedValue({
    schema_version: 1,
    providers: [
      api('openai', 'OpenAI API'),
      api('mistral', 'Mistral'),
      api('deepseek', 'DeepSeek'),
      api('xai', 'xAI API'),
      { ...api('codex', 'ChatGPT / Codex'), group: 'subscription' },
    ],
  });
  show();
  fireEvent.click(screen.getByRole('button', { name: /With an API key/ }));
  const more = await screen.findByRole('list', {
    name: 'More providers',
    hidden: true,
  });
  await waitFor(() =>
    expect(
      within(more)
        .getAllByRole('button', { hidden: true })
        .map((button) => button.querySelector('span')?.textContent),
    ).toEqual(['DeepSeek', 'Mistral', 'xAI']),
  );
});

it('says once that an installed Row-Bot downloads updates in the background', async () => {
  mock.controller.updates.mockResolvedValue(updates('self'));
  show();
  const link = await screen.findByRole('link', { name: 'Settings › Updates' });
  expect(link).toHaveAttribute('href', '/settings/updates');
  expect(link.closest('p')).toHaveTextContent(
    'Row-Bot downloads updates in the background. You can turn this off in Settings › Updates.',
  );
  fireEvent.click(link);
  expect(location()).toBe('/settings/updates');
});

it('says nothing about updates when this Row-Bot does not download them itself', async () => {
  for (const state of [
    updates('unavailable'),
    updates('external'),
    updates('self', false),
  ]) {
    mock.controller.updates.mockResolvedValue(state);
    const { unmount } = render(
      <MemoryRouter initialEntries={['/setup']}>
        <FirstRun
          snapshot={snapshot}
          actions={{ choose: vi.fn(), finish: vi.fn() }}
        />
      </MemoryRouter>,
    );
    await vi.waitFor(() => expect(mock.controller.updates).toHaveBeenCalled());
    await act(async () => {
      await Promise.resolve();
    });
    expect(
      screen.queryByText(/downloads updates in the background/),
    ).toBeNull();
    unmount();
    mock.controller.updates.mockClear();
  }
  // A failed read shows nothing either.
  mock.controller.updates.mockRejectedValue(new Error('offline'));
  show();
  await vi.waitFor(() => expect(mock.controller.updates).toHaveBeenCalled());
  await act(async () => {
    await Promise.resolve();
  });
  expect(screen.queryByText(/downloads updates in the background/)).toBeNull();
});

it('never traps the person: Set up later and the custom endpoint link', () => {
  mock.controller.getSnapshot.mockReturnValue({
    handshake: { instance_id: 'server-a' },
  });
  show();
  expect(
    screen.getByRole('link', { name: 'Other (custom endpoint)' }),
  ).toHaveAttribute('href', '/settings/models?add=custom-endpoint&from=setup');
  fireEvent.click(screen.getByRole('button', { name: 'Set up later' }));
  expect(sessionStorage.getItem(SETUP_LATER_KEY)).toBe('1');
  // A new window of this browser doesn't start at Setup again.
  expect(localStorage.getItem(SETUP_LATER_KEY)).toBe('server-a');
  expect(location()).toBe('/');
});

it('Claude in the first run offers Use my Claude plan: Claude’s own sign-in, never a Row-Bot one', async () => {
  mock.controller.liveProviderStatus.mockResolvedValue({
    schema_version: 1,
    providers: [
      {
        provider_id: 'claude_subscription',
        configured: false,
        group: 'subscription',
        billing: 'subscription',
        claude_plan: {
          state: 'signed_out',
          version: '2.1.282',
          minimum_version: '2.1.263',
          plan: '',
          detail: '',
          set_up_again: false,
        },
      },
    ],
  });
  show();
  fireEvent.click(screen.getByRole('button', { name: /With my subscription/ }));
  // ChatGPT, chosen first, says its plan makes pictures too; Claude doesn't.
  expect(
    await screen.findByText('A paid ChatGPT plan makes pictures too.'),
  ).toBeVisible();
  fireEvent.click(await screen.findByRole('radio', { name: 'Claude' }));
  expect(screen.queryByText(/makes pictures too/)).toBeNull();
  expect(
    await screen.findByText(
      'Row-Bot runs Claude Code, Anthropic’s program, with your own Claude plan. Its limits apply.',
    ),
  ).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Use my Claude plan' }),
  ).toBeVisible();
  expect(screen.queryByText(/claude auth login/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Connect' })).toBeNull();
});

it("searches a provider's whole catalog when it holds more than the first page", async () => {
  mock.controller.liveProviderStatus.mockResolvedValue({
    schema_version: 1,
    providers: [
      {
        provider_id: 'openrouter',
        configured: true,
        group: 'api',
        billing: 'credits',
      },
    ],
  });
  mock.controller.refreshLiveProvider.mockResolvedValue({ running: true });
  mock.controller.liveProviderRefresh.mockResolvedValue({ running: false });
  const row = (model_id: string, extra = {}) => ({
    provider_id: 'openrouter',
    model_id,
    selection_ref: `model:openrouter:${model_id}`,
    display_name: model_id,
    categories: ['chat'],
    configured: true,
    runtime_ready: true,
    installed: true,
    runtime_mode: 'agent',
    ...extra,
  });
  const first = Array.from({ length: 9 }, (_, index) =>
    row(`a/model-${index}`),
  );
  mock.controller.modelCatalogPage.mockImplementation(
    async (_surface: string, _provider: string, query: string) =>
      query === 'gemini'
        ? {
            items: [
              row('google/gemini-lite'),
              row('google/gemini-off', { runtime_ready: false }),
            ],
          }
        : query
          ? { items: [] }
          : { items: first, next_cursor: 'page-2' },
  );
  const actions = show();
  fireEvent.click(screen.getByRole('button', { name: /With an API key/ }));
  fireEvent.click(await screen.findByRole('button', { name: /^OpenRouter/ }));
  const list = await screen.findByRole('list', {
    name: 'OpenRouter models',
  });
  const search = screen.getByRole('searchbox', { name: 'Search models' });
  fireEvent.change(search, { target: { value: 'nothing-like-it' } });
  expect(await screen.findByText('No models match.')).toBeVisible();
  fireEvent.change(search, { target: { value: 'gemini' } });
  expect(screen.getByText('Searching…')).toBeVisible();
  const found = await within(list).findByRole('button', {
    name: /google\/gemini-lite/,
  });
  expect(within(list).getAllByRole('button')).toHaveLength(1);
  fireEvent.click(found);
  await vi.waitFor(() =>
    expect(actions.choose).toHaveBeenCalledWith(
      'model:openrouter:google/gemini-lite',
    ),
  );
});

it("lists a connected provider's usable chat models from the assessed catalog", async () => {
  mock.controller.liveProviderStatus.mockResolvedValue({
    schema_version: 1,
    providers: [
      {
        provider_id: 'anthropic',
        configured: true,
        group: 'api',
        billing: 'pay_per_use',
      },
    ],
  });
  mock.controller.refreshLiveProvider.mockResolvedValue({ running: true });
  mock.controller.liveProviderRefresh.mockResolvedValue({ running: false });
  const row = (model_id: string, extra = {}) => ({
    provider_id: 'anthropic',
    model_id,
    selection_ref: `model:anthropic:${model_id}`,
    display_name: model_id,
    categories: ['chat'],
    configured: true,
    runtime_ready: true,
    installed: true,
    runtime_mode: 'agent',
    ...extra,
  });
  mock.controller.modelCatalogPage.mockResolvedValue({
    items: [
      row('claude-usable'),
      row('claude-not-ready', { runtime_ready: false }),
    ],
  });
  const actions = show();
  fireEvent.click(screen.getByRole('button', { name: /With an API key/ }));
  fireEvent.click(await screen.findByRole('button', { name: /^Anthropic/ }));
  const list = await screen.findByRole('list', { name: 'Anthropic models' });
  expect(within(list).getAllByRole('button')).toHaveLength(1);
  expect(mock.controller.modelCatalogPage).toHaveBeenCalledWith(
    'chat',
    'anthropic',
    '',
    undefined,
  );
  fireEvent.click(within(list).getByRole('button', { name: /claude-usable/ }));
  await vi.waitFor(() =>
    expect(actions.choose).toHaveBeenCalledWith(
      'model:anthropic:claude-usable',
    ),
  );
});

it('Try it free signs in to OpenRouter only when asked, then offers its free models, recommended first', async () => {
  const flow = (phase: 'waiting' | 'done') => ({
    schema_version: 1,
    flow_id: '00000000-0000-4000-8000-000000000001',
    phase,
    route: 'this_computer',
    url: 'https://openrouter.ai/auth?code_challenge=synthetic',
    message: '',
  });
  mock.controller.startOpenRouterSignIn.mockResolvedValue(flow('waiting'));
  mock.controller.openRouterSignIn.mockResolvedValue(flow('done'));
  mock.controller.refreshLiveProvider.mockResolvedValue({ running: false });
  mock.controller.liveProviderRefresh.mockResolvedValue({ running: false });
  const row = (model_id: string) => ({
    provider_id: 'openrouter',
    model_id,
    selection_ref: `model:openrouter:${model_id}`,
    display_name: model_id,
    categories: ['chat'],
    configured: true,
    runtime_ready: true,
    installed: true,
    runtime_mode: 'agent',
  });
  mock.controller.modelCatalogPage.mockResolvedValue({
    items: [
      row('openai/gpt-5.5'),
      row('openrouter/free'),
      row('some-lab/small:free'),
      row('google/gemma-4-31b-it:free'),
    ],
  });
  show();
  fireEvent.click(screen.getByRole('button', { name: /Try it free/ }));
  const panel = screen.getByRole('region', { name: 'Try it free' });
  expect(
    within(panel).getByText(
      'About 50 messages a day. Each step of a longer task counts as one.',
    ),
  ).toBeVisible();
  // Nothing goes to OpenRouter until the person signs in.
  expect(mock.controller.startOpenRouterSignIn).not.toHaveBeenCalled();
  fireEvent.click(
    within(panel).getByRole('button', { name: 'Sign in with OpenRouter' }),
  );
  expect(
    await within(panel).findByText(/Finish signing in on the OpenRouter page/),
  ).toBeVisible();
  // The page opens from this window, in its own browser (V3).
  expect(mock.platform.openExternal).toHaveBeenCalledWith(flow('waiting').url);
  expect(within(panel).queryByRole('alert')).toBeNull();
  expect(
    within(panel).getByRole('link', { name: 'Open the page again' }),
  ).toHaveAttribute('href', flow('waiting').url);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(1600);
  });
  const list = await screen.findByRole('list', { name: 'Free models' });
  const names = within(list)
    .getAllByRole('button')
    .map((button) => button.textContent);
  expect(names).toEqual([
    'google/gemma-4-31b-it:freeRecommendedFreeUse',
    'openrouter/freeFreeUse',
    'some-lab/small:freeFreeUse',
  ]);
});

it('lists your models, then Row-Bot’s picks, with every other model one step away', async () => {
  const names = [
    'gemma3:4b',
    'gpt-oss:20b',
    'llama3.1:8b',
    'mistral:7b',
    'nomic-embed-text',
    'phi4:14b',
    'qwen3:32b',
    'qwen3:8b',
  ];
  const listed = runtime('running', names);
  const flags: Record<string, object> = {
    'qwen3:8b': { favourite_rank: 2 },
    'qwen3:32b': { favourite_rank: 1 },
    'gpt-oss:20b': { recommended: true },
    'mistral:7b': { recommended: true },
  };
  mock.controller.localRuntime.mockResolvedValue({
    ...listed,
    models: listed.models.map((model) => ({
      ...model,
      ...flags[model.name],
    })),
  });
  const actions = show();
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));
  const rows = (name: string) =>
    within(screen.getByRole('list', { name }))
      .getAllByRole('button')
      .map((button) => button.textContent?.replace(/Use$/, ''));
  expect(
    await screen.findByRole('heading', { name: 'Your models' }),
  ).toBeVisible();
  expect(rows('Your models')).toEqual(['qwen3:32b', 'qwen3:8b']);
  expect(rows('Recommended')).toEqual(['gpt-oss:20b', 'mistral:7b']);
  // The rest wait behind one line.
  const all = screen.getByText('Show all models (4)');
  expect(
    screen.getByRole('list', { name: 'All models on this computer' }),
  ).not.toBeVisible();
  fireEvent.click(all);
  expect(rows('All models on this computer')).toEqual([
    'gemma3:4b',
    'llama3.1:8b',
    'nomic-embed-text',
    'phi4:14b',
  ]);
  fireEvent.click(screen.getByRole('button', { name: /phi4:14b/ }));
  await vi.waitFor(() =>
    expect(actions.choose).toHaveBeenCalledWith('model:ollama:phi4:14b'),
  );
});

it('lists every local model when there are no favourites or picks', async () => {
  mock.controller.localRuntime.mockResolvedValue(
    runtime('running', ['tiny-chat', 'qwen3.8:27b']),
  );
  show();
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));
  const list = await screen.findByRole('list', {
    name: 'Models on this computer',
  });
  expect(within(list).getAllByRole('button')).toHaveLength(2);
  expect(screen.queryByText(/Show all models/)).toBeNull();
});

/** Row-Bot's own download (E1): a 12 GB NVIDIA card, nothing downloaded yet. */
const localModels = (installed = false) => ({
  schema_version: 1 as const,
  state: installed ? ('installed' as const) : ('not_installed' as const),
  computer: 'NVIDIA GeForce RTX 4070 (12 GB)',
  acceleration: 'cuda-13',
  acceleration_label: 'NVIDIA (CUDA 13)',
  note: null,
  release: 'b12359',
  build_installed: installed,
  update_bytes: 0,
  recommended: 'qwen3.8-27b-q2',
  models: [
    {
      id: 'qwen3.8-27b-q2',
      name: 'Qwen3.8 27B',
      model_ref: 'model:custom_openai_llamacpp:qwen3.8-27b-q2',
      size_bytes: 9_900_000_000,
      fit: 'gpu' as const,
      everyday: false,
      quantization: '2-bit',
      older: false,
      installed,
      download_bytes: installed ? 0 : 10_500_000_000,
    },
  ],
  download: null,
  failure: null,
  disk_bytes: 0,
  free_bytes: 200_000_000_000,
  on_this_computer: true,
});

/** LM Studio answering on its usual port, found when the page opened. */
const studio = {
  schema_version: 1 as const,
  servers: [
    {
      kind: 'lmstudio' as const,
      label: 'LM Studio',
      port: 1234,
      base_url: 'http://127.0.0.1:1234/v1',
      models: ['qwen3.8-27b', 'gemma-4'],
      provider_id: null,
    },
  ],
};

it('On this computer shows what is running first, then every way to run models as equal rows', async () => {
  mock.controller.localModelRuntime.mockResolvedValue(localModels());
  mock.controller.localServers.mockResolvedValue(studio);
  show();
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));

  const found = await screen.findByRole('region', {
    name: 'Found on this computer',
  });
  expect(found).toHaveTextContent('LM Studio');
  expect(
    within(found).getByRole('list', { name: 'LM Studio models' }),
  ).toHaveTextContent('qwen3.8-27b');
  expect(mock.controller.localServers).toHaveBeenCalledTimes(1); // asked once, when the page opened

  const ways = screen.getByRole('list', {
    name: 'Ways to run models on this computer',
  });
  expect(
    within(ways)
      .getAllByRole('listitem')
      .map((row) => row.querySelector('strong')?.textContent),
  ).toEqual([
    'Ollama',
    'LM Studio',
    'vLLM',
    'llama.cpp server (your own)',
    'Download with Row-Bot (llama.cpp)',
  ]);
  // A server is running: none is the primary way.
  expect(ways.querySelector('.primary')).toBeNull();
  expect(
    within(ways).getByRole('link', { name: 'Set up LM Studio' }),
  ).toHaveAttribute(
    'href',
    '/settings/models?add=custom-endpoint&type=lmstudio&from=setup',
  );

  fireEvent.click(
    within(ways).getByRole('button', {
      name: 'Set up Download with Row-Bot (llama.cpp)',
    }),
  );
  expect(
    await screen.findByRole('button', { name: 'Download 10.5 GB' }),
  ).toBeVisible();

  fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
  await waitFor(() =>
    expect(mock.controller.localServers).toHaveBeenCalledTimes(2),
  );
});

it('looks for Ollama every 3 s only while Setup is open, and stops when it closes', async () => {
  const { unmount } = render(
    <MemoryRouter>
      <FirstRun
        snapshot={snapshot}
        actions={{ choose: vi.fn(), finish: vi.fn() }}
      />
    </MemoryRouter>,
  );
  await waitFor(() =>
    expect(mock.controller.localRuntime).toHaveBeenCalledTimes(1),
  );
  await act(async () => {
    await vi.advanceTimersByTimeAsync(3100);
  });
  expect(mock.controller.localRuntime).toHaveBeenCalledTimes(2);

  unmount();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(30_000);
  });
  expect(mock.controller.localRuntime).toHaveBeenCalledTimes(2);
});

it('with nothing running here, setup leads with Row-Bot’s download, open and recommended, the other ways folded below (P1-3)', async () => {
  mock.controller.localModelRuntime.mockResolvedValue(localModels());
  mock.controller.localServers.mockResolvedValue({
    schema_version: 1,
    servers: [],
  });
  show();
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));

  // The Download button is there at once, naming its size, as the primary action.
  const download = await screen.findByRole('button', {
    name: 'Download 10.5 GB',
  });
  expect(download).toBeVisible();
  expect(download).toHaveClass('primary');
  const ways = screen.getByRole('list', {
    name: 'Ways to run models on this computer',
  });
  const rows = within(ways).getAllByRole('listitem');
  expect(rows.map((row) => row.querySelector('strong')?.textContent)).toEqual([
    'Download with Row-Bot (llama.cpp)Recommended',
  ]);
  // The others wait, folded, under it.
  const others = screen.getByText('Other ways to run models');
  expect(others.closest('details')).not.toHaveAttribute('open');
  expect(
    within(others.closest('details')!)
      .getAllByRole('listitem', { hidden: true })
      .map((row) => row.querySelector('strong')?.textContent),
  ).toEqual(['Ollama', 'LM Studio', 'vLLM', 'llama.cpp server (your own)']);
  // Open, its Download is the action: no Set up beside it to repeat it.
  expect(
    within(rows[0]).queryByRole('button', {
      name: 'Set up Download with Row-Bot (llama.cpp)',
    }),
  ).toBeNull();
  // The others stay as they were, secondary.
  expect(ways.querySelectorAll('.primary')).toHaveLength(1);
  // Open, its model's fact line is said once, not again as the row's caption (#1432 review).
  expect(within(rows[0]).queryByText(/fits this computer ·/)).toBeNull();
});

it('in Docker, setup looks on the computer that runs Docker and says what works there (P0-2)', async () => {
  setPlace({ kind: 'server' });
  mock.controller.getSnapshot.mockReturnValue({
    handshake: { application_capabilities: ['docker'] },
  });
  mock.controller.localServers.mockResolvedValue({
    schema_version: 1,
    servers: [],
  });
  mock.controller.localRuntime.mockResolvedValue({
    ...runtime('not_installed'),
    platform: 'linux',
    on_this_computer: false,
  });
  mock.controller.localModelRuntime.mockResolvedValue({
    ...localModels(),
    on_this_computer: false,
  });
  show();
  const choices = screen.getByRole('group', {
    name: 'How should Row-Bot think?',
  });
  await within(choices).findByText(
    'Not running on the computer that runs Docker yet',
  );
  fireEvent.click(
    within(choices).getByRole('button', { name: /On your Row-Bot server/ }),
  );

  const found = await screen.findByRole('region', {
    name: 'Found on the computer that runs Docker',
  });
  await within(found).findByText(
    'No model server is running on the computer that runs Docker right now. Start Ollama or LM Studio there, then check again.',
  );

  fireEvent.click(screen.getByRole('button', { name: 'Set up Ollama' }));
  expect(
    screen.getByRole('heading', {
      name: 'Run Ollama on the computer that runs Docker',
    }),
  ).toBeVisible();
  expect(screen.getByText('OLLAMA_HOST=0.0.0.0 ollama serve')).toBeVisible();
  // It says where it looks and how often, and doesn't spin forever.
  const looking = screen.getByText(
    'Row-Bot looks for it at host.docker.internal:11434 every few seconds.',
  );
  expect(looking.querySelector('.spin')).toBeNull();
  expect(screen.getByRole('link', { name: 'Download Ollama' })).toHaveAttribute(
    'href',
    'https://ollama.com/download',
  );

  // Row-Bot's own download has nothing to set up in a container: its row
  // says so and offers a model server by its address instead.
  const download = screen
    .getByRole('list', {
      name: 'Ways to run models on the computer that runs Docker',
    })
    .querySelector<HTMLElement>('[data-way="row_bot"]')!;
  expect(download).toHaveTextContent(
    'Not in Docker: Row-Bot can’t run a model inside its container. Connect a model server by its address instead.',
  );
  expect(within(download).queryByRole('button')).toBeNull();
  expect(
    within(download).getByRole('link', { name: 'Add a model server' }),
  ).toHaveAttribute('href', '/settings/models?add=custom-endpoint&from=setup');
  // Nothing found, but in Docker Row-Bot's download can't lead.
  expect(download).not.toHaveAttribute('data-lead');
  expect(screen.queryByText('Recommended')).toBeNull();
});

it('names the port Ollama really answers on, not always its default (G20)', async () => {
  mock.controller.localModelRuntime.mockResolvedValue(localModels());
  mock.controller.localServers.mockResolvedValue({
    schema_version: 1,
    servers: [],
  });
  mock.controller.localRuntime.mockResolvedValue({
    ...runtime('running', ['qwen3.5:9b']),
    port: 11435,
  });
  show();
  fireEvent.click(
    await screen.findByRole('button', { name: /On this computer/ }),
  );
  const found = await screen.findByRole('region', {
    name: 'Found on this computer',
  });
  await waitFor(() => expect(found).toHaveTextContent('Ollama'));
  expect(found).toHaveTextContent('port 11435');
  expect(found).not.toHaveTextContent('port 11434');
});

it('Use on a model of a found server connects it and makes the model the default', async () => {
  mock.controller.localServers.mockResolvedValue(studio);
  mock.controller.connectLocalServer.mockResolvedValue({
    schema_version: 1,
    provider_id: 'custom_openai_lmstudio-1234',
    model_refs: [
      'model:custom_openai_lmstudio-1234:qwen3.8-27b',
      'model:custom_openai_lmstudio-1234:gemma-4',
    ],
  });
  const actions = show();
  fireEvent.click(screen.getByRole('button', { name: /On this computer/ }));
  fireEvent.click(await screen.findByRole('button', { name: /qwen3\.8-27b/ }));

  await waitFor(() =>
    expect(actions.choose).toHaveBeenCalledWith(
      'model:custom_openai_lmstudio-1234:qwen3.8-27b',
    ),
  );
  expect(mock.controller.connectLocalServer).toHaveBeenCalledWith(
    'lmstudio',
    1234,
    'qwen3.8-27b',
  );
});

it('a model Row-Bot downloaded is picked like any other and becomes the default', async () => {
  mock.controller.localModelRuntime.mockResolvedValue(localModels(true));
  const actions = show();
  const choices = screen.getByRole('group', {
    name: 'How should Row-Bot think?',
  });
  await within(choices).findByText('Qwen3.8 27B · 2-bit is ready');
  fireEvent.click(
    within(choices).getByRole('button', { name: /On this computer/ }),
  );
  fireEvent.click(
    screen.getByRole('button', {
      name: 'Set up Download with Row-Bot (llama.cpp)',
    }),
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Use Qwen3.8 27B · 2-bit' }),
  );

  await waitFor(() =>
    expect(actions.choose).toHaveBeenCalledWith(
      'model:custom_openai_llamacpp:qwen3.8-27b-q2',
    ),
  );
});

it('with no Ollama, the local row names the model Row-Bot can download itself', async () => {
  mock.controller.localRuntime.mockResolvedValue(runtime('not_installed'));
  mock.controller.localModelRuntime.mockResolvedValue(localModels());
  show();
  const row = await screen.findByRole('button', { name: /On this computer/ });
  await waitFor(() => expect(row).toHaveTextContent('fits this computer'));
  expect(row).not.toHaveTextContent('Ollama');
});

it('an installed Ollama is named on the local card, a missing one is not', async () => {
  mock.controller.localRuntime.mockResolvedValue(runtime('installed'));
  show();
  const row = await screen.findByRole('button', { name: /On this computer/ });
  await waitFor(() =>
    expect(row).toHaveTextContent('Ollama is installed · not running'),
  );
});

it('offers ChatGPT’s two ways in, the Codex sign-in first (C1)', async () => {
  show();
  fireEvent.click(screen.getByRole('button', { name: /With my subscription/ }));
  const ways = await screen.findByRole('list', {
    name: 'Ways to sign in to ChatGPT',
  });
  const [codex, official] = within(ways).getAllByRole('button');
  expect(codex).toHaveTextContent(
    'ChatGPT (Codex)Works on every plan, including Free · chat and pictures',
  );
  expect(codex).toHaveAttribute('aria-pressed', 'true');
  expect(official).toHaveTextContent(
    "ChatGPT (official)OpenAI's official programme · chat · Go, Plus, Pro, Business",
  );
  expect(
    screen.getByText('A paid ChatGPT plan makes pictures too.'),
  ).toBeVisible();
  fireEvent.click(official);
  expect(official).toHaveAttribute('aria-pressed', 'true');
  // The official programme is chat only.
  expect(screen.queryByText(/makes pictures too/)).toBeNull();
});
