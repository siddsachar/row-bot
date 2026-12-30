import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { useRef, useState } from 'react';
import { expect, it, vi } from 'vitest';
import type {
  ConversationModelStatus,
  ModelChoice,
  ReasoningView,
} from '../../api/types';
import ModelPicker from './ModelPicker';

const models: ModelChoice[] = [
  {
    provider_id: 'codex',
    model_ref: 'model:codex:gpt-5.6-sol',
    label: 'GPT-5.6-Sol - ChatGPT / Codex',
    available: true,
    billing: 'subscription',
  },
  {
    provider_id: 'openrouter',
    model_ref: 'model:openrouter:openai/gpt-5.6-sol',
    label: 'OpenAI: GPT-5.6 Sol - OpenRouter',
    available: true,
    billing: 'credits',
  },
  {
    provider_id: 'ollama',
    model_ref: 'model:ollama:qwen3.8:27b',
    label: 'qwen3.8:27b - Ollama Local',
    available: true,
    billing: 'local',
    execution_location: 'local',
  },
];

function show(
  current: string | undefined,
  status: ConversationModelStatus | null,
  extra: Partial<Parameters<typeof ModelPicker>[0]> = {},
) {
  const handlers = {
    onOpenChange: vi.fn(),
    onChoose: vi.fn(),
    onConnect: vi.fn(),
    onReconnect: vi.fn(),
    onManage: vi.fn(),
    onThinking: vi.fn(),
  };
  const view = render(
    <ModelPicker
      models={models}
      current={current}
      status={status}
      disabled={false}
      open={false}
      reasoning={null}
      thinkingLabel="Default"
      {...handlers}
      {...extra}
    />,
  );
  return { ...handlers, ...view };
}

const pill = () => screen.getByRole('button', { name: 'Model' });

it.each([
  ['local', '', 'Runs on this computer'],
  ['remote', 'Rack server', 'Runs through Rack server'],
  ['remote', '', 'Runs through your server'],
  ['cloud', '', 'Cloud model'],
] as const)(
  'says where the model runs, never the cloud for a server of yours (%s %s)',
  (execution_location, server_name, words) => {
    show('model:custom_openai_rack:qwen3.8', {
      state: 'ready',
      // Free to use, wherever it runs.
      local: true,
      execution_location,
      server_name,
    });
    expect(within(pill()).getByRole('img', { name: words })).toBeVisible();
    expect(within(pill()).getAllByRole('img')).toHaveLength(1);
  },
);

it('shows no place when Row-Bot does not know it', () => {
  show('model:plugin:qwen3.8', {
    state: 'ready',
    execution_location: 'unknown',
  });
  expect(within(pill()).queryByRole('img')).toBeNull();
});

it('carries a cloud or local glyph and never says Ready for an unavailable model (B115)', () => {
  const { rerender } = show('model:codex:gpt-5.6-sol', {
    state: 'ready',
    local: false,
    execution_location: 'cloud',
  });
  expect(
    within(pill()).getByRole('img', { name: 'Cloud model' }),
  ).toBeVisible();
  expect(pill()).toHaveTextContent('GPT-5.6-Sol');
  rerender(
    <ModelPicker
      models={models}
      current="model:ollama:qwen3.8:27b"
      status={{ state: 'ready', local: true, execution_location: 'local' }}
      disabled={false}
      open={false}
      onOpenChange={vi.fn()}
      onChoose={vi.fn()}
      reasoning={null}
      thinkingLabel="Default"
      onThinking={vi.fn()}
      onConnect={vi.fn()}
      onManage={vi.fn()}
    />,
  );
  expect(
    within(pill()).getByRole('img', { name: 'Runs on this computer' }),
  ).toBeVisible();
  rerender(
    <ModelPicker
      models={models}
      current="model:ollama:qwen3.8:27b"
      status={{
        state: 'unavailable',
        reason: "Ollama isn't running",
        fix: 'reconnect',
        local: true,
      }}
      disabled={false}
      open={false}
      onOpenChange={vi.fn()}
      onChoose={vi.fn()}
      reasoning={null}
      thinkingLabel="Default"
      onThinking={vi.fn()}
      onConnect={vi.fn()}
      onManage={vi.fn()}
    />,
  );
  expect(
    within(pill()).getByRole('img', { name: 'Unavailable' }),
  ).toBeVisible();
  expect(within(pill()).queryByText('Ready')).toBeNull();
  expect(pill()).toHaveAccessibleDescription(
    "Model: qwen3.8:27b · Unavailable — Ollama isn't running",
  );
});

it('says why on the unavailable pill when it is focused, without opening the picker', async () => {
  const reason =
    "This server didn't pass Row-Bot's check. Probe it again in Settings › Models";
  const { onOpenChange } = show(
    'model:custom_openai_vllm:qwen3-0.6b',
    { state: 'unavailable', reason, fix: 'choose', local: true },
    {
      models: [
        {
          provider_id: 'custom_openai_vllm',
          model_ref: 'model:custom_openai_vllm:qwen3-0.6b',
          label: 'qwen3-0.6b - vLLM',
          available: false,
          unavailable_reason: 'unavailable',
          billing: 'local',
        },
      ],
    },
  );
  act(() => pill().focus());
  expect(await screen.findByRole('tooltip')).toHaveTextContent(
    `Model: qwen3-0.6b · Unavailable — ${reason}`,
  );
  expect(pill()).toHaveAccessibleDescription(
    `Model: qwen3-0.6b · Unavailable — ${reason}`,
  );
  expect(onOpenChange).not.toHaveBeenCalled();
});

it('shows a model waiting for its check as one to write to, and says so when asked', () => {
  show('model:custom_openai_vllm:qwen3-0.6b', {
    state: 'checking',
    reason: 'Row-Bot is checking this model. You can send your message now',
    fix: null,
    local: true,
  });
  expect(within(pill()).queryByRole('img', { name: 'Unavailable' })).toBeNull();
  expect(pill()).toHaveAccessibleDescription(
    'Model: qwen3-0.6b · Row-Bot is checking this model. You can send your message now',
  );
});

it('says Chat only when tools are off', () => {
  show(
    'model:codex:gpt-5.6-sol',
    { state: 'ready', local: false },
    { runtimeMode: 'chat_only' },
  );
  expect(within(pill()).getByText('Chat only')).toBeVisible();
});

it('asks to choose a model when none is chosen yet', () => {
  show(undefined, {
    state: 'missing',
    reason: 'No model chosen yet',
    fix: 'choose',
  });
  expect(pill()).toHaveTextContent('Choose a model');
  expect(pill()).toHaveAccessibleDescription('No model chosen yet');
});

it('opens with the reason and one fix for an unavailable model', async () => {
  const handlers = show(
    'model:ollama:qwen3.8:27b',
    {
      state: 'unavailable',
      reason: "Ollama isn't running",
      fix: 'reconnect',
      local: true,
    },
    { open: true },
  );
  const banner = await screen.findByRole('status');
  expect(banner).toHaveTextContent(
    "qwen3.8:27b · Unavailable — Ollama isn't running",
  );
  await act(async () =>
    fireEvent.click(within(banner).getByRole('button', { name: 'Reconnect' })),
  );
  expect(handlers.onReconnect).toHaveBeenCalledTimes(1);
  expect(
    within(banner).getByRole('button', { name: 'Choose another model' }),
  ).toBeVisible();
});

it('tags each route with how it is paid for (U13)', async () => {
  show('model:codex:gpt-5.6-sol', { state: 'ready' }, { open: true });
  const list = await screen.findByRole('listbox', { name: 'Models' });
  const groups = within(list).getAllByRole('group');
  expect(
    groups.map((group) => group.getAttribute('aria-labelledby')),
  ).toHaveLength(3);
  expect(within(list).getByText('Subscription')).toBeVisible();
  expect(within(list).getByText('Credits')).toBeVisible();
  expect(within(list).getByText('Local · free')).toBeVisible();
});

// F10: favourites first, hidden models under "More models".
const local = (
  name: string,
  extra: Partial<ModelChoice> = {},
): ModelChoice => ({
  provider_id: 'ollama',
  model_ref: `model:ollama:${name}`,
  label: `${name} - Ollama Local`,
  available: true,
  billing: 'local',
  execution_location: 'local',
  ...extra,
});
const shelf: ModelChoice[] = [
  models[0],
  local('gemma3:4b'),
  local('llama3.1:8b', { favourite_rank: 2 }),
  local('mistral:7b'),
  local('qwen3:8b', { favourite_rank: 1 }),
];
const names = (list: HTMLElement) =>
  within(list)
    .getAllByRole('option')
    .map((option) => option.textContent ?? '');
const groupNames = (list: HTMLElement) =>
  within(list)
    .getAllByRole('group')
    .map(
      (group) =>
        document.getElementById(group.getAttribute('aria-labelledby')!)
          ?.textContent,
    );

it('lists your models first in their order, then the providers', async () => {
  show(
    'model:codex:gpt-5.6-sol',
    { state: 'ready' },
    {
      open: true,
      models: shelf,
    },
  );
  const list = await screen.findByRole('listbox', { name: 'Models' });
  expect(groupNames(list)[0]).toBe('Your models');
  const rows = names(list);
  expect(rows[0]).toMatch(/^qwen3:8b/);
  expect(rows[1]).toMatch(/^llama3\.1:8b/);
  // Each starred model appears once; the others stay in their provider group.
  expect(rows.filter((row) => row.startsWith('qwen3:8b'))).toHaveLength(1);
  expect(rows.some((row) => row.startsWith('gemma3:4b'))).toBe(true);
  expect(rows.some((row) => row.startsWith('More models'))).toBe(false);
});

it('stars or unstars a model from its row, by pointer or keyboard', async () => {
  const onVisibility = vi.fn();
  show(
    'model:codex:gpt-5.6-sol',
    { state: 'ready' },
    {
      open: true,
      models: shelf,
      onVisibility,
    },
  );
  // A pointer's way in (hidden from assistive tech, which uses Shift+F10).
  const star = await screen.findByRole('button', {
    name: 'Add mistral:7b to your models',
    hidden: true,
  });
  await act(async () => fireEvent.click(star));
  expect(onVisibility).toHaveBeenCalledWith(
    expect.objectContaining({ model_ref: 'model:ollama:mistral:7b' }),
    'favourite',
  );

  // Keyboard: highlight a starred model, then Shift+F10 unstars it.
  const search = screen.getByRole('combobox', { name: 'Search models' });
  fireEvent.change(search, { target: { value: 'llama3' } });
  await act(async () => {
    fireEvent.keyDown(search, { key: 'F10', shiftKey: true });
  });
  expect(onVisibility).toHaveBeenLastCalledWith(
    expect.objectContaining({ model_ref: 'model:ollama:llama3.1:8b' }),
    'unfavourite',
  );
});

it('has no row star where a list only chooses', async () => {
  show(
    'model:codex:gpt-5.6-sol',
    { state: 'ready' },
    {
      open: true,
      models: shelf,
    },
  );
  await screen.findByRole('listbox', { name: 'Models' });
  expect(
    screen.queryByRole('button', { name: /your models$/, hidden: true }),
  ).toBeNull();
});

it('offers a ready personal model with a Personal tag; it can be starred like any model (Learning, D11)', async () => {
  const onVisibility = vi.fn();
  const personal = local('row-bot-personal-v1:ab12cd34', {
    label: 'Personal model v1 - Ollama Local',
    personal: true,
  });
  show(
    'model:codex:gpt-5.6-sol',
    { state: 'ready' },
    { open: true, models: [...shelf, personal], onVisibility },
  );
  const list = await screen.findByRole('listbox', { name: 'Models' });
  const row = within(list).getByRole('option', { name: /^Personal model v1/ });
  expect(row).toHaveTextContent('Personal');
  expect(row).not.toHaveTextContent('row-bot-personal');
  await act(async () =>
    fireEvent.click(
      await screen.findByRole('button', {
        name: 'Add Personal model v1 to your models',
        hidden: true,
      }),
    ),
  );
  expect(onVisibility).toHaveBeenCalledWith(
    expect.objectContaining({ model_ref: personal.model_ref }),
    'favourite',
  );
});

it('with stars, lists your models first and every other model you can choose under its provider (R8)', async () => {
  show(
    'model:ollama:qwen3:8b',
    { state: 'ready' },
    { open: true, models: shelf },
  );
  const list = await screen.findByRole('listbox', { name: 'Models' });
  // No search needed: the other connected models show at once, starred first.
  expect(groupNames(list)).toEqual([
    'Your models',
    'ChatGPT / CodexConnectedSubscription',
    'Ollama LocalConnectedRuns on this computerLocal · free',
  ]);
  expect(names(list).some((row) => row.startsWith('gemma3:4b'))).toBe(true);
  expect(screen.queryByRole('button', { name: /Browse/ })).toBeNull();
});

it('lists the providers with nothing starred, and the current model wherever it is', async () => {
  show(
    'model:codex:gpt-5.6-sol',
    { state: 'ready' },
    { open: true, models: shelf },
  );
  const list = await screen.findByRole('listbox', { name: 'Models' });
  expect(names(list).some((row) => row.startsWith('GPT-5.6-Sol'))).toBe(true);
});

it('typing also searches every connected provider’s models, beyond the listed ones', async () => {
  vi.useFakeTimers();
  try {
    const search = vi.fn(async () => [
      {
        provider_id: 'groq',
        model_ref: 'model:groq:openai/gpt-oss-120b',
        label: 'gpt-oss-120b - Groq',
        available: true,
        billing: null,
      },
      // Already listed: shown once, where it is.
      { ...models[1] },
    ]);
    const { onChoose } = show(
      'model:codex:gpt-5.6-sol',
      { state: 'ready' },
      { open: true, search },
    );
    const field = screen.getByRole('combobox', { name: 'Search models' });
    fireEvent.change(field, { target: { value: 'gpt' } });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(search).toHaveBeenCalledWith('gpt', expect.any(AbortSignal));
    const list = screen.getByRole('listbox', { name: 'Models' });
    expect(groupNames(list).at(-1)).toBe('All models');
    const found = within(list).getByRole('option', { name: /gpt-oss-120b/ });
    expect(found).toHaveTextContent('Groq');
    // The listed OpenRouter route of GPT-5.6 Sol folds under ChatGPT's, once.
    expect(names(list).filter((row) => row.includes('GPT-5.6'))).toEqual([
      'GPT-5.6-SolChatGPT / Codex · Subscription',
    ]);
    fireEvent.click(found);
    expect(onChoose).toHaveBeenCalledWith(
      expect.objectContaining({ model_ref: 'model:groq:openai/gpt-oss-120b' }),
    );
  } finally {
    vi.useRealTimers();
  }
});

// §4.4: one model, many routes. Display only; each route keeps its own ref.
const routes: ModelChoice[] = [
  {
    provider_id: 'openrouter',
    model_ref: 'model:openrouter:openai/gpt-5.6-sol',
    label: 'OpenAI: GPT-5.6 Sol - OpenRouter',
    available: true,
    billing: 'credits',
  },
  {
    provider_id: 'openai',
    model_ref: 'model:openai:gpt-5.6-sol',
    label: 'GPT-5.6 Sol - OpenAI',
    available: true,
    billing: 'pay_per_use',
  },
  models[0],
  {
    provider_id: 'openrouter',
    model_ref: 'model:openrouter:meta/llama-5',
    label: 'Meta: Llama 5 - OpenRouter',
    available: true,
    billing: 'credits',
  },
  {
    provider_id: 'together',
    model_ref: 'model:together:nvidia/llama-5',
    label: 'NVIDIA Llama 5 - Together',
    available: true,
    billing: 'pay_per_use',
  },
];
const type = (value: string) =>
  fireEvent.change(screen.getByRole('combobox', { name: 'Search models' }), {
    target: { value },
  });

it('a search folds one model from several providers into one row, your plan first', async () => {
  const { onChoose } = show(
    undefined,
    { state: 'ready' },
    { open: true, models: routes },
  );
  const list = await screen.findByRole('listbox', { name: 'Models' });
  type('sol');
  const row = within(list).getByRole('option', { name: /GPT-5\.6/ });
  expect(names(list)).toEqual(['GPT-5.6-SolChatGPT / Codex · Subscription']);
  expect(row).toHaveAccessibleDescription('+2 routes');

  // Your plan, then the maker's own API, then a router.
  const chip = screen.getByRole('button', { name: '+2 routes', hidden: true });
  await act(async () => fireEvent.click(chip));
  expect(chip).toHaveAttribute('aria-expanded', 'true');
  const shown = within(list)
    .getAllByRole('option')
    .map((option) => option.getAttribute('aria-label'));
  expect(shown).toEqual([
    null,
    'GPT-5.6-Sol via OpenAI',
    'GPT-5.6-Sol via OpenRouter',
  ]);
  fireEvent.click(
    within(list).getByRole('option', { name: 'GPT-5.6-Sol via OpenRouter' }),
  );
  expect(onChoose).toHaveBeenCalledWith(
    expect.objectContaining({
      model_ref: 'model:openrouter:openai/gpt-5.6-sol',
    }),
  );

  // Two makers' models of one name stay apart.
  type('llama');
  expect(names(list)).toHaveLength(2);
  expect(
    screen.queryByRole('button', { name: /routes/, hidden: true }),
  ).toBeNull();
});

it('a model folds with its maker’s own route, behind hosts and other spellings (I8)', async () => {
  const route = (provider_id: string, id: string): ModelChoice => ({
    provider_id,
    model_ref: `model:${provider_id}:${id}`,
    label: `${id} - ${provider_id}`,
    available: true,
    billing: 'pay_per_use',
  });
  show(
    undefined,
    { state: 'ready' },
    {
      open: true,
      models: [
        route('google', 'gemini-4-argon'),
        route('openrouter', 'google/gemini-4-argon'),
        route('requesty', 'vertex/gemini-4-argon@eu'),
        route('moonshot', 'kimi-k3.1-pro'),
        route('openrouter', 'moonshotai/kimi-k3.1-pro'),
        route('requesty', 'moonshot/kimi-k3.1-pro'),
        route('groq', 'openai/gpt-oss-120b'),
        route('requesty', 'groq/openai/gpt-oss-120b'),
      ],
    },
  );
  const list = await screen.findByRole('listbox', { name: 'Models' });
  type('oss');
  expect(names(list)).toHaveLength(1);
  expect(within(list).getByRole('option')).toHaveAccessibleDescription(
    '+1 route',
  );
  type('argon');
  expect(names(list)).toHaveLength(1);
  expect(within(list).getByRole('option')).toHaveAccessibleDescription(
    '+2 routes',
  );
  type('kimi');
  expect(names(list)).toHaveLength(1);
  expect(within(list).getByRole('option')).toHaveAccessibleDescription(
    '+2 routes',
  );
});

it('a provider’s other hosts and regions of a model stay rows of their own', async () => {
  const route = (provider_id: string, id: string): ModelChoice => ({
    provider_id,
    model_ref: `model:${provider_id}:${id}`,
    label: `${id} - ${provider_id}`,
    available: true,
    billing: 'pay_per_use',
  });
  show(
    undefined,
    { state: 'ready' },
    {
      open: true,
      models: [
        route('openai', 'gpt-5.6-sol'),
        route('requesty', 'openai/gpt-5.6-sol'),
        route('requesty', 'azure/gpt-5.6-sol@eastus'),
        route('requesty', 'azure/gpt-5.6-sol@swedencentral'),
      ],
    },
  );
  const list = await screen.findByRole('listbox', { name: 'Models' });
  type('sol');
  // OpenAI with one Requesty route, then Requesty's two Azure regions apart.
  expect(names(list)).toHaveLength(3);
  expect(
    screen.getAllByRole('button', { name: /routes?$/, hidden: true }),
  ).toHaveLength(1);
  expect(
    screen.getByRole('button', { name: '+1 route', hidden: true }),
  ).toBeInTheDocument();
});

it('a model that can’t use tools says Chat only before it is chosen (I15)', async () => {
  show(
    undefined,
    { state: 'ready' },
    {
      open: true,
      models: [
        {
          provider_id: 'huggingface',
          model_ref: 'model:huggingface:aisingapore/Gemma-SEA-LION-v4-27B-IT',
          label: 'Gemma SEA-LION - Hugging Face',
          available: true,
          billing: 'pay_per_use',
          chat_only: true,
        },
      ],
    },
  );
  const list = await screen.findByRole('listbox', { name: 'Models' });
  expect(within(list).getByRole('option')).toHaveTextContent('Chat only');
});

it('the current route is the one shown, and the right arrow opens the others', async () => {
  show(
    'model:openrouter:openai/gpt-5.6-sol',
    { state: 'ready' },
    { open: true, models: routes },
  );
  const list = await screen.findByRole('listbox', { name: 'Models' });
  type('sol');
  const row = within(list).getByRole('option', { name: /GPT-5\.6/ });
  expect(row).toHaveTextContent('OpenRouter · Credits');
  expect(row).toHaveAttribute('data-current', 'true');

  const field = screen.getByRole('combobox', { name: 'Search models' });
  await act(async () => fireEvent.keyDown(field, { key: 'ArrowRight' }));
  expect(within(list).getAllByRole('option')).toHaveLength(3);
  expect(row).toHaveAttribute('aria-selected', 'true');
  await act(async () => fireEvent.keyDown(field, { key: 'ArrowDown' }));
  expect(
    within(list).getByRole('option', {
      name: 'OpenAI: GPT-5.6 Sol via ChatGPT / Codex',
    }),
  ).toHaveAttribute('aria-selected', 'true');
  // From a route, the arrow folds them away again and returns to the row.
  await act(async () => fireEvent.keyDown(field, { key: 'ArrowRight' }));
  expect(within(list).getAllByRole('option')).toHaveLength(1);
  expect(row).toHaveAttribute('aria-selected', 'true');
});

it('Connect on a model whose provider is not connected opens that provider', async () => {
  const { onConnect } = show(
    'model:codex:gpt-5.6-sol',
    { state: 'ready' },
    {
      open: true,
      models: [
        ...models,
        {
          provider_id: 'anthropic',
          model_ref: 'model:anthropic:claude-opus-5-5',
          label: 'Claude Opus 5.5 - Anthropic API',
          available: false,
          unavailable_reason: 'configuration_required',
          billing: 'pay_per_use',
        },
      ],
    },
  );
  // The row itself connects it: no control nested in an option (V7).
  const row = await screen.findByRole('option', { name: /Claude Opus 5\.5/ });
  expect(row).not.toHaveAttribute('aria-disabled');
  expect(within(row).queryByRole('button')).toBeNull();
  fireEvent.click(row);
  expect(onConnect).toHaveBeenCalledWith('anthropic');
});

it('the keyboard reaches a model to connect and Enter connects it (V7)', async () => {
  const { onConnect } = show(
    'model:codex:gpt-5.6-sol',
    { state: 'ready' },
    {
      open: true,
      models: [
        {
          provider_id: 'anthropic',
          model_ref: 'model:anthropic:claude-opus-5-5',
          label: 'Claude Opus 5.5 - Anthropic API',
          available: false,
          unavailable_reason: 'configuration_required',
          billing: 'pay_per_use',
        },
      ],
    },
  );
  const field = await screen.findByRole('combobox', { name: 'Search models' });
  const row = screen.getByRole('option', { name: /Claude Opus 5\.5/ });
  await act(async () => fireEvent.keyDown(field, { key: 'ArrowDown' }));
  expect(row).toHaveAttribute('aria-selected', 'true');
  await act(async () => fireEvent.keyDown(field, { key: 'Enter' }));
  expect(onConnect).toHaveBeenCalledWith('anthropic');
});

it('says new chats start on a Thinking level only right after it is chosen here', () => {
  const note = 'New chats with this model start here too.';
  const reasoning = (selection: ReasoningView['selection']): ReasoningView => ({
    model_ref: 'model:ollama:qwen3.8:27b',
    capability_revision: 'one',
    available: true,
    selection,
    choices: [
      { selection: { kind: 'provider_default' }, label: 'Provider default' },
      { selection: { kind: 'effort', effort: 'low' }, label: 'Low' },
      { selection: { kind: 'effort', effort: 'high' }, label: 'High' },
    ],
    supports_budget: false,
    budget_min: 0,
    budget_max: 0,
    stale: false,
  });
  const low = reasoning({ kind: 'effort', effort: 'low' });
  const picker = (view: ReasoningView, open = true, onThinking = vi.fn()) => (
    <ModelPicker
      models={models}
      current="model:ollama:qwen3.8:27b"
      status={{ state: 'ready', local: true }}
      disabled={false}
      open={open}
      onOpenChange={vi.fn()}
      onChoose={vi.fn()}
      reasoning={view}
      thinkingLabel="Thinking"
      onThinking={onThinking}
      onConnect={vi.fn()}
      onManage={vi.fn()}
    />
  );
  // A chat that already starts on Low says nothing about it.
  const { rerender } = render(picker(low));
  expect(screen.queryByText(note)).toBeNull();

  const onThinking = vi.fn();
  rerender(picker(reasoning({ kind: 'provider_default' }), true, onThinking));
  fireEvent.click(screen.getByRole('radio', { name: 'Low' }));
  expect(onThinking).toHaveBeenCalledWith({ kind: 'effort', effort: 'low' });
  rerender(picker(low, true, onThinking));
  expect(screen.getByText(note)).toBeVisible();

  // Closing the picker forgets it: reopened, the chat is simply on Low.
  rerender(picker(low, false, onThinking));
  rerender(picker(low, true, onThinking));
  expect(screen.queryByText(note)).toBeNull();

  fireEvent.click(screen.getByRole('radio', { name: 'High' }));
  rerender(
    picker(reasoning({ kind: 'effort', effort: 'high' }), true, onThinking),
  );
  expect(screen.getByText(note)).toBeVisible();
  fireEvent.click(screen.getByRole('radio', { name: 'Default' }));
  rerender(picker(reasoning({ kind: 'provider_default' }), true, onThinking));
  expect(screen.queryByText(note)).toBeNull();
});

function Anchored() {
  const [open, setOpen] = useState(false);
  const field = useRef<HTMLDivElement>(null);
  const plus = useRef<HTMLButtonElement>(null);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Model under the title
      </button>
      <button type="button" ref={plus}>
        Add files and more
      </button>
      <div ref={field} />
      <ModelPicker
        models={models}
        current="model:codex:gpt-5.6-sol"
        status={{ state: 'ready', local: false }}
        disabled={false}
        open={open}
        onOpenChange={setOpen}
        onChoose={vi.fn()}
        reasoning={null}
        thinkingLabel="Default"
        onThinking={vi.fn()}
        onConnect={vi.fn()}
        onManage={vi.fn()}
        anchor={field}
        returnFocusTo={() => plus.current}
      />
    </>
  );
}

it('gives focus back to what opened a picker over the field, such as a phone header’s model (B1)', async () => {
  render(<Anchored />);
  const opener = screen.getByRole('button', { name: 'Model under the title' });
  opener.focus();
  await act(async () => fireEvent.click(opener));
  const picker = screen.getByRole('dialog', { name: 'Choose a model' });
  expect(
    within(picker).getByRole('combobox', { name: 'Search models' }),
  ).toHaveFocus();
  await act(async () =>
    fireEvent.keyDown(within(picker).getByRole('combobox'), {
      key: 'Escape',
    }),
  );
  expect(screen.queryByRole('dialog')).toBeNull();
  await waitFor(() => expect(opener).toHaveFocus());
  // Never the composer's + it would otherwise go back to.
  expect(
    screen.getByRole('button', { name: 'Add files and more' }),
  ).not.toHaveFocus();
});

it('opens a local model’s own settings from the picker, and offers none for a cloud model', () => {
  const onModelSettings = vi.fn();
  const { onOpenChange, rerender } = show(
    'model:ollama:qwen3.8:27b',
    { state: 'ready', local: true },
    { open: true, onModelSettings },
  );

  fireEvent.click(
    screen.getByRole('button', { name: 'Settings for qwen3.8:27b' }),
  );

  expect(onModelSettings).toHaveBeenCalledWith('model:ollama:qwen3.8:27b');
  expect(onOpenChange).toHaveBeenCalledWith(false);
  rerender(
    <ModelPicker
      models={models}
      current="model:codex:gpt-5.6-sol"
      status={{ state: 'ready', local: false }}
      disabled={false}
      open
      onOpenChange={vi.fn()}
      onChoose={vi.fn()}
      onConnect={vi.fn()}
      onManage={vi.fn()}
      onModelSettings={onModelSettings}
      onThinking={vi.fn()}
      reasoning={null}
      thinkingLabel="Default"
    />,
  );
  expect(screen.queryByRole('button', { name: /^Settings for/ })).toBeNull();
});

it("offers Chat only where it says the model can't use tools, and only then", () => {
  const reason =
    "It can't use tools; switch to Chat only or choose another model";
  const status = {
    state: 'unavailable',
    reason,
    fix: 'choose',
    local: true,
  } as const;
  const onChatOnly = vi.fn();
  const chatOnly = models.map((model) =>
    model.provider_id === 'ollama' ? { ...model, chat_only: true } : model,
  );
  const { onOpenChange, unmount } = show('model:ollama:qwen3.8:27b', status, {
    models: chatOnly,
    runtimeMode: 'agent',
    open: true,
    onChatOnly,
  });
  fireEvent.click(screen.getByRole('button', { name: 'Switch to Chat only' }));
  expect(onChatOnly).toHaveBeenCalledOnce();
  expect(onOpenChange).toHaveBeenCalledWith(false);
  unmount();
  // A model that is unavailable for another reason has no such way out.
  show('model:ollama:qwen3.8:27b', status, { open: true, onChatOnly });
  expect(
    screen.queryByRole('button', { name: 'Switch to Chat only' }),
  ).toBeNull();
});

it.each(['codex', 'chatgpt_siwc', 'claude_subscription', 'xai_oauth'])(
  'offers to sign in again when the account behind %s stopped working',
  async (provider) => {
    const { onReconnect } = show(
      `model:${provider}:some-model`,
      { state: 'unavailable', reason: "It isn't connected", fix: 'reconnect' },
      { open: true },
    );
    const banner = await screen.findByRole('status');
    await act(async () =>
      fireEvent.click(
        within(banner).getByRole('button', { name: 'Sign in again' }),
      ),
    );
    expect(onReconnect).toHaveBeenCalledTimes(1);
  },
);

it('the tip on the model says what the icon before its name means', () => {
  show('model:custom_openai_den:qwen', {
    state: 'ready',
    local: false,
    execution_location: 'remote',
    server_name: 'Den server',
  });
  expect(
    within(pill()).getByRole('img', { name: 'Runs through Den server' }),
  ).toBeVisible();
  expect(pill()).toHaveAccessibleDescription(
    'Model: qwen · Runs through Den server',
  );
});
