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
import { createDocumentProcessingSession } from '../knowledge/DocumentProcessingPanel';
import { createDocumentQueueSession } from '../knowledge/DocumentQueuePanel';
import { createDocumentRemovals } from '../knowledge/DocumentRemovals';
import KnowledgeDocuments from './KnowledgeDocuments';

const owner = <T,>(value: T) => ({ get: () => value });

/** The view over a small synthetic library whose removals really remove. */
function open(
  empty: boolean | 'missing' = false,
  id = 'one',
  memoryOff = false,
  batchId = 'batch',
) {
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
    knowledgeEntityDetail: vi.fn(async () => ({ subject: 'Mira' })),
    getSnapshot: () => state,
    subscribe: () => () => {},
    // The model choice waits for saved settings; the library works without them.
    settingsSnapshot: vi.fn(async () => {
      if (memoryOff)
        return { revision: 'saved', knowledge: { memory_enabled: false } };
      throw new Error('offline');
    }),
    savedDocuments: vi.fn(
      async () =>
        ({
          schema_version: 1,
          revision: 'one',
          availability: empty === 'missing' ? 'missing' : 'available',
          total: empty === 'missing' ? null : empty ? 0 : 1,
          next_cursor: null,
          items: (empty
            ? []
            : [
                {
                  id,
                  name: 'report.pdf',
                  status: 'completed',
                  stage: 'finalize',
                  record_state: removed.has(id) ? 'removed' : 'saved',
                  index_current: null,
                  index_total: null,
                  extraction_current: null,
                  extraction_total: null,
                  updated_at: '',
                  truncated: false,
                  searchability: 'unknown',
                  error_code: null,
                },
              ]) as DocumentSummaryPage['items'],
        }) as DocumentSummaryPage,
    ),
    // A document's page (C2): the same document, as removed as the list says.
    documentDetail: vi.fn(async (id: string) => ({
      schema_version: 1,
      availability: 'available',
      document: {
        id,
        name: 'report.pdf',
        status: 'completed',
        stage: 'finalize',
        record_state: removed.has(id) ? 'removed' : 'saved',
        index_current: null,
        index_total: null,
        extraction_current: null,
        extraction_total: null,
        updated_at: '',
        truncated: false,
        searchability: 'unknown',
        error_code: null,
      },
      extension: '.pdf',
      size_bytes: 10,
      created_at: '',
      completed_at: '',
      read_with: null,
      summary_id: '',
      summary: '',
      summary_truncated: false,
      sections: { items: [], total: 0, next_cursor: null },
      facts: { items: [], total: 0, next_cursor: null },
    })),
    documentQueue: vi.fn(
      async () =>
        ({
          revision: 'queue',
          availability: 'available',
          total: 1,
          next_cursor: null,
          items: [
            {
              id: batchId,
              name: 'notes.md',
              status: batches.status,
              pause_requested: false,
              cancel_requested: false,
              revision: 'row',
              ...(memoryOff && {
                status: 'paused',
                pause_requested: true,
                failed_count: 1,
              }),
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
          retained_kinds: [] as string[],
          stages: [],
          stage_counts: { complete: 1, pending: 0, partial: 0 },
          failure_codes: [],
        },
      };
    }),
    receipt: vi.fn(),
  };
  const queue = createDocumentQueueSession(controller as never);
  const processing = createDocumentProcessingSession(controller as never);
  const runtime = {
    controller,
    platform: {},
    documentRemovalsOwner: owner(createDocumentRemovals(transport)),
    documentQueueOwner: owner(queue),
    documentProcessingOwner: owner(processing),
  } as never;
  const view = (scope: string) => (
    <RuntimeContext.Provider value={runtime}>
      <MemoryRouter>
        <OverlayProvider>
          <KnowledgeDocuments
            scope={scope}
            projectNames={{ garden: 'Garden' }}
          />
        </OverlayProvider>
      </MemoryRouter>
    </RuntimeContext.Provider>
  );
  const { rerender } = render(view(''));
  /** Choose another Scope in Knowledge's header. */
  const choose = (scope: string) => rerender(view(scope));
  const row = async () =>
    within(
      (await screen.findByText('report.pdf')).closest('li') as HTMLElement,
    );
  return { batches, controller, transport, queue, row, choose };
}

it('removes a document where it is listed, then shows it as Removed without a reload', async () => {
  const { transport, row } = open();
  expect((await row()).getByText('Read in full')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Remove report.pdf' }));
  const ask = await screen.findByRole('alertdialog', {
    name: 'Remove report.pdf?',
  });
  // Nothing happens before the one confirmation.
  expect(transport.review).not.toHaveBeenCalled();
  fireEvent.click(within(ask).getByRole('button', { name: 'Remove' }));
  expect(await screen.findByText('Removed')).toBeVisible();
  expect((await row()).queryByText('Read in full')).toBeNull();
  expect(transport.execute).toHaveBeenCalledTimes(1);
  expect(
    await screen.findByText('Removed report.pdf and 2 memories from it.'),
  ).toBeVisible();
});

it('says how long a removed file stays, the same for its copy in a wiki vault', async () => {
  open();
  fireEvent.click(
    await screen.findByRole('button', { name: 'Remove report.pdf' }),
  );
  expect(
    await screen.findByRole('alertdialog', {
      name: 'Remove report.pdf?',
    }),
  ).toHaveTextContent(
    'Row-Bot keeps a copy of the file for 30 days, then deletes it. Settings › Storage can delete it sooner.',
  );
});

it.each([
  [1, '1 memory stays: something else may be in it too.'],
  [3, '3 memories stay: something else may be in them too.'],
])(
  'says how many memories of a removed document stay (%i), and shows them',
  async (kept, words) => {
    const { transport, controller } = open();
    const execute = transport.execute.getMockImplementation()!;
    transport.execute.mockImplementation(async (command) => {
      const receipt = await execute(command);
      return {
        ...receipt,
        removal: {
          ...receipt.removal,
          derived_entities_kept: kept,
          kept_memory_ids: ['mira'],
        },
      };
    });
    fireEvent.click(
      await screen.findByRole('button', { name: 'Remove report.pdf' }),
    );
    // What goes couldn't be read here, so the question says it without names.
    const ask = await screen.findByRole('alertdialog', {
      name: 'Remove report.pdf?',
    });
    expect(ask).toHaveTextContent(
      'the memories learned only from it are deleted. Those can’t be brought back. Memories that hold something else too stay.',
    );
    fireEvent.click(within(ask).getByRole('button', { name: 'Remove' }));
    expect(
      await screen.findByText(
        `Removed report.pdf and 2 memories from it. ${words}`,
      ),
    ).toBeVisible();
    fireEvent.click(
      screen.getByRole('button', { name: 'Show the memories that stay' }),
    );
    const stayed = within(await screen.findByRole('dialog'));
    expect(await stayed.findByRole('link', { name: 'Mira' })).toHaveAttribute(
      'href',
      expect.stringContaining('memory=mira'),
    );
    expect(controller.knowledgeEntityDetail).toHaveBeenCalledWith('mira');
  },
);

it('names what a removal deletes for good and what stays, before it', async () => {
  const { controller, transport } = open();
  Object.assign(controller, {
    reviewKnowledgeMaintenance: vi.fn(async () => ({
      entity_count: 1,
      subjects: ['Notice period'],
      kept_elsewhere_count: 1,
      kept: [
        {
          entity_id: 'mira',
          subject: 'Mira Berg',
          called_before: 'Mira',
          put_back: false,
        },
      ],
      source: { kind: 'document', id: 'doc-1' },
    })),
  });
  fireEvent.click(
    await screen.findByRole('button', { name: 'Remove report.pdf' }),
  );
  const ask = await screen.findByRole('alertdialog', {
    name: 'Remove report.pdf?',
  });
  expect(ask).toHaveTextContent(
    '1 memory learned only from it is deleted. That memory can’t be brought back.',
  );
  expect(
    within(ask).getByRole('list', { name: 'Memories to delete' }),
  ).toHaveTextContent('Notice period');
  expect(
    within(ask).getByRole('list', { name: 'Memories that stay' }),
  ).toHaveTextContent('Mira Berg (called “Mira” before)');
  expect(transport.review).not.toHaveBeenCalled();
});

const OLD_ID = `legacy:${'a'.repeat(64)}`;

it.each([
  [
    'unverified_raw_copy',
    "Its wiki vault copy is in the vault's raw/.row-bot-retired folder until you delete it.",
  ],
  [
    'shared_raw_copy',
    "Its wiki vault copy may be another document's, so it stays in the vault's raw folder.",
  ],
])(
  "says where an old document's vault copy stays (%s), and never that Row-Bot clears it",
  async (kind, words) => {
    const { transport } = open(false, OLD_ID);
    const execute = transport.execute.getMockImplementation()!;
    transport.execute.mockImplementation(async (command) => {
      const receipt = await execute(command);
      receipt.removal.retained_kinds = [kind, 'legacy_index'];
      return receipt;
    });
    await screen.findByRole('button', { name: 'Remove report.pdf' });
    await act(async () => {});
    fireEvent.click(screen.getByRole('button', { name: 'Remove report.pdf' }));
    const ask = await screen.findByRole('alertdialog', {
      name: 'Remove report.pdf?',
    });
    expect(ask).toHaveTextContent(
      "Row-Bot moves it to the vault's raw/.row-bot-retired folder, where it stays until you delete it.",
    );
    expect(ask).not.toHaveTextContent(/Settings › Storage|30 days/);
    fireEvent.click(within(ask).getByRole('button', { name: 'Remove' }));
    expect(
      await screen.findByText(
        `Removed report.pdf and 2 memories from it. ${words}`,
      ),
    ).toBeVisible();
  },
);

it.each([
  [
    12,
    3,
    '3 are from before version 4.6.0: copies in your wiki vault move to',
    true,
  ],
  [
    12,
    1,
    'One is from before version 4.6.0: a copy in your wiki vault moves to',
    true,
  ],
  [
    2,
    2,
    'They are from before version 4.6.0: copies in your wiki vault move to',
    false,
  ],
])(
  'says which vault copies stay when removing all %i, %i of them old',
  async (source_count, by_name_count, words, storage) => {
    const { transport } = open();
    const counted = await transport.review(null);
    const review = { ...counted, source_count, by_name_count };
    transport.review.mockResolvedValue(review);
    fireEvent.click(
      screen.getByRole('button', { name: /^Remove all documents/ }),
    );
    const ask = await screen.findByRole('alertdialog', {
      name: `Remove all ${source_count} documents?`,
    });
    expect(ask).toHaveTextContent(
      `${words} the vault's raw/.row-bot-retired folder`,
    );
    if (storage) expect(ask).toHaveTextContent('Settings › Storage');
    else expect(ask).not.toHaveTextContent('Settings › Storage');
  },
);

it('keeps the document when the person changes their mind', async () => {
  const { transport, row } = open();
  await row();
  fireEvent.click(screen.getByRole('button', { name: 'Remove report.pdf' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
  await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
  expect(transport.review).not.toHaveBeenCalled();
  expect((await row()).getByText('Read in full')).toBeVisible();
});

it('reads the list again when a document finishes', async () => {
  const { batches, controller, queue, row } = open();
  await row();
  await waitFor(() => expect(queue.session.getSnapshot().batches).toBeTruthy());
  expect(controller.savedDocuments).toHaveBeenCalledTimes(1);
  batches.status = 'completed';
  await act(() => queue.session.poll());
  expect(controller.savedDocuments).toHaveBeenCalledTimes(2);
});

async function askRemoveAll(name: string) {
  fireEvent.click(
    screen.getByRole('button', { name: /^Remove all documents/ }),
  );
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
  fireEvent.click(
    screen.getByRole('button', { name: /^Remove all documents/ }),
  );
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
  fireEvent.click(
    screen.getByRole('button', { name: /^Remove all documents/ }),
  );
  expect(
    screen.getByText(/couldn't confirm the removal of all 12 documents/),
  ).toBeVisible();
  expect(screen.queryByRole('alertdialog')).toBeNull();
  expect(transport.execute).toHaveBeenCalledTimes(1);
});

it.each([
  ['empty', true],
  ['not made yet, as in a new profile', 'missing'],
] as const)(
  'says what documents are for while the library is %s, with the drop zone and no list',
  async (_, empty) => {
    open(empty);
    const intro = await screen.findByText(
      /Give Row-Bot whole books, manuals and reports/,
    );
    expect(intro).toBeVisible();
    // Not where it's read: the model may run elsewhere, which is said before reading starts.
    expect(intro).not.toHaveTextContent(/on (your|this) computer/i);
    expect(
      within(
        screen.getByRole('list', { name: 'Ways to use documents' }),
      ).getAllByRole('listitem'),
    ).toHaveLength(3);
    expect(
      screen.queryByRole('button', { name: /^Remove all documents/ }),
    ).toBeNull();
  },
);

it('shows only the documents in the chosen scope', async () => {
  const state = {
    conversations: [],
    handshake: { client_session_id: 'session', models: [] },
  };
  const controller = {
    getSnapshot: () => state,
    subscribe: () => () => {},
    settingsSnapshot: vi.fn(async () => {
      throw new Error('offline');
    }),
    // The server narrows the list to the project, so a long library misses none.
    savedDocuments: vi.fn(
      async (_query, _status, _cursor, _signal, project?: string) =>
        ({
          schema_version: 1,
          revision: 'one',
          availability: 'available',
          total: project ? 1 : 2,
          next_cursor: null,
          items: [
            {
              id: 'in',
              name: 'plan.pdf',
              status: 'completed',
              stage: 'finalize',
              record_state: 'saved',
              index_current: null,
              index_total: null,
              extraction_current: null,
              extraction_total: null,
              updated_at: '',
              truncated: false,
              searchability: 'unknown',
              projects: [{ id: 'garden', name: 'Garden' }],
            },
            ...(project
              ? []
              : [
                  {
                    id: 'out',
                    name: 'recipes.md',
                    status: 'completed',
                    stage: 'finalize',
                    record_state: 'saved',
                    index_current: null,
                    index_total: null,
                    extraction_current: null,
                    extraction_total: null,
                    updated_at: '',
                    truncated: false,
                    searchability: 'unknown',
                  },
                ]),
          ],
        }) as DocumentSummaryPage,
    ),
  };
  render(
    <RuntimeContext.Provider value={{ controller, platform: {} } as never}>
      <MemoryRouter>
        <OverlayProvider>
          <KnowledgeDocuments
            scope="garden"
            projectNames={{ garden: 'Garden' }}
          />
        </OverlayProvider>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  expect(await screen.findByText('plan.pdf')).toBeVisible();
  expect(screen.queryByText('recipes.md')).toBeNull();
  expect(screen.getByText('Documents in Garden')).toBeVisible();
  expect(screen.getByText('1 document')).toBeVisible();
  expect(controller.savedDocuments.mock.lastCall?.[4]).toBe('garden');
});

it('offers Remove all documents only while Scope is Everything, since it removes the whole library', async () => {
  const { row, choose } = open();
  await row();
  const removeAll = () =>
    screen.queryByRole('button', { name: /^Remove all documents/ });
  expect(removeAll()).toBeVisible();
  for (const [scope, name] of [
    ['garden', 'Garden'],
    ['general', 'general memory'],
  ]) {
    choose(scope);
    expect(screen.getByText(`Documents in ${name}`)).toBeVisible();
    await row();
    expect(removeAll()).toBeNull();
  }
  choose('');
  await row();
  expect(removeAll()).toBeVisible();
});

it("opens a document's page from its row, removes it there, and goes back to the list", async () => {
  const { controller, transport, row } = open();
  fireEvent.click((await row()).getByRole('link', { name: 'report.pdf' }));
  const document = await screen.findByRole('region', { name: 'report.pdf' });
  expect(controller.documentDetail).toHaveBeenCalledWith(
    'one',
    undefined,
    undefined,
    expect.anything(),
  );
  fireEvent.click(within(document).getByRole('button', { name: 'Remove' }));
  fireEvent.click(
    within(
      await screen.findByRole('alertdialog', { name: 'Remove report.pdf?' }),
    ).getByRole('button', { name: 'Remove' }),
  );
  expect(await within(document).findByText('Removed')).toBeVisible();
  expect(transport.execute).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: 'Documents' }));
  expect((await row()).getByText('Removed')).toBeVisible();
});

it.each([
  [
    'added here',
    'client_1',
    'Make notes.md searchable',
    'Paused · 1 failed · Make searchable takes the rest',
  ],
  [
    'from a chat',
    'batch',
    'Resume',
    'Paused · 1 failed · Resume makes the rest searchable',
  ],
])(
  'promises no reading while memory is off, for an upload %s: the intro and the queue say searchable',
  async (_from, batchId, button, words) => {
    open(true, 'one', true, batchId);
    expect(
      await screen.findByText(
        'Memory is off, so for now it only makes them searchable.',
      ),
    ).toBeVisible();
    expect(await screen.findByText(words)).toBeVisible();
    // The words name the button that is there.
    expect(screen.getByRole('button', { name: button })).toBeVisible();
  },
);
