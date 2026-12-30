import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import { LiveUpdates } from '../../api/live-updates';
import type {
  AgentRuntimeSettingsState,
  DefaultModelSnapshot,
  LiveFrame,
  ModelsSettingsState,
  ProviderLiveCard,
} from '../../api/types';
import { provideLive } from '../../live';
import { OverlayProvider } from '../../ui/overlays';
import { DefaultModelSession } from './DefaultModelSettings';
import ModelsPanel from './ModelsPanel';
import { settingsRows } from './model';
import SearchModelSetting from './SearchModelSetting';
import {
  SettingsDraftOwner,
  type SettingsMutationIO,
} from './SettingsSnapshotPanels';

const brain = 'model:codex:gpt-6-astra';
const vision = 'model:codex:gpt-6-astra';
const image = 'model:openai:gpt-image-2';
const video = 'model:xai:grok-imagine-video';
const option = (selection_ref: string, label: string, available = true) => ({
  selection_ref,
  provider_id: selection_ref.split(':')[1],
  label,
  source: 'saved_catalog',
  available,
  context_window: 272000,
  reason: '',
  billing: selection_ref.startsWith('model:codex:')
    ? ('subscription' as const)
    : ('pay_per_use' as const),
});
const baseState: ModelsSettingsState = {
  schema_version: 1,
  brain: {
    current_ref: brain,
    enabled: null,
    warning: '',
    options: [
      option(brain, 'GPT-6-Astra - ChatGPT / Codex'),
      option('model:codex:gpt-5.5', 'GPT-5.5 - ChatGPT / Codex'),
    ],
  },
  backup: {
    current_ref: '',
    enabled: false,
    warning: '',
    options: [
      option('model:openai:gpt-5-mini', 'GPT-5 mini - OpenAI'),
      option('model:codex:gpt-5.5', 'GPT-5.5 - ChatGPT / Codex'),
    ],
  },
  vision: {
    current_ref: vision,
    enabled: true,
    warning: '',
    options: [
      option(vision, 'GPT-6-Astra - ChatGPT / Codex'),
      option('model:openai:gpt-4.1', 'GPT-4.1 - OpenAI'),
    ],
  },
  image: {
    current_ref: image,
    enabled: true,
    warning: '',
    options: [
      option(image, 'gpt-image-2 - OpenAI'),
      option('model:openai:gpt-image-1.5', 'gpt-image-1.5 - OpenAI'),
    ],
  },
  video: {
    current_ref: video,
    enabled: true,
    warning: 'Current Video default is unavailable. Connect the provider.',
    options: [
      option(video, 'Grok Imagine Video - xAI', false),
      option('model:google:veo-3.1', 'Veo 3.1 - Google'),
    ],
  },
  camera_index: 0,
  context: {
    policy_kind: 'provider',
    selected_cap: null,
    native_max: 272000,
    effective_cap: 272000,
    warning: '',
  },
  freshness: 'fresh',
  generated_at: 1000,
  refresh_running: false,
};
const defaultSnapshot: DefaultModelSnapshot = {
  schema_version: 1,
  revision: 'a'.repeat(64),
  selection_ref: brain,
  provider_id: 'codex',
  model_id: 'gpt-6-astra',
  saved_state: 'saved',
  runtime_state: 'unknown',
};
const agent: AgentRuntimeSettingsState = {
  schema_version: 1,
  max_spawn_depth: 1,
  max_concurrent_children: 3,
  max_active_children_global: 8,
  child_timeout_seconds: 0,
};
const clientSnapshot = {
  handshake: { models: [], application_capabilities: [] as string[] },
};
function fixture(initial: ModelsSettingsState = baseState) {
  const state = structuredClone(initial);
  let saved = structuredClone(defaultSnapshot);
  let saves = 0;
  const controller = {
    modelsSettings: vi.fn(async () => structuredClone(state)),
    defaultModel: vi.fn(async () => structuredClone(saved)),
    agentRuntimeSettings: vi.fn(async () => structuredClone(agent)),
    // As the server: a review against an older revision is refused.
    reviewDefaultModel: vi.fn(async (body) => {
      if (body.settings_revision !== saved.revision)
        throw { code: 'revision_conflict' };
      return {
        ...body,
        operation: 'provider.default_model.save',
        action_digest: 'digest',
        nonce: 'review-nonce',
        snapshot: saved,
      };
    }),
    executeDefaultModel: vi.fn(async (review, _commandId) => {
      saves += 1;
      saved = {
        ...saved,
        selection_ref: `model:${review.provider_id}:${review.model_id}`,
        provider_id: review.provider_id,
        model_id: review.model_id,
        revision: String.fromCharCode(97 + saves).repeat(64),
      };
      state.brain.current_ref = saved.selection_ref!;
      return structuredClone(saved);
    }),
    defaultModelReceipt: vi.fn(async () => ({
      status: 'uncertain',
      selection: saved,
    })),
    updateModelSurface: vi.fn(
      async (body: {
        surface: 'vision' | 'image' | 'video' | 'backup';
        action: string;
        enabled?: boolean;
        selection_ref?: string;
        camera_index?: number;
        route?: string;
      }) => {
        if (body.action === 'enabled')
          state[body.surface].enabled = body.enabled;
        if (body.action === 'default')
          state[body.surface].current_ref = body.selection_ref ?? '';
        if (body.action === 'camera')
          state.camera_index = body.camera_index ?? 0;
        if (body.action === 'watch_route' && state.video_watch)
          state.video_watch.route = body.route ?? 'frames';
        return structuredClone(state);
      },
    ),
    updateModelContext: vi.fn(async (body: { cap: number | null }) => {
      state.context.selected_cap = body.cap;
      return structuredClone(state);
    }),
    saveAgentRuntimeSettings: vi.fn(async (body) => body),
    resetAgentRuntimeSettings: vi.fn(async () => structuredClone(agent)),
    refreshModelCameras: vi.fn(async () => ({ cameras: [0, 1] })),
    refreshModelsCatalog: vi.fn(async () => ({
      running: true,
      started: true,
      provider_id: '',
    })),
    liveProviderRefresh: vi.fn(async () => ({
      running: false,
      started: false,
      provider_id: '',
      ok: true,
      model_count: null,
      message: '',
    })),
    modelCatalogSummary: vi.fn(async () => ({
      schema_version: 1,
      revision: 'one',
      surface: 'chat',
      providers: [],
    })),
    modelCatalogPage: vi.fn(),
    localRuntime: vi.fn(async () => ({
      schema_version: 1,
      state: 'not_installed',
      platform: 'windows',
      download_url: 'https://ollama.com/download',
      on_this_computer: true,
      models: [],
    })),
    refreshChoices: vi.fn(async () => undefined),
    updateModelVisibility: vi.fn(async () => ({
      schema_version: 2,
      favourites: [],
    })),
    subscribe: vi.fn(() => () => undefined),
    getSnapshot: vi.fn(() => clientSnapshot),
  } as unknown as ClientController;
  return controller;
}
/** Every Models picker is the composer's searchable list (U12, B227). */
async function chooseDefault(name: RegExp, picker = 'Main model') {
  const button = await screen.findByRole('button', { name: picker });
  // A save in flight disables the pickers until it settles.
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
  const option = await screen.findByRole('option', { name });
  await act(async () => fireEvent.click(option));
}
/** Defaults › Search model (A1), from the saved Settings: a fresh profile's search model, downloaded. */
const searchDocuments = {
  availability: 'available' as const,
  indexed_documents: 4,
  active_embedding: 'Mixedbread Embed Large v1 (local)',
  processing_model: '',
  document_vectors: { state: 'current' as const, detail: 'Up to date.' },
  local_runtime: { state: 'cached' as const, detail: 'Downloaded.' },
  memory_index: { state: 'ready' as const, detail: 'Ready.' },
  embedding: {
    provider: 'local' as const,
    local_model: 'mxbai-large-v1',
    cloud_model: 'openai:text-embedding-3-small',
    dimension: null,
    auto_unload: false,
    runtime_state: 'cached_unknown' as const,
    local_options: [{ value: 'mxbai-large-v1', label: 'Mixedbread' }],
    cloud_options: [
      { value: 'openai:text-embedding-3-small', label: 'OpenAI small' },
    ],
  },
};
function searchMutation(): SettingsMutationIO {
  return {
    revision: 'a'.repeat(64),
    page: 'models',
    review: vi.fn(),
    execute: vi.fn(),
    receipt: vi.fn(),
    drafts: new SettingsDraftOwner(),
    onSnapshot: vi.fn(),
  };
}
function searchModel(part: 'row' | 'advanced') {
  return (
    <SearchModelSetting
      part={part}
      snapshot={searchDocuments}
      memories={18}
      mutation={searchMutation()}
    />
  );
}
function show(
  controller = fixture(),
  openExternal = vi.fn(),
  connections?: Parameters<typeof ModelsPanel>[0]['connections'],
) {
  const session = new DefaultModelSession();
  render(
    <MemoryRouter initialEntries={['/settings/models']}>
      <OverlayProvider>
        <ModelsPanel
          controller={controller}
          session={session}
          openExternal={openExternal}
          connections={connections}
          searchModel={searchModel}
        />
      </OverlayProvider>
    </MemoryRouter>,
  );
  return { controller, session, openExternal };
}
/** The floating notice that confirms a save (B258). */
async function notice(text: string | RegExp) {
  const notices = await screen.findByRole('region', { name: /Notifications/ });
  return within(notices.parentElement!).findByText(text);
}

it('says the main model picker lists your models first and where to star more (U10)', async () => {
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Main model' }));
  expect(
    await screen.findByText(
      'Your models come first. Star more in a provider or the Catalog below.',
    ),
  ).toBeVisible();
});

it('renders actual defaults and limits while leaving catalog rows unloaded', async () => {
  const { controller } = show();
  expect(
    await screen.findByRole('button', { name: 'Main model' }),
  ).toHaveTextContent('GPT-6-Astra');
  expect(
    screen.getByRole('button', { name: 'Vision model' }),
  ).toHaveTextContent('GPT-6-Astra');
  expect(screen.getByRole('button', { name: 'Image model' })).toHaveTextContent(
    'gpt-image-2',
  );
  expect(screen.getByRole('button', { name: 'Video model' })).toHaveTextContent(
    'Grok Imagine Video',
  );
  expect(
    screen.getByText(/Current Video default is unavailable/),
  ).toBeVisible();
  // A run has no step limit to set: it goes on while it makes progress (F31).
  expect(
    screen.queryByRole('spinbutton', { name: /Steps per run/ }),
  ).toBeNull();
  expect(
    screen.getByRole('spinbutton', { name: /Helpers at a time, per agent/ }),
  ).toHaveValue(3);
  // The catalog lists its providers; model rows wait for a provider or search.
  expect(controller.modelCatalogPage).not.toHaveBeenCalled();
  expect(
    screen.queryByText(
      /Readiness not checked|Runtime not checked|Brain draft|Review default/,
    ),
  ).not.toBeInTheDocument();
});

it.each([
  ['with the ways to watch videos', true],
  // Watch videos with shows once a native route can be chosen (W4): until then
  // its links lead to Vision.
  ['on a new profile', false],
])(
  'has a row for every Models result of Settings search, %s',
  async (_, ways) => {
    show(
      fixture({
        ...baseState,
        video_watch: ways ? structuredClone(watchChoices) : undefined,
      }),
    );
    await screen.findByRole('button', { name: 'Main model' });
    await screen.findByRole('spinbutton', { name: /How deep helpers go/ });
    const rendered = new Set(
      [
        ...document.querySelectorAll<HTMLElement>('[data-setting-anchor]'),
      ].flatMap((element) => element.dataset.settingAnchor!.split(' ')),
    );
    // The connected providers' rows belong to their own list (ProviderStatus).
    expect(
      settingsRows
        .filter(
          (row) =>
            row.leaf === 'models' &&
            !/^(providers-|custom-endpoints|connections$)/.test(row.anchor) &&
            !rendered.has(row.anchor),
        )
        .map((row) => row.label),
    ).toEqual([]);
  },
);

it('gives the four jobs one row each: name, purpose, switch, picker (B229)', async () => {
  show();
  await screen.findByRole('button', { name: 'Main model' });
  expect(screen.getByText('Chats, agents and workflows.')).toBeVisible();
  expect(
    screen.getByText('Reads images, screenshots and your camera.'),
  ).toBeVisible();
  expect(screen.getByText('Makes and edits pictures.')).toBeVisible();
  expect(
    screen.getByText('Makes short clips and animates pictures.'),
  ).toBeVisible();
  // The backup, Vision, Image and Video can be switched off; the main model can't.
  expect(
    screen.getAllByRole('switch').map((toggle) => toggle.ariaLabel),
  ).toEqual([
    'Enable backup model',
    'Enable vision',
    'Enable image',
    'Enable video',
    // The search model's own switch (A1).
    'Free memory when idle',
  ]);
  // No stray save line, no chip repeating the main model.
  expect(screen.queryByText(/Brain default saved/)).toBeNull();
  expect(screen.queryByTitle(/Default model:/)).toBeNull();
});

it('lists the search model with the other defaults, its index under it (A1)', async () => {
  show();
  await screen.findByRole('button', { name: 'Main model' });
  const defaults = screen
    .getByRole('heading', { name: 'Defaults' })
    .closest('section')!;
  expect(within(defaults).getByLabelText('Search model')).toHaveValue(
    'mxbai-large-v1',
  );
  expect(
    within(defaults).getByText('Finds your memories and documents.'),
  ).toBeVisible();
  expect(within(defaults).getByText('Downloaded')).toBeVisible();
  // Index health and the model's files wait under Search index, after Defaults.
  const index = screen.getByText('Search index').closest('details')!;
  expect(index).not.toHaveAttribute('open');
  expect(defaults.contains(index)).toBe(false);
  expect(
    within(index).getByRole('button', { name: 'Rebuild memory index' }),
  ).toBeInTheDocument();
});

it('says how much there is to choose, and from how many providers, in one status line (B229, U10)', async () => {
  show();
  await screen.findByRole('button', { name: 'Main model' });
  // ChatGPT / Codex, OpenAI and Google offer available models; the unavailable
  // xAI video model counts for neither.
  // It counts providers with a model to choose, so it never claims what
  // Settings › Providers counts as connected.
  expect(screen.getByText('6 models ready, from 3 providers')).toBeVisible();
  expect(screen.queryByText(/connected/)).toBeNull();
});

it('offers models for this computer from the page menu only when Ollama is not running (B117)', async () => {
  const user = userEvent.setup();
  const { controller, openExternal } = show();
  await screen.findByRole('button', { name: 'Main model' });
  await waitFor(() => expect(controller.localRuntime).toHaveBeenCalled());
  await user.click(screen.getByRole('button', { name: 'More model actions' }));
  await user.click(
    await screen.findByRole('menuitem', {
      name: 'Get models for this computer…',
    }),
  );
  expect(openExternal).toHaveBeenCalledWith('https://ollama.com/download');
  expect(controller.executeDefaultModel).not.toHaveBeenCalled();
});

it('leaves the download out of the page menu while Ollama runs (B117)', async () => {
  const user = userEvent.setup();
  const controller = fixture();
  vi.spyOn(controller, 'localRuntime').mockResolvedValue({
    schema_version: 1,
    state: 'running',
    platform: 'windows',
    download_url: 'https://ollama.com/download',
    on_this_computer: true,
    models: [],
  });
  show(controller);
  await screen.findByRole('button', { name: 'Main model' });
  await waitFor(() => expect(controller.localRuntime).toHaveBeenCalled());
  await user.click(screen.getByRole('button', { name: 'More model actions' }));
  expect(
    await screen.findByRole('menuitem', { name: 'Re-read model settings' }),
  ).toBeVisible();
  expect(
    screen.queryByRole('menuitem', { name: /Get models for this computer/ }),
  ).toBeNull();
});

it('leaves the download out on another device, where it would land on that device', async () => {
  const user = userEvent.setup();
  const controller = fixture();
  vi.spyOn(controller, 'localRuntime').mockResolvedValue({
    schema_version: 1,
    state: 'not_installed',
    platform: 'windows',
    download_url: 'https://ollama.com/download',
    on_this_computer: false,
    models: [],
  });
  show(controller);
  await screen.findByRole('button', { name: 'Main model' });
  await waitFor(() => expect(controller.localRuntime).toHaveBeenCalled());
  await user.click(screen.getByRole('button', { name: 'More model actions' }));
  expect(
    await screen.findByRole('menuitem', { name: 'Re-read model settings' }),
  ).toBeVisible();
  expect(
    screen.queryByRole('menuitem', { name: /Get models for this computer/ }),
  ).toBeNull();
});

it('re-reads the model settings from the page menu', async () => {
  const user = userEvent.setup();
  const { controller } = show();
  await screen.findByRole('button', { name: 'Main model' });
  expect(controller.modelsSettings).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole('button', { name: 'More model actions' }));
  await user.click(
    await screen.findByRole('menuitem', { name: 'Re-read model settings' }),
  );
  await waitFor(() =>
    expect(controller.modelsSettings).toHaveBeenCalledTimes(2),
  );
});

it('lets Vision follow the Brain from the top of its list (decision 11, B227)', async () => {
  const { controller } = show();
  fireEvent.click(await screen.findByRole('button', { name: 'Vision model' }));
  const list = await screen.findByRole('listbox', { name: 'Models' });
  const [first] = within(list).getAllByRole('option');
  expect(first).toHaveTextContent('Same as main model');
  // It names the model it follows.
  expect(first).toHaveTextContent('GPT-6-Astra');
  await act(async () => fireEvent.click(first));
  await waitFor(() =>
    expect(controller.updateModelSurface).toHaveBeenCalledWith({
      surface: 'vision',
      action: 'default',
      selection_ref: '',
    }),
  );
  expect(await notice('Vision now follows the main model')).toBeInTheDocument();
  expect(
    screen.getByRole('button', { name: 'Vision model' }),
  ).toHaveTextContent('Same as main model');
});

it('lists only the Vision choices, grouped by provider with how each is paid for (B227)', async () => {
  const { controller } = show();
  fireEvent.click(await screen.findByRole('button', { name: 'Vision model' }));
  const list = await screen.findByRole('listbox', { name: 'Models' });
  expect(
    within(list)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual([
    expect.stringContaining('Same as main model'),
    expect.stringContaining('GPT-6-Astra'),
    expect.stringContaining('GPT-4.1'),
  ]);
  // GPT-5.5 is a Brain choice the server did not offer for Vision.
  expect(within(list).queryByRole('option', { name: /GPT-5\.5/ })).toBeNull();
  expect(
    within(list).getByRole('group', { name: /ChatGPT \/ Codex/ }),
  ).toHaveTextContent('Subscription');
  expect(within(list).getByRole('group', { name: /OpenAI/ })).toHaveTextContent(
    'Pay per use',
  );
  fireEvent.change(screen.getByRole('combobox', { name: 'Search models' }), {
    target: { value: '4.1' },
  });
  expect(within(list).getAllByRole('option')).toHaveLength(1);
  await act(async () =>
    fireEvent.click(within(list).getByRole('option', { name: /GPT-4\.1/ })),
  );
  await waitFor(() =>
    expect(controller.updateModelSurface).toHaveBeenCalledWith({
      surface: 'vision',
      action: 'default',
      selection_ref: 'model:openai:gpt-4.1',
    }),
  );
  expect(
    await screen.findByRole('button', { name: 'Vision model' }),
  ).toHaveTextContent('GPT-4.1OpenAI · Pay per use');
  expect(await notice('Vision is now GPT-4.1')).toBeInTheDocument();
});

it('keeps an unset Image model unset and lists an unavailable Video model with its reason (B227)', async () => {
  const controller = fixture();
  const state = structuredClone(baseState);
  state.image.current_ref = '';
  state.video.options[0] = {
    ...state.video.options[0],
    unavailable_reason: 'configuration_required',
    reason: 'Connect this provider before using this model.',
  };
  vi.spyOn(controller, 'modelsSettings').mockResolvedValue(state);
  show(controller);
  const imagePicker = await screen.findByRole('button', {
    name: 'Image model',
  });
  expect(imagePicker).toHaveTextContent('Choose a model');
  fireEvent.click(imagePicker);
  await screen.findByRole('listbox', { name: 'Models' });
  // Only Vision can follow the Brain; Image and Video have no such row.
  expect(
    screen.queryByRole('option', { name: /Same as main model/ }),
  ).toBeNull();
  fireEvent.keyDown(screen.getByRole('combobox', { name: 'Search models' }), {
    key: 'Escape',
  });
  await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull());
  fireEvent.click(screen.getByRole('button', { name: 'Video model' }));
  const unavailable = await screen.findByRole('option', {
    name: /Grok Imagine Video/,
  });
  expect(unavailable).toHaveAttribute('aria-disabled', 'true');
  expect(unavailable).toHaveTextContent(
    'Connect this provider before using this model.',
  );
  fireEvent.click(unavailable);
  expect(controller.updateModelSurface).not.toHaveBeenCalled();
});

it('says a ChatGPT image model uses the plan’s limits faster than messages', async () => {
  const controller = fixture();
  const state = structuredClone(baseState);
  vi.spyOn(controller, 'modelsSettings').mockResolvedValue(state);
  show(controller);
  await screen.findByRole('button', { name: 'Image model' });
  expect(screen.queryByText(/ChatGPT plan’s limits/)).toBeNull();
  cleanup();
  state.image.current_ref = 'model:codex:gpt-image-2';
  state.image.options.push(
    option(state.image.current_ref, 'GPT Image 2 - ChatGPT'),
  );
  show(controller);
  expect(
    await screen.findByText(
      'Uses your ChatGPT plan’s limits, about 3–5 times a message.',
    ),
  ).toBeVisible();
});

it('reviews and saves the selected Brain default internally with the exact qualified identity', async () => {
  const { controller } = show();
  const select = await screen.findByRole('button', { name: 'Main model' });
  await chooseDefault(/GPT-5\.5/);
  await waitFor(() =>
    expect(controller.executeDefaultModel).toHaveBeenCalledTimes(1),
  );
  expect(controller.reviewDefaultModel).toHaveBeenCalledWith({
    settings_revision: 'a'.repeat(64),
    provider_id: 'codex',
    model_id: 'gpt-5.5',
  });
  await waitFor(() => expect(select).toHaveTextContent('GPT-5.5'));
  // The composer's picker offers the new default at once.
  expect(controller.refreshChoices).toHaveBeenCalled();
  expect(
    screen.queryByRole('button', { name: /receipt/i }),
  ).not.toBeInTheDocument();
});

it('confirms a Brain change with the floating notice, whose Undo saves the previous model back (B229)', async () => {
  const { controller } = show();
  await chooseDefault(/GPT-5\.5/);
  const confirmation = await notice('Main model is now GPT-5.5');
  const undo = within(confirmation.closest('li')!).getByRole('button', {
    name: 'Undo',
  });
  await act(async () => fireEvent.click(undo));
  // Undo reviews against the revision the first save left (F11).
  await waitFor(() =>
    expect(controller.reviewDefaultModel).toHaveBeenLastCalledWith({
      settings_revision: 'b'.repeat(64),
      provider_id: 'codex',
      model_id: 'gpt-6-astra',
    }),
  );
  expect(await notice('Main model changed back')).toBeInTheDocument();
  expect(controller.executeDefaultModel).toHaveBeenCalledTimes(2);
  expect(await controller.defaultModel()).toMatchObject({
    selection_ref: brain,
  });
  expect(screen.getByRole('button', { name: 'Main model' })).toHaveTextContent(
    'GPT-6-Astra',
  );
});

it('makes a Catalog row the main model only from its labelled ✓, and Undo puts the old one back on the server (F11)', async () => {
  const controller = fixture();
  vi.spyOn(controller, 'modelCatalogSummary').mockResolvedValue({
    schema_version: 1,
    revision: 'one',
    surface: 'chat',
    providers: [
      {
        provider_id: 'codex',
        display_name: 'ChatGPT / Codex',
        total: 1,
        ready: 1,
        pinned: 0,
      },
    ],
  });
  vi.spyOn(controller, 'modelCatalogPage').mockResolvedValue({
    schema_version: 1,
    revision: 'one',
    generated_at: 1000,
    freshness: 'fresh',
    total: 1,
    next_cursor: null,
    items: [
      {
        provider_id: 'codex',
        model_id: 'gpt-5.5',
        selection_ref: 'model:codex:gpt-5.5',
        display_name: 'GPT-5.5',
        provider_display_name: 'ChatGPT / Codex',
        categories: ['chat'],
        input_modalities: ['text'],
        output_modalities: ['text'],
        tool_calling: true,
        reasoning: null,
        context_window: 272000,
        installed: true,
        configured: true,
        runtime_ready: true,
        status_reason: '',
        runtime_mode: 'agent',
        source: 'saved_catalog',
        runtime_state: 'unknown',
        favourite_rank: null,
      },
    ],
  } as never);
  show(controller);
  fireEvent.click(
    await screen.findByRole('button', { name: 'Open ChatGPT / Codex' }),
  );
  // The star only adds it to your models; the ✓ says it makes it the main model.
  fireEvent.click(
    await screen.findByRole('button', { name: 'Add GPT-5.5 to your models' }),
  );
  await waitFor(() =>
    expect(controller.updateModelVisibility).toHaveBeenCalledOnce(),
  );
  expect(controller.executeDefaultModel).not.toHaveBeenCalled();
  const check = screen.getByRole('button', {
    name: 'Make GPT-5.5 the main model',
  });
  await waitFor(() => expect(check).toBeEnabled());
  fireEvent.click(check);
  const confirmation = await notice('Main model is now GPT-5.5');
  expect(await controller.defaultModel()).toMatchObject({
    selection_ref: 'model:codex:gpt-5.5',
  });
  await act(async () =>
    fireEvent.click(
      within(confirmation.closest('li')!).getByRole('button', {
        name: 'Undo',
      }),
    ),
  );
  expect(await notice('Main model changed back')).toBeInTheDocument();
  expect(await controller.defaultModel()).toMatchObject({
    selection_ref: brain,
  });
  expect(screen.getByRole('button', { name: 'Main model' })).toHaveTextContent(
    'GPT-6-Astra',
  );
  // Settings opened again reads the same main model.
  cleanup();
  show(controller);
  expect(
    await screen.findByRole('button', { name: 'Main model' }),
  ).toHaveTextContent('GPT-6-Astra');
});

it('says so when Undo could not put the main model back, and shows what is saved', async () => {
  const controller = fixture();
  show(controller);
  await chooseDefault(/GPT-5\.5/);
  const confirmation = await notice('Main model is now GPT-5.5');
  vi.spyOn(controller, 'reviewDefaultModel').mockRejectedValueOnce({
    code: 'model_configuration_unavailable',
  });
  await act(async () =>
    fireEvent.click(
      within(confirmation.closest('li')!).getByRole('button', {
        name: 'Undo',
      }),
    ),
  );
  expect(
    await notice("The main model wasn't changed back"),
  ).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Main model' })).toHaveTextContent(
    'GPT-5.5',
  );
});

it('updates media toggles, defaults, camera, context, and delegation through their typed owners', async () => {
  const { controller } = show();
  await screen.findByRole('button', { name: 'Image model' });
  fireEvent.click(screen.getByRole('switch', { name: 'Enable image' }));
  await waitFor(() =>
    expect(controller.updateModelSurface).toHaveBeenCalledWith({
      surface: 'image',
      action: 'enabled',
      enabled: false,
    }),
  );
  fireEvent.click(screen.getByRole('switch', { name: 'Enable image' }));
  await waitFor(() =>
    expect(controller.updateModelSurface).toHaveBeenLastCalledWith({
      surface: 'image',
      action: 'enabled',
      enabled: true,
    }),
  );
  await chooseDefault(/gpt-image-1\.5/, 'Image model');
  await waitFor(() =>
    expect(controller.updateModelSurface).toHaveBeenCalledWith({
      surface: 'image',
      action: 'default',
      selection_ref: 'model:openai:gpt-image-1.5',
    }),
  );
  await chooseDefault(/Veo 3\.1/, 'Video model');
  await waitFor(() =>
    expect(controller.updateModelSurface).toHaveBeenCalledWith({
      surface: 'video',
      action: 'default',
      selection_ref: 'model:google:veo-3.1',
    }),
  );
  // The camera list loads when its select is opened, not on page load.
  const camera = screen.getByRole('combobox', { name: 'Camera' });
  expect(controller.refreshModelCameras).not.toHaveBeenCalled();
  fireEvent.focus(camera);
  await waitFor(() =>
    expect(within(camera).getAllByRole('option')).toHaveLength(2),
  );
  expect(controller.refreshModelCameras).toHaveBeenCalledTimes(1);
  fireEvent.change(camera, { target: { value: '1' } });
  await waitFor(() =>
    expect(controller.updateModelSurface).toHaveBeenCalledWith({
      surface: 'vision',
      action: 'camera',
      camera_index: 1,
    }),
  );
  // The reading limit sits in Limits, with long work's (5.5.1).
  fireEvent.click(screen.getByText('Limits'));
  expect(
    screen.getByText(
      'GPT-6-Astra can read about 272,000 tokens at once, roughly 820 pages. Row-Bot uses all of it.',
    ),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('radio', { name: 'Limit…' }));
  const limit = screen.getByRole('spinbutton', { name: 'Limit in tokens' });
  fireEvent.change(limit, { target: { value: '65536' } });
  fireEvent.blur(limit);
  await waitFor(() =>
    expect(controller.updateModelContext).toHaveBeenCalledWith({
      cap: 65536,
    }),
  );
  fireEvent.click(screen.getByRole('radio', { name: 'Automatic' }));
  await waitFor(() =>
    expect(controller.updateModelContext).toHaveBeenLastCalledWith({
      cap: null,
    }),
  );
  const helpers = screen.getByRole('spinbutton', {
    name: /Helpers at a time, in total/,
  });
  fireEvent.change(helpers, { target: { value: '12' } });
  // Leaving the field saves it (decision 19); there is no Save button.
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull();
  fireEvent.blur(helpers);
  await waitFor(() =>
    expect(controller.saveAgentRuntimeSettings).toHaveBeenCalledWith(
      expect.objectContaining({
        max_active_children_global: 12,
        child_timeout_seconds: 0,
      }),
    ),
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Restore recommended defaults' }),
  );
  await waitFor(() =>
    expect(controller.resetAgentRuntimeSettings).toHaveBeenCalledTimes(1),
  );
});

it('shows Camera only under Vision while Vision is on (B229)', async () => {
  const { controller } = show();
  expect(
    await screen.findByRole('combobox', { name: 'Camera' }),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole('switch', { name: 'Enable vision' }));
  await waitFor(() =>
    expect(controller.updateModelSurface).toHaveBeenCalledWith({
      surface: 'vision',
      action: 'enabled',
      enabled: false,
    }),
  );
  expect(screen.queryByRole('combobox', { name: 'Camera' })).toBeNull();
  // A job that is off keeps its picker in view, but closed.
  expect(screen.getByRole('button', { name: 'Vision model' })).toBeDisabled();
  expect(await notice('Vision turned off')).toBeInTheDocument();
});

it('refreshes the catalog only from its status line and keeps its rows closed', async () => {
  const { controller } = show();
  await screen.findByRole('button', { name: 'Main model' });
  expect(controller.refreshModelsCatalog).not.toHaveBeenCalled();
  expect(screen.getByText(/^Updated /)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Refresh catalog' }));
  await waitFor(() =>
    expect(controller.refreshModelsCatalog).toHaveBeenCalledTimes(1),
  );
  expect(await notice('Model catalog refreshed.')).toBeInTheDocument();
  expect(controller.liveProviderRefresh).toHaveBeenCalled();
  expect(controller.modelCatalogPage).not.toHaveBeenCalled();
});

it('keeps only the original receipt action visible while a Brain save is uncertain', async () => {
  const controller = fixture();
  vi.spyOn(controller, 'executeDefaultModel').mockRejectedValue({
    code: 'operation_uncertain',
  });
  const receipt = vi
    .spyOn(controller, 'defaultModelReceipt')
    .mockResolvedValue({
      command_id: crypto.randomUUID(),
      status: 'uncertain',
      published: false,
      selection: defaultSnapshot,
    });
  show(controller);
  const selector = await screen.findByRole('button', {
    name: 'Main model',
  });
  await chooseDefault(/GPT-5\.5/);
  const button = await screen.findByRole('button', {
    name: 'Check the save',
  });
  expect(button).toBeVisible();
  expect(selector).toBeDisabled();
  receipt.mockResolvedValue({
    command_id: crypto.randomUUID(),
    status: 'completed',
    published: true,
    selection: { ...defaultSnapshot, selection_ref: 'model:codex:gpt-5.5' },
  });
  fireEvent.click(button);
  await waitFor(() => expect(button).not.toBeInTheDocument());
});

it("offers the page's one model list in the Brain picker, never a second list (B226)", async () => {
  const controller = fixture();
  // A composer-only entry must not reach the Brain picker: the page's list
  // and the save share one rule, so the picker never offers what it refuses.
  vi.spyOn(controller, 'getSnapshot').mockReturnValue({
    handshake: {
      models: [
        {
          provider_id: 'codex',
          model_ref: 'model:codex:composer-only',
          label: 'Composer Only - ChatGPT / Codex',
          available: true,
          billing: 'subscription',
        },
      ],
    },
  } as never);
  show(controller);
  const picker = await screen.findByRole('button', { name: 'Main model' });
  expect(picker).toHaveTextContent('ChatGPT / Codex · Subscription');
  fireEvent.click(picker);
  expect(
    await screen.findByRole('option', { name: /GPT-5\.5/ }),
  ).toBeInTheDocument();
  expect(screen.queryByRole('option', { name: /Composer Only/ })).toBeNull();
});

it('lists a pinned model without saved details with its reason and a catalog refresh (B226)', async () => {
  const controller = fixture();
  vi.spyOn(controller, 'modelsSettings').mockResolvedValue({
    ...structuredClone(baseState),
    brain: {
      ...structuredClone(baseState.brain),
      options: [
        ...structuredClone(baseState.brain.options),
        {
          ...option(
            'model:claude_subscription:claude-mystery',
            'Claude Mystery - Claude Subscription',
            false,
          ),
          unavailable_reason: 'metadata_missing',
          reason: 'No saved details for this model yet. Refresh the catalog.',
        },
      ],
    },
  });
  show(controller);
  fireEvent.click(await screen.findByRole('button', { name: 'Main model' }));
  const row = await screen.findByRole('option', { name: /Claude Mystery/ });
  expect(row).toHaveAttribute('aria-disabled', 'true');
  expect(row).toHaveTextContent('No saved details for this model yet.');
  fireEvent.click(screen.getByRole('button', { name: 'Refresh the catalog' }));
  await waitFor(() =>
    expect(controller.refreshModelsCatalog).toHaveBeenCalledTimes(1),
  );
  expect(controller.reviewDefaultModel).not.toHaveBeenCalled();
});

it('shows a newly signed-in provider’s models once its catalog refreshes, without Refresh (B411)', async () => {
  const frames: ((frame: LiveFrame) => void)[] = [];
  const live = new LiveUpdates(
    {
      async *observeLive(signal: AbortSignal) {
        while (!signal.aborted)
          yield await new Promise<LiveFrame>((resolve) => frames.push(resolve));
      },
    },
    () => Promise.resolve(),
  );
  const send = (revision: number, models: number) =>
    frames.shift()?.({
      epoch: 'server-a',
      revision,
      topics: {
        conversations: 0,
        runs: 0,
        approvals: 0,
        helpers: 0,
        processes: 0,
        monitor: 0,
        models,
        learning: 0,
      },
    });
  provideLive(live);
  live.start();
  try {
    const controller = fixture();
    show(controller);
    expect(
      await screen.findByText('6 models ready, from 3 providers'),
    ).toBeVisible();
    await waitFor(() => expect(frames).toHaveLength(1));
    act(() => void send(1, 0));
    await waitFor(() => expect(live.connected).toBe(true));
    const summaries = vi.mocked(controller.modelCatalogSummary).mock.calls
      .length;
    // ChatGPT / Codex signed in: the server refreshed its catalog by itself.
    const signedIn = structuredClone(baseState);
    signedIn.brain.options.push(
      option('model:xai_oauth:grok-5', 'Grok 5 - xAI Grok'),
    );
    vi.mocked(controller.modelsSettings).mockResolvedValue(signedIn);
    await waitFor(() => expect(frames).toHaveLength(1));
    act(() => void send(2, 1));

    expect(
      await screen.findByText('7 models ready, from 4 providers'),
    ).toBeVisible();
    // The Catalog section reads its providers again too.
    await waitFor(() =>
      expect(
        vi.mocked(controller.modelCatalogSummary).mock.calls.length,
      ).toBeGreaterThan(summaries),
    );
    expect(controller.refreshModelsCatalog).not.toHaveBeenCalled();
  } finally {
    live.stop();
  }
});

it('lists your models: every job’s stars, the main model marked, a star to take one out', async () => {
  const controller = fixture();
  vi.spyOn(controller, 'modelsSettings').mockResolvedValue({
    ...structuredClone(baseState),
    brain: {
      ...baseState.brain,
      options: [
        {
          ...option(brain, 'GPT-6-Astra - ChatGPT / Codex'),
          favourite_rank: 1,
        },
        option('model:codex:gpt-5.5', 'GPT-5.5 - ChatGPT / Codex'),
      ],
    },
    vision: {
      ...baseState.vision,
      options: [
        {
          ...option(vision, 'GPT-6-Astra - ChatGPT / Codex'),
          favourite_rank: 1,
        },
        {
          ...option('model:openai:gpt-4.1', 'GPT-4.1 - OpenAI'),
          favourite_rank: 2,
        },
      ],
    },
  });
  show(controller);
  const list = await screen.findByRole('list', { name: 'Your models' });
  expect(
    within(list)
      .getAllByRole('listitem')
      .map((row) => within(row).getByTitle(/^model:/).textContent),
  ).toEqual(['GPT-6-AstraMain model', 'GPT-4.1']);
  expect(list).toHaveTextContent('ChatGPT / Codex · chat, sees images');
  expect(list).toHaveTextContent('OpenAI · sees images');
  // Only a model that can chat can be the main model.
  expect(
    within(list).queryByRole('button', { name: 'Make GPT-4.1 the main model' }),
  ).toBeNull();
  fireEvent.click(
    within(list).getByRole('button', {
      name: 'Remove GPT-4.1 from your models',
    }),
  );
  await waitFor(() =>
    expect(controller.updateModelVisibility).toHaveBeenCalledWith({
      action: 'unfavourite',
      model_ref: 'model:openai:gpt-4.1',
    }),
  );
  await waitFor(() =>
    expect(controller.modelsSettings).toHaveBeenCalledTimes(2),
  );
});

it('makes a starred model the main model from Your models', async () => {
  const controller = fixture();
  const state = structuredClone(baseState);
  state.brain.options = state.brain.options.map((item, index) => ({
    ...item,
    favourite_rank: index + 1,
  }));
  vi.spyOn(controller, 'modelsSettings').mockResolvedValue(state);
  show(controller);
  const list = await screen.findByRole('list', { name: 'Your models' });
  fireEvent.click(
    within(list).getByRole('button', { name: 'Make GPT-5.5 the main model' }),
  );
  expect(await notice('Main model is now GPT-5.5')).toBeInTheDocument();
  expect(controller.executeDefaultModel).toHaveBeenCalledOnce();
});

it('lists one provider’s models in its sheet, without the catalog’s provider choice', async () => {
  const controller = fixture();
  vi.spyOn(controller, 'modelCatalogPage').mockResolvedValue({
    schema_version: 1,
    revision: 'one',
    surface: 'chat',
    total: 0,
    items: [],
    next_cursor: null,
  } as never);
  show(controller, vi.fn(), (models) => (
    <section aria-label="OpenAI sheet">
      {models({ provider_id: 'openai' } as ProviderLiveCard)}
    </section>
  ));
  const sheet = await screen.findByRole('region', { name: 'OpenAI sheet' });
  await waitFor(() =>
    expect(controller.modelCatalogPage).toHaveBeenCalledWith(
      'chat',
      'openai',
      '',
      undefined,
      expect.anything(),
    ),
  );
  expect(
    within(sheet).queryByRole('combobox', { name: 'Provider' }),
  ).toBeNull();
  expect(
    within(sheet).queryByRole('button', { name: 'All providers' }),
  ).toBeNull();
});

it('keeps the backup model off until it is switched on and chosen (#140)', async () => {
  const { controller } = show();
  const toggle = await screen.findByRole('switch', {
    name: 'Enable backup model',
  });
  expect(toggle).not.toBeChecked();
  expect(screen.getByRole('button', { name: 'Backup model' })).toBeDisabled();
  expect(screen.getByText("Answers when the main model can't.")).toBeVisible();
  fireEvent.click(toggle);
  await waitFor(() =>
    expect(controller.updateModelSurface).toHaveBeenCalledWith({
      surface: 'backup',
      action: 'enabled',
      enabled: true,
    }),
  );
  expect(await notice('Backup model turned on')).toBeInTheDocument();
  await chooseDefault(/GPT-5 mini/, 'Backup model');
  await waitFor(() =>
    expect(controller.updateModelSurface).toHaveBeenLastCalledWith({
      surface: 'backup',
      action: 'default',
      selection_ref: 'model:openai:gpt-5-mini',
    }),
  );
  expect(await notice('Backup model is now GPT-5 mini')).toBeInTheDocument();
  // Another provider than the main model, nothing local: no status line.
  expect(screen.queryByText(/Pick a model from another provider/)).toBeNull();
});

it('says where a message goes when a local main model has a cloud backup (#140)', async () => {
  const controller = fixture();
  const local = option('model:ollama:qwen3:8b', 'qwen3:8b - Ollama');
  const state = (backupRef: string, available = true) => ({
    ...structuredClone(baseState),
    brain: {
      ...structuredClone(baseState.brain),
      current_ref: local.selection_ref,
      options: [{ ...local, billing: 'local' as const }],
    },
    backup: {
      ...structuredClone(baseState.backup),
      enabled: true,
      current_ref: backupRef,
      options: [
        option('model:openai:gpt-5-mini', 'GPT-5 mini - OpenAI', available),
        {
          ...option('model:ollama:llama4', 'llama4 - Ollama'),
          billing: 'local' as const,
        },
      ],
    },
  });
  const read = vi.spyOn(controller, 'modelsSettings');
  read.mockResolvedValue(state('model:openai:gpt-5-mini'));
  show(controller);
  expect(
    await screen.findByText(
      "When Ollama can't answer, your message goes to OpenAI. Incognito chats stay local.",
    ),
  ).toBeVisible();
  cleanup();
  read.mockResolvedValue(state('model:ollama:llama4'));
  show(controller);
  expect(
    await screen.findByText(
      "Pick a model from another provider, so one outage doesn't stop both.",
    ),
  ).toBeVisible();
  cleanup();
  read.mockResolvedValue(state('model:openai:gpt-5-mini', false));
  show(controller);
  expect(
    await screen.findByText(
      "The backup model isn't ready. Reconnect its provider below.",
    ),
  ).toBeVisible();
  cleanup();
  // The main model became the backup: it can't stand in for itself.
  read.mockResolvedValue(state(local.selection_ref));
  show(controller);
  expect(
    await screen.findByText(
      'The backup is the same as the main model. Choose another.',
    ),
  ).toBeVisible();
});

it('in a container with no camera it offers none, and never Camera 1', async () => {
  clientSnapshot.handshake.application_capabilities.push('docker');
  try {
    const controller = fixture();
    vi.mocked(controller.refreshModelCameras).mockResolvedValue({
      cameras: [],
    } as never);
    show(controller);
    await waitFor(() =>
      expect(controller.refreshModelCameras).toHaveBeenCalled(),
    );
    await screen.findByText('No cameras found');
    expect(screen.queryByRole('combobox', { name: 'Camera' })).toBeNull();
    expect(screen.queryByText('Camera 1')).toBeNull();
  } finally {
    clientSnapshot.handshake.application_capabilities.pop();
  }
});

const watchChoices: NonNullable<ModelsSettingsState['video_watch']> = {
  route: 'frames',
  options: [
    {
      value: 'frames',
      label: 'Row-Bot’s frames',
      hint: 'On this computer; nothing is sent. Hears speech only, through the local transcript.',
      available: true,
    },
    {
      value: 'astra',
      label: 'GPT-6.3 Astra',
      hint: 'Sends the stretches it watches, picture and sound, to OpenAI, from about $0.20 a minute with sound; looking closer costs more.',
      summary: 'From about $0.20 a minute; looking closer costs more.',
      available: true,
      provider: 'openai',
    },
    {
      value: 'gemini',
      label: 'Gemini 3.8 Flash',
      hint: 'Needs your Google key: add it in Models first.',
      available: false,
      provider: 'google',
    },
  ],
};

it('shows no way to watch videos until a native route can be chosen (W4)', async () => {
  show();
  await screen.findByRole('button', { name: 'Vision model' });
  expect(
    screen.queryByRole('button', { name: 'Watch videos with' }),
  ).toBeNull();
  cleanup();

  // Offered, but its key isn't connected: nothing to choose yet, so no row.
  show(
    fixture({
      ...baseState,
      video_watch: {
        route: 'frames',
        options: watchChoices.options!.filter(
          (option) => option.value !== 'astra',
        ),
      },
    }),
  );
  await screen.findByRole('button', { name: 'Vision model' });
  expect(
    screen.queryByRole('button', { name: 'Watch videos with' }),
  ).toBeNull();
});

it('chooses how videos are watched, each choice saying what it sends and costs (W4, D4, D5)', async () => {
  const { controller } = show(
    fixture({ ...baseState, video_watch: structuredClone(watchChoices) }),
  );
  const choice = await screen.findByRole('button', {
    name: 'Watch videos with',
  });
  expect(choice).toHaveTextContent('Row-Bot’s frames');
  // Row-Bot's own frames send nothing, so the row says nothing more.
  expect(screen.queryByText(/to OpenAI/)).toBeNull();

  await act(async () => fireEvent.keyDown(choice, { key: 'Enter' }));
  expect(
    screen.getByRole('menuitem', { name: /Gemini 3\.8 Flash/ }),
  ).toHaveAttribute('aria-disabled', 'true');
  expect(screen.getByText(/Needs your Google key/)).toBeInTheDocument();
  await act(async () =>
    fireEvent.click(screen.getByRole('menuitem', { name: /GPT-6\.3 Astra/ })),
  );

  await waitFor(() =>
    expect(controller.updateModelSurface).toHaveBeenLastCalledWith({
      surface: 'vision',
      action: 'watch_route',
      route: 'astra',
    }),
  );
  expect(await notice('Videos are watched with GPT-6.3 Astra')).toBeVisible();
  expect(
    await screen.findByRole('button', { name: 'Watch videos with' }),
  ).toHaveTextContent('GPT-6.3 Astra');
  // Where the person decides, the cost stays in view (D5), in one short
  // line; Details gives the whole of it (W8).
  expect(
    screen.getByText('From about $0.20 a minute; looking closer costs more.'),
  ).toBeVisible();
  expect(screen.queryByText(/picture and sound, to OpenAI/)).toBeNull();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Details' })),
  );
  expect(
    screen.getByText(
      'Sends the stretches it watches, picture and sound, to OpenAI, from about $0.20 a minute with sound; looking closer costs more.',
    ),
  ).toBeVisible();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Less' })),
  );
  expect(screen.queryByText(/picture and sound, to OpenAI/)).toBeNull();
});

it('says the free tier once, with Details open or not (W8)', async () => {
  const freeTier =
    'Free tier: Google may use what you send to improve its products.';
  show(
    fixture({
      ...baseState,
      video_watch: {
        route: 'gemini',
        options: [
          watchChoices.options![0],
          {
            value: 'gemini',
            label: 'Gemini 3.8 Flash',
            hint: `Sends the stretch it watches, picture and sound, or a YouTube link, to Google, about $0.01 a minute. ${freeTier}`,
            summary: freeTier,
            available: true,
            provider: 'google',
          },
        ],
      },
    }),
  );
  await screen.findByRole('button', { name: 'Watch videos with' });
  const row = () =>
    screen.getByRole('button', { name: 'Details' }).closest('.settings-row')!;
  expect(row().textContent!.split('Free tier:')).toHaveLength(2);
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Details' })),
  );
  const open = screen
    .getByRole('button', { name: 'Less' })
    .closest('.settings-row')!;
  expect(open).toHaveTextContent('about $0.01 a minute.');
  expect(open.textContent!.split('Free tier:')).toHaveLength(2);
});

it('offers Astra on the ChatGPT plan with no price in dollars (W8)', async () => {
  show(
    fixture({
      ...baseState,
      video_watch: {
        route: 'astra_plan',
        options: [
          watchChoices.options![0],
          {
            value: 'astra_plan',
            label: 'GPT-6.3 Astra (ChatGPT plan)',
            hint: 'Sends still pictures of the stretches it watches to OpenAI. Uses your ChatGPT plan. Sound isn’t used on the ChatGPT plan.',
            summary: 'Uses your ChatGPT plan’s limits; no extra charge.',
            available: true,
            provider: 'chatgpt_siwc',
          },
        ],
      },
    }),
  );
  const choice = await screen.findByRole('button', {
    name: 'Watch videos with',
  });
  expect(choice).toHaveTextContent('GPT-6.3 Astra (ChatGPT plan)');
  expect(
    screen.getByText('Uses your ChatGPT plan’s limits; no extra charge.'),
  ).toBeVisible();
  expect(choice.closest('.settings-row')).not.toHaveTextContent(/\$/);
});
