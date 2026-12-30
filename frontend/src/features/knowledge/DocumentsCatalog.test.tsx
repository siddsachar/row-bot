import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import type { DocumentSummaryPage } from '../../api/types';
import DocumentsCatalog, { DOCUMENTS_POLL_MS } from './DocumentsCatalog';

type Item = DocumentSummaryPage['items'][number];
const base: Item = {
  id: 'document',
  name: 'report.pdf',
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
  error_code: null,
};
function page(...items: Partial<Item>[]): DocumentSummaryPage {
  return {
    schema_version: 1,
    revision: 'one',
    availability: 'available',
    total: items.length,
    next_cursor: null,
    items: items.map((item, index) => ({
      ...base,
      id: `document-${index}`,
      ...item,
    })),
  };
}

afterEach(() => vi.useRealTimers());

it('says why a document failed on its row, in words and never as a code', async () => {
  render(
    <DocumentsCatalog
      load={async () =>
        page(
          {
            name: 'broken.pdf',
            status: 'failed',
            record_state: 'job_only',
            error_code: 'parse_failed',
          },
          {
            name: 'stopped.txt',
            status: 'cancelled',
            record_state: 'job_only',
          },
          { name: 'odd.txt', status: 'failed', error_code: 'future_code' },
        )
      }
    />,
  );
  const row = within(
    (await screen.findByText('broken.pdf')).closest('li') as HTMLElement,
  );
  expect(row.getByText(/couldn't read this file/)).toBeVisible();
  expect(screen.queryByText(/parse_failed|future_code/)).toBeNull();
  expect(screen.getByText('Cancelled before it finished.')).toBeVisible();
  expect(screen.getByText(/Something went wrong while adding/)).toBeVisible();
});

it('offers Remove on a document that never reached search as taking it off the list', async () => {
  const remove = vi.fn();
  render(
    <DocumentsCatalog
      load={async () =>
        page(
          { name: 'broken.pdf', status: 'failed', record_state: 'job_only' },
          { name: 'kept.pdf', status: 'failed', record_state: 'saved' },
        )
      }
      onRemove={remove}
    />,
  );
  const broken = (await screen.findByText('broken.pdf')).closest('li')!;
  fireEvent.click(within(broken).getByText("Couldn't read"));
  expect(screen.getByText(/never reached search/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Remove broken.pdf' }));
  expect(remove).toHaveBeenLastCalledWith('document-0', 'broken.pdf', {
    listOnly: true,
  });
  fireEvent.click(screen.getByRole('button', { name: 'Remove kept.pdf' }));
  expect(remove).toHaveBeenLastCalledWith('document-1', 'kept.pdf', {
    listOnly: false,
  });
});

it('lists a removed document as Removed, with its note and nothing left to remove (S5)', async () => {
  render(
    <DocumentsCatalog
      load={async () =>
        page(
          { name: 'gone.md', status: 'completed', record_state: 'removed' },
          { name: 'kept.md', status: 'completed', record_state: 'saved' },
        )
      }
      onRemove={vi.fn()}
    />,
  );
  const gone = within(
    (await screen.findByText('gone.md')).closest('li') as HTMLElement,
  );
  expect(gone.getByText('Removed')).toBeVisible();
  expect(gone.queryByText('Read in full')).toBeNull();
  expect(screen.getByText('1 document · 1 removed or skipped')).toBeVisible();
  expect(gone.queryByRole('button', { name: /Remove/ })).toBeNull();
  fireEvent.click(gone.getByText('Removed'));
  expect(
    gone.getByText('Removed from search. Its history is kept.'),
  ).toBeVisible();
  expect(screen.getByRole('button', { name: 'Remove kept.md' })).toBeVisible();
});

it('never tells the person to try again with a removed document', async () => {
  const failed = {
    status: 'failed',
    error_code: 'finalization_incomplete',
  } as const;
  render(
    <DocumentsCatalog
      load={async () =>
        page(
          { name: 'gone.md', record_state: 'removed', ...failed },
          { name: 'kept.md', record_state: 'saved', ...failed },
        )
      }
      onRemove={vi.fn()}
    />,
  );
  const row = async (name: string) =>
    within((await screen.findByText(name)).closest('li') as HTMLElement);
  expect((await row('gone.md')).queryByText(/Try again/)).toBeNull();
  expect((await row('kept.md')).getByText(/Try again/)).toBeVisible();
});

it('updates statuses by itself while documents are being added, then stops reading', async () => {
  vi.useFakeTimers();
  const load = vi
    .fn()
    .mockResolvedValueOnce(page({ status: 'queued' }))
    .mockResolvedValueOnce(page({ status: 'indexing' }))
    .mockResolvedValue(page({ status: 'completed' }));
  render(<DocumentsCatalog load={load} />);
  await act(() => vi.advanceTimersByTimeAsync(0));
  const row = () =>
    within(screen.getByText('report.pdf').closest('li') as HTMLElement);
  expect(row().getByText('Queued')).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(DOCUMENTS_POLL_MS));
  expect(row().getByText('Reading')).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(DOCUMENTS_POLL_MS));
  expect(row().getByText('Read in full')).toBeVisible();
  await act(() => vi.advanceTimersByTimeAsync(DOCUMENTS_POLL_MS * 3));
  expect(load).toHaveBeenCalledTimes(3);
});

it('reads itself again when the documents change elsewhere, keeping the rows meanwhile', async () => {
  let finish!: (value: DocumentSummaryPage) => void;
  const load = vi
    .fn()
    .mockResolvedValueOnce(page({ name: 'gone.md', record_state: 'saved' }))
    .mockImplementationOnce(
      () =>
        new Promise<DocumentSummaryPage>((resolve) => {
          finish = resolve;
        }),
    );
  const view = render(<DocumentsCatalog load={load} changes={0} />);
  const row = async () =>
    within((await screen.findByText('gone.md')).closest('li') as HTMLElement);
  expect((await row()).getByText('Read in full')).toBeVisible();
  view.rerender(<DocumentsCatalog load={load} changes={1} />);
  expect(load).toHaveBeenCalledTimes(2);
  expect((await row()).getByText('Read in full')).toBeVisible();
  await act(async () =>
    finish(page({ name: 'gone.md', record_state: 'removed' })),
  );
  expect((await row()).getByText('Removed')).toBeVisible();
  expect((await row()).queryByText('Read in full')).toBeNull();
});

it('filters the removed documents like any other state', async () => {
  const load = vi.fn(async () => page({ name: 'kept.md' }));
  render(<DocumentsCatalog load={load} />);
  await screen.findByText('kept.md');
  fireEvent.change(screen.getByLabelText('Saved document status'), {
    target: { value: 'removed' },
  });
  expect(
    screen.getByRole('option', { name: 'Removed', selected: true }),
  ).toBeInTheDocument();
  expect(load).toHaveBeenLastCalledWith(
    '',
    'removed',
    undefined,
    expect.anything(),
  );
});

it('names the projects using a document, each a link to its page, and nothing for one in none', async () => {
  render(
    <MemoryRouter>
      <DocumentsCatalog
        load={async () =>
          page(
            {
              name: 'shared.md',
              projects: [
                { id: 'p-garden', name: 'Garden' },
                { id: 'p-writing', name: 'Writing' },
              ],
            },
            { name: 'alone.md' },
          )
        }
      />
    </MemoryRouter>,
  );
  const shared = within(
    (await screen.findByText('shared.md')).closest('li') as HTMLElement,
  );
  const line = shared.getByTitle('In projects: Garden, Writing');
  expect(line).toHaveTextContent('In projects: Garden, Writing');
  expect(shared.getByRole('link', { name: 'Garden' })).toHaveAttribute(
    'href',
    '/projects/p-garden',
  );
  expect(shared.getByRole('link', { name: 'Writing' })).toHaveAttribute(
    'href',
    '/projects/p-writing',
  );
  // In view while the row is closed, and never a link inside the row's own control.
  expect(line.closest('details')).toBeNull();
  const alone = within(screen.getByText('alone.md').closest('li')!);
  expect(alone.queryByText(/In projects?:/)).toBeNull();
  expect(alone.queryByRole('link')).toBeNull();
});

it('says a reviewed upload waiting to be read is not read yet, not queued', async () => {
  render(
    <MemoryRouter>
      <DocumentsCatalog
        load={async () =>
          page(
            { name: 'checklist.md', status: 'queued', waiting: true },
            { name: 'notes.md', status: 'queued' },
          )
        }
      />
    </MemoryRouter>,
  );
  const waiting = within(
    (await screen.findByText('checklist.md')).closest('li') as HTMLElement,
  );
  expect(waiting.getByText('Not read yet')).toBeVisible();
  expect(waiting.queryByText('Queued')).toBeNull();
  const queued = within(screen.getByText('notes.md').closest('li')!);
  expect(queued.getByText('Queued')).toBeVisible();
});

it('says where each document is: queued, reading so far, searchable, read in full', async () => {
  render(
    <DocumentsCatalog
      load={async () =>
        page(
          { name: 'next.pdf', status: 'queued', record_state: 'job_only' },
          {
            name: 'book.epub',
            status: 'indexing',
            record_state: 'job_only',
            index_current: 12,
            index_total: 41,
          },
          {
            name: 'manual.pdf',
            status: 'extracting',
            extraction_current: 3,
            extraction_total: 9,
          },
          { name: 'notes.md', status: 'searchable' },
          { name: 'report.pdf', status: 'completed' },
        )
      }
    />,
  );
  const row = async (name: string) =>
    within((await screen.findByText(name)).closest('li') as HTMLElement);
  expect((await row('next.pdf')).getByText('Queued')).toBeVisible();
  expect((await row('book.epub')).getByText('Reading 12 of 41')).toBeVisible();
  expect(
    (await row('manual.pdf')).getByText('Finding knowledge 3 of 9'),
  ).toBeVisible();
  expect((await row('notes.md')).getByText('Searchable')).toBeVisible();
  expect((await row('report.pdf')).getByText('Read in full')).toBeVisible();
});

it('says a document from before 4.6.0 is one, as nothing else was kept of it', async () => {
  const id = `legacy:${'a'.repeat(64)}`;
  const saved = { status: 'unknown', record_state: 'record_only' } as const;
  render(
    <DocumentsCatalog
      load={async () =>
        page({ id, name: 'lease.pdf', ...saved }, { name: 'odd.pdf', ...saved })
      }
    />,
  );
  const old = (await screen.findByText('lease.pdf')).closest('li');
  expect(old).toHaveTextContent('Added before 4.6.0');
  expect(screen.getByText('odd.pdf').closest('li')).toHaveTextContent(
    'Unknown',
  );
});

it("a document's name is the link to its page, and one that never reached search has none", async () => {
  render(
    <MemoryRouter>
      <DocumentsCatalog
        pageOf={(item) => `?tab=knowledge&doc=${item.id}`}
        load={async () =>
          page(
            { id: 'one', name: 'report.pdf' },
            { name: 'broken.pdf', status: 'failed', record_state: 'job_only' },
          )
        }
      />
    </MemoryRouter>,
  );
  expect(
    await screen.findByRole('link', { name: 'report.pdf' }),
  ).toHaveAttribute('href', '/?tab=knowledge&doc=one');
  expect(screen.getByText('broken.pdf').closest('a')).toBeNull();
});

it('a document whose finished upload was cleared still says it was read', async () => {
  render(
    <DocumentsCatalog
      load={async () =>
        page({
          status: 'unknown',
          record_state: 'record_only',
          updated_at: '2026-12-20T09:00:00+00:00',
        })
      }
    />,
  );
  expect(await screen.findByText('report.pdf')).toBeVisible();
  expect(
    within(screen.getByRole('listitem')).getByText('Read in full'),
  ).toBeVisible();
});

it("offers Retry on a document that couldn't be read, and says one waits for the search model with the way to get it", async () => {
  const onRetry = vi.fn();
  render(
    <MemoryRouter>
      <DocumentsCatalog
        onRetry={onRetry}
        searchModel={<a href="/models">Get the search model</a>}
        load={async () =>
          page(
            {
              id: 'broken',
              name: 'broken.pdf',
              status: 'failed',
              record_state: 'job_only',
              error_code: 'parse_failed',
            },
            {
              id: 'waiting',
              name: 'waiting.pdf',
              status: 'failed',
              record_state: 'job_only',
              error_code: 'local_model_missing',
            },
            { id: 'fine', name: 'fine.pdf', status: 'completed' },
          )
        }
      />
    </MemoryRouter>,
  );
  const broken = within(
    (await screen.findByText('broken.pdf')).closest('li') as HTMLElement,
  );
  expect(broken.getByText("Couldn't read")).toBeVisible();
  fireEvent.click(broken.getByRole('button', { name: 'Retry broken.pdf' }));
  expect(onRetry).toHaveBeenCalledWith(
    expect.objectContaining({ id: 'broken', name: 'broken.pdf' }),
  );
  const waiting = within(
    screen.getByText('waiting.pdf').closest('li') as HTMLElement,
  );
  expect(waiting.getByText('Waiting for the search model')).toBeVisible();
  expect(waiting.queryByText(/isn't on this computer/)).toBeNull();
  expect(
    waiting.getByRole('link', { name: 'Get the search model' }),
  ).toBeVisible();
  expect(
    waiting.getByRole('button', { name: 'Retry waiting.pdf' }),
  ).toBeVisible();
  const fine = within(
    screen.getByText('fine.pdf').closest('li') as HTMLElement,
  );
  expect(fine.queryByRole('button', { name: /Retry/ })).toBeNull();
  expect(fine.queryByRole('link')).toBeNull();
});
