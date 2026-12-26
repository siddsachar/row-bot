import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import SafeMarkdown from './chat-parity-markdown';

it('renders useful Markdown structure without interpreting raw HTML', () => {
  const { container } = render(
    <SafeMarkdown
      text={[
        '# Result',
        '',
        '**Strong** and *emphasized* with `inline()`.',
        '',
        '- first',
        '- second',
        '',
        '> quoted',
        '',
        '| Item | State |',
        '| --- | --- |',
        '| Build | Ready |',
        '',
        '```ts',
        '<script>not markup</script>',
        '```',
      ].join('\n')}
    />,
  );
  expect(screen.getByRole('heading', { name: 'Result' })).toBeVisible();
  expect(screen.getByText('Strong')).toHaveProperty('tagName', 'STRONG');
  expect(screen.getByText('emphasized')).toHaveProperty('tagName', 'EM');
  expect(screen.getByText('inline()')).toHaveProperty('tagName', 'CODE');
  expect(screen.getByRole('list')).toHaveTextContent('firstsecond');
  expect(screen.getByText('quoted').closest('blockquote')).not.toBeNull();
  expect(within(screen.getByRole('table')).getByText('Ready')).toBeVisible();
  expect(screen.getByText('<script>not markup</script>')).toBeVisible();
  expect(container.querySelector('script')).toBeNull();
});

it('keeps snake_case names literal while underscores still emphasise words', () => {
  const { container } = render(
    <SafeMarkdown text="Call workspace_file_delete or __init__ now; _this_ is emphasised." />,
  );
  expect(container).toHaveTextContent(
    'Call workspace_file_delete or init now; this is emphasised.',
  );
  expect(container.querySelectorAll('em')).toHaveLength(1);
  expect(container.querySelector('em')).toHaveTextContent('this');
});

it('allows ordinary web links and leaves dangerous protocols as visible text', () => {
  const { container } = render(
    <SafeMarkdown text="[Docs](https://example.test/docs) [Bad](javascript:alert(1))" />,
  );
  expect(screen.getByRole('link', { name: 'Docs' })).toHaveAttribute(
    'href',
    'https://example.test/docs',
  );
  expect(screen.getByRole('link', { name: 'Docs' })).toHaveAttribute(
    'rel',
    'noreferrer noopener',
  );
  expect(screen.queryByRole('link', { name: 'Bad' })).toBeNull();
  expect(container).toHaveTextContent('[Bad](javascript:alert(1))');
});

it('starts a pipe table immediately after prose and handles GFM forms safely', () => {
  const { container } = render(
    <SafeMarkdown
      text={[
        'Build results follow:',
        'Item | State',
        ':--- | ---:',
        'Build | Ready',
        'Escaped \\| name | **Done**',
        '',
        '| Name | Link |',
        '| --- | --- |',
        '| <img src=x onerror=alert(1)> | [safe](https://example.test) |',
      ].join('\n')}
    />,
  );
  expect(screen.getByText('Build results follow:').tagName).toBe('P');
  const tables = screen.getAllByRole('table');
  expect(tables).toHaveLength(2);
  expect(within(tables[0]).getByText('Escaped | name')).toBeVisible();
  expect(within(tables[0]).getByText('Done').tagName).toBe('STRONG');
  expect(within(tables[1]).getByRole('link', { name: 'safe' })).toHaveAttribute(
    'href',
    'https://example.test',
  );
  expect(container.querySelector('img')).toBeNull();
  expect(tables[0].parentElement).toHaveClass('markdown-table-scroll');
});

it.each([
  '/?tab=knowledge&view=documents&doc=0f8c-4b1e_a&page=3',
  // As a model writes it at times, without its first slash.
  '?tab=knowledge&view=documents&doc=0f8c-4b1e_a&page=3',
  '/app-v2/?tab=knowledge&view=documents&doc=0f8c-4b1e_a&page=3',
])('opens a cited document page in place, from %s (H5)', (address) => {
  render(
    <MemoryRouter>
      <SafeMarkdown text={`Rent is monthly [Lease.pdf, p. 3](${address}).`} />
    </MemoryRouter>,
  );
  const cited = screen.getByRole('link', { name: 'Lease.pdf, p. 3' });
  expect(cited).toHaveClass('settings-link-chip');
  expect(cited).toHaveAttribute(
    'href',
    '/?tab=knowledge&view=documents&doc=0f8c-4b1e_a&page=3',
  );
  expect(cited).not.toHaveAttribute('target');
});

it('labels fenced code and provides truthful copy', async () => {
  const copyText = vi.fn().mockResolvedValue(true);
  render(
    <SafeMarkdown
      text={'```ts\nconst ready = true;\n```'}
      copyText={copyText}
    />,
  );

  expect(screen.getByText('TypeScript')).toBeVisible();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Copy code' })),
  );
  expect(copyText).toHaveBeenCalledExactlyOnceWith('const ready = true;');
  expect(screen.getByRole('status')).toHaveTextContent('Code copied.');
});

it('turns numbered links into source chips with the domain and autolinks bare URLs', () => {
  render(
    <SafeMarkdown text="Retrieval scores lead [1](https://www.example.test/leaderboard) and [2](https://docs.example.org/a). See https://example.test/notes." />,
  );
  const first = screen.getByRole('link', {
    name: 'Source 1: example.test',
  });
  expect(first).toHaveAttribute('href', 'https://www.example.test/leaderboard');
  expect(first).toHaveAttribute('rel', 'noreferrer noopener');
  expect(first).toHaveClass('citation-chip');
  expect(
    screen.getByRole('link', { name: 'Source 2: docs.example.org' }),
  ).toBeVisible();
  // A bare URL becomes a compact chip; trailing punctuation stays prose.
  expect(
    screen.getByRole('link', { name: 'example.test/notes' }),
  ).toHaveAttribute('href', 'https://example.test/notes');
});

it.each([
  // A named link keeps its own brackets, and only those.
  [
    'An [ISBN](https://en.wikipedia.org/wiki/ISBN_(identifier)) names a book.',
    ['https://en.wikipedia.org/wiki/ISBN_(identifier)'],
    'An ISBN names a book.',
  ],
  [
    '[Tea](https://a.test/Tea_(drink)_(hot)#uses) (see [x](https://a.test/c))',
    ['https://a.test/Tea_(drink)_(hot)#uses', 'https://a.test/c'],
    'Tea (see x)',
  ],
  [
    'Books need one [1](https://a.test/ISBN_(identifier)).',
    ['https://a.test/ISBN_(identifier)'],
    'Books need one 1a.test.',
  ],
  // A bare address too.
  [
    'See https://a.test/wiki/ISBN_(identifier).',
    ['https://a.test/wiki/ISBN_(identifier)'],
    'See a.test/wiki/ISBN_(identifier).',
  ],
  [
    '(https://a.test/c) (https://a.test/ISBN_(identifier))',
    ['https://a.test/c', 'https://a.test/ISBN_(identifier)'],
    '(a.test/c) (a.test/ISBN_(identifier))',
  ],
  // An unclosed bracket is not the address's.
  ['https://a.test/c(see', ['https://a.test/c'], 'a.test/c(see'],
])('ends a link at its own last bracket: %s', (text, hrefs, shown) => {
  const { container } = render(<SafeMarkdown text={text} />);
  expect(
    screen.getAllByRole('link').map((link) => link.getAttribute('href')),
  ).toEqual(hrefs);
  expect(container).toHaveTextContent(shown, { normalizeWhitespace: true });
  expect(container.textContent).toBe(shown);
});

it.each([
  ['a link', `[x](https://a.test/${'(b'.repeat(20_000)}`],
  ['a link of closed brackets', `[x](https://a.test/${'(b)'.repeat(20_000)}`],
  ['a bare address', `https://a.test/(${'b.'.repeat(20_000)}`],
])('reads %s that never closes without stalling', (_name, text) => {
  const { container } = render(<SafeMarkdown text={text} />);
  expect(container).toHaveTextContent('a.test');
});

it('copies a table as CSV with markup removed and fields quoted', async () => {
  const copyText = vi.fn().mockResolvedValue(true);
  render(
    <SafeMarkdown
      copyText={copyText}
      text={[
        '| Model | Note |',
        '| --- | --- |',
        '| **Mixedbread** | fast, small |',
        '| `bge-m3` | "multilingual" |',
        '| [ISBN](https://a.test/ISBN_(identifier)) | book |',
      ].join('\n')}
    />,
  );
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Copy as CSV' })),
  );
  expect(copyText).toHaveBeenCalledExactlyOnceWith(
    'Model,Note\r\nMixedbread,"fast, small"\r\nbge-m3,"""multilingual"""\r\nISBN,book',
  );
  expect(screen.getByRole('status')).toHaveTextContent('Table copied as CSV.');
});

it('shows a Markdown task list as checkboxes the person can tick', () => {
  const { container } = render(
    <SafeMarkdown
      text={'- [ ] Book the room\n- [x] Send the **agenda**\n- plain note'}
    />,
  );
  const open = screen.getByRole('checkbox', { name: 'Book the room' });
  const done = screen.getByRole('checkbox', { name: 'Send the agenda' });
  expect(open).not.toBeChecked();
  expect(done).toBeChecked();
  expect(container).not.toHaveTextContent('[x]');
  expect(screen.getByText('agenda').tagName).toBe('STRONG');
  fireEvent.click(open);
  expect(open).toBeChecked();
  fireEvent.click(done);
  expect(done).not.toBeChecked();
  expect(screen.getByRole('list')).toHaveClass('task-list');
  expect(screen.getByText('plain note').closest('li')).not.toHaveClass(
    'task-item',
  );
});

it('keeps numbering when a paragraph splits an ordered list', () => {
  render(
    <SafeMarkdown
      text={[
        '1. First source',
        'https://example.test/one',
        '2. Second source',
        'https://example.test/two',
      ].join('\n')}
    />,
  );
  const lists = screen.getAllByRole('list') as HTMLOListElement[];
  expect(lists.map((list) => list.start)).toEqual([1, 2]);
  expect(lists[1]).toHaveTextContent('Second source');
});

it('numbers a list from the number it starts with', () => {
  render(<SafeMarkdown text={'3. Third\n4. Fourth'} />);
  expect((screen.getByRole('list') as HTMLOListElement).start).toBe(3);
});

it('collapses a runaway reply of empty lines so it cannot fill the screen (U4)', () => {
  const emptyLines = Array.from({ length: 400 }, () => '>  ').join('\n');
  const { container } = render(
    <SafeMarkdown
      text={`> Dear Sam,\n>  \n> Thank you.\n${emptyLines}\n> >  \n${'  \n'.repeat(300)}Kind regards`}
    />,
  );
  const quote = container.querySelector('blockquote')!;
  // The letter and one gap inside it; no empty lines after it, no stray ">".
  expect(quote).toHaveTextContent(/^Dear Sam,Thank you\.$/);
  expect(quote.querySelectorAll('br')).toHaveLength(2);
  expect(container).not.toHaveTextContent('>');
  expect(screen.getByText('Kind regards')).toBeVisible();
});

it('shows a quote of nothing but empty lines as nothing, and keeps code exactly', () => {
  const { container } = render(
    <SafeMarkdown text={`>  \n>\n> >  \n\n\`\`\`\na\n\n\n\n\nb\n\`\`\``} />,
  );
  expect(container.querySelector('blockquote')).toBeNull();
  expect(container.querySelector('pre')?.textContent).toContain('a\n\n\n\n\nb');
});

it('nests indented list items, mixing numbered and bulleted lists', () => {
  render(
    <SafeMarkdown
      text={[
        '1. Plan',
        '   - Draft',
        '   - Review',
        '     1. Notes',
        '2. Ship',
        '   with care',
      ].join('\n')}
    />,
  );
  const outer = screen.getAllByRole('list')[0];
  expect(outer.tagName).toBe('OL');
  const steps = within(outer).getAllByRole('listitem', { hidden: false });
  const [plan] = steps;
  const bullets = within(plan).getAllByRole('list')[0];
  expect(bullets.tagName).toBe('UL');
  expect(within(bullets).getByText('Draft')).toBeInTheDocument();
  const notes = within(bullets).getByRole('list');
  expect(notes.tagName).toBe('OL');
  expect(notes).toHaveTextContent('Notes');
  // The indented line goes on with its item, not as a paragraph of its own.
  expect(outer.lastElementChild).toHaveTextContent('Shipwith care');
  expect(outer.children).toHaveLength(2);
});

it('keeps a numbered list and a bullet list that follow each other apart', () => {
  render(<SafeMarkdown text={'1. one\n2. two\n- three'} />);
  expect(screen.getAllByRole('list').map((list) => list.tagName)).toEqual([
    'OL',
    'UL',
  ]);
});

it('shows a bold link’s words in bold, never their asterisks', () => {
  const { container } = render(
    <SafeMarkdown text="Made [**plot-test**](http://127.0.0.1:51234/app-v2/), [the `box` one](https://example.test/a) and [**Home**](/?tab=today)." />,
  );
  const link = screen.getByRole('link', { name: 'plot-test' });
  expect(link).toHaveAttribute('href', 'http://127.0.0.1:51234/app-v2/');
  expect(within(link).getByText('plot-test').tagName).toBe('STRONG');
  expect(screen.getByRole('link', { name: 'the box one' })).toBeVisible();
  expect(container).toHaveTextContent('Made plot-test, the box one and Home.');
});
