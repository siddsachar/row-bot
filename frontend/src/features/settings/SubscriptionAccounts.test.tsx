import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type {
  SubscriptionAccountsSnapshot,
  SubscriptionFlowSnapshot,
} from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import SubscriptionAccounts, {
  SubscriptionAccountsSession,
  type SubscriptionAccountsProps,
} from './SubscriptionAccounts';
const revision = 'a'.repeat(64);
const snapshot: SubscriptionAccountsSnapshot = {
  schema_version: 1,
  revision,
  accounts: ['codex', 'chatgpt_siwc', 'xai_oauth'].map((provider_id) => ({
    provider_id,
    revision,
    saved_state: 'disconnected',
    credential_storage: 'unknown',
    has_recovery: false,
    expires_at: null,
    runtime_state: 'unknown',
  })) as SubscriptionAccountsSnapshot['accounts'],
};
const flow: SubscriptionFlowSnapshot = {
  flow_id: '10000000-0000-4000-8000-000000000001',
  server_epoch: '10000000-0000-4000-8000-000000000002',
  provider_id: 'codex',
  provider_revision: revision,
  state: 'waiting',
  method: 'device_code',
  authorization_url: 'https://example.invalid/login',
  device_code: 'SYNTHETIC',
  expires_at: null,
  quiescent: true,
};
function props(
  overrides: Partial<SubscriptionAccountsProps> = {},
): SubscriptionAccountsProps {
  return {
    load: vi.fn().mockResolvedValue(snapshot),
    review: vi.fn<SubscriptionAccountsProps['review']>(async (intent) => ({
      provider_id: intent.provider_id,
      provider_revision: intent.provider_revision,
      operation: intent.operation,
      flow_id: intent.flow_id ?? null,
      server_epoch: intent.server_epoch ?? null,
      action_digest: 'b'.repeat(64),
      nonce: 'original-nonce',
    })),
    apply: vi.fn<SubscriptionAccountsProps['apply']>(
      async (_intent, _review, commandId) => ({
        command_id: commandId,
        status: 'completed',
        accounts: snapshot,
        flow,
      }),
    ),
    readFlow: vi.fn().mockResolvedValue(flow),
    cancel: vi.fn<SubscriptionAccountsProps['cancel']>(async (_flow, id) => ({
      command_id: id,
      status: 'completed',
      accounts: snapshot,
      flow: { ...flow, state: 'cancelled', quiescent: true },
    })),
    cancelStart: vi
      .fn()
      .mockResolvedValue({ ...flow, state: 'draining', quiescent: false }),
    receipt: vi.fn<SubscriptionAccountsProps['receipt']>(
      async (_provider, id) => ({
        command_id: id,
        status: 'uncertain',
        published: false,
        accounts: snapshot,
      }),
    ),
    onSaved: vi.fn(),
    ...overrides,
  };
}
async function startSignIn(p: SubscriptionAccountsProps) {
  fireEvent.click(await screen.findByRole('button', { name: 'Start sign-in' }));
  await waitFor(() => expect(p.apply).toHaveBeenCalledOnce());
}
it('starts subscription sign-in from the compact row action and shows its flow', async () => {
  const p = props({
    compact: true,
    initialProvider: 'codex',
    initialAction: 'connect',
  });
  render(<SubscriptionAccounts {...p} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
  await waitFor(() => expect(p.apply).toHaveBeenCalledOnce());
  expect(vi.mocked(p.apply).mock.calls[0][1].nonce).toBe('original-nonce');
  expect(await screen.findByText('Waiting for you to sign in')).toBeVisible();
  // The device code is shown large with Copy and the steps (U7).
  expect(screen.getByText('SYNTHETIC')).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Copy device code' }),
  ).toBeVisible();
  expect(screen.getByText('Enter this code when it asks.')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Review sign-in' })).toBeNull();
  // A ChatGPT account may need device code login switched on first (F4).
  expect(screen.getByText(/If ChatGPT won’t take the code/)).toHaveTextContent(
    'If ChatGPT won’t take the code, enable device code login in your ChatGPT security settings, then try again. OpenAI’s steps',
  );
  const steps = screen.getByRole('link', { name: 'OpenAI’s steps' });
  expect(steps).toHaveAttribute(
    'href',
    'https://developers.openai.com/codex/auth',
  );
  expect(steps).toHaveAttribute('target', '_blank');
});

it('starts again on the accounts as they are now when something saved them meanwhile', async () => {
  const newer = { ...snapshot, revision: 'c'.repeat(64) };
  const p = props({
    compact: true,
    initialProvider: 'codex',
    initialAction: 'connect',
    load: vi.fn().mockResolvedValueOnce(snapshot).mockResolvedValue(newer),
  });
  const review = vi.mocked(p.review);
  const approve = review.getMockImplementation()!;
  review.mockImplementation(async (intent) => {
    // The accounts changed after the panel read them (a code ran out, a list refreshed).
    if (intent.provider_revision === revision)
      throw { code: 'revision_conflict' };
    return approve(intent);
  });
  render(<SubscriptionAccounts {...p} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));

  await waitFor(() => expect(p.apply).toHaveBeenCalledOnce());
  expect(review.mock.calls.map(([intent]) => intent.provider_revision)).toEqual(
    [revision, newer.revision],
  );
  expect(await screen.findByText('Waiting for you to sign in')).toBeVisible();
  expect(screen.queryByText(/changed somewhere else/)).toBeNull();
});

it('follows a waiting ChatGPT sign-in, which the server checks itself, until it connects (B342)', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const p = props({
      compact: true,
      initialProvider: 'codex',
      initialAction: 'connect',
    });
    render(<SubscriptionAccounts {...p} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
    const waiting = await screen.findByText('Waiting for you to sign in');
    const started = vi.mocked(p.readFlow).mock.results.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    await waitFor(() =>
      expect(vi.mocked(p.readFlow).mock.calls.length).toBeGreaterThan(started),
    );
    // Only reads: the server checks the code, so the page sends nothing more.
    expect(p.apply).toHaveBeenCalledTimes(1);
    expect(waiting).toBeVisible();
    const flow = vi.mocked(p.readFlow).mock.calls[0][0];
    vi.mocked(p.readFlow).mockResolvedValue({
      ...flow,
      state: 'connected',
      quiescent: true,
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    expect(
      await screen.findByText('Signed in to ChatGPT / Codex.'),
    ).toBeVisible();
    expect(p.onSaved).toHaveBeenCalled();
    expect(p.apply).toHaveBeenCalledTimes(1);
  } finally {
    vi.useRealTimers();
  }
});
it('a saved sign-in that expired says so and offers Sign in again (B342)', async () => {
  const saved = {
    ...snapshot,
    accounts: snapshot.accounts.map((account) =>
      account.provider_id === 'codex'
        ? {
            ...account,
            saved_state: 'saved',
            expires_at: '2026-10-14T05:32:00+00:00',
          }
        : account,
    ),
  } as SubscriptionAccountsSnapshot;
  const p = props({
    compact: true,
    initialProvider: 'codex',
    initialAction: 'manage',
    signInExpired: true,
    load: vi.fn().mockResolvedValue(saved),
  });
  render(<SubscriptionAccounts {...p} />);
  expect(
    await screen.findByRole('button', { name: 'Sign in again' }),
  ).toBeVisible();
  expect(screen.getByText(/Sign-in expired/)).toBeVisible();
  expect(screen.queryByText(/Expires/)).toBeNull();
});
it('a saved sign-in its card says is not signed in says Not signed in too (R1)', async () => {
  // 5.4.1 real-user test: an unreadable ChatGPT sign-in (a copied profile folder) showed Connected · Expires.
  const saved = {
    ...snapshot,
    accounts: snapshot.accounts.map((account) =>
      account.provider_id === 'codex'
        ? {
            ...account,
            saved_state: 'saved',
            expires_at: '2099-10-14T05:32:00+00:00',
          }
        : account,
    ),
  } as SubscriptionAccountsSnapshot;
  const p = props({
    compact: true,
    initialProvider: 'codex',
    initialAction: 'connect',
    connectedHere: false,
    load: vi.fn().mockResolvedValue(saved),
  });
  render(<SubscriptionAccounts {...p} />);
  expect(await screen.findByText('Not signed in')).toBeVisible();
  expect(screen.queryByText(/^Signed in/)).toBeNull();
  expect(screen.queryByText(/Expires/)).toBeNull();
});
it('a sign-in that connects in the dialog says Signed in, not the card’s Not signed in (S11)', async () => {
  // 5.5.1 real-user test: right after a ChatGPT sign-in, "Signed in … / Not connected" until the dialog closed.
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const saved = {
      ...snapshot,
      accounts: snapshot.accounts.map((account) =>
        account.provider_id === 'codex'
          ? { ...account, saved_state: 'saved' }
          : account,
      ),
    } as SubscriptionAccountsSnapshot;
    const p = props({
      compact: true,
      initialProvider: 'codex',
      initialAction: 'connect',
      connectedHere: false,
      load: vi.fn().mockResolvedValue(saved),
    });
    render(<SubscriptionAccounts {...p} />);
    expect(await screen.findByText('Not signed in')).toBeVisible();
    fireEvent.click(
      await screen.findByRole('button', { name: 'Sign in again' }),
    );
    await screen.findByText('Waiting for you to sign in');
    const started = (await vi.mocked(p.apply).mock.results[0].value).flow;
    vi.mocked(p.readFlow).mockResolvedValue({
      ...started,
      state: 'connected',
      quiescent: true,
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    expect(
      await screen.findByText('Signed in to ChatGPT / Codex.'),
    ).toBeVisible();
    expect(screen.getByText('Signed in')).toBeVisible();
    expect(screen.queryByText('Not signed in')).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});
it('an expired Grok sign-in that is renewed closes on Signed in, with pasting only a fallback and no Expires hour', async () => {
  // The owner's 5.5.2 report: "it shows Reconnect again, but it actually connects". Grok's loopback page
  // finishes the sign-in by itself, and the dialog kept the card's "Sign-in expired" from when it opened.
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const saved = {
      ...snapshot,
      accounts: snapshot.accounts.map((account) =>
        account.provider_id === 'xai_oauth'
          ? {
              ...account,
              saved_state: 'saved',
              expires_at: new Date(Date.now() + 3_600_000).toISOString(),
            }
          : account,
      ),
    } as SubscriptionAccountsSnapshot;
    const grok: SubscriptionFlowSnapshot = {
      ...flow,
      provider_id: 'xai_oauth',
      method: 'loopback',
      device_code: null,
    };
    const p = props({
      compact: true,
      initialProvider: 'xai_oauth',
      initialAction: 'connect',
      signInExpired: true,
      connectedHere: true,
      onClose: vi.fn(),
      load: vi.fn().mockResolvedValue(saved),
      apply: vi.fn<SubscriptionAccountsProps['apply']>(
        async (_intent, _review, commandId) => ({
          command_id: commandId,
          status: 'completed',
          accounts: saved,
          flow: grok,
        }),
      ),
    });
    render(<SubscriptionAccounts {...p} />);
    expect(await screen.findByText('Sign-in expired')).toBeVisible();
    fireEvent.click(
      await screen.findByRole('button', { name: 'Sign in again' }),
    );
    await screen.findByText('Waiting for you to sign in');
    // One thing to press, and one way out while it waits: Cancel sign-in, no Close beside it.
    expect(screen.getByRole('link', { name: /Open sign-in page/ })).toHaveClass(
      'primary',
    );
    expect(
      screen.getByRole('button', { name: 'Cancel sign-in' }),
    ).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Close' })).toBeNull();
    // Grok's own page finishes here by itself: pasting is only the way out when it doesn't.
    const field = 'Authorization code or callback URL';
    expect(screen.queryByLabelText(field)).toBeNull();
    fireEvent.click(
      screen.getByRole('button', { name: 'Didn’t work? Paste the code' }),
    );
    expect(screen.getByLabelText(field)).toBeVisible();
    const connected = { ...grok, state: 'connected', quiescent: true } as const;
    vi.mocked(p.readFlow).mockResolvedValue(connected);
    vi.mocked(p.apply).mockImplementation(
      async (_intent, _review, commandId) => ({
        command_id: commandId,
        status: 'completed',
        accounts: saved,
        flow: connected,
      }),
    );
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    // Signed in: the dialog closes, and the card behind it says Signed in.
    await waitFor(() => expect(p.onClose).toHaveBeenCalledOnce());
    expect(screen.getByText('Signed in')).toBeVisible(); // No hour: the sign-in renews itself.
    expect(screen.queryByText(/Expires/)).toBeNull();
    expect(screen.queryByText('Sign-in expired')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Sign in again' })).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});
it('Check now appears on a ChatGPT sign-in only once its own checking stops, and reads it (U4, B357)', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const p = props({
      compact: true,
      initialProvider: 'codex',
      initialAction: 'connect',
    });
    render(<SubscriptionAccounts {...p} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
    await screen.findByText('Waiting for you to sign in');
    // Row-Bot checks by itself: one status line, nothing to press but Cancel.
    expect(screen.queryByRole('button', { name: 'Check now' })).toBeNull();
    expect(screen.queryByText(/sign-in started/)).toBeNull();
    expect(screen.queryByText('Not signed in')).toBeNull();
    const flow = (await vi.mocked(p.apply).mock.results[0].value).flow;
    vi.mocked(p.readFlow).mockRejectedValueOnce({
      code: 'dependency_unavailable',
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    vi.mocked(p.readFlow).mockResolvedValue({
      ...flow,
      state: 'connected',
      quiescent: true,
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Check now' }));
    expect(
      await screen.findByText('Signed in to ChatGPT / Codex.'),
    ).toBeVisible();
    // A read, never a Check command whose revision the server's finish moved.
    expect(p.review).toHaveBeenCalledTimes(1);
    expect(p.apply).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('alert')).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});
it('keeps an active sign-in attached to its provider when another row is opened', async () => {
  const session = new SubscriptionAccountsSession();
  const p = props({
    session,
    compact: true,
    initialProvider: 'codex',
    initialAction: 'connect',
  });
  const first = render(<SubscriptionAccounts {...p} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
  await screen.findByText('Waiting for you to sign in');
  first.unmount();
  render(
    <SubscriptionAccounts
      {...p}
      initialProvider="xai_oauth"
      initialAction="disconnect"
    />,
  );
  expect(
    screen.getByText(/Finish or cancel this sign-in before opening xAI Grok/),
  ).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Disconnect' })).toBeNull();
  expect(vi.mocked(p.apply).mock.calls).toHaveLength(1);
  session.dispose();
});
it('keeps secondary account actions collapsed at rest while loading passively', async () => {
  const p = props({ collapsedAtRest: true });
  render(<SubscriptionAccounts {...p} />);
  const disclosure = screen
    .getByText('Subscription accounts')
    .closest('details');
  expect(disclosure).not.toHaveAttribute('open');
  await waitFor(() => expect(p.load).toHaveBeenCalledOnce());
  expect(p.review).not.toHaveBeenCalled();
});

it('loads saved state passively and sends one exact command on click', async () => {
  const p = props();
  render(<SubscriptionAccounts {...p} />);
  await screen.findByText(/Saved status:/);
  expect(p.review).not.toHaveBeenCalled();
  expect(p.apply).not.toHaveBeenCalled();
  expect(p.readFlow).not.toHaveBeenCalled();
  await startSignIn(p);
  await screen.findByRole('link', { name: 'Open ChatGPT / Codex sign-in' });
  expect(p.apply).toHaveBeenCalledTimes(1);
  expect(vi.mocked(p.apply).mock.calls[0][1].nonce).toBe('original-nonce');
  expect(p.readFlow).not.toHaveBeenCalled();
  expect(screen.getByLabelText('Device code')).toHaveValue('SYNTHETIC');
  fireEvent.click(screen.getByRole('button', { name: 'Read sign-in status' }));
  await waitFor(() => expect(p.readFlow).toHaveBeenCalledTimes(1));
  expect(p.apply).toHaveBeenCalledTimes(1);
});
it('retains an unsent private code across remount and allows editing', async () => {
  const session = new SubscriptionAccountsSession();
  const xai: SubscriptionFlowSnapshot = {
    ...flow,
    provider_id: 'xai_oauth',
    method: 'loopback',
    device_code: null,
  };
  const p = props({
    session,
    apply: vi.fn<SubscriptionAccountsProps['apply']>(
      async (_intent, _review, commandId) => ({
        command_id: commandId,
        status: 'completed',
        accounts: snapshot,
        flow: xai,
      }),
    ),
  });
  const view = render(<SubscriptionAccounts {...p} />);
  await screen.findByText(/Saved status:/);
  fireEvent.change(screen.getByLabelText('Subscription provider'), {
    target: { value: 'xai_oauth' },
  });
  await startSignIn(p);
  fireEvent.change(
    await screen.findByLabelText('Authorization code or callback URL'),
    { target: { value: 'synthetic-private-code' } },
  );
  view.unmount();
  render(<SubscriptionAccounts {...p} />);
  expect(
    screen.getByLabelText('Authorization code or callback URL'),
  ).toHaveValue('synthetic-private-code');
  expect(session.hasRetained()).toBe(true);
  fireEvent.change(
    screen.getByLabelText('Authorization code or callback URL'),
    {
      target: { value: 'replacement-code' },
    },
  );
  expect(
    screen.getByRole('button', { name: 'Connect with code' }),
  ).toBeEnabled();
  expect(p.apply).toHaveBeenCalledOnce(); // the start; the code was never sent
  session.dispose();
});
it('retains an uncertain original receipt and locks input without resending', async () => {
  const session = new SubscriptionAccountsSession();
  const p = props({
    session,
    apply: vi
      .fn<SubscriptionAccountsProps['apply']>()
      .mockRejectedValue({ code: 'operation_uncertain' }),
  });
  const view = render(<SubscriptionAccounts {...p} />);
  await startSignIn(p);
  await screen.findByRole('button', { name: 'Check account' });
  const id = vi.mocked(p.apply).mock.calls[0][2];
  view.unmount();
  render(<SubscriptionAccounts {...p} />);
  expect(screen.getByRole('button', { name: 'Start sign-in' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Check account' }));
  await waitFor(() =>
    expect(p.receipt).toHaveBeenCalledWith(
      'codex',
      id,
      expect.any(AbortSignal),
    ),
  );
  expect(p.apply).toHaveBeenCalledTimes(1);
  expect(session.hasRetained()).toBe(true);
  session.dispose();
});
it('a Start refused by a locked keychain says why and offers Connect and Close again (B413)', async () => {
  const session = new SubscriptionAccountsSession();
  const p = props({
    session,
    compact: true,
    initialProvider: 'codex',
    initialAction: 'connect',
    apply: vi
      .fn<SubscriptionAccountsProps['apply']>()
      .mockRejectedValue({ code: 'subscription_storage_unavailable' }),
  });
  const view = render(<SubscriptionAccounts {...p} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));

  expect(await screen.findByRole('alert')).toHaveTextContent(
    /keychain is locked or unavailable/,
  );
  expect(screen.queryByText(/couldn't confirm/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Check again' })).toBeNull();
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Connect' })).toBeEnabled(),
  );
  expect(screen.getByRole('button', { name: 'Close' })).toBeEnabled();
  expect(session.hasRetained()).toBe(false);

  // Closed and opened again (the keychain unlocked meanwhile), Connect tries again.
  view.unmount();
  render(<SubscriptionAccounts {...p} />);
  vi.mocked(p.apply).mockImplementationOnce(
    async (_intent, _review, commandId) => ({
      command_id: commandId,
      status: 'completed',
      accounts: snapshot,
      flow,
    }),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Connect' }));
  expect(await screen.findByText('Waiting for you to sign in')).toBeVisible();
  expect(p.apply).toHaveBeenCalledTimes(2);
  session.dispose();
});
it('a Start whose outcome is unknown keeps it to check, with Close held (B413)', async () => {
  const session = new SubscriptionAccountsSession();
  const p = props({
    session,
    compact: true,
    initialProvider: 'codex',
    initialAction: 'connect',
    apply: vi
      .fn<SubscriptionAccountsProps['apply']>()
      .mockRejectedValue({ code: 'network_unavailable' }),
  });
  render(<SubscriptionAccounts {...p} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));

  expect(await screen.findByText(/couldn't confirm that/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Check again' })).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Connect' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Close' })).toBeDisabled();
  expect(session.hasRetained()).toBe(true);
  session.dispose();
});
it('supports explicit cancel while a login check is still running', async () => {
  let reject!: (reason: unknown) => void;
  const p = props();
  // ChatGPT's check reads the sign-in (the server checks the code itself).
  vi.mocked(p.readFlow).mockImplementationOnce(
    () =>
      new Promise((_resolve, deny) => {
        reject = deny;
      }),
  );
  render(<SubscriptionAccounts {...p} />);
  await startSignIn(p);
  await screen.findByRole('link', { name: 'Open ChatGPT / Codex sign-in' });
  fireEvent.click(screen.getByRole('button', { name: 'Check login' }));
  await waitFor(() => expect(p.readFlow).toHaveBeenCalledTimes(1));
  fireEvent.click(screen.getByRole('button', { name: 'Cancel sign-in' }));
  await waitFor(() => expect(p.cancel).toHaveBeenCalledTimes(1));
  await act(async () => reject({ code: 'subscription_cancelled' }));
  expect(p.apply).toHaveBeenCalledTimes(1);
  expect(screen.getByText('Sign-in is cancelled.')).toBeVisible();
});
it('purges private intent on authentication disposal and ignores late success', async () => {
  let resolve!: (
    result: Awaited<ReturnType<SubscriptionAccountsProps['apply']>>,
  ) => void;
  const session = new SubscriptionAccountsSession();
  const p = props({
    session,
    apply: vi.fn<SubscriptionAccountsProps['apply']>(
      () =>
        new Promise<Awaited<ReturnType<SubscriptionAccountsProps['apply']>>>(
          (done) => {
            resolve = done;
          },
        ),
    ),
  });
  render(<SubscriptionAccounts {...p} />);
  await startSignIn(p);
  const id = vi.mocked(p.apply).mock.calls[0][2];
  act(() => session.dispose());
  await act(async () =>
    resolve({ command_id: id, status: 'completed', accounts: snapshot, flow }),
  );
  expect(p.onSaved).not.toHaveBeenCalled();
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
  expect(session.hasRetained()).toBe(false);
});
it('never exposes an active link for an invalid login URL', async () => {
  const p = props({
    apply: vi.fn<SubscriptionAccountsProps['apply']>(async (_a, _r, id) => ({
      command_id: id,
      status: 'completed',
      accounts: snapshot,
      flow: { ...flow, authorization_url: 'javascript:alert(1)' },
    })),
  });
  render(<SubscriptionAccounts {...p} />);
  await startSignIn(p);
  await screen.findByText(/Sign-in: waiting/);
  expect(screen.queryByRole('link')).not.toBeInTheDocument();
});

it('recovers only the immutable original reviewed command after explicit request', async () => {
  const p = props();
  vi.mocked(p.apply).mockRejectedValueOnce({ code: 'operation_uncertain' });
  render(<SubscriptionAccounts {...p} />);
  await startSignIn(p);
  await screen.findByRole('button', {
    name: 'Recover original account action',
  });
  const original = vi.mocked(p.apply).mock.calls[0];
  fireEvent.click(
    screen.getByRole('button', { name: 'Recover original account action' }),
  );
  await screen.findByRole('link', { name: 'Open ChatGPT / Codex sign-in' });
  expect(p.apply).toHaveBeenCalledTimes(2);
  expect(vi.mocked(p.apply).mock.calls[1]).toEqual(original);
  expect(p.review).toHaveBeenCalledTimes(1);
});

it('can cancel the original Start before its public flow handle arrives', async () => {
  let reject!: (reason: unknown) => void;
  const p = props({
    apply: vi.fn<SubscriptionAccountsProps['apply']>(
      () =>
        new Promise<Awaited<ReturnType<SubscriptionAccountsProps['apply']>>>(
          (_resolve, deny) => {
            reject = deny;
          },
        ),
    ),
  });
  render(<SubscriptionAccounts {...p} />);
  await startSignIn(p);
  const id = vi.mocked(p.apply).mock.calls[0][2];
  fireEvent.click(screen.getByRole('button', { name: 'Cancel sign-in' }));
  await waitFor(() => expect(p.cancelStart).toHaveBeenCalledWith(id));
  await act(async () => reject({ code: 'subscription_cancelled' }));
  expect(screen.getByText(/Sign-in: draining/)).toBeInTheDocument();
  expect(p.apply).toHaveBeenCalledTimes(1);
});

it('reports successful publication when cancellation arrives after connection', async () => {
  const p = props({
    cancel: vi.fn<SubscriptionAccountsProps['cancel']>(async (_flow, id) => ({
      command_id: id,
      status: 'completed',
      accounts: snapshot,
      flow: { ...flow, state: 'connected', quiescent: false },
    })),
  });
  render(<SubscriptionAccounts {...p} />);
  await startSignIn(p);
  await screen.findByRole('link', { name: 'Open ChatGPT / Codex sign-in' });
  fireEvent.click(screen.getByRole('button', { name: 'Cancel sign-in' }));
  await screen.findByText('Sign-in completed before cancellation.');
  expect(screen.queryByText('Sign-in is cancelled.')).not.toBeInTheDocument();
  expect(screen.getByText(/Sign-in: connected/)).toBeInTheDocument();
});

it('starts at once for a hosted first run, says its one line, and offers a new code when it expires (U3)', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const beforeStart = vi.fn();
    const onStarted = vi.fn();
    const p = props({
      compact: true,
      autoStart: true,
      remote: true,
      initialProvider: 'codex',
      initialAction: 'connect',
      guide: 'Paste the code and approve.',
      beforeStart,
      onStarted,
    });
    const { rerender } = render(<SubscriptionAccounts {...p} />);
    expect(
      await screen.findByText('Paste the code and approve.'),
    ).toBeVisible();
    expect(p.apply).toHaveBeenCalledOnce();
    expect(onStarted).toHaveBeenCalledWith(flow);
    expect(screen.queryByText('Enter this code when it asks.')).toBeNull();
    rerender(<SubscriptionAccounts {...p} />);
    expect(p.apply).toHaveBeenCalledOnce();

    // The code ran out: Row-Bot's own check finds it, and one button gets a
    // new one, copied from its own click.
    vi.mocked(p.readFlow).mockResolvedValue({ ...flow, state: 'expired' });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    fireEvent.click(
      await screen.findByRole('button', { name: 'Get a new code' }),
    );
    expect(beforeStart).toHaveBeenCalledOnce();
    await waitFor(() => expect(p.apply).toHaveBeenCalledTimes(2));
  } finally {
    vi.useRealTimers();
  }
});

it('tells a browser on another device what to paste for Grok (H5)', async () => {
  const grok = {
    ...flow,
    provider_id: 'xai_oauth',
    method: 'loopback',
    device_code: null,
  } as SubscriptionFlowSnapshot;
  const p = props({
    compact: true,
    remote: true,
    initialProvider: 'xai_oauth',
    initialAction: 'connect',
    apply: vi.fn<SubscriptionAccountsProps['apply']>(async (_i, _r, id) => ({
      command_id: id,
      status: 'completed',
      accounts: snapshot,
      flow: grok,
    })),
  });
  render(<SubscriptionAccounts {...p} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
  expect(
    await screen.findByText(
      'Sign in on the page that opens. It then sends you to a page that doesn’t load: copy that page’s address from the address bar and paste it below.',
    ),
  ).toBeVisible();
  const field = screen.getByLabelText('Address of the page that didn’t load');
  expect(field).toBeVisible();
  expect(screen.queryByText(/Row-Bot notices when you're done/)).toBeNull();
  // An address from another sign-in is refused unread: it says so, and the
  // right one can be pasted at once.
  vi.mocked(p.apply).mockRejectedValueOnce({
    code: 'subscription_callback_invalid',
    status: 409,
  });
  fireEvent.change(field, {
    target: { value: 'http://127.0.0.1:56121/callback?code=x&state=old' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Connect with code' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'That address isn’t from this sign-in.',
  );
  expect(screen.queryByRole('button', { name: 'Check again' })).toBeNull();
  fireEvent.change(field, {
    target: { value: 'http://127.0.0.1:56121/callback?code=y&state=s' },
  });
  expect(
    screen.getByRole('button', { name: 'Connect with code' }),
  ).toBeEnabled();
});

it('opens the sign-in page from the window that pressed Connect, and clears one Row-Bot no longer has (V3)', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const platform = {
      openExternal: vi.fn(async () => ({ status: 'ok', value: null })),
    } as unknown as ClientPlatform;
    const p = props({
      compact: true,
      initialProvider: 'codex',
      initialAction: 'connect',
    });
    render(
      <RuntimeContext.Provider value={{ platform } as never}>
        <SubscriptionAccounts {...p} />
      </RuntimeContext.Provider>,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Connect' }));
    await screen.findByText('Waiting for you to sign in');
    expect(platform.openExternal).toHaveBeenCalledWith(
      'https://example.invalid/login',
    );
    // Row-Bot restarted meanwhile: the sign-in is gone, so Connect is back.
    vi.mocked(p.readFlow).mockRejectedValue({
      code: 'subscription_flow_unavailable',
      status: 409,
    });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    expect(
      await screen.findByText(
        'That sign-in has ended. Connect to start a new one.',
      ),
    ).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.getByRole('button', { name: 'Connect' })).toBeEnabled();
  } finally {
    vi.useRealTimers();
  }
});

it('says Back, not Close, where it returns to a list of choices (first run)', async () => {
  const session = new SubscriptionAccountsSession();
  const onClose = vi.fn();
  render(
    <SubscriptionAccounts
      {...props({
        session,
        compact: true,
        initialProvider: 'codex',
        initialAction: 'connect',
      })}
      onClose={onClose}
      closeLabel="Back"
    />,
  );
  fireEvent.click(await screen.findByRole('button', { name: 'Back' }));
  expect(onClose).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('button', { name: 'Close' })).toBeNull();
  session.dispose();
});

it('the official ChatGPT sign-in says Continue with ChatGPT and what it sends OpenAI (C1)', async () => {
  const p = props({
    compact: true,
    initialProvider: 'chatgpt_siwc',
    initialAction: 'connect',
  });
  render(<SubscriptionAccounts {...p} />);
  const button = await screen.findByRole('button', {
    name: 'Continue with ChatGPT',
  });
  expect(
    screen.getByText(
      "Signing in sends OpenAI a random ID for this Row-Bot install, as their programme requires. It isn't your email and isn't Row-Bot telemetry.",
    ),
  ).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Connect' })).toBeNull();
  fireEvent.click(button);
  await waitFor(() => expect(p.apply).toHaveBeenCalledOnce());
  expect(vi.mocked(p.apply).mock.calls[0][0]).toMatchObject({
    provider_id: 'chatgpt_siwc',
    operation: 'start',
  });
});

it('the Codex sign-in carries none of the official programme’s words (C1)', async () => {
  render(
    <SubscriptionAccounts
      {...props({
        compact: true,
        initialProvider: 'codex',
        initialAction: 'connect',
      })}
    />,
  );
  expect(await screen.findByRole('button', { name: 'Connect' })).toBeVisible();
  expect(
    screen.queryByText(/Continue with ChatGPT|Sign in with ChatGPT|random ID/),
  ).toBeNull();
});

it('on the person’s own server the official sign-in is pasted back, and says the easier way (C1)', async () => {
  const official = {
    ...flow,
    provider_id: 'chatgpt_siwc',
    method: 'loopback',
    device_code: null,
  } as SubscriptionFlowSnapshot;
  const p = props({
    compact: true,
    remote: true,
    initialProvider: 'chatgpt_siwc',
    initialAction: 'connect',
    apply: vi.fn<SubscriptionAccountsProps['apply']>(async (_i, _r, id) => ({
      command_id: id,
      status: 'completed',
      accounts: snapshot,
      flow: official,
    })),
  });
  render(<SubscriptionAccounts {...p} />);
  fireEvent.click(
    await screen.findByRole('button', { name: 'Continue with ChatGPT' }),
  );
  expect(
    await screen.findByText(
      "Sign in on the page that opens. If the browser ends on a page that doesn't load, copy its address and paste it here.",
    ),
  ).toBeVisible();
  expect(
    screen.getByText('Signing in on the computer Row-Bot runs on is easier.'),
  ).toBeVisible();
  expect(
    screen.getByLabelText('Address of the page that didn’t load'),
  ).toBeVisible();
  expect(screen.queryByText(/Row-Bot notices when you're done/)).toBeNull();
});
