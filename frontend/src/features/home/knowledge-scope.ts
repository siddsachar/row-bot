import { useEffect, useState } from 'react';
import type { EntitySummary, EntitySummaryPage } from '../../api/types';
import type {
  KnowledgeGraphNode,
  KnowledgeGraphSnapshot,
} from './KnowledgeHome';

/** The project filter's value for memories learned outside any project. */
export const GENERAL = 'general';

/**
 * True when a memory belongs to the project chosen ('' is every memory). One
 * whose projects can't be read is in none of them, general memory included.
 */
export function inProject(node: KnowledgeGraphNode, project: string) {
  if (!project) return true;
  if (node.project_ids === null) return false;
  const projects = node.project_ids ?? [];
  return project === GENERAL ? !projects.length : projects.includes(project);
}

/** True when a snapshot is every saved memory, so it holds every scope too. */
export const holdsEverything = (
  snapshot: Pick<
    KnowledgeGraphSnapshot,
    'project' | 'nodes' | 'total_entities'
  >,
) => !snapshot.project && snapshot.nodes.length >= snapshot.total_entities;

/**
 * How many memories and links a scope has, or null while that isn't known: the
 * snapshot was cut to its limit, and was read for another scope. Until then
 * "nothing here" may be wrong.
 */
export function scopeTotals(
  snapshot: KnowledgeGraphSnapshot | null,
  project: string,
): { memories: number; links: number } | null {
  if (!snapshot) return null;
  if (snapshot.project === project)
    return {
      memories: snapshot.total_entities,
      links: snapshot.total_relations,
    };
  if (!holdsEverything(snapshot)) return null;
  const ids = new Set(
    snapshot.nodes
      .filter((node) => inProject(node, project))
      .map((node) => node.id),
  );
  return {
    memories: ids.size,
    links: snapshot.edges.filter(
      (edge) => ids.has(edge.source_id) && ids.has(edge.target_id),
    ).length,
  };
}

/** Said in place of "no match" when a saved search failed. */
export const SEARCH_FAILED =
  'Row-Bot couldn’t search every memory just now. Try again in a moment.';

/** A search of every saved memory in the scope, not only the loaded ones. */
export type SavedSearch = (
  query: string,
  signal: AbortSignal,
) => Promise<EntitySummaryPage>;

const NONE: readonly EntitySummary[] = [];

/**
 * What a `search` finds for `query`, a moment after the typing stops. The
 * answer to another query, or to another scope's search, is never shown.
 */
export function useSavedSearch(search: SavedSearch | undefined, query: string) {
  const [found, setFound] = useState<{
    query: string;
    search: SavedSearch;
    items: readonly EntitySummary[];
    total: number;
    failed: boolean;
  } | null>(null);
  const asks = Boolean(search) && query.length >= 2;
  useEffect(() => {
    if (!search || !asks) return;
    const abort = new AbortController();
    const settle = (
      items: readonly EntitySummary[],
      total: number,
      failed = false,
    ) => {
      if (!abort.signal.aborted)
        setFound({ query, search, items, total, failed });
    };
    const timer = window.setTimeout(() => {
      search(query, abort.signal).then(
        (page) =>
          page.availability === 'available'
            ? settle(page.items, page.total ?? page.items.length)
            : settle(NONE, 0, true),
        () => settle(NONE, 0, true),
      );
    }, 250);
    return () => {
      abort.abort();
      window.clearTimeout(timer);
    };
  }, [asks, query, search]);
  const current = asks && found?.query === query && found.search === search;
  return {
    searching: asks && !current,
    items: current ? found.items : NONE,
    /** Every match, also those past the ones listed. */
    total: current ? found.total : 0,
    /** Only the loaded memories were searched: "no match" may be wrong. */
    failed: current && found.failed,
  };
}
