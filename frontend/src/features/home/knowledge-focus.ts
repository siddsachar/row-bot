import type { KnowledgeGraphEdge, KnowledgeGraphNode } from './KnowledgeHome';

/** The most memories one step of the phone's graph draws. */
export const RING_LIMIT = 150;
/** The most of an opened memory's own links that join the graph. */
const OPENED_LIMIT = 40;

/**
 * The part of the memory graph a phone draws: the person's own memory (or the
 * most linked one) and what it links to, at most RING_LIMIT. Each step takes
 * in one more ring and as many memories again; past the last ring come those
 * nothing links to. A memory the person opened, and its own links, are always
 * in. A later step, or one more opened, never takes a memory away.
 */
export function focusedMemories(
  nodes: readonly KnowledgeGraphNode[],
  edges: readonly KnowledgeGraphEdge[],
  { steps = 1, opened = [] }: { steps?: number; opened?: readonly string[] },
): ReadonlySet<string> {
  const byId = new Map(nodes.map((node) => [node.id, node]));
  const links = new Map<string, Set<string>>();
  const link = (from: string, to: string) => {
    if (!links.has(from)) links.set(from, new Set());
    links.get(from)!.add(to);
  };
  for (const { source_id, target_id } of edges) {
    if (source_id === target_id || !byId.has(source_id) || !byId.has(target_id))
      continue;
    link(source_id, target_id);
    link(target_id, source_id);
  }
  // Most linked first; the id settles ties, so the picture never varies.
  const order = (left: string, right: string) =>
    (links.get(right)?.size ?? 0) - (links.get(left)?.size ?? 0) ||
    (left < right ? -1 : 1);
  const ranked = [...byId.keys()].sort(order);
  const person = nodes.find((node) => node.is_user)?.id;
  const hub = person && links.has(person) ? person : (ranked[0] ?? person);
  if (hub === undefined) return new Set();

  const room = RING_LIMIT * steps;
  const reached = new Set([hub]);
  let ring = [hub];
  for (let depth = 0; depth < steps; depth += 1) {
    const next = new Set<string>();
    for (const id of ring)
      for (const peer of links.get(id) ?? [])
        if (!reached.has(peer)) next.add(peer);
    if (next.size === 0) {
      for (const id of ranked) reached.add(id);
      break;
    }
    ring = [...next].sort(order);
    for (const id of ring) reached.add(id);
  }
  const shown = new Set([...reached].slice(0, room));
  for (const id of opened) {
    if (!byId.has(id)) continue;
    shown.add(id);
    for (const peer of [...(links.get(id) ?? [])]
      .sort(order)
      .slice(0, OPENED_LIMIT))
      shown.add(peer);
  }
  return shown;
}
