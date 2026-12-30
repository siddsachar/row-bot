import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useSearchParams } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { DocumentSummaryPage } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import {
  createDocumentUploadSession,
  type DocumentUploadOwner,
} from '../knowledge/DocumentUploadPanel';
import KnowledgeHome from './KnowledgeHome';
import {
  chooseFrom,
  openView,
  props,
  windowWidth,
} from './knowledge-test-data';

// Knowledge's header over the real Documents view (C1 inside B2), with a
// stand-in for a document's own page (C2, tested on its own).
vi.mock('./DocumentPage', async (original) => ({
  ...(await original<typeof import('./DocumentPage')>()),
  default: ({ id, onBack }: { id: string; onBack?: () => void }) => (
    <section aria-label="Document page">
      {id}
      {onBack && <button onClick={onBack}>All documents</button>}
    </section>
  ),
}));

/** Knowledge as Home shows it: the address says which document is open. */
function InHome(more: object) {
  const [search, setSearch] = useSearchParams();
  return (
    <>
      <button onClick={() => setSearch({})}>Home’s bar</button>
      <KnowledgeHome
        {...props({
          cleanUp: <p>Clean-up</p>,
          initialDocument: search.get('doc') ?? undefined,
          onDocument: (id) => setSearch(id ? { doc: id } : {}),
          ...more,
        })}
      />
    </>
  );
}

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

function open(items: DocumentSummaryPage['items'], more = {}) {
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
    savedDocuments: async (
      query = '',
      status = '',
      _cursor?: string,
      _signal?: AbortSignal,
      project = '',
    ) => {
      const found = items.filter(
        (each) =>
          each.name.toLowerCase().includes(query.toLowerCase()) &&
          (!status || each.status === status) &&
          (!project || each.projects?.some(({ id }) => id === project)),
      );
      return {
        schema_version: 1,
        revision: 'one',
        availability: 'available',
        // A page holds two; the rest are only counted.
        total: found.length,
        next_cursor: found.length > 2 ? 'next' : null,
        items: found.slice(0, 2),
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
          <InHome {...more} />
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

const page = () => screen.queryByRole('region', { name: 'Document page' });
async function choose(user: ReturnType<typeof userEvent.setup>, name: string) {
  const box = screen.getByRole('combobox', {
    name: 'Search memories and documents',
  });
  await user.clear(box);
  await user.type(box, name);
  await user.click(
    await screen.findByRole('option', { name: new RegExp(name) }),
  );
}

it('a document chosen in the header search opens its page, and Back leads to its row', async () => {
  const user = userEvent.setup();
  open([
    item('one', 'report.pdf'),
    item('two', 'lease.pdf'),
    item('three', 'later.pdf'),
  ]);
  await choose(user, 'lease');
  await waitFor(() => expect(page()).toHaveTextContent('two'));
  await user.click(screen.getByRole('button', { name: 'All documents' }));
  await waitFor(() =>
    expect(scrolled).toHaveBeenCalledWith(expect.stringContaining('lease.pdf')),
  );
  expect(page()).toBeNull();
  // One the list's first page doesn't have opens too, straight from another.
  await choose(user, 'lease');
  await choose(user, 'later');
  await waitFor(() => expect(page()).toHaveTextContent('three'));
});

it("choosing a view, a project or files to add leaves a document's page", async () => {
  const user = userEvent.setup();
  open([item('one', 'report.pdf')], { projectNames: { garden: 'Garden' } });
  await choose(user, 'report');
  await waitFor(() => expect(page()).toBeVisible());
  await openView(user, 'Activity');
  await openView(user, 'Documents');
  expect(
    await screen.findByRole('region', { name: 'Documents' }),
  ).toBeVisible();
  expect(page()).toBeNull();

  await choose(user, 'report');
  await waitFor(() => expect(page()).toBeVisible());
  await chooseFrom(user, 'Add', 'Documents');
  await waitFor(() => expect(picker).toHaveBeenCalledOnce());
  expect(page()).toBeNull();

  await choose(user, 'report');
  await waitFor(() => expect(page()).toBeVisible());
  await user.selectOptions(
    screen.getByRole('combobox', { name: 'Scope' }),
    'general',
  );
  expect(await screen.findByText('Documents in general memory')).toBeVisible();
  expect(page()).toBeNull();
});

it("on a phone a document's page is the whole screen, and Back leads to its row in the same project", async () => {
  windowWidth(390);
  const user = userEvent.setup();
  open(
    [item('one', 'report.pdf', { projects: [{ id: 'garden', name: 'G' }] })],
    {
      projectNames: { garden: 'Garden' },
      searchStatus: <p>Search needs its model</p>,
    },
  );
  await user.click(screen.getByRole('radio', { name: 'Documents' }));
  await user.click(screen.getByRole('button', { name: /^Scope: / }));
  await user.click(await screen.findByRole('menuitem', { name: 'Garden' }));
  expect(await screen.findByText('Search needs its model')).toBeVisible();
  await user.click(await screen.findByRole('link', { name: 'report.pdf' }));
  await waitFor(() => expect(page()).toBeVisible());
  // Nothing of Knowledge's own around it, nor a way back of its own: the bar
  // Home shows above it has that.
  expect(screen.queryByRole('heading', { name: 'Knowledge' })).toBeNull();
  expect(screen.queryByRole('radiogroup')).toBeNull();
  expect(screen.queryByText('Search needs its model')).toBeNull();
  expect(within(page()!).queryByRole('button')).toBeNull();

  scrolled.mockClear();
  await user.click(screen.getByRole('button', { name: 'Home’s bar' }));
  expect(await screen.findByText('Documents in Garden')).toBeVisible();
  expect(page()).toBeNull();
  await waitFor(() =>
    expect(scrolled).toHaveBeenCalledWith(
      expect.stringContaining('report.pdf'),
    ),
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

it('the header search finds a document of the scope past the first page', async () => {
  const user = userEvent.setup();
  const garden = { projects: [{ id: 'garden', name: 'Garden' }] };
  open(
    [
      item('one', 'plan a.pdf'),
      item('two', 'plan b.pdf'),
      item('three', 'plan c.pdf', garden),
    ],
    { initialProject: 'garden', projectNames: { garden: 'Garden' } },
  );
  await user.type(
    screen.getByRole('combobox', { name: 'Search memories and documents' }),
    'plan',
  );
  expect(
    await screen.findByRole('option', { name: /plan c\.pdf/ }),
  ).toBeVisible();
  expect(screen.queryByRole('option', { name: /plan a\.pdf/ })).toBeNull();
});

it("Review counts the documents Row-Bot couldn't read past the first page", async () => {
  const user = userEvent.setup();
  open(
    ['a', 'b', 'c', 'd'].map((id) =>
      item(id, `${id}.pdf`, { status: 'failed' }),
    ),
  );
  await openView(user, 'Review');
  const needs = await screen.findByRole('region', {
    name: 'Documents that need you',
  });
  expect(within(needs).getAllByRole('listitem')).toHaveLength(2);
  expect(
    within(needs).getByText("And 2 more documents Row-Bot couldn't read."),
  ).toBeVisible();
});
