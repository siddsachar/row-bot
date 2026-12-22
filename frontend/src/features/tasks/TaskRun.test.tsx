import {
  act,
  cleanup,
  fireEvent,
  render as renderPlain,
  screen,
  within,
} from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { OverlayProvider } from '../../ui/overlays';
import { openMediaViewer } from '../shell/MediaPreview';
import type {
  TaskRunPage,
  TaskRunResult,
  TaskRunReview,
  TaskRunSummary,
} from '../../api/types';
import TaskRun, { runTime, type TaskRunProps } from './TaskRun';

vi.mock('../shell/MediaPreview', () => ({ openMediaViewer: vi.fn() }));

// A run's outbox file opens in the app's viewer, an overlay.
const render = (ui: ReactElement) =>
  renderPlain(ui, { wrapper: OverlayProvider });

// The card a waiting run waits on is the chat's own approval card, tested with it.
vi.mock('../shell/ApprovalCard', () => ({
  default: ({ id }: { id: string }) => (
    <aside aria-label={`Approval card ${id}`} />
  ),
}));

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

const EMPTY_HISTORY = 'No runs yet. Run it when you are ready.';

const review: TaskRunReview = {
  task_id: 'task-a',
  task_revision: 'a'.repeat(64),
  policy_revision: 'b'.repeat(64),
  agent_profile_id: 'workflow-default',
  approval_mode: 'block',
  notify_only: false,
  steps_total: 2,
  conversation_id: null,
};
function runSummary(id = 'run-a', status = 'completed'): TaskRunSummary {
  return {
    id,
    task_id: 'task-a',
    conversation_id: 'conversation-a',
    status,
    started_at: '2026-01-01T10:00:00',
    finished_at: status === 'completed' ? '2026-01-01T10:01:00' : null,
    steps_total: 2,
    steps_done: status === 'completed' ? 2 : 0,
  };
}
function history(items: TaskRunSummary[] = []): TaskRunPage {
  return {
    task_id: 'task-a',
    revision: 'h'.repeat(64),
    items,
    next_cursor: null,
    total: items.length,
  };
}
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
function props(overrides: Partial<TaskRunProps> = {}): TaskRunProps {
  return {
    taskId: 'task-a',
    loadReview: vi.fn().mockResolvedValue(review),
    run: vi.fn().mockResolvedValue({ run: runSummary(), replayed: false }),
    loadHistory: vi.fn().mockResolvedValue(history()),
    stop: vi.fn().mockResolvedValue({
      run: runSummary('run-a', 'stopping'),
      stop_requested: true,
      quiesced: false,
    }),
    openConversation: vi.fn(),
    ...overrides,
  };
}

it('loads a review and saved history without running or granting approval', async () => {
  const callbacks = props();
  render(<TaskRun {...callbacks} />);
  await screen.findByText(EMPTY_HISTORY);
  expect(
    screen.getByRole('region', { name: 'Task runs and approvals' }),
  ).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Run now' })).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Refresh runs' })).toBeEnabled();
  expect(callbacks.run).not.toHaveBeenCalled();
  // The reviewed facts are shown in words, not as raw policy tokens.
  expect(screen.getByText('2 messages')).toBeInTheDocument();
  expect(screen.getByText('Profile Workflow default')).toBeInTheDocument();
  expect(screen.getByText('Blocks actions')).toBeInTheDocument();
  expect(
    screen.queryByRole('region', { name: 'Selected run' }),
  ).not.toBeInTheDocument();
});

it('starts only one explicit operation and follows the run until it ends (B121)', async () => {
  vi.useFakeTimers();
  const started = deferred<TaskRunResult>();
  const halfway = { ...runSummary('run-a', 'running'), steps_done: 1 };
  const loadRun = vi
    .fn()
    .mockResolvedValueOnce(halfway)
    .mockResolvedValueOnce(runSummary('run-a', 'completed'));
  const onFinished = vi.fn();
  const callbacks = props({
    run: vi.fn().mockReturnValue(started.promise),
    loadRun,
  });
  render(<TaskRun {...callbacks} onFinished={onFinished} />);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(0);
  });
  const button = screen.getByRole('button', { name: 'Run now' });
  fireEvent.click(button);
  fireEvent.click(button);
  expect(callbacks.run).toHaveBeenCalledTimes(1);
  expect(callbacks.run).toHaveBeenCalledWith(review);
  await act(async () =>
    started.resolve({ run: runSummary('run-a', 'running'), replayed: false }),
  );
  // While it runs, Run now waits; the drawer reads the run by itself.
  expect(screen.getByRole('button', { name: 'Run now' })).toBeDisabled();
  expect(screen.getByRole('status')).toHaveTextContent('Run started.');
  expect(screen.getByRole('status')).not.toHaveTextContent('Refresh');
  const selected = () => screen.getByRole('region', { name: 'Selected run' });
  expect(within(selected()).getByText('Message 1 of 2')).toBeInTheDocument();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000);
  });
  expect(loadRun).toHaveBeenCalledWith('task-a', 'run-a', expect.anything());
  expect(within(selected()).getByText('Message 2 of 2')).toBeInTheDocument();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(2000);
  });
  expect(within(selected()).getByText('Completed')).toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent(
    'Run finished · Completed.',
  );
  // A finished run is followed by a fresh review, so Run now is ready again,
  // and the list behind the drawer re-reads its row (B178).
  expect(onFinished).toHaveBeenCalledOnce();
  expect(callbacks.loadReview).toHaveBeenCalledTimes(2);
  expect(screen.getByRole('button', { name: 'Run now' })).toBeEnabled();
  await act(async () => {
    await vi.advanceTimersByTimeAsync(10000);
  });
  expect(loadRun).toHaveBeenCalledTimes(2);
  expect(callbacks.run).toHaveBeenCalledTimes(1);
});

it('preserves uncertainty and does not automatically retry the run', async () => {
  const callbacks = props({
    run: vi.fn().mockRejectedValue({ code: 'task_run_unconfirmed' }),
  });
  render(<TaskRun {...callbacks} />);
  await screen.findByText(EMPTY_HISTORY);
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Run now' })),
  );
  expect(callbacks.run).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('alert')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Run now' })).toBeDisabled();
  const refresh = screen.getByRole('button', { name: 'Refresh runs' });
  expect(refresh).toBeEnabled();
  // Refreshing loads a fresh review; it never replays the unconfirmed run.
  await act(async () => fireEvent.click(refresh));
  expect(callbacks.loadReview).toHaveBeenCalledTimes(2);
  expect(callbacks.run).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', { name: 'Run now' })).toBeEnabled();
});

it('explains a skipped scheduled run and offers no Stop (B255)', async () => {
  const skipped = {
    ...runSummary('run-b', 'skipped'),
    notice: 'Skipped: the run before it was still going.',
  };
  const callbacks = props({
    loadHistory: vi
      .fn()
      .mockResolvedValue(history([skipped, runSummary('run-a', 'running')])),
  });
  render(<TaskRun {...callbacks} />);
  const selected = await screen.findByRole('region', { name: 'Selected run' });
  expect(selected).toHaveTextContent('Skipped');
  expect(selected).toHaveTextContent(
    'Skipped: the run before it was still going.',
  );
  expect(screen.queryByRole('button', { name: 'Stop run' })).toBeNull();
});

it('shows a stop request without claiming cleanup completed', async () => {
  const callbacks = props({
    loadHistory: vi
      .fn()
      .mockResolvedValue(history([runSummary('run-a', 'running')])),
  });
  render(<TaskRun {...callbacks} />);
  await screen.findByRole('button', { name: 'Stop run' });
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Stop run' })),
  );
  expect(callbacks.stop).toHaveBeenCalledWith('task-a', 'run-a');
  expect(screen.getByRole('status')).toHaveTextContent(
    'Stop requested. Waiting for the run to finish.',
  );
  expect(
    screen.getByText(/Completion and cleanup are not yet confirmed/),
  ).toBeInTheDocument();
});

it('shows the selected run status in words with its start time and message progress', async () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(2026, 0, 1, 12));
  const waiting = { ...runSummary('run-b', 'running'), steps_done: 1 };
  const callbacks = props({
    loadHistory: vi
      .fn()
      .mockResolvedValue(history([waiting, runSummary('run-a', 'completed')])),
  });
  render(<TaskRun {...callbacks} />);
  const selected = await screen.findByRole('region', { name: 'Selected run' });
  const twoHoursAgo = new Intl.RelativeTimeFormat(undefined, {
    numeric: 'auto',
    style: 'long',
  }).format(-2, 'hour');
  expect(within(selected).getByText('Running')).toBeVisible();
  expect(within(selected).queryByText(/Saved status/)).not.toBeInTheDocument();
  expect(within(selected).getByText(/^Started/)).toHaveTextContent(
    `Started ${twoHoursAgo}`,
  );
  expect(within(selected).getByText(twoHoursAgo)).toHaveAttribute(
    'datetime',
    new Date(2026, 0, 1, 10).toISOString(),
  );
  expect(
    within(selected).getByRole('progressbar', { name: 'Run progress' }),
  ).toHaveAttribute('value', '1');
  expect(within(selected).getByText('Message 2 of 2')).toBeInTheDocument();
  expect(
    within(selected).getByRole('button', { name: 'Stop run' }),
  ).toBeEnabled();

  const waitingRow = screen.getByRole('button', { name: 'Show run run-b' });
  const completedRow = screen.getByRole('button', { name: 'Show run run-a' });
  expect(waitingRow).toHaveAttribute('aria-current', 'true');
  expect(waitingRow).toHaveTextContent('Running');
  expect(completedRow).not.toHaveAttribute('aria-current');
  expect(completedRow).toHaveTextContent('Completed');

  await act(async () => fireEvent.click(completedRow));
  expect(completedRow).toHaveAttribute('aria-current', 'true');
  expect(waitingRow).not.toHaveAttribute('aria-current');
  expect(within(selected).getByText('Completed')).toBeVisible();
  // A finished run says how it ended, not how many messages it sent.
  expect(within(selected).queryByRole('progressbar')).toBeNull();
  expect(
    within(selected).queryByRole('button', { name: 'Stop run' }),
  ).not.toBeInTheDocument();
  expect(callbacks.run).not.toHaveBeenCalled();
  expect(callbacks.stop).not.toHaveBeenCalled();
});

it('aborts late load results when another task is selected', async () => {
  const delayed = deferred<TaskRunReview>();
  const loadReview = vi
    .fn()
    .mockReturnValueOnce(delayed.promise)
    .mockResolvedValue({
      ...review,
      task_id: 'task-b',
      agent_profile_id: 'second-profile',
    });
  const callbacks = props({ loadReview });
  const view = render(<TaskRun {...callbacks} />);
  const signal = loadReview.mock.calls[0][1] as AbortSignal;
  view.rerender(<TaskRun {...callbacks} taskId="task-b" />);
  await screen.findByText('Profile Second profile');
  expect(signal.aborted).toBe(true);
  await act(async () => delayed.resolve(review));
  expect(screen.getByText('Profile Second profile')).toBeInTheDocument();
  expect(
    screen.queryByText('Profile Workflow default'),
  ).not.toBeInTheDocument();
});

it('ignores run completion after unmount and retains it in the controller owner', async () => {
  const delayed = deferred<TaskRunResult>();
  const callbacks = props({ run: vi.fn().mockReturnValue(delayed.promise) });
  const view = render(<TaskRun {...callbacks} />);
  await screen.findByText(EMPTY_HISTORY);
  fireEvent.click(screen.getByRole('button', { name: 'Run now' }));
  view.unmount();
  await act(async () =>
    delayed.resolve({ run: runSummary(), replayed: false }),
  );
  expect(callbacks.run).toHaveBeenCalledOnce();
  expect(callbacks.openConversation).not.toHaveBeenCalled();
});

it('keeps a bounded history window while every forward page remains reachable', async () => {
  const loadHistory = vi.fn(async (_task: string, cursor?: string) => {
    const page = cursor ? Number(cursor) : 0;
    return {
      ...history(
        Array.from({ length: 100 }, (_, index) =>
          runSummary(`run-${page * 100 + index}`),
        ),
      ),
      next_cursor: page < 2 ? String(page + 1) : null,
      total: 300,
    };
  });
  render(<TaskRun {...props({ loadHistory })} />);
  await screen.findByRole('button', { name: 'Show run run-0' });
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Load more runs' })),
  );
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Load more runs' })),
  );
  expect(screen.getAllByRole('button', { name: /^Show run/ })).toHaveLength(
    200,
  );
  expect(
    screen.queryByRole('button', { name: 'Show run run-0' }),
  ).not.toBeInTheDocument();
  expect(
    screen.getByRole('button', { name: 'Show run run-299' }),
  ).toBeInTheDocument();
  expect(screen.getByText(/100 earlier loaded runs/)).toBeInTheDocument();
});

it('rejects changed history revisions instead of mixing stale pages', async () => {
  const loadHistory = vi
    .fn()
    .mockResolvedValueOnce({ ...history([runSummary()]), next_cursor: 'next' })
    .mockResolvedValueOnce({
      ...history([runSummary('run-b')]),
      revision: 'changed',
    });
  render(<TaskRun {...props({ loadHistory })} />);
  await screen.findByRole('button', { name: 'Load more runs' });
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Load more runs' })),
  );
  expect(screen.getByRole('alert')).toHaveTextContent('Run history changed');
  expect(
    screen.queryByRole('button', { name: 'Show run run-b' }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Load more runs' })).toBeDisabled();
});

it('says which code folder a run used and that it ran late (N9)', async () => {
  render(
    <TaskRun
      {...props({
        loadHistory: vi.fn().mockResolvedValue(
          history([
            {
              ...runSummary(),
              workspace_id: 'dev_landing',
              workspace_name: 'row-bot-landing',
              late_for: '2026-10-22T09:00:00+01:00',
            },
          ]),
        ),
      })}
    />,
  );
  const run = await screen.findByRole('region', { name: 'Selected run' });
  expect(within(run).getByText('In row-bot-landing')).toBeInTheDocument();
  expect(
    within(run).getByText('Ran late: Row-Bot was closed at 09:00.'),
  ).toBeInTheDocument();
});

it.each([
  ['stopped', 'Not approved in time'],
  [
    'blocked',
    "row-bot-landing isn't a code folder any more. Choose another in this workflow's settings.",
  ],
])('says how a %s run ended in plain words (N9)', async (status, notice) => {
  render(
    <TaskRun
      {...props({
        loadHistory: vi
          .fn()
          .mockResolvedValue(
            history([{ ...runSummary('run-a', status), notice }]),
          ),
      })}
    />,
  );
  const run = await screen.findByRole('region', { name: 'Selected run' });
  expect(within(run).getByText(notice)).toBeInTheDocument();
});

it('a run its removed folder stopped needs you and offers choosing a folder (N9)', async () => {
  const onChooseFolder = vi.fn();
  render(
    <TaskRun
      {...props({
        onChooseFolder,
        loadHistory: vi.fn().mockResolvedValue(
          history([
            {
              ...runSummary('run-a', 'blocked'),
              notice:
                "row-bot-landing isn't a code folder any more. Choose another in this workflow's settings.",
              fix: 'choose_folder',
            },
          ]),
        ),
      })}
    />,
  );
  const run = await screen.findByRole('region', { name: 'Selected run' });
  expect(within(run).getByText('Needs you')).toBeInTheDocument();
  expect(within(run).queryByText('Blocked')).not.toBeInTheDocument();
  const choose = within(run).getByRole('button', { name: 'Choose a folder' });
  expect(choose).toHaveClass('primary');
  fireEvent.click(choose);
  expect(onChooseFolder).toHaveBeenCalledOnce();
});

it('shows how a run ended and what it did outside Row-Bot, with links (F31)', async () => {
  const posted = {
    ...runSummary('run-a', 'completed'),
    notice:
      'Posted on X as @row_bot_ai: https://x.com/row_bot_ai/status/2114329103603990962',
    actions: [
      {
        title: 'Post to X',
        result: 'Posted on X as @row_bot_ai',
        link: 'https://x.com/row_bot_ai/status/2114329103603990962',
      },
    ],
  };
  render(
    <TaskRun
      {...props({ loadHistory: vi.fn().mockResolvedValue(history([posted])) })}
    />,
  );
  const selected = await screen.findByRole('region', { name: 'Selected run' });
  expect(within(selected).getByText('Completed')).toBeVisible();
  const done = within(selected).getByRole('list', { name: 'What it did' });
  expect(done).toHaveTextContent('Post to X');
  expect(done).toHaveTextContent('Posted on X as @row_bot_ai');
  expect(
    within(done).getByRole('link', {
      name: 'Open: Posted on X as @row_bot_ai',
    }),
  ).toHaveAttribute(
    'href',
    'https://x.com/row_bot_ai/status/2114329103603990962',
  );
});

it('opens a sandbox run’s outbox message in one tap, named by its outbox (X5, F11)', async () => {
  const delivered = {
    ...runSummary('run-a', 'completed'),
    actions: [
      {
        title: 'Slack outbox',
        result: 'Saved here, not sent',
        link: '',
        file: 'conversation-a:7d0c1a52-8a5e-4c41-9f0b-5f1b6f2f6a10',
      },
      { title: 'Post to X', result: 'Posted on X as @row_bot_ai', link: '' },
    ],
  };
  render(
    <TaskRun
      {...props({
        loadHistory: vi.fn().mockResolvedValue(history([delivered])),
      })}
    />,
  );
  const selected = await screen.findByRole('region', { name: 'Selected run' });
  const done = within(selected).getByRole('list', { name: 'What it did' });
  expect(within(done).getByText('Saved here, not sent')).toBeInTheDocument();
  expect(within(done).getAllByRole('button')).toHaveLength(1);
  fireEvent.click(
    within(done).getByRole('button', { name: 'Open the Slack outbox message' }),
  );
  expect(openMediaViewer).toHaveBeenCalledWith(expect.anything(), {
    reference: 'conversation-a:7d0c1a52-8a5e-4c41-9f0b-5f1b6f2f6a10',
    mime: 'text/markdown',
    name: 'Slack outbox.md',
    title: 'Slack outbox',
  });
});

it('shows the card a waiting run waits on, never a summary to approve (F31)', async () => {
  const waiting = {
    ...runSummary('run-a', 'waiting'),
    notice: 'Post to X as @row_bot_ai?',
    approval_id: 'approval-a',
  };
  render(
    <TaskRun
      {...props({ loadHistory: vi.fn().mockResolvedValue(history([waiting])) })}
    />,
  );
  const selected = await screen.findByRole('region', { name: 'Selected run' });
  expect(within(selected).getByText('Waiting for you')).toBeVisible();
  expect(
    within(selected).getByRole('complementary', {
      name: 'Approval card approval-a',
    }),
  ).toBeInTheDocument();
  expect(
    within(selected).queryByRole('button', { name: /^Approve/ }),
  ).toBeNull();
});

it('says in words when a person said no, a run expired or its action was not confirmed', async () => {
  const ended = [
    {
      ...runSummary('run-c', 'denied'),
      notice: 'You said no, so it stopped there.',
    },
    {
      ...runSummary('run-b', 'expired'),
      notice: 'A newer run replaced it before it was approved.',
    },
    {
      ...runSummary('run-a', 'unsure'),
      notice: "Not sure it went through: X didn't confirm it.",
    },
  ];
  render(
    <TaskRun
      {...props({ loadHistory: vi.fn().mockResolvedValue(history(ended)) })}
    />,
  );
  await screen.findByRole('region', { name: 'Selected run' });
  expect(
    screen.getByRole('button', { name: 'Show run run-c' }),
  ).toHaveTextContent('You said no');
  expect(
    screen.getByRole('button', { name: 'Show run run-b' }),
  ).toHaveTextContent('Expired');
  expect(
    screen.getByRole('button', { name: 'Show run run-a' }),
  ).toHaveTextContent('Not sure it went through');
  expect(screen.queryByRole('button', { name: 'Stop run' })).toBeNull();
});

// The phone's workflow sheet (C2, D11 A): Run now and Open chat, then the
// recent runs, each opening to its answer, its card and Stop.
it('on a phone lists recent runs with their answers, each opening to its detail', async () => {
  const quiet = {
    ...runSummary('run-quiet'),
    notice: 'Quiet day, nothing new',
    started_at: '2026-01-01T08:00:00',
  };
  const brief = {
    ...runSummary('run-brief'),
    notice: '3 items for today',
    started_at: '2026-01-02T08:00:00',
  };
  const callbacks = props({
    layout: 'phone',
    loadReview: vi
      .fn()
      .mockResolvedValue({ ...review, conversation_id: 'conversation-a' }),
    loadHistory: vi.fn().mockResolvedValue(history([brief, quiet])),
  });
  render(<TaskRun {...callbacks} />);
  const runs = await screen.findByRole('list', { name: 'Recent runs' });
  // Each row says its answer; none is open while every run has ended.
  const rows = within(runs).getAllByRole('button');
  expect(rows.map((row) => row.textContent)).toEqual([
    expect.stringContaining('3 items for today'),
    expect.stringContaining('Quiet day, nothing new'),
  ]);
  expect(rows[0]).toHaveAttribute('aria-expanded', 'false');
  // The drawer's facts, Refresh and History are not on the phone.
  expect(screen.queryByText('Profile Workflow default')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Refresh runs' })).toBeNull();
  expect(screen.queryByRole('heading', { name: 'History' })).toBeNull();

  fireEvent.click(rows[1]);
  expect(rows[1]).toHaveAttribute('aria-expanded', 'true');
  expect(within(runs).getByText('Completed')).toBeVisible();
  fireEvent.click(rows[1]);
  expect(rows[1]).toHaveAttribute('aria-expanded', 'false');

  fireEvent.click(screen.getByRole('button', { name: 'Open chat' }));
  expect(callbacks.openConversation).toHaveBeenCalledWith('conversation-a');
  expect(callbacks.run).not.toHaveBeenCalled();
});

it('on a phone opens a run that waits for you, with its card, and runs now once', async () => {
  const waiting = {
    ...runSummary('run-waiting', 'waiting'),
    approval_id: 'approval-1',
  };
  const callbacks = props({
    layout: 'phone',
    chatId: 'conversation-from-row',
    loadHistory: vi.fn().mockResolvedValue(history([waiting])),
    run: vi.fn().mockResolvedValue({
      run: runSummary('run-new', 'running'),
      replayed: false,
    }),
  });
  render(<TaskRun {...callbacks} />);
  await screen.findByRole('list', { name: 'Recent runs' });
  expect(
    screen.getByRole('complementary', { name: 'Approval card approval-1' }),
  ).toBeInTheDocument();
  expect(
    screen.getByRole('button', { name: /Waiting for you/ }),
  ).toHaveAttribute('aria-expanded', 'true');
  // The review names no chat yet: Open chat uses the workflow's own.
  fireEvent.click(screen.getByRole('button', { name: 'Open chat' }));
  expect(callbacks.openConversation).toHaveBeenCalledWith(
    'conversation-from-row',
  );
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Run now' }));
  });
  expect(callbacks.run).toHaveBeenCalledTimes(1);
  expect(callbacks.run).toHaveBeenCalledWith(review);
  // A new run needs a fresh review: Run now waits until the run ends.
  expect(screen.getByRole('button', { name: 'Run now' })).toBeDisabled();
});

it('on a phone hides Open chat until the workflow has a chat', async () => {
  render(<TaskRun {...props({ layout: 'phone' })} />);
  await screen.findByText(EMPTY_HISTORY);
  expect(screen.getByRole('button', { name: 'Run now' })).toBeEnabled();
  expect(screen.queryByRole('button', { name: 'Open chat' })).toBeNull();
});

it('names a run by its day and time', () => {
  const now = new Date(2026, 10, 21, 12, 0);
  expect(runTime(new Date(2026, 10, 21, 8, 0).toISOString(), now)).toMatch(
    /^Today 8:00/,
  );
  expect(runTime(new Date(2026, 10, 20, 8, 0).toISOString(), now)).toMatch(
    /^Yesterday 8:00/,
  );
  expect(runTime(new Date(2026, 10, 17, 8, 0).toISOString(), now)).toMatch(
    /^Tue 8:00/,
  );
  const october = new Date(2026, 9, 3, 8, 0);
  expect(runTime(october.toISOString(), now)).toBe(
    new Intl.DateTimeFormat(undefined, {
      month: 'short',
      day: 'numeric',
    }).format(october),
  );
  expect(runTime('', now)).toBe('Unknown time');
});
