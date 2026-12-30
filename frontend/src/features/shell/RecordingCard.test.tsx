import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clientError } from '../../api/errors';
import type { RecordingView } from '../../api/types';
import { forgetMediaPreviews } from './MediaPreview';
import { RecordingCard } from './RecordingCard';
import { filesChanged } from './deleted-files';
import { UnlistedRecordings, WorkingFilesRow, cardOf } from './TranscriptCards';
import {
  RecordingIoContext,
  clockWords,
  recordingStatus,
  stoppedWords,
  type RecordingIo,
} from './recordings';
import { approvalQuestion, stepVerb } from './tool-activity';

const mock = vi.hoisted(() => ({ mediaAddress: vi.fn() }));
vi.mock('../../runtime', () => ({ useRuntime: () => ({ controller: mock }) }));
vi.mock('../../ui/overlays', () => ({
  useOverlay: () => ({
    open: vi.fn(),
    close: vi.fn(),
    dismiss: vi.fn(),
    notify: vi.fn(),
  }),
}));

function view(patch: Partial<RecordingView> = {}): RecordingView {
  return {
    recording_id: 'rec-1a2b3c4d',
    conversation_id: 'conversation-a',
    kind: 'browser',
    status: 'recording',
    started_at: '2026-10-14T10:00:00+00:00',
    ended_at: null,
    seconds: 42,
    max_seconds: 0,
    stopped_by: '',
    media_ref: null,
    later_parts: [],
    mime_type: null,
    size_bytes: null,
    problem: '',
    kept_in: '',
    kept_bytes: 0,
    ...patch,
  };
}

function io(current: RecordingView[]) {
  return {
    load: vi.fn(async () => ({
      items: [...current],
      recording: current.filter((item) => item.status === 'recording').length,
      on_this_computer: true,
    })),
    save: vi.fn(async (): Promise<RecordingView> => {
      throw new Error('nothing kept');
    }),
    reveal: vi.fn(async () => ({ status: 'opened' })),
    stop: vi.fn(async (id: string) => {
      const saved = view({
        ...current[0],
        recording_id: id,
        status: 'saved',
        stopped_by: 'you',
        seconds: 44,
        ended_at: '2026-10-14T10:00:44+00:00',
        media_ref: 'conversation-a:4b7c',
        mime_type: 'video/mp4',
        size_bytes: 3_250_000,
      });
      current.splice(0, current.length, saved);
      return saved;
    }),
  } satisfies RecordingIo;
}

function renderCard(recordings: RecordingIo) {
  return render(
    <RecordingIoContext.Provider value={recordings}>
      <RecordingCard
        recordingId="rec-1a2b3c4d"
        conversationId="conversation-a"
      />
    </RecordingIoContext.Provider>,
  );
}

beforeEach(() => {
  forgetMediaPreviews(mock);
  mock.mediaAddress.mockReset();
  mock.mediaAddress.mockImplementation(
    async (reference: string) => `/media/${reference}`,
  );
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(
    () => undefined,
  );
  vi.spyOn(HTMLMediaElement.prototype, 'load').mockImplementation(
    () => undefined,
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it('shows a recording in progress with its clock and Stop, and no limit for the browser', async () => {
  const recordings = io([view()]);
  renderCard(recordings);

  const card = await screen.findByRole('group', {
    name: 'Browser recording: Recording · 0:42',
  });
  expect(
    within(card).getByText("Recording Row-Bot's browser"),
  ).toBeInTheDocument();
  expect(within(card).queryByText(/Stops by itself/)).not.toBeInTheDocument();
  expect(
    within(card).getByRole('button', { name: 'Stop' }),
  ).toBeInTheDocument();
  expect(recordings.load).toHaveBeenCalledWith(
    'conversation-a',
    expect.anything(),
  );
});

type Page = Awaited<ReturnType<RecordingIo['load']>>;

it('answers from a read in flight however often it is asked again, then reads once more', async () => {
  const reads: { signal: AbortSignal; answer: (page: Page) => void }[] = [];
  const recordings: RecordingIo = {
    ...io([view()]),
    load: vi.fn<RecordingIo['load']>(
      (_scope, signal) =>
        new Promise<Page>((answer, fail) => {
          reads.push({ signal, answer });
          signal.addEventListener('abort', () =>
            fail(new DOMException('Aborted', 'AbortError')),
          );
        }),
    ),
  };
  renderCard(recordings);
  await waitFor(() => expect(reads).toHaveLength(1));

  // Asked again and again while the first read is out (as live events do).
  for (let ask = 0; ask < 3; ask += 1)
    await act(async () => {
      document.dispatchEvent(new Event('visibilitychange'));
      await new Promise((settle) => setTimeout(settle, 0));
    });
  expect(reads).toHaveLength(1);
  expect(reads[0].signal.aborted).toBe(false);

  await act(async () =>
    reads[0].answer({ items: [view()], recording: 1, on_this_computer: true }),
  );
  expect(
    await screen.findByRole('group', {
      name: 'Browser recording: Recording · 0:42',
    }),
  ).toBeInTheDocument();
  await waitFor(() => expect(reads).toHaveLength(2));
});

it("shows a screen recording's time limit", async () => {
  renderCard(io([view({ kind: 'screen', max_seconds: 300 })]));

  const card = await screen.findByRole('group', {
    name: 'Screen recording: Recording · 0:42',
  });
  expect(within(card).getByText('Stops by itself at 5:00')).toBeInTheDocument();
});

it('shows each part of a long recording with its own player (V8)', async () => {
  renderCard(
    io([
      view({
        status: 'saved',
        stopped_by: 'agent',
        seconds: 3725,
        ended_at: '2026-10-14T11:02:05+00:00',
        media_ref: 'conversation-a:part1',
        later_parts: ['conversation-a:part2', 'conversation-a:part3'],
        mime_type: 'video/mp4',
        size_bytes: 520 * 1024 * 1024,
      }),
    ]),
  );

  const card = await screen.findByRole('group', {
    name: 'Browser recording: 1:02:05 · 520.0 MB · 3 parts',
  });
  await waitFor(() => expect(card.querySelectorAll('video')).toHaveLength(3));
  for (const reference of [
    'conversation-a:part1',
    'conversation-a:part2',
    'conversation-a:part3',
  ])
    expect(mock.mediaAddress).toHaveBeenCalledWith(
      reference,
      expect.anything(),
    );
});

it('keeps following the recording when the settled card replaces the live one', async () => {
  const recordings = io([view()]);
  const shown = (place: string) => (
    <RecordingIoContext.Provider value={recordings}>
      <RecordingCard
        key={place}
        recordingId="rec-1a2b3c4d"
        conversationId="conversation-a"
      />
    </RecordingIoContext.Provider>
  );
  const { rerender } = render(shown('live'));
  await screen.findByRole('group', {
    name: 'Browser recording: Recording · 0:42',
  });
  rerender(shown('settled'));
  await screen.findByRole('group', {
    name: 'Browser recording: Recording · 0:42',
  });
});

it('stops it and shows the saved video with a player', async () => {
  const recordings = io([view({ kind: 'screen' })]);
  const { container } = renderCard(recordings);
  const card = await screen.findByRole('group', {
    name: /Screen recording: Recording/,
  });
  expect(within(card).getByText('Recording your screen')).toBeInTheDocument();

  fireEvent.click(within(card).getByRole('button', { name: 'Stop' }));

  const saved = await screen.findByRole('group', {
    name: 'Screen recording: 0:44 · 3.1 MB',
  });
  expect(recordings.stop).toHaveBeenCalledWith('rec-1a2b3c4d');
  expect(within(saved).getByText('Stopped by you')).toBeInTheDocument();
  expect(
    within(saved).queryByRole('button', { name: 'Stop' }),
  ).not.toBeInTheDocument();
  await waitFor(() =>
    expect(container.querySelector('video')).toHaveAttribute(
      'src',
      '/media/conversation-a:4b7c',
    ),
  );
  expect(mock.mediaAddress).toHaveBeenCalledWith(
    'conversation-a:4b7c',
    expect.anything(),
  );
});

it('keeps counting while it records, between reads too', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const started = Date.now() - 5000;
  const recordings = io([view({ seconds: 5 })]);
  // The server counts from when it started; the card counts on between reads.
  recordings.load.mockImplementation(async () => ({
    items: [view({ seconds: (Date.now() - started) / 1000 })],
    recording: 1,
    on_this_computer: true,
  }));
  renderCard(recordings);
  await screen.findByRole('group', { name: /Recording · 0:0[5-6]/ });

  await act(async () => {
    vi.advanceTimersByTime(3000);
  });

  await waitFor(() =>
    expect(
      screen.getByRole('group', { name: /Recording · 0:0[7-9]/ }),
    ).toBeInTheDocument(),
  );
});

it('says plainly why there is no video', async () => {
  renderCard(
    io([
      view({
        status: 'failed',
        problem: 'nothing_recorded',
        stopped_by: 'agent',
        seconds: 1,
      }),
    ]),
  );
  const card = await screen.findByRole('group', {
    name: 'Browser recording: Nothing was recorded.',
  });
  expect(within(card).getByText('Stopped by Row-Bot')).toBeInTheDocument();
  expect(card.querySelector('video')).toBeNull();
});

const kept = (patch: Partial<RecordingView> = {}) =>
  view({
    status: 'failed',
    problem: 'not_saved',
    stopped_by: 'you',
    kept_in: '~/.row-bot/recordings/conversation-a',
    kept_bytes: 3_250_000,
    ...patch,
  });

it("says where a video that couldn't be saved is, and saves it when asked again (5.6)", async () => {
  const recordings = io([kept()]);
  recordings.save.mockRejectedValueOnce(
    clientError({ code: 'recording_no_room' }),
  );
  recordings.save.mockImplementationOnce(async () =>
    view({
      status: 'saved',
      media_ref: 'conversation-a:4b7c',
      mime_type: 'video/mp4',
      size_bytes: 3_250_000,
    }),
  );
  const { container } = renderCard(recordings);
  const card = await screen.findByRole('group', {
    name: "Browser recording: The video couldn't be saved.",
  });
  expect(
    within(card).getByText(
      "It's kept on this computer, in ~/.row-bot/recordings/conversation-a (3.1 MB).",
    ),
  ).toBeInTheDocument();

  fireEvent.click(within(card).getByRole('button', { name: 'Show in folder' }));
  expect(recordings.reveal).toHaveBeenCalledWith('rec-1a2b3c4d');

  const again = () =>
    within(card).getByRole('button', { name: 'Try saving again' });
  fireEvent.click(again());
  expect(await within(card).findByRole('alert')).toHaveTextContent(
    /There isn't room on the disk .* The video is still kept\./,
  );
  fireEvent.click(again());
  await waitFor(() => expect(container.querySelector('video')).not.toBeNull());
  expect(screen.queryByText(/It's kept on/)).not.toBeInTheDocument();
});

it('offers only what can work: not saving a too large video again, no folder on another device', async () => {
  const recordings = io([kept({ problem: 'too_large', stopped_by: 'quit' })]);
  recordings.load.mockImplementation(async () => ({
    items: [kept({ problem: 'too_large', stopped_by: 'quit' })],
    recording: 0,
    on_this_computer: false,
  }));
  renderCard(recordings);
  expect(
    await screen.findByText(
      /^It's kept on Row-Bot's computer, in .* It may be cut short and not play\.$/,
    ),
  ).toBeInTheDocument();
  expect(screen.queryAllByRole('button')).toHaveLength(0);
});

it('never offers to save a video the person deleted, and shows it again after Undo', async () => {
  const current = [
    view({ status: 'failed', problem: 'deleted', stopped_by: 'you' }),
  ];
  const { container } = renderCard(io(current));
  const card = await screen.findByRole('group', {
    name: 'Browser recording: Deleted',
  });
  expect(within(card).queryAllByRole('button')).toHaveLength(0);
  expect(within(card).queryByText(/It's kept on/)).not.toBeInTheDocument();

  current[0] = view({
    status: 'saved',
    stopped_by: 'you',
    media_ref: 'conversation-a:4b7c',
    mime_type: 'video/mp4',
    size_bytes: 3_250_000,
  });
  act(() => filesChanged());
  await waitFor(() => expect(container.querySelector('video')).not.toBeNull());
});

it('never folds a kept video away among the working files', async () => {
  const recordings = io([kept()]);
  render(
    <RecordingIoContext.Provider value={recordings}>
      <WorkingFilesRow
        working={{
          media: [],
          cards: [{ kind: 'recording', recordingId: 'rec-1a2b3c4d' }],
        }}
        conversation="conversation-a"
      />
    </RecordingIoContext.Provider>,
  );
  expect(await screen.findByText(/It's kept on/)).toBeVisible();
  expect(screen.queryByText('1 working file')).not.toBeInTheDocument();
});

it('shows a kept video no card in the transcript shows', async () => {
  render(
    <RecordingIoContext.Provider value={io([kept()])}>
      <UnlistedRecordings conversation="conversation-a" shown={new Set()} />
    </RecordingIoContext.Provider>,
  );
  expect(
    await screen.findByRole('button', { name: 'Try saving again' }),
  ).toBeInTheDocument();
});

it('says so when the recording is no longer listed', async () => {
  renderCard(io([]));
  expect(
    await screen.findByText('This recording is no longer listed.'),
  ).toBeInTheDocument();
});

it('names its states in plain words', () => {
  expect(clockWords(42)).toBe('0:42');
  expect(clockWords(245)).toBe('4:05');
  expect(clockWords(3730)).toBe('1:02:10');
  expect(recordingStatus(view({ status: 'saving' }), 3).label).toBe(
    'Saving the video…',
  );
  expect(
    recordingStatus(view({ status: 'failed', problem: 'too_large' }), 3).label,
  ).toBe('The video was too large to keep in the chat.');
  expect(
    stoppedWords(
      view({ kind: 'screen', max_seconds: 300, stopped_by: 'limit' }),
    ),
  ).toBe('Stopped at its 5-minute limit');
  expect(stoppedWords(view({ stopped_by: 'disk' }))).toBe(
    'Stopped when the disk was nearly full',
  );
  expect(stoppedWords(view({ stopped_by: 'quit' }))).toBe(
    'Stopped when Row-Bot closed',
  );
  expect(stoppedWords(view({ stopped_by: 'turn_ended' }))).toBe(
    'Stopped when the reply ended',
  );
  expect(stoppedWords(view({ stopped_by: 'idle' }))).toBe(
    'Stopped after 10 minutes with no change on the page',
  );
  expect(stoppedWords(view({ max_seconds: 3600, stopped_by: 'limit' }))).toBe(
    'Stopped at its 60-minute limit',
  );
});

it('shows a running recording no card in the transcript shows, with Stop, until it ends (5.6)', async () => {
  // The reply that started it isn't among the rows loaded: nothing else in the chat shows it.
  const current = [
    view({ recording_id: 'rec-0000aaaa', seconds: 3600 * 19 }),
    view({ recording_id: 'rec-0000bbbb', seconds: 30 }),
    view({ recording_id: 'rec-0000cccc', seconds: 1 }),
    view({ recording_id: 'rec-0000dddd', status: 'saved', seconds: 90 }),
  ];
  const recordings = io(current);
  render(
    <RecordingIoContext.Provider value={recordings}>
      <UnlistedRecordings
        conversation="conversation-a"
        shown={new Set(['recording:rec-0000bbbb'])}
      />
    </RecordingIoContext.Provider>,
  );

  const card = await screen.findByRole('group', {
    name: 'Browser recording: Recording · 19:00:00',
  });
  expect(
    within(card).getByRole('button', { name: 'Stop' }),
  ).toBeInTheDocument();
  expect(screen.getAllByRole('group')).toHaveLength(1);
  expect(recordings.load).toHaveBeenCalledWith(
    'conversation-a',
    expect.anything(),
  );

  fireEvent.click(within(card).getByRole('button', { name: 'Stop' }));
  await waitFor(() =>
    expect(recordings.stop).toHaveBeenCalledWith('rec-0000aaaa'),
  );
  await waitFor(() => expect(screen.queryAllByRole('group')).toHaveLength(0));
});

it.each([
  ['during the turn that is running', 'turn-1', true],
  ['in a turn that has already ended', 'turn-1', false],
])(
  'shows a recording with no card that started after the chat was read, %s',
  async (_when, turn, running) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const current: RecordingView[] = [];
      const recordings = io(current);
      const chat = (props: { turn: string; running: boolean }) => (
        <RecordingIoContext.Provider value={recordings}>
          <UnlistedRecordings
            conversation="conversation-a"
            shown={new Set()}
            {...props}
          />
        </RecordingIoContext.Provider>
      );
      // The turn is known before its recording starts, and the chat reads an empty list.
      const { rerender } = render(chat({ turn: running ? turn : '', running }));
      await act(() => vi.advanceTimersByTimeAsync(100));
      expect(recordings.load).toHaveBeenCalled();
      expect(screen.queryAllByRole('group')).toHaveLength(0);

      current.push(view({ seconds: 12 }));
      rerender(chat({ turn, running }));
      await act(() => vi.advanceTimersByTimeAsync(6_000));

      const card = screen.getByRole('group', {
        name: /^Browser recording: Recording/,
      });
      expect(
        within(card).getByRole('button', { name: 'Stop' }),
      ).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  },
);

it('asks for recordings again only while a turn runs', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    const recordings = io([]);
    render(
      <RecordingIoContext.Provider value={recordings}>
        <UnlistedRecordings
          conversation="conversation-a"
          shown={new Set()}
          turn="turn-1"
          running={false}
        />
      </RecordingIoContext.Provider>,
    );
    await act(() => vi.advanceTimersByTimeAsync(100));
    const reads = recordings.load.mock.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(60_000));
    expect(recordings.load).toHaveBeenCalledTimes(reads);
  } finally {
    vi.useRealTimers();
  }
});

it("lists no chat's recordings without a chat", async () => {
  const recordings = io([view()]);
  const { container } = render(
    <RecordingIoContext.Provider value={recordings}>
      <UnlistedRecordings conversation={null} shown={new Set()} />
    </RecordingIoContext.Provider>,
  );

  await act(async () => new Promise((settle) => setTimeout(settle, 0)));
  expect(recordings.load).not.toHaveBeenCalled();
  expect(container).toBeEmptyDOMElement();
});

it('reads the step that started or stopped a recording as its card', () => {
  expect(
    cardOf({
      kind: 'recording',
      recording_id: 'rec-1a2b3c4d',
    } as Parameters<typeof cardOf>[0]),
  ).toEqual({ kind: 'recording', recordingId: 'rec-1a2b3c4d' });
  expect(approvalQuestion('browser_record')).toBe('Record the browser?');
  // Settled steps carry the canonical name.
  expect(stepVerb('Browser Screenshot', 'succeeded')).toBe('Took a screenshot');
  expect(stepVerb('Browser Viewport', 'succeeded')).toBe(
    'Changed the page size',
  );
  expect(stepVerb('Browser Navigate', 'succeeded')).toBe('Opened page');
});

it('never gives up reading a recording that may be running: it tries again, waiting longer, until a read answers (5.6)', async () => {
  vi.useFakeTimers();
  const recordings = io([view({ seconds: 3600 })]);
  const answer = recordings.load.getMockImplementation()!;
  let failures = 7;
  recordings.load.mockImplementation(async () => {
    if (failures > 0) {
      failures -= 1;
      throw new Error('Row-Bot is not answering');
    }
    return answer();
  });
  renderCard(recordings);
  await act(async () => vi.advanceTimersByTimeAsync(0));
  expect(recordings.load).toHaveBeenCalledTimes(1);
  expect(
    screen.getByText("Couldn't check this recording."),
  ).toBeInTheDocument();

  // 1 s, 2 s, 4 s, 8 s, 16 s, then 30 s at most between tries.
  for (const wait of [1000, 2000, 4000, 8000, 16_000, 30_000]) {
    const before = recordings.load.mock.calls.length;
    await act(async () => vi.advanceTimersByTimeAsync(wait - 1));
    expect(recordings.load).toHaveBeenCalledTimes(before);
    await act(async () => vi.advanceTimersByTimeAsync(1));
    expect(recordings.load).toHaveBeenCalledTimes(before + 1);
  }
  expect(failures).toBe(0);

  await act(async () => vi.advanceTimersByTimeAsync(30_000));
  const card = screen.getByRole('group', {
    name: 'Browser recording: Recording · 1:00:00',
  });
  expect(
    within(card).getByRole('button', { name: 'Stop' }),
  ).toBeInTheDocument();
});
