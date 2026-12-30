import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createRoot } from 'react-dom/client';
import type { ReactElement } from 'react';
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { ClientController } from '../../api/controller';
import { FixtureTransport } from '../../api/fixtures';
import { createFakePlatform } from '../../platform/fake';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import ConversationLibrary, {
  deleteOneConversation,
} from './ConversationLibrary';

const clients: ClientController[] = [];
afterEach(() => {
  clients.splice(0).forEach((controller) => controller.dispose());
  vi.restoreAllMocks();
  sessionStorage.clear();
});

function renderLibrary(
  controller: ClientController,
  initialSelectedId?: string,
  draw: (element: ReactElement) => unknown = render,
) {
  const platform = createFakePlatform({
    save: { status: 'ok', value: { kind: 'file' } },
  });
  const save = vi.spyOn(platform, 'save');
  draw(
    <MemoryRouter>
      <RuntimeContext.Provider value={{ controller, platform }}>
        <OverlayProvider>
          <ConversationLibrary initialSelectedId={initialSelectedId} />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  return { save };
}

async function setup(count = 55, initialSelectedId?: string) {
  const transport = new FixtureTransport({ conversationCount: count });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  const { save } = renderLibrary(controller, initialSelectedId);
  await screen.findAllByRole('checkbox', { name: /^Select / });
  return { controller, transport, save };
}

const bar = () =>
  screen.queryByRole('toolbar', { name: 'Selected conversations' });
const tick = (title: string) =>
  fireEvent.click(screen.getByRole('checkbox', { name: `Select ${title}` }));

/** Selecting starts by ticking any row; the bar then selects the filter. */
function selectAllInFilter() {
  fireEvent.click(screen.getAllByRole('checkbox', { name: /^Select / })[0]);
  const all = within(bar()!).getByRole('checkbox', {
    name: /^Select all \d+ in/,
  });
  if (!(all as HTMLInputElement).checked) fireEvent.click(all);
}
const deleteSelected = () =>
  fireEvent.click(within(bar()!).getByRole('button', { name: 'Delete…' }));

it('shows the selection bar above the list on the first tick; Esc and Clear selection clear it (B270)', async () => {
  await setup(5);
  expect(bar()).toBeNull();
  expect(screen.getByText('5 conversations · newest first')).toBeVisible();
  tick('Sample conversation 3');
  const toolbar = bar()!;
  expect(within(toolbar).getByText('1 selected')).toBeVisible();
  // The bar leads the list instead of following it.
  const firstRow = screen.getByRole('checkbox', {
    name: 'Select A place for your ideas',
  });
  expect(
    toolbar.compareDocumentPosition(firstRow) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  for (const name of ['Pin', 'Export', 'Delete…', 'Clear selection'])
    expect(within(toolbar).getByRole('button', { name })).toBeVisible();

  fireEvent.keyDown(
    screen.getByRole('checkbox', { name: 'Select Sample conversation 3' }),
    { key: 'Escape' },
  );
  expect(bar()).toBeNull();
  tick('Sample conversation 4');
  fireEvent.click(
    within(bar()!).getByRole('button', { name: 'Clear selection' }),
  );
  expect(bar()).toBeNull();
});

it('leaves a helper’s own thread to the chat that started it, as the sidebar does (U12)', async () => {
  const transport = new FixtureTransport({ conversationCount: 1 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  const at = '2026-10-23T09:00:00Z';
  const row = (id: string, title: string, parent: string | null = null) => ({
    id,
    revision: '1',
    title,
    pinned: false,
    updated_at: at,
    parent_conversation_id: parent,
  });
  vi.spyOn(controller, 'readConversationLibrary').mockResolvedValue([
    row('planets', 'Planet research'),
    row('mars', 'Mars facts', 'planets'),
    row('venus', 'Venus facts', 'planets'),
    // Its chat was deleted: it stays findable.
    row('pluto', 'Pluto facts', 'gone'),
  ]);
  renderLibrary(controller);
  expect(
    await screen.findByRole('checkbox', { name: 'Select Planet research' }),
  ).toBeVisible();
  expect(
    screen.getByRole('checkbox', { name: 'Select Pluto facts' }),
  ).toBeVisible();
  expect(screen.queryByText('Mars facts')).toBeNull();
  expect(screen.queryByText('Venus facts')).toBeNull();
  expect(screen.getByText('2 conversations · newest first')).toBeVisible();
});

it('shows loading rows in the list shape while the library is read, then its rows in their place', async () => {
  const transport = new FixtureTransport({ conversationCount: 3 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  // Nothing is known yet: the app opened on this page, and the sidebar's own read failed.
  vi.spyOn(transport, 'listConversations').mockRejectedValueOnce({
    code: 'unavailable',
  });
  await controller.start();
  let release!: () => void;
  const read = controller.readConversationLibrary.bind(controller);
  vi.spyOn(controller, 'readConversationLibrary').mockImplementation(
    async (signal) => {
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      return read(signal);
    },
  );
  renderLibrary(controller);
  const loading = screen.getByRole('status', {
    name: 'Loading all conversations',
  });
  expect(loading).toHaveAttribute('aria-busy', 'true');
  expect(screen.getByText('Loading conversations…')).toBeVisible();
  // No retry offered while it is still reading.
  expect(screen.queryByRole('button', { name: 'Retry library' })).toBeNull();
  await waitFor(() =>
    expect(loading.querySelectorAll('.skeleton-row')).toHaveLength(14),
  );
  await act(async () => release());
  expect(
    await screen.findByText('3 conversations · newest first'),
  ).toBeVisible();
  expect(
    screen.queryByRole('status', { name: 'Loading all conversations' }),
  ).toBeNull();
});

it('opened straight on Chats, draws the first page as it comes: an unread sidebar is no whole list', async () => {
  const transport = new FixtureTransport({ conversationCount: 426 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  const list = transport.listConversations.bind(transport);
  const waiting: (() => void)[] = [];
  let sidebar!: () => void;
  vi.spyOn(transport, 'listConversations').mockImplementation(
    async (cursor, signal, group, limit, project) => {
      await new Promise<void>((resolve) => {
        if (limit === 200) waiting.push(resolve);
        else sidebar = resolve;
      });
      return list(cursor, signal, group, limit, project);
    },
  );
  const started = controller.start();
  await waitFor(() => expect(sidebar).toBeDefined());
  expect(controller.getSnapshot().status).toBe('ready');
  expect(controller.listedLibrary()).toEqual({ rows: [], whole: false });
  renderLibrary(controller);
  expect(
    screen.getByRole('status', { name: 'Loading all conversations' }),
  ).toBeVisible();

  await waitFor(() => expect(waiting).toHaveLength(1));
  await act(async () => waiting.shift()!());
  // The first page shows while the others are still read, with no count yet.
  await waitFor(() =>
    expect(
      screen.getAllByRole('checkbox', { name: /^Select / }).length,
    ).toBeGreaterThan(90),
  );
  expect(screen.queryByText(/newest first/)).toBeNull();
  for (let page = 1; page < 3; page++) {
    await waitFor(() => expect(waiting).toHaveLength(1));
    await act(async () => waiting.shift()!());
  }
  expect(
    await screen.findByText('426 conversations · newest first'),
  ).toBeVisible();
  await act(async () => sidebar());
  await act(() => started);
});

it('shows the chats it already knows at once, without a count, and the whole library as it comes', async () => {
  const transport = new FixtureTransport({ conversationCount: 426 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  const list = transport.listConversations.bind(transport);
  const waiting: (() => void)[] = [];
  vi.spyOn(transport, 'listConversations').mockImplementation(
    async (cursor, signal, group, limit, project) => {
      if (limit === 200)
        await new Promise<void>((resolve) => waiting.push(resolve));
      return list(cursor, signal, group, limit, project);
    },
  );
  renderLibrary(controller);

  const row = controller.getSnapshot().conversations[0];
  expect(
    screen.getByRole('checkbox', { name: `Select ${row.title}` }),
  ).toBeVisible();
  expect(screen.queryByText(/newest first/)).toBeNull();
  expect(screen.queryByText(/Refresh the library/)).toBeNull();

  for (let page = 0; page < 3; page++) {
    await waitFor(() => expect(waiting).toHaveLength(1));
    await act(async () => waiting.shift()!());
  }
  expect(
    await screen.findByText('426 conversations · newest first'),
  ).toBeVisible();
});

it('comes back to the list it had at once; a chat deleted meanwhile goes when the answer is in', async () => {
  const transport = new FixtureTransport({ conversationCount: 300 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  renderLibrary(controller);
  await screen.findByText('300 conversations · newest first');
  const gone = (await controller.readConversationLibrary()).at(-1)!;
  cleanup();

  const read = controller.readConversationLibrary.bind(controller);
  let answer!: () => void;
  vi.spyOn(controller, 'readConversationLibrary').mockImplementation(
    async (signal) => {
      await new Promise<void>((resolve) => {
        answer = resolve;
      });
      return (await read(signal)).filter((row) => row.id !== gone.id);
    },
  );
  renderLibrary(controller);
  expect(screen.getByText('300 conversations · newest first')).toBeVisible();
  await act(async () => answer());
  expect(
    await screen.findByText('299 conversations · newest first'),
  ).toBeVisible();
});

it('keeps no mark of work, no deleted chat, and nothing at all once the sign-in ends', async () => {
  const transport = new FixtureTransport({ conversationCount: 120 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  const list = transport.listConversations.bind(transport);
  vi.spyOn(transport, 'listConversations').mockImplementation(
    async (...asked) => {
      const page = await list(...asked);
      return {
        ...page,
        items: page.items.map((row) => ({
          ...row,
          activity_state: 'attention' as const,
        })),
      };
    },
  );
  const last = (await controller.readConversationLibrary()).at(-1)!;
  const kept = () =>
    controller.listedLibrary().rows.find((row) => row.id === last.id);
  expect(controller.listedLibrary().whole).toBe(true);
  expect(kept()).toMatchObject({ activity_state: null });

  controller.forgetConversation(last.id);
  expect(kept()).toBeUndefined();
  expect(controller.listedLibrary().rows).toHaveLength(119);

  vi.spyOn(transport, 'listConversations').mockRejectedValue({
    code: 'authentication_required',
  });
  await controller.loadMoreConversations(true).catch(() => undefined);
  expect(controller.listedLibrary().rows).toEqual([]);
});

it('draws the rows a screen shows first, then the rest of the page', async () => {
  const transport = new FixtureTransport({ conversationCount: 120 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  await controller.readConversationLibrary();
  const drawn: number[] = [];
  const watcher = new MutationObserver(() =>
    drawn.push(document.querySelectorAll('.library-row-link').length),
  );
  watcher.observe(document.body, { childList: true, subtree: true });
  // As in a browser: React draws in its own time, not all at once for a test.
  const env = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };
  const acting = env.IS_REACT_ACT_ENVIRONMENT;
  env.IS_REACT_ACT_ENVIRONMENT = false;
  const page = document.body.appendChild(document.createElement('div'));
  const root = createRoot(page);
  try {
    renderLibrary(controller, undefined, (element) => root.render(element));
    await vi.waitFor(() => expect(drawn.at(-1)).toBe(100));
    expect(drawn.find(Boolean)).toBe(40);
    await vi.waitFor(() =>
      expect(page).toHaveTextContent('120 conversations · newest first'),
    );
  } finally {
    watcher.disconnect();
    root.unmount();
    page.remove();
    env.IS_REACT_ACT_ENVIRONMENT = acting;
  }
});

it('reads a large library in the server’s largest pages, not fifty at a time', async () => {
  const transport = new FixtureTransport({ conversationCount: 426 });
  const list = vi.spyOn(transport, 'listConversations');
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  list.mockClear();
  renderLibrary(controller);
  expect(
    await screen.findByText('426 conversations · newest first'),
  ).toBeVisible();
  expect(list.mock.calls.map(([, , group, limit]) => [group, limit])).toEqual([
    ['all', 200],
    ['all', 200],
    ['all', 200],
  ]);
});

it('selects a range with Shift and ticks the focused row with Space (B270)', async () => {
  await setup(8);
  tick('Sample conversation 2');
  fireEvent.click(
    screen.getByRole('checkbox', { name: 'Select Sample conversation 5' }),
    { shiftKey: true },
  );
  expect(within(bar()!).getByText('4 selected')).toBeVisible();
  for (const index of [2, 3, 4, 5])
    expect(
      screen.getByRole('checkbox', {
        name: `Select Sample conversation ${index}`,
      }),
    ).toBeChecked();
  fireEvent.keyDown(
    screen.getByRole('link', { name: /^Sample conversation 7/ }),
    { key: ' ' },
  );
  expect(within(bar()!).getByText('5 selected')).toBeVisible();
  expect(
    screen.getByRole('checkbox', { name: 'Select Sample conversation 7' }),
  ).toBeChecked();
});

type Reviewed =
  'conversation.rename' | 'conversation.pin' | 'conversation.export';

function reviewedActions(controller: ClientController) {
  const load = vi
    .spyOn(controller, 'conversationActions')
    .mockImplementation(async (id) => ({
      schema_version: 1,
      conversation_id: id,
      revision: '4',
      checkpoint_revision: 'checkpoint-7',
      title: id,
      pinned: false,
      capabilities: {
        rename: { available: true, code: null },
        pin: { available: true, code: null },
        archive: { available: false, code: 'conversation_archive_unavailable' },
        export: { available: true, code: null },
      },
    }));
  const review = vi
    .spyOn(controller, 'reviewConversationAction')
    .mockImplementation(async (id, action, revision, fields) => ({
      schema_version: 1,
      conversation_id: id,
      action: action as Reviewed,
      revision,
      checkpoint_revision: 'checkpoint-7',
      fields: action === 'conversation.export' ? { title: id } : fields,
      action_digest: 'a'.repeat(64),
      summary: `Review ${action}`,
      disclosures: [],
      review_id: `review-${id}`,
    }));
  const execute = vi
    .spyOn(controller, 'executeConversationAction')
    .mockImplementation(async (id, command) => ({
      command_id: command.command_id,
      status: 'completed',
      action: command.type as Reviewed,
      code: undefined,
      conversation:
        command.type === 'conversation.pin'
          ? {
              conversation_id: id,
              revision: '5',
              title: id,
              pinned: Boolean(command.payload.pinned),
            }
          : undefined,
      export:
        command.type === 'conversation.export'
          ? {
              attachment_ref: `${id}:export`,
              file_name:
                command.payload.export_format === 'pdf'
                  ? ('conversation-export.pdf' as const)
                  : ('conversation-export.md' as const),
              size_bytes: 12,
              checkpoint_revision: 'checkpoint-7',
            }
          : undefined,
    }));
  return { load, review, execute };
}

it('pins the selected conversations one by one through the reviewed command (B270)', async () => {
  const { controller } = await setup(4);
  const { load, review, execute } = reviewedActions(controller);
  tick('Sample conversation 2');
  tick('Sample conversation 3');
  fireEvent.click(within(bar()!).getByRole('button', { name: 'Pin' }));
  expect(await screen.findByText('Pinned 2 conversations.')).toBeVisible();
  expect(load.mock.calls.map(([id]) => id)).toEqual([
    'conversation-2',
    'conversation-3',
  ]);
  expect(review).toHaveBeenCalledWith(
    'conversation-2',
    'conversation.pin',
    '4',
    { pinned: true },
    expect.any(AbortSignal),
  );
  expect(execute).toHaveBeenCalledTimes(2);
  expect(execute.mock.calls[1][1]).toMatchObject({
    type: 'conversation.pin',
    expected_revision: '4',
    payload: {
      pinned: true,
      checkpoint_revision: 'checkpoint-7',
      action_digest: 'a'.repeat(64),
    },
  });
});

it('exports each selected conversation and saves every file (B270)', async () => {
  const user = userEvent.setup();
  const { controller, save } = await setup(4);
  const { review } = reviewedActions(controller);
  tick('Sample conversation 2');
  tick('Sample conversation 4');
  await user.click(within(bar()!).getByRole('button', { name: 'Export' }));
  await user.click(await screen.findByRole('menuitem', { name: 'PDF' }));
  expect(await screen.findByText('Exported 2 conversations.')).toBeVisible();
  expect(review.mock.calls.map((call) => [call[0], call[3]])).toEqual([
    ['conversation-2', { format: 'pdf' }],
    ['conversation-4', { format: 'pdf' }],
  ]);
  expect(save.mock.calls).toEqual([
    ['conversation-2:export', 'conversation-export.pdf'],
    ['conversation-4:export', 'conversation-export.pdf'],
  ]);
});

it('searches titles and messages from the one field and groups hits by conversation (B270)', async () => {
  const user = userEvent.setup();
  const { transport } = await setup(3);
  const search = vi.fn().mockResolvedValue({
    items: [
      {
        conversation_id: 'conversation-2',
        title: 'Sample conversation 2',
        message_id: 'message-1',
        row_id: 'user:message-1',
        excerpt: 'First needle',
        checkpoint_revision: '1',
      },
      {
        conversation_id: 'conversation-2',
        title: 'Sample conversation 2',
        message_id: 'message-2',
        row_id: 'user:message-2',
        excerpt: 'Second NEEDLE, and a Needle again',
        checkpoint_revision: '1',
      },
    ],
    has_more: false,
    next_cursor: null,
    revision: 'library-1',
    scanned_messages: 2,
  });
  Object.assign(transport, { search });
  const field = screen.getByRole('searchbox', {
    name: 'Search titles and messages',
  });
  // Typing searches after a short pause, without Enter.
  await user.type(field, 'needle');
  const results = await screen.findByRole('list', {
    name: 'Conversation search results',
  });
  expect(search).toHaveBeenCalledWith(
    'needle',
    undefined,
    undefined,
    '',
    expect.any(AbortSignal),
  );
  expect(within(results).getAllByText('Sample conversation 2')).toHaveLength(1);
  expect(
    within(results).getByRole('button', {
      name: 'Sample conversation 2 Second NEEDLE, and a Needle again',
    }),
  ).toBeVisible();
  // Every place a hit matched is marked, in the text's own case.
  expect(
    Array.from(results.querySelectorAll('mark')).map(
      (mark) => mark.textContent,
    ),
  ).toEqual(['needle', 'NEEDLE', 'Needle']);
  expect(screen.queryByRole('checkbox', { name: /^Select / })).toBeNull();
  await user.clear(field);
  expect(
    await screen.findByRole('checkbox', {
      name: 'Select Sample conversation 2',
    }),
  ).toBeVisible();
});

it('keeps to one project: lists its chats, names the project of the others, and searches only in it (5.6 P6)', async () => {
  const user = userEvent.setup();
  const transport = new FixtureTransport({ conversationCount: 3 });
  const project = (id: string, name: string) => ({
    id,
    name,
    icon: 'pen',
    colour: 'green' as const,
    description: '',
    instructions: '',
    defaults: {},
    revision: '1',
    created_at: '2026-12-01T09:00:00',
    updated_at: '2026-12-01T09:00:00',
    archived: false,
    chat_count: 0,
    last_used_at: '2026-12-01T09:00:00',
  });
  transport.projectsData.push(
    project('p-garden', 'Garden'),
    project('p-writing', 'Writing'),
  );
  const [first, second, third] = transport.conversations;
  first.project_id = 'p-garden';
  second.project_id = 'p-writing';
  const search = vi.fn().mockResolvedValue({
    items: [],
    has_more: false,
    next_cursor: null,
    revision: 'library-1',
    scanned_messages: 0,
  });
  Object.assign(transport, { search });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  render(
    <MemoryRouter initialEntries={['/library?project=p-garden']}>
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <ConversationLibrary />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  const rows = () =>
    screen
      .getAllByRole('checkbox', { name: /^Select (?!all)/ })
      .map((box) => box.getAttribute('aria-label'));
  await screen.findByRole('checkbox', { name: `Select ${first.title}` });
  expect(rows()).toEqual([`Select ${first.title}`]);
  // The filter is a menu button that names the chosen project.
  const choose = async (name: string) => {
    await user.click(screen.getByRole('button', { name: /^Project: / }));
    await user.click(await screen.findByRole('menuitem', { name }));
  };
  expect(screen.getByRole('button', { name: 'Project: Garden' })).toBeVisible();
  // In Garden's own list its chats need no label saying so.
  expect(
    screen.getByRole('link', { name: new RegExp(`^${first.title}`) }),
  ).not.toHaveAccessibleName(/in Garden/);

  await user.click(screen.getByRole('button', { name: 'Project: Garden' }));
  // The current choice is marked, and every project is offered.
  expect(screen.getByRole('menuitem', { name: 'Garden' })).toHaveAttribute(
    'aria-current',
    'true',
  );
  await user.click(screen.getByRole('menuitem', { name: 'All projects' }));
  expect(
    screen.getByRole('button', { name: 'Project: All projects' }),
  ).toBeVisible();
  await waitFor(() => expect(rows()).toHaveLength(3));
  expect(
    screen.getByRole('link', { name: new RegExp(`^${second.title}`) }),
  ).toHaveAccessibleName(new RegExp(`^${second.title}, in Writing`));
  expect(
    screen.getByRole('link', { name: new RegExp(`^${third.title}`) }),
  ).not.toHaveAccessibleName(/, in /);

  await choose('No project');
  await waitFor(() => expect(rows()).toEqual([`Select ${third.title}`]));

  await choose('Writing');
  await user.type(
    screen.getByRole('searchbox', { name: 'Search Writing' }),
    'needle',
  );
  await waitFor(() =>
    expect(search).toHaveBeenCalledWith(
      'needle',
      undefined,
      undefined,
      'p-writing',
      expect.any(AbortSignal),
    ),
  );
  // Another project searches again for the same words.
  await choose('Garden');
  await waitFor(() =>
    expect(search).toHaveBeenLastCalledWith(
      'needle',
      undefined,
      undefined,
      'p-garden',
      expect.any(AbortSignal),
    ),
  );
});

it('says how many of the ticked chats the filter hides, and what is done covers them all (U67)', async () => {
  await setup(5);
  tick('Sample conversation 2');
  tick('Sample conversation 3');
  expect(within(bar()!).getByText('2 selected')).toBeVisible();
  const type = (name: string) =>
    fireEvent.click(
      within(
        screen.getByRole('radiogroup', { name: 'Conversation type' }),
      ).getByRole('radio', { name }),
    );
  type('Designs');
  expect(
    within(bar()!).getByText('2 selected · 2 hidden by the filter'),
  ).toBeVisible();
  deleteSelected();
  expect(
    within(await screen.findByRole('alertdialog')).getByText(
      /^Selected: (?=.*conversation 2)(?=.*conversation 3)/,
    ),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  type('All');
  expect(within(bar()!).getByText('2 selected')).toBeVisible();
});

it('says there are no chats yet, and blames the filter only when one is chosen', async () => {
  const controller = new ClientController(
    new FixtureTransport({ conversationCount: 0 }),
    () => 1,
  );
  clients.push(controller);
  await controller.start();
  renderLibrary(controller);
  expect(await screen.findByText('No chats yet.')).toBeVisible();
  fireEvent.click(
    within(
      screen.getByRole('radiogroup', { name: 'Conversation type' }),
    ).getByRole('radio', { name: 'Code' }),
  );
  expect(screen.getByText('Nothing in this filter.')).toBeVisible();
});

it('opens an exact older deletion target on its library page for review', async () => {
  const { transport } = await setup(150, 'conversation-120');
  expect(await screen.findByText('1 selected')).toBeVisible();
  expect(screen.getByText('Page 2 of 2')).toBeVisible();
  expect(
    screen.getByRole('checkbox', { name: 'Select Sample conversation 120' }),
  ).toBeChecked();
  deleteSelected();
  expect(
    within(screen.getByRole('alertdialog')).getByText(
      /Designs and code folders/,
    ),
  ).toBeVisible();
  expect(transport.counters.commands).toBe(0);
});

it('reads beyond the sidebar page and selects every conversation in a type filter', async () => {
  const { transport } = await setup();
  transport.conversations.forEach((row) => {
    row.category = 'chat';
  });
  transport.conversations[52].category = 'code';
  transport.conversations[53].category = 'code';
  // Refresh explicitly because the fixture categories changed after the first read.
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Refresh library' })),
  );
  fireEvent.click(
    within(
      screen.getByRole('radiogroup', { name: 'Conversation type' }),
    ).getByRole('radio', { name: 'Code' }),
  );
  expect(screen.getByText('2 conversations · newest first')).toBeVisible();
  selectAllInFilter();
  expect(screen.getByText('2 selected')).toBeVisible();
  expect(transport.counters.commands).toBe(0);
  deleteSelected();
  const review = screen.getByRole('alertdialog');
  expect(within(review).getByText(/Designs and code folders/)).toBeVisible();
  expect(transport.counters.commands).toBe(0);
  fireEvent.click(
    within(review).getByRole('button', { name: 'Delete 2 conversations' }),
  );
  await waitFor(() => expect(transport.conversations).toHaveLength(53));
  expect(
    transport.conversations.some((row) => row.id === 'conversation-53'),
  ).toBe(false);
  expect(
    transport.conversations.some((row) => row.id === 'conversation-54'),
  ).toBe(false);
  expect(transport.counters.commands).toBe(2);
  expect(
    await screen.findByText('2 deleted; 0 need review; 0 not started.'),
  ).toBeVisible();
});

it('keeps stale failures selected and permits review again without repeating successful deletion', async () => {
  const { transport } = await setup(2);
  const original = transport.command.bind(transport);
  vi.spyOn(transport, 'command').mockImplementation(
    async (target, command, key, signal) => {
      if (target === 'conversation-2')
        throw { code: 'revision_conflict', status: 409 };
      return original(target, command, key, signal);
    },
  );
  selectAllInFilter();
  deleteSelected();
  fireEvent.click(
    screen.getByRole('alertdialog').querySelector('button:last-child')!,
  );
  expect(
    await screen.findByText('1 deleted; 1 need review; 0 not started.'),
  ).toBeVisible();
  expect(transport.conversations.map((row) => row.id)).toEqual([
    'conversation-2',
  ]);
  expect(screen.getByText('1 selected')).toBeVisible();
  expect(screen.getByText(/Sample conversation 2:/)).toBeVisible();
});

it('retries an uncertain deletion with the original command identity', async () => {
  const { transport } = await setup(1);
  const original = transport.command.bind(transport);
  const send = vi
    .spyOn(transport, 'command')
    .mockRejectedValueOnce({ code: 'operation_uncertain' })
    .mockImplementation(original);
  selectAllInFilter();
  deleteSelected();
  fireEvent.click(
    within(screen.getByRole('alertdialog')).getByRole('button', {
      name: 'Delete 1 conversation',
    }),
  );
  expect(
    await screen.findByText('0 deleted; 1 need review; 0 not started.'),
  ).toBeVisible();
  fireEvent.click(
    screen.getByRole('button', { name: 'Retry uncertain deletions' }),
  );
  await waitFor(() => expect(transport.conversations).toHaveLength(0));
  expect(send).toHaveBeenCalledTimes(2);
  expect(send.mock.calls[1][2]).toBe(send.mock.calls[0][2]);
  expect(
    await screen.findByText('1 deleted; 0 need review; 0 not started.'),
  ).toBeVisible();
});

it('stops before the next destructive command and retains unstarted selection', async () => {
  const { transport } = await setup(3);
  const original = transport.command.bind(transport);
  let release: (() => void) | undefined;
  const first = new Promise<void>((resolve) => {
    release = resolve;
  });
  const send = vi
    .spyOn(transport, 'command')
    .mockImplementation(async (target, command, key, signal) => {
      if (target === 'conversation-a') await first;
      return original(target, command, key, signal);
    });
  selectAllInFilter();
  deleteSelected();
  fireEvent.click(
    within(screen.getByRole('alertdialog')).getByRole('button', {
      name: 'Delete 3 conversations',
    }),
  );
  fireEvent.click(
    await screen.findByRole('button', { name: 'Stop after current deletion' }),
  );
  await act(async () => release?.());
  expect(
    await screen.findByText('1 deleted; 0 need review; 2 not started.'),
  ).toBeVisible();
  expect(transport.conversations).toHaveLength(2);
  expect(send).toHaveBeenCalledTimes(1);
  expect(screen.getByText('2 selected')).toBeVisible();
});

it('blocks deletion from a stale library after a failed refresh and recovers on retry', async () => {
  const { transport } = await setup(2);
  const list = vi.spyOn(transport, 'listConversations');
  list.mockRejectedValueOnce({ code: 'cursor_expired', status: 409 });
  selectAllInFilter();
  fireEvent.click(screen.getByRole('button', { name: 'Refresh library' }));
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(
    within(bar()!).getByRole('button', { name: 'Delete…' }),
  ).toBeDisabled();
  expect(transport.counters.commands).toBe(0);
  fireEvent.click(screen.getByRole('button', { name: 'Refresh library' }));
  await waitFor(() =>
    expect(
      within(bar()!).getByRole('button', { name: 'Delete…' }),
    ).toBeEnabled(),
  );
  expect(screen.queryByRole('alert')).toBeNull();
});

it('shows retained Developer work and cleanup warnings in the deletion receipt', async () => {
  const { transport } = await setup(1);
  const original = transport.command.bind(transport);
  vi.spyOn(transport, 'command').mockImplementation(async (...args) => ({
    ...(await original(...args)),
    retained_developer_work: true,
    deletion_warnings: [
      'A Developer container with unimported changes was kept.',
    ],
  }));
  selectAllInFilter();
  deleteSelected();
  fireEvent.click(
    within(screen.getByRole('alertdialog')).getByRole('button', {
      name: 'Delete 1 conversation',
    }),
  );
  expect(
    await screen.findByText(
      /A Developer container with unimported changes was kept/,
    ),
  ).toBeVisible();
  expect(screen.getByText('Retained work and cleanup warnings:')).toBeVisible();
});

it('checks an interrupted deletion receipt after remount before allowing another batch', async () => {
  const transport = new FixtureTransport({ conversationCount: 1 });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  const session = controller.getSnapshot().handshake!.client_session_id;
  const key = crypto.randomUUID();
  sessionStorage.setItem(
    'row-bot.conversation-library.pending-delete.v1',
    JSON.stringify({
      target: 'conversation-a',
      key,
      revision: '0',
      session,
    }),
  );
  const receipt = vi.spyOn(transport, 'receipt').mockResolvedValue({
    command_id: key,
    conversation_id: 'conversation-a',
    status: 'DeleteCompleted',
  });
  transport.conversations.splice(0, 1);
  renderLibrary(controller);
  expect(
    await screen.findByText(/earlier deletion has an uncertain result/),
  ).toBeVisible();
  expect(transport.counters.commands).toBe(0);
  fireEvent.click(screen.getByRole('button', { name: 'Check deletion' }));
  expect(
    await screen.findByText(
      'The earlier deletion completed. The library has been refreshed.',
    ),
  ).toBeVisible();
  expect(receipt).toHaveBeenCalledWith(key, expect.any(AbortSignal));
  expect(
    sessionStorage.getItem('row-bot.conversation-library.pending-delete.v1'),
  ).toBeNull();
  expect(transport.counters.commands).toBe(0);
});

it('keeps a blocked active conversation for a fresh user review and later retry', async () => {
  const { transport } = await setup(1);
  const original = transport.command.bind(transport);
  const send = vi
    .spyOn(transport, 'command')
    .mockResolvedValueOnce({
      command_id: crypto.randomUUID(),
      conversation_id: 'conversation-a',
      status: 'DeleteBlocked',
    })
    .mockImplementation(original);
  selectAllInFilter();
  deleteSelected();
  fireEvent.click(
    within(screen.getByRole('alertdialog')).getByRole('button', {
      name: 'Delete 1 conversation',
    }),
  );
  expect(
    await screen.findByText('0 deleted; 1 need review; 0 not started.'),
  ).toBeVisible();
  expect(transport.conversations).toHaveLength(1);
  expect(send).toHaveBeenCalledTimes(1);
  deleteSelected();
  fireEvent.click(
    within(screen.getByRole('alertdialog')).getByRole('button', {
      name: 'Delete 1 conversation',
    }),
  );
  await waitFor(() => expect(transport.conversations).toHaveLength(0));
  expect(send).toHaveBeenCalledTimes(2);
});

it('reports an authorization denial without deleting or automatically retrying', async () => {
  const { transport } = await setup(1);
  const send = vi
    .spyOn(transport, 'command')
    .mockRejectedValue({ code: 'action_denied', status: 403 });
  selectAllInFilter();
  deleteSelected();
  fireEvent.click(
    within(screen.getByRole('alertdialog')).getByRole('button', {
      name: 'Delete 1 conversation',
    }),
  );
  expect(
    await screen.findByText('0 deleted; 1 need review; 0 not started.'),
  ).toBeVisible();
  expect(transport.conversations).toHaveLength(1);
  expect(send).toHaveBeenCalledTimes(1);
  expect(
    screen.queryByRole('button', { name: 'Retry uncertain deletions' }),
  ).toBeNull();
});

describe('deleteOneConversation (sidebar single delete)', () => {
  const row = {
    id: 'conversation-7',
    revision: '3',
    title: 'Sample conversation 7',
    pinned: false,
  };
  function owner(command: (...args: unknown[]) => Promise<unknown>) {
    return {
      getSnapshot: () =>
        ({ handshake: { client_session_id: 'session-a' } }) as never,
      command: vi.fn(command) as never,
      receipt: vi.fn(async () => {
        throw new TypeError('Failed to fetch');
      }) as never,
    };
  }

  it('deletes one conversation with its own revision and clears recovery', async () => {
    const controller = owner(async () => ({ status: 'DeleteCompleted' }));
    await expect(deleteOneConversation(controller, row)).resolves.toEqual({
      status: 'deleted',
      notice: '',
    });
    expect(controller.command).toHaveBeenCalledWith(
      'conversation-7',
      expect.objectContaining({
        type: 'conversation.delete',
        expected_revision: '3',
        client_session_id: 'session-a',
      }),
      expect.any(String),
    );
    expect(
      sessionStorage.getItem('row-bot.conversation-library.pending-delete.v1'),
    ).toBeNull();
  });

  it('reports running work and retained developer work in words', async () => {
    await expect(
      deleteOneConversation(
        owner(async () => ({ status: 'DeleteRequested' })),
        row,
      ),
    ).resolves.toMatchObject({ status: 'not_stopped' });
    await expect(
      deleteOneConversation(
        owner(async () => ({
          status: 'DeleteCompleted',
          retained_developer_work: true,
        })),
        row,
      ),
    ).resolves.toEqual({
      status: 'deleted',
      notice: 'Developer work with changes was retained.',
    });
  });

  it('keeps an unconfirmed outcome for the Library and never retries it', async () => {
    const controller = owner(async () => {
      throw { code: 'operation_uncertain' };
    });
    vi.useFakeTimers();
    onTestFinished(() => void vi.useRealTimers());
    const outcome = deleteOneConversation(controller, row);
    await vi.advanceTimersByTimeAsync(10_000);
    await expect(outcome).resolves.toMatchObject({ status: 'uncertain' });
    expect(controller.command).toHaveBeenCalledTimes(1);
    expect(
      JSON.parse(
        sessionStorage.getItem(
          'row-bot.conversation-library.pending-delete.v1',
        ) ?? 'null',
      ),
    ).toMatchObject({ target: 'conversation-7', revision: '3' });
  });

  it('clears recovery after a definite failure', async () => {
    await expect(
      deleteOneConversation(
        owner(async () => {
          throw { code: 'revision_conflict' };
        }),
        row,
      ),
    ).resolves.toMatchObject({ status: 'failed' });
    expect(
      sessionStorage.getItem('row-bot.conversation-library.pending-delete.v1'),
    ).toBeNull();
  });
});

describe('on a phone (D10)', () => {
  function onPhone() {
    vi.mocked(window.matchMedia).mockImplementation(
      (query: string) =>
        ({
          matches: query === '(max-width: 767px)',
          media: query,
          addEventListener: vi.fn(),
          removeEventListener: vi.fn(),
        }) as unknown as MediaQueryList,
    );
  }
  async function phoneSetup(selecting = false) {
    onPhone();
    const transport = new FixtureTransport({ conversationCount: 4 });
    const controller = new ClientController(transport, () => 1);
    clients.push(controller);
    await controller.start();
    const onSelectingChange = vi.fn();
    render(
      <MemoryRouter>
        <RuntimeContext.Provider
          value={{ controller, platform: createFakePlatform() }}
        >
          <OverlayProvider>
            <ConversationLibrary
              selecting={selecting}
              onSelectingChange={onSelectingChange}
            />
          </OverlayProvider>
        </RuntimeContext.Provider>
      </MemoryRouter>,
    );
    await screen.findAllByRole(selecting ? 'button' : 'link', {
      name: /^Sample conversation 2/,
    });
    return { controller, onSelectingChange };
  }
  const item = (title: string) =>
    screen.getByRole('link', { name: new RegExp(`^${title}`) }).closest('li')!;
  function longPress(element: Element) {
    const press = new Event('touchstart', { bubbles: true });
    Object.defineProperty(press, 'touches', {
      value: [{ clientX: 40, clientY: 40 }],
    });
    element.dispatchEvent(press);
  }

  it('lists chats with labelled chips and no checkboxes; a long-press offers Pin, Rename, Move to project and Delete, and Pin runs the reviewed command', async () => {
    const { controller } = await phoneSetup();
    const { execute } = reviewedActions(controller);
    expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
    const chips = screen.getByRole('radiogroup', { name: 'Conversation type' });
    expect(
      within(chips).getByRole('radio', { name: 'Designs' }),
    ).toHaveTextContent('Designs');
    expect(
      screen.queryByRole('button', { name: 'Refresh library' }),
    ).toBeNull();

    const second = item('Sample conversation 2');
    longPress(second);
    const menu = await screen.findByRole('menu', {}, { timeout: 2000 });
    expect(
      within(menu)
        .getAllByRole('menuitem')
        .map((entry) => entry.textContent),
    ).toEqual(['Pin', 'Rename', 'Move to project…', 'Delete…']);
    const pin = within(menu).getByRole('menuitem', { name: 'Pin' });
    // The finger lifts over Pin: that chooses nothing. A tap then does.
    fireEvent.touchEnd(second);
    fireEvent.pointerUp(pin);
    fireEvent.click(pin);
    expect(menu).toBeVisible();
    expect(execute).not.toHaveBeenCalled();
    fireEvent.pointerDown(pin);
    fireEvent.click(pin);
    await waitFor(() =>
      expect(execute).toHaveBeenCalledWith(
        'conversation-2',
        expect.objectContaining({
          type: 'conversation.pin',
          payload: expect.objectContaining({ pinned: true }),
        }),
        expect.anything(),
      ),
    );
  });

  it('deletes a chat from its right-click menu after one confirmation, with Undo', async () => {
    const { controller } = await phoneSetup();
    const command = vi
      .spyOn(controller, 'command')
      .mockResolvedValue({ status: 'DeleteCompleted' } as never);
    fireEvent.contextMenu(item('Sample conversation 3'));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Delete…' }));
    const confirm = await screen.findByRole('alertdialog', {
      name: "Delete 'Sample conversation 3'?",
    });
    fireEvent.click(
      within(confirm).getByRole('button', { name: 'Delete conversation' }),
    );
    await waitFor(() =>
      expect(
        screen.queryByRole('link', { name: /^Sample conversation 3/ }),
      ).toBeNull(),
    );
    expect(command).toHaveBeenCalledWith(
      'conversation-3',
      expect.objectContaining({ type: 'conversation.delete' }),
      expect.any(String),
    );
    expect(await screen.findByRole('button', { name: 'Undo' })).toBeVisible();
  });

  it('select mode ticks rows with a tap, offers Rename for one, and Done leaves it', async () => {
    const { onSelectingChange } = await phoneSetup(true);
    const toolbar = bar()!;
    expect(within(toolbar).getByText('Tap chats to select')).toBeVisible();
    expect(within(toolbar).getByRole('button', { name: 'Pin' })).toBeDisabled();
    expect(screen.queryAllByRole('checkbox')).toHaveLength(0);

    const second = screen.getByRole('button', {
      name: /^Sample conversation 2/,
    });
    fireEvent.click(second);
    expect(second).toHaveAttribute('aria-pressed', 'true');
    expect(within(toolbar).getByText('1 selected')).toBeVisible();
    expect(
      within(toolbar).getByRole('button', { name: 'Rename' }),
    ).toBeVisible();
    fireEvent.click(
      screen.getByRole('button', { name: /^Sample conversation 4/ }),
    );
    expect(within(toolbar).getByText('2 selected')).toBeVisible();
    expect(
      within(toolbar).queryByRole('button', { name: 'Rename' }),
    ).toBeNull();

    // Another type chosen: both stay ticked, and the bar says they aren't in view (U67).
    fireEvent.click(
      within(
        screen.getByRole('radiogroup', { name: 'Conversation type' }),
      ).getByRole('radio', { name: 'Designs' }),
    );
    expect(toolbar).toHaveTextContent('2 selected, 2 hidden');

    fireEvent.click(within(toolbar).getByRole('button', { name: 'Done' }));
    expect(onSelectingChange).toHaveBeenCalledWith(false);
  });

  it('filters by project from a button beside the search, archived ones marked, and one tap shows every chat (P11)', async () => {
    onPhone();
    const user = userEvent.setup();
    const transport = new FixtureTransport({ conversationCount: 4 });
    const project = (id: string, name: string, archived = false) => ({
      id,
      name,
      icon: 'pen',
      colour: 'green' as const,
      description: '',
      instructions: '',
      defaults: {},
      revision: '1',
      created_at: '2026-12-01T09:00:00',
      updated_at: '2026-12-01T09:00:00',
      archived,
      chat_count: 1,
      last_used_at: '2026-12-01T09:00:00',
    });
    transport.projectsData.push(
      project('p-garden', 'Garden'),
      project('p-old', 'Old notes', true),
    );
    // Not conversation-3: an earlier test leaves it waiting out its Undo.
    const [first, second, , third] = transport.conversations;
    first.project_id = 'p-garden';
    second.project_id = 'p-old';
    const controller = new ClientController(transport, () => 1);
    clients.push(controller);
    await controller.start();
    render(
      <MemoryRouter initialEntries={['/library']}>
        <RuntimeContext.Provider
          value={{ controller, platform: createFakePlatform() }}
        >
          <OverlayProvider>
            <ConversationLibrary />
          </OverlayProvider>
        </RuntimeContext.Provider>
      </MemoryRouter>,
    );
    const titles = [first.title, second.title, third.title];
    const chats = () =>
      screen
        .getAllByRole('link', {
          name: (name) => titles.some((title) => name.startsWith(title)),
        })
        .map((link) =>
          titles.find((title) => link.textContent?.startsWith(title)),
        );
    await waitFor(() => expect(chats()).toHaveLength(3));

    await user.click(
      await screen.findByRole('button', { name: 'Project: All projects' }),
    );
    expect(
      screen.getAllByRole('menuitem').map((entry) => entry.textContent),
    ).toEqual(['All projects', 'No project', 'Garden', 'Old notes (archived)']);
    await user.click(screen.getByRole('menuitem', { name: 'Garden' }));
    await waitFor(() => expect(chats()).toEqual([first.title]));
    expect(screen.getByText('In Garden')).toBeVisible();
    expect(
      screen.getByRole('button', { name: 'Project: Garden' }),
    ).toBeVisible();

    await user.click(screen.getByRole('button', { name: 'Project: Garden' }));
    await user.click(
      screen.getByRole('menuitem', { name: 'Old notes (archived)' }),
    );
    await waitFor(() => expect(chats()).toEqual([second.title]));
    await user.click(
      screen.getByRole('button', { name: 'Project: Old notes' }),
    );
    await user.click(screen.getByRole('menuitem', { name: 'No project' }));
    await waitFor(() => expect(chats()).toEqual([third.title]));

    await user.click(screen.getByRole('button', { name: 'Show every chat' }));
    await waitFor(() => expect(chats()).toHaveLength(3));
    expect(
      screen.getByRole('button', { name: 'Project: All projects' }),
    ).toBeVisible();
  });
});
