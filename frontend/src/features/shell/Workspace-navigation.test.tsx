import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  onTestFinished,
  vi,
} from 'vitest';
import {
  BrowserRouter,
  MemoryRouter,
  useLocation,
  useNavigate,
} from 'react-router-dom';
import type { ReactNode } from 'react';
import { ClientController } from '../../api/controller';
import { FixtureTransport } from '../../api/fixtures';
import { createFakePlatform } from '../../platform/fake';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider, useOverlay } from '../../ui/overlays';
import { deleteWithUndo } from './delete-with-undo';
import { homeDraft, setHomeDraft } from './new-chat';
import Workspace from './Workspace';
import { appPwaClient } from '../../pwa/client';
import { settingsReturnPath } from '../settings/return-path';

// JSDOM has no measured panes. Keep the production shell, navigation, router,
// composer and controller mounted while replacing only resize geometry.
vi.mock('react-resizable-panels', () => ({
  Group: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  Panel: ({ children }: { children: ReactNode }) => <div>{children}</div>,
  Separator: () => <div />,
  usePanelRef: () => ({ current: null }),
}));

const clients: ClientController[] = [];
beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
});
afterEach(() => {
  clients.splice(0).forEach((controller) => controller.dispose());
  vi.unstubAllGlobals();
});

function HistoryControls() {
  const navigate = useNavigate();
  const location = useLocation();
  return (
    <>
      <output aria-label="Current route">{location.pathname}</output>
      <button onClick={() => navigate(-1)}>Browser Back</button>
      <button onClick={() => navigate(1)}>Browser Forward</button>
    </>
  );
}

it.each([1440, 900])(
  'Home adds one history entry and Back restores the same composer and draft at width %i',
  async (width) => {
    vi.stubGlobal('innerWidth', width);
    vi.stubGlobal('innerHeight', 900);
    const transport = new FixtureTransport({ conversationCount: 2 });
    const controller = new ClientController(transport, () => 1);
    clients.push(controller);
    await controller.start();
    await controller.selectConversation('conversation-a');
    const rendered = render(
      <MemoryRouter initialEntries={['/conversations/conversation-a']}>
        <HistoryControls />
        <RuntimeContext.Provider
          value={{ controller, platform: createFakePlatform() }}
        >
          <OverlayProvider>
            <Workspace />
          </OverlayProvider>
        </RuntimeContext.Provider>
      </MemoryRouter>,
    );
    expect(rendered.container.querySelector('.app-header')).toBeNull();
    // A conversation carries the workspace controls in its own single header
    // row (a phone goes back instead: see below).
    expect(rendered.container.querySelector('.compact-controls')).toBeNull();
    expect(
      screen.getByRole('button', { name: 'Workspace commands' }),
    ).toBeVisible();
    expect(screen.getByRole('button', { name: 'Open panel' })).toBeVisible();
    const composer = screen.getByRole('textbox', {
      name: 'Message',
    });
    await act(async () =>
      fireEvent.change(composer, {
        target: { value: 'Unsent draft retained across Home and Back' },
      }),
    );
    const commands = transport.counters.commands;
    const subscriptions = transport.counters.subscribes;
    const selectionVersion = controller.getSelectionVersion();
    if (width < 1024)
      fireEvent.click(
        screen.getByRole('button', { name: 'Toggle navigation' }),
      );
    expect(screen.getByRole('button', { name: 'New chat' })).toBeVisible();
    await act(async () =>
      fireEvent.click(screen.getByRole('link', { name: 'Home' })),
    );
    expect(screen.getByLabelText('Current route').textContent).toBe('/');
    expect(screen.getByRole('heading', { name: 'Home' })).toBeVisible();
    expect(composer).not.toBeVisible();
    expect(screen.queryByRole('dialog')).toBeNull();
    for (let cycle = 0; cycle < 2; cycle++) {
      await act(async () =>
        fireEvent.click(screen.getByRole('button', { name: 'Browser Back' })),
      );
      expect(screen.getByLabelText('Current route').textContent).toBe(
        '/conversations/conversation-a',
      );
      expect(screen.getByRole('textbox', { name: 'Message' })).toBe(composer);
      expect(composer).toBeVisible();
      expect(composer).toHaveValue(
        'Unsent draft retained across Home and Back',
      );
      expect(controller.getSnapshot().selectedConversationId).toBe(
        'conversation-a',
      );
      expect(controller.getSelectionVersion()).toBe(selectionVersion);
      expect(transport.counters.commands).toBe(commands);
      expect(transport.counters.subscribes).toBe(subscriptions);
      if (cycle === 0)
        await act(async () =>
          fireEvent.click(
            screen.getByRole('button', { name: 'Browser Forward' }),
          ),
        );
    }
  },
);

it('explains disconnected conversation state, preserves the local draft, and restores send eligibility after reconnect', async () => {
  vi.stubGlobal('innerWidth', 1440);
  vi.stubGlobal('innerHeight', 900);
  class ReadyWorkspaceTransport extends FixtureTransport {
    workspace = vi.fn(async (conversationId: string) => ({
      conversation_id: conversationId,
      revision: '1',
      controls: {},
      profiles: [],
      resources: [],
      actions: [{ action: 'send' as const, ready: true }],
    }));
  }
  const transport = new ReadyWorkspaceTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  await controller.selectConversation('conversation-a');
  const rendered = render(
    <MemoryRouter initialEntries={['/conversations/conversation-a']}>
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
          <GoTo to="/settings/models">To settings</GoTo>
          <GoTo to="/conversations/conversation-a">To the chat</GoTo>
          <GoTo to="/conversations/conversation-b">To a new chat</GoTo>
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  const composer = screen.getByRole('textbox', { name: 'Message' });
  fireEvent.change(composer, { target: { value: 'Local reconnect draft' } });
  const send = screen.getByRole('button', { name: 'Send' });
  expect(send).toBeEnabled();
  await act(async () => controller.setOnline(false));
  const connectionStatus =
    rendered.container.querySelector('.connection-status');
  expect(connectionStatus).toHaveAttribute('role', 'status');
  expect(connectionStatus).toHaveTextContent('disconnected');
  const connectionAlert = screen
    .getByText('Connection interrupted', { exact: true })
    .closest('[role="alert"]');
  expect(connectionAlert).toHaveTextContent(
    'Disconnected. What you last saw is kept, and your unsent message stays on this device. Sending and live updates resume when Row-Bot reconnects.',
  );
  // Said once: the app's own offline line stays away while the banner shows.
  expect(appPwaClient.getSnapshot().bannerShown).toBe(true);
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'To settings' })),
  );
  expect(appPwaClient.getSnapshot().bannerShown).toBe(false);
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'To the chat' })),
  );
  expect(appPwaClient.getSnapshot().bannerShown).toBe(true);
  // A chat this device never loaded: the banner is drawn there too.
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'To a new chat' })),
  );
  expect(controller.getSnapshot().selectedConversationId).toBe(
    'conversation-b',
  );
  expect(screen.getByText('Connection interrupted')).toBeVisible();
  // Nor does it look like a new, empty chat.
  expect(
    screen.getByText('This chat opens when Row-Bot reconnects.'),
  ).toBeVisible();
  expect(screen.queryByText('What would you like to work on?')).toBeNull();
  expect(appPwaClient.getSnapshot().bannerShown).toBe(true);
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'To the chat' })),
  );
  expect(screen.getByRole('button', { name: 'Reconnect' })).toBeEnabled();
  const composerReason = screen.getByText(
    'Reconnect to send. Your draft remains on this device.',
  );
  expect(composerReason).toHaveAttribute('role', 'status');
  expect(send).toBeDisabled();
  expect(send).toHaveAttribute('aria-describedby', composerReason.id);
  expect(composer).toHaveValue('Local reconnect draft');
  const commands = transport.counters.commands;
  fireEvent.keyDown(composer, { key: 'Enter' });
  expect(transport.counters.commands).toBe(commands);
  await act(async () => controller.setOnline(true));
  await waitFor(() => expect(connectionStatus).toHaveTextContent('Connected'));
  expect(appPwaClient.getSnapshot().bannerShown).toBe(false);
  expect(
    screen.queryByText('Connection interrupted', { exact: true }),
  ).toBeNull();
  expect(screen.queryByText(/Reconnect to send/)).toBeNull();
  expect(composer).toHaveValue('Local reconnect draft');
  expect(send).toBeEnabled();
  expect(send).not.toHaveAttribute('aria-describedby');
});

function GoTo({ to, children }: { to: string; children: string }) {
  const navigate = useNavigate();
  return (
    <button type="button" onClick={() => navigate(to)}>
      {children}
    </button>
  );
}

function GoToSettings() {
  const navigate = useNavigate();
  return (
    <button onClick={() => navigate('/settings/buddy')}>Route elsewhere</button>
  );
}

it('closes the tablet navigation drawer when something in it changes the route', async () => {
  vi.stubGlobal('innerWidth', 900);
  vi.stubGlobal('innerHeight', 1180);
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  await controller.selectConversation('conversation-a');
  render(
    <MemoryRouter initialEntries={['/conversations/conversation-a']}>
      <HistoryControls />
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
          <GoToSettings />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Toggle navigation' }));
  expect(
    await screen.findByRole('dialog', { name: 'Conversations' }),
  ).toBeVisible();
  // Like Buddy settings in the drawer's footer: a route change from inside.
  await act(async () => {
    fireEvent.click(screen.getByText('Route elsewhere'));
  });
  await waitFor(() =>
    expect(screen.queryByRole('dialog', { name: 'Conversations' })).toBeNull(),
  );
  expect(screen.getByLabelText('Current route')).toHaveTextContent(
    '/settings/buddy',
  );
});

it('keeps Search out of a phone chat menu', async () => {
  vi.stubGlobal('innerWidth', 390);
  vi.stubGlobal('innerHeight', 844);
  const user = userEvent.setup();
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  await controller.selectConversation('conversation-a');
  render(
    <MemoryRouter initialEntries={['/conversations/conversation-a']}>
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  const menu = screen.getByRole('button', { name: 'Conversation menu' });
  await user.click(menu);
  expect(
    await screen.findByRole('menuitem', { name: 'Find in conversation' }),
  ).toBeVisible();
  expect(screen.queryByRole('menuitem', { name: 'Search' })).toBeNull();
});

it('goes Home and says so when the open conversation is deleted in another window', async () => {
  vi.stubGlobal('innerWidth', 390);
  vi.stubGlobal('innerHeight', 844);
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  await controller.selectConversation('conversation-a');
  render(
    <MemoryRouter initialEntries={['/conversations/conversation-a']}>
      <HistoryControls />
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  expect(screen.getByRole('textbox', { name: 'Message' })).toBeVisible();
  // Another window deleted it: the controller closes it.
  await act(async () => controller.forgetConversation('conversation-a'));
  await waitFor(() =>
    expect(screen.getByLabelText('Current route')).toHaveTextContent(/^\/$/),
  );
  expect(
    await screen.findByText('That conversation was deleted.'),
  ).toBeVisible();
});

it('remembers the chat Settings was opened from, for Close settings', async () => {
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  await controller.selectConversation('conversation-a');
  render(
    <MemoryRouter initialEntries={['/conversations/conversation-a']}>
      <HistoryControls />
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
          <GoToSettings />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  await act(async () => {
    fireEvent.click(screen.getByText('Route elsewhere'));
  });
  expect(screen.getByLabelText('Current route')).toHaveTextContent(
    '/settings/buddy',
  );
  expect(settingsReturnPath()).toBe('/conversations/conversation-a');
});

it('goes Home without "deleted elsewhere" when the person deletes the open chat with Undo', async () => {
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  await controller.selectConversation('conversation-a');
  render(
    <MemoryRouter initialEntries={['/conversations/conversation-a']}>
      <HistoryControls />
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
          <DeleteOpenChat controller={controller} />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  await act(async () => {
    fireEvent.click(screen.getByText('Delete the open chat'));
  });
  await waitFor(() =>
    expect(screen.getByLabelText('Current route')).toHaveTextContent(/^\/$/),
  );
  expect(await screen.findByText(/^Deleted '/)).toBeVisible();
  expect(screen.queryByText('That conversation was deleted.')).toBeNull();
});

function DeleteOpenChat({ controller }: { controller: ClientController }) {
  const overlay = useOverlay();
  return (
    <button
      onClick={() => {
        const row = controller
          .getSnapshot()
          .conversations.find((item) => item.id === 'conversation-a')!;
        deleteWithUndo(controller, overlay.notify, row);
      }}
    >
      Delete the open chat
    </button>
  );
}

it('stays on the chat while a sign-in is replaced after a restart', async () => {
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  await controller.selectConversation('conversation-a');
  render(
    <MemoryRouter initialEntries={['/conversations/conversation-a']}>
      <HistoryControls />
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  // A restart drops the session: the chat closes for a moment, then the app is ready again.
  const update = (patch: object) =>
    (controller as unknown as { update(patch: object): void }).update(patch);
  await act(async () =>
    update({ selectedConversationId: null, status: 'unauthorized' }),
  );
  await act(async () => update({ status: 'ready' }));
  expect(screen.getByLabelText('Current route')).toHaveTextContent(
    '/conversations/conversation-a',
  );
  expect(screen.queryByText('That conversation was deleted.')).toBeNull();
});

it('says whether the sidebar is open, and leaves out the conversation skip link in Settings', async () => {
  vi.stubGlobal('innerWidth', 1440);
  vi.stubGlobal('innerHeight', 900);
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  render(
    <MemoryRouter initialEntries={['/conversations/conversation-a']}>
      <HistoryControls />
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
          <GoToSettings />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  expect(
    screen.getAllByRole('button', { name: 'Toggle navigation' })[0],
  ).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByText('Skip to conversation')).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByText('Route elsewhere'));
  });
  expect(screen.queryByText('Skip to conversation')).toBeNull();
});

it("opens one new chat from the installed app's New chat shortcut", async () => {
  vi.stubGlobal('innerWidth', 390);
  vi.stubGlobal('innerHeight', 844);
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  const commands = transport.counters.commands;
  render(
    <MemoryRouter initialEntries={['/?new=chat']}>
      <HistoryControls />
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  await waitFor(
    () =>
      expect(screen.getByLabelText('Current route').textContent).toMatch(
        /^\/conversations\/fixture-/,
      ),
    { timeout: 3000 },
  );
  expect(screen.getByRole('textbox', { name: 'Message' })).toBeVisible();
  expect(transport.counters.commands).toBe(commands + 1);
});

it('keeps what was typed on Home while a slow New chat opens (M12)', async () => {
  vi.stubGlobal('innerWidth', 1440);
  vi.stubGlobal('innerHeight', 900);
  const transport = new FixtureTransport({ conversationCount: 2 });
  // Over a slow link the new chat takes a while to be made.
  let arrive!: () => void;
  const slow = new Promise<void>((resolve) => (arrive = resolve));
  const command = transport.command.bind(transport);
  vi.spyOn(transport, 'command').mockImplementation(async (...args) => {
    if (args[1].type === 'conversation.create') await slow;
    return command(...args);
  });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  render(
    <MemoryRouter initialEntries={['/']}>
      <HistoryControls />
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );

  const ask = await screen.findByRole(
    'textbox',
    { name: 'Ask Row-Bot' },
    { timeout: 3000 },
  );
  fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
  fireEvent.change(ask, {
    target: { value: 'Suggest a name for a second cat' },
  });
  await act(async () => arrive());

  await waitFor(
    () =>
      expect(screen.getByLabelText('Current route').textContent).toMatch(
        /^\/conversations\/fixture-/,
      ),
    { timeout: 3000 },
  );
  expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue(
    'Suggest a name for a second cat',
  );
});

describe('typing from the press on New chat on, over a slow line (U23)', () => {
  /** Row-Bot whose next new chat is made once `arrive` is called. */
  async function slowNewChat(entry: string, refusals = 0, width = 1440) {
    // A press in the list is followed by the window's own address.
    const before = window.location.href;
    window.history.replaceState(null, '', entry);
    onTestFinished(() => {
      window.history.replaceState(null, '', before);
      setHomeDraft('');
    });
    vi.stubGlobal('innerWidth', width);
    vi.stubGlobal('innerHeight', 900);
    const transport = new FixtureTransport({ conversationCount: 2 });
    let arrive!: () => void;
    const slow = new Promise<void>((resolve) => (arrive = resolve));
    const command = transport.command.bind(transport);
    vi.spyOn(transport, 'command').mockImplementation(async (...args) => {
      if (args[1].type === 'conversation.create') {
        await slow;
        if (refusals-- > 0) throw { code: 'request_limit', status: 429 };
      }
      return command(...args);
    });
    const controller = new ClientController(transport, () => 1);
    clients.push(controller);
    await controller.start();
    render(
      <BrowserRouter>
        <HistoryControls />
        <RuntimeContext.Provider
          value={{ controller, platform: createFakePlatform() }}
        >
          <OverlayProvider>
            <Workspace />
          </OverlayProvider>
        </RuntimeContext.Provider>
      </BrowserRouter>,
    );
    const user = userEvent.setup();
    // A narrow window has the list in a drawer, which closes with the press.
    if (width < 1000)
      await user.click(
        await screen.findByRole('button', { name: 'Toggle navigation' }),
      );
    const newChat = await screen.findByRole('button', { name: 'New chat' });
    return { controller, transport, arrive, newChat, user };
  }
  const made = () =>
    waitFor(
      () =>
        expect(screen.getByLabelText('Current route').textContent).toMatch(
          /^\/conversations\/fixture-/,
        ),
      { timeout: 3000 },
    );

  it.each([
    ['Home', '/'],
    ['a chat', '/conversations/conversation-a'],
    ['the Library', '/library'],
  ])('from %s, every letter is in the new chat', async (_name, entry) => {
    const { controller, arrive, newChat, user } = await slowNewChat(entry);
    await user.click(newChat);
    await user.keyboard('Plan a sm');
    await act(async () => arrive());
    await user.keyboard('all gar');
    await made();
    const box = screen.getByRole('textbox', { name: 'Message' });
    await waitFor(() => expect(box).toHaveFocus());
    await user.keyboard('den');
    expect(box).toHaveValue('Plan a small garden');
    expect(controller.getDraft('conversation-a').text).toBe('');
  });

  it('goes on with what is in Home’s box after the shortcut, in one piece', async () => {
    const { arrive, user } = await slowNewChat('/');
    await user.click(
      await screen.findByRole('textbox', { name: 'Ask Row-Bot' }),
    );
    await user.keyboard('Plan');
    await user.keyboard('{Control>}{Shift>}O{/Shift}{/Control} a small');
    await act(async () => arrive());
    await user.keyboard(' garden');
    await made();
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue(
        'Plan a small garden',
      ),
    );
  });

  it('leaves the open chat’s own draft where it is after the shortcut', async () => {
    const { controller, arrive, user } = await slowNewChat(
      '/conversations/conversation-a',
    );
    const box = await screen.findByRole('textbox', { name: 'Message' });
    await user.click(box);
    await user.keyboard('Waits here');
    await user.keyboard('{Control>}{Shift>}O{/Shift}{/Control}Plan a garden');
    await act(async () => arrive());
    await made();
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue(
        'Plan a garden',
      ),
    );
    expect(controller.getDraft('conversation-a').text).toBe('Waits here');
  });

  it('is in a chat pressed in the list, over a slow line', async () => {
    const { controller, user } = await slowNewChat(
      '/conversations/conversation-a',
    );
    const list = within(
      await screen.findByRole('navigation', { name: 'Workspace navigation' }),
    );
    await user.click(
      list.getByRole('button', { name: 'Sample conversation 2' }),
    );
    await user.keyboard('Plan a small garden');
    const box = await screen.findByRole('textbox', { name: 'Message' });
    await waitFor(() => expect(box).toHaveFocus());
    expect(box).toHaveValue('Plan a small garden');
    expect(controller.getDraft('conversation-a').text).toBe('');
  });

  it('keeps it on Home when no chat could be made', async () => {
    const { arrive, newChat, user } = await slowNewChat('/', 1);
    await user.click(newChat);
    await user.keyboard('Plan a garden');
    await act(async () => arrive());
    expect(
      await screen.findByText(/What you typed is kept on Home/),
    ).toBeVisible();
    expect(screen.getByRole('textbox', { name: 'Ask Row-Bot' })).toHaveValue(
      'Plan a garden',
    );
  });

  const startIncognito = async (user: ReturnType<typeof userEvent.setup>) => {
    await user.click(screen.getByRole('button', { name: 'New chat options' }));
    await user.click(
      await screen.findByRole('menuitem', { name: /^New incognito chat/ }),
    );
  };
  /** Everything this browser stores, as text. */
  const stored = () =>
    JSON.stringify([{ ...localStorage }, { ...sessionStorage }]);

  it('from the drawer of a narrow window, every letter is in the new chat', async () => {
    const { arrive, newChat, user } = await slowNewChat('/library', 0, 900);
    await user.click(newChat);
    // The drawer's own step in the history comes back now.
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    await user.keyboard('Plan a sm');
    await act(async () => arrive());
    await user.keyboard('all garden');
    await made();
    const box = screen.getByRole('textbox', { name: 'Message' });
    await waitFor(() => expect(box).toHaveFocus());
    expect(box).toHaveValue('Plan a small garden');
  });

  it('keeps what was typed for an incognito chat out of Home and storage when it can’t be made, and Try again puts it in it', async () => {
    const { controller, arrive, user } = await slowNewChat('/', 2);
    await screen.findByRole('textbox', { name: 'Ask Row-Bot' });
    await startIncognito(user);
    await user.keyboard('A secret plan');
    await act(async () => arrive());

    expect(
      await screen.findByText(/What you typed stays in this window only/),
    ).toBeVisible();
    const home = screen.getByRole('textbox', { name: 'Ask Row-Bot' });
    expect(home).toHaveValue('');
    expect(stored()).not.toContain('secret');

    // Refused once more: still there.
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await screen.findByText(/in this window only/);
    expect(home).toHaveValue('');
    expect(stored()).not.toContain('secret');

    await user.click(screen.getByRole('button', { name: 'Try again' }));
    await made();
    const box = screen.getByRole('textbox', { name: 'Message' });
    await waitFor(() => expect(box).toHaveValue('A secret plan'));
    expect(controller.getSnapshot().conversation?.incognito).toBe(true);
  });

  it('never puts what an incognito chat left behind into an ordinary one', async () => {
    const { controller, arrive, newChat, user } = await slowNewChat('/', 1);
    await startIncognito(user);
    await user.keyboard('A secret plan');
    await act(async () => arrive());
    await screen.findByText(/in this window only/);

    await user.click(newChat);
    await made();

    const box = screen.getByRole('textbox', { name: 'Message' });
    await waitFor(() => expect(box).toHaveFocus());
    expect(box).toHaveValue('');
    expect(stored()).not.toContain('secret');
    const ordinary = controller.getSnapshot().selectedConversationId!;
    expect(controller.getDraft(ordinary).text).toBe('');
  });

  it('leaves an incognito chat’s words in that chat alone when the person went elsewhere meanwhile', async () => {
    const { controller, transport, arrive, user } = await slowNewChat('/');
    const saves = vi.fn();
    Object.assign(transport, { saveDraft: saves });
    await startIncognito(user);
    await user.keyboard('A secret plan');
    await user.click(screen.getAllByRole('link', { name: 'Settings' })[0]);
    await act(async () => arrive());
    await screen.findByText('Your message is waiting in a new chat');

    const chat = controller
      .getSnapshot()
      .conversations.find((row) => row.id.startsWith('fixture-'))!;
    expect(controller.getDraft(chat.id).text).toBe('A secret plan');
    expect(homeDraft()).toBe('');
    expect(JSON.stringify({ ...localStorage })).not.toContain('secret');
    expect(saves).not.toHaveBeenCalled();
  });

  it('has the first letters in an incognito chat also with the focus in Home’s box', async () => {
    const { arrive, user } = await slowNewChat('/');
    const home = await screen.findByRole('textbox', { name: 'Ask Row-Bot' });
    await user.click(screen.getByRole('button', { name: 'New chat options' }));
    const item = await screen.findByRole('menuitem', {
      name: /^New incognito chat/,
    });
    act(() => home.focus());
    fireEvent.click(item);
    await user.keyboard('A secret plan');
    expect(home).toHaveValue('');
    await act(async () => arrive());
    await made();
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue(
        'A secret plan',
      ),
    );
  });

  it('says once that the chat is opening, and leaves nothing behind to come across', async () => {
    const opening = () => screen.queryByLabelText('The chat is opening');
    const { arrive, newChat, user } = await slowNewChat('/', 1);
    await user.click(newChat);
    expect(opening()).toHaveFocus();
    // The focus went back to a button, as after a closing menu, and letters follow.
    const button = screen.getByRole('button', { name: 'New chat options' });
    act(() => button.focus());
    await user.keyboard('Plan');
    expect(opening()).toBeNull();
    expect(document.activeElement).toHaveValue('Plan');

    await act(async () => arrive());
    await screen.findByText(/What you typed is kept on Home/);
    expect(button).toHaveFocus();

    await user.click(newChat);
    await user.tab();
    expect(opening()).toBeNull();
    expect(document.body.querySelector(':scope > textarea')).toBeNull();
  });

  it('leaves Escape to what it closed before', async () => {
    const { newChat, user } = await slowNewChat('/');
    const heard: [EventTarget | null, boolean][] = [];
    const page = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      heard.push([event.target, event.defaultPrevented]);
      event.preventDefault();
    };
    document.addEventListener('keydown', page);
    onTestFinished(() => document.removeEventListener('keydown', page));
    await user.click(newChat);
    await user.keyboard('Plan{Escape} a garden');

    expect(heard).toEqual([[newChat, false]]);
    expect(document.activeElement).toHaveValue('Plan a garden');
  });

  it('leaves it in the new chat, and says so, when the person went elsewhere meanwhile', async () => {
    const { controller, arrive, newChat, user } = await slowNewChat('/');
    await user.click(newChat);
    await user.keyboard('Plan a garden');
    await user.click(screen.getAllByRole('link', { name: 'Settings' })[0]);
    await act(async () => arrive());
    expect(
      await screen.findByText('Your message is waiting in a new chat'),
    ).toBeVisible();
    const chat = controller
      .getSnapshot()
      .conversations.find((row) => row.id.startsWith('fixture-'))!;
    expect(controller.getDraft(chat.id).text).toBe('Plan a garden');
  });
});

async function onPhone(entries: string[]) {
  vi.stubGlobal('innerWidth', 390);
  vi.stubGlobal('innerHeight', 844);
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  render(
    <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
      <HistoryControls />
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
}

const route = () => screen.getByLabelText('Current route').textContent;

function swipeFromLeftEdge() {
  for (const [type, x] of [
    ['touchstart', 6],
    ['touchmove', 70],
    ['touchmove', 140],
    ['touchend', 140],
  ] as const) {
    const event = new Event(type, { bubbles: true });
    Object.defineProperty(event, 'touches', {
      value: type === 'touchend' ? [] : [{ clientX: x, clientY: 300 }],
    });
    act(() => {
      document.body.dispatchEvent(event);
    });
  }
}

it('goes back from a phone chat to the tab it came from, by â€¹ or a swipe from the left edge, and has no drawer', async () => {
  await onPhone(['/library', '/conversations/conversation-a']);
  expect(
    screen.queryByRole('button', { name: 'Toggle navigation' }),
  ).toBeNull();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Back' })),
  );
  expect(route()).toBe('/library');
  // On a tab the swipe does nothing: there is nowhere further back.
  swipeFromLeftEdge();
  expect(route()).toBe('/library');
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Browser Forward' })),
  );
  expect(route()).toBe('/conversations/conversation-a');
  swipeFromLeftEdge();
  await waitFor(() => expect(route()).toBe('/library'));
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('goes back to Chats from a phone chat opened straight from a link', async () => {
  await onPhone(['/conversations/conversation-a']);
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Back' })),
  );
  expect(route()).toBe('/library');
});

// Back from what Search opened is covered in phone-shell.spec.ts: the
// palette's history step lives in the browser's history, not a MemoryRouter's.
it('searches chats and settings on a phone, with no commands', async () => {
  const user = userEvent.setup();
  await onPhone(['/library']);
  await user.click(await screen.findByRole('button', { name: 'Search' }));
  const search = await screen.findByRole('dialog', { name: 'Search' });
  expect(search).toBeVisible();
  expect(screen.queryByRole('group', { name: 'Commands' })).toBeNull();
  const field = screen.getByRole('searchbox', {
    name: 'Search chats, files and settings',
  });
  await user.type(field, 'models');
  expect(
    within(screen.getByRole('group', { name: 'Settings' })).getByRole(
      'option',
      {
        name: /^Models settings/,
      },
    ),
  ).toBeVisible();
  await user.clear(field);
  await user.type(field, 'place for your ideas');
  await user.click(
    within(screen.getByRole('group', { name: 'Chats' })).getByRole('option', {
      name: 'A place for your ideas',
    }),
  );
  await waitFor(() => expect(route()).toBe('/conversations/conversation-a'));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

it('closes phone Search with its back arrow', async () => {
  const user = userEvent.setup();
  await onPhone(['/']);
  const opener = await screen.findByRole('button', { name: 'Search' });
  await user.click(opener);
  await user.click(
    within(await screen.findByRole('dialog', { name: 'Search' })).getByRole(
      'button',
      { name: 'Close search' },
    ),
  );
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(route()).toBe('/');
  await waitFor(() => expect(opener).toHaveFocus());
});

function renderChat(controller: ClientController) {
  return render(
    <MemoryRouter initialEntries={['/conversations/conversation-a']}>
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
}

it('Home, with no chat open, says Home picks up by itself while Row-Bot isn’t answering (R12)', async () => {
  vi.stubGlobal('innerWidth', 1440);
  vi.stubGlobal('innerHeight', 900);
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  transport.scenario = 'disconnected';
  await act(async () => controller.reconnect());
  render(
    <MemoryRouter initialEntries={['/']}>
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Workspace />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  const notice = (await screen.findByText(/Home picks up by itself/)).closest(
    '[role="status"]',
  ) as HTMLElement;
  expect(notice).toHaveTextContent(
    'Reconnecting…Try nowRow-Bot isn’t answering yet. What you last saw is kept, and Home picks up by itself when it’s back.',
  );
  expect(screen.queryByText('Connection interrupted')).toBeNull();
});

it('a chat opened while Row-Bot isn’t answering shows the calm Reconnecting notice, and Try now picks it up (R12)', async () => {
  vi.stubGlobal('innerWidth', 1440);
  vi.stubGlobal('innerHeight', 900);
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  transport.scenario = 'disconnected';
  await controller.selectConversation('conversation-a');
  renderChat(controller);
  const notice = (await screen.findByText('Reconnecting…')).closest(
    '[role="status"]',
  ) as HTMLElement;
  expect(notice).toHaveTextContent(
    'Row-Bot isn’t answering yet. What you last saw is kept, and the chat picks up by itself when it’s back.',
  );
  expect(screen.queryByText('Connection interrupted')).toBeNull();
  transport.scenario = 'normal';
  await act(async () =>
    fireEvent.click(within(notice).getByRole('button', { name: 'Try now' })),
  );
  await waitFor(() => expect(screen.queryByText('Reconnecting…')).toBeNull());
  expect(controller.getSnapshot().status).toBe('ready');
});

it('a chat that keeps loading because Row-Bot stopped answering says so after ten seconds (R32a)', async () => {
  vi.stubGlobal('innerWidth', 1440);
  vi.stubGlobal('innerHeight', 900);
  const waiting: (() => void)[] = [];
  class FrozenTransport extends FixtureTransport {
    frozen = false;
    override async getConversation(id: string, signal?: AbortSignal) {
      if (this.frozen)
        await new Promise<void>((resolve) => waiting.push(resolve));
      return super.getConversation(id, signal);
    }
  }
  const transport = new FrozenTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  transport.frozen = true;
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    void controller.selectConversation('conversation-a');
    renderChat(controller);
    expect(
      (await screen.findAllByLabelText('Opening conversation')).length,
    ).toBeGreaterThan(0);
    await act(async () => vi.advanceTimersByTimeAsync(9000));
    expect(screen.queryByText('Reconnecting…')).toBeNull();
    await act(async () => vi.advanceTimersByTimeAsync(1500));
    expect(screen.getByText('Reconnecting…')).toBeVisible();
    transport.frozen = false;
    await act(async () => waiting.forEach((resolve) => resolve()));
    await waitFor(() => expect(screen.queryByText('Reconnecting…')).toBeNull());
  } finally {
    vi.useRealTimers();
  }
});

it('a chat that is opening shows one skeleton, in its transcript, so nothing above the chat moves', async () => {
  vi.stubGlobal('innerWidth', 1440);
  vi.stubGlobal('innerHeight', 900);
  const waiting: (() => void)[] = [];
  class FrozenTransport extends FixtureTransport {
    frozen = false;
    override async getConversation(id: string, signal?: AbortSignal) {
      if (this.frozen)
        await new Promise<void>((resolve) => waiting.push(resolve));
      return super.getConversation(id, signal);
    }
  }
  const transport = new FrozenTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  transport.frozen = true;
  void controller.selectConversation('conversation-a');
  renderChat(controller);
  // Drawn once the open takes longer than a moment.
  const skeleton = await screen.findByRole('status', {
    name: 'Opening conversation',
  });
  expect(
    screen.getAllByRole('status', { name: 'Opening conversation' }),
  ).toHaveLength(1);
  expect(
    screen.getByRole('log', { name: 'Conversation' }).contains(skeleton),
  ).toBe(true);
  transport.frozen = false;
  await act(async () => waiting.forEach((resolve) => resolve()));
  await waitFor(() =>
    expect(
      screen.queryByRole('status', { name: 'Opening conversation' }),
    ).toBeNull(),
  );
});

it('the Reconnecting notice clears by itself within seconds of Row-Bot answering again, with no press or reload (R12)', async () => {
  vi.stubGlobal('innerWidth', 1440);
  vi.stubGlobal('innerHeight', 900);
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    transport.scenario = 'disconnected';
    await controller.selectConversation('conversation-a');
    renderChat(controller);
    expect(await screen.findByText('Reconnecting…')).toBeVisible();
    // Down for half a minute: the notice stays, calm, and probing goes on.
    await act(async () => vi.advanceTimersByTimeAsync(30000));
    expect(screen.getByText('Reconnecting…')).toBeVisible();
    const connects = transport.counters.connects;
    transport.scenario = 'normal';
    await act(async () => vi.advanceTimersByTimeAsync(5000));
    expect(transport.counters.connects).toBeGreaterThan(connects);
    expect(screen.queryByText('Reconnecting…')).toBeNull();
    expect(screen.queryByText('Connection interrupted')).toBeNull();
    expect(controller.getSnapshot().status).toBe('ready');
    expect(controller.getSnapshot().selectedConversationId).toBe(
      'conversation-a',
    );
  } finally {
    vi.useRealTimers();
  }
});
