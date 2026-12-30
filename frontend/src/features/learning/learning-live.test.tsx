import {
  act,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import { LiveUpdates } from '../../api/live-updates';
import type { LiveFrame } from '../../api/types';
import { provideLive } from '../../live';
import { createFakePlatform } from '../../platform/fake';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import LearningHome from './LearningHome';
import { useLearning } from './learning-state';
import {
  downloadState,
  installedModel,
  learningSnapshot,
  NO_GPU,
  trainingRun,
  versionState,
} from './test-data';

/** The Learning tab's Personal model view, on the window's shared Learning state. */
function PersonalModelScreen() {
  const io = useLearning();
  return io?.snapshot ? (
    <LearningHome
      io={io}
      view="model"
      onViewChange={() => undefined}
      onOpenSettings={() => undefined}
    />
  ) : null;
}

const ready = (version: number) =>
  learningSnapshot({
    state: 'on',
    personal_model: installedModel({
      version: versionState({
        version,
        file_name: `row-bot-personal-v${version}-Q8_0.gguf`,
      }),
    }),
  });

it('once the examples are counted the Personal model shows the count without a reload (L-4)', async () => {
  // The count is made in the background; the training read polled meanwhile says when it's done, even when the
  // live update that announces it was missed.
  const model = installedModel();
  let onServer = learningSnapshot({
    state: 'on',
    personal_model: { ...model, examples: null },
    training: trainingRun({
      runner: { state: 'nothing_to_do', reason: 'counting' },
    }),
  });
  const counted = trainingRun({
    runner: { state: 'nothing_to_do', reason: 'no_data' },
  });
  const learning = vi.fn(async () => onServer);
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => ({
      status: 'ready',
      handshake: {
        instance_id: 'instance',
        client_session_id: 'counting-session',
        application_capabilities: [],
      },
    }),
    learning,
    learningTraining: vi.fn(async () => onServer.training),
    learningDownload: vi.fn(async () => downloadState()),
    learningHardware: vi.fn(async () => NO_GPU),
  } as unknown as ClientController;
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: createFakePlatform() }}
    >
      <MemoryRouter>
        <OverlayProvider>
          <PersonalModelScreen />
        </OverlayProvider>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  expect(await screen.findByText('Counting your examples…')).toBeVisible();

  onServer = learningSnapshot({
    state: 'on',
    personal_model: {
      ...model,
      examples: { examples: 37, needed: 100, new_examples: 37, left_out: 4 },
    },
    training: counted,
  });
  expect(
    await screen.findByText(
      /^Needs more examples · 37 of 100/,
      {},
      { timeout: 5000 },
    ),
  ).toBeVisible();
  expect(screen.queryByText('Counting your examples…')).toBeNull();
  expect(learning).toHaveBeenCalledTimes(2);
});

it('an answer refused because Learning changed is sent again with what a new read says, never an older one', async () => {
  const at = (revision: string) => learningSnapshot({ state: 'on', revision });
  const reads: ((snapshot: ReturnType<typeof at>) => void)[] = [];
  const executeLearning = vi.fn(async (command: { revision: string }) => {
    if (command.revision !== 'after')
      throw { code: 'learning_revision_conflict', status: 409 };
    return { snapshot: at('after') };
  });
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => ({
      status: 'ready',
      handshake: {
        instance_id: 'instance',
        client_session_id: 'conflict-session',
        application_capabilities: [],
      },
    }),
    learning: () =>
      new Promise((resolve) => {
        reads.push(resolve);
      }),
    executeLearning,
  } as unknown as ClientController;
  const { result } = renderHook(() => useLearning()!, {
    wrapper: ({ children }) => (
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        {children}
      </RuntimeContext.Provider>
    ),
  });
  await act(async () => reads[0](at('before')));
  // A read from before the change is still on its way when the answer is refused.
  act(() => void result.current.reload());
  const answered = result.current.run('answer_download', { answer: 'not_now' });
  await waitFor(() => expect(executeLearning).toHaveBeenCalledOnce());
  await act(async () => reads[1](at('before')));
  await waitFor(() => expect(reads).toHaveLength(3));
  await act(async () => reads[2](at('after')));
  await expect(answered).resolves.toBeTruthy();
  expect(executeLearning.mock.calls.map(([sent]) => sent.revision)).toEqual([
    'before',
    'after',
  ]);
});

it('a version made ready in the background shows at once, without a reload (O127)', async () => {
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
  const send = (revision: number, learning: number) =>
    frames.shift()?.({
      epoch: 'server-a',
      revision,
      topics: {
        conversations: 0,
        runs: 0,
        approvals: 0,
        helpers: 0,
        processes: 0,
        monitor: 0,
        models: 0,
        learning,
      },
    });
  let onServer = ready(1);
  const learning = vi.fn(async () => onServer);
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => ({
      status: 'ready',
      handshake: {
        instance_id: 'instance',
        client_session_id: 'session',
        application_capabilities: [],
      },
    }),
    learning,
    learningTraining: vi.fn(async () => trainingRun()),
    learningDownload: vi.fn(async () => downloadState()),
    learningHardware: vi.fn(async () => NO_GPU),
  } as unknown as ClientController;
  provideLive(live);
  live.start();
  try {
    render(
      <RuntimeContext.Provider
        value={{ controller, platform: createFakePlatform() }}
      >
        <MemoryRouter>
          <OverlayProvider>
            <PersonalModelScreen />
          </OverlayProvider>
        </MemoryRouter>
      </RuntimeContext.Provider>,
    );
    expect(await screen.findByText('v1 is ready to compare')).toBeVisible();
    // The window's first frame is where things stand.
    await waitFor(() => expect(frames).toHaveLength(1));
    act(() => void send(1, 0));
    await waitFor(() => expect(live.connected).toBe(true));

    // Overnight: v3 is made ready while the screen stays open.
    onServer = ready(3);
    await waitFor(() => expect(frames).toHaveLength(1));
    act(() => void send(2, 1));

    expect(await screen.findByText('v3 is ready to compare')).toBeVisible();
    expect(screen.queryByText('v1 is ready to compare')).toBeNull();
    expect(learning).toHaveBeenCalledTimes(2);
  } finally {
    live.stop();
  }
});
