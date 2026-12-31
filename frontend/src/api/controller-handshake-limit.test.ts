import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  ClientController,
  FIRST_READS_LIMIT_MS,
  HANDSHAKE_LIMITS_MS,
  LIST_AGAIN_MS,
  LIST_LIMITS_MS,
} from './controller';
import { FixtureTransport } from './fixtures';
import { networkFailure } from './network-failure';

/*
 * The handshake that never gets its answer (U138): a restart or a change of
 * network can swallow it, and the page then waited until it was reloaded.
 */

const clients: ClientController[] = [];
afterEach(() => {
  clients.splice(0).forEach((client) => client.dispose());
  vi.useRealTimers();
});

/** Holds the first `held` handshakes for good, as a swallowed request is. */
class Swallows extends FixtureTransport {
  asked: number[] = [];
  atWork = 0;
  most = 0;
  constructor(public held: number) {
    super();
  }
  override async connect(signal?: AbortSignal) {
    this.asked.push(Date.now());
    if (this.held-- <= 0) return super.connect(signal);
    this.atWork += 1;
    this.most = Math.max(this.most, this.atWork);
    try {
      return await new Promise<never>((_, reject) =>
        signal!.addEventListener('abort', () =>
          reject(new DOMException('Cancelled', 'AbortError')),
        ),
      );
    } finally {
      this.atWork -= 1;
    }
  }
}

function opened(transport: FixtureTransport) {
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  return controller;
}

describe('a handshake without an answer', () => {
  it('is asked again with growing gaps, one at a time, until it is answered', async () => {
    vi.useFakeTimers();
    const transport = new Swallows(5);
    const controller = opened(transport);
    const started = controller.start();
    await vi.advanceTimersByTimeAsync(HANDSHAKE_LIMITS_MS[0] - 1);
    expect(transport.asked).toHaveLength(1);
    expect(controller.getSnapshot().status).toBe('loading');

    await vi.advanceTimersByTimeAsync(182_001);
    await started;

    const gaps = transport.asked
      .slice(1)
      .map((at, i) => at - transport.asked[i]);
    expect(gaps).toEqual([12000, 20000, 30000, 60000, 60000]);
    expect(transport.most).toBe(1);
    expect(controller.getSnapshot().status).toBe('ready');
    await vi.advanceTimersByTimeAsync(120_000);
    expect(transport.asked).toHaveLength(6);
  });

  it('still counts when it comes late, and asks no more', async () => {
    vi.useFakeTimers();
    const transport = new FixtureTransport();
    const connect = transport.connect.bind(transport);
    const slow = vi
      .spyOn(transport, 'connect')
      .mockImplementation(async (signal) => {
        await new Promise((resolve) => setTimeout(resolve, 11_000));
        signal!.throwIfAborted();
        return connect(signal);
      });
    const controller = opened(transport);
    const started = controller.start();
    await vi.advanceTimersByTimeAsync(11_000);
    await started;
    await vi.advanceTimersByTimeAsync(60_000);
    expect(slow).toHaveBeenCalledTimes(1);
    expect(controller.getSnapshot().status).toBe('ready');
  });

  it('is asked again at once by a device that slept through its time', async () => {
    vi.useFakeTimers();
    const transport = new Swallows(1);
    const controller = opened(transport);
    const started = controller.start();
    controller.setVisible(false);
    controller.setVisible(true);
    await vi.advanceTimersByTimeAsync(0);
    expect(transport.asked).toHaveLength(1);

    controller.setVisible(false);
    vi.setSystemTime(Date.now() + 60_000); // Asleep: the clock went on, the timers didn't.
    controller.setVisible(true);
    await vi.advanceTimersByTimeAsync(0);
    await started;
    expect(transport.asked).toHaveLength(2);
    expect(controller.getSnapshot().status).toBe('ready');
  });

  it('ends when the device goes offline, and one is asked when it is back', async () => {
    vi.useFakeTimers();
    const transport = new Swallows(1);
    const controller = opened(transport);
    void controller.start();
    await vi.advanceTimersByTimeAsync(5_000);
    await controller.setOnline(false);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(transport.asked).toHaveLength(1);
    expect(transport.atWork).toBe(0);

    await controller.setOnline(true);
    expect(transport.asked).toHaveLength(2);
    expect(controller.getSnapshot().status).toBe('ready');
    controller.dispose();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('after a restart, brings the open conversation back by itself', async () => {
    vi.useFakeTimers();
    const transport = new Swallows(0);
    const controller = opened(transport);
    await controller.start();
    await controller.selectConversation('conversation-a');
    transport.held = 1;
    const back = controller.reconnect();
    await vi.advanceTimersByTimeAsync(HANDSHAKE_LIMITS_MS[0]);
    await back;
    expect(transport.asked).toHaveLength(3);
    expect(controller.getSnapshot().status).toBe('ready');
    expect(controller.getSnapshot().conversation?.id).toBe('conversation-a');
  });
});

describe('a page that connects again', () => {
  it.each([
    ['once: signing in brought the models', 0, 2],
    ['and reads the models again when they changed since', 1, 3],
  ])('asks %s', async (_, moved, asked) => {
    vi.useFakeTimers();
    class Live extends Swallows {
      models = 4;
      async *observeLive(signal: AbortSignal) {
        const baseline = {
          epoch: 'server',
          revision: 9,
          topics: { models: this.models },
        };
        if (this.asked.length > 1) this.models += moved;
        yield { ...baseline, topics: { models: this.models }, baseline };
        await new Promise((_resolve, reject) =>
          signal.addEventListener('abort', () =>
            reject(new DOMException('Cancelled', 'AbortError')),
          ),
        );
      }
    }
    const transport = new Live(0);
    const controller = opened(transport);
    await controller.start();
    await vi.advanceTimersByTimeAsync(1000);
    expect(transport.asked).toHaveLength(1);
    await controller.setOnline(false); // As a page put away and shown again.
    await controller.setOnline(true);
    await vi.advanceTimersByTimeAsync(1000);
    expect(controller.getSnapshot().status).toBe('ready');
    expect(transport.asked).toHaveLength(asked);
  });
});

/** Holds the first `held` reads of the list until they are given up. */
class SwallowsLists extends FixtureTransport {
  lists = 0;
  constructor(public held: number) {
    super();
  }
  override async listConversations(
    ...[cursor, signal, group]: Parameters<
      FixtureTransport['listConversations']
    >
  ) {
    if (group && group !== 'all')
      return super.listConversations(cursor, signal, group);
    this.lists += 1;
    if (this.held-- <= 0) return super.listConversations(cursor, signal, group);
    return new Promise<never>((_, reject) =>
      signal!.addEventListener('abort', () =>
        reject(new DOMException('Cancelled', 'AbortError')),
      ),
    );
  }
}

describe('the first list without an answer', () => {
  it('does not hold the page, and is read again by itself', async () => {
    vi.useFakeTimers();
    const transport = new SwallowsLists(1);
    const controller = opened(transport);
    let up = false;
    const started = controller.start().then(() => (up = true));
    await vi.advanceTimersByTimeAsync(FIRST_READS_LIMIT_MS - 1);
    expect(up).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    await started;
    expect(controller.getSnapshot().status).toBe('ready');
    expect(controller.getSnapshot().conversations).toEqual([]);

    await vi.advanceTimersByTimeAsync(LIST_LIMITS_MS[0] + LIST_AGAIN_MS);
    expect(transport.lists).toBe(2);
    expect(controller.getSnapshot().conversations).not.toEqual([]);
    expect(controller.getSnapshot().loadingConversations).toBe(false);
    expect(controller.getSnapshot().conversationListError).toBeNull();
  });

  it('comes in on a computer that needs longer than the first try waits', async () => {
    vi.useFakeTimers();
    const takes = LIST_LIMITS_MS[0] + 15_000;
    let lists = 0;
    class Slow extends FixtureTransport {
      override async listConversations(
        ...args: Parameters<FixtureTransport['listConversations']>
      ) {
        if (args[2] && args[2] !== 'all')
          return super.listConversations(...args);
        lists += 1;
        await new Promise<void>((resolve, reject) => {
          const timer = setTimeout(resolve, takes);
          args[1]!.addEventListener('abort', () => {
            clearTimeout(timer);
            reject(new DOMException('Cancelled', 'AbortError'));
          });
        });
        return super.listConversations(...args);
      }
    }
    const controller = opened(new Slow());
    void controller.start();
    await vi.advanceTimersByTimeAsync(
      LIST_LIMITS_MS[0] + LIST_AGAIN_MS + takes + 1000,
    );
    expect(lists).toBe(2);
    expect(controller.getSnapshot().conversations).not.toEqual([]);
    expect(controller.getSnapshot().conversationListError).toBeNull();
  });
});

describe('a page opened while Row-Bot is not there', () => {
  it('has every screen read again once it is, though nothing changed since', async () => {
    vi.useFakeTimers();
    const frame = { epoch: 'server', revision: 1, topics: {} };
    class Away extends FixtureTransport {
      gone = true;
      override async connect(signal?: AbortSignal) {
        if (this.gone) throw networkFailure();
        return super.connect(signal);
      }
      async *observeLive(signal: AbortSignal) {
        yield { ...frame, baseline: frame };
        await new Promise((_, reject) =>
          signal.addEventListener('abort', () =>
            reject(new DOMException('Cancelled', 'AbortError')),
          ),
        );
      }
    }
    const transport = new Away();
    const controller = opened(transport);
    const projects = vi.fn();
    controller.live.subscribe('projects', projects);
    await controller.start();
    expect(controller.getSnapshot().status).toBe('reconnecting');
    expect(projects).not.toHaveBeenCalled();

    transport.gone = false;
    await vi.advanceTimersByTimeAsync(5000);
    expect(controller.getSnapshot().status).toBe('ready');
    expect(projects).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['once, with the sign-in', 0, 1],
    ['again when they changed after it', 1, 2],
  ])('has its models read %s', async (_, moved, answers) => {
    vi.useFakeTimers();
    class Away extends FixtureTransport {
      gone = true;
      answered = 0;
      override async connect(signal?: AbortSignal) {
        if (this.gone) throw networkFailure();
        this.answered += 1;
        return super.connect(signal);
      }
      async *observeLive(signal: AbortSignal) {
        const baseline = {
          epoch: 'server',
          revision: 9,
          topics: { models: 4 },
        };
        yield { ...baseline, topics: { models: 4 + moved }, baseline };
        await new Promise((_resolve, reject) =>
          signal.addEventListener('abort', () =>
            reject(new DOMException('Cancelled', 'AbortError')),
          ),
        );
      }
    }
    const transport = new Away();
    const controller = opened(transport);
    const projects = vi.fn();
    controller.live.subscribe('projects', projects);
    await controller.start();
    expect(controller.getSnapshot().handshake).toBeNull();

    transport.gone = false;
    await vi.advanceTimersByTimeAsync(10_000);
    expect(controller.getSnapshot().handshake).not.toBeNull();
    expect(transport.answered).toBe(answers);
    expect(projects).toHaveBeenCalledTimes(1);
  });
});
