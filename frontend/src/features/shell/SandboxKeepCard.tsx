import { useState, type Ref } from 'react';
import { FlaskConical } from 'lucide-react';
import type { SandboxKeep, SandboxKeepChange } from '../../api/types';
import { Button, Kbd } from '../../ui/primitives';
import { scheduleWords } from '../home/home-format';
import { sandboxCalled } from './SandboxNotice';

// Rows shown before "Show the whole change", and a row's length past which it is shortened until then.
const SHOWN_ROWS = 6;
const SHORT_ROW = 160;
// Word comparisons bigger than this skip the emphasis (a very long line still shows in full).
const WORD_CELLS = 250_000;
const PIECES = /(\s+|[.,;:!?…()"“”])/;

/** A kept field's value in words: a workflow's schedule as Workflows says it ("Every day at 9:00 AM"). */
function keepWords(label: string, value = ''): string {
  if (label === 'Schedule') return value ? scheduleWords(value, null) : '';
  if (label === 'Runs at') return value ? scheduleWords(null, value) : '';
  return value;
}

/** *after* in pieces, each marked whether it is new since *before* (a word comparison). */
export function addedWords(
  before: string,
  after: string,
): Array<{ text: string; added: boolean }> {
  // Words, spaces and punctuation each a piece, so "each." → "each, signed" adds only ", signed".
  const old = before.split(PIECES).filter(Boolean);
  const next = after.split(PIECES).filter(Boolean);
  if (!before || old.length * next.length > WORD_CELLS)
    return [{ text: after, added: false }];
  // The longest common subsequence of words, from the end, then read off from the start.
  const common: number[][] = Array.from({ length: old.length + 1 }, () =>
    new Array<number>(next.length + 1).fill(0),
  );
  for (let i = old.length - 1; i >= 0; i--)
    for (let j = next.length - 1; j >= 0; j--)
      common[i][j] =
        old[i] === next[j]
          ? common[i + 1][j + 1] + 1
          : Math.max(common[i + 1][j], common[i][j + 1]);
  const pieces: Array<{ text: string; added: boolean }> = [];
  const push = (text: string, added: boolean) => {
    const last = pieces[pieces.length - 1];
    // Spaces join the piece before them, so an added phrase is one emphasis.
    if (last && (last.added === added || /^\s+$/.test(text))) last.text += text;
    else pieces.push({ text, added });
  };
  let i = 0;
  let j = 0;
  while (j < next.length) {
    if (i < old.length && old[i] === next[j]) {
      push(next[j], false);
      i++;
      j++;
    } else if (i < old.length && common[i + 1][j] >= common[i][j + 1]) i++;
    else push(next[j++], true);
  }
  return pieces;
}

function Row({ change, whole }: { change: SandboxKeepChange; whole: boolean }) {
  const before = keepWords(change.label, change.before);
  const after = keepWords(change.label, change.after);
  return (
    <div data-whole={whole || undefined}>
      <dt>{change.label}</dt>
      <dd className="approval-card-change">
        {before && (
          <>
            <span className="approval-card-before">{before}</span>
            {after && (
              <span className="approval-card-arrow" aria-label="becomes">
                {' '}
                →{' '}
              </span>
            )}
          </>
        )}
        {after && (
          <span className="approval-card-after">
            {addedWords(before, after).map((piece, index) =>
              piece.added && before ? (
                <strong key={index}>{piece.text}</strong>
              ) : (
                <span key={index}>{piece.text}</span>
              ),
            )}
          </span>
        )}
      </dd>
    </div>
  );
}

/** Whether the card shows only the start of what is kept: "Use it" comes once all of it was opened. */
export function keepIsCut(keep: SandboxKeep): boolean {
  return (
    keep.changes.length > SHOWN_ROWS ||
    keep.changes.some(
      (change) =>
        (change.before?.length ?? 0) + (change.after?.length ?? 0) > SHORT_ROW,
    )
  );
}

/**
 * Keeping one of a sandbox's workflows, skills or agents here (X2): every
 * change, a step or line at a time, what isn't copied, and Not now or Use it.
 * The person approves every word, so the whole change is always one click away.
 */
export default function SandboxKeepCard({
  ref,
  keep,
  settled,
  phone,
  keyboard,
  shortcut,
  opened,
  onOpen,
  resolution,
  error,
  onDecide,
}: {
  ref?: Ref<HTMLElement>;
  keep: SandboxKeep;
  settled: boolean;
  phone: boolean;
  keyboard: boolean;
  shortcut: boolean;
  /** All of it was shown: only then can it be used. */
  opened: boolean;
  onOpen: () => void;
  resolution: string;
  error: string;
  onDecide: (decision: 'approve' | 'reject') => void;
}) {
  const [folded, setFolded] = useState(false);
  const whole = opened && !folded;
  const what = `${keep.kind} “${keep.item}”`;
  const more = keepIsCut(keep);
  const rows = whole ? keep.changes : keep.changes.slice(0, SHOWN_ROWS);
  return (
    <aside
      ref={ref}
      className="approval-card"
      data-kind="sandbox-keep"
      data-layout={phone ? 'phone' : undefined}
      aria-label={`Use ${what} in your Row-Bot`}
    >
      <span className="approval-card-icon" aria-hidden>
        <FlaskConical />
      </span>
      <div className="approval-card-context">
        <span className="question-card-chip approval-card-sandbox">
          Sandbox
        </span>
        <strong>Use {what} in your Row-Bot?</strong>
        <small className="approval-card-meta">
          {keep.new ? 'New in your Row-Bot' : 'What changes in your Row-Bot'},
          from the {sandboxCalled(keep.name)}:
        </small>
        <dl
          className="approval-card-keep"
          data-whole={whole || undefined}
          tabIndex={whole ? 0 : undefined}
        >
          {rows.map((change, index) => (
            <Row
              key={`${change.label}:${index}`}
              change={change}
              whole={whole}
            />
          ))}
        </dl>
        {more && (
          <button
            type="button"
            className="approval-card-whole"
            aria-expanded={whole}
            onClick={() => {
              setFolded(whole);
              onOpen();
            }}
          >
            {whole
              ? 'Show less'
              : keep.changes.length > SHOWN_ROWS
                ? `Show the whole change (${keep.changes.length} rows)`
                : 'Show the whole change'}
          </button>
        )}
        {(keep.notes ?? []).map((note) => (
          <small key={note} className="approval-card-meta approval-card-held">
            {note}
          </small>
        ))}
      </div>
      <div className="approval-card-actions">
        <Button disabled={settled} onClick={() => onDecide('reject')}>
          Not now
        </Button>
        <Button
          variant="primary"
          aria-keyshortcuts={shortcut ? 'Control+Enter Meta+Enter' : undefined}
          disabled={settled}
          onClick={() => (more && !opened ? onOpen() : onDecide('approve'))}
        >
          {more && !opened ? 'Review' : 'Use it'}
          {keyboard && shortcut && (
            <span aria-hidden className="approval-card-kbd">
              <Kbd keys="Mod+Enter" />
            </span>
          )}
        </Button>
      </div>
      {resolution && (
        <p role="status" className="approval-card-status">
          {resolution !== 'Approval submitted.'
            ? `Not kept: your ${keep.kind} stays as it was.`
            : `Keeping ${what}…`}
        </p>
      )}
      {error && (
        <p role="alert" className="approval-card-status">
          {error}
        </p>
      )}
    </aside>
  );
}
