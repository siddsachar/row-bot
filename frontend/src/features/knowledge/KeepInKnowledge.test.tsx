import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { DocumentKeepReview } from '../../api/types';
import { KeepInKnowledge, KeepInKnowledgeButton } from './KeepInKnowledge';

const mock = vi.hoisted(() => ({
  reviewDocumentKeep: vi.fn(),
  executeDocumentKeep: vi.fn(),
  documentKeepReceipt: vi.fn(),
  open: vi.fn(),
  close: vi.fn(),
}));
vi.mock('../../runtime', () => ({
  useRuntime: () => ({ controller: mock }),
  useOptionalRuntime: () => ({ controller: mock }),
}));
vi.mock('../../ui/overlays', () => ({
  useOverlay: () => ({ open: mock.open, close: mock.close }),
}));
vi.mock('../../api/place', async (original) => ({
  ...(await original<typeof import('../../api/place')>()),
  currentPlace: () => ({
    kind: 'this_computer',
    on: 'on this computer',
    name: 'this computer',
  }),
}));

const review: DocumentKeepReview = {
  schema_version: 1,
  action: 'document.keep',
  conversation_id: 'chat',
  attachment_ref: 'chat:file',
  name: 'manual.pdf',
  size_bytes: 4096,
  state: 'ready',
  document_id: null,
  reads: 40,
  chat: {
    provider_id: 'ollama',
    model_ref: 'model:ollama:qwen3.8:27b',
    execution_location: 'local',
  },
  embedding: { provider: 'local', execution_location: 'local' },
  review_id: 'review',
};
const receipt = (patch = {}) => ({
  command_id: 'command',
  status: 'completed',
  batch_id: 'client_batch',
  document_id: 'upload_a',
  processing: 'admitted',
  ...patch,
});
const show = (reason?: string) =>
  render(
    <MemoryRouter>
      <KeepInKnowledge
        conversation="chat"
        reference="chat:file"
        reason={reason}
      />
    </MemoryRouter>,
  );
beforeEach(() => {
  vi.clearAllMocks();
  mock.reviewDocumentKeep.mockResolvedValue(review);
  mock.executeDocumentKeep.mockResolvedValue(receipt());
});
afterEach(cleanup);

it('says what reading takes, and does nothing until a press', async () => {
  show('Long file: Row-Bot sees pages 1–15 of 310 at first.');
  expect(
    await screen.findByText(
      /About 40 reads with qwen3.8:27b on this computer\./,
    ),
  ).toBeVisible();
  expect(screen.getByText(/^Long file/)).toBeVisible();
  expect(screen.queryByText(/may cost money/)).not.toBeInTheDocument();
  expect(mock.executeDocumentKeep).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  expect(mock.close).toHaveBeenCalled();
  expect(mock.executeDocumentKeep).not.toHaveBeenCalled();
});

it('says where a cloud model takes the document', async () => {
  mock.reviewDocumentKeep.mockResolvedValue({
    ...review,
    chat: {
      provider_id: 'openai',
      model_ref: 'model:openai:gpt-4o',
      execution_location: 'cloud',
    },
  });
  show();
  expect(
    await screen.findByText(/reads with gpt-4o in the cloud\./),
  ).toHaveTextContent(
    /Reading it all sends the document to OpenAI, and may cost money\.$/,
  );
  expect(screen.getByText(/lets any chat find passages/)).not.toHaveTextContent(
    /OpenAI/,
  );
  // Search runs here, so only searchable keeps it here.
  expect(screen.queryByText(/^Either way/)).not.toBeInTheDocument();
});

it('says memory is off, and only offers to make it searchable', async () => {
  mock.reviewDocumentKeep.mockResolvedValue({ ...review, memory_off: true });
  show();
  expect(
    await screen.findByText(
      'Memory is off, so Row-Bot only makes it searchable.',
    ),
  ).toBeVisible();
  expect(screen.queryByText(/reads with/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Read all' })).toBeNull();
  fireEvent.click(
    screen.getByRole('button', { name: 'Only make it searchable' }),
  );
  expect(
    await screen.findByText(/Row-Bot is making it searchable\./),
  ).toBeVisible();
  expect(mock.executeDocumentKeep.mock.calls[0][0].payload.depth).toBe(
    'search',
  );
});

it('says a cloud search model gets the text whichever way it is kept', async () => {
  mock.reviewDocumentKeep.mockResolvedValue({
    ...review,
    embedding: { provider: 'openai', execution_location: 'remote' },
  });
  show();
  expect(
    await screen.findByText(
      'Either way, its text goes to OpenAI to make it searchable.',
    ),
  ).toBeVisible();
  // The reader is here: nothing says that reading sends it anywhere.
  expect(
    screen.getByText(/reads with qwen3.8:27b on this computer\./),
  ).not.toHaveTextContent(/sends|OpenAI/);
});

it("names the person's own server, and never calls it the cloud or paid", async () => {
  mock.reviewDocumentKeep.mockResolvedValue({
    ...review,
    chat: {
      provider_id: 'custom_openai_rack',
      model_ref: 'model:custom_openai_rack:qwen3.8',
      execution_location: 'remote',
      connection: 'Rack server',
    },
  });
  show();
  expect(
    await screen.findByText(/reads with qwen3.8 through Rack server\./),
  ).toHaveTextContent(/sends the document to Rack server\./);
  expect(screen.queryByText(/cloud|cost money/)).not.toBeInTheDocument();
});

it.each([
  ['Read all', 'read', /Row-Bot is reading it/],
  ['Only make it searchable', 'search', /Row-Bot is making it searchable/],
])('%s keeps it once and links to its page', async (name, depth, words) => {
  show();
  const press = await screen.findByRole('button', { name });
  fireEvent.click(press);
  fireEvent.click(press);
  expect(await screen.findByText(words)).toBeVisible();
  expect(mock.executeDocumentKeep).toHaveBeenCalledTimes(1);
  expect(mock.executeDocumentKeep.mock.calls[0][0]).toMatchObject({
    type: 'document.keep',
    payload: {
      conversation_id: 'chat',
      attachment_ref: 'chat:file',
      depth,
      review_id: 'review',
    },
  });
  expect(
    screen.getByRole('link', { name: 'Open it in Knowledge' }),
  ).toHaveAttribute('href', '/?tab=knowledge&view=documents&doc=upload_a');
});

it('links to a document that is already in Knowledge', async () => {
  mock.reviewDocumentKeep.mockResolvedValue({
    ...review,
    state: 'in_knowledge',
    document_id: 'upload_b',
    review_id: null,
  });
  show();
  expect(await screen.findByText(/Already in Knowledge/)).toBeVisible();
  expect(screen.getByRole('link')).toHaveAttribute(
    'href',
    '/?tab=knowledge&view=documents&doc=upload_b',
  );
  expect(
    screen.queryByRole('button', { name: 'Read all' }),
  ).not.toBeInTheDocument();
});

it('looks again after a refusal, and says why', async () => {
  mock.executeDocumentKeep.mockRejectedValue({
    code: 'document_processing_policy_changed',
  });
  mock.documentKeepReceipt.mockRejectedValue({
    code: 'document_upload_unavailable',
  });
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Read all' }));
  expect(await screen.findByRole('alert')).toBeVisible();
  await waitFor(() => expect(mock.reviewDocumentKeep).toHaveBeenCalledTimes(2));
  expect(await screen.findByRole('button', { name: 'Read all' })).toBeEnabled();
});

it('checks a press that was never answered instead of sending another', async () => {
  mock.executeDocumentKeep.mockRejectedValue(new Error('offline'));
  mock.documentKeepReceipt.mockRejectedValueOnce(new Error('offline'));
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Read all' }));
  const again = await screen.findByRole('button', { name: 'Check again' });
  await waitFor(() => expect(again).toBeEnabled());
  expect(
    screen.queryByRole('button', { name: 'Read all' }),
  ).not.toBeInTheDocument();
  mock.documentKeepReceipt.mockResolvedValue(receipt({ processing: 'paused' }));
  fireEvent.click(again);
  expect(await screen.findByText(/reading didn't start/)).toBeVisible();
  expect(mock.executeDocumentKeep).toHaveBeenCalledTimes(1);
});

it('offers the button only for a document Knowledge can keep', () => {
  const { rerender } = render(
    <KeepInKnowledgeButton reference="chat:file" name="photo.png" />,
  );
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
  rerender(<KeepInKnowledgeButton reference="chat:file" name="Manual.PDF" />);
  fireEvent.click(
    screen.getByRole('button', { name: 'Keep Manual.PDF in Knowledge' }),
  );
  expect(mock.open).toHaveBeenCalledTimes(1);
});
