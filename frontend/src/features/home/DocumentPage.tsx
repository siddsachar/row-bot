import {
  useCallback,
  useContext,
  useEffect,
  useRef,
  useSyncExternalStore,
  useState,
  type ReactNode,
} from 'react';
import {
  ArrowLeft,
  MessageSquarePlus,
  Pencil,
  RotateCcw,
  Trash2,
} from 'lucide-react';
import { clientError } from '../../api/errors';
import type { DocumentDetail } from '../../api/types';
import { useRuntime } from '../../runtime';
import { absoluteTime, relativeTime } from '../../ui/format';
import { Button, IconButton } from '../../ui/primitives';
import { formatBytes } from '../shell/MediaPreview';
import { modelRefName } from '../shell/model-choices';
import { WorkspaceActionsContext } from '../shell/workspace-actions';
import {
  DocumentProjects,
  documentState,
  listOnlyDocument,
  type DocumentRetry,
} from '../knowledge/DocumentsCatalog';
import { documentFailure } from '../knowledge/document-words';
import { whereItReads } from '../knowledge/reading-place';
import './document-page.css';

type Summary = NonNullable<DocumentDetail['document']>;
type Lists = Pick<DocumentDetail, 'sections' | 'facts'>;
type Part = keyof Lists;

const EMPTY = {
  schema_version: 1 as const,
  revision: '',
  items: [],
  total: null,
  next_cursor: null,
  availability: 'available' as const,
};
const NOTHING: Lists = { sections: EMPTY, facts: EMPTY };

/** A list with its next page after it. */
function joined<P extends { items: unknown[]; next_cursor: string | null }>(
  list: P,
  next: P,
): P {
  return {
    ...list,
    items: [...list.items, ...next.items],
    next_cursor: next.next_cursor,
  };
}

/** Read again while a document is being read, so its page follows along. */
const WORKING = new Set(['staging', 'queued', 'indexing', 'extracting']);
export const FOLLOW_MS = 3000;
const RETRY_MAX_MS = 30_000;

/** "Read with qwen3.8:27b on this computer" (C2): only when its processing recorded the model, and
 * where it ran only when Row-Bot knows. The person's own server is named, never called the cloud. */
export function readWithWords(reader: DocumentDetail['read_with']) {
  if (!reader) return '';
  return `Read with ${modelRefName(reader.model_ref)} ${whereItReads(reader)}`.trimEnd();
}

function fileWords(detail: DocumentDetail) {
  const parts = [
    detail.extension.replace(/^\./, '').toUpperCase(),
    detail.size_bytes != null ? formatBytes(detail.size_bytes) : '',
  ];
  return parts.filter(Boolean).join(' · ');
}

/** Where an answer's citation points (H5): `&page=3` of a PDF, or `&part=7` of another file. */
export type CitedPlace = { page?: number; part?: number };

export function citedPlace(search: URLSearchParams): CitedPlace {
  const page = search.get('page') ?? '';
  const part = search.get('part') ?? '';
  if (/^[1-9]\d{0,6}$/.test(page)) return { page: Number(page) };
  if (/^\d{1,7}$/.test(part)) return { part: Number(part) };
  return {};
}

/** The words the citation points at, first on the page. Keyed by its place, so
 * one place's words never stand under another's title. */
function CitedPassage({ id, page, part }: { id: string } & CitedPlace) {
  const { controller } = useRuntime();
  const [found, setFound] = useState<{ text: string; truncated: boolean }>();
  const [failed, setFailed] = useState(false);
  const [trying, setTrying] = useState(false);
  const [tries, setTries] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    controller
      .documentPassage(id, { page, part }, abort.signal)
      .then((read) => {
        if (!abort.signal.aborted) setFound(read);
      })
      .catch(() => {
        if (abort.signal.aborted) return;
        setFailed(true);
        setTrying(false);
      });
    return () => abort.abort();
  }, [controller, id, page, part, tries]);
  return (
    <PagePart title={page ? `Page ${page}` : 'Cited passage'}>
      {found?.text ? (
        <p className="document-page-passage" tabIndex={0}>
          {found.text}
          {found.truncated ? '…' : ''}
        </p>
      ) : found ? (
        <p className="muted">
          {page
            ? `Row-Bot has no text for page ${page}.`
            : "This passage isn't in the document any more."}
        </p>
      ) : failed ? (
        <div className="document-page-unread">
          <p role="alert">
            {page
              ? `Row-Bot couldn't read page ${page} right now.`
              : "Row-Bot couldn't read this passage right now."}
          </p>
          <Button
            variant="secondary"
            className="small"
            disabled={trying}
            onClick={() => {
              setTrying(true);
              setTries((value) => value + 1);
            }}
          >
            {trying ? 'Trying…' : 'Try again'}
          </Button>
        </div>
      ) : (
        <p className="muted">Finding it…</p>
      )}
    </PagePart>
  );
}

const unchanging = () => () => {};

/**
 * A document's own page (5.6 C2), at `/?tab=knowledge&view=documents&doc=<id>`:
 * what it is, who read it, the summary Row-Bot wrote, its sections and the
 * facts found in it, with Ask about this, Retry and Remove. Read only: every
 * change goes through the actions the library already reviews.
 */
export default function DocumentPage({
  id,
  at = {},
  changes = 0,
  underWay = [],
  onBack,
  onRemove,
  onRetry,
  retry,
}: {
  id: string;
  /** The passage a citation opened it at (H5). */
  at?: CitedPlace;
  /** Counts up when the documents changed elsewhere on the page. */
  changes?: number;
  /** The uploads being read: searchable is then only a step on the way for their documents. */
  underWay?: string[];
  /** Left out where the screen around it has the way back (a phone). */
  onBack?: () => void;
  onRemove?: (item: Summary) => void;
  onRetry?: (item: Summary) => void;
  /** Where a Retry pressed here stands. */
  retry?: DocumentRetry;
}) {
  const { controller, knowledgeOwner } = useRuntime();
  const editor = knowledgeOwner?.get();
  const workspace = useContext(WorkspaceActionsContext);
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const [problem, setProblem] = useState('');
  const [lists, setLists] = useState<Lists>(NOTHING);
  // What is on the page, for a read that starts later than it was drawn.
  const shown = useRef<Lists>(NOTHING);
  const [more, setMore] = useState<Part | ''>('');
  const [tick, setTick] = useState(0);
  // Reads that failed in a row: the page tries again by itself, more slowly.
  const [failures, setFailures] = useState(0);

  /** One read of the page, with as much of each list as is asked for (by default, as is open). */
  const readPage = useCallback(
    async (signal?: AbortSignal, want?: Partial<Record<Part, number>>) => {
      const read = await controller.documentDetail(
        id,
        undefined,
        undefined,
        signal,
      );
      if (!read || signal?.aborted) return;
      const next: Lists = { sections: read.sections, facts: read.facts };
      for (const part of ['sections', 'facts'] as const) {
        const open = shown.current[part];
        const pages = want?.[part] ?? 0;
        // Nothing changed: keep what the person opened as it is.
        if (!pages && open.revision === read[part].revision) {
          if (open.items.length) next[part] = open as never;
          continue;
        }
        const length = Math.max(pages, open.items.length);
        while (next[part].next_cursor && next[part].items.length < length) {
          const cursor = next[part].next_cursor;
          const rest = await controller.documentDetail(
            id,
            part === 'sections' ? cursor : undefined,
            part === 'facts' ? cursor : undefined,
            signal,
          );
          if (!rest || signal?.aborted) return;
          next[part] = joined(next[part], rest[part]) as never;
        }
      }
      shown.current = next;
      setLists(next);
      setDetail(read);
      setProblem('');
      setFailures(0);
    },
    [controller, id],
  );

  useEffect(() => {
    const abort = new AbortController();
    readPage(abort.signal).catch((error: unknown) => {
      if (abort.signal.aborted) return;
      setProblem(clientError(error).message);
      setFailures((value) => value + 1);
    });
    return () => abort.abort();
  }, [readPage, changes, tick]);

  const working = Boolean(
    detail?.document &&
    (WORKING.has(detail.document.status) ||
      (detail.document.status === 'searchable' &&
        underWay.includes(detail.document.batch_id ?? ''))) &&
    !detail.document.waiting,
  );
  useEffect(() => {
    if (!working && !failures) return;
    const timer = window.setTimeout(
      () => setTick((value) => value + 1),
      Math.min(FOLLOW_MS * 2 ** Math.max(0, failures - 1), RETRY_MAX_MS),
    );
    return () => window.clearTimeout(timer);
  }, [working, detail, failures]);

  // The summary or a fact was open for editing: what was saved shows here too (U87).
  const editing = useSyncExternalStore(editor?.subscribe ?? unchanging, () =>
    Boolean(editor?.selected()),
  );
  const wasEditing = useRef(editing);
  useEffect(() => {
    if (wasEditing.current && !editing) setTick((value) => value + 1);
    wasEditing.current = editing;
  }, [editing]);

  const showMore = async (part: Part) => {
    const from = shown.current[part];
    if (!from.next_cursor || more) return;
    setMore(part);
    try {
      const read = await controller.documentDetail(
        id,
        part === 'sections' ? from.next_cursor : undefined,
        part === 'facts' ? from.next_cursor : undefined,
      );
      if (!read) return;
      // The page read itself again meanwhile: its lists are the newer ones.
      if (
        shown.current[part] === from &&
        read[part].revision === from.revision
      ) {
        shown.current = {
          ...shown.current,
          [part]: joined(from, read[part]),
        };
        setLists(shown.current);
      } else await readPage(undefined, { [part]: from.items.length + 1 });
    } catch (error) {
      // The list changed since this page of it: read it again, that much longer.
      if (clientError(error).code === 'cursor_expired')
        await readPage(undefined, { [part]: from.items.length + 1 }).catch(
          (again: unknown) => setProblem(clientError(again).message),
        );
      else setProblem(clientError(error).message);
    } finally {
      setMore('');
    }
  };

  const back = onBack && (
    <Button variant="ghost" className="document-page-back" onClick={onBack}>
      <ArrowLeft size={16} aria-hidden />
      Documents
    </Button>
  );
  if (!detail)
    return (
      <section className="document-page" aria-label="Document" aria-busy>
        {back}
        {problem ? (
          <p role="alert">
            This document's page couldn't be opened: {problem} Row-Bot tries
            again by itself.
          </p>
        ) : (
          <p className="muted">Reading the document…</p>
        )}
      </section>
    );
  const item = detail.document;
  if (!item)
    return (
      <section className="document-page" aria-label="Document">
        {back}
        <p>
          {detail.availability === 'unavailable'
            ? "Your documents couldn't be read just now. Try again in a moment."
            : "This document isn't in Knowledge. It may have been removed."}
        </p>
      </section>
    );

  const removed = item.record_state === 'removed';
  const failure = documentFailure(item.status, item.error_code);
  const file = fileWords(detail);
  const added = detail.created_at;
  // Before 5.6, Clear finished took a document's sections with its upload.
  const cleared =
    item.record_state === 'record_only' && !item.id.startsWith('legacy:');
  const { sections, facts } = lists;
  const readWith = readWithWords(detail.read_with);
  const ask = workspace?.newChat;

  return (
    <section className="document-page" aria-label={item.name}>
      {back}
      <header className="document-page-head">
        <div>
          <h2>{item.name}</h2>
          <p className="document-page-meta">
            <span>{documentState(item)}</span>
            {file && <span>{file}</span>}
            {added && (
              <span>
                Added{' '}
                <time dateTime={added} title={absoluteTime(added)}>
                  {relativeTime(added)}
                </time>
              </span>
            )}
            {!added && detail.completed_at && (
              <span>
                Read{' '}
                <time
                  dateTime={detail.completed_at}
                  title={absoluteTime(detail.completed_at)}
                >
                  {relativeTime(detail.completed_at)}
                </time>
              </span>
            )}
          </p>
          {readWith && <p className="document-page-meta">{readWith}</p>}
          {failure && <p className="document-page-reason">{failure}</p>}
          {retry?.problem && item.status === 'failed' && (
            <p role="alert" className="document-page-reason">
              {retry.problem}
            </p>
          )}
          {item.projects?.length ? (
            <DocumentProjects projects={item.projects} />
          ) : null}
        </div>
        <div
          className="document-page-actions"
          role="toolbar"
          aria-label="Document actions"
        >
          {ask && !removed && (
            <Button
              variant="secondary"
              className="small"
              onClick={() => ask('', { documents: [item.id] })}
            >
              <MessageSquarePlus size={16} aria-hidden />
              Ask about this
            </Button>
          )}
          {onRetry && item.status === 'failed' && !removed && (
            <IconButton
              label="Retry"
              disabled={retry?.busy}
              onClick={() => onRetry(item)}
            >
              <RotateCcw size={16} aria-hidden />
            </IconButton>
          )}
          {onRemove && !removed && (
            <IconButton label="Remove" onClick={() => onRemove(item)}>
              <Trash2 size={16} aria-hidden />
            </IconButton>
          )}
        </div>
      </header>

      {!removed && (at.page != null || at.part != null) && (
        <CitedPassage
          key={at.page != null ? `page-${at.page}` : `part-${at.part}`}
          id={item.id}
          {...at}
        />
      )}

      <PagePart
        title="Summary"
        action={
          editor && detail.summary_id ? (
            <IconButton
              size="sm"
              label="Edit summary"
              onClick={() => editor.open(detail.summary_id, item.name)}
            >
              <Pencil size={14} aria-hidden />
            </IconButton>
          ) : null
        }
      >
        {detail.summary ? (
          <p className="document-page-summary">
            {detail.summary}
            {detail.summary_truncated ? '…' : ''}
          </p>
        ) : (
          <p className="muted">
            {removed
              ? 'Its summary left with it.'
              : listOnlyDocument(item)
                ? 'It never reached search, so Row-Bot has nothing from it.'
                : item.status === 'completed'
                  ? 'Row-Bot has no summary of this document.'
                  : item.status === 'searchable'
                    ? 'This document is only searchable, so it has no summary.'
                    : 'Row-Bot writes a summary when it reads a document into Knowledge.'}
          </p>
        )}
      </PagePart>

      {sections.total ? (
        <PagePart title={`Sections · ${sections.total}`}>
          <ol className="document-page-sections">
            {sections.items.map((section) => (
              <li key={section.index} value={section.index + 1}>
                {section.summary}
                {section.truncated ? '…' : ''}
              </li>
            ))}
          </ol>
          {sections.next_cursor && (
            <Button
              variant="ghost"
              className="settings-link"
              disabled={more === 'sections'}
              onClick={() => void showMore('sections')}
            >
              Show more sections
            </Button>
          )}
        </PagePart>
      ) : cleared ? (
        <PagePart title="Sections">
          <p className="muted">
            Row-Bot's notes on each section went when its finished upload was
            cleared. The document is still in Knowledge.
          </p>
        </PagePart>
      ) : null}

      {facts.total ? (
        <PagePart title={`Facts found · ${facts.total}`}>
          <ul className="document-page-facts">
            {facts.items.map((fact) => (
              <li key={fact.id}>
                {editor ? (
                  <button
                    type="button"
                    className="document-page-fact"
                    aria-label={`Open ${fact.subject}`}
                    onClick={() => editor.open(fact.id)}
                  >
                    <strong>{fact.subject}</strong>
                    <span>{fact.description}</span>
                  </button>
                ) : (
                  <span className="document-page-fact">
                    <strong>{fact.subject}</strong>
                    <span>{fact.description}</span>
                  </span>
                )}
              </li>
            ))}
          </ul>
          {facts.next_cursor && (
            <Button
              variant="ghost"
              className="settings-link"
              disabled={more === 'facts'}
              onClick={() => void showMore('facts')}
            >
              Show more facts
            </Button>
          )}
        </PagePart>
      ) : null}
      {problem && <p role="alert">{problem}</p>}
    </section>
  );
}

function PagePart({
  title,
  action,
  children,
}: {
  title: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section className="document-page-part" aria-label={title}>
      <div className="document-page-part-head">
        <h3>{title}</h3>
        {action}
      </div>
      {children}
    </section>
  );
}
