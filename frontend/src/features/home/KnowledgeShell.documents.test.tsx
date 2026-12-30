import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import KnowledgeHome from './KnowledgeHome';
import type { KnowledgeDocumentsProps } from './KnowledgeDocuments';
import {
  chooseFrom,
  empty,
  openView,
  props,
  windowWidth,
} from './knowledge-test-data';

// The seams Knowledge › Documents (track C) fills in, with the view built:
// a stand-in that shows what Knowledge asked of it.
vi.mock('./KnowledgeDocuments', () => ({
  knowledgeDocumentsReady: true,
  default: (props: KnowledgeDocumentsProps) => (
    <section aria-label="Documents stand-in">
      scope={props.scope} focus={props.focusId ?? ''} adds=
      {props.addRequest ?? 0}
    </section>
  ),
  KnowledgeDocumentsReview: (props: KnowledgeDocumentsProps) => (
    <section aria-label="Documents that need you">
      scope={props.scope || 'everything'}
    </section>
  ),
  useDocumentMatches: (query: string) =>
    query && 'quarterly report'.includes(query.toLowerCase())
      ? [{ id: 'doc-1', name: 'Quarterly report.pdf', meta: '12 pages' }]
      : [],
}));

const shown = () => screen.getByRole('region', { name: 'Documents stand-in' });

afterEach(() => localStorage.clear());

describe('Knowledge with its Documents view', () => {
  it('offers Documents, and + Add › Documents opens it to add files', async () => {
    const user = userEvent.setup();
    const onDocuments = vi.fn();
    render(<KnowledgeHome {...props({ onDocuments })} />);
    await openView(user, 'Documents');
    expect(shown()).toHaveTextContent('scope= focus= adds=0');
    await openView(user, 'Memories');
    await chooseFrom(user, 'Add', 'Documents');
    expect(shown()).toHaveTextContent('adds=1');
    // The view replaces the old route to Settings › Documents.
    expect(onDocuments).not.toHaveBeenCalled();
  });

  it('an empty memory map adds documents in Knowledge too', async () => {
    const user = userEvent.setup();
    render(<KnowledgeHome {...props({ snapshot: empty })} />);
    await user.click(screen.getByRole('button', { name: 'Add documents' }));
    expect(shown()).toHaveTextContent('adds=1');
  });

  it('searches documents by name beside memories and opens the one chosen', async () => {
    const user = userEvent.setup();
    render(<KnowledgeHome {...props()} />);
    await user.type(
      screen.getByRole('combobox', { name: 'Search memories and documents' }),
      'quarter',
    );
    const matches = screen.getByRole('listbox', { name: 'Matches' });
    await user.click(
      within(matches).getByRole('option', { name: /Quarterly report\.pdf/ }),
    );
    expect(shown()).toHaveTextContent('focus=doc-1');
  });

  it('opens on the document a link names, in the current scope', () => {
    render(
      <KnowledgeHome
        {...props({ initialDocument: 'doc-9', initialProject: 'general' })}
      />,
    );
    expect(screen.getByRole('radio', { name: 'Documents' })).toBeChecked();
    expect(shown()).toHaveTextContent('scope=general focus=doc-9');
  });

  it('a phone says what stops search in Memories and Documents, not in Review', async () => {
    windowWidth(390);
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({
          cleanUp: <p>Clean-up</p>,
          searchStatus: <p>Search needs its model</p>,
        })}
      />,
    );
    const line = () => screen.queryByText('Search needs its model');
    expect(line()).toBeVisible();
    await user.click(screen.getByRole('radio', { name: 'Documents' }));
    expect(shown()).toBeVisible();
    expect(line()).toBeVisible();
    await user.click(screen.getByRole('radio', { name: /^Review/ }));
    expect(line()).toBeNull();
  });

  it('Review lists every document that needs you, whatever the scope', async () => {
    const user = userEvent.setup();
    render(
      <KnowledgeHome
        {...props({ cleanUp: <p>Clean-up</p>, initialProject: 'general' })}
      />,
    );
    await openView(user, 'Review');
    expect(
      screen.getByRole('region', { name: 'Documents that need you' }),
    ).toHaveTextContent('scope=everything');
  });
});
