import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type {
  AccountAuthCommand,
  AccountAuthSnapshot,
  GitHubAccessCommand,
  GitHubAccessSnapshot,
  SettingsSnapshot,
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
const item = (patch: Partial<Accounts['github']>): Accounts['github'] => ({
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
function accounts(github: Partial<Accounts['github']>): Accounts {
  return {
    availability: 'available',
    github: item(github),
    gmail: item({ account_id: 'gmail' }),
    calendar: item({ account_id: 'calendar' }),
    x: item({ account_id: 'x' }),
    outlook_mail: item({ account_id: 'outlook_mail' }),
    outlook_calendar: item({ account_id: 'outlook_calendar' }),
    google_drive: item({ account_id: 'google_drive' }),
    google_docs: item({ account_id: 'google_docs' }),
    google_sheets: item({ account_id: 'google_sheets' }),
    google_tasks: item({ account_id: 'google_tasks' }),
  };
}
const snapshot: GitHubAccessSnapshot = {
  schema_version: 1,
  revision: 'a'.repeat(64),
  state: 'configured_unchecked',
  credential_source: 'keyring',
  connected: false,
  anonymous_ok: false,
  cli_installed: true,
  cli_authenticated: false,
  remaining: null,
  retry_after_seconds: null,
};

function page(
  github: Partial<Accounts['github']>,
  access: Partial<GitHubAccessSnapshot> = {},
  prepare: (controller: ReturnType<typeof fake>) => void = () => undefined,
  /** The desktop app on the computer Row-Bot runs on, or another device. */
  here = true,
  /** Where the page opens: an app's page may send ?sign_in=1. */
  at = '/settings/accounts',
) {
  const controller = fake({ ...snapshot, ...access }, here);
  prepare(controller);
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
  render(
    <RuntimeContext.Provider
      value={{
        controller: controller as unknown as ClientController,
        platform: {} as ClientPlatform,
      }}
    >
      <MemoryRouter initialEntries={[at]}>
        <OverlayProvider>
          <AccountsSnapshotPanel
            snapshot={accounts(github)}
            mutation={mutation}
            showActions
          />
        </OverlayProvider>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  return { controller, mutation };
}
function fake(current: GitHubAccessSnapshot, here = true) {
  const state = {
    handshake: { authentication_kind: here ? 'local_owner' : 'session' },
  };
  return {
    subscribe: () => () => undefined,
    getSnapshot: () => state,
    githubAccess: vi.fn(async () => current),
    githubAccessCommand: vi.fn(async (command: GitHubAccessCommand) => ({
      schema_version: 1 as const,
      command_id: command.command_id,
      action: command.action,
      phase:
        command.action === 'cli_login' || command.action === 'cli_refresh'
          ? ('started' as const)
          : ('completed' as const),
      snapshot:
        command.action === 'check'
          ? { ...current, connected: true, state: 'connected' as const }
          : current,
    })),
    githubAccessReceipt: vi.fn(async (commandId: string) => ({
      schema_version: 1 as const,
      command_id: commandId,
      action: 'cli_login' as const,
      phase: 'started' as const,
      snapshot: current,
    })),
    // Google and X read their saved state only; GitHub's own sign-in waits
    // until a test gives Row-Bot's GitHub app.
    accountAuth: vi.fn(
      (_account: string): Promise<AccountAuthSnapshot> => new Promise(() => {}),
    ),
    accountAuthCommand: vi.fn(
      async (account: 'github', command: AccountAuthCommand) => ({
        schema_version: 1 as const,
        command_id: command.command_id,
        account,
        action: command.action,
        phase: 'running' as const,
        message: "Enter the code on GitHub's page, then allow access.",
        snapshot: signIn(),
        device_code: {
          user_code: 'WDJB-MJHT',
          verification_uri: 'https://github.com/login/device',
          verification_uri_complete: '',
        },
        expires_in: 900,
      }),
    ),
    accountAuthReceipt: vi.fn(() => new Promise(() => {})),
    cancelAccountAuth: vi.fn(async (account: 'github', commandId: string) => ({
      schema_version: 1 as const,
      command_id: commandId,
      account,
      action: 'start' as const,
      phase: 'cancelled' as const,
      message: 'Sign-in stopped.',
      snapshot: signIn(),
    })),
  };
}
/** Sign in with GitHub (GH1): Row-Bot's GitHub app is registered. */
function signIn(patch: Partial<AccountAuthSnapshot> = {}): AccountAuthSnapshot {
  return {
    schema_version: 1,
    account: 'github',
    revision: 'b'.repeat(64),
    configured: true,
    state: 'not_authenticated',
    token_files: 0,
    sign_in: 'device',
    sign_in_blocker: null,
    app: 'row_bot',
    ...patch,
  };
}
function withSignIn(patch: Partial<AccountAuthSnapshot> = {}) {
  return (controller: ReturnType<typeof fake>) =>
    controller.accountAuth.mockImplementation(async (account: string) =>
      account === 'github' ? signIn(patch) : new Promise(() => {}),
    );
}
function githubRow() {
  return screen
    .getByText('GitHub', { selector: '.settings-row-label' })
    .closest('.settings-row') as HTMLElement;
}

beforeEach(() => sessionStorage.clear());

it('checks a saved token on one click and reloads the page', async () => {
  const { controller, mutation } = page({
    configured: true,
    authentication_state: 'configured_unchecked',
    credential: { configured: true, source: 'keyring', fingerprint: '' },
  });
  expect(within(githubRow()).getByText('Not checked yet')).toBeVisible();
  expect(
    within(githubRow()).getByText('With a token in your keychain'),
  ).toBeVisible();
  expect(controller.githubAccessCommand).not.toHaveBeenCalled();
  fireEvent.click(
    await within(githubRow()).findByRole('button', { name: 'Check GitHub' }),
  );
  expect(await screen.findByText('GitHub access checked.')).toBeVisible();
  expect(controller.githubAccessCommand).toHaveBeenCalledWith(
    expect.objectContaining({
      action: 'check',
      expected_revision: snapshot.revision,
    }),
  );
  expect(mutation.refreshSnapshot).toHaveBeenCalled();
});

it('starts the GitHub CLI sign-in from the guide only on click', async () => {
  const { controller } = page({});
  expect(within(githubRow()).getByText('Not signed in')).toBeVisible();
  fireEvent.click(
    await screen.findByRole('button', { name: 'Sign in with the GitHub CLI' }),
  );
  expect(await screen.findByText(/Finish signing in to GitHub/)).toBeVisible();
  expect(controller.githubAccessCommand).toHaveBeenCalledWith(
    expect.objectContaining({ action: 'cli_login' }),
  );
  expect(within(githubRow()).getByText('Not signed in')).toBeVisible();
});

it('keeps the token field in the folded guide when connected through the CLI', async () => {
  page(
    { configured: true, authentication_state: 'connected' },
    { credential_source: 'github_cli', connected: true, state: 'connected' },
  );
  expect(
    await within(githubRow()).findByText(
      'Through the GitHub CLI on this computer',
    ),
  ).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Add GitHub token' }),
  ).not.toBeVisible();
  fireEvent.click(screen.getByText('How to set up GitHub'));
  expect(
    screen.getByRole('button', { name: 'Add GitHub token' }),
  ).toBeVisible();
});

it('in a sandbox says how to lend it GitHub, and whose sign-in it uses once lent', async () => {
  const inSandbox = (controller: ReturnType<typeof fake>) => {
    const state = {
      handshake: { authentication_kind: 'local_owner', sandbox: true },
    };
    controller.getSnapshot = () => state;
  };
  page(
    {},
    {
      credential_source: 'none',
      state: 'not_configured',
      cli_installed: false,
    },
    inSandbox,
  );
  expect(
    await within(githubRow()).findByText(
      /isn’t lent to this sandbox\. To lend it, open Settings › Data › Sandboxes/,
    ),
  ).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Sign in with the GitHub CLI' }),
  ).toBeNull();
  cleanup();
  page(
    { configured: true, authentication_state: 'connected' },
    { credential_source: 'lent', connected: true, state: 'connected' },
    inSandbox,
  );
  expect(
    await within(githubRow()).findByText('Lent by your own Row-Bot'),
  ).toBeVisible();
});

it('reconnects a GitHub CLI sign-in that stopped working', async () => {
  const { controller } = page(
    { configured: true, authentication_state: 'invalid' },
    { credential_source: 'github_cli', state: 'invalid_token' },
  );
  expect(within(githubRow()).getByText('Sign-in expired')).toBeVisible();
  fireEvent.click(
    await within(githubRow()).findByRole('button', {
      name: 'Sign in again to GitHub',
    }),
  );
  expect(controller.githubAccessCommand).toHaveBeenCalledWith(
    expect.objectContaining({ action: 'cli_refresh' }),
  );
});

it('recovers a pending action without launching it again', async () => {
  sessionStorage.setItem(
    'row-bot:github-access:pending:v1',
    JSON.stringify({
      command_id: '33333333-3333-4333-8333-333333333333',
      action: 'cli_login',
      expected_revision: snapshot.revision,
    }),
  );
  const { controller } = page({});
  expect(await screen.findByText(/Finish signing in to GitHub/)).toBeVisible();
  expect(controller.githubAccessReceipt).toHaveBeenCalledTimes(1);
  expect(controller.githubAccessCommand).not.toHaveBeenCalled();
});

it('another device checks GitHub and uses a token, not the CLI sign-in', async () => {
  // The CLI sign-in opens a console on the computer Row-Bot runs on.
  const { controller } = page(
    { configured: true, authentication_state: 'invalid' },
    { credential_source: 'github_cli', state: 'invalid_token' },
    undefined,
    false,
  );
  expect(within(githubRow()).getByText('Sign-in expired')).toBeVisible();
  fireEvent.click(
    await within(githubRow()).findByRole('button', { name: 'Check GitHub' }),
  );
  expect(controller.githubAccessCommand).toHaveBeenCalledWith(
    expect.objectContaining({ action: 'check' }),
  );
  expect(
    within(githubRow()).queryByRole('button', {
      name: 'Sign in again to GitHub',
    }),
  ).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'Sign in with the GitHub CLI' }),
  ).toBeNull();
  expect(
    screen.getByRole('button', { name: 'Add GitHub token' }),
  ).toBeVisible();
  expect(screen.queryByText(/local owner/)).toBeNull();
});

it('signs in with GitHub with a code, the CLI and a token folded away', async () => {
  const { controller } = page({}, {}, withSignIn());
  const button = await screen.findByRole('button', {
    name: 'Sign in with GitHub',
  });
  expect(
    screen.getByRole('button', { name: 'Sign in with the GitHub CLI' }),
  ).not.toBeVisible();
  fireEvent.click(screen.getByText('Use a token or the GitHub CLI instead'));
  expect(
    screen.getByRole('button', { name: 'Sign in with the GitHub CLI' }),
  ).toBeVisible();
  fireEvent.click(button);
  expect(await screen.findByText('WDJB-MJHT')).toBeVisible();
  // The code brings its own steps: the guide folds, with no second button.
  expect(
    screen.getByRole('button', { name: 'Sign in with GitHub' }),
  ).not.toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(await screen.findByText('Sign-in stopped.')).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Sign in with GitHub' }),
  ).toBeVisible();
  expect(controller.accountAuthCommand).toHaveBeenCalledWith(
    'github',
    expect.objectContaining({ action: 'start' }),
  );
  expect(controller.githubAccessCommand).not.toHaveBeenCalled();
});

it('starts Sign in with GitHub once when the app page sends the person here', async () => {
  const { controller } = page(
    {},
    {},
    withSignIn(),
    true,
    '/settings/accounts?sign_in=1',
  );
  // One press on GitHub's app page: the code shows here, no second button.
  expect(await screen.findByText('WDJB-MJHT')).toBeVisible();
  expect(controller.accountAuthCommand).toHaveBeenCalledTimes(1);
  expect(controller.accountAuthCommand).toHaveBeenCalledWith(
    'github',
    expect.objectContaining({ action: 'start' }),
  );
});

it('says GitHub gave no code in GitHub’s words, never Outlook’s app setting', async () => {
  const { controller } = page({}, {}, withSignIn());
  controller.accountAuthCommand.mockRejectedValueOnce({
    code: 'account_device_code_unavailable',
    status: 409,
  });
  fireEvent.click(
    await screen.findByRole('button', { name: 'Sign in with GitHub' }),
  );
  expect(
    await screen.findByText(
      /GitHub didn’t give a sign-in code\. Check your connection/,
    ),
  ).toBeVisible();
  for (const alert of screen.queryAllByRole('alert'))
    expect(alert.textContent).not.toMatch(/public client flows/);
});

it('says who signed in with GitHub and removes only that sign-in', async () => {
  const { controller } = page(
    { configured: true, authentication_state: 'connected' },
    {
      credential_source: 'github_sign_in',
      connected: true,
      state: 'connected',
    },
    withSignIn({ state: 'connected', address: 'octocat' }),
  );
  // One "Signed in", then who: the login, as Google's row shows its address.
  expect(await within(githubRow()).findByText('octocat')).toBeVisible();
  expect(within(githubRow()).getByText('Signed in')).toBeVisible();
  fireEvent.click(
    within(githubRow()).getByRole('button', { name: 'Disconnect GitHub' }),
  );
  expect(await screen.findByText(/GitHub’s authorized apps/)).toBeVisible();
  expect(controller.accountAuthCommand).not.toHaveBeenCalled();
});
