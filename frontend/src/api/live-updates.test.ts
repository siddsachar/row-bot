import { afterEach, describe, expect, it, vi } from 'vitest';
import { fallbackDue, LIVE_FALLBACK_MS, LiveUpdates } from './live-updates';
import {
  ClientController,
  LIST_AGAIN_MS,
  LIST_SIGNAL_WINDOW_MS,
  MODELS_SIGNAL_WINDOW_MS,
} from './controller';
import { FixtureTransport } from './fixtures';
import type { ConversationWorkspace, LiveFrame, NoticePage } from './types';

const frame = (
  revision: number,
  topics: Partial<LiveFrame['topics']> = {},
  epoch = 'server-a',
): LiveFrame => ({
  epoch,
  revision,
  topics: {
    conversations: 0,
    runs: 0,
    approvals: 0,
    helpers: 0,
    processes: 0,
    monitor: 0,
    learning: 0,
    ...topics,
  },
});

/** A live stream the test feeds frame by frame, and can drop. */
function stream() {
  let push: ((value: LiveFrame) => void) | null = null;
  let fail: ((error: Error) => void) | null = null;
  const queued: LiveFrame[] = [];
  let opened = 0;
  const transport = {
    async *observeLive(signal: AbortSignal): AsyncGenerator<LiveFrame> {
      opened += 1;
      while (!signal.aborted) {
        const next =
          queued.shift() ??
          (await new Promise<LiveFrame>((resolve, reject) => {
            push = resolve;
            fail = reject;
            signal.addEventListener('abort', () =>
              reject(new DOMException('Cancelled', 'AbortError')),
            );
          }));
        yield next;
      }
    },
  };
  return {
    transport,
    send(value: LiveFrame) {
      if (push) {
        const resolve = push;
        push = null;
        resolve(value);
      } else queued.push(value);
    },
    drop() {
      fail?.(new TypeError('Network unavailable'));
      push = null;
    },
    get opened() {
      return opened;
    },
  };
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
const noWait = () => Promise.resolve();

afterEach(() => vi.useRealTimers());

describe('live updates (B407)', () => {
  it('calls a topic’s subscribers when its revision moves on, and only then', async () => {
    const live = stream();
    const updates = new LiveUpdates(live.transport, noWait);
    const conversations = vi.fn();
    const approvals = vi.fn();
    const stop = updates.subscribe('conversations', conversations);
    updates.subscribe('approvals', approvals);
    updates.start();
    expect(updates.connected).toBe(false);
    // The window's first frame is where things stand: its screens read as
    // they open, so nothing reads again yet.
    live.send(frame(4, { conversations: 2, approvals: 1 }));
    await flush();
    expect(updates.connected).toBe(true);
    expect(conversations).not.toHaveBeenCalled();
    live.send(frame(5, { conversations: 3, approvals: 1 }));
    await flush();
    expect(conversations).toHaveBeenCalledTimes(1);
    expect(approvals).not.toHaveBeenCalled();
    stop();
    live.send(frame(6, { conversations: 4, approvals: 2 }));
    await flush();
    expect(conversations).toHaveBeenCalledTimes(1);
    expect(approvals).toHaveBeenCalledTimes(1);
    updates.stop();
  });

  it('reads again what changed between the window signing in and its first frame, and only that', async () => {
    const live = stream();
    const updates = new LiveUpdates(live.transport, noWait);
    const waits = vi.fn();
    const approvals = vi.fn();
    updates.subscribe('waits', waits);
    updates.subscribe('approvals', approvals);
    updates.start();
    // The screens read as they opened; a watch was made before the stream's
    // first frame, which already carries it.
    live.send({
      ...frame(5, { waits: 1, approvals: 2 }),
      baseline: frame(4, { waits: 0, approvals: 2 }),
    });
    await flush();
    expect(waits).toHaveBeenCalledTimes(1);
    expect(approvals).not.toHaveBeenCalled();
    // Later frames compare with the last one, as before.
    live.send(frame(6, { waits: 1, approvals: 3 }));
    await flush();
    expect(waits).toHaveBeenCalledTimes(1);
    expect(approvals).toHaveBeenCalledTimes(1);
    updates.stop();
  });

  it('reads every topic again after a reconnect, and after the window comes back', async () => {
    const live = stream();
    const updates = new LiveUpdates(live.transport, noWait);
    const runs = vi.fn();
    const monitor = vi.fn();
    updates.subscribe('runs', runs);
    updates.subscribe('monitor', monitor);
    updates.start();
    live.send(frame(1));
    await flush();
    live.send(frame(2, { learning: 1 }));
    await flush();
    expect(runs).not.toHaveBeenCalled();
    // The connection drops; nothing moved as far as the revisions say, but
    // whatever happened meanwhile is read again.
    live.drop();
    await flush();
    expect(updates.connected).toBe(false);
    live.send(frame(2, { learning: 1 }));
    await flush();
    expect(live.opened).toBe(2);
    expect(runs).toHaveBeenCalledTimes(1);
    expect(monitor).toHaveBeenCalledTimes(1);
    // Hidden, then shown again.
    updates.stop();
    updates.start();
    live.send(frame(2, { learning: 1 }));
    await flush();
    expect(runs).toHaveBeenCalledTimes(2);
    // A restarted server numbers from its own epoch: everything again.
    live.send(frame(0, {}, 'server-b'));
    await flush();
    expect(runs).toHaveBeenCalledTimes(3);
    expect(monitor).toHaveBeenCalledTimes(3);
    updates.stop();
  });

  it('long-polls from the last revision it saw when the stream never delivers', async () => {
    const asked: ({ after: number; epoch: string } | undefined)[] = [];
    const answers = [frame(7, { approvals: 3 }), frame(8, { approvals: 4 })];
    const approvals = vi.fn();
    const updates = new LiveUpdates(
      {
        // eslint-disable-next-line require-yield
        async *observeLive(): AsyncGenerator<LiveFrame> {
          throw new TypeError('Network unavailable');
        },
        pollLive: async (position, signal) => {
          asked.push(position);
          const next = answers.shift();
          if (next) return next;
          return new Promise<LiveFrame>((_, reject) =>
            signal.addEventListener('abort', () =>
              reject(new DOMException('Cancelled', 'AbortError')),
            ),
          );
        },
      },
      noWait,
    );
    updates.subscribe('approvals', approvals);
    updates.start();
    await vi.waitFor(() => expect(asked).toHaveLength(3));
    expect(asked).toEqual([
      undefined,
      { after: 7, epoch: 'server-a' },
      { after: 8, epoch: 'server-a' },
    ]);
    expect(approvals).toHaveBeenCalledTimes(1);
    updates.stop();
  });

  it('keeps a screen’s own pace while the stream is down, else a minute', () => {
    expect(fallbackDue(undefined, 0, 1000)).toBe(true);
    expect(fallbackDue({ connected: false }, 0, 1000)).toBe(true);
    expect(fallbackDue({ connected: true }, 0, LIVE_FALLBACK_MS - 1)).toBe(
      false,
    );
    expect(fallbackDue({ connected: true }, 0, LIVE_FALLBACK_MS)).toBe(true);
  });

  describe('a window showing a conversation uses one connection', () => {
    /** `carries: false` is a Row-Bot from before conversations' streams carried the updates. */
    async function open({ carries = true } = {}) {
      vi.useFakeTimers();
      const own = stream();
      const chat = stream();
      const streams = { own: 0, chat: 0 };
      const counted = async function* <T>(
        kind: 'own' | 'chat',
        frames: AsyncGenerator<T>,
      ) {
        streams[kind] += 1;
        try {
          yield* frames;
        } finally {
          streams[kind] -= 1;
        }
      };
      class OneConnection extends FixtureTransport {
        observeLive = (signal: AbortSignal) =>
          counted('own', own.transport.observeLive(signal));
        override observe(
          _subscription: string,
          _cursor: string,
          signal: AbortSignal,
        ) {
          return counted(
            'chat',
            (async function* () {
              for await (const live of chat.transport.observeLive(signal))
                if (carries) yield { live } as never; // The fixture streams carry events only.
            })(),
          );
        }
      }
      const transport = new OneConnection({ scenario: 'normal' });
      const controller = new ClientController(transport);
      const approvals = vi.fn();
      const runs = vi.fn();
      controller.live.subscribe('approvals', approvals);
      controller.live.subscribe('runs', runs);
      await controller.start();
      own.send(frame(1));
      await vi.advanceTimersByTimeAsync(0);
      const selecting = controller.selectConversation('conversation-a');
      await vi.advanceTimersByTimeAsync(0);
      await selecting;
      chat.send(frame(1));
      await vi.advanceTimersByTimeAsync(5000);
      const show = async (leave: () => unknown) => {
        const done = leave();
        await vi.advanceTimersByTimeAsync(0);
        await done;
      };
      return {
        ...{ controller, transport, own, chat, streams, approvals, runs },
        show,
      };
    }

    it('hears app-wide updates on the conversation’s stream', async () => {
      const { controller, chat, streams, approvals, runs } = await open();
      expect(streams).toEqual({ own: 0, chat: 1 });
      expect(approvals).not.toHaveBeenCalled();
      chat.send(frame(2, { approvals: 1 }));
      await vi.advanceTimersByTimeAsync(0);
      expect(approvals).toHaveBeenCalledTimes(1);
      expect(runs).not.toHaveBeenCalled();
      controller.dispose();
      await vi.advanceTimersByTimeAsync(5000);
      expect(streams).toEqual({ own: 0, chat: 0 });
    });

    it('opens its own when the conversation’s ends, and misses nothing between', async () => {
      const { controller, transport, own, chat, streams, approvals, runs } =
        await open();
      vi.spyOn(transport, 'observe').mockImplementation(() => {
        throw new TypeError('Network unavailable');
      });
      chat.drop();
      await vi.advanceTimersByTimeAsync(0);
      // Meanwhile screens read at their own pace.
      expect(controller.live.connected).toBe(false);
      await vi.advanceTimersByTimeAsync(1000);
      expect(streams).toEqual({ own: 1, chat: 0 });
      own.send(frame(2, { approvals: 1 }));
      await vi.advanceTimersByTimeAsync(0);
      expect(controller.live.connected).toBe(true);
      // As after any reconnect, every topic is read again.
      expect(approvals).toHaveBeenCalledTimes(1);
      expect(runs).toHaveBeenCalledTimes(1);
      controller.dispose();
    });

    it('moves with the person from chat to chat, and hears what changed between', async () => {
      const { controller, transport, own, chat, streams, approvals, show } =
        await open();
      await show(() => controller.selectConversation('conversation-2'));
      // Raised while neither conversation's stream was open.
      chat.send(frame(2, { approvals: 1 }));
      await vi.advanceTimersByTimeAsync(5000);
      expect(approvals).toHaveBeenCalledTimes(1);
      expect(streams).toEqual({ own: 0, chat: 1 });
      // A chat slow to open: its own stream meanwhile, and never both after.
      const { getConversation } = transport;
      vi.spyOn(transport, 'getConversation').mockImplementationOnce(
        async (id, signal) => {
          await new Promise((resolve) => setTimeout(resolve, 3000));
          return getConversation.call(transport, id, signal);
        },
      );
      const slow = controller.selectConversation('conversation-3');
      await vi.advanceTimersByTimeAsync(2000);
      expect(streams).toEqual({ own: 1, chat: 0 });
      own.send(frame(3, { approvals: 2 }));
      await vi.advanceTimersByTimeAsync(1000);
      await slow;
      expect(approvals).toHaveBeenCalledTimes(2);
      chat.send(frame(4, { approvals: 3 }));
      await vi.advanceTimersByTimeAsync(5000);
      expect(approvals).toHaveBeenCalledTimes(3);
      expect(streams).toEqual({ own: 0, chat: 1 });
      controller.dispose();
    });

    it('keeps the updates when a conversation cannot be followed, and none once signed out', async () => {
      const { controller, transport, own, streams, approvals, show } =
        await open();
      const subscribing = vi.spyOn(transport, 'subscribe').mockRejectedValue({
        code: 'not_found',
        status: 404,
        recovery: 'none',
      });
      await show(() => controller.selectConversation('conversation-2'));
      await vi.advanceTimersByTimeAsync(5000);
      expect(subscribing).toHaveBeenCalled();
      expect(streams).toEqual({ own: 1, chat: 0 });
      own.send(frame(2, { approvals: 1 }));
      await vi.advanceTimersByTimeAsync(0);
      expect(approvals).toHaveBeenCalledTimes(1);
      subscribing.mockRejectedValue({
        code: 'authentication_required',
        status: 401,
        recovery: 'authenticate',
      });
      await show(() => controller.selectConversation('conversation-a'));
      await vi.advanceTimersByTimeAsync(5000);
      expect(controller.getSnapshot().status).toBe('unauthorized');
      expect(streams).toEqual({ own: 0, chat: 0 });
      controller.dispose();
    });

    it('keeps its own with an older Row-Bot, whose conversations bring none', async () => {
      const { controller, own, streams, approvals, show } = await open({
        carries: false,
      });
      expect(streams).toEqual({ own: 1, chat: 1 });
      await show(() => controller.selectConversation('conversation-2'));
      await vi.advanceTimersByTimeAsync(5000);
      expect(streams).toEqual({ own: 1, chat: 1 });
      own.send(frame(2, { approvals: 1 }));
      await vi.advanceTimersByTimeAsync(0);
      expect(approvals).toHaveBeenCalledTimes(1);
      controller.dispose();
    });

    it('reads every topic again when the window is shown after being hidden', async () => {
      const { controller, chat, streams, approvals, runs } = await open();
      controller.setVisible(false);
      await vi.advanceTimersByTimeAsync(5000);
      expect(streams).toEqual({ own: 0, chat: 0 });
      controller.setVisible(true);
      await vi.advanceTimersByTimeAsync(0);
      chat.send(frame(1));
      await vi.advanceTimersByTimeAsync(5000);
      expect(streams).toEqual({ own: 0, chat: 1 });
      expect(approvals).toHaveBeenCalledTimes(1);
      expect(runs).toHaveBeenCalledTimes(1);
      controller.dispose();
    });
  });

  /** A started window with its live stream open, and the list's reads counted. */
  async function sidebar() {
    vi.useFakeTimers();
    const live = stream();
    const transport = Object.assign(
      new FixtureTransport({ scenario: 'normal' }),
      live.transport,
    );
    const controller = new ClientController(transport);
    await controller.start();
    live.send(frame(1));
    await vi.advanceTimersByTimeAsync(0);
    expect(controller.getSnapshot().conversations.length).toBeGreaterThan(0);
    const rows = [...controller.getSnapshot().conversations];
    const listing = vi
      .spyOn(transport, 'listConversations')
      .mockImplementation(async () => ({
        items: [...rows],
        has_more: false,
        next_cursor: null,
      }));
    let revision = 1;
    let conversations = 0;
    /** The server publishes on `conversations` (one frame per stream tick). */
    const signal = async () => {
      live.send(frame(++revision, { conversations: ++conversations }));
      await vi.advanceTimersByTimeAsync(0);
    };
    return { controller, transport, rows, listing, signal };
  }

  it('shows a conversation a background run started in the sidebar within a second', async () => {
    const { controller, rows, listing, signal } = await sidebar();
    rows.unshift({
      ...rows[0],
      id: 'run-morning-digest',
      title: 'Morning digest',
    });
    await signal();
    await vi.advanceTimersByTimeAsync(LIST_SIGNAL_WINDOW_MS);
    expect(listing).toHaveBeenCalledTimes(1);
    expect(controller.getSnapshot().conversations[0]?.title).toBe(
      'Morning digest',
    );
    expect(controller.getSnapshot().loadingConversations).toBe(false);
    controller.dispose();
  });

  it('tells the open chat and the pickers that a model check ended, without a reload', async () => {
    vi.useFakeTimers();
    const live = stream();
    const transport = Object.assign(
      new FixtureTransport({ scenario: 'normal' }),
      live.transport,
    );
    const controller = new ClientController(transport);
    await controller.start();
    live.send(frame(1, { models: 4 }));
    await vi.advanceTimersByTimeAsync(0);
    const id = controller.getSnapshot().conversations[0]!.id;
    const checked = (state: 'checking' | 'ready') =>
      ({
        conversation_id: id,
        model_status: { state },
        actions: [],
      }) as unknown as ConversationWorkspace;
    const workspace = vi.fn(async () => checked('checking'));
    Object.assign(transport, { workspace });
    const selecting = controller.selectConversation(id);
    await vi.advanceTimersByTimeAsync(0);
    await selecting;
    expect(controller.getSnapshot().workspace?.model_status?.state).toBe(
      'checking',
    );
    const reads = workspace.mock.calls.length;
    const connects = transport.counters.connects;

    // The check ends: it says so more than once, and is read once.
    workspace.mockImplementation(async () => checked('ready'));
    controller.live.carry(frame(2, { models: 5 }));
    controller.live.carry(frame(3, { models: 6 }));
    await vi.advanceTimersByTimeAsync(MODELS_SIGNAL_WINDOW_MS);
    expect(controller.getSnapshot().workspace?.model_status?.state).toBe(
      'ready',
    );
    expect(workspace).toHaveBeenCalledTimes(reads + 1);
    expect(transport.counters.connects).toBe(connects + 1);

    // A reconnect with the same models reads nothing again.
    controller.live.lost();
    controller.live.carry(frame(4, { models: 6 }));
    await vi.advanceTimersByTimeAsync(MODELS_SIGNAL_WINDOW_MS);
    expect(workspace).toHaveBeenCalledTimes(reads + 1);
    controller.dispose();
  });

  it('reads the list once for a burst of changes, at the end of its window', async () => {
    const { controller, listing, signal } = await sidebar();
    // A turn starting: its name, its state and the chat moving up, in ticks.
    await signal();
    await vi.advanceTimersByTimeAsync(250);
    await signal();
    await vi.advanceTimersByTimeAsync(250);
    await signal();
    expect(listing).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(LIST_SIGNAL_WINDOW_MS - 500 - 1);
    expect(listing).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(listing).toHaveBeenCalledTimes(1);
    // Steady changes read at most once a window, never later than it.
    for (let tick = 0; tick < 8; tick++) {
      await signal();
      await vi.advanceTimersByTimeAsync(250);
    }
    expect(listing).toHaveBeenCalledTimes(3);
    await vi.advanceTimersByTimeAsync(LIST_SIGNAL_WINDOW_MS);
    expect(listing).toHaveBeenCalledTimes(3);
    controller.dispose();
  });

  it('reads once more after a read in flight when the list changed meanwhile', async () => {
    const { controller, rows, listing, signal } = await sidebar();
    let answer!: () => void;
    listing.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          answer = () =>
            resolve({ items: [...rows], has_more: false, next_cursor: null });
        }),
    );
    await signal();
    await vi.advanceTimersByTimeAsync(LIST_SIGNAL_WINDOW_MS);
    expect(listing).toHaveBeenCalledTimes(1);
    // Renamed while the first read is still out: its window ends first.
    rows[0] = { ...rows[0], title: 'Quarterly numbers' };
    await signal();
    await vi.advanceTimersByTimeAsync(LIST_SIGNAL_WINDOW_MS);
    expect(listing).toHaveBeenCalledTimes(1);
    answer();
    await vi.advanceTimersByTimeAsync(0);
    expect(listing).toHaveBeenCalledTimes(2);
    expect(controller.getSnapshot().conversations[0]?.title).toBe(
      'Quarterly numbers',
    );
    controller.dispose();
  });

  /** The line drops (every read of the list is lost) until `back()`. */
  function cut(listing: Awaited<ReturnType<typeof sidebar>>['listing']) {
    const answers = listing.getMockImplementation()!;
    listing.mockImplementation(async () => {
      throw new TypeError('Failed to fetch');
    });
    return { back: () => listing.mockImplementation(answers) };
  }

  it.each(['after a message', 'for a change elsewhere'])(
    'a read of the list %s that the line lost says nothing, and goes again until it arrives',
    async (read) => {
      const { controller, rows, listing, signal } = await sidebar();
      const line = cut(listing);
      if (read === 'after a message')
        await controller.loadMoreConversations(true);
      else {
        await signal();
        await vi.advanceTimersByTimeAsync(LIST_SIGNAL_WINDOW_MS);
      }
      expect(listing).toHaveBeenCalledTimes(1);
      expect(controller.getSnapshot()).toMatchObject({
        conversationListError: null,
        loadingConversations: false,
      });
      expect(controller.getSnapshot().conversations).toHaveLength(rows.length);

      await vi.advanceTimersByTimeAsync(LIST_AGAIN_MS);
      expect(listing).toHaveBeenCalledTimes(2); // Still lost.
      rows[0] = { ...rows[0], title: 'Quarterly numbers' };
      line.back();
      await vi.advanceTimersByTimeAsync(LIST_AGAIN_MS);
      expect(controller.getSnapshot().conversations[0]?.title).toBe(
        'Quarterly numbers',
      );
      await vi.advanceTimersByTimeAsync(3 * LIST_AGAIN_MS);
      expect(listing).toHaveBeenCalledTimes(3);
      controller.dispose();
    },
  );

  it('older chats the line lost say so, and only until it is back', async () => {
    const { controller, rows, listing } = await sidebar();
    listing.mockImplementation(async () => ({
      items: [...rows],
      has_more: true,
      next_cursor: 'older',
    }));
    await controller.loadMoreConversations(true);
    const line = cut(listing);
    await controller.loadMoreConversations();
    const said = () => controller.getSnapshot().conversationListError?.code;
    expect(said()).toBe('network_unavailable');
    await vi.advanceTimersByTimeAsync(LIST_AGAIN_MS);
    expect(said()).toBe('network_unavailable');
    line.back();
    await vi.advanceTimersByTimeAsync(LIST_AGAIN_MS);
    expect(said()).toBeUndefined();
    controller.dispose();
  });

  it('a type filter the line lost is filled in once it is back, and then keeps its chats', async () => {
    const { controller, rows, listing } = await sidebar();
    const line = cut(listing);
    await controller.setTypedConversations('artifact');
    const typed = () => controller.getSnapshot().typedConversations!;
    expect(typed().error?.code).toBe('network_unavailable');
    line.back();
    await vi.advanceTimersByTimeAsync(LIST_AGAIN_MS);
    expect(typed()).toMatchObject({ error: null, loading: false });
    expect(typed().rows).toHaveLength(rows.length);

    cut(listing);
    await controller.loadMoreConversations(true);
    expect(typed()).toMatchObject({ error: null, loading: false });
    expect(typed().rows).toHaveLength(rows.length);
    controller.dispose();
  });

  it('closes the open chat when another window deleted it (G37)', async () => {
    const { controller, transport, rows, signal } = await sidebar();
    const open = rows[0]!.id;
    const selecting = controller.selectConversation(open);
    await vi.advanceTimersByTimeAsync(0);
    await selecting;
    expect(controller.getSnapshot().selectedConversationId).toBe(open);
    // Deleted from another window: gone from the list and from the server.
    rows.splice(0, 1);
    vi.spyOn(transport, 'getConversation').mockRejectedValue({
      code: 'not_found',
      status: 404,
    });
    await signal();
    await vi.advanceTimersByTimeAsync(LIST_SIGNAL_WINDOW_MS);
    const state = controller.getSnapshot();
    expect(state.selectedConversationId).toBeNull();
    expect(state.deletedConversationId).toBe(open);
    expect(state.conversations.some((row) => row.id === open)).toBe(false);
    controller.dispose();
  });

  it('keeps the open chat when it only moved off the list’s first page', async () => {
    const { controller, rows, signal } = await sidebar();
    const open = rows[0]!.id;
    const selecting = controller.selectConversation(open);
    await vi.advanceTimersByTimeAsync(0);
    await selecting;
    rows.splice(0, 1);
    await signal();
    await vi.advanceTimersByTimeAsync(LIST_SIGNAL_WINDOW_MS);
    expect(controller.getSnapshot().selectedConversationId).toBe(open);
    controller.dispose();
  });

  it('shows "Row-Bot sent you …" at once in a window with no conversation open', async () => {
    const live = stream();
    const epoch = '00000000-0000-4000-8000-00000000e90f';
    let sent = false;
    const transport = Object.assign(
      new FixtureTransport({ scenario: 'normal' }),
      live.transport,
      {
        async notices(): Promise<NoticePage> {
          return {
            server_epoch: epoch,
            latest: sent ? 1 : 0,
            notices: sent
              ? [
                  {
                    id: 1,
                    level: 'info' as const,
                    title: 'Row-Bot sent you q3-report.pdf',
                    message: 'Open the chat to download it.',
                    source: 'deliveries',
                    requested: false,
                    startup: false,
                    count: 1,
                    at: '2026-10-28T22:00:00Z',
                  },
                ]
              : [],
            startup_warnings: [],
          };
        },
      },
    );
    localStorage.clear();
    const controller = new ClientController(transport);
    const shown: string[] = [];
    controller.onNotice((notice) => shown.push(notice.title));
    await controller.start();
    live.send(frame(1));
    await flush();
    sent = true;
    // Not at the next half-minute read: the notices topic moving on reads them now.
    live.send(frame(2, { notices: 1 }));
    await vi.waitFor(() =>
      expect(shown).toEqual(['Row-Bot sent you q3-report.pdf']),
    );
    controller.dispose();
  });
});
