import { useEffect, useId, useState } from 'react';
import type {
  KnowledgeEarlierRequest,
  KnowledgeEarlierResult,
  KnowledgeEarlierText,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { Button } from '../../ui/primitives';
import { useNotify } from '../../ui/overlays';
import './earlier-version.css';

/** What a copy Row-Bot kept says of a memory and the memory doesn't (U50). */
export type EarlierVersionService = {
  read: (id: string, signal?: AbortSignal) => Promise<KnowledgeEarlierText>;
  change: (
    id: string,
    body: KnowledgeEarlierRequest,
  ) => Promise<KnowledgeEarlierResult>;
};

const DAY = new Intl.DateTimeFormat(undefined, {
  day: 'numeric',
  month: 'long',
});
const DAY_AND_YEAR = new Intl.DateTimeFormat(undefined, {
  day: 'numeric',
  month: 'long',
  year: 'numeric',
});

function from(writtenAt: string) {
  const date = new Date(writtenAt);
  if (Number.isNaN(date.getTime())) return '';
  const sameYear = date.getFullYear() === new Date().getFullYear();
  return ` from ${(sameYear ? DAY : DAY_AND_YEAR).format(date)}`;
}

/**
 * One line when an earlier copy of this memory says more, and, once pressed,
 * the sentences that are missing now. The person picks what to add back: it
 * goes after what the memory says, and nothing is replaced. There is no line
 * while nothing is missing, and none when the copies can't be read.
 */
export default function EarlierVersion({
  id,
  name,
  revision,
  service,
  onChanged,
}: {
  id: string;
  name: string;
  /** The detail's revision: a changed memory is compared again. */
  revision: string;
  service: EarlierVersionService;
  onChanged: (id: string) => void | Promise<void>;
}) {
  const notify = useNotify();
  const headingId = useId();
  const [read, setRead] = useState<KnowledgeEarlierText | null>(null);
  const [asked, setAsked] = useState(0);
  const [openFor, setOpenFor] = useState('');
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    service.read(id, controller.signal).then(
      (value) => {
        if (!controller.signal.aborted) setRead(value);
      },
      () => {
        if (!controller.signal.aborted) setRead(null);
      },
    );
    return () => controller.abort();
  }, [id, revision, asked, service]);
  const value = read?.entity_id === id ? read : null;
  if (!value?.sentences.length) return null;
  const open = openFor === id;
  const chosen = value.sentences.filter((item) => picked.has(item.sentence_id));

  async function change(
    body: KnowledgeEarlierRequest,
    expected: KnowledgeEarlierResult['status'],
  ) {
    try {
      const result = await service.change(id, body);
      const done = result.status === expected;
      if (!done) notify(result.message, 'warning');
      // Compared again, also after a refusal: the memory changed since.
      setAsked((count) => count + 1);
      await onChanged(id);
      return done;
    } catch (cause) {
      notify(clientError(cause).message, 'danger');
      return false;
    }
  }

  async function addBack() {
    setBusy(true);
    const count = chosen.length;
    const added = await change(
      { action: 'add', sentence_ids: chosen.map((item) => item.sentence_id) },
      'added',
    );
    setBusy(false);
    if (!added) return;
    setPicked(new Set());
    notify(
      `Added ${count === 1 ? '1 sentence' : `${count} sentences`} back to “${name}”.`,
      undefined,
      {
        label: 'Undo',
        onAction: () =>
          void change({ action: 'undo', sentence_ids: [] }, 'undone').then(
            (undone) => {
              if (undone) notify('Taken out again.');
            },
          ),
      },
    );
  }

  async function hide() {
    setBusy(true);
    const hidden = await change({ action: 'hide', sentence_ids: [] }, 'hidden');
    setBusy(false);
    if (!hidden) return;
    notify(`Row-Bot won’t show this again for “${name}”.`, undefined, {
      label: 'Undo',
      onAction: () =>
        void change({ action: 'show', sentence_ids: [] }, 'shown'),
    });
  }

  return (
    <section className="earlier-version" aria-labelledby={headingId}>
      <p id={headingId}>
        An earlier version{from(value.written_at)} says more.{' '}
        <button
          type="button"
          className="knowledge-caption-action"
          aria-expanded={open}
          onClick={() => setOpenFor(open ? '' : id)}
        >
          {open ? 'Close it' : 'See it'}
        </button>
      </p>
      {open && (
        <>
          <p className="home-caption">
            This is from a copy Row-Bot kept. It may include things you removed
            yourself. Pick what to add back: nothing here now is replaced.
          </p>
          <ul>
            {value.sentences.map((item) => (
              <li key={item.sentence_id}>
                <label>
                  <input
                    type="checkbox"
                    disabled={busy}
                    checked={picked.has(item.sentence_id)}
                    onChange={(event) => {
                      const next = new Set(picked);
                      if (event.target.checked) next.add(item.sentence_id);
                      else next.delete(item.sentence_id);
                      setPicked(next);
                    }}
                  />
                  <span>{item.text}</span>
                </label>
              </li>
            ))}
          </ul>
          <div className="earlier-version-actions">
            <Button
              variant="secondary"
              className="small"
              disabled={busy || !chosen.length}
              onClick={() => void addBack()}
            >
              {chosen.length > 1
                ? `Add ${chosen.length} sentences`
                : 'Add to this memory'}
            </Button>
            <Button
              variant="ghost"
              className="small"
              disabled={busy}
              onClick={() => void hide()}
            >
              Don’t show this again
            </Button>
          </div>
        </>
      )}
    </section>
  );
}
