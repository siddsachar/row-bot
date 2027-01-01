import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { LiveUpdates } from '../../api/live-updates';
import type {
  AttentionProblem,
  ConversationView,
  GenerationState,
  LiveFrame,
  MonitorSnapshot,
  OnboardingSnapshot,
  PendingApproval,
  PendingApprovalPage,
  ProblemFix,
  SystemDiagnosisCheck,
  TaskSummary,
  TaskSummaryPage,
} from '../../api/types';
import { provideLive } from '../../live';
import { OverlayProvider } from '../../ui/overlays';
import OverviewHome, { type OverviewHomeProps } from './OverviewHome';
import AttentionIndicator from '../shell/AttentionIndicator';
import { setHomeDraft } from '../shell/new-chat';
import { voiceReasons } from '../shell/voice-reasons';
import { textRoom } from '../../../tests/text-room';

const runtime = vi.hoisted(() => ({
  approval: vi.fn(),
  intent: vi.fn(),
  // A failed workflow's Run again: the reviewed run Workflows uses.
  getSnapshot: () => ({ handshake: { client_session_id: 'session-1' } }),
  taskRunReview: vi.fn(),
  command: vi.fn(),
  taskRun: vi.fn(),
  localModelRuntime: vi.fn(async (): Promise<unknown> => null),
  waits: vi.fn(async () => ({ schema_version: 1, items: [] as unknown[] })),
  stopWait: vi.fn(async () => ({ schema_version: 1, items: [] })),
  dismissMemoryNotice: vi.fn(async () => ({ dismissed: true })),
  dismissWorkflowFailure: vi.fn(async () => ({ dismissed: true })),
}));
const platform = vi.hoisted(() => ({
  openExternal: vi.fn(async () => ({ status: 'ok' })),
  writeClipboard: vi.fn(async () => ({ status: 'ok' })),
}));
vi.mock('../../runtime', () => ({
  useRuntime: () => ({ controller: runtime, platform }),
}));
// Proactive on: For you takes Today's place. Off unless a test turns it on.
const proactive = vi.hoisted(() => ({ on: false }));
vi.mock('../proactive/proactive-state', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../proactive/proactive-state')>()),
  useProactiveOn: () => proactive.on,
}));

/** Friday 26 September 2026, 9:30 local time. */
const now = new Date(2026, 8, 26, 9, 30, 0);
/** A local wall-clock time on 26 September (day 26) or earlier/later days. */
const at = (day: number, hour: number, minute = 0) =>
  new Date(2026, 8, day, hour, minute, 0).toISOString();

function conversation(
  id: string,
  title: string,
  extra: Partial<ConversationView> = {},
): ConversationView {
  return {
    id,
    revision: `r-${id}`,
    title,
    pinned: false,
    updated_at: at(26, 8),
    ...extra,
  };
}

function generation(status: GenerationState['status']): GenerationState {
  return {
    execution_id: 'e',
    conversation_id: 'c',
    generation_id: 'g',
    pass_id: 'p',
    status,
    revision: 'r',
    cancel_requested: false,
    quiesced: false,
    cleanup_complete: false,
    external_outcome: 'not_applicable',
    approval_id: status === 'waiting_approval' ? 'approval-1' : null,
    can_stop: true,
  };
}

function task(
  id: string,
  name: string,
  extra: Partial<TaskSummary> = {},
): TaskSummary {
  return {
    id,
    name,
    description: '',
    icon: '',
    enabled: true,
    notify_only: false,
    step_count: 2,
    schedule: null,
    at: null,
    last_run: null,
    last_status: null,
    conversation_id: null,
    agent_profile_id: 'builtin:row_bot_default',
    approval_mode: 'block',
    ...extra,
  };
}

function page(items: TaskSummary[]): TaskSummaryPage {
  return {
    schema_version: 1,
    revision: 'tasks-r',
    items,
    total: items.length,
    next_cursor: null,
  };
}

function approval(patch: Partial<PendingApproval> = {}): PendingApproval {
  return {
    id: 'approval-mail',
    source: 'conversation',
    title: 'Send an email to Riverside Flour',
    what: 'Reorder for next week: 40 kg rye',
    requested_at: at(26, 9),
    expires_at: null,
    conversation_id: 'chat-mail',
    task_id: null,
    ...patch,
  };
}

function approvals(...items: PendingApproval[]): PendingApprovalPage {
  return { schema_version: 1, items, total: items.length };
}

const fix = (patch: Partial<ProblemFix> & Pick<ProblemFix, 'kind'>) =>
  ({ href: null, target: null, name: '', ...patch }) as ProblemFix;

function problem(patch: Partial<AttentionProblem> = {}): AttentionProblem {
  return {
    id: 'health:disk',
    title: 'Disk needs attention',
    detail: '1.2 GB free (97% used)',
    place: 'health',
    fix: fix({ kind: 'check_again', name: 'Disk' }),
    ...patch,
  };
}

/** The shared attention read: what needs you, as the sidebar reads it. */
function attention(...problems: AttentionProblem[]) {
  return vi.fn().mockResolvedValue({
    schema_version: 1,
    problems,
    update: null,
  });
}

function setupSnapshot(
  extra: Partial<OnboardingSnapshot> = {},
): OnboardingSnapshot {
  return {
    schema_version: 1,
    revision: 'c'.repeat(64),
    setup_complete: true,
    starter_workflows_missing: 0,
    profile: [],
    completed_steps: ['models'],
    skipped_steps: [],
    dismissed_home_card: false,
    steps: [
      { id: 'models', title: 'Models', description: 'Connect a model.' },
      { id: 'voice', title: 'Voice', description: 'Configure voice.' },
    ],
    intents: [],
    ...extra,
  };
}

function monitorSnapshot(
  extra: Partial<MonitorSnapshot> = {},
): MonitorSnapshot {
  return {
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
    ...extra,
  };
}

function learned(saved: number, day = 24) {
  return monitorSnapshot({
    extraction_journal: [
      {
        timestamp: at(day, 10),
        summary: '',
        contradictions_blocked: 0,
        low_confidence_skipped: 0,
        islands_repaired: 0,
        threads: [{ label: 'Trip plan', extracted: 5, saved }],
        errors: [],
      },
    ],
  });
}

function check(patch: Partial<SystemDiagnosisCheck>): SystemDiagnosisCheck {
  return {
    id: 'disk',
    name: 'Disk',
    status: 'ok',
    detail: '120 GB free',
    checked_at: new Date(2026, 8, 26, 9, 20, 0).getTime() / 1000,
    settings_tab: 'System',
    network: false,
    stale: false,
    ...patch,
  };
}

function health(...checks: SystemDiagnosisCheck[]) {
  return vi.fn().mockResolvedValue({
    schema_version: 1,
    hourly_network_checks: true,
    checks,
  });
}

const handlers = {
  onOpenConversation: vi.fn(),
  onOpenWorkflows: vi.fn(),
  onOpenTab: vi.fn(),
  onHideSetup: vi.fn(),
  onAsk: vi.fn(),
  onNewResource: vi.fn(),
  onNewWorkflow: vi.fn(),
};

/** Where a row or fix took the person. */
function Where() {
  const location = useLocation();
  return (
    <output aria-label="Location">
      {location.pathname + location.search + location.hash}
    </output>
  );
}

function show(props: Partial<OverviewHomeProps> = {}) {
  const loadTasks =
    props.loadTasks ?? vi.fn().mockResolvedValue(page([] as TaskSummary[]));
  const home = (changed: Partial<OverviewHomeProps> = {}) => (
    <MemoryRouter>
      <OverlayProvider>
        <OverviewHome
          conversations={[]}
          setup={null}
          monitor={null}
          loadTasks={loadTasks}
          now={now}
          {...handlers}
          {...props}
          {...changed}
        />
        <Where />
      </OverlayProvider>
    </MemoryRouter>
  );
  const view = render(home());
  const change = (changed: Partial<OverviewHomeProps>) =>
    view.rerender(home(changed));
  return { ...view, loadTasks, change };
}

function list(name: string) {
  return screen.getByRole('list', { name });
}

function buttonNames(name: string) {
  return within(list(name))
    .getAllByRole('button')
    .map((button) => button.getAttribute('aria-label') ?? button.textContent);
}

/** The one sentence under the greeting, or "" when there is none. */
function summary() {
  return (
    screen.getByRole('heading', { level: 2 }).nextElementSibling?.textContent ??
    ''
  );
}

/** The sections under the greeting, in order. */
function sections() {
  const home = screen.getByRole('region', { name: /^Good / });
  return within(home)
    .queryAllByRole('region')
    .map((region) => region.getAttribute('aria-labelledby'))
    .filter(Boolean)
    .map((id) => document.getElementById(id!)!.textContent);
}

beforeEach(() => {
  setHomeDraft('');
  for (const handler of Object.values(handlers)) handler.mockReset();
  runtime.approval.mockReset().mockResolvedValue({
    id: 'approval-mail',
    revision: '0',
    nonce: 'nonce-mail',
  });
  runtime.intent.mockReset().mockResolvedValue({ status: 'completed' });
  runtime.taskRunReview.mockReset().mockResolvedValue({
    task_id: 'wf-brief',
    task_revision: 't'.repeat(64),
    policy_revision: 'p'.repeat(64),
    agent_profile_id: 'builtin:row_bot_default',
    approval_mode: 'block',
    notify_only: false,
    steps_total: 2,
    conversation_id: null,
  });
  runtime.command
    .mockReset()
    .mockImplementation(async (_id: null, command: { command_id: string }) => ({
      command_id: command.command_id,
      status: 'completed',
      task_run_id: 'run-again',
      task_run_reserved: true,
    }));
  runtime.taskRun.mockReset().mockResolvedValue({ id: 'run-again' });
});

afterEach(() => {
  vi.mocked(window.matchMedia).mockImplementation(
    (query: string) =>
      ({
        matches: false,
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
});

// States -------------------------------------------------------------------

it('first run: the "Choose a model" step is the only thing under the greeting', async () => {
  show({
    setup: setupSnapshot({
      setup_complete: false,
      needs_model: true,
      completed_steps: [],
      dismissed_home_card: true,
    }),
    conversations: [conversation('chat-a', 'Old chat')],
    loadApprovals: vi.fn().mockResolvedValue(approvals()),
    loadAttention: attention(),
    monitor: learned(4),
  });
  expect(
    screen.getByRole('heading', { level: 2, name: 'Good morning' }),
  ).toBeVisible();
  const step = screen.getByRole('region', { name: 'Continue setup' });
  expect(step).toHaveTextContent('Choose how Row-Bot thinks');
  expect(step).toHaveTextContent('Row-Bot needs a model before it can answer.');
  expect(
    within(step).getByRole('link', { name: 'Choose a model' }),
  ).toHaveAttribute('href', '/setup');
  // It can't be hidden, and nothing else competes with it.
  expect(
    within(step).queryByRole('button', { name: 'Hide setup reminder' }),
  ).toBeNull();
  await act(async () => {});
  expect(summary()).toBe('');
  expect(screen.queryByRole('textbox', { name: 'Ask Row-Bot' })).toBeNull();
  expect(screen.queryByRole('group', { name: 'Quick starts' })).toBeNull();
  expect(sections()).toEqual([]);
});

it('without a model, what needs you is listed under the "Choose a model" step (U177)', async () => {
  show({
    setup: setupSnapshot({ needs_model: true }),
    conversations: [conversation('chat-a', 'Old chat')],
    loadApprovals: vi
      .fn()
      .mockResolvedValue(
        approvals(
          approval(),
          approval({ id: 'approval-post', goes_out: 'post', title: 'Daily X' }),
        ),
      ),
    loadAttention: attention(
      problem({
        id: 'workspace:missing',
        title: "Your workspace folder isn't here",
        place: 'data',
      }),
    ),
    monitor: learned(4),
  });
  const needs = await screen.findByRole('list', { name: 'Needs you' });
  expect(within(needs).getAllByRole('listitem')).toHaveLength(3);
  expect(needs).toHaveTextContent('Send an email to Riverside Flour');
  expect(needs).toHaveTextContent("Your workspace folder isn't here");
  // The model comes first, and nothing that isn't waiting joins it.
  const step = screen.getByRole('region', { name: 'Continue setup' });
  expect(
    step.compareDocumentPosition(needs) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(screen.queryByRole('textbox', { name: 'Ask Row-Bot' })).toBeNull();
  // "Go to Review" has somewhere to go.
  expect(
    within(needs).getByRole('button', { name: 'Go to Review' }),
  ).toBeVisible();
  expect(sections()).toEqual(['Needs you3', 'Review1']);
});

it('first run: the step follows a model Row-Bot is downloading', async () => {
  runtime.localModelRuntime.mockResolvedValueOnce({
    state: 'downloading',
    build_installed: false,
    models: [],
    download: { done_bytes: 43, total_bytes: 100 },
  });
  show({
    setup: setupSnapshot({
      setup_complete: false,
      needs_model: true,
      completed_steps: [],
    }),
  });
  const step = screen.getByRole('region', { name: 'Continue setup' });
  await waitFor(() =>
    expect(step).toHaveTextContent('Downloading a model · 43%'),
  );
  expect(step).not.toHaveTextContent('Row-Bot needs a model');
});

it('empty profile: the greeting, "All quiet", the Ask box and three quick starts, and nothing empty', async () => {
  show({
    buddy: <img alt="Buddy" src="data:," />,
    loadApprovals: vi.fn().mockResolvedValue(approvals()),
    loadAttention: attention(),
    loadHealth: health(check({})),
  });
  const heading = screen.getByRole('heading', {
    level: 2,
    name: 'Good morning',
  });
  expect(
    within(heading.closest('header')!).getByRole('img', { name: 'Buddy' }),
  ).toBeVisible();
  // Nothing is said until what needs you has been read.
  expect(summary()).toBe('');
  await vi.waitFor(() => expect(summary()).toBe('All quiet.'));
  expect(screen.getByRole('textbox', { name: 'Ask Row-Bot' })).toBeVisible();
  const quick = screen.getByRole('group', { name: 'Quick starts' });
  expect(
    within(quick)
      .getAllByRole('button')
      .map((button) => button.getAttribute('aria-label')),
  ).toEqual(['New design', 'New code folder', 'New workflow']);
  // No "All caught up" box, no empty Recent or Today.
  expect(sections()).toEqual([]);
  expect(screen.queryByText(/caught up/i)).toBeNull();
});

it('Buddy’s dot says Reconnecting with the app, never all calm, and calm again after (R12)', async () => {
  const props = {
    buddy: <img alt="Buddy" src="data:," />,
    loadApprovals: vi.fn().mockResolvedValue(approvals()),
    loadAttention: attention(),
    loadHealth: health(check({})),
  };
  const dot = () =>
    screen.getByRole('img', { name: 'Buddy' }).closest('.overview-buddy');
  const view = show({ ...props, reconnecting: true });
  await vi.waitFor(() => expect(summary()).toBe('All quiet.'));
  expect(dot()).toHaveAttribute('data-state', 'reconnecting');
  view.unmount();
  show(props);
  await vi.waitFor(() => expect(summary()).toBe('All quiet.'));
  expect(dot()).toHaveAttribute('data-state', 'calm');
});

it('busy profile: Needs you right under the Ask box, then Recent and Today', async () => {
  show({
    conversations: [
      conversation('chat-a', 'Research sprint', {
        activity_state: 'active',
        updated_at: at(26, 9, 20),
      }),
      conversation('chat-b', 'Menu ideas', { updated_at: at(25, 18) }),
    ],
    loadApprovals: vi.fn().mockResolvedValue(approvals(approval())),
    loadAttention: attention(),
    loadTasks: vi
      .fn()
      .mockResolvedValue(
        page([task('digest', 'Morning digest', { next_run: at(26, 10) })]),
      ),
    monitor: learned(12),
  });
  await screen.findByText('Send an email to Riverside Flour');
  expect(summary()).toBe('1 thing needs you.');
  expect(sections()).toEqual(['Needs you1', 'Recent', 'Today']);
  expect(buttonNames('Recent')).toEqual(['Open Menu ideas']);
  expect(buttonNames('Today')).toEqual([
    'Open Research sprint',
    'Open Workflows: Morning digest',
    'Open Knowledge',
  ]);
});

it('all quiet: names the next workflow run instead', async () => {
  show({
    loadApprovals: vi.fn().mockResolvedValue(approvals()),
    loadAttention: attention(),
    loadTasks: vi.fn().mockResolvedValue(
      page([
        task('later', 'Weekly report', { next_run: at(28, 9) }),
        task('digest', 'Morning digest', { next_run: at(26, 10) }),
        task('off', 'Paused one', {
          enabled: false,
          next_run: at(26, 9, 45),
        }),
      ]),
    ),
  });
  await vi.waitFor(() =>
    expect(summary()).toBe('Next: Morning digest in 30 minutes.'),
  );
  expect(screen.queryByRole('region', { name: /^Needs you/ })).toBeNull();
});

it('For you puts a workflow run on a later day under that day, at its time', async () => {
  // Found in the 5.3.4 Windows test (W23): tomorrow's 08:00 run sat under "Later today".
  proactive.on = true;
  const forYou: OverviewHomeProps['forYou'] = ({ rows, ahead }) => (
    <>
      <ul aria-label="Later today">{rows}</ul>
      {ahead.map(({ at: day, row }) => (
        <ul key={day.toISOString()} aria-label={day.toDateString()}>
          {row}
        </ul>
      ))}
    </>
  );
  try {
    const { unmount } = show({
      forYou,
      loadTasks: vi
        .fn()
        .mockResolvedValue(
          page([task('plan', 'Weekday plan', { next_run: at(27, 8) })]),
        ),
    });
    const tomorrow = await screen.findByRole('list', {
      name: new Date(2026, 8, 27).toDateString(),
    });
    expect(
      within(tomorrow).getByText(/^Weekday plan runs at 0?8:00/),
    ).toBeVisible();
    expect(within(list('Later today')).queryAllByRole('listitem')).toEqual([]);
    unmount();

    show({
      forYou,
      loadTasks: vi
        .fn()
        .mockResolvedValue(
          page([task('digest', 'Morning digest', { next_run: at(26, 10) })]),
        ),
    });
    expect(
      await within(list('Later today')).findByText(
        'Morning digest runs in 30 minutes',
      ),
    ).toBeVisible();
  } finally {
    proactive.on = false;
  }
});

it('a run about to start is "in under a minute", never "just now"', async () => {
  show({
    loadApprovals: vi.fn().mockResolvedValue(approvals()),
    loadAttention: attention(),
    loadTasks: vi.fn().mockResolvedValue(
      page([
        task('digest', 'Morning digest', {
          next_run: new Date(now.getTime() + 30_000).toISOString(),
        }),
      ]),
    ),
  });
  await vi.waitFor(() =>
    expect(summary()).toBe('Next: Morning digest in under a minute.'),
  );
});

it('error: an unreadable source is one quiet line under Today, not a box', async () => {
  show({
    loadTasks: vi.fn().mockRejectedValue(new Error('offline')),
    loadHealth: vi.fn().mockRejectedValue(new Error('offline')),
  });
  const today = await screen.findByRole('region', { name: 'Today' });
  expect(within(today).getByRole('status')).toHaveTextContent(
    'Couldn’t read workflows and health checks just now. Their tabs may say more.',
  );
  expect(within(today).queryByRole('list')).toBeNull();
  expect(summary()).toBe('All quiet.');
});

it('says what it couldn’t read with For you in Today’s place too', async () => {
  proactive.on = true;
  try {
    show({
      forYou: () => <section aria-label="For you" />,
      loadTasks: vi.fn().mockRejectedValue(new Error('offline')),
    });
    const today = await screen.findByRole('region', { name: 'Today' });
    expect(within(today).getByRole('status')).toHaveTextContent(
      'Couldn’t read workflows just now.',
    );
    expect(within(today).queryByRole('list')).toBeNull();
  } finally {
    proactive.on = false;
  }
});

it('greets in the afternoon and evening by the local hour', () => {
  const { unmount } = show({ now: new Date(2026, 8, 26, 14, 0, 0) });
  expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(
    'Good afternoon',
  );
  unmount();
  show({ now: new Date(2026, 8, 26, 21, 0, 0) });
  expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(
    'Good evening',
  );
});

// One count (B383) -----------------------------------------------------------

it('shows the same number on Home and in the sidebar for the same items, without the setup reminder', async () => {
  const conversations = [
    // Its approval is in the list: counted once.
    conversation('chat-mail', 'Supplier price check', {
      generation_state: [generation('waiting_approval')],
    }),
    conversation('chat-goal', 'Autumn launch', {
      activity_state: 'attention',
      activity_phase: 'goal_needs_you',
    }),
  ];
  const loadApprovals = vi.fn().mockResolvedValue(approvals(approval()));
  const loadAttention = attention(
    problem(),
    problem({
      id: 'workflow:wf-brief',
      title: 'Morning brief failed',
      detail: 'Run it again, or open it to see why.',
      place: 'workflows',
      fix: fix({
        kind: 'open',
        href: '/?tab=workflows&workflow=wf-brief',
        name: 'Morning brief',
      }),
    }),
  );
  render(
    <MemoryRouter>
      <OverlayProvider>
        <AttentionIndicator
          load={loadAttention}
          loadApprovals={loadApprovals}
          conversations={conversations}
        />
        <OverviewHome
          conversations={conversations}
          setup={setupSnapshot()}
          monitor={null}
          loadApprovals={loadApprovals}
          loadAttention={loadAttention}
          now={now}
          {...handlers}
        />
      </OverlayProvider>
    </MemoryRouter>,
  );
  const sidebar = await screen.findByRole('button', {
    name: '4 things need you. Review',
  });
  expect(sidebar).toBeVisible();
  await vi.waitFor(() => expect(summary()).toBe('4 things need you.'));
  expect(screen.getByRole('heading', { name: /^Needs you/ })).toHaveTextContent(
    'Needs you4',
  );
  // The optional setup shows under Explore, never as one of the four (U1).
  expect(
    screen.getByRole('region', { name: 'More you can set up' }),
  ).toBeVisible();
  // One read of each, shared by both.
  expect(loadAttention).toHaveBeenCalledOnce();
  expect(loadApprovals).toHaveBeenCalledOnce();
});

// Needs you ------------------------------------------------------------------

it('lists waiting approvals and opens each on its card', async () => {
  const loadApprovals = vi
    .fn()
    .mockResolvedValueOnce(
      approvals(
        approval(),
        approval({
          id: 'approval-post',
          source: 'workflow',
          title: 'Post the specials',
          what: 'Weekly specials · step 3 of 4',
          conversation_id: null,
          task_id: 'task-specials',
        }),
      ),
    )
    .mockResolvedValue(approvals());
  show({
    loadApprovals,
    conversations: [
      // Its approval is answered in place: not listed a second time.
      conversation('chat-mail', 'Supplier price check', {
        generation_state: [generation('waiting_approval')],
      }),
    ],
  });
  const needs = await screen.findByRole('list', { name: 'Needs you' });
  const mail = (
    await within(needs).findByText('Send an email to Riverside Flour')
  ).closest('li')!;
  expect(mail).toHaveTextContent('Reorder for next week: 40 kg rye');
  expect(needs).not.toHaveTextContent('Supplier price check');
  expect(
    within(mail).getByRole('link', { name: 'Open the conversation' }),
  ).toHaveAttribute('href', '/conversations/chat-mail');
  const post = within(needs).getByText('Post the specials').closest('li')!;
  expect(
    within(post).getByRole('link', { name: 'Open the workflow' }),
  ).toHaveAttribute('href', '/?tab=workflows&workflow=task-specials');
  expect(summary()).toBe('2 things need you.');
  // Each opens on its own card, with what exactly will happen; nothing is approved from the row (F31).
  expect(within(mail).queryByRole('button', { name: 'Approve' })).toBeNull();
  await act(async () =>
    fireEvent.click(
      within(mail).getByRole('button', {
        name: 'Review: Send an email to Riverside Flour',
      }),
    ),
  );
  expect(
    screen.getByRole('dialog', { name: 'Review and approve' }),
  ).toBeInTheDocument();
  expect(runtime.intent).not.toHaveBeenCalled();
});

it('shows three waiting items at first and the rest behind "more waiting"', async () => {
  show({
    conversations: [
      conversation('chat-wait', 'Deploy plan', {
        generation_state: [generation('waiting_approval')],
      }),
      conversation('chat-attention', 'Delegated review', {
        activity_state: 'attention',
      }),
      conversation('chat-phase', 'Agent approval', {
        activity_state: 'attention',
        activity_phase: 'waiting_approval',
      }),
      conversation('chat-idle', 'Idle notes'),
    ],
    loadAttention: attention(problem()),
  });
  const needs = await screen.findByRole('list', { name: 'Needs you' });
  await within(needs).findByText('Deploy plan');
  expect(buttonNames('Needs you')).toEqual([
    'Review approval in Deploy plan',
    'Review approval in Delegated review',
    'Review approval in Agent approval',
  ]);
  const more = screen.getByRole('button', { name: '+1 more waiting' });
  expect(more).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(more);
  expect(more).toHaveAttribute('aria-expanded', 'true');
  expect(more).toHaveTextContent('Show fewer');
  const meta = (name: string) =>
    within(needs).getByRole('button', { name }).textContent;
  expect(meta('Review approval in Deploy plan')).toContain(
    'Waiting for your approval',
  );
  // Attention without an approval phase is not described as an approval.
  expect(meta('Review approval in Delegated review')).toContain(
    'Agent work needs your attention',
  );
  expect(within(needs).getByText('Disk needs attention')).toBeVisible();
  fireEvent.click(
    within(needs).getByRole('button', {
      name: 'Review approval in Deploy plan',
    }),
  );
  expect(handlers.onOpenConversation).toHaveBeenCalledWith('chat-wait');
});

it('lets interrupted agent work be resumed or dismissed from Needs you (B220)', async () => {
  const resumable = conversation('chat-cut', 'Phase 5 developer', {
    activity_state: 'attention',
    activity_phase: 'resume_required',
  });
  const finished = conversation('chat-done', 'Secure storage', {
    activity_state: 'attention',
    activity_phase: 'interrupted',
  });
  const onResumeAgentWork = vi.fn().mockResolvedValue(undefined);
  const onDismissAgentWork = vi.fn().mockResolvedValue(undefined);
  show({
    conversations: [resumable, finished],
    onResumeAgentWork,
    onDismissAgentWork,
  });
  const needs = await screen.findByRole('list', { name: 'Needs you' });
  const row = (title: string) =>
    within(needs)
      .getByRole('button', { name: `Review agent work in ${title}` })
      .closest('li')!;
  const cut = row('Phase 5 developer');
  expect(cut).toHaveTextContent('Agent work was interrupted');
  await act(async () => {
    fireEvent.click(
      within(cut).getByRole('button', { name: 'Resume agent work' }),
    );
  });
  expect(onResumeAgentWork).toHaveBeenCalledWith(resumable);
  // Nothing left to run there: Dismiss only.
  const done = row('Secure storage');
  expect(
    within(done).queryByRole('button', { name: 'Resume agent work' }),
  ).not.toBeInTheDocument();
  await act(async () => {
    fireEvent.click(
      within(done).getByRole('button', { name: 'Dismiss agent work' }),
    );
  });
  expect(onDismissAgentWork).toHaveBeenCalledWith(finished);
  expect(handlers.onOpenConversation).not.toHaveBeenCalled();
});

it('lists a goal waiting for your answer in Needs you', async () => {
  show({
    conversations: [
      conversation('chat-goal', 'Autumn launch', {
        activity_state: 'attention',
        activity_phase: 'goal_needs_you',
      }),
    ],
  });
  const needs = await screen.findByRole('list', { name: 'Needs you' });
  expect(
    within(needs).getByText('Keep going is waiting for your answer'),
  ).toBeVisible();
  expect(buttonNames('Needs you')).toEqual([
    'Answer Keep going in Autumn launch',
  ]);
});

it('offers each problem its one fix beside it and reads again after it (Phase 18)', async () => {
  const loadAttention = vi
    .fn()
    .mockResolvedValueOnce({
      schema_version: 1,
      update: null,
      problems: [
        problem(),
        problem({
          id: 'tunnel',
          title: "Your public tunnel isn't running",
          detail: 'agent failed',
          place: 'access',
          fix: fix({
            kind: 'open',
            href: '/settings/access#tunnel',
            name: 'Public link',
          }),
        }),
        problem({
          id: 'app:mcp:notion',
          title: 'Sign in to Notion',
          detail: 'The saved sign-in no longer works. Sign in again.',
          place: 'mcp',
          fix: fix({
            kind: 'open',
            href: '/settings/apps/item?id=mcp:notion',
            name: 'Notion',
          }),
        }),
      ],
    })
    .mockResolvedValue({ schema_version: 1, update: null, problems: [] });
  const onRunDiagnosis = vi.fn().mockResolvedValue({
    schema_version: 1,
    hourly_network_checks: true,
    checks: [],
  });
  show({ loadAttention, onRunDiagnosis });
  const needs = await screen.findByRole('list', { name: 'Needs you' });
  await within(needs).findByText('Disk needs attention');
  expect(needs).toHaveTextContent('The saved sign-in no longer works.');
  // The exact setting, as an icon with its name.
  expect(
    within(needs).getByRole('link', { name: 'Open Public link settings' }),
  ).toHaveAttribute('href', '/settings/access#tunnel');
  fireEvent.click(
    within(needs).getByRole('button', { name: 'Open Sign in to Notion' }),
  );
  expect(screen.getByRole('status', { name: 'Location' })).toHaveTextContent(
    '/settings/apps/item?id=mcp:notion',
  );
  fireEvent.click(
    within(needs).getByRole('button', { name: 'Open Disk needs attention' }),
  );
  expect(handlers.onOpenTab).toHaveBeenCalledWith('monitor');

  fireEvent.click(
    within(needs).getByRole('button', { name: 'Check Disk again' }),
  );
  expect(onRunDiagnosis).toHaveBeenCalledOnce();
  await vi.waitFor(() =>
    expect(screen.queryByText('Disk needs attention')).toBeNull(),
  );
  expect(loadAttention).toHaveBeenCalledTimes(2);
  expect(summary()).toBe('All quiet.');
});

it('runs a failed workflow again in place with the reviewed run (Phase 18)', async () => {
  const loadTasks = vi.fn().mockResolvedValue(page([]));
  const loadAttention = attention(
    problem({
      id: 'workflow:wf-brief',
      title: 'Morning brief failed',
      detail: 'Run it again, or open it to see why.',
      place: 'workflows',
      fix: fix({
        kind: 'open',
        href: '/?tab=workflows&workflow=wf-brief',
        name: 'Morning brief',
      }),
    }),
  );
  show({ loadTasks, loadAttention });
  const needs = await screen.findByRole('list', { name: 'Needs you' });
  fireEvent.click(
    await within(needs).findByRole('button', {
      name: 'Open Morning brief failed',
    }),
  );
  expect(handlers.onOpenWorkflows).toHaveBeenCalledWith('wf-brief');
  fireEvent.click(
    within(needs).getByRole('button', { name: 'Run Morning brief again' }),
  );
  expect(
    await within(needs).findByText('Morning brief is running again.'),
  ).toBeVisible();
  expect(runtime.taskRunReview).toHaveBeenCalledWith('wf-brief');
  expect(runtime.command).toHaveBeenCalledWith(
    null,
    expect.objectContaining({
      type: 'task.run',
      payload: {
        task_id: 'wf-brief',
        task_revision: 't'.repeat(64),
        policy_revision: 'p'.repeat(64),
      },
    }),
    expect.any(String),
  );
  // What needs you and the workflows are read again.
  expect(loadAttention).toHaveBeenCalledTimes(2);
  expect(loadTasks).toHaveBeenCalledTimes(2);
});

it('dismisses a failed workflow the person has seen until a newer run fails', async () => {
  const failed = problem({
    id: 'workflow:wf-brief',
    title: 'Morning brief failed',
    detail: 'Run it again, or open it to see why.',
    place: 'workflows',
    fix: fix({
      kind: 'open',
      href: '/?tab=workflows&workflow=wf-brief',
      name: 'Morning brief',
    }),
  });
  const loadAttention = vi
    .fn()
    .mockResolvedValueOnce({
      schema_version: 1,
      problems: [failed],
      update: null,
    })
    .mockResolvedValue({ schema_version: 1, problems: [], update: null });
  show({ loadTasks: vi.fn().mockResolvedValue(page([])), loadAttention });
  const needs = await screen.findByRole('list', { name: 'Needs you' });
  fireEvent.click(
    await within(needs).findByRole('button', { name: 'Dismiss Morning brief' }),
  );
  expect(runtime.dismissWorkflowFailure).toHaveBeenCalledWith('wf-brief');
  // It is read again, and gone; nothing ran.
  await vi.waitFor(() =>
    expect(screen.queryByText('Morning brief failed')).toBeNull(),
  );
  expect(loadAttention).toHaveBeenCalledTimes(2);
  expect(runtime.taskRunReview).not.toHaveBeenCalled();
});

it('reminds about optional setup as a row until hidden and reports a hide failure', () => {
  const { rerender } = show({ setup: setupSnapshot() });
  const region = screen.getByRole('region', { name: 'More you can set up' });
  // Optional, not a need: under Explore, with no count of what's left (U1, U2).
  expect(region).toHaveTextContent('More you can set up');
  expect(region).not.toHaveTextContent(/of \d+ done/);
  expect(within(region).getByRole('link', { name: 'Explore' })).toHaveAttribute(
    'href',
    '/setup',
  );
  expect(screen.getByRole('heading', { name: 'Explore' })).toBeVisible();
  expect(screen.queryByRole('heading', { name: /^Needs you/ })).toBeNull();
  fireEvent.click(
    within(region).getByRole('button', { name: 'Hide setup reminder' }),
  );
  expect(handlers.onHideSetup).toHaveBeenCalledTimes(1);

  rerender(
    <MemoryRouter>
      <OverviewHome
        conversations={[]}
        setup={setupSnapshot()}
        monitor={null}
        now={now}
        {...handlers}
        setupError="Could not hide the setup reminder. Refresh this page and try again."
      />
    </MemoryRouter>,
  );
  expect(
    within(
      screen.getByRole('region', { name: 'More you can set up' }),
    ).getByRole('status'),
  ).toHaveTextContent(
    'Could not hide the setup reminder. Refresh this page and try again.',
  );
});

it('never counts what is left of the optional setup', () => {
  show({
    setup: setupSnapshot({
      steps: [
        { id: 'models', title: 'Models', description: 'Connect a model.' },
        { id: 'voice', title: 'Voice', description: 'Configure voice.' },
        { id: 'channels', title: 'Channels', description: 'Channels.' },
      ],
      completed_steps: ['models'],
      skipped_steps: ['voice'],
    }),
  });
  expect(
    screen.getByRole('region', { name: 'More you can set up' }),
  ).not.toHaveTextContent(/done|skipped/);
});

it.each([
  ['dismissed', { dismissed_home_card: true }],
  ['finished', { completed_steps: ['models'], skipped_steps: ['voice'] }],
])('does not remind about optional setup once %s', (_label, extra) => {
  show({ setup: setupSnapshot(extra) });
  expect(
    screen.queryByRole('region', { name: 'More you can set up' }),
  ).toBeNull();
  expect(screen.queryByRole('region', { name: /^Needs you/ })).toBeNull();
});

it('omits the hide control when Home cannot hide the reminder', () => {
  show({ setup: setupSnapshot(), onHideSetup: undefined });
  expect(
    screen.queryByRole('button', { name: 'Hide setup reminder' }),
  ).toBeNull();
});

// Waiting (5.3.1) -----------------------------------------------------------------

it('lists what conversations wait for under Waiting, not Needs you, each with Stop', async () => {
  const user = userEvent.setup();
  runtime.waits.mockResolvedValueOnce({
    schema_version: 1,
    items: [
      {
        wait_id: 'a1b2c3d4e5f6',
        conversation_id: 'ship',
        conversation_title: 'Ship 5.3.1',
        kind: 'check',
        label: 'CI on PR 590 is green',
        how: 'checks every 2 minutes',
        until: '2026-09-26T11:30',
        status: 'waiting',
      },
    ],
  });
  show();

  const waiting = await screen.findByRole('list', { name: 'Waiting' });
  expect(waiting).toHaveTextContent(
    'CI on PR 590 is greenShip 5.3.1 · checks every 2 minutes',
  );
  expect(screen.queryByRole('list', { name: 'Needs you' })).toBeNull();
  // Not "All quiet" while something is waited for.
  expect(summary()).toBe('Waiting for 1 thing.');
  await user.click(
    within(waiting).getByRole('button', { name: 'Open Ship 5.3.1' }),
  );
  expect(handlers.onOpenConversation).toHaveBeenCalledWith('ship');
  await user.click(
    within(waiting).getByRole('button', { name: 'Stop waiting' }),
  );
  expect(runtime.stopWait).toHaveBeenCalledWith('a1b2c3d4e5f6', false);
  await waitFor(() =>
    expect(screen.queryByRole('list', { name: 'Waiting' })).toBeNull(),
  );
});

// Ask box and quick starts -------------------------------------------------------

it('starts a new chat from the Ask box on Enter with the text as its first message', async () => {
  const user = userEvent.setup();
  show();
  const ask = screen.getByRole('textbox', { name: 'Ask Row-Bot' });
  await user.type(ask, '{Enter}');
  expect(handlers.onAsk).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Start chat' })).toBeDisabled();
  await user.type(ask, '  Plan my week  {Enter}');
  expect(handlers.onAsk).toHaveBeenCalledTimes(1);
  expect(handlers.onAsk).toHaveBeenCalledWith('Plan my week');
  // Files, dictation and tools live in the new chat's composer.
  await user.click(
    screen.getByRole('button', { name: 'Add files in a new chat' }),
  );
  expect(handlers.onAsk).toHaveBeenLastCalledWith('  Plan my week  ', {
    send: false,
  });
});

it('adds a line on Return in the Ask box of a phone with a stylus', async () => {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: ['(pointer: coarse)', '(any-pointer: fine)'].includes(query),
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  try {
    const user = userEvent.setup();
    show();
    const ask = screen.getByRole('textbox', { name: 'Ask Row-Bot' });
    expect(ask).toHaveAttribute('enterkeyhint', 'enter');
    await user.type(ask, 'Milk{Enter}Eggs');
    expect(ask).toHaveValue('Milk\nEggs');
    expect(handlers.onAsk).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'Start chat' }));
    expect(handlers.onAsk).toHaveBeenCalledWith('Milk\nEggs');
  } finally {
    vi.unstubAllGlobals();
  }
});

it('keeps the Ask box from starting a second chat while one is being made', async () => {
  const user = userEvent.setup();
  show({ asking: true });
  const ask = screen.getByRole('textbox', { name: 'Ask Row-Bot' });
  await user.type(ask, 'Plan my week{Enter}');
  expect(handlers.onAsk).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Start chat' })).toBeDisabled();
});

it('starts a new design, code folder or workflow from the quick-start icons', () => {
  show();
  const quick = screen.getByRole('group', { name: 'Quick starts' });
  fireEvent.click(within(quick).getByRole('button', { name: 'New design' }));
  expect(handlers.onNewResource).toHaveBeenLastCalledWith('artifact');
  fireEvent.click(
    within(quick).getByRole('button', { name: 'New code folder' }),
  );
  expect(handlers.onNewResource).toHaveBeenLastCalledWith('workspace');
  fireEvent.click(within(quick).getByRole('button', { name: 'New workflow' }));
  expect(handlers.onNewWorkflow).toHaveBeenCalledTimes(1);
});

it('leaves out the Ask box and quick starts Home cannot run', () => {
  show({
    onAsk: undefined,
    onNewResource: undefined,
    onNewWorkflow: undefined,
  });
  expect(screen.queryByRole('textbox', { name: 'Ask Row-Bot' })).toBeNull();
  expect(screen.queryByRole('group', { name: 'Quick starts' })).toBeNull();
});

// Recent -------------------------------------------------------------------

it('lists the last three chats, newest first, with an "All" link to the Library', () => {
  show({
    conversations: [
      conversation('pinned', 'Pinned plan', {
        pinned: true,
        updated_at: at(20, 8),
      }),
      conversation('latest', 'Research brief', { updated_at: at(26, 9) }),
      conversation('child', 'Delegated', {
        parent_conversation_id: 'latest',
        updated_at: at(26, 9, 20),
      }),
      conversation('older', 'Menu ideas', { updated_at: at(25, 18) }),
      conversation('mid', 'Shop rota', { updated_at: at(26, 7) }),
    ],
  });
  const recent = screen.getByRole('region', { name: 'Recent' });
  expect(buttonNames('Recent')).toEqual([
    'Open Research brief',
    'Open Shop rota',
    'Open Menu ideas',
  ]);
  expect(within(recent).getByRole('link', { name: 'All' })).toHaveAttribute(
    'href',
    '/library',
  );
  fireEvent.click(
    within(recent).getByRole('button', { name: 'Open Shop rota' }),
  );
  expect(handlers.onOpenConversation).toHaveBeenCalledWith('mid');
});

// Today --------------------------------------------------------------------

it('shows only the facts that exist under Today, each opening its tab', async () => {
  show({
    conversations: [
      conversation('chat-a', 'Research sprint', { activity_state: 'active' }),
      conversation('chat-b', 'Quick question', {
        generation_state: [generation('running')],
      }),
      // Waiting for approval is not working.
      conversation('chat-c', 'Both states', {
        activity_state: 'active',
        generation_state: [generation('waiting_approval')],
      }),
    ],
    loadTasks: vi
      .fn()
      .mockResolvedValue(
        page([task('digest', 'Morning digest', { next_run: at(26, 10) })]),
      ),
    loadHealth: health(
      check({
        id: 'documents',
        name: 'Documents',
        status: 'warn',
        detail: 'rebuild recommended',
        fix: fix({
          kind: 'open',
          href: '/?tab=knowledge&view=documents',
          name: 'Documents',
        }),
      }),
      check({ id: 'search', name: 'Search', status: 'warn', detail: 'Slow' }),
    ),
    monitor: learned(12),
  });
  const today = await screen.findByRole('list', { name: 'Today' });
  await within(today).findByText('Documents: rebuild recommended');
  expect(
    within(today)
      .getAllByRole('button')
      .map((button) => button.textContent),
  ).toEqual([
    '2 agents are working',
    'Morning digest runs in 30 minutes',
    'Documents: rebuild recommendedAnd 1 more warning',
    '12 memories saved this week',
  ]);
  expect(
    within(today).getByRole('link', { name: 'Open Documents' }),
  ).toHaveAttribute('href', '/?tab=knowledge&view=documents');
  fireEvent.click(
    within(today).getByRole('button', {
      name: 'Open Workflows: Morning digest',
    }),
  );
  expect(handlers.onOpenWorkflows).toHaveBeenCalledWith('digest');
  fireEvent.click(
    within(today).getByRole('button', { name: 'Open Knowledge' }),
  );
  expect(handlers.onOpenTab).toHaveBeenLastCalledWith('knowledge');
  fireEvent.click(
    within(today).getByRole('button', { name: 'Open Monitor: Documents' }),
  );
  expect(handlers.onOpenTab).toHaveBeenLastCalledWith('monitor');
});

it('says an expired account sign-in once, in Needs you, not again among the warnings (H1)', async () => {
  const google = fix({
    kind: 'reconnect_account',
    href: '/settings/apps/google',
    target: 'google',
    name: 'Google',
  });
  show({
    loadAttention: attention(
      problem({
        id: 'app:builtin:account:google',
        title: 'Sign in to Google',
        detail: 'The saved sign-in no longer works. Sign in again.',
        place: 'mcp',
        fix: null,
      }),
    ),
    loadHealth: health(
      check({
        id: 'gmail-oauth',
        name: 'Gmail OAuth',
        status: 'warn',
        detail: 'Token expired',
        fix: google,
      }),
      check({
        id: 'calendar-oauth',
        name: 'Calendar OAuth',
        status: 'warn',
        detail: 'Token expired',
        fix: google,
      }),
      check({ id: 'search', name: 'Search', status: 'warn', detail: 'Slow' }),
    ),
  });
  expect(await screen.findByText('Sign in to Google')).toBeVisible();
  const today = await screen.findByRole('list', { name: 'Today' });
  await within(today).findByText('Search: Slow');
  expect(within(today).queryByText(/OAuth|more warning/)).toBeNull();
});

it('names the one agent at work and leaves out memories saved before this week', async () => {
  show({
    conversations: [
      conversation('chat-a', 'Research sprint', { activity_state: 'active' }),
    ],
    monitor: learned(9, 10),
  });
  const today = await screen.findByRole('list', { name: 'Today' });
  expect(
    within(today)
      .getAllByRole('button')
      .map((button) => button.textContent),
  ).toEqual(['Research sprint is working']);
});

it('leaves a stale health warning out of Today (B384)', async () => {
  // Kept before the channel was turned off (or by an older Row-Bot): not current.
  const loadHealth = health(
    check({
      id: 'channel:whatsapp',
      name: 'WhatsApp',
      status: 'warn',
      detail: 'Stopped',
      stale: true,
    }),
  );
  show({ loadHealth });
  await act(async () => {});
  expect(loadHealth).toHaveBeenCalledOnce();
  expect(screen.queryByText(/WhatsApp/)).toBeNull();
  expect(screen.queryByRole('region', { name: 'Today' })).toBeNull();
});

// Motion and reads ---------------------------------------------------------

it('fades the column in only when motion is allowed', () => {
  const { container, unmount } = show();
  expect(container.querySelector('[data-entrance="stagger"]')).not.toBeNull();
  unmount();
  vi.mocked(window.matchMedia).mockImplementation(
    (query: string) =>
      ({
        matches: query === '(prefers-reduced-motion: reduce)',
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
  const reduced = show();
  expect(
    reduced.container.querySelector('[data-entrance="stagger"]'),
  ).toBeNull();
});

it('aborts the workflow read on unmount and ignores its late result', async () => {
  let resolve!: (value: TaskSummaryPage) => void;
  let signal: AbortSignal | undefined;
  const loadTasks = vi.fn((next: AbortSignal) => {
    signal = next;
    return new Promise<TaskSummaryPage>((done) => {
      resolve = done;
    });
  });
  const errors = vi.spyOn(console, 'error').mockImplementation(() => {});
  const { unmount } = show({ loadTasks });
  expect(loadTasks).toHaveBeenCalledTimes(1);
  expect(signal?.aborted).toBe(false);
  unmount();
  expect(signal?.aborted).toBe(true);
  await act(async () => {
    resolve(page([task('late', 'Late', { next_run: at(26, 10) })]));
  });
  expect(screen.queryByText(/Late/)).toBeNull();
  expect(errors).not.toHaveBeenCalled();
});

it('re-reads workflows when the refresh key changes and drops the stale read', async () => {
  const first = { resolve: (_value: TaskSummaryPage) => {} };
  const signals: AbortSignal[] = [];
  const loadTasks = vi
    .fn()
    .mockImplementationOnce((signal: AbortSignal) => {
      signals.push(signal);
      return new Promise<TaskSummaryPage>((done) => {
        first.resolve = done;
      });
    })
    .mockImplementationOnce((signal: AbortSignal) => {
      signals.push(signal);
      return Promise.resolve(
        page([task('fresh', 'Fresh', { next_run: at(26, 11) })]),
      );
    });
  const view = (refreshKey: string) => (
    <MemoryRouter>
      <OverviewHome
        conversations={[]}
        setup={null}
        monitor={null}
        loadTasks={loadTasks}
        now={now}
        refreshKey={refreshKey}
        {...handlers}
      />
    </MemoryRouter>
  );
  const { rerender } = render(view('session-a'));
  rerender(view('session-a'));
  expect(loadTasks).toHaveBeenCalledTimes(1);
  rerender(view('session-b'));
  expect(loadTasks).toHaveBeenCalledTimes(2);
  expect(signals[0].aborted).toBe(true);
  await vi.waitFor(() => expect(summary()).toBe('Next: Fresh in 2 hours.'));
  await act(async () => {
    first.resolve(page([task('stale', 'Stale', { next_run: at(26, 10) })]));
  });
  expect(summary()).toBe('Next: Fresh in 2 hours.');
});

it('does not start a clock timer when the caller supplies the time', () => {
  const setInterval = vi.spyOn(window, 'setInterval');
  show();
  expect(setInterval).not.toHaveBeenCalledWith(expect.any(Function), 60_000);
});

it('advances its own clock every minute when no time is supplied', () => {
  vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] });
  try {
    vi.setSystemTime(new Date(2026, 8, 26, 11, 59, 30));
    render(
      <MemoryRouter>
        <OverviewHome
          conversations={[]}
          setup={null}
          monitor={null}
          loadTasks={() => new Promise<TaskSummaryPage>(() => {})}
          {...handlers}
        />
      </MemoryRouter>,
    );
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(
      'Good morning',
    );
    act(() => {
      vi.advanceTimersByTime(60_000);
    });
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(
      'Good afternoon',
    );
  } finally {
    vi.useRealTimers();
  }
});

it('offers choosing a folder for a workflow its removed code folder stopped (N9)', async () => {
  render(
    <MemoryRouter>
      <OverviewHome
        conversations={[]}
        setup={setupSnapshot()}
        monitor={null}
        loadApprovals={vi.fn().mockResolvedValue(approvals())}
        loadAttention={attention(
          problem({
            id: 'workflow:wf-landing',
            title: 'Landing checks needs a code folder',
            detail:
              "Its code folder isn't a code folder any more, so it didn't run. Choose another.",
            place: 'workflows',
            fix: fix({
              kind: 'choose_folder',
              href: '/?tab=workflows&workflow=wf-landing&fix=folder',
              name: 'Landing checks',
            }),
          }),
        )}
        now={now}
        {...handlers}
      />
    </MemoryRouter>,
  );
  expect(
    await screen.findByText('Landing checks needs a code folder'),
  ).toBeVisible();
  expect(screen.getByRole('link', { name: 'Choose a folder' })).toHaveAttribute(
    'href',
    '/?tab=workflows&workflow=wf-landing&fix=folder',
  );
});

// Last in this file: it gives the window live updates.
it('reads the checks again once an approval is answered, so the Workflows warning leaves Today at once (B414)', async () => {
  const frames: ((frame: LiveFrame) => void)[] = [];
  const live = new LiveUpdates(
    {
      async *observeLive(signal: AbortSignal) {
        while (!signal.aborted)
          yield await new Promise<LiveFrame>((resolve) => frames.push(resolve));
      },
    },
    () => Promise.resolve(),
  );
  const send = (revision: number, approvals: number) =>
    frames.shift()?.({
      epoch: 'server-a',
      revision,
      topics: {
        conversations: 0,
        runs: 0,
        approvals,
        helpers: 0,
        processes: 0,
        monitor: 0,
        models: 0,
        learning: 0,
      },
    });
  const workflows = (status: 'ok' | 'warn', waiting: string) =>
    check({
      id: 'workflows',
      name: 'Workflows',
      status,
      detail: `0 scheduled · 0 running · ${waiting} waiting`,
      settings_tab: '',
    });
  const loadHealth = vi
    .fn()
    .mockResolvedValueOnce({
      schema_version: 1,
      hourly_network_checks: true,
      checks: [workflows('warn', '1 approval')],
    })
    .mockResolvedValue({
      schema_version: 1,
      hourly_network_checks: true,
      checks: [workflows('ok', '0 approvals')],
    });
  provideLive(live);
  live.start();
  try {
    show({ loadHealth });
    const today = await screen.findByRole('list', { name: 'Today' });
    expect(
      within(today).getByText(
        'Workflows: 0 scheduled · 0 running · 1 approval waiting',
      ),
    ).toBeVisible();
    await waitFor(() => expect(frames).toHaveLength(1));
    act(() => void send(1, 0));
    await waitFor(() => expect(live.connected).toBe(true));

    // The workflow's approval was answered, here or anywhere else.
    await waitFor(() => expect(frames).toHaveLength(1));
    act(() => void send(2, 1));

    await waitFor(() =>
      expect(screen.queryByRole('list', { name: 'Today' })).toBeNull(),
    );
    expect(loadHealth).toHaveBeenCalledTimes(2);
  } finally {
    live.stop();
  }
});

it('Review shows each post or email waiting to go out in full, sets one aside, and cancels a scheduled post (G3)', async () => {
  runtime.approval.mockImplementation(async (id: string) => ({
    id,
    status: 'pending',
    revision: '0',
    nonce: `nonce-${id}`,
    policy_revision: '1',
    action_label: id === 'approval-post' ? 'x_post' : 'send_gmail_message',
    question:
      id === 'approval-post'
        ? 'Post to X as @rowbot_ai?'
        : 'Send an email to Riverside Flour?',
    reason: 'To orders@riverside.example: Reorder for next week: 40 kg rye',
    x_post:
      id === 'approval-post'
        ? {
            account_id: '111',
            username: 'rowbot_ai',
            action: 'post',
            text: 'Row-Bot 5.3.1 is out.',
            post_at: '2026-09-26T13:00',
          }
        : null,
  }));
  const cancel = vi.fn().mockResolvedValue({ cancelled: true });
  show({
    loadApprovals: vi
      .fn()
      .mockResolvedValue(
        approvals(
          approval({ id: 'approval-post', goes_out: 'post', title: 'Daily X' }),
          approval({ goes_out: 'email' }),
          approval({ id: 'approval-file', title: 'Delete notes.txt' }),
        ),
      ),
    loadScheduledPosts: vi.fn().mockResolvedValue({
      schema_version: 1,
      items: [
        {
          id: 'xs-0123456789ab',
          account_id: '111',
          username: 'rowbot_ai',
          action: 'post',
          text: 'Morning post about local AI.',
          post_at: '2026-09-26T18:00',
          media: [
            {
              name: 'demo.mp4',
              size: 2048,
              sha256: '0123456789ab',
              kind: 'video' as const,
              silent: true,
              ref: 'conversation-a:00000000-0000-4000-8000-000000000001',
              mime: 'video/mp4',
            },
          ],
        },
        {
          id: 'xs-0123456789ac',
          account_id: '111',
          username: 'rowbot_ai',
          action: 'post',
          text: 'Evening post with a card.',
          post_at: '2026-09-26T19:00',
          media: [
            {
              name: 'launch-card.png',
              size: 4096,
              sha256: '0123456789ac',
              kind: 'image' as const,
              thumbnail: 'data:image/jpeg;base64,AAAA',
              ref: 'xpost:00000000-0000-4000-8000-000000000002',
              mime: 'image/png',
            },
            {
              name: 'old-card.png',
              size: 0,
              sha256: '0123456789ad',
              kind: 'image' as const,
              missing: true,
              mime: 'image/png',
            },
          ],
        },
      ],
    }),
    onCancelScheduledPost: cancel,
  });
  const review = await screen.findByRole('list', {
    name: 'Waiting to go out',
  });
  // Needs you keeps one row for them, and the approval that isn't going out.
  expect(
    await screen.findByRole('button', { name: 'Go to Review' }),
  ).toHaveTextContent('1 post and 1 email to review');
  expect(within(list('Needs you')).getByText('Delete notes.txt')).toBeVisible();
  const post = await within(review).findByRole('complementary', {
    name: 'Approval required: Post to X as @rowbot_ai?',
  });
  expect(within(post).getByText('Row-Bot 5.3.1 is out.')).toBeVisible();
  expect(within(post).getByText(/^Goes out at/)).toBeVisible();
  expect(
    within(post).getByRole('button', { name: 'Approve for then' }),
  ).not.toHaveAttribute('aria-keyshortcuts');
  await within(review).findByRole('complementary', {
    name: 'Approval required: Send an email to Riverside Flour?',
  });

  await userEvent.click(
    within(post).getByRole('button', { name: 'More choices' }),
  );
  await userEvent.click(screen.getByRole('menuitem', { name: 'Not now' }));
  expect(within(review).getAllByRole('complementary')).toHaveLength(1);
  expect(
    screen.getByRole('button', { name: /1 set aside · Show/ }),
  ).toBeVisible();

  const scheduled = list('Scheduled posts');
  expect(
    within(scheduled).getAllByText(/^Today, .* · @rowbot_ai$/),
  ).toHaveLength(2);
  // Its video plays silent on X too: said before it goes (3 Nov).
  expect(within(scheduled).getByText('Its video has no sound')).toBeVisible();
  // Its video opens full size from here, to check before it goes.
  expect(
    within(scheduled).getByRole('button', { name: 'Open demo.mp4' }),
  ).toBeVisible();
  // A picture from this computer opens too, shown small; one gone from the
  // computer says so, and is no button that does nothing.
  expect(
    within(scheduled).getByRole('button', { name: 'Open launch-card.png' }),
  ).toBeVisible();
  expect(
    within(scheduled).getByRole('img', {
      name: 'old-card.png: file no longer on this computer',
    }),
  ).toBeVisible();
  expect(
    within(scheduled).getByText('File no longer on this computer'),
  ).toBeVisible();
  expect(
    within(scheduled).queryByRole('button', { name: 'Open old-card.png' }),
  ).toBeNull();
  await act(async () => {
    fireEvent.click(
      within(scheduled).getAllByRole('button', { name: 'Cancel this post' })[0],
    );
  });
  expect(cancel).toHaveBeenCalledWith('xs-0123456789ab');
  expect(screen.queryByRole('button', { name: 'Open demo.mp4' })).toBeNull();
});

it('shows a post approved for later once the chat that keeps it has finished (G3)', async () => {
  // Approving clears the approval at once; the chat's turn carries on and keeps
  // the post for its time slot a moment later (CI 4 Dec: the list stayed empty).
  const kept = {
    id: 'xs-0123456789ab',
    account_id: '111',
    username: 'rowbot_ai',
    action: 'post' as const,
    text: 'Row-Bot 5.3 is out.',
    post_at: '2026-09-26T21:00',
    media: [],
    status: 'scheduled' as const,
  };
  const loadScheduledPosts = vi
    .fn()
    .mockResolvedValueOnce({ schema_version: 1, items: [] })
    .mockResolvedValue({ schema_version: 1, items: [kept] });
  const working = conversation('chat-later', 'Post it later', {
    activity_state: 'active',
  });
  const { rerender } = show({ conversations: [working], loadScheduledPosts });
  await waitFor(() => expect(loadScheduledPosts).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole('list', { name: 'Scheduled posts' })).toBeNull();

  rerender(
    <MemoryRouter>
      <OverlayProvider>
        <OverviewHome
          conversations={[{ ...working, activity_state: undefined }]}
          setup={null}
          monitor={null}
          now={now}
          {...handlers}
          loadScheduledPosts={loadScheduledPosts}
        />
      </OverlayProvider>
    </MemoryRouter>,
  );
  const scheduled = await screen.findByRole('list', {
    name: 'Scheduled posts',
  });
  expect(within(scheduled).getByText('Row-Bot 5.3 is out.')).toBeVisible();
});

it('edits a scheduled post in place: its text and which pictures go, at the same time', async () => {
  const edit = vi.fn().mockResolvedValue({ edited: true });
  const waiting = {
    id: 'xs-0123456789ab',
    account_id: '111',
    username: 'rowbot_ai',
    name: 'Row-Bot',
    limit: 280,
    action: 'post' as const,
    text: 'Tonight’s chart',
    post_at: '2026-09-26T21:00',
    media: [
      {
        name: 'chart.png',
        size: 4096,
        sha256: 'c89670e22e36',
        kind: 'image' as const,
      },
      {
        name: 'photo.png',
        size: 2048,
        sha256: 'ab12cd34ef56',
        kind: 'image' as const,
      },
    ],
    status: 'scheduled' as const,
  };
  show({
    loadScheduledPosts: vi.fn().mockResolvedValue({
      schema_version: 1,
      items: [waiting],
    }),
    onEditScheduledPost: edit,
  });
  const scheduled = await screen.findByRole('list', {
    name: 'Scheduled posts',
  });
  fireEvent.click(
    within(scheduled).getByRole('button', { name: 'Edit this post' }),
  );
  const box = within(scheduled).getByRole('textbox', {
    name: 'Edit the post as @rowbot_ai',
  });
  expect(within(scheduled).getByText('15 of 280')).toBeVisible();
  fireEvent.change(box, { target: { value: 'x'.repeat(281) } });
  expect(
    within(scheduled).getByRole('button', { name: 'Save edits' }),
  ).toBeDisabled();
  fireEvent.change(box, {
    target: { value: 'Tonight’s chart, with the photo' },
  });
  fireEvent.click(
    within(scheduled).getByRole('button', { name: 'Remove chart.png' }),
  );
  await act(async () => {
    fireEvent.click(
      within(scheduled).getByRole('button', { name: 'Save edits' }),
    );
  });

  expect(edit).toHaveBeenCalledWith('xs-0123456789ab', {
    text: 'Tonight’s chart, with the photo',
    media: ['ab12cd34ef56'],
  });
  const [row] = within(scheduled).getAllByRole('listitem');
  expect(row).toHaveTextContent('Tonight’s chart, with the photo');
  expect(
    within(scheduled).queryByRole('textbox', { name: /Edit the post/ }),
  ).toBeNull();
});

it('keeps a scheduled post that didn’t go out in Review, with why, Try again, without the picture and Dismiss', async () => {
  const retry = vi.fn().mockResolvedValue({ retried: true });
  const dismiss = vi.fn().mockResolvedValue({ cancelled: true });
  const failed = {
    id: 'xs-0123456789ab',
    account_id: '111',
    username: 'rowbot_ai',
    action: 'post' as const,
    text: 'Row-Bot can keep a project lead’s update format.',
    post_at: '2026-09-26T12:00',
    media: [
      {
        name: 'memory.png',
        size: 57246,
        sha256: 'c89670e22e36',
        kind: 'image' as const,
      },
    ],
    status: 'failed' as const,
    reason:
      'Uploading memory.png to X failed (start), so nothing was posted. X refused it (403): Missing required scope.',
  };
  show({
    loadScheduledPosts: vi.fn().mockResolvedValue({
      schema_version: 1,
      items: [failed, { ...failed, id: 'xs-ba9876543210', media: [] }],
    }),
    onRetryScheduledPost: retry,
    onCancelScheduledPost: dismiss,
  });
  const rows = await screen.findByRole('list', {
    name: "Posts that didn't go out",
  });
  const [withPicture, textOnly] = within(rows).getAllByRole('listitem');
  expect(withPicture).toHaveTextContent(/· @rowbot_ai/);
  expect(withPicture).toHaveTextContent(
    'X refused it (403): Missing required scope.',
  );
  expect(screen.queryByRole('list', { name: 'Scheduled posts' })).toBeNull();
  // Without the picture is offered only where there is one.
  expect(
    within(textOnly).queryByRole('button', {
      name: 'Post it now without the picture',
    }),
  ).toBeNull();
  await act(async () => {
    fireEvent.click(
      within(withPicture).getByRole('button', {
        name: 'Post it now without the picture',
      }),
    );
  });
  expect(retry).toHaveBeenCalledWith('xs-0123456789ab', true);
  await act(async () => {
    fireEvent.click(
      within(textOnly).getByRole('button', { name: 'Try again now' }),
    );
  });
  expect(retry).toHaveBeenCalledWith('xs-ba9876543210', false);
  expect(
    screen.queryByRole('list', { name: "Posts that didn't go out" }),
  ).toBeNull();
  expect(dismiss).not.toHaveBeenCalled();
});

const GUIDE = 'https://row-bot.ai/docs/operations/hosting#memory';
/** U8: what the server says after Row-Bot restarted for lack of memory on a 2 GB pod. */
function outOfMemory(host: boolean): AttentionProblem {
  return {
    id: 'memory:restarted',
    title: 'Row-Bot restarted because the server ran out of memory',
    detail: `Your server has 2 GB. Local speech-to-text together with the search model and browser needs about 3.2 GB. ${host ? 'Make the pod 4 GB in PikaPods' : 'Give the server 4 GB'}, or use cloud speech-to-text.`,
    place: 'memory',
    fix: null,
    links: [
      { label: 'How to resize', url: GUIDE },
      ...(host
        ? [
            {
              label: 'Manage your pod in PikaPods',
              url: 'https://www.pikapods.com/pods',
            },
          ]
        : []),
    ],
  };
}

it('says Row-Bot restarted for lack of memory, how to resize and how to dismiss it (U8)', async () => {
  const loadAttention = vi
    .fn()
    .mockResolvedValueOnce({
      schema_version: 1,
      update: null,
      problems: [outOfMemory(true)],
    })
    .mockResolvedValue({ schema_version: 1, update: null, problems: [] });
  show({ loadAttention });
  const needs = await screen.findByRole('list', { name: 'Needs you' });
  await within(needs).findByText(
    'Row-Bot restarted because the server ran out of memory',
  );
  expect(needs).toHaveTextContent(
    'Your server has 2 GB. Local speech-to-text together with the search model and browser needs about 3.2 GB. Make the pod 4 GB in PikaPods, or use cloud speech-to-text.',
  );
  // How to resize: the guide and the host's own page, each in a new tab.
  for (const [name, href] of [
    ['How to resize', GUIDE],
    ['Manage your pod in PikaPods', 'https://www.pikapods.com/pods'],
  ]) {
    const link = within(needs).getByRole('link', { name });
    expect(link).toHaveAttribute('href', href);
    expect(link).toHaveAttribute('target', '_blank');
  }
  expect(
    within(needs).getByRole('link', { name: 'Use cloud speech-to-text' }),
  ).toHaveAttribute('href', '/settings/voice#talk');
  fireEvent.click(
    within(needs).getByRole('button', {
      name: 'Open Row-Bot restarted because the server ran out of memory',
    }),
  );
  expect(handlers.onOpenTab).toHaveBeenCalledWith('monitor');

  fireEvent.click(within(needs).getByRole('button', { name: 'Dismiss' }));
  expect(runtime.dismissMemoryNotice).toHaveBeenCalledOnce();
  await vi.waitFor(() =>
    expect(
      screen.queryByText(
        'Row-Bot restarted because the server ran out of memory',
      ),
    ).toBeNull(),
  );
  expect(loadAttention).toHaveBeenCalledTimes(2);
  expect(summary()).toBe('All quiet.');
});

it('without a known host the memory notice links only the guide, and only to web pages (U8)', async () => {
  const notice = outOfMemory(false);
  show({
    loadAttention: attention({
      ...notice,
      links: [
        ...(notice.links ?? []),
        { label: 'Open a script', url: 'javascript:alert(1)' },
      ],
    }),
  });
  const needs = await screen.findByRole('list', { name: 'Needs you' });
  await within(needs).findByText(/Give the server 4 GB/);
  expect(
    within(needs).getByRole('link', { name: 'How to resize' }),
  ).toBeVisible();
  expect(
    within(needs).queryByRole('link', { name: /Manage your pod/ }),
  ).toBeNull();
  expect(
    within(needs).queryByRole('link', { name: 'Open a script' }),
  ).toBeNull();
  expect(summary()).toBe('1 thing needs you.');
});

it('offers the draft and the post, never Try again, for a reply X takes only from its own app', async () => {
  const retry = vi.fn();
  const target = 'https://x.com/i/status/1900000000000000001';
  show({
    loadScheduledPosts: vi.fn().mockResolvedValue({
      schema_version: 1,
      items: [
        {
          id: 'xs-0123456789ab',
          account_id: '222',
          username: 'sidd',
          action: 'reply' as const,
          text: 'Row-Bot keeps it local.',
          target_url: target,
          post_at: '2026-09-26T12:00',
          status: 'by_hand' as const,
          reason:
            'Nothing was sent to X: X allows this reply only from its own app or website.',
        },
      ],
    }),
    onRetryScheduledPost: retry,
    onCancelScheduledPost: vi.fn(),
  });
  const rows = await screen.findByRole('list', {
    name: "Posts that didn't go out",
  });
  const [row] = within(rows).getAllByRole('listitem');
  expect(row).toHaveTextContent('Row-Bot keeps it local.');
  expect(row).toHaveTextContent('only from its own app or website');
  expect(
    within(row).queryByRole('button', { name: 'Try again now' }),
  ).toBeNull();
  await act(async () => {
    fireEvent.click(
      within(row).getByRole('button', { name: 'Copy the draft' }),
    );
  });
  expect(platform.writeClipboard).toHaveBeenCalledWith(
    'Row-Bot keeps it local.',
  );
  expect(within(row).getByRole('button', { name: 'Copied' })).toBeVisible();
  fireEvent.click(
    within(row).getByRole('button', { name: 'Open the post on X' }),
  );
  expect(platform.openExternal).toHaveBeenCalledWith(target);
  expect(within(row).getByRole('button', { name: 'Dismiss' })).toBeVisible();
  expect(retry).not.toHaveBeenCalled();
});

// The phone's Home (C1, D2–D4, D13) ------------------------------------------

/** A window under 768px: the phone layout. */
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

const voice = { dictate: true, talk: true };

it('a phone shows Needs you with Approve and Deny, then Now and Recent, over the docked Ask box', async () => {
  textRoom();
  onPhone();
  proactive.on = true;
  const forYou = vi.fn(() => <section aria-label="For you" />);
  const offer = vi.fn((waiting: number) => (
    <p aria-label="Notifications offer">{waiting} waiting</p>
  ));
  runtime.approval.mockResolvedValue({
    id: 'approval-mail',
    status: 'pending',
    revision: '0',
    nonce: 'nonce-mail',
    policy_revision: '1',
    action_label: 'send_gmail_message',
    reason: 'To orders@riverside.example',
  });
  show({
    conversations: [
      conversation('chat-a', 'Research sprint', {
        generation_state: [generation('running')],
        updated_at: at(26, 9, 20),
      }),
      conversation('chat-b', 'Menu ideas', { updated_at: at(25, 18) }),
    ],
    loadApprovals: vi.fn().mockResolvedValue(approvals(approval())),
    loadAttention: attention(),
    loadTasks: vi
      .fn()
      .mockResolvedValue(
        page([task('digest', 'Morning digest', { next_run: at(26, 10) })]),
      ),
    monitor: learned(12),
    setup: setupSnapshot(),
    onNewResource: handlers.onNewResource,
    forYou,
    notificationsOffer: offer,
    voice,
  });
  expect(
    await screen.findByRole('button', { name: 'Approve: Send an email?' }),
  ).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Deny: Send an email?' }),
  ).toBeVisible();
  expect(sections()).toEqual(['Needs you1', 'Now', 'Recent']);
  expect(buttonNames('Now')).toEqual(['Open Research sprint']);
  expect(within(list('Now')).getByText('Writing a reply')).toBeVisible();
  expect(buttonNames('Recent')).toEqual(['Open Menu ideas']);
  // In context (D13): the offer comes under Needs you, given what waits.
  expect(screen.getByLabelText('Notifications offer')).toHaveTextContent(
    '1 waiting',
  );
  // What waits For you comes before Recent; Today, Explore and quick starts stay off the phone.
  expect(
    screen
      .getByRole('region', { name: 'For you' })
      .compareDocumentPosition(screen.getByRole('region', { name: 'Recent' })) &
      Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(screen.queryByRole('region', { name: 'Today' })).toBeNull();
  expect(screen.queryByRole('region', { name: 'Explore' })).toBeNull();
  expect(screen.queryByRole('group', { name: 'Quick starts' })).toBeNull();
  // One Ask box, docked last.
  const ask = screen.getByRole('textbox', { name: 'Ask Row-Bot' });
  expect(ask.closest('.phone-home-dock')).not.toBeNull();
  expect(screen.getAllByRole('textbox', { name: 'Ask Row-Bot' })).toHaveLength(
    1,
  );
  proactive.on = false;
});

it('a phone approves from Home in one tap, through approval.resolve', async () => {
  onPhone();
  const loadApprovals = vi.fn().mockResolvedValue(approvals(approval()));
  runtime.approval.mockResolvedValue({
    id: 'approval-mail',
    status: 'pending',
    revision: 'rev-3',
    nonce: 'nonce-3',
    policy_revision: '1',
    action_label: 'send_gmail_message',
  });
  show({ loadApprovals, loadAttention: attention() });
  await userEvent.click(
    await screen.findByRole('button', { name: 'Approve: Send an email?' }),
  );
  expect(runtime.intent).toHaveBeenCalledWith(
    'approval-mail',
    'approval.resolve',
    { decision: 'approve', nonce: 'nonce-3' },
    'rev-3',
  );
  // Needs you reads again at once.
  await waitFor(() =>
    expect(loadApprovals.mock.calls.length).toBeGreaterThan(1),
  );
});

it('the docked Ask box: + opens a new chat to add to, mic and Talk start voice in one tap, typing offers Start chat', async () => {
  onPhone();
  show({ voice });
  const controls = () =>
    within(
      screen.getByRole('textbox', { name: 'Ask Row-Bot' }).closest('form')!,
    )
      .getAllByRole('button')
      .map((button) => button.getAttribute('aria-label'));
  expect(controls()).toEqual([
    'Add photos or files in a new chat',
    'Dictate in a new chat',
    'Talk',
  ]);
  await userEvent.click(screen.getByRole('button', { name: 'Talk' }));
  expect(handlers.onAsk).toHaveBeenLastCalledWith('', {
    send: false,
    voice: 'talk',
  });
  await userEvent.click(
    screen.getByRole('button', { name: 'Dictate in a new chat' }),
  );
  expect(handlers.onAsk).toHaveBeenLastCalledWith('', {
    send: false,
    voice: 'dictate',
  });
  await userEvent.click(
    screen.getByRole('button', { name: 'Add photos or files in a new chat' }),
  );
  expect(handlers.onAsk).toHaveBeenLastCalledWith('', { send: false });

  await userEvent.type(
    screen.getByRole('textbox', { name: 'Ask Row-Bot' }),
    'Plan Friday',
  );
  expect(controls()).toEqual([
    'Add photos or files in a new chat',
    'Start chat',
  ]);
  await userEvent.click(screen.getByRole('button', { name: 'Start chat' }));
  expect(handlers.onAsk).toHaveBeenLastCalledWith('Plan Friday');
});

it('the docked Ask box says when this host has no dictation or Talk', () => {
  onPhone();
  show({ voice: { dictate: false, talk: false } });
  expect(
    screen.getByRole('button', {
      name: voiceReasons.dictateOff,
    }),
  ).toBeDisabled();
  expect(
    screen.getByRole('button', { name: voiceReasons.talkOff }),
  ).toBeDisabled();
});

it('a phone shows an update as the sidebar would, until Remind me later', async () => {
  onPhone();
  const loadAttention = vi.fn().mockResolvedValue({
    schema_version: 1,
    problems: [],
    update: { version: '5.3.5', ready: false },
  });
  const first = show({ loadAttention });
  expect(
    await screen.findByRole('link', {
      name: 'Update to 5.3.5 available. Open Updates',
    }),
  ).toHaveAttribute('href', '/settings/updates');
  first.unmount();
  localStorage.setItem(
    'row-bot.update-reminder.v1',
    JSON.stringify({ version: '5.3.5', until: Date.now() + 60_000 }),
  );
  show({ loadAttention });
  await waitFor(() => expect(loadAttention).toHaveBeenCalled());
  expect(screen.queryByRole('link', { name: /Open Updates/ })).toBeNull();
  localStorage.clear();
});

it('a desktop keeps its Home: the Ask box in the greeting, quick starts, Today, no Now or dock', async () => {
  const offer = vi.fn(() => null);
  show({
    conversations: [
      conversation('chat-a', 'Research sprint', {
        generation_state: [generation('running')],
      }),
    ],
    loadApprovals: vi.fn().mockResolvedValue(approvals(approval())),
    loadAttention: attention(),
    onNewResource: handlers.onNewResource,
    notificationsOffer: offer,
    voice,
  });
  await screen.findByRole('button', {
    name: 'Review: Send an email to Riverside Flour',
  });
  expect(screen.getByRole('group', { name: 'Quick starts' })).toBeVisible();
  expect(sections()).toEqual(['Needs you1', 'Today']);
  expect(document.querySelector('.phone-home-dock')).toBeNull();
  expect(offer).toHaveBeenCalledWith(1);
});

/** Two chats at work, then four quiet ones, newest first. */
const busyChats = () => [
  conversation('work-1', 'Oat suppliers', {
    generation_state: [generation('running')],
    updated_at: at(26, 9, 25),
  }),
  conversation('work-2', 'Price check', {
    activity_state: 'active',
    updated_at: at(26, 9, 20),
  }),
  ...['Menu ideas', 'Shop rota', 'Flour order', 'Old plan'].map((title, day) =>
    conversation(`quiet-${day}`, title, { updated_at: at(25 - day, 12) }),
  ),
];

it('a phone counts the chats at work instead of saying all is quiet, and lists each once (U124)', async () => {
  onPhone();
  const { change } = show({ conversations: busyChats() });
  await vi.waitFor(() => expect(summary()).toBe('Working in 2 chats.'));
  expect(buttonNames('Now')).toEqual([
    'Open Oat suppliers',
    'Open Price check',
  ]);
  // The next ones take their place.
  expect(buttonNames('Recent')).toEqual([
    'Open Menu ideas',
    'Open Shop rota',
    'Open Flour order',
  ]);
  // Done, both are recent chats again.
  change({
    conversations: busyChats().map((row) => ({
      ...row,
      generation_state: [],
      activity_state: undefined,
    })),
  });
  await vi.waitFor(() => expect(summary()).toBe('All quiet.'));
  expect(screen.queryByRole('list', { name: 'Now' })).toBeNull();
  expect(buttonNames('Recent')).toEqual([
    'Open Oat suppliers',
    'Open Price check',
    'Open Menu ideas',
  ]);
});

it('a workflow at work is counted too, and what comes next is still said first (U124)', async () => {
  onPhone();
  const run = task('stock', 'Stock count', {
    active_run: {
      id: 'run-1',
      status: 'running',
      steps_done: 0,
      steps_total: 1,
      started_at: at(26, 9, 20),
    } as TaskSummary['active_run'],
  });
  const { change } = show({
    conversations: busyChats(),
    loadTasks: vi.fn().mockResolvedValue(page([run])),
  });
  await vi.waitFor(() => expect(summary()).toBe('3 things running.'));
  change({
    loadTasks: vi
      .fn()
      .mockResolvedValue(
        page([run, task('digest', 'Morning digest', { next_run: at(26, 10) })]),
      ),
  });
  await vi.waitFor(() =>
    expect(summary()).toBe('Next: Morning digest in 30 minutes.'),
  );
});

it('a desktop names one chat at work under Today, which opens it; several stay in Recent (U124)', async () => {
  const [one, , ...quiet] = busyChats();
  const { change } = show({ conversations: [one, ...quiet] });
  await vi.waitFor(() => expect(summary()).toBe('Working in 1 chat.'));
  expect(buttonNames('Today')).toEqual(['Open Oat suppliers']);
  expect(buttonNames('Recent')).not.toContain('Open Oat suppliers');
  fireEvent.click(screen.getByRole('button', { name: 'Open Oat suppliers' }));
  expect(handlers.onOpenConversation).toHaveBeenCalledWith('work-1');
  // Counted, not named: Recent is where each one opens.
  change({ conversations: busyChats() });
  await vi.waitFor(() => expect(summary()).toBe('Working in 2 chats.'));
  expect(buttonNames('Today')).toEqual(['Open Monitor: agents at work']);
  expect(buttonNames('Recent')).toEqual([
    'Open Oat suppliers',
    'Open Price check',
    'Open Menu ideas',
  ]);
});

it.each(['phone', 'desktop'])(
  'a chat that waits for the person is under Needs you only, on a %s (U124)',
  async (screenSize) => {
    if (screenSize === 'phone') onPhone();
    show({
      conversations: [
        conversation('ask', 'Trip plan', {
          activity_state: 'attention',
          updated_at: at(26, 9, 25),
        }),
        ...busyChats().slice(2),
      ],
    });
    await vi.waitFor(() => expect(summary()).toBe('1 thing needs you.'));
    expect(screen.getAllByText('Trip plan')).toHaveLength(1);
    expect(buttonNames('Recent')).toEqual([
      'Open Menu ideas',
      'Open Shop rota',
      'Open Flour order',
    ]);
  },
);

it('the desktop Ask box talks or dictates in a new chat, as the phone’s does, and typing offers Start chat', async () => {
  show({ voice });
  const controls = () =>
    within(
      screen.getByRole('textbox', { name: 'Ask Row-Bot' }).closest('form')!,
    )
      .getAllByRole('button')
      .map((button) => button.getAttribute('aria-label'));
  expect(controls()).toEqual([
    'Add files in a new chat',
    'Dictate in a new chat',
    'Talk in a new chat',
  ]);
  await userEvent.click(
    screen.getByRole('button', { name: 'Talk in a new chat' }),
  );
  expect(handlers.onAsk).toHaveBeenLastCalledWith('', {
    send: false,
    voice: 'talk',
  });
  await userEvent.click(
    screen.getByRole('button', { name: 'Dictate in a new chat' }),
  );
  expect(handlers.onAsk).toHaveBeenLastCalledWith('', {
    send: false,
    voice: 'dictate',
  });
  await userEvent.type(
    screen.getByRole('textbox', { name: 'Ask Row-Bot' }),
    'Plan Friday',
  );
  expect(controls()).toEqual(['Add files in a new chat', 'Start chat']);
});

it('the desktop Ask box says when this host can’t talk, and offers no dictation it lacks', () => {
  show({ voice: { dictate: false, talk: false } });
  expect(
    screen.getByRole('button', { name: voiceReasons.talkOff }),
  ).toBeDisabled();
  expect(
    screen.queryByRole('button', { name: 'Dictate in a new chat' }),
  ).toBeNull();
});
