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
import { useSearchParams } from 'react-router-dom';
import { lastKnown } from '../../api/behind-page';
import { clientError } from '../../api/errors';
import type { DocumentSummaryPage } from '../../api/types';
import { useClientState, useRuntime } from '../../runtime';
import { AppLink } from '../../ui/app-link';
import { usePhone } from '../../ui/on-your-computer';
import { useNotify, useOptionalOverlay } from '../../ui/overlays';
import { Button } from '../../ui/primitives';
import { plural } from './home-format';
import {
  DocumentProcessingPanel,
  SETTINGS_PROCESSING_SCOPE,
  type DocumentProcessingOwner,
} from '../knowledge/DocumentProcessingPanel';
import { DocumentQueuePanel } from '../knowledge/DocumentQueuePanel';
import UnfinishedRemovals, {
  type DocumentRemoved,
} from '../knowledge/DocumentRemovals';
import { DocumentUploadPanel } from '../knowledge/DocumentUploadPanel';
import DocumentsCatalog, {
  documentState,
  listOnlyDocument,
} from '../knowledge/DocumentsCatalog';
import DocumentPage, { citedPlace } from './DocumentPage';
import {
  batchTitle,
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

/**
 * Read a document again from its row: its upload's files are opened in the
 * queue above (where its progress then shows), and its job's reviewed retry
 * runs. A failure says why in the queue.
 */
async function retryDocument(queue: QueueOwner, item: Summary) {
  try {
    if (item.batch_id) await queue.session.openBatch(item.batch_id);
    await queue.session.start('document.job.retry', item.id);
  } catch {
    /* The queue shows the recoverable error. */
  }
}

/** Where the vault's copy of a document from before 4.6.0 goes: Row-Bot can't tell if it was edited, so it never deletes it. */
const OLD_COPIES = 'raw/.row-bot-retired';

/** What a finished removal did, and where a copy went that only the person deletes. */
function removedWords({ label, outcome }: DocumentRemoved) {
  if (!outcome.removed)
    return `${label} had nothing to remove: it never reached search.`;
  const memories = outcome.derived_entities_removed;
  const all = outcome.document_id === null;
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
  return `Removed ${label}${memories ? ` and ${plural(memories, 'memory', 'memories')} from ${all ? 'them' : 'it'}` : ''}.${aside}${shared}`;
}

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

/**
 * "Add and read" (C1): the press is the person's go-ahead, so once the check
 * of the upload it named says everything stays on this computer, reading
 * starts without a second press. A cloud model, or any other upload, still
 * waits for Start reading. Set `.current` to the upload's id to arm it once.
 */
export function useStartWhenLocal(
  processing: DocumentProcessingOwner | undefined,
) {
  const armed = useRef('');
  useEffect(() => {
    if (!processing) return;
    const check = () => {
      const snapshot = processing.getSnapshot();
      const review = snapshot.review;
      if (
        !armed.current ||
        !review ||
        review.batch_id !== armed.current ||
        snapshot.busy ||
        snapshot.original
      )
        return;
      armed.current = '';
      if (
        !review.memory_off && // It won't be read, so the person is told first.
        review.chat.execution_location === 'local' &&
        review.embedding.execution_location === 'local'
      )
        void processing.confirm().catch(() => undefined);
    };
    return processing.subscribe(check);
  }, [processing]);
  return armed;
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

  const startWhenLocal = useStartWhenLocal(processing);

  const remove = (id: string, label: string, listOnly: boolean) =>
    overlay?.open({
      kind: 'alert',
      title: `Remove ${label}?`,
      description: listOnly
        ? 'It never reached search, so it only leaves this list. If Row-Bot has a copy of the file, it keeps it for 30 days, then deletes it.'
        : id.startsWith('legacy:') // The list's id for one from before 4.6.0.
          ? `It leaves search, and the memories Row-Bot took from it are deleted. If your wiki vault has a copy of the file, Row-Bot moves it to the vault's ${OLD_COPIES} folder, where it stays until you delete it.`
          : 'It leaves search, and the memories Row-Bot took from it are deleted. Row-Bot keeps a copy for 30 days, then deletes it. Settings › Storage can delete it sooner.',
      confirmLabel: 'Remove',
      onConfirm: () => void removals?.remove(id, label),
    });
  const retry = (item: Summary) => {
    if (!queue) return;
    void retryDocument(queue, item).then(() => {
      loadQueue();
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
        count === 1
          ? 'It leaves search, and the memories Row-Bot took from it are deleted.'
          : 'They leave search, and the memories Row-Bot took from them are deleted.',
        old < count &&
          (count === 1
            ? 'Row-Bot keeps a copy for 30 days, then deletes it. Settings › Storage can delete it sooner.'
            : 'Row-Bot keeps copies for 30 days, then deletes them. Settings › Storage can delete them sooner.'),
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
    batch: Parameters<typeof batchTitle>[0] & { revision: string },
  ) => {
    try {
      processing?.select(
        SETTINGS_PROCESSING_SCOPE,
        batch.id,
        batch.revision,
        batchTitle(batch),
      );
      setProcessingSelectionError('');
    } catch {
      setProcessingSelectionError(
        'Check processing before choosing another batch.',
      );
    }
  };
  // "Add and read" (F26): once the queue lists the new batch, open its
  // processing review. The queue is already being read again for the upload,
  // so wait for that read rather than starting a second one.
  const processWhenListed = (batchId: string) => {
    if (!queue) return;
    // What the button said when it was pressed. "Add and make searchable" is no
    // go-ahead to read, also when memory came on elsewhere since: it only asks.
    const mayRead = !settings.memoryOff;
    const listed = () =>
      queue.session
        .getSnapshot()
        .batches?.items.find((item) => item.id === batchId);
    let done = false;
    let again: number | undefined;
    let stop = () => {};
    const finish = () => {
      done = true;
      window.clearTimeout(again);
      stop();
    };
    const open = () => {
      if (done) return true;
      const batch = listed();
      if (!batch) return false;
      // A batch still staging gets a new revision when it settles, so its
      // review would be refused as "the documents list changed" (B421). The
      // queue doesn't poll a staging batch, so read it again until it settles.
      if (batch.status === 'staging') {
        again ??= window.setTimeout(() => {
          again = undefined;
          if (!done) void queue.session.load().catch(() => undefined);
        }, 1_000);
        return false;
      }
      finish();
      if (mayRead) startWhenLocal.current = batch.id;
      processBatch(batch);
      return true;
    };
    if (open()) return;
    stop = queue.session.subscribe(() => void open());
    void queue.session.load().catch(() => undefined);
    window.setTimeout(finish, 30_000);
  };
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
        notify(removedWords(removed));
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
          onBack={phone ? undefined : closeDocument}
          onRemove={
            removals
              ? (item) => remove(item.id, item.name, listOnlyDocument(item))
              : undefined
          }
          onRetry={queue ? retry : undefined}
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
          onAddAndProcess={processing && queue ? processWhenListed : undefined}
          onView={showList}
          compact={phone && !empty}
          memoryOff={settings.memoryOff}
        />
      )}
      <div className="knowledge-documents-list" data-documents-list>
        {queue && (
          <DocumentQueuePanel
            owner={queue}
            onProcess={processing ? processBatch : undefined}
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
            onRemove={(id, label, { listOnly }) => remove(id, label, listOnly)}
            onRetry={queue ? retry : undefined}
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
  const { controller, documentQueueOwner } = useRuntime();
  const queue = documentQueueOwner?.get();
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
            </span>
            {queue && (
              <Button
                variant="ghost"
                className="settings-link"
                aria-label={`Retry ${item.name}`}
                onClick={() =>
                  void retryDocument(queue, item).then(() =>
                    setReads((value) => value + 1),
                  )
                }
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
