import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import { setPlace } from '../../api/place';
import { RuntimeContext } from '../../runtime';
import {
  createDocumentProcessingSession,
  DocumentProcessingPanel,
  SETTINGS_PROCESSING_SCOPE,
  type DocumentProcessingController,
  type DocumentProcessingReceipt,
  type DocumentProcessingReview,
} from './DocumentProcessingPanel';
import {
  createDocumentJobsSession,
  DocumentJobs,
  type DocumentQueueItem,
  type DocumentQueuePage,
} from './DocumentJobs';

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}
function fixture() {
  const state = {
    handshake: {
      instance_id: 'instance',
      server_epoch: 'epoch',
      client_session_id: 'session',
    },
    selectedConversationId: 'chat',
  };
  const listeners = new Set<() => void>();
  const controller = {
    getSnapshot: () =>
      state as unknown as ReturnType<ClientController['getSnapshot']>,
    subscribe: (fn: () => void) => {
      listeners.add(fn);
      return () => {
        listeners.delete(fn);
      };
    },
    reviewDocumentProcessing: vi.fn<
      DocumentProcessingController['reviewDocumentProcessing']
    >(async (conversation_id, batch_id, _revision, depth = 'read') => ({
      schema_version: 1,
      action: 'document.batch.process',
      conversation_id,
      batch_id,
      revision: 'full-reviewed-scope',
      policy_digest: 'policy',
      provider_work: true,
      knowledge_projection_scope: 'saved_knowledge',
      depth,
      review_id: 'review',
      chat: {
        provider_id: 'openai',
        model_ref: 'model:openai:synthetic',
        execution_location: 'cloud',
      },
      embedding: { provider: 'local', execution_location: 'local' },
    })),
    executeDocumentProcessing: vi.fn<
      DocumentProcessingController['executeDocumentProcessing']
    >(async (_, original) => ({
      command_id: original.command_id,
      status: 'completed',
      batch_id: original.payload.batch_id,
      processing: 'admitted',
    })),
    documentProcessingReceipt: vi.fn<
      DocumentProcessingController['documentProcessingReceipt']
    >(async (_, command_id) => ({
      command_id,
      status: 'completed',
      batch_id: 'client_batch',
      processing: 'admitted',
    })),
  } satisfies DocumentProcessingController;
  let sequence = 0;
  const owner = createDocumentProcessingSession(
    controller,
    () => `command-${++sequence}`,
  );
  owner.select('chat', 'client_batch', 'row-revision');
  return {
    owner,
    controller,
    state,
    notify: () => listeners.forEach((fn) => fn()),
  };
}

it('shows where the content goes before it starts, then starts in one click with the reviewed scope', async () => {
  const f = fixture();
  const admitted = vi.fn();
  render(<DocumentProcessingPanel owner={f.owner} onAdmitted={admitted} />);
  // Choosing a batch checks it at once (no provider work): who gets it
  // shows before anything starts.
  expect(
    await screen.findByText(/^Reading them sends their content to OpenAI\./),
  ).toBeVisible();
  expect(f.controller.reviewDocumentProcessing).toHaveBeenCalledTimes(1);
  expect(f.controller.executeDocumentProcessing).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Start reading' }));
  await screen.findByText(/Processing started. Documents may still/);
  expect(f.controller.reviewDocumentProcessing).toHaveBeenCalledTimes(1);
  expect(f.controller.executeDocumentProcessing).toHaveBeenCalledWith('chat', {
    command_id: 'command-1',
    type: 'document.batch.process',
    payload: {
      conversation_id: 'chat',
      batch_id: 'client_batch',
      revision: 'full-reviewed-scope',
      depth: 'read',
      review_id: 'review',
    },
  });
  expect(admitted).toHaveBeenCalledTimes(1);
  f.owner.dispose();
});

it('retains exact review and original across remount and conversation navigation', async () => {
  const f = fixture();
  const response = deferred<DocumentProcessingReceipt>();
  f.controller.executeDocumentProcessing.mockReturnValue(response.promise);
  await f.owner.review();
  const view = render(<DocumentProcessingPanel owner={f.owner} />);
  view.unmount();
  f.state.selectedConversationId = 'other';
  f.notify();
  render(<DocumentProcessingPanel owner={f.owner} />);
  // The line names the conversation in words and keeps its id on hover.
  expect(
    screen.getByText('Conversation: Selected conversation'),
  ).toHaveAttribute('title', 'chat');
  let running!: Promise<void>;
  act(() => {
    running = f.owner.confirm();
  });
  expect(() => f.owner.select('other', 'client_other', 'revision')).toThrow(
    'document_processing_pending',
  );
  await act(async () => {
    response.resolve({ command_id: 'command-1', status: 'partial' });
    await running;
  });
  expect(f.owner.getSnapshot().pending).toBe(true);
  await act(() => f.owner.refresh());
  expect(f.controller.documentProcessingReceipt).toHaveBeenCalledWith(
    'chat',
    'command-1',
  );
  expect(f.controller.executeDocumentProcessing).toHaveBeenCalledTimes(1);
  f.owner.dispose();
});

it('keeps uncertain original after lost response and reads only its receipt', async () => {
  const f = fixture();
  f.controller.executeDocumentProcessing.mockRejectedValue(
    new Error('lost response'),
  );
  await f.owner.review();
  await expect(f.owner.confirm()).rejects.toThrow('lost response');
  await expect(f.owner.confirm()).rejects.toThrow(
    'document_processing_pending',
  );
  expect(() => f.owner.select('chat', 'client_other', 'new')).toThrow();
  render(<DocumentProcessingPanel owner={f.owner} />);
  expect(
    screen.queryByRole('button', { name: 'Start reading' }),
  ).not.toBeInTheDocument();
  await act(() => f.owner.refresh());
  expect(f.controller.executeDocumentProcessing).toHaveBeenCalledTimes(1);
  expect(f.owner.getSnapshot().pending).toBe(false);
  f.owner.dispose();
});

it.each(['success', 'failure'])(
  'purges for another Row-Bot and ignores late %s',
  async (outcome) => {
    const f = fixture();
    const response = deferred<DocumentProcessingReceipt>();
    f.controller.executeDocumentProcessing.mockReturnValue(response.promise);
    await f.owner.review();
    const running = f.owner.confirm().catch(() => undefined);
    f.state.handshake.instance_id = 'replacement';
    f.notify();
    if (outcome === 'success')
      response.resolve({
        command_id: 'command-1',
        status: 'completed',
        batch_id: 'client_batch',
        processing: 'admitted',
      });
    else response.reject(new Error('late failure'));
    await running;
    expect(f.owner.getSnapshot()).toMatchObject({
      revoked: true,
      original: null,
      review: null,
      selection: null,
      error: '',
    });
    expect(f.owner.hasRetained()).toBe(false);
    f.owner.dispose();
  },
);

it('does not restore a late review after disposal', async () => {
  const f = fixture();
  const response = deferred<DocumentProcessingReview>();
  const valid = await f.controller.reviewDocumentProcessing(
    'chat',
    'client_batch',
    'row',
  );
  f.controller.reviewDocumentProcessing.mockReturnValue(response.promise);
  const running = f.owner.review().catch(() => undefined);
  f.owner.dispose();
  response.resolve(valid);
  await running;
  expect(f.owner.getSnapshot().review).toBeNull();
});

it.each(['command', 'batch', 'outcome'])(
  'rejects a mismatched completed %s receipt and never notifies admitted',
  async (kind) => {
    const f = fixture();
    f.controller.executeDocumentProcessing.mockImplementation(
      async (_, original) => ({
        command_id: kind === 'command' ? 'foreign' : original.command_id,
        status: 'completed',
        batch_id: kind === 'batch' ? 'foreign' : 'client_batch',
        ...(kind === 'outcome' ? {} : { processing: 'admitted' as const }),
      }),
    );
    await f.owner.review();
    await expect(f.owner.confirm()).rejects.toThrow(
      'document_processing_receipt_mismatch',
    );
    const admitted = vi.fn();
    render(<DocumentProcessingPanel owner={f.owner} onAdmitted={admitted} />);
    expect(admitted).not.toHaveBeenCalled();
    expect(f.owner.getSnapshot().pending).toBe(true);
    f.owner.dispose();
  },
);

it('does not retain a terminal attempt history or exhaust a lifetime cap', async () => {
  const f = fixture();
  for (let index = 0; index < 40; index++) {
    f.owner.select('chat', `client_${index}`, `revision-${index}`);
    await f.owner.review();
    await f.owner.confirm();
  }
  expect(f.controller.executeDocumentProcessing).toHaveBeenCalledTimes(40);
  expect(f.owner.getSnapshot().original?.command_id).toBe('command-40');
  f.owner.dispose();
});

it('refuses a review returned for another conversation before command creation', async () => {
  const f = fixture();
  const value = await f.controller.reviewDocumentProcessing(
    'other',
    'client_batch',
    'row',
  );
  f.controller.reviewDocumentProcessing.mockResolvedValue(value);
  await expect(f.owner.review()).rejects.toThrow(
    'document_processing_review_mismatch',
  );
  expect(f.owner.getSnapshot().review).toBeNull();
  expect(f.owner.getSnapshot().original).toBeNull();
  expect(f.controller.executeDocumentProcessing).not.toHaveBeenCalled();
  f.owner.dispose();
});

it('notifies verified admission once across remount and repeated receipt reads', async () => {
  const f = fixture();
  await f.owner.review();
  await f.owner.confirm();
  const admitted = vi.fn();
  const view = render(
    <DocumentProcessingPanel owner={f.owner} onAdmitted={admitted} />,
  );
  expect(admitted).toHaveBeenCalledTimes(1);
  view.unmount();
  render(<DocumentProcessingPanel owner={f.owner} onAdmitted={admitted} />);
  await act(() => f.owner.refresh());
  expect(admitted).toHaveBeenCalledTimes(1);
  expect(f.controller.executeDocumentProcessing).toHaveBeenCalledTimes(1);
  f.owner.dispose();
});

it('offers processing only for eligible paused client batches without dispatching', async () => {
  const item: DocumentQueueItem = {
    id: 'client_batch',
    batch_id: null,
    name: '',
    status: 'paused',
    stage: null,
    pause_requested: true,
    cancel_requested: false,
    attempt: null,
    index_current: null,
    index_total: null,
    extraction_current: null,
    extraction_total: null,
    error_code: null,
    revision: 'saved',
  };
  const session = createDocumentJobsSession(
    {
      batches: async () => ({
        availability: 'available',
        items: [
          item,
          { ...item, id: 'legacy' },
          { ...item, id: 'client_cancelled', cancel_requested: true },
          { ...item, id: 'client_running', status: 'extracting' },
        ],
        next_cursor: null,
        total: 4,
        revision: 'page',
      }),
      jobs: vi.fn(),
      review: vi.fn(),
      execute: vi.fn(),
      receipt: vi.fn(),
    },
    () => undefined,
  );
  await session.load();
  const select = vi.fn();
  render(<DocumentJobs session={session} onProcess={select} />);
  expect(
    screen.getAllByRole('button', { name: /^Start reading / }),
  ).toHaveLength(1);
  // A batch waiting to be read offers Start reading only, not Resume too (F26);
  // the other three still offer Resume.
  expect(screen.getAllByRole('button', { name: 'Resume' })).toHaveLength(3);
  fireEvent.click(screen.getByRole('button', { name: 'Start reading Upload' }));
  expect(select).toHaveBeenCalledWith(item);
});

it('processes from Settings without any conversation and says a refusal in words', async () => {
  const f = fixture();
  f.owner.select(
    SETTINGS_PROCESSING_SCOPE,
    'client_settings',
    'row-revision',
    'Quarterly report.pdf and 2 more',
  );
  f.controller.reviewDocumentProcessing.mockRejectedValueOnce({
    code: 'document_processing_proof_unavailable',
  });
  render(<DocumentProcessingPanel owner={f.owner} />);
  expect(
    await screen.findByText(/couldn't confirm which documents to process/),
  ).toBeVisible();
  expect(f.controller.reviewDocumentProcessing).toHaveBeenCalledWith(
    SETTINGS_PROCESSING_SCOPE,
    'client_settings',
    'row-revision',
    'read',
  );
  expect(screen.queryByText(/^Conversation:/)).not.toBeInTheDocument();
  expect(
    screen.getByText('Documents: Quarterly report.pdf and 2 more'),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
  expect(
    await screen.findByRole('button', { name: 'Start reading' }),
  ).toBeVisible();
  expect(
    screen.getByText(/runs on this computer|sends their content/),
  ).toBeVisible();
  f.owner.dispose();
});

afterEach(() => setPlace(null));

it('says where local processing runs: this computer here, the Row-Bot server elsewhere (U7)', async () => {
  const local = async () => {
    const f = fixture();
    f.controller.reviewDocumentProcessing.mockImplementationOnce(
      async (conversation_id, batch_id) => ({
        ...(await fixture().controller.reviewDocumentProcessing(
          conversation_id,
          batch_id,
          'row-revision',
        )),
        chat: {
          provider_id: 'ollama',
          model_ref: 'model:ollama:synthetic',
          execution_location: 'local',
        },
      }),
    );
    const view = render(<DocumentProcessingPanel owner={f.owner} />);
    return { view, owner: f.owner };
  };
  let shown = await local();
  expect(
    await screen.findByText(/^Everything runs on this computer\./),
  ).toBeVisible();
  expect(screen.getByText(/^Embeddings: .* · on this computer$/)).toBeVisible();
  shown.view.unmount();
  shown.owner.dispose();
  setPlace({ kind: 'hosted', host_name: 'PikaPods' });
  shown = await local();
  expect(
    await screen.findByText(
      /^Everything runs on your Row-Bot server at PikaPods\./,
    ),
  ).toBeVisible();
  expect(
    screen.getByText(/^Embeddings: .* · on your Row-Bot server at PikaPods$/),
  ).toBeVisible();
  shown.view.unmount();
  shown.owner.dispose();
});

it("names the person's own server before anything is sent to it, never the cloud", async () => {
  const f = fixture();
  f.controller.reviewDocumentProcessing.mockImplementationOnce(
    async (conversation_id, batch_id) => ({
      ...(await fixture().controller.reviewDocumentProcessing(
        conversation_id,
        batch_id,
        'row-revision',
      )),
      chat: {
        provider_id: 'custom_openai_rack',
        model_ref: 'model:custom_openai_rack:qwen3.8',
        execution_location: 'remote',
        connection: 'Rack server',
      },
    }),
  );
  render(<DocumentProcessingPanel owner={f.owner} />);
  expect(
    await screen.findByText('Chat model: qwen3.8 · through Rack server'),
  ).toBeVisible();
  expect(
    screen.getByText(
      /^Reading them sends their content to Rack server\. Results/,
    ),
  ).toBeVisible();
  expect(screen.queryByText(/cloud/)).not.toBeInTheDocument();
  f.owner.dispose();
});

it('names who gets the text of documents that are only made searchable', async () => {
  const f = fixture();
  const real = f.controller.reviewDocumentProcessing.getMockImplementation()!;
  f.controller.reviewDocumentProcessing.mockImplementation(async (...args) => ({
    ...(await real(...args)),
    chat: {
      provider_id: 'ollama',
      model_ref: 'model:ollama:qwen3.8:27b',
      execution_location: 'local',
    },
    embedding: { provider: 'openai', execution_location: 'remote' },
  }));
  render(<DocumentProcessingPanel owner={f.owner} />);
  expect(
    await screen.findByText(
      /^Either way, their text goes to OpenAI to make them searchable\./,
    ),
  ).toBeVisible();
  expect(screen.queryByText(/Reading them sends/)).not.toBeInTheDocument();
  const only = screen.getByRole('button', { name: 'Only make searchable' });
  fireEvent.focus(only);
  expect(
    (await screen.findAllByText(/Their text still goes to OpenAI\./)).length,
  ).toBeGreaterThan(0);
  fireEvent.click(only);
  expect(
    await screen.findByText(
      /^Their text goes to OpenAI to make them searchable\./,
    ),
  ).toBeVisible();
  expect(screen.queryByText(/^Chat model/)).not.toBeInTheDocument();
  f.owner.dispose();
});

it('says memory is off, names no reader, and only makes them searchable', async () => {
  const f = fixture();
  const real = f.controller.reviewDocumentProcessing.getMockImplementation()!;
  f.controller.reviewDocumentProcessing.mockImplementation(async (...args) => ({
    ...(await real(...args)),
    depth: 'search',
    memory_off: true,
  }));
  render(
    <DocumentProcessingPanel owner={f.owner} modelControl="Read them with" />,
  );
  expect(
    await screen.findByText(
      'Memory is off, so Row-Bot only makes them searchable.',
    ),
  ).toBeVisible();
  expect(
    screen.getByRole('heading', { name: 'Make saved documents searchable' }),
  ).toBeVisible();
  expect(screen.queryByText(/OpenAI|Chat model|Read them with/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Start reading' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Only make searchable' }));
  await screen.findByText(/Processing started/);
  expect(
    f.controller.executeDocumentProcessing.mock.calls[0][1].payload,
  ).toMatchObject({ depth: 'search', review_id: 'review' });
  f.owner.dispose();
});

const queued = (patch: Partial<DocumentQueueItem>): DocumentQueuePage => ({
  revision: 'page',
  availability: 'available',
  total: 1,
  next_cursor: null,
  items: [
    { id: 'client_batch', status: 'paused', cancel_requested: false, ...patch },
  ] as DocumentQueueItem[],
});

it('goes once its batch is cancelled, finished or cleared, and stays while it waits', async () => {
  for (const gone of [
    queued({ status: 'cancelled' }),
    queued({ status: 'running', cancel_requested: true }),
    queued({ id: 'client_other' }),
  ]) {
    const f = fixture();
    f.controller.reviewDocumentProcessing.mockRejectedValueOnce(
      new Error('offline'),
    );
    const view = render(<DocumentProcessingPanel owner={f.owner} />);
    expect(await screen.findByText('Processing needs attention')).toBeVisible();
    act(() => f.owner.settle(queued({})));
    expect(screen.getByText('Processing needs attention')).toBeVisible();
    act(() => f.owner.settle(gone));
    expect(screen.queryByText('Processing needs attention')).toBeNull();
    expect(f.owner.hasRetained()).toBe(false);
    view.unmount();
    f.owner.dispose();
  }
});

it('keeps a batch it started, and Check processing, until the queue lists it finished', async () => {
  const f = fixture();
  const view = render(<DocumentProcessingPanel owner={f.owner} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Start reading' }));
  await screen.findByText(/Processing started. Documents may still/);
  act(() => f.owner.settle(queued({ status: 'running' })));
  expect(
    screen.getByText(/Processing started. Documents may still/),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Check processing' }));
  await screen.findByText(/Processing started. Documents may still/);
  expect(f.controller.documentProcessingReceipt).toHaveBeenCalledWith(
    'chat',
    'command-1',
  );
  act(() => f.owner.settle(queued({ status: 'completed' })));
  expect(
    screen.queryByRole('region', { name: 'Document processing' }),
  ).toBeNull();
  view.unmount();
  f.owner.dispose();
});

it('offers the model choice when none is set, and checks again once one is chosen', async () => {
  const f = fixture();
  f.controller.reviewDocumentProcessing.mockRejectedValueOnce({
    code: 'document_processing_model_unavailable',
  });
  const panel = (model: string) => (
    <DocumentProcessingPanel
      owner={f.owner}
      model={model}
      modelControl={<button>Read documents with</button>}
    />
  );
  const view = render(panel(''));
  expect(await screen.findByText(/needs a model/)).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Read documents with' }),
  ).toBeVisible();
  view.rerender(panel('model:openai:synthetic'));
  expect(
    await screen.findByRole('button', { name: 'Start reading' }),
  ).toBeVisible();
  expect(screen.queryByText(/needs a model/)).toBeNull();
  expect(f.controller.reviewDocumentProcessing).toHaveBeenCalledTimes(2);
  f.owner.dispose();
});

it('leads to the model settings when there is no model to choose here', async () => {
  const f = fixture();
  f.controller.reviewDocumentProcessing.mockRejectedValueOnce({
    code: 'document_processing_model_unavailable',
  });
  render(
    <RuntimeContext.Provider
      value={{ controller: f.controller as never, platform: {} as never }}
    >
      <MemoryRouter>
        <DocumentProcessingPanel owner={f.owner} />
        <Where />
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  fireEvent.click(
    await screen.findByRole('button', { name: 'Choose a model' }),
  );
  expect(screen.getByLabelText('Location')).toHaveTextContent(
    '/settings/models',
  );
  f.owner.dispose();
});

function Where() {
  return <output aria-label="Location">{useLocation().pathname}</output>;
}

it('only makes documents searchable, with the models it showed', async () => {
  const f = fixture();
  render(<DocumentProcessingPanel owner={f.owner} />);
  const press = await screen.findByRole('button', {
    name: 'Only make searchable',
  });
  // Another model since: its new check shows, and nothing starts.
  const changed = await f.controller.reviewDocumentProcessing(
    'chat',
    'client_batch',
    'row-revision',
    'search',
  );
  f.controller.reviewDocumentProcessing.mockResolvedValueOnce({
    ...changed,
    chat: { ...changed.chat, model_ref: 'model:openai:another' },
  });
  fireEvent.click(press);
  await waitFor(() =>
    expect(f.controller.reviewDocumentProcessing).toHaveBeenCalledTimes(4),
  );
  await waitFor(() => expect(press).toBeEnabled());
  expect(f.controller.executeDocumentProcessing).not.toHaveBeenCalled();
  fireEvent.click(press);
  await screen.findByText(/Processing started/);
  expect(
    f.controller.executeDocumentProcessing.mock.calls[0][1].payload.depth,
  ).toBe('search');
  f.owner.dispose();
});
