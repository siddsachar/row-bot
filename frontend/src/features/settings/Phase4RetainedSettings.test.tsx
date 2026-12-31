import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { useState } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type {
  AccountAuthCommand,
  AccountAuthSnapshot,
  SettingsMutationReceipt,
  SettingsMutationRequest,
  SettingsMutationReview,
  SettingsSnapshot,
  UpdateSnapshot,
} from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { setPlace } from '../../api/place';
import { setMemoryLimit } from '../../api/server-memory';
import { OverlayProvider } from '../../ui/overlays';
import { ThemeProvider } from '../../ui/theme';
import { settingsRows, type SettingsLeafId } from './model';
import SettingRoute from './SettingRoute';
import Phase4RetainedSettings, {
  type Phase4RetainedSetting,
} from './Phase4RetainedSettings';
import {
  AccountsSnapshotPanel,
  ComputerUseSetup,
  DocumentModelSetting,
  DreamCycleGroup,
  PreferencesSnapshotPanel,
  SettingsDraftOwner,
  SystemSnapshotPanel,
  TrackerSnapshotPanel,
  ToolConfigurationSnapshot,
  ToolOffering,
  VoiceSnapshotPanel,
  type SettingsMutationIO,
} from './SettingsSnapshotPanels';
import { ComputerUseSetupCard } from './ComputerUseSetupCard';
import type { SearchHealthRead } from '../knowledge/SearchHealth';
import SearchModelSetting, { SearchModelMoved } from './SearchModelSetting';
import { SettingsGroup } from './anatomy';

const INSTALL_NOTE =
  'Computer use uses the open-source Cua Driver 0.64.4, downloaded from GitHub when you choose Install. Row-Bot runs it with its telemetry and update check off, and uses only its window, input and accessibility tools.';
const account = {
  account_id: 'github' as const,
  enabled: null,
  configured: false,
  authentication_state: 'not_configured' as const,
  credential: null,
  operations: [],
  read_operations: [],
  post_operations: [],
  engage_operations: [],
};
const snapshot = {
  schema_version: 1,
  revision: 'settings-a',
  buddy: {
    availability: 'available',
    enabled: true,
    visible: true,
    placement: 'docked',
    collapsed: false,
    personality: 'default',
    personality_description: 'Helpful local companion',
    bubble_verbosity: 'normal',
    hatch_prompt: '',
    pack_id: 'classic',
    personality_options: [{ value: 'default', label: 'Default' }],
    bubble_options: [{ value: 'normal', label: 'Normal' }],
    packs: [],
  },
  voice: {
    availability: 'available',
    runtime: {
      talk_provider: 'local',
      talk_model: 'small',
      dictation_provider: 'local',
      dictation_model: 'base',
      speech_output_provider: 'local',
      speech_output_model: 'kokoro',
      realtime_model: 'gpt-realtime-2-mini',
      realtime_voice: 'alloy',
      captions_enabled: true,
    },
    local: {
      whisper_model: 'base',
      sensevoice_path_configured: false,
      runtime_state: 'cached_unknown',
    },
    tts: {
      installed: true,
      voice: 'af_heart',
      speed: 1,
      language_voices: {
        es: 'ef_dora',
        fr: 'ff_siwis',
        hi: 'hf_alpha',
        it: 'if_sara',
        pt: 'pf_dora',
      },
    },
    live_providers: [
      {
        id: 'openai',
        label: 'OpenAI Realtime',
        company: 'OpenAI',
        price: 'about $0.10 a minute',
        price_checked: '22 Nov 2026',
        available: true,
        reason: 'available',
      },
      {
        id: 'gemini',
        label: 'Gemini Live',
        company: 'Google',
        price: 'about $0.02 a minute',
        price_checked: '22 Nov 2026',
        available: false,
        reason: 'realtime_key_missing',
      },
    ],
    talk_providers: [{ value: 'local', label: 'Local' }],
    dictation_providers: [{ value: 'local', label: 'Local' }],
    speech_output_providers: [{ value: 'local', label: 'Local' }],
    whisper_options: [{ value: 'base', label: 'Base' }],
    realtime_voice_options: [{ value: 'alloy', label: 'Alloy' }],
    tts_voice_options: [{ value: 'af_heart', label: 'Heart' }],
    language: {
      options: [
        { value: 'auto', label: 'Detect automatically' },
        { value: 'ar', label: 'Arabic' },
        { value: 'en', label: 'English' },
        { value: 'fr', label: 'French' },
        { value: 'de', label: 'German' },
        { value: 'hi', label: 'Hindi' },
        { value: 'it', label: 'Italian' },
        { value: 'pt', label: 'Portuguese' },
        { value: 'es', label: 'Spanish' },
      ],
      spoken: ['en', 'es', 'fr', 'hi', 'it', 'pt'],
      voice_options: [
        {
          language: 'es',
          label: 'Spanish',
          options: [
            { value: 'ef_dora', label: 'Dora (female)' },
            { value: 'em_alex', label: 'Alex (male)' },
          ],
        },
        {
          language: 'fr',
          label: 'French',
          options: [{ value: 'ff_siwis', label: 'Siwis (female)' }],
        },
      ],
      notices: [],
    },
  },
  system: {
    availability: 'available',
    workspace: {
      label: 'Workspace',
      configured: true,
      exists: true,
      in_use: 'Workspace',
    },
    shell: {
      available: true,
      enabled: true,
      blocked_patterns: 'format c:',
      allow_data_folder: false,
    },
    browser: {
      available: true,
      enabled: true,
      runtime_state: 'cached_unknown',
    },
    computer_use: {
      available: true,
      enabled: false,
      runtime_state: 'cached_unknown',
      screen_actions_available: true,
      platform: 'windows' as const,
      system_binary_configured: false,
      status_message: 'Computer use is off.',
      remediation: '',
      install_note: INSTALL_NOTE,
    },
    file_operations: {
      available: true,
      enabled: true,
      selected: ['read_file'],
      options: ['read_file', 'write_file', 'file_delete'],
    },
    tunnel: {
      provider: 'ngrok',
      credential: {
        configured: true,
        source: 'keyring',
        fingerprint: 'must-not-render',
      },
      runtime_state: 'not_checked',
      active_count: null,
      main_app_enabled: false,
      main_app_url: null,
    },
    remote_access: {
      listen_mode: 'local_only',
      configured_origins: ['http://127.0.0.1'],
      host_admission_managed_externally: false,
      tailscale_state: 'not_checked',
    },
    mobile_access: {
      availability: 'available',
      active_devices: 0,
      active_sessions: 1,
    },
    logging: { level: 'INFO', directory_available: true },
  },
  tracker: {
    availability: 'available',
    tool_available: true,
    enabled: true,
    items: [
      {
        tracker_id: 'water',
        name: 'Water',
        kind: 'counter',
        unit: 'glasses',
        icon: '💧',
        entry_count: 4,
        last_event_at: '2026-09-14T18:42:00+01:00',
      },
    ],
    total_entries: 4,
  },
  knowledge: {
    availability: 'available',
    memory_available: true,
    memory_enabled: true,
    entities: 2,
    relations: 1,
    entity_types: [{ kind: 'person', count: 2 }],
    connected_components: 1,
    largest_component: 2,
    isolated_entities: 0,
  },
  wiki: {
    availability: 'available',
    enabled: true,
    vault_path: 'D:/Wiki',
    path_state: 'available',
    articles: 2,
    conversations: 1,
  },
  documents: {
    availability: 'available',
    indexed_documents: 12,
    active_embedding: 'Qwen3 0.6B (local)',
    document_vectors: {
      state: 'current',
      detail: 'Saved document vectors match the selected embedding setting.',
    },
    local_runtime: {
      state: 'cached',
      detail: 'Available in the local cache.',
    },
    memory_index: {
      state: 'pending',
      detail: 'Saved knowledge has pending semantic projection work.',
    },
    embedding: {
      provider: 'local',
      local_model: 'qwen3-0.6b',
      cloud_model: 'openai:text-embedding-3-small',
      dimension: null,
      auto_unload: true,
      runtime_state: 'cached_unknown',
      local_options: [{ value: 'qwen3-0.6b', label: 'Qwen3' }],
      cloud_options: [
        {
          value: 'openai:text-embedding-3-small',
          label: 'OpenAI small',
        },
      ],
    },
  },
  tools: {
    availability: 'available',
    external_loading_mode: 'auto',
    items: [
      {
        tool_id: 'web_search',
        label: 'Web Search',
        available: true,
        enabled: true,
        configured_fields: ['provider'],
        credentials: [
          {
            label: 'Search API key',
            name: 'api_key',
            configured: true,
            source: 'keyring',
            fingerprint: 'must-not-render',
          },
        ],
      },
    ],
  },
  accounts: {
    availability: 'available',
    github: {
      ...account,
      configured: true,
      authentication_state: 'saved_unchecked',
      credential: {
        configured: true,
        source: 'keyring',
        fingerprint: 'must-not-render',
      },
    },
    gmail: {
      ...account,
      account_id: 'gmail',
      enabled: true,
      operations: ['search_gmail'],
    },
    calendar: {
      ...account,
      account_id: 'calendar',
      enabled: false,
      operations: ['search_events'],
    },
    x: {
      ...account,
      account_id: 'x',
      enabled: true,
      read_operations: ['x_search'],
      post_operations: ['x_post_tweet'],
      engage_operations: ['x_like'],
    },
    outlook_mail: { ...account, account_id: 'outlook_mail', enabled: false },
    outlook_calendar: {
      ...account,
      account_id: 'outlook_calendar',
      enabled: false,
    },
    google_drive: { ...account, account_id: 'google_drive', enabled: false },
    google_docs: { ...account, account_id: 'google_docs', enabled: false },
    google_sheets: { ...account, account_id: 'google_sheets', enabled: false },
    google_tasks: { ...account, account_id: 'google_tasks', enabled: false },
  },
  utilities: {
    availability: 'available',
    items: [
      {
        utility_id: 'calculator',
        label: 'Calculator',
        description: 'Evaluate local arithmetic.',
        available: true,
        enabled: true,
      },
      {
        utility_id: 'timer',
        label: 'Timer',
        description: 'Set lightweight local timers.',
        available: true,
        enabled: null,
      },
    ],
  },
  plugins: {
    availability: 'available',
    total: 0,
    installed: 0,
    enabled: 0,
    items: [],
  },
  preferences: {
    availability: 'available',
    identity: {
      name: 'Row-Bot',
      personality: '',
      personality_max_length: 200,
      self_improvement_enabled: false,
    },
    window_mode: 'native',
    dream_cycle: {
      enabled: false,
      window_start: 1,
      window_end: 5,
      last_run: null,
      last_summary: '',
    },
    updates: {
      current_version: '1.0.0',
      channel: 'stable',
      last_check: null,
      last_success: null,
      runtime_state: 'cached',
    },
    migration: { available: false, sources: [] },
  },
  learning: {
    availability: 'available',
    enabled: false,
    paused: false,
    sources: { my_chats: true, workflows_and_goals: true, past_chats: true },
    apply_mode: 'ask_first',
    monthly_token_limit: 2_000_000,
    experimental: false,
    train_in_quiet_hours: true,
    train_where: 'this_computer',
    has_data: false,
  },
} satisfies SettingsSnapshot;

let mutation: SettingsMutationIO;
/** Models › Defaults › Search model, as the Models page shows it: its rows, then Search index. */
function SearchModel({
  snapshot: documents,
  mutation: io,
  memories = 0,
  readHealth,
}: {
  snapshot: SettingsSnapshot['documents'];
  mutation: SettingsMutationIO;
  memories?: number | null;
  readHealth?: SearchHealthRead;
}) {
  return (
    <>
      <SettingsGroup title="Defaults">
        <SearchModelSetting
          part="row"
          snapshot={documents}
          memories={memories}
          mutation={io}
          readHealth={readHealth}
        />
      </SettingsGroup>
      <SearchModelSetting
        part="advanced"
        snapshot={documents}
        memories={memories}
        mutation={io}
      />
    </>
  );
}
beforeEach(() => {
  sessionStorage.clear();
  mutation = {
    revision: snapshot.revision,
    page: 'voice',
    review: vi.fn(
      async (
        request: SettingsMutationRequest,
      ): Promise<SettingsMutationReview> => ({
        schema_version: 1,
        operation: 'settings.update',
        settings_revision: request.settings_revision,
        page: request.page,
        field: request.field,
        value_summary: 'saved locally',
        secret: false,
        action_digest: 'a'.repeat(64),
        review_id: 'review-a',
      }),
    ),
    execute: vi.fn(
      async (
        request,
        _review,
        commandId,
      ): Promise<SettingsMutationReceipt> => ({
        command_id: commandId,
        status: 'completed',
        settings_revision: 'settings-b',
        snapshot: {
          ...snapshot,
          revision: 'settings-b',
          voice: {
            ...snapshot.voice,
            runtime: {
              ...snapshot.voice.runtime,
              talk_model: String(request.value),
            },
          },
        },
      }),
    ),
    receipt: vi.fn(),
    drafts: new SettingsDraftOwner(),
    onSnapshot: vi.fn(),
  };
});

function renderSetting(setting: Phase4RetainedSetting | 'accounts') {
  // Access reads and writes the System snapshot page.
  mutation.page = setting === 'access' ? 'system' : setting;
  return render(
    <MemoryRouter>
      <OverlayProvider>
        {setting === 'accounts' ? (
          // Accounts are apps now; each app's settings show its account.
          <AccountsSnapshotPanel
            snapshot={snapshot.accounts}
            mutation={mutation}
          />
        ) : (
          <Phase4RetainedSettings
            setting={setting}
            snapshot={snapshot}
            mutation={mutation}
            selectedConversationId="conversation-a"
          />
        )}
      </OverlayProvider>
    </MemoryRouter>,
  );
}
/** Browser and computer use keep their reviewed setup behind "Set up…". */
function openSetup() {
  fireEvent.click(screen.getByRole('button', { name: 'Set up…' }));
  return screen.getByRole('dialog', { name: 'Browser and computer use' });
}
/** A save is confirmed by the floating notice (B258). */
function notice(text: string | RegExp) {
  return screen.findByText(text, { selector: '.toast *' });
}

afterEach(() => {
  setPlace(null);
  setMemoryLimit(null);
});

it('Voice says what runs where: this computer, or only the speech model on the Row-Bot server (U7)', () => {
  renderSetting('voice');
  expect(
    screen.getByText('On this computer keeps your voice private.'),
  ).toBeVisible();
  cleanup();
  setPlace({ kind: 'hosted', host_name: 'PikaPods' });
  renderSetting('voice');
  expect(
    screen.getAllByRole('option', { name: 'Whisper · on your Row-Bot server' }),
  ).toHaveLength(2);
  expect(
    screen.getByText(
      'Download the speech model to your Row-Bot server to talk',
    ),
  ).toBeVisible();
  // The audio does travel to the server: say so, not that it stays private.
  expect(
    screen.getByText(
      'Your voice goes only to your Row-Bot server at PikaPods, never to a speech service.',
    ),
  ).toBeVisible();
  expect(
    within(screen.getByRole('region', { name: 'Set up voice' })).getByText(
      'Each downloads once to your Row-Bot server at PikaPods.',
    ),
  ).toBeVisible();
  expect(document.body).not.toHaveTextContent(/private|offline/);
  expect(document.body).not.toHaveTextContent(/this computer/);
  cleanup();
  setPlace({ kind: 'server' });
  renderSetting('voice');
  expect(
    screen.getByText(
      'Your voice goes only to the computer Row-Bot runs on, never to a speech service.',
    ),
  ).toBeVisible();
  expect(document.body).not.toHaveTextContent(/this computer/);
});

it('renders real voice controls without probing a device or provider', async () => {
  renderSetting('voice');
  expect(screen.getByLabelText('Listen with')).toHaveValue('local');
  // The provider select says where it runs (B258).
  expect(
    screen.getAllByRole('option', { name: 'Whisper · on this computer' }),
  ).toHaveLength(2);
  // The speech model isn't downloaded here: the header says what to do, and Set up voice is the one place to install.
  expect(
    screen.getByText('Download the speech model to talk on this computer'),
  ).toBeVisible();
  // The size is picked under Speech models; Set up voice is the one place to install it.
  expect(screen.getByLabelText('Speech model')).toHaveValue('base');
  expect(
    screen.getByText('Set up voice, above, installs the size picked here.'),
  ).toBeVisible();
  expect(
    screen.getAllByRole('button', { name: /^Install Whisper/ }),
  ).toHaveLength(1);
  // Listen with offers speech-to-text only: OpenAI Realtime is Live voice's.
  expect(
    within(screen.getByLabelText('Listen with'))
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['Whisper · on this computer']);
  expect(document.body).not.toHaveTextContent('Realtime Talk online');
  expect(screen.queryByLabelText('Fall back to this computer')).toBeNull();
  expect(screen.queryByLabelText('Start automatically')).toBeNull();
  expect(screen.queryByLabelText('Provider voice')).toBeNull();
  // Read aloud says what speaks it; there is no switch that does nothing.
  expect(
    screen.getByText(
      'Replies you read aloud, Talk’s answers and voice-note replies speak with Kokoro, on this computer.',
    ),
  ).toBeVisible();
  expect(screen.getByLabelText('Voice')).toHaveValue('af_heart');
  // Speech speed in steps, Normal at 1.
  const speed = screen.getByRole('radiogroup', { name: 'Speech speed' });
  expect(within(speed).getByRole('radio', { name: 'Normal' })).toBeChecked();
  expect(
    within(speed)
      .getAllByRole('radio')
      .map((radio) => radio.textContent),
  ).toEqual(['0.75×', 'Normal', '1.25×', '1.5×']);
  expect(screen.queryByLabelText('Read replies aloud')).toBeNull();
  expect(screen.queryByLabelText('Auto-speak voice responses')).toBeNull();
  fireEvent.click(screen.getByText('Advanced'));
  // Advanced lists what is downloaded, to remove: Kokoro here, not the Whisper still to install.
  expect(screen.getByText('Kokoro')).toBeVisible();
  expect(screen.queryByText('Whisper base')).toBeNull();
  // SenseVoice, not installed, is a model row like Moonshine's.
  expect(screen.getByText('SenseVoice Small')).toBeVisible();
  expect(
    screen.getByText(/About 940 MB download from ModelScope/),
  ).toBeVisible();
  // Live voice: each front's price, who hears the audio, and whether its key is saved.
  expect(screen.getByText('Key saved')).toBeVisible();
  expect(screen.getByText('Needs your Google API key')).toBeVisible();
  expect(
    screen.getByText(
      /About \$0\.02 a minute \(Google’s prices, 22 Nov 2026\)\. Your voice, the chat’s recent messages, the agent profile’s name and a few related memories go to Google \(no memories in an incognito chat\)\./,
    ),
  ).toBeVisible();
  expect(
    screen.queryByRole('button', {
      name: /OpenAI Realtime API key/,
    }),
  ).toBeNull();
  // OpenAI Realtime's voice and model sit under Live voice, whatever Talk listens with.
  expect(screen.getByLabelText('Realtime voice')).toBeVisible();
  const model = screen.getByLabelText('Realtime model');
  expect(model).toHaveValue('gpt-realtime-2-mini');
  fireEvent.change(model, { target: { value: 'gpt-realtime-2' } });
  fireEvent.blur(model);
  // Nothing probes a device.
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        field: 'runtime.realtime_model',
        value: 'gpt-realtime-2',
      }),
      expect.any(AbortSignal),
    ),
  );
  expect(
    screen.getByRole('link', { name: 'Open conversation voice' }),
  ).toHaveAttribute('href', '/conversations/conversation-a');
  expect(document.body).not.toHaveTextContent('must-not-render');
});

it('keeps OpenAI Realtime’s voice under Live voice and hides uninstalled local TTS controls', () => {
  mutation.page = 'voice';
  render(
    <MemoryRouter>
      <VoiceSnapshotPanel
        snapshot={{
          ...snapshot.voice,
          tts: { ...snapshot.voice.tts, installed: false },
        }}
        conversationId="conversation-a"
        mutation={mutation}
      />
    </MemoryRouter>,
  );
  expect(screen.getByLabelText('Live captions')).toBeChecked();
  expect(
    within(
      screen.getByRole('radiogroup', { name: 'When you pause' }),
    ).getByRole('radio', { name: 'Balanced' }),
  ).toBeChecked();
  expect(screen.getByLabelText('Realtime voice')).toHaveValue('alloy');
  // Kokoro's install waits in Set up voice at the top, not in Read aloud.
  const setup = screen.getByRole('region', { name: 'Set up voice' });
  expect(within(setup).getByText('Voice')).toBeVisible();
  expect(screen.queryByLabelText('Speech speed')).toBeNull();
  const install = screen.getByRole('button', { name: 'Install Kokoro TTS' });
  expect(install).toHaveTextContent('Install');
  fireEvent.click(install);
  expect(mutation.review).toHaveBeenCalledWith(
    expect.objectContaining({
      page: 'voice',
      field: 'tts.install',
      value: true,
    }),
    expect.any(AbortSignal),
  );
});

it('Set up voice installs what Talk and Read aloud still need, then goes away (audit #1)', () => {
  mutation.page = 'voice';
  const voice = (whisper: boolean, kokoro: boolean) => (
    <MemoryRouter>
      <VoiceSnapshotPanel
        snapshot={{
          ...snapshot.voice,
          local: { ...snapshot.voice.local, whisper_installed: whisper },
          tts: { ...snapshot.voice.tts, installed: kokoro },
        }}
        conversationId="conversation-a"
        mutation={mutation}
      />
    </MemoryRouter>
  );
  const view = render(voice(false, false));
  const setup = screen.getByRole('region', { name: 'Set up voice' });
  // One place to install both, and not again further down.
  expect(
    within(setup).getByRole('button', { name: /^Install Whisper/ }),
  ).toBeVisible();
  expect(
    screen.getAllByRole('button', { name: /^Install Whisper/ }),
  ).toHaveLength(1);
  expect(
    screen.getAllByRole('button', { name: 'Install Kokoro TTS' }),
  ).toHaveLength(1);
  fireEvent.click(
    within(setup).getByRole('button', { name: /^Install Whisper/ }),
  );
  expect(mutation.review).toHaveBeenCalledWith(
    expect.objectContaining({ page: 'voice', field: 'whisper.install' }),
    expect.any(AbortSignal),
  );
  view.rerender(voice(true, false));
  expect(
    within(screen.getByRole('region', { name: 'Set up voice' })).queryByRole(
      'button',
      { name: /^Install Whisper/ },
    ),
  ).toBeNull();
  view.rerender(voice(true, true));
  expect(screen.queryByRole('region', { name: 'Set up voice' })).toBeNull();
});

function renderVoiceWith(speechTest: (signal: AbortSignal) => Promise<Blob>) {
  mutation.page = 'voice';
  const controller = {
    speechTest,
    dictationCapability: async () => ({ wake_reason: 'not_this_computer' }),
  } as unknown as ClientController;
  return render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <MemoryRouter>
        <OverlayProvider>
          <Phase4RetainedSettings
            setting="voice"
            snapshot={snapshot}
            mutation={mutation}
            selectedConversationId="conversation-a"
          />
        </OverlayProvider>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
}

it('plays Test voice in this browser instead of a reviewed host action', async () => {
  const original = {
    create: URL.createObjectURL,
    revoke: URL.revokeObjectURL,
  };
  const revoke = vi.fn();
  URL.createObjectURL = vi.fn(() => 'blob:voice-test');
  URL.revokeObjectURL = revoke;
  try {
    const played: string[] = [];
    vi.spyOn(HTMLMediaElement.prototype, 'play').mockImplementation(function (
      this: HTMLMediaElement,
    ) {
      played.push(this.src);
      queueMicrotask(() => this.dispatchEvent(new Event('ended')));
      return Promise.resolve();
    });
    vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {});
    const speechTest = vi.fn(
      async () => new Blob(['RIFF'], { type: 'audio/wav' }),
    );
    renderVoiceWith(speechTest);
    // Test voice is an icon beside the Voice select (B258).
    const button = screen.getByRole('button', { name: 'Test voice' });
    fireEvent.click(button);
    await waitFor(() => expect(revoke).toHaveBeenCalledWith('blob:voice-test'));
    expect(played).toEqual(['blob:voice-test']);
    expect(speechTest).toHaveBeenCalledTimes(1);
    expect(button).toBeEnabled();
    expect(mutation.review).not.toHaveBeenCalled();
  } finally {
    URL.createObjectURL = original.create;
    URL.revokeObjectURL = original.revoke;
  }
});

it('says why Test voice could not speak, and waits for a client', async () => {
  const play = vi.spyOn(HTMLMediaElement.prototype, 'play');
  const view = renderVoiceWith(async () => {
    throw { code: 'voice_service_busy' };
  });
  fireEvent.click(screen.getByRole('button', { name: 'Test voice' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Speech recognition is busy.',
  );
  expect(play).not.toHaveBeenCalled();
  view.unmount();
  renderSetting('voice');
  expect(screen.getByRole('button', { name: 'Test voice' })).toBeDisabled();
});

it('reviews SenseVoice setup only after an explicit action', async () => {
  renderSetting('voice');
  fireEvent.click(screen.getByText('Advanced'));
  fireEvent.click(
    screen.getByRole('button', { name: 'Install SenseVoice Small' }),
  );
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({ field: 'sensevoice.install', value: true }),
      expect.any(AbortSignal),
    ),
  );
});

it('keeps the data folder closed to the agent until the person opts in', async () => {
  renderSetting('system');
  fireEvent.click(screen.getByText('Advanced'));
  const toggle = screen.getByRole('switch', {
    name: "Let the agent read Row-Bot's data folder",
  });
  expect(toggle).not.toBeChecked();
  fireEvent.click(toggle);
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        field: 'shell.allow_data_folder',
        value: true,
      }),
      expect.any(AbortSignal),
    ),
  );
});

it('says where Row-Bot works while the workspace folder isn’t there, and offers to stay', () => {
  mutation.page = 'system';
  const workspace = (configured: boolean, exists: boolean) => (
    <SystemSnapshotPanel
      snapshot={{
        ...snapshot.system,
        workspace: {
          label: configured ? 'Work' : '',
          configured,
          exists,
          in_use: 'Documents › Row-Bot',
        },
      }}
      mutation={mutation}
    />
  );
  const view = render(workspace(true, false));
  expect(screen.getByText('Workspace folder missing')).toBeVisible();
  expect(screen.getByText(/Folder not found\. Row-Bot works in/)).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Keep using Documents › Row-Bot' }),
  ).toBeEnabled();
  view.unmount();

  // None chosen: Row-Bot's own folder, and nothing is missing.
  render(workspace(false, true));
  expect(screen.getByText('Workspace folder ready')).toBeVisible();
  expect(screen.getByText('Documents › Row-Bot')).toBeVisible();
  expect(screen.queryByRole('button', { name: /Keep using/ })).toBeNull();
});

it('does not expose writable System fields when their tool owner is unavailable', () => {
  mutation.page = 'system';
  render(
    <SystemSnapshotPanel
      snapshot={{
        ...snapshot.system,
        shell: { ...snapshot.system.shell, available: false, enabled: null },
        browser: {
          ...snapshot.system.browser,
          available: false,
          enabled: null,
        },
        computer_use: {
          ...snapshot.system.computer_use,
          available: false,
          enabled: null,
        },
        file_operations: {
          ...snapshot.system.file_operations,
          available: false,
          enabled: null,
        },
      }}
      mutation={mutation}
    />,
  );
  expect(screen.getByText('Shell tool not found')).toBeVisible();
  expect(screen.getByText('Browser tool not found')).toBeVisible();
  expect(screen.getByText("Computer use isn't available here")).toBeVisible();
  expect(screen.getByText('Filesystem tool unavailable')).toBeVisible();
  expect(screen.queryByLabelText('Blocked commands')).toBeNull();
  expect(
    screen.queryByRole('switch', { name: /Row-Bot's data folder/ }),
  ).toBeNull();
  expect(
    screen.queryByRole('radiogroup', { name: 'Work with files' }),
  ).toBeNull();
  expect(screen.queryByLabelText('Allowed operations')).toBeNull();
});

it('groups available filesystem operations behind Choose each and keeps runtime detail supplemental', () => {
  renderSetting('system');
  // Only read_file of read, write and delete: a choice made one by one.
  expect(
    screen.getByRole('radiogroup', { name: 'Work with files' }),
  ).toBeVisible();
  expect(
    screen.getByText(/Read\. Moving and deleting stay off\./),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Choose each…' }));
  const choose = screen.getByRole('dialog', {
    name: 'Choose each file operation',
  });
  expect(within(choose).getByText('Read-only')).toBeVisible();
  expect(within(choose).getByText('Write')).toBeVisible();
  expect(within(choose).getByText('Destructive')).toBeVisible();
  expect(within(choose).getByLabelText('Read files')).toBeChecked();
  fireEvent.click(within(choose).getByRole('button', { name: 'Done' }));
  const setup = openSetup();
  expect(
    within(setup).getByText('Use your own Cua Driver').closest('details'),
  ).not.toHaveAttribute('open');
});

it('turns file access to a step through the same two saved fields (B258)', async () => {
  let current: SettingsSnapshot = structuredClone(snapshot);
  mutation.page = 'system';
  mutation.execute = vi.fn(async (request, _review, commandId) => {
    current = structuredClone(current);
    current.revision = `${current.revision}+`;
    if (request.field === 'file_operations.enabled')
      current.system.file_operations.enabled = request.value as boolean;
    if (request.field === 'file_operations.selected')
      current.system.file_operations.selected = request.value as string[];
    return {
      command_id: commandId,
      status: 'completed' as const,
      settings_revision: current.revision,
      snapshot: current,
    };
  });
  const view = render(
    <OverlayProvider>
      <SystemSnapshotPanel snapshot={current.system} mutation={mutation} />
    </OverlayProvider>,
  );
  mutation.onSnapshot = vi.fn((next) =>
    view.rerender(
      <OverlayProvider>
        <SystemSnapshotPanel
          snapshot={next.system}
          mutation={{ ...mutation, revision: next.revision }}
        />
      </OverlayProvider>,
    ),
  );
  const steps = screen.getByRole('radiogroup', { name: 'Work with files' });
  fireEvent.click(within(steps).getByRole('radio', { name: 'Read & write' }));
  // The options offer read_file, write_file and file_delete: Read & write
  // allows the first two; deleting stays off unless "All".
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        field: 'file_operations.selected',
        value: ['read_file', 'write_file'],
      }),
    ),
  );
  expect(await notice('File access: read and write')).toBeInTheDocument();
  expect(
    within(steps).getByRole('radio', { name: 'Read & write' }),
  ).toHaveAttribute('aria-checked', 'true');
  fireEvent.click(within(steps).getByRole('radio', { name: 'Off' }));
  await waitFor(() =>
    expect(mutation.review).toHaveBeenLastCalledWith(
      expect.objectContaining({
        field: 'file_operations.enabled',
        value: false,
      }),
    ),
  );
  expect(screen.getByText('Row-Bot can’t read or change files.')).toBeVisible();
  // Coming back from Off switches the tool on first, then sets the step.
  fireEvent.click(within(steps).getByRole('radio', { name: 'All' }));
  await waitFor(() =>
    expect(mutation.review).toHaveBeenLastCalledWith(
      expect.objectContaining({
        field: 'file_operations.selected',
        value: ['read_file', 'write_file', 'file_delete'],
      }),
    ),
  );
  expect(mutation.review).toHaveBeenCalledWith(
    expect.objectContaining({ field: 'file_operations.enabled', value: true }),
  );
});

function systemWithComputer(
  patch: Partial<SettingsSnapshot['system']['computer_use']>,
): SettingsSnapshot['system'] {
  return {
    ...snapshot.system,
    computer_use: { ...snapshot.system.computer_use, ...patch },
  };
}

it('asks for no notice: Install says which Cua Driver and that its telemetry is off (S12)', () => {
  mutation.page = 'system';
  const view = render(
    <SystemSnapshotPanel
      snapshot={systemWithComputer({
        enabled: true,
        runtime_state: 'not_installed',
      })}
      mutation={mutation}
    />,
  );
  let steps = within(openSetup()).getByRole('list', {
    name: 'Set up computer use',
  });
  expect(within(steps).getAllByRole('listitem')[0]).toHaveAttribute(
    'data-state',
    'current',
  );
  expect(within(steps).getByText(INSTALL_NOTE)).toBeVisible();
  expect(within(steps).queryByText(/notice/i)).toBeNull();
  expect(
    within(steps).getByRole('button', { name: 'Install Cua Driver' }),
  ).toBeVisible();
  // After an update that moves the pin: what changed, then the same line.
  view.unmount();
  render(
    <SystemSnapshotPanel
      snapshot={systemWithComputer({
        enabled: true,
        runtime_state: 'version_mismatch',
        status_message:
          'Row-Bot now uses a newer Cua Driver. Install it to carry on.',
      })}
      mutation={mutation}
    />,
  );
  steps = within(openSetup()).getByRole('list', {
    name: 'Set up computer use',
  });
  expect(
    within(steps).getByText(
      `Row-Bot now uses a newer Cua Driver. Install it to carry on. ${INSTALL_NOTE}`,
    ),
  ).toBeVisible();
});

it('walks computer use from Turn on to Install to Check, then shows the switch', async () => {
  mutation.page = 'system';
  const done = vi.fn();
  const step = (patch: Partial<SettingsSnapshot['system']['computer_use']>) => (
    <ComputerUseSetup
      computer={{ ...snapshot.system.computer_use, ...patch }}
      mutation={mutation}
      onDone={done}
    />
  );
  const states = () =>
    within(screen.getByRole('list', { name: 'Set up computer use' }))
      .getAllByRole('listitem')
      .map((item) => item.dataset.state);
  // Off: readiness can't look for Cua until it is on.
  const view = render(step({}));
  expect(states()).toEqual(['current', 'next']);
  fireEvent.click(screen.getByRole('button', { name: 'Turn on computer use' }));
  await waitFor(() =>
    expect(mutation.execute).toHaveBeenCalledWith(
      expect.objectContaining({ field: 'computer_use.enabled', value: true }),
      expect.anything(),
      expect.any(String),
    ),
  );
  view.rerender(step({ enabled: true, runtime_state: 'not_installed' }));
  expect(states()).toEqual(['current', 'next']);
  expect(
    screen.getByRole('button', { name: 'Install Cua Driver' }),
  ).toBeVisible();
  view.rerender(
    step({
      enabled: true,
      runtime_state: 'permission_missing',
      status_message: 'Cua Driver needs a permission.',
      remediation: 'Allow Row-Bot, then check again.',
    }),
  );
  expect(states()).toEqual(['done', 'current']);
  expect(
    screen.getByText(
      'Cua Driver needs a permission. Allow Row-Bot, then check again.',
    ),
  ).toBeVisible();
  expect(done).not.toHaveBeenCalled();
  view.rerender(step({ enabled: true, runtime_state: 'ready' }));
  expect(
    screen.queryByRole('list', { name: 'Set up computer use' }),
  ).toBeNull();
  expect(screen.getByRole('switch', { name: 'Computer use' })).toBeChecked();
  expect(done).toHaveBeenCalledTimes(1);
});

it('a Mac step finished by Restart leaves the chat to Row-Bot, which carries it on once', () => {
  mutation.page = 'system';
  const done = vi.fn();
  const step = (
    patch: Partial<SettingsSnapshot['system']['computer_use']>,
    chat = 'chat-waiting',
  ) => (
    <ComputerUseSetup
      computer={{
        ...snapshot.system.computer_use,
        platform: 'macos',
        enabled: true,
        ...patch,
      }}
      mutation={mutation}
      onDone={done}
      conversationId={chat}
    />
  );
  const finishing = {
    runtime_state: 'permission_missing',
    mac_permissions: {
      accessibility: true,
      screen_recording: true,
      restart_needed: true,
      asked: true,
      can_restart: true,
      other_copy: '',
    },
  } as const;
  // Restart to finish: Row-Bot itself carries the chat on after the restart.
  const view = render(step(finishing));
  view.rerender(step({ runtime_state: 'ready', mac_permissions: null }));
  expect(done).not.toHaveBeenCalled();
  view.unmount();
  // No restart needed any more (Check passed): the card carries the chat on.
  const again = render(step(finishing));
  again.rerender(
    step({
      ...finishing,
      mac_permissions: { ...finishing.mac_permissions, restart_needed: false },
    }),
  );
  again.rerender(step({ runtime_state: 'ready', mac_permissions: null }));
  expect(done).toHaveBeenCalledTimes(1);
});

it('ticks the check Row-Bot runs after a restart, and leaves the chat to Row-Bot', async () => {
  vi.useFakeTimers();
  try {
    mutation.page = 'system';
    const done = vi.fn();
    const waiting = {
      ...snapshot.system.computer_use,
      platform: 'macos' as const,
      enabled: true,
      runtime_state: 'degraded',
    };
    const checked = {
      ...snapshot,
      system: {
        ...snapshot.system,
        computer_use: { ...waiting, runtime_state: 'ready' },
      },
    };
    mutation.refreshSnapshot = vi.fn(async () => checked);
    function Live() {
      const [current, setCurrent] = useState(waiting);
      return (
        <ComputerUseSetup
          computer={current}
          mutation={{
            ...mutation,
            onSnapshot: (next) =>
              setCurrent(next.system.computer_use as typeof waiting),
          }}
          onDone={done}
          conversationId="chat-waiting"
        />
      );
    }
    render(<Live />);
    expect(screen.getByRole('button', { name: 'Check setup' })).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(screen.getByRole('switch', { name: 'Computer use' })).toBeChecked();
    // Row-Bot carries the chat on after the restart: the card doesn't as well.
    expect(done).not.toHaveBeenCalled();
  } finally {
    vi.useRealTimers();
  }
});

it('calls nothing when computer use was already set up as the steps open', () => {
  mutation.page = 'system';
  const done = vi.fn();
  render(
    <ComputerUseSetup
      computer={{
        ...snapshot.system.computer_use,
        enabled: true,
        runtime_state: 'ready',
      }}
      mutation={mutation}
      onDone={done}
    />,
  );
  expect(screen.getByRole('switch', { name: 'Computer use' })).toBeChecked();
  expect(done).not.toHaveBeenCalled();
});

it('shows the same computer use steps outside Settings, for the chat’s card', async () => {
  const fresh = {
    ...snapshot,
    system: systemWithComputer({ enabled: false, runtime_state: 'disabled' }),
  } as SettingsSnapshot;
  const turnedOn = {
    ...snapshot,
    revision: 'settings-b',
    system: systemWithComputer({
      enabled: true,
      runtime_state: 'not_installed',
    }),
  } as SettingsSnapshot;
  mutation.execute = vi.fn(async (_request, _review, commandId) => ({
    command_id: commandId,
    status: 'completed' as const,
    settings_revision: 'settings-b',
    snapshot: turnedOn,
  }));
  const controller = {
    settingsSnapshot: vi.fn(async () => fresh),
    reviewSettingsMutation: mutation.review,
    executeSettingsMutation: mutation.execute,
    settingsMutationReceipt: mutation.receipt,
  } as unknown as ClientController;
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <ComputerUseSetupCard />
    </RuntimeContext.Provider>,
  );
  fireEvent.click(
    await screen.findByRole('button', { name: 'Turn on computer use' }),
  );
  await waitFor(() =>
    expect(mutation.execute).toHaveBeenCalledWith(
      expect.objectContaining({
        page: 'system',
        field: 'computer_use.enabled',
        value: true,
      }),
      expect.anything(),
      expect.any(String),
    ),
  );
  // The receipt's settings move the card to its next step.
  expect(
    await screen.findByRole('button', { name: 'Install Cua Driver' }),
  ).toBeVisible();
});

it('runs Computer Use diagnostics only after the explicit click', async () => {
  mutation.page = 'system';
  mutation.execute = vi.fn(async (_request, _review, commandId) => ({
    command_id: commandId,
    status: 'completed' as const,
    settings_revision: snapshot.revision,
    snapshot,
    action_result: {
      code: 'permission_missing',
      message: 'Cua Driver diagnostics need attention.',
      remediation: 'Grant the required permissions, then check again.',
    },
  }));
  render(
    <SystemSnapshotPanel
      snapshot={systemWithComputer({
        enabled: true,
        runtime_state: 'degraded',
        status_message: 'Run diagnostics before use.',
      })}
      mutation={mutation}
    />,
  );
  openSetup();
  expect(screen.getByText('Run diagnostics before use.')).toBeVisible();
  expect(mutation.review).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Check setup' }));
  await waitFor(() =>
    expect(mutation.execute).toHaveBeenCalledWith(
      expect.objectContaining({
        page: 'system',
        field: 'computer_use.check',
        value: true,
      }),
      expect.anything(),
      expect.any(String),
    ),
  );
  expect(
    await screen.findByText(/Grant the required permissions, then check again/),
  ).toBeVisible();
});

it.each([
  ['Kokoro', 'Install Kokoro TTS', 'Downloading Kokoro…'],
  ['SenseVoice', 'Install SenseVoice Small', 'Downloading…'],
  ['Cua Driver', 'Install Cua Driver', 'Installing Cua Driver…'],
])(
  'the %s install says what it does until it is done, and runs once however often it is pressed',
  async (what, name, words) => {
    let finish = () => {};
    const run = mutation.execute;
    mutation.execute = vi.fn(async (...sent: Parameters<typeof run>) => {
      await new Promise<void>((resolve) => (finish = resolve));
      return run(...sent);
    });
    if (what === 'Cua Driver') {
      mutation.page = 'system';
      render(
        <SystemSnapshotPanel
          snapshot={systemWithComputer({
            enabled: true,
            runtime_state: 'not_installed',
          })}
          mutation={mutation}
        />,
      );
      openSetup();
    } else
      render(
        <MemoryRouter>
          <VoiceSnapshotPanel
            snapshot={{
              ...snapshot.voice,
              tts: { ...snapshot.voice.tts, installed: false },
            }}
            conversationId="conversation-a"
            mutation={mutation}
          />
        </MemoryRouter>,
      );
    const install = screen.getByRole('button', { name });
    fireEvent.click(install);
    fireEvent.click(install);
    await waitFor(() => expect(mutation.execute).toHaveBeenCalledTimes(1));
    const busy = screen.getByRole('button', { name: words });
    expect(busy).toBeDisabled();
    fireEvent.click(busy);
    // Nothing is in doubt yet, so there is nothing to check.
    expect(screen.queryByRole('button', { name: /^Check/ })).toBeNull();
    await act(async () => finish());
    expect(await screen.findByText(`${name}: done.`)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Check again' })).toBeNull();
    expect(mutation.review).toHaveBeenCalledTimes(1);
    expect(mutation.execute).toHaveBeenCalledTimes(1);
  },
);

const voicePanel = () => (
  <MemoryRouter>
    <VoiceSnapshotPanel
      snapshot={{
        ...snapshot.voice,
        tts: { ...snapshot.voice.tts, installed: false },
      }}
      conversationId="conversation-a"
      mutation={mutation}
    />
  </MemoryRouter>
);
const kokoroAt = (done_bytes: number, running = true) => ({
  schema_version: 1 as const,
  downloads: [
    {
      field: 'tts.install' as const,
      total_bytes: 205_679_185,
      done_bytes,
      running,
    },
  ],
});

it('a voice download shows how far it is, then that it is finishing (N19)', async () => {
  let finish = () => {};
  const run = mutation.execute;
  let now = kokoroAt(0, false);
  mutation.downloads = vi.fn(async () => now);
  mutation.execute = vi.fn(async (...sent: Parameters<typeof run>) => {
    now = kokoroAt(88_500_000);
    await new Promise<void>((resolve) => (finish = resolve));
    now = kokoroAt(0, false);
    return run(...sent);
  });
  render(voicePanel());
  fireEvent.click(screen.getByRole('button', { name: 'Install Kokoro TTS' }));
  expect(
    await screen.findByText('43% of 206 MB', undefined, { timeout: 3000 }),
  ).toBeVisible();
  expect(
    screen.getByRole('progressbar', { name: 'Downloading Kokoro…' }),
  ).toHaveAttribute('value', '43');
  expect(screen.queryByRole('button', { name: /Kokoro/ })).toBeNull();
  now = kokoroAt(205_679_185);
  expect(
    await screen.findByText('Finishing…', undefined, { timeout: 3000 }),
  ).toBeVisible();
  await act(async () => finish());
  expect(await screen.findByText('Install Kokoro TTS: done.')).toBeVisible();
  await waitFor(() => expect(screen.queryByRole('progressbar')).toBeNull());
});

it('a download another page started shows here too, and Settings reads the result (N19)', async () => {
  let now = kokoroAt(20_567_919);
  mutation.downloads = vi.fn(async () => now);
  mutation.refreshSnapshot = vi.fn(async () => ({
    ...snapshot,
    revision: 'settings-after',
  }));
  render(voicePanel());
  expect(await screen.findByText('10% of 206 MB')).toBeVisible();
  now = kokoroAt(0, false);
  await waitFor(
    () =>
      expect(mutation.onSnapshot).toHaveBeenCalledWith(
        expect.objectContaining({ revision: 'settings-after' }),
      ),
    { timeout: 3000 },
  );
  expect(mutation.refreshSnapshot).toHaveBeenCalledTimes(1);
  expect(mutation.execute).not.toHaveBeenCalled();
});

it('Cua Driver says its size before Install, and that it can take a minute when nothing tells how far (N19)', async () => {
  mutation.page = 'system';
  const panel = () => (
    <SystemSnapshotPanel
      snapshot={systemWithComputer({
        enabled: true,
        runtime_state: 'not_installed',
      })}
      mutation={mutation}
    />
  );
  mutation.downloads = vi.fn(async () => ({
    schema_version: 1 as const,
    downloads: [
      {
        field: 'computer_use.install' as const,
        total_bytes: 27_036_874,
        done_bytes: 0,
        running: false,
      },
    ],
  }));
  const { unmount } = render(panel());
  openSetup();
  expect(await screen.findByText('27 MB download')).toBeVisible();
  expect(mutation.execute).not.toHaveBeenCalled();
  unmount();

  mutation.downloads = undefined;
  mutation.execute = vi.fn(
    () => new Promise<SettingsMutationReceipt>(() => {}),
  );
  render(panel());
  openSetup();
  fireEvent.click(screen.getByRole('button', { name: 'Install Cua Driver' }));
  expect(await screen.findByText('This can take a minute.')).toBeVisible();
  expect(screen.queryByRole('progressbar')).toBeNull();
});

it('an install whose answer was lost can only be checked, never sent again', async () => {
  let lose = () => {};
  mutation.execute = vi.fn(
    () =>
      new Promise<SettingsMutationReceipt>((_, reject) => {
        lose = () => reject(new Error('synthetic response lost'));
      }),
  );
  mutation.receipt = vi.fn(
    async (commandId): Promise<SettingsMutationReceipt> => ({
      command_id: commandId,
      status: 'completed',
      settings_revision: 'settings-b',
      snapshot: { ...snapshot, revision: 'settings-b' },
    }),
  );
  render(
    <MemoryRouter>
      <VoiceSnapshotPanel
        snapshot={{
          ...snapshot.voice,
          tts: { ...snapshot.voice.tts, installed: false },
        }}
        conversationId="conversation-a"
        mutation={mutation}
      />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Install Kokoro TTS' }));
  await screen.findByRole('button', { name: 'Downloading Kokoro…' });
  await waitFor(() => expect(mutation.execute).toHaveBeenCalledTimes(1));
  await act(async () => lose());
  const check = await screen.findByRole('button', { name: 'Check again' });
  expect(screen.queryByRole('button', { name: /Kokoro/ })).toBeNull();
  fireEvent.click(check);
  expect(
    await screen.findByText('Install Kokoro TTS confirmed.'),
  ).toBeVisible();
  expect(mutation.receipt).toHaveBeenCalledWith(
    vi.mocked(mutation.execute).mock.calls[0][2],
  );
  expect(mutation.execute).toHaveBeenCalledTimes(1);
});

it('says a failed Computer Use install failed, and what to do (B377)', async () => {
  mutation.page = 'system';
  mutation.execute = vi.fn(async (_request, _review, commandId) => ({
    command_id: commandId,
    status: 'rejected' as const,
    code: 'settings_action_failed',
    action_result: {
      code: 'failed',
      message: "Row-Bot couldn't install Cua Driver.",
      remediation:
        'Check your connection and try again. Settings › System › Logs says why.',
    },
  }));
  render(
    <SystemSnapshotPanel
      snapshot={systemWithComputer({
        enabled: true,
        runtime_state: 'not_installed',
      })}
      mutation={mutation}
    />,
  );
  openSetup();
  fireEvent.click(screen.getByRole('button', { name: 'Install Cua Driver' }));
  expect(
    await screen.findByText(
      /Row-Bot couldn't install Cua Driver\. Check your connection and try again/,
    ),
  ).toBeVisible();
  expect(screen.queryByText(/couldn't confirm/)).toBeNull();
});

it('sets up Computer Use from another device, leaving its screen actions to the desktop app', () => {
  mutation.page = 'system';
  const away = (runtime_state: string) => (
    <SystemSnapshotPanel
      snapshot={systemWithComputer({
        platform: 'macos',
        enabled: true,
        runtime_state,
        screen_actions_available: false,
      })}
      mutation={mutation}
    />
  );
  const view = render(away('degraded'));
  openSetup();
  // Every signed-in device has the owner's authority over its setup.
  expect(screen.getByRole('button', { name: 'Check setup' })).toBeVisible();
  view.rerender(away('permission_missing'));
  // The macOS permissions are switched on at the Mac's own screen.
  expect(
    screen.getByText(/Allow Row-Bot on the Mac it runs on, in the Row-Bot app/),
  ).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Open Accessibility settings' }),
  ).toBeNull();
  expect(
    screen.queryByRole('button', {
      name: "Ask macOS for Row-Bot's permissions",
    }),
  ).toBeNull();
  view.rerender(away('ready'));
  expect(screen.getByRole('switch', { name: 'Computer use' })).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Test with Calculator' }),
  ).toBeNull();
  expect(mutation.review).not.toHaveBeenCalled();
});

it('tests a ready Computer Use runtime and verifies an explicit system binary', async () => {
  mutation.page = 'system';
  mutation.execute = vi.fn(async (_request, _review, commandId) => ({
    command_id: commandId,
    status: 'completed' as const,
    settings_revision: snapshot.revision,
    snapshot,
    action_result: {
      code: 'ready',
      message: 'Local Computer Use check passed.',
      remediation: '',
    },
  }));
  render(
    <SystemSnapshotPanel
      snapshot={{
        ...snapshot.system,
        computer_use: {
          ...snapshot.system.computer_use,
          enabled: true,
          runtime_state: 'ready',
          system_binary_configured: true,
        },
      }}
      mutation={mutation}
    />,
  );
  openSetup();
  fireEvent.click(screen.getByRole('button', { name: 'Test with Calculator' }));
  await waitFor(() =>
    expect(mutation.execute).toHaveBeenCalledWith(
      expect.objectContaining({ field: 'computer_use.test' }),
      expect.anything(),
      expect.any(String),
    ),
  );
  fireEvent.click(screen.getByText('Use your own Cua Driver'));
  const input = screen.getByLabelText('Verify system Cua executable');
  fireEvent.change(input, {
    target: { value: 'C:\\synthetic\\cua-driver.exe' },
  });
  const control = input.closest('.settings-saved-control');
  expect(control).not.toBeNull();
  // Enter in a text field saves it (decision 19); there is no Save button.
  expect(
    within(control as HTMLElement).queryByRole('button', { name: 'Save' }),
  ).toBeNull();
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() =>
    expect(mutation.execute).toHaveBeenCalledWith(
      expect.objectContaining({
        field: 'computer_use.system_binary_verify',
        value: 'C:\\synthetic\\cua-driver.exe',
      }),
      expect.anything(),
      expect.any(String),
    ),
  );
  expect(input).toHaveValue('');
  expect(
    screen.getByRole('button', { name: "Use Row-Bot's Cua Driver" }),
  ).toBeVisible();
});

it('requires confirmation only for removing the managed Computer Use runtime', async () => {
  mutation.page = 'system';
  render(
    <SystemSnapshotPanel snapshot={snapshot.system} mutation={mutation} />,
  );
  fireEvent.click(screen.getByText('Danger zone'));
  fireEvent.click(screen.getByRole('button', { name: 'Remove Cua Driver' }));
  expect(mutation.review).not.toHaveBeenCalled();
  expect(
    screen.getByText(/This deletes Row-Bot's copy of Cua Driver/),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(mutation.review).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Remove Cua Driver' }));
  fireEvent.click(
    screen.getAllByRole('button', { name: 'Remove Cua Driver' }).at(-1)!,
  );
  await waitFor(() =>
    expect(mutation.execute).toHaveBeenCalledWith(
      expect.objectContaining({ field: 'computer_use.remove' }),
      expect.anything(),
      expect.any(String),
    ),
  );
});

const macPermissions = (
  patch: Partial<
    NonNullable<SettingsSnapshot['system']['computer_use']['mac_permissions']>
  > = {},
) => ({
  accessibility: false,
  screen_recording: false,
  restart_needed: false,
  asked: false,
  can_restart: true,
  other_copy: '',
  ...patch,
});

it('asks macOS for each missing permission on its own, until it is on', async () => {
  mutation.page = 'system';
  const mac = (
    permissions: ReturnType<typeof macPermissions>,
    platform: 'macos' | 'windows' = 'macos',
  ) => (
    <ComputerUseSetup
      computer={{
        ...snapshot.system.computer_use,
        platform,
        enabled: true,
        runtime_state: 'permission_missing',
        mac_permissions: permissions,
      }}
      mutation={mutation}
    />
  );
  const view = render(mac(macPermissions()));
  expect(
    screen.getByRole('heading', { name: 'Allow on this Mac' }),
  ).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('0 of 2 allowed');
  expect(mutation.review).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getByRole('button', { name: 'Allow Screen Recording' }),
  );
  await waitFor(() => expect(mutation.execute).toHaveBeenCalledTimes(1));
  expect(mutation.execute).toHaveBeenCalledWith(
    expect.objectContaining({
      field: 'computer_use.ask_screen_recording',
      value: true,
    }),
    expect.anything(),
    expect.any(String),
  );
  // One is on: its row has nothing left to press. The other was denied, and can still be asked for.
  view.rerender(mac(macPermissions({ asked: true, accessibility: true })));
  expect(
    screen.getByText('1 of 2 allowed', { selector: '[role="status"]' }),
  ).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Allow Accessibility' }),
  ).toBeNull();
  fireEvent.click(
    await screen.findByRole('button', { name: 'Allow Screen Recording' }),
  );
  await waitFor(() => expect(mutation.execute).toHaveBeenCalledTimes(2));
  // On in the list but not here: macOS gave it to another copy with the same id.
  view.rerender(
    mac(
      macPermissions({
        asked: true,
        accessibility: true,
        other_copy: '/Applications/Row-Bot.app',
      }),
    ),
  );
  expect(
    screen.getByText(/macOS gave it to another copy of Row-Bot/),
  ).toHaveTextContent('/Applications/Row-Bot.app');
  // Row-Bot missing from a list: the app, to drag in from Finder.
  fireEvent.click(screen.getByText('Row-Bot isn’t in the list?'));
  fireEvent.click(
    screen.getByRole('button', { name: 'Show Row-Bot in Finder' }),
  );
  await waitFor(() =>
    expect(mutation.execute).toHaveBeenCalledWith(
      expect.objectContaining({ field: 'computer_use.show_app' }),
      expect.anything(),
      expect.any(String),
    ),
  );
  // Windows needs no permissions: no Mac step at all.
  view.rerender(mac(macPermissions(), 'windows'));
  expect(
    screen.queryByRole('heading', { name: 'Allow on this Mac' }),
  ).toBeNull();
  expect(screen.queryByRole('status')).toBeNull();
});

it('ticks each Mac permission as it lands, looking only while it is shown', async () => {
  vi.useFakeTimers();
  let hidden = false;
  const visibility = vi
    .spyOn(document, 'visibilityState', 'get')
    .mockImplementation(() => (hidden ? 'hidden' : 'visible'));
  try {
    mutation.page = 'system';
    const computer: SettingsSnapshot['system']['computer_use'] = {
      ...snapshot.system.computer_use,
      platform: 'macos',
      enabled: true,
      runtime_state: 'permission_missing',
      mac_permissions: macPermissions({ asked: true }),
    };
    let landed = {
      ...snapshot,
      system: {
        ...snapshot.system,
        computer_use: {
          ...computer,
          mac_permissions: macPermissions({ asked: true, accessibility: true }),
        },
      },
    };
    mutation.refreshSnapshot = vi.fn(async () => landed);
    function Live() {
      const [current, setCurrent] = useState(computer);
      return (
        <ComputerUseSetup
          computer={current}
          mutation={{
            ...mutation,
            onSnapshot: (next) => setCurrent(next.system.computer_use),
          }}
        />
      );
    }
    render(<Live />);
    expect(screen.getByRole('status')).toHaveTextContent('0 of 2 allowed');
    expect(screen.queryByRole('button', { name: 'Check setup' })).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(mutation.refreshSnapshot).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('status')).toHaveTextContent('1 of 2 allowed');
    // Hidden, it doesn't look; shown again, it does.
    hidden = true;
    act(() => document.dispatchEvent(new Event('visibilitychange')));
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(mutation.refreshSnapshot).toHaveBeenCalledTimes(1);
    hidden = false;
    act(() => document.dispatchEvent(new Event('visibilitychange')));
    landed = {
      ...landed,
      system: {
        ...landed.system,
        computer_use: {
          ...computer,
          mac_permissions: macPermissions({
            asked: true,
            accessibility: true,
            screen_recording: true,
            restart_needed: true,
          }),
        },
      },
    };
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(mutation.refreshSnapshot).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('status')).toHaveTextContent('2 of 2 allowed');
    // Both allowed: nothing left to look for.
    await act(() => vi.advanceTimersByTimeAsync(6000));
    expect(mutation.refreshSnapshot).toHaveBeenCalledTimes(2);
  } finally {
    visibility.mockRestore();
    vi.useRealTimers();
  }
});

it('restarts Row-Bot to finish the permissions, naming the chat that waits', async () => {
  mutation.page = 'system';
  const step = (permissions: ReturnType<typeof macPermissions>) => (
    <ComputerUseSetup
      computer={{
        ...snapshot.system.computer_use,
        platform: 'macos',
        enabled: true,
        runtime_state: 'permission_missing',
        mac_permissions: permissions,
      }}
      mutation={mutation}
      conversationId="chat-waiting"
    />
  );
  const restart = macPermissions({
    asked: true,
    accessibility: true,
    screen_recording: true,
    restart_needed: true,
  });
  // Accessibility still off: the restart waits for it, so the chat can carry on after.
  const view = render(step({ ...restart, accessibility: false }));
  expect(
    screen.queryByRole('button', { name: 'Restart Row-Bot to finish' }),
  ).toBeNull();
  view.rerender(step(restart));
  expect(screen.getByRole('status')).toHaveTextContent('2 of 2 allowed');
  // Both are in their lists: nothing left to drag in.
  expect(screen.queryByText('Row-Bot isn’t in the list?')).toBeNull();
  expect(screen.getByText(/Your chat carries on after it/)).toBeVisible();
  fireEvent.click(
    screen.getByRole('button', { name: 'Restart Row-Bot to finish' }),
  );
  await waitFor(() =>
    expect(mutation.execute).toHaveBeenCalledWith(
      expect.objectContaining({
        field: 'computer_use.restart',
        value: 'chat-waiting',
      }),
      expect.anything(),
      expect.any(String),
    ),
  );
  // Both on with nothing to restart for, and something still waiting: Check is the way on.
  view.rerender(step({ ...restart, restart_needed: false }));
  expect(
    screen.queryByRole('button', { name: 'Restart Row-Bot to finish' }),
  ).toBeNull();
  expect(screen.getByText(/Both permissions are on/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Check setup' })).toBeVisible();
  // Run from source, nothing would start Row-Bot again: the person does.
  view.rerender(step({ ...restart, can_restart: false }));
  expect(
    screen.queryByRole('button', { name: 'Restart Row-Bot to finish' }),
  ).toBeNull();
  expect(screen.getByText(/quit it and open it again/)).toBeVisible();
});

it('says the browser runtime is installed once it is, and offers Install only before', () => {
  mutation.page = 'system';
  const { rerender } = render(
    <SystemSnapshotPanel
      snapshot={{
        ...snapshot.system,
        browser: { ...snapshot.system.browser, runtime_state: 'installed' },
      }}
      mutation={mutation}
    />,
  );
  const dialog = openSetup();
  expect(within(dialog).getByText('Installed')).toBeVisible();
  expect(
    within(dialog).queryByRole('button', { name: 'Install browser runtime' }),
  ).toBeNull();
  rerender(
    <SystemSnapshotPanel
      snapshot={{
        ...snapshot.system,
        browser: { ...snapshot.system.browser, runtime_state: 'not_installed' },
      }}
      mutation={mutation}
    />,
  );
  expect(within(dialog).getByText('Not installed')).toBeVisible();
  expect(
    within(dialog).getByRole('button', { name: 'Install browser runtime' }),
  ).toBeVisible();
});

it.each([
  { about: false, total_bytes: 322_716_204, words: '323 MB' },
  { about: true, total_bytes: 300_000_000, words: 'about 300 MB' },
])(
  "Row-Bot's own browser says $words before Install, and never 0% while it downloads (U36)",
  async ({ words, ...size }) => {
    mutation.page = 'system';
    let running = false;
    mutation.downloads = vi.fn(async () => ({
      schema_version: 1 as const,
      downloads: [
        { field: 'browser.install' as const, done_bytes: 0, running, ...size },
      ],
    }));
    mutation.execute = vi.fn(() => {
      running = true;
      return new Promise<SettingsMutationReceipt>(() => {});
    });
    render(
      <SystemSnapshotPanel
        snapshot={{
          ...snapshot.system,
          browser: {
            ...snapshot.system.browser,
            runtime_state: 'not_installed',
          },
        }}
        mutation={mutation}
      />,
    );
    openSetup();
    expect(await screen.findByText(`${words} download`)).toBeVisible();
    expect(mutation.execute).not.toHaveBeenCalled();
    fireEvent.click(
      screen.getByRole('button', { name: 'Install browser runtime' }),
    );
    expect(await screen.findByText(`Downloading ${words}…`)).toBeVisible();
    expect(
      screen.getByRole('progressbar', { name: 'Downloading the browser…' }),
    ).not.toHaveAttribute('value');
  },
);

it('keeps System install network tunnel and OS actions explicit and reviewed', async () => {
  mutation.page = 'system';
  render(
    <SystemSnapshotPanel snapshot={snapshot.system} mutation={mutation} />,
  );
  expect(mutation.review).not.toHaveBeenCalled();
  expect(mutation.execute).not.toHaveBeenCalled();
  openSetup();
  fireEvent.click(
    screen.getByRole('button', { name: 'Install browser runtime' }),
  );
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        page: 'system',
        field: 'browser.install',
        value: true,
      }),
      expect.any(AbortSignal),
    ),
  );
});

it('shows ngrok setup links only after opening the guide without a tunnel action', () => {
  renderSetting('access');
  expect(mutation.review).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('Tunnel setup'));
  const provider = screen.getByRole('link', { name: 'ngrok.com' });
  const dashboard = screen.getByRole('link', { name: 'ngrok dashboard' });
  expect(provider).toHaveAttribute('href', 'https://ngrok.com/');
  expect(dashboard).toHaveAttribute(
    'href',
    'https://dashboard.ngrok.com/get-started/your-authtoken',
  );
  expect(provider).toHaveAttribute('rel', 'noopener noreferrer');
  expect(dashboard).toHaveAttribute('rel', 'noopener noreferrer');
  expect(mutation.review).not.toHaveBeenCalled();
  expect(mutation.execute).not.toHaveBeenCalled();
});

it('shows a running public link in one line with its address, Copy and Stop (row 51)', async () => {
  mutation.page = 'system';
  const writeText = vi
    .fn()
    .mockRejectedValueOnce(new Error('clipboard blocked'))
    .mockResolvedValueOnce(undefined);
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText },
  });
  render(
    <SystemSnapshotPanel
      snapshot={{
        ...snapshot.system,
        tunnel: {
          ...snapshot.system.tunnel,
          runtime_state: 'active',
          active_count: 1,
          main_app_enabled: true,
          main_app_url: 'https://synthetic.ngrok.example',
        },
      }}
      mutation={mutation}
      part="access"
    />,
  );
  expect(
    screen.getByText(/On at synthetic\.ngrok\.example\./),
  ).toBeInTheDocument();
  // The task webhook's address lives with its workflow now (row 52).
  expect(screen.queryByText(/api\/webhook/)).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Copy address' }));
  expect(
    await screen.findByText('Row-Bot couldn’t copy it.'),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Copy address' }));
  expect(await screen.findByText('Copied.')).toBeInTheDocument();
  expect(writeText).toHaveBeenCalledWith('https://synthetic.ngrok.example');
  expect(
    screen.getByRole('button', { name: 'Stop public link' }),
  ).toBeInTheDocument();
  expect(mutation.review).not.toHaveBeenCalled();
});

it('asks before stopping the public link, which a device using it would lose', async () => {
  mutation.page = 'system';
  render(
    <SystemSnapshotPanel
      snapshot={{
        ...snapshot.system,
        tunnel: {
          ...snapshot.system.tunnel,
          runtime_state: 'active',
          active_count: 1,
          main_app_enabled: true,
          main_app_url: 'https://synthetic.ngrok.example',
        },
      }}
      mutation={mutation}
      part="access"
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Stop public link' }));
  expect(mutation.review).not.toHaveBeenCalled();
  expect(
    screen.getByText(/this one too if it does, lose their connection/),
  ).toBeVisible();
  fireEvent.click(
    screen.getAllByRole('button', { name: 'Stop public link' }).at(-1)!,
  );
  await waitFor(() =>
    expect(mutation.execute).toHaveBeenCalledWith(
      expect.objectContaining({ field: 'tunnel.stop_main' }),
      expect.anything(),
      expect.any(String),
    ),
  );
  expect(
    screen.queryByText(/Only Row-Bot’s owner on the computer running it/),
  ).toBeNull();
});

it('shows the real tunnel state and a failed start in words (B106)', () => {
  mutation.page = 'system';
  const failure =
    'ngrok refused a new tunnel: your ngrok account already has as many agents running as it allows.';
  const view = render(
    <SystemSnapshotPanel
      snapshot={{
        ...snapshot.system,
        tunnel: {
          ...snapshot.system.tunnel,
          runtime_state: 'failed',
          active_count: 0,
          last_error: failure,
        },
      }}
      mutation={mutation}
      part="access"
    />,
  );
  expect(screen.getByRole('alert')).toHaveTextContent(
    `Public Off. It didn’t start: ${failure}`,
  );
  expect(document.body).not.toHaveTextContent(/Ready|Runtime status/);
  view.rerender(
    <SystemSnapshotPanel
      snapshot={{
        ...snapshot.system,
        tunnel: {
          ...snapshot.system.tunnel,
          runtime_state: 'active',
          active_count: 1,
          last_error: null,
        },
      }}
      mutation={mutation}
      part="access"
    />,
  );
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByText(/On: 1 public address\./)).toBeInTheDocument();
});

it('recovers an interrupted tunnel command from its original receipt after remount', async () => {
  mutation.page = 'system';
  mutation.sessionId = 'fixture-tunnel-session';
  mutation.execute = vi.fn(async () => {
    throw new Error('synthetic response lost');
  });
  mutation.receipt = vi.fn().mockRejectedValue({ code: 'operation_cut_short' });
  mutation.refreshSnapshot = vi.fn(async () => snapshot);
  const first = render(
    <SystemSnapshotPanel
      snapshot={snapshot.system}
      mutation={mutation}
      part="access"
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Start public link' }));
  // Starting the public link says what it means first.
  expect(mutation.review).not.toHaveBeenCalled();
  fireEvent.click(
    within(await screen.findByRole('dialog')).getByRole('button', {
      name: 'Start public link',
    }),
  );
  expect(
    await screen.findByRole('button', { name: 'Check again' }),
  ).toBeInTheDocument();
  const priorReviews = vi.mocked(mutation.review).mock.calls.length;
  first.unmount();
  render(
    <SystemSnapshotPanel
      snapshot={snapshot.system}
      mutation={mutation}
      part="access"
    />,
  );
  expect(
    screen.getByRole('button', { name: 'Check again' }),
  ).toBeInTheDocument();
  expect(vi.mocked(mutation.review).mock.calls.length).toBe(priorReviews);
  fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
  expect(await screen.findByText(/This was cut short/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Check again' })).toBeNull();
  expect(mutation.refreshSnapshot).toHaveBeenCalledTimes(1);
  expect(
    screen.getByRole('button', { name: 'Start public link' }),
  ).toBeInTheDocument();
  expect(mutation.execute).toHaveBeenCalledTimes(1);
});

it('uses an opaque local-owner folder grant and never renders a workspace path', async () => {
  mutation.page = 'system';
  const pickFolder = vi.fn().mockResolvedValue({
    status: 'selected' as const,
    grant_id: 'g'.repeat(43),
    name: 'Selected workspace',
  });
  render(
    <SystemSnapshotPanel
      snapshot={snapshot.system}
      mutation={mutation}
      pickFolder={pickFolder}
    />,
  );
  expect(document.body).not.toHaveTextContent('D:/Workspace');
  // The folder shows as a chip with Change… beside it (B258).
  expect(
    screen.getByText('Workspace', { selector: '.settings-folder-chip span' }),
  ).toBeVisible();
  fireEvent.click(
    screen.getByRole('button', { name: 'Change workspace folder' }),
  );
  expect(await screen.findByText('Selected: Selected workspace')).toBeVisible();
  // The pick itself is the change: it saves at once, without Undo.
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        page: 'system',
        field: 'workspace.folder_grant',
        value: 'g'.repeat(43),
      }),
      expect.any(AbortSignal),
    ),
  );
});

it('saves one retained setting when the field is left, once, and offers Undo (decision 19)', async () => {
  renderSetting('system');
  fireEvent.click(screen.getByText('Advanced'));
  const model = screen.getByLabelText('Blocked commands');
  fireEvent.change(model, {
    target: { value: 'medium' },
  });
  expect(mutation.review).not.toHaveBeenCalled();
  expect(screen.queryByRole('button', { name: 'Save' })).toBeNull();
  expect(screen.queryByRole('button', { name: /^Revert/ })).toBeNull();
  fireEvent.blur(model);
  await waitFor(() => expect(mutation.execute).toHaveBeenCalledTimes(1));
  const saved = await notice('Blocked commands saved');
  // Never a line in the page (B258).
  expect(document.querySelector('.settings-saved-note')).toBeNull();
  fireEvent.click(
    within(saved.closest('li')!).getByRole('button', { name: 'Undo' }),
  );
  await waitFor(() => expect(mutation.execute).toHaveBeenCalledTimes(2));
  expect(mutation.review).toHaveBeenLastCalledWith(
    expect.objectContaining({
      field: 'shell.blocked_patterns',
      value: 'format c:',
    }),
    expect.any(AbortSignal),
  );
  expect(await notice('Blocked commands changed back')).toBeInTheDocument();
  expect(mutation.review).toHaveBeenCalledWith(
    expect.objectContaining({
      page: 'system',
      field: 'shell.blocked_patterns',
      value: 'medium',
    }),
    expect.any(AbortSignal),
  );
  expect(mutation.onSnapshot).toHaveBeenCalledWith(
    expect.objectContaining({ revision: 'settings-b' }),
  );
});

it('marks a field that differs from its default and resets it in one step', async () => {
  mutation.defaults = { 'shell.blocked_patterns': '' };
  const { container } = renderSetting('system');
  fireEvent.click(screen.getByText('Advanced'));
  const row = screen
    .getByLabelText('Blocked commands')
    .closest('.settings-saved-control')!;
  expect(row).toHaveAttribute('data-modified', 'true');
  expect(row.querySelector('.settings-modified-dot')).not.toBeNull();
  // The mark never becomes part of the control's name.
  expect(
    screen.getByRole('textbox', { name: 'Blocked commands' }),
  ).toBeVisible();
  // A field already at its default offers no reset.
  expect(
    screen.queryByRole('button', { name: 'Reset Log detail to default' }),
  ).toBeNull();
  fireEvent.click(
    screen.getByRole('button', { name: 'Reset Blocked commands to default' }),
  );
  await waitFor(() => expect(mutation.execute).toHaveBeenCalledTimes(1));
  expect(mutation.review).toHaveBeenCalledWith(
    expect.objectContaining({
      page: 'system',
      field: 'shell.blocked_patterns',
      value: '',
    }),
    expect.any(AbortSignal),
  );
  expect(container.querySelectorAll('[data-modified="true"]')).toHaveLength(1);
  mutation.defaults = undefined;
});

it('checks the original receipt instead of replaying an uncertain save', async () => {
  const execute = vi.fn().mockRejectedValue({ code: 'operation_uncertain' });
  mutation.execute = execute;
  mutation.receipt = vi.fn(
    async (commandId): Promise<SettingsMutationReceipt> => ({
      command_id: commandId,
      status: 'completed',
      settings_revision: 'settings-b',
      snapshot: { ...snapshot, revision: 'settings-b' },
    }),
  );
  renderSetting('system');
  fireEvent.change(screen.getByLabelText('Blocked commands'), {
    target: { value: 'medium' },
  });
  fireEvent.keyDown(screen.getByLabelText('Blocked commands'), {
    key: 'Enter',
  });
  fireEvent.click(await screen.findByRole('button', { name: 'Check again' }));
  await waitFor(() => expect(mutation.receipt).toHaveBeenCalledTimes(1));
  expect(execute).toHaveBeenCalledTimes(1);
  expect(mutation.onSnapshot).toHaveBeenCalledWith(
    expect.objectContaining({ revision: 'settings-b' }),
  );
});

it('stops waiting for a save that was cut short and shows what is saved now', async () => {
  mutation.execute = vi.fn().mockRejectedValue({ code: 'operation_uncertain' });
  mutation.receipt = vi.fn().mockRejectedValue({ code: 'operation_cut_short' });
  mutation.refreshSnapshot = vi.fn(async () => snapshot);
  renderSetting('system');
  const field = screen.getByLabelText('Blocked commands');
  fireEvent.change(field, { target: { value: 'medium' } });
  fireEvent.keyDown(field, { key: 'Enter' });
  fireEvent.click(await screen.findByRole('button', { name: 'Check again' }));
  expect(await screen.findByText(/This was cut short/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Check again' })).toBeNull();
  expect(screen.getByLabelText('Blocked commands')).toBeEnabled();
  await waitFor(() =>
    expect(mutation.onSnapshot).toHaveBeenCalledWith(snapshot),
  );
});

it('reviews and cancels tracker deletion without executing it', async () => {
  renderSetting('tracker');
  const danger = screen.getByText('Danger zone').closest('details')!;
  expect(danger).not.toHaveAttribute('open');
  fireEvent.click(screen.getByText('Danger zone'));

  fireEvent.click(screen.getByRole('button', { name: 'Delete all trackers' }));
  expect(await screen.findByText('saved locally')).toBeVisible();
  expect(mutation.review).toHaveBeenCalledWith(
    {
      settings_revision: snapshot.revision,
      page: 'tracker',
      field: 'delete_all',
      value: true,
    },
    expect.any(AbortSignal),
  );

  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

  expect(screen.getByText(/Deletion cancelled/)).toBeVisible();
  expect(mutation.execute).not.toHaveBeenCalled();
  expect(
    screen.getByRole('button', { name: 'Delete all trackers' }),
  ).toBeEnabled();
});

it('retires a tracker deletion review when the Settings revision changes', async () => {
  mutation.page = 'tracker';
  const view = render(
    <TrackerSnapshotPanel snapshot={snapshot.tracker} mutation={mutation} />,
  );
  fireEvent.click(screen.getByText('Danger zone'));
  fireEvent.click(screen.getByRole('button', { name: 'Delete all trackers' }));
  expect(await screen.findByText('saved locally')).toBeVisible();

  mutation = { ...mutation, revision: 'settings-newer' };
  view.rerender(
    <TrackerSnapshotPanel snapshot={snapshot.tracker} mutation={mutation} />,
  );

  expect(
    await screen.findByText(/Tracker data changed. Review the deletion again/),
  ).toBeVisible();
  expect(
    screen.queryByRole('button', {
      name: 'Confirm permanent deletion',
    }),
  ).toBeNull();
  expect(mutation.execute).not.toHaveBeenCalled();
});

it('checks the original tracker deletion receipt without replaying it', async () => {
  mutation.execute = vi.fn().mockRejectedValue({ code: 'operation_uncertain' });
  mutation.receipt = vi.fn(
    async (commandId): Promise<SettingsMutationReceipt> => ({
      command_id: commandId,
      status: 'completed',
      settings_revision: 'settings-b',
      snapshot: {
        ...snapshot,
        revision: 'settings-b',
        tracker: { ...snapshot.tracker, items: [], total_entries: 0 },
      },
    }),
  );
  renderSetting('tracker');
  fireEvent.click(screen.getByRole('button', { name: 'Delete all trackers' }));
  await screen.findByText('saved locally');
  fireEvent.click(
    screen.getByRole('button', { name: 'Confirm permanent deletion' }),
  );
  fireEvent.click(await screen.findByRole('button', { name: 'Check again' }));

  await waitFor(() => expect(mutation.receipt).toHaveBeenCalledTimes(1));
  expect(mutation.execute).toHaveBeenCalledTimes(1);
  expect(mutation.onSnapshot).toHaveBeenCalledWith(
    expect.objectContaining({
      revision: 'settings-b',
      tracker: expect.objectContaining({ items: [], total_entries: 0 }),
    }),
  );
});

it('retains an unsaved draft across pages and Escape puts the saved value back', () => {
  const first = renderSetting('system');
  fireEvent.change(screen.getByLabelText('Blocked commands'), {
    target: { value: 'medium' },
  });
  first.unmount();

  expect(mutation.review).not.toHaveBeenCalled();
  expect(mutation.execute).not.toHaveBeenCalled();
  renderSetting('system');
  expect(screen.getByLabelText('Blocked commands')).toHaveValue('medium');
  fireEvent.keyDown(screen.getByLabelText('Blocked commands'), {
    key: 'Escape',
  });
  expect(screen.getByLabelText('Blocked commands')).toHaveValue('format c:');
  expect(mutation.review).not.toHaveBeenCalled();
});

it('does not carry a write draft into a new authenticated session owner', () => {
  const first = renderSetting('accounts');
  fireEvent.click(screen.getByText('GitHub'));
  fireEvent.click(screen.getByRole('button', { name: 'Replace GitHub token' }));
  fireEvent.change(screen.getByLabelText('GitHub token'), {
    target: { value: 'sensitive-local-draft' },
  });
  first.unmount();

  mutation = { ...mutation, drafts: new SettingsDraftOwner() };
  renderSetting('accounts');
  fireEvent.click(screen.getByText('GitHub'));
  fireEvent.click(screen.getByRole('button', { name: 'Replace GitHub token' }));
  expect(screen.getByLabelText('GitHub token')).toHaveValue('');
  expect(mutation.review).not.toHaveBeenCalled();
  expect(mutation.execute).not.toHaveBeenCalled();
});

/** GitHub's row over what is saved now; *removal* answers a Remove. */
function renderGitHubKey(
  removal?: (saved: SettingsMutationReceipt) => SettingsMutationReceipt,
) {
  const withKey = (configured: boolean): SettingsSnapshot => ({
    ...snapshot,
    revision: configured ? 'settings-saved' : 'settings-removed',
    accounts: {
      ...snapshot.accounts,
      github: {
        ...snapshot.accounts.github,
        credential: {
          configured,
          source: configured ? 'keyring' : 'none',
          fingerprint: configured ? '***4417' : '',
        },
      },
    },
  });
  const execute = vi.fn(
    async (
      request: SettingsMutationRequest,
      _review: SettingsMutationReview,
      commandId: string,
    ): Promise<SettingsMutationReceipt> => {
      const next = withKey(request.value !== null);
      const saved: SettingsMutationReceipt = {
        command_id: commandId,
        status: 'completed',
        settings_revision: next.revision,
        snapshot: next,
      };
      return request.value === null && removal ? removal(saved) : saved;
    },
  );
  function Page() {
    const [shown, setShown] = useState(withKey(true));
    return (
      <AccountsSnapshotPanel
        snapshot={shown.accounts}
        mutation={{
          ...mutation,
          page: 'accounts',
          execute,
          onSnapshot: setShown,
        }}
      />
    );
  }
  render(
    <MemoryRouter>
      <OverlayProvider>
        <Page />
      </OverlayProvider>
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByText('How to set up GitHub'));
  return execute;
}

it('Remove asks once, names the key, removes it at once and the row says so (U135)', async () => {
  const execute = renderGitHubKey();
  const remove = () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Remove GitHub token' }),
    );
  remove();
  const question = await screen.findByRole('dialog', {
    name: 'Remove the GitHub token?',
  });
  expect(question).toHaveTextContent('This can’t be undone');
  // Cancel, where the focus is, changes nothing.
  const cancel = within(question).getByRole('button', { name: 'Cancel' });
  expect(cancel).toHaveFocus();
  fireEvent.click(cancel);
  expect(execute).not.toHaveBeenCalled();
  remove();
  fireEvent.click(
    within(await screen.findByRole('dialog')).getByRole('button', {
      name: 'Remove',
    }),
  );
  expect(await screen.findByText('No key saved')).toBeVisible();
  // No Save to press as well.
  expect(execute).toHaveBeenCalledOnce();
  expect(execute.mock.calls[0][0]).toMatchObject({
    field: 'github.credential',
    value: null,
  });
  expect(await notice('GitHub token removed')).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Remove GitHub token' }),
  ).toBeNull();
  expect(
    screen.getByRole('button', { name: 'Add GitHub token' }),
  ).toBeVisible();
});

it('a removal that fails says so and still shows the key as saved (U135)', async () => {
  renderGitHubKey((saved) => ({
    command_id: saved.command_id,
    status: 'rejected',
    code: 'settings_action_failed',
    action_result: {
      code: 'failed',
      message: 'The key couldn’t be removed. It’s still saved and in use.',
      remediation: 'Unlock your computer’s keychain, then try again.',
    },
  }));
  fireEvent.click(screen.getByRole('button', { name: 'Remove GitHub token' }));
  fireEvent.click(
    within(await screen.findByRole('dialog')).getByRole('button', {
      name: 'Remove',
    }),
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'The key couldn’t be removed. It’s still saved and in use. Unlock your computer’s keychain, then try again.',
  );
  expect(screen.getByText(/Key saved/)).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Remove GitHub token' }),
  ).toBeEnabled();
});

it.each(['at once', 'after Check again'])(
  'a saved key closes its form and leaves the page, %s (U135)',
  async (when) => {
    const execute = renderGitHubKey();
    if (when !== 'at once') {
      const saved = execute.getMockImplementation()!;
      execute.mockImplementation(async (request, review, commandId) => {
        vi.mocked(mutation.receipt).mockResolvedValue(
          await saved(request, review, commandId),
        );
        return { command_id: commandId, status: 'partial' };
      });
    }
    fireEvent.click(
      screen.getByRole('button', { name: 'Replace GitHub token' }),
    );
    fireEvent.change(screen.getByLabelText('GitHub token'), {
      target: { value: 'synthetic-typed-key' },
    });
    expect(mutation.drafts.has('accounts', 'github.credential')).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    if (when !== 'at once')
      fireEvent.click(
        await screen.findByRole('button', { name: 'Check again' }),
      );
    await waitFor(() =>
      expect(screen.queryByLabelText('GitHub token')).toBeNull(),
    );
    expect(mutation.drafts.has('accounts', 'github.credential')).toBe(false);
    fireEvent.click(
      screen.getByRole('button', { name: 'Replace GitHub token' }),
    );
    expect(screen.getByLabelText('GitHub token')).toHaveValue('');
  },
);

it('renders System, Tracker, Accounts, and Utilities controls from one snapshot', () => {
  const system = renderSetting('system');
  expect(screen.getByText('Workspace folder ready')).toBeVisible();
  expect(
    screen.getByText('Workspace', { selector: '.settings-folder-chip span' }),
  ).toBeVisible();
  expect(screen.queryByDisplayValue(/D:\/Workspace/)).toBeNull();
  expect(screen.getByLabelText('Log detail')).toHaveValue('INFO');
  expect(screen.getByRole('option', { name: 'Normal' })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Mobile Access' })).toBeNull();
  // Remote reach moved to Access.
  expect(screen.queryByText('Public link')).toBeNull();
  system.unmount();
  const access = renderSetting('access');
  // Access keeps its rarely changed options in Advanced (Phase 14).
  expect(screen.getByText('Public link')).toBeInTheDocument();
  expect(screen.getByLabelText('Tunnel provider')).toHaveValue('ngrok');
  access.unmount();

  const tracker = renderSetting('tracker');
  expect(screen.getByLabelText('Track in chat')).toBeChecked();
  expect(screen.getByText(/Water/)).toBeVisible();
  // Last entries read as relative time with the full date on hover.
  expect(
    tracker.container.querySelector('time[datetime^="2026-09-14"]'),
  ).not.toBeNull();
  tracker.unmount();

  const accounts = renderSetting('accounts');
  // One row per account with one status (B263); each setup guide folds.
  expect(accounts.container.querySelectorAll('.settings-account')).toHaveLength(
    4,
  );
  expect(screen.getByText('Not checked yet')).toBeVisible();
  fireEvent.click(screen.getByText('How to set up GitHub'));
  expect(screen.queryByLabelText('GitHub token')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Replace GitHub token' }));
  expect(screen.getByLabelText('GitHub token')).toHaveAttribute(
    'type',
    'password',
  );
  // What Row-Bot may do in Google comes once Google is connected.
  expect(
    screen.queryByRole('switch', { name: 'Gmail' }),
  ).not.toBeInTheDocument();
  expect(accounts.container.textContent).not.toMatch(
    /[A-Z]:\\|\/Users\/|\/home\//,
  );
  // Google's guide starts at Google's Quick setup for personal use (G1).
  fireEvent.click(screen.getByText('How to set up Google'));
  expect(
    screen.getByRole('link', { name: /Open Quick setup/ }),
  ).toHaveAttribute(
    'href',
    expect.stringContaining('/auth/overview/personal?'),
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Choose X access actions' }),
  );
  expect(screen.getByText('Search posts')).toBeVisible();
  accounts.unmount();

  renderSetting('utilities');
  expect(screen.getByLabelText('Enable Calculator')).toBeChecked();
  expect(screen.getByText('Evaluate calculations locally.')).toBeVisible();
  // The count is of the tools listed: one without a switch isn't listed or counted.
  expect(screen.getByText(/1 of 1 on\./)).toBeVisible();
  expect(screen.queryByText('Timer')).not.toBeInTheDocument();
});

it('updates the Accounts header after Check without reloading the page (B263)', async () => {
  const google = (state: AccountAuthSnapshot['state']) =>
    ({
      ...snapshot.accounts,
      gmail: {
        ...snapshot.accounts.gmail,
        configured: true,
        authentication_state: state,
      },
      calendar: {
        ...snapshot.accounts.calendar,
        configured: true,
        authentication_state: state,
      },
    }) as SettingsSnapshot['accounts'];
  const saved = { ...snapshot, accounts: google('saved_unchecked') };
  const checked = {
    ...snapshot,
    revision: 'settings-checked',
    accounts: google('connected'),
  };
  const auth = (
    account: AccountAuthSnapshot['account'],
  ): AccountAuthSnapshot => ({
    schema_version: 1,
    account,
    revision: 'a'.repeat(64),
    configured: true,
    state: 'saved_unchecked',
    token_files: account === 'google' ? 2 : 1,
    sign_in: 'this_computer',
  });
  const state = { handshake: { authentication_kind: 'local_owner' } };
  const controller = {
    subscribe: () => () => undefined,
    getSnapshot: () => state,
    accountAuth: vi.fn(async (account: AccountAuthSnapshot['account']) =>
      auth(account),
    ),
    accountAuthCommand: vi.fn(
      async (
        _account: AccountAuthSnapshot['account'],
        command: AccountAuthCommand,
      ) => ({
        schema_version: 1,
        command_id: command.command_id,
        account: command.account,
        action: command.action,
        phase: 'completed',
        message: 'Account token is healthy.',
        snapshot: { ...auth(command.account), state: 'connected' },
      }),
    ),
    accountAuthReceipt: vi.fn(),
    cancelAccountAuth: vi.fn(),
    githubAccess: vi.fn(() => new Promise(() => {})),
  } as unknown as ClientController;
  const refreshSnapshot = vi.fn(async () => checked);
  function Page() {
    const [current, setCurrent] = useState<SettingsSnapshot>(saved);
    return (
      <AccountsSnapshotPanel
        snapshot={current.accounts}
        mutation={{
          ...mutation,
          page: 'accounts',
          refreshSnapshot,
          onSnapshot: setCurrent,
        }}
        showActions
      />
    );
  }
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <MemoryRouter>
        <Page />
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  expect(screen.getByText('0 signed in')).toBeVisible();
  const googleRow = screen
    .getByText('Google', { selector: '.settings-row-label' })
    .closest('.settings-row') as HTMLElement;
  expect(within(googleRow).getByText('Not checked yet')).toBeVisible();
  fireEvent.click(
    await within(googleRow).findByRole('button', { name: 'Check Google' }),
  );
  // Gmail and Calendar are one Google account in the count.
  expect(await screen.findByText('1 signed in')).toBeVisible();
  expect(within(googleRow).getByText('Signed in')).toBeVisible();
  expect(refreshSnapshot).toHaveBeenCalledTimes(1);
});

it('the search model says its size, then how far its download is (N28)', async () => {
  let finish = () => {};
  const run = mutation.execute;
  const at = (done_bytes: number, running: boolean) => ({
    schema_version: 1 as const,
    downloads: [
      {
        field: 'local_model.download' as const,
        total_bytes: 671_401_370,
        done_bytes,
        running,
      },
    ],
  });
  let now = at(0, false);
  mutation.page = 'models';
  mutation.downloads = vi.fn(async () => now);
  mutation.execute = vi.fn(async (...sent: Parameters<typeof run>) => {
    now = at(335_700_685, true);
    await new Promise<void>((resolve) => (finish = resolve));
    now = at(0, false);
    return run(...sent);
  });
  render(
    <SearchModel
      snapshot={{
        ...snapshot.documents,
        local_runtime: { state: 'missing', detail: 'Not downloaded.' },
      }}
      mutation={mutation}
    />,
  );
  fireEvent.click(screen.getByText('Search index'));
  // Beside both of its Download buttons: the model's own and the memories' (U36).
  const sizes = await screen.findAllByText('671 MB download');
  expect(sizes).toHaveLength(2);
  sizes.forEach((size) => expect(size).toBeVisible());
  fireEvent.click(
    screen.getByRole('button', { name: 'download search model' }),
  );
  expect(
    await screen.findByText('50% of 671 MB', undefined, { timeout: 3000 }),
  ).toBeVisible();
  await act(async () => finish());
  expect(await screen.findByText('download search model: done.')).toBeVisible();
});

it.each([
  ['missing', ['Download']],
  ['partial', ['Download']],
  ['loading', []],
  ['failed', ['Retry', 'Repair']],
  ['cached', ['Repair']],
  ['ready', ['Repair']],
] as const)(
  'a search model that is %s offers only what fits',
  (state, offered) => {
    mutation.page = 'models';
    render(
      <SearchModel
        snapshot={{
          ...snapshot.documents,
          local_runtime: { state, detail: "It didn't load." },
        }}
        mutation={mutation}
      />,
    );
    fireEvent.click(screen.getByText('Search index'));
    const row = screen
      .getByText('Search model files')
      .closest<HTMLElement>('[data-setting-anchor]')!;
    expect(
      within(row)
        .queryAllByRole('button')
        .map((button) => button.textContent),
    ).toEqual(offered);
    expect(row).not.toHaveTextContent(/cache|recall|index/);
  },
);

it('the search model’s row says what stops search, as Knowledge does', async () => {
  mutation.page = 'models';
  const line = 'Search model changed: rebuild 312 memories.';
  render(
    <MemoryRouter>
      <SearchModel
        snapshot={{
          ...snapshot.documents,
          local_runtime: { state: 'ready', detail: 'Loaded.' },
        }}
        mutation={mutation}
        readHealth={async () => ({
          schema_version: 1,
          state: 'needs_rebuild',
          line,
          detail: '',
          action: {
            kind: 'rebuild',
            label: 'Rebuild',
            href: '/settings/models#search-index',
          },
        })}
      />
    </MemoryRouter>,
  );
  const row = (await screen.findByText(line)).closest<HTMLElement>(
    '[data-setting-anchor]',
  )!;
  expect(row).toHaveAttribute('data-setting-anchor', 'search-model');
  expect(within(row).getByRole('link', { name: 'Rebuild' })).toHaveAttribute(
    'href',
    '/settings/models#search-index',
  );
});

it('while the search model is repaired, its row shows only the progress', async () => {
  mutation.page = 'models';
  mutation.downloads = vi.fn(async () => ({
    schema_version: 1 as const,
    downloads: [
      {
        field: 'local_model.repair' as const,
        total_bytes: 671_401_370,
        done_bytes: 335_700_685,
        running: true,
      },
    ],
  }));
  render(
    <SearchModel
      snapshot={{
        ...snapshot.documents,
        local_runtime: { state: 'failed', detail: "It didn't load." },
      }}
      mutation={mutation}
    />,
  );
  fireEvent.click(screen.getByText('Search index'));
  expect(await screen.findByText('50% of 671 MB')).toBeVisible();
  const row = screen
    .getByText('Search model files')
    .closest<HTMLElement>('[data-setting-anchor]')!;
  expect(within(row).queryByRole('button')).toBeNull();
  expect(within(row).queryByText("Couldn't load")).toBeNull();
});

it.each([
  ['updating', 2000],
  ['pending', 10_000],
] as const)(
  'a memory index that is %s is read again until it is done',
  async (state, every) => {
    vi.useFakeTimers();
    try {
      mutation.page = 'models';
      const documents = (memory: 'updating' | 'pending' | 'not_checked') => ({
        ...snapshot.documents,
        local_runtime: { state: 'cached' as const, detail: '' },
        memory_index: { state: memory, detail: '' },
      });
      const done = { ...snapshot, documents: documents('not_checked') };
      mutation.refreshSnapshot = vi.fn(async () => done);
      const page = render(
        <SearchModel snapshot={documents(state)} mutation={mutation} />,
      );
      await act(() => vi.advanceTimersByTimeAsync(every - 1));
      expect(mutation.onSnapshot).not.toHaveBeenCalled();
      await act(() => vi.advanceTimersByTimeAsync(1));
      expect(mutation.onSnapshot).toHaveBeenCalledWith(done);
      page.rerender(
        <SearchModel snapshot={done.documents} mutation={mutation} />,
      );
      await act(() => vi.advanceTimersByTimeAsync(60_000));
      expect(mutation.refreshSnapshot).toHaveBeenCalledTimes(1);
    } finally {
      vi.useRealTimers();
    }
  },
);

it('a search model that loads is followed until it is ready', async () => {
  vi.useFakeTimers();
  try {
    mutation.page = 'models';
    const ready = {
      ...snapshot,
      documents: {
        ...snapshot.documents,
        local_runtime: { state: 'ready' as const, detail: 'Loaded.' },
      },
    };
    mutation.refreshSnapshot = vi.fn(async () => ready);
    render(
      <SearchModel
        snapshot={{
          ...snapshot.documents,
          local_runtime: { state: 'loading', detail: '' },
        }}
        mutation={mutation}
      />,
    );
    await act(() => vi.advanceTimersByTimeAsync(2000));
    expect(mutation.onSnapshot).toHaveBeenCalledWith(ready);
  } finally {
    vi.useRealTimers();
  }
});

it.each([
  ['missing', 'Not built yet'],
  ['not_checked', 'Not checked'],
  ['pending', 'Waiting'],
  ['updating', 'Updating…'],
  ['ready', 'Ready'],
  ['current', 'Up to date'],
  ['stale', 'Needs a rebuild'],
  ['partial', 'Partly built'],
  ['failed', 'Needs a rebuild'],
  ['unavailable', "Couldn't be checked"],
  ['loading', 'Loading…'],
  ['inactive', 'Not in use'],
  ['idle', 'Not loaded'],
  ['cached', 'Downloaded'],
] as const)(
  'says a memory index that is %s in words, never as its id (B339)',
  (state, words) => {
    mutation.page = 'models';
    render(
      <SearchModel
        snapshot={{
          ...snapshot.documents,
          document_vectors: { state: 'stale', detail: 'Rebuild it.' },
          // Its files are here (a missing model is what the memory index would say instead).
          local_runtime: { state: 'failed', detail: "It didn't load." },
          memory_index: { state, detail: 'Its help.' },
        }}
        mutation={mutation}
      />,
    );
    // A document index to rebuild opens Search index by itself.
    expect(screen.getByText('Search index').closest('details')).toHaveAttribute(
      'open',
    );
    const memory = screen.getByText('Its help.').parentElement!;
    expect(within(memory).getByText(words)).toBeVisible();
    // The search model is loaded, not built; the document index here needs a rebuild.
    expect(screen.getAllByText("Couldn't load")[0]).toBeVisible();
    expect(screen.getAllByText('Needs a rebuild')[0]).toBeVisible();
    expect(document.body).not.toHaveTextContent(
      /not_checked|Memory index: |Local model: |Document index: /,
    );
  },
);

it.each([
  ['missing', "Row-Bot's memory search model isn't on this computer any more."],
  ['partial', "Row-Bot's memory search model is only partly downloaded."],
] as const)(
  'a memory index whose search model is %s offers Download, not Rebuild',
  (state, detail) => {
    mutation.page = 'models';
    render(
      <SearchModel
        snapshot={{
          ...snapshot.documents,
          local_runtime: { state, detail: 'Not downloaded.' },
          memory_index: { state: 'missing', detail },
        }}
        mutation={mutation}
      />,
    );
    fireEvent.click(screen.getByText('Search index'));
    const row = screen
      .getByText('Memory index')
      .closest<HTMLElement>('[data-setting-anchor]')!;
    expect(row).toHaveTextContent(detail);
    expect(row).toHaveTextContent('Needs its search model');
    expect(row).not.toHaveTextContent('Not built yet');
    expect(
      within(row)
        .queryAllByRole('button')
        .map((button) => button.textContent),
    ).toEqual(['Download']);
    expect(
      within(row).getByRole('button', {
        name: 'download search model for memories',
      }),
    ).toBeVisible();
  },
);

it('Documents say where search runs: this computer, or the Row-Bot server (U7)', () => {
  mutation.page = 'models';
  const show = () =>
    render(<SearchModel snapshot={snapshot.documents} mutation={mutation} />);
  const desktop = show();
  expect(
    screen.getByText(
      /^Indexing and searching happen on this computer, and nothing is sent to do them\./,
    ),
  ).toBeVisible();
  desktop.unmount();
  setPlace({ kind: 'hosted', host_name: 'PikaPods' });
  const hosted = show();
  const runs = screen.getByRole('radiogroup', { name: 'Search runs' });
  expect(
    within(runs).getByRole('radio', { name: 'Your Row-Bot server' }),
  ).toHaveAttribute('aria-checked', 'true');
  expect(
    screen.getByText(
      /^Indexing and searching happen on your Row-Bot server at PikaPods, and nothing is sent to do them\. Cloud sends/,
    ),
  ).toBeVisible();
  hosted.unmount();
  setPlace({ kind: 'server' });
  show();
  expect(
    screen.getByText(
      /^Indexing and searching happen on the computer Row-Bot runs on, and nothing is sent to do them\./,
    ),
  ).toBeVisible();
  expect(document.body).not.toHaveTextContent(/this computer/);
});

it('Memory & documents says how the search model is and sends it to Models (A1, D1)', () => {
  const show = (documents: SettingsSnapshot['documents']) =>
    render(
      <MemoryRouter>
        <SearchModelMoved snapshot={documents} />
      </MemoryRouter>,
    );
  const missing = show({
    ...snapshot.documents,
    local_runtime: { state: 'missing', detail: 'Not downloaded.' },
  });
  expect(screen.getByText('Not downloaded')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Open in Models' })).toHaveAttribute(
    'href',
    '/settings/models#search-model',
  );
  // Nothing to change here: the model is chosen in one place.
  expect(screen.queryByRole('radiogroup')).toBeNull();
  expect(screen.queryByRole('combobox')).toBeNull();
  missing.unmount();
  show({
    ...snapshot.documents,
    local_runtime: { state: 'ready', detail: 'Loaded.' },
  });
  expect(screen.queryByText('Not downloaded')).toBeNull();
});

it.each([
  [
    'local model',
    'embedding.local_model',
    'nomic-v1.5',
    18,
    12,
    /^Search for your 18 memories and 12 documents has to be rebuilt with the new model, on this computer\. Until then they're found by their words\./,
  ],
  [
    'cloud move',
    'embedding.provider',
    'cloud',
    1,
    0,
    /^Your documents and memories will be sent to OpenAI to be indexed\. Search for your 1 memory has to be rebuilt with the new model, by OpenAI\./,
  ],
  [
    'how many memories unknown',
    'embedding.local_model',
    'nomic-v1.5',
    null,
    0,
    /^Search for your saved memories and documents has to be rebuilt with the new model, on this computer\. Until then they're found by their words\./,
  ],
  [
    'how many documents unknown',
    'embedding.local_model',
    'nomic-v1.5',
    18,
    null,
    /^Search for your saved memories and documents has to be rebuilt with the new model, on this computer\. Until then they're found by their words\./,
  ],
  ['nothing saved yet', 'embedding.local_model', 'nomic-v1.5', 0, 0, null],
] as const)(
  'a new search model asks first with what it rebuilds: %s (A1)',
  async (_case, field, value, memories, documents, question) => {
    mutation.page = 'models';
    render(
      <SearchModel
        snapshot={{
          ...snapshot.documents,
          indexed_documents: documents,
          embedding: {
            ...snapshot.documents.embedding,
            local_options: [
              ...snapshot.documents.embedding.local_options,
              { value: 'nomic-v1.5', label: 'Nomic' },
            ],
          },
        }}
        memories={memories}
        mutation={mutation}
      />,
    );
    if (field === 'embedding.provider')
      fireEvent.click(
        within(
          screen.getByRole('radiogroup', { name: 'Search runs' }),
        ).getByRole('radio', { name: 'Cloud' }),
      );
    else
      fireEvent.change(screen.getByLabelText('Search model'), {
        target: { value },
      });
    if (question === null) {
      // Nothing to lose: it saves at once, from the Models page.
      await waitFor(() =>
        expect(mutation.review).toHaveBeenCalledWith(
          expect.objectContaining({ page: 'models', field, value }),
          expect.any(AbortSignal),
        ),
      );
      return;
    }
    const ask = screen.getByRole('group', {
      name: `Confirm ${field === 'embedding.provider' ? 'Search runs' : 'Search model'}`,
    });
    expect(ask).toHaveTextContent(question);
    expect(mutation.review).not.toHaveBeenCalled();
    fireEvent.click(within(ask).getByRole('button', { name: 'Change it' }));
    await waitFor(() =>
      expect(mutation.review).toHaveBeenCalledWith(
        expect.objectContaining({ page: 'models', field, value }),
        expect.any(AbortSignal),
      ),
    );
  },
);

it('renders editable document, tool, and preference owners', async () => {
  mutation.page = 'models';
  const documents = render(
    <SearchModel snapshot={snapshot.documents} mutation={mutation} />,
  );
  const runs = screen.getByRole('radiogroup', { name: 'Search runs' });
  expect(
    within(runs).getByRole('radio', { name: 'This computer' }),
  ).toHaveAttribute('aria-checked', 'true');
  expect(screen.getByLabelText('Search model')).toHaveValue('qwen3-0.6b');
  expect(screen.getByLabelText('Free memory when idle')).toBeChecked();
  expect(screen.getByLabelText('Index size')).toHaveValue(null);
  expect(screen.getByText('Finds your memories and documents.')).toBeVisible();
  // Index health and maintenance sit under Search index.
  expect(
    screen.getByText('Search index').closest('details'),
  ).not.toHaveAttribute('open');
  fireEvent.click(screen.getByText('Search index'));
  expect(screen.getAllByText('Downloaded')[0]).toBeVisible();
  expect(screen.getByText('Waiting')).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Rebuild document index' }),
  ).toBeEnabled();
  expect(
    screen.getByRole('button', { name: 'repair search model' }),
  ).toBeEnabled();
  fireEvent.click(
    screen.getByRole('button', { name: 'Rebuild document index' }),
  );
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        page: 'models',
        field: 'vectors.rebuild',
        value: true,
      }),
      expect.any(AbortSignal),
    ),
  );
  fireEvent.click(within(runs).getByRole('radio', { name: 'Cloud' }));
  expect(screen.getByLabelText('Search model')).toHaveValue(
    'openai:text-embedding-3-small',
  );
  // Data would leave this computer, so it asks first (decision 19).
  const ask = screen.getByRole('group', { name: 'Confirm Search runs' });
  expect(ask).toHaveTextContent(/will be sent to OpenAI to be indexed/);
  expect(mutation.review).not.toHaveBeenCalledWith(
    expect.objectContaining({ field: 'embedding.provider' }),
    expect.anything(),
  );
  fireEvent.click(within(ask).getByRole('button', { name: 'Cancel' }));
  expect(screen.getByLabelText('Search model')).toHaveValue('qwen3-0.6b');
  documents.unmount();

  mutation.page = 'tools';
  const tools = render(
    <>
      <ToolConfigurationSnapshot
        snapshot={snapshot.tools}
        mutation={mutation}
      />
      <ToolOffering snapshot={snapshot.tools} mutation={mutation} />
    </>,
  );
  // How tools are offered is last, under Advanced.
  expect(
    screen.getByRole('radio', {
      name: 'Only the ones a request needs (recommended)',
    }),
  ).toBeChecked();
  expect(
    screen
      .getByRole('radio', {
        name: 'Only the ones a request needs (recommended)',
      })
      .closest('details'),
  ).not.toHaveAttribute('open');
  // Named for what it is, as Apps › Tavily names the same switch.
  expect(screen.getByLabelText('Enable Tavily web search')).toBeChecked();
  expect(
    screen.getByText(/Search the live web with your own Tavily key\./),
  ).toBeVisible();
  expect(screen.queryByLabelText('Search API key')).not.toBeInTheDocument();
  fireEvent.click(screen.getByText('Key and setup'));
  fireEvent.click(
    screen.getByRole('button', { name: 'Replace Search API key' }),
  );
  expect(screen.getByLabelText('Search API key')).toHaveAttribute(
    'type',
    'password',
  );
  tools.unmount();

  mutation.page = 'preferences';
  const preferences = render(
    <MemoryRouter>
      <PreferencesSnapshotPanel
        snapshot={snapshot.preferences}
        mutation={mutation}
      />
    </MemoryRouter>,
  );
  expect(screen.getByLabelText('Name')).toHaveValue('Row-Bot');
  expect(screen.getByRole('textbox', { name: 'Personality' })).toBeVisible();
  // The preview and the count are one muted line under the text box.
  expect(
    screen.getByText(/Row-Bot starts every chat as: “You are Row-Bot/),
  ).toBeVisible();
  expect(screen.getByText('0 / 200')).toBeVisible();
  // "Learn new skills" lives in Settings › Learning (D29).
  expect(screen.queryByLabelText('Learn new skills')).toBeNull();
  const openIn = screen.getByRole('radiogroup', { name: 'Open in' });
  // Two choices: the app window (the browser opens when it can't) or the browser.
  expect(
    within(openIn)
      .getAllByRole('radio')
      .map((radio) => radio.textContent?.trim()),
  ).toEqual(['App window', 'Browser']);
  expect(
    within(openIn).getByRole('radio', { name: 'App window' }),
  ).toHaveAttribute('aria-checked', 'true');
  // The Dream Cycle is memory's job: a link to it in Memory & documents, no switch here (audit #9).
  expect(screen.queryByLabelText('Start hour')).toBeNull();
  expect(
    screen.getByRole('link', {
      name: 'Open Dream Cycle in Memory & documents',
    }),
  ).toHaveAttribute('href', '/settings/knowledge#dream-cycle');
  expect(screen.getByText('Row-Bot opens in its own window')).toBeVisible();
  // Updates and migration moved to their own System pages.
  expect(screen.queryByText(/No update check runs/)).toBeNull();
  preferences.unmount();
  render(
    <PreferencesSnapshotPanel
      snapshot={snapshot.preferences}
      mutation={mutation}
      part="updates"
    />,
  );
  expect(screen.getAllByText('Row-Bot 1.0.0')[0]).toBeVisible();
  expect(screen.getByText('Advanced').closest('details')).not.toHaveAttribute(
    'open',
  );
  expect(screen.getByText(/No update check runs/)).toBeVisible();
  expect(
    within(
      screen.getByRole('radiogroup', { name: 'Update channel' }),
    ).getByRole('radio', { name: 'Stable' }),
  ).toHaveAttribute('aria-checked', 'true');
});

it('a known host’s Updates page shows the version and who updates it, and nothing to set (H3, U6)', async () => {
  const hosted = {
    ...snapshot,
    system: {
      ...snapshot.system,
      hosted_by: {
        id: 'pikapods',
        name: 'PikaPods',
        home_url: 'https://www.pikapods.com/',
        support_url: null,
        status_url: null,
        manage_url: null,
        unit: 'pod',
        runs: 'the server, billing and backups',
        applies_updates: true,
        updates_help:
          'They test each release first, so new versions usually arrive within a week.',
      },
    },
  } satisfies SettingsSnapshot;
  const updates: UpdateSnapshot = {
    schema_version: 1,
    revision: 'a'.repeat(64),
    channel: 'stable',
    current_version: '1.0.0',
    last_check: null,
    last_success: null,
    skipped_versions: [],
    available: null,
    dev_install: false,
    mode: 'external',
    auto_check: true,
    auto_download: true,
    engine: {
      phase: 'idle',
      version: null,
      step: null,
      message: null,
      error: null,
      retryable: false,
      apply_when: null,
      full_installer_url: null,
      downloaded: 0,
      total: 0,
    },
    previous_version: null,
    legacy_install: false,
    host: {
      state: 'unknown',
      current_version: null,
      available_version: null,
      message: null,
      notes_url: 'https://github.com/example/row-bot/releases/tag/v1.0.0',
      updated_at: null,
      request: null,
    },
    active_work: [],
    held_back: null,
    feed_url: null,
  };
  const state = { conversations: [], selectedConversationId: null };
  const known: Record<string, unknown> = {
    getSnapshot: () => state,
    subscribe: () => () => {},
    settingsSnapshot: async () => hosted,
    updates: async () => updates,
  };
  const controller = new Proxy(known, {
    get: (target, key: string) =>
      key in target ? target[key] : () => new Promise(() => {}),
  }) as unknown as ClientController;
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <OverlayProvider>
        <MemoryRouter initialEntries={['/settings/updates']}>
          <Routes>
            <Route path="settings/:setting/*" element={<SettingRoute />} />
          </Routes>
        </MemoryRouter>
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  expect(await screen.findByText('Updated by PikaPods')).toBeVisible();
  expect(screen.getByText('Row-Bot 1.0.0')).toBeVisible();
  expect(
    screen.getByRole('link', { name: 'What’s new in Row-Bot 1.0.0' }),
  ).toBeVisible();
  // The host picks and installs releases: no channel, checks or details.
  expect(
    screen.queryByRole('radiogroup', { name: 'Update channel' }),
  ).toBeNull();
  expect(screen.queryByText(/checked/)).toBeNull();
  expect(screen.queryByText('Advanced')).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'Check for updates' }),
  ).toBeNull();
});

it('the way in from first run opens the import from Hermes, and a row says what still waits to be checked (U137)', async () => {
  const state = { conversations: [], selectedConversationId: null };
  const known: Record<string, unknown> = {
    getSnapshot: () => state,
    subscribe: () => () => {},
    settingsSnapshot: async () => ({
      ...snapshot,
      preferences: {
        ...snapshot.preferences,
        migration: { available: true, sources: ['Hermes Agent', 'OpenClaw'] },
      },
    }),
    memoryImportSources: async () => ({
      waiting: [
        { batch_id: 'a', sources: ['Hermes Agent'], found: 2 },
        { batch_id: 'b', sources: ['OpenClaw'], found: 1 },
      ],
    }),
  };
  const controller = new Proxy(known, {
    get: (target, key: string) =>
      key in target ? target[key] : () => new Promise(() => {}),
  }) as unknown as ClientController;
  render(
    <RuntimeContext.Provider
      value={{
        controller,
        platform: {
          discover: () => new Promise(() => {}),
        } as unknown as ClientPlatform,
      }}
    >
      <OverlayProvider>
        <MemoryRouter initialEntries={['/settings/data#import-everything']}>
          <Routes>
            <Route path="settings/:setting/*" element={<SettingRoute />} />
          </Routes>
        </MemoryRouter>
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Scan folders' })).toBeVisible(),
  );
  expect(
    screen.getByRole('button', { name: /^Memories from ChatGPT/ }),
  ).toHaveTextContent('3 memories waiting for you');
});

it('System starts with the Hosted by card only when a known host runs Row-Bot (U5)', async () => {
  const state = { conversations: [], selectedConversationId: null };
  const show = (value: SettingsSnapshot) => {
    const known: Record<string, unknown> = {
      getSnapshot: () => state,
      subscribe: () => () => {},
      settingsSnapshot: async () => value,
    };
    const controller = new Proxy(known, {
      get: (target, key: string) =>
        key in target ? target[key] : () => new Promise(() => {}),
    }) as unknown as ClientController;
    return render(
      <RuntimeContext.Provider
        value={{ controller, platform: {} as ClientPlatform }}
      >
        <OverlayProvider>
          <MemoryRouter initialEntries={['/settings/system']}>
            <Routes>
              <Route path="settings/:setting/*" element={<SettingRoute />} />
            </Routes>
          </MemoryRouter>
        </OverlayProvider>
      </RuntimeContext.Provider>,
    );
  };
  const hosted = {
    ...snapshot,
    system: {
      ...snapshot.system,
      hosted_by: {
        id: 'pikapods',
        name: 'PikaPods',
        home_url: 'https://www.pikapods.com/',
        support_url: 'https://docs.pikapods.com/',
        status_url: null,
        manage_url: 'https://www.pikapods.com/pods',
        unit: 'pod',
        runs: 'the server, billing and backups',
        applies_updates: true,
        updates_help:
          'They test each release first, so new versions usually arrive within a week.',
      },
      memory: { limit_bytes: 2 * 2 ** 30, used_bytes: 2 ** 29 },
    },
  } satisfies SettingsSnapshot;
  show(hosted);
  const card = await screen.findByRole('region', {
    name: 'Hosted by PikaPods',
  });
  expect(
    within(card).getByText('Row-Bot 1.0.0 · updated by PikaPods'),
  ).toBeVisible();
  expect(within(card).getByText('Memory 0.5 GB of 2 GB')).toBeVisible();
  // At the top: before the page's own groups.
  const workspace = screen.getByRole('region', { name: 'Workspace' });
  expect(
    card.compareDocumentPosition(workspace) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  cleanup();

  // A server with no known host (or the desktop): today's System page.
  show({
    ...snapshot,
    system: {
      ...snapshot.system,
      memory: { limit_bytes: 2 * 2 ** 30, used_bytes: 2 ** 29 },
    },
  });
  expect(
    await screen.findByRole('region', { name: 'Workspace' }),
  ).toBeVisible();
  expect(screen.queryByText(/Hosted by/)).toBeNull();
  expect(screen.queryByText(/Memory .* of/)).toBeNull();
});

it('Devices on a hosted Row-Bot keeps the devices and drops how the server is reached', () => {
  setPlace({ kind: 'hosted', host_name: 'PikaPods' });
  renderSetting('access');
  expect(screen.getByText('0 devices')).toBeVisible();
  // Its host runs the network: no listen mode, Tailscale or public link here.
  expect(screen.queryByText('Your Row-Bot server only')).toBeNull();
  expect(
    screen.queryByText('Network, allowed addresses and the public link'),
  ).toBeNull();
  cleanup();

  // A self-hosted server keeps all of it.
  setPlace({ kind: 'server' });
  renderSetting('access');
  expect(screen.getByText('Your Row-Bot server only')).toBeVisible();
  expect(
    screen.getByText('Network, allowed addresses and the public link'),
  ).toBeVisible();
});

it('uses NiceGUI friendly research-tool labels and owner order', () => {
  mutation.page = 'tools';
  const configured = {
    ...snapshot.tools,
    items: [
      ...snapshot.tools.items.map((tool) => ({
        ...tool,
        label: 'web_search',
      })),
      {
        tool_id: 'youtube',
        label: 'youtube',
        available: true,
        enabled: true,
        configured_fields: [],
        credentials: [],
      },
      {
        tool_id: 'wolfram_alpha',
        label: 'wolfram_alpha',
        available: true,
        enabled: false,
        configured_fields: [],
        credentials: [],
      },
      {
        tool_id: 'arxiv',
        label: 'arxiv',
        available: true,
        enabled: true,
        configured_fields: [],
        credentials: [],
      },
      {
        tool_id: 'wikipedia',
        label: 'wikipedia',
        available: true,
        enabled: true,
        configured_fields: [],
        credentials: [],
      },
      {
        tool_id: 'duckduckgo',
        label: 'duckduckgo',
        available: true,
        enabled: true,
        configured_fields: [],
        credentials: [],
      },
    ],
  };
  render(
    <ToolConfigurationSnapshot snapshot={configured} mutation={mutation} />,
  );
  // In the owner's order, by their switches' names.
  expect(
    screen
      .getAllByRole('switch', { name: /^Enable / })
      .map((toggle) => toggle.getAttribute('aria-label')),
  ).toEqual([
    'Enable arXiv',
    'Enable DuckDuckGo',
    'Enable Tavily web search',
    'Enable Wikipedia',
    'Enable Wolfram Alpha',
    'Enable YouTube',
  ]);
  expect(screen.getByLabelText('Enable arXiv')).toBeChecked();
  expect(screen.queryByText('web_search')).not.toBeInTheDocument();
});

describe('SearchApi search, which needs a key', () => {
  const tool = (
    tool_id: string,
    enabled: boolean,
    name?: string,
    key = { configured: tool_id === 'web_search', refused: false },
  ) => ({
    tool_id,
    label: tool_id,
    available: true,
    enabled,
    configured_fields: [],
    credentials: name
      ? [
          {
            label: `${tool_id} key`,
            name,
            ...key,
            source: 'none',
            fingerprint: '',
          },
        ]
      : [],
  });
  const row = (
    enabled: boolean,
    youcom: boolean,
    tavily: boolean,
    key = { configured: false, refused: false },
  ) => {
    mutation.page = 'tools';
    render(
      <ToolConfigurationSnapshot
        snapshot={{
          ...snapshot.tools,
          items: [
            tool('searchapi_search', enabled, 'SEARCHAPI_API_KEY', key),
            tool('youcom_search', youcom),
            tool('web_search', tavily, 'TAVILY_API_KEY'),
          ],
        }}
        mutation={mutation}
      />,
    );
    return screen
      .getByLabelText('Enable SearchApi search')
      .closest<HTMLElement>('.settings-row')!;
  };

  it('asks for the key', () => {
    const item = row(false, true, true);
    expect(item).toHaveTextContent('Needs a key');
    expect(item).not.toHaveTextContent('Row-Bot asks it first');
    fireEvent.click(within(item).getByRole('button', { name: 'Add key' }));
    expect(
      within(item).getByRole('button', { name: 'Add searchapi_search key' }),
    ).toBeVisible();
  });

  it.each([
    [true, true, 'Tavily web search is on too'],
    [true, false, 'You.com search is on too'],
  ])('names the service asked before it', (youcom, tavily, said) => {
    const item = row(true, youcom, tavily);
    expect(item).toHaveTextContent(said);
    // Its own missing key stops no search while another service is asked.
    expect(item).not.toHaveTextContent('web searches fail');
  });

  it('says that web searches fail without the key, before and after it is turned on', () => {
    expect(row(false, false, false)).toHaveTextContent(
      'Needs a key: web searches fail if you turn it on without one',
    );
    cleanup();
    expect(row(true, false, false)).toHaveTextContent(
      'On, but it has no key yet: web searches fail until you add one',
    );
    cleanup();
    expect(
      row(true, false, false, { configured: true, refused: false }),
    ).not.toHaveTextContent('fail');
  });

  it('says a refused key was refused, and what to do about it', () => {
    const refused = { configured: true, refused: true };
    const item = row(true, false, false, refused);
    expect(item).toHaveTextContent(
      'This key was refused: web searches fail until you replace it or turn this off',
    );
    expect(item).toHaveTextContent('Key and setup');
    cleanup();
    expect(row(false, false, false, refused)).toHaveTextContent(
      'This key was refused when it was last used: replace it',
    );
  });

  it.each([
    ['it is the one asked', true, false, false, true],
    ['Tavily is asked first', true, false, true, false],
    ['You.com is asked first', true, true, false, false],
    ['it is off', false, false, false, false],
  ])(
    'before its key is removed, says web searches will fail only when they will: %s',
    (_case, enabled, youcom, tavily, fails) => {
      const item = row(enabled, youcom, tavily, {
        configured: true,
        refused: false,
      });
      fireEvent.click(
        within(item).getByRole('button', {
          name: 'Remove searchapi_search key',
          hidden: true,
        }),
      );
      const question = screen.getByRole('dialog', {
        name: 'Remove the searchapi_search key?',
      });
      expect(question).toHaveTextContent('stops using it right away.');
      const said =
        'Web searches then fail until you save a key again or turn SearchApi search off.';
      if (fails) expect(question).toHaveTextContent(said);
      else expect(question).not.toHaveTextContent('Web searches');
    },
  );
});

describe('You.com search, whose key is optional', () => {
  const row = (
    key: Partial<{ configured: boolean; refused: boolean }> = {},
    enabled = false,
    tavily = false,
  ) => {
    mutation.page = 'tools';
    render(
      <ToolConfigurationSnapshot
        snapshot={{
          ...snapshot.tools,
          items: [
            {
              tool_id: 'youcom_search',
              label: 'You.com Search',
              available: true,
              enabled,
              configured_fields: [],
              credentials: [
                {
                  label: 'You.com API key',
                  name: 'YDC_API_KEY',
                  optional: true,
                  configured: false,
                  source: 'none',
                  fingerprint: '',
                  ...key,
                },
              ],
            },
            {
              tool_id: 'web_search',
              label: 'Web Search',
              available: true,
              enabled: tavily,
              configured_fields: [],
              credentials: [
                {
                  label: 'Tavily API Key',
                  name: 'TAVILY_API_KEY',
                  configured: tavily,
                  source: 'none',
                  fingerprint: '',
                },
              ],
            },
          ],
        }}
        mutation={mutation}
      />,
    );
    return screen
      .getByLabelText('Enable You.com search')
      .closest<HTMLElement>('.settings-row')!;
  };
  const free = /Without a key, your searches go to You\.com's free service\./;

  it('says where searches go before it is turned on, and offers the key', () => {
    const item = row();
    expect(item).toHaveTextContent(free);
    expect(item).not.toHaveTextContent('Needs a key');
    fireEvent.click(within(item).getByRole('button', { name: 'Add key' }));
    expect(
      within(item).getByRole('button', { name: 'Add You.com API key' }),
    ).toBeVisible();
  });

  it('says the same once it is on, never that it fails without a key', () => {
    const item = row({}, true);
    expect(item).toHaveTextContent(free);
    expect(item).not.toHaveTextContent('it fails until you add one');
    expect(item).not.toHaveTextContent('Tavily');
  });

  it('drops the free service once a key is saved', () => {
    const item = row({ configured: true }, true);
    expect(item).not.toHaveTextContent(free);
    expect(item).toHaveTextContent('Key and setup');
  });

  it('says a refused key was refused, with its field at hand', () => {
    const item = row({ configured: true, refused: true }, true);
    expect(item).toHaveTextContent(
      'This key was refused: searches fail until you replace or remove it',
    );
    expect(item).toHaveTextContent('Key and setup');
  });

  it('says Tavily is asked first while both are on', () => {
    expect(row({}, true, true)).toHaveTextContent(
      'Tavily web search is on too, and Row-Bot asks it first.',
    );
  });
});

it('installs the chosen Whisper size from Voice settings (B140)', () => {
  mutation.page = 'voice';
  const { rerender } = render(
    <MemoryRouter>
      <VoiceSnapshotPanel
        snapshot={{
          ...snapshot.voice,
          local: { ...snapshot.voice.local, whisper_model: 'base' },
          whisper_options: [
            { value: 'base', label: 'Base (~148 MB, balanced)' },
          ],
        }}
        conversationId="conversation-a"
        mutation={mutation}
      />
    </MemoryRouter>,
  );
  // The size row says where it installs; Set up voice holds the one Install.
  expect(screen.queryByText('Not installed')).toBeNull();
  expect(
    screen.getByText('Set up voice, above, installs the size picked here.'),
  ).toBeVisible();
  // The size reads "Base · 148 MB"; Install sits beside it.
  expect(
    screen.getByRole('option', { name: 'Base · 148 MB' }),
  ).toBeInTheDocument();
  const install = screen.getByRole('button', {
    name: 'Install Whisper Base (~148 MB)',
  });
  expect(install).toHaveTextContent('Install');
  fireEvent.click(install);
  expect(mutation.review).toHaveBeenCalledWith(
    expect.objectContaining({
      page: 'voice',
      field: 'whisper.install',
      value: true,
    }),
    expect.any(AbortSignal),
  );
  rerender(
    <MemoryRouter>
      <VoiceSnapshotPanel
        snapshot={{
          ...snapshot.voice,
          local: { ...snapshot.voice.local, whisper_installed: true },
          whisper_options: [
            { value: 'base', label: 'Base (~148 MB, balanced)' },
          ],
        }}
        conversationId="conversation-a"
        mutation={mutation}
      />
    </MemoryRouter>,
  );
  expect(screen.getByText('Whisper Base (~148 MB) installed')).toBeVisible();
  expect(screen.getByText('Talk and dictation on this computer')).toBeVisible();
  expect(screen.queryByRole('button', { name: /Install Whisper/ })).toBeNull();
});

it('removes a downloaded voice model only after a confirm, and offers it only once installed (S10)', async () => {
  mutation.page = 'voice';
  const installed = (yes: boolean) => ({
    ...snapshot.voice,
    local: {
      ...snapshot.voice.local,
      whisper_installed: yes,
      sensevoice_path_configured: yes,
    },
    tts: { ...snapshot.voice.tts, installed: yes },
  });
  const { rerender } = render(
    <MemoryRouter>
      <VoiceSnapshotPanel
        snapshot={installed(false)}
        conversationId="conversation-a"
        mutation={mutation}
      />
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByText('Advanced'));
  expect(screen.queryByRole('button', { name: /^Remove / })).toBeNull();

  rerender(
    <MemoryRouter>
      <VoiceSnapshotPanel
        snapshot={installed(true)}
        conversationId="conversation-a"
        mutation={mutation}
      />
    </MemoryRouter>,
  );
  for (const name of [
    'Remove the Whisper speech models',
    'Remove SenseVoice Small',
  ]) {
    expect(screen.getByRole('button', { name })).toBeVisible();
  }
  fireEvent.click(
    screen.getByRole('button', { name: 'Remove the Kokoro voices' }),
  );
  expect(
    screen.getByText(/This deletes Row-Bot's copy of the Kokoro voices/),
  ).toBeVisible();
  expect(mutation.review).not.toHaveBeenCalled();
  fireEvent.click(
    screen.getAllByRole('button', { name: 'Remove the Kokoro voices' }).at(-1)!,
  );
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({ page: 'voice', field: 'tts.remove' }),
      expect.any(AbortSignal),
    ),
  );
});

it('names a saved documents model that is not in the list, never its raw reference', () => {
  mutation.page = 'documents';
  render(
    <OverlayProvider>
      <DocumentModelSetting
        snapshot={{
          ...snapshot.documents,
          processing_model: 'model:openai:gpt-4o',
        }}
        mutation={mutation}
        models={[]}
      />
    </OverlayProvider>,
  );
  const picker = screen.getByLabelText('Read documents with', { exact: true });
  expect(picker).toHaveDisplayValue('gpt-4o (not available)');
  expect(picker).toHaveValue('model:openai:gpt-4o');
  expect(picker.textContent).not.toContain('model:');
});

it('picks the model for documents next to the queue and saves at once (U45)', async () => {
  mutation.page = 'documents';
  // Nothing picked is the default: no "Reset … to default" until a model is.
  mutation.defaults = { processing_model: '' };
  render(
    <OverlayProvider>
      <DocumentModelSetting
        snapshot={snapshot.documents}
        mutation={mutation}
        models={[
          {
            model_ref: 'model:ollama:qwen3.8:27b',
            label: 'qwen3.8:27b',
            available: true,
          },
          {
            model_ref: 'model:openai:gpt-4o',
            label: 'GPT-4o',
            available: false,
          },
        ]}
      />
    </OverlayProvider>,
  );
  const picker = screen.getByLabelText('Read documents with', { exact: true });
  // Settings processes without a chat: nothing picked is the default model.
  expect(picker).toHaveDisplayValue('Default model');
  expect(
    screen.queryByRole('button', {
      name: 'Reset Read documents with to default',
    }),
  ).toBeNull();
  expect(
    screen.queryByRole('option', { name: 'GPT-4o (not available)' }),
  ).toBeNull();
  fireEvent.change(picker, { target: { value: 'model:ollama:qwen3.8:27b' } });
  await waitFor(() => expect(mutation.execute).toHaveBeenCalledTimes(1));
  expect(mutation.review).toHaveBeenCalledWith(
    expect.objectContaining({
      page: 'documents',
      field: 'processing_model',
      value: 'model:ollama:qwen3.8:27b',
    }),
    expect.any(AbortSignal),
  );
  expect(
    await notice('Documents are read with qwen3.8:27b'),
  ).toBeInTheDocument();
});

it('saves Open in and the Dream Cycle hours at once, confirmed by the floating notice (B258)', async () => {
  mutation.page = 'preferences';
  render(
    <MemoryRouter>
      <OverlayProvider>
        <PreferencesSnapshotPanel
          snapshot={snapshot.preferences}
          mutation={mutation}
        />
        {/* Memory shows the Dream Cycle's hours, which are preferences fields too. */}
        <DreamCycleGroup
          dream={snapshot.preferences.dream_cycle}
          mutation={mutation}
        />
      </OverlayProvider>
    </MemoryRouter>,
  );
  // Whole hours, in the reader's own clock.
  expect(
    within(screen.getByLabelText('Start hour')).getAllByRole('option'),
  ).toHaveLength(24);
  const openIn = screen.getByRole('radiogroup', { name: 'Open in' });
  fireEvent.click(within(openIn).getByRole('radio', { name: 'Browser' }));
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        page: 'preferences',
        field: 'window_mode',
        value: 'browser',
      }),
      expect.any(AbortSignal),
    ),
  );
  expect(
    await notice('Row-Bot opens there from the next launch'),
  ).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('End hour'), {
    target: { value: '6' },
  });
  await waitFor(() =>
    expect(mutation.review).toHaveBeenLastCalledWith(
      expect.objectContaining({ field: 'dream_cycle.window_end', value: 6 }),
      expect.any(AbortSignal),
    ),
  );
});

it('shows one account alone as its app’s own settings', () => {
  mutation.page = 'accounts';
  const { container } = render(
    <MemoryRouter>
      <OverlayProvider>
        <AccountsSnapshotPanel
          snapshot={snapshot.accounts}
          mutation={mutation}
          only="google"
        />
      </OverlayProvider>
    </MemoryRouter>,
  );
  expect(container.querySelectorAll('.settings-account')).toHaveLength(1);
  expect(screen.getByText('Google')).toBeVisible();
  expect(screen.queryByText('GitHub')).toBeNull();
});

/**
 * Settings search jumps to `data-setting-anchor` rows: every result for a
 * page must name a row that page really renders, or the jump lands nowhere.
 * (Pages whose rows need live owners check theirs in their own tests.)
 */
it.each<SettingsLeafId>([
  'preferences',
  'appearance',
  'voice',
  'tracker',
  'tools',
  'system',
  'access',
  'updates',
  'data',
])(
  'every search result for Settings › %s lands on a rendered row',
  async (leaf) => {
    const everyRow = {
      ...snapshot,
      // A cloud voice is offered, so Read aloud shows Speak with.
      voice: {
        ...snapshot.voice,
        speech_output_providers: [
          { value: 'local', label: 'Local' },
          { value: 'elevenlabs', label: 'ElevenLabs Flash' },
        ],
      },
      tools: {
        ...snapshot.tools,
        items: [
          ...snapshot.tools.items,
          {
            tool_id: 'wolfram_alpha',
            label: 'Wolfram Alpha',
            available: true,
            enabled: false,
            configured_fields: [],
            credentials: [
              {
                label: 'Wolfram Alpha App ID',
                name: 'app_id',
                configured: false,
                source: '',
                fingerprint: '',
              },
            ],
          },
          {
            tool_id: 'youcom_search',
            label: 'You.com Search',
            available: true,
            enabled: false,
            configured_fields: [],
            credentials: [
              {
                label: 'You.com API key',
                name: 'YDC_API_KEY',
                optional: true,
                configured: false,
                source: '',
                fingerprint: '',
              },
            ],
          },
          {
            tool_id: 'searchapi_search',
            label: 'SearchApi Search',
            available: true,
            enabled: false,
            configured_fields: [],
            credentials: [
              {
                label: 'SearchApi API key',
                name: 'SEARCHAPI_API_KEY',
                configured: false,
                source: '',
                fingerprint: '',
              },
            ],
          },
        ],
      },
    } satisfies SettingsSnapshot;
    const state = { conversations: [], selectedConversationId: null };
    const known: Record<string, unknown> = {
      getSnapshot: () => state,
      subscribe: () => () => {},
      settingsSnapshot: async () => everyRow,
      // Data › Sandboxes reads its own list.
      rowBotSandboxes: async () => ({
        items: [],
        sign_ins: [],
        available: true,
      }),
      // System › Privacy reads install stats (N6) on its own.
      installCount: async () => ({
        available: true,
        turned_off_here: false,
        enabled: true,
        service: 'row-bot-count.row-bot.workers.dev',
        version: '5.3.0',
        os: 'windows',
        last_sent_on: null,
        can_delete: false,
      }),
      // ...and whether connections are checked hourly (moved from Monitor).
      systemHealth: async () => ({
        schema_version: 1,
        hourly_network_checks: true,
        checks: [],
      }),
    };
    // Any other read stays pending: only the page's own rows matter here.
    const pending = (values: Record<string, unknown>) =>
      new Proxy(values, {
        get: (target, key: string) =>
          key in target ? target[key] : () => new Promise(() => {}),
      });
    const controller = pending(known) as unknown as ClientController;
    const platform = pending({}) as unknown as ClientPlatform;
    const { container } = render(
      <RuntimeContext.Provider value={{ controller, platform }}>
        <ThemeProvider>
          <OverlayProvider>
            <MemoryRouter initialEntries={[`/settings/${leaf}`]}>
              <Routes>
                <Route path="settings/:setting/*" element={<SettingRoute />} />
              </Routes>
            </MemoryRouter>
          </OverlayProvider>
        </ThemeProvider>
      </RuntimeContext.Provider>,
    );
    const wanted = settingsRows
      .filter((row) => row.leaf === leaf && !row.href)
      .map((row) => row.anchor);
    expect(wanted.length).toBeGreaterThan(0);
    await waitFor(() => {
      const rendered = new Set(
        [
          ...container.querySelectorAll<HTMLElement>('[data-setting-anchor]'),
        ].map((element) => element.dataset.settingAnchor),
      );
      expect(wanted.filter((anchor) => !rendered.has(anchor))).toEqual([]);
    });
  },
);

it('offers a speech model choice for Talk and Dictation only once there is one', () => {
  mutation.page = 'voice';
  const voice = (sensevoice: boolean) => (
    <MemoryRouter>
      <OverlayProvider>
        <VoiceSnapshotPanel
          snapshot={{
            ...snapshot.voice,
            runtime: {
              ...snapshot.voice.runtime,
              talk_model: 'local-whisper',
              dictation_model: 'local-whisper',
            },
            local: {
              ...snapshot.voice.local,
              sensevoice_path_configured: sensevoice,
            },
          }}
          conversationId="conversation-a"
          mutation={mutation}
        />
      </OverlayProvider>
    </MemoryRouter>
  );
  const view = render(voice(false));
  fireEvent.click(screen.getByText('Advanced'));
  // Saved ids such as "local-whisper" are never typed in by hand; only Live voice's OpenAI model is.
  expect(screen.queryAllByRole('textbox', { name: /model/i })).toHaveLength(1);
  expect(screen.getByLabelText('Realtime model')).toHaveValue(
    'gpt-realtime-2-mini',
  );
  expect(screen.queryByLabelText('Talk listens with')).toBeNull();
  expect(screen.queryByDisplayValue('local-whisper')).toBeNull();
  view.rerender(voice(true));
  const talk = screen.getByLabelText('Talk listens with');
  expect(
    within(talk)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['Whisper', 'SenseVoice']);
  expect(talk).toHaveValue('local-whisper');
  expect(screen.getByLabelText('Dictation listens with')).toBeVisible();
  // Read aloud always speaks with Kokoro: nothing to choose.
  expect(screen.queryByLabelText(/Read-aloud model/)).toBeNull();
});

function showLanguage(voice: Partial<SettingsSnapshot['voice']> = {}) {
  mutation.page = 'voice';
  return render(
    <MemoryRouter>
      <OverlayProvider>
        <VoiceSnapshotPanel
          snapshot={{ ...snapshot.voice, ...voice }}
          conversationId={null}
          mutation={mutation}
        />
      </OverlayProvider>
    </MemoryRouter>,
  );
}

it('Language detects what you speak by default, and a chosen one saves at once (V8)', async () => {
  showLanguage();
  const language = screen.getByRole('combobox', { name: 'Language' });
  expect(language).toHaveValue('auto');
  expect(
    within(language).getByRole('option', { name: 'Detect automatically' }),
  ).toBeVisible();
  // The voices for other languages wait behind one line.
  expect(screen.getByLabelText('Spanish voice')).not.toBeVisible();
  fireEvent.click(screen.getByText('Voices for other languages'));
  expect(
    screen.getByText(
      'Kokoro speaks English, Spanish, French, Hindi, Italian and Portuguese. Answers in other languages stay on screen.',
    ),
  ).toBeVisible();
  fireEvent.change(language, { target: { value: 'fr' } });
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        field: 'runtime.speech_language',
        value: 'fr',
      }),
      expect.any(AbortSignal),
    ),
  );
});

it('an English-only Talk model says so for another language and switches to Whisper only when asked (V8)', async () => {
  showLanguage({
    runtime: {
      ...snapshot.voice.runtime,
      talk_model: 'local-moonshine-base-en',
      speech_language: 'fr',
    },
    language: {
      ...snapshot.voice.language,
      notices: [
        {
          use: 'talk',
          engine: 'Moonshine Base',
          understands: ['English'],
          language: 'fr',
          language_label: 'French',
          heard: false,
          alternatives: ['Whisper'],
          switch_field: 'runtime.talk_model',
          switch_value: 'local-whisper',
        },
      ],
    },
  });
  expect(
    screen.getByText(
      'Moonshine Base understands English only; for French, use Whisper.',
    ),
  ).toBeVisible();
  expect(mutation.review).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Use Whisper for Talk' }));
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        field: 'runtime.talk_model',
        value: 'local-whisper',
      }),
      expect.any(AbortSignal),
    ),
  );
  expect(await notice('Talk now listens with Whisper')).toBeVisible();
});

it('each other language Kokoro speaks has its voice, and one it can’t speak says so (V8)', async () => {
  const view = showLanguage();
  fireEvent.click(screen.getByText('Voices for other languages'));
  const spanish = screen.getByLabelText('Spanish voice');
  expect(spanish).toHaveValue('ef_dora');
  // French has one voice: it is named, not offered as a choice.
  expect(screen.getByText('Siwis (female)')).toBeVisible();
  expect(screen.queryByLabelText('French voice')).toBeNull();
  fireEvent.change(spanish, { target: { value: 'em_alex' } });
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        field: 'tts.language_voices.es',
        value: 'em_alex',
      }),
      expect.any(AbortSignal),
    ),
  );
  view.unmount();
  showLanguage({
    runtime: { ...snapshot.voice.runtime, speech_language: 'de' },
  });
  expect(
    screen.getByText(
      'Kokoro can’t speak German yet, so answers in German stay on screen.',
    ),
  ).toBeVisible();
  expect(screen.queryByLabelText('Spanish voice')).toBeNull();
});

const GB = 2 ** 30;

function showVoice(
  talkProvider: string,
  host: SettingsSnapshot['system']['hosted_by'] = null,
  cloud: Cloud[] = [deepgram, geminiListen],
) {
  mutation.page = 'voice';
  return render(
    <MemoryRouter>
      <OverlayProvider>
        <VoiceSnapshotPanel
          snapshot={{
            ...snapshot.voice,
            runtime: { ...snapshot.voice.runtime, talk_provider: talkProvider },
            cloud_speech: cloud,
            talk_providers: [
              { value: 'local', label: 'Local' },
              ...cloud.map((option) => ({
                value: option.id,
                label: option.label,
              })),
            ],
          }}
          conversationId={null}
          mutation={mutation}
          host={host}
        />
      </OverlayProvider>
    </MemoryRouter>,
  );
}

it('on a server under 3.5 GB local speech-to-text says it needs 4 GB and asks before it is chosen (U8)', async () => {
  setMemoryLimit(2 * GB);
  showVoice('gemini_transcribe');
  // Dictation listens with Whisper here: its quiet pill. Listen with is in the cloud: none.
  expect(screen.getAllByText('Needs a 4 GB server')).toHaveLength(1);

  const listen = screen.getByLabelText('Listen with');
  fireEvent.change(listen, { target: { value: 'local' } });
  const sheet = screen.getByRole('dialog', {
    name: 'Use local speech-to-text?',
  });
  expect(sheet).toHaveTextContent(
    'This server has 2 GB. Local speech-to-text may make Row-Bot restart.',
  );
  // The cloud way is the service already chosen, with its saved key.
  expect(sheet).toHaveTextContent(
    'Cloud speech-to-text listens with Gemini Transcribe Live, with your saved key.',
  );
  expect(listen).toHaveValue('gemini_transcribe');
  fireEvent.click(
    within(sheet).getByRole('button', { name: 'Use cloud speech-to-text' }),
  );
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(listen).toHaveValue('gemini_transcribe');
  expect(mutation.review).not.toHaveBeenCalled();

  fireEvent.change(listen, { target: { value: 'local' } });
  fireEvent.click(
    within(
      screen.getByRole('dialog', { name: 'Use local speech-to-text?' }),
    ).getByRole('button', { name: 'Use local anyway' }),
  );
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        field: 'runtime.talk_provider',
        value: 'local',
      }),
      expect.anything(),
    ),
  );
  expect(listen).toHaveValue('local');
  expect(screen.getAllByText('Needs a 4 GB server')).toHaveLength(2);
});

it('with no cloud key saved, the small-server sheet picks a cloud service and asks for its key (U8)', async () => {
  setMemoryLimit(2 * GB);
  showVoice('local', null, [deepgram]);
  const listen = screen.getByLabelText('Listen with');
  fireEvent.change(listen, { target: { value: 'deepgram' } });
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        field: 'runtime.talk_provider',
        value: 'deepgram',
      }),
      expect.anything(),
    ),
  );
  // Without its key Talk still listens here, so the pill stays on Listen with.
  expect(screen.getAllByText('Needs a 4 GB server')).toHaveLength(2);
  vi.mocked(mutation.review).mockClear();
  fireEvent.change(listen, { target: { value: 'local' } });
  const sheet = screen.getByRole('dialog', {
    name: 'Use local speech-to-text?',
  });
  expect(sheet).toHaveTextContent(
    'Cloud speech-to-text listens with Deepgram Nova-3 and needs your Deepgram key, which you add next.',
  );
  fireEvent.click(
    within(sheet).getByRole('button', { name: 'Use cloud speech-to-text' }),
  );
  expect(listen).toHaveValue('deepgram');
  expect(screen.getByText(/Until you add it, Talk listens/)).toBeVisible();
  expect(mutation.review).not.toHaveBeenCalledWith(
    expect.objectContaining({ value: 'openai_realtime' }),
    expect.anything(),
  );
});

it.each([
  ['with 4 GB', 4 * GB],
  ['on the desktop, with no limit', null],
])(
  'local speech-to-text needs no pill or sheet %s (U8)',
  async (_where, limit) => {
    setMemoryLimit(limit);
    showVoice('gemini_transcribe');
    expect(screen.queryByText('Needs a 4 GB server')).toBeNull();
    fireEvent.change(screen.getByLabelText('Listen with'), {
      target: { value: 'local' },
    });
    expect(screen.queryByRole('dialog')).toBeNull();
    await waitFor(() =>
      expect(mutation.review).toHaveBeenCalledWith(
        expect.objectContaining({
          field: 'runtime.talk_provider',
          value: 'local',
        }),
        expect.anything(),
      ),
    );
  },
);

it('suggests Free memory when idle where the search model is chosen on a small server (U8)', () => {
  mutation.page = 'models';
  const show = (autoUnload: boolean, provider: 'local' | 'cloud' = 'local') =>
    render(
      <SearchModel
        snapshot={{
          ...snapshot.documents,
          embedding: {
            ...snapshot.documents.embedding,
            provider,
            auto_unload: autoUnload,
          },
        }}
        mutation={mutation}
      />,
    );
  setMemoryLimit(2 * GB);
  const off = show(false);
  const suggestion = screen.getByText('Suggested on a 2 GB server');
  expect(suggestion.closest('[data-setting-anchor]')).toHaveAttribute(
    'data-setting-anchor',
    'embedding.auto_unload',
  );
  off.unmount();
  // Already on, or search in the cloud: nothing to suggest.
  show(true).unmount();
  show(false, 'cloud').unmount();
  expect(screen.queryByText(/Suggested on a/)).toBeNull();
  setMemoryLimit(4 * GB);
  show(false);
  expect(screen.queryByText(/Suggested on a/)).toBeNull();
});

const railwayHost = {
  id: 'railway',
  name: 'Railway',
  home_url: 'https://railway.com/',
  support_url: 'https://station.railway.com/',
  status_url: 'https://status.railway.com/',
  manage_url:
    'https://railway.com/project/0f6e3c1a-5b2d-4c8e-9a71-2d4b6f8e1c30/service/7a1c9e42-3f5b-4d6a-8e20-b1c3d5e7f901?environmentId=c2e4a6b8-1d3f-4a5c-9e7b-0f2d4c6e8a10',
  unit: 'service',
  runs: 'the server and billing',
  applies_updates: false,
  updates_help: 'Turn on auto updates in Railway.',
  settings_url:
    'https://railway.com/project/0f6e3c1a-5b2d-4c8e-9a71-2d4b6f8e1c30/service/7a1c9e42-3f5b-4d6a-8e20-b1c3d5e7f901/settings?environmentId=c2e4a6b8-1d3f-4a5c-9e7b-0f2d4c6e8a10',
  usage_url: 'https://railway.com/workspace/usage',
  trial: null,
};

it.each([
  [
    'its service’s settings',
    railwayHost,
    'Raise the memory limit',
    'https://railway.com/project/0f6e3c1a-5b2d-4c8e-9a71-2d4b6f8e1c30/service/7a1c9e42-3f5b-4d6a-8e20-b1c3d5e7f901/settings?environmentId=c2e4a6b8-1d3f-4a5c-9e7b-0f2d4c6e8a10',
  ],
  [
    'its plans, on the trial',
    {
      ...railwayHost,
      trial: {
        note: 'Railway’s trial gives Row-Bot 1 GB.',
        upgrade_url: 'https://railway.com/workspace/plans',
      },
    },
    'Upgrade in Railway',
    'https://railway.com/workspace/plans',
  ],
])(
  'on Railway the local speech-to-text sheet links %s (A2, A4)',
  (_what, host, label, url) => {
    setMemoryLimit(2 * GB);
    showVoice('gemini_transcribe', host);
    fireEvent.change(screen.getByLabelText('Listen with'), {
      target: { value: 'local' },
    });
    const sheet = screen.getByRole('dialog', {
      name: 'Use local speech-to-text?',
    });
    const link = within(sheet).getByRole('link', { name: label });
    expect(link).toHaveAttribute('href', url);
    expect(link).toHaveAttribute('target', '_blank');
  },
);

it('without the host’s page, the sheet links nowhere (A2)', () => {
  setMemoryLimit(2 * GB);
  showVoice('gemini_transcribe', { ...railwayHost, settings_url: null });
  fireEvent.change(screen.getByLabelText('Listen with'), {
    target: { value: 'local' },
  });
  const sheet = screen.getByRole('dialog', {
    name: 'Use local speech-to-text?',
  });
  expect(within(sheet).queryByRole('link')).toBeNull();
});

it('shows the tool switches as saved when they change elsewhere, as after Start from defaults', () => {
  mutation.page = 'system';
  // While tool settings can't be read every tool is off.
  const off: SettingsSnapshot = structuredClone(snapshot);
  off.revision = 'unreadable';
  off.system.shell.enabled = false;
  off.system.browser.enabled = false;
  const panel = (current: SettingsSnapshot) => (
    <OverlayProvider>
      <SystemSnapshotPanel
        snapshot={current.system}
        mutation={{ ...mutation, revision: current.revision }}
      />
    </OverlayProvider>
  );
  const view = render(panel(off));
  // The open setup dialog hides the page behind it, so Run commands is found with hidden.
  const setup = openSetup();
  expect(
    screen.getByRole('switch', { name: 'Run commands', hidden: true }),
  ).not.toBeChecked();
  expect(
    within(setup).getByRole('switch', { name: 'Enable Browser tool' }),
  ).not.toBeChecked();

  // The reset's snapshot: the tools are back at their defaults, shell and browser on.
  view.rerender(panel({ ...snapshot, revision: 'after-reset' }));

  expect(
    screen.getByRole('switch', { name: 'Run commands', hidden: true }),
  ).toBeChecked();
  expect(
    within(setup).getByRole('switch', { name: 'Enable Browser tool' }),
  ).toBeChecked();
});

it('Devices on a phone puts Connect a phone or computer first under Advanced, hosted or not (C3, G20)', () => {
  const connect = <section aria-label="Connect a phone or computer" />;
  mutation.page = 'system';
  const show = () =>
    render(
      <MemoryRouter>
        <OverlayProvider>
          <Phase4RetainedSettings
            setting="access"
            snapshot={snapshot}
            mutation={mutation}
            selectedConversationId="conversation-a"
            accessConnect={connect}
          />
        </OverlayProvider>
      </MemoryRouter>,
    );
  setPlace({ kind: 'server' });
  show();
  const advanced = screen.getByText('Advanced').closest('details')!;
  expect(advanced).not.toHaveAttribute('open');
  const inside = within(advanced).getByRole('region', {
    name: 'Connect a phone or computer',
  });
  // First in Advanced, before Network.
  expect(
    inside.compareDocumentPosition(within(advanced).getByText('Network')) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(
    screen.getByText('Connect a device, network and the public link'),
  ).toBeInTheDocument();
  cleanup();

  // A hosted Row-Bot has no network to set: Advanced holds Connect alone.
  setPlace({ kind: 'hosted', host_name: 'PikaPods' });
  show();
  const hosted = screen.getByText('Advanced').closest('details')!;
  expect(
    within(hosted).getByRole('region', { name: 'Connect a phone or computer' }),
  ).toBeInTheDocument();
  expect(within(hosted).queryByText('Network')).toBeNull();
});

type Cloud = NonNullable<SettingsSnapshot['voice']['cloud_speech']>[number];
const deepgram: Cloud = {
  id: 'deepgram',
  part: 'listen',
  label: 'Deepgram Nova-3',
  company: 'Deepgram',
  price: 'about $0.005 a minute',
  price_checked: '23 Nov 2026',
  key_saved: false,
  key_field: 'deepgram.credential',
  key: { configured: false, source: 'none', fingerprint: '' },
  describe: '',
};
const geminiListen: Cloud = {
  ...deepgram,
  id: 'gemini_transcribe',
  label: 'Gemini Transcribe Live',
  company: 'Google',
  price: 'about $0.009 a minute',
  key_saved: true,
  key_field: null,
  key: null,
};
const elevenlabs: Cloud = {
  id: 'elevenlabs',
  part: 'speak',
  label: 'ElevenLabs Flash',
  company: 'ElevenLabs',
  price: 'about $0.04 a minute of speech',
  price_checked: '23 Nov 2026',
  key_saved: true,
  key_field: 'elevenlabs.credential',
  key: { configured: true, source: 'keyring', fingerprint: '****9f2a' },
  voices: [
    { value: 'OZ0L6eISlOejga3XjDFt', label: 'Talia' },
    { value: '6WwXjDDEMyNmFG95zycZ', label: 'Eldrin' },
  ],
  voice: 'OZ0L6eISlOejga3XjDFt',
  describe: 'design',
  description: 'A calm, warm voice with a slight smile.',
  designed: false,
};
const geminiSpeak: Cloud = {
  ...elevenlabs,
  id: 'gemini_tts',
  label: 'Gemini Flash TTS',
  company: 'Google',
  key_saved: false,
  key_field: null,
  key: null,
  voices: [{ value: 'Kore', label: 'Kore (firm)' }],
  voice: 'Kore',
  describe: 'style',
  description: '',
};

function showCloudVoice(talk: string, speak: string) {
  mutation.page = 'voice';
  render(
    <MemoryRouter>
      <OverlayProvider>
        <VoiceSnapshotPanel
          snapshot={{
            ...snapshot.voice,
            runtime: {
              ...snapshot.voice.runtime,
              talk_provider: talk,
              speech_output_provider: speak,
            },
            local: { ...snapshot.voice.local, whisper_installed: true },
            cloud_speech: [deepgram, geminiListen, elevenlabs, geminiSpeak],
            talk_providers: [
              { value: 'local', label: 'Local' },
              { value: 'deepgram', label: 'Deepgram Nova-3' },
              { value: 'gemini_transcribe', label: 'Gemini Transcribe Live' },
            ],
            speech_output_providers: [
              { value: 'local', label: 'Local' },
              { value: 'elevenlabs', label: 'ElevenLabs Flash' },
              { value: 'gemini_tts', label: 'Gemini Flash TTS' },
            ],
          }}
          conversationId="conversation-a"
          mutation={mutation}
        />
      </OverlayProvider>
    </MemoryRouter>,
  );
}

it('lists local listening and speaking first, then cloud ones with their price and key (V5)', () => {
  showCloudVoice('local', 'local');
  const listen = screen.getByLabelText('Listen with');
  expect(
    within(listen)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual([
    'Whisper · on this computer',
    'Deepgram Nova-3 · cloud · needs key',
    'Gemini Transcribe Live · cloud',
  ]);
  const speak = screen.getByLabelText('Speak with');
  expect(speak).toHaveValue('local');
  expect(within(speak).getAllByRole('option')[0]).toHaveTextContent(
    'Kokoro · on this computer',
  );
  // Locally, nothing leaves: no company is named, and Kokoro's voices are shown.
  expect(screen.queryByText(/goes to/)).toBeNull();
  expect(screen.getByLabelText('Voice')).toHaveValue('af_heart');
});

it('says whose servers hear the voice, what it costs and that it needs a key until one is added', () => {
  showCloudVoice('deepgram', 'local');
  expect(
    screen.getByText(
      'Your voice goes to Deepgram while you talk. About $0.005 a minute (Deepgram’s prices, 23 Nov 2026).',
    ),
  ).toBeVisible();
  expect(screen.getByText('Needs your Deepgram key')).toBeVisible();
  expect(
    screen.getByText('Until you add it, Talk listens on this computer.'),
  ).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Add Deepgram API key' }),
  ).toBeVisible();
});

it('a Google key lives in Models, and Speak with names who reads the text, voice notes included', () => {
  showCloudVoice('gemini_transcribe', 'gemini_tts');
  expect(screen.getByText('Talk listens with Google')).toBeVisible();
  expect(
    screen.getByText(
      'Text goes to Google to be spoken. About $0.04 a minute of speech (Google’s prices, 23 Nov 2026).',
    ),
  ).toBeVisible();
  // No key yet: Kokoro speaks, and the note says so; the key is added in Models.
  expect(
    screen.getByText(/voice-note replies speak with Kokoro/),
  ).toBeVisible();
  expect(
    screen.getByRole('link', { name: 'Add it in Models' }),
  ).toHaveAttribute('href', '/settings/models#providers-api');
  expect(screen.getByLabelText('Voice')).toHaveValue('Kore');
  expect(screen.getByLabelText('Describe the voice')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Make this voice' })).toBeNull();
});

it('picks a cloud voice and makes one from a description only, after a review (VD11)', async () => {
  showCloudVoice('local', 'elevenlabs');
  expect(
    screen.getByText(
      /voice-note replies in chat apps are spoken by ElevenLabs: their text goes to ElevenLabs/,
    ),
  ).toBeVisible();
  const voice = screen.getByLabelText('Voice');
  expect(
    within(voice)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['Talia', 'Eldrin']);
  expect(
    screen.getByText(/no recordings, no copies of real people/),
  ).toBeVisible();
  // Nothing here takes a recording of a voice.
  expect(document.querySelector('input[type="file"]')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Make this voice' }));
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        page: 'voice',
        field: 'elevenlabs.design_voice',
        value: true,
      }),
      expect.any(AbortSignal),
    ),
  );
});

it('a cloud voice says which chosen language it can’t speak, not Kokoro (V5, V8)', () => {
  showLanguage({
    runtime: {
      ...snapshot.voice.runtime,
      speech_language: 'ar',
      speech_output_provider: 'elevenlabs',
    },
    cloud_speech: [
      {
        id: 'elevenlabs',
        part: 'speak',
        label: 'ElevenLabs Flash',
        company: 'ElevenLabs',
        price: 'about $0.04 a minute of speech',
        price_checked: '23 Nov 2026',
        key_saved: true,
      },
    ],
    language: { ...snapshot.voice.language, spoken: ['de', 'en', 'es'] },
  });
  expect(
    screen.getByText(
      'ElevenLabs Flash can’t speak Arabic yet, so answers in Arabic stay on screen.',
    ),
  ).toBeVisible();
  expect(screen.queryByText(/Kokoro can’t speak/)).toBeNull();
});

function showVoiceOn(wakeReason: string) {
  mutation.page = 'voice';
  const controller = {
    dictationCapability: vi.fn(async () => ({ wake_reason: wakeReason })),
  } as unknown as ClientController;
  return render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <MemoryRouter>
        <OverlayProvider>
          <VoiceSnapshotPanel
            snapshot={snapshot.voice}
            conversationId={null}
            mutation={mutation}
          />
        </OverlayProvider>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
}

function phoneWidth(phone: boolean) {
  vi.mocked(window.matchMedia).mockImplementation(
    (query: string) =>
      ({
        matches: phone && query === '(max-width: 767px)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
}

it('the wake word shows in the app on this computer, off until turned on, with its privacy note', async () => {
  showVoiceOn('available');
  const toggle = await screen.findByLabelText('Hey Row-Bot');
  expect(toggle).not.toBeChecked();
  expect(
    screen.getByText(
      'Listens on this computer for “Hey Row-Bot” while a Row-Bot window is open; nothing is recorded or sent anywhere.',
    ),
  ).toBeVisible();
  fireEvent.click(toggle);
  await waitFor(() =>
    expect(mutation.review).toHaveBeenCalledWith(
      expect.objectContaining({
        page: 'voice',
        field: 'runtime.wake_word',
        value: true,
      }),
      expect.any(AbortSignal),
    ),
  );
});

it('the wake word is absent where it cannot listen: another device, a hosted server, or a phone', async () => {
  const other = showVoiceOn('not_this_computer');
  await waitFor(() =>
    expect(screen.getByLabelText('Live captions')).toBeVisible(),
  );
  await Promise.resolve();
  expect(screen.queryByLabelText('Hey Row-Bot')).toBeNull();
  other.unmount();

  for (const place of [
    { kind: 'hosted', host_name: 'PikaPods' },
    { kind: 'server' },
  ] as const) {
    setPlace(place);
    const away = showVoiceOn('available');
    await waitFor(() =>
      expect(screen.getByLabelText('Live captions')).toBeVisible(),
    );
    await Promise.resolve();
    expect(screen.queryByLabelText('Hey Row-Bot')).toBeNull();
    expect(screen.queryByText(/this computer/)).toBeNull();
    away.unmount();
  }
  setPlace(null);

  phoneWidth(true);
  try {
    showVoiceOn('available');
    await waitFor(() =>
      expect(screen.getByLabelText('Live captions')).toBeVisible(),
    );
    await Promise.resolve();
    expect(screen.queryByLabelText('Hey Row-Bot')).toBeNull();
  } finally {
    phoneWidth(false);
  }
});

it('says a research tool needs a key, and opens its key field on Add key', () => {
  mutation.page = 'tools';
  const [search] = snapshot.tools.items;
  render(
    <ToolConfigurationSnapshot
      snapshot={{
        ...snapshot.tools,
        items: [
          {
            ...search,
            enabled: false,
            credentials: search.credentials.map((credential) => ({
              ...credential,
              configured: false,
            })),
          },
        ],
      }}
      mutation={mutation}
    />,
  );

  expect(screen.getByText('Needs a key')).toBeVisible();
  expect(screen.queryByText('Key and setup')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Add key' }));
  expect(screen.getByText('Key and setup').closest('details')).toHaveAttribute(
    'open',
  );
  expect(screen.queryByRole('button', { name: 'Add key' })).toBeNull();
});

it('Listen with names the speech model Talk uses, not always Whisper', () => {
  showLanguage({
    runtime: {
      ...snapshot.voice.runtime,
      talk_model: 'local-funasr-sensevoice',
    },
    local: { ...snapshot.voice.local, sensevoice_path_configured: true },
  });
  const chosen = screen.getByLabelText<HTMLSelectElement>('Listen with');
  expect(chosen.selectedOptions[0]).toHaveTextContent(
    'SenseVoice · on this computer',
  );
  expect(screen.getByLabelText('Talk listens with')).toHaveDisplayValue(
    'SenseVoice',
  );
});
