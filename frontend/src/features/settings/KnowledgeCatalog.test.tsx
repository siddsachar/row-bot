import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { DocumentSummaryPage } from '../../api/types';
import DocumentsCatalog from '../knowledge/DocumentsCatalog';

// The saved-library list (SavedCatalog) through Knowledge › Documents.
function documents(): DocumentSummaryPage {
  return {
    schema_version: 1,
    revision: 'one',
    availability: 'available',
    total: 1,
    next_cursor: null,
    items: [
      {
        id: 'document',
        name: 'report.txt',
        status: 'completed',
        stage: 'finalize',
        record_state: 'partial',
        index_current: 0,
        index_total: null,
        extraction_current: null,
        extraction_total: 4,
        updated_at: '',
        truncated: true,
        searchability: 'unknown',
      },
    ],
  };
}

it('does not regress rich saved document details', async () => {
  render(<DocumentsCatalog load={async () => documents()} />);
  const name = await screen.findByText('report.txt');
  const row = within(name.closest('li')!);
  fireEvent.click(row.getByText('Read in full'));
  // The status shows on the row; the details say what a person can act on.
  expect(row.getByText('Read in full')).toBeVisible();
  expect(row.getByText(/couldn't confirm this file finished/)).toBeVisible();
  expect(row.getByText('Knowledge found')).toBeVisible();
  expect(row.queryByText(/Record state|searchability/)).toBeNull();
});

it('does not regress explicit saved document removal', async () => {
  const remove = vi.fn();
  render(<DocumentsCatalog load={async () => documents()} onRemove={remove} />);
  await screen.findByText('report.txt');
  fireEvent.click(screen.getByRole('button', { name: 'Remove report.txt' }));
  expect(remove).toHaveBeenCalledWith('document', 'report.txt', {
    listOnly: false,
  });
});

it('does not regress the saved document search contract', async () => {
  const user = userEvent.setup();
  const load = vi.fn(async () => documents());
  render(<DocumentsCatalog load={load} />);
  await screen.findByText('report.txt');
  // Nothing is searched for yet: how many there are, not how many match.
  expect(screen.getByText('1 document')).toBeVisible();
  await user.selectOptions(
    screen.getByLabelText('Saved document status'),
    'unknown',
  );
  // The filter applies at once; the search applies on Enter (or a pause).
  expect(load).toHaveBeenLastCalledWith(
    '',
    'unknown',
    undefined,
    expect.any(AbortSignal),
  );
  expect(await screen.findByText('1 match')).toBeVisible();
  await user.type(screen.getByRole('searchbox'), 'report{Enter}');
  expect(load).toHaveBeenLastCalledWith(
    'report',
    'unknown',
    undefined,
    expect.any(AbortSignal),
  );
});

it('says there is nothing yet, not that a search missed, before anything is added', async () => {
  render(
    <DocumentsCatalog
      load={async () => ({ ...documents(), total: 0, items: [] })}
    />,
  );
  expect(await screen.findByText('No documents yet')).toBeVisible();
  expect(screen.queryByText(/Try another search/)).toBeNull();
  // Only the empty state: no search box, filter or "0 matching" count (U39).
  expect(screen.queryByRole('searchbox')).toBeNull();
  expect(screen.queryByText(/\d+ match(es)?$/)).toBeNull();
});
