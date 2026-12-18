import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import UnfinishedRemovals, { createDocumentRemovals } from './DocumentRemovals';
import type {
  DocumentRemovalReceipt,
  DocumentRemovalTransport,
} from './DocumentRemoval';

function receipt(
  command_id: string,
  status: 'complete' | 'partial' | 'pending' = 'complete',
  removal_id = command_id.replaceAll('-', ''),
): DocumentRemovalReceipt {
  return {
    command_id,
    status: status === 'complete' ? 'completed' : 'partial',
    removal: {
      removal_id,
      document_id: 'one',
      status,
      removed: status === 'complete',
      derived_entities_removed: 2,
      retained_copy_count: 3,
      retained_kinds: [],
      stages: [],
      stage_counts: { complete: 0, partial: 0, pending: 0 },
      failure_codes: [],
    },
  };
}
function transport(): DocumentRemovalTransport {
  return {
    review: vi.fn(async (document_id) => ({
      document_id,
      review_id: 'review',
      source_revision: 'source',
      source_count: 1,
      retains_copies: true as const,
    })),
    reviewRetry: vi.fn(),
    execute: vi.fn(async (command) => receipt(command.command_id)),
    receipt: vi.fn(async (id) => receipt(id)),
  };
}
function open(api = transport()) {
  const owner = createDocumentRemovals(api);
  const onRemoved = vi.fn();
  const onRemoveAll = vi.fn();
  const view = render(
    <UnfinishedRemovals
      owner={owner}
      onRemoveAll={onRemoveAll}
      onRemoved={onRemoved}
    />,
  );
  return { api, owner, onRemoveAll, onRemoved, view };
}

it('removes the document and tells the page once, with nothing left to settle', async () => {
  const { api, owner, onRemoved } = open();
  let finish = () => {};
  vi.mocked(api.execute).mockImplementationOnce(
    (command) =>
      new Promise((resolve) => {
        finish = () => resolve(receipt(command.command_id));
      }),
  );
  void owner.remove('one', 'report.pdf');
  expect(await screen.findByText('Removing report.pdf…')).toBeVisible();
  await waitFor(() => expect(api.execute).toHaveBeenCalledTimes(1));
  finish();
  await waitFor(() => expect(onRemoved).toHaveBeenCalledTimes(1));
  expect(onRemoved.mock.calls[0][0]).toMatchObject({
    label: 'report.pdf',
    outcome: { removed: true },
  });
  expect(screen.queryByText(/report\.pdf/)).toBeNull();
  expect(owner.hasRetained()).toBe(false);
});

it('says when a removal was not confirmed, and checks it without removing again', async () => {
  const { api, owner, onRemoveAll, onRemoved, view } = open();
  vi.mocked(api.execute).mockRejectedValueOnce(new Error('response lost'));
  await owner.remove('one', 'report.pdf');
  expect(
    await screen.findByText(/couldn't confirm the removal of report\.pdf/),
  ).toBeVisible();
  expect(owner.hasRetained()).toBe(true);
  // It stays for when the page is opened again.
  view.unmount();
  render(
    <UnfinishedRemovals
      owner={owner}
      onRemoveAll={onRemoveAll}
      onRemoved={onRemoved}
    />,
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Check again: report.pdf' }),
  );
  await waitFor(() => expect(onRemoved).toHaveBeenCalledTimes(1));
  expect(api.execute).toHaveBeenCalledTimes(1);
  expect(screen.queryByText(/report\.pdf/)).toBeNull();
});

it('carries on a removal that stopped part way as the same removal', async () => {
  const { api, owner, onRemoved } = open();
  let original = '';
  vi.mocked(api.execute).mockImplementationOnce(async (command) => {
    original = command.command_id;
    return receipt(command.command_id, 'partial');
  });
  vi.mocked(api.reviewRetry).mockImplementation(async (source_command_id) => ({
    review_id: 'again',
    document_id: 'one',
    source_revision: 'partial',
    source_count: 1,
    retains_copies: true as const,
    source_command_id,
    removal_id: original.replaceAll('-', ''),
  }));
  await owner.remove('one', 'report.pdf');
  expect(
    await screen.findByText(/Removing report\.pdf didn't finish/),
  ).toBeVisible();
  vi.mocked(api.execute).mockImplementationOnce(async (command) =>
    receipt(command.command_id, 'complete', original.replaceAll('-', '')),
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Finish removing: report.pdf' }),
  );
  await waitFor(() => expect(onRemoved).toHaveBeenCalledTimes(1));
  expect(api.execute).toHaveBeenLastCalledWith(
    expect.objectContaining({
      type: 'document.removal.retry',
      payload: { source_command_id: original, review_id: 'again' },
    }),
  );
});

it('gives the reason when nothing was removed, to try again or to dismiss', async () => {
  const { api, owner, onRemoved } = open();
  vi.mocked(api.review).mockRejectedValue({
    code: 'document_review_unavailable',
    status: 409,
  });
  await owner.remove('one', 'report.pdf');
  expect(
    await screen.findByText(/didn't remove report\.pdf.*couldn't be prepared/),
  ).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Try again: report.pdf' }),
  ).toBeVisible();
  expect(owner.hasRetained()).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: 'Dismiss report.pdf' }));
  expect(screen.queryByText(/report\.pdf/)).toBeNull();
  expect(onRemoved).not.toHaveBeenCalled();
});

it('drops every removal and ignores late answers once the sign-in ends', async () => {
  const { api, owner, onRemoved } = open();
  let finish!: (value: DocumentRemovalReceipt) => void;
  vi.mocked(api.execute).mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  const waiting = owner.remove('one', 'report.pdf');
  await waitFor(() => expect(api.execute).toHaveBeenCalledTimes(1));
  const id = vi.mocked(api.execute).mock.calls[0][0].command_id;
  owner.dispose();
  finish(receipt(id));
  await waiting;
  expect(owner.entries()).toEqual([]);
  expect(owner.hasRetained()).toBe(false);
  expect(onRemoved).not.toHaveBeenCalled();
});
