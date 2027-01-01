import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, onTestFinished, vi } from 'vitest';
import type {
  ConversationWorkspace,
  ModelChoice,
  ResourceView,
} from '../../api/types';
import { ChangeNotSavedError } from '../../api/errors';
import { OverlayProvider } from '../../ui/overlays';
import ComposerControls from './ComposerControls';
import { setupOpenedFrom } from './first-chat';

const mock = vi.hoisted(() => ({
  state: {
    selectedConversationId: 'conversation-a',
    status: 'ready',
    workspace: null as ConversationWorkspace | null,
    handshake: { models: [] as ModelChoice[] },
    conversation: null as {
      id: string;
      revision: string;
      incognito?: boolean;
    } | null,
  },
  version: 1,
  navigate: vi.fn(),
  drafts: new Map<string, { text: string; attachments: [] }>(),
  controller: {
    intent: vi.fn(),
    getSelectionVersion: vi.fn(),
    getSnapshot: vi.fn(),
    controlsNow: vi.fn(),
    skills: vi.fn(),
    getDraft: vi.fn(),
    setDraft: vi.fn(),
  },
}));
vi.mock('../../runtime', () => ({
  useClientState: () => mock.state,
  useRuntime: () => ({ controller: mock.controller }),
}));
vi.mock('react-router-dom', () => ({
  useNavigate: () => mock.navigate,
  useInRouterContext: () => false,
}));
beforeEach(() => {
  vi.resetAllMocks();
  mock.version = 1;
  mock.controller.getSelectionVersion.mockImplementation(() => mock.version);
  mock.controller.intent.mockResolvedValue({ status: 'completed' });
  mock.controller.getSnapshot.mockImplementation(() => mock.state);
  mock.controller.controlsNow.mockImplementation(
    async () => mock.state.workspace,
  );
  mock.controller.skills.mockResolvedValue({
    schema_version: 1,
    revision: 'skills-a',
    availability: 'available',
    items: [],
    total: 0,
    next_cursor: null,
  });
  mock.drafts.clear();
  mock.controller.getDraft.mockImplementation(
    (id: string) => mock.drafts.get(id) ?? { text: '', attachments: [] as [] },
  );
  mock.controller.setDraft.mockImplementation((id, draft) =>
    mock.drafts.set(id, draft),
  );
  mock.state.status = 'ready';
  mock.state.selectedConversationId = 'conversation-a';
  mock.state.conversation = null;
  mock.state.handshake.models = [
    {
      provider_id: 'fixture',
      model_ref: 'fixture::effort',
      label: 'Exact effort model',
      available: true,
    },
    {
      provider_id: 'other',
      model_ref: 'other::no-reasoning',
      label: 'Other provider model',
      available: true,
    },
    {
      provider_id: 'fixture',
      model_ref: 'fixture::unavailable',
      label: 'Unavailable model',
      available: false,
    },
  ];
  mock.state.workspace = {
    conversation_id: 'conversation-a',
    revision: '17',
    controls: {
      model_selection: { provider_id: 'fixture', model_ref: 'fixture::effort' },
      runtime_mode: 'agent',
      approval_mode: 'approve',
      profile_id: 'writer',
    },
    profiles: [{ id: 'writer', label: 'Writer' }],
    resources: [],
    actions: [],
    reasoning: {
      model_ref: 'fixture::effort',
      capability_revision: 'capability-a',
      available: true,
      selection: { kind: 'provider_default' },
      choices: [
        { label: 'Provider default', selection: { kind: 'provider_default' } },
        {
          label: 'Careful',
          selection: { kind: 'effort', effort: 'careful-exact-model' },
        },
      ],
      supports_budget: false,
      budget_min: 0,
      budget_max: 0,
      stale: false,
    },
  };
});

async function menu(name: string) {
  await act(async () =>
    fireEvent.keyDown(screen.getByRole('button', { name }), {
      key: 'Enter',
    }),
  );
  return within(screen.getByRole('menu'));
}
async function picker() {
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Model' })),
  );
  return within(screen.getByRole('dialog', { name: 'Choose a model' }));
}
async function submenu(parent: ReturnType<typeof within>, name: RegExp) {
  await act(async () =>
    fireEvent.keyDown(parent.getByRole('menuitem', { name }), {
      key: 'ArrowRight',
    }),
  );
  return within(screen.getAllByRole('menu').at(-1)!);
}

it('shows compact current values with only the exact server-supplied Thinking choices', async () => {
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  const controls = within(
    screen.getByRole('group', { name: 'Conversation controls' }),
  );
  expect(controls.getByRole('button', { name: 'Model' })).toHaveTextContent(
    'Exact effort model',
  );
  expect(controls.getByRole('button', { name: 'Model' })).toHaveAttribute(
    'aria-description',
    'Model: Exact effort model · Thinking: Provider default',
  );
  expect(
    controls.getByRole('button', { name: 'Approvals: Ask' }),
  ).toHaveAttribute('aria-description', 'Approvals: Ask');
  expect(
    controls.getByRole('button', { name: 'Add files and more' }),
  ).toBeEnabled();
  expect(screen.queryByRole('combobox')).toBeNull();
  const models = await picker();
  const choices = within(models.getByRole('radiogroup', { name: 'Thinking' }));
  expect(choices.getByRole('radio', { name: 'Default' })).toHaveAttribute(
    'aria-checked',
    'true',
  );
  expect(choices.getByRole('radio', { name: 'Careful' })).toBeEnabled();
  expect(choices.queryByRole('radio', { name: 'High' })).toBeNull();
  expect(models.queryByLabelText('Thinking budget')).toBeNull();
});

it.each([
  ['Careful', { kind: 'effort', effort: 'careful-exact-model' }],
  ['Default', { kind: 'provider_default' }],
] as const)(
  'sends the exact %s reasoning choice and capability revision through conversation.controls',
  async (label, selection) => {
    const onError = vi.fn();
    render(<ComposerControls onError={onError} onNotice={vi.fn()} />);
    const models = await picker();
    await act(async () =>
      fireEvent.click(models.getByRole('radio', { name: label })),
    );
    expect(mock.controller.intent).toHaveBeenCalledExactlyOnceWith(
      'conversation-a',
      'conversation.controls',
      {
        ...mock.state.workspace!.controls,
        reasoning: {
          model_ref: 'fixture::effort',
          capability_revision: 'capability-a',
          selection,
        },
      },
      '17',
    );
    expect(onError).toHaveBeenCalledWith('');
  },
);

it.each(['unsupported', 'mismatched'] as const)(
  'hides active Thinking for an %s model',
  async (mode) => {
    if (mode === 'unsupported')
      mock.state.workspace!.reasoning!.available = false;
    else mock.state.workspace!.reasoning!.model_ref = 'other::stale-model';
    render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
    const models = await picker();
    expect(models.queryByRole('radiogroup', { name: 'Thinking' })).toBeNull();
    expect(mock.controller.intent).not.toHaveBeenCalled();
  },
);

it('validates budget bounds and integer values before sending the exact numeric budget', async () => {
  Object.assign(mock.state.workspace!.reasoning!, {
    supports_budget: true,
    budget_min: 256,
    budget_max: 2048,
  });
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  const models = await picker();
  const input = models.getByRole('spinbutton', { name: 'Thinking budget' });
  expect(input).toHaveAttribute('placeholder', '256–2048 tokens');
  const useBudget = models.getByRole('button', { name: 'Use budget' });
  for (const invalid of ['', '255', '2049', '512.5']) {
    fireEvent.change(input, { target: { value: invalid } });
    expect(useBudget).toBeDisabled();
  }
  fireEvent.change(input, { target: { value: '1024' } });
  expect(useBudget).toBeEnabled();
  await act(async () => fireEvent.click(useBudget));
  expect(mock.controller.intent.mock.calls[0][2].reasoning).toEqual({
    model_ref: 'fixture::effort',
    capability_revision: 'capability-a',
    selection: { kind: 'budget', budget: 1024 },
  });
});

it('keeps stale capability feedback visible and sends its revision for server revalidation', async () => {
  mock.state.workspace!.reasoning!.stale = true;
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  const models = await picker();
  expect(models.getByRole('status')).toHaveTextContent('no longer available');
  await act(async () =>
    fireEvent.click(models.getByRole('radio', { name: 'Careful' })),
  );
  expect(
    mock.controller.intent.mock.calls[0][2].reasoning.capability_revision,
  ).toBe('capability-a');
});

it('changes model without forwarding the previous model reasoning setting', async () => {
  mock.state.workspace!.controls.reasoning = {
    model_ref: 'fixture::effort',
    capability_revision: 'capability-a',
    selection: { kind: 'effort', effort: 'careful-exact-model' },
  };
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  const models = await picker();
  const unavailable = models.getByRole('option', {
    name: /^Unavailable model/,
  });
  // Its row connects its provider (V7): reachable, never a nested control.
  expect(unavailable).not.toHaveAttribute('aria-disabled');
  expect(within(unavailable).getByText('Connect')).toBeVisible();
  expect(within(unavailable).queryByRole('button')).toBeNull();
  await act(async () =>
    fireEvent.click(
      models.getByRole('option', { name: 'Other provider model' }),
    ),
  );
  expect(mock.controller.intent.mock.calls[0][2]).toEqual({
    model_selection: { provider_id: 'other', model_ref: 'other::no-reasoning' },
    runtime_mode: 'agent',
    profile_id: 'writer',
    approval_mode: 'approve',
  });
});

it('looks for models installed on this computer when the picker opens, once in 30 seconds', async () => {
  vi.resetModules();
  const { default: Fresh } = await import('./ComposerControls');
  const localRuntime = vi.fn(async () => ({}));
  const now = vi.spyOn(Date, 'now').mockReturnValue(1_000_000);
  Object.assign(mock.controller, { localRuntime });
  try {
    render(<Fresh onError={vi.fn()} onNotice={vi.fn()} />);
    expect(localRuntime).not.toHaveBeenCalled();
    await picker();
    expect(localRuntime).toHaveBeenCalledTimes(1);
    const press = () =>
      act(async () =>
        fireEvent.click(
          screen.getByRole('button', { name: 'Model', hidden: true }),
        ),
      );
    await press();
    await press();
    expect(localRuntime).toHaveBeenCalledTimes(1);
    await press();
    now.mockReturnValue(1_031_000);
    localRuntime.mockRejectedValueOnce(new Error('away'));
    await press();
    expect(localRuntime).toHaveBeenCalledTimes(2);
  } finally {
    now.mockRestore();
    Reflect.deleteProperty(mock.controller, 'localRuntime');
  }
});

it('searches models by name and provider and chooses with the keyboard', async () => {
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  const models = await picker();
  const search = models.getByRole('combobox', { name: 'Search models' });
  expect(search).toHaveFocus();
  fireEvent.change(search, { target: { value: 'other' } });
  expect(models.getAllByRole('option')).toHaveLength(1);
  await act(async () => fireEvent.keyDown(search, { key: 'Enter' }));
  expect(mock.controller.intent.mock.calls[0][2].model_selection).toEqual({
    provider_id: 'other',
    model_ref: 'other::no-reasoning',
  });
  expect(screen.queryByRole('dialog', { name: 'Choose a model' })).toBeNull();
});

it('removes old Thinking content immediately after a model switch without sending an old capability', async () => {
  const view = render(
    <ComposerControls onError={vi.fn()} onNotice={vi.fn()} />,
  );
  await picker();
  mock.state.workspace = {
    ...mock.state.workspace!,
    controls: {
      ...mock.state.workspace!.controls,
      model_selection: {
        provider_id: 'other',
        model_ref: 'other::no-reasoning',
      },
    },
  };
  view.rerender(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  expect(screen.queryByRole('radiogroup', { name: 'Thinking' })).toBeNull();
  expect(mock.controller.intent).not.toHaveBeenCalled();
});

it('says under Ask and Auto that a code folder’s edits don’t ask', async () => {
  mock.state.workspace = {
    ...mock.state.workspace!,
    resources: [{ binding: { kind: 'workspace' }, available: true }] as never,
  };
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  const approvals = await menu('Approvals: Ask');
  expect(approvals.getByRole('menuitem', { name: /^Ask/ })).toHaveTextContent(
    'Edits this code folder without asking; asks before other changes',
  );
  expect(approvals.getByRole('menuitem', { name: /^Auto/ })).toHaveTextContent(
    'Edits this code folder; a reviewer approves the rest or asks you',
  );
  expect(approvals.getByRole('menuitem', { name: /^Block/ })).toHaveTextContent(
    'Nothing that makes changes runs',
  );
});

it('keeps approval, runtime and profile distinct in their compact menus', async () => {
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  const approvals = await menu('Approvals: Ask');
  // Each choice says what it does.
  expect(approvals.getByRole('menuitem', { name: /^Ask/ })).toHaveAttribute(
    'aria-current',
    'true',
  );
  expect(
    approvals.getByText('Asks before anything that makes changes'),
  ).toBeVisible();
  await act(async () =>
    fireEvent.click(approvals.getByRole('menuitem', { name: /^Block/ })),
  );
  expect(mock.controller.intent.mock.calls[0][2].approval_mode).toBe('block');
  const more = await menu('Add files and more');
  const profiles = await submenu(more, /^Agent/);
  expect(
    profiles.getByRole('menuitemradio', { name: /^Writer/ }),
  ).toHaveAttribute('aria-checked', 'true');
  await act(async () =>
    fireEvent.keyDown(screen.getAllByRole('menu').at(-1)!, {
      key: 'ArrowLeft',
    }),
  );
  const modes = await submenu(within(screen.getAllByRole('menu')[0]), /^Mode/);
  expect(modes.getByRole('menuitemradio', { name: /^Agent/ })).toHaveAttribute(
    'aria-checked',
    'true',
  );
  await act(async () =>
    fireEvent.click(modes.getByRole('menuitemradio', { name: /^Chat only/ })),
  );
  expect(mock.controller.intent.mock.calls[1][2].runtime_mode).toBe(
    'chat_only',
  );
  expect(mock.controller.intent.mock.calls[1][2].profile_id).toBe('writer');
});

it('says in one line under each agent what it is for', async () => {
  mock.state.workspace = {
    ...mock.state.workspace!,
    profiles: [
      {
        id: 'builtin:row_bot_default',
        label: 'Default',
        description:
          'Normal Row-Bot behavior for ordinary chats and channel conversations.',
      },
      {
        id: 'writer',
        label: 'Writer',
        description:
          'Draft, revise, summarize, polish, and turn notes into follow-ups.',
      },
      { id: 'custom', label: 'My helper', description: '' },
    ],
  };
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  const more = await menu('Add files and more');
  const agents = await submenu(more, /^Agent/);
  const writer = agents.getByRole('menuitemradio', { name: /^Writer/ });
  expect(writer).toHaveAttribute('aria-checked', 'true');
  const line = within(writer).getByText(
    'Draft, revise, summarize, polish, and turn notes into follow-ups.',
  );
  expect(line.tagName).toBe('SMALL');
  // Cut short on one line; the whole line shows on hover.
  expect(line).toHaveStyle({ whiteSpace: 'nowrap', textOverflow: 'ellipsis' });
  expect(line).toHaveAttribute('title', line.textContent);
  expect(
    within(agents.getByRole('menuitemradio', { name: /^Default/ })).getByText(
      'Normal Row-Bot behavior for ordinary chats and channel conversations.',
    ),
  ).toBeVisible();
  // No description, no empty line.
  const custom = agents.getByRole('menuitemradio', { name: 'My helper' });
  expect(custom.querySelector('small')).toBeNull();
});

const WAITS = 'You can change this when Row-Bot is done.';

it('keeps every value on show without a connection, and changes none', () => {
  mock.state.status = 'disconnected';
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  for (const button of screen.getAllByRole('button'))
    expect(button).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Model' })).toHaveTextContent(
    'Exact effort model',
  );
  expect(mock.controller.intent).not.toHaveBeenCalled();
});

it('says why the model has to wait when it is pressed while Row-Bot works', async () => {
  const onError = vi.fn();
  const onNotice = vi.fn();
  render(
    <ComposerControls
      waits={WAITS}
      working
      onError={onError}
      onNotice={onNotice}
    />,
  );
  const model = screen.getByRole('button', { name: 'Model' });
  expect(model).toBeEnabled();
  await act(async () => fireEvent.click(model));
  expect(screen.queryByRole('dialog')).toBeNull();
  // Nothing went wrong: a notice, not an error.
  expect(onNotice).toHaveBeenCalledExactlyOnceWith(WAITS);
  expect(onError).not.toHaveBeenCalled();
  expect(mock.controller.intent).not.toHaveBeenCalled();
});

it.each([
  ['a computer', false],
  ['a phone', true],
])(
  'answers each row that has to wait with why, on %s',
  async (_where, phone) => {
    render(
      <ComposerControls
        waits={WAITS}
        working
        onError={vi.fn()}
        onNotice={vi.fn()}
        phone={phone}
        singleLine={phone}
      />,
    );
    let rows = await menu('Add files and more');
    if (phone) rows = await chatSettings(rows);
    for (const name of [/^Agent/, /^Mode/]) {
      const row = rows.getByRole('menuitem', { name });
      expect(row).toHaveAttribute('aria-disabled', 'true');
      expect(row).not.toHaveTextContent(WAITS);
      await act(async () => fireEvent.click(row));
      expect(row).toHaveTextContent(WAITS);
    }
    expect(mock.controller.intent).not.toHaveBeenCalled();
  },
);

it("changes the level while Row-Bot works, from the phone's Chat settings, and says what it counts for", async () => {
  render(
    <ComposerControls
      waits={WAITS}
      working
      onError={vi.fn()}
      onNotice={vi.fn()}
      phone
      singleLine
    />,
  );
  const settings = await chatSettings(await menu('Add files and more'));
  const levels = await below(settings, /^Approvals/);
  expect(
    levels.getByText(/^Counts from Row-Bot's next action\./),
  ).toBeVisible();
  let done!: () => void;
  mock.controller.intent.mockImplementationOnce(
    () => new Promise<void>((resolve) => (done = resolve)),
  );
  await act(async () =>
    fireEvent.click(levels.getByRole('menuitemradio', { name: /^Block/ })),
  );
  // Back in Chat settings, which shows the choice on its way.
  const back = within(screen.getByRole('menu', { name: 'Chat settings' }));
  expect(back.getByRole('menuitem', { name: /^Approvals/ })).toHaveTextContent(
    'Block…',
  );
  expect(mock.controller.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.controls',
    expect.objectContaining({ approval_mode: 'block' }),
    '17',
  );
  await act(async () => done());
});

it("shows a level that couldn't be saved in the phone's sheet too", async () => {
  mock.controller.intent.mockRejectedValue({ code: 'not_found' });
  const onError = vi.fn();
  render(
    <ComposerControls onError={onError} onNotice={vi.fn()} phone singleLine />,
  );
  const levels = await below(
    await chatSettings(await menu('Add files and more')),
    /^Approvals/,
  );
  await act(async () =>
    fireEvent.click(levels.getByRole('menuitemradio', { name: /^Auto/ })),
  );
  const [text] = onError.mock.lastCall!;
  expect(text).not.toBe('');
  expect(
    within(screen.getByRole('menu', { name: 'Chat settings' })).getByRole(
      'alert',
    ),
  ).toHaveTextContent(text);
});

it('saves a second choice after the first, on what the chat is by then', async () => {
  let done!: () => void;
  mock.controller.intent.mockImplementationOnce(
    () => new Promise<void>((resolve) => (done = resolve)),
  );
  render(
    <ComposerControls onError={vi.fn()} onNotice={vi.fn()} phone singleLine />,
  );
  let levels = await below(
    await chatSettings(await menu('Add files and more')),
    /^Approvals/,
  );
  await act(async () =>
    fireEvent.click(levels.getByRole('menuitemradio', { name: /^Auto/ })),
  );
  levels = await below(
    within(screen.getByRole('menu', { name: 'Chat settings' })),
    /^Approvals/,
  );
  await act(async () =>
    fireEvent.click(levels.getByRole('menuitemradio', { name: /^Block/ })),
  );
  expect(mock.controller.intent).toHaveBeenCalledTimes(1);
  mock.state.workspace!.revision = '18';
  await act(async () => done());
  expect(mock.controller.intent).toHaveBeenLastCalledWith(
    'conversation-a',
    'conversation.controls',
    expect.objectContaining({ approval_mode: 'block' }),
    '18',
  );
});

it('saves a choice made on a chat that changed since it was read', async () => {
  mock.controller.intent.mockRejectedValueOnce({ code: 'revision_conflict' });
  mock.controller.controlsNow.mockImplementation(async () => {
    mock.state.workspace!.revision = '18';
    return mock.state.workspace;
  });
  const onError = vi.fn();
  render(<ComposerControls onError={onError} onNotice={vi.fn()} />);
  const levels = await menu('Approvals: Ask');
  await act(async () =>
    fireEvent.click(levels.getByRole('menuitem', { name: /^Auto/ })),
  );
  expect(mock.controller.intent.mock.calls.map((call) => call[3])).toEqual([
    '17',
    '18',
  ]);
  expect(onError.mock.calls.every(([text]) => text === '')).toBe(true);
});

it('retains an error on rejected controls, and says a late failure of a chat that was left in a notice', async () => {
  const onError = vi.fn();
  const onNotice = vi.fn();
  mock.controller.intent.mockRejectedValueOnce({ code: 'not_found' });
  render(<ComposerControls onError={onError} onNotice={onNotice} />);
  const models = await picker();
  await act(async () =>
    fireEvent.click(models.getByRole('radio', { name: 'Careful' })),
  );
  // What an earlier choice said goes as this one is made.
  expect(onError.mock.calls).toEqual([[''], [expect.stringMatching(/./)]]);
  expect(screen.getByRole('dialog', { name: 'Choose a model' })).toBeVisible();
  let fail!: (reason: unknown) => void;
  mock.controller.intent.mockImplementationOnce(
    () =>
      new Promise((_resolve, reject) => {
        fail = reject;
      }),
  );
  await act(async () =>
    fireEvent.click(models.getByRole('radio', { name: 'Careful' })),
  );
  mock.state.selectedConversationId = 'conversation-b';
  onError.mockClear();
  await act(async () => fail({ code: 'not_found' }));
  expect(onError).not.toHaveBeenCalled();
  expect(onNotice).toHaveBeenCalledOnce();
});

it('shows the level at once, holds messages for it, and never clears what one says meanwhile (U131)', async () => {
  let done!: () => void;
  mock.controller.intent.mockImplementationOnce(
    () => new Promise<void>((resolve) => (done = resolve)),
  );
  const changing = vi.fn();
  Object.assign(mock.controller, { changing });
  onTestFinished(
    () => void Object.assign(mock.controller, { changing: undefined }),
  );
  const onError = vi.fn();
  render(<ComposerControls onError={onError} onNotice={vi.fn()} working />);
  const levels = await menu('Approvals: Ask');
  await act(async () =>
    fireEvent.click(levels.getByRole('menuitem', { name: /^Auto/ })),
  );
  expect(screen.getByRole('button', { name: 'Approvals: Auto' })).toBeVisible();
  expect(changing).toHaveBeenCalledExactlyOnceWith(
    'conversation-a',
    'conversation.controls',
    expect.any(Promise),
    { approval_mode: 'auto', agent: false },
  );
  onError.mockClear();
  await act(async () => done());
  expect(onError).not.toHaveBeenCalled();
});

async function pick(from: string, level: RegExp) {
  const levels = await menu(`Approvals: ${from}`);
  await act(async () =>
    fireEvent.click(levels.getByRole('menuitem', { name: level })),
  );
}
const shield = (level: string) =>
  expect(
    screen.getByRole('button', { name: `Approvals: ${level}` }),
  ).toBeVisible();

// U131: a pick is never lost in silence, and the button shows the level that holds.
it('goes back to the level the chat is on when the choice is not saved, and says which', async () => {
  mock.controller.intent.mockRejectedValueOnce({ code: 'not_found' });
  const changing = vi.fn();
  Object.assign(mock.controller, { changing });
  onTestFinished(
    () => void Object.assign(mock.controller, { changing: undefined }),
  );
  const onError = vi.fn();
  render(<ComposerControls onError={onError} onNotice={vi.fn()} working />);
  await pick('Ask', /^Block/);
  shield('Ask');
  // A message that waited for it names the level too.
  const cause = await changing.mock.lastCall![2].catch((e: unknown) => e);
  expect(new ChangeNotSavedError(cause).message).toMatch(
    /^Your message wasn't sent\. The approval level wasn't changed to Block\. This chat is on Ask\. .* Your message is still here\.$/,
  );
  expect(onError.mock.lastCall![0]).toMatch(
    /^The approval level wasn't changed to Block\. This chat is on Ask\. ./,
  );
});

it('says so when a new connection cut the change off', async () => {
  mock.controller.intent.mockImplementationOnce(async () => {
    mock.version++;
    throw new DOMException('Cancelled', 'AbortError');
  });
  const onError = vi.fn();
  render(<ComposerControls onError={onError} onNotice={vi.fn()} />);
  await pick('Ask', /^Block/);
  shield('Ask');
  expect(onError).toHaveBeenLastCalledWith(
    "The approval level wasn't changed to Block. This chat is on Ask. The connection was interrupted: choose it again.",
  );
});

it('counts a change as saved when only its answer was lost', async () => {
  mock.controller.intent.mockRejectedValueOnce({ code: 'operation_uncertain' });
  mock.controller.controlsNow.mockImplementation(async () => {
    const { workspace } = mock.state;
    mock.state.workspace = {
      ...workspace!,
      revision: '18',
      controls: { ...workspace!.controls!, approval_mode: 'block' },
    };
    return mock.state.workspace;
  });
  const onError = vi.fn();
  render(<ComposerControls onError={onError} onNotice={vi.fn()} />);
  await pick('Ask', /^Block/);
  shield('Block');
  expect(onError.mock.calls).toEqual([['']]);
});

it('tries again while the chat keeps changing, then says it', async () => {
  mock.controller.intent.mockRejectedValue({ code: 'revision_conflict' });
  const onError = vi.fn();
  render(<ComposerControls onError={onError} onNotice={vi.fn()} />);
  await pick('Ask', /^Block/);
  expect(mock.controller.intent).toHaveBeenCalledTimes(3);
  expect(onError.mock.lastCall![0]).toContain('choose it again');
});

it('saves the level that is shown too: it may have changed on another device', async () => {
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  await pick('Ask', /^Ask/);
  expect(mock.controller.intent).toHaveBeenCalledExactlyOnceWith(
    'conversation-a',
    'conversation.controls',
    expect.objectContaining({ approval_mode: 'approve' }),
    '17',
  );
});

it('saves a second level also when the chat is left before the first is in', async () => {
  let done!: () => void;
  mock.controller.intent.mockImplementationOnce(
    () => new Promise<void>((resolve) => (done = resolve)),
  );
  const chat = mock.state.workspace!;
  const view = render(
    <ComposerControls onError={vi.fn()} onNotice={vi.fn()} />,
  );
  await pick('Ask', /^Auto/);
  await pick('Auto', /^Block/);
  shield('Block');
  view.unmount();
  mock.state.selectedConversationId = 'conversation-b';
  mock.state.workspace = null;
  mock.controller.controlsNow.mockResolvedValue({ ...chat, revision: '18' });
  await act(async () => done());
  expect(mock.controller.intent).toHaveBeenLastCalledWith(
    'conversation-a',
    'conversation.controls',
    expect.objectContaining({ approval_mode: 'block' }),
    '18',
  );
});

it('renders no stale controls while the next conversation is loading', () => {
  mock.state.selectedConversationId = 'conversation-b';
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  expect(screen.queryByRole('button')).toBeNull();
});

it.each([
  ['fixture::saved-model', 'saved-model'],
  ['fixture/legacy-model', 'fixture/legacy-model'],
] as const)(
  'keeps the saved model visible with an empty cache for %s',
  async (reference, displayed) => {
    mock.state.handshake.models = [];
    mock.state.workspace!.controls.model_selection = {
      provider_id: 'fixture',
      model_ref: reference,
    };
    render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'Model' })).toHaveTextContent(
      displayed,
    );
    const models = await picker();
    expect(models.queryAllByRole('option')).toHaveLength(0);
    // Nothing to choose yet: the picker points to Setup (decision 10).
    expect(
      models.getByText('No models yet. Choose how Row-Bot thinks in Setup.'),
    ).toBeVisible();
    expect(mock.controller.intent).not.toHaveBeenCalled();
    // Setup knows this chat, to come back to it (U173).
    fireEvent.click(models.getByRole('button', { name: 'Set up a model' }));
    expect(mock.navigate).toHaveBeenCalledWith('/setup');
    expect(setupOpenedFrom()).toBe('conversation-a');
  },
);

it('folds the model and context usage into + on a narrow composer, where the level stays in sight', async () => {
  const anchor = { current: document.createElement('div') };
  document.body.append(anchor.current);
  render(
    <ComposerControls
      onError={vi.fn()}
      onNotice={vi.fn()}
      singleLine
      anchor={anchor}
      contextUsage={null}
    />,
  );
  expect(screen.queryByRole('button', { name: 'Model' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Approvals: Ask' })).toBeEnabled();
  const more = await menu('Add files and more');
  expect(
    more.getByText('Context will appear after the next response'),
  ).toBeInTheDocument();
  expect(more.getByRole('menuitem', { name: /^Model/ })).toHaveTextContent(
    'Exact effort model',
  );
  const approvals = await submenu(more, /^Approvals/);
  expect(
    approvals.getByRole('menuitemradio', { name: /^Ask/ }),
  ).toHaveAttribute('aria-checked', 'true');
  await act(async () =>
    fireEvent.click(approvals.getByRole('menuitemradio', { name: /^Auto/ })),
  );
  expect(mock.controller.intent.mock.calls[0][2].approval_mode).toBe('auto');
  anchor.current.remove();
});

it("opens what fills the context from + on a one-line composer, once there's a measurement", async () => {
  const anchor = { current: document.createElement('div') };
  document.body.append(anchor.current);
  render(
    <ComposerControls
      onError={vi.fn()}
      onNotice={vi.fn()}
      singleLine
      anchor={anchor}
      contextUsage={{
        conversation_id: mock.state.workspace!.conversation_id,
        state: 'saved',
        freshness: 'current',
        status: 'ready',
        estimated_input_tokens: 12000,
        usable_input_tokens: 100000,
        compact_at_tokens: 75000,
        native_window_tokens: 128000,
        effective_limit_tokens: 100000,
        last_confirmed_input_tokens: null,
        model_ref: 'fixture/model',
        scope: 'agent',
        capacity_state: 'ready',
        breakdown: {
          instructions: 2000,
          tools: 6000,
          skills: 0,
          memory: 0,
          conversation: 4000,
          tool_count: 30,
        },
      }}
    />,
  );
  const more = await menu('Add files and more');
  await act(async () =>
    fireEvent.click(
      more.getByRole('menuitem', {
        name: /12% of context · compacts at 75%/,
      }),
    ),
  );
  const details = within(
    await screen.findByRole('dialog', { name: 'Context usage details' }),
  );
  expect(details.getByText('Tools (30)').closest('li')).toHaveTextContent(
    '6,00050%',
  );
  anchor.current.remove();
});

function withApproval(
  approval_mode: 'approve' | 'auto' | 'full' | 'block',
  approval = { full_autonomy_confirmed: false, full_autonomy_available: true },
) {
  mock.state.workspace = {
    ...mock.state.workspace!,
    controls: { ...mock.state.workspace!.controls, approval_mode },
    approval,
  };
}

it('offers the four levels, each with what it does', async () => {
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  const approvals = await menu('Approvals: Ask');
  const levels = approvals.getAllByRole('menuitem');
  ['Ask', 'Auto', 'Hands-off', 'Block'].forEach((label, index) =>
    expect(levels[index].textContent).toMatch(new RegExp(`^${label}`)),
  );
  expect(
    approvals.getByText(
      'A reviewer approves what you asked for; the rest asks',
    ),
  ).toBeVisible();
  expect(
    approvals.getByText('Almost nothing asks; every action is recorded'),
  ).toBeVisible();
  await act(async () =>
    fireEvent.click(approvals.getByRole('menuitem', { name: /^Auto/ })),
  );
  expect(mock.controller.intent.mock.calls[0][2].approval_mode).toBe('auto');
});

it.each([
  ['a computer', false],
  ['a phone', true],
])(
  'shows the levels past the agent’s own as not available, and why, on %s',
  async (_where, phone) => {
    mock.state.workspace!.approval = {
      full_autonomy_confirmed: true,
      full_autonomy_available: true,
      agent_level: 'approve',
    };
    render(
      <ComposerControls
        onError={vi.fn()}
        onNotice={vi.fn()}
        phone={phone}
        singleLine={phone}
      />,
    );
    const levels = phone
      ? await below(
          await chatSettings(await menu('Add files and more')),
          /^Approvals/,
        )
      : await menu('Approvals: Ask');
    const why = 'This chat’s agent works on Ask at most.';
    const role = phone ? 'menuitemradio' : 'menuitem';
    for (const name of [/^Auto/, /^Hands-off/]) {
      const item = levels.getByRole(role, { name });
      expect(item).toHaveAttribute('aria-disabled', 'true');
      expect(item).toHaveTextContent(why);
      await act(async () => fireEvent.click(item));
    }
    expect(mock.controller.intent).not.toHaveBeenCalled();
    for (const name of [/^Ask/, /^Block/])
      expect(levels.getByRole(role, { name })).not.toHaveTextContent(why);
    await act(async () =>
      fireEvent.click(levels.getByRole(role, { name: /^Block/ })),
    );
    expect(mock.controller.intent).toHaveBeenCalledTimes(1);
  },
);

it('asks once before Hands-off, then turns it on with the confirmation', async () => {
  withApproval('approve');
  render(
    <OverlayProvider>
      <ComposerControls onError={vi.fn()} onNotice={vi.fn()} />
    </OverlayProvider>,
  );
  const approvals = await menu('Approvals: Ask');
  await act(async () =>
    fireEvent.click(approvals.getByRole('menuitem', { name: /^Hands-off/ })),
  );
  const dialog = await screen.findByRole('alertdialog', {
    name: 'Turn on Hands-off?',
  });
  // Nothing changes until the person turns it on.
  expect(mock.controller.intent).not.toHaveBeenCalled();
  expect(within(dialog).getByText(/Screen and camera captures/)).toBeVisible();
  expect(
    within(dialog).getByText(/Blocked commands, settings you’ve switched off/),
  ).toBeVisible();
  // Money always asks, on Hands-off too: payments are listed as what stays, never as what it skips.
  const [skips, stays] = within(dialog).getAllByRole('list');
  expect(skips.textContent).not.toMatch(/payment|purchase/i);
  expect(
    within(stays).getByText(
      'Payments: only you can approve them, apart from an allowance you set yourself',
    ),
  ).toBeVisible();
  // The workspace folder itself stays too: the file tools never delete or move it, at any level.
  expect(
    within(stays).getByText(
      'Your workspace folder itself is never deleted or moved',
    ),
  ).toBeVisible();
  await act(async () =>
    fireEvent.click(within(dialog).getByRole('button', { name: 'Turn on' })),
  );
  expect(mock.controller.intent.mock.calls[0][2]).toMatchObject({
    approval_mode: 'full',
    confirm_full_autonomy: true,
  });
});

it('never shows the dialog again once Hands-off was turned on', async () => {
  withApproval('auto', {
    full_autonomy_confirmed: true,
    full_autonomy_available: true,
  });
  render(
    <OverlayProvider>
      <ComposerControls onError={vi.fn()} onNotice={vi.fn()} />
    </OverlayProvider>,
  );
  const approvals = await menu('Approvals: Auto');
  await act(async () =>
    fireEvent.click(approvals.getByRole('menuitem', { name: /^Hands-off/ })),
  );
  expect(screen.queryByRole('alertdialog')).toBeNull();
  expect(mock.controller.intent.mock.calls[0][2].approval_mode).toBe('full');
  expect(mock.controller.intent.mock.calls[0][2]).not.toHaveProperty(
    'confirm_full_autonomy',
  );
});

it('reads Hands-off in words while it is on', () => {
  withApproval('full', {
    full_autonomy_confirmed: true,
    full_autonomy_available: true,
  });
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  const control = screen.getByRole('button', {
    name: 'Approvals: Hands-off',
  });
  expect(control).toHaveTextContent('Hands-off');
  expect(control).toHaveClass('composer-shield-full');
});

it.each([
  ['approve', 'Ask'],
  ['auto', 'Auto'],
  ['block', 'Block'],
] as const)(
  'names the level in the approvals button under %s too (U7)',
  (mode, level) => {
    withApproval(mode);
    render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
    expect(
      screen.getByRole('button', { name: `Approvals: ${level}` }),
    ).toBeVisible();
  },
);

it('keeps Hands-off on view in a one-line composer too, opening the + menu', async () => {
  withApproval('full', {
    full_autonomy_confirmed: true,
    full_autonomy_available: true,
  });
  render(
    <ComposerControls
      onError={vi.fn()}
      onNotice={vi.fn()}
      singleLine
      contextUsage={null}
    />,
  );
  const chip = screen.getByRole('button', { name: 'Approvals: Hands-off' });
  expect(chip).toHaveTextContent('Hands-off');
  await act(async () => fireEvent.click(chip));
  expect(
    within(screen.getByRole('menu')).getByRole('menuitem', {
      name: /^Approvals/,
    }),
  ).toHaveTextContent('Hands-off');
});

it('does not offer Hands-off in a conversation other people share', async () => {
  withApproval('auto', {
    full_autonomy_confirmed: true,
    full_autonomy_available: false,
  });
  render(<ComposerControls onError={vi.fn()} onNotice={vi.fn()} />);
  const approvals = await menu('Approvals: Auto');
  const full = approvals.getByRole('menuitem', { name: /^Hands-off/ });
  expect(full).toHaveAttribute('aria-disabled', 'true');
  expect(
    approvals.getByText(
      'Other people share this conversation, so it runs on Auto at most.',
    ),
  ).toBeVisible();
});

it('hands Add resource the + trigger so focus can return to it', async () => {
  const onAddResource = vi.fn();
  render(
    <ComposerControls
      onError={vi.fn()}
      onNotice={vi.fn()}
      onAddResource={onAddResource}
    />,
  );
  const more = await menu('Add files and more');
  await act(async () =>
    fireEvent.click(more.getByRole('menuitem', { name: 'Add resource…' })),
  );
  expect(onAddResource).toHaveBeenCalledWith(
    screen.getByRole('button', { name: 'Add files and more' }),
  );
});

it('switches a ready app on or off for this chat, shows why the profile leaves one out, and finds more', async () => {
  const composer = {
    schema_version: 1 as const,
    conversation_id: 'conversation-a',
    conversation_revision: '17',
    composer_revision: 'composer-1',
    library: { availability: 'available' as const, revision: 'library-1' },
    smart_skills_off: false,
    active_skills: [],
    suggestions: [],
    commands: [],
    command_total: 0,
    commands_truncated: false,
    apps: [
      {
        item_id: 'mcp:linear',
        app_id: 'linear',
        name: 'Linear',
        icon: 'letter:L',
        on: true,
        available: true,
      },
      {
        item_id: 'mcp:notion',
        app_id: 'notion',
        name: 'Notion',
        icon: 'letter:N',
        on: false,
        available: true,
      },
      {
        item_id: 'mcp:figma',
        app_id: 'figma',
        name: 'Figma',
        icon: 'letter:F',
        on: true,
        available: false,
        reason: "This chat's agent profile doesn't use it.",
      },
      {
        item_id: 'builtin:account:github',
        app_id: 'github',
        name: 'GitHub account',
        icon: 'letter:G',
        on: true,
        available: true,
        switchable: false,
        reason: 'Used by skills and Developer, not by chat tools.',
      },
    ],
  };
  render(
    <ComposerControls
      composer={composer}
      onError={vi.fn()}
      onNotice={vi.fn()}
    />,
  );
  const more = await menu('Add files and more');
  expect(more.getByRole('menuitem', { name: /^Apps.*1 on/ })).toBeVisible();
  const apps = await submenu(more, /^Apps/);
  expect(
    apps.getByRole('menuitemcheckbox', { name: 'Linear' }),
  ).toHaveAttribute('aria-checked', 'true');
  expect(
    apps.getByRole('menuitemcheckbox', { name: /^Figma/ }),
  ).toHaveAttribute('aria-disabled', 'true');
  expect(apps.getByText(/agent profile doesn't use it/)).toBeVisible();
  // Built in without chat tools: listed as in Your apps, with why it has no switch.
  expect(
    apps.getByRole('menuitem', { name: /^GitHub account/ }),
  ).toHaveAttribute('aria-disabled', 'true');
  expect(apps.queryByRole('menuitemcheckbox', { name: /^GitHub/ })).toBeNull();
  expect(apps.getByText(/not by chat tools/)).toBeVisible();
  await act(async () =>
    fireEvent.click(apps.getByRole('menuitemcheckbox', { name: 'Notion' })),
  );
  expect(mock.controller.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.apps',
    { item_id: 'mcp:notion', on: true },
    '17',
  );
  await act(async () =>
    fireEvent.click(apps.getByRole('menuitem', { name: 'Find more apps' })),
  );
  expect(mock.navigate).toHaveBeenCalledWith('/settings/apps');
});

// ------------------------------------------------- the phone's + sheet (B2)

/** A phone sheet row that opens the next level, in the same sheet. */
async function below(sheet: ReturnType<typeof within>, name: RegExp) {
  await act(async () => fireEvent.click(sheet.getByRole('menuitem', { name })));
  return within(screen.getByRole('menu'));
}

async function chatSettings(more: ReturnType<typeof within>) {
  await act(async () =>
    fireEvent.click(more.getByRole('menuitem', { name: /^Chat settings/ })),
  );
  return within(screen.getByRole('menu', { name: 'Chat settings' }));
}

it("opens the phone's + on Camera, Photos and Files, then the chat's apps, skills and settings", async () => {
  const onAttach = vi.fn();
  render(
    <ComposerControls
      onError={vi.fn()}
      onNotice={vi.fn()}
      onAttach={onAttach}
      phone
      singleLine
    />,
  );
  const more = await menu('Add files and more');
  // The model is in the header and the context line in the details.
  expect(more.queryByRole('menuitem', { name: /^Model/ })).toBeNull();
  expect(
    more.queryByText('Context will appear after the next response'),
  ).toBeNull();
  expect(more.queryByRole('menuitem', { name: /^Approvals/ })).toBeNull();
  const tiles = within(more.getByRole('group', { name: 'Attach' }));
  expect(
    tiles.getAllByRole('menuitem').map((tile) => tile.textContent),
  ).toEqual(['Camera', 'Photos', 'Files']);
  // The limit is said before anything is refused (U18).
  expect(
    tiles.getByRole('menuitem', { name: 'Photos' }),
  ).toHaveAccessibleDescription(/^Up to \d+ MB each$/);
  expect(
    more.getByRole('menuitem', { name: /^Chat settings/ }),
  ).toHaveTextContent('Approvals: Ask · Agent: Writer · Mode: Agent');
  await act(async () =>
    fireEvent.click(tiles.getByRole('menuitem', { name: 'Camera' })),
  );
  expect(onAttach).toHaveBeenLastCalledWith({
    accept: 'image/*',
    capture: 'environment',
  });
  for (const [name, picker] of [
    ['Photos', { accept: 'image/*' }],
    ['Files', {}],
  ] as const) {
    const sheet = await menu('Add files and more');
    await act(async () =>
      fireEvent.click(sheet.getByRole('menuitem', { name })),
    );
    expect(onAttach).toHaveBeenLastCalledWith(picker);
  }
});

it('goes one level down to Chat settings and back to + in the same sheet', async () => {
  render(
    <ComposerControls onError={vi.fn()} onNotice={vi.fn()} phone singleLine />,
  );
  const settings = await chatSettings(await menu('Add files and more'));
  expect(
    settings
      .getAllByRole('menuitem')
      .map((item) => item.getAttribute('aria-label') ?? item.textContent),
  ).toEqual([
    'Back',
    expect.stringMatching(/^Approvals/),
    expect.stringMatching(/^Agent/),
    expect.stringMatching(/^Mode/),
  ]);
  // A choice is one more level down, and ‹ goes back up to Chat settings.
  const agents = await below(settings, /^Agent/);
  expect(screen.getByRole('menu', { name: 'Agent' })).toBeInTheDocument();
  expect(agents.getByRole('menuitemradio', { name: 'Writer' })).toHaveAttribute(
    'aria-checked',
    'true',
  );
  await act(async () =>
    fireEvent.click(agents.getByRole('menuitem', { name: 'Back' })),
  );
  expect(screen.getByRole('menu', { name: 'Chat settings' })).toBeVisible();
  await act(async () =>
    fireEvent.click(settings.getByRole('menuitem', { name: 'Back' })),
  );
  const plus = within(screen.getByRole('menu', { name: 'Add files and more' }));
  // ← and Escape go back to + too, as out of a submenu.
  for (const key of ['ArrowLeft', 'Escape']) {
    const again = await chatSettings(plus);
    await act(async () =>
      fireEvent.keyDown(again.getByRole('menuitem', { name: /^Agent/ }), {
        key,
      }),
    );
    expect(
      screen.getByRole('menu', { name: 'Add files and more' }),
    ).toBeInTheDocument();
  }
});

it("changes Approvals from the phone's Chat settings, asking once before Hands-off", async () => {
  withApproval('approve');
  render(
    <OverlayProvider>
      <ComposerControls onError={vi.fn()} onNotice={vi.fn()} phone singleLine />
    </OverlayProvider>,
  );
  let settings = await chatSettings(await menu('Add files and more'));
  expect(
    settings.getByRole('menuitem', { name: /^Approvals/ }),
  ).toHaveTextContent('Ask');
  let levels = await below(settings, /^Approvals/);
  await act(async () =>
    fireEvent.click(levels.getByRole('menuitemradio', { name: /^Auto/ })),
  );
  expect(mock.controller.intent).toHaveBeenLastCalledWith(
    'conversation-a',
    'conversation.controls',
    expect.objectContaining({ approval_mode: 'auto' }),
    '17',
  );
  mock.controller.intent.mockClear();
  settings = within(screen.getByRole('menu', { name: 'Chat settings' }));
  levels = await below(settings, /^Approvals/);
  await act(async () =>
    fireEvent.click(levels.getByRole('menuitemradio', { name: /^Hands-off/ })),
  );
  const dialog = await screen.findByRole('alertdialog', {
    name: 'Turn on Hands-off?',
  });
  // Nothing changes until the person turns it on.
  expect(mock.controller.intent).not.toHaveBeenCalled();
  await act(async () =>
    fireEvent.click(within(dialog).getByRole('button', { name: 'Turn on' })),
  );
  expect(mock.controller.intent.mock.calls[0][2]).toMatchObject({
    approval_mode: 'full',
    confirm_full_autonomy: true,
  });
});

it("keeps Hands-off on view beside a phone's +, and a tap on it opens the levels", async () => {
  withApproval('full', {
    full_autonomy_confirmed: true,
    full_autonomy_available: true,
  });
  render(
    <ComposerControls onError={vi.fn()} onNotice={vi.fn()} phone singleLine />,
  );
  const chip = screen.getByRole('button', { name: 'Approvals: Hands-off' });
  expect(chip).toHaveTextContent('Hands-off');
  await act(async () => fireEvent.click(chip));
  const levels = within(screen.getByRole('menu', { name: 'Approvals' }));
  expect(
    levels.getByRole('menuitemradio', { name: /^Hands-off/ }),
  ).toHaveAttribute('aria-checked', 'true');
  await act(async () =>
    fireEvent.click(levels.getByRole('menuitemradio', { name: /^Ask/ })),
  );
  expect(mock.controller.intent).toHaveBeenLastCalledWith(
    'conversation-a',
    'conversation.controls',
    expect.objectContaining({ approval_mode: 'approve' }),
    '17',
  );
});

it("switches Incognito in place from the phone's Chat settings", async () => {
  mock.state.conversation = {
    id: 'conversation-a',
    revision: '17',
    incognito: false,
  };
  render(
    <OverlayProvider>
      <ComposerControls onError={vi.fn()} onNotice={vi.fn()} phone singleLine />
    </OverlayProvider>,
  );
  const settings = await chatSettings(await menu('Add files and more'));
  const incognito = settings.getByRole('menuitemcheckbox', {
    name: /^Incognito/,
  });
  expect(incognito).toHaveAttribute('aria-checked', 'false');
  expect(incognito).toHaveTextContent('Keep this chat out of memory');
  await act(async () => fireEvent.click(incognito));
  expect(mock.controller.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.incognito',
    { incognito: true },
    '17',
  );
  // The sheet stays open on Chat settings.
  expect(screen.getByRole('menu', { name: 'Chat settings' })).toBeVisible();
});

it("chooses the design a phone's chat writes to, or adds one, in Chat settings", async () => {
  const onChange = vi.fn();
  const onAddResource = vi.fn();
  const deck = {
    binding: {
      binding_id: 'binding-deck',
      kind: 'artifact',
      resource_id: 'deck-1',
    },
    title: 'Community workshop deck',
    available: true,
  } as unknown as ResourceView;
  const { rerender } = render(
    <ComposerControls
      onError={vi.fn()}
      onNotice={vi.fn()}
      phone
      singleLine
      onAddResource={onAddResource}
      targets={{ resources: [deck], selected: ['binding-deck'], onChange }}
    />,
  );
  let settings = await chatSettings(await menu('Add files and more'));
  expect(
    settings.getByRole('menuitem', { name: /^Work in a folder or design/ }),
  ).toHaveTextContent('Community workshop deck');
  const targets = await below(settings, /^Work in a folder or design/);
  expect(
    targets.getByRole('menuitemradio', { name: 'Community workshop deck' }),
  ).toHaveAttribute('aria-checked', 'true');
  await act(async () =>
    fireEvent.click(targets.getByRole('menuitemradio', { name: 'None' })),
  );
  expect(onChange).toHaveBeenCalledWith('artifact', null);
  // With nothing bound yet, the row adds a folder or design.
  rerender(
    <ComposerControls
      onError={vi.fn()}
      onNotice={vi.fn()}
      phone
      singleLine
      onAddResource={onAddResource}
      targets={{ resources: [], selected: [], onChange }}
    />,
  );
  settings = await chatSettings(await menu('Add files and more'));
  await act(async () =>
    fireEvent.click(
      settings.getByRole('menuitem', { name: 'Work in a folder or design' }),
    ),
  );
  expect(onAddResource).toHaveBeenCalledWith(
    screen.getByRole('button', { name: 'Add files and more' }),
  );
});

it("asks about a document from the phone's + (H3)", async () => {
  const onAddDocument = vi.fn();
  render(
    <ComposerControls
      onError={vi.fn()}
      onNotice={vi.fn()}
      onAddDocument={onAddDocument}
      phone
      singleLine
    />,
  );
  fireEvent.keyDown(
    screen.getByRole('button', { name: 'Add files and more' }),
    { key: 'Enter' },
  );
  fireEvent.click(
    await screen.findByRole('menuitem', { name: /^Ask about a document/ }),
  );
  expect(onAddDocument).toHaveBeenCalledTimes(1);
});
