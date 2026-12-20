import type { Snapshot } from './types';

type Row = Snapshot['rows'][number];

const encoder = new TextEncoder();
const bytes = (value: unknown) =>
  encoder.encode(JSON.stringify(value)).byteLength;

// A row never changes in place, so each is measured once.
const measured = new WeakMap<Row, number>();

function rowBytes(row: Row): number {
  const known = measured.get(row);
  if (known !== undefined) return known;
  const size = bytes(row);
  measured.set(row, size);
  return size;
}

/**
 * The size of a chat's live window as JSON. Each piece of a streamed reply is
 * checked against the limit: only the row it changed is measured again, so a
 * reply costs the same in a long chat as in a new one.
 */
export function projectionBytes(projection: Snapshot): number {
  const { rows } = projection;
  return rows.reduce(
    (total, row) => total + rowBytes(row),
    bytes({ ...projection, rows: [] }) + Math.max(0, rows.length - 1),
  );
}
