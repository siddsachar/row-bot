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
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import { createDocumentProcessingSession } from '../knowledge/DocumentProcessingPanel';
import { createDocumentQueueSession } from '../knowledge/DocumentQueuePanel';
import KnowledgeDocuments, {
  KnowledgeDocumentsReview,
} from './KnowledgeDocuments';

const owner = <T,>(value: T) => ({ get: () => value });

/** A document Row-Bot couldn't read, whose Retry leaves it waiting for the person: a model elsewhere would get it. */
function library(asks: boolean) {
  let tried = false;
  const state = {
    conversations: [],
    handshake: {
      instance_id: 'instance',
      server_epoch: 'epoch',
      client_session_id: 'session',
      models: [],
    },
  };
  const page = (items: object[]) => ({
    schema_version: 1,
    revision: 'one',
    availability: 'available',
    total: items.length,
    next_cursor: null,
    items,
  });
  const row = { name: 'notes.md', cancel_requested: false, revision: 'row' };
  const controller = {
    getSnapshot: () => state,
    subscribe: () => () => {},
    settingsSnapshot: vi.fn(async () => {
      throw new Error('offline');
    }),
    savedDocuments: vi.fn(async (_query?: string, status?: string) =>
      page(
        tried && status === 'failed'
          ? []
          : [
              {
                ...row,
                id: 'one',
                batch_id: 'client_1',
                status: tried ? 'queued' : 'failed',
                stage: 'parse',
                record_state: 'job_only',
                waiting: tried,
                updated_at: '',
                error_code: null,
              },
            ],
      ),
    ),
    documentQueue: vi.fn(async ({ kind }: { kind: string }) =>
      page([
        kind === 'jobs'
          ? { ...row, id: 'one', batch_id: 'client_1', status: 'failed' }
          : {
              ...row,
              id: 'client_1',
              batch_id: null,
              ...(tried
                ? {
                    status: 'paused',
                    pause_requested: true,
                    reason: 'asks',
                    sends_to: 'Far box',
                  }
                : { status: 'completed_with_errors', pause_requested: false }),
            },
      ]),
    ),
    documentDetail: vi.fn(async (id: string) => ({
      document: {
        ...row,
        id,
        batch_id: 'client_1',
        status: tried ? 'queued' : 'failed',
        stage: 'parse',
        record_state: 'job_only',
        updated_at: '',
        error_code: null,
        index_current: null,
        index_total: null,
        extraction_current: null,
        extraction_total: null,
        truncated: false,
        searchability: 'unknown',
      },
      extension: '.md',
      size_bytes: 10,
      created_at: '',
      completed_at: '',
      read_with: null,
      summary_id: '',
      summary: '',
      summary_truncated: false,
      sections: page([]),
      facts: page([]),
    })),
    reviewDocumentControl: vi.fn(async (action: string) => ({
      review_id: 'control',
      action,
      target_id: 'one',
      batch_ids: ['client_1'],
    })),
    executeDocumentControl: vi.fn(async (command: { command_id: string }) => {
      tried = true;
      return {
        command_id: command.command_id,
        status: 'completed',
        outcome: 'retried',
        target_id: 'one',
        batch_ids: ['client_1'],
      };
    }),
    reviewDocumentProcessing: vi.fn(
      async (conversation_id: string, batch_id: string, revision: string) => ({
        schema_version: 1,
        action: 'document.batch.process',
        conversation_id,
        batch_id,
        revision,
        review_id: 'review',
        policy_digest: 'digest',
        provider_work: true,
        knowledge_projection_scope: 'saved_knowledge',
        depth: 'read',
        asks,
        chat: {
          model_ref: 'model:custom_openai_far:reader',
          provider_id: 'custom_openai_far',
          execution_location: 'remote',
          connection: 'Far box',
        },
        embedding: { provider: 'local', execution_location: 'local' },
      }),
    ),
    executeDocumentProcessing: vi.fn(
      async (_conversation: string, command: { command_id: string }) => ({
        command_id: command.command_id,
        status: 'completed',
        batch_id: 'client_1',
        processing: 'admitted',
      }),
    ),
  };
  const runtime = {
    controller,
    platform: {},
    documentQueueOwner: owner(createDocumentQueueSession(controller as never)),
    documentProcessingOwner: owner(
      createDocumentProcessingSession(controller as never),
    ),
  } as never;
  const show = (content: React.ReactNode, at = '/') =>
    render(
      <RuntimeContext.Provider value={runtime}>
        <MemoryRouter initialEntries={[at]}>
          <OverlayProvider>{content}</OverlayProvider>
        </MemoryRouter>
      </RuntimeContext.Provider>,
    );
  return { controller, show };
}

it('Retry names who gets the document, and nothing starts before the yes', async () => {
  const { controller, show } = library(true);
  show(<KnowledgeDocuments scope="" projectNames={{}} />);
  await screen.findByText(/^Finished/);
  fireEvent.click(
    await screen.findByRole('button', { name: 'Retry notes.md' }),
  );
  expect(
    await screen.findByText(/Reading them sends their content to Far box\./),
  ).toBeVisible();
  expect(
    screen.getByText('Waits for you: reading sends it to Far box'),
  ).toBeVisible();
  expect(screen.queryByText('Trying again.')).toBeNull();
  expect(controller.executeDocumentProcessing).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Start reading' }));
  await waitFor(() =>
    expect(controller.executeDocumentProcessing).toHaveBeenCalledOnce(),
  );
});

it('Start reading brings the question of an upload never started into view', async () => {
  const { controller, show } = library(true);
  const read = controller.documentQueue.getMockImplementation()!;
  controller.documentQueue.mockImplementation(async (query) => {
    const found = await read(query);
    return {
      ...found,
      items: found.items.map((item) => ({
        ...item,
        status: 'paused',
        pause_requested: true,
      })),
    };
  });
  const seen: string[] = [];
  const before = Element.prototype.scrollIntoView;
  Element.prototype.scrollIntoView = function () {
    seen.push(this.textContent ?? '');
  };
  try {
    show(<KnowledgeDocuments scope="" projectNames={{}} />);
    fireEvent.click(
      await screen.findByRole('button', { name: 'Start reading notes.md' }),
    );
    await waitFor(() => expect(seen).toHaveLength(1));
    expect(seen[0]).toContain('Reading them sends their content to Far box.');
    expect(controller.executeDocumentProcessing).not.toHaveBeenCalled();
  } finally {
    Element.prototype.scrollIntoView = before;
  }
});

it('Retry pressed before the queue was read runs once it is', async () => {
  const { controller, show } = library(true);
  const read = controller.documentQueue.getMockImplementation()!;
  let answer = () => {};
  controller.documentQueue.mockImplementationOnce(async (query) => {
    await new Promise<void>((resolve) => (answer = resolve));
    return read(query);
  });
  show(<KnowledgeDocuments scope="" projectNames={{}} />);
  const retry = await screen.findByRole('button', { name: 'Retry notes.md' });
  fireEvent.click(retry);
  await waitFor(() => expect(retry).toBeDisabled());
  expect(controller.executeDocumentControl).not.toHaveBeenCalled();
  answer();
  expect(
    await screen.findByText(/Reading them sends their content to Far box\./),
  ).toBeVisible();
  expect(controller.executeDocumentControl).toHaveBeenCalledOnce();
});

it.each(['Documents', 'Review'])(
  'Retry that can’t run says so on its row, and can be pressed again (%s)',
  async (where) => {
    const { controller, show } = library(true);
    controller.reviewDocumentControl.mockRejectedValueOnce(new Error('lost'));
    const Shown =
      where === 'Review' ? KnowledgeDocumentsReview : KnowledgeDocuments;
    show(<Shown scope="" projectNames={{}} />);
    const retry = await screen.findByRole('button', { name: 'Retry notes.md' });
    const row = within(retry.closest('li')!);
    fireEvent.click(retry);
    expect(await row.findByRole('alert')).not.toBeEmptyDOMElement();
    fireEvent.click(
      await screen.findByRole('button', { name: 'Retry notes.md' }),
    );
    await waitFor(() =>
      expect(controller.executeDocumentControl).toHaveBeenCalledOnce(),
    );
  },
);

it('Retry goes on by itself when there is nothing left to ask', async () => {
  const { controller, show } = library(false);
  show(<KnowledgeDocuments scope="" projectNames={{}} />);
  await screen.findByText(/^Finished/);
  fireEvent.click(
    await screen.findByRole('button', { name: 'Retry notes.md' }),
  );
  await waitFor(() =>
    expect(controller.executeDocumentProcessing).toHaveBeenCalledOnce(),
  );
});

it.each([true, false])(
  'Retry in Review leads to the question in Documents only when there is one (%s)',
  async (asks) => {
    const { controller, show } = library(asks);
    const onOpen = vi.fn();
    show(
      <KnowledgeDocumentsReview scope="" projectNames={{}} onOpen={onOpen} />,
    );
    fireEvent.click(
      await screen.findByRole('button', { name: 'Retry notes.md' }),
    );
    if (asks) await waitFor(() => expect(onOpen).toHaveBeenCalledOnce());
    else
      await waitFor(() =>
        expect(controller.executeDocumentProcessing).toHaveBeenCalledOnce(),
      );
    expect(onOpen).toHaveBeenCalledTimes(asks ? 1 : 0);
    expect(controller.executeDocumentProcessing).toHaveBeenCalledTimes(
      asks ? 0 : 1,
    );
  },
);

it('Retry on a document’s own page starts it, and leads to its question', async () => {
  const { controller, show } = library(true);
  show(<KnowledgeDocuments scope="" projectNames={{}} />, '/?doc=one');
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
  await waitFor(() =>
    expect(controller.executeDocumentControl).toHaveBeenCalledOnce(),
  );
  expect(
    await screen.findByRole('region', { name: 'Document processing' }),
  ).toHaveTextContent('Far box');
  expect(controller.executeDocumentProcessing).not.toHaveBeenCalled();
});

it.each(['Retry pressed there', 'opened while it is being read'])(
  'A document’s own page follows its reading to the end: %s',
  async (way) => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const { controller, show } = library(false);
      const detail = controller.documentDetail.getMockImplementation()!;
      const queue = controller.documentQueue.getMockImplementation()!;
      let batch = way.startsWith('Retry') ? '' : 'running';
      let status = 'searchable';
      // Its upload's yes still holds: Retry runs at once, and the page stays.
      const execute =
        controller.executeDocumentControl.getMockImplementation()!;
      controller.executeDocumentControl.mockImplementation(async (command) => {
        batch = 'running';
        return execute(command);
      });
      controller.documentQueue.mockImplementation(async (query) => {
        const found = await queue(query);
        return batch && query.kind === 'batches'
          ? {
              ...found,
              items: found.items.map((item) => ({
                ...item,
                status: batch,
                pause_requested: false,
                reason: null,
              })),
            }
          : found;
      });
      controller.documentDetail.mockImplementation(async (id) => {
        const found = await detail(id);
        return batch
          ? {
              ...found,
              document: { ...found.document, status },
              summary: status === 'completed' ? 'The boiler, in short.' : '',
            }
          : found;
      });
      show(<KnowledgeDocuments scope="" projectNames={{}} />, '/?doc=one');
      if (way.startsWith('Retry'))
        fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
      await screen.findByText(/only searchable, so it has no summary/);
      await act(() => vi.advanceTimersByTimeAsync(10_000));

      // Read, while another document of its upload still goes on.
      status = 'completed';
      await act(() => vi.advanceTimersByTimeAsync(4_000));
      expect(screen.getByText('The boiler, in short.')).toBeVisible();

      // Its upload is done: nothing is asked for any more.
      batch = 'completed';
      await act(() => vi.advanceTimersByTimeAsync(10_000));
      controller.documentQueue.mockClear();
      controller.documentDetail.mockClear();
      await act(() => vi.advanceTimersByTimeAsync(30_000));
      expect(controller.documentQueue).not.toHaveBeenCalled();
      expect(controller.documentDetail).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  },
);
