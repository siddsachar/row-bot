import { useContext, useEffect, useState, type ReactNode } from 'react';
import {
  ArrowLeft,
  MessageSquarePlus,
  Pencil,
  RotateCcw,
  Trash2,
} from 'lucide-react';
import { clientError } from '../../api/errors';
import { currentPlace } from '../../api/place';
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
} from '../knowledge/DocumentsCatalog';
import { documentFailure } from '../knowledge/document-words';
import './document-page.css';

type Summary = NonNullable<DocumentDetail['document']>;
type Section = DocumentDetail['sections']['items'][number];
type Fact = DocumentDetail['facts']['items'][number];

/** Read again while a document is being read, so its page follows along. */
const WORKING = new Set(['staging', 'queued', 'indexing', 'extracting']);
const FOLLOW_MS = 3000;

/** "Read with qwen3.8:27b on this computer" (C2): only when its processing recorded the model. */
export function readWithWords(reader: DocumentDetail['read_with']) {
  if (!reader) return '';
  const model = modelRefName(reader.model_ref);
  return reader.execution_location === 'local'
    ? `Read with ${model} ${currentPlace().on}`
    : `Read with ${model} in the cloud`;
}

function fileWords(detail: DocumentDetail) {
  const parts = [
    detail.extension.replace(/^\./, '').toUpperCase(),
    detail.size_bytes != null ? formatBytes(detail.size_bytes) : '',
  ];
  return parts.filter(Boolean).join(' · ');
}

/**
 * A document's own page (5.6 C2), at `/?tab=knowledge&view=documents&doc=<id>`:
 * what it is, who read it, the summary Row-Bot wrote, its sections and the
 * facts found in it, with Ask about this, Retry and Remove. Read only: every
 * change goes through the actions the library already reviews.
 */
export default function DocumentPage({
  id,
  changes = 0,
  onBack,
  onRemove,
  onRetry,
}: {
  id: string;
  /** Counts up when the documents changed elsewhere on the page. */
  changes?: number;
  /** Left out where the screen around it has the way back (a phone). */
  onBack?: () => void;
  onRemove?: (item: Summary) => void;
  onRetry?: (item: Summary) => void;
}) {
  const { controller, knowledgeOwner } = useRuntime();
  const workspace = useContext(WorkspaceActionsContext);
  const [detail, setDetail] = useState<DocumentDetail | null>(null);
  const [problem, setProblem] = useState('');
  const [sections, setSections] = useState<Section[]>([]);
  const [facts, setFacts] = useState<Fact[]>([]);
  const [cursors, setCursors] = useState<{
    sections: string | null;
    facts: string | null;
  }>({ sections: null, facts: null });
  const [more, setMore] = useState('');
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const abort = new AbortController();
    controller
      .documentDetail(id, undefined, undefined, abort.signal)
      .then((read) => {
        if (abort.signal.aborted || !read) return;
        setDetail(read);
        setProblem('');
        setSections(read.sections.items);
        setFacts(read.facts.items);
        setCursors({
          sections: read.sections.next_cursor,
          facts: read.facts.next_cursor,
        });
      })
      .catch((error: unknown) => {
        if (abort.signal.aborted) return;
        setProblem(clientError(error).message);
      });
    return () => abort.abort();
  }, [controller, id, changes, tick]);

  const working = Boolean(
    detail?.document &&
    WORKING.has(detail.document.status) &&
    !detail.document.waiting,
  );
  useEffect(() => {
    if (!working) return;
    const timer = window.setTimeout(
      () => setTick((value) => value + 1),
      FOLLOW_MS,
    );
    return () => window.clearTimeout(timer);
  }, [working, detail]);

  const showMore = async (part: 'sections' | 'facts') => {
    const cursor = cursors[part];
    if (!cursor || more) return;
    setMore(part);
    try {
      const read = await controller.documentDetail(
        id,
        part === 'sections' ? cursor : undefined,
        part === 'facts' ? cursor : undefined,
      );
      if (!read) return;
      if (part === 'sections')
        setSections((items) => [...items, ...read.sections.items]);
      else setFacts((items) => [...items, ...read.facts.items]);
      setCursors((value) => ({ ...value, [part]: read[part].next_cursor }));
    } catch (error) {
      setProblem(clientError(error).message);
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
          <p role="alert">This document couldn't be read: {problem}</p>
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
  const editor = knowledgeOwner?.get();
  const file = fileWords(detail);
  const added = detail.created_at;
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
          </p>
          {readWith && <p className="document-page-meta">{readWith}</p>}
          {failure && <p className="document-page-reason">{failure}</p>}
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
              onClick={() => ask(`About ${item.name}: `)}
            >
              <MessageSquarePlus size={16} aria-hidden />
              Ask about this
            </Button>
          )}
          {onRetry && item.status === 'failed' && !removed && (
            <IconButton label="Retry" onClick={() => onRetry(item)}>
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

      <Part
        title="Summary"
        action={
          editor && detail.summary_id ? (
            <IconButton
              size="sm"
              label="Edit summary"
              onClick={() => editor.open(detail.summary_id)}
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
                  : 'Row-Bot writes a summary once it has read the whole document.'}
          </p>
        )}
      </Part>

      {detail.sections.total ? (
        <Part title={`Sections · ${detail.sections.total}`}>
          <ol className="document-page-sections">
            {sections.map((section) => (
              <li key={section.index} value={section.index + 1}>
                {section.summary}
                {section.truncated ? '…' : ''}
              </li>
            ))}
          </ol>
          {cursors.sections && (
            <Button
              variant="ghost"
              className="settings-link"
              disabled={more === 'sections'}
              onClick={() => void showMore('sections')}
            >
              Show more sections
            </Button>
          )}
        </Part>
      ) : null}

      {detail.facts.total ? (
        <Part title={`Facts found · ${detail.facts.total}`}>
          <ul className="document-page-facts">
            {facts.map((fact) => (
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
          {cursors.facts && (
            <Button
              variant="ghost"
              className="settings-link"
              disabled={more === 'facts'}
              onClick={() => void showMore('facts')}
            >
              Show more facts
            </Button>
          )}
        </Part>
      ) : null}
      {problem && <p role="alert">{problem}</p>}
    </section>
  );
}

function Part({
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
