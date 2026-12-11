import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { OverlayProvider } from '../../ui/overlays';
import { Chart } from './RichChart';

// The plot itself needs Plotly; the card around it does not.
vi.mock('../../ui/local-runtime', () => ({
  loadLocalRuntimeScript: () => new Promise(() => {}),
}));

const figure = (title?: string) =>
  JSON.stringify({
    data: [{ type: 'bar', name: 'This week', x: ['Mon'], y: [5] }],
    layout: title ? { title: { text: title } } : {},
  });

function draw(props: Parameters<typeof Chart>[0]) {
  return render(
    <OverlayProvider>
      <Chart {...props} />
    </OverlayProvider>,
  );
}

it("names a tool's chart by what it shows, without the tool's log line under it (R32)", () => {
  const { container } = draw({
    figure: figure(),
    label: 'Chart created: Weekly running distance (7 data points)',
  });

  expect(container.querySelector('.rich-block-title')).toHaveTextContent(
    'Weekly running distance',
  );
  expect(container.querySelector('figcaption')).toBeNull();
  expect(screen.queryByText(/Chart created/)).toBeNull();
});

it('keeps a caption that says something the title does not', () => {
  const { container } = draw({
    figure: figure('Monthly spending'),
    label: 'Spending fell in March\nJan: 1200',
  });

  expect(container.querySelector('.rich-block-title')).toHaveTextContent(
    'Monthly spending',
  );
  expect(container.querySelector('figcaption')).toHaveTextContent(
    'Spending fell in March',
  );
});

it('leaves its name out where the surface above already shows it (R30)', () => {
  const { container } = draw({
    figure: figure('Monthly spending'),
    label: 'Monthly spending\nJan: 1200',
    titled: false,
  });

  expect(container.querySelector('.rich-block-title')).toBeEmptyDOMElement();
  expect(
    screen.getByRole('button', { name: 'Show data table' }),
  ).toBeInTheDocument();
});
