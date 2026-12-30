import {
  act,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import {
  getConversation,
  getVideoEdits,
} from '../../../../contracts/client-platform/v1/typescript/client';
import type { ClientController } from '../../api/controller';
import { clientError } from '../../api/errors';
import { FixtureTransport } from '../../api/fixtures';
import type {
  BackgroundProcessView,
  ConversationLinkView,
  TaskSummary,
  VideoEditView,
  WaitView,
} from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { OverlayProvider } from '../../ui/overlays';
import { RuntimeContext } from '../../runtime';
import { ProcessIoContext, type ProcessIo } from './background-processes';
import { ContextLive } from './ContextLive';
import { VideoEditIoContext, type VideoEditIo } from './video-edits';

const WAIT: WaitView = {
  wait_id: 'a1b2c3d4e5f6',
  conversation_id: 'here',
  conversation_title: 'Release',
  kind: 'check',
  label: 'CI on PR 590 is green',
  how: 'checks every 2 minutes',
  until: '2026-10-28T15:00',
  status: 'waiting',
};

const SERVER: BackgroundProcessView = {
  process_id: 'p1',
  conversation_id: 'here',
  conversation_title: 'Release',
  command: 'npm run dev',
  name: 'Dev server',
  folder: '',
  kind: 'process',
  status: 'running',
  exit_code: null,
  started_at: '2026-10-28T14:00:00Z',
  ended_at: null,
  runtime_seconds: 30,
  local_urls: [],
  pid: 4242,
  stopped_by: '',
  env_names: [],
  output_size: 0,
};

const TASK = {
  id: 'task1',
  name: 'Daily digest',
  conversation_id: 'here',
  schedule: null,
  at: null,
  enabled: true,
  last_status: 'completed',
  active_run: null,
  next_run: null,
} as unknown as TaskSummary;

function Where() {
  const location = useLocation();
  return <p data-testid="at">{location.pathname + location.search}</p>;
}

const chat = (
  title: string,
  state: ConversationLinkView['state'],
  more: Partial<ConversationLinkView> = {},
): ConversationLinkView => ({
  link_id: title,
  title,
  conversation_id: title.toLowerCase().replaceAll(' ', '-'),
  state,
  proposed: false,
  started: true,
  mode: 'fresh',
  since: '2026-12-19T14:00:00+00:00',
  step: null,
  waits_on: '',
  last: '',
  ...more,
});

function setup({
  category = 'chat',
  startedFrom,
  chats = [],
  results = 0,
}: {
  category?: string;
  startedFrom?: string;
  chats?: ConversationLinkView[];
  results?: number;
} = {}) {
  const snapshot = {
    conversations: [
      {
        id: 'here',
        title: 'Release',
        category,
        started_from: startedFrom ?? null,
      },
      { id: 'parent', title: 'Planning', category: 'chat' },
    ],
  };
  const controller = {
    getSnapshot: () => snapshot,
    subscribe: () => () => undefined,
    waits: vi.fn(async () => ({ schema_version: 1, items: [WAIT] })),
    stopWait: vi.fn(async () => ({ schema_version: 1, items: [] })),
    conversationLinks: vi.fn(async () => ({
      schema_version: 1,
      items: chats,
      results,
    })),
    intent: vi.fn(async () => ({})),
    stopOther: vi.fn(async () => ({})),
    savedTasks: vi.fn(async () => ({ items: [TASK], next_cursor: null })),
  } as unknown as ClientController;
  const processes: ProcessIo = {
    load: vi.fn(async () => ({
      items: [SERVER],
      running: 1,
      limit_per_conversation: 5,
      limit_total: 20,
    })),
    output: vi.fn(),
    stop: vi.fn(async () => ({ ...SERVER, status: 'stopped' as const })),
  };
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <ProcessIoContext.Provider value={processes}>
        <MemoryRouter initialEntries={['/conversations/here']}>
          <OverlayProvider>
            <Routes>
              <Route
                path="*"
                element={
                  <>
                    <ContextLive conversationId="here" />
                    <Where />
                  </>
                }
              />
            </Routes>
          </OverlayProvider>
        </MemoryRouter>
      </ProcessIoContext.Provider>
    </RuntimeContext.Provider>,
  );
  return { controller, processes };
}

it('says what waits since Row-Bot closed, and reads it on Continue (5.5.2)', async () => {
  const { controller } = setup({ results: 2 });

  const chats = await screen.findByRole('region', { name: 'Chats' });
  expect(chats).toHaveTextContent('2 results waiting');
  await userEvent.click(
    within(chats).getByRole('button', { name: 'Continue now' }),
  );
  expect(controller.intent).toHaveBeenCalledWith(
    'here',
    'conversation.link.continue',
    {},
    '0',
  );
});

it('lists what the conversation waits for and what runs for it, each with its Stop (5.3.1)', async () => {
  const { controller, processes } = setup();

  const waiting = await screen.findByRole('region', { name: 'Waiting' });
  expect(waiting).toHaveTextContent(
    'CI on PR 590 is greenchecks every 2 minutes',
  );
  const running = await screen.findByRole('region', { name: 'Running' });
  expect(running).toHaveTextContent('Dev serverRunning');

  await userEvent.click(
    within(running).getByRole('button', { name: 'Stop Dev server' }),
  );
  expect(processes.stop).toHaveBeenCalledWith('p1');
  await waitFor(() =>
    expect(screen.queryByRole('region', { name: 'Running' })).toBeNull(),
  );

  await userEvent.click(
    within(waiting).getByRole('button', { name: 'Stop waiting' }),
  );
  expect(controller.stopWait).toHaveBeenCalledWith('a1b2c3d4e5f6', false);
  // A chat is no workflow's: its workflows are never read.
  expect(controller.savedTasks).not.toHaveBeenCalled();
});

it("shows a workflow's chat its workflow, and opens its runs", async () => {
  setup({ category: 'workflow' });

  const workflow = await screen.findByRole('region', { name: 'Workflow' });
  expect(workflow).toHaveTextContent('Daily digest');
  expect(workflow).toHaveTextContent('Last run: Completed');
  await userEvent.click(
    within(workflow).getByRole('button', { name: 'Open its runs' }),
  );
  expect(screen.getByTestId('at')).toHaveTextContent(
    '/?tab=workflows&workflow=task1',
  );
});

it('lists the chats this one runs, what each is doing, working ones first, and opens one', async () => {
  setup({
    startedFrom: 'parent',
    chats: [
      chat('Write the intro', 'done', { last: 'The intro is in intro.md.' }),
      chat('Check the links', 'working', {
        step: { tool: 'web_search', detail: '{"query":"broken links"}' },
      }),
      chat('Order the part', 'waiting', { waits_on: 'Run “npm install”?' }),
      chat('Not started yet', 'proposed', { conversation_id: null }),
    ],
  });

  const chats = await screen.findByRole('region', { name: 'Chats' });
  const rows = within(chats)
    .getAllByRole('listitem')
    .map((row) => row.textContent);
  expect(rows).toEqual([
    'PlanningStarted this one',
    expect.stringMatching(/^Check the linksWorking.*broken links/),
    'Order the partWaiting for youRun “npm install”?',
    'Write the introDoneThe intro is in intro.md.',
  ]);
  await userEvent.click(
    within(chats).getByRole('button', { name: /^Write the intro, Done/ }),
  );
  expect(screen.getByTestId('at')).toHaveTextContent(
    '/conversations/write-the-intro',
  );
});

it('says a chat waits for the code folder instead of the step that waits', async () => {
  setup({
    chats: [
      chat('Write the menu', 'working', {
        step: { tool: 'developer_write_file', detail: '{"path":"menu.html"}' },
        folder_wait: true,
      }),
    ],
  });
  const chats = await screen.findByRole('region', { name: 'Chats' });
  expect(within(chats).getByRole('listitem')).toHaveTextContent(
    /^Write the menuWorkingWaiting for the folder$/,
  );
});

it('stops a chat that is still going, and offers no Stop on one that has ended', async () => {
  const { controller } = setup({
    chats: [
      chat('Check the links', 'working'),
      chat('Write the intro', 'stopped'),
    ],
  });

  const chats = await screen.findByRole('region', { name: 'Chats' });
  expect(
    within(chats).queryByRole('button', { name: 'Stop Write the intro' }),
  ).toBeNull();
  await userEvent.click(
    within(chats).getByRole('button', { name: 'Stop Check the links' }),
  );
  expect(controller.stopOther).toHaveBeenCalledWith('check-the-links');
});

it('says a chat is stopping at once, and takes it back when the stop fails', async () => {
  const { controller } = setup({ chats: [chat('Check the links', 'working')] });
  let fail = (_cause: Error) => {};
  vi.mocked(controller.stopOther).mockReturnValueOnce(
    new Promise((_resolve, reject) => (fail = reject)),
  );
  const chats = await screen.findByRole('region', { name: 'Chats' });
  const stop = within(chats).getByRole('button', {
    name: 'Stop Check the links',
  });
  await userEvent.click(stop);
  expect(chats).toHaveTextContent('Stopping…');
  expect(stop).toBeDisabled();

  await act(async () => fail(new Error('offline')));
  expect(
    await screen.findByText(clientError(new Error('offline')).message),
  ).toBeInTheDocument();
  expect(chats).toHaveTextContent('Working');
  expect(stop).toBeEnabled();
});

it('shows a chat someone stopped elsewhere as stopping until its turn has ended', async () => {
  setup({
    chats: [{ ...chat('Check the links', 'working'), stopping: true }],
  });
  const chats = await screen.findByRole('region', { name: 'Chats' });
  expect(chats).toHaveTextContent('Stopping…');
  expect(
    within(chats).getByRole('button', { name: 'Stop Check the links' }),
  ).toBeDisabled();
});

it('keeps a long list of ended chats short until asked, and shows nothing without chats', async () => {
  setup({
    chats: Array.from({ length: 9 }, (_, n) => chat(`Part ${n}`, 'done')),
  });
  const chats = await screen.findByRole('region', { name: 'Chats' });
  expect(within(chats).getAllByRole('listitem')).toHaveLength(6);
  await userEvent.click(
    within(chats).getByRole('button', { name: 'Show all 9' }),
  );
  expect(within(chats).getAllByRole('listitem')).toHaveLength(9);

  cleanup();
  setup();
  await screen.findByRole('region', { name: 'Waiting' });
  expect(screen.queryByRole('region', { name: 'Chats' })).toBeNull();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const EDIT: VideoEditView = {
  edit_id: 'edit-1a2b3c4d',
  conversation_id: 'stayed',
  kind: 'video',
  summary: 'Trimmed and captioned',
  status: 'editing',
  progress: 0.4,
  download_received: null,
  download_total: null,
  started_at: '2026-10-28T14:00:00+00:00',
  ended_at: null,
  seconds: 12,
  duration_seconds: 42,
  output_name: 'demo-edited.mp4',
  media_ref: null,
  mime_type: null,
  size_bytes: null,
  frame_count: 0,
  stopped_by: '',
  problem: '',
  detail: '',
  ffmpeg: '',
};

/** The details panel beside the chat the person is in, reading through the real paced client. */
async function panelWithVideoEdits(edit = EDIT) {
  const conversation = await new FixtureTransport().getConversation(
    'conversation-a',
  );
  vi.useFakeTimers();
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      !url.includes('/video-edits')
        ? conversation
        : url.includes('stayed')
          ? { items: [edit], running: 1 }
          : { items: [], running: 0 },
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const edits: VideoEditIo = {
    load: (chat, signal) => getVideoEdits('', proof, chat, signal),
    stop: vi.fn(),
  };
  const snapshot = { conversations: [] };
  const controller = {
    getSnapshot: () => snapshot,
    subscribe: () => () => undefined,
    waits: async () => ({ schema_version: 1, items: [] }),
    savedTasks: async () => ({ items: [], next_cursor: null }),
    conversationLinks: async () => ({ schema_version: 1, items: [] }),
  } as unknown as ClientController;
  const panel = (chat: string) => (
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <VideoEditIoContext.Provider value={edits}>
        <MemoryRouter>
          <OverlayProvider>
            <ContextLive conversationId={chat} />
          </OverlayProvider>
        </MemoryRouter>
      </VideoEditIoContext.Provider>
    </RuntimeContext.Provider>
  );
  const shown = render(panel('first'));
  const pass = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
  return {
    fetcher,
    pass,
    show: (chat: string) => {
      shown.rerender(panel(chat));
      return getConversation('', proof, chat);
    },
    editReads: () =>
      fetcher.mock.calls.filter(([url]) => url.includes('/video-edits')),
  };
}

it.each([
  [{ progress: 0 }, 'Editing · 0%'],
  [{ progress: 0.4 }, 'Editing · 40%'],
  [{ progress: 0.99 }, 'Editing · 99%'],
  [{ progress: null }, 'Editing…'],
  [{ status: 'preparing', progress: null }, 'Getting ready…'],
  [{ status: 'saving', progress: 1 }, 'Saving the video…'],
  [{ kind: 'frames', progress: null }, 'Taking the stills…'],
  [
    {
      status: 'getting_ffmpeg',
      progress: 0.4,
      download_received: 12_000_000,
      download_total: 30_000_000,
    },
    /^Downloading · 1\d MB of \d\d MB$/,
  ],
] as [Partial<VideoEditView>, string | RegExp][])(
  'says how far a video edit is: %j',
  async (change, words) => {
    const { pass, show } = await panelWithVideoEdits({ ...EDIT, ...change });
    await show('stayed');
    await pass(1000);
    expect(screen.getByText(words)).toBeVisible();
  },
);

it('going quickly through chats spends one read a chat, so opening one never waits', async () => {
  const { fetcher, pass, show, editReads } = await panelWithVideoEdits();
  for (let index = 1; index <= 100; index++) {
    const opened = show(`passed-${index}`);
    await pass(0);
    // The chat's own read went out at once.
    expect(fetcher.mock.lastCall?.[0]).toContain(`passed-${index}`);
    expect(fetcher).toHaveBeenCalledTimes(index);
    await opened;
    await pass(300);
  }
  expect(editReads()).toHaveLength(0);
});

it('a chat that stays open shows the video edit running in it, and keeps showing it', async () => {
  const { pass, show, editReads } = await panelWithVideoEdits();
  await show('stayed');
  await pass(500);
  expect(editReads()).toHaveLength(1);
  for (let second = 0; second < 5; second++) {
    expect(screen.getByRole('region', { name: 'Running' })).toHaveTextContent(
      'Trimmed and captioned',
    );
    await pass(1000);
  }
  expect(editReads()).toHaveLength(6);
});
