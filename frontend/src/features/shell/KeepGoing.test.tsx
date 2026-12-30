import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import type { GoalPage, GoalSummary } from '../../api/types';
import { setServerUtcOffset } from '../../ui/format';
import { OverlayProvider } from '../../ui/overlays';
import KeepGoingRow, {
  doneWhen,
  keepGoingState,
  keepGoingUsage,
  resetKeepGoing,
  type KeepGoingIO,
} from './KeepGoing';

afterEach(() => {
  window.localStorage.clear();
  resetKeepGoing('conversation-a');
  resetKeepGoing('conversation-opening');
});

const goal: GoalSummary = {
  id: 'goal-1',
  scope: 'conversation',
  conversation_id: 'conversation-a',
  objective: 'Make the tests pass',
  status: 'active',
  revision: 'goal-r1',
  turns_used: 3,
  token_budget: 0,
  tokens_used: 0,
  started_at: '',
  last_progress: 'Fixed the parser',
  last_reason: 'One test still fails.',
  evidence: [],
  blockers: [],
  active_profile_id: '',
  done_means: 'Done when every test in tests/ passes',
  check: null,
};

function page(
  items: GoalSummary[] = [goal],
  spend: GoalPage['spend'] = null,
): GoalPage {
  return {
    schema_version: 1,
    scope: 'conversation',
    conversation_id: 'conversation-a',
    revision: 'page-r1',
    current_goal_id: items[0]?.id ?? null,
    current_revision: items[0]?.revision ?? 'none',
    items,
    total: items.length,
    next_cursor: null,
    check_place: {
      available: true,
      runs_in: "Row-Bot's workspace",
      suggestions: [],
    },
    spend,
  };
}

function io(first: GoalPage = page()) {
  const pages = [first];
  const api = {
    load: vi.fn(async () => pages.at(-1)!),
    review: vi.fn(async (_conversation: string, payload) => ({
      ...payload,
      schema_version: 1 as const,
      action_digest: 'digest',
      disclosures: [],
      review_id: 'review-1',
    })),
    execute: vi.fn(async (_conversation: string, command) => ({
      command_id: command.command_id,
      status: 'completed' as const,
    })),
    push: (next: GoalPage) => pages.push(next),
  };
  return api as KeepGoingIO & typeof api;
}

function show(
  api: KeepGoingIO,
  {
    running = false,
    activity = 'a',
    onStopTurn = vi.fn(),
    onLive = vi.fn(),
    resting = false,
    now,
  }: {
    running?: boolean;
    activity?: string;
    onStopTurn?: () => void;
    onLive?: (live: boolean) => void;
    resting?: boolean;
    now?: Date;
  } = {},
) {
  const element = (next: {
    running: boolean;
    activity: string;
    resting?: boolean;
  }) => (
    <OverlayProvider>
      <KeepGoingRow
        conversationId="conversation-a"
        activity={next.activity}
        running={next.running}
        ready
        io={api}
        onStopTurn={onStopTurn}
        onLive={onLive}
        resting={next.resting ?? resting}
        now={now}
      />
    </OverlayProvider>
  );
  const view = render(element({ running, activity }));
  return {
    ...view,
    update: (next: { running: boolean; activity: string; resting?: boolean }) =>
      view.rerender(element(next)),
  };
}

function checked(
  state: NonNullable<GoalSummary['check']>['state'],
  extra: Partial<GoalSummary> = {},
): GoalSummary {
  return {
    ...goal,
    check: {
      command: 'npm test',
      runs_in: "Row-Bot's workspace",
      state,
      result:
        state === 'passed' || state === 'failed' || state === 'error'
          ? {
              exit_code: state === 'passed' ? 0 : state === 'failed' ? 1 : null,
              started_at: '2026-11-15T14:02:00',
              finished_at: '2026-11-15T14:05:00',
              duration_seconds: 180,
              output_tail:
                state === 'failed' ? 'FAIL tests/parser.test.ts' : '',
            }
          : null,
    },
    ...extra,
  };
}

it('names what a run is doing, and pulses only while a turn runs (B123)', () => {
  expect(keepGoingState(goal, true)).toMatchObject({
    label: 'Keeping going',
    pulse: true,
  });
  expect(keepGoingState(goal, false).pulse).toBeFalsy();
  expect(keepGoingState({ status: 'waiting_approval' }, false).label).toBe(
    'Waiting for your approval',
  );
  expect(keepGoingState({ status: 'blocked' }, false).label).toBe('Needs you');
  expect(keepGoingState({ status: 'paused' }, false).label).toBe('Handed back');
});

it('rests while the chat waits for something it set, and goes on when it wakes (5.6 K2)', async () => {
  const api = io();
  const view = show(api, { resting: true });

  const row = await screen.findByRole('region', { name: 'Keep going' });
  expect(row).toHaveTextContent('Resting');
  expect(row).not.toHaveTextContent('Keeping going');
  expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled();

  // The wait wakes the chat: its turn runs and the run is going again.
  view.update({ running: true, activity: 'b', resting: true });
  expect(row).toHaveTextContent('Keeping going');
  expect(row).not.toHaveTextContent('Resting');
});

it('shows time, tokens and what it costs: free here, a plan, or about a price', () => {
  const now = new Date('2026-12-22T15:42:00');
  const running = {
    ...goal,
    started_at: '2026-12-22T15:00:00',
    tokens_used: 180_000,
  };
  expect(
    keepGoingUsage(running, { billing: 'paid', cost_usd: 1.2 }, now),
  ).toEqual(['42 min', '180K tokens', 'about $1.20']);
  expect(
    keepGoingUsage(
      running,
      { billing: 'local', cost_usd: null, on_this_computer: true },
      now,
    ),
  ).toEqual(['42 min', '180K tokens', 'On this computer · free']);
  // The person's own server on another computer: free, and not here.
  expect(
    keepGoingUsage(
      running,
      { billing: 'local', cost_usd: null, on_this_computer: false },
      now,
    ),
  ).toEqual(['42 min', '180K tokens', 'free']);
  expect(
    keepGoingUsage(running, { billing: 'plan', cost_usd: null }, now),
  ).toEqual(['42 min', '180K tokens', "uses your plan's allowance"]);
  // No price known: tokens only, never a made-up cost.
  expect(
    keepGoingUsage(running, { billing: 'paid', cost_usd: null }, now),
  ).toEqual(['42 min', '180K tokens']);
  expect(
    keepGoingUsage(running, { billing: 'paid', cost_usd: 0.004 }, now),
  ).toEqual(['42 min', '180K tokens', 'under $0.01']);
  // Handed back, it isn't running: its tokens still show.
  expect(
    keepGoingUsage(
      { ...running, status: 'completed', tokens_used: 950 },
      null,
      now,
    ),
  ).toEqual(['950 tokens']);
  // M11: started a minute ago on a server eight hours behind is a minute old.
  const minuteOld = new Date('2026-11-16T17:03:00Z');
  setServerUtcOffset(-480);
  try {
    expect(
      keepGoingUsage(
        {
          ...running,
          tokens_used: 0,
          started_at: '2026-11-16T09:01:58.325300',
        },
        null,
        minuteOld,
      ),
    ).toEqual(['1 min']);
  } finally {
    setServerUtcOffset(null);
  }
});

it('reads "Done when" whether or not Row-Bot wrote the words', () => {
  expect(doneWhen('Done when every test passes')).toBe(
    'Done when every test passes',
  );
  expect(doneWhen('every test passes')).toBe('Done when: every test passes');
  expect(doneWhen('  ')).toBe('');
});

it.each([
  [
    // 5.5's own words, kept in the data (U53).
    "Row-Bot couldn't check this goal's progress 3 times in a row, so it paused instead of going on unchecked. Resume to try again.",
    "Row-Bot couldn't check this goal's progress 3 times in a row, so it paused instead of going on unchecked. Press Keep going to try again.",
  ],
  [
    'Used its budget of 5,000 tokens. Resume to keep going.',
    'Used its budget of 5,000 tokens. Press Keep going to go on.',
  ],
  [
    "The provider's usage limit stopped the goal. Resume it once the limit resets.",
    "The provider's usage limit stopped the goal. Press Keep going once the limit resets.",
  ],
  // The task's own words about resuming stay.
  ['Resume the upload by hand first.', 'Resume the upload by hand first.'],
])('names its own button in a stored reason: %s', async (stored, said) => {
  const paused = { ...goal, status: 'paused' as const, last_reason: stored };
  show(io(page([paused])));
  expect(await screen.findByText(said)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Keep going' })).toBeVisible();
});

it('shows one row while a run goes on, and nothing without one', async () => {
  const onLive = vi.fn();
  show(io(page([], null)), { onLive });
  await waitFor(() => expect(onLive).toHaveBeenLastCalledWith(false));
  expect(screen.queryByRole('region', { name: 'Keep going' })).toBeNull();
  // A stopped run leaves no row.
  resetKeepGoing('conversation-a');
  show(io(page([{ ...goal, status: 'cleared' }])));
  await waitFor(() =>
    expect(screen.queryByRole('region', { name: 'Keep going' })).toBeNull(),
  );
});

it('shows a finished run as Done with why, until the person closes it', async () => {
  const onLive = vi.fn();
  const done = {
    ...goal,
    status: 'completed' as const,
    last_reason: 'All 12 tests pass.',
    finished_at: new Date(Date.now() - 60 * 60_000).toISOString(),
  };
  const first = show(
    io(
      page([done], {
        billing: 'local',
        cost_usd: null,
        on_this_computer: true,
      }),
    ),
    { onLive },
  );
  const row = await screen.findByRole('region', { name: 'Keep going' });
  expect(row).toHaveTextContent('Done');
  expect(row).toHaveTextContent('On this computer · free');
  expect(row).toHaveTextContent('All 12 tests pass.');
  // Done is not a run going on: the ∞ comes back and nothing can be stopped.
  expect(onLive).toHaveBeenLastCalledWith(false);
  expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /Done/ }));
  expect(screen.queryByRole('button', { name: 'Change Done when' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  expect(screen.queryByRole('region', { name: 'Keep going' })).toBeNull();
  // Closed stays closed when the chat opens again.
  first.unmount();
  resetKeepGoing('conversation-a');
  const again = show(io(page([done])));
  await waitFor(() =>
    expect(screen.queryByRole('region', { name: 'Keep going' })).toBeNull(),
  );
  // A run done days ago shows no row either.
  again.unmount();
  window.localStorage.clear();
  resetKeepGoing('conversation-a');
  show(
    io(
      page([
        {
          ...done,
          id: 'goal-old',
          finished_at: new Date(
            Date.now() - 4 * 24 * 60 * 60_000,
          ).toISOString(),
        },
      ]),
    ),
  );
  await waitFor(() =>
    expect(screen.queryByRole('region', { name: 'Keep going' })).toBeNull(),
  );
});

it('says how long, how many tokens and the cost on its row', async () => {
  const onLive = vi.fn();
  show(
    io(
      page(
        [{ ...goal, started_at: '2026-12-22T15:00:00', tokens_used: 180_000 }],
        { billing: 'paid', cost_usd: 1.2 },
      ),
    ),
    { now: new Date('2026-12-22T15:42:00'), onLive, running: true },
  );
  const row = await screen.findByRole('region', { name: 'Keep going' });
  expect(row).toHaveTextContent('Keeping going');
  expect(row).toHaveTextContent('42 min · 180K tokens · about $1.20');
  expect(onLive).toHaveBeenLastCalledWith(true);
});

it('Stop ends the run and the turn it is running, without a dialog', async () => {
  const api = io();
  const onStopTurn = vi.fn();
  show(api, { running: true, onStopTurn });
  fireEvent.click(await screen.findByRole('button', { name: 'Stop' }));
  expect(onStopTurn).toHaveBeenCalledOnce();
  await waitFor(() => expect(api.execute).toHaveBeenCalledOnce());
  expect(api.review).toHaveBeenCalledWith(
    'conversation-a',
    expect.objectContaining({ operation: 'clear' }),
  );
  expect(screen.queryByRole('dialog')).toBeNull();
});

it('says why it handed back, and Keep going wakes it', async () => {
  const api = io(
    page([
      {
        ...goal,
        status: 'paused',
        last_reason: 'Now keeps going until done; no turn or time limit.',
      },
    ]),
  );
  show(api);
  expect(await screen.findByText('Handed back')).toBeVisible();
  expect(
    screen.getByText('Now keeps going until done; no turn or time limit.'),
  ).toBeVisible();
  api.push(page([{ ...goal, revision: 'goal-r2' }]));
  fireEvent.click(screen.getByRole('button', { name: 'Keep going' }));
  await waitFor(() =>
    expect(api.review).toHaveBeenCalledWith(
      'conversation-a',
      expect.objectContaining({ operation: 'resume' }),
    ),
  );
  expect(await screen.findByText('Keeping going')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Keep going' })).toBeNull();
});

it('opens to Done when, which the person can change', async () => {
  const user = userEvent.setup();
  const api = io();
  show(api);
  await user.click(
    await screen.findByRole('button', { name: /Keeping going/ }),
  );
  expect(
    screen.getByText('Done when every test in tests/ passes'),
  ).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Change Done when' }));
  const field = screen.getByRole('textbox', { name: 'Done when' });
  expect(field).toHaveFocus();
  await user.clear(field);
  await user.type(field, 'the parser tests pass{Enter}');
  await waitFor(() =>
    expect(api.review).toHaveBeenCalledWith(
      'conversation-a',
      expect.objectContaining({
        operation: 'edit',
        done_means: 'the parser tests pass',
        reason: null,
      }),
    ),
  );
  await waitFor(() =>
    expect(screen.queryByRole('textbox', { name: 'Done when' })).toBeNull(),
  );
});

it('changes the run as it is now, though a step moved it on since the row was read', async () => {
  const user = userEvent.setup();
  const api = io();
  show(api, { running: true });
  await user.click(
    await screen.findByRole('button', { name: /Keeping going/ }),
  );
  await user.click(screen.getByRole('button', { name: 'Change Done when' }));
  api.push(page([{ ...goal, revision: 'goal-r2' }]));
  await user.type(
    screen.getByRole('textbox', { name: 'Done when' }),
    ' twice{Enter}',
  );
  await waitFor(() =>
    expect(api.execute.mock.calls[0]?.[1].payload).toMatchObject({
      goal_id: 'goal-1',
      revision: 'goal-r2',
    }),
  );
});

const offering = (goals?: GoalSummary[]): GoalPage => ({
  ...page(goals),
  check_place: {
    available: true,
    runs_in: 'row-bot',
    suggestions: ['npm test', 'npm run lint'],
  },
});

it("offers the code folder's own test command, and adds it once the person agrees to where it runs", async () => {
  const user = userEvent.setup();
  const api = io(offering());
  const where = ['it runs `npm test` in row-bot.'];
  api.review.mockImplementation(async (_conversation, payload) => ({
    ...payload,
    schema_version: 1 as const,
    action_digest: 'digest',
    disclosures: where,
    review_id: 'review-1',
  }));
  show(api);
  await user.click(
    await screen.findByRole('button', { name: /Keeping going/ }),
  );
  const offer = () =>
    screen.getByRole('button', { name: 'Check with npm test' });

  await user.click(offer());
  let ask = await screen.findByRole('dialog', { name: 'Add this check?' });
  expect(ask).toHaveTextContent('it runs npm test in row-bot.');
  await user.click(within(ask).getByRole('button', { name: 'Cancel' }));
  expect(api.execute).not.toHaveBeenCalled();

  await user.click(offer());
  ask = await screen.findByRole('dialog', { name: 'Add this check?' });
  api.push(offering([checked('')]));
  await user.click(within(ask).getByRole('button', { name: 'Add check' }));
  expect(await screen.findByText(/^Checks with/)).toHaveTextContent(
    'Checks with npm test',
  );
  expect(api.execute).toHaveBeenCalledTimes(1);
  expect(api.execute.mock.calls[0][1].payload).toMatchObject({
    operation: 'edit',
    check_command: 'npm test',
    review_id: 'review-1',
  });
  expect(
    screen.queryByRole('button', { name: 'Check with npm test' }),
  ).toBeNull();
});

it('adds no check when it would run somewhere else than the person agreed to', async () => {
  const user = userEvent.setup();
  const api = io(offering());
  let where = 'it runs `npm test` in row-bot.';
  api.review.mockImplementation(async (_conversation, payload) => ({
    ...payload,
    schema_version: 1 as const,
    action_digest: 'digest',
    disclosures: [where],
    review_id: 'review-1',
  }));
  show(api);
  await user.click(
    await screen.findByRole('button', { name: /Keeping going/ }),
  );
  await user.click(screen.getByRole('button', { name: 'Check with npm test' }));
  const ask = await screen.findByRole('dialog', { name: 'Add this check?' });
  where = 'it runs `npm test` in another-folder.';
  await user.click(within(ask).getByRole('button', { name: 'Add check' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'Keep going changed. Try again.',
  );
  expect(api.execute).not.toHaveBeenCalled();
});

it.each([
  [
    'a finished run',
    [
      {
        ...goal,
        status: 'completed' as const,
        finished_at: new Date().toISOString(),
      },
    ],
  ],
  ['a run with a check', [checked('')]],
])('offers no check on %s', async (_what, goals) => {
  const user = userEvent.setup();
  show(io(offering(goals)));
  await user.click(await screen.findByRole('button', { expanded: false }));
  expect(screen.queryByRole('button', { name: /^Check with/ })).toBeNull();
});

it('reads a chat once as it opens, and again when a turn starts or ends', async () => {
  const api = io(page([]));
  const element = (activity: string, ready: boolean) => (
    <OverlayProvider>
      <KeepGoingRow
        conversationId="conversation-opening"
        activity={activity}
        running={false}
        ready={ready}
        io={api}
      />
    </OverlayProvider>
  );
  vi.useFakeTimers();
  try {
    const view = render(element('opening', false));
    view.rerender(element('idle', false));
    view.rerender(element('idle', true));
    await vi.advanceTimersByTimeAsync(2000);
    expect(api.load).toHaveBeenCalledOnce();
    view.rerender(element('a turn started', true));
    await vi.advanceTimersByTimeAsync(2000);
    expect(api.load).toHaveBeenCalledTimes(2);
  } finally {
    vi.useRealTimers();
  }
});

it('shows the check, and opens its output by keyboard, with Copy', async () => {
  const user = userEvent.setup();
  show(io(page([checked('failed')])));
  await user.click(
    await screen.findByRole('button', { name: /Keeping going/ }),
  );
  expect(screen.getByRole('status')).toHaveTextContent(
    'npm test failed · Row-Bot is fixing it',
  );
  const info = screen.getByRole('button', { name: "Show the check's output" });
  info.focus();
  await user.keyboard('{Enter}');
  const output = await screen.findByRole('dialog', {
    name: "The check's output",
  });
  expect(output).toHaveTextContent('FAIL tests/parser.test.ts');
  expect(output).toHaveTextContent('exit 1');
  expect(screen.getByRole('button', { name: 'Copy the output' })).toBeVisible();
});
