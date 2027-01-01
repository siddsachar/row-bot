import { act, fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import {
  createDocumentJobsSession,
  DocumentJobs,
  QUEUE_POLL_MS,
  type DocumentJobsTransport,
  type DocumentQueueItem,
  type DocumentQueuePage,
  type DocumentControlReceipt,
} from './DocumentJobs';

const batch: DocumentQueueItem = {
  id: 'batch',
  batch_id: null,
  name: '',
  status: 'queued',
  stage: null,
  pause_requested: false,
  cancel_requested: false,
  attempt: null,
  index_current: null,
  index_total: null,
  extraction_current: null,
  extraction_total: null,
  error_code: null,
  revision: 'batch-revision',
};
const job: DocumentQueueItem = {
  ...batch,
  id: 'job',
  batch_id: 'batch',
  name: 'Example.txt',
  stage: 'parse',
  attempt: 1,
};
function page(
  items: DocumentQueueItem[],
  next_cursor: string | null = null,
): DocumentQueuePage {
  return {
    revision: 'page-revision',
    items,
    total: items.length,
    next_cursor,
    availability: 'available',
  };
}
function fixture() {
  const transport: DocumentJobsTransport = {
    batches: vi.fn(async () => page([batch])),
    jobs: vi.fn(async () => page([job])),
    review: vi.fn(async (action, payload) => ({
      review_id: 'review',
      action,
      target_id: (payload.target_id as string) ?? null,
      batch_ids: ['batch'],
      revision: 'review-revision',
      intent_digest: 'digest',
      provider_work: action.endsWith('retry') || action.endsWith('resume'),
      retains_work:
        action.endsWith('clear_finished') || action.endsWith('retry'),
    })),
    execute: vi.fn<DocumentJobsTransport['execute']>(async (command) => ({
      command_id: command.command_id,
      status: 'completed',
      outcome: 'paused',
      target_id: 'batch',
      batch_ids: ['batch'],
      saved_status: 'paused',
      count: 1,
      retained_work: false,
    })),
    receipt: vi.fn<DocumentJobsTransport['receipt']>(async (command_id) => ({
      command_id,
      status: 'partial',
      code: 'document_outcome_uncertain',
    })),
  };
  const guard = vi.fn();
  const session = createDocumentJobsSession(
    transport,
    guard,
    () => 'original-command',
  );
  return { transport, guard, session };
}

describe('document queue retained controls', () => {
  it('does not load or mutate on mount and pauses in one click', async () => {
    const { session, transport } = fixture();
    const { container } = render(<DocumentJobs session={session} />);
    expect(transport.batches).not.toHaveBeenCalled();
    // Until it has loaded it says nothing, so the list below doesn't jump.
    expect(container).toBeEmptyDOMElement();
    await act(() => session.load());
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
    });
    expect(transport.execute).toHaveBeenCalledTimes(1);
    // The outcome reads in words, not as a saved code.
    expect(screen.getByRole('status')).toHaveTextContent(/^Paused\.$/);
  });

  it('retains unknown original review and uses only receipt recovery after remount', async () => {
    const { session, transport } = fixture();
    vi.mocked(transport.execute).mockRejectedValue(
      new Error('lost acknowledgement'),
    );
    await session.load();
    await session.review('document.batch.pause', 'batch');
    await expect(session.confirm()).rejects.toThrow('lost acknowledgement');
    const first = render(<DocumentJobs session={session} />);
    first.unmount();
    render(<DocumentJobs session={session} />);
    expect(session.isPending()).toBe(true);
    await expect(session.confirm()).rejects.toThrow('document_control_pending');
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
    });
    expect(transport.receipt).toHaveBeenCalledWith('original-command');
    expect(transport.execute).toHaveBeenCalledTimes(1);
    expect(session.getSnapshot().review?.review_id).toBe('review');
  });

  it('keeps single submission ownership while the request is pending', async () => {
    const { session, transport } = fixture();
    let finish!: (value: DocumentControlReceipt) => void;
    vi.mocked(transport.execute).mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    await session.load();
    await session.review('document.batch.pause', 'batch');
    const pending = session.confirm();
    await Promise.resolve();
    await expect(session.load()).rejects.toThrow('document_control_pending');
    await expect(
      session.review('document.batch.cancel', 'batch'),
    ).rejects.toThrow('document_control_pending');
    finish({ command_id: 'original-command', status: 'partial' });
    await pending;
    expect(transport.execute).toHaveBeenCalledTimes(1);
  });

  it.each(['document.job.retry', 'document.batch.resume'] as const)(
    'runs %s once after the read under way, however often it is pressed meanwhile',
    async (action) => {
      const { session, transport } = fixture();
      const retry = action === 'document.job.retry';
      const target = retry ? 'job' : 'batch';
      vi.mocked(transport.execute).mockResolvedValue({
        command_id: 'original-command',
        status: 'completed',
        outcome: retry ? 'retried' : 'resumed',
        target_id: target,
        batch_ids: ['batch'],
      });
      let answer!: (value: DocumentQueuePage) => void;
      vi.mocked(transport.batches).mockImplementationOnce(
        () => new Promise((resolve) => (answer = resolve)),
      );
      const press = () =>
        retry ? session.retry('job', 'batch') : session.start(action, 'batch');
      const first = session.load();
      const presses = [press(), press()];
      await new Promise((resolve) => setTimeout(resolve));
      expect(transport.review).not.toHaveBeenCalled();
      answer(page([batch]));
      await Promise.all([first, ...presses]);
      expect(transport.execute).toHaveBeenCalledTimes(1);
      expect(session.getSnapshot().receipt?.status).toBe('completed');
    },
  );

  it('reads the queue again after the read under way, for what was added meanwhile', async () => {
    const { session, transport } = fixture();
    let answer!: (value: DocumentQueuePage) => void;
    vi.mocked(transport.batches).mockImplementationOnce(
      () => new Promise((resolve) => (answer = resolve)),
    );
    const first = session.load();
    const second = session.load();
    await Promise.resolve();
    answer(page([]));
    await Promise.all([first, second]);
    expect(session.getSnapshot().batches?.items).toHaveLength(1);
  });

  it('purges authority and ignores late queue reads', async () => {
    const { session, transport } = fixture();
    let finish!: (value: DocumentQueuePage) => void;
    vi.mocked(transport.batches).mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const pending = session.load();
    await Promise.resolve();
    session.purge();
    finish(page([batch]));
    await expect(pending).rejects.toThrow('authentication_required');
    expect(session.getSnapshot().batches).toBeNull();
    await expect(session.load()).rejects.toThrow('authentication_required');
  });

  it('does not apply an old completed receipt after auth loss', async () => {
    const { session, transport } = fixture();
    let finish!: (value: DocumentControlReceipt) => void;
    vi.mocked(transport.execute).mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    await session.load();
    await session.review('document.batch.pause', 'batch');
    const pending = session.confirm();
    await Promise.resolve();
    session.purge();
    finish({
      command_id: 'original-command',
      status: 'completed',
      outcome: 'paused',
      target_id: 'batch',
      batch_ids: ['batch'],
    });
    await expect(pending).rejects.toThrow('authentication_required');
    expect(session.getSnapshot().receipt).toBeNull();
  });

  it('paginates both lists and rejects a changed page revision', async () => {
    const { session, transport } = fixture();
    vi.mocked(transport.batches)
      .mockResolvedValueOnce(page([batch], 'batch-cursor'))
      .mockResolvedValueOnce(page([{ ...batch, id: 'next' }]));
    await session.load();
    await session.nextBatches();
    expect(transport.batches).toHaveBeenLastCalledWith('batch-cursor');
    vi.mocked(transport.jobs)
      .mockResolvedValueOnce(page([{ ...job, batch_id: 'next' }], 'job-cursor'))
      .mockResolvedValueOnce({ ...page([]), revision: 'changed' });
    await session.openBatch('next');
    await expect(session.nextJobs()).rejects.toThrow('document_queue_changed');
    expect(session.getSnapshot().jobs?.items[0].id).toBe('job');
  });

  it('captures only explicitly selected visible terminal batches for clearing', async () => {
    const { session, transport } = fixture();
    vi.mocked(transport.batches).mockResolvedValue(
      page([
        { ...batch, status: 'cancelled' },
        { ...batch, id: 'other' },
      ]),
    );
    await session.load();
    expect(() => session.selectFinished('other', true)).toThrow(
      'invalid_document_target',
    );
    session.selectFinished('batch', true);
    await session.review('document.jobs.clear_finished');
    expect(transport.review).toHaveBeenCalledWith(
      'document.jobs.clear_finished',
      { targets: [{ id: 'batch', revision: 'batch-revision' }] },
    );
    render(<DocumentJobs session={session} />);
    expect(screen.getByText(/Your documents stay/)).toBeVisible();
    // A change of mind leaves everything as it was.
    fireEvent.click(screen.getByRole('button', { name: 'Not now' }));
    expect(screen.queryByText(/Your documents stay/)).toBeNull();
    expect(transport.execute).not.toHaveBeenCalled();
  });

  it('retries a failed document in one click, with the current job revision', async () => {
    const { session, transport } = fixture();
    vi.mocked(transport.jobs).mockResolvedValue(
      page([{ ...job, status: 'failed' }]),
    );
    await session.load();
    await session.openBatch('batch');
    vi.mocked(transport.execute).mockRejectedValue(new Error('lost'));
    render(<DocumentJobs session={session} />);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /^Retry / }));
    });
    expect(transport.review).toHaveBeenCalledWith('document.job.retry', {
      target_id: 'job',
      revision: 'batch-revision',
    });
    // Nothing to confirm: only what a lost answer leaves to check.
    expect(
      screen.queryByRole('group', { name: 'Confirm document queue action' }),
    ).toBeNull();
    expect(screen.getByRole('button', { name: 'Check again' })).toBeVisible();
  });

  it('keeps cancellation truthfully requested while an active worker remains indexing', async () => {
    const { session, transport } = fixture();
    vi.mocked(transport.jobs).mockResolvedValue(
      page([{ ...job, status: 'indexing' }]),
    );
    vi.mocked(transport.execute).mockResolvedValue({
      command_id: 'original-command',
      status: 'completed',
      outcome: 'cancellation_requested',
      target_id: 'job',
      batch_ids: ['batch'],
      saved_status: 'indexing',
    });
    await session.load();
    await session.openBatch('batch');
    await session.review('document.job.cancel', 'job');
    await session.confirm();
    render(<DocumentJobs session={session} />);
    expect(screen.getByRole('status')).toHaveTextContent(
      'Cancelling. Row-Bot stops after the step it is on.',
    );
  });

  it('rejects a cross-target receipt and keeps original recovery pending', async () => {
    const { session, transport } = fixture();
    vi.mocked(transport.execute).mockResolvedValue({
      command_id: 'original-command',
      status: 'completed',
      outcome: 'paused',
      target_id: 'other',
      batch_ids: ['other'],
    });
    await session.load();
    await session.review('document.batch.pause', 'batch');
    await expect(session.confirm()).rejects.toThrow(
      'document_receipt_mismatch',
    );
    expect(session.getSnapshot().pending).toBe(true);
  });

  it('treats unavailable saved queue as an explicit failure', async () => {
    const { session, transport } = fixture();
    vi.mocked(transport.batches).mockResolvedValue({
      ...page([]),
      availability: 'unavailable',
    });
    await expect(session.load()).rejects.toThrow('document_queue_unavailable');
    expect(session.getSnapshot().batches).toBeNull();
    expect(session.getSnapshot().error).toBe(
      "The documents list couldn't be read. Try again.",
    );
  });
});

it('resumes every paused batch from one "Resume all", each through its own review (B258)', async () => {
  const paused = (id: string): DocumentQueueItem => ({
    ...batch,
    id,
    status: 'paused',
    pause_requested: true,
    revision: `${id}-revision`,
  });
  const transport: DocumentJobsTransport = {
    batches: vi.fn(async () => page([paused('one'), paused('two')])),
    jobs: vi.fn(async () => page([])),
    review: vi.fn(async (action, payload) => ({
      review_id: `review-${String(payload.target_id)}`,
      action,
      target_id: String(payload.target_id),
      batch_ids: [String(payload.target_id)],
      revision: 'review-revision',
      intent_digest: 'digest',
      provider_work: true,
      retains_work: false,
    })),
    execute: vi.fn(async (command) => ({
      command_id: command.command_id,
      status: 'completed' as const,
      outcome: 'resumed' as const,
      target_id: String(command.payload.target_id),
      batch_ids: [String(command.payload.target_id)],
      saved_status: 'queued',
      count: 1,
      retained_work: false,
    })),
    receipt: vi.fn(),
  };
  const session = createDocumentJobsSession(transport, vi.fn());
  render(<DocumentJobs session={session} />);
  await act(() => session.load());
  // Each paused batch also offers Resume in its own row.
  expect(screen.getAllByRole('button', { name: 'Resume' })).toHaveLength(2);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Resume all' }));
  });
  expect(transport.review).toHaveBeenCalledWith(
    'document.batch.resume',
    expect.objectContaining({ target_id: 'one' }),
  );
  expect(transport.review).toHaveBeenCalledWith(
    'document.batch.resume',
    expect.objectContaining({ target_id: 'two' }),
  );
  expect(transport.execute).toHaveBeenCalledTimes(2);
});

it.each([
  [['one', 'two', 'three'], '3 uploads wait for you.'],
  [['one'], '2 uploads go on, 1 waits for you.'],
  [['one', 'three'], '1 upload goes on, 2 wait for you.'],
  [[], 'Resumed.'],
])(
  '"Resume all" says what happened when these still wait: %j',
  async (waits, words) => {
    const { session, transport } = fixture();
    const rows = new Map<string, DocumentQueueItem>(
      ['one', 'two', 'three'].map((id) => [
        id,
        { ...batch, id, status: 'paused', pause_requested: true },
      ]),
    );
    vi.mocked(transport.batches).mockImplementation(async () =>
      page([...rows.values()]),
    );
    vi.mocked(transport.review).mockImplementation(async (action, payload) => ({
      review_id: 'review',
      action,
      target_id: String(payload.target_id),
      batch_ids: [String(payload.target_id)],
      revision: 'review-revision',
      intent_digest: 'digest',
      provider_work: true,
      retains_work: false,
    }));
    const said = new Set<string | null>();
    vi.mocked(transport.execute).mockImplementation(async (command) => {
      const id = String(command.payload.target_id);
      said.add(screen.queryByRole('status')?.textContent ?? null);
      const waiting = waits.includes(id);
      rows.set(id, {
        ...rows.get(id)!,
        status: waiting ? 'paused' : 'queued',
        pause_requested: waiting,
        reason: waiting ? 'asks' : null,
        sends_to: waiting ? 'Far box' : null,
      });
      return {
        command_id: command.command_id,
        status: 'completed',
        outcome: 'resumed',
        target_id: id,
        batch_ids: [id],
        saved_status: waiting ? 'paused' : 'queued',
        count: 1,
        retained_work: false,
      };
    });
    render(<DocumentJobs session={session} onProcess={vi.fn()} />);
    await act(() => session.load());
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Resume all' }));
    });
    expect(transport.execute).toHaveBeenCalledTimes(3);
    expect(screen.getByRole('status')).toHaveTextContent(words);
    expect([...said]).toEqual([null]); // Nothing before all of them are done.

    // Started since: the count no longer holds, so it goes.
    const [first] = waits;
    if (!first) return;
    rows.set(first, { ...rows.get(first)!, status: 'running', reason: null });
    await act(() => session.poll());
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  },
);

it('names each upload by its files and says why a document failed, in words', async () => {
  const { session, transport } = fixture();
  vi.mocked(transport.batches).mockResolvedValue(
    page([
      {
        ...batch,
        id: 'client_35720253abc',
        name: 'Quarterly report.pdf',
        document_count: 3,
        status: 'completed_with_errors',
      },
    ]),
  );
  vi.mocked(transport.jobs).mockResolvedValue(
    page([
      {
        ...job,
        batch_id: 'client_35720253abc',
        name: 'Quarterly report.pdf',
        status: 'failed',
        error_code: 'parse_failed',
      },
    ]),
  );
  await session.load();
  render(<DocumentJobs session={session} onProcess={vi.fn()} />);
  // A finished upload folds away under Finished (C1), with nothing above it.
  expect(screen.queryByText(/being added/i)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Refresh queue' })).toBeVisible();
  fireEvent.click(screen.getByText('Finished · 1'));
  expect(screen.getByText('Quarterly report.pdf and 2 more')).toBeVisible();
  expect(screen.queryByText(/client_|35720253/)).not.toBeInTheDocument();
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', {
        name: 'Show files in Quarterly report.pdf and 2 more',
      }),
    );
  });
  expect(screen.getByText('Failed')).toBeVisible();
  expect(screen.getByText(/couldn't read this file/)).toBeVisible();
  expect(screen.queryByText('parse_failed')).not.toBeInTheDocument();
  expect(
    screen.getByLabelText('Select Quarterly report.pdf and 2 more'),
  ).toBeVisible();
});

it('says when the uploads could not be read, and reads them again', async () => {
  const { session, transport } = fixture();
  vi.mocked(transport.batches)
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValue(page([{ ...batch, status: 'running' }]));
  render(<DocumentJobs session={session} />);
  await act(() => session.load().catch(() => undefined));
  expect(screen.getByRole('alert')).toBeVisible();
  expect(screen.queryByText(/being added/i)).not.toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Refresh queue' }));
  });
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.getByText('Being added · 1')).toBeVisible();
});

it('counts only the uploads still being added, and folds the finished ones away', async () => {
  const { session, transport } = fixture();
  vi.mocked(transport.batches).mockResolvedValue(
    page([
      { ...batch, id: 'one', name: 'Reading now.pdf', status: 'running' },
      { ...batch, id: 'two', name: 'Done already.pdf', status: 'completed' },
      { ...batch, id: 'three', name: 'Also done.md', status: 'cancelled' },
    ]),
  );
  await session.load();
  render(<DocumentJobs session={session} />);
  expect(screen.getByText('Being added · 1')).toBeVisible();
  expect(screen.getByText('Reading now.pdf')).toBeVisible();
  expect(screen.getByText('Done already.pdf')).not.toBeVisible();
  fireEvent.click(screen.getByText('Finished · 2'));
  expect(screen.getByText('Done already.pdf')).toBeVisible();
  expect(screen.getByLabelText('Select Also done.md')).toBeVisible();
});

it('says a failed document paused the rest of its batch, and what Process does (B330)', async () => {
  const { session, transport } = fixture();
  vi.mocked(transport.batches).mockResolvedValue(
    page([
      {
        ...batch,
        id: 'client_35720253abc',
        name: 'Annual report.pdf',
        document_count: 15,
        status: 'paused',
        pause_requested: true,
        failed_count: 1,
      },
    ]),
  );
  await session.load();
  render(<DocumentJobs session={session} onProcess={vi.fn()} />);
  expect(
    screen.getByText('Paused · 1 failed · Start reading reads the rest'),
  ).toBeVisible();
});

it('names the button a paused upload has, and no rest when it is one document (U102)', async () => {
  const { session, transport } = fixture();
  const paused = {
    ...batch,
    status: 'paused',
    pause_requested: true,
    failed_count: 1,
  } as const;
  vi.mocked(transport.batches).mockResolvedValue(
    page([
      { ...paused, id: 'from-a-chat', name: 'Lease.pdf', document_count: 4 },
      { ...paused, id: 'one-file', name: 'Boiler.pdf', document_count: 1 },
      { ...paused, id: 'stopped', failed_count: 0, reason: 'restarted' },
    ]),
  );
  await session.load();
  render(<DocumentJobs session={session} onProcess={vi.fn()} />);
  expect(screen.getAllByRole('button', { name: 'Resume' })).toHaveLength(3);
  expect(
    screen.getByText('Paused · 1 failed · Resume reads the rest'),
  ).toBeVisible();
  expect(screen.getByText('Paused · 1 failed')).toBeVisible();
  expect(
    screen.getByText('Stopped when Row-Bot closed. Resume continues it.'),
  ).toBeVisible();
});

it.each([
  ['restarted', 'Stopped when Row-Bot closed. Start reading continues it.'],
  [
    'changed',
    'Stopped · the model or a setting changed since you started it. Start reading continues it.',
  ],
  [
    'approval',
    'Stopped · Row-Bot needs your go-ahead again. Start reading continues it.',
  ],
  [
    'saving',
    'Read, but search over what it learned isn’t ready. Start reading continues it.',
  ],
] as const)('says why an upload stopped: %s', async (reason, words) => {
  const { session, transport } = fixture();
  vi.mocked(transport.batches).mockResolvedValue(
    page([
      {
        ...batch,
        id: 'client_1',
        name: 'Boiler manual.pdf',
        status: 'paused',
        pause_requested: true,
        reason,
      },
    ]),
  );
  await session.load();
  render(<DocumentJobs session={session} onProcess={vi.fn()} />);
  expect(screen.getByText(words)).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Start reading Boiler manual.pdf' }),
  ).toBeEnabled();
});

it.each([
  ['asks', 1, 'Waits for you: reading sends it to Far box'],
  ['asks', 3, 'Waits for you: reading sends them to Far box'],
  [
    'restarted',
    1,
    'Stopped when Row-Bot closed. Start reading sends it to Far box.',
  ],
] as const)(
  'names who gets an upload that waits: %s, %i',
  async (reason, document_count, words) => {
    const { session, transport } = fixture();
    vi.mocked(transport.batches).mockResolvedValue(
      page([
        {
          ...batch,
          id: 'client_1',
          name: 'Boiler manual.pdf',
          status: 'paused',
          pause_requested: true,
          document_count,
          reason,
          sends_to: 'Far box',
        },
      ]),
    );
    await session.load();
    render(<DocumentJobs session={session} onProcess={vi.fn()} />);
    expect(screen.getByText(words)).toBeVisible();
  },
);

it.each([
  [false, 1, 'Waits for you: reading needs a model. Choose one first.'],
  [
    true,
    2,
    'Waits for you: making them searchable needs a model. Choose one first.',
  ],
])(
  'says that an upload waits for a model when none is chosen (memory off: %s)',
  async (memoryOff, document_count, words) => {
    const { session, transport } = fixture();
    vi.mocked(transport.batches).mockResolvedValue(
      page([
        {
          ...batch,
          id: 'client_1',
          name: 'Boiler manual.pdf',
          status: 'paused',
          pause_requested: true,
          document_count,
          failed_count: 1,
          reason: 'no_model',
          sends_to: null,
        },
      ]),
    );
    await session.load();
    render(
      <DocumentJobs
        session={session}
        onProcess={vi.fn()}
        memoryOff={memoryOff}
      />,
    );
    expect(screen.getByText(words)).toBeVisible();
  },
);

it('says what a queued upload waits for', async () => {
  const { session, transport } = fixture();
  const queued = { ...batch, status: 'queued', pause_requested: false };
  vi.mocked(transport.batches).mockResolvedValue(
    page([
      { ...queued, id: 'client_1', name: 'One.pdf', status: 'running' },
      { ...queued, id: 'client_2', name: 'Two.pdf' },
      {
        ...queued,
        id: 'client_3',
        name: 'Three.pdf',
        reason: 'other_process',
      },
    ]),
  );
  await session.load();
  render(<DocumentJobs session={session} onProcess={vi.fn()} />);
  expect(screen.getByText('Processing')).toBeVisible();
  expect(
    screen.getByText('Queued · after the one being read now'),
  ).toBeVisible();
  expect(
    screen.getByText(
      'Queued · waits for another Row-Bot that is still closing',
    ),
  ).toBeVisible();
});

it('offers to make a waiting document searchable, not to read it, while memory is off', async () => {
  const { session, transport } = fixture();
  const waiting = { ...batch, status: 'paused', pause_requested: true };
  vi.mocked(transport.batches).mockResolvedValue(
    page([
      { ...waiting, id: 'client_1', name: 'Boiler manual.pdf' },
      {
        ...waiting,
        id: 'client_2',
        name: 'Annual report.pdf',
        failed_count: 1,
      },
      { ...waiting, id: 'client_3', name: 'Lease.pdf', reason: 'restarted' },
    ]),
  );
  await session.load();
  const process = vi.fn();
  render(<DocumentJobs session={session} onProcess={process} memoryOff />);
  expect(screen.queryByText(/Start reading/)).toBeNull();
  expect(
    screen.getByText(
      'Stopped when Row-Bot closed. Make searchable continues it.',
    ),
  ).toBeVisible();
  expect(
    screen.getByText('Paused · 1 failed · Make searchable takes the rest'),
  ).toBeVisible();
  fireEvent.click(
    screen.getByRole('button', { name: 'Make Boiler manual.pdf searchable' }),
  );
  expect(process).toHaveBeenCalledWith(
    expect.objectContaining({ id: 'client_1' }),
  );
});

it('reads the queue again by itself while documents are being added, and stops when they finish', async () => {
  vi.useFakeTimers();
  try {
    const { session, transport } = fixture();
    vi.mocked(transport.batches)
      .mockResolvedValueOnce(page([{ ...batch, status: 'queued' }]))
      .mockResolvedValueOnce(page([{ ...batch, status: 'running' }]))
      .mockResolvedValue(page([{ ...batch, status: 'completed' }]));
    await act(() => session.load());
    render(<DocumentJobs session={session} />);
    expect(screen.getByText('Queued')).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(QUEUE_POLL_MS));
    expect(screen.getByText('Processing')).toBeVisible();
    expect(screen.getByText('Being added · 1')).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(QUEUE_POLL_MS));
    // Done, it leaves "Being added" for Finished, where it still says how it ended.
    expect(screen.queryByText(/being added/i)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('Finished · 1'));
    expect(screen.getByText('Completed')).toBeVisible();
    await act(() => vi.advanceTimersByTimeAsync(QUEUE_POLL_MS * 3));
    expect(transport.batches).toHaveBeenCalledTimes(3);
  } finally {
    vi.useRealTimers();
  }
});

it('never reads over a choice in progress', async () => {
  const { session, transport } = fixture();
  await session.load();
  await session.review('document.batch.cancel', 'batch');
  await session.poll();
  expect(transport.batches).toHaveBeenCalledTimes(1);
  expect(session.getSnapshot().review?.action).toBe('document.batch.cancel');
});
