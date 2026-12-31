import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type {
  EventRecord,
  TranscriptRow,
  TranscriptTraceGroup,
  TranscriptTraceItem,
} from '../../api/types';
import TranscriptTrace, { type LiveActivity } from './TranscriptTrace';
import { readingLabel, writingLabel } from './tool-activity';
import { answerStreaming } from './transcript-model';
import { TeachContext } from '../learning/chat-learning';

const messageText = vi.fn();
const writeClipboard = vi.fn();
const download = vi.fn();
vi.mock('../../runtime', () => ({
  useRuntime: () => ({
    controller: { messageText, download },
    platform: { writeClipboard },
  }),
}));

const groups: TranscriptTraceGroup[] = [
  {
    group_id: 'group-1',
    name: 'files',
    kind: 'generic',
    group_order: 0,
    status: 'succeeded',
    counts: { succeeded: 1 },
    items: [
      {
        item_id: 'item-1',
        group_id: 'group-1',
        call_id: 'call-1',
        result_message_id: 'result-1',
        call_order: 0,
        group_order: 0,
        canonical_name: 'read_file',
        group_name: 'files',
        group_kind: 'generic',
        status: 'succeeded',
        safe_input: '{"path": "notes/plan.md", "limit": 3}',
        safe_summary: 'A bounded summary.',
        summary_truncated: true,
        content_ref: 'result-1',
        specialization: {
          kind: 'skill_load',
          skill_id: 'review',
          display_name: 'Careful review',
          newly_active: true,
        },
      },
    ],
  },
];

function row() {
  return screen.getByRole('group', { name: 'Tool activity' });
}
function openRow() {
  fireEvent.click(row().querySelector('summary.activity-summary')!);
}
function step() {
  return screen.getByText('Read a file').closest('details')!;
}

beforeEach(() => {
  messageText.mockReset();
  messageText.mockResolvedValue({
    data: btoa('Public result page.'),
    has_more: false,
    next_cursor: null,
  });
  writeClipboard.mockReset();
  writeClipboard.mockResolvedValue({ status: 'ok' });
  download.mockReset();
  download.mockResolvedValue(new Blob(['fixture'], { type: 'image/png' }));
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:trace-media');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
});
afterEach(() => {
  vi.useRealTimers();
});

// A disclosure says it toggled just after the click, as in a browser.
const toggled = () => act(() => new Promise<void>((done) => setTimeout(done)));

// What a test opened stays open for the next row with those steps: close it.
afterEach(() => {
  for (const details of document.querySelectorAll('details[open]')) {
    (details as HTMLDetailsElement).open = false;
    fireEvent(details, new Event('toggle'));
  }
});

it('keeps what you opened while it ran open in the stored row that replaces it', async () => {
  const pending = {
    ...groups[0],
    status: 'pending' as const,
    items: [{ ...groups[0].items[0], status: 'pending' as const }],
  };
  const live = render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[pending]}
      live={{ running: true }}
    />,
  );
  openRow();
  fireEvent.click(
    row().querySelector('.activity-step-details > summary') as HTMLElement,
  );
  await toggled();
  live.unmount();

  // The turn ended: its saved row takes the live row's place.
  const saved = render(
    <TranscriptTrace conversation="conversation-a" groups={groups} />,
  );
  expect(row().querySelector('details')).toHaveAttribute('open');
  expect(step()).toHaveAttribute('open');
  // Closed by the person, it stays closed.
  openRow();
  await toggled();
  saved.unmount();
  render(<TranscriptTrace conversation="conversation-a" groups={groups} />);
  expect(row().querySelector('details')).not.toHaveAttribute('open');
});

const line = () => row().querySelector('.activity-summary-text');
it('shows a finished job being checked, with the answer so far one press away', async () => {
  vi.useFakeTimers();
  const check = { id: 'closing-1', answer: 'The page is **ready**.' };
  const live = render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{ running: true, thinking: true }}
      check={check}
    />,
  );
  // Before its first step already.
  expect(row()).toHaveAttribute('data-trace-status', 'pending');
  expect(line()).toHaveTextContent('Checking it against your request');
  openRow();
  expect(within(row()).getByText('The answer so far')).toBeVisible();
  expect(within(row()).getByText('ready')).toBeVisible();
  act(() => vi.advanceTimersByTime(21_000));
  expect(row().querySelector('.activity-duration')).toHaveTextContent('21s');
  vi.useRealTimers();
  await toggled();

  // Its step runs on the same line, never on a line of its own.
  live.rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[
        {
          ...groups[0],
          status: 'pending' as const,
          items: [{ ...groups[0].items[0], status: 'pending' as const }],
        },
      ]}
      live={{ running: true }}
      check={check}
    />,
  );
  expect(screen.getAllByRole('group', { name: 'Tool activity' })).toHaveLength(
    1,
  );
  expect(line()).toHaveTextContent('Checking it against your request');
  live.unmount();

  // Answered: the saved row reads as checked, and stays open.
  render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={groups}
      check={check}
    />,
  );
  expect(line()).toHaveTextContent('Checked against your request');
  expect(row().querySelector('.activity-duration')).toBeInTheDocument();
  expect(row().querySelector('details')).toHaveAttribute('open');
  expect(within(row()).getByText('The answer before the check')).toBeVisible();
  expect(step()).toBeInTheDocument();
});

it('keeps an approval in sight while a finished job is checked', () => {
  render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{ running: false, waiting: true }}
      check={{ id: 'closing-2', answer: 'The page is ready.' }}
    />,
  );
  expect(line()).toHaveTextContent('Waiting for your approval');
});

it('shows one quiet collapsed line per turn with stable status hooks', () => {
  render(<TranscriptTrace conversation="conversation-a" groups={groups} />);
  expect(row()).toHaveAttribute('data-trace-status', 'succeeded');
  const disclosure = within(row()).getByText('Used 1 tool').closest('details');
  expect(disclosure).not.toHaveAttribute('open');
  // Human verb and the key argument, not the raw function name.
  expect(screen.getByText('Read a file')).toBeInTheDocument();
  expect(screen.getByText('notes/plan.md')).toBeInTheDocument();
  expect(step()).toHaveAttribute('data-trace-status', 'succeeded');
  expect(messageText).not.toHaveBeenCalled();
});

it('summarises failures in the row and in the step verb', () => {
  const failed: TranscriptTraceGroup[] = [
    {
      ...groups[0],
      status: 'failed',
      items: [{ ...groups[0].items[0], status: 'failed' }],
    },
  ];
  render(<TranscriptTrace conversation="conversation-a" groups={failed} />);
  expect(row()).toHaveAttribute('data-trace-status', 'failed');
  expect(within(row()).getByText('Used 1 tool · 1 failed')).toBeVisible();
  expect(screen.getByText("Couldn't read a file")).toBeInTheDocument();
});

it('shows live shimmer text for the running step and an approval hold', () => {
  const pending: TranscriptTraceGroup[] = [
    {
      ...groups[0],
      status: 'pending',
      items: [
        {
          ...groups[0].items[0],
          canonical_name: 'web_search',
          safe_input: '{"query": "local embedding models"}',
          status: 'pending',
          content_ref: '',
        },
      ],
    },
  ];
  const { rerender } = render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={pending}
      live={{ running: true }}
    />,
  );
  expect(row()).toHaveAttribute('data-trace-status', 'pending');
  expect(
    within(row()).getByText('Searching the web · “local embedding models”'),
  ).toHaveAttribute('data-live', 'true');
  rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{ running: true, waiting: true }}
    >
      <aside aria-label="Approval required for fixture" />
    </TranscriptTrace>,
  );
  expect(screen.getByRole('status')).toHaveTextContent(
    'Waiting for your approval',
  );
  expect(
    screen.getByRole('complementary', {
      name: 'Approval required for fixture',
    }),
  ).toBeInTheDocument();
  // A computer-use pause is you using the computer, not an approval.
  rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{ running: true, paused: true }}
    />,
  );
  expect(screen.getByRole('status')).toHaveTextContent(
    'Paused while you use the computer',
  );
});

it('reads a question card as a question, never an approval (R7)', () => {
  const asking: TranscriptTraceGroup[] = [
    {
      ...groups[0],
      status: 'pending',
      items: [
        {
          ...groups[0].items[0],
          canonical_name: 'ask_person',
          safe_input: '{}',
          status: 'pending',
          content_ref: '',
        },
      ],
    },
  ];
  const line = () => row().querySelector('.activity-summary-text');
  // Before its step is known: the turn's waiting card is the question.
  const { rerender } = render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{ running: true, waiting: true, asking: true }}
    />,
  );
  expect(screen.getByRole('status')).toHaveTextContent(
    'Waiting for your answer',
  );
  expect(screen.getByRole('group', { name: 'Activity' })).not.toHaveTextContent(
    /approval/,
  );
  // With its step: the line and the status both say so.
  rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={asking}
      live={{ running: true, waiting: true }}
    />,
  );
  expect(line()).toHaveTextContent(/^Waiting for your answer$/);
  expect(screen.getByRole('status')).toHaveTextContent(
    'Waiting for your answer',
  );
  expect(row()).not.toHaveTextContent(/approval/);
});

it('says what Row-Bot’s browser waits on while its step runs (PAY3)', () => {
  const clicking: TranscriptTraceGroup[] = [
    {
      ...groups[0],
      status: 'pending',
      items: [
        {
          ...groups[0].items[0],
          canonical_name: 'browser_click',
          safe_input: '{"ref": "e12"}',
          status: 'pending',
          content_ref: '',
        },
      ],
    },
  ];
  const line = () => row().querySelector('.activity-summary-text');
  const { rerender } = render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={clicking}
      browser="Waiting for your bank"
      live={{ running: true }}
    />,
  );
  expect(line()).toHaveTextContent(/^Waiting for your bank$/);
  expect(screen.getByRole('status')).toHaveTextContent('Waiting for your bank');
  // The payment card's wait is the turn's own: it says approval, as any card does.
  rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={clicking}
      browser="Waiting for your OK in the chat"
      live={{ running: true, waiting: true }}
    />,
  );
  expect(line()).toHaveTextContent(/^Waiting for your approval$/);
  rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={clicking}
      live={{ running: true }}
    />,
  );
  expect(line()).not.toHaveTextContent(/Waiting/);
});

it('says in plain words what a computer step in progress is doing', () => {
  const computing: TranscriptTraceGroup[] = [
    {
      ...groups[0],
      status: 'pending',
      items: [
        {
          ...groups[0].items[0],
          canonical_name: 'Computer activity',
          safe_input: '{"action": "type", "text": "Leak under the sink"}',
          status: 'pending',
          content_ref: '',
        },
      ],
    },
  ];
  const line = () => row().querySelector('.activity-summary-text');
  // Another device knows only that the computer is in use.
  const { rerender } = render(
    <TranscriptTrace conversation="conversation-a" groups={computing} />,
  );
  expect(line()).toHaveTextContent(/^Using the computer$/);
  // The computer's owner sees the app, and the card waiting on them.
  rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={computing}
      computer="Using Microsoft Edge"
    />,
  );
  expect(line()).toHaveTextContent(/^Using Microsoft Edge$/);
  rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={computing}
      computer="Waiting for your OK"
      live={{ running: true, waiting: true }}
    />,
  );
  expect(line()).toHaveTextContent(/^Waiting for your OK$/);
  expect(line()).toHaveAttribute('data-live', 'true');
  expect(screen.getByRole('status')).toHaveTextContent('Waiting for your OK');
  // Between steps the turn is still using the app.
  rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[
        {
          ...computing[0],
          status: 'succeeded',
          items: [{ ...computing[0].items[0], status: 'succeeded' }],
        },
      ]}
      computer="Using Microsoft Edge"
      live={{ running: true }}
    />,
  );
  expect(line()).toHaveTextContent(/^Using Microsoft Edge$/);
});

it('loads the first public page on step expansion and copies the visible result', async () => {
  render(<TranscriptTrace conversation="conversation-a" groups={groups} />);
  openRow();
  await act(async () =>
    fireEvent.click(within(step()).getByText('Read a file')),
  );
  expect(screen.getByText('Skill · Careful review activated')).toBeVisible();
  expect(within(step()).getByText('read_file')).toBeVisible();
  expect(step().querySelector('.trace-input pre')).toHaveTextContent(
    '"path": "notes/plan.md"',
  );
  expect(messageText).toHaveBeenCalledWith(
    'conversation-a',
    'result-1',
    undefined,
    expect.any(AbortSignal),
  );
  expect(screen.getByText('Public result page.')).toBeVisible();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Copy result' })),
  );
  expect(writeClipboard).toHaveBeenCalledExactlyOnceWith('Public result page.');
  expect(screen.getByRole('status')).toHaveTextContent('Result copied.');
});

it('pages only on request and keeps the safe summary after a failed first page', async () => {
  messageText
    .mockResolvedValueOnce({
      data: btoa('First page.'),
      has_more: true,
      next_cursor: 'next',
    })
    .mockRejectedValueOnce(new Error('private backend detail'));
  render(<TranscriptTrace conversation="conversation-a" groups={groups} />);
  openRow();
  await act(async () => fireEvent.click(screen.getByText('Read a file')));
  expect(messageText).toHaveBeenCalledTimes(1);
  expect(screen.getByText('First page.')).toBeVisible();
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Load next result page' }),
    ),
  );
  expect(messageText).toHaveBeenLastCalledWith(
    'conversation-a',
    'result-1',
    'next',
    expect.any(AbortSignal),
  );
  expect(screen.getByText('First page.')).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Public result could not be loaded',
  );
  expect(screen.queryByText('private backend detail')).toBeNull();
});

it('ignores a stale first page and aborts it when the step closes', async () => {
  let resolve!: (value: unknown) => void;
  messageText.mockReturnValue(
    new Promise((done) => {
      resolve = done;
    }),
  );
  render(<TranscriptTrace conversation="conversation-a" groups={groups} />);
  openRow();
  const summary = screen.getByText('Read a file');
  await act(async () => fireEvent.click(summary));
  const signal = messageText.mock.calls[0][3] as AbortSignal;
  await act(async () => fireEvent.click(summary));
  expect(signal.aborted).toBe(true);
  await act(async () =>
    resolve({
      data: btoa('Stale private text'),
      has_more: false,
      next_cursor: null,
    }),
  );
  expect(screen.queryByText('Stale private text')).toBeNull();
  expect(step().querySelector('.trace-output')).toHaveTextContent(
    'A bounded summary.',
  );
});

it('keeps a safe summary and offers no private fetch without a content reference', async () => {
  const noReference = [
    { ...groups[0], items: [{ ...groups[0].items[0], content_ref: '' }] },
  ];
  render(
    <TranscriptTrace conversation="conversation-a" groups={noReference} />,
  );
  openRow();
  await act(async () => fireEvent.click(screen.getByText('Read a file')));
  expect(messageText).not.toHaveBeenCalled();
  expect(step().querySelector('.trace-output')).toHaveTextContent(
    'A bounded summary.',
  );
});

it('loads a newly public result for an already expanded pending step', async () => {
  const pending = [
    {
      ...groups[0],
      status: 'pending' as const,
      items: [
        { ...groups[0].items[0], status: 'pending' as const, content_ref: '' },
      ],
    },
  ];
  const { rerender } = render(
    <TranscriptTrace conversation="conversation-a" groups={pending} />,
  );
  openRow();
  await act(async () => fireEvent.click(screen.getByText('Reading a file')));
  expect(messageText).not.toHaveBeenCalled();
  expect(screen.getByText('Reading a file').closest('details')).toHaveAttribute(
    'data-trace-status',
    'pending',
  );
  await act(async () =>
    rerender(<TranscriptTrace conversation="conversation-a" groups={groups} />),
  );
  expect(messageText).toHaveBeenCalledTimes(1);
  expect(screen.getByText('Public result page.')).toBeVisible();
});

it('keeps the safe summary when the first public page fails', async () => {
  messageText.mockRejectedValueOnce(new Error('private backend detail'));
  render(<TranscriptTrace conversation="conversation-a" groups={groups} />);
  openRow();
  await act(async () => fireEvent.click(screen.getByText('Read a file')));
  expect(step().querySelector('.trace-output')).toHaveTextContent(
    'A bounded summary.',
  );
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Public result could not be loaded',
  );
  expect(screen.queryByText('private backend detail')).toBeNull();
});

it('names generated media without rendering a second copy (B22) and flags unavailable media', async () => {
  const mediaGroups: TranscriptTraceGroup[] = [
    {
      ...groups[0],
      items: [
        {
          ...groups[0].items[0],
          canonical_name: 'generate_image',
          specialization: {
            kind: 'media',
            media_kind: 'image',
            media: [
              {
                media_ref: 'conversation-a:media-a',
                mime_type: 'image/png',
              },
            ],
          },
        },
        {
          ...groups[0].items[0],
          canonical_name: 'generate_image',
          item_id: 'item-error',
          call_id: 'call-error',
          call_order: 1,
          specialization: {
            kind: 'media',
            media_kind: 'unavailable',
            error_code: 'media_unavailable',
          },
        },
      ],
    },
  ];
  render(
    <TranscriptTrace conversation="conversation-a" groups={mediaGroups} />,
  );
  fireEvent.click(screen.getByText('Used 2 tools'));
  for (const summary of screen.getAllByText('Generated an image'))
    fireEvent.click(summary);
  expect(
    screen.getByText('Created 1 image · shown in the conversation'),
  ).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent(
    'generated media is unavailable',
  );
  expect(screen.queryByRole('img')).toBeNull();
  expect(download).not.toHaveBeenCalled();
});

function summaryIcon() {
  return row().querySelector('.activity-summary-icon svg')!;
}

it('draws the turn check only when this client watched it finish', () => {
  const item = { ...groups[0].items[0], call_id: 'call-draw', content_ref: '' };
  const running: TranscriptTraceGroup[] = [
    {
      ...groups[0],
      status: 'pending',
      items: [{ ...item, status: 'pending' }],
    },
  ];
  const done: TranscriptTraceGroup[] = [{ ...groups[0], items: [item] }];
  const live = render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={running}
      live={{ running: true }}
    />,
  );
  live.rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={done}
      live={{ running: false }}
    />,
  );
  expect(summaryIcon()).toHaveClass('icon-draw');
  live.unmount();
  // The stored row that replaces the live one keeps the motion.
  render(<TranscriptTrace conversation="conversation-a" groups={done} />);
  expect(summaryIcon()).toHaveClass('icon-draw');
});

it('never animates history it did not watch', () => {
  const item = { ...groups[0].items[0], call_id: 'call-history' };
  render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[{ ...groups[0], items: [item] }]}
    />,
  );
  expect(summaryIcon()).not.toHaveClass('icon-draw');
  openRow();
  expect(step().querySelector('.activity-node svg')).not.toHaveClass(
    'icon-draw-settle',
  );
});

function command(
  overrides: Partial<TranscriptTraceItem>,
): TranscriptTraceGroup[] {
  const item: TranscriptTraceItem = {
    ...groups[0].items[0],
    canonical_name: 'run_command',
    safe_input: '{"command": "New-Item notes.txt"}',
    content_ref: '',
    specialization: null,
    ...overrides,
  };
  return [
    {
      ...groups[0],
      status: item.status,
      counts: { [item.status]: 1 },
      items: [item],
    },
  ];
}

it.each([
  [
    'Approval: asked; denied by you — did not run\nCommand cancelled by user.',
    'Denied',
  ],
  ['Command cancelled by user.', 'Denied'],
  ['Cancelled: stopped before it finished.', 'Stopped'],
])(
  'shows a step that never ran as %#: no spinner, no failure (B234)',
  (summary, label) => {
    render(
      <TranscriptTrace
        conversation="conversation-a"
        groups={command({
          call_id: `call-${label}-${summary.length}`,
          status: 'cancelled',
          safe_summary: summary,
        })}
      />,
    );
    expect(row()).toHaveAttribute('data-trace-status', 'skipped');
    expect(row().querySelector('.activity-spinner')).toBeNull();
    openRow();
    const skipped = screen.getByText("Didn't run a command").closest('li')!;
    expect(within(skipped).getByText(label)).toBeVisible();
    expect(skipped.querySelector('.activity-node')).toHaveAttribute(
      'data-state',
      'skipped',
    );
  },
);

// U69: a file that Block kept from being written read "Used 1 tool", with a green tick, over "Wrote a file".
it.each([
  ['block', 'blocked', 'this chat is on Block', 'This chat is on Block'],
  ['denied', 'cancelled', 'you said no', 'Denied'],
  [
    'changed',
    'cancelled',
    'it changed after it was approved',
    'Changed after approval',
  ],
  [
    'nobody',
    'cancelled',
    'nobody was there to approve it',
    'Nobody there to approve it',
  ],
  ['policy', 'blocked', 'not allowed', 'Not allowed'],
] as const)(
  'says what a step refused by "%s" did not do, closed and opened',
  (refused, status, why, tag) => {
    render(
      <TranscriptTrace
        conversation="conversation-a"
        groups={command({
          call_id: `call-refused-${refused}`,
          canonical_name: 'developer_write_file',
          safe_input: '{"path": "plan.txt"}',
          status,
          refused,
          safe_summary: 'Any words a tool may use.',
        })}
      />,
    );
    expect(row()).toHaveAttribute('data-trace-status', 'skipped');
    expect(row().querySelector('.activity-summary-text')).toHaveTextContent(
      `Didn't write a file · ${why}`,
    );
    expect(row().querySelector('.activity-summary-icon svg')).toHaveClass(
      'lucide-ban',
    );
    openRow();
    const step = screen.getByText("Didn't write a file").closest('li')!;
    expect(within(step).getByText(tag)).toBeVisible();
    expect(step.querySelector('.activity-node')).toHaveAttribute(
      'data-state',
      'skipped',
    );
    expect(screen.queryByText('Wrote a file')).toBeNull();
  },
);

it('counts the refused steps apart from the ones that ran and the ones that failed', () => {
  const [group] = command({});
  const items = (steps: Partial<TranscriptTraceItem>[]) => [
    {
      ...group,
      items: steps.map((step, index) => ({
        ...group.items[0],
        item_id: `refused-${index}`,
        call_id: `refused-${index}`,
        call_order: index,
        ...step,
      })),
    },
  ];
  const line = (steps: Partial<TranscriptTraceItem>[]) => {
    const view = render(
      <TranscriptTrace conversation="conversation-a" groups={items(steps)} />,
    );
    const said = row().querySelector('.activity-summary-text')!.textContent;
    const status = row().getAttribute('data-trace-status');
    view.unmount();
    return [said, status];
  };
  const ran = { status: 'succeeded' } as const;
  const failed = { status: 'failed' } as const;
  const block = { status: 'blocked', refused: 'block' } as const;
  const no = { status: 'cancelled', refused: 'denied' } as const;
  const stopped = {
    status: 'cancelled',
    safe_summary: 'Cancelled: stopped before it finished.',
  } as const;

  expect(line([ran, block])).toEqual(['Used 1 tool · 1 refused', 'skipped']);
  expect(line([failed, no])).toEqual([
    'Used 1 tool · 1 failed · 1 refused',
    'failed',
  ]);
  expect(line([block, block])).toEqual([
    '2 tools refused · this chat is on Block',
    'skipped',
  ]);
  expect(line([block, no])).toEqual(['2 tools refused', 'skipped']);
  expect(line([ran, no, stopped])).toEqual([
    'Used 2 tools · 1 refused · 1 skipped',
    'skipped',
  ]);
});

it('shows no time for a step this client saw only as it finished, never "0.0s"', () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(0);
  const step = {
    call_id: 'call-seen-finishing',
    status: 'pending' as const,
    safe_summary: '',
  };
  const view = render(
    <TranscriptTrace conversation="conversation-a" groups={command(step)} />,
  );
  // Its start and its end arrived together, a frame apart.
  vi.setSystemTime(16);
  view.rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={command({ ...step, status: 'succeeded' })}
    />,
  );
  openRow();
  expect(view.container.querySelector('.activity-step-duration')).toBeNull();
  expect(view.container.querySelector('.activity-duration')).toBeNull();
  expect(screen.queryByText('0.0s')).toBeNull();
});

it('says on a computer step that Row-Bot paused while you used the computer (R24)', () => {
  const step = (call_id: string, safe_summary: string) =>
    command({
      call_id,
      // The canonical name a settled computer step carries.
      canonical_name: 'Computer activity',
      safe_input: '{"action": "click", "x": 120, "y": 80}',
      safe_summary,
    })[0].items[0];
  render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[
        {
          ...command({})[0],
          counts: { succeeded: 3 },
          items: [
            step(
              'call-paused',
              'Paused 3 s while the person used the computer. Clicked at 120,80.',
            ),
            {
              ...step(
                'call-looked',
                'Paused 2 s while the person used the computer. Nothing was done for this call; this is the window now.',
              ),
              item_id: 'item-3',
              call_order: 2,
            },
            {
              ...step('call-plain', 'Clicked at 120,80.'),
              item_id: 'item-2',
              call_order: 1,
            },
          ],
        },
      ]}
    />,
  );
  openRow();

  const steps = screen
    .getAllByText('Used the computer')
    .map((verb) => verb.closest('li')!);
  expect(steps).toHaveLength(3);
  // The pause in the person's words, and what the step did after it, never hidden.
  expect(
    within(steps[0]).getByText(
      'Paused 3 s while you used the computer · Clicked at 120,80.',
    ),
  ).toBeVisible();
  expect(steps[0].querySelector('summary')).not.toHaveTextContent(
    /the person used/,
  );
  expect(within(steps[1]).queryByText(/Paused/)).toBeNull();
  // A step that did nothing after the pause: the pause alone, never the model's "Nothing was done …".
  expect(
    within(steps[2]).getByText('Paused 2 s while you used the computer'),
  ).toBeVisible();
  expect(steps[2].querySelector('summary')).not.toHaveTextContent(
    /Nothing was done/,
  );
});

it('shows the approval apart from the result, and the wait apart from the run (B235)', () => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(0);
  const pending = { call_id: 'call-approved', status: 'pending' as const };
  const stored = render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={command({ ...pending, safe_summary: '' })}
    />,
  );
  // The live row holds the approval card while the step waits.
  const live = render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{ running: false, waiting: true }}
    >
      <aside aria-label="Approval required for run_command" />
    </TranscriptTrace>,
  );
  vi.setSystemTime(19_800);
  live.rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{ running: true }}
    />,
  );
  vi.setSystemTime(20_040);
  stored.rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={command({
        ...pending,
        status: 'succeeded',
        safe_summary:
          'Approval: asked; approved by you\n$ New-Item notes.txt\n\n[Exit code: 0 | Duration: 0.24s]',
      })}
    />,
  );
  live.unmount();
  openRow();
  const approved = screen.getByText('Ran a command').closest('details')!;
  fireEvent.click(within(approved).getByText('Ran a command'));
  // The step's own time is its run; the wait is told apart.
  expect(within(approved).getByText('0.2s')).toBeVisible();
  expect(within(approved).getByText('Asked; approved by you')).toBeVisible();
  expect(
    within(approved).getByText('Waited 20s for approval · ran 0.2s'),
  ).toBeVisible();
  expect(approved.querySelector('.trace-output')).toHaveTextContent(
    /^\$ New-Item notes\.txt/,
  );
});

function event(
  type: 'generation.activity' | 'tool.activity',
  revision: string,
): EventRecord {
  return {
    cursor: revision,
    event: { type, projection_revision: revision, payload: {} },
  } as unknown as EventRecord;
}
function answer(text: string, revision: string, segment = 'one') {
  return {
    id: `assistant:live:pass:${segment}`,
    role: 'assistant',
    blocks: [{ type: 'text', text }],
    render_revision: revision,
  } as TranscriptRow;
}

it('a local model says it waits for the model until its first thought or word (P1-6)', () => {
  vi.useFakeTimers();
  vi.setSystemTime(0);
  const view = (live: Partial<LiveActivity> = {}) => (
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{ running: true, startedAt: 0, local: true, ...live }}
    />
  );
  const { rerender } = render(view());
  expect(screen.getByText('Waiting for the model…')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent(
    /^Waiting for the model$/,
  );

  // Still true a minute on: nothing claims it loads or reads.
  act(() => vi.advanceTimersByTime(60_000));
  expect(screen.getByText('Waiting for the model…')).toBeVisible();

  // Its first thought: the line says it thinks, as any model's does.
  rerender(view({ thinking: true }));
  expect(screen.getByText('Thinking…')).toBeVisible();
  expect(screen.queryByText('Waiting for the model…')).toBeNull();
});

it('a local model whose server says so is loading, then reading, until its first thought (P1-6c)', () => {
  const view = (live: Partial<LiveActivity> = {}) => (
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{ running: true, startedAt: 0, local: true, ...live }}
    />
  );
  // Row-Bot's own look-up comes first, whatever the model (U128).
  const { rerender } = render(view({ modelWait: 'memories', local: false }));
  expect(screen.getByText('Looking through your memories…')).toBeVisible();

  rerender(view({ modelWait: 'checking', local: false }));
  expect(
    screen.getByText('Checking the model before its first answer…'),
  ).toBeVisible();

  rerender(view({ modelWait: 'loading' }));
  expect(screen.getByText('Loading the model…')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent(/^Loading the model$/);
  expect(screen.queryByText('Waiting for the model…')).toBeNull();

  rerender(view({ modelWait: 'reading' }));
  expect(screen.getByText('Reading your message…')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent(
    /^Reading your message$/,
  );

  rerender(view({ modelWait: 'reading', thinking: true }));
  expect(screen.getByText('Thinking…')).toBeVisible();
  expect(screen.queryByText('Reading your message…')).toBeNull();
});

it('says a step waits for the code folder another chat works in, then shows the step again', () => {
  const view = (folderWait: boolean) => (
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{ running: true, startedAt: 0, folderWait }}
    />
  );
  const { rerender } = render(view(true));
  // Once in the line, and once for a screen reader.
  expect(
    screen.getAllByText('Waiting for the code folder: it is in use'),
  ).toHaveLength(2);
  expect(screen.getByRole('status')).toHaveTextContent(
    /^Waiting for the code folder: it is in use$/,
  );
  rerender(view(false));
  expect(screen.queryByText(/code folder/)).toBeNull();
});

it('a command that scripts a Mac app says macOS may be asking, once it has not returned for a while (T29)', () => {
  vi.useFakeTimers();
  vi.setSystemTime(0);
  const asks = "macOS may be asking for permission on the Mac's screen";
  const view = (
    id: string,
    input: string,
    live: Partial<LiveActivity> = {},
  ) => (
    <TranscriptTrace
      conversation="conversation-a"
      groups={command({
        call_id: id,
        status: 'pending',
        safe_input: input,
      })}
      live={{ running: true, startedAt: 0, ...live }}
    />
  );
  const script = '{"scripts_app":true}'; // All the server says of it.
  const { rerender } = render(view('call-script', script, { waiting: true }));
  // Waiting for Row-Bot's own approval is said as that, however long it takes.
  act(() => vi.advanceTimersByTime(30_000));
  expect(screen.getByRole('status')).toHaveTextContent(
    'Waiting for your approval',
  );
  rerender(view('call-script', script));
  act(() => vi.advanceTimersByTime(9_000));
  expect(screen.getAllByText('Running a command')[0]).toBeVisible();
  act(() => vi.advanceTimersByTime(2_000));
  expect(screen.getAllByText(asks)).toHaveLength(2); // The line, and what a screen reader hears.
  expect(screen.queryByText('Arguments')).toBeNull(); // The server's note is no argument.

  rerender(view('call-script', '{"limit":3,"scripts_app":true}'));
  expect(screen.getByText('Arguments').nextSibling?.textContent).toBe(
    '{\n  "limit": 3\n}',
  );

  rerender(view('call-other', ''));
  act(() => vi.advanceTimersByTime(30_000));
  expect(screen.queryByText(asks)).toBeNull();
});

it('a model elsewhere still says Thinking while nothing has come back (P1-6)', () => {
  render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{ running: true, startedAt: Date.now() }}
    />,
  );
  expect(screen.getByText('Thinking…')).toBeVisible();
  expect(screen.queryByText('Waiting for the model…')).toBeNull();
});

it('thinks only until the answer starts, then settles without ticking under the text (B233)', () => {
  vi.useFakeTimers();
  vi.setSystemTime(0);
  const user = {
    id: 'user:one',
    role: 'user',
    blocks: [{ type: 'text', text: 'Make a note' }],
  } as TranscriptRow;
  const view = (
    rows: TranscriptRow[],
    activity: EventRecord[],
    traceGroups: TranscriptTraceGroup[] = [],
    running = true,
  ) => {
    const live: LiveActivity = {
      running,
      thinking: activity.at(-1)?.event.type === 'generation.activity',
      startedAt: 0,
      answering: running && answerStreaming(rows, activity),
    };
    return (
      <TranscriptTrace
        conversation="conversation-a"
        groups={traceGroups}
        live={live}
      />
    );
  };
  const thinking = event('generation.activity', '5');
  const { container, rerender } = render(view([user], [thinking]));
  expect(screen.getByText('Thinking…')).toBeVisible();
  act(() => vi.advanceTimersByTime(3000));
  expect(container.querySelector('.activity-duration')).toHaveTextContent(
    '3.0s',
  );
  // The status region says what changed, never the seconds.
  expect(screen.getByRole('status')).toHaveTextContent(/^Thinking$/);

  // The first answer text: the line settles on how long the thinking took.
  act(() => vi.advanceTimersByTime(5200));
  rerender(view([user, answer('Sure', '6')], [thinking]));
  expect(screen.queryByText('Thinking…')).toBeNull();
  expect(screen.getByText('Thought for 8.2s')).toBeVisible();
  expect(container.querySelector('.activity-spinner')).toBeNull();
  expect(container.querySelector('.activity-duration')).toBeNull();
  expect(screen.getByRole('status')).toHaveTextContent(/^Answering$/);

  // More text: nothing counts on.
  act(() => vi.advanceTimersByTime(4000));
  rerender(view([user, answer('Sure, one moment', '9')], [thinking]));
  expect(screen.getByText('Thought for 8.2s')).toBeVisible();

  // A tool step takes its own row.
  const tool = event('tool.activity', '10');
  rerender(
    view(
      [user, answer('Sure, one moment', '9')],
      [thinking, tool],
      command({
        call_id: 'call-live-tool',
        status: 'pending',
      }),
    ),
  );
  expect(
    within(row()).getByText('Running a command · New-Item notes.txt'),
  ).toHaveAttribute('data-live', 'true');
  expect(screen.getByRole('status')).toHaveTextContent(/^Running a command$/);
  expect(screen.queryByText(/Thought for/)).toBeNull();

  // The step settles into its stored row and the model thinks again.
  const done = event('tool.activity', '11');
  const stored = {
    id: 'assistant:stored',
    role: 'assistant',
    blocks: [],
  } as TranscriptRow;
  rerender(view([user, stored], [thinking, tool, done]));
  expect(screen.getByText('Thinking…')).toBeVisible();
  act(() => vi.advanceTimersByTime(2000));
  expect(container.querySelector('.activity-duration')).toHaveTextContent(
    '2.0s',
  );

  // Its answer streams: the line settles again, nothing spins below it.
  rerender(
    view([user, stored, answer('Done.', '12', 'two')], [thinking, tool, done]),
  );
  expect(screen.queryByText('Thinking…')).toBeNull();
  expect(screen.getByText('Thought for 2.0s')).toBeVisible();
  expect(container.querySelector('.activity-spinner')).toBeNull();

  // Done: the live line leaves.
  rerender(
    view(
      [user, stored, answer('Done.', '12', 'two')],
      [thinking, tool, done],
      [],
      false,
    ),
  );
  expect(container).toBeEmptyDOMElement();
});

it('gives a thought under a second no line of its own', () => {
  vi.useFakeTimers();
  vi.setSystemTime(0);
  const thinking = event('generation.activity', '3');
  const live = (answering: boolean): LiveActivity => ({
    running: true,
    thinking: !answering,
    startedAt: 0,
    answering,
  });
  const { container, rerender } = render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={live(false)}
    />,
  );
  act(() => vi.advanceTimersByTime(400));
  const rows = [answer('Sure', '4')];
  rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={live(answerStreaming(rows, [thinking]))}
    />,
  );
  expect(container).toBeEmptyDOMElement();
});

it('names the app a tool step belongs to, with its logo', () => {
  const fromApp: TranscriptTraceGroup[] = [
    {
      ...groups[0],
      items: [
        {
          ...groups[0].items[0],
          canonical_name: 'mcp_notion_search',
          specialization: null,
          app: { item_id: 'mcp:notion', name: 'Notion', icon: 'letter:N' },
        },
      ],
    },
  ];
  render(<TranscriptTrace conversation="conversation-a" groups={fromApp} />);
  const named = screen.getByText('Notion', { selector: '.activity-step-app' });
  expect(named.querySelector('.app-icon')).not.toBeNull();
});

it('says which tool call is being written while a long one streams', () => {
  render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[]}
      live={{
        running: true,
        thinking: true,
        writing: writingLabel('page_create', 3 * 1024),
      }}
    />,
  );
  expect(screen.getByText('Writing a page · 3 KB…')).toBeInTheDocument();
});

it.each([
  ['delegate_work', 1024, 'Delegating work · 1 KB'],
  ['analyze_image', 200, 'Looking at an image · 1 KB'],
  ['designer_update_page', 12 * 1024, 'Working on the design · 12 KB'],
  // A display name with its emoji, or a tool with no words, never shows as itself.
  ['📁 Pages', 3 * 1024, 'Preparing the next step · 3 KB'],
  ['mcp_linear_save_issue', 2048, 'Preparing the next step · 2 KB'],
])('words a call %s being written as its step does', (name, bytes, words) => {
  expect(writingLabel(name, bytes)).toBe(words);
});

function corrected(callId: string, name = 'ask_person'): TranscriptTraceItem {
  return {
    ...groups[0].items[0],
    item_id: callId,
    call_id: callId,
    canonical_name: name,
    status: 'failed',
    safe_input: '',
    safe_summary: '',
    summary_truncated: false,
    content_ref: '',
    specialization: { kind: 'request_corrected' },
  };
}

it('leaves out a call the model got wrong and sent again (U11)', () => {
  const asked: TranscriptTraceItem = {
    ...groups[0].items[0],
    item_id: 'ask-4',
    call_id: 'ask-4',
    canonical_name: 'ask_person',
    safe_input: '',
    safe_summary: 'You chose: Green',
    specialization: null,
  };
  render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[
        {
          ...groups[0],
          status: 'failed',
          items: [
            corrected('ask-1'),
            { ...corrected('ask-2'), call_order: 1 },
            { ...corrected('ask-3'), call_order: 2 },
            { ...asked, call_order: 3 },
          ],
        },
      ]}
    />,
  );
  // Nothing red: the question was asked and answered.
  expect(row()).toHaveAttribute('data-trace-status', 'succeeded');
  expect(
    within(row()).getByText('Asked you a question', {
      selector: '.activity-summary-text',
    }),
  ).toBeVisible();
  openRow();
  expect(within(row()).getAllByRole('listitem')).toHaveLength(1);
  expect(screen.queryByText("Couldn't wait for your answer")).toBeNull();
  expect(screen.queryByText('Row-Bot corrected its request')).toBeNull();
});

it('shows a call the model gave up on as one quiet line, never its error (U11)', () => {
  render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={[
        {
          ...groups[0],
          status: 'failed',
          items: [corrected('ask-1'), { ...corrected('ask-2'), call_order: 1 }],
        },
      ]}
    />,
  );
  expect(row()).toHaveAttribute('data-trace-status', 'succeeded');
  expect(within(row()).getByText('Used 1 tool')).toBeVisible();
  openRow();
  const steps = within(row()).getAllByRole('listitem');
  expect(steps).toHaveLength(1);
  expect(steps[0]).toHaveTextContent(/^Row-Bot corrected its request$/);
  // One line with nothing to open: no tool name, arguments or result.
  expect(steps[0].querySelector('details')).toBeNull();
});

it('keeps a step’s detail apart from its verb for screen readers', () => {
  const memory: TranscriptTraceGroup[] = [
    {
      ...groups[0],
      items: [
        {
          ...groups[0].items[0],
          canonical_name: 'save_memory',
          safe_input: '{"category":"person"}',
          specialization: null,
        },
      ],
    },
  ];
  render(<TranscriptTrace conversation="conversation-a" groups={memory} />);
  expect(
    screen.getByText('Saved a memory').closest('summary'),
  ).toHaveTextContent('Saved a memory · person');
});

it.each([
  [
    'Approval: approved by the reviewer: You asked to make the notes file\n$ New-Item notes.txt',
    'Reviewer approved',
    'Approved by the reviewer: You asked to make the notes file',
  ],
  [
    'Approval: allowed by Hands-off\n$ New-Item notes.txt',
    'Hands-off',
    'Allowed by Hands-off',
  ],
  [
    'Approval: allowed by your rule: Always allow `New-Item notes.txt` in row-bot\n$ New-Item notes.txt',
    'Your rule',
    'Allowed by your rule: Always allow `New-Item notes.txt` in row-bot',
  ],
  [
    'Approval: allowed by you for this chat\n$ New-Item notes.txt',
    'Allowed in this chat',
    'Allowed by you for this chat',
  ],
  [
    'Approval: allowed by you for this sandbox\n$ New-Item notes.txt',
    'Allowed in this sandbox',
    'Allowed by you for this sandbox',
  ],
])(
  'records who let a step run without asking you (A0): %#',
  (summary, tag, line) => {
    render(
      <TranscriptTrace
        conversation="conversation-a"
        groups={command({
          call_id: `call-${tag}`,
          status: 'succeeded',
          safe_summary: summary,
        })}
      />,
    );
    openRow();
    const ran = screen.getByText('Ran a command').closest('details')!;
    // A quiet tag on the step's row, and the full line in its details.
    expect(within(ran).getByText(tag)).toBeVisible();
    fireEvent.click(within(ran).getByText('Ran a command'));
    expect(within(ran).getByText(line)).toBeVisible();
  },
);

it('offers Teach Row-Bot on a failed step while Learning uses the chat, attaching that step', () => {
  const teach = vi.fn();
  const failed: TranscriptTraceGroup[] = [
    {
      ...groups[0],
      status: 'failed',
      items: [{ ...groups[0].items[0], status: 'failed' }],
    },
  ];
  const { rerender } = render(
    <TeachContext.Provider value={teach}>
      <TranscriptTrace conversation="conversation-a" groups={failed} />
    </TeachContext.Provider>,
  );
  openRow();
  fireEvent.click(screen.getByText("Couldn't read a file").closest('summary')!);
  fireEvent.click(screen.getByRole('button', { name: 'Teach Row-Bot' }));
  expect(teach).toHaveBeenCalledWith({ toolCallId: 'call-1' });

  // A step that worked offers nothing to teach.
  rerender(
    <TeachContext.Provider value={teach}>
      <TranscriptTrace conversation="conversation-a" groups={groups} />
    </TeachContext.Provider>,
  );
  expect(screen.queryByRole('button', { name: 'Teach Row-Bot' })).toBeNull();
});

const browserTurn: TranscriptTraceGroup[] = [
  {
    ...groups[0],
    group_id: 'browser',
    name: 'Browser activity',
    kind: 'browser',
    items: [
      {
        ...groups[0].items[0],
        canonical_name: 'Browser Navigate',
        group_name: 'Browser activity',
        group_kind: 'browser',
        safe_input: '',
        safe_summary:
          'Opened https://www.wikipedia.org/wiki/Tea.\nPage: Tea (drink) - Wikipedia (https://www.wikipedia.org/wiki/Tea_(drink))',
        specialization: null,
      },
    ],
  },
];

it('lets a finished turn that used the browser open its pane (U16)', async () => {
  const { onBrowserPaneRequest } = await import('../browser/open-pane');
  const opened: string[] = [];
  const stop = onBrowserPaneRequest((conversation) =>
    opened.push(conversation),
  );
  try {
    render(
      <TranscriptTrace
        conversation="conversation-a"
        groups={browserTurn}
        offerBrowser
      />,
    );
    const step = screen.getByRole('button', {
      name: 'Open the browser: wikipedia.org',
    });
    expect(step).toHaveTextContent('Used the browser · wikipedia.org');
    fireEvent.click(step);
    expect(opened).toEqual(['conversation-a']);
  } finally {
    stop();
  }
});

it('after a Buy press, says the basket is ready and opens the checkout in Row-Bot’s browser (J7)', async () => {
  const { onBrowserPaneRequest } = await import('../browser/open-pane');
  const opened: string[] = [];
  const stop = onBrowserPaneRequest((conversation) =>
    opened.push(conversation),
  );
  const [group] = browserTurn;
  const stopped: TranscriptTraceGroup[] = [
    {
      ...group,
      items: [
        ...group.items,
        {
          ...group.items[0],
          canonical_name: 'Browser Click',
          safe_summary:
            'Basket ready at shop.example.\nNot pressed: "Pay now". The person pays themselves.',
        },
      ],
    },
  ];
  try {
    render(
      <TranscriptTrace
        conversation="conversation-a"
        groups={stopped}
        offerBrowser
      />,
    );
    const checkout = screen.getByRole('button', {
      name: 'Open checkout: your basket at shop.example is ready',
    });
    expect(checkout).toHaveTextContent(
      'Your basket at shop.example is readyOpen checkout',
    );
    expect(screen.queryByText(/Used the browser/)).toBeNull();
    fireEvent.click(checkout);
    expect(opened).toEqual(['conversation-a']);
  } finally {
    stop();
  }
});

it('offers the browser only on the row the turn names, never beside the live step', () => {
  const { rerender } = render(
    <TranscriptTrace conversation="conversation-a" groups={browserTurn} />,
  );
  expect(screen.queryByRole('button', { name: /Open the browser/ })).toBeNull();
  rerender(
    <TranscriptTrace
      conversation="conversation-a"
      groups={browserTurn}
      offerBrowser
      live={{ running: true }}
    />,
  );
  expect(screen.queryByRole('button', { name: /Open the browser/ })).toBeNull();
});

it('a saved step that still waits says what it waits for, as the live line does', () => {
  // After a reload the step is in the saved turn: it said "Running a command" over its own card.
  const pending = command({ call_id: 'call-held', status: 'pending' });
  const view = (held?: 'approval' | 'question', items = pending) => (
    <TranscriptTrace conversation="conversation-a" groups={items} held={held} />
  );
  const { rerender } = render(view('approval'));
  expect(within(row()).getByText('Waiting for your approval')).toBeVisible();
  const running = 'Running a command · New-Item notes.txt';
  expect(within(row()).queryByText(running)).toBeNull();
  rerender(view('question'));
  expect(within(row()).getByText('Waiting for your answer')).toBeVisible();
  // Nothing holds the turn, or the step is over: as ever.
  rerender(view());
  expect(within(row()).getByText(running)).toBeVisible();
  rerender(
    view(
      'approval',
      command({ call_id: 'call-held-done', status: 'succeeded' }),
    ),
  );
  expect(screen.queryByText('Waiting for your approval')).toBeNull();
});

it('names who watched a video on your key and about what it cost, on the step itself (W4, D5)', () => {
  const watched = (call_id: string, safe_summary: string) =>
    command({
      call_id,
      canonical_name: 'Watch Video',
      safe_input: '{"video": "clip.mp4", "question": "What is pressed?"}',
      safe_summary,
    })[0].items[0];
  render(
    <TranscriptTrace
      conversation="conversation-w4"
      groups={[
        {
          ...command({})[0],
          counts: { succeeded: 2 },
          items: [
            watched(
              'call-astra',
              'Astra watched clip.mp4 (2:14, 1920×1080, with sound): 3 reads, about $0.11, sent to OpenAI.\nAstra watched 0:10–0:40 (frames at 1 fps and sound) · about $0.06\nWhat it saw and heard: A blue button.',
            ),
            {
              ...watched(
                'call-frames',
                'Watched clip.mp4 (2:14, 1920×1080, with sound) from 0:12 to 0:16 at 1 fps: 4 frames, shown next.',
              ),
              item_id: 'item-2',
              call_order: 1,
            },
          ],
        },
      ]}
    />,
  );
  openRow();

  const [astra, frames] = screen
    .getAllByText('Watched a video')
    .map((verb) => verb.closest('li')!);
  expect(within(astra).getByText('Astra · about $0.11')).toBeVisible();
  // Row-Bot's own frames cost nothing and send nothing: no price on their row.
  expect(frames.querySelector('summary')).not.toHaveTextContent(/\$/);
});

it('says a watch on the ChatGPT plan used the plan, and a link with no usage costs at least its floor (W8)', () => {
  const watched = (call_id: string, item_id: string, safe_summary: string) => ({
    ...command({
      call_id,
      canonical_name: 'Watch Video',
      safe_input: '{"video": "clip.mp4"}',
      safe_summary,
    })[0].items[0],
    item_id,
  });
  render(
    <TranscriptTrace
      conversation="conversation-w8"
      groups={[
        {
          ...command({})[0],
          counts: { succeeded: 2 },
          items: [
            watched(
              'call-plan',
              'item-1',
              'Astra watched clip.mp4 (0:08, 640×360, no sound): 1 read, uses your ChatGPT plan, sent to OpenAI.\nAstra watched 0:00–0:08 (frames at 1 fps) · uses your ChatGPT plan\nWhat it saw and heard: A red ball.',
            ),
            {
              ...watched(
                'call-link',
                'item-2',
                'Gemini watched the YouTube link: 1 read, at least $0.001, sent to Google.\nGemini watched all of it (picture and sound) · at least $0.001\nWhat it saw and heard: A song.',
              ),
              call_order: 1,
            },
          ],
        },
      ]}
    />,
  );
  openRow();

  const [plan, link] = screen
    .getAllByText('Watched a video')
    .map((verb) => verb.closest('li')!);
  expect(
    within(plan).getByText('Astra · uses your ChatGPT plan'),
  ).toBeVisible();
  expect(within(link).getByText('Gemini · at least $0.001')).toBeVisible();
});

it('says which section of a document it is reading (H4)', () => {
  const pending: TranscriptTraceGroup[] = [
    {
      ...groups[0],
      status: 'pending',
      items: [{ ...groups[0].items[0], status: 'pending' }],
    },
  ];
  render(
    <TranscriptTrace
      conversation="conversation-a"
      groups={pending}
      live={{ running: true, reading: readingLabel(12, 41) }}
    />,
  );
  expect(within(row()).getByText('Reading section 12 of 41…')).toBeVisible();
});
