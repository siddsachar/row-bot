import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import KnowledgeHome from './KnowledgeHome';
import { empty, props } from './knowledge-test-data';

vi.mock('./KnowledgeDocuments', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./KnowledgeDocuments')>()),
  default: () => <p>The document list</p>,
}));

afterEach(() => window.history.replaceState(null, '', '/'));

it.each([
  ['while memories load', { snapshot: null, loading: true }],
  ['when memories fail to load', { snapshot: null, error: 'No answer' }],
  ['with no memories yet', { snapshot: empty }],
  [
    'when memory is unavailable',
    { snapshot: { ...empty, availability: 'unavailable' as const } },
  ],
])('shows documents alone %s', (_, state) => {
  render(<KnowledgeHome {...props({ ...state, initialView: 'documents' })} />);
  expect(screen.getByText('The document list')).toBeVisible();
  // The way to the other views stays, whatever the memories are doing.
  expect(screen.getByRole('radio', { name: 'Memories' })).toBeVisible();
  for (const words of [
    'Loading knowledge graph',
    'Knowledge could not be refreshed',
    'No memories yet',
    'Knowledge unavailable',
  ])
    expect(screen.queryByText(words, { exact: false })).toBeNull();
});

it('leads back to memories from documents with none yet', async () => {
  render(
    <KnowledgeHome {...props({ snapshot: empty, initialView: 'documents' })} />,
  );
  const views = screen.getByRole('radiogroup', { name: 'Knowledge view' });
  expect(within(views).getByRole('radio', { name: 'Documents' })).toBeChecked();
  await userEvent.click(within(views).getByRole('radio', { name: 'Memories' }));
  expect(screen.getByText('No memories yet')).toBeVisible();
  expect(screen.queryByText('The document list')).toBeNull();
});
