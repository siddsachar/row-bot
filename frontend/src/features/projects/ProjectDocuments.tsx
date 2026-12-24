import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link, useNavigate } from 'react-router-dom';
import { FileText, Pin, X } from 'lucide-react';
import type {
  DocumentSummaryPage,
  ProjectDocument,
  ProjectDocumentList,
  ProjectView,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { useDialogFooter } from '../../ui/dialog-footer';
import { useOverlay } from '../../ui/overlays';
import { Button, IconButton, Input, ListSkeleton } from '../../ui/primitives';
import {
  DocumentUploadPanel,
  type DocumentUploadOwner,
} from '../knowledge/DocumentUploadPanel';
import { KNOWLEDGE_DOCUMENTS_HREF } from '../knowledge/document-words';

type KnowledgeDocument = DocumentSummaryPage['items'][number];

const ALWAYS_HINT =
  'Always include: send it in full with every message. Best for short documents.';
const STOP_HINT = 'Stop always including: search it like the others instead.';

/**
 * Documents (5.6 P4): documents from Knowledge that this project's chats
 * search, each one optionally sent in full with every message. Added from
 * Knowledge or uploaded (through Knowledge's own upload and its review).
 */
export function ProjectDocuments({ project }: { project: ProjectView }) {
  const { controller, documentUploadOwner } = useRuntime();
  const overlay = useOverlay();
  const navigate = useNavigate();
  const headingId = useId();
  const [list, setList] = useState<ProjectDocumentList | null>(null);
  const [error, setError] = useState('');
  const ticket = useRef(0);
  const read = useCallback(() => {
    const mine = ++ticket.current;
    Promise.resolve()
      .then(() => controller.projectDocuments(project.id))
      .then(
        (next) => {
          if (mine !== ticket.current || !next) return;
          setList(next);
          setError('');
        },
        (cause) => {
          if (mine === ticket.current) setError(clientError(cause).message);
        },
      );
  }, [controller, project.id]);
  // Read again whenever the window's projects are: `project` is new each time
  // (projects-store). Not on the live update itself, which also comes when this
  // project is deleted, before its page is gone.
  useEffect(() => read(), [read, project]);
  /** A change: the list it returns is shown; a refusal is said in the card. */
  const change = async (operation: () => Promise<ProjectDocumentList>) => {
    const mine = ++ticket.current;
    try {
      const next = await operation();
      if (mine === ticket.current) setList(next);
      setError('');
      return true;
    } catch (cause) {
      setError(clientError(cause).message);
      return false;
    }
  };
  const items = list?.items ?? [];
  const open = !project.archived;
  const uploads = documentUploadOwner?.get();
  const addFromKnowledge = (opener: HTMLElement) =>
    overlay.open({
      title: 'Add from Knowledge',
      description: `Chats in ${project.name} search the documents you add.`,
      kind: 'dialog',
      returnFocusTo: opener,
      content: (
        <KnowledgePicker
          held={new Set(items.map((item) => item.id))}
          onAdd={async (ids) => {
            const next = await controller.addProjectDocuments(project.id, ids);
            ++ticket.current;
            setList(next);
            setError('');
            overlay.close();
          }}
        />
      ),
    });
  const upload = (opener: HTMLElement, owner: DocumentUploadOwner) =>
    overlay.open({
      title: 'Upload documents',
      description: `They're added to Knowledge and to ${project.name}.`,
      kind: 'dialog',
      returnFocusTo: opener,
      content: (
        <ProjectUpload
          owner={owner}
          onUploaded={async (ids) => {
            try {
              const next = await controller.addProjectDocuments(
                project.id,
                ids,
              );
              ++ticket.current;
              setList(next);
              setError('');
              return '';
            } catch (cause) {
              const problem = clientError(cause).message;
              setError(problem);
              return problem;
            }
          }}
          onView={() => {
            overlay.close();
            navigate(KNOWLEDGE_DOCUMENTS_HREF);
          }}
        />
      ),
    });
  const remove = async (item: ProjectDocument) => {
    const removed = await change(() =>
      controller.removeProjectDocument(project.id, item.id),
    );
    if (!removed || !open) return;
    // It stays in Knowledge, so taking it back is one add (and its setting).
    overlay.notify(`Removed '${item.name}' from this project.`, undefined, {
      label: 'Undo',
      onAction: () =>
        void change(async () => {
          const back = await controller.addProjectDocuments(project.id, [
            item.id,
          ]);
          return item.always_include
            ? controller.updateProjectDocument(project.id, item.id, true)
            : back;
        }),
    });
  };
  const actions = open && (
    <div className="project-document-actions">
      <button
        type="button"
        className="project-text-action"
        onClick={(event) => addFromKnowledge(event.currentTarget)}
      >
        Add from Knowledge
      </button>
      {uploads && (
        <button
          type="button"
          className="project-text-action"
          onClick={(event) => upload(event.currentTarget, uploads)}
        >
          Upload
        </button>
      )}
    </div>
  );
  return (
    <section className="project-card" aria-labelledby={headingId}>
      <div className="project-section-head">
        <h2 id={headingId}>Documents</h2>
      </div>
      {!list && !error ? (
        <ListSkeleton label="Reading documents" rows={2} />
      ) : items.length ? (
        <ul className="project-documents" aria-labelledby={headingId}>
          {items.map((item) => (
            <li key={item.id}>
              <FileText size={14} aria-hidden />
              <span className="project-document-text">
                <span className="project-document-name" title={item.name}>
                  {item.name}
                </span>
                {item.state === 'waiting' ? (
                  <span className="project-document-state">
                    Not read yet ·{' '}
                    <Link to={KNOWLEDGE_DOCUMENTS_HREF}>Start reading</Link>
                  </span>
                ) : item.state !== 'ready' ? (
                  <span className="project-document-state">
                    {item.state === 'reading'
                      ? 'Being read…'
                      : "Couldn't be read"}
                  </span>
                ) : (
                  item.always_include && (
                    <span className="project-document-state is-always">
                      Always included
                    </span>
                  )
                )}
              </span>
              {/* Its name says what pressing it does now: include it, or stop. */}
              <IconButton
                size="sm"
                label={
                  item.always_include
                    ? `Stop always including ${item.name}`
                    : `Always include ${item.name}`
                }
                hint={item.always_include ? STOP_HINT : ALWAYS_HINT}
                disabled={!open}
                className={
                  item.always_include
                    ? 'project-document-always is-on'
                    : 'project-document-always'
                }
                onClick={() =>
                  void change(() =>
                    controller.updateProjectDocument(
                      project.id,
                      item.id,
                      !item.always_include,
                    ),
                  )
                }
              >
                <Pin size={14} aria-hidden />
              </IconButton>
              <IconButton
                size="sm"
                label={`Remove ${item.name} from project`}
                className="project-document-remove"
                onClick={() => void remove(item)}
              >
                <X size={14} aria-hidden />
              </IconButton>
            </li>
          ))}
        </ul>
      ) : (
        list && (
          <p className="project-empty">
            {open
              ? 'Chats in this project search these documents. Add some from Knowledge or upload new ones.'
              : 'No documents.'}
          </p>
        )
      )}
      {items.some((item) => item.always_include) && (
        <p className="project-hint">
          Always-included documents go in full with every message, as far as the
          model&rsquo;s window allows; the rest are searched.
        </p>
      )}
      {error && (
        <p className="project-error" role="alert">
          {error}{' '}
          {!list && (
            <Button variant="ghost" onClick={read}>
              Try again
            </Button>
          )}
        </p>
      )}
      {(list || !error) && actions}
    </section>
  );
}

/** Documents Knowledge holds that a project can link (not removed ones, nor old unlinked ones). */
function linkable(item: KnowledgeDocument) {
  return (
    item.record_state !== 'removed' &&
    item.status !== 'skipped_duplicate' &&
    !item.id.startsWith('legacy:')
  );
}

/** Add from Knowledge: find documents by name, tick some, Add. */
function KnowledgePicker({
  held,
  onAdd,
}: {
  held: ReadonlySet<string>;
  onAdd: (ids: string[]) => Promise<void>;
}) {
  const { controller } = useRuntime();
  const overlay = useOverlay();
  const footer = useDialogFooter(true);
  const formId = useId();
  const [query, setQuery] = useState('');
  const [rows, setRows] = useState<KnowledgeDocument[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [chosen, setChosen] = useState<ReadonlySet<string>>(() => new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const ticket = useRef(0);
  const load = useCallback(
    (words: string, after?: string) => {
      const mine = ++ticket.current;
      setLoading(true);
      controller.savedDocuments(words, undefined, after).then(
        (page) => {
          if (mine !== ticket.current) return;
          const found = page.items.filter(linkable);
          setRows((shown) => (after ? [...shown, ...found] : found));
          setCursor(page.next_cursor);
          setLoading(false);
        },
        (cause) => {
          if (mine !== ticket.current) return;
          setError(clientError(cause).message);
          setLoading(false);
        },
      );
    },
    [controller],
  );
  // The list is read again as the name is typed, after a short pause.
  useEffect(() => {
    const words = query.trim();
    const timer = setTimeout(() => load(words), words ? 200 : 0);
    return () => clearTimeout(timer);
  }, [query, load]);
  const toggle = (id: string) =>
    setChosen((now) => {
      const next = new Set(now);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  const add = async () => {
    if (!chosen.size || busy) return;
    setBusy(true);
    setError('');
    try {
      await onAdd([...chosen]);
    } catch (cause) {
      setError(clientError(cause).message);
      setBusy(false);
    }
  };
  const buttons = (
    <>
      <Button type="button" onClick={() => overlay.close()}>
        Cancel
      </Button>
      <Button
        type="submit"
        form={formId}
        variant="primary"
        disabled={!chosen.size || busy}
      >
        {chosen.size ? `Add ${chosen.size}` : 'Add'}
      </Button>
    </>
  );
  return (
    <form
      id={formId}
      className="project-move project-document-picker"
      onSubmit={(event) => {
        event.preventDefault();
        void add();
      }}
    >
      <Input
        type="search"
        aria-label="Find a document"
        placeholder="Find a document"
        value={query}
        data-initial-focus=""
        onChange={(event) => setQuery(event.target.value)}
      />
      {loading && !rows.length ? (
        <ListSkeleton label="Reading your documents" rows={3} />
      ) : !rows.length ? (
        <p className="project-empty">
          {query.trim()
            ? 'No documents match.'
            : 'Knowledge has no documents yet. Upload some instead.'}
        </p>
      ) : (
        <ul aria-label="Documents in Knowledge">
          {rows.map((item) => {
            // Already in the project: no box to untick, which would read as "remove".
            if (held.has(item.id))
              return (
                <li key={item.id}>
                  <div className="project-move-option is-held">
                    <span className="project-move-spacer" aria-hidden />
                    <span className="project-document-name" title={item.name}>
                      {item.name}
                    </span>
                    <span className="project-move-current">
                      In this project
                    </span>
                  </div>
                </li>
              );
            return (
              <li key={item.id}>
                <label className="project-move-option">
                  <input
                    type="checkbox"
                    checked={chosen.has(item.id)}
                    onChange={() => toggle(item.id)}
                  />
                  <span className="project-document-name" title={item.name}>
                    {item.name}
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      )}
      {cursor && (
        <Button
          type="button"
          variant="ghost"
          disabled={loading}
          onClick={() => load(query.trim(), cursor)}
        >
          Show more
        </Button>
      )}
      {error && (
        <p className="project-error" role="alert">
          {error}
        </p>
      )}
      {footer ? (
        createPortal(buttons, footer)
      ) : (
        <div className="button-row">{buttons}</div>
      )}
    </form>
  );
}

/**
 * Upload: Knowledge's own upload, review and all. Each upload that lands
 * while it is open (or that was on its way when it closed) joins the project.
 */
function ProjectUpload({
  owner,
  onUploaded,
  onView,
}: {
  owner: DocumentUploadOwner;
  /** Adds the uploaded documents to the project; what went wrong, or ''. */
  onUploaded: (ids: string[]) => Promise<string>;
  onView: () => void;
}) {
  const { session } = owner;
  const [problem, setProblem] = useState('');
  const uploaded = useRef(onUploaded);
  useEffect(() => {
    uploaded.current = onUploaded;
  });
  useEffect(() => {
    // An upload that finished before this opened isn't this project's.
    let handled = session.getSnapshot().receipt?.command_id ?? '';
    const check = () => {
      const receipt = session.getSnapshot().receipt;
      if (
        receipt?.status !== 'completed' ||
        !receipt.files?.length ||
        receipt.command_id === handled
      )
        return false;
      handled = receipt.command_id;
      void uploaded
        .current(receipt.files.map((file) => file.id))
        .then(setProblem);
      return true;
    };
    const stop = session.subscribe(check);
    return () => {
      stop();
      if (!session.isPending()) return;
      // Closed while the files were on their way: they join once they land.
      const later = session.subscribe(() => {
        if (check() || !session.isPending()) later();
      });
    };
  }, [session]);
  return (
    <>
      <DocumentUploadPanel owner={owner} onView={onView} />
      {problem && (
        <p className="project-error" role="alert">
          {problem}
        </p>
      )}
    </>
  );
}
