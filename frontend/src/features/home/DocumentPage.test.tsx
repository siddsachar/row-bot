import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { DocumentDetail } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { WorkspaceActionsContext } from '../shell/workspace-actions';
import DocumentPage, { readWithWords } from './DocumentPage';

const owner = <T,>(value: T) => ({ get: () => value });

type Summary = NonNullable<DocumentDetail['document']>;

function summary(overrides: Partial<Summary> = {}): Summary {
  return {
    id: 'guide',
    name: 'Field guide.pdf',
    status: 'completed',
    stage: 'finalize',
    record_state: 'saved',
    index_current: 41,
    index_total: 41,
    extraction_current: 9,
    extraction_total: 9,
    updated_at: '2026-12-20T09:00:00+00:00',
    truncated: false,
    searchability: 'unknown',
    error_code: null,
    projects: [{ id: 'garden', name: 'Garden' }],
    waiting: false,
    batch_id: 'client_batch',
    ...overrides,
  };
}

const page = <T,>(
  items: T[],
  next: string | null = null,
  total = items.length,
) => ({
  schema_version: 1 as const,
  revision: 'r'.repeat(64),
  items,
  total,
  next_cursor: next,
  availability: 'available' as const,
});

function detail(overrides: Partial<DocumentDetail> = {}): DocumentDetail {
  return {
    schema_version: 1,
    availability: 'available',
    document: summary(),
    extension: '.pdf',
    size_bytes: 2 * 1024 * 1024,
    created_at: '2026-12-19T09:00:00+00:00',
    completed_at: '2026-12-20T09:00:00+00:00',
    read_with: {
      model_ref: 'model:ollama:qwen3.8:27b',
      provider_id: 'ollama',
      execution_location: 'local',
    },
    summary_id: 'hub',
    summary: 'A guide to the birds of the coast and the hills.',
    summary_truncated: false,
    sections: page(
      [
        { index: 0, summary: 'Birds of the coast.', truncated: false },
        { index: 1, summary: 'Birds of the hills.', truncated: false },
      ],
      'more-sections',
      3,
    ),
    facts: page([
      {
        id: 'heron',
        entity_type: 'fact',
        subject: 'Grey heron',
        description: 'Grey herons nest on the coast in spring.',
        updated_at: '',
        truncated: false,
        saved_state: 'saved',
        semantic_state: 'unknown',
      },
    ]),
    ...overrides,
  } as DocumentDetail;
}

function show(
  read: DocumentDetail,
  props: Partial<Parameters<typeof DocumentPage>[0]> = {},
) {
  const controller = {
    getSnapshot: () => ({}),
    subscribe: () => () => {},
    documentDetail: vi.fn(async (_id: string, sections?: string) =>
      sections
        ? detail({
            sections: page(
              [{ index: 2, summary: 'Where to watch them.', truncated: false }],
              null,
              3,
            ),
          })
        : read,
    ),
  };
  const editor = { open: vi.fn() };
  const newChat = vi.fn();
  const onBack = vi.fn();
  render(
    <RuntimeContext.Provider
      value={
        { controller, platform: {}, knowledgeOwner: owner(editor) } as never
      }
    >
      <WorkspaceActionsContext.Provider
        value={{ resetLayout: vi.fn(), newChat }}
      >
        <MemoryRouter>
          <DocumentPage id="guide" onBack={onBack} {...props} />
        </MemoryRouter>
      </WorkspaceActionsContext.Provider>
    </RuntimeContext.Provider>,
  );
  return { controller, editor, newChat, onBack };
}

it('shows what the document is, who read it, its summary, sections and facts', async () => {
  const { editor, newChat, onBack } = show(detail());
  const document = await screen.findByRole('region', {
    name: 'Field guide.pdf',
  });
  expect(
    within(document).getByRole('heading', { name: 'Field guide.pdf' }),
  ).toBeVisible();
  expect(screen.getByText('Read in full')).toBeVisible();
  expect(screen.getByText('PDF · 2.0 MB')).toBeVisible();
  expect(screen.getByText(/^Read with qwen3\.8:27b on /)).toBeVisible();
  expect(screen.getByRole('link', { name: 'Garden' })).toBeVisible();
  expect(
    screen.getByText('A guide to the birds of the coast and the hills.'),
  ).toBeVisible();
  const sections = screen.getByRole('region', { name: 'Sections · 3' });
  expect(within(sections).getAllByRole('listitem')).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: 'Show more sections' }));
  expect(
    await within(sections).findByText('Where to watch them.'),
  ).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Show more sections' }),
  ).toBeNull();

  fireEvent.click(screen.getByRole('button', { name: 'Open Grey heron' }));
  expect(editor.open).toHaveBeenCalledWith('heron');
  fireEvent.click(screen.getByRole('button', { name: 'Edit summary' }));
  expect(editor.open).toHaveBeenCalledWith('hub');
  fireEvent.click(screen.getByRole('button', { name: 'Ask about this' }));
  expect(newChat).toHaveBeenCalledWith('About Field guide.pdf: ');
  fireEvent.click(screen.getByRole('button', { name: 'Documents' }));
  expect(onBack).toHaveBeenCalledOnce();
});

it('a document only made searchable shows what it has, and a failed one offers Retry', async () => {
  const onRetry = vi.fn();
  show(
    detail({
      document: summary({ status: 'failed', error_code: 'unsupported_type' }),
      read_with: null,
      summary_id: '',
      summary: '',
      sections: page([]),
      facts: page([]),
    }),
    { onRetry },
  );
  expect(
    await screen.findByText(
      'Row-Bot writes a summary once it has read the whole document.',
    ),
  ).toBeVisible();
  expect(screen.queryByText(/^Read with/)).toBeNull();
  expect(screen.queryByRole('region', { name: /^Sections/ })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Edit summary' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(onRetry).toHaveBeenCalledWith(
    expect.objectContaining({ id: 'guide' }),
  );
});

it('a removed document has no actions, and an unknown one says it is not in Knowledge', async () => {
  const onRemove = vi.fn();
  show(detail({ document: summary({ record_state: 'removed' }) }), {
    onRemove,
  });
  expect(await screen.findByText('Removed')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Remove' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Ask about this' })).toBeNull();
});

it('says when the document is not in Knowledge', async () => {
  show(detail({ document: null }));
  expect(
    await screen.findByText(
      "This document isn't in Knowledge. It may have been removed.",
    ),
  ).toBeVisible();
});

it('says the model ran in the cloud when it did', () => {
  expect(
    readWithWords({
      model_ref: 'model:openai:gpt-5',
      provider_id: 'openai',
      execution_location: 'remote',
    }),
  ).toBe('Read with gpt-5 in the cloud');
  expect(readWithWords(null)).toBe('');
});

it('a document read in full without a summary never promises one', async () => {
  show(detail({ summary: '', summary_id: '' }));
  expect(
    await screen.findByText('Row-Bot has no summary of this document.'),
  ).toBeVisible();
  expect(screen.queryByText(/writes a summary once/)).toBeNull();
});
