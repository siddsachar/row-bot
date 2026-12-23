import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type {
  AccountAuthCommand,
  AccountAuthReceipt,
  AccountAuthSnapshot,
  GitHubAccessSnapshot,
  SettingsSnapshot,
  IntegrationSourceView,
} from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import {
  AccountsSnapshotPanel,
  SettingsDraftOwner,
  type SettingsMutationIO,
} from './SettingsSnapshotPanels';

type Accounts = SettingsSnapshot['accounts'];
type Item = Accounts['github'];
const item = (patch: Partial<Item>): Item => ({
  account_id: 'github',
  enabled: null,
  configured: false,
  authentication_state: 'not_configured',
  credential: null,
  operations: [],
  read_operations: [],
  post_operations: [],
  engage_operations: [],
  ...patch,
});
/** GitHub connected, Google's sign-in expired, X not signed in yet. */
const accounts: Accounts = {
  availability: 'available',
  github: item({
    configured: true,
    authentication_state: 'connected',
    credential: { configured: false, source: '', fingerprint: '' },
  }),
  gmail: item({
    account_id: 'gmail',
    enabled: true,
    configured: true,
    authentication_state: 'expired',
    operations: ['search_gmail'],
  }),
  calendar: item({
    account_id: 'calendar',
    enabled: false,
    configured: true,
    authentication_state: 'connected',
    operations: ['search_events'],
  }),
  x: item({
    account_id: 'x',
    enabled: true,
    configured: true,
    authentication_state: 'not_authenticated',
    read_operations: ['x_search'],
    post_operations: [],
    engage_operations: [],
    callback_url: 'http://127.0.0.1:9/callback',
  }),
  outlook_mail: item({ account_id: 'outlook_mail' }),
  outlook_calendar: item({ account_id: 'outlook_calendar' }),
  google_drive: item({ account_id: 'google_drive' }),
  google_docs: item({ account_id: 'google_docs' }),
  google_sheets: item({ account_id: 'google_sheets' }),
  google_tasks: item({ account_id: 'google_tasks' }),
};
const github: GitHubAccessSnapshot = {
  schema_version: 1,
  revision: 'g'.repeat(64),
  state: 'connected',
  credential_source: 'github_cli',
  connected: true,
  anonymous_ok: true,
  cli_installed: true,
  cli_authenticated: true,
  remaining: 4000,
  retry_after_seconds: null,
};
/** How the server says this device signs in. */
type Route = Pick<AccountAuthSnapshot, 'sign_in' | 'sign_in_blocker'>;
const DESKTOP: Route = { sign_in: 'this_computer', sign_in_blocker: null };
const NO_PUBLIC_ADDRESS: Route = {
  sign_in: 'unavailable',
  sign_in_blocker: 'public_address_required',
};
const PUBLIC_ADDRESS: Route = { sign_in: 'link', sign_in_blocker: null };
const PASTE: Route = { sign_in: 'paste', sign_in_blocker: null };
const X_PAGE =
  'https://x.com/i/oauth2/authorize?client_id=fixture&state=fixture-state';

const auth = (
  account: 'google' | 'x',
  patch: Partial<AccountAuthSnapshot> = {},
): AccountAuthSnapshot => ({
  schema_version: 1,
  account,
  revision: 'a'.repeat(64),
  configured: true,
  state: account === 'google' ? 'expired' : 'not_authenticated',
  token_files: account === 'google' ? 2 : 0,
  ...DESKTOP,
  ...patch,
});

/** Composio's catalog, off until the person turns it on after its disclosure. */
const composio = (on: boolean): IntegrationSourceView => ({
  id: 'composio',
  kinds: ['mcp'],
  label: 'Composio',
  access: 'public',
  eligibility: on ? 'eligible' : 'explicit_only',
  network: 'explicit',
  enabled: on,
  message: 'A separate hosted service.',
  opt_in: {
    on,
    disclosure:
      'Composio is a separate company and service, with its own account. … keeps them for up to a year by default.',
    links: [{ label: 'Composio’s terms', url: 'https://composio.dev/terms' }],
  },
});

function page(
  snapshot: Accounts = accounts,
  prepare: (controller: ReturnType<typeof fakeController>) => void = () =>
    undefined,
  /** The desktop app on the computer Row-Bot runs on, or another device. */
  here = true,
  route: Route = here ? DESKTOP : NO_PUBLIC_ADDRESS,
) {
  const controller = fakeController(here, route);
  prepare(controller);
  return mount(snapshot, controller);
}
function fakeController(here = true, route: Route = DESKTOP) {
  const state = {
    handshake: { authentication_kind: here ? 'local_owner' : 'session' },
  };
  return {
    subscribe: () => () => undefined,
    getSnapshot: () => state,
    accountAuth: vi.fn(async (account: 'google' | 'x') => auth(account, route)),
    accountAuthCommand: vi.fn(
      async (
        account: 'google' | 'x',
        command: AccountAuthCommand,
      ): Promise<AccountAuthReceipt> => ({
        schema_version: 1,
        command_id: command.command_id,
        account,
        action: command.action,
        phase: command.action === 'start' ? 'running' : 'completed',
        message: 'Synthetic account result',
        snapshot: auth(account, route),
        authorization_url:
          command.action === 'start' && route.sign_in === 'link'
            ? X_PAGE
            : null,
      }),
    ),
    accountAuthReceipt: vi.fn(
      async (
        account: 'google' | 'x',
        commandId: string,
      ): Promise<AccountAuthReceipt> => ({
        schema_version: 1,
        command_id: commandId,
        account,
        action: 'start',
        phase: 'completed',
        message: 'Synthetic sign-in complete',
        snapshot: auth(account, {
          state: 'saved_unchecked',
          token_files: 1,
          ...route,
        }),
      }),
    ),
    cancelAccountAuth: vi.fn(),
    integrationSources: vi.fn(async () => ({
      schema_version: 1,
      items: [composio(false)],
    })),
    setIntegrationSourceOptIn: vi.fn(async () => composio(true)),
    finishAccountAuthSignIn: vi.fn(
      async (
        account: 'google' | 'x',
        commandId: string,
        address: string,
      ): Promise<AccountAuthReceipt> => {
        void address;
        return {
          schema_version: 1,
          command_id: commandId,
          account,
          action: 'start',
          phase: 'completed',
          message: 'Synthetic sign-in complete',
          snapshot: auth(account),
        };
      },
    ),
    githubAccess: vi.fn(async () => github),
    githubAccessCommand: vi.fn(),
    githubAccessReceipt: vi.fn(),
  };
}
function mount(
  snapshot: Accounts,
  controller: ReturnType<typeof fakeController>,
) {
  const mutation: SettingsMutationIO = {
    revision: 'settings-a',
    page: 'accounts',
    review: vi.fn(),
    execute: vi.fn(),
    receipt: vi.fn(),
    drafts: new SettingsDraftOwner(),
    onSnapshot: vi.fn(),
    refreshSnapshot: vi.fn(() => new Promise<SettingsSnapshot>(() => {})),
  };
  const platform = { openExternal: vi.fn(async () => null) };
  const tree = (accounts: Accounts) => (
    <RuntimeContext.Provider
      value={{
        controller: controller as unknown as ClientController,
        platform: platform as unknown as ClientPlatform,
      }}
    >
      <MemoryRouter>
        <Where />
        <OverlayProvider>
          <AccountsSnapshotPanel
            snapshot={accounts}
            mutation={mutation}
            showActions
          />
        </OverlayProvider>
      </MemoryRouter>
    </RuntimeContext.Provider>
  );
  const view = render(tree(snapshot));
  /** The page after the snapshot changes, as a finished sign-in brings. */
  const update = (next: Accounts) => view.rerender(tree(next));
  return { controller, mutation, view, platform, update };
}
/** Where the page went: a link or a navigation inside the app. */
function Where() {
  const where = useLocation();
  return <output data-testid="where">{where.pathname + where.search}</output>;
}
/** An account's row: its name, one status and its actions. */
function row(name: string) {
  return screen
    .getByText(name, { selector: '.settings-row-label' })
    .closest('.settings-row') as HTMLElement;
}

beforeEach(() => sessionStorage.clear());

it('shows each account as one row with one status and labelled actions', async () => {
  const { controller } = page();
  // Google counts once, and needs reconnecting because Gmail's sign-in expired.
  expect(screen.getByText('1 signed in')).toBeVisible();
  expect(screen.getByText('1 signed out')).toBeVisible();
  expect(screen.getByText('2 not signed in')).toBeVisible(); // X and Outlook.
  expect(within(row('GitHub')).getByText('Signed in')).toBeVisible();
  expect(within(row('Google')).getByText('Signed out')).toBeVisible();
  expect(within(row('X')).getByText('Not signed in')).toBeVisible();
  expect(
    await within(row('GitHub')).findByRole('button', { name: 'Check GitHub' }),
  ).toBeVisible();
  expect(
    await within(row('Google')).findByRole('button', {
      name: 'Sign in again to Google',
    }),
  ).toBeVisible();
  expect(
    within(row('Google')).getByRole('button', { name: 'Disconnect Google' }),
  ).toBeVisible();
  // Not connected: no actions in the row; its guide shows the steps.
  expect(within(row('X')).queryByRole('button')).toBeNull();
  expect(screen.getByRole('region', { name: 'Connect X' })).toBeVisible();
  expect(
    await screen.findByRole('button', { name: 'Connect X' }),
  ).toBeEnabled();
  // Signed in: the guide is folded away.
  expect(
    screen.getByRole('region', { name: 'Connect Google' }),
  ).not.toBeVisible();
  expect(screen.getByText('How to set up Google')).toBeVisible();
  // Opening the page contacts nothing and refreshes no token.
  expect(controller.accountAuthCommand).not.toHaveBeenCalled();
  expect(controller.githubAccessCommand).not.toHaveBeenCalled();
});

it('labels Gmail and Calendar by name and keeps their actions behind Choose', async () => {
  page();
  expect(screen.getByRole('switch', { name: 'Gmail' })).toBeChecked();
  expect(screen.getByRole('switch', { name: 'Calendar' })).not.toBeChecked();
  expect(screen.getByText('1 of 5 actions')).toBeVisible();
  expect(screen.getByText('1 of 6 actions')).toBeVisible();
  // Each row says what asks first, in a few words.
  expect(
    screen.getByText('Search, read and draft email. Sending asks you first.'),
  ).toBeVisible();
  expect(screen.queryByText(/unless you chose Hands-off/)).toBeNull();
  expect(screen.queryByRole('checkbox', { name: 'Search email' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Choose Gmail actions' }));
  const dialog = screen.getByRole('dialog', { name: 'Gmail: actions' });
  expect(
    within(dialog).getByRole('checkbox', { name: 'Search email' }),
  ).toBeChecked();
  expect(
    within(dialog).getByRole('checkbox', { name: 'Send email' }),
  ).not.toBeChecked();
});

it('says what Hands-off changes once, under the signed-in Google account', async () => {
  page({
    ...accounts,
    gmail: { ...accounts.gmail, authentication_state: 'connected' },
  });
  expect(
    screen.getAllByText(/With Hands-off, nothing asks first\./),
  ).toHaveLength(1);
  expect(
    screen.getByText(
      'See and add events. Changing or deleting asks you first.',
    ),
  ).toBeVisible();
});

it('chooses Google’s sign-in file with a file picker and never shows its contents', async () => {
  const { controller, view } = page();
  const choose = await screen.findByRole('button', {
    name: 'Choose Google sign-in file',
  });
  const input =
    view.container.querySelector<HTMLInputElement>('input[type="file"]')!;
  const opened = vi.spyOn(input, 'click');
  fireEvent.click(choose);
  expect(opened).toHaveBeenCalledOnce();
  const file = new File(
    ['{"installed":{"client_secret":"private-fixture"}}'],
    'client.json',
    { type: 'application/json' },
  );
  fireEvent.change(input, { target: { files: [file] } });
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenCalledWith(
      'google',
      expect.objectContaining({
        action: 'import_credentials',
        credentials_json: expect.stringContaining('private-fixture'),
      }),
    ),
  );
  expect(screen.queryByText(/private-fixture/)).toBeNull();
});

it('signs in to X from its guide and recovers the original receipt, then reloads the page', async () => {
  const { controller, mutation } = page();
  fireEvent.click(await screen.findByRole('button', { name: 'Connect X' }));
  expect(controller.accountAuthCommand).toHaveBeenCalledWith(
    'x',
    expect.objectContaining({ action: 'start' }),
  );
  expect(await screen.findByText('Synthetic sign-in complete')).toBeVisible();
  expect(controller.accountAuthReceipt).toHaveBeenCalledTimes(1);
  expect(
    sessionStorage.getItem('row-bot:account-auth:x:pending:v1'),
  ).toBeNull();
  expect(mutation.refreshSnapshot).toHaveBeenCalled();
});

it('confirms a disconnect before removing the local sign-in', async () => {
  const { controller } = page();
  fireEvent.click(
    await within(row('Google')).findByRole('button', {
      name: 'Disconnect Google',
    }),
  );
  expect(
    screen.getByRole('alertdialog', {
      name: 'Confirm local account disconnect',
    }),
  ).toBeVisible();
  expect(controller.accountAuthCommand).not.toHaveBeenCalled();
  // Removing it here leaves Row-Bot's access at Google: the confirm links to
  // where the person takes it away there (H1).
  expect(
    screen.getByRole('link', { name: /Google’s connections page/ }),
  ).toHaveAttribute('href', 'https://myaccount.google.com/connections');
  fireEvent.click(screen.getByRole('button', { name: 'Remove sign-in' }));
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenCalledWith(
      'google',
      expect.objectContaining({ action: 'disconnect', confirmed: true }),
    ),
  );
});

it('deletes what Row-Bot kept from Google on disconnect, its memories too unless kept', async () => {
  const { controller } = page();
  const disconnect = async () => {
    fireEvent.click(
      await within(row('Google')).findByRole('button', {
        name: 'Disconnect Google',
      }),
    );
    return screen.getByRole('checkbox', {
      name: 'Also delete memories saved from Google',
    });
  };
  const choice = await disconnect();
  expect(choice).toBeChecked();
  fireEvent.click(screen.getByRole('button', { name: 'Remove sign-in' }));
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenCalledTimes(1),
  );
  expect(controller.accountAuthCommand.mock.calls[0][1]).not.toHaveProperty(
    'keep_memories',
  );

  // Keeping them is the person's choice each time; the next disconnect deletes them again.
  fireEvent.click(await disconnect());
  fireEvent.click(screen.getByRole('button', { name: 'Remove sign-in' }));
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenCalledTimes(2),
  );
  expect(controller.accountAuthCommand.mock.calls[1][1]).toMatchObject({
    action: 'disconnect',
    keep_memories: true,
  });
  expect(await disconnect()).toBeChecked();
});

it('reconnects an expired Google sign-in in the browser', async () => {
  const { controller } = page();
  fireEvent.click(
    await within(row('Google')).findByRole('button', {
      name: 'Sign in again to Google',
    }),
  );
  expect(controller.accountAuthCommand).toHaveBeenCalledWith(
    'google',
    expect.objectContaining({ action: 'start' }),
  );
});

it('another device without a public address checks and disconnects, and says how it could sign in', async () => {
  // A sign-in returns to a loopback address on the computer Row-Bot runs on,
  // or to Row-Bot's public HTTPS address, which isn't set up.
  const { controller } = page(accounts, undefined, false);
  fireEvent.click(await screen.findByRole('button', { name: 'Check Google' }));
  expect(controller.accountAuthCommand).toHaveBeenCalledWith(
    'google',
    expect.objectContaining({ action: 'check' }),
  );
  expect(
    screen.getByRole('button', { name: 'Disconnect Google' }),
  ).toBeVisible();
  expect(
    (
      await screen.findAllByText(
        /returns to Row-Bot’s public HTTPS address, and Row-Bot doesn’t have one yet/,
      )
    ).length,
  ).toBeGreaterThan(0);
  expect(screen.queryByRole('button', { name: 'Connect X' })).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'Sign in again to Google' }),
  ).toBeNull();
  expect(screen.queryByText(/local owner/)).toBeNull();
  expect(controller.accountAuthCommand).not.toHaveBeenCalledWith(
    expect.anything(),
    expect.objectContaining({ action: 'start' }),
  );
});

it('another device signs in to X in its own browser through Row-Bot’s public address', async () => {
  const callback =
    'https://rowbot.example.test/api/v1/accounts/x/auth/callback';
  const { controller, platform } = page(
    { ...accounts, x: { ...accounts.x, callback_url: callback } },
    (fake) =>
      // Still waiting for X to send the browser back.
      fake.accountAuthReceipt.mockImplementation(() => new Promise(() => {})),
    false,
    PUBLIC_ADDRESS,
  );
  // The callback this device's sign-in returns to, to register with X.
  expect(screen.getByText(callback)).toBeVisible();
  fireEvent.click(await screen.findByRole('button', { name: 'Connect X' }));
  expect(controller.accountAuthCommand).toHaveBeenCalledWith(
    'x',
    expect.objectContaining({ action: 'start' }),
  );
  await waitFor(() =>
    expect(platform.openExternal).toHaveBeenCalledWith(X_PAGE),
  );
  // A link too, for a browser that blocked the page from opening.
  expect(
    screen.getByRole('link', { name: 'Open X’s sign-in page' }),
  ).toHaveAttribute('href', X_PAGE);
  expect(
    screen.getByText(/Finish signing in to X in the page that opened/),
  ).toBeVisible();
});

it('another device signs in to Google by pasting back the address its browser ends on (EC-G3)', async () => {
  const google =
    'https://accounts.google.com/o/oauth2/auth?client_id=fixture&state=fixture-state';
  const pasted =
    'http://127.0.0.1/api/v1/accounts/google/auth/callback?state=fixture-state&code=fixture';
  const { controller, platform } = page(
    accounts,
    (fake) => {
      fake.accountAuthCommand.mockImplementation(async (account, command) => ({
        schema_version: 1,
        command_id: command.command_id,
        account,
        action: command.action,
        phase: 'running',
        message: 'Sign in on Google’s page, then paste the address.',
        snapshot: auth(account, PASTE),
        authorization_url: google,
      }));
      // Still waiting for the pasted address.
      fake.accountAuthReceipt.mockImplementation(() => new Promise(() => {}));
      fake.finishAccountAuthSignIn
        .mockRejectedValueOnce(
          Object.assign(new Error('mcp_auth_address_other'), {
            code: 'mcp_auth_address_other',
            status: 409,
          }),
        )
        .mockImplementationOnce(async (account, commandId) => ({
          schema_version: 1,
          command_id: commandId,
          account,
          action: 'start',
          phase: 'completed',
          message: 'Google is connected.',
          snapshot: auth(account, { state: 'saved_unchecked', ...PASTE }),
        }));
    },
    false,
    PASTE,
  );
  // Nothing about a public address or a Web application client.
  expect(screen.queryByText(/Web application/)).toBeNull();
  fireEvent.click(
    (
      await screen.findAllByRole('button', { name: /Sign in again to Google/ })
    )[0],
  );
  const open = await screen.findByRole('button', {
    name: 'Open sign-in page',
  });
  // The page opens from its step, not by itself.
  expect(platform.openExternal).not.toHaveBeenCalled();
  fireEvent.click(open);
  expect(platform.openExternal).toHaveBeenCalledWith(google);
  const box = screen.getByLabelText('Paste that address here');
  const finish = screen.getByRole('button', { name: 'Finish' });
  // Finish waits for the loopback address, and says why.
  fireEvent.change(box, {
    target: { value: 'https://accounts.google.com/signin' },
  });
  expect(finish).toBeDisabled();
  expect(screen.getByText(/That isn't the address yet/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeVisible();
  fireEvent.change(box, { target: { value: pasted } });
  expect(finish).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  expect(
    await screen.findByText(/That address is from a different sign-in/),
  ).toBeVisible();
  fireEvent.change(box, { target: { value: pasted } });
  fireEvent.click(screen.getByRole('button', { name: 'Finish' }));
  await waitFor(() =>
    expect(screen.queryByLabelText('Paste that address here')).toBeNull(),
  );
  expect(controller.finishAccountAuthSignIn).toHaveBeenLastCalledWith(
    'google',
    expect.any(String),
    pasted,
  );
  expect(await screen.findByText('Google is connected.')).toBeVisible();
});

it('recovers a retained sign-in without starting another one', async () => {
  sessionStorage.setItem(
    'row-bot:account-auth:google:pending:v1',
    '33333333-3333-4333-8333-333333333333',
  );
  const { controller } = page();
  expect(await screen.findByText('Synthetic sign-in complete')).toBeVisible();
  expect(controller.accountAuthReceipt).toHaveBeenCalledWith(
    'google',
    '33333333-3333-4333-8333-333333333333',
  );
  expect(controller.accountAuthCommand).not.toHaveBeenCalled();
});

it('lists each X account with its handle, name and ID, adds another and removes only the one chosen (N7)', async () => {
  const twoAccounts: Accounts = {
    ...accounts,
    x: {
      ...accounts.x,
      authentication_state: 'connected',
      x_accounts: [
        {
          id: '111',
          username: 'rowbot_ai',
          name: 'Row-Bot',
          state: 'connected',
        },
        { id: '222', username: 'sidd', name: 'Sidd', state: 'expired' },
      ],
    },
  };
  const { controller } = page(twoAccounts);
  const list = screen.getByRole('list', { name: 'X accounts' });
  const items = within(list).getAllByRole('listitem');
  expect(items.map((item) => item.textContent)).toEqual([
    expect.stringContaining('@rowbot_ai · Row-Bot'),
    expect.stringContaining('@sidd · Sidd'),
  ]);
  expect(within(items[0]).getByText('ID 111')).toBeVisible();
  expect(within(items[0]).getByText('Signed in')).toBeVisible();
  expect(within(items[1]).getByText('Signed out')).toBeVisible();
  // No row-wide Disconnect: an account is removed on its own.
  expect(screen.queryByRole('button', { name: 'Disconnect X' })).toBeNull();

  fireEvent.click(
    await screen.findByRole('button', { name: 'Add another account' }),
  );
  expect(controller.accountAuthCommand).toHaveBeenCalledWith(
    'x',
    expect.objectContaining({ action: 'start' }),
  );
  await screen.findByText('Synthetic sign-in complete');

  fireEvent.click(
    within(items[1]).getByRole('button', { name: 'Remove @sidd' }),
  );
  const confirm = screen.getByRole('alertdialog', {
    name: 'Confirm local account disconnect',
  });
  expect(within(confirm).getByText(/your other X accounts stay/)).toBeVisible();
  expect(controller.accountAuthCommand).not.toHaveBeenCalledWith(
    'x',
    expect.objectContaining({ action: 'disconnect' }),
  );
  fireEvent.click(
    within(confirm).getByRole('button', { name: 'Remove @sidd' }),
  );
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenCalledWith(
      'x',
      expect.objectContaining({
        action: 'disconnect',
        confirmed: true,
        x_account: '222',
      }),
    ),
  );
});

it('saves a Google client pasted from Quick setup and never keeps its secret on screen (G1)', async () => {
  const { controller } = page({
    ...accounts,
    gmail: {
      ...accounts.gmail,
      configured: false,
      authentication_state: 'not_configured',
    },
    calendar: {
      ...accounts.calendar,
      configured: false,
      authentication_state: 'not_configured',
    },
  });
  expect(
    screen.getByRole('link', { name: /Open Quick setup/ }),
  ).toHaveAttribute('href', expect.stringContaining('clientType=desktop'));
  fireEvent.change(await screen.findByLabelText('Client ID'), {
    target: { value: ' 123-abc.apps.googleusercontent.com ' },
  });
  const secret = screen.getByLabelText('Client secret');
  expect(secret).toHaveAttribute('type', 'password');
  fireEvent.change(secret, { target: { value: 'GOCSPX-private-fixture' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save Google client' }));
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenCalledWith(
      'google',
      expect.objectContaining({
        action: 'import_credentials',
        credentials_json: JSON.stringify({
          client_id: '123-abc.apps.googleusercontent.com',
          client_secret: 'GOCSPX-private-fixture',
        }),
      }),
    ),
  );
  expect(screen.getByLabelText('Client secret')).toHaveValue('');
});

it('says which Google products the sign-in left out, and signs in again for one with those allowed (G1, G2)', async () => {
  const { controller } = page({
    ...accounts,
    gmail: { ...accounts.gmail, authentication_state: 'connected' },
    calendar: {
      ...accounts.calendar,
      authentication_state: 'not_authenticated',
    },
    google_drive: item({
      account_id: 'google_drive',
      configured: true,
      authentication_state: 'not_authenticated',
    }),
  });
  // Gmail's access is there to use; Calendar's can't be turned on until Google allows it.
  expect(await screen.findByRole('switch', { name: 'Gmail' })).toBeVisible();
  expect(screen.queryByRole('switch', { name: 'Calendar' })).toBeNull();
  expect(
    screen.getByText(/^See and add events/).closest('.settings-row'),
  ).toHaveTextContent('Off · Google asks you once to allow it');
  // One press: Google's own page asks for Drive, with what is allowed now kept.
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Turn on Drive: Google asks you to allow it',
    }),
  );
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenCalledWith(
      'google',
      expect.objectContaining({
        action: 'start',
        products: ['gmail', 'google_drive'],
      }),
    ),
  );
});

it('signs in to Google for the products chosen, after one link turns on all of Google’s servers (G2)', async () => {
  const { controller } = page({
    ...accounts,
    gmail: { ...accounts.gmail, authentication_state: 'not_authenticated' },
    calendar: {
      ...accounts.calendar,
      authentication_state: 'not_authenticated',
    },
  });
  const products = await screen.findByLabelText('Google products');
  // Gmail and Calendar unless the person chooses otherwise.
  expect(
    within(products).getByRole('checkbox', { name: 'Gmail' }),
  ).toBeChecked();
  expect(
    within(products).getByRole('checkbox', { name: 'Calendar' }),
  ).toBeChecked();
  fireEvent.click(within(products).getByRole('checkbox', { name: 'Calendar' }));
  fireEvent.click(within(products).getByRole('checkbox', { name: 'Tasks' }));
  // Every server at once, whatever is chosen: adding one later is then only a sign-in.
  const servers = screen
    .getByRole('link', { name: /Turn on in Google Cloud/ })
    .getAttribute('href');
  for (const server of [
    'gmailmcp',
    'calendarmcp',
    'drivemcp',
    'docsmcp',
    'sheetsmcp',
    'tasksmcp',
  ])
    expect(servers).toContain(`${server}.googleapis.com`);
  fireEvent.click(screen.getByRole('button', { name: 'Sign in with Google' }));
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenCalledWith(
      'google',
      expect.objectContaining({
        action: 'start',
        products: ['gmail', 'google_tasks'],
      }),
    ),
  );
});

it('says on its row when Google’s server for a product is off, with the page that turns it on (G2)', async () => {
  page({
    ...accounts,
    gmail: { ...accounts.gmail, authentication_state: 'connected' },
    calendar: {
      ...accounts.calendar,
      authentication_state: 'connected',
      server_off: true,
    },
  });
  expect(await screen.findByRole('switch', { name: 'Gmail' })).toBeVisible();
  expect(
    screen.getByText(/^See and add events/).closest('.settings-row'),
  ).toHaveTextContent('Google’s Calendar server is off in your project.');
  expect(
    screen.getByRole('link', {
      name: 'Turn on Google’s Calendar server in Google Cloud',
    }),
  ).toHaveAttribute(
    'href',
    'https://console.cloud.google.com/flows/enableapi?apiid=calendarmcp.googleapis.com,calendar-json.googleapis.com',
  );
});

it('folds Google’s guide to its summary once the sign-in connects (G1)', async () => {
  const google = (state: Item['authentication_state']): Accounts => ({
    ...accounts,
    gmail: { ...accounts.gmail, authentication_state: state },
    calendar: { ...accounts.calendar, authentication_state: state },
  });
  const { update } = page(google('not_configured'), (controller) =>
    controller.accountAuth.mockImplementation(async (account) =>
      auth(account, { state: 'not_configured', token_files: 0 }),
    ),
  );
  const guide = () => screen.getByRole('region', { name: 'Connect Google' });
  const summary = () => screen.getByText('How to set up Google');
  expect(await screen.findByLabelText('Client ID')).toBeVisible();
  expect(guide()).toBeVisible();
  update(google('connected'));
  // Signed in: only the summary row is left, with its steps done.
  expect(guide()).not.toBeVisible();
  expect(screen.getByLabelText('Client ID')).not.toBeVisible();
  expect(summary().closest('summary')).toHaveTextContent('Done · 4 steps');
  // The person can still open it.
  fireEvent.click(summary());
  expect(guide()).toBeVisible();
  // A saved client says so in both of its fields, never an empty secret box.
  for (const field of ['Client ID', 'Client secret']) {
    expect(screen.getByLabelText(field)).toHaveAttribute(
      'placeholder',
      'Saved; paste another to replace it',
    );
  }
});

it('says when Google ended a Testing client’s sign-in, and opens the guide (G1)', async () => {
  page(accounts, (controller) =>
    controller.accountAuth.mockImplementation(async (account) =>
      auth(account, { ...DESKTOP, sign_in_ends_at: '2026-12-01T09:00:00Z' }),
    ),
  );
  expect(
    await screen.findByText(/Google ended this sign-in on .*after 7 days/),
  ).toBeVisible();
  expect(screen.getByRole('link', { name: /Open Quick setup/ })).toBeVisible();
  // The fix is a new client (step 1): no step is ticked off, and the guide's
  // steps are the one way on (no Reconnect for another 7-day sign-in).
  expect(
    screen.getByText('How to set up Google').closest('.settings-account'),
  ).not.toHaveTextContent('Done ·');
  for (const step of [
    /Open Google’s Quick setup/,
    /Paste the Client ID/,
    /then sign in with Google and allow it/,
  ])
    expect(screen.getByText(step).closest('li')).not.toHaveAttribute(
      'data-done',
    );
  expect(
    screen.queryByRole('button', { name: 'Sign in again to Google' }),
  ).toBeNull();
  expect(screen.queryByRole('button', { name: 'Check Google' })).toBeNull();
  // Signing in again leads only once step 2 has a new client.
  expect(
    screen.getByRole('button', { name: 'Sign in with Google' }),
  ).not.toHaveClass('primary');
  expect(
    screen.getByRole('button', { name: 'Disconnect Google' }),
  ).toBeVisible();
});

const signedInToGoogle: Accounts = {
  ...accounts,
  gmail: { ...accounts.gmail, authentication_state: 'connected' },
  calendar: { ...accounts.calendar, authentication_state: 'connected' },
};
const googleAccount = (
  id: string,
  address: string,
  isDefault: boolean,
): NonNullable<AccountAuthSnapshot['google_accounts']>[number] => ({
  id,
  address,
  default: isDefault,
  state: 'connected',
  products: ['gmail', 'calendar'],
});

it('with one Google account the row reads as before, with one way to add another (EC-G4)', async () => {
  const { controller } = page(signedInToGoogle, (controller) =>
    controller.accountAuth.mockImplementation(async (account) =>
      auth(account, {
        state: 'connected',
        token_files: 1,
        address: 'me@gmail.com',
        google_accounts: [googleAccount('111', 'me@gmail.com', true)],
      }),
    ),
  );
  const add = await screen.findByRole('button', {
    name: 'Add another Google account',
  });
  expect(screen.queryByRole('list', { name: 'Google accounts' })).toBeNull();
  expect(
    screen.getByRole('button', { name: 'Disconnect Google' }),
  ).toBeVisible();

  fireEvent.click(add);
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenCalledWith(
      'google',
      expect.objectContaining({ action: 'start', add_account: true }),
    ),
  );
});

it('lists several Google accounts, makes one the default and removes one, keeping the others (EC-G4)', async () => {
  const two = (account: 'google' | 'x') =>
    auth(account, {
      state: 'connected',
      token_files: 2,
      address: 'me@gmail.com',
      google_accounts: [
        googleAccount('111', 'me@gmail.com', true),
        googleAccount('222', 'work@company.com', false),
        {
          ...googleAccount('333', 'club@example.org', false),
          state: 'expired',
        },
      ],
    });
  const { controller } = page(signedInToGoogle, (controller) => {
    controller.accountAuth.mockImplementation(async (account) => two(account));
    controller.accountAuthCommand.mockImplementation(
      async (account, command) => ({
        schema_version: 1,
        command_id: command.command_id,
        account,
        action: command.action,
        phase: 'completed',
        message: 'Synthetic account result',
        snapshot: two(account),
      }),
    );
  });
  const list = await screen.findByRole('list', { name: 'Google accounts' });
  expect(within(list).getByText('me@gmail.com')).toBeVisible();
  expect(within(list).getByText('Default · Gmail, Calendar')).toBeVisible();
  expect(within(list).getAllByText('Gmail, Calendar')).toHaveLength(2);
  // The header says Connected; a row says its state only when it needs something.
  expect(within(list).queryByText('Signed in')).toBeNull();
  expect(within(list).getAllByText('Signed out')).toHaveLength(1);
  // Each account is removed from its own row: no Disconnect for all of Google.
  expect(
    screen.queryByRole('button', { name: 'Disconnect Google' }),
  ).toBeNull();
  expect(
    screen.queryByRole('button', { name: /^Make me@gmail.com the default/ }),
  ).toBeNull();

  fireEvent.click(
    screen.getByRole('button', { name: /^Make work@company.com the default/ }),
  );
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenCalledWith(
      'google',
      expect.objectContaining({
        action: 'make_default',
        google_account: '222',
      }),
    ),
  );

  fireEvent.click(
    await screen.findByRole('button', { name: 'Remove work@company.com' }),
  );
  const confirm = await screen.findByRole('alertdialog');
  expect(confirm).toHaveTextContent('your other Google accounts stay');
  // Its memories go with it unless the person keeps them.
  expect(
    within(confirm).getByRole('checkbox', {
      name: 'Also delete memories saved from work@company.com',
    }),
  ).toBeChecked();
  fireEvent.click(
    within(confirm).getByRole('button', { name: 'Remove work@company.com' }),
  );
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenLastCalledWith(
      'google',
      expect.objectContaining({
        action: 'disconnect',
        google_account: '222',
      }),
    ),
  );
  expect(
    controller.accountAuthCommand.mock.calls.at(-1)?.[1],
  ).not.toHaveProperty('keep_memories');
});

it('with several Google accounts, turning a product on asks which account, and a lapsed one signs in again as itself (EC-G4b)', async () => {
  const three = (account: 'google' | 'x') =>
    auth(account, {
      state: 'connected',
      token_files: 3,
      address: 'me@gmail.com',
      google_accounts: [
        googleAccount('111', 'me@gmail.com', true),
        {
          ...googleAccount('222', 'work@company.com', false),
          products: ['gmail'],
        },
        {
          ...googleAccount('333', 'club@example.org', false),
          state: 'expired',
        },
      ],
    });
  const { controller } = page(signedInToGoogle, (controller) => {
    controller.accountAuth.mockImplementation(async (account) =>
      three(account),
    );
    controller.accountAuthCommand.mockImplementation(
      async (account, command) => ({
        schema_version: 1,
        command_id: command.command_id,
        account,
        action: command.action,
        phase: 'completed',
        message: 'Synthetic account result',
        snapshot: three(account),
      }),
    );
  });
  await screen.findByRole('list', { name: 'Google accounts' });

  // Calendar is on, but not for every account: the row says which, and turns it on for that one.
  expect(screen.getByText('Not on work@company.com')).toBeVisible();
  fireEvent.click(
    screen.getByRole('button', {
      name: 'Turn on Calendar for work@company.com: Google asks you to allow it',
    }),
  );
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenLastCalledWith(
      'google',
      expect.objectContaining({
        action: 'start',
        google_account: '222',
        products: ['gmail', 'calendar'],
      }),
    ),
  );

  // Drive is on for none: Turn on asks which account.
  const more = screen.getByRole('button', {
    name: 'Turn on Drive for an account',
  });
  await act(async () => fireEvent.keyDown(more, { key: 'Enter' }));
  await act(async () =>
    fireEvent.click(screen.getByRole('menuitem', { name: /^me@gmail.com/ })),
  );
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenLastCalledWith(
      'google',
      expect.objectContaining({
        action: 'start',
        google_account: '111',
        products: ['gmail', 'calendar', 'google_drive'],
      }),
    ),
  );

  fireEvent.click(
    screen.getByRole('button', { name: 'Sign in again as club@example.org' }),
  );
  await waitFor(() =>
    expect(controller.accountAuthCommand).toHaveBeenLastCalledWith(
      'google',
      expect.objectContaining({ action: 'start', google_account: '333' }),
    ),
  );
  expect(
    screen.queryByRole('button', { name: /^Sign in again as (me|work)/ }),
  ).toBeNull();
});

it('offers Composio under Google’s guide, and changes nothing until its disclosure is read and it is turned on (EC-B1)', async () => {
  const signedOut = {
    ...accounts,
    gmail: item({ account_id: 'gmail', enabled: true }),
    calendar: item({ account_id: 'calendar', enabled: false }),
  };
  const { controller } = page(signedOut);
  const offer = await screen.findByText(
    'Or connect Gmail through Composio, a separate service, with no Google Cloud set-up.',
  );
  const use = within(offer.closest('.composio-offer') as HTMLElement).getByRole(
    'button',
    { name: 'Use Composio' },
  );
  fireEvent.click(use);
  const disclosure = await screen.findByRole('region', {
    name: 'Before you use Composio',
  });
  expect(disclosure).toHaveTextContent(/separate company/);
  expect(disclosure).toHaveTextContent(/up to a year/);
  expect(
    within(disclosure).getByRole('link', { name: 'Composio’s terms' }),
  ).toHaveAttribute('href', 'https://composio.dev/terms');
  // Reading it changes nothing; Cancel leaves it off.
  fireEvent.click(within(disclosure).getByRole('button', { name: 'Cancel' }));
  expect(controller.setIntegrationSourceOptIn).not.toHaveBeenCalled();
  expect(screen.getByTestId('where')).toHaveTextContent(/^\/$/);

  fireEvent.click(
    within(
      (await screen.findByText(/Or connect Gmail through Composio/)).closest(
        '.composio-offer',
      ) as HTMLElement,
    ).getByRole('button', { name: 'Use Composio' }),
  );
  fireEvent.click(
    within(
      await screen.findByRole('region', { name: 'Before you use Composio' }),
    ).getByRole('button', { name: 'Turn on Composio' }),
  );
  await waitFor(() =>
    expect(controller.setIntegrationSourceOptIn).toHaveBeenCalledWith(
      'composio',
      true,
    ),
  );
  // Composio's own page, to connect.
  await waitFor(() =>
    expect(screen.getByTestId('where')).toHaveTextContent(
      '/settings/apps/item?id=mcp%3Acomposio%3Acomposio',
    ),
  );
});

it('offers no Composio once Google is signed in, and opens it at once when it is already on', async () => {
  const { controller } = page(accounts, (fake) =>
    fake.integrationSources.mockResolvedValue({
      schema_version: 1,
      items: [composio(true)],
    }),
  );
  // Google's sign-in expired: signed in, so no offer under its guide.
  await screen.findByText('1 needs reconnecting');
  expect(screen.queryByText(/Or connect Gmail through Composio/)).toBeNull();
  // Outlook needs its own Microsoft app here: offered, and already on, so it just opens.
  fireEvent.click(
    within(
      (
        await screen.findByText(
          'Or connect Outlook through Composio, a separate service, with no Microsoft app set-up.',
        )
      ).closest('.composio-offer') as HTMLElement,
    ).getByRole('button', { name: 'Use Composio' }),
  );
  await waitFor(() =>
    expect(screen.getByTestId('where')).toHaveTextContent(
      '/settings/apps/item?id=mcp%3Acomposio%3Acomposio',
    ),
  );
  expect(
    screen.queryByRole('region', { name: 'Before you use Composio' }),
  ).toBeNull();
  expect(controller.setIntegrationSourceOptIn).not.toHaveBeenCalled();
});
