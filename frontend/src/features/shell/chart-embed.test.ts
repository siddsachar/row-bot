import { describe, expect, it } from 'vitest';

import { chartLayout, chartTraces, figureTable } from './chart-embed';

const styles = {
  getPropertyValue: (name: string) =>
    ({
      '--surface-overlay': '#1C222C',
      '--text-primary': '#E8EBF0',
    })[name] ?? '',
} as unknown as CSSStyleDeclaration;

describe('chartLayout', () => {
  it("uses the app's hover label over the figure's own colours (B294)", () => {
    const layout = chartLayout(
      { hoverlabel: { bgcolor: '#EEEEEE', font: { color: '#C6B3F5' } } },
      styles,
    );
    expect(layout.hoverlabel).toMatchObject({
      bgcolor: '#1C222C',
      font: { color: '#E8EBF0' },
    });
  });

  it('lets the plot fill its card or the Expand dialog (B290)', () => {
    const layout = chartLayout(
      { width: 700, height: 420, xaxis: { title: 'Month' } },
      styles,
    );
    expect(layout).not.toHaveProperty('width');
    expect(layout).not.toHaveProperty('height');
    expect(layout).toMatchObject({ autosize: true, xaxis: { title: 'Month' } });
  });
});

describe('chartTraces', () => {
  it('puts the series name inside the themed hover label (B294)', () => {
    const [line, own, pie] = chartTraces([
      { type: 'scatter', name: 'water_gbp', x: [1], y: [2] },
      { type: 'bar', name: 'gas', hovertemplate: '%{y} kWh' },
      { type: 'pie', name: 'share', labels: ['a'], values: [1] },
    ]) as Record<string, unknown>[];
    expect(line.hovertemplate).toBe(
      '<b>%{fullData.name}</b><br>%{x}: %{y}<extra></extra>',
    );
    expect(own.hovertemplate).toBe('%{y} kWh');
    expect(pie).not.toHaveProperty('hovertemplate');
  });
});

const tokens = {
  getPropertyValue: (name: string) =>
    ({
      '--chart-series-1': '#92B5D8',
      '--chart-series-2': '#72C9C2',
      '--chart-series-3': '#BEA7EA',
      '--chart-series-4': '#E8BE68',
    })[name] ?? '',
} as unknown as CSSStyleDeclaration;

// Plotly 6 writes a figure's number columns as typed arrays: [5, 0, 8] as int8.
const typed = (values: number[]) => ({
  dtype: 'i1',
  bdata: btoa(String.fromCharCode(...values)),
});

describe('chart colours and axes', () => {
  it('draws a second series in a colour that reads apart from the first (R32)', () => {
    const layout = chartLayout({}, tokens) as {
      template: { layout: { colorway: string[] } };
    };
    expect(layout.template.layout.colorway.slice(0, 3)).toEqual([
      '#92B5D8',
      '#E8BE68',
      '#BEA7EA',
    ]);
  });

  it('groups thousands on a number axis and leaves other axes alone (R30)', () => {
    const layout = chartLayout(
      { yaxis: { tickprefix: '£' }, xaxis: { automargin: true } },
      styles,
      [{ type: 'bar', x: ['Jan', 'Feb'], y: typed([16, 12]) }],
    );
    expect(layout.yaxis).toEqual({ tickprefix: '£', tickformat: ',~f' });
    expect(layout.xaxis).toEqual({ automargin: true });
    const own = chartLayout({ yaxis: { tickformat: '.0%' } }, styles, [
      { type: 'bar', x: ['a'], y: [0.5] },
    ]);
    expect(own.yaxis).toEqual({ tickformat: '.0%' });
  });
});

describe('figureTable', () => {
  it("reads a tool chart's typed arrays and names the first column by its axis", () => {
    const table = figureTable(
      [
        { type: 'bar', name: 'This week', x: ['Mon', 'Tue'], y: typed([5, 0]) },
        { type: 'bar', name: 'Last week', x: ['Mon', 'Tue'], y: typed([4, 6]) },
      ],
      { xaxis: { title: { text: 'Day' } } },
    );
    expect(table).toEqual({
      headers: ['Day', 'This week', 'Last week'],
      rows: [
        ['Mon', '5', '4'],
        ['Tue', '0', '6'],
      ],
    });
  });

  it('keeps the value axis unit and never names a column "x" (R30)', () => {
    const table = figureTable(
      [{ type: 'bar', name: 'Spending', x: ['Jan', 'Feb'], y: [1200, 1610] }],
      { yaxis: { tickprefix: '£' } },
    );
    expect(table?.headers).toEqual(['', 'Spending']);
    expect(table?.rows).toEqual([
      ['Jan', '£1,200'],
      ['Feb', '£1,610'],
    ]);
  });

  it('reads a horizontal bar chart by its categories', () => {
    const table = figureTable([
      {
        type: 'bar',
        orientation: 'h',
        name: 'km',
        y: ['Ana', 'Ben'],
        x: [3, 7],
      },
    ]);
    expect(table?.rows).toEqual([
      ['Ana', '3'],
      ['Ben', '7'],
    ]);
  });
});

describe("the chart tool's own colours", () => {
  it("give way to the app's series colours; per-point and pie colours stay (R32)", () => {
    const [bar, line, points, pie] = chartTraces([
      {
        type: 'bar',
        name: 'This week',
        marker: { color: '#636efa', pattern: { shape: '' } },
      },
      {
        type: 'scatter',
        name: 'Last week',
        line: { color: '#EF553B', width: 2 },
      },
      { type: 'scatter', name: 'Each', marker: { color: ['#111', '#222'] } },
      { type: 'pie', marker: { colors: ['#111'] }, labels: ['a'], values: [1] },
    ]) as Record<string, Record<string, unknown>>[];
    expect(bar.marker).toEqual({ pattern: { shape: '' } });
    expect(line.line).toEqual({ width: 2 });
    expect(points.marker).toEqual({ color: ['#111', '#222'] });
    expect(pie.marker).toEqual({ colors: ['#111'] });
  });
});
