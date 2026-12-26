import { afterEach, expect, it, vi } from 'vitest';
import {
  handshake,
  placeRead,
  readPlacesChanged,
  getSkillOffers,
  getAttention,
  type ReadPlace,
  listConversations,
  getConversation,
  getConversationLinks,
  openConversation,
  getAnswerState,
  getApproval,
  getBuddy,
  getBuddyPack,
  getBuddyPacks,
  getGlobalBuddy,
  getGlobalBuddyPack,
  getDelivery,
  getGuidePage,
  getOutputs,
  getPage,
  getIntegrationDetail,
  getRowBotSandboxes,
  getScheduledPosts,
  getVideoEdits,
  getArtifactLifecycle,
  getDesignReview,
  queryComposer,
  saveDraft,
  sendConversationCommand,
  cancelUpload,
  cancelSubscriptionProbe,
  reviewMcpRuntime,
  readNativeTerminal,
  readVideoSceneFrame,
  writeNativeTerminal,
  readClaudeSignIn,
  writeClaudeSignIn,
  getProfiles,
  sendBrowserInput,
  type ConversationRenameCommand,
  type SessionProof,
} from '../../../contracts/client-platform/v1/typescript/client';
import { FixtureTransport } from './fixtures';

function mutationFixture() {
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const fetcher = vi.fn(
    async (
      url: string,
      init: RequestInit,
    ): Promise<{ ok: boolean; json: () => Promise<unknown> }> => {
      const body = init.body ? JSON.parse(String(init.body)) : {};
      return {
        ok: true,
        json: async () =>
          url.endsWith('/draft')
            ? {
                conversation_id: 'conversation-a',
                revision: '1',
                text: body.text,
                attachments: [],
              }
            : init.method === 'DELETE'
              ? { cancelled: true }
              : { command_id: body.command_id, status: 'accepted' },
      };
    },
  );
  vi.stubGlobal('fetch', fetcher);
  const command = (): ConversationRenameCommand => ({
    command_id: crypto.randomUUID(),
    client_session_id: proof.client_session_id,
    expected_revision: '1',
    type: 'conversation.rename',
    payload: { title: 'Captured title' },
  });
  return { proof, fetcher, command };
}

it('cancels the exact subscription probe immediately while ordinary writes wait', async () => {
  vi.useFakeTimers();
  const { proof, fetcher } = mutationFixture();
  await Promise.all(
    Array.from({ length: 8 }, () =>
      saveDraft('', proof, 'conversation-a', {
        expected_revision: '1',
        text: '',
        attachment_refs: [],
      }),
    ),
  );
  const waiting = saveDraft('', proof, 'conversation-a', {
    expected_revision: '1',
    text: 'waiting',
    attachment_refs: [],
  });
  const id = crypto.randomUUID();
  fetcher.mockImplementationOnce(async () => ({
    ok: true,
    json: async () => ({
      command_id: id,
      provider_id: 'codex',
      state: 'draining',
      quiescent: false,
      result: null,
    }),
  }));
  const cancelled = await cancelSubscriptionProbe('', proof, id);
  expect(cancelled.quiescent).toBe(false);
  expect(fetcher).toHaveBeenCalledTimes(9);
  expect(fetcher.mock.calls[8][0]).toContain(`/probes/${id}/cancel`);
  await vi.advanceTimersByTimeAsync(999);
  expect(fetcher).toHaveBeenCalledTimes(9);
  await vi.advanceTimersByTimeAsync(1);
  await waiting;
  expect(fetcher).toHaveBeenCalledTimes(10);
  expect(vi.getTimerCount()).toBe(0);
});

it('shares one bounded mutation budget across autosaves and commands while Stop, approval and cancel remain immediate', async () => {
  vi.useFakeTimers();
  const { proof, fetcher, command } = mutationFixture();
  const pending = Array.from({ length: 12 }, (_, index) =>
    index % 2
      ? sendConversationCommand(
          '',
          'conversation-a',
          command(),
          proof,
          crypto.randomUUID(),
        )
      : saveDraft('', proof, 'conversation-a', {
          expected_revision: '1',
          text: String(index),
          attachment_refs: [],
        }),
  );
  const settled = Promise.all(pending);
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(fetcher).toHaveBeenCalledTimes(8);
  await sendConversationCommand(
    '',
    'conversation-a',
    { ...command(), type: 'conversation.stop', payload: {} },
    proof,
    crypto.randomUUID(),
  );
  await sendConversationCommand(
    '',
    'approval-a',
    {
      ...command(),
      type: 'approval.resolve',
      payload: { decision: 'approve', nonce: 'n'.repeat(32) },
    },
    proof,
    crypto.randomUUID(),
  );
  await cancelUpload('', proof, 'upload-a');
  expect(fetcher).toHaveBeenCalledTimes(11);
  await vi.advanceTimersByTimeAsync(999);
  expect(fetcher).toHaveBeenCalledTimes(11);
  await vi.advanceTimersByTimeAsync(3001);
  await settled;
  expect(fetcher).toHaveBeenCalledTimes(15);
  expect(vi.getTimerCount()).toBe(0);
});

it('sends typed terminal keys and the reads that echo them on their own budget (B248)', async () => {
  vi.useFakeTimers();
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.endsWith('/input')
        ? { ok: true }
        : url.includes('/native/terminals/')
          ? {
              cursor: 0,
              latest: 0,
              truncated: false,
              frames: [],
              status: 'running',
            }
          : {
              conversation_id: 'conversation-a',
              revision: '1',
              text: '',
              attachments: [],
            },
  }));
  vi.stubGlobal('fetch', fetcher);
  // Sixty keys, each followed by a read of its echo, go out at once.
  const typed = Promise.all(
    Array.from({ length: 60 }, (_, index) =>
      Promise.all([
        writeNativeTerminal('', proof, 'terminal-a', { data: String(index) }),
        readNativeTerminal('', proof, 'terminal-a', index),
      ]),
    ),
  );
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(fetcher).toHaveBeenCalledTimes(120);
  await typed;
  // Drafts and commands keep their whole budget.
  await Promise.all(
    Array.from({ length: 8 }, () =>
      saveDraft('', proof, 'conversation-a', {
        expected_revision: '1',
        text: '',
        attachment_refs: [],
      }),
    ),
  );
  expect(fetcher).toHaveBeenCalledTimes(128);
  expect(vi.getTimerCount()).toBe(0);
});

it('sends the keys typed in Claude’s sign-in, and the reads that echo them, on the terminal’s budget', async () => {
  vi.useFakeTimers();
  const { proof, command } = mutationFixture();
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.endsWith('/input')
        ? { ok: true }
        : url.includes('/claude-plan/sign-in/')
          ? {
              cursor: 0,
              latest: 0,
              truncated: false,
              frames: [],
              status: 'running',
              progress: 'waiting',
            }
          : { command_id: crypto.randomUUID(), status: 'accepted' },
  }));
  vi.stubGlobal('fetch', fetcher);
  // Forty keys, each followed by a read of its echo, go out at once.
  const typed = Promise.allSettled(
    Array.from({ length: 40 }, (_, index) =>
      Promise.allSettled([
        writeClaudeSignIn('', proof, 'sign-in-a', { data: String(index) }),
        readClaudeSignIn('', proof, 'sign-in-a', index),
      ]),
    ),
  );
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(fetcher).toHaveBeenCalledTimes(80);
  await typed;
  // Commands and background reads keep their whole budgets.
  void Promise.allSettled([
    ...Array.from({ length: 8 }, () =>
      sendConversationCommand('', 'conversation-a', command(), proof, 'key'),
    ),
    ...Array.from({ length: 20 }, () => listConversations('', proof)),
  ]);
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(fetcher).toHaveBeenCalledTimes(108);
  expect(vi.getTimerCount()).toBe(0);
});

it('never sends more views than the server lets through, whichever screens ask for them', async () => {
  // The Video panel, tried again and again: its reads, the outputs and the profiles are all views on the
  // server (60, and 4 a second). The profiles used to go out as background reads on top of the rest (429).
  vi.useFakeTimers();
  let tokens = 60;
  let at = performance.now();
  const refused: string[] = [];
  const fetcher = vi.fn(async (url: string) => {
    const now = performance.now();
    tokens = Math.min(60, tokens + ((now - at) * 4) / 1000);
    at = now;
    if (tokens < 1) refused.push(url);
    else tokens--;
    return { ok: true, json: async () => ({}) };
  });
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const reads = Promise.allSettled(
    Array.from({ length: 20 }, () => [
      getOutputs('', proof),
      getVideoEdits('', proof),
      getOutputs('', proof),
      getProfiles('', proof),
    ]).flat(),
  );
  await vi.runAllTimersAsync();
  await reads;
  expect(fetcher).toHaveBeenCalledTimes(80);
  expect(refused).toEqual([]);
  expect(vi.getTimerCount()).toBe(0);
});

it('loads a sent-files card at once while background reads wait', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async () => ({
    ok: false,
    json: async () => ({
      type: 'urn:row-bot:error:not_found',
      title: 'not found',
      status: 404,
      code: 'not_found',
      request_id: crypto.randomUUID(),
      retryable: false,
      recovery: 'none',
    }),
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  const queries = Promise.allSettled(
    Array.from({ length: 25 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  await getDelivery('', proof, 'delivery-a').catch(() => undefined);
  expect(fetcher).toHaveBeenCalledTimes(21);
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('sends the person’s keys in the Browser pane at typing speed, keeping the write budget', async () => {
  vi.useFakeTimers();
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.endsWith('/browser/input')
        ? { status: 'ok', copied: '' }
        : {
            conversation_id: 'conversation-a',
            revision: '1',
            text: '',
            attachments: [],
          },
  }));
  vi.stubGlobal('fetch', fetcher);
  // Forty keystrokes (a pasted-by-hand sign-in code) go out at once.
  const typed = Promise.all(
    Array.from({ length: 40 }, (_, index) =>
      sendBrowserInput('', proof, 'conversation-a', {
        events: [{ type: 'key', action: 'down', key: String(index % 10) }],
      }),
    ),
  );
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(fetcher).toHaveBeenCalledTimes(40);
  await typed;
  // Drafts and commands keep their whole budget.
  await Promise.all(
    Array.from({ length: 8 }, () =>
      saveDraft('', proof, 'conversation-a', {
        expected_revision: '1',
        text: '',
        attachment_refs: [],
      }),
    ),
  );
  expect(fetcher).toHaveBeenCalledTimes(48);
  expect(vi.getTimerCount()).toBe(0);
});

it('keeps reviewed MCP disconnect immediate while ordinary writes are queued', async () => {
  vi.useFakeTimers();
  const { proof, fetcher } = mutationFixture();
  const draft = () =>
    saveDraft('', proof, 'conversation-a', {
      expected_revision: '1',
      text: '',
      attachment_refs: [],
    });
  await Promise.all(Array.from({ length: 8 }, draft));
  const queued = draft();
  const intent = {
    resource_revision: 'a'.repeat(64),
    server_id: 'b'.repeat(64),
    operation: 'disconnect' as const,
    expected_runtime_id: crypto.randomUUID(),
  };
  fetcher.mockImplementationOnce(async () => ({
    ok: true,
    json: async () => ({
      resource_revision: intent.resource_revision,
      server_id: intent.server_id,
      operation: intent.operation,
      runtime_id: intent.expected_runtime_id,
      action_digest: 'c'.repeat(64),
      nonce: 'n'.repeat(32),
    }),
  }));
  const reviewed = await reviewMcpRuntime('', proof, intent);
  const commandId = crypto.randomUUID();
  await sendConversationCommand(
    '',
    null,
    {
      command_id: commandId,
      client_session_id: proof.client_session_id,
      expected_revision: '0',
      type: 'mcp.runtime.control',
      payload: { ...intent, nonce: reviewed.nonce },
    },
    proof,
    commandId,
  );
  expect(fetcher).toHaveBeenCalledTimes(10);
  await vi.advanceTimersByTimeAsync(999);
  expect(fetcher).toHaveBeenCalledTimes(10);
  await vi.advanceTimersByTimeAsync(1);
  await queued;
  expect(fetcher).toHaveBeenCalledTimes(11);
  expect(vi.getTimerCount()).toBe(0);
});

it('captures mutation bytes before waiting and cancels queued writes without replay', async () => {
  vi.useFakeTimers();
  const { proof, fetcher, command } = mutationFixture();
  await Promise.all(
    Array.from({ length: 8 }, () =>
      saveDraft('', proof, 'conversation-a', {
        expected_revision: '1',
        text: '',
        attachment_refs: [],
      }),
    ),
  );
  const captured = command();
  const waiting = sendConversationCommand(
    '',
    'conversation-a',
    captured,
    proof,
    crypto.randomUUID(),
  );
  captured.payload.title = 'Later edit must not replace captured intent';
  const abort = new AbortController();
  const cancelled = sendConversationCommand(
    '',
    'conversation-a',
    command(),
    proof,
    crypto.randomUUID(),
    abort.signal,
  );
  const cancellation = expect(cancelled).rejects.toMatchObject({
    name: 'AbortError',
  });
  abort.abort();
  await vi.advanceTimersByTimeAsync(1000);
  await waiting;
  await cancellation;
  expect(fetcher).toHaveBeenCalledTimes(9);
  expect(
    JSON.parse(String(fetcher.mock.calls.at(-1)![1].body)).payload.title,
  ).toBe('Captured title');
  expect(vi.getTimerCount()).toBe(0);
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});
it('paces legitimate continuation below the server query budget and cancels waiting work', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async () => ({
    ok: true,
    json: async () => ({ items: [], has_more: false, next_cursor: null }),
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  const requests = Array.from({ length: 25 }, (_, i) =>
    listConversations(
      '',
      proof,
      50,
      String(i),
      i === 24 ? abort.signal : undefined,
    ),
  );
  const results = Promise.allSettled(requests);
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(fetcher).toHaveBeenCalledTimes(20);
  abort.abort();
  await vi.advanceTimersByTimeAsync(2000);
  const settled = await results;
  expect(fetcher).toHaveBeenCalledTimes(24);
  expect(
    settled.filter((result) => result.status === 'fulfilled'),
  ).toHaveLength(24);
  expect(settled[24]).toMatchObject({
    status: 'rejected',
    reason: { name: 'AbortError' },
  });
  expect(vi.getTimerCount()).toBe(0);
});

it('keeps a conversation view responsive while library continuation waits', async () => {
  vi.useFakeTimers();
  const conversation = await new FixtureTransport().getConversation(
    'conversation-a',
  );
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.endsWith('/conversation-a')
        ? conversation
        : { items: [], has_more: false, next_cursor: null },
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  const queries = Promise.allSettled(
    Array.from({ length: 25 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  const view = await getConversation('', proof, 'conversation-a');
  expect(view.id).toBe('conversation-a');
  expect(fetcher).toHaveBeenCalledTimes(21);
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('follows a running video edit every second while background reads wait', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.includes('/video-edits')
        ? { items: [], running: 0 }
        : { items: [], has_more: false, next_cursor: null },
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  // Far more background reads than the query budget lets through meanwhile.
  const queries = Promise.allSettled(
    Array.from({ length: 60 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(fetcher).toHaveBeenCalledTimes(20);
  // The card reads its edit once a second for ten seconds; none waits.
  for (let second = 0; second < 10; second++) {
    const read = getVideoEdits('', proof, 'conversation-a');
    for (let i = 0; i < 10; i++) await Promise.resolve();
    expect(
      fetcher.mock.calls.filter(([url]) =>
        String(url).startsWith('/api/v1/video-edits'),
      ),
    ).toHaveLength(second + 1);
    await read.catch(() => undefined);
    await vi.advanceTimersByTimeAsync(1000);
  }
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('reads a sandbox card at once, and while it starts, while background reads wait', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (url: string) => ({
    ok: Boolean(url),
    json: async () => ({ items: [], has_more: false, next_cursor: null }),
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  // A busy chat page's reads: far more than the query budget lets through meanwhile.
  const queries = Promise.allSettled(
    Array.from({ length: 60 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(fetcher).toHaveBeenCalledTimes(20);
  // The card's first read, then one every 1.5 s while the sandbox starts: none waits.
  for (let read = 0; read < 8; read++) {
    const pending = getRowBotSandboxes('', proof);
    for (let i = 0; i < 10; i++) await Promise.resolve();
    expect(
      fetcher.mock.calls.filter(([url]) =>
        String(url).startsWith('/api/v1/row-bot-sandboxes'),
      ),
    ).toHaveLength(read + 1);
    await pending.catch(() => undefined);
    await vi.advanceTimersByTimeAsync(1500);
  }
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('reads an app’s card at once, and while it connects, while background reads wait', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (url: string) => ({
    ok: Boolean(url),
    json: async () => ({ items: [], has_more: false, next_cursor: null }),
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  // A live chat's reads: far more than the query budget lets through meanwhile.
  const queries = Promise.allSettled(
    Array.from({ length: 60 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(fetcher).toHaveBeenCalledTimes(20);
  for (let read = 0; read < 6; read++) {
    const pending = getIntegrationDetail('', proof, { item_id: 'mcp:abc' });
    for (let i = 0; i < 10; i++) await Promise.resolve();
    expect(
      fetcher.mock.calls.filter(([url]) =>
        String(url).startsWith('/api/v1/integrations/detail?'),
      ),
    ).toHaveLength(read + 1);
    await pending.catch(() => undefined);
    await vi.advanceTimersByTimeAsync(2000);
  }
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('paces a screen’s pictures in their own lane, as the server counts them, never ahead of a card’s read', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    blob: async () => new Blob(['jpeg']),
    json: async () =>
      url.includes('/video-projects/')
        ? { items: [] }
        : { items: [], has_more: false, next_cursor: null },
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const sent = (part: string) =>
    fetcher.mock.calls.filter(([url]) => String(url).includes(part)).length;
  const abort = new AbortController();
  // A long storyboard's frames: more than the media lane lets through at once.
  const frames = Promise.allSettled(
    Array.from({ length: 130 }, (_, index) =>
      readVideoSceneFrame(
        '',
        proof,
        'vid-00000001',
        `s${index}`,
        1,
        abort.signal,
      ),
    ),
  );
  for (let i = 0; i < 10; i++) await Promise.resolve();
  // The server's media budget answers what the client lets through: the rest wait their turn.
  expect(sent('/frame')).toBe(100);
  // The card's own read is not behind them.
  const card = getVideoEdits('', proof, 'conversation-a');
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(sent('/video-edits')).toBe(1);
  await card.catch(() => undefined);
  await vi.advanceTimersByTimeAsync(1000);
  expect(sent('/frame')).toBe(120);
  await vi.advanceTimersByTimeAsync(1000);
  expect(sent('/frame')).toBe(130);
  abort.abort();
  await vi.runAllTimersAsync();
  await frames;
  expect(vi.getTimerCount()).toBe(0);
});

it('loads a new approval card at once while the reads a reply sets off wait', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.includes('/approvals/')
        ? {
            id: 'approval-b',
            status: 'pending',
            revision: '0',
            policy_revision: '1',
            nonce: 'synthetic'.repeat(4),
          }
        : { items: [], has_more: false, next_cursor: null },
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  const queries = Promise.allSettled(
    Array.from({ length: 25 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  const approval = await getApproval('', proof, 'approval-b');
  expect(approval.id).toBe('approval-b');
  expect(fetcher).toHaveBeenCalledTimes(21);
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('reads a proposed conversation’s card at once while the reads a reply sets off wait (5.3.1 C)', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.endsWith('/links')
        ? {
            schema_version: 1,
            items: [
              {
                link_id: 'a'.repeat(32),
                title: 'Make the demo video',
                conversation_id: null,
                state: 'proposed',
                proposed: true,
                started: false,
                mode: 'fresh',
              },
            ],
          }
        : { items: [], has_more: false, next_cursor: null },
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  // The query budget is spent: a 25-page library read waits for tokens.
  const queries = Promise.allSettled(
    Array.from({ length: 25 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  // The card offers Start and Not now only once it has its state: that read never waits.
  const page = await getConversationLinks('', proof, 'conversation-a');
  expect(page.items[0].state).toBe('proposed');
  expect(fetcher).toHaveBeenCalledTimes(21);
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('reads a reply’s ticks at once while the reads a reply sets off wait (F3)', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.endsWith('/answer-state')
        ? {
            conversation_id: 'conversation-a',
            revision: 'r1',
            ticks: {},
            choices: {},
          }
        : { items: [], has_more: false, next_cursor: null },
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  // The query budget is spent: a 25-page library read waits for tokens.
  const queries = Promise.allSettled(
    Array.from({ length: 25 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  // Before a tick is saved its chat's state is read: that read never waits.
  const state = await getAnswerState('', proof, 'conversation-a');
  expect(state.revision).toBe('r1');
  expect(fetcher).toHaveBeenCalledTimes(21);
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('serves a read that waited before a newer one, even when its timer runs late', async () => {
  vi.useFakeTimers();
  // The page's clock, moved by hand: a busy page runs a waiting read's timer
  // late, and a fresh read can arrive in that gap.
  let now = 0;
  vi.spyOn(performance, 'now').mockImplementation(() => now);
  const order: string[] = [];
  const fetcher = vi.fn(async (url: string) => {
    order.push(url.includes('cursor=waited') ? 'waited' : 'newer');
    return {
      ok: true,
      json: async () => ({ items: [], has_more: false, next_cursor: null }),
    };
  });
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  // The query budget is spent by 20 library reads.
  await Promise.all(
    Array.from({ length: 20 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  // A library page waits for the next token...
  const waited = listConversations('', proof, 50, 'waited', abort.signal);
  await vi.advanceTimersByTimeAsync(0);
  // ...which comes, but its timer hasn't run yet when a newer read arrives.
  now += 600;
  const later = Promise.allSettled([
    listConversations('', proof, 50, undefined, abort.signal),
  ]);
  await vi.advanceTimersByTimeAsync(0);
  expect(order.slice(20)).toEqual([]);
  await vi.advanceTimersByTimeAsync(600);
  await waited;
  // The token went to the read that was waiting first.
  expect(order[20]).toBe('waited');
  abort.abort();
  await vi.runAllTimersAsync();
  await later;
  expect(vi.getTimerCount()).toBe(0);
});

it('reads a page card’s page at once while background reads wait (N5)', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.includes('/pages/')
        ? {
            page_id: 'page-1234abcd',
            conversation_id: 'conversation-a',
            conversation_title: 'Beta',
            title: 'Sales by week',
            version: 1,
            libraries: [],
            created_at: '2026-11-15T10:00:00Z',
            updated_at: '2026-11-15T10:00:00Z',
            state_revision: 0,
            pending: 0,
            decisions: [],
          }
        : { items: [], has_more: false, next_cursor: null },
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  const queries = Promise.allSettled(
    Array.from({ length: 25 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  const view = await getPage('', proof, 'page-1234abcd');
  expect(view.title).toBe('Sales by week');
  expect(fetcher).toHaveBeenCalledTimes(21);
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('reads the sidebar Buddy’s status and look at once while background reads wait (R9)', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (_url: string) => ({
    ok: true,
    json: async () => ({ items: [], has_more: false, next_cursor: null }),
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  // A screen's worth of reads uses up the background budget first.
  const queries = Promise.allSettled(
    Array.from({ length: 25 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  await Promise.allSettled([
    getBuddy('', proof, 'conversation-a'),
    getBuddyPacks('', proof, 'conversation-a'),
    getBuddyPack('', proof, 'conversation-a', 'tile'),
    getGlobalBuddy('', proof),
    getGlobalBuddyPack('', proof, 'tile'),
  ]);
  const buddy = fetcher.mock.calls
    .map(([url]) => String(url))
    .filter((url) => url.includes('/buddy'));
  expect(buddy).toHaveLength(5);
  // Only the first 20 background reads went; the rest still wait their turn.
  expect(fetcher).toHaveBeenCalledTimes(25);
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('reads Home’s scheduled posts at once while background reads wait (G3)', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.includes('scheduled-posts')
        ? { schema_version: 1, items: [] }
        : { items: [], has_more: false, next_cursor: null },
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  const queries = Promise.allSettled(
    Array.from({ length: 25 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  const posts = await getScheduledPosts('', proof);
  expect(posts.items).toEqual([]);
  expect(fetcher).toHaveBeenCalledTimes(21);
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('opens a cited guide at once while background reads wait', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (url: string) => ({
    ok: true,
    json: async () =>
      url.includes('/guides/page')
        ? {
            schema_version: 1,
            route: '/docs/settings/preferences',
            title: 'Settings: Preferences',
            description: '',
            markdown: '## Overnight Tidy-Up\n\nWhen the Dream Cycle runs.',
            web_url: 'https://row-bot.ai/docs/settings/preferences',
            sections: [
              { anchor: 'overnight-tidy-up', heading: 'Overnight Tidy-Up' },
            ],
          }
        : { items: [], has_more: false, next_cursor: null },
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const abort = new AbortController();
  const queries = Promise.allSettled(
    Array.from({ length: 25 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  const page = await getGuidePage('', proof, '/docs/settings/preferences');
  expect(page.sections[0]?.anchor).toBe('overnight-tidy-up');
  expect(fetcher).toHaveBeenCalledTimes(21);
  abort.abort();
  await vi.runAllTimersAsync();
  await queries;
  expect(vi.getTimerCount()).toBe(0);
});

it('paces the composer\u2019s state, a chat\u2019s Outputs and a design panel\u2019s reads as views, as the server counts them', async () => {
  vi.useFakeTimers();
  const { proof, fetcher } = mutationFixture();
  // The mutation lane is full: eight autosaves, the ninth waits.
  const saves = Promise.all(
    Array.from({ length: 9 }, (_, index) =>
      saveDraft('', proof, 'conversation-a', {
        expected_revision: '1',
        text: String(index),
        attachment_refs: [],
      }),
    ),
  );
  // The query lane is full too: twenty reads, the rest wait.
  const abort = new AbortController();
  const queries = Promise.allSettled(
    Array.from({ length: 25 }, () =>
      listConversations('', proof, 50, undefined, abort.signal),
    ),
  );
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(fetcher).toHaveBeenCalledTimes(28);
  const reads = [
    queryComposer('', proof, 'conversation-a', { draft: '' }),
    getOutputs('', proof, { conversation_id: 'conversation-a' }),
    getArtifactLifecycle('', proof, 'conversation-a', 'binding-a', 'r1'),
    getDesignReview('', proof, 'conversation-a', 'binding-a', {
      page_id: 'page-a',
      scope: 'page',
    }),
  ].map((read) => read.catch(() => undefined));
  for (let i = 0; i < 10; i++) await Promise.resolve();
  // None of them waited behind the commands or the background reads.
  expect(fetcher).toHaveBeenCalledTimes(32);
  expect(
    fetcher.mock.calls
      .slice(28)
      .map(([url]) => new URL(url, 'http://local').pathname),
  ).toEqual([
    '/api/v1/conversations/conversation-a/composer/query',
    '/api/v1/outputs',
    '/api/v1/conversations/conversation-a/artifacts/binding-a/lifecycle',
    '/api/v1/conversations/conversation-a/artifacts/binding-a/design-review',
  ]);
  abort.abort();
  await vi.runAllTimersAsync();
  await Promise.all([saves, queries, ...reads]);
  expect(vi.getTimerCount()).toBe(0);
});

it('a page that reconnects goes on from what its session already asked for', async () => {
  vi.useFakeTimers();
  const { proof, fetcher } = mutationFixture();
  const abort = new AbortController();
  const read = (session: SessionProof, count: number) =>
    Promise.allSettled(
      Array.from({ length: count }, () =>
        listConversations('', session, 50, undefined, abort.signal),
      ),
    );
  await read(proof, 20);
  expect(fetcher).toHaveBeenCalledTimes(20);
  // Signed in again: the same session on the server, with a new proof.
  const again = read({ ...proof, csrf_token: 'renewed'.repeat(8) }, 20);
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(fetcher).toHaveBeenCalledTimes(20);
  await vi.advanceTimersByTimeAsync(1000);
  expect(fetcher).toHaveBeenCalledTimes(22);
  // Another session has its own allowance.
  await read({ ...proof, client_session_id: crypto.randomUUID() }, 1);
  expect(fetcher).toHaveBeenCalledTimes(23);
  abort.abort();
  await vi.runAllTimersAsync();
  await again;
  expect(vi.getTimerCount()).toBe(0);
});

it('a sign-in never waits, and the reads after it make room for it', async () => {
  vi.useFakeTimers();
  const view = await new FixtureTransport().connect();
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: view.csrf_token,
  };
  const { fetcher } = mutationFixture();
  const answer = fetcher.getMockImplementation()!;
  fetcher.mockImplementation(async (url, init) =>
    url.endsWith('/handshake')
      ? {
          ok: true,
          json: async () => ({
            ...view,
            client_session_id: proof.client_session_id,
          }),
        }
      : answer(url, init),
  );
  const abort = new AbortController();
  const read = (count: number) =>
    Promise.allSettled(
      Array.from({ length: count }, () =>
        listConversations('', proof, 50, undefined, abort.signal),
      ),
    );
  await read(20);
  await handshake('', {
    protocol_major: 1,
    minimum_minor: 0,
    maximum_minor: 0,
    client_build: 'row-bot-client-v2',
    presentation_features: [],
    client_session_id: proof.client_session_id,
  });
  expect(fetcher).toHaveBeenCalledTimes(21);
  const next = read(4);
  await vi.advanceTimersByTimeAsync(1000);
  // Two a second, one of them already spent on the sign-in.
  expect(fetcher).toHaveBeenCalledTimes(22);
  abort.abort();
  await vi.runAllTimersAsync();
  await next;
  expect(vi.getTimerCount()).toBe(0);
});

it('opens the chat the person picked before its panels’ reads, and a burst of opens still can’t pass the server’s view budget', async () => {
  vi.useFakeTimers();
  const fetcher = vi.fn(async (_url: string) => ({
    ok: true,
    json: async () => ({}),
  }));
  vi.stubGlobal('fetch', fetcher);
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const sent = (part: string) =>
    fetcher.mock.calls.filter(([url]) => String(url).includes(part)).length;
  const abort = new AbortController();
  // A run of quick switches has used the view lane up, and the panels’ reads are queued.
  const panels = Promise.allSettled(
    Array.from({ length: 60 }, () =>
      getConversationLinks('', proof, 'chat-a', abort.signal),
    ),
  );
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(sent('/links')).toBe(50);
  // The chat the person picks is read at once, ahead of them.
  const opens = Array.from({ length: 6 }, (_, n) =>
    openConversation('', proof, `chat-${n}`, abort.signal).catch(
      () => undefined,
    ),
  );
  for (let i = 0; i < 10; i++) await Promise.resolve();
  expect(sent('/open')).toBe(5);
  expect(sent('/links')).toBe(50);
  // Five over the lane’s 50 stays under the server’s 60: the sixth waits for a token to come back,
  // and the panels’ reads until the lane has room again.
  await vi.advanceTimersByTimeAsync(200);
  expect(sent('/open')).toBe(5);
  await vi.advanceTimersByTimeAsync(100);
  expect(sent('/open')).toBe(6);
  await vi.advanceTimersByTimeAsync(1000);
  expect(sent('/links')).toBe(50);
  abort.abort();
  await vi.runAllTimersAsync();
  await Promise.all([panels, ...opens]);
  expect(vi.getTimerCount()).toBe(0);
});

function readFixture() {
  const proof: SessionProof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const sent: string[] = [];
  vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
    // Not what an earlier test left waiting.
    if (JSON.stringify(init.headers).includes(proof.client_session_id))
      sent.push(`${init.method} ${url.replace('/api/v1', '')}`);
    return new Promise(() => undefined);
  });
  /** 20 answered at once, then as many as asked for wait in the line. */
  const fill = async (waiting: number) => {
    for (let i = 0; i < 20 + waiting; i++)
      void getAttention('', proof).catch(() => undefined);
    await vi.advanceTimersByTimeAsync(0);
    sent.length = 0;
  };
  return { proof, sent, fill };
}
const placed = (place: () => ReadPlace) => {
  const abort = new AbortController();
  placeRead(abort.signal, place);
  return abort;
};

it('sends what the screen on show needs before 30 background reads that were waiting', async () => {
  vi.useFakeTimers();
  const { proof, sent, fill } = readFixture();
  await fill(30);
  const { signal } = placed(() => 'first');
  void listConversations('', proof, 200, undefined, signal).catch(() => {});
  await vi.advanceTimersByTimeAsync(0);
  expect(sent).toEqual(['GET /conversations?limit=200']);

  // Screens opened over and over stay under the server's 30: then they take turns too.
  for (let i = 0; i < 20; i++)
    void listConversations('', proof, 200, undefined, signal).catch(() => {});
  await vi.advanceTimersByTimeAsync(0);
  expect(sent.length).toBeLessThanOrEqual(6);
});

it('holds a read whose screen was left, at no cost to the others, until that screen shows again', async () => {
  vi.useFakeTimers();
  const { proof, sent, fill } = readFixture();
  await fill(0);
  let onShow = true;
  const { signal } = placed(() => (onShow ? 'turn' : 'later'));
  void getSkillOffers('', proof, 'chat-a', signal).catch(() => {});
  void listConversations('', proof, 50).catch(() => {});
  onShow = false;
  readPlacesChanged();
  // The next free place goes to the read behind it, and the held one is never sent.
  await vi.advanceTimersByTimeAsync(600);
  expect(sent).toEqual(['GET /conversations?limit=50']);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(sent).toHaveLength(1);

  onShow = true;
  readPlacesChanged();
  await vi.advanceTimersByTimeAsync(0);
  expect(sent[1]).toBe('GET /conversations/chat-a/skill-offers');
});

it('gives the place of a read that was called off to the next one at once', async () => {
  vi.useFakeTimers();
  const { proof, sent, fill } = readFixture();
  await fill(0);
  const called = Array.from({ length: 10 }, () => new AbortController());
  for (const { signal } of called)
    void getSkillOffers('', proof, 'chat-a', signal).catch(() => {});
  void listConversations('', proof, 50).catch(() => {});
  await vi.advanceTimersByTimeAsync(0);
  called.forEach((abort) => abort.abort());
  await vi.advanceTimersByTimeAsync(600);
  expect(sent).toEqual(['GET /conversations?limit=50']);
});

it('never holds back a write, whatever its screen', async () => {
  vi.useFakeTimers();
  const { proof, fetcher } = mutationFixture();
  const { signal } = placed(() => 'later');
  void saveDraft(
    '',
    proof,
    'conversation-a',
    { expected_revision: '0', text: 'kept', attachment_refs: [] },
    signal,
  ).catch(() => {});
  await vi.advanceTimersByTimeAsync(0);
  expect(fetcher).toHaveBeenCalledTimes(1);
});
