import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type {
  RowBotSandboxItems,
  RowBotSandboxKeepView,
  RowBotSandboxPage,
  RowBotSandboxView,
} from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import { MemoryRouter } from 'react-router-dom';
import { SandboxPanel, SandboxSettings } from './SandboxSettings';

function box(patch: Partial<RowBotSandboxView> = {}): RowBotSandboxView {
  return {
    sandbox_id: 'box-0a0b0c0d',
    name: 'Demo shop',
    pack: 'shop',
    pack_name: 'A small shop, with its own web app',
    status: 'running',
    url: 'http://127.0.0.1:51234/app-v2/',
    problem: '',
    sign_ins: [],
    ...patch,
  };
}

function setup(page: RowBotSandboxPage, row?: { at: string }) {
  const controller = {
    rowBotSandboxes: vi.fn(async () => page),
    createRowBotSandbox: vi.fn(async () => box({ status: 'stopped' })),
    actOnRowBotSandbox: vi.fn(async () => box({ status: 'stopped' })),
    rowBotSandboxLink: vi.fn(async () => ({
      url: 'http://127.0.0.1:51234/app-v2/#sign-in=once',
    })),
    deleteRowBotSandbox: vi.fn(async () => ({ ...page, items: [] })),
  } as unknown as ClientController & Record<string, ReturnType<typeof vi.fn>>;
  const platform = {
    openExternal: vi.fn(async () => null),
  } as unknown as ClientPlatform & Record<string, ReturnType<typeof vi.fn>>;
  render(
    <RuntimeContext.Provider value={{ controller, platform }}>
      <OverlayProvider>
        {row ? (
          <MemoryRouter initialEntries={[row.at]}>
            <SandboxSettings />
          </MemoryRouter>
        ) : (
          <SandboxPanel />
        )}
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  return { controller, platform };
}

it('lends a sandbox the GitHub sign-in, or takes it back, from its menu', async () => {
  const user = userEvent.setup();
  const { controller } = setup({
    available: true,
    sign_ins: [],
    items: [
      box({ github: 'off' }),
      box({
        sandbox_id: 'box-1a1b1c1d',
        name: 'Lent',
        github: 'on',
        sign_ins: ['GitHub (lent)'],
      }),
      box({ sandbox_id: 'box-2a2b2c2d', name: 'None here', github: 'none' }),
    ],
  });
  const menu = async (name: string) =>
    user.click(
      await screen.findByRole('button', { name: `More actions for ${name}` }),
    );
  await menu(box({}).name);
  await user.click(
    screen.getByRole('menuitem', { name: /Lend your GitHub sign-in/ }),
  );
  expect(controller.actOnRowBotSandbox).toHaveBeenLastCalledWith(
    box({}).sandbox_id,
    'lend-github',
  );
  await menu('Lent');
  await user.click(
    screen.getByRole('menuitem', { name: /Stop lending GitHub/ }),
  );
  expect(controller.actOnRowBotSandbox).toHaveBeenLastCalledWith(
    'box-1a1b1c1d',
    'stop-github',
  );
  await menu('None here');
  expect(screen.queryByRole('menuitem', { name: /GitHub/ })).toBeNull();
});

it('says a lent sign-in needs signing in again, with the way to do it', async () => {
  setup({
    items: [
      box({
        sign_ins: ['ChatGPT / Codex (lent)'],
        sign_in_problems: [
          { provider_id: 'codex', name: 'ChatGPT / Codex', why: 'ended' },
        ],
      }),
      box({
        sandbox_id: 'box-1a1b1c1d',
        name: 'Fine',
        sign_ins: ['ChatGPT / Codex (lent)'],
      }),
      box({
        sandbox_id: 'box-2a2b2c2d',
        name: 'Unread',
        sign_ins: ['Grok (lent)'],
        sign_in_problems: [
          { provider_id: 'xai_oauth', name: 'Grok', why: 'unread' },
        ],
      }),
    ],
    available: true,
    sign_ins: [],
  });

  const [ended, fine, unread] = await screen.findAllByRole('listitem');
  expect(ended).toHaveTextContent(
    'ChatGPT / Codex needs signing in again before this sandbox can use it.',
  );
  expect(
    within(ended!).getByRole('link', { name: 'Sign in again' }),
  ).toHaveAttribute('href', '/app-v2/settings/models?provider=codex');
  expect(within(fine!).queryByRole('link')).toBeNull();
  // A keychain that couldn't be read for a moment doesn't ask for a new sign-in.
  expect(unread).toHaveTextContent(
    'Row-Bot couldn’t read your Grok sign-in just now.',
  );
  expect(unread).not.toHaveTextContent('signing in again');
  expect(
    within(unread!).getByRole('link', { name: 'Check the sign-in' }),
  ).toHaveAttribute('href', '/app-v2/settings/models?provider=xai_oauth');
});

it('lists sandboxes with their state, opens a running one signed in, and confirms before deleting', async () => {
  const { controller, platform } = setup({
    items: [box()],
    sign_ins: [],
    available: true,
  });
  const list = await screen.findByRole('list', { name: 'Sandboxes' });
  const row = within(list).getByRole('listitem');
  expect(row).toHaveTextContent('Demo shop');
  expect(row).toHaveTextContent('Running');
  await userEvent.click(
    within(row).getByRole('button', { name: 'Open Demo shop' }),
  );
  expect(platform.openExternal).toHaveBeenCalledWith(
    'http://127.0.0.1:51234/app-v2/#sign-in=once',
  );
  await userEvent.click(
    within(row).getByRole('button', { name: 'Delete Demo shop' }),
  );
  expect(controller.deleteRowBotSandbox).not.toHaveBeenCalled();
  expect(within(row).getByRole('group', { name: 'Confirm' })).toHaveTextContent(
    'Delete this sandbox and everything in it?',
  );
  await userEvent.click(within(row).getByRole('button', { name: 'Delete' }));
  expect(controller.deleteRowBotSandbox).toHaveBeenCalledWith('box-0a0b0c0d');
});

it('says what stayed of a deleted sandbox, and where (U136)', async () => {
  const { controller } = setup({
    items: [box()],
    sign_ins: [],
    available: true,
  });
  const stayed =
    'The sandbox was deleted, but data/tasks.db stayed: another program is using it.';
  vi.mocked(controller.deleteRowBotSandbox).mockResolvedValueOnce({
    items: [],
    sign_ins: [],
    available: true,
    stayed,
  });
  await userEvent.click(
    await screen.findByRole('button', { name: 'Delete Demo shop' }),
  );
  await userEvent.click(screen.getByRole('button', { name: 'Delete' }));
  // In the panel itself: a notice would be behind its dialog.
  expect(await screen.findByRole('alert')).toHaveTextContent(stayed);
  expect(screen.queryByText(stayed, { selector: '.toast *' })).toBeNull();
});

it('takes back the person’s yes to Row-Bot using it', async () => {
  const { controller } = setup({
    items: [box({ row_bot_use: true })],
    sign_ins: [],
    available: true,
  });
  const row = within(
    await screen.findByRole('list', { name: 'Sandboxes' }),
  ).getByRole('listitem');
  expect(row).toHaveTextContent('Row-Bot may use it for you');
  await userEvent.click(
    within(row).getByRole('button', { name: 'More actions for Demo shop' }),
  );
  await userEvent.click(
    await screen.findByRole('menuitem', { name: /Stop Row-Bot using it/ }),
  );
  expect(controller.actOnRowBotSandbox).toHaveBeenCalledWith(
    'box-0a0b0c0d',
    'stop-use',
  );
});

it('makes a new sandbox, empty: there is no pack to choose', async () => {
  const { controller } = setup({
    items: [],
    sign_ins: [],
    available: true,
  });
  const form = await screen.findByRole('group', { name: 'New sandbox' });
  expect(
    within(form).queryByRole('group', { name: 'Sign-ins it may use' }),
  ).not.toBeInTheDocument();
  expect(within(form).queryByLabelText('Starts with')).not.toBeInTheDocument();
  expect(within(form).getByLabelText('Name')).toHaveAttribute(
    'placeholder',
    'Sandbox',
  );
  await userEvent.type(within(form).getByLabelText('Name'), 'Invoice trial');
  await userEvent.click(
    within(form).getByRole('button', { name: 'New sandbox' }),
  );
  expect(controller.createRowBotSandbox).toHaveBeenCalledWith({
    name: 'Invoice trial',
    sign_ins: [],
  });
});

it('suggests the name a new unnamed sandbox will get: Sandbox, then Sandbox 2', async () => {
  setup({
    items: [
      box({ sandbox_id: 'box-1', name: 'Sandbox' }),
      box({ sandbox_id: 'box-2', name: 'sandbox 2' }),
    ],
    sign_ins: [],
    available: true,
  });
  const form = await screen.findByRole('group', { name: 'New sandbox' });
  expect(within(form).getByLabelText('Name')).toHaveAttribute(
    'placeholder',
    'Sandbox 3',
  );
});

it('lends a new sandbox only the sign-ins the person switches on, none by default, and shows what each one uses', async () => {
  const { controller } = setup({
    items: [box({ sign_ins: ['OpenRouter'] })],
    sign_ins: [
      { provider_id: 'openai', name: 'OpenAI API', how: 'copied' },
      { provider_id: 'openrouter', name: 'OpenRouter', how: 'copied' },
      { provider_id: 'codex', name: 'ChatGPT / Codex', how: 'lent' },
      {
        provider_id: 'claude_subscription',
        name: 'Claude (your Claude plan)',
        how: 'own_app',
      },
    ],
    available: true,
  });
  const row = within(
    await screen.findByRole('list', { name: 'Sandboxes' }),
  ).getByRole('listitem');
  expect(row).toHaveTextContent('Uses your sign-in: OpenRouter');
  const form = screen.getByRole('group', { name: 'New sandbox' });
  const lend = within(form).getByRole('group', {
    name: 'Sign-ins it may use',
  });
  // Keys are copied; ChatGPT is lent while it runs, never copied (SB4).
  expect(lend).toHaveTextContent(
    'Copied keys are removed when the sandbox is deleted. Others sign in inside it.',
  );
  expect(lend).toHaveTextContent(
    'Models on this computer work without a sign-in.',
  );
  expect(
    within(lend).getByRole('switch', { name: 'Lend ChatGPT / Codex' }),
  ).toHaveAccessibleDescription('Lent while it runs, never copied');
  expect(
    within(lend).getByRole('switch', { name: 'Lend OpenAI API' }),
  ).toHaveAccessibleDescription('Key copied in');
  expect(
    within(lend).getByRole('switch', {
      name: 'Lend Claude (your Claude plan)',
    }),
  ).toHaveAccessibleDescription('Your Claude app’s own sign-in, never copied');
  // Nothing is lent or copied until the person switches it on.
  for (const toggle of within(lend).getAllByRole('switch'))
    expect(toggle).not.toBeChecked();
  await userEvent.click(
    within(form).getByRole('button', { name: 'New sandbox' }),
  );
  expect(controller.createRowBotSandbox).toHaveBeenLastCalledWith({
    name: '',
    sign_ins: [],
  });
  await userEvent.click(
    within(lend).getByRole('switch', { name: 'Lend OpenRouter' }),
  );
  await userEvent.click(
    within(lend).getByRole('switch', { name: 'Lend ChatGPT / Codex' }),
  );
  await userEvent.click(
    within(form).getByRole('button', { name: 'New sandbox' }),
  );
  expect(controller.createRowBotSandbox).toHaveBeenLastCalledWith({
    name: '',
    sign_ins: ['openrouter', 'codex'],
  });
});

it('names the pack only of a sandbox Row-Bot made from one, never of an empty one', async () => {
  setup({
    items: [
      box({ sandbox_id: 'box-00000001', status: 'stopped', url: '' }),
      box({
        sandbox_id: 'box-00000002',
        name: 'Invoice trial',
        pack: 'empty',
        pack_name: 'Empty',
        status: 'stopped',
        url: '',
      }),
    ],
    sign_ins: [],
    available: true,
  });
  const [made, empty] = await screen.findAllByRole('listitem');
  expect(made).toHaveTextContent('A small shop, with its own web app');
  expect(empty).toHaveTextContent('Invoice trial');
  expect(empty).not.toHaveTextContent('Empty');
});

it('shows nothing inside a sandbox, which starts none of its own', async () => {
  const { controller } = setup(
    { items: [], sign_ins: [], available: false },
    { at: '/settings/data' },
  );
  await vi.waitFor(() => expect(controller.rowBotSandboxes).toHaveBeenCalled());
  expect(screen.queryByText(/^Sandboxes/)).not.toBeInTheDocument();
});

it('is one row on Data, "Sandboxes · N", that opens them in their own panel (audit #9)', async () => {
  setup(
    {
      items: [
        box(),
        box({ sandbox_id: 'box-2', name: 'Spare', status: 'stopped' }),
      ],
      sign_ins: [],
      available: true,
    },
    { at: '/settings/data' },
  );
  expect(await screen.findByText('Sandboxes · 2')).toBeVisible();
  expect(screen.getByText('1 running')).toBeVisible();
  // The list and the New sandbox form wait in the panel.
  expect(screen.queryByRole('group', { name: 'New sandbox' })).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: 'Open Sandboxes' }));
  const panel = await screen.findByRole('dialog', { name: 'Sandboxes' });
  expect(
    await within(panel).findByRole('list', { name: 'Sandboxes' }),
  ).toHaveTextContent('Spare');
  expect(
    within(panel).getByRole('group', { name: 'New sandbox' }),
  ).toBeVisible();
  // It opens on the Name field, not on its close button.
  await vi.waitFor(() =>
    expect(within(panel).getByRole('textbox', { name: 'Name' })).toHaveFocus(),
  );
});

it('opens the panel straight away from a link to #sandboxes', async () => {
  setup(
    { items: [], sign_ins: [], available: true },
    { at: '/settings/data#sandboxes' },
  );
  const panel = await screen.findByRole('dialog', { name: 'Sandboxes' });
  expect(
    await within(panel).findByRole('group', { name: 'New sandbox' }),
  ).toBeVisible();
  expect(screen.getByText('None yet')).toBeInTheDocument();
});

it('saves a starting point at once, asks before replacing it, and resets to it or afresh', async () => {
  const { controller } = setup({
    items: [box({ status: 'stopped', url: '' })],
    sign_ins: [],
    available: true,
  });
  let row = within(
    await screen.findByRole('list', { name: 'Sandboxes' }),
  ).getByRole('listitem');
  await userEvent.click(
    within(row).getByRole('button', {
      name: 'Save Demo shop as its starting point',
    }),
  );
  expect(controller.actOnRowBotSandbox).toHaveBeenCalledWith(
    'box-0a0b0c0d',
    'save',
  );
  await userEvent.click(
    within(row).getByRole('button', { name: 'Reset Demo shop' }),
  );
  expect(within(row).getByRole('group', { name: 'Confirm' })).toHaveTextContent(
    'Reset it? Its chats and changes go.',
  );
  expect(
    within(row).queryByRole('button', { name: 'Start afresh' }),
  ).not.toBeInTheDocument();
  await userEvent.click(within(row).getByRole('button', { name: 'Cancel' }));

  // Saved: the row says when, and Reset goes back there unless the person starts afresh.
  vi.mocked(controller.rowBotSandboxes).mockResolvedValue({
    items: [box({ status: 'stopped', url: '', saved_at: 1_796_000_000 })],
    sign_ins: [],
    available: true,
  });
  vi.mocked(controller.actOnRowBotSandbox).mockClear();
  await userEvent.click(
    within(row).getByRole('button', { name: 'Start Demo shop' }),
  );
  row = within(screen.getByRole('list', { name: 'Sandboxes' })).getByRole(
    'listitem',
  );
  expect(row).toHaveTextContent('Starting point saved');
  await userEvent.click(
    within(row).getByRole('button', {
      name: 'Save Demo shop as its starting point',
    }),
  );
  expect(within(row).getByRole('group', { name: 'Confirm' })).toHaveTextContent(
    'Replace its starting point with how it is now?',
  );
  await userEvent.click(within(row).getByRole('button', { name: 'Save' }));
  expect(controller.actOnRowBotSandbox).toHaveBeenLastCalledWith(
    'box-0a0b0c0d',
    'save',
  );
  await userEvent.click(
    within(row).getByRole('button', {
      name: 'Reset Demo shop to its starting point',
    }),
  );
  expect(within(row).getByRole('group', { name: 'Confirm' })).toHaveTextContent(
    'Reset Demo shop? Chats and changes since the starting point go.',
  );
  await userEvent.click(
    within(row).getByRole('button', { name: 'Start afresh' }),
  );
  expect(controller.actOnRowBotSandbox).toHaveBeenLastCalledWith(
    'box-0a0b0c0d',
    'reset-to-pack',
  );
});

it('says when an unused sandbox will be deleted unless it is started', async () => {
  setup({
    items: [box({ status: 'stopped', url: '', deletes_at: 1_796_000_000 })],
    sign_ins: [],
    available: true,
  });
  const row = within(
    await screen.findByRole('list', { name: 'Sandboxes' }),
  ).getByRole('listitem');
  expect(row).toHaveTextContent(
    /Unused for weeks: deleted on .+ unless you start it/,
  );
});

it('asks before a Save restarts a sandbox whose chat is still working', async () => {
  const { controller } = setup({
    items: [box()],
    sign_ins: [],
    available: true,
  });
  vi.mocked(controller.actOnRowBotSandbox).mockRejectedValueOnce({
    code: 'row_bot_sandbox_busy',
    status: 409,
  });
  const row = within(
    await screen.findByRole('list', { name: 'Sandboxes' }),
  ).getByRole('listitem');
  await userEvent.click(
    within(row).getByRole('button', {
      name: 'Save Demo shop as its starting point. Restarts the sandbox.',
    }),
  );
  const ask = await within(row).findByRole('group', { name: 'Confirm' });
  expect(ask).toHaveTextContent(
    'Saving restarts the sandbox, and a chat in it is still working. Save anyway?',
  );
  expect(within(row).queryByRole('alert')).not.toBeInTheDocument();
  await userEvent.click(
    within(ask).getByRole('button', { name: 'Save and restart' }),
  );
  expect(controller.actOnRowBotSandbox).toHaveBeenLastCalledWith(
    'box-0a0b0c0d',
    'save-restart',
  );
  expect(
    within(row).queryByRole('group', { name: 'Confirm' }),
  ).not.toBeInTheDocument();
});

const ITEMS: RowBotSandboxItems = {
  here: [
    { ref: 'workflow:Morning brief', kind: 'workflow', name: 'Morning brief' },
    { ref: 'skill:order-notes', kind: 'skill', name: 'Order notes' },
  ],
  there: [{ ref: 'workflow:Replies', kind: 'workflow', name: 'Replies' }],
};

it('brings the ticked items into a running sandbox and says what came', async () => {
  const { controller } = setup({
    items: [box()],
    sign_ins: [],
    available: true,
  });
  controller.rowBotSandboxItems = vi.fn(async () => ITEMS);
  controller.bringIntoRowBotSandbox = vi.fn(async () => ({
    lines: ['Brought workflow "Morning brief".'],
  }));
  const row = within(
    await screen.findByRole('list', { name: 'Sandboxes' }),
  ).getByRole('listitem');
  await userEvent.click(
    within(row).getByRole('button', { name: 'More actions for Demo shop' }),
  );
  await userEvent.click(
    await screen.findByRole('menuitem', { name: /Bring items in/ }),
  );
  const dialog = await screen.findByRole('dialog', {
    name: 'Bring items into Demo shop',
  });
  expect(
    within(dialog).getByRole('group', { name: 'Skills' }),
  ).toHaveTextContent('Order notes');
  expect(within(dialog).queryByText('Replies')).not.toBeInTheDocument();
  const bring = within(dialog).getByRole('button', { name: 'Bring in' });
  expect(bring).toBeDisabled();
  await userEvent.click(within(dialog).getByLabelText('Morning brief'));
  await userEvent.click(bring);
  expect(controller.bringIntoRowBotSandbox).toHaveBeenCalledWith(
    'box-0a0b0c0d',
    ['workflow:Morning brief'],
  );
  expect(await within(dialog).findByRole('status')).toHaveTextContent(
    'Brought workflow "Morning brief".',
  );
});

it('keeps a sandbox item only after its card, sending back the binding it showed', async () => {
  const { controller } = setup({
    items: [box()],
    sign_ins: [],
    available: true,
  });
  const binding = 'a'.repeat(64);
  controller.rowBotSandboxItems = vi.fn(async () => ITEMS);
  controller.keepFromRowBotSandbox = vi.fn(
    async (
      _id: string,
      _ref: string,
      sent = '',
    ): Promise<RowBotSandboxKeepView> =>
      sent
        ? { binding: '', said: 'Kept workflow "Replies" in your Row-Bot.' }
        : {
            binding,
            said: '',
            keep: {
              name: 'Demo shop',
              kind: 'workflow',
              item: 'Replies',
              new: true,
              changes: [
                {
                  label: 'Added step 1',
                  before: '',
                  after: 'Sign each reply.',
                },
              ],
              notes: [],
            },
          },
  );
  const row = within(
    await screen.findByRole('list', { name: 'Sandboxes' }),
  ).getByRole('listitem');
  await userEvent.click(
    within(row).getByRole('button', { name: 'More actions for Demo shop' }),
  );
  await userEvent.click(
    await screen.findByRole('menuitem', {
      name: /Use an item in your Row-Bot/,
    }),
  );
  const dialog = await screen.findByRole('dialog', {
    name: 'Use an item from Demo shop',
  });
  expect(within(dialog).queryByText('Morning brief')).not.toBeInTheDocument();
  await userEvent.click(
    within(dialog).getByRole('button', { name: 'Replies' }),
  );
  const card = await within(dialog).findByRole('complementary', {
    name: 'Use workflow “Replies” in your Row-Bot',
  });
  expect(card).toHaveTextContent('Sign each reply.');
  expect(controller.keepFromRowBotSandbox).toHaveBeenCalledTimes(1);
  await userEvent.click(within(card).getByRole('button', { name: 'Use it' }));
  expect(controller.keepFromRowBotSandbox).toHaveBeenLastCalledWith(
    'box-0a0b0c0d',
    'workflow:Replies',
    binding,
  );
  expect(await within(dialog).findByRole('status')).toHaveTextContent(
    'Kept workflow "Replies" in your Row-Bot.',
  );
});

it('copies a sandbox’s diagnostics and says what was copied', async () => {
  const writeText = vi.fn(async () => {});
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
  const { controller } = setup({
    items: [box({ status: 'failed' })],
    sign_ins: [],
    available: true,
  });
  controller.rowBotSandboxDiagnostics = vi.fn(async () => ({
    text: 'Sandbox Demo shop (shop): failed',
    copied: ['its start-up log', '2 settings files'],
  }));
  const row = within(
    await screen.findByRole('list', { name: 'Sandboxes' }),
  ).getByRole('listitem');
  await userEvent.click(
    within(row).getByRole('button', { name: 'More actions for Demo shop' }),
  );
  expect(
    screen.queryByRole('menuitem', { name: /Bring items in/ }),
  ).not.toBeInTheDocument();
  await userEvent.click(
    await screen.findByRole('menuitem', { name: /Copy diagnostics/ }),
  );
  expect(writeText).toHaveBeenCalledWith('Sandbox Demo shop (shop): failed');
  expect(
    await screen.findByText(
      'Copied diagnostics for Demo shop: its start-up log, 2 settings files. No keys.',
    ),
  ).toBeInTheDocument();
  vi.unstubAllGlobals();
});
