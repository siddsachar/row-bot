/**
 * Knowledge › Documents (C1): the library's home. The drop zone and what
 * reads the files, the uploads being added, the reviewed start, each
 * document's state with Retry and Remove on its row, and, while Scope is
 * Everything, Remove all. The
 * panels are the ones Settings used; this view owns their wiring.
 */
import {
  useCallback,
  useEffect,
  useEffectEvent,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import { BookOpen, FileText, FolderOpen } from 'lucide-react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { lastKnown } from '../../api/behind-page';
import { clientError } from '../../api/errors';
import type { DocumentSummaryPage } from '../../api/types';
import { useClientState, useRuntime } from '../../runtime';
import { AppLink } from '../../ui/app-link';
import { usePhone } from '../../ui/on-your-computer';
import { useNotify, useOptionalOverlay } from '../../ui/overlays';
import { Button } from '../../ui/primitives';
import { plural } from './home-format';
import { DocumentProcessingPanel } from '../knowledge/DocumentProcessingPanel';
import {
  useUploadsUnderWay,
  waitsForYou,
  type DocumentQueueItem,
} from '../knowledge/DocumentJobs';
import {
  goOnOrAsk,
  selectBatch,
  useAddAndRead,
  type ReadableBatch,
} from '../knowledge/add-and-read';
import { DocumentQueuePanel } from '../knowledge/DocumentQueuePanel';
import UnfinishedRemovals, {
  type DocumentRemoved,
} from '../knowledge/DocumentRemovals';
import { ForgetReviewDetails } from '../knowledge/forget-by-source';
import {
  readRemovedMemories,
  removedMemoriesWords,
  StayedMemories,
} from '../knowledge/RemovedDocumentMemories';
import { DocumentUploadPanel } from '../knowledge/DocumentUploadPanel';
import DocumentsCatalog, {
  documentState,
  listOnlyDocument,
  type DocumentRetry,
} from '../knowledge/DocumentsCatalog';
import DocumentPage, { citedPlace } from './DocumentPage';
import {
  KNOWLEDGE_DOCUMENTS_HREF,
  SEARCH_MODEL_HREF,
} from '../knowledge/document-words';
import { useDocumentSettings } from '../knowledge/document-settings';
import { DocumentModelSetting } from '../settings/SettingsSnapshotPanels';
import './knowledge-documents.css';

export type KnowledgeDocumentsProps = {
  /** The Knowledge scope: '' everything, 'general' outside any project, or a project's id. */
  scope: string;
  /** Project names by id. */
  projectNames: Readonly<Record<string, string>>;
  /** The document opened last: its row is in view when its page closes. */
  focusId?: string | null;
  /** Grows by one each time + Add › Documents is chosen, from 0: open the file picker. */
  addRequest?: number;
};

/** A document the header search found. */
export type KnowledgeDocumentMatch = {
  id: string;
  name: string;
  /** A few words under the name: its pages, its state. */
  meta?: string;
};

/** True once the documents view is built and Knowledge should offer it. */
export const knowledgeDocumentsReady: boolean = true;

export { KNOWLEDGE_DOCUMENTS_HREF };

type Summary = DocumentSummaryPage['items'][number];

type QueueOwner = NonNullable<
  ReturnType<
    NonNullable<ReturnType<typeof useRuntime>['documentQueueOwner']>['get']
  >
>;

/** Where a Retry pressed on each document stands: under way, or why it didn't happen. */
type Retries = Readonly<Record<string, DocumentRetry>>;

/**
 * Read a document again from its row. Its upload comes back when it waits for
 * the person: a model that isn't on this computer gets nothing before. While
 * it is under way, and when it can't happen, the row says so.
 */
function useRetryDocument() {
  const [retries, setRetries] = useState<Retries>({});
  const say = (id: string, retry?: DocumentRetry) =>
    setRetries(({ [id]: _, ...others }) =>
      retry ? { ...others, [id]: retry } : others,
    );
  const retry = async ({ session }: QueueOwner, item: Summary) => {
    say(item.id, { busy: true });
    const { receipt: before } = session.getSnapshot();
    let problem: string;
    try {
      await session.retry(item.id, item.batch_id);
      problem = "It wasn't tried again.";
    } catch (error) {
      problem = `It wasn't tried again. ${clientError(error).message}`;
    }
    const { pending, revoked, batches, receipt } = session.getSnapshot();
    // Done, also when only reading the queue again afterwards failed.
    const done = receipt !== before && receipt?.status === 'completed';
    if (revoked || done) problem = '';
    else if (pending)
      problem =
        "Row-Bot couldn't confirm your last change to the uploads. Press Check again in Documents, then Retry.";
    say(item.id, problem ? { problem } : undefined);
    return problem
      ? undefined
      : batches?.items.find(
          (batch) => batch.id === item.batch_id && waitsForYou(batch),
        );
  };
  return { retries, say, retry };
}

/** Where the vault's copy of a document from before 4.6.0 goes: Row-Bot can't tell if it was edited, so it never deletes it. */
const OLD_COPIES = 'raw/.row-bot-retired';

/** What a finished removal did, and where a copy went that only the person deletes. */
function removedWords({ label, outcome }: DocumentRemoved) {
  if (!outcome.removed)
    return `${label} had nothing to remove: it never reached search.`;
  const memories = outcome.derived_entities_removed;
  const all = outcome.document_id === null;
  const kept = outcome.derived_entities_kept ?? 0;
  const stay = !kept
    ? ''
    : ` ${plural(kept, 'memory stays', 'memories stay')}: something else may be in ${kept === 1 ? 'it' : 'them'} too.`;
  const aside = !outcome.retained_kinds.includes('unverified_raw_copy')
    ? ''
    : all
      ? ` Wiki vault copies from before version 4.6.0 are in the vault's ${OLD_COPIES} folder until you delete them.`
      : ` Its wiki vault copy is in the vault's ${OLD_COPIES} folder until you delete it.`;
  const shared = !outcome.retained_kinds.includes('shared_raw_copy')
    ? ''
    : all
      ? " Some wiki vault copies may be another document's, so they stay in the vault's raw folder."
      : " Its wiki vault copy may be another document's, so it stays in the vault's raw folder.";
  return `Removed ${label}${memories ? ` and ${plural(memories, 'memory', 'memories')} from ${all ? 'them' : 'it'}` : ''}.${stay}${aside}${shared}`;
}

const REMOVE_KEY = 'remove-document';
const showList = () =>
  document
    .querySelector('[data-documents-list]')
    ?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });

const unchanging = () => () => {};

/** The empty library: what documents are for, with three ways to use them. */
function DocumentsIntro({ memoryOff }: { memoryOff: boolean }) {
  return (
    <div className="knowledge-documents-intro">
      <p>
        Give Row-Bot whole books, manuals and reports. It reads every page,
        writes a summary you can check, links what it learns to your memory, and
        cites the page when it answers.
      </p>
      {memoryOff && (
        <p>Memory is off, so for now it only makes them searchable.</p>
      )}
      <ul aria-label="Ways to use documents">
        <li>
          <FileText size={16} aria-hidden />
          <span>
            <strong>A manual</strong> · “How do I reset the boiler?”
          </span>
        </li>
        <li>
          <BookOpen size={16} aria-hidden />
          <span>
            <strong>A book</strong> · “What does chapter 12 say about tides?”
          </span>
        </li>
        <li>
          <FolderOpen size={16} aria-hidden />
          <span>
            <strong>A folder of reports</strong> · “What changed since last
            year?”
          </span>
        </li>
      </ul>
    </div>
  );
}

export default function KnowledgeDocuments({
  scope,
  projectNames,
  focusId,
  addRequest = 0,
}: KnowledgeDocumentsProps) {
  const {
    controller,
    documentRemovalsOwner,
    documentQueueOwner,
    documentUploadOwner,
    documentProcessingOwner,
  } = useRuntime();
  const state = useClientState('handshake', 'lastHandshake', 'conversations');
  // A document's own page (C2) opens in place of the list, in the address.
  const [search, setSearch] = useSearchParams();
  const openDocument = search.get('doc');
  const pageOf = (item: Summary) => {
    const next = new URLSearchParams(search);
    next.set('doc', item.id);
    // Where a citation opened another document.
    next.delete('page');
    next.delete('part');
    return `?${next}`;
  };
  const closeDocument = () =>
    setSearch((current) => {
      const next = new URLSearchParams(current);
      next.delete('doc');
      next.delete('page');
      next.delete('part');
      return next;
    });
  const notify = useNotify();
  const overlay = useOptionalOverlay();
  const settings = useDocumentSettings();
  const known = lastKnown(state);
  const session = known?.client_session_id ?? '';
  const removals = documentRemovalsOwner?.get();
  const queue = documentQueueOwner?.get();
  const uploads = documentUploadOwner?.get();
  const processing = documentProcessingOwner?.get();
  const models = known?.models ?? [];
  // The check before anything runs knows memory's state now; this page's
  // words come from when it opened, so they follow the check.
  const checkedOff = useSyncExternalStore(
    processing?.subscribe ?? unchanging,
    () => processing?.getSnapshot().review?.memory_off,
  );
  const heard = useEffectEvent(settings.memoryChecked);
  useEffect(() => {
    if (checkedOff !== undefined) heard(checkedOff);
  }, [checkedOff]);
  const [processingSelectionError, setProcessingSelectionError] = useState('');
  // Counts up when the documents changed, so the list reads itself again.
  const [changes, setChanges] = useState(0);
  const readAgain = () => setChanges((value) => value + 1);
  // Nothing saved at all (not "nothing matches"), or no library made yet: the
  // intro shows.
  const [empty, setEmpty] = useState(false);
  const phone = usePhone();
  const root = useRef<HTMLDivElement>(null);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  // + Add › Documents: open the file picker, also when it opened this view.
  const seenRequest = useRef(0);
  useEffect(() => {
    // A document's page is closing: the list has the picker.
    if (openDocument || addRequest === seenRequest.current) return;
    seenRequest.current = addRequest;
    if (!addRequest) return;
    root.current
      ?.querySelector<HTMLInputElement>('.document-dropzone-input')
      ?.click();
  }, [addRequest, openDocument]);

  // Back from a document's page: bring its row into view once the list has
  // it. Only once: a list that reads itself again stays put.
  const [reads, setReads] = useState(0);
  const focused = useRef<string | null>(null);
  useEffect(() => {
    if (!focusId || openDocument) focused.current = null;
    if (!focusId || openDocument || focused.current === focusId) return;
    const row = root.current?.querySelector<HTMLElement>(
      `[data-document-id="${CSS.escape(focusId)}"]`,
    );
    if (!row) return;
    focused.current = focusId;
    row.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
  }, [focusId, openDocument, reads]);

  // A document's own page has no list of uploads: it follows them itself.
  const pageQueue = openDocument ? queue : undefined;
  const underWay = useUploadsUnderWay(pageQueue?.session);
  useEffect(() => {
    pageQueue?.loadInitial();
  }, [pageQueue]);
  const queueMoved = useEffectEvent(readAgain);
  useEffect(() => {
    if (!queue) return;
    const read = () => queue.session.getSnapshot().batches;
    const states = () =>
      read()
        ?.items.map((item) => `${item.id}:${item.status}`)
        .join();
    let last = states();
    // A short text may be read before its start is confirmed: the queue then has nothing more to say.
    const stop = processing?.subscribe(() => {
      const batches = read();
      if (batches && processing.getSnapshot().receipt)
        processing.settle(batches);
    });
    const leave = queue.session.subscribe(() => {
      const batches = read();
      const next = states();
      if (!batches || next === last) return;
      processing?.settle(batches);
      if (last !== undefined) queueMoved();
      last = next;
    });
    return () => {
      stop?.();
      leave();
    };
  }, [queue, processing]);
  const loadQueue = () => {
    if (queue && !queue.hasRetained())
      void queue.session.load().catch(() => undefined);
  };

  const asking = useRef(false);
  const remove = async (id: string, label: string, listOnly: boolean) => {
    if (asking.current) return;
    asking.current = true;
    // Its memories go for good, so the question names them, and those that stay. One from before 4.6.0 has no id to ask by.
    const known = !listOnly && !id.startsWith('legacy:');
    const review = known ? await readRemovedMemories(controller, id) : null;
    asking.current = false;
    if (!mounted.current) return;
    const words = removedMemoriesWords(review);
    overlay?.open({
      key: REMOVE_KEY,
      kind: 'alert',
      title: `Remove ${label}?`,
      description: listOnly
        ? 'It never reached search, so it only leaves this list. If Row-Bot has a copy of the file, it keeps it for 30 days, then deletes it.'
        : id.startsWith('legacy:') // The list's id for one from before 4.6.0.
          ? `${words} If your wiki vault has a copy of the file, Row-Bot moves it to the vault's ${OLD_COPIES} folder, where it stays until you delete it.`
          : `${words} Row-Bot keeps a copy of the file for 30 days, then deletes it. Settings › Storage can delete it sooner.`,
      content: review ? (
        <ForgetReviewDetails
          review={review}
          gone="deleted"
          onOpen={() => overlay.dismiss(REMOVE_KEY)}
        />
      ) : undefined,
      confirmLabel: 'Remove',
      onConfirm: () => void removals?.remove(id, label),
    });
  };
  const showStayed = (ids: readonly string[], count: number) =>
    overlay?.open({
      key: REMOVE_KEY,
      kind: 'dialog',
      title:
        count === 1
          ? '1 memory stays'
          : `${count.toLocaleString()} memories stay`,
      description: `What was in the document may still be in ${count === 1 ? 'it. Open it' : 'them. Open one'} to edit or delete it.`,
      content: (
        <StayedMemories
          ids={ids}
          count={count}
          onOpen={() => overlay.dismiss(REMOVE_KEY)}
        />
      ),
    });
  const { retries, retry: retryDocument } = useRetryDocument();
  const retry = (item: Summary) => {
    if (!queue) return;
    void retryDocument(queue, item).then((waiting) => {
      if (waiting) {
        // Its question is on the list's page.
        if (openDocument) closeDocument();
        processBatch(waiting);
      } else loadQueue();
      readAgain();
    });
  };
  const [counting, setCounting] = useState(false);
  const [countProblem, setCountProblem] = useState('');
  // Say how many first, and remove only that many: if the documents changed
  // since, nothing is removed and the new number is asked about.
  const removeAll = async (changed = false) => {
    if (!removals || counting) return;
    // One that stopped waits above the documents, with its next step.
    if (removals.removingAll()) return showList();
    setCounting(true);
    setCountProblem('');
    let count: number, old: number;
    try {
      ({ count, old } = await removals.count());
    } catch (error) {
      setCountProblem(clientError(error).message);
      return;
    } finally {
      setCounting(false);
    }
    if (!mounted.current) return;
    removals.dismiss('*');
    if (!count) {
      notify('There are no documents to remove.');
      return;
    }
    const label = count === 1 ? 'your only document' : `all ${count} documents`;
    overlay?.open({
      kind: 'alert',
      title: `Remove ${label}?`,
      description: [
        changed && 'Your documents changed, so nothing was removed yet.',
        removedMemoriesWords(null, count),
        old < count &&
          (count === 1
            ? 'Row-Bot keeps a copy of the file for 30 days, then deletes it. Settings › Storage can delete it sooner.'
            : 'Row-Bot keeps copies of the files for 30 days, then deletes them. Settings › Storage can delete them sooner.'),
        old > 0 &&
          `${old === count ? (count === 1 ? 'It is' : 'They are') : old === 1 ? 'One is' : `${old} are`} from before version 4.6.0: ${old === 1 ? 'a copy' : 'copies'} in your wiki vault ${old === 1 ? 'moves' : 'move'} to the vault's ${OLD_COPIES} folder and ${old === 1 ? 'stays' : 'stay'} there until you delete ${old === 1 ? 'it' : 'them'}.`,
      ]
        .filter(Boolean)
        .join(' '),
      confirmLabel: 'Remove all',
      onConfirm: () =>
        void removals.remove(null, label, count).then((again) => {
          if (again && mounted.current) void removeAll(true);
        }),
    });
  };
  // The library processes on its own, never through whichever chat was open last.
  const processBatch = (
    batch: ReadableBatch & Partial<Pick<DocumentQueueItem, 'reason'>>,
    pressed = false,
  ) => {
    try {
      if (processing) {
        selectBatch(processing, batch);
        // They asked for this one before: only a question it still has holds it.
        // One never started asks in any case.
        const asked = batch.reason
          ? goOnOrAsk(processing)
          : pressed &&
            processing.review().then(
              () => true,
              () => true,
            );
        if (asked)
          void asked.then((asks) => {
            if (asks && mounted.current)
              root.current
                ?.querySelector('.document-processing')
                ?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
          });
      }
      setProcessingSelectionError('');
    } catch {
      setProcessingSelectionError(
        'Check processing before choosing another batch.',
      );
    }
  };
  const addAndRead = useAddAndRead(queue, processing, processBatch);
  // The list in scope; the intro follows the whole library, unfiltered.
  const load = useCallback(
    (
      query?: string,
      status?: string,
      cursor?: string,
      signal?: AbortSignal,
    ): Promise<DocumentSummaryPage> =>
      controller.savedDocuments(query, status, cursor, signal, scope),
    [controller, scope],
  );
  const loaded = useCallback(
    (
      page: DocumentSummaryPage,
      filter: { query?: string; status?: string },
    ) => {
      setReads((value) => value + 1);
      if (!filter.query && !filter.status && !scope)
        setEmpty(
          page.availability === 'missing' ||
            (page.availability === 'available' && page.total === 0),
        );
    },
    [scope],
  );
  const modelControl = settings.documents && settings.mutation && (
    <DocumentModelSetting
      snapshot={settings.documents}
      mutation={settings.mutation}
      models={models}
    />
  );
  const scopeName =
    scope === 'general'
      ? 'general memory'
      : scope
        ? projectNames[scope] || 'this project'
        : '';
  // A removal that stopped, and the one just made, report here on the page too.
  const removalsPanel = removals && (
    <UnfinishedRemovals
      owner={removals}
      onRemoveAll={() => void removeAll()}
      onRemoved={(removed) => {
        const { kept_memory_ids: ids = [], derived_entities_kept: kept = 0 } =
          removed.outcome;
        notify(
          removedWords(removed),
          undefined,
          ids.length > 0
            ? {
                label: 'Show',
                title: 'Show the memories that stay',
                onAction: () => showStayed(ids, kept),
              }
            : undefined,
        );
        loadQueue();
        readAgain();
      }}
    />
  );
  if (openDocument)
    return (
      <div ref={root} className="knowledge-documents settings-page-content">
        {removalsPanel}
        <DocumentPage
          key={openDocument}
          id={openDocument}
          at={citedPlace(search)}
          changes={changes}
          underWay={underWay}
          onBack={phone ? undefined : closeDocument}
          onRemove={
            removals
              ? (item) =>
                  void remove(item.id, item.name, listOnlyDocument(item))
              : undefined
          }
          onRetry={queue ? retry : undefined}
          retry={retries[openDocument]}
        />
      </div>
    );
  return (
    <div
      ref={root}
      className="knowledge-documents settings-page-content"
      aria-label="Documents"
      role="region"
    >
      {empty && <DocumentsIntro memoryOff={settings.memoryOff} />}
      {uploads && (
        <DocumentUploadPanel
          owner={uploads}
          onStaged={loadQueue}
          // One list, one action (F26): the model that reads them sits beside "Add and read".
          modelControl={modelControl}
          onAddAndProcess={
            // What the button said when it was pressed: "Add and make searchable" is no
            // go-ahead to read, also when memory came on elsewhere since.
            processing && queue
              ? (id) => addAndRead(id, !settings.memoryOff)
              : undefined
          }
          onView={showList}
          compact={phone && !empty}
          memoryOff={settings.memoryOff}
        />
      )}
      <div className="knowledge-documents-list" data-documents-list>
        {queue && (
          <DocumentQueuePanel
            owner={queue}
            onProcess={
              processing ? (batch) => processBatch(batch, true) : undefined
            }
            memoryOff={settings.memoryOff}
          />
        )}
        {processingSelectionError && (
          <p role="alert" className="settings-divided document-queue-note">
            {processingSelectionError}
          </p>
        )}
        {processing && (
          <DocumentProcessingPanel
            owner={processing}
            conversationTitle={(id) =>
              state.conversations
                .find((conversation) => conversation.id === id)
                ?.title.trim() || undefined
            }
            onAdmitted={loadQueue}
            model={settings.documents?.processing_model ?? ''}
            modelControl={
              models.some((model) => model.available) && modelControl
            }
          />
        )}
        {removalsPanel}
        {scopeName && (
          <p className="knowledge-documents-scope">Documents in {scopeName}</p>
        )}
        {/* Kept while the library is empty, so it reads itself again when a file lands. */}
        <div hidden={empty}>
          <DocumentsCatalog
            key={`${session}:${scope}`}
            load={load}
            changes={changes}
            onLoaded={loaded}
            onRemove={(id, label, { listOnly }) =>
              void remove(id, label, listOnly)
            }
            onRetry={queue ? retry : undefined}
            retries={retries}
            pageOf={pageOf}
            searchModel={
              <AppLink className="settings-link" to={SEARCH_MODEL_HREF}>
                Get the search model
              </AppLink>
            }
          />
        </div>
      </div>
      {/* It removes the whole library's, so it never sits under one project's or General's. */}
      {removals && !empty && !scope && (
        <div className="knowledge-documents-foot">
          <Button
            variant="ghost"
            className="danger-text"
            disabled={counting}
            onClick={() => void removeAll()}
          >
            Remove all documents…
          </Button>
          {countProblem && (
            <p role="alert" className="document-queue-note">
              {countProblem}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

/**
 * Review › documents that need the person: the ones Row-Bot couldn't read,
 * each with Retry. Renders nothing while none do.
 */
export function KnowledgeDocumentsReview({
  scope,
  onOpen,
}: KnowledgeDocumentsProps & {
  /** Show Documents in place; without it, a link does. */
  onOpen?: () => void;
}) {
  const { controller, documentQueueOwner, documentProcessingOwner } =
    useRuntime();
  const navigate = useNavigate();
  const queue = documentQueueOwner?.get();
  const processing = documentProcessingOwner?.get();
  const { retries, say, retry: retryDocument } = useRetryDocument();
  const retry = async (owner: QueueOwner, item: Summary) => {
    const waiting = await retryDocument(owner, item);
    setReads((value) => value + 1);
    if (!waiting || !processing) return;
    try {
      selectBatch(processing, waiting);
    } catch {
      say(item.id, {
        problem:
          'Another upload is being started. Finish that in Documents, then start this one there.',
      });
      return;
    }
    // Its question is in Documents.
    if (await goOnOrAsk(processing))
      (onOpen ?? (() => void navigate(KNOWLEDGE_DOCUMENTS_HREF)))();
  };
  const [failed, setFailed] = useState<readonly Summary[]>([]);
  // Those past the first page: Documents lists them all.
  const [more, setMore] = useState(0);
  const [reads, setReads] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    void controller
      .savedDocuments('', 'failed', undefined, abort.signal, scope)
      .then(
        (page) => {
          if (abort.signal.aborted) return;
          setFailed(page.items);
          setMore(page.next_cursor ? (page.total ?? 0) - page.items.length : 0);
        },
        () => undefined,
      );
    return () => abort.abort();
  }, [controller, scope, reads]);
  if (!failed.length) return null;
  return (
    <section
      className="knowledge-documents-review"
      aria-label="Documents that need you"
    >
      <h3>Documents that need you</h3>
      <ul>
        {failed.map((item) => (
          <li key={item.id}>
            <span>
              <strong>{item.name}</strong>
              <small>{documentState(item)}</small>
              {retries[item.id]?.problem && (
                <small role="alert">{retries[item.id]?.problem}</small>
              )}
            </span>
            {queue && (
              <Button
                variant="ghost"
                className="settings-link"
                aria-label={`Retry ${item.name}`}
                disabled={retries[item.id]?.busy}
                aria-busy={retries[item.id]?.busy || undefined}
                onClick={() => void retry(queue, item)}
              >
                Retry
              </Button>
            )}
          </li>
        ))}
      </ul>
      {more > 0 && (
        <p>
          And {plural(more, 'more document', 'more documents')} Row-Bot couldn't
          read.
        </p>
      )}
      {onOpen ? (
        <Button variant="ghost" className="settings-link" onClick={onOpen}>
          Open Documents
        </Button>
      ) : (
        <AppLink to={KNOWLEDGE_DOCUMENTS_HREF}>Open Documents</AppLink>
      )}
    </section>
  );
}

const NO_MATCHES: readonly KnowledgeDocumentMatch[] = [];

/** The documents in scope whose names match the header search (two letters or more). */
export function useDocumentMatches(
  query: string,
  scope: string,
): readonly KnowledgeDocumentMatch[] {
  const { controller } = useRuntime();
  const [matches, setMatches] =
    useState<readonly KnowledgeDocumentMatch[]>(NO_MATCHES);
  const term = query.trim();
  useEffect(() => {
    if (term.length < 2) {
      setMatches(NO_MATCHES);
      return;
    }
    const abort = new AbortController();
    const timer = window.setTimeout(() => {
      void controller
        .savedDocuments(term, undefined, undefined, abort.signal, scope)
        .then(
          (page) => {
            if (abort.signal.aborted) return;
            setMatches(
              page.items
                .filter((item) => item.record_state !== 'removed')
                .slice(0, 8)
                .map((item) => ({
                  id: item.id,
                  name: item.name,
                  meta: documentState(item),
                })),
            );
          },
          () => {
            if (!abort.signal.aborted) setMatches(NO_MATCHES);
          },
        );
    }, 200);
    return () => {
      window.clearTimeout(timer);
      abort.abort();
    };
  }, [controller, term, scope]);
  return matches;
}
