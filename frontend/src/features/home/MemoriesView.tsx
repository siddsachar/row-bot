import { useEffect, useMemo, useState, type RefObject } from 'react';
import * as Popover from '@radix-ui/react-popover';
import {
  ListFilter,
  Maximize2,
  Trash2,
  X,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import {
  Button,
  IconButton,
  Select,
  Toggle,
  Toolbar,
  ToolbarSeparator,
} from '../../ui/primitives';
import { humanizeToken } from '../../ui/format';
import KnowledgeGraphCanvas, {
  type KnowledgeGraphHandle,
} from './KnowledgeGraphCanvas';
import KnowledgeList, { sourceWords } from './KnowledgeList';
import type {
  KnowledgeGraphNode,
  KnowledgeGraphSnapshot,
  KnowledgeStatus,
  KnowledgeTier,
} from './KnowledgeHome';
import { typeSlot } from './knowledge-palette';
import { plural } from './home-format';

/** Recall tiers from memory_policy.py, in words people use (B8). */
const MEMORY_TIERS: Record<string, string> = {
  core: 'Core · always recalled',
  semantic: 'Long-term knowledge',
  episodic: 'From a conversation',
  resource: 'From a document or media',
};

export function memoryTierLabel(tier: string) {
  return MEMORY_TIERS[tier.trim().toLowerCase()] ?? humanizeToken(tier);
}

const STATUSES: KnowledgeStatus[] = [
  'active',
  'needs_review',
  'superseded',
  'archived',
];
/** Most memories bulk actions take at once (the reviewed command's limit). */
export const BULK_LIMIT = 100;
/** The project filter's value for memories learned outside any project. */
export const GENERAL = 'general';

type SourceFilter =
  '' | 'manual' | 'extraction' | 'document' | 'wiki' | 'import' | 'other';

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

/** What a scope says when it leaves memories out because where they belong can't be read, or ''. */
export function leftOutWords(
  nodes: readonly KnowledgeGraphNode[],
  project: string,
) {
  const count = project
    ? nodes.filter((node) => node.project_ids === null).length
    : 0;
  return count
    ? `${plural(count, 'memory', 'memories')} left out: Row-Bot can’t read which projects ${count === 1 ? 'it belongs' : 'they belong'} to right now.`
    : '';
}

/** The words for a project scope: "general memory", "learned in Alpha". */
export function scopeWords(
  project: string,
  projectNames: Readonly<Record<string, string>>,
) {
  return project === GENERAL
    ? 'general memory'
    : `learned in ${projectNames[project] ?? 'this project'}`;
}

/** What Export memories will hold, said in the menu before it is chosen. */
export function exportWords(
  project: string,
  projectNames: Readonly<Record<string, string>>,
) {
  if (!project) return 'Markdown files, one per memory';
  const words = scopeWords(project, projectNames);
  return `Only ${project === GENERAL ? '' : 'memories '}${words}`;
}

/** What a scope with no memories says, on a computer and a phone. */
export function nothingInScope(
  project: string,
  projectNames: Readonly<Record<string, string>>,
) {
  return project === GENERAL
    ? 'No general memories yet.'
    : `Nothing learned in ${projectNames[project] ?? 'this project'} yet.`;
}

/**
 * The scopes Knowledge offers, the same on a computer and a phone:
 * everything, general memory, and every project, with how many of the loaded
 * memories it taught. A deleted project's memories are general once its Undo
 * ends, so every id here has a name unless the list is still loading.
 */
export function useProjectChoices(
  nodes: readonly KnowledgeGraphNode[],
  project: string,
  projectNames: Readonly<Record<string, string>>,
) {
  return useMemo(() => {
    const counts = new Map<string, number>();
    for (const node of nodes)
      for (const id of node.project_ids ?? [])
        counts.set(id, (counts.get(id) ?? 0) + 1);
    const ids = new Set([...Object.keys(projectNames), ...counts.keys()]);
    if (project && project !== GENERAL) ids.add(project);
    const choices = [
      { value: '', name: 'Everything', label: 'Everything' },
      {
        value: GENERAL,
        name: 'General, no project',
        label: 'General, no project',
      },
      ...[...ids]
        .map((id) => {
          const name =
            projectNames[id] ?? (id === project ? 'This project' : 'A project');
          const count = counts.get(id);
          return {
            value: id,
            name,
            label: count
              ? `${name} · ${plural(count, 'memory', 'memories')}`
              : name,
          };
        })
        .sort((left, right) => left.name.localeCompare(right.name)),
    ];
    return {
      /** Without projects there is nothing to choose between. */
      offered: ids.size > 0 || Boolean(project),
      choices,
      /** The chosen scope's name, without its count. */
      current:
        choices.find((choice) => choice.value === project)?.name ??
        'Everything',
    };
  }, [nodes, project, projectNames]);
}

export function availabilityCopy(
  availability: KnowledgeGraphSnapshot['availability'],
) {
  if (availability === 'missing')
    return 'The knowledge graph has not been created yet.';
  if (availability === 'corrupt')
    return 'The knowledge graph could not be read safely.';
  return 'The knowledge graph is unavailable in this client context.';
}

export function TypeDot({ type }: { type: string }) {
  return (
    <span
      className="knowledge-type-dot"
      data-slot={typeSlot(type)}
      aria-hidden
    />
  );
}

/**
 * Which memories the map and the list show. The scope is the shell's (it
 * scopes documents and the search too); the filters are the memories view's.
 */
export function useMemoryFilters(
  nodes: readonly KnowledgeGraphNode[],
  project: string,
  announce: (words: string) => void,
) {
  const [hiddenTypes, setHiddenTypes] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const [source, setSource] = useState<SourceFilter>('');
  const [status, setStatus] = useState<'' | KnowledgeStatus>('');
  const [tier, setTier] = useState<'' | KnowledgeTier>('');
  const [showUserHub, setShowUserHub] = useState(true);
  const [hideOrphans, setHideOrphans] = useState(false);
  const loadedCounts = useMemo(() => {
    const statuses = new Map<string, number>();
    const tiers = new Map<string, number>();
    for (const node of nodes) {
      statuses.set(node.status, (statuses.get(node.status) ?? 0) + 1);
      tiers.set(node.tier, (tiers.get(node.tier) ?? 0) + 1);
    }
    return { statuses, tiers };
  }, [nodes]);
  // Every filter but the types, which the legend itself shows and hides: the
  // legend counts these, so its numbers match what the other filters show.
  const filteredButTypes = useMemo(
    () =>
      nodes.filter((node) => {
        if (!showUserHub && node.is_user) return false;
        if (hideOrphans && node.orphan) return false;
        if (source && node.source !== source) return false;
        if (status && node.status !== status) return false;
        if (tier && node.tier !== tier) return false;
        if (!inProject(node, project)) return false;
        return true;
      }),
    [nodes, hideOrphans, project, showUserHub, source, status, tier],
  );
  const visibleNodes = useMemo(
    () => filteredButTypes.filter((node) => !hiddenTypes.has(node.entity_type)),
    [filteredButTypes, hiddenTypes],
  );
  const typeCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const node of filteredButTypes)
      counts.set(node.entity_type, (counts.get(node.entity_type) ?? 0) + 1);
    // A hidden type stays listed, so it can be shown again.
    for (const type of hiddenTypes) if (!counts.has(type)) counts.set(type, 0);
    return [...counts].sort(
      (left, right) =>
        (typeSlot(left[0]) || 99) - (typeSlot(right[0]) || 99) ||
        right[1] - left[1] ||
        left[0].localeCompare(right[0]),
    );
  }, [filteredButTypes, hiddenTypes]);
  const visibleIds = useMemo(
    () => new Set(visibleNodes.map((node) => node.id)),
    [visibleNodes],
  );
  const active =
    Number(hiddenTypes.size > 0) +
    Number(Boolean(source)) +
    Number(Boolean(status)) +
    Number(Boolean(tier)) +
    Number(!showUserHub) +
    Number(hideOrphans);
  const filtered = active > 0;

  function clearFilters() {
    setHiddenTypes(new Set());
    setSource('');
    setStatus('');
    setTier('');
    setShowUserHub(true);
    setHideOrphans(false);
    announce('All memories and connections are shown.');
  }

  function toggleType(type: string) {
    setHiddenTypes((current) => {
      const next = new Set(current);
      if (next.has(type)) next.delete(type);
      else next.add(type);
      return next;
    });
  }

  return {
    project,
    active,
    hiddenTypes,
    toggleType,
    showAllTypes: () => setHiddenTypes(new Set()),
    source,
    setSource,
    status,
    setStatus,
    tier,
    setTier,
    showUserHub,
    setShowUserHub,
    hideOrphans,
    setHideOrphans,
    loadedCounts,
    visibleNodes,
    visibleIds,
    typeCounts,
    filtered,
    clearFilters,
  };
}

export type MemoryFilterState = ReturnType<typeof useMemoryFilters>;

/** Narrower than this, the list needs the room the type legend takes. */
const LEGEND_ROOM = 900;

/** Whether the stage is too narrow for the list and the type legend. */
export function useNarrowStage(stage: HTMLElement | null) {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    if (!stage || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => {
      const width = entry?.contentRect.width ?? 0;
      if (width > 0) setNarrow(width < LEGEND_ROOM);
    });
    observer.observe(stage);
    return () => observer.disconnect();
  }, [stage]);
  return narrow;
}

/** One switch per type with its count: the legend's, and the narrow list's. */
function TypeSwitches({ filters }: { filters: MemoryFilterState }) {
  const { typeCounts, hiddenTypes } = filters;
  return (
    <>
      {typeCounts.map(([type, count]) => {
        const shown = !hiddenTypes.has(type);
        return (
          <button
            key={type}
            type="button"
            className="knowledge-legend-item"
            aria-pressed={shown}
            aria-label={`${humanizeToken(type)}, ${plural(count, 'memory', 'memories')}`}
            title={shown ? 'Hide this type' : 'Show this type'}
            onClick={() => filters.toggleType(type)}
          >
            <TypeDot type={type} />
            <span className="knowledge-legend-name">{humanizeToken(type)}</span>
            <span className="knowledge-legend-count">{count}</span>
          </button>
        );
      })}
      {hiddenTypes.size > 0 && (
        <button
          type="button"
          className="knowledge-legend-reset"
          onClick={filters.showAllTypes}
        >
          Show all types
        </button>
      )}
    </>
  );
}

/** The Filters button and its popover: you, orphans, source, status, type. */
export function MemoryFilters({
  filters,
  sources,
  types = false,
}: {
  filters: MemoryFilterState;
  sources: readonly string[];
  /** Show and hide types here, where the legend has no room. */
  types?: boolean;
}) {
  const { filtered, loadedCounts, active } = filters;
  return (
    <Popover.Root>
      <Popover.Trigger asChild>
        <Button
          variant="ghost"
          className="small knowledge-filter-trigger"
          aria-label="Filters"
          aria-pressed={filtered}
          aria-description={
            filtered ? plural(active, 'filter on', 'filters on') : undefined
          }
        >
          <ListFilter size={15} aria-hidden />
          Filters
          {filtered && (
            <span className="knowledge-filter-count" aria-hidden>
              {active}
            </span>
          )}
        </Button>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          className="popover knowledge-filter-popover"
          aria-label="Memory filters"
          align="start"
          sideOffset={8}
          collisionPadding={12}
        >
          <label className="knowledge-filter-row">
            <span>Show you</span>
            <Toggle
              label="User hub"
              checked={filters.showUserHub}
              onChange={(event) =>
                filters.setShowUserHub(event.currentTarget.checked)
              }
            />
          </label>
          <label className="knowledge-filter-row">
            <span>Hide unconnected memories</span>
            <Toggle
              label="Hide orphans"
              checked={filters.hideOrphans}
              onChange={(event) =>
                filters.setHideOrphans(event.currentTarget.checked)
              }
            />
          </label>
          <label className="knowledge-filter-row">
            <span>Source</span>
            <Select
              aria-label="Source"
              value={filters.source}
              onChange={(event) =>
                filters.setSource(event.currentTarget.value as SourceFilter)
              }
            >
              <option value="">All sources</option>
              {sources.map((item) => (
                <option key={item} value={item}>
                  {sourceWords(item)}
                </option>
              ))}
            </Select>
          </label>
          <label className="knowledge-filter-row">
            <span>Status</span>
            <Select
              aria-label="Status"
              value={filters.status}
              onChange={(event) =>
                filters.setStatus(
                  event.currentTarget.value as '' | KnowledgeStatus,
                )
              }
            >
              <option value="">All statuses</option>
              {STATUSES.map((item) => (
                <option key={item} value={item}>
                  {`${humanizeToken(item)} · ${(loadedCounts.statuses.get(item) ?? 0).toLocaleString()}`}
                </option>
              ))}
            </Select>
          </label>
          <label className="knowledge-filter-row">
            <span>Kept as</span>
            <Select
              aria-label="Kept as"
              value={filters.tier}
              onChange={(event) =>
                filters.setTier(event.currentTarget.value as '' | KnowledgeTier)
              }
            >
              <option value="">Any</option>
              {Object.entries(MEMORY_TIERS).map(([item, words]) => (
                <option key={item} value={item}>
                  {`${words} · ${(loadedCounts.tiers.get(item) ?? 0).toLocaleString()}`}
                </option>
              ))}
            </Select>
          </label>
          {types && filters.typeCounts.length > 0 && (
            <div
              className="knowledge-filter-types"
              role="group"
              aria-label="Memory types"
            >
              <span className="knowledge-filter-types-title" aria-hidden>
                Type
              </span>
              <TypeSwitches filters={filters} />
            </div>
          )}
          {filtered && (
            <Button className="small" onClick={filters.clearFilters}>
              Show everything
            </Button>
          )}
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

/**
 * Memories: the graph (or, without WebGL, the list) and the list, with the
 * type legend, the graph's navigation, the ticked memories' actions and the
 * counts underneath.
 */
export default function MemoriesView({
  snapshot,
  view,
  filters,
  projectNames,
  selectedId,
  onSelect,
  graphRef,
  graphStatus,
  onGraphStatus,
  checked,
  onCheck,
  onDeleteChecked,
  onClearChecked,
  onOpenReview,
  showingAll,
  onShowAll,
  announce,
  scopedOut,
  onShowEverything,
  typesInFilters = false,
}: {
  snapshot: KnowledgeGraphSnapshot;
  view: 'graph' | 'list';
  filters: MemoryFilterState;
  projectNames: Readonly<Record<string, string>>;
  selectedId: string | null;
  onSelect: (id: string | null) => void;
  graphRef: RefObject<KnowledgeGraphHandle | null>;
  graphStatus: 'loading' | 'ready' | 'failed';
  onGraphStatus: (status: 'loading' | 'ready' | 'failed') => void;
  /** Ticked memories, when the list can delete several at once. */
  checked: ReadonlySet<string>;
  onCheck?: (id: string) => void;
  onDeleteChecked: () => void;
  onClearChecked: () => void;
  /** Open Review from the "need review" count. */
  onOpenReview?: () => void;
  showingAll: boolean;
  onShowAll?: () => void;
  announce: (words: string) => void;
  /** Nothing is filtered, but nothing in the scope either. */
  scopedOut: boolean;
  /** Leave the scope: show every memory. */
  onShowEverything: () => void;
  /** The list needs the legend's room; Filters shows and hides types instead. */
  typesInFilters?: boolean;
}) {
  const { visibleNodes, visibleIds, typeCounts, filtered } = filters;
  const { project } = filters;
  const allNodes = snapshot.nodes;
  const allEdges = snapshot.edges;
  const visibleLinks = useMemo(
    () =>
      allEdges.filter(
        (edge) =>
          visibleIds.has(edge.source_id) && visibleIds.has(edge.target_id),
      ).length,
    [allEdges, visibleIds],
  );
  const checkable = Boolean(onCheck);
  const needsReview = snapshot.status_counts?.needs_review ?? 0;
  return (
    <>
      {view === 'graph' && graphStatus !== 'failed' ? (
        <KnowledgeGraphCanvas
          ref={graphRef}
          nodes={allNodes}
          edges={allEdges}
          visible={visibleIds}
          selectedId={selectedId}
          onSelect={onSelect}
          onStatus={onGraphStatus}
        />
      ) : (
        <div className="knowledge-list-frame">
          {view === 'graph' && (
            <p className="knowledge-list-note" role="status">
              The interactive graph needs WebGL, which is unavailable here.
              Every memory is listed instead.
            </p>
          )}
          <KnowledgeList
            nodes={visibleNodes}
            selectedId={selectedId}
            onSelect={onSelect}
            checked={checkable ? checked : undefined}
            onCheck={onCheck}
            checkFull={checked.size >= BULK_LIMIT}
          />
        </div>
      )}
      {visibleNodes.length === 0 &&
        (scopedOut ? (
          <div className="knowledge-stage-message">
            <strong>
              {leftOutWords(allNodes, project) ||
                nothingInScope(project, projectNames)}
            </strong>
            <Button className="small" onClick={onShowEverything}>
              Show all
            </Button>
          </div>
        ) : (
          <div className="knowledge-stage-message">
            <strong>No memories match these filters</strong>
            <Button className="small" onClick={filters.clearFilters}>
              Show everything
            </Button>
          </div>
        ))}
      {typeCounts.length > 0 && !typesInFilters && (
        <div
          className="knowledge-legend"
          role="group"
          aria-label="Memory types"
        >
          <TypeSwitches filters={filters} />
        </div>
      )}
      {view === 'graph' && graphStatus === 'ready' && (
        <Toolbar
          floating
          placement="bottom-right"
          orientation="vertical"
          label="Graph navigation"
          className="knowledge-navigation"
        >
          <IconButton
            size="sm"
            label="Zoom in"
            onClick={() => graphRef.current?.zoom(0.25)}
          >
            <ZoomIn size={15} aria-hidden />
          </IconButton>
          <IconButton
            size="sm"
            label="Zoom out"
            onClick={() => graphRef.current?.zoom(-0.2)}
          >
            <ZoomOut size={15} aria-hidden />
          </IconButton>
          <IconButton
            size="sm"
            label="Fit"
            className="knowledge-graph-fit"
            onClick={() => {
              graphRef.current?.fit();
              announce(
                `Graph fitted to ${plural(visibleNodes.length, 'memory', 'memories')}.`,
              );
            }}
          >
            <Maximize2 size={14} aria-hidden />
          </IconButton>
        </Toolbar>
      )}
      {checkable && checked.size > 0 && (
        <Toolbar
          floating
          placement="bottom-left"
          label="Selected memories"
          className="knowledge-selection"
        >
          <span className="knowledge-selection-count" aria-live="polite">
            {checked.size.toLocaleString()} selected
            {checked.size >= BULK_LIMIT ? ` · ${BULK_LIMIT} at most` : ''}
          </span>
          <ToolbarSeparator />
          <IconButton
            size="sm"
            label="Delete selected memories"
            variant="danger"
            onClick={onDeleteChecked}
          >
            <Trash2 size={15} aria-hidden />
          </IconButton>
          <IconButton
            size="sm"
            label="Clear selection"
            onClick={onClearChecked}
          >
            <X size={15} aria-hidden />
          </IconButton>
        </Toolbar>
      )}
      {!(checkable && checked.size > 0) && (
        <p className="knowledge-caption" aria-label="Knowledge statistics">
          <span>{plural(snapshot.total_entities, 'memory', 'memories')}</span>
          <span aria-hidden>·</span>
          <span>{plural(snapshot.total_relations, 'link')}</span>
          {needsReview > 0 && onOpenReview && (
            <>
              <span aria-hidden>·</span>
              <button
                type="button"
                className="knowledge-caption-action"
                onClick={onOpenReview}
              >
                {plural(needsReview, 'needs review', 'need review')}
              </button>
            </>
          )}
          {(snapshot.truncated || filtered || project) && (
            <>
              <span aria-hidden>·</span>
              <span>
                showing {visibleNodes.length.toLocaleString()}
                {filtered || project
                  ? ` of ${allNodes.length.toLocaleString()}`
                  : ''}
                {project ? `, ${scopeWords(project, projectNames)}` : ''}
              </span>
            </>
          )}
          {visibleNodes.length > 0 && leftOutWords(allNodes, project) && (
            <>
              <span aria-hidden>·</span>
              <span>{leftOutWords(allNodes, project)}</span>
            </>
          )}
          {snapshot.truncated && !showingAll && onShowAll && (
            <button
              type="button"
              className="knowledge-caption-action"
              aria-label="Show all memories"
              onClick={onShowAll}
            >
              Show all
            </button>
          )}
          {filtered && (
            <button
              type="button"
              className="knowledge-caption-action"
              onClick={filters.clearFilters}
            >
              Clear filters
            </button>
          )}
          {view === 'graph' && visibleLinks !== allEdges.length && (
            <span className="visually-hidden">
              {plural(visibleLinks, 'link')} visible.
            </span>
          )}
        </p>
      )}
    </>
  );
}
