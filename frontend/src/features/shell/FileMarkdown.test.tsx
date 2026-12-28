import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import SafeMarkdown from './chat-parity-markdown';
import { FileMarkdown } from './FileMarkdown';

vi.mock('../../runtime', () => ({ useOptionalRuntime: () => null }));

it('a README reads formatted: no raw HTML, no picture loaded, and only web links lead anywhere', () => {
  const { container } = render(
    <FileMarkdown
      text={[
        '# My app',
        '<img src="track.png" onerror="alert(1)"><b>raw</b>',
        '![The home page](https://pictures.example/home.png "Home")',
        '![A drawing](docs/drawing.png)',
        '[![Build](https://ci.example/badge.svg)](https://ci.example/runs)',
        '[Guide](docs/guide.md), [Set up](/settings/system), [Top](#my-app)',
        '[Site](https://site.example "The site") and [mail](mailto:hi@site.example)',
        '[Run](javascript:alert(1))',
        '`[as typed](docs/x.md)`',
        '```',
        '![as typed](https://pictures.example/code.png)',
        '```',
      ].join('\n')}
    />,
  );
  expect(screen.getByRole('heading', { name: 'My app' })).toBeVisible();
  expect(container.querySelector('img, b, script, iframe')).toBeNull();
  expect(
    screen
      .getAllByRole('link')
      .map((link) => [link.textContent, link.getAttribute('href')]),
  ).toEqual([
    ['The home page', 'https://pictures.example/home.png'],
    ['Build', 'https://ci.example/runs'],
    ['Site', 'https://site.example'],
    ['mail', 'mailto:hi@site.example'],
  ]);
  for (const words of ['A drawing', 'Guide, Set up, Top', 'Run'])
    expect(container).toHaveTextContent(words);
  expect(container).not.toHaveTextContent('docs/guide.md');
  expect(screen.getByText('[as typed](docs/x.md)').tagName).toBe('CODE');
  expect(container).toHaveTextContent(
    '![as typed](https://pictures.example/code.png)',
  );
});

const PLACE = '[Set up](/settings/system)';
it.each([
  ['on a line', PLACE],
  ['with its words over two lines', '[Set\nup](/settings/system)'],
  ['in a code block inside a list', `- Step\n  \`\`\`\n  ${PLACE}\n  \`\`\``],
  ['after maths with a backtick', `$\`a$ ${PLACE} \`b\``],
  ['after bold with a backtick', `**a\`b** ${PLACE} \`c\``],
  ['with a mark in its address', '[Set up](/settings/system?x=<)'],
  ['in brackets', '[Set up](</settings/system>)'],
  ['in a heading', `# ${PLACE}`],
  ['in a quote', `> ${PLACE}`],
  ['in a task', `- [ ] ${PLACE}`],
  ['in a table', `| a | b |\n| --- | --- |\n| ${PLACE} | c |`],
  ['in bold', `**${PLACE}**`],
  ['to a chat', '[Set up](/conversations/chat-a)'],
  ['to a guide', '[Set up](/docs/chat/index)'],
  ['to a Home tab', '[Set up](/?tab=knowledge)'],
  ['to another file', '[Set up](docs/setup.md)'],
  ['to another site without its scheme', '[Set up](//site.example/x)'],
])('a file never links to a place in Row-Bot: %s', (_where, text) => {
  const { container } = render(<FileMarkdown text={text} />);
  expect(screen.queryAllByRole('link')).toEqual([]);
  expect(container).toHaveTextContent(/Set\s*up/);
});

it('the same link in a message still opens Settings', () => {
  render(<SafeMarkdown text={PLACE} />);
  expect(screen.getByRole('link')).toHaveAttribute(
    'href',
    expect.stringContaining('/settings/system'),
  );
});
