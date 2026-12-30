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
import { beforeAll, beforeEach, expect, it, onTestFinished, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { learningSnapshot } from '../learning/test-data';
import Home, { loadHomeTab } from './Home';
import { setHomeDraft } from './new-chat';

const onboarding = (extra: Record<string, unknown> = {}) => ({
  schema_version: 1,
  revision: 'c'.repeat(64),
  setup_complete: true,
  starter_workflows_missing: 0,
  profile: [],
  completed_steps: ['models'],
  skipped_steps: [],
  dismissed_home_card: true,
  steps: [{ id: 'models', title: 'Models', description: 'Connect a model.' }],
  intents: [],
  ...extra,
});

const emptyGraph = {
  schema_version: 1,
  availability: 'available',
  revision: 'a'.repeat(64),
  nodes: [],
  edges: [],
  total_entities: 0,
  total_relations: 0,
  shown_entities: 0,
  shown_relations: 0,
  truncated: false,
  center_id: null,
  entity_types: [],
  sources: [],
  status_counts: { active: 0, needs_review: 0, superseded: 0, archived: 0 },
  project: '',
  saved_entities: 0,
  project_counts: {},
  left_out: 0,
};

const monitorSnapshot = {
  schema_version: 1,
  dream_revision: 'b'.repeat(64),
  extraction: {
    availability: 'available',
    last_run: null,
    interval_hours: 2,
    threads_scanned: 0,
    entities_saved: 0,
    islands_repaired: 0,
  },
  extraction_journal: [],
  extraction_journal_availability: 'missing',
  dream: {
    availability: 'available',
    enabled: true,
    window: '1:00 – 5:00',
    last_run: null,
    last_summary: null,
    recent: [],
  },
  dream_journal: [],
  dream_journal_availability: 'missing',
  logs: {
    availability: 'unavailable',
    authorized: false,
    entries: [],
    full_available: false,
  },
};

const taskPage = (items: unknown[] = []) => ({
  schema_version: 1,
  revision: 't'.repeat(64),
  items,
  total: items.length,
  next_cursor: null,
});

const mock = vi.hoisted(() => ({
  overlayOpen: vi.fn(),
  overlayNotify: vi.fn(),
  saveFile: vi.fn(),
  taskEditSessions: { open: vi.fn() },
  state: {
    status: 'ready',
    handshake: { instance_id: 'server-a', client_session_id: 'session-a' } as {
      instance_id: string;
      client_session_id: string;
      authentication_kind?: string;
    } | null,
    conversations: [] as {
      id: string;
      title: string;
      revision?: string;
      pinned?: boolean;
    }[],
  },
  controller: {
    askForConversation: vi.fn(),
    onboardingCommand: vi.fn(),
    onboarding: vi.fn(),
    knowledgeGraph: vi.fn(),
    searchHealth: vi.fn(),
    knowledgeAtAGlance: vi.fn(),
    monitorSnapshot: vi.fn(),
    notices: vi.fn(),
    attention: vi.fn(),
    savedTasks: vi.fn(),
    knowledgeEntityDetail: vi.fn(),
    knowledgeEarlierText: vi.fn(async (id: string) => ({
      schema_version: 1,
      entity_id: id,
      written_at: '',
      sentences: [] as { sentence_id: string; text: string }[],
    })),
    unaskedMemoryChanges: vi.fn(async (id: string) => ({
      schema_version: 1,
      entity_id: id,
      conversation_id: '',
      call_id: '',
      changes: [] as { change_id: string; said: string; now: string }[],
    })),
    changeKnowledgeEarlierText: vi.fn(),
    putBackMemoryChange: vi.fn(),
    savedEntities: vi.fn(),
    savedDocuments: vi.fn(),
    documentDetail: vi.fn(),
    settingsSnapshot: vi.fn(),
    wikiStatus: vi.fn(),
    reviewKnowledgeMaintenance: vi.fn(),
    executeKnowledgeMaintenance: vi.fn(),
    reviewKnowledge: vi.fn(),
    executeKnowledge: vi.fn(),
    reviewDreamRun: vi.fn(),
    executeDreamRun: vi.fn(),
    monitorLogs: vi.fn(),
    systemDiagnosis: vi.fn(),
    systemHealth: vi.fn(),
    setHourlyConnectionChecks: vi.fn(),
    insights: vi.fn(),
    waits: vi.fn(async () => ({ schema_version: 1, items: [] })),
    dictationCapability: vi.fn(async () => ({
      schema_version: 1,
      browser_dictation_available: false,
      native_capture_available: false,
      reason: 'host_unavailable',
      talk_available: false,
      realtime_available: false,
      talk_reason: 'host_unavailable',
      realtime_reason: 'host_unavailable',
    })),
    backgroundProcesses: vi.fn(),
  },
}));

vi.mock('../../runtime', () => ({
  useClientState: () => mock.state,
  // The Board reads its own pins; these tests have none.
  useOptionalRuntime: () => undefined,
  useRuntime: () => ({
    controller: mock.controller,
    platform: { writeClipboard: vi.fn() },
    taskEditSessions: mock.taskEditSessions,
  }),
}));
// The first screen is up: Buddy beside the greeting reads at once.
vi.mock('../../shell-settled', async (load) => ({
  ...(await load<typeof import('../../shell-settled')>()),
  useBackgroundReady: () => true,
}));

vi.mock('../../ui/overlays', async (load) => {
  const actual = await load<typeof import('../../ui/overlays')>();
  return {
    ...actual,
    useOverlay: () => ({ open: mock.overlayOpen, notify: mock.overlayNotify }),
  };
});

vi.mock('./save-file', async (load) => ({
  ...(await load<typeof import('./save-file')>()),
  useSaveFile: () => mock.saveFile,
}));

// Buddy's card on a phone's Home is the sidebar's own (its tests are its own).
vi.mock('../buddy/BuddySurface', async (load) => ({
  ...(await load<typeof import('../buddy/BuddySurface')>()),
  default: () => <aside aria-label="Buddy companion" />,
}));

vi.mock('../tasks/TaskLibrary', () => ({
  default: () => (
    <section aria-label="Workflow library">Workflow owner</section>
  ),
}));

function Location() {
  const location = useLocation();
  return (
    <output aria-label="Current location">
      {location.pathname}
      {location.search}
    </output>
  );
}

function show(path = '/') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Home />
      <Location />
    </MemoryRouter>,
  );
}

function chooseTab(name: string) {
  fireEvent.mouseDown(screen.getByRole('tab', { name }), {
    button: 0,
    ctrlKey: false,
  });
}

function location() {
  return screen.getByLabelText('Current location').textContent;
}

// Reading the page's own code isn't part of what a test waits for.
beforeAll(async () => {
  await import('../home/KnowledgeHome');
});

beforeEach(() => {
  setHomeDraft('');
  // Home opens Setup until a model is chosen; these tests are about Home, so
  // they open it the way "Set up later" does (the gate has its own tests).
  sessionStorage.setItem('row-bot:setup-later:v1', '1');
  // Knowledge reopens the view chosen last; each test starts afresh.
  localStorage.removeItem('row-bot.knowledge-view.v1');
  mock.overlayOpen.mockReset();
  mock.overlayNotify.mockReset();
  mock.taskEditSessions.open.mockReset();
  for (const fn of Object.values(mock.controller)) fn.mockReset();
  mock.controller.onboarding.mockResolvedValue(onboarding());
  mock.controller.knowledgeGraph.mockResolvedValue(emptyGraph);
  mock.controller.savedEntities.mockResolvedValue({
    availability: 'missing',
    total: 0,
  });
  mock.controller.savedDocuments.mockResolvedValue({
    availability: 'missing',
    total: 0,
  });
  mock.controller.searchHealth.mockResolvedValue(undefined);
  mock.controller.knowledgeAtAGlance.mockResolvedValue(undefined);
  mock.controller.monitorSnapshot.mockResolvedValue(monitorSnapshot);
  mock.controller.notices.mockResolvedValue({
    server_epoch: 'epoch',
    latest: 0,
    notices: [],
    startup_warnings: [],
  });
  mock.controller.attention.mockResolvedValue({
    schema_version: 1,
    problems: [],
    update: null,
  });
  mock.controller.savedTasks.mockResolvedValue(taskPage());
  mock.controller.insights.mockResolvedValue({
    schema_version: 1,
    revision: 'i',
    curator_report: null,
    items: [],
  });
  mock.controller.monitorLogs.mockResolvedValue(monitorSnapshot.logs);
  mock.controller.systemHealth.mockResolvedValue({
    schema_version: 1,
    hourly_network_checks: true,
    checks: [],
  });
  mock.state.status = 'ready';
  mock.state.handshake = {
    instance_id: 'server-a',
    client_session_id: 'session-a',
  };
  mock.state.conversations = [];
  mock.controller.backgroundProcesses.mockResolvedValue({
    items: [],
    running: 0,
    limit_per_conversation: 5,
    limit_total: 20,
  });
});

it('opens on Overview with the five Home capability tabs and no pane-backed resources', async () => {
  show();
  expect(
    await screen.findByRole('tablist', { name: 'Home capabilities' }),
  ).toBeVisible();
  expect(screen.getAllByRole('tab').map((tab) => tab.textContent)).toEqual([
    'Overview',
    'Workflows',
    'Knowledge',
    'Monitor',
    'Insights',
  ]);
  expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(
    await screen.findByRole('heading', { level: 2, name: /^Good / }),
  ).toBeVisible();
  expect(screen.queryByRole('region', { name: 'Workflow library' })).toBeNull();
  expect(screen.queryByRole('tab', { name: 'Designer' })).toBeNull();
  expect(screen.queryByRole('tab', { name: 'Developer' })).toBeNull();
  expect(
    screen.queryByRole('button', { name: /Search all conversations/ }),
  ).toBeNull();
  expect(location()).toBe('/');
  await waitFor(() =>
    expect(mock.controller.savedTasks).toHaveBeenCalledTimes(1),
  );
});

it('keeps the old welcome, examples, and connection chrome out of Overview while continuing recent threads', async () => {
  mock.state.conversations = [
    { id: 'chat-a', title: 'Design review', revision: 'r', pinned: false },
  ];
  show();
  expect(screen.queryByRole('region', { name: 'Start working' })).toBeNull();
  expect(
    screen.queryByRole('region', { name: 'Recent conversations' }),
  ).toBeNull();
  expect(
    screen.queryByRole('region', { name: 'Start with an example' }),
  ).toBeNull();
  expect(screen.queryByText('Connected · local workspace')).toBeNull();
  const recent = screen.getByRole('list', { name: 'Recent' });
  fireEvent.click(
    within(recent).getByRole('button', { name: 'Open Design review' }),
  );
  expect(mock.controller.askForConversation).toHaveBeenCalledWith('chat-a');
  expect(location()).toBe('/conversations/chat-a');
  await waitFor(() =>
    expect(mock.controller.savedTasks).toHaveBeenCalledTimes(1),
  );
});

it('never offers to continue a chat that was started and left empty', async () => {
  mock.state.conversations = [
    { id: 'chat-a', title: 'Design review', revision: 'r', pinned: false },
    {
      id: 'chat-empty',
      title: 'New conversation',
      revision: '0',
      pinned: false,
    },
  ];
  show();
  expect(
    within(screen.getByRole('list', { name: 'Recent' })).getByRole('button', {
      name: 'Open Design review',
    }),
  ).toBeInTheDocument();
  expect(screen.queryByText(/New conversation/)).toBeNull();
  await waitFor(() =>
    expect(mock.controller.savedTasks).toHaveBeenCalledTimes(1),
  );
});

it('uses the explicit one-shot workflow deep-link intent without persistent last-tab state', async () => {
  await loadHomeTab('workflows');
  const { unmount } = show('/?tab=workflows');
  expect(screen.getByRole('tab', { name: 'Workflows' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(
    screen.getByRole('region', { name: 'Workflow library' }),
  ).toBeVisible();
  // The Workflows tab owns its own reads.
  expect(mock.controller.savedTasks).not.toHaveBeenCalled();
  unmount();
  show('/?tab=WORKFLOWS');
  expect(screen.getByRole('tab', { name: 'Workflows' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
});

it('falls back to Overview for an unknown tab', () => {
  show('/?tab=designer');
  expect(screen.getByRole('tab', { name: 'Overview' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
});

it('opens a workflow from Overview with a one-shot workflow intent', async () => {
  mock.controller.savedTasks.mockResolvedValue(
    taskPage([
      {
        id: 'task-7',
        name: 'Morning digest',
        description: '',
        icon: '',
        enabled: true,
        notify_only: false,
        step_count: 1,
        schedule: 'daily:08:00',
        at: null,
        last_run: null,
        last_status: 'failed',
        conversation_id: null,
        next_run: '2099-01-01T08:00:00',
      },
    ]),
  );
  // Its failed run is one of the things that need you (B383).
  mock.controller.attention.mockResolvedValue({
    schema_version: 1,
    problems: [
      {
        id: 'workflow:task-7',
        title: 'Morning digest failed',
        detail: 'Run it again, or open it to see why.',
        place: 'workflows',
        fix: {
          kind: 'open',
          href: '/?tab=workflows&workflow=task-7',
          target: null,
          name: 'Morning digest',
        },
      },
    ],
    update: null,
  });
  show();
  fireEvent.click(
    await screen.findByRole('button', { name: 'Open Morning digest failed' }),
  );
  expect(location()).toBe('/?tab=workflows&workflow=task-7');
  expect(screen.getByRole('tab', { name: 'Workflows' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  chooseTab('Overview');
  expect(location()).toBe('/?tab=overview');
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Open Workflows: Morning digest',
    }),
  );
  expect(location()).toBe('/?tab=workflows&workflow=task-7');
});

it('starts a new chat from Overview through the shell’s New chat owner', async () => {
  const onAsk = vi.fn();
  render(
    <MemoryRouter>
      <Home onAsk={onAsk} asking={false} />
    </MemoryRouter>,
  );
  fireEvent.change(
    await screen.findByRole('textbox', { name: 'Ask Row-Bot' }),
    { target: { value: 'Plan my week' } },
  );
  fireEvent.click(screen.getByRole('button', { name: 'Start chat' }));
  expect(onAsk).toHaveBeenCalledWith('Plan my week');
  // Overview itself never creates a conversation.
  expect(mock.controller.askForConversation).not.toHaveBeenCalled();
});

it('opens New design and New code folder setup, and a new workflow’s editor', async () => {
  const onPanel = vi.fn();
  render(
    <MemoryRouter>
      <Home onPanel={onPanel} />
      <Location />
    </MemoryRouter>,
  );
  const quick = await screen.findByRole('group', { name: 'Quick starts' });
  fireEvent.click(within(quick).getByRole('button', { name: 'New design' }));
  expect(mock.overlayOpen).toHaveBeenLastCalledWith(
    expect.objectContaining({ title: 'New design' }),
  );
  fireEvent.click(
    within(quick).getByRole('button', { name: 'New code folder' }),
  );
  expect(mock.overlayOpen).toHaveBeenLastCalledWith(
    expect.objectContaining({ title: 'New code folder' }),
  );
  fireEvent.click(within(quick).getByRole('button', { name: 'New workflow' }));
  expect(mock.taskEditSessions.open).toHaveBeenCalledWith('task');
  expect(location()).toBe('/?tab=workflows');
});

it('reads what needs you for Overview on any signed-in device', async () => {
  // A paired phone or a browser on another computer: the owner's full authority.
  mock.state.handshake = {
    instance_id: 'server-b',
    client_session_id: 'session-b',
    authentication_kind: 'session',
  };
  show();
  await waitFor(() => expect(mock.controller.attention).toHaveBeenCalled());
});

it('reads what needs you once for Overview and Monitor together', async () => {
  show();
  await waitFor(() =>
    expect(mock.controller.monitorSnapshot).toHaveBeenCalledTimes(1),
  );
  await waitFor(() => expect(mock.controller.attention).toHaveBeenCalled());
  chooseTab('Monitor');
  await screen.findByRole('tab', { name: 'Monitor', selected: true });
  expect(mock.controller.attention).toHaveBeenCalledTimes(1);
});

it('checks Dream Cycle from one click and opens the irreversible-change confirmation', async () => {
  mock.controller.reviewDreamRun.mockResolvedValueOnce({
    review_id: 'dream-review',
    snapshot_revision: 'b'.repeat(64),
    action_digest: 'd'.repeat(64),
  });
  show();
  chooseTab('Knowledge');
  // Dream Cycle lives in Knowledge › Activity.
  fireEvent.click(await screen.findByRole('radio', { name: 'Activity' }));
  fireEvent.click(
    await screen.findByRole('button', { name: 'Run Dream Cycle' }),
  );
  expect(mock.controller.reviewDreamRun).toHaveBeenCalledWith({
    snapshot_revision: 'b'.repeat(64),
  });
  await waitFor(() =>
    expect(mock.overlayOpen).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'Run Dream Cycle now?',
        confirmLabel: 'Run Dream Cycle',
      }),
    ),
  );
  expect(screen.getByRole('button', { name: 'Run Dream Cycle' })).toBeEnabled();
  expect(mock.controller.executeDreamRun).not.toHaveBeenCalled();
});

it('says in Knowledge’s header what stops search, with the setting that fixes it (A2)', async () => {
  mock.controller.searchHealth.mockResolvedValue({
    schema_version: 1,
    state: 'needs_model',
    line: 'Search needs its model (671 MB).',
    detail: 'Memories are still saved and found by their words.',
    percent: null,
    action: {
      kind: 'download',
      label: 'Download',
      href: '/settings/models#search-model-files',
    },
  });
  show('/?tab=knowledge');
  expect(
    await screen.findByText('Search needs its model (671 MB).'),
  ).toBeVisible();
  expect(screen.getByRole('link', { name: 'Download' })).toHaveAttribute(
    'href',
    '/settings/models#search-model-files',
  );
});

it('runs the reviewed Dream Cycle only on confirmation and then re-reads knowledge and monitor', async () => {
  mock.controller.reviewDreamRun.mockResolvedValueOnce({
    review_id: 'dream-review',
    snapshot_revision: 'b'.repeat(64),
    action_digest: 'd'.repeat(64),
  });
  mock.controller.executeDreamRun.mockResolvedValueOnce({
    status: 'completed',
    summary: 'Merged 2 duplicates.',
  });
  show('/?tab=knowledge&view=activity');
  fireEvent.click(
    await screen.findByRole('button', { name: 'Run Dream Cycle' }),
  );
  await waitFor(() => expect(mock.overlayOpen).toHaveBeenCalledTimes(1));
  expect(mock.controller.knowledgeGraph).toHaveBeenCalledTimes(1);
  expect(mock.controller.monitorSnapshot).toHaveBeenCalledTimes(1);
  const { onConfirm } = mock.overlayOpen.mock.calls[0][0] as {
    onConfirm: () => void;
  };
  await act(async () => onConfirm());
  expect(mock.controller.executeDreamRun).toHaveBeenCalledTimes(1);
  expect(mock.controller.executeDreamRun).toHaveBeenCalledWith(
    expect.objectContaining({
      client_session_id: 'session-a',
      type: 'dream.run',
      payload: {
        snapshot_revision: 'b'.repeat(64),
        action_digest: 'd'.repeat(64),
        review_id: 'dream-review',
      },
    }),
  );
  await waitFor(() =>
    expect(mock.controller.knowledgeGraph).toHaveBeenCalledTimes(2),
  );
  await waitFor(() =>
    expect(mock.controller.monitorSnapshot).toHaveBeenCalledTimes(2),
  );
  expect(mock.controller.executeDreamRun).toHaveBeenCalledTimes(1);
  expect(mock.controller.reviewDreamRun).toHaveBeenCalledTimes(1);
});

// Suspected product bug: Home.tsx's monitor refresh (triggered by the Dream
// completion itself) resets any non-running Dream state to idle, erasing the
// "completed with errors" alert and the "Retry Dream" label as soon as the
// refreshed snapshot arrives. Flip to `it` once the outcome survives.
it('keeps a Dream Cycle outcome visible after the refresh it triggers', async () => {
  mock.controller.reviewDreamRun.mockResolvedValueOnce({
    review_id: 'dream-review',
    snapshot_revision: 'b'.repeat(64),
    action_digest: 'd'.repeat(64),
  });
  mock.controller.executeDreamRun.mockResolvedValueOnce({
    status: 'failed',
    summary: '',
  });
  show('/?tab=knowledge&view=activity');
  fireEvent.click(
    await screen.findByRole('button', { name: 'Run Dream Cycle' }),
  );
  await waitFor(() => expect(mock.overlayOpen).toHaveBeenCalledTimes(1));
  const { onConfirm } = mock.overlayOpen.mock.calls[0][0] as {
    onConfirm: () => void;
  };
  await act(async () => onConfirm());
  await waitFor(() =>
    expect(mock.controller.monitorSnapshot).toHaveBeenCalledTimes(2),
  );
  await act(async () => {});
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Dream Cycle completed with errors.',
  );
  expect(screen.getByRole('button', { name: 'Retry Dream' })).toBeEnabled();
});

it('exports memories once at a time and says when it could not', async () => {
  let finish = (_result: unknown) => {};
  mock.saveFile.mockImplementation(
    () => new Promise((resolve) => (finish = resolve)),
  );
  show();
  chooseTab('Knowledge');
  const choose = async () => {
    fireEvent.pointerDown(
      await screen.findByRole('button', { name: 'More Knowledge actions' }),
      { button: 0, ctrlKey: false },
    );
    fireEvent.click(
      await screen.findByRole('menuitem', { name: /^Export memories/ }),
    );
  };
  await choose();
  await choose();
  expect(mock.saveFile).toHaveBeenCalledExactlyOnceWith({
    kind: 'memory_export',
    scope: '',
  });
  await act(async () =>
    finish({ status: 'unavailable', reason: 'knowledge_unavailable' }),
  );
  expect(mock.overlayNotify).toHaveBeenCalledExactlyOnceWith(
    "Memory couldn't be read. Try again.",
    'warning',
  );
  await choose();
  expect(mock.saveFile).toHaveBeenCalledTimes(2);
});

it('keeps Knowledge and Monitor as passive, truthful boundaries', async () => {
  show();
  chooseTab('Knowledge');
  expect(screen.getByRole('region', { name: 'Knowledge' })).toBeVisible();
  chooseTab('Monitor');
  expect(screen.getByRole('region', { name: 'System Monitor' })).toBeVisible();
  await waitFor(() =>
    expect(mock.controller.monitorSnapshot).toHaveBeenCalled(),
  );
  // Monitor reads the checks the server keeps; it never runs them itself.
  await waitFor(() => expect(mock.controller.systemHealth).toHaveBeenCalled());
  expect(mock.controller.reviewDreamRun).not.toHaveBeenCalled();
  expect(mock.controller.executeDreamRun).not.toHaveBeenCalled();
  expect(mock.controller.systemDiagnosis).not.toHaveBeenCalled();
  expect(mock.controller.onboardingCommand).not.toHaveBeenCalled();
});

it('reuses monitor, knowledge, and workflow reads across tab switches for 20 seconds', async () => {
  let clock = 1_000_000;
  vi.spyOn(Date, 'now').mockImplementation(() => clock);
  // Knowledge reads the map; Overview reads no memories.
  const graphReads = (limit: number) =>
    mock.controller.knowledgeGraph.mock.calls.filter(
      ([value]) => value === limit,
    ).length;
  show();
  await waitFor(() =>
    expect(mock.controller.monitorSnapshot).toHaveBeenCalledTimes(1),
  );
  await waitFor(() =>
    expect(mock.controller.savedTasks).toHaveBeenCalledTimes(1),
  );
  chooseTab('Knowledge');
  await waitFor(() => expect(graphReads(2000)).toBe(1));
  expect(mock.controller.knowledgeGraph).toHaveBeenCalledWith(
    2000,
    expect.any(AbortSignal),
    '',
  );
  await screen.findByRole('radio', { name: 'Activity' });
  chooseTab('Monitor');
  await screen.findByRole('region', { name: 'System Monitor' });
  chooseTab('Overview');
  chooseTab('Knowledge');
  await screen.findByRole('radio', { name: 'Activity' });
  expect(mock.controller.monitorSnapshot).toHaveBeenCalledTimes(1);
  expect(graphReads(2000)).toBe(1);
  expect(mock.controller.knowledgeGraph).toHaveBeenCalledTimes(1);
  expect(mock.controller.savedTasks).toHaveBeenCalledTimes(1);

  clock += 20_001;
  chooseTab('Overview');
  await waitFor(() =>
    expect(mock.controller.monitorSnapshot).toHaveBeenCalledTimes(2),
  );
  await waitFor(() =>
    expect(mock.controller.savedTasks).toHaveBeenCalledTimes(2),
  );
  chooseTab('Knowledge');
  await waitFor(() => expect(graphReads(2000)).toBe(2));
});

it('does not cache a failed workflow read', async () => {
  mock.controller.savedTasks
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValue(taskPage());
  show();
  expect(
    await screen.findByText(/^Couldn’t read workflows just now\./),
  ).toBeVisible();
  chooseTab('Monitor');
  await waitFor(() =>
    expect(mock.controller.savedTasks).toHaveBeenCalledTimes(2),
  );
});

it('reads a bounded knowledge graph and raises the limit only when Show all is chosen', async () => {
  const node = (id: string) => ({
    id,
    revision: `r-${id}`,
    subject: `Memory ${id}`,
    description: '',
    entity_type: 'fact',
    source: 'manual',
    updated_at: '2026-09-25T10:00:00',
    relation_count: 0,
    orphan: true,
    is_user: false,
    status: 'active',
    tier: 'semantic',
  });
  mock.controller.knowledgeGraph
    .mockResolvedValueOnce({
      ...emptyGraph,
      nodes: [node('a'), node('b')],
      total_entities: 3,
      saved_entities: 3,
      shown_entities: 2,
      truncated: true,
      entity_types: ['fact'],
      sources: ['manual'],
    })
    .mockResolvedValueOnce({
      ...emptyGraph,
      revision: 'e'.repeat(64),
      nodes: [node('a'), node('b'), node('c')],
      total_entities: 3,
      saved_entities: 3,
      shown_entities: 3,
      truncated: false,
      entity_types: ['fact'],
      sources: ['manual'],
    });
  show('/?tab=knowledge');
  const stats = await screen.findByLabelText('Knowledge statistics');
  expect(mock.controller.knowledgeGraph).toHaveBeenCalledTimes(1);
  // Up to 2,000 memories open at once; Show all asks for up to 5,000 (B251).
  expect(mock.controller.knowledgeGraph).toHaveBeenLastCalledWith(
    2000,
    expect.any(AbortSignal),
    '',
  );
  fireEvent.click(
    within(stats).getByRole('button', { name: 'Show all memories' }),
  );
  await waitFor(() =>
    expect(mock.controller.knowledgeGraph).toHaveBeenCalledTimes(2),
  );
  expect(mock.controller.knowledgeGraph).toHaveBeenLastCalledWith(
    5000,
    expect.any(AbortSignal),
    '',
  );
  await waitFor(() =>
    expect(screen.getByLabelText('Knowledge statistics')).not.toHaveTextContent(
      'Showing',
    ),
  );
  expect(
    screen.queryByRole('button', { name: 'Show all memories' }),
  ).toBeNull();
});

it('reads one project’s memories on their own only while not every memory is loaded', async () => {
  const cut = (id: string) => ({
    ...graphOf([id]),
    total_entities: 3,
    saved_entities: 3,
    truncated: true,
    project_counts: { p1: 1 },
  });
  mock.controller.knowledgeGraph.mockImplementation(
    async (_limit: number, _signal: AbortSignal, project: string) =>
      project
        ? { ...cut('c'), project, total_entities: 1, truncated: false }
        : cut('a'),
  );
  const { unmount } = show('/?tab=knowledge&project=general&view=list');
  expect(await screen.findByRole('button', { name: 'Memory c' })).toBeVisible();
  // A link's project is read at once, not everything first.
  expect(
    mock.controller.knowledgeGraph.mock.calls.map((call) => call[2]),
  ).toEqual(['general']);
  const scope = screen.getByRole('combobox', { name: 'Scope' });
  fireEvent.change(scope, { target: { value: '' } });
  expect(await screen.findByRole('button', { name: 'Memory a' })).toBeVisible();
  fireEvent.change(scope, { target: { value: 'general' } });
  await waitFor(() =>
    expect(
      mock.controller.knowledgeGraph.mock.calls.map((call) => call[2]),
    ).toEqual(['general', '', 'general']),
  );
  unmount();

  // Every memory fits: a scope only hides some, with nothing to read.
  mock.controller.knowledgeGraph.mockReset();
  mock.controller.knowledgeGraph.mockResolvedValue({
    ...graphOf(['a', 'b']),
    project_counts: { p1: 1 },
  });
  show('/?tab=knowledge&view=list');
  expect(await screen.findByRole('button', { name: 'Memory a' })).toBeVisible();
  fireEvent.change(screen.getByRole('combobox', { name: 'Scope' }), {
    target: { value: 'p1' },
  });
  expect(await screen.findByText(/^Nothing learned in/)).toBeVisible();
  expect(mock.controller.knowledgeGraph).toHaveBeenCalledTimes(1);
});

function memoryNode(id: string) {
  return {
    id,
    revision: `r-${id}`,
    subject: `Memory ${id}`,
    description: '',
    entity_type: 'fact',
    source: 'manual',
    updated_at: '2026-09-25T10:00:00',
    relation_count: 0,
    orphan: true,
    is_user: false,
    status: 'active',
    tier: 'semantic',
  };
}

function graphOf(ids: string[]) {
  return {
    ...emptyGraph,
    nodes: ids.map(memoryNode),
    total_entities: ids.length,
    saved_entities: ids.length,
    shown_entities: ids.length,
    entity_types: ['fact'],
    sources: ['manual'],
    status_counts: { ...emptyGraph.status_counts, active: ids.length },
  };
}

// B264: bulk deletion moved from Settings › Memory to Knowledge; it keeps the
// reviewed maintenance command, bound to the catalog and each revision.
it('deletes ticked memories in one reviewed bulk deletion at their current revisions', async () => {
  mock.controller.knowledgeGraph.mockResolvedValue(graphOf(['a', 'b', 'c']));
  mock.controller.savedEntities.mockResolvedValue({ revision: 'c'.repeat(64) });
  mock.controller.knowledgeEntityDetail.mockImplementation(
    async (id: string) => ({ id, revision: id.repeat(64) }),
  );
  const targets = [
    { entity_id: 'a', revision: 'a'.repeat(64) },
    { entity_id: 'b', revision: 'b'.repeat(64) },
  ];
  mock.controller.reviewKnowledgeMaintenance.mockResolvedValue({
    action: 'knowledge.delete.bulk',
    catalog_revision: 'c'.repeat(64),
    targets,
    action_digest: 'd'.repeat(64),
    review_id: 'review-bulk',
  });
  mock.controller.executeKnowledgeMaintenance.mockResolvedValue({
    status: 'completed',
  });
  show('/?tab=knowledge');
  fireEvent.click(await screen.findByRole('radio', { name: 'List' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Memory a' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Memory b' }));
  fireEvent.click(
    screen.getByRole('button', { name: 'Delete selected memories' }),
  );
  await waitFor(() => expect(mock.overlayOpen).toHaveBeenCalledTimes(1));
  expect(mock.controller.reviewKnowledgeMaintenance).toHaveBeenCalledWith({
    action: 'knowledge.delete.bulk',
    catalog_revision: 'c'.repeat(64),
    targets,
  });
  const dialog = mock.overlayOpen.mock.calls[0][0] as {
    title: string;
    confirmLabel: string;
    onConfirm: () => void;
  };
  expect(dialog.title).toBe('Delete 2 memories?');
  expect(dialog.confirmLabel).toBe('Delete 2 memories');
  // Nothing is deleted before the confirmation.
  expect(mock.controller.executeKnowledgeMaintenance).not.toHaveBeenCalled();
  await act(async () => dialog.onConfirm());
  expect(mock.controller.executeKnowledgeMaintenance).toHaveBeenCalledWith(
    expect.objectContaining({
      type: 'knowledge.delete.bulk',
      payload: {
        catalog_revision: 'c'.repeat(64),
        targets,
        action_digest: 'd'.repeat(64),
        review_id: 'review-bulk',
      },
    }),
  );
  expect(mock.overlayNotify).toHaveBeenCalledWith('2 memories deleted.');
  await waitFor(() =>
    expect(mock.controller.knowledgeGraph).toHaveBeenCalledTimes(2),
  );
});

it('puts back what an update changed unasked, then re-reads the map', async () => {
  const change = { change_id: 'c'.repeat(32), said: 'Lives in Leeds', now: '' };
  mock.controller.knowledgeGraph.mockResolvedValue(graphOf(['a']));
  mock.controller.knowledgeEntityDetail.mockResolvedValue({
    id: 'a',
    revision: 'a'.repeat(64),
    subject: 'Memory a',
    status: 'active',
  });
  mock.controller.unaskedMemoryChanges.mockResolvedValueOnce({
    schema_version: 1,
    entity_id: 'a',
    conversation_id: 'chat-a',
    call_id: 'call-a',
    changes: [change],
  });
  mock.controller.putBackMemoryChange.mockResolvedValue({
    status: 'put_back',
    message: 'Put back.',
  });
  show('/?tab=knowledge');
  fireEvent.click(await screen.findByRole('button', { name: 'Memory a' }));
  const inspector = await screen.findByRole('dialog', { name: 'Memory a' });
  fireEvent.click(
    await within(inspector).findByRole('button', {
      name: 'Keep it too: Lives in Leeds',
    }),
  );
  await waitFor(() =>
    expect(mock.controller.putBackMemoryChange).toHaveBeenCalledWith('a', {
      action: 'put_back',
      change_id: change.change_id,
    }),
  );
  await waitFor(() =>
    expect(mock.controller.knowledgeGraph).toHaveBeenCalledTimes(2),
  );
});

it('adds back what an earlier version of a memory said, then re-reads the map', async () => {
  const sentence = { sentence_id: 'e'.repeat(32), text: 'Plays the cello.' };
  mock.controller.knowledgeGraph.mockResolvedValue(graphOf(['a']));
  mock.controller.knowledgeEntityDetail.mockResolvedValue({
    id: 'a',
    revision: 'a'.repeat(64),
    subject: 'Memory a',
    status: 'active',
  });
  mock.controller.knowledgeEarlierText.mockResolvedValueOnce({
    schema_version: 1,
    entity_id: 'a',
    written_at: '2024-12-03T09:00:00',
    sentences: [sentence],
  });
  mock.controller.changeKnowledgeEarlierText.mockResolvedValue({
    status: 'added',
    message: 'Added back.',
  });
  show('/?tab=knowledge');
  fireEvent.click(await screen.findByRole('button', { name: 'Memory a' }));
  const inspector = await screen.findByRole('dialog', { name: 'Memory a' });
  fireEvent.click(
    await within(inspector).findByRole('button', { name: 'See it' }),
  );
  fireEvent.click(
    within(inspector).getByRole('checkbox', { name: 'Plays the cello.' }),
  );
  fireEvent.click(
    within(inspector).getByRole('button', { name: 'Add to this memory' }),
  );
  await waitFor(() =>
    expect(mock.controller.changeKnowledgeEarlierText).toHaveBeenCalledWith(
      'a',
      { action: 'add', sentence_ids: [sentence.sentence_id] },
    ),
  );
  await waitFor(() =>
    expect(mock.controller.knowledgeGraph).toHaveBeenCalledTimes(2),
  );
});

it('archives a memory through the reviewed knowledge command, then re-reads the map', async () => {
  mock.controller.knowledgeGraph.mockResolvedValue(graphOf(['a']));
  mock.controller.knowledgeEntityDetail.mockResolvedValue({
    id: 'a',
    revision: 'a'.repeat(64),
    subject: 'Memory a',
    status: 'active',
    can_archive: true,
  });
  mock.controller.reviewKnowledge.mockResolvedValue({
    revision: 'f'.repeat(64),
    review_id: 'review-archive',
  });
  mock.controller.executeKnowledge
    .mockResolvedValueOnce({ status: 'completed' })
    .mockResolvedValueOnce({ status: 'rejected', code: 'knowledge_changed' });
  show('/?tab=knowledge');
  fireEvent.click(await screen.findByRole('button', { name: 'Memory a' }));
  const inspector = await screen.findByRole('dialog', { name: 'Memory a' });
  fireEvent.click(
    await within(inspector).findByRole('button', { name: 'Archive memory' }),
  );
  await waitFor(() =>
    expect(mock.overlayNotify).toHaveBeenCalledWith('Memory a archived.'),
  );
  expect(mock.controller.reviewKnowledge).toHaveBeenCalledWith(
    'knowledge.archive',
    { entity_id: 'a', revision: 'a'.repeat(64) },
  );
  expect(mock.controller.executeKnowledge).toHaveBeenCalledWith(
    expect.objectContaining({
      type: 'knowledge.archive',
      payload: {
        entity_id: 'a',
        revision: 'f'.repeat(64),
        review_id: 'review-archive',
      },
    }),
  );
  await waitFor(() =>
    expect(mock.controller.knowledgeGraph).toHaveBeenCalledTimes(2),
  );

  // A change the server turns down is said and nothing is re-read.
  fireEvent.click(
    await within(
      await screen.findByRole('dialog', { name: 'Memory a' }),
    ).findByRole('button', { name: 'Archive memory' }),
  );
  await waitFor(() =>
    expect(mock.overlayNotify).toHaveBeenLastCalledWith(
      expect.any(String),
      'danger',
    ),
  );
  expect(mock.controller.knowledgeGraph).toHaveBeenCalledTimes(2);
});

// Suspected product bug: Home.tsx passes loadLogs as a new inline function on
// every render and MonitorHome's log console re-reads whenever it changes, so
// any Home re-render (for example a conversation update) aborts the current
// log read, sends another monitorLogs request and restarts the follow timer.
it('does not re-read the full log when Home re-renders', async () => {
  const logs = {
    availability: 'available',
    authorized: true,
    entries: [],
    full_available: true,
  };
  mock.controller.monitorSnapshot.mockResolvedValue({
    ...monitorSnapshot,
    logs,
  });
  mock.controller.monitorLogs.mockResolvedValue(logs);
  const tree = () => (
    <MemoryRouter initialEntries={['/?tab=monitor']}>
      <Home />
    </MemoryRouter>
  );
  const { rerender } = render(tree());
  await waitFor(() =>
    expect(mock.controller.monitorLogs).toHaveBeenCalledTimes(1),
  );
  rerender(tree());
  rerender(tree());
  await act(async () => {});
  expect(mock.controller.monitorLogs).toHaveBeenCalledTimes(1);
});

it('reports reconnecting state without exposing client identity', () => {
  mock.state.status = 'reconnecting';
  mock.state.handshake = null;
  show();
  expect(screen.getByText('Connecting to your workspace…')).toHaveAttribute(
    'role',
    'status',
  );
  expect(mock.controller.onboarding).not.toHaveBeenCalled();
  expect(mock.controller.monitorSnapshot).not.toHaveBeenCalled();
  expect(document.body.textContent).not.toContain('server-a');
  expect(document.body.textContent).not.toContain('session-a');
});

// Suspected product bug: Home.tsx's shared loadTasks is not gated on the
// connection identity like the onboarding, monitor and knowledge reads, so
// Overview calls savedTasks while still connecting and can show a
// "Workflows could not be read" error under the connecting status.
it('does not read workflows before the workspace is connected', () => {
  mock.state.status = 'reconnecting';
  mock.state.handshake = null;
  show();
  expect(mock.controller.savedTasks).not.toHaveBeenCalled();
});

it('asks to connect when the workspace is disconnected', () => {
  mock.state.status = 'disconnected';
  mock.state.handshake = null;
  show();
  expect(screen.getByText('Connect to open your workflows.')).toHaveAttribute(
    'role',
    'status',
  );
});

it('opens Setup instead of Home until a model is chosen (decision 10)', async () => {
  mock.state.handshake = {
    instance_id: 'server-a',
    client_session_id: 'first-opening',
  };
  sessionStorage.removeItem('row-bot:setup-later:v1');
  mock.controller.onboarding.mockResolvedValueOnce(
    onboarding({
      setup_complete: false,
      needs_model: true,
      completed_steps: [],
      dismissed_home_card: false,
      steps: [],
    }),
  );
  show();
  await waitFor(() => expect(location()).toBe('/setup'));
  expect(
    screen.queryByRole('tablist', { name: 'Home capabilities' }),
  ).toBeNull();
  expect(mock.controller.onboardingCommand).not.toHaveBeenCalled();
});

it('draws at once when the person comes back, and still opens Setup if the model is gone', async () => {
  sessionStorage.removeItem('row-bot:setup-later:v1');
  show();
  await screen.findByRole('tablist', { name: 'Home capabilities' });
  cleanup();
  let answer!: (value: ReturnType<typeof onboarding>) => void;
  mock.controller.onboarding.mockReturnValueOnce(
    new Promise((resolve) => (answer = resolve)),
  );
  show();
  expect(
    screen.getByRole('tablist', { name: 'Home capabilities' }),
  ).toBeVisible();
  const gone = onboarding({ setup_complete: false, needs_model: true });
  await act(async () => answer(gone));
  expect(location()).toBe('/setup');
  cleanup();
  // Not taken for set up from before: Home waits for the answer again.
  mock.controller.onboarding.mockReturnValueOnce(new Promise(() => undefined));
  show();
  expect(
    screen.queryByRole('tablist', { name: 'Home capabilities' }),
  ).toBeNull();
});

it('never traps a deep link or "Set up later" in Setup', async () => {
  mock.controller.onboarding.mockResolvedValue(
    onboarding({
      setup_complete: false,
      needs_model: true,
      completed_steps: [],
      dismissed_home_card: false,
      steps: [],
    }),
  );
  sessionStorage.removeItem('row-bot:setup-later:v1');
  show('/?tab=workflows');
  expect(await screen.findByRole('tab', { name: 'Workflows' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(location()).toBe('/?tab=workflows');
  cleanup();
  sessionStorage.setItem('row-bot:setup-later:v1', '1');
  try {
    show();
    const region = await screen.findByRole('region', {
      name: 'Continue setup',
    });
    expect(location()).toBe('/');
    expect(
      within(region).getByRole('link', { name: 'Choose a model' }),
    ).toHaveAttribute('href', '/setup');
    expect(
      within(region).queryByRole('button', { name: 'Hide setup reminder' }),
    ).toBeNull();
    // The reminder lives in Overview, not above the tabs.
    chooseTab('Workflows');
    expect(screen.queryByRole('region', { name: 'Continue setup' })).toBeNull();
  } finally {
    sessionStorage.removeItem('row-bot:setup-later:v1');
  }
});

it('remembers "Set up later" in a new window, for this Row-Bot only and until it has a model', async () => {
  const without = onboarding({ setup_complete: false, needs_model: true });
  sessionStorage.removeItem('row-bot:setup-later:v1');
  localStorage.setItem('row-bot:setup-later:v1', 'server-a');
  try {
    mock.controller.onboarding.mockResolvedValue(without);
    show();
    await screen.findByRole('region', { name: 'Continue setup' });
    expect(location()).toBe('/');
    cleanup();
    // Another Row-Bot at this address was never put off.
    localStorage.setItem('row-bot:setup-later:v1', 'server-b');
    show();
    await waitFor(() => expect(location()).toBe('/setup'));
    cleanup();
    localStorage.setItem('row-bot:setup-later:v1', 'server-a');
    mock.controller.onboarding.mockResolvedValue(onboarding());
    show();
    await screen.findByRole('tablist', { name: 'Home capabilities' });
    await waitFor(() =>
      expect(localStorage.getItem('row-bot:setup-later:v1')).toBeNull(),
    );
  } finally {
    localStorage.removeItem('row-bot:setup-later:v1');
  }
});

const optionalSetup = onboarding({
  dismissed_home_card: false,
  steps: [
    { id: 'models', title: 'Models', description: 'Connect a model.' },
    { id: 'voice', title: 'Voice', description: 'Configure voice.' },
  ],
});

it('hides a saved optional setup reminder on one click', async () => {
  mock.controller.onboarding.mockResolvedValueOnce(optionalSetup);
  mock.controller.onboardingCommand.mockResolvedValueOnce({
    schema_version: 1,
    status: 'completed',
    snapshot: { ...optionalSetup, dismissed_home_card: true },
  });
  show();
  const region = await screen.findByRole('region', {
    name: 'More you can set up',
  });
  expect(within(region).getByRole('link', { name: 'Explore' })).toHaveAttribute(
    'href',
    '/setup',
  );
  fireEvent.click(
    within(region).getByRole('button', { name: 'Hide setup reminder' }),
  );
  expect(mock.controller.onboardingCommand).toHaveBeenCalledTimes(1);
  expect(mock.controller.onboardingCommand).toHaveBeenCalledWith(
    expect.objectContaining({
      action: 'dismiss_home',
      expected_revision: optionalSetup.revision,
    }),
  );
  await waitFor(() =>
    expect(
      screen.queryByRole('region', { name: 'More you can set up' }),
    ).toBeNull(),
  );
});

it('keeps the reminder and explains a failed hide', async () => {
  mock.controller.onboarding.mockResolvedValueOnce(optionalSetup);
  mock.controller.onboardingCommand.mockRejectedValueOnce(
    new Error('C:\\Users\\private\\settings.json'),
  );
  show();
  fireEvent.click(
    await screen.findByRole('button', { name: 'Hide setup reminder' }),
  );
  const region = screen.getByRole('region', { name: 'More you can set up' });
  expect(await within(region).findByRole('status')).toHaveTextContent(
    'Could not hide the setup reminder. Refresh this page and try again.',
  );
  expect(document.body.textContent).not.toContain('private');
});

// The phone (C1): no sub-tabs to choose; each Home page still opens from its address.

/** A window under 768px: the phone layout. */
function onPhone() {
  const media = vi.mocked(window.matchMedia);
  const original = media.getMockImplementation();
  media.mockImplementation(
    (query: string) =>
      ({
        matches: query === '(max-width: 767px)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
  onTestFinished(() => {
    media.mockImplementation(original!);
  });
}

it.each([
  ['/?tab=monitor', 'System Monitor'],
  ['/?tab=insights', 'Insights'],
])(
  'a phone opens %s as "Open this on your computer", reading nothing for it',
  async (path, what) => {
    onPhone();
    show(path);
    const notice = await screen.findByRole('region', { name: what });
    expect(notice).toHaveTextContent('Open this on your computer');
    expect(notice).toHaveTextContent(`${what} needs a bigger screen.`);
    expect(
      within(notice).getByRole('link', { name: 'Go to Home' }),
    ).toHaveAttribute('href', '/');
    expect(mock.controller.monitorSnapshot).not.toHaveBeenCalled();
    expect(mock.controller.insights).not.toHaveBeenCalled();
  },
);

it('shows the Learning tab at once on a reload while the Learning read is slow, when it was on (L-4)', async () => {
  // Learning's read took over a minute on a large profile, and Home had no Learning tab until it answered.
  const reads: ((snapshot: unknown) => void)[] = [];
  const learning = vi.fn(() => new Promise((resolve) => reads.push(resolve)));
  const controller = mock.controller as Record<string, unknown>;
  Object.assign(controller, {
    subscribe: () => () => {},
    getSnapshot: () => mock.state,
    learning,
  });
  onTestFinished(() => {
    for (const key of ['subscribe', 'getSnapshot', 'learning'])
      delete controller[key];
    localStorage.clear();
  });
  const tabs = () => screen.getAllByRole('tab').map((tab) => tab.textContent);

  // A first visit doesn't know yet: the tab comes with the answer.
  const first = show();
  await waitFor(() => expect(reads).toHaveLength(1));
  expect(tabs()).not.toContain('Learning');
  act(() => reads[0](learningSnapshot({ state: 'on' })));
  expect(await screen.findByRole('tab', { name: 'Learning' })).toBeVisible();
  first.unmount();

  // A reload on the Learning tab (a new session): the tab is there, open, while its read is under way.
  mock.state.handshake = {
    instance_id: 'server-a',
    client_session_id: 'session-b',
  };
  await loadHomeTab('learning');
  const reloaded = show('/?tab=learning');
  expect(screen.getByRole('tab', { name: 'Learning' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getByText('Loading Learning…')).toBeVisible();
  await waitFor(() => expect(reads).toHaveLength(2));
  // Turned off meanwhile (another device): the answer takes the tab away, and the next load waits for it.
  act(() => reads[1](learningSnapshot({ state: 'off' })));
  await waitFor(() => expect(tabs()).not.toContain('Learning'));
  reloaded.unmount();
  mock.state.handshake = {
    instance_id: 'server-a',
    client_session_id: 'session-c',
  };
  show();
  await waitFor(() => expect(reads).toHaveLength(3));
  expect(tabs()).not.toContain('Learning');
  // The store is shared: a read left open would hold up the next test's.
  act(() => reads[2](learningSnapshot({ state: 'off' })));
});

it('a phone opens ?tab=knowledge as the memory list, read as before', async () => {
  onPhone();
  show('/?tab=knowledge');
  // B4's list on a phone, never the graph.
  expect(await screen.findByRole('region', { name: 'Knowledge' })).toHaveClass(
    'phone-memory',
  );
  // It opens from Home's Knowledge row on a phone: the way back.
  expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute(
    'href',
    '/',
  );
  await waitFor(() =>
    expect(mock.controller.knowledgeGraph).toHaveBeenCalledWith(
      2000,
      expect.any(AbortSignal),
      '',
    ),
  );
});

it('a phone’s bar names Learning and leads back to Home (U105)', async () => {
  onPhone();
  const controller = mock.controller as Record<string, unknown>;
  Object.assign(controller, {
    subscribe: () => () => {},
    getSnapshot: () => mock.state,
    learning: vi.fn(async () => learningSnapshot({ state: 'on' })),
  });
  onTestFinished(() => {
    for (const key of ['subscribe', 'getSnapshot', 'learning'])
      delete controller[key];
    localStorage.clear();
  });
  mock.state.handshake = {
    instance_id: 'server-a',
    client_session_id: 'session-d',
  };
  await loadHomeTab('learning');
  show('/?tab=learning');
  const bar = (await screen.findByRole('link', { name: 'Home' })).closest(
    'header',
  )!;
  expect(within(bar).getByRole('heading', { name: 'Learning' })).toBeVisible();
  expect(screen.getByRole('link', { name: 'Home' })).toHaveAttribute(
    'href',
    '/',
  );
});

it('a phone’s bar leads from a document’s page back to Documents, and only from there to Home', async () => {
  onPhone();
  mock.controller.settingsSnapshot.mockRejectedValue(new Error('offline'));
  mock.controller.wikiStatus.mockResolvedValue({ enabled: false });
  mock.controller.documentDetail.mockResolvedValue({
    schema_version: 1,
    availability: 'available',
    document: null,
    sections: { revision: 'one', items: [], total: 0, next_cursor: null },
    facts: { revision: 'one', items: [], total: 0, next_cursor: null },
  });
  show('/?tab=knowledge&doc=doc-9');
  expect(
    await screen.findByText(/This document isn't in Knowledge/),
  ).toBeVisible();
  expect(screen.queryByRole('link', { name: 'Home' })).toBeNull();
  // The one way back on the screen.
  await userEvent.click(screen.getByRole('button', { name: 'Documents' }));
  expect(location()).toBe('/?tab=knowledge');
  expect(await screen.findByRole('radio', { name: 'Documents' })).toBeChecked();
  expect(screen.getByRole('link', { name: 'Home' })).toBeVisible();
});

it('a phone reads Dream Cycle for Knowledge’s Activity, so it can run there', async () => {
  onPhone();
  show('/?tab=knowledge');
  await userEvent.click(await screen.findByRole('button', { name: 'More' }));
  await userEvent.click(screen.getByRole('menuitem', { name: 'Activity' }));
  const dreams = await screen.findByRole('region', { name: 'Dream Cycle' });
  expect(
    await within(dreams).findByRole('button', { name: 'Run Dream Cycle' }),
  ).toBeEnabled();
  expect(mock.controller.monitorSnapshot).toHaveBeenCalledTimes(1);
});

it('a phone’s Home has a Knowledge row that counts what is saved and opens it', async () => {
  onPhone();
  // A count that can't be read is left out; the row still opens Knowledge.
  mock.controller.knowledgeAtAGlance.mockResolvedValue({
    schema_version: 1,
    memories: 1240,
    documents: null,
    search: null,
  });
  show();
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Open Knowledge: 1,240 memories',
    }),
  );
  expect(location()).toBe('/?tab=knowledge');
});

it('a phone’s Knowledge row says when search needs the person, and stays quiet while it doesn’t', async () => {
  onPhone();
  const paused = {
    schema_version: 1,
    state: 'memory_paused',
    line: 'Memory is paused: nothing new is saved or recalled. Your 12 memories are kept.',
    detail: '',
    percent: null,
    action: {
      kind: 'turn_on',
      label: 'Turn on',
      href: '/settings/knowledge',
    },
  };
  const glance = (search: object) => ({
    schema_version: 1,
    memories: 12,
    documents: null,
    search,
  });
  mock.controller.knowledgeAtAGlance.mockResolvedValue(glance(paused));
  const { unmount } = show();
  expect(
    await screen.findByRole('button', {
      name: 'Open Knowledge: 12 memories · Memory is paused: nothing new is saved or recalled',
    }),
  ).toBeVisible();
  unmount();

  mock.controller.knowledgeAtAGlance.mockResolvedValue(
    glance({
      ...paused,
      state: 'ready',
      line: 'Search ready · on this computer',
      action: null,
    }),
  );
  show();
  expect(
    await screen.findByRole('button', { name: 'Open Knowledge: 12 memories' }),
  ).toBeVisible();
});

it('a phone’s Home asks once whether this host can dictate and Talk, for the docked Ask box', async () => {
  onPhone();
  mock.controller.dictationCapability.mockResolvedValue({
    schema_version: 1,
    browser_dictation_available: true,
    native_capture_available: false,
    reason: 'available',
    talk_available: true,
    realtime_available: false,
    talk_reason: 'available',
    realtime_reason: 'host_unavailable',
  });
  render(
    <MemoryRouter initialEntries={['/']}>
      <Home onAsk={vi.fn()} />
    </MemoryRouter>,
  );
  expect(await screen.findByRole('button', { name: 'Talk' })).toBeEnabled();
  expect(
    screen.getByRole('button', { name: 'Dictate in a new chat' }),
  ).toBeEnabled();
  expect(mock.controller.dictationCapability).toHaveBeenCalledTimes(1);
  // Monitor's reads are for the computer's Home.
  expect(mock.controller.monitorSnapshot).not.toHaveBeenCalled();
});

it('a computer’s Home asks the same, for Talk and Dictate in its Ask box', async () => {
  mock.controller.dictationCapability.mockResolvedValue({
    schema_version: 1,
    browser_dictation_available: true,
    native_capture_available: false,
    reason: 'available',
    talk_available: true,
    realtime_available: false,
    talk_reason: 'available',
    realtime_reason: 'host_unavailable',
  });
  const onAsk = vi.fn();
  render(
    <MemoryRouter initialEntries={['/']}>
      <Home onAsk={onAsk} />
    </MemoryRouter>,
  );
  fireEvent.click(
    await screen.findByRole('button', { name: 'Talk in a new chat' }),
  );
  expect(onAsk).toHaveBeenCalledWith('', { send: false, voice: 'talk' });
  expect(mock.controller.dictationCapability).toHaveBeenCalledTimes(1);
});
