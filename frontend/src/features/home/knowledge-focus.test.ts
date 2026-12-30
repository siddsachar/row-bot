import { describe, expect, it } from 'vitest';
import type { KnowledgeGraphEdge, KnowledgeGraphNode } from './KnowledgeHome';
import { RING_LIMIT, focusedMemories } from './knowledge-focus';

const node = (id: string, is_user = false) =>
  ({ id, is_user }) as KnowledgeGraphNode;
const edge = (source_id: string, target_id: string) =>
  ({
    id: `${source_id}-${target_id}`,
    source_id,
    target_id,
  }) as KnowledgeGraphEdge;
const ids = (value: ReadonlySet<string>) => [...value].sort();

// me - a, b; a - c; c - d; nothing links e.
const nodes = [
  node('me', true),
  ...['a', 'b', 'c', 'd', 'e'].map((id) => node(id)),
];
const edges = [
  edge('me', 'a'),
  edge('b', 'me'),
  edge('a', 'c'),
  edge('c', 'd'),
];

describe('the memories a phone’s graph draws', () => {
  it('starts at the person and their links, a ring more each step, the unlinked last', () => {
    const at = (steps: number) => ids(focusedMemories(nodes, edges, { steps }));
    expect(at(1)).toEqual(['a', 'b', 'me']);
    expect(at(2)).toEqual(['a', 'b', 'c', 'me']);
    expect(at(3)).toEqual(['a', 'b', 'c', 'd', 'me']);
    expect(at(4)).toEqual(['a', 'b', 'c', 'd', 'e', 'me']);
  });

  it('brings in an opened memory’s links and keeps what was there', () => {
    expect(ids(focusedMemories(nodes, edges, { opened: ['a'] }))).toEqual([
      'a',
      'b',
      'c',
      'me',
    ]);
  });

  it('starts at the most linked memory when nothing links the person', () => {
    const without = edges.filter(
      (item) => item.source_id !== 'me' && item.target_id !== 'me',
    );
    expect(ids(focusedMemories(nodes, without, {}))).toEqual(['a', 'c', 'd']);
    expect(ids(focusedMemories([], [], {}))).toEqual([]);
  });

  it('draws at most 150 at first, the most linked ones, and every step only adds', () => {
    const many = Array.from({ length: 400 }, (_, index) => node(`n${index}`));
    const star = many.map((item) => edge('me', item.id));
    // The last one links on, so it ranks before the others.
    const all = [node('me', true), ...many, node('far')];
    const linked = [...star, edge('n399', 'far')];
    const first = focusedMemories(all, linked, {});
    expect(first.size).toBe(RING_LIMIT);
    expect(first.has('n399')).toBe(true);
    let before = first;
    for (let steps = 2; before.size < all.length; steps += 1) {
      const next = focusedMemories(all, linked, { steps });
      expect(next.size).toBeGreaterThan(before.size);
      for (const id of before) expect(next.has(id)).toBe(true);
      before = next;
    }
    expect(before.size).toBe(402);
  });
});
