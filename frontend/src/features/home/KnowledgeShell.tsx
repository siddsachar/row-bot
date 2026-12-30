import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';
import {
  Download,
  FileText,
  History,
  Import,
  ListChecks,
  MoreHorizontal,
  Network,
  Pencil,
  Plus,
  RefreshCw,
  Rows3,
  Settings,
  Sparkles,
} from 'lucide-react';
import {
  Button,
  Menu,
  Segmented,
  Select,
  type MenuAction,
  type SegmentedOption,
} from '../../ui/primitives';
import { usePhone } from '../../ui/on-your-computer';
import type { KnowledgeGraphHandle } from './KnowledgeGraphCanvas';
import type {
  KnowledgeGraphNode,
  KnowledgeHomeProps,
  KnowledgeView,
  MemorySummary,
} from './KnowledgeHome';
import KnowledgeReview from './KnowledgeReview';
import KnowledgeActivity from './KnowledgeActivity';
import { dreamSays } from './activity-words';
import KnowledgeDocuments, {
  KnowledgeDocumentsReview,
  knowledgeDocumentsReady,
} from './KnowledgeDocuments';
import KnowledgeSearch from './KnowledgeSearch';
import MemoriesView, {
  BULK_LIMIT,
  MemoryFilters,
  availabilityCopy,
  exportWords,
  inProject,
  useMemoryFilters,
  useNarrowStage,
  useProjectChoices,
} from './MemoriesView';
import { scopeTotals } from './knowledge-scope';
import MemoryPanel, { type MemoryDetailRecord } from './MemoryPanel';
import { useLinkedMemory } from './linked-memory';
import PhoneKnowledge from './PhoneKnowledge';
import { plural } from './home-format';

const NO_NAMES: Readonly<Record<string, string>> = {};
const NO_COUNTS: Readonly<Record<string, number>> = {};

const VIEWS: readonly KnowledgeView[] = [
  'graph',
  'list',
  'documents',
  'review',
  'activity',
];
/** The last view chosen on the desktop, opened next time (owner, 24 Dec). */
const VIEW_KEY = 'row-bot.knowledge-view.v1';

function storedView(): KnowledgeView | null {
  try {
    const value = localStorage.getItem(VIEW_KEY);
    return VIEWS.find((item) => item === value) ?? null;
  } catch {
    return null;
  }
}

function errorMessage(cause: unknown) {
  return cause instanceof Error
    ? cause.message
    : 'The memory detail could not be loaded.';
}

/**
 * The Scope picker: everything, general memory (no project), or one
 * project. It scopes the search, the memories and the documents.
 */
function ScopePicker({
  value,
  onChange,
  counts,
  projectNames,
}: {
  value: string;
  onChange: (value: string) => void;
  counts: Readonly<Record<string, number>>;
  projectNames: Readonly<Record<string, string>>;
}) {
  const { offered, choices } = useProjectChoices(counts, value, projectNames);
  // Without projects there is nothing to scope to.
  if (!offered) return null;
  return (
    <label className="knowledge-scope">
      <span>Scope</span>
      <Select
        aria-label="Scope"
        value={value}
        onChange={(event) => onChange(event.currentTarget.value)}
      >
        {choices.map((choice) => (
          <option key={choice.value} value={choice.value}>
            {choice.label}
          </option>
        ))}
      </Select>
    </label>
  );
}

/** Where the clean-up shows in this layout's Review: its host moves here. */
function CleanUpSlot({ host }: { host: HTMLElement }) {
  const place = useCallback(
    (slot: HTMLDivElement | null) => slot?.append(host),
    [host],
  );
  return <div ref={place} className="knowledge-clean-up" />;
}

/**
 * Home › Knowledge: one header (scope, search, + Add, ⋯ and the search
 * status) over the views: Memories (graph or list), Documents, Review and
 * Activity; and the selected memory.
 */
export default function KnowledgeShell(props: KnowledgeHomeProps) {
  const {
    snapshot,
    projectNames = NO_NAMES,
    initialProject = '',
    onScopeChange,
    initialView,
    initialDocument,
    onDocument,
    loading,
    error,
    reload,
    loadDetail,
    onEdit,
    onAdd,
    onImport,
    onDocuments,
    onDeleteMany,
    onLifecycle,
    listMemories,
    loadRecalls,
    loadChangeLog,
    showingAll = false,
    onShowAll,
    dream,
    dreamLastRun,
    dreamRuns,
    onDream,
    cleanUp,
    cleanUpWaiting,
    searchStatus,
    onExportMemories,
    onMemorySettings,
    onSearchSettings,
  } = props;
  const phone = usePhone();
  const [view, setViewState] = useState<KnowledgeView>(() => {
    if (initialView) return initialView;
    const stored = storedView();
    // A phone opens on Memories, whatever a computer showed last.
    if (phone) return stored === 'list' ? 'list' : 'graph';
    return stored ?? 'graph';
  });
  // Memories reopens as the graph or the list, whichever was shown last.
  const [memoriesAs, setMemoriesAs] = useState<'graph' | 'list'>(() =>
    view === 'list' ? 'list' : 'graph',
  );
  useEffect(() => {
    if (!initialView) return;
    setViewState(initialView);
    if (initialView === 'graph' || initialView === 'list')
      setMemoriesAs(initialView);
  }, [initialView]);
  const showView = useCallback((next: KnowledgeView) => {
    setViewState(next);
    if (next === 'graph' || next === 'list') setMemoriesAs(next);
    try {
      localStorage.setItem(VIEW_KEY, next);
    } catch {
      // A private window may refuse storage; the view still changes.
    }
  }, []);
  // Choosing a view or a scope leaves the document's page that was open.
  const closeDocument = () => {
    if (initialDocument) onDocument?.(null);
  };
  const setView = (next: KnowledgeView) => {
    showView(next);
    closeDocument();
  };
  // '' everything, GENERAL general memory only, or one project's id.
  const [project, setProject] = useState(initialProject);
  useEffect(() => setProject(initialProject), [initialProject]);
  useEffect(() => onScopeChange?.(project), [onScopeChange, project]);
  const chooseProject = (next: string) => {
    setProject(next);
    closeDocument();
  };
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
  const narrowStage = useNarrowStage(stage);
  const [documentFocus, setDocumentFocus] = useState<string | null>(null);
  const [documentAdds, setDocumentAdds] = useState(0);
  // Asking to add files lasts while Documents shows, so coming back to it
  // later doesn't open the file picker again.
  useEffect(() => {
    if (view !== 'documents') setDocumentAdds(0);
  }, [view]);
  // A link to one document opens Documents on it.
  useEffect(() => {
    if (!initialDocument) return;
    setDocumentFocus(initialDocument);
    setViewState('documents');
  }, [initialDocument]);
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
  const filters = useMemoryFilters(allNodes, project, setAnnouncement);
  const totals = useMemo(
    () => scopeTotals(snapshot, project),
    [project, snapshot],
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
  const needsReview = snapshot?.status_counts?.needs_review ?? 0;
  const reviewable = Boolean((listMemories && onLifecycle) || cleanUp);
  const views: SegmentedOption<KnowledgeView>[] = [
    {
      value: memoriesAs,
      label: 'Memories',
      icon: <Network size={14} aria-hidden />,
    },
  ];
  if (knowledgeDocumentsReady)
    views.push({
      value: 'documents',
      label: 'Documents',
      icon: <FileText size={14} aria-hidden />,
    });
  if (reviewable)
    views.push({
      value: 'review',
      label: 'Review',
      icon: <ListChecks size={14} aria-hidden />,
      badge: needsReview
        ? {
            text: needsReview.toLocaleString(),
            label:
              plural(needsReview, 'memory needs', 'memories need') + ' review',
          }
        : undefined,
    });
  views.push({
    value: 'activity',
    label: 'Activity',
    icon: <History size={14} aria-hidden />,
  });
  // A view this Knowledge can't show (no Review here, Documents not built)
  // opens Memories instead.
  const shownView: KnowledgeView =
    view === 'graph' ||
    view === 'list' ||
    views.some((item) => item.value === view)
      ? view
      : memoriesAs;
  const browsing = shownView === 'graph' || shownView === 'list';
  const checkable = shownView === 'list' && Boolean(onDeleteMany);
  const searchAll = useMemo(
    () =>
      listMemories &&
      ((query: string, signal: AbortSignal) =>
        listMemories({ query, project }, undefined, signal)),
    [listMemories, project],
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
    // A memory chosen elsewhere is shown, whatever hid it.
    if (!inProject(node, project)) setProject('');
    if (!filters.visibleIds.has(id)) filters.clearFilters();
    if (!browsing) setView(memoriesAs);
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

  // A phone opens it in its own sheet (PhoneKnowledge).
  useLinkedMemory(
    { ...props, initialMemory: phone ? undefined : props.initialMemory },
    (memory) => {
      if (!browsing) setViewState(memoriesAs);
      openMemory(memory);
    },
  );

  function openDocument(id: string) {
    setDocumentFocus(id);
    showView('documents');
    onDocument?.(id);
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

  const addDocuments = knowledgeDocumentsReady
    ? () => {
        // The desktop alone remembers the view it opens on.
        (phone ? setViewState : setView)('documents');
        setDocumentAdds((value) => value + 1);
      }
    : onDocuments;
  const adds: MenuAction[] = [];
  if (onAdd)
    adds.push({
      label: 'Memory',
      description: 'Write down something for Row-Bot to remember',
      icon: <Pencil size={16} />,
      onSelect: onAdd,
    });
  if (addDocuments)
    adds.push({
      label: 'Documents',
      description: 'Files Row-Bot reads, searches and learns from',
      icon: <FileText size={16} />,
      onSelect: addDocuments,
    });
  if (onImport)
    adds.push({
      label: 'Import from another assistant',
      description: 'What ChatGPT, Claude or Gemini know about you',
      icon: <Import size={16} />,
      onSelect: onImport,
    });
  const more: MenuAction[] = [
    {
      label: 'Refresh',
      icon: <RefreshCw size={16} />,
      disabled: loading,
      onSelect: reload,
    },
  ];
  if (onExportMemories)
    more.push({
      label: 'Export memories',
      description: exportWords(project, projectNames),
      icon: <Download size={16} />,
      onSelect: () => onExportMemories(project),
    });
  if (onMemorySettings)
    more.push({
      label: 'Memory & documents settings',
      icon: <Settings size={16} />,
      separatorBefore: true,
      onSelect: onMemorySettings,
    });
  if (onSearchSettings)
    more.push({
      label: 'Search model settings',
      icon: <Sparkles size={16} />,
      separatorBefore: !onMemorySettings,
      onSelect: onSearchSettings,
    });

  const available = snapshot?.availability === 'available';
  // The clean-up is mounted when Review is first opened and stays, hidden,
  // behind the other views and a failed read: leaving Review for a moment
  // must not throw a review's suggestions and edits away. Nor must a window
  // that crosses the phone's width: both layouts show this one clean-up, whose
  // host element moves between them.
  const says = dreamSays(dream, dreamRuns);
  const reviewShown = available && shownView === 'review';
  const [reviewOpened, setReviewOpened] = useState(false);
  if (reviewShown && !reviewOpened) setReviewOpened(true);
  const [cleanUpHost] = useState(() => document.createElement('div'));
  const cleanUpSlot = cleanUp ? <CleanUpSlot host={cleanUpHost} /> : undefined;
  const cleanUpOnce =
    reviewOpened && cleanUp ? createPortal(cleanUp, cleanUpHost) : null;

  const typesInFilters = shownView === 'list' && narrowStage;
  if (phone)
    return (
      <>
        <PhoneKnowledge
          {...props}
          cleanUp={cleanUpSlot}
          onDocuments={addDocuments}
          documentAdds={documentAdds}
          documentFocus={documentFocus}
          projectNames={projectNames}
          project={project}
          onProjectChange={chooseProject}
          view={shownView}
          // The desktop alone remembers the view it opens on.
          onViewChange={(next) => {
            setViewState(next === 'memories' ? memoriesAs : next);
            closeDocument();
          }}
          reviewOpened={reviewOpened}
        />
        {cleanUpOnce}
      </>
    );

  const hasGraph = available && snapshot.saved_entities > 0;
  // Documents need no memories: what the map says of itself stays off them.
  const documentsShown = shownView === 'documents';

  return (
    <>
      <section
        className="knowledge-home"
        aria-labelledby="knowledge-home-title"
        data-view={shownView}
        data-types-in-filters={typesInFilters || undefined}
      >
        <h2 id="knowledge-home-title" className="visually-hidden">
          Knowledge
        </h2>
        <header className="knowledge-header">
          <div className="knowledge-header-row">
            <ScopePicker
              value={project}
              onChange={chooseProject}
              counts={snapshot?.project_counts ?? NO_COUNTS}
              projectNames={projectNames}
            />
            {hasGraph && (
              <KnowledgeSearch
                nodes={allNodes}
                scope={project}
                onChoose={(node) => focusMemory(node.id)}
                total={totals?.memories}
                onSearchAll={
                  snapshot.truncated && !showingAll ? onShowAll : undefined
                }
                searchAll={searchAll}
                onOpenSaved={openMemory}
                onOpenDocument={openDocument}
              />
            )}
            <span className="knowledge-header-space" />
            {searchStatus}
            {adds.length > 0 && (
              <Menu
                label="Add"
                actions={adds}
                variant="primary"
                className="small"
              >
                <Plus size={15} aria-hidden />
                Add
              </Menu>
            )}
            <Menu
              label="More Knowledge actions"
              actions={more}
              iconOnly
              variant="ghost"
              className="small"
            >
              <MoreHorizontal size={16} aria-hidden />
            </Menu>
          </div>
          {(snapshot || documentsShown) && (
            <div className="knowledge-header-row">
              <Segmented
                label="Knowledge view"
                size="sm"
                value={
                  browsing
                    ? shownView === 'list'
                      ? 'list'
                      : 'graph'
                    : shownView
                }
                onChange={setView}
                options={views}
              />
              <span className="knowledge-header-space" />
              {browsing && hasGraph && (
                <>
                  <Segmented
                    label="Show memories as"
                    size="sm"
                    value={shownView === 'list' ? 'list' : 'graph'}
                    onChange={setView}
                    options={[
                      {
                        value: 'graph',
                        label: 'Graph',
                        icon: <Network size={14} aria-hidden />,
                      },
                      {
                        value: 'list',
                        label: 'List',
                        icon: <Rows3 size={14} aria-hidden />,
                      },
                    ]}
                  />
                  <MemoryFilters
                    filters={filters}
                    sources={snapshot.sources}
                    types={typesInFilters}
                  />
                </>
              )}
            </div>
          )}
        </header>
        <div className="knowledge-stage" ref={setStage}>
          {!documentsShown && error && (
            <div className="knowledge-stage-message" role="alert">
              <strong>Knowledge could not be refreshed</strong>
              <p>{error}</p>
              <Button className="small" onClick={reload}>
                Try again
              </Button>
            </div>
          )}
          {!documentsShown && loading && !snapshot && !error && (
            <p className="knowledge-stage-message" role="status">
              Loading knowledge graph…
            </p>
          )}
          {!documentsShown && snapshot && !available && (
            <div className="knowledge-stage-message">
              <strong>Knowledge unavailable</strong>
              <p>{availabilityCopy(snapshot.availability)}</p>
              <Button className="small" onClick={reload}>
                Try again
              </Button>
            </div>
          )}
          {available && browsing && snapshot.saved_entities === 0 && (
            <EmptyMemories
              onAdd={onAdd}
              onImport={onImport}
              onDocuments={addDocuments}
            />
          )}
          {(reviewShown || reviewOpened) && (
            <div className="knowledge-view-frame" hidden={!reviewShown}>
              <div className="knowledge-review-page">
                {reviewShown && loadReview && onLifecycle && (
                  <KnowledgeReview
                    load={loadReview}
                    loadRevision={async (id) =>
                      (await loadDetail(id)).revision ?? ''
                    }
                    refreshKey={snapshot.revision}
                    onOpen={openMemory}
                    onEdit={onEdit}
                    onLifecycle={onLifecycle}
                    suggestionsWaiting={cleanUpWaiting}
                  />
                )}
                {cleanUpSlot}
                {/* Review is never scoped: a project hides nothing that waits. */}
                {reviewShown && (
                  <KnowledgeDocumentsReview
                    scope=""
                    projectNames={projectNames}
                    onOpen={() => setView('documents')}
                  />
                )}
              </div>
            </div>
          )}
          {available && shownView === 'activity' && (
            <div className="knowledge-view-frame">
              <KnowledgeActivity
                loadChanges={loadChangeLog}
                loadRecalls={loadRecalls}
                refreshKey={snapshot.revision}
                dream={dream}
                dreamLastRun={dreamLastRun}
                dreamRuns={dreamRuns}
                onDream={() => void runDream()}
              />
            </div>
          )}
          {documentsShown && (
            <div className="knowledge-view-frame">
              <KnowledgeDocuments
                scope={project}
                projectNames={projectNames}
                focusId={documentFocus}
                addRequest={documentAdds}
              />
            </div>
          )}
          {hasGraph && browsing && (
            <MemoriesView
              snapshot={snapshot}
              view={shownView === 'list' ? 'list' : 'graph'}
              filters={filters}
              typesInFilters={typesInFilters}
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
              onOpenReview={reviewable ? () => setView('review') : undefined}
              showingAll={showingAll}
              onShowAll={onShowAll}
              announce={setAnnouncement}
              totals={totals}
              loading={loading}
              onShowEverything={() => setProject('')}
            />
          )}
          {(dream.message || dreamError) && (
            <p
              // Activity's first run says it already: announced, not repeated.
              className={
                says.listed && !dreamError && shownView === 'activity'
                  ? 'visually-hidden'
                  : 'knowledge-dream-status'
              }
              data-tone={
                dream.state === 'error' || dreamError
                  ? 'danger'
                  : dream.state === 'success'
                    ? 'success'
                    : 'accent'
              }
              role={dream.state === 'error' || dreamError ? 'alert' : 'status'}
            >
              {dreamError || says.text}
            </p>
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
      {cleanUpOnce}
    </>
  );
}

/** Memories, empty: what Knowledge holds and the three ways to fill it. */
function EmptyMemories({
  onAdd,
  onImport,
  onDocuments,
}: {
  onAdd?: () => void;
  onImport?: () => void;
  onDocuments?: () => void;
}): ReactNode {
  return (
    <div className="knowledge-stage-message">
      <Network size={22} aria-hidden />
      <strong>No memories yet</strong>
      <p>
        Row-Bot remembers what you tell it and what it learns, and links it
        here.
      </p>
      {(onAdd || onImport || onDocuments) && (
        <span className="knowledge-empty-actions">
          {onAdd && (
            <Button className="small" onClick={onAdd}>
              Add memory
            </Button>
          )}
          {onImport && (
            <Button className="small" onClick={onImport}>
              Import from another assistant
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
  );
}
