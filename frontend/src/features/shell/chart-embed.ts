/**
 * Pure helpers for inline Plotly charts: a theme template drawn from the
 * app's chart tokens (so charts follow light and dark), and a data table
 * view of the figure's traces.
 */

type Trace = {
  type?: string;
  name?: string;
  orientation?: string;
  x?: unknown;
  y?: unknown;
  labels?: unknown;
  values?: unknown;
};

const TYPED = {
  i1: Int8Array,
  u1: Uint8Array,
  i2: Int16Array,
  u2: Uint16Array,
  i4: Int32Array,
  u4: Uint32Array,
  f4: Float32Array,
  f8: Float64Array,
} as const;

/**
 * A trace's values as a list. Plotly 6 writes a figure's number columns as
 * typed arrays ({dtype, bdata}, base64); a chart tool's figure has them.
 */
export function traceValues(value: unknown): unknown[] | null {
  if (Array.isArray(value)) return value;
  if (!value || typeof value !== 'object') return null;
  const { dtype, bdata, shape } = value as {
    dtype?: unknown;
    bdata?: unknown;
    shape?: unknown;
  };
  const Kind = TYPED[dtype as keyof typeof TYPED];
  if (
    !Kind ||
    typeof bdata !== 'string' ||
    (shape && String(shape).includes(','))
  )
    return null;
  try {
    const bytes = Uint8Array.from(atob(bdata), (char) => char.charCodeAt(0));
    if (bytes.length % Kind.BYTES_PER_ELEMENT) return null;
    return Array.from(new Kind(bytes.buffer));
  } catch {
    return null;
  }
}

function numeric(values: unknown[] | null): boolean {
  return (
    !!values?.length &&
    values.every(
      (value) =>
        value === null || (typeof value === 'number' && Number.isFinite(value)),
    )
  );
}

/** Whether every trace drawn on the x or y axis carries numbers there. */
function numericAxis(data: unknown[], axis: 'x' | 'y'): boolean {
  const traces = data.filter(
    (trace): trace is Trace =>
      !!trace &&
      typeof trace === 'object' &&
      (trace as Trace)[axis] !== undefined,
  );
  return (
    traces.length > 0 &&
    traces.every((trace) => numeric(traceValues(trace[axis])))
  );
}

function titleText(value: unknown): string {
  if (typeof value === 'string') return value;
  const text = (value as { text?: unknown } | null)?.text;
  return typeof text === 'string' ? text : '';
}

function token(styles: CSSStyleDeclaration, name: string, fallback: string) {
  return styles.getPropertyValue(`--${name}`).trim() || fallback;
}

/** Layout overrides that replace the tool's own template with the app's. */
export function chartLayout(
  layout: Record<string, unknown>,
  styles: CSSStyleDeclaration,
  data: unknown[] = [],
): Record<string, unknown> {
  const text = token(styles, 'text-secondary', '#BCC4CF');
  const muted = token(styles, 'text-muted', '#98A2B1');
  const grid = token(styles, 'border-subtle', '#252C37');
  // Series 1 and 2 are blue and teal, close in hue and lightness: a second
  // series takes amber, so two series always read apart (R32).
  const colorway = [1, 4, 3, 2, 5, 6].map((index) =>
    token(styles, `chart-series-${index}`, '#92B5D8'),
  );
  const font = token(styles, 'font-sans', 'sans-serif');
  const axis = {
    gridcolor: grid,
    linecolor: grid,
    zerolinecolor: grid,
    tickcolor: grid,
    tickfont: { color: muted },
    title: { font: { color: muted } },
  };
  const template = {
    layout: {
      colorway,
      font: { family: font, color: text, size: 12 },
      paper_bgcolor: 'rgba(0,0,0,0)',
      plot_bgcolor: 'rgba(0,0,0,0)',
      xaxis: axis,
      yaxis: axis,
      legend: { font: { color: text }, bgcolor: 'rgba(0,0,0,0)' },
      title: { font: { color: token(styles, 'text-primary', '#E8EBF0') } },
    },
  };
  // A figure's own hover colours can be unreadable (a pale series name on light
  // grey, B294): the app's label wins over the tool's.
  const hoverlabel = {
    bgcolor: token(styles, 'surface-overlay', '#1C222C'),
    bordercolor: grid,
    font: { color: token(styles, 'text-primary', '#E8EBF0') },
    namelength: -1,
  };
  // The card header shows the title; the plot keeps its full height. A fixed
  // width or height would stop it filling the card or the Expand dialog (B290).
  const {
    template: _template,
    title: _title,
    width: _width,
    height: _height,
    ...rest
  } = layout;
  void _template;
  void _title;
  void _width;
  void _height;
  // Numbers on an axis are grouped in thousands (£1,600), as the reply's text
  // writes them; an axis the figure formats itself keeps its own format.
  const axes: Record<string, unknown> = {};
  for (const name of ['x', 'y'] as const) {
    const key = `${name}axis`;
    const own = (rest[key] ?? {}) as Record<string, unknown>;
    if (numericAxis(data, name) && !own.tickformat && !own.type)
      axes[key] = { ...own, tickformat: ',~f' };
  }
  return {
    ...rest,
    ...axes,
    template,
    hoverlabel,
    // The tool's figure may carry its own dark backgrounds; the card owns them.
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: 'rgba(0,0,0,0)',
    font: { family: font, color: text, size: 12 },
    margin: { l: 48, r: 16, t: 16, b: 40 },
    autosize: true,
  };
}

/** A trace part without the one colour the chart tool's palette gave it. */
function uncoloured(part: unknown): unknown {
  if (!part || typeof part !== 'object') return part;
  const { color, ...rest } = part as Record<string, unknown>;
  return typeof color === 'string' ? rest : part;
}

/**
 * Traces in the app's series colours, with the series name inside the themed
 * hover label. The chart tool's figure gives each series one colour from
 * Plotly's own palette; without it the app's colours (light and dark) apply
 * (R32). Plotly otherwise draws the name in a second box of its own (a pale
 * series colour on light grey in the dark theme, B294). Traces with their own
 * template keep it; a pie keeps its slices' colours.
 */
export function chartTraces(data: unknown[]): unknown[] {
  return data.map((trace) => {
    if (!trace || typeof trace !== 'object') return trace;
    const value = trace as Record<string, unknown>;
    if (value.type === 'pie') return trace;
    const themed = {
      ...value,
      ...(value.marker ? { marker: uncoloured(value.marker) } : {}),
      ...(value.line ? { line: uncoloured(value.line) } : {}),
    };
    if (value.hovertemplate || !value.name) return themed;
    return {
      ...themed,
      hovertemplate: '<b>%{fullData.name}</b><br>%{x}: %{y}<extra></extra>',
    };
  });
}

function cell(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'number')
    return Number.isInteger(value)
      ? value.toLocaleString('en-GB')
      : value.toLocaleString('en-GB', { maximumFractionDigits: 4 });
  return String(value);
}

/**
 * Traces as one table: a shared x column where the traces agree. The first
 * column is named by the x axis's title (blank without one), and values keep
 * the value axis's unit (£1,200, 40%).
 */
export function figureTable(
  data: unknown[],
  layout: Record<string, unknown> = {},
): {
  headers: string[];
  rows: string[][];
} | null {
  const traces = data.filter(
    (trace): trace is Trace => Boolean(trace) && typeof trace === 'object',
  );
  const pie = traces.find((trace) => trace.labels && trace.values);
  if (pie) {
    const values = traceValues(pie.values) ?? [];
    return {
      headers: ['Label', pie.name || 'Value'],
      rows: (traceValues(pie.labels) ?? []).map((label, index) => [
        cell(label),
        cell(values[index]),
      ]),
    };
  }
  const flipped = traces.some((trace) => trace.orientation === 'h');
  const [keyAxis, valueAxis]: ('x' | 'y')[] = flipped ? ['y', 'x'] : ['x', 'y'];
  const series = traces.flatMap((trace) => {
    const values = traceValues(trace[valueAxis]);
    if (!values) return [];
    const keys = traceValues(trace[keyAxis]) ?? values.map((_, index) => index);
    return [{ name: trace.name, values, keys }];
  });
  if (!series.length) return null;
  const keys: unknown[] = [];
  const seen = new Set<string>();
  for (const trace of series)
    trace.keys.forEach((value) => {
      const key = String(value);
      if (!seen.has(key)) {
        seen.add(key);
        keys.push(value);
      }
    });
  if (keys.length > 500) keys.length = 500;
  const axis = (name: string) =>
    (layout[`${name}axis`] ?? {}) as Record<string, unknown>;
  const unit = axis(valueAxis);
  const prefix = typeof unit.tickprefix === 'string' ? unit.tickprefix : '';
  const suffix = typeof unit.ticksuffix === 'string' ? unit.ticksuffix : '';
  return {
    headers: [
      titleText(axis(keyAxis).title),
      ...series.map((trace, index) => trace.name || `Series ${index + 1}`),
    ],
    rows: keys.map((key) => [
      cell(key),
      ...series.map((trace) => {
        const at = trace.keys.findIndex(
          (value) => String(value) === String(key),
        );
        const shown = at < 0 ? '' : cell(trace.values[at]);
        return shown && `${prefix}${shown}${suffix}`;
      }),
    ]),
  };
}
