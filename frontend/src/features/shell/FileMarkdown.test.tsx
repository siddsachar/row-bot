import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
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
  for (const words of [/A drawing/, /Guide, Set up, Top/, /Run/])
    expect(screen.getByText(words)).toBeVisible();
  expect(container).not.toHaveTextContent('docs/guide.md');
  expect(screen.getByText('[as typed](docs/x.md)').tagName).toBe('CODE');
  expect(container).toHaveTextContent(
    '![as typed](https://pictures.example/code.png)',
  );
});
