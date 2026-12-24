import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { DocumentSummaryPage } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import type { DocumentQueuePage } from '../knowledge/DocumentJobs';
import type { DocumentRemovalCommand } from '../knowledge/DocumentRemoval';
import { createDocumentQueueSession } from '../knowledge/DocumentQueuePanel';
import { createDocumentRemovals } from '../knowledge/DocumentRemovals';
import DocumentsPage from './DocumentsPage';

const owner = <T,>(value: T) => ({ get: () => value });

/** The page over a small synthetic library whose removals really remove. */
function open(vault = false) {
  const removed = new Set<string>();
  const batches = { status: 'running' };
  const state = {
    conversations: [],
    selectedConversationId: null,
    handshake: {
      instance_id: 'instance',
      server_epoch: 'epoch',
      client_session_id: 'session',
      models: [],
    },
  };
  const controller = {
    getSnapshot: () => state,
    subscribe: () => () => {},
    wikiStatus: vi.fn(async () => ({ enabled: vault })),
    savedDocuments: vi.fn(
      async () =>
        ({
          schema_version: 1,
          revision: 'one',
          availability: 'available',
          total: 1,
          next_cursor: null,
          items: [
            {
              id: 'one',
              name: 'report.pdf',
              status: 'completed',
              stage: 'finalize',
              record_state: removed.has('one') ? 'removed' : 'saved',
              index_current: null,
              index_total: null,
              extraction_current: null,
              extraction_total: null,
              updated_at: '',
              truncated: false,
              searchability: 'unknown',
              error_code: null,
            },
          ],
        }) as DocumentSummaryPage,
    ),
    documentQueue: vi.fn(
      async () =>
        ({
          revision: 'queue',
          availability: 'available',
          total: 1,
          next_cursor: null,
          items: [
            {
              id: 'batch',
              name: 'notes.md',
              status: batches.status,
              pause_requested: false,
              cancel_requested: false,
              revision: 'row',
            },
          ],
        }) as unknown as DocumentQueuePage,
    ),
  };
  const transport = {
    review: vi.fn(async (document_id: string | null) => ({
      document_id,
      review_id: 'review',
      source_revision: 'source',
      source_count: 1,
      retains_copies: true as const,
    })),
    reviewRetry: vi.fn(),
    execute: vi.fn(async (command: DocumentRemovalCommand) => {
      removed.add(String(command.payload.document_id));
      return {
        command_id: command.command_id,
        status: 'completed' as const,
        removal: {
          removal_id: command.command_id.replaceAll('-', ''),
          document_id: command.payload.document_id as string | null,
          status: 'complete' as const,
          removed: true,
          derived_entities_removed: 2,
          retained_copy_count: 1,
          retained_kinds: [],
          stages: [],
          stage_counts: { complete: 1, pending: 0, partial: 0 },
          failure_codes: [],
        },
      };
    }),
    receipt: vi.fn(),
  };
  const queue = createDocumentQueueSession(controller as never);
  const onChanged = vi.fn();
  render(
    <RuntimeContext.Provider
      value={
        {
          controller,
          platform: {},
          documentRemovalsOwner: owner(createDocumentRemovals(transport)),
          documentQueueOwner: owner(queue),
        } as never
      }
    >
      <MemoryRouter>
        <OverlayProvider>
          <DocumentsPage
            snapshot={undefined}
            mutation={null}
            snapshotState={null}
            onChanged={onChanged}
          />
        </OverlayProvider>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  const row = async () =>
    within(
      (await screen.findByText('report.pdf')).closest('li') as HTMLElement,
    );
  return { batches, controller, transport, queue, onChanged, row };
}

it('removes a document where it is listed, then shows it as Removed without a reload', async () => {
  const { transport, onChanged, row } = open();
  expect((await row()).getByText('Completed')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Remove report.pdf' }));
  const ask = await screen.findByRole('alertdialog', {
    name: 'Remove report.pdf?',
  });
  // Nothing happens before the one confirmation.
  expect(transport.review).not.toHaveBeenCalled();
  fireEvent.click(within(ask).getByRole('button', { name: 'Remove' }));
  expect(await screen.findByText('Removed')).toBeVisible();
  expect((await row()).queryByText('Completed')).toBeNull();
  expect(transport.execute).toHaveBeenCalledTimes(1);
  // The saved settings hold the searchable count: the page asks for them again.
  expect(onChanged).toHaveBeenCalled();
  expect(
    await screen.findByText('Removed report.pdf and 2 memories from it.'),
  ).toBeVisible();
});

it.each([true, false])(
  'says the wiki vault keeps its own copy only when it is on (%s)',
  async (vault) => {
    const { row } = open(vault);
    await row();
    await act(async () => {});
    fireEvent.click(screen.getByRole('button', { name: 'Remove report.pdf' }));
    const ask = await screen.findByRole('alertdialog', {
      name: 'Remove report.pdf?',
    });
    expect(ask).toHaveTextContent('Row-Bot keeps a recovery copy.');
    expect(
      ask.textContent?.includes('Your wiki vault keeps its own copy.'),
    ).toBe(vault);
  },
);

it('keeps the document when the person changes their mind', async () => {
  const { transport, row } = open();
  await row();
  fireEvent.click(screen.getByRole('button', { name: 'Remove report.pdf' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
  expect(transport.review).not.toHaveBeenCalled();
  expect((await row()).getByText('Completed')).toBeVisible();
});

it('reads the list and the searchable count again when a document finishes', async () => {
  const { batches, controller, queue, onChanged, row } = open();
  await row();
  await waitFor(() => expect(queue.session.getSnapshot().batches).toBeTruthy());
  expect(controller.savedDocuments).toHaveBeenCalledTimes(1);
  expect(onChanged).not.toHaveBeenCalled();
  batches.status = 'completed';
  await act(() => queue.session.poll());
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(controller.savedDocuments).toHaveBeenCalledTimes(2);
});

async function askRemoveAll(name: string) {
  fireEvent.click(screen.getByRole('button', { name: 'Remove all documents' }));
  return within(await screen.findByRole('alertdialog', { name }));
}

it('says how many documents removing all of them takes, and removes them once', async () => {
  const { transport } = open();
  const counted = await transport.review(null);
  transport.review.mockResolvedValue({ ...counted, source_count: 12 });
  const ask = await askRemoveAll('Remove all 12 documents?');
  expect(transport.execute).not.toHaveBeenCalled();
  fireEvent.click(ask.getByRole('button', { name: 'Remove all' }));
  expect(
    await screen.findByText(
      'Removed all 12 documents and 2 memories from them.',
    ),
  ).toBeVisible();
  expect(transport.execute).toHaveBeenCalledTimes(1);
});

it('asks again with the new number when the documents changed before it was sent', async () => {
  const { transport } = open();
  const counted = await transport.review(null);
  transport.review.mockResolvedValueOnce({ ...counted, source_count: 12 });
  transport.review.mockResolvedValue({ ...counted, source_count: 13 });
  const ask = await askRemoveAll('Remove all 12 documents?');
  fireEvent.click(ask.getByRole('button', { name: 'Remove all' }));
  const again = within(
    await screen.findByRole('alertdialog', {
      name: 'Remove all 13 documents?',
    }),
  );
  expect(transport.execute).not.toHaveBeenCalled();
  fireEvent.click(again.getByRole('button', { name: 'Remove all' }));
  await waitFor(() => expect(transport.execute).toHaveBeenCalledTimes(1));
});

it('asks again when the server says the documents changed as it was sent', async () => {
  const { transport } = open();
  const counted = await transport.review(null);
  transport.review.mockResolvedValue({ ...counted, source_count: 12 });
  transport.execute.mockRejectedValueOnce({
    code: 'document_review_changed',
    status: 409,
  });
  transport.receipt.mockRejectedValueOnce({
    code: 'document_operation_unavailable',
    status: 409,
  });
  const ask = await askRemoveAll('Remove all 12 documents?');
  fireEvent.click(ask.getByRole('button', { name: 'Remove all' }));
  expect(
    await screen.findByText(/changed, so nothing was removed yet/),
  ).toBeVisible();
  expect(transport.execute).toHaveBeenCalledTimes(1);
});

it('never asks to remove all of nothing', async () => {
  const { transport } = open();
  const counted = await transport.review(null);
  transport.review.mockResolvedValue({ ...counted, source_count: 0 });
  fireEvent.click(screen.getByRole('button', { name: 'Remove all documents' }));
  expect(
    await screen.findByText('There are no documents to remove.'),
  ).toBeVisible();
  expect(screen.queryByRole('alertdialog')).toBeNull();
});

it('keeps a removal of everything that was not confirmed, rather than starting another', async () => {
  const { transport } = open();
  const counted = await transport.review(null);
  transport.review.mockResolvedValue({ ...counted, source_count: 12 });
  transport.execute.mockRejectedValueOnce(new Error('response lost'));
  const ask = await askRemoveAll('Remove all 12 documents?');
  fireEvent.click(ask.getByRole('button', { name: 'Remove all' }));
  expect(
    await screen.findByText(/couldn't confirm the removal of all 12 documents/),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Remove all documents' }));
  expect(
    screen.getByText(/couldn't confirm the removal of all 12 documents/),
  ).toBeVisible();
  expect(screen.queryByRole('alertdialog')).toBeNull();
  expect(transport.execute).toHaveBeenCalledTimes(1);
});
