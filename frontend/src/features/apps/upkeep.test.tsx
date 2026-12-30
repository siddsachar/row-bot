import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type {
  InstallPlan,
  IntegrationDetail,
  IntegrationEntry,
} from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { WorkspaceActionsContext } from '../shell/workspace-actions';
import AppsArea from './AppsArea';
import ChatConnect from './ChatConnect';
import { ItemCard } from './parts';
import { ResultRow } from './SearchResults';

// Apps WP4: a server that is no longer kept up says so, is added only after a
// warning, and Switch sets up what replaces it with its own consent.

function entry(fields: Partial<IntegrationEntry> = {}): IntegrationEntry {
  return {
    id: 'mcp:abc',
    kind: 'mcp',
    parent_id: null,
    name: 'Acme',
    description: 'Acme for people.',
    app: null,
    icon: 'letter:A',
    verified: true,
    label: 'official',
    source: 'local',
    method: 'local',
    publisher: 'Acme',
    version: '1.0.0',
    installed: true,
    enabled: true,
    account_label: '',
    compatibility: 'supported',
    evidence: 'listed',
    tested_with_row_bot: false,
    lifecycle: 'installed',
    readiness: 'ready',
    blockers: [],
    next_action: { kind: 'try', label: 'Try it' },
    attributions: [],
    children: [],
    ...fields,
  } as IntegrationEntry;
}

const old: IntegrationEntry['upkeep'] = {
  state: 'deprecated',
  note: 'Acme says to use its hosted server.',
  since: '2026-10-01',
  no_fixes: false,
};
const successor = {
  id: 'mcp:curated:acme-hosted',
  name: 'Acme',
  method: 'hosted' as const,
  installed: false,
  ready: false,
};

function detail(
  fields: Partial<IntegrationEntry>,
  about: Partial<IntegrationDetail['about']> = {},
) {
  return {
    entry: entry(fields),
    plan: null,
    about: {
      license: '',
      source_url: '',
      pin: '',
      identifier: 'mcp:abc',
      destination: '',
      runs_locally: true,
      saved_key: false,
      signs_in: false,
      signed_in: false,
      requirements: [],
      access: null,
      package: '',
      files: [],
      profiles: [],
      actions: ['turn_off', 'remove'],
      ...about,
    },
  } as unknown as IntegrationDetail;
}

function plan(intent: string, consent: Partial<InstallPlan['consent']>) {
  return {
    schema_version: 1,
    plan_id: null,
    item_id: 'x',
    installed_id: '',
    kind: 'mcp',
    name: 'Acme',
    intent,
    state: 'ready',
    pause: null,
    message: '',
    steps: [],
    consent: {
      destinations: ['https://mcp.acme.example'],
      runs_locally: false,
      downloads: [],
      access_preset: 'ask',
      turns_on_mcp: false,
      cleanup: false,
      ...consent,
    },
    consent_token: 'token',
    digest: 'd'.repeat(64),
    supported: true,
    unsupported_reason: '',
    next_action: { kind: 'connect', label: 'Connect' },
  } as unknown as InstallPlan;
}

function Area() {
  const location = useLocation();
  const [, , , ...rest] = location.pathname.split('/');
  return (
    <AppsArea kind="app" item={rest.join('/')} editor={() => <p>Editor</p>} />
  );
}

function open(value: IntegrationDetail, reviewed?: InstallPlan) {
  const page = {
    schema_version: 1,
    revision: 'a'.repeat(64),
    items: [],
    total: 0,
    next_cursor: null,
    sources: [],
  };
  const controller = {
    subscribe: () => () => undefined,
    getSnapshot: () => ({
      handshake: { sandbox: false, place: { kind: 'this_computer' } },
    }),
    integrationIcons: vi.fn(async () => ({ schema_version: 1, items: [] })),
    integrationApps: vi.fn(async () => ({ schema_version: 1, items: [] })),
    integrationDetail: vi.fn(async () => value),
    integrationItems: vi.fn(async () => page),
    reviewInstallPlan: vi.fn(async () => reviewed),
    startInstallPlan: vi.fn(async () => new Promise(() => undefined)),
  };
  render(
    <RuntimeContext.Provider
      value={{
        controller: controller as unknown as ClientController,
        platform: {} as ClientPlatform,
      }}
    >
      <WorkspaceActionsContext.Provider value={{} as never}>
        <MemoryRouter
          initialEntries={[
            `/settings/apps/item?id=${encodeURIComponent(value.entry.id)}`,
          ]}
        >
          <Routes>
            <Route path="/settings/apps/*" element={<Area />} />
          </Routes>
        </MemoryRouter>
      </WorkspaceActionsContext.Provider>
    </RuntimeContext.Provider>,
  );
  return controller;
}

it('labels archived, deprecated, moved and early access in results and on cards, and nothing else', () => {
  const states = ['archived', 'deprecated', 'moved', 'early_access'] as const;
  const controller = {
    subscribe: () => () => undefined,
    getSnapshot: () => ({ handshake: null }),
  } as unknown as ClientController;
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <MemoryRouter>
        <ul aria-label="Results">
          {states.map((state) => (
            <ResultRow
              key={state}
              entry={entry({ id: state, upkeep: { ...old!, state } })}
            />
          ))}
          <ResultRow entry={entry({ id: 'live', upkeep: null })} />
        </ul>
        <ul aria-label="Cards">
          {states.map((state) => (
            <ItemCard
              key={state}
              entry={entry({ id: state, upkeep: { ...old!, state } })}
            />
          ))}
        </ul>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  for (const list of ['Results', 'Cards']) {
    const within_ = within(screen.getByRole('list', { name: list }));
    for (const label of ['Archived', 'Deprecated', 'Moved', 'Early access'])
      expect(within_.getAllByText(label)).toHaveLength(1);
  }
});

it('adds a server that is no longer kept up only as Install anyway, with the reason in the sheet', async () => {
  const controller = open(
    detail(
      {
        installed: false,
        lifecycle: 'available',
        readiness: null,
        next_action: { kind: 'connect', label: 'Install anyway' },
        upkeep: old,
      },
      { successor, actions: [] },
    ),
    plan('connect', { warning: old!.note }),
  );
  expect(
    await screen.findByText('Deprecated since October 2026.'),
  ).toBeInTheDocument();
  expect(
    screen.getByRole('link', { name: 'Open the current one' }),
  ).toHaveAttribute(
    'href',
    '/settings/apps/item?id=mcp%3Acurated%3Aacme-hosted',
  );
  expect(screen.queryByRole('button', { name: 'Switch' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Install anyway' }));
  const sheet = within(
    await screen.findByRole('dialog', { name: 'Install Acme anyway?' }),
  );
  expect(sheet.getByText(old!.note!)).toBeInTheDocument();
  fireEvent.click(sheet.getByRole('button', { name: 'Install anyway' }));
  await waitFor(() => expect(controller.startInstallPlan).toHaveBeenCalled());
});

it('switches an old connection only after its own consent, which says when the old one goes', async () => {
  const controller = open(
    detail({ upkeep: { ...old!, no_fixes: true } }, { successor }),
    plan('switch', { replaces: 'Acme' }),
  );
  expect(
    await screen.findByText(/It gets no more security fixes\./),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Switch' }));
  const sheet = within(
    await screen.findByRole('dialog', { name: 'Switch Acme' }),
  );
  expect(controller.reviewInstallPlan).toHaveBeenCalledWith(
    expect.objectContaining({ item_id: 'mcp:abc', intent: 'switch' }),
  );
  expect(
    sheet.getByText('What you ask goes to mcp.acme.example.'),
  ).toBeInTheDocument();
  expect(
    sheet.getByText(
      'Your current Acme stays until the new one works. Then it is removed, with any saved key or sign-in.',
    ),
  ).toBeInTheDocument();
  expect(controller.startInstallPlan).not.toHaveBeenCalled();
  fireEvent.click(sheet.getByRole('button', { name: 'Switch' }));
  await waitFor(() =>
    expect(controller.startInstallPlan).toHaveBeenCalledWith(
      expect.objectContaining({ item_id: 'mcp:abc', intent: 'switch' }),
    ),
  );
});

it('opens the new one instead of switching when it is already set up', async () => {
  open(
    detail(
      { upkeep: old },
      {
        successor: {
          ...successor,
          id: 'mcp:new',
          installed: true,
          ready: true,
        },
      },
    ),
  );
  expect(
    await screen.findByRole('link', { name: 'Open the current one' }),
  ).toHaveAttribute('href', '/settings/apps/item?id=mcp%3Anew');
  expect(screen.queryByRole('button', { name: 'Switch' })).toBeNull();
});

it('keeps the old one while the one that replaces it is not finished', async () => {
  open(
    detail(
      { upkeep: old },
      { successor: { ...successor, id: 'mcp:new', installed: true } },
    ),
  );
  expect(await screen.findByText(/keep this one until it is/)).toBeVisible();
  expect(screen.queryByText(/you can remove this one/)).toBeNull();
  expect(
    screen.getByRole('link', { name: 'Finish the new one' }),
  ).toHaveAttribute('href', '/settings/apps/item?id=mcp%3Anew');
});

it('leads to Switch when setup of a replaced server never finished, and keeps finishing it in the menu', async () => {
  const controller = open(
    detail(
      {
        upkeep: old,
        readiness: 'needs_setup',
        next_action: { kind: 'continue_setup', label: 'Continue setup' },
      },
      { successor },
    ),
    plan('fix', {}),
  );
  const change = await screen.findByRole('button', { name: 'Switch' });
  expect(change).toHaveClass('primary');
  expect(screen.queryByRole('button', { name: 'Continue setup' })).toBeNull();
  // Nor does the page ask for the old one to be finished.
  expect(
    screen.getByText('Setup stopped before it finished.'),
  ).toBeInTheDocument();
  fireEvent.pointerDown(screen.getByRole('button', { name: 'More for Acme' }), {
    button: 0,
  });
  fireEvent.click(
    await screen.findByRole('menuitem', { name: 'Continue setup' }),
  );
  await waitFor(() => expect(controller.reviewInstallPlan).toHaveBeenCalled());
});

const unfinished = {
  upkeep: old,
  readiness: 'needs_setup',
  next_action: { kind: 'continue_setup', label: 'Continue setup' },
} as Partial<IntegrationEntry>;

function chat(value: IntegrationDetail, reviewed?: InstallPlan) {
  const controller = {
    integrationDetail: vi.fn().mockResolvedValue(value),
    reviewInstallPlan: vi.fn().mockResolvedValue(reviewed),
  };
  render(
    <RuntimeContext.Provider
      value={{
        controller: controller as unknown as ClientController,
        platform: {} as ClientPlatform,
      }}
    >
      <MemoryRouter>
        <ChatConnect
          apps={[
            {
              item_id: 'mcp:abc',
              name: 'Acme',
              icon: 'letter:A',
              publisher: 'Acme',
              no_app_from: '',
            },
          ]}
          onContinue={vi.fn()}
        />
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  return controller;
}

it('offers Switch on a chat card, never to finish what was replaced', async () => {
  const controller = chat(
    detail(unfinished, { successor }),
    plan('switch', { replaces: 'Acme' }),
  );
  fireEvent.click(await screen.findByRole('button', { name: 'Switch' }));
  expect(
    await screen.findByRole('dialog', { name: 'Switch Acme' }),
  ).toBeVisible();
  expect(controller.reviewInstallPlan).toHaveBeenCalledWith(
    expect.objectContaining({ item_id: 'mcp:abc', intent: 'switch' }),
  );
  expect(screen.getByText('Deprecated')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Continue setup' })).toBeNull();
});

it('leads a chat card to the new one when it is already added', async () => {
  chat(
    detail(unfinished, {
      successor: { ...successor, id: 'mcp:new', installed: true },
    }),
  );
  expect(
    await screen.findByRole('link', { name: 'Finish the new one' }),
  ).toHaveAttribute('href', '/settings/apps/item?id=mcp%3Anew');
  expect(screen.queryByRole('button', { name: 'Switch' })).toBeNull();
});

it('still offers to finish an ended server on a chat card when nothing replaces it', async () => {
  chat(detail(unfinished));
  expect(
    await screen.findByRole('button', { name: 'Continue setup' }),
  ).toBeVisible();
});

it.each([
  ['read_only', 'Look things up'],
  ['ask', 'Look things up and make changes'],
] as const)(
  'starts Switch from what the current one may do: %s',
  async (preset, label) => {
    const switching = plan('switch', {
      replaces: 'Acme',
      access_preset: preset,
    });
    const step = { title: '', message: '', state: 'pending' };
    switching.steps = [
      { ...step, id: 'sign_in', type: 'sign_in' },
      { ...step, id: 'access', type: 'access' },
    ] as unknown as InstallPlan['steps'];
    const controller = open(detail({ upkeep: old }, { successor }), switching);
    fireEvent.click(await screen.findByRole('button', { name: 'Switch' }));
    const sheet = within(
      await screen.findByRole('dialog', { name: 'Switch Acme' }),
    );
    expect(
      sheet.getByRole('radio', { name: new RegExp(`^${label}(?! and)`) }),
    ).toBeChecked();
    fireEvent.click(sheet.getByRole('button', { name: 'Switch' }));
    await waitFor(() =>
      expect(controller.startInstallPlan).toHaveBeenCalledWith(
        expect.objectContaining({ intent: 'switch', preset }),
      ),
    );
  },
);

it('starts an app made for making things with its credits ticked, as when it is added', async () => {
  const switching = plan('switch', {
    replaces: 'Acme',
    access_preset: 'read_only',
    makes: true,
    permissions: [
      { name: 'text_to_speech', label: 'Make speech', kind: 'spends' },
    ],
  } as Partial<InstallPlan['consent']>);
  const step = { title: '', message: '', state: 'pending' };
  switching.steps = [
    { ...step, id: 'sign_in', type: 'sign_in' },
    { ...step, id: 'access', type: 'access' },
  ] as unknown as InstallPlan['steps'];
  const controller = open(detail({ upkeep: old }, { successor }), switching);
  fireEvent.click(await screen.findByRole('button', { name: 'Switch' }));
  const sheet = within(
    await screen.findByRole('dialog', { name: 'Switch Acme' }),
  );
  expect(sheet.getByRole('checkbox', { name: /Make speech/ })).toBeChecked();
  fireEvent.click(sheet.getByRole('button', { name: 'Switch' }));
  await waitFor(() =>
    expect(controller.startInstallPlan).toHaveBeenCalledWith(
      expect.objectContaining({
        intent: 'switch',
        preset: 'read_only',
        spends: ['text_to_speech'],
      }),
    ),
  );
});
