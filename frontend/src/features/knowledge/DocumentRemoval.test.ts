import { waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import {
  createDocumentRemovalSession,
  type DocumentRemovalTransport,
  type DocumentRemovalReceipt,
} from './DocumentRemoval';

const commandId = '11111111-1111-4111-8111-111111111111';
const retryId = '22222222-2222-4222-8222-222222222222';
const removalId = commandId.replaceAll('-', '');
function receipt(
  id = commandId,
  status: 'complete' | 'partial' = 'complete',
  removal_id = removalId,
): DocumentRemovalReceipt {
  return {
    command_id: id,
    status: status === 'complete' ? 'completed' : 'partial',
    removal: {
      removal_id,
      document_id: 'document-one',
      status,
      removed: status === 'complete',
      derived_entities_removed: 2,
      retained_copy_count: 3,
      retained_kinds: ['document_source'],
      stages: [{ stage: 'source', status: 'complete' }],
      stage_counts: {
        complete: 1,
        partial: status === 'partial' ? 1 : 0,
        pending: 0,
      },
      failure_codes: [],
    },
  };
}
function transport(): DocumentRemovalTransport {
  return {
    review: vi.fn(async (document_id) => ({
      review_id: 'review-one',
      document_id,
      source_revision: 'source-one',
      source_count: 1,
      retains_copies: true as const,
    })),
    reviewRetry: vi.fn(async (source_command_id) => ({
      review_id: 'review-two',
      document_id: 'document-one',
      source_revision: 'partial-one',
      source_count: 1,
      retains_copies: true as const,
      source_command_id,
      removal_id: removalId,
    })),
    execute: vi.fn(async (command) => receipt(command.command_id)),
    receipt: vi.fn(async (id) => receipt(id)),
  };
}
function setup(api = transport()) {
  const session = createDocumentRemovalSession(
    'document-one',
    api,
    () => {},
    vi.fn().mockReturnValueOnce(commandId).mockReturnValue(retryId),
  );
  return { api, session };
}
describe('reviewed document removal', () => {
  it('checks the document, then removes exactly what it checked', async () => {
    const { api, session } = setup();
    await session.remove();
    expect(api.execute).toHaveBeenCalledExactlyOnceWith({
      command_id: commandId,
      type: 'document.remove',
      payload: {
        document_id: 'document-one',
        source_revision: 'source-one',
        review_id: 'review-one',
      },
    });
    expect(session.getSnapshot()).toMatchObject({ pending: false, error: '' });
  });
  it('keeps a lost answer as unconfirmed and settles it from its receipt, never by sending again', async () => {
    const { api, session } = setup();
    vi.mocked(api.execute).mockRejectedValueOnce(new Error('response lost'));
    await expect(session.remove()).rejects.toThrow('response lost');
    expect(session.getSnapshot().pending).toBe(true);
    await expect(session.remove()).rejects.toThrow(
      'document_outcome_uncertain',
    );
    await session.refresh();
    expect(session.getSnapshot().receipt?.status).toBe('completed');
    expect(api.receipt).toHaveBeenCalledExactlyOnceWith(commandId);
    expect(api.execute).toHaveBeenCalledTimes(1);
  });
  it('is not left unconfirmed when the server refused it before taking it', async () => {
    const { api, session } = setup();
    vi.mocked(api.execute).mockRejectedValueOnce({
      code: 'document_review_changed',
      status: 409,
    });
    vi.mocked(api.receipt).mockRejectedValueOnce({
      code: 'document_operation_unavailable',
      status: 409,
    });
    await expect(session.remove()).rejects.toMatchObject({
      code: 'document_review_changed',
    });
    expect(session.getSnapshot()).toMatchObject({ pending: false });
    expect(session.getSnapshot().error).toMatch(/documents changed/);
    vi.mocked(api.execute).mockResolvedValueOnce(
      receipt(retryId, 'complete', retryId.replaceAll('-', '')),
    );
    await session.remove();
    expect(session.getSnapshot().receipt?.status).toBe('completed');
  });
  it('requires a new explicit retry review while preserving the original removal ID', async () => {
    const { api, session } = setup();
    vi.mocked(api.execute).mockResolvedValueOnce(receipt(commandId, 'partial'));
    await session.remove();
    await expect(session.remove()).rejects.toThrow('document_retry_required');
    await session.refresh();
    expect(api.execute).toHaveBeenCalledTimes(1);
    // Keep a saved partial receipt for an explicit retry; refresh itself cannot retry.
    vi.mocked(api.receipt).mockResolvedValue(receipt(commandId, 'partial'));
    await session.refresh();
    await session.finish();
    expect(api.execute).toHaveBeenLastCalledWith({
      command_id: retryId,
      type: 'document.removal.retry',
      payload: {
        source_command_id: commandId,
        review_id: 'review-two',
      },
    });
    expect(session.getSnapshot().receipt?.removal?.removal_id).toBe(removalId);
  });
  it('does not release submission ownership while a command is waiting', async () => {
    const { api, session } = setup();
    let finish!: (value: DocumentRemovalReceipt) => void;
    vi.mocked(api.execute).mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const pending = session.remove();
    await waitFor(() => expect(api.execute).toHaveBeenCalledTimes(1));
    await expect(session.remove()).rejects.toThrow('document_operation_busy');
    finish(receipt());
    await pending;
    expect(api.execute).toHaveBeenCalledTimes(1);
  });
  it('purges private pending state and refuses a late response after authentication loss', async () => {
    const { api, session } = setup();
    let finish!: (value: DocumentRemovalReceipt) => void;
    vi.mocked(api.execute).mockImplementation(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const pending = session.remove();
    await waitFor(() => expect(api.execute).toHaveBeenCalledTimes(1));
    session.purge();
    finish(receipt());
    await expect(pending).rejects.toThrow('authentication_required');
    expect(session.getSnapshot()).toMatchObject({
      receipt: null,
      pending: false,
      revoked: true,
    });
    await expect(session.refresh()).rejects.toThrow('authentication_required');
  });
  it('rejects receipts for a different resource and retains uncertain original ownership', async () => {
    const { api, session } = setup();
    const foreign = receipt();
    foreign.removal!.document_id = 'foreign';
    vi.mocked(api.execute).mockResolvedValue(foreign);
    await expect(session.remove()).rejects.toThrow('document_receipt_changed');
    expect(session.getSnapshot().pending).toBe(true);
    expect(session.getSnapshot().receipt).toBeNull();
  });
  it('rejects changed review identity before any dispatch', async () => {
    const { api, session } = setup();
    vi.mocked(api.review).mockResolvedValue({
      review_id: 'review',
      source_revision: 'source',
      document_id: 'foreign',
      source_count: 1,
      retains_copies: true,
    });
    await expect(session.remove()).rejects.toThrow('document_review_changed');
    expect(api.execute).not.toHaveBeenCalled();
  });
  it('allows a fresh review after a confirmed before-effect rejection', async () => {
    const { api, session } = setup();
    vi.mocked(api.execute).mockResolvedValueOnce({
      command_id: commandId,
      status: 'rejected',
      code: 'document_action_rejected',
    });
    await session.remove();
    expect(session.getSnapshot()).toMatchObject({ pending: false });
    vi.mocked(api.execute).mockResolvedValueOnce(
      receipt(retryId, 'complete', retryId.replaceAll('-', '')),
    );
    await session.remove();
    expect(session.getSnapshot().receipt?.status).toBe('completed');
  });
});
