import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  BrushCleaning,
  FileText,
  History,
  Import,
  ListChecks,
  Moon,
  Network,
  Plus,
  RefreshCw,
  Rows3,
} from 'lucide-react';
import {
  Button,
  IconButton,
  Segmented,
  Toolbar,
  ToolbarSeparator,
  type SegmentedOption,
} from '../../ui/primitives';
import { relativeTime } from '../../ui/format';
import { usePhone } from '../../ui/on-your-computer';
import type { KnowledgeGraphHandle } from './KnowledgeGraphCanvas';
import type {
  KnowledgeDreamState,
  KnowledgeGraphNode,
  KnowledgeHomeProps,
  MemorySummary,
} from './KnowledgeHome';
import KnowledgeReview from './KnowledgeReview';
import KnowledgeActivity from './KnowledgeActivity';
import KnowledgeDocuments, {
  knowledgeDocumentsReady,
} from './KnowledgeDocuments';
import KnowledgeSearch from './KnowledgeSearch';
import MemoriesView, {
  BULK_LIMIT,
  MemoryFilters,
  availabilityCopy,
  useMemoryFilters,
} from './MemoriesView';
import MemoryPanel, { type MemoryDetailRecord } from './MemoryPanel';
import PhoneKnowledge from './PhoneKnowledge';

const NO_NAMES: Readonly<Record<string, string>> = {};

type KnowledgeView = 'graph' | 'list' | 'documents' | 'review' | 'activity';
const VIEWS: readonly string[] = ['graph', 'list', 'review', 'activity'];
/** The view the address names, if Knowledge offers it; else the graph. */
function asView(value: string): KnowledgeView {
  if (value === 'documents') return knowledgeDocumentsReady ? value : 'graph';
  return VIEWS.includes(value) ? (value as KnowledgeView) : 'graph';
}

function errorMessage(cause: unknown) {
  return cause instanceof Error
    ? cause.message
    : 'The memory detail could not be loaded.';
}

function dreamLabel(dream: KnowledgeDreamState) {
  if (!dream.available) return 'Dream unavailable';
  if (!dream.enabled) return 'Dream disabled';
  if (dream.state === 'reviewing') return 'Checking Dream Cycle…';
  if (dream.state === 'running') return 'Dreaming…';
  if (dream.state === 'error') return 'Retry Dream';
  if (dream.state === 'success') return 'Dream again';
  return 'Run Dream Cycle';
}

/**
 * Home › Knowledge: the stage, its toolbar and views (Graph, List, Review,
 * Activity, and Documents once it is built), and the selected memory.
 */
export default function KnowledgeShell(props: KnowledgeHomeProps) {
  const {
    snapshot,
    projectNames = NO_NAMES,
    initialProject = '',
    initialView = '',
    loading,
    error,
    reload,
    loadDetail,
    onEdit,
    onAdd,
    onImport,
    onDocuments,
    onReview,
    onDeleteMany,
    onLifecycle,
    listMemories,
    loadRecalls,
    loadChangeLog,
    showingAll = false,
    onShowAll,
    dream,
    dreamLastRun,
    onDream,
  } = props;
  // A phone lists memories to search, open, edit and delete (D12 A); the
  // graph, filters, import, clean-up and Dream Cycle stay on the computer.
  // The desktop's choices are kept for when the window widens again.
  const phone = usePhone();
  const [view, setView] = useState<KnowledgeView>(() => asView(initialView));
  useEffect(() => setView(asView(initialView)), [initialView]);
  // '' every memory, GENERAL general memory only, or one project's id.
  const [project, setProject] = useState(initialProject);
  useEffect(() => setProject(initialProject), [initialProject]);
  const [checked, setChecked] = useState<ReadonlySet<string>>(() => new Set());
  const [selectedId, setSelectedId] = useState<string | null>(null);
  // A memory opened from the library search or the review queue that the
  // loaded map does not include.
  const [outside, setOutside] = useState<MemorySummary | null>(null);
  const [details, setDetails] = useState<Record<string, MemoryDetailRecord>>(
    {},
  );
  const [announcement, setAnnouncement] = useState('');
  const [dreamError, setDreamError] = useState('');
  const [graphStatus, setGraphStatus] = useState<
    'loading' | 'ready' | 'failed'
  >('loading');
  const [stage, setStage] = useState<HTMLDivElement | null>(null);
  const requestTicket = useRef(0);
  const graphRef = useRef<KnowledgeGraphHandle>(null);
  const selectedRef = useRef<string | null>(null);
  const outsideRef = useRef<string | null>(null);
  const loadDetailRef = useRef(loadDetail);
  useEffect(() => {
    selectedRef.current = selectedId;
    outsideRef.current = outside?.id ?? null;
    loadDetailRef.current = loadDetail;
  });

  const readDetail = useCallback(async (id: string) => {
    const ticket = ++requestTicket.current;
    setDetails((current) => ({ ...current, [id]: { state: 'loading' } }));
    try {
      const value = await loadDetailRef.current(id);
      if (requestTicket.current !== ticket) return;
      setDetails((current) => ({
        ...current,
        [id]: { state: 'ready', value },
      }));
    } catch (cause) {
      if (requestTicket.current !== ticket) return;
      setDetails((current) => ({
        ...current,
        [id]: { state: 'error', error: errorMessage(cause) },
      }));
    }
  }, []);

  // A new snapshot drops loaded details. A selection that is still in the
  // graph (or was opened from outside it) stays open and is read again.
  // Ticks on memories that are gone are dropped.
  useEffect(() => {
    setDetails({});
    requestTicket.current += 1;
    const current = selectedRef.current;
    const kept =
      current &&
      (current === outsideRef.current ||
        snapshot?.nodes.some((node) => node.id === current))
        ? current
        : null;
    setSelectedId(kept);
    if (kept) void readDetail(kept);
    const present = new Set(snapshot?.nodes.map((node) => node.id));
    setChecked((value) => new Set([...value].filter((id) => present.has(id))));
  }, [readDetail, snapshot?.revision, snapshot?.nodes]);

  const allNodes = useMemo(() => snapshot?.nodes ?? [], [snapshot?.nodes]);
  const filters = useMemoryFilters(
    allNodes,
    project,
    setProject,
    setAnnouncement,
  );
  const selectedNode: KnowledgeGraphNode | null =
    allNodes.find((node) => node.id === selectedId) ??
    (outside && outside.id === selectedId
      ? {
          ...outside,
          revision: '',
          source: 'other',
          relation_count: 0,
          orphan: false,
          is_user: false,
          status: 'active',
          tier: 'semantic',
        }
      : null);
  const views: SegmentedOption<KnowledgeView>[] = [
    { value: 'graph', label: 'Graph', icon: <Network size={14} aria-hidden /> },
    { value: 'list', label: 'List', icon: <Rows3 size={14} aria-hidden /> },
  ];
  if (knowledgeDocumentsReady)
    views.push({
      value: 'documents',
      label: 'Documents',
      icon: <FileText size={14} aria-hidden />,
    });
  if (listMemories && onLifecycle)
    views.push({
      value: 'review',
      label: 'Review',
      icon: <ListChecks size={14} aria-hidden />,
    });
  if (loadRecalls || loadChangeLog)
    views.push({
      value: 'activity',
      label: 'Activity',
      icon: <History size={14} aria-hidden />,
    });
  // Graph and List browse the loaded map; Review and Activity read the library.
  const browsing = view === 'graph' || view === 'list';
  const checkable = view === 'list' && Boolean(onDeleteMany);
  const searchAll = useMemo(
    () =>
      listMemories &&
      ((query: string, signal: AbortSignal) =>
        listMemories({ query }, undefined, signal)),
    [listMemories],
  );
  const loadReview = useMemo(
    () =>
      listMemories &&
      ((cursor?: string, signal?: AbortSignal) =>
        listMemories({ status: 'needs_review' }, cursor, signal)),
    [listMemories],
  );

  async function select(id: string | null, force = false) {
    setSelectedId(id);
    if (!id) return;
    if (!force && details[id]?.state === 'ready') return;
    await readDetail(id);
  }

  function focusMemory(id: string) {
    const node = allNodes.find((item) => item.id === id);
    if (!node) return;
    if (!filters.visibleIds.has(id)) filters.clearFilters();
    void select(id);
    setAnnouncement(`${node.subject} and its connections are highlighted.`);
    // Wait a frame so newly shown memories are placed before the camera moves.
    requestAnimationFrame(() => graphRef.current?.focus(id));
  }

  /** Open any saved memory: in the map when it is loaded, else on its own. */
  function openMemory(memory: MemorySummary) {
    if (allNodes.some((node) => node.id === memory.id)) {
      focusMemory(memory.id);
      return;
    }
    setOutside(memory);
    void select(memory.id);
  }

  function toggleChecked(id: string) {
    setChecked((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else if (next.size < BULK_LIMIT) next.add(id);
      return next;
    });
  }

  function deleteChecked() {
    if (!onDeleteMany) return;
    const memories = allNodes
      .filter((node) => checked.has(node.id))
      .map((node) => ({ id: node.id, subject: node.subject }));
    void onDeleteMany(memories).then((deleted) => {
      if (deleted) setChecked(new Set());
    });
  }

  async function runDream() {
    setDreamError('');
    try {
      await onDream();
    } catch (cause) {
      setDreamError(errorMessage(cause));
    }
  }

  const dreamDisabled =
    !dream.available ||
    !dream.enabled ||
    dream.state === 'reviewing' ||
    dream.state === 'running';
  const dreamTone =
    dream.state === 'running' || dream.state === 'reviewing'
      ? 'accent'
      : dream.state === 'error'
        ? 'danger'
        : dream.state === 'success'
          ? 'success'
          : !dream.available || !dream.enabled
            ? 'neutral'
            : 'idle';
  const hasGraph =
    snapshot?.availability === 'available' && snapshot.total_entities > 0;
  // Documents need no memories: what the map says of itself stays off them.
  const aboutMemories = view !== 'documents';

  // Settings' links to the documents land here on a phone too (C1), until
  // the phone's Knowledge screen offers them itself (E2).
  if (phone && view === 'documents')
    return (
      <div className="knowledge-phone-documents">
        <KnowledgeDocuments scope={project} projectNames={projectNames} />
      </div>
    );
  if (phone)
    return (
      <PhoneKnowledge
        {...props}
        projectNames={projectNames}
        project={project}
        onProjectChange={setProject}
      />
    );

  const controls = (
    <>
      {snapshot && (
        <Toolbar
          floating
          placement="top-left"
          label="Knowledge controls"
          className="knowledge-controls"
        >
          {!hasGraph && !aboutMemories && (
            <>
              <Segmented
                label="Knowledge view"
                size="sm"
                value={view}
                onChange={setView}
                options={views.filter((item) =>
                  ['graph', 'documents'].includes(item.value),
                )}
              />
              <ToolbarSeparator />
            </>
          )}
          {hasGraph && (
            <>
              <KnowledgeSearch
                nodes={allNodes}
                onChoose={(node) => focusMemory(node.id)}
                total={snapshot.total_entities}
                onSearchAll={
                  snapshot.truncated && !showingAll ? onShowAll : undefined
                }
                searchAll={searchAll}
                onOpenSaved={openMemory}
              />
              <ToolbarSeparator />
              <Segmented
                label="Knowledge view"
                size="sm"
                value={view}
                onChange={setView}
                options={views}
              />
              <ToolbarSeparator />
              <MemoryFilters
                filters={filters}
                nodes={allNodes}
                sources={snapshot.sources}
                projectNames={projectNames}
              />
            </>
          )}
          {onAdd && (
            <IconButton size="sm" label="Add memory" onClick={onAdd}>
              <Plus size={15} aria-hidden />
            </IconButton>
          )}
          {onImport && (
            <IconButton size="sm" label="Import memories" onClick={onImport}>
              <Import size={15} aria-hidden />
            </IconButton>
          )}
          {onDocuments && (
            <IconButton
              size="sm"
              label="Documents"
              hint="Documents: files Row-Bot can search and learn from"
              onClick={onDocuments}
            >
              <FileText size={15} aria-hidden />
            </IconButton>
          )}
          {onReview && (
            <IconButton size="sm" label="Review memory" onClick={onReview}>
              <BrushCleaning size={15} aria-hidden />
            </IconButton>
          )}
          <IconButton
            size="sm"
            label={dreamLabel(dream)}
            disabled={dreamDisabled}
            className="knowledge-dream-action"
            data-state={dreamTone}
            aria-describedby="knowledge-dream-last"
            onClick={() => void runDream()}
          >
            <Moon size={15} aria-hidden />
            <span className="knowledge-dream-dot" aria-hidden />
          </IconButton>
          <span id="knowledge-dream-last" className="visually-hidden">
            {!dream.available
              ? 'Dream Cycle is unavailable.'
              : !dream.enabled
                ? 'Dream Cycle is off in Settings.'
                : dreamLastRun
                  ? `Dream Cycle last ran ${relativeTime(dreamLastRun)}.`
                  : 'Dream Cycle has not run yet.'}
          </span>
          <IconButton
            size="sm"
            label="Refresh knowledge"
            disabled={loading}
            onClick={reload}
          >
            <RefreshCw size={15} aria-hidden />
          </IconButton>
        </Toolbar>
      )}
      {(dream.message || dreamError) && (
        <p
          className="knowledge-dream-status"
          data-tone={
            dream.state === 'error' || dreamError
              ? 'danger'
              : dream.state === 'success'
                ? 'success'
                : 'accent'
          }
          role={dream.state === 'error' || dreamError ? 'alert' : 'status'}
        >
          {dreamError || dream.message}
        </p>
      )}
    </>
  );

  return (
    <section
      className="knowledge-home"
      aria-labelledby="knowledge-home-title"
      data-view={view}
    >
      <h2 id="knowledge-home-title" className="visually-hidden">
        Knowledge
      </h2>
      <div className="knowledge-stage" ref={setStage}>
        {aboutMemories && error && (
          <div className="knowledge-stage-message" role="alert">
            <strong>Knowledge could not be refreshed</strong>
            <p>{error}</p>
            <Button className="small" onClick={reload}>
              Try again
            </Button>
          </div>
        )}
        {aboutMemories && loading && !snapshot && !error && (
          <p className="knowledge-stage-message" role="status">
            Loading knowledge graph…
          </p>
        )}
        {aboutMemories && snapshot && snapshot.availability !== 'available' && (
          <div className="knowledge-stage-message">
            <strong>Knowledge unavailable</strong>
            <p>{availabilityCopy(snapshot.availability)}</p>
            <Button className="small" onClick={reload}>
              Try again
            </Button>
          </div>
        )}
        {aboutMemories &&
          snapshot?.availability === 'available' &&
          snapshot.total_entities === 0 && (
            <div className="knowledge-stage-message">
              <Network size={22} aria-hidden />
              <strong>Your memory map is empty</strong>
              <p>
                Memories and their connections appear here as Row-Bot learns
                about you.
              </p>
              {(onAdd || onImport || onDocuments) && (
                <span
                  style={{
                    display: 'flex',
                    flexWrap: 'wrap',
                    justifyContent: 'center',
                    gap: 8,
                  }}
                >
                  {onAdd && (
                    <Button className="small" onClick={onAdd}>
                      Add memory
                    </Button>
                  )}
                  {onImport && (
                    <Button className="small" onClick={onImport}>
                      Import memories
                    </Button>
                  )}
                  {onDocuments && (
                    <Button className="small" onClick={onDocuments}>
                      Add documents
                    </Button>
                  )}
                </span>
              )}
            </div>
          )}
        {hasGraph && view === 'review' && loadReview && onLifecycle && (
          <div className="knowledge-view-frame">
            <KnowledgeReview
              load={loadReview}
              loadRevision={async (id) => (await loadDetail(id)).revision ?? ''}
              refreshKey={snapshot.revision}
              onOpen={openMemory}
              onEdit={onEdit}
              onLifecycle={onLifecycle}
            />
          </div>
        )}
        {hasGraph && view === 'activity' && (
          <div className="knowledge-view-frame">
            <KnowledgeActivity
              loadChanges={loadChangeLog}
              loadRecalls={loadRecalls}
              refreshKey={snapshot.revision}
            />
          </div>
        )}
        {view === 'documents' && (
          <div className="knowledge-view-frame">
            <KnowledgeDocuments scope={project} projectNames={projectNames} />
          </div>
        )}
        {hasGraph && browsing ? (
          <MemoriesView
            snapshot={snapshot}
            view={view}
            filters={filters}
            projectNames={projectNames}
            selectedId={selectedId}
            onSelect={(id) => void select(id)}
            graphRef={graphRef}
            graphStatus={graphStatus}
            onGraphStatus={setGraphStatus}
            checked={checked}
            onCheck={checkable ? toggleChecked : undefined}
            onDeleteChecked={deleteChecked}
            onClearChecked={() => setChecked(new Set())}
            onOpenReview={
              views.some((item) => item.value === 'review')
                ? () => setView('review')
                : undefined
            }
            showingAll={showingAll}
            onShowAll={onShowAll}
            announce={setAnnouncement}
            controls={controls}
          />
        ) : (
          controls
        )}
        <p className="visually-hidden" aria-live="polite">
          {announcement}
        </p>
        {stage && (
          <MemoryPanel
            services={props}
            container={stage}
            memory={selectedNode}
            detail={selectedId ? details[selectedId] : undefined}
            onClose={() => setSelectedId(null)}
            onOpenMemory={openMemory}
            onReload={readDetail}
          />
        )}
      </div>
    </section>
  );
}
