import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ClientController } from '../../api/controller';
import { FixtureTransport } from '../../api/fixtures';
import { createFakePlatform } from '../../platform/fake';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import { projectsStore } from '../projects/projects-store';
import LibraryPage from './LibraryPage';
import { WorkspaceActionsContext } from './workspace-actions';

const clients: ClientController[] = [];
afterEach(() => {
  clients.splice(0).forEach((controller) => controller.dispose());
  onPhone(false);
});

function onPhone(phone = true) {
  vi.mocked(window.matchMedia).mockImplementation(
    (query: string) =>
      ({
        matches: phone && query === '(max-width: 767px)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
}

/** The workspace's phone header, with the slots a place fills. */
function Shell({ newChat }: { newChat: () => void }) {
  const [slot, setSlot] = useState<HTMLElement | null>(null);
  const [title, setTitle] = useState<HTMLElement | null>(null);
  return (
    <>
      <header ref={setSlot} aria-label="Phone header" />
      <div ref={setTitle} role="group" aria-label="Phone title" />
      <WorkspaceActionsContext.Provider
        value={{
          resetLayout: vi.fn(),
          newChat,
          phoneHeaderSlot: slot,
          phoneTitleSlot: title,
        }}
      >
        <LibraryPage />
      </WorkspaceActionsContext.Provider>
    </>
  );
}

async function renderPage(
  path = '/library',
  prepare?: (transport: FixtureTransport) => void,
) {
  const transport = new FixtureTransport({ conversationCount: 3 });
  prepare?.(transport);
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  const newChat = vi.fn();
  render(
    <MemoryRouter initialEntries={[path]}>
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Shell newChat={newChat} />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  return { newChat, controller };
}

it('a phone shows Chats | Files with New chat and ⋯ in the header; ⋯ › Select starts select mode (D10)', async () => {
  onPhone();
  const user = userEvent.setup();
  const { newChat } = await renderPage();
  const header = screen.getByRole('banner', { name: 'Phone header' });
  // Chats | Files is the header's title.
  const show = within(
    screen.getByRole('group', { name: 'Phone title' }),
  ).getByRole('radiogroup', { name: 'Show' });
  expect(within(show).getByRole('radio', { name: 'Chats' })).toBeChecked();
  expect(screen.queryByRole('heading', { name: 'Library' })).toBeNull();
  await screen.findAllByRole('link', { name: /^Sample conversation/ });

  await user.click(within(header).getByRole('button', { name: 'New chat' }));
  expect(newChat).toHaveBeenCalledOnce();

  await user.click(
    within(header).getByRole('button', { name: 'More for Chats' }),
  );
  await user.click(await screen.findByRole('menuitem', { name: 'Select' }));
  expect(
    screen.getByRole('toolbar', { name: 'Selected conversations' }),
  ).toBeVisible();
  expect(
    screen.getByRole('button', { name: /^Sample conversation 2/ }),
  ).toHaveAttribute('aria-pressed', 'false');

  await user.click(within(show).getByRole('radio', { name: 'Files' }));
  expect(await screen.findByRole('region', { name: 'Files' })).toBeVisible();
  await user.click(
    within(header).getByRole('button', { name: 'More for Chats' }),
  );
  expect(
    (await screen.findAllByRole('menuitem')).map((item) => item.textContent),
  ).toEqual(['Refresh']);
});

it('a phone opens a Library link to Media as Files with its Media chip on', async () => {
  onPhone();
  await renderPage('/library?show=media');
  expect(screen.getByRole('radio', { name: 'Files' })).toBeChecked();
  expect(
    within(screen.getByRole('radiogroup', { name: 'Kind of file' })).getByRole(
      'radio',
      { name: 'Media' },
    ),
  ).toBeChecked();
});

it("a phone opened from a project's page keeps to that project, says so, and one tap shows every chat (5.6 P6)", async () => {
  onPhone();
  const user = userEvent.setup();
  let titles: string[] = [];
  await renderPage('/library?project=p-novel', (transport) => {
    titles = transport.conversations.map((row) => row.title);
    transport.projectsData.push({
      id: 'p-novel',
      name: 'Novel',
      icon: 'book',
      colour: 'violet',
      description: '',
      instructions: '',
      defaults: {},
      revision: '1',
      created_at: '2026-12-01T09:00:00',
      updated_at: '2026-12-01T09:00:00',
      archived: false,
      chat_count: 1,
      last_used_at: '2026-12-01T09:00:00',
    });
    transport.conversations[0].project_id = 'p-novel';
  });
  expect(await screen.findByText('In Novel')).toBeVisible();
  const chats = () =>
    screen.getAllByRole('link', {
      name: (name) => titles.some((title) => name.startsWith(title)),
    });
  await waitFor(() => expect(chats()).toHaveLength(1));
  expect(chats()[0]).toHaveAccessibleName(new RegExp(`^${titles[0]}`));
  expect(screen.getByRole('searchbox', { name: 'Search Novel' })).toBeVisible();
  // The projects row leads elsewhere; while kept to one project it stays away.
  expect(screen.queryByRole('link', { name: 'All projects' })).toBeNull();

  await user.click(screen.getByRole('button', { name: 'Show every chat' }));
  await waitFor(() => expect(chats()).toHaveLength(3));
  expect(screen.queryByText('In Novel')).toBeNull();
  expect(screen.getByRole('link', { name: 'All projects' })).toBeVisible();
});

it('a phone keeps every filter an icon with its name, and a chosen one stays the button that was tapped', async () => {
  onPhone();
  const user = userEvent.setup();
  await renderPage();
  const chats = screen.getByRole('radiogroup', { name: 'Conversation type' });
  for (const filter of within(chats).getAllByRole('radio')) {
    expect(filter).toHaveAccessibleName();
    expect(filter.querySelector('svg')).not.toBeNull();
  }
  const designs = within(chats).getByRole('radio', { name: 'Designs' });
  await user.click(designs);
  expect(designs).toBeChecked();
  expect(designs).toHaveFocus();

  await user.click(screen.getByRole('radio', { name: 'Files' }));
  const files = screen.getByRole('radiogroup', { name: 'Kind of file' });
  const names = within(files).getAllByRole('radio');
  expect(names.map((filter) => filter.getAttribute('aria-label'))).toEqual([
    'All',
    'Designs',
    'Pages',
    'Media',
    'Folders',
    'Uploads',
    'Working files',
  ]);
  for (const filter of names)
    expect(filter.querySelector('svg')).not.toBeNull();
});

it('desktop keeps the Library title and its three segments, and fills no header slot', async () => {
  await renderPage();
  expect(screen.getByRole('heading', { name: 'Library' })).toBeVisible();
  const segments = screen.getByRole('radiogroup', {
    name: 'Show in the library',
  });
  expect(within(segments).getAllByRole('radio')).toHaveLength(3);
  expect(screen.queryByRole('radiogroup', { name: 'Show' })).toBeNull();
  expect(
    screen.getByRole('banner', { name: 'Phone header' }),
  ).toBeEmptyDOMElement();
  expect(
    screen.getByRole('group', { name: 'Phone title' }),
  ).toBeEmptyDOMElement();
});

describe('the projects above a phone’s chats never move one under a finger', () => {
  const HAD = 'row-bot.had-projects.v1';
  afterEach(() => {
    vi.useRealTimers();
    localStorage.removeItem(HAD);
  });
  const chats = () => screen.queryAllByRole('link', { name: /^Sample conv/ });
  const strip = () => screen.queryByRole('navigation', { name: 'Projects' });
  const place = () => document.querySelector('.phone-projects');
  const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

  /** The Chats page, with its read of the projects held until `answer` or `fail`. */
  async function open(had: 'yes' | 'no' | null) {
    if (had) localStorage.setItem(HAD, had);
    else localStorage.removeItem(HAD);
    onPhone();
    vi.useFakeTimers();
    let read = {
      resolve: (_: { items: { id: string }[] }) => {},
      reject: (_: Error) => {},
    };
    const { controller } = await renderPage('/library', (transport) => {
      transport.listProjects = () =>
        new Promise((resolve, reject) => {
          read = { resolve: resolve as typeof read.resolve, reject };
        });
    });
    await pass(50);
    const project = { id: 'p1', name: 'Garden club', archived: false };
    return {
      controller,
      answer: (any: boolean) =>
        act(async () => read.resolve({ items: any ? [project] : [] })),
      fail: () => act(async () => read.reject(new Error('offline'))),
    };
  }

  it('a phone that had projects lists its chats at once, below their place', async () => {
    const { answer } = await open('yes');
    expect(chats()).not.toHaveLength(0);
    expect(place()).not.toBeNull();
    expect(strip()).toBeNull();
    await answer(true);
    expect(strip()).not.toBeNull();
  });

  it('a phone that can’t know yet waits for the projects, and shows both together', async () => {
    const { answer } = await open(null);
    expect(chats()).toHaveLength(0);
    await answer(true);
    expect(chats()).not.toHaveLength(0);
    expect(strip()).not.toBeNull();
  });

  it('a slow read keeps the chats back a second at most; the projects then come at a calm moment', async () => {
    const { answer } = await open(null);
    await pass(900);
    expect(chats()).toHaveLength(0);
    await pass(100);
    expect(chats()).not.toHaveLength(0);
    expect(place()).toBeNull();

    // Just shown: a finger may be on its way.
    await answer(true);
    expect(strip()).toBeNull();
    // A finger is down for longer than the moment.
    fireEvent.touchStart(document.body, {
      touches: [{ clientX: 9, clientY: 9 }],
    });
    await pass(5000);
    expect(strip()).toBeNull();
    fireEvent.touchEnd(document.body, { touches: [] });
    await pass(900);
    expect(strip()).toBeNull();
    await pass(1100);
    expect(strip()).not.toBeNull();
  });

  it('chats come at once when the read of the projects fails', async () => {
    const { fail } = await open(null);
    expect(chats()).toHaveLength(0);
    await fail();
    expect(chats()).not.toHaveLength(0);
    expect(place()).toBeNull();
  });

  it('no empty place stays when the projects are gone, now or next time', async () => {
    const { controller, answer } = await open('yes');
    await answer(false);
    await pass(2000);
    expect(place()).toBeNull();
    expect(localStorage.getItem(HAD)).toBe('no');

    // One is made, then deleted, on another device.
    const { refresh } = projectsStore(controller);
    void refresh();
    await pass(0);
    await answer(true);
    await pass(2000);
    expect(strip()).not.toBeNull();
    expect(localStorage.getItem(HAD)).toBe('yes');
    void refresh();
    await pass(0);
    await answer(false);
    await pass(2000);
    expect(place()).toBeNull();
    expect(localStorage.getItem(HAD)).toBe('no');
  });
});
