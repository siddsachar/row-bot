import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { WorkspaceActionsContext } from '../shell/workspace-actions';
import SettingRoute from './SettingRoute';
import { createCapabilitySettingsSession } from './CapabilitySettings';
import { rememberOutsideSettings } from './return-path';

function Where() {
  const location = useLocation();
  return (
    <output aria-label="Location">
      {location.pathname}
      {location.search}
    </output>
  );
}

it.each(['/settings/profiles', '/settings/agent-profiles'])(
  'opens the sidebar Agents dialog from the old %s link (B260)',
  async (path) => {
    const state = { conversations: [], selectedConversationId: null };
    const controller = {
      getSnapshot: () => state,
      subscribe: () => () => {},
      settingsSnapshot: () => new Promise(() => {}),
    } as unknown as ClientController;
    const openAgentProfiles = vi.fn();
    render(
      <RuntimeContext.Provider
        value={{ controller, platform: {} as ClientPlatform }}
      >
        <WorkspaceActionsContext.Provider
          value={{ resetLayout: vi.fn(), openAgentProfiles }}
        >
          <MemoryRouter initialEntries={[path]}>
            <Routes>
              <Route path="/" element={<Where />} />
              <Route path="settings/:setting/*" element={<SettingRoute />} />
            </Routes>
          </MemoryRouter>
        </WorkspaceActionsContext.Provider>
      </RuntimeContext.Provider>,
    );
    expect(await screen.findByLabelText('Location')).toHaveTextContent('/');
    expect(openAgentProfiles).toHaveBeenCalledOnce();
  },
);

const revision = 'a'.repeat(64);

/** A controller with the local Apps catalog empty; every read is a fake. */
function appsController(extra: Record<string, unknown> = {}) {
  const state = { conversations: [], selectedConversationId: null };
  return {
    getSnapshot: () => state,
    subscribe: () => () => {},
    settingsSnapshot: () => new Promise(() => {}),
    integrationItems: vi.fn(async () => ({
      schema_version: 1,
      revision,
      items: [],
      total: 0,
      next_cursor: null,
      sources: [],
    })),
    integrationApps: vi.fn(async () => ({ schema_version: 1, items: [] })),
    integrationIcons: vi.fn(async () => ({ schema_version: 1, items: [] })),
    savedEntities: () => new Promise(() => {}),
    ...extra,
  } as unknown as ClientController;
}

function renderAt(
  path: string,
  controller: ClientController,
  runtime: Record<string, unknown> = {},
) {
  render(
    <RuntimeContext.Provider
      value={
        { controller, platform: {} as ClientPlatform, ...runtime } as never
      }
    >
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route
            path="settings/:setting/*"
            element={
              <>
                <SettingRoute />
                <Where />
              </>
            }
          />
        </Routes>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
}

const owner = <T,>(value: T) => ({ get: () => value });

it('Close settings goes back to where the person was, not always Home', async () => {
  rememberOutsideSettings('/conversations/conversation-a');
  try {
    renderAt('/settings/apps', appsController());
    expect(
      await screen.findByRole('link', { name: 'Close settings' }),
    ).toHaveAttribute('href', '/conversations/conversation-a');
  } finally {
    rememberOutsideSettings('/');
  }
});

it.each(['/settings/mcp', '/settings/plugins'])(
  'the old %s link lands on the Apps library',
  async (path) => {
    renderAt(path, appsController());
    expect(
      await screen.findByRole('searchbox', { name: 'Search apps' }),
    ).toBeVisible();
    expect(screen.getByLabelText('Location')).toHaveTextContent(
      /^\/settings\/apps$/,
    );
    expect(screen.getByRole('heading', { name: 'All apps' })).toBeVisible();
    expect(await screen.findByText('No apps here yet')).toBeVisible();
  },
);

it('keeps unsaved Say to run words over a lost line and a new sign-in, for the person who typed them only', async () => {
  const signedIn = (session: string, instance = 'one') => {
    const handshake = {
      instance_id: instance,
      server_epoch: 'epoch',
      client_session_id: session,
      authentication_kind: 'local_owner',
      place: { kind: 'this_computer' },
    };
    return { handshake, lastHandshake: handshake as object | null };
  };
  let connection: { handshake: object | null; lastHandshake: object | null } =
    signedIn('first');
  let state = { conversations: [], selectedConversationId: null };
  const listeners = new Set<() => void>();
  const connect = (next: typeof connection) =>
    act(async () => {
      connection = next;
      state = { ...state, ...connection };
      listeners.forEach((listener) => listener());
    });
  state = { ...state, ...connection };
  const entry = {
    id: 'skill:trip',
    kind: 'skill',
    name: 'Trip planner',
    description: 'Plans a trip.',
    app: null,
    icon: 'letter:T',
    source: 'user',
    method: '',
    installed: true,
    enabled: true,
    lifecycle: 'installed',
    readiness: 'ready',
    blockers: [],
    next_action: { kind: 'none', label: '' },
    attributions: [],
    children: [],
  };
  const about = { files: [], profiles: [], actions: [], requirements: [] };
  renderAt(
    '/settings/skills/item?id=skill%3Atrip',
    appsController({
      getSnapshot: () => state,
      subscribe: (listener: () => void) => {
        listeners.add(listener);
        return () => listeners.delete(listener);
      },
      integrationDetail: vi.fn(async () => ({ entry, about, plan: null })),
      skill: vi.fn(async () => ({
        schema_version: 1,
        library_revision: revision,
        skill: { id: 'trip', tool_guide: false, say_to_run: ['plan a trip'] },
      })),
    }),
  );
  const field = () =>
    screen.findByLabelText('Say to run', { selector: 'input' });
  fireEvent.change(await field(), { target: { value: 'pack my bag' } });

  await connect({ ...connection, handshake: null });
  expect(await field()).toHaveValue('pack my bag');

  // Row-Bot refuses the page, then the same person signs in again.
  await connect({ handshake: null, lastHandshake: null });
  await connect(signedIn('second'));
  expect(await field()).toHaveValue('pack my bag');
  expect(screen.getByRole('button', { name: 'Save Say to run' })).toBeEnabled();

  await connect({ handshake: null, lastHandshake: null });
  await connect(signedIn('third', 'another'));
  await waitFor(async () => expect(await field()).toHaveValue('plan a trip'));
});

it('Apps › Advanced shows the catalogs, their schedule and chat access', async () => {
  const controller = appsController({
    integrationSources: vi.fn(async () => ({
      schema_version: 1,
      items: [
        {
          id: 'registry',
          kinds: ['mcp'],
          label: 'Synthetic Registry',
          access: 'snapshot',
          eligibility: 'eligible',
          network: 'explicit',
          enabled: true,
          message: '',
          catalog: null,
        },
        {
          id: 'coming',
          kinds: ['mcp'],
          label: 'Coming Catalog',
          access: 'snapshot',
          eligibility: 'contract_unresolved',
          network: 'explicit',
          enabled: false,
          message: '',
          catalog: null,
        },
        {
          id: 'examples',
          kinds: ['plugin'],
          label: 'Examples',
          access: 'snapshot',
          eligibility: 'explicit_only',
          network: 'none',
          enabled: true,
          message: '',
          catalog: null,
        },
      ],
    })),
    catalogSchedule: vi.fn(async () => ({ enabled: false, interval_days: 7 })),
    appViewSettings: vi.fn(async () => ({ enabled: true, apps: {} })),
    mcpPolicy: vi.fn(async () => ({
      schema_version: 1,
      revision,
      server_id: null,
      availability: 'available',
      global_enabled: true,
      server_enabled: null,
      resources_enabled: null,
      prompts_enabled: null,
      items: [],
      total: 0,
      next_cursor: null,
    })),
    mcpChat: vi.fn(async () => ({
      schema_version: 1,
      resource_revision: revision,
      availability: 'available',
      saved_enabled: true,
      effective_enabled: true,
      registered: true,
    })),
  });
  renderAt('/settings/apps?view=advanced', controller);
  const catalogs = await screen.findByRole('region', { name: 'Catalogs' });
  expect(await within(catalogs).findByText('Synthetic Registry')).toBeVisible();
  expect(
    within(catalogs).getByText('Apps · Searched when you ask'),
  ).toBeVisible();
  // Only catalogs that are searched for you: none not usable yet, no developer examples.
  expect(within(catalogs).queryByText('Coming Catalog')).toBeNull();
  expect(within(catalogs).queryByText('Examples')).toBeNull();
  expect(
    await within(catalogs).findByRole('switch', {
      name: 'Update catalogs automatically',
    }),
  ).not.toBeChecked();
  const chats = screen.getByRole('region', { name: 'Apps in chats' });
  // The switches people change come first.
  expect(
    chats.compareDocumentPosition(catalogs) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  // One switch for apps: no second one for chats.
  expect(
    await within(chats).findByRole('switch', { name: 'Use apps' }),
  ).toBeChecked();
  expect(within(chats).queryByRole('switch', { name: /in chats/ })).toBeNull();
  expect(
    await within(chats).findByRole('switch', {
      name: 'Show app views in chat',
    }),
  ).toBeChecked();
  // Opening the page only reads; nothing is updated or saved.
  expect(controller.integrationItems).not.toHaveBeenCalled();
});

it('Apps › Advanced › Add a custom connection opens the add dialog of the MCP editor', async () => {
  const controller = appsController({
    integrationSources: vi.fn(async () => ({ schema_version: 1, items: [] })),
    catalogSchedule: vi.fn(async () => ({ enabled: false, interval_days: 7 })),
    appViewSettings: vi.fn(async () => ({ enabled: true, apps: {} })),
    mcpConfiguration: vi.fn(async () => ({
      schema_version: 1,
      revision,
      availability: 'available',
      enabled: true,
      items: [],
      total: 0,
      next_cursor: null,
    })),
  });
  renderAt('/settings/apps?view=advanced', controller, {
    capabilitySettingsOwner: owner(createCapabilitySettingsSession()),
  });
  fireEvent.click(
    await screen.findByRole('link', { name: 'Add a custom connection' }),
  );
  expect(
    await screen.findByRole('dialog', { name: 'Add a server' }),
  ).toBeVisible();
  expect(screen.getByLabelText('Location')).toHaveTextContent(
    '/settings/apps/custom?edit=1',
  );
});

it.each([
  ['/settings/accounts#google', '/settings/apps/google'],
  ['/settings/accounts#github', '/settings/apps/github'],
  ['/settings/channels#telegram', '/settings/apps/telegram'],
  ['/settings/gmail', '/settings/apps/google'],
  ['/settings/channels', '/settings/apps?category=communication'],
])(
  'the old %s link opens that app, where its account or channel is a way to connect',
  async (path, target) => {
    renderAt(path, appsController());
    await waitFor(() =>
      expect(screen.getByLabelText('Location')).toHaveTextContent(target),
    );
  },
);

// Every other link Row-Bot 5.0.0 made to its Accounts, Channels, MCP and
// Plugins pages (palette, onboarding, Monitor and Home fixes).
it.each([
  ['/settings/accounts', '/settings/apps'],
  ['/settings/accounts#x', '/settings/apps/x'],
  ['/settings/google', '/settings/apps/google'],
  ['/settings/calendar', '/settings/apps/google'],
  ['/settings/channels#slack', '/settings/apps/slack'],
  ['/settings/channels#discord', '/settings/apps/discord'],
  ['/settings/channels#whatsapp', '/settings/apps/whatsapp'],
  ['/settings/channels#sms', '/settings/apps/sms'],
  ['/settings/mcp#mcp-servers', '/settings/apps'],
  ['/settings/mcp#mcp-runtimes', '/settings/apps?view=advanced'],
  ['/settings/plugins#installed-plugins', '/settings/apps'],
  ['/settings/plugins#plugin-marketplace', '/settings/apps'],
])('the 5.0.0 link %s lands on %s', async (path, target) => {
  renderAt(
    path,
    appsController({
      integrationSources: vi.fn(async () => ({ schema_version: 1, items: [] })),
      catalogSchedule: vi.fn(async () => ({
        enabled: false,
        interval_days: 7,
      })),
      appViewSettings: vi.fn(async () => ({ enabled: true, apps: {} })),
    }),
  );
  await waitFor(() =>
    expect(screen.getByLabelText('Location').textContent).toBe(target),
  );
});

it('says the settings could not be read after a restart, not loading bars for ever', async () => {
  let state = {
    conversations: [],
    selectedConversationId: null,
    handshake: { client_session_id: 'before', server_epoch: 'one' },
  };
  const listeners = new Set<() => void>();
  // Row-Bot's new version answers with something this page doesn't know.
  const settingsSnapshot = vi
    .fn()
    .mockRejectedValue(new Error('protocol_incompatible'));
  const controller = {
    getSnapshot: () => state,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    settingsSnapshot,
  } as unknown as ClientController;
  renderAt('/settings/voice', controller);
  await waitFor(() => expect(settingsSnapshot).toHaveBeenCalledOnce());
  await act(async () => {
    state = {
      ...state,
      handshake: { client_session_id: 'after', server_epoch: 'two' },
    };
    listeners.forEach((listener) => listener());
  });
  expect(await screen.findByText('Saved Settings unavailable')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(settingsSnapshot).toHaveBeenCalledTimes(3));
});

function WhereWithRow() {
  const location = useLocation();
  return (
    <output aria-label="Row">
      {location.pathname}
      {location.hash}
    </output>
  );
}

it.each([
  ['/settings/documents#embedding', '/settings/models#search-model'],
  [
    '/settings/documents#search-model-files',
    '/settings/models#search-model-files',
  ],
  [
    '/settings/documents#embedding.auto_unload',
    '/settings/models#search-model',
  ],
  ['/settings/documents', '/settings/knowledge#documents'],
  [
    '/settings/documents#processing_model',
    '/settings/knowledge#processing_model',
  ],
  ['/settings/memory', '/settings/knowledge'],
])(
  'an old link to Documents or Memory opens where it is now (A1, D1): %s',
  async (path, row) => {
    const controller = appsController();
    render(
      <RuntimeContext.Provider
        value={{ controller, platform: {} as ClientPlatform } as never}
      >
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route
              path="settings/:setting/*"
              element={
                <>
                  <SettingRoute />
                  <WhereWithRow />
                </>
              }
            />
          </Routes>
        </MemoryRouter>
      </RuntimeContext.Provider>,
    );
    expect(await screen.findByLabelText('Row')).toHaveTextContent(row);
  },
);

it.each([
  ['/settings/documents#document-upload', 'documents'],
  ['/settings/documents#your-documents', 'documents'],
  ['/settings/knowledge#memory-graph', 'activity'],
])('the old %s link lands on Knowledge › %s (C1, D1)', async (path, view) => {
  const state = { conversations: [], selectedConversationId: null };
  const controller = {
    getSnapshot: () => state,
    subscribe: () => () => {},
    settingsSnapshot: () => new Promise(() => {}),
  } as unknown as ClientController;
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/" element={<Where />} />
          <Route path="settings/:setting/*" element={<SettingRoute />} />
        </Routes>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  expect(await screen.findByLabelText('Location')).toHaveTextContent(
    `/?tab=knowledge&view=${view}`,
  );
});
