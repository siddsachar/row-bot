import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { ClientController } from '../../api/controller';
import { FixtureTransport } from '../../api/fixtures';
import { createFakePlatform } from '../../platform/fake';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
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
  return { newChat };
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
