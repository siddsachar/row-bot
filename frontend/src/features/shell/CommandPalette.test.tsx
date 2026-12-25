import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { ClientController } from '../../api/controller';
import { FixtureTransport } from '../../api/fixtures';
import { createFakePlatform } from '../../platform/fake';
import { RuntimeContext } from '../../runtime';
import CommandPalette, {
  plainSnippet,
  type PaletteCommand,
} from './CommandPalette';

const clients: ClientController[] = [];
afterEach(() => {
  clients.splice(0).forEach((controller) => controller.dispose());
  vi.useRealTimers();
});

async function setup(commands: PaletteCommand[] = []) {
  const transport = new FixtureTransport({ conversationCount: 8 });
  transport.conversations[2].title = 'Landing page review';
  transport.conversations[2].category = 'designer';
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  const handlers = {
    onOpenConversation: vi.fn(),
    onOpenSearchHit: vi.fn(),
    onOpenSetting: vi.fn(),
    onStartAgent: vi.fn(),
    onOpenWorkflow: vi.fn(),
  };
  const loadWorkflows = vi.fn(async () => [
    { id: 'task-brief', label: 'Morning brief', description: 'Daily summary' },
  ]);
  const loadAgents = vi.fn(async () => [
    { id: 'researcher', label: 'Researcher', description: 'Finds sources' },
  ]);
  render(
    <MemoryRouter>
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <CommandPalette
          commands={commands}
          loadAgents={loadAgents}
          loadWorkflows={loadWorkflows}
          {...handlers}
        />
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  await act(async () => undefined);
  return { controller, transport, loadAgents, ...handlers };
}

const field = () =>
  screen.getByRole('searchbox', { name: 'Find a workspace command' });
const options = () =>
  within(screen.getByRole('listbox', { name: 'Results' })).queryAllByRole(
    'option',
  );

it('starts with recent conversations and commands, then ranks one search across kinds', async () => {
  const run = vi.fn();
  const { onOpenSetting, onOpenConversation, loadAgents } = await setup([
    { id: 'new', label: 'New chat', shortcut: 'Mod+Shift+O', run },
    { id: 'settings', label: 'Settings', keywords: 'configuration', run },
  ]);
  expect(loadAgents).toHaveBeenCalledTimes(1);
  expect(
    screen
      .getByRole('group', { name: 'Recent' })
      .querySelectorAll('[role=option]'),
  ).toHaveLength(5);
  expect(screen.getByRole('option', { name: 'New chat' })).toBeVisible();

  fireEvent.change(field(), { target: { value: 'Open Knowledge settings' } });
  // A former page name still reaches its new page (Knowledge → Memory & documents) first.
  expect(options()[0]).toHaveAccessibleName(/^Memory & documents settings/);
  expect(field()).toHaveAttribute('aria-activedescendant', options()[0].id);
  fireEvent.keyDown(field(), { key: 'Enter' });
  expect(onOpenSetting).toHaveBeenCalledWith('/settings/knowledge');

  fireEvent.change(field(), { target: { value: 'Open Utilities settings' } });
  expect(options()[0]).toHaveAccessibleName(/^Tools settings/);

  // Individual settings rows open their page at that row.
  fireEvent.change(field(), { target: { value: 'dream cycle' } });
  const row = screen.getByRole('option', { name: /^Dream Cycle/ });
  fireEvent.click(row);
  expect(onOpenSetting).toHaveBeenLastCalledWith(
    '/settings/knowledge#dream-cycle',
  );

  fireEvent.change(field(), { target: { value: 'landing' } });
  const landing = screen.getByRole('option', { name: 'Landing page review' });
  expect(options()[0]).toBe(landing);
  fireEvent.click(landing);
  expect(onOpenConversation).toHaveBeenCalledWith(
    expect.objectContaining({ title: 'Landing page review' }),
  );
});

it('moves the active result with the arrow keys and runs it with Enter', async () => {
  const first = vi.fn();
  const second = vi.fn();
  await setup([
    { id: 'rename-file', label: 'Rename file here', run: first },
    { id: 'rename-chat', label: 'Rename chat', run: second },
  ]);
  fireEvent.change(field(), { target: { value: 'rename' } });
  // Only literal matches show once one exists; shorter labels rank first.
  expect(options().map((option) => option.textContent)).toEqual([
    'Rename chat',
    'Rename file here',
  ]);
  fireEvent.keyDown(field(), { key: 'ArrowDown' });
  expect(options()[1]).toHaveAttribute('aria-selected', 'true');
  expect(field()).toHaveAttribute('aria-activedescendant', options()[1].id);
  fireEvent.keyDown(field(), { key: 'ArrowDown' });
  expect(options()[0]).toHaveAttribute('aria-selected', 'true');
  fireEvent.keyDown(field(), { key: 'ArrowUp' });
  fireEvent.keyDown(field(), { key: 'Enter' });
  expect(first).toHaveBeenCalledTimes(1);
  expect(second).not.toHaveBeenCalled();
});

it('offers agents by name and searches history after a pause', async () => {
  const { controller, onStartAgent } = await setup();
  vi.useFakeTimers();
  const search = vi.spyOn(controller, 'searchLibrary');
  fireEvent.change(field(), { target: { value: 'research' } });
  const agent = screen.getByRole('option', { name: /^Chat with Researcher/ });
  fireEvent.click(agent);
  expect(onStartAgent).toHaveBeenCalledWith(
    expect.objectContaining({ id: 'researcher' }),
  );
  expect(search).not.toHaveBeenCalledWith('research');
  await act(async () => vi.advanceTimersByTimeAsync(250));
  expect(search).toHaveBeenCalledWith('research');
  fireEvent.change(field(), { target: { value: 'zzzz-no-match' } });
  expect(screen.getByText(/No results for/)).toBeVisible();
});

it.each([
  ['an older chat', false],
  ['a loaded chat', true],
])(
  'lists %s whose title and messages match once with the chats, and other chats’ hits under Messages',
  async (_kind, isLoaded) => {
    const { controller, transport } = await setup();
    const id = isLoaded ? transport.conversations[2].id : 'conversation-older';
    const title = isLoaded ? 'Landing page review' : 'Landing page notes';
    const hit = (
      conversation_id: string,
      chatTitle: string,
      message_id: string | null,
      excerpt: string,
    ) => ({
      conversation_id,
      title: chatTitle,
      message_id,
      excerpt,
      checkpoint_revision: 'r1',
    });
    Object.assign(transport, {
      search: vi.fn(async () => ({
        items: [
          hit(id, title, null, title),
          hit(
            id,
            title,
            'message-own',
            'The landing page hero needs a shorter line.',
          ),
          hit(
            'conversation-other',
            'Weekly plan',
            'message-other',
            'Ship the landing page on Friday.',
          ),
          hit(
            'conversation-far',
            'Long thread',
            'message-far',
            'We talked about lunch, the weather and the garden, and then at last the landing page copy.',
          ),
        ],
        has_more: false,
        scanned_messages: 3,
        revision: 'r1',
      })),
    });
    vi.useFakeTimers();
    fireEvent.change(field(), { target: { value: 'landing page' } });
    await act(async () => vi.advanceTimersByTimeAsync(250));
    expect(controller.getSnapshot().search?.items).toHaveLength(4);
    const chats = screen.getByRole('group', { name: 'Conversations' });
    expect(
      within(chats).getAllByRole('option', { name: new RegExp(title) }),
    ).toHaveLength(1);
    const messages = screen.getByRole('group', { name: 'Messages' });
    expect(
      within(messages).getByRole('option', { name: /Weekly plan/ }),
    ).toBeTruthy();
    // Its own message hit opens at that message, so it stays; its title isn't listed again.
    expect(
      within(messages).getAllByRole('option', { name: new RegExp(title) }),
    ).toHaveLength(1);
    expect(
      within(messages).getByText(/hero needs a shorter line/),
    ).toBeTruthy();
    // Where each message matched is marked, as in the Library.
    expect(
      Array.from(messages.querySelectorAll('mark')).map(
        (mark) => mark.textContent,
      ),
    ).toEqual(['landing page', 'landing page', 'landing page']);
    // A match far into a long line: the line starts a few words before it.
    const far = within(messages).getByRole('option', { name: /Long thread/ });
    expect(far.querySelector('.command-palette-detail')?.textContent).toBe(
      '…and then at last the landing page copy.',
    );
  },
);

it('lists an older chat found by its title with the chats, beyond the loaded page', async () => {
  const { controller, transport, onOpenSearchHit } = await setup();
  const older = {
    conversation_id: 'conversation-older',
    title: 'Quarterly tax notes',
    message_id: null,
    excerpt: 'Quarterly tax notes',
    checkpoint_revision: 'r1',
  };
  // The server matches every chat's title, not only the loaded page's.
  Object.assign(transport, {
    search: vi.fn(async () => ({
      items: [older],
      has_more: false,
      scanned_messages: 0,
      revision: 'r1',
    })),
  });
  vi.useFakeTimers();
  fireEvent.change(field(), { target: { value: 'quarterly tax' } });
  await act(async () => vi.advanceTimersByTimeAsync(250));
  expect(controller.getSnapshot().search?.items).toHaveLength(1);
  const chats = screen.getByRole('group', { name: 'Conversations' });
  const option = within(chats).getByRole('option', {
    name: /Quarterly tax notes/,
  });
  fireEvent.click(option);
  expect(onOpenSearchHit).toHaveBeenCalledWith(older);
});

it('reads on past the newest chats until it finds the message, and says so when it stops', async () => {
  const { controller, transport, onOpenSearchHit } = await setup();
  const older = {
    conversation_id: 'conversation-older',
    title: 'Garden party',
    message_id: 'message-1',
    excerpt: 'guest, nights and the menu',
    checkpoint_revision: 'r1',
  };
  const page = (items: (typeof older)[], next_cursor?: string) => ({
    items,
    has_more: Boolean(next_cursor),
    next_cursor,
    scanned_messages: 500,
    revision: 'r1',
  });
  const search = vi
    .fn()
    .mockResolvedValueOnce(page([], 'older'))
    .mockResolvedValueOnce(page([older]))
    .mockResolvedValueOnce(page([], 'older'))
    .mockRejectedValueOnce({ code: 'cursor_expired' });
  Object.assign(transport, { search });
  vi.useFakeTimers();
  fireEvent.change(field(), { target: { value: 'guest, nights' } });
  await act(async () => vi.advanceTimersByTimeAsync(250));
  expect(search.mock.calls.map((call) => call[2])).toEqual([
    undefined,
    'older',
  ]);
  fireEvent.click(screen.getByRole('option', { name: /Garden party/ }));
  expect(onOpenSearchHit).toHaveBeenCalledWith(older);

  fireEvent.change(field(), { target: { value: 'zzzz-no-match' } });
  await act(async () => vi.advanceTimersByTimeAsync(250));
  expect(controller.getSnapshot().searching).toBe(false);
  expect(screen.getByText(/Nothing in your newest chats/)).toBeVisible();
  expect(screen.queryByText(/No results for/)).toBeNull();
});

it('shows message snippets as one line of plain text', () => {
  expect(
    plainSnippet(
      '## Plan\n\n**local** prospect → `tour` and [pricing](https://example.com/a_(b))\n- next',
    ),
  ).toBe('Plan local prospect → tour and pricing next');
});

it('finds saved workflows and opens their runs rather than starting them', async () => {
  const { onOpenWorkflow } = await setup();
  fireEvent.change(field(), { target: { value: 'morning brief' } });
  const option = screen.getByRole('option', { name: /^Run Morning brief…/ });
  fireEvent.click(option);
  expect(onOpenWorkflow).toHaveBeenCalledWith(
    expect.objectContaining({ id: 'task-brief' }),
  );
});

it('marks a workflow found by its description, as a message hit is marked', async () => {
  await setup();
  fireEvent.change(field(), { target: { value: 'summary' } });
  const option = screen.getByRole('option', { name: /^Run Morning brief…/ });
  expect(
    Array.from(option.querySelectorAll('mark')).map((mark) => mark.textContent),
  ).toEqual(['summary']);
  // Found by its name, its description shows unmarked.
  fireEvent.change(field(), { target: { value: 'morning' } });
  expect(
    screen
      .getByRole('option', { name: /^Run Morning brief…/ })
      .querySelectorAll('mark'),
  ).toHaveLength(0);
});

it('finds the pages and media Row-Bot made in phone Search, and opens them', async () => {
  const transport = new FixtureTransport({ conversationCount: 2 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  const onOpenFile = vi.fn();
  const page = {
    id: 'page:p1',
    label: 'Launch checklist',
    kind: 'page' as const,
    conversationId: 'conversation-a',
    conversationTitle: 'A place for your ideas',
    pageId: 'p1',
  };
  render(
    <MemoryRouter>
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <CommandPalette
          phone
          commands={[]}
          loadFiles={async () => [
            page,
            {
              id: 'media:m1',
              label: 'launch-teaser.mp4',
              kind: 'video',
              conversationId: 'conversation-2',
              conversationTitle: '',
            },
          ]}
          onOpenConversation={vi.fn()}
          onOpenSearchHit={vi.fn()}
          onOpenSetting={vi.fn()}
          onOpenFile={onOpenFile}
        />
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  await act(async () => undefined);
  fireEvent.change(
    screen.getByRole('searchbox', { name: 'Search chats, files and settings' }),
    { target: { value: 'launch' } },
  );
  const files = screen.getByRole('group', { name: 'Files' });
  expect(within(files).getAllByRole('option')).toHaveLength(2);
  fireEvent.click(
    within(files).getByRole('option', { name: /^Launch checklist/ }),
  );
  expect(onOpenFile).toHaveBeenCalledWith(page);

  // A chat found by its title shows once, not again among the messages.
  const hit = {
    conversation_id: 'conversation-a',
    title: 'A place for your ideas',
    row_id: null,
    checkpoint_revision: '',
  };
  fireEvent.change(
    screen.getByRole('searchbox', { name: 'Search chats, files and settings' }),
    { target: { value: 'ideas' } },
  );
  act(() =>
    (controller as unknown as { update(patch: object): void }).update({
      search: {
        items: [
          { ...hit, message_id: null, excerpt: hit.title },
          { ...hit, message_id: 'm1', excerpt: 'Some ideas for the garden' },
        ],
      },
    }),
  );
  expect(
    within(screen.getByRole('group', { name: 'Chats' })).getAllByRole('option'),
  ).toHaveLength(1);
  expect(
    within(screen.getByRole('group', { name: 'Messages' })).getAllByRole(
      'option',
    ),
  ).toHaveLength(1);
});
