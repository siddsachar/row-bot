import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import ChannelSettings, {
  createChannelSettingsSession,
  type ChannelPage,
  type ChannelReceipt,
} from './ChannelSettings';
import { SLACK_SCOPES, type slackManifest } from './connect-guides';

const revision = 'a'.repeat(64);
const page: ChannelPage = {
  schema_version: 1,
  total: 1,
  truncated: false,
  items: [
    {
      schema_version: 1,
      channel_id: 'slack',
      display_name: 'Synthetic Slack',
      source: { kind: 'core', label: '' },
      revision,
      configured: true,
      running: false,
      activity: 'within_hour',
      activity_history: [{ kind: 'last_inbound', recency: 'within_hour' }],
      fields: [
        {
          key: 'bot_token',
          label: 'Bot token',
          field_type: 'password',
          storage: 'env',
          help_text: 'Saved securely',
          configured: true,
          source: 'channel keyring',
          fingerprint: 'fp:synthetic',
          externally_managed: false,
          writable: true,
        },
      ],
      paired_identities: [
        {
          identity_id: 'b'.repeat(64),
          display_name: 'Synthetic person',
          hint: '…3456',
        },
      ],
      capabilities: ['streaming', 'buttons'],
      availability: {
        configuration: 'available',
        lifecycle: 'available',
        pairing: 'available',
        monitor: 'available',
      },
    },
  ],
};

async function openMenu(trigger: HTMLElement) {
  fireEvent.pointerDown(trigger, { button: 0 });
  return screen.findAllByRole('menuitem');
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

function options() {
  return {
    session: createChannelSettingsSession(),
    load: vi.fn().mockResolvedValue(page),
    review: vi.fn().mockImplementation(async (payload) => ({
      channel_id: payload.channel_id,
      revision: payload.revision,
      operation: payload.operation,
      field_key: payload.field_key,
      identity_id: payload.identity_id,
      action_digest: 'c'.repeat(64),
    })),
    execute: vi.fn().mockImplementation(async (command) => ({
      command_id: command.command_id,
      status: 'completed',
      operation: command.payload.operation,
      channel: page.items[0],
    })),
  };
}

async function openSyntheticChannel() {
  const disclosure = await screen.findByLabelText('Synthetic Slack channel');
  const summary = disclosure.querySelector('summary');
  expect(summary).not.toBeNull();
  fireEvent.click(summary!);
  expect(disclosure).toHaveAttribute('open');
}

it('loads only redacted passive status and does not review or execute', async () => {
  const props = options();
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  expect(
    screen.getByText(/Last message in: within the last hour/),
  ).toBeVisible();
  expect(screen.getByText('Saved in your keychain')).toBeVisible();
  // A paired account is a row: its name, and the hint under it.
  const paired = screen.getByRole('region', { name: 'Paired accounts' });
  expect(paired).toHaveTextContent('Synthetic person');
  expect(paired).toHaveTextContent('…3456');
  expect(screen.getByLabelText(/Bot token/)).toHaveValue('');
  // Capabilities read as words, never raw tokens (U59).
  expect(screen.getByText('Text messages only. Buttons too.')).toBeVisible();
  expect(props.load).toHaveBeenCalledTimes(1);
  expect(props.review).not.toHaveBeenCalled();
  expect(props.execute).not.toHaveBeenCalled();
});

it('says what a channel carries in one short line, both ways first', async () => {
  const props = options();
  props.load.mockResolvedValue({
    ...page,
    items: [
      {
        ...page.items[0],
        capabilities: [
          'text_in',
          'text_out',
          'photo_in',
          'photo_out',
          'voice_in',
          'voice_out',
          'document_out',
          'streaming',
          'typing',
          'reactions',
        ],
      },
    ],
  });
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  expect(
    screen.getByText(
      'Messages, plus photos and voice notes both ways; sends files. Reactions too.',
    ),
  ).toBeVisible();
});

it('creates the Slack app from Row-Bot’s manifest, with thread replies one tick away (S1)', async () => {
  render(<ChannelSettings {...options()} />);
  await openSyntheticChannel();
  const manifest = () => {
    const href = screen
      .getByRole('link', { name: /Create the Slack app/ })
      .getAttribute('href')!;
    expect(href).toMatch(
      /^https:\/\/api\.slack\.com\/apps\?new_app=1&manifest_json=/,
    );
    return JSON.parse(
      decodeURIComponent(href.split('manifest_json=')[1]),
    ) as ReturnType<typeof slackManifest>;
  };
  const plain = manifest();
  expect(plain.oauth_config.scopes.bot).toEqual(SLACK_SCOPES);
  expect(plain.settings.event_subscriptions.bot_events).toEqual([
    'app_mention',
    'message.im',
  ]);
  // No public address: Socket Mode, and approval buttons need interactivity.
  expect(plain.settings.socket_mode_enabled).toBe(true);
  expect(plain.settings.interactivity.is_enabled).toBe(true);
  expect(plain.features.app_home.messages_tab_enabled).toBe(true);
  fireEvent.click(
    screen.getByRole('checkbox', { name: /answer replies in a thread/ }),
  );
  const threads = manifest();
  expect(threads.oauth_config.scopes.bot).toEqual(
    expect.arrayContaining(['channels:history', 'groups:history']),
  );
  expect(threads.settings.event_subscriptions.bot_events).toEqual(
    expect.arrayContaining(['message.channels', 'message.groups']),
  );
});

it('says what a saved Slack token reaches, and a token Slack refused stops Connect and stays to fix (S1)', async () => {
  const props = options();
  props.load.mockResolvedValue({
    ...page,
    items: [
      {
        ...page.items[0],
        fields: [
          { ...page.items[0].fields[0], checked_as: '@row_bot in Acme' },
        ],
      },
    ],
  });
  props.execute.mockImplementation(async (command) => ({
    command_id: command.command_id,
    status: 'completed',
    operation: command.payload.operation,
    code: 'channel_secret_rejected',
    detail: 'Slack didn’t accept this bot token (invalid_auth).',
    channel: page.items[0],
  }));
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  expect(
    await screen.findByText('Saved in your keychain · it’s @row_bot in Acme'),
  ).toBeVisible();
  const input = await screen.findByLabelText(/Bot token/);
  fireEvent.change(input, { target: { value: 'xoxb-private-wrong' } });
  fireEvent.click(
    screen.getByRole('button', { name: 'Connect Synthetic Slack' }),
  );
  expect(
    await screen.findByText(/Slack didn’t accept this bot token/),
  ).toBeVisible();
  // Said as a status with its own icon, not a plain line.
  expect(
    screen.getByText(/Slack didn’t accept this bot token/).closest('p'),
  ).toHaveAttribute('data-tone', 'danger');
  // Not started, and the token stays in its field to fix.
  expect(props.execute).toHaveBeenCalledTimes(1);
  expect(input).toHaveValue('xoxb-private-wrong');
  // Said under its field, and cleared once the person changes the value.
  expect(
    input.closest('.stack')?.querySelector('.settings-field-status'),
  ).toHaveTextContent(/Slack didn’t accept this bot token/);
  // While it is refused, its hint gives way to the refusal and Connect waits:
  // the refused value can't be sent again as it is.
  expect(screen.queryByText('Saved securely')).not.toBeInTheDocument();
  const connect = screen.getByRole('button', {
    name: 'Connect Synthetic Slack',
  });
  expect(connect).toBeDisabled();
  fireEvent.click(connect);
  expect(props.execute).toHaveBeenCalledTimes(1);
  fireEvent.change(input, { target: { value: 'xoxb-private-again' } });
  expect(
    screen.queryByText(/Slack didn’t accept this bot token/),
  ).not.toBeInTheDocument();
  expect(screen.getByText('Saved securely')).toBeVisible();
  expect(connect).toBeEnabled();
});

function discord(link: string | null) {
  return {
    ...page,
    items: [
      {
        ...page.items[0],
        channel_id: 'discord',
        display_name: 'Synthetic Discord',
        fields: [
          {
            ...page.items[0].fields[0],
            configured: link !== null,
            checked_link: link,
          },
        ],
      },
    ],
  };
}

async function openDiscord() {
  const disclosure = await screen.findByLabelText('Synthetic Discord channel');
  fireEvent.click(disclosure.querySelector('summary')!);
}

it('builds Discord’s invite from the saved token, and says how to fix a refused start under Connect (S2)', async () => {
  const invite =
    'https://discord.com/oauth2/authorize?client_id=123456789012345678&scope=bot+applications.commands&permissions=309237745728';
  const props = options();
  props.load.mockResolvedValue(discord(null));
  const first = render(<ChannelSettings {...props} />);
  await openDiscord();
  // No token yet: no link to open, and it says where the link comes from.
  expect(
    await screen.findByText('Save the token first, and the link appears here.'),
  ).toBeVisible();
  expect(screen.queryByRole('link', { name: /Invite the bot/ })).toBeNull();
  first.unmount();

  const saved = options();
  saved.load.mockResolvedValue(discord(invite));
  saved.execute.mockImplementation(async (command) => ({
    command_id: command.command_id,
    status: 'completed',
    operation: command.payload.operation,
    code: 'channel_start_failed',
    detail:
      "Discord refused the Message Content intent. In the developer portal, open your app's Bot page, turn on Message Content Intent, save, then connect again.",
    channel: discord(invite).items[0],
  }));
  render(<ChannelSettings {...saved} />);
  await openDiscord();
  expect(
    await screen.findByRole('link', { name: /Invite the bot/ }),
  ).toHaveAttribute('href', invite);
  expect(
    screen.queryByText('Save the token first, and the link appears here.'),
  ).toBeNull();
  fireEvent.click(
    screen.getByRole('button', { name: 'Connect Synthetic Discord' }),
  );
  const note = await screen.findByText(/refused the Message Content intent/);
  expect(note.closest('p')).toHaveAttribute('data-tone', 'danger');
});

function sms(numbers: string[] | null) {
  const field = (key: string, label: string, configured: boolean) => ({
    ...page.items[0].fields[0],
    key,
    label,
    help_text: '',
    configured,
  });
  return {
    ...page,
    items: [
      {
        ...page.items[0],
        channel_id: 'sms',
        display_name: 'SMS',
        configured: false,
        fields: [
          field('account_sid', 'Account SID', numbers !== null),
          field('auth_token', 'Auth token', numbers !== null),
          {
            ...field('phone_number', 'Twilio phone number', false),
            field_type: 'text' as const,
            choices: numbers,
          },
          {
            ...field('user_phone', 'Your phone number', false),
            field_type: 'text' as const,
          },
        ],
        availability: {
          ...page.items[0].availability,
          lifecycle: 'configuration_required' as const,
        },
      },
    ],
  };
}

it('finds the Twilio account’s numbers from the SID and token, then picks one instead of typing it (SMS1)', async () => {
  const props = options();
  props.load
    .mockResolvedValueOnce(sms(null))
    .mockResolvedValue(sms(['+14155550123', '+447700900123']));
  render(<ChannelSettings {...props} />);
  fireEvent.click(
    (await screen.findByLabelText('SMS channel')).querySelector('summary')!,
  );
  // Nothing entered yet: nothing to find the numbers with, and the number can still be typed.
  expect(
    screen.queryByRole('button', { name: 'Find my Twilio numbers' }),
  ).toBeNull();
  expect(screen.getByLabelText(/^Twilio phone number/)).toHaveAttribute(
    'type',
    'text',
  );
  fireEvent.change(screen.getByLabelText(/^Account SID/), {
    target: { value: 'private-sid' },
  });
  fireEvent.change(screen.getByLabelText(/^Auth token/), {
    target: { value: 'private-token' },
  });
  fireEvent.change(screen.getByLabelText(/^Your phone number/), {
    target: { value: '+15550001111' },
  });
  fireEvent.click(
    screen.getByRole('button', { name: 'Find my Twilio numbers' }),
  );
  // It saves only the SID and token: not the person's own number, and it doesn't start.
  await waitFor(() => expect(props.execute).toHaveBeenCalledTimes(2));
  expect(props.review.mock.calls.map(([payload]) => payload)).toEqual([
    expect.objectContaining({
      operation: 'configure',
      field_key: 'account_sid',
    }),
    expect.objectContaining({
      operation: 'configure',
      field_key: 'auth_token',
    }),
  ]);
  const number = await screen.findByRole('combobox', {
    name: /^Twilio phone number/,
  });
  expect(
    within(number)
      .getAllByRole('option')
      .map((option) => option.textContent),
  ).toEqual(['Choose one', '+14155550123', '+447700900123']);
  expect(
    screen.queryByRole('button', { name: 'Find my Twilio numbers' }),
  ).toBeNull();
  fireEvent.change(number, { target: { value: '+447700900123' } });
  fireEvent.click(screen.getByRole('button', { name: 'Connect SMS' }));
  await waitFor(() => expect(props.execute).toHaveBeenCalledTimes(4));
  expect(props.review.mock.calls.slice(2).map(([payload]) => payload)).toEqual([
    expect.objectContaining({
      operation: 'configure',
      field_key: 'phone_number',
      value: '+447700900123',
    }),
    expect.objectContaining({
      operation: 'configure',
      field_key: 'user_phone',
    }),
  ]);
});

it('asks SMS for your own number, with pairing folded under it rather than a step of its own (SMS1)', async () => {
  const props = options();
  props.load.mockResolvedValue(sms(null));
  render(<ChannelSettings {...props} />);
  fireEvent.click(
    (await screen.findByLabelText('SMS channel')).querySelector('summary')!,
  );
  const steps = screen
    .getAllByRole('listitem')
    .map((step) => (step.textContent ?? '').replace(/^\d+/, ''));
  expect(steps.map((text) => text.slice(0, 24))).toEqual([
    'Sign in to Twilio and co',
    'Paste the auth token.Aut',
    'Choose the Twilio number',
    'Paste your own phone num',
    'Connect SMS. Twilio need',
    'Once it runs, send yours',
  ]);
  const pair = screen
    .getByText('Or pair from your phone instead')
    .closest('details')!;
  expect(pair.open).toBe(false);
  expect(screen.getAllByRole('listitem')[3]).toContainElement(pair);
  // A code goes to the running bot, so there is none to get before Connect (F5).
  expect(
    within(pair).getByRole('button', { name: 'Get pairing code for SMS' }),
  ).toBeDisabled();
  expect(within(pair).getByText('Connect SMS first.')).toBeTruthy();
});

it('connects in one click: saves the write-only token, then starts (audit #3)', async () => {
  const props = options();
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  // No Save or Clear per field: one Connect for the whole form.
  expect(screen.queryByRole('button', { name: /^Save Bot token/ })).toBeNull();
  expect(screen.queryByRole('button', { name: /^Clear Bot token/ })).toBeNull();
  const input = await screen.findByLabelText(/Bot token/);
  fireEvent.change(input, { target: { value: 'private-replacement-token' } });
  fireEvent.click(
    screen.getByRole('button', { name: 'Connect Synthetic Slack' }),
  );
  await waitFor(() => expect(props.execute).toHaveBeenCalledTimes(2));
  expect(props.review.mock.calls.map(([payload]) => payload)).toEqual([
    expect.objectContaining({
      operation: 'configure',
      field_key: 'bot_token',
      value: 'private-replacement-token',
    }),
    expect.objectContaining({ operation: 'start', field_key: null }),
  ]);
  expect(
    screen.queryByText('private-replacement-token'),
  ).not.toBeInTheDocument();
  expect(input).toHaveValue('');
  await waitFor(() => expect(props.session.hasRetained()).toBe(false));
});

it('connects a channel not set up yet: saves what was entered, then starts once it can', async () => {
  const props = options();
  const fresh = {
    ...page.items[0],
    configured: false,
    running: false,
    fields: [{ ...page.items[0].fields[0], configured: false }],
    availability: {
      ...page.items[0].availability,
      lifecycle: 'configuration_required' as const,
    },
  };
  const ready = {
    ...fresh,
    revision: 'd'.repeat(64),
    configured: true,
    fields: [{ ...fresh.fields[0], configured: true }],
    availability: { ...fresh.availability, lifecycle: 'available' as const },
  };
  props.load
    .mockResolvedValueOnce({ ...page, items: [fresh] })
    .mockResolvedValue({ ...page, items: [ready] });
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  const connect = screen.getByRole('button', {
    name: 'Connect Synthetic Slack',
  });
  // Nothing entered yet: nothing to connect with.
  expect(connect).toBeDisabled();
  fireEvent.change(await screen.findByLabelText(/Bot token/), {
    target: { value: 'private-first-token' },
  });
  expect(connect).toBeEnabled();
  fireEvent.click(connect);
  await waitFor(() => expect(props.execute).toHaveBeenCalledTimes(2));
  expect(props.review.mock.calls.map(([payload]) => payload)).toEqual([
    expect.objectContaining({ operation: 'configure', field_key: 'bot_token' }),
    expect.objectContaining({ operation: 'start', revision: 'd'.repeat(64) }),
  ]);
});

it('keeps Stop and Remove in the ⋯ menu, asks before a token goes, and offers Save changes once running', async () => {
  const props = options();
  props.load.mockResolvedValue({
    ...page,
    items: [{ ...page.items[0], running: true }],
  });
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  expect(
    screen.queryByRole('button', { name: 'Connect Synthetic Slack' }),
  ).toBeNull();
  fireEvent.change(await screen.findByLabelText(/Bot token/), {
    target: { value: 'private-new-token' },
  });
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();
  await openMenu(
    screen.getByRole('button', { name: 'More for Synthetic Slack' }),
  );
  expect(
    screen.getByRole('menuitem', { name: 'Stop Synthetic Slack' }),
  ).toBeVisible();
  props.execute.mockImplementationOnce(async (command) => ({
    command_id: command.command_id,
    status: 'completed',
    operation: 'configure',
    code: 'channel_secret_not_removed',
  }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Remove Bot token' }));
  const question = await screen.findByRole('dialog', {
    name: 'Remove Synthetic Slack’s Bot token?',
  });
  expect(question).toHaveTextContent('Synthetic Slack stops too.');
  expect(props.review).not.toHaveBeenCalled();
  fireEvent.click(within(question).getByRole('button', { name: 'Remove' }));
  await waitFor(() =>
    expect(props.review).toHaveBeenCalledWith(
      expect.objectContaining({
        operation: 'configure',
        field_key: 'bot_token',
        value: null,
      }),
      expect.any(AbortSignal),
    ),
  );
  expect(await screen.findByText(/It’s still saved and in use/)).toBeVisible();
});

it('retains an uncertain original and checks it without another review', async () => {
  const props = options();
  props.execute
    .mockRejectedValueOnce(Error('synthetic response loss'))
    .mockImplementationOnce(async (command) => ({
      command_id: command.command_id,
      status: 'partial',
      code: 'channel_operation_unconfirmed',
    }));
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  fireEvent.click(
    await screen.findByRole('button', { name: 'Connect Synthetic Slack' }),
  );
  const retry = await screen.findByRole('button', {
    name: 'Check original channel action',
  });
  const original = props.execute.mock.calls[0];
  fireEvent.click(retry);
  await screen.findByText(/outcome is uncertain/);
  expect(props.execute.mock.calls[1]).toEqual(original);
  expect(props.review).toHaveBeenCalledTimes(1);
});

it('after a new sign-in never repeats an unconfirmed action by itself', async () => {
  const props = options();
  props.execute.mockRejectedValue(Error('synthetic response loss'));
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  fireEvent.click(
    await screen.findByRole('button', { name: 'Connect Synthetic Slack' }),
  );
  await screen.findByRole('button', { name: 'Check original channel action' });
  await waitFor(() => expect(props.session.getSnapshot().busy).toBe(''));
  props.load.mockClear();
  act(() => props.session.signedOut());
  expect(await screen.findByText(/This may already be saved/)).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Check original channel action' }),
  ).toBeNull();
  await waitFor(() => expect(props.load).toHaveBeenCalled());
  expect(props.execute).toHaveBeenCalledOnce();
});

it('after a new sign-in keeps a typed setting and drops a typed token', async () => {
  const props = options();
  const channel = page.items[0];
  const secret = channel.fields.find(
    (field) => field.field_type === 'password',
  )!;
  const plain = { ...secret, key: 'plain', field_type: 'text' as const };
  const { session } = props;
  session.update({
    page: { ...page, items: [{ ...channel, fields: [secret, plain] }] },
  });
  session.setDraft(`${channel.channel_id}:${secret.key}`, 'private-token');
  session.setDraft(`${channel.channel_id}:plain`, 'Typed name');
  expect(session.hasRetained()).toBe(true);
  session.signedOut();
  expect(session.getSnapshot().drafts).toEqual({
    [`${channel.channel_id}:plain`]: 'Typed name',
  });
});

it('stops waiting for an action that was cut short, and says where to look', async () => {
  const props = options();
  props.execute
    .mockRejectedValueOnce(Error('synthetic response loss'))
    .mockRejectedValueOnce({ code: 'channel_test_cut_short' });
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  fireEvent.click(
    await screen.findByRole('button', { name: 'Connect Synthetic Slack' }),
  );
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Check original channel action',
    }),
  );
  await screen.findByText(
    'This may have been sent. Check the channel before you try again.',
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Connect Synthetic Slack' }),
  );
  await waitFor(() => expect(props.execute).toHaveBeenCalledTimes(3));
  expect(props.execute.mock.calls[2][0].command_id).not.toBe(
    props.execute.mock.calls[0][0].command_id,
  );
});

it('shows a pairing code after one explicit click', async () => {
  const props = options();
  props.load.mockResolvedValue({
    ...page,
    items: [{ ...page.items[0], running: true }],
  });
  props.execute.mockImplementationOnce(async (command) => ({
    command_id: command.command_id,
    status: 'completed',
    operation: 'pair',
    pairing_code: 'PAIR1234',
  }));
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Get pairing code for Synthetic Slack',
    }),
  );
  expect(await screen.findByText(/PAIR1234/)).toBeVisible();
});

it('uses the opaque identity when reviewing revocation', async () => {
  const props = options();
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Revoke Synthetic person',
    }),
  );
  await waitFor(() => expect(props.review).toHaveBeenCalledTimes(1));
  expect(props.review.mock.calls[0][0]).toMatchObject({
    operation: 'revoke',
    identity_id: 'b'.repeat(64),
    value: null,
  });
  expect(JSON.stringify(props.review.mock.calls[0][0])).not.toContain('3456');
});

it('reports unavailable pairing without inventing an account flow', async () => {
  const props = options();
  props.load.mockResolvedValue({
    ...page,
    items: [
      {
        ...page.items[0],
        source: { kind: 'plugin', label: 'Synthetic plugin' },
        availability: { ...page.items[0].availability, pairing: 'unavailable' },
      },
    ],
  });
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  expect(
    await screen.findByText(/Pairing is not available for this channel/),
  ).toBeVisible();
  expect(
    screen.queryByRole('button', {
      name: 'Get pairing code for Synthetic Slack',
    }),
  ).toBeNull();
});

it('tombstones private drafts and ignores a late execution after auth loss', async () => {
  const props = options();
  const pending = deferred<ChannelReceipt>();
  props.execute.mockReturnValue(pending.promise);
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  fireEvent.change(await screen.findByLabelText(/Bot token/), {
    target: { value: 'private-late-token' },
  });
  fireEvent.click(
    screen.getByRole('button', { name: 'Connect Synthetic Slack' }),
  );
  await waitFor(() => expect(props.execute).toHaveBeenCalledOnce());
  const command = props.execute.mock.calls[0][0];
  act(() => props.session.dispose());
  await act(async () =>
    pending.resolve({
      command_id: command.command_id,
      status: 'completed',
      operation: 'configure',
    }),
  );
  expect(JSON.stringify(props.session.getSnapshot())).not.toContain(
    'private-late-token',
  );
  expect(screen.getByText(/Sign in again/)).toBeVisible();
});

it('rejects malformed oversized pages without retaining rows', async () => {
  const props = options();
  props.load.mockResolvedValue({
    ...page,
    items: Array.from({ length: 51 }, () => page.items[0]),
  });
  render(<ChannelSettings {...props} />);
  await screen.findByText(/Channel status is unavailable/);
  expect(props.session.getSnapshot().page).toBeNull();
  expect(
    screen.queryByLabelText('Synthetic Slack channel'),
  ).not.toBeInTheDocument();
});

it('shows WhatsApp’s live link code while it waits for a scan and resets only after asking (B139)', async () => {
  const props = options();
  const whatsapp = {
    ...page.items[0],
    channel_id: 'whatsapp',
    display_name: 'WhatsApp',
    running: false,
    link_state: 'scan' as const,
    paired_identities: [],
    availability: {
      ...page.items[0].availability,
      pairing: 'unsupported' as const,
    },
  };
  props.load.mockResolvedValue({ ...page, items: [whatsapp] });
  const loadLink = vi.fn(async () => ({
    state: 'scan' as const,
    code: 'synthetic-link-code',
  }));
  render(<ChannelSettings {...props} loadLink={loadLink} />);
  const panel = await screen.findByLabelText('WhatsApp channel');
  fireEvent.click(panel.querySelector('summary')!);
  // Not "Stopped" with Connect offered: it waits for the scan.
  expect(panel.querySelector('summary')).toHaveTextContent(
    'Waiting for a scan',
  );
  expect(screen.queryByRole('button', { name: 'Connect WhatsApp' })).toBeNull();
  expect(
    await screen.findByRole('img', { name: 'WhatsApp link code' }),
  ).toBeVisible();
  expect(loadLink).toHaveBeenCalledWith('whatsapp', expect.any(AbortSignal));
  fireEvent.click(screen.getByRole('button', { name: 'Reset session' }));
  const confirm = await screen.findByRole('dialog', {
    name: /Reset the WhatsApp session/,
  });
  expect(props.review).not.toHaveBeenCalled();
  await act(async () =>
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Reset session' }),
    ),
  );
  expect(props.review).toHaveBeenCalledWith(
    expect.objectContaining({ channel_id: 'whatsapp', operation: 'reset' }),
    expect.any(AbortSignal),
  );
});

it('lists unloaded core channels collapsed and passive, with no password field', async () => {
  const names = ['Telegram', 'Slack', 'SMS', 'Discord', 'WhatsApp'];
  const props = options();
  props.load.mockResolvedValue({
    schema_version: 1,
    total: names.length,
    truncated: false,
    items: [...names].reverse().map((displayName) => ({
      schema_version: 1,
      channel_id: displayName.toLowerCase(),
      display_name: displayName,
      source: { kind: 'core', label: 'Bundled channel' },
      revision,
      configured: displayName === 'Telegram',
      running: false,
      activity: 'unknown',
      activity_history: [],
      fields: [
        {
          key: 'credential',
          label: 'Credential',
          field_type: 'password',
          storage: 'env',
          help_text: '',
          configured: displayName === 'Telegram',
          source: displayName === 'Telegram' ? 'channel keyring' : '',
          fingerprint: displayName === 'Telegram' ? 'fp:masked' : '',
          externally_managed: false,
          writable: false,
        },
      ],
      paired_identities: [],
      capabilities: ['streaming'],
      availability: {
        configuration: 'limited',
        lifecycle: 'configuration_required',
        pairing: 'unsupported',
        monitor: 'unavailable',
      },
    })),
  } satisfies ChannelPage);
  const { container } = render(<ChannelSettings {...props} />);

  await screen.findByText('1 configured');
  expect(screen.getByText('0 running')).toBeVisible();
  expect(
    Array.from(
      container.querySelectorAll('summary strong'),
      (node) => node.textContent,
    ),
  ).toEqual(names);
  expect(container.querySelector('details[open]')).toBeNull();
  expect(container.querySelector('input[type="password"]')).toBeNull();

  fireEvent.click(screen.getByText('Telegram').closest('summary')!);
  expect(screen.getByText('Saved in your keychain')).toBeVisible();
  expect(props.review).not.toHaveBeenCalled();
  expect(props.execute).not.toHaveBeenCalled();
});

function telegramWithSwitch(on: boolean, help: string): ChannelPage {
  const [slack] = page.items;
  return {
    ...page,
    items: [
      {
        ...slack,
        channel_id: 'telegram',
        display_name: 'Telegram',
        paired_identities: [],
        capabilities: ['voice_in'],
        fields: [
          {
            key: 'voice_replies',
            label: 'Reply to voice notes with a voice note',
            field_type: 'toggle',
            storage: 'config',
            help_text: help,
            configured: !on,
            source: on ? '' : 'channel config',
            fingerprint: '',
            externally_managed: false,
            writable: true,
            value: on,
          },
        ],
      },
    ],
  };
}

it('names the Telegram bot a saved token reaches, and pairs the person’s account with no user-ID step (EC-T1)', async () => {
  const props = options();
  const [slack] = page.items;
  props.load.mockResolvedValue({
    ...page,
    items: [
      {
        ...slack,
        channel_id: 'telegram',
        display_name: 'Telegram',
        configured: false,
        paired_identities: [],
        fields: [
          { ...slack.fields[0], help_text: '', checked_as: '@row_bot' },
          {
            ...slack.fields[0],
            key: 'user_id',
            label: 'Your Telegram user ID',
            field_type: 'text',
            help_text: '',
            configured: false,
            source: '',
            fingerprint: '',
          },
        ],
      },
    ],
  });
  render(<ChannelSettings {...props} />);
  fireEvent.click((await screen.findByText('Telegram')).closest('summary')!);
  expect(
    await screen.findByText('Saved in your keychain · it’s @row_bot'),
  ).toBeVisible();
  expect(screen.queryByRole('link', { name: /userinfobot/ })).toBeNull();
  // Pairing is the way in, right after Connect; a known user ID folds under it.
  const steps = screen
    .getAllByRole('listitem')
    .map((step) => step.textContent ?? '');
  const connect = steps.findIndex((text) => /^\d+Connect Telegram/.test(text));
  expect(connect).toBeGreaterThan(0);
  expect(steps[connect + 1]).toMatch(/^\d+Get a pairing code and send it/);
  expect(
    screen.getByRole('button', { name: 'Get pairing code for Telegram' }),
  ).toBeVisible();
  const known = screen
    .getByText('I already know my Telegram user ID')
    .closest('details')!;
  expect(known.open).toBe(false);
  expect(within(known).getByLabelText('Your Telegram user ID')).toBeTruthy();
  expect(screen.queryByText('More settings')).toBeNull();
});

it('saves a known Telegram user ID from its own fold, and pairs only once the bot runs (F4, F5)', async () => {
  const props = options();
  const [slack] = page.items;
  props.load.mockResolvedValue({
    ...page,
    items: [
      {
        ...slack,
        channel_id: 'telegram',
        display_name: 'Telegram',
        paired_identities: [],
        fields: [
          { ...slack.fields[0], help_text: '' },
          {
            ...slack.fields[0],
            key: 'user_id',
            label: 'Your Telegram user ID',
            field_type: 'text',
            help_text: '',
            configured: false,
            source: '',
            fingerprint: '',
          },
        ],
      },
    ],
  });
  render(<ChannelSettings {...props} />);
  fireEvent.click((await screen.findByText('Telegram')).closest('summary')!);
  expect(
    screen.getByRole('button', { name: 'Get pairing code for Telegram' }),
  ).toBeDisabled();
  expect(screen.getByText('Connect Telegram first.')).toBeVisible();
  const known = screen
    .getByText('I already know my Telegram user ID')
    .closest('details')!;
  fireEvent.click(
    within(known).getByText('I already know my Telegram user ID'),
  );
  const save = within(known).getByRole('button', { name: 'Save' });
  expect(save).toBeDisabled();
  fireEvent.change(within(known).getByLabelText('Your Telegram user ID'), {
    target: { value: '123456789' },
  });
  fireEvent.click(save);
  await waitFor(() => expect(props.execute).toHaveBeenCalledTimes(1));
  // Only the user ID is saved; the bot doesn't start.
  expect(props.review.mock.calls.map(([payload]) => payload)).toEqual([
    expect.objectContaining({
      operation: 'configure',
      field_key: 'user_id',
      value: '123456789',
    }),
  ]);
});

it('ticks the pairing step once someone is paired, and names them (F6)', async () => {
  const props = options();
  props.load.mockResolvedValue({
    ...page,
    items: [{ ...page.items[0], running: true }],
  });
  render(<ChannelSettings {...props} />);
  await openSyntheticChannel();
  const step = (
    await screen.findByRole('button', {
      name: 'Get pairing code for Synthetic Slack',
    })
  ).closest('li')!;
  expect(step).toHaveAttribute('data-done', 'true');
  expect(within(step).getByText('Paired: Synthetic person')).toBeVisible();
});

it('picks a Twilio account’s only number for you, and Connect saves it (F7)', async () => {
  const props = options();
  props.load.mockResolvedValue(sms(['+14155550123']));
  render(<ChannelSettings {...props} />);
  fireEvent.click(
    (await screen.findByLabelText('SMS channel')).querySelector('summary')!,
  );
  const number = await screen.findByRole('combobox', {
    name: /^Twilio phone number/,
  });
  await waitFor(() => expect(number).toHaveValue('+14155550123'));
  fireEvent.click(screen.getByRole('button', { name: 'Connect SMS' }));
  await waitFor(() => expect(props.review).toHaveBeenCalled());
  expect(props.review.mock.calls[0][0]).toMatchObject({
    operation: 'configure',
    field_key: 'phone_number',
    value: '+14155550123',
  });
});

it('leads with Find my Twilio numbers until a number is chosen, then with Connect (F9)', async () => {
  const props = options();
  props.load.mockResolvedValue(sms(null));
  render(<ChannelSettings {...props} />);
  fireEvent.click(
    (await screen.findByLabelText('SMS channel')).querySelector('summary')!,
  );
  fireEvent.change(screen.getByLabelText(/^Account SID/), {
    target: { value: 'private-sid' },
  });
  fireEvent.change(screen.getByLabelText(/^Auth token/), {
    target: { value: 'private-token' },
  });
  expect(
    screen.getByRole('button', { name: 'Find my Twilio numbers' }),
  ).toHaveClass('primary');
  expect(screen.getByRole('button', { name: 'Connect SMS' })).toHaveClass(
    'secondary',
  );
  fireEvent.change(screen.getByLabelText(/^Twilio phone number/), {
    target: { value: '+14155550123' },
  });
  expect(screen.getByRole('button', { name: 'Connect SMS' })).toHaveClass(
    'primary',
  );
});

it('shows the voice-note reply switch with the channel and saves it on a tap', async () => {
  const props = options();
  const missing =
    "Needs a voice that can speak: install Kokoro, or add your cloud voice's key, in Settings › Voice. Until then answers stay text.";
  props.load.mockResolvedValue(telegramWithSwitch(true, missing));
  render(<ChannelSettings {...props} />);
  fireEvent.click((await screen.findByText('Telegram')).closest('summary')!);

  const toggle = screen.getByRole('switch', {
    name: 'Reply to voice notes with a voice note',
  });
  expect(toggle).toBeChecked();
  expect(toggle).toBeVisible(); // with the channel, not under More settings
  expect(screen.getByText(missing)).toBeVisible();
  expect(screen.queryByText('More settings')).not.toBeInTheDocument();
  expect(
    screen.queryByRole('textbox', { name: /Reply to voice notes/ }),
  ).not.toBeInTheDocument();

  fireEvent.click(toggle);
  await screen.findByText('Channel action completed.');
  expect(props.review).toHaveBeenCalledWith(
    expect.objectContaining({
      channel_id: 'telegram',
      operation: 'configure',
      field_key: 'voice_replies',
      value: false,
    }),
    expect.any(AbortSignal),
  );
  expect(props.execute).toHaveBeenCalledWith(
    expect.objectContaining({
      payload: expect.objectContaining({ value: false }),
    }),
    expect.anything(),
  );
});

it('keeps the voice-note reply off until a voice can speak, and says where to get one', async () => {
  const props = options();
  props.load.mockResolvedValue(telegramWithSwitch(true, 'Needs a voice.'));
  render(<ChannelSettings {...props} voiceSpeaks={false} />);
  fireEvent.click((await screen.findByText('Telegram')).closest('summary')!);

  const toggle = screen.getByRole('switch', {
    name: 'Reply to voice notes with a voice note',
  });
  expect(toggle).not.toBeChecked();
  expect(toggle).toBeDisabled();
  expect(
    screen.getByText(/No voice can speak yet, so answers stay text/),
  ).toBeVisible();
  expect(screen.getByRole('link', { name: 'Install a voice' })).toHaveAttribute(
    'href',
    '/app-v2/settings/voice',
  );
});

it('says nothing about messages or saved fields before a channel is set up', async () => {
  const props = options();
  const setUp = telegramWithSwitch(false, '');
  const [telegram] = setUp.items;
  props.load.mockResolvedValue({
    ...setUp,
    items: [
      {
        ...telegram,
        configured: false,
        activity: 'none',
        fields: [
          {
            ...telegram.fields[0],
            key: 'bot_token',
            label: 'Bot token',
            field_type: 'password',
            configured: false,
            source: '',
            value: null,
          },
        ],
      },
    ],
  });
  render(<ChannelSettings {...props} />);
  fireEvent.click((await screen.findByText('Telegram')).closest('summary')!);
  expect(await screen.findByLabelText(/Bot token/)).toBeVisible();
  expect(screen.queryByText(/No messages in since/)).toBeNull();
  expect(screen.queryByText(/Not saved/)).toBeNull();
});
