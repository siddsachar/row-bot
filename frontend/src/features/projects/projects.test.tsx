import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { ClientController } from '../../api/controller';
import { FixtureTransport } from '../../api/fixtures';
import type { ClientTransport, ProjectView } from '../../api/types';
import { createFakePlatform } from '../../platform/fake';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import ConversationLibrary from '../shell/ConversationLibrary';
import Navigation from '../shell/Navigation';
import { shortTime } from '../shell/conversation-groups';
import ProjectPage from './ProjectPage';
import ProjectsIndex from './ProjectsIndex';
import { useProjectActions, type MovableChat } from './project-actions';
import { useProjects } from './projects-store';

// Projects (5.6 P2): the sidebar's section, Move to project with Undo, a
// project's page and deleting one, against the fixture client.

const clients: ClientController[] = [];
afterEach(() => {
  clients.splice(0).forEach((controller) => controller.dispose());
  localStorage.removeItem('row-bot.sidebar-projects.v1');
  localStorage.removeItem('row-bot.sidebar-projects-rows.v1');
});

function project(id: string, name: string, chats = 0): ProjectView {
  return {
    id,
    name,
    icon: 'pen',
    colour: 'blue',
    description: '',
    instructions: '',
    defaults: {},
    revision: '1',
    created_at: '2026-12-01T09:00:00',
    updated_at: '2026-12-01T09:00:00',
    archived: false,
    chat_count: chats,
    last_used_at: '2026-12-01T09:00:00',
  };
}

function CurrentRoute() {
  return <output aria-label="Current route">{useLocation().pathname}</output>;
}

/** Moves the chats it is given when its button is pressed. */
function MoveButton({ chats }: { chats: MovableChat[] }) {
  const actions = useProjectActions();
  return (
    <button
      type="button"
      onClick={(event) => actions.moveChats(chats, event.currentTarget)}
    >
      Move these
    </button>
  );
}

/** Makes a chat's settings its project's defaults when pressed. */
function AdoptButton({ project, chat }: { project: string; chat: string }) {
  const actions = useProjectActions();
  const { projects } = useProjects();
  const found = projects.find((item) => item.id === project);
  return (
    <button
      type="button"
      disabled={!found}
      onClick={() => found && void actions.adoptChatSettings(found, chat)}
    >
      Use these settings
    </button>
  );
}

async function setup(
  prepare?: (transport: FixtureTransport) => void,
  {
    path = '/',
    page = null,
    onNewProjectChat,
    onNewIncognitoChat,
    before,
  }: {
    path?: string;
    /** Once this window is running, before the page is drawn. */
    before?: (
      controller: ClientController,
      transport: FixtureTransport,
    ) => void;
    page?: React.ReactNode;
    onNewProjectChat?: (projectId: string) => void;
    onNewIncognitoChat?: () => void;
  } = {},
) {
  const transport = new FixtureTransport({ conversationCount: 3 });
  prepare?.(transport);
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  before?.(controller, transport);
  render(
    <MemoryRouter initialEntries={[path]}>
      <CurrentRoute />
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <Navigation
            showBuddy={false}
            onNewChat={() => undefined}
            onNewProjectChat={onNewProjectChat}
            onNewIncognitoChat={onNewIncognitoChat}
          />
          <Routes>
            <Route path="/projects/:projectId" element={<ProjectPage />} />
            <Route path="*" element={page} />
          </Routes>
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  const nav = screen.getByRole('navigation', { name: 'Workspace navigation' });
  return { transport, controller, nav };
}

it("while its list reads, the sidebar's Projects holds the rows it showed last, so the chats under it stay put", async () => {
  const many = Array.from({ length: 6 }, (_, index) =>
    project(`project-${index + 1}`, `Project ${index + 1}`),
  );
  const first = await setup((transport) => {
    transport.projectsData = [...many];
  });
  expect(
    await within(first.nav).findByRole('link', { name: 'All projects' }),
  ).toBeVisible();
  cleanup();

  // The next window: its first screen is up before the list arrives.
  let release: (() => void) | undefined;
  const { nav } = await setup((transport) => {
    transport.projectsData = [...many];
    const list = transport.listProjects.bind(transport);
    vi.spyOn(transport, 'listProjects').mockImplementation(
      (...args) =>
        new Promise((resolve) => {
          release = () => resolve(list(...args));
        }),
    );
  });
  const section = within(nav)
    .getByRole('button', { name: 'Projects' })
    .closest('section')!;
  expect(section).toHaveAttribute('aria-busy', 'true');
  // Five project rows and All projects, as last time, and none to click.
  expect(section.querySelectorAll('.nav-row.nav-project')).toHaveLength(5);
  expect(section.querySelectorAll('.nav-all-projects')).toHaveLength(1);
  expect(within(section).queryAllByRole('link')).toHaveLength(0);

  await waitFor(() => expect(release).not.toBe(undefined));
  release!();
  expect(
    await within(section).findByRole('link', { name: 'Project 1' }),
  ).toBeVisible();
  expect(section).not.toHaveAttribute('aria-busy');
  expect(section.querySelectorAll('.nav-row.nav-project')).toHaveLength(5);
});

it('the sidebar offers All projects with only a few, and an archived one is found and restored there', async () => {
  const user = userEvent.setup();
  const { transport, nav } = await setup(
    (fixture) => {
      fixture.projectsData.push(
        project('p-garden', 'Garden'),
        project('p-home', 'Home'),
        project('p-work', 'Work'),
        { ...project('p-trip', 'Trip'), archived: true },
      );
    },
    { page: <ProjectsIndex /> },
  );
  expect(
    await within(nav).findByRole('link', { name: 'Garden' }),
  ).toBeVisible();
  expect(within(nav).queryByRole('link', { name: 'Trip' })).toBeNull();

  await user.click(within(nav).getByRole('link', { name: 'All projects' }));
  expect(screen.getByLabelText('Current route')).toHaveTextContent('/projects');
  await user.click(await screen.findByText('Archived'));
  const archived = await screen.findByRole('list', {
    name: 'Archived projects',
  });
  await user.click(
    within(archived).getByRole('button', { name: 'Actions for Trip' }),
  );
  await user.click(await screen.findByRole('menuitem', { name: 'Restore' }));

  expect(await within(nav).findByRole('link', { name: 'Trip' })).toBeVisible();
  expect(
    transport.projectsData.find((item) => item.id === 'p-trip')?.archived,
  ).toBe(false);
});

it('makes one project when Create is pressed again after its answer was lost, with what was changed since (U37)', async () => {
  const user = userEvent.setup();
  const { transport, nav } = await setup();
  const make = transport.createProject.bind(transport);
  vi.spyOn(transport, 'createProject').mockImplementationOnce(async (body) => {
    await make(body);
    throw new TypeError('Failed to fetch');
  });
  await user.click(
    await within(nav).findByRole('button', { name: 'New project' }),
  );
  const dialog = await screen.findByRole('dialog', { name: 'New project' });
  const name = within(dialog).getByRole('textbox', { name: 'Name' });
  const create = within(dialog).getByRole('button', {
    name: 'Create project',
  });
  await user.type(name, 'Writing');
  await user.click(create);
  expect(await within(dialog).findByRole('alert')).toBeVisible();

  await user.type(name, ' group');
  await user.click(create);

  await waitFor(() =>
    expect(screen.getByLabelText('Current route')).toHaveTextContent(
      '/projects/project-1',
    ),
  );
  expect(transport.projectsData.map((item) => item.name)).toEqual([
    'Writing group',
  ]);
});

it('makes the first project from the sidebar and opens its page', async () => {
  const user = userEvent.setup();
  const { transport, nav } = await setup();

  await user.click(
    await within(nav).findByRole('button', { name: 'New project' }),
  );
  const dialog = await screen.findByRole('dialog', { name: 'New project' });
  const create = within(dialog).getByRole('button', {
    name: 'Create project',
  });
  expect(create).toBeDisabled();
  await user.type(
    within(dialog).getByRole('textbox', { name: 'Name' }),
    'Writing',
  );
  await user.click(within(dialog).getByRole('radio', { name: 'Writing' }));
  await user.click(within(dialog).getByRole('radio', { name: 'Teal' }));
  await user.click(create);

  await waitFor(() =>
    expect(screen.getByLabelText('Current route')).toHaveTextContent(
      '/projects/project-1',
    ),
  );
  expect(transport.projectsData[0]).toMatchObject({
    name: 'Writing',
    icon: 'pen',
    colour: 'teal',
  });
  expect(
    await screen.findByRole('heading', { level: 1, name: 'Writing' }),
  ).toBeVisible();
  expect(
    await within(nav).findByRole('link', { name: 'Writing' }),
  ).toHaveAttribute('aria-current', 'page');
});

it('moves a chat in from its sidebar menu, and marks its row', async () => {
  const user = userEvent.setup();
  const { transport, nav } = await setup((fixture) => {
    fixture.projectsData.push(project('p-travel', 'Travel'));
  });
  const chat = transport.conversations[1];

  await user.click(
    await within(nav).findByRole('button', {
      name: `Actions for ${chat.title}`,
    }),
  );
  await user.click(
    await screen.findByRole('menuitem', { name: 'Move to project…' }),
  );
  const dialog = await screen.findByRole('dialog', {
    name: `Move '${chat.title}' to a project`,
  });
  await user.click(within(dialog).getByRole('button', { name: 'Travel' }));

  expect(
    await screen.findByText(`Moved '${chat.title}' to Travel.`),
  ).toBeVisible();
  expect(chat.project_id).toBe('p-travel');
  await waitFor(() =>
    expect(
      within(nav)
        .getByRole('button', { name: chat.title })
        .querySelector('.project-dot'),
    ).not.toBeNull(),
  );
});

it('the move dialog shows where a chat is now, takes it out, and opens on a choice', async () => {
  const user = userEvent.setup();
  const { transport, nav } = await setup((fixture) => {
    fixture.projectsData.push(
      project('p-garden', 'Garden'),
      project('p-travel', 'Travel'),
    );
    fixture.conversations[1].project_id = 'p-travel';
  });
  const chat = transport.conversations[1];
  // The projects are in the sidebar, as they are before anyone opens a menu.
  await within(nav).findByRole('link', { name: 'Garden' });

  await user.click(
    await within(nav).findByRole('button', {
      name: `Actions for ${chat.title}`,
    }),
  );
  await user.click(
    await screen.findByRole('menuitem', { name: 'Move to project…' }),
  );
  const dialog = await screen.findByRole('dialog', {
    name: `Move '${chat.title}' to a project`,
  });
  const here = within(dialog).getByRole('button', { name: /^Travel/ });
  expect(here).toHaveAttribute('aria-current', 'true');
  expect(here).toHaveTextContent('Here now');
  await waitFor(() =>
    expect(
      within(dialog).getByRole('button', { name: 'Garden' }),
    ).toHaveFocus(),
  );
  expect(within(dialog).queryByRole('button', { name: 'Close' })).toBeNull();

  await user.click(
    within(dialog).getByRole('button', { name: 'Remove from project' }),
  );
  await waitFor(() => expect(chat.project_id).toBeFalsy());
});

it('the move dialog opens on Remove from project when no other project is there', async () => {
  const user = userEvent.setup();
  const { transport, nav } = await setup((fixture) => {
    fixture.projectsData.push(project('p-travel', 'Travel'));
    fixture.conversations[1].project_id = 'p-travel';
  });
  const chat = transport.conversations[1];
  await within(nav).findByRole('link', { name: 'Travel' });
  await user.click(
    await within(nav).findByRole('button', {
      name: `Actions for ${chat.title}`,
    }),
  );
  await user.click(
    await screen.findByRole('menuitem', { name: 'Move to project…' }),
  );
  const dialog = await screen.findByRole('dialog', {
    name: `Move '${chat.title}' to a project`,
  });
  await waitFor(() =>
    expect(
      within(dialog).getByRole('button', { name: 'Remove from project' }),
    ).toHaveFocus(),
  );
});

it('the Projects index shows when a project was used as the chat list does', async () => {
  const today = new Date();
  today.setHours(9, 5, 0, 0);
  const stamp = today.toISOString();
  await setup(
    (fixture) => {
      fixture.projectsData.push({
        ...project('p-garden', 'Garden', 2),
        last_used_at: stamp,
      });
    },
    { path: '/projects', page: <ProjectsIndex /> },
  );
  const main = await screen.findByRole('heading', { name: 'Projects' });
  const page = main.closest('.projects-index') as HTMLElement;
  const row = await within(page).findByRole('link', { name: /Garden/ });
  expect(row).toHaveTextContent(`chats · ${shortTime(stamp)}`);
  expect(row).not.toHaveTextContent('ago');
});

it("an empty project's Instructions card offers Add instructions", async () => {
  const user = userEvent.setup();
  await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing'));
    },
    { path: '/projects/p-writing' },
  );
  const card = await screen.findByRole('region', { name: 'Instructions' });
  await user.click(
    within(card).getByRole('button', { name: 'Add instructions' }),
  );
  expect(within(card).getByRole('textbox')).toHaveFocus();
});

it('Undo puts each moved chat back in the project it came from', async () => {
  const user = userEvent.setup();
  const { transport } = await setup(
    (fixture) => {
      fixture.projectsData.push(
        project('p-a', 'Garden'),
        project('p-b', 'Home'),
        project('p-c', 'Work'),
      );
      fixture.conversations[0].project_id = 'p-a';
      fixture.conversations[1].project_id = 'p-b';
    },
    {
      page: null,
    },
  );
  const [first, second, third] = transport.conversations;
  render(
    <RuntimeContext.Provider
      value={{ controller: clients[0], platform: createFakePlatform() }}
    >
      <OverlayProvider>
        <MemoryRouter>
          <MoveButton
            chats={[first, second, third].map((row) => ({
              id: row.id,
              title: row.title,
              project_id: row.project_id,
            }))}
          />
        </MemoryRouter>
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );

  await user.click(screen.getByRole('button', { name: 'Move these' }));
  const dialog = await screen.findByRole('dialog', {
    name: 'Move 3 chats to a project',
  });
  await user.click(within(dialog).getByRole('button', { name: 'Work' }));
  expect(await screen.findByText('Moved 3 chats to Work.')).toBeVisible();
  expect([first, second, third].map((row) => row.project_id)).toEqual([
    'p-c',
    'p-c',
    'p-c',
  ]);

  // A notice's action: jsdom has no pointer capture for Radix's toast.
  fireEvent.click(screen.getByRole('button', { name: 'Undo the move' }));
  await waitFor(() =>
    expect([first, second, third].map((row) => row.project_id ?? null)).toEqual(
      ['p-a', 'p-b', null],
    ),
  );
});

/** Drags a chat's sidebar row onto a project, as a browser carries it. */
function dragOnto(nav: HTMLElement, chat: string, target: string) {
  const carried = new Map<string, string>();
  const dataTransfer = {
    setData: (type: string, value: string) => void carried.set(type, value),
    getData: (type: string) => carried.get(type) ?? '',
    get types() {
      return [...carried.keys()];
    },
    effectAllowed: 'none',
    dropEffect: 'none',
  };
  const row = within(nav).getByRole('button', { name: chat });
  const onto = within(nav).getByRole('link', { name: target });
  fireEvent.dragStart(row, { dataTransfer });
  fireEvent.dragOver(onto, { dataTransfer });
  fireEvent.drop(onto, { dataTransfer });
}

/** One chat moved into Writing from the sidebar, in lists that can fall behind. */
async function movedIntoWriting() {
  const lists = { held: false };
  const { transport, nav } = await setup((fixture) => {
    fixture.projectsData.push(project('p-writing', 'Writing'));
    const list = fixture.listConversations.bind(fixture);
    fixture.listConversations = async (...args) => {
      if (lists.held) await new Promise(() => {});
      return structuredClone(await list(...args));
    };
  });
  const chat = transport.conversations[0];
  await within(nav).findByRole('link', { name: 'Writing' });
  dragOnto(nav, chat.title, 'Writing');
  const moved = `Moved '${chat.title}' to Writing.`;
  expect(await screen.findByText(moved)).toBeVisible();
  expect(chat.project_id).toBe('p-writing');
  return { transport, nav, chat, moved, lists };
}

it('moves a chat dragged back onto its project right after Undo, before the lists are read again', async () => {
  const { nav, chat, moved, lists } = await movedIntoWriting();
  lists.held = true;
  fireEvent.click(screen.getByRole('button', { name: 'Undo the move' }));
  await waitFor(() => expect(chat.project_id).toBeNull());
  await waitFor(() => expect(screen.queryByText(moved)).toBeNull());

  dragOnto(nav, chat.title, 'Writing');

  expect(await screen.findByText(moved)).toBeVisible();
  expect(chat.project_id).toBe('p-writing');
  // Its Undo knows where the chat really was.
  fireEvent.click(screen.getByRole('button', { name: 'Undo the move' }));
  await waitFor(() => expect(chat.project_id).toBeNull());
});

it('moves a chat dropped on its project while its Undo is still on the way', async () => {
  const { transport, nav, chat, moved } = await movedIntoWriting();
  let answer = () => {};
  const waiting = new Promise<void>((resolve) => (answer = resolve));
  const move = transport.moveToProject.bind(transport);
  transport.moveToProject = async (body, signal) => {
    if (!body.project_id) await waiting;
    return move(body, signal);
  };
  fireEvent.click(screen.getByRole('button', { name: 'Undo the move' }));
  await waitFor(() => expect(screen.queryByText(moved)).toBeNull());

  dragOnto(nav, chat.title, 'Writing');
  answer();

  // The last thing the person did is where it ends up.
  expect(await screen.findByText(moved)).toBeVisible();
  expect(chat.project_id).toBe('p-writing');
});

it('says a chat is already there, or puts it back where it really was, when another window moved it first', async () => {
  const { transport, nav, chat, moved, lists } = await movedIntoWriting();
  fireEvent.click(screen.getByRole('button', { name: 'Undo the move' }));
  await waitFor(() => expect(chat.project_id).toBeNull());
  await waitFor(() => expect(screen.queryByText(moved)).toBeNull());
  // This window's lists still show it outside.
  lists.held = true;
  chat.project_id = 'p-writing';
  dragOnto(nav, chat.title, 'Writing');
  expect(
    await screen.findByText(`'${chat.title}' is already in Writing.`),
  ).toBeVisible();
  expect(screen.queryByText(moved)).toBeNull();

  transport.projectsData.push(project('p-garden', 'Garden'));
  chat.project_id = 'p-garden';
  dragOnto(nav, chat.title, 'Writing');
  expect(await screen.findByText(moved)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Undo the move' }));
  await waitFor(() => expect(chat.project_id).toBe('p-garden'));
});

it('never leaves a move of several chats, or out of a project, unanswered', async () => {
  const user = userEvent.setup();
  const { transport } = await setup((fixture) => {
    fixture.projectsData.push(project('p-a', 'Garden'), project('p-b', 'Home'));
    fixture.conversations[1].project_id = 'p-a';
  });
  const [first, second] = transport.conversations;
  // Both rows are behind: they show the first in Garden and the second out.
  render(
    <RuntimeContext.Provider
      value={{ controller: clients[0], platform: createFakePlatform() }}
    >
      <OverlayProvider>
        <MemoryRouter>
          <MoveButton
            chats={[
              { id: first.id, title: first.title, project_id: 'p-a' },
              { id: second.id, title: second.title, project_id: null },
            ]}
          />
        </MemoryRouter>
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  const choose = async (name: string) => {
    await user.click(screen.getByRole('button', { name: 'Move these' }));
    const dialog = await screen.findByRole('dialog', {
      name: 'Move 2 chats to a project',
    });
    await user.click(within(dialog).getByRole('button', { name }));
  };

  await choose('Garden');
  // The one that wasn't there is the one that moved.
  expect(
    await screen.findByText(`Moved '${first.title}' to Garden.`),
  ).toBeVisible();
  await choose('Garden');
  expect(
    await screen.findByText('Those 2 chats are already in Garden.'),
  ).toBeVisible();
  await choose('Remove from project');
  expect(
    await screen.findByText('Moved 2 chats out of their project.'),
  ).toBeVisible();
  await choose('Remove from project');
  expect(
    await screen.findByText('Those 2 chats are not in a project.'),
  ).toBeVisible();
  transport.conversations.splice(0, 2);
  await choose('Garden');
  expect(
    await screen.findByText('Those chats are no longer here.'),
  ).toBeVisible();
});

it("a project's page lists only its chats and saves its instructions", async () => {
  const user = userEvent.setup();
  const { transport } = await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 1));
      fixture.conversations[2].project_id = 'p-writing';
    },
    { path: '/projects/p-writing' },
  );
  const [outside, , inside] = transport.conversations;

  expect(
    await screen.findByRole('button', { name: /^Run from one chat/ }),
  ).toBeVisible();
  const chats = await screen.findByRole('region', { name: 'Chats' });
  // One chat: nothing to run together, so no line about it.
  expect(
    within(chats).queryByRole('button', { name: 'Run them from one chat' }),
  ).toBeNull();
  expect(
    await within(chats).findByRole('link', {
      name: new RegExp(`^${inside.title}`),
    }),
  ).toBeVisible();
  expect(
    within(chats).queryByRole('link', {
      name: new RegExp(`^${outside.title}`),
    }),
  ).toBeNull();

  await user.click(screen.getByRole('button', { name: 'Edit instructions' }));
  await user.type(
    screen.getByRole('textbox', { name: 'Instructions' }),
    'Answer in British English.',
  );
  await user.click(screen.getByRole('button', { name: 'Save' }));
  expect(await screen.findByText('Answer in British English.')).toBeVisible();
  expect(transport.projectsData[0]).toMatchObject({
    instructions: 'Answer in British English.',
    revision: '2',
  });
});

it("a project's page searches its chats' titles and messages in the Library, kept to the project (5.6 P6)", async () => {
  const user = userEvent.setup();
  const { transport } = await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 1));
      fixture.conversations[2].project_id = 'p-writing';
    },
    { path: '/projects/p-writing', page: <ConversationLibrary /> },
  );
  const [outside, , inside] = transport.conversations;
  const search = vi.fn().mockResolvedValue({
    items: [],
    has_more: false,
    next_cursor: null,
    revision: 'library-1',
    scanned_messages: 0,
  });
  Object.assign(transport, { search });
  const chats = await screen.findByRole('region', { name: 'Chats' });
  await within(chats).findByRole('link', {
    name: new RegExp(`^${inside.title}`),
  });
  await user.click(
    within(chats).getByRole('button', {
      name: "Search Writing's chats and messages",
    }),
  );
  expect(
    screen.getByRole('status', { name: 'Current route' }),
  ).toHaveTextContent('/library');
  // Ready to type in: no click first.
  await waitFor(() =>
    expect(
      screen.getByRole('searchbox', { name: 'Search Writing' }),
    ).toHaveFocus(),
  );
  await user.keyboard('needle');
  await waitFor(() =>
    expect(search).toHaveBeenCalledWith(
      'needle',
      undefined,
      undefined,
      'p-writing',
      expect.any(AbortSignal),
    ),
  );
  expect(
    screen.queryByRole('checkbox', { name: `Select ${outside.title}` }),
  ).toBeNull();
});

it("with many chats, a project's page filters their titles and searches their messages for the same words (5.6 P6)", async () => {
  const user = userEvent.setup();
  const { transport } = await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 9));
      const [model] = fixture.conversations;
      for (let index = 0; index < 9; index += 1)
        fixture.conversations.push({
          ...structuredClone(model),
          id: `essay-${index}`,
          title: index ? `Essay ${index}` : 'Letter to Sam',
          project_id: 'p-writing',
        });
    },
    { path: '/projects/p-writing', page: <ConversationLibrary /> },
  );
  const search = vi.fn().mockResolvedValue({
    items: [],
    has_more: false,
    next_cursor: null,
    revision: 'library-1',
    scanned_messages: 0,
  });
  Object.assign(transport, { search });
  const chats = await screen.findByRole('region', { name: 'Chats' });
  const find = await within(chats).findByRole('searchbox', {
    name: 'Find a chat in Writing',
  });
  await user.type(find, 'sam');
  expect(
    within(chats).getAllByRole('link', { name: /^(Essay|Letter)/ }),
  ).toHaveLength(1);
  await user.click(
    within(chats).getByRole('button', { name: /^Search messages for .sam./ }),
  );
  await waitFor(() =>
    expect(search).toHaveBeenCalledWith(
      'sam',
      undefined,
      undefined,
      'p-writing',
      expect.any(AbortSignal),
    ),
  );
  expect(screen.getByRole('searchbox', { name: 'Search Writing' })).toHaveValue(
    'sam',
  );
});

it("a project's page shows what new chats start with, and clears one (5.6 P3)", async () => {
  const user = userEvent.setup();
  const { transport } = await setup(
    (fixture) =>
      fixture.projectsData.push({
        ...project('p-writing', 'Writing'),
        defaults: {
          provider_id: 'ollama',
          model_ref: 'model:ollama:qwen3.8:27b',
          approval_mode: 'full',
          agent_profile_id: 'research',
          workspace_id: 'folder-gone',
        },
        default_names: { agent: 'Research', folder: '' },
      }),
    { path: '/projects/p-writing' },
  );

  const card = await screen.findByRole('region', {
    name: 'New chats start with',
  });
  const rows = () =>
    within(card)
      .queryAllByRole('term')
      .map((term) => `${term.textContent}: ${term.nextSibling?.textContent}`);
  expect(rows()).toEqual([
    'Model: qwen3.8:27b',
    'Agent: Research',
    'Approval: Auto', // a new chat never starts Hands-off
    'Code folder: No longer available',
  ]);

  await user.click(
    within(card).getByRole('button', { name: 'Clear the default model' }),
  );
  await waitFor(() => expect(rows()).toHaveLength(3));
  expect(transport.projectsData[0].defaults).toMatchObject({
    model_ref: '',
    provider_id: '',
    agent_profile_id: 'research',
  });
});

it("a chat's own settings become its project's defaults, with Undo (5.6 P3)", async () => {
  const user = userEvent.setup();
  let chat = '';
  const { transport } = await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 1));
      fixture.conversations[0].project_id = 'p-writing';
      chat = fixture.conversations[0].id;
    },
    { path: '/projects/p-writing' },
  );
  const card = await screen.findByRole('region', {
    name: 'New chats start with',
  });
  expect(within(card).getByText('Your usual settings')).toBeVisible();
  // Change says the other way too: copy a chat's settings from its menu.
  await user.click(within(card).getByRole('button', { name: 'Change' }));
  expect(
    within(card).getByText(/^Chats already in the project keep/),
  ).toHaveTextContent(
    "Chats already in the project keep their own settings. You can also copy a chat's: in its ⋯ menu, choose Use this chat's settings for new chats.",
  );
  await user.click(within(card).getByRole('button', { name: 'Cancel' }));

  render(
    <MemoryRouter>
      <RuntimeContext.Provider
        value={{ controller: clients[0], platform: createFakePlatform() }}
      >
        <OverlayProvider>
          <AdoptButton project="p-writing" chat={chat} />
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  await user.click(
    await screen.findByRole('button', { name: 'Use these settings' }),
  );

  expect(
    await screen.findByText(
      "New chats in 'Writing' start with this chat's settings.",
    ),
  ).toBeVisible();
  await waitFor(() =>
    expect(within(card).getByText('fixture-model')).toBeVisible(),
  );
  expect(transport.projectsData[0].defaults).toMatchObject({
    model_ref: 'model:fixture:fixture-model',
    approval_mode: 'approve',
  });

  fireEvent.click(screen.getByRole('button', { name: 'Undo the change' }));
  await waitFor(() => expect(transport.projectsData[0].defaults).toEqual({}));
});

/** The models a chat picks from, as the handshake lists them. */
function withModels(transport: FixtureTransport) {
  const connect = transport.connect.bind(transport);
  transport.connect = async (signal) => ({
    ...(await connect(signal)),
    models: [
      {
        provider_id: 'fixture',
        model_ref: 'model:fixture:fixture-model',
        label: 'Fixture model',
        available: true,
      },
      {
        provider_id: 'fixture',
        model_ref: 'model:fixture:slow',
        label: 'Slow model',
        available: false,
      },
    ] as Awaited<ReturnType<FixtureTransport['connect']>>['models'],
  });
  // Your code folders: one there, one removed.
  (transport as ClientTransport).library = async () =>
    ({
      items: [
        { resource_id: 'f-essays', name: 'Essays', available: true },
        { resource_id: 'f-gone', name: 'Old site', available: false },
      ],
      next_cursor: null,
    }) as unknown as Awaited<
      ReturnType<NonNullable<ClientTransport['library']>>
    >;
}

it("a project's card sets what new chats start with, from the lists a chat picks from (5.6 P10)", async () => {
  const user = userEvent.setup();
  const { transport } = await setup(
    (fixture) => {
      withModels(fixture);
      fixture.projectsData.push(project('p-writing', 'Writing'));
    },
    { path: '/projects/p-writing' },
  );
  const card = await screen.findByRole('region', {
    name: 'New chats start with',
  });
  const change = () => within(card).getByRole('button', { name: 'Change' });
  await user.click(change());
  const form = within(card).getByRole('form', {
    name: 'New chats start with',
  });
  // It opens on its first choice.
  expect(within(form).getByRole('button', { name: 'Model' })).toHaveFocus();
  // Each setting is the app's picker: its listbox's choices, by name.
  const options = async (name: string) => {
    await user.click(within(card).getByRole('button', { name }));
    const list = screen.getByRole('listbox', { name });
    const names = within(list)
      .getAllByRole('option')
      .map((option) => option.getAttribute('aria-label') ?? option.textContent);
    await user.keyboard('{Escape}');
    return names;
  };
  const pick = async (name: string, choice: RegExp) => {
    await user.click(within(card).getByRole('button', { name }));
    await user.click(screen.getByRole('option', { name: choice }));
  };
  // Hands-off is never a starting level: it's turned on in each chat.
  const levels = await options('Approval');
  expect(levels).toEqual([
    'Your usual level',
    expect.stringMatching(/^Ask/),
    expect.stringMatching(/^Auto/),
    expect.stringMatching(/^Block/),
  ]);
  // Only folders that are there, as a chat offers.
  await waitFor(async () =>
    expect(await options('Code folder')).toEqual(['None', 'Essays']),
  );
  expect(await options('Agent')).toContain('General Assistant');

  // Cancel keeps everything as it was.
  await pick('Approval', /^Block/);
  await user.click(within(form).getByRole('button', { name: 'Cancel' }));
  expect(transport.projectsData[0].defaults).toEqual({});
  expect(change()).toHaveFocus();

  await user.click(change());
  await user.click(within(card).getByRole('button', { name: 'Model' }));
  // An unavailable model isn't offered.
  expect(screen.queryByRole('option', { name: /Slow model/ })).toBeNull();
  await user.click(screen.getByRole('option', { name: /Fixture model/ }));
  const again = within(card).getByRole('form', {
    name: 'New chats start with',
  });
  await pick('Agent', /^General Assistant/);
  await pick('Approval', /^Ask/);
  await pick('Code folder', /^Essays/);
  await user.click(within(again).getByRole('button', { name: 'Save' }));

  await waitFor(() => expect(within(card).queryByRole('form')).toBeNull());
  expect(transport.projectsData[0].defaults).toMatchObject({
    model_ref: 'model:fixture:fixture-model',
    agent_profile_id: 'builtin:general',
    approval_mode: 'approve',
    workspace_id: 'f-essays',
  });
  expect(within(card).getByText('Fixture model')).toBeVisible();
  expect(within(card).getByRole('button', { name: 'Change' })).toHaveFocus();
});

it("a project's card says when its model can't run now, and keeps it in the picker (5.6 P10)", async () => {
  const user = userEvent.setup();
  await setup(
    (fixture) => {
      withModels(fixture);
      fixture.projectsData.push({
        ...project('p-writing', 'Writing'),
        defaults: { provider_id: 'fixture', model_ref: 'model:fixture:slow' },
      });
    },
    { path: '/projects/p-writing' },
  );
  const card = await screen.findByRole('region', {
    name: 'New chats start with',
  });
  await waitFor(() =>
    expect(within(card).getByText('Slow model (not available)')).toBeVisible(),
  );
  await user.click(within(card).getByRole('button', { name: 'Change' }));
  await user.click(within(card).getByRole('button', { name: 'Model' }));
  expect(
    screen.getByRole('option', { name: /slow \(not available\)/ }),
  ).toBeVisible();
});

it('a chat starts in a project from its sidebar row, or from New chat ▾ (5.6 P10)', async () => {
  const user = userEvent.setup();
  const started = vi.fn();
  const { nav } = await setup(
    (fixture) =>
      fixture.projectsData.push(
        project('p-writing', 'Writing'),
        project('p-garden', 'Garden'),
      ),
    { onNewProjectChat: started },
  );
  await user.click(
    await within(nav).findByRole('button', { name: 'New chat in Writing' }),
  );
  expect(started).toHaveBeenLastCalledWith('p-writing');

  await user.click(
    within(nav).getByRole('button', { name: 'New chat options' }),
  );
  await user.click(
    screen.getByRole('menuitem', { name: /New chat in a project…/ }),
  );
  const dialog = await screen.findByRole('dialog', {
    name: 'New chat in a project',
  });
  await user.click(within(dialog).getByRole('button', { name: 'Garden' }));
  expect(started).toHaveBeenLastCalledWith('p-garden');
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(started).toHaveBeenCalledTimes(2);
});

it('New chat ▾ offers a project only once there is one (5.6 P10)', async () => {
  const user = userEvent.setup();
  const { nav } = await setup(undefined, {
    onNewProjectChat: vi.fn(),
    onNewIncognitoChat: vi.fn(),
  });
  await user.click(
    within(nav).getByRole('button', { name: 'New chat options' }),
  );
  expect(
    screen.getByRole('menuitem', { name: /New incognito chat/ }),
  ).toBeVisible();
  expect(
    screen.queryByRole('menuitem', { name: /New chat in a project/ }),
  ).toBeNull();
});

it('a project with two chats offers to run them from one chat, quietly (5.6 P9)', async () => {
  await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 2));
      fixture.conversations[1].project_id = 'p-writing';
      fixture.conversations[2].project_id = 'p-writing';
    },
    { path: '/projects/p-writing' },
  );
  const chats = await screen.findByRole('region', { name: 'Chats' });
  expect(
    await within(chats).findByRole('button', {
      name: 'Run them from one chat',
    }),
  ).toBeVisible();
});

it("a project's board puts its coordinator first and stops a working chat (5.6 P10)", async () => {
  const user = userEvent.setup();
  const { transport, controller } = await setup(
    (fixture) => {
      fixture.projectsData.push({
        ...project('p-writing', 'Writing', 3),
        coordinator_id: fixture.conversations[0].id,
      });
      fixture.conversations.forEach((row) => (row.project_id = 'p-writing'));
      fixture.conversations[2].activity_state = 'active';
    },
    { path: '/projects/p-writing' },
  );
  const [lead, , working] = transport.conversations;
  const stopOther = vi.spyOn(controller, 'stopOther');

  const chats = await screen.findByRole('region', { name: 'Chats' });
  await waitFor(() =>
    expect(within(chats).getAllByRole('link')[0]).toHaveTextContent(
      `${lead.title}Runs the other chats`,
    ),
  );
  expect(
    screen.queryByRole('button', { name: 'Run them from one chat' }),
  ).toBeNull();
  expect(
    screen.queryByRole('button', { name: /^Run from one chat/ }),
  ).toBeNull();
  const row = within(chats)
    .getByRole('link', { name: new RegExp(`^${working.title}`) })
    .closest('li')!;
  expect(within(row).getByText('Working')).toBeVisible();
  await user.click(
    within(row).getByRole('button', { name: `Stop ${working.title}` }),
  );
  expect(stopOther).toHaveBeenCalledWith(working.id);
});

it("a project's board says which working chat only waits for the code folder", async () => {
  const { transport } = await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 3));
      fixture.conversations.forEach((row) => (row.project_id = 'p-writing'));
      const [, working, waiting] = fixture.conversations;
      working.activity_state = 'active';
      Object.assign(waiting, { activity_state: 'active', folder_wait: true });
    },
    { path: '/projects/p-writing' },
  );
  const [, working, waiting] = transport.conversations;
  const chats = await screen.findByRole('region', { name: 'Chats' });
  const row = async (title: string) =>
    within(
      (
        await within(chats).findByRole('link', {
          name: new RegExp(`^${title}`),
        })
      ).closest('li')!,
    );
  expect(
    (await row(waiting.title)).getByText('Waiting for the folder'),
  ).toBeVisible();
  expect(
    (await row(waiting.title)).getByRole('button', {
      name: `Stop ${waiting.title}`,
    }),
  ).toBeVisible();
  expect((await row(working.title)).getByText('Working')).toBeVisible();
});

it("a project's board says which chats were stopped or didn't finish, beside their time", async () => {
  const { transport } = await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 3));
      fixture.conversations
        .slice(0, 3)
        .forEach((row) => (row.project_id = 'p-writing'));
      const [, stopped, failed] = fixture.conversations;
      stopped.last_turn = 'stopped';
      failed.last_turn = 'failed';
    },
    { path: '/projects/p-writing' },
  );
  const [done, stopped, failed] = transport.conversations;
  const chats = await screen.findByRole('region', { name: 'Chats' });
  const row = async (title: string) =>
    within(
      await within(chats).findByRole('link', {
        name: new RegExp(`^${title}`),
      }),
    );
  expect((await row(stopped.title)).getByText('Stopped')).toBeVisible();
  expect((await row(failed.title)).getByText("Didn't finish")).toBeVisible();
  for (const { title } of [done, stopped, failed])
    expect((await row(title)).getByRole('time')).toBeVisible();
  expect(
    (await row(done.title)).queryByText(/Stopped|Didn't finish/),
  ).toBeNull();
});

it("a project's page leaves out a chat that was started and never used, until something is written in it", async () => {
  const { controller, transport } = await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 3));
      fixture.conversations.slice(0, 3).forEach((row) => {
        row.project_id = 'p-writing';
      });
      fixture.conversations
        .slice(1, 3)
        .forEach((row) =>
          Object.assign(row, { title: 'New conversation', category: 'chat' }),
        );
    },
    {
      path: '/projects/p-writing',
      before: (client, fixture) =>
        client.setDraft(fixture.conversations[2].id, {
          text: 'Half a thought',
          attachments: [],
        }),
    },
  );
  const [used, , drafted] = transport.conversations;
  const chats = await screen.findByRole('region', { name: 'Chats' });
  await within(chats).findByRole('link', {
    name: new RegExp(`^${used.title}`),
  });
  expect(
    within(chats)
      .getAllByRole('link')
      .map((link) => link.getAttribute('href')),
  ).toEqual(
    expect.arrayContaining([
      expect.stringContaining(used.id),
      expect.stringContaining(drafted.id),
    ]),
  );
  expect(within(chats).getAllByRole('link')).toHaveLength(2);
  expect(controller.getDraft(drafted.id).text).toBe('Half a thought');
});

it("a project's page keeps a new chat whose unsent message the server has", async () => {
  const { transport } = await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 2));
      fixture.conversations.slice(1, 3).forEach((row, index) =>
        Object.assign(row, {
          project_id: 'p-writing',
          title: 'New conversation',
          category: 'chat',
          unsent: index === 1,
        }),
      );
    },
    { path: '/projects/p-writing' },
  );
  const chats = await screen.findByRole('region', { name: 'Chats' });
  const link = await within(chats).findByRole('link');
  expect(link.getAttribute('href')).toContain(transport.conversations[2].id);
});

it("a project's board shows a chat writing its reply as Working, and one asking as Waiting for you (5.6 P10)", async () => {
  const generation = (id: string, status: 'running' | 'waiting_approval') => ({
    execution_id: `execution-${id}`,
    conversation_id: id,
    generation_id: `generation-${id}`,
    pass_id: `pass-${id}`,
    segment_id: null,
    status,
    revision: '1',
    cancel_requested: false,
    quiesced: false,
    cleanup_complete: false,
    external_outcome: 'not_applicable' as const,
    approval_id: null,
    can_stop: true,
  });
  const { transport } = await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 2));
      const [, writing, asking] = fixture.conversations;
      writing.project_id = 'p-writing';
      asking.project_id = 'p-writing';
      // A started chat writing its reply: no agent work, only its generation.
      writing.generation_state = [generation(writing.id, 'running')];
      asking.generation_state = [generation(asking.id, 'waiting_approval')];
    },
    { path: '/projects/p-writing' },
  );
  const [, writing, asking] = transport.conversations;
  const chats = await screen.findByRole('region', { name: 'Chats' });
  const row = (title: string) =>
    within(chats)
      .getByRole('link', { name: new RegExp(`^${title}`) })
      .closest('li')!;
  await waitFor(() =>
    expect(within(row(writing.title)).getByText('Working')).toBeVisible(),
  );
  expect(within(row(asking.title)).getByText('Waiting for you')).toBeVisible();
});

it("a project's board shows each chat's Keep going run, and Stop ends a resting one (5.6 K4)", async () => {
  const user = userEvent.setup();
  const { transport, controller } = await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 2));
      const [, resting, handed] = fixture.conversations;
      resting.project_id = 'p-writing';
      handed.project_id = 'p-writing';
      resting.keep_going = {
        status: 'active',
        resting: true,
        started_at: new Date(Date.now() - 42.5 * 60_000).toISOString(),
        tokens_used: 1200,
      };
      handed.keep_going = { status: 'paused', tokens_used: 0 };
    },
    { path: '/projects/p-writing' },
  );
  const [, resting, handed] = transport.conversations;
  const stopOther = vi.spyOn(controller, 'stopOther');
  vi.spyOn(controller, 'goals').mockResolvedValue({
    current_goal_id: 'goal-1',
    current_revision: '3',
  } as never);
  vi.spyOn(controller, 'reviewGoal').mockImplementation(
    async (conversation, body) =>
      ({
        conversation_id: conversation,
        operation: body.operation,
        review_id: 'review-1',
      }) as never,
  );
  const execute = vi
    .spyOn(controller, 'executeGoal')
    .mockResolvedValue({ status: 'completed' } as never);
  const chats = await screen.findByRole('region', { name: 'Chats' });
  const row = (title: string) =>
    within(chats)
      .getByRole('link', { name: new RegExp(`^${title}`) })
      .closest('li')!;

  await waitFor(() =>
    expect(within(row(resting.title)).getByText('Resting')).toBeVisible(),
  );
  expect(row(resting.title)).toHaveTextContent('42 min · 1.2K tokens');
  // A run handed back waits for the person in its chat: nothing to stop.
  expect(within(row(handed.title)).getByText('Handed back')).toBeVisible();
  expect(
    within(row(handed.title)).queryByRole('button', { name: /^Stop / }),
  ).toBeNull();

  await user.click(
    within(row(resting.title)).getByRole('button', {
      name: `Stop ${resting.title}`,
    }),
  );
  await waitFor(() => expect(execute).toHaveBeenCalledTimes(1));
  expect(execute.mock.calls[0][0]).toBe(resting.id);
  expect(execute.mock.calls[0][1].payload).toMatchObject({
    operation: 'clear',
    goal_id: 'goal-1',
    revision: '3',
    reason: 'Stopped by you.',
  });
  // No reply was being written: nothing else to stop.
  expect(stopOther).not.toHaveBeenCalled();
});

it('deletes a project keeping its chats unless asked, and Undo brings it back', async () => {
  const user = userEvent.setup();
  const { transport, nav } = await setup(
    (fixture) => {
      fixture.projectsData.push({
        ...project('p-writing', 'Writing', 1),
        instructions: 'British English.',
      });
      fixture.conversations[2].project_id = 'p-writing';
    },
    { path: '/projects/p-writing' },
  );
  const chat = transport.conversations[2];

  await user.click(
    await screen.findByRole('button', { name: 'Project actions' }),
  );
  await user.click(await screen.findByRole('menuitem', { name: 'Delete…' }));
  const dialog = await screen.findByRole('dialog', {
    name: "Delete 'Writing'?",
  });
  // What happens to the rest of it, before it is deleted.
  expect(dialog).toHaveAccessibleDescription(
    'Its instructions go with it. Its documents stay in Knowledge, and what Row-Bot learned here becomes general memory.',
  );
  expect(
    within(dialog).getByRole('radio', {
      name: /^Move the chat out and keep it/,
    }),
  ).toBeChecked();
  await user.click(
    within(dialog).getByRole('button', { name: 'Delete project' }),
  );

  expect(await screen.findByText("Deleted 'Writing'.")).toBeVisible();
  expect(transport.projectsData).toHaveLength(0);
  expect(transport.conversations).toContain(chat);
  expect(chat.project_id ?? null).toBeNull();
  await waitFor(() =>
    expect(within(nav).queryByRole('link', { name: 'Writing' })).toBeNull(),
  );

  // A notice's action: jsdom has no pointer capture for Radix's toast.
  fireEvent.click(screen.getByRole('button', { name: 'Undo the delete' }));
  expect(
    await within(nav).findByRole('link', { name: 'Writing' }),
  ).toBeVisible();
  expect(chat.project_id).toBe('p-writing');
});

it('deletes nothing of a project while one of its chats does not stop, and says so in the dialog (U194)', async () => {
  const user = userEvent.setup();
  const { transport } = await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing', 1));
      fixture.conversations[2].project_id = 'p-writing';
    },
    { path: '/projects/p-writing' },
  );
  let answer = (_: Awaited<ReturnType<typeof transport.deleteProject>>) => {};
  vi.spyOn(transport, 'deleteProject').mockImplementation(
    () => new Promise((resolve) => (answer = resolve)),
  );
  await user.click(
    await screen.findByRole('button', { name: 'Project actions' }),
  );
  await user.click(await screen.findByRole('menuitem', { name: 'Delete…' }));
  const dialog = await screen.findByRole('dialog', {
    name: "Delete 'Writing'?",
  });
  await user.click(
    within(dialog).getByRole('radio', { name: /^Delete the chat too/ }),
  );
  await user.click(
    within(dialog).getByRole('button', { name: 'Delete project' }),
  );
  expect(
    await within(dialog).findByRole('button', {
      name: 'Stopping its chats and deleting…',
    }),
  ).toBeDisabled();
  answer({ project_id: 'p-writing', deleted_chats: 0, blocked_chats: 1 });
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(
    'Nothing was deleted: 1 chat has not stopped working. Stop it, then delete again.',
  );
  expect(
    within(dialog).getByRole('button', { name: 'Delete project' }),
  ).toBeEnabled();
  expect(screen.queryByText("Deleted 'Writing'.")).toBeNull();
});

it.each([
  [
    1,
    'its chat',
    /^Move the chat out and keep it\s*Its chat stays in your chat list\.$/,
    /^Delete the chat too\s*Its chat is deleted with it\.$/,
  ],
  [
    2,
    'its 2 chats',
    /^Move the chats out and keep them\s*Its 2 chats stay in your chat list\.$/,
    /^Delete the chats too\s*Its 2 chats are deleted with it\.$/,
  ],
])(
  'deleting a project with %i of its chats asks about them in words that fit',
  async (count, whose, keep, remove) => {
    const user = userEvent.setup();
    await setup(
      (fixture) => {
        fixture.projectsData.push(project('p-writing', 'Writing', count));
        fixture.conversations
          .slice(0, count)
          .forEach((row) => (row.project_id = 'p-writing'));
      },
      { path: '/projects/p-writing' },
    );
    await user.click(
      await screen.findByRole('button', { name: 'Project actions' }),
    );
    await user.click(await screen.findByRole('menuitem', { name: 'Delete…' }));
    const choices = await screen.findByRole('group', {
      name: `What happens to ${whose}`,
    });
    expect(within(choices).getByRole('radio', { name: keep })).toBeChecked();
    expect(
      within(choices).getByRole('radio', { name: remove }),
    ).not.toBeChecked();
  },
);

it("a project page's Memory card says what stays with the project and opens its memories in Knowledge", async () => {
  await setup(
    (fixture) => {
      fixture.projectsData.push(project('p-writing', 'Writing'));
    },
    { path: '/projects/p-writing' },
  );
  const card = await screen.findByRole('region', { name: 'Memory' });
  expect(card).toHaveTextContent(
    'What Row-Bot learns from this project’s chats and documents stays with this project. Chats outside projects can still recall it.',
  );
  expect(
    within(card).getByRole('link', { name: 'See what it learned here' }),
  ).toHaveAttribute('href', '/?tab=knowledge&project=p-writing');
});
