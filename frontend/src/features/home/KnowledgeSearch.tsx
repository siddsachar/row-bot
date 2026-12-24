import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
} from 'react';
import { Search } from 'lucide-react';
import type { EntitySummary, EntitySummaryPage } from '../../api/types';
import { humanizeToken } from '../../ui/format';
import type { KnowledgeGraphNode, MemorySummary } from './KnowledgeHome';
import { TypeDot, inProject } from './MemoriesView';
import {
  knowledgeDocumentsReady,
  useDocumentMatches,
  type KnowledgeDocumentMatch,
} from './KnowledgeDocuments';
import { FileText } from 'lucide-react';

/** A search suggestion: a loaded memory, one only the library search found, or a document. */
type SearchMatch =
  | { kind: 'node'; node: KnowledgeGraphNode }
  | { kind: 'saved'; memory: MemorySummary }
  | { kind: 'document'; document: KnowledgeDocumentMatch };

/**
 * Typeahead over memory names: choosing one focuses it and its neighbours.
 * With `searchAll`, the saved library is searched too (names, descriptions,
 * aliases and tags), so memories the map does not show are found as well.
 * Documents whose names match follow the memories. Within a scope (a project,
 * or general memory) only what belongs to it is suggested.
 */
export default function KnowledgeSearch({
  nodes,
  scope = '',
  onChoose,
  total,
  onSearchAll,
  searchAll,
  onOpenSaved,
  onOpenDocument,
}: {
  nodes: readonly KnowledgeGraphNode[];
  /** '' everything, 'general' or a project's id. */
  scope?: string;
  onChoose: (node: KnowledgeGraphNode) => void;
  /** Every saved memory, when only some of them are loaded. */
  total?: number;
  /** Load every memory so the search covers them all. */
  onSearchAll?: () => void;
  searchAll?: (
    query: string,
    signal: AbortSignal,
  ) => Promise<EntitySummaryPage>;
  onOpenSaved?: (memory: MemorySummary) => void;
  onOpenDocument?: (id: string) => void;
}) {
  const id = useId();
  const [query, setQuery] = useState('');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  // Leaving the search closes its suggestions a moment later (a click on one lands first); coming back cancels it.
  const closing = useRef<number | undefined>(undefined);
  const reopen = () => {
    window.clearTimeout(closing.current);
    setOpen(true);
  };
  const [saved, setSaved] = useState<{
    query: string;
    items: EntitySummary[];
  } | null>(null);
  const needle = query.trim();
  const library = Boolean(searchAll && onOpenSaved);
  const documents = useDocumentMatches(needle.length >= 2 ? needle : '', scope);
  const what = knowledgeDocumentsReady
    ? 'Search memories and documents'
    : 'Search memories';
  useEffect(() => {
    if (!searchAll || !library || needle.length < 2) return;
    const abort = new AbortController();
    const timer = window.setTimeout(() => {
      searchAll(needle, abort.signal).then(
        (page) => {
          if (!abort.signal.aborted)
            setSaved({
              query: needle,
              items: page.availability === 'available' ? page.items : [],
            });
        },
        () => {
          if (!abort.signal.aborted) setSaved({ query: needle, items: [] });
        },
      );
    }, 250);
    return () => {
      abort.abort();
      window.clearTimeout(timer);
    };
  }, [library, needle, searchAll]);
  const searching = library && needle.length >= 2 && saved?.query !== needle;
  const matches = useMemo<SearchMatch[]>(() => {
    const lowered = needle.toLocaleLowerCase();
    if (!lowered) return [];
    const scored: { node: KnowledgeGraphNode; score: number }[] = [];
    for (const node of nodes) {
      if (!inProject(node, scope)) continue;
      const subject = node.subject.toLocaleLowerCase();
      const score = subject.startsWith(lowered)
        ? 0
        : subject.includes(lowered)
          ? 1
          : `${node.description} ${node.entity_type}`
                .toLocaleLowerCase()
                .includes(lowered)
            ? 2
            : -1;
      if (score >= 0) scored.push({ node, score });
    }
    const local = scored
      .sort(
        (left, right) =>
          left.score - right.score ||
          right.node.relation_count - left.node.relation_count,
      )
      .slice(0, 8)
      .map((item) => item.node);
    const found: SearchMatch[] = local.map((node) => ({ kind: 'node', node }));
    const named: SearchMatch[] = onOpenDocument
      ? documents
          .slice(0, 5)
          .map((document) => ({ kind: 'document', document }))
      : [];
    if (saved?.query !== needle) return [...found, ...named];
    // The library also matches aliases and tags, and memories not loaded.
    const shown = new Set(local.map((node) => node.id));
    const loaded = new Map(nodes.map((node) => [node.id, node]));
    for (const item of saved.items) {
      if (shown.has(item.id)) continue;
      const node = loaded.get(item.id);
      // A memory the map doesn't hold can't be placed in a scope.
      if (node ? !inProject(node, scope) : scope) continue;
      found.push(
        node ? { kind: 'node', node } : { kind: 'saved', memory: item },
      );
    }
    return [...found.slice(0, 10), ...named];
  }, [documents, needle, nodes, onOpenDocument, saved, scope]);
  const choose = (match: SearchMatch) => {
    if (match.kind === 'node') {
      onChoose(match.node);
      setQuery(match.node.subject);
    } else if (match.kind === 'document') {
      onOpenDocument?.(match.document.id);
      setQuery(match.document.name);
    } else {
      onOpenSaved?.(match.memory);
      setQuery(match.memory.subject);
    }
    setOpen(false);
  };
  const keyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      setOpen(true);
      const step = event.key === 'ArrowDown' ? 1 : -1;
      setActive((value) =>
        matches.length ? (value + step + matches.length) % matches.length : 0,
      );
    } else if (event.key === 'Enter') {
      event.preventDefault();
      const match = matches[active] ?? matches[0];
      if (match) choose(match);
    } else if (event.key === 'Escape') {
      if (open) {
        event.preventDefault();
        event.stopPropagation();
        setOpen(false);
      } else setQuery('');
    }
  };
  const expanded = open && matches.length > 0;
  return (
    <div className="knowledge-search">
      <Search size={14} aria-hidden className="knowledge-search-icon" />
      <input
        type="search"
        className="knowledge-search-input"
        role="combobox"
        aria-label={what}
        aria-autocomplete="list"
        aria-expanded={expanded}
        aria-controls={`${id}-results`}
        aria-activedescendant={expanded ? `${id}-option-${active}` : undefined}
        placeholder={what}
        value={query}
        maxLength={200}
        onChange={(event) => {
          setQuery(event.currentTarget.value);
          setActive(0);
          reopen();
        }}
        onFocus={reopen}
        onBlur={() => {
          closing.current = window.setTimeout(() => setOpen(false), 120);
        }}
        onKeyDown={keyDown}
      />
      {query && matches.length === 0 && open && (
        <p className="knowledge-search-empty" role="status">
          {searching ? (
            <>Searching every memory…</>
          ) : !library && onSearchAll && total ? (
            <>
              No match in the {nodes.length} shown.{' '}
              <button
                type="button"
                className="knowledge-caption-action"
                onMouseDown={(event) => event.preventDefault()}
                onClick={onSearchAll}
              >
                Search all {total} memories
              </button>
            </>
          ) : (
            <>No memory matches “{needle}”.</>
          )}
        </p>
      )}
      <ul
        id={`${id}-results`}
        role="listbox"
        aria-label={knowledgeDocumentsReady ? 'Matches' : 'Matching memories'}
        className="knowledge-search-results"
        hidden={!expanded}
      >
        {matches.map((match, index) => {
          if (match.kind === 'document')
            return (
              <li
                key={`document:${match.document.id}`}
                id={`${id}-option-${index}`}
                role="option"
                aria-selected={index === active}
                onMouseDown={(event) => event.preventDefault()}
                onMouseEnter={() => setActive(index)}
                onClick={() => choose(match)}
              >
                <FileText
                  size={12}
                  aria-hidden
                  className="knowledge-search-file"
                />
                <span className="knowledge-search-subject">
                  {match.document.name}
                </span>
                <span className="knowledge-search-meta">
                  {match.document.meta ?? 'Document'}
                </span>
              </li>
            );
          const memory = match.kind === 'node' ? match.node : match.memory;
          return (
            <li
              key={memory.id}
              id={`${id}-option-${index}`}
              role="option"
              aria-selected={index === active}
              onMouseDown={(event) => event.preventDefault()}
              onMouseEnter={() => setActive(index)}
              onClick={() => choose(match)}
            >
              <TypeDot type={memory.entity_type} />
              <span className="knowledge-search-subject">{memory.subject}</span>
              <span className="knowledge-search-meta">
                {humanizeToken(memory.entity_type)}
                {match.kind === 'node'
                  ? ` · ${match.node.relation_count}`
                  : ' · not in the map'}
              </span>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
