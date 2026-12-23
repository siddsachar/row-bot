import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import { createBuddySessions } from './buddy-sessions';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it('reads Buddy again soon after a reply ends, not at the end of an idle wait', async () => {
  let listener = () => {};
  let status = 'running';
  let label = 'Thinking';
  const activity: unknown[] = [];
  const reads = vi.fn(async () => ({
    preferences: { pack_id: 'glyph' },
    status: { label },
  }));
  const sessions = createBuddySessions({
    getSnapshot: () => ({
      handshake: {
        instance_id: 'i',
        server_epoch: 'e',
        client_session_id: 'c',
      },
      selectedConversationId: 'chat',
      activity,
      projection: { generation: { generation_id: 'turn', status } },
    }),
    subscribe: (next: () => void) => {
      listener = next;
      return () => undefined;
    },
    buddy: reads,
    buddyPacks: async () => ({ items: [] }),
    buddyPack: async () => ({ id: 'glyph' }),
  } as unknown as ClientController);
  const session = sessions.get('chat');
  await session.load();
  const stop = session.observe();
  // A long reply: nothing changes for Buddy, so the next read after 46 s is at 62 s.
  await vi.advanceTimersByTimeAsync(47_000);

  status = 'completed';
  label = 'Ready';
  listener();
  await vi.advanceTimersByTimeAsync(2000);
  expect(session.getSnapshot().snapshot?.status.label).toBe('Ready');
  stop();
  sessions.dispose();
});

it('follows a new turn at the fast pace, however long Buddy took to move', async () => {
  let listener = () => {};
  let generation = { generation_id: 'earlier', status: 'completed' };
  let label = 'Ready';
  const sessions = createBuddySessions({
    getSnapshot: () => ({
      handshake: {
        instance_id: 'i',
        server_epoch: 'e',
        client_session_id: 'c',
      },
      selectedConversationId: 'chat',
      activity: [],
      projection: { generation },
    }),
    subscribe: (next: () => void) => {
      listener = next;
      return () => undefined;
    },
    buddy: async () => ({
      preferences: { pack_id: 'glyph' },
      status: { label },
    }),
    buddyPacks: async () => ({ items: [] }),
    buddyPack: async () => ({ id: 'glyph' }),
  } as unknown as ClientController);
  const session = sessions.get('chat');
  await session.load();
  const stop = session.observe();
  // An idle chat: the reads back off to every 16 s.
  await vi.advanceTimersByTimeAsync(60_000);

  // A turn starts, and Buddy's status moves 11 s into it (a slow model's first step).
  generation = { generation_id: 'next', status: 'running' };
  listener();
  await vi.advanceTimersByTimeAsync(11_000);
  label = 'Thinking';
  await vi.advanceTimersByTimeAsync(2_100);
  // Backing off during the turn (2, 4, 8 s) would show it only at 14 s.
  expect(session.getSnapshot().snapshot?.status.label).toBe('Thinking');
  stop();
  sessions.dispose();
});
