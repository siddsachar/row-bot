import { useEffect, useRef, useState } from 'react';
import type {
  KnowledgeEarlierRequest,
  KnowledgeEarlierResult,
  KnowledgeEarlierText,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { Button } from '../../ui/primitives';
import { useSaid } from '../knowledge/said';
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
  revision,
  service,
  onChanged,
}: {
  id: string;
  /** The detail's revision, once read: a changed memory is compared again. */
  revision: string | undefined;
  service: EarlierVersionService;
  onChanged: (id: string) => void | Promise<void>;
}) {
  const [read, setRead] = useState<KnowledgeEarlierText | null>(null);
  const [asked, setAsked] = useState(0);
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const { said, setSaid, ours } = useSaid<{
    text: string;
    undo?: 'undo' | 'show';
  }>(revision);
  // The pressed button may be gone or disabled: focus goes to what was said.
  const saidRef = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    if (said) saidRef.current?.focus();
  }, [said]);
  useEffect(() => {
    if (revision === undefined) return;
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
  const sentences = value?.sentences ?? [];
  if (!sentences.length && !said?.text) return null;
  const chosen = sentences.filter((item) => picked.has(item.sentence_id));

  /** What happened is said here: on a phone a notice waits for the sheet. */
  async function change(
    body: KnowledgeEarlierRequest,
    expected: KnowledgeEarlierResult['status'],
    said: string,
    undo?: 'undo' | 'show',
  ) {
    setBusy(true);
    try {
      const result = await service.change(id, body);
      ours();
      const done = result.status === expected;
      setSaid(done ? { text: said, undo } : { text: result.message });
      if (done) {
        setPicked(new Set());
        // What was added, or all of it once hidden, goes at once.
        const goes = (sentence: string) =>
          body.action === 'hide' ||
          (body.action === 'add' && body.sentence_ids?.includes(sentence));
        setRead(
          (current) =>
            current && {
              ...current,
              sentences: current.sentences.filter(
                (item) => !goes(item.sentence_id),
              ),
            },
        );
      }
      // Compared again, also after a refusal: the memory changed since.
      setAsked((count) => count + 1);
      await onChanged(id);
    } catch (cause) {
      setSaid({ text: clientError(cause).message });
    } finally {
      setBusy(false);
    }
  }

  const undo = (action: 'undo' | 'show') =>
    action === 'undo'
      ? change({ action, sentence_ids: [] }, 'undone', 'Taken out again.')
      : change({ action, sentence_ids: [] }, 'shown', '');

  return (
    <section className="earlier-version" aria-label="Earlier version">
      {value && sentences.length > 0 && (
        <p>
          An earlier version{from(value.written_at)} says more.{' '}
          <button
            type="button"
            className="knowledge-caption-action"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            {open ? 'Close' : 'See it'}
          </button>
        </p>
      )}
      {open && sentences.length > 0 && (
        <>
          <p className="home-caption">
            This is from a copy Row-Bot kept. It may include things you removed
            yourself. Pick what to add back: nothing here now is replaced.
          </p>
          <ul>
            {sentences.map((item) => (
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
              onClick={() =>
                void change(
                  {
                    action: 'add',
                    sentence_ids: chosen.map((item) => item.sentence_id),
                  },
                  'added',
                  chosen.length === 1
                    ? 'Added 1 sentence back.'
                    : `Added ${chosen.length} sentences back.`,
                  'undo',
                )
              }
            >
              {chosen.length > 1
                ? `Add ${chosen.length} sentences`
                : 'Add to this memory'}
            </Button>
            <Button
              variant="ghost"
              className="small"
              disabled={busy}
              onClick={() =>
                void change(
                  { action: 'hide', sentence_ids: [] },
                  'hidden',
                  'Row-Bot won’t show this again for this memory.',
                  'show',
                )
              }
            >
              Don’t show this again
            </Button>
          </div>
        </>
      )}
      {said?.text && (
        <p ref={saidRef} tabIndex={-1} className="earlier-version-said">
          {said.text}{' '}
          {said.undo && (
            <button
              type="button"
              className="knowledge-caption-action"
              disabled={busy}
              onClick={() => void undo(said.undo!)}
            >
              Undo
            </button>
          )}
        </p>
      )}
    </section>
  );
}
