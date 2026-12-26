import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import SafeMarkdown from './chat-parity-markdown';

const BUDGET = [
  '| Item | Cost | Due |',
  '| --- | ---: | --- |',
  '| **Rent** | £1,200 | 1 Dec 2026 |',
  '| Food | £320 | 12 Nov 2026 |',
  '| Phone | £45 | 9 Nov 2026 |',
].join('\n');

function column(name: number) {
  return within(screen.getByRole('table'))
    .getAllByRole('row')
    .slice(1)
    .map((row) => within(row).getAllByRole('cell')[name].textContent);
}

it('sorts a Markdown table from its headers: ascending, descending, then as written', () => {
  render(<SafeMarkdown text={BUDGET} />);
  const cost = screen.getByRole('button', { name: /Cost/ });
  const header = cost.closest('th')!;
  expect(header).toHaveAttribute('aria-sort', 'none');
  expect(column(1)).toEqual(['£1,200', '£320', '£45']);

  fireEvent.click(cost);
  expect(header).toHaveAttribute('aria-sort', 'ascending');
  expect(column(1)).toEqual(['£45', '£320', '£1,200']);

  fireEvent.click(cost);
  expect(header).toHaveAttribute('aria-sort', 'descending');
  expect(column(1)).toEqual(['£1,200', '£320', '£45']);

  fireEvent.click(cost);
  expect(header).toHaveAttribute('aria-sort', 'none');
  expect(column(0)).toEqual(['Rent', 'Food', 'Phone']);
});

it('sorts dates by date and moves the sort to the header last chosen', () => {
  render(<SafeMarkdown text={BUDGET} />);
  fireEvent.click(screen.getByRole('button', { name: /Cost/ }));
  fireEvent.click(screen.getByRole('button', { name: /Due/ }));
  expect(
    screen.getByRole('button', { name: /Cost/ }).closest('th'),
  ).toHaveAttribute('aria-sort', 'none');
  expect(column(2)).toEqual(['9 Nov 2026', '12 Nov 2026', '1 Dec 2026']);
});

it('sorts from the keyboard and right-aligns number columns', async () => {
  const user = userEvent.setup();
  render(<SafeMarkdown text={BUDGET} />);
  await user.tab();
  await user.tab();
  expect(screen.getByRole('button', { name: /Item/ })).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(column(0)).toEqual(['Food', 'Phone', 'Rent']);
  const cells = screen.getAllByRole('cell');
  expect(cells[1]).toHaveAttribute('data-numeric', 'true');
  expect(cells[0]).not.toHaveAttribute('data-numeric');
});

it('names each header’s sort in its tooltip', async () => {
  const user = userEvent.setup();
  render(<SafeMarkdown text={BUDGET} />);
  await user.hover(screen.getByRole('button', { name: /Cost/ }));
  expect(await screen.findByRole('tooltip')).toHaveTextContent('Sort by Cost');
});

it('copies the table as CSV in the order it is shown', async () => {
  const copyText = vi.fn().mockResolvedValue(true);
  render(<SafeMarkdown text={BUDGET} copyText={copyText} />);
  fireEvent.click(screen.getByRole('button', { name: /Cost/ }));
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Copy as CSV' })),
  );
  expect(copyText).toHaveBeenCalledExactlyOnceWith(
    [
      'Item,Cost,Due',
      'Phone,£45,9 Nov 2026',
      'Food,£320,12 Nov 2026',
      'Rent,"£1,200",1 Dec 2026',
    ].join('\r\n'),
  );
});

it('keeps the first column in view only while the table is wider than its box (R30)', () => {
  // jsdom lays nothing out: the box reports the widths a narrow panel would.
  const widths = { scroll: 533, client: 309 };
  const scroll = vi
    .spyOn(HTMLElement.prototype, 'scrollWidth', 'get')
    .mockImplementation(() => widths.scroll);
  const client = vi
    .spyOn(HTMLElement.prototype, 'clientWidth', 'get')
    .mockImplementation(() => widths.client);
  try {
    const { container, rerender } = render(<SafeMarkdown text={BUDGET} />);
    const box = container.querySelector('.markdown-table-scroll')!;
    expect(box).toHaveAttribute('data-sideways', 'true');

    widths.client = 600;
    rerender(<SafeMarkdown text={`${BUDGET}\n`} />);
    expect(box).not.toHaveAttribute('data-sideways');
  } finally {
    scroll.mockRestore();
    client.mockRestore();
  }
});

it('measures a table when its box or its content changes size, never because the reply around it is drawn again', () => {
  const watched = new Map<Element, () => void>();
  vi.stubGlobal(
    'ResizeObserver',
    class {
      private mine: Element[] = [];
      constructor(private changed: () => void) {}
      observe(element: Element) {
        this.mine.push(element);
        watched.set(element, this.changed);
      }
      disconnect() {
        this.mine.forEach((element) => watched.delete(element));
      }
    },
  );
  let width = 200;
  const scroll = vi
    .spyOn(HTMLElement.prototype, 'scrollWidth', 'get')
    .mockImplementation(() => width);
  const client = vi
    .spyOn(HTMLElement.prototype, 'clientWidth', 'get')
    .mockReturnValue(309);
  try {
    const { container, rerender, unmount } = render(
      <SafeMarkdown text={BUDGET} />,
    );
    const box = container.querySelector('.markdown-table-scroll')!;
    const changed = (element: Element) => act(() => watched.get(element)!());
    changed(box);
    expect(box).not.toHaveAttribute('data-sideways');

    // More rows come in: drawn again and again, nothing is measured until the table has grown.
    scroll.mockClear();
    let text = BUDGET;
    for (let row = 0; row < 5; row++) {
      text += `\n| A much longer item ${row} | £1 | 1 Dec 2026 |`;
      rerender(<SafeMarkdown text={text} />);
    }
    expect(scroll).not.toHaveBeenCalled();
    width = 533;
    changed(screen.getByRole('table'));
    expect(container.querySelector('.markdown-table-scroll')).toHaveAttribute(
      'data-sideways',
      'true',
    );
    unmount();
    expect(watched.size).toBe(0);
  } finally {
    scroll.mockRestore();
    client.mockRestore();
    vi.unstubAllGlobals();
  }
});
