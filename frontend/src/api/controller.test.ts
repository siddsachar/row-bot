import { afterEach, describe, expect, it, vi } from 'vitest';
import { webcrypto } from 'node:crypto';
import { validateWire } from '../../../contracts/client-platform/v1/typescript/client';
import * as wire from '../../../contracts/client-platform/v1/typescript/client';
import {
  ClientController,
  RECONNECT_CEILING_MS,
  reconnectDelay,
} from './controller';
import { ACK_RETIRE_TIMEOUT_MS } from './acknowledgements';
import { HttpTransport } from './http';
import {
  FixtureClock,
  FixtureTransport,
  recorded,
  recordings,
} from './fixtures';
import { clientError } from './errors';
import thinkingRecording from '../../../contracts/client-platform/v1/fixtures/F-P12.json';
import type {
  Command,
  CommandReceipt,
  ConversationView,
  Event,
  EventRecord,
  Snapshot,
  NoticeFrame,
  NoticePage,
  StreamReset,
  SubscriptionView,
  TranscriptPage,
  DraftSave,
  DraftView,
} from './types';

const clients: ClientController[] = [];
class CachedDraftTransport extends FixtureTransport {
  constructor() {
    super({ conversationCount: 48 });
  }
  reads = vi.fn(async (id: string): Promise<DraftView> => ({
    conversation_id: id,
    revision: '0',
    text: `Saved ${id}`,
    attachments: [],
  }));
  draft(id: string): Promise<DraftView> {
    return this.reads(id);
  }
  writer = (id: string, body: DraftSave): Promise<DraftView> =>
    Promise.resolve({
      conversation_id: id,
      revision: '1',
      text: body.text,
      attachments: [],
    });
  saveDraft(id: string, body: DraftSave): Promise<DraftView> {
    return this.writer(id, body);
  }
}
function client(transport = new FixtureTransport()) {
  const value = new ClientController(transport, () => 1);
  clients.push(value);
  return value;
}
async function flush() {
  for (let i = 0; i < 30; i++) await Promise.resolve();
}
afterEach(async () => {
  clients.splice(0).forEach((value) => value.dispose());
  await flush();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it('bounds clean draft content and metadata while reloading evicted drafts from their retained owner', async () => {
  const transport = new CachedDraftTransport(),
    value = client(transport);
  value.setVisible(false);
  await value.start();
  for (const conversation of transport.conversations)
    await value.selectConversation(conversation.id);
  const maps = value as unknown as {
    drafts: Map<string, unknown>;
    draftRevisions: Map<string, unknown>;
    draftStates: Map<string, unknown>;
  };
  expect(maps.drafts.size).toBeLessThanOrEqual(32);
  expect(maps.draftRevisions.size).toBeLessThanOrEqual(32);
  expect(maps.draftStates.size).toBeLessThanOrEqual(32);
  expect(value.getDraft('conversation-a').text).toBe('');
  expect(value.getDraft('conversation-48').text).toBe('Saved conversation-48');
  await value.selectConversation('conversation-a');
  expect(
    transport.reads.mock.calls.filter(([id]) => id === 'conversation-a'),
  ).toHaveLength(2);
  expect(value.getDraft('conversation-a').text).toBe('Saved conversation-a');
  expect(maps.drafts.size).toBeLessThanOrEqual(32);
});

it('preserves dirty, conflicted and in-flight drafts while reclaiming clean conversations', async () => {
  const transport = new CachedDraftTransport(),
    value = client(transport);
  let finish!: (result: DraftView) => void;
  transport.writer = async (id) => {
    if (id === 'conversation-a') throw { code: 'draft_revision_conflict' };
    if (id === 'conversation-2')
      return new Promise((resolve) => {
        finish = resolve;
      });
    throw new TypeError('Synthetic offline draft');
  };
  value.setVisible(false);
  await value.start();
  for (const id of ['conversation-a', 'conversation-2', 'conversation-3']) {
    await value.selectConversation(id);
    value.setDraft(id, { text: `Unsent ${id}`, attachments: [] });
    await flush();
  }
  for (const conversation of transport.conversations.slice(3))
    await value.selectConversation(conversation.id);
  for (const id of ['conversation-a', 'conversation-2', 'conversation-3'])
    expect(value.getDraft(id).text).toBe(`Unsent ${id}`);
  const maps = value as unknown as {
    drafts: Map<string, unknown>;
    draftRevisions: Map<string, unknown>;
    draftStates: Map<string, unknown>;
    draftWrites: Set<string>;
  };
  expect(maps.draftStates.get('conversation-a')).toBe('conflict');
  expect(maps.draftWrites.has('conversation-2')).toBe(true);
  expect(maps.draftStates.get('conversation-3')).toBe('failed');
  expect(maps.drafts.size).toBeLessThanOrEqual(35);
  expect(maps.draftRevisions.size).toBeLessThanOrEqual(35);
  expect(maps.draftStates.size).toBeLessThanOrEqual(35);
  expect(value.hasUnsavedDraft()).toBe(true);
  finish({
    conversation_id: 'conversation-2',
    revision: '1',
    text: 'Unsent conversation-2',
    attachments: [],
  });
  await flush();
  expect(value.getDraft('conversation-a').text).toBe('Unsent conversation-a');
  expect(value.getDraft('conversation-3').text).toBe('Unsent conversation-3');
});

describe('accepted protocol recordings', () => {
  it('consumes exact-model Thinking HTTP recording with the canonical TypeScript validator', () => {
    for (const record of thinkingRecording.records)
      expect(validateWire(record.schema, record.value)).toEqual(record.value);
    expect(
      thinkingRecording.records.some((record) =>
        JSON.stringify(record.value).includes('capability_revision'),
      ),
    ).toBe(true);
  });
  it('consumes every F-P01 through F-P10 recorded response with the canonical validator', () => {
    expect(recordings.map((value) => value.fixture_id)).toEqual(
      Array.from(
        { length: 10 },
        (_, i) => `F-P${String(i + 1).padStart(2, '0')}`,
      ),
    );
    for (const recording of recordings)
      for (const record of recording.records)
        expect(validateWire(record.schema, record.value)).toEqual(record.value);
  });
  it('uses an explicit fake monotonic clock, independent of Windows timer resolution', () => {
    const clock = new FixtureClock();
    const start = clock.now();
    clock.advance(60000);
    expect(clock.now() - start).toBe(60000);
    expect(() => clock.advance(-1)).toThrow();
  });
  it('sanitizes arbitrary server titles, exception messages and paths', () => {
    expect(
      JSON.stringify(
        clientError({ title: '/private/secret', code: '/private/secret' }),
      ),
    ).not.toContain('/private');
    expect(
      JSON.stringify(clientError(new Error('token=synthetic-secret'))),
    ).not.toContain('synthetic-secret');
  });
});

it.each([
  ['approval_expired', 'expired'],
  ['approval_already_resolved', 'already answered'],
  ['model_configuration_required', "This model isn't ready"],
])(
  'offers explicit review for %s without exposing server details',
  (code, text) => {
    const error = clientError({ code, status: 409, title: '/private/secret' });
    expect(error).toMatchObject({ code, recovery: 'review' });
    expect(error.message).toContain(text);
    expect(error.message).not.toContain('/private');
    expect(clientError({ code, status: 401 }).recovery).toBe('authenticate');
    expect(clientError({ code, status: 403 }).recovery).toBe('none');
  },
);

describe('connection and lifecycle ownership', () => {
  it('drains an offline subscription before starting either recovery read', async () => {
    const transport = new FixtureTransport(),
      value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    await value.setOnline(false);
    await flush();
    let release!: () => void;
    const original = transport.unsubscribe.bind(transport);
    vi.spyOn(transport, 'unsubscribe').mockImplementationOnce(
      async (...args) => {
        await new Promise<void>((resolve) => {
          release = resolve;
        });
        return original(...args);
      },
    );
    const list = vi.spyOn(transport, 'listConversations');
    const open = vi.spyOn(transport, 'getConversation');
    const recovering = value.setOnline(true);
    await flush();
    expect(list).not.toHaveBeenCalled();
    expect(open).not.toHaveBeenCalled();
    release();
    await recovering;
    expect(list).toHaveBeenCalledTimes(1);
    expect(open).toHaveBeenCalledTimes(1);
  });
  it('does not install a concurrent open after the library revokes authentication', async () => {
    const transport = new FixtureTransport(),
      value = client(transport);
    await value.selectConversation('conversation-a');
    let release!: (row: ConversationView) => void;
    vi.spyOn(transport, 'getConversation').mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          release = resolve;
        }),
    );
    let reject!: (error: unknown) => void;
    vi.spyOn(transport, 'listConversations').mockImplementationOnce(
      () =>
        new Promise((_resolve, fail) => {
          reject = fail;
        }),
    );
    const starting = value.start();
    await flush();
    reject({ status: 401, code: 'session_expired' });
    await flush();
    release(transport.conversations[0]);
    await starting;
    expect(value.getSnapshot()).toMatchObject({
      status: 'unauthorized',
      handshake: null,
      conversation: null,
      projection: null,
      selectedConversationId: null,
    });
    expect(transport.counters.subscribes).toBe(0);
  });
  it('recovers the selected stream while a library refresh is pending and keeps transient failure local', async () => {
    vi.stubGlobal('crypto', webcrypto);
    const transport = new FixtureTransport(),
      value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    let rejectList!: (error: unknown) => void;
    vi.spyOn(transport, 'listConversations').mockImplementationOnce(
      () =>
        new Promise((_resolve, reject) => {
          rejectList = reject;
        }),
    );
    value.setDraft('conversation-a', {
      text: 'Unsent recovery draft',
      attachments: [],
    });
    const reconnecting = value.reconnect();
    await flush();
    expect(value.getSnapshot()).toMatchObject({
      status: 'ready',
      connection: 'sse',
      loadingConversations: true,
      conversation: { id: 'conversation-a' },
    });
    expect(transport.counters.active).toBe(1);
    rejectList({ status: 503 });
    await reconnecting;
    expect(value.getSnapshot()).toMatchObject({
      status: 'ready',
      connection: 'sse',
      error: null,
      loadingConversations: false,
      conversationListError: { recovery: 'retry' },
    });
    expect(value.getDraft('conversation-a').text).toBe('Unsent recovery draft');
    const command: Command = {
      command_id: '00000000-0000-4000-8000-000000000099',
      client_session_id: value.getSnapshot().handshake!.client_session_id,
      type: 'conversation.stop',
      expected_revision: '1',
      payload: {},
    };
    await value.command('conversation-a', command, 'library-failure-command');
    expect(transport.counters.commands).toBe(1);
    await value.loadMoreConversations(true);
    expect(value.getSnapshot().conversationListError).toBeNull();
  });
  it.each(['ready', 'list'] as const)(
    'preserves newer selection made by a synchronous %s listener',
    async (stage) => {
      const transport = new FixtureTransport(),
        value = client(transport);
      await value.selectConversation('conversation-a');
      const reads = vi.spyOn(transport, 'getConversation');
      let selected = false;
      const unsubscribe = value.subscribe(() => {
        const state = value.getSnapshot();
        if (
          !selected &&
          state.status === 'ready' &&
          (stage === 'ready' || state.loadingConversations)
        ) {
          selected = true;
          void value.selectConversation('conversation-3');
        }
      });
      await value.start();
      await flush();
      unsubscribe();
      expect(reads.mock.calls.map(([id]) => id)).toEqual(['conversation-3']);
      expect(value.getSnapshot().conversation?.id).toBe('conversation-3');
    },
  );
  it.each([false, true])(
    'applies a late library authentication failure only to its credential epoch (replacement=%s)',
    async (replacement) => {
      const transport = new FixtureTransport(),
        value = client(transport);
      await value.start();
      await value.selectConversation('conversation-a');
      let rejectList!: (error: unknown) => void;
      vi.spyOn(transport, 'listConversations').mockImplementationOnce(
        () =>
          new Promise((_resolve, reject) => {
            rejectList = reject;
          }),
      );
      const pending = value.loadMoreConversations(true);
      if (replacement) await value.reconnect();
      await value.selectConversation('conversation-3');
      value.setDraft('conversation-3', {
        text: 'Private draft',
        attachments: [],
      });
      rejectList({ status: 401, code: 'session_expired' });
      await pending;
      expect(value.getSnapshot().status).toBe(
        replacement ? 'ready' : 'unauthorized',
      );
      expect(value.getDraft('conversation-3').text).toBe(
        replacement ? 'Private draft' : '',
      );
      if (!replacement)
        expect(value.getSnapshot()).toMatchObject({
          handshake: null,
          conversation: null,
          conversations: [],
          conversationListError: null,
        });
    },
  );
  it.each([false, true])(
    'applies history authentication failure only to its credential epoch (replacement=%s)',
    async (replacement) => {
      let rejectHistory!: (error: unknown) => void;
      class HistoryAuthentication extends FixtureTransport {
        hold = false;
        async history(id: string): Promise<TranscriptPage> {
          if (!this.hold) return this.getTranscript(id);
          return new Promise((_resolve, reject) => {
            rejectHistory = reject;
          });
        }
      }
      const transport = new HistoryAuthentication(),
        value = client(transport);
      value.setVisible(false);
      await value.start();
      await value.selectConversation('conversation-a');
      transport.hold = true;
      const oldHistory = value.showHistory();
      transport.hold = false;
      if (replacement) await value.reconnect();
      await value.selectConversation('conversation-3');
      value.setDraft('conversation-3', {
        text: 'Current private draft',
        attachments: [],
      });
      rejectHistory({ status: 401, code: 'session_expired' });
      await oldHistory;
      if (replacement) {
        expect(value.getSnapshot().handshake).not.toBeNull();
        expect(value.getSnapshot().conversation?.id).toBe('conversation-3');
        expect(value.getDraft('conversation-3').text).toBe(
          'Current private draft',
        );
      } else {
        expect(value.getSnapshot().handshake).toBeNull();
        expect(value.getSnapshot().conversation).toBeNull();
        expect(value.getDraft('conversation-3').text).toBe('');
      }
    },
  );
  it('does not reopen route selection or abort its history after the bootstrap list finishes', async () => {
    let releaseList!: () => void;
    let releaseHistory!: () => void;
    let historySignal: AbortSignal | undefined;
    class StartupBarrier extends FixtureTransport {
      holdHistory = false;
      override async listConversations(cursor?: string, signal?: AbortSignal) {
        const page = await super.listConversations(cursor, signal);
        await new Promise<void>((resolve) => {
          releaseList = resolve;
        });
        return page;
      }
      async history(
        id: string,
        _message?: string,
        _cursor?: string,
        signal?: AbortSignal,
      ): Promise<TranscriptPage> {
        if (!this.holdHistory) return this.getTranscript(id);
        historySignal = signal;
        await new Promise<void>((resolve, reject) => {
          releaseHistory = resolve;
          signal?.addEventListener(
            'abort',
            () => reject(new DOMException('Superseded', 'AbortError')),
            { once: true },
          );
        });
        return this.getTranscript(id);
      }
    }
    const transport = new StartupBarrier();
    const reads = vi.spyOn(transport, 'getConversation');
    const value = client(transport);
    value.setVisible(false);
    const starting = value.start();
    await flush();
    await value.selectConversation('conversation-a');
    const selection = value.getSelectionVersion();
    transport.holdHistory = true;
    const browsing = value.showHistory();
    releaseList();
    await starting;
    expect(value.getSelectionVersion()).toBe(selection);
    expect(reads).toHaveBeenCalledTimes(1);
    expect(historySignal?.aborted).toBe(false);
    releaseHistory();
    await browsing;
    expect(value.getSnapshot().history?.conversation_id).toBe('conversation-a');
  });
  it('waits for an opened conversation and contains obsolete history failures without hiding current failures', async () => {
    let releaseOpen!: () => void;
    let failHistory!: (error: unknown) => void;
    class HistoryBarrier extends FixtureTransport {
      holdHistory = false;
      override async getConversation(id: string, signal?: AbortSignal) {
        const row = await super.getConversation(id, signal);
        if (id === 'conversation-a')
          await new Promise<void>((resolve) => {
            releaseOpen = resolve;
          });
        return row;
      }
      history = vi.fn(async (id: string): Promise<TranscriptPage> => {
        if (!this.holdHistory) return this.getTranscript(id);
        return new Promise((_resolve, reject) => {
          failHistory = reject;
        });
      });
    }
    const transport = new HistoryBarrier(),
      value = client(transport);
    value.setVisible(false);
    await value.start();
    const opening = value.selectConversation('conversation-a');
    await flush();
    expect(transport.history).toHaveBeenCalledTimes(1);
    await value.showHistory();
    expect(transport.history).toHaveBeenCalledTimes(1);
    releaseOpen();
    await opening;
    transport.holdHistory = true;
    const obsolete = value.showHistory();
    transport.holdHistory = false;
    await value.selectConversation('conversation-3');
    failHistory(new TypeError('Synthetic lost old response'));
    await expect(obsolete).resolves.toBeUndefined();
    expect(value.getSnapshot().history).toBeNull();
    transport.holdHistory = true;
    const current = value.showHistory();
    failHistory({ code: 'cursor_expired' });
    await expect(current).rejects.toMatchObject({ code: 'cursor_expired' });
  });
  it('forwards keepalive only when explicitly requested for HTTP subscription release', async () => {
    const handshake = recorded<wire.HandshakeView>('F-P06', 'HandshakeView')[0];
    vi.spyOn(wire, 'handshake').mockResolvedValue(handshake);
    const unsubscribe = vi
      .spyOn(wire, 'unsubscribe')
      .mockResolvedValue({ unsubscribed: true });
    const transport = new HttpTransport();
    await transport.connect();
    const abort = new AbortController();
    await transport.unsubscribe('ordinary-subscription', abort.signal);
    await transport.unsubscribe('terminal-subscription', undefined, true);
    const proof = {
      client_session_id: handshake.client_session_id,
      csrf_token: handshake.csrf_token,
    };
    expect(unsubscribe.mock.calls).toEqual([
      ['', proof, 'ordinary-subscription', abort.signal, false],
      ['', proof, 'terminal-subscription', undefined, true],
    ]);
  });
  it('sends a stop kept alive only when asked, so a page closing straight after cannot cancel it', async () => {
    const handshake = recorded<wire.HandshakeView>('F-P06', 'HandshakeView')[0];
    vi.spyOn(wire, 'handshake').mockResolvedValue(handshake);
    const transport = new HttpTransport();
    await transport.connect();
    const fetches = vi.spyOn(globalThis, 'fetch').mockImplementation(
      async () =>
        new Response(JSON.stringify({ schema_version: 1, items: [] }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        }),
    );
    try {
      await transport.stopWait('a1b2c3d4e5f6');
      await transport.stopWait('a1b2c3d4e5f6', true);
      expect(
        fetches.mock.calls.map(([url, init]) => [
          String(url),
          init?.method,
          init?.keepalive ?? false,
        ]),
      ).toEqual([
        ['/api/v1/waits/a1b2c3d4e5f6/stop', 'POST', false],
        ['/api/v1/waits/a1b2c3d4e5f6/stop', 'POST', true],
      ]);
    } finally {
      fetches.mockRestore();
    }
  });
  it('keeps ordinary subscription release abortable and terminal release bounded to one keepalive request', async () => {
    const releases: { signal?: AbortSignal; keepalive: boolean }[] = [];
    class ReleaseFixture extends FixtureTransport {
      override unsubscribe(
        subscription: string,
        signal?: AbortSignal,
        keepalive = false,
      ) {
        releases.push({ signal, keepalive });
        return super.unsubscribe(subscription);
      }
    }
    const transport = new ReleaseFixture();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    await value.selectConversation('conversation-2');
    await flush();
    expect(releases).toHaveLength(1);
    expect(releases[0]?.keepalive).toBe(false);
    expect(releases[0]?.signal?.aborted).toBe(false);
    value.dispose();
    value.dispose();
    await flush();
    expect(releases).toHaveLength(2);
    expect(releases[0]?.signal?.aborted).toBe(true);
    expect(releases[1]).toEqual({ signal: undefined, keepalive: true });
    expect(transport.counters.active).toBe(0);
    expect(transport.counters.streams).toBe(0);
    expect(transport.counters.commands).toBe(0);
  });
  it.each(['synchronous', 'deferred'] as const)(
    'contains %s terminal release failure without retries or command replay',
    async (failure) => {
      let rejectRelease: (error: unknown) => void = () => {};
      let releases = 0;
      class FailedReleaseFixture extends FixtureTransport {
        override unsubscribe(
          subscription: string,
          signal?: AbortSignal,
          keepalive = false,
        ) {
          if (!keepalive) return super.unsubscribe(subscription);
          expect(signal).toBeUndefined();
          releases += 1;
          if (failure === 'synchronous')
            throw new DOMException(
              'Synthetic terminal failure',
              'SecurityError',
            );
          return new Promise<wire.Unsubscribed>((_resolve, reject) => {
            rejectRelease = reject;
          });
        }
      }
      const transport = new FailedReleaseFixture();
      const value = client(transport);
      await value.start();
      await value.selectConversation('conversation-a');
      await flush();
      const confirmed = value.getSnapshot();
      value.dispose();
      rejectRelease(
        new DOMException('Synthetic terminal failure', 'SecurityError'),
      );
      await flush();
      await value.reconnect();
      value.setVisible(true);
      await value.setOnline(true);
      await flush();
      expect(value.getSnapshot()).toBe(confirmed);
      expect(releases).toBe(1);
      expect(transport.counters.streams).toBe(0);
      expect(transport.counters.commands).toBe(0);
    },
  );
  it('retains only an opaque HTTP resume identity while suspended and discards it on revocation', async () => {
    const handshake = recorded<wire.HandshakeView>('F-P06', 'HandshakeView')[0];
    const requests: wire.Handshake[] = [];
    let sessions = 0;
    vi.spyOn(wire, 'handshake').mockImplementation(async (_base, request) => {
      requests.push(request);
      return {
        ...handshake,
        client_session_id:
          request.client_session_id ??
          `00000000-0000-4000-8000-${String(++sessions).padStart(12, '0')}`,
      };
    });
    const transport = new HttpTransport();
    const first = await transport.connect();
    for (let index = 0; index < 101; index += 1) {
      transport.clearSession(true);
      expect(() => transport.receipt('fixture')).toThrow();
      const resumed = await transport.connect();
      expect(resumed.client_session_id).toBe(first.client_session_id);
    }
    expect(sessions).toBe(1);
    expect(
      requests
        .slice(1)
        .every(
          (request) => request.client_session_id === first.client_session_id,
        ),
    ).toBe(true);
    expect(JSON.stringify(requests)).not.toContain('csrf');
    transport.clearSession();
    await transport.connect();
    expect(sessions).toBe(2);
    expect(requests.at(-1)?.client_session_id).toBeUndefined();
  });
  it('does no network work while initially offline and restores latest local selection when online', async () => {
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.setOnline(false);
    await value.start();
    await value.reconnect();
    await value.selectConversation('conversation-3');
    value.setVisible(false);
    value.setVisible(true);
    await value.loadMoreConversations();
    await value.loadMoreTranscript();
    await expect(value.download('fixture')).rejects.toMatchObject({
      code: 'network_unavailable',
    });
    expect(transport.counters.connects).toBe(0);
    expect(transport.counters.subscribes).toBe(0);
    expect(value.getSnapshot().status).toBe('disconnected');
    await Promise.all([value.setOnline(true), value.setOnline(true)]);
    await flush();
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().selectedConversationId).toBe('conversation-3');
    expect(transport.counters.connects).toBe(1);
    expect(transport.counters.active).toBe(1);
  });
  it('suspends and resumes 101 times without session/lease growth or command replay', async () => {
    vi.stubGlobal('crypto', webcrypto);
    class ResumableFixture extends FixtureTransport {
      sessionCount = 0;
      resumeId: string | undefined;
      override async connect(signal?: AbortSignal) {
        const view = await super.connect(signal);
        this.resumeId ??= `00000000-0000-4000-8000-${String(++this.sessionCount).padStart(12, '0')}`;
        return { ...view, client_session_id: this.resumeId };
      }
      override clearSession(preserve = false) {
        if (!preserve) this.resumeId = undefined;
      }
    }
    const transport = new ResumableFixture();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    await value.command(
      'conversation-a',
      {
        type: 'conversation.rename',
        command_id: '00000000-0000-4000-8000-000000000016',
        client_session_id: value.getSnapshot().handshake!.client_session_id,
        expected_revision: '1',
        payload: { title: 'Synthetic command before suspension' },
      },
      'before-suspension',
    );
    for (let index = 0; index < 101; index += 1) {
      const projection = value.getSnapshot().projection;
      const calls = {
        connects: transport.counters.connects,
        subscribes: transport.counters.subscribes,
        unsubscribes: transport.counters.unsubscribes,
        polls: transport.counters.polls,
      };
      await value.setOnline(false);
      await flush();
      await value.setOnline(false);
      await value.start();
      await value.reconnect();
      value.setVisible(false);
      value.setVisible(true);
      expect(value.getSnapshot().status).toBe('disconnected');
      expect(value.getSnapshot().handshake).toBeNull();
      expect(value.getSnapshot().projection).toBe(projection);
      expect({
        connects: transport.counters.connects,
        subscribes: transport.counters.subscribes,
        unsubscribes: transport.counters.unsubscribes,
        polls: transport.counters.polls,
      }).toEqual(calls);
      expect(transport.counters.streams).toBe(0);
      await value.setOnline(true);
      await flush();
      expect(transport.sessionCount).toBe(1);
      expect(transport.counters.active).toBe(1);
      expect(transport.counters.streams).toBe(1);
      expect(value.getSnapshot().selectedConversationId).toBe('conversation-a');
    }
    expect(transport.counters.subscribes).toBe(102);
    expect(transport.counters.unsubscribes).toBe(101);
    expect(transport.counters.commands).toBe(1);
    vi.spyOn(transport, 'receipt').mockRejectedValueOnce({
      status: 401,
      code: 'session_expired',
    });
    await expect(value.receipt('expired-fixture')).rejects.toMatchObject({
      code: 'session_expired',
    });
    expect(transport.resumeId).toBeUndefined();
    expect(value.getSnapshot().selectedConversationId).toBeNull();
    await value.reconnect();
    await flush();
    expect(transport.sessionCount).toBe(2);
    expect(transport.counters.commands).toBe(1);
    value.dispose();
    await flush();
    expect(transport.counters.active).toBe(0);
    expect(transport.counters.streams).toBe(0);
  });
  it('fences reversed old bootstraps across repeated offline and online transitions', async () => {
    const transport = new FixtureTransport();
    const value = client(transport);
    let first!: (value: wire.HandshakeView) => void;
    let second!: (reason: unknown) => void;
    vi.spyOn(transport, 'connect')
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            first = resolve;
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((_resolve, reject) => {
            second = reject;
          }),
      );
    const original = value.start();
    await value.setOnline(false);
    const middle = value.setOnline(true);
    await value.setOnline(false);
    await value.selectConversation('conversation-3');
    await value.setOnline(true);
    await flush();
    first(recorded<wire.HandshakeView>('F-P06', 'HandshakeView')[0]);
    second({ status: 401, code: 'session_expired' });
    await Promise.all([original, middle]);
    await flush();
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().selectedConversationId).toBe('conversation-3');
    expect(transport.counters.active).toBe(1);
    expect(transport.counters.streams).toBe(1);
  });
  it.each([1000, 10000] as const)(
    'calibrates %i rows with complete on-demand pages and bounded retained projection',
    async (count) => {
      const transport = new FixtureTransport();
      transport.setTranscriptSize(count);
      const value = client(transport);
      await value.start();
      await value.selectConversation('conversation-a');
      await flush();
      const seen = new Set(
        value.getSnapshot().projection!.rows.map((row) => row.id),
      );
      while (value.getSnapshot().hasMoreTranscript) {
        await value.loadMoreTranscript();
        const state = value.getSnapshot();
        expect(state.status).toBe('ready');
        expect(state.projection!.rows.length).toBeLessThanOrEqual(200);
        state.projection!.rows.forEach((row) => seen.add(row.id));
      }
      expect(seen.size).toBe(count);
      expect(transport.fixtureTranscriptRowCount).toBe(count);
      expect(transport.counters.transcriptPages).toBe(count / 100);
      expect(transport.counters.transcriptRowsDelivered).toBe(count);
    },
  );
  it('emits accepted-shape monotonic text deltas and reconciles the same fixture snapshot', async () => {
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const before = value.getSnapshot().projection!.projection_revision;
    transport.emitTextDelta('first ');
    await flush();
    transport.emitTextDelta('second');
    await flush();
    const snapshot = value.getSnapshot().projection!;
    expect(snapshot.projection_revision).toBe(String(BigInt(before) + 2n));
    const live = snapshot.rows.find((row) => row.id === 'fixture-live-row')
      ?.blocks[0];
    expect(live && 'text' in live ? live.text : '').toBe('first second');
    expect(value.metrics.appliedEvents).toBe(2);
    value.setVisible(false);
    value.setVisible(true);
    await flush();
    expect(value.getSnapshot().projection).toEqual(snapshot);
  });
  it('shows a streamed reply once a frame, however many pieces arrive (A5)', async () => {
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const listener = vi.fn();
    value.subscribe(listener);
    for (const piece of ['one ', 'two ', 'three']) {
      transport.emitTextDelta(piece);
      await flush();
    }
    const text = () => {
      const block = value
        .getSnapshot()
        .projection!.rows.find((row) => row.id === 'fixture-live-row')
        ?.blocks[0];
      return block && 'text' in block ? block.text : '';
    };
    // Applied at once, shown with the next frame.
    expect(text()).toBe('one two three');
    expect(listener).not.toHaveBeenCalled();
    await new Promise((resolve) => requestAnimationFrame(resolve));
    expect(listener).toHaveBeenCalledOnce();
  });
  it('acknowledges once as a subscription opens, then its updates a second later', async () => {
    vi.useFakeTimers();
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const acks = transport.counters.acks;
    expect(acks).toHaveLength(1);
    transport.emitTextDelta('first');
    await flush();
    await vi.advanceTimersByTimeAsync(900);
    expect(acks).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(100);
    expect(acks).toHaveLength(2);
    // The subscription after a reset starts the same way.
    transport.emit({ snapshot_required: true, recovery: 'resubscribe' });
    await flush();
    expect(transport.counters.subscribes).toBe(2);
    expect(acks).toHaveLength(3);
    transport.emitTextDelta('second');
    await flush();
    await vi.advanceTimersByTimeAsync(900);
    expect(acks).toHaveLength(3);
    await vi.advanceTimersByTimeAsync(100);
    expect(acks).toHaveLength(4);
  });
  it('drains the issued ACK and cancels trailing cuts before retiring a reset subscription', async () => {
    vi.useFakeTimers();
    const transport = new FixtureTransport();
    let finish!: () => void;
    const actual = transport.acknowledge.bind(transport);
    let calls = 0;
    vi.spyOn(transport, 'acknowledge').mockImplementation(async (...args) => {
      if (++calls === 2)
        await new Promise<void>((resolve) => {
          finish = resolve;
        });
      return actual(...args);
    });
    const retire = vi.spyOn(transport, 'unsubscribe');
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    transport.emitTextDelta('first');
    await flush();
    await vi.advanceTimersByTimeAsync(1000);
    expect(calls).toBe(2);
    transport.emitTextDelta('trailing');
    transport.emit({ snapshot_required: true, recovery: 'resubscribe' });
    await flush();
    await vi.advanceTimersByTimeAsync(1000);
    expect(retire).not.toHaveBeenCalled();
    expect(calls).toBe(2);
    finish();
    await flush();
    expect(retire).toHaveBeenCalledTimes(1);
    expect(transport.counters.subscribes).toBe(2);
    expect(calls).toBe(3);
    expect(value.getSnapshot().status).toBe('ready');
  });
  it('re-subscribes after a reset without waiting for the retired subscription DELETE', async () => {
    const transport = new FixtureTransport();
    const original = transport.unsubscribe.bind(transport);
    let release!: () => void;
    const retire = vi
      .spyOn(transport, 'unsubscribe')
      .mockImplementationOnce(async (...args) => {
        await new Promise<void>((resolve) => {
          release = resolve;
        });
        return original(...args);
      });
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    transport.emit({ snapshot_required: true, recovery: 'resubscribe' });
    await flush();
    // The replacement snapshot is installed while the old DELETE is in flight.
    expect(retire).toHaveBeenCalledTimes(1);
    expect(transport.counters.subscribes).toBe(2);
    expect(transport.counters.active).toBe(2);
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().projection).not.toBeNull();
    release();
    await flush();
    expect(transport.counters.unsubscribes).toBe(1);
    expect(transport.counters.active).toBe(1);
  });
  it('resets after a stalled ACK deadline and contains its late failure without a trailing ACK', async () => {
    vi.useFakeTimers();
    const transport = new FixtureTransport();
    const actual = transport.acknowledge.bind(transport);
    let calls = 0,
      reject!: (error: unknown) => void,
      stalled!: AbortSignal;
    vi.spyOn(transport, 'acknowledge').mockImplementation((...args) => {
      if (++calls === 2) {
        stalled = args[2]!;
        return new Promise((_resolve, no) => {
          reject = no;
        });
      }
      return actual(...args);
    });
    const retired = vi.spyOn(transport, 'unsubscribe');
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    transport.emitTextDelta('first');
    await flush();
    await vi.advanceTimersByTimeAsync(1000);
    transport.emitTextDelta('trailing');
    transport.emit({ snapshot_required: true, recovery: 'resubscribe' });
    await flush();
    await vi.advanceTimersByTimeAsync(ACK_RETIRE_TIMEOUT_MS - 1);
    expect(retired).not.toHaveBeenCalled();
    expect(stalled.aborted).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    await flush();
    expect(stalled.aborted).toBe(true);
    expect(retired).toHaveBeenCalledTimes(1);
    expect(transport.counters.subscribes).toBe(2);
    expect(calls).toBe(3);
    expect(value.getSnapshot().status).toBe('ready');
    reject({ status: 401, code: 'session_expired' });
    await flush();
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().error).toBeNull();
    expect(calls).toBe(3);
    expect(transport.counters.active).toBe(1);
  });
  it('expires replay exactly once during reconnect and installs a fresh snapshot', async () => {
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const before = transport.counters.subscribes;
    transport.expireNextReplay();
    await value.reconnect();
    await flush();
    expect(transport.counters.subscribes - before).toBe(2);
    expect(transport.counters.active).toBe(1);
    expect(transport.counters.streams).toBe(1);
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().projection).not.toBeNull();
    expect(transport.counters.commands).toBe(0);
  });
  it.each(['upload', 'download', 'receipt'] as const)(
    'discards late %s completion after dispose even when transport ignores abort',
    async (operation) => {
      const transport = new FixtureTransport();
      const value = client(transport);
      await value.start();
      let release!: (value: never) => void;
      let observed: AbortSignal | undefined;
      vi.spyOn(transport, operation).mockImplementation(
        (...args: unknown[]) => {
          observed = args.find(
            (arg): arg is AbortSignal => arg instanceof AbortSignal,
          );
          return new Promise<never>((resolve) => {
            release = resolve;
          });
        },
      );
      const pending =
        operation === 'upload'
          ? value.upload('conversation-a', new File(['fixture'], 'fixture.txt'))
          : operation === 'download'
            ? value.download('fixture')
            : value.receipt('fixture');
      const assertion = expect(pending).rejects.toMatchObject({
        name: 'AbortError',
      });
      value.dispose();
      expect(observed?.aborted).toBe(true);
      release({} as never);
      await assertion;
    },
  );
  it('propagates caller cancellation and blocks media after authentication revocation', async () => {
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    let release!: (value: Blob) => void;
    const download = vi.spyOn(transport, 'download').mockImplementation(
      () =>
        new Promise((resolve) => {
          release = resolve;
        }),
    );
    const caller = new AbortController();
    const pending = value.download('fixture', caller.signal);
    const assertion = expect(pending).rejects.toMatchObject({
      name: 'AbortError',
    });
    caller.abort();
    release(new Blob(['late fixture']));
    await assertion;
    vi.spyOn(transport, 'receipt').mockRejectedValueOnce({
      code: 'session_expired',
      status: 401,
    });
    await expect(value.receipt('fixture')).rejects.toMatchObject({
      code: 'session_expired',
    });
    await expect(value.download('fixture')).rejects.toMatchObject({
      code: 'authentication_required',
    });
    expect(download).toHaveBeenCalledTimes(1);
    expect(value.getSnapshot().status).toBe('unauthorized');
  });
  it('fences a pending media result across authentication loss and a fresh reconnect', async () => {
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    let release!: (value: Blob) => void;
    vi.spyOn(transport, 'download').mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          release = resolve;
        }),
    );
    const pending = value.download('fixture');
    const assertion = expect(pending).rejects.toMatchObject({
      name: 'AbortError',
    });
    vi.spyOn(transport, 'receipt').mockRejectedValueOnce({
      code: 'session_expired',
      status: 401,
    });
    await expect(value.receipt('fixture')).rejects.toMatchObject({
      code: 'session_expired',
    });
    await value.reconnect();
    release(new Blob(['old session fixture']));
    await assertion;
    expect(value.getSnapshot().status).toBe('ready');
    expect(await value.download('fixture')).toBeInstanceOf(Blob);
  });
  it('handshakes once and never exposes CSRF proof in public state', async () => {
    const transport = new FixtureTransport();
    const value = client(transport);
    await Promise.all([value.start(), value.start()]);
    expect(transport.counters.connects).toBe(1);
    expect(value.getSnapshot().handshake).not.toHaveProperty('csrf_token');
    expect(value.getSnapshot().conversations).toHaveLength(3);
  });
  it.each([
    ['incompatible', 'incompatible'],
    ['unauthorized', 'unauthorized'],
    // A server that doesn't answer while this device is online mends itself (R12).
    ['disconnected', 'reconnecting'],
  ] as const)(
    'exposes truthful %s startup recovery',
    async (scenario, status) => {
      const value = client(new FixtureTransport({ scenario }));
      await value.start();
      expect(value.getSnapshot().status).toBe(status);
      expect(value.getSnapshot().handshake).toBeNull();
    },
  );
  it('has zero unchanged notifications during 60s idle and no observers/timers after 100 cycles', async () => {
    vi.useFakeTimers();
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const notifications = value.metrics.notifications;
    await vi.advanceTimersByTimeAsync(60000);
    transport.clock.advance(60000);
    expect(value.metrics.notifications - notifications).toBe(0);
    for (let i = 0; i < 100; i++) {
      value.setVisible(false);
      await flush();
      value.setVisible(true);
      await flush();
    }
    expect(transport.counters.active).toBe(1);
    expect(transport.counters.streams).toBe(1);
    expect(transport.counters.listeners).toBe(1);
    value.dispose();
    await flush();
    expect(transport.counters.active).toBe(0);
    expect(transport.counters.streams).toBe(0);
    expect(transport.counters.listeners).toBe(0);
    expect(vi.getTimerCount()).toBe(0);
    expect(transport.counters.commands).toBe(0);
  });
  it('keeps reconnecting a lost conversation stream, at most 30 s apart, and picks up by itself (SB9)', async () => {
    vi.useFakeTimers();
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const connects = transport.counters.connects;
    // The server goes away (a sandbox restarting, a computer asleep) for ten minutes.
    transport.disconnect();
    await flush();
    expect(value.getSnapshot().status).toBe('reconnecting');
    for (let minute = 0; minute < 10; minute++) {
      await vi.advanceTimersByTimeAsync(60_000);
      expect(value.getSnapshot().status).toBe('reconnecting');
    }
    const tries = value.metrics.reconnects;
    // 1, 2, 5 and 10 s, then every 30 s: about 23 tries in ten minutes, never a give-up.
    expect(tries).toBeGreaterThanOrEqual(20);
    expect(tries).toBeLessThanOrEqual(26);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(value.metrics.reconnects).toBeGreaterThan(tries);

    transport.scenario = 'normal';
    await vi.advanceTimersByTimeAsync(30_000);
    await flush();
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().connection).not.toBe('none');
    expect(value.getSnapshot().selectedConversationId).toBe('conversation-a');
    expect(value.getSnapshot().projection?.conversation_id).toBe(
      'conversation-a',
    );
    expect(transport.counters.connects).toBe(connects);
  });
  it('shows Reconnecting on Home, with no conversation open, when its own stream loses Row-Bot, and picks up by itself (R12)', async () => {
    vi.useFakeTimers();
    class Live extends FixtureTransport {
      opened = 0;
      private drop: (() => void) | null = null;
      observeLive = (signal: AbortSignal) => {
        this.opened += 1;
        return this.frames(signal);
      };
      // Holds the stream open until Row-Bot stops; it brings no frame.
      private async *frames(signal: AbortSignal): AsyncGenerator<never> {
        if (this.scenario === 'disconnected')
          throw new TypeError('Fixture offline');
        await new Promise<void>((resolve) => {
          this.drop = resolve;
          signal.addEventListener('abort', () => resolve(), { once: true });
        });
        signal.throwIfAborted();
        // Row-Bot stopped meanwhile (`stop` set it).
        if ((this.scenario as string) === 'disconnected')
          throw new TypeError('Fixture offline');
        yield* [];
      }
      stop(): void {
        this.disconnect();
        this.drop?.();
      }
    }
    const transport = new Live();
    const value = client(transport);
    await value.start();
    await flush();
    expect(transport.opened).toBe(1);
    expect(value.getSnapshot().status).toBe('ready');

    transport.stop();
    await vi.advanceTimersByTimeAsync(0);
    await flush();
    expect(value.getSnapshot().status).toBe('reconnecting');
    expect(value.getSnapshot().error?.code).toBe('network_unavailable');

    transport.scenario = 'normal';
    await vi.advanceTimersByTimeAsync(30_000);
    await flush();
    expect(value.getSnapshot().status).toBe('ready');
  });
  it('keeps Home connected when its own stream only ends, with Row-Bot still answering (R12)', async () => {
    vi.useFakeTimers();
    class Ending extends FixtureTransport {
      opened = 0;
      observeLive = () => {
        this.opened += 1;
        return (async function* () {
          yield* [];
        })();
      };
    }
    const transport = new Ending();
    const value = client(transport);
    await value.start();
    await vi.advanceTimersByTimeAsync(5_000);
    await flush();
    expect(transport.opened).toBeGreaterThan(1);
    expect(value.getSnapshot().status).toBe('ready');
  });
  it('never waits more than 30 s between stream retries (SB9)', () => {
    for (let failures = 1; failures <= 200; failures++)
      for (const random of [0, 0.5, 1, 7, -3, Number.NaN]) {
        const delay = reconnectDelay(failures, random);
        expect(delay).toBeLessThanOrEqual(RECONNECT_CEILING_MS);
        expect(delay).toBeGreaterThan(0);
      }
    expect(reconnectDelay(1, 1)).toBe(1000);
    expect(reconnectDelay(5, 1)).toBe(RECONNECT_CEILING_MS);
    expect(reconnectDelay(500, 0)).toBe(RECONNECT_CEILING_MS * 0.8);
  });
  it('switches sequential SSE retries to identical-cursor polling, never concurrently', async () => {
    vi.useFakeTimers();
    class PollFixture extends FixtureTransport {
      override async *observe(): AsyncGenerator<EventRecord> {
        yield* [];
        throw new TypeError('SSE unavailable');
      }
    }
    const transport = new PollFixture();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    expect(value.getSnapshot().status).toBe('reconnecting');
    await vi.advanceTimersByTimeAsync(3000);
    await flush();
    expect(value.getSnapshot().connection).toBe('poll');
    expect(transport.counters.polls).toBe(1);
    await vi.advanceTimersByTimeAsync(60000);
    expect(transport.counters.polls).toBeLessThanOrEqual(6);
    expect(transport.counters.streams).toBe(0);
    expect(transport.counters.commands).toBe(0);
  });
  it('re-handshakes by itself after a server restart and reopens the conversation (B110)', async () => {
    vi.useFakeTimers();
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const connects = transport.counters.connects;
    const subscribes = transport.counters.subscribes;
    // The new server instance has no record of this session.
    transport.scenario = 'unauthorized';
    transport.emit({ snapshot_required: true });
    await flush();
    expect(value.getSnapshot().status).toBe('unauthorized');
    transport.scenario = 'normal';
    await vi.advanceTimersByTimeAsync(600);
    await flush();
    expect(transport.counters.connects).toBe(connects + 1);
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().error).toBeNull();
    expect(value.getSnapshot().selectedConversationId).toBe('conversation-a');
    expect(transport.counters.subscribes).toBeGreaterThan(subscribes);
    expect(transport.counters.commands).toBe(0);
  });
  it('delivers background notices from the event stream once, apart from events', async () => {
    const epoch = '00000000-0000-4000-8000-00000000e90c';
    const notice = (id: number, level: 'info' | 'warning' = 'warning') => ({
      id,
      level,
      title: 'Approval Required',
      message: `Digest ${id}`,
      source: 'workflow',
      requested: false,
      startup: false,
      count: 1,
      at: '2026-09-28T12:00:00Z',
    });
    let positions: unknown[] = [];
    class NoticeStream extends FixtureTransport {
      sent = false;
      override async *observe(
        subscription: string,
        cursor: string,
        signal: AbortSignal,
        notices?: { after: number; epoch: string },
      ): AsyncGenerator<EventRecord | StreamReset | { notice: NoticeFrame }> {
        positions.push(notices);
        if (!this.sent) {
          this.sent = true;
          yield { notice: { notices_epoch: epoch, notice: notice(1) } };
          yield { notice: { notices_epoch: epoch, notice: notice(1) } };
          yield { notice: { notices_epoch: epoch, notice: notice(2) } };
        }
        yield* super.observe(subscription, cursor, signal);
      }
    }
    localStorage.clear();
    const transport = new NoticeStream();
    const value = client(transport);
    const received: number[] = [];
    value.onNotice((item) => received.push(item.id));
    await value.start();
    await value.selectConversation('conversation-a');
    await vi.waitFor(() => expect(received).toEqual([1, 2]));
    // Notices never touch the conversation's projection or cursor.
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.metrics.resets).toBe(1);
    expect(JSON.parse(localStorage.getItem('row-bot.notices.v1')!)).toEqual({
      epoch,
      after: 2,
    });
    // A later stream resumes after what this window already showed.
    positions = [];
    value.reconnect();
    await vi.waitFor(() =>
      expect(positions).toContainEqual({ epoch, after: 2 }),
    );
    expect(received).toEqual([1, 2]);
  });
  it('reads notices while no conversation stream is open', async () => {
    vi.useFakeTimers();
    const epoch = '00000000-0000-4000-8000-00000000e90d';
    let reads = 0;
    class NoticeRead extends FixtureTransport {
      async notices(): Promise<NoticePage> {
        reads += 1;
        return {
          server_epoch: epoch,
          latest: reads,
          notices: [
            {
              id: reads,
              level: 'warning',
              title: 'Start-up warning',
              message: `Warning ${reads}`,
              source: 'startup',
              requested: false,
              startup: true,
              count: 1,
              at: '2026-09-28T12:00:00Z',
            },
          ],
          startup_warnings: [],
        };
      }
    }
    localStorage.clear();
    const transport = new NoticeRead();
    const value = client(transport);
    const received: string[] = [];
    value.onNotice((item) => received.push(item.message));
    await value.start();
    await flush();
    expect(received).toEqual(['Warning 1']);
    await vi.advanceTimersByTimeAsync(30000);
    await flush();
    expect(received).toEqual(['Warning 1', 'Warning 2']);
    // A hidden window does not read.
    value.setVisible(false);
    await vi.advanceTimersByTimeAsync(60000);
    expect(reads).toBe(2);
  });
  it('holds notices read before the window listens, and shows them once it does', async () => {
    // main.tsx starts the controller before React mounts the notice hook, so
    // the first read (start-up warnings) lands before anything listens.
    const epoch = '00000000-0000-4000-8000-00000000e90e';
    class EarlyNotices extends FixtureTransport {
      async notices(): Promise<NoticePage> {
        return {
          server_epoch: epoch,
          latest: 2,
          notices: [1, 2].map((id) => ({
            id,
            level: 'warning' as const,
            title: 'Start-up warning',
            message: `Warning ${id}`,
            source: 'plugins',
            requested: false,
            startup: true,
            count: 1,
            at: '2026-09-28T12:00:00Z',
          })),
          startup_warnings: [],
        };
      }
    }
    localStorage.clear();
    const value = client(new EarlyNotices());
    await value.start();
    await flush();
    // Held, not yet seen: a window that never shows notices swallows none.
    expect(localStorage.getItem('row-bot.notices.v1')).toBeNull();
    const first: string[] = [];
    const stop = value.onNotice((item) => first.push(item.message));
    expect(first).toEqual(['Warning 1', 'Warning 2']);
    // Delivered once: a listener that comes later does not see them again.
    stop();
    const later: string[] = [];
    value.onNotice((item) => later.push(item.message));
    expect(later).toEqual([]);
    // Nor does another window on this device after the same start.
    const other = client(new EarlyNotices());
    const again: string[] = [];
    other.onNotice((item) => again.push(item.message));
    await other.start();
    await flush();
    expect(again).toEqual([]);
  });
  it('keeps an unsaved draft through a restart, hidden until a new session opens (B110)', async () => {
    vi.useFakeTimers();
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    value.setDraft('conversation-a', {
      text: 'Typed just before the restart',
      attachments: [],
    });
    transport.scenario = 'unauthorized';
    transport.emit({ snapshot_required: true });
    await flush();
    expect(value.getSnapshot().status).toBe('unauthorized');
    // Nothing private is visible without a session.
    expect(value.getDraft('conversation-a').text).toBe('');
    transport.scenario = 'normal';
    await vi.advanceTimersByTimeAsync(600);
    await flush();
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getDraft('conversation-a').text).toBe(
      'Typed just before the restart',
    );
  });
  it('keeps probing an unreachable server while visible and reconnects within seconds (B110)', async () => {
    vi.useFakeTimers();
    const transport = new FixtureTransport({ scenario: 'disconnected' });
    const value = client(transport);
    await value.start();
    expect(value.getSnapshot().status).toBe('reconnecting');
    // Down for a while: probes continue at most every five seconds.
    await vi.advanceTimersByTimeAsync(30000);
    const probes = transport.counters.connects;
    expect(probes).toBeGreaterThanOrEqual(6);
    expect(probes).toBeLessThanOrEqual(10);
    // A hidden window stops probing until it is shown again.
    value.setVisible(false);
    await vi.advanceTimersByTimeAsync(20000);
    expect(transport.counters.connects - probes).toBeLessThanOrEqual(1);
    transport.scenario = 'normal';
    value.setVisible(true);
    await vi.advanceTimersByTimeAsync(5000);
    await flush();
    expect(value.getSnapshot().status).toBe('ready');
  });
  it('re-handshakes when a long outage ends with a new server that forgot the session (B110)', async () => {
    vi.useFakeTimers();
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    // The server is down for half a minute; the window keeps probing.
    transport.scenario = 'disconnected';
    await value.reconnect().catch(() => undefined);
    await flush();
    expect(value.getSnapshot().status).toBe('reconnecting');
    await vi.advanceTimersByTimeAsync(30000);
    // The new server is up, and the next probe carries the old session,
    // which it no longer knows.
    transport.scenario = 'unauthorized';
    await vi.advanceTimersByTimeAsync(5000);
    await flush();
    expect(value.getSnapshot().status).toBe('unauthorized');
    transport.scenario = 'normal';
    await vi.advanceTimersByTimeAsync(5000);
    await flush();
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().selectedConversationId).toBe('conversation-a');
  });
  it('halts after authentication revocation and clears protected view without replaying commands', async () => {
    vi.useFakeTimers();
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    transport.scenario = 'unauthorized';
    transport.emit({ snapshot_required: true });
    await flush();
    expect(value.getSnapshot().status).toBe('unauthorized');
    expect(value.getSnapshot().projection).toBeNull();
    const calls = transport.counters.subscribes;
    await vi.advanceTimersByTimeAsync(60000);
    expect(transport.counters.subscribes).toBe(calls);
    expect(transport.counters.commands).toBe(0);
  });
});

describe('revisioned snapshot and independent selection', () => {
  it('handles local panel.suggested as an advisory without selecting or requesting data', async () => {
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const before = value.getSnapshot();
    const suggestion = {
      type: 'panel.suggested' as const,
      conversation_id: 'conversation-2',
      conversation_revision: '999',
      descriptor: { panel_kind: 'fake.info', title: 'Suggested sample' },
    };
    value.suggestPanel(suggestion);
    value.suggestPanel(suggestion);
    expect(value.getSnapshot().suggestions).toHaveLength(1);
    expect(value.getSnapshot().selectedConversationId).toBe(
      before.selectedConversationId,
    );
    expect(value.getSnapshot().projection).toBe(before.projection);
    expect(transport.counters.commands).toBe(0);
    value.dismissSuggestion(suggestion);
    expect(value.getSnapshot().suggestions).toEqual([]);
    value.suggestPanel({ ...suggestion, conversation_revision: '0' });
    expect(value.getSnapshot().suggestions).toEqual([]);
  });
  it('suggests the shared managed-browser panel when browser tool activity arrives', async () => {
    const transport = new FixtureTransport();
    const initial = recorded<SubscriptionView>('F-P03', 'SubscriptionView')[0]
      .snapshot;
    transport.setSnapshot(initial);
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const base = recorded<Event>('F-P03', 'Event')[0];
    transport.emit({
      cursor: 'browser-activity-1',
      event: {
        ...base,
        event_id: 'browser-activity-1',
        conversation_id: 'conversation-a',
        projection_revision: '1',
        source_sequence_start: '1',
        source_sequence_end: '1',
        server_epoch: initial.server_epoch,
        type: 'tool.activity',
        payload: {
          state: 'tool_call',
          tool_name: 'browser_navigate',
          tool_call_id: 'browser-call-1',
          message_id: 'browser-message-1',
          pass_id: null,
          segment_id: null,
        },
      },
    } as EventRecord);
    await flush();
    expect(value.getSnapshot().suggestions).toEqual([
      {
        type: 'panel.suggested',
        conversation_id: 'conversation-a',
        conversation_revision: '1',
        descriptor: {
          panel_kind: 'browser.live',
          title: 'Browser',
          required_capabilities: ['browser_navigate'],
        },
      },
    ]);
  });
  it('coalesces reconnect and preserves a newer selection made during handshake', async () => {
    let resume!: () => void;
    class HandshakeBarrier extends FixtureTransport {
      override async connect(signal?: AbortSignal) {
        const response = await super.connect(signal);
        if (this.counters.connects > 1)
          await new Promise<void>((resolve) => {
            resume = resolve;
          });
        return response;
      }
    }
    const transport = new HandshakeBarrier();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const first = value.reconnect(),
      second = value.reconnect();
    await flush();
    await value.selectConversation('conversation-3');
    resume();
    await Promise.all([first, second]);
    await flush();
    expect(transport.counters.connects).toBe(2);
    expect(value.getSnapshot().conversation?.id).toBe('conversation-3');
    expect(transport.counters.active).toBe(1);
  });
  it('does not republish a delayed conversation page after authentication revocation', async () => {
    let resume!: (page: import('./types').ConversationPage) => void;
    class PageBarrier extends FixtureTransport {
      override async listConversations(cursor?: string, signal?: AbortSignal) {
        if (!cursor) return super.listConversations(cursor, signal);
        return new Promise<import('./types').ConversationPage>((resolve) => {
          resume = resolve;
        });
      }
    }
    const transport = new PageBarrier({ conversationCount: 60 });
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const pending = value.loadMoreConversations();
    transport.scenario = 'unauthorized';
    transport.emit({ snapshot_required: true });
    await flush();
    resume({
      items: [
        {
          id: 'private-late',
          revision: '1',
          title: 'Protected delayed item',
          pinned: false,
        },
      ],
      has_more: false,
    });
    await pending;
    expect(value.getSnapshot().status).toBe('unauthorized');
    expect(value.getSnapshot().conversations).toEqual([]);
  });
  it('only installs C after deliberately reversed A-B-C completion', async () => {
    const resolvers = new Map<string, (row: ConversationView) => void>();
    class Delayed extends FixtureTransport {
      override getConversation(id: string): Promise<ConversationView> {
        return new Promise((resolve) => resolvers.set(id, resolve));
      }
    }
    const transport = new Delayed();
    const value = client(transport);
    await value.start();
    const pending = ['conversation-a', 'conversation-2', 'conversation-3'].map(
      (id) => value.selectConversation(id),
    );
    for (const id of ['conversation-3', 'conversation-2', 'conversation-a'])
      resolvers.get(id)!({ id, title: id, pinned: false, revision: '1' });
    await Promise.all(pending);
    await flush();
    expect(value.getSnapshot().selectedConversationId).toBe('conversation-3');
    expect(value.getSnapshot().conversation?.id).toBe('conversation-3');
    expect(transport.counters.active).toBe(1);
  });
  it('keeps two client selections independent', async () => {
    const a = client(),
      b = client();
    await Promise.all([a.start(), b.start()]);
    await a.selectConversation('conversation-a');
    await b.selectConversation('conversation-2');
    await flush();
    expect(a.getSnapshot().selectedConversationId).toBe('conversation-a');
    expect(b.getSnapshot().selectedConversationId).toBe('conversation-2');
  });
  it('keeps a workspace read-hook denial local to the panel while the conversation observes', async () => {
    class PolicyTransport extends FixtureTransport {
      async inspector() {
        throw { status: 403, code: 'workspace_read_hooks_unavailable' };
      }
    }
    const transport = new PolicyTransport();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    await expect(
      value.inspector('conversation-a', 'binding'),
    ).rejects.toMatchObject({ code: 'workspace_read_hooks_unavailable' });
    expect(
      clientError({ status: 403, code: 'workspace_read_hooks_unavailable' })
        .recovery,
    ).toBe('review');
    expect(
      clientError({ status: 401, code: 'workspace_read_hooks_unavailable' })
        .recovery,
    ).toBe('authenticate');
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().handshake).not.toBeNull();
    transport.emitTextDelta('Conversation continues');
    await flush();
    expect(
      value
        .getSnapshot()
        .projection?.rows.some((row) =>
          row.blocks.some(
            (block) =>
              'text' in block && block.text === 'Conversation continues',
          ),
        ),
    ).toBe(true);
    expect(transport.counters.active).toBe(1);
  });
  it('keeps the session when an update view is denied', async () => {
    class BrowserTransport extends FixtureTransport {
      async updates(): Promise<never> {
        throw { status: 403, code: 'action_denied' };
      }
    }
    const value = client(new BrowserTransport());
    await value.start();
    const originalSession = value.getSnapshot().handshake?.client_session_id;
    await expect(value.updates()).rejects.toMatchObject({
      status: 403,
      code: 'action_denied',
    });
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().handshake?.client_session_id).toBe(
      originalSession,
    );
  });
  it('traverses all 1005 conversations through continuation without duplicate IDs', async () => {
    const value = client(new FixtureTransport({ conversationCount: 1005 }));
    await value.start();
    const visited = new Set(
      value.getSnapshot().conversations.map((row) => row.id),
    );
    while (value.getSnapshot().hasMoreConversations) {
      await value.loadMoreConversations();
      value.getSnapshot().conversations.forEach((row) => visited.add(row.id));
      expect(value.getSnapshot().conversations.length).toBeLessThanOrEqual(
        1000,
      );
    }
    expect(visited.size).toBe(1005);
  });
  it('accepts an unchanged first-page cursor on repeated library refresh', async () => {
    const value = client(new FixtureTransport({ conversationCount: 1005 }));
    await value.start();
    await value.selectConversation('conversation-a');
    const first = value.getSnapshot().conversations.map((row) => row.id);
    for (let index = 0; index < 3; index++) {
      await value.loadMoreConversations(true);
      expect(value.getSnapshot().status).toBe('ready');
      expect(value.getSnapshot().error).toBeNull();
      expect(value.getSnapshot().conversations.map((row) => row.id)).toEqual(
        first,
      );
    }
    await value.loadMoreConversations();
    expect(value.getSnapshot().conversations.length).toBeGreaterThan(
      first.length,
    );
  });
  it('refreshes a background activity row without losing its list cursor', async () => {
    const transport = new FixtureTransport({ conversationCount: 55 });
    const value = client(transport);
    await value.start();
    const before = value.getSnapshot();
    expect(before.hasMoreConversations).toBe(true);
    transport.conversations[1].activity_state = 'terminal';
    transport.conversations[1].activity_phase = 'completed';
    const list = vi.spyOn(transport, 'listConversations');
    await value.refreshListedConversation('conversation-2');
    expect(value.getSnapshot().conversations[1].activity_state).toBe(
      'terminal',
    );
    expect(value.getSnapshot().hasMoreConversations).toBe(true);
    expect(list).not.toHaveBeenCalled();
    await value.loadMoreConversations();
    expect(list).toHaveBeenCalledWith('50', expect.any(AbortSignal), 'all');
    expect(value.getSnapshot().conversations).toHaveLength(55);
  });
  it('traverses the accepted 1005-row recording with at most 200 materialized rows', async () => {
    const pages = recorded<TranscriptPage>('F-P05', 'TranscriptPage');
    const observed = new Set<string>();
    class History extends FixtureTransport {
      override async getTranscript(
        id: string,
        cursor?: string,
      ): Promise<TranscriptPage> {
        const index = cursor
          ? pages.findIndex((page) => page.next_cursor === cursor) + 1
          : 0;
        const page = { ...pages[index], conversation_id: id };
        page.rows.forEach((row) => observed.add(row.id));
        return page;
      }
    }
    const value = client(new History());
    value.setVisible(false);
    await value.start();
    await value.selectConversation('conversation-a');
    while (value.getSnapshot().hasMoreTranscript) {
      await value.loadMoreTranscript();
      expect(value.getSnapshot().projection!.rows.length).toBeLessThanOrEqual(
        200,
      );
    }
    expect(observed.size).toBe(1005);
  });
});

describe('event order, atomic reset and commands', () => {
  it('processes a valid 300-event polling page in bounded slices preserving approval and final state', async () => {
    vi.useFakeTimers();
    const initial = recorded<SubscriptionView>('F-P03', 'SubscriptionView')[0]
      .snapshot;
    const source = recorded<Event>('F-P03', 'Event')[0];
    const final = recorded<Event>('F-P01', 'Event').find(
      (event) =>
        event.type === 'generation.state' &&
        event.payload.status === 'completed',
    )!;
    let supplied = false;
    class LargePoll extends FixtureTransport {
      override async *observe(): AsyncGenerator<EventRecord> {
        yield* [];
        throw new TypeError('SSE unavailable');
      }
      override async poll(_subscription: string, cursor: string) {
        const events: EventRecord[] = supplied
          ? []
          : Array.from({ length: 300 }, (_, index) => {
              const revision = String(index + 1);
              const event = {
                ...source,
                event_id: `batch-${revision}`,
                projection_revision: revision,
                source_sequence_start: revision,
                source_sequence_end: revision,
                ...(index === 299
                  ? { type: final.type, payload: final.payload }
                  : index === 256
                    ? {
                        type: 'approval.required',
                        payload: { status: 'waiting_approval' },
                      }
                    : {
                        type: 'queue.updated',
                        payload: { submission_ids: [], revision },
                      }),
              } as Event;
              return { event, cursor: `batch-cursor-${revision}` };
            });
        supplied = true;
        return {
          snapshot_required: false,
          events,
          cursor: events.at(-1)?.cursor ?? cursor,
        };
      }
    }
    const transport = new LargePoll();
    transport.setSnapshot(initial);
    const value = client(transport);
    const approvals: string[] = [];
    value.subscribe(() => {
      if (value.getSnapshot().projection?.projection_revision === '257')
        approvals.push('observed');
    });
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    await vi.advanceTimersByTimeAsync(3001);
    await flush();
    expect(value.metrics.appliedEvents).toBe(300);
    expect(value.metrics.maxBatch).toBe(256);
    expect(approvals).toEqual(['observed']);
    expect(value.getSnapshot().projection?.generation?.status).toBe(
      'completed',
    );
    expect(transport.counters.acks.at(-1)).toBe('batch-cursor-300');
  });
  it('bounds repeated snapshot reset without progress', async () => {
    class ResetLoop extends FixtureTransport {
      override async *observe() {
        yield {
          snapshot_required: true as const,
          recovery: 'resubscribe' as const,
        };
      }
    }
    const transport = new ResetLoop();
    const value = client(transport);
    const exhausted = new Promise<void>((resolve) => {
      const detach = value.subscribe(() => {
        if (value.getSnapshot().status === 'incompatible') {
          detach();
          resolve();
        }
      });
    });
    await value.start();
    await value.selectConversation('conversation-a');
    await exhausted;
    await flush();
    expect(value.getSnapshot().status).toBe('incompatible');
    expect(transport.counters.subscribes).toBe(4);
    expect(transport.counters.active).toBe(0);
  });
  it('counts server-owned resets that move the projection forward as progress (B109)', async () => {
    // Switching the model away and back publishes resource.changed twice and
    // sending publishes transcript.checkpoint: each one is a reset the server
    // asks for, and each new snapshot is newer. Four in a row used to look
    // like a reset loop and stranded the chat on "Client update needed".
    class ServerResets extends FixtureTransport {
      revision = 0n;
      epoch = '';
      resets = 5;
      override async subscribe(id: string, signal?: AbortSignal) {
        const view = await super.subscribe(id, signal);
        if (!this.revision)
          this.revision = BigInt(view.snapshot.projection_revision);
        this.epoch = view.snapshot.server_epoch;
        const cursor = `server-reset-${this.revision}`;
        return {
          ...view,
          snapshot: {
            ...view.snapshot,
            projection_revision: String(this.revision),
            cursor,
          },
          cursor,
        };
      }
      override async *observe(
        subscription: string,
        cursor: string,
        signal: AbortSignal,
      ): AsyncGenerator<EventRecord | StreamReset | { notice: NoticeFrame }> {
        if (this.resets > 0) {
          this.resets -= 1;
          this.revision += 1n;
          const revision = String(this.revision);
          yield {
            cursor: `server-reset-${revision}`,
            event: validateWire<Event>('Event', {
              protocol_version: '1.0',
              event_id: `resource-${revision}`,
              topic: 'conversation.conversation-a',
              server_epoch: this.epoch,
              conversation_id: 'conversation-a',
              projection_revision: revision,
              source: 'resource',
              source_stream_id: 'conversation-a',
              source_epoch: this.epoch,
              source_sequence_start: revision,
              source_sequence_end: revision,
              type: 'resource.changed',
              payload: { revision },
            }),
          };
          return;
        }
        yield* super.observe(subscription, cursor, signal);
      }
    }
    const transport = new ServerResets();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await vi.waitFor(() => expect(transport.counters.subscribes).toBe(6));
    await flush();
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().error).toBeNull();
    expect(value.getSnapshot().projection?.projection_revision).toBe(
      String(transport.revision),
    );
  });
  it('a late old acknowledgement cannot start a second stream or overwrite new selection', async () => {
    let resume!: () => void;
    let firstAck = true;
    class AckBarrier extends FixtureTransport {
      override async acknowledge(
        subscription: string,
        cursor: string,
        signal?: AbortSignal,
      ) {
        if (firstAck) {
          firstAck = false;
          await new Promise<void>((resolve) => {
            resume = resolve;
          });
          return { acknowledged: true as const };
        }
        return super.acknowledge(subscription, cursor, signal);
      }
    }
    const transport = new AckBarrier();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    await value.selectConversation('conversation-2');
    await flush();
    resume();
    await flush();
    expect(value.getSnapshot().conversation?.id).toBe('conversation-2');
    expect(transport.counters.maxStreams).toBe(1);
  });
  it('late reset cleanup cannot detach the newer subscription from disposal', async () => {
    let resume!: () => void;
    let firstClose = true;
    class CloseBarrier extends FixtureTransport {
      override async unsubscribe(subscription: string) {
        if (firstClose) {
          firstClose = false;
          await new Promise<void>((resolve) => {
            resume = resolve;
          });
        }
        return super.unsubscribe(subscription);
      }
    }
    const transport = new CloseBarrier();
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    transport.emit({ snapshot_required: true });
    await flush();
    await value.selectConversation('conversation-2');
    await flush();
    resume();
    await flush();
    value.dispose();
    await flush();
    expect(transport.counters.active).toBe(0);
    expect(transport.counters.streams).toBe(0);
  });
  async function observed() {
    const transport = new FixtureTransport();
    const initial = recorded<SubscriptionView>('F-P03', 'SubscriptionView')[0]
      .snapshot;
    transport.setSnapshot(initial);
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    return { transport, value, initial };
  }
  function eventRecord(
    initial: Snapshot,
    revision: number,
    sequence = revision,
  ): EventRecord {
    const event = recorded<Event>('F-P03', 'Event').find(
      (value) => value.type === 'generation.state',
    )!;
    return {
      cursor: `cursor-${revision}`,
      event: {
        ...event,
        event_id: `fixture-event-${revision}`,
        projection_revision: String(revision),
        source_sequence_start: String(sequence),
        source_sequence_end: String(sequence),
        server_epoch: initial.server_epoch,
      },
    };
  }
  it('deduplicates accepted events and never acknowledges a backwards cursor', async () => {
    vi.useFakeTimers();
    const { value, transport, initial } = await observed();
    const first = eventRecord(initial, 1),
      second = eventRecord(initial, 2);
    transport.emit(first);
    transport.emit(second);
    transport.emit(first);
    await flush();
    expect(value.metrics.appliedEvents).toBe(2);
    expect(value.metrics.duplicateEvents).toBe(1);
    expect(value.getSnapshot().projection?.cursor).toBe('cursor-2');
    await vi.advanceTimersByTimeAsync(1000);
    expect(transport.counters.acks.at(-1)).toBe('cursor-2');
  });
  it('applies bounded live context usage to the selected composer workspace', async () => {
    class ContextFixture extends FixtureTransport {
      async workspace(id: string) {
        const template = validateWire<wire.ConversationWorkspace>(
          'ConversationWorkspace',
          structuredClone(
            thinkingRecording.records.find(
              (item) => item.schema === 'ConversationWorkspace',
            )!.value,
          ),
        );
        return { ...template, conversation_id: id };
      }
    }
    const transport = new ContextFixture();
    const initial = recorded<SubscriptionView>('F-P03', 'SubscriptionView')[0]
      .snapshot;
    transport.setSnapshot(initial);
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const record = eventRecord(initial, 1);
    record.event = {
      ...record.event,
      type: 'context.updated',
      payload: {
        conversation_id: 'conversation-a',
        state: 'live',
        freshness: 'current',
        status: 'compacting',
        estimated_input_tokens: 80,
        usable_input_tokens: 100,
        compact_at_tokens: 75,
        native_window_tokens: 128,
        effective_limit_tokens: 100,
        last_confirmed_input_tokens: null,
        model_ref: 'fixture/model',
        scope: 'agent',
        capacity_state: 'ready',
      },
    };
    transport.emit(record);
    await flush();
    expect(value.getSnapshot().workspace?.context_usage).toMatchObject({
      state: 'live',
      status: 'compacting',
      compact_at_tokens: 75,
    });
    expect(value.getSnapshot().projection?.projection_revision).toBe('1');
  });
  it("keeps the last reply's context breakdown through live per-call counts of the same model", async () => {
    class ContextFixture extends FixtureTransport {
      async workspace(id: string) {
        const template = validateWire<wire.ConversationWorkspace>(
          'ConversationWorkspace',
          structuredClone(
            thinkingRecording.records.find(
              (item) => item.schema === 'ConversationWorkspace',
            )!.value,
          ),
        );
        return { ...template, conversation_id: id };
      }
    }
    const transport = new ContextFixture();
    const initial = recorded<SubscriptionView>('F-P03', 'SubscriptionView')[0]
      .snapshot;
    transport.setSnapshot(initial);
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const breakdown = {
      instructions: 10,
      tools: 40,
      skills: 5,
      memory: 0,
      conversation: 25,
      tool_count: 12,
    };
    const usage = {
      conversation_id: 'conversation-a',
      state: 'live' as const,
      freshness: 'current' as const,
      status: 'ready' as const,
      estimated_input_tokens: 80,
      usable_input_tokens: 100,
      compact_at_tokens: 75,
      native_window_tokens: 128,
      effective_limit_tokens: 100,
      last_confirmed_input_tokens: null,
      model_ref: 'fixture/model',
      scope: 'agent' as const,
      capacity_state: 'ready',
    };
    const emit = (sequence: number, payload: wire.ContextUpdated) => {
      const record = eventRecord(initial, sequence);
      record.event = { ...record.event, type: 'context.updated', payload };
      transport.emit(record);
    };
    emit(1, { ...usage, breakdown });
    await flush();
    emit(2, { ...usage, estimated_input_tokens: 90 });
    await flush();
    expect(value.getSnapshot().workspace?.context_usage).toMatchObject({
      estimated_input_tokens: 90,
      breakdown,
    });
    // Another model's count: the old parts no longer describe it.
    emit(3, { ...usage, model_ref: 'fixture/other' });
    await flush();
    expect(value.getSnapshot().workspace?.context_usage?.breakdown).toBe(
      undefined,
    );
  });
  it('resubscribes on a source sequence gap and atomically installs a new snapshot cut', async () => {
    const { value, transport, initial } = await observed();
    transport.emit(eventRecord(initial, 1));
    await flush();
    const fresh = { ...initial, projection_revision: '5', cursor: 'fresh-cut' };
    transport.setSnapshot(fresh);
    transport.emit(eventRecord(initial, 2, 4));
    await flush();
    expect(value.getSnapshot().projection).toEqual(fresh);
    expect(value.metrics.resets).toBe(2);
    expect(transport.counters.acks.at(-1)).toBe('fresh-cut');
    expect(transport.counters.commands).toBe(0);
  });
  it('installs snapshot then suffix on return without changing selection', async () => {
    const { value, transport, initial } = await observed();
    value.setVisible(false);
    await flush();
    const fresh = {
      ...initial,
      server_epoch: 'new-epoch',
      projection_revision: '10',
      cursor: 'epoch-cut',
    };
    transport.setSnapshot(fresh);
    value.setVisible(true);
    await flush();
    transport.emit(eventRecord(fresh, 11));
    await flush();
    expect(value.getSnapshot().projection?.projection_revision).toBe('11');
    expect(value.getSnapshot().projection?.server_epoch).toBe('new-epoch');
    expect(value.getSnapshot().selectedConversationId).toBe('conversation-a');
  });
  it('lets a send wait for a model change that is still saving (B109)', async () => {
    vi.stubGlobal('crypto', webcrypto);
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    let finish!: (receipt: CommandReceipt) => void;
    let fail!: (error: unknown) => void;
    const command = vi
      .spyOn(value, 'command')
      .mockImplementationOnce(
        () => new Promise<CommandReceipt>((resolve) => (finish = resolve)),
      )
      .mockImplementationOnce(
        () =>
          new Promise<CommandReceipt>((_resolve, reject) => (fail = reject)),
      );
    const saving = value.intent(
      'conversation-a',
      'conversation.controls',
      { model_selection: { provider_id: 'fixture', model_ref: 'other' } },
      '1',
    );
    let settled = false;
    const waiting = value
      .controlsSettled('conversation-a')
      .then(() => (settled = true));
    await flush();
    expect(settled).toBe(false);
    // Another conversation, or nothing saving, never waits.
    await value.controlsSettled('conversation-b');
    finish({ command_id: 'saved', status: 'completed' });
    await saving;
    await waiting;
    expect(settled).toBe(true);
    // A refused save keeps the message, saying why (U131).
    const refused = value.intent(
      'conversation-a',
      'conversation.controls',
      {},
      '2',
    );
    const next = value.controlsSettled('conversation-a');
    next.catch(() => undefined);
    fail({ code: 'generation_active', status: 409 });
    await expect(refused).rejects.toMatchObject({ code: 'generation_active' });
    await expect(next).rejects.toMatchObject({
      code: 'message_change_failed',
      message: expect.stringMatching(
        /^Your message wasn't sent, because your last change to this chat wasn't saved\./,
      ),
    });
    expect(command).toHaveBeenCalledTimes(2);
  });
  it('coalesces duplicate command intent, rejects changed input and never retries response loss', async () => {
    vi.stubGlobal('crypto', webcrypto);
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    const command: Command = {
      command_id: '00000000-0000-4000-8000-000000000011',
      client_session_id: value.getSnapshot().handshake!.client_session_id,
      type: 'conversation.rename',
      expected_revision: '1',
      payload: { title: 'Synthetic rename' },
    };
    const first = value.command('conversation-a', command, 'same-key');
    const second = value.command('conversation-a', command, 'same-key');
    expect(await first).toEqual(await second);
    expect(transport.counters.commands).toBe(1);
    await expect(
      value.command('conversation-2', command, 'same-key'),
    ).rejects.toMatchObject({ code: 'idempotency_mismatch' });
    vi.spyOn(transport, 'command').mockRejectedValueOnce(
      new TypeError('response lost'),
    );
    await expect(
      value.command(
        'conversation-a',
        { ...command, command_id: '00000000-0000-4000-8000-000000000012' },
        'lost-key',
      ),
    ).rejects.toMatchObject({ code: 'network_unavailable' });
    await value.reconnect();
    expect(transport.counters.commands).toBe(1);
    const lost = {
      ...command,
      command_id: '00000000-0000-4000-8000-000000000012',
    };
    await value.retryCommand('conversation-a', lost, 'lost-key');
    expect(transport.counters.commands).toBe(2);
  });
  it('sends a command whose answer was lost again when asked, under its id, also from a new session (U37)', async () => {
    vi.stubGlobal('crypto', webcrypto);
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    const sent = vi
      .spyOn(transport, 'command')
      .mockRejectedValueOnce(new TypeError('Failed to fetch'));
    const identity = '00000000-0000-4000-8000-000000000037';
    const press = () =>
      value.intent(null, 'conversation.create', {}, '0', identity);
    await expect(press()).rejects.toMatchObject({
      code: 'network_unavailable',
    });
    const { handshake } = value.getSnapshot();
    vi.spyOn(value, 'getSnapshot').mockReturnValue({
      ...value.getSnapshot(),
      handshake: { ...handshake!, client_session_id: 'another-session' },
    });

    await expect(press()).resolves.toMatchObject({ command_id: identity });

    expect(sent).toHaveBeenCalledTimes(2);
    const ids = sent.mock.calls.map(([, command]) => command.command_id);
    expect(ids).toEqual([identity, identity]);
    // Answered now: a press more shares that answer.
    await press();
    expect(sent).toHaveBeenCalledTimes(2);
  });
  it('explicitly reconciles a proven partial task save with its original command only', async () => {
    vi.stubGlobal('crypto', webcrypto);
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    const command: Command = {
      command_id: '00000000-0000-4000-8000-000000000091',
      client_session_id: value.getSnapshot().handshake!.client_session_id,
      type: 'task.create',
      expected_revision: '0',
      payload: {
        fields: {
          name: 'Synthetic workflow',
          description: '',
          icon: '',
          prompts: ['Synthetic step'],
          enabled: false,
          schedule: null,
          at: null,
          notify_only: false,
          notify_label: '',
          channels: null,
        },
      },
    };
    const send = vi
      .spyOn(transport, 'command')
      .mockResolvedValueOnce({
        command_id: command.command_id,
        status: 'partial',
        task_saved: true,
        task_id: 'task-one',
      })
      .mockResolvedValueOnce({
        command_id: command.command_id,
        status: 'completed',
        task_saved: true,
        task_id: 'task-one',
      });
    await value.command(null, command, command.command_id);
    expect(send).toHaveBeenCalledTimes(1);
    await expect(
      value.retryCommand(
        null,
        {
          ...command,
          payload: {
            ...command.payload,
            fields: {
              ...command.payload.fields,
              name: 'Changed',
            },
          },
        },
        command.command_id,
      ),
    ).rejects.toMatchObject({ code: 'idempotency_mismatch' });
    expect(
      (await value.retryCommand(null, command, command.command_id)).status,
    ).toBe('completed');
    expect(send).toHaveBeenCalledTimes(2);
    await value.retryCommand(null, command, command.command_id);
    expect(send).toHaveBeenCalledTimes(2);
  });
  it('retires settled command claims without blocking a long-lived session', async () => {
    // Hashed in-process, as on a plain-HTTP page: 260 crypto.subtle round trips
    // through the thread pool outlast the timeout on a busy machine.
    vi.stubGlobal('crypto', {
      getRandomValues: (array: Uint8Array<ArrayBuffer>) =>
        webcrypto.getRandomValues(array),
    });
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    for (let index = 0; index < 260; index++) {
      await value.command(
        'conversation-a',
        {
          command_id: `00000000-0000-4000-8000-${String(index).padStart(12, '0')}`,
          client_session_id: value.getSnapshot().handshake!.client_session_id,
          type: 'conversation.rename',
          expected_revision: '1',
          payload: { title: `Title ${index}` },
        },
        `claim-${index}`,
      );
    }
    expect(transport.counters.commands).toBe(260);
  });
  it('sends a command from a plain-HTTP network page without secure-only crypto', async () => {
    // A computer opening Row-Bot at http://<network address> has
    // getRandomValues but neither crypto.randomUUID nor crypto.subtle.
    vi.stubGlobal('crypto', {
      getRandomValues: (array: Uint8Array<ArrayBuffer>) =>
        webcrypto.getRandomValues(array),
    });
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    const command: Command = {
      command_id: '00000000-0000-4000-8000-000000000015',
      client_session_id: value.getSnapshot().handshake!.client_session_id,
      type: 'conversation.rename',
      expected_revision: '1',
      payload: { title: 'Synthetic rename' },
    };
    await expect(
      value.command('conversation-a', command, 'plain-http-page'),
    ).resolves.toMatchObject({ status: 'completed' });
    expect(transport.counters.commands).toBe(1);
    await expect(
      value.retryCommand(
        'conversation-a',
        { ...command, payload: { title: 'Different rename' } },
        'plain-http-page',
      ),
    ).rejects.toMatchObject({ code: 'idempotency_mismatch' });
  });
  it('reports a fault in the client as one, not as a lost connection', async () => {
    // #385: a TypeError raised before anything was sent read "Disconnected".
    vi.stubGlobal('crypto', {
      subtle: {
        digest: () => {
          throw new TypeError('digest is unavailable');
        },
      },
    });
    const transport = new FixtureTransport();
    const value = client(transport);
    await value.start();
    const command: Command = {
      command_id: '00000000-0000-4000-8000-000000000016',
      client_session_id: value.getSnapshot().handshake!.client_session_id,
      type: 'conversation.rename',
      expected_revision: '1',
      payload: { title: 'Synthetic rename' },
    };
    await expect(
      value.command('conversation-a', command, 'client-fault'),
    ).rejects.toMatchObject({
      code: 'request_failed',
      message: 'Something went wrong. Try again. Details: client_error',
    });
    expect(transport.counters.commands).toBe(0);
    expect(value.getSnapshot().status).toBe('ready');
  });
  it('still reports a command the network loses as Disconnected', async () => {
    vi.stubGlobal('crypto', webcrypto);
    const transport = new FixtureTransport();
    vi.spyOn(transport, 'command').mockRejectedValueOnce(
      new TypeError('Failed to fetch'),
    );
    const value = client(transport);
    await value.start();
    const command: Command = {
      command_id: '00000000-0000-4000-8000-000000000017',
      client_session_id: value.getSnapshot().handshake!.client_session_id,
      type: 'conversation.rename',
      expected_revision: '1',
      payload: { title: 'Synthetic rename' },
    };
    await expect(
      value.command('conversation-a', command, 'network-loss'),
    ).rejects.toMatchObject({ code: 'network_unavailable' });
  });
  it.each(['dispose', 'reconnect'] as const)(
    'does not dispatch delayed command verification across %s',
    async (transition) => {
      let verify!: (value: ArrayBuffer) => void;
      vi.stubGlobal('crypto', {
        subtle: {
          digest: () =>
            new Promise<ArrayBuffer>((resolve) => {
              verify = resolve;
            }),
        },
      });
      const transport = new FixtureTransport();
      const value = client(transport);
      await value.start();
      const command: Command = {
        command_id: '00000000-0000-4000-8000-000000000013',
        client_session_id: value.getSnapshot().handshake!.client_session_id,
        type: 'conversation.rename',
        expected_revision: '1',
        payload: { title: 'Synthetic rename' },
      };
      const pending = value.command(
        'conversation-a',
        command,
        'delayed-verification',
      );
      const assertion = expect(pending).rejects.toMatchObject({
        name: 'AbortError',
      });
      await value[transition]();
      verify(new ArrayBuffer(32));
      await assertion;
      expect(transport.counters.commands).toBe(0);
    },
  );
  it('treats an old dispatched command failure as uncertain without revoking a newer session', async () => {
    vi.stubGlobal('crypto', {
      subtle: { digest: () => Promise.resolve(new ArrayBuffer(32)) },
    });
    const transport = new FixtureTransport();
    let reject!: (reason: unknown) => void;
    vi.spyOn(transport, 'command').mockImplementationOnce(
      () =>
        new Promise((_resolve, failure) => {
          reject = failure;
        }),
    );
    const value = client(transport);
    await value.start();
    const command: Command = {
      command_id: '00000000-0000-4000-8000-000000000014',
      client_session_id: value.getSnapshot().handshake!.client_session_id,
      type: 'conversation.rename',
      expected_revision: '1',
      payload: { title: 'Synthetic rename' },
    };
    const pending = value.command(
      'conversation-a',
      command,
      'old-authentication',
    );
    const assertion = expect(pending).rejects.toMatchObject({
      code: 'operation_uncertain',
    });
    await flush();
    await value.reconnect();
    reject({ code: 'session_expired', status: 401 });
    await assertion;
    expect(value.getSnapshot().status).toBe('ready');
    expect(value.getSnapshot().handshake).not.toBeNull();
  });
});

describe('earlier history above the live window', () => {
  const rows = Array.from({ length: 9 }, (_, index) => ({
    id: `row-${index}`,
    message_id: `message-${index}`,
    role: index % 2 ? ('assistant' as const) : ('user' as const),
    blocks: [{ type: 'text' as const, text: `Row ${index}` }],
  }));
  class Pages extends FixtureTransport {
    hold = false;
    release: () => void = () => undefined;
    history = vi.fn(
      async (id: string, message?: string): Promise<TranscriptPage> => {
        const base = await this.getTranscript(id);
        if (!message)
          return {
            ...base,
            rows: rows.slice(6),
            previous_cursor: 'latest-previous',
            has_more: false,
            next_cursor: null,
          };
        if (this.hold)
          await new Promise<void>((resolve) => {
            this.release = resolve;
          });
        const at = rows.findIndex((row) => row.message_id === message);
        const start = Math.max(0, at - 3);
        return {
          ...base,
          rows: rows.slice(start, at + 2),
          previous_cursor: start ? `before-${start}` : null,
          has_more: true,
          next_cursor: 'later',
        };
      },
    );
  }

  it('anchors each read on the oldest shown message and prepends only older rows', async () => {
    const transport = new Pages(),
      value = client(transport);
    value.setVisible(false);
    await value.start();
    await value.selectConversation('conversation-a');
    expect(value.getSnapshot().earlierAvailable).toBe(true);
    await value.loadEarlier();
    expect(transport.history).toHaveBeenLastCalledWith(
      'conversation-a',
      'message-6',
      'latest-previous',
      expect.any(AbortSignal),
    );
    expect(value.getSnapshot().earlier.map((row) => row.id)).toEqual([
      'row-3',
      'row-4',
      'row-5',
    ]);
    expect(value.getSnapshot().earlierAvailable).toBe(true);
    await value.loadEarlier();
    expect(transport.history).toHaveBeenLastCalledWith(
      'conversation-a',
      'message-3',
      'before-3',
      expect.any(AbortSignal),
    );
    expect(value.getSnapshot().earlier.map((row) => row.id)).toEqual([
      'row-0',
      'row-1',
      'row-2',
      'row-3',
      'row-4',
      'row-5',
    ]);
    expect(value.getSnapshot().earlierAvailable).toBe(false);
    const reads = transport.history.mock.calls.length;
    await value.loadEarlier();
    expect(transport.history).toHaveBeenCalledTimes(reads);
    value.showLatest();
    expect(value.getSnapshot().earlier).toEqual([]);
    // Trimmed rows can be loaded again by scrolling up.
    expect(value.getSnapshot().earlierAvailable).toBe(true);
  });

  /** A chat whose next snapshot holds these rows, as the server's newest-rows window moves on. */
  class MovingWindow extends FixtureTransport {
    shown = rows.slice(0, 4);
    turn = 'turn-1';
    override async getTranscript(
      ...args: Parameters<FixtureTransport['getTranscript']>
    ) {
      const page = await super.getTranscript(...args);
      return { ...page, rows: this.shown, previous_cursor: null };
    }
    override async subscribe(
      ...args: Parameters<FixtureTransport['subscribe']>
    ) {
      const view = await super.subscribe(...args);
      return {
        ...view,
        snapshot: {
          ...view.snapshot,
          rows: this.shown,
          generation: {
            execution_id: this.turn,
            conversation_id: view.snapshot.conversation_id,
            generation_id: this.turn,
            pass_id: this.turn,
            segment_id: null,
            status: 'completed' as const,
            revision: '1',
            cancel_requested: false,
            quiesced: true,
            cleanup_complete: true,
            external_outcome: 'not_applicable' as const,
            approval_id: null,
            can_stop: false,
          },
        },
      };
    }
    async moveTo(from: number, to: number) {
      this.shown = rows.slice(from, to);
      this.emit({ snapshot_required: true, recovery: 'resubscribe' });
      await flush();
      await vi.advanceTimersByTimeAsync(1000);
    }
  }

  it('keeps the rows a moving live window leaves behind above it', async () => {
    vi.useFakeTimers();
    const transport = new MovingWindow(),
      value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const ids = () => [
      value.getSnapshot().earlier.map((row) => row.id),
      value.getSnapshot().projection?.rows.map((row) => row.id),
    ];
    await transport.moveTo(2, 6);
    expect(ids()).toEqual([
      ['row-0', 'row-1'],
      ['row-2', 'row-3', 'row-4', 'row-5'],
    ]);
    await transport.moveTo(3, 7);
    expect(ids()[0]).toEqual(['row-0', 'row-1', 'row-2']);
    expect(value.getSnapshot().earlierAvailable).toBe(false);
    // So far on that nothing joins up: scrolling up reads what lies between.
    await transport.moveTo(8, 9);
    expect(ids()).toEqual([[], ['row-8']]);
    expect(value.getSnapshot().earlierAvailable).toBe(true);
  });

  it.each([
    // The window holds rows again that had left it.
    ['into the rows it had left behind', [1, 5], [0, 1, 2, 3, 4]],
    // None of the rows it held, or kept above it, is in the chat any more.
    ['past every row it held', [0, 2], [0, 1]],
  ])(
    'never brings back messages taken out of the chat, nor shows one twice: back %s',
    async (_name, [from, to], left) => {
      vi.useFakeTimers();
      const transport = new MovingWindow(),
        value = client(transport);
      await value.start();
      await value.selectConversation('conversation-a');
      await flush();
      const shown = () =>
        [
          ...value.getSnapshot().earlier,
          ...(value.getSnapshot().projection?.rows ?? []),
        ].map((row) => row.id);
      await transport.moveTo(3, 7);
      expect(shown()).toEqual([0, 1, 2, 3, 4, 5, 6].map((at) => `row-${at}`));
      await transport.moveTo(from!, to!);
      expect(shown()).toEqual(left.map((at) => `row-${at}`));
    },
  );

  it("forgets a turn's live steps once another turn begins", async () => {
    vi.useFakeTimers();
    const transport = new MovingWindow(),
      value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    await transport.moveTo(0, 4);
    const at = value.getSnapshot().projection!;
    const revision = String(BigInt(at.projection_revision) + 1n);
    transport.emit({
      cursor: 'step-1',
      event: {
        ...recorded<Event>('F-P03', 'Event')[0],
        event_id: 'step-1',
        conversation_id: 'conversation-a',
        projection_revision: revision,
        source_sequence_start: revision,
        source_sequence_end: revision,
        server_epoch: at.server_epoch,
        type: 'tool.activity',
        payload: {
          state: 'tool_done',
          tool_name: 'web_search',
          tool_call_id: 'call-1',
          message_id: 'message-1',
          pass_id: 'turn-1',
          segment_id: null,
          status: 'succeeded',
        },
      },
    } as EventRecord);
    await flush();
    const steps = () =>
      value
        .getSnapshot()
        .activity.filter((record) => record.event.type === 'tool.activity');
    expect(steps()).toHaveLength(1);
    await transport.moveTo(1, 5);
    expect(steps()).toHaveLength(1);
    transport.turn = 'turn-2';
    await transport.moveTo(2, 6);
    expect(steps()).toHaveLength(0);
  });

  it('ignores a late earlier page after the selection moves and never loads in history mode', async () => {
    const transport = new Pages(),
      value = client(transport);
    value.setVisible(false);
    await value.start();
    await value.selectConversation('conversation-a');
    transport.hold = true;
    const late = value.loadEarlier();
    await flush();
    expect(value.getSnapshot().loadingEarlier).toBe(true);
    await value.selectConversation('conversation-3');
    transport.release();
    await late;
    expect(value.getSnapshot().earlier).toEqual([]);
    expect(value.getSnapshot().loadingEarlier).toBe(false);
    transport.hold = false;
    await value.selectConversation('conversation-a');
    await value.showHistory();
    const reads = transport.history.mock.calls.length;
    await value.loadEarlier();
    expect(transport.history).toHaveBeenCalledTimes(reads);
  });
});

describe('deleted conversations', () => {
  it('closes the open conversation after its deletion and stays connected', async () => {
    const transport = new FixtureTransport({ conversationCount: 3 });
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    expect(value.getSnapshot().projection).not.toBeNull();
    value.forgetConversation('conversation-a');
    await flush();
    const state = value.getSnapshot();
    expect(state.status).toBe('ready');
    expect(state.selectedConversationId).toBeNull();
    expect(state.projection).toBeNull();
    expect(state.conversations.map((row) => row.id)).not.toContain(
      'conversation-a',
    );
    // Forgetting another row only removes it from the list.
    value.forgetConversation('conversation-3');
    expect(
      value.getSnapshot().conversations.map((row) => row.id),
    ).not.toContain('conversation-3');
    expect(value.getSnapshot().status).toBe('ready');
  });

  it('treats a vanished open conversation as closed, not as a lost connection', async () => {
    class DeletedFixture extends FixtureTransport {
      gone = new Set<string>();
      override async subscribe(id: string, signal?: AbortSignal) {
        if (this.gone.has(id)) throw clientError({ code: 'not_found' });
        return super.subscribe(id, signal);
      }
    }
    const transport = new DeletedFixture({ conversationCount: 3 });
    transport.gone.add('conversation-2');
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-2');
    await flush();
    await flush();
    const state = value.getSnapshot();
    expect(state.status).toBe('ready');
    expect(state.selectedConversationId).toBeNull();
    expect(state.handshake).not.toBeNull();
  });

  it('closes an open conversation deleted in another window, not asking its gone subscription again', async () => {
    // As the server does: a deleted conversation's subscription and stream answer 404.
    class RemoteDelete extends FixtureTransport {
      gone = new Set<string>();
      delete(id: string) {
        this.deleteElsewhere(id).forEach((ended) => this.gone.add(ended));
      }
      override async *observe(
        subscription: string,
        cursor: string,
        signal: AbortSignal,
      ) {
        if (this.gone.has(subscription))
          throw clientError({ code: 'not_found' });
        yield* super.observe(subscription, cursor, signal);
        if (this.gone.has(subscription))
          throw clientError({ code: 'not_found' });
      }
    }
    const transport = new RemoteDelete({ conversationCount: 3 });
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    expect(value.getSnapshot().projection).not.toBeNull();
    transport.delete('conversation-a');
    await flush();
    await flush();
    const state = value.getSnapshot();
    expect(state.selectedConversationId).toBeNull();
    expect(state.status).toBe('ready');
    expect(state.error).toBeNull();
  });

  // Reading a conversation that is being deleted closes it; the app stays
  // connected (it went to "Connection interrupted" after a delete).
  class DeletingFixture extends FixtureTransport {
    deleting = new Set<string>();
    override async getConversation(id: string, signal?: AbortSignal) {
      if (this.deleting.has(id))
        throw clientError({ code: 'conversation_deleting' });
      return super.getConversation(id, signal);
    }
    async workspace(id: string): Promise<wire.ConversationWorkspace> {
      if (this.deleting.has(id))
        throw clientError({ code: 'conversation_deleting' });
      return null as unknown as wire.ConversationWorkspace;
    }
  }

  it('opening a conversation that is being deleted closes it and stays connected', async () => {
    const transport = new DeletingFixture({ conversationCount: 3 });
    transport.deleting.add('conversation-2');
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-2');
    await flush();
    const state = value.getSnapshot();
    expect(state.status).toBe('ready');
    expect(state.error).toBeNull();
    expect(state.selectedConversationId).toBeNull();
  });

  it('refreshing the open conversation after its deletion closes it and stays connected', async () => {
    const transport = new DeletingFixture({ conversationCount: 3 });
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    expect(value.getSnapshot().projection).not.toBeNull();
    transport.deleting.add('conversation-a');
    await value.refreshWorkspace();
    const state = value.getSnapshot();
    expect(state.status).toBe('ready');
    expect(state.error).toBeNull();
    expect(state.selectedConversationId).toBeNull();
    expect(state.handshake).not.toBeNull();
  });
});

describe('appearance handshake', () => {
  it('keeps the look the server keeps, so a browser follows it instead of handing its own over (SB2)', async () => {
    const transport = new FixtureTransport();
    const connect = transport.connect.bind(transport);
    const appearance = {
      version: 1,
      appearance: 'dark',
      accent: 'teal',
      density: 'comfortable',
      reduce_transparency: false,
    } as const;
    transport.connect = async (signal) => ({
      ...(await connect(signal)),
      appearance,
    });
    const value = client(transport);
    await value.start();
    expect(value.getSnapshot().handshake?.appearance).toEqual(appearance);
  });
});

describe('the open chat after a change to it (U21)', () => {
  /** A server that keeps revisions as Row-Bot does: any change to a chat moves it on. */
  class RevisionFixture extends FixtureTransport {
    submitted: string[] = [];
    pinGate: Promise<void> = Promise.resolve();
    row = (id: string | null) =>
      this.conversations.find((item) => item.id === id)!;
    /** Changed in another window: this one hears of it, or not. */
    change(id: string, patch: Partial<ConversationView> = {}) {
      Object.assign(this.row(id), patch, {
        revision: String(Number(this.row(id).revision) + 1),
      });
    }
    async getConversation(id: string) {
      return structuredClone(this.row(id));
    }
    async workspace(id: string): Promise<wire.ConversationWorkspace> {
      return {
        conversation_id: id,
        revision: this.row(id).revision,
      } as wire.ConversationWorkspace;
    }
    async executeConversationAction(
      id: string,
      command: wire.ConversationActionCommand,
    ): Promise<wire.ConversationActionReceipt> {
      await this.pinGate;
      if (command.expected_revision !== this.row(id).revision)
        throw { code: 'revision_conflict', status: 409 };
      if (command.type === 'conversation.pin')
        this.change(id, { pinned: true });
      return {
        command_id: command.command_id,
        action: command.type,
        status: 'completed',
      } as wire.ConversationActionReceipt;
    }
    async command(
      target: string | null,
      command: Command,
      identity: string,
    ): Promise<CommandReceipt> {
      if (command.type !== 'conversation.submit')
        return super.command(target, command, identity);
      if (command.expected_revision !== this.row(target).revision)
        throw { code: 'revision_conflict', status: 409 };
      this.submitted.push((command.payload as { text: string }).text);
      return {
        command_id: command.command_id,
        conversation_id: target!,
        status: 'accepted',
      };
    }
  }
  async function opened() {
    vi.stubGlobal('crypto', webcrypto);
    const transport = new RevisionFixture({ conversationCount: 3 });
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    // As the composer sends: after what is still saving, at the revision shown.
    const send = async (text: string) => {
      await value.controlsSettled('conversation-a');
      return value.intent(
        'conversation-a',
        'conversation.submit',
        {
          submission_id: crypto.randomUUID(),
          text,
          attachment_refs: [],
          model_selection: { provider_id: 'fixture', model_ref: 'fixture' },
        },
        value.getSnapshot().conversation!.revision,
      );
    };
    const pin = () => {
      const revision = transport.row('conversation-a').revision;
      return value.executeConversationAction(
        'conversation-a',
        {
          command_id: crypto.randomUUID(),
          type: 'conversation.pin',
          expected_revision: revision,
          payload: {
            pinned: true,
            checkpoint_revision: 'checkpoint',
            action_digest: 'a'.repeat(64),
          },
        },
        {
          conversation_id: 'conversation-a',
          action: 'conversation.pin',
          revision,
          checkpoint_revision: 'checkpoint',
          action_digest: 'a'.repeat(64),
          review_id: 'review',
        },
      );
    };
    return { transport, value, send, pin };
  }

  it('sends the next message after the person pins it', async () => {
    const { transport, send, pin } = await opened();
    await pin();
    await send('After the pin');
    expect(transport.submitted).toEqual(['After the pin']);
  });

  it('holds a message sent while the pin is still saving', async () => {
    const { transport, send, pin } = await opened();
    let saved!: () => void;
    transport.pinGate = new Promise((resolve) => (saved = resolve));
    const pinning = pin();
    const sending = send('Quick one');
    await flush();
    expect(transport.submitted).toEqual([]);
    saved();
    await Promise.all([pinning, sending]);
    expect(transport.submitted).toEqual(['Quick one']);
  });

  it('sends the next message after the person moves it to a project', async () => {
    const { transport, value, send } = await opened();
    const project = await transport.createProject!({ name: 'Garden' } as never);
    await value.moveToProject(['conversation-a'], project.id);
    await send('After the move');
    expect(transport.submitted).toEqual(['After the move']);
    expect(value.getSnapshot().conversation?.project_id).toBe(project.id);
  });

  it('follows a pin made in another window once the list is read', async () => {
    const { transport, value, send } = await opened();
    transport.change('conversation-a', { pinned: true });
    await value.loadMoreConversations(true);
    await flush();
    expect(value.getSnapshot().conversation?.pinned).toBe(true);
    await send('After their pin');
    expect(transport.submitted).toEqual(['After their pin']);
  });

  it('sends a message again by itself over a change it has not seen (U113)', async () => {
    const { transport, value, send } = await opened();
    transport.change('conversation-a', { title: 'Renamed elsewhere' });
    await send('Goes all the same');
    expect(transport.submitted).toEqual(['Goes all the same']);
    expect(value.getSnapshot().conversation?.title).toBe('Renamed elsewhere');
  });
});

describe('a message and the versions it was written at (U113)', () => {
  /** Refuses as Row-Bot does, and remembers each id it was asked under. */
  class Versions extends FixtureTransport {
    revision = '4';
    level = 'approve';
    incognito = false;
    kind: 'artifact' | 'workspace' = 'artifact';
    scope = 'here';
    design: { revision: string; available: boolean } | null = {
      revision: 'v1',
      available: true,
    };
    asked: string[] = [];
    submitted: string[] = [];
    moving = () => {};
    async getConversation(id: string) {
      const row = this.conversations.find((item) => item.id === id)!;
      return {
        ...structuredClone(row),
        revision: this.revision,
        incognito: this.incognito,
      };
    }
    async workspace(id: string): Promise<wire.ConversationWorkspace> {
      return {
        conversation_id: id,
        revision: this.revision,
        controls: { approval_mode: this.level },
        resources: this.design
          ? [
              {
                binding: {
                  binding_id: 'binding',
                  kind: this.kind,
                  resource_id: 'resource',
                  role: 'primary',
                  revision: '1',
                },
                title: 'Leaflet',
                resource_revision: this.design.revision,
                available: this.design.available,
                write_scope: this.scope,
              },
            ]
          : [],
      } as unknown as wire.ConversationWorkspace;
    }
    async command(
      target: string | null,
      command: Command,
      identity: string,
    ): Promise<CommandReceipt> {
      if (command.type !== 'conversation.submit')
        return super.command(target, command, identity);
      this.asked.push(command.command_id);
      this.moving();
      const { text, write_targets } = command.payload as {
        text: string;
        write_targets: { resource_revision: string }[];
      };
      if (command.expected_revision !== this.revision)
        throw { code: 'revision_conflict', status: 409 };
      if (!this.design) throw { code: 'resource_binding_revoked', status: 403 };
      if (!this.design.available)
        throw { code: 'resource_unavailable', status: 404 };
      if (write_targets[0].resource_revision !== this.design.revision)
        throw { code: 'resource_revision_conflict', status: 409 };
      this.submitted.push(text);
      return {
        command_id: command.command_id,
        conversation_id: target!,
        status: 'accepted',
      };
    }
  }
  async function opened(kind: Versions['kind'] = 'artifact') {
    vi.stubGlobal('crypto', webcrypto);
    const transport = new Versions({ conversationCount: 1 });
    transport.kind = kind;
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const send = () =>
      value.intent(
        'conversation-a',
        'conversation.submit',
        {
          submission_id: crypto.randomUUID(),
          text: 'Make it blue',
          attachment_refs: [],
          model_selection: { provider_id: 'fixture', model_ref: 'fixture' },
          write_targets: [
            {
              kind,
              binding_id: 'binding',
              resource_id: 'resource',
              binding_revision: '1',
              resource_revision: 'v1',
            },
          ],
        },
        '4',
      );
    return { transport, value, send };
  }
  const sentOnce = (transport: Versions) => {
    expect(transport.submitted).toEqual(['Make it blue']);
    expect(transport.asked).toHaveLength(2);
    expect(new Set(transport.asked).size).toBe(1);
  };

  it.each(['artifact', 'workspace'] as const)(
    'goes again under its own id when only its %s has a newer version',
    async (kind) => {
      const { transport, send } = await opened(kind);
      transport.design!.revision = 'v2';
      expect((await send()).status).toBe('accepted');
      sentOnce(transport);
    },
  );

  it('stays unsent when its code folder now writes somewhere else', async () => {
    const { transport, send } = await opened('workspace');
    transport.design!.revision = 'v2';
    transport.scope = 'elsewhere';
    await expect(send()).rejects.toMatchObject({
      code: 'resource_target_changed',
      message: expect.stringMatching(/^Your message wasn't sent, because/),
    });
    expect(transport.asked).toHaveLength(1);
    expect(transport.submitted).toEqual([]);
  });

  it('goes again when both the chat and its design have moved on', async () => {
    const { transport, send } = await opened();
    transport.revision = '5';
    transport.design!.revision = 'v2';
    await send();
    sentOnce(transport);
  });

  it('is tried twice at most, and then says it was not sent and why', async () => {
    const { transport, send } = await opened();
    let version = 1;
    transport.moving = () => {
      transport.design!.revision = `v${++version}`;
    };
    await expect(send()).rejects.toMatchObject({
      code: 'message_behind_resource',
      message: expect.stringMatching(/^Your message wasn't sent, because/),
    });
    expect(transport.asked).toHaveLength(2);
    expect(transport.submitted).toEqual([]);
  });

  it.each([
    ['taken out of the chat', () => null],
    ['deleted', () => ({ revision: 'v2', available: false })],
  ])('stays unsent when its design was %s', async (_how, gone) => {
    const { transport, send } = await opened();
    transport.revision = '5';
    transport.design = gone();
    await expect(send()).rejects.toMatchObject({
      code: 'message_resource_gone',
    });
    expect(transport.asked).toHaveLength(1);
    expect(transport.submitted).toEqual([]);
  });

  it.each([
    [
      'approval level',
      (transport: Versions) => {
        transport.level = 'full';
      },
    ],
    [
      'incognito',
      (transport: Versions) => {
        transport.incognito = true;
      },
    ],
  ])(
    'never goes by itself into a chat whose %s was changed elsewhere',
    async (_what, change) => {
      const { transport, value, send } = await opened();
      transport.revision = '5';
      change(transport);
      await expect(send()).rejects.toMatchObject({
        code: 'message_chat_changed',
      });
      expect(transport.asked).toHaveLength(1);
      await flush();
      // The page shows how the chat is now.
      expect(value.getSnapshot().conversation?.revision).toBe('5');
    },
  );
});

describe("a message sent right after the person's own change (U131)", () => {
  /** A Row-Bot that keeps one chat's settings and revision; its answers can be held. */
  class Held extends FixtureTransport {
    chat = {
      revision: '9',
      approval_mode: 'approve',
      profile_id: '',
      runtime_mode: 'agent',
      model: 'fixture::one',
      folder: true,
      incognito: false,
    };
    /** Agents with a level of their own. */
    strict: Record<string, string> = {};
    gate: Promise<void> = Promise.resolve();
    refusal: unknown = null;
    /** The next read of the settings answers with these, from before a change. */
    late: wire.ConversationWorkspace | null = null;
    asked: string[] = [];
    ran: { text: string; level: string; incognito: boolean; model: string }[] =
      [];
    level() {
      return this.strict[this.chat.profile_id] ?? this.chat.approval_mode;
    }
    /** Changed here or on another device. */
    change(patch: Partial<Held['chat']>) {
      Object.assign(this.chat, patch, {
        revision: String(Number(this.chat.revision) + 1),
      });
    }
    async getConversation(id: string) {
      const row = this.conversations.find((item) => item.id === id)!;
      const { revision, incognito } = this.chat;
      return { ...structuredClone(row), revision, incognito };
    }
    async workspace(id: string): Promise<wire.ConversationWorkspace> {
      const { late } = this;
      this.late = null;
      if (late) return late;
      return structuredClone({
        conversation_id: id,
        revision: this.chat.revision,
        controls: {
          approval_mode: this.level(),
          profile_id: this.chat.profile_id,
          runtime_mode: this.chat.runtime_mode,
          model_selection: {
            provider_id: 'fixture',
            model_ref: this.chat.model,
          },
        },
        resources: [],
      }) as unknown as wire.ConversationWorkspace;
    }
    async command(
      target: string | null,
      command: Command,
    ): Promise<CommandReceipt> {
      const done = (): CommandReceipt => ({
        command_id: command.command_id,
        conversation_id: target!,
        revision: this.chat.revision,
        status: 'completed',
      });
      const message = ['conversation.submit', 'conversation.steer'].includes(
        command.type,
      );
      if (message) this.asked.push(command.command_id);
      else {
        await this.gate;
        if (this.refusal) throw this.refusal;
      }
      if (command.expected_revision !== this.chat.revision)
        throw { code: 'revision_conflict', status: 409 };
      const payload = command.payload as Record<string, never>;
      if (message) {
        this.ran.push({
          text: payload.text,
          level: this.level(),
          incognito: this.chat.incognito,
          model: this.chat.model,
        });
        return { ...done(), status: 'accepted' };
      }
      if (command.type === 'conversation.controls')
        this.change({
          // As Row-Bot does: an agent's own level, sent back, isn't the person's choice.
          ...(payload.approval_mode !== this.level() && {
            approval_mode: payload.approval_mode,
          }),
          profile_id: payload.profile_id,
          runtime_mode: payload.runtime_mode,
          model: (payload.model_selection as { model_ref: string }).model_ref,
        });
      else if (command.type === 'conversation.incognito')
        this.change({ incognito: payload.incognito });
      else this.change({ folder: false });
      return done();
    }
  }
  async function opened() {
    vi.stubGlobal('crypto', webcrypto);
    const transport = new Held({ conversationCount: 1 });
    const value = client(transport);
    await value.start();
    await value.selectConversation('conversation-a');
    await flush();
    const now = () => value.getSnapshot();
    const controls = (patch: object) => {
      const { controls: current, revision } = now().workspace!;
      return value.intent(
        'conversation-a',
        'conversation.controls',
        { ...current, ...patch },
        revision,
      );
    };
    /** As the composer sends: what it waits for, then the message at the chat as it is by then. */
    const send = async (
      type: 'conversation.submit' | 'conversation.steer' = 'conversation.steer',
    ) => {
      const seen = await value.controlsSettled('conversation-a');
      return value.intent(
        'conversation-a',
        type,
        type === 'conversation.steer'
          ? {
              steering_id: crypto.randomUUID(),
              text: 'And this',
              attachment_refs: [],
            }
          : {
              submission_id: crypto.randomUUID(),
              text: 'And this',
              attachment_refs: [],
              model_selection: now().workspace!.controls!.model_selection,
            },
        now().conversation!.revision,
        undefined,
        { seen },
      );
    };
    /** Row-Bot's answers to a change wait until this is called. */
    const hold = () => {
      let answer!: () => void;
      transport.gate = new Promise((resolve) => (answer = resolve));
      return answer;
    };
    return { transport, value, controls, send, hold };
  }
  it('never puts the level shown back to one read before a change', async () => {
    const { transport, value, controls } = await opened();
    const before = await transport.workspace('conversation-a');
    await controls({ approval_mode: 'block' });
    transport.late = before;
    await value.refreshWorkspace();
    expect(value.getSnapshot().workspace!.controls!.approval_mode).toBe(
      'block',
    );
  });

  it('shows the level that holds when it changes while the chat is read or opened', async () => {
    const { transport, value } = await opened();
    const level = () => value.getSnapshot().workspace!.controls!.approval_mode;
    transport.late = await transport.workspace('conversation-a');
    transport.change({ approval_mode: 'block' });
    await value.refreshWorkspace();
    expect(level()).toBe('block');
    transport.late = await transport.workspace('conversation-a');
    transport.change({ approval_mode: 'auto' });
    await value.selectConversation('conversation-a');
    await flush();
    expect(level()).toBe('auto');
  });

  it('reads the controls of a chat that is open or not, and shows them when it is', async () => {
    const { transport, value } = await opened();
    transport.change({ approval_mode: 'block' });
    const now = await value.controlsNow('conversation-a');
    expect(now?.controls?.approval_mode).toBe('block');
    expect(value.getSnapshot().workspace!.controls!.approval_mode).toBe(
      'block',
    );
    transport.workspace = vi.fn().mockRejectedValue({ code: 'not_found' });
    expect(await value.controlsNow('conversation-b')).toBeNull();
  });

  type Opened = Awaited<ReturnType<typeof opened>>;
  const incognito = ({ value }: Opened) =>
    value.intent(
      'conversation-a',
      'conversation.incognito',
      { incognito: true },
      value.getSnapshot().conversation!.revision,
    );
  const changes: [string, (chat: Opened) => Promise<unknown>, object][] = [
    [
      'level',
      ({ controls }) => controls({ approval_mode: 'block' }),
      { level: 'block' },
    ],
    [
      'looser level',
      ({ controls }) => controls({ approval_mode: 'full' }),
      { level: 'full' },
    ],
    [
      'model',
      ({ controls }) =>
        controls({
          model_selection: {
            provider_id: 'fixture',
            model_ref: 'fixture::two',
          },
        }),
      { model: 'fixture::two' },
    ],
    ['agent', ({ controls }) => controls({ profile_id: 'writer' }), {}],
    ['mode', ({ controls }) => controls({ runtime_mode: 'chat_only' }), {}],
    [
      'thinking level',
      ({ controls }) =>
        controls({
          reasoning: {
            model_ref: 'fixture::one',
            capability_revision: 'a',
            selection: { kind: 'provider_default' },
          },
        }),
      {},
    ],
    [
      'folder',
      ({ value }) =>
        value.intent(
          'conversation-a',
          'conversation.unbind',
          { binding_id: 'binding' },
          value.getSnapshot().conversation!.revision,
        ),
      {},
    ],
    ['incognito', incognito, { incognito: true }],
  ];

  for (const type of ['conversation.steer', 'conversation.submit'] as const) {
    it.each(changes)(
      `waits for their %s, then goes once with it (${type})`,
      async (_what, change, expected) => {
        const chat = await opened();
        const answer = chat.hold();
        const changing = change(chat);
        const sending = chat.send(type);
        await flush();
        expect(chat.transport.asked).toEqual([]);
        answer();
        await Promise.all([changing, sending]);
        expect(chat.transport.ran).toEqual([
          expect.objectContaining({ text: 'And this', ...expected }),
        ]);
        // Not refused first: it carried the version their change made.
        expect(chat.transport.asked).toHaveLength(1);
      },
    );

    it.each(changes)(
      `stays unsent when their %s isn't saved, until they send it again (${type})`,
      async (_what, change) => {
        const chat = await opened();
        const answer = chat.hold();
        chat.transport.refusal = { code: 'generation_active', status: 409 };
        const changing = change(chat).catch(() => undefined);
        const sending = chat.send(type);
        sending.catch(() => undefined);
        answer();
        await changing;
        await expect(sending).rejects.toMatchObject({
          code: 'message_change_failed',
          message: expect.stringMatching(/^Your message wasn't sent, because/),
        });
        expect(chat.transport.asked).toEqual([]);
        await chat.send(type);
        expect(chat.transport.ran).toEqual([
          {
            text: 'And this',
            level: 'approve',
            incognito: false,
            model: 'fixture::one',
          },
        ]);
      },
    );
  }

  it.each([
    ['approval level', { approval_mode: 'full' }],
    ['incognito', { incognito: true }],
  ])(
    'keeps a message whose %s another device changed while it waited',
    async (_what, elsewhere) => {
      const chat = await opened();
      const answer = chat.hold();
      const changing = chat
        .controls({ runtime_mode: 'chat_only' })
        .then(() => chat.transport.change(elsewhere))
        // Read by this window before the message goes.
        .then(() => chat.value.refreshWorkspace());
      chat.value.holdSends('conversation-a', changing);
      const sending = chat.send();
      sending.catch(() => undefined);
      answer();
      await changing;
      await expect(sending).rejects.toMatchObject({
        code: 'message_chat_changed',
      });
      expect(chat.transport.ran).toEqual([]);
    },
  );

  it('keeps a message when only the version of a level changed elsewhere has been read', async () => {
    const chat = await opened();
    const { workspace } = chat.transport;
    // The settings come back as they were, the chat itself as it is.
    const old = await chat.transport.workspace('conversation-a');
    chat.transport.workspace = async () => old;
    chat.transport.change({ approval_mode: 'full' });
    await chat.value.refreshWorkspace();
    chat.transport.workspace = workspace;
    await expect(chat.send()).rejects.toMatchObject({
      code: 'message_chat_changed',
    });
    expect(chat.transport.ran).toEqual([]);
  });

  it('goes under the stricter level of the agent they chose, never under a looser one', async () => {
    const chat = await opened();
    chat.transport.strict = { careful: 'block' };
    let changing = chat.controls({ profile_id: 'careful' });
    await Promise.all([changing, chat.send()]);
    expect(chat.transport.ran.map(({ level }) => level)).toEqual(['block']);
    changing = chat.controls({ profile_id: '' });
    const sending = chat.send();
    sending.catch(() => undefined);
    await changing;
    // Block was what they saw; without that agent the chat is on Ask.
    await expect(sending).rejects.toMatchObject({
      code: 'message_chat_changed',
    });
    expect(chat.transport.ran).toHaveLength(1);
  });

  it('goes with their change though the read after it was from before', async () => {
    const chat = await opened();
    chat.transport.late = await chat.transport.workspace('conversation-a');
    const changing = chat.controls({ approval_mode: 'block' });
    await Promise.all([changing, chat.send()]);
    expect(chat.transport.ran.map(({ level }) => level)).toEqual(['block']);
  });

  it('waits for a control that has to try its change again', async () => {
    const chat = await opened();
    chat.transport.change({});
    const block = () => chat.controls({ approval_mode: 'block' });
    // As the composer's controls save: after any earlier choice, and once more on what the chat is by then.
    const saved = Promise.resolve().then(() =>
      block().catch(async () => {
        await chat.value.refreshWorkspace();
        return block();
      }),
    );
    chat.value.changing('conversation-a', 'conversation.controls', saved, {
      approval_mode: 'block',
    });
    await Promise.all([saved, chat.send()]);
    expect(chat.transport.ran.map(({ level }) => level)).toEqual(['block']);
  });

  it("doesn't wait for a change made after it was sent", async () => {
    const chat = await opened();
    const answer = chat.hold();
    const sending = chat.send();
    const changing = chat.controls({ approval_mode: 'full' });
    await sending;
    expect(chat.transport.ran.map(({ level }) => level)).toEqual(['approve']);
    answer();
    await changing;
  });
});
