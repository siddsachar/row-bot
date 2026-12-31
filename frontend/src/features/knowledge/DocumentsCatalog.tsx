import {
  Fragment,
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { FileText, Trash2 } from 'lucide-react';
import type { DocumentSummaryPage } from '../../api/types';
import { Button, IconButton, Select, type Tone } from '../../ui/primitives';
import { AppLink } from '../../ui/app-link';
import { absoluteTime, relativeTime } from '../../ui/format';
import { plural } from '../home/home-format';
import { documentFailure } from './document-words';
import { SavedCatalog, type SavedLoader } from '../settings/KnowledgeCatalog';

type DocumentSummary = DocumentSummaryPage['items'][number];

const statuses: Record<string, string> = {
  staging: 'Uploading',
  queued: 'Queued',
  indexing: 'Reading',
  searchable: 'Searchable',
  extracting: 'Finding knowledge',
  completed: 'Read in full',
  failed: "Couldn't read",
  cancelled: 'Cancelled',
  skipped_duplicate: 'Skipped duplicate',
  removed: 'Removed',
  unknown: 'Unknown',
};
/** A document's dot: working (pulses), ready, failed or stopped. */
const statusTones: Record<string, Tone> = {
  staging: 'info',
  queued: 'info',
  indexing: 'info',
  extracting: 'info',
  searchable: 'success',
  completed: 'success',
  failed: 'danger',
};
const working = new Set(['staging', 'queued', 'indexing', 'extracting']);
const finishedUnsearchable = new Set([
  'failed',
  'cancelled',
  'skipped_duplicate',
]);
/**
 * The search model isn't there (or isn't usable): the document waits for it,
 * and the row says so with the way to get it, not as a reading failure.
 */
const SEARCH_MODEL_CODES = new Set([
  'local_model_missing',
  'search_model_missing',
  'search_key_missing',
]);
export function waitsForSearchModel(item: DocumentSummary) {
  return (
    item.status === 'failed' &&
    item.record_state !== 'removed' &&
    SEARCH_MODEL_CODES.has(item.error_code ?? '')
  );
}

/** How many documents there are; what is only history in the list is told apart (U87). */
function countWords(items: readonly DocumentSummary[]) {
  const gone = items.filter(
    (item) =>
      item.record_state === 'removed' || item.status === 'skipped_duplicate',
  ).length;
  const there = plural(items.length - gone, 'document');
  return gone ? `${there} · ${gone} removed or skipped` : there;
}

/** A row's state in a few words (section 3.3): Queued, Reading 12 of 41, Read in full… */
export function documentState(item: DocumentSummary) {
  if (item.record_state === 'removed') return statuses.removed;
  // A reviewed upload waits until the person starts reading it (5.6 P4).
  if (item.waiting) return 'Not read yet';
  if (waitsForSearchModel(item)) return 'Waiting for the search model';
  // Its name is all those versions kept, so there is no reading state to show.
  if (item.id.startsWith('legacy:')) return 'Added before 4.6.0';
  // Clear finished took its upload; its record says when it was read in full.
  if (item.record_state === 'record_only' && item.updated_at)
    return statuses.completed;
  const counted = (
    label: string,
    current: number | null,
    total: number | null,
  ) =>
    total
      ? `${label} ${(current ?? 0).toLocaleString()} of ${total.toLocaleString()}`
      : label;
  if (item.status === 'indexing')
    return counted('Reading', item.index_current, item.index_total);
  if (item.status === 'extracting')
    return counted(
      'Finding knowledge',
      item.extraction_current,
      item.extraction_total,
    );
  return statuses[item.status] ?? statuses.unknown;
}

/** Only the saved states a person can act on get a sentence. */
const recordNotes: Record<string, string> = {
  removed: 'Removed from search. Its history is kept.',
  partial:
    "Row-Bot couldn't confirm this file finished. Try it again, or remove it.",
};
/** How often the list reads itself again while documents are being added. */
export const DOCUMENTS_POLL_MS = 3000;

function progress(label: string, current: number | null, total: number | null) {
  if (!total) return null;
  return (
    <>
      <dt>{label}</dt>
      <dd>
        {(current ?? 0).toLocaleString()} of {total.toLocaleString()}
      </dd>
    </>
  );
}

/** The open projects whose chats search a document (5.6 P4): one quiet line, each a link. */
export function DocumentProjects({
  projects,
}: {
  projects: NonNullable<DocumentSummary['projects']>;
}) {
  const label = projects.length === 1 ? 'In project' : 'In projects';
  return (
    <span
      className="settings-document-projects"
      title={`${label}: ${projects.map((project) => project.name).join(', ')}`}
    >
      {label}:{' '}
      {projects.map((project, index) => (
        <Fragment key={project.id}>
          {index > 0 && ', '}
          <AppLink to={`/projects/${encodeURIComponent(project.id)}`}>
            {project.name}
          </AppLink>
        </Fragment>
      ))}
    </span>
  );
}

/** Never reached search: Remove only takes it off this list. */
export function listOnlyDocument(item: DocumentSummary) {
  return (
    item.record_state === 'job_only' && finishedUnsearchable.has(item.status)
  );
}

/** A Retry pressed on a document: under way, or why it didn't happen. */
export type DocumentRetry = { busy?: boolean; problem?: string };

/**
 * Knowledge › Documents, the list (B258, C1): one row per document with
 * its status as a dot and words, why it stopped when it did, details on
 * demand and Remove as an icon. While documents are being added the list
 * reads itself again, so their states move on without a refresh.
 */
export default function DocumentsCatalog({
  load,
  changes,
  onRemove,
  onRetry,
  retries,
  pageOf,
  searchModel,
  onLoaded,
}: {
  load: SavedLoader<DocumentSummaryPage>;
  /** Counts up when the documents changed elsewhere on the page. */
  changes?: number;
  onRemove?: (
    id: string,
    label: string,
    options: { listOnly: boolean },
  ) => void;
  /** Read a document that couldn't be read again (its job's reviewed retry). */
  onRetry?: (item: DocumentSummary) => void;
  /** Where a Retry pressed here stands, by document. */
  retries?: Readonly<Record<string, DocumentRetry>>;
  /** The address of a document's own page (C2): its name links there. */
  pageOf?: (item: DocumentSummary) => string;
  /** Where to get the search model, for documents waiting for it. */
  searchModel?: ReactNode;
  /** Each first page read, unfiltered or not: the view's empty state follows it. */
  onLoaded?: (
    page: DocumentSummaryPage,
    filter: { query?: string; status?: string },
  ) => void;
}) {
  // Newer saved states for the rows on show, read while work is active.
  const [fresh, setFresh] = useState<ReadonlyMap<string, DocumentSummary>>(
    () => new Map(),
  );
  const [active, setActive] = useState(false);
  const shown = useRef<{ query?: string; status?: string } | null>(null);
  const loaded = useRef(onLoaded);
  useEffect(() => {
    loaded.current = onLoaded;
  });
  const observed = useCallback<SavedLoader<DocumentSummaryPage>>(
    async (query, status, cursor, signal) => {
      const page = await load(query, status, cursor, signal);
      if (!cursor) {
        shown.current = { query, status };
        loaded.current?.(page, { query, status });
        setFresh(new Map());
        setActive(page.items.some((item) => working.has(item.status)));
      }
      return page;
    },
    [load],
  );
  useEffect(() => {
    if (!active) return;
    const abort = new AbortController();
    const timer = setInterval(() => {
      const filter = shown.current;
      if (!filter) return;
      load(filter.query, filter.status, undefined, abort.signal).then(
        (page) => {
          if (abort.signal.aborted) return;
          setFresh(new Map(page.items.map((item) => [item.id, item])));
          setActive(page.items.some((item) => working.has(item.status)));
        },
        () => {
          if (!abort.signal.aborted) setActive(false);
        },
      );
    }, DOCUMENTS_POLL_MS);
    return () => {
      clearInterval(timer);
      abort.abort();
    };
  }, [active, load]);
  return (
    <SavedCatalog
      title="Your documents"
      noun="documents"
      load={observed}
      changes={changes}
      headless
      count={countWords}
      description="Saved document and ingestion records."
      filter={(selected, change) => (
        <Select
          aria-label="Saved document status"
          value={selected}
          onChange={(event) => change(event.target.value)}
        >
          <option value="">All statuses</option>
          {Object.entries(statuses).map(([value, label]) => (
            <option value={value} key={value}>
              {label}
            </option>
          ))}
        </Select>
      )}
      renderItems={(page) => (
        <ul className="settings-results settings-document-results">
          {page.items.map((saved) => {
            const item = fresh.get(saved.id) ?? saved;
            const note = recordNotes[item.record_state];
            // Removed: its history stays listed, but it isn't Completed and there's nothing left to remove (S5),
            // nor to try again.
            const removed = item.record_state === 'removed';
            const waitsForModel = waitsForSearchModel(item);
            const failure =
              !removed &&
              !waitsForModel &&
              documentFailure(item.status, item.error_code);
            const retry =
              onRetry &&
              !removed &&
              item.status === 'failed' &&
              item.record_state !== 'record_only';
            return (
              <li
                className="settings-document-result settings-divided"
                data-document-id={item.id}
                key={item.id}
              >
                <span className="settings-row-icon" data-tone="1" aria-hidden>
                  <FileText size={16} aria-hidden />
                </span>
                <div className="settings-document-body">
                  {pageOf && !listOnlyDocument(item) ? (
                    <AppLink
                      className="settings-document-name"
                      to={pageOf(item)}
                    >
                      {item.name}
                    </AppLink>
                  ) : (
                    <span className="settings-document-name">{item.name}</span>
                  )}
                  <details>
                    <summary>
                      <span
                        className="status-indicator"
                        data-tone={
                          removed || item.waiting
                            ? undefined
                            : waitsForModel
                              ? 'warning'
                              : statusTones[item.status]
                        }
                      >
                        <span
                          className="status-indicator-dot"
                          data-pulse={
                            working.has(item.status) && !item.waiting
                              ? 'true'
                              : undefined
                          }
                          aria-hidden
                        />
                        <span>{documentState(item)}</span>
                      </span>
                      {item.updated_at ? (
                        <small>
                          <time
                            dateTime={item.updated_at}
                            title={absoluteTime(item.updated_at)}
                          >
                            {relativeTime(item.updated_at)}
                          </time>
                        </small>
                      ) : null}
                      {failure && (
                        <span className="settings-document-reason">
                          {failure}
                        </span>
                      )}
                      {waitsForModel && (
                        <span className="settings-document-reason">
                          Row-Bot needs its search model to read this. Get it,
                          then press Retry.
                        </span>
                      )}
                    </summary>
                    <div className="settings-document-detail">
                      {item.truncated && (
                        <p className="muted">This name is shortened.</p>
                      )}
                      {note && <p>{note}</p>}
                      {listOnlyDocument(item) && (
                        <p className="muted">
                          It never reached search. Remove takes it off this
                          list.
                        </p>
                      )}
                      <dl>
                        {progress('Read', item.index_current, item.index_total)}
                        {progress(
                          'Knowledge found',
                          item.extraction_current,
                          item.extraction_total,
                        )}
                        <dt>Updated</dt>
                        <dd>
                          {item.updated_at
                            ? absoluteTime(item.updated_at) || item.updated_at
                            : 'Unknown'}
                        </dd>
                      </dl>
                    </div>
                  </details>
                  {/* Links stay out of the summary: a control can't hold another. */}
                  {item.projects?.length ? (
                    <DocumentProjects projects={item.projects} />
                  ) : null}
                  {waitsForModel && searchModel}
                  {retry && retries?.[item.id]?.problem && (
                    <span role="alert" className="settings-document-problem">
                      {retries[item.id]?.problem}
                    </span>
                  )}
                </div>
                <div className="settings-document-actions">
                  {retry && (
                    <Button
                      variant="ghost"
                      className="settings-link"
                      aria-label={`Retry ${item.name}`}
                      disabled={retries?.[item.id]?.busy}
                      aria-busy={retries?.[item.id]?.busy || undefined}
                      onClick={() => onRetry(item)}
                    >
                      Retry
                    </Button>
                  )}
                  {onRemove && !removed && (
                    <IconButton
                      size="sm"
                      label={`Remove ${item.name}`}
                      onClick={() =>
                        onRemove(item.id, item.name, {
                          listOnly: listOnlyDocument(item),
                        })
                      }
                    >
                      <Trash2 size={15} aria-hidden />
                    </IconButton>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    />
  );
}
