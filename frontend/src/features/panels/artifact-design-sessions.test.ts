import { expect, it, vi } from 'vitest';
import type { ResourceView } from '../../api/types';
import {
  createArtifactDesignSessions,
  DesignFormSession,
  type DesignReceipt,
  type DesignSessionOwner,
} from './artifact-design-sessions';

const resource = {
  available: true,
  resource_revision: 'r1',
  binding: {
    kind: 'artifact',
    resource_id: 'design',
    binding_id: 'binding',
    revision: 'b1',
  },
} as ResourceView;
function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((yes) => {
    resolve = yes;
  });
  return { promise, resolve };
}
function fixture() {
  const state = {
    identity: 'instance/epoch/session',
    conversationId: 'chat',
    conversationRevision: '1',
    loading: false,
    resources: [structuredClone(resource)],
  };
  const listeners = new Set<() => void>();
  const success = (id: string, operation = 'brand'): DesignReceipt => ({
    command_id: id,
    conversation_id: 'chat',
    binding_id: 'binding',
    binding_revision: 'b1',
    resource_id: 'design',
    status: 'completed',
    artifact_design: {
      resource_id: 'design',
      resource_revision: 'r2',
      operation,
      status: 'saved',
      code: '',
    },
  });
  const owner: DesignSessionOwner = {
    getSnapshot: () => state,
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    load: vi.fn(),
    assetThumbnail: vi.fn(),
    review: vi.fn(),
    draftFix: vi.fn(async () => 'Local fix draft'),
    stageUpload: vi.fn(async () => ({
      upload_id: 'staged',
      sha256: 'a'.repeat(64),
      size_bytes: 3,
    })),
    importPreview: vi.fn(async (_scope, body) => ({
      resource_id: 'design',
      resource_revision: body.expected_revision,
      filename: body.filename,
      source_sha256: body.sha256,
      page_count: 1,
      pages: [{ title: 'Synthetic', has_notes: false }],
      replacing_page_count: 1,
    })),
    presetReview: vi.fn(async () => ({ nonce: 'private-review' })),
    execute: vi.fn(async (_scope, id, type, payload) =>
      success(
        id,
        type === 'artifact.design.control'
          ? String(payload.operation)
          : type === 'artifact.asset.upload'
            ? 'asset_upload'
            : type === 'artifact.document.import'
              ? 'document_import'
              : 'preset_' + payload.action,
      ),
    ),
    receipt: vi.fn(async () => null),
  };
  const sessions = createArtifactDesignSessions(owner);
  const entry = sessions.get('chat', resource);
  return {
    state,
    owner,
    sessions,
    entry,
    success,
    notify: () => listeners.forEach((listener) => listener()),
  };
}

it('reuses exact scope across remount and never dispatches on get, read or draft', async () => {
  const f = fixture();
  expect(f.sessions.hasRetained()).toBe(false);
  f.entry.form.set('dirtySource', 'original');
  expect(f.sessions.hasRetained()).toBe(true);
  f.entry.form.set('presetName', 'Retained draft');
  expect(f.sessions.get('chat', resource)).toBe(f.entry);
  expect(f.entry.form.getSnapshot().presetName).toBe('Retained draft');
  await expect(f.entry.draftFix('finding', 'page', 'r1')).resolves.toBe(
    'Local fix draft',
  );
  expect(f.owner.execute).not.toHaveBeenCalled();
  expect(f.owner.stageUpload).not.toHaveBeenCalled();
});

it('lets go of a change that never reached Row-Bot, so the next one can be made (U37)', async () => {
  const f = fixture();
  vi.mocked(f.owner.execute).mockRejectedValueOnce(new Error('lost response'));
  await expect(f.entry.apply('brand', {}, 'r1', 'page')).rejects.toThrow();
  const lost = f.entry.getSnapshot().attempt!.commandId;
  vi.mocked(f.owner.receipt).mockResolvedValue(null);

  await f.entry.recover(true);

  expect(f.entry.getSnapshot().attempt).toBeNull();
  expect(f.entry.form.getSnapshot().error).toContain('nothing was changed');
  expect(f.owner.execute).toHaveBeenCalledTimes(1);
  vi.mocked(f.owner.execute).mockImplementation(async (_scope, id) =>
    f.success(id),
  );
  await f.entry.apply('brand', {}, 'r1', 'page');
  expect(vi.mocked(f.owner.execute).mock.calls[1][1]).not.toBe(lost);
});

it('retains the original payload and top-level revision through unknown and partial recovery', async () => {
  const f = fixture();
  vi.mocked(f.owner.execute).mockRejectedValueOnce(new Error('lost response'));
  const parameters = { primary_color: '#112233' };
  await expect(
    f.entry.apply('brand', parameters, 'r1', 'page'),
  ).rejects.toThrow('unconfirmed');
  const original = structuredClone(f.entry.getSnapshot().attempt!);
  parameters.primary_color = '#445566';
  f.state.conversationRevision = '2';
  f.state.resources[0].resource_revision = 'r2';
  await expect(
    f.entry.apply('brand', parameters, 'r2', 'page'),
  ).rejects.toThrow('unconfirmed');
  vi.mocked(f.owner.receipt).mockRejectedValueOnce(new Error('offline'));
  await f.entry.recover();
  expect(f.owner.execute).toHaveBeenCalledTimes(1);
  vi.mocked(f.owner.receipt).mockResolvedValue({
    ...f.success(original.commandId),
    status: 'partial',
    artifact_design: {
      ...f.success(original.commandId).artifact_design!,
      status: 'partial',
      code: 'artifact_design_unconfirmed',
    },
  });
  // By itself it only finds out; finishing it takes the press.
  await f.entry.recover(true);
  expect(f.owner.execute).toHaveBeenCalledTimes(1);
  await f.entry.recover();
  expect(f.owner.execute).toHaveBeenCalledTimes(2);
  expect(vi.mocked(f.owner.execute).mock.calls[1]).toEqual(
    vi.mocked(f.owner.execute).mock.calls[0],
  );
  expect(vi.mocked(f.owner.execute).mock.calls[1][4]).toBe('1');
  expect(f.entry.getSnapshot().attempt).toBeNull();
});

it.each(['completed', 'rejected', 'admitting'])(
  'does not resubmit an original %s receipt',
  async (status) => {
    const f = fixture();
    vi.mocked(f.owner.execute).mockRejectedValueOnce(new Error('lost'));
    await expect(f.entry.apply('brand', {}, 'r1', 'page')).rejects.toThrow();
    const id = f.entry.getSnapshot().attempt!.commandId;
    vi.mocked(f.owner.receipt).mockResolvedValue(
      status === 'completed'
        ? f.success(id)
        : { command_id: id, status, code: 'action_denied' },
    );
    await f.entry.recover();
    expect(f.owner.execute).toHaveBeenCalledTimes(1);
    if (status === 'rejected') {
      f.entry.dismissRejection();
      expect(f.entry.getSnapshot().attempt).toBeNull();
    }
  },
);

it('does not resubmit a foreign partial code or mismatched receipt', async () => {
  const f = fixture();
  vi.mocked(f.owner.execute).mockRejectedValue(new Error('lost'));
  await expect(f.entry.apply('brand', {}, 'r1', 'page')).rejects.toThrow();
  const id = f.entry.getSnapshot().attempt!.commandId;
  vi.mocked(f.owner.receipt).mockResolvedValue({
    ...f.success(id),
    artifact_design: {
      ...f.success(id).artifact_design!,
      status: 'partial',
      code: 'foreign',
    },
  });
  await f.entry.recover();
  vi.mocked(f.owner.receipt).mockResolvedValue({
    ...f.success(id),
    binding_id: 'foreign',
  });
  await f.entry.recover();
  expect(f.owner.execute).toHaveBeenCalledTimes(1);
  expect(f.entry.getSnapshot().attempt).not.toBeNull();
});

it('blocks a second effect while first execution is pending', async () => {
  const f = fixture(),
    pending = deferred<DesignReceipt>();
  vi.mocked(f.owner.execute).mockReturnValue(pending.promise);
  const first = f.entry.apply('brand', {}, 'r1', 'page');
  const id = f.entry.getSnapshot().attempt!.commandId;
  await expect(
    f.entry.upload(new File(['123'], 'a.png'), 'r1'),
  ).rejects.toThrow();
  pending.resolve(f.success(id));
  await first;
  expect(f.owner.execute).toHaveBeenCalledTimes(1);
});

it('another person permanently tombstones late operation and form settlement', async () => {
  const f = fixture(),
    pending = deferred<DesignReceipt>();
  vi.mocked(f.owner.execute).mockReturnValue(pending.promise);
  const first = f.entry.apply('brand', {}, 'r1', 'page');
  const caught = expect(first).rejects.toThrow('authentication_required');
  const id = f.entry.getSnapshot().attempt!.commandId;
  f.entry.form.set('presetName', 'Private draft');
  f.entry.form.keepPages('page', {
    first: { revision: 'r1', notes: 'Private notes', texts: {} },
  });
  f.state.identity = 'someone-else';
  f.notify();
  pending.resolve(f.success(id));
  await caught;
  f.entry.form.set('presetName', 'Late private draft');
  expect(f.entry.form.getSnapshot().presetName).toBe('');
  expect(f.entry.form.readPages('page')).toEqual({});
  expect(f.entry.getSnapshot().attempt).toBeNull();
  expect(f.sessions.get('chat', resource)).not.toBe(f.entry);
});

it('keeps what is written while the line is down, and refuses to send it then', async () => {
  const f = fixture();
  f.entry.form.keepPages('page', {
    first: { revision: 'r1', notes: 'Unsaved notes', texts: {} },
  });
  expect(f.sessions.hasRetained()).toBe(true);
  f.state.loading = true;
  f.state.resources = [];
  f.notify();
  expect(f.sessions.get('chat', resource)).toBe(f.entry);
  await expect(f.entry.apply('brand', {}, 'r1', 'page')).rejects.toThrow(
    'network_unavailable',
  );
  expect(f.owner.execute).not.toHaveBeenCalled();
  expect(f.entry.getSnapshot().attempt).toBeNull();
  // Row-Bot refuses the page for a while: nothing opens, and nothing is lost.
  f.state.identity = '';
  f.notify();
  expect(() => f.sessions.get('chat', resource)).toThrow(
    'authentication_required',
  );
  f.state.identity = 'instance/epoch/session';
  f.state.loading = false;
  f.state.resources = [structuredClone(resource)];
  f.notify();
  expect(f.sessions.get('chat', resource)).toBe(f.entry);
  expect(f.entry.form.readPages('page').first?.notes).toBe('Unsaved notes');
});

it('observed binding ABA cannot resurrect an old retained session', async () => {
  const f = fixture();
  f.entry.form.set('dirtySource', 'old');
  f.state.resources = [];
  f.notify();
  f.state.resources = [structuredClone(resource)];
  f.notify();
  expect(() => f.sessions.get('chat', resource)).toThrow();
  expect(f.entry.getSnapshot().revoked).toBe(true);
});

it('rejects stale supplied scope and bounds eight retained drafts without eviction', () => {
  const f = fixture();
  expect(() =>
    f.sessions.get('chat', {
      ...resource,
      binding: { ...resource.binding, revision: 'wrong' },
    }),
  ).toThrow();
  for (let index = 0; index < 8; index++) {
    const next = {
      ...resource,
      binding: {
        ...resource.binding,
        binding_id: 'b-' + index,
        resource_id: 'd-' + index,
      },
    };
    f.state.resources.push(next);
    f.sessions.get('chat', next).form.set('dirtySource', 'retained');
  }
  const next = {
    ...resource,
    binding: { ...resource.binding, binding_id: 'overflow' },
  };
  f.state.resources.push(next);
  expect(() => f.sessions.get('chat', next)).toThrow('design_session_limit');
});

it('aborts hidden reads without treating a completed late query as current', async () => {
  const f = fixture(),
    pending = deferred<string>();
  vi.mocked(f.owner.draftFix).mockReturnValue(pending.promise);
  const read = f.entry.draftFix('finding', 'page', 'r1');
  const caught = expect(read).rejects.toThrow('query_cancelled');
  f.entry.hide();
  pending.resolve('Must not reach composer');
  await caught;
  expect(vi.mocked(f.owner.draftFix).mock.calls[0][2].aborted).toBe(true);
});

it('stages only on explicit upload and does not reload staged data after uncertain dispatch', async () => {
  const f = fixture();
  vi.mocked(f.owner.execute).mockRejectedValueOnce(new Error('lost'));
  await expect(
    f.entry.upload(new File(['123'], 'a.png'), 'r1'),
  ).rejects.toThrow();
  expect(f.owner.stageUpload).toHaveBeenCalledTimes(1);
  const attempt = f.entry.getSnapshot().attempt!;
  expect(attempt.payload).toMatchObject({
    filename: 'a.png',
    upload_id: 'staged',
    size_bytes: 3,
  });
  await f.entry.recover();
  expect(f.owner.stageUpload).toHaveBeenCalledTimes(1);
});

it('previews selected document bytes without dispatch and retains one import command after response loss', async () => {
  const f = fixture();
  const file = new File(['123'], 'synthetic.docx');
  const prepared = await f.entry.prepareImport(file, 'r1');
  expect(prepared.preview.page_count).toBe(1);
  expect(f.owner.execute).not.toHaveBeenCalled();
  vi.mocked(f.owner.execute).mockRejectedValueOnce(new Error('lost response'));
  await expect(
    f.entry.importDocument({
      staged: prepared.staged,
      filename: file.name,
      revision: 'r1',
      replace: false,
    }),
  ).rejects.toThrow('unconfirmed');
  const attempt = f.entry.getSnapshot().attempt!;
  expect(attempt.type).toBe('artifact.document.import');
  expect(attempt.payload).toMatchObject({
    upload_id: 'staged',
    replace: false,
  });
  await f.entry.recover();
  expect(f.owner.stageUpload).toHaveBeenCalledTimes(1);
  expect(f.owner.importPreview).toHaveBeenCalledTimes(1);
});

it('preserves one exact global preset nonce and ID after dispatch uncertainty', async () => {
  const f = fixture();
  vi.mocked(f.owner.execute).mockRejectedValueOnce(new Error('lost'));
  await expect(
    f.entry.mutatePreset({ action: 'save', name: 'Shared' }, 'r1'),
  ).rejects.toThrow();
  const attempt = f.entry.getSnapshot().attempt!;
  expect(attempt.payload.nonce).toBe('private-review');
  expect(f.owner.presetReview).toHaveBeenCalledTimes(1);
  await f.entry.recover();
  expect(f.owner.presetReview).toHaveBeenCalledTimes(1);
});

it('clears a failed pre-effect preparation so a new explicit attempt remains possible', async () => {
  const f = fixture();
  vi.mocked(f.owner.stageUpload).mockRejectedValueOnce(
    new Error('staging unavailable'),
  );
  await expect(
    f.entry.upload(new File(['123'], 'a.png'), 'r1'),
  ).rejects.toThrow('preparation');
  expect(f.entry.getSnapshot().attempt).toBeNull();
  expect(f.owner.execute).not.toHaveBeenCalled();
  await f.entry.upload(new File(['123'], 'a.png'), 'r1');
  expect(f.owner.execute).toHaveBeenCalledTimes(1);
});

it('explicit form reset never discards an in-flight operation and disposal cannot be undone', () => {
  const form = new DesignFormSession();
  form.set('dirtySource', 'source');
  form.operation.current = Symbol('pending');
  form.reset();
  expect(form.getSnapshot().dirtySource).toBe('source');
  form.dispose();
  form.set('dirtySource', 'late');
  expect(form.getSnapshot().dirtySource).toBeNull();
});

it('settles the original hidden conversation without leaving a permanent pending command', async () => {
  const f = fixture(),
    pending = deferred<DesignReceipt>();
  vi.mocked(f.owner.execute).mockReturnValue(pending.promise);
  const first = f.entry.apply('brand', {}, 'r1', 'page');
  const id = f.entry.getSnapshot().attempt!.commandId;
  f.state.conversationId = 'other';
  f.state.resources = [];
  f.notify();
  pending.resolve(f.success(id));
  await first;
  expect(f.entry.getSnapshot().attempt).toBeNull();
  f.state.conversationId = 'chat';
  f.state.resources = [resource];
  f.notify();
  expect(f.sessions.get('chat', resource)).toBe(f.entry);
});

it('refuses mismatched staged bytes before a command can be dispatched', async () => {
  const f = fixture();
  vi.mocked(f.owner.stageUpload).mockResolvedValue({
    upload_id: 'owned',
    size_bytes: 4,
    sha256: 'b'.repeat(64),
  });
  await expect(
    f.entry.upload(new File(['123'], 'a.png'), 'r1'),
  ).rejects.toThrow('preparation');
  expect(f.owner.execute).not.toHaveBeenCalled();
  expect(f.entry.getSnapshot().attempt).toBeNull();
});

it('ends a change to an element that is gone quietly, with nothing left to recover (B247)', async () => {
  const f = fixture();
  vi.mocked(f.owner.execute).mockRejectedValueOnce({
    code: 'element_unavailable',
  });
  await expect(
    f.entry.apply('style', { color: '#123456' }, 'r1', 'page', 'gone'),
  ).rejects.toThrow('element_unavailable');
  expect(f.entry.getSnapshot().attempt).toBeNull();
  // Anything else unanswered stays unconfirmed for an explicit check.
  vi.mocked(f.owner.execute).mockRejectedValueOnce({ code: 'network_error' });
  await expect(
    f.entry.apply('style', { color: '#123456' }, 'r1', 'page', 'other'),
  ).rejects.toThrow('artifact_design_unconfirmed');
  expect(f.entry.getSnapshot().attempt?.status).toBe('uncertain');
});

it('ends a review read when its caller cancels it, before or while it waits', async () => {
  const f = fixture();
  const seen: AbortSignal[] = [];
  vi.mocked(f.owner.review).mockImplementation(
    (_scope, _options, signal) =>
      new Promise((_resolve, reject) => {
        seen.push(signal);
        signal.addEventListener('abort', () =>
          reject(new DOMException('Cancelled', 'AbortError')),
        );
      }),
  );
  const cancel = new AbortController();
  const waiting = f.entry.review(
    { page_id: 'p1', scope: 'page' },
    cancel.signal,
  );
  expect(seen[0]?.aborted).toBe(false);
  cancel.abort();
  expect(seen[0]?.aborted).toBe(true);
  await expect(waiting).rejects.toThrow();
  // Already cancelled: the read starts cancelled, so it never waits its turn.
  void f.entry
    .review({ page_id: 'p1', scope: 'page' }, cancel.signal)
    .catch(() => undefined);
  expect(seen[1]?.aborted).toBe(true);
  // Without a caller's signal the read lasts until the session hides it.
  void f.entry.review({ page_id: 'p1', scope: 'page' }).catch(() => undefined);
  expect(seen[2]?.aborted).toBe(false);
  f.entry.hide();
  expect(seen[2]?.aborted).toBe(true);
});
