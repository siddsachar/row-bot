import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { DocumentSummaryPage } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import {
  createDocumentUploadSession,
  type DocumentUploadOwner,
} from '../knowledge/DocumentUploadPanel';
import KnowledgeHome from './KnowledgeHome';
import { chooseFrom, openView, props } from './knowledge-test-data';

// Knowledge's header over the real Documents view (C1 inside B2).

const item = (id: string, name: string, more = {}) =>
  ({
    id,
    name,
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
    ...more,
  }) as DocumentSummaryPage['items'][number];

function open(items: DocumentSummaryPage['items']) {
  const state = {
    conversations: [],
    handshake: { client_session_id: 'session', models: [] },
  };
  const controller = {
    getSnapshot: () => state,
    subscribe: () => () => {},
    settingsSnapshot: async () => {
      throw new Error('offline');
    },
    wikiStatus: async () => ({ enabled: false }),
    savedDocuments: async (query = '', status = '') => {
      const found = items.filter(
        (each) =>
          each.name.toLowerCase().includes(query.toLowerCase()) &&
          (!status || each.status === status),
      );
      return {
        schema_version: 1,
        revision: 'one',
        availability: 'available',
        total: found.length,
        next_cursor: null,
        items: found,
      };
    },
  };
  const uploads = createDocumentUploadSession(
    controller as never,
  ) as unknown as DocumentUploadOwner;
  render(
    <RuntimeContext.Provider
      value={
        {
          controller,
          platform: {},
          documentUploadOwner: { get: () => uploads },
          documentQueueOwner: { get: () => undefined },
        } as never
      }
    >
      <MemoryRouter>
        <OverlayProvider>
          <KnowledgeHome {...props({ cleanUp: <p>Clean-up</p> })} />
        </OverlayProvider>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
}

const picker = vi.fn();
const scrolled = vi.fn();
beforeEach(() => {
  picker.mockClear();
  scrolled.mockClear();
  vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(function (
    this: HTMLInputElement,
  ) {
    if (this.type === 'file') picker();
  });
  Element.prototype.scrollIntoView = function () {
    scrolled(this.textContent);
  };
});
afterEach(() => {
  localStorage.clear();
  vi.restoreAllMocks();
});

it('+ Add › Documents opens the file picker from another view, and only then', async () => {
  const user = userEvent.setup();
  open([item('one', 'report.pdf')]);
  await openView(user, 'Activity');
  await chooseFrom(user, 'Add', 'Documents');
  expect(await screen.findByText('report.pdf')).toBeVisible();
  expect(picker).toHaveBeenCalledOnce();
  await chooseFrom(user, 'Add', 'Documents');
  expect(picker).toHaveBeenCalledTimes(2);
  // Coming back to Documents later doesn't ask for files again.
  await openView(user, 'Activity');
  await openView(user, 'Documents');
  expect(await screen.findByText('report.pdf')).toBeVisible();
  expect(picker).toHaveBeenCalledTimes(2);
});

it('a document chosen in the header search is brought into view once the list has it', async () => {
  const user = userEvent.setup();
  open([item('one', 'report.pdf'), item('two', 'lease.pdf')]);
  await user.type(
    screen.getByRole('combobox', { name: 'Search memories and documents' }),
    'lease',
  );
  await user.click(await screen.findByRole('option', { name: /lease\.pdf/ }));
  await waitFor(() =>
    expect(scrolled).toHaveBeenCalledWith(expect.stringContaining('lease.pdf')),
  );
});

it("Review lists a document Row-Bot couldn't read, and leads to Documents", async () => {
  const user = userEvent.setup();
  open([item('one', 'broken.pdf', { status: 'failed' })]);
  await openView(user, 'Review');
  const needs = await screen.findByRole('region', {
    name: 'Documents that need you',
  });
  expect(within(needs).getByText('broken.pdf')).toBeVisible();
  await user.click(
    within(needs).getByRole('button', { name: 'Open Documents' }),
  );
  expect(screen.getByRole('radio', { name: 'Documents' })).toBeChecked();
});
