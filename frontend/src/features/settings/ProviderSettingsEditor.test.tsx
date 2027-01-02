import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import type { ProviderSettingsSnapshot } from '../../api/types';
import { setPlace } from '../../api/place';
import ProviderSettingsEditor from './ProviderSettingsEditor';
import { ProviderSettingsSession } from './provider-settings-sessions';

const snapshot: ProviderSettingsSnapshot = {
  schema_version: 1,
  provider_id: 'openai',
  display_name: 'OpenAI',
  revision: 'a'.repeat(64),
  configured: true,
  source: 'keyring',
  externally_managed: false,
  storage_unavailable: false,
  recovery_available: true,
  runtime_state: 'unknown',
};
function pending<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
function props() {
  return {
    providerId: 'openai',
    load: vi.fn().mockResolvedValue(snapshot),
    review: vi.fn().mockResolvedValue(snapshot),
    apply: vi.fn().mockResolvedValue({ ...snapshot, revision: 'b'.repeat(64) }),
    receipt: vi.fn().mockResolvedValue(null),
    onSaved: vi.fn(),
    onCancel: vi.fn(),
  };
}

it('saves a key from the compact provider dialog with one explicit action', async () => {
  const options = props();
  render(<ProviderSettingsEditor {...options} compact />);
  const input = await screen.findByLabelText('API key');
  fireEvent.change(input, { target: { value: 'synthetic-private-input' } });
  expect(screen.queryByRole('button', { name: 'Review change' })).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'Reload saved status' }),
  ).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Replace key' }));
  await waitFor(() => expect(options.apply).toHaveBeenCalledOnce());
  expect(options.review).toHaveBeenCalledWith(
    'openai',
    snapshot.revision,
    'save',
    'synthetic-private-input',
    expect.any(AbortSignal),
  );
  expect(options.apply).toHaveBeenCalledWith(
    'openai',
    snapshot.revision,
    'save',
    'synthetic-private-input',
    expect.any(String),
  );
  expect(input).toHaveValue('');
  expect(options.onSaved).toHaveBeenCalledOnce();
  expect(document.body.textContent).not.toContain('synthetic-private-input');
});

it('keeps the provider’s name after a save, and says the state once (I1)', async () => {
  const options = {
    ...props(),
    providerId: 'deepseek',
    load: vi.fn().mockResolvedValue({
      ...snapshot,
      provider_id: 'deepseek',
      display_name: 'DeepSeek',
    }),
    review: vi.fn().mockResolvedValue({
      ...snapshot,
      provider_id: 'deepseek',
      display_name: 'DeepSeek',
    }),
    // A save's result names the provider by its id.
    apply: vi.fn().mockResolvedValue({
      ...snapshot,
      provider_id: 'deepseek',
      display_name: 'deepseek',
      revision: 'b'.repeat(64),
    }),
  };
  render(<ProviderSettingsEditor {...options} compact />);
  fireEvent.change(await screen.findByLabelText('API key'), {
    target: { value: 'synthetic-private-input' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Replace key' }));
  await waitFor(() => expect(options.apply).toHaveBeenCalledOnce());
  expect(
    await screen.findByRole('heading', { name: 'DeepSeek API key' }),
  ).toBeVisible();
  // Read out for screen readers, but the visible state line already says it.
  expect(screen.getByText('API key saved.')).toHaveClass('sr-only');
});

it('retains the private draft across a full editor remount', async () => {
  const options = props(),
    session = new ProviderSettingsSession('openai');
  const first = render(
    <ProviderSettingsEditor {...options} session={session} />,
  );
  await enterKey();
  first.unmount();
  render(<ProviderSettingsEditor {...options} session={session} />);
  expect(screen.getByLabelText('New API key')).toHaveValue(
    'synthetic-private-input',
  );
  fireEvent.click(screen.getByRole('button', { name: 'Save key' }));
  await screen.findByText('API key saved.');
  expect(options.load).toHaveBeenCalledOnce();
  expect(options.review).toHaveBeenCalledOnce();
  expect(options.apply).toHaveBeenCalledOnce();
  expect(session.retained()).toBe(false);
});

it('settles an in-flight result after unmount and preserves the original receipt identity on failure', async () => {
  const options = props(),
    session = new ProviderSettingsSession('openai'),
    response = pending<ProviderSettingsSnapshot>();
  options.apply.mockReturnValue(response.promise);
  const first = render(
    <ProviderSettingsEditor {...options} session={session} />,
  );
  await enterAndSave(options);
  const originalId = options.apply.mock.calls[0][4];
  first.unmount();
  await act(async () => response.reject({ code: 'operation_uncertain' }));
  render(<ProviderSettingsEditor {...options} session={session} />);
  expect(screen.getByLabelText('New API key')).toHaveValue('');
  expect(
    screen.getByRole('button', { name: 'Reload saved status' }),
  ).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
  await waitFor(() =>
    expect(options.receipt).toHaveBeenCalledWith(
      'openai',
      originalId,
      expect.any(AbortSignal),
    ),
  );
  expect(options.apply).toHaveBeenCalledOnce();
  expect(options.onSaved).not.toHaveBeenCalled();
  expect(session.canDiscard()).toBe(false);
});

it('updates a retained session after late success without notifying an unmounted view', async () => {
  const options = props(),
    session = new ProviderSettingsSession('openai'),
    response = pending<ProviderSettingsSnapshot>();
  options.apply.mockReturnValue(response.promise);
  const first = render(
    <ProviderSettingsEditor {...options} session={session} />,
  );
  await enterAndSave(options);
  first.unmount();
  await act(async () =>
    response.resolve({ ...snapshot, revision: 'b'.repeat(64) }),
  );
  render(<ProviderSettingsEditor {...options} session={session} />);
  expect(
    screen.queryByRole('button', { name: 'Check again' }),
  ).not.toBeInTheDocument();
  expect(session.retained()).toBe(false);
  expect(options.onSaved).not.toHaveBeenCalled();
  expect(options.load).toHaveBeenCalledOnce();
});

it('does not call a rejected receipt a successful replacement and unlocks fresh review', async () => {
  const options = props(),
    session = new ProviderSettingsSession('openai');
  options.apply.mockRejectedValue({ code: 'revision_conflict' });
  options.receipt.mockResolvedValue({ rejected: true, snapshot });
  render(<ProviderSettingsEditor {...options} session={session} />);
  await enterAndSave(options);
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Check again' })).toBeEnabled(),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
  await screen.findByText(
    'The original change was rejected. Review the current saved status before trying again.',
  );
  expect(options.onSaved).not.toHaveBeenCalled();
  expect(
    screen.getByRole('button', { name: 'Reload saved status' }),
  ).toBeEnabled();
  expect(session.canDiscard()).toBe(true);
});
async function enterKey() {
  fireEvent.change(await screen.findByLabelText('New API key'), {
    target: { value: 'synthetic-private-input' },
  });
}
async function enterAndSave(options: ReturnType<typeof props>) {
  await enterKey();
  fireEvent.click(screen.getByRole('button', { name: 'Save key' }));
  await waitFor(() => expect(options.apply).toHaveBeenCalledOnce());
}

it('loads redacted saved status and saves with one explicit action', async () => {
  const options = props();
  render(<ProviderSettingsEditor {...options} />);
  const input = await screen.findByLabelText('New API key');
  expect(input).toHaveAttribute('type', 'password');
  expect(input).toHaveAttribute('autocomplete', 'new-password');
  expect(input).toHaveValue('');
  expect(options.apply).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Save key' })).toBeDisabled();
  await enterAndSave(options);
  expect(options.review).toHaveBeenCalledWith(
    'openai',
    snapshot.revision,
    'save',
    'synthetic-private-input',
    expect.any(AbortSignal),
  );
  expect(document.body.textContent).not.toContain('synthetic-private-input');
  await screen.findByText('API key saved.');
  expect(options.apply).toHaveBeenCalledWith(
    'openai',
    snapshot.revision,
    'save',
    'synthetic-private-input',
    expect.any(String),
  );
  expect(input).toHaveValue('');
  expect(options.onSaved).toHaveBeenCalledOnce();
});

it('coalesces double save and clears password input before awaiting the response', async () => {
  const options = props(),
    response = pending<ProviderSettingsSnapshot>();
  options.apply.mockReturnValue(response.promise);
  render(<ProviderSettingsEditor {...options} />);
  await enterKey();
  const button = screen.getByRole('button', { name: 'Save key' });
  fireEvent.click(button);
  fireEvent.click(button);
  await waitFor(() => expect(options.apply).toHaveBeenCalledOnce());
  expect(screen.getByLabelText('New API key')).toHaveValue('');
  expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
  await act(async () => response.resolve(snapshot));
});

it('keeps uncertain identity and only reads the original receipt without resending the secret', async () => {
  const options = props();
  options.apply.mockRejectedValue(new Error('private backend details'));
  render(<ProviderSettingsEditor {...options} />);
  await enterAndSave(options);
  const receipt = await screen.findByRole('button', {
    name: 'Check again',
  });
  await waitFor(() => expect(receipt).toBeEnabled());
  const identity = options.apply.mock.calls[0][4];
  fireEvent.click(receipt);
  await screen.findByText(
    "Row-Bot can't confirm what happened. Nothing was sent twice.",
  );
  expect(options.receipt).toHaveBeenCalledWith(
    'openai',
    identity,
    expect.any(AbortSignal),
  );
  expect(options.apply).toHaveBeenCalledOnce();
  expect(document.body.textContent).not.toContain('private backend details');
  options.receipt.mockResolvedValue(snapshot);
  fireEvent.click(receipt);
  await screen.findByText(
    'The original change is confirmed. Provider connectivity has not been tested.',
  );
  expect(options.apply).toHaveBeenCalledOnce();
});

it.each(['clear', 'restore'] as const)(
  'applies %s with one click without sending a secret value',
  async (operation) => {
    const options = props();
    render(<ProviderSettingsEditor {...options} />);
    fireEvent.change(await screen.findByLabelText('Credential action'), {
      target: { value: operation },
    });
    expect(screen.queryByLabelText('New API key')).not.toBeInTheDocument();
    const button = screen.getByRole('button', {
      name: operation === 'clear' ? 'Remove key' : 'Restore key',
    });
    fireEvent.click(button);
    await waitFor(() => expect(options.apply).toHaveBeenCalledOnce());
    expect(options.apply.mock.calls[0].slice(0, 4)).toEqual([
      'openai',
      snapshot.revision,
      operation,
      undefined,
    ]);
  },
);

it.each([{ externally_managed: true }, { storage_unavailable: true }])(
  'disables credential changes for unavailable authority %j',
  async (state) => {
    const options = props();
    options.load.mockResolvedValue({ ...snapshot, ...state });
    render(<ProviderSettingsEditor {...options} />);
    expect(await screen.findByLabelText('New API key')).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Save key' })).toBeDisabled();
    expect(options.apply).not.toHaveBeenCalled();
  },
);

it('allows explicit recovery of an unavailable active generation through the existing previous-value owner', async () => {
  const options = props();
  options.load.mockResolvedValue({ ...snapshot, storage_unavailable: true });
  options.review.mockResolvedValue({ ...snapshot, storage_unavailable: true });
  render(<ProviderSettingsEditor {...options} />);
  fireEvent.change(await screen.findByLabelText('Credential action'), {
    target: { value: 'restore' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Restore key' }));
  await waitFor(() => expect(options.apply).toHaveBeenCalledOnce());
  expect(options.apply.mock.calls[0][2]).toBe('restore');
});

it('rejects a stale validation and allows retry with changed input', async () => {
  const options = props();
  options.review.mockResolvedValueOnce({ ...snapshot, revision: 'changed' });
  render(<ProviderSettingsEditor {...options} />);
  fireEvent.change(await screen.findByLabelText('New API key'), {
    target: { value: 'one' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save key' }));
  await screen.findByRole('alert');
  expect(options.apply).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('New API key'), {
    target: { value: 'different' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save key' }));
  await waitFor(() => expect(options.apply).toHaveBeenCalledOnce());
});

it('aborts late provider reads and never applies the previous provider result', async () => {
  const options = props(),
    response = pending<ProviderSettingsSnapshot>();
  options.load.mockReturnValueOnce(response.promise);
  const view = render(<ProviderSettingsEditor {...options} />);
  const firstSignal = options.load.mock.calls[0][1] as AbortSignal;
  options.load.mockResolvedValue({
    ...snapshot,
    provider_id: 'anthropic',
    display_name: 'Anthropic',
  });
  view.rerender(<ProviderSettingsEditor {...options} providerId="anthropic" />);
  await screen.findByRole('heading', { name: 'Anthropic credentials' });
  await act(async () => response.resolve(snapshot));
  expect(firstSignal.aborted).toBe(true);
  expect(screen.queryByText('OpenAI credentials')).not.toBeInTheDocument();
});

it('fences save results after unmount and cancellation before submit never writes', async () => {
  const options = props(),
    response = pending<ProviderSettingsSnapshot>();
  options.apply.mockReturnValue(response.promise);
  const view = render(<ProviderSettingsEditor {...options} />);
  await enterAndSave(options);
  view.unmount();
  await act(async () => response.resolve(snapshot));
  expect(options.onSaved).not.toHaveBeenCalled();
  const next = props();
  render(<ProviderSettingsEditor {...next} />);
  await screen.findByLabelText('New API key');
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(next.onCancel).toHaveBeenCalledOnce();
  expect(next.apply).not.toHaveBeenCalled();
});

it('checks a new key with the provider before saving it and keeps errors in the step (U6)', async () => {
  const options = props();
  const check = vi.fn().mockResolvedValue({
    schema_version: 1,
    state: 'invalid',
    detail: "OpenAI didn't accept this key. Check that you copied all of it.",
  });
  render(
    <ProviderSettingsEditor
      {...options}
      load={vi.fn().mockResolvedValue({ ...snapshot, configured: false })}
      check={check}
      compact
    />,
  );
  expect(
    await screen.findByRole('link', { name: 'Get a key' }),
  ).toHaveAttribute('href', 'https://platform.openai.com/api-keys');
  const input = screen.getByLabelText('API key');
  expect(input).toHaveAccessibleDescription('Starts with sk-');
  fireEvent.change(input, { target: { value: 'pk-wrong-looking-value-1234' } });
  expect(input).toHaveAccessibleDescription(
    "This provider's keys usually start with sk-. Check that you copied the right key.",
  );
  expect(
    screen.getByText(/Saving sends the key to OpenAI to check it/),
  ).toBeVisible();
  fireEvent.change(input, { target: { value: 'sk-synthetic-refused-key' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save key' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    "OpenAI didn't accept this key.",
  );
  expect(check).toHaveBeenCalledWith('openai', 'sk-synthetic-refused-key');
  // Nothing was reviewed or saved, and the key stays for correcting.
  expect(options.review).not.toHaveBeenCalled();
  expect(options.apply).not.toHaveBeenCalled();
  expect(input).toHaveValue('sk-synthetic-refused-key');

  check.mockResolvedValue({
    schema_version: 1,
    state: 'valid',
    detail: 'OpenAI accepted the key.',
  });
  fireEvent.change(input, { target: { value: 'sk-synthetic-good-key' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save key' }));
  await waitFor(() => expect(options.apply).toHaveBeenCalledOnce());
  expect(options.onSaved).toHaveBeenCalledOnce();
});

it('keeps the typed key and saves nothing when the provider couldn’t be asked (U152)', async () => {
  const options = props();
  const detail =
    "Row-Bot couldn't reach OpenAI, so this key wasn't checked or saved. Check your connection and try again.";
  const check = vi
    .fn()
    .mockResolvedValue({ schema_version: 1, state: 'unreachable', detail });
  render(<ProviderSettingsEditor {...options} check={check} compact />);
  const input = await screen.findByLabelText('API key');
  fireEvent.change(input, { target: { value: 'sk-synthetic-offline-key' } });
  fireEvent.click(screen.getByRole('button', { name: 'Replace key' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(detail);
  expect(input).toHaveValue('sk-synthetic-offline-key');
  expect(options.review).not.toHaveBeenCalled();
  expect(options.apply).not.toHaveBeenCalled();
});

it('never checks a custom endpoint key with a public provider', async () => {
  const lab = { ...snapshot, provider_id: 'custom_openai_lab' };
  const options = {
    ...props(),
    review: vi.fn().mockResolvedValue(lab),
    apply: vi.fn().mockResolvedValue({ ...lab, revision: 'b'.repeat(64) }),
  };
  const check = vi.fn();
  render(
    <ProviderSettingsEditor
      {...options}
      providerId="custom_openai_lab"
      load={vi
        .fn()
        .mockResolvedValue({ ...snapshot, provider_id: 'custom_openai_lab' })}
      check={check}
      compact
    />,
  );
  const input = await screen.findByLabelText('API key');
  expect(screen.queryByRole('link', { name: 'Get a key' })).toBeNull();
  fireEvent.change(input, { target: { value: 'synthetic-lab-key' } });
  fireEvent.click(screen.getByRole('button', { name: 'Replace key' }));
  await waitFor(() => expect(options.apply).toHaveBeenCalledOnce());
  expect(check).not.toHaveBeenCalled();
});

afterEach(() => setPlace(null));

it('says a key from the old api_keys.json is there, and OpenCode Go uses the Console key (O2, O6)', async () => {
  const legacy = render(
    <ProviderSettingsEditor
      {...props()}
      load={vi.fn().mockResolvedValue({ ...snapshot, source: 'api_keys' })}
      compact
    />,
  );
  expect(
    await screen.findByText(
      'Connected · Key saved · in api_keys.json (plain text)',
    ),
  ).toBeVisible();
  legacy.unmount();

  render(
    <ProviderSettingsEditor
      {...props()}
      providerId="opencode_go"
      load={vi.fn().mockResolvedValue({
        ...snapshot,
        provider_id: 'opencode_go',
        display_name: 'OpenCode Go',
        source: 'shared',
      })}
      compact
    />,
  );
  expect(
    await screen.findByText('Connected · Uses your OpenCode Console key'),
  ).toBeVisible();
  // Its own key can be saved instead; there is none of its own to clear.
  expect(screen.getByRole('button', { name: 'Save key' })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Remove key' })).toBeNull();
});

it('removes a key at once after one question that names it, or says that it is still there (U135)', async () => {
  const options = props();
  options.apply
    .mockRejectedValueOnce({ code: 'provider_key_not_removed', status: 409 })
    .mockResolvedValueOnce({
      ...snapshot,
      configured: false,
      source: 'unknown',
      revision: 'b'.repeat(64),
    });
  render(<ProviderSettingsEditor {...options} compact />);
  const remove = async () => {
    fireEvent.click(await screen.findByRole('button', { name: 'Remove key' }));
    const question = await screen.findByRole('dialog', {
      name: 'Remove the OpenAI API key?',
    });
    expect(question).toHaveTextContent('This can’t be undone');
    return question;
  };
  fireEvent.click(
    within(await remove()).getByRole('button', { name: 'Cancel' }),
  );
  expect(options.review).not.toHaveBeenCalled();

  fireEvent.click(
    within(await remove()).getByRole('button', { name: 'Remove' }),
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(
    "The key couldn't be removed. It's still saved and in use.",
  );
  expect(screen.getByText(/^Connected/)).toBeVisible();
  // Nothing happened, so there is nothing to check: it can be pressed again.
  expect(screen.queryByRole('button', { name: 'Check again' })).toBeNull();

  fireEvent.click(
    within(await remove()).getByRole('button', { name: 'Remove' }),
  );
  expect(await screen.findByText('API key removed.')).toBeVisible();
  expect(screen.getByText(/No saved key/)).toBeVisible();
  expect(options.apply.mock.calls[1].slice(2, 4)).toEqual(['clear', undefined]);
});

it('says where a saved key is kept: this computer’s keychain, or encrypted on the server (U7)', async () => {
  const show = () =>
    render(
      <ProviderSettingsEditor
        {...props()}
        load={vi
          .fn()
          .mockResolvedValue({ ...snapshot, source: 'encrypted_file' })}
        compact
      />,
    );
  const desktop = show();
  expect(
    await screen.findByText(
      "Saving sends the key to OpenAI to check it, then keeps it in this computer's keychain.",
    ),
  ).toBeVisible();
  expect(
    screen.getByText('Connected · Key saved · encrypted on this device'),
  ).toBeVisible();
  desktop.unmount();
  setPlace({ kind: 'hosted', host_name: 'PikaPods' });
  const hosted = show();
  expect(
    await screen.findByText(
      'Saving sends the key to OpenAI to check it, then keeps it encrypted on your Row-Bot server at PikaPods.',
    ),
  ).toBeVisible();
  expect(
    screen.getByText(
      'Connected · Key saved · encrypted on your Row-Bot server',
    ),
  ).toBeVisible();
  hosted.unmount();
  setPlace({ kind: 'server' });
  show();
  expect(
    await screen.findByText(
      'Saving sends the key to OpenAI to check it, then keeps it encrypted on the computer Row-Bot runs on.',
    ),
  ).toBeVisible();
});

it.each([
  [
    'martllm',
    'MartLLM',
    "MartLLM runs your requests on sellers' provider accounts. A seller may be able to read what you send.",
  ],
  [
    'trustedrouter',
    'TrustedRouter',
    "Your requests go to TrustedRouter, which passes them to the model's provider.",
  ],
  [
    'aiapi_network',
    'AI API',
    'Your requests go to AI API (aiapi.network), which sends them to independent AI providers. They run the models or pass requests on to other companies.',
  ],
])(
  'shows a provider’s notice before its key is saved, and only for that provider: %s',
  async (providerId, name, words) => {
    const router = {
      ...snapshot,
      provider_id: providerId,
      display_name: name,
      configured: false,
    };
    const options = {
      ...props(),
      providerId,
      load: vi.fn().mockResolvedValue(router),
      review: vi.fn().mockResolvedValue(router),
    };
    const { unmount } = render(<ProviderSettingsEditor {...options} compact />);
    await screen.findByLabelText('API key');
    expect(screen.getByText(words)).toHaveAttribute(
      'data-provider-notice',
      'true',
    );
    unmount();

    render(<ProviderSettingsEditor {...props()} compact />);
    await screen.findByLabelText('API key');
    expect(document.querySelector('[data-provider-notice]')).toBeNull();
  },
);
