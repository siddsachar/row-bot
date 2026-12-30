import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import type { DocumentDetail } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { WorkspaceActionsContext } from '../shell/workspace-actions';
import DocumentPage, {
  citedPlace,
  FOLLOW_MS,
  readWithWords,
} from './DocumentPage';

afterEach(() => vi.useRealTimers());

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
  now?: (sections?: string) => DocumentDetail,
) {
  const controller = {
    getSnapshot: () => ({}),
    subscribe: () => () => {},
    documentPassage: vi.fn(
      async (_id: string, at: { page?: number; part?: number }) => ({
        schema_version: 1 as const,
        page: at.page ?? null,
        text: at.page === 99 ? '' : 'Grey herons nest in the reeds.',
        truncated: false,
      }),
    ),
    documentDetail: vi.fn(async (_id: string, sections?: string) =>
      now
        ? now(sections)
        : sections
          ? detail({
              sections: page(
                [
                  {
                    index: 2,
                    summary: 'Where to watch them.',
                    truncated: false,
                  },
                ],
                null,
                3,
              ),
            })
          : read,
    ),
  };
  const heard = new Set<() => void>();
  let opened = false;
  const window = (open: boolean) => {
    opened = open;
    heard.forEach((listener) => listener());
  };
  const editor = {
    open: vi.fn(() => window(true)),
    close: () => window(false),
    selected: () => opened,
    subscribe: (listener: () => void) => {
      heard.add(listener);
      return () => heard.delete(listener);
    },
  };
  const newChat = vi.fn();
  const onBack = vi.fn();
  const drawn = (now: typeof props) => (
    <RuntimeContext.Provider
      value={
        { controller, platform: {}, knowledgeOwner: owner(editor) } as never
      }
    >
      <WorkspaceActionsContext.Provider
        value={{ resetLayout: vi.fn(), newChat }}
      >
        <MemoryRouter>
          <DocumentPage id="guide" onBack={onBack} {...now} />
        </MemoryRouter>
      </WorkspaceActionsContext.Provider>
    </RuntimeContext.Provider>
  );
  const view = render(drawn(props));
  const rerender = (next: typeof props) => view.rerender(drawn(next));
  return { controller, editor, newChat, onBack, rerender };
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
  expect(editor.open).toHaveBeenCalledWith('hub', 'Field guide.pdf');
  fireEvent.click(screen.getByRole('button', { name: 'Ask about this' }));
  expect(newChat).toHaveBeenCalledWith('', {
    documents: ['guide'],
  });
  fireEvent.click(screen.getByRole('button', { name: 'Documents' }));
  expect(onBack).toHaveBeenCalledOnce();
});

it('shows the summary as it was saved once its window closes', async () => {
  let saved = 'A guide to birds.';
  const { editor } = show(detail(), {}, () => detail({ summary: saved }));
  expect(await screen.findByText('A guide to birds.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Edit summary' }));
  saved = 'A guide to the birds of the marsh.';
  act(() => editor.close());
  expect(
    await screen.findByText('A guide to the birds of the marsh.'),
  ).toBeVisible();
});

it('a document only made searchable is promised no summary', async () => {
  show(
    detail({
      document: summary({ status: 'searchable' }),
      read_with: null,
      summary_id: '',
      summary: '',
      sections: page([]),
      facts: page([]),
    }),
  );
  expect(
    await screen.findByText(
      'This document is only searchable, so it has no summary.',
    ),
  ).toBeVisible();
});

it('a document that failed shows what it has, and offers Retry', async () => {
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
      'Row-Bot writes a summary when it reads a document into Knowledge.',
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

it('says where the model ran only when it is known, and names a server of your own', () => {
  const reader = (
    execution_location: 'cloud' | 'remote' | 'unknown',
    connection = '',
  ) =>
    readWithWords({
      model_ref: 'model:openai:gpt-5',
      provider_id: 'openai',
      execution_location,
      connection,
    });
  expect(reader('cloud')).toBe('Read with gpt-5 in the cloud');
  expect(reader('remote', 'Rack server')).toBe(
    'Read with gpt-5 through Rack server',
  );
  expect(reader('remote')).toBe('Read with gpt-5');
  expect(reader('unknown')).toBe('Read with gpt-5');
  expect(readWithWords(null)).toBe('');
});

/** A document being read: its page follows along, reading `now()` each time. */
async function follow(now: (sections?: string) => DocumentDetail) {
  vi.useFakeTimers();
  show(detail(), {}, now);
  await act(() => vi.advanceTimersByTimeAsync(0));
}
const being = (sections: DocumentDetail['sections']) =>
  detail({ document: summary({ status: 'extracting' }), sections });
const section = (index: number) => ({
  index,
  summary: `Part ${index}.`,
  truncated: false,
});
const pages = (total: number, revision: string) => (cursor?: string) =>
  being({
    ...page(
      cursor ? [section(1)] : [section(0)],
      cursor ? null : `${revision}-next`,
      total,
    ),
    revision,
  });

it('keeps what was opened while the document is still being read', async () => {
  let now = pages(2, 'one');
  await follow((cursor) => now(cursor));
  fireEvent.click(screen.getByRole('button', { name: 'Show more sections' }));
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(screen.getByText('Part 1.')).toBeVisible();
  // The same list again, then a changed one: both keep the opened part.
  await act(() => vi.advanceTimersByTimeAsync(FOLLOW_MS));
  expect(screen.getByText('Part 1.')).toBeVisible();
  now = pages(3, 'two');
  await act(() => vi.advanceTimersByTimeAsync(FOLLOW_MS));
  expect(screen.getByText('Sections · 3')).toBeVisible();
  expect(screen.getByText('Part 1.')).toBeVisible();
});

it('Show more reads the list again when it changed meanwhile, with no error', async () => {
  let expired = true;
  await follow((cursor) => {
    if (cursor === 'one-next' && expired) {
      expired = false;
      throw { code: 'cursor_expired' };
    }
    return pages(2, expired ? 'one' : 'two')(cursor);
  });
  fireEvent.click(screen.getByRole('button', { name: 'Show more sections' }));
  await act(() => vi.advanceTimersByTimeAsync(0));
  expect(screen.getByText('Part 1.')).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
});

it('one failed read does not end the following', async () => {
  let fail = false;
  let total = 1;
  await follow(() => {
    if (fail) throw { code: 'network_unavailable' };
    return being(page([section(0)], null, total));
  });
  fail = true;
  await act(() => vi.advanceTimersByTimeAsync(FOLLOW_MS));
  expect(screen.getByRole('alert')).toBeVisible();
  expect(screen.getByText('Part 0.')).toBeVisible();
  fail = false;
  total = 4;
  await act(() => vi.advanceTimersByTimeAsync(FOLLOW_MS * 2));
  expect(screen.queryByRole('alert')).toBeNull();
});

it('a first read that failed is tried again by itself', async () => {
  let fail = true;
  await follow(() => {
    if (fail) throw { code: 'network_unavailable' };
    return detail();
  });
  expect(screen.getByRole('alert')).toHaveTextContent('tries again by itself');
  fail = false;
  await act(() => vi.advanceTimersByTimeAsync(FOLLOW_MS));
  expect(screen.getByRole('region', { name: 'Field guide.pdf' })).toBeVisible();
});

it('says why a document whose finished upload was cleared has no sections', async () => {
  show(
    detail({
      document: summary({ status: 'unknown', record_state: 'record_only' }),
      created_at: '',
      sections: page([]),
    }),
  );
  const sections = await screen.findByRole('region', { name: 'Sections' });
  expect(sections).toHaveTextContent('finished upload was cleared');
  expect(screen.getByText('PDF · 2.0 MB')).toBeVisible();
  expect(screen.getByText('Read in full')).toBeVisible();
});

it('a document read in full without a summary never promises one', async () => {
  show(detail({ summary: '', summary_id: '' }));
  expect(
    await screen.findByText('Row-Bot has no summary of this document.'),
  ).toBeVisible();
  expect(screen.queryByText(/writes a summary once/)).toBeNull();
});

it('opens at the words a citation points at (H5)', async () => {
  const { controller } = show(detail(), { at: { page: 3 } });
  const cited = await screen.findByRole('region', { name: 'Page 3' });
  expect(
    await within(cited).findByText('Grey herons nest in the reeds.'),
  ).toBeVisible();
  expect(controller.documentPassage).toHaveBeenCalledWith(
    'guide',
    { page: 3, part: undefined },
    expect.anything(),
  );
});

it('says when the cited page has no text, and shows no passage without a citation', async () => {
  show(detail(), { at: { page: 99 } });
  expect(
    await screen.findByText('Row-Bot has no text for page 99.'),
  ).toBeVisible();
});

it("never shows one page's words under another page's title", async () => {
  const { controller, rerender } = show(detail(), { at: { page: 3 } });
  expect(
    await screen.findByText('Grey herons nest in the reeds.'),
  ).toBeVisible();
  let answer = (_text: string) => {};
  controller.documentPassage.mockImplementationOnce(
    (_id, at) =>
      new Promise((resolve) => {
        answer = (text) =>
          resolve({
            schema_version: 1,
            page: at.page ?? null,
            text,
            truncated: false,
          });
      }),
  );

  rerender({ at: { page: 7 } });

  const cited = screen.getByRole('region', { name: 'Page 7' });
  expect(within(cited).getByText('Finding it…')).toBeVisible();
  expect(screen.queryByText('Grey herons nest in the reeds.')).toBeNull();
  await act(async () => answer('Owls hunt at night.'));
  expect(within(cited).getByText('Owls hunt at night.')).toBeVisible();
});

it.each([
  [
    { page: 3 },
    "Row-Bot couldn't read page 3 right now.",
    'Row-Bot has no text for page 3.',
  ],
  [
    { part: 2 },
    "Row-Bot couldn't read this passage right now.",
    "This passage isn't in the document any more.",
  ],
])('says %o could not be read, and tries again', async (at, unread, absent) => {
  const { controller } = show(detail(), { at });
  controller.documentPassage
    .mockRejectedValueOnce({ code: 'dependency_unavailable' })
    .mockRejectedValueOnce({ code: 'dependency_unavailable' });

  expect(await screen.findByText(unread)).toBeVisible();
  expect(screen.queryByText(absent)).toBeNull();
  // A second failure says the same, with the button ready again.
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(
    await screen.findByRole('button', { name: 'Try again' }),
  ).toBeEnabled();
  expect(screen.getByText(unread)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
  expect(
    await screen.findByText('Grey herons nest in the reeds.'),
  ).toBeVisible();
  expect(screen.queryByText(unread)).toBeNull();
});

it('reads only a plain page or part from the address', () => {
  const at = (query: string) => citedPlace(new URLSearchParams(query));
  expect(at('doc=a&page=3')).toEqual({ page: 3 });
  expect(at('doc=a&part=0')).toEqual({ part: 0 });
  expect(at('doc=a&page=0')).toEqual({});
  expect(at('doc=a&page=x&part=-1')).toEqual({});
});
