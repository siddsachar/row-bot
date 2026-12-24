import { useEffect, useState, type ReactNode } from 'react';
import { Moon } from 'lucide-react';
import type {
  KnowledgeMemoryChangePage,
  KnowledgeRecallPage,
} from '../../api/types';
import { clientError } from '../../api/errors';
import { Button } from '../../ui/primitives';
import type { KnowledgeDreamState } from './KnowledgeHome';
import type { DreamJournalEntry } from './MonitorHome';
import { humanizeToken, relativeTime } from '../../ui/format';
import { When, plural } from './home-format';

// A machine code ("needs_review", "high_authority_update") reads as words;
// free text (an extraction's explanation) is left as written (U59).
function codeWords(value: string) {
  return /^[a-z0-9]+(?:_[a-z0-9]+)*$/.test(value)
    ? humanizeToken(value).toLowerCase()
    : value;
}

/** One bounded log, read when the Activity view opens (and on refresh). */
function ActivityLog<P extends { availability: string }>({
  title,
  load,
  refreshKey,
  empty,
  render,
}: {
  title: string;
  load: (signal?: AbortSignal) => Promise<P>;
  refreshKey: string;
  empty: string;
  render: (page: P) => ReactNode[];
}) {
  const [page, setPage] = useState<P | null>(null);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    setError('');
    load(abort.signal).then(
      (value) => {
        if (!abort.signal.aborted) setPage(value);
      },
      (cause: unknown) => {
        if (!abort.signal.aborted) setError(clientError(cause).message);
      },
    );
    return () => abort.abort();
  }, [load, refreshKey, reload]);
  const rows = page?.availability === 'available' ? render(page) : [];
  return (
    <section className="knowledge-activity-log" aria-label={title}>
      <h4>{title}</h4>
      {!page && !error && (
        <p className="home-caption" role="status">
          Loading {title.toLowerCase()}…
        </p>
      )}
      {error && (
        <div className="task-builder-alert" role="alert">
          <strong>{title} could not be read</strong>
          <p>{error}</p>
          <Button
            className="small"
            onClick={() => setReload((value) => value + 1)}
          >
            Try again
          </Button>
        </div>
      )}
      {page &&
        page.availability !== 'available' &&
        page.availability !== 'missing' && (
          <p className="home-caption" role="status">
            This log is {humanizeToken(page.availability).toLowerCase()}.
          </p>
        )}
      {page &&
        (page.availability === 'missing' ||
          (page.availability === 'available' && !rows.length)) && (
          <p className="home-caption">{empty}</p>
        )}
      {rows.length > 0 && <ol className="knowledge-activity-list">{rows}</ol>}
    </section>
  );
}

/** One Dream Cycle run, as Monitor's journal records it. */
export type KnowledgeDreamRun = Pick<
  DreamJournalEntry,
  | 'timestamp'
  | 'summary'
  | 'merges'
  | 'enrichments'
  | 'inferred_relations'
  | 'errors'
>;

export function dreamLabel(dream: KnowledgeDreamState) {
  if (!dream.available) return 'Dream unavailable';
  if (!dream.enabled) return 'Dream disabled';
  if (dream.state === 'reviewing') return 'Checking Dream Cycle…';
  if (dream.state === 'running') return 'Dreaming…';
  if (dream.state === 'error') return 'Retry Dream';
  if (dream.state === 'success') return 'Dream again';
  return 'Run Dream Cycle';
}

function dreamWhen(dream: KnowledgeDreamState, lastRun?: string | null) {
  if (!dream.available) return 'Dream Cycle is unavailable.';
  if (!dream.enabled) return 'Dream Cycle is off in Settings.';
  return lastRun
    ? `Dream Cycle last ran ${relativeTime(lastRun)}.`
    : 'Dream Cycle has not run yet.';
}

/** How many runs Activity lists, newest first. */
const DREAM_RUNS = 10;

/** Dream Cycle: when it last ran, a way to run it now, and its recent runs. */
function DreamCycle({
  dream,
  lastRun,
  runs,
  onRun,
}: {
  dream: KnowledgeDreamState;
  lastRun?: string | null;
  runs?: readonly KnowledgeDreamRun[];
  onRun: () => void;
}) {
  const busy = dream.state === 'reviewing' || dream.state === 'running';
  const recent = [...(runs ?? [])]
    .sort((left, right) => right.timestamp.localeCompare(left.timestamp))
    .slice(0, DREAM_RUNS);
  return (
    <section className="knowledge-activity-log" aria-label="Dream Cycle">
      <h4>Dream Cycle</h4>
      <div className="knowledge-dream-row">
        <p id="knowledge-dream-last">
          {dreamWhen(dream, lastRun)} Overnight it merges repeated memories,
          fills in details and links related ones.
        </p>
        <Button
          className="small knowledge-dream-action"
          disabled={!dream.available || !dream.enabled || busy}
          data-state={
            busy ? 'accent' : dream.state === 'error' ? 'danger' : undefined
          }
          aria-describedby="knowledge-dream-last"
          onClick={onRun}
        >
          <Moon size={14} aria-hidden />
          {dreamLabel(dream)}
        </Button>
      </div>
      {recent.length > 0 && (
        <ol className="knowledge-activity-list" aria-label="Dream Cycle runs">
          {recent.map((run, index) => {
            const counts = [
              run.merges.length && plural(run.merges.length, 'merge'),
              run.enrichments.length &&
                plural(
                  run.enrichments.length,
                  'memory filled in',
                  'memories filled in',
                ),
              run.inferred_relations.length &&
                plural(run.inferred_relations.length, 'new link'),
              run.errors.length && plural(run.errors.length, 'problem'),
            ].filter(Boolean);
            return (
              <li key={`${run.timestamp}:${index}`}>
                <strong>{run.summary || 'Dream Cycle ran'}</strong>
                <span className="knowledge-activity-meta">
                  <When value={run.timestamp} fallback="Unknown time" />
                  {counts.length
                    ? ` · ${counts.join(' · ')}`
                    : ' · nothing to change'}
                </span>
                {run.errors.map((error) => (
                  <p key={error}>{error}</p>
                ))}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

/**
 * What changed in memory, what recall used and what Dream Cycle tidied,
 * newest first (B264: moved from Settings › Memory).
 */
export default function KnowledgeActivity({
  loadChanges,
  loadRecalls,
  refreshKey,
  dream,
  dreamLastRun,
  dreamRuns,
  onDream,
}: {
  loadChanges?: (signal?: AbortSignal) => Promise<KnowledgeMemoryChangePage>;
  loadRecalls?: (signal?: AbortSignal) => Promise<KnowledgeRecallPage>;
  refreshKey: string;
  dream: KnowledgeDreamState;
  dreamLastRun?: string | null;
  /** Monitor's Dream Cycle journal; undefined while it hasn't been read. */
  dreamRuns?: readonly KnowledgeDreamRun[];
  onDream: () => void;
}) {
  return (
    <section
      className="knowledge-activity"
      aria-labelledby="knowledge-activity-title"
    >
      <header className="knowledge-view-head">
        <h3 id="knowledge-activity-title">Activity</h3>
        <p>
          Recent changes to saved memories, what recall chose to use in
          conversations, and Dream Cycle's overnight tidy-ups.
        </p>
      </header>
      <DreamCycle
        dream={dream}
        lastRun={dreamLastRun}
        runs={dreamRuns}
        onRun={onDream}
      />
      {loadChanges && (
        <ActivityLog
          title="Memory changes"
          load={loadChanges}
          refreshKey={refreshKey}
          empty="No recent memory changes."
          render={(page) =>
            page.items.map((item, index) => (
              <li key={`${item.timestamp}:${index}`}>
                <strong>{humanizeToken(item.action)}</strong>
                <span className="knowledge-activity-meta">
                  <When value={item.timestamp} fallback="Unknown time" /> ·{' '}
                  {item.actor ? humanizeToken(item.actor) : 'Row-Bot'}
                </span>
                {item.subjects.length > 0 && (
                  <p>
                    {item.subjects.join(', ')}
                    {item.additional_subjects
                      ? ` +${item.additional_subjects} more`
                      : ''}
                  </p>
                )}
                {(item.old_status || item.new_status) && (
                  <p>
                    Status: {codeWords(item.old_status || 'unknown')} →{' '}
                    {codeWords(item.new_status || 'unknown')}
                  </p>
                )}
                {item.reason && <p>{codeWords(item.reason)}</p>}
              </li>
            ))
          }
        />
      )}
      {loadRecalls && (
        <ActivityLog
          title="Recall decisions"
          load={loadRecalls}
          refreshKey={refreshKey}
          empty="No recent recall decisions."
          render={(page) =>
            page.items.map((item, index) => (
              <li key={`${item.timestamp}:${index}`}>
                <strong>
                  {item.outcome === 'used' ? 'Memory used' : 'Memory skipped'}
                </strong>
                <span className="knowledge-activity-meta">
                  <When value={item.timestamp} fallback="Unknown time" /> ·{' '}
                  {item.selected_count} of {item.candidate_count} used ·{' '}
                  {item.context_characters.toLocaleString()} characters of
                  context
                </span>
                {item.reason && <p>{codeWords(item.reason)}</p>}
                {item.candidates.length > 0 && (
                  <p>
                    Candidates:{' '}
                    {item.candidates
                      .map(
                        (candidate) =>
                          `${candidate.subject}${candidate.score == null ? '' : ` (${candidate.score.toFixed(2)})`}`,
                      )
                      .join(', ')}
                  </p>
                )}
                {item.rejection_reasons.length > 0 && (
                  <p>
                    Skipped because:{' '}
                    {item.rejection_reasons.map(codeWords).join(', ')}
                  </p>
                )}
              </li>
            ))
          }
        />
      )}
    </section>
  );
}
