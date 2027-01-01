import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type {
  IntegrationDetail,
  IntegrationEntry,
  InstallPlan,
  PlanInput,
  PlanStep,
} from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { setPlace } from '../../api/place';
import { WorkspaceActionsContext } from '../shell/workspace-actions';
import AccessSheet from './AccessSheet';
import AppsArea from './AppsArea';

const digest = 'd'.repeat(64);
const revision = 'a'.repeat(64);

function entry(fields: Partial<IntegrationEntry> = {}): IntegrationEntry {
  return {
    id: 'mcp:curated:notion',
    kind: 'mcp',
    parent_id: null,
    name: 'Notion',
    description: 'Pages and databases.',
    app: null,
    icon: 'letter:N',
    verified: false,
    source: 'recommended',
    method: 'hosted_sign_in',
    publisher: 'Notion',
    version: '',
    installed: false,
    enabled: false,
    account_label: '',
    compatibility: 'not_inspected',
    evidence: 'listed',
    tested_with_row_bot: false,
    lifecycle: 'available',
    readiness: null,
    blockers: [],
    next_action: { kind: 'connect', label: 'Connect' },
    attributions: [],
    children: [],
    ...fields,
  };
}

function step(
  type: string,
  state: PlanStep['state'],
  extra: Partial<PlanStep> = {},
): PlanStep {
  return {
    id: type,
    type: type as PlanStep['type'],
    state,
    title: `Step ${type}`,
    message: '',
    ...extra,
  };
}

function plan(fields: Partial<InstallPlan> = {}): InstallPlan {
  return {
    schema_version: 1,
    plan_id: null,
    item_id: 'mcp:curated:notion',
    kind: 'mcp',
    name: 'Notion',
    intent: 'connect',
    digest,
    state: 'ready',
    pause: null,
    current_step: 'consent',
    steps: [
      step('consent', 'pending'),
      step('sign_in', 'pending'),
      step('access', 'pending'),
      step('enable', 'pending'),
    ],
    consent: {
      destinations: ['https://mcp.notion.com/mcp'],
      runs_locally: false,
      downloads: [],
      access_preset: 'ask',
    },
    supported: true,
    unsupported_reason: '',
    message: '',
    next_action: { kind: 'connect', label: 'Connect' },
    consent_token: 'token',
    ...fields,
  };
}

function detail(fields: Partial<IntegrationDetail> = {}): IntegrationDetail {
  return {
    entry: entry(),
    plan: plan(),
    about: {
      license: '',
      source_url: '',
      pin: '',
      identifier: 'mcp:curated:notion',
      destination: 'https://mcp.notion.com/mcp',
      runs_locally: false,
      saved_key: false,
      signs_in: true,
      signed_in: false,
      requirements: [],
      access: null,
      package: '',
      files: [],
      profiles: [],
      actions: [],
    },
    ...fields,
  };
}

const access = {
  preset: 'ask' as const,
  tools_digest: 't'.repeat(64),
  tools: [
    {
      name: 'search_pages',
      title: 'Search pages',
      description: 'Find pages.',
      effect: 'read_only' as const,
      state: 'use' as const,
      always_asks: false,
    },
    {
      name: 'update_page',
      title: 'Update page',
      description: 'Change a page.',
      effect: 'mutation' as const,
      state: 'ask' as const,
      always_asks: false,
    },
    {
      name: 'delete_page',
      title: 'Delete page',
      description: 'Delete a page.',
      effect: 'mutation' as const,
      state: 'ask' as const,
      always_asks: true,
    },
  ],
};

function Where() {
  const location = useLocation();
  return (
    <output aria-label="Location">{location.pathname + location.search}</output>
  );
}

function show(
  path: string,
  controller: Record<string, unknown>,
  newChat = vi.fn(),
) {
  const platform = {
    openExternal: vi.fn(async () => ({ status: 'ok' })),
  } as unknown as ClientPlatform;
  const fake = {
    integrationIcons: vi.fn(async (ids: string[]) => ({
      schema_version: 1,
      items: ids.map((id) => ({
        id,
        data: 'data:image/svg+xml;base64,PHN2Zy8+',
        mono: id === 'si:github',
      })),
    })),
    integrationApps: vi.fn(async () => ({ schema_version: 1, items: [] })),
    skill: vi.fn(async () => {
      throw { code: 'not_found' };
    }),
    // The client's store: Row-Bot on this computer, not a sandbox.
    subscribe: () => () => undefined,
    getSnapshot: () => ({
      handshake: { sandbox: false, place: { kind: 'this_computer' } },
    }),
    ...controller,
  } as unknown as ClientController;
  render(
    <RuntimeContext.Provider value={{ controller: fake, platform }}>
      <WorkspaceActionsContext.Provider
        value={{ resetLayout: vi.fn(), newChat }}
      >
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route
              path="settings/:setting/*"
              element={
                <>
                  <Area />
                  <Where />
                </>
              }
            />
          </Routes>
        </MemoryRouter>
      </WorkspaceActionsContext.Provider>
    </RuntimeContext.Provider>,
  );
  return {
    controller: fake as unknown as Record<string, ReturnType<typeof vi.fn>>,
    platform,
    newChat,
  };
}

function Area() {
  const location = useLocation();
  const [, , leaf, ...rest] = location.pathname.split('/');
  return (
    <AppsArea
      kind={leaf === 'skills' ? 'skill' : 'app'}
      item={rest.join('/')}
      editor={(kind, id) => <p>Editor for {id}</p>}
    />
  );
}

const page = (items: IntegrationEntry[], sources: unknown[] = []) => ({
  schema_version: 1,
  revision,
  items,
  total: items.length,
  next_cursor: null,
  sources,
});

afterEach(() => {
  vi.useRealTimers();
  setPlace(null);
});

it('says when some of your apps could not be read, instead of leaving them out silently', async () => {
  const message = "Row-Bot couldn't read your packages, so they aren't listed.";
  show('/settings/apps', {
    integrationItems: vi.fn(async (query: { scope: string }) =>
      page(
        [],
        query.scope === 'installed'
          ? [{ source: 'plugins', status: 'error', message, fetched_at: null }]
          : [],
      ),
    ),
  });
  expect(await screen.findByText(message)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Retry' })).toBeVisible();
});

it('says where a local app runs: this computer here, the Row-Bot server elsewhere (U7)', async () => {
  const files = entry({
    id: 'mcp:curated:filesystem',
    name: 'Files on this computer',
    method: 'local',
    installed: true,
    lifecycle: 'installed',
    readiness: 'ready',
  });
  const value = detail({
    entry: files,
    plan: null,
    about: {
      ...detail().about,
      destination: '',
      runs_locally: true,
      signs_in: false,
    },
  });
  const controller = () => ({
    integrationItems: vi.fn(async () => page([files])),
    integrationDetail: vi.fn(async () => value),
  });
  const read = async (path: string, card: string, page: string) => {
    show('/settings/apps', controller());
    const yours = await screen.findByRole('region', { name: 'Your apps' });
    expect(within(yours).getByRole('link')).toHaveTextContent(card);
    cleanup();
    show(
      `/settings/apps/item?id=${encodeURIComponent(files.id)}`,
      controller(),
    );
    expect(await screen.findByRole('heading', { name: path })).toBeVisible();
    expect(screen.getByText(page)).toBeVisible();
    cleanup();
  };
  await read(
    'Files on this computer',
    'Runs on this computer',
    'Runs on this computer.',
  );
  setPlace({ kind: 'hosted', host_name: 'PikaPods' });
  await read(
    'Files on your Row-Bot server',
    'Runs on your Row-Bot server',
    'Runs on your Row-Bot server at PikaPods.',
  );
  setPlace({ kind: 'server' });
  await read(
    'Files on your Row-Bot server',
    'Runs on your Row-Bot server',
    'Runs on the computer Row-Bot runs on.',
  );
});

it('puts your apps first, attention first, and only refreshes catalogs when asked', async () => {
  const integrationItems = vi.fn(async ({ scope }: { scope: string }) =>
    scope === 'installed'
      ? page([
          entry({
            id: 'mcp:a',
            name: 'Calm',
            installed: true,
            lifecycle: 'installed',
            readiness: 'ready',
          }),
          entry({
            id: 'mcp:b',
            name: 'Broken',
            installed: true,
            lifecycle: 'installed',
            readiness: 'attention',
          }),
        ])
      : page(
          [entry()],
          [
            {
              source: 'official',
              status: 'pending',
              message: '',
              fetched_at: null,
            },
          ],
        ),
  );
  const searchIntegrationItems = vi.fn(async () =>
    page([entry({ id: 'mcp:online', name: 'Online' })]),
  );
  show('/settings/apps', { integrationItems, searchIntegrationItems });
  const yours = await screen.findByRole('region', { name: 'Your apps' });
  const cards = within(yours).getAllByRole('link');
  expect(cards[0]).toHaveAccessibleName(/^Broken.*Needs attention/);
  expect(cards[1]).toHaveAccessibleName(/^Calm.*Ready/);
  expect(screen.getByText(/Preparing the app catalog/)).toBeVisible();
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search apps' }), {
    target: { value: 'notes' },
  });
  await waitFor(() =>
    expect(integrationItems).toHaveBeenCalledWith(
      expect.objectContaining({ scope: 'catalog', query: 'notes' }),
      expect.anything(),
    ),
  );
  expect(searchIntegrationItems).not.toHaveBeenCalled();
  const refresh = await screen.findByRole('button', {
    name: 'Refresh catalogs',
  });
  expect(refresh).toHaveAccessibleDescription(/What you typed isn’t sent/);
  fireEvent.click(refresh);
  await waitFor(() =>
    expect(searchIntegrationItems).toHaveBeenCalledWith(
      expect.objectContaining({ query: 'notes', refresh: true, kind: 'app' }),
    ),
  );
  expect(await screen.findByRole('link', { name: /^Online/ })).toHaveAttribute(
    'href',
    expect.stringContaining('item?id=mcp%3Aonline&r='),
  );
});

it.each([
  ['/settings/apps', 'No apps'],
  ['/settings/skills', 'No skills'],
  ['/settings/apps?q=notes', 'No apps'],
])(
  'says the catalog could not be checked, never that there is nothing (%s)',
  async (path, empty) => {
    const integrationItems = vi.fn(async ({ scope }: { scope: string }) =>
      scope === 'installed'
        ? page([
            entry({
              id: 'mcp:a',
              name: 'My notes',
              installed: true,
              lifecycle: 'installed',
              readiness: 'ready',
            }),
          ])
        : page(
            [],
            [
              { source: 'builtin', status: 'cached', message: 'Built in.' },
              {
                source: 'recommended',
                status: 'unavailable',
                message: 'Update or reinstall Row-Bot to get it back.',
              },
            ],
          ),
    );
    show(path, { integrationItems });
    const notice = await screen.findByRole('alert');
    expect(notice).toHaveTextContent("Couldn't check the app catalog");
    expect(notice).toHaveTextContent('Update or reinstall Row-Bot');
    expect(screen.queryByText(new RegExp(empty))).toBeNull();
    if (path.startsWith('/settings/apps'))
      expect(
        await screen.findByRole('link', { name: /^My notes.*Ready/ }),
      ).toBeVisible();
  },
);

it('a category with nothing on the first page reads on with a loading sign, never "No apps here yet" (G24)', async () => {
  const files = entry({
    id: 'mcp:files',
    name: 'Files on your Row-Bot server',
    app: {
      id: 'files',
      name: 'Files',
      category: 'local_tools',
    } as IntegrationEntry['app'],
  });
  let answer!: () => void;
  const integrationItems = vi.fn(
    async ({ scope, cursor }: { scope: string; cursor?: string }) => {
      if (scope === 'installed') return page([]);
      if (!cursor) return { ...page([entry()]), next_cursor: 'next' };
      await new Promise<void>((done) => (answer = done));
      return page([files]);
    },
  );
  show('/settings/apps?category=local_tools', { integrationItems });
  const all = await screen.findByRole('region', { name: 'All apps' });
  await waitFor(() =>
    expect(integrationItems).toHaveBeenCalledWith(
      expect.objectContaining({ cursor: 'next' }),
    ),
  );
  expect(all).toHaveAttribute('aria-busy', 'true');
  expect(within(all).getByRole('status')).toHaveTextContent('Loading apps');
  expect(screen.queryByText('No apps here yet')).toBeNull();
  await act(async () => answer());
  expect(await screen.findByRole('link', { name: /Files/ })).toBeVisible();
  expect(screen.queryByText('Loading apps')).toBeNull();
});

it('a result opened while the search is settling stays open', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const integrationItems = vi.fn(async () => page([entry()]));
  show('/settings/apps', { integrationItems });
  const search = await screen.findByRole('searchbox', { name: 'Search apps' });
  fireEvent.change(search, { target: { value: 'notes' } });
  // A click on a result already shown moves the browser on before this list has gone.
  const before = window.location.href;
  window.history.pushState(null, '', '/app-v2/settings/apps/item?id=mcp%3Ax');
  try {
    await act(() => vi.advanceTimersByTimeAsync(400));
    expect(screen.getByRole('status', { name: 'Location' })).toHaveTextContent(
      /^\/settings\/apps$/,
    );
    expect(integrationItems).not.toHaveBeenCalledWith(
      expect.objectContaining({ query: 'notes' }),
      expect.anything(),
    );
  } finally {
    window.history.replaceState(null, '', before);
  }
});

it.each([
  ['/settings/apps?q=pdf', 'Skills'],
  ['/settings/skills?q=pdf', 'Apps'],
])(
  'says what leaves by what is searched, not by the page (%s, then %s)',
  async (path, other) => {
    const searchIntegrationItems = vi.fn(async () => page([]));
    show(path, {
      integrationItems: vi.fn(async () => page([])),
      searchIntegrationItems,
    });
    const filters = await screen.findByRole('group', { name: 'Filters' });
    const button = (name: string) =>
      screen.queryAllByRole('button', { name })[0];
    const says = () => {
      if (button('Search online catalogs')) {
        expect(button('Refresh catalogs')).toBeUndefined();
        expect(button('Search online catalogs')).toHaveAccessibleDescription(
          /may get what you typed/,
        );
        return 'skill';
      }
      expect(button('Refresh catalogs')).toHaveAccessibleDescription(
        /What you typed isn’t sent/,
      );
      return 'app';
    };
    expect(says()).toBe(other === 'Skills' ? 'app' : 'skill');
    fireEvent.click(within(filters).getByRole('button', { name: other }));
    expect(says()).toBe(other === 'Skills' ? 'skill' : 'app');
    fireEvent.click(
      button(
        other === 'Skills' ? 'Search online catalogs' : 'Refresh catalogs',
      )!,
    );
    await waitFor(() =>
      expect(searchIntegrationItems).toHaveBeenCalledWith(
        expect.objectContaining({
          kind: other === 'Skills' ? 'skill' : 'app',
          refresh: true,
        }),
      ),
    );
    fireEvent.click(within(filters).getByRole('button', { name: 'Plugins' }));
    expect(says()).toBe('app');
  },
);

it('offers a way on when nothing matches', async () => {
  show('/settings/apps?q=zzz', {
    integrationItems: vi.fn(async () => page([])),
  });
  const empty = await screen.findByRole('heading', {
    name: 'No apps match “zzz”',
  });
  const state = empty.closest('.empty-state') as HTMLElement;
  expect(
    within(state).getByRole('button', { name: 'Refresh catalogs' }),
  ).toBeVisible();
  expect(
    within(state).getByRole('button', { name: 'Add from link or file' }),
  ).toBeVisible();
});

it('loads every icon on screen in one local request, and draws letters itself', async () => {
  const { controller } = show('/settings/apps', {
    integrationItems: vi.fn(async (options: { scope?: string }) =>
      page(
        options.scope === 'installed'
          ? []
          : [
              entry({ icon: 'si:notion' }),
              entry({
                id: 'mcp:curated:github',
                name: 'GitHub',
                icon: 'si:github',
              }),
              entry({ id: 'mcp:curated:acme', name: 'Acme', icon: 'letter:A' }),
            ],
      ),
    ),
  });
  await screen.findAllByRole('link', { name: /^Notion/ });
  await waitFor(() =>
    expect(document.querySelectorAll('.app-icon img')).toHaveLength(2),
  );
  expect(controller.integrationIcons).toHaveBeenCalledTimes(1);
  expect(controller.integrationIcons).toHaveBeenCalledWith(
    expect.arrayContaining(['si:notion', 'si:github']),
  );
  expect(document.querySelector('.app-letter')?.textContent).toBe('A');
  // A dark single-colour mark is flagged so dark mode can invert it.
  expect(document.querySelectorAll('.app-icon img[data-mono]')).toHaveLength(1);
});

it("folds an app's other ways to connect away, each opening its own page", async () => {
  const value = detail();
  value.about.ways = [
    {
      id: 'mcp:curated:notion',
      name: 'Notion MCP',
      method: 'hosted_sign_in',
      verified: true,
      publisher: 'Notion',
      supported: true,
      recommended: true,
    },
    {
      id: 'mcp:official:io.github.makenotion/notion-mcp-server@2.0.0',
      name: 'notion-mcp-server',
      method: 'local',
      verified: true,
      publisher: 'makenotion on GitHub',
      supported: true,
      recommended: false,
    },
  ];
  show('/settings/apps/item?id=mcp:curated:notion', {
    integrationDetail: vi.fn(async () => value),
  });
  // The way you're on is the page itself: only the others are listed, folded away.
  const others = (await screen.findByText('Other ways to connect')).closest(
    'details',
  ) as HTMLElement;
  expect(others).not.toHaveAttribute('open');
  fireEvent.click(screen.getByText('Other ways to connect'));
  expect(within(others).queryByText(/Notion MCP/)).toBeNull();
  expect(screen.queryByText('This one')).toBeNull();
  expect(
    within(others).getByRole('link', { name: /notion-mcp-server/ }),
  ).toHaveAttribute(
    'href',
    expect.stringContaining(
      encodeURIComponent(
        'mcp:official:io.github.makenotion/notion-mcp-server@2.0.0',
      ),
    ),
  );
});

it('shows what a server wrote when it failed to start (F22)', async () => {
  const failed = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000009',
    state: 'failed',
    current_step: 'test',
    message: "It didn't start. What it wrote says why.",
    steps: [
      step('consent', 'done'),
      step('test', 'failed', { log: ['Could not reach the database'] }),
    ],
  });
  const controller = {
    integrationDetail: vi.fn(async () => detail({ plan: failed })),
    reviewInstallPlan: vi.fn(async () => failed),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  fireEvent.click(await screen.findByText('What it wrote'));
  expect(await screen.findByText('Could not reach the database')).toBeVisible();
});

it('follows an app that is still connecting in the list, through a read that fails', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const notion = (fields: Partial<IntegrationEntry>) =>
    page([
      entry({
        id: 'mcp:notion',
        installed: true,
        lifecycle: 'installed',
        ...fields,
      }),
    ]);
  const settled = notion({
    readiness: 'ready',
    next_action: { kind: 'try', label: 'Try it' },
  });
  let reads = 0;
  show('/settings/apps', {
    integrationItems: vi.fn(async ({ scope }: { scope: string }) => {
      if (scope !== 'installed') return page([]);
      reads += 1;
      if (reads === 2) throw new Error('offline');
      return reads > 2
        ? settled
        : notion({
            readiness: 'working',
            blockers: [
              {
                code: 'connecting',
                severity: 'blocking',
                message: 'Row-Bot is connecting to it.',
                subject: '',
              },
            ],
            next_action: { kind: 'none', label: '' },
          });
    }),
  });
  const yours = await screen.findByRole('region', { name: 'Your apps' });
  expect(await within(yours).findByText('Connecting…')).toBeVisible();
  expect(within(yours).queryByText(/Continue setup|Finish setup/)).toBeNull();
  await act(() => vi.advanceTimersByTimeAsync(2_000));
  expect(within(yours).getByText('Connecting…')).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(2_000));
  expect(await within(yours).findByText('Ready')).toBeVisible();
  vi.useRealTimers();
});

it('names the app that is still being set up, and goes to it', async () => {
  const failed = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000011',
    state: 'failed',
    current_step: 'test',
    message:
      'Linear is still being set up or signed in to. Finish or stop that, then try again.',
    blocked_by: { item_id: 'mcp:linear', name: 'Linear' },
    steps: [step('consent', 'done'), step('test', 'failed')],
  });
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', {
    integrationDetail: vi.fn(async () => detail({ plan: failed })),
    reviewInstallPlan: vi.fn(async () => failed),
  });
  expect(
    await screen.findByRole('link', { name: 'Go to Linear' }),
  ).toHaveAttribute('href', expect.stringContaining('mcp%3Alinear'));
});

it('shows a waiting sign-in again when the person comes back, with Stop in the menu too (U46)', async () => {
  const waiting = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000046',
    item_id: 'mcp:curated:notion',
    installed_id: 'mcp:notion',
    state: 'paused',
    pause: 'sign_in',
    current_step: 'sign_in',
    steps: [
      step('consent', 'done'),
      step('sign_in', 'waiting', {
        sign_in: {
          method: 'oauth_dcr',
          authorization_url: 'https://auth.example.test/authorize',
          delivery: 'this_computer',
          expires_in: 200,
        },
      }),
      step('access', 'pending'),
      step('enable', 'pending'),
    ],
  });
  const stopped = plan({ ...waiting, state: 'cancelled', pause: null });
  const cancelInstallPlan = vi.fn(async () => stopped);
  const { platform } = show('/settings/apps/item?id=mcp%3Anotion', {
    integrationDetail: vi.fn(async () =>
      detail({
        entry: entry({
          id: 'mcp:notion',
          installed: true,
          lifecycle: 'installed',
          readiness: 'needs_sign_in',
          next_action: { kind: 'sign_in', label: 'Sign in' },
        }),
        plan: waiting,
        about: { ...detail().about, actions: ['turn_off', 'remove'] },
      }),
    ),
    reviewInstallPlan: vi.fn(async () => waiting),
    installPlan: vi.fn(async () => waiting),
    cancelInstallPlan,
  });
  const again = await screen.findByRole('button', {
    name: 'Open the sign-in page again',
  });
  // Coming back only shows it: the browser opened its page when the sign-in began.
  expect(platform.openExternal).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled();
  fireEvent.click(again);
  expect(platform.openExternal).toHaveBeenCalledWith(
    'https://auth.example.test/authorize',
  );
  fireEvent.pointerDown(
    screen.getByRole('button', { name: 'More for Notion' }),
    { button: 0 },
  );
  const stop = await screen.findByRole('menuitem', { name: 'Stop' });
  // What it does once it is set up waits until then.
  expect(screen.queryByRole('menuitem', { name: 'Turn off' })).toBeNull();
  fireEvent.click(stop);
  await waitFor(() =>
    expect(cancelInstallPlan).toHaveBeenCalledWith(waiting.plan_id),
  );
});

it('counts no actions for an app Row-Bot has not looked at yet', async () => {
  show('/settings/apps/item?id=mcp%3Aabc', {
    integrationDetail: vi.fn(async () =>
      detail({
        entry: entry({
          id: 'mcp:abc',
          installed: true,
          lifecycle: 'installed',
          readiness: 'needs_sign_in',
          next_action: { kind: 'sign_in', label: 'Sign in' },
        }),
        plan: null,
        about: {
          ...detail().about,
          access: { preset: 'ask', tools: [], tools_digest: '', note: '' },
        },
      }),
    ),
  });
  expect(
    await screen.findByText(
      'What it can do shows here once Row-Bot has connected to it.',
    ),
  ).toBeVisible();
  expect(screen.queryByText(/0 of 0/)).toBeNull();
});

it('says a failure once, and Close after it was added shows what was added, not Add again (R4)', async () => {
  const said =
    "Couldn't turn on Notion: it didn't start. Try again; if it happens again, Row-Bot's log has the details.";
  const failed = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000010',
    state: 'failed',
    current_step: 'turn_on',
    message: said,
    installed_id: 'mcp:added-notion',
    steps: [
      step('consent', 'done'),
      step('test', 'done', { message: 'Found 1 tool.' }),
      step('turn_on', 'failed', { message: said }),
    ],
  });
  const controller = {
    integrationDetail: vi.fn(async () => detail({ plan: failed })),
    reviewInstallPlan: vi.fn(async () => failed),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  expect(await screen.findByRole('alert')).toHaveTextContent(said);
  expect(screen.getAllByText(said)).toHaveLength(1);
  expect(screen.getByText('Found 1 tool.')).toBeVisible(); // Other steps keep their lines.
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  await waitFor(() =>
    expect(screen.getByRole('status', { name: 'Location' })).toHaveTextContent(
      '/settings/apps/item?id=mcp%3Aadded-notion',
    ),
  );
});

it('says when connecting also lets chats use the app (B308)', async () => {
  const controller = {
    integrationDetail: vi.fn(async () => detail()),
    reviewInstallPlan: vi.fn(async () =>
      plan({
        consent: {
          ...plan().consent,
          turns_on_mcp: true,
          turns_on_chats: true,
        },
      }),
    ),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
  const consent = await screen.findByRole('dialog', { name: 'Connect Notion' });
  // Apps and their use in chats are one switch, so one line.
  expect(
    within(consent).getByText(
      'This also turns on Use apps, so chats can use it.',
    ),
  ).toBeVisible();
  expect(within(consent).getAllByText(/This also turns on/)).toHaveLength(1);
});

it('a stopped setup stays on its page when what it saved is gone', async () => {
  const paused = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000002',
    state: 'paused',
    pause: 'resume',
    current_step: 'test',
    steps: [
      step('consent', 'done'),
      step('test', 'running'),
      step('access', 'pending'),
      step('enable', 'pending'),
    ],
    next_action: { kind: 'continue_setup', label: 'Continue setup' },
  });
  const controller = {
    integrationDetail: vi.fn(async ({ item_id }: { item_id: string }) => {
      if (item_id === 'mcp:removed-meanwhile') throw { code: 'not_found' };
      return detail({ plan: paused });
    }),
    reviewInstallPlan: vi.fn(async () => paused),
    cancelInstallPlan: vi.fn(async () => ({
      ...paused,
      state: 'cancelled' as const,
      pause: null,
      installed_id: 'mcp:removed-meanwhile',
      message: 'Stopped.',
    })),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  fireEvent.click(await screen.findByRole('button', { name: 'Stop' }));
  await waitFor(() => expect(controller.cancelInstallPlan).toHaveBeenCalled());
  // It looks for what the setup saved, finds it gone, and shows this page again.
  await waitFor(() =>
    expect(
      controller.integrationDetail.mock.calls.map(([query]) => query.item_id),
    ).toEqual([
      'mcp:curated:notion',
      'mcp:removed-meanwhile',
      'mcp:curated:notion',
    ]),
  );
  expect(screen.getByRole('status', { name: 'Location' })).toHaveTextContent(
    '/settings/apps/item?id=mcp%3Acurated%3Anotion',
  );
  expect(screen.queryByText("Couldn't open this")).toBeNull();
});

it.each([
  ['https://*.elevenlabs.io', 'What you ask goes to elevenlabs.io.'],
  [
    'https://*.datadoghq.com or *.datadoghq.eu',
    'What you ask goes to datadoghq.com or datadoghq.eu.',
  ],
])(
  'names the service before a region is chosen (%s)',
  async (destination, said) => {
    const waiting = plan();
    waiting.consent.destinations = [destination];
    show('/settings/apps/item?id=mcp%3Acurated%3Anotion', {
      integrationDetail: vi.fn(async () => detail()),
      reviewInstallPlan: vi.fn(async () => waiting),
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
    const consent = await screen.findByRole('dialog', {
      name: 'Connect Notion',
    });
    expect(within(consent).getByText(said)).toBeVisible();
  },
);

it('connects after one consent, follows the plan, and shows the access chosen there rather than asking again', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const running = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000001',
    state: 'running',
    current_step: 'sign_in',
    steps: [
      step('consent', 'done'),
      step('sign_in', 'running'),
      step('access', 'pending'),
      step('enable', 'pending'),
    ],
  });
  const paused = {
    ...running,
    state: 'paused' as const,
    pause: 'access' as const,
    current_step: 'access',
    steps: [
      step('consent', 'done'),
      step('sign_in', 'done'),
      step('access', 'waiting', { access }),
      step('enable', 'pending'),
    ],
  };
  const completed = {
    ...paused,
    state: 'completed' as const,
    pause: null,
    installed_id: 'mcp:abc',
    message: 'Ready to use.',
  };
  const controller = {
    integrationDetail: vi.fn(async () => detail()),
    reviewInstallPlan: vi.fn(async () => plan()),
    startInstallPlan: vi.fn(async () => running),
    // One missed look (the network blinked) does not stop the plan's progress.
    installPlan: vi
      .fn()
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValue(paused),
    continueInstallPlan: vi.fn(async () => completed),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
  const consent = await screen.findByRole('dialog', { name: 'Connect Notion' });
  expect(
    within(consent).getByText('What you ask goes to mcp.notion.com.'),
  ).toBeVisible();
  expect(
    within(consent).getByText('You sign in to Notion in your browser.'),
  ).toBeVisible();
  expect(controller.startInstallPlan).not.toHaveBeenCalled(); // Nothing starts before consent.
  fireEvent.click(
    within(consent).getByRole('radio', {
      name: /^Look things up and make changes/,
    }),
  );
  fireEvent.click(within(consent).getByRole('button', { name: 'Connect' }));
  await waitFor(() =>
    expect(controller.startInstallPlan).toHaveBeenCalledWith(
      expect.objectContaining({
        item_id: 'mcp:curated:notion',
        digest,
        consent_token: 'token',
        intent: 'connect',
        preset: 'ask',
      }),
    ),
  );
  expect(
    await screen.findByRole('list', { name: 'Setup steps' }),
  ).toHaveTextContent('Step sign_in: running');
  await act(() => vi.advanceTimersByTimeAsync(800));
  await act(() => vi.advanceTimersByTimeAsync(3100));
  expect(controller.installPlan).toHaveBeenCalledTimes(2);
  const sheet = await screen.findByRole('dialog', {
    name: "Here's what Notion can do",
  });
  // Asked once, in the consent: the sheet shows the tools and that choice, with single tools to adjust.
  expect(within(sheet).queryByRole('radio')).toBeNull();
  expect(
    within(sheet).getByText(/changes need approval, as you chose/),
  ).toBeVisible();
  fireEvent.click(within(sheet).getByText('Customise'));
  const locked = within(sheet).getByRole('combobox', {
    name: 'What Delete page may do',
  });
  expect(
    within(locked).queryByRole('option', { name: 'Use without asking' }),
  ).toBeNull();
  fireEvent.change(
    within(sheet).getByRole('combobox', { name: 'What Update page may do' }),
    { target: { value: 'use' } },
  );
  fireEvent.click(within(sheet).getByRole('button', { name: 'Allow' }));
  await waitFor(() =>
    expect(controller.continueInstallPlan).toHaveBeenCalledWith(
      running.plan_id,
      {
        preset: 'ask',
        overrides: { update_page: 'use' },
        tools_digest: access.tools_digest,
      },
    ),
  );
  await waitFor(() =>
    expect(screen.getByLabelText('Location')).toHaveTextContent(
      '/settings/apps/item?id=mcp%3Aabc',
    ),
  );
});

it.each([
  [
    false,
    { preset: 'read_only' },
    'Look things upSee your voices. It can’t make speech or change your flows.',
    'Look things up and make changesMake speech and change your flows.',
  ],
  [
    true,
    { preset: 'read_only', spends: ['speech'] },
    'Make thingsMake speech and see your voices. It can’t change your flows.',
    'Make things and change your accountAlso change your flows.',
  ],
])(
  'opens with what does its job allowed (makes: %s) and nothing that changes the account, and says what each choice does',
  async (makes, sent, first, second) => {
    const reviewed = plan();
    const controller = {
      integrationDetail: vi.fn(async () => detail()),
      reviewInstallPlan: vi.fn(async () => ({
        ...reviewed,
        consent: {
          ...reviewed.consent,
          makes,
          permissions: [
            {
              name: 'flows',
              label: 'Change your flows',
              kind: 'changes' as const,
            },
            {
              name: 'voices',
              label: 'See your voices',
              kind: 'reads' as const,
            },
            { name: 'speech', label: 'Make speech', kind: 'spends' as const },
          ],
        },
      })),
      startInstallPlan: vi.fn(async () => plan({ state: 'running' })),
      installPlan: vi.fn(async () => plan({ state: 'running' })),
    };
    show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
    fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
    const consent = await screen.findByRole('dialog', {
      name: 'Connect Notion',
    });
    const [look, make] = within(consent).getAllByRole('radio');
    expect(look.closest('label')).toHaveTextContent(first);
    expect(make.closest('label')).toHaveTextContent(
      `${second} Changes need approval. Using your Notion credits asks the first time in each chat.`,
    );
    expect(look).toBeChecked();
    fireEvent.click(within(consent).getByRole('button', { name: 'Connect' }));
    await waitFor(() =>
      expect(controller.startInstallPlan).toHaveBeenCalledWith(
        expect.objectContaining(sent),
      ),
    );
    const [started] = controller.startInstallPlan.mock.calls[0] as unknown as [
      { spends?: string[] },
    ];
    expect(started.spends).toEqual('spends' in sent ? sent.spends : undefined);
  },
);

it('never says an app can’t do what the only permission it has covers', async () => {
  const reviewed = plan();
  const controller = {
    integrationDetail: vi.fn(async () => detail()),
    reviewInstallPlan: vi.fn(async () => ({
      ...reviewed,
      consent: {
        ...reviewed.consent,
        permissions: [
          {
            name: 'mcp',
            label: 'Use Notion tools as you',
            kind: 'changes' as const,
          },
          // Staying signed in lets an app read nothing (Salesforce).
          {
            name: 'refresh_token',
            label: 'Stay signed in',
            kind: 'account' as const,
          },
        ],
      },
    })),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
  const consent = await screen.findByRole('dialog', { name: 'Connect Notion' });
  const [look, make] = within(consent).getAllByRole('radio');
  expect(look.closest('label')).toHaveTextContent(
    'Look things upReads and searches. Notion’s sign-in can’t be for reading only, so Row-Bot keeps changes off.',
  );
  // Whichever they choose, that permission is what Row-Bot asks for, and it stays named as one that makes changes.
  for (const choice of [look, make]) {
    fireEvent.click(choice);
    expect(
      within(consent).getByText('Use Notion tools as you').closest('li'),
    ).toHaveTextContent('Makes changes');
    expect(within(consent).getByText('Stay signed in')).toBeInTheDocument();
  }
});

it('asks to stay signed in while looking things up, without calling that reading', async () => {
  const reviewed = plan();
  const permission = (
    name: string,
    kind: 'reads' | 'changes' | 'spends' | 'account',
  ) => ({ name, label: name, kind });
  const controller = {
    integrationDetail: vi.fn(async () => detail()),
    reviewInstallPlan: vi.fn(async () => ({
      ...reviewed,
      consent: {
        ...reviewed.consent,
        permissions: [
          permission('Stay signed in', 'account'),
          permission('Read pages', 'reads'),
          permission('Edit pages', 'changes'),
        ],
      },
    })),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
  const consent = await screen.findByRole('dialog', { name: 'Connect Notion' });
  const [look] = within(consent).getAllByRole('radio');
  fireEvent.click(look);
  expect(look.closest('label')).toHaveTextContent(
    'Look things upRead pages. It can’t edit pages.',
  );
  const asked = within(consent)
    .getAllByRole('listitem', { hidden: true })
    .map((item) => item.textContent);
  expect(asked).toContain('Stay signed in');
  expect(asked).toContain('Read pages');
  expect(asked).not.toContain('Edit pagesMakes changes');
});

it.each([
  ['off', 'Read access only.'],
  ['ask', 'Read access and your credits only.'],
] as const)(
  'says what the sign-in covers when a use of credits is %s',
  async (state, said) => {
    const value = detail();
    const [reads, speaks] = access.tools;
    show('/settings/apps/item?id=mcp%3Anotes', {
      integrationDetail: vi.fn(async () => ({
        ...value,
        entry: entry({ installed: true, lifecycle: 'installed' }),
        about: {
          ...value.about,
          signed_in: true,
          access: {
            ...access,
            limited: true,
            tools: [reads, { ...speaks, effect: 'spends' as const, state }],
          },
        },
      })),
    });
    expect(
      await screen.findByText(`Saved in your system keychain. ${said}`),
    ).toBeVisible();
  },
);

it('looks things up only once every use of credits is unticked', async () => {
  const reviewed = plan();
  const controller = {
    integrationDetail: vi.fn(async () => detail()),
    reviewInstallPlan: vi.fn(async () => ({
      ...reviewed,
      consent: {
        ...reviewed.consent,
        makes: true,
        permissions: [
          { name: 'voices', label: 'See your voices', kind: 'reads' as const },
          { name: 'speech', label: 'Make speech', kind: 'spends' as const },
        ],
      },
    })),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
  const consent = await screen.findByRole('dialog', { name: 'Connect Notion' });
  const speech = within(consent).getByRole('checkbox', { name: 'Make speech' });
  expect(speech).toBeChecked();
  fireEvent.click(speech);
  expect(
    within(consent).getByRole('radio', { name: /^Look things up/ }),
  ).toBeChecked();
});

it.each([
  [
    { reads_only: false, spends: [] },
    /^Look things up and make changes/,
    false,
  ],
  [{ reads_only: true, spends: ['speech'] }, /^Look things up/, true],
])(
  'starts signing in again from what was chosen before: %o',
  async (signed_before, chosen, speech) => {
    const reviewed = plan({ intent: 'fix' });
    const controller = {
      integrationDetail: vi.fn(async () => detail()),
      reviewInstallPlan: vi.fn(async () => ({
        ...reviewed,
        consent: {
          ...reviewed.consent,
          signed_before,
          permissions: [
            {
              name: 'voices',
              label: 'See your voices',
              kind: 'reads' as const,
            },
            { name: 'speech', label: 'Make speech', kind: 'spends' as const },
            { name: 'video', label: 'Make videos', kind: 'spends' as const },
          ],
        },
      })),
      startInstallPlan: vi.fn(async () => plan({ state: 'running' })),
      installPlan: vi.fn(async () => plan({ state: 'running' })),
    };
    show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
    fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
    const consent = await screen.findByRole('dialog');
    expect(
      within(consent)
        .getAllByRole('radio', { name: chosen })
        .some((radio) => (radio as HTMLInputElement).checked),
    ).toBe(true);
    if (speech) {
      expect(
        within(consent).getByRole('checkbox', { name: 'Make speech' }),
      ).toBeChecked();
      expect(
        within(consent).getByRole('checkbox', { name: 'Make videos' }),
      ).not.toBeChecked();
    }
    fireEvent.click(
      within(consent).getAllByRole('button').at(-1) as HTMLElement,
    );
    await waitFor(() => expect(controller.startInstallPlan).toHaveBeenCalled());
    const [sent] = controller.startInstallPlan.mock.calls[0] as unknown as [
      object,
    ];
    expect(sent).toMatchObject(
      signed_before.reads_only
        ? { preset: 'read_only', spends: ['speech'] }
        : { preset: 'ask' },
    );
  },
);

it('says what a sign-in asks for, and leaves out what uses credits unless it is ticked', async () => {
  const reviewed = plan();
  const controller = {
    integrationDetail: vi.fn(async () => detail()),
    reviewInstallPlan: vi.fn(async () => ({
      ...reviewed,
      consent: {
        ...reviewed.consent,
        permissions: [
          { name: 'voices', label: 'See your voices', kind: 'reads' as const },
          {
            name: 'agents',
            label: 'Change your agents',
            kind: 'changes' as const,
          },
          { name: 'speech', label: 'Make speech', kind: 'spends' as const },
        ],
      },
    })),
    startInstallPlan: vi.fn(async () => plan({ state: 'running' })),
    installPlan: vi.fn(async () => plan({ state: 'running' })),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
  const consent = await screen.findByRole('dialog', { name: 'Connect Notion' });
  fireEvent.click(within(consent).getByText('What Row-Bot asks Notion for'));
  const asked = () =>
    within(consent)
      .getAllByRole('listitem')
      .map((item) => item.textContent)
      .filter((text) => /voices|agents|speech/.test(text ?? ''));
  expect(asked()).toEqual(['See your voices']);
  const speech = within(consent).getByRole('checkbox', { name: 'Make speech' });
  expect(speech).not.toBeChecked();
  expect(
    within(consent).queryByText(/first time it uses your credits/),
  ).toBeNull();
  fireEvent.click(speech);
  expect(asked()).toEqual(['See your voices', 'Make speechUses your credits']);
  expect(
    within(consent).getByText(/first time it uses your credits/),
  ).toBeVisible();
  fireEvent.click(within(consent).getByRole('button', { name: 'Connect' }));
  await waitFor(() =>
    expect(controller.startInstallPlan).toHaveBeenCalledWith(
      expect.objectContaining({ preset: 'read_only', spends: ['speech'] }),
    ),
  );
});

it.each([true, false])(
  'carrying on after the sign-in shows what was allowed, with nothing left to tick (limited: %s)',
  async (limited) => {
    const reviewed = plan({
      intent: 'fix',
      steps: [
        step('consent', 'pending'),
        step('sign_in', 'done'),
        step('access', 'pending'),
        step('enable', 'pending'),
      ],
    });
    const controller = {
      integrationDetail: vi.fn(async () => detail()),
      reviewInstallPlan: vi.fn(async () => ({
        ...reviewed,
        consent: {
          ...reviewed.consent,
          signed_in: {
            allowed: [{ name: 'voices', label: 'See your voices' }],
            limited,
          },
        },
      })),
      startInstallPlan: vi.fn(async () => plan({ state: 'running' })),
      installPlan: vi.fn(async () => plan({ state: 'running' })),
    };
    show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
    fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
    const sheet = await screen.findByRole('dialog');
    expect(sheet).toHaveTextContent('You’re signed in already.');
    expect(within(sheet).queryAllByRole('checkbox')).toEqual([]);
    expect(within(sheet).queryAllByRole('radio')).toEqual([]);
    fireEvent.click(within(sheet).getByText('Allowed when you signed in'));
    expect(within(sheet).getByText('See your voices')).toBeVisible();
    // Only a sign-in that allows changes leaves something to choose next.
    const later = /its Access can allow more later/;
    const next = /Next, you choose what it can do/;
    expect(within(sheet).queryAllByText(later)).toHaveLength(limited ? 1 : 0);
    expect(within(sheet).queryAllByText(next)).toHaveLength(limited ? 0 : 1);
    fireEvent.click(within(sheet).getByRole('button', { name: 'Connect' }));
    await waitFor(() => expect(controller.startInstallPlan).toHaveBeenCalled());
    const [sent] = controller.startInstallPlan.mock.calls[0] as unknown as [
      object,
    ];
    expect(sent).not.toHaveProperty('preset');
    expect(sent).not.toHaveProperty('spends');
  },
);

it('carries on by itself when what a step started has finished, once a step, never spinning beside Continue (G25)', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const at = (current: string, state: 'running' | 'paused') =>
    plan({
      plan_id: 'b1b1b1b1-0000-4000-8000-000000000009',
      state,
      pause: state === 'paused' ? 'resume' : null,
      current_step: current,
      steps: [
        step('consent', 'done'),
        step('runtime', current === 'runtime' ? 'waiting' : 'done', {
          id: 'runtime',
        }),
        step('runtime', current === 'runtime1' ? 'waiting' : 'pending', {
          id: 'runtime1',
        }),
        step('enable', 'pending'),
      ],
    });
  const controller = {
    integrationDetail: vi.fn(async () => detail()),
    reviewInstallPlan: vi.fn(async () => plan()),
    startInstallPlan: vi.fn(async () => at('runtime', 'running')),
    installPlan: vi
      .fn()
      .mockResolvedValueOnce(at('runtime', 'paused'))
      .mockResolvedValueOnce(at('runtime1', 'paused'))
      .mockResolvedValue(at('runtime1', 'paused')),
    continueInstallPlan: vi.fn(async () => at('runtime1', 'running')),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
  const consent = await screen.findByRole('dialog', { name: 'Connect Notion' });
  fireEvent.click(within(consent).getByRole('button', { name: 'Connect' }));
  // Node.js is set up: the plan goes on to the next step without a Continue.
  await act(() => vi.advanceTimersByTimeAsync(800));
  await waitFor(() =>
    expect(controller.continueInstallPlan).toHaveBeenCalledTimes(1),
  );
  expect(controller.continueInstallPlan).toHaveBeenCalledWith(
    'b1b1b1b1-0000-4000-8000-000000000009',
    {},
  );
  // The next step finishes too, then stops again on the same step: that one waits for the person.
  await act(() => vi.advanceTimersByTimeAsync(800));
  await act(() => vi.advanceTimersByTimeAsync(800));
  await act(() => vi.advanceTimersByTimeAsync(800));
  expect(controller.continueInstallPlan).toHaveBeenCalledTimes(2);
  expect(await screen.findByRole('button', { name: 'Continue' })).toBeVisible();
  expect(
    screen.getByRole('list', { name: 'Setup steps' }),
  ).not.toHaveTextContent(': running');
});

it('shows the recovery banner for an unfinished change, and Retry continues the same plan', async () => {
  const uncertain = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000002',
    state: 'uncertain',
    current_step: 'enable',
    steps: [step('consent', 'done'), step('enable', 'running')],
  });
  const controller = {
    integrationDetail: vi.fn(async () => detail({ plan: uncertain })),
    reviewInstallPlan: vi.fn(async () => uncertain),
    continueInstallPlan: vi.fn(async () => ({
      ...uncertain,
      state: 'completed' as const,
    })),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  expect(
    await screen.findByText("Row-Bot couldn't confirm your last change."),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() =>
    expect(controller.continueInstallPlan).toHaveBeenCalledWith(
      uncertain.plan_id,
      {},
    ),
  );
});

it.each([
  [['Node.js', 'an npm package'], 'Downloads Node.js and an npm package.'],
  [
    ['a Python package, and Python 3.12 the first time (about 25 MB)'],
    'Downloads a Python package, and Python 3.12 the first time (about 25 MB).',
  ],
])(
  'says what setting up downloads as one sentence',
  async (downloads, said) => {
    show('/settings/apps/item?id=mcp%3Acurated%3Aredis-mcp', {
      integrationDetail: vi.fn(async () => detail()),
      reviewInstallPlan: vi.fn(async () =>
        plan({
          consent: {
            ...plan({}).consent,
            destinations: [],
            runs_locally: true,
            downloads,
          },
        }),
      ),
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
    expect(await screen.findByText(said)).toBeVisible();
  },
);

it('removes only with a danger confirmation, and cleanup is part of what is agreed', async () => {
  const installed = entry({
    id: 'mcp:abc',
    installed: true,
    lifecycle: 'installed',
    readiness: 'ready',
    next_action: { kind: 'try', label: 'Try it' },
  });
  const review = vi.fn(async ({ cleanup }: { cleanup?: boolean }) =>
    plan({
      intent: 'remove',
      item_id: 'mcp:abc',
      steps: [step('consent', 'pending'), step('enable', 'pending')],
      consent: {
        destinations: [],
        runs_locally: true,
        downloads: [],
        access_preset: 'ask',
        cleanup: Boolean(cleanup),
      },
    }),
  );
  show('/settings/apps/item?id=mcp%3Aabc', {
    integrationDetail: vi.fn(async () =>
      detail({
        entry: installed,
        plan: null,
        about: {
          ...detail().about,
          signed_in: true,
          actions: ['turn_off', 'remove'],
        },
      }),
    ),
    reviewInstallPlan: review,
  });
  fireEvent.pointerDown(
    await screen.findByRole('button', { name: 'More for Notion' }),
    { button: 0 },
  );
  fireEvent.click(await screen.findByRole('menuitem', { name: 'Remove…' }));
  const dialog = await screen.findByRole('dialog', { name: 'Remove Notion' });
  await waitFor(() =>
    expect(
      within(dialog).getByRole('button', { name: 'Cancel' }),
    ).toHaveFocus(),
  );
  expect(within(dialog).getByRole('button', { name: 'Remove' })).toHaveClass(
    'danger',
  );
  fireEvent.click(
    within(dialog).getByRole('switch', {
      name: 'Also delete saved keys and data',
    }),
  );
  await waitFor(() =>
    expect(review).toHaveBeenLastCalledWith(
      expect.objectContaining({ intent: 'remove', cleanup: true }),
    ),
  );
});

describe('Remove while a setup is not finished (U71)', () => {
  const setup = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000071',
    state: 'paused',
    pause: 'resume',
    current_step: 'enable',
    steps: [step('test', 'done'), step('enable', 'waiting')],
  });
  const remove = plan({
    intent: 'remove',
    item_id: 'mcp:abc',
    steps: [step('consent', 'pending'), step('enable', 'pending')],
  });
  const page = (answer: InstallPlan) => ({
    integrationDetail: vi.fn(async () =>
      detail({
        entry: entry({
          id: 'mcp:abc',
          installed: true,
          lifecycle: 'installed',
          readiness: 'ready',
        }),
        plan: setup,
        about: { ...detail().about, actions: ['turn_off', 'remove'] },
      }),
    ),
    reviewInstallPlan: vi.fn(async ({ intent }: { intent?: string }) =>
      intent === 'remove' ? answer : setup,
    ),
  });
  const choose = async () => {
    await screen.findByRole('button', { name: 'Continue' });
    fireEvent.pointerDown(
      screen.getByRole('button', { name: 'More for Notion' }),
      { button: 0 },
    );
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Remove…' }));
  };

  it('opens its box while the setup waits, and closing that leaves the setup waiting', async () => {
    show('/settings/apps/item?id=mcp%3Aabc', page(remove));
    await choose();
    const dialog = await screen.findByRole('dialog', { name: 'Remove Notion' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(
      await screen.findByRole('button', { name: 'Continue' }),
    ).toBeEnabled();
  });

  it('says why not when another change is still under way', async () => {
    show('/settings/apps/item?id=mcp%3Aabc', page(setup));
    await choose();
    expect(await screen.findByRole('alert')).toHaveTextContent(
      "Notion has a change that isn't finished yet. Finish or stop it, then try again.",
    );
  });
});

it('says how many packages there are when its list leaves some out (U73)', async () => {
  const waiting = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000073',
    state: 'paused',
    pause: 'digest_changed',
    current_step: 'runtime',
    steps: [
      step('runtime', 'waiting', {
        review: {
          summary: 'fixture-mcp 1.0.0',
          lines: ['1,235 npm packages.'],
          items: [{ name: 'dep-a', version: '1.0.0', integrity: 'sha512-x' }],
          total: 1235,
          digest: 'sha256:' + '0'.repeat(64),
        },
      }),
    ],
  });
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', {
    integrationDetail: vi.fn(async () => detail({ plan: waiting })),
    reviewInstallPlan: vi.fn(async () => waiting),
  });
  const summary = await screen.findByText('Exactly what will be installed');
  expect(summary.closest('details, div')).toHaveTextContent('1,235');
  fireEvent.click(summary);
  expect(
    await screen.findByText('And 1,234 more, checked the same way'),
  ).toBeVisible();
});

it('asks for a database address as a setting, kept like a key (U70)', async () => {
  const connect = plan({
    steps: [
      step('consent', 'pending'),
      step('inputs', 'pending', {
        title: 'Add your settings',
        inputs: [
          {
            key: 'dsn',
            label: 'Database address',
            secret: true,
            required: true,
            target: 'env',
            name: 'DSN',
            template: '',
            default: '',
            choices: [],
            help_url: '',
            description: '',
            format: 'string',
          },
        ],
      }),
    ],
  });
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', {
    integrationDetail: vi.fn(async () => detail({ plan: connect })),
    reviewInstallPlan: vi.fn(async () => connect),
  });
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
  expect(
    await screen.findByText(
      'You add its database address. It is kept in your system keychain.',
    ),
  ).toBeVisible();
});

it('names an app in its steps as its page does', async () => {
  setPlace({ kind: 'server' });
  onTestFinished(() => setPlace(null));
  const waiting = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000074',
    name: 'Files on this computer',
    state: 'paused',
    pause: 'resume',
    current_step: 'enable',
    steps: [
      step('enable', 'waiting', { title: 'Turn on Files on this computer' }),
    ],
  });
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', {
    integrationDetail: vi.fn(async () => detail({ plan: waiting })),
    reviewInstallPlan: vi.fn(async () => waiting),
  });
  expect(
    await screen.findByText('Turn on Files on your Row-Bot server'),
  ).toBeVisible();
});

it('renders a step type it has never seen as title, state and message', async () => {
  const future = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000003',
    state: 'paused',
    pause: 'resume',
    current_step: 'oauth_client',
    steps: [
      step('consent', 'done'),
      step('oauth_client', 'waiting', {
        title: 'Add your own sign-in app',
        message: 'Paste its client ID.',
      }),
    ],
  });
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', {
    integrationDetail: vi.fn(async () => detail({ plan: future })),
    reviewInstallPlan: vi.fn(async () => future),
  });
  const steps = await screen.findByRole('list', { name: 'Setup steps' });
  expect(steps).toHaveTextContent('Add your own sign-in app: waiting');
  expect(steps).toHaveTextContent('Paste its client ID.');
  expect(screen.getByRole('button', { name: 'Continue' })).toBeVisible();
});

it('says one file, not one files, inside a skill', async () => {
  show('/settings/skills/pdf-helper', {
    integrationDetail: vi.fn(async () =>
      detail({
        entry: entry({
          id: 'skill:pdf-helper',
          kind: 'skill',
          name: 'pdf-helper',
          method: '',
          installed: true,
          lifecycle: 'installed',
          readiness: 'ready',
        }),
        plan: null,
        about: {
          ...detail().about,
          files: [{ path: 'SKILL.md', size_bytes: 10, executable: false }],
        },
      }),
    ),
  });
  const inside = await screen.findByText("What's inside");
  expect(inside.closest('summary')).toHaveTextContent(/1 file$/);
});

it('shows what is inside a skill, its chat command, and Try it only drafts a new chat', async () => {
  const skill = entry({
    id: 'skill:pdf-helper',
    kind: 'skill',
    name: 'pdf-helper',
    method: '',
    installed: true,
    lifecycle: 'installed',
    readiness: 'ready',
    next_action: { kind: 'try', label: 'Try it' },
  });
  const { newChat } = show('/settings/skills/pdf-helper', {
    integrationDetail: vi.fn(async () =>
      detail({
        entry: skill,
        plan: null,
        about: {
          ...detail().about,
          destination: '',
          profiles: ['Research'],
          files: [
            { path: 'SKILL.md', size_bytes: 10, executable: false },
            { path: 'run.sh', size_bytes: 4, executable: true },
          ],
        },
      }),
    ),
  });
  expect(await screen.findByText('/pdf-helper')).toBeVisible();
  const inside = screen.getByText("What's inside").closest('details')!;
  expect(inside).not.toHaveAttribute('open');
  expect(inside).toHaveTextContent('2 files · 1 script');
  expect(
    screen.getByText(/Also in these agent profiles: Research/),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Try it' }));
  expect(newChat).toHaveBeenCalledWith('/pdf-helper ');
});

it("asks for the words that run a skill only for the person's own skills, never for an app's", async () => {
  const skill = vi.fn(async () => {
    throw { code: 'invalid_skill_target' };
  });
  const id = 'plugin:local-text-tools:skill:p_concise_writing';
  show(`/settings/skills/item?id=${encodeURIComponent(id)}`, {
    skill,
    integrationDetail: vi.fn(async () =>
      detail({
        entry: entry({
          id,
          kind: 'skill',
          name: 'concise-writing',
          method: '',
          installed: true,
          lifecycle: 'installed',
          readiness: 'ready',
          parent_id: 'plugin:local-text-tools',
        }),
        plan: null,
      }),
    ),
  });
  expect(
    await screen.findByText(/Available in every chat without a profile/),
  ).toBeVisible();
  expect(skill).not.toHaveBeenCalled();
});

it('adds from a pasted link without fetching anything, then opens what it found', async () => {
  const resolveIntegration = vi.fn(async () =>
    page([
      entry({ id: 'mcp:link:abc', name: 'mcp.example.com', source: 'link' }),
    ]),
  );
  show('/settings/apps', {
    integrationItems: vi.fn(async () => page([])),
    integrationDetail: vi.fn(() => new Promise(() => {})),
    resolveIntegration,
  });
  fireEvent.click(
    (
      await screen.findAllByRole('button', { name: 'Add from link or file' })
    )[0],
  );
  const dialog = await screen.findByRole('dialog', {
    name: 'Add from link or file',
  });
  fireEvent.change(within(dialog).getByRole('textbox', { name: /^Link/ }), {
    target: { value: 'https://mcp.example.com/mcp' },
  });
  expect(within(dialog).getByLabelText(/^Or choose a file/)).toHaveAttribute(
    'accept',
    '.zip,.skill,.mcpb',
  );
  fireEvent.click(within(dialog).getByRole('button', { name: 'Continue' }));
  await waitFor(() =>
    expect(resolveIntegration).toHaveBeenCalledWith({
      reference: 'https://mcp.example.com/mcp',
      kind: '',
    }),
  );
  await waitFor(() =>
    expect(screen.getByLabelText('Location')).toHaveTextContent(
      '/settings/apps/item?id=mcp%3Alink%3Aabc&r=',
    ),
  );
});

it('says when an app from that link is there already, with the way to it', async () => {
  show('/settings/apps', {
    integrationItems: vi.fn(async () => page([])),
    integrationDetail: vi.fn(() => new Promise(() => {})),
    resolveIntegration: vi.fn(async () =>
      page([
        entry({
          id: 'mcp:here',
          name: 'mcp.example.com',
          source: 'link',
          installed: true,
          lifecycle: 'installed',
        }),
      ]),
    ),
  });
  fireEvent.click(
    (
      await screen.findAllByRole('button', { name: 'Add from link or file' })
    )[0],
  );
  const dialog = await screen.findByRole('dialog', {
    name: 'Add from link or file',
  });
  const link = within(dialog).getByRole('textbox', { name: /^Link/ });
  fireEvent.change(link, { target: { value: 'https://mcp.example.com/mcp' } });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Continue' }));
  expect(
    await within(dialog).findByText(/You have this app already/),
  ).toBeVisible();
  fireEvent.click(
    within(dialog).getByRole('link', { name: 'mcp.example.com' }),
  );
  await waitFor(() =>
    expect(screen.getByLabelText('Location')).toHaveTextContent(
      '/settings/apps/item?id=mcp%3Ahere',
    ),
  );
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('an install link fills in Add from link or file, and nothing is looked up before Continue (EC-M1)', async () => {
  const resolveIntegration = vi.fn(async () =>
    page([
      entry({ id: 'mcp:link:abc', name: 'mcp.example.com', source: 'link' }),
    ]),
  );
  show('/settings/apps?add=https%3A%2F%2Fmcp.example.com%2Fmcp&kind=mcp', {
    integrationItems: vi.fn(async () => page([])),
    integrationDetail: vi.fn(() => new Promise(() => {})),
    resolveIntegration,
  });
  const dialog = await screen.findByRole('dialog', {
    name: 'Add from link or file',
  });
  expect(dialog).toHaveTextContent(/A link from a web page filled this in/);
  expect(within(dialog).getByRole('textbox', { name: /^Link/ })).toHaveValue(
    'https://mcp.example.com/mcp',
  );
  expect(within(dialog).getByRole('combobox', { name: 'This is' })).toHaveValue(
    'mcp',
  );
  expect(screen.getByLabelText('Location')).toHaveTextContent(
    /^\/settings\/apps$/,
  );
  expect(resolveIntegration).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Continue' }));
  await waitFor(() =>
    expect(resolveIntegration).toHaveBeenCalledWith({
      reference: 'https://mcp.example.com/mcp',
      kind: 'mcp',
    }),
  );
});

it.each([
  '/settings/apps?add=http%3A%2F%2Fmcp.example.com%2Fmcp',
  '/settings/apps?add=https%3A%2F%2Fuser%3Apass%40mcp.example.com',
  '/settings/apps?add_refused=1',
])(
  'a link Row-Bot does not open shows the dialog empty, saying why (EC-M1): %s',
  async (path) => {
    const resolveIntegration = vi.fn();
    show(path, {
      integrationItems: vi.fn(async () => page([])),
      resolveIntegration,
    });
    const dialog = await screen.findByRole('dialog', {
      name: 'Add from link or file',
    });
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      "That link wasn't safe to open, so nothing was filled in. If you trust the app, paste its https address below.",
    );
    expect(within(dialog).getByRole('textbox', { name: /^Link/ })).toHaveValue(
      '',
    );
    expect(resolveIntegration).not.toHaveBeenCalled();
  },
);

it('saving access says Saving…, then the page shows the saved access with no setup steps (B346)', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const installed = entry({
    id: 'mcp:abc',
    installed: true,
    enabled: true,
    lifecycle: 'installed',
    readiness: 'ready',
    next_action: { kind: 'none', label: '' },
  });
  const readOnly = {
    ...access,
    preset: 'read_only' as const,
    tools: access.tools.map((tool) =>
      tool.effect === 'read_only' ? tool : { ...tool, state: 'off' as const },
    ),
  };
  const shown = (value: IntegrationDetail['about']['access']) =>
    detail({
      entry: installed,
      plan: null,
      about: { ...detail().about, access: value },
    });
  const saving = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000046',
    item_id: 'mcp:abc',
    intent: 'access',
    state: 'running',
    current_step: 'enable',
    steps: [
      step('consent', 'done'),
      step('test', 'done'),
      step('access', 'done'),
      step('enable', 'running'),
    ],
  });
  const controller = {
    integrationDetail: vi
      .fn()
      .mockResolvedValueOnce(shown(access))
      .mockResolvedValue(shown(readOnly)),
    reviewInstallPlan: vi.fn(async () => plan({ intent: 'access' })),
    startInstallPlan: vi.fn(async () => saving),
    installPlan: vi.fn(async () => ({
      ...saving,
      state: 'completed' as const,
      message: 'Saved.',
    })),
  };
  show('/settings/apps/item?id=mcp%3Aabc', controller);
  expect(
    await screen.findByText('3 of 3 actions on · Ask before changes'),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Choose' }));
  const sheet = await screen.findByRole('dialog', {
    name: 'Change what Notion can do',
  });
  fireEvent.click(within(sheet).getByRole('radio', { name: /Read only/ }));
  fireEvent.click(within(sheet).getByRole('button', { name: 'Save' }));
  // While it saves: one status, never a setup stepper.
  expect(await screen.findByText('Saving…')).toBeVisible();
  expect(screen.queryByRole('list', { name: 'Setup steps' })).toBeNull();
  await act(() => vi.advanceTimersByTimeAsync(800));
  expect(
    await screen.findByText('1 of 3 actions on · Read only'),
  ).toBeVisible();
  expect(screen.queryByText('Saving…')).toBeNull();
  expect(screen.queryByRole('list', { name: 'Setup steps' })).toBeNull();
});

it('keeps a custom access policy as it is when the person saves without changing it', async () => {
  const onAllow = vi.fn();
  render(
    <AccessSheet
      open
      change
      name="Notion"
      busy={false}
      onCancel={() => undefined}
      onAllow={onAllow}
      access={{
        preset: 'custom',
        tools_digest: digest,
        tools: [
          {
            name: 'search',
            title: 'Search',
            effect: 'read_only',
            state: 'off',
          },
          {
            name: 'update_page',
            title: 'Update page',
            effect: 'mutation',
            state: 'use',
          },
          {
            name: 'delete_page',
            title: 'Delete page',
            effect: 'mutation',
            state: 'ask',
            always_asks: true,
          },
        ],
      }}
    />,
  );
  const dialog = await screen.findByRole('dialog', {
    name: 'Change what Notion can do',
  });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  expect(onAllow).toHaveBeenCalledWith({
    preset: 'ask',
    tools_digest: digest,
    overrides: { search: 'off', update_page: 'use', delete_page: 'ask' },
  });
  // Picking a preset means it: every tool follows it again.
  fireEvent.click(within(dialog).getByRole('radio', { name: /Read only/ }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  expect(onAllow).toHaveBeenLastCalledWith({
    preset: 'read_only',
    tools_digest: digest,
    overrides: {},
  });
});

it('offers to set the app up again once Retry cannot settle a change, and that clears the banner', async () => {
  const saved = {
    id: 'mcp:notion',
    installed: true,
    lifecycle: 'installed' as const,
  };
  const stuck = entry({
    ...saved,
    readiness: 'attention',
    blockers: [
      {
        code: 'change_unconfirmed',
        severity: 'blocking',
        message: '',
        subject: '',
      },
    ],
    next_action: { kind: 'retry', label: 'Retry' },
  });
  const fix = plan({ item_id: 'mcp:notion', intent: 'fix' });
  let settled = false;
  const now = () =>
    detail({
      entry: settled
        ? entry({
            ...saved,
            readiness: 'ready',
            next_action: { kind: 'none', label: '' },
          })
        : stuck,
      plan: settled ? null : fix,
    });
  const controller = {
    integrationDetail: vi.fn(async () => now()),
    settleIntegration: vi.fn(async () => now()),
    reviewInstallPlan: vi.fn(async () => fix),
    startInstallPlan: vi.fn(async () => {
      settled = true;
      return { ...fix, plan_id: 'b1', state: 'completed' as const };
    }),
  };
  show('/settings/apps/item?id=mcp%3Anotion', controller);
  await screen.findByText("Row-Bot couldn't confirm your last change.");
  expect(screen.queryByRole('button', { name: 'Set up again' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await screen.findByText(
    "Row-Bot still can't confirm it. Set Notion up again to clear this.",
  );
  fireEvent.click(screen.getByRole('button', { name: 'Set up again' }));
  const dialog = await screen.findByRole('dialog');
  fireEvent.click(within(dialog).getByRole('button', { name: 'Set up again' }));
  await waitFor(() =>
    expect(screen.queryByText(/confirm (it|your last change)/i)).toBeNull(),
  );
  expect(controller.startInstallPlan).toHaveBeenCalledTimes(1);
});

it('a setup stuck on a change ends before the app is set up again', async () => {
  const uncertain = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000003',
    state: 'uncertain',
  });
  const calls: string[] = [];
  const controller = {
    integrationDetail: vi.fn(async () => detail({ plan: uncertain })),
    reviewInstallPlan: vi.fn(async () => {
      calls.push('review');
      return calls.includes('cancel') ? plan() : uncertain;
    }),
    continueInstallPlan: vi.fn(async () => uncertain),
    cancelInstallPlan: vi.fn(async () => {
      calls.push('cancel');
      return { ...uncertain, state: 'cancelled' as const };
    }),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  await screen.findByText("Row-Bot couldn't confirm your last change.");
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Set up again' }));
  expect(await screen.findByRole('dialog')).toBeVisible();
  expect(calls).toEqual(['review', 'cancel', 'review']);
});

it('checks an unfinished change again when no plan owns it, and never starts a new one', async () => {
  const stuck = entry({
    id: 'plugin:kit',
    kind: 'plugin',
    installed: true,
    lifecycle: 'installed',
    readiness: 'attention',
    blockers: [
      {
        code: 'change_unconfirmed',
        severity: 'blocking',
        message: '',
        subject: '',
      },
    ],
    next_action: { kind: 'retry', label: 'Retry' },
  });
  const controller = {
    integrationDetail: vi.fn(async () => detail({ entry: stuck, plan: null })),
    settleIntegration: vi.fn(async () =>
      detail({
        entry: {
          ...stuck,
          readiness: 'ready',
          blockers: [],
          next_action: { kind: 'none', label: '' },
        },
        plan: null,
      }),
    ),
    reviewInstallPlan: vi.fn(),
  };
  show('/settings/apps/item?id=plugin%3Akit', controller);
  expect(
    await screen.findByText("Row-Bot couldn't confirm your last change."),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  await waitFor(() =>
    expect(controller.settleIntegration).toHaveBeenCalledWith({
      item_id: 'plugin:kit',
    }),
  );
  await waitFor(() =>
    expect(
      screen.queryByText("Row-Bot couldn't confirm your last change."),
    ).not.toBeInTheDocument(),
  );
  expect(controller.reviewInstallPlan).not.toHaveBeenCalled();
});

it('an app that needs attention says why beside Fix (B349)', async () => {
  const reason =
    'Its tools changed since you set it up (6 new). Review them to keep using it.';
  const controller = {
    integrationDetail: vi.fn(async () =>
      detail({
        entry: entry({
          id: 'mcp:notion',
          name: 'Notion',
          installed: true,
          lifecycle: 'installed',
          readiness: 'attention',
          blockers: [
            {
              code: 'tools_changed',
              severity: 'blocking',
              message: reason,
              subject: '',
            },
          ],
          next_action: { kind: 'fix', label: 'Fix' },
        }),
        plan: null,
      }),
    ),
  };
  show('/settings/apps/item?id=mcp%3Anotion', controller);
  expect(await screen.findByRole('button', { name: 'Fix' })).toBeVisible();
  expect(screen.getByText(reason)).toBeVisible();
});

it('a package that cannot be read says so once, though its plan says it too', async () => {
  const reason =
    "Row-Bot can't read this package's plugin.json. Remove the package, then add it again.";
  show('/settings/apps/item?id=plugin%3Abroken-kit', {
    integrationDetail: vi.fn(async () =>
      detail({
        entry: entry({
          id: 'plugin:broken-kit',
          name: 'broken-kit',
          installed: true,
          lifecycle: 'installed',
          readiness: 'attention',
          blockers: [
            {
              code: 'package_unreadable',
              severity: 'blocking',
              message: reason,
              subject: '',
            },
          ],
          next_action: { kind: 'fix', label: 'Fix' },
        }),
        plan: plan({ supported: false, unsupported_reason: reason }),
      }),
    ),
  });
  expect(await screen.findAllByText(reason)).toHaveLength(1);
});

it('after an abandoned sign-in, Retry leads back to one clear way to finish connecting (B338)', async () => {
  const blocker = (code: string) => ({
    code,
    severity: 'blocking' as const,
    message: '',
    subject: '',
  });
  const installed = {
    id: 'mcp:sentry',
    name: 'Sentry',
    installed: true,
    lifecycle: 'installed' as const,
  };
  const stuck = entry({
    ...installed,
    readiness: 'attention',
    blockers: [
      blocker('configuration_recovery'),
      blocker('tools_not_accepted'),
    ],
    next_action: { kind: 'retry', label: 'Retry' },
  });
  const ready = plan({
    item_id: 'mcp:sentry',
    name: 'Sentry',
    intent: 'fix',
    next_action: { kind: 'continue_setup', label: 'Continue setup' },
  });
  const controller = {
    integrationDetail: vi.fn(async () => detail({ entry: stuck, plan: ready })),
    settleIntegration: vi
      .fn()
      // A sign-in still inside its five minutes: Retry says it is still finishing.
      .mockResolvedValueOnce(detail({ entry: stuck, plan: ready }))
      .mockResolvedValue(
        detail({
          entry: entry({
            ...installed,
            readiness: 'needs_setup',
            blockers: [
              {
                ...blocker('tools_not_accepted'),
                message: 'Test the connection and accept its tools.',
              },
            ],
            next_action: { kind: 'continue_setup', label: 'Continue setup' },
          }),
          plan: ready,
        }),
      ),
    reviewInstallPlan: vi.fn(async () => ready),
  };
  show('/settings/apps/item?id=mcp%3Asentry', controller);
  expect(
    await screen.findByText("Row-Bot couldn't confirm your last change."),
  ).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Continue setup' }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(
    await screen.findByText(
      "Row-Bot still can't confirm it. Set Sentry up again to clear this.",
    ),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  const next = await screen.findByRole('button', { name: 'Continue setup' });
  expect(screen.queryByText(/confirm your last change/i)).toBeNull();
  expect(
    // What is left, in words (G33).
    screen.getByText(
      'Setup isn’t finished yet. Test the connection and accept its tools. Anything already done is kept.',
    ),
  ).toBeVisible();
  expect(screen.getByText('Finish setup')).toBeVisible();
  expect(document.body).not.toHaveTextContent(
    /configuration_recovery|tools_not_accepted/,
  );
  fireEvent.click(next);
  await waitFor(() =>
    expect(controller.reviewInstallPlan).toHaveBeenCalledWith(
      expect.objectContaining({ item_id: 'mcp:sentry' }),
    ),
  );
});

it('on another device the setup takes the pasted address and carries on (F27)', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const planId = 'f2f2f2f2-0000-4000-8000-000000000027';
  const waiting = (signIn: Partial<PlanStep['sign_in']> = {}) =>
    plan({
      plan_id: planId,
      state: 'paused',
      pause: 'sign_in',
      current_step: 'sign_in',
      steps: [
        step('consent', 'done'),
        step('sign_in', 'waiting', {
          sign_in: {
            method: 'oauth_dcr',
            authorization_url: 'https://auth.example.test/authorize',
            delivery: 'paste',
            expires_in: 280,
            ...signIn,
          },
        }),
        step('access', 'pending'),
        step('enable', 'pending'),
      ],
    });
  const signedIn = plan({
    ...waiting(),
    pause: 'resume',
    steps: [
      step('consent', 'done'),
      step('sign_in', 'waiting'),
      step('access', 'pending'),
      step('enable', 'pending'),
    ],
  });
  const accepted = waiting({ received: true });
  const controller = {
    integrationDetail: vi.fn(async () => detail({ plan: waiting() })),
    reviewInstallPlan: vi.fn(async () => waiting()),
    installPlan: vi
      .fn()
      .mockResolvedValueOnce(waiting())
      .mockResolvedValue(signedIn),
    finishInstallPlanSignIn: vi
      .fn()
      .mockRejectedValueOnce(
        Object.assign(new Error('other'), {
          code: 'mcp_auth_address_other',
          status: 409,
        }),
      )
      .mockResolvedValue(accepted),
    continueInstallPlan: vi.fn(async () =>
      plan({ ...signedIn, pause: 'access' }),
    ),
  };
  const { platform } = show(
    '/settings/apps/item?id=mcp%3Acurated%3Anotion',
    controller,
  );
  const field = await screen.findByLabelText('Paste that address here');
  expect(platform.openExternal).not.toHaveBeenCalled(); // The steps come first.
  const address =
    'http://127.0.0.1/api/v1/settings/mcp/auth/callback?code=c&state=s';
  fireEvent.change(field, { target: { value: address } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'That address is from a different sign-in.',
  );
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  expect(
    await screen.findByText('Finishing signing in to Notion…'),
  ).toBeVisible();
  expect(controller.finishInstallPlanSignIn).toHaveBeenLastCalledWith(planId, {
    address,
  });
  await act(() => vi.advanceTimersByTimeAsync(1600));
  await waitFor(() =>
    expect(controller.continueInstallPlan).toHaveBeenCalledWith(planId, {}),
  );
});

it('a setup whose sign-in ran out of time says so and offers to try again (B338)', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const waiting = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000338',
    state: 'paused',
    pause: 'sign_in',
    current_step: 'sign_in',
    steps: [
      step('consent', 'done'),
      step('sign_in', 'waiting', {
        sign_in: {
          method: 'oauth_dcr',
          authorization_url: 'https://auth.example.test/authorize',
        },
      }),
      step('access', 'pending'),
      step('enable', 'pending'),
    ],
  });
  const expired = plan({
    ...waiting,
    state: 'expired',
    pause: null,
    message:
      "The sign-in wasn't finished in time. Anything already done is kept.",
    steps: [
      step('consent', 'done'),
      step('sign_in', 'failed', { message: 'Not finished in time.' }),
      step('access', 'pending'),
      step('enable', 'pending'),
    ],
  });
  const controller = {
    integrationDetail: vi.fn(async () => detail({ plan: waiting })),
    reviewInstallPlan: vi
      .fn()
      .mockResolvedValueOnce(waiting)
      .mockResolvedValue(plan()),
    installPlan: vi.fn(async () => expired),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  expect(
    await screen.findByText(/Finish signing in to Notion in your browser/),
  ).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(800));
  expect(
    await screen.findByText(
      "The sign-in wasn't finished in time. Anything already done is kept.",
    ),
  ).toBeVisible();
  expect(screen.getByText('Not finished in time.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(
    await screen.findByRole('dialog', { name: 'Connect Notion' }),
  ).toBeVisible();
});

it('offers the presets to an app that overlaps Row-Bot, with a one-line note', async () => {
  const onAllow = vi.fn();
  render(
    <AccessSheet
      open
      change={false}
      name="Notion"
      busy={false}
      onCancel={() => undefined}
      onAllow={onAllow}
      access={{
        preset: 'ask',
        note: 'Row-Bot also has its own Documents tools.',
        tools_digest: digest,
        tools: [
          {
            name: 'search',
            title: 'Search',
            effect: 'read_only',
            state: 'use',
          },
          {
            name: 'delete_page',
            title: 'Delete page',
            effect: 'mutation',
            state: 'ask',
            always_asks: true,
          },
        ],
      }}
    />,
  );
  const dialog = await screen.findByRole('dialog', {
    name: "Here's what Notion can do",
  });
  expect(within(dialog).getAllByRole('radio')).toHaveLength(3);
  expect(
    within(dialog).getByText('Row-Bot also has its own Documents tools.'),
  ).toBeVisible();
  fireEvent.click(within(dialog).getByRole('radio', { name: /Full access/ }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Allow' }));
  expect(onAllow).toHaveBeenCalledWith({
    preset: 'full',
    tools_digest: digest,
    overrides: {},
  });
});

it('turns a hosted broker on only after its disclosure, and off at once', async () => {
  const off = {
    id: 'composio',
    kinds: ['mcp'],
    label: 'Composio',
    access: 'public',
    eligibility: 'explicit_only',
    network: 'none',
    enabled: false,
    message: 'A separate hosted service.',
    catalog: null,
    opt_in: {
      on: false,
      disclosure:
        'Composio is a separate company and service, with its own account.',
      links: [{ label: 'Privacy policy', url: 'https://composio.dev/privacy' }],
    },
  };
  const on = {
    ...off,
    eligibility: 'eligible',
    enabled: true,
    opt_in: { ...off.opt_in, on: true },
  };
  const controller = {
    integrationSources: vi.fn(async () => ({
      schema_version: 1,
      items: [off],
    })),
    catalogSchedule: vi.fn(async () => null),
    appViewSettings: vi.fn(async () => ({ enabled: true, apps: {} })),
    mcpPolicy: vi.fn(async () => null),
    setIntegrationSourceOptIn: vi
      .fn()
      .mockResolvedValueOnce(on)
      .mockResolvedValueOnce(off),
  };
  show('/settings/apps?view=advanced', controller);
  expect(
    await screen.findByText('Off · a separate service with its own account', {
      exact: false,
    }),
  ).toBeVisible();
  const use = await screen.findByRole('switch', { name: 'Use Composio' });
  fireEvent.click(use);
  const before = screen.getByRole('region', {
    name: 'Before you use Composio',
  });
  expect(before).toHaveTextContent('separate company');
  expect(
    within(before).getByRole('link', { name: 'Privacy policy' }),
  ).toHaveAttribute('href', 'https://composio.dev/privacy');
  expect(controller.setIntegrationSourceOptIn).not.toHaveBeenCalled();
  fireEvent.click(
    within(before).getByRole('button', { name: 'Turn on Composio' }),
  );
  await waitFor(() =>
    expect(controller.setIntegrationSourceOptIn).toHaveBeenCalledWith(
      'composio',
      true,
    ),
  );
  await waitFor(() => expect(use).toBeChecked());
  expect(
    screen.queryByRole('region', { name: 'Before you use Composio' }),
  ).toBeNull();
  fireEvent.click(use);
  await waitFor(() =>
    expect(controller.setIntegrationSourceOptIn).toHaveBeenLastCalledWith(
      'composio',
      false,
    ),
  );
  await waitFor(() => expect(use).not.toBeChecked());
});

it('stops every app at once from Advanced with the reviewed policy command', async () => {
  const page = {
    schema_version: 1,
    revision: revision,
    server_id: null,
    availability: 'available',
    global_enabled: true,
    server_enabled: null,
    resources_enabled: null,
    prompts_enabled: null,
    items: [],
    total: 0,
    next_cursor: null,
  };
  const controller = {
    integrationSources: vi.fn(async () => ({ schema_version: 1, items: [] })),
    catalogSchedule: vi.fn(async () => null),
    appViewSettings: vi.fn(async () => ({ enabled: true, apps: {} })),
    mcpPolicy: vi
      .fn()
      .mockResolvedValueOnce(page)
      .mockResolvedValue({ ...page, global_enabled: false }),
    reviewMcpPolicy: vi.fn(async () => ({ nonce: 'n' })),
    executeMcpConfiguration: vi.fn(async () => ({ status: 'completed' })),
  };
  show('/settings/apps?view=advanced', controller);
  const use = await screen.findByRole('switch', { name: 'Use apps' });
  await waitFor(() => expect(use).toBeChecked());
  fireEvent.click(use);
  await waitFor(() =>
    expect(controller.reviewMcpPolicy).toHaveBeenCalledWith({
      configuration_revision: revision,
      intent: { operation: 'global_enabled', enabled: false },
    }),
  );
  expect(controller.executeMcpConfiguration).toHaveBeenCalledWith(
    expect.objectContaining({ type: 'mcp.configuration.control' }),
    { nonce: 'n' },
  );
  await waitFor(() => expect(use).not.toBeChecked());
});

it('lists catalogs with something to do, and the rest in one line', async () => {
  const source = (
    id: string,
    label: string,
    network: string,
    catalog: unknown,
  ) => ({
    id,
    kinds: ['mcp'],
    label,
    access: 'snapshot',
    eligibility: 'eligible',
    network,
    enabled: true,
    message: '',
    catalog,
  });
  show('/settings/apps?view=advanced', {
    integrationSources: vi.fn(async () => ({
      schema_version: 1,
      items: [
        source('registry', 'Official MCP Registry', 'explicit', {
          state: 'never',
          updated_at: null,
          entries: null,
        }),
        source('builtin', 'Built in', 'none', null),
        source('examples-free', 'Vendor recommendations', 'none', null),
        {
          ...source('native', 'Row-Bot marketplace', 'explicit', {
            state: 'failed',
            updated_at: null,
            entries: null,
          }),
          kinds: ['plugin'],
        },
      ],
    })),
    catalogSchedule: vi.fn(async () => null),
    appViewSettings: vi.fn(async () => ({ enabled: true, apps: {} })),
  });
  expect(
    await screen.findByRole('button', { name: 'Update Official MCP Registry' }),
  ).toBeVisible();
  expect(
    screen.getByText("Plugins · Couldn't update. The last copy is still used."),
  ).toBeVisible();
  expect(
    screen.getByText(
      'Also included with Row-Bot: Built in, Vendor recommendations.',
    ),
  ).toBeVisible();
  expect(screen.queryByText('Built in', { selector: 'strong' })).toBeNull();
});

it('is one Use apps switch: on turns on the apps and their use in chats, off only stops the apps', async () => {
  const page = {
    schema_version: 1,
    revision: revision,
    server_id: null,
    availability: 'available',
    global_enabled: true,
    server_enabled: null,
    resources_enabled: null,
    prompts_enabled: null,
    items: [],
    total: 0,
    next_cursor: null,
  };
  const chats = {
    schema_version: 1,
    resource_revision: 'c'.repeat(64),
    availability: 'available',
    saved_enabled: false,
    effective_enabled: false,
    registered: true,
  };
  const controller = {
    integrationSources: vi.fn(async () => ({ schema_version: 1, items: [] })),
    catalogSchedule: vi.fn(async () => null),
    appViewSettings: vi.fn(async () => ({ enabled: true, apps: {} })),
    mcpPolicy: vi.fn(async () => page),
    mcpChat: vi
      .fn()
      .mockResolvedValueOnce(chats)
      .mockResolvedValue({ ...chats, saved_enabled: true }),
    reviewMcpPolicy: vi.fn(async () => ({ nonce: 'n' })),
    executeMcpConfiguration: vi.fn(async () => ({ status: 'completed' })),
    reviewMcpChat: vi.fn(async () => ({ nonce: 'c' })),
    executeMcpChat: vi.fn(async () => ({ status: 'completed' })),
  };
  show('/settings/apps?view=advanced', controller);
  // Apps run, but chats can't use them: that is off, as one switch says.
  const use = await screen.findByRole('switch', { name: 'Use apps' });
  await waitFor(() => expect(controller.mcpChat).toHaveBeenCalled());
  expect(use).not.toBeChecked();
  expect(screen.queryByRole('switch', { name: /in chats/ })).toBeNull();
  fireEvent.click(use);
  await waitFor(() =>
    expect(controller.reviewMcpChat).toHaveBeenCalledWith({
      resource_revision: 'c'.repeat(64),
      enabled: true,
    }),
  );
  expect(controller.executeMcpChat).toHaveBeenCalledWith(
    expect.objectContaining({ type: 'mcp.facade.control' }),
    { nonce: 'c' },
  );
  expect(controller.reviewMcpPolicy).not.toHaveBeenCalled(); // Apps were already on.
  await waitFor(() => expect(use).toBeChecked());
  // Off stops every app; what chats may use stays as it is for the next time.
  fireEvent.click(use);
  await waitFor(() =>
    expect(controller.reviewMcpPolicy).toHaveBeenCalledWith({
      configuration_revision: revision,
      intent: { operation: 'global_enabled', enabled: false },
    }),
  );
  expect(controller.reviewMcpChat).toHaveBeenCalledOnce();
});

it('a required choice with nothing chosen says so instead of showing an option it would not send', async () => {
  const region = {
    key: 'region',
    label: 'Region',
    description: '',
    secret: false,
    required: true,
    target: 'header' as const,
    name: 'X-Region',
    template: '',
    default: '',
    choices: ['eu', 'us'],
    help_url: '',
    format: 'string' as const,
  };
  const waiting = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000009',
    state: 'paused',
    pause: 'inputs',
    current_step: 'inputs',
    steps: [
      step('consent', 'done'),
      step('inputs', 'waiting', { inputs: [region] }),
    ],
  });
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', {
    integrationDetail: vi.fn(async () => detail({ plan: waiting })),
    reviewInstallPlan: vi.fn(async () => waiting),
  });
  const select = await screen.findByLabelText('Region');
  expect(select).toHaveValue('');
  expect(
    within(select).getByRole('option', { name: 'Choose…' }),
  ).toBeDisabled();
});

it('changes settings after setup: Yes/No, a saved key never shown, and Stop beside the primary button', async () => {
  const input = (
    fields: Partial<PlanInput> & Pick<PlanInput, 'key' | 'label' | 'name'>,
  ): PlanInput => ({
    description: '',
    required: true,
    target: 'header' as const,
    template: '',
    choices: [],
    help_url: '',
    format: 'string' as const,
    secret: false,
    default: '',
    ...fields,
  });
  const settings = [
    input({
      key: 'token',
      label: 'Personal access token',
      name: 'Authorization',
      secret: true,
      saved: true,
    }),
    input({
      key: 'read_only',
      label: 'Read only',
      name: 'X-MCP-Readonly',
      default: 'true',
      choices: ['true', 'false'],
      format: 'boolean',
    }),
    input({
      key: 'region',
      label: 'Where your account is',
      name: 'region',
      default: 'api.eu',
      choices: ['api', 'api.eu'],
      choice_labels: ['US / global', 'EU'],
    }),
  ];
  const ready = entry({
    id: 'mcp:github',
    name: 'GitHub',
    installed: true,
    lifecycle: 'installed',
    readiness: 'ready',
    next_action: { kind: 'try', label: 'Try it' },
  });
  const review = plan({
    intent: 'settings',
    item_id: 'mcp:github',
    steps: [step('consent', 'pending'), step('inputs', 'pending')],
  });
  const running = plan({
    ...review,
    plan_id: 'b1b1b1b1-0000-4000-8000-00000000000a',
    state: 'running',
  });
  const { controller } = show('/settings/apps/item?id=mcp%3Agithub', {
    integrationDetail: vi.fn(async () =>
      detail({
        entry: ready,
        plan: null,
        about: {
          ...detail().about,
          saved_key: true,
          signs_in: false,
          settings,
        },
      }),
    ),
    reviewInstallPlan: vi.fn(async () => review),
    startInstallPlan: vi.fn(async () => running),
    installPlan: vi.fn(() => new Promise(() => {})),
  });
  const section = (
    await screen.findByRole('heading', { name: 'Settings' })
  ).closest('section') as HTMLElement;
  expect(within(section).getByText('Yes')).toBeVisible();
  expect(
    within(section).getByText('Saved in your system keychain'),
  ).toBeVisible();
  expect(within(section).queryByText('true')).toBeNull();
  expect(within(section).getByText('EU')).toBeVisible();
  fireEvent.click(
    within(section).getByRole('button', { name: 'Change settings' }),
  );
  const dialog = await screen.findByRole('dialog', {
    name: 'Settings for GitHub',
  });
  const token = within(dialog).getByLabelText(
    /^Personal access token \(optional\)/,
  );
  expect(token).toHaveValue('');
  expect(token).not.toBeRequired();
  fireEvent.change(within(dialog).getByLabelText('Read only'), {
    target: { value: 'false' },
  });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Save' }));
  await waitFor(() =>
    expect(controller.startInstallPlan).toHaveBeenCalledWith(
      expect.objectContaining({
        intent: 'settings',
        inputs: { token: '', read_only: 'false', region: 'api.eu' },
      }),
    ),
  );
  // No access choice is sent at all: the request's own check refuses an undefined field.
  const [body] = vi.mocked(controller.startInstallPlan).mock.calls[0];
  expect(Object.values(body).includes(undefined)).toBe(false);
});

it('puts Stop in the same row as what the plan waits for', async () => {
  const waiting = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-00000000000b',
    state: 'paused',
    pause: 'resume',
    current_step: 'enable',
    steps: [step('consent', 'done'), step('enable', 'waiting')],
  });
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', {
    integrationDetail: vi.fn(async () => detail({ plan: waiting })),
    reviewInstallPlan: vi.fn(async () => waiting),
  });
  const primary = await screen.findByRole('button', { name: 'Continue' });
  expect(
    within(primary.parentElement as HTMLElement).getByRole('button', {
      name: 'Stop',
    }),
  ).toBeVisible();
});

const KEEPS =
  'Keeps the access you gave it: 5 of 5 actions on, 1 that makes changes without asking.';

it.each([
  ['fix', 'Sign in again'],
  ['sign_in', 'Sign in again'],
])(
  'says which access an app keeps instead of asking for it again: %s',
  async (intent, label) => {
    const kept = plan({
      intent: intent as InstallPlan['intent'],
      item_id: 'mcp:notion',
      steps: [
        step('consent', 'pending'),
        step('sign_in', 'pending'),
        step('access', 'pending', {
          access: {
            preset: 'custom' as never,
            tools: [],
            tools_digest: '',
            note: '',
            keeps: KEEPS,
          },
        }),
        step('enable', 'pending'),
      ],
    });
    const signedOut = entry({
      id: 'mcp:notion',
      installed: true,
      lifecycle: 'installed',
      readiness: 'needs_sign_in',
      next_action: { kind: 'sign_in', label },
    });
    const { controller } = show('/settings/apps/item?id=mcp%3Anotion', {
      integrationDetail: vi.fn(async () =>
        detail({ entry: signedOut, plan: kept }),
      ),
      reviewInstallPlan: vi.fn(async () => kept),
      startInstallPlan: vi.fn(async () => plan({ state: 'running' })),
      installPlan: vi.fn(async () => plan({ state: 'running' })),
    });
    fireEvent.click(await screen.findByRole('button', { name: label }));
    const sheet = await screen.findByRole('dialog');
    expect(within(sheet).getByText(KEEPS)).toBeVisible();
    expect(within(sheet).queryByRole('radio')).toBeNull();
    expect(within(sheet).queryByText(/you choose what it can do/)).toBeNull();
    fireEvent.click(within(sheet).getAllByRole('button').at(-1) as HTMLElement);
    await waitFor(() => expect(controller.startInstallPlan).toHaveBeenCalled());
    const [sent] = vi.mocked(controller.startInstallPlan!).mock.calls[0];
    expect(sent).not.toHaveProperty('preset');
  },
);

it('starts the fix at once when opened from Needs you, and only once', async () => {
  const signedOut = entry({
    id: 'mcp:notion',
    installed: true,
    lifecycle: 'installed',
    readiness: 'needs_sign_in',
    next_action: { kind: 'sign_in', label: 'Sign in again' },
  });
  const fix = plan({ intent: 'fix', item_id: 'mcp:notion' });
  const { controller } = show('/settings/apps/item?id=mcp%3Anotion&fix=1', {
    integrationDetail: vi.fn(async () =>
      detail({ entry: signedOut, plan: fix }),
    ),
    reviewInstallPlan: vi.fn(async () => fix),
  });
  expect(
    await screen.findByRole('dialog', { name: 'Sign in again' }),
  ).toBeVisible();
  expect(controller.reviewInstallPlan).toHaveBeenCalledOnce();
  await waitFor(() =>
    expect(screen.getByLabelText('Location')).not.toHaveTextContent('fix=1'),
  );
});

it('a link to Find or add skills lands on the search of the skills', async () => {
  show('/settings/skills', { integrationItems: vi.fn(async () => page([])) });
  expect(
    (await screen.findByRole('searchbox', { name: 'Search skills' })).closest(
      '[data-setting-anchor]',
    ),
  ).toHaveAttribute('data-setting-anchor', 'skill-library');
});

it('lists two skills for one app by their own names, never twice as the app', async () => {
  const github = {
    id: 'github',
    name: 'GitHub',
    publisher: 'GitHub',
    category: 'developer' as const,
    icon: 'si:github',
    verified: true,
    featured_rank: 1,
  };
  const skill = (id: string, name: string, description: string) =>
    entry({
      id: `skill:${id}`,
      kind: 'skill',
      name,
      description,
      app: github,
      method: '',
      publisher: 'OpenAI',
      next_action: { kind: 'add', label: 'Add' },
    });
  show('/settings/skills', {
    integrationItems: vi.fn(async (options: { scope?: string }) =>
      page(
        options.scope === 'installed'
          ? []
          : [
              skill('fix-ci', 'Fix failing CI', 'Reads failing checks.'),
              skill('pr-writer', 'PR writer', 'Writes the description.'),
            ],
      ),
    ),
  });
  expect(
    await screen.findByRole('link', { name: /^Fix failing CI/ }),
  ).toBeVisible();
  expect(screen.getByRole('link', { name: /^PR writer/ })).toBeVisible();
  expect(screen.getByText('Reads failing checks.')).toBeVisible();
  expect(screen.queryByRole('link', { name: /^GitHub/ })).toBeNull();
});

it('folds ready built-in skills into one row after your own, and keeps one needing attention in view', async () => {
  const mineSkill = (id: string, name: string, fields = {}) =>
    entry({
      id: `skill:${id}`,
      kind: 'skill',
      name,
      method: '',
      installed: true,
      enabled: true,
      lifecycle: 'installed',
      readiness: 'ready',
      next_action: { kind: 'none', label: '' },
      ...fields,
    });
  show('/settings/skills', {
    integrationItems: vi.fn(async (options: { scope?: string }) =>
      page(
        options.scope === 'installed'
          ? [
              mineSkill('weekly', 'Weekly review', { source: 'user' }),
              mineSkill('pdf', 'PDF', { source: 'builtin' }),
              mineSkill('docx', 'Word documents', { source: 'bundled' }),
              mineSkill('xlsx', 'Spreadsheets', {
                source: 'builtin',
                readiness: 'needs_setup',
              }),
            ]
          : [],
      ),
    ),
  });
  const yours = await screen.findByRole('region', { name: 'Your skills' });
  expect(
    within(yours).getByRole('link', { name: /^Weekly review/ }),
  ).toBeVisible();
  // One needing setup stays among yours; the ready built-ins fold away.
  expect(
    within(yours).getByRole('link', { name: /^Spreadsheets/ }),
  ).toBeVisible();
  expect(within(yours).queryByRole('link', { name: /^PDF/ })).toBeNull();
  const fold = screen.getByText('2 built-in skills').closest('details')!;
  expect(fold).not.toHaveAttribute('open');
  expect(within(fold).getByRole('link', { name: /^PDF/ })).toBeInTheDocument();
  expect(
    within(fold).getByRole('link', { name: /^Word documents/ }),
  ).toBeInTheDocument();
});

it('has its filters on the Skills page before anything is typed, with your skills still there', async () => {
  const yours = entry({
    id: 'skill:weekly',
    kind: 'skill',
    name: 'Weekly review',
    source: 'user',
    app: null,
    installed: true,
    lifecycle: 'installed',
    readiness: 'ready',
    next_action: { kind: 'none', label: '' },
  });
  const integrationItems = vi.fn(async (options: { scope?: string }) =>
    page(options.scope === 'installed' ? [yours] : []),
  );
  show('/settings/skills', { integrationItems });
  await screen.findByRole('region', { name: 'Your skills' });
  const filters = screen.getByRole('group', { name: 'Filters' });
  fireEvent.click(within(filters).getByRole('button', { name: 'No sign-in' }));
  await waitFor(() =>
    expect(integrationItems).toHaveBeenLastCalledWith(
      expect.objectContaining({
        scope: 'catalog',
        kind: 'skill',
        no_sign_in: 'true',
      }),
      expect.anything(),
    ),
  );
  expect(
    await screen.findByText('Nothing matches these filters'),
  ).toBeVisible();
  expect(screen.getByRole('region', { name: 'Your skills' })).toBeVisible();
});

it('opens a built-in account as its app, signed in, with no Built in chip', async () => {
  const account = entry({
    id: 'builtin:account:github',
    kind: 'builtin',
    name: 'GitHub account',
    description: 'Lets Row-Bot work with GitHub for skills and Developer.',
    app: {
      id: 'github',
      name: 'GitHub',
      publisher: 'GitHub',
      category: 'developer',
      icon: 'si:github',
      verified: true,
      featured_rank: 1,
    },
    source: 'builtin',
    method: 'built_in',
    publisher: 'Row-Bot',
    installed: true,
    enabled: true,
    lifecycle: 'installed',
    readiness: 'ready',
    account_label: 'octocat',
    next_action: { kind: 'none', label: '' },
  });
  show('/settings/apps/item?id=builtin%3Aaccount%3Agithub', {
    integrationDetail: vi.fn(async () =>
      detail({ entry: account, plan: null }),
    ),
  });
  expect(await screen.findByRole('heading', { name: 'GitHub' })).toBeVisible();
  expect(screen.queryByText('Built in')).toBeNull();
  expect(
    screen.getByText('Lets Row-Bot work with GitHub for skills and Developer.'),
  ).toBeVisible();
  expect(
    screen.getByText(
      'Part of Row-Bot: it works through your GitHub sign-in, the GitHub CLI or a token.',
    ),
  ).toBeVisible();
  // An account says whether you're signed in: "Ready" would say neither.
  expect(screen.getByText('Signed in as octocat')).toBeVisible();
  expect(screen.queryByText('Ready')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Try it' })).toBeNull();
});

it.each([
  [false, 'ready', false, 'Not signed in'],
  [true, 'ready', false, 'Signed in'],
  [true, 'ready', true, 'Not checked yet'],
  [true, 'needs_setup', true, 'Not checked yet'],
  [true, 'needs_sign_in', false, 'Sign-in expired'],
] as const)(
  'an account’s page uses its settings’ words: installed %s, %s, unchecked %s reads %s',
  async (installed, readiness, account_unchecked, words) => {
    const google = entry({
      id: 'builtin:account:google',
      kind: 'builtin',
      name: 'Google account',
      description: 'Gmail, Calendar, Drive, Docs, Sheets and Tasks.',
      app: {
        id: 'google',
        name: 'Google',
        publisher: 'Google',
        category: 'productivity',
        icon: 'si:google',
        verified: true,
        featured_rank: 1,
      },
      source: 'builtin',
      method: 'built_in',
      publisher: 'Row-Bot',
      installed,
      enabled: installed,
      lifecycle: installed ? 'installed' : 'available',
      readiness,
      account_unchecked,
      next_action: { kind: 'none', label: '' },
    });
    show('/settings/apps/item?id=builtin%3Aaccount%3Agoogle', {
      integrationDetail: vi.fn(async () =>
        detail({ entry: google, plan: null }),
      ),
    });
    expect(
      await screen.findByRole('heading', { name: 'Google' }),
    ).toBeVisible();
    expect(screen.getByText(words, { exact: true })).toBeVisible();
    expect(screen.queryByText('Sign in needed')).toBeNull();
    expect(screen.queryByText('Ready')).toBeNull();
  },
);

it('says an Outlook account works through Row-Bot’s Microsoft app or the person’s own, never a key (U8, O1)', async () => {
  const outlook = entry({
    id: 'builtin:account:microsoft',
    kind: 'builtin',
    name: 'Outlook account',
    description: 'Outlook mail and calendar through your Microsoft sign-in.',
    app: {
      id: 'outlook',
      name: 'Outlook',
      publisher: 'Microsoft',
      category: 'productivity',
      icon: 'si:microsoftoutlook',
      verified: true,
      featured_rank: 7,
    },
    source: 'builtin',
    method: 'built_in',
    publisher: 'Row-Bot',
    installed: true,
    enabled: true,
    lifecycle: 'installed',
    readiness: 'ready',
    next_action: { kind: 'none', label: '' },
  });
  show('/settings/apps/item?id=builtin%3Aaccount%3Amicrosoft', {
    integrationDetail: vi.fn(async () =>
      detail({ entry: outlook, plan: null }),
    ),
  });
  expect(
    await screen.findByText(
      "Part of Row-Bot: it works through Row-Bot's Microsoft app, or your own if you'd rather register one.",
    ),
  ).toBeVisible();
  expect(screen.queryByText(/sign-in or key/)).toBeNull();
});

it('opens a built-in way not set up yet straight into its own settings, with no plan of its own, and Back to the library', async () => {
  const google = entry({
    id: 'builtin:account:google',
    kind: 'builtin',
    name: 'Google account',
    source: 'builtin',
    method: 'built_in',
    publisher: 'Row-Bot',
    next_action: { kind: 'set_up', label: 'Set up' },
  });
  const { controller } = show(
    '/settings/apps/item?id=builtin%3Aaccount%3Agoogle',
    {
      integrationDetail: vi.fn(async () =>
        detail({
          entry: google,
          plan: null,
          about: {
            ...detail().about,
            ways: [
              {
                id: 'builtin:account:google',
                name: 'Google account',
                method: 'built_in',
                verified: false,
                publisher: 'Row-Bot',
                supported: true,
                recommended: true,
              },
              {
                id: 'mcp:official:com.google/gmail@1.0.0',
                name: 'Gmail',
                method: 'hosted_sign_in',
                verified: true,
                publisher: 'Google',
                supported: false,
                recommended: false,
              },
            ],
          },
        }),
      ),
      reviewInstallPlan: vi.fn(),
    },
  );
  // Its page would hold only Overview and Set up: setup opens at once.
  expect(
    await screen.findByText('Editor for builtin:account:google'),
  ).toBeVisible();
  expect(screen.getByRole('link', { name: 'Back' })).toHaveAttribute(
    'href',
    '/settings/apps',
  );
  expect(controller.reviewInstallPlan).not.toHaveBeenCalled();
});

const githubApp = {
  id: 'github',
  name: 'GitHub',
  publisher: 'GitHub',
  category: 'developer' as const,
  icon: 'si:github',
  verified: true,
  featured_rank: 1,
};
const githubAccount = entry({
  id: 'builtin:account:github',
  kind: 'builtin',
  name: 'GitHub account',
  app: githubApp,
  source: 'builtin',
  method: 'built_in',
  publisher: 'Row-Bot',
  installed: true,
  enabled: true,
  lifecycle: 'installed',
  readiness: 'ready',
  next_action: { kind: 'none', label: '' },
});
const githubKey = entry({
  id: 'mcp:github',
  name: 'github',
  app: githubApp,
  method: 'api_key',
  installed: true,
  enabled: true,
  lifecycle: 'installed',
  readiness: 'needs_key',
  next_action: { kind: 'add_key', label: 'Add key' },
});
const fixCi = entry({
  id: 'skill:featured:openai-gh-fix-ci',
  kind: 'skill',
  name: 'Fix failing CI',
  description: 'Reads failing checks.',
  app: githubApp,
  method: '',
  publisher: 'OpenAI',
  next_action: { kind: 'add', label: 'Add' },
});

it('shows an app set up two ways as one card, and never lists it again below', async () => {
  show('/settings/apps', {
    integrationItems: vi.fn(async ({ scope }: { scope: string }) =>
      scope === 'installed'
        ? page([githubAccount, githubKey])
        : page([
            entry({
              id: 'mcp:curated:github-hosted',
              name: 'GitHub MCP',
              app: githubApp,
              method: 'api_key',
              verified: true,
            }),
            entry(),
          ]),
    ),
  });
  expect(
    await screen.findByText(/Apps let Row-Bot use a service for you/),
  ).toBeVisible();
  const yours = await screen.findByRole('region', { name: 'Your apps' });
  const cards = within(yours).getAllByRole('link');
  // One GitHub, saying both ways; the way that needs you opens.
  expect(cards).toHaveLength(1);
  expect(cards[0]).toHaveAccessibleName(
    /^GitHub.*API key.*GitHub account.*Key needed/,
  );
  expect(cards[0]).toHaveAttribute(
    'href',
    expect.stringContaining('id=mcp%3Agithub'),
  );
  await screen.findByRole('link', { name: /^Notion/ });
  expect(screen.getAllByRole('link', { name: /^GitHub/ })).toHaveLength(1);
});

it('finds an app you have by name once, without saying nothing matches', async () => {
  show('/settings/apps?q=github', {
    integrationItems: vi.fn(async ({ scope }: { scope: string }) =>
      page(
        scope === 'installed'
          ? [githubAccount]
          : [
              entry({
                id: 'mcp:curated:github-hosted',
                name: 'GitHub MCP',
                app: githubApp,
                method: 'api_key',
                verified: true,
              }),
            ],
      ),
    ),
  });
  const yours = await screen.findByRole('region', { name: 'Your apps' });
  expect(
    within(yours).getByRole('link', { name: /^GitHub.*GitHub account/ }),
  ).toBeVisible();
  await waitFor(() =>
    expect(screen.getAllByRole('link', { name: /^GitHub/ })).toHaveLength(1),
  );
  expect(screen.queryByText(/No apps match/)).toBeNull();
});

it('explains Skills against Apps in one line, and a skill card names the app it works with', async () => {
  show('/settings/skills', {
    integrationItems: vi.fn(async ({ scope }: { scope: string }) =>
      page(scope === 'installed' ? [] : [fixCi]),
    ),
  });
  expect(
    await screen.findByRole('link', {
      name: /^Fix failing CI.*Works with GitHub/,
    }),
  ).toBeVisible();
  expect(
    screen.getByText(/Skills teach Row-Bot how to do a task.*connect in Apps/),
  ).toBeVisible();
});

it('says on a skill whether the app it works with is connected, and opens that app', async () => {
  const items = vi.fn(
    async ({ scope, kind }: { scope: string; kind: string }) =>
      page(scope === 'installed' && kind === 'app' ? [githubAccount] : []),
  );
  show('/settings/skills/item?id=skill%3Afeatured%3Aopenai-gh-fix-ci', {
    integrationDetail: vi.fn(async () =>
      detail({
        entry: fixCi,
        plan: null,
        about: { ...detail().about, destination: '' },
      }),
    ),
    integrationItems: items,
  });
  expect(
    await screen.findByText('Works with GitHub, which is connected.'),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('link', { name: 'Open GitHub' }));
  await waitFor(() =>
    expect(screen.getByLabelText('Location')).toHaveTextContent(
      /^\/settings\/apps\/github$/,
    ),
  );
});

it('says when the app a skill works with is not connected yet', async () => {
  show('/settings/skills/item?id=skill%3Afeatured%3Aopenai-gh-fix-ci', {
    integrationDetail: vi.fn(async () => detail({ entry: fixCi, plan: null })),
    integrationItems: vi.fn(async () => page([])),
  });
  expect(
    await screen.findByText("Works with GitHub, which isn't connected yet."),
  ).toBeVisible();
  expect(screen.getByRole('link', { name: 'Connect GitHub' })).toHaveAttribute(
    'href',
    '/settings/apps/github',
  );
});

it("lists on an app's page the skills made for it, and which of its ways are yours", async () => {
  const value = detail({
    entry: githubAccount,
    plan: null,
    about: {
      ...detail().about,
      ways: [
        {
          id: 'mcp:github',
          name: 'GitHub MCP',
          method: 'api_key',
          verified: true,
          publisher: 'GitHub',
          supported: true,
          recommended: true,
        },
        {
          id: 'builtin:account:github',
          name: 'GitHub account',
          method: 'built_in',
          verified: false,
          publisher: 'Row-Bot',
          supported: true,
        },
      ],
    },
  });
  show('/settings/apps/item?id=builtin%3Aaccount%3Agithub', {
    integrationDetail: vi.fn(async () => value),
    integrationItems: vi.fn(
      async ({ scope, kind }: { scope: string; kind: string }) =>
        scope === 'installed'
          ? page(kind === 'app' ? [githubAccount, githubKey] : [])
          : page([
              fixCi,
              entry({
                id: 'skill:featured:notes',
                kind: 'skill',
                name: 'Meeting minutes',
                method: '',
              }),
            ]),
    ),
  });
  const skills = (
    await screen.findByRole('heading', { name: 'Skills for GitHub' })
  ).closest('section') as HTMLElement;
  expect(
    within(skills).getByRole('link', { name: /^Fix failing CI/ }),
  ).toHaveAttribute('href', expect.stringContaining('/settings/skills/item'));
  expect(within(skills).queryByRole('link', { name: /^Meeting/ })).toBeNull();
  fireEvent.click(screen.getByText('Other ways to connect'));
  const ways = screen
    .getByText('Other ways to connect')
    .closest('details') as HTMLElement;
  await waitFor(() =>
    expect(
      within(ways).getByRole('link', { name: /GitHub MCP.*Key needed/ }),
    ).toBeVisible(),
  );
  // This way is the page itself, so it isn't listed again.
  expect(within(ways).queryByText(/GitHub account/)).toBeNull();
});

it.each([
  ['this computer', 'this_computer', true],
  ['remote access or a paired phone', 'server', false],
] as const)(
  'an installed MCP server offers Try in a sandbox only on Row-Bot’s own computer: %s (X1)',
  async (_where, kind, offered) => {
    const installed = entry({
      id: 'mcp:abc',
      kind: 'mcp',
      installed: true,
      lifecycle: 'installed',
      readiness: 'ready',
    });
    show('/settings/apps/item?id=mcp%3Aabc', {
      getSnapshot: () => ({ handshake: { sandbox: false, place: { kind } } }),
      integrationDetail: vi.fn(async () =>
        detail({
          entry: installed,
          plan: null,
          about: { ...detail().about, actions: ['turn_off', 'remove'] },
        }),
      ),
    });
    fireEvent.pointerDown(
      await screen.findByRole('button', { name: 'More for Notion' }),
      { button: 0 },
    );
    await screen.findByRole('menuitem', { name: 'Remove…' });
    expect(
      screen.queryAllByRole('menuitem', { name: 'Try in a sandbox…' }),
    ).toHaveLength(offered ? 1 : 0);
  },
);

describe('what a sign-in was allowed', () => {
  const connected = (missing: string[], needed = true) =>
    detail({
      entry: entry({
        id: 'mcp:abc',
        kind: 'mcp',
        installed: true,
        lifecycle: 'installed',
        readiness: 'ready',
      }),
      plan: null,
      about: {
        ...detail().about,
        signed_in: true,
        access,
        permissions: {
          allowed: [{ name: 'agents', label: 'Agents' }],
          not_allowed: missing.map((label) => ({ name: label, label })),
          needed,
        },
      },
    });

  it('names what the service left out, and signs in again to ask for it', async () => {
    const start = vi.fn(async () =>
      plan({
        plan_id: 'b1b1b1b1-0000-4000-8000-000000000011',
        intent: 'sign_in',
        state: 'running',
      }),
    );
    const review = vi.fn(async () => plan({ intent: 'sign_in' }));
    show('/settings/apps/item?id=mcp%3Aabc', {
      integrationDetail: vi.fn(async () => connected(['Make speech'])),
      reviewInstallPlan: review,
      startInstallPlan: start,
      installPlan: vi.fn(() => new Promise(() => undefined)),
    });
    expect(await screen.findByText(/Not allowed: Make speech/)).toBeVisible();
    fireEvent.click(screen.getByText('Allowed when you signed in'));
    expect(screen.getByText('Agents')).toBeVisible();
    fireEvent.click(
      screen.getByRole('button', { name: 'Sign in again to allow more' }),
    );
    await waitFor(() => expect(start).toHaveBeenCalled());
    expect(review).toHaveBeenCalledWith(
      expect.objectContaining({ intent: 'sign_in' }),
    );
    // Nothing chosen for its tools is sent: what was accepted stays as it is.
    expect(start).toHaveBeenCalledWith(
      expect.not.objectContaining({ preset: expect.anything() }),
    );
  });

  it('asks for nothing when everything was allowed', async () => {
    show('/settings/apps/item?id=mcp%3Aabc', {
      integrationDetail: vi.fn(async () => connected([])),
    });
    expect(await screen.findByText('Allowed when you signed in')).toBeVisible();
    expect(screen.queryByText(/Not allowed/)).toBeNull();
    expect(screen.queryByRole('button', { name: /Sign in again/ })).toBeNull();
  });

  it.each([
    [true, 'warning'],
    [false, 'neutral'],
  ])(
    'warns only when the chosen access needs what is missing (%s)',
    async (needed, tone) => {
      show('/settings/apps/item?id=mcp%3Aabc', {
        integrationDetail: vi.fn(async () =>
          connected(['Pages write'], needed),
        ),
      });
      const line = await screen.findByText(/Not allowed: Pages write/);
      expect(line.closest('[data-tone]')).toHaveAttribute('data-tone', tone);
      expect(
        screen.getByRole('button', { name: 'Sign in again to allow more' }),
      ).toBeVisible();
    },
  );

  it('keeps a long list short, with all of it one click away', async () => {
    show('/settings/apps/item?id=mcp%3Aabc', {
      integrationDetail: vi.fn(async () =>
        connected(['One', 'Two', 'Three', 'Four', 'Five']),
      ),
    });
    expect(
      await screen.findByText(/Not allowed: One, Two, Three and 2 more/),
    ).toBeVisible();
    fireEvent.click(screen.getByText('Not allowed'));
    expect(screen.getByText('Five')).toBeVisible();
  });
});

it("setup says how far the check of an app's files is, and Stop ends it", async () => {
  const said = 'Checking its files before it starts (12,000 of 18,000)';
  const running = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000003',
    state: 'running',
    current_step: 'test',
    steps: [
      step('consent', 'done'),
      step('test', 'running', { message: said, can_stop: true }),
      step('access', 'pending'),
      step('enable', 'pending'),
    ],
    next_action: { kind: 'none', label: '' },
  });
  const controller = {
    integrationDetail: vi.fn(async () => detail({ plan: running })),
    installPlan: vi.fn(async () => running),
    reviewInstallPlan: vi.fn(async () => running),
    cancelInstallPlan: vi.fn(async () => ({
      ...running,
      state: 'cancelled' as const,
      message: 'Stopped. Anything already done is kept.',
      steps: running.steps.map((item) => ({
        ...item,
        message: '',
        can_stop: false,
      })),
    })),
  };
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', controller);
  expect(await screen.findByText(said)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
  expect(
    await screen.findByText('Stopped. Anything already done is kept.'),
  ).toBeVisible();
  expect(controller.cancelInstallPlan).toHaveBeenCalledWith(running.plan_id);
  expect(screen.queryByText(said)).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
});

it('a step that ends by itself in a moment offers no Stop', async () => {
  const running = plan({
    plan_id: 'b1b1b1b1-0000-4000-8000-000000000004',
    state: 'running',
    current_step: 'access',
    steps: [step('consent', 'done'), step('access', 'running')],
    next_action: { kind: 'none', label: '' },
  });
  show('/settings/apps/item?id=mcp%3Acurated%3Anotion', {
    integrationDetail: vi.fn(async () => detail({ plan: running })),
    installPlan: vi.fn(async () => running),
    reviewInstallPlan: vi.fn(async () => running),
  });
  expect(await screen.findByText('Step access')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
});

describe("an app Row-Bot is starting, whose files it's checking", () => {
  const starting = (done: string) =>
    entry({
      id: 'mcp:notion',
      installed: true,
      lifecycle: 'installed',
      readiness: 'working',
      blockers: [
        {
          code: 'checking_files',
          severity: 'blocking',
          message: `Checking its files before it starts (${done} of 18,000)`,
          subject: '',
        },
      ],
      next_action: { kind: 'none', label: '' },
    });
  const settled = (fields: Partial<IntegrationEntry>) =>
    detail({
      entry: entry({
        id: 'mcp:notion',
        installed: true,
        lifecycle: 'installed',
        ...fields,
      }),
      plan: null,
    });

  it('shows how far it is on its page, kept up to date until it is ready', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const integrationDetail = vi
      .fn(async () =>
        settled({
          readiness: 'ready',
          next_action: { kind: 'try', label: 'Try it' },
        }),
      )
      .mockResolvedValueOnce(detail({ entry: starting('4,000'), plan: null }))
      .mockResolvedValueOnce(detail({ entry: starting('12,000'), plan: null }));
    show('/settings/apps/item?id=mcp%3Anotion', { integrationDetail });
    expect(await screen.findByText(/4,000 of 18,000/)).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(await screen.findByText(/12,000 of 18,000/)).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(await screen.findByRole('button', { name: 'Try it' })).toBeVisible();
    expect(screen.queryByText(/Checking its files/)).not.toBeInTheDocument();
    const reads = integrationDetail.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(5000));
    expect(integrationDetail.mock.calls.length).toBe(reads);
  });

  it('stops it, says so, and offers to try again', async () => {
    const stopIntegration = vi.fn(async () =>
      settled({
        readiness: 'attention',
        blockers: [
          {
            code: 'start_stopped',
            severity: 'blocking',
            message: 'You stopped it before it started.',
            subject: '',
          },
        ],
        next_action: { kind: 'fix', label: 'Try again' },
      }),
    );
    show('/settings/apps/item?id=mcp%3Anotion', {
      integrationDetail: vi.fn(async () =>
        detail({ entry: starting('4,000'), plan: null }),
      ),
      stopIntegration,
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Stop' }));
    expect(
      await screen.findByText('You stopped it before it started.'),
    ).toBeVisible();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeVisible();
    expect(screen.getByText('Stopped')).toBeVisible(); // Not "Needs attention".
    expect(stopIntegration).toHaveBeenCalledWith({ item_id: 'mcp:notion' });
  });
});

it.each([
  ['http://127.0.0.1:8931', 'On this computer'],
  ['http://192.168.1.20:8931', 'At 192.168.1.20:8931'],
  ['http://nas.local:8931', 'At nas.local:8931'],
  ['https://mcp.notion.com', 'Hosted by its publisher'],
])('says where an app at %s runs', async (destination, runs) => {
  show('/settings/apps/item?id=mcp%3Anotes', {
    integrationDetail: vi.fn(async () =>
      detail({
        entry: entry({
          id: 'mcp:notes',
          name: 'Notes',
          lifecycle: 'installed',
          installed: true,
        }),
        plan: null,
        about: { ...detail().about, destination },
      }),
    ),
  });
  const label = await screen.findByText('Runs');
  expect(label.parentElement).toHaveTextContent(`Runs${runs}`);
});
