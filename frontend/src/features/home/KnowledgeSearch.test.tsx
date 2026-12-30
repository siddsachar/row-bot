import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, onTestFinished, vi } from 'vitest';
import KnowledgeSearch from './KnowledgeSearch';

vi.mock('./KnowledgeDocuments', () => import('./knowledge-documents-standin'));

it('leaves no timer behind when the page goes just after the search is left', () => {
  vi.useFakeTimers();
  onTestFinished(() => {
    vi.useRealTimers();
  });
  const { unmount } = render(<KnowledgeSearch nodes={[]} onChoose={vi.fn()} />);
  // Its suggestions close a moment after it is left.
  fireEvent.blur(screen.getByRole('combobox'));
  expect(vi.getTimerCount()).toBe(1);
  unmount();
  expect(vi.getTimerCount()).toBe(0);
});
