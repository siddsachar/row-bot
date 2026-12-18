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
