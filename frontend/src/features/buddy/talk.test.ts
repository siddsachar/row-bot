import { afterEach, describe, expect, it, vi } from 'vitest';
import { ANSWER_MS, answerBuddyTalk, askToTalk } from './talk';

/** Same-origin channels in one process: every other channel of a name hears a post. */
class FakeChannel {
  static open = new Set<FakeChannel>();
  onmessage: ((event: MessageEvent) => void) | null = null;
  constructor(private name: string) {
    FakeChannel.open.add(this);
  }
  postMessage(data: unknown) {
    for (const other of FakeChannel.open)
      if (other !== this && other.name === this.name)
        queueMicrotask(() => other.onmessage?.({ data } as MessageEvent));
  }
  close() {
    FakeChannel.open.delete(this);
  }
}

afterEach(() => {
  FakeChannel.open.clear();
  vi.useRealTimers();
});

function mainWindow(conversationId: string | null) {
  const start = vi.fn(async () => undefined);
  const end = vi.fn();
  const stop = answerBuddyTalk(
    () => (conversationId ? { conversationId, start, end } : null),
    FakeChannel,
  );
  return { start, end, stop };
}

describe('Talking to Buddy where it is', () => {
  it("starts and ends Row-Bot Voice in the main window's chat when it is Buddy's", async () => {
    const main = mainWindow('chat-a');
    expect(await askToTalk('chat-a', 'talk', FakeChannel)).toBe('started');
    expect(main.start).toHaveBeenCalledTimes(1);
    expect(await askToTalk('chat-a', 'end', FakeChannel)).toBe('ended');
    expect(main.end).toHaveBeenCalledTimes(1);
  });

  it('never starts voice in a different chat than the one Buddy follows', async () => {
    const main = mainWindow('chat-b');
    expect(await askToTalk('chat-a', 'talk', FakeChannel)).toBe('elsewhere');
    expect(main.start).not.toHaveBeenCalled();
    main.stop();
    const none = mainWindow(null);
    expect(await askToTalk('chat-a', 'talk', FakeChannel)).toBe('elsewhere');
    expect(none.start).not.toHaveBeenCalled();
  });

  it('says none when no Row-Bot window answers', async () => {
    vi.useFakeTimers();
    const answer = askToTalk('chat-a', 'talk', FakeChannel);
    await vi.advanceTimersByTimeAsync(ANSWER_MS);
    expect(await answer).toBe('none');
    expect(FakeChannel.open.size).toBe(0);
  });

  it('ignores anything but a well-formed request', async () => {
    const main = mainWindow('chat-a');
    const other = new FakeChannel('row-bot-buddy-talk');
    other.postMessage({ kind: 'talk', conversationId: 'chat-a' });
    other.postMessage({
      kind: 'start-everything',
      id: '1',
      conversationId: 'chat-a',
    });
    await Promise.resolve();
    expect(main.start).not.toHaveBeenCalled();
  });
});
