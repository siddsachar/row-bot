import { useMemo, useState } from 'react';
import {
  Download,
  Folder,
  FolderMinus,
  History,
  Import,
  Layers,
  ListFilter,
  MoreHorizontal,
  Network,
  Rows3,
  Settings,
  Sparkles,
  X,
} from 'lucide-react';
import {
  Button,
  IconButton,
  Menu,
  Segmented,
  type MenuAction,
  type SegmentedOption,
} from '../../ui/primitives';
import KnowledgeActivity from './KnowledgeActivity';
import { dreamSays } from './activity-words';
import KnowledgeDocuments, {
  KnowledgeDocumentsReview,
} from './KnowledgeDocuments';
import { PhoneMemoryList } from './KnowledgeList';
import KnowledgeReview from './KnowledgeReview';
import type {
  KnowledgeGraphNode,
  KnowledgeHomeProps,
  KnowledgeView,
  MemorySummary,
} from './KnowledgeHome';
import {
  GENERAL,
  availabilityCopy,
  exportWords,
  inProject,
  leftOutWords,
  nothingInScope,
  useProjectChoices,
} from './MemoriesView';
import { PhonePlaceActions } from '../shell/PhonePlace';
import PhoneMemoryGraph from './PhoneMemoryGraph';
import PhoneMemorySheet from './PhoneMemorySheet';
import { useLinkedMemory } from './linked-memory';
import { scopeTotals } from './knowledge-scope';

const NO_NAMES: Readonly<Record<string, string>> = {};
const NO_COUNTS: Readonly<Record<string, number>> = {};
const NO_NODES: readonly KnowledgeGraphNode[] = [];

type PhoneView = 'memories' | 'documents' | 'review' | 'activity';

/** The phone's view for a link's: the graph and the list are both Memories. */
const phoneView = (view: KnowledgeView): PhoneView =>
  view === 'graph' || view === 'list' ? 'memories' : view;

const scopeIcon = (value: string) =>
  value === '' ? (
    <Layers size={16} aria-hidden />
  ) : value === GENERAL ? (
    <FolderMinus size={16} aria-hidden />
  ) : (
    <Folder size={16} aria-hidden />
  );

const errorMessage = (cause: unknown) =>
  cause instanceof Error && cause.message
    ? cause.message
    : 'Dream Cycle could not start.';

/**
 * Knowledge on a phone, full screen from Home: what it shows (everything,
 * general memory or a project), then Memories, Documents and Review, which
 * holds the clean-up suggestions; import, Activity (with Dream Cycle) and the
 * settings sit in the ⋯ menu. A memory opens in a sheet. The project scope,
 * the open view and the clean-up are the shell's, so they stay when the window
 * crosses the phone's width. The scope covers Memories and Documents: Review
 * and Activity always show everything, so a project never hides what waits
 * there.
 */
export default function PhoneKnowledge(
  props: KnowledgeHomeProps & {
    /** '' every memory, GENERAL general memory only, or one project's id. */
    project: string;
    onProjectChange: (project: string) => void;
    /** The open view: the shell's, the desktop's graph and list both Memories. */
    view: KnowledgeView;
    onViewChange: (view: PhoneView) => void;
    /** Review has been opened: its clean-up stays, hidden, behind the rest. */
    reviewOpened: boolean;
    /** Grows by one each time adding documents is asked for: the file picker opens. */
    documentAdds: number;
    /** The document last opened: its row shows again on the way back. */
    documentFocus?: string | null;
  },
) {
  const {
    snapshot,
    projectNames = NO_NAMES,
    loading,
    error,
    reload,
    loadDetail,
    onEdit,
    onAdd,
    onImport,
    onDocuments,
    cleanUp,
    cleanUpWaiting,
    onExportMemories,
    onMemorySettings,
    onSearchSettings,
    searchStatus,
    initialDocument,
    dream,
    dreamLastRun,
    dreamRuns,
    onDream,
    onDelete,
    onLifecycle,
    listMemories,
    loadRecalls,
    loadChangeLog,
    showingAll = false,
    onShowAll,
    project,
    onProjectChange,
    view: shellView,
    onViewChange: setView,
    reviewOpened,
    documentAdds,
    documentFocus,
  } = props;
  const view = phoneView(shellView);
  const [dreamError, setDreamError] = useState('');
  // A run that ended is Activity's first row: its words are said, not repeated.
  const says = dreamSays(dream, dreamRuns);
  // Memories open as a list; the graph is one tap away.
  const [graph, setGraph] = useState(false);
  const [opened, setOpened] = useState<MemorySummary | null>(null);
  useLinkedMemory(props, (memory) => {
    if (view !== 'memories') setView('memories');
    setOpened(memory);
  });
  const available = snapshot?.availability === 'available';
  const nodes = snapshot?.nodes ?? NO_NODES;
  const shown = useMemo(
    () => (project ? nodes.filter((node) => inProject(node, project)) : nodes),
    [nodes, project],
  );
  const totals = useMemo(
    () => scopeTotals(snapshot, project),
    [project, snapshot],
  );
  const leftOut = leftOutWords(snapshot?.left_out ?? 0, project);
  // One control with the desktop's Scope: the same choices, in its words.
  const projects = useProjectChoices(
    snapshot?.project_counts ?? NO_COUNTS,
    project,
    projectNames,
  );
  const loadReview = useMemo(
    () =>
      listMemories &&
      ((cursor?: string, signal?: AbortSignal) =>
        listMemories({ status: 'needs_review' }, cursor, signal)),
    [listMemories],
  );
  const searchSaved = useMemo(
    () =>
      listMemories &&
      ((
        query: { query: string; entityType?: string; source?: string },
        signal: AbortSignal,
      ) => listMemories({ ...query, project }, undefined, signal)),
    [listMemories, project],
  );
  const reviewable = Boolean((loadReview && onLifecycle) || cleanUp);
  const waiting = snapshot?.status_counts.needs_review ?? 0;
  const views: SegmentedOption<PhoneView>[] = [
    { value: 'memories', label: 'Memories' },
    { value: 'documents', label: 'Documents' },
    ...(reviewable
      ? [
          {
            value: 'review' as const,
            label: waiting ? `Review (${waiting.toLocaleString()})` : 'Review',
          },
        ]
      : []),
  ];
  const reviewShown = available && view === 'review';
  // Documents need no memories: what these say of themselves stays off them.
  const documentsShown = view === 'documents';
  // A document's own page fills the screen: Home's bar is the one way back.
  const documentOpen = documentsShown && Boolean(initialDocument);
  const scoped = projects.offered && (view === 'memories' || documentsShown);
  const more: MenuAction[] = [
    ...(onImport
      ? [
          {
            label: 'Import memories',
            icon: <Import size={16} aria-hidden />,
            onSelect: () => onImport(),
          },
        ]
      : []),
    ...(onExportMemories
      ? [
          {
            label: 'Export memories',
            icon: <Download size={16} aria-hidden />,
            description: exportWords(project, projectNames),
            onSelect: () => onExportMemories(project),
          },
        ]
      : []),
    {
      label: 'Activity',
      icon: <History size={16} aria-hidden />,
      onSelect: () => setView('activity'),
    },
    ...(onMemorySettings
      ? [
          {
            label: 'Memory & documents settings',
            icon: <Settings size={16} aria-hidden />,
            separatorBefore: true,
            onSelect: () => onMemorySettings(),
          },
        ]
      : []),
    ...(onSearchSettings
      ? [
          {
            label: 'Search model settings',
            icon: <Sparkles size={16} aria-hidden />,
            separatorBefore: !onMemorySettings,
            onSelect: () => onSearchSettings(),
          },
        ]
      : []),
  ];

  async function runDream() {
    setDreamError('');
    try {
      await onDream();
    } catch (cause) {
      setDreamError(errorMessage(cause));
    }
  }

  return (
    <section className="knowledge-home phone-memory" aria-label="Knowledge">
      {available && !documentOpen && (
        <PhonePlaceActions>
          {view === 'memories' && shown.length > 0 && (
            <IconButton
              size="sm"
              label={graph ? 'Show as a list' : 'Show as a graph'}
              onClick={() => setGraph(!graph)}
            >
              {graph ? (
                <Rows3 size={20} aria-hidden />
              ) : (
                <Network size={20} aria-hidden />
              )}
            </IconButton>
          )}
          <Menu
            label="More"
            iconOnly
            variant="ghost"
            className="icon-action icon-action-sm"
            actions={more}
          >
            <MoreHorizontal size={20} aria-hidden />
          </Menu>
        </PhonePlaceActions>
      )}
      {!documentsShown && error && (
        <div className="phone-memory-empty" role="alert">
          <strong>Memories could not be refreshed</strong>
          <p>{error}</p>
          <Button onClick={reload}>Try again</Button>
        </div>
      )}
      {!documentsShown && loading && !snapshot && !error && (
        <p className="phone-memory-empty" role="status">
          Loading memories…
        </p>
      )}
      {!documentsShown && snapshot && !available && (
        <div className="phone-memory-empty">
          <strong>Memories unavailable</strong>
          <p>{availabilityCopy(snapshot.availability)}</p>
          <Button onClick={reload}>Try again</Button>
        </div>
      )}
      {(snapshot || documentsShown) && !documentOpen && (
        <div className="phone-knowledge-bar">
          <Segmented
            className="phone-switch"
            label="Knowledge view"
            // Activity comes from the ⋯ menu: none of these is chosen then, and
            // they are the way back.
            value={view}
            onChange={setView}
            options={views}
          />
          {scoped && (
            <Menu
              label={`Scope: ${projects.current}`}
              hint="Show everything, general memory or one project"
              iconOnly
              variant="ghost"
              className="icon-action icon-action-sm phone-knowledge-scope"
              actions={projects.choices.map((choice, index) => ({
                label: choice.label,
                icon: scopeIcon(choice.value),
                selected: choice.value === project,
                separatorBefore: index === 2,
                onSelect: () => onProjectChange(choice.value),
              }))}
            >
              <ListFilter size={20} aria-hidden />
            </Menu>
          )}
        </div>
      )}
      {/* As in Chats: a shorter list never passes for everything. */}
      {scoped && project && !documentOpen && (
        <p className="library-scope">
          {scopeIcon(project)}
          <span>
            {project === GENERAL ? projects.current : `In ${projects.current}`}
          </span>
          <IconButton
            size="sm"
            label="Show everything"
            onClick={() => onProjectChange('')}
          >
            <X size={16} aria-hidden />
          </IconButton>
        </p>
      )}
      {((available && view === 'memories') || documentsShown) &&
        !documentOpen &&
        searchStatus}
      {available && view === 'memories' && leftOut && shown.length > 0 && (
        <p className="phone-memory-note">{leftOut}</p>
      )}
      {available && view === 'memories' && graph && shown.length > 0 && (
        <PhoneMemoryGraph
          // Another scope starts again from its own middle.
          key={project}
          nodes={shown}
          edges={snapshot.edges}
          selectedId={opened?.id ?? null}
          total={totals?.memories ?? shown.length}
          onOpen={(id) =>
            setOpened(nodes.find((node) => node.id === id) ?? null)
          }
          onShowAll={snapshot.truncated && !showingAll ? onShowAll : undefined}
          onList={() => setGraph(false)}
        />
      )}
      {available && view === 'memories' && !(graph && shown.length > 0) && (
        <PhoneMemoryList
          nodes={shown}
          total={totals?.memories ?? shown.length}
          // Memories elsewhere but none here: say so, once that is known.
          none={
            !totals
              ? loading
                ? 'Loading memories…'
                : ''
              : project && snapshot.saved_entities > 0
                ? leftOut || nothingInScope(project, projectNames)
                : undefined
          }
          sources={snapshot.sources}
          onOpen={setOpened}
          search={searchSaved}
          onAdd={onAdd}
          onImport={onImport}
          onDocuments={onDocuments}
          onDelete={onDelete && ((id, subject) => void onDelete(id, subject))}
          onShowEverything={totals ? () => onProjectChange('') : undefined}
          onShowAll={snapshot.truncated && !showingAll ? onShowAll : undefined}
        />
      )}
      {documentsShown && (
        <KnowledgeDocuments
          scope={project}
          projectNames={projectNames}
          focusId={documentFocus}
          addRequest={documentAdds}
        />
      )}
      {(reviewShown || reviewOpened) && (
        <div className="phone-knowledge-review" hidden={!reviewShown}>
          {reviewShown && loadReview && onLifecycle && (
            <KnowledgeReview
              load={loadReview}
              loadRevision={async (id) => (await loadDetail(id)).revision ?? ''}
              refreshKey={snapshot.revision}
              onOpen={setOpened}
              onEdit={onEdit}
              onLifecycle={onLifecycle}
              suggestionsWaiting={cleanUpWaiting}
            />
          )}
          {cleanUp}
          {reviewShown && (
            <KnowledgeDocumentsReview
              scope=""
              projectNames={projectNames}
              onOpen={() => setView('documents')}
            />
          )}
        </div>
      )}
      {available && view === 'activity' && (
        <>
          {(dreamError || dream.message) && (
            <p
              className={
                says.listed && !dreamError
                  ? 'visually-hidden'
                  : 'phone-memory-note'
              }
              role={dreamError || dream.state === 'error' ? 'alert' : 'status'}
            >
              {dreamError || says.text}
            </p>
          )}
          <KnowledgeActivity
            loadChanges={loadChangeLog}
            loadRecalls={loadRecalls}
            refreshKey={snapshot.revision}
            dream={dream}
            dreamLastRun={dreamLastRun}
            dreamRuns={dreamRuns}
            onDream={() => void runDream()}
          />
        </>
      )}
      {opened && (
        <PhoneMemorySheet
          key={opened.id}
          memory={opened}
          services={props}
          loadDetail={loadDetail}
          refreshKey={snapshot?.revision ?? ''}
          onOpen={setOpened}
          onClose={() => setOpened(null)}
        />
      )}
    </section>
  );
}
