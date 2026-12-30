import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type {
  IntegrationDetail,
  IntegrationEntry,
  InstallPlan,
  TraceAppRef,
} from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import ChatConnect from './ChatConnect';

const digest = 'd'.repeat(64);

function entry(fields: Partial<IntegrationEntry> = {}): IntegrationEntry {
  return {
    id: 'mcp:curated:notion',
    kind: 'mcp',
    parent_id: null,
    name: 'notion-mcp',
    description: '',
    app: {
      id: 'notion',
      name: 'Notion',
      publisher: 'Notion',
      category: 'productivity',
      icon: 'letter:N',
      verified: true,
      featured_rank: 3,
    },
    icon: 'letter:N',
    verified: true,
    source: 'recommended',
    method: 'hosted_sign_in',
    publisher: 'Notion',
    version: '',
    installed: false,
    enabled: false,
    account_label: '',
    compatibility: 'supported',
    evidence: 'inspected',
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

function detail(value: IntegrationEntry): IntegrationDetail {
  return {
    entry: value,
    plan: null,
    about: {
      license: '',
      source_url: '',
      pin: '',
      identifier: value.id,
      destination: '',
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
  };
}

const review: InstallPlan = {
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
    {
      id: 'consent',
      type: 'consent',
      state: 'pending',
      title: 'Before you connect',
      message: '',
    },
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
};

function show(
  controller: Record<string, unknown>,
  onContinue = vi.fn(),
  allowChanges = false,
  apps?: TraceAppRef[],
) {
  const fake = {
    integrationIcons: vi.fn(async () => ({ schema_version: 1, items: [] })),
    ...controller,
  } as unknown as ClientController;
  render(
    <RuntimeContext.Provider
      value={{ controller: fake, platform: {} as ClientPlatform }}
    >
      <MemoryRouter>
        <ChatConnect
          apps={
            apps ?? [
              {
                item_id: 'mcp:curated:notion',
                name: 'Notion',
                icon: 'letter:N',
                ...(allowChanges ? { allow_changes: true } : {}),
              },
            ]
          }
          onContinue={onContinue}
        />
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  return {
    controller: fake as unknown as Record<string, ReturnType<typeof vi.fn>>,
    onContinue,
  };
}

it('connects only through the app’s own consent sheet, as the catalog names it', async () => {
  const { controller } = show({
    integrationDetail: vi.fn(async () => detail(entry())),
    reviewInstallPlan: vi.fn(async () => review),
    startInstallPlan: vi.fn(() => new Promise(() => {})),
  });
  const card = await screen.findByRole('listitem', { name: 'Notion' });
  // The card shows before its app's details load; who made it and Connect come with them.
  expect(await within(card).findByText('by Notion')).toBeVisible();
  const connect = await within(card).findByRole('button', { name: 'Connect' });
  await act(async () => fireEvent.click(connect));
  const sheet = await screen.findByRole('dialog', { name: 'Connect Notion' });
  expect(sheet).toHaveTextContent('What you ask goes to mcp.notion.com.');
  expect(controller.startInstallPlan).not.toHaveBeenCalled(); // Nothing starts before consent.
  await act(async () =>
    fireEvent.click(within(sheet).getByRole('button', { name: 'Connect' })),
  );
  expect(controller.startInstallPlan).toHaveBeenCalledWith(
    expect.objectContaining({
      item_id: 'mcp:curated:notion',
      digest,
      consent_token: 'token',
    }),
  );
});

it('shows a sign-in left waiting again when the person comes back to the chat, with Stop (U46)', async () => {
  const waiting: InstallPlan = {
    ...review,
    plan_id: 'c1c1c1c1-0000-4000-8000-000000000046',
    state: 'paused',
    pause: 'sign_in',
    current_step: 'sign_in',
    steps: [
      { ...review.steps[0], state: 'done' },
      {
        id: 'sign_in',
        type: 'sign_in',
        state: 'waiting',
        title: 'Sign in to Notion',
        message: '',
        sign_in: {
          method: 'oauth_dcr',
          authorization_url: null,
          delivery: 'device',
          received: false,
          device: {
            user_code: 'WDJB-MJHT',
            verification_uri: 'https://auth.example.test/device',
            verification_uri_complete: '',
          },
          expires_in: 200,
        },
      },
    ],
  };
  const { controller } = show({
    integrationDetail: vi.fn(async () => ({
      ...detail(entry()),
      plan: waiting,
    })),
    reviewInstallPlan: vi.fn(async () => waiting),
    installPlan: vi.fn(async () => waiting),
    cancelInstallPlan: vi.fn(async () => ({
      ...waiting,
      state: 'cancelled',
      pause: null,
    })),
  });
  expect(
    await screen.findByText('Enter this code when it asks, then allow access.'),
  ).toBeVisible();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Stop' })),
  );
  expect(controller.cancelInstallPlan).toHaveBeenCalledWith(waiting.plan_id);
});

it('offers Continue once the app is ready, and the request goes on in this chat', async () => {
  const { onContinue } = show({
    integrationDetail: vi.fn(async () =>
      detail(
        entry({
          id: 'mcp:abc',
          installed: true,
          lifecycle: 'installed',
          readiness: 'ready',
          next_action: { kind: 'try', label: 'Try it' },
        }),
      ),
    ),
  });
  const card = await screen.findByRole('listitem', { name: 'Notion, Ready' });
  fireEvent.click(within(card).getByRole('button', { name: 'Continue' }));
  expect(onContinue).toHaveBeenCalledExactlyOnceWith(); // Never the app's name: it can come from a listing.
});

const signsIn: InstallPlan = {
  ...review,
  steps: [
    ...review.steps,
    {
      id: 'sign_in',
      type: 'sign_in',
      state: 'pending',
      title: 'Sign in to Notion',
      message: '',
    },
    {
      id: 'access',
      type: 'access',
      state: 'pending',
      title: 'Choose what Notion can do',
      message: '',
    },
  ],
};

it('asks what an app that signs in may do before its sign-in, looking things up unless changes are chosen', async () => {
  const { controller } = show({
    integrationDetail: vi.fn(async () => detail(entry())),
    reviewInstallPlan: vi.fn(async () => signsIn),
    startInstallPlan: vi.fn(() => new Promise(() => {})),
  });
  const card = await screen.findByRole('listitem', { name: 'Notion' });
  // The card shows before its app's details load; Connect comes with them.
  const connect = await within(card).findByRole('button', { name: 'Connect' });
  await act(async () => fireEvent.click(connect));
  const sheet = await screen.findByRole('dialog', { name: 'Connect Notion' });
  const choice = within(sheet).getByRole('group', {
    name: 'What can Notion do?',
  });
  expect(
    within(choice).getByRole('radio', { name: /^Look things up(?! and)/ }),
  ).toBeChecked();
  fireEvent.click(
    within(choice).getByRole('radio', {
      name: /Look things up and make changes/,
    }),
  );
  await act(async () =>
    fireEvent.click(within(sheet).getByRole('button', { name: 'Connect' })),
  );
  expect(controller.startInstallPlan).toHaveBeenCalledWith(
    expect.objectContaining({ preset: 'ask' }),
  );
});

it('sends Look things up when the person keeps the first choice', async () => {
  const { controller } = show({
    integrationDetail: vi.fn(async () => detail(entry())),
    reviewInstallPlan: vi.fn(async () => signsIn),
    startInstallPlan: vi.fn(() => new Promise(() => {})),
  });
  const card = await screen.findByRole('listitem', { name: 'Notion' });
  // The card shows before its app's details load; Connect comes with them.
  const connect = await within(card).findByRole('button', { name: 'Connect' });
  await act(async () => fireEvent.click(connect));
  const sheet = await screen.findByRole('dialog', { name: 'Connect Notion' });
  await act(async () =>
    fireEvent.click(within(sheet).getByRole('button', { name: 'Connect' })),
  );
  expect(controller.startInstallPlan).toHaveBeenCalledWith(
    expect.objectContaining({ preset: 'read_only' }),
  );
});

function readOnlyReady() {
  const ready = entry({
    id: 'mcp:abc',
    installed: true,
    lifecycle: 'installed',
    readiness: 'ready',
    next_action: { kind: 'try', label: 'Try it' },
  });
  const value = detail(ready);
  value.about.access = {
    preset: 'read_only',
    tools_digest: digest,
    limited: true,
    tools: [
      {
        name: 'update_page',
        title: 'Update page',
        description: '',
        effect: 'mutation',
        state: 'off',
        always_asks: false,
        view: false,
        view_only: false,
      },
    ],
  };
  return value;
}

it('continues a read once a looking-only app it was asked to turn on is ready', async () => {
  // Found live (GitHub): turned on from the card for a read, it offered to allow changes, not Continue.
  const { onContinue } = show({
    integrationDetail: vi.fn(async () => readOnlyReady()),
  });
  const card = await screen.findByRole('listitem', { name: 'Notion, Ready' });
  expect(within(card).queryByRole('button', { name: 'Allow more' })).toBeNull();
  fireEvent.click(within(card).getByRole('button', { name: 'Continue' }));
  expect(onContinue).toHaveBeenCalledOnce();
});

it('offers to allow more for a ready app that only looks things up', async () => {
  const value = readOnlyReady();
  value.about.access!.note =
    "Notion was asked for read access only. It can't make speech yet. Allowing more asks Notion for your OK once more.";
  const { controller, onContinue } = show(
    {
      integrationDetail: vi.fn(async () => value),
      reviewInstallPlan: vi.fn(async () => ({ ...review, intent: 'access' })),
      startInstallPlan: vi.fn(() => new Promise(() => {})),
    },
    vi.fn(),
    true, // Offered for a change.
  );
  const card = await screen.findByRole('listitem', { name: 'Notion, Ready' });
  expect(within(card).queryByRole('button', { name: 'Continue' })).toBeNull();
  expect(within(card).getByText(/It can't make speech yet/)).toBeVisible();
  await act(async () =>
    fireEvent.click(within(card).getByRole('button', { name: 'Allow more' })),
  );
  expect(controller.reviewInstallPlan).toHaveBeenCalledWith(
    expect.objectContaining({
      item_id: 'mcp:curated:notion',
      intent: 'access',
    }),
  );
  expect(controller.startInstallPlan).toHaveBeenCalledWith(
    expect.objectContaining({ preset: 'ask', tools_digest: digest }),
  );
  expect(onContinue).not.toHaveBeenCalled();
});

it('names a channel as one, beside connecting the same app', async () => {
  const slack = { ...entry().app!, id: 'slack', name: 'Slack' };
  const details: Record<string, IntegrationDetail> = {
    'mcp:curated:slack-mcp': detail(
      entry({
        id: 'mcp:curated:slack-mcp',
        name: 'slack-mcp',
        description: 'Read and post in Slack.',
        app: slack,
      }),
    ),
    'builtin:channel:slack': detail(
      entry({
        id: 'builtin:channel:slack',
        kind: 'builtin',
        name: 'Slack channel',
        description: 'Talk to Row-Bot from Slack.',
        app: slack,
        next_action: { kind: 'set_up', label: 'Set up' },
      }),
    ),
  };
  const fake = {
    integrationIcons: vi.fn(async () => ({ schema_version: 1, items: [] })),
    integrationDetail: vi.fn(
      async ({ item_id }: { item_id: string }) => details[item_id],
    ),
  } as unknown as ClientController;
  render(
    <RuntimeContext.Provider
      value={{ controller: fake, platform: {} as ClientPlatform }}
    >
      <MemoryRouter>
        <ChatConnect
          apps={[
            {
              item_id: 'mcp:curated:slack-mcp',
              name: 'Slack',
              icon: 'letter:S',
            },
            {
              item_id: 'builtin:channel:slack',
              name: 'Slack channel',
              icon: 'letter:S',
            },
          ]}
          onContinue={vi.fn()}
        />
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  const app = await screen.findByRole('listitem', { name: 'Slack' });
  // One of a choice: each says what it does, once its detail is read (after
  // the list shows), and neither is pushed as the answer.
  await within(app).findByText('Read and post in Slack.');
  expect(within(app).getByRole('button', { name: 'Connect' })).not.toHaveClass(
    'primary',
  );
  const channel = await screen.findByRole('listitem', {
    name: 'Slack channel',
  });
  await within(channel).findByText('Talk to Row-Bot from Slack.');
  // Part of Row-Bot: set up in its own settings, never through a plan here.
  expect(within(channel).getByRole('link', { name: 'Set up' })).toHaveAttribute(
    'href',
    '/settings/apps/item?id=builtin%3Achannel%3Aslack&edit=1',
  );
});

const spotify = (id: string, publisher: string): TraceAppRef => ({
  item_id: `mcp:official:${id}`,
  name: 'Spotify MCP',
  icon: 'letter:S',
  publisher,
  community: true,
  not_made_by: 'Spotify',
  no_app_from: 'Spotify',
});

it('says a service has no app of its own, and who made each community server', async () => {
  show(
    {
      integrationDetail: vi.fn(async ({ item_id }: { item_id: string }) =>
        detail(
          entry({
            id: item_id,
            name: 'Spotify MCP',
            app: null,
            verified: false,
            label: 'community',
            source: 'official',
            description: 'Trends for Spotify songs.',
            publisher: `${item_id.split(':')[2]} on GitHub`,
            not_made_by: 'Spotify',
          }),
        ),
      ),
    },
    vi.fn(),
    false,
    [spotify('fan', 'fan on GitHub'), spotify('other', 'other on GitHub')],
  );
  expect(
    screen.getByText(
      'Spotify has no app of its own. These are community servers, not made by Spotify.',
    ),
  ).toBeVisible();
  expect(await screen.findAllByText('Trends for Spotify songs.')).toHaveLength(
    2,
  );
  // Two rows of one name are told apart by who publishes them.
  for (const who of ['fan', 'other'])
    expect(
      screen.getByText(`Community · ${who} on GitHub · Not made by Spotify`),
    ).toBeVisible();
});

it('always says who made a community server, before its details are read too', async () => {
  show(
    { integrationDetail: vi.fn(() => Promise.reject(new Error('offline'))) },
    vi.fn(),
    false,
    [
      {
        item_id: 'mcp:official:canvas',
        name: 'Canvas LMS',
        icon: 'letter:C',
        publisher: 'fan on GitHub',
        community: true,
      },
    ],
  );
  expect(
    screen.getByText('Row-Bot can do this with a community server.'),
  ).toBeVisible();
  expect(await screen.findByText('Community · fan on GitHub')).toBeVisible();
});

it('says a server was not made by the company it is named after, before its details are read', async () => {
  show(
    { integrationDetail: vi.fn(() => Promise.reject(new Error('offline'))) },
    vi.fn(),
    false,
    [spotify('fan', 'fan on GitHub')],
  );
  expect(
    await screen.findByText('Community · fan on GitHub · Not made by Spotify'),
  ).toBeVisible();
});

it('names the publisher even while, or when, the app’s details can’t be read', async () => {
  show(
    { integrationDetail: vi.fn(() => Promise.reject(new Error('offline'))) },
    vi.fn(),
    false,
    [
      {
        item_id: 'mcp:official:el',
        name: 'ElevenLabs',
        icon: 'letter:E',
        publisher: 'elevenlabs.io',
      },
    ],
  );
  expect(await screen.findByText('by elevenlabs.io')).toBeVisible();
});

it('reads the app again when its details didn’t load, and meanwhile offers a way on', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const integrationDetail = vi
    .fn(async () => detail(entry()))
    .mockRejectedValueOnce(new Error('offline'))
    .mockRejectedValueOnce(new Error('offline'));
  show({ integrationDetail });
  expect(
    await screen.findByRole('button', { name: 'Try again' }),
  ).toBeVisible();
  expect(screen.getByRole('link', { name: 'Open in Apps' })).toHaveAttribute(
    'href',
    expect.stringContaining('/settings/apps/item?id='),
  );
  expect(
    screen.getByText('Row-Bot couldn’t read this app just now.'),
  ).toBeVisible();
  // Nobody presses anything: it is read again by itself.
  await act(() => vi.advanceTimersByTimeAsync(4_000));
  expect(await screen.findByRole('button', { name: 'Connect' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
  expect(screen.getByRole('link', { name: 'Details' })).toBeVisible();
  vi.useRealTimers();
});

it('stops reading by itself after a few tries, and Try again reads it once more', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const integrationDetail = vi.fn((): Promise<IntegrationDetail> =>
    Promise.reject(new Error('offline')),
  );
  show({ integrationDetail });
  await act(() => vi.advanceTimersByTimeAsync(60_000));
  expect(integrationDetail).toHaveBeenCalledTimes(4);
  integrationDetail.mockResolvedValue(detail(entry()));
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('button', { name: 'Connect' })).toBeVisible();
  vi.useRealTimers();
});

it('offers a way on while its details are slow to come', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  show({ integrationDetail: vi.fn(() => new Promise(() => {})) });
  expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
  await act(() => vi.advanceTimersByTimeAsync(5_000));
  expect(screen.getByRole('button', { name: 'Try again' })).toBeVisible();
  vi.useRealTimers();
});

it('follows an app Row-Bot is still connecting to, with nothing to press until it is ready', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const added = { installed: true, lifecycle: 'installed' as const };
  show({
    integrationDetail: vi
      .fn(async () =>
        detail(
          entry({
            ...added,
            readiness: 'ready',
            next_action: { kind: 'try', label: 'Try it' },
          }),
        ),
      )
      .mockResolvedValueOnce(
        detail(
          entry({
            ...added,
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
          }),
        ),
      ),
  });
  expect(await screen.findByText('Connecting…')).toBeVisible();
  expect(screen.queryByRole('button')).toBeNull();
  await act(() => vi.advanceTimersByTimeAsync(2_000));
  expect(await screen.findByRole('button', { name: 'Continue' })).toBeVisible();
  vi.useRealTimers();
});

it('offers a way on when an app that was connecting can’t be read any more', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  show({
    integrationDetail: vi
      .fn((): Promise<IntegrationDetail> =>
        Promise.reject(new Error('offline')),
      )
      .mockResolvedValueOnce(
        detail(
          entry({
            installed: true,
            lifecycle: 'installed',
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
          }),
        ),
      ),
  });
  expect(await screen.findByText('Connecting…')).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(3_000));
  expect(
    await screen.findByRole('button', { name: 'Try again' }),
  ).toBeVisible();
  vi.useRealTimers();
});

it('opens Advanced for a vendor’s app Row-Bot can’t set up by itself', async () => {
  show({
    integrationDetail: vi.fn(async () =>
      detail(
        entry({
          compatibility: 'unsupported',
          next_action: { kind: 'none', label: '' },
        }),
      ),
    ),
  });
  expect(
    await screen.findByRole('link', { name: 'Set up in Advanced' }),
  ).toHaveAttribute('href', '/settings/apps/custom?edit=1');
  expect(screen.getByRole('link', { name: 'Details' })).toBeVisible();
  expect(screen.getByText(/can’t set this up by itself/)).toBeVisible();
});

it('says what a lone community server does, and doesn’t push it as the answer', async () => {
  show(
    {
      integrationDetail: vi.fn(async () =>
        detail(
          entry({
            id: 'mcp:official:fan',
            app: null,
            verified: false,
            label: 'community',
            description: 'Trends for Spotify songs.',
            not_made_by: 'Spotify',
          }),
        ),
      ),
    },
    vi.fn(),
    false,
    [spotify('fan', 'fan on GitHub')],
  );
  expect(await screen.findByText('Trends for Spotify songs.')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Connect' })).not.toHaveClass(
    /primary/,
  );
});

it('says an app removed since is not in Row-Bot any more, with nothing to try again', async () => {
  show({
    integrationDetail: vi.fn(() => Promise.reject({ code: 'not_found' })),
  });
  expect(
    await screen.findByText('This app isn’t in Row-Bot any more.'),
  ).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
  expect(screen.getByRole('link', { name: 'Open Apps' })).toHaveAttribute(
    'href',
    '/settings/apps',
  );
});
