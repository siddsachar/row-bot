import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { LibraryBig } from 'lucide-react';
import type { DocumentSummaryPage } from '../../api/types';
import { clientError } from '../../api/errors';
import { useRuntime } from '../../runtime';
import { useDialogFooter } from '../../ui/dialog-footer';
import { useOverlay } from '../../ui/overlays';
import { Button, Input, ListSkeleton } from '../../ui/primitives';

type KnowledgeDocument = DocumentSummaryPage['items'][number];

/** Documents Knowledge holds that a project or a chat can use (not removed ones, nor old unlinked ones). */
export function linkable(item: KnowledgeDocument) {
  return (
    item.record_state !== 'removed' &&
    item.status !== 'skipped_duplicate' &&
    !item.id.startsWith('legacy:')
  );
}

/** Add from Knowledge: find documents by name, tick some, Add. */
export function KnowledgePicker({
  held,
  heldLabel = 'In this project',
  empty = 'Knowledge has no documents yet. Upload some instead.',
  everything,
  limit,
  onAdd,
}: {
  held: ReadonlySet<string>;
  heldLabel?: string;
  empty?: string;
  /** "All documents", for a chat: chosen in one press, instead of a list. */
  everything?: { chosen: boolean; onChoose: () => Promise<void> };
  /** How many it can hold, the held ones included, and the words that say so. */
  limit?: { count: number; words: string };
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
  const save = async (change: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await change();
    } catch (cause) {
      setError(clientError(cause).message);
      setBusy(false);
    }
  };
  const full = Boolean(limit && held.size + chosen.size >= limit.count);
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
        if (chosen.size) void save(() => onAdd([...chosen]));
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
          {query.trim() ? 'No documents match.' : empty}
        </p>
      ) : (
        <ul aria-label="Documents in Knowledge">
          {everything && !query.trim() && (
            <li>
              <button
                type="button"
                className="project-move-option"
                aria-pressed={everything.chosen}
                disabled={busy || everything.chosen}
                onClick={() => void save(everything.onChoose)}
              >
                <LibraryBig size={14} aria-hidden />
                <span className="project-document-name">All documents</span>
                {everything.chosen && (
                  <span className="project-move-current">{heldLabel}</span>
                )}
              </button>
            </li>
          )}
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
                    <span className="project-move-current">{heldLabel}</span>
                  </div>
                </li>
              );
            return (
              <li key={item.id}>
                <label
                  className={`project-move-option${full && !chosen.has(item.id) ? ' is-held' : ''}`}
                >
                  <input
                    type="checkbox"
                    checked={chosen.has(item.id)}
                    disabled={full && !chosen.has(item.id)}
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
      {/* Always there, so a screen reader hears the words when they appear. */}
      {limit && (
        <p className="project-document-limit" role="status">
          {full ? limit.words : ''}
        </p>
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
