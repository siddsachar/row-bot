import { expect, it, vi } from 'vitest';
import { projectionBytes } from './projection-size';
import type { Snapshot } from './types';

const row = (id: string, text: string): Snapshot['rows'][number] => ({
  id,
  role: 'assistant',
  blocks: [{ type: 'text', text }],
});
const snapshot = (rows: Snapshot['rows']) =>
  ({
    conversation_id: 'chat',
    cursor: 'cursor',
    projection_revision: '1',
    generation: null,
    rows,
  }) as unknown as Snapshot;

it('measures the window exactly as its JSON', () => {
  for (const rows of [
    [],
    [row('a', 'one')],
    [row('a', 'héllo "quoted"\n'), row('b', '日本語 🚲'), row('c', '')],
  ]) {
    const window = snapshot(rows);
    expect(projectionBytes(window)).toBe(
      new TextEncoder().encode(JSON.stringify(window)).byteLength,
    );
  }
});

it('measures only the row a piece of a reply changed', () => {
  const rows = Array.from({ length: 150 }, (_, index) =>
    row(`row-${index}`, 'x'.repeat(2000)),
  );
  projectionBytes(snapshot(rows));
  const stringify = vi.spyOn(JSON, 'stringify');
  try {
    const next = snapshot([...rows.slice(0, -1), row('row-149', 'grown')]);
    projectionBytes(next);
    const read = stringify.mock.results.reduce(
      (total, result) => total + String(result.value).length,
      0,
    );
    expect(read).toBeLessThan(2000);
  } finally {
    stringify.mockRestore();
  }
});
