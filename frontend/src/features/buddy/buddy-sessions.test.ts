import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  getBuddy,
  getBuddyPack,
  getBuddyPacks,
  type SessionProof,
} from '../../../../contracts/client-platform/v1/typescript/client';
import type { ClientController } from '../../api/controller';
import { showChat } from '../../api/read-place';
import { createBuddySessions } from './buddy-sessions';

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  showChat(undefined);
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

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

it('reads a chat’s Buddy again when Row-Bot answers after its first read was lost', async () => {
  let listener = () => {};
  let status = 'ready';
  let lost = true;
  const sessions = createBuddySessions({
    getSnapshot: () => ({
      status,
      handshake: {
        instance_id: 'i',
        server_epoch: 'e',
        client_session_id: 'c',
      },
      selectedConversationId: 'chat',
      activity: [],
    }),
    subscribe: (next: () => void) => {
      listener = next;
      return () => undefined;
    },
    buddy: async () => {
      if (lost) throw new Error('lost');
      return { preferences: { pack_id: 'glyph' }, status: { label: 'Ready' } };
    },
    buddyPacks: async () => ({ items: [] }),
    buddyPack: async () => ({ id: 'glyph' }),
  } as unknown as ClientController);
  const session = sessions.get('chat');
  await session.load().catch(() => undefined);
  expect(session.getSnapshot().error).not.toBe('');

  status = 'reconnecting';
  listener();
  lost = false;
  status = 'ready';
  listener();
  await vi.advanceTimersByTimeAsync(0);
  expect(session.getSnapshot().snapshot?.status.label).toBe('Ready');
  expect(session.getSnapshot().error).toBe('');
  sessions.dispose();
});

/** Buddy's sessions over the real paced reads; `known` says that Buddy's view is in. */
function pacedSessions() {
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const sent: string[] = [];
  vi.stubGlobal('fetch', (url: string) => {
    sent.push(url.replace('/api/v1/conversations/', '').replace(/\?.*$/, ''));
    return new Promise(() => undefined);
  });
  let known = () => {};
  const view = new Promise<void>((resolve) => (known = resolve));
  const sessions = createBuddySessions({
    getSnapshot: () => ({
      handshake: {
        instance_id: 'i',
        server_epoch: 'e',
        client_session_id: 'c',
      },
      activity: [],
    }),
    subscribe: () => () => undefined,
    // The view itself is answered here; the look is asked for over the wire.
    buddy: async (conversation: string, signal?: AbortSignal) => {
      void getBuddy('', proof, conversation, signal).catch(() => undefined);
      await view;
      return { preferences: { pack_id: 'glyph' }, status: { label: 'Ready' } };
    },
    buddyPacks: (conversation: string, cursor?: string, signal?: AbortSignal) =>
      getBuddyPacks('', proof, conversation, cursor, signal),
    buddyPack: (conversation: string, pack: string, signal?: AbortSignal) =>
      getBuddyPack('', proof, conversation, pack, signal),
  } as unknown as ClientController);
  return {
    sessions,
    sent,
    settle: () => vi.advanceTimersByTimeAsync(0),
    known: () => known(),
  };
}
const LOOK = ['chat-a/buddy/packs', 'chat-a/buddy/packs/glyph'];

it('asks for no look behind Chats, and asks once its chat shows again', async () => {
  const { sessions, sent, settle, known } = pacedSessions();
  showChat('chat-a');
  void sessions
    .get('chat-a')
    .load()
    .catch(() => undefined);
  await settle();
  expect(sent).toEqual(['chat-a/buddy']);
  // Back to Chats before Buddy's view is in.
  showChat(null);
  known();
  await vi.advanceTimersByTimeAsync(10_000);
  expect(sent).toEqual(['chat-a/buddy']);
  // Another chat doesn't show this one's Buddy either.
  showChat('chat-b');
  await settle();
  expect(sent).toEqual(['chat-a/buddy']);
  showChat('chat-a');
  await settle();
  expect(sent.slice(1)).toEqual(LOOK);
  sessions.dispose();
});

it('asks for the look at once where a Buddy shows it: Home, the sidebar or Settings', async () => {
  const { sessions, sent, settle, known } = pacedSessions();
  showChat(null);
  const session = sessions.get('chat-a');
  void session.load().catch(() => undefined);
  known();
  await settle();
  expect(sent).toEqual([]);
  const stop = session.observe();
  await settle();
  expect(sent).toEqual(['chat-a/buddy', ...LOOK]);
  stop();
  sessions.dispose();
});

it('forgets the waiting reads of a session that made room for another chat', async () => {
  const { sessions, sent, settle, known } = pacedSessions();
  showChat('chat-a');
  void sessions
    .get('chat-a')
    .load()
    .catch(() => undefined);
  await settle();
  showChat(null);
  known();
  await settle();
  for (let n = 0; n < 8; n++) sessions.get(`other-${n}`);
  showChat('chat-a');
  await settle();
  expect(sent).toEqual(['chat-a/buddy']);
  sessions.dispose();
});
